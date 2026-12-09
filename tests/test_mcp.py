"""Drives the MCP server as a real subprocess through the MCP SDK's own client."""
import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

from harness.agent import Agent, format_table  # noqa: E402


def text_of(result):
    return "\n".join(c.text for c in result.content if getattr(c, "text", None))


@unittest.skipUnless(HAVE_MCP, "MCP SDK not installed")
class McpServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = str(Path(cls.tmp.name) / "s.db")
        subprocess.run([sys.executable, str(ROOT / "sample" / "make_sample_db.py"), cls.db], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def session(self, extra, body):
        async def go():
            params = StdioServerParameters(command=sys.executable, args=[
                str(ROOT / "demql_mcp.py"), "--backend", f"sqlite:{self.db}", *extra])
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    return await body(s)
        return asyncio.run(asyncio.wait_for(go(), 60))

    def test_tools_context_and_sql(self):
        async def body(s):
            tools = sorted(t.name for t in (await s.list_tools()).tools)
            ctx = await s.call_tool("search_context", {"question": "What is PMPM by client?"})
            titles = await s.call_tool("list_context", {})
            ok = await s.call_tool("run_sql", {"sql": "SELECT client_name, COUNT(*) AS n FROM dim_member GROUP BY 1 ORDER BY 1"})
            bad = await s.call_tool("run_sql", {"sql": "DELETE FROM dim_member"})
            still = await s.call_tool("run_sql", {"sql": "SELECT COUNT(*) AS n FROM dim_member"})
            return tools, ctx, titles, ok, bad, still

        tools, ctx, titles, ok, bad, still = self.session(
            ["--context", "skills=examples/context_skills", "--context", "yaml=ontology/claims"], body)
        self.assertEqual(tools, ["list_context", "reload_context", "run_sql", "search_context"])  # no model set, so no ask
        self.assertIn("Aggregate cost", text_of(ctx))
        self.assertIn("[skills] Skill: claims-cost-analysis", text_of(titles))
        self.assertIn("[yaml] Metric pmpm", text_of(titles))
        self.assertIn("| Acme Manufacturing | 30 |", text_of(ok))
        self.assertTrue(getattr(bad, "is_error", getattr(bad, "isError", False)))  # name differs by SDK version
        self.assertIn("only SELECT", text_of(bad))  # the reason reaches the caller
        self.assertIn("120", text_of(still))  # nothing was deleted

    def test_tools_can_be_limited_to_context_only(self):
        async def body(s):
            return sorted(t.name for t in (await s.list_tools()).tools)

        self.assertEqual(self.session(["--tools", "search_context,list_context"], body), ["list_context", "search_context"])


class AgentTests(unittest.TestCase):
    def test_table_formatting_and_row_cap(self):
        out = format_table(["a", "b"], [(i, 1.5) for i in range(60)], limit=5)
        self.assertIn("| 0 | 1.5 |", out)
        self.assertIn("first 5 of 60", out)
        self.assertIn("(no rows)", format_table(["a"], []))

    def test_bad_context_is_reported_on_use(self):
        with self.assertRaises(ValueError):
            Agent("sqlite:nope.db", ["no/such/folder"]).list_context()


if __name__ == "__main__":
    unittest.main()
