# Mizan API

Mizan (ميزان) gives people in Saudi Arabia a first consultation on a legal problem, in plain Arabic:

1. The person describes the problem.
2. Mizan asks about the facts the ruling turns on.
3. Mizan writes a consultation paper:
   - what Saudi law says, quoting the official article texts;
   - what courts decided in similar published cases;
   - the deadlines;
   - what to do now;
   - lawyers from your platform for the case.

This folder is everything your platform needs to offer it: an HTTP API to call from your backend, and the
engine behind it.

## What is in this folder

```
api/        The public API (NestJS 12, TypeScript). Your platform calls this one.
engine/     The Mizan engine (Python 3.12): the law library, the court rulings, the question bank,
            Mizan's own engine and the Claude integration. Internal: only api/ calls it.
docs/       The full documentation (start with docs/01-architecture.md).
docker-compose.yml   Runs both services together.
```

## Engines: the switcher

Each consultation (and each answer within it) can use one of three engines:

| engine | what it is | cost |
|---|---|---|
| `mizan` | Mizan's own engine: a paper built from the library (facts, articles, deadlines, similar rulings and their outcomes) | free |
| `claude` | Claude's full analysis of the person's facts: an assessment of their position, steps, calculations | about $0.05–0.15 a paper, limited per user per day |
| `auto` | Mizan's engine first. Claude is used only when Mizan's library does not cover the case | free when covered, paid otherwise |

`GET /v1/engines` gives the choices, in Arabic, ready for a switcher in your UI. Each paper says which
engine wrote it and why (`routing`). See [docs/03-engines-and-switcher.md](docs/03-engines-and-switcher.md).

## Run it

You need Python 3.12 and Node.js 22.12 or later (24 recommended).

```bash
# 1. The engine (terminal 1)
cd engine
pip install -r requirements.txt
python server.py                 # listens on 127.0.0.1:8000 (internal)

# 2. The API (terminal 2)
cd api
npm ci
npm run build
npm run start:prod               # http://localhost:3000, interactive docs at http://localhost:3000/docs
```

Or both with Docker: `docker compose up --build`, then open http://localhost:3000/docs.

### Set the keys first

This copy has no `.env` files: keys are not shared through Drive. Create them from the examples:

```bash
cp engine/.env.example engine/.env
cp api/.env.example api/.env
```

Then fill in:

- **`engine/.env`**:
  - `ANTHROPIC_API_KEY`: the Claude key. The project owner sends it to you privately;
  - `MIZAN_API_KEYS`: an engine key you make (below);
  - `MIZAN_DAILY_BUDGET=5`: the Claude budget, $5 a day. Keep it unless the owner says otherwise.
- **`api/.env`**:
  - `API_KEYS`: the key your platform will send. Make one (below);
  - `MIZAN_ENGINE_KEY`: the same engine key as `MIZAN_API_KEYS` above.

Make each key with:

```bash
python -c "import secrets; print('mzn_' + secrets.token_urlsafe(32))"
```

Without `ANTHROPIC_API_KEY`, everything still runs on Mizan's own engine (`mizan`); only `claude`
and the Claude half of `auto` need it.

**Both `.env` files are private.** git and Docker are set to leave them out. Never put them in an app,
a repository, an image or a shared folder.

### First call

```bash
KEY=$(grep '^API_KEYS=' api/.env | cut -d= -f2)
curl -s http://localhost:3000/v1/consultations \
  -H "Authorization: Bearer $KEY" -H "X-User-Id: 42" -H "Content-Type: application/json" \
  -d '{"description": "اشتريت سيارة مستعملة من معرض وظهر فيها عيب في القير والمعرض رفض يرجعها", "engine": "auto"}'
```

On Windows (cmd, PowerShell or Git Bash), Arabic typed in a command line can reach the API as `?` marks. Put the body in a UTF-8 file and send it with `--data-binary @body.json` instead. Calls from your backend's HTTP client are not affected.

The answer has `status: "questions"` with the questions to show. Send the answers to
`POST /v1/consultations/{id}/answers` and the paper comes back. The whole flow is in
[docs/02-integration-guide.md](docs/02-integration-guide.md).

## Documentation

| | |
|---|---|
| [01-architecture.md](docs/01-architecture.md) | How the pieces fit, where data lives, what to expose |
| [02-integration-guide.md](docs/02-integration-guide.md) | Step by step: the screens, the calls, code for a backend and a NestJS app |
| [03-engines-and-switcher.md](docs/03-engines-and-switcher.md) | mizan, claude, auto; how auto decides; the switcher UI; costs |
| [04-api-reference.md](docs/04-api-reference.md) | Every endpoint: headers, bodies, responses, errors |
| [05-streaming.md](docs/05-streaming.md) | Showing Claude's paper while it is written (server-sent events) |
| [06-data-model.md](docs/06-data-model.md) | Consultation, paper, report, routing, sources: every field |
| [07-errors.md](docs/07-errors.md) | The error format and every code, with what to do |
| [08-configuration.md](docs/08-configuration.md) | Every setting of both services |
| [09-deployment.md](docs/09-deployment.md) | Docker, reverse proxy, scaling, monitoring cost, updates, key rotation |
| [10-security-and-privacy.md](docs/10-security-and-privacy.md) | Keys, personal data, logs, hosting |
| [11-training.md](docs/11-training.md) | Making Mizan's engine cover more cases over time |
| [12-testing.md](docs/12-testing.md) | The test suites (none of them spends credit) |

The API's own description: `http://localhost:3000/docs` (interactive) and `api/openapi.json`.

## Tests

```bash
cd engine && python tests/test_api.py && python tests/test_deep.py   # 39 + 45 checks
cd api && npm run test:e2e                                           # 24 end-to-end checks through the API
```

None of them contacts Anthropic: a local stand-in plays Claude.

## Before going live

- Host both services in the Kingdom: the cases are personal data under the PDPL.
- Claude's analysis sends the case to Anthropic's API. Say so in your privacy notice. The `mizan` engine
  sends nothing outside your servers.
- Replace the example lawyers with your real ones (`engine/data/lawyers.json`, see
  [docs/09-deployment.md](docs/09-deployment.md)). Until then papers carry `lawyers_are_examples: true`.
- Present each paper as preliminary guidance, not a ruling. The paper says so itself. Offer a licensed
  lawyer alongside it.
