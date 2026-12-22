# 3. Engines and the switcher

Mizan has three engines. You choose one per consultation, and you can switch for any single answer.

| engine | writes | cost per paper | when Claude is unavailable |
|---|---|---|---|
| `mizan` | **Mizan's paper**, from the library: what the ruling turns on and the person's answers, the article behind each point, the deadlines, the closest rulings with their outcomes in the court's own words, and what training learned from your lawyers. It does not assess the person's position (`assessment.level: "none"`). | free | not affected |
| `claude` | **Claude's full analysis** of the person's facts: an assessment of their position, the law applied to their facts, rulings, calculations, unknown facts and what they change, steps with deadlines, strengths and weaknesses, documents. | about $0.05–0.15 (measured average $0.08) | error (429, 502 or 503) |
| `auto` | Mizan's paper when the library covers the case; otherwise Claude's analysis. | free when covered | Mizan's paper, with the reason |

Both papers have the **same structure** (`report`), so one screen shows either. Every article either
engine cites is checked against the official text.

## How `auto` decides

`auto` first builds Mizan's paper, which is free. It keeps that paper when the case is **covered**, meaning
all of these hold:

| rule | default | setting (engine) |
|---|---|---|
| the case belongs to a question-bank topic | required | `MIZAN_AUTO_REQUIRE_TOPIC=1` |
| close rulings in the library | at least 2 | `MIZAN_AUTO_MIN_JUDGMENTS=2` |
| articles attached | at least 2 | `MIZAN_AUTO_MIN_ARTICLES=2` |
| steps learned from your lawyers' papers on the topic | at least 0 | `MIZAN_AUTO_MIN_LEARNED_STEPS=0` |
| the library lacks nothing for the case (the area's main law is loaded, rulings exist) | required | `MIZAN_AUTO_ALLOW_GAPS=0` |

A paper written by your trained own model ([11-training.md](11-training.md)) is always kept.

Otherwise `auto` asks Claude, if this user can use Claude now. If they can't, or Claude fails, the person
gets Mizan's paper and `routing.reason` says why. `auto` never fails because of Claude.

For the questions, `auto` uses the question bank when the description fits a topic, which is free.
Otherwise the case will probably go to Claude anyway, so Claude writes questions specific to the case; if
Claude is unavailable, the standard questions are used.

**Follow-ups** go to the engine that wrote the case's paper: Mizan's paper gets Mizan's answers, Claude's
gets Claude's (`routing.reason: "same_as_case"`). After an upgrade, follow-ups go to Claude.

### What `auto` covers today

The default rules were run on the 22 question-bank topics. Mizan's engine keeps 14 of them:

| kept by Mizan's engine (free) | sent to Claude, and why |
|---|---|
| عيب في سيارة أو سلعة مشتراة | رهن مقابل دين: one close ruling |
| عربون والعدول عن الشراء أو الإيجار | مستحقات عمالية: the Labour Law is not in the library yet, no rulings |
| ثمن مبيع أو أقساط لم تُدفع | حادث مروري: the Traffic Law is not in the library yet |
| نقل ملكية أو إفراغ عقار أو سيارة | نزاع بين شركاء: the Companies Law is not in the library yet |
| فسخ بيع أو إبطاله | تحكيم: the Arbitration Law is not in the library yet |
| قرض أو دين شخصي | ابتزاز أو تهديد أو احتيال: the criminal laws are not in the library yet |
| مطالبة تجارية بقيمة توريد أو فواتير | تنفيذ حكم أو شيك: the new Enforcement Law is not in the library yet, no rulings |
| أتعاب المحاماة والتعويض عن التقاضي | غرامة تأخير أو تعويض اتفاقي: no rulings yet |
| نزاع مع مقاول | |
| حضانة الأطفال ونفقتهم وزيارتهم | |
| طلاق أو خلع أو فسخ نكاح | |
| ميراث وتركة | |
| إيجار وإخلاء | |
| تعدٍّ على أرض أو عقار | |

Descriptions that fit no topic also go to Claude. As the Mizan project adds rulings and laws to
`engine/data/`, and your lawyers add papers, more cases stay free; no change is needed in your code.

### Tuning

The rules are engine settings ([08-configuration.md](08-configuration.md)):

- **Stricter** (more cases to Claude): set `MIZAN_AUTO_MIN_JUDGMENTS=3`. Once your lawyers' papers are
  trained, also set `MIZAN_AUTO_MIN_LEARNED_STEPS=2`, so a topic stays free only when the paper also has
  the lawyers' steps.
- **Looser** (fewer cases to Claude): set `MIZAN_AUTO_ALLOW_GAPS=1`, or `MIZAN_AUTO_MIN_JUDGMENTS=1`.

`GET /v1/engines` returns the rules in force (`engines[1].rules`).

## The routing of each paper

Every paper has a `routing` object:

```json
"routing": {
  "mode": "auto",
  "chosen": "claude",
  "reason": "not_covered",
  "missing": ["few_judgments", "library_gap"],
  "signals": {"topic": "مستحقات عمالية: رواتب، فصل، مكافأة نهاية الخدمة", "judgments": 0, "articles": 0,
              "learned_steps": 0, "library_gaps": 1, "own_model": false}
}
```

| reason | meaning |
|---|---|
| `requested` | `mizan` or `claude` was asked for, and that engine wrote it |
| `upgrade` | written by `POST …/upgrade` |
| `covered` | auto kept Mizan's paper: the library covers the case |
| `own_model` | auto kept the paper of your trained own model |
| `not_covered` | auto sent the case to Claude; `missing` lists the rules it failed |
| `same_as_case` | a follow-up, answered by the engine of the case's paper |
| `claude_failed` | auto wanted Claude, Claude failed: Mizan's paper instead |
| `claude_not_configured`, `daily_budget_reached`, `user_daily_limit` | auto wanted Claude, Claude was not available: Mizan's paper instead |

`missing` can hold: `no_topic`, `few_judgments`, `few_articles`, `few_learned_steps`, `library_gap`.
`signals` (auto only) shows what the library held for the case.

## Building the switcher

```http
GET /v1/engines
```

```json
{
  "default": "mizan",
  "engines": [
    {"id": "mizan", "name": "محرك ميزان", "description": "ورقة من مكتبة ميزان: …", "cost": "free",
     "default": true, "available": true, "reason": null},
    {"id": "auto", "name": "تلقائي", "description": "يبدأ بمحرك ميزان، ويحيل القضية إلى التحليل الكامل حين لا تكفي مكتبة ميزان.",
     "cost": "free_or_paid", "default": false, "available": true, "reason": null, "uses_claude": true,
     "rules": {"require_topic": true, "min_judgments": 2, "min_articles": 2, "min_learned_steps": 0, "allow_library_gaps": false}},
    {"id": "claude", "name": "التحليل الكامل", "description": "تحليل كامل لوقائعك وتقدير لموقفك وخطوات مفصلة.",
     "cost": "paid", "default": false, "available": true, "reason": null, "remaining_today": 5}
  ]
}
```

- Show `name` and `description`, in the given order.
- Disable a choice when `available` is `false`. `reason` is `user_daily_limit`, `daily_budget_reached` or
  `claude_not_configured`.
- For `claude`, you can show `remaining_today`, for example «متبقٍ اليوم: 5».
- `auto` is always available. With `uses_claude: false` it answers with Mizan's engine only for now.
- Send the chosen `id` as `engine` when the consultation starts.

```tsx
// React sketch
const { engines } = await api('GET', '/v1/engines');
<SegmentedControl
  options={engines.map(e => ({ value: e.id, label: e.name, hint: e.description, disabled: !e.available }))}
  value={engine}
  onChange={setEngine}
/>
await api('POST', '/v1/consultations', { description, engine });
```

The list depends on the user, because Claude's limit is per user. Load it when screen 1 opens.

**Which engine to offer.** You can show all three. You can also hide the switcher, always send
`"engine": "auto"`, and offer Claude only through the upgrade button: free for the common cases, paid
only where it adds something. When a request names no engine, the engine's `MIZAN_DEFAULT_ENGINE` is used
(delivered: `mizan`).

## Switching mid-consultation

`engine` on `…/answers` and `…/messages` overrides the consultation's engine for that one paper.
`consultation.engine` keeps the engine chosen at the start, and each paper records its own (`engine`,
`routing`). Examples:

- the person started with `mizan` and wants Claude's analysis before answering: send the answers with
  `"engine": "claude"`;
- Claude failed (`claude_failed`): send the same answers with `"engine": "mizan"`;
- after Mizan's paper: `POST …/upgrade`, which is the same as answering again with Claude.

## Costs and limits

Two limits protect the Claude credit. Both are engine settings:

| setting | delivered | effect |
|---|---|---|
| `MIZAN_FULL_PER_VISITOR` | 5 | Claude papers per user id per day |
| `MIZAN_DAILY_BUDGET` | $5 | Claude spending per day, all users together, questions included |

Past either limit:

- `claude` returns 429 (`user_daily_limit`, `daily_budget_reached`);
- `auto` answers with Mizan's engine;
- `mizan` is never affected.

What each call costs:

- **A Claude paper:** about $0.05 to $0.15 with Sonnet 5.5, the default ($0.08 on average in the benchmark). The system prompt is cached, which cuts the cost of follow-ups.
- **Claude's questions,** for cases outside the question bank (`claude`, and `auto` without a topic): a
  short call costing a few cents.
- **Every question-bank topic:** free questions, whatever the engine.

Each Claude call is recorded in `engine/state/usage.jsonl` with its tokens and cost. Each paper's
`cost_usd` gives what that paper cost. See [09-deployment.md](09-deployment.md#watching-the-cost).
