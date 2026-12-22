# 8. Configuration

Each service reads its settings from the environment first, then from the `.env` file in its own folder.
An environment variable always wins over the file. `.env.example` in each folder lists the settings.

After changing a setting, restart that service.

## The delivered `.env` files

| file | setting | delivered value |
|---|---|---|
| `api/.env` | `API_KEYS` | a key generated for your platform (`mzn_…`) |
| | `MIZAN_ENGINE_URL` | `http://127.0.0.1:8000` (Docker Compose replaces it with `http://engine:8000`) |
| | `MIZAN_ENGINE_KEY` | a key generated for the API to reach the engine |
| | `REQUIRE_USER_ID` | `1` |
| | `CORS_ORIGINS` | empty (server-to-server only) |
| | `PORT`, `HOST` | `3000`, `0.0.0.0` |
| `engine/.env` | `ANTHROPIC_API_KEY` | the Claude key |
| | `MIZAN_API_KEYS` | the same key as `MIZAN_ENGINE_KEY` above |
| | `MIZAN_DEFAULT_ENGINE` | `mizan` |
| | `MIZAN_DAILY_BUDGET` | `5` (USD per day) |
| | `MIZAN_FULL_PER_VISITOR` | `5` (Claude papers per user per day) |

## API (`api/`)

| setting | default | |
|---|---|---|
| `API_KEYS` | empty | Keys callers must send, comma-separated. Empty = no key needed: development only; the API warns at start-up. |
| `MIZAN_ENGINE_URL` | `http://127.0.0.1:8000` | where the engine listens |
| `MIZAN_ENGINE_KEY` | empty | the key sent to the engine; must be one of the engine's `MIZAN_API_KEYS` |
| `MIZAN_ENGINE_TIMEOUT_MS` | `300000` | the longest a call to the engine may take, in milliseconds |
| `REQUIRE_USER_ID` | `1` | `1`: refuse calls without `X-User-Id`. `0`: those calls count as one user, "anonymous". |
| `CORS_ORIGINS` | empty | Browser origins allowed to call the API: `*` or a comma-separated list. Empty = no browser calls. |
| `PORT`, `HOST` | `3000`, `0.0.0.0` | where to listen |
| `LOG_REQUESTS` | `1` | `0`: no line per request in the log |
| `ENV_FILE` | `.env` | the settings file to read; empty = none |

## Engine (`engine/`)

### Access and limits

| setting | default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | enables Claude (the `claude` engine, and `auto`'s Claude cases) |
| `MIZAN_API_KEYS` | none | Keys the engine accepts, comma-separated. Unset = no key needed (development only). |
| `MIZAN_DEFAULT_ENGINE` | `mizan` | the engine used when a request names none: `mizan`, `auto` or `claude` |
| `MIZAN_DAILY_BUDGET` | `20` | USD of Claude usage per day, all users together; past it, Claude stops until midnight |
| `MIZAN_FULL_PER_VISITOR` | `5` | Claude papers per user id per day |
| `MIZAN_CASE_TTL_HOURS` | `24` | how long a consultation is kept after its last call |
| `MIZAN_MAX_CASES` | `5000` | consultations kept at once; past it, the least recently used go first |
| `MIZAN_CORS_ORIGINS` | none | browser origins allowed to call the engine directly (leave empty: only the API calls it) |
| `MIZAN_HOST`, `PORT` | `127.0.0.1`, `8000` | where to listen; the Docker image uses `0.0.0.0` |

### Auto (see [03-engines-and-switcher.md](03-engines-and-switcher.md#how-auto-decides))

| setting | default | `auto` keeps Mizan's paper only when |
|---|---|---|
| `MIZAN_AUTO_REQUIRE_TOPIC` | `1` | the case belongs to a question-bank topic (`0`: not required) |
| `MIZAN_AUTO_MIN_JUDGMENTS` | `2` | the library has at least this many close rulings |
| `MIZAN_AUTO_MIN_ARTICLES` | `2` | at least this many articles are attached |
| `MIZAN_AUTO_MIN_LEARNED_STEPS` | `0` | at least this many steps were learned from your lawyers' papers on the topic |
| `MIZAN_AUTO_ALLOW_GAPS` | `0` | `0`: the library must lack nothing for the case. `1`: gaps allowed. |

### Claude

| setting | default | |
|---|---|---|
| `MIZAN_MODEL` | `claude-sonnet-5-5` | the model that writes the paper. `claude-opus-5-5` also works and costs twice as much; on Mizan's benchmark (5 cases, 2026-12-22) both scored the same |
| `MIZAN_EFFORT` | `high` | its effort level |
| `MIZAN_QUERY_MODEL` | as `MIZAN_MODEL` | the model for the short calls: questions and search phrases |
| `MIZAN_FULL_TEXTS` | `1` | how many of the closest rulings are sent in full (the others as summaries); `all` = every one |
| `MIZAN_TOP_JUDGMENT` | `full` | `core`: send only the court's reasoning and ruling of those rulings (cheaper; its effect on quality is not yet measured) |

### Mizan's own engine (see [11-training.md](11-training.md))

| setting | default | |
|---|---|---|
| `MIZAN_MIN_SUPPORT` | `2` | how many lawyers' papers an item must recur in before the engine reuses it |
| `MIZAN_OWN_MODEL_URL` | none | your own model's OpenAI-compatible endpoint, e.g. `http://gpu-host:8000/v1` |
| `MIZAN_OWN_MODEL_NAME` | `mizan` | the model name sent to it |
| `MIZAN_OWN_MODEL_KEY` | none | its key, if it needs one |
| `MIZAN_OWN_MODEL_TIMEOUT` | `240` | seconds to wait for it |

### Files

| setting | default | |
|---|---|---|
| `MIZAN_DATA_DIR` | `engine/data` | the library |
| `MIZAN_USAGE_LOG` | `engine/state/usage.jsonl` | one line per Claude call: tokens and cost |
| `MIZAN_VISITS_FILE` | `engine/state/full_analyses.json` | the daily Claude counts per user id (hashed) |
| `MIZAN_ENV_FILE` | `engine/.env` | the settings file to read; empty = none |
