"""Offline unit tests: python -m unittest discover -s tests -v"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.backends import UnsafeSQL, guard  # noqa: E402
from harness.compare import compare  # noqa: E402
from harness.ontology import Ontology  # noqa: E402
from harness.questions import load, validate  # noqa: E402
from harness.report import render_html  # noqa: E402


class CompareTests(unittest.TestCase):
    def test_exact_match(self):
        self.assertTrue(compare([("a", 1.0)], [("a", 1.0)])[0])

    def test_tolerance_and_types(self):
        self.assertTrue(compare([(100.0,)], [(100.004,)])[0])
        self.assertTrue(compare([(3,)], [(3.0,)])[0])
        self.assertFalse(compare([(100.0,)], [(101.0,)])[0])

    def test_extra_and_reordered_columns_are_ignored(self):
        self.assertTrue(compare([("a", 1.0), ("b", 2.0)], [(2.0, "x", "b"), (1.0, "x", "a")])[0])

    def test_row_order_only_matters_when_ordered(self):
        gold, cand = [("a", 2.0), ("b", 1.0)], [("b", 1.0), ("a", 2.0)]
        self.assertTrue(compare(gold, cand)[0])
        self.assertFalse(compare(gold, cand, ordered=True)[0])

    def test_wrong_pairing_fails(self):
        self.assertFalse(compare([("a", 1.0), ("b", 2.0)], [("a", 2.0), ("b", 1.0)])[0])

    def test_row_count_and_missing_column(self):
        self.assertFalse(compare([(1.0,), (2.0,)], [(1.0,)])[0])
        self.assertFalse(compare([("a", 1.0)], [("a",)])[0])

    def test_nulls(self):
        self.assertTrue(compare([("a", None)], [("a", None)])[0])
        self.assertFalse(compare([("a", None)], [("a", 0.0)])[0])


class GuardTests(unittest.TestCase):
    def test_select_and_with_allowed(self):
        guard("SELECT 1;")
        guard("  with a as (select 1) select * from a")

    def test_writes_and_multiple_statements_blocked(self):
        for sql in ("DROP TABLE x", "DELETE FROM x", "select 1; delete from x", "UPDATE x SET a = 1",
                    "WITH a AS (SELECT 1) DELETE FROM x", "WITH a AS (SELECT 1) INSERT INTO x SELECT * FROM a",
                    "SELECT 1 /* x */; DROP TABLE x", "select * from x -- ok\n; drop table x"):
            with self.assertRaises(UnsafeSQL):
                guard(sql)

    def test_keywords_inside_text_and_names_are_fine(self):
        guard("SELECT 'please delete; drop this' AS note, last_update, created_at FROM x")
        guard('SELECT "update" FROM x WHERE note = \'a;b\' -- trailing comment')


class RepoFileTests(unittest.TestCase):
    def test_example_ontology_is_valid(self):
        self.assertEqual(Ontology(ROOT / "ontology" / "claims").validate(), [])

    def test_question_file_is_valid(self):
        self.assertEqual(validate(load(ROOT / "evals" / "questions.yaml")), [])

    def test_validate_catches_problems(self):
        errs = validate([{"id": "A", "question": "q", "gold_sql": "DROP TABLE x", "difficulty": "silly"},
                         {"id": "A", "question": "q", "difficulty": "easy"}])
        self.assertEqual(len(errs), 4)

    def test_scorecard_renders_and_escapes(self):
        recs = [{"system": "ontology", "id": "C1", "run": 1, "ok": False, "reason": "row count <b>",
                 "question": "What is <PMPM>?", "sql": "SELECT '<x>'", "tags": ["pmpm"], "difficulty": "hard",
                 "attempts": 2, "tokens": 900, "seconds": 1.2}]
        page = render_html(recs, {"when": "now"})
        self.assertIn("&lt;PMPM&gt;", page)
        self.assertNotIn("<PMPM>", page)
        self.assertIn("Failures (1)", page)


if __name__ == "__main__":
    unittest.main()
