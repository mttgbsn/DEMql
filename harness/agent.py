"""The agent outside the eval: look up context, run read-only SQL, answer a question.

Used by the command line (python -m harness.ask) and by the MCP server (demql_mcp.py).
The warehouse connection and the context are opened on first use, so start-up is instant
and a bad connection shows up as a clear error on the call that needed it.
"""
from __future__ import annotations

import os
import threading

from .backends import make_backend
from .context import Context, load as load_context, parse_spec

LLM_VARS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")


def merge(contexts: dict) -> Context:
    """Several sources become one: every chunk keeps its source name in its id and title."""
    if len(contexts) == 1:
        return next(iter(contexts.values()))
    chunks = []
    for name, ctx in contexts.items():
        for c in ctx.chunks:
            chunks.append(type(c)(f"{name}/{c.id}", f"[{name}] {c.title}", c.text, c.kind, c.always))
    merged = Context("+".join(contexts), chunks,
                     schema=next((c.schema_only() for c in contexts.values() if c.schema_only()), None))
    merged.origin = "; ".join(f"{n} = {c.origin}" for n, c in contexts.items() if c.origin) or None
    return merged


def format_table(cols, rows, limit=50) -> str:
    def cell(v):
        if v is None:
            return ""
        if isinstance(v, float):
            return f"{v:,.4f}".rstrip("0").rstrip(".")
        return str(v).replace("|", "\\|").replace("\n", " ")

    shown = rows[:limit]
    out = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(cell(v) for v in r) + " |" for r in shown]
    if not rows:
        out.append("(no rows)")
    elif len(rows) > limit:
        out.append(f"\nShowing the first {limit} of {len(rows):,}+ rows. Aggregate or add a LIMIT to see less.")
    return "\n".join(out)


class Agent:
    def __init__(self, backend_spec: str, context_specs=None, budget=40000, max_rows=50):
        self.backend_spec, self.budget, self.max_rows = backend_spec, budget, max_rows
        self.context_specs = list(context_specs or ["ontology/claims"])
        self._backend = self._context = None
        self._lock = threading.Lock()

    # ---------- lazy resources ----------
    @property
    def backend(self):
        with self._lock:
            if self._backend is None:
                self._backend = make_backend(self.backend_spec)
            return self._backend

    @property
    def context(self) -> Context:
        with self._lock:
            if self._context is None:
                loaded = {}
                for i, arg in enumerate(self.context_specs):
                    name, spec = parse_spec(arg, "context" if i == 0 else f"context{i + 1}")
                    ctx = load_context(spec, name)
                    errs = ctx.validate()
                    if errs:
                        raise ValueError(f"Context '{name}' could not be loaded: " + "; ".join(errs))
                    loaded[name] = ctx
                self._context = merge(loaded)
            return self._context

    def reload_context(self) -> str:
        with self._lock:
            self._context = None
        ctx = self.context
        return f"Reloaded {len(ctx.chunks)} chunks ({ctx.size():,} characters)" + (f" from {ctx.origin}" if ctx.origin else "")

    # ---------- the four things an agent can do ----------
    def list_context(self) -> str:
        ctx = self.context
        lines = [f"{len(ctx.chunks)} items" + (f" from {ctx.origin}" if ctx.origin else "") + ":"]
        lines += [f"- [{c.kind}] {c.title}" for c in ctx.chunks]
        return "\n".join(lines)

    def search_context(self, question: str, budget=None):
        """Return (text, ids of the chunks used)."""
        return self.context.select(question, budget or self.budget)

    def run_sql(self, sql: str) -> str:
        cols, rows = self.backend.run(sql)  # the backend rejects anything that is not a single SELECT
        return format_table(cols, rows, self.max_rows)

    @staticmethod
    def model_configured() -> bool:
        return all(os.environ.get(v) for v in LLM_VARS)

    def ask(self, question: str) -> dict:
        if not self.model_configured():
            raise ValueError("No model configured. Set " + ", ".join(LLM_VARS) + ".")
        from .systems import LLMSystem

        ans = LLMSystem("ask", lambda q: self.search_context(q)).answer({"question": question}, self.backend)
        cols, rows = self.backend.run(ans["sql"])
        return {"question": question, "sql": ans["sql"], "columns": cols, "rows": rows,
                "table": format_table(cols, rows, self.max_rows), "attempts": ans["attempts"],
                "context_chunks": ans["context_chunks"], "origin": self.context.origin}

    def ask_text(self, question: str) -> str:
        a = self.ask(question)
        used = ", ".join(a["context_chunks"][:12]) + (" ..." if len(a["context_chunks"]) > 12 else "")
        return (f"{a['table']}\n\nSQL that produced it:\n```sql\n{a['sql'].strip()}\n```\n"
                f"Context used: {used or 'none'}" + (f"\nContext source: {a['origin']}" if a["origin"] else "")
                + (f"\nNote: the first SQL failed and was repaired ({a['attempts']} attempts)." if a["attempts"] > 1 else ""))
