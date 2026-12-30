from __future__ import annotations

from types import SimpleNamespace
import threading

import pytest

from local_ai_hub import decision_artifacts, project_config, trained_models
from local_ai_hub.app import LocalAIApp, _redact_laya_training_text
from local_ai_hub.laya_candidates import LayaCandidateStore


@pytest.fixture(params=["context-source", "typed-decision"])
def laya_request(request, tmp_path, monkeypatch):
    context_sources = {"E" + "a" * 20: "indexed", "E" + "b" * 20: "rag"}
    app = LocalAIApp.__new__(LocalAIApp)
    app._laya_runtime_adapter_lock = threading.RLock()
    app.config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "laya": {"runtime": {
            "hf_repo_id": "Harfusha/local-ai-hub-laya-run-expanded",
            "hf_revision": "a" * 40,
            "hf_sha256": {"model.safetensors": "b" * 64, "tokenizer/tokenizer.json": "c" * 64},
        }},
    }
    app.laya_candidates = LayaCandidateStore
    app.agent_memory = None
    app.evidence = SimpleNamespace(
        get_many=lambda ids, *, verify, root: [
            {"success": verify, "root": root, "evidence_id": evidence_id, "stale": False}
            for evidence_id in ids
        ],
        validate_source_provenance=lambda ids, sources, *, root: (
            root == str(tmp_path.resolve()) and list(zip(ids, sources, strict=True)) == list(context_sources.items())
        ),
    )
    monkeypatch.setattr(
        project_config, "resolve_project_context", lambda *_args: SimpleNamespace(coordination_id="repo-test"),
    )

    if request.param == "context-source":
        operation = {
            "action": "evaluate_context_source",
            "evidence": {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": list(context_sources.values()),
                "freshness_codes": ["current", "current"],
                "coverage_codes": ["partial", "partial"],
                "evidence_ids": list(context_sources),
                "training_content": {},
            },
        }
        method = app.evaluate_laya_context_source
    else:
        operation = {
            "action": "evaluate_decision",
            "decision": {
                "category": "context_budget",
                "evidence_ids": ["ev-test"],
                "options": ["compact", "standard"],
                "state": {"current_tokens": "1200"},
                "training_content": {},
            },
        }
        method = app.evaluate_laya_decision

    return app, lambda: method(operation, root=str(tmp_path))


@pytest.mark.parametrize(
    "models",
    [
        {"allow_hf_downloads": True},
        {"allow_hf_downloads": True, "allow_laya_downloads": False},
        {"allow_hf_downloads": False, "allow_laya_downloads": True},
    ],
    ids=["general-only", "legacy-laya-download-disabled", "legacy-laya-download-opt-in"],
)
def test_typed_decision_never_downloads_a_neural_checkpoint(laya_request, monkeypatch, models):
    app, evaluate = laya_request
    app.config["models"] = models
    download_permissions = []

    def missing_checkpoint(*_args, allow_download):
        download_permissions.append(allow_download)
        raise FileNotFoundError("fixture checkpoint is missing")

    monkeypatch.setattr(trained_models, "download_trained_model", missing_checkpoint)
    result = evaluate()

    assert download_permissions == []
    assert result["decision"]["status"] == "success"
    assert result["decision"]["reason_codes"] == ["MODEL_UNAVAILABLE"]
    assert result["decision"]["suggestion"] == result["baseline"]["suggestion"]
    assert result["model_artifact_revision"] is None


@pytest.mark.parametrize("store_available", [True, False], ids=["evidence-rejected", "store-unavailable"])
def test_typed_decision_checks_evidence_before_resolving_classical_artifact(laya_request, monkeypatch, store_available):
    app, evaluate = laya_request
    app.config["models"] = {"allow_laya_downloads": True}
    app.evidence = SimpleNamespace(get_many=lambda *_args, **_kwargs: []) if store_available else None

    def unexpected_artifact(*_args, **_kwargs):
        pytest.fail("artifact accessed before verifying request evidence")

    monkeypatch.setattr(decision_artifacts, "resolve_active_decision", unexpected_artifact)
    with pytest.raises(ValueError, match="evidence is not authorized and current"):
        evaluate()


def test_laya_training_text_redacts_common_credentials():
    project_key = "sk-proj-" + "abcdefghijklmnopqrstuvwxyz" + "123456"
    private_key_begin = "-----BEGIN " + "PRIVATE KEY-----"
    private_key_end = "-----END " + "PRIVATE KEY-----"
    value = (
        "Authorization: Bearer bearer-secret "
        "https://user:url-secret@example.test/path "
        f"{project_key} "
        f"{private_key_begin}\nprivate-secret\n{private_key_end}"
    )

    redacted = _redact_laya_training_text(value)

    for secret in ("bearer-secret", "url-secret", "sk-proj-", "private-secret"):
        assert secret not in redacted
    assert redacted.count("[REDACTED]") == 4




def test_evaluate_decision_keeps_memory_ids_out_of_model_input(tmp_path, monkeypatch):
    app = LocalAIApp.__new__(LocalAIApp)
    app._laya_runtime_adapter_lock = threading.RLock()
    app.config = {
        "laya": {"runtime": {
            "checkpoint_path": str(tmp_path / "rev-1"),
            "revision": "rev-1",
            "expected_sha256": {"model.safetensors": "a" * 64, "tokenizer/tokenizer.json": "b" * 64},
            "allow_cpu": False,
        }},
        "server": {"state_dir": str(tmp_path / "state")},
    }
    task = SimpleNamespace(context={"session_id": "session-1"})
    app.agent_tasks = object()
    app.agent_memory = object()
    app.evidence = object()
    observed = {}
    app.laya_candidates = SimpleNamespace(
        _find_task=lambda *_args: task,
        _session_for_task=lambda value: value.context["session_id"],
        _candidate_input=lambda candidate: candidate,
        _validate_context_source_evidence=lambda candidate, **kwargs: observed.update(
            candidate=candidate, validation=kwargs,
        ),
        capture_runtime_outcome=lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        project_config,
        "resolve_project_context",
        lambda *_args: SimpleNamespace(coordination_id="repo-coordination-id"),
    )

    class Model:
        def predict(self, features, options):
            observed["model_input"] = dict(features)
            assert options == ("indexed", "rag", "memory")
            return SimpleNamespace(suggestion="indexed", reason="selected")

    monkeypatch.setattr(
        decision_artifacts, "resolve_active_decision", lambda *_args, **_kwargs: (Model(), 7),
    )
    app._record_laya_runtime_decision = lambda *_args: None

    result = app.evaluate_laya_context_source(
        {
            "action": "evaluate_context_source",
            "task_id": "task-1",
            "session_id": "session-1",
            "evidence": {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": ["indexed", "rag", "memory"],
                "freshness_codes": ["current", "current", "current"],
                "coverage_codes": ["partial", "partial", "partial"],
                "evidence_ids": ["ev-indexed", "ev-rag", "ev-memory"],
                "source_record_ids": [None, None, "mem-task"],
                "training_content": {"task_input": "Find missing evidence."},
            },
        },
        root=str(tmp_path), )

    assert result["success"] is True
    assert result["model_artifact_revision"] == 7
    assert observed["candidate"]["source_record_ids"] == [None, None, "mem-task"]
    assert "source_record_ids" not in observed["candidate"]["state"]
    assert "source_record_ids" not in observed["model_input"]
    assert "raw_task_input" not in observed["model_input"]
    assert "mem-task" not in observed["model_input"].values()
    assert observed["validation"]["memory_store"] is app.agent_memory
    assert observed["validation"]["task_id"] == "task-1"
    assert observed["validation"]["session_id"] == "session-1"
    assert observed["validation"]["coordination_id"] == "repo-coordination-id"
