from __future__ import annotations

from types import SimpleNamespace
import threading

import pytest

from local_ai_hub.services import LocalAIServices


def service(installed=True):
    result = LocalAIServices.__new__(LocalAIServices)
    result.config = {"models": {"fast_code": "draft", "draft_code": "tiny", "heavy_code": "draft"},
                     **({"_execution_manifest": {}} if installed else {})}
    result.commands = None
    return result


def test_explicit_installed_cascade_rejected_before_any_model_call():
    hub = service()
    hub._generate = lambda *_a, **_k: pytest.fail("unqualified compound recipe")
    result = hub.speculative_draft({"task": "fix", "use_cascade": True})
    assert result["error_code"] == "model_task_not_qualified" and result["operation_not_started"] is True


@pytest.mark.parametrize("flag", ["use_cascade", "smart_review", "verify_tests"])
def test_speculative_flags_require_actual_booleans(flag):
    hub = service()
    hub._generate = lambda *_a, **_k: pytest.fail("invalid request reached backend")
    result = hub.speculative_draft({"task": "fix", flag: "false"})
    assert result["error_code"] == "invalid_request"


def test_failed_first_cascade_attempt_preserves_recovery_and_stops_fallback():
    hub = service(installed=False)
    calls = []
    failure = {"success": False, "outcome_unknown": True, "in_progress": True,
               "error_code": "running", "job_id": "existing-owner", "retryable": False, "terminal": False}
    hub._generate = lambda *_a, **_k: calls.append(1) or dict(failure)
    result = hub.speculative_draft({"task": "fix", "use_cascade": True})
    assert len(calls) == 1
    assert all(result[key] == value for key, value in failure.items())


@pytest.mark.parametrize("during_review", [False, True])
def test_cancellation_does_not_replace_unknown_backend_recovery(during_review):
    hub = service()
    cancel = threading.Event()
    unknown = {"success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
               "job_id": "owned-running-job", "terminal": False, "retryable": False}
    calls = []

    def generate(*_args, **_kwargs):
        calls.append(1)
        if during_review and len(calls) == 1:
            return {"success": True, "model": "draft", "text": "pass"}
        cancel.set()
        return dict(unknown)

    hub._generate = generate
    result = hub.speculative_draft({"task": "fix", "smart_review": during_review}, cancel_event=cancel)
    assert all(result[key] == value for key, value in unknown.items())
    assert len(calls) == 1 + int(during_review)


@pytest.mark.parametrize("review", [
    "This is not approved, true is a keyword.",
    '{"approved":"true","confidence":0.5,"summary":"text"}',
    '{"approved":true,"confidence":NaN,"summary":"text"}',
])
def test_review_needs_strict_json_boolean_and_finite_confidence(review):
    hub = service()
    results = iter(({"success": True, "model": "draft", "text": "pass"},
                    {"success": True, "model": "draft", "text": review}))
    hub._generate = lambda *_a, **_k: next(results)
    result = hub.speculative_draft({"task": "fix", "smart_review": True})
    assert result["error_code"] == "invalid_review_output" and result["validated"] is False


def test_same_model_review_is_refinement_and_result_names_actual_draft_model():
    hub = service()
    results = iter(({"success": True, "model": "actual", "text": "pass"},
        {"success": True, "model": "actual", "text": '{"approved":false,"confidence":0.8,"summary":"true alone is insufficient"}'}))
    hub._generate = lambda *_a, **_k: next(results)
    result = hub.speculative_draft({"task": "fix", "smart_review": True})
    assert result["model"] == "actual" and result["validated"] is False
    review = result["verification"]["smart_review"]
    assert review["approved"] is False and review["assessment"] == "same_model_refinement"
    assert review["independent_evidence"] is False


def test_benchmark_uses_qualified_boundary_and_stops_at_denial():
    hub = service()
    hub.tuner = None
    hub.runtime = SimpleNamespace(request=lambda *_a, **_k: pytest.fail("raw unqualified benchmark"))
    calls = []
    def generate(*args, **kwargs):
        calls.append((args, kwargs))
        return {"success": False, "error_code": "model_task_not_qualified", "terminal": True, "retryable": False}
    hub._generate = generate
    result = hub.benchmark()
    assert result["success"] is False and len(calls) == 1
    assert calls[0][1]["allow_model_fallback"] is False and calls[0][1]["use_cache"] is False
    assert result["results"][0]["error_code"] == "model_task_not_qualified"
