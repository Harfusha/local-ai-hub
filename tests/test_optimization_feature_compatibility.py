from dataclasses import replace
import unittest

from local_ai_hub.optimization_feature_compatibility import (
    Architecture, Backend, BackendFeatureEvidence, ExecutionScope, Feature,
    FeatureSetting, ModelFamily, ModelFeatureEvidence, Observation, Role,
    recommend_feature,
)
from local_ai_hub.preprocessing_speculative_presets import (
    RUNNER_CAPABILITY, RUNNER_SHA256, short_speculation_parameters,
)


def test_option_compatibility_requires_applicable_role_architecture_and_backend():
    from local_ai_hub.optimization_feature_compatibility import option_compatibility_reason

    candidate = {"backend_id": "llama_cpp:build:cuda", "architecture": "hybrid-moe",
                 "recipe": {"spec_type": "draft-dflash2", "spec_draft_model_sha256": "a" * 64}}
    assert option_compatibility_reason(candidate, {"moe_cache_mib": 1024}, "preprocessing") is None
    assert option_compatibility_reason(candidate, {"cache_type_k": "q8_0"}, "embedding") == "model_role_incompatible"
    assert option_compatibility_reason(candidate, {"spec_type": "draft-dflash2"}, "preprocessing") is None
    assert option_compatibility_reason(candidate, {"spec_type": "draft-dflash2"}, "vision") == "model_role_incompatible"
    assert option_compatibility_reason({**candidate, "recipe": {}}, {"spec_type": "draft-mtp"}, "text") == "speculation_pair_not_declared"
    assert option_compatibility_reason({**candidate, "architecture": None}, {"moe_prefetch": True}, "text") == "model_architecture_unreported"
    assert option_compatibility_reason({**candidate, "architecture": "dense"}, {"moe_prefetch": True}, "text") == "model_architecture_incompatible"
    assert option_compatibility_reason({**candidate, "backend_id": "llama_cpp:build:cpu"}, {"moe_prefetch": True}, "text") == "backend_feature_incompatible"


def setting(feature, value):
    return FeatureSetting(feature, value)


def scope(backend=Backend.LLAMA_OPENVINO_ARC, model_digest="a" * 64):
    devices = {
        Backend.LLAMA_CPU: "none", Backend.LLAMA_CUDA: "CUDA0",
        Backend.LLAMA_SYCL: "SYCL0", Backend.LLAMA_OPENVINO_ARC: "OPENVINO1",
        Backend.LLAMA_OPENVINO_NPU: "NPU.0", Backend.BASALT_CUDA: "CUDA0",
        Backend.UNKNOWN: "unknown",
    }
    return ExecutionScope({
        "model_digest": model_digest, "provider": backend.value,
        "quantization": "known-format", "tokenizer_digest": "b" * 64,
        "template_digest": "c" * 64, "prompt_contract": "fixture-prompt",
        "recipe_version": "fixture-recipe", "stop_contract": "fixture-stop",
        "execution_settings_hash": "d" * 64,
    }, backend, devices[backend], "e" * 64, "f" * 64, "fixture-native-revision",
        "1" * 64, "2" * 64)


def model(s, request, *, family=ModelFamily.GEMMA4, architecture=Architecture.DENSE, role=Role.PREPROCESS):
    return ModelFeatureEvidence(s.execution["model_digest"], "fixture-logical", family, architecture, role, (request,))


def observed(s, request, flags=()):
    return BackendFeatureEvidence(s, Observation.VERIFIED_NATIVE, frozenset(flags), (request,))


def pair_fixture(backend=Backend.LLAMA_OPENVINO_ARC, logical="gemma4:e2b-it-qat-q4_0"):
    pair = short_speculation_parameters(logical)
    s = scope(backend, pair["model_sha256"])
    family = ModelFamily.GEMMA4 if logical.startswith("gemma4") else ModelFamily.QWEN35
    if backend == Backend.LLAMA_CUDA:
        s = replace(s, runner_sha256=RUNNER_SHA256)
    req = setting(Feature.SPECULATION, pair["spec_type"])
    m = replace(model(s, req, family=family), logical_model=logical,
                draft_artifact_sha256=pair["spec_draft_model_sha256"])
    flags = {"--spec-type", "spec-type:" + pair["spec_type"], "--model-draft", "--spec-draft-n-max"}
    if backend == Backend.LLAMA_CUDA:
        flags.add(RUNNER_CAPABILITY)
    return s, m, observed(s, req, flags), {Feature.SPECULATION: "none"}, req


class OptimizationCompatibilityTests(unittest.TestCase):
    def assert_blocked(self, reason, *args):
        result = recommend_feature(*args)
        self.assertEqual(result.reason, reason)
        self.assertFalse(result.eligible_for_matched_experiment)
        self.assertFalse(result.runnable)
        self.assertFalse(result.promotion_allowed)
        return result

    def assert_eligible(self, *args, fresh=False):
        result = recommend_feature(*args)
        self.assertTrue(result.eligible_for_matched_experiment, result.reason)
        self.assertEqual(result.requires_fresh_compiled_cache, fresh)
        self.assertFalse(result.runnable)
        self.assertFalse(result.promotion_allowed)

    def test_exact_gemma_mtp_is_only_candidate(self):
        args = pair_fixture()
        self.assert_eligible(*args, fresh=True)
        s, m, o, b, q = args
        for obs in (Observation.PINNED_MINIMUM, Observation.UNKNOWN):
            self.assert_blocked("native_feature_declaration_unknown", s, m, replace(o, observation=obs), b, q)
        missing = replace(o, flags=o.flags - {"spec-type:draft-mtp"})
        result = self.assert_blocked("native_required_flags_missing", s, m, missing, b, q)
        self.assertEqual(result.missing_flags, ("spec-type:draft-mtp",))
        self.assert_blocked("backend_feature_value_not_declared", s, m, replace(o, declared_values=()), b, q)
        self.assert_blocked("model_feature_value_not_declared", s, replace(m, declared_values=()), o, b, q)
        self.assert_blocked("speculation_pair_identity_mismatch", s, replace(m, draft_artifact_sha256="7"*64), o, b, q)
        self.assert_blocked("speculation_pair_identity_mismatch", s, replace(m, draft_artifact_sha256=None), o, b, q)
        self.assert_blocked("speculation_pair_not_declared", s, replace(m, logical_model="unknown-name"), o, b, q)
        self.assert_blocked("model_role_incompatible", s, replace(m, role=Role.VISION), o, b, q)

    def test_dflash2_requires_exact_pair_and_cuda_runner(self):
        logical = "qwen3.5:4b-q4_K_M"
        s, m, o, b, q = pair_fixture(Backend.LLAMA_CUDA, logical)
        self.assert_eligible(s, m, o, b, q)
        self.assert_blocked("native_required_flags_missing", s, m, replace(o, flags=o.flags - {RUNNER_CAPABILITY}), b, q)
        stale = replace(s, runner_sha256="9"*64)
        self.assert_blocked("pinned_speculation_runner_identity_mismatch", stale, m, replace(o, scope=stale), b, q)
        self.assert_blocked("backend_feature_incompatible", *pair_fixture(Backend.LLAMA_SYCL, logical))
        old = setting(Feature.SPECULATION, "draft-dflash")
        self.assert_blocked("speculation_pair_not_declared", s, replace(m, declared_values=(old,)),
                            observed(s, old, {"--spec-type", "spec-type:draft-dflash"}), b, old)

    def test_every_scope_identity_axis_must_match(self):
        s, m, o, b, q = pair_fixture()
        variations = {
            "host_fingerprint": "0"*64, "device_fingerprint": "0"*64,
            "runtime_revision": "new-version", "runner_sha256": "0"*64,
            "runtime_artifact_sha256": "0"*64, "device": "OPENVINO2",
            "backend": Backend.LLAMA_CPU,
        }
        for field, altered in variations.items():
            with self.subTest(field=field):
                self.assert_blocked("execution_identity_unknown_or_changed", s, m, replace(o, scope=replace(s, **{field: altered})), b, q)
        for field in s.execution:
            with self.subTest(field=field):
                changed = dict(s.execution, **{field: "3"*64})
                self.assert_blocked("execution_identity_unknown_or_changed", s, m, replace(o, scope=replace(s, execution=changed)), b, q)
        empty = replace(s, execution={})
        self.assert_blocked("execution_identity_unknown_or_changed", empty, m, replace(o, scope=empty), b, q)
        unknown = replace(s, backend=Backend.UNKNOWN)
        self.assert_blocked("execution_identity_unknown_or_changed", unknown, m, replace(o, scope=unknown), b, q)
        alias = replace(s, device="AUTO")
        self.assert_blocked("execution_identity_unknown_or_changed", alias, m, replace(o, scope=alias), b, q)
        bad = replace(s, device_fingerprint="")
        self.assert_blocked("execution_identity_unknown_or_changed", bad, m, replace(o, scope=bad), b, q)
        self.assert_blocked("model_family_or_identity_unknown", s, replace(m, model_digest="3"*64), o, b, q)
        self.assert_blocked("model_family_or_identity_unknown", s, replace(m, family=ModelFamily.UNKNOWN), o, b, q)
        self.assert_blocked("model_family_or_identity_unknown", s, replace(m, architecture=Architecture.UNKNOWN), o, b, q)

    def test_vulkan_explicitly_forbidden_and_no_auto_device_guess(self):
        s, m, o, b, q = pair_fixture()
        for bad in (replace(s, backend="custom-vUlKaN"), replace(s, device="Vulkan0"),
                    replace(s, execution=dict(s.execution, provider="llama.cpp-vulkan"))):
            self.assert_blocked("vulkan_forbidden", bad, m, o, b, q)
            self.assert_blocked("vulkan_forbidden", s, m, replace(o, scope=bad), b, q)

    def test_kv_and_flash_attention_cross_grade(self):
        s = scope()
        q = setting(Feature.KV_V, "q4_0")
        m, o = model(s, q), observed(s, q, {"--cache-type-v"})
        b = {Feature.KV_V: "f16", Feature.FLASH_ATTENTION: "on"}
        self.assert_eligible(s, m, o, b, q, fresh=True)
        for fa in ("off", "auto", None):
            self.assert_blocked("quantized_v_requires_confirmed_flash_attention", s, m, o,
                                dict(b, **{Feature.FLASH_ATTENTION: fa}), q)
        self.assert_blocked("backend_feature_value_not_declared", s, m, replace(o, declared_values=()), b, q)
        k = setting(Feature.KV_K, "q4_1")
        self.assert_eligible(s, model(s, k), observed(s, k, {"--cache-type-k"}), {Feature.KV_K: "f16"}, k, fresh=True)
        fa = setting(Feature.FLASH_ATTENTION, "off")
        self.assert_blocked("flash_attention_off_requires_f16_v", s, model(s, fa), observed(s, fa, {"--flash-attn"}),
                            {Feature.FLASH_ATTENTION: "on", Feature.KV_V: "q4_0"}, fa)
        self.assert_eligible(s, model(s, fa), observed(s, fa, {"--flash-attn"}),
                             {Feature.FLASH_ATTENTION: "on", Feature.KV_V: "f16"}, fa, fresh=True)
        auto = setting(Feature.FLASH_ATTENTION, "auto")
        self.assert_blocked("ambiguous_native_value", s, model(s, auto), observed(s, auto, {"--flash-attn"}),
                            {Feature.FLASH_ATTENTION: "on"}, auto)

    def test_prompt_cache_and_strict_values(self):
        s = scope(Backend.LLAMA_CPU)
        q = setting(Feature.PROMPT_CACHE, 128)
        m, o = model(s, q), observed(s, q, {"--cache-ram"})
        self.assert_eligible(s, m, o, {Feature.PROMPT_CACHE: 512}, q)
        self.assert_blocked("already_current_setting", s, m, o, {Feature.PROMPT_CACHE: 128}, q)
        self.assert_blocked("baseline_setting_unknown", s, m, o, {}, q)
        self.assert_blocked("native_flag_declaration_unknown", s, m, replace(o, flags={"--cache-ram"}), {Feature.PROMPT_CACHE: 512}, q)
        for value in (True, -1, 8193, "128", 128.0):
            self.assert_blocked("invalid_requested_feature_value", s, m, o, {Feature.PROMPT_CACHE: 512}, setting(Feature.PROMPT_CACHE, value))
        self.assert_blocked("model_feature_value_not_declared", s, replace(m, declared_values=(q, setting(Feature.PROMPT_CACHE, True))),
                            o, {Feature.PROMPT_CACHE: 512}, q)

    def test_moe_cache_requires_moe_cuda_and_exact_capability(self):
        s = scope(Backend.LLAMA_CUDA)
        for feature, flag in ((Feature.MOE_GPU_CACHE, "--moe-cache-mib"),
                              (Feature.MOE_RAM_CACHE, "env:LLAMA_MOE_RAM_CACHE_MIB")):
            q = setting(feature, 1024)
            m = model(s, q, architecture=Architecture.MOE, family=ModelFamily.MINICPM5)
            o = observed(s, q, {flag})
            self.assert_eligible(s, m, o, {feature: 0}, q)
            self.assert_blocked("model_architecture_incompatible", s, replace(m, architecture=Architecture.DENSE), o, {feature: 0}, q)
            alt = scope(Backend.LLAMA_CPU)
            self.assert_blocked("backend_feature_incompatible", alt, m, observed(alt, q, {flag}), {feature: 0}, q)
            self.assert_blocked("native_required_flags_missing", s, m, replace(o, flags=frozenset()), {feature: 0}, q)
        prefetch = setting(Feature.MOE_PREFETCH, True)
        self.assert_blocked("feature_mapping_not_declared", s, model(s, prefetch, architecture=Architecture.MOE),
                            observed(s, prefetch, {"--expert-prefetch"}), {Feature.MOE_PREFETCH: False}, prefetch)
        precision = setting(Feature.PRECISION, "nvfp4")
        self.assert_blocked("feature_mapping_not_declared", s, model(s, precision),
                            observed(s, precision, {"--precision"}), {Feature.PRECISION: "f16"}, precision)

    def test_openvino_quantization_axes_are_separate_and_require_actual_property(self):
        s = scope(Backend.LLAMA_OPENVINO_NPU)
        for feature, prop in ((Feature.NPU_COMPILER_DQ, "NPU_COMPILER_DYNAMIC_QUANTIZATION"),
                              (Feature.NPU_PLUGIN_DQ, "NPUW_DQ")):
            q = setting(feature, "NO")
            flags = {"env:GGML_OPENVINO_NPU_CONFIG", "openvino-property:" + prop}
            m, o = model(s, q), observed(s, q, flags)
            self.assert_eligible(s, m, o, {feature: "YES"}, q, fresh=True)
            self.assert_blocked("native_required_flags_missing", s, m, replace(o, flags=frozenset({"env:GGML_OPENVINO_NPU_CONFIG"})), {feature: "YES"}, q)
            arc = scope()
            self.assert_blocked("backend_feature_incompatible", arc, model(arc, q), observed(arc, q, flags), {feature: "YES"}, q)

    def test_embedding_generation_features_and_unknown_other_backends_blocked(self):
        s = scope(Backend.LLAMA_CPU)
        for q in (setting(Feature.SPECULATION, "draft-mtp"), setting(Feature.KV_K, "q4_0"), setting(Feature.PROMPT_CACHE, 128)):
            m = model(s, q, family=ModelFamily.NOMIC_V2_MOE, architecture=Architecture.MOE, role=Role.EMBEDDING)
            self.assert_blocked("model_role_incompatible", s, m, observed(s, q), {}, q)
        fa = setting(Feature.FLASH_ATTENTION, "on")
        self.assert_blocked("model_role_incompatible", s, model(s, fa, role=Role.TRANSCRIPTION),
                            observed(s, fa), {}, fa)
        basalt = scope(Backend.BASALT_CUDA)
        self.assert_blocked("backend_feature_mapping_not_declared", basalt, model(basalt, fa),
                            observed(basalt, fa, {"--flash-attn"}), {Feature.FLASH_ATTENTION: "off"}, fa)
