from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock
import threading

import pytest

from local_ai_hub import monotonic_deadline
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
from local_ai_hub.monotonic_deadline import DeadlineExceededError, MonotonicDeadline, current_deadline, deadline_scope
from local_ai_hub.pipeline import LocalAgentPipeline
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices
from local_ai_hub.tool_agent import ToolAwareLocalAgent


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=4096.0)
    monkeypatch.setattr(monotonic_deadline, "time", SimpleNamespace(monotonic=lambda: clock.now))
    # Generation's existing retry/scheduler deadline uses the same monotonic clock.
    monkeypatch.setattr("local_ai_hub.service_generation.time.monotonic", lambda: clock.now)
    return clock


def make_pipeline(tmp_path, clock, *, timeout=2.0):
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": timeout},
        "security": {"allowed_roots": [str(tmp_path)]},
        "models": {"fast_code": "fast", "heavy_code": "heavy"},
    }
    calls = []
    service = SimpleNamespace(
        config=config, deterministic=None, code_index=None,
        router=SimpleNamespace(classify=lambda *_args: {
            "task_type": "question", "complexity": "heavy", "semantic_required": True,
        }),
        _hybrid_context=lambda root, *_args, **_kwargs: {
            "success": True, "root": root, "context": "source evidence",
            "evidence": [{"path": "a.py", "evidence_id": "ev-a"}],
        },
        _repo_cache_state=lambda _root: {},
        delegate_repo=lambda _args: calls.append("fallback") or {"success": True, "text": "fallback"},
    )

    def generate(_model, *_args, **kwargs):
        calls.append((kwargs["source"], current_deadline().remaining_seconds))
        clock.now += 0.75
        return {"success": True, "text": "candidate", "model": _model}

    service._generate = generate
    pipeline = LocalAgentPipeline(config, service, None)
    pipeline.planner = SimpleNamespace(plan=lambda *_args: {
        "explorer": True, "worker": True, "critic": True, "confidence": 0.0,
    })
    return pipeline, calls


def solve(pipeline, tmp_path):
    return pipeline.solve_repo({"root": str(tmp_path), "task": "explain the source", "mode": "quality"})


def test_complex_task_prepares_then_solves_without_automatic_critic(tmp_path, clock):
    from local_ai_hub.planner import AdaptivePlanner
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=20)
    pipeline.planner = AdaptivePlanner(pipeline.config)
    pipeline.direct_smart_enabled = True
    pipeline.direct_smart_risk_score = 0
    original = pipeline.services._generate
    prompts = []

    def generate(model, prompt, system, *args, **kwargs):
        prompts.append((model, system))
        return original(model, prompt, system, *args, **kwargs)

    pipeline.services._generate = generate
    result = solve(pipeline, tmp_path)
    assert result["success"] is True
    assert [source for source, _ in calls] == ["pipeline:explorer", "pipeline:worker"]
    assert prompts[0][0] == prompts[1][0]
    assert "ordered small steps" in prompts[0][1]
    assert "Do not solve the task yet" in prompts[0][1]
    assert result["canonical"]["critic"]["used"] is False
    assert result["canonical"]["plan"]["preparation"] is True


def test_preparation_consumes_request_budget_and_preserves_exact_evidence(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock)
    prepare = pipeline.services._hybrid_context

    def slow_context(*args, **kwargs):
        clock.now += 3
        return prepare(*args, **kwargs)

    pipeline.services._hybrid_context = slow_context
    result = solve(pipeline, tmp_path)
    assert result["success"] is False
    assert result["timed_out"] is True
    assert result["incomplete"] is True
    assert result["pipeline"]["failed_stage"] == "context"
    assert result["repo_context"]["evidence"] == [{"path": "a.py", "evidence_id": "ev-a"}]
    assert "text" not in result
    assert calls == []
    assert current_deadline() is None


def test_stages_share_remaining_budget_and_late_result_cannot_complete_request(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock)
    result = solve(pipeline, tmp_path)
    assert [source for source, _remaining in calls] == ["pipeline:explorer", "pipeline:worker", "pipeline:critic"]
    assert [remaining for _source, remaining in calls] == pytest.approx([2, 1.25, 0.5])
    assert result["error_code"] == "request_deadline_exceeded"
    assert result["canonical"]["worker"]["text"] == "candidate"
    assert result["pipeline"]["failed_stage"] == "critic"
    assert "text" not in result


def test_failed_quality_critic_preserves_worker_candidate_as_incomplete(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=20)
    generate = pipeline.services._generate
    def fail_critic(*args, **kwargs):
        if kwargs["source"] == "pipeline:critic":
            calls.append(("pipeline:critic", current_deadline().remaining_seconds))
            return {"success": False, "error": "provider unavailable"}
        return generate(*args, **kwargs)
    pipeline.services._generate = fail_critic
    result = solve(pipeline, tmp_path)
    assert result["success"] is False and result["incomplete"] is True
    assert result["canonical"]["worker"]["text"] == "candidate"
    assert result["pipeline"]["degraded"] is True
    assert result["verification_incomplete"] is True
    assert result["pipeline"]["failed_stage"] == "critic"
    assert [source for source, _ in calls] == ["pipeline:explorer", "pipeline:worker", "pipeline:critic"]


@pytest.mark.parametrize("mode", ["quality", "adaptive"])
def test_failed_explorer_uses_retrieved_evidence_for_planned_worker(tmp_path, clock, mode):
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=20)
    pipeline.explorer_skip_worker_confidence = 0
    pipeline.direct_smart_risk_score = 100
    generate = pipeline.services._generate
    def fail_explorer(*args, **kwargs):
        if kwargs["source"] == "pipeline:explorer":
            calls.append(("pipeline:explorer", current_deadline().remaining_seconds))
            return {"success": False, "error_code": "provider_unavailable"}
        return generate(*args, **kwargs)
    pipeline.services._generate = fail_explorer
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "explain the source", "mode": mode})
    assert result["success"] is True and result["text"].startswith("candidate")
    assert result["pipeline"]["degraded"] is True
    assert result["pipeline"]["explorer_failure"] == "provider_unavailable"
    assert result["repo_context"]["evidence"][0]["evidence_id"] == "ev-a"
    expected = ["pipeline:explorer", "pipeline:worker"]
    if mode == "quality":
        expected.append("pipeline:critic")
    assert [source for source, _ in calls] == expected


def test_expired_explorer_never_starts_plain_or_repository_fallback(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock)

    def slow_explorer(*_args, **_kwargs):
        clock.now += 3
        return {"success": False, "error": "backend timed out"}

    pipeline.tool_agent = SimpleNamespace(run=slow_explorer)
    result = solve(pipeline, tmp_path)
    assert result["timed_out"] is True
    assert calls == []


@pytest.mark.parametrize("flag", ["outcome_unknown", "cleanup_unconfirmed", "in_progress"])
def test_deadline_does_not_discard_uncertain_backend_outcome(tmp_path, clock, flag):
    pipeline, calls = make_pipeline(tmp_path, clock)

    def interrupted(*_args, **_kwargs):
        clock.now += 3
        return {"success": False, "error": "backend cleanup pending", flag: True}

    pipeline.tool_agent = SimpleNamespace(run=interrupted)
    result = solve(pipeline, tmp_path)
    assert result["timed_out"] is True
    assert result[flag] is True
    assert result["retryable"] is False
    assert calls == []


@pytest.mark.parametrize("stage", ["explorer", "worker", "critic"])
@pytest.mark.parametrize("flag", ["outcome_unknown", "cleanup_unconfirmed", "in_progress"])
def test_unresolved_stage_never_falls_back_or_claims_success_before_deadline(tmp_path, clock, stage, flag):
    pipeline, plain_calls = make_pipeline(tmp_path, clock, timeout=30)
    tool_calls = []

    def run(model, role, *_args, **_kwargs):
        tool_calls.append(role)
        if role == stage:
            return {"success": False, "error": "result not confirmed", flag: True, "terminal": False,
                    "scheduler_job_id": 42}
        return {"success": True, "text": "candidate", "model": model}

    pipeline.tool_agent = SimpleNamespace(run=run)
    result = solve(pipeline, tmp_path)
    assert result["success"] is False
    assert result["incomplete"] is True
    assert result[flag] is True
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert result["scheduler_job_id"] == 42
    assert "timed_out" not in result
    assert result["repo_context"]["evidence"][0]["evidence_id"] == "ev-a"
    assert result["pipeline"]["failed_stage"] == stage
    assert tool_calls == ["explorer", "worker", "critic"][:["explorer", "worker", "critic"].index(stage) + 1]
    assert plain_calls == []


def test_tool_stages_reassess_each_request_with_fresh_deadline(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=10)
    assert solve(pipeline, tmp_path)["success"] is True
    assert len(calls) == 3
    clock.now += 100
    result = solve(pipeline, tmp_path)
    assert result["success"] is True
    assert len(calls) == 6
    assert result["canonical"]["worker"]["cache_hit"] is False
    assert calls[3][1] == pytest.approx(10)


def test_nested_request_cannot_reset_parent_deadline(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=10)
    parent = MonotonicDeadline.from_timeout(0.5)
    with deadline_scope(parent):
        result = solve(pipeline, tmp_path)
        assert current_deadline() is parent
    assert result["timed_out"] is True
    assert calls == [("pipeline:explorer", 0.5)]


def test_cancellation_keeps_its_identity_when_deadline_is_expired(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=0)
    event = threading.Event()
    event.set()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        result = solve(pipeline, tmp_path)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["cancelled"] is True
    assert "timed_out" not in result
    assert calls == []


@pytest.mark.parametrize("elapsed", [0, 3])
def test_concurrent_cancellation_keeps_unknown_cleanup_state(tmp_path, clock, elapsed):
    pipeline, calls = make_pipeline(tmp_path, clock)
    event = threading.Event()

    def interrupted(*_args, **_kwargs):
        clock.now += elapsed
        event.set()
        return {"success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
                "in_progress": True, "terminal": True, "scheduler_job_id": 42,
                "request_id": "pending-request", "poll_after_seconds": 0.25}

    pipeline.tool_agent = SimpleNamespace(run=interrupted)
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        result = solve(pipeline, tmp_path)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["cancelled"] is True
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert result["in_progress"] is True
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert result["scheduler_job_id"] == 42
    assert result["request_id"] == "pending-request"
    assert result["poll_after_seconds"] == 0.25
    assert calls == []


def test_cancellation_racing_deadline_keeps_pending_recovery_handles(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock)
    event = threading.Event()

    def completed_stage(_args, progress):
        progress["canonical"] = {"worker": {
            "success": False, "outcome_unknown": True, "in_progress": True,
            "terminal": False, "scheduler_job_id": 43, "request_id": "pending-worker",
            "poll_after_seconds": 0.5,
        }}
        clock.now += 3
        event.set()
        raise DeadlineExceededError("worker")

    pipeline._solve_repo = completed_stage
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        result = solve(pipeline, tmp_path)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["cancelled"] is True
    assert result["outcome_unknown"] is True
    assert result["in_progress"] is True
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert result["scheduler_job_id"] == 43
    assert result["request_id"] == "pending-worker"
    assert result["poll_after_seconds"] == 0.5
    assert "timed_out" not in result
    assert calls == []


def test_direct_exact_answer_still_uses_no_model(tmp_path, clock):
    pipeline, calls = make_pipeline(tmp_path, clock)
    pipeline.services.router.classify = lambda *_args: {"semantic_required": False}
    pipeline.services.deterministic = SimpleNamespace(render_answer=lambda _value: "a.py:1")
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": True, "evidence": [{"path": "a.py"}],
    }
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "where is the symbol?"})
    assert result["success"] is True
    assert result["pipeline"]["ollama_calls"] == 0
    assert calls == []


def test_real_generation_handoff_reuses_parent_deadline(tmp_path, clock):
    seen = []

    class Runtime:
        def is_online(self):
            return True

        def request(self, _endpoint, _payload, **kwargs):
            seen.append(kwargs)
            clock.now += 0.25
            return {"response": "observed answer", "done": True}

    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 30},
        "models": {"fast_code": "qwen2.5-coder:3b"},
        "cache": {"generation": False},
        "resilience": {"model_fallback_enabled": False},
    }
    service = LocalAIServices(
        config, Runtime(), SimpleNamespace(submit=lambda _model, **kwargs: kwargs["execute"]()),
        MagicMock(), MagicMock(), MagicMock(), RepositoryTools(config),
    )
    service.semantic_cache = SimpleNamespace(get=lambda *_args: (None, 0), set=lambda *_args: None)
    parent = MonotonicDeadline.from_timeout(5)
    with deadline_scope(parent):
        clock.now += 3
        for source in ("pipeline:explorer", "pipeline:worker"):
            result = service._generate("qwen2.5-coder:3b", "task", "system", 64, 0.1,
                                       source=source, priority=5, use_cache=False, internal=True)
            assert result["success"] is True
    assert [item["deadline"] for item in seen] == [parent.deadline, parent.deadline]
    assert [item["timeout"] for item in seen] == pytest.approx([2, 1.75])


def test_tool_loop_queue_and_backend_use_parent_deadline(tmp_path, clock):
    seen = []
    queues = []

    class Runtime:
        def request(self, endpoint, _payload, **kwargs):
            if endpoint == "/api/show":
                return {"capabilities": []}
            seen.append(kwargs)
            return {"message": {"content": "bounded answer"}, "done": True}

    def submit(_model, **kwargs):
        queues.append(kwargs["wait_timeout"])
        clock.now += 0.5
        return kwargs["execute"]()

    services = SimpleNamespace(
        config={}, runtime=Runtime(), scheduler=SimpleNamespace(submit=submit),
        _battery_context_budget_factor=lambda: 1.0,
        _available_vram_mb=lambda: None,
        repo_tools=SimpleNamespace(_root=lambda root: root), _repo_cache_state=lambda _root: {},
    )
    preprocessor = SimpleNamespace(
        touch_if_registered=lambda _root: None, context_revision=lambda _root: "cold",
        compact_context=lambda *_args: "",
    )
    agent = ToolAwareLocalAgent(
        {"local_tools": {"bootstrap_deterministic_tools": False}}, services, preprocessor,
        SimpleNamespace(workspace_id=lambda _root: "workspace"),
    )
    parent = MonotonicDeadline.from_timeout(2)
    with deadline_scope(parent):
        result = agent.run("qwen2.5-coder:3b", "explorer", "explain", str(tmp_path), 64, 5)
    assert result["success"] is True
    assert queues == [2]
    assert seen == [{"timeout": 1.5, "deadline": parent.deadline}]


@pytest.mark.parametrize("source", ["backend", "scheduler"])
@pytest.mark.parametrize("response,terminal", [
    ({"in_progress": True}, False),
    ({"in_progress": True, "terminal": True}, False),
    ({"outcome_unknown": True, "terminal": False}, False),
    ({"cleanup_unconfirmed": True, "terminal": False}, False),
    ({"_lah_partial_response": True, "terminal": False}, False),
    ({"outcome_unknown": True, "terminal": True}, True),
    ({"outcome_unknown": True}, True),
])
def test_direct_tool_agent_preserves_unresolved_recovery_state(tmp_path, source, response, terminal):
    pending = {**response, "scheduler_job_id": 44, "request_id": "pending-agent", "poll_after_seconds": 0.5}

    class Runtime:
        def request(self, endpoint, _payload, **_kwargs):
            return {"capabilities": []} if endpoint == "/api/show" else pending

    def submit(_model, **kwargs):
        return pending if source == "scheduler" else kwargs["execute"]()

    services = SimpleNamespace(
        config={}, runtime=Runtime(), scheduler=SimpleNamespace(submit=submit),
        _battery_context_budget_factor=lambda: 1.0,
        _available_vram_mb=lambda: None,
        repo_tools=SimpleNamespace(_root=lambda root: root), _repo_cache_state=lambda _root: {},
    )
    preprocessor = SimpleNamespace(
        touch_if_registered=lambda _root: None, context_revision=lambda _root: "cold",
        compact_context=lambda *_args: "",
    )
    agent = ToolAwareLocalAgent(
        {"local_tools": {"bootstrap_deterministic_tools": False}}, services, preprocessor,
        SimpleNamespace(workspace_id=lambda _root: "workspace"),
    )
    result = agent.run("qwen2.5-coder:3b", "explorer", "explain", str(tmp_path), 64, 5)
    assert result["success"] is False
    assert result["terminal"] is terminal
    assert result["retryable"] is False
    assert result["_cacheable"] is False
    assert result["scheduler_job_id"] == 44
    assert result["request_id"] == "pending-agent"
    assert result["poll_after_seconds"] == 0.5
    for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response"):
        if response.get(flag):
            assert result[flag] is True


@pytest.mark.parametrize("boundary", ["backend", "scheduler", "cache"])
@pytest.mark.parametrize("state,terminal,elapsed", [
    ({"in_progress": True}, False, 0),
    ({"in_progress": True, "terminal": True}, False, 3),
    ({"outcome_unknown": True, "terminal": False}, False, 0),
    ({"cleanup_unconfirmed": True, "terminal": False}, False, 0),
    ({"_lah_partial_response": True, "terminal": False}, False, 0),
    ({"outcome_unknown": True, "terminal": True}, True, 0),
    ({"in_progress": True, "_lah_repetition_loop_detected": True, "output_truncated": True}, False, 0),
    ({"outcome_unknown": True, "terminal": False, "_lah_repetition_loop_detected": True,
      "_lah_backend_completed": True}, False, 0),
    ({"cleanup_unconfirmed": True, "terminal": False, "_lah_repetition_loop_detected": True,
      "_lah_backend_completed": True}, False, 0),
    ({"_lah_partial_response": True, "_lah_repetition_loop_detected": True}, True, 0),
    ({"_lah_repetition_loop_detected": True}, True, 0),
])
def test_real_generation_keeps_unresolved_state_without_fallback_or_cache_write(
    tmp_path, clock, boundary, state, terminal, elapsed,
):
    requested, fallback = "qwen2.5-coder:7b", "qwen2.5-coder:14b"
    recovery = {
        "scheduler_job_id": 45, "scheduler_state": "running", "job_id": "job-45",
        "operation_id": "operation-45", "request_id": "request-45", "status": "pending",
        "poll_after_seconds": 0.5, "retry_after_seconds": 1,
    }
    pending = {
        "success": True, "error": "result awaits confirmation", "error_code": "backend_result_pending",
        "text": "Unconfirmed evidence. " * 100, **state, **recovery,
    }
    submitted, called = [], []

    def pending_result():
        clock.now += elapsed
        return dict(pending)

    class Runtime:
        def is_online(self):
            return True

        def request(self, _endpoint, payload, **_kwargs):
            called.append(payload["model"])
            return pending_result() if payload["model"] == requested else {"response": "fallback", "done": True}

    def submit(model, **kwargs):
        submitted.append(model)
        return pending_result() if boundary == "scheduler" else kwargs["execute"]()

    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 30},
        "models": {"fast_code": "qwen2.5-coder:3b", "heavy_code": requested, "reasoning": fallback},
        "resilience": {"model_fallback_enabled": True, "serve_stale_on_error": True},
        "token_saving": {"compact_responses": True},
    }
    service = LocalAIServices(
        config, Runtime(), SimpleNamespace(submit=submit), MagicMock(),
        ArtifactStore(tmp_path, max_inline_chars=1000), MagicMock(), RepositoryTools(config),
    )
    service.semantic_cache = SimpleNamespace(get=MagicMock(return_value=(None, 0)), set=MagicMock())
    service.stale_generation_cache = MagicMock()
    service.stale_generation_cache.get.return_value = {"success": True, "text": "stale answer"}
    cache = MagicMock()
    cache.get.side_effect = (lambda _key: pending_result()) if boundary == "cache" else lambda _key: None
    service.generation_cache.enabled = True
    service.generation_cache.cache = cache
    with deadline_scope(MonotonicDeadline.from_timeout(2)):
        result = service._generate(requested, "Explain the local implementation.", "system", 64, 0.1,
                                   source="pipeline:worker", priority=5)
    assert result["success"] is False
    assert result["incomplete"] is True
    assert result["terminal"] is terminal, result
    assert result["retryable"] is False
    # Generation strips internal cache controls from its public result.
    assert "_cacheable" not in result
    assert result["error_code"] == "backend_result_pending"
    if elapsed > 2:
        assert result["artifact"] is None
        assert result["artifact_unavailable"] is True
        assert result["output_truncated"] is True
    else:
        assert result["artifact"]["id"]
    assert result["text"].startswith("Unconfirmed evidence.")
    for key, value in recovery.items():
        assert result[key] == value
    for key, value in state.items():
        if key != "terminal":
            assert result[key] == value
    if state.get("_lah_repetition_loop_detected"):
        assert result["outcome_unknown"] is True
    assert submitted == ([] if boundary == "cache" else [requested])
    assert called == ([requested] if boundary == "backend" else [])
    assert service.fallback_count == 0
    cache.set.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    service.stale_generation_cache.get.assert_not_called()
    service.stale_generation_cache.set.assert_not_called()
    assert service.telemetry.record_error.call_args.kwargs["retryable"] is False


def test_pipeline_keeps_full_answer_unless_explicitly_capped(tmp_path, clock):
    pipeline, _ = make_pipeline(tmp_path, clock, timeout=20)
    answer = "source-backed answer " * 400
    pipeline.services._generate = lambda model, *args, **kwargs: {
        "success": True, "text": answer, "model": model,
    }
    pipeline.planner = SimpleNamespace(plan=lambda *args: {
        "explorer": True, "worker": False, "critic": False, "confidence": 0.9,
    })
    result = solve(pipeline, tmp_path)
    assert result["text"] == answer
    assert "output_truncated" not in result

    pipeline.max_final_chars = 100
    limited = solve(pipeline, tmp_path)
    assert limited["text"] == answer[:100]
    assert limited["output_truncated"] is True
    assert limited["original_text_chars"] == len(answer)


@pytest.mark.parametrize("flags", [
    {"output_truncated": True}, {"partial": True}, {"incomplete": True},
    {"complete": False}, {"stop_reason": "length"},
    {"final_response_produced": False}, {"final_response_status": "truncated"},
])
def test_pipeline_stops_on_incomplete_stage_output(tmp_path, clock, flags):
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=20)
    def generate(model, *args, **kwargs):
        calls.append(kwargs["source"])
        return {"success": True, "text": "partial content", "model": model, **flags}
    pipeline.services._generate = generate
    result = solve(pipeline, tmp_path)
    assert len(calls) == 1
    assert result["success"] is False
    assert result["incomplete"] is True
    assert result["error_code"] == "pipeline_stage_output_incomplete"
    assert result["canonical"]["explorer"]["text"] == "partial content"
    assert result["pipeline"]["skipped_stages"] == ["fallback_after_partial_output"]


@pytest.mark.parametrize(("task", "expected"), [
    ("Explain address prefixes", False), ("Explain the fixture", False),
    ("Fix address handling", True), ("Review diff for address handling", True),
])
def test_pipeline_impact_only_for_change_terms(tmp_path, clock, task, expected):
    pipeline, _ = make_pipeline(tmp_path, clock, timeout=20)
    impact_calls = []
    def impact(*args):
        impact_calls.append(args)
        return {"success": True, "risk": {"score": 0, "level": "low"}}
    pipeline.services.repo_impact = impact
    result = pipeline.solve_repo({"root": str(tmp_path), "task": task, "mode": "quality"})
    assert result["success"] is True
    assert bool(impact_calls) is expected


@pytest.mark.parametrize("with_tools", [False, True])
def test_shared_model_pipeline_propagates_selected_stage_strategy(tmp_path, clock, with_tools):
    pipeline, _calls = make_pipeline(tmp_path, clock, timeout=20)
    pipeline.config["models"].update({"fast_code": "shared", "heavy_code": "shared", "reasoning": "shared", "opencode": "shared"})
    pipeline.planner = SimpleNamespace(plan=lambda *_args: {"explorer": True, "worker": True, "critic": False, "preparation": True, "confidence": 0.0})
    calls = []
    def record(model, role, strategy):
        calls.append((model, role, strategy))
        return {"success": True, "text": "candidate", "model": model}
    if with_tools:
        pipeline.tool_agent = SimpleNamespace(run=lambda model, role, *_a, **k: record(model, role, k["task_strategy"]))
    else:
        pipeline.services._generate = lambda model, *_a, **k: record(model, k["source"].split(":")[-1], k["route"]["task_strategy"])
    result = solve(pipeline, tmp_path)
    assert result["success"] is True, result
    assert calls == [("shared", "explorer", "smart"), ("shared", "worker", "smart")]


@pytest.mark.parametrize("adaptive,ceiling", [(False, 64), (True, 32768), (True, 512)])
def test_tool_agent_retains_explicit_strategy_at_metadata_scheduler_and_chat(tmp_path, adaptive, ceiling):
    model = "minicpm5:15b"
    calls = []
    class Runtime:
        supports_task_strategy_routing = True
        def request(self, endpoint, payload, **kwargs):
            calls.append((endpoint, payload, kwargs["task_strategy"]))
            if endpoint == "/api/show":
                return {"capabilities": []}
            return {"message": {"content": "bounded answer"}, "done": True}
    queue = []
    def submit(requested, **kwargs):
        queue.append((requested, kwargs["task_strategy"]))
        return kwargs["execute"]()
    cfg = {"models": {"fast_code": model, "heavy_code": model, "opencode": model}, "model_execution": {
        "fast": {"context_tokens": 4096}, "smart": {"context_tokens": 8192},
    }, "local_tools": {"bootstrap_deterministic_tools": False}}
    services = SimpleNamespace(config=cfg, runtime=Runtime(), scheduler=SimpleNamespace(submit=submit),
        _battery_context_budget_factor=lambda: 1.0, _available_vram_mb=lambda: 8192,
        repo_tools=SimpleNamespace(_root=lambda root: root), _repo_cache_state=lambda _root: {})
    preprocessor = SimpleNamespace(touch_if_registered=lambda _root: None, context_revision=lambda _root: "cold", compact_context=lambda *_args: "")
    agent = ToolAwareLocalAgent(cfg, services, preprocessor, SimpleNamespace(workspace_id=lambda _root: "workspace"))
    result = agent.run(model, "worker", "explain", str(tmp_path), ceiling, 5, task_strategy="smart", adaptive_output=adaptive)
    assert result["success"] is True, result
    assert queue == [(model, "smart")]
    assert [(endpoint, strategy) for endpoint, _, strategy in calls] == [("/api/show", "smart"), ("/api/chat", "smart")]
    assert calls[1][1]["options"]["num_ctx"] == 8192
    output = calls[1][1]["options"]["num_predict"]
    if adaptive and ceiling > 8192:
        from local_ai_hub.execution_admission import model_input_tokens
        assert 2048 < output < 8192 - model_input_tokens(calls[1][1])
    else:
        assert output == ceiling


def test_quality_pipeline_adaptive_stage_ceilings_preserve_caller_limit(tmp_path, clock):
    from local_ai_hub.planner import AdaptivePlanner
    pipeline, calls = make_pipeline(tmp_path, clock, timeout=20)
    pipeline.planner = AdaptivePlanner(pipeline.config)
    pipeline.direct_smart_enabled = True
    pipeline.direct_smart_risk_score = 0
    original = pipeline.services._generate
    limits = []
    def generate(model, prompt, system, max_tokens, *args, **kwargs):
        limits.append((kwargs["source"], max_tokens, kwargs["adaptive_output"]))
        return original(model, prompt, system, max_tokens, *args, **kwargs)
    pipeline.services._generate = generate
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "explain the source", "mode": "quality",
                                  "max_tokens": 4000, "execution_budget": {"max_output_tokens": 16000}})
    assert result["success"] is True, result
    assert limits == [("pipeline:explorer", 8000, True), ("pipeline:worker", 4000, True)]
