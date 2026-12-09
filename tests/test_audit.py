"""Query log: what is recorded, what is not, and that results are withheld when logging fails."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.agent import Agent  # noqa: E402
from harness.audit import AuditLog, read  # noqa: E402
from harness.backends import UnsafeSQL  # noqa: E402

try:
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    HAVE_HTTP_CLIENT = True
except ImportError:
    HAVE_HTTP_CLIENT = False


class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = str(Path(cls.tmp.name) / "s.db")
        subprocess.run([sys.executable, str(ROOT / "sample" / "make_sample_db.py"), cls.db], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def agent(self, name, **kw):
        log = Path(self.tmp.name) / name
        a = Agent(f"sqlite:{self.db}", [str(ROOT / "ontology" / "claims")], audit=AuditLog(str(log), **kw))
        return a, log

    def test_ok_rejected_and_error_are_recorded(self):
        a, log = self.agent("a.jsonl")
        a.run_sql("SELECT client_name, state FROM dim_member", who="alice@example.com", request_id="r1")
        with self.assertRaises(UnsafeSQL):
            a.run_sql("DELETE FROM dim_member", who="bob@example.com")
        with self.assertRaises(Exception):
            a.run_sql("SELECT nope FROM nowhere")
        a.search_context("PMPM by client", who="alice@example.com")
        a._backend.conn.close()
        recs = read(log)
        self.assertEqual([r["status"] for r in recs], ["ok", "rejected", "error", "ok"])
        ok = recs[0]
        self.assertEqual((ok["user"], ok["tool"], ok["row_count"], ok["rows_returned"], ok["request_id"]),
                         ("alice@example.com", "run_sql", 120, 50, "r1"))
        self.assertEqual(ok["columns"], ["client_name", "state"])
        self.assertIn("DELETE", recs[1]["sql"])
        self.assertIn("UnsafeSQL", recs[1]["error"])
        self.assertEqual(recs[2]["user"], a.default_user)  # local calls fall back to the computer account
        self.assertEqual(recs[3]["tool"], "search_context")
        self.assertTrue(recs[3]["context_chunks"])

    def test_rows_and_values_are_never_written(self):
        a, log = self.agent("b.jsonl")
        out = a.run_sql("SELECT client_name FROM dim_member LIMIT 3")
        a._backend.conn.close()
        self.assertIn("Acme Manufacturing", out)
        self.assertNotIn("Acme Manufacturing", log.read_text())

    def test_minimal_detail_stores_fingerprints_not_text(self):
        a, log = self.agent("c.jsonl", detail="minimal")
        a.run_sql("SELECT COUNT(*) FROM dim_member WHERE member_id = 'M0007'")
        a._backend.conn.close()
        rec = read(log)[0]
        self.assertNotIn("sql", rec)
        self.assertNotIn("M0007", log.read_text())
        self.assertEqual(len(rec["sql_sha256"]), 16)

    def test_result_is_withheld_when_the_log_cannot_be_written(self):
        a, log = self.agent("d.jsonl")
        a.audit.sink = str(Path(self.tmp.name) / "missing-folder" / "x.jsonl")
        with self.assertRaises(OSError):
            a.run_sql("SELECT COUNT(*) FROM dim_member")
        a._backend.conn.close()

    def test_off_writes_nothing_and_viewer_runs(self):
        a = Agent(f"sqlite:{self.db}", [str(ROOT / "ontology" / "claims")])
        a.run_sql("SELECT 1")
        a._backend.conn.close()
        self.assertFalse(a.audit.enabled)
        b, log = self.agent("e.jsonl")
        b.run_sql("SELECT 1", who="alice@example.com")
        b._backend.conn.close()
        out = subprocess.run([sys.executable, "-m", "harness.audit", str(log), "--user", "alice@example.com"],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertIn("1 calls", out.stdout)
        self.assertIn("alice@example.com", out.stdout)


@unittest.skipUnless(HAVE_HTTP_CLIENT, "MCP SDK 2.x client not installed")
class HostedAuditTests(unittest.TestCase):
    def test_hosted_log_names_the_user_and_never_the_token(self):
        with tempfile.TemporaryDirectory() as d:
            db, log = str(Path(d) / "s.db"), Path(d) / "audit.jsonl"
            subprocess.run([sys.executable, str(ROOT / "sample" / "make_sample_db.py"), db], check=True, capture_output=True)
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            env = dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
            os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "demql_mcp.py"), "--transport", "http", "--auth", "databricks-user", "--host",
                 "127.0.0.1", "--port", str(port), "--backend", f"sqlite:{db}", "--audit-log", str(log)],
                stderr=subprocess.DEVNULL, env=env)
            try:
                for _ in range(100):
                    try:
                        socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                        break
                    except OSError:
                        time.sleep(0.1)

                async def call(headers):
                    async with create_mcp_http_client(headers=headers) as http:
                        async with streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as (r, w):
                            async with ClientSession(r, w) as s:
                                await s.initialize()
                                return await s.call_tool("run_sql", {"sql": "SELECT COUNT(*) AS n FROM dim_member"})

                asyncio.run(asyncio.wait_for(call({"x-forwarded-access-token": "SECRET-TOKEN-123",
                                                   "x-forwarded-email": "alice@example.com", "x-request-id": "req-9"}), 30))
                asyncio.run(asyncio.wait_for(call({}), 30))
            finally:
                proc.terminate()
                proc.wait(10)
            raw = log.read_text()
            recs = [json.loads(line) for line in raw.splitlines()]
            self.assertNotIn("SECRET-TOKEN-123", raw)
            self.assertEqual((recs[0]["user"], recs[0]["status"], recs[0]["request_id"], recs[0]["row_count"]),
                             ("alice@example.com", "ok", "req-9", 1))
            self.assertEqual((recs[1]["user"], recs[1]["status"]), ("not signed in", "rejected"))


if __name__ == "__main__":
    unittest.main()
