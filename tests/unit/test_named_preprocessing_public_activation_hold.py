"""Named runtime experiments cannot silently become plain configured generation."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from pathlib import PurePosixPath

from local_ai_hub import background_gpu, config
from local_ai_hub.preprocessing_speculative_presets import (
    short_speculation_options, short_speculation_parameters,
)
from local_ai_hub.preprocess_cards import PreprocessCardsMixin
from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS, LlamaCppManagedRuntime
from local_ai_hub import request_budget


MODELS = ("qwen3.5:4b-q4_K_M", "gemma4:e2b-it-qat-q4_0")
PROFILES = ("short-q4", "short-f16", "long-q4")


def fixture(model, profile=None, *, plain=False):
    if plain:
        target = MANAGED_MODEL_ASSETS[model]
        entry = {"model_filename": target[2], "model_sha256": target[4], "context_length": 8192}
    else:
        entry = short_speculation_parameters(model, profile=profile)
    entry.update(url="http://127.0.0.1:12555", served_model="fixture")
    return {"local_ai_hub": {"config_schema_version": 1},
            "llama_cpp": {"mode": "on", "backend": "cuda", "managed_model_logicals": [model],
                          "parallel": 1, "allow_cpu_fallback": False, "fallback_to_ollama": False,
                          "models": {model: entry}},
            "preprocessing": {"model": model}, "_hardware": {
                "profile": "high", "gpus": [{"vendor": "nvidia", "name": "Fixture GPU"}]}}


class NamedPreprocessingPublicActivationHoldTests(unittest.TestCase):
    def test_all_six_valid_experiments_refused_before_public_activation(self):
        for model in MODELS:
            for profile in PROFILES:
                with self.subTest(model=model, profile=profile):
                    data = fixture(model, profile)
                    entry = data["llama_cpp"]["models"][model]
                    # Private direct renderer still recognizes the exact profile.
                    self.assertEqual(short_speculation_options(model, entry)["context-shift"], "false")
                    before = deepcopy(data)
                    with self.assertRaisesRegex(config.ConfigError, "Named preprocessing speculative profiles"):
                        config.validate_config(data)
                    self.assertEqual(data, before)

    def test_presence_in_any_public_route_refuses_even_malformed_or_unselected(self):
        for marker in (None, False, "", "unknown", [], {}):
            data = fixture(MODELS[0], plain=True)
            data["llama_cpp"]["models"]["unselected"] = {
                "url": "http://127.0.0.1:12555", "preprocessing_speculative_profile": marker}
            with self.subTest(marker=marker), self.assertRaisesRegex(config.ConfigError, "Named preprocessing speculative profiles"):
                config.validate_config(data)

    def test_ordinary_and_original_unmarked_experiment_config_unchanged(self):
        for model in MODELS:
            for plain in (False, True):
                with self.subTest(model=model, plain=plain):
                    data = fixture(model, plain=plain)
                    config.validate_config(data)
                    self.assertNotIn("preprocessing_speculative_profile", data["llama_cpp"]["models"][model])

    def test_direct_owner_and_each_isolated_resolver_fail_before_lookup(self):
        for model in MODELS:
            for profile in PROFILES:
                data = fixture(model, profile)
                with patch.object(background_gpu, "_local_preprocessing_artifacts",
                                  side_effect=AssertionError("artifact lookup not admissible")) as assets, \
                     patch.object(background_gpu, "OllamaRuntime",
                                  side_effect=AssertionError("provider construction not admissible")) as runtime, \
                     patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("win32", "amd64")):
                    for invoke in (
                        lambda: background_gpu._native_gpu_preprocessing_config(data, model),
                        lambda: background_gpu._isolated_cuda_config(data, model),
                        lambda: background_gpu._isolated_igpu_config(data, model),
                        lambda: background_gpu._isolated_cpu_config(data, model, 8192, 2),
                        lambda: background_gpu.IdleGPUWorker(data, object()),
                    ):
                        with self.subTest(model=model, profile=profile), self.assertRaisesRegex(
                                config.ConfigError, "Named preprocessing speculative profiles"):
                            invoke()
                    assets.assert_not_called()
                    runtime.assert_not_called()

    def test_cuda_selection_registers_exact_qwen_pair_for_hardware_profile(self):
        model = MODELS[0]
        for hardware_profile, profile in (("high", "long-q4"), ("max", "long-q4"),
                                          ("medium", "short-q4"), ("balanced", "short-q4")):
            data = fixture(model, plain=True)
            data["_hardware"]["profile"] = hardware_profile
            with patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("win32", "amd64")), \
                 patch.object(background_gpu, "_local_preprocessing_artifacts",
                              return_value=(PurePosixPath("/fixture-models"), {model: MANAGED_MODEL_ASSETS[model][2:]})):
                actual = background_gpu._native_gpu_preprocessing_config(data, model)
            entry = actual["llama_cpp"]["models"][model]
            expected = short_speculation_parameters(model, profile=profile)
            for key, value in expected.items():
                self.assertEqual(entry[key], value, key)
            self.assertEqual(short_speculation_options(model, entry), short_speculation_options(model, expected))
            self.assertEqual(entry["spec_draft_model_filename"], "qwen3.5-4b-dflash2-Q4_K_M.gguf")
            self.assertEqual(entry["spec_draft_model_sha256"], "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636")

    def test_derived_qwen_pair_cannot_bypass_missing_owner_receipt(self):
        model = MODELS[0]
        worker = background_gpu.IdleGPUWorker.__new__(background_gpu.IdleGPUWorker)
        worker.model = model
        worker._preprocessing_models = frozenset({model})
        worker._bg_config = {"llama_cpp": {"models": {model:
            short_speculation_parameters(model, profile="long-q4")}}}
        self.assertFalse(worker._acquire_session(model))

    def test_ordinary_cuda_selection_keeps_gemma_target_only(self):
        model = MODELS[1]
        data = fixture(model, plain=True)
        with patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("win32", "amd64")), \
             patch.object(background_gpu, "_local_preprocessing_artifacts",
                          return_value=(PurePosixPath("/fixture-models"), {model: MANAGED_MODEL_ASSETS[model][2:]})):
            actual = background_gpu._native_gpu_preprocessing_config(data, model)
        entry = actual["llama_cpp"]["models"][model]
        self.assertEqual(entry["model_sha256"], MANAGED_MODEL_ASSETS[model][4])
        self.assertNotIn("spec_draft_model_filename", entry)
        self.assertNotIn("preprocessing_speculative_profile", entry)
        self.assertEqual(entry["context_length"], 8192)

    def test_direct_internal_background_generation_refuses_before_plain_fallback(self):
        for model in MODELS:
            for profile in PROFILES:
                pre = SimpleNamespace(config=fixture(model, profile),
                                      services=SimpleNamespace(_generate=lambda *a, **k: self.fail("provider dispatch")),
                                      _gpu_yield=lambda: self.fail("admission should not run"))
                result = PreprocessCardsMixin._run_background_generate(pre, model, "fixture", "fixture", {}, 5,
                                                                       "preprocess:file-card")
                self.assertEqual(result["error_code"], "preprocessing_speculative_profile_unqualified")
                self.assertIs(result["success"], False)
                for key in ("terminal", "operation_not_started", "request_not_sent"):
                    self.assertIs(result[key], True)
                self.assertIs(result["retryable"], False)

    def test_ordinary_internal_foreground_fallback_preserves_arguments_and_result(self):
        calls = []
        def generate(*args, **kwargs):
            calls.append((args, kwargs))
            return {"success": True, "text": '{"purpose":"fixture"}'}
        for model in MODELS:
            pre = SimpleNamespace(config=fixture(model, plain=True), cfg={}, state_dir=None, background_gpu=None,
                                  services=SimpleNamespace(_generate=generate), _gpu_yield=lambda: False)
            with patch.object(request_budget, "current_execution_budget", return_value=object()):
                result = PreprocessCardsMixin._run_background_generate(pre, model, "p", "s", {}, 5,
                                                                       "preprocess:file-card")
            self.assertEqual(result["data"], {"purpose": "fixture"})
            self.assertEqual(calls[-1][0], (model, "p", "s", 5, 0.2))
            self.assertIs(calls[-1][1]["allow_model_fallback"], False)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
