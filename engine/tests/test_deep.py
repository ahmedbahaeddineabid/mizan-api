"""Deep offline tests of Mizan's API: every question-bank topic, the precision benchmark, load, errors, the
Claude engine's degraded paths (played by tests/mock_api.py), and the real server process started from a
.env file. Never contacts Anthropic.

  python tests/test_deep.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = HERE.parent
TMP = Path(tempfile.mkdtemp(prefix="mizan-deep-"))
os.environ["MIZAN_ENV_FILE"] = ""  # ignore .env here: nothing may reach the real API
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("MIZAN_OWN_MODEL_URL", None)
os.environ["MIZAN_USAGE_LOG"] = str(TMP / "usage.jsonl")
os.environ["MIZAN_VISITS_FILE"] = str(TMP / "visits.json")
sys.path.insert(0, str(API))
sys.path.insert(0, str(HERE))

import server  # noqa: E402
import legal_assistant as la  # noqa: E402
import service as service_module  # noqa: E402
from service import Service  # noqa: E402
import mock_api  # noqa: E402
from test_api import call, check, events, start, RESULTS, CAR  # noqa: E402

BENCHMARK = API.parent / "tests" / "eval_cases.json"
if not BENCHMARK.exists():
    BENCHMARK = HERE / "eval_cases.json"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_topics(base, library):
    """Each question-bank topic, described in its own keywords: matched, questioned, then a paper."""
    matched, papers, failures = 0, 0, []
    for topic in library.topics:
        description = topic["match"][:160]
        status, v = call(base, "POST", "/v1/consultations", {"description": description}, user="topics")
        if status != 200:
            failures.append((topic["name"], status))
            continue
        matched += v["topic"] == topic["name"]
        if v["status"] == "questions":
            status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True}, user="topics")
        ok = status == 200 and v["papers"] and 'class="paper"' in v["papers"][-1]["html"]
        papers += bool(ok)
        if not ok:
            failures.append((topic["name"], status))
    n = len(library.topics)
    check(f"every topic gives a paper ({papers}/{n})", papers == n, failures)
    check(f"topics recognised from their own wording ({matched}/{n})", matched >= 0.9 * n)


def test_benchmark(base, library):
    """The precision benchmark (tests/eval_cases.json): the articles a correct paper must cite should be among
    the library paper's articles, and the ones that would be wrong should not."""
    if not BENCHMARK.exists():
        check("benchmark file present", False, str(BENCHMARK))
        return
    data = json.loads(BENCHMARK.read_text(encoding="utf-8"))
    keys = json.loads((Path(os.environ.get("MIZAN_DATA_DIR", API.parent / "data")) / "intake_topics.json")
                      .read_text(encoding="utf-8"))["law_keys"] if os.environ.get("MIZAN_DATA_DIR") else \
        json.loads(la.TOPICS_FILE.read_text(encoding="utf-8"))["law_keys"]
    recall, wrong, lines = [], [], []
    for case in data["cases"]:
        status, v = call(base, "POST", "/v1/consultations", {"description": case["description"]}, user="bench")
        if v.get("status") == "questions":
            status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers",
                             {"answers": [], "extra": case.get("facts", "")}, user="bench")
        shown = {(a["law"], a["number"]) for a in v["papers"][-1]["sources"]["articles"]} if v.get("papers") else set()

        def ref(r):
            k, n = r.rsplit(" ", 1)
            return keys.get(k, k), int(n)
        need = [ref(r) for r in case.get("must_cite", [])]
        bad = [r for r in case.get("must_not_cite", []) if ref(r) in shown]
        if need:
            recall.append(sum(r in shown for r in need) / len(need))
        wrong += bad
        lines.append(f"{case['id']}: {sum(r in shown for r in need)}/{len(need)} required articles shown"
                     + (f", wrong: {bad}" if bad else ""))
    for line in lines:
        print("      " + line)
    mean = sum(recall) / len(recall) if recall else 0
    check(f"benchmark: no article that would be wrong is attached ({len(data['cases'])} cases)", not wrong, wrong)
    check(f"benchmark: required articles attached by the library paper ({mean:.0%} on average)", mean >= 0.75)


def test_load(base):
    """24 people at once, then two answers racing on one consultation."""
    def one(i):
        s1, v = call(base, "POST", "/v1/consultations", {"description": CAR}, user=f"load{i}")
        s2, v2 = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True}, user=f"load{i}")
        return s1, s2, v["id"], len(v2.get("papers", []))
    started = time.time()
    with ThreadPoolExecutor(24) as pool:
        out = list(pool.map(one, range(24)))
    took = time.time() - started
    check(f"load: 24 simultaneous consultations, all answered ({took:.1f}s)",
          all(s1 == 200 and s2 == 200 and n == 1 for s1, s2, _, n in out) and len({cid for _, _, cid, _ in out}) == 24)
    status, v = call(base, "POST", "/v1/consultations", {"description": CAR}, user="race")
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(lambda _: call(base, "POST", f"/v1/consultations/{v['id']}/answers",
                                               {"skip": True}, user="race")[0], range(2)))
    check("race: the same answers sent twice at once: one paper, one 409", codes == [200, 409], codes)


def test_errors(base, svc):
    status, v = call(base, "POST", "/v1/consultations", {"description": CAR})
    cid = v["id"]
    cases = [
        ("unknown engine: 400", ("POST", "/v1/consultations", {"description": CAR, "engine": "gpt"}), 400, "invalid_engine"),
        ("answer to a question that does not exist: 400", ("POST", f"/v1/consultations/{cid}/answers",
                                                           {"answers": {"99": "x"}}), 400, "invalid_answers"),
        ("answer that is not text: 400", ("POST", f"/v1/consultations/{cid}/answers", {"answers": [123]}), 400, "invalid_field"),
        ("description too long: 400", ("POST", "/v1/consultations", {"description": "ب" * 4001}), 400, "too_long"),
        ("wrong method: 405", ("GET", "/v1/consultations", None), 405, "method_not_allowed"),
        ("unknown consultation: 404", ("GET", "/v1/consultations/c_0000000000", None), 404, "not_found"),
        ("upgrade with nothing to upgrade: 409", ("POST", f"/v1/consultations/{cid}/upgrade", None), 409, "nothing_to_upgrade"),
        ("search without q: 400", ("GET", "/v1/search", None), 400, "missing_field"),
    ]
    for name, (method, path, body), want, code in cases:
        status, out = call(base, method, path, body)
        check(name, status == want and isinstance(out, dict) and out.get("error", {}).get("code") == code, (status, out))
    big = json.dumps({"description": "ا" * 70000}).encode()
    req = urllib.request.Request(base + "/v1/consultations", data=big, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req)
        code = 200
    except urllib.error.HTTPError as e:
        code = e.code
    except (ConnectionError, urllib.error.URLError):
        code = 413  # the server may close before reading the whole body
    check("body over 64 KB: 413", code == 413, code)
    status, out = call(base, "GET", f"/v1/consultations/{cid}", user="x" * 200)
    check("X-User-Id over 128 characters: 400", status == 400)
    status, text = call(base, "POST", f"/v1/consultations/{cid}/upgrade?stream=1", accept="text/event-stream")
    evs = events(text) if isinstance(text, str) else []
    check("streamed error: an error event with its code", evs and evs[-1][0] == "error"
          and evs[-1][1]["error"]["code"] == "nothing_to_upgrade", evs)
    server.CORS[:] = ["https://app.example"]
    try:
        req = urllib.request.Request(base + "/v1/consultations", method="OPTIONS",
                                     headers={"Origin": "https://app.example", "Access-Control-Request-Method": "POST"})
        with urllib.request.urlopen(req) as r:
            allowed = r.headers.get("Access-Control-Allow-Origin")
        req = urllib.request.Request(base + "/v1/laws", headers={"Origin": "https://evil.example"})
        with urllib.request.urlopen(req) as r:
            other = r.headers.get("Access-Control-Allow-Origin")
        check("CORS: the allowed origin only", allowed == "https://app.example" and other is None, (allowed, other))
    finally:
        server.CORS[:] = []
    saved = service_module.CASE_TTL
    service_module.CASE_TTL = 0.5
    try:
        status, v = call(base, "POST", "/v1/consultations", {"description": CAR})
        time.sleep(1)
        status, out = call(base, "GET", f"/v1/consultations/{v['id']}")
        check("expired consultation: 404", status == 404)
    finally:
        service_module.CASE_TTL = saved


def test_claude_paths(base):
    log = TMP / "mock_requests.jsonl"
    mock_api.LOG = str(log)
    # a case outside the question bank: Claude writes the questions, then asks one more round
    mock_api.UNCLEAR = 2
    try:
        status, v = call(base, "POST", "/v1/consultations",
                         {"description": "عندي خلاف مع جهة على مبلغ ولا أعرف ماذا أفعل", "engine": "claude"}, user="c1")
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"answers": ["نعم", "قبل شهر"]}, user="c1")
        check("claude: unclear after the first answers: a second, shorter round", status == 200
              and v["status"] == "questions" and v["round"] == 2, v.get("status"))
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"answers": ["لا"]}, user="c1")
        check("claude: after the second round, the paper", status == 200 and v["papers"][-1]["engine"] == "claude")
    finally:
        mock_api.UNCLEAR = 1
    status, v2 = call(base, "POST", f"/v1/consultations/{v['id']}/messages", {"text": "وهل يمكنني الصلح؟"}, user="c1")
    sent = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    answer_calls = [r["body"] for r in sent if r["body"].get("stream")]
    last = answer_calls[-1] if answer_calls else {}
    check("claude follow-up: sent with the earlier exchange (user, assistant, user)",
          status == 200 and len(v2["papers"]) == 2 and [m["role"] for m in last.get("messages", [])] == ["user", "assistant", "user"])
    check("claude request: system prompt cached, paper as a JSON schema, adaptive thinking",
          last.get("system", [{}])[0].get("cache_control", {}).get("type") == "ephemeral"
          and last.get("output_config", {}).get("format", {}).get("type") == "json_schema"
          and last.get("thinking", {}).get("type") == "adaptive")
    usage = [json.loads(l) for l in Path(la.USAGE_LOG).read_text(encoding="utf-8").splitlines()]
    check("costs recorded per call (questions, checks, papers)", {"intake", "answer"} <= {u["kind"] for u in usage})
    # Anthropic unreachable or refusing the key: standard questions, then a clear error
    mock_api.STATUS = 401
    try:
        status, v = call(base, "POST", "/v1/consultations",
                         {"description": "عندي خلاف مع جهة على مبلغ ولا أعرف ماذا أفعل", "engine": "claude"}, user="c2")
        check("claude down at the start: the standard questions instead", status == 200 and v["question_source"] == "standard")
        status, out = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True}, user="c2")
        check("claude down for the paper: 502 claude_failed, in Arabic", status == 502
              and out["error"]["code"] == "claude_failed" and "Anthropic" in out["error"]["message"])
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True, "engine": "mizan"}, user="c2")
        check("then the same questions answered with Mizan's engine instead", status == 200
              and v["papers"][-1]["engine"] == "mizan", (status, v.get("error")))
    finally:
        mock_api.STATUS = 200
        mock_api.LOG = None


def test_auto(base, svc):
    """The switcher's third choice: Mizan first, Claude only for what Mizan's library does not cover."""
    log = TMP / "auto_requests.jsonl"
    mock_api.LOG = str(log)

    def calls():
        return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
    labour = next(t for t in svc.library.topics if t["name"].startswith("مستحقات عمالية"))["match"][:160]
    try:
        status, e = call(base, "GET", "/v1/engines", user="a0")
        ids = [x["id"] for x in e.get("engines", [])]
        check("engines: mizan, auto and claude, for the switcher", status == 200 and ids == ["mizan", "auto", "claude"]
              and all(x["name"] and x["description"] for x in e["engines"]) and e["default"] == "mizan", e)

        before = calls()
        status, v = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "auto"}, user="a1")
        check("auto: a question-bank topic: its own questions, no Claude call", status == 200
              and v["engine"] == "auto" and v["question_source"] == "bank" and calls() == before)
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True}, user="a1")
        p = v["papers"][-1]
        check("auto: covered by the library: Mizan's paper, free, no Claude call", p["engine"] == "mizan"
              and p["routing"] == p["routing"] | {"mode": "auto", "chosen": "mizan", "reason": "covered"}
              and p["cost_usd"] == 0 and calls() == before, p["routing"])
        check("auto: Claude's analysis still offered (upgrade)", v["upgrade_available"])
        status, v2 = call(base, "POST", f"/v1/consultations/{v['id']}/messages", {"text": "هل يحق لي طلب تعويض؟"}, user="a1")
        f = v2["papers"][-1]
        check("auto: a follow-up on Mizan's paper stays with Mizan", f["engine"] == "mizan"
              and f["routing"]["reason"] == "same_as_case" and calls() == before, f["routing"])
        status, v3 = call(base, "POST", f"/v1/consultations/{v['id']}/upgrade", user="a1")
        u = v3["papers"][-1]
        check("auto: upgrade: Claude's paper", status == 200 and u["engine"] == "claude"
              and u["routing"]["reason"] == "upgrade")
        status, v4 = call(base, "POST", f"/v1/consultations/{v['id']}/messages", {"text": "وكم المدة؟"}, user="a1")
        check("auto: after the upgrade, follow-ups go to Claude", v4["papers"][-1]["engine"] == "claude"
              and v4["papers"][-1]["routing"]["reason"] == "same_as_case")

        status, v = call(base, "POST", "/v1/consultations", {"description": labour, "engine": "auto"}, user="a2")
        status, text = call(base, "POST", f"/v1/consultations/{v['id']}/answers?stream=1", {"skip": True}, user="a2",
                            accept="text/event-stream")
        evs = events(text) if isinstance(text, str) else []
        writing = next((d for n, d in evs if n == "progress" and d.get("stage") == "writing"), {})
        done = evs[-1][1] if evs and evs[-1][0] == "done" else {}
        p = done.get("papers", [{}])[-1]
        check("auto: not covered (no labour rulings or law in the library): Claude's paper, streamed",
              writing.get("engine") == "claude" and p.get("engine") == "claude"
              and p["routing"]["reason"] == "not_covered" and "few_judgments" in p["routing"]["missing"],
              p.get("routing"))

        status, v = call(base, "POST", "/v1/consultations",
                         {"description": "عندي خلاف مع جهة على مبلغ ولا أعرف ماذا أفعل", "engine": "auto"}, user="a3")
        check("auto: no topic: Claude writes the questions", v["question_source"] == "claude")

        saved = la.FULL_PER_VISITOR
        la.FULL_PER_VISITOR = 0
        try:
            status, v = call(base, "POST", "/v1/consultations", {"description": labour, "engine": "auto"}, user="a4")
            status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True}, user="a4")
            r = v["papers"][-1]["routing"]
            check("auto: user's Claude limit reached: Mizan's paper, and why", status == 200
                  and r["chosen"] == "mizan" and r["reason"] == "user_daily_limit", r)
            status, out = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "claude"}, user="a4")
            check("claude asked for directly, limit reached: 429 (auto never fails on limits)", status == 429)
            status, e = call(base, "GET", "/v1/engines", user="a4")
            byid = {x["id"]: x for x in e["engines"]}
            check("engines: claude shown unavailable with its reason; auto still available", not byid["claude"]["available"]
                  and byid["claude"]["reason"] == "user_daily_limit" and byid["auto"]["available"]
                  and byid["auto"]["uses_claude"] is False)
        finally:
            la.FULL_PER_VISITOR = saved

        mock_api.STATUS = 401
        try:
            status, v = call(base, "POST", "/v1/consultations", {"description": labour, "engine": "auto"}, user="a5")
            status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True}, user="a5")
            r = v["papers"][-1]["routing"] if status == 200 else {}
            check("auto: Claude fails: Mizan's paper instead of an error", status == 200
                  and r.get("chosen") == "mizan" and r.get("reason") == "claude_failed", (status, r))
        finally:
            mock_api.STATUS = 200

        status, v = call(base, "POST", "/v1/consultations", {"description": CAR, "engine": "mizan"}, user="a6")
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers", {"skip": True, "engine": "claude"},
                         user="a6")
        check("switcher mid-consultation: started with mizan, answered with claude",
              v["engine"] == "mizan" and v["papers"][-1]["engine"] == "claude"
              and v["papers"][-1]["routing"]["reason"] == "requested")
    finally:
        mock_api.LOG = None


def test_process_with_env(mock_port):
    """The real server process, configured only by a .env file: callers' key, default engine claude."""
    env_file = TMP / "deep.env"
    env_file.write_text("\n".join([
        "# test settings", "ANTHROPIC_API_KEY=test-not-a-key", f"ANTHROPIC_BASE_URL=http://127.0.0.1:{mock_port}",
        "MIZAN_API_KEYS=deep-test-caller-key", "MIZAN_DEFAULT_ENGINE=claude",
        f"MIZAN_USAGE_LOG={TMP / 'proc_usage.jsonl'}", f"MIZAN_VISITS_FILE={TMP / 'proc_visits.json'}"]) + "\n",
        encoding="utf-8")
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "MIZAN_"))}
    env["MIZAN_ENV_FILE"] = str(env_file)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen([sys.executable, "-X", "utf8", str(API / "server.py"), "--port", str(port)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                status, health = call(base, "GET", "/v1/health", user=None)
                if status == 200:
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.5)
        check("server process: starts from .env, claude available", health["engines"]["claude"]["available"])
        s1, _ = call(base, "POST", "/v1/consultations", {"description": CAR})
        check("server process: callers' key required", s1 == 401)
        status, v = call(base, "POST", "/v1/consultations", {"description": CAR}, key="deep-test-caller-key")
        status, v = call(base, "POST", f"/v1/consultations/{v['id']}/answers?stream=1", {"skip": True},
                         key="deep-test-caller-key", accept="text/event-stream")
        evs = events(v) if isinstance(v, str) else []
        done = evs[-1][1] if evs and evs[-1][0] == "done" else {}
        check("server process: default engine claude, streamed paper",
              done.get("engine") == "claude" and done.get("papers", [{}])[-1].get("kind") == "claude", [e for e, _ in evs])
    finally:
        proc.terminate()
        try:
            out = proc.communicate(timeout=10)[0]
        except subprocess.TimeoutExpired:
            proc.kill()
            out = proc.communicate()[0]
    check("server log: no descriptions or user ids", "سيارة" not in out and "X-User" not in out)


def main():
    svc = Service()
    base = start(type("H", (server.Handler,), {"service": svc}))
    test_topics(base, svc.library)
    test_benchmark(base, svc.library)
    test_load(base)
    test_errors(base, svc)
    import anthropic
    mock = ThreadingHTTPServer(("127.0.0.1", 0), mock_api.Handler)
    mock.daemon_threads = True
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    fake = anthropic.Anthropic(api_key="test-not-a-key", base_url=f"http://127.0.0.1:{mock.server_port}", max_retries=0)
    claude_svc = Service(client=fake)
    claude_base = start(type("HC", (server.Handler,), {"service": claude_svc}))
    test_claude_paths(claude_base)
    test_auto(claude_base, claude_svc)
    test_process_with_env(mock.server_port)
    passed = sum(ok for _, ok in RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed")
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
