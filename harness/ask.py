"""Ask one question from the command line.

  python -m harness.ask "What is PMPM by client for 2025?" --backend sqlite:sample/sample.db
  python -m harness.ask "ER visits by state" --backend databricks --context hub=github:org/repo/docs

Needs LLM_BASE_URL, LLM_API_KEY and LLM_MODEL. Add --context-only to see what the model would be
given without calling a model or the warehouse.
"""
from __future__ import annotations

import argparse
import sys

from .agent import Agent
from .audit import DEFAULT_PATH, AuditLog


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--backend", default="sqlite:sample/sample.db", help="databricks | sqlite:<path>")
    ap.add_argument("--context", action="append", metavar="[NAME=]SPEC")
    ap.add_argument("--context-budget", type=int, default=40000)
    ap.add_argument("--max-rows", type=int, default=50)
    ap.add_argument("--context-only", action="store_true")
    ap.add_argument("--audit-log", default=DEFAULT_PATH, help="query log: a file path, 'stderr' or 'off'")
    a = ap.parse_args()
    agent = Agent(a.backend, a.context, a.context_budget, a.max_rows, AuditLog(a.audit_log))
    try:
        if a.context_only:
            text, ids = agent.search_context(a.question)
            print(text + f"\n\n({len(ids)} chunks, {len(text):,} characters)")
        else:
            print(agent.ask_text(a.question))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
