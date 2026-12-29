"""Project workspace management and scoped Kanban board projections for repo plans."""

from __future__ import annotations

import logging
import base64
import binascii
import copy
import functools
import hashlib
import inspect
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Concatenate, Iterator, ParamSpec, TypeVar
from uuid import uuid4

from local_ai_hub.project_config import resolve_project_config
from local_ai_hub.search_pagination import MAX_PAGE_WINDOW
from local_ai_hub.registered_project_snapshot import MAX_REGISTRY_OFFSET

from .models import PlanLifecycle
from .schema_validation import (
    PLAN_ID_REGEX,
    TASK_ID_REGEX,
    RepoPlanConflictError,
    RepoPlanNotFoundError,
    RepoPlanValidationError,
    MAX_PLAN_FILE_BYTES,
    parse_plan_json,
    serialize_plan_json,
    validate_plan_dict,
    validate_repo_path,
)
from .storage import OperationIntent, RepoPlanStorage, _guard_storage_paths, get_git_context

logger = logging.getLogger(__name__)
_P = ParamSpec("_P")
_R = TypeVar("_R")
_UNSET = object()
_BOARD_DESCRIPTION_MAX_CHARS = 2048


def _reject_unverified_execution_completion(task: dict[str, Any]) -> None:
    if (task.get("verified_execution") is not None
            and task.get("work_status") in {"done", "completed"}):
        raise RepoPlanConflictError(
            "verified execution completion must be projected from Agent OS after receipt validation"
        )


@contextmanager
def _workspace_storage_lock(storage: RepoPlanStorage) -> Iterator[None]:
    with _guard_storage_paths(storage):
        storage._ensure_intents_dir()
        with storage._lock_storage():
            yield


def _replayable_plan_edit(method: Callable[Concatenate[RepoPlanWorkspace, _P], dict[str, Any]]) -> Callable[Concatenate[RepoPlanWorkspace, _P], dict[str, Any]]:
    """Serialize client identity checks with the underlying durable save."""
    signature = inspect.signature(method)

    @functools.wraps(method)
    def wrapped(self: RepoPlanWorkspace, /, *args: _P.args, **kwargs: _P.kwargs) -> dict[str, Any]:
        bound = signature.bind(self, *args, **kwargs)
        bound.apply_defaults()
        values = {name: value for name, value in bound.arguments.items()
                  if name not in {"self", "_client_request_fingerprint"} and value is not _UNSET}
        key = values.get("idempotency_key", "")
        if not isinstance(key, str) or len(key) > 1024:
            raise RepoPlanValidationError("Idempotency key must be a string of at most 1024 characters")
        if not key:
            return method(self, *args, **kwargs)
        with _workspace_storage_lock(self.storage):
            context = self.storage._context()
            try:
                identity = json.dumps({"method": method.__name__, "arguments": values, "context": context},
                                      sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (TypeError, ValueError, UnicodeError) as exc:
                raise RepoPlanValidationError("Request identity must be finite JSON") from exc
            fingerprint = hashlib.sha256(identity).hexdigest()
            request_path = self.storage._request_path(key)
            if self.storage._record_exists(request_path):
                record = self.storage._read_record(request_path)
                stored = record.get("result")
                if record.get("status") == "pending" and record.get("intent_id"):
                    intent_path = self.storage._intent_path(record["intent_id"])
                    if not self.storage._record_exists(intent_path):
                        snapshot = record.get("reserved_intent")
                        snapshot_result = snapshot.get("result") if isinstance(snapshot, dict) else None
                        if (not isinstance(snapshot_result, dict)
                                or snapshot_result.get("client_request_fingerprint") != fingerprint):
                            raise RepoPlanConflictError("Idempotent operation references a missing intent and requires reconciliation")
                        outcomes = self.storage.recover_pending_intents(only_key=key, resume_unapplied=True)
                        if len(outcomes) != 1 or outcomes[0].get("status") != "completed":
                            raise RepoPlanConflictError("Idempotent operation requires reconciliation")
                    intent = OperationIntent.from_dict(self.storage._read_record(intent_path))
                    stored = intent.result
                if not isinstance(stored, dict) or stored.get("client_request_fingerprint") != fingerprint:
                    raise RepoPlanConflictError("Idempotency key belongs to a different or unverified request")
                if (record.get("status") == "pending" and record.get("intent_id")
                        and intent.status == "pending" and isinstance(record.get("reserved_intent"), dict)):
                    reserved = self.storage._validated_reserved_intent(key, record)
                    if (intent.intent_id != reserved.intent_id or intent.operation != reserved.operation
                            or intent.idempotency_key != reserved.idempotency_key
                            or intent.payload_sha256 != reserved.payload_sha256 or intent.owner != reserved.owner
                            or intent.created_at != reserved.created_at or intent.context != reserved.context
                            or intent.git_branch != reserved.git_branch or intent.git_head != reserved.git_head
                            or intent.result != reserved.result or len(intent.targets) != len(reserved.targets)
                            or any(current.rel_path != prior.rel_path or current.expected_sha256 != prior.expected_sha256
                                   or current.candidate_sha256 != prior.candidate_sha256
                                   or current.candidate_base64 != prior.candidate_base64
                                   or current.status not in {"pending", "confirmed"}
                                   for current, prior in zip(intent.targets, reserved.targets))):
                        raise RepoPlanConflictError("Pending intent no longer matches its reservation")
                    outcomes = self.storage.recover_pending_intents(only_key=key, resume_unapplied=True)
                    if len(outcomes) != 1 or outcomes[0].get("status") != "completed":
                        raise RepoPlanConflictError("Idempotent operation requires reconciliation")
                payload_sha = record.get("payload_sha256")
                if not isinstance(payload_sha, str):
                    raise RepoPlanConflictError("Idempotent request has no payload revision")
                stored = self.storage._request_replay(key, payload_sha)
                if stored is None:
                    raise RepoPlanConflictError("Idempotent result is missing")
                snapshot = stored.get("client_plan_snapshot")
                if snapshot is None and stored.get("no_op") is False:
                    intent_id = stored.get("intent_id")
                    if not isinstance(intent_id, str) or not intent_id:
                        raise RepoPlanConflictError("Idempotent result has no verified intent")
                    intent_path = self.storage._intent_path(intent_id)
                    if not self.storage._record_exists(intent_path):
                        raise RepoPlanConflictError("Idempotent result intent is missing")
                    intent = OperationIntent.from_dict(self.storage._read_record(intent_path))
                    if (intent.intent_id != intent_id or intent.idempotency_key != key
                            or intent.operation != "save_plan" or intent.status != "completed"
                            or intent.context != context or intent.result != stored
                            or intent.payload_sha256 != record.get("payload_sha256")
                            or len(intent.targets) != 1):
                        raise RepoPlanConflictError("Idempotent result intent is inconsistent")
                    target = intent.targets[0]
                    encoded = target.candidate_base64
                    if (target.rel_path != self._plan_rel_path(values["plan_id"])
                            or target.candidate_sha256 != stored.get("file_revision")
                            or not isinstance(encoded, str)
                            or len(encoded) > ((MAX_PLAN_FILE_BYTES + 2) // 3) * 4):
                        raise RepoPlanConflictError("Idempotent plan snapshot is invalid")
                    try:
                        candidate = base64.b64decode(encoded, validate=True)
                        if hashlib.sha256(candidate).hexdigest() != target.candidate_sha256:
                            raise RepoPlanConflictError("Idempotent plan snapshot revision does not match")
                        snapshot = parse_plan_json(candidate)
                    except (binascii.Error, ValueError, RepoPlanValidationError) as exc:
                        raise RepoPlanConflictError("Idempotent plan snapshot is invalid") from exc
                if (not isinstance(snapshot, dict) or snapshot.get("id") != values["plan_id"]
                        or type(stored.get("no_op")) is not bool
                        or not isinstance(stored.get("file_revision"), str)):
                    raise RepoPlanConflictError("Idempotent result has no verified plan snapshot")
                try:
                    snapshot_digest = hashlib.sha256(serialize_plan_json(snapshot).encode("utf-8")).hexdigest()
                except RepoPlanValidationError as exc:
                    raise RepoPlanConflictError("Idempotent plan snapshot is invalid") from exc
                if snapshot_digest != stored["file_revision"]:
                    raise RepoPlanConflictError("Idempotent plan snapshot revision does not match")
                replay = {"success": True, "plan_id": values["plan_id"],
                          "file_revision": stored["file_revision"], "no_op": stored["no_op"]}
                if method.__name__ == "delete_task":
                    replay["task_id"] = values["task_id"]
                elif method.__name__ == "edit_task":
                    task_id = values["task_id"]
                    task = snapshot.get("tasks", {}).get(task_id)
                    if not isinstance(task, dict):
                        raise RepoPlanConflictError("Idempotent plan snapshot has no matching task")
                    replay.update(task_id=task_id, task=copy.deepcopy(task))
                else:
                    replay["plan"] = copy.deepcopy(snapshot)
                return replay
            call_with_fingerprint: Callable[..., dict[str, Any]] = method
            return call_with_fingerprint(self, *args, **kwargs, _client_request_fingerprint=fingerprint)

    return wrapped

DEFAULT_README_CONTENT = """# Local AI Hub Project Workspace

This directory contains repository-owned project plans, adopted specifications, and decisions.

- `plans/`: Authoritative, versioned `.plan.json` files for project goals and tasks.
- `local/`: Machine-local cache, durable intents, and runtime session bindings (ignored by Git).
"""

DEFAULT_GITIGNORE_CONTENT = """# Local AI Hub workspace ignores
local/
.tmp_*
*.tmp
plans/*smoke*.plan.json
plans/*_smoke_*.plan.json
plans/*tmp*.plan.json
plans/*temp*.plan.json
"""


class RepoPlanWorkspace:
    """High-level workspace operations and Kanban view over repository plan files."""

    def __init__(self, repo_root: str | Path, *, expected_canonical_root: Path | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        if expected_canonical_root is not None and self.repo_root != expected_canonical_root:
            raise RepoPlanValidationError("Authorized repository root changed")
        scope = {"expected_canonical_root": expected_canonical_root} if expected_canonical_root is not None else {}
        config_res = resolve_project_config(self.repo_root, **scope)
        self._config_digest = config_res.config_digest
        self.settings = config_res.settings.workspace
        self._validate_workspace_paths()
        self.plans_dir = self.repo_root / self.settings.plans_dir
        self.intents_dir = self.repo_root / self.settings.intents_dir
        self.storage = RepoPlanStorage(self.repo_root, intents_dir=self.settings.intents_dir, **scope)

    def _validate_workspace_paths(self) -> None:
        validate_repo_path(".local-ai-hub", repo_root=self.repo_root)
        for name in ("plans_dir", "specs_dir", "decisions_dir", "knowledge_dir", "local_dir", "intents_dir"):
            validate_repo_path(getattr(self.settings, name), repo_root=self.repo_root)

    def init_workspace(self, force: bool = False) -> dict[str, Any]:
        """Initialize project workspace folder structure, README, and .gitignore."""
        current = resolve_project_config(self.repo_root)
        if current.error_codes:
            raise RepoPlanValidationError("Project configuration unavailable")
        if current.config_digest != self._config_digest:
            raise RepoPlanValidationError("Project configuration changed; reopen the workspace")
        self._validate_workspace_paths()
        created_paths: list[str] = []
        existing_paths: list[str] = []

        workspace_dir = self.repo_root / ".local-ai-hub"
        workspace_dir.mkdir(parents=True, exist_ok=True)
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        self.intents_dir.mkdir(parents=True, exist_ok=True)

        readme_file = workspace_dir / "README.md"
        if readme_file.is_symlink() or getattr(readme_file, "is_junction", lambda: False)():
            raise RepoPlanValidationError("Project workspace README.md must not be a link or junction")
        if readme_file.exists() and not readme_file.is_file():
            raise RepoPlanValidationError("Project workspace README.md must be a regular file")
        if not readme_file.exists() or force:
            self.storage._atomic_write_bytes(readme_file, DEFAULT_README_CONTENT.encode("utf-8"))
            created_paths.append(".local-ai-hub/README.md")
        else:
            existing_paths.append(".local-ai-hub/README.md")

        gitignore_file = workspace_dir / ".gitignore"
        if gitignore_file.is_symlink() or getattr(gitignore_file, "is_junction", lambda: False)():
            raise RepoPlanValidationError("Project workspace .gitignore must not be a link or junction")
        if gitignore_file.exists() and not gitignore_file.is_file():
            raise RepoPlanValidationError("Project workspace .gitignore must be a regular file")
        if not gitignore_file.exists() or force:
            gitignore_file.write_text(DEFAULT_GITIGNORE_CONTENT, encoding="utf-8")
            created_paths.append(".local-ai-hub/.gitignore")
        else:
            gitignore_content = gitignore_file.read_text(encoding="utf-8")
            if "local/" not in {line.strip() for line in gitignore_content.splitlines()}:
                with gitignore_file.open("a", encoding="utf-8", newline="") as stream:
                    if gitignore_content and not gitignore_content.endswith(("\n", "\r")):
                        stream.write("\n")
                    stream.write("local/\n")
            existing_paths.append(".local-ai-hub/.gitignore")

        manifest_path = workspace_dir / "project.json"
        if not manifest_path.exists():
            from local_ai_hub.project_identity import persist_git_project_id, read_git_project_id
            from local_ai_hub.repo_knowledge import RepoKnowledgeStore

            store = RepoKnowledgeStore(self.repo_root)
            configured_project_id = read_git_project_id(self.repo_root)
            project_id = configured_project_id or str(uuid4())
            try:
                store.bootstrap(
                    project_id, mode="shared", owner="repo-plan-init",
                    idempotency_key=f"workspace-init-project-{project_id}",
                    authorize_write=lambda: True,
                )
            except RepoPlanValidationError as exc:
                # Another initializer can publish its identity after we choose a default.
                if (configured_project_id is not None
                        or str(exc) != "Git project identity conflicts with requested project_id"):
                    raise
                winner_id = read_git_project_id(self.repo_root)
                if winner_id in (None, project_id) or not manifest_path.is_file():
                    raise
                manifest, _ = store.manifest()
                if manifest["project_id"] != winner_id:
                    raise
            except (RepoPlanConflictError, ValueError):
                manifest, _ = store.manifest()
                persist_git_project_id(self.repo_root, manifest["project_id"])
            created_paths.append(".local-ai-hub/project.json")
        else:
            # A crash can publish the manifest before Git identity enrollment.
            # Reinitialization must finish that enrollment using the stored ID.
            from local_ai_hub.project_identity import persist_git_project_id
            from local_ai_hub.repo_knowledge import RepoKnowledgeStore

            manifest, _ = RepoKnowledgeStore(self.repo_root).manifest()
            persist_git_project_id(self.repo_root, manifest["project_id"])

        return {
            "success": True,
            "root": str(self.repo_root),
            "plans_dir": str(self.plans_dir.relative_to(self.repo_root).as_posix()),
            "created_paths": created_paths,
            "existing_paths": existing_paths,
        }

    def has_workspace(self) -> bool:
        """Check if workspace directory or plans directory exists."""
        ws_dir = self.repo_root / ".local-ai-hub"
        return ws_dir.exists() and (self.plans_dir.exists() or any(ws_dir.iterdir()))

    def _plan_rel_path(self, plan_id: str, *, canonical_only: bool = False) -> str:
        if not isinstance(plan_id, str) or not PLAN_ID_REGEX.fullmatch(plan_id):
            raise RepoPlanValidationError(f"Invalid plan ID: {plan_id!r}")
        direct = self.plans_dir / f"{plan_id}.plan.json"
        if direct.exists():
            return direct.relative_to(self.repo_root).as_posix()
        if canonical_only:
            from ..plan_catalog_hints import plan_filename_hint
            filename = plan_filename_hint(self.repo_root, plan_id)
            if filename is None or not (self.plans_dir / filename).is_file():
                import time
                from ..monotonic_deadline import current_deadline
                from ..registered_plan_catalog import CatalogUnavailable, resolve_catalog_plan_filename
                parent = current_deadline()
                budget = 3.0 if parent is None else parent.remaining_or_default(3.0)
                try:
                    filename = resolve_catalog_plan_filename(self, plan_id, deadline=time.monotonic() + budget)
                except CatalogUnavailable as exc:
                    raise RepoPlanValidationError(str(exc)) from exc
            target = self.plans_dir / filename if filename else direct
            return target.relative_to(self.repo_root).as_posix()
        matches: list[Path] = []
        if self.plans_dir.exists():
            for path in sorted(self.plans_dir.glob("*.plan.json")):
                if path.is_symlink():
                    continue
                try:
                    raw = path.read_bytes()
                    if len(raw) > 1024 * 1024:
                        continue
                    data = json.loads(raw.decode("utf-8"))
                except (OSError, UnicodeError, ValueError):
                    continue
                if isinstance(data, dict) and data.get("id") == plan_id:
                    matches.append(path)
                    if len(matches) > 1:
                        break
        if len(matches) > 1:
            raise RepoPlanValidationError(f"Duplicate plan identity '{plan_id}' in this worktree")
        return (matches[0] if matches else direct).relative_to(self.repo_root).as_posix()

    def list_plans(
        self,
        lifecycle: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List plans in the workspace with metadata and task counts."""
        if not self.plans_dir.exists():
            return []

        plans: list[dict[str, Any]] = []
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1001:
            raise RepoPlanValidationError("limit must be an integer from 1 to 1001")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0 or offset + limit > MAX_PAGE_WINDOW + 1:
            raise RepoPlanValidationError(f"offset + limit must not exceed {MAX_PAGE_WINDOW}")
        query_clean = (query or "").strip().lower()
        matched = 0

        for path in sorted(self.plans_dir.glob("*.plan.json")):
            rel_path = path.relative_to(self.repo_root).as_posix()
            try:
                data, rev = self.storage.read_plan_file(rel_path)
            except FileNotFoundError:
                continue
            except Exception as exc:
                logger.warning("Failed to load plan %s: %s", path, exc)
                if matched >= offset:
                    plans.append({"invalid": True, "rel_path": rel_path, "error": str(exc)})
                matched += 1
                if len(plans) >= limit:
                    break
                continue

            plan_life = data.get("lifecycle", "draft")
            if lifecycle and plan_life != lifecycle:
                continue

            title = data.get("title", "")
            desc = data.get("description", "")
            if query_clean:
                searchable = f"{data.get('id', '')} {title} {desc}".lower()
                if query_clean not in searchable:
                    continue

            try:
                updated_at = path.stat().st_mtime
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning("Failed to inspect plan %s: %s", path, exc)
                if matched >= offset:
                    plans.append({"invalid": True, "rel_path": rel_path, "error": str(exc)})
                matched += 1
                if len(plans) >= limit:
                    break
                continue
            if matched < offset:
                matched += 1
                continue
            matched += 1
            tasks = data.get("tasks", {})
            plans.append({
                "id": data.get("id"),
                "title": title,
                "description": desc,
                "lifecycle": plan_life,
                "default_target_ref": data.get("default_target_ref"),
                "task_count": len(tasks),
                "file_revision": rev,
                "rel_path": rel_path,
                "updated_at": updated_at,
            })
            if len(plans) >= limit:
                break

        return plans

    def get_plan(self, plan_id: str, *, canonical_only: bool = False) -> dict[str, Any]:
        """Get full plan file dictionary and file revision."""
        rel_path = self._plan_rel_path(plan_id, canonical_only=canonical_only)
        try:
            data, rev = self.storage.read_plan_file(rel_path)
        except FileNotFoundError as exc:
            raise RepoPlanNotFoundError(f"Plan '{plan_id}' not found") from exc
        if data.get("id") != plan_id:
            raise RepoPlanNotFoundError(f"Plan '{plan_id}' not found")
        branch, head = get_git_context(self.repo_root)
        return {
            "success": True,
            "plan": data,
            "file_revision": rev,
            "rel_path": rel_path,
            "git_branch": branch,
            "git_head": head,
        }

    def create_plan(
        self,
        plan_id: str,
        title: str,
        description: str = "",
        lifecycle: str = "draft",
        default_target_ref: str | None = "refs/heads/master",
        spec_refs: list[dict[str, Any]] | None = None,
        tasks: dict[str, Any] | None = None,
        accountable_role: str | None = None,
        owner: str = "agent",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        """Create a new plan file using the 9-step atomic save protocol."""
        self.init_workspace()
        rel_path = self._plan_rel_path(plan_id)
        full_path = self.repo_root / rel_path
        if full_path.exists() and not idempotency_key:
            raise RepoPlanConflictError(f"Plan file already exists: {rel_path}")

        plan_dict: dict[str, Any] = {
            "schema_version": 1,
            "id": plan_id,
            "title": title,
            "description": description,
            "lifecycle": lifecycle,
            "default_target_ref": default_target_ref,
            "spec_refs": copy.deepcopy(spec_refs if spec_refs is not None else []),
            "tasks": {},
        }
        if accountable_role is not None:
            plan_dict["accountable_role"] = accountable_role
        if tasks is not None:
            if not isinstance(tasks, dict):
                raise RepoPlanValidationError("tasks must be an object keyed by stable task ID")
            for tid, raw_task in tasks.items():
                if not isinstance(raw_task, dict):
                    raise RepoPlanValidationError(f"Task '{tid}' must be an object")
                task = copy.deepcopy(raw_task)
                task.setdefault("description", "")
                task.setdefault("kind", "code")
                task.setdefault("work_status", "planned")
                task.setdefault("depends_on", [])
                task.setdefault("clarifications", [])
                task.setdefault("acceptance_criteria", [])
                task.setdefault("next_action", "")
                task.setdefault("blocker", None)
                _reject_unverified_execution_completion(task)
                plan_dict["tasks"][tid] = task
        validate_plan_dict(plan_dict, repo_root=self.repo_root)

        save_res = self.storage.save_plan_file(
            rel_path,
            plan_dict,
            expected_revision="",
            owner=owner,
            idempotency_key=idempotency_key,
        )
        return {
            "success": True,
            "root": str(self.repo_root),
            "plan_id": plan_id,
            "file_revision": save_res["file_revision"],
            "rel_path": rel_path,
            "no_op": save_res["no_op"],
            "plan": plan_dict,
        }

    @_replayable_plan_edit
    def update_plan(
        self,
        plan_id: str,
        title: Any = _UNSET,
        description: Any = _UNSET,
        lifecycle: Any = _UNSET,
        default_target_ref: Any = _UNSET,
        spec_refs: Any = _UNSET,
        accountable_role: Any = _UNSET,
        expected_revision: str | None = None,
        owner: str = "agent",
        idempotency_key: str = "",
        _client_request_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Update top-level plan metadata. Preserves plan identity and does NOT rename file on title change."""
        rel_path = self._plan_rel_path(plan_id)
        plan_dict, current_rev = self.storage.read_plan_file(rel_path)

        if expected_revision is not None and expected_revision != current_rev:
            raise RepoPlanConflictError(
                f"Revision conflict on plan '{plan_id}': expected {expected_revision}, current {current_rev}"
            )

        for key, value in (("title", title), ("description", description),
                           ("lifecycle", lifecycle), ("default_target_ref", default_target_ref),
                           ("spec_refs", spec_refs), ("accountable_role", accountable_role)):
            if value is not _UNSET:
                plan_dict[key] = copy.deepcopy(value)

        validate_plan_dict(plan_dict, repo_root=self.repo_root)

        save_res = self.storage.save_plan_file(
            rel_path,
            plan_dict,
            expected_revision=current_rev,
            owner=owner,
            idempotency_key=idempotency_key,
            client_request_fingerprint=_client_request_fingerprint,
        )
        return {
            "success": True,
            "plan_id": plan_id,
            "file_revision": save_res["file_revision"],
            "no_op": save_res.get("no_op", False),
            "plan": plan_dict,
        }

    @_replayable_plan_edit
    def edit_task(
        self,
        plan_id: str,
        task_id: str,
        *,
        title: Any = _UNSET,
        description: Any = _UNSET,
        kind: Any = _UNSET,
        work_status: Any = _UNSET,
        depends_on: Any = _UNSET,
        clarifications: Any = _UNSET,
        acceptance_criteria: Any = _UNSET,
        verified_execution: Any = _UNSET,
        next_action: Any = _UNSET,
        blocker: Any = _UNSET,
        order: Any = _UNSET,
        accountable_role: Any = _UNSET,
        work_phase: Any = _UNSET,
        spec_refs: Any = _UNSET,
        scope: Any = _UNSET,
        results: Any = _UNSET,
        deliveries: Any = _UNSET,
        expected_revision: str | None = None,
        owner: str = "agent",
        idempotency_key: str = "",
        _client_request_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Edit or create a task within a plan file using atomic save."""
        rel_path = self._plan_rel_path(plan_id)
        plan_dict, current_rev = self.storage.read_plan_file(rel_path)

        if expected_revision is not None and expected_revision != current_rev:
            raise RepoPlanConflictError(
                f"Revision conflict on plan '{plan_id}': expected {expected_revision}, current {current_rev}"
            )

        if not isinstance(task_id, str) or not TASK_ID_REGEX.fullmatch(task_id):
            raise RepoPlanValidationError(f"Invalid task ID: {task_id!r}")
        clean_task_id = task_id

        tasks = plan_dict.setdefault("tasks", {})
        task = tasks.get(clean_task_id)
        if task is not None and work_status is not _UNSET:
            _reject_unverified_execution_completion({**task, "work_status": work_status})
        if task is not None and task.get("verified_execution") is not None:
            if verified_execution is None:
                raise RepoPlanConflictError("verified execution obligation cannot be deleted")
            if (acceptance_criteria is not _UNSET
                    and isinstance(acceptance_criteria, list)
                    and all(isinstance(item, str) for item in acceptance_criteria)
                    and not set(task["acceptance_criteria"]).issubset(acceptance_criteria)):
                raise RepoPlanConflictError("verified execution revisions must preserve existing obligations")

        if task is None:
            # Create new task
            if title is _UNSET or not title:
                raise RepoPlanValidationError(f"Task '{clean_task_id}' requires a title to create")
            task = {
                "title": title,
                "description": "" if description is _UNSET else description,
                "kind": "code" if kind is _UNSET else kind,
                "work_status": "planned" if work_status is _UNSET else work_status,
                "depends_on": [] if depends_on is _UNSET else copy.deepcopy(depends_on),
                "clarifications": [] if clarifications is _UNSET else copy.deepcopy(clarifications),
                "acceptance_criteria": [] if acceptance_criteria is _UNSET else copy.deepcopy(acceptance_criteria),
                "next_action": "" if next_action is _UNSET else next_action,
                "blocker": None if blocker is _UNSET else blocker,
            }
            if order is not _UNSET:
                task["order"] = order
            if accountable_role is not _UNSET:
                task["accountable_role"] = accountable_role
            if work_phase is not _UNSET:
                task["work_phase"] = work_phase
            if spec_refs is not _UNSET:
                task["spec_refs"] = copy.deepcopy(spec_refs)
            if scope is not _UNSET:
                task["scope"] = copy.deepcopy(scope)
            if results is not _UNSET:
                task["results"] = copy.deepcopy(results)
            if deliveries is not _UNSET:
                task["deliveries"] = copy.deepcopy(deliveries)
            tasks[clean_task_id] = task
        else:
            # Patch existing task
            if title is not _UNSET:
                task["title"] = title
            if description is not _UNSET:
                task["description"] = description
            if kind is not _UNSET:
                task["kind"] = kind
            if work_status is not _UNSET:
                task["work_status"] = work_status
            if depends_on is not _UNSET:
                task["depends_on"] = copy.deepcopy(depends_on)
            if clarifications is not _UNSET:
                task["clarifications"] = copy.deepcopy(clarifications)
            if acceptance_criteria is not _UNSET:
                task["acceptance_criteria"] = copy.deepcopy(acceptance_criteria)
            if next_action is not _UNSET:
                task["next_action"] = next_action
            if blocker is not _UNSET:
                task["blocker"] = blocker
            if order is not _UNSET:
                task["order"] = order
            if accountable_role is not _UNSET:
                task["accountable_role"] = accountable_role
            if work_phase is not _UNSET:
                task["work_phase"] = work_phase
            if spec_refs is not _UNSET:
                task["spec_refs"] = copy.deepcopy(spec_refs)
            if scope is not _UNSET:
                task["scope"] = copy.deepcopy(scope)
            if results is not _UNSET:
                task["results"] = copy.deepcopy(results)
            if deliveries is not _UNSET:
                task["deliveries"] = copy.deepcopy(deliveries)

        if verified_execution is not _UNSET:
            task["verified_execution"] = copy.deepcopy(verified_execution)
            _reject_unverified_execution_completion(task)

        validate_plan_dict(plan_dict, repo_root=self.repo_root)

        save_res = self.storage.save_plan_file(
            rel_path,
            plan_dict,
            expected_revision=current_rev,
            owner=owner,
            idempotency_key=idempotency_key,
            client_request_fingerprint=_client_request_fingerprint,
        )
        return {
            "success": True,
            "plan_id": plan_id,
            "task_id": clean_task_id,
            "file_revision": save_res["file_revision"],
            "no_op": save_res["no_op"],
            "task": task,
        }

    @_replayable_plan_edit
    def delete_task(
        self,
        plan_id: str,
        task_id: str,
        expected_revision: str | None = None,
        owner: str = "agent",
        idempotency_key: str = "",
        _client_request_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Delete a task from a plan file."""
        rel_path = self._plan_rel_path(plan_id)
        plan_dict, current_rev = self.storage.read_plan_file(rel_path)

        if expected_revision is not None and expected_revision != current_rev:
            raise RepoPlanConflictError(
                f"Revision conflict on plan '{plan_id}': expected {expected_revision}, current {current_rev}"
            )

        tasks = plan_dict.get("tasks", {})
        if task_id not in tasks:
            raise RepoPlanNotFoundError(f"Task '{task_id}' not found in plan '{plan_id}'")

        if tasks[task_id].get("verified_execution") is not None:
            raise RepoPlanConflictError("verified execution obligation cannot be deleted")
        if tasks[task_id].get("work_status") in {"in_progress", "source_ready"}:
            raise RepoPlanConflictError("Cannot delete a task with active or unintegrated source work")
        if tasks[task_id].get("deliveries"):
            raise RepoPlanConflictError("Cannot delete a task with delivery obligations")
        if any(
            isinstance(dep, dict) and dep.get("plan_id", plan_id) == plan_id
            and dep.get("task_id") == task_id
            for other_id, other in tasks.items() if other_id != task_id
            for dep in other.get("depends_on", [])
        ):
            raise RepoPlanConflictError("Cannot delete a task referenced by another task")

        del tasks[task_id]
        validate_plan_dict(plan_dict, repo_root=self.repo_root)

        save_res = self.storage.save_plan_file(
            rel_path,
            plan_dict,
            expected_revision=current_rev,
            owner=owner,
            idempotency_key=idempotency_key,
            client_request_fingerprint=_client_request_fingerprint,
        )
        return {
            "success": True,
            "plan_id": plan_id,
            "task_id": task_id,
            "file_revision": save_res["file_revision"],
            "no_op": save_res["no_op"],
        }

    @_replayable_plan_edit
    def archive_plan(
        self,
        plan_id: str,
        expected_revision: str | None = None,
        owner: str = "agent",
        idempotency_key: str = "",
        _client_request_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Archive a plan file by setting its lifecycle to 'archived'."""
        update = getattr(type(self).update_plan, "__wrapped__", None)
        if not callable(update):
            raise RuntimeError("Plan edit wrapper is unavailable")
        result = update(
            self,
            plan_id=plan_id,
            lifecycle=PlanLifecycle.ARCHIVED.value,
            expected_revision=expected_revision,
            owner=owner,
            idempotency_key=idempotency_key,
            _client_request_fingerprint=_client_request_fingerprint,
        )
        if not isinstance(result, dict):
            raise RuntimeError("Invalid plan edit result")
        return result

    def validate_plan(self, plan_id: str, *, canonical_only: bool = False) -> dict[str, Any]:
        """Validate an existing plan file against schema and semantic invariants."""
        rel_path = self._plan_rel_path(plan_id, canonical_only=canonical_only)
        data, rev = self.storage.read_plan_file(rel_path)
        if data.get("id") != plan_id:
            raise RepoPlanNotFoundError(f"Plan '{plan_id}' not found")
        try:
            validate_plan_dict(data, repo_root=self.repo_root)
            return {"success": True, "valid": True, "plan_id": plan_id, "file_revision": rev}
        except RepoPlanValidationError as exc:
            return {"success": False, "valid": False, "plan_id": plan_id, "error": str(exc)}

    def get_board_view(
        self,
        plan_id: str | None = None,
        query: str | None = None,
        worktree_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        *,
        canonical_only: bool = False,
    ) -> dict[str, Any]:
        """Project repository plan files into a scoped Kanban board view."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise RepoPlanValidationError("limit must be an integer from 1 to 100")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0 or offset + limit > MAX_REGISTRY_OFFSET + 1:
            raise RepoPlanValidationError("offset + limit exceeds the supported board range")
        branch, head = get_git_context(self.repo_root)

        columns: dict[str, list[dict[str, Any]]] = {
            "planned": [],
            "ready": [],
            "in_progress": [],
            "blocked": [],
            "source_ready": [],
            "done": [],
            "cancelled": [],
        }

        plans_to_inspect = []
        if plan_id:
            try:
                rel_path = self._plan_rel_path(plan_id, canonical_only=canonical_only)
                data, rev = self.storage.read_plan_file(rel_path)
                if data.get("id") != plan_id:
                    raise RepoPlanValidationError("Plan identity does not match the requested ID")
                plans_to_inspect.append((plan_id, rel_path, data, rev))
            except FileNotFoundError as exc:
                raise RepoPlanNotFoundError(f"Plan {plan_id!r} not found") from exc
            except RepoPlanValidationError as exc:
                raise RepoPlanValidationError(f"Cannot load plan {plan_id!r} for board: {exc}") from exc
        else:
            if self.plans_dir.exists():
                for ppath in sorted(self.plans_dir.glob("*.plan.json")):
                    rel = ppath.relative_to(self.repo_root).as_posix()
                    try:
                        pdata, prev = self.storage.read_plan_file(rel)
                        if pdata.get("lifecycle") not in {"archived", "cancelled"}:
                            plans_to_inspect.append((pdata.get("id", ""), rel, pdata, prev))
                    except RepoPlanValidationError as exc:
                        raise RepoPlanValidationError(f"Cannot load plan {rel!r} for board: {exc}") from exc

        query_clean = (query or "").strip().lower()
        exact_task_id = bool(query_clean) and any(
            str(tid).lower() == query_clean
            for _, _, pdata, _ in plans_to_inspect
            for tid in pdata.get("tasks", {})
        )
        counts: dict[str, int] = {k: 0 for k in columns}
        matched = 0

        for pid, rel, pdata, prev in plans_to_inspect:
            plan_title = pdata.get("title", "")
            tasks = pdata.get("tasks", {})

            for tid, tdata in tasks.items():
                title = tdata.get("title", "")
                desc = tdata.get("description", "")
                if query_clean:
                    if exact_task_id:
                        if str(tid).lower() != query_clean:
                            continue
                    else:
                        searchable = f"{tid} {title} {desc} {plan_title}".lower()
                        if query_clean not in searchable:
                            continue

                work_status = tdata.get("work_status", "planned").lower()
                target_col = "done" if work_status in {"completed", "done"} else (work_status if work_status in columns else "planned")

                counts[target_col] += 1
                if offset <= matched < offset + limit:
                    deliveries = tdata.get("deliveries", {})
                    has_open_deliveries = any(
                        isinstance(d, dict) and d.get("disposition") == "pending"
                        for d in deliveries.values()
                    )
                    # File declarations and result references are not current verifier receipts.
                    verified = False
                    description_truncated = len(desc) > _BOARD_DESCRIPTION_MAX_CHARS
                    board_card = {
                        "task_id": tid,
                        "plan_id": pid,
                        "plan_title": plan_title,
                        "title": title,
                        "description": desc[:_BOARD_DESCRIPTION_MAX_CHARS] if description_truncated else desc,
                        "description_truncated": description_truncated,
                        "kind": tdata.get("kind", "code"),
                        "accountable_role": tdata.get("accountable_role"),
                        "work_status": work_status,
                        "work_phase": tdata.get("work_phase"),
                        "order": tdata.get("order"),
                        "next_action": tdata.get("next_action", ""),
                        "blocker": tdata.get("blocker"),
                        "depends_on": tdata.get("depends_on", []),
                        "acceptance_criteria": tdata.get("acceptance_criteria", []),
                        "clarifications": tdata.get("clarifications", []),
                        "deliveries": deliveries,
                        "has_open_deliveries": has_open_deliveries,
                        "saved_to_file": True,
                        "verified": verified,
                        "verification_status": "unverified",
                        "plan_file_revision": prev,
                        "plan_rel_path": rel,
                    }
                    columns[target_col].append(board_card)
                matched += 1

        total_items = sum(counts.values())
        returned_count = min(limit, max(0, total_items - offset))
        has_more = offset + returned_count < total_items
        return {
            "success": True,
            "project_root": str(self.repo_root),
            "git_branch": branch,
            "git_head": head,
            "plan_filter": plan_id,
            "columns": columns,
            "counts": counts,
            "total_items": total_items,
            "offset": offset,
            "limit": limit,
            "returned_count": returned_count,
            "has_more": has_more,
            "next_offset": offset + returned_count if has_more else None,
            "partial": has_more,
            "complete": not has_more,
        }
