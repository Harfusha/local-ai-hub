"""Synthetic V2 candidate metadata tests; no actual artifact or native owner."""
from copy import deepcopy
import hashlib
import json
import unittest

from local_ai_hub.model_release_bundle import BundleError, load_model_release_bundle
from local_ai_hub.model_release_candidates import (
    SCHEMA, NOMIC_DIRECT_PROTOCOL, load_release_candidate, select_release_candidate,
)
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id


CUDA_SHA = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"
REV = "30b3543c9438d7a05f3e085a2e232e2b071ad974"
QWEN = "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14"
QWEN_DRAFT = "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636"
GEMMA = "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634"
GEMMA_DRAFT = "718d3a44057924d5840c65a0aeedf7929366adeeda92a2006955ccabaf645ef4"
NOMIC = "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"
HW = "a" * 64
OTHER_HW = "b" * 64


def encoded(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return raw, hashlib.sha256(raw).hexdigest()


def load(value):
    raw, sha = encoded(value)
    return load_release_candidate(raw, expected_sha256=sha)


def select(value, *, preset="cuda", hardware=HW):
    raw, sha = encoded(value)
    return select_release_candidate(raw, expected_sha256=sha, preset_id=preset,
                                    hardware_fingerprint=hardware)


def record(filename, digest, kind, size):
    # Synthetic repository/revision and size for unknown draft metadata.
    return {"filename": filename, "sha256": digest, "kind": kind, "size_bytes": size,
            "repository": "Fixture/release", "revision": "1" * 40}


def runtime(accelerator="cuda"):
    kind = {"cuda": "gpu", "cpu": "cpu", "sycl": "unified", "vulkan": "unified"}[accelerator]
    return {"backend": "llama_cpp", "revision": REV,
            "executable_sha256": CUDA_SHA if accelerator == "cuda" else "c" * 64,
            "runtime_artifact_sha256": None, "accelerator": accelerator,
            "device_kind": kind, "device": "cpu:amd64" if accelerator == "cpu" else accelerator + ":0"}


def scope():
    return {"task_kind": "preprocess", "purpose": "file_card", "language": "en", "domain": "code",
            "modality": "text", "max_input_tokens": 4096, "max_output_tokens": 512,
            "max_context_tokens": 8192}


def text_doc(gemma=False):
    target = record("gemma-4-E2B_q4_0-it.gguf" if gemma else "Qwen3.5-4B-Q4_K_M.gguf",
                    GEMMA if gemma else QWEN, "model", 3349516256 if gemma else 3032091584)
    draft = record("fixture-mtp.gguf" if gemma else "fixture-dflash2.gguf",
                   GEMMA_DRAFT if gemma else QWEN_DRAFT, "draft", 123456)
    preset = {"preset_id": "cuda", "role": "preprocessing",
              "model": "fixture:gemma" if gemma else "fixture:qwen",
              "model_filename": target["filename"], "draft_filename": draft["filename"],
              "speculation": "draft-mtp" if gemma else "draft-dflash2", "hardware_fingerprint": HW,
              "runtime": runtime(), "route_settings_sha256": "d" * 64, "scope": scope(),
              "embedding": None, "fallback_preset_id": "cuda-target-only", "native_receipt": None}
    fallback = deepcopy(preset)
    fallback.update(preset_id="cuda-target-only", draft_filename=None, speculation="none",
                    fallback_preset_id=None, route_settings_sha256="e" * 64)
    cpu = deepcopy(fallback)
    cpu.update(preset_id="cpu", hardware_fingerprint=OTHER_HW, runtime=runtime("cpu"))
    return {"schema": SCHEMA, "release": "fixture-v2", "artifacts": [target, draft],
            "provenance": {"base_repository": "Fixture/base", "base_revision": "2" * 40,
                           "adapter_sha256": None, "conversion_sha256": None,
                           "evaluation_sha256": None, "license": "Apache-2.0"},
            "presets": [preset, fallback, cpu]}


def nomic_doc():
    target = record("nomic-embed-text-v2-moe.Q5_K_M.gguf", NOMIC, "model", 370828256)
    value = text_doc()
    value["artifacts"] = [target]
    value["provenance"]["base_repository"] = NOMIC_V2_MOE_MODEL
    value["presets"] = [{
        **deepcopy(value["presets"][0]), "role": "embedding", "model": "nomic-embed-text-v2-moe",
        "model_filename": target["filename"], "draft_filename": None, "speculation": "none",
        "fallback_preset_id": None, "scope": {
            "task_kind": "embedding", "purpose": "embedding_retrieval.query.v1", "language": "cs",
            "domain": "code", "modality": "embedding", "max_input_tokens": 512,
            "max_output_tokens": 0, "max_context_tokens": 512},
        "embedding": {"input_protocol": nomic_input_protocol_id(256),
                      "execution_protocol": NOMIC_DIRECT_PROTOCOL, "raw_dimensions": 768,
                      "dimensions": 256, "pooling": "mean", "normalization": "slice_l2", "truncate": False},
    }]
    return value


class ReleaseCandidateTests(unittest.TestCase):
    def assert_held(self, result, state="awaiting_native_receipt"):
        self.assertEqual(result.state, state)
        self.assertIs(result.runnable, False)
        self.assertIs(result.promotion_allowed, False)

    def test_explicit_cuda_pairs_and_one_copy_target(self):
        for gemma in (False, True):
            with self.subTest(gemma=gemma):
                value = text_doc(gemma)
                result = select(value)
                self.assertEqual([m.sha256 for m in result.members],
                                 [GEMMA, GEMMA_DRAFT] if gemma else [QWEN, QWEN_DRAFT])
                self.assertEqual(result.preset.speculation, "draft-mtp" if gemma else "draft-dflash2")
                self.assert_held(result)
                for preset, hardware in (("cuda-target-only", HW), ("cpu", OTHER_HW)):
                    selected = select(value, preset=preset, hardware=hardware)
                    self.assertEqual(selected.members, result.members[:1])
                    self.assert_held(selected)
                with self.assertRaises(BundleError):
                    select(value, hardware=OTHER_HW)
                with self.assertRaises(BundleError):
                    select(value, preset="unknown")

    def test_nomic_scope_and_non_cuda_metadata_not_direct_owner(self):
        value = nomic_doc()
        self.assertEqual(select(value).members[0].sha256, NOMIC)
        self.assert_held(select(value))
        for accelerator in ("cpu", "sycl", "vulkan"):
            other = deepcopy(value)
            other["presets"][0]["runtime"] = runtime(accelerator)
            with self.assertRaises(BundleError):
                load(other)
            other["presets"][0]["embedding"]["execution_protocol"] = None
            self.assert_held(select(other))
        doc = deepcopy(value)
        doc["presets"][0]["scope"]["purpose"] = "embedding_retrieval.document.v1"
        self.assert_held(select(doc))

    def test_digest_and_strict_schema(self):
        raw, sha = encoded(text_doc())
        with self.assertRaises(BundleError):
            load_release_candidate(raw + b" ", expected_sha256=sha)
        with self.assertRaises(BundleError):
            load_release_candidate(raw + b" ", expected_sha256=hashlib.sha256(raw+b" ").hexdigest())
        duplicate = raw.replace(b'"release":"fixture-v2"', b'"release":"a","release":"fixture-v2"')
        with self.assertRaises(BundleError):
            load_release_candidate(duplicate, expected_sha256=hashlib.sha256(duplicate).hexdigest())
        with self.assertRaises(BundleError):
            load_model_release_bundle(raw, expected_sha256=sha)
        value = text_doc()
        value["schema"] = "hub-model-bundle/1"
        with self.assertRaises(BundleError):
            load(value)

    def test_reference_never_confers_authority_and_is_content_bound(self):
        for base in (text_doc(), text_doc(True), nomic_doc()):
            value = deepcopy(base)
            digest = select(value).preset.preset_sha256
            ref = {"receipt_sha256": "7" * 64, "preset_sha256": digest, "host_fingerprint": "8" * 64}
            value["presets"][0]["native_receipt"] = ref
            result = select(value)
            self.assertEqual(result.preset.preset_sha256, digest)
            self.assert_held(result, "native_receipt_reference_unverified")
            for area, key, replacement in (
                ("preset", "hardware_fingerprint", OTHER_HW),
                ("preset", "route_settings_sha256", "9" * 64),
                ("runtime", "executable_sha256", "9" * 64),
                ("runtime", "revision", "9" * 40),
                ("runtime", "runtime_artifact_sha256", "9" * 64),
                ("scope", "language", "en" if base["presets"][0]["scope"]["language"] == "cs" else "cs"),
                ("target", "sha256", "9" * 64), ("target", "size_bytes", 555),
                ("provenance", "evaluation_sha256", "9" * 64),
            ):
                changed = deepcopy(value)
                owner = {"preset": changed["presets"][0], "runtime": changed["presets"][0]["runtime"],
                         "scope": changed["presets"][0]["scope"], "target": changed["artifacts"][0],
                         "provenance": changed["provenance"]}[area]
                owner[key] = replacement
                with self.subTest(area=area, key=key), self.assertRaises(BundleError):
                    load(changed)
            if len(value["artifacts"]) == 2:
                changed = deepcopy(value)
                changed["artifacts"][1]["sha256"] = "9" * 64
                with self.assertRaises(BundleError):
                    load(changed)

    def test_never_accept_external_ready_or_promotion_flags(self):
        for key in ("ready", "qualified", "runnable", "promotion_allowed", "active", "native_verified"):
            for where in ("top", "preset", "reference"):
                value = text_doc()
                ref = {"receipt_sha256": "7" * 64, "preset_sha256": select(value).preset.preset_sha256,
                       "host_fingerprint": "8" * 64}
                value["presets"][0]["native_receipt"] = ref
                {"top": value, "preset": value["presets"][0], "reference": ref}[where][key] = True
                with self.subTest(key=key, where=where), self.assertRaises(BundleError):
                    load(value)

    def test_bad_member_draft_runtime_and_fallback(self):
        for area, key, replacement in (
            ("target", "filename", "../fixture.gguf"), ("target", "size_bytes", True),
            ("target", "sha256", "fake"), ("target", "revision", "master"),
            ("draft", "sha256", QWEN), ("draft", "filename", "qwen3.5-4b-q4_k_m.GGUF"),
            ("draft", "kind", "model"), ("preset", "draft_filename", None),
            ("preset", "speculation", "none"), ("preset", "speculation", "draft-dspark"),
            ("preset", "fallback_preset_id", "cuda"), ("preset", "fallback_preset_id", "cpu"),
            ("runtime", "backend", "openvino"), ("runtime", "accelerator", "npu"),
            ("runtime", "device_kind", "cpu"), ("runtime", "device", "auto"),
            ("runtime", "executable_sha256", "fake"), ("runtime", "runtime_artifact_sha256", False),
            ("fallback", "role", "general"), ("fallback", "model", "different"),
            ("fallback", "fallback_preset_id", "cuda"), ("fallback_scope", "max_context_tokens", 16384),
        ):
            value = text_doc()
            target, draft = value["artifacts"]
            preset, fallback, _cpu = value["presets"]
            {"target": target, "draft": draft, "preset": preset, "runtime": preset["runtime"],
             "fallback": fallback, "fallback_scope": fallback["scope"]}[area][key] = replacement
            with self.subTest(area=area, key=key), self.assertRaises(BundleError):
                load(value)

    def test_nomic_rejects_mixed_index_contract_and_unqualified_fallback(self):
        for area, key, replacement in (
            ("embedding", "dimensions", 384), ("embedding", "dimensions", True),
            ("embedding", "raw_dimensions", 256), ("embedding", "truncate", True),
            ("embedding", "input_protocol", nomic_input_protocol_id(384)),
            ("embedding", "pooling", "cls"), ("embedding", "normalization", "none"),
            ("embedding", "execution_protocol", "unknown"), ("scope", "max_output_tokens", 1),
            ("scope", "max_context_tokens", 1024), ("scope", "purpose", "file_card"),
            ("scope", "modality", "text"), ("preset", "role", "general"),
            ("preset", "fallback_preset_id", "cuda"), ("preset", "speculation", "draft-mtp"),
            ("preset", "model", "different"), ("target", "filename", "nomic-embed-text-v2-moe.Q4_K_M.gguf"),
            ("provenance", "base_repository", "Fixture/base"),
        ):
            value = nomic_doc()
            preset = value["presets"][0]
            target = value["artifacts"][0]
            if area == "target":
                preset["model_filename"] = replacement
            {"embedding": preset["embedding"], "scope": preset["scope"], "preset": preset,
             "target": target, "provenance": value["provenance"]}[area][key] = replacement
            with self.subTest(area=area, key=key), self.assertRaises(BundleError):
                load(value)


if __name__ == "__main__":
    unittest.main()
