"""Synthetic JSON fast-path benchmark admission; no orjson import required."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from local_ai_hub import token_accounting
from tools import benchmark_native_candidates as benchmark


class _SyntheticSerializer:
    OPT_NON_STR_KEYS = 0
    JSONEncodeError = ValueError

    def __init__(self, mode=None):
        self.mode = mode
        self.payload_calls = 0

    def dumps(self, value, **_kwargs):
        if type(value) is dict:
            self.payload_calls += 1
            if self.mode == "serialize_failure":
                raise ValueError("synthetic serializer refusal")
            if self.mode == "generic_failure":
                raise RuntimeError("synthetic serializer failure")
        if type(value) is float and (self.mode == "canonical_mismatch" or
                                    (self.mode == "late_mismatch" and self.payload_calls == 501)):
            return b"0.0"
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")


class JsonBenchmarkDispatchTests(unittest.TestCase):
    def measurement(self, *, repetitions=1000, mode=None, available=True, bypass=False):
        clock = [0.0]
        inside_candidate = False
        real_streaming = token_accounting._streaming_json_tokens
        real_candidate = token_accounting.json_tokens
        real_canonical = token_accounting._orjson_matches_canonical
        real_estimate = token_accounting.estimate_tokens
        serializer = _SyntheticSerializer(mode)

        def baseline(value):
            if not inside_candidate:
                clock[0] += 0.002
            return real_streaming(value)

        def candidate(value):
            nonlocal inside_candidate
            clock[0] += 0.001
            inside_candidate = True
            try:
                # A mocked equal-result function with no observed dispatch
                # is never evidence that the actual fast path ran.
                return real_streaming(value) if bypass else real_candidate(value)
            finally:
                inside_candidate = False

        root, state = Mock(spec=Path), Mock(spec=Path)
        root.resolve.return_value = root
        state.resolve.return_value = state
        state.is_relative_to.return_value = False
        with patch.object(token_accounting, "_orjson", serializer if available else None), \
                patch.object(token_accounting, "_streaming_json_tokens", baseline), \
                patch.object(token_accounting, "json_tokens", candidate), \
                patch.object(benchmark, "time", SimpleNamespace(perf_counter=lambda: clock[0])), \
                patch.object(benchmark, "_get_git_commit", return_value="a" * 40), \
                patch.object(benchmark, "_get_git_dirty", return_value=False), \
                patch.object(benchmark, "_module_matches_source", return_value=True):
            result = benchmark.run_benchmark_case("json-budget", root, state, repetitions=repetitions)
            self.assertIs(token_accounting._orjson_matches_canonical, real_canonical)
            self.assertIs(token_accounting._streaming_json_tokens, baseline)
            self.assertIs(token_accounting.estimate_tokens, real_estimate)
        self.assertTrue(result["quality_scope"]["verified_parity"])
        self.assertEqual(result["measurement"]["sample_count"], repetitions)
        return result, serializer.payload_calls

    def test_all_canonical_pairs_can_qualify(self):
        result, calls = self.measurement()
        self.assertEqual(calls, 1000)
        self.assertEqual(result["quality_scope"]["json_dispatch"], {
            "canonical_calls": 1000, "canonical_accepted": 1000,
            "streaming_fallback_calls": 0, "estimate_fallback_calls": 0,
            "accepted_pairs": 1000, "fallback_pairs": 0, "unexercised_pairs": 0,
            "measured_pairs": 1000, "all_pairs_accepted": True,
        })
        self.assertTrue(result["measurement"]["tail_gate_met"])
        self.assertEqual(result["measurement"]["p95_speedup"], 2.0)
        self.assertTrue(all(row["candidate_fast_path"] and not row["candidate_fallback"]
                            for row in result["samples_summary"]))

    def test_canonical_rejection_or_serializer_refusal_cannot_qualify(self):
        for mode, canonical_calls in (("canonical_mismatch", 1000), ("serialize_failure", 0)):
            with self.subTest(mode=mode):
                result, calls = self.measurement(mode=mode)
                self.assertEqual(calls, 1000)
                dispatch = result["quality_scope"]["json_dispatch"]
                self.assertEqual(dispatch["canonical_calls"], canonical_calls)
                self.assertEqual(dispatch["canonical_accepted"], 0)
                self.assertEqual(dispatch["streaming_fallback_calls"], 1000)
                self.assertEqual(dispatch["fallback_pairs"], 1000)
                self.assertTrue(result["quality_scope"]["candidate_backend_active"])
                self.assertFalse(result["measurement"]["tail_gate_met"])
                self.assertIsNone(result["measurement"]["p95_speedup"])
                self.assertIsNone(result["measurement"]["p99_speedup"])

    def test_one_late_rejection_blocks_qualification(self):
        result, calls = self.measurement(mode="late_mismatch")
        self.assertEqual(calls, 1000)
        dispatch = result["quality_scope"]["json_dispatch"]
        self.assertEqual(dispatch["accepted_pairs"], 999)
        self.assertEqual(dispatch["fallback_pairs"], 1)
        self.assertFalse(dispatch["all_pairs_accepted"])
        self.assertFalse(result["measurement"]["tail_gate_met"])
        self.assertIsNone(result["measurement"]["p95_speedup"])
        self.assertTrue(result["samples_summary"][500]["candidate_fallback"])

    def test_module_absent_or_unexercised_candidate_stays_diagnostic(self):
        for available, bypass in ((False, False), (True, True)):
            with self.subTest(available=available, bypass=bypass):
                result, calls = self.measurement(repetitions=3, available=available, bypass=bypass)
                self.assertEqual(calls, 0)
                dispatch = result["quality_scope"]["json_dispatch"]
                self.assertEqual(dispatch["fallback_pairs"], 0 if bypass else 3)
                self.assertEqual(dispatch["unexercised_pairs"], 3 if bypass else 0)
                self.assertFalse(result["measurement"]["tail_gate_met"])
                self.assertIsNone(result["measurement"]["p95_speedup"])

    def test_generic_fallback_and_exception_restore_existing_functions(self):
        canonical = token_accounting._orjson_matches_canonical
        streaming = token_accounting._streaming_json_tokens
        estimate = token_accounting.estimate_tokens
        with patch.object(token_accounting, "_orjson", _SyntheticSerializer("generic_failure")):
            tokens, _, observed = benchmark._measure_json_candidate(token_accounting, {})
        self.assertEqual(tokens, streaming({}))
        self.assertEqual(observed, {
            "canonical_calls": 0, "canonical_accepted": 0,
            "streaming_fallback_calls": 0, "estimate_fallback_calls": 1,
        })
        with patch.object(token_accounting, "json_tokens", side_effect=ValueError("test failure")):
            with self.assertRaisesRegex(ValueError, "test failure"):
                benchmark._measure_json_candidate(token_accounting, {})
        self.assertIs(token_accounting._orjson_matches_canonical, canonical)
        self.assertIs(token_accounting._streaming_json_tokens, streaming)
        self.assertIs(token_accounting.estimate_tokens, estimate)


if __name__ == "__main__":
    unittest.main()
