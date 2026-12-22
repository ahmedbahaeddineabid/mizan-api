# 7. Errors

Every error has the same shape, whichever service raised it:

```json
{"error": {"code": "user_daily_limit", "message": "استُخدمت التحليلات الكاملة المتاحة لهذا المستخدم اليوم (5)."}}
```

- `code` is stable: branch on it.
- `message` is Arabic and can be shown to the person as it is.
- Validation errors add `details`: a list of problems, in English, for developers.

```json
{"error": {"code": "invalid_request", "message": "الطلب غير صحيح.",
           "details": ["engine must be one of the following values: mizan, auto, claude"]}}
```

- During a stream, an error arrives as the `error` event, with the same object plus `status`
  ([05-streaming.md](05-streaming.md)).
- Every error response is sent with `Cache-Control: no-store`.

## Codes

### Your request

| status | code | when | what to do |
|---|---|---|---|
| 400 | `invalid_request` | the body or query fails validation (see `details`) | fix the request |
| 400 | `invalid_json` | the body is not valid JSON | fix the request |
| 400 | `missing_field` | a required text is only spaces | ask the person to write something |
| 400 | `invalid_field`, `too_long` | a field of the wrong type or length, caught by the engine | fix the request |
| 400 | `invalid_engine` | `engine` is not `mizan`, `auto` or `claude` | fix the request |
| 400 | `invalid_answers` | an answer for a question index that does not exist | resend with the indexes of `questions` |
| 400 | `missing_user` | no `X-User-Id` | send your user id |
| 400 | `invalid_user` | `X-User-Id` longer than 128 characters | send a shorter id |
| 401 | `unauthorized` | the key is missing or wrong | check `API_KEYS` |
| 404 | `not_found` | an unknown route; or a consultation that does not exist, has expired (24 hours after its last call), or belongs to another user id | start a new consultation |
| 404 | `no_paper` | `paper.html` for a consultation with no paper yet, or a wrong `n` | |
| 409 | `no_pending_questions` | answers sent when nothing is pending: already answered, or the same answers sent twice at once | `GET` the consultation and show what it holds |
| 409 | `nothing_to_upgrade` | upgrade with no Mizan paper to upgrade, or already upgraded | hide the upgrade button (follow `upgrade_available`) |
| 413 | `too_large` | the body is over 64 KB | descriptions and answers are at most 4,000 characters each |

### Claude (engine `claude`, and the upgrade)

`auto` never returns these: it answers with Mizan's engine and says why in `routing.reason`.

| status | code | when | what to do |
|---|---|---|---|
| 429 | `user_daily_limit` | this user id has had its Claude papers for today (`MIZAN_FULL_PER_VISITOR`) | offer `mizan`; it resets at midnight, server time |
| 429 | `daily_budget_reached` | today's Claude budget for all users is spent (`MIZAN_DAILY_BUDGET`) | offer `mizan`; it resets at midnight |
| 502 | `claude_failed` | Anthropic's API failed or refused the call | the questions stay pending: retry, or send the same answers with `mizan` |
| 503 | `claude_not_configured` | the engine has no `ANTHROPIC_API_KEY` | use `mizan` or `auto` |

`GET /v1/engines` and each consultation's `claude` field tell you beforehand whether Claude is available
for this user. Use them to disable the choice rather than wait for a 429.

### The service

| status | code | when | what to do |
|---|---|---|---|
| 500 | `internal_error` | a bug; the details are in the server's log | report it with the time and the route |
| 502 | `engine_auth_failed` | the engine refused the API's key: `MIZAN_ENGINE_KEY` in `api/.env` is not one of `MIZAN_API_KEYS` in `engine/.env` | fix the settings |
| 503 | `engine_unavailable` | the API cannot reach the engine | check that the engine runs and that `MIZAN_ENGINE_URL` is right |
| 504 | `engine_timeout` | the engine took longer than `MIZAN_ENGINE_TIMEOUT_MS` (5 minutes) | retry; use streaming for Claude papers |

## Retrying

| | |
|---|---|
| Safe to retry | `GET` calls; `answers` after `claude_failed`, `engine_unavailable` or `engine_timeout`, since the questions stay pending |
| Not to retry as is | 400, 401, 404, 409, 413: the same request fails the same way |
| Retry later | 429: after midnight, or with another engine |

When retrying a call that writes a paper, check first with `GET /v1/consultations/{id}`: if the paper is
there (`status: "answered"`), show it instead.
