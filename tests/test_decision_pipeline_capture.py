from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.app import LocalAIApp
from local_ai_hub.model_pipeline import ModelPipelineStore


def _app(tmp_path: Path, monkeypatch, *, enabled: bool, personal: bool = True, store=None,
         session_id: str | None = "session-1"):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    project_id = "11111111-1111-4111-8111-111111111111"
    monkeypatch.setattr("local_ai_hub.retrieval_candidates.project_scope_id", lambda *_: project_id)
    monkeypatch.setattr("local_ai_hub.retrieval_candidates.read_git_project_id", lambda *_: project_id)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    task = SimpleNamespace(task_id="task-1")
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {
        "server": {"state_dir": str(state_dir)},
        "laya": {"enabled": True},
        "training_capture": {"enabled": enabled, "mode": "personal" if personal else "metadata"},
    }
    app.agent_tasks = object()
    app.evidence = object()
    app.model_pipeline = store
    observed = []
    app.training_collector = SimpleNamespace(
        personal_roots=frozenset({str(root.resolve())}) if personal else frozenset(),
        decision_personal_roots=frozenset({str(root.resolve())}) if personal else frozenset(),
        observe_metadata=observed.append,
    )
    app.laya_candidates = SimpleNamespace(
        _find_task=lambda *_args: task,
        _session_for_task=lambda _task: session_id,
        _candidate_input=lambda value: value,
        _validate_context_source_evidence=lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "local_ai_hub.project_config.resolve_project_context",
        lambda *_args, **_kwargs: SimpleNamespace(coordination_id="repo-1"),
    )
    return app, root, observed


def _evaluate(app, root: Path):
    return app.evaluate_laya_decision(
        {
            "action": "evaluate_decision",
            "task_id": "task-1",
            "decision": {
                "category": "context_budget",
                "evidence_ids": ["E" + "a" * 20],
                "options": ["compact", "standard"],
                "state": {"current_tokens": "1200", "request_class": "code"},
                "training_content": {"task_input": "private text must never persist"},
            },
        },
        root=str(root),
        _server_baseline={
            "method": "repo_context_token_budget",
            "suggestion": "standard",
            "evidence_id": "E" + "a" * 20,
        },
    )


def test_authorized_personal_capture_stores_only_typed_features_and_provenance(tmp_path, monkeypatch):
    captured = []

    def record(sample, *, capture_authorized):
        captured.append((sample, capture_authorized))
        return {"record_id": "a" * 32, "duplicate": False, "stage": "raw"}

    queued = []
    app, root, _observed = _app(
        tmp_path, monkeypatch, enabled=True,
        store=SimpleNamespace(record=record, enqueue_teacher=lambda *args, **kw: queued.append((args, kw))),
    )
    result = _evaluate(app, root)

    assert result["capture_status"] == "captured"
    assert result["capture_record_id"] == "a" * 32
    assert len(captured) == 1 and captured[0][1] is True
    sample = captured[0][0]
    assert sample["task_types"] == ["decision", "context_budget"]
    assert queued == [(("a" * 32, "decision"), {"capture_authorized": True})]
    assert sample["role"] == "context_budget"
    assert sample["allowed_options"] == ["compact", "standard"]
    assert sample["contract_version"] == "laya-decision-v1"
    from local_ai_hub.retrieval_candidates import RETRIEVAL_GROUP_ID_SCHEME, retrieval_project_group_id

    assert sample["group_id"] == retrieval_project_group_id(root)
    assert sample["provenance"] == {
        "source": "typed_decision_runtime",
        "group_id_scheme": RETRIEVAL_GROUP_ID_SCHEME,
        "repository_id": "repo-1",
        "task_id": "task-1",
        "session_id": "session-1",
        "evidence_ids": ["E" + "a" * 20],
    }
    assert sample["quality"] == {"status": "unreviewed"}
    assert sample["result"]["model_outcome"] == "unavailable"
    assert sample["result"]["fallback_used"] is True
    serialized = repr(sample)
    assert "private text must never persist" not in serialized
    assert "training_content" not in serialized


def test_capture_persists_unreviewed_example_in_shared_store(tmp_path, monkeypatch):
    store = ModelPipelineStore(tmp_path / "model-training" / "pipeline.sqlite3")
    app, root, _observed = _app(tmp_path, monkeypatch, enabled=True, store=store)
    result = _evaluate(app, root)
    record = store.get_record(result["capture_record_id"], retrieval_authorized=True)
    assert result["capture_status"] == "captured"
    assert record is not None and record["stage"] == "raw"
    assert record["sample"]["quality"] == {"status": "unreviewed"}
    assert "decision" in record["task_types"]
    jobs = store.list_teacher_queue()
    assert len(jobs) == 1 and jobs[0]["task"] == "decision"
    _evaluate(app, root)
    assert len(store.list_teacher_queue()) == 1
    assert "private text must never persist" not in repr(record["sample"])


@pytest.mark.parametrize(
    ("code", "suggestion", "outcome", "fallback"),
    [
        ("INVALID_OUTPUT", "standard", "invalid_output", True),
        ("LOW_SIGNAL", "standard", "low_signal", True),
        ("MODEL_UNAVAILABLE", "standard", "unavailable", True),
        ("LOW_SIGNAL", None, "low_signal", False),
        ("EVIDENCE_SUFFICIENT", "compact", "selected", False),
        ("OTHER", None, "unknown", False),
    ],
)
def test_capture_distinguishes_model_outcome_from_returned_fallback(code, suggestion, outcome, fallback):
    from local_ai_hub.app_laya_runtime import _decision_capture_outcome

    decision = SimpleNamespace(reason_codes=(code,), suggestion=suggestion)
    assert _decision_capture_outcome(decision) == {
        "model_outcome": outcome, "fallback_used": fallback,
    }


@pytest.mark.parametrize(
    "kwargs",
    [
        {"enabled": False, "personal": True, "session_id": "session-1"},
        {"enabled": True, "personal": False, "session_id": "session-1"},
        {"enabled": True, "personal": True, "session_id": None},
    ],
)
def test_capture_stays_off_without_all_explicit_scope_gates(tmp_path, monkeypatch, kwargs):
    writes = []
    app, root, observed = _app(
        tmp_path, monkeypatch, store=SimpleNamespace(
            record=lambda *args, **kw: writes.append((args, kw)),
        ), **kwargs,
    )
    result = _evaluate(app, root)
    assert result["capture_status"] == "not_eligible"
    assert writes == []
    assert observed == ["laya"]


def test_capture_storage_failure_does_not_change_decision_and_logs_only_error_type(tmp_path, monkeypatch):
    warnings = []
    app, root, observed = _app(
        tmp_path, monkeypatch, enabled=True,
        store=SimpleNamespace(record=lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("private data"))),
    )
    app.logger = SimpleNamespace(warning=lambda *args: warnings.append(args))
    result = _evaluate(app, root)
    assert result["decision"]["suggestion"] == "standard"
    assert result["capture_status"] == "failed"
    assert observed == ["laya"]
    assert warnings == [("Decision training capture failed: %s", "OSError")]


def test_queue_failure_keeps_durable_capture_and_does_not_change_decision(tmp_path, monkeypatch):
    warnings = []
    def enqueue(*_args, **_kwargs):
        raise OSError("private queue detail")

    store = SimpleNamespace(record=lambda *_args, **_kwargs: {
        "record_id": "a" * 32, "stage": "raw", "duplicate": False,
    }, enqueue_teacher=enqueue)
    app, root, _ = _app(tmp_path, monkeypatch, enabled=True, store=store)
    app.logger = SimpleNamespace(warning=lambda *args: warnings.append(args))
    result = _evaluate(app, root)
    assert result["capture_status"] == "captured"
    assert result["decision"]["suggestion"] == "standard"
    assert warnings == [("Decision teacher enqueue failed: %s", "OSError")]


def test_missing_pipeline_store_is_reported_without_claiming_capture(tmp_path, monkeypatch):
    app, root, observed = _app(tmp_path, monkeypatch, enabled=True, store=None)
    result = _evaluate(app, root)
    assert result["decision"]["suggestion"] == "standard"
    assert result["capture_status"] == "unavailable"
    assert observed == ["laya"]


def test_decision_group_is_stable_across_enrolled_git_clones(tmp_path, monkeypatch):
    from local_ai_hub import retrieval_candidates

    roots = [tmp_path / name for name in ("clone-a", "clone-b", "other-project")]
    for root in roots:
        (root / ".git").mkdir(parents=True)
    project_ids = {
        roots[0].resolve(): "11111111-1111-4111-8111-111111111111",
        roots[1].resolve(): "11111111-1111-4111-8111-111111111111",
        roots[2].resolve(): "22222222-2222-4222-8222-222222222222",
    }
    monkeypatch.setattr(retrieval_candidates, "project_scope_id", lambda root: project_ids[Path(root).resolve()])
    monkeypatch.setattr(retrieval_candidates, "read_git_project_id", lambda root: project_ids[Path(root).resolve()])

    groups = [retrieval_candidates.retrieval_project_group_id(root) for root in roots]
    assert groups[0] == groups[1]
    assert groups[0] != groups[2]
    assert all(len(group) == 64 and set(group) <= set("0123456789abcdef") for group in groups)


def test_decision_capture_rejects_missing_or_conflicting_git_project_identity(tmp_path, monkeypatch):
    writes = []
    app, root, observed = _app(
        tmp_path, monkeypatch, enabled=True,
        store=SimpleNamespace(record=lambda *args, **kwargs: writes.append((args, kwargs))),
    )
    from local_ai_hub import retrieval_candidates

    for git_id in (None, "33333333-3333-4333-8333-333333333333"):
        monkeypatch.setattr(retrieval_candidates, "read_git_project_id", lambda _root, value=git_id: value)
        result = _evaluate(app, root)
        assert result["capture_status"] == "not_eligible"
    assert writes == []
    assert observed == ["laya", "laya"]


def test_decision_typed_capture_does_not_require_or_expand_retrieval_scope(tmp_path, monkeypatch):
    import os

    from local_ai_hub import retrieval_candidates
    from local_ai_hub.app_laya_runtime import _capture_typed_decision_example
    from local_ai_hub.laya_training_collector import LayaTrainingCollector

    roots = {name: tmp_path / name for name in
             ("local-ai-hub", "manual-approved", "unapproved", "unregistered", "scan2cad", "woodtycoon")}
    for root in roots.values():
        (root / ".git").mkdir(parents=True)
    project_id = "11111111-1111-4111-8111-111111111111"
    monkeypatch.setattr(retrieval_candidates, "project_scope_id", lambda *_: project_id)
    monkeypatch.setattr(retrieval_candidates, "read_git_project_id", lambda *_: project_id)
    store = ModelPipelineStore(tmp_path / "model-training" / "pipeline.sqlite3")
    collector = LayaTrainingCollector(
        enabled=True, mode="personal",
        personal_roots=[str(roots[name]) for name in ("local-ai-hub", "unapproved", "woodtycoon")],
        manual_personal_roots=[str(roots[name]) for name in ("manual-approved", "unregistered")],
    )
    app = SimpleNamespace(
        config={"training_capture": {"enabled": True, "mode": "personal", "decision_text_enabled": True}},
        training_collector=collector, model_pipeline=store,
    )
    def capture(name):
        return _capture_typed_decision_example(
            app,
            request=SimpleNamespace(session_id="session-1", task_id=f"task-{name}",
                                    category=SimpleNamespace(value="context_budget"),
                                    options=("compact", "standard"), repository_id="repo-1",
                                    evidence_ids=()),
            task=object(), root=os.path.normcase(str(roots[name].resolve())),
            features={"current_tokens": 1200}, baseline={"suggestion": "standard"},
            decision=SimpleNamespace(status=SimpleNamespace(value="ok"), suggestion="standard",
                                     reason_codes=("MODEL_UNAVAILABLE",)),
            model_revision=None, content={"task_input": "fixture request context"},
        )

    # Complete registered scope must be established first.
    assert capture("local-ai-hub") == ("not_eligible", None)
    collector.restrict_personal_roots([str(roots[name]) for name in
                                      ("local-ai-hub", "manual-approved", "unapproved", "scan2cad")])
    assert collector.personal_roots == frozenset()
    assert collector._personal_code_routes == {}
    for name in ("unapproved", "unregistered", "scan2cad", "woodtycoon"):
        assert capture(name) == ("not_eligible", None)
    for name in ("local-ai-hub", "manual-approved"):
        assert not collector.content_allowed(roots[name])
        status, record_id = capture(name)
        assert status == "captured"
        row = store.get_record(record_id, retrieval_authorized=True)
        assert row["stage"] == "raw"
        assert set(row["sample"]["input"]) == {"features", "baseline"}
        assert row["sample"]["quality"] == {"status": "unreviewed"}
        assert capture(name) == ("duplicate", record_id)
    assert len(store.list_teacher_queue()) == 2

    # A configured collector cannot bypass capture mode or enrolled Git identity.
    monkeypatch.setattr(retrieval_candidates, "read_git_project_id", lambda *_: None)
    assert capture("local-ai-hub") == ("not_eligible", None)
    monkeypatch.setattr(retrieval_candidates, "read_git_project_id", lambda *_: project_id)
    for enabled, mode in ((False, "personal"), (True, "metadata")):
        inactive = LayaTrainingCollector(enabled=enabled, mode=mode,
                                         personal_roots=[str(roots["local-ai-hub"])])
        inactive.restrict_personal_roots([str(roots["local-ai-hub"])])
        app.training_collector = inactive
        assert capture("local-ai-hub") == ("not_eligible", None)
    app.training_collector = collector

    # Incomplete registry readback revokes even the typed-only scope.
    collector.restrict_personal_roots(())
    assert capture("local-ai-hub") == ("not_eligible", None)
    assert len(store.list_teacher_queue()) == 2

    # Ordinary separately approved code-root and optional text behavior is unchanged.
    code_root = roots["local-ai-hub"] / "src"
    code_root.mkdir()
    with_code = LayaTrainingCollector(
        enabled=True, mode="personal", personal_roots=[str(roots["local-ai-hub"])],
        personal_code_roots=[str(code_root)],
    )
    with_code.restrict_personal_roots([str(roots["local-ai-hub"])])
    app.training_collector = with_code
    status, record_id = capture("local-ai-hub")
    assert status == "captured"
    assert store.get_record(record_id, retrieval_authorized=True)["sample"]["input"]["text"] == (
        "fixture request context")
    assert len(store.list_teacher_queue()) == 3
