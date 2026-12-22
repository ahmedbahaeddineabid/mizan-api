# 10. Security and privacy

## Keys

| key | held by | protects |
|---|---|---|
| `API_KEYS` (`api/.env`) | your backend | the API. Whoever holds it can start consultations and spend the Claude budget. |
| `MIZAN_ENGINE_KEY` / `MIZAN_API_KEYS` | the API and the engine | the engine, in case it is ever reachable by mistake |
| `ANTHROPIC_API_KEY` (`engine/.env`) | the engine only | the Anthropic account's credit |

- Keep the `.env` files out of git, images and client apps. The package's `.gitignore` and
  `.dockerignore` files already exclude them. In production, prefer your secrets manager: set the same
  variables in the environment, and leave out the `.env` files.
- Never ship `API_KEYS` in a web page or a mobile app. Call the API from your backend, which
  authenticates the person.
- Keys are compared in constant time. A wrong key gets `401` with no detail.
- Rotation without downtime: [09-deployment.md](09-deployment.md#rotating-keys).

## Limits that protect the credit

- `MIZAN_FULL_PER_VISITOR`: Claude papers per user id per day (delivered: 5).
- `MIZAN_DAILY_BUDGET`: dollars per day for everyone together (delivered: 5). The engine stops calling
  Claude for the rest of the day once it is reached.
- **The limits count per `X-User-Id`.** Send the real id of the signed-in person: a constant id puts
  everyone on one limit, and an id the person can choose lets them reset it.
- The API itself has no request rate limit. Add one at your gateway, or with `@nestjs/throttler`, if the
  API is reachable by anything other than your backend.
- Request bodies are limited to 64 KB, and every text to 4,000 characters.

## Personal data

A consultation holds personal data: the person's problem, their answers, and their city.

| | |
|---|---|
| Where it is kept | In the engine's memory only. It is deleted 24 hours after the consultation's last call, or when the engine restarts. Nothing is written to disk. |
| What is written to disk | `engine/state/usage.jsonl` (token counts and cost, no content) and `engine/state/full_analyses.json` (daily counts per **hashed** user id). |
| What is logged | Method, path, status, time. No descriptions, answers, user ids or keys. |
| Who receives it | With `mizan`, nobody: it stays on your servers. With `claude` (and the cases `auto` sends to Claude), the case and its sources go to Anthropic's API to write the paper. |
| Who can read it | Only calls with the same `X-User-Id` that started it. Others get `404`. |

What this means for your platform:

- **Host both services in the Kingdom.** The cases are personal data under the Personal Data Protection
  Law (PDPL).
- **Say in your privacy notice** that the full analysis is written with Anthropic's Claude and sends the
  case to Anthropic. Consider asking for consent before a person's first Claude paper. Mizan's own engine
  needs none of this.
- **If you store papers** in your database for the person's history, your own retention rules apply to
  that copy.

## The papers

- Each paper is preliminary guidance, not a ruling, and it says so. Present it that way, with access to a
  licensed lawyer: the lawyer suggestions are part of it.
- Every cited article is checked against the official text. A citation that matches no text is flagged
  `unverified`; show the warning.
- `notes` says what the library lacks for a case, for example a law that is not loaded yet. Show it, so
  the person knows the paper's limits.

## Anthropic's terms: what may not be done with Claude's papers

Anthropic's terms do not allow using Claude's outputs to build or train a model that competes with Claude.
So:

- **Do not** store or export Claude's papers to train Mizan's engine, or any other model.
- **Do** show them to the person, and store them for the person's own history.
- **Mizan's own engine learns only from** the published court rulings, the law texts, and papers written
  by your own lawyers ([11-training.md](11-training.md)).

Keep this rule if you extend the training.

## The engine's surface

- Bind the engine to `127.0.0.1` or a private network. In Docker Compose it has no published port.
- Leave its `MIZAN_CORS_ORIGINS` empty: browsers never call it.
- It still requires `MIZAN_API_KEYS`, as a second layer.
