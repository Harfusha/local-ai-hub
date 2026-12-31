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
        for accelerator in ("cpu", "sycl"):
            other = deepcopy(value)
            other["presets"][0]["runtime"] = runtime(accelerator)
            with self.assertRaises(BundleError):
                load(other)
            other["presets"][0]["embedding"]["execution_protocol"] = None
            self.assert_held(select(other))
        doc = deepcopy(value)
        doc["presets"][0]["scope"]["purpose"] = "embedding_retrieval.document.v1"
        self.assert_held(select(doc))

    def test_vulkan_historical_readback_never_produces_a_selection(self):
        value = nomic_doc()
        value["presets"][0]["runtime"] = runtime("vulkan")
        with self.assertRaises(BundleError):
            load(value)
        value["presets"][0]["embedding"]["execution_protocol"] = None
        original = load(value).presets[0]
        self.assertEqual(original.runtime.accelerator, "vulkan")
        # A reference to historical evidence remains content-bound, but cannot
        # confer authority or change the explicit backend selection policy.
        value["presets"][0]["native_receipt"] = {
            "receipt_sha256": "7" * 64, "preset_sha256": original.preset_sha256,
            "host_fingerprint": "8" * 64,
        }
        historical = load(value).presets[0]
        self.assertEqual(historical.preset_sha256, original.preset_sha256)
        self.assertEqual(historical.native_receipt.preset_sha256, original.preset_sha256)
        with self.assertRaisesRegex(BundleError, "^candidate_vulkan_forbidden$"):
            select(value)

        for gemma in (False, True):
            with self.subTest(gemma=gemma):
                historical = text_doc(gemma)
                historical["presets"][1]["runtime"] = runtime("vulkan")
                release = load(historical)
                self.assertEqual(release.presets[1].runtime.accelerator, "vulkan")
                # The primary CUDA preset has an explicit prohibited fallback.
                # Neither that selection nor the fallback itself is deployable.
                for preset in ("cuda", "cuda-target-only"):
                    with self.assertRaisesRegex(BundleError, "^candidate_vulkan_forbidden$"):
                        select(historical, preset=preset)
                # The existing unrelated CPU candidate retains its own digest,
                # shared target identity and candidate-only semantics.
                cpu = select(historical, preset="cpu", hardware=OTHER_HW)
                before = select(text_doc(gemma), preset="cpu", hardware=OTHER_HW)
                self.assertEqual(cpu.preset, before.preset)
                self.assertEqual(cpu.members, before.members)
                self.assert_held(cpu)

                # Valid CUDA without the prohibited fallback remains a
                # candidate under the exact existing target/draft contract.
                historical["presets"][0]["fallback_preset_id"] = None
                self.assert_held(select(historical))

    def test_direct_nomic_release_reuses_stock_artifact_or_denies_selection(self):
        value = nomic_doc()
        cpu = deepcopy(value["presets"][0])
        cpu.update(preset_id="cpu", hardware_fingerprint=OTHER_HW, runtime=runtime("cpu"))
        cpu["embedding"]["execution_protocol"] = None
        value["presets"].append(cpu)
        self.assertEqual(select(value).members, select(value, preset="cpu", hardware=OTHER_HW).members)
        for key, wrong in (("sha256", "9" * 64), ("filename", "nomic-embed-text-v2-moe-other.Q5_K_M.gguf")):
            changed = deepcopy(value)
            changed["artifacts"][0][key] = wrong
            if key == "filename":
                for p in changed["presets"]:
                    p["model_filename"] = wrong
            # Readable historical metadata, not a selectable fixed owner.
            load(changed)
            for preset, hardware in (("cuda", HW), ("cpu", OTHER_HW)):
                with self.assertRaisesRegex(BundleError, "^candidate_nomic_stock_artifact_mismatch$"):
                    select(changed, preset=preset, hardware=hardware)
            # A different future Nomic export is still a metadata candidate
            # if it does not claim the exact stock direct protocol.
            changed["presets"][0]["embedding"]["execution_protocol"] = None
            self.assert_held(select(changed))

    def test_named_stock_preprocessing_pair_uses_exact_existing_artifacts(self):
        from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters

        for model in ("qwen3.5:4b-q4_K_M", "gemma4:e2b-it-qat-q4_0"):
            with self.subTest(model=model):
                value = text_doc(model.startswith("gemma"))
                expected = short_speculation_parameters(model)
                target, draft = value["artifacts"]
                target["filename"] = expected["model_filename"]
                draft["filename"] = expected["spec_draft_model_filename"]
                for p in value["presets"]:
                    p.update(model=model, model_filename=target["filename"])
                    if p["draft_filename"] is not None:
                        p["draft_filename"] = draft["filename"]
                self.assertEqual(tuple(m.sha256 for m in select(value).members),
                                 (expected["model_sha256"], expected["spec_draft_model_sha256"]))
                self.assert_held(select(value))
                target_only = select(value, preset="cuda-target-only")
                if model.startswith("qwen3.5:4b"):
                    with self.assertRaisesRegex(BundleError, "^candidate_qwen4b_discrete_cuda_required$"):
                        select(value, preset="cpu", hardware=OTHER_HW)
                else:
                    self.assertEqual(target_only.members,
                                     select(value, preset="cpu", hardware=OTHER_HW).members)
                for key, wrong in (("sha256", "9" * 64), ("filename", "other-target.gguf")):
                    changed = deepcopy(value)
                    changed["artifacts"][0][key] = wrong
                    if key == "filename":
                        for p in changed["presets"]:
                            p["model_filename"] = wrong
                    load(changed)
                    for preset, hardware in (("cuda", HW), ("cuda-target-only", HW), ("cpu", OTHER_HW)):
                        with self.assertRaisesRegex(BundleError, "^candidate_stock_target_mismatch$"):
                            select(changed, preset=preset, hardware=hardware)
                for key, wrong in (("sha256", "9" * 64), ("filename", "other-draft.gguf")):
                    changed = deepcopy(value)
                    changed["artifacts"][1][key] = wrong
                    if key == "filename":
                        changed["presets"][0]["draft_filename"] = wrong
                    load(changed)
                    with self.assertRaisesRegex(BundleError, "^candidate_stock_draft_mismatch$"):
                        select(changed)
                    self.assert_held(select(changed, preset="cuda-target-only"))
                changed = deepcopy(value)
                changed["presets"][0]["speculation"] = (
                    "draft-dflash2" if model.startswith("gemma") else "draft-mtp")
                load(changed)
                with self.assertRaisesRegex(BundleError, "^candidate_stock_draft_mismatch$"):
                    select(changed)
                # Independent future trained logical models may still refer to
                # their own different candidate bytes. No stock pin is imposed.
                for p in changed["presets"]:
                    p["model"] = "fixture:new-trained-model"
                self.assert_held(select(changed))

    def test_named_stock_qwen4b_selection_requires_discrete_cuda_including_fallback(self):
        from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters

        value = text_doc()
        model = "qwen3.5:4b-q4_K_M"
        expected = short_speculation_parameters(model)
        value["artifacts"][0]["filename"] = expected["model_filename"]
        value["artifacts"][1]["filename"] = expected["spec_draft_model_filename"]
        for p in value["presets"]:
            p.update(model=model, model_filename=expected["model_filename"])
            if p["draft_filename"] is not None:
                p["draft_filename"] = expected["spec_draft_model_filename"]
        self.assert_held(select(value))
        self.assert_held(select(value, preset="cuda-target-only"))

        for accelerator, kind in (("cpu", "cpu"), ("sycl", "unified"), ("sycl", "gpu")):
            with self.subTest(accelerator=accelerator, device_kind=kind):
                changed = deepcopy(value)
                alternate = {**runtime(accelerator), "device_kind": kind}
                changed["presets"][2]["runtime"] = alternate
                historical = load(changed)
                self.assertEqual(historical.presets[2].runtime.device_kind, kind)
                with self.assertRaisesRegex(BundleError, "^candidate_qwen4b_discrete_cuda_required$"):
                    select(changed, preset="cpu", hardware=OTHER_HW)

                # Explicit same-hardware target-only fallback is not a way
                # around the stock route's device contract.
                changed["presets"][1]["runtime"] = alternate
                self.assertEqual(load(changed).presets[1].runtime.accelerator, accelerator)
                for preset in ("cuda", "cuda-target-only"):
                    with self.assertRaisesRegex(BundleError, "^candidate_qwen4b_discrete_cuda_required$"):
                        select(changed, preset=preset)
                changed["presets"][0]["fallback_preset_id"] = None
                self.assert_held(select(changed))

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


class ReleaseCandidateDeclarationTests(unittest.TestCase):
    @staticmethod
    def fixture(model, profile="short-q4"):
        from local_ai_hub.model_capability_matrix import current_hardware_fingerprint
        from local_ai_hub.model_release_bundle import managed_route_settings_digest
        from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME

        hardware = {"platform": "win32", "arch": "amd64",
                    "ram": {"total_gb": 32}, "cpu": {"name": "fictional CPU"},
                    "gpus": [{"vendor": "nvidia", "name": "fictional GPU", "vram_mb": 16384,
                              "integrated": False, "shared_memory": False}]}
        url = "http://127.0.0.1:12438"
        if model == NOMIC_V2_MOE_MODEL:
            value = nomic_doc()
            route = {"embedding": True, "model_filename": NOMIC_Q5_FILENAME, "model_sha256": NOMIC,
                     "model_dir": "fictional-local-dir", "url": url, "served_model": "nomic-fixture",
                     "context_length": 512, "batch_size": 512, "ubatch_size": 512, "parallel": 1,
                     "fit": "off", "cache_type_k": "f16", "cache_type_v": "f16",
                     "flash_attention": "on", "gpu_layers": 99, "threads": 2, "threads_batch": 2}
            config = {"models": {"embedding": model, "embedding_backend": "llama_cpp",
                                 "embedding_device": "cuda:0", "embedding_url": url,
                                 "embedding_digest": NOMIC, "embedding_normalized": True,
                                 "embedding_dimension": 256, "embedding_input_protocol": nomic_input_protocol_id(256)},
                      "cpu_retrieval": {"embedding_max_seq_length": 512, "embedding_batch_size": 64}}
        else:
            route = {**short_speculation_parameters(model, profile=profile), "model_dir": "fictional-local-dir",
                     "url": url, "served_model": "preprocess-fixture"}
            value = text_doc(model.startswith("gemma"))
            value["artifacts"][1]["filename"] = route["spec_draft_model_filename"]
            value["presets"] = [value["presets"][0]]
            value["presets"][0].update(draft_filename=route["spec_draft_model_filename"], fallback_preset_id=None)
            value["presets"][0]["scope"].update(max_input_tokens=route["context_length"]-512,
                                                max_context_tokens=route["context_length"])
            config = {"preprocessing": {"model": model}, "background_gpu": {"prompt_cache_mib": 512}}
        config.update(_hardware=hardware, llama_cpp={"mode": "on", "backend": "cuda",
                      "lazy_load_models": True, "managed_with_ollama": False, "fallback_to_ollama": False,
                      "allow_cpu_fallback": False, "managed_model_logicals": [model], "models": {model: route}})
        value["presets"][0].update(model=model, hardware_fingerprint=current_hardware_fingerprint(config),
                                    route_settings_sha256=managed_route_settings_digest(route))
        return value, config, route

    @staticmethod
    def inspect(value, config, *, artifact=None):
        from local_ai_hub.model_release_candidates import inspect_configured_release_candidate
        raw, sha = encoded(value)
        return inspect_configured_release_candidate(raw, expected_sha256=sha, preset_id="cuda",
                                                    proposed_config=config, expected_runtime_artifact_sha256=artifact)

    @staticmethod
    def repin(value, config, route):
        from local_ai_hub.model_capability_matrix import current_hardware_fingerprint
        from local_ai_hub.model_release_bundle import managed_route_settings_digest
        value["presets"][0].update(hardware_fingerprint=current_hardware_fingerprint(config),
                                    route_settings_sha256=managed_route_settings_digest(route))

    def test_configured_cuda_declaration_requires_compatible_hardware(self):
        for model in ("qwen3.5:4b-q4_K_M", NOMIC_V2_MOE_MODEL):
            for mutate in ("linux", "arm64", "missing_platform", "missing_arch",
                           "vendor_substring", "zero_vram", "negative_vram", "string_vram",
                           "bool_vram", "empty_name", "integrated_string", "shared_integer",
                           "shared_null", "unknown_flags", "contradictory_backend"):
                value, config, route = self.fixture(model)
                hardware = config["_hardware"]
                gpu = hardware["gpus"][0]
                if mutate == "linux": hardware["platform"] = "linux"
                elif mutate == "arm64": hardware["arch"] = "arm64"
                elif mutate == "missing_platform": hardware.pop("platform")
                elif mutate == "missing_arch": hardware.pop("arch")
                elif mutate == "vendor_substring": gpu["vendor"] = "not nvidia"
                elif mutate == "zero_vram": gpu["vram_mb"] = 0
                elif mutate == "negative_vram": gpu["vram_mb"] = -1
                elif mutate == "string_vram": gpu["vram_mb"] = "16384"
                elif mutate == "bool_vram": gpu["vram_mb"] = True
                elif mutate == "empty_name": gpu["name"] = ""
                elif mutate == "integrated_string": gpu["integrated"] = "true"
                elif mutate == "shared_integer": gpu["shared_memory"] = 1
                elif mutate == "shared_null": gpu["shared_memory"] = None
                elif mutate == "unknown_flags":
                    gpu.pop("integrated")
                    gpu.pop("shared_memory")
                elif mutate == "contradictory_backend": gpu["backend"] = "cpu"
                self.repin(value, config, route)
                # The immutable historical/generic metadata is still readable
                # and selectable only as non-runnable provisioning metadata.
                self.assert_held_metadata(value)
                with self.subTest(model=model, mutate=mutate):
                    with self.assertRaisesRegex(BundleError, "^candidate_config_cuda_device_mismatch$"):
                        self.inspect(value, config)

    def test_configured_cuda_declaration_accepts_canonical_producer_shapes(self):
        for model in ("qwen3.5:4b-q4_K_M", NOMIC_V2_MOE_MODEL):
            for producer in ("nvidia-smi", "windows", "explicit"):
                value, config, route = self.fixture(model)
                gpu = config["_hardware"]["gpus"][0]
                if producer == "nvidia-smi":
                    gpu.update(backend="cuda", driver="fictional", compute_cap=12.0, has_fp4=True)
                    gpu.pop("integrated")
                    gpu.pop("shared_memory")
                elif producer == "windows":
                    gpu.update(backend="windows", driver_version="1.2.3.4")
                self.repin(value, config, route)
                with self.subTest(model=model, producer=producer):
                    result = self.inspect(value, config)
                    self.assertIs(result.runnable, False)
                    self.assertIs(result.promotion_allowed, False)

    def test_exact_named_and_dedicated_nomic_proposals_remain_held(self):
        for model in ("qwen3.5:4b-q4_K_M", "gemma4:e2b-it-qat-q4_0", NOMIC_V2_MOE_MODEL):
            profiles = ("short-q4", "short-f16", "long-q4") if model != NOMIC_V2_MOE_MODEL else ("short-q4",)
            for profile in profiles:
                with self.subTest(model=model, profile=profile):
                    value, config, route = self.fixture(model, profile)
                    before = deepcopy((value, config))
                    out = self.inspect(value, config)
                    self.assertEqual((value, config), before)
                    self.assertIs(out.runnable, False)
                    self.assertIs(out.promotion_allowed, False)
                    self.assertIs(out.runtime_artifact_reference_matched, False)
                    self.assertEqual(out.candidate_state, "awaiting_native_receipt")
                    self.assertEqual(out.model, model)
                    self.assertEqual(out.route_settings_sha256, value["presets"][0]["route_settings_sha256"])
                    if model == NOMIC_V2_MOE_MODEL:
                        self.assertEqual(out.state, "nomic_native_runtime_candidate_only")
                        self.assertIsNone(out.paired_settings_sha256)
                    else:
                        self.assertEqual(out.state, "named_preprocessing_public_activation_hold")
                        self.assertEqual(len(out.paired_settings_sha256), 64)
                        from local_ai_hub.config import ConfigError, require_public_preprocessing_profile_available
                        with self.assertRaises(ConfigError):require_public_preprocessing_profile_available(config)

    def test_valid_metadata_does_not_bind_drifted_route_or_assets(self):
        model = "qwen3.5:4b-q4_K_M"
        for mutate in ("target", "draft", "profile", "context", "scope", "digest", "runtime_revision", "runtime_exe",
                       "role_model", "other_selected", "fallback", "no_gpu", "bad_alias", "remote_url", "extra_override", "global_parallel"):
            value, config, route = self.fixture(model)
            preset = value["presets"][0]
            if mutate == "target":
                value["artifacts"][0]["sha256"] = route["model_sha256"] = "9" * 64
            elif mutate == "draft":
                value["artifacts"][1]["filename"] = preset["draft_filename"] = route["spec_draft_model_filename"] = "wrong-draft.gguf"
            elif mutate == "profile":
                route["preprocessing_speculative_profile"] = "short-f16"
            elif mutate == "context":
                route["context_length"] = 8192
            elif mutate == "scope":
                preset["scope"]["max_context_tokens"] = 8192
            elif mutate == "runtime_revision":
                preset["runtime"]["revision"] = "9" * 40
            elif mutate == "runtime_exe":
                preset["runtime"]["executable_sha256"] = "9" * 64
            elif mutate == "role_model":
                config["preprocessing"]["model"] = "different"
            elif mutate == "other_selected":
                config["llama_cpp"]["managed_model_logicals"].append("different")
            elif mutate == "fallback":
                config["llama_cpp"]["fallback_to_ollama"] = True
            elif mutate == "no_gpu":
                config["_hardware"]["gpus"] = []
            elif mutate == "bad_alias":
                route["served_model"] = "not valid alias"
            elif mutate == "remote_url":
                route["url"] = "https://example.invalid"
            elif mutate == "extra_override":
                route["no_host"] = True
            elif mutate == "global_parallel":
                config["llama_cpp"]["parallel"] = 2
            self.repin(value, config, route)
            if mutate == "digest":
                preset["route_settings_sha256"] = "9" * 64
            with self.subTest(mutate=mutate):
                # Stock target and draft provenance are now checked by the
                # selection boundary itself, before config inspection.
                if mutate == "target":
                    with self.assertRaisesRegex(BundleError, "^candidate_stock_target_mismatch$"):
                        self.assert_held_metadata(value)
                elif mutate == "draft":
                    with self.assertRaisesRegex(BundleError, "^candidate_stock_draft_mismatch$"):
                        self.assert_held_metadata(value)
                else:
                    self.assert_held_metadata(value)
                with self.assertRaises(BundleError):
                    self.inspect(value, config)

    def assert_held_metadata(self, value):
        raw, sha = encoded(value)
        candidate = select_release_candidate(raw, expected_sha256=sha, preset_id="cuda",
                    hardware_fingerprint=value["presets"][0]["hardware_fingerprint"])
        self.assertIs(candidate.runnable, False)

    def test_nomic_per_role_binding_and_float_owner(self):
        value, config, route = self.fixture(NOMIC_V2_MOE_MODEL)
        value["presets"][0]["scope"]["purpose"] = "embedding_retrieval.document.v1"
        self.assertEqual(self.inspect(value, config).state, "nomic_native_runtime_candidate_only")
        for mutate in ("backend", "device", "dimension", "protocol", "batch", "model", "artifact", "execution",
                       "flash", "threads", "layers", "other_owner", "base64", "sidecar", "hardware"):
            value, config, route = self.fixture(NOMIC_V2_MOE_MODEL)
            models = config["models"]; preset = value["presets"][0]
            if mutate == "backend":models["embedding_backend"] = "gguf"
            elif mutate == "device":models["embedding_device"] = "cpu"
            elif mutate == "dimension":models["embedding_dimension"] = 768
            elif mutate == "protocol":models["embedding_input_protocol"] = "old-protocol"
            elif mutate == "batch":config["cpu_retrieval"]["embedding_batch_size"] = 128
            elif mutate == "model":models["embedding"] = "different"
            elif mutate == "artifact":value["artifacts"][0]["sha256"] = route["model_sha256"] = models["embedding_digest"] = "9" * 64
            elif mutate == "execution":preset["embedding"]["execution_protocol"] = None
            elif mutate == "flash":route["flash_attention"] = "off"
            elif mutate == "threads":route["threads"] = 4
            elif mutate == "layers":route["gpu_layers"] = False
            elif mutate == "other_owner":config["_preprocessing_cuda"] = {}
            elif mutate == "base64":route["nomic_candidate_encoding_format"] = "base64"
            elif mutate == "sidecar":route["spec_draft_model_filename"] = "wrong.gguf"
            elif mutate == "hardware":config["_hardware"]["gpus"][0]["integrated"] = True
            self.repin(value, config, route)
            with self.subTest(mutate=mutate):
                if mutate == "artifact":
                    with self.assertRaisesRegex(BundleError, "^candidate_nomic_stock_artifact_mismatch$"):
                        self.assert_held_metadata(value)
                else:
                    self.assert_held_metadata(value)
                with self.assertRaises(BundleError):
                    self.inspect(value, config)

    def test_runtime_reference_only_and_paired_cache_separate(self):
        value, config, route = self.fixture("gemma4:e2b-it-qat-q4_0")
        before = self.inspect(value, config)
        config["background_gpu"]["prompt_cache_mib"] = 0
        changed = self.inspect(value, config)
        self.assertEqual(before.route_settings_sha256, changed.route_settings_sha256)
        self.assertNotEqual(before.paired_settings_sha256, changed.paired_settings_sha256)
        for invalid in (False, None, -1, 8193):
            config["background_gpu"]["prompt_cache_mib"] = invalid
            with self.assertRaises(BundleError):self.inspect(value, config)
        config["background_gpu"]["prompt_cache_mib"] = 512
        value["presets"][0]["runtime"]["runtime_artifact_sha256"] = "9" * 64
        with self.assertRaises(BundleError):self.inspect(value, config)
        with self.assertRaises(BundleError):self.inspect(value, config, artifact="8" * 64)
        out = self.inspect(value, config, artifact="9" * 64)
        self.assertIs(out.runtime_artifact_reference_matched, True)
        self.assertIs(out.runnable, False)
        value["presets"][0]["native_receipt"] = {"receipt_sha256": "1" * 64,
            "preset_sha256": out.preset_sha256, "host_fingerprint": "2" * 64}
        ref = self.inspect(value, config, artifact="9" * 64)
        self.assertEqual(ref.candidate_state, "native_receipt_reference_unverified")
        self.assertIs(ref.promotion_allowed, False)


if __name__ == "__main__":
    unittest.main()
