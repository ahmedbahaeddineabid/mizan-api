# 6. Data model

Field names are snake_case. The TypeScript types are in `api/src/mizan/dto/responses.ts`, and the schemas
in `/openapi.json`.

## Consultation

What every consultation call returns.

| field | type | |
|---|---|---|
| `id` | string | `c_` + 20 hex characters. Keep it for the later calls. |
| `engine` | `mizan` \| `auto` \| `claude` | the engine chosen at the start (each paper records its own) |
| `status` | `questions` \| `answered` \| `article` | what to show now (see [02-integration-guide.md](02-integration-guide.md#screen-1-the-person-describes-the-problem)) |
| `created` | string | ISO time, the server's local time |
| `round` | number \| null | with pending questions: 1 = the first questions, 2 = follow-up questions |
| `question_source` | `bank` \| `claude` \| `standard` \| null | `bank`: the question bank (free). `claude`: written by Claude for this case. `standard`: general questions. |
| `topic` | string | the question-bank topic, e.g. «عيب في سيارة أو سلعة مشتراة»; empty when none |
| `understood` | `{question, answer}[]` | facts taken from the description, not asked again |
| `questions` | [Question](#question)[] | the pending questions (empty when none) |
| `papers` | [Paper](#paper)[] | every paper so far, oldest first; the current one is the last |
| `article` | [ArticleLookup](#articlelookup) \| null | the answer to «ما نص المادة …؟» |
| `upgrade_available` | boolean | offer Claude's analysis of the case (`POST …/upgrade`) |
| `claude` | [ClaudeState](#claudestate) | can this user get a Claude paper now |

### Question

| field | type | |
|---|---|---|
| `index` | number | send the answer under this index |
| `question` | string | |
| `why` | string | why it matters (with the article); show it under the question |
| `options` | string[] | answer buttons; empty = free text |

### ClaudeState

| field | type | |
|---|---|---|
| `available` | boolean | |
| `reason` | string \| null | `claude_not_configured`, `daily_budget_reached` or `user_daily_limit` |
| `remaining_today` | number | Claude papers left for this user today |

### ArticleLookup

| field | type | |
|---|---|---|
| `text` | string | the answer, in Markdown, with the article's official text |
| `articles` | `{law, number, status, text, url}[]` | the articles quoted |

## Paper

| field | type | |
|---|---|---|
| `n` | number | 1, 2, … within the consultation |
| `purpose` | `case` \| `follow_up` \| `upgrade` | |
| `engine` | `mizan` \| `claude` | the engine that wrote it |
| `kind` | `library` \| `own_model` \| `claude` | `library`: Mizan's library paper. `own_model`: your trained model ([11-training.md](11-training.md)). `claude`: Claude's analysis. |
| `routing` | [Routing](#routing) | which engine was asked for, which wrote it, and why |
| `report` | [Report](#report) | the content, for your own design |
| `html` | string | the paper, ready to show, in `<div class="mizan" dir="rtl" lang="ar">`; style it with `/v1/paper.css` |
| `lawyers_html` | string | the suggested lawyers as cards (empty when none) |
| `sources` | [Sources](#sources) | every article and ruling attached |
| `lawyers` | [Lawyer](#lawyer)[] | suggested lawyers for the area and city |
| `lawyers_are_examples` | boolean | `true` until your real lawyers are loaded |
| `topic` | string | the question-bank topic |
| `area` | string | practice area: `civil`, `commercial`, `companies`, `labor`, `personal_status`, `real_estate`, `traffic`, `criminal`, `enforcement`, `arbitration`, `administrative` |
| `area_label` | string | the area in Arabic, e.g. «مدني وعقود» |
| `city` | string | the person's city, if known |
| `notes` | string[] | what the library lacks for this case; show them |
| `cost_usd` | number | Claude usage for this paper, questions included; 0 for Mizan's engine |
| `created` | string | ISO time |

### Routing

| field | type | |
|---|---|---|
| `mode` | `mizan` \| `auto` \| `claude` | the engine asked for |
| `chosen` | `mizan` \| `claude` | the engine that wrote it |
| `reason` | string | `requested`, `upgrade`, `covered`, `own_model`, `not_covered`, `same_as_case`, `claude_failed`, `claude_not_configured`, `daily_budget_reached`, `user_daily_limit`: see [03-engines-and-switcher.md](03-engines-and-switcher.md#the-routing-of-each-paper) |
| `missing` | string[] | auto: the coverage rules the case failed (`no_topic`, `few_judgments`, `few_articles`, `few_learned_steps`, `library_gap`) |
| `signals` | object \| null | auto: `topic`, `judgments`, `articles`, `learned_steps`, `library_gaps`, `own_model` |

## Report

The paper's content. Claude and Mizan's engine fill the same fields, and a field with nothing in it is an
empty list or string.

| field | type | |
|---|---|---|
| `title` | string | |
| `assessment` | `{level, reason}` | `level`: `strong`, `conditional`, `weak` or `unclear`. `none` = no assessment; Mizan's library paper always gives `none`. |
| `summary` | string | the opening paragraph |
| `law` | `{explain, articles[], general_knowledge}[]` | the legal points. `articles`: `{law, number, quote, check, corrected_from?}`. `general_knowledge: true` = no article attached. |
| `courts` | `{explain, judgments[], outcome?}[]` | similar rulings. `judgments`: reference numbers into `sources.judgments[].ref`. `outcome` (Mizan's paper): `for`, `partly`, `against`, `not_heard`, `settled`. |
| `calculations` | `{item, method, result}[]` | amounts: compensation, delay, refunds |
| `unknowns` | `{fact, effect}[]` | what changes depending on a fact not yet known |
| `steps` | `{action, detail, deadline}[]` | what to do now, in order |
| `strengths`, `weaknesses` | string[] | of the person's position |
| `documents` | string[] | what to gather |
| `lawyer` | string | when and why to see a lawyer |
| `facts` | `{question, answer, source, why, articles[]}[]` | Mizan's paper: what the ruling turns on. `source`: «وصفك» (from the description), «إجابتك» (answered), or empty (unknown). |
| `deadlines` | `{law, number, clause}[]` | Mizan's paper: the time limits, with the clause that sets each one |

### The citation check

Every article cited in `law[].articles` is checked against the official text before you receive it. The
result is in `check`:

| `check` | meaning | show |
|---|---|---|
| `ok` | the quote matches the article | normally |
| `corrected` | the quote belongs to another article of the same law; the number was fixed, and `corrected_from` holds the number written | normally |
| `unverified` | the quote matches no article text | a warning: «لم تتطابق الإحالة مع نص المادة؛ راجعها قبل الاعتماد عليها» |
| `general` | no text attached (general knowledge) | as general guidance |

## Sources

| field | |
|---|---|
| `articles[]` | `law`, `number`, `label` (e.g. «المادة الرابعة والأربعون بعد الثلاثمائة»), `status` (original or amended), `law_status`, `text` (the official text), `url` (laws.moj.gov.sa), `why` |
| `judgments[]` | `ref` (the number the paper uses), `id`, `title`, `category`, `court`, `city`, `date_hijri`, `citation`, `url` (the Ministry of Justice portal, when published there), `summary`, `outcome` |

An article's `why` says why it is attached:

| `why` | |
|---|---|
| `bank` | one of the question-bank topic's articles |
| `question` | named in the question |
| `judgment` | cited by a close ruling |
| `search` | found by search |
| `procedure` | procedure for the area, e.g. the 15-day written notice before a commercial claim |
| `learned` | relied on by your lawyers' papers on the topic |

## Lawyer

From `engine/data/lawyers.json` ([09-deployment.md](09-deployment.md#your-lawyers)):

`id`, `name`, `license_no`, `specialties[]`, `cities[]`, `years_experience`, `rating`, `reviews`,
`price_from`, `languages[]`, `bio`, `booking_url`.

## Engine choice (`GET /v1/engines`)

| field | |
|---|---|
| `id` | `mizan`, `auto`, `claude` |
| `name`, `description` | Arabic, for the switcher |
| `cost` | `free`, `free_or_paid`, `paid` |
| `default` | used when a request names no engine |
| `available`, `reason` | can this user choose it now, and why not |
| `remaining_today` | claude: Claude papers left today |
| `uses_claude`, `rules` | auto: whether it can call Claude now, and its coverage rules |
