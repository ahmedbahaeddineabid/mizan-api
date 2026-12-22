# 9. Deployment and operations

## Requirements

| service | needs | memory |
|---|---|---|
| engine | Python 3.12, `pip install -r requirements.txt` (`anthropic`, `numpy`) | about 470 MB with the current library, 620 MB while it loads (measured, 1,736 rulings); give it 1 GB |
| api | Node.js 22.12+ (24 recommended), `npm ci && npm run build` | about 90 MB (measured) |

Both run on Linux, macOS and Windows. Host them in the Kingdom (see [10-security-and-privacy.md](10-security-and-privacy.md)).

## With Docker Compose

```bash
docker compose up --build -d
curl -s http://localhost:3000/v1/health
```

`docker-compose.yml` does four things:

- It builds both images. Neither image contains a `.env` file.
- It passes each service its own `.env` through `env_file`.
- It publishes only the API, on port 3000. The engine is reachable only from the API, at
  `http://engine:8000`.
- It keeps `engine/state` in a volume and mounts `engine/training`, so usage records and lawyers' cases
  survive rebuilds.

The API waits for the engine's health check, which takes about 10 seconds to load the library.

> The Dockerfiles and the compose file were written for this package but could not be built on the
> machine it was prepared on (no Docker there). Both services were run and tested directly with Python
> and Node. Build the images once in your environment before relying on them.

## Without Docker

```bash
# engine
cd engine && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python server.py --host 127.0.0.1 --port 8000

# api
cd api && npm ci && npm run build
node dist/main
```

Run each under a process manager (systemd, pm2, NSSM on Windows) that restarts it on failure. A systemd
example:

```ini
# /etc/systemd/system/mizan-engine.service
[Service]
WorkingDirectory=/opt/mizan/engine
ExecStart=/opt/mizan/engine/.venv/bin/python server.py --host 127.0.0.1 --port 8000
Restart=always
User=mizan

# /etc/systemd/system/mizan-api.service
[Service]
WorkingDirectory=/opt/mizan/api
ExecStart=/usr/bin/node dist/main
Restart=always
User=mizan
```

Keep the engine on `127.0.0.1` or on a private network; only the API should reach it.

## Behind your gateway

- Terminate HTTPS at your gateway or load balancer, and forward to the API on port 3000.
- Allow 5 minutes per request: a Claude paper that is not streamed takes 1 to 3 minutes.
- Don't buffer `text/event-stream` responses ([05-streaming.md](05-streaming.md#proxies-and-timeouts) has
  an nginx example).
- Health check: `GET /v1/health` returns 200 when the API and the engine are up, and 503 when the engine
  is down.

## Scaling

- **API:** stateless; run as many copies as you need.
- **Engine:** run one copy. Consultations live in its memory. See
  [01-architecture.md](01-architecture.md#scaling) for what running more would take.
- **Restarting the engine** loses the consultations in progress: people get `not_found` and start again.
  Restart outside busy hours, or save papers on your side as they arrive.

## Logs

- **API:** one line per request: method, path, status and time. `LOG_REQUESTS=0` turns these off.
- **Engine:** one line per request on stderr, in the same format.

Neither logs a description, an answer, a user id or a key. Errors (500) are logged with their stack
trace.

## Watching the cost

Every Claude call is one line in `engine/state/usage.jsonl`:

```json
{"time": "2026-12-22T14:03:11", "kind": "answer", "model": "claude-sonnet-5-5", "effort": "high",
 "input_tokens": 21345, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 9876,
 "output_tokens": 4012, "cost_usd": 0.0838, "priced": true}
```

The values above show the format; they are not a real call. `kind` says what the call was for:

| kind | the call |
|---|---|
| `intake` | Claude's questions |
| `follow-up check` | whether a second round of questions is needed |
| `query` | search phrases for a follow-up |
| `answer` | the paper |

To total a day:

```bash
python -c "import json,sys; d=sys.argv[1]; print(round(sum(json.loads(l)['cost_usd'] for l in open('engine/state/usage.jsonl') if l.startswith('{\"time\": \"'+d)),4))" 2026-12-22
```

The engine reads the same file to enforce `MIZAN_DAILY_BUDGET`, so keep it in place. Check the real bill
in the Anthropic Console as well: the file is the engine's own estimate, made at the published prices.

## Your lawyers

Papers suggest lawyers from `engine/data/lawyers.json`. Until that file exists, the examples in
`engine/data/lawyers.example.json` are used, and every paper says `lawyers_are_examples: true`.

```json
{"lawyers": [
  {"id": "L-17", "name": "…", "license_no": "…",
   "specialties": ["commercial", "companies"], "cities": ["الرياض", "جدة"],
   "years_experience": 12, "rating": 4.8, "reviews": 31, "price_from": 300,
   "languages": ["العربية", "الإنجليزية"], "bio": "…", "booking_url": "https://your-platform/lawyers/L-17",
   "available": true}
]}
```

- `specialties`: the practice areas of [06-data-model.md](06-data-model.md#paper), or `general` (offered
  when no lawyer covers a case's area).
- `available: false` hides a lawyer.
- `booking_url`: where the card's button leads on your platform.

Restart the engine after changing the file.

## Updating the library and the model

The library in `engine/data/` comes from the main Mizan project, which collects new rulings and laws:
`corpus.jsonl` (the rulings), `laws.jsonl` (the article texts), and `intake_topics.json` (the question
bank). To update:

1. Replace the files in `engine/data/`.
2. Run `python train.py` in `engine/`, which rebuilds `engine/model/`.
3. Restart the engine.

A running engine also picks up a new `model/` without a restart. New rulings make `auto` keep more cases
with Mizan's engine.

## Rotating keys

| key | where | how |
|---|---|---|
| Claude (`ANTHROPIC_API_KEY`) | `engine/.env` | Create a new key in the Anthropic Console, put it in `engine/.env`, restart the engine, then delete the old key in the Console. |
| Your platform's key (`API_KEYS`) | `api/.env` | Add the new key: `API_KEYS=old,new`. Restart the API. Switch your backend to the new key, then remove the old one and restart again. No downtime. |
| The engine key | `MIZAN_ENGINE_KEY` in `api/.env` and `MIZAN_API_KEYS` in `engine/.env` | Same pattern. Add the new key to the engine (`MIZAN_API_KEYS=old,new`) and restart it. Then change `MIZAN_ENGINE_KEY` and restart the API. Then remove the old key from the engine. |

The delivered Claude key was shared during development: rotate it before going live.

## Backups

Back up:

- `engine/state/`: usage records and daily counts;
- `engine/training/`: your lawyers' cases;
- the two `.env` files, in your secrets manager.

Everything else can be rebuilt from this package.
