from __future__ import annotations

from typing import Any




_LIGHT_STATUS_REFRESH_WAIT_SECONDS = 0.05

_PREPROCESS_LIVE_COUNTERS = frozenset({
    "steps", "gpu_card_steps", "yields", "errors", "file_card_hits", "file_card_generations",
    "module_generations", "module_failures", "project_generations", "deterministic_card_hits",
    "deterministic_module_hits", "deterministic_project_hits", "deterministic_hot_query_hits",
    "rag_steps", "rag_embedded_chunks", "rag_reused_chunks", "hot_queries", "major_invalidations",
    "code_index_files", "deterministic_files", "external_indexes", "external_index_failures",
    "project_step_contention", "watcher_restarts", "watcher_errors", "lost_error_count",
    "db_maintenance_runs",
})


def _mark_stale_activity(snapshot: dict[str, Any]) -> None:
    """Keep last-known counts available without presenting them as current work."""
    from .agent_diagnostics import mark_stale_gpu_admission

    mark_stale_gpu_admission(snapshot)
    snapshot_incomplete = (
        snapshot.get("snapshot_stale")
        or snapshot.get("success") is False
        or snapshot.get("complete") is False
        or snapshot.get("status_read_complete") is False
        or snapshot.get("status_available") is False
        or snapshot.get("incomplete") is True
        or snapshot.get("degraded") is True
        or snapshot.get("outcome_unknown") is True
    )
    dependencies = snapshot.get("dependency_status", {})
    for field, probe in (("preprocessing", "preprocessing.status"), ("observability", "telemetry.summary"), ("token_saving", "telemetry.summary"),
                         ("scheduler", "scheduler"),
                         ("background_gpu", "background_gpu")):
        source = snapshot.get(field)
        if not isinstance(source, dict) or not source:
            continue
        diagnostic = dependencies.get(probe, {})
        if (snapshot_incomplete or diagnostic.get("degraded") or diagnostic.get("stale")
                or source.get("degraded") or source.get("success") is False):
            # Cached responses may share nested dictionaries with the live probes.
            snapshot[field] = {**source, "stale": True}

    preprocessing = snapshot.get("preprocessing")
    full_probe = dependencies.get("preprocessing", {})
    if isinstance(preprocessing, dict) and preprocessing and (
            preprocessing.get("stale") is True or snapshot.get("hub_online") is False
            or full_probe.get("degraded") is True or full_probe.get("stale") is True):
        # Keep last-known progress and counters; current admission is unknown.
        snapshot["preprocessing"] = {**preprocessing, "stale": True, **{
            field: None for field in ("scheduler_background_allowed", "cpu_background_allowed")
            if field in preprocessing
        }}

    background = snapshot.get("background_gpu")
    if isinstance(background, dict) and background and (
            background.get("stale") is True or snapshot.get("hub_online") is False):
        # The configured model/route preferences and historical diagnostics
        # remain useful, but old readiness is not current worker residency.
        def stale_route(value: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
            return {**value, "stale": True, "status_available": False,
                    **{field: None for field in fields if field in value}}

        result = stale_route(background, ("ready", "server_online", "lease", "lease_mode", "active"))
        if "models" in result:
            result.update(models=[], models_available=False)
        for field, live_fields in (
                ("preprocessing_accelerator", ("qualified", "device")),
                ("cpu_fallback", ("route_available", "server_online", "capacity_reserved"))):
            value = result.get(field)
            if isinstance(value, dict):
                result[field] = stale_route(value, live_fields)
        snapshot["background_gpu"] = result

    embeddings = snapshot.get("embeddings")
    diagnostic = dependencies.get("embeddings", {})
    if isinstance(embeddings, dict) and embeddings and (
            snapshot_incomplete or snapshot.get("hub_online") is False
            or diagnostic.get("degraded") is True or diagnostic.get("stale") is True
            or embeddings.get("stale") is True or embeddings.get("degraded") is True):
        # Keep last-known configuration/counters, but a stale observation
        # cannot establish the currently resident model or active route.
        def stale_embedding(value: dict[str, Any]) -> dict[str, Any]:
            return {**value, "stale": True, "status_available": False,
                    "loaded": None, "active_backend": None, "active_device": None}

        result = stale_embedding(embeddings)
        for field in ("managed_embedding_route", "active_embedding_route"):
            if field in result:
                result[field] = None
        structural = result.get("structural_e5")
        if isinstance(structural, dict):
            result["structural_e5"] = {**stale_embedding(structural), "selected": None}
        snapshot["embeddings"] = result


def _observed_preprocessing_permission(value: Any, field: str) -> bool | None:
    observed = value.get(field) if isinstance(value, dict) else None
    return observed if type(observed) is bool else None


def _preprocessing_live_counters(value: Any) -> dict[str, Any] | None:
    if (not isinstance(value, dict) or value.get("scope") != "process_local_since_hub_start"
            or not isinstance(value.get("counters"), dict)):
        return None
    sampled = value.get("sampled_at")
    if type(sampled) not in (int, float) or not 0 < sampled < float("inf"):
        sampled = None
    counters = {
        key: value["counters"][key] for key in _PREPROCESS_LIVE_COUNTERS
        if key in value["counters"] and type(value["counters"][key]) is int and value["counters"][key] >= 0
    } if sampled is not None else {}
    return {"scope": "process_local_since_hub_start", "sampled_at": sampled, "counters": counters}


def _status_capability_projections(owner: Any, *, light: bool) -> tuple[dict, dict, str]:
    from copy import deepcopy
    from datetime import datetime
    from time import time
    from .model_capability_matrix import (
        capability_evidence_path, load_capability_evidence, load_capability_projections,
        read_capability_evidence_bytes,
    )

    config = owner.config
    # These are derived projections, not inputs to their own resolution. Avoid
    # copying and comparing them on every status poll.
    projection_config = {key: value for key, value in config.items()
                         if key not in {"_execution_manifest", "_assist_manifest"}}
    configured = config.get("_execution_manifest")
    path = capability_evidence_path(config)
    if light and path is None and isinstance(configured, dict):
        assist = config.get("_assist_manifest")
        return configured, assist if isinstance(assist, dict) else {}, "loaded_snapshot"

    from hashlib import sha256
    from .model_file_identity import model_file_stat_identity
    cacheable = True
    content = None
    stamp = None
    if path is None:
        stamp = (None, None)
    else:
        identity = None
        observed_missing = False
        try:
            identity = model_file_stat_identity(path)
        except FileNotFoundError:
            observed_missing = True
        except OSError:
            # Without reliable change identity, parse but never cache.
            cacheable = False
        try:
            content = read_capability_evidence_bytes(path)
        except FileNotFoundError:
            if observed_missing:
                stamp = (str(path), "missing")
            else:
                cacheable = False
        except (OSError, ValueError):
            cacheable = False
        else:
            if identity is None:
                cacheable = False
            else:
                try:
                    after = model_file_stat_identity(path)
                except FileNotFoundError:
                    content = None
                    cacheable = False
                except OSError:
                    cacheable = False
                else:
                    if identity != after:
                        content = None
                        cacheable = False
                    else:
                        # NTFS ChangeTime can stay unchanged on rapid same-size
                        # writes. Hash the exact bytes that the parser will use.
                        stamp = (str(path), identity, sha256(content).digest())
    cached = getattr(owner, "_status_capability_projections_cache", None)
    now = time()
    if (cacheable and cached is not None and cached[0] == stamp and cached[1] == projection_config
            and cached[4] <= now < cached[5]):
        return cached[2], cached[3], "loaded_snapshot"

    evidence = load_capability_evidence(config, captured_bytes=content)
    manifest, assist = load_capability_projections(config, evidence=evidence)
    # A record may expire without a file change. Never reuse past its deadline.
    expires = float("inf")
    for records in evidence.values():
        if not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, dict):
                continue
            for key in ("valid_until", "expires_at"):
                value = record.get(key)
                if not isinstance(value, str):
                    continue
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    if parsed.tzinfo is not None and parsed.timestamp() > now:
                        expires = min(expires, parsed.timestamp())
                except (ValueError, OverflowError, OSError):
                    continue
    # Status polling reuses evidence until its file or configuration changes.
    # Full status shares the same evidence snapshot until it changes or expires.
    try:
        config_snapshot = deepcopy(projection_config)
    except (TypeError, ValueError, RecursionError):
        return manifest, assist, "refreshed"
    if cacheable:
        owner._status_capability_projections_cache = (stamp, config_snapshot, manifest, assist, now, expires)
    return manifest, assist, "refreshed"


LocalAIApp = None


class AppStatusMixin:
    def _embedding_runtime_status(self) -> dict[str, Any]:
        services = getattr(self, "services", None)
        if (getattr(services, "_embedding_route_lock", None) is not None
                and callable(getattr(type(services), "embedding_route_status", None))):
            return services.embedding_route_status()
        embeddings = getattr(self, "embeddings", None)
        return embeddings.status() if embeddings is not None else {}

    def _decision_artifact_status(self) -> dict[str, Any]:
        from .decision_artifacts import decision_artifact_status

        config = getattr(self, "config", {})
        server = config.get("server", {}) if isinstance(config, dict) else {}
        state_dir = server.get("state_dir") if isinstance(server, dict) else None
        if not isinstance(state_dir, str) or not state_dir:
            return {"status": "unavailable", "error_type": "not_configured"}
        try:
            return decision_artifact_status(state_dir)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return {"status": "unavailable", "error_type": type(exc).__name__}

    def _model_training_pipeline_status(self) -> dict[str, Any]:
        """Expose aggregate durable state without implying jobs or capture are active."""
        capture = getattr(self, "config", {}).get("training_capture", {})
        capture = capture if isinstance(capture, dict) else {}
        teacher = capture.get("teacher", {})
        teacher = teacher if isinstance(teacher, dict) else {}
        personal_roots = capture.get("personal_roots", [])
        personal_code_roots = capture.get("personal_code_roots", [])
        capture_configuration = {
            "enabled": capture.get("enabled") is True,
            "mode": capture.get("mode") if capture.get("mode") in ("metadata", "personal") else "metadata",
            "personal_root_count": len(personal_roots) if isinstance(personal_roots, list) else 0,
            "personal_code_root_count": len(personal_code_roots) if isinstance(personal_code_roots, list) else 0,
        }
        by_task = teacher.get("by_task")
        if teacher.get("enabled") is not True:
            teacher_route = {"status": "disabled", "tasks": []}
        elif isinstance(by_task, dict) and by_task:
            teacher_route = {"status": "configured", "tasks": sorted(by_task)}
        elif all(isinstance(teacher.get(key), str) and teacher[key].strip()
                 for key in ("model", "revision")):
            teacher_route = {"status": "configured", "tasks": ["global"]}
        else:
            teacher_route = {"status": "missing", "tasks": []}
        store = getattr(self, "model_pipeline", None)
        if store is None:
            error_type = getattr(self, "_model_pipeline_store_error", None)
            return {
                "storage_status": "unavailable",
                "error_type": error_type if isinstance(error_type, str) else "not_initialized",
                "teacher_route": teacher_route,
            }
        try:
            summary = store.summary()
        except Exception as exc:
            return {"storage_status": "unavailable", "error_type": type(exc).__name__,
                    "teacher_route": teacher_route}
        if (not isinstance(summary, dict) or type(summary.get("example_count")) is not int
                or summary["example_count"] < 0 or not isinstance(summary.get("by_stage"), dict)
                or not isinstance(summary.get("by_task_type"), dict)
                or type(summary.get("training_job_count")) is not int
                or summary["training_job_count"] < 0
                or not isinstance(summary.get("training_jobs_by_status"), dict)):
            return {"storage_status": "unavailable", "error_type": "invalid_summary",
                    "teacher_route": teacher_route}
        from .pipeline_readiness import role_review_counts

        try:
            roles = role_review_counts(store.path)
            review = {"status": "available", "roles": roles, "qualification": "not_assessed"}
        except Exception as exc:
            review = {"status": "unavailable", "error_type": type(exc).__name__}
        return {"storage_status": "available", **summary, "role_review": review,
                "teacher_route": teacher_route, "capture_configuration": capture_configuration}

    def _agent_state_summary(self) -> dict[str, Any]:
        state = getattr(self, "agent_state", None)
        if state is None:
            return {"enabled": None, "status": "unavailable"}
        if not state.enabled:
            return {"enabled": False}

        def count(store: Any, method: str, *args: Any, **kwargs: Any) -> int | None:
            if store is None:
                return None
            try:
                value = getattr(store, method)(*args, **kwargs)
            except Exception:
                # A failed optional status probe cannot establish a zero count.
                return None
            return value if type(value) is int and value >= 0 else None

        tasks = getattr(self, "agent_tasks", None)
        counts = {
            "active_tasks_count": count(tasks, "count", TaskStatus.ACTIVE, include_stale=False),
            "tasks_count": count(tasks, "count", include_stale=False),
            "incidents_count": count(getattr(self, "agent_incidents", None), "summary_count"),
            "candidates_count": count(getattr(self, "agent_learning", None), "candidate_count"),
            "memory_records_count": count(getattr(self, "agent_memory", None), "count"),
        }
        return {
            "enabled": True,
            "status": "degraded" if any(value is None for value in counts.values()) else "healthy",
            **counts,
            "retention_days": int(self.config.get("agent_state", {}).get("retention_days", 30)),
        }

    def realtime_status(self, *, light: bool = False, scope: str = "process", health_only: bool = False) -> dict[str, Any]:
        from .trace_references import filter_recent_http_trace_refs

        return filter_recent_http_trace_refs(
            self._realtime_status(light=light, scope=scope, health_only=health_only), getattr(self, "debug_traces", None),
        )

    def _realtime_status(self, *, light: bool = False, scope: str = "process", health_only: bool = False) -> dict[str, Any]:
        if health_only and not light:
            raise ValueError("health_only requires light status")
        if type(scope) is not str or scope not in {"process", "window"}:
            raise ValueError("scope must be 'process' or 'window'")
        import hashlib
        from copy import deepcopy
        now = time.monotonic()
        scope_config = {"security": deepcopy(self.config.get("security", {}))}
        scope_identity = hashlib.sha256(repr(scope_config["security"]).encode("utf-8")).hexdigest()
        projection = "health" if health_only else "light" if light else "full"
        cache_key = f"{projection}:{scope}:{scope_identity}"
        probe_scope = f"{scope}:{scope_identity}"
        cache_ttl = 5.0 if light else 1.5

        def dependency_key(key: str) -> str:
            if key == "preprocessing.stats":
                # These readers are process-local but light/full and restricted
                # projections have different shapes and disclosure authority.
                projection = "light" if light else "full"
                return f"live:{projection}:{scope_identity}:{key}"
            return _status_probe_key("live", probe_scope if key == "preprocessing.status" else scope, key)

        def cached_snapshot(cached: tuple[float, dict[str, Any]], now: float, *, stale: bool = False) -> dict[str, Any]:
            result = dict(cached[1])
            result["snapshot_cached"] = True
            result["status_age_ms"] = max(0, int((now - cached[0]) * 1000))
            if stale:
                result["snapshot_stale"] = True
                hub_online = result.get("hub_online") is True
                result["success"] = hub_online
                result["status_code"] = 200 if hub_online else 503
                result["terminal"] = False
                result["retryable"] = True
                result["error"] = "status snapshot is stale"
                result["retry_after_seconds"] = 0.1
                _mark_stale_activity(result)
            return result

        def dependency_timeout(key: str) -> float:
            timeout = _status_dependency_timeout_seconds(key)
            if light and key == "vram_balancer":
                return min(timeout, 0.5)
            return timeout

        with self._live_status_lock:
            cached = self._live_status_cache.get(cache_key)
            now = time.monotonic()
        if cached and now - cached[0] < cache_ttl:
            return cached_snapshot(cached, now)
        cache_lock = ExitStack()
        with self._live_status_lock:
            refresh_locks = getattr(self, "_live_status_refresh_locks", None)
            if refresh_locks is None:
                refresh_locks = self._live_status_refresh_locks = {}
            refresh_lock = refresh_locks.setdefault(cache_key, threading.Lock())
        if not refresh_lock.acquire(blocking=False):
            # Light polling can briefly coalesce with an existing refresh. Never
            # start duplicate work or wait indefinitely for a slow dependency.
            if light and refresh_lock.acquire(timeout=_LIGHT_STATUS_REFRESH_WAIT_SECONDS):
                refresh_lock.release()
            with self._live_status_lock:
                cached = self._live_status_cache.get(cache_key)
                now = time.monotonic()
            if cached:
                # The producer may have published a new snapshot before releasing
                # its refresh lock. Classify the snapshot actually returned.
                return cached_snapshot(cached, now, stale=now - cached[0] >= cache_ttl)
            return self._snapshot_warming(scope)
        cache_lock.callback(refresh_lock.release)

        with cache_lock:
            now = time.monotonic()
            with self._live_status_lock:
                cached = self._live_status_cache.get(cache_key)
            if cached and now - cached[0] < cache_ttl:
                return cached_snapshot(cached, now)
            dependency_status: dict[str, dict[str, Any]] = {}

            pending_dependencies: dict[str, tuple[dict[str, Any], Any, dict[str, Any], float]] = {}

            def schedule(key: str, callback, fallback):
                diagnostic: dict[str, Any] = {}
                timeout_seconds = dependency_timeout(key)
                dep_deadline = time.monotonic() + timeout_seconds
                handle = _schedule_status_dependency(
                    callback,
                    fallback,
                    key=dependency_key(key),
                    completed_cache=getattr(self, "_status_metadata_cache", None),
                    lock=self._status_dependency_lock,
                    inflight=self._status_dependency_inflight,
                    slots=self._status_dependency_slots,
                    executor=self._status_dependency_executor,
                    deadline=dep_deadline,
                    diagnostic=diagnostic,
                )
                pending_dependencies[key] = (handle, fallback, diagnostic, dep_deadline)

            def read(key: str, callback, fallback):
                diagnostic: dict[str, Any] = {}
                timeout_seconds = dependency_timeout(key)
                dep_deadline = time.monotonic() + timeout_seconds
                pending = pending_dependencies.pop(key, None)
                if pending is None:
                    value, healthy = _status_dependency(
                        callback,
                        fallback,
                        key=dependency_key(key),
                        completed_cache=getattr(self, "_status_metadata_cache", None),
                        lock=self._status_dependency_lock,
                        inflight=self._status_dependency_inflight,
                        slots=self._status_dependency_slots,
                        executor=self._status_dependency_executor,
                        deadline=dep_deadline,
                        diagnostic=diagnostic,
                    )
                else:
                    handle, fallback, diagnostic, dep_deadline = pending
                    value, healthy = _resolve_status_dependency(
                        handle, deadline=dep_deadline, diagnostic=diagnostic
                    )
                dependency_status[key] = {
                    "degraded": not healthy,
                    "deadline_ms": int(timeout_seconds * 1000),
                    **diagnostic,
                }
                return value, healthy

            runtime = getattr(self, "runtime", None)
            model_policy = getattr(getattr(self, "services", None), "model_policy", None)
            vram_balancer_obj = getattr(self, "vram_balancer", None)
            benchmark_obj = getattr(self, "benchmark_runner", None)
            from .preprocess_project_page import has_repository_scope
            scoped_preprocessing = has_repository_scope(scope_config)
            # Light polling uses only the existing process-local counters,
            # never full SQLite summary counts that it does not display.
            if health_only:
                prep_stats_reader = lambda: {}
            elif light:
                live_counters_reader = getattr(self.preprocessor, "live_counters", None)
                prep_stats_reader = live_counters_reader if callable(live_counters_reader) else lambda: {}
            else:
                prep_stats_reader = self.preprocessor.stats
            # The live endpoint is polled by the native desktop and MCP clients. Start
            # its health-critical probes together so one slow store cannot make
            # the whole snapshot stale before runtime readiness is reported.
            if scoped_preprocessing:
                prep_stats_reader = lambda: {}

            def public_preprocessing_status():
                from .preprocess_project_page import bounded_live_preprocessing_status
                status, result = bounded_live_preprocessing_status(
                    self.preprocessor, scope_config, deadline=time.monotonic() + 1.0,
                )
                if status != 200 or result.get("success") is not True:
                    raise RuntimeError(result.get("error_code", "inventory_unavailable"))
                return result

            core_probes = [
                ("headless", self._headless_status, {}),
                ("scheduler", self.scheduler.status, {}),
            ]
            if not health_only:
                core_probes.extend([
                    ("preprocessing.stats", prep_stats_reader, {}),
                    ("preprocessing.status", public_preprocessing_status, {"success": False, "projects": []}),
                ])
            recovery_obj = getattr(self, "recovery", None)
            if recovery_obj is not None:
                core_probes.append(("recovery", lambda: recovery_obj.status(limit=8), {}))
            background_status = getattr(self.background_gpu, "live_status", None)
            if not callable(background_status):
                background_status = self.background_gpu.status
            optional_probes = [
                ("telemetry.summary", lambda: self.telemetry.realtime_summary(scope=scope, light=light), {}),
                ("accelerators", lambda: accelerator_status(self.config), _accelerator_status_fallback(self.config)),
                ("background_gpu", background_status, {}),
                ("model_execution", model_policy.summary if model_policy else lambda: {}, {}),
                ("vram_balancer", (lambda: vram_balancer_obj.status(force=False)) if vram_balancer_obj else lambda: {}, {}),
                ("benchmark", benchmark_obj.get_latest_summary if benchmark_obj else lambda: {"available": False}, {"available": False}),
                ("debug_traces", self.debug_traces.stats, {}),
            ]
            if runtime is not None:
                core_probes.extend([
                    ("runtime.online", runtime.is_online, None),
                    ("ollama_profile", runtime.managed_profile_status, {}),
                ])
            for key, callback, fallback in core_probes:
                schedule(key, callback, fallback)

            headless, headless_healthy = read("headless", self._headless_status, {})
            ollama = headless.get("ollama_online") if headless.get("supervisor") else None
            runtime_healthy = True
            profile_healthy = True
            # The supervisor status file is asynchronous and can lag behind a
            # live endpoint during restart/recovery. Prefer the runtime probe
            # for the public live/doctor status so stale supervisor state does
            # not report a healthy Ollama process as offline.
            if runtime is not None:
                ollama, runtime_healthy = read("runtime.online", runtime.is_online, None)
                ollama = bool(ollama) if runtime_healthy else None
                if isinstance(headless, dict) and headless.get("supervisor"):
                    headless = dict(headless)
                    headless["ollama_online"] = ollama
                ollama_profile, profile_healthy = read("ollama_profile", runtime.managed_profile_status, {})
            else:
                ollama_profile = {}
            ollama_status = _online_probe_status(ollama, runtime_healthy)
            scheduler, scheduler_healthy = read("scheduler", self.scheduler.status, {})
            if health_only:
                prep_stats, prep_stats_healthy = {}, True
                prep_status, prep_status_healthy = {}, True
            else:
                prep_stats, prep_stats_healthy = read("preprocessing.stats", prep_stats_reader, {})
                prep_status, prep_status_healthy = read("preprocessing.status", public_preprocessing_status, {"success": False, "projects": []})
            prep_live_counters = _preprocessing_live_counters(prep_stats) if light and not scoped_preprocessing else None
            # Keep optional reporting probes off the scarce worker slots until
            # runtime, scheduler, and preprocessing readiness have resolved.
            for key, callback, fallback in optional_probes:
                schedule(key, callback, fallback)
            projects = []
            for item in prep_status.get("projects", []) if isinstance(prep_status, dict) else []:
                root = str(item.get("root", ""))
                proj_name = item.get("project") or Path(root).name or root
                if light:
                    row = {
                        "root": root,
                        "project": proj_name,
                    }
                    # The native desktop polls this compact projection. Keep its
                    # progress and worktree identity fields, but not arbitrary
                    # project stats or lists of paths, in the frequent response.
                    for key in (
                        "status", "phase", "overall_progress_pct", "status_read_complete",
                        "filesystem_identity_state", "recorded_status", "recorded_phase",
                        "recorded_overall_progress_pct", "recorded_phase_progress_pct", "recorded_phase_progress_counts",
                        "git_common_dir", "is_worktree", "root_available", "paused", "waiting",
                        "error_class", "error_code", "error_age_seconds", "recovery_action", "waiting_reason", "active_detail",
                        "preprocessing_route_error",
                        "phase_index", "total_phases", "phase_progress_pct", "phase_progress_measured", "phase_progress_counts",
                        "speed_str", "eta_str", "progress_age_seconds", "last_complete_at",
                        "step_activity", "updated_at", "next_check_at", "next_check_in_seconds",
                        "retry_after", "retry_in_seconds",
                        "files", "hashed_files", "code_index_files", "rag_files",
                        "rag_indexed_files", "rag_chunked_files", "rag_chunks", "file_cards",
                        "rag_read_uncertain_files", "rag_coverage_state", "rag_active_profile", "rag_route_epoch", "rag_route_request",
                        "pending_file_card_enrichment", "failed_file_card_enrichment",
                        "unknown_file_card_enrichment", "terminal_file_card_enrichment",
                        "file_card_failure_reasons",
                        "lexical_files", "deterministic_files", "module_cards", "project_cards",
                        "content_state", "content_ready", "content_coverage",
                    ):
                        if key in item:
                            row[key] = item[key]
                    projects.append(row)
                else:
                    row = dict(item)
                    row["project"] = proj_name
                    projects.append(row)
            from .features import FeatureSet
            from .execution_admission import capability_snapshot
            manifest, assist, capability_source = _status_capability_projections(self, light=light)
            fs = FeatureSet.from_config({**self.config, "_assist_manifest": assist}, execution_manifest=manifest)
            observability, telemetry_healthy = read("telemetry.summary", lambda: self.telemetry.realtime_summary(scope=scope, light=light), {})
            accelerators, accelerator_healthy = read("accelerators", lambda: accelerator_status(self.config), _accelerator_status_fallback(self.config))
            background_gpu, background_gpu_healthy = read("background_gpu", background_status, {})
            model_execution, model_execution_healthy = read("model_execution", model_policy.summary if model_policy else lambda: {}, {})
            from .model_lifecycle import lifecycle_status
            model_execution = {**model_execution, "lifecycle": lifecycle_status()}
            vram_balancer, vram_balancer_healthy = read("vram_balancer", (lambda: vram_balancer_obj.status(force=False)) if vram_balancer_obj else lambda: {}, {})
            benchmark, benchmark_healthy = read("benchmark", benchmark_obj.get_latest_summary if benchmark_obj else lambda: {"available": False}, {"available": False})
            debug_traces, traces_healthy = read("debug_traces", self.debug_traces.stats, {})
            external_tools = getattr(self, "external_tools", None)
            code_intelligence, _ = read("code_intelligence", external_tools.status if external_tools else lambda: {}, {})
            agent_state, _ = read("agent_state", self._agent_state_summary, {"enabled": None, "status": "unavailable"})
            breakers_obj = getattr(getattr(self, "services", None), "breakers", None)
            circuit_breakers, _ = read("circuit_breakers", breakers_obj.status if breakers_obj else lambda: {}, {})
            recovery_obj = getattr(self, "recovery", None)
            recovery, _ = read("recovery", (lambda: recovery_obj.status(limit=8)) if recovery_obj else lambda: {}, {})
            if isinstance(recovery, dict) and (recovery.get("journal_available") is False
                    or recovery.get("status_available") is False):
                diagnostic = dependency_status.setdefault("recovery", {"deadline_ms": int(_status_dependency_timeout_seconds("recovery") * 1000)})
                diagnostic["degraded"] = True
                diagnostic["reason"] = (
                    "request journal completion write failed"
                    if recovery.get("journal_unavailable_code") == "completion_write_failed"
                    else str(recovery.get("journal_unavailable_reason") or (
                        "request journal is unavailable" if recovery.get("journal_available") is False
                        else "request journal status is unavailable"))
                )
                diagnostic["reason_code"] = recovery.get("journal_unavailable_code")
            embeddings, _ = read("embeddings", self._embedding_runtime_status, {})
            async_jobs_obj = getattr(self, "async_jobs", None)
            async_jobs, _ = read("async_jobs", async_jobs_obj.stats if async_jobs_obj else lambda: {}, {})
            work_orch_obj = getattr(self, "work_orchestrator", None)
            work_orchestrator, _ = read("work_orchestrator", work_orch_obj.stats if work_orch_obj else lambda: {}, {})
            tuner_obj = getattr(self, "tuner", None)
            autotune, _ = read("autotune", tuner_obj.stats if tuner_obj else lambda: {}, {})
            learner_obj = getattr(self, "learner", None)
            learning, _ = read("learning", learner_obj.stats if learner_obj else lambda: {}, {})
            evidence_obj = getattr(self, "evidence", None)
            evidence_store, _ = read("evidence_store", evidence_obj.stats if evidence_obj else lambda: {}, {})
            router_obj = getattr(self, "token_router", None)
            lossless_router, _ = read("lossless_router", router_obj.stats if router_obj else lambda: {}, {})
            runtime_stats = {}
            for key, callback in (() if light else (
                ("generation_cache", self.services.generation_cache.stats),
                ("semantic_cache", self.services.semantic_cache.stats),
                ("repo_cache", self.services.repo_cache.stats),
                ("repo_state", self.repo_state.stats),
                ("repo_snapshots", self.repo_tools.snapshot_stats),
                ("commands", self.commands.stats),
                ("pipeline", self.pipeline.stats),
                ("tool_agent", self.tool_agent.stats),
            )):
                runtime_stats[key], _ = read(f"runtime_stats.{key}", callback, {})
            if not light and self.deterministic is not None:
                runtime_stats["deterministic"], _ = read("runtime_stats.deterministic", self.deterministic.status, {})
            if not light and self.code_index is not None:
                runtime_stats["code_index"], _ = read("runtime_stats.code_index", self.code_index.status, {})
            core_degraded = any(
                _status_probe_affects_core_health(name, healthy=not item["degraded"])
                for name, item in dependency_status.items()
            )
            # This is the base Ollama server setting, not a loaded native
            # model's KV format or a physical runtime measurement.
            ollama_config = self.config.get("ollama", {})
            configured_kv = ollama_config.get("kv_cache_type", "q4_0") if isinstance(ollama_config, dict) else None
            if configured_kv not in ("q4_0", "q8_0", "f16"):
                configured_kv = None
            result = {
                "success": not core_degraded, "hub_online": True, "version": __version__,
                "snapshot_cached": False, "snapshot_stale": False, "status_age_ms": 0, "degraded": core_degraded,
                **({"health_only": True} if health_only else {}),
                "dependency_status": dependency_status,
                "uptime_seconds": max(0, int(time.time() - self.started_at)),
                "features": {
                    "status": fs.status,
                    "repo": fs.repo,
                    "tasks": fs.task_tool_available,
                    "text_model_tasks": fs.tasks,
                    "rag": fs.rag,
                    "commands": fs.commands,
                    "coord": fs.coord,
                    "artifacts": fs.artifacts,
                    "code_intelligence": fs.code_intelligence,
                    "preprocessing": fs.preprocessing,
                    "subagents": fs.subagents,
                    "agent_os": fs.agent_os,
                    "work_orchestrator": fs.work_orchestrator,
                    "laya": fs.laya,
                },
                "models": dict(self.config.get("models", {})),
                "hardware": dict(self.config.get("_hardware", {})),
                "hardware_profile": fs.hardware_profile,
                "capabilities": fs.capability_status(),
                "execution_capabilities": capability_snapshot(self.config, manifest),
                "capability_generation": fs.capability_generation,
                "capability_evidence_source": capability_source,
                "accelerators": accelerators,
                "code_intelligence": code_intelligence,
                "runtime_profile": {
                    "tiered_models": self.config.get("models", {}).get("heavy_code") != self.config.get("models", {}).get("fast_code"),
                    "max_loaded_models": int(self.config.get("scheduler", {}).get("max_loaded_models", 1)),
                    "max_parallel": int(self.config.get("scheduler", {}).get("max_parallel", 1)),
                    "execution": model_execution,
                    "flash_attention": bool(self.config.get("ollama", {}).get("flash_attention", True)),
                    "kv_cache_type_configured": configured_kv,
                    "kv_cache_type_configured_backend": "ollama",
                    "kv_cache_type_runtime_verified": False,
                },
                "ollama_online": ollama, "ollama_status": ollama_status, "scheduler": scheduler,
                "gpu_admission_state": scheduler.get("gpu_admission_state", "unknown")
                if isinstance(scheduler, dict) else "unknown",
                "vram_pressure": vram_balancer.get("pressure_level", "unknown")
                if isinstance(vram_balancer, dict) else "unknown",
                "headless": headless,
                "background_gpu": background_gpu,
                "ollama_profile": ollama_profile,
                "model_execution": model_execution,
                "vram_balancer": vram_balancer,
                "benchmark": benchmark,
                "debug_traces": debug_traces,
                "training_capture": self.training_collector.get_stats() if getattr(self, "training_collector", None) else {"enabled": False},
                "model_training_pipeline": self._model_training_pipeline_status(),
                "decision_artifacts": self._decision_artifact_status(),
                "laya": dict(self.config.get("laya", {})),
                "laya_runtime": self.laya_lifecycle.status if getattr(self, "laya_lifecycle", None) else {
                    "available": False,
                    "model_configuration": "unconfigured",
                    "missing_configuration_fields": ["checkpoint_path", "revision", "expected_sha256"],
                    "provider_close_configured": False,
                    "idle_unload_seconds": self.config.get("laya", {}).get("idle_unload_seconds", DEFAULT_IDLE_UNLOAD_SECONDS),
                    "inflight": 0,
                    "loading": False,
                    "closing": False,
                    "shutdown": False,
                    "unload_count": 0,
                    "last_close_error": None,
                    "runtime_verification": "NOT_VERIFIED",
                    "device_policy": "unavailable",
                    "loaded_device_class": None,
                    "device_fallback": None,
                },
                "observability": observability,
                "preprocessing": {"inventory_included": False, "scope_complete": False} if health_only else {
                    **({
                        "success": bool(prep_status.get("success", True)),
                        "enabled": bool(prep_status.get("enabled", True)),
                        "max_preprocessing_projects": prep_status.get("max_preprocessing_projects"),
                        **{key: prep_status[key] for key in (
                            "phases", "status_counts", "snapshot_at", "activity_snapshot", "queue_summary",
                            "storage_maintenance", "scope_complete", "status_read_complete", "registered_content_summary",
                            "preprocessing_route_error",
                        ) if key in prep_status},
                    } if light and isinstance(prep_status, dict) else (prep_status if isinstance(prep_status, dict) else {})),
                    **({} if light else prep_stats),
                    **({"live_counters": prep_live_counters} if prep_live_counters is not None else {}),
                    "projects": projects,
                    "paused": bool(prep_status.get("paused", False)) if isinstance(prep_status, dict) else False,
                    "global_diagnostic": str(prep_status.get("global_diagnostic", "")) if isinstance(prep_status, dict) else "",
                    "scheduler_background_allowed": _observed_preprocessing_permission(prep_status, "scheduler_background_allowed"),
                    "cpu_background_allowed": _observed_preprocessing_permission(prep_status, "cpu_background_allowed"),
                    "query_hit_rate": observability.get("preprocessed_query_hit_rate"),
                },
                "runtime_stats": runtime_stats,
                "circuit_breakers": circuit_breakers,
                "recovery": recovery,
                "embeddings": embeddings,
                "async_jobs": async_jobs,
                "work_orchestrator": work_orchestrator,
                "autotune": autotune,
                "learning": learning,
                "evidence_store": evidence_store,
                "lossless_router": lossless_router,
            }
            _mark_stale_activity(result)
            result["agent_state"] = agent_state
            for key, healthy in (("headless", headless_healthy), ("runtime.online", runtime_healthy), ("ollama_profile", profile_healthy), ("scheduler", scheduler_healthy), ("preprocessing.stats", prep_stats_healthy), ("preprocessing.status", prep_status_healthy), ("telemetry.summary", telemetry_healthy), ("accelerators", accelerator_healthy), ("background_gpu", background_gpu_healthy), ("model_execution", model_execution_healthy), ("vram_balancer", vram_balancer_healthy), ("benchmark", benchmark_healthy), ("debug_traces", traces_healthy)):
                if _status_probe_affects_core_health(key, healthy=healthy):
                    result["success"] = False
            now = time.monotonic()
            with self._live_status_lock:
                self._live_status_cache[cache_key] = (now, result)
            return dict(result)

    def status(self, *, scope: str = "process") -> dict[str, Any]:
        from .trace_references import filter_recent_http_trace_refs

        return filter_recent_http_trace_refs(self._status(scope=scope), getattr(self, "debug_traces", None))

    def _status(self, *, scope: str = "process") -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, float(_STATUS_DEPENDENCY_TIMEOUT_SECONDS))
        scope = str(scope).strip().lower()
        if scope not in {"process", "window"}:
            scope = "process"
        import hashlib
        import os

        # Match the authorization snapshot used for the preprocessing projection
        # and its in-flight read. Keep at most one cached entry per status scope.
        scope_config = {"security": deepcopy(self.config.get("security", {}))}
        scope_identity = hashlib.sha256(repr(scope_config["security"]).encode("utf-8")).hexdigest()

        def cache_for_scope():
            cached = self._status_full_cache.get(scope)
            return cached if cached and cached.get("security_identity") == scope_identity else None

        def dependency_key(key: str) -> str:
            if key == "preprocessing":
                return f"full:{scope_identity}:{key}"
            return _status_probe_key("full", scope, key)

        def dependency(key, callback, fallback, diagnostic=None):
            dependency_deadline = deadline
            if key in {"telemetry.summary", "scheduler", "runtime.online", "ollama_profile", "agent_state", "recovery", "preprocessing"}:
                dependency_deadline = time.monotonic() + _status_dependency_timeout_seconds(key)
            return _status_dependency(
                callback,
                fallback,
                key=dependency_key(key),
                completed_cache=getattr(self, "_status_metadata_cache", None),
                lock=self._status_dependency_lock,
                inflight=self._status_dependency_inflight,
                slots=self._status_dependency_slots,
                executor=self._status_dependency_executor,
                deadline=dependency_deadline,
                diagnostic=diagnostic,
            )

        def cached_snapshot(cached: dict[str, Any], now: float, *, stale: bool = False) -> dict[str, Any]:
            result = deepcopy(cached["data"])
            if "agent_state" in result:
                result["agent_state"], _ = dependency(
                    "agent_state",
                    self._agent_state_summary,
                    {"enabled": None, "status": "unavailable"},
                )
            result["snapshot_cached"] = True
            result["status_age_ms"] = max(0, int((now - cached["time"]) * 1000))
            if stale:
                result["snapshot_stale"] = True
                hub_online = result.get("hub_online") is True
                result["success"] = hub_online
                # Freshness is reported separately; preserve last-known dependency health.
                result["status_code"] = 200 if hub_online else 503
                result["terminal"] = False
                result["retryable"] = True
                result["error"] = "status snapshot is stale"
                result["retry_after_seconds"] = 0.1
                _mark_stale_activity(result)
            return result

        now = time.monotonic()
        cached = cache_for_scope()
        if cached and now - cached["time"] < 2.0:
            return cached_snapshot(cached, now)
        cache_lock = ExitStack()
        if cached:
            if not self._status_full_cache_lock.acquire(blocking=False):
                return cached_snapshot(cached, now, stale=True)
            cache_lock.callback(self._status_full_cache_lock.release)
        else:
            if not self._status_full_cache_lock.acquire(blocking=False):
                return self._snapshot_warming(scope)
            cache_lock.callback(self._status_full_cache_lock.release)

        with cache_lock:
            now = time.monotonic()
            cached = cache_for_scope()
            if cached and now - cached["time"] < 2.0:
                return cached_snapshot(cached, now)
            degraded = False
            dependency_status: dict[str, dict[str, Any]] = {}
            pending_dependencies: dict[str, tuple[dict[str, Any], Any, dict[str, Any], float]] = {}

            def read(key, callback, fallback):
                nonlocal degraded
                probe_started = time.monotonic()
                pending = pending_dependencies.pop(key, None)
                if pending is None:
                    diagnostic: dict[str, Any] = {}
                    value, healthy = dependency(key, callback, fallback, diagnostic)
                else:
                    handle, fallback, diagnostic, dependency_deadline = pending
                    value, healthy = _resolve_status_dependency(
                        handle, deadline=dependency_deadline, diagnostic=diagnostic
                    )
                degraded = degraded or _status_probe_affects_core_health(key, healthy=healthy)
                dependency_status[key] = {
                    "degraded": not healthy,
                    "deadline_ms": int(_status_dependency_timeout_seconds(key) * 1000),
                    "duration_ms": max(0, int((time.monotonic() - probe_started) * 1000)),
                    **diagnostic,
                }
                return value

            # Start the scheduler before the runtime probe so its bounded
            # status work proceeds independently of the runtime's own budget.
            scheduler_diagnostic: dict[str, Any] = {}
            scheduler_deadline = time.monotonic() + _status_dependency_timeout_seconds("scheduler")
            scheduler_handle = _schedule_status_dependency(
                self.scheduler.status,
                {},
                key=_status_probe_key("full", scope, "scheduler"),
                completed_cache=getattr(self, "_status_metadata_cache", None),
                lock=self._status_dependency_lock,
                inflight=self._status_dependency_inflight,
                slots=self._status_dependency_slots,
                executor=self._status_dependency_executor,
                deadline=scheduler_deadline,
                diagnostic=scheduler_diagnostic,
            )
            pending_dependencies["scheduler"] = (
                scheduler_handle, {}, scheduler_diagnostic, scheduler_deadline
            )

            # Resident inventory is independent of the legacy online/version probe:
            # a Basalt or native runner can be loaded while Ollama is offline.
            from .resident_model_projection import resident_model_snapshot, native_backend_summary

            resident_fallback = {
                "loaded_models_available": False,
                "loaded_model_inventory_partial": False,
                "loaded_model_details": [],
            }
            resident_diagnostic: dict[str, Any] = {}
            resident_handle = _schedule_status_dependency(
                lambda: resident_model_snapshot(self.runtime, deadline=deadline),
                resident_fallback,
                key=_status_probe_key("full", scope, "runtime.loaded_model_details"),
                completed_cache=getattr(self, "_status_metadata_cache", None),
                lock=self._status_dependency_lock,
                inflight=self._status_dependency_inflight,
                slots=self._status_dependency_slots,
                executor=self._status_dependency_executor,
                deadline=deadline,
                diagnostic=resident_diagnostic,
            )
            pending_dependencies["runtime.loaded_model_details"] = (
                resident_handle, resident_fallback, resident_diagnostic, deadline
            )

            native_settings = self.config.get("basalt", {})
            native_enabled = isinstance(native_settings, dict) and native_settings.get("enabled") is True
            native_owner = getattr(getattr(self.runtime, "fast", self.runtime), "basalt", None) if native_enabled else None
            native_inventory = native_owner is not None and callable(getattr(self.runtime, "model_listing_inventory", None))

            # Submit independent probes before waiting. A slow inventory must
            # not consume the shared deadline before local stats even start.
            from .preprocess_project_page import has_repository_scope
            preprocessing_stats = ((lambda: {"scope": "authorized_registered", "available": False})
                                   if has_repository_scope(scope_config) else self.preprocessor.stats)
            # Reserve the existing core runtime probe and native installed
            # inventory before optional work can occupy their bounded slots.
            status_probes: dict[str, tuple[Any, Any]] = {"runtime.online": (self.runtime.is_online, False)}
            if native_inventory:
                status_probes["runtime.model_listing_inventory"] = (
                    self.runtime.model_listing_inventory, {"complete": False, "models": []},
                )
            status_probes.update({
                "accelerators": (lambda: accelerator_status(self.config), _accelerator_status_fallback(self.config)),
                "telemetry.summary": (lambda: self.telemetry.summary(scope=scope, _flush=False, session_limit=5), {}),
                "model_execution": (self.services.model_policy.summary, {}),
                "ollama_profile": (self.runtime.managed_profile_status, {}),
                "background_gpu": (self.background_gpu.status, {}),
                "generation_cache": (self.services.generation_cache.stats, {}),
                "semantic_cache": (self.services.semantic_cache.stats, {}),
                "repo_cache": (self.services.repo_cache.stats, {}),
                "commands": (self.commands.stats, {}),
                "repo_snapshots": (self.repo_tools.snapshot_stats, {}),
                "lossless_router": (self.token_router.stats, {}),
                "pipeline": (self.pipeline.stats, {}),
                "preprocessing": (preprocessing_stats, {}),
                "tool_agent": (self.tool_agent.stats, {}),
                "code_index": (self.code_index.status, {}),
                "deterministic": (self.deterministic.status, {}),
                "evidence_store": (self.evidence.stats, {}),
                "learning": (self.learner.stats, {}),
                "autotune": (self.tuner.stats, {}),
                "circuit_breakers": (self.services.breakers.status, {}),
                "recovery": (lambda: self.recovery.status(limit=8), {}),
                "embeddings": (self._embedding_runtime_status, {}),
                "code_intelligence": (self.external_tools.status, {}),
                "debug_traces": (self.debug_traces.stats, {}),
                "agent_state": (self._agent_state_summary, {"enabled": None, "status": "unavailable"}),
            })
            runtime_probe_started = time.monotonic()
            for key, (callback, fallback) in status_probes.items():
                diagnostic: dict[str, Any] = {}
                dependency_deadline = deadline
                if key in {"runtime.online", "telemetry.summary", "ollama_profile", "agent_state", "recovery", "preprocessing"}:
                    dependency_deadline = time.monotonic() + _status_dependency_timeout_seconds(key)
                handle = _schedule_status_dependency(
                    callback,
                    fallback,
                    key=dependency_key(key),
                    completed_cache=getattr(self, "_status_metadata_cache", None),
                    lock=self._status_dependency_lock,
                    inflight=self._status_dependency_inflight,
                    slots=self._status_dependency_slots,
                    executor=self._status_dependency_executor,
                    deadline=dependency_deadline,
                    diagnostic=diagnostic,
                )
                pending_dependencies[key] = (handle, fallback, diagnostic, dependency_deadline)

            runtime_handle = pending_dependencies["runtime.online"][0]
            online = read("runtime.online", self.runtime.is_online, False)
            runtime_healthy = not dependency_status["runtime.online"]["degraded"]
            # The probe was submitted before optional work. Report the actual
            # completion timestamp when available, or our bounded wait end.
            runtime_probe_finished = time.monotonic()
            completed_at = runtime_handle.get("entry", {}).get("completed_at")
            if type(completed_at) in (int, float) and runtime_probe_started <= completed_at <= runtime_probe_finished:
                runtime_probe_finished = completed_at
            dependency_status["runtime.online"]["duration_ms"] = max(
                0, int((runtime_probe_finished - runtime_probe_started) * 1000)
            )
            degraded = degraded or not runtime_healthy
            ollama_status = _online_probe_status(online, runtime_healthy)
            version = read("runtime.version", self.runtime.version, None) if online else None
            installed_snapshot = None
            installed_available = None
            if native_inventory:
                # This replaces the existing installed-model probe, including
                # on native-only systems whose legacy runtime is offline.
                installed_snapshot = read("runtime.model_listing_inventory", self.runtime.model_listing_inventory,
                                          {"complete": False, "models": []})
                rows = installed_snapshot.get("models") if isinstance(installed_snapshot, dict) else None
                installed_available = (isinstance(rows, list) and installed_snapshot.get("complete") is True
                                       and all(isinstance(row, dict) and isinstance(row.get("name"), str)
                                               and row["name"].strip() for row in rows))
                installed = [row["name"] for row in rows] if installed_available else []
            else:
                installed = read("runtime.installed_models", self.runtime.installed_models, []) if online else []
            resident = read("runtime.loaded_model_details", lambda: resident_model_snapshot(self.runtime, deadline=deadline), resident_fallback)
            native_status = native_backend_summary(self.config, self.runtime, installed_snapshot, resident) if native_enabled else None
            loaded_details = resident["loaded_model_details"]
            loaded = [row["name"] for row in loaded_details]
            scheduler = read("scheduler", self.scheduler.status, {})
            accelerators = read(
                "accelerators",
                lambda: accelerator_status(self.config),
                _accelerator_status_fallback(self.config),
            )
            telemetry_summary = read("telemetry.summary", lambda: self.telemetry.summary(scope=scope, _flush=False, session_limit=5), {})
            model_execution = read("model_execution", self.services.model_policy.summary, {})
            ollama_profile = read("ollama_profile", self.runtime.managed_profile_status, {})
            background_gpu = read("background_gpu", self.background_gpu.status, {})
            generation_cache = read("generation_cache", self.services.generation_cache.stats, {})
            semantic_cache = read("semantic_cache", self.services.semantic_cache.stats, {})
            repo_cache = read("repo_cache", self.services.repo_cache.stats, {})
            commands = read("commands", self.commands.stats, {})
            repo_snapshots = read("repo_snapshots", self.repo_tools.snapshot_stats, {})
            lossless_router = read("lossless_router", self.token_router.stats, {})
            pipeline = read("pipeline", self.pipeline.stats, {})
            preprocessing = read("preprocessing", preprocessing_stats, {})
            tool_agent = read("tool_agent", self.tool_agent.stats, {})
            code_index = read("code_index", self.code_index.status, {})
            deterministic = read("deterministic", self.deterministic.status, {})
            evidence_store = read("evidence_store", self.evidence.stats, {})
            learning = read("learning", self.learner.stats, {})
            autotune = read("autotune", self.tuner.stats, {})
            circuit_breakers = read("circuit_breakers", self.services.breakers.status, {})
            recovery = read("recovery", lambda: self.recovery.status(limit=8), {})
            if isinstance(recovery, dict) and (recovery.get("journal_available") is False
                    or recovery.get("status_available") is False):
                degraded = True
                dependency_status["recovery"]["degraded"] = True
                dependency_status["recovery"]["reason"] = (
                    "request journal completion write failed"
                    if recovery.get("journal_unavailable_code") == "completion_write_failed"
                    else str(recovery.get("journal_unavailable_reason") or (
                        "request journal is unavailable" if recovery.get("journal_available") is False
                        else "request journal status is unavailable"))
                )
                dependency_status["recovery"]["reason_code"] = recovery.get("journal_unavailable_code")
            embeddings = read("embeddings", self._embedding_runtime_status, {})
            code_intelligence = read("code_intelligence", self.external_tools.status, {})
            debug_traces = read("debug_traces", self.debug_traces.stats, {})
            agent_state = read("agent_state", self._agent_state_summary, {"enabled": None, "status": "unavailable"})
            res = {
                "success": not degraded, "snapshot_cached": False, "snapshot_stale": False, "status_age_ms": 0, "degraded": degraded, "dependency_status": dependency_status,
                "hub_pid": os.getpid(), "hub_online": True, "version": __version__,
                "uptime_seconds": max(0, int(time.time() - self.started_at)),
                "ollama_online": online, "ollama_status": ollama_status, "online": online, "ollama_version": version,
                "installed_models": installed, "loaded_models": loaded, "loaded_model_details": loaded_details,
                **({"installed_models_available": installed_available} if installed_available is not None else {}),
                **({"native_backend": native_status} if native_status is not None else {}),
                "loaded_models_available": resident["loaded_models_available"],
                "loaded_model_inventory_partial": resident["loaded_model_inventory_partial"],
                "models": dict(self.config["models"]),
                "model_execution": model_execution, "ollama_profile": ollama_profile,
                "background_gpu": background_gpu,
                "scheduler": scheduler, "generation_cache": generation_cache,
                "semantic_cache": semantic_cache, "repo_cache": repo_cache,
                "commands": commands, "repo_snapshots": repo_snapshots,
                "lossless_router": lossless_router, "pipeline": pipeline,
                "preprocessing": preprocessing, "tool_agent": tool_agent,
                "code_index": code_index, "deterministic": deterministic, "evidence_store": evidence_store,
                "learning": learning, "autotune": autotune,
                "circuit_breakers": circuit_breakers, "recovery": recovery,
                "fallback_count": self.services.fallback_count, "embeddings": embeddings,
                "features": dict(self.config.get("features", {})),
                "hardware": dict(self.config.get("_hardware", {})), "accelerators": accelerators,
                "code_intelligence": code_intelligence,
                "laya_runtime": self.laya_lifecycle.status,
                "training_capture": self.training_collector.get_stats() if getattr(self, "training_collector", None) else {"enabled": False},
                "model_training_pipeline": self._model_training_pipeline_status(),
                "decision_artifacts": self._decision_artifact_status(),
                "observability": telemetry_summary, "token_saving": ({k: v for k, v in telemetry_summary.items() if k != "sessions"} if isinstance(telemetry_summary, dict) else telemetry_summary), "debug_traces": debug_traces,
            }
            _mark_stale_activity(res)
            res["agent_state"] = agent_state
            self._status_full_cache[scope] = {"time": time.monotonic(), "data": deepcopy(res),
                                              "security_identity": scope_identity}
            return deepcopy(res)

    def _snapshot_warming(self, scope: str) -> dict[str, Any]:
        return {
            "success": True,
            "error": "status snapshot is warming",
            "retryable": True,
            "terminal": False,
            "degraded": True,
            "snapshot_warming": True,
            "snapshot_cached": False,
            "status_age_ms": 0,
            "retry_after_ms": 100,
            "status_code": 200,
            "scope": scope,
            "hub_online": True,
            "version": __version__,
            "uptime_seconds": max(0, int(time.time() - self.started_at)),
            "dependency_status": {
                "snapshot": {"deadline_ms": 0, "degraded": True, "status": "warming"}
            },
        }

    def _headless_status(self) -> dict[str, Any]:
        import json
        state_dir = Path(self.config["server"]["state_dir"])
        path = state_dir / "supervisor.status.json"
        data: dict[str, Any] = {"enabled": bool(self.config.get("headless", {}).get("enabled", True)), "supervisor": False}
        try:
            if path.exists():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data.update(raw)
                    data["supervisor"] = True
                    heartbeat = float(raw.get("heartbeat", 0) or 0)
                    stale_after = max(10.0, float(self.config.get("headless", {}).get("health_check_interval_seconds", 2.0)) * 4)
                    if heartbeat and time.time() - heartbeat > stale_after:
                        data["state"] = "stale"
                        data["heartbeat_stale"] = True
        except Exception:
            data["status_error"] = True
        return data

    @staticmethod
    def _bundle_encode(value: Any) -> Any:
        """Convert SQLite values to a lossless JSON representation."""
        import base64
        if isinstance(value, memoryview):
            value = value.tobytes()
        if isinstance(value, (bytes, bytearray)):
            return {"__local_ai_hub_bytes__": base64.b64encode(bytes(value)).decode("ascii")}
        if isinstance(value, dict):
            return {str(k): LocalAIApp._bundle_encode(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [LocalAIApp._bundle_encode(v) for v in value]
        return value

    @staticmethod
    def _bundle_decode(value: Any) -> Any:
        import base64
        if isinstance(value, dict):
            if set(value) == {"__local_ai_hub_bytes__"} and isinstance(value.get("__local_ai_hub_bytes__"), str):
                return base64.b64decode(value["__local_ai_hub_bytes__"], validate=True)
            return {str(k): LocalAIApp._bundle_decode(v) for k, v in value.items()}
        if isinstance(value, list):
            return [LocalAIApp._bundle_decode(v) for v in value]
        return value

    def _bundle_limits(self) -> tuple[int, int, int]:
        cfg = self.config.get("bundles", {})
        return (
            max(1024, int(cfg.get("max_bundle_bytes", 128 * 1024 * 1024))),
            max(1024, int(cfg.get("max_json_bytes", 256 * 1024 * 1024))),
            max(1, int(cfg.get("max_rows_per_table", 1_000_000))),
        )

    def export_diagnostics(self, *, cancelled: Any = None, candidate_export: Any = None) -> Any:
        """Build a large installation-wide support archive without project filtering."""
        from .diagnostics_export import (
            DEFAULT_MAX_ARCHIVE_BYTES,
            DEFAULT_MAX_SOURCE_BYTES,
            create_diagnostics_archive,
        )

        limits = self.config.get("diagnostics_export", {})
        max_archive_bytes = int(limits.get("max_archive_bytes", DEFAULT_MAX_ARCHIVE_BYTES))
        max_source_bytes = int(limits.get("max_source_bytes", DEFAULT_MAX_SOURCE_BYTES))
        state_dir = Path(self.config["server"]["state_dir"])
        flush_complete = self.telemetry.flush(1.0) if getattr(self, "telemetry", None) else False
        laya_candidate_payload = None
        if candidate_export is not None:
            if type(candidate_export) is not dict or set(candidate_export) != {"root", "laya_candidate_export"}:
                raise ValueError("candidate ZIP export requires root and laya_candidate_export")
            if (type(candidate_export["root"]) is not str or not candidate_export["root"]
                    or not Path(candidate_export["root"]).expanduser().is_absolute()):
                raise ValueError("candidate ZIP export root must be an absolute repository path")
            laya_candidate_payload = self.laya_candidates.export_train_payload(
                candidate_export["laya_candidate_export"],
                root=candidate_export["root"],
                task_store=self.agent_tasks,
            )
        laya_telemetry = {"status": "unavailable"}
        if getattr(self, "telemetry", None):
            telemetry_report = self.telemetry.report(_flush=False)
            laya_telemetry = {
                "generated_at": telemetry_report.get("generated_at"),
                "window_days": telemetry_report.get("window_days"),
                "decisions": telemetry_report.get("laya_decisions", {"status": "unavailable"}),
                "runtime": self.laya_lifecycle.status,
            }
        return create_diagnostics_archive(
            state_dir,
            max_archive_bytes=max_archive_bytes,
            max_source_bytes=max_source_bytes,
            config=self.config,
            telemetry_flush_complete=flush_complete,
            laya_candidate_payload=laya_candidate_payload,
            laya_telemetry=laya_telemetry,
            cancelled=cancelled,
        )

    def agent_state_cleanup(self, now: float | None = None) -> int:
        """Remove expired terminal records (incidents, receipts, memories) without touching active tasks."""
        if not getattr(self, "agent_state", None) or not self.agent_state.enabled:
            return 0
        if not self.agent_state.db_path.exists():
            return 0
        current_time = float(time.time() if now is None else now)
        from .sqlite_support import connect_sqlite, retry_busy, write_transaction

        def _cleanup() -> int:
            cnt = 0
            con = connect_sqlite(self.agent_state.db_path, isolation_level=None)
            try:
                with write_transaction(
                    con, max_duration_seconds=2.0, rollback_label="expired agent state cleanup"
                ):
                    cur = con.execute(
                        "DELETE FROM agent_incidents WHERE expires_at IS NOT NULL AND expires_at <= ?",
                        (current_time,)
                    )
                    cnt += cur.rowcount if cur.rowcount > 0 else 0

                    cur2 = con.execute(
                        "DELETE FROM agent_verification_receipts WHERE expires_at IS NOT NULL AND expires_at <= ?",
                        (current_time,)
                    )
                    cnt += cur2.rowcount if cur2.rowcount > 0 else 0

                    cur3 = con.execute(
                        "DELETE FROM agent_memory_records WHERE expires_at IS NOT NULL AND expires_at <= ?",
                        (current_time,)
                    )
                    cnt += cur3.rowcount if cur3.rowcount > 0 else 0
                    return cnt
            finally:
                con.close()

        return retry_busy(_cleanup, retries=5, base_delay_seconds=0.02)

    def _recover_pending_bundle_imports(self) -> None:
        """Replay durable bundle imports before the app starts serving requests."""
        import hashlib

        journal_dir = Path(self.config["server"]["state_dir"]) / "bundle-imports"
        recovered = 0
        cleanup_pending = False
        if not journal_dir.exists() and not journal_dir.is_symlink():
            self._bundle_import_recovery = {"status": "complete", "recovered": 0}
            return
        max_bundle, _, _ = self._bundle_limits()
        try:
            if journal_dir.is_symlink() or not journal_dir.is_dir():
                raise RuntimeError("bundle import journal path is not a regular directory")
            journaled_payload_ids: set[str] = set()
            for journal_path in sorted(journal_dir.glob("*.json")):
                if journal_path.is_symlink() or not journal_path.is_file():
                    raise RuntimeError("bundle import journal is not a regular file")
                if journal_path.stat().st_size > 16_384:
                    raise RuntimeError("bundle import journal exceeds its metadata limit")
                manifest = json.loads(journal_path.read_text(encoding="utf-8"))
                import_id = str(manifest.get("import_id", "")) if isinstance(manifest, dict) else ""
                if len(import_id) != 64 or any(ch not in "0123456789abcdef" for ch in import_id):
                    raise RuntimeError("bundle import journal has an invalid import id")
                if manifest.get("schema_version") != 1 or manifest.get("status") not in {"staging", "incomplete", "complete"}:
                    raise RuntimeError("bundle import journal has an unsupported schema or status")
                if not isinstance(manifest.get("completed_phases"), list):
                    raise RuntimeError("bundle import journal progress is invalid")
                if journal_path.stem != import_id:
                    raise RuntimeError("bundle import journal filename does not match its import id")
                journaled_payload_ids.add(import_id)
                payload_path = journal_dir / f"{import_id}.bundle"
                if payload_path.is_symlink():
                    raise RuntimeError("bundle import staged payload cannot be a symlink")
                if str(manifest.get("status", "")) == "complete":
                    try:
                        payload_path.unlink(missing_ok=True)
                        journal_path.unlink(missing_ok=True)
                    except OSError:
                        cleanup_pending = True
                    recovered += 1
                    continue
                if not payload_path.is_file() or payload_path.stat().st_size > max_bundle:
                    raise RuntimeError("bundle import staged payload is missing or exceeds the configured limit")
                payload = payload_path.read_bytes()
                expected = str(manifest.get("bundle_sha256", ""))
                if not expected or hashlib.sha256(payload).hexdigest() != expected:
                    raise RuntimeError("bundle import staged payload failed its integrity check")
                target_root = manifest.get("target_root")
                if target_root is not None and (not isinstance(target_root, str) or not target_root):
                    raise RuntimeError("bundle import journal target root is invalid")
                normalized_target_root = (
                    Path(target_root).resolve(strict=False).as_posix()
                    if target_root is not None
                    else None
                )
                if target_root != normalized_target_root:
                    raise RuntimeError("bundle import journal target root is not canonical")
                expected_import_id = hashlib.sha256(
                    f"{expected}\0{normalized_target_root or ''}".encode("utf-8")
                ).hexdigest()
                if import_id != expected_import_id:
                    raise RuntimeError("bundle import journal target root does not match import identity")
                result = self.import_bundle(payload, normalized_target_root)
                if not result.get("success") or result.get("recovery_pending"):
                    raise RuntimeError(str(result.get("error", "bundle import replay did not complete")))
                recovered += 1
            for payload_path in journal_dir.glob("*.bundle"):
                if payload_path.is_symlink() or not payload_path.is_file():
                    raise RuntimeError("bundle import staged payload is not a regular file")
                if payload_path.stem not in journaled_payload_ids:
                    raise RuntimeError("untracked staged bundle payload has no journal")
        except Exception as exc:
            self._bundle_import_recovery = {
                "status": "incomplete",
                "degraded": True,
                "recovered": recovered,
                "error": f"{type(exc).__name__}: {exc}",
            }
            raise RuntimeError(f"bundle import recovery incomplete: {exc}") from exc
        self._bundle_import_recovery = {"status": "complete", "recovered": recovered}
        if cleanup_pending:
            self._bundle_import_recovery["cleanup_pending"] = True

# Import shared app globals after defining the mixin so either module can be imported first.
from .app import (
    DEFAULT_IDLE_UNLOAD_SECONDS as DEFAULT_IDLE_UNLOAD_SECONDS,
    ExitStack as ExitStack,
    Path as Path,
    TaskStatus as TaskStatus,
    _STATUS_DEPENDENCY_TIMEOUT_SECONDS as _STATUS_DEPENDENCY_TIMEOUT_SECONDS,
    __version__ as __version__,
    _accelerator_status_fallback as _accelerator_status_fallback,
    _online_probe_status as _online_probe_status,
    _resolve_status_dependency as _resolve_status_dependency,
    _schedule_status_dependency as _schedule_status_dependency,
    _status_dependency as _status_dependency,
    _status_dependency_timeout_seconds as _status_dependency_timeout_seconds,
    _status_probe_affects_core_health as _status_probe_affects_core_health,
    _status_probe_key as _status_probe_key,
    accelerator_status as accelerator_status,
    deepcopy as deepcopy,
    json as json,
    threading as threading,
    time as time,
)
