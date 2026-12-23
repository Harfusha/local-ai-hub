from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub.service_delegation import ServiceDelegationMixin


@pytest.mark.parametrize("flag", [
    {"complete": False}, {"terminal": False}, {"final_response_produced": False},
    {"final_response_status": "truncated"}, {"stop_reason": "length"},
    {"_lah_partial_response": True}, {"outcome_unknown": True},
])
def test_speculative_draft_does_not_promote_incomplete_generation(tmp_path, flag):
    service = SimpleNamespace(config={}, _generate=lambda *_a, **_kw: {
        "success": True, "text": "def f(): pass", **flag,
    })
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "make f", "model": "chosen", "root": str(tmp_path),
    })
    assert result["success"] is False
    assert result["draft"] == ""
    assert all(result[key] == value for key, value in flag.items())


def test_non_python_syntax_is_unknown_and_tests_are_scoped(tmp_path):
    calls = []

    def run(command, root, **kwargs):
        calls.append((command, root))
        return {"success": True, "summary": "passed"}

    service = SimpleNamespace(config={}, _generate=lambda *_a, **_kw: {
        "success": True, "text": "export const x = 1;",
    }, affected_tests=lambda *_a, **_kw: {"suggested_command": "test-command"},
        commands=SimpleNamespace(run=run))
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "make x", "model": "chosen", "root": str(tmp_path),
        "file": "x.js", "verify_tests": True,
    })
    assert result["success"] is True
    assert result["validated"] is False
    assert result["verification"]["syntax_valid"] is None
    assert result["verification"]["tests_scope"] == "temporary_draft_snapshot"
    assert result["verification"]["draft_applied"] is False
    assert len(calls) == 1 and calls[0][0] == "test-command"
    assert calls[0][1] != str(tmp_path.resolve())
    assert not __import__("pathlib").Path(calls[0][1]).exists()


def test_uncertain_test_result_does_not_claim_pass_or_failure(tmp_path):
    service = SimpleNamespace(config={}, _generate=lambda *_a, **_kw: {
        "success": True, "text": "def f(): pass",
    }, affected_tests=lambda *_a, **_kw: {"suggested_command": "test-command"},
        commands=SimpleNamespace(run=lambda *_a, **_kw: {"success": True, "outcome_unknown": True}))
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "make f", "model": "chosen", "root": str(tmp_path),
        "file": "x.py", "verify_tests": True,
    })
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["verification"]["tests_passed"] is None
    assert result["verification"]["draft_applied"] is False


def test_speculative_laya_selection_reaches_generation_route(tmp_path):
    calls = []

    def advise(args, route, task, context, **kwargs):
        route["model"] = "advised"
        return {"model": "advised"}

    def generate(model, *args, **kwargs):
        calls.append((model, kwargs["route"]))
        return {"success": True, "text": "export const x = 1;"}

    service = SimpleNamespace(
        config={}, _generate=generate, _request_laya_model_route=advise,
        router=SimpleNamespace(model_for_role=lambda _role: "default",
                               classify=lambda *_a, **_kw: {}),
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "make x", "root": str(tmp_path),
    })
    assert result["success"] is True
    assert calls[0][0] == calls[0][1]["model"] == calls[0][1]["advisory_model"] == "advised"
