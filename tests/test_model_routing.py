from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.router import ModelRouter, review_diff_complexity
from local_ai_hub.services import LocalAIServices


class ReviewDiffRoutingTests(unittest.TestCase):
    def test_basic_reasoning_uses_fast_and_complex_reasoning_escalates(self):
        router = ModelRouter(
            {
                "models": {
                    "fast_code": "qwen2.5-coder:1.5b",
                    "heavy_code": "qwen2.5-coder:3b",
                    "reasoning": "qwen2.5-coder:7b",
                    "general": "qwen2.5-coder:1.5b",
                }
            }
        )

        basic = router.classify("Explain this behavior", task_type="reasoning")
        complex_route = router.classify(
            "Analyze the root cause", task_type="reasoning", complexity="heavy"
        )

        # Reasoning identity follows the configured reasoning role at both
        # depths; only the execution strategy changes with complexity.
        self.assertEqual(basic["model"], "qwen2.5-coder:7b")
        self.assertEqual(complex_route["model"], "qwen2.5-coder:7b")
        self.assertEqual(basic["complexity"], "fast")
        self.assertEqual(complex_route["complexity"], "heavy")

    def test_model_override_requires_a_configured_tier(self):
        router = ModelRouter(
            {"models": {"background_code": "qwen2.5-coder:0.5b", "fast_code": "qwen2.5-coder:1.5b", "heavy_code": "qwen2.5-coder:3b", "reasoning": "qwen2.5-coder:7b"}}
        )
        route = router.classify("Complete this function", task_type="code")

        overridden = router.apply_model_override(route, "qwen2.5-coder:7b")
        self.assertEqual(overridden["model"], "qwen2.5-coder:7b")
        self.assertEqual(overridden["original_model"], "qwen2.5-coder:1.5b")
        with self.assertRaisesRegex(ValueError, "configured text model"):
            router.apply_model_override(route, "qwen2.5-coder:9b")
        background_override = router.apply_model_override(route, "qwen2.5-coder:0.5b")
        self.assertEqual(background_override["model"], "qwen2.5-coder:0.5b")
        self.assertEqual(background_override["original_model"], route["model"])

    def test_delegate_applies_only_configured_foreground_model_overrides(self):
        config = {
            "models": {
                "background_code": "qwen2.5-coder:0.5b",
                "fast_code": "qwen2.5-coder:1.5b",
                "heavy_code": "qwen2.5-coder:3b",
                "reasoning": "qwen2.5-coder:7b",
                "general": "qwen2.5-coder:1.5b",
            }
        }
        services = object.__new__(LocalAIServices)
        services.config = config
        services.router = ModelRouter(config)
        services._resident_optimize = lambda route, _task_type, _complexity: route
        generated_models = []

        def generate(model, *_args, **_kwargs):
            generated_models.append(model)
            return {"success": True, "model": model, "text": "SUMMARY: Completed request."}

        services._generate = generate
        allowed = LocalAIServices.delegate(
            services, {"task": "Explain this function", "model": "qwen2.5-coder:7b"}
        )
        self.assertTrue(allowed["success"])
        self.assertEqual(generated_models, ["qwen2.5-coder:7b"])

        background = LocalAIServices.delegate(
            services, {"task": "Explain this function", "model": "qwen2.5-coder:0.5b"}
        )
        self.assertTrue(background["success"])
        self.assertEqual(generated_models[-1], "qwen2.5-coder:0.5b")

        rejected = LocalAIServices.delegate(
            services, {"task": "Explain this function", "model": "qwen2.5-coder:9b"}
        )
        self.assertFalse(rejected["success"])
        self.assertTrue(rejected["terminal"])
        self.assertFalse(rejected["retryable"])
        self.assertEqual(generated_models, ["qwen2.5-coder:7b", "qwen2.5-coder:0.5b"])

    def test_high_risk_metadata_escalates_to_heavy_model(self):
        complexity = review_diff_complexity(
            {}, {"risk_score": 75, "risk_level": "high"}, {"changed_files": ["a.py"]}
        )
        router = ModelRouter(
            {
                "models": {"fast_code": "3b", "heavy_code": "7b", "general": "3b"},
                "routing": {"review_heavy_min_score": 3},
            }
        )

        route = router.classify("Review this diff", task_type="review", complexity=complexity)

        self.assertEqual(complexity, "heavy")
        self.assertEqual(route["model"], "7b")

    def test_large_diff_escalates_even_with_fast_preference(self):
        diff = {"changed_files": [f"file-{index}.py" for index in range(6)]}
        self.assertEqual(review_diff_complexity({}, {}, diff), "heavy")
        self.assertEqual(
            review_diff_complexity({"complexity": "fast"}, {"risk_level": "critical"}, diff),
            "heavy",
        )

    def test_small_low_risk_diff_keeps_auto_routing(self):
        self.assertEqual(review_diff_complexity({}, {}, {"changed_files": ["one.py"]}), "auto")
        self.assertEqual(review_diff_complexity({"complexity": "fast"}, {}, {"changed_files": ["one.py"]}), "fast")

    def test_fast_preference_does_not_downgrade_detected_complexity(self):
        router = ModelRouter({
            "models": {"fast_code": "fast-model", "heavy_code": "strong-model", "general": "fast-model"},
            "routing": {"heavy_min_score": 2},
        })
        result = router.classify("Investigate concurrency deadlock", task_type="code", complexity="fast")
        # A fast preference does not suppress complexity detection, but task
        # identity still selects the configured fast-code model.
        self.assertEqual(result["model"], "fast-model")
        self.assertEqual(result["complexity"], "heavy")
        self.assertEqual(result["requested_complexity"], "fast")


if __name__ == "__main__":
    unittest.main()
