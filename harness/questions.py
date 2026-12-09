"""Load and check the eval question file.

  python -m harness.questions evals/questions.yaml
  python -m harness.questions evals/questions.yaml --backend sqlite:sample/sample.db

With --backend, every gold query is also executed and must return at least one row.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from .backends import MAX_ROWS, UnsafeSQL, guard, make_backend

REQUIRED = ["id", "question", "gold_sql", "difficulty"]
DIFFICULTY = {"easy", "medium", "hard"}


def load(path) -> list[dict]:
    return yaml.safe_load(Path(path).read_text())["questions"]


def validate(questions, backend=None) -> list[str]:
    errs, seen = [], set()
    for i, q in enumerate(questions):
        qid = q.get("id") or f"#{i + 1}"
        for k in REQUIRED:
            if not q.get(k):
                errs.append(f"{qid}: missing '{k}'")
        if qid in seen:
            errs.append(f"{qid}: duplicate id")
        seen.add(qid)
        if q.get("difficulty") and q["difficulty"] not in DIFFICULTY:
            errs.append(f"{qid}: difficulty must be one of {sorted(DIFFICULTY)}")
        if not isinstance(q.get("tags", []), list):
            errs.append(f"{qid}: tags must be a list")
        if not isinstance(q.get("ordered", False), bool):
            errs.append(f"{qid}: ordered must be true or false")
        if not q.get("gold_sql"):
            continue
        try:
            guard(q["gold_sql"])
        except UnsafeSQL as e:
            errs.append(f"{qid}: gold_sql rejected: {e}")
            continue
        if backend is not None:
            try:
                _, rows = backend.run(q["gold_sql"])
                if not rows:
                    errs.append(f"{qid}: gold_sql returned no rows")
                elif len(rows) > MAX_ROWS:
                    errs.append(f"{qid}: gold_sql returned more than {MAX_ROWS} rows; aggregate it")
            except Exception as e:  # noqa: BLE001
                errs.append(f"{qid}: gold_sql failed: {type(e).__name__}: {e}")
    return errs


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", default="evals/questions.yaml")
    ap.add_argument("--backend", help="databricks | sqlite:<path> (also runs every gold query)")
    a = ap.parse_args()
    qs = load(a.path)
    problems = validate(qs, make_backend(a.backend) if a.backend else None)
    for p in problems:
        print("ERROR", p)
    todo = sum(1 for q in qs if str(q.get("verified_by", "TODO")).upper().startswith("TODO"))
    print(f"{len(qs)} questions, {len(problems)} errors, {todo} not yet verified by a person")
    sys.exit(1 if problems else 0)
