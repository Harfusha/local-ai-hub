from __future__ import annotations

import ctypes
from types import SimpleNamespace

import pytest

import local_ai_hub.nomic_candidate_measurements as measurements
import local_ai_hub.recipe_discovery_hardware as hardware
from local_ai_hub.nomic_retrieval_config import nomic_cpu_runtime_fingerprint


def test_cpu_profile_uses_installed_ram_and_portable_roster_identity(monkeypatch):
    installed_bytes = 32 * 1024**3
    monkeypatch.setattr(measurements.platform, "system", lambda: "Windows")

    class Kernel32:
        def GetPhysicallyInstalledSystemMemory(self, output):
            output._obj.value = installed_bytes // 1024
            return 1

    monkeypatch.setattr(measurements.ctypes, "windll", SimpleNamespace(kernel32=Kernel32()), raising=False)
    assert measurements._installed_physical_ram_bytes() == installed_bytes

    monkeypatch.setattr(measurements.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(hardware, "_detect_cpu_isa", lambda: {"avx": True, "avx2": True, "fma": True})
    monkeypatch.setattr(measurements.os, "cpu_count", lambda: 12)
    snapshot, digest = measurements.observe_nomic_cpu_capabilities(
        runtime_manifest_sha256=measurements.NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA)

    assert snapshot["physical_ram_bytes"] == installed_bytes
    assert snapshot["runtime_manifest_sha256"] == measurements.NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
    assert digest == measurements.nomic_cpu_capability_fingerprint(
        snapshot, host_fingerprint="a" * 64)
    assert digest == measurements.nomic_cpu_capability_fingerprint(
        snapshot, host_fingerprint="b" * 64)


def test_cpu_profile_rejects_os_visible_ram_substitution_and_wrong_roster(monkeypatch):
    monkeypatch.setattr(measurements.platform, "system", lambda: "Linux")
    with pytest.raises(measurements.MeasurementHold, match="physical_ram_installed_measurement_unavailable"):
        measurements._installed_physical_ram_bytes()

    with pytest.raises(measurements.MeasurementHold, match="cpu_capability_profile_mismatch"):
        measurements.nomic_cpu_capability_fingerprint({
            "arch": "amd64",
            "isa_features": ["avx2"],
            "logical_cores": 12,
            "physical_ram_bytes": 32 * 1024**3,
            "runtime_manifest_sha256": "b" * 64,
            "model_sha256": measurements.NOMIC_Q5_SHA256,
        })


def test_cpu_runtime_fingerprint_keeps_raw_manifest_identity_separate():
    engine = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"
    closure = "c" * 64
    first = nomic_cpu_runtime_fingerprint(engine, "30b3543c9", closure, "d" * 64)
    second = nomic_cpu_runtime_fingerprint(engine, "30b3543c9", closure, "e" * 64)
    assert first != second
