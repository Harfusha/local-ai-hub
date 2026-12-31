"""Paired resource observations are not model allocation/admission receipts."""
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import json
import unittest

from local_ai_hub.paired_preprocessing_resources import (
    SCHEMA, PairedResourceEvidenceError, assess_paired_resource_candidate,
    expected_paired_resource_identity, owner_qwen_lifecycle_receipt,
)
from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters


QWEN = "qwen3.5:4b-q4_K_M"
GEMMA = "gemma4:e2b-it-qat-q4_0"
SIZES = {QWEN: (3032091584, 464893600), GEMMA: (3349516256, 59235872)}
# Actual historical source pins; no raw result/prompt/weight access by tests.
QWEN_LONG_RESULTS = "5287e61fe74227638857a9221183ef0de1b2e1fc52c752f938d41067d9667e8b"
GEMMA_PLE_RESULTS = "7b221f5998201924061ae0b6c26b29e8db660b36b3ce6c8ddf60e06dda39566a"
ROSTER = "5aa6f2a9fed2f7d07c8c370d96a80d1dd8f851ebb936b2c6232b67d77aa751f6"
FULL_REPORT = ("owner_session_receipt", "effective_native_preset_receipt",
               "loaded_runtime_modules_receipt", "combined_allocation_upper_bound_receipt",
               "owner_startup_prefill_resource_receipt")
METRICS = ("gpu_device_sampled_peak_mib", "gpu_device_observed_delta_mib",
           "system_ram_observed_delta_mib", "minimum_system_free_ram_mib",
           "minimum_system_free_commit_mib", "minimum_gpu_free_mib",
           "sampled_process_peak_working_set_mib", "sampled_process_private_mib")


def expected(model=QWEN, profile="long-q4", *, cache=0, known=True):
    target, draft = SIZES[model]
    # The host/device hashes here are deliberately synthetic when known=True.
    # No native proof or actual host identity is generated.
    return expected_paired_resource_identity(model, short_speculation_parameters(model, profile=profile),
                    target_size_bytes=target, draft_size_bytes=draft, prompt_cache_mib=cache,
                    runtime_package_manifest_sha256=ROSTER, host_fingerprint="a" * 64 if known else None,
                    hardware_fingerprint="b" * 64 if known else None, device_fingerprint="c" * 64 if known else None)


def document(ident, *, complete_report=False):
    raw_identity = asdict(ident)
    raw_identity["settings"] = dict(ident.settings)
    metrics = dict.fromkeys(METRICS)
    metrics["gpu_device_sampled_peak_mib"] = 6712
    return {"schema": SCHEMA, "identity": raw_identity, "observation": {
        "source_receipt_sha256": QWEN_LONG_RESULTS, "arm_index": 0,
        "measurement_scope": "advisory_system_and_process_samples",
        "sample_count": 40 if complete_report else None, "observed_input_tokens": 50999 if complete_report else None,
        "owned_exit_code": 1 if complete_report else None,
        "metrics": metrics, "reported_settings": dict(ident.settings) if complete_report else {},
    }, "references": dict.fromkeys(FULL_REPORT)}


def encoded(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return raw, hashlib.sha256(raw).hexdigest()


def assess(value, ident):
    raw, sha = encoded(value)
    return assess_paired_resource_candidate(raw, expected_sha256=sha, expected=ident)


class PairedPreprocessingResourceTests(unittest.TestCase):
    def assert_hold(self, result):
        self.assertIs(result.admission_allowed, False)
        self.assertIsNone(result.gpu_required_bytes)
        self.assertIsNone(result.host_required_bytes)

    def test_loaded_module_observer_requires_exact_cuda_manifest_closure(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from local_ai_hub.llama_cpp_runtime import _verify_paired_loaded_modules

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            names = ("llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll",
                     "ggml.dll", "ggml-base.dll", "ggml-cuda.dll", "cudart64_13.dll",
                     "cublas64_13.dll", "cublaslt64_13.dll")
            manifest = []
            for index, name in enumerate(names):
                path = root / name
                path.write_bytes((name + "-synthetic").encode())
                manifest.append((name, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()))
            paths = tuple(str(root / name) for name in names)
            proof = _verify_paired_loaded_modules(paths, root, tuple(manifest))
            self.assertIsNotNone(proof)
            self.assertEqual(len(proof["loaded_modules"]), len(names))
            self.assertEqual(len(proof["loaded_modules_sha256"]), 64)
            self.assertIsNone(_verify_paired_loaded_modules(paths[:-1], root, tuple(manifest)))
            changed = list(manifest)
            changed[-1] = (changed[-1][0], changed[-1][1], "0" * 64)
            self.assertIsNone(_verify_paired_loaded_modules(paths, root, tuple(changed)))

    def test_owner_lifecycle_receipt_labels_cold_joint_bound_and_stays_non_admitting(self):
        value = {
            "logical": QWEN, "process_generation": ("http://127.0.0.1:12441", 1234, 5678),
            "target_sha256": "a" * 64, "draft_sha256": "b" * 64,
            "runtime_manifest_sha256": "c" * 64, "loaded_modules_sha256": "d" * 64,
            "lease_owner": "preprocess-runtime:test", "lease_id": "lease-test",
            "lease_generation": 7, "lease_requested_bytes": 9_260_479_224,
            "combined_bound_bytes": 9_260_479_224, "combined_bound_kind": "conservative_estimate",
            "startup_duration_ns": 10, "first_load_duration_ns": 20,
            "prefill_token_count": 500, "prefill_duration_ns": 30,
            "accepted_draft_tokens": None, "rejected_draft_tokens": None,
            "cleanup_process_identity": None, "cleanup_listener_pid": None,
            "cleanup_released_lease_id": "lease-test",
        }
        receipt = owner_qwen_lifecycle_receipt(value)
        self.assertTrue(receipt.terminal_cleanup_observed)
        self.assertEqual(receipt.combined_bound_kind, "conservative_estimate")
        self.assertIs(receipt.admission_allowed, False)
        value["combined_bound_kind"] = "observed_allocation"
        with self.assertRaises(PairedResourceEvidenceError):
            owner_qwen_lifecycle_receipt(value)

    def test_exact_six_named_resource_identities_not_target_only(self):
        for model in (QWEN, GEMMA):
            for profile in ("short-q4", "short-f16", "long-q4"):
                ident = expected(model, profile)
                value = document(ident)
                result = assess(value, ident)
                self.assert_hold(result)
                self.assertEqual(result.identity, ident)
                self.assertEqual(result.reason, "paired_resource_evidence_incomplete")
                self.assertIn("combined_allocation_upper_bound_receipt", result.missing)
                self.assertIn("loaded_runtime_modules_receipt", result.missing)
                self.assertEqual((ident.target.size_bytes, ident.draft.size_bytes), SIZES[model])
                self.assertEqual(dict(ident.settings)["context_length"], 65536 if profile == "long-q4" else 4096)

    def test_actual_historical_partial_qwen_sample_stays_advisory(self):
        ident = expected(QWEN, cache=None, known=False)
        value = document(ident)
        value["identity"]["runtime_package_manifest_sha256"] = None
        value["observation"]["observed_input_tokens"] = 50999
        # Only launch settings reported by the frozen historical root summary.
        # Full same-session module, host fingerprint, peak and sample count absent.
        value["observation"]["reported_settings"] = {
            "context_length": 65536, "batch_size": 512, "ubatch_size": 512,
            "threads": 2, "threads_batch": 2, "parallel": 1, "cache_type_k": "q4_0", "cache_type_v": "q4_0",
            "spec_draft_cache_type_k": "q4_0", "spec_draft_cache_type_v": "q4_0",
            "flash_attention": "on", "fit": "off", "context_shift": False,
            "spec_type": "draft-dflash2", "spec_draft_n_max": 7,
        }
        result = assess(value, ident)
        self.assert_hold(result)
        self.assertEqual(dict(result.observation.metrics)["gpu_device_sampled_peak_mib"], 6712)
        self.assertIn("observation.runtime_package_manifest_sha256", result.missing)
        self.assertIn("observation.host_fingerprint", result.missing)
        self.assertIn("observation.device_fingerprint", result.missing)
        self.assertIn("observation.prompt_cache_mib", result.missing)
        self.assertIn("observation.sample_count", result.missing)
        self.assertIn("observation.reported_settings.lazy_mode", result.missing)
        self.assertEqual(result.mismatched, ())

    def test_actual_gemma_ple_lazy_off_arm_does_not_match_named_auto(self):
        ident = expected(GEMMA, cache=None, known=False)
        value = document(ident)
        value["identity"]["runtime_package_manifest_sha256"] = None
        value["observation"].update(source_receipt_sha256=GEMMA_PLE_RESULTS, observed_input_tokens=None,
                                    reported_settings={"context_length": 65536, "load_mode": "mmap",
                                                       "lazy_mode": "off", "spec_type": "draft-mtp",
                                                       "spec_draft_n_max": 4})
        value["observation"]["metrics"].update(gpu_device_sampled_peak_mib=3902,
                                               sampled_process_peak_working_set_mib=2405)
        result = assess(value, ident)
        self.assert_hold(result)
        self.assertEqual(result.reason, "paired_resource_identity_mismatch")
        self.assertIn("reported_settings.lazy_mode", result.mismatched)
        self.assertIn("owner_startup_prefill_resource_receipt", result.missing)

    def test_even_fully_populated_references_are_not_genuine_proof(self):
        ident = expected()
        value = document(ident, complete_report=True)
        binding = assess(value, ident).observation_binding_sha256
        for key in FULL_REPORT:
            value["references"][key] = {"sha256": "e" * 64, "observation_binding_sha256": binding}
        result = assess(value, ident)
        self.assert_hold(result)
        self.assertEqual(result.missing, ())
        self.assertEqual(result.mismatched, ())
        self.assertEqual(result.unverified_references, FULL_REPORT)
        self.assertEqual(result.reason, "paired_resource_native_verifier_unavailable")

    def test_reference_cannot_rebind_arm_observation_or_identity(self):
        ident = expected()
        value = document(ident, complete_report=True)
        binding = assess(value, ident).observation_binding_sha256
        value["references"]["combined_allocation_upper_bound_receipt"] = {
            "sha256": "e" * 64, "observation_binding_sha256": binding}
        for area, key, new in (
                ("observation", "arm_index", 1), ("observation", "source_receipt_sha256", "d" * 64),
                ("observation", "sample_count", 41), ("metrics", "gpu_device_sampled_peak_mib", 6727),
                ("reported", "context_shift", True), ("identity", "host_fingerprint", "d" * 64),
                ("target", "size_bytes", 3032091585)):
            changed = deepcopy(value)
            {"observation": changed["observation"], "metrics": changed["observation"]["metrics"],
             "reported": changed["observation"]["reported_settings"], "identity": changed["identity"],
             "target": changed["identity"]["target"]}[area][key] = new
            with self.subTest(area=area, key=key), self.assertRaises(PairedResourceEvidenceError):
                assess(changed, ident)

    def test_exact_hardware_runtime_artifact_settings_and_profile_mismatch(self):
        ident = expected()
        value = document(ident, complete_report=True)
        for area, key, new, diagnostic in (
            ("identity", "host_fingerprint", "d" * 64, "host_fingerprint"),
            ("identity", "hardware_fingerprint", "d" * 64, "hardware_fingerprint"),
            ("identity", "device_fingerprint", "d" * 64, "device_fingerprint"),
            ("identity", "runtime_package_manifest_sha256", "d" * 64, "runtime_package_manifest_sha256"),
            ("target", "size_bytes", 3032091585, "target"), ("draft", "size_bytes", 464893601, "draft"),
            ("settings", "prompt_cache_mib", 512, "settings.prompt_cache_mib"),
            ("reported", "batch_size", 1024, "reported_settings.batch_size"),
            ("reported", "cache_type_k", "f16", "reported_settings.cache_type_k"),
            ("reported", "spec_draft_cache_type_v", "f16", "reported_settings.spec_draft_cache_type_v"),
        ):
            changed = deepcopy(value)
            {"identity": changed["identity"], "target": changed["identity"]["target"],
             "draft": changed["identity"]["draft"], "settings": changed["identity"]["settings"],
             "reported": changed["observation"]["reported_settings"]}[area][key] = new
            result = assess(changed, ident)
            self.assert_hold(result)
            self.assertIn(diagnostic, result.mismatched)
        result = assess(document(expected(QWEN, "short-f16")), ident)
        self.assert_hold(result)
        self.assertIn("profile", result.mismatched)
        self.assertIn("settings.context_length", result.mismatched)

    def test_wrong_profile_pair_schema_measurement_or_forged_bound_rejected(self):
        ident = expected()
        for area, key, new in (
            ("top", "schema", "other"), ("top", "admission_allowed", True),
            ("top", "gpu_required_bytes", 1), ("identity", "runtime_revision", "main"),
            ("identity", "wrapper_sha256", "d" * 64), ("identity", "profile", "short-q4"),
            ("target", "sha256", "d" * 64), ("draft", "filename", "wrong.gguf"),
            ("draft", "size_bytes", True), ("settings", "context_length", 4096),
            ("settings", "spec_draft_cache_type_k", "f16"), ("settings", "context_shift", True),
            ("observation", "measurement_scope", "owner_bound"),
            ("observation", "sample_count", True), ("observation", "observed_input_tokens", 65537),
            ("metrics", "gpu_device_sampled_peak_mib", False),
            ("metrics", "sampled_process_private_mib", -1),
            ("reported", "batch_size", True), ("reported", "model_filename", "/private/file.gguf"),
            ("reported", "unknown", "value"), ("references", "ready", True),
        ):
            value = document(ident, complete_report=True)
            {"top": value, "identity": value["identity"], "target": value["identity"]["target"],
             "draft": value["identity"]["draft"], "settings": value["identity"]["settings"],
             "observation": value["observation"], "metrics": value["observation"]["metrics"],
             "reported": value["observation"]["reported_settings"], "references": value["references"]}[area][key] = new
            with self.subTest(area=area,key=key), self.assertRaises(PairedResourceEvidenceError):
                assess(value, ident)

    def test_unknown_zero_and_signed_system_delta_without_allocation_claim(self):
        ident = expected()
        value = document(ident)
        value["observation"]["metrics"].update(gpu_device_sampled_peak_mib=0,
                      gpu_device_observed_delta_mib=-2, system_ram_observed_delta_mib=0)
        result = assess(value, ident)
        self.assert_hold(result)
        metrics = dict(result.observation.metrics)
        self.assertEqual(metrics["gpu_device_sampled_peak_mib"], 0)
        self.assertEqual(metrics["gpu_device_observed_delta_mib"], -2)
        self.assertIsNone(metrics["sampled_process_private_mib"])
        value["observation"]["metrics"] = dict.fromkeys(METRICS)
        with self.assertRaises(PairedResourceEvidenceError):
            assess(value, ident)

    def test_digest_duplicate_noncanonical_and_unbound_runtime_controls(self):
        ident = expected()
        raw, sha = encoded(document(ident))
        for changed, expected_sha in ((raw+b" ", sha), (raw+b" ", hashlib.sha256(raw+b" ").hexdigest())):
            with self.assertRaises(PairedResourceEvidenceError):
                assess_paired_resource_candidate(changed, expected_sha256=expected_sha, expected=ident)
        duplicate = raw.replace(b'"schema":"hub-paired-preprocessing-resources/1"',
                                b'"schema":"other","schema":"hub-paired-preprocessing-resources/1"')
        with self.assertRaises(PairedResourceEvidenceError):
            assess_paired_resource_candidate(duplicate, expected_sha256=hashlib.sha256(duplicate).hexdigest(), expected=ident)
        for entry in ({"spec_type": "none"}, {**short_speculation_parameters(QWEN, profile="long-q4"), "gpu_layers": 0},
                      {**short_speculation_parameters(QWEN, profile="long-q4"), "moe_ram_cache_mib": 1},
                      {**short_speculation_parameters(QWEN, profile="long-q4"), "no_host": True}):
            with self.assertRaises(PairedResourceEvidenceError):
                expected_paired_resource_identity(QWEN, entry, target_size_bytes=SIZES[QWEN][0],
                    draft_size_bytes=SIZES[QWEN][1], prompt_cache_mib=0,
                    runtime_package_manifest_sha256=ROSTER, host_fingerprint=None,
                    hardware_fingerprint=None, device_fingerprint=None)
        with self.assertRaises(PairedResourceEvidenceError):
            assess(document(ident), replace(ident, settings=None))


    def test_manual_expected_settings_duplicate_keys_refused_before_collapse(self):
        for model in (QWEN, GEMMA):
            for profile in ("short-q4", "short-f16", "long-q4"):
                ident = expected(model, profile)
                value = document(ident)
                key = "context_length"
                correct = dict(ident.settings)[key]
                for pairs in (
                    ((key, 1),) + ident.settings,
                    ((key, correct),) + ident.settings,
                    ident.settings + ((key, 1),),
                    ident.settings + ((key, correct),),
                    ident.settings + ((key, correct), (key, correct)),
                ):
                    with self.subTest(model=model, profile=profile, pairs=len(pairs)), self.assertRaisesRegex(
                        PairedResourceEvidenceError, "^paired_resource_expected_identity_invalid$"
                    ):
                        assess(value, replace(ident, settings=pairs))
                # Unique keys in a different tuple order keep the original
                # semantic mapping and all advisory-only assessment fields.
                self.assertEqual(assess(value, ident), assess(
                    value, replace(ident, settings=tuple(reversed(ident.settings)))
                ))


if __name__ == "__main__":
    unittest.main()
