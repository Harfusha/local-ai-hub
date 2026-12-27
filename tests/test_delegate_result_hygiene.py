from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub.service_delegation import ServiceDelegationMixin


@pytest.mark.parametrize("task_type, role", [
    ("code", "fast_code"), ("review", "heavy_code"),
    ("reasoning", "reasoning"), ("general", "general"),
])
@pytest.mark.parametrize("depth", ["fast", "heavy"])
def test_delegate_preserves_selected_role_across_depth(task_type, role, depth):
    from local_ai_hub.router import ModelRouter

    models = {"fast_code": "fast", "heavy_code": "heavy", "reasoning": "reason", "general": "general"}
    roles = []

    def generate(*_args, **kwargs):
        roles.append(kwargs["project_role"])
        return {"success": True, "text": "Answer"}

    service = SimpleNamespace(
        router=ModelRouter({"models": models}),
        _resident_optimize=lambda route, *_args: route,
        _resolve_local_task_project=lambda _root: (None, "", "", ""),
        _generate=generate,
        config={},
    )
    delegate = getattr(ServiceDelegationMixin.delegate, "__wrapped__", ServiceDelegationMixin.delegate)
    result = delegate(service, {"task": "Inspect source.", "task_type": task_type, "complexity": depth},
                      laya_checked=True)
    assert result["success"] is True
    assert roles == [role]


def test_foreground_role_tracks_explicit_advisory_and_resident_selection():
    from local_ai_hub.router import foreground_route_role

    assert foreground_route_role({"task_type": "reasoning", "laya_model_route": "smart"}) == "reasoning"
    assert foreground_route_role({"task_type": "review", "laya_model_route": "fast"}) == "fast_code"
    assert foreground_route_role({"task_type": "reasoning", "resident_execution_role": "fast_code"}) == "fast_code"
    assert foreground_route_role({"task_type": "reasoning", "resident_execution_role": "fast_code",
                                  "laya_model_route": "smart", "advisory_execution_role": "heavy_code"}) == "heavy_code"


def test_delegate_revalidates_trusted_advisory_project_role():
    from local_ai_hub.router import ModelRouter

    roles = []

    def apply_settings(model, payload, *, settings, role):
        roles.append(role)
        return ("project-heavy" if role == "heavy_code" else model), payload

    def generate(model, *_args, **kwargs):
        assert model == "project-heavy"
        assert kwargs["project_role"] == "heavy_code"
        return {"success": True, "text": "Answer"}

    service = SimpleNamespace(
        router=ModelRouter({"models": {"fast_code": "host-fast", "heavy_code": "host-heavy"}}),
        _resolve_local_task_project=lambda _root: (SimpleNamespace(settings={}), "", "", ""),
        model_policy=SimpleNamespace(apply_project_settings=apply_settings),
        _generate=generate, config={},
    )
    delegate = getattr(ServiceDelegationMixin.delegate, "__wrapped__", ServiceDelegationMixin.delegate)
    args = {"task": "Inspect source.", "task_type": "code", "model": "project-heavy"}
    result = delegate(service, args, laya_checked=True, advisory_execution_role="heavy_code")
    assert result["success"] is True
    assert roles == ["heavy_code"]
    denied = delegate(service, {**args, "model": "other"}, laya_checked=True,
                      advisory_execution_role="heavy_code")
    assert denied["success"] is False
    assert denied["error_code"] == "model_override_not_configured"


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
