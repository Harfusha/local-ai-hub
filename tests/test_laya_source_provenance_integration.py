import hashlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace

from tools.model_training.laya_backend import _validate_laya_row

import pytest

from local_ai_hub.app import LocalAIApp
from local_ai_hub.agent_tasks import CompletionGateError
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.laya_decisions import DecisionCategory
from local_ai_hub.tool_agent import ToolAwareLocalAgent






def test_training_backend_accepts_opaque_confirmation_event_id_and_rejects_malformed():
    targets = {"model_route": "fast"}
    target_sha256 = hashlib.sha256(
        json.dumps(targets, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    candidate_hash = "a" * 64
    row = {
        "id": "candidate-event-proof",
        "group_id": "group-event-proof",
        "state": "opaque test state",
        "questions": {"model_route": {"type": "choice", "criteria": {"fast": "fast route"}}},
        "expected": targets,
        "source_sha256": candidate_hash,
        "provenance": {
            "source": "laya_candidate_store",
            "data_class": "local_scoped",
            "candidate_id": "candidate-event-proof",
            "candidate_sha256": candidate_hash,
            "repository_scope_sha256": "b" * 64,
            "task_id": "task-event-proof",
            "session_id": "session-event-proof",
            "evidence_ids": ["ev-event-proof"],
            "label_provenance": {
                "status": "verified",
                "method": "local_operator_confirmation",
                "rubric_version": "laya-source-label-v1",
                "target_sha256": target_sha256,
                "confirmation_event_id": "evt_" + "c" * 32,
            },
        },
    }

    _validate_laya_row(row, source=Path("candidate-export.jsonl"), line_number=1)
    row["provenance"]["label_provenance"]["confirmation_event_id"] = "evt_" + "Z" * 32
    with pytest.raises(ValueError, match="confirmation_event_id must be an opaque event ID"):
        _validate_laya_row(row, source=Path("candidate-export.jsonl"), line_number=1)
    del row["provenance"]["label_provenance"]["confirmation_event_id"]
    _validate_laya_row(row, source=Path("legacy-candidate-export.jsonl"), line_number=1)


def test_typed_decision_entrypoint_respects_explicit_disable_without_checkpoint_lookup():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"decision_ml": {"enabled": False}}
    operation = {
        "action": "evaluate_context_source",
        "task_id": "task-1",
        "session_id": "session-1",
        "evidence": {"gap_code": "unresolved_evidence_gap"},
    }

    with pytest.raises(RuntimeError, match="typed decision inference is disabled"):
        app.evaluate_laya_context_source(operation, root="")








def test_laya_runtime_decision_uses_existing_metadata_telemetry():
    app = LocalAIApp.__new__(LocalAIApp)
    calls = []
    app.telemetry = SimpleNamespace(
        record_laya_decision=lambda metadata, **identity: calls.append((metadata, identity)) or True
    )
    request = SimpleNamespace(
        repository_id="repo-1", task_id="task-1", session_id="session-1",
        provider_label="generic_mcp",
    )
    metadata = {"decision_id": "laya-1", "suggestion": "indexed"}
    decision = SimpleNamespace(metadata=lambda: metadata)

    app._record_laya_runtime_decision(request, decision)

    assert calls == [(
        metadata,
        {"repository_id": "repo-1", "task_id": "task-1", "session_id": "session-1", "provider_label": "generic_mcp"},
    )]
    assert calls[0][0]["provider_label"] == "generic_mcp"


def test_laya_runtime_decision_telemetry_failure_is_logged_without_raising():
    app = LocalAIApp.__new__(LocalAIApp)
    warnings = []

    def fail_recording(*_args, **_kwargs):
        raise RuntimeError("telemetry unavailable")

    app.telemetry = SimpleNamespace(record_laya_decision=fail_recording)
    app.logger = SimpleNamespace(warning=lambda *args: warnings.append(args))
    request = SimpleNamespace(
        repository_id="repo-1", task_id="task-1", session_id="session-1",
        provider_label="generic_mcp",
    )
    decision = SimpleNamespace(metadata=lambda: {"decision_id": "laya-1"})

    assert app._record_laya_runtime_decision(request, decision) is False
    assert warnings == [("Laya decision telemetry failed: %s", "RuntimeError")]


def test_laya_runtime_decision_telemetry_rejection_is_logged_without_raising():
    app = LocalAIApp.__new__(LocalAIApp)
    warnings = []
    app.telemetry = SimpleNamespace(record_laya_decision=lambda *_args, **_kwargs: False)
    app.logger = SimpleNamespace(warning=lambda *args: warnings.append(args))
    request = SimpleNamespace(
        repository_id="repo-1", task_id="task-1", session_id="session-1",
        provider_label="generic_mcp",
    )
    decision = SimpleNamespace(metadata=lambda: {"decision_id": "laya-1"})

    assert app._record_laya_runtime_decision(request, decision) is False
    assert warnings == [("Laya decision telemetry was not recorded",)]


@pytest.mark.parametrize(
    ("gate_passes", "expected_suggestion"),
    [(True, "ready"), (False, "not_ready")],
)
def test_laya_completion_gap_baseline_comes_from_server_completion_gate(
    gate_passes, expected_suggestion
):
    app = LocalAIApp.__new__(LocalAIApp)
    calls = []

    def validate_completion(task_id):
        calls.append(task_id)
        if not gate_passes:
            raise CompletionGateError("authoritative gate did not pass")

    app.agent_tasks = SimpleNamespace(validate_completion=validate_completion)
    request = SimpleNamespace(
        category=DecisionCategory.COMPLETION_GAP,
        evidence_ids=("E" + "a" * 20,),
    )
    task = SimpleNamespace(
        task_id="task-1",
        checkpoint=SimpleNamespace(evidence_ids=request.evidence_ids),
    )

    baseline = app._derive_laya_decision_baseline(request, task)

    assert calls == ["task-1"]
    assert baseline == {
        "method": "agent_os_completion_gate",
        "suggestion": expected_suggestion,
        "evidence_id": request.evidence_ids[0],
    }


def test_completion_gap_baseline_requires_task_checkpoint_evidence():
    app = LocalAIApp.__new__(LocalAIApp)
    app.agent_tasks = SimpleNamespace(
        validate_completion=lambda *_args: pytest.fail("baseline must not run without task evidence")
    )
    request = SimpleNamespace(
        category=DecisionCategory.COMPLETION_GAP,
        evidence_ids=("E" + "a" * 20,),
    )
    task = SimpleNamespace(
        task_id="task-1",
        checkpoint=SimpleNamespace(evidence_ids=("E" + "b" * 20,)),
    )

    assert app._derive_laya_decision_baseline(request, task) is None


def test_unsupported_laya_decision_category_has_no_server_baseline():
    app = LocalAIApp.__new__(LocalAIApp)
    app.agent_tasks = SimpleNamespace(
        validate_completion=lambda *_args: pytest.fail("unsupported category must not check completion")
    )
    request = SimpleNamespace(
        category=DecisionCategory.MODEL_ROUTE,
        evidence_ids=("E" + "a" * 20,),
    )

    assert app._derive_laya_decision_baseline(request, "task-1") is None


@pytest.fixture
def pinned_test_checkpoint(tmp_path):
    checkpoint = tmp_path / "revision-1"
    manifest = {}
    for relative in ("model.safetensors", "tokenizer/tokenizer.json"):
        path = checkpoint / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = b"fixture only" if relative.endswith(".safetensors") else b"{}"
        path.write_bytes(payload)
        manifest[relative] = hashlib.sha256(payload).hexdigest()
    return {"checkpoint_path": str(checkpoint), "revision": checkpoint.name, "expected_sha256": manifest}


def test_decision_gate_ignores_legacy_laya_model_toggle():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"laya": {"enabled": False}, "decision_ml": {"enabled": True}}
    assert app._decision_inference_enabled() is True
    app.config = {"laya": {"enabled": True}, "decision_ml": {"enabled": False}}
    assert app._decision_inference_enabled() is False
    app.config = {"laya": {"enabled": False}}
    assert app._decision_inference_enabled() is True


def test_typed_laya_decision_rejects_missing_server_baseline_before_inference(tmp_path, monkeypatch, pinned_test_checkpoint):
    app = LocalAIApp.__new__(LocalAIApp)
    task = SimpleNamespace(task_id="task-1")
    app._laya_inference_enabled = lambda: True
    app.config = {
        "laya": {
            "runtime": pinned_test_checkpoint,
        },
        "server": {"state_dir": str(tmp_path / "state")},
    }
    app.agent_tasks = SimpleNamespace()
    app.evidence = object()
    app.laya_candidates = SimpleNamespace(
        _find_task=lambda *_args: task,
        _session_for_task=lambda _task: "session-1",
        _candidate_input=lambda value: value,
        _validate_context_source_evidence=lambda *_args, **_kwargs: None,
    )
    app._derive_laya_decision_baseline = lambda *_args: None
    app._get_laya_runtime_adapter = lambda *_args, **_kwargs: pytest.fail(
        "Laya must not run when no deterministic baseline exists"
    )
    monkeypatch.setattr(
        "local_ai_hub.project_config.resolve_project_context",
        lambda *_args: SimpleNamespace(coordination_id="repo-1"),
    )
    operation = {
        "action": "evaluate_decision",
        "task_id": "task-1",
        "decision": {
            "category": "model_route",
            "evidence_ids": ["E" + "a" * 20],
            "options": ["fast", "smart"],
            "state": {"request_kind": "code"},
            "training_content": {},
        },
    }

    with pytest.raises(ValueError, match="deterministic server baseline"):
        app.evaluate_laya_decision(operation, root=str(tmp_path))


def test_typed_retrieval_advisory_accepts_pipeline_hybrid_baseline(tmp_path, monkeypatch, pinned_test_checkpoint):
    from local_ai_hub.laya_decisions import DecisionCategory

    evidence_id = "E" + "a" * 20
    app = LocalAIApp.__new__(LocalAIApp)
    app._laya_runtime_adapter_lock = threading.Lock()
    app._laya_inference_enabled = lambda: True
    app.config = {
        "laya": {
            "enabled": True,
            "runtime": pinned_test_checkpoint,
        },
        "models": {},
        "server": {"state_dir": str(tmp_path / "state")},
    }
    app.agent_tasks = SimpleNamespace()
    app.evidence = object()
    app.laya_lifecycle = object()
    app.laya_candidates = SimpleNamespace(
        _find_task=lambda *_args: pytest.fail("request scope must not resolve an Agent OS task"),
        _session_for_task=lambda _task: pytest.fail("request scope must not resolve a task session"),
        _candidate_input=lambda value: value,
        _validate_context_source_evidence=lambda *_args, **_kwargs: None,
        capture_runtime_outcome=lambda *_args, **_kwargs: pytest.fail("request decisions are not training candidates"),
    )
    app._record_laya_decision_eligibility = lambda _request: True
    app._record_laya_runtime_decision = lambda *_args: None
    app._record_laya_capture_observation = lambda *_args, **_kwargs: True

    class Adapter:
        def evaluate_decision(self, request, _decision_input, **kwargs):
            assert request.category is DecisionCategory.RETRIEVAL_STRATEGY
            assert kwargs["outcome_recorder"] is not None
            decision = SimpleNamespace(
                success=True,
                status=SimpleNamespace(value="success"),
                suggestion="hybrid",
                reason_codes=("EVIDENCE_SUFFICIENT",),
                metadata=lambda: {"success": True},
            )
            outcome = SimpleNamespace(
                decision=decision,
                runtime=SimpleNamespace(provider="stub", revision="revision-1", latency_ms=1),
            )
            kwargs["outcome_recorder"](request, _decision_input, outcome)
            return outcome

    app._get_laya_runtime_adapter = lambda *_args, **_kwargs: Adapter()
    monkeypatch.setattr(
        "local_ai_hub.project_config.resolve_project_context",
        lambda *_args: SimpleNamespace(coordination_id="repo-retrieval"),
    )
    operation = {
        "action": "evaluate_decision",
        "decision": {
            "category": "retrieval_strategy",
            "evidence_ids": [evidence_id],
            "options": ["lexical_bm25", "hybrid"],
            "state": {"context_source": "hybrid"},
            "training_content": {"task_input": "find the relevant code"},
        },
    }

    result = app.evaluate_laya_decision(
        operation,
        root=str(tmp_path),
        _server_baseline={
            "method": "hybrid_context_default",
            "suggestion": "hybrid",
            "evidence_id": evidence_id,
        },
    )

    assert result["success"] is True
    assert result["baseline"]["method"] == "hybrid_context_default"
    assert result["decision"]["suggestion"] == "hybrid"
    assert result["capture_status"] == "not_eligible"
    assert "candidate" not in result


def test_taskless_context_source_uses_repository_scope_and_skips_supervised_capture(tmp_path, monkeypatch, pinned_test_checkpoint):
    evidence_ids = ("E" + "a" * 20, "F" + "b" * 20)
    app = LocalAIApp.__new__(LocalAIApp)
    app._laya_runtime_adapter_lock = threading.Lock()
    app._laya_inference_enabled = lambda: True
    app.config = {
        "laya": {"runtime": pinned_test_checkpoint},
        "models": {}, "server": {"state_dir": str(tmp_path / "state")},
    }
    app.agent_tasks = SimpleNamespace()
    app.agent_memory = object()
    app.evidence = object()
    app.laya_lifecycle = object()
    app.laya_candidates = SimpleNamespace(
        _find_task=lambda *_args: pytest.fail("taskless context source must not resolve a task"),
        _session_for_task=lambda *_args: pytest.fail("taskless context source must not derive a session"),
        _candidate_input=lambda candidate: candidate,
        _validate_context_source_evidence=lambda candidate, **kwargs: (
            pytest.fail("taskless memory must remain repository-scoped")
            if "task_id" in kwargs and kwargs["task_id"] is not None else None
        ),
        capture_runtime_outcome=lambda *_args, **_kwargs: pytest.fail("request outcomes are not candidates"),
    )
    app._record_laya_decision_eligibility = lambda request: True
    observed = []
    app._record_laya_runtime_decision = lambda request, *_args: observed.append(
        (request.task_id, request.session_id)
    )
    app._record_laya_capture_observation = lambda *_args, **_kwargs: True

    class Adapter:
        def evaluate_decision(self, request, _evidence, **kwargs):
            decision = SimpleNamespace(
                success=True, status=SimpleNamespace(value="success"), suggestion="indexed",
                reason_codes=("EVIDENCE_SUFFICIENT",),
            )
            outcome = SimpleNamespace(
                decision=decision,
                runtime=SimpleNamespace(provider="stub", revision="revision-1", latency_ms=1),
                capture_status="recorded",
            )
            kwargs["outcome_recorder"](request, _evidence, outcome)
            return outcome

    app._get_laya_runtime_adapter = lambda *_args, **_kwargs: Adapter()
    monkeypatch.setattr(
        "local_ai_hub.project_config.resolve_project_context",
        lambda *_args, **_kwargs: SimpleNamespace(coordination_id="repo-request"),
    )
    operation = {
        "action": "evaluate_context_source",
        "evidence": {
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["indexed", "rag"],
            "freshness_codes": ["current", "unknown"],
            "coverage_codes": ["complete", "partial"],
            "evidence_ids": list(evidence_ids),
        },
    }

    result = app.evaluate_laya_context_source(operation, root=str(tmp_path))

    assert result["success"] is True
    assert result["baseline"] == {
        "method": "retrieval_rank_order", "suggestion": "indexed", "evidence_id": evidence_ids[0],
    }
    assert result["capture_status"] == "not_eligible"
    assert "candidate" not in result
    assert observed == [(None, None)]


def test_laya_decision_operation_rejects_caller_supplied_baseline():
    app = LocalAIApp.__new__(LocalAIApp)
    operation = {
        "action": "evaluate_decision",
        "task_id": "task-1",
        "decision": {
            "category": "completion_gap",
            "evidence_ids": ["E" + "a" * 20],
            "options": ["ready", "not_ready"],
            "state": {"complete": "false"},
            "training_content": {},
            "baseline": {"method": "agent_os_completion_gate", "suggestion": "ready"},
        },
    }

    with pytest.raises(ValueError, match="decision input fields invalid"):
        app.evaluate_laya_decision(operation, root="unused")


def _evidence_item(root, name, text, sources):
    path = root / name
    path.write_text(text + "\n", encoding="utf-8")
    return {
        "path": name,
        "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "start_line": 1,
        "end_line": 1,
        "text": text,
        "sources": sources,
    }


def test_repo_search_and_evidence_get_bind_routes_in_real_evidence_store(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    indexed = _evidence_item(root, "indexed.py", "indexed fact", ["lexical"])
    rag = _evidence_item(root, "rag.py", "rag fact", ["rag"])
    evidence = EvidenceStore(tmp_path / "state")
    services = SimpleNamespace(
        repo_search=lambda *_args, **_kwargs: {
            "root": str(root),
            "result_source": "hybrid",
            "results": [indexed, rag],
        }
    )
    agent = ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.services = services
    agent.evidence = evidence

    search_result = agent._execute_tool("repo_search", {"query": "fact"}, str(root), str(root))
    evidence_ids = [item["evidence_id"] for item in search_result["results"]]

    assert search_result["progressive_disclosure"] is True
    assert evidence.validate_source_provenance(
        evidence_ids, ["indexed", "rag"], root=str(root)
    ) is True
    assert evidence.validate_source_provenance(
        evidence_ids, ["rag", "indexed"], root=str(root)
    ) is False

    fetched = agent._execute_tool(
        "evidence_get", {"evidence_id": evidence_ids[0]}, str(root), str(root)
    )

    assert fetched["success"] is True
    assert evidence.validate_source_provenance(
        [evidence_ids[0]], ["artifact"], root=str(root)
    ) is True
    assert evidence.validate_source_provenance(
        [evidence_ids[0]], ["artifact"], root=str(tmp_path)
    ) is False

    # A retained evidence ID must report stale after its source changes.
    assert fetched["source_verified"] is True and fetched["stale"] is False
    (root / "indexed.py").write_text("changed source", encoding="utf-8")
    stale = agent._execute_tool(
        "evidence_get", {"evidence_id": evidence_ids[0]}, str(root), str(root)
    )
    assert stale["success"] is True
    assert stale["stale"] is True and stale["source_verified"] is False
    assert stale["text"] == fetched["text"]
    assert evidence.get(evidence_ids[0], root=str(tmp_path))["success"] is False


def test_typed_laya_decision_keeps_deterministic_baseline_and_skips_unverified_capture(monkeypatch, tmp_path):
    app = LocalAIApp.__new__(LocalAIApp)
    eligibility = []
    decisions = []
    app.config = {
        "server": {"state_dir": str(tmp_path)},
        "laya": {"enabled": True},
    }
    app.telemetry = SimpleNamespace(
        record_laya_eligibility=lambda **event: eligibility.append(event) or True,
        record_laya_decision=lambda metadata, **identity: decisions.append((metadata, identity)) or True,
    )
    app.logger = SimpleNamespace(warning=lambda *_args, **_kwargs: None)
    app.agent_tasks = SimpleNamespace()
    app.evidence = object()
    app.laya_candidates = SimpleNamespace(
        _candidate_input=lambda value: value,
        _validate_context_source_evidence=lambda *_args, **_kwargs: None,
    )
    evidence_id = "E" + "a" * 20
    monkeypatch.setattr(
        "local_ai_hub.project_config.resolve_project_context",
        lambda *_args, **_kwargs: SimpleNamespace(coordination_id="repo-1"),
    )
    result = app.evaluate_laya_decision(
        {
            "action": "evaluate_decision",
            "decision": {
                "category": "context_budget",
                "evidence_ids": [evidence_id],
                "options": ["compact", "standard"],
                "state": {"current_tokens": "1200"},
                "training_content": {},
            },
        },
        root=str(tmp_path),
    )

    assert result["decision"]["status"] == "success"
    assert result["decision"]["suggestion"] == "standard"
    assert result["decision"]["reason_codes"] == ["MODEL_UNAVAILABLE"]
    assert result["baseline"]["method"] == "repo_context_token_budget"
    assert result["baseline"]["suggestion"] == "standard"
    assert result["capture_status"] == "not_eligible"
    assert result["model_artifact_revision"] is None
    assert len(eligibility) == 1
    assert eligibility[0]["mode"] == "advisory"
    assert eligibility[0]["category"] == "context_budget"
    assert len(decisions) == 1
    assert decisions[0][0]["backend"] is None
    assert decisions[0][0]["fallback_used"] is True
