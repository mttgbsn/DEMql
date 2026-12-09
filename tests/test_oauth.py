"""Sign-in paths: per-user queries on the hosted server, and command-line model providers."""
import asyncio
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.agent import Agent  # noqa: E402
from harness import systems  # noqa: E402

try:
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    HAVE_HTTP_CLIENT = True
except ImportError:
    HAVE_HTTP_CLIENT = False


def text_of(result):
    return "\n".join(c.text for c in result.content if getattr(c, "text", None))


def failed(result):
    return getattr(result, "is_error", getattr(result, "isError", False))


class PerUserBackendTests(unittest.TestCase):
    def test_user_token_gets_its_own_connection_and_it_is_closed(self):
        calls = []

        class Fake:
            dialect = "sqlite"

            def __init__(self, token):
                self.token, self.closed = token, False

            def run(self, sql):
                return ["who"], [(self.token,)]

            def close(self):
                self.closed = True

        def make(spec, access_token=None):
            calls.append(Fake(access_token))
            return calls[-1]

        agent = Agent("databricks", ["ontology/claims"])
        agent._make = make
        self.assertIn("alice-token", agent.run_sql("SELECT 1", "alice-token"))
        self.assertIn("bob-token", agent.run_sql("SELECT 1", "bob-token"))
        self.assertEqual([c.token for c in calls], ["alice-token", "bob-token"])  # never shared between users
        self.assertTrue(all(c.closed for c in calls))
        self.assertIsNone(agent._backend)  # the shared connection was never opened


@unittest.skipUnless(HAVE_HTTP_CLIENT, "MCP SDK 2.x client not installed")
class HostedServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db = str(Path(cls.tmp.name) / "s.db")
        subprocess.run([sys.executable, str(ROOT / "sample" / "make_sample_db.py"), db], check=True, capture_output=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        env = dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "demql_mcp.py"), "--transport", "http", "--auth", "databricks-user",
             "--host", "127.0.0.1", "--port", str(cls.port), "--backend", f"sqlite:{db}"],
            stderr=subprocess.DEVNULL, env=env)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)
        cls.tmp.cleanup()

    def call(self, headers, tool, args):
        async def go():
            async with create_mcp_http_client(headers=headers) as http:
                async with streamable_http_client(f"http://127.0.0.1:{self.port}/mcp", http_client=http) as (r, w):
                    async with ClientSession(r, w) as s:
                        await s.initialize()
                        return await s.call_tool(tool, args)
        return asyncio.run(asyncio.wait_for(go(), 30))

    def test_signed_in_request_runs(self):
        res = self.call({"x-forwarded-access-token": "user-token"}, "run_sql", {"sql": "SELECT COUNT(*) AS n FROM dim_member"})
        self.assertFalse(failed(res))
        self.assertIn("120", text_of(res))

    def test_request_without_sign_in_is_refused(self):
        res = self.call({}, "run_sql", {"sql": "SELECT COUNT(*) AS n FROM dim_member"})
        self.assertTrue(failed(res))
        self.assertIn("No signed-in user", text_of(res))
        self.assertNotIn("120", text_of(res))

    def test_context_needs_no_data_access(self):
        res = self.call({}, "search_context", {"question": "PMPM by client"})
        self.assertFalse(failed(res))


class ServerSafetyTests(unittest.TestCase):
    def run_server(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "demql_mcp.py"), *args], capture_output=True, text=True, timeout=30)

    def test_open_network_server_is_refused(self):
        out = self.run_server("--transport", "http", "--host", "0.0.0.0")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no sign-in", out.stderr)

    def test_sign_in_needs_http(self):
        self.assertNotEqual(self.run_server("--auth", "databricks-user").returncode, 0)


@unittest.skipIf(os.name == "nt", "stub executables here are POSIX scripts")
class CommandLineModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.seen = d / "seen.txt"
        claude = d / "claude"
        claude.write_text(f"#!{sys.executable}\nimport sys, json\nopen({str(self.seen)!r}, 'w').write(' '.join(sys.argv[1:]) + '\\n---\\n' + sys.stdin.read())\n"
                          "print(json.dumps({'result': '```sql\\nSELECT 1 AS x\\n```', 'is_error': False, 'usage': {'input_tokens': 40, 'output_tokens': 2}}))\n")
        codex = d / "codex"
        codex.write_text(f"#!{sys.executable}\nimport sys\nopen({str(self.seen)!r}, 'w').write(' '.join(sys.argv[1:]) + '\\n---\\n' + sys.stdin.read())\n"
                         "open(sys.argv[sys.argv.index('-o') + 1], 'w').write('```sql\\nSELECT 2 AS x\\n```')\n")
        for f in (claude, codex):
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.old = dict(os.environ)
        os.environ.update(CLAUDE_BIN=str(claude), CODEX_BIN=str(codex))
        for v in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
            os.environ.pop(v, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        self.tmp.cleanup()

    MSGS = [{"role": "system", "content": "RULES about PMPM"}, {"role": "user", "content": "What is PMPM?"}]

    def test_claude_code_provider(self):
        os.environ["LLM_PROVIDER"] = "claude-code"
        self.assertTrue(systems.provider_ready()[0])
        text, tokens = systems.make_chat()(self.MSGS)
        self.assertIn("SELECT 1", text)
        self.assertEqual(tokens, 42)
        args, _, stdin = self.seen.read_text().partition("\n---\n")
        self.assertIn("-p --output-format json --tools", args)
        self.assertNotIn("RULES about PMPM", args)  # the context travels on standard input, not the command line
        self.assertIn("RULES about PMPM", stdin)
        self.assertIn("What is PMPM?", stdin)

    def test_codex_provider_and_repair_transcript(self):
        os.environ.update(LLM_PROVIDER="codex", LLM_MODEL="some-model")
        msgs = self.MSGS + [{"role": "assistant", "content": "SELECT bad"}, {"role": "user", "content": "That query failed"}]
        text, _ = systems.make_chat()(msgs)
        self.assertIn("SELECT 2", text)
        args, _, stdin = self.seen.read_text().partition("\n---\n")
        self.assertIn("exec --skip-git-repo-check --ephemeral --sandbox read-only", args)
        self.assertIn("-m some-model", args)
        self.assertTrue(args.endswith(" -"))
        self.assertIn("You: SELECT bad", stdin)
        self.assertIn("Reply to the last user message.", stdin)

    def test_missing_tool_and_unknown_provider_are_reported(self):
        os.environ.update(LLM_PROVIDER="codex", CODEX_BIN="/no/such/codex")
        self.assertFalse(systems.provider_ready()[0])
        os.environ["LLM_PROVIDER"] = "mystery"
        ready, why = systems.provider_ready()
        self.assertFalse(ready)
        self.assertIn("unknown LLM_PROVIDER", why)


if __name__ == "__main__":
    unittest.main()
