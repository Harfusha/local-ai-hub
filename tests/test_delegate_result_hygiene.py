from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub.service_delegation import ServiceDelegationMixin


class _Router:
    def classify(self, *_args):
        return {"task_type": "general", "complexity": "fast", "model": "local-test"}

    def apply_model_override(self, route, _model):
        return route


def test_delegate_removes_internal_reasoning_from_public_result():
    generated = {
        "success": True,
        "text": "A concise answer.",
        "thinking": "internal model reasoning",
    }
    service = SimpleNamespace(
        router=_Router(),
        _resident_optimize=lambda route, *_args: route,
        _resolve_local_task_project=lambda _root: (None, "", "", ""),
        _generate=lambda *_args, **_kwargs: generated,
        config={"_hardware": {"profile": "high"}},
    )

    delegate = getattr(ServiceDelegationMixin.delegate, "__wrapped__", ServiceDelegationMixin.delegate)
    result = delegate(service, {"task": "Explain briefly.", "operation": "explore"}, laya_checked=True)

    assert result["success"] is True
    assert result["text"] == "A concise answer."
    assert "thinking" not in result
    assert generated["thinking"] == "internal model reasoning"
