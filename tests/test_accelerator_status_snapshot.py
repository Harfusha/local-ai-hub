from local_ai_hub import accelerators, hardware


def test_status_reuses_configured_hardware_snapshot(monkeypatch):
    def unexpected_probe(_profile):
        raise AssertionError("status should reuse the configured hardware snapshot")

    monkeypatch.setattr(hardware, "detect_hardware", unexpected_probe)
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {})
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: [])
    monkeypatch.setattr(accelerators, "_configured_candidates", lambda *args, **kwargs: [])
    monkeypatch.setattr(accelerators, "_torch_gpu_route_for_hardware", lambda gpus: "cuda" if gpus else None)
    result = accelerators.accelerator_status({"_hardware": {"gpus": [{"name": "GPU"}]}})
    assert result["embedding"]["torch_gpu_available"] is True
