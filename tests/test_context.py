"""Context sources, plus an end-to-end run of the model path against a local stand-in server."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.backends import SqliteBackend  # noqa: E402
from harness.compare import compare  # noqa: E402
from harness.context import Context, checkout, load, parse_repo, parse_spec  # noqa: E402
from harness.questions import load as load_questions  # noqa: E402
from harness.systems import make_system  # noqa: E402


class SourceTests(unittest.TestCase):
    def test_yaml_format(self):
        ctx = load(str(ROOT / "ontology" / "claims"))
        self.assertEqual(ctx.validate(), [])
        self.assertIn("fact_claim.member_id = dim_member.member_id", ctx.full())  # the `on:` key survives YAML
        self.assertIn("TABLE fact_claim", ctx.schema_only())

    def test_mixed_folder(self):
        ctx = load(str(ROOT / "examples" / "context_mixed"))
        self.assertEqual(ctx.validate(), [])
        kinds = {c.kind for c in ctx.chunks}
        self.assertTrue({"metric", "entity", "data"} <= kinds)
        self.assertTrue(any(c.always for c in ctx.chunks))
        self.assertIn("TABLE dim_provider", ctx.schema_only())  # from the CSV data dictionary

    def test_skill_folders(self):
        ctx = load(str(ROOT / "examples" / "context_skills"))
        self.assertEqual(ctx.validate(), [])
        titles = [c.title for c in ctx.chunks]
        self.assertIn("Skill: claims-cost-analysis", titles)
        self.assertIn("Skill: claims-cost-analysis > tables", titles)  # reference file tied to its skill
        skill = next(c for c in ctx.chunks if c.title == "Skill: utilization-analysis")
        self.assertTrue(skill.text.startswith("Summary: Use for questions about visit counts"))

    def test_packaged_skill_archive(self):
        with tempfile.TemporaryDirectory() as d:
            arc = Path(d) / "claims.skill"
            src = ROOT / "examples" / "context_skills" / "claims-cost-analysis"
            with zipfile.ZipFile(arc, "w") as z:
                for f in src.rglob("*"):
                    if f.is_file():
                        z.write(f, f.relative_to(src.parent).as_posix())
            ctx = load(str(arc))
            self.assertEqual(ctx.validate(), [])
            self.assertEqual(len(ctx.chunks), 2)
            self.assertTrue(all(c.kind == "skill" for c in ctx.chunks))

    def test_single_markdown_file_without_front_matter(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "notes.md"
            f.write_text("# Notes\nPaid cost excludes reversed claims.\n")
            ctx = load(str(f))
            self.assertEqual([c.title for c in ctx.chunks], ["notes"])

    def test_long_markdown_splits_at_headings(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "big.md").write_text("# One\n" + "alpha " * 600 + "\n## Two\n" + "beta " * 600)
            ctx = load(d)
            self.assertEqual(len(ctx.chunks), 2)
            self.assertTrue(ctx.chunks[1].title.endswith("> Two"))

    def test_custom_python_loader_and_names(self):
        ctx = load("py:examples.custom_loader:load", "hub")
        self.assertEqual((ctx.name, len(ctx.chunks)), ("hub", 2))
        self.assertEqual(parse_spec("hub=py:a.b:c"), ("hub", "py:a.b:c"))
        self.assertEqual(parse_spec(r"C:\ctx\folder"), ("ontology", r"C:\ctx\folder"))

    def test_missing_path_is_an_error(self):
        self.assertTrue(load("no/such/folder").validate())


class RepoTests(unittest.TestCase):
    def test_parse_forms(self):
        self.assertEqual(parse_repo("github:acme/hub"),
                         {"host": "github.com", "owner": "acme", "repo": "hub", "ref": None, "sub": ""})
        self.assertEqual(parse_repo("github:acme/hub/docs/metrics@v2")["sub"], "docs/metrics")
        self.assertEqual(parse_repo("github:acme/hub/docs/metrics@v2")["ref"], "v2")
        r = parse_repo("https://github.acme.com/org/hub.git/tree/main/skills")
        self.assertEqual((r["host"], r["repo"], r["ref"], r["sub"]), ("github.acme.com", "hub", "main", "skills"))

    def test_parse_rejects_bad_addresses(self):
        for bad in ("github:justone", "github:acme/hub/../../etc", "github:-x/hub", "github:acme/hub@--upload-pack=x",
                    "http://github.com/acme/hub", "github:acme/hub/-rf"):
            with self.assertRaises(ValueError):
                parse_repo(bad)
        self.assertTrue(load("github:justone").validate())

    def test_checkout_fetches_refreshes_and_falls_back_to_cache(self):
        def git(*a, cwd):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)

        with tempfile.TemporaryDirectory() as d:
            src, dest = Path(d) / "src", Path(d) / "cache"
            (src / "skills" / "demo").mkdir(parents=True)
            (src / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo\ndescription: Use for demos.\n---\nFirst.\n")
            git("init", "-q", "-b", "main", cwd=src)
            git("add", "-A", cwd=src)
            git("commit", "-q", "-m", "one", cwd=src)
            sha1, warn = checkout(str(src), None, dest)
            self.assertTrue(sha1 and warn is None)
            ctx = load(str(dest / "skills"))
            self.assertEqual([c.title for c in ctx.chunks], ["Skill: demo"])  # .git is never read as content
            (src / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo\n---\nSecond.\n")
            git("commit", "-q", "-am", "two", cwd=src)
            sha2, _ = checkout(str(src), "main", dest)
            self.assertNotEqual(sha1, sha2)
            self.assertIn("Second.", load(str(dest / "skills")).full())
            sha3, warn = checkout(str(src), "no-such-branch", dest)
            self.assertEqual(sha3, sha2)
            self.assertTrue(warn)


class SelectionTests(unittest.TestCase):
    def test_everything_sent_when_it_fits(self):
        ctx = load(str(ROOT / "examples" / "context_skills"))
        _, ids = ctx.select("anything", 100000)
        self.assertEqual(len(ids), len(ctx.chunks))

    def test_relevant_chunk_chosen_when_over_budget(self):
        ctx = load(str(ROOT / "examples" / "context_skills"))
        _, ids = ctx.select("ER visit rate per 1,000 members by state", 700)
        self.assertEqual(ids, ["utilization-analysis/SKILL.md"])

    def test_always_chunks_come_first(self):
        ctx = load(str(ROOT / "examples" / "context_mixed"))
        text, ids = ctx.select("What is PMPM by client?", 1500)
        self.assertIn("conventions.md", ids)
        self.assertIn("metrics/pmpm.md", ids)
        self.assertLessEqual(len(text), 1500 + 200)


class _FakeModel(BaseHTTPRequestHandler):
    """Stands in for an OpenAI-compatible endpoint: answers each question with its gold SQL."""
    gold, seen, fail_first = {}, [], set()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        msgs = body["messages"]
        question = msgs[1]["content"]
        type(self).seen.append(msgs[0]["content"])
        sql = self.gold[question]
        if question in self.fail_first and len(msgs) == 2:
            sql = "SELECT nope FROM nowhere"
        out = json.dumps({"choices": [{"message": {"content": f"```sql\n{sql}\n```"}}],
                          "usage": {"total_tokens": 100}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


class ModelPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db = str(Path(cls.tmp.name) / "s.db")
        subprocess.run([sys.executable, str(ROOT / "sample" / "make_sample_db.py"), db], check=True, capture_output=True)
        cls.backend = SqliteBackend(db)
        cls.questions = load_questions(ROOT / "evals" / "questions.yaml")
        _FakeModel.gold = {q["question"]: q["gold_sql"] for q in cls.questions}
        cls.server = HTTPServer(("127.0.0.1", 0), _FakeModel)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        os.environ.update(LLM_BASE_URL=f"http://127.0.0.1:{cls.server.server_port}/v1", LLM_API_KEY="x",
                          LLM_MODEL="fake", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.backend.conn.close()
        cls.tmp.cleanup()

    def test_each_context_kind_runs_end_to_end(self):
        contexts = {"yaml": load(str(ROOT / "ontology" / "claims"), "yaml"),
                    "skills": load(str(ROOT / "examples" / "context_skills"), "skills")}
        q = self.questions[2]  # PMPM by client
        _, gold_rows = self.backend.run(q["gold_sql"])
        for name, marker in (("yaml", "fact_member_month"), ("skills", "Skill: claims-cost-analysis")):
            _FakeModel.seen.clear()
            ans = make_system(name, contexts, None, 40000).answer(q, self.backend)
            _, rows = self.backend.run(ans["sql"])
            self.assertTrue(compare(gold_rows, rows)[0])
            self.assertIn(marker, _FakeModel.seen[0])  # the context reached the model
            self.assertTrue(ans["context_chunks"])

    def test_bare_uses_schema_and_repair_loop_retries(self):
        q = self.questions[0]
        _FakeModel.fail_first = {q["question"]}
        _FakeModel.seen.clear()
        ans = make_system("bare", {}, self.backend.schema_text(), 40000).answer(q, self.backend)
        _FakeModel.fail_first = set()
        self.assertEqual(ans["attempts"], 2)
        self.assertIn("TABLE fact_claim", _FakeModel.seen[0])
        self.assertEqual(ans["context_chunks"], [])

    def test_unknown_system_name_is_rejected(self):
        with self.assertRaises(SystemExit):
            make_system("nope", {"yaml": Context("yaml", [])})


if __name__ == "__main__":
    unittest.main()
