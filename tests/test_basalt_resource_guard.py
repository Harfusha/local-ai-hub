from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import psutil
import pytest

from local_ai_hub import basalt_resource_guard as rg

GIB = 1024**3


def baseline():
    return rg.ResourceSample(1, "GPU-exact", 2 * GIB, 14 * GIB, 16 * GIB, 0, 20 * GIB, 30 * GIB,
                             0.0, oldest_observation_at=0.0)


def guard(b=None):
    return rg.ResourceGuard(b or baseline(), ram_cap_bytes=10_000_000_000, vram_cap_bytes=12 * GIB,
                            physical_ram_reserve_bytes=512 * 1024**2, commit_reserve_bytes=6 * GIB,
                            vram_reserve_bytes=2 * GIB)


def process(pid, created, rss, children=()):
    p = Mock(pid=pid)
    p.create_time.return_value = created
    p.is_running.return_value = True
    p.memory_info.return_value = SimpleNamespace(rss=rss)
    p.children.return_value = list(children)
    return p


def test_owned_rss_includes_exact_python_descendants_and_ignores_duplicate(monkeypatch):
    child = process(8, 2.0, 5 * GIB)
    root = process(7, 1.0, 2 * GIB, [child, child])
    monkeypatch.setattr(rg.psutil, "Process", lambda pid: root)
    assert rg._owned_rss((7, 1.0)) == 7 * GIB
    root.children.assert_called_once_with(recursive=True)
    assert rg._owned_rss(None) == 0


def test_reused_root_is_not_inspected(monkeypatch):
    root = process(7, 2.0, 1)
    monkeypatch.setattr(rg.psutil, "Process", lambda pid: root)
    with pytest.raises(rg.ResourceIdentityError):
        rg._owned_rss((7, 1.0))
    root.children.assert_not_called()
    root.memory_info.assert_not_called()


def test_child_disappearance_not_foreign_memory_but_denial_unknown(monkeypatch):
    child = process(8, 2.0, 1)
    root = process(7, 1.0, 100, [child])
    monkeypatch.setattr(rg.psutil, "Process", lambda pid: root)
    child.memory_info.side_effect = psutil.NoSuchProcess(8)
    assert rg._owned_rss((7, 1.0)) == 100
    child.memory_info.side_effect = psutil.AccessDenied(8)
    with pytest.raises(rg.ResourceTelemetryError):
        rg._owned_rss((7, 1.0))


def test_exact_gpu_uses_driver_free_not_subtraction(monkeypatch):
    monkeypatch.setattr(rg.shutil, "which", lambda _: "nvidia-smi")
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout="0, GPU-other, 100, 8000, 8192\n1, GPU-exact, 2000, 14000, 16303\n"))
    monkeypatch.setattr(rg, "_run", run)
    assert rg._nvidia_memory(1) == ("GPU-exact", 2000 * rg.MIB, 14000 * rg.MIB, 16303 * rg.MIB)
    assert "index,uuid,memory.used,memory.free,memory.total" in run.call_args.args[0][1]
    with pytest.raises(rg.ResourceIdentityError):
        rg._nvidia_memory(2)
    run.return_value.stdout = "1, GPU-exact, 2000, [N/A], 16303"
    with pytest.raises(rg.ResourceTelemetryError):
        rg._nvidia_memory(1)


def test_sample_combines_actual_resources_without_inventing_commit(monkeypatch):
    monkeypatch.setattr(rg, "_owned_rss", lambda owner: 123)
    monkeypatch.setattr(rg.psutil, "virtual_memory", lambda: SimpleNamespace(available=20 * GIB))
    monkeypatch.setattr(rg, "_windows_commit_available_bytes", lambda: 30 * GIB)
    monkeypatch.setattr(rg, "_nvidia_memory", lambda index: ("GPU-exact", 2 * GIB, 13 * GIB, 16 * GIB))
    s = rg.sample_resources(1, (7, 1.0))
    assert (s.owned_rss_bytes, s.physical_available_bytes, s.commit_available_bytes, s.vram_free_bytes) == (123, 20 * GIB, 30 * GIB, 13 * GIB)


@pytest.mark.parametrize("edit,reason", [
    ({"owned_rss_bytes": 10_000_000_001}, "owned_ram_cap_exceeded"),
    ({"physical_available_bytes": 512 * 1024**2 - 1}, "system_physical_ram_reserve_low"),
    ({"commit_available_bytes": 6 * GIB - 1}, "system_commit_reserve_low"),
    ({"vram_free_bytes": 2 * GIB - 1}, "device_vram_reserve_low"),
    ({"vram_used_bytes": 14 * GIB + 1}, "device_vram_increment_cap_exceeded"),
    ({"gpu_uuid": "GPU-different"}, "gpu_identity_changed"),
])
def test_limits_are_observed_and_explicit(edit, reason):
    assert guard().violation(replace(baseline(), **edit)) == reason


def test_physical_ram_reserve_is_small_and_independent_from_commit():
    g = guard()
    assert g.violation(replace(baseline(), physical_available_bytes=GIB,
                               commit_available_bytes=6 * GIB)) is None
    assert g.violation(replace(baseline(), physical_available_bytes=512 * 1024**2 - 1,
                               commit_available_bytes=6 * GIB)) == "system_physical_ram_reserve_low"
    assert g.violation(replace(baseline(), physical_available_bytes=GIB,
                               commit_available_bytes=6 * GIB - 1)) == "system_commit_reserve_low"


def test_coexisting_foreign_ram_only_matters_at_system_reserve():
    g = guard()
    # Whole system RAM delta14GiB exceeds the app10GB cap, but the owned tree is only8GiB.
    s = replace(baseline(), physical_available_bytes=GIB, owned_rss_bytes=8 * GIB,
                vram_used_bytes=14 * GIB, vram_free_bytes=2 * GIB)
    assert g.violation(s) is None


def test_brief_telemetry_failure_recovers_then_persistent_fails(monkeypatch):
    g = guard(); now = [0.0]
    sample = Mock(side_effect=rg.ResourceTelemetryError("unavailable"))
    monkeypatch.setattr(rg, "sample_resources", sample)
    monkeypatch.setattr(rg.time, "monotonic", lambda: now[0])
    assert g.check((7, 1.0)) is None
    now[0] = 4.9
    assert g.check((7, 1.0)) is None
    sample.side_effect = None
    sample.return_value = replace(baseline(), owned_rss_bytes=8 * GIB,
                                  sampled_at=now[0], oldest_observation_at=now[0])
    assert g.check((7, 1.0)) is None and g.last_error is None
    assert g.last_sample.owned_rss_bytes == 8 * GIB
    sample.side_effect = rg.ResourceTelemetryError("unavailable")
    now[0] = 10.0
    assert g.check((7, 1.0)) is None
    now[0] = 15.0
    assert g.check((7, 1.0)) == "resource_telemetry_unavailable"
    assert g.last_error == "unavailable"
    sample.side_effect = rg.ResourceIdentityError("reused PID")
    assert g.check((7, 1.0)) == "resource_identity_changed"
