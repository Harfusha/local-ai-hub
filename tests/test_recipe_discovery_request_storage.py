import json
from pathlib import Path

import pytest

from local_ai_hub.recipe_discovery_request import local_sampling_options
from local_ai_hub.recipe_discovery_hardware import detect_recipe_discovery_hardware


@pytest.mark.parametrize("path", ["relative", "//server/share", "\\\\server\\share", "", "a\0b", 42])
def test_invalid_storage_path(path):
    with pytest.raises(ValueError, match="storage_path"):
        local_sampling_options({"storage_path": path})


def test_supplied_snapshot_cannot_request_local_storage(tmp_path):
    with pytest.raises(ValueError, match="storage_path"):
        local_sampling_options({"hardware": {}, "storage_path": str(tmp_path)})


def test_requested_volume_capacity_is_scoped(tmp_path):
    seen = []

    def disk(path):
        seen.append(path)
        return {"free": 5 * 1024**3}

    options = local_sampling_options({"storage_path": str(tmp_path), "probe_openvino": True})
    result = detect_recipe_discovery_hardware(
        **options, hardware_detector=lambda *a, **k: {}, memory_sampler=lambda: None,
        gpu_telemetry_sampler=lambda: {}, cpu_isa_detector=lambda: None,
        disk_sampler=disk, disk_media_detector=lambda p: {},
    )
    assert seen == [Path(tmp_path)]
    assert result["available_resources"]["disk_free_mib"] == 5120
    assert result["sample_provenance"]["disk"]["path_accepted"] is True
    assert result["static_inventory"]["storage"]["scope"] == "requested_path"


def test_cli_api_forward_storage_options(tmp_path, monkeypatch):
    from local_ai_hub import physical_memory, http_routes_post
    from tools import recipe_discovery

    calls = []

    def detect(**options):
        calls.append(options)
        return {"capabilities": {}, "available_resources": {}}

    monkeypatch.setattr(physical_memory, "detect_local_recipe_hardware", detect)
    monkeypatch.setattr(http_routes_post, "_persisted_recipe_experiment_ids", lambda *a: ([], True))
    payload = {"role": "embedding", "candidates": [], "storage_path": str(tmp_path)}
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    recipe_discovery._read_input(str(request), hardware_detector=detect)
    http_routes_post.build_recipe_discovery_response(payload)
    assert calls == [{"disk_path": str(tmp_path)}] * 2
