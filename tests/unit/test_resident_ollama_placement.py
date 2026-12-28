"""Strict resident /api/ps reporting preserves actual Ollama placement."""
import unittest
from types import SimpleNamespace

from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.ollama_models import OllamaModelsMixin
from local_ai_hub.resident_model_projection import resident_model_snapshot


class _FixtureRuntime(OllamaModelsMixin):
    def __init__(self, rows, *, failed_native=False):
        self.rows = rows
        self.config = {"ollama": {"enabled": True}}
        self.base_url = "http://127.0.0.1:11434"
        self.calls = []
        self._meta_cache = {}
        self._meta_cache_at = {}
        self.llama_cpp = SimpleNamespace(loaded_model_inventory=self._unavailable)
        if failed_native:
            self.config["llama_cpp"] = {"mode": "on", "models": {"fixture-native": {}}}

    def request(self, route, **kwargs):
        self.calls.append(route)
        if route != "/api/ps":
            raise AssertionError("resident inventory must not issue another request")
        return {"models": self.rows}

    def _unavailable(self, **kwargs):
        raise RuntimeError("synthetic native inventory unavailable")


def _raw(name, **fields):
    return {"name": name, "model": name, "context_length": 8192, **fields}


class ResidentOllamaPlacementTests(unittest.TestCase):
    def test_exact_ordinary_ps_rows_match_existing_details_and_one_query(self):
        rows = [
            _raw("fixture-cpu", size=300, size_vram=0),
            _raw("fixture-gpu", size=300, size_vram=300),
            _raw("fixture-mixed", size=300, size_vram=100),
        ]
        runtime = _FixtureRuntime(rows)
        projection = resident_model_snapshot(runtime)
        self.assertEqual(["/api/ps"], runtime.calls)
        self.assertTrue(projection["loaded_models_available"])
        self.assertFalse(projection["loaded_model_inventory_partial"])
        actual = projection["loaded_model_details"]
        self.assertEqual(3, len(actual))
        existing = OllamaRuntime.loaded_model_details(runtime, force_refresh=True)
        self.assertEqual(["/api/ps", "/api/ps"], runtime.calls)
        keys = (
            "name", "backend", "size_bytes", "vram_bytes", "cpu_bytes",
            "placement_observed", "placement_source", "gpu_fraction",
            "cpu_offload_fraction", "context_length",
        )
        self.assertEqual(
            [{key: row[key] for key in keys} for row in existing],
            [{key: row[key] for key in keys} for row in actual],
        )
        self.assertEqual([0, 300, 100], [row["vram_bytes"] for row in actual])
        self.assertEqual([300, 0, 200], [row["cpu_bytes"] for row in actual])

    def test_invalid_or_incomplete_raw_receipts_never_claim_placement(self):
        for fields in (
            {}, {"size": 1}, {"size_vram": 0}, {"size": 0, "size_vram": 0},
            {"size": -1, "size_vram": 0}, {"size": True, "size_vram": 0},
            {"size": 3, "size_vram": False}, {"size": 3, "size_vram": -1},
            {"size": 3, "size_vram": 4}, {"size": "3", "size_vram": 1},
            {"size": 3.0, "size_vram": 1}, {"size": 3, "size_vram": 1.0},
            {"size": None, "size_vram": 0},
            {"size_bytes": 3, "vram_bytes": 1, "cpu_bytes": 2,
             "placement_observed": True, "placement_source": "ollama_loaded_inventory"},
            {"size": 3, "size_vram": 4, "vram_bytes": 1, "cpu_bytes": 2,
             "placement_observed": True, "placement_source": "ollama_loaded_inventory"},
        ):
            with self.subTest(fields=fields):
                runtime = _FixtureRuntime([_raw("fixture", **fields)])
                projection = resident_model_snapshot(runtime)
                self.assertEqual(["/api/ps"], runtime.calls)
                self.assertTrue(projection["loaded_models_available"])  # presence still verified
                row, = projection["loaded_model_details"]
                self.assertFalse(row["placement_observed"])
                self.assertEqual("unknown", row["placement_source"])
                for key in ("vram_bytes", "cpu_bytes", "gpu_fraction", "cpu_offload_fraction"):
                    self.assertIsNone(row[key], key)

    def test_raw_pair_wins_over_arbitrary_normalized_fields(self):
        runtime = _FixtureRuntime([_raw(
            "fixture", size=300, size_vram=0, size_bytes=999, vram_bytes=999,
            cpu_bytes=0, placement_observed=False, placement_source="unknown",
        )])
        row, = resident_model_snapshot(runtime)["loaded_model_details"]
        self.assertEqual((300, 0, 300), (row["size_bytes"], row["vram_bytes"], row["cpu_bytes"]))
        self.assertTrue(row["placement_observed"])
        self.assertEqual((0.0, 1.0), (row["gpu_fraction"], row["cpu_offload_fraction"]))

    def test_partial_cross_backend_inventory_retains_verified_ollama_placement(self):
        runtime = _FixtureRuntime([_raw("fixture", size=300, size_vram=100)], failed_native=True)
        result = resident_model_snapshot(runtime)
        self.assertEqual(["/api/ps"], runtime.calls)
        self.assertFalse(result["loaded_models_available"])
        self.assertTrue(result["loaded_model_inventory_partial"])
        row, = result["loaded_model_details"]
        self.assertTrue(row["placement_observed"])
        self.assertEqual((300, 100, 200), (row["size_bytes"], row["vram_bytes"], row["cpu_bytes"]))

    def test_native_observation_and_unmeasured_basalt_remain_separate(self):
        rows = [
            {"name": "native", "backend": "llama.cpp-cuda", "status": "loaded",
             "size_bytes": 300, "vram_bytes": 100, "cpu_bytes": 200,
             "placement_observed": True, "placement_source": "runner_memory_effective",
             "runner_memory_status": "measured", "runner_memory_effective_state": "observed",
             "runner_memory_effective": {"sample": True}},
            {"name": "basalt", "backend": "basalt-cuda", "status": "loaded",
             "context_length": 8192, "placement_observed": False,
             "native_plan": {"memory": {"context": 8192, "kv": "nvfp4",
                                        "cards": [{"used": 123}]}, "spec": 8}},
        ]
        runtime = SimpleNamespace(loaded_model_inventory=lambda **_kw: {
            "models": rows, "complete": True, "backend_available": True,
        })
        result = resident_model_snapshot(runtime)
        self.assertTrue(result["loaded_models_available"])
        native, basalt = result["loaded_model_details"]
        self.assertEqual((300, 100, 200), (native["size_bytes"], native["vram_bytes"], native["cpu_bytes"]))
        self.assertTrue(native["placement_observed"])
        self.assertEqual("observed", native["runner_memory_effective_state"])
        self.assertFalse(basalt["placement_observed"])
        self.assertIsNone(basalt["vram_bytes"])
        self.assertEqual(123, basalt["native_plan_settings"]["gpu_planned_bytes"])
