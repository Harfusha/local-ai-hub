import os
from pathlib import Path
import struct
import sys

import pytest

from local_ai_hub import recipe_discovery_storage as storage
from local_ai_hub.recipe_discovery_hardware import detect_recipe_discovery_hardware


@pytest.mark.parametrize(("flag", "expected"), [(0, "non_rotational"), (1, "rotational")])
def test_seek_penalty_descriptor(flag, expected):
    assert storage._seek_penalty_media(struct.pack("<IIBxxx", 12, 12, flag)) == expected


@pytest.mark.parametrize("data", [
    b"", struct.pack("<IIBxxx", 12, 13, 0), struct.pack("<IIBxxx", 12, 12, 2),
    struct.pack("<IIBxxx", 0, 12, 0),
])
def test_malformed_seek_penalty_is_unknown(data):
    assert storage._seek_penalty_media(data) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux sysfs device mapping")
def test_linux_partition_and_stacked_device(tmp_path):
    device = tmp_path.stat().st_dev
    root = tmp_path / "sys"
    disk = tmp_path / "devices" / "disk"
    partition = disk / "part"
    partition.mkdir(parents=True)
    (partition / "partition").write_text("1")
    (disk / "queue").mkdir()
    (disk / "queue" / "rotational").write_text("0")
    root.mkdir()
    (root / f"{os.major(device)}:{os.minor(device)}").symlink_to(partition, target_is_directory=True)
    assert storage._linux_media(tmp_path, root) == "non_rotational"
    (disk / "slaves").mkdir()
    (disk / "slaves" / "other").touch()
    assert storage._linux_media(tmp_path, root) is None


def test_snapshot_scopes_media_and_preserves_unknown(tmp_path):
    seen = []

    def media(path):
        seen.append(path)
        return {"media_type": "rotational", "status": "os_reported", "source": "test"}

    def snapshot(**kwargs):
        return detect_recipe_discovery_hardware(
            hardware_detector=lambda *a, **k: {}, memory_sampler=lambda: None,
            gpu_telemetry_sampler=lambda: {}, cpu_isa_detector=lambda: None,
            disk_sampler=lambda p: {"free": 1024**3}, disk_media_detector=media, **kwargs,
        )

    result = snapshot(disk_path=tmp_path)
    assert seen == [tmp_path]
    assert result["static_inventory"]["storage"] == {
        "media_type": "rotational", "status": "os_reported", "source": "test",
        "scope": "requested_path",
    }
    seen.clear()
    result = snapshot(disk_path="relative")
    assert not seen
    assert result["static_inventory"]["storage"]["media_type"] is None


def test_probe_failure_is_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_windows_media", lambda p: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(sys, "platform", "win32")
    assert storage.recipe_storage_media(tmp_path)["status"] == "unknown"
