# 11. Training Mizan's engine

The aim is for Mizan's own engine to answer more cases over time, so fewer go to Claude and the cost
falls. `auto` makes use of this without any change on your side: as the engine covers more topics, more
cases stay free.

## What it may learn from

| source | where | what the engine learns |
|---|---|---|
| Published court rulings | `engine/data/corpus.jsonl` | How each ruling ended (for the claimant, partly, rejected, not heard, settled), whether the appeal court confirmed it, and the court's own words. Papers show these per ruling. |
| Your lawyers' papers | `engine/training/lawyer_cases.jsonl` | Per topic: the articles they rely on, the steps, the documents, and what changes when a fact is unknown. |
| **Not** Claude's papers | | Anthropic's terms do not allow training a competing model on Claude's outputs ([10-security-and-privacy.md](10-security-and-privacy.md#anthropics-terms-what-may-not-be-done-with-claudes-papers)). |

## Lawyers' papers

One case per line in `engine/training/lawyer_cases.jsonl`:

```json
{"id": "L-0001", "written_by": "lawyer id", "date": "2026-12-22",
 "description": "the problem as a person would describe it",
 "answers": {"<question>": "<answer>"}, "extra": "", "city": "الرياض",
 "paper": {"title": "…", "assessment": {"level": "conditional", "reason": "…"}, "summary": "…",
           "law": [...], "courts": [...], "calculations": [...], "unknowns": [...], "steps": [...],
           "strengths": [...], "weaknesses": [...], "documents": [...], "lawyer": "…"}}
```

The `paper` has the same fields as the API's `report` ([06-data-model.md](06-data-model.md#report)).

To start a case for a lawyer, run this in `engine/`:

```bash
python train.py draft "اشتريت سيارة مستعملة وظهر فيها عيب"
```

It prints the case with the questions Mizan asks for that description; the lawyer fills in the answers
and writes the paper. The cases can describe real consultations with names and numbers removed, or
typical cases written for the purpose.

What the engine reuses from them:

- an item (a step, a document, an article, an unknown fact's effect) only once it recurs in at least
  `MIZAN_MIN_SUPPORT` papers on the same topic (default 2);
- only its general wording, with no amounts or dates.

So once two lawyers' papers on a topic share a step or a document, Mizan's papers on that topic show it.

## Commands

Run in `engine/`:

| command | does |
|---|---|
| `python train.py` | Learns from the rulings and the lawyers' papers into `model/`. A running engine picks it up without a restart. |
| `python train.py eval` | Compares Mizan's paper with the lawyers' papers, leaving each case out in turn. It scores articles, steps, documents and assessment. |
| `python train.py status` | What is trained, and on how many cases. |
| `python train.py export` | The lawyers' papers as chat-format fine-tuning data: `training/finetune_train.jsonl` and `finetune_val.jsonl` (10% held out). |
| `python train.py eval --own` | The same comparison for your own model (below). |

## Your own model

With enough lawyers' papers (hundreds, across the topics), you can fine-tune an open Arabic model on the
export.

1. **Train.** Each example in the export holds Mizan's instructions, the sources exactly as the model will
   receive them, and the lawyer's paper as the answer.
2. **Serve.** Host the model in the Kingdom behind an OpenAI-compatible `/chat/completions` endpoint, for
   example vLLM, TGI or llama.cpp. It needs structured output (`response_format` with a JSON schema).
3. **Connect.** Set `MIZAN_OWN_MODEL_URL` (e.g. `http://gpu-host:8000/v1`), plus `MIZAN_OWN_MODEL_NAME`
   and, if needed, `MIZAN_OWN_MODEL_KEY`, in `engine/.env`, then restart the engine.
4. **Measure** with `python train.py eval --own` before relying on it.

Once connected:

- Mizan's engine has the model write the paper (`kind: "own_model"`), with the same sources, schema and
  citation checks.
- `auto` keeps those papers (`routing.reason: "own_model"`).
- If the model fails, the library paper is used; the person never sees an error.
