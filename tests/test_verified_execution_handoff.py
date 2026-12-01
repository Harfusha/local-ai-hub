"""Portable VEE contracts create fresh attempts without importing local proof."""
from __future__ import annotations

import copy
import json
import shutil

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, _encode, validate_knowledge_file
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError
from local_ai_hub.repo_task_handoff import (
    attach_source_dependencies, build_task_handoff, preflight_task_handoffs,
    inspect_handoff_dependencies, preview_handoff_resume, validate_handoff_payload,
)
from local_ai_hub.verified_execution import EXECUTION_KEY


PROJECT_ID = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"


def _repository(tmp_path):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": PROJECT_ID, "mode": "shared",
    }), encoding="utf-8")
    return RepoKnowledgeStore(root)


def _task(store, *, count=2):
    criteria = tuple(f"criterion-{index:03d}" for index in range(count))
    contract = GoalContract(
        goal="Continue a verified change in a new checkout", acceptance_criteria=criteria,
        slo_profile={EXECUTION_KEY: {"version": 1, "units": {
            criterion: {"evidence_type": "test", "depends_on": [criteria[index - 1]] if index else []}
            for index, criterion in enumerate(criteria)
        }}},
    )
    return {"task_id": "original-task", "repo_root": str(store.root), "status": "blocked",
            "contract": contract.to_dict(), "owner": "private-owner", "lease_id": "",
            "verification_receipts": {criteria[0]: "private-receipt"},
            "checkpoint": {"phase": "review", "next_action": "Run the current tests",
                           "blockers": [], "affected_paths": [], "evidence_ids": ["private-evidence"],
                           "state_data": {"private": "private-runtime-data"}}}


def _save(store, record, *, expected="", key="handoff"):
    return store.save(record, expected_revision=expected, owner="operator", idempotency_key=key,
                      authorize_write=lambda: True)


def test_typed_handoff_clone_and_resume_preserve_graph_but_start_without_proof(tmp_path):
    store = _repository(tmp_path)
    task = _task(store)
    before = copy.deepcopy(task)
    record = build_task_handoff(store, task)
    assert _save(store, record)["success"]
    assert task == before
    assert record["payload"]["contract"]["slo_profile"] == task["contract"]["slo_profile"]
    serialized = json.dumps(record)
    for private in (str(store.root), "private-owner", "private-receipt", "private-evidence", "private-runtime-data"):
        assert private not in serialized

    clone = tmp_path / "clone"
    shutil.copytree(store.root, clone, ignore=shutil.ignore_patterns("local"))
    clone_store = RepoKnowledgeStore(clone)
    preview = preview_handoff_resume(clone_store, record["id"])
    assert preview["resume_allowed"] is True
    assert preview["contract"]["slo_profile"] == task["contract"]["slo_profile"]
    tasks = TaskStore(AgentStateStore(tmp_path / "clone-state/agent_state.sqlite"))
    resumed = tasks.create(
        GoalContract.from_dict(preview["contract"]),
        ScopeContext(repository_id=PROJECT_ID, task_id="resumed-task"),
        task_id="resumed-task", repo_root=str(clone), actor="new-owner",
        _handoff_resume={"handoff_id": record["id"], "revision": preview["revision"],
                         "preview_digest": preview["preview_digest"]},
    )
    assert resumed.status.value == "planned"
    assert resumed.owner == "new-owner"
    assert resumed.verification_receipts == {}
    assert resumed.checkpoint.evidence_ids == ()
    assert resumed.contract.slo_profile == task["contract"]["slo_profile"]


def test_large_handoff_keeps_lineage_fences_on_publication(tmp_path):
    store = _repository(tmp_path)
    record = build_task_handoff(store, _task(store, count=512))
    assert len(_encode(record)) > 10_000
    assert len(_encode(record).splitlines()) > 200
    assert _save(store, record)["success"]
    original = store.get("handoff", record["id"], verify_sources=False)
    # A same-attempt edit must read the complete previous graph while checking
    # that the published ancestry is not reset.
    record["payload"]["checkpoint"]["next_action"] = "Review all graph obligations"
    assert _save(store, record, expected=original["revision"], key="updated-handoff")["success"]
    updated = store.get("handoff", record["id"], verify_sources=False)
    assert updated["record"] == record
    record["payload"]["previous_attempt"] = {
        "attempt_id": "previous-attempt", "parent_revision": updated["revision"],
    }
    assert _save(store, record, expected=updated["revision"], key="continued-handoff")["success"]
    latest = store.get("handoff", record["id"], verify_sources=False)
    record["payload"].pop("previous_attempt")
    with pytest.raises(RepoPlanConflictError, match="ancestry"):
        _save(store, record, expected=latest["revision"], key="reset-lineage")


def test_legacy_handoff_without_explicit_graph_remains_readable_but_cannot_resume(tmp_path):
    store = _repository(tmp_path)
    task = _task(store)
    task["contract"]["slo_profile"] = {}
    record = build_task_handoff(store, task)
    assert _save(store, record)["success"]
    preview = preview_handoff_resume(store, record["id"])
    assert preview["dependencies"]["resume_allowed"] is True
    assert preview["resume_allowed"] is False
    assert preview["execution_contract"] == {
        "complete": False, "status": "explicit_verification_graph_required",
    }
    assert preview["contract"]["slo_profile"] == {}


@pytest.mark.parametrize("scope", ["repository", "changes"])
def test_handoff_does_not_transfer_server_attested_inventory_scope(tmp_path, scope):
    store = _repository(tmp_path)
    task = _task(store)
    task["contract"] = GoalContract(
        goal="Repository inventory requires local compilation",
        slo_profile={EXECUTION_KEY: {"version": 1, "inventory": {
            "scope": scope, "resources": ["source.py"],
            "checks": [{"name": "review", "evidence_type": "source_review"}],
        }}},
    ).to_dict()
    with pytest.raises(RepoPlanValidationError, match="inventory"):
        build_task_handoff(store, task)


def test_handoff_rejects_unknown_slo_fields_and_malformed_graph(tmp_path):
    store = _repository(tmp_path)
    task = _task(store)
    task["contract"]["slo_profile"]["private_custom_policy"] = {"receipt": "private"}
    with pytest.raises(RepoPlanValidationError, match="custom SLO"):
        build_task_handoff(store, task)
    task["contract"]["slo_profile"].pop("private_custom_policy")
    record = build_task_handoff(store, task)
    record["payload"]["contract"]["slo_profile"][EXECUTION_KEY]["units"]["criterion-000"].pop("evidence_type")
    with pytest.raises(RepoPlanValidationError):
        validate_handoff_payload(record)
    with pytest.raises(RepoPlanValidationError):
        validate_knowledge_file(f".local-ai-hub/agent-os/handoffs/{record['id']}.json", _encode(record))


def test_portable_graph_preflight_is_read_only(tmp_path):
    store = _repository(tmp_path)
    task = _task(store)
    result = preflight_task_handoffs(store, [task])
    assert result["records"][0]["state"] == "review_required"
    assert not (store.root / ".local-ai-hub/agent-os/handoffs").exists()
    assert not (store.root / ".local-ai-hub/local").exists()


def test_graph_portability_does_not_export_private_source_bytes(tmp_path):
    store = _repository(tmp_path)
    task = _task(store)
    task["checkpoint"]["affected_paths"] = [".env"]
    private = store.root / ".env"
    private.write_bytes(b"private-local-data")
    record = build_task_handoff(store, task)
    with_dependencies = attach_source_dependencies(store, record)
    assert with_dependencies["payload"]["source_dependencies"] == [{"path": ".env", "content_digest": ""}]
    assert "private-local-data" not in json.dumps(with_dependencies)
    assert inspect_handoff_dependencies(store, with_dependencies)["resume_allowed"] is False
    assert private.read_bytes() == b"private-local-data"
    assert not (store.root / ".local-ai-hub/agent-os/handoffs").exists()
