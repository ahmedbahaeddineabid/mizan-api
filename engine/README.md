# Mizan engine

The service behind the Mizan API. It holds the law library, the court rulings and the question bank,
and it writes the consultation papers, with Mizan's own engine or with Claude.

**Your platform does not call this service.** It calls the public API in `../api`, which calls this one.
The full documentation is in `../docs`.

## Run

Requires Python 3.12.

```bash
pip install -r requirements.txt
python server.py                    # 127.0.0.1:8000; interactive docs at /docs
python tests/test_api.py            # 39 offline checks
python tests/test_deep.py           # 45 offline checks: topics, benchmark, load, errors, auto, .env start-up
```

The tests never call Anthropic: `tests/mock_api.py` plays Claude.

Settings come from `.env` in this folder, read automatically (`.env.example` lists them). The delivered
`.env` holds:

- `ANTHROPIC_API_KEY`: the Claude key;
- `MIZAN_API_KEYS`: the key the public API uses to reach this service;
- the limits: $5 a day, and 5 Claude papers per user per day.

**`.env` is private.** It is excluded from git and Docker images.

## Engines

| engine | writes | cost |
|---|---|---|
| `mizan` | the library paper: facts, articles, deadlines, close rulings and their outcomes | free |
| `claude` | Claude's full analysis of the person's facts | about $0.05–0.15 a paper, within the limits |
| `auto` | Mizan's paper when the library covers the case (`MIZAN_AUTO_*`), otherwise Claude's; Mizan's when Claude is unavailable or fails | free when covered |

How `auto` decides, and the switcher: `../docs/03-engines-and-switcher.md`.

## Routes

The same routes as the public API, under `/v1`:

- `consultations`, `answers`, `messages`, `upgrade`, `paper.html`;
- `engines`, `search`, `laws`, `lawyers`;
- `health`, `paper.css`.

Callers send `Authorization: Bearer <MIZAN_API_KEYS>` and `X-User-Id`. See `../docs/04-api-reference.md`;
the public API adds request validation and its own keys in front of these routes.

## Settings

All of them are listed in `../docs/08-configuration.md`. The main ones:

| setting | default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | enables Claude |
| `MIZAN_API_KEYS` | none | keys accepted, comma-separated |
| `MIZAN_DEFAULT_ENGINE` | `mizan` | when a request names no engine |
| `MIZAN_DAILY_BUDGET`, `MIZAN_FULL_PER_VISITOR` | `20`, `5` | Claude's daily limits (delivered: `5`, `5`) |
| `MIZAN_AUTO_REQUIRE_TOPIC`, `_MIN_JUDGMENTS`, `_MIN_ARTICLES`, `_MIN_LEARNED_STEPS`, `_ALLOW_GAPS` | `1`, `2`, `2`, `0`, `0` | when `auto` keeps Mizan's paper |
| `MIZAN_HOST`, `PORT` | `127.0.0.1`, `8000` | where to listen |
| `MIZAN_OWN_MODEL_URL` | none | your own trained model |

## Training

`python train.py` learns from the court rulings and from your lawyers' papers
(`training/lawyer_cases.jsonl`), never from Claude's papers. The other commands are `eval`, `export`,
`draft` and `status`. See `../docs/11-training.md`.

## The library

The library is in `data/`:

| file | holds |
|---|---|
| `corpus.jsonl` | 1,736 rulings: the Ministry of Justice portal and its rulings collections of 1434 and 1435 AH (civil, commercial, real estate, personal status, traffic, criminal) |
| `laws.jsonl` | 7 laws, 1,644 articles |
| `intake_topics.json` | the question bank: 22 topics |
| `lawyers.example.json` | example lawyers |

The laws are:

- نظام المعاملات المدنية (721 articles);
- اللائحة التنفيذية لنظام المحاكم التجارية (281);
- نظام الأحوال الشخصية (252);
- نظام المرافعات الشرعية (168);
- نظام الإثبات (129);
- نظام المحاكم التجارية (76);
- نظام التنفيذ (17).

Not loaded yet: the Labour, Companies and Traffic laws. Papers say so in `notes`.

To update, replace the files, run `python train.py`, and restart. For your real lawyers, create
`data/lawyers.json` (format in `../docs/09-deployment.md`).

## Layout

```
server.py            HTTP server (standard library only)
train.py             training, evaluation, export
mizan/service.py     the consultation flow and the engine choice (mizan, claude, auto)
mizan/engine.py      Mizan's own engine, and the own-model slot
mizan/legal_assistant.py, report_view.py, arabic_numbers.py, openapi.py   search, questions, Claude, HTML
data/  the library        model/  what training learned        training/  lawyers' cases
state/ Claude usage and daily counts (created at run)        tests/  offline tests and the benchmark
```
