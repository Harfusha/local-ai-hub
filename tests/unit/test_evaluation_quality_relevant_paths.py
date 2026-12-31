"""Offline relevance labels denote unique file paths, regardless of container type."""
import unittest

from local_ai_hub.evaluation_quality import retrieval_metrics


class RelevantPathSetTests(unittest.TestCase):
    def setUp(self):
        self.path = "src/example.py"
        self.other = "src/other.py"
        self.sources = {
            self.path: "def value(): return 1\n",
            self.other: "def other(): return 2\n",
        }
        self.report = {
            "success": True,
            "symbols": [{"path": self.path, "name": "value", "kind": "function", "line": 1}],
        }

    def test_duplicate_valid_relevant_paths_do_not_reduce_recall_or_sufficiency(self):
        labels = [self.path, self.path]
        result = retrieval_metrics(self.report, labels, self.sources)
        self.assertEqual(result["unique_relevant_hits"], 1)
        self.assertEqual(result["recall_at_k"], 1.0)
        self.assertTrue(result["answer_sufficiency"])
        self.assertEqual(result["reciprocal_rank"], 1.0)
        self.assertEqual(labels, [self.path, self.path])

    def test_partial_recall_depends_on_distinct_labels_across_containers(self):
        expected = retrieval_metrics(self.report, {self.path, self.other}, self.sources)
        self.assertEqual(expected["recall_at_k"], 0.5)
        self.assertFalse(expected["answer_sufficiency"])
        for labels in ([self.path, self.other, self.other],
                       (self.path, self.path, self.other),
                       frozenset((self.path, self.other))):
            with self.subTest(labels=labels):
                self.assertEqual(retrieval_metrics(self.report, labels, self.sources), expected)

    def test_symbol_aware_path_recall_uses_same_distinct_labels(self):
        expected_symbols = {self.path: ["value"]}
        unique = retrieval_metrics(self.report, [self.path], self.sources,
                                   expected_symbols=expected_symbols, intent="production")
        duplicate = retrieval_metrics(self.report, [self.path, self.path], self.sources,
                                      expected_symbols=expected_symbols, intent="production")
        self.assertEqual(unique["recall_at_k"], 1.0)
        self.assertTrue(unique["source_evidence_sufficient"])
        self.assertEqual(duplicate, unique)

    def test_empty_or_wrong_container_still_fail_explicit_path_validation(self):
        for labels in ([], (), set(), None, "src/example.py"):
            with self.subTest(labels=labels):
                with self.assertRaises(ValueError):
                    retrieval_metrics(self.report, labels, self.sources)

    def test_malformed_path_labels_are_not_silently_counted_as_relevance(self):
        for labels in ([self.path, ""], [self.path, None], [self.path, []]):
            with self.subTest(labels=labels):
                with self.assertRaises(ValueError):
                    retrieval_metrics(self.report, labels, self.sources)
