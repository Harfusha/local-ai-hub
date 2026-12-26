from local_ai_hub.router import ModelRouter
from local_ai_hub.service_delegation import ServiceDelegationMixin


class Service(ServiceDelegationMixin):
    def __init__(self):
        self.config = {"models": {"primary": "main", "fast_code": "fast", "heavy_code": "old-heavy"}}
        self.router = ModelRouter(self.config)
        self.calls = []

    def _generate(self, model, *args, **kwargs):
        self.calls.append(model)
        if kwargs.get("source") == "second-opinion":
            return {"success": True, "text": '{"approved":true,"confidence":0.8,"summary":"ok"}'}
        return {"success": True, "text": "def f(): return 1", "model": model}


def test_scaffold_prefers_primary_and_preserves_explicit_model():
    service = Service()
    assert service.task_scaffold({"prompt": "Make f"})["success"]
    assert service.calls == ["main"]
    service.calls.clear()
    assert service.task_scaffold({"prompt": "Make f", "model": "chosen"})["success"]
    assert service.calls == ["chosen"]


def test_speculative_review_uses_primary_after_fast_candidate():
    service = Service()
    result = service.speculative_draft({"task": "Make f", "root": "", "smart_review": True})
    assert result["success"]
    assert service.calls == ["fast", "main"]
