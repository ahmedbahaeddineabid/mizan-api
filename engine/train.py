"""Train Mizan's own engine from the platform's own data (never from Claude's answers).

  python train.py                 learn from the court rulings and the lawyers' papers -> model/
  python train.py eval            how close the engine's paper is to the lawyers' papers (leave-one-out)
  python train.py eval --own      the same for the own model at MIZAN_OWN_MODEL_URL
  python train.py export          the lawyers' papers as a fine-tuning dataset for an own model
  python train.py draft "وصف"     a blank lawyer case for a description (the questions to answer)
  python train.py status

Sources:
  data/corpus.jsonl               the published rulings: each one's outcome and the court's own words
  training/lawyer_cases.jsonl     papers written by the platform's lawyers, one JSON per line:
     {"id": "L-0001", "written_by": "...", "date": "2026-12-22",
      "description": "...", "answers": {"<question>": "<answer>"}, "extra": "", "city": "",
      "paper": {<the consultation paper, same fields as the API's report>}}

What the engine learns from the lawyers' papers, per topic: the articles they rely on, the steps, the
documents to gather, and what changes when a fact is unknown. An item is used once it recurs in at least
MIZAN_MIN_SUPPORT papers (default 2), and only in its general wording (no amounts or dates).
"""
import argparse
import datetime
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

HOME = Path(__file__).resolve().parent
import mizan  # noqa: E402  (puts the core modules on the path)
mizan.load_env(HOME / ".env")  # settings from .env (ANTHROPIC_API_KEY, MIZAN_API_KEYS, ...)
os.environ.setdefault("MIZAN_API_HOME", str(HOME))
if (HOME / "data" / "corpus.jsonl").exists():
    os.environ.setdefault("MIZAN_DATA_DIR", str(HOME / "data"))

import engine as own  # noqa: E402
import legal_assistant as la  # noqa: E402

MODEL_DIR = HOME / "model"
TRAINING_DIR = HOME / "training"
CASES_FILE = TRAINING_DIR / "lawyer_cases.jsonl"
SIMILAR = 0.6  # word overlap for two items to count as the same step / document / fact


# ---------------------------------------------------------------------------
# Reading the lawyers' cases
# ---------------------------------------------------------------------------

def load_cases(path=None):
    path = path or CASES_FILE
    cases, problems = [], []
    if not path.exists():
        return cases, problems
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except ValueError:
            problems.append(f"line {n}: not JSON")
            continue
        missing = [k for k in ("description", "paper") if not case.get(k)]
        missing += [k for k in la.REPORT_SCHEMA["required"] if k not in (case.get("paper") or {})]
        if missing:
            problems.append(f"line {n} ({case.get('id', '?')}): missing {', '.join(missing)}")
            continue
        case.setdefault("id", f"line-{n}")
        cases.append(case)
    return cases, problems


def rebuild(library, case):
    """The case as Mizan sees it: question-bank topic, answers matched to its questions, the search
    results, and the exact text an own model receives for it (la.user_content)."""
    description = case["description"]
    info = la.bank_intake(library, description, no_claude=True)
    given = {}
    answers = case.get("answers") or {}
    if info:
        for i, q in enumerate(info.questions):
            a = answers.get(q["question"])
            if a is None:
                best = max(answers.items(), key=lambda kv: own.similarity(kv[0], q["question"]), default=None)
                if best and own.similarity(best[0], q["question"]) >= SIMILAR:
                    a = best[1]
            if a:
                given[i] = str(a)
        text = la.case_with_answers(info, given, case.get("extra", ""), case.get("city", ""))
    else:
        text = description + (f"\n\nأضاف: {case['extra']}" if case.get("extra") else "")
    conv = la.Conversation()
    turn = la.retrieve(library, conv, text, k=5, info=info)
    content, _ = la.user_content(conv, turn)
    sent = "\n\n".join(b["text"] for b in content)
    facts = la.case_facts(info, given)
    checked = la.verify_citations(json.loads(json.dumps(case["paper"])), turn, library)
    return {"info": info, "turn": turn, "facts": facts, "input": sent, "paper": checked,
            "key": (info.topic if info else "") or (f"area:{turn.area}" if turn.area else "")}


def cited(paper, ok_only=True):
    out = set()
    for point in paper.get("law") or []:
        for ref in point.get("articles") or []:
            if isinstance(ref, dict) and (not ok_only or ref.get("_check") in ("ok", "corrected")):
                out.add((ref.get("law"), ref.get("number")))
    return out


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------

def cluster(items, text_of):
    """Group (case_id, item) pairs whose texts are similar; each group: its items and support."""
    groups = []
    for cid, item in items:
        text = text_of(item)
        for g in groups:
            if own.similarity(text, g["head"]) >= SIMILAR:
                g["items"].append((cid, item))
                break
        else:
            groups.append({"head": text, "items": [(cid, item)]})
    for g in groups:
        g["support"] = len({cid for cid, _ in g["items"]})
    return sorted(groups, key=lambda g: -g["support"])


def representative(group, text_of):
    """The most central general wording of a group, or None if every wording is case-specific."""
    general = [item for _, item in group["items"] if own.general(text_of(item))]
    if not general:
        return None
    return max(general, key=lambda x: sum(own.similarity(text_of(x), text_of(y)) for _, y in group["items"]))


def learn(rebuilt):
    """{topic key: {articles, steps, documents, effects, cases}} from rebuilt lawyer cases."""
    by_key = {}
    for r in rebuilt:
        if r["key"]:
            by_key.setdefault(r["key"], []).append(r)
    topics = {}
    for key, rs in by_key.items():
        arts = Counter(a for r in rs for a in cited(r["paper"]))
        steps, docs, effects = [], [], []
        for g in cluster([(r["id"], s) for r in rs for s in r["paper"].get("steps") or [] if s.get("action")],
                         lambda s: s["action"]):
            rep = representative(g, lambda s: f"{s['action']} {s.get('detail', '')}")
            if rep is None:
                rep = representative(g, lambda s: s["action"])
                if rep is None:
                    continue
                rep = {"action": rep["action"]}
            deadline = Counter(s.get("deadline") for _, s in g["items"] if s.get("deadline") and own.general(s["deadline"]))
            steps.append({"action": rep["action"], "detail": rep.get("detail", ""),
                          "deadline": deadline.most_common(1)[0][0] if deadline else "", "support": g["support"]})
        for g in cluster([(r["id"], d) for r in rs for d in r["paper"].get("documents") or [] if d], str):
            rep = representative(g, str)
            if rep:
                docs.append({"text": rep, "support": g["support"]})
        for g in cluster([(r["id"], u) for r in rs for u in r["paper"].get("unknowns") or [] if u.get("fact")],
                         lambda u: u["fact"]):
            rep = representative(g, lambda u: u.get("effect", ""))
            if rep:
                effects.append({"question": g["head"], "effect": rep["effect"], "support": g["support"]})
        topics[key] = {"cases": len(rs),
                       "articles": [{"law": l, "number": n, "support": c} for (l, n), c in arts.most_common()],
                       "steps": steps, "documents": docs, "effects": effects}
    return topics


def train(library, quiet=False):
    MODEL_DIR.mkdir(exist_ok=True)
    outcomes = {c["id"]: own.judgment_outcome(c) for c in library.cases}
    counts = Counter(o["label"] or "unclear" for o in outcomes.values())
    (MODEL_DIR / "outcomes.json").write_text(json.dumps({"judgments": outcomes}, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    cases, problems = load_cases()
    rebuilt = []
    for case in cases:
        r = rebuild(library, case)
        r["id"] = case["id"]
        rebuilt.append(r)
    topics = learn(rebuilt)
    (MODEL_DIR / "knowledge.json").write_text(json.dumps({"topics": topics}, ensure_ascii=False, indent=1),
                                              encoding="utf-8")
    manifest = read_manifest()
    manifest.update({
        "trained_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "judgments": len(outcomes), "outcomes": dict(counts),
        "lawyer_cases": len(cases), "skipped_lines": problems,
        "unverified_citations": sum(1 for r in rebuilt for p in r["paper"].get("law") or []
                                    for a in p.get("articles") or [] if a.get("_check") == "unverified"),
        "topics": {k: {key: (len(v[key]) if isinstance(v[key], list) else v[key])
                       for key in ("cases", "articles", "steps", "documents", "effects")} for k, v in topics.items()},
        "min_support": own.MIN_SUPPORT,
    })
    (MODEL_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        print(f"rulings: {len(outcomes)} -> outcomes {dict(counts)}")
        print(f"lawyer cases: {len(cases)} usable" + (f", {len(problems)} skipped:" if problems else ""))
        for p in problems:
            print("   ", p)
        for k, v in manifest["topics"].items():
            print(f"   {k}: {v['cases']} cases, {v['steps']} steps, {v['documents']} documents, "
                  f"{v['articles']} articles, {v['effects']} unknown-fact notes")
        print(f"written to {MODEL_DIR}")
    return manifest


def read_manifest():
    try:
        return json.loads((MODEL_DIR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def recall(theirs, ours, text_of=str):
    if not theirs:
        return None
    return sum(any(own.similarity(text_of(t), text_of(o)) >= SIMILAR for o in ours) for t in theirs) / len(theirs)


def evaluate(library, use_own=False):
    cases, _ = load_cases()
    if not cases:
        print(f"no lawyer cases yet ({CASES_FILE}); nothing to compare against")
        return {}
    rebuilt = []
    for case in cases:
        r = rebuild(library, case)
        r["id"] = case["id"]
        rebuilt.append(r)
    engine = own.OwnEngine(library, MODEL_DIR)
    scores = {"articles": [], "steps": [], "documents": [], "assessment": []}
    for r in rebuilt:
        lawyer = r["paper"]
        if use_own:
            messages = [{"role": "system", "content": la.SYSTEM_PROMPT}, {"role": "user", "content": r["input"]}]
            ours = la.parse_partial_json(own.ask_own_model(messages) or "") or {}
            ours = la.verify_citations(ours, r["turn"], library)
            shown = cited(ours, ok_only=False)
            level = (ours.get("assessment") or {}).get("level")
            scores["assessment"].append(float(level == (lawyer.get("assessment") or {}).get("level")))
        else:
            others = [x for x in rebuilt if x is not r]
            engine.knowledge = learn(others)  # leave this case out
            ours = engine.library_report(r["turn"], r["facts"], r["info"].topic if r["info"] else "")
            shown = {(a["law"], a["number"]) for a, _ in r["turn"].articles}
            scores["assessment"].append(0.0)  # the library paper never assesses the person's position
        theirs = cited(lawyer)
        if theirs:
            scores["articles"].append(len(theirs & shown) / len(theirs))
        for key, text_of in (("steps", lambda s: s.get("action", "") if isinstance(s, dict) else s),
                             ("documents", str)):
            value = recall(lawyer.get(key) or [], ours.get(key) or [], text_of)
            if value is not None:
                scores[key].append(value)
    result = {k: (round(sum(v) / len(v), 3) if v else None) for k, v in scores.items()}
    result.update({"cases": len(rebuilt), "engine": "own_model" if use_own else "library",
                   "at": datetime.datetime.now().isoformat(timespec="seconds")})
    print(f"{result['engine']} vs the lawyers' papers ({len(rebuilt)} cases):")
    for k in ("articles", "steps", "documents", "assessment"):
        print(f"   {k:11} {'-' if result[k] is None else f'{result[k]:.0%}'}")
    manifest = read_manifest()
    manifest.setdefault("eval", {})[result["engine"]] = result
    MODEL_DIR.mkdir(exist_ok=True)
    (MODEL_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


# ---------------------------------------------------------------------------
# Export and drafts
# ---------------------------------------------------------------------------

def paper_only(paper):
    """The paper with only the schema's fields and no check marks: what the own model should write."""
    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if not str(k).startswith("_") and k not in ("check", "corrected_from")}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return {k: clean(paper[k]) for k in la.REPORT_SCHEMA["properties"] if k in paper}


def export(library, val_share=0.1):
    cases, problems = load_cases()
    if not cases:
        print(f"no lawyer cases yet ({CASES_FILE})")
        return
    TRAINING_DIR.mkdir(exist_ok=True)
    out = {"train": [], "val": []}
    for case in cases:
        r = rebuild(library, case)
        row = {"messages": [{"role": "system", "content": la.SYSTEM_PROMPT},
                            {"role": "user", "content": r["input"]},
                            {"role": "assistant", "content": json.dumps(paper_only(r["paper"]), ensure_ascii=False)}]}
        bucket = int(hashlib.sha256(str(case["id"]).encode()).hexdigest(), 16) % 100 < val_share * 100
        out["val" if bucket else "train"].append(row)
    for name, rows in out.items():
        path = TRAINING_DIR / f"finetune_{name}.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        print(f"{path}: {len(rows)} examples")
    if problems:
        print(f"{len(problems)} lines skipped (see python train.py)")


def draft(library, description):
    """A blank lawyer case: the description, the questions Mizan asks for it, and empty paper fields."""
    info = la.bank_intake(library, description, no_claude=True)
    questions = [q["question"] for q in info.questions] if info else [q["question"] for q in la.STANDARD_QUESTIONS]
    known = {k["question"]: k["answer"] for k in info.known} if info else {}
    case = {"id": "L-", "written_by": "", "date": datetime.date.today().isoformat(), "description": description,
            "answers": known | {q: "" for q in questions}, "extra": "", "city": "",
            "paper": {"title": "", "assessment": {"level": "unclear", "reason": ""}, "summary": "", "law": [],
                      "courts": [], "calculations": [], "unknowns": [], "steps": [], "strengths": [], "weaknesses": [],
                      "documents": [], "lawyer": ""}}
    print(json.dumps(case, ensure_ascii=False))


def status():
    m = read_manifest()
    cases, problems = load_cases()
    print(f"trained: {m.get('trained_at', 'never')}")
    print(f"rulings with outcomes: {m.get('judgments', 0)} {m.get('outcomes', {})}")
    print(f"lawyer cases: {len(cases)} usable now, {m.get('lawyer_cases', 0)} at the last training"
          + (f", {len(problems)} lines with problems" if problems else ""))
    for engine_name, r in (m.get("eval") or {}).items():
        print(f"last eval ({engine_name}, {r.get('cases')} cases): articles {r.get('articles')}, steps {r.get('steps')}, "
              f"documents {r.get('documents')}, assessment {r.get('assessment')}")
    print(f"own model: {own.OWN_MODEL_URL or 'not configured (MIZAN_OWN_MODEL_URL)'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="train", choices=["train", "eval", "export", "draft", "status"])
    parser.add_argument("text", nargs="?", help="the description (draft)")
    parser.add_argument("--own", action="store_true", help="eval: the own model at MIZAN_OWN_MODEL_URL")
    args = parser.parse_args(argv)
    if args.command == "status":
        return status()
    library = la.Library()
    if args.command == "train":
        train(library)
    elif args.command == "eval":
        if args.own and not own.OWN_MODEL_URL:
            sys.exit("set MIZAN_OWN_MODEL_URL first")
        evaluate(library, use_own=args.own)
    elif args.command == "export":
        export(library)
    elif args.command == "draft":
        if not args.text:
            sys.exit('usage: python train.py draft "وصف المشكلة"')
        draft(library, args.text)


if __name__ == "__main__":
    main()
