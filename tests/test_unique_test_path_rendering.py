from __future__ import annotations

import copy
import json
import sqlite3
import threading
import unittest
from collections import defaultdict
from contextlib import contextmanager, closing
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.deterministic_answer_rendering import render_deterministic_answer


ROOT = "synthetic-tests"


@contextmanager
def indexed_fixture(paths, *, fts):
    """Use only the actual parser's test-file rows and an in-memory index."""
    uri = f"file:det-test-render-{uuid4().hex}?mode=memory&cache=shared"
    with closing(sqlite3.connect(uri, uri=True)) as keeper:
        keeper.execute("CREATE TABLE files(root TEXT,path TEXT,is_test INTEGER)")
        keeper.execute("CREATE TABLE facts(root TEXT,path TEXT,kind TEXT,name TEXT,value TEXT,line INTEGER,extra_json TEXT)")
        if fts:
            try:
                keeper.execute("CREATE VIRTUAL TABLE fact_fts USING fts5(root UNINDEXED,path UNINDEXED,kind UNINDEXED,name,value)")
            except sqlite3.OperationalError as exc:
                if str(exc).casefold() == "no such module: fts5":
                    raise unittest.SkipTest("SQLite lacks the optional FTS5 module") from exc
                raise
        engine = object.__new__(DeterministicEngine)
        engine._root = lambda root: root
        engine.enabled = True
        engine._stats = defaultdict(int)
        engine._lock = threading.RLock()
        engine.max_query_results = 30
        engine.direct_confidence = 0.8
        engine._generation = lambda root: 1
        engine._query_cache_get = lambda *a, **k: None
        engine._query_cache_put = lambda *a, **k: None
        # The fixture has no external repository or original source evidence.
        engine._exact_evidence = lambda *a, **k: []
        engine.evidence = None
        # Keep the unrelated infrastructure parser outside the test.
        engine._extract_infra_facts = lambda *_a: []
        engine.code_index = SimpleNamespace(
            query=Mock(return_value={"success": True, "symbols": [], "references": [], "edges": [], "confidence": 0.0}),
            find_symbol=Mock(side_effect=AssertionError("unexpected additional symbol lookup")),
        )
        def connect():
            con = sqlite3.connect(uri, uri=True)
            con.row_factory = sqlite3.Row
            return con
        engine._connect = Mock(side_effect=connect)
        for path in paths:
            keeper.execute("INSERT INTO files VALUES(?,?,?)", (ROOT, path, int(engine._is_test(path))))
            fact, = [row for row in engine._extract_source_facts(path, "def test_fixture():\n    pass\n")
                     if row["kind"] == "test_file"]
            keeper.execute("INSERT INTO facts VALUES(?,?,?,?,?,?,?)",
                           (ROOT, path, fact["kind"], fact["name"], fact["value"], fact["line"], json.dumps(fact["extra"])))
            if fts:
                keeper.execute("INSERT INTO fact_fts VALUES(?,?,?,?,?)",
                               (ROOT, path, fact["kind"], fact["name"], fact["value"]))
        keeper.commit()
        yield engine


class TestUniqueTestPathRendering(unittest.TestCase):
    def assert_render_and_context(self, engine, expected, *, fts):
        query = "tests file"
        result = engine.query(ROOT, query, limit=30)
        self.assertTrue(result["success"])
        self.assertEqual(result["intent"], "tests")
        self.assertEqual(result["test_candidates"], expected[:1])
        self.assertGreaterEqual(len(result["facts"]), len(expected))
        self.assertEqual(result["facts"][0]["path"], expected[0])
        before = copy.deepcopy(result)
        want = "\n".join(f"- {path}" for path in expected)
        self.assertEqual(engine.render_answer(result, max_items=14), want)
        self.assertEqual(result, before)
        self.assertEqual(engine._connect.call_count, 2 if fts else 3)
        packed = engine.context_pack(ROOT, query, max_chars=5000)
        self.assertEqual(packed["context"], "DETERMINISTIC FACTS:\n" + want)
        self.assertEqual(packed["deterministic"], before)
        self.assertFalse(packed["truncated"])
        self.assertEqual(packed["evidence"], [])
        self.assertEqual(engine._connect.call_count, 4 if fts else 6)
        self.assertEqual(engine.code_index.query.call_count, 2)
        engine.code_index.find_symbol.assert_not_called()

    def test_normal_table_fallback_retains_later_distinct_test_path(self):
        paths = ["tests/test_file.py"] + [f"tests/test_z{i:02}.py" for i in range(20)]
        with indexed_fixture(paths, fts=False) as engine:
            self.assert_render_and_context(engine, paths[:14], fts=False)

    def test_fts_bounded_candidate_inventory_retains_later_distinct_test_path(self):
        first = "tests/a0000_file.py"
        early = [f"tests/a{i:04}.py" for i in range(1, 1000)]
        later = [f"tests/z_file_{i:02}.py" for i in range(16)]
        with indexed_fixture([first, *early, *later], fts=True) as engine:
            self.assert_render_and_context(engine, [first, *later[:13]], fts=True)

    def test_stable_exact_union_skips_duplicate_or_missing_typed_paths_before_cap(self):
        result = {"intent": "tests", "test_candidates": ["A.py", "A.py", "a.py"],
                  "facts": [{"path": "A.py"}, {"path": ""}, {"path": None},
                            {"path": "b.py"}, {"path": "c.py"}, {"path": "b.py"}]}
        before = copy.deepcopy(result)
        self.assertEqual(render_deterministic_answer(result, 3), "- A.py\n- a.py\n- b.py")
        self.assertEqual(render_deterministic_answer(result, 4), "- A.py\n- a.py\n- b.py\n- c.py")
        self.assertEqual(render_deterministic_answer(result, 0), "No deterministic match found.")
        self.assertEqual(result, before)

    def test_ordinary_unique_input_and_other_intent_are_unchanged(self):
        self.assertEqual(render_deterministic_answer({"intent": "tests", "test_candidates": ["a.py"],
                                                     "facts": [{"path": "a.py"}, {"path": "b.py"}]}, 3),
                         "- a.py\n- b.py")
        self.assertEqual(render_deterministic_answer({"intent": "dependencies",
                         "dependencies": [{"name": "fixture", "version": "1", "scope": "runtime",
                                           "source": "pyproject.toml"}]}, 1),
                         "- fixture 1 [runtime] — pyproject.toml")


if __name__ == "__main__":
    unittest.main()
