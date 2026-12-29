"""Hardware defaults do not enlarge notebook exclusive CPU work by tier label."""
from copy import deepcopy
import unittest

from local_ai_hub.config import deep_merge
from local_ai_hub.hardware import EXCLUSIVE_PREPROCESSING_LIMITS, profile_overrides


def _inventory():
    return {
        "platform": "win32", "arch": "AMD64",
        "cpu": {"name": "Intel64 Family 6 Model 170 Stepping 4, GenuineIntel"},
        "ram": {"total_gb": 31.5},
        "gpus": [{"vendor": "intel", "name": "Intel(R) Arc(TM) Graphics", "integrated": True}],
        "npus": [{"vendor": "intel"}],
    }


class AuxiliaryExclusiveProfileLimits(unittest.TestCase):
    def test_forced_workstation_tiers_keep_integrated_cpu_caps(self):
        for profile in ("balanced", "medium", "high", "max"):
            with self.subTest(profile=profile):
                cfg = profile_overrides(profile, _inventory())
                limits = cfg["preprocessing"]["exclusive"]
                self.assertEqual((limits["max_projects"], limits["cpu_workers"]), (4, 8))
                self.assertEqual(limits["model_parallel"], EXCLUSIVE_PREPROCESSING_LIMITS[profile]["model_parallel"])
                self.assertEqual(cfg["models"]["general"], "")
                self.assertTrue(cfg["background_gpu"]["enabled"])
                self.assertEqual(cfg["background_gpu"]["parallel"], 2)

    def test_cpu_and_normal_integrated_and_low_defaults_stay_unchanged(self):
        for profile in ("cpu", "integrated", "low"):
            with self.subTest(profile=profile):
                cfg = profile_overrides(profile, _inventory())
                self.assertEqual(cfg["preprocessing"]["exclusive"], EXCLUSIVE_PREPROCESSING_LIMITS[profile])

    def test_other_or_unproven_topologies_preserve_default_limits(self):
        original = _inventory()
        discrete = deepcopy(original)
        discrete["gpus"].append({"vendor": "nvidia", "name": "RTX fixture", "integrated": False, "vram_mb": 16384})
        apple = deepcopy(original)
        apple["gpus"] = [{"vendor": "apple", "name": "Apple Silicon", "integrated": True, "unified_memory_mb": 32768}]
        empty = deepcopy(original)
        empty["gpus"] = []
        malformed = deepcopy(original)
        malformed["gpus"].append(None)
        unknown_ram = deepcopy(original)
        unknown_ram["ram"] = {}
        for profile in ("high", "max"):
            for name, inventory in (("discrete", discrete), ("unified", apple), ("empty", empty),
                                    ("malformed", malformed), ("unknown_ram", unknown_ram)):
                with self.subTest(profile=profile, topology=name):
                    cfg = profile_overrides(profile, inventory)
                    self.assertEqual(cfg["preprocessing"]["exclusive"], EXCLUSIVE_PREPROCESSING_LIMITS[profile])

    def test_explicit_user_and_runtime_limits_still_win(self):
        defaults = profile_overrides("high", _inventory())
        # load_config merges hardware defaults, then user, then runtime.
        user = {"preprocessing": {"exclusive": {"cpu_workers": 10}}}
        runtime = {"preprocessing": {"exclusive": {"max_projects": 6}}}
        effective = deep_merge(deep_merge(defaults, user), runtime)
        self.assertEqual(effective["preprocessing"]["exclusive"],
                         {"max_projects": 6, "cpu_workers": 10, "model_parallel": 12})
        self.assertEqual(defaults["preprocessing"]["exclusive"]["cpu_workers"], 8)
