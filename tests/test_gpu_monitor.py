import pytest
from pathlib import Path
import os
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub import gpu_monitor


class GpuMonitorTests(unittest.TestCase):
    def test_nvidia_invalid_memory_is_not_a_valid_device_sample(self):
        for used, total in (("nan", "16000"), ("100", "N/A"), ("16001", "16000"), ("0", "0")):
            sample = gpu_monitor.subprocess.CompletedProcess(
                [], 0, f"GPU, N/A, {used}, {total}, N/A, N/A, 100, 0, GPU-12345678\\n", ""
            )
            with patch.object(gpu_monitor.shutil, "which", return_value="nvidia-smi"), \
                    patch.object(gpu_monitor.subprocess, "run", return_value=sample):
                self.assertIsNone(gpu_monitor._nvidia_live())

    def test_nvidia_nonfinite_free_memory_cannot_be_used_for_admission(self):
        sample = gpu_monitor.subprocess.CompletedProcess(
            [], 0, "GPU, 20, 100, 16000, 50, 30, nan, 0, GPU-12345678\n", ""
        )
        with patch.object(gpu_monitor.shutil, "which", return_value="nvidia-smi"), \
                patch.object(gpu_monitor.subprocess, "run", return_value=sample):
            result = gpu_monitor._nvidia_live()
        self.assertIsNotNone(result)
        self.assertIsNone(result["vram_available_mb"])

    def test_gpu_cache_expires_independently_of_wall_clock(self):
        with patch.multiple(gpu_monitor, _GPU_CACHE={"available": True, "old": True}, _GPU_CACHE_TIME=10.0), \
                patch.object(gpu_monitor.time, "monotonic", return_value=12.0), \
                patch.object(gpu_monitor.time, "time", return_value=1.0), \
                patch.object(gpu_monitor, "_nvidia_live", return_value={"available": True, "fresh": True}) as sample:
            self.assertTrue(gpu_monitor.get_gpu_telemetry()["fresh"])
            sample.assert_called_once()

    def test_nonfinite_driver_metrics_remain_unknown(self):
        for value in ("nan", "inf", "-inf", "N/A"):
            self.assertIsNone(gpu_monitor._safe_float(value, default=None))
        self.assertEqual(gpu_monitor._safe_float("42 W"), 42.0)

    def test_windows_engine_usage_sums_processes_per_engine_and_separates_npu(self):
        counters = [
            {"Name": "pid_7_luid_0x00000000_0x00014AA2_phys_0_eng_0_engtype_3D", "UtilizationPercentage": 25},
            {"Name": "pid_8_luid_0x00000000_0x00014AA2_phys_0_eng_0_engtype_3D", "UtilizationPercentage": 20},
            {"Name": "pid_7_luid_0x00000000_0x00014AA2_phys_0_eng_1_engtype_Copy", "UtilizationPercentage": 62},
            {"Name": "pid_7_luid_0x00000000_0x00014F1D_phys_0_eng_0_engtype_Neural", "UtilizationPercentage": 30},
            {"Name": "pid_8_luid_0x00000000_0x00014F1D_phys_0_eng_0_engtype_Neural", "UtilizationPercentage": 35},
        ]

        self.assertEqual(gpu_monitor._windows_engine_usage(counters), {
            "gpu_utilization_pct": 62.0,
            "npu_utilization_pct": 65.0,
        })

    def test_missing_counter_is_unavailable_and_zero_is_a_real_reading(self):
        self.assertEqual(gpu_monitor._windows_engine_usage([]), {
            "gpu_utilization_pct": None,
            "npu_utilization_pct": None,
        })
        self.assertIsNone(gpu_monitor._bounded_percent(None))
        self.assertEqual(gpu_monitor._bounded_percent(0), 0.0)
        self.assertIsNone(gpu_monitor._bounded_percent(float("nan")))

    @unittest.skipUnless(os.name == "nt", "Windows hardware sampler")
    def test_inflight_windows_sample_does_not_spawn_duplicate_queries(self):
        prior = (
            gpu_monitor._WINDOWS_CACHE,
            gpu_monitor._WINDOWS_CACHE_TIME,
            gpu_monitor._WINDOWS_REFRESHING,
        )
        try:
            gpu_monitor._WINDOWS_CACHE = {}
            gpu_monitor._WINDOWS_CACHE_TIME = 0.0
            gpu_monitor._WINDOWS_REFRESHING = True
            with patch.object(gpu_monitor.shutil, "which", return_value="powershell.exe"), \
                    patch.object(gpu_monitor.threading, "Thread") as thread:
                self.assertEqual(gpu_monitor._windows_sample(), {})
                thread.assert_not_called()
        finally:
            (
                gpu_monitor._WINDOWS_CACHE,
                gpu_monitor._WINDOWS_CACHE_TIME,
                gpu_monitor._WINDOWS_REFRESHING,
            ) = prior

    def test_unexpected_refresh_error_propagates_and_clears_refresh_state(self):
        prior = (
            gpu_monitor._WINDOWS_CACHE,
            gpu_monitor._WINDOWS_CACHE_TIME,
            gpu_monitor._WINDOWS_REFRESHING,
        )
        try:
            gpu_monitor._WINDOWS_CACHE = {"stale": True}
            gpu_monitor._WINDOWS_CACHE_TIME = 0.0
            gpu_monitor._WINDOWS_REFRESHING = True
            with patch.object(gpu_monitor.subprocess, "run", side_effect=RuntimeError("unexpected")):
                with self.assertRaisesRegex(RuntimeError, "unexpected"):
                    gpu_monitor._refresh_windows_sample()
            self.assertEqual(gpu_monitor._WINDOWS_CACHE, {})
            self.assertFalse(gpu_monitor._WINDOWS_REFRESHING)
        finally:
            (
                gpu_monitor._WINDOWS_CACHE,
                gpu_monitor._WINDOWS_CACHE_TIME,
                gpu_monitor._WINDOWS_REFRESHING,
            ) = prior

    def test_unexpected_thread_start_error_propagates_and_clears_refresh_state(self):
        prior = (
            gpu_monitor._WINDOWS_CACHE,
            gpu_monitor._WINDOWS_CACHE_TIME,
            gpu_monitor._WINDOWS_REFRESHING,
        )
        try:
            gpu_monitor._WINDOWS_CACHE = {}
            gpu_monitor._WINDOWS_CACHE_TIME = 0.0
            gpu_monitor._WINDOWS_REFRESHING = False
            with patch.object(gpu_monitor.os, "name", "nt"), \
                    patch.object(gpu_monitor.shutil, "which", return_value="powershell.exe"), \
                    patch.object(gpu_monitor.threading, "Thread") as thread:
                thread.return_value.start.side_effect = ValueError("unexpected")
                with self.assertRaisesRegex(ValueError, "unexpected"):
                    gpu_monitor._windows_sample()
            self.assertFalse(gpu_monitor._WINDOWS_REFRESHING)
        finally:
            (
                gpu_monitor._WINDOWS_CACHE,
                gpu_monitor._WINDOWS_CACHE_TIME,
                gpu_monitor._WINDOWS_REFRESHING,
            ) = prior

    def test_hardware_fallback_preserves_measured_free_vram(self):
        hardware = {
            "gpus": [{
                "vendor": "nvidia",
                "backend": "cuda",
                "name": "NVIDIA GPU",
                "vram_mb": 16303,
                "vram_free_mb": 3000,
            }]
        }
        with patch.object(gpu_monitor, "_GPU_CACHE", {}), \
                patch.object(gpu_monitor, "_GPU_CACHE_TIME", 0.0), \
                patch.object(gpu_monitor, "_nvidia_live", return_value=None), \
                patch.object(gpu_monitor, "_rocm_live", return_value=None), \
                patch.object(gpu_monitor, "_windows_live", return_value=None), \
                patch.object(gpu_monitor, "detect_hardware", return_value=hardware) as detect_hardware:
            result = gpu_monitor.get_gpu_telemetry()

        self.assertEqual(result["vram_total_mb"], 16303)
        self.assertEqual(result["vram_available_mb"], 3000)
        self.assertFalse(result["live_metrics"])
        detect_hardware.assert_called_once_with(include_openvino=False)

    def test_macos_power_status_uses_header_not_body_phrases(self):
        cases = (
            (
                "Now drawing from 'AC Power'\n"
                " -InternalBattery-0 (id=1234567) 50%; charging;\n"
                " Device name: Battery Power Diagnostics\n",
                {"on_battery": False, "battery_percent": 50},
            ),
            (
                "Power source status unavailable\n"
                " Device name: Battery Power Diagnostics 50%\n",
                {},
            ),
        )
        for output, expected in cases:
            with self.subTest(output=output), \
                    patch.object(gpu_monitor.os, "name", "posix"), \
                    patch.object(gpu_monitor.sys, "platform", "darwin"), \
                    patch.object(gpu_monitor.subprocess, "run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = output
                self.assertEqual(gpu_monitor.get_system_power_status(), expected)


if __name__ == "__main__":
    unittest.main()


pytestmark = pytest.mark.slow
