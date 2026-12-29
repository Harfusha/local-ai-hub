"""Deferred release receipts must not turn uncertainty into confirmed release."""

from types import SimpleNamespace
import threading

import pytest

from local_ai_hub import http_server
from local_ai_hub.preprocess_storage import PreprocessStorageMixin


@pytest.fixture
def witness(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(http_server, "_MODE_UNLOAD_STATUS", {})
    monkeypatch.setattr(http_server, "_operational_mode_api", lambda: SimpleNamespace(
        _empty_torch_cuda_cache=lambda _timeout: calls.append("cuda_cache"),
    ))
    app = SimpleNamespace(config={"server": {"state_dir": tmp_path}}, runtime=SimpleNamespace())
    manager = SimpleNamespace(end_resource_release=lambda token: calls.append(("end_release", token)))

    def run(receipt, *, unavailable=False, error=None):
        def unload(*, timeout_seconds):
            calls.append(("unload", timeout_seconds))
            if error is not None:
                raise error
            return receipt

        app.runtime = SimpleNamespace() if unavailable else SimpleNamespace(unload_configured_models=unload)
        http_server._perform_deferred_gaming_release(app, 31, "owner-release", manager)
        return http_server._get_mode_unload_status(app, 31)

    return app, calls, run


@pytest.mark.parametrize("receipt", [
    {"success": False, "state": "failed", "requested": ["vision"], "unloaded": [],
     "remaining": ["vision"], "failed": {"vision": "unconfirmed"}, "verified": False, "complete": True},
    {"success": False, "state": "partial", "unloaded": ["text"], "remaining": ["vision"],
     "by_runtime": {"smart": {"complete": False}}, "complete": False, "verified": False},
    {"success": False, "state": "pending", "remaining": None, "retryable": True},
    {"success": False, "state": "deferred", "reason": "inference_active", "remaining": None},
    {"success": True, "state": "complete", "requested": ["vision"], "unloaded": ["vision"],
     "remaining": [], "failed": {}, "complete": True, "verified": True, "physical_vram_reclaimed": False},
])
def test_exact_receipt_preserved(witness, receipt):
    _app, calls, run = witness
    assert run(receipt) == receipt
    assert calls == [("unload", 5.0), "cuda_cache", ("end_release", "owner-release")]


def test_missing_state_uses_same_truthful_default_as_immediate_release(witness):
    _app, calls, run = witness
    receipt = {"success": False, "complete": False, "remaining": None, "verified": False}
    assert run(receipt) == {**receipt, "state": "failed"}
    assert calls.count(("unload", 5.0)) == 1
    assert calls[-1] == ("end_release", "owner-release")


@pytest.mark.parametrize("receipt", [None, [], {}, {"success": "false"}, {"success": 1}, {"remaining": []}])
def test_malformed_receipt_is_unknown_not_empty_success(witness, receipt):
    _app, calls, run = witness
    result = run(receipt)
    assert result == {"success": False, "state": "failed", "reason": "invalid_unload_result",
                      "unloaded": [], "remaining": None}
    assert calls.count(("unload", 5.0)) == 1
    assert calls[-1] == ("end_release", "owner-release")


def test_absent_unloader_and_exception_stay_unknown(witness):
    _app, calls, run = witness
    assert run(None, unavailable=True) == {"success": False, "state": "failed", "reason": "unload_unavailable",
                                         "unloaded": [], "remaining": None}
    assert ("unload", 5.0) not in calls
    assert run(None, error=RuntimeError("private error detail")) == {
        "success": False, "state": "failed", "reason": "RuntimeError", "unloaded": [], "remaining": None,
    }
    assert calls.count(("unload", 5.0)) == 1
    assert calls.count(("end_release", "owner-release")) == 2


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("step_state", ["held", "idle", "contention", "unknown"])
def test_deferred_accelerator_release_uses_same_actual_step_ownership_as_immediate(witness, paused, step_state):
    app, calls, run = witness

    class Preprocessor(PreprocessStorageMixin):
        def status(self):
            calls.append("project_status")
            return {"success": True, "paused": paused, "projects": [{"status": "running"}]}

    app.preprocessor = preprocessor = Preprocessor()
    preprocessor._step_locks_guard = threading.Lock()
    lock = threading.Lock()
    preprocessor._step_locks = {"synthetic-root": lock}
    app.embeddings = SimpleNamespace(release=lambda **_kwargs: calls.append("embedding_release"))
    app.reranker = SimpleNamespace(release=lambda **_kwargs: calls.append("reranker_release"))
    if step_state == "held":
        lock.acquire()
    if step_state == "contention":
        preprocessor._step_locks_guard.acquire()
    if step_state == "unknown":
        preprocessor.has_active_project_step = None
    receipt = {"success": True, "state": "complete", "remaining": [], "verified": True}
    try:
        assert run(receipt) == receipt
    finally:
        if step_state == "held":
            lock.release()
        if step_state == "contention":
            preprocessor._step_locks_guard.release()
    expected = step_state == "idle"
    for component in ("embedding_release", "reranker_release", "cuda_cache"):
        assert (component in calls) is expected
    assert "project_status" not in calls
    assert calls.count(("unload", 5.0)) == 1
    assert calls[-1] == ("end_release", "owner-release")
