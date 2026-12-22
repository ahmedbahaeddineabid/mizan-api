"""Mizan's HTTP API (Python standard library only).

  python server.py                       # http://127.0.0.1:8000  (docs: /docs)
  python server.py --host 0.0.0.0 --port 8000

Settings (environment), see README.md:
  Settings are read from the environment, then from .env in this folder (see .env.example).
  ANTHROPIC_API_KEY        enables the "claude" engine
  MIZAN_API_KEYS           comma-separated keys callers must send (Authorization: Bearer ... or X-Api-Key);
                           unset = no key needed (development only)
  MIZAN_CORS_ORIGINS       "*" or comma-separated origins allowed to call from a browser (default: none)
  MIZAN_DAILY_BUDGET, MIZAN_FULL_PER_VISITOR, MIZAN_OWN_MODEL_URL ...
"""
import argparse
import hmac
import json
import os
import re
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOME = Path(__file__).resolve().parent
import mizan  # noqa: E402  (puts the core modules on the path)
mizan.load_env(HOME / ".env")  # settings from .env (ANTHROPIC_API_KEY, MIZAN_API_KEYS, ...)
os.environ.setdefault("MIZAN_API_HOME", str(HOME))
if (HOME / "data" / "corpus.jsonl").exists():  # the delivered package keeps all data in data/
    os.environ.setdefault("MIZAN_DATA_DIR", str(HOME / "data"))
(HOME / "state").mkdir(exist_ok=True)
os.environ.setdefault("MIZAN_USAGE_LOG", str(HOME / "state" / "usage.jsonl"))
os.environ.setdefault("MIZAN_VISITS_FILE", str(HOME / "state" / "full_analyses.json"))

import openapi  # noqa: E402
import report_view as rv  # noqa: E402
from service import ApiError, Service  # noqa: E402

API_KEYS = [k.strip() for k in os.environ.get("MIZAN_API_KEYS", "").split(",") if k.strip()]
CORS = [o.strip() for o in os.environ.get("MIZAN_CORS_ORIGINS", "").split(",") if o.strip()]
MAX_BODY = 64 * 1024
OPEN_PATHS = {"/v1/health", "/v1/paper.css", "/openapi.json", "/docs", "/"}


def paper_css():
    """report_view's stylesheet without the Streamlit-specific rules, scoped for the papers' html."""
    skip = ("data-testid", ".stApp", "stForm", "button[kind", "header[", "#MainMenu", ".stButton", "<style>", "</style>")
    lines = [l for l in rv.CSS.splitlines() if l.strip() and not any(s in l for s in skip)]
    base = (".mizan { direction: rtl; text-align: right; color: var(--ink); "
            "font-family: 'IBM Plex Sans Arabic', 'Segoe UI', Tahoma, sans-serif; }\n"
            ".mizan a { color: var(--green); }\n")
    return base + "\n".join(lines) + "\n"


CSS = paper_css()
DOCS = """<!doctype html><html><head><meta charset="utf-8"><title>Mizan API</title>
<link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css"></head><body>
<div id="ui"></div><script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url: "/openapi.json", dom_id: "#ui"});</script>
<noscript>The API description is at <a href="/openapi.json">/openapi.json</a>.</noscript></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "Mizan/1.0"
    service = None  # set in main()

    # -- plumbing ------------------------------------------------------------------------------

    def log_message(self, fmt, *args):  # method, path and status only: no bodies, no user ids
        pass

    def _log(self, status, started):
        path = urlparse(self.path).path
        sys.stderr.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {self.command} {path} {status} "
                         f"{(time.time() - started) * 1000:.0f}ms\n")

    def _cors(self):
        origin = self.headers.get("Origin")
        if origin and ("*" in CORS or origin in CORS):
            self.send_header("Access-Control-Allow-Origin", "*" if "*" in CORS else origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, X-Api-Key, X-User-Id, Content-Type, Accept")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send(self, status, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else (
            body.encode("utf-8") if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode("utf-8"))
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(data)
        return status

    def _error(self, status, code, message):
        return self._send(status, {"error": {"code": code, "message": message}})

    def _authorized(self):
        if not API_KEYS:
            return True
        given = self.headers.get("X-Api-Key") or ""
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        return any(hmac.compare_digest(given.encode(), k.encode()) for k in API_KEYS)

    def _user(self):
        user = (self.headers.get("X-User-Id") or "").strip()
        if len(user) > 128:
            raise ApiError(400, "invalid_user", "X-User-Id أطول من 128 حرفاً.")
        return user or "anonymous"

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ApiError(413, "too_large", "الطلب أكبر من المسموح.")
        if not length:
            return {}
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid_json", "جسم الطلب ليس JSON صحيحاً.")
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_json", "جسم الطلب يجب أن يكون كائن JSON.")
        return body

    def _wants_stream(self, query):
        return query.get("stream", ["0"])[0] == "1" or "text/event-stream" in (self.headers.get("Accept") or "")

    def _stream(self, run):
        """Server-sent events: progress / partial while the paper is written, then done or error."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self._cors()
        self.end_headers()

        def event(name, data):
            self.wfile.write(f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
        try:
            event("done", run(event))
        except ApiError as e:
            event("error", {"error": {"code": e.code, "message": e.message, "status": e.status}})
        return 200

    # -- routes ----------------------------------------------------------------------------------

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    ROUTES = [
        ("GET", r"/v1/health", "health"),
        ("GET", r"/v1/engines", "engines"),
        ("POST", r"/v1/consultations", "create"),
        ("GET", r"/v1/consultations/(?P<id>c_[0-9a-f]+)", "get"),
        ("POST", r"/v1/consultations/(?P<id>c_[0-9a-f]+)/answers", "answers"),
        ("POST", r"/v1/consultations/(?P<id>c_[0-9a-f]+)/messages", "messages"),
        ("POST", r"/v1/consultations/(?P<id>c_[0-9a-f]+)/upgrade", "upgrade"),
        ("GET", r"/v1/consultations/(?P<id>c_[0-9a-f]+)/paper\.html", "paper_page"),
        ("GET", r"/v1/lawyers", "lawyers"),
        ("GET", r"/v1/search", "search"),
        ("GET", r"/v1/laws", "laws"),
        ("GET", r"/v1/paper\.css", "css"),
        ("GET", r"/openapi\.json", "spec"),
        ("GET", r"/docs|/", "docs"),
    ]

    def _dispatch(self, method):
        started, status = time.time(), 500
        url = urlparse(self.path)
        query = parse_qs(url.query)
        try:
            for verb, pattern, name in self.ROUTES:
                m = re.fullmatch(pattern, url.path)
                if m and verb == method:
                    if url.path not in OPEN_PATHS and not self._authorized():
                        status = self._error(401, "unauthorized", "مفتاح API مفقود أو غير صحيح.")
                        return
                    status = getattr(self, f"r_{name}")(query, **m.groupdict())
                    return
            known = any(re.fullmatch(p, url.path) for _, p, _ in self.ROUTES)
            status = self._error(405 if known else 404, "method_not_allowed" if known else "not_found",
                                 "الطريقة غير مسموحة." if known else "المسار غير موجود.")
        except ApiError as e:
            status = self._error(e.status, e.code, e.message)
        except (BrokenPipeError, ConnectionResetError):
            status = 499
        except Exception:
            traceback.print_exc()
            try:
                status = self._error(500, "internal_error", "حدث خطأ داخلي.")
            except Exception:
                pass
        finally:
            self._log(status, started)

    def _consultation_call(self, query, run):
        if self._wants_stream(query):
            return self._stream(lambda event: run(event))
        return self._send(200, run(None))

    def r_health(self, query):
        return self._send(200, self.service.health())

    def r_engines(self, query):
        return self._send(200, self.service.engines(self._user()))

    def r_create(self, query):
        body, user = self._body(), self._user()
        return self._consultation_call(query, lambda event: self.service.create(
            body.get("description"), body.get("engine"), user, on_event=event))

    def r_get(self, query, id):
        return self._send(200, self.service.get(id, self._user()))

    def r_answers(self, query, id):
        body, user = self._body(), self._user()
        return self._consultation_call(query, lambda event: self.service.answer(
            id, user, body.get("answers"), body.get("extra", ""), body.get("city", ""), bool(body.get("skip")),
            body.get("engine"), on_event=event))

    def r_messages(self, query, id):
        body, user = self._body(), self._user()
        return self._consultation_call(query, lambda event: self.service.message(
            id, user, body.get("text"), body.get("engine"), on_event=event))

    def r_upgrade(self, query, id):
        user = self._user()
        return self._consultation_call(query, lambda event: self.service.upgrade(id, user, on_event=event))

    def r_paper_page(self, query, id):
        view = self.service.get(id, self._user())
        if not view["papers"]:
            raise ApiError(404, "no_paper", "لا توجد ورقة بعد في هذه الاستشارة.")
        try:
            n = int(query.get("n", [len(view["papers"])])[0])
            paper = view["papers"][n - 1] if n >= 1 else None
        except (ValueError, IndexError):
            paper = None
        if paper is None:
            raise ApiError(404, "no_paper", "لا توجد ورقة بهذا الرقم.")
        page = (f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>ميزان</title>'
                f'<style>@import url(\'https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;500;600'
                f'&family=Noto+Naskh+Arabic:wght@400;500;600;700&display=swap\');\n{CSS}'
                f'body {{ background: var(--desk); margin: 0; padding: 1.2rem; }} .wrap {{ max-width: 1020px; margin: auto; }}'
                f'</style></head><body><div class="wrap">{paper["html"]}{paper["lawyers_html"]}</div></body></html>')
        return self._send(200, page, "text/html; charset=utf-8")

    def r_lawyers(self, query):
        return self._send(200, self.service.lawyers_for(query.get("area", [""])[0], query.get("city", [""])[0]))

    def r_search(self, query):
        try:
            k = int(query.get("k", ["10"])[0])
        except ValueError:
            raise ApiError(400, "invalid_field", "k يجب أن يكون رقماً.")
        kind = query.get("kind", ["all"])[0]
        if kind not in ("all", "judgments", "articles"):
            raise ApiError(400, "invalid_field", "kind: all أو judgments أو articles.")
        return self._send(200, self.service.search(query.get("q", [""])[0], kind, k))

    def r_laws(self, query):
        return self._send(200, {"laws": self.service.laws()})

    def r_css(self, query):
        return self._send(200, CSS, "text/css; charset=utf-8")

    def r_spec(self, query):
        return self._send(200, openapi.spec())

    def r_docs(self, query):
        return self._send(200, DOCS, "text/html; charset=utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mizan legal assistant API")
    parser.add_argument("--host", default=os.environ.get("MIZAN_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT") or os.environ.get("MIZAN_PORT") or 8000))
    args = parser.parse_args(argv)
    started = time.time()
    Handler.service = Service()
    health = Handler.service.health()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    lib = health["library"]
    print(f"Mizan API on http://{args.host}:{server.server_port}  (docs: /docs)\n"
          f"  library: {lib['laws']} laws, {lib['articles']} articles, {lib['judgments']} rulings, {lib['topics']} topics"
          f"  (loaded in {time.time() - started:.1f}s)\n"
          f"  engines: mizan (own{', own model' if health['engines']['mizan']['own_model'] else ''}"
          f"{', trained ' + health['engines']['mizan']['trained'] if health['engines']['mizan']['trained'] else ', not trained yet'})"
          f", claude {'on' if health['engines']['claude']['available'] else 'off (no ANTHROPIC_API_KEY)'}"
          f", auto; default {health['default_engine']}\n"
          f"  callers' keys: {'required' if API_KEYS else 'NOT required (set MIZAN_API_KEYS before going public)'}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
