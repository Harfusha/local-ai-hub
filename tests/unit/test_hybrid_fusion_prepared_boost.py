"""Query-local boost preparation retains exact ranking and avoids repeated tokenization."""

import unittest
from unittest.mock import patch

from local_ai_hub import hybrid_fusion
from local_ai_hub.hybrid_fusion import compute_deterministic_boost, prepare_deterministic_boost


class PreparedDeterministicBoostTests(unittest.TestCase):
    def test_prepared_query_matches_single_candidate_api_and_isolated_queries(self):
        candidates = [
            ("src\\get_user.py", "def get_user(): pass\n# User authentication"),
            ("docs/Žlutý-kůň.md", "# ŽLUTÝ KŮŇ\nAuth request response"),
            ("", ""),
            ("src/HTTPClient.cs", "class HTTPClient:\n" + "x" * 2100 + "\n# late heading"),
            ("src/auth/request.py", "# Authentication request\nfunction request()"),
        ]
        for query in ("", "!!!", "id a b", "getUser HTTPClient", "Žlutý kůň", "Auth request response"):
            with self.subTest(query=query):
                prepared = prepare_deterministic_boost(query)
                other = prepare_deterministic_boost("unrelated method")
                expected = [compute_deterministic_boost(query, path, text) for path, text in candidates]
                self.assertEqual([prepared(path, text) for path, text in candidates], expected)
                self.assertEqual([prepared(path, text) for path, text in reversed(candidates)], expected[::-1])
                self.assertEqual(other(*candidates[0]), 1.0)

    def test_prepared_query_tokenizes_and_formats_once_for_candidate_batch(self):
        query = "getUser authentication request response"
        candidates = [
            (f"src/file_{i}.py", "no matching identifiers") for i in range(64)
        ]
        expected = [compute_deterministic_boost(query, path, text) for path, text in candidates]
        formatted = []

        class CountingTemplate(str):
            def format(self, *args, **kwargs):
                formatted.append(1)
                return super().format(*args, **kwargs)

        with (
            patch.object(hybrid_fusion, "split_identifier_tokens", wraps=hybrid_fusion.split_identifier_tokens) as tokenizer,
            patch.object(hybrid_fusion, "_DEF_TEMPLATES", tuple(CountingTemplate(t) for t in hybrid_fusion._DEF_TEMPLATES)),
        ):
            prepared = prepare_deterministic_boost(query)
            actual = [prepared(path, text) for path, text in candidates]
            self.assertEqual(tokenizer.call_count, 1)
            self.assertEqual(len(formatted), 60)
        self.assertEqual(actual, expected)

    def test_exact_definition_path_and_heading_bonus_remains(self):
        prepared = prepare_deterministic_boost("request")
        self.assertEqual(prepared("src/request.py", "def request(): pass\n# request"), 1.52)
        self.assertEqual(prepared("docs/other.md", "# request"), 1.08)
        self.assertEqual(prepared("other.py", "unrelated"), 1.0)
