import json

import pytest

from local_ai_hub.recipe_discovery_hardware import detect_recipe_discovery_hardware


def snapshot(inventory, probe=False):
    calls = []

    def detect(profile, *, include_openvino):
        calls.append((profile, include_openvino))
        return inventory

    result = detect_recipe_discovery_hardware(
        hardware_detector=detect, probe_openvino=probe,
        memory_sampler=lambda: None, gpu_telemetry_sampler=lambda: {},
        cpu_isa_detector=lambda: None, disk_media_detector=lambda p: {},
    )
    assert calls == [("auto", probe)]
    return result


@pytest.mark.parametrize("available", [False, None, 1, "true"])
def test_physical_npu_hint_does_not_prove_runtime(available):
    result = snapshot({"npus": [{"backend": "openvino", "device": "NPU",
                                 "runtime_available": available}]})
    assert result["capabilities"]["openvino"] is None
    assert "openvino_npu" not in result["capabilities"]
    assert result["static_capabilities"]["reported_accelerator_backends"] == ["openvino"]


def test_enumerated_devices_are_not_placement_proof():
    result = snapshot({"openvino_devices": [
        {"backend": "openvino", "kind": "gpu", "runtime_available": True},
        {"backend": "openvino", "device": "NPU.0", "runtime_available": True},
    ]}, probe=True)
    assert result["capabilities"]["openvino"] is True
    assert result["capabilities"]["openvino_gpu"] is True
    assert result["capabilities"]["openvino_npu"] is True
    assert result["sample_provenance"]["openvino"] == {
        "probe_requested": True, "enumerated_device_kinds": ["gpu", "npu"],
        "device_placement_verified": False,
    }


@pytest.mark.parametrize("probe", [1, None, "true"])
def test_invalid_probe_rejected(probe):
    with pytest.raises(ValueError, match="probe_openvino"):
        snapshot({}, probe)


def test_cli_api_probe_is_explicit_and_never_uses_supplied_hardware(tmp_path, monkeypatch):
    from local_ai_hub import physical_memory, http_routes_post
    from tools import recipe_discovery

    calls = []

    def detect(**kwargs):
        calls.append(kwargs)
        return {"capabilities": {}, "available_resources": {}}

    monkeypatch.setattr(physical_memory, "detect_local_recipe_hardware", detect)
    monkeypatch.setattr(http_routes_post, "_persisted_recipe_experiment_ids", lambda *a: ([], True))
    payload = {"role": "embedding", "candidates": [], "probe_openvino": True}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    recipe_discovery._read_input(str(path), hardware_detector=detect)
    http_routes_post.build_recipe_discovery_response(payload)
    assert calls == [{"probe_openvino": True}, {"probe_openvino": True}]
    payload["hardware"] = {}
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="probe_openvino"):
        recipe_discovery._read_input(str(path), hardware_detector=detect)
    with pytest.raises(ValueError, match="probe_openvino"):
        http_routes_post.build_recipe_discovery_response(payload)
    assert len(calls) == 2
