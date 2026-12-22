# 2. Integration guide

This chapter takes you from the first call to a finished feature: the screens, the calls behind them, and
code for a backend.

Every call sends two headers:

| header | value |
|---|---|
| `Authorization` | `Bearer <key>`: one of `API_KEYS` in `api/.env`. `X-Api-Key: <key>` also works. |
| `X-User-Id` | your platform's id for the person, at most 128 characters. Consultations belong to it: another user id gets `404`. Claude's daily limit counts per user id. |

Bodies are JSON (`Content-Type: application/json`). All texts are Arabic and right to left.

## Two ways to integrate

### Option A: call the Mizan API from your backend (any language)

Run `api/` and `engine/` (see [09-deployment.md](09-deployment.md)) and call `http://<mizan-api>:3000/v1/...`
from your backend. Your apps call your backend as they do today, and the key stays on your servers.

```ts
// A minimal client for your backend (Node 18+, no dependencies).
const MIZAN = process.env.MIZAN_API_URL!;   // e.g. http://mizan-api:3000
const KEY = process.env.MIZAN_API_KEY!;     // one of API_KEYS

export async function mizan<T>(userId: string, method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${MIZAN}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${KEY}`,
      'X-User-Id': userId,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(5 * 60_000), // a Claude paper can take 2-3 minutes when not streamed
  });
  const data = await res.json();
  if (!res.ok) throw Object.assign(new Error(data.error.message), { status: res.status, code: data.error.code });
  return data as T;
}

// const c = await mizan<Consultation>(user.id, 'POST', '/v1/consultations', { description, engine: 'auto' });
```

The TypeScript types of every response are in `api/src/mizan/dto/responses.ts` (`Consultation`, `Paper`,
`Report`, ...). Copy them into your code.

### Option B: inside your NestJS backend

Copy the folder `api/src/mizan` into your project and install what it uses:

```bash
npm install @nestjs/config @nestjs/swagger class-validator class-transformer
```

Then pick one of two setups.

**Your own routes and auth.** Your services call the engine directly through `MizanEngineClient`; you
don't run `api/` at all:

```ts
// app.module.ts
import { ConfigModule } from '@nestjs/config';
import { MizanModule } from './mizan';

@Module({
  imports: [
    ConfigModule.forRoot({ isGlobal: true }),
    MizanModule.forRoot({ routes: false }), // the client only; reads MIZAN_ENGINE_URL, MIZAN_ENGINE_KEY
  ],
})
export class AppModule {}

// consultations.service.ts
import { MizanEngineClient } from './mizan';

@Injectable()
export class ConsultationsService {
  constructor(private readonly mizan: MizanEngineClient) {}

  start(user: User, description: string) {
    return this.mizan.createConsultation(user.id, { description, engine: 'auto' });
  }

  answer(user: User, id: string, answers: string[]) {
    return this.mizan.answer(user.id, id, { answers });
  }
}
```

**Mizan's routes inside your app.** `MizanModule.forRoot()` adds the `/v1/...` routes, which check
`API_KEYS` themselves. Copy what you need from `api/src/setup.ts`: the validation pipe, the error filter and
the 64 KB body limit.

The client's methods mirror the API:

| method | does |
|---|---|
| `createConsultation`, `getConsultation`, `answer`, `message`, `upgrade` | the consultation calls |
| `createConsultationStream`, `answerStream`, `messageStream`, `upgradeStream` | the same, streamed; each returns a web `Response` |
| `MizanEngineClient.events(response)` | reads a streamed `Response` as events |
| `engines`, `search`, `laws`, `lawyers`, `paperHtml`, `paperCss`, `health` | everything else |

Errors are thrown as `MizanApiError`, an `HttpException` already in the API's error format.

## The screens and the calls behind them

```
 ┌──────────────┐  POST /consultations   ┌──────────────┐  POST …/answers   ┌──────────────┐
 │ 1. Describe  │ ─────────────────────► │ 2. Questions │ ────────────────► │ 3. Paper     │
 │  (+switcher) │   status: questions    │              │  status: answered │              │
 └──────────────┘                        └──────────────┘                   └──────┬───────┘
        │ status: answered (nothing to ask) ─────────────────────────────────────► │
        │ status: article («ما نص المادة…؟») ──► show `article`                     │
                                                         POST …/messages (follow-up)│
                                                         POST …/upgrade (Claude)    ▼
                                                                            ┌──────────────┐
                                                                            │ 4. Follow-up │
                                                                            └──────────────┘
```

### Screen 1: the person describes the problem

A text box (up to 4,000 characters) and, if you offer it, the engine switcher.

Start with a welcome line, and let the person describe the problem in their own words. Don't suggest
cases. Load the switcher's choices with `GET /v1/engines`; see
[03-engines-and-switcher.md](03-engines-and-switcher.md).

```http
POST /v1/consultations
{"description": "اشتريت سيارة مستعملة من معرض قبل أسبوعين وظهر فيها عيب في القير والمعرض رفض يرجعها",
 "engine": "auto"}
```

```json
{
  "id": "c_b82ee643c909402d9abc",
  "engine": "auto",
  "status": "questions",
  "round": 1,
  "question_source": "bank",
  "topic": "عيب في سيارة أو سلعة مشتراة",
  "understood": [
    {"question": "متى استلمت السيارة أو السلعة؟", "answer": "قبل أقل من شهر"},
    {"question": "هل البائع تاجر (معرض أو محل أو وكالة) أم شخص عادي؟", "answer": "تاجر (معرض أو محل أو وكالة)"}
  ],
  "questions": [
    {
      "index": 0,
      "question": "هل كنت تعلم بالعيب عند الشراء، أو كان يمكن اكتشافه بفحص عادي؟",
      "why": "البائع لا يضمن عيباً كنت تعلمه أو كان يمكنك تبيّنه بفحص معتاد، إلا إذا ضمن لك سلامة المبيع منه أو تعمّد إخفاءه (المادة 339).",
      "options": ["لا، عيب خفي لا يظهر إلا بالاستعمال", "كان يمكن ملاحظته لكني لم أفحص", "كنت أعلم به"]
    }
  ],
  "papers": [],
  "article": null,
  "upgrade_available": false,
  "claude": {"available": true, "reason": null, "remaining_today": 5}
}
```

Branch on `status`:

| status | show |
|---|---|
| `questions` | screen 2 with `questions` |
| `answered` | screen 3 with `papers.at(-1)`: nothing needed asking |
| `article` | `article.text` (Markdown): the person asked for an article's text |

Keep the `id`: every later call uses it. A consultation lasts 24 hours after its last call.

### Screen 2: the questions

Usually 5 to 7 questions, each with:

- `question`;
- `why`, shown under it in a smaller font, so the person sees why it matters;
- `options`, shown as buttons; if empty, show a text field.

`understood` lists what Mizan already took from the description. You can show it as "فهمنا من وصفك:" so
the person can correct it in the free-text box. Let the person leave a question unanswered: an empty
answer means "not known", and the paper explains what changes depending on it.

```http
POST /v1/consultations/c_b82ee643c909402d9abc/answers
{"answers": ["لا، عيب خفي لا يظهر إلا بالاستعمال", "لا تذكر الضمان", "", "فوراً، برسالة مكتوبة", ""],
 "extra": "المعرض وعد بالإصلاح ثم رفض",
 "city": "جدة"}
```

| field | meaning |
|---|---|
| `answers` | A list in question order, or an object keyed by `index` (`{"0": "...", "3": "..."}`). Questions left out count as not known. |
| `extra` | Anything else the person wants to add (optional). |
| `city` | The person's city (optional), to suggest lawyers nearby. |
| `skip` | `true`: skip the questions and write the paper with what is known. |
| `engine` | Switch engine for this paper (optional). |

The response is the consultation with `status: "answered"` and the paper in `papers.at(-1)`.

**One more round.** When Claude wrote the questions (`question_source: "claude"`) and the answers still
leave the case unclear, the response can be `status: "questions"` again, with `round: 2` and 2 or 3
shorter questions. Show them the same way. This never happens for question-bank topics.

**If the paper fails** (for example Claude is unreachable with `engine: "claude"`), the questions stay
pending. Send the same answers again, or send them with `"engine": "mizan"`.

### Screen 3: the paper

```json
{
  "n": 1,
  "purpose": "case",
  "engine": "mizan",
  "kind": "library",
  "routing": {"mode": "auto", "chosen": "mizan", "reason": "covered", "missing": [],
              "signals": {"topic": "عيب في سيارة أو سلعة مشتراة", "judgments": 5, "articles": 8,
                          "learned_steps": 0, "library_gaps": 0, "own_model": false}},
  "report": {
    "title": "عيب في سيارة أو سلعة مشتراة",
    "assessment": {"level": "none", "reason": ""},
    "summary": "أعدّ ميزان هذه الورقة من مكتبته، دون تحليل آلي لوقائعك ودون تقدير لموقفك: …",
    "facts": [{"question": "متى استلمت السيارة أو السلعة؟", "answer": "قبل أقل من شهر", "source": "وصفك",
               "why": "لا تُسمع دعوى العيب بعد 180 يوماً من التسليم …",
               "articles": [{"law": "نظام المعاملات المدنية", "number": 344}]}],
    "deadlines": [{"law": "نظام المعاملات المدنية", "number": 344,
                   "clause": "١- لا تُسمع دعوى ضمان العيب بانقضاء (مائةٍ وثمانين) يوماً من تاريخ تسليم المبيع"}],
    "courts": [{"explain": "فسخ بيع سيارة معيبة: قُضي فيها للمدعي، وصدّقته محكمة الاستئناف. …",
                "judgments": [1], "outcome": "for"}],
    "law": [], "calculations": [], "unknowns": [], "steps": [], "strengths": [], "weaknesses": [],
    "documents": [], "lawyer": "لتحليل كامل لوقائعك وتقدير لموقفك …"
  },
  "html": "<div class=\"mizan\" dir=\"rtl\" lang=\"ar\">…</div>",
  "lawyers_html": "<div class=\"mizan\" dir=\"rtl\" lang=\"ar\">…</div>",
  "sources": {
    "articles": [{"law": "نظام المعاملات المدنية", "number": 344, "text": "١- لا تُسمع دعوى …", "why": "bank",
                  "url": "https://laws.moj.gov.sa/ar/legislation/PBbHmywh1XMp-Kyv3NtQLg"}],
    "judgments": [{"ref": 1, "id": "vol1435-45", "title": "فسخ بيع سيارة معيبة", "court": "المحكمة العامة بجازان",
                   "date_hijri": "٢٢/٠٧/١٤٣٥هـ", "outcome": "for"}]
  },
  "lawyers": [{"id": "example-2", "name": "محامية تجريبية (مثال ٢)", "cities": ["جدة", "مكة المكرمة"], "rating": 4.7}],
  "lawyers_are_examples": true,
  "topic": "عيب في سيارة أو سلعة مشتراة", "area": "civil", "area_label": "مدني وعقود", "city": "جدة",
  "notes": [], "cost_usd": 0, "created": "2026-12-22T13:40:12"
}
```

There are two ways to show it.

**The ready HTML (fastest).** Show `html`, then `lawyers_html`.

- Load the stylesheet once: `GET /v1/paper.css` (no key needed; cache it). It styles everything inside
  `.mizan`.
- The paper uses the fonts *IBM Plex Sans Arabic* and *Noto Naskh Arabic*. Load them in your page, or
  your own Arabic fonts are used.
- For a web view, or for printing to PDF, `GET /v1/consultations/{id}/paper.html?n=1` is a complete page
  with fonts and styles.
- The HTML includes the sources: the article texts, and the rulings with links to the Ministry of
  Justice portal.

**Your own design.** Build it from `report`, with the same sections as the HTML:

1. `title` and `summary`.
2. The assessment: `assessment.level` is `strong`, `conditional`, `weak` or `unclear`; `none` means no
   assessment, as in Mizan's library paper.
3. `facts`: what the ruling turns on, with the person's answers. Mizan's paper only.
4. `law`: the legal points, each with `articles` and the words quoted from them.
5. `courts`: similar rulings. `judgments` holds reference numbers into `sources.judgments`.
6. `deadlines` (Mizan's paper), `calculations`, and `unknowns` (what changes if a fact turns out
   differently).
7. `steps`, each with its deadline; `documents`; `strengths` and `weaknesses`.
8. `lawyer`: when to see one.

Field by field: [06-data-model.md](06-data-model.md).

**Show these too, whichever you choose:**

- `notes`: what the library lacks for this case (for example «نصوص نظام العمل غير متاحة في مكتبة ميزان
  بعد.»). Show them under the paper.
- Each cited article has a `check`. `ok` and `corrected` are fine; `corrected` means the number was fixed
  and `corrected_from` holds the one written. For `unverified`, show a small warning: the quote matched no
  article text. The HTML already does this.
- `lawyers_are_examples: true`: the lawyers are test entries. Hide them, or label them as test data,
  until your real list is loaded.
- Which engine wrote the paper: `engine` and `kind`. You might show "تحليل كامل" on Claude's papers.

### Screen 4: follow-ups and the upgrade

**Follow-up questions** about the same case:

```http
POST /v1/consultations/{id}/messages
{"text": "وهل يحق لي طلب تعويض عن مدة تعطل السيارة؟"}
```

This adds a paper (`purpose: "follow_up"`) to `papers`. While questions are still pending, a message is
taken as more details, and the case's paper is written. «ما نص المادة 65 من نظام الإثبات؟» is answered
straight from the law library, in `article`.

**The upgrade.** When `upgrade_available` is `true`, the last paper is Mizan's and the person can still
get Claude's analysis today. Offer a button:

> «احصل على تحليل كامل لقضيتك»

```http
POST /v1/consultations/{id}/upgrade
```

It adds Claude's paper of the same case (`purpose: "upgrade"`). It is paid and counts in the daily limits;
use streaming ([05-streaming.md](05-streaming.md)) so the person sees it being written.

## Streaming

Claude's paper takes 1 to 2 minutes. Add `?stream=1` to the four consultation calls to show it as it is
written. Mizan's papers arrive at once, so streaming is optional for them. See
[05-streaming.md](05-streaming.md).

## Errors

Every error is `{"error": {"code": "...", "message": "..."}}`. `message` is Arabic and can be shown to the
person; branch on `code`. The ones to handle in the UI:

| code | when | what to do |
|---|---|---|
| `user_daily_limit`, `daily_budget_reached` (429) | `engine: "claude"` past its limits | offer `mizan` (or use `auto`, which never fails on limits) |
| `claude_failed` (502) | Claude unreachable, `engine: "claude"` | retry, or send the same answers with `mizan` |
| `not_found` (404) | unknown, expired (24 h) or another user's consultation | start a new consultation |
| `no_pending_questions` (409) | answers sent twice | reload with `GET /v1/consultations/{id}` |
| `engine_unavailable` (503) | the engine is down | try again shortly |

All codes: [07-errors.md](07-errors.md).

## Checklist

- [ ] The key is only on your backend. Every call sends `X-User-Id`.
- [ ] Screen 1 shows a welcome line and a free text box, with no example cases. The switcher comes from
  `GET /v1/engines`.
- [ ] Questions show `why` and `options`. Empty answers are allowed; skipping is allowed.
- [ ] `status` is handled in all three cases: `questions` (round 2 included), `answered`, `article`.
- [ ] Papers are shown right to left. `notes` are shown, and `unverified` citations are flagged.
- [ ] Example lawyers are hidden or labelled until the real list is loaded.
- [ ] Claude's papers are streamed, or the client waits at least 5 minutes.
- [ ] 429, 502 and 503 are handled, and `mizan` is offered as the fallback.
- [ ] If people need their history, the papers are saved in your database: Mizan keeps them 24 hours.
- [ ] The privacy notice says Claude's analysis sends the case to Anthropic.
