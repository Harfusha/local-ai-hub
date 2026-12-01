"""Explicit current Agent OS inputs for tests of unrelated runtime behavior.

Tests of validation and historical migration should construct their raw inputs
directly. These helpers do not relax production validation or fabricate proof.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.project_identity import read_git_project_id
from local_ai_hub.repo_knowledge import RepoKnowledgeStore


def bootstrap_project(root: str | Path, project_id: str | None = None) -> str:
    """Enroll a fixture through the same explicit shared-project API as users."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    control = root / ".local-ai-hub"
    control.mkdir(exist_ok=True)
    store = RepoKnowledgeStore(root)
    if (control / "project.json").exists():
        manifest, _ = store.manifest()
        if project_id is not None and manifest["project_id"] != project_id:
            raise AssertionError("fixture project identity already differs")
        return manifest["project_id"]
    ignored = control / ".gitignore"
    existing = ignored.read_text(encoding="utf-8") if ignored.exists() else ""
    if "local/" not in existing.splitlines():
        ignored.write_text(existing.rstrip("\n") + "\nlocal/\n", encoding="utf-8")
    project_id = project_id or read_git_project_id(root) or str(uuid.uuid4())
    result = store.bootstrap(
        project_id, mode="shared", owner="fixture", idempotency_key="fixture-bootstrap",
        authorize_write=lambda: True,
    )
    assert result.get("success") is True, result
    return project_id


def task_contract(
    goal: str, *, acceptance_criteria: tuple[str, ...] | list[str] = ("verify fixture behavior",),
    evidence_type: str = "test", **fields: Any,
) -> GoalContract:
    """Provide typed obligations without manufacturing verification receipts."""
    criteria = tuple(acceptance_criteria)
    fields.setdefault("slo_profile", {"verified_execution": {
        "version": 1, "units": {criterion: {"evidence_type": evidence_type} for criterion in criteria},
    }})
    return GoalContract(goal=goal, acceptance_criteria=criteria, **fields)
