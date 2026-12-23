from types import SimpleNamespace

from local_ai_hub.http_post_context import _run_adaptive_context_pack
from local_ai_hub.request_budget import ExecutionBudget, current_execution_budget


def test_context_uses_server_deadline_and_respects_explicit_budget():
    config = {
        "_execution_manifest": {},
        "hardware": {"profile": "cpu"},
        "server": {"request_timeout_seconds": 90},
    }
    limits = []

    def retrieve(_request, *, mode, since_hash):
        limits.append(current_execution_budget().limits["timeout_seconds"])
        return {"success": True}

    services = SimpleNamespace(config=config, adaptive_context_pack=retrieve)
    args = {"request": object(), "mode": "adaptive", "since_hash": ""}
    assert _run_adaptive_context_pack(services, args)["success"]
    assert _run_adaptive_context_pack(services, {**args, "execution_budget": {"timeout_seconds": 4}})["success"]
    assert limits == [90, 4]
    assert ExecutionBudget.from_request(config, action="context").limits["timeout_seconds"] == 90
    assert ExecutionBudget.from_request(config, action="ordinary").limits["timeout_seconds"] == 15


def test_context_phase_measurements_follow_dashboard_diagnostics(monkeypatch, tmp_path):
    from local_ai_hub import http_server
    from local_ai_hub.http_post_context import handle_context_pack

    clock_calls = []
    def clock():
        clock_calls.append(1)
        return len(clock_calls) / 1000

    app = SimpleNamespace(
        config={}, debug_traces=SimpleNamespace(enabled=False),
        services=SimpleNamespace(fast_context=lambda _request: {"success": True, "context": "facts"}),
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "time", SimpleNamespace(perf_counter=clock))
    responses = []
    handler = SimpleNamespace(
        _context_retrieval_mode=lambda _payload: "fast",
        _send=lambda status, body: responses.append((status, body)),
    )
    payload = {"root": str(tmp_path), "query": "find source", "mode": "fast"}
    handle_context_pack(handler, "/api/context/pack", payload)
    assert responses[-1][0] == 200
    assert "phase_timings_ms" not in responses[-1][1] and not clock_calls

    app.debug_traces.enabled = True
    handle_context_pack(handler, "/api/context/pack", payload)
    assert responses[-1][0] == 200
    assert responses[-1][1]["phase_timings_ms"]["total_ms"] > 0
    assert clock_calls
