"""Verification obligations survive Git publication, rebuild, and offline cutover."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_state_migration import migrate_project_state_on_update
from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.repo_agent_state import rebuild_agent_state_projection
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, _encode, validate_knowledge_file
from local_ai_hub.repo_plan.schema_validation import MAX_PLAN_FILE_BYTES, RepoPlanValidationError
from local_ai_hub.repo_project_tasks import build_project_task_record, load_project_task
from local_ai_hub.verified_execution import EXECUTION_KEY, contract_evidence_types


PROJECT_ID = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
TASK_ID = "task-portable-graph"
TASK_PATH = f".local-ai-hub/agent-os/tasks/{TASK_ID}.json"


def _repository(tmp_path: Path) -> RepoKnowledgeStore:
    root = tmp_path / "repo"
    (root / ".local-ai-hub/agent-os/tasks").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": PROJECT_ID, "mode": "shared",
    }), encoding="utf-8")
    return RepoKnowledgeStore(root)


def _contract() -> GoalContract:
    return GoalContract(
        goal="Review and verify the portable execution graph",
        slo_profile={
            "private_runtime_hint": {"receipt_id": "local-private-receipt"},
            EXECUTION_KEY: {
                "version": 1, "profile": "repository-review",
                "host_continuation": True, "knowledge_guard": True,
                "require_independent_critic": True,
                "required_dimensions": ["review", "behavior"],
                "inventory": {
                    "resources": ["src/alpha.py", "src/beta.py"],
                    "checks": [
                        {"name": "review", "dimension": "review", "evidence_type": "source_review"},
                        {"name": "test", "dimension": "behavior", "evidence_type": "test",
                         "depends_on": ["review"], "risk": 80, "verification_cost": 10},
                    ],
                },
            },
        },
    )


def _record(store: RepoKnowledgeStore, contract: GoalContract) -> dict:
    return build_project_task_record(store, {
        "task_id": TASK_ID, "status": "planned", "contract": contract.to_dict(),
        "checkpoint": {"phase": "review", "next_action": "verify graph", "blockers": [],
                       "affected_paths": [], "state_data": {"private": "private-runtime-data"}},
    })


def test_task_publication_and_clean_rebuild_preserve_verified_execution(tmp_path: Path):
    store = _repository(tmp_path)
    original = _contract()
    task_store = TaskStore(AgentStateStore(tmp_path / "local" / "agent_state.sqlite"))
    local = task_store.create(
        original, ScopeContext(repository_id=PROJECT_ID, task_id=TASK_ID),
        task_id=TASK_ID, repo_root=str(store.root),
    )
    record = load_project_task(store.root, TASK_ID)
    portable = record["payload"]["contract"]
    assert portable["slo_profile"] == {EXECUTION_KEY: original.slo_profile[EXECUTION_KEY]}
    assert "local-private-receipt" not in json.dumps(record)
    assert "private-runtime-data" not in json.dumps(record)

    clean_state = tmp_path / "clean-clone-state"
    result = rebuild_agent_state_projection(store.root, clean_state)
    assert result["success"]
    restored = TaskStore(AgentStateStore(clean_state / "agent_state.sqlite")).get(TASK_ID)
    assert restored is not None
    assert restored.contract.acceptance_criteria == local.contract.acceptance_criteria
    assert restored.contract.slo_profile == portable["slo_profile"]
    assert contract_evidence_types(restored.contract) == contract_evidence_types(local.contract)
    assert restored.verification_receipts == {}


def test_canonical_graph_is_detached_from_mutable_runtime_contract(tmp_path: Path):
    store = _repository(tmp_path)
    contract = _contract()
    record = _record(store, contract)
    before = copy.deepcopy(record)
    contract.slo_profile[EXECUTION_KEY]["inventory"]["resources"].append("private-local-resource")
    assert record == before
    assert record["payload"]["contract"]["slo_profile"][EXECUTION_KEY]["inventory"]["resources"] == [
        "src/alpha.py", "src/beta.py",
    ]


@pytest.mark.parametrize("count", [33, 512])
def test_maximum_execution_graph_can_be_saved_read_and_rebuilt(tmp_path: Path, count: int):
    store = _repository(tmp_path)
    criteria = tuple(f"criterion-{index:03d}: " + "v" * 400 for index in range(count))
    contract = GoalContract(goal="Bounded large review", acceptance_criteria=criteria,
                            slo_profile={EXECUTION_KEY: {
                                "version": 1, "units": {
                                    criterion: {"evidence_type": "test"} for criterion in criteria
                                },
                            }})
    record = _record(store, contract)
    raw = _encode(record)
    assert 10_000 < len(raw) < MAX_PLAN_FILE_BYTES
    assert len(raw.splitlines()) > 200
    result = store.save(record, expected_revision="", owner="test", idempotency_key="large-task",
                        authorize_write=lambda: True)
    assert result["success"]
    loaded = store.get("task", TASK_ID, verify_sources=False)
    assert loaded["record"] == record
    assert loaded["revision"] == hashlib.sha256(raw).hexdigest()
    state_dir = tmp_path / "projection"
    assert rebuild_agent_state_projection(store.root, state_dir)["success"]
    restored = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite")).get(TASK_ID)
    assert restored is not None
    assert restored.contract.acceptance_criteria == criteria
    assert contract_evidence_types(restored.contract) == contract_evidence_types(contract)


@pytest.mark.parametrize("mutation", ["missing_evidence", "cycle", "unknown_criterion", "private_profile"])
def test_canonical_verified_execution_rejects_malformed_graphs(tmp_path: Path, mutation: str):
    record = _record(_repository(tmp_path), _contract())
    # Explicitly add the field to exercise the strict wire validator on old code as well.
    record["payload"]["contract"]["slo_profile"] = {EXECUTION_KEY: {
        "version": 1, "units": {
            criterion: {"evidence_type": "test"}
            for criterion in record["payload"]["contract"]["acceptance_criteria"]
        },
    }}
    profile = record["payload"]["contract"]["slo_profile"]
    units = profile[EXECUTION_KEY]["units"]
    first, second, *_ = units
    if mutation == "missing_evidence":
        units[first].pop("evidence_type")
    elif mutation == "cycle":
        units[first]["depends_on"] = [second]
        units[second]["depends_on"] = [first]
    elif mutation == "unknown_criterion":
        units[first]["depends_on"] = ["not-in-contract"]
    else:
        profile["private_runtime_hint"] = "private-receipt"
    with pytest.raises(RepoPlanValidationError):
        validate_knowledge_file(TASK_PATH, _encode(record))


def test_task_byte_bound_does_not_expand_ordinary_knowledge_records(tmp_path: Path):
    record = _record(_repository(tmp_path), _contract())
    with pytest.raises(RepoPlanValidationError):
        validate_knowledge_file(TASK_PATH, _encode(record) + b" " * MAX_PLAN_FILE_BYTES)
    with pytest.raises(RepoPlanValidationError):
        validate_knowledge_file(".local-ai-hub/project.json", json.dumps({
            "schema_version": 1, "project_id": PROJECT_ID, "mode": "shared",
        }).encode("utf-8") + b" " * 10_001)


def test_task_read_rejects_replaced_file_during_open(tmp_path: Path, monkeypatch):
    store = _repository(tmp_path)
    record = _record(store, _contract())
    target = store.root / TASK_PATH
    target.write_bytes(_encode(record))
    replacement = target.with_suffix(".replacement")
    replacement.write_bytes(_encode(record))
    real_open = os.open

    def replace_before_open(path, flags, *args, **kwargs):
        if str(path) in {str(target), target.name}:
            replacement.replace(target)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises(RepoPlanValidationError):
        store.get("task", TASK_ID, verify_sources=False)


def test_large_legacy_graph_migrates_once_without_losing_dependencies(tmp_path: Path):
    store = _repository(tmp_path)
    state_dir = tmp_path / "legacy-state"
    state_dir.mkdir()
    db = state_dir / "agent_state.sqlite"
    criteria = tuple(f"source-review-{index:03d}" for index in range(512))
    graph = {"version": 1, "units": {
        criterion: {"evidence_type": "test", "depends_on": [criteria[index - 1]] if index else []}
        for index, criterion in enumerate(criteria)
    }}
    contract = GoalContract(goal="Migrate the complete graph", acceptance_criteria=criteria,
                            slo_profile={EXECUTION_KEY: graph})
    raw_contract = json.dumps(contract.to_dict())
    assert len(raw_contract) > 65_536
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE agent_tasks_projection (task_id TEXT PRIMARY KEY, status TEXT, "
                    "lease_id TEXT, contract TEXT, checkpoint TEXT)")
        checkpoint = {"state_data": {"_agent_task_scope": {"version": 2, "repo_root": str(store.root)}}}
        con.execute("INSERT INTO agent_tasks_projection VALUES (?, 'planned', '', ?, ?)",
                    (TASK_ID, raw_contract, json.dumps(checkpoint)))
        con.commit()
    before = db.read_bytes()
    result = migrate_project_state_on_update(state_dir, store.root)
    assert result["status"] == "migrated"
    record = load_project_task(store.root, TASK_ID)
    assert record["payload"]["contract"]["slo_profile"] == contract.slo_profile
    assert db.read_bytes() == before

    # Completed cutover never replaces a human edit from the old SQLite source.
    record["payload"]["contract"]["goal"] = "Human-approved goal after cutover"
    target = store.root / TASK_PATH
    target.write_bytes(_encode(record))
    assert migrate_project_state_on_update(state_dir, store.root)["status"] == "already_migrated"
    assert load_project_task(store.root, TASK_ID) == record
