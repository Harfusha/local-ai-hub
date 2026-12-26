from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.model_policy import ModelExecutionPolicy


class ModelPolicySamplingFloorTests(unittest.TestCase):
    def setUp(self):
        self.memory_sample = patch("local_ai_hub.hardware.available_memory_mb", return_value=8192)
        self.memory_sample.start()
        self.addCleanup(self.memory_sample.stop)
        self.policy = ModelExecutionPolicy({
            "models": {
                "background_code": "qwen2.5-coder:0.5b",
                "fast_code": "qwen2.5-coder:1.5b",
                "heavy_code": "qwen2.5-coder:3b",
                "reasoning": "qwen2.5-coder:7b",
            }
        })

    def test_positive_near_greedy_temperature_is_raised_for_7b(self):
        payload, _ = self.policy.apply_payload(
            "qwen2.5-coder:7b",
            {"options": {"temperature": 0.05}},
            role="reasoning",
        )
        self.assertEqual(payload["options"]["temperature"], 0.2)

    def test_explicit_zero_temperature_remains_deterministic(self):
        payload, _ = self.policy.apply_payload(
            "qwen2.5-coder:7b",
            {"options": {"temperature": 0.0}},
            role="reasoning",
        )
        self.assertEqual(payload["options"]["temperature"], 0.0)

    def test_short_second_opinion_reserves_budget_for_final_answer(self):
        payload, profile = self.policy.apply_payload(
            "qwen3.5:9b",
            {"options": {"num_predict": 120}},
            role="second-opinion",
            output_tokens=120,
        )
        self.assertFalse(profile.think)
        self.assertFalse(payload["think"])

    def test_bounded_second_opinion_reserves_budget_for_final_answer(self):
        payload, profile = self.policy.apply_payload(
            "qwen3.5:9b",
            {"options": {"num_predict": 320}},
            role="second-opinion",
            output_tokens=320,
        )
        self.assertFalse(profile.think)
        self.assertFalse(payload["think"])

    def test_short_reasoning_reserves_visible_output_without_disabling_long_reasoning(self):
        for cap in (160, 650):
            payload, profile = self.policy.apply_payload(
                "qwen3.5:9b", {"options": {"num_predict": cap}},
                role="reasoning", output_tokens=cap,
            )
            self.assertFalse(profile.think)
            self.assertFalse(payload["think"])
        self.assertTrue(self.policy.profile("qwen3.5:9b", role="reasoning", output_tokens=1600).think)
        self.assertTrue(self.policy.profile(
            "qwen3.5:9b", role="reasoning", output_tokens=160, force_think=True,
        ).think)

    def test_fast_execution_role_reserves_output_budget_for_visible_answer(self):
        payload, profile = self.policy.apply_payload(
            "qwen3.5:4b-nvfp4",
            {"options": {"num_predict": 512}},
            role="fast_code",
            output_tokens=512,
            preserve_explicit_think=False,
        )

        self.assertFalse(profile.think)
        self.assertFalse(payload["think"])

    def test_qwen_coder_context_never_exceeds_its_32k_limit(self):
        policy = ModelExecutionPolicy({
            "models": {"reasoning": "qwen2.5-coder:7b"},
            "llama_cpp": {"mode": "auto", "models": {"qwen2.5-coder:7b": {"context_length": 32768}}},
            "model_execution": {
                "smart": {
                    "context_tokens": 49152,
                    "large_context_tokens": 65536,
                    "max_context_tokens": 65536,
                    "max_prompt_tokens": 56000,
                }
            },
        })

        payload, profile = policy.apply_payload(
            "qwen2.5-coder:7b",
            {"options": {"num_ctx": 65536}},
            role="review",
            input_tokens=40000,
            output_tokens=1800,
            vram_free_mb=8192,
        )

        self.assertEqual(payload["options"]["num_ctx"], 32768)
        self.assertEqual(profile.max_ctx, 32768)
        self.assertLessEqual(profile.prompt_budget_tokens + 1800 + 2048, 32768)

    def test_low_vram_alone_preserves_model_lifetime(self):
        payload, _ = self.policy.apply_payload(
            "qwen3.5:9b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="benchmark",
            input_tokens=4,
            output_tokens=8,
            vram_free_mb=1024,
        )

        self.assertEqual(payload["keep_alive"], "10m")

    def test_low_host_ram_alone_preserves_model_lifetime(self):
        payload, profile = self.policy.apply_payload(
            "qwen3.5:9b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="tool_agent",
            input_tokens=4,
            output_tokens=8,
            host_memory_free_mb=2048,
        )

        self.assertEqual(payload["keep_alive"], "10m")
        self.assertGreater(profile.num_ctx, 0)
        self.assertEqual(payload["options"]["num_ctx"], profile.num_ctx)

    def test_high_host_ram_preserves_requested_model_keep_alive(self):
        payload, _ = self.policy.apply_payload(
            "qwen3.5:9b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="tool_agent",
            host_memory_free_mb=8192,
        )

        self.assertEqual(payload["keep_alive"], "10m")

    def test_policy_does_not_probe_host_ram_just_to_force_unload(self):
        with patch("local_ai_hub.hardware.available_memory_mb", return_value=2048):
            payload, _ = self.policy.apply_payload(
                "qwen3.5:9b", {"keep_alive": "10m"}, role="tool_agent",
            )

        self.assertEqual(payload["keep_alive"], "10m")

    def test_unavailable_or_invalid_host_ram_does_not_override_keep_alive(self):
        with patch("local_ai_hub.hardware.available_memory_mb", return_value=None):
            payload, _ = self.policy.apply_payload(
                "qwen3.5:9b", {"keep_alive": "10m"}, role="tool_agent",
            )
        self.assertEqual(payload["keep_alive"], "10m")

        for value in (-1, True, "invalid"):
            payload, _ = self.policy.apply_payload(
                "qwen3.5:9b", {"keep_alive": "10m"}, role="tool_agent",
                host_memory_free_mb=value,
            )
            self.assertEqual(payload["keep_alive"], "10m")

    def test_missing_vram_sample_keeps_existing_policy_behavior(self):
        payload, _ = self.policy.apply_payload(
            "qwen3.5:9b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="benchmark",
            input_tokens=4,
            output_tokens=8,
        )

        self.assertEqual(payload["keep_alive"], "10m")

    def test_adaptive_moe_fit_keeps_runner_hot_under_low_memory_samples(self):
        policy = ModelExecutionPolicy({
            "models": {"reasoning": "qwen3-next:80b"},
            "llama_cpp": {
                "mode": "on",
                "backend": "cuda",
                "models": {"qwen3-next:80b": {"moe_cache_fit": True}},
            },
        })

        payload, _ = policy.apply_payload(
            "qwen3-next:80b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="reasoning",
            host_memory_free_mb=2048,
            vram_free_mb=1024,
        )

        self.assertEqual(payload["keep_alive"], "10m")

    def test_cpu_fallback_does_not_inherit_gpu_moe_keep_alive_exemption(self):
        policy = ModelExecutionPolicy({
            "models": {"reasoning": "qwen3-next:80b"},
            "llama_cpp": {
                "mode": "on",
                "backend": "cuda",
                "models": {"qwen3-next:80b": {"moe_cache_fit": True}},
            },
        })

        payload, _ = policy.apply_payload(
            "qwen3-next:80b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="reasoning",
            resource_device="cpu",
            host_memory_free_mb=2048,
            vram_free_mb=1024,
        )

        self.assertEqual(payload["keep_alive"], "10m")


if __name__ == "__main__":
    unittest.main()
