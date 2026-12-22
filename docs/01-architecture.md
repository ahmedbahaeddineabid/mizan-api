# 1. Architecture

## The pieces

```
 Your apps (web, iOS, Android)
        │  your own API and sign-in
        ▼
 Your backend ──────────────►  Mizan API (api/, NestJS)        :3000   public to your backend only
                                 │  checks the key, the user id and the request
                                 │  one error format, docs at /docs
                                 ▼
                               Mizan engine (engine/, Python)  :8000   internal: only the API calls it
                                 │  questions, search, papers, limits
                                 ├── the library (engine/data): 7 laws, 1,644 articles,
                                 │   1,736 court rulings, 22 question-bank topics
                                 ├── Mizan's own engine (engine/model, from training)
                                 └── Claude (Anthropic API), only for the claude and auto engines
```

- **Mizan API (`api/`)** is the only thing your platform talks to. It is a NestJS 12 app that:
  - checks the caller's key and `X-User-Id`;
  - validates every request;
  - passes the call to the engine, live events included;
  - returns every error in one format.

  It holds no state: run as many copies as you like.
- **Mizan engine (`engine/`)** does the legal work:
  - it finds the question-bank topic and asks the questions;
  - it searches the articles and rulings;
  - it writes the paper with Mizan's own engine or with Claude, and checks every citation against the
    official text;
  - it enforces Claude's spending limits.

  It keeps the consultations in memory. Run **one** copy; see [Scaling](#scaling).
- **Claude** is called only by the engine, only for the `claude` engine and for the cases `auto` sends to it.

## Why two services

The legal work (Arabic search, the question bank, citation checks, the library) is in Python and shared
with the rest of the Mizan project. The API your developers integrate with is in NestJS, so it fits a
TypeScript backend. You can also copy its module into your own NestJS app (see
[02-integration-guide.md](02-integration-guide.md#option-b-inside-your-nestjs-backend)).

## A consultation, end to end

```
POST /v1/consultations        {description, engine}
   engine: question-bank topic found?  yes → its questions (free)
                                       no  → claude/auto: Claude writes them; mizan: standard questions
   ← status "questions"  (or "answered" when nothing needs asking, "article" for «ما نص المادة…؟»)

POST /v1/consultations/{id}/answers   {answers}
   engine: search articles and rulings for the case
           mizan  → Mizan's paper
           claude → Claude's paper (streamed if asked)
           auto   → Mizan's paper if the library covers the case, else Claude's
           every cited article checked against the official text
   ← status "answered", papers[-1] = the paper

POST /v1/consultations/{id}/messages  {text}      follow-up question → another paper
POST /v1/consultations/{id}/upgrade               Mizan's paper → Claude's analysis of the same case
```

## Where data lives

| what | where | how long |
|---|---|---|
| Consultations (description, answers, papers) | engine memory | 24 hours after the last call (`MIZAN_CASE_TTL_HOURS`); lost on restart; at most 5,000 at once (the oldest go first) |
| Claude usage: tokens and cost per call | `engine/state/usage.jsonl` | until you delete it |
| Claude papers per user per day | `engine/state/full_analyses.json` (user ids hashed) | rolling daily counts |
| The library | `engine/data/` | shipped; replace to update |
| What training learned | `engine/model/` | rebuilt by `python train.py` |
| Lawyers' cases for training | `engine/training/lawyer_cases.jsonl` | yours |

Mizan keeps no database. If your platform needs the consultation history, store what the API returns
(the paper's `report`, `html` and `sources`) in your own database, under your own retention rules.

## What to expose

- Expose **only the API** (port 3000), and only to your backend. Put it behind your HTTPS gateway.
- **Never expose the engine.** It has its own key, but it is meant to sit on a private network. In
  `docker-compose.yml` it has no published port.
- Do not call the API straight from a browser or a mobile app: its key would be in the app. Call it from
  your backend, which knows who the user is. If you must call it from a browser, set `CORS_ORIGINS`, but
  the key is then visible to users.

## Scaling

- **API:** stateless. Run several copies behind a load balancer.
- **Engine:** one copy. It handles many people at once: 24 simultaneous consultations were all answered in
  under 2 seconds in the tests. It keeps consultations in memory, so a second copy would not know the
  consultations of the first.

  To run several engine copies, route every call of a consultation to the same copy, by consultation id.
  Otherwise move the consultation store (`Service.cases` in `engine/mizan/service.py`) to a shared store
  such as Redis. The daily Claude counts in `engine/state/` would also need sharing.
- **Claude** calls take 1 to 2 minutes for a paper. They run in their own thread, so other people are not
  kept waiting.
