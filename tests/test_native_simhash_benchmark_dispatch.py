"""Synthetic timing and execution receipts for the native SimHash benchmark."""
from __future__ import annotations

from pathlib import Path
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from local_ai_hub import native_kernels, rag
from tools import benchmark_native_candidates as benchmark


class SimhashBenchmarkDispatchTests(unittest.TestCase):
    def measurement(self, *, repetitions=1000, failure=None, enabled=True, available=True):
        clock = [0.0]
        calls = []
        text = "synthetic native dispatch"
        native_text = native_kernels.simhash_text
        reference_votes = native_kernels._python_simhash_votes
        reference_text = rag._simhash

        def extension(values):
            calls.append(1)
            if failure == "always" or (failure == "partial" and len(calls) == 501):
                raise RuntimeError("synthetic native execution refusal")
            if failure == "bad_result":
                return object()  # Production int conversion rejects this.
            return reference_votes(values)

        module = ModuleType("synthetic_optional_simhash")
        setattr(module, "simhash_votes", extension)
        module = module if available else None

        def baseline(_text):
            clock[0] += 0.002
            return reference_text(text)

        def candidate(_text):
            clock[0] += 0.001
            return native_text(text)

        # Nothing touches a real checkout or native binary; the actual
        # production SimHash dispatch/fallback functions run on synthetic text.
        root, state = Mock(spec=Path), Mock(spec=Path)
        root.resolve.return_value = root
        state.resolve.return_value = state
        state.is_relative_to.return_value = False
        with patch.object(native_kernels, "_NATIVE_SIMHASH_MODULE", module), \
                patch.object(native_kernels, "_NATIVE_ENABLED", enabled), \
                patch.object(native_kernels, "simhash_text", candidate), \
                patch.object(rag, "_simhash", baseline), \
                patch.object(benchmark, "time", SimpleNamespace(perf_counter=lambda: clock[0])), \
                patch.object(benchmark, "_get_git_commit", return_value="a" * 40), \
                patch.object(benchmark, "_get_git_dirty", return_value=False), \
                patch.object(benchmark, "_module_matches_source", return_value=True):
            result = benchmark.run_benchmark_case("simhash", root, state, repetitions=repetitions)
            self.assertIs(native_kernels._NATIVE_SIMHASH_MODULE, module)
            self.assertIs(native_kernels._python_simhash_votes, reference_votes)
            self.assertEqual(native_kernels._NATIVE_ENABLED, enabled)
        self.assertTrue(result["quality_scope"]["verified_parity"])
        self.assertEqual(result["measurement"]["sample_count"], repetitions)
        return result, len(calls)

    def test_all_accepted_pairs_can_qualify(self):
        result, calls = self.measurement()
        self.assertEqual(calls, 1000)
        self.assertTrue(result["quality_scope"]["candidate_backend_active"])
        self.assertEqual(result["quality_scope"]["simhash_dispatch"], {
            "native_calls": 1000, "fallback_calls": 0, "accepted_pairs": 1000,
            "fallback_pairs": 0, "unexercised_pairs": 0, "measured_pairs": 1000,
            "all_pairs_accepted": True,
        })
        self.assertTrue(result["measurement"]["tail_gate_met"])
        self.assertEqual(result["measurement"]["p95_speedup"], 2.0)
        self.assertEqual(result["measurement"]["p99_speedup"], 2.0)

    def test_loaded_module_with_only_fallback_cannot_qualify(self):
        result, calls = self.measurement(failure="always")
        self.assertEqual(calls, 1000)
        self.assertTrue(result["quality_scope"]["candidate_backend_active"])
        self.assertEqual(result["quality_scope"]["simhash_dispatch"]["fallback_pairs"], 1000)
        self.assertEqual(result["quality_scope"]["simhash_dispatch"]["accepted_pairs"], 0)
        self.assertFalse(result["measurement"]["tail_gate_met"])
        self.assertIsNone(result["measurement"]["p95_speedup"])
        self.assertIsNone(result["measurement"]["p99_speedup"])
        self.assertEqual(result["measurement"]["candidate_stats"]["p95_ms"], 1.0)

    def test_one_late_fallback_blocks_the_entire_qualification(self):
        result, calls = self.measurement(failure="partial")
        self.assertEqual(calls, 1000)
        dispatch = result["quality_scope"]["simhash_dispatch"]
        self.assertEqual(dispatch["accepted_pairs"], 999)
        self.assertEqual(dispatch["fallback_pairs"], 1)
        self.assertFalse(dispatch["all_pairs_accepted"])
        self.assertFalse(result["measurement"]["tail_gate_met"])
        self.assertIsNone(result["measurement"]["p95_speedup"])

    def test_invalid_native_return_counts_as_fallback(self):
        result, calls = self.measurement(repetitions=3, failure="bad_result")
        self.assertEqual(calls, 3)
        dispatch = result["quality_scope"]["simhash_dispatch"]
        self.assertEqual(dispatch["native_calls"], 3)
        self.assertEqual(dispatch["fallback_pairs"], 3)
        self.assertFalse(dispatch["all_pairs_accepted"])
        self.assertIsNone(result["measurement"]["p99_speedup"])

    def test_disabled_or_unavailable_keeps_truthful_diagnostic(self):
        for enabled, available in ((False, True), (True, False)):
            with self.subTest(enabled=enabled, available=available):
                result, calls = self.measurement(repetitions=3, enabled=enabled, available=available)
                self.assertEqual(calls, 0)
                self.assertFalse(result["quality_scope"]["candidate_backend_active"])
                dispatch = result["quality_scope"]["simhash_dispatch"]
                self.assertEqual(dispatch["fallback_pairs"], 3)
                self.assertEqual(dispatch["native_calls"], 0)
                self.assertFalse(result["measurement"]["tail_gate_met"])
                self.assertIsNone(result["measurement"]["p95_speedup"])

    def test_observer_restores_references_if_candidate_raises(self):
        module = ModuleType("synthetic_optional_simhash")
        fallback = native_kernels._python_simhash_votes
        with patch.object(native_kernels, "_NATIVE_SIMHASH_MODULE", module), \
                patch.object(native_kernels, "simhash_text", side_effect=ValueError("synthetic failure")):
            with self.assertRaisesRegex(ValueError, "synthetic failure"):
                benchmark._measure_simhash_candidate(native_kernels, "fixture")
            self.assertIs(native_kernels._NATIVE_SIMHASH_MODULE, module)
            self.assertIs(native_kernels._python_simhash_votes, fallback)


if __name__ == "__main__":
    unittest.main()
