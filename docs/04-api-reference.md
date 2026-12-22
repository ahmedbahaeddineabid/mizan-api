# 4. API reference

Base URL: wherever `api/` runs, for example `http://mizan-api:3000`. The same reference, interactive, is at
`/docs`; the machine-readable version is at `/openapi.json` (also in `api/openapi.json`).

## Common to every call

| header | |
|---|---|
| `Authorization: Bearer <key>` or `X-Api-Key: <key>` | Required, except on `/v1/health`, `/v1/paper.css`, `/docs` and `/openapi.json`. The keys are `API_KEYS` in `api/.env`. |
| `X-User-Id: <id>` | Required: your platform's id for the person, 1 to 128 characters. Consultations belong to it, and Claude's daily limit counts per user id. With `REQUIRE_USER_ID=0` it may be omitted (then every caller is "anonymous"). |
| `Content-Type: application/json` | On calls with a body. Bodies are at most 64 KB. |
| `Accept: text/event-stream` | Optional, on the four consultation calls: the same as `?stream=1`. |

- Responses are JSON in UTF-8, except `paper.html`, `paper.css` and `/docs`.
- Successful calls return `200`. Errors return `{"error": {"code", "message"}}` ([07-errors.md](07-errors.md)).
- Unknown fields in a body are ignored.

## Consultations

### `POST /v1/consultations`

Start a consultation from the person's description.

| body field | type | |
|---|---|---|
| `description` | string, 1–4,000 characters, required | the problem in the person's words |
| `engine` | `"mizan"` \| `"auto"` \| `"claude"`, optional | default: the engine's `MIZAN_DEFAULT_ENGINE` (delivered: `mizan`) |

**Returns** a [Consultation](06-data-model.md#consultation):

- `status: "questions"`: the questions to ask (the usual case);
- `status: "answered"`: nothing needed asking; the paper is in `papers`;
- `status: "article"`: the description asked for an article's text; the answer is in `article`.

**Streams** with `?stream=1` ([05-streaming.md](05-streaming.md)).

**Errors:**

| status | codes |
|---|---|
| 400 | `invalid_request` (validation, with `details`), `missing_field` (only spaces) |
| 429 | `daily_budget_reached`, `user_daily_limit`: `claude` only |
| 503 | `claude_not_configured`: `claude` only |

```bash
curl -s $MIZAN/v1/consultations -H "Authorization: Bearer $KEY" -H "X-User-Id: 42" \
  -H "Content-Type: application/json" -d '{"description": "…", "engine": "auto"}'
```

### `GET /v1/consultations/{id}`

The consultation as it stands: pending questions, every paper so far.

**Errors:** 404 `not_found` (unknown, expired, or another user's).

Each call keeps the consultation alive for another 24 hours.

### `POST /v1/consultations/{id}/answers`

Answer the pending questions, or skip them.

| body field | type | |
|---|---|---|
| `answers` | string[] \| object, optional | A list in question order, or an object keyed by question `index` (`{"0": "…", "2": "…"}`). Each answer is at most 4,000 characters; `""` means not known. Questions left out count as not known. |
| `extra` | string ≤ 4,000, optional | more details |
| `city` | string ≤ 80, optional | the person's city |
| `skip` | boolean, optional | `true`: no answers, write the paper with what is known |
| `engine` | `"mizan"` \| `"auto"` \| `"claude"`, optional | this paper only; default: the consultation's |

**Returns** the consultation:

- `status: "answered"` with the new paper at the end of `papers`;
- or `status: "questions"` with `round: 2`, when Claude wrote the questions and the case is still unclear.

If writing the paper fails, the questions stay pending; the same call can be sent again.

**Streams** with `?stream=1`.

**Errors:**

| status | codes |
|---|---|
| 400 | `invalid_request`, `invalid_answers` (an index with no question) |
| 404 | `not_found` |
| 409 | `no_pending_questions` (already answered, or answered twice at once) |
| 429, 502, 503 | `claude` only: `daily_budget_reached`, `user_daily_limit`, `claude_failed`, `claude_not_configured` |

### `POST /v1/consultations/{id}/messages`

A follow-up question about the same case.

| body field | type | |
|---|---|---|
| `text` | string, 1–4,000, required | the question |
| `engine` | optional | this answer only. With the consultation's `auto`, follow-ups go to the engine that wrote the case's paper. |

**Returns** the consultation with a new paper (`purpose: "follow_up"`). There are two other outcomes:

- «ما نص المادة …؟»: answered from the library in `article`, and no paper is added;
- questions still pending: the text is taken as more details, and the case's paper is written.

**Streams** with `?stream=1`.

**Errors:** as for `answers`, without `invalid_answers`.

### `POST /v1/consultations/{id}/upgrade`

Claude's full analysis of the case Mizan's engine answered last. It is available when the consultation
says `upgrade_available: true`. No body.

**Returns** the consultation with Claude's paper (`purpose: "upgrade"`). It is paid and counts in both
daily limits.

**Streams** with `?stream=1`.

**Errors:**

| status | codes |
|---|---|
| 404 | `not_found` |
| 409 | `nothing_to_upgrade`: no Mizan paper to upgrade, or already upgraded |
| 429, 502, 503 | as for `claude` |

### `GET /v1/consultations/{id}/paper.html?n=`

A paper as a complete HTML page (`text/html`), with styles and fonts, for a web view or for printing to PDF.

- `n`: the paper number, 1, 2, …; default the last.

**Errors:** 404 `not_found` or `no_paper`.

## The switcher

### `GET /v1/engines`

The engines this user can choose now. See [03-engines-and-switcher.md](03-engines-and-switcher.md#building-the-switcher).

```json
{"default": "mizan",
 "engines": [{"id": "mizan", "name": "محرك ميزان", "description": "…", "cost": "free", "default": true,
              "available": true, "reason": null},
             {"id": "auto", "name": "تلقائي", "cost": "free_or_paid", "available": true, "uses_claude": true,
              "rules": {"require_topic": true, "min_judgments": 2, "min_articles": 2, "min_learned_steps": 0,
                        "allow_library_gaps": false}, "…": "…"},
             {"id": "claude", "name": "التحليل الكامل", "cost": "paid", "available": true, "reason": null,
              "remaining_today": 5, "…": "…"}]}
```

## Library

### `GET /v1/search?q=&kind=&k=`

Search the court rulings and the articles of law.

| parameter | |
|---|---|
| `q` | required, 1–300 characters |
| `kind` | `all` (default), `judgments` or `articles` |
| `k` | results per kind, 1–30, default 10 |

**Returns** `{"judgments": [...], "articles": [...]}`:

- each ruling has `id`, `title`, `category`, `court`, `date_hijri`, `citation`, `url`, `summary`, `score`
  and `outcome`;
- each article has `law`, `number`, `status`, `text`, `url` and `score`.

### `GET /v1/laws`

The laws in the library: `{"laws": [{"law": "نظام المعاملات المدنية", "articles": 721, "repealed_note": null}, ...]}`.

### `GET /v1/lawyers?area=&city=`

Your platform's lawyers for a practice area and a city, best first:
`{"lawyers": [...], "examples": true|false}`.

- `area` is one of: `civil`, `commercial`, `companies`, `labor`, `personal_status`, `real_estate`,
  `traffic`, `criminal`, `enforcement`, `arbitration`, `administrative`. A paper's `area` is one of these.
- `examples: true` means the example list is in use (see [09-deployment.md](09-deployment.md#your-lawyers)).

## Open routes (no key)

| route | |
|---|---|
| `GET /v1/health` | `200 {"ok": true, "api": {...}, "engine": {...}}`: the engines, the library size, the lawyers. `503 {"ok": false, ...}` when the engine cannot be reached. Use it for health checks. |
| `GET /v1/paper.css` | the stylesheet for the papers' `html` (cache it) |
| `GET /docs` | the interactive reference |
| `GET /openapi.json` | the OpenAPI 3 description |
