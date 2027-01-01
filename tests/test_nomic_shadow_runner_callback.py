"""Candidate shadow runner callback seam; no model, HTTP, or index I/O."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_ai_hub import nomic_candidate_execution as execution


class NomicShadowRunnerCallbackTests(unittest.TestCase):
    def test_callback_receives_exact_cpu_and_cuda_owner_once(self):
        for device in ("cpu", "cuda:0"):
            deadline = object()
            should_stop = object()
            terminal = {"cleanup_confirmed": True, "device": device}
            owner = SimpleNamespace(candidate_shadow_terminal_receipt=lambda: terminal)
            calls = []

            def callback(actual_owner, *, deadline, should_stop):
                calls.append((actual_owner, deadline, should_stop))
                return {"success": True, "owner_terminal_receipt": terminal}

            result = execution._run_candidate_shadow_callback(callback, owner, deadline, should_stop)

            self.assertEqual(calls, [(owner, deadline, should_stop)])
            self.assertIs(calls[0][0], owner)
            self.assertTrue(result["candidate_only"])
            self.assertFalse(result["production_authorized"])
            self.assertFalse(result["activation_allowed"])

    def test_real_slotted_terminal_receipt_must_match_producer_snapshot(self):
        from dataclasses import asdict
        from local_ai_hub.nomic_managed_owner import NomicShadowTerminalReceipt

        for device in ("cpu", "cuda:0"):
            terminal = NomicShadowTerminalReceipt(
                schema="hub-nomic-shadow-terminal-owner-receipt/1", session_id="a" * 32,
                startup_receipt_sha256="b" * 64, runtime_fingerprint="c" * 64,
                model_digest="d" * 64, device=device, native_process_identity=(123, 456),
                terminal_ns=12345, cleanup_confirmed=True)
            owner = SimpleNamespace(candidate_shadow_terminal_receipt=lambda: terminal)
            for change in ({}, {"terminal_ns": 12345.0}, {"cleanup_confirmed": 1},
                           {"session_id": "e" * 32}, {"native_process_identity": (123.0, 456)}):
                with self.subTest(device=device, change=change):
                    snapshot = {**asdict(terminal), **change}
                    result = execution._run_candidate_shadow_callback(
                        lambda *args, **kwargs: {"success": True, "owner_terminal_receipt": snapshot},
                        owner, 1.0, lambda: False)
                    self.assertIs(result["success"], not change, result)
                    if change:
                        self.assertTrue(result["outcome_unknown"])
                    self.assertFalse(result["activation_allowed"])

    def test_callback_exception_stays_candidate_only_and_unknown(self):
        owner = object()

        def callback(_owner, **_kwargs):
            raise RuntimeError("synthetic callback failure")

        result = execution._run_candidate_shadow_callback(callback, owner, 1.0, lambda: False)
        self.assertFalse(result["success"])
        self.assertTrue(result["candidate_only"])
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["activation_allowed"])
        self.assertTrue(result["outcome_unknown"])
        self.assertTrue(result["cleanup_unconfirmed"])

    def test_success_without_owner_terminal_receipt_is_denied(self):
        owner = SimpleNamespace(candidate_shadow_terminal_receipt=lambda: None)

        def callback(_owner, **_kwargs):
            return {"success": True, "owner_terminal_receipt": {"cleanup_confirmed": True}}

        result = execution._run_candidate_shadow_callback(callback, owner, 1.0, lambda: False)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_shadow_candidate_terminal_receipt_unconfirmed")
        self.assertTrue(result["candidate_only"])
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["activation_allowed"])
        self.assertTrue(result["outcome_unknown"])

    def test_shadow_entry_passes_no_source_text_or_synthetic_workload(self):
        callback = lambda *_args, **_kwargs: {"success": False}
        embedder = SimpleNamespace(device="cpu")
        with patch.object(execution, "_run_owned_nomic", return_value={"success": False}) as run:
            result = execution.run_nomic_shadow_index_candidate(
                embedder, priority=2, wait_timeout_seconds=12.0,
                cancel_event=None, callback=callback)

        self.assertFalse(result["success"])
        args, kwargs = run.call_args
        self.assertEqual(args[1], [])
        self.assertIs(kwargs["shadow_index_callback"], callback)
        self.assertTrue(kwargs["runtime_candidate_only"])
        self.assertNotIn("measurement_workload", kwargs)
        self.assertNotIn("cpu_heldout_workload", kwargs)

    def test_shadow_timeout_reaches_existing_preset_checks_only_within_admin_bound(self):
        # Deliberately omit the preset. No gate, reservation or runtime can be
        # reached, but a valid shadow request must get past input validation.
        for device, invalid, missing in (
            ("cpu", "nomic_cpu_candidate_invalid_or_unqualified", "nomic_cpu_runtime_manifest_unavailable"),
            ("cuda:0", "nomic_candidate_invalid_or_unqualified", "nomic_candidate_preset_or_input_invalid"),
        ):
            embedder = SimpleNamespace(model_name=execution.NOMIC_V2_MOE_MODEL,
                                       backend="llama_cpp", device=device, config={})
            for seconds in (30, 30.01, 299.9, 300, 300.01):
                with self.subTest(device=device, seconds=seconds):
                    result = execution.run_nomic_shadow_index_candidate(
                        embedder, priority=3, wait_timeout_seconds=seconds,
                        cancel_event=None, callback=lambda *args: self.fail("unexpected native dispatch"))
                    self.assertEqual(result["error_code"], missing if seconds <= 300 else invalid)
                    self.assertTrue(result["operation_not_started"])
            ordinary = execution.run_nomic_runtime_candidate(
                embedder, ["document"], expected_model_digest=execution.NOMIC_Q5_SHA256,
                expected_backend="llama_cpp", expected_device=device, query=False, priority=3,
                wait_timeout_seconds=30.01, cancel_event=None, language="en")
            self.assertEqual(ordinary["error_code"], invalid)

    def test_absent_callback_keeps_existing_candidate_dispatch(self):
        embedder = object()
        texts = ["ordinary candidate input"]
        with patch.object(execution, "_run_owned_nomic", return_value={"success": True}) as run:
            result = execution.run_nomic_runtime_candidate(
                embedder, texts, expected_model_digest="a" * 64,
                expected_backend="llama_cpp", expected_device="cuda:0", query=True,
                priority=3, wait_timeout_seconds=4.0, cancel_event=None, language="en")

        self.assertTrue(result["success"])
        args, kwargs = run.call_args
        self.assertIs(args[0], embedder)
        self.assertIs(args[1], texts)
        self.assertTrue(kwargs["runtime_candidate_only"])
        self.assertNotIn("shadow_index_callback", kwargs)


if __name__ == "__main__":
    unittest.main()
