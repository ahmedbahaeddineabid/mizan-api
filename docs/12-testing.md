# 12. Testing

Three suites come with the package. **None of them contacts Anthropic or spends credit**: a local stand-in
(`engine/tests/mock_api.py`) plays Claude's API. They never read the `.env` files either.

```bash
cd engine
python tests/test_api.py      # 39 checks
python tests/test_deep.py     # 45 checks

cd ../api
npm ci
npm run test:e2e              # 24 checks; starts the engine and the stand-in itself
```

## What they cover

### `engine/tests/test_api.py`

The engine's HTTP API:

- **Mizan's engine, end to end:**
  - the bank's questions and the facts read from the description;
  - the paper: facts with their articles, rulings with their outcomes, html, sources, lawyers;
  - `paper.html`, follow-ups, article lookups, answering twice (409).
- **The library:** search, laws, lawyers, the stylesheet, `openapi.json`; bad requests (400, 404).
- **Keys and ownership:** callers' keys; another user cannot read a consultation.
- **Claude:**
  - questions written for the case, and the streamed paper with each citation checked;
  - the upgrade, and its 409;
  - the per-user limit and the daily budget (429);
  - no key (503).
- **Your own model:** the own-model slot, with a stand-in model: the paper, follow-ups, and falling back
  to the library paper when it is down.
- **Training:** training on two test lawyers' cases, the evaluation, and the export.

### `engine/tests/test_deep.py`

- **Every question-bank topic** (22): each is recognised from its own wording, and each yields a paper.
- **The precision benchmark** (`tests/eval_cases.json`, 8 cases): the articles a correct paper must cite
  are attached, and none of the articles that would be wrong.
- **Load:** 24 consultations at once. The same answers sent twice at the same moment give one paper and
  one 409.
- **Errors:**
  - bad engine, bad answers, too long, too large, wrong method;
  - unknown and expired consultations, nothing to upgrade;
  - streamed errors, CORS.
- **Claude's paths:**
  - a second round of questions;
  - follow-ups sent with the earlier exchange;
  - the cached system prompt, the JSON schema and adaptive thinking;
  - Claude down at the start (standard questions) and during the paper (502, questions kept, then answered
    with Mizan's engine).
- **`auto` and the switcher:**
  - covered cases stay free with no Claude call;
  - uncovered cases go to Claude, streamed;
  - Claude writes the questions when there is no topic;
  - the user's limit or a Claude failure gives Mizan's paper with the reason;
  - follow-ups go to the engine of the case's paper, the upgrade works, and engines switch
    mid-consultation;
  - `GET /v1/engines` reflects the limits.
- **The real server process** started from a `.env` file: keys required, default engine, a streamed paper,
  and no personal data in its log.

### `api/test/app.e2e-spec.ts`

The NestJS API in front of a real engine process:

- **Access:**
  - health; keys by Bearer and by `X-Api-Key`;
  - `X-User-Id` required, and consultations kept per user;
  - CORS for the allowed origin only.
- **The switcher:**
  - the engines list;
  - `mizan` from questions to paper, `paper.html`, follow-ups;
  - `auto` covered with no Claude call, and `auto` not covered with Claude streamed through the API;
  - `claude` directly, switching mid-consultation, the upgrade and its 409;
  - the client used from a backend, with the streamed events parsed.
- **Validation and errors:**
  - unknown engine, missing or too long description, bad answers;
  - unknown fields dropped, a body over 64 KB, malformed JSON;
  - unknown ids and routes, a streamed error.
- **Library:** search, laws, lawyers, the stylesheet, `/docs` and `/openapi.json`.
- **Engine problems:**
  - the engine down (503, and health says so);
  - the engine refusing the API's key (502, not the caller's 401);
  - `routes: false` (the client only).

The suite uses Node's own test runner on the compiled tests, not Jest. NestJS 12 is ESM-only, which Jest
can load only on Node 24.9+; this way it runs on Node 22.12+ and 24. Set `PYTHON=...` to choose the Python
that runs the engine.

## A live check with Claude

The suites prove the flow without spending credit. To see a real Claude paper once:

1. Start both services with the delivered `.env` files.
2. Start a consultation with `"engine": "claude"`, or with `"auto"` and a case outside the question bank.
3. Answer with `?stream=1`.

One paper costs about $0.05–0.15. Check it in `engine/state/usage.jsonl` and in the Anthropic Console.
