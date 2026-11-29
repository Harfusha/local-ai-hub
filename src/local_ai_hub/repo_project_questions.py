from __future__ import annotations

import math
from collections.abc import Mapping
from itertools import islice
from pathlib import Path
from typing import Any

from .repo_knowledge import RepoKnowledgeStore, _identifier, _text
from .repo_knowledge_privacy import contains_private_project_data
from .repo_plan.schema_validation import RepoPlanValidationError

_MAX_PROJECT_QUESTIONS = 10000


def _reject(message: str = "Invalid canonical project question") -> RepoPlanValidationError:
    return RepoPlanValidationError(message)


def _finite_timestamp(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def validate_project_question_payload(record: Mapping[str, Any]) -> None:
    payload = record.get("payload")
    required = {
        "question_id", "task_id", "question", "answer", "status",
        "asked_by", "answered_by", "created_at", "answered_at",
    }
    if (
        not isinstance(payload, dict)
        or set(payload) != required
        or not _identifier(payload["question_id"])
        or record.get("id") != payload["question_id"]
        or not isinstance(payload["task_id"], str)
        or (payload["task_id"] and not _identifier(payload["task_id"]))
        or not isinstance(payload["status"], str)
        or payload["status"] not in {"pending", "answered"}
        or not _text(payload["question"], 16384)
        or not isinstance(payload["answer"], str)
        or not _text(payload["asked_by"], 160)
        or not isinstance(payload["answered_by"], str)
        or not _finite_timestamp(payload["created_at"])
        or not isinstance(record.get("provenance"), dict)
        or not isinstance(record.get("evidence"), list)
        or not isinstance(record.get("relations"), list)
    ):
        raise _reject()
    answered_at = payload["answered_at"]
    if payload["status"] == "pending":
        if payload["answer"] or payload["answered_by"] or answered_at is not None:
            raise _reject("Pending project question cannot contain an answer")
    elif (
        not _text(payload["answer"], 16384)
        or not _text(payload["answered_by"], 160)
        or not _finite_timestamp(answered_at)
    ):
        raise _reject("Answered project question requires answer metadata")
    if contains_private_project_data(payload):
        raise _reject("Project question contains private session or credential data")
    expected_relations = ([{
        "type": "belongs_to", "target_kind": "task", "target_id": payload["task_id"],
    }] if payload["task_id"] else [])
    if record["relations"] != expected_relations:
        raise _reject("Project question task relation is invalid")


def build_project_question_record(
    store: RepoKnowledgeStore,
    question: Mapping[str, Any],
    *,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    question_id = str(question.get("question_id", "")).strip()
    manifest, _ = store.manifest()
    record = {
        "schema_version": 1,
        "project_id": manifest["project_id"],
        "kind": "question",
        "id": question_id,
        "payload": {
            "question_id": question_id,
            "task_id": str(question.get("task_id", "")),
            "question": question.get("question", ""),
            "answer": question.get("answer", ""),
            "status": question.get("status", "pending"),
            "asked_by": question.get("asked_by", "agent"),
            "answered_by": question.get("answered_by", ""),
            "created_at": question.get("created_at", 0.0),
            "answered_at": question.get("answered_at"),
        },
        "provenance": provenance or {"origin_kind": "model"},
        "evidence": [],
        "relations": ([{
            "type": "belongs_to", "target_kind": "task", "target_id": str(question["task_id"]),
        }] if question.get("task_id") else []),
    }
    validate_project_question_payload(record)
    return record


def list_project_questions(repo_root: Path | str, *, task_id: str = "") -> list[dict[str, Any]]:
    store = RepoKnowledgeStore(repo_root)
    directory = Path(repo_root) / ".local-ai-hub" / "agent-os" / "questions"
    if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)():
        raise _reject("Project question directory cannot be a link")
    if not directory.is_dir():
        if directory.exists():
            raise _reject("Project question directory is unavailable")
        return []
    entries = list(islice(directory.iterdir(), _MAX_PROJECT_QUESTIONS + 1))
    if len(entries) > _MAX_PROJECT_QUESTIONS:
        raise _reject("Project question inventory exceeds the record limit")
    records = []
    for path in sorted(entry for entry in entries if entry.suffix == ".json"):
        question_id = path.stem
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
            raise _reject("Project question record is unavailable")
        if not _identifier(question_id):
            raise _reject("Invalid project question filename")
        record = store.get("question", question_id, verify_sources=False)["record"]
        if not task_id or record["payload"]["task_id"] == task_id:
            records.append(record)
    return records
