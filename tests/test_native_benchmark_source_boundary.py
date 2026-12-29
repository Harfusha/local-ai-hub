"""Boundary-only Git observations for native benchmark qualification."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from local_ai_hub import token_accounting
from tools import benchmark_native_candidates as benchmark


_A = "a" * 40
_B = "b" * 40


class NativeBenchmarkSourceBoundaryTests(unittest.TestCase):
    def invoke(self, *, commits, dirty, case="json-budget"):
        clock = [0.0]
        real_streaming = token_accounting._streaming_json_tokens
        real_candidate = token_accounting.json_tokens

        def baseline(value):
            clock[0] += 0.002
            return real_streaming(value)

        def candidate(value):
            clock[0] += 0.001
            return real_candidate(value)

        def sleep(_seconds):
            clock[0] += 0.001

        serializer = SimpleNamespace(
            OPT_NON_STR_KEYS=0, JSONEncodeError=ValueError,
            dumps=lambda value, **_kwargs: json.dumps(
                value, ensure_ascii=False, separators=(",", ":"), default=str
            ).encode("utf-8"),
        )
        root, state = Mock(spec=Path), Mock(spec=Path)
        root.resolve.return_value = root
        state.resolve.return_value = state
        state.is_relative_to.return_value = False
        with patch.object(token_accounting, "_orjson", serializer), \
                patch.object(token_accounting, "_streaming_json_tokens", baseline), \
                patch.object(token_accounting, "json_tokens", candidate), \
                patch.object(benchmark, "time", SimpleNamespace(perf_counter=lambda: clock[0], sleep=sleep)), \
                patch.object(benchmark, "_get_git_commit", side_effect=commits) as get_head, \
                patch.object(benchmark, "_get_git_dirty", side_effect=dirty) as get_dirty, \
                patch.object(benchmark, "_module_matches_source", return_value=True):
            result = benchmark.run_benchmark_case(case, root, state, repetitions=1000)
        return result, get_head.call_count, get_dirty.call_count

    def assert_diagnostic(self, result, after_commit, after_dirty):
        source = result["source_identity"]
        self.assertEqual(source["git_commit_after"], after_commit)
        self.assertIs(source["dirty_after"], after_dirty)
        self.assertFalse(source["clean_unchanged_observed"])
        self.assertTrue(result["quality_scope"]["verified_parity"])
        self.assertTrue(result["quality_scope"]["json_dispatch"]["all_pairs_accepted"])
        measurement = result["measurement"]
        self.assertTrue(measurement["tail_sample_gate_met"])
        self.assertFalse(measurement["tail_gate_met"])
        self.assertIsNone(measurement["p95_speedup"])
        self.assertIsNone(measurement["p99_speedup"])
        self.assertEqual(measurement["candidate_stats"]["p95_ms"], 1.0)
        self.assertEqual(measurement["baseline_stats"]["p95_ms"], 2.0)
        self.assertEqual(len(result["samples_summary"]), 1000)
        self.assertIn("Git source", measurement["note"])

    def test_clean_equal_source_boundaries_are_the_only_qualifying_case(self):
        result, head_calls, dirty_calls = self.invoke(commits=[_A, _A], dirty=[False, False])
        self.assertEqual((head_calls, dirty_calls), (2, 2))
        source = result["source_identity"]
        self.assertEqual(source["git_commit"], _A)
        self.assertEqual(source["git_commit_after"], _A)
        self.assertIs(source["dirty"], False)
        self.assertIs(source["dirty_after"], False)
        self.assertTrue(source["clean_unchanged_observed"])
        self.assertIn("transient changes are not excluded", source["observation_scope"])
        self.assertTrue(result["measurement"]["tail_gate_met"])
        self.assertEqual(result["measurement"]["p95_speedup"], 2.0)

    def test_head_or_index_worktree_change_cannot_qualify(self):
        for commits, dirty in (([_A, _B], [False, False]),
                               ([_A, _A], [False, True]),
                               ([_A, _A], [True, False]),
                               ([_A, _A], [True, True])):
            with self.subTest(commits=commits, dirty=dirty):
                result, head_calls, dirty_calls = self.invoke(commits=commits, dirty=dirty)
                self.assertEqual((head_calls, dirty_calls), (2, 2))
                self.assert_diagnostic(result, commits[-1], dirty[-1])

    def test_unknown_boundary_never_qualifies_and_never_retries(self):
        for commits, dirty, after_dirty, dirty_calls_expected in (
                ([_A, "unknown"], [False], None, 1),
                (["unknown", _A], [False], False, 1),
                ([_A, _A], [False, None], None, 2),
                ([_A, _A], [None, False], False, 2)):
            with self.subTest(commits=commits, dirty=dirty):
                result, head_calls, dirty_calls = self.invoke(commits=commits, dirty=dirty)
                self.assertEqual((head_calls, dirty_calls), (2, dirty_calls_expected))
                self.assert_diagnostic(result, commits[-1], after_dirty)

    def test_synthetic_reference_stays_diagnostic_with_boundary_receipt(self):
        result, head_calls, dirty_calls = self.invoke(commits=[_A, _A], dirty=[False, False], case="search")
        self.assertEqual((head_calls, dirty_calls), (2, 2))
        self.assertTrue(result["source_identity"]["clean_unchanged_observed"])
        self.assertEqual(result["measurement"]["baseline_provenance"], "synthetic_diagnostic")
        self.assertFalse(result["measurement"]["tail_gate_met"])
        self.assertIsNone(result["measurement"]["p95_speedup"])


if __name__ == "__main__":
    unittest.main()
