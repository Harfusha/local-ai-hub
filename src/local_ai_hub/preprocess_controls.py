from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .preprocess_state import PreprocessState
from .features import feature_allowed
from .preprocess_card_store import (
    ENRICHABLE_DETERMINISTIC_MODELS, ENRICHABLE_MODEL_PLACEHOLDERS, FILE_CARD_ENRICHMENT_BLOCKED,
)
from .project_config import ProjectPathPolicy


# Slot admission and worker selection must agree when requests keep arriving.
OLDEST_FIRST_AFTER_SECONDS = 30 * 60
OLDEST_FIRST_ORDER = "CASE WHEN updated_at<=? THEN updated_at END ASC NULLS LAST"

# Slot admission and worker selection must agree on CPU redirects. A newer
# scan alone cannot interrupt publication of an existing RAG snapshot.
CPU_INDEX_REDIRECT_SQL = """CASE
    WHEN phase='rag' THEN (inventory_completed_generation=0 AND inventory_request_generation>0) OR EXISTS (
        SELECT 1 FROM file_refs f WHERE f.root=projects.root AND f.needs_hash=1)
    ELSE inventory_request_generation>inventory_completed_generation
END"""


@lru_cache(maxsize=4096)
def _slot_checkout_available(root: str, observation_window: int) -> bool:
    """Short-lived scheduling hint; never an authorization or step guard."""
    from .preprocess_status import _metadata_only_worktree_alias, project_directory_available

    return (project_directory_available(root) is not False
            and _metadata_only_worktree_alias(root) is not True)


def _slot_checkout_hint(root: str) -> bool:
    # Rebalancing may run many times per second while holding a SQLite writer.
    # Recheck on the next second; the selected step validates the root separately.
    available = _slot_checkout_available(root, int(time.monotonic()))
    if available:
        return True
    # A formerly metadata-only checkout can acquire source files within the
    # same observation window. A cached negative must not suppress that work.
    from .preprocess_status import _metadata_only_worktree_alias, project_directory_available
    return project_directory_available(root) is not False and _metadata_only_worktree_alias(root) is not True


@dataclass(frozen=True)
class PreprocessRoleGraph:
    primary_model: str
    cascade_enabled: bool
    draft_model: str | None
    refiner_model: str | None
    fallback_enabled: bool
    fallback_models: tuple[str, ...]
    hierarchical_semantic_enabled: bool = False

    @property
    def hierarchical(self) -> bool:
        return bool(self.hierarchical_semantic_enabled and self.cascade_enabled and self.primary_model and self.draft_model and self.refiner_model
                    and len({self.primary_model, self.draft_model, self.refiner_model}) == 3)

    @property
    def effective_phases(self) -> tuple[str, ...]:
        phases = ["deterministic"]
        if self.draft_model:
            phases.append("draft")
        if self.refiner_model:
            phases.append("refiner")
        if self.hierarchical:
            phases.append("target")
        elif self.fallback_models:
            phases.append("fallback")
        return tuple(phases)


def structured_synthesis_disabled(preprocessor: Any) -> bool:
    """Effective structured policy without changing the configured model."""
    from .basalt_profiles import experimental_mini
    return bool(preprocessor.cfg.get("disable_llm_card_synthesis", False)
                or experimental_mini(preprocessor._configured_preprocessing_model()))


class PreprocessControlsMixin(PreprocessState):
    CPU_INDEX_PHASES = frozenset({"inventory", "hash", "code_index", "deterministic", "lexical"})
    CPU_INDEX_MEMORY_BYTES = 512 * 1024**2

    def _cpu_index_allow_foreground(self) -> bool:
        # Exclusive preprocessing has already drained foreground work and
        # rejects new foreground requests. It need not wait for the idle grace.
        return self.cpu_runs_during_foreground or self._exclusive_mode_active()

    def _wake_all(self) -> None:
        self._cpu_wakeup.set()
        self._gpu_wakeup.set()

    def _exclusive_mode_active(self) -> bool:
        try:
            from .operational_mode import load_operational_mode
            snapshot = load_operational_mode(self.state_dir)
            return not snapshot.degraded and snapshot.mode == "preprocessing"
        except (AttributeError, OSError, ValueError, TypeError):
            return False

    def _project_limit(self) -> int:
        if self._exclusive_mode_active():
            return getattr(self, "exclusive_max_projects", self.max_preprocessing_projects)
        return self.max_preprocessing_projects

    def _hash_pool(self) -> ThreadPoolExecutor:
        if self._exclusive_mode_active():
            return getattr(self, "_exclusive_cpu_pool", self._cpu_pool)
        return self._cpu_pool

    def _role_graph(self) -> PreprocessRoleGraph:
        config = getattr(self, "config", {}) if isinstance(getattr(self, "config", None), dict) else {}
        prep_cfg = config.get("preprocessing", {}) if isinstance(config.get("preprocessing"), dict) else {}
        resilience = config.get("resilience", {}) if isinstance(config.get("resilience"), dict) else {}

        primary = str(prep_cfg.get("model") or "").strip()
        cascade_enabled = prep_cfg.get("cascade_enabled", True) is True
        hierarchical_semantic_enabled = prep_cfg.get("hierarchical_semantic_enabled") is True
        fallback_enabled = resilience.get("model_fallback_enabled", True) is True

        from .basalt_profiles import experimental_mini
        draft_model = None
        refiner_model = None
        if cascade_enabled:
            d = str(prep_cfg.get("draft_model") or "").strip()
            if d and d != primary and not experimental_mini(d):
                draft_model = d
            r = str(prep_cfg.get("refiner_model") or "").strip()
            if r and r != primary and not experimental_mini(r):
                refiner_model = r

        fallback_models: list[str] = []
        if fallback_enabled:
            # Only explicitly configured preprocessing variants may be
            # proposed. A tiny card failure must never pull in the foreground
            # fast/heavy role graph. Runtime availability, task budget,
            # foreground priority and current resource admission decide use.
            if cascade_enabled and not (hierarchical_semantic_enabled and draft_model and refiner_model and len({primary, draft_model, refiner_model}) == 3):
                for c in (refiner_model, draft_model):
                    if c and c not in fallback_models:
                        fallback_models.append(c)

        return PreprocessRoleGraph(
            primary_model=primary,
            cascade_enabled=cascade_enabled,
            draft_model=draft_model,
            refiner_model=refiner_model,
            fallback_enabled=fallback_enabled,
            fallback_models=tuple(fallback_models),
            hierarchical_semantic_enabled=hierarchical_semantic_enabled,
        )

    def _configured_preprocessing_model(self) -> str:
        return self._role_graph().primary_model

    def _configured_preprocessing_draft_model(self) -> str:
        return self._role_graph().draft_model or ""

    def _warm_file_card_model(self) -> str:
        """Explicit compact/direct Basalt alias, independent of residency."""
        warm_model = self.cfg.get("warm_basalt_model", "")
        if not isinstance(warm_model, str) or not warm_model or not self.cfg.get("compact_semantic", False):
            return ""
        from .basalt_profiles import experimental_mini
        # This lane always requests a structured file card. The exact
        # experimental MiniCPM native route only accepts plain text; do not
        # probe its residency or suppress the dedicated preprocessing model.
        if experimental_mini(warm_model):
            return ""
        from .model_fallback_policy import configured_model_fallback_limit
        from .basalt_routes import configured_basalt_model_ids
        graph = self._role_graph()
        max_fallbacks = configured_model_fallback_limit(self.config)
        effective_draft = graph.draft_model in graph.fallback_models[:max_fallbacks]
        if (not graph.primary_model or experimental_mini(graph.primary_model) or graph.hierarchical
                or effective_draft or warm_model == graph.primary_model
                or warm_model not in configured_basalt_model_ids(self.config, distinct_only=True)):
            return ""
        return warm_model

    def _warm_file_card_ready(self) -> bool:
        model = self._warm_file_card_model()
        hint = getattr(getattr(self, "scheduler", None), "resident_basalt_context_hint", None)
        return bool(model and self._file_card_enrichment_enabled() and callable(hint) and hint(model))

    def _warm_file_cards_due(self, root: str) -> bool:
        """Only due direct cards, not the derived summaries at this phase's tail."""
        from . import preprocess as services_module
        now = services_module.time.time()
        models = tuple(model for model in ENRICHABLE_DETERMINISTIC_MODELS if model != "deterministic-barrel")
        placeholders = ",".join("?" for _ in models)
        with self._db_lock, services_module.closing(self._connect()) as con:
            return con.execute(
                f"""SELECT 1 FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                WHERE f.root=? AND f.size<=? AND f.needs_hash=0
                  AND (f.card_key IS NULL OR c.model IN ({placeholders}))
                  AND NOT EXISTS (SELECT 1 FROM file_card_enrichment e
                    WHERE e.content_hash=f.content_hash AND e.model=? AND e.pipeline_version=?
                    AND e.status!='complete' AND {FILE_CARD_ENRICHMENT_BLOCKED}) LIMIT 1""",
                (root, int(self.cfg.get("file_card_max_bytes", 180000)), *models,
                 self._configured_preprocessing_model(), self._file_card_pipeline_version(), now, now),
            ).fetchone() is not None

    def _file_card_enrichment_enabled(self) -> bool:
        if structured_synthesis_disabled(self):
            return False
        model = self._configured_preprocessing_model()
        if not model:
            return False
        exclusive = self.cfg.get("exclusive", {})
        if (self._exclusive_mode_active() and isinstance(exclusive, dict)
                and exclusive.get("enrich_stub_cards", True) is False):
            return False
        return self._background_work_allowed()

    def _pending_stub_cards(self, root: str) -> int:
        from . import preprocess as services_module
        if not self._file_card_enrichment_enabled():
            return 0
        background_model = self._configured_preprocessing_model()
        now = services_module.time.time()
        with self._db_lock, services_module.closing(self._connect()) as con:
            return int(con.execute(
                "SELECT COUNT(*) FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key "
                f"WHERE f.root=? AND c.model IN ({ENRICHABLE_MODEL_PLACEHOLDERS}) "
                "AND f.size<=? AND NOT EXISTS (SELECT 1 FROM file_card_enrichment e "
                "WHERE e.content_hash=f.content_hash AND e.model=? AND e.pipeline_version=? "
                f"AND e.status!='complete' AND {FILE_CARD_ENRICHMENT_BLOCKED})",
                (root, *ENRICHABLE_DETERMINISTIC_MODELS, int(self.cfg.get("file_card_max_bytes", 180000)),
                 background_model, self._file_card_pipeline_version(), now, now),
            ).fetchone()[0])

    @staticmethod
    def _valid_enriched_file_card(data: Any) -> bool:
        from . import preprocess as services_module
        if not isinstance(data, dict):
            return False
        properties = services_module.CARD_SCHEMA["properties"]
        if set(data) - set(properties) - {"_input_prompt_budget"}:
            return False
        required_fields = ("purpose", "symbols", "dependencies", "side_effects", "risks", "tests", "keywords")
        if any(field not in data for field in required_fields):
            return False
        purpose = data.get("purpose")
        purpose_limit = properties["purpose"]["maxLength"]
        if (not isinstance(purpose, str) or not isinstance(purpose_limit, int) or len(purpose) > purpose_limit
                or not purpose.strip()):
            return False
        # A complete, schema-valid JSON response can conceal a repetition loop
        # between JSON delimiters. Reuse the generation watchdog per claim rather
        # than accepting poisoned semantic cards or rejecting exact source quotes.
        from .ollama import RepetitionWatchdog
        def repeats(value: str) -> bool:
            return RepetitionWatchdog(max_repeat=3).push(value)
        if repeats(purpose):
            return False
        populated = bool(purpose and purpose.strip())
        for field, rule in properties.items():
            if rule["type"] != "array" or field == "evidence":
                continue
            if field not in data:
                if field in required_fields:
                    return False
                continue
            values = data.get(field)
            max_items = rule["maxItems"]
            items = rule["items"]
            if (not isinstance(values, list) or not isinstance(max_items, int) or len(values) > max_items
                    or not isinstance(items, dict)):
                return False
            item_limit = items["maxLength"]
            if any(not isinstance(item, str) or not item.strip() or len(item) > item_limit or repeats(item) for item in values):
                return False
            populated = populated or bool(values)
        epistemic = data.get("epistemic_class")
        if epistemic is not None and epistemic not in ("deterministic_fact", "source_verified_fact", "llm_draft", "llm_enriched", "verified_fact"):
            return False
        conf = data.get("confidence")
        if conf is not None and (not isinstance(conf, (int, float)) or not (0.0 <= conf <= 1.0)):
            return False
        evidence = data.get("evidence")
        if evidence:
            evidence_limit = properties["evidence"]["maxItems"]
            if not isinstance(evidence, list) or not isinstance(evidence_limit, int) or len(evidence) > evidence_limit:
                return False
            for item in evidence:
                if (not isinstance(item, dict) or set(item) != {"field", "value", "quote"}
                        or not isinstance(item["field"], str)
                        or item["field"] not in {"purpose", "symbols", "dependencies", "side_effects", "risks", "tests", "keywords", "process_flow", "business_rules"}
                        or not all(isinstance(item[key], str) and item[key].strip() for key in ("value", "quote"))
                        or len(item["value"]) > 500 or len(item["quote"]) > 500):
                    return False
        flow = data.get("process_flow")
        if flow is not None:
            from .repo_plan.schema_validation import RepoPlanError
            from .repo_knowledge_graph import validate_process_flow
            try:
                validate_process_flow(flow)
            except RepoPlanError:
                return False
            if not isinstance(evidence, list) or not any(
                isinstance(item, dict) and item.get("field") == "process_flow" for item in evidence
            ):
                return False
        return populated

    def _valid_grounded_file_card(self, data: Any) -> bool:
        if isinstance(data, dict) and "ast_symbol_chunks" in data:
            chunks = data["ast_symbol_chunks"]
            if not isinstance(chunks, list) or not all(isinstance(chunk, dict) for chunk in chunks):
                return False
            data = {key: value for key, value in data.items() if key != "ast_symbol_chunks"}
        return self._valid_enriched_file_card(data)

    def _scheduler_background_allowed(self) -> bool:
        if self._exclusive_mode_active():
            return self._background_work_allowed() and not self.scheduler.foreground_busy()
        return self.scheduler.background_allowed()

    def _rebalance_processing_slots(
        self, con: sqlite3.Connection, preferred_root: str | None = None, *, cpu_index_only: bool = False,
        workspace_focus: tuple[str, float] | None = None,
    ) -> None:
        """Keep all registered projects active; cap only runnable preprocessing work."""
        from . import preprocess as services_module
        from .preprocess_status import _retry_timestamp

        limit = self._project_limit()
        now = services_module.time.time()
        fairness_cutoff = now - 300.0
        # Older temporary yields used status=paused without the operator's
        # paused flag. Restore those checkpoints to the runnable queue.
        con.execute(
            "UPDATE projects SET status='queued' WHERE paused=0 AND status='paused' AND phase<>?",
            (self.PHASES[-1],),
        )
        preference = "CASE WHEN root=? THEN 0 ELSE 1 END"
        preference_args: tuple[str | float, ...] = (preferred_root or "",)
        if preferred_root is None and workspace_focus is not None:
            # Hints are weaker than actual foreground use, explicit requests and
            # starvation protection. A later registration cannot inherit a hint.
            phases = tuple(sorted(self.CPU_INDEX_PHASES))
            bindings = ",".join("?" for _ in phases)
            preference = ("CASE WHEN root=? AND registered_at<? AND retry_after<=? "
                          f"AND status IN ('queued','waiting') AND phase IN ({bindings}) THEN 0 ELSE 1 END")
            preference_args = (*workspace_focus, now, *phases)
        candidates = con.execute(
            f"""SELECT root,status,phase,retry_after,next_check_at,last_error,
                       {CPU_INDEX_REDIRECT_SQL} AS cpu_redirect
                FROM projects
               WHERE paused=0 AND phase<>?
                 AND status IN ('queued','running','waiting','error')
               ORDER BY force_refresh DESC, {OLDEST_FIRST_ORDER},
                        -- Match worker priority only until the next progress update.
                        CASE WHEN status IN ('queued','waiting') AND last_requested_at>=?
                                  AND last_requested_at>=updated_at THEN 0 ELSE 1 END,
                        CASE WHEN status IN ('queued','waiting') AND last_requested_at>=?
                                  AND last_requested_at>=updated_at THEN last_requested_at END DESC,
                        CASE WHEN updated_at<=? THEN 0 ELSE 1 END,
                        CASE WHEN updated_at<=? AND last_requested_at>=? THEN 0 ELSE 1 END,
                        CASE WHEN updated_at<=? AND last_requested_at>=? THEN last_requested_at END DESC,
                        CASE WHEN updated_at<=? THEN updated_at END ASC,
                        {preference},
                        last_requested_at DESC,updated_at DESC""",
            (self.PHASES[-1], now - OLDEST_FIRST_AFTER_SECONDS,
             fairness_cutoff, fairness_cutoff, fairness_cutoff, fairness_cutoff, fairness_cutoff,
             fairness_cutoff, fairness_cutoff, fairness_cutoff, *preference_args),
        ).fetchall()
        unavailable_roots = {
            str(row["root"]) for row in candidates
            if not _slot_checkout_hint(str(row["root"]))
        }
        guard = getattr(self, "_step_locks_guard", None)
        with guard if guard is not None else services_module.nullcontext():
            locks = getattr(self, "_step_locks", {})
            runnable = []
            for row in candidates:
                root = str(row["root"])
                lock = locks.get(root)
                if lock is not None and lock.locked():
                    runnable.append(row)
                    continue
                retry_at = _retry_timestamp(row["retry_after"])
                if retry_at is None:
                    # Preserve the damaged checkpoint for an explicit rescan.
                    con.execute("UPDATE projects SET status='error',paused=1,updated_at=? WHERE root=?", (now, root))
                    continue
                # A cached positive checkout hint may predate a detach.
                # Root-waiting rows are released only by the recovery check.
                if row["status"] == "waiting" and self._project_waits_for_root(row):
                    continue
                # Stable inventory failures need an explicit request or watcher
                # change. Only a scheduled retry may consume another slot.
                if (row["status"] == "waiting" and row["phase"] == "inventory"
                        and str(row["last_error"] or "").startswith("inventory_incomplete:")
                        and not row["next_check_at"]):
                    continue
                if root in unavailable_roots:
                    if row["status"] != "waiting":
                        con.execute("UPDATE projects SET status='waiting' WHERE root=? AND paused=0", (root,))
                    continue
                if retry_at > now:
                    # Only a held step lock above may reserve a slot during
                    # backoff. Preserve the retry deadline across admission.
                    if row["status"] in ("running", "queued"):
                        con.execute("UPDATE projects SET status='waiting' WHERE root=? AND paused=0", (root,))
                    continue
                runnable.append(row)
            candidates = runnable
            gpu_blocked = (callable(getattr(getattr(self, "scheduler", None), "background_allowed", None))
                           and self._scheduler_background_allowed() is False)

            def cpu_ready(row: sqlite3.Row) -> bool:
                return row["phase"] in self.CPU_INDEX_PHASES or bool(row["cpu_redirect"])

            candidates.sort(key=lambda row: (
                not bool(locks.get(str(row["root"])) and locks[str(row["root"])].locked()),
                cpu_index_only and not cpu_ready(row),
                gpu_blocked and row["phase"] in {"rag", "file_card_enrichment"} and not cpu_ready(row),
            ))
            if not cpu_index_only and limit > 1 and not any(cpu_ready(row) for row in candidates[:limit]):
                # Keep one slot for independent indexing even when older GPU work cannot run.
                cpu_index = next((i for i, row in enumerate(candidates) if cpu_ready(row)), None)
                replace = next((i for i in range(min(limit, len(candidates)) - 1, -1, -1)
                                if candidates[i]["root"] != preferred_root
                                and not (locks.get(str(candidates[i]["root"]))
                                         and locks[str(candidates[i]["root"])].locked())), None)
                if cpu_index is not None and cpu_index >= limit and replace is not None:
                    candidates.insert(replace, candidates.pop(cpu_index))
            for index, row in enumerate(candidates):
                root = str(row["root"])
                if locks.get(root) and locks[root].locked():
                    continue
                cur_status = str(row["status"])
                if index < limit:
                    if cur_status == "error":
                        # A due retry must win a slot before any worker can claim it.
                        # Keep the error evidence until the first successful step.
                        con.execute("UPDATE projects SET status='queued' WHERE root=?", (root,))
                    elif cur_status == "waiting":
                        con.execute("UPDATE projects SET status='queued',retry_after=0 WHERE root=?", (root,))
                elif cur_status in ("queued", "running"):
                    con.execute("UPDATE projects SET status='waiting' WHERE root=?", (root,))

    def _project_phase_allowed(self, root: str, phase: str) -> bool:
        if phase == "rag" and not feature_allowed(self.config, "rag"):
            return False
        from . import preprocess as services_module
        api, context = self._project_config_context(root)
        if context is None:
            return services_module.phase_is_allowed(services_module.resolve_project_config(root).settings, phase)
        checker = getattr(api, "phase_is_allowed", services_module.phase_is_allowed)
        return bool(checker(context.settings, phase))

    def _project_path_allowed(
        self,
        root: str,
        relative: str,
        settings: Any,
        *,
        phase: str,
        size_bytes: int,
        path_policy: ProjectPathPolicy | None = None,
    ) -> bool:
        from . import preprocess as services_module
        parts = services_module.Path(relative).parts
        ignored_dirs: set[str] = getattr(self.repo_tools, "ignore_dirs", set())
        hard_dirs = {".git", ".svn", ".hg", ".serena", ".local-ai-hub"}
        hard_denied = any(part.lower() in hard_dirs for part in parts[:-1])
        ignore_extensions: set[str] = getattr(self.repo_tools, "ignore_extensions", set())
        hard_denied = hard_denied or services_module.Path(relative).suffix.lower() in ignore_extensions
        extensions: set[str] = getattr(self.repo_tools, "extensions", set())
        project_extensions = {str(value).lower() for value in getattr(settings, "text_extensions", ())}
        for override in getattr(settings, "language_overrides", {}).values():
            project_extensions.update(str(value).lower() for value in override.get("text_extensions", ()))
        binary_extensions = {str(value).lower() for value in getattr(settings, "binary_extensions", ())}
        project_extensions.difference_update(binary_extensions)
        hard_denied = hard_denied or services_module.Path(relative).suffix.lower() in binary_extensions
        special_filenames: set[str] = getattr(self.repo_tools, "special_filenames", set())
        if extensions and services_module.Path(relative).suffix.lower() not in extensions and services_module.Path(relative).suffix.lower() not in project_extensions and services_module.Path(relative).name.lower() not in special_filenames:
            hard_denied = True
        checker = path_policy.allows if path_policy is not None else None
        if checker is None:
            return services_module.path_is_allowed(
                root,
                services_module.Path(root) / relative,
                settings,
                phase=phase,
                soft_ignored=any(part.lower() in ignored_dirs for part in parts[:-1]),
                hard_denied=hard_denied,
                size_bytes=size_bytes,
            )
        return checker(
            services_module.Path(root) / relative,
            phase=phase,
            soft_ignored=any(part.lower() in ignored_dirs for part in parts[:-1]),
            hard_denied=hard_denied,
            size_bytes=size_bytes,
        )

    def _forced_preprocess_files(self, root: str, settings: Any) -> dict[str, dict[str, Any]]:
        from . import preprocess as services_module
        base = services_module.Path(root).resolve(strict=True)
        path_policy = services_module.ProjectPathPolicy(base, settings)
        patterns = list(settings.force_include_paths)
        patterns.extend(
            pattern
            for pattern, action in settings.path_overrides.items()
            if action == "include"
        )
        maximum = max(1, int(getattr(self.repo_tools, "max_files", 8000)))
        files: dict[str, dict[str, Any]] = {}
        visited = 0
        for pattern in patterns:
            try:
                candidates = base.glob(pattern)
                for candidate in candidates:
                    visited += 1
                    if visited > maximum * 4:
                        return files
                    if not candidate.is_file():
                        continue
                    resolved = candidate.resolve(strict=True)
                    if not resolved.is_relative_to(base):
                        continue
                    relative = resolved.relative_to(base).as_posix()
                    stat = resolved.stat()
                    size = int(stat.st_size)
                    if size > int(getattr(self.repo_tools, "max_file_bytes", size)):
                        continue
                    if not self._project_path_allowed(
                        str(base), relative, settings, phase="preprocess", size_bytes=size,
                        path_policy=path_policy,
                    ):
                        continue
                    files[relative] = {
                        "path": relative,
                        "size": size,
                        "mtime_ns": int(stat.st_mtime_ns),
                        "extension": resolved.suffix.lower(),
                    }
                    if len(files) >= maximum:
                        return files
            except (OSError, RuntimeError, ValueError):
                continue
        return files

    def _first_unowned_project(self, rows: list[sqlite3.Row]) -> sqlite3.Row | None:
        rows = [row for row in rows if _slot_checkout_hint(str(row["root"]))]
        guard = getattr(self, "_step_locks_guard", None)
        if guard is None:
            return rows[0] if rows else None
        with guard:
            if sum(lock.locked() for lock in self._step_locks.values()) >= self._project_limit():
                return None
            for row in rows:
                if str(row["root"]) in getattr(self, "_unconfirmed_writes", ()):
                    continue
                lock = self._step_locks.get(str(row["root"]))
                if lock is None or not lock.locked():
                    return row
        return None

    def _ensure_extra_cpu_threads(self) -> None:
        from . import preprocess as services_module
        existing = {int(t.name.rsplit("-", 1)[-1]): t for t in self._extra_cpu_threads if t.is_alive()}
        for index in range(1, self.exclusive_max_projects):
            if index not in existing:
                thread = services_module.threading.Thread(target=self._cpu_loop, args=(index,), name=f"local-ai-preprocessor-cpu-{index}", daemon=True)
                existing[index] = thread
                thread.start()
        self._extra_cpu_threads = list(existing.values())

    def ensure_running(self) -> bool:
        from . import preprocess as services_module
        if not self.enabled or self._stop.is_set():
            return False
        if self._cpu_thread is None or not self._cpu_thread.is_alive():
            self._cpu_thread = services_module.threading.Thread(target=self._cpu_loop, name="local-ai-preprocessor-cpu", daemon=True)
            self._cpu_thread.start()
        self._ensure_extra_cpu_threads()
        if self._gpu_thread is None or not self._gpu_thread.is_alive():
            self._gpu_thread = services_module.threading.Thread(target=self._gpu_loop, name="local-ai-preprocessor-gpu", daemon=True)
            self._gpu_thread.start()
        if self.cfg.get("fs_watcher_enabled", True) is True and (self._fs_watcher_thread is None or not self._fs_watcher_thread.is_alive()):
            self._fs_watcher_thread = services_module.threading.Thread(target=self._fs_watcher_loop, name="local-ai-fs-watcher", daemon=True)
            self._fs_watcher_thread.start()
            with self._stats_lock:
                self._stats["watcher_restarts"] += 1
        return True

    def request_shutdown(self) -> None:
        """Wake workers early. Only close may release checkpoint resources."""
        self._stop.set()
        self._wake_all()

    def close(self, timeout: float = 5.0) -> bool:
        from . import preprocess as services_module
        if getattr(self, "_close_complete", False):
            return True
        deadline = time.monotonic() + max(0.0, float(timeout))
        self.request_shutdown()
        for t in (self._cpu_thread, self._gpu_thread, self._fs_watcher_thread, *self._extra_cpu_threads):
            if t and t.is_alive() and services_module.threading.current_thread() is not t:
                t.join(timeout=max(0.0, deadline - time.monotonic()))
        workers = (self._cpu_thread, self._gpu_thread, self._fs_watcher_thread, *self._extra_cpu_threads)
        with self._step_locks_guard:
            locked_steps = any(lock.locked() for lock in self._step_locks.values())
            clean = (not any(t and t.is_alive() for t in workers) and not locked_steps
                     and not self._unconfirmed_writes and not self._startup_repair_unconfirmed)
        if not clean:
            services_module.logger.warning(
                "Preprocessing shutdown incomplete: workers=%s locked=%s pending_writes=%s repair_pending=%s",
                [t.name for t in workers if t and t.is_alive()],
                locked_steps, bool(self._unconfirmed_writes), bool(self._startup_repair_unconfirmed),
            )
            # Workers may still need the write actor and pools to finish their
            # checkpoint. Leave them available for a subsequent close attempt.
            return False
        if not getattr(self, "_close_checkpoint_committed", False):
            try:
                # Only release checkpoints after every worker has stopped.
                # A crash leaves running rows for startup's conservative fence.
                self._write_retry(lambda con: con.execute(
                    "UPDATE projects SET status='queued' WHERE status='running' AND paused=0"
                ), actor_priority=0)
                self._close_checkpoint_committed = True
            except (services_module.sqlite3.Error, OSError, RuntimeError) as exc:
                services_module.logger.warning("Preprocessing shutdown checkpoint unavailable (%s)", type(exc).__name__)
                return False
        self._cpu_pool.shutdown(wait=False, cancel_futures=True)
        exclusive_pool = getattr(self, "_exclusive_cpu_pool", None)
        if exclusive_pool is not None and exclusive_pool is not self._cpu_pool:
            exclusive_pool.shutdown(wait=False, cancel_futures=True)
        actor = getattr(self, "_write_actor", None)
        if actor is not None:
            actor.stop(timeout=max(0.0, deadline - time.monotonic()))
            if actor.is_alive:
                return False
        self._close_complete = True
        return True
