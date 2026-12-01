"""Canonical repository identities for isolated memory integration fixtures."""

from pathlib import Path

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_memory import MemoryRecord
from local_ai_hub.project_config import resolve_project_context
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_memory import build_project_memory_record
from tests.agent_fixture_support import bootstrap_project


def repository_memory_id(root: Path, state_store: AgentStateStore) -> str:
    bootstrap_project(root)
    return resolve_project_context(root, Path(state_store.db_path).parent).coordination_id


def publish_project_memory(root: Path, record: MemoryRecord) -> str:
    """Publish a reviewed fixture fact through the canonical ownership boundary."""
    project_id = bootstrap_project(root)
    knowledge = RepoKnowledgeStore(root)
    canonical = build_project_memory_record(knowledge, {
        "record_id": record.record_id, "kind": record.kind.value, "scope": "project",
        "key": record.key, "value": record.value, "source": record.source,
        "status": record.status.value, "created_at": record.created_at,
        "updated_at": record.updated_at,
    }, provenance={"origin_kind": "acceptance_fixture"})
    result = knowledge.save(
        canonical, owner="fixture", expected_revision="",
        idempotency_key=f"fixture-memory-{record.record_id}", authorize_write=lambda: True,
    )
    assert result.get("success") is True, result
    return project_id
