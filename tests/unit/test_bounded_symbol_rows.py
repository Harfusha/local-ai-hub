from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.deterministic_symbol_context import build_symbol_context
from local_ai_hub.service_hybrid_context import fast_context


HEADER = "\nHIERARCHICAL SYMBOLS & SIGNATURES:"


def symbol(name, *, signature=None, children=None):
    return {"kind": "function", "name": name, "name_path": f"Module.{name}",
            "path": f"src/{name}.py", "line": 8, "signature": signature or f"def {name}()",
            "children": children or []}


def row(name):
    return f"- [function] Module.{name} (src/{name}.py:8) -> def {name}()"


class TestBoundedSymbolRows(unittest.TestCase):
    def setUp(self):
        self.index = SimpleNamespace(
            find_symbol=Mock(side_effect=AssertionError("unexpected index lookup")),
            query=Mock(side_effect=AssertionError("unexpected index query")),
        )
        self.symbols = [symbol("first"),
                        symbol("huge", signature="def very_long(" + "x" * 1000 + ")",
                               children=[{"name": "orphan", "line": 99}]),
                        symbol("last")]

    def assert_no_queries(self):
        self.index.find_symbol.assert_not_called()
        self.index.query.assert_not_called()

    def test_one_oversized_parent_does_not_discard_other_complete_rows(self):
        expected = "\n".join([HEADER, row("first"), row("last")])
        used = 19
        max_chars = used + 1 + len(expected)
        rendered, truncated = build_symbol_context(
            self.index, "fixture", "query", [], max_chars, used,
            symbol_result={"symbols": self.symbols},
        )
        self.assertEqual(rendered, expected)
        self.assertTrue(truncated)
        self.assertNotIn("orphan", rendered)
        self.assertNotIn("very_long", rendered)
        self.assertEqual(used + 1 + len(rendered), max_chars)
        self.assert_no_queries()

    def test_oversized_child_does_not_orphan_or_drop_other_complete_rows(self):
        first = symbol("first", children=[{"name": "before", "line": 9},
                                         {"signature": "very_long(" + "界" * 500 + ")", "line": 10},
                                         {"name": "after", "line": 11}])
        expected = "\n".join([HEADER, row("first"), "    * before (L9)",
                              "    * after (L11)", row("last")])
        rendered, truncated = build_symbol_context(
            self.index, "fixture", "query", [], 1 + len(expected), 0,
            symbol_result={"symbols": [first, symbol("last")]},
        )
        self.assertEqual(rendered, expected)
        self.assertTrue(truncated)
        self.assert_no_queries()

    def test_parent_and_child_exact_budget_boundary(self):
        first = symbol("first", children=[{"name": "child", "line": 9}])
        parent = "\n".join([HEADER, row("first")])
        full = parent + "\n    * child (L9)"
        def build(limit):
            return build_symbol_context(self.index, "fixture", "query", [], limit, 0,
                                        symbol_result={"symbols": [first]})
        self.assertEqual(build(1 + len(full)), (full, False))
        self.assertEqual(build(1 + len(parent)), (parent, True))
        self.assertEqual(build(len(parent)), ("", True))
        self.assert_no_queries()

    def test_small_and_optional_unavailable_behavior_unchanged(self):
        first = symbol("first", children=[{"name": f"child_{n}", "line": n} for n in range(5)])
        full = "\n".join([HEADER, row("first")] + [f"    * child_{n} (L{n})" for n in range(4)])
        self.assertEqual(build_symbol_context(self.index, "fixture", "query", [], 1000, 0,
                         symbol_result={"symbols": [first]}), (full, False))
        self.assertEqual(build_symbol_context(self.index, "fixture", "query", [], 1000, 0,
                         symbol_result={"symbols": []}), ("", False))
        self.assert_no_queries()
        self.assertEqual(build_symbol_context(self.index, "fixture", "query", [], 1000, 0),
                         ("", False))
        self.index.find_symbol.assert_called_once()

    def engine(self, *, evidence=None):
        engine = object.__new__(DeterministicEngine)
        engine.code_index = self.index
        engine.evidence = evidence
        refs = [{"evidence_id": "ev1", "path": "src/exact.py", "start_line": 1, "end_line": 1}] if evidence else []
        engine.query = Mock(return_value={"success": True, "evidence": refs,
                                          "code_index": {"symbols": self.symbols}})
        engine.render_answer = Mock(return_value="facts")
        engine._root = lambda root: root
        engine._terms = lambda query: ["fixture"]
        return engine, refs

    def test_context_pack_preserves_fresh_raw_evidence_and_ranked_symbols_within_budget(self):
        exact = {"success": True, "stale": False, "source_verified": True,
                 "text": "1: source", "path": "src/exact.py", "start_line": 1, "end_line": 1}
        evidence = SimpleNamespace(get_many=Mock(return_value=[exact]))
        engine, refs = self.engine(evidence=evidence)
        expected = "\n".join(["DETERMINISTIC FACTS:\nfacts",
                             "\n--- ev1 src/exact.py:1-1 ---\n1: source",
                             HEADER + "\n" + row("first") + "\n" + row("last")])
        result = engine.context_pack("fixture", "query", max_chars=len(expected))
        self.assertTrue(result["success"])
        self.assertEqual(result["context"], expected)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["evidence"], refs)
        self.assertEqual(result["omitted_evidence"], [])
        self.assertEqual(result["context_budget_chars"], len(expected))
        self.assertEqual(result["estimated_tokens"], max(1, len(expected) // 4))
        evidence.get_many.assert_called_once_with(["ev1"], verify=True)
        engine.query.assert_called_once_with("fixture", "query", limit=30)
        self.assert_no_queries()

    def test_fast_context_dispatch_returns_the_bounded_whole_symbol_rows(self):
        engine, _ = self.engine()
        expected = "\n".join(["DETERMINISTIC FACTS:\nfacts",
                             HEADER + "\n" + row("first") + "\n" + row("last")])
        calls = []
        def repo_cached(operation, root, args, execute):
            calls.append((operation, root, args))
            return execute()
        services = SimpleNamespace(deterministic=engine, _repo_cached=repo_cached,
                                   config={"deterministic": {"context_max_chars": len(expected)}})
        result = fast_context(services, "fixture", "query", 128)
        self.assertTrue(result["success"])
        self.assertEqual(result["context"], expected)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["context_source"], "deterministic-fast")
        self.assertFalse(result["semantic_used"])
        self.assertLessEqual(len(result["context"]), result["context_budget_chars"])
        self.assertLessEqual(estimate_tokens(result["context"]), 128)
        self.assertEqual(calls, [("fast-context", "fixture", {"query": "query", "max_chars": len(expected), "raw": 5})])
        self.assert_no_queries()


if __name__ == "__main__":
    unittest.main()
