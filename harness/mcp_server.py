"""DEMql as an MCP server. Start it through demql_mcp.py at the repo root.

Tools:
  search_context  business definitions, tables, joins and rules relevant to a question
  list_context    titles of everything in the context
  run_sql         one read-only SELECT against the warehouse
  ask             full answer from DEMql's own model (only offered when a model is configured)
  whoami          the Databricks user the queries run as (Databricks backend only)
  reload_context  re-read the context sources

Every call is written to a query log (who, what, SQL, row count, outcome; never the rows or the
sign-in token). See harness/audit.py.

Two ways to run it:

  Local (stdio, the default). The client starts it as a command. One identity for everyone.

  Hosted with sign-in (--transport http --auth databricks-user). Deploy it as a Databricks App.
  Databricks does the OAuth sign-in in front of the server and forwards the signed-in user's
  token with each request. DEMql runs every query with that token, so each person's own
  warehouse and Unity Catalog permissions apply. The token is used for the one request and is
  never stored or logged. A request without it is refused. See docs/oauth.md.

Limit what is offered with --tools, for example --tools search_context,list_context to share
definitions without giving any access to data.

Needs the MCP Python SDK: pip install mcp
"""
from __future__ import annotations

import argparse
import functools
import os
import sys

from .agent import Agent
from .audit import DEFAULT_PATH, AuditLog

try:
    from mcp.server.mcpserver import Context, MCPServer as Server  # mcp 2.x
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    try:
        from mcp.server.fastmcp import Context, FastMCP as Server  # mcp 1.x
        from mcp.server.fastmcp.exceptions import ToolError
    except ImportError:
        Context = Server = None
        ToolError = RuntimeError

ALL_TOOLS = ["search_context", "list_context", "run_sql", "ask", "whoami", "reload_context"]
USER_TOKEN_HEADER = "x-forwarded-access-token"  # set by Databricks Apps when user authorization is on
IDENTITY_HEADERS = ("x-forwarded-email", "x-forwarded-preferred-username", "x-forwarded-user")
LOOPBACK = ("127.0.0.1", "localhost", "::1")

INSTRUCTIONS = (
    "DEMql answers business questions about the connected data warehouse. Before writing any SQL, call "
    "search_context with the user's question and follow the metric definitions, join rules and conventions "
    "it returns exactly; do not invent your own definition of a metric. Then call run_sql with a single "
    "SELECT. Always show the user the SQL you ran and name the definitions you relied on. If the context "
    "does not define what was asked, say so instead of guessing."
)


def _header(ctx, name):
    headers = None
    try:
        headers = getattr(ctx, "headers", None)  # mcp 2.x
        if headers is None:  # mcp 1.x
            headers = getattr(getattr(ctx.request_context, "request", None), "headers", None)
    except Exception:  # noqa: BLE001  no request behind this call (stdio)
        headers = None
    for k, v in (headers or {}).items():
        if k.lower() == name:
            return v
    return None


def build(agent: Agent, tools=None, auth="none"):
    if Server is None:
        sys.exit("The MCP server needs the MCP Python SDK. Install it with: pip install mcp")
    enabled = [t for t in (tools or ALL_TOOLS) if t in ALL_TOOLS]
    if "ask" in enabled and not agent.model_configured():
        enabled.remove("ask")
    if "whoami" in enabled and agent.backend_spec != "databricks":
        enabled.remove("whoami")
    server = Server("demql", instructions=INSTRUCTIONS)

    def caller(ctx):
        """Who is calling, for the query log. Databricks Apps supplies these headers in hosted mode."""
        who = next((v for v in (_header(ctx, h) for h in IDENTITY_HEADERS) if v), None)
        return {"who": who, "request_id": _header(ctx, "x-request-id")}

    def user_token(ctx, tool):
        """The signed-in user's token, or None when sign-in is not in use. Fails closed."""
        if auth != "databricks-user":
            return None
        token = _header(ctx, USER_TOKEN_HEADER)
        if not token:
            agent.audit.record(tool=tool, user=caller(ctx)["who"] or "not signed in", status="rejected",
                               error="no signed-in user was forwarded with the request")
            raise PermissionError(
                "No signed-in user came with this request, so nothing was run. This server only works behind "
                "Databricks Apps with user authorization turned on and the 'sql' scope added.")
        return token

    def search_context(question: str, ctx: Context) -> str:
        """Look up the business context for a question: metric definitions, tables and columns, join rules
        and conventions. Call this before writing SQL."""
        text, ids = agent.search_context(question, **caller(ctx))
        origin = agent.context.origin
        return text + f"\n\n({len(ids)} of {len(agent.context.chunks)} context items" + (f"; source {origin}" if origin else "") + ")"

    def list_context() -> str:
        """List the titles of every metric, table, page and skill in the context."""
        return agent.list_context()

    def run_sql(sql: str, ctx: Context) -> str:
        """Run one read-only SELECT (or WITH ... SELECT) against the warehouse and return the rows as a
        table. Anything that writes or changes data is rejected. Results are capped; aggregate in SQL."""
        return agent.run_sql(sql, user_token(ctx, "run_sql"), **caller(ctx))

    def ask(question: str, ctx: Context) -> str:
        """Have DEMql's own model answer a question end to end. Returns the result table, the SQL that
        produced it and the context it used."""
        return agent.ask_text(question, user_token(ctx, "ask"), **caller(ctx))

    def whoami(ctx: Context) -> str:
        """Show which Databricks user the queries run as."""
        return agent.run_sql("SELECT current_user() AS running_as", user_token(ctx, "whoami"), tool="whoami", **caller(ctx))

    def reload_context() -> str:
        """Re-read the context sources, for example after the context repo has changed."""
        return agent.reload_context()

    def readable(fn):
        """Report failures (a rejected query, a SQL error, a missing sign-in) in words the caller can act on."""
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as e:  # noqa: BLE001
                raise ToolError(f"{type(e).__name__}: {e}") from None
        return wrapper

    for fn in (search_context, list_context, run_sql, ask, whoami, reload_context):
        if fn.__name__ in enabled:
            server.tool()(readable(fn))
    return server, enabled


def main(argv=None):
    ap = argparse.ArgumentParser(description="DEMql MCP server")
    ap.add_argument("--backend", default="sqlite:sample/sample.db", help="databricks | sqlite:<path>")
    ap.add_argument("--context", action="append", metavar="[NAME=]SPEC", help="repeat to combine sources")
    ap.add_argument("--context-budget", type=int, default=40000)
    ap.add_argument("--max-rows", type=int, default=50, help="most rows returned by run_sql and ask")
    ap.add_argument("--tools", help="comma list to offer; default all: " + ",".join(ALL_TOOLS))
    ap.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    ap.add_argument("--auth", choices=["none", "databricks-user"], default="none",
                    help="databricks-user: run each query as the user Databricks Apps signed in")
    ap.add_argument("--host", help="http only; default 0.0.0.0 with sign-in, 127.0.0.1 without")
    ap.add_argument("--port", type=int, default=int(os.environ.get("DATABRICKS_APP_PORT", "8000")))
    ap.add_argument("--path", default="/mcp")
    ap.add_argument("--audit-log", help=f"query log: a file path, 'stderr' or 'off'. Default: {DEFAULT_PATH} locally, "
                                        "stderr (the app's logs) when hosted")
    ap.add_argument("--audit-detail", choices=["full", "minimal"], default="full",
                    help="minimal stores a fingerprint of each SQL statement and question instead of its text")
    a = ap.parse_args(argv)

    if a.auth == "databricks-user" and a.transport != "http":
        ap.error("--auth databricks-user needs --transport http")
    host = a.host or ("0.0.0.0" if a.auth == "databricks-user" else "127.0.0.1")
    if a.transport == "http" and a.auth == "none" and host not in LOOPBACK:
        ap.error("refusing to serve data on the network with no sign-in. Use --auth databricks-user, "
                 "or keep --host 127.0.0.1 for local testing.")

    audit = AuditLog(a.audit_log or ("stderr" if a.transport == "http" else DEFAULT_PATH), a.audit_detail)
    agent = Agent(a.backend, a.context, a.context_budget, a.max_rows, audit)
    server, enabled = build(agent, a.tools.split(",") if a.tools else None, a.auth)
    where = "stdio" if a.transport == "stdio" else f"http://{host}:{a.port}{a.path}"
    print(f"DEMql MCP server ready on {where}. Sign-in: {a.auth}. Query log: {audit.sink}. Tools: {', '.join(enabled)}", file=sys.stderr)
    if a.transport == "stdio":
        server.run()
        return
    try:  # mcp 2.x takes the web settings here
        server.run("streamable-http", host=host, port=a.port, streamable_http_path=a.path, stateless_http=True)
    except TypeError:  # mcp 1.x keeps them on the server's settings
        for key, value in (("host", host), ("port", a.port), ("streamable_http_path", a.path), ("stateless_http", True)):
            setattr(server.settings, key, value)
        server.run("streamable-http")


if __name__ == "__main__":
    main()
