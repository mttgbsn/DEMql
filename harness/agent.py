"""The agent outside the eval: look up context, run read-only SQL, answer a question.

Used by the command line (python -m harness.ask) and by the MCP server (demql_mcp.py).
The warehouse connection and the context are opened on first use, so start-up is instant
and a bad connection shows up as a clear error on the call that needed it.
"""
from __future__ import annotations

import threading
import time

from .audit import AuditLog, os_user
from .backends import MAX_ROWS, UnsafeSQL, make_backend
from .context import Context, load as load_context, parse_spec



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
    def __init__(self, backend_spec: str, context_specs=None, budget=40000, max_rows=50, audit=None):
        self.backend_spec, self.budget, self.max_rows = backend_spec, budget, max_rows
        self.audit = audit or AuditLog("off")  # callers that serve people pass a real log
        self.default_user = os_user()
        self.context_specs = list(context_specs or ["ontology/claims"])
        self._backend = self._context = None
        self._make = make_backend  # replaceable in tests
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

    def _audited(self, tool, who, fields, fn):
        """Run fn() -> (result, extra log fields) and write one log record for the call.
        If the record cannot be written, the error is raised and the result is withheld."""
        t0, extra, exc, result = time.time(), {}, None, None
        try:
            result, extra = fn()
        except Exception as e:  # noqa: BLE001
            exc = e
        status = "ok" if exc is None else "rejected" if isinstance(exc, (UnsafeSQL, PermissionError)) else "error"
        self.audit.record(tool=tool, user=who or self.default_user, status=status, **fields, **extra,
                          error=f"{type(exc).__name__}: {exc}"[:500] if exc else None,
                          context_origin=self._context.origin if self._context else None,
                          duration_ms=int((time.time() - t0) * 1000))
        if exc is not None:
            raise exc
        return result

    def _rows_info(self, cols, rows):
        return {"row_count": min(len(rows), MAX_ROWS), "truncated": len(rows) > MAX_ROWS or None,
                "rows_returned": min(len(rows), self.max_rows), "columns": list(cols)}

    def search_context(self, question: str, budget=None, who=None, request_id=None):
        """Return (text, ids of the chunks used)."""
        def go():
            text, ids = self.context.select(question, budget or self.budget)
            return (text, ids), {"context_chunks": ids, "context_chars": len(text)}
        return self._audited("search_context", who, {"question": question, "request_id": request_id}, go)

    def _with_backend(self, user_token, fn):
        """Run fn(backend). With a user token: a fresh connection as that user, closed straight after.
        The token is used for this one call and never kept."""
        if not user_token:
            return fn(self.backend)
        backend = self._make(self.backend_spec, access_token=user_token)
        try:
            return fn(backend)
        finally:
            if hasattr(backend, "close"):
                backend.close()

    def run_sql(self, sql: str, user_token=None, who=None, request_id=None, tool="run_sql") -> str:
        def go():
            # the backend rejects anything that is not a single SELECT
            cols, rows = self._with_backend(user_token, lambda b: b.run(sql))
            return format_table(cols, rows, self.max_rows), self._rows_info(cols, rows)
        return self._audited(tool, who, {"sql": sql, "request_id": request_id}, go)

    @staticmethod
    def model_configured() -> bool:
        from .systems import provider_ready

        return provider_ready()[0]

    def ask(self, question: str, user_token=None, who=None, request_id=None) -> dict:
        from .systems import LLMSystem, provider_name, provider_ready

        partial = {}

        def go():
            ready, missing = provider_ready()
            if not ready:
                raise ValueError(f"No model configured: {missing}.")

            def run(backend):
                ans = LLMSystem("ask", lambda q: self.context.select(q, self.budget)).answer({"question": question}, backend)
                partial.update(sql=ans["sql"], attempts=ans["attempts"], context_chunks=ans["context_chunks"])
                return ans, backend.run(ans["sql"])

            ans, (cols, rows) = self._with_backend(user_token, run)
            out = {"question": question, "sql": ans["sql"], "columns": cols, "rows": rows,
                   "table": format_table(cols, rows, self.max_rows), "attempts": ans["attempts"],
                   "context_chunks": ans["context_chunks"], "origin": self.context.origin}
            return out, {**partial, **self._rows_info(cols, rows), "model": provider_name()}

        return self._audited("ask", who, {"question": question, "request_id": request_id}, go)

    def ask_text(self, question: str, user_token=None, who=None, request_id=None) -> str:
        a = self.ask(question, user_token, who, request_id)
        used = ", ".join(a["context_chunks"][:12]) + (" ..." if len(a["context_chunks"]) > 12 else "")
        return (f"{a['table']}\n\nSQL that produced it:\n```sql\n{a['sql'].strip()}\n```\n"
                f"Context used: {used or 'none'}" + (f"\nContext source: {a['origin']}" if a["origin"] else "")
                + (f"\nNote: the first SQL failed and was repaired ({a['attempts']} attempts)." if a["attempts"] > 1 else ""))
