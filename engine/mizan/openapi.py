"""The API's OpenAPI 3.1 description (served at /openapi.json, rendered at /docs)."""
import legal_assistant as la

_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}


def _ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def _report_schema():
    """REPORT_SCHEMA (what Claude and the own model write), plus what the API adds: each cited article's
    check, and the library paper's facts, deadlines and ruling outcomes."""
    import copy
    s = copy.deepcopy(la.REPORT_SCHEMA)
    s.pop("additionalProperties", None)
    art = s["properties"]["law"]["items"]["properties"]["articles"]["items"]
    art.pop("additionalProperties", None)
    art["properties"]["check"] = {"type": "string", "enum": ["ok", "corrected", "unverified", "general"],
                                  "description": "ok: the quote matches the article. corrected: the quote was found in "
                                                 "another article of the same law, and the number was fixed "
                                                 "(corrected_from = the number written). unverified: matches no "
                                                 "article; show a warning. general: no text attached."}
    art["properties"]["corrected_from"] = _INT
    s["properties"]["courts"]["items"]["properties"]["outcome"] = {
        "type": "string", "enum": ["for", "partly", "against", "not_heard", "settled", ""],
        "description": "Library paper only: how the ruling ended, learned from the judgments."}
    s["properties"]["facts"] = {"type": "array", "description": "Library paper only: what the ruling turns on.",
                                "items": {"type": "object", "properties": {
                                    "question": _STR, "answer": _STR, "why": _STR,
                                    "source": {"type": "string", "description": "وصفك (from the description), "
                                                                                "إجابتك (answered), or empty (unknown)"},
                                    "articles": {"type": "array", "items": {"type": "object", "properties": {
                                        "law": _STR, "number": _INT}}}}}}
    s["properties"]["deadlines"] = {"type": "array", "description": "Library paper only: time limits in the articles.",
                                    "items": {"type": "object", "properties": {"law": _STR, "number": _INT,
                                                                               "clause": _STR}}}
    s["properties"]["assessment"]["description"] = ("level none = no assessment (the library paper never "
                                                    "assesses the person's position)")
    return s


SCHEMAS = {
    "Error": {"type": "object", "properties": {"error": {"type": "object", "properties": {
        "code": _STR, "message": {"type": "string", "description": "Arabic, can be shown to the user"}}}}},
    "Report": _report_schema(),
    "Question": {"type": "object", "properties": {
        "index": _INT, "question": _STR, "why": {"type": "string", "description": "why it is asked; show under it"},
        "options": {"type": "array", "items": _STR, "description": "answer buttons; empty = free text"}}},
    "Lawyer": {"type": "object", "properties": {k: _STR for k in ("id", "name", "license_no", "bio", "booking_url")}
               | {"specialties": {"type": "array", "items": _STR}, "cities": {"type": "array", "items": _STR},
                  "languages": {"type": "array", "items": _STR}, "years_experience": _INT,
                  "rating": {"type": "number"}, "reviews": _INT, "price_from": {"type": "number"}}},
    "Routing": {"type": "object", "description": "Which engine was asked for, which wrote the paper, and why.",
                "properties": {
                    "mode": {"type": "string", "enum": ["mizan", "claude", "auto"], "description": "asked for"},
                    "chosen": {"type": "string", "enum": ["mizan", "claude"], "description": "wrote the paper"},
                    "reason": {"type": "string", "enum": [
                        "requested", "upgrade", "covered", "own_model", "not_covered", "same_as_case", "claude_failed",
                        "claude_not_configured", "daily_budget_reached", "user_daily_limit"],
                        "description": "requested/upgrade: the engine named. covered: Mizan's library covers the "
                                       "case (auto kept Mizan's paper). own_model: the trained own model wrote it. "
                                       "not_covered: auto sent it to Claude (see missing). same_as_case: a "
                                       "follow-up, by the engine of the case's paper. claude_failed and the three "
                                       "limits: auto wanted Claude but gave Mizan's paper."},
                    "missing": {"type": "array", "items": {"type": "string", "enum": [
                        "no_topic", "few_judgments", "few_articles", "few_learned_steps", "library_gap"]},
                        "description": "auto only: the coverage rules the case failed"},
                    "signals": {"type": ["object", "null"], "description": "auto only: what the library holds",
                                "properties": {"topic": {"type": ["string", "null"]}, "judgments": _INT,
                                               "articles": _INT, "learned_steps": _INT, "library_gaps": _INT,
                                               "own_model": _BOOL}}}},
    "Engine": {"type": "object", "properties": {
        "id": {"type": "string", "enum": ["mizan", "auto", "claude"]}, "name": {"type": "string",
                                                                              "description": "Arabic, for the switcher"},
        "description": _STR, "cost": {"type": "string", "enum": ["free", "free_or_paid", "paid"]},
        "default": _BOOL, "available": _BOOL, "reason": {"type": ["string", "null"]},
        "remaining_today": {"type": "integer", "description": "claude only: full analyses left for this user today"},
        "uses_claude": {"type": "boolean", "description": "auto only: false = auto answers with Mizan's engine only"},
        "rules": {"type": "object", "description": "auto only: the coverage rules (MIZAN_AUTO_*)"}}},
    "Paper": {"type": "object", "properties": {
        "n": _INT,
        "purpose": {"type": "string", "enum": ["case", "follow_up", "upgrade"]},
        "engine": {"type": "string", "enum": ["mizan", "claude"]},
        "kind": {"type": "string", "enum": ["library", "own_model", "claude"]},
        "routing": _ref("Routing"),
        "report": _ref("Report"),
        "html": {"type": "string", "description": "The paper, ready to show (style it with /v1/paper.css)"},
        "lawyers_html": _STR,
        "sources": {"type": "object", "properties": {
            "articles": {"type": "array", "items": {"type": "object"}},
            "judgments": {"type": "array", "items": {"type": "object"}}}},
        "lawyers": {"type": "array", "items": _ref("Lawyer")},
        "lawyers_are_examples": {"type": "boolean", "description": "true until data/lawyers.json exists"},
        "topic": _STR, "area": _STR, "area_label": _STR, "city": _STR,
        "notes": {"type": "array", "items": _STR, "description": "what the library lacks for this case"},
        "cost_usd": {"type": "number"}, "created": _STR}},
    "Consultation": {"type": "object", "properties": {
        "id": _STR,
        "engine": {"type": "string", "enum": ["mizan", "claude", "auto"], "description": "asked for at the start"},
        "status": {"type": "string", "enum": ["questions", "answered", "article"]},
        "created": _STR,
        "round": {"type": ["integer", "null"]},
        "question_source": {"type": ["string", "null"], "enum": ["bank", "claude", "standard", None]},
        "topic": _STR,
        "understood": {"type": "array", "items": {"type": "object", "properties": {"question": _STR, "answer": _STR}},
                       "description": "facts taken from the description (not asked again)"},
        "questions": {"type": "array", "items": _ref("Question")},
        "papers": {"type": "array", "items": _ref("Paper")},
        "article": {"type": ["object", "null"], "description": "answer to «ما نص المادة ...؟» (markdown text)"},
        "upgrade_available": _BOOL,
        "claude": {"type": "object", "properties": {"available": _BOOL, "reason": {"type": ["string", "null"]},
                                                    "remaining_today": _INT}}}},
}

_ERRORS = {"400": {"description": "Invalid request", "content": {"application/json": {"schema": _ref("Error")}}},
           "401": {"description": "Missing or wrong API key"},
           "404": {"description": "Unknown or expired consultation"},
           "409": {"description": "Nothing to answer / upgrade"},
           "429": {"description": "Claude limit reached (daily_budget_reached, user_daily_limit)"},
           "502": {"description": "Claude failed (claude_failed)"},
           "503": {"description": "Claude not configured (claude_not_configured)"}}


def _op(summary, body=None, stream=False, description="", params=None):
    op = {"summary": summary, "responses": {"200": {"description": "The consultation", "content": {
        "application/json": {"schema": _ref("Consultation")}}}} | _ERRORS}
    if description:
        op["description"] = description
    if body:
        op["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
    op["parameters"] = list(params or [])
    if stream:
        op["parameters"].append({"name": "stream", "in": "query", "schema": {"type": "integer", "enum": [0, 1]},
                                 "description": "1 (or Accept: text/event-stream): server-sent events: progress, "
                                                "partial {report} while Claude writes, then done {consultation} "
                                                "or error {error}"})
        op["responses"]["200"]["content"]["text/event-stream"] = {"schema": _STR}
    return op


_ID = {"name": "id", "in": "path", "required": True, "schema": _STR}


def spec(base_url=""):
    engine = {"type": "string", "enum": ["mizan", "claude", "auto"],
              "description": "mizan: own engine, free. claude: full analysis, paid. auto: mizan first, claude when "
                             "Mizan's library does not cover the case. Default: MIZAN_DEFAULT_ENGINE (mizan)."}
    return {
        "openapi": "3.1.0",
        "info": {"title": "Mizan legal assistant API", "version": "1.0.0",
                 "description": "Arabic consultations on Saudi law: questions first, then a consultation paper "
                                "grounded in the official article texts and published rulings. "
                                "Send X-User-Id (your platform's user id) on every call: consultations and the "
                                "daily limits belong to it. Three engines (the switcher): mizan (own, no per-case cost), claude (full "
                                "analysis, paid, limited per user), and auto (mizan first, claude only when Mizan's "
                                "library does not cover the case)."},
        "servers": [{"url": base_url or "/"}],
        "security": [{"bearer": []}, {"apiKey": []}],
        "components": {"schemas": SCHEMAS, "securitySchemes": {
            "bearer": {"type": "http", "scheme": "bearer"},
            "apiKey": {"type": "apiKey", "in": "header", "name": "X-Api-Key"}}},
        "paths": {
            "/v1/health": {"get": {"summary": "Engines and library size", "security": [],
                                   "responses": {"200": {"description": "ok"}}}},
            "/v1/engines": {"get": {"summary": "The engine switcher's choices for this user", "responses": {
                "200": {"description": "ok", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"default": _STR, "engines": {
                        "type": "array", "items": _ref("Engine")}}}}}}}}},
            "/v1/consultations": {"post": _op(
                "Start a consultation from the person's description", stream=True,
                description="Returns the questions to ask (status questions), or the paper directly when "
                            "nothing needs asking (status answered), or an article's text (status article).",
                body={"type": "object", "required": ["description"], "properties": {
                    "description": {"type": "string", "maxLength": 4000},
                    "engine": engine}})},
            "/v1/consultations/{id}": {"get": _op("The consultation so far", params=[_ID])},
            "/v1/consultations/{id}/answers": {"post": _op(
                "Answer the pending questions (or skip them)", stream=True, params=[_ID],
                description="answers: a list in question order, or an object keyed by question index. Empty "
                            "answers are allowed (unknown). With engine claude and questions written by Claude, "
                            "one more round of questions may come back.",
                body={"type": "object", "properties": {
                    "answers": {"oneOf": [{"type": "array", "items": _STR},
                                          {"type": "object", "additionalProperties": _STR}]},
                    "extra": _STR, "city": _STR, "skip": _BOOL,
                    "engine": engine | {"description": "switch engine for this paper (default: the "
                                                       "consultation's)"}}})},
            "/v1/consultations/{id}/messages": {"post": _op(
                "A follow-up question about the same case", stream=True, params=[_ID],
                body={"type": "object", "required": ["text"], "properties": {
                    "text": _STR, "engine": engine | {"description": "switch engine for this answer"}}})},
            "/v1/consultations/{id}/upgrade": {"post": _op(
                "Claude's full analysis of the case Mizan's engine answered", stream=True, params=[_ID])},
            "/v1/consultations/{id}/paper.html": {"get": {
                "summary": "A paper as a full HTML page (for a web view)", "parameters": [
                    _ID, {"name": "n", "in": "query", "schema": _INT, "description": "paper number; default last"}],
                "responses": {"200": {"description": "text/html"}}}},
            "/v1/lawyers": {"get": {"summary": "The platform's lawyers for an area and city", "parameters": [
                {"name": "area", "in": "query", "schema": {"type": "string", "enum": list(la.AREAS)}},
                {"name": "city", "in": "query", "schema": _STR}], "responses": {"200": {"description": "ok"}}}},
            "/v1/search": {"get": {"summary": "Search the rulings and the articles of law", "parameters": [
                {"name": "q", "in": "query", "required": True, "schema": _STR},
                {"name": "kind", "in": "query", "schema": {"type": "string", "enum": ["all", "judgments", "articles"]}},
                {"name": "k", "in": "query", "schema": _INT}], "responses": {"200": {"description": "ok"}}}},
            "/v1/laws": {"get": {"summary": "The laws in the library", "responses": {"200": {"description": "ok"}}}},
            "/v1/paper.css": {"get": {"summary": "The stylesheet for the papers' html", "security": [],
                                      "responses": {"200": {"description": "text/css"}}}},
        },
    }
