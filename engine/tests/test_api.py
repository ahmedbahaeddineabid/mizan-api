"""Offline tests of Mizan's API. Never contacts Anthropic: Claude is played by tests/mock_api.py.

  python tests/test_api.py

Covers the HTTP API with Mizan's own engine, keys, the Claude engine (questions, streamed paper, upgrade,
limits), the own-model slot (a stand-in OpenAI-compatible endpoint), and training from lawyers' papers.
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = HERE.parent
TMP = Path(tempfile.mkdtemp(prefix="mizan-api-test-"))
os.environ["MIZAN_ENV_FILE"] = ""  # ignore .env: nothing here may reach the real API
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("MIZAN_OWN_MODEL_URL", None)
os.environ["MIZAN_USAGE_LOG"] = str(TMP / "usage.jsonl")
os.environ["MIZAN_VISITS_FILE"] = str(TMP / "visits.json")
os.environ["MOCK_UNCLEAR_ROUNDS"] = "1"
sys.path.insert(0, str(API))
sys.path.insert(0, str(HERE))

import server  # noqa: E402
import engine as own  # noqa: E402
import legal_assistant as la  # noqa: E402
import train  # noqa: E402
from service import Service  # noqa: E402
import mock_api  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def start(handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{httpd.server_port}"


def call(base, method, path, body=None, user="u1", key=None, accept=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if user:
        req.add_header("X-User-Id", user)
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    if accept:
        req.add_header("Accept", accept)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw, status, ctype = r.read(), r.status, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raw, status, ctype = e.read(), e.code, e.headers.get("Content-Type", "")
    text = raw.decode("utf-8")
    return status, (json.loads(text) if "json" in ctype else text)


def events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines.get("data", "null"))))
    return out


CAR = "اشتريت سيارة مستعملة من معرض قبل أسبوعين وظهر فيها عيب في القير والمعرض رفض يرجعها"


def test_own_engine_over_http(base):
    status, health = call(base, "GET", "/v1/health", user=None)
    check("health: ok, library loaded, claude off without a key",
          status == 200 and health["library"]["articles"] > 1000 and not health["engines"]["claude"]["available"])
    status, v = call(base, "POST", "/v1/consultations", {"description": CAR})
    check("start: the bank's questions, with reasons, after the facts read from the description",
          status == 200 and v["status"] == "questions" and v["question_source"] == "bank" and v["questions"]
          and all(q["why"] for q in v["questions"]) and v["understood"], v if status != 200 else "")
    cid = v["id"]
    status, _ = call(base, "GET", f"/v1/consultations/{cid}", user="someone-else")
    check("another user cannot read the consultation", status == 404)
    answers = ["لا، عيب خفي لا يظهر إلا بالاستعمال"] + [""] * (len(v["questions"]) - 1)
    status, v = call(base, "POST", f"/v1/consultations/{cid}/answers", {"answers": answers, "city": "الرياض"})
    paper = v["papers"][-1] if status == 200 and v.get("papers") else {}
    report = paper.get("report") or {}
    check("answers: a library paper, no cost", status == 200 and v["status"] == "answered" and paper["engine"] == "mizan"
          and paper["kind"] == "library" and paper["cost_usd"] == 0)
    check("paper: facts with their articles, and the person's answer",
          any(f["answer"].startswith("لا، عيب خفي") and f["articles"] for f in report.get("facts", [])))
    check("paper: rulings with learned outcomes, and no assessment of the person's position",
          report.get("courts") and any(c.get("outcome") for c in report["courts"])
          and report["assessment"]["level"] == "none")
    check("paper: html, sources, lawyers (examples flagged), city",
          'class="paper"' in paper.get("html", "") and paper["sources"]["articles"] and paper["sources"]["judgments"]
          and paper["lawyers"] and paper["lawyers_are_examples"] and paper["city"] == "الرياض")
    status, page = call(base, "GET", f"/v1/consultations/{cid}/paper.html")
    check("paper.html: a full page with the stylesheet", status == 200 and "<html" in page and ".paper" in page)
    status, again = call(base, "POST", f"/v1/consultations/{cid}/answers", {"answers": []})
    check("answering twice: 409 no_pending_questions", status == 409 and again["error"]["code"] == "no_pending_questions")
    status, v = call(base, "POST", f"/v1/consultations/{cid}/messages", {"text": "وهل لي تعويض عن أجرة سيارة بديلة؟"})
    check("follow-up: a second paper", status == 200 and len(v["papers"]) == 2 and v["papers"][1]["purpose"] == "follow_up")
    status, err = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "claude"})
    check("claude without a key: 503 claude_not_configured", status == 503 and err["error"]["code"] == "claude_not_configured")
    status, v = call(base, "POST", "/v1/consultations", {"description": "ما نص المادة 65 من نظام الإثبات؟"})
    check("article lookup: answered from the library", status == 200 and v["status"] == "article"
          and v["article"]["articles"][0]["number"] == 65)
    status, found = call(base, "GET", "/v1/search?q=%D8%B1%D8%AF%20%D8%B9%D8%B1%D8%A8%D9%88%D9%86&k=3")
    check("search: rulings with outcomes and articles", status == 200 and found["judgments"] and found["articles"])
    status, laws = call(base, "GET", "/v1/laws")
    check("laws listed", status == 200 and len(laws["laws"]) >= 5)
    status, lw = call(base, "GET", "/v1/lawyers?area=commercial")
    check("lawyers by area", status == 200 and lw["lawyers"])
    status, css = call(base, "GET", "/v1/paper.css", user=None)
    check("paper.css: no Streamlit rules", status == 200 and ".paper" in css and "data-testid" not in css)
    status, spec = call(base, "GET", "/openapi.json", user=None)
    check("openapi.json: the endpoints, no training capture",
          status == 200 and "/v1/consultations/{id}/answers" in spec["paths"] and "consent" not in json.dumps(spec))
    status, err = call(base, "POST", "/v1/consultations", {"description": "  "})
    check("empty description: 400", status == 400 and err["error"]["code"] == "missing_field")
    req = urllib.request.Request(base + "/v1/consultations", data=b"{not json", method="POST")
    try:
        urllib.request.urlopen(req)
        bad = 200
    except urllib.error.HTTPError as e:
        bad = e.code
    check("invalid JSON: 400", bad == 400)
    status, _ = call(base, "GET", "/v1/nothing")
    check("unknown path: 404", status == 404)


def test_keys(base):
    server.API_KEYS[:] = ["test-caller-key"]
    try:
        s1, _ = call(base, "GET", "/v1/laws")
        s2, _ = call(base, "GET", "/v1/laws", key="wrong")
        s3, _ = call(base, "GET", "/v1/laws", key="test-caller-key")
        s4, _ = call(base, "GET", "/v1/health", user=None)
        check("keys: 401 without or with a wrong key, 200 with it; health stays open",
              (s1, s2, s3, s4) == (401, 401, 200, 200), (s1, s2, s3, s4))
    finally:
        server.API_KEYS[:] = []


def test_claude(base, svc):
    status, v = call(base, "POST", "/v1/consultations",
                     {"description": "عندي مشكلة مع شخص أخذ مني مبلغاً ولم يرده", "engine": "claude"})
    check("claude: questions written for the case (stand-in)", status == 200 and v["status"] == "questions"
          and v["question_source"] == "claude", v if status != 200 else "")
    cid = v["id"]
    status, text = call(base, "POST", f"/v1/consultations/{cid}/answers?stream=1",
                        {"answers": {"0": "لا", "1": "قبل شهر"}}, accept="text/event-stream")
    evs = events(text) if isinstance(text, str) else []
    names = [e for e, _ in evs]
    done = evs[-1][1] if evs and evs[-1][0] == "done" else {}
    paper = (done.get("papers") or [{}])[-1]
    check("claude: streamed: progress, partial papers, then done", status == 200 and "progress" in names
          and "partial" in names and names[-1] == "done", names)
    checks = [a.get("check") for p in (paper.get("report") or {}).get("law", []) for a in p.get("articles", [])]
    check("claude: the paper, each citation checked against the article text",
          paper.get("engine") == "claude" and paper.get("kind") == "claude" and checks and all(checks), checks)
    # a library paper upgraded to the full analysis
    status, v = call(base, "POST", "/v1/consultations", {"description": CAR})
    status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True})
    check("upgrade offered under a library paper", status == 200 and v["upgrade_available"])
    status, v = call(base, "POST", f"/v1/consultations/{v['id']}/upgrade")
    check("upgrade: Claude's paper for the same case", status == 200 and v["papers"][-1]["engine"] == "claude"
          and v["papers"][-1]["purpose"] == "upgrade" and not v["upgrade_available"])
    status, err = call(base, "POST", f"/v1/consultations/{v['id']}/upgrade")
    check("upgrade twice: 409", status == 409)
    # limits
    saved = la.FULL_PER_VISITOR
    la.FULL_PER_VISITOR = 2  # u1 has had two full analyses now
    try:
        status, err = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "claude"})
        check("per-user limit: 429 user_daily_limit", status == 429 and err["error"]["code"] == "user_daily_limit")
        status, v = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "claude"}, user="u2")
        check("another user still has full analyses", status == 200 and v["claude"]["remaining_today"] == 2)
    finally:
        la.FULL_PER_VISITOR = saved
    saved = la.DAILY_BUDGET
    la.DAILY_BUDGET = 0
    try:
        status, err = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "claude"}, user="u3")
        check("daily budget reached: 429 daily_budget_reached", status == 429 and err["error"]["code"] == "daily_budget_reached")
    finally:
        la.DAILY_BUDGET = saved


class OwnModel(BaseHTTPRequestHandler):
    """A stand-in for an own model behind an OpenAI-compatible endpoint."""
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        OwnModel.seen.append(body)
        report = json.dumps(mock_api.SAMPLE_REPORT, ensure_ascii=False)
        data = json.dumps({"choices": [{"message": {"role": "assistant", "content": report}}]}).encode("utf-8")
        self.send_response(200 if self.path.endswith("/chat/completions") else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_own_model(base):
    own.OWN_MODEL_URL = start(OwnModel) + "/v1"
    try:
        status, v = call(base, "POST", "/v1/consultations", {"description": CAR})
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True})
        paper = v["papers"][-1]
        checks = [a.get("check") for p in paper["report"]["law"] for a in p["articles"]]
        sent = OwnModel.seen[-1] if OwnModel.seen else {}
        check("own model: writes the paper with the same instructions and schema, citations checked",
              paper["engine"] == "mizan" and paper["kind"] == "own_model" and all(checks)
              and sent.get("messages", [{}])[0].get("content") == la.SYSTEM_PROMPT
              and sent.get("response_format", {}).get("type") == "json_schema")
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/messages", {"text": "وماذا لو رفض الفحص؟"})
        check("own model: a follow-up carries the earlier turn", len(OwnModel.seen[-1]["messages"]) == 4)
    finally:
        own.OWN_MODEL_URL = ""
    own.OWN_MODEL_URL = "http://127.0.0.1:9/v1"  # nothing listens there
    try:
        status, v = call(base, "POST", "/v1/consultations", {"description": CAR})
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True})
        check("own model down: the library paper still answers", status == 200 and v["papers"][-1]["kind"] == "library")
    finally:
        own.OWN_MODEL_URL = ""


def lawyer_case(library, n):
    """A test case on the car topic (test data, not legal advice)."""
    a = library.article_at[("نظام المعاملات المدنية", 338)]
    return {"id": f"T-{n}", "written_by": "test", "description": CAR,
            "answers": {"هل كنت تعلم بالعيب عند الشراء، أو كان يمكن اكتشافه بفحص عادي؟": "لا، عيب خفي لا يظهر إلا بالاستعمال"},
            "paper": {"title": "عيب في سيارة (اختبار)", "assessment": {"level": "conditional", "reason": "اختبار"},
                      "summary": "نص اختبار.", "law": [{"explain": "اختبار", "general_knowledge": False, "articles": [
                          {"law": a["law"], "number": 338, "quote": " ".join(a["text"].split()[:12])}]}],
                      "courts": [], "calculations": [],
                      "unknowns": [{"fact": "متى أبلغت البائع بالعيب؟", "effect": "التأخر في الإبلاغ قد يسقط حق الرد."}],
                      "steps": [{"action": "أرسل إنذاراً مكتوباً للبائع بالعيب", "detail": "برسالة يمكن إثباتها.",
                                 "deadline": "فور اكتشاف العيب"},
                                {"action": f"خطوة خاصة بالقضية رقم {n}", "detail": "", "deadline": ""}],
                      "strengths": [], "weaknesses": [], "documents": ["عقد البيع أو الفاتورة", "تقرير الفحص الفني"],
                      "lawyer": ""}}


def test_training(library):
    train.CASES_FILE = TMP / "training" / "lawyer_cases.jsonl"
    train.TRAINING_DIR = TMP / "training"
    train.MODEL_DIR = TMP / "model"
    train.TRAINING_DIR.mkdir()
    rows = [lawyer_case(library, 1), lawyer_case(library, 2), {"id": "broken", "description": "بلا ورقة"}]
    train.CASES_FILE.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + "not json\n",
                                encoding="utf-8")
    manifest = train.train(library, quiet=True)
    knowledge = json.loads((train.MODEL_DIR / "knowledge.json").read_text(encoding="utf-8"))["topics"]
    topic = next(iter(knowledge.values()), {})
    steps = [s for s in topic.get("steps", []) if s["support"] >= 2]
    check("training: outcomes for every ruling, 2 lawyer cases used, 2 bad lines reported",
          manifest["judgments"] == len(library.cases) and manifest["lawyer_cases"] == 2
          and len(manifest["skipped_lines"]) == 2)
    check("training: shared steps and documents learned; case-specific ones (with numbers) left out",
          len(steps) == 1 and steps[0]["action"].startswith("أرسل إنذاراً") and len(topic["documents"]) == 2
          and not any("رقم" in s["action"] for s in topic["steps"]), topic)
    engine = own.OwnEngine(library, train.MODEL_DIR)
    info = la.bank_intake(library, CAR, no_claude=True)
    turn = la.retrieve(library, la.Conversation(), la.case_with_answers(info, {}), info=info)
    report = engine.library_report(turn, la.case_facts(info, {}), info.topic)
    check("trained engine: the library paper now has the learned steps, documents and unknown-fact note",
          report["steps"] and report["documents"] and report["unknowns"], {k: report[k] for k in ("steps", "documents", "unknowns")})
    train.export(library)
    rows = [json.loads(l) for name in ("train", "val") for l in
            (train.TRAINING_DIR / f"finetune_{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    roles = [[m["role"] for m in r["messages"]] for r in rows]
    answer = json.loads(rows[0]["messages"][2]["content"]) if rows else {}
    check("export: the lawyers' papers as chat examples (system, the sources, the paper), no check marks",
          len(rows) == 2 and all(r == ["system", "user", "assistant"] for r in roles)
          and "check" not in json.dumps(answer) and "<law_articles" in rows[0]["messages"][1]["content"])
    result = train.evaluate(library)
    check("eval: library paper vs the lawyers' papers (leave-one-out)", result.get("cases") == 2
          and result.get("articles") is not None and result.get("assessment") == 0.0)


def main():
    # Mizan's own engine and the API (no key)
    svc = Service()
    check("no ANTHROPIC_API_KEY: no Claude client", svc.client is None)
    base = start(type("H", (server.Handler,), {"service": svc}))
    test_own_engine_over_http(base)
    test_keys(base)
    test_own_model(base)
    # Claude engine, played by the stand-in
    import anthropic
    mock = ThreadingHTTPServer(("127.0.0.1", 0), mock_api.Handler)
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    fake = anthropic.Anthropic(api_key="test-not-a-key", base_url=f"http://127.0.0.1:{mock.server_port}")
    claude_svc = Service(client=fake)
    test_claude(start(type("HC", (server.Handler,), {"service": claude_svc})), claude_svc)
    test_training(svc.library)
    passed = sum(ok for _, ok in RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed")
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
