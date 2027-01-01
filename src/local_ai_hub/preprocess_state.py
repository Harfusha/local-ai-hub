"""Shared state and operations for cooperating ProjectPreprocessor stages."""

from __future__ import annotations

from typing import TYPE_CHECKING


# Steps can legitimately change phase, generation and inventory while running.
# Only this pair must remain stable at a root through terminal bookkeeping.
Registration = tuple[object, object]


def project_registration(row: sqlite3.Row | dict[str, Any] | None) -> Registration | None:
    if row is None or "registered_at" not in row.keys() or "workspace" not in row.keys():
        return None
    return row["registered_at"], row["workspace"]


if TYPE_CHECKING:
    from abc import abstractmethod
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    import sqlite3
    import threading
    from typing import Any, Callable, Literal, Protocol, Sequence

    from .background_admission_hold import BackgroundAdmissionHold
    from .background_gpu import IdleGPUWorker
    from .code_index import CodeIndex
    from .deterministic import DeterministicEngine
    from .external_tools import ExternalCodeIntelligence
    from .preprocess import _FileCardClaim
    from .preprocess_controls import PreprocessRoleGraph
    from .preprocess_lexical import delete_fts_rows
    from .preprocess_ingest import SinglePassIngestCache
    from .preprocess_write_actor import PreprocessWriteActor
    from .project_config import ProjectContext, ProjectPathPolicy
    from .rag import RAGStore
    from .rag_workspace_router import RAGWorkspaceRouter
    from .repo_tools import RepositoryTools
    from .scheduler import AffinityScheduler
    from .model_policy import ModelExecutionPolicy

    class PreprocessServices(Protocol):
        """Only the service operations needed when creating project cards."""

        model_policy: ModelExecutionPolicy

        def repo_profile(self, root: str) -> dict[str, Any]: ...
        def repo_map(self, root: str, max_symbols: int = 120) -> dict[str, Any]: ...
        def _battery_context_budget_factor(self) -> float: ...
        def _hybrid_context(
            self, root: str, query: str, *, workspace: str | None,
            max_tokens: int, prefetched_rag_result: dict[str, Any] | None = None,
        ) -> dict[str, Any]: ...


class PreprocessState:
    """ProjectPreprocessor initializes the state and combines the implementations.

    Keep declarations type-only so a stage can still be tested in isolation
    and a contract never supplies a fallback implementation at runtime.
    """

    if TYPE_CHECKING:
        scheduler: AffinityScheduler
        services: PreprocessServices
        external_tools: ExternalCodeIntelligence | None
        CPU_INDEX_PHASES: frozenset[str]
        CPU_INDEX_MEMORY_BYTES: int
        PHASES: tuple[str, ...]
        PHASE_WEIGHTS: dict[str, float]
        config: dict[str, Any]
        rag: RAGStore | RAGWorkspaceRouter
        repo_tools: RepositoryTools
        code_index: CodeIndex | None
        deterministic: DeterministicEngine | None
        background_gpu: IdleGPUWorker | None
        background_admission_hold: BackgroundAdmissionHold
        cfg: dict[str, Any]
        enabled: bool
        cpu_priority: str
        cpu_runs_during_foreground: bool

        state_dir: Path
        db_path: Path
        _preprocess_db_preexisting: bool
        _db_lock: threading.RLock
        _db_maintenance_lock: threading.Lock
        _control_lock: threading.RLock
        _stop: threading.Event
        _cpu_wakeup: threading.Event
        _gpu_wakeup: threading.Event
        _paused: threading.Event
        _global_status_lock: threading.Lock
        _status_cache: dict[str, Any]
        pause_marker: Path
        battery_pause_marker: Path
        install_root: Path

        max_preprocessing_projects: int
        exclusive_max_projects: int
        discover_worktrees: bool
        max_discovered_worktrees: int
        worktree_discovery_ttl: float
        _worktree_lock: threading.Lock
        _worktree_cache: dict[str, tuple[float, list[str]]]
        cpu_workers: int
        exclusive_cpu_workers: int
        reject_temp_projects: bool
        require_project_markers: bool
        _rag_inventory_digests: dict[str, tuple[tuple[int, int, tuple[int, int, int, int] | None], float]]
        _touch_lock: threading.Lock
        _last_touch: dict[str, float]
        _touch_debounce_seconds: float

        _watcher_active: bool
        _watched_roots: frozenset[str]
        _missed_watch_events: dict[str, int]
        _missed_watch_content: set[str]
        _dirty_lock: threading.RLock
        _watch_cache_lock: threading.Lock
        _watch_extensions_cache: dict[str, tuple[ProjectContext, set[str]]]
        _dirty_paths: dict[str, set[str]]
        _pending_inventory_requests: dict[str, int]
        _pending_inventory_rechecks: dict[str, int]
        _watch_revisions: dict[str, int]
        _recent_watch_events: dict[tuple[str, str], tuple[float, str]]

        _cpu_pool: ThreadPoolExecutor
        _exclusive_cpu_pool: ThreadPoolExecutor
        _hash_git_maps: dict[tuple[str, int], dict[str, str]]
        _hash_git_maps_lock: threading.RLock
        _code_index_pruned_generations: set[tuple[Any, ...]]
        _deterministic_pruned_generations: set[tuple[str, int, int]]
        _missing_refs_checked_generations: set[tuple[str, int, int]]
        _code_index_allowed_cache_lock: threading.Lock
        _code_index_demand_cache: dict[Any, list[str]]
        _code_index_scan_cursors: dict[
            str,
            tuple[tuple[Any, ...], tuple[tuple[str, str], ...], int, tuple[str, ...], object | None, tuple[str, ...]],
        ]
        _code_index_allowed_cache: dict[str, tuple[int, int, Any, dict[str, str], object]]

        _step_locks_guard: threading.Lock
        _step_locks: dict[str, threading.Lock]
        _unconfirmed_writes: set[str]
        _startup_repair_unconfirmed: bool
        _registration_locks: dict[str, threading.Lock]
        _active_step_status: dict[str, tuple[str, str, float, float]]
        _cpu_index_step: threading.local
        _sqlite_busy_seconds: float
        _sqlite_write_retries: int
        _write_actor: PreprocessWriteActor

        _lookup_cache_lock: threading.Lock
        _lookup_cache: dict[str, tuple[float, str, dict[str, Any]]]
        _lookup_cache_ttl: float
        _demand_priority_lock: threading.Lock
        _demand_priority_cache: dict[str, tuple[float, tuple[str, ...], tuple[Any, ...], tuple[str, ...]]]
        ingest_cache: SinglePassIngestCache

        _stats_lock: threading.Lock
        _last_db_maintenance: float
        _db_maintenance_retry_interval: int | None
        _stats: dict[str, int]
        _speed_tracker: dict[str, tuple[str, list[tuple[float, int]]]]
        _cpu_thread: threading.Thread | None
        _extra_cpu_threads: list[threading.Thread]
        _gpu_thread: threading.Thread | None
        _fs_watcher_thread: threading.Thread | None

        @abstractmethod
        def _connect(self, *, read_only: bool = False, wal: bool = True) -> sqlite3.Connection: ...

        @abstractmethod
        def _set_project(
            self,
            root: str,
            *,
            actor_priority: int | None = None,
            _force_generation: int | None = None,
            _expected_inventory_generation: int | None = None,
            _expected_snapshot: dict[str, Any] | None = None,
            _expected_registration: Registration | None = None,
            **values: Any,
        ) -> bool: ...

        @abstractmethod
        def _write_retry(
            self,
            operation: Any,
            *,
            actor_timeout: float | None = None,
            best_effort: bool = False,
            actor_priority: int = 1,
        ) -> Any: ...

        @staticmethod
        @abstractmethod
        def _root(root: str) -> str: ...

        @abstractmethod
        def _invalidate_status_cache(self) -> None: ...

        @abstractmethod
        def _wake_all(self) -> None: ...

        @abstractmethod
        def _record_model_failure_trace(
            self, model: str, prompt: str, system: str, schema: Any, max_tokens: int, source: str, failure: Any
        ) -> None: ...

        @abstractmethod
        def _rebalance_processing_slots(
            self,
            con: sqlite3.Connection,
            preferred_root: str | None = None,
            *,
            cpu_index_only: bool = False,
            workspace_focus: tuple[str, float] | None = None,
        ) -> None: ...

        @abstractmethod
        def _record_progress(self, root: str, count: int = 1) -> None: ...

        @abstractmethod
        def _configured_preprocessing_model(self) -> str: ...

        @abstractmethod
        def status(self, root: str | None = None, *, include_vector_coverage: bool = False) -> dict[str, Any]: ...

        @abstractmethod
        def _gpu_yield(self) -> bool: ...

        @abstractmethod
        def _finish_file_card_enrichment(
            self,
            claim: _FileCardClaim,
            *,
            success: bool,
            error: str | None = None,
            preempted: bool = False,
            outcome_unknown: bool = False,
            terminal_failure: bool = False,
            retry_after_seconds: float | None = None,
            terminal_after_attempts: int | None = None,
        ) -> bool: ...

        @abstractmethod
        def _yield(self) -> bool: ...

        @staticmethod
        @abstractmethod
        def _file_card_deferral_delay(result: dict[str, Any]) -> float | None: ...

        @abstractmethod
        def _background_work_allowed(self) -> bool: ...

        @abstractmethod
        def _project_path_allowed(
            self,
            root: str,
            relative: str,
            settings: Any,
            *,
            phase: str,
            size_bytes: int,
            path_policy: ProjectPathPolicy | None = None,
        ) -> bool: ...

        @abstractmethod
        def _store_file_card(
            self,
            root: str,
            item: sqlite3.Row,
            card_key: str,
            data: dict[str, Any],
            model: str,
            expected_hash: str | None = None,
            *,
            enrichment_claim: _FileCardClaim | None = None,
            expected_snapshot: dict[str, Any] | None = None,
        ) -> bool: ...

        @abstractmethod
        def _read_connection(self, *, deadline: float | None = None) -> sqlite3.Connection: ...

        @abstractmethod
        def _project_config_context(self, root: str) -> tuple[Any | None, Any | None]: ...

        @abstractmethod
        def _project_limit(self) -> int: ...

        @abstractmethod
        def _first_unowned_project(self, rows: list[sqlite3.Row]) -> sqlite3.Row | None: ...

        @abstractmethod
        def _file_card_enrichment_enabled(self) -> bool: ...

        @abstractmethod
        def _file_card_pipeline_version(self) -> str: ...

        @abstractmethod
        def _project_phase_allowed(self, root: str, phase: str) -> bool: ...

        @abstractmethod
        def _project_row(self, root: str) -> sqlite3.Row | None: ...

        @staticmethod
        @abstractmethod
        def _generated_card_data(result: dict[str, Any]) -> Any: ...

        @abstractmethod
        def _warm_file_card_ready(self) -> bool: ...

        @abstractmethod
        def _scheduler_background_allowed(self) -> bool: ...

        @abstractmethod
        def _reusable_file_card(
            self,
            row: sqlite3.Row,
            models: set[str],
            *,
            allow_deterministic: bool = False,
            root: str | None = None,
            path: str | None = None,
        ) -> bool: ...

        @staticmethod
        @abstractmethod
        def _valid_enriched_file_card(data: Any) -> bool: ...

        @staticmethod
        @abstractmethod
        def _bound_generation_set(s: set[tuple[Any, ...]], max_size: int = 512) -> set[tuple[Any, ...]]: ...

        @abstractmethod
        def request_project_inventory(self, root: str, *, content_recheck: bool = False) -> bool: ...

        @abstractmethod
        def _dirty_paths_pending(self, root: str) -> bool: ...

        @abstractmethod
        def _run_project_step(
            self,
            row: dict[str, Any],
            *,
            exclusive_only: bool = False,
            cpu_index_only: bool = False,
            warm_cards_only: bool = False,
        ) -> bool | None: ...

        @abstractmethod
        def _exclusive_mode_active(self) -> bool: ...

        runtime: Any
        learner: Any | None
        telemetry: Any | None
        _PROJECT_COLUMNS: frozenset[str]
        _delete_fts_rows = staticmethod(delete_fts_rows)

        @abstractmethod
        def is_paused(self) -> bool: ...

        @abstractmethod
        def _defer_project_step(
            self, root: str, exc: Any, poll: float, registration: Registration | None = None,
        ) -> None: ...

        @abstractmethod
        def notify_directory_changed(self, root: str, paths: list[str]) -> bool: ...

        @abstractmethod
        def notify_path_changed(
            self, changed_path: str, *, fast_path: bool = False,
            root_hint: str | None = None, watcher_event: str = "",
        ) -> bool: ...

        @abstractmethod
        def _add_project_text_extensions(self, root: str, files: dict[str, dict[str, Any]], api: Any | None, context: Any | None) -> None: ...

        @abstractmethod
        def _begin_rag_audit(
            self, row: dict[str, Any],
        ) -> tuple[Any, Callable[[sqlite3.Connection], bool]]: ...

        @abstractmethod
        def _audit_rag_sync_batch(
            self, root: str, workspace: str, limit: int = 128,
            current_registration: Callable[[sqlite3.Connection], bool] | None = None,
        ) -> bool: ...

        @staticmethod
        @abstractmethod
        def _checkpoint_stats_readable(raw: Any) -> bool: ...

        @abstractmethod
        def _claim_file_card_enrichment(self, content_hash: str, model: str) -> _FileCardClaim | None: ...

        @abstractmethod
        def _cleanup_deleted_projects_locked(self, *, prune_missing: bool = True) -> dict[str, Any]: ...

        @staticmethod
        @abstractmethod
        def _completed_rag_path_has_content(root: str, relative_path: str) -> bool: ...

        @abstractmethod
        def _configured_preprocessing_draft_model(self) -> str: ...

        @abstractmethod
        def _consume_dirty_paths(self, root: str, limit: int = 1024) -> set[str]: ...

        @abstractmethod
        def _content_card_key(self, content_hash: str) -> str: ...

        @abstractmethod
        def _cpu_index_allow_foreground(self) -> bool: ...

        @abstractmethod
        def _cpu_loop(self, worker_index: int = 0) -> None: ...

        @abstractmethod
        def _defer_missing_project_root(self, root: str) -> bool: ...

        @abstractmethod
        def _defer_watch_reconciliation(self, root: str, *, content_recheck: bool = True) -> None: ...

        @abstractmethod
        def _external_backend_available(self, backend: str) -> bool: ...

        @staticmethod
        @abstractmethod
        def _external_error_is_revision_scoped(error: str) -> bool: ...

        @staticmethod
        @abstractmethod
        def _external_retry_delay(retry_count: int) -> float: ...

        @abstractmethod
        def _external_revision(self, root: str) -> str: ...

        @abstractmethod
        def _file_card_dispatch_fallbacks(self, model: str) -> tuple[str, ...]: ...

        @abstractmethod
        def _file_card_fallbacks(self, model: str) -> tuple[str, ...]: ...

        @abstractmethod
        def _find_lexical_pending(self, root: str, limit: int) -> list[sqlite3.Row]: ...

        @abstractmethod
        def _find_next_files(self, root: str, limit: int, *, enrich_cards: bool | None = None, focus_registered_at: float | None = None) -> list[sqlite3.Row]: ...

        @abstractmethod
        def _finish_project_card_step(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _forced_preprocess_files(self, root: str, settings: Any) -> dict[str, dict[str, Any]]: ...

        @abstractmethod
        def _forget_project_runtime(self, root: str) -> None: ...

        @abstractmethod
        def _fs_watcher_loop(self) -> None: ...

        @abstractmethod
        def _gpu_loop(self) -> None: ...

        @staticmethod
        @abstractmethod
        def _ground_card_data(data: Any, path: str, source_text: str, deterministic: Any = None) -> Any: ...

        @abstractmethod
        def _hash_pool(self) -> ThreadPoolExecutor: ...

        @abstractmethod
        def _hot_queries(self) -> list[str]: ...

        @abstractmethod
        def _insert_fts_rows(self, con: sqlite3.Connection, rows: Sequence[tuple[str, str, str]]) -> None: ...

        @abstractmethod
        def _invalidate_stale_source_refs(
            self, root: str, stale_paths: list[str], pending_hashes: dict[str, str],
            current_registration: Callable[[sqlite3.Connection], bool] | None = None,
        ) -> list[str] | None: ...

        @abstractmethod
        def _is_ephemeral_root(self, resolved: str) -> bool: ...

        @abstractmethod
        def _is_internal_root(self, resolved: str) -> bool: ...

        @staticmethod
        @abstractmethod
        def _is_locked_error(exc: BaseException) -> bool: ...

        @abstractmethod
        def _learned_priority_paths(self, root: str) -> tuple[str, ...]: ...

        @abstractmethod
        def _link_cached_file_cards(self, con: sqlite3.Connection, root: str, paths: Sequence[str] | None = None) -> None: ...

        @abstractmethod
        def _link_cached_source_text(self, con: sqlite3.Connection, root: str, now: float, paths: Sequence[str] | None = None) -> None: ...

        @abstractmethod
        def _link_content_reuse(self, root: str) -> None: ...

        @abstractmethod
        def _link_missing_fts_rows(self, con: sqlite3.Connection, root: str, paths: Sequence[str] | None = None) -> None: ...

        @staticmethod
        @abstractmethod
        def _matching_module_cards(modules: list[tuple[str, str, dict[str, Any]]], terms: set[str], limit: int) -> list[dict[str, Any]]: ...

        @abstractmethod
        def _modules_needing_card(self, root: str, *, prefix_limit: int | None = None, needed_limit: int | None = None) -> list[tuple[str, str, list[dict[str, Any]]]]: ...

        @abstractmethod
        def _obsolete_module_names(self, con: sqlite3.Connection, root: str, names: set[str]) -> set[str]: ...

        @abstractmethod
        def _parent_snapshot_is_current(self, parent_root: str) -> bool: ...

        @abstractmethod
        def _path_file_card_key(self, content_hash: str, source: str, root: str, path: str) -> str: ...

        @abstractmethod
        def _pending_stub_cards(self, root: str) -> int: ...

        @abstractmethod
        def _proactive_git_seeds(self, root: str, allowed: dict[str, str]) -> list[str]: ...

        @abstractmethod
        def _project_profile(self, root: str, profile: Any) -> Any: ...

        @abstractmethod
        def _project_registration_lock(self, root: str) -> threading.Lock: ...

        @staticmethod
        @abstractmethod
        def _project_root_state(root: str) -> Literal['directory', 'not_directory', 'missing', 'volume_unavailable', 'inaccessible']: ...

        @abstractmethod
        def _project_settings(self, root: str) -> Any: ...

        @abstractmethod
        def _project_step_lock(self, root: str) -> threading.Lock: ...

        @staticmethod
        @abstractmethod
        def _project_waits_for_root(row: Any) -> bool: ...

        @abstractmethod
        def _prune_missing_file_refs(self, root: str) -> int: ...

        @abstractmethod
        def _prune_obsolete_module_cards(self, con: sqlite3.Connection, root: str, names: set[str]) -> bool: ...

        @abstractmethod
        def _rag_reindex_paths(self, root: str, workspace: str, *, limit: int) -> list[str]: ...

        @abstractmethod
        def _ranked_lexical_paths(self, con: sqlite3.Connection, root: str, expression: str, limit: int) -> list[str]: ...

        @abstractmethod
        def _reconcile_missing_reference_rows(
            self, *, root: str, missing: list[str], existence: dict[str, str],
            pending_hashes: dict[str, str],
            current_registration: Callable[[sqlite3.Connection], bool] | None = None,
        ) -> bool: ...

        @abstractmethod
        def _record_project_step_failure(
            self, root: str, exc: Exception, poll: float, registration: Registration | None = None,
        ) -> None: ...

        @abstractmethod
        def _refresh_deferred_card_summaries(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _repair_attached_file_cards(self, con: sqlite3.Connection, now: float) -> tuple[str, str]: ...

        @abstractmethod
        def _role_graph(self) -> PreprocessRoleGraph: ...

        @abstractmethod
        def _run_idle_database_maintenance(self) -> bool: ...

        @abstractmethod
        def _seed_from_parent(self, root: str, parent_root: str) -> dict[str, int]: ...

        @abstractmethod
        def _step(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_code_index(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_deterministic(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_diagnostics(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_external_index(self, row: dict[str, Any], backend: str, next_phase: str) -> bool: ...

        @abstractmethod
        def _step_file_card(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_hash(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_hot_query(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_inventory(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_lexical(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_module(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_project(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _step_rag(self, row: dict[str, Any]) -> bool: ...

        @abstractmethod
        def _store_module_card(self, root: str, module: str, revision: str, module_data: dict[str, Any],
                               *, expected_snapshot: dict[str, Any] | None = None) -> bool: ...

        @abstractmethod
        def _take_bound_workspace_focus(self) -> tuple[str, float] | None: ...

        @abstractmethod
        def _valid_grounded_file_card(self, data: Any) -> bool: ...

        @abstractmethod
        def _warm_file_card_model(self) -> str: ...

        @abstractmethod
        def _warm_file_cards_due(self, root: str) -> bool: ...

        @abstractmethod
        def _watcher_covers(self, root: str) -> bool: ...

        @abstractmethod
        def cleanup_orphaned_indexes(self, max_roots: int | None = None) -> dict[str, Any]: ...

        @abstractmethod
        def context_revision(self, root: str, *, deadline: float | None = None) -> str: ...

        @abstractmethod
        def lookup(self, root: str, query: str, limit: int = 5, *, deadline: float | None = None) -> dict[str, Any]: ...
