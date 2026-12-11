from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.model_policy import ModelExecutionPolicy


class ModelPolicySamplingFloorTests(unittest.TestCase):
    def setUp(self):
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

    def test_low_vram_releases_large_model_after_the_request(self):
        payload, _ = self.policy.apply_payload(
            "qwen3.5:9b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="benchmark",
            input_tokens=4,
            output_tokens=8,
            vram_free_mb=1024,
        )

        self.assertEqual(payload["keep_alive"], "0s")

    def test_missing_vram_sample_keeps_existing_policy_behavior(self):
        payload, _ = self.policy.apply_payload(
            "qwen3.5:9b",
            {"keep_alive": "10m", "options": {"num_predict": 8}},
            role="benchmark",
            input_tokens=4,
            output_tokens=8,
        )

        self.assertEqual(payload["keep_alive"], "10m")


if __name__ == "__main__":
    unittest.main()
