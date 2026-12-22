"""Mizan's own engine: consultation papers without the Claude API, at no cost per case.

It writes the same paper as Claude (legal_assistant.REPORT_SCHEMA), so an app shows both the same way:

1. Library paper (always available). Built from the law library, the court rulings and what training
   learned (model/, see train.py):
   - the facts the ruling turns on (question bank), the person's answers, and the article behind each;
   - the time limits in those articles;
   - the closest rulings, each with its outcome and the court's own words (learned from the judgments);
   - steps, documents and "what changes if" notes learned from papers written by the platform's lawyers
     on the same topic (training/lawyer_cases.jsonl). An item is kept only once it recurs in at least
     MIN_SUPPORT papers, and only in its general wording.
   It gives no assessment of the person's position: that needs a model that reads their facts.

2. Own model (when MIZAN_OWN_MODEL_URL is set). A model the platform trains on its own data (the lawyers'
   papers exported by train.py, never Claude's answers) and serves behind an OpenAI-compatible chat
   endpoint (vLLM, TGI, llama.cpp...). It gets the same instructions and sources, and its citations
   are checked the same way. If it fails, the library paper is used.
"""
import json
import os
import re
import urllib.request
from pathlib import Path

import legal_assistant as la

OWN_MODEL_URL = os.environ.get("MIZAN_OWN_MODEL_URL", "").rstrip("/")   # e.g. http://gpu-host:8000/v1
OWN_MODEL_NAME = os.environ.get("MIZAN_OWN_MODEL_NAME", "mizan")
OWN_MODEL_KEY = os.environ.get("MIZAN_OWN_MODEL_KEY", "")
OWN_MODEL_TIMEOUT = float(os.environ.get("MIZAN_OWN_MODEL_TIMEOUT", "240"))
MIN_SUPPORT = int(os.environ.get("MIZAN_MIN_SUPPORT", "2"))  # papers an item must recur in to be reused

# ---------------------------------------------------------------------------
# Court outcomes (trained from the judgments by train.py; computed here when model/ is missing)
# ---------------------------------------------------------------------------

N = la.normalize


def _patterns(*phrases):
    return [N(p) for p in phrases]


# The ruling clause is read in the normalized text (ى→ي, ة→ه): «المدعى عليه» (defendant) becomes «المدعي عليه»,
# still told apart from «المدعي» (claimant) by the «عليه» that follows.
_AGAINST = _patterns("برد الدعوى", "رد الدعوى", "برد دعوى", "رد دعوى", "رد دعوا", "رددت دعوى", "رددت دعوا", "رددت الدعوى",
                     "رد القاضي دعوى", "برد طلب", "رد طلب", "برد مطالبة", "رد مطالبة", "بصرف النظر", "صرف النظر",
                     "صرفت النظر", "بعدم استحقاق", "عدم استحقاق", "برفض", "رفض الدعوى", "رفض دعوى", "لعدم الاستحقاق")
_NOT_HEARD = _patterns("عدم قبول", "عدم سماع", "بعدم الاختصاص", "عدم اختصاص", "بعدم جواز نظر", "انقضاء الخصومة")
_DEFENDANT_BOUND = _patterns("إلزام المدعى عليه", "ألزم المدعى عليه", "ألزم القاضي المدعى عليه", "ألزم المدعى عليها",
                             "ألزمت المدعى عليه", "ألزمت المدعى عليها", "إلزام شركة", "إلزام مؤسسة",
                             "وحكم على المدعى عليه", "وحكم على المدعى عليها")
_FOR = _DEFENDANT_BOUND + _patterns("حكم القاضي على", "حكم القاضي حضوريا على", "حكم القاضي غيابيا على", "وحكم على",
                                    "وحكم حضوريا على", "وحكم غيابيا على", "حكمت على", "حكمت عليه", "حكمت عليها",
                                    "بفسخ", "فسخ القاضي", "قررت فسخ", "أبطل القاضي", "بعدم صحة", "ببطلان", "بصحة",
                                    "بنقل", "بتسليم", "أن يدفع", "أن تدفع", "أن يعيد", "أن تعيد", "أن يسلم", "أن تسلم",
                                    "بإلزام", "بإعادة", "بأحقية", "بثبوت", "ألزم القا", "قبول إيداع", "اعتماد",
                                    "تعيين", "بإخلاء", "بتعويض")
_FINDING = _patterns("ثبت لدى القاضي", "ثبت لدي", "فقد ثبت")  # a finding for the claimant, weaker than a ruling
_PART = _patterns("ما زاد", "ما عدا", "سوى ذلك", "باقي الطلبات", "بقية الطلبات", "سائر الطلبات")
_NEGATED = re.compile(N("لم يثبت لدى القاضي|لم يثبت لدي|فلم يثبت|عدم ثبوت|لعدم ثبوت"))
_CLAUSE_START = re.compile(N("لذا|ولذا|ولذلك|لذلك"))
_CLAUSE_FIRST = re.compile(N("حكم القاضي|قرر القاضي|ألزم القا|ثبت لدى القاضي|قضى القاضي|حكمت الدائرة|قررت الدائرة"))
_CLAUSE_END = re.compile(N("فاعترض|ثم صدق|وصدق|، وأفهم|وأفهم|فقنع|فقرر|وبالله التوفيق"))
_SETTLED = re.compile(r"(?:^|\s)(?:ال|ب|و)?صلح")  # «صلحاً», «إثبات صلح», not «المصلحة»
_AFFIRMED = re.compile(N("صدق الحكم|صادقت|وصدق"))
_RULING = re.compile(r"حكمت|قضت الدائره|قررت الدائره")
_LEAD = re.compile(r"لذلك كله|لذا|ولما سبق|ولجميع ما تقدم|ولما تقدم|فبناء علي|وبناء علي|ولما ذكر")
_TAIL = re.compile(r"وبعرض|فقرر|وافهمت|وبالله التوفيق|والله الموفق|وصلي الله")

OUTCOMES = {  # label -> (short name, sentence)
    "for": ("للمدعي", "قُضي فيها للمدعي"),
    "partly": ("للمدعي جزئياً", "قُضي فيها للمدعي ببعض طلباته"),
    "against": ("رفض الدعوى", "رُفضت فيها الدعوى"),
    "not_heard": ("عدم القبول لسبب إجرائي", "لم تُقبل الدعوى فيها لسبب إجرائي"),
    "settled": ("صلح", "انتهت بصلح بين الطرفين"),
}


def ruling_excerpt(case):
    """The court's ruling in its own words: the portal's ruling field, or for a 1435 judgment the
    sentence around «حكمت» (from «لذلك كله / لذا ...» to «وبعرض الحكم ...»). "" if not found."""
    if case.get("ruling"):
        return case["ruling"].strip()[:600]
    text = case.get("text") or ""
    norm, where = la.normalize_map(text)
    m = _RULING.search(norm)
    if not m:
        return ""
    leads = [x for x in _LEAD.finditer(norm, max(0, m.start() - 420), m.start())]
    start = leads[-1].start() if leads else max(0, m.start() - 240)
    tail = _TAIL.search(norm, m.end(), m.end() + 320)
    end = tail.start() if tail else min(len(norm), m.end() + 220)
    if not leads:  # start at a word boundary
        space = norm.find(" ", start)
        start = space + 1 if 0 <= space < m.start() else start
    return text[where[start]:where[max(start, end - 1)] + 1].strip(" ،,.")


def classify_ruling(clause):
    """Outcome of one ruling clause (normalized text), or "". The first ruling verb decides: a claim
    granted and the rest refused is "partly"; a claim refused is "against", unless the defendant is
    then bound to something (an order binding the claimant does not count)."""
    if not clause:
        return ""
    plain = _NEGATED.sub(" ", clause)  # «فلم يثبت لدى القاضي» is no finding for the claimant
    first = lambda patterns, text: min((text.find(p) for p in patterns if p in text), default=-1)
    at_for, at_against = first(_FOR, plain), first(_AGAINST, clause)
    if at_for < 0 and at_against < 0:
        if any(p in clause for p in _NOT_HEARD):
            return "not_heard"
        return "for" if any(p in plain for p in _FINDING) else ""
    if at_against < 0:
        return "partly" if any(p in clause for p in _PART) else "for"
    if at_for < 0:
        return "against"
    if at_for < at_against:
        return "partly"
    rest = plain[at_against:]
    return "partly" if any(p in rest for p in _DEFENDANT_BOUND) else "against"


def _summary_clauses(summary):
    """The MoJ summary's ruling clauses, last first: «لذا فقد حكم القاضي برد الدعوى، فاعترض...»."""
    norm = N(summary or "")
    starts = [m.start() for m in _CLAUSE_START.finditer(norm)][::-1]
    first = _CLAUSE_FIRST.search(norm)
    if first:
        starts.append(first.start())
    for s in starts:
        end = _CLAUSE_END.search(norm, s + 4)
        yield norm[s:end.start() if end else len(norm)]


def judgment_outcome(case):
    """{"label", "excerpt", "affirmed"}: label in OUTCOMES, or "" when the wording is not clear enough.
    Read from the portal's outcome-worded titles and ruling field, or from the MoJ summary of a 1435
    judgment (its last ruling clause), then from the ruling in the judgment's text."""
    excerpt = ruling_excerpt(case)
    title = N(case.get("title") or "")
    summary = case.get("summary") or ""
    affirmed = bool(case.get("appeal_court")) or bool(_AFFIRMED.search(N(summary)))
    label = ""
    if _SETTLED.search(title):
        label = "settled"
    elif case.get("source") == "moj_portal":  # portal titles state the outcome (1435 titles state the claim)
        if title.startswith(N("رفض")):
            label = "against"
        elif title.startswith(N("إلزام")):
            label = "partly" if N("ورفض") in title else "for"
        elif title.startswith((N("عدم قبول"), N("عدم سماع"), N("عدم اختصاص"))):
            label = "not_heard"
        elif N("جزئي") in title:
            label = "partly"
        else:
            label = classify_ruling(N(case.get("ruling") or excerpt))
    else:
        for clause in _summary_clauses(summary):
            label = classify_ruling(clause)
            if label:
                break
        label = label or classify_ruling(N(excerpt))
    return {"label": label, "excerpt": excerpt, "affirmed": affirmed and case.get("source") != "moj_portal"}


# ---------------------------------------------------------------------------
# Text helpers for learned items
# ---------------------------------------------------------------------------

def words(text):
    return {w for w in la._words(text) if len(w) > 2}


def similarity(a, b):
    """Overlap of two texts' words (0..1), relative to the shorter one."""
    A, B = words(a), words(b)
    return len(A & B) / max(1, min(len(A), len(B))) if A and B else 0.0


_PERSONAL = re.compile(r"[\d٠-٩]")  # amounts, dates and plate numbers belong to one person's case


def general(text):
    """True when a learned sentence carries no case-specific numbers."""
    return not _PERSONAL.search(text or "")


def arabic_count(n, one, two, few, many):
    return one if n == 1 else two if n == 2 else f"{n} {few}" if n < 11 else f"{n} {many}"


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

class OwnEngine:
    def __init__(self, library, model_dir):
        self.library = library
        self.model_dir = Path(model_dir)
        self.outcomes, self.knowledge, self.manifest = {}, {}, {}
        self.reload()

    def reload(self):
        """Read model/ (written by train.py). Missing files mean: not trained yet."""
        def read(name, default):
            try:
                return json.loads((self.model_dir / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return default
        self.outcomes = read("outcomes.json", {}).get("judgments", {})
        self.knowledge = read("knowledge.json", {}).get("topics", {})
        self.manifest = read("manifest.json", {})

    @property
    def own_model(self):
        return bool(OWN_MODEL_URL)

    def outcome(self, case):
        """{"label", "excerpt", "affirmed"}, from model/outcomes.json (train.py) or read now."""
        return self.outcomes.get(case["id"]) or judgment_outcome(case)

    # -- the paper -------------------------------------------------------------------------

    def report(self, conv, turn, facts, topic, history=None):
        """(report, kind, sent): kind "own_model" when the trained model wrote it (sent = the text it got,
        for the next turn's history), else "library" (sent = "")."""
        self._reload_if_trained()
        if self.own_model:
            try:
                report, sent = self.own_model_report(conv, turn, history or [])
                if report:
                    return report, "own_model", sent
            except Exception:
                pass  # the library paper still answers
        return self.library_report(turn, facts, topic), "library", ""

    def _reload_if_trained(self):
        """Pick up a new training run (train.py rewrites model/manifest.json) without a restart."""
        try:
            stamp = (self.model_dir / "manifest.json").stat().st_mtime
        except OSError:
            return
        if stamp != getattr(self, "_stamp", None):
            self._stamp = stamp
            self.reload()

    def topic_key(self, turn):
        return turn.topic or (f"area:{turn.area}" if turn.area else "")

    def learned(self, turn):
        return self.knowledge.get(self.topic_key(turn), {})

    def add_learned_articles(self, turn):
        """Articles the lawyers' papers cited (verified) for this topic in at least MIN_SUPPORT papers, added
        to the case's articles so they are shown, searched for time limits and sent to the own model."""
        have = {a["id"] for a, _ in turn.articles}
        for ref in self.learned(turn).get("articles", []):
            if ref.get("support", 0) < MIN_SUPPORT or len(turn.articles) >= la.MAX_ARTICLES + 2:
                continue
            a = self.library.article_at.get((ref["law"], ref["number"]))
            if a and a["id"] not in have:
                turn.articles.append((a, "learned"))
                have.add(a["id"])

    def library_report(self, turn, facts, topic):
        self.add_learned_articles(turn)
        knowledge = self.learned(turn)
        facts = facts or []
        report = {"title": topic or "مسألتك", "assessment": {"level": "none", "reason": ""}, "summary": "",
                  "law": [], "courts": [], "calculations": [], "unknowns": [], "steps": [], "strengths": [],
                  "weaknesses": [], "documents": [], "lawyer": ""}

        # what the ruling turns on, with the article behind each fact
        report["facts"] = [{"question": f["question"], "answer": f["answer"], "source": f["source"], "why": f["why"],
                            "articles": [{"law": a["law"], "number": a["number"]} for a in f["articles"]]}
                           for f in facts]
        report["deadlines"] = [{"law": a["law"], "number": a["number"], "clause": clause}
                               for a, clause in la.deadlines(turn)]
        # articles not tied to a fact (no question-bank topic, or found by search) as law points
        tied = {(a["law"], a["number"]) for f in facts for a in f["articles"]}
        for a, why in turn.articles:
            if (a["law"], a["number"]) not in tied and (not facts or why in ("learned", "procedure")):
                report["law"].append({"explain": f"نص ذو صلة بمسألتك: المادة {a['number']} من {a['law']}.",
                                      "articles": [{"law": a["law"], "number": a["number"],
                                                    "quote": " ".join(a["text"].split()[:14])}],
                                      "general_knowledge": False})

        # the closest rulings: outcome and the court's own words
        tally = {}
        for ref, case, _ in turn.hits:
            o = self.outcome(case)
            label, excerpt = o.get("label", ""), o.get("excerpt", "")
            if label:
                tally[label] = tally.get(label, 0) + 1
            head = case["title"] + (f": {OUTCOMES[label][1]}" if label else "") + (
                "، وصدّقته محكمة الاستئناف." if o.get("affirmed") and label else ".")
            body = (case.get("summary") or "").strip()
            if len(body) > 420:
                body = body[:400].rsplit(" ", 1)[0] + "…"
            said = f" منطوق الحكم: «{excerpt[:300].rsplit(' ', 1)[0] if len(excerpt) > 300 else excerpt}»" if excerpt else ""
            report["courts"].append({"explain": f"{head} {body}{said}".strip(), "judgments": [ref],
                                     "outcome": label})

        # learned from the lawyers' papers on this topic
        unanswered = [f for f in facts if not f["answer"]]
        for f in unanswered:
            effect = next((e for e in knowledge.get("effects", []) if e.get("support", 0) >= MIN_SUPPORT
                           and similarity(e["question"], f["question"]) >= 0.6), None)
            if effect:
                report["unknowns"].append({"fact": f["question"], "effect": effect["effect"]})
        report["steps"] = [{"action": s["action"], "detail": s.get("detail", ""), "deadline": s.get("deadline", "")}
                           for s in knowledge.get("steps", []) if s.get("support", 0) >= MIN_SUPPORT][:6]
        report["documents"] = [d["text"] for d in knowledge.get("documents", [])
                               if d.get("support", 0) >= MIN_SUPPORT][:10]

        # the opening, honest about what this paper is
        if facts:
            summary = ("أعدّ ميزان هذه الورقة من مكتبته، دون تحليل آلي لوقائعك ودون تقدير لموقفك: ما يتوقف عليه الحكم "
                       "في مسألتك وإجاباتك عنه، ونص المادة التي يستند إليها كل أمر، والمدد التي يجب ألا تفوتك.")
        elif turn.articles or turn.hits:
            summary = "أعدّ ميزان هذه الورقة من مكتبته دون تحليل آلي لوقائعك: المواد النظامية والأحكام المتصلة بمسألتك."
        else:
            summary = "لم يجد ميزان في مكتبته مواد نظامية أو أحكاماً متصلة بمسألتك بعد."
        if turn.hits:
            n = len(turn.hits)
            found = arabic_count(n, "حكم واحد قريب", "حكمان قريبان", "أحكام قريبة", "حكماً قريباً")
            parts = [f"{OUTCOMES[k][0]} ({v})" for k, v in sorted(tally.items(), key=lambda kv: -kv[1])]
            summary += f" وفي مكتبته {found} من مسألتك" + (f"؛ نتيجتها: {'، '.join(parts)}." if parts else ".")
        report["summary"] = summary
        if facts or turn.hits:
            report["lawyer"] = ("لتحليل كامل لوقائعك وتقدير لموقفك وخطوات مفصلة لقضيتك، يمكنك عرضها على أحد محامي ميزان "
                                "المقترحين أدناه.")
        return report

    # -- the own model ---------------------------------------------------------------------

    def own_model_report(self, conv, turn, history):
        """The paper written by the own model from the same sources Claude gets (see train.py export)."""
        self.add_learned_articles(turn)
        content, _ = la.user_content(conv, turn)
        messages = [{"role": "system", "content": la.SYSTEM_PROMPT}]
        for h in history:
            messages += [{"role": "user", "content": h["user"]}, {"role": "assistant", "content": h["assistant"]}]
        sent = "\n\n".join(b["text"] for b in content)
        messages.append({"role": "user", "content": sent})
        report = la.parse_partial_json(ask_own_model(messages) or "")
        if not isinstance(report, dict) or not report.get("summary"):
            return None, sent
        return la.verify_citations(report, turn, self.library), sent


def ask_own_model(messages):
    """The own model's answer (text) to chat messages, from an OpenAI-compatible endpoint
    (MIZAN_OWN_MODEL_URL + /chat/completions), constrained to the paper's JSON schema."""
    body = {"model": OWN_MODEL_NAME, "messages": messages, "temperature": 0.2, "max_tokens": 8000,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "consultation_paper", "schema": la.REPORT_SCHEMA}}}
    headers = {"Content-Type": "application/json"}
    if OWN_MODEL_KEY:
        headers["Authorization"] = f"Bearer {OWN_MODEL_KEY}"
    request = urllib.request.Request(f"{OWN_MODEL_URL}/chat/completions", data=json.dumps(body).encode("utf-8"),
                                     headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=OWN_MODEL_TIMEOUT) as response:
        data = json.loads(response.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]
