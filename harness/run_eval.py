"""Run the eval set against one or more systems and score by result-set match.

  python -m harness.run_eval --backend sqlite:sample/sample.db --systems gold
  python -m harness.run_eval --backend databricks --systems bare,ontology,genie --runs 3

Compare context sources side by side (each --context becomes a system):

  python -m harness.run_eval --backend sqlite:sample/sample.db \\
      --context yaml=ontology/claims --context docs=examples/context_mixed --systems bare,yaml,docs
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

from .backends import MAX_ROWS, make_backend
from .compare import compare
from .context import load as load_context, parse_spec
from .questions import load as load_questions, validate as validate_questions
from .report import render_html
from .systems import RESERVED, make_system


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", action="append", metavar="[NAME=]SPEC",
                    help="context source; repeat to compare several. See harness/context.py. "
                         "Default: ontology=ontology/claims")
    ap.add_argument("--ontology", help="older name for --context")
    ap.add_argument("--context-budget", type=int, default=40000,
                    help="characters of context sent per question; larger sources are searched per question")
    ap.add_argument("--schema-file", help="table/column listing for the bare baseline")
    ap.add_argument("--questions", default="evals/questions.yaml")
    ap.add_argument("--backend", required=True, help="databricks | sqlite:<path>")
    ap.add_argument("--systems", default="gold", help="comma list: gold,bare,ontology,genie")
    ap.add_argument("--runs", type=int, default=1, help="repeats per question (LLMs vary)")
    ap.add_argument("--only", help="comma list of question ids")
    ap.add_argument("--out", default="results")
    ap.add_argument("--fail-under", type=float, help="exit 1 if any system scores below this percent")
    args = ap.parse_args()

    specs = list(args.context or []) + ([args.ontology] if args.ontology else []) or ["ontology/claims"]
    contexts = {}
    for i, arg in enumerate(specs):
        name, spec = parse_spec(arg, "ontology" if i == 0 else f"context{i + 1}")
        if name in RESERVED or name in contexts:
            raise SystemExit(f"Context name '{name}' is reserved or used twice; write NAME=SPEC with another name")
        contexts[name] = load_context(spec, name)
        errs = contexts[name].validate()
        if errs:
            raise SystemExit(f"Context '{name}' invalid:\n  " + "\n  ".join(errs))
    backend = make_backend(args.backend)
    if args.schema_file:
        schema_text = Path(args.schema_file).read_text()
    else:
        schema_text = next((c.schema_only() for c in contexts.values() if c.schema_only()), None)
        if not schema_text and hasattr(backend, "schema_text"):
            schema_text = backend.schema_text()
    questions = load_questions(args.questions)
    errs = validate_questions(questions)
    if errs:
        raise SystemExit("Question file invalid:\n  " + "\n  ".join(errs))
    if args.only:
        keep = set(args.only.split(","))
        questions = [q for q in questions if q["id"] in keep]

    # Gold answers once.
    gold = {}
    for q in questions:
        _, rows = backend.run(q["gold_sql"])
        if len(rows) > MAX_ROWS:
            raise SystemExit(f"{q['id']}: gold result exceeds {MAX_ROWS} rows; aggregate it")
        gold[q["id"]] = rows

    out_dir = Path(args.out) / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for sys_name in args.systems.split(","):
        system = make_system(sys_name.strip(), contexts, schema_text, args.context_budget)
        for q in questions:
            for run in range(1, args.runs + 1):
                rec = {"system": system.name, "id": q["id"], "run": run, "question": q["question"],
                       "tags": q.get("tags", []), "difficulty": q.get("difficulty", "n/a")}
                t0 = time.time()
                try:
                    ans = system.answer(q, backend)
                    rec.update(ans)
                    if not ans["sql"]:
                        rec.update(ok=False, reason="no SQL produced")
                    else:
                        _, rows = backend.run(ans["sql"])
                        tol = q.get("tolerance", {})
                        ok, reason = compare(gold[q["id"]], rows, q.get("ordered", False),
                                             tol.get("abs", 0.01), tol.get("rel", 1e-3))
                        rec.update(ok=ok, reason=reason)
                except Exception as e:  # noqa: BLE001
                    rec.update(ok=False, reason=f"error: {type(e).__name__}: {e}")
                rec["seconds"] = round(time.time() - t0, 2)
                records.append(rec)
                print(f"{'PASS' if rec['ok'] else 'FAIL'}  {system.name:9} {q['id']:8} {rec['reason']}")

    with open(out_dir / "results.jsonl", "w") as f:
        for r in records:
            f.write(json.dumps(r, default=str) + "\n")
    summary = summarize(records)
    (out_dir / "summary.md").write_text(summary)
    meta = {"when": time.strftime("%Y-%m-%d %H:%M"), "backend": args.backend.split(":")[0],
            "questions": f"{len(questions)} questions", "runs": f"{args.runs} run(s) each",
            "sources": "; ".join(f"{n} = {c.origin}" for n, c in contexts.items() if c.origin)}
    (out_dir / "scorecard.html").write_text(render_html(records, meta))
    print("\n" + summary + f"\nSaved to {out_dir}/ (open scorecard.html)")

    if args.fail_under is not None:
        low = {}
        for r in records:
            low.setdefault(r["system"], []).append(r["ok"])
        low = {s: 100 * sum(v) / len(v) for s, v in low.items() if 100 * sum(v) / len(v) < args.fail_under}
        if low:
            raise SystemExit("Below --fail-under: " + ", ".join(f"{s} {v:.0f}%" for s, v in low.items()))


def _pct(rs):
    return f"{100 * sum(r['ok'] for r in rs) / len(rs):.0f}% ({sum(r['ok'] for r in rs)}/{len(rs)})"


def summarize(records) -> str:
    by_sys = defaultdict(list)
    for r in records:
        by_sys[r["system"]].append(r)
    systems = list(by_sys)
    lines = ["## Accuracy by system", "", "| system | accuracy | avg attempts | avg tokens | avg sec |",
             "|---|---|---|---|---|"]
    for s, rs in by_sys.items():
        n = len(rs)
        lines.append(f"| {s} | {_pct(rs)} | {sum(r.get('attempts', 0) for r in rs) / n:.1f} "
                     f"| {sum(r.get('tokens', 0) for r in rs) / n:.0f} "
                     f"| {sum(r['seconds'] for r in rs) / n:.1f} |")

    for field in ("difficulty", "tags"):
        groups = defaultdict(lambda: defaultdict(list))
        for r in records:
            vals = r[field] if isinstance(r[field], list) else [r[field]]
            for v in vals:
                groups[v][r["system"]].append(r)
        lines += ["", f"## Accuracy by {field}", "", "| " + field + " | " + " | ".join(systems) + " |",
                  "|" + "---|" * (len(systems) + 1)]
        for v in sorted(groups):
            lines.append(f"| {v} | " + " | ".join(
                _pct(groups[v][s]) if groups[v][s] else "-" for s in systems) + " |")

    fails = [r for r in records if not r["ok"]]
    lines += ["", f"## Failures ({len(fails)})", ""]
    lines += [f"- **{r['system']} / {r['id']}** (run {r['run']}): {r['reason']}" for r in fails] or ["None."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
