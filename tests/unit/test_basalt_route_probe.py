from local_ai_hub import basalt_provider


def test_multiple_routes_share_one_hardware_snapshot(tmp_path, monkeypatch):
    calls = []

    def detect(profile, **kwargs):
        calls.append((profile, kwargs))
        return {"basalt": {"compatible": True, "candidate": True}}

    monkeypatch.setattr(basalt_provider, "detect_hardware", detect)
    engine, python, present = (tmp_path / name for name in ("engine.exe", "python.exe", "present.basalt"))
    for path in (engine, python, present):
        path.touch()
    config = {"hardware": {"profile": "high"}, "basalt": {
        "enabled": True, "executable": str(engine), "python": str(python), "models": {
            "present": {"pack": str(present), "alias": "present"},
            "missing": {"pack": str(tmp_path / "missing.basalt"), "alias": "missing"}}}}
    router = basalt_provider.BasaltProviderRouter.from_config(config)
    assert calls == [("high", {"include_openvino": False})]
    assert router.preparation_blocker("missing") == "basalt_model_pack_missing"
    assert router.preparation_blocker("present") is None
    assert [row["name"] for row in router.listing()] == ["present"]
