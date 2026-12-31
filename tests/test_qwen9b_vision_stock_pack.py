"""Exact local pack contract for selected Qwen9B specialist vision role."""

import hashlib
import json
import unittest

from local_ai_hub import selected_stock_packs as pack


class Qwen9BVisionStockPackTests(unittest.TestCase):
    def test_exact_model_projector_and_runtime_recipe(self):
        raw, digest = pack.compose_local_stock_pack(
            "qwen-vision-nvfp4-b13584-cuda",
            hardware_fingerprint="a" * 64,
        )
        manifest = json.loads(raw)
        profile = manifest["profile"]

        self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
        self.assertFalse(manifest["external_distribution_allowed"])
        self.assertEqual(profile["model"], "qwen3.5:9b-nvfp4-vision")
        self.assertEqual(profile["role"], "vision")
        self.assertEqual(profile["scope"], "specialist_visual_tasks")
        self.assertEqual(profile["runtime"]["backend"], "llama_cpp")
        self.assertEqual(profile["runtime"]["revision"], pack.RUNTIME_REVISION)
        self.assertEqual(profile["runtime"]["runtime_artifact_sha256"],
                         "231a45f2918c34a5d6b767777a300350d9b70766391a11b917200d8410b6709d")
        self.assertEqual(profile["runtime"]["accelerator"], "cuda")
        self.assertEqual(profile["runtime"]["device"], "cuda:0")
        self.assertEqual(
            [(item["filename"], item["size_bytes"], item["sha256"])
             for item in profile["artifacts"]],
            [
                ("Qwen3.5-9B-NVFP4.gguf", 8462014912,
                 "11708c51bf221d834fc88dda2ff4e86332829b114e85be9dd723892bf71b67db"),
                ("Qwen3.5-9B.mmproj.gguf", 921705024,
                 "1da0e186a2b9fc9bb27915d49cbe9c2a347ce597062db3951880eaec95174e3d"),
            ],
        )
        self.assertEqual(profile["route_settings"]["context_length"], 8192)
        self.assertEqual(profile["route_settings"]["cache_type_k"], "q4_0")
        self.assertEqual(profile["route_settings"]["cache_type_v"], "q4_0")
        self.assertEqual(profile["route_settings"]["flash_attention"], "on")
        self.assertEqual(profile["route_settings"]["reasoning"], "off")
        self.assertEqual(profile["route_settings"]["gpu_layers"], 99)
        self.assertEqual(profile["route_settings"]["image_min_tokens"], 1024)
        self.assertEqual(profile["execution"]["native_device"], "CUDA0")
        self.assertFalse(profile["execution"]["fallback_to_ollama"])
        self.assertFalse(profile["execution"]["allow_cpu_fallback"])

    def test_historical_gap_stays_unqualified_and_geometry_uncalibrated(self):
        raw, _ = pack.compose_local_stock_pack(
            "qwen-vision-nvfp4-b13584-cuda",
            hardware_fingerprint="a" * 64,
        )
        profile = json.loads(raw)["profile"]

        self.assertFalse(profile["production_qualified"])
        self.assertFalse(profile["activation_allowed"])
        self.assertIsNone(profile["historical_receipt_sha256"])
        self.assertEqual(profile["selection_state"], "candidate_partial_quality_gap")
        self.assertEqual(profile["execution"]["historical_quality"]["http_200"], "7/7")
        self.assertEqual(profile["execution"]["historical_quality"]["visual_fields"], "18/19")
        native = profile["execution"]["native_specialist_quality"]
        self.assertEqual(native["exact_cases"], "6/6")
        self.assertEqual(native["exact_fields"], "24/24")
        self.assertTrue(native["warm_repeats_identical"])
        self.assertEqual(native["receipt_sha256"],
                         "49ae88eb686838bfb8b7c8412dcb847677068811bf542868a147cba2bc8b618a")
        self.assertEqual(native["managed_acceptance"], "not_performed")
        self.assertEqual(
            profile["execution"]["relative_visual_estimates_are_calibrated_geometry"],
            False,
        )


if __name__ == "__main__":
    unittest.main()
