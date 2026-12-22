"""The consultation flow behind Mizan's API, independent of any web framework (server.py is one wrapper).

A consultation: the person describes the problem; Mizan asks the questions the ruling turns on; they
answer; Mizan writes the consultation paper. Then follow-up questions, and for a paper from Mizan's own
engine an upgrade to Claude's full analysis of the same case.

Engines (the caller's switcher; per request, or MIZAN_DEFAULT_ENGINE):
  "mizan"   Mizan's own engine (engine.py): no API key, no cost per case.
  "claude"  Claude's full analysis (ANTHROPIC_API_KEY): about $0.05 to $0.15 a case, within the daily
            budget and the per-user limit (legal_assistant.DAILY_BUDGET, FULL_PER_VISITOR).
  "auto"    Mizan's engine first; Claude only when Mizan's library does not cover the case (AUTO rules
            below), and only within the same limits. When Claude is not available or fails, the person
            still gets Mizan's paper. Each paper says which engine wrote it and why (paper["routing"]).

Mizan's own engine never learns from Claude's papers (Anthropic's terms do not allow using them to
train a model meant to replace Claude); it learns from the court rulings and from papers written by
the platform's lawyers (train.py).
"""
import datetime
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import legal_assistant as la
import report_view as rv
import engine as own_engine

HOME = Path(os.environ.get("MIZAN_API_HOME") or Path(__file__).resolve().parent.parent)
CASE_TTL = float(os.environ.get("MIZAN_CASE_TTL_HOURS", "24")) * 3600
MAX_CASES = int(os.environ.get("MIZAN_MAX_CASES", "5000"))
MAX_TEXT = 4000  # characters of a description, an answer or a follow-up
ENGINES = ("mizan", "claude", "auto")
DEFAULT_ENGINE = os.environ.get("MIZAN_DEFAULT_ENGINE", "mizan").strip().lower()  # when a request names none
if DEFAULT_ENGINE not in ENGINES:
    DEFAULT_ENGINE = "mizan"


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# When "auto" keeps Mizan's own paper: the case belongs to a question-bank topic, and the library holds enough
# close rulings and articles (and, once lawyers' papers are trained, enough learned steps). A paper from the
# trained own model is always kept. Anything else goes to Claude.
AUTO = {
    "require_topic": os.environ.get("MIZAN_AUTO_REQUIRE_TOPIC", "1").strip() != "0",
    "min_judgments": _env_int("MIZAN_AUTO_MIN_JUDGMENTS", 2),
    "min_articles": _env_int("MIZAN_AUTO_MIN_ARTICLES", 2),
    "min_learned_steps": _env_int("MIZAN_AUTO_MIN_LEARNED_STEPS", 0),
    "allow_library_gaps": os.environ.get("MIZAN_AUTO_ALLOW_GAPS", "0").strip() == "1",
}
ENGINE_INFO = {
    "mizan": {"name": "محرك ميزان", "description": "ورقة من مكتبة ميزان: ما يتوقف عليه الحكم، والمواد، والمدد، "
                                                   "والأحكام القريبة ونتائجها.", "cost": "free"},
    "auto": {"name": "تلقائي", "description": "يبدأ بمحرك ميزان، ويحيل القضية إلى التحليل الكامل حين لا تكفي "
                                             "مكتبة ميزان.", "cost": "free_or_paid"},
    "claude": {"name": "التحليل الكامل", "description": "تحليل كامل لوقائعك وتقدير لموقفك وخطوات مفصلة.",
               "cost": "paid"},
}
AREA_LABELS = {k: v[0] for k, v in la.AREAS.items()} | {"general": "قضايا عامة"}
LAWYER_FIELDS = ("id", "name", "license_no", "specialties", "cities", "years_experience", "rating", "reviews",
                 "price_from", "languages", "bio", "booking_url")


class ApiError(Exception):
    """An error for the caller: HTTP status, a stable code, and a message in Arabic."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Consultation:
    id: str
    engine: str
    user: str
    created: float
    conv: la.Conversation = field(default_factory=la.Conversation)
    status: str = "questions"  # questions | answered | article
    pending: object = None     # la.Intake waiting for answers
    understood: list = field(default_factory=list)  # [{"question", "answer"}] taken from the description
    papers: list = field(default_factory=list)
    article: dict = None       # the last "what does article X say" lookup
    case: tuple = None         # (case_text, info, answers) of the last own-engine paper, for the upgrade
    upgraded: bool = False
    own_turns: list = field(default_factory=list)  # [{"user", "assistant"}]: the own model's history
    touched: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)


def clean_text(value, name, required=False, limit=MAX_TEXT):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(400, "invalid_field", f"الحقل {name} يجب أن يكون نصاً.")
    value = value.strip()
    if required and not value:
        raise ApiError(400, "missing_field", f"الحقل {name} مطلوب.")
    if len(value) > limit:
        raise ApiError(400, "too_long", f"الحقل {name} أطول من {limit} حرف.")
    return value


def public_report(report):
    """The paper for the caller: internal keys dropped, citation checks renamed (check, corrected_from)."""
    def clean(x):
        if isinstance(x, dict):
            out = {k: clean(v) for k, v in x.items() if not str(k).startswith("_")}
            if "_check" in x:
                out["check"] = x["_check"]
            if "_from" in x:
                out["corrected_from"] = x["_from"]
            return out
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return clean(report) if report is not None else None


class Service:
    def __init__(self, client=None):
        self.library = la.Library()
        self.client = client if client is not None else self._claude_client()
        self.lawyers, self.lawyers_are_examples = la.load_lawyers(allow_example=True)
        self.engine = own_engine.OwnEngine(self.library, HOME / "model")
        self.cases = {}
        self.lock = threading.Lock()

    @staticmethod
    def _claude_client():
        """Claude only with ANTHROPIC_API_KEY set in the environment (no key files)."""
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return None
        import anthropic
        return anthropic.Anthropic()

    # -- limits ------------------------------------------------------------------------------

    def claude_state(self, user):
        """{"available", "reason", "remaining_today"} for this user."""
        if self.client is None:
            return {"available": False, "reason": "claude_not_configured", "remaining_today": 0}
        if la.spent_today() >= la.DAILY_BUDGET:
            return {"available": False, "reason": "daily_budget_reached", "remaining_today": 0}
        left = max(0, la.FULL_PER_VISITOR - la.full_analyses_today(user))
        return {"available": left > 0, "reason": None if left else "user_daily_limit", "remaining_today": left}

    def require_claude(self, user):
        state = self.claude_state(user)
        if state["available"]:
            return
        if state["reason"] == "claude_not_configured":
            raise ApiError(503, "claude_not_configured", "التحليل الكامل غير مفعّل على هذا الخادم.")
        if state["reason"] == "daily_budget_reached":
            raise ApiError(429, "daily_budget_reached", "التحليل الكامل متوقف لبقية اليوم؛ يمكن استخدام محرك ميزان.")
        raise ApiError(429, "user_daily_limit",
                       f"استُخدمت التحليلات الكاملة المتاحة لهذا المستخدم اليوم ({la.FULL_PER_VISITOR}).")

    @staticmethod
    def check_engine(engine):
        engine = (engine or DEFAULT_ENGINE).strip().lower() if isinstance(engine, str) or engine is None else engine
        if engine not in ENGINES:
            raise ApiError(400, "invalid_engine", "المحرك يجب أن يكون mizan أو claude أو auto.")
        return engine

    def engines(self, user="anonymous"):
        """The switcher's choices for this user: what each engine is, and whether it can be used now."""
        claude = self.claude_state(user)
        out = []
        for key in ("mizan", "auto", "claude"):
            item = {"id": key, **ENGINE_INFO[key], "default": key == DEFAULT_ENGINE}
            if key == "claude":
                item |= {"available": claude["available"], "reason": claude["reason"],
                         "remaining_today": claude["remaining_today"]}
            else:
                item |= {"available": True, "reason": None}
            if key == "auto":
                item["uses_claude"] = claude["available"]  # false: auto answers with Mizan's engine only
                item["rules"] = dict(AUTO)
            out.append(item)
        return {"default": DEFAULT_ENGINE, "engines": out}

    # -- consultations -----------------------------------------------------------------------

    def _store(self, c):
        now = time.time()
        with self.lock:
            for cid in [k for k, v in self.cases.items() if now - v.touched > CASE_TTL]:
                del self.cases[cid]
            if len(self.cases) >= MAX_CASES:
                oldest = min(self.cases.values(), key=lambda v: v.touched)
                del self.cases[oldest.id]
            c.touched = now
            self.cases[c.id] = c

    def _get(self, cid, user):
        with self.lock:
            c = self.cases.get(cid)
        if c is None or time.time() - c.touched > CASE_TTL:
            raise ApiError(404, "not_found", "لا توجد استشارة بهذا الرقم، أو انتهت مدتها.")
        if c.user != user:
            raise ApiError(404, "not_found", "لا توجد استشارة بهذا الرقم، أو انتهت مدتها.")
        c.touched = time.time()
        return c

    def create(self, description, engine="mizan", user="anonymous", on_event=None):
        text = clean_text(description, "description", required=True)
        engine = self.check_engine(engine)
        if engine == "claude":
            self.require_claude(user)
        c = Consultation(id=f"c_{uuid.uuid4().hex[:20]}", engine=engine, user=user, created=time.time())
        with c.lock:
            direct = la.direct_article_answer(self.library, text)
            if direct:  # "ما نص المادة 65 من نظام الإثبات؟": from the law library, no model call
                c.status, c.article = "article", self._article_lookup(text, direct)
            else:
                if engine == "claude":
                    info = la.bank_intake(self.library, text) or la.intake(self.client, self.library, c.conv, text)
                elif engine == "auto":
                    # a question-bank topic: its questions (free). Otherwise the case will likely go to Claude,
                    # so Claude writes the questions when it can; else the standard ones
                    info = la.bank_intake(self.library, text)
                    if info is None and self.claude_state(user)["available"]:
                        info = la.intake(self.client, self.library, c.conv, text)
                    if info is None:
                        info = la.bank_intake(self.library, text, no_claude=True)
                else:
                    info = la.bank_intake(self.library, text, no_claude=True)
                if info and info.needs_details:
                    c.pending, c.status = info, "questions"
                    c.understood = [{"question": k["question"], "answer": k["answer"]} for k in info.known]
                else:
                    case_text = la.case_with_answers(info, {}) if info and info.known else text
                    self._paper(c, case_text, info, {}, engine, "case", on_event)
            self._store(c)
            return self.view(c)

    def get(self, cid, user="anonymous"):
        c = self._get(cid, user)
        return self.view(c)

    def answer(self, cid, user="anonymous", answers=None, extra="", city="", skip=False, engine=None, on_event=None):
        c = self._get(cid, user)
        with c.lock:
            return self._answer_kept(c, answers, extra, city, skip, engine, on_event)

    def _answer_kept(self, c, answers, extra, city, skip, engine, on_event):
        """_answer, keeping the questions when the paper fails (an error, or the caller gone mid-stream):
        the same answers can be sent again, or with another engine."""
        asked, status = c.pending, c.status
        try:
            return self._answer(c, answers, extra, city, skip, engine, on_event)
        except BaseException:
            c.pending, c.status = asked, status
            raise

    def _answer(self, c, answers, extra, city, skip, engine, on_event):
        if c.pending is None:
            raise ApiError(409, "no_pending_questions", "لا توجد أسئلة تنتظر الإجابة في هذه الاستشارة.")
        engine = self.check_engine(engine or c.engine)
        if engine == "claude":
            self.require_claude(c.user)
        info = c.pending
        given = {} if skip else self._parse_answers(answers, info.questions)
        extra, city = clean_text(extra, "extra"), clean_text(city, "city", limit=80)
        if city:
            info.city = la.find_city(city) or city
        case_text = la.case_with_answers(info, given, extra, city)
        c.pending = None
        # Claude-written questions get one follow-up check when the case is still unclear (a small paid call);
        # question-bank topics go straight to the paper
        follow_up = (engine == "claude" and not info.topic) or (
            engine == "auto" and not info.topic and not info.standard and self.claude_state(c.user)["available"])
        if follow_up and not skip and info.round < la.MAX_INTAKE_ROUNDS and la.answered_anything(given, extra):
            follow = la.intake(self.client, self.library, c.conv, case_text, round=info.round + 1)
            follow.usage = info.usage + follow.usage
            if not follow.queries:
                follow.queries, follow.area = info.queries, info.area or follow.area
            follow.topic, follow.categories = info.topic, info.categories
            follow.city = info.city or follow.city
            if follow.needs_details:
                c.pending, c.status = follow, "questions"
                return self.view(c)
            info, given = follow, {}
        self._paper(c, case_text, info, given, engine, "case", on_event)
        return self.view(c)

    @staticmethod
    def _parse_answers(answers, questions):
        """{index: text} from a list (in question order) or an object keyed by index ("0", "1", ...)."""
        if answers is None:
            return {}
        if isinstance(answers, list):
            pairs = list(enumerate(answers))
        elif isinstance(answers, dict):
            pairs = []
            for k, v in answers.items():
                try:
                    pairs.append((int(k), v))
                except (TypeError, ValueError):
                    raise ApiError(400, "invalid_answers", "مفاتيح answers أرقام الأسئلة (index).")
        else:
            raise ApiError(400, "invalid_answers", "answers قائمة أو كائن مفاتيحه أرقام الأسئلة.")
        out = {}
        for i, v in pairs:
            if not 0 <= i < len(questions):
                raise ApiError(400, "invalid_answers", f"لا يوجد سؤال برقم {i}.")
            out[i] = clean_text(v, f"answers[{i}]")
        return out

    def message(self, cid, user="anonymous", text="", engine=None, on_event=None):
        """A follow-up question about the same case (or more details while questions are pending)."""
        c = self._get(cid, user)
        text = clean_text(text, "text", required=True)
        with c.lock:
            if c.pending is not None:  # typed instead of answering: taken as more details
                return self._answer_kept(c, {}, text, "", False, engine, on_event)
            engine = self.check_engine(engine or c.engine)
            direct = la.direct_article_answer(self.library, text)
            if direct:
                c.article = self._article_lookup(text, direct)
                return self.view(c)
            if engine == "claude":
                self.require_claude(c.user)
            self._paper(c, text, None, None, engine, "follow_up", on_event)
            return self.view(c)

    def upgrade(self, cid, user="anonymous", on_event=None):
        """Claude's full analysis of the case that Mizan's own engine answered last."""
        c = self._get(cid, user)
        with c.lock:
            if c.case is None or c.upgraded:
                raise ApiError(409, "nothing_to_upgrade", "لا توجد ورقة من محرك ميزان لترقيتها في هذه الاستشارة.")
            self.require_claude(c.user)
            self._paper(c, *c.case, "claude", "upgrade", on_event)
            c.upgraded = True
            return self.view(c)

    # -- the paper ---------------------------------------------------------------------------

    def coverage(self, turn, kind):
        """(signals, missing): what Mizan's library holds for this case, and which AUTO rules it fails."""
        learned_steps = sum(1 for s in self.engine.learned(turn).get("steps", [])
                            if s.get("support", 0) >= own_engine.MIN_SUPPORT)
        signals = {"topic": turn.topic or None, "judgments": len(turn.hits), "articles": len(turn.articles),
                   "learned_steps": learned_steps, "library_gaps": len(turn.gaps), "own_model": kind == "own_model"}
        missing = []
        if AUTO["require_topic"] and not turn.topic:
            missing.append("no_topic")
        if len(turn.hits) < AUTO["min_judgments"]:
            missing.append("few_judgments")
        if len(turn.articles) < AUTO["min_articles"]:
            missing.append("few_articles")
        if learned_steps < AUTO["min_learned_steps"]:
            missing.append("few_learned_steps")
        if turn.gaps and not AUTO["allow_library_gaps"]:
            missing.append("library_gap")
        return signals, missing

    def _route_follow_up(self, c):
        """In auto, a follow-up goes to the engine that wrote the case's paper (or its upgrade)."""
        last = next((p for p in reversed(c.papers) if p["purpose"] != "follow_up"), None)
        if not last or last["engine"] != "claude":
            return "mizan", "same_as_case"
        state = self.claude_state(c.user)
        return ("claude", "same_as_case") if state["available"] else ("mizan", state["reason"])

    def _paper(self, c, case_text, info, answers, engine, purpose, on_event=None):
        lib = self.library
        mode, route = engine, None
        if mode == "auto" and purpose == "follow_up":
            engine, reason = self._route_follow_up(c)
            route = {"mode": "auto", "chosen": engine, "reason": reason, "missing": [], "signals": None}
        turn = la.retrieve(lib, c.conv, case_text, k=5, client=self.client if engine == "claude" else None, info=info)
        facts = la.case_facts(info, answers)
        topic = info.topic if info else ""
        own = None  # Mizan's paper, when written before the decision
        if engine == "auto":
            c.conv.questions.append(turn.question)
            own = self.engine.report(c.conv, turn, facts, topic, c.own_turns)
            signals, missing = self.coverage(turn, own[1])
            if own[1] == "own_model" or not missing:
                engine, reason = "mizan", "own_model" if own[1] == "own_model" else "covered"
            else:
                state = self.claude_state(c.user)
                engine, reason = ("claude", "not_covered") if state["available"] else ("mizan", state["reason"])
            if engine == "claude":
                c.conv.questions.pop()  # stream_answer records the question itself
            route = {"mode": "auto", "chosen": engine, "reason": reason, "missing": missing, "signals": signals}
        if route is None:
            route = {"mode": mode, "chosen": engine, "reason": "upgrade" if purpose == "upgrade" else "requested",
                     "missing": [], "signals": None}
        if on_event:
            on_event("progress", {"stage": "writing", "engine": engine, "reason": route["reason"],
                                  "articles": len(turn.articles), "judgments": len(turn.hits)})
        if engine == "claude":
            text, drawn = "", 0.0
            try:
                for chunk in la.stream_answer(self.client, c.conv, turn):
                    text += chunk
                    if on_event and time.time() - drawn > 0.5:
                        partial = la.verify_citations(la.parse_partial_json(text), turn, lib)
                        if partial:
                            on_event("partial", {"report": public_report(partial)})
                        drawn = time.time()
            except la.AssistantError as e:
                if mode != "auto":
                    raise ApiError(502, "claude_failed", str(e))
                engine, route["chosen"], route["reason"] = "mizan", "mizan", "claude_failed"  # Mizan's paper instead
                if on_event:
                    on_event("progress", {"stage": "fallback", "engine": "mizan", "reason": "claude_failed"})
            else:
                report = la.verify_citations(la.parse_partial_json(text), turn, lib)
                la.count_full_analysis(c.user)
                kind = "claude"
        claude = engine == "claude"
        if not claude:
            if own is None or route["reason"] == "claude_failed":  # (auto already recorded it, unless it went to Claude)
                c.conv.questions.append(turn.question)  # follow-ups keep their subject
            if own is None:
                own = self.engine.report(c.conv, turn, facts, topic, c.own_turns)
            report, kind, sent = own
            if kind == "own_model":
                c.own_turns.append({"user": sent, "assistant": json.dumps(public_report(report), ensure_ascii=False)})
        refs = {n: lib.by_id[cid] for cid, n in c.conv.refs.items() if cid in lib.by_id}
        area_label = AREA_LABELS.get(turn.area, "")
        notes = list(turn.gaps) + ([la.STOP_NOTES[turn.stop_reason]] if turn.stop_reason in la.STOP_NOTES else [])
        picks = la.suggest_lawyers(self.lawyers, turn.area, turn.city)
        paper_html = rv.paper(report, turn, lib, refs, area_label, kind="library" if kind == "library" else "analysis")
        paper = {
            "n": len(c.papers) + 1,
            "purpose": purpose,  # case | follow_up | upgrade
            "engine": "claude" if claude else "mizan",
            "kind": kind,        # claude | own_model | library
            "routing": route,    # which engine was asked for, which wrote it, and why
            "report": public_report(report),
            "html": f'<div class="mizan" dir="rtl" lang="ar">{paper_html}</div>',
            "lawyers_html": (f'<div class="mizan" dir="rtl" lang="ar">{rv.lawyer_cards(picks, area_label or "قضايا عامة", turn.city)}</div>'
                             if picks else ""),
            "sources": self._sources(turn),
            "lawyers": [{k: x.get(k) for k in LAWYER_FIELDS if k in x} for x in picks],
            "lawyers_are_examples": self.lawyers_are_examples,
            "topic": topic, "area": turn.area, "area_label": area_label, "city": turn.city,
            "notes": notes,
            "cost_usd": round(turn.cost, 4),
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        c.papers.append(paper)
        c.status = "answered"
        c.case = None if claude else (case_text, info, answers)
        if not claude:
            c.upgraded = False
        if on_event:
            on_event("paper", {"n": paper["n"]})

    def _sources(self, turn):
        return {
            "articles": [{"law": a["law"], "number": a["number"], "label": a.get("article"), "status": a.get("status"),
                          "law_status": a.get("law_status"), "text": a["text"], "url": a.get("url"),
                          "why": why} for a, why in turn.articles],
            "judgments": [{"ref": ref, "id": case["id"], "title": case["title"], "category": case.get("category"),
                           "court": case.get("court"), "city": case.get("city"), "date_hijri": case.get("date_hijri"),
                           "citation": case.get("citation"), "url": case.get("url") or None,
                           "summary": case.get("summary"),
                           "outcome": self.engine.outcome(case).get("label") or None} for ref, case, _ in turn.hits],
        }

    def _article_lookup(self, text, answer):
        return {"text": answer, "articles": [
            {"law": a["law"], "number": a["number"], "status": a.get("status"), "text": a["text"], "url": a.get("url")}
            for a in self.library.cited_articles(text)[:3]]}

    def view(self, c):
        """The consultation as the API returns it (always the same shape)."""
        info = c.pending
        state = self.claude_state(c.user)
        last = c.papers[-1] if c.papers else None
        return {
            "id": c.id,
            "engine": c.engine,
            "status": c.status,
            "created": datetime.datetime.fromtimestamp(c.created).isoformat(timespec="seconds"),
            "round": info.round if info else None,
            "question_source": (None if info is None else "bank" if info.topic else "standard" if info.standard
                                else "claude"),
            "topic": (info.topic if info else last["topic"] if last else "") or "",
            "understood": c.understood if info else [],
            "questions": [{"index": i, "question": q["question"], "why": q.get("why", ""),
                           "options": q.get("options") or []} for i, q in enumerate(info.questions)] if info else [],
            "papers": c.papers,
            "article": c.article,
            "upgrade_available": bool(last and last["engine"] == "mizan" and c.case and not c.upgraded
                                      and state["available"]),
            "claude": state,
        }

    # -- library -----------------------------------------------------------------------------

    def health(self):
        return {"ok": True,
                "engines": {"mizan": {"available": True, "own_model": self.engine.own_model,
                                      "trained": self.engine.manifest.get("trained_at")},
                            "claude": {"available": self.client is not None, "model": la.MODEL},
                            "auto": {"available": True, "rules": dict(AUTO)}},
                "default_engine": DEFAULT_ENGINE,
                "library": {"laws": len(self.library.laws), "articles": len(self.library.articles),
                            "judgments": len(self.library.cases), "topics": len(self.library.topics)},
                "lawyers": {"count": len(self.lawyers), "examples": self.lawyers_are_examples}}

    def search(self, q, kind="all", k=10):
        q = clean_text(q, "q", required=True, limit=300)
        k = max(1, min(int(k), 30))
        out = {}
        if kind in ("all", "judgments"):
            out["judgments"] = [{"id": c["id"], "title": c["title"], "category": c.get("category"), "court": c.get("court"),
                                 "date_hijri": c.get("date_hijri"), "citation": c.get("citation"),
                                 "url": c.get("url") or None, "summary": c.get("summary"), "score": round(s, 3),
                                 "outcome": self.engine.outcome(c).get("label") or None}
                                for c, s in self.library.search(q, k=k)]
        if kind in ("all", "articles"):
            out["articles"] = [{"law": a["law"], "number": a["number"], "status": a.get("status"), "text": a["text"],
                                "url": a.get("url"), "score": round(s, 3)}
                               for a, s in self.library.search_articles(q, k=k, floor_ratio=0.3)]
        return out

    def laws(self):
        counts = {}
        for a in self.library.articles:
            counts[a["law"]] = counts.get(a["law"], 0) + 1
        return [{"law": law, "articles": counts[law], "repealed_note": self.library.repealed.get(law)}
                for law in self.library.laws]

    def lawyers_for(self, area="", city=""):
        picks = la.suggest_lawyers(self.lawyers, clean_text(area, "area", limit=40), clean_text(city, "city", limit=80),
                                   n=10)
        return {"lawyers": [{k: x.get(k) for k in LAWYER_FIELDS if k in x} for x in picks],
                "examples": self.lawyers_are_examples}
