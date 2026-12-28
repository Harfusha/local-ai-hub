import sqlite3
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.debug_traces import DebugTraceStore
from local_ai_hub.trace_references import filter_recent_http_trace_refs


def _store(tmp_path, **options):
    return DebugTraceStore({
        "server": {"state_dir": str(tmp_path)},
        "telemetry": {"mode": "full", **options},
    })


def _started(store):
    trace_id = store.start(kind="api_request", initial_event=("request_received", {}))
    assert trace_id and store.retained_ids({trace_id}) == {trace_id}
    return trace_id


def _project_reference(store, trace_id):
    historical = {"observability": {"recent_http": [{"debug_trace_id": trace_id}]}}
    result = filter_recent_http_trace_refs(historical, store)
    assert historical["observability"]["recent_http"][0]["debug_trace_id"] == trace_id
    return result["observability"]["recent_http"][0]["debug_trace_id"]


@pytest.mark.parametrize(("options", "error"), [
    ({"max_events_per_session": 1}, ""),
    ({"max_event_bytes": 100}, "x" * 300),
    ({"max_session_text_bytes": 64}, "x" * 300),
])
def test_finish_does_not_acknowledge_trace_evicted_by_terminal_append(tmp_path, options, error):
    store = _store(tmp_path, **options)
    trace_id = _started(store)
    assert store.finish_receipt(trace_id, state="failed", error=error) == "absent_or_evicted"
    assert not store.retained_ids({trace_id})
    assert store.finish(trace_id, state="failed") is False
    assert _project_reference(store, trace_id) is None


def test_finish_after_earlier_cap_eviction_remains_false(tmp_path):
    store = _store(tmp_path, max_events_per_session=1)
    trace_id = _started(store)
    assert store.event(trace_id, "synthetic", {}) is None
    assert store.finish_receipt(trace_id, state="done") == "absent_or_evicted"
    assert store.finish(trace_id, state="done") is False
    assert _project_reference(store, trace_id) is None


def test_finish_retained_receipt_and_later_expiry_are_distinct(tmp_path):
    store = _store(tmp_path, terminal_ttl_seconds=10)
    trace_id = _started(store)
    assert store.finish_receipt(trace_id, state="done") == "retained"
    assert store.finish(trace_id, state="done") is True
    assert _project_reference(store, trace_id) == trace_id
    assert store.cleanup(now=time.time() + 11)["deleted_sessions"] == 1
    assert _project_reference(store, trace_id) is None


@pytest.mark.parametrize("exception", [sqlite3.OperationalError("disk I/O error"), TimeoutError()])
def test_finish_unavailable_is_not_proof_of_absence(tmp_path, monkeypatch, exception):
    store = _store(tmp_path)
    trace_id = _started(store)

    def unavailable():
        raise exception

    with monkeypatch.context() as patch:
        patch.setattr(store, "_connect", unavailable)
        assert store.finish_receipt(trace_id, state="failed") == "unavailable"
        assert store.finish(trace_id, state="failed") is False
    assert store.retained_ids({trace_id}) == {trace_id}
    assert store.finish_receipt(trace_id, state="failed") == "retained"


@pytest.mark.parametrize("terminal_cap", [False, True])
def test_http_trace_finished_mark_requires_retained_terminal_receipt(
        tmp_path, monkeypatch, terminal_cap):
    from local_ai_hub import http_server
    from local_ai_hub.http_api_request import HttpRequestMixin

    store = _store(tmp_path, max_events_per_session=1 if terminal_cap else 3)
    trace_id = _started(store)
    finishes, updates = [], []
    actual_finish, actual_update = store.finish_receipt, store.update

    def counted_finish(*args, **kwargs):
        result = actual_finish(*args, **kwargs)
        finishes.append(result)
        return result

    def counted_update(*args, **kwargs):
        updates.append(1)
        return actual_update(*args, **kwargs)

    monkeypatch.setattr(store, "finish_receipt", counted_finish)
    monkeypatch.setattr(store, "update", counted_update)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(debug_traces=store))
    handler = SimpleNamespace(
        _debug_trace_id=trace_id,
        _safe_debug_trace_request=HttpRequestMixin._safe_debug_trace_request,
    )
    for _ in range(2):  # _send may call the same finisher again in finally.
        HttpRequestMixin._finish_debug_trace(handler, 500, {"success": False, "error": "synthetic"})
    assert getattr(handler, "_debug_trace_finished", False) is not terminal_cap
    assert getattr(handler, "_debug_trace_terminal_absent", False) is terminal_cap
    # The historical raw reference is not rewritten; the live projection is
    # already responsible for navigation to a retained trace.
    assert handler._debug_trace_id == trace_id
    assert _project_reference(store, trace_id) == (None if terminal_cap else trace_id)
    assert finishes == (["absent_or_evicted"] if terminal_cap else ["retained"])
    assert updates == [1]


@pytest.mark.parametrize("legacy", [False, True])
def test_http_trace_transient_failure_retries_without_latching_absence(monkeypatch, legacy):
    from local_ai_hub import http_server
    from local_ai_hub.http_api_request import HttpRequestMixin

    calls = []
    def finish(*_args, **_kwargs):
        calls.append(1)
        retained = len(calls) == 2
        return retained if legacy else ("retained" if retained else "unavailable")

    field = "finish" if legacy else "finish_receipt"
    store = SimpleNamespace(**{field: finish})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(debug_traces=store))
    handler = SimpleNamespace(
        _debug_trace_id="a" * 32,
        _safe_debug_trace_request=HttpRequestMixin._safe_debug_trace_request,
    )
    for _ in range(2):
        HttpRequestMixin._finish_debug_trace(handler, 200, {"success": True})
    assert calls == [1, 1]
    assert handler._debug_trace_finished is True
    assert not getattr(handler, "_debug_trace_terminal_absent", False)


def test_new_http_trace_resets_old_terminal_absence(monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.http_api_request import HttpRequestMixin

    monkeypatch.setattr(http_server, "APP", None)
    monkeypatch.setattr(http_server, "set_context", lambda **_kwargs: None)
    handler = SimpleNamespace(
        _debug_trace_id="a" * 32,
        _debug_trace_terminal_absent=True,
        headers={},
        _agent=lambda: "synthetic",
    )
    HttpRequestMixin._begin_trace(handler, "/api/example")
    assert handler._debug_trace_id == ""
    assert handler._debug_trace_terminal_absent is False


def test_disabled_capture_and_empty_identity_do_not_claim_absence(tmp_path):
    store = _store(tmp_path)
    trace_id = _started(store)
    assert store.finish_receipt("", state="done") == "unavailable"
    store.enabled = False
    assert store.finish_receipt(trace_id, state="done") == "unavailable"
    assert store.finish(trace_id, state="done") is False
    store.enabled = True
    assert store.retained_ids({trace_id}) == {trace_id}
