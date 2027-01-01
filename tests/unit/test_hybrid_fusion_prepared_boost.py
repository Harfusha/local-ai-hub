"""Query-local boost preparation retains exact ranking and avoids repeated tokenization."""

import unittest
from unittest.mock import patch

from local_ai_hub import hybrid_fusion
from local_ai_hub.hybrid_fusion import compute_deterministic_boost, prepare_deterministic_boost


class LexicalFallbackRankingTests(unittest.TestCase):
    def test_watcher_source_beats_unrelated_lexical_hits(self):
        from local_ai_hub.rag_retrieval import rank_lexical_candidates

        query = "Jak se obnoví indexace po ztrátě událostí Windows watcheru?"
        desktop = {"path": "desktop/src/views/i18n/activity.rs", "text": "Windows activity UI"}
        audit = {"path": "docs/audits/audit.md", "text": "Windows index development status"}
        watcher = {
            "path": "src/local_ai_hub/iocp_file_watcher.py",
            "text": "# A failed completion may have lost notifications. "
                    "Request a full subtree rescan. watcher_error rescan_required",
        }
        candidates = [desktop, audit, watcher]
        self.assertEqual(rank_lexical_candidates(query, candidates)[0], watcher)
        self.assertEqual(rank_lexical_candidates("Windows activity UI", candidates), candidates)


class CzechTechnicalRetrievalTests(unittest.TestCase):
    def test_watcher_recovery_terms_reach_english_source(self):
        from local_ai_hub.rag_search_helpers import fts_expanded_query_terms

        query = "Jak se obnoví indexace po ztrátě událostí Windows watcheru?"
        terms = fts_expanded_query_terms(query)
        self.assertIn("watcher", terms)
        self.assertIn("indexing", terms)
        self.assertIn("events", terms)
        self.assertLessEqual(len(terms), 16)

        boost = prepare_deterministic_boost(query)
        source = boost(
            "src/local_ai_hub/iocp_file_watcher.py",
            "# Windows watcher: lost events require a full subtree rescan",
        )
        unrelated = boost("docs/DESKTOP_PARITY.md", "# Desktop parity\nWindows desktop UI")
        self.assertGreater(source, unrelated)

        weights = hybrid_fusion.classify_query_intent(query)
        results = hybrid_fusion.reciprocal_rank_fusion(
            ["watcher"], ["desktop"], [], weights=weights,
        )
        self.assertEqual(results[0].doc_id, "watcher")
        self.assertGreater(weights["lexical"], weights["dense"])

    def test_english_identifiers_and_term_budget_preserved(self):
        from local_ai_hub.rag_search_helpers import fts_expanded_query_terms, technical_query_aliases

        self.assertEqual(technical_query_aliases("parseNotifications watcher"), [])
        self.assertIn("parseNotifications", fts_expanded_query_terms("parseNotifications"))
        self.assertEqual(len(fts_expanded_query_terms("watcheru indexace událostí", max_terms=2)), 2)

    def test_expansion_cap_preserves_late_query_identifier_before_aliases(self):
        from local_ai_hub.rag_search_helpers import fts_expanded_query_terms

        query = "obnoví indexace událostí ztrátě watcheru Windows service prompt finalOwnerCheck"
        terms = fts_expanded_query_terms(query)

        self.assertLessEqual(len(terms), 16)
        self.assertIn("finalOwnerCheck", terms)
        self.assertIn("watcher", terms)
        self.assertIn("indexing", terms)
        self.assertLess(terms.index("finalOwnerCheck"), terms.index("watcher"))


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
