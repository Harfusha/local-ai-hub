from local_ai_hub.service_delegation import ServiceDelegationMixin


def test_suite_uses_effective_foreground_route_once():
    calls = []

    class Service(ServiceDelegationMixin):
        config = {"models": {"primary": "current", "fast_code": "qwen2.5-coder:3b",
                             "heavy_code": "old-heavy", "reasoning": "old-reasoning"}}
        tuner = None

        def _generate(self, model, *args, **kwargs):
            calls.append(model)
            return {"success": True, "model": model, "text": "OK"}

    result = Service().benchmark()
    assert result["success"] is True
    assert calls == ["current"]


def test_suite_does_not_dispatch_retired_host_model(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")

    class Service(ServiceDelegationMixin):
        config = {"models": {"primary": "library/qwen2.5-coder:3b-instruct-q4_K_M"}}
        tuner = None

        def _generate(self, *args, **kwargs):
            raise AssertionError("Retired model must not be dispatched")

    result = Service().benchmark()
    assert result["success"] is False
    assert result["operation_not_started"] is True


def test_scaffold_uses_same_validated_route_as_foreground():
    calls = []

    class Service(ServiceDelegationMixin):
        config = {"models": {"primary": " invalid ", "fast_code": "current"}}

        def _generate(self, model, *args, **kwargs):
            calls.append(model)
            return {"success": True, "model": model, "text": "def f(): pass"}

    result = Service().task_scaffold({"prompt": "Make f"})
    assert result["success"] is True
    assert calls == ["current"]
