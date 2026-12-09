"""DEMql as an MCP server (stdio). Start it through demql_mcp.py at the repo root.

Tools:
  search_context  business definitions, tables, joins and rules relevant to a question
  list_context    titles of everything in the context
  run_sql         one read-only SELECT against the warehouse
  ask             full answer from DEMql's own model (only offered when LLM_* variables are set)
  reload_context  re-read the context sources

The calling assistant can answer questions with search_context + run_sql alone, so a separate
model is optional. Limit what is offered with --tools, for example --tools search_context,list_context
to share definitions without giving any access to data.

Needs the MCP Python SDK: pip install mcp
"""
from __future__ import annotations

import argparse
import sys

from .agent import Agent

ALL_TOOLS = ["search_context", "list_context", "run_sql", "ask", "reload_context"]

INSTRUCTIONS = (
    "DEMql answers business questions about the connected data warehouse. Before writing any SQL, call "
    "search_context with the user's question and follow the metric definitions, join rules and conventions "
    "it returns exactly; do not invent your own definition of a metric. Then call run_sql with a single "
    "SELECT. Always show the user the SQL you ran and name the definitions you relied on. If the context "
    "does not define what was asked, say so instead of guessing."
)


def build(agent: Agent, tools=None):
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp 2.x
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x
        except ImportError:
            sys.exit("The MCP server needs the MCP Python SDK. Install it with: pip install mcp")

    enabled = [t for t in (tools or ALL_TOOLS) if t in ALL_TOOLS]
    if "ask" in enabled and not agent.model_configured():
        enabled.remove("ask")
    server = Server("demql", instructions=INSTRUCTIONS)

    def search_context(question: str) -> str:
        """Look up the business context for a question: metric definitions, tables and columns, join rules
        and conventions. Call this before writing SQL."""
        text, ids = agent.search_context(question)
        origin = agent.context.origin
        return text + f"\n\n({len(ids)} of {len(agent.context.chunks)} context items" + (f"; source {origin}" if origin else "") + ")"

    def list_context() -> str:
        """List the titles of every metric, table, page and skill in the context."""
        return agent.list_context()

    def run_sql(sql: str) -> str:
        """Run one read-only SELECT (or WITH ... SELECT) against the warehouse and return the rows as a
        table. Anything that writes or changes data is rejected. Results are capped; aggregate in SQL."""
        return agent.run_sql(sql)

    def ask(question: str) -> str:
        """Have DEMql's own model answer a question end to end. Returns the result table, the SQL that
        produced it and the context it used."""
        return agent.ask_text(question)

    def reload_context() -> str:
        """Re-read the context sources, for example after the context repo has changed."""
        return agent.reload_context()

    for fn in (search_context, list_context, run_sql, ask, reload_context):
        if fn.__name__ in enabled:
            server.tool()(fn)
    return server, enabled


def main(argv=None):
    ap = argparse.ArgumentParser(description="DEMql MCP server (stdio)")
    ap.add_argument("--backend", default="sqlite:sample/sample.db", help="databricks | sqlite:<path>")
    ap.add_argument("--context", action="append", metavar="[NAME=]SPEC", help="repeat to combine sources")
    ap.add_argument("--context-budget", type=int, default=40000)
    ap.add_argument("--max-rows", type=int, default=50, help="most rows returned by run_sql and ask")
    ap.add_argument("--tools", help="comma list to offer; default all: " + ",".join(ALL_TOOLS))
    a = ap.parse_args(argv)
    agent = Agent(a.backend, a.context, a.context_budget, a.max_rows)
    server, enabled = build(agent, a.tools.split(",") if a.tools else None)
    print(f"DEMql MCP server ready. Tools: {', '.join(enabled)}", file=sys.stderr)  # stdout is the protocol channel
    server.run()


if __name__ == "__main__":
    main()
