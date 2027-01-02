from __future__ import annotations

from itertools import islice
import math
import sqlite3
import time
from typing import TYPE_CHECKING, Any

from .preprocess_state import PreprocessState

if TYPE_CHECKING:
    from .preprocess import _FileCardClaim  # noqa: F401


def _card_step_current(con: sqlite3.Connection, row: dict[str, Any]) -> bool:
    from .preprocess_inventory import _inventory_current

    return row.get("registered_at") is None or _inventory_current(con, row, row.get("inventory_request_generation"))


def _card_step_guard(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("registered_at") is None:
        return {}
    return {"_expected_snapshot": row, "_expected_inventory_generation": row.get("inventory_request_generation")}


_RESOURCE_REJECTIONS = frozenset({
    "cpu_pressure", "cpu_session_capacity", "system_memory_pressure",
    "insufficient_capacity", "resource_pressure", "vram_budget",
    "cpu_memory_estimate_unavailable", "cpu_memory_telemetry_unavailable",
    "target_vram_estimate_unavailable", "vram_telemetry_unavailable",
    "post_unload_vram_unavailable", "resource_telemetry_invalid",
    "gpu_capacity_store_unavailable", "gpu_capacity_unknown",
    "native_plan_ram_reserve_low", "system_physical_ram_reserve_low",
    "system_commit_reserve_low", "device_vram_reserve_low", "resource_telemetry_unavailable",
})

ENRICHABLE_DETERMINISTIC_MODELS = ("deterministic", "deterministic-stub", "deterministic-barrel")
ENRICHABLE_MODEL_PLACEHOLDERS = ",".join("?" for _ in ENRICHABLE_DETERMINISTIC_MODELS)
# The exact historical context-fit message came from the pre-dispatch branch.
# Give its first terminal claim one recovery admission; the ordinary claim
# increment consumes it. New failures use an explicit pre-dispatch code.
FILE_CARD_ENRICHMENT_BLOCKED = """(
    e.status='outcome_unknown'
    OR (e.status='terminal_failure' AND COALESCE(e.last_error,'') NOT IN
        ('no_qualified_route_within_envelope','model_task_not_qualified')
        AND NOT (e.attempts=1 AND COALESCE(e.last_error,'')='The complete input does not fit the active context; narrow the evidence.'))
    OR (e.status='running' AND e.lease_until>?)
    OR (e.retry_after>? AND COALESCE(e.last_error,'') NOT IN
        ('no_qualified_route_within_envelope','model_task_not_qualified'))
)"""
DETERMINISTIC_FILE_CARD_MODELS = frozenset({
    *ENRICHABLE_DETERMINISTIC_MODELS,
    "deterministic-oversized",
    "deterministic-unreadable",
})
PATH_SENSITIVE_FILE_CARD_SOURCES = {
    "deterministic": "deterministic",
    "deterministic-stub": "deterministic-stub",
    "deterministic-barrel": "deterministic-barrel",
}


def file_card_outcome_uncertain(result: dict[str, Any]) -> bool:
    """A downstream attempt may still be running; do not reschedule it."""
    return (any(result.get(key) for key in (
        "outcome_unknown", "cleanup_unconfirmed", "in_progress", "waiting", "_lah_partial_response",
    )) or str(result.get("state") or "") in {"queued", "running"})


def path_file_card_key(content_hash: str, source: str, root: str, path: str) -> str:
    from . import preprocess as services_module
    return services_module.stable_hash({
        "app_version": services_module.PREPROCESS_ANALYZER_VERSION,
        "sha": content_hash,
        "source": source,
        "root": root,
        "path": path,
    })


def path_file_card_identity_matches(card_key: str, content_hash: str, model: str, root: str, path: str) -> bool:
    source = PATH_SENSITIVE_FILE_CARD_SOURCES.get(model)
    return source is None or card_key == path_file_card_key(content_hash, source, root, path)


class PreprocessCardStoreMixin(PreprocessState):
    def _path_file_card_key(self, content_hash: str, source: str, root: str, path: str) -> str:
        return path_file_card_key(content_hash, source, root, path)

    def candidate_paths(
        self, root: str, query: str, limit: int = 32, *, include_semantic: bool = True,
    ) -> list[str]:
        """Fast deterministic candidate selection; exact source verification happens later."""
        from . import preprocess as services_module
        deadline = services_module.time.monotonic() + 1.0
        resolved = self._root(root)
        limit = max(0, min(int(limit), 64))
        if not limit:
            return []
        terms = self.repo_tools._terms(query)
        paths: list[str] = []
        if terms:
            expression = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms[:12])
            try:
                with services_module.closing(self._read_connection(deadline=deadline)) as con:
                    paths.extend(self._ranked_lexical_paths(con, resolved, expression, limit))
            except services_module.sqlite3.OperationalError as fts_exc:
                services_module.logger.debug("Preprocessing FTS candidate search unavailable (%s)", type(fts_exc).__name__)
                pass
        if include_semantic:
            # Semantic cards cover vocabulary mismatch and FTS-unavailable builds.
            try:
                cards = self.lookup(
                    resolved, query, limit=max(5, min(int(limit), 16)), deadline=deadline,
                )
                paths.extend(str(x.get("path")) for x in cards.get("files", []) if x.get("path"))
            except Exception as lookup_exc:
                services_module.logger.debug("Semantic card candidate lookup unavailable (%s)", type(lookup_exc).__name__)
                pass
        if not paths:
            return []
        settings = self._project_settings(resolved)
        out: list[str] = []
        seen: set[str] = set()
        for path in paths:
            relative = str(path).replace("\\", "/")
            try:
                candidate = (services_module.Path(resolved) / relative).resolve(strict=True)
                candidate.relative_to(services_module.Path(resolved))
                if not candidate.is_file():
                    continue
                size = int(candidate.stat().st_size)
            except (OSError, RuntimeError, ValueError):
                continue
            relative = candidate.relative_to(services_module.Path(resolved)).as_posix()
            if relative not in seen and self._project_path_allowed(
                resolved, relative, settings, phase="search", size_bytes=size
            ):
                seen.add(relative)
                out.append(relative)
            if len(out) >= limit:
                break
        if out:
            try:
                context = services_module.resolve_project_context(resolved, self.state_dir)
                usage = context.prioritize_paths(
                    out,
                    purpose="preprocess_search",
                    scope="candidate_paths",
                    repository_revision=lambda: self._external_revision(resolved),
                )
                out = list(usage.paths)
            except (OSError, RuntimeError, TypeError, ValueError):
                pass
        return out[:limit]

    def candidate_paths_lexical(self, root: str, query: str, limit: int = 32) -> list[str]:
        """Return FTS-only candidates when exact source search makes semantics redundant."""
        return self.candidate_paths(root, query, limit, include_semantic=False)

    def _content_card_key(self, content_hash: str) -> str:
        from . import preprocess as services_module
        bg_model = self._configured_preprocessing_model()
        return services_module.stable_hash({
            "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
            "sha": content_hash,
            "model": bg_model,
            "prompt_version": services_module.FILE_CARD_PROMPT_VERSION,
            "schema": services_module.FILE_CARD_GENERATION_SCHEMA,
            "pipeline_version": self._file_card_pipeline_version(),
        })

    def _file_card_fallbacks(self, model: str) -> tuple[str, ...]:
        graph = self._role_graph()
        if not graph.fallback_enabled:
            return ()
        return tuple(candidate for candidate in graph.fallback_models if candidate != model)

    def _file_card_dispatch_fallbacks(self, model: str) -> tuple[str, ...]:
        from .model_fallback_policy import configured_model_fallback_limit

        return self._file_card_fallbacks(model)[:configured_model_fallback_limit(self.config)]

    def _file_card_pipeline_version(self) -> str:
        from . import preprocess as services_module
        graph = self._role_graph()
        from .preprocess_contract import COMPACT_FILE_CARD_PROMPT_VERSION, COMPACT_FILE_CARD_OUTPUT_SCHEMA_ID
        return services_module.stable_hash({
            **({"compact_prompt_version": COMPACT_FILE_CARD_PROMPT_VERSION,
                "compact_schema_id": COMPACT_FILE_CARD_OUTPUT_SCHEMA_ID}
               if self.cfg.get("compact_semantic", False) else {}),
            "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
            "prompt_version": services_module.FILE_CARD_PROMPT_VERSION,
            "schema": services_module.FILE_CARD_GENERATION_SCHEMA,
            "primary_model": graph.primary_model,
            "cascade_enabled": graph.cascade_enabled,
            "draft_model": graph.draft_model,
            "refiner_model": graph.refiner_model,
            "fallback_enabled": graph.fallback_enabled,
            "fallback_models": graph.fallback_models,
            "effective_phases": graph.effective_phases,
            "temperature": 0.2,
            "output_tokens": int(self.cfg.get("file_card_output_tokens", 3072)),
            "max_lines": int(self.cfg.get("file_card_max_lines", 900)),
            "max_chars": int(self.cfg.get("file_card_max_chars", 18000)),
            "evidence_policy": "source_quote_required",
            "configured_preprocessing": {
                "primary_model": graph.primary_model,
                "fallback_models": graph.fallback_models,
                "draft_model": graph.draft_model,
                "refiner_model": graph.refiner_model,
            },
        })

    def _reusable_file_card(
        self, row: sqlite3.Row, models: set[str], *, allow_deterministic: bool = False,
        root: str | None = None, path: str | None = None,
    ) -> bool:
        from . import preprocess as services_module
        if row["model"] in PATH_SENSITIVE_FILE_CARD_SOURCES and (
            not allow_deterministic or root is None or path is None
            or not path_file_card_identity_matches(
                str(row["card_key"]), str(row["content_hash"]), str(row["model"]), root, path,
            )
        ):
            return False
        deterministic = allow_deterministic and row["model"] in DETERMINISTIC_FILE_CARD_MODELS
        if not deterministic and (
            row["model"] not in models or row["card_key"] != self._content_card_key(row["content_hash"])
        ):
            return False
        try:
            data = services_module.json.loads(str(row["card_json"]))
        except (TypeError, ValueError):
            return False
        if not isinstance(data, dict):
            return False
        if deterministic and row["model"] == "deterministic-stub":
            return (
                row["analyzer_version"] == services_module.PREPROCESS_ANALYZER_VERSION
                and data.get("epistemic_class") == "deterministic_fact"
            )
        return True if deterministic else self._valid_grounded_file_card(data)

    def _claim_file_card_enrichment(self, content_hash: str, model: str) -> _FileCardClaim | None:
        from . import preprocess as services_module
        identity = (content_hash, model, self._file_card_pipeline_version())
        claim = services_module._FileCardClaim(*identity, services_module.uuid4().hex)

        def store_claim(con: sqlite3.Connection) -> bool:
            now = services_module.time.time()
            lease_until = now + 900.0
            cur = con.execute(
                f"""INSERT INTO file_card_enrichment AS e(
                       content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,claim_id,last_error,updated_at
                   ) VALUES(?,?,?,'running',1,0,?,?,NULL,?)
                   ON CONFLICT(content_hash,model,pipeline_version) DO UPDATE SET
                       status='running',attempts=CASE
                           WHEN e.last_error IN
                               ('no_qualified_route_within_envelope','model_task_not_qualified') THEN 1
                           ELSE e.attempts+1 END,
                       retry_after=0,lease_until=excluded.lease_until,claim_id=excluded.claim_id,last_error=NULL,updated_at=excluded.updated_at
                   WHERE e.status!='complete' AND NOT {FILE_CARD_ENRICHMENT_BLOCKED}""",
                (*identity, lease_until, claim.claim_id, now, now, now),
            )
            if cur.rowcount == 1:
                return True
            completed = con.execute(
                """SELECT c.content_hash,c.card_key,c.model,c.card_json,c.analyzer_version
                   FROM file_card_enrichment e
                   LEFT JOIN content_cards c ON c.card_key=? AND c.content_hash=e.content_hash
                     AND c.analyzer_version=?
                   WHERE e.content_hash=? AND e.model=? AND e.pipeline_version=? AND e.status='complete'""",
                (self._content_card_key(content_hash), services_module.PREPROCESS_ANALYZER_VERSION, *identity),
            ).fetchone()
            if completed is None or self._reusable_file_card(
                completed, {model, *self._file_card_fallbacks(model)},
            ):
                return False
            # An orphaned cache entry can expire after the enrichment completed.
            cur = con.execute(
                """UPDATE file_card_enrichment SET status='running',attempts=1,retry_after=0,
                   lease_until=?,claim_id=?,last_error=NULL,updated_at=?
                   WHERE content_hash=? AND model=? AND pipeline_version=? AND status='complete'""",
                (lease_until, claim.claim_id, now, *identity),
            )
            return cur.rowcount == 1

        return claim if self._write_retry(store_claim) else None

    @staticmethod
    def _finish_file_card_claim(
        con: sqlite3.Connection, claim: _FileCardClaim, *, success: bool,
        error: str | None = None, preempted: bool = False, outcome_unknown: bool = False,
        terminal_failure: bool = False, retry_after_seconds: float | None = None,
        terminal_after_attempts: int | None = None,
    ) -> bool:
        from . import preprocess as services_module
        now = services_module.time.time()
        status = ("complete" if success else "outcome_unknown" if outcome_unknown
                  else "pending" if preempted else "terminal_failure" if terminal_failure else "failed")
        safe_error = str(error)[:240] if error else None
        if safe_error in {"no_qualified_route_within_envelope", "model_task_not_qualified"}:
            safe_error = "runtime_route_unavailable"
            # A route denial happens before inference. Do not spend a card's
            # attempt allowance on an obsolete admission gate. Preserve an
            # uncertain outcome and delay a confirmed unstarted retry.
            if not success and not outcome_unknown:
                status = "pending"
                preempted = True
                if retry_after_seconds is None:
                    retry_after_seconds = 60.0
        retry_after = (
            0.0 if outcome_unknown else now + services_module._safe_float(retry_after_seconds, 0.0, min_val=0.0, max_val=300.0)
            if preempted else (now + 60.0 if not success else 0.0)
        )

        return con.execute(
            """UPDATE file_card_enrichment SET status=CASE
               WHEN ?='failed' AND ? IS NOT NULL AND attempts>=? THEN 'terminal_failure' ELSE ? END,
               attempts=CASE WHEN ? THEN MAX(0,attempts-1) ELSE attempts END,
               retry_after=CASE WHEN ?='failed' AND ? IS NOT NULL AND attempts>=? THEN 0
                                WHEN ?='failed' AND attempts>=3 THEN ? + 900 ELSE ? END,
               lease_until=0,claim_id=NULL,last_error=?,updated_at=?
               WHERE content_hash=? AND model=? AND pipeline_version=? AND claim_id=? AND status='running'""",
            (status, terminal_after_attempts, terminal_after_attempts, status,
             int(preempted), status, terminal_after_attempts, terminal_after_attempts,
             status, now, retry_after, safe_error, now, *claim),
        ).rowcount == 1

    def _finish_file_card_enrichment(
        self, claim: _FileCardClaim, *, success: bool, error: str | None = None,
        preempted: bool = False, outcome_unknown: bool = False, terminal_failure: bool = False,
        retry_after_seconds: float | None = None, terminal_after_attempts: int | None = None,
    ) -> bool:
        return bool(self._write_retry(lambda con: self._finish_file_card_claim(
            con, claim, success=success, error=error, preempted=preempted, outcome_unknown=outcome_unknown,
            terminal_failure=terminal_failure, retry_after_seconds=retry_after_seconds,
            terminal_after_attempts=terminal_after_attempts,
        )))

    @staticmethod
    def _file_card_deferral_delay(result: dict[str, Any]) -> float | None:
        from . import preprocess as services_module
        if file_card_outcome_uncertain(result):
            return None
        reason = result.get("last_admission_reason")
        missing_estimate = reason == "target_vram_estimate_unavailable"
        # A terminal request can still be a confirmed, unstarted resource
        # rejection. Defer the card without spending an inference attempt.
        if result.get("preempted") is True:
            default = 0.0
        elif (result.get("operation_not_started") is True
              and result.get("last_admission_state") == "rejected"
              and isinstance(reason, str) and reason in _RESOURCE_REJECTIONS):
            default = 300.0 if "unavailable" in reason or "telemetry" in reason or "unknown" in reason else 60.0
        elif result.get("terminal") is True:
            return None
        elif result.get("retryable") is True or (missing_estimate and result.get("last_admission_state") == "rejected"):
            default = 300.0 if missing_estimate else 60.0
        else:
            return None
        return services_module._safe_float(result.get("retry_after_seconds"), default, min_val=0.0, max_val=300.0)

    def _learned_priority_paths(self, root: str) -> tuple[str, ...]:
        """Use bounded learned queries as advisory background scheduling hints."""
        from . import preprocess as services_module
        learner = getattr(self, "learner", None)
        if learner is None or not getattr(learner, "enabled", True):
            return ()
        cache = getattr(self, "_demand_priority_cache", None)
        lock = getattr(self, "_demand_priority_lock", None)
        now = services_module.time.monotonic()
        try:
            queries = tuple(learner.hot_queries(root, 4)[:4])
            with self._db_lock, services_module.closing(self._connect()) as con:
                revision = con.execute(
                    "SELECT revision FROM file_refs_revision WHERE root=?", (root,)
                ).fetchone()
                index_signature = (int(revision[0]) if revision else 0,)
            if cache is not None and lock is not None:
                with lock:
                    cached = cache.get(root)
                    if (cached is not None and cached[0] > now
                            and cached[1] == queries and cached[2] == index_signature):
                        cached_paths: tuple[str, ...] = cached[3]
                        return cached_paths
            paths: list[str] = []
            with self._db_lock, services_module.closing(self._connect()) as con:
                for query in queries[:4]:
                    if not isinstance(query, str) or len(query) > 120:
                        continue
                    terms = self.repo_tools._terms(query)[:8]
                    if not terms:
                        continue
                    expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
                    paths.extend(self._ranked_lexical_paths(con, root, expression, 16))
            result = tuple(dict.fromkeys(paths))[:32]
        except (AttributeError, OSError, RuntimeError, services_module.sqlite3.Error, TypeError, ValueError):
            return ()
        if cache is not None and lock is not None:
            with lock:
                if len(cache) >= 128 and root not in cache:
                    cache.pop(min(cache, key=lambda key: cache[key][0]), None)
                cache[root] = (now + 15.0, queries, index_signature, result)
        return result

    def _card_focus_paths(self, root: str, registered_at: float | None, now: float) -> tuple[str, ...]:
        """Borrow one fair slot for a recent save; never wait, register, log or wake work."""
        if (registered_at is None or type(registered_at) not in (int, float)
                or not math.isfinite(registered_at)
                or not 0 < registered_at <= now):
            return ()
        lock = getattr(self, "_dirty_lock", None)
        if lock is None or not lock.acquire(blocking=False):
            return ()
        try:
            ring = getattr(self, "_recent_watch_events", None)
            if not isinstance(ring, dict):
                return ()
            found: list[tuple[str, float]] = []
            for (event_root, path), (at, kind) in islice(reversed(ring.items()), 64):
                if event_root == root and kind in ("created", "modified") and registered_at < at <= now and now - at <= 120:
                    found.append((path, at))
                    if len(found) == 8:
                        break
            if not found:
                return ()
            cursors = getattr(self, "_card_focus_consumed", None)
            if cursors is None:
                self._card_focus_consumed: dict[
                    str, tuple[tuple[float, tuple[tuple[str, float], ...]], float]
                ] = {}
                cursors = self._card_focus_consumed
            token = (registered_at, tuple(found))
            previous = cursors.get(root)
            mono = time.monotonic()
            if previous is not None and (previous[0] == token or mono - previous[1] < 15):
                return ()
            cursors.pop(root, None)
            cursors[root] = (token, mono)
            while len(cursors) > 128:
                cursors.pop(next(iter(cursors)))
            return tuple(path for path, _at in found)
        finally:
            lock.release()

    def _find_next_files(self, root: str, limit: int, *, enrich_cards: bool | None = None,
                         focus_registered_at: float | None = None) -> list[sqlite3.Row]:
        from . import preprocess as services_module
        max_bytes = int(self.cfg.get("file_card_max_bytes", 180000))
        limit = max(1, int(limit))
        priority_paths = self._learned_priority_paths(root) if limit > 1 else ()
        if enrich_cards is None:
            enrich_cards = self._file_card_enrichment_enabled()
        background_model = self._configured_preprocessing_model()
        now = services_module.time.time()
        with self._db_lock, services_module.closing(self._connect()) as con:
            if enrich_cards:
                card_filter = f"""(card_key IS NULL OR card_key IN (
                    SELECT card_key FROM content_cards
                    WHERE model IN ({ENRICHABLE_MODEL_PLACEHOLDERS})
                )) AND NOT EXISTS (
                    SELECT 1 FROM file_card_enrichment e
                    WHERE e.content_hash=file_refs.content_hash AND e.model=? AND e.pipeline_version=?
                      AND e.status!='complete' AND {FILE_CARD_ENRICHMENT_BLOCKED}
                )"""
                selection_params: tuple[Any, ...] = (
                    root, *ENRICHABLE_DETERMINISTIC_MODELS, background_model,
                    self._file_card_pipeline_version(), now, now, max_bytes,
                )
            else:
                card_filter = "card_key IS NULL"
                selection_params = (root, max_bytes)
            selection = f"SELECT * FROM file_refs WHERE root=? AND {card_filter} AND size<=?"
            order = """ ORDER BY
                     (COALESCE(last_accessed_at, 0) > 0) DESC,
                     COALESCE(centrality_score, 0.0) DESC,
                     CASE
                       WHEN path LIKE '%/Controllers/%' THEN 0
                       WHEN path LIKE '%/Runtime/%'     THEN 0
                       WHEN path LIKE '%/Core/%'        THEN 0
                       WHEN path LIKE '%/Services/%'    THEN 0
                       WHEN path LIKE '%Main%'          THEN 0
                       WHEN path LIKE '%Bootstrap%'     THEN 0
                       WHEN path LIKE '%/Tests/%'       THEN 2
                       WHEN path LIKE '%/test/%'        THEN 2
                       WHEN path LIKE '%_test%'         THEN 2
                       WHEN path LIKE '%.test.%'        THEN 2
                       WHEN path LIKE '%/Generated/%'   THEN 3
                       ELSE 1
                     END ASC,
                     size ASC, path ASC
                   LIMIT ?"""
            regular = con.execute(selection + order, (*selection_params, limit)).fetchall()
            if not priority_paths:
                # The normal worker already owns this admitted batch. Do not spend
                # any learned-priority quota, promote enrichment, or grow the batch.
                if enrich_cards or limit < 4 or not regular:
                    return regular
                paths = self._card_focus_paths(root, focus_registered_at, now)
                if not paths:
                    return regular
                by_path = {row["path"]: row for row in regular}
                if paths[0] in by_path:
                    selected = by_path[paths[0]]
                else:
                    bindings = ",".join("?" for _ in paths)
                    rows = con.execute(selection + f" AND needs_hash=0 AND path IN ({bindings})",
                                       (*selection_params, *paths)).fetchall()
                    current = {row["path"]: row for row in rows}
                    selected = next((current[path] for path in paths if path in current), None)
                if selected is None or selected["needs_hash"] or selected["path"] == regular[0]["path"]:
                    return regular
                return [selected, *[row for row in regular if row["path"] != selected["path"]][:limit - 1]]
            placeholders = ",".join("?" for _ in priority_paths)
            quota = min(limit - 1, max(1, limit // 4))
            preferred = con.execute(
                selection + f" AND path IN ({placeholders})" + order,
                (*selection_params, *priority_paths, quota),
            ).fetchall()
            selected = list(preferred)
            seen = {str(row["path"]) for row in selected}
            selected.extend(row for row in regular if str(row["path"]) not in seen)
            return selected[:limit]


    @staticmethod
    def _generated_card_data(result: dict[str, Any]) -> Any:
        data = result.get("data", {})
        budget = result.get("prompt_budget")
        if not isinstance(data, dict):
            return data
        data = {key: value for key, value in data.items() if key != "_input_prompt_budget"}
        if (not isinstance(budget, dict)
                or type(budget.get("truncated")) is not bool
                or type(budget.get("estimated_tokens")) is not int
                or type(budget.get("original_estimated_tokens")) is not int
                or budget["estimated_tokens"] < 0
                or budget["original_estimated_tokens"] < budget["estimated_tokens"]):
            return data
        return {**data, "_input_prompt_budget": {
            "truncated": budget["truncated"],
            "estimated_tokens": budget["estimated_tokens"],
            "original_estimated_tokens": budget["original_estimated_tokens"],
        }}

    @staticmethod
    def _ground_card_data(data: Any, path: str, source_text: str, deterministic: Any = None) -> Any:
        from . import preprocess as services_module
        if not isinstance(data, dict):
            return data
        raw_evidence = data.get("evidence")
        if not isinstance(raw_evidence, list):
            raw_evidence = []
        source_folded = source_text.casefold()
        valid_evidence: list[dict[str, str]] = []
        evidence_by_field: dict[str, list[dict[str, str]]] = {}
        for item in raw_evidence:
            if (
                isinstance(item, dict)
                and isinstance(item.get("field"), str)
                and item["field"] in {"purpose", "symbols", "dependencies", "side_effects", "risks", "tests", "keywords", "process_flow", "business_rules"}
                and isinstance(item.get("quote"), str)
                and item["quote"].strip()
                and item["quote"] in source_text
            ):
                valid_item = {
                    "field": str(item["field"]),
                    "value": str(item.get("value", ""))[:500],
                    "quote": str(item["quote"])[:500],
                }
                valid_evidence.append(valid_item)
                evidence_by_field.setdefault(valid_item["field"], []).append(valid_item)

        baseline = deterministic if isinstance(deterministic, dict) else {}
        if baseline.get("epistemic_class") not in {"deterministic_fact", "source_verified_fact"}:
            baseline = {}
        known_symbols = {
            str(v).casefold() for v in baseline.get("symbols", []) if isinstance(v, str) and v.strip()
        }

        # Keep model purpose as a draft claim. Quotes and lexical overlap only
        # establish provenance or shared words, not semantic support.
        purpose = str(data.get("purpose", "")).strip()
        if not purpose:
            baseline_purpose = str(baseline.get("purpose", "")).strip()
            purpose = baseline_purpose if baseline_purpose else f"Source file ({services_module.Path(path).name})"

        data["purpose"] = purpose[:500]

        # Field-by-field grounding
        for field in ("symbols", "dependencies", "side_effects", "risks", "tests", "keywords"):
            original = data.get(field, [])
            if not isinstance(original, list):
                original = []
            baseline_values = baseline.get(field)
            known = {
                value.casefold() for value in baseline_values if isinstance(value, str) and value.strip()
            } if isinstance(baseline_values, list) else set()
            field_ev = evidence_by_field.get(field, [])
            grounded_items: list[str] = []
            seen_items: set[str] = set()

            # Always preserve deterministic baseline facts first (only if true deterministic fact)
            is_deterministic = baseline.get("epistemic_class") in {"deterministic_fact", "source_verified_fact"}
            if is_deterministic and isinstance(baseline_values, list):
                for val in baseline_values:
                    if isinstance(val, str) and val.strip() and val.casefold() not in seen_items:
                        grounded_items.append(val.strip())
                        seen_items.add(val.casefold())

            # Evaluate model-added values
            for val in original:
                if not isinstance(val, str) or not val.strip():
                    continue
                val_clean = val.strip()
                val_lower = val_clean.casefold()
                if val_lower in seen_items:
                    continue

                is_supported = False
                if val_lower in known:
                    is_supported = True
                elif field in ("symbols", "dependencies"):
                    # For symbols/deps: must appear in source text or in an evidence quote
                    if val_lower in source_folded or any(val_lower in ev["quote"].casefold() for ev in field_ev):
                        is_supported = True
                elif field in ("side_effects", "risks"):
                    # For risks/side-effects: semantic summaries are supported if evidence quote exists,
                    # or if they cite an API/symbol/keyword present in source
                    if field_ev or any(sym in val_lower for sym in known_symbols) or any(
                        kw in source_folded for kw in ("write", "read", "open", "socket", "lock", "exec", "eval", "delete", "post", "get") if kw in val_lower
                    ):
                        is_supported = True
                elif field == "tests":
                    if val_lower in source_folded or "test" in val_lower or field_ev:
                        is_supported = True
                elif field == "keywords":
                    if val_lower in source_folded or val_lower in path.casefold() or val_lower in purpose.casefold() or field_ev:
                        is_supported = True

                if is_supported:
                    grounded_items.append(val_clean)
                    seen_items.add(val_lower)

            data[field] = grounded_items

        ext = services_module.Path(path).suffix.lower()
        if ext in (".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".xml", ".svg", ".sql"):
            data["symbols"] = []
            data["dependencies"] = []
        data["evidence"] = valid_evidence
        if data.get("process_flow") is not None:
            try:
                from .repo_plan.schema_validation import RepoPlanError
                from .repo_knowledge_graph import validate_process_flow
                validate_process_flow(data["process_flow"])
            except RepoPlanError:
                data.pop("process_flow", None)
            if not evidence_by_field.get("process_flow"):
                data.pop("process_flow", None)
        rule_values = {
            str(item["value"]).strip().casefold()
            for item in evidence_by_field.get("business_rules", [])
            if str(item.get("value", "")).strip()
        }
        raw_rules = data.get("business_rules", [])
        data["business_rules"] = list(dict.fromkeys(
            rule.strip() for rule in raw_rules
            if isinstance(rule, str) and rule.strip() and rule.strip().casefold() in rule_values
        ))[:12] if isinstance(raw_rules, list) else []
        # A quotation is provenance for reviewed model output, not proof of its
        # meaning or calibration. Keep all generated claims provisional and
        # omit confidence because no independent calibration is available.
        data["epistemic_class"] = "llm_draft"
        data.pop("confidence", None)
        try:
            from .preprocess_ast import extract_ast_symbol_chunks, enrich_card_with_ast_symbols
            chunks = extract_ast_symbol_chunks(path, source_text)
            if chunks:
                data = enrich_card_with_ast_symbols(data, chunks)
        except Exception:
            pass

        # The model card passed its own schema before this host-side merge.
        # Adding parser facts or AST names must not make an otherwise grounded
        # draft fail the persisted card schema. Keep exact representable values
        # only; the full names and paths remain in the source/facts/AST indexes.
        from .ollama import RepetitionWatchdog
        for field in ("symbols", "dependencies", "side_effects", "risks", "tests", "keywords"):
            rule = services_module.CARD_SCHEMA["properties"][field]
            items = rule["items"]
            max_items = rule["maxItems"]
            if not isinstance(items, dict) or not isinstance(max_items, int):
                raise TypeError(f"Invalid list schema for card field {field}")
            max_length = items["maxLength"]
            values = []
            seen = set()
            for value in data[field]:
                if (not isinstance(value, str) or not value.strip()
                        or len(value) > max_length
                        or value.casefold() in seen
                        or RepetitionWatchdog(max_repeat=3).push(value)):
                    continue
                values.append(value)
                seen.add(value.casefold())
                if len(values) >= max_items:
                    break
            data[field] = values
        return data

    def _store_file_card(self, root: str, item: sqlite3.Row, card_key: str, data: dict[str, Any], model: str,
                         expected_hash: str | None = None, *, enrichment_claim: _FileCardClaim | None = None,
                         expected_snapshot: dict[str, Any] | None = None) -> bool:
        from . import preprocess as services_module
        from .preprocess_inventory import _inventory_current

        now = services_module.time.time()

        def store(con: sqlite3.Connection) -> bool:
            if expected_snapshot is not None and (
                expected_snapshot["root"] != root
                or not _inventory_current(con, expected_snapshot, expected_snapshot.get("inventory_request_generation"))
            ):
                return False
            source_hash = expected_hash or str(item["content_hash"])
            current = con.execute(
                "SELECT * FROM file_refs WHERE root=? AND path=?",
                (root, str(item["path"])),
            ).fetchone()
            if current is None or str(current["content_hash"]) != source_hash:
                return False
            # A watcher leaves the previous digest in place until the next hash pass.
            if "needs_hash" in current.keys():
                if current["needs_hash"] != 0:
                    return False
            elif expected_snapshot is not None or enrichment_claim is not None or expected_hash is not None:
                return False
            if enrichment_claim is not None and (
                enrichment_claim.content_hash != source_hash
                or not self._finish_file_card_claim(con, enrichment_claim, success=True)
            ):
                return False
            con.execute(
                "INSERT OR REPLACE INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,COALESCE((SELECT hits FROM content_cards WHERE card_key=?),0))",
                (card_key, source_hash, model, services_module.PREPROCESS_ANALYZER_VERSION, services_module.json_dumps(data, ensure_ascii=False), now, now, card_key),
            )
            con.execute("UPDATE file_refs SET card_key=?,updated_at=? WHERE root=? AND path=? AND content_hash=?",
                         (card_key, now, root, item["path"], source_hash))
            return True

        stored = bool(self._write_retry(store))
        if stored:
            self._capture_preprocessing_training_example(
                root, item, card_key, data, model, expected_hash or str(item["content_hash"])
            )
        return stored

    def _capture_preprocessing_training_example(
        self, root: str, item: sqlite3.Row, card_key: str, data: dict[str, Any],
        model: str, source_hash: str,
    ) -> dict[str, str] | None:
        """Persist only consented, bounded, source-current file-card candidates."""
        pipeline = getattr(self, "model_pipeline", None)
        capture_cfg = self.config.get("training_capture", {}) if isinstance(self.config, dict) else {}
        if (pipeline is None or not isinstance(capture_cfg, dict)
                or capture_cfg.get("enabled") is not True or capture_cfg.get("mode") != "personal"):
            return None
        from .laya_training_collector import (
            _SENSITIVE_FILENAME,
            _canonical_personal_root,
            _excluded_components,
        )
        from .training_capture import capture_payload_is_safe
        import hashlib
        from pathlib import Path
        try:
            scope = _canonical_personal_root(root)
            allowed_roots = {
                _canonical_personal_root(candidate)
                for candidate in capture_cfg.get("personal_roots", [])
                if isinstance(candidate, (str, Path)) and str(candidate).strip()
            }
        except (OSError, TypeError, ValueError):
            return None
        if not scope or scope not in allowed_roots:
            return None
        from contextlib import closing
        from . import preprocess as services_module
        try:
            with closing(self._read_connection(
                deadline=services_module.time.monotonic() + 0.25,
            )) as con:
                registered = con.execute(
                    "SELECT 1 FROM projects WHERE root=? AND paused=0 "
                    "AND COALESCE(last_error,'')!='project_cleanup_pending' LIMIT 1",
                    (scope,),
                ).fetchone()
        except Exception:
            return None
        if registered is None:
            return None
        if (not isinstance(source_hash, str) or len(source_hash) != 64
                or any(ch not in "0123456789abcdef" for ch in source_hash)
                or not isinstance(model, str) or not model.strip()):
            return None
        relative = Path(str(item["path"]))
        if (relative.is_absolute() or not relative.parts
                or any(part in ("", ".", "..") for part in relative.parts)
                or _excluded_components(relative.parts)
                or _SENSITIVE_FILENAME.search(relative.stem)):
            return None
        root_path = Path(scope)
        try:
            source_path = (root_path / relative).resolve(strict=True)
            resolved_relative = source_path.relative_to(root_path)
            if (resolved_relative != relative
                    or _excluded_components(resolved_relative.parts)
                    or _SENSITIVE_FILENAME.search(resolved_relative.stem)):
                return None
            if source_path.stat().st_size > 16_384:
                return None
            raw_source = source_path.read_bytes()
            if (len(raw_source) > 16_384
                    or hashlib.sha256(raw_source).hexdigest() != source_hash):
                return None
            import re

            original_text = raw_source.decode("utf-8")
            newline_styles = "".join(
                "C" if ending == "\r\n" else "R" if ending == "\r" else "L"
                for ending in re.findall(r"\r\n|\r|\n", original_text)
            )
            source_text = original_text.replace("\r\n", "\n").replace("\r", "\n")
        except (OSError, UnicodeDecodeError, ValueError):
            return None
        source_id = hashlib.sha256((scope + "\\0" + relative.as_posix()).encode("utf-8")).hexdigest()
        from .retrieval_candidates import RETRIEVAL_GROUP_ID_SCHEME, retrieval_project_group_id
        try:
            group_id = retrieval_project_group_id(scope)
        except (OSError, ValueError):
            return None
        from . import preprocess as services_module
        sample = {
            "input": {"source": source_text},
            "result": data,
            "task_types": ["preprocessing"],
            "contract_version": "file-card:" + str(services_module.PREPROCESS_ANALYZER_VERSION),
            "group_id": group_id,
            "provenance": {
                "source": "preprocess_file_card",
                "group_id_scheme": RETRIEVAL_GROUP_ID_SCHEME,
                "source_id": source_id,
                "source_sha256": source_hash,
                "source_newline_styles": newline_styles,
                "card_key": card_key,
                "model_version": model,
            },
            "quality": {"status": "unreviewed"},
        }
        if not capture_payload_is_safe(sample):
            return None
        try:
            saved = pipeline.record(sample, capture_authorized=True)
            queued = pipeline.enqueue_teacher(
                saved["record_id"], "preprocessing", capture_authorized=True
            )
            return {"record_id": saved["record_id"], "queue_id": queued["queue_id"]}
        except (KeyError, OSError, sqlite3.Error, TypeError, ValueError, RuntimeError):
            return None

    def _record_model_failure_trace(
        self, model: str, prompt: str, system: str, schema: Any,
        max_tokens: int, source: str, failure: Any,
    ) -> None:
        from . import preprocess as services_module
        store = getattr(self, "debug_traces", None)
        if store is None or getattr(store, "enabled", False) is not True:
            return
        details = failure if isinstance(failure, dict) else {
            "error": str(failure), "error_type": type(failure).__name__,
        }
        try:
            trace_id = store.start(
                kind="preprocess", agent="local-ai-preprocessor", action=source,
                source="preprocess", model=model,
                initial_event=("request_received", {"source": source}),
            )
            if not trace_id:
                return
            request = {
                "model": model, "prompt": prompt, "system": system,
                "format": schema, "options": {"num_predict": int(max_tokens)},
            }
            store.update(trace_id, effective_payload=request)
            store.event(trace_id, "model_request", request)
            store.event(trace_id, "failed", details)
            store.finish(
                trace_id, state="failed",
                error=str(details.get("error") or details.get("error_type") or "preprocessing model failed"),
            )
        except Exception as exc:
            services_module.logger.warning("Preprocessing model failure trace could not be saved (%s)", type(exc).__name__)

    @staticmethod
    def _module_for(path: str) -> str:
        parts = path.replace("\\", "/").split("/")
        return parts[0] if len(parts) > 1 else "<root>"

    def _modules_needing_card(self, root: str, *, prefix_limit: int | None = None,
                              needed_limit: int | None = None) -> list[tuple[str, str, list[dict[str, Any]]]]:
        """Return the sorted changed modules, optionally bounded by the current work batch."""
        from . import preprocess as services_module
        if needed_limit is not None and needed_limit <= 0:
            return []
        card_limit = int(self.cfg.get("module_max_files", 80)) if prefix_limit is None else prefix_limit
        compact = prefix_limit is not None and card_limit >= 0

        def group_rows(rows: list[sqlite3.Row]) -> dict[str, list[sqlite3.Row]]:
            groups: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                if path_file_card_identity_matches(
                    str(row["card_key"]), str(row["content_hash"]), str(row["model"]), root, str(row["path"]),
                ):
                    groups.setdefault(self._module_for(str(row["path"])), []).append(row)
            return groups

        payloads: dict[str, Any] = {}
        payloads_required = False
        with self._db_lock, services_module.closing(self._connect()) as con:
            if compact:
                # Revision metadata and bounded payload reads must describe the
                # same SQLite snapshot, even if an editor publishes a new card.
                con.execute("BEGIN")
                # For small roots the original joined page is already the whole
                # input, with no second query. Larger roots keep these exact
                # first rows and seek the metadata-only suffix by primary key.
                probe_limit = min(1024, max(64, card_limit * 16)) if card_limit else 0
                rows = []
                if probe_limit:
                    rows = con.execute(
                        """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model,c.analyzer_version FROM file_refs f
                           LEFT JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.card_key IS NOT NULL
                           ORDER BY f.path LIMIT ?""", (root, probe_limit + 1),
                    ).fetchall()
                if not probe_limit or len(rows) > probe_limit:
                    payloads_required = True
                    payloads.update((str(r["card_key"]), r["card_json"]) for r in rows)
                    after_path = " AND f.path>?" if rows else ""
                    args = (root, rows[-1]["path"]) if rows else (root,)
                    rows.extend(con.execute(
                        """SELECT f.path,f.content_hash,f.card_key,c.model,c.analyzer_version FROM file_refs f
                           LEFT JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.card_key IS NOT NULL"""
                        + after_path + " ORDER BY f.path", args,
                    ).fetchall())
            else:
                rows = con.execute(
                    """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model,c.analyzer_version FROM file_refs f
                       LEFT JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.card_key IS NOT NULL ORDER BY f.path""",
                    (root,),
                ).fetchall()
            existing = {r["module"]: r["revision_hash"] for r in con.execute("SELECT module,revision_hash FROM module_cards WHERE root=?", (root,)).fetchall()}
            if payloads_required:
                groups = group_rows(rows)
                keys = list(dict.fromkeys(str(row["card_key"]) for group in groups.values() for row in group[:card_limit]
                                          if str(row["card_key"]) not in payloads))
                for batch in services_module.sqlite_batches(keys):
                    placeholders = ",".join("?" for _ in batch)
                    payloads.update((str(r["card_key"]), r["card_json"]) for r in con.execute(
                        f"SELECT card_key,card_json FROM content_cards WHERE card_key IN ({placeholders})", batch,
                    ))
        if not payloads_required:
            groups = group_rows(rows)

        from .preprocess_controls import structured_synthesis_disabled
        synthesis_disabled = structured_synthesis_disabled(self)
        needed: list[tuple[str, str, list[dict[str, Any]]]] = []
        for module, group in sorted(groups.items()):
            cards = []
            for row in group[:card_limit] if compact else group:
                raw_card = payloads.get(str(row["card_key"])) if payloads_required else row["card_json"]
                try:
                    card = services_module.json.loads(raw_card or "{}")
                except (TypeError, ValueError, RecursionError):
                    card = {}
                if (isinstance(card, dict) and row["model"] == "deterministic-stub"
                        and row["analyzer_version"] != services_module.PREPROCESS_ANALYZER_VERSION):
                    card["epistemic_class"] = "unknown"
                cards.append({"path": row["path"], "hash": row["content_hash"], "card": card if isinstance(card, dict) else {}})
            revision = services_module.stable_hash({
                "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
                "files": [(row["path"], row["content_hash"]) for row in group],
                "cards": [x["card"] for x in cards[:card_limit]],
                "synthesis_disabled": synthesis_disabled,
            })
            if existing.get(module) != revision:
                needed.append((module, revision, cards))
                # Only changed modules consume a slot. Earlier current modules
                # must still compare their exact revision, but later modules
                # cannot be dispatched by this microstep. The next step reads
                # its own fresh SQLite snapshot; no cross-step cache is used.
                if needed_limit is not None and len(needed) >= needed_limit:
                    break
        return needed

    def _store_module_card(self, root: str, module: str, revision: str, module_data: dict[str, Any],
                           *, expected_snapshot: dict[str, Any] | None = None) -> bool:
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect()) as con, services_module.write_transaction(
            con, max_duration_seconds=5.0, rollback_label="preprocessor module card",
        ):
            if expected_snapshot is not None and (
                expected_snapshot["root"] != root or not _card_step_current(con, expected_snapshot)
            ):
                return False
            con.execute(
                "INSERT OR REPLACE INTO module_cards(root,module,revision_hash,card_json,updated_at) VALUES(?,?,?,?,?)",
                (root, module, revision, services_module.json_dumps(module_data, ensure_ascii=False), services_module.time.time()),
            )
            return True

    def _refresh_deferred_card_summaries(self, row: dict[str, Any]) -> bool:
        if self._project_phase_allowed(str(row["root"]), "modules"):
            return self._step_module(row)
        return self._step_project(row)

    def _finish_project_card_step(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        guard = _card_step_guard(row)
        if row.get("phase") == "file_card_enrichment" or row.get("_finish_enrichment"):
            completed_at = services_module.time.time()
            interval = max(30, int(self.cfg.get("auto_recheck_seconds", 1800)))
            return self._set_project(root, phase="complete", status="complete", force_refresh=0,
                                     last_complete_at=completed_at, next_check_at=completed_at + interval, **guard)
        return self._set_project(root, phase="hot_queries", **guard)

    def _obsolete_module_names(self, con: sqlite3.Connection, root: str, names: set[str]) -> set[str]:
        remaining = names.copy()
        if remaining:
            for ref in con.execute("SELECT path FROM file_refs WHERE root=?", (root,)):
                remaining.discard(self._module_for(str(ref[0])))
                if not remaining:
                    break
        return remaining

    def _prune_obsolete_module_cards(self, con: sqlite3.Connection, root: str, names: set[str]) -> bool:
        if self._obsolete_module_names(con, root, names) != names:
            return False
        con.executemany("DELETE FROM module_cards WHERE root=? AND module=?",
                        [(root, module) for module in sorted(names)])
        return True

    def _hot_queries(self) -> list[str]:
        configured = self.cfg.get("hot_queries")
        if isinstance(configured, list) and configured:
            return [str(x) for x in configured]
        return [
            "architecture entry points core modules dependencies",
            "tests validation lint static analysis build",
            "configuration environment startup bootstrap",
            "API routes controllers endpoints handlers",
            "database schema models persistence transactions",
            "authentication authorization permissions security",
            "errors exceptions retries recovery logging",
            "concurrency async threads locks queues background jobs",
        ]

    def _repair_attached_file_cards(self, con: sqlite3.Connection, now: float) -> tuple[str, str]:
        from . import preprocess as services_module
        cursor = getattr(self, "_file_card_repair_cursor", ("", ""))
        batch_size = 512
        rows = con.execute(
            """SELECT f.root,f.path,f.content_hash,f.card_key,c.content_hash AS cached_hash,
                      c.card_json,c.analyzer_version,c.model
               FROM file_refs f JOIN projects p ON p.root=f.root
               LEFT JOIN content_cards c ON c.card_key=f.card_key
               WHERE (f.root,f.path)>(?,?) AND f.card_key IS NOT NULL
                 AND f.needs_hash=0 AND f.content_hash<>''
                 AND p.phase='complete' AND p.status='complete' AND p.paused=0
               ORDER BY f.root,f.path LIMIT ?""",
            (*cursor, batch_size),
        ).fetchall()
        model = self._configured_preprocessing_model()
        damaged = []
        for row in rows:
            try:
                data = services_module.json.loads(row["card_json"])
            except (TypeError, ValueError, RecursionError):
                data = None
            valid = row["cached_hash"] == row["content_hash"] and isinstance(data, dict)
            if valid and not path_file_card_identity_matches(
                str(row["card_key"]), str(row["content_hash"]), str(row["model"]),
                str(row["root"]), str(row["path"]),
            ):
                valid = False
            if valid and row["model"] == "deterministic-stub":
                valid = (
                    row["analyzer_version"] == services_module.PREPROCESS_ANALYZER_VERSION
                    and self._valid_enriched_file_card(data)
                    and data.get("epistemic_class") == "deterministic_fact"
                )
            elif valid and model and row["model"] not in DETERMINISTIC_FILE_CARD_MODELS:
                valid = (
                    row["analyzer_version"] == services_module.PREPROCESS_ANALYZER_VERSION
                    and self._valid_grounded_file_card(data)
                )
            if not valid:
                damaged.append((row["root"], row["path"], row["content_hash"], row["card_key"]))
        if damaged:
            rejected = []
            for ref in damaged:
                cur = con.execute(
                    "UPDATE file_refs SET card_key=NULL,updated_at=? WHERE root=? AND path=? AND content_hash=? AND card_key=?",
                    (now, *ref),
                )
                if cur.rowcount:
                    rejected.append(ref)
            if rejected:
                con.executemany(
                    "DELETE FROM module_cards WHERE root=? AND module=?",
                    [(root, self._module_for(path)) for root, path, *_ in rejected],
                )
                con.executemany(
                    "DELETE FROM project_cards WHERE root=?",
                    [(root,) for root in sorted({ref[0] for ref in rejected})],
                )
            con.executemany(
                """UPDATE projects SET phase='files',status='queued',retry_after=0,next_check_at=?,updated_at=?,last_error=NULL
                   WHERE root=? AND phase='complete' AND status='complete' AND paused=0""",
                [(now, now, root) for root in sorted({ref[0] for ref in rejected})],
            )
        if len(rows) < batch_size:
            return "", ""
        return rows[-1]["root"], rows[-1]["path"]

    @staticmethod
    def _matching_module_cards(
        modules: list[tuple[str, str, dict[str, Any]]], terms: set[str], limit: int,
    ) -> list[dict[str, Any]]:
        scored: list[tuple[int, dict[str, Any]]] = []
        for name, text, card in modules:
            score = sum(2 for term in terms if term in name) + sum(1 for term in terms if term in text)
            if score:
                scored.append((score, card))
        scored.sort(key=lambda item: -item[0])
        return [card for _, card in scored[:limit]]
