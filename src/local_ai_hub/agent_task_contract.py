"""Static contract shared by task-store mixins.

Runtime mixins remain independent; concrete TaskStore supplies these members.
"""

from __future__ import annotations

import queue
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from .agent_events import AgentEvent, AgentStateStore
    from .agent_identity import ScopeContext
    from .agent_task_models import GoalContract, TaskCheckpoint, TaskScopeSnapshot, TaskState, TaskStatus

_WriteResult = TypeVar("_WriteResult")


class TaskStoreContract:
    if TYPE_CHECKING:
        state_store: AgentStateStore
        default_heartbeat_ttl: float
        policy_engine: Any
        verification_store: Any
        _initialized: bool
        _lock: threading.RLock
        _idle_worktree_cursor: tuple[float, str]
        _memory_lookup_slots: threading.BoundedSemaphore
        _memory_lookup_queue: queue.Queue[Any]
        _memory_lookup_worker: threading.Thread | None

        class _MemoryDeadlineExceeded(Exception): ...

        def _run_ordered_task_write(
            self,
            write: Callable[[sqlite3.Connection], tuple[_WriteResult, list[AgentEvent]]],
            *,
            timeout_seconds: float | None = None,
        ) -> _WriteResult: ...

        def get(self, task_id: str, *, repo_root: str | None = None) -> TaskState | None: ...

        def _task_for_mutation(self, task_id: str) -> TaskState | None: ...

        @classmethod
        def _backfill_task_search_index(cls, con: sqlite3.Connection, *, task_ids: set[str] | None = None) -> None: ...

        @classmethod
        def _refresh_task_search_index(cls, con: sqlite3.Connection, task_id: str) -> None: ...

        def transition(
            self,
            task_id: str,
            target: TaskStatus,
            *,
            reason: str,
            actor: str,
            idempotency_key: str,
            expected_binding: Mapping[str, Any] | None = None,
            expected_root: str | None = None,
            expected_criteria: Sequence[str] | None = None,
            expected_binding_revision: str | None = None,
            checkpoint: TaskCheckpoint | None = None,
            response_budget_tokens: int | None = None,
            _allow_server_memory_refresh: bool = False,
            _expected_reap: tuple[str, TaskStatus, float, float] | None = None,
            _prepared_updated_at: float | None = None,
            _expected_completion_content: tuple[Any, Any, str, float, TaskCheckpoint, dict[str, str], str]
            | None = None,
            _operator_waiver: Mapping[str, Any] | None = None,
            _trusted_current_revision: str = "",
        ) -> TaskState: ...

        def _replay_same_status_transition(
            self,
            task_id: str,
            target: TaskStatus,
            *,
            reason: str,
            actor: str,
            idempotency_key: str,
            response_budget_tokens: int | None = None,
            _operator_waiver: Mapping[str, Any] | None = None,
            _trusted_current_revision: str = "",
            expected_binding: Any = None,
            expected_root: Any = None,
            expected_criteria: Any = None,
            expected_binding_revision: str | None = None,
        ) -> TaskState: ...

        @staticmethod
        def _include_current_request_id(response: dict[str, Any]) -> dict[str, Any]: ...

        @staticmethod
        def _preflight_response_budget(task: TaskState, response_budget_tokens: int | None) -> None: ...

        def fail(
            self,
            task_id: str,
            *,
            reason: str = "failed by agent",
            actor: str = "agent",
            idempotency_key: str = "",
            response_budget_tokens: int | None = None,
        ) -> TaskState: ...

        def revise_contract(
            self,
            task_id: str,
            contract: GoalContract | list[str] | tuple[str, ...] | None = None,
            *,
            actor: str,
            reason: str,
            expected_revision: int,
            acceptance_criteria: list[str] | tuple[str, ...] | None = None,
            session_id: str | None = None,
            execution_patch: dict[str, Any] | None = None,
            response_budget_tokens: int | None = None,
            _plan_reconciliation_authority: object | None = None,
        ) -> TaskState: ...

        @staticmethod
        def _completion_content_snapshot(
            task: TaskState,
        ) -> tuple[Any, Any, str, float, TaskCheckpoint, dict[str, str], str]: ...

        @staticmethod
        def _canonical_memory_root(value: Any) -> str: ...

        def _task_memory_context(
            self,
            task_id: str,
            contract: GoalContract,
            context: ScopeContext,
            *,
            root_override: str = "",
            previous: Mapping[str, Any] | None = None,
        ) -> dict[str, Any] | None: ...

        @staticmethod
        def _validate_memory_audit(task: TaskState, *, require_audit: bool = True) -> None: ...

        def checkpoint(
            self,
            task_id: str,
            checkpoint: TaskCheckpoint,
            *,
            response_budget_tokens: int | None = None,
            expected_revision: str | int | float | None = None,
            capture_files: bool = False,
            actor: str = "agent",
            idempotency_key: str = "",
            expected_binding: Mapping[str, Any] | None = None,
            expected_root: str | None = None,
            expected_criteria: Sequence[str] | None = None,
            expected_binding_revision: str | None = None,
            _prepared_updated_at: float | None = None,
            _allow_server_memory_refresh: bool = False,
            _allow_server_mutation_freshness_refresh: bool = False,
            _allow_server_critic_review: bool = False,
        ) -> TaskState: ...

        def _commit_create(
            self, state: TaskState, event: AgentEvent, *, canonical_project_root: str = ""
        ) -> TaskState: ...

        def _commit_update(
            self,
            current: TaskState,
            updated: TaskState,
            event: AgentEvent,
            *,
            allow_server_memory_refresh: bool = False,
            allow_server_work_update: bool = False,
            expected_revision: float | None = None,
            allow_server_execution_update: bool = False,
            allow_server_mutation_freshness: bool = False,
            allow_server_scope_snapshot_update: bool = False,
            _rollback_snapshot: TaskScopeSnapshot | None = None,
            _plan_commit_lock_held: bool = False,
            _expected_verification_receipts: tuple[tuple[Any, ...], ...] | None = None,
        ) -> TaskState: ...

        def _row_to_state(self, row: tuple[Any, ...]) -> TaskState: ...

        def _db_path_available(self) -> bool: ...

        def _init_projection_table(self) -> None: ...

        def cleanup_worktree(
            self,
            task_id: str,
            delete_branch: bool = True,
            *,
            actor: str = "http-default",
            response_budget_tokens: int | None = None,
            _timeout_seconds: float = 30.0,
            _required_base_commit: str = "",
            _deadline_monotonic: float | None = None,
        ) -> dict[str, Any]: ...
