from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
import contextvars
import math
import time
from typing import Any, Iterator

from .deterministic_intent_classification import deterministic_query_cache_identity
from .execution_admission import request_budgeted
from .features import feature_allowed
from .request_budget import BudgetExceededError, current_execution_budget
from .auxiliary_execution import (
    AuxiliaryAdmissionError, auxiliary_boundary, auxiliary_call, auxiliary_preflight,
    auxiliary_timeout, auxiliary_tokens, check_auxiliary_budget,
)


def _observed_ollama_embedding_digest(runtime: Any, model: str) -> str | None:
    try:
        digest = runtime.model_digest(model, force_refresh=True)
    except BudgetExceededError:
        raise
    except Exception:
        return None
    return _normalize_ollama_embedding_digest(digest)


def _normalize_ollama_embedding_digest(value: Any) -> str | None:
    digest = value.removeprefix("sha256:").lower() if isinstance(value, str) else ""
    return digest if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest) else None


def _ollama_embedding_dimension(vectors: Any, count: int, expected: int | None) -> int | None:
    if not isinstance(vectors, list) or len(vectors) != count or not vectors:
        return None
    dimension = expected
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            return None
        if dimension is None:
            dimension = len(vector)
        if len(vector) != dimension:
            return None
        try:
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
                return None
        except OverflowError:
            return None
    return dimension


def _snapshot_unobserved_paths(result: dict[str, Any]) -> list[str]:
    return sorted({
        item.get("path") for item in result.get("unavailable_patch_scopes", [])
        if isinstance(item, dict) and item.get("reason") in {"analysis_budget", "recheck_budget"}
        and isinstance(item.get("path"), str)
    })


def _snapshot_session_create_error(exc: Exception) -> dict[str, Any]:
    capacity_limited = (
        isinstance(exc, ValueError)
        and str(exc) == "Git snapshot session limit reached for this repository"
    )
    return {
        "success": False, "error": str(exc), "status_code": 503 if capacity_limited else 500,
        "terminal": not capacity_limited, "retryable": capacity_limited, "commit_ready": False,
    }


def _snapshot_path_records(result: dict[str, Any], pending_paths: set[str]) -> Iterator[dict[str, Any]]:
    scopes: dict[str, list[dict[str, Any]]] = {}
    for item in result.get("unavailable_patch_scopes", []):
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            scopes.setdefault(item["path"], []).append(item)
    count = 0
    for cluster in result.get("clusters", []):
        files = cluster.get("files", [])
        if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], str):
            raise ValueError("Git snapshot path group is not independently addressable")
        path = files[0]
        has_atoms = bool(cluster.get("observed_atom_ids")) or bool(_snapshot_atoms_by_path({"clusters": [cluster]}).get(path))
        count += 1
        yield {
            "path": path, "cluster": cluster, "unavailable_patch_scopes": scopes.get(path, []),
            "capture_pending": path in pending_paths,
            "revalidation_pending": has_atoms,
            "capture_attempts": 0, "revalidation_attempts": 0,
        }
    if count != int(result.get("inventory_file_count", count)):
        raise ValueError("Git snapshot path inventory is incomplete")


def _snapshot_records_result(result: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    result["clusters"] = [record["cluster"] for record in records if isinstance(record.get("cluster"), dict)]
    result["unavailable_patch_scopes"] = [
        item for record in records for item in record.get("unavailable_patch_scopes", [])
    ]
    return result


def _snapshot_record_atoms(record: dict[str, Any]) -> set[str]:
    path = record.get("path")
    return set(_snapshot_atoms_by_path({"clusters": [record.get("cluster", {})]}).get(path, ()))


def _snapshot_atoms_by_path(result: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    found: dict[str, list[str]] = {}
    for cluster in result.get("clusters", []):
        for change in cluster.get("changes", []):
            path = change.get("path")
            if not isinstance(path, str):
                continue
            atom_ids = sorted(
                f"{atom.get('scope', '')}:{atom.get('atom_id')}" for atom in change.get("atoms", [])
                if isinstance(atom, dict) and isinstance(atom.get("atom_id"), str)
            )
            if atom_ids:
                found[path] = atom_ids
    return {path: tuple(ids) for path, ids in found.items()}


def _finalize_snapshot_result(
    result: dict[str, Any], *, projection_state: dict[str, Any],
) -> dict[str, Any]:
    plan = dict(projection_state["dependency_plan"])
    if plan.get("group_details_available") is not True:
        raise ValueError("Git snapshot dependency annotations are incomplete")
    plan["group_details_available"] = True
    plan["group_details_mode"] = "details"
    result["dependency_plan"] = plan

    path_count = int(projection_state["path_count"])
    if path_count != int(result.get("inventory_file_count", -1)):
        raise RuntimeError("Git snapshot path inventory is incomplete")
    unavailable_count = int(projection_state["unavailable_count"])
    complete = unavailable_count == 0 and path_count == result.get("total_files", 0)
    result["patch_coverage_complete"] = unavailable_count == 0
    result["git_visible_observation_complete"] = bool(complete)
    result["commit_ready"] = False
    result["verification_status"] = "unknown"
    result["summary"] = f"{path_count} changed file(s), {path_count} proposed component group(s)"

    result["observed_change_set_id"] = projection_state["identity_digest"]
    return result


def _advance_snapshot_projection(database, session_id: str, state: dict[str, Any]) -> bool:
    import hashlib
    import json

    from .change_atoms import identity
    from .change_snapshot_sessions import MAX_REVALIDATION_PAGE_PATHS, read_path_page

    cursor = state["cursor"]
    page = read_path_page(database, session_id=session_id, after_path=cursor,
                          limit=MAX_REVALIDATION_PAGE_PATHS)
    if not page:
        return True
    digest = bytes.fromhex(state["identity_digest"])
    for record in page:
        cluster = record.get("cluster")
        if not isinstance(cluster, dict):
            raise RuntimeError("Git snapshot path record has no finalized group")
        state["path_count"] += 1
        state["unavailable_count"] += len(record.get("unavailable_patch_scopes", []))
        for change in cluster.get("changes", []):
            path = change.get("path")
            atoms = sorted(
                f"{atom.get('scope', '')}:{atom.get('atom_id')}" for atom in change.get("atoms", [])
                if isinstance(atom, dict) and isinstance(atom.get("atom_id"), str)
            )
            if isinstance(path, str) and atoms:
                encoded = json.dumps(identity(path, *atoms), ensure_ascii=True, separators=(",", ":")).encode("ascii")
                digest = hashlib.sha256(digest + len(encoded).to_bytes(8, "big") + encoded).digest()
        state["cursor"] = record["path"]
    state["identity_digest"] = digest.hex()
    return False


def _new_snapshot_projection(result: dict[str, Any], dependency_plan: dict[str, Any]) -> dict[str, Any]:
    import hashlib
    import json

    identity_header = json.dumps(
        ["observed-change-set-v4", result.get("root", ""), result.get("snapshot_fingerprint", "")],
        ensure_ascii=True, separators=(",", ":"),
    ).encode("ascii")
    return {
        "cursor": "", "dependency_plan": dependency_plan,
        "identity_digest": hashlib.sha256(identity_header).hexdigest(),
        "path_count": 0, "unavailable_count": 0,
    }

import copy
import keyword
from os.path import abspath
import re
import sqlite3
import stat
import threading
from .cache import (
    stable_hash,
)
from .process_utils import (
    canonical_root,
    hidden_run_kwargs,
    run_hidden,
)
from .scheduler import (
    SchedulerAdmissionTimeoutError,
    SchedulerCancelledError,
    SchedulerTimeoutError,
)
from .search_pagination import (
    MAX_PAGE_SIZE,
    MAX_PAGE_WINDOW,
    pagination_bounds_error,
)
from .service_cancellation import (
    _LinkedCancelEvent,
)
from .service_helpers import (
    logger,
)
from pathlib import (
    Path,
)


# Fallback for non-native embedding adapters. Native models own their
# bounded startup, inference and device admission directly.
_EMBEDDING_LOAD_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hub-embedding")
_EMBEDDING_LOAD_CAPACITY = threading.BoundedSemaphore(1)
# A completed future may invoke its callback inline while add_done_callback is
# called below, so the callback must be able to reacquire this lock.
_EMBEDDING_LOAD_LOCK = threading.RLock()
_EMBEDDING_LOADS: dict[str, Future[Any]] = {}


class ServiceRepositoryMixin:
    def _encode_embedding_bounded(
        self, texts: list[str], *, model: str, query: bool, priority: int, wait_timeout: float, _selected_embedder: Any = None,
    ) -> dict[str, Any]:
        owner = self.embeddings if _selected_embedder is None else _selected_embedder
        try:
            bounded_wait = max(0.0, auxiliary_timeout(float(wait_timeout)))
        except BudgetExceededError as error:
            return {**error.result(), "request_not_sent": True, "operation_not_started": True}
        if bounded_wait <= 0:
            return {"success": False, "error_code": "embedding_wait_timeout", "timed_out": True,
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False}
        from .embeddings import EmbeddingModel

        # The native model owns startup, inference, cancellation and device
        # admission already. Its shared worker can serve independent budgets;
        # wrapping it in the single outer worker would reject other callers.
        if isinstance(owner, EmbeddingModel):
            if current_execution_budget() is not None:
                return owner.encode(texts, query=query, priority=priority,
                                              wait_timeout_seconds=bounded_wait)
            # Portable callers still need the same bounded model-owned path.
            from .request_budget import ExecutionBudget, execution_budget_scope

            budget = ExecutionBudget.from_request(owner.config, action="auxiliary_inference")
            with execution_budget_scope(budget):
                return owner.encode(texts, query=query, priority=priority,
                                              wait_timeout_seconds=bounded_wait)

        wait_deadline = time.monotonic() + bounded_wait
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        from .async_jobs import capture_job_cancellation
        from .monotonic_deadline import current_deadline

        cancellation = CURRENT_REQUEST_CANCEL_EVENT.get()
        job_cancel = capture_job_cancellation()
        request_deadline = current_deadline()
        # The outer worker owns a copied context. Share it only within
        # the same cancellation scope; the model shares physical work.
        key = stable_hash({
            "service": id(self), "embedder": id(owner), "model": model,
            "cancel_scope": id(cancellation) if cancellation is not None else None,
            "job_scope": id(job_cancel) if job_cancel is not None else None,
            "deadline_scope": id(request_deadline) if request_deadline is not None else None,
            "wait_timeout": wait_timeout,
            "texts": texts, "query": query,
            "budget": current_execution_budget().budget_id if current_execution_budget() is not None else "",
        })
        with _EMBEDDING_LOAD_LOCK:
            future = _EMBEDDING_LOADS.get(key)
            if future is None:
                if not _EMBEDDING_LOAD_CAPACITY.acquire(blocking=False):
                    return {
                        "success": False, "error_code": "embedding_busy",
                        "error": "Embedding workers are busy",
                        "operation_not_started": True, "retryable": True, "terminal": False,
                    }
                try:
                    future = _EMBEDDING_LOAD_EXECUTOR.submit(
                        contextvars.copy_context().run, owner.encode, texts,
                        query=query, priority=priority, wait_timeout_seconds=wait_timeout,
                    )
                except Exception:
                    _EMBEDDING_LOAD_CAPACITY.release()
                    raise
                _EMBEDDING_LOADS[key] = future

                def forget_finished(done: Future[Any]) -> None:
                    with _EMBEDDING_LOAD_LOCK:
                        if _EMBEDDING_LOADS.get(key) is done:
                            _EMBEDDING_LOADS.pop(key, None)
                    _EMBEDDING_LOAD_CAPACITY.release()

                future.add_done_callback(forget_finished)

        if request_deadline is not None:
            wait_deadline = min(wait_deadline, request_deadline.deadline)
        try:
            while True:
                if ((cancellation is not None and cancellation.is_set())
                        or (job_cancel is not None and job_cancel())):
                    not_started = future.cancel()
                    done = future.done()
                    return {"success": False, "cancelled": True, "terminal": done,
                            "retryable": False, "outcome_unknown": not done,
                            "cleanup_unconfirmed": not done, "operation_not_started": not_started,
                            "request_not_sent": not_started}
                check_auxiliary_budget("embedding worker wait")
                try:
                    result = future.result(timeout=min(0.05, max(0.0, wait_deadline - time.monotonic())))
                    check_auxiliary_budget("embedding worker result")
                    break
                except FutureTimeout:
                    # The worker may itself raise TimeoutError. It is the same
                    # exception type as a wait timeout, so inspect the future
                    # before polling again.
                    if future.done():
                        try:
                            result = future.result()
                            check_auxiliary_budget("embedding worker result")
                            break
                        except FutureTimeout:
                            return {
                                "success": False, "error_code": "embedding_execution_timeout",
                                "error": "embedding execution timed out", "timed_out": True,
                                "outcome_unknown": True, "terminal": False, "retryable": False,
                            }
                    if time.monotonic() >= wait_deadline:
                        raise
        except BudgetExceededError as error:
            not_started = future.cancel()
            done = future.done()
            result = error.result()
            if not done:
                result.pop("operation_not_started", None)
                result.pop("request_not_sent", None)
            return {**result, "outcome_unknown": not done, "cleanup_unconfirmed": not done,
                    "terminal": done, "retryable": False,
                    **({"operation_not_started": True, "request_not_sent": True} if not_started else {}),
                    **({"timed_out": True} if error.reason.startswith("deadline") else {}),
                    **({"cancelled": True} if error.reason == "cancelled" else {})}
        except FutureTimeout:
            not_started = future.cancel()
            done = future.done()
            return {
                "success": False, "error_code": "embedding_wait_timeout",
                "error": "Embedding wait timed out", "timed_out": True,
                "outcome_unknown": not done, "cleanup_unconfirmed": not done,
                "retryable": False, "terminal": done,
                **({"operation_not_started": True, "request_not_sent": True} if not_started else {}),
            }
        return result if isinstance(result, dict) else {"success": False, "error": "embedding failed"}

    @request_budgeted
    def embed(self, texts: list[str], *, priority: int = 3, query: bool = False,
              background: bool | None = None, wait_timeout: float | None = None,
              cancel_event: threading.Event | None = None,
              _embedding_operation: str | None = None,
              language: str | None = None,
              execution_budget: dict[str, Any] | None = None,
              _selected_embedder: Any = None) -> dict[str, Any]:
        owner = getattr(self, "embeddings", None) if _selected_embedder is None else _selected_embedder
        if _selected_embedder is not None and (
                owner is not getattr(self, "_structural_embedding_model", None)
                or not self._structural_embedding_route_matches(owner)):
            return {"success": False, "error_code": "embedding_route_unowned",
                    "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}
        dispatch = lambda: self._embed_with_owner(texts, priority=priority, query=query,
            background=background, wait_timeout=wait_timeout, cancel_event=cancel_event,
            _embedding_operation=_embedding_operation, language=language, _selected_embedder=_selected_embedder)
        run_route = getattr(self, "_run_embedding_route", None)
        # Empty/invalid/cancelled calls cannot trigger a model handoff.
        operation_valid = (_embedding_operation is None or
                           _embedding_operation == ("query" if query is True else "document" if query is False else None))
        no_dispatch = not texts or not operation_valid or (cancel_event is not None and cancel_event.is_set())
        if not no_dispatch:
            configured = self.config if _selected_embedder is None else owner.config
            from .nomic_contract import NOMIC_V2_MOE_MODEL
            from .nomic_managed_retrieval import active_nomic_retrieval_route
            from .nomic_candidate_execution import native_nomic_candidate_required
            models = configured.get("models", {}) if isinstance(configured, dict) else {}
            selected = models.get("embedding", NOMIC_V2_MOE_MODEL) if isinstance(models, dict) else None
            if not isinstance(selected, str) or not selected.strip() or "\x00" in selected:
                return {"success": False, "degraded": True, "error_code": "embedding_route_unavailable",
                        "error": "No valid embedding model is configured.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False}
            if selected.strip() != NOMIC_V2_MOE_MODEL:
                return {"success": False, "error_code": "nomic_only_embedding_required",
                        "candidate_only": True, "production_authorized": False, "fallback": False,
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False}
            route = active_nomic_retrieval_route(
                configured, operation="query" if query is True else "document" if query is False else "",
                language=language,
            )
            if (_selected_embedder is not None or owner is None or owner.config is not configured
                    or route is None):
                return native_nomic_candidate_required()
            return self._run_managed_nomic_retrieval(
                texts, query=query, priority=priority, wait_timeout=wait_timeout,
                cancel_event=cancel_event, language=language)
        result = (run_route(owner, dispatch, wait_timeout=wait_timeout)
                  if callable(run_route) and not no_dispatch else dispatch())
        if _selected_embedder is not None and texts and isinstance(result, dict) and result.get("success") is True:
            models = owner.config["models"]
            digest = result.get("model_digest")
            precision = models.get("embedding_precision_contract")
            if (result.get("embedding_precision_contract") != precision
                    or result.get("model") != models["embedding"] or result.get("model_revision") != models["embedding_revision"]
                    or not isinstance(digest, str) or digest.removeprefix("sha256:").lower() != models["embedding_digest"]
                    or str(result.get("backend", "")).casefold() != models["embedding_backend"].casefold()
                    or str(result.get("device", "")).casefold() != models["embedding_device"].casefold()
                    or result.get("embedding_dimension") != 384 or result.get("normalized") is not True
                    or result.get("degraded") is not False or result.get("fallback")
                    or not re.fullmatch(r"[a-f0-9]{64}", str(result.get("embedding_space_id", "")))
                    or _ollama_embedding_dimension(result.get("embeddings"), len(texts), 384) != 384):
                return {"success": False, "error_code": "embedding_route_identity_mismatch",
                        "terminal": True, "retryable": False}
        return result

    def _run_managed_nomic_retrieval(self, texts: list[str], *, query: bool, priority: int,
                                     wait_timeout: float | None, cancel_event: Any,
                                     language: str | None, document_splitter: Any = None) -> dict[str, Any]:
        from .embeddings import EmbeddingModel
        from .nomic_candidate_execution import native_nomic_candidate_required
        from .nomic_managed_retrieval import run_nomic_managed_retrieval
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        from .async_jobs import capture_job_cancellation
        owner = getattr(self, "embeddings", None)
        run_route = getattr(self, "_run_embedding_route", None)
        if (not isinstance(owner, EmbeddingModel) or not callable(run_route)
                or owner.config is not self.config or current_execution_budget() is None):
            return native_nomic_candidate_required()
        try:
            timeout = min(30.0, auxiliary_timeout(30.0 if wait_timeout is None else float(wait_timeout)))
        except (BudgetExceededError, TypeError, ValueError, OverflowError):
            return native_nomic_candidate_required()
        inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
        job_stop = capture_job_cancellation()
        def run(shutdown):
            linked = _LinkedCancelEvent(threading.Event(), lambda: (
                shutdown.is_set() or owner.config is not self.config or (cancel_event is not None and cancel_event.is_set())
                or (inherited is not None and inherited.is_set())
                or (job_stop is not None and job_stop())))
            return run_nomic_managed_retrieval(owner, texts, query=query, priority=priority,
                wait_timeout_seconds=timeout, cancel_event=linked, language=language,
                document_splitter=document_splitter)
        return run_route(owner, run, wait_timeout=timeout, require_current_owner=True)

    @request_budgeted
    def prepare_nomic_document_chunks(self, texts: list[str], *, language: str | None,
                                      splitter: Any, priority: int = 2,
                                      wait_timeout: float | None = None,
                                      cancel_event: Any = None) -> dict[str, Any]:
        """One bounded exact native tokenizer session; no embedding inference."""
        return self._run_managed_nomic_retrieval(
            texts, query=False, priority=priority, wait_timeout=wait_timeout,
            cancel_event=cancel_event, language=language, document_splitter=splitter)

    def probe_nomic_embedding_runtime_candidate(
        self, texts: list[str], *, expected_model_digest: str, expected_backend: str,
        expected_device: str, query: bool, priority: int = 3,
        wait_timeout: float, cancel_event: threading.Event | None = None, language: str = "en",
    ) -> dict[str, Any]:
        """Explicit internal benchmark hook; never the normal /api/embed/RAG path."""
        from .embeddings import EmbeddingModel
        from .nomic_candidate_execution import native_nomic_candidate_required
        owner = getattr(self, "embeddings", None)
        run_route = getattr(self, "_run_embedding_route", None)
        if (not isinstance(owner, EmbeddingModel) or not callable(run_route)
                or current_execution_budget() is None):
            return native_nomic_candidate_required()
        def run_candidate(shutdown: threading.Event) -> dict[str, Any]:
            linked = _LinkedCancelEvent(threading.Event(), lambda: (
                shutdown.is_set() or (cancel_event is not None and cancel_event.is_set())))
            return owner.encode_qualified(
                texts, expected_model_digest=expected_model_digest, expected_backend=expected_backend,
                expected_device=expected_device, query=query, priority=priority,
                wait_timeout_seconds=wait_timeout, cancel_event=linked, language=language, runtime_candidate_only=True,
            )
        return run_route(owner, run_candidate, wait_timeout=wait_timeout, require_current_owner=True)

    @request_budgeted
    def prepare_nomic_shadow_index_candidate(
        self, workspace: str, device: str, run_id: str, valid_until: str, *,
        priority: int = 3, wait_timeout: float = 300.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Build an isolated final Nomic candidate under the registered owner."""
        import copy
        import re
        import threading
        from datetime import datetime, timedelta, timezone
        from .cache import stable_hash

        def inventory_digest(value: Any) -> str | None:
            if (type(value) is not dict or value.get("status") != "verified"
                    or type(value.get("receipts")) is not list or type(value.get("count")) is not int
                    or value["count"] != len(value["receipts"]) or value["count"] > 10_000):
                return None
            # The finalizer also compares by source ID. SQL enumeration order
            # may change during owner cleanup without any source changing.
            by_id = {}
            for receipt in value["receipts"]:
                source_id = receipt.get("source_id") if type(receipt) is dict else None
                if type(source_id) is not str or not source_id.strip() or source_id in by_id:
                    return None
                by_id[source_id] = receipt
            return stable_hash(by_id)

        def held(code: str, *, unknown: bool = False) -> dict[str, Any]:
            result = {"success": False, "error_code": code, "candidate_only": True,
                      "production_authorized": False, "qualified": False,
                      "activation_allowed": False, "terminal": not unknown, "retryable": False}
            if unknown:
                result.update(outcome_unknown=True, cleanup_unconfirmed=True)
            else:
                result.update(operation_not_started=True, request_not_sent=True)
            return result

        from .rag_outcomes import cancelled_after_dispatch, retained_candidate_reference, shadow_outcome_unconfirmed

        def stale_candidate(code: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"success": False, "error_code": code, "candidate_only": True,
                    "production_authorized": False, "qualified": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "terminal": True, "retryable": False, **retained_candidate_reference(result)}

        from .nomic_retrieval_config import valid_nomic_shadow_workspace

        if (not valid_nomic_shadow_workspace(workspace)
                or type(device) is not str or device not in {"cpu", "cuda:0"}
                or type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
                or type(valid_until) is not str or not 1 <= len(valid_until) <= 40
                or type(priority) is not int or not 0 <= priority <= 3
                or type(wait_timeout) not in (int, float) or not 0 < wait_timeout <= 300):
            return held("nomic_shadow_request_invalid")
        try:
            expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
                return held("nomic_shadow_request_expired")
        except (TypeError, ValueError, OverflowError):
            return held("nomic_shadow_request_expired")
        route_deadline = time.monotonic() + min(float(wait_timeout), (expiry - now).total_seconds())

        def inventory_stopped() -> bool:
            return (time.monotonic() >= route_deadline
                    or (cancel_event is not None and cancel_event.is_set()))

        if current_execution_budget() is None:
            return held("nomic_shadow_execution_budget_unavailable")

        owner = getattr(self, "embeddings", None)
        run_route = getattr(self, "_run_embedding_route", None)
        rag = getattr(self, "rag", None)
        preprocessor = getattr(self, "preprocessor", None)
        if (owner is None or not callable(run_route) or rag is None or preprocessor is None):
            return held("nomic_shadow_owner_or_workspace_unavailable")
        try:
            from .embeddings import EmbeddingModel
            from .rag_workspace_router import RAGWorkspaceRouter
            if not isinstance(owner, EmbeddingModel):
                return held("nomic_shadow_owner_unavailable")
            registered = self.config
            if type(registered) is not dict or getattr(owner, "config", None) is not registered:
                return held("nomic_shadow_owner_configuration_changed")
            incumbent_device = getattr(owner, "device", None)
            target_device = incumbent_device
            if "nomic_shadow" in registered:
                from .nomic_retrieval_config import nomic_shadow_owner_config

                try:
                    projected = nomic_shadow_owner_config(registered)
                except (KeyError, TypeError, ValueError):
                    return held("nomic_shadow_owner_configuration_changed")
                if not projected:
                    return held("nomic_shadow_owner_unavailable")
                target_device = projected["models"]["embedding_device"]
            if target_device != device:
                return held("nomic_shadow_owner_device_mismatch")
            # The runner reads the live owner configuration, while the
            # producer receives a private copy. Track only build inputs, so
            # unrelated application settings cannot invalidate a long scan.
            def build_inputs():
                return {key: registered[key] for key in (
                    "server", "models", "llama_cpp", "rag", "features", "cpu_retrieval",
                    "nomic_retrieval", "nomic_cpu_retrieval", "nomic_shadow") if key in registered}

            original_inputs = copy.deepcopy(build_inputs())
            state_dir = original_inputs.get("server", {}).get("state_dir")
            model = getattr(owner, "model_name", None)
            backend = getattr(owner, "backend", None)

            def still_registered() -> bool:
                return (self.embeddings is owner and self.rag is rag and self.preprocessor is preprocessor
                        and self.config is registered and getattr(owner, "config", None) is registered
                        and getattr(owner, "device", None) == incumbent_device
                        and registered.get("nomic_shadow") == original_inputs.get("nomic_shadow")
                        and getattr(owner, "model_name", None) == model
                        and getattr(owner, "backend", None) == backend
                        and type(registered.get("server")) is dict
                        and registered["server"].get("state_dir") == state_dir)

            def registration_roster() -> list[tuple[str, str, float]]:
                # A root can be re-registered with the same workspace ID.
                # Never hold the registry across source reads or owner work.
                con = preprocessor._read_connection(deadline=min(route_deadline, time.monotonic() + 1.0))
                try:
                    rows = con.execute(
                        "SELECT root,workspace,registered_at FROM projects ORDER BY workspace,root", (),
                    ).fetchall()
                finally:
                    con.close()
                roster = []
                for item in rows:
                    stamp = item["registered_at"]
                    if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0:
                        raise ValueError("invalid project registration")
                    roster.append((item["root"], item["workspace"], stamp))
                return roster

            registered_roster = registration_roster()
            if not registered_roster or any(type(path) is not str or not path or type(ws) is not str or not ws
                                            for path, ws, _ in registered_roster):
                return held("nomic_shadow_workspace_root_unavailable")
            expected = {ws for _, ws, _ in registered_roster}
            if len(expected) != len(registered_roster):
                return held("nomic_shadow_workspace_roster_ambiguous")
            if workspace not in expected:
                return held("nomic_shadow_workspace_root_unavailable")

            def registry_issue() -> str | None:
                try:
                    current = registration_roster()
                except (AttributeError, IndexError, KeyError, OSError, OverflowError, RuntimeError,
                        TypeError, ValueError, sqlite3.Error):
                    return "nomic_shadow_workspace_roster_unavailable"
                return "nomic_shadow_workspace_roster_changed" if current != registered_roster else None

            from .nomic_shadow_finalizer import retained_files_match, retained_roster_issue

            # Compare identifiers before opening any root or reading original
            # submissions. A match cannot authorize admission on its own.
            retained = rag.legacy_store if isinstance(rag, RAGWorkspaceRouter) else rag
            if (not inventory_stopped()
                    and not retained_files_match(retained, expected, should_stop=inventory_stopped)
                    and not inventory_stopped()):
                return held("nomic_shadow_retained_roster_mismatch")
            original_receipts = {}
            workspace_entries = []
            route_before = {}
            count = 0
            for root, entry_workspace, _ in registered_roster:
                if inventory_stopped():
                    return held("nomic_shadow_request_expired" if time.monotonic() >= route_deadline
                                else "nomic_shadow_cancelled")
                selected_rag = rag.store_for_workspace(entry_workspace) if isinstance(rag, RAGWorkspaceRouter) else rag
                # The closed whole-index verifier compares against the
                # retained legacy database. A routed structural store is a
                # different source and cannot stand in for that snapshot.
                if isinstance(rag, RAGWorkspaceRouter) and selected_rag is not rag.legacy_store:
                    return held("nomic_shadow_retained_store_mismatch")
                if selected_rag.workspace_id(root) != entry_workspace:
                    return held("nomic_shadow_workspace_root_mismatch")
                selected_rag.require_workspace_root(workspace=entry_workspace, root=root)
                inventory = selected_rag.list_original_document_source_receipts(
                    entry_workspace, standalone_only=True,
                )
                digest = inventory_digest(inventory)
                if digest is None:
                    return held("nomic_shadow_source_inventory_unknown")
                count += inventory["count"]
                original_receipts[entry_workspace] = digest
                workspace_entries.append({"workspace": entry_workspace, "root": root,
                                          "source_store": selected_rag,
                                          "source_receipts": inventory["receipts"]})
                if isinstance(rag, RAGWorkspaceRouter):
                    route_before[entry_workspace] = rag.route_profile(entry_workspace)
            issue = retained_roster_issue(workspace_entries, should_stop=inventory_stopped)
            if not issue and not inventory_stopped():
                issue = registry_issue()
        except (AttributeError, IndexError, OSError, OverflowError, RuntimeError, TypeError, ValueError, KeyError, sqlite3.Error):
            issue = "nomic_shadow_source_inventory_unknown"
        if inventory_stopped():
            return held("nomic_shadow_request_expired" if time.monotonic() >= route_deadline
                        else "nomic_shadow_cancelled")
        if issue:
            return held(issue)

        from .nomic_candidate_execution import run_nomic_shadow_index_candidate
        from .nomic_shadow_producer import produce_nomic_shadow_final_index_set
        timeout = min(route_deadline - time.monotonic(), (expiry - datetime.now(timezone.utc)).total_seconds())
        if timeout <= 0:
            return held("nomic_shadow_request_expired")

        def run_candidate(shutdown: threading.Event) -> dict[str, Any]:
            if not still_registered() or build_inputs() != original_inputs:
                return held("nomic_shadow_owner_configuration_changed")
            if shutdown.is_set() or (cancel_event is not None and cancel_event.is_set()):
                return held("nomic_shadow_cancelled")
            if time.monotonic() >= route_deadline:
                return held("nomic_shadow_request_expired")
            if reason := registry_issue():
                return held(reason)
            if shutdown.is_set() or (cancel_event is not None and cancel_event.is_set()):
                return held("nomic_shadow_cancelled")
            remaining = min(route_deadline - time.monotonic(),
                            (expiry - datetime.now(timezone.utc)).total_seconds())
            if remaining <= 0:
                return held("nomic_shadow_request_expired")
            linked = _LinkedCancelEvent(threading.Event(), lambda: (
                shutdown.is_set() or (cancel_event is not None and cancel_event.is_set())
                or not still_registered() or time.monotonic() >= route_deadline
                or datetime.now(timezone.utc) >= expiry))

            def produce(admitted_owner: Any, *, deadline: float, should_stop: Any) -> dict[str, Any]:
                if linked.is_set() or should_stop():
                    return cancelled_after_dispatch()
                # The owner may have waited for a lease since the last read.
                if reason := registry_issue():
                    return stale_candidate(reason)
                if linked.is_set() or should_stop():
                    return cancelled_after_dispatch()
                return produce_nomic_shadow_final_index_set(
                    copy.deepcopy(registered), workspace_entries=workspace_entries,
                    owner=admitted_owner, deadline=deadline,
                    should_stop=lambda: linked.is_set() or should_stop(),
                )

            result = run_nomic_shadow_index_candidate(
                owner, priority=priority, wait_timeout_seconds=remaining,
                cancel_event=linked, callback=produce,
            )
            if type(result) is not dict:
                return held("nomic_shadow_callback_result_invalid", unknown=True)
            if linked.is_set():
                if shadow_outcome_unconfirmed(result):
                    return held("nomic_shadow_cleanup_unconfirmed", unknown=True)
                # A stop during parent release may already have projected
                # the completed stage to its retained reference.
                if (result.get("success") is False and result.get("cancelled") is True
                        and result.get("cleanup_confirmed") is True):
                    return result
                return cancelled_after_dispatch(result)
            return result

        try:
            result = run_route(owner, run_candidate, wait_timeout=timeout, require_current_owner=True)
            if type(result) is not dict:
                return held("nomic_shadow_callback_result_invalid", unknown=True)
            if result.get("success") is not True:
                return result
            if shadow_outcome_unconfirmed(result):
                return held("nomic_shadow_cleanup_unconfirmed", unknown=True)
            if (result.get("candidate_only") is not True
                    or result.get("production_authorized") is not False
                    or result.get("activation_allowed") is not False
                    or result.get("full_coverage_verified") is not False
                    or result.get("owner_receipt_verified") is not True):
                return held("nomic_shadow_callback_result_invalid", unknown=True)

            def stopped_after_cleanup() -> dict[str, Any] | None:
                if cancel_event is not None and cancel_event.is_set():
                    return cancelled_after_dispatch(result)
                if time.monotonic() >= route_deadline or datetime.now(timezone.utc) >= expiry:
                    return stale_candidate("nomic_shadow_request_expired", result)
                return None

            if stopped := stopped_after_cleanup():
                return stopped
            if reason := registry_issue():
                return stale_candidate(reason, result)
            if isinstance(rag, RAGWorkspaceRouter) and any(
                    rag.route_profile(ws) != profile for ws, profile in route_before.items()):
                return stale_candidate("nomic_shadow_workspace_route_changed", result)
            # Source locks are released before owner cleanup. Recheck the
            # original inventory after cleanup, including verified-empty sets.
            for entry in workspace_entries:
                if stopped := stopped_after_cleanup():
                    return stopped
                ws = entry["workspace"]
                try:
                    current = entry["source_store"].list_original_document_source_receipts(
                        ws, standalone_only=True)
                    digest = inventory_digest(current)
                    if digest is None:
                        return stale_candidate("nomic_shadow_source_inventory_unknown", result)
                    if digest != original_receipts[ws]:
                        return stale_candidate("nomic_shadow_source_inventory_changed", result)
                except (AttributeError, OSError, RuntimeError, TypeError, ValueError, KeyError, sqlite3.Error):
                    return stale_candidate("nomic_shadow_source_inventory_unknown", result)
            if stopped := stopped_after_cleanup():
                return stopped
            try:
                issue = retained_roster_issue(workspace_entries, should_stop=inventory_stopped)
            except (AttributeError, OSError, RuntimeError, TypeError, ValueError, KeyError, sqlite3.Error):
                issue = "nomic_shadow_source_inventory_unknown"
            if stopped := stopped_after_cleanup():
                return stopped
            if issue:
                return stale_candidate(issue, result)
            if reason := registry_issue():
                return stale_candidate(reason, result)
            if stopped := stopped_after_cleanup():
                return stopped
            if (result.get("standalone_inventory_verified") is not True
                    or type(result.get("workspace_count")) is not int
                    or result["workspace_count"] != len(workspace_entries)
                    or type(result.get("standalone_receipt_count")) is not int
                    or result["standalone_receipt_count"] != count):
                return stale_candidate("nomic_shadow_inventory_summary_mismatch", result)
            if not still_registered() or build_inputs() != original_inputs:
                return stale_candidate("nomic_shadow_owner_configuration_changed", result)
            if "nomic_shadow" in original_inputs:
                identity = result.get("identity")
                target = original_inputs["nomic_shadow"]
                if (type(identity) is not dict or identity.get("device") != device
                        or identity.get("runtime_fingerprint") != target["runtime_fingerprint"]):
                    return stale_candidate("nomic_shadow_target_identity_mismatch", result)
            # This count covers standalone receipts; finalizer rebuilds project rows.
            return {**result, "qualified": False, "source_count": count}
        except Exception:
            return held("nomic_shadow_owner_or_cleanup_unconfirmed", unknown=True)

    def evaluate_nomic_embedding_candidate_holdout(
        self, dataset_raw: bytes, *, expected_device: str, run_id: str,
        approved_runtime_manifest_sha256: str, runtime_manifest_raw: bytes,
        heldout_attestation: dict[str, Any], valid_until: str,
        priority: int = 3, wait_timeout: float = 600.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Run held-out retrieval in one retained, registered CPU or CUDA owner job."""
        import hashlib
        import json
        import re
        import time
        from datetime import datetime, timezone
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        from .async_jobs import capture_job_cancellation
        from .embedding_retrieval_eval import evaluate_retrieval_vectors, parse_heldout_retrieval_dataset
        from .embeddings import EmbeddingModel
        from .model_capability_matrix import host_fingerprint
        from .nomic_candidate_execution import NOMIC_Q5_SHA256, run_nomic_heldout_candidate
        from .nomic_candidate_measurements import canonical_digest, collect_candidate_session
        from .nomic_managed_preset import NomicHoldoutInputs

        budget = current_execution_budget()
        if (budget is None or expected_device not in {"cuda:0", "cpu"}
                or type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
                or type(priority) is not int or not 0 <= priority <= 5
                or type(approved_runtime_manifest_sha256) is not str
                or type(runtime_manifest_raw) is not bytes
                or type(heldout_attestation) is not dict or type(valid_until) is not str
                or not ((type(wait_timeout) is int and 0 < wait_timeout <= 600)
                        or (type(wait_timeout) is float and math.isfinite(wait_timeout)
                            and 0 < wait_timeout <= 600))):
            return {"success": False, "error_code": "nomic_holdout_candidate_input_invalid",
                    "candidate_only": True, "production_authorized": False,
                    "operation_not_started": True, "terminal": True, "retryable": False}
        try:
            dataset, dataset_sha256 = parse_heldout_retrieval_dataset(dataset_raw)
            inputs = NomicHoldoutInputs()
            expected_inputs = {
                (role, row[id_key]): canonical_digest([
                    inputs.add(row["text"], query=role == "query", language=row["language"])
                ])
                for role, records, id_key in (("document", dataset["documents"], "document_id"),
                                              ("query", dataset["cases"], "case_id"))
                for row in records
            }

            def producer_hashes():
                from pathlib import Path
                from . import embedding_retrieval_eval, nomic_candidate_execution
                try:
                    return {name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                            for name, path in (("source_sha256", nomic_candidate_execution.__file__),
                                               ("evaluator_sha256", embedding_retrieval_eval.__file__),
                                               ("service_sha256", __file__))}
                except (OSError, TypeError):
                    raise ValueError("Measurement source unavailable") from None

            producer = producer_hashes()
            if (heldout_attestation.get("schema") != "nomic_operator_heldout_attestation.v1"
                    or heldout_attestation.get("operator_id") != dataset["operator_id"]
                    or heldout_attestation.get("dataset_sha256") != dataset_sha256
                    or heldout_attestation.get("held_out_confirmed") is not True
                    or heldout_attestation.get("valid_until") != valid_until):
                raise ValueError("held-out attestation does not bind dataset")
            operator_attestation = {
                "schema": heldout_attestation["schema"],
                "operator_id": heldout_attestation["operator_id"],
                "attestation_sha256": canonical_digest(heldout_attestation),
                "provenance_status": "unverified_operator_assertion",
            }
            runtime_identity = host_fingerprint(self.config.get("_hardware", {}))
            if type(runtime_identity) is not str or re.fullmatch(r"[a-f0-9]{64}", runtime_identity) is None:
                raise ValueError("host fingerprint unavailable")
        except (AttributeError, TypeError, ValueError, UnicodeError, OverflowError):
            return {"success": False, "error_code": "nomic_holdout_dataset_or_attestation_invalid",
                    "candidate_only": True, "production_authorized": False,
                    "operation_not_started": True, "terminal": True, "retryable": False}

        def matches_startup_source() -> bool:
            if not hasattr(self, "_managed_startup_source_sha256"):
                return True  # Unmanaged development service.
            from .runtime_source_identity import package_source_fingerprint
            startup = self._managed_startup_source_sha256
            if type(startup) is not str or not re.fullmatch(r"[a-f0-9]{64}", startup):
                return False
            try:
                return package_source_fingerprint() == startup
            except (OSError, ValueError):
                return False

        if not matches_startup_source():
            return {"success": False, "error_code": "nomic_holdout_startup_source_unverified",
                    "candidate_only": True, "production_authorized": False,
                    "operation_not_started": True, "terminal": True, "retryable": False}

        owner = getattr(self, "embeddings", None)
        run_route = getattr(self, "_run_embedding_route", None)
        if not isinstance(owner, EmbeddingModel) or owner.config is not self.config or not callable(run_route):
            return {"success": False, "error_code": "nomic_holdout_registered_owner_unavailable",
                    "candidate_only": True, "production_authorized": False,
                    "operation_not_started": True, "terminal": True, "retryable": False}

        from .nomic_candidate_execution import _ShadowBinding

        registered = self.config
        binding = None
        try:
            if "nomic_shadow" in registered:
                from .nomic_retrieval_config import nomic_cpu_heldout_only
                heldout_only = nomic_cpu_heldout_only(registered)
                binding = (_ShadowBinding(owner, allow_heldout_only=True)
                           if heldout_only and expected_device == "cpu" else _ShadowBinding(owner))
                target = binding.snapshot["nomic_shadow"]
                if (target["device"] != expected_device
                        or (heldout_only
                            and target["runtime_manifest_sha256"] != approved_runtime_manifest_sha256)):
                    raise ValueError("Wrong Nomic evaluation device")
            else:
                # A registered Nomic CPU owner already has its own declaration.
                # A BGE registration must never inherit a hard-coded research path.
                if registered.get("models", {}).get("embedding") == "Harfusha/local-ai-hub-bge-small-en-v1-5-code":
                    raise ValueError("BGE requires an explicit Nomic evaluation target")
                target = registered.get("nomic_cpu_retrieval", {}) if expected_device == "cpu" else {}
            model_dir, url = target.get("model_dir", ""), target.get("url", "")
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            return {"success": False, "error_code": "nomic_holdout_target_invalid",
                    "candidate_only": True, "production_authorized": False, "activation_allowed": False,
                    "operation_not_started": True, "terminal": True, "retryable": False}

        requests, identities = [], {}
        for role, records, id_key in (
                ("document", dataset["documents"], "document_id"),
                ("query", dataset["cases"], "case_id")):
            for row in records:
                identity, language, text = row[id_key], row["language"], row["text"]
                source_sha = hashlib.sha256(json.dumps(
                    {"role": role, "language": language, "text": text}, sort_keys=True,
                    separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
                request_id = hashlib.sha256(
                    f"{run_id}\0{role}\0{identity}\0{source_sha}".encode("utf-8")).hexdigest()
                requests.append({"request_id": request_id, "role": role,
                                 "language": language, "text": text})
                identities[request_id] = identity
        documents = [{"document_id": row["document_id"], "language": row["language"]}
                     for row in dataset["documents"]]
        case_fields: tuple[str, ...] = ("case_id", "language", "relevant_document_ids", "judged_negative_document_ids")
        if dataset["schema"] == "embedding_retrieval_dataset.v2":
            case_fields += ("content_type",)
        cases = [{key: row[key] for key in case_fields} for row in dataset["cases"]]
        for row in [*dataset["documents"], *dataset["cases"]]:
            row["text"] = ""

        inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
        job_stop = capture_job_cancellation()
        started_all = time.perf_counter_ns()
        linked = None
        try:
            def run_candidate(shutdown: threading.Event) -> dict[str, Any]:
                nonlocal linked
                linked = _LinkedCancelEvent(threading.Event(), lambda: (
                    shutdown.is_set() or getattr(self, "embeddings", None) is not owner
                    or owner.config is not registered or self.config is not registered
                    or (binding is not None and not binding.current())
                    or (binding is None and "nomic_shadow" in registered)
                    or (cancel_event is not None and cancel_event.is_set())
                    or (inherited is not None and inherited.is_set())
                    or (job_stop is not None and job_stop())))
                if linked.is_set():
                    return {"success": False, "error_code": "nomic_holdout_candidate_cancelled",
                            "operation_not_started": True, "cancelled": True, "terminal": True, "retryable": False}
                if expected_device == "cpu":
                    from .nomic_candidate_execution import run_nomic_cpu_heldout_candidate
                    runner = run_nomic_cpu_heldout_candidate
                else:
                    runner = run_nomic_heldout_candidate
                runner_kwargs = {
                    "approved_runtime_manifest_sha256": approved_runtime_manifest_sha256,
                    "runtime_manifest_raw": runtime_manifest_raw,
                    "heldout_attestation": heldout_attestation,
                    "dataset_sha256": dataset_sha256, "requests": requests, "run_id": run_id,
                    "valid_until": valid_until, "priority": priority,
                    "wait_timeout_seconds": wait_timeout, "cancel_event": linked,
                    "measurement_model_dir": model_dir, "measurement_url": url,
                }
                if expected_device == "cuda:0":
                    runner_kwargs["device"] = "cuda:0"
                return runner(owner, **runner_kwargs)
            result = run_route(owner, run_candidate, wait_timeout=wait_timeout, require_current_owner=True)
        finally:
            for row in requests:
                row["text"] = ""
        if type(result) is not dict:
            return {"success": False, "error_code": "nomic_holdout_candidate_result_invalid",
                    "candidate_only": True, "production_authorized": False,
                    "outcome_unknown": True, "terminal": False, "retryable": False}

        metadata, vector_rows = result.get("metadata"), result.get("rankings_vectors")
        vector_by_id = {}
        try:
            if result.get("success") is not True:
                # The owner's private payload may still contain vectors and
                # traces. Only forward typed lifecycle information on failure.
                failure = {key: result[key] for key in (
                    "operation_not_started", "request_not_sent", "terminal", "retryable",
                    "outcome_unknown", "cleanup_unconfirmed", "cleanup_confirmed", "cancelled",
                    "timed_out", "in_progress") if type(result.get(key)) is bool}
                if failure.get("cleanup_unconfirmed") or failure.get("outcome_unknown") or failure.get("in_progress"):
                    failure.pop("operation_not_started", None)
                    failure.pop("request_not_sent", None)
                    failure.update(terminal=False, retryable=False)
                    if failure.get("cleanup_unconfirmed"):
                        failure.pop("cleanup_confirmed", None)
                        failure["outcome_unknown"] = True
                code = result.get("error_code")
                if type(code) is not str or not re.fullmatch(r"[a-z0-9_]{1,128}", code):
                    code = "nomic_holdout_candidate_result_invalid"
                return {**failure, "success": False, "error_code": code,
                        "candidate_only": True, "production_authorized": False,
                        "qualification_receipt_issued": False, "activation_allowed": False}

            now = datetime.now(timezone.utc).isoformat()
            if (result.get("candidate_only") is not True or result.get("production_authorized") is not False
                    or result.get("cleanup_confirmed") is not True or result.get("device") != expected_device
                    or linked is None or result.get("terminal", True) is not True
                    or any(result.get(key, False) is not False for key in (
                        "operation_not_started", "request_not_sent", "retryable",
                        "partial", "outcome_unknown", "cleanup_unconfirmed", "in_progress", "cancelled",
                        "timed_out", "fallback", "qualification_receipt_issued", "activation_allowed"))
                    or type(metadata) is not dict or metadata.get("dataset_sha256") != dataset_sha256
                    or metadata.get("run_id") != run_id or metadata.get("device") != expected_device
                    or metadata.get("host_fingerprint") != runtime_identity
                    or type(vector_rows) is not list or len(vector_rows) != len(identities)):
                raise ValueError("held-out owner result identity mismatch")
            if expected_device == "cpu":
                from .nomic_retrieval_config import parse_nomic_cpu_runtime_receipt
                terminal = metadata["cpu_terminal_receipt"]
                runtime_receipt = metadata["owner_receipt"]
                if (type(terminal) is not dict
                        or terminal.get("schema") != "nomic_cpu_heldout_terminal.v2"
                        or terminal.get("runner_version") != "nomic_cpu_heldout_runner.v2"
                        or terminal.get("terminal_sha256") != canonical_digest(
                            {key: value for key, value in terminal.items() if key != "terminal_sha256"})
                        or terminal.get("run_id") != run_id or terminal.get("dataset_sha256") != dataset_sha256
                        or terminal.get("device") != "cpu" or terminal.get("host_fingerprint") != runtime_identity
                        or terminal.get("runtime_manifest_sha256") != approved_runtime_manifest_sha256
                        or terminal.get("model_digest") != NOMIC_Q5_SHA256
                        or terminal.get("candidate_only") is not True
                        or terminal.get("production_authorized") is not False
                        or terminal.get("qualification_receipt_issued") is not False
                        or terminal.get("activation_allowed") is not False
                        or terminal.get("fallback") is not False
                        or terminal.get("cleanup_confirmed") is not True
                        or terminal.get("cpu_runtime_receipt") != runtime_receipt):
                    raise ValueError("CPU held-out terminal receipt invalid")
                parsed_runtime = parse_nomic_cpu_runtime_receipt(
                    runtime_receipt, expected_host_fingerprint=runtime_identity)
                if binding is not None and parsed_runtime.cpu_capabilities_sha256 != target["cpu_capabilities_sha256"]:
                    raise ValueError("CPU held-out capability differs from selected target")
                if (parsed_runtime.runtime_fingerprint != terminal.get("runtime_fingerprint")
                        or parsed_runtime.runtime_manifest_sha256 != terminal.get("runtime_manifest_sha256")
                        or parsed_runtime.runtime_manifest_sha256 != approved_runtime_manifest_sha256
                        or parsed_runtime.runtime_roster_sha256 != terminal.get("runtime_roster_sha256")
                        or parsed_runtime.cpu_capabilities_sha256 != terminal.get("cpu_capabilities_sha256")):
                    raise ValueError("CPU held-out runtime receipt identity mismatch")
                planned = [{**row, "total_ms": row["latency_ms"]} for row in terminal["requests"]]
                measured = {
                    "owner_identity_sha256": terminal["owner_identity_sha256"],
                    "runtime_fingerprint": terminal["runtime_fingerprint"],
                    "host_fingerprint": terminal["host_fingerprint"],
                    "cold_load_ms": (terminal["ready_ns"] - terminal["cold_started_ns"]) / 1e6,
                    "peak_memory_bytes": terminal["retained_job_peak_bytes"],
                    "peak_memory_basis": terminal["retained_job_peak_basis"],
                    "preclose_peak_rss_bytes": terminal["preclose_peak_rss_bytes"],
                    "requests": planned,
                }
            else:
                if (metadata.get("operator_attestation") != operator_attestation
                        or metadata.get("runtime_manifest_sha256") != approved_runtime_manifest_sha256
                        or metadata["terminal"]["runtime_manifest_sha256"] != approved_runtime_manifest_sha256):
                    raise ValueError("CUDA held-out attestation or runtime manifest mismatch")
                if (datetime.fromisoformat(metadata["valid_until"].replace("Z", "+00:00"))
                        != datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
                        or any(row["item_count"] != 1 for row in metadata["planned_requests"])):
                    raise ValueError("CUDA held-out expiry or request size mismatch")
                # Export only the fields checked by the offline session collector.
                # The full owner metadata also contains private execution traces.
                cuda_session = dict(
                    owner_receipt=metadata["owner_receipt"], planned_requests=metadata["planned_requests"],
                    observation=metadata["observation"], terminal=metadata["terminal"],
                    expected_observation_sha256=metadata["observation_sha256"],
                    expected_terminal_sha256=metadata["terminal_sha256"],
                    expected_host_fingerprint=runtime_identity, dataset_sha256=dataset_sha256,
                    run_id=run_id, started_at=metadata["started_at"], valid_until=metadata["valid_until"])
                measured = collect_candidate_session(**cuda_session, now=now)
            expected_requests = {
                row["request_id"]: (row["role"], row["language"]) for row in requests
            }
            for row in vector_rows:
                request_id = row.get("request_id") if type(row) is dict else None
                vector = row.get("embedding") if type(row) is dict else None
                if (type(request_id) is not str or request_id not in identities or request_id in vector_by_id
                        or row.get("role") != expected_requests[request_id][0]
                        or row.get("language") != expected_requests[request_id][1]
                        or type(vector) is not list or len(vector) != 256
                        or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
                        or abs(math.fsum(value * value for value in vector) - 1.0) > 1e-5):
                    raise ValueError("held-out vector identity invalid")
                vector_by_id[request_id] = vector
            planned = measured["requests"]
            if (len(planned) != len(identities)
                    or [row["request_id"] for row in planned] != list(identities)
                    or len(vector_by_id) != len(identities)
                    or any(row["role"] != expected_requests[row["request_id"]][0]
                           or row["language"] != expected_requests[row["request_id"]][1]
                           or row["input_sha256"] != expected_inputs[(row["role"], identities[row["request_id"]])]
                           for row in planned)):
                raise ValueError("held-out request roster mismatch")
            doc_vectors = [vector_by_id[next(row["request_id"] for row in planned
                if row["role"] == "document" and identities[row["request_id"]] == doc["document_id"])]
                for doc in documents]
            query_vectors = {case["case_id"]: vector_by_id[next(row["request_id"] for row in planned
                if row["role"] == "query" and identities[row["request_id"]] == case["case_id"])]
                for case in cases}
            evaluation = evaluate_retrieval_vectors(documents, doc_vectors, cases, query_vectors, full_relevance=True)
            if producer_hashes() != producer or not matches_startup_source():
                raise ValueError("Measurement source changed")
            owner_hash, runtime = measured["owner_identity_sha256"], measured["runtime_fingerprint"]
            if binding is not None and runtime != target["runtime_fingerprint"]:
                raise ValueError("Held-out runtime differs from selected target")
            cleanup_receipt_id = (metadata["owner_receipt"]["cleanup_receipt_id"]
                                  if expected_device == "cpu" else None)
            public_requests = [{
                "request_id": row["request_id"], "input_sha256": row["input_sha256"],
                "role": row["role"], "language": row["language"], "latency_ms": row["total_ms"],
                "owner_identity_sha256": owner_hash, "runtime_fingerprint": runtime,
                "cleanup_confirmed": True, "cleanup_receipt_id": cleanup_receipt_id,
            } for row in planned]
        except (AttributeError, KeyError, StopIteration, TypeError, ValueError, OverflowError):
            return {"success": False, "error_code": "nomic_holdout_candidate_receipt_invalid",
                    "dataset_sha256": dataset_sha256, "candidate_only": True,
                    "production_authorized": False, "qualification_receipt_issued": False,
                    "activation_allowed": False, "outcome_unknown": True, "terminal": False, "retryable": False}
        finally:
            for row in vector_rows if type(vector_rows) is list else []:
                if type(row) is dict and type(row.get("embedding")) is list:
                    row["embedding"].clear()
            for vector in locals().get("doc_vectors", []):
                if type(vector) is list:
                    vector.clear()
            for vector in locals().get("query_vectors", {}).values():
                if type(vector) is list:
                    vector.clear()
            vector_by_id.clear()

        candidate_measurement = {
            "producer": producer,
            "cold_load_ms": measured["cold_load_ms"], "peak_memory_bytes": measured["peak_memory_bytes"],
            "peak_memory_basis": measured["peak_memory_basis"] if expected_device == "cpu"
                                else "retained_windows_job_peak_memory_used_bytes",
            "runtime_manifest_sha256": (metadata["cpu_terminal_receipt"]["runtime_manifest_sha256"]
                                         if expected_device == "cpu" else approved_runtime_manifest_sha256),
            "owner_identity_sha256": owner_hash,
            "terminal_sha256": (metadata["cpu_terminal_receipt"]["terminal_sha256"]
                                if expected_device == "cpu" else metadata["terminal_sha256"]),
            "operator_attestation_sha256": operator_attestation["attestation_sha256"],
            "provenance_status": operator_attestation["provenance_status"],
        }
        if expected_device == "cpu":
            candidate_measurement.update({
                "cpu_capabilities_sha256": metadata["cpu_terminal_receipt"]["cpu_capabilities_sha256"],
                "preclose_peak_rss_bytes": measured["preclose_peak_rss_bytes"],
                "runtime_roster_sha256": metadata["cpu_terminal_receipt"]["runtime_roster_sha256"],
                # Preserve the exact receipts so offline qualification can verify
                # terminal timing, owner cleanup and manifest/roster identity.
                "cpu_runtime_receipt": metadata["owner_receipt"],
                "cpu_terminal_receipt": metadata["cpu_terminal_receipt"],
            })
        else:
            candidate_measurement["observation_sha256"] = metadata["observation_sha256"]
            candidate_measurement["cuda_session"] = cuda_session
        # The registered route releases its slot before scoring. A disconnect,
        # job cancellation or shutdown can arrive while receipts are replayed.
        if linked.is_set():
            return {"success": False, "error_code": "nomic_holdout_candidate_cancelled",
                    "cancelled": True, "cleanup_confirmed": True, "terminal": True, "retryable": False,
                    "candidate_only": True, "production_authorized": False,
                    "qualification_receipt_issued": False, "activation_allowed": False}
        return {"success": True, "schema": "nomic_embedding_retrieval_candidate.v1",
                "dataset_sha256": dataset_sha256, "operator_id": dataset["operator_id"],
                "held_out_claimed_by_operator": True, "host_fingerprint": measured["host_fingerprint"],
                "model_digest": NOMIC_Q5_SHA256, "backend": "llama_cpp", "device": expected_device,
                "runtime_fingerprint": runtime, "request_count": len(public_requests),
                "requests": public_requests, "total_elapsed_ms": (time.perf_counter_ns() - started_all) / 1e6,
                "candidate_measurement": candidate_measurement,
                **evaluation, "cleanup_confirmed": True, "candidate_only": True,
                "production_authorized": False, "qualification_receipt_issued": False, "activation_allowed": False}

    def probe_nomic_embedding_measurement_workload(
        self, *, approved_manifest_sha256: str, runtime_manifest_raw: bytes,
        run_id: str, valid_until: str, priority: int = 3, wait_timeout: float,
        cancel_event: threading.Event | None = None, measurement_model_dir: str | None = None,
        measurement_url: str | None = None, measurement_encoding_format: str | None = None,
    ) -> dict[str, Any]:
        """Private local diagnostic on the current owner, with optional isolated Nomic projection."""
        from .embeddings import EmbeddingModel
        from .nomic_candidate_execution import native_nomic_candidate_required, run_nomic_measurement_candidate

        owner = getattr(self, "embeddings", None)
        run_route = getattr(self, "_run_embedding_route", None)
        if (not isinstance(owner, EmbeddingModel) or owner.config is not self.config
                or not callable(run_route) or current_execution_budget() is None
                or type(wait_timeout) not in (int, float) or not math.isfinite(wait_timeout)
                or not 0 < wait_timeout <= 600):
            return native_nomic_candidate_required()

        def run_candidate(shutdown: threading.Event) -> dict[str, Any]:
            linked = _LinkedCancelEvent(threading.Event(), lambda: (
                shutdown.is_set() or owner.config is not self.config
                or (cancel_event is not None and cancel_event.is_set())))
            return run_nomic_measurement_candidate(
                owner, approved_manifest_sha256=approved_manifest_sha256,
                runtime_manifest_raw=runtime_manifest_raw, run_id=run_id,
                valid_until=valid_until, priority=priority,
                wait_timeout_seconds=wait_timeout, cancel_event=linked,
                measurement_model_dir=measurement_model_dir, measurement_url=measurement_url,
                **({"measurement_encoding_format": measurement_encoding_format}
                   if measurement_encoding_format is not None else {}),
            )
        return run_route(owner, run_candidate, wait_timeout=wait_timeout, require_current_owner=True)

    def _embed_with_owner(self, texts: list[str], *, priority: int = 3, query: bool = False,
              background: bool | None = None, wait_timeout: float | None = None,
              cancel_event: threading.Event | None = None,
              _embedding_operation: str | None = None,
              language: str | None = None,
              _selected_embedder: Any = None) -> dict[str, Any]:
        owner = getattr(self, "embeddings", None) if _selected_embedder is None else _selected_embedder
        config = self.config if _selected_embedder is None else owner.config
        models = config.get("models", {})
        models = models if isinstance(models, dict) else {}
        backend = models.get("embedding_backend", "sentence-transformers")
        from .nomic_contract import NOMIC_V2_MOE_MODEL
        raw_model = models.get("embedding", NOMIC_V2_MOE_MODEL)
        model = raw_model.strip() if isinstance(raw_model, str) and "\x00" not in raw_model else ""
        if not texts:
            return {"success": True, "model": model, "backend": "ollama", "embeddings": []}
        if not model:
            return {"success": False, "degraded": True, "error_code": "embedding_route_unavailable",
                    "error": "No embedding model is configured.", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        if _embedding_operation is not None:
            expected_operation = "query" if query is True else "document" if query is False else None
            if _embedding_operation not in {"query", "document"} or _embedding_operation != expected_operation:
                return {
                    "success": False, "degraded": True,
                    "error_code": "invalid_embedding_operation",
                    "error": "embedding retrieval operation does not match the request",
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False,
                }
            # Evaluation receipts describe quality; the configured encoder and
            # the observed vector identity determine runtime use and index space.
        cancelled = {"success": False, "cancelled": True, "error": "embedding cancelled",
                     "terminal": True, "retryable": False}
        if cancel_event is not None and cancel_event.is_set():
            return dict(cancelled, request_not_sent=True, operation_not_started=True)
        from .nomic_contract import is_nomic_v2_moe_model
        from .nomic_candidate_execution import native_nomic_requested, native_nomic_candidate_required
        from .nomic_managed_retrieval import nomic_managed_retrieval_requested
        from .nomic_managed_preset import NOMIC_Q5_SHA256
        selected_q5 = (is_nomic_v2_moe_model(model)
                       and models.get("embedding_digest") == NOMIC_Q5_SHA256)
        managed_requested = nomic_managed_retrieval_requested(config)
        if managed_requested or (is_nomic_v2_moe_model(model) and (native_nomic_requested(backend, model) or selected_q5)):
            if managed_requested:
                return native_nomic_candidate_required()
            device = str(models.get("embedding_device", "") or "").strip().casefold()
            if backend != "llama_cpp" or device != "cuda:0":
                return {"success": False, "error_code": "nomic_provider_route_unavailable",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False, "fallback": False}
            from .embeddings import EmbeddingModel
            if (not isinstance(owner, EmbeddingModel) or owner.model_name != model
                    or owner.backend != backend or owner.device.casefold() != device):
                return {"success": False, "error_code": "nomic_provider_owner_mismatch",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False, "fallback": False}
            from .client import CURRENT_REQUEST_CANCEL_EVENT
            inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
            linked = _LinkedCancelEvent(threading.Event(), lambda: bool(
                (cancel_event is not None and cancel_event.is_set())
                or (inherited is not None and inherited.is_set())))
            return owner.encode(
                list(texts), query=query, priority=priority,
                wait_timeout_seconds=wait_timeout, cancel_event=linked,
                language=str(language or "und"),
            )
        try:
            auxiliary_preflight(config, kind="embedding", model=model, purpose="query" if query else "document")
        except AuxiliaryAdmissionError as error:
            return error.result()
        except BudgetExceededError as error:
            return error.result()

        # Queue waits must share the enclosing request deadline, including
        # direct SDK calls without a server execution budget.
        from .monotonic_deadline import current_deadline

        parent_deadline = current_deadline()
        budget = current_execution_budget()
        limits = ([float(wait_timeout)] if wait_timeout is not None else [])
        if parent_deadline is not None:
            limits.append(parent_deadline.remaining_seconds)
        if budget is not None:
            limits.append(budget.deadline.remaining_seconds)
        if limits:
            wait_timeout = max(0.0, min(limits))
            if wait_timeout <= 0:
                return {"success": False, "timed_out": True, "error_code": "embedding_wait_timeout",
                        "request_not_sent": True, "operation_not_started": True,
                        "terminal": True, "retryable": False}

        def reject_uncertain(result: Any) -> Any:
            flags = ("outcome_unknown", "timed_out", "cancelled", "preempted",
                     "cleanup_unconfirmed", "_lah_partial_response", "in_progress",
                     "output_truncated", "partial")
            if isinstance(result, dict) and any(key in result and result[key] is not False for key in flags):
                result = dict(result)
                result["success"] = False
                result.pop("embeddings", None)
            return result

        def encode_uncached(batch: list[str]) -> dict[str, Any]:
            device = str(models.get("embedding_device", "auto") or "auto").strip().lower()
            ollama_tag = backend == "auto" and ":" in model and "/" not in model and device == "auto"
            if backend in {"auto", "sentence-transformers", "openvino"} and not ollama_tag:
                from .client import CURRENT_REQUEST_CANCEL_EVENT

                inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
                linked = _LinkedCancelEvent(threading.Event(), lambda: bool(
                    (cancel_event is not None and cancel_event.is_set()) or (inherited is not None and inherited.is_set())))
                token = CURRENT_REQUEST_CANCEL_EVENT.set(linked)
                try:
                    encode_options = {} if wait_timeout is None else {"wait_timeout_seconds": wait_timeout}
                    budget = current_execution_budget()
                    if wait_timeout is not None or budget is not None:
                        remaining = max(0.0, budget.deadline.deadline - time.monotonic()) if budget is not None else float(wait_timeout)
                        if wait_timeout is not None:
                            remaining = min(remaining, float(wait_timeout))
                        return reject_uncertain(self._encode_embedding_bounded(
                            batch, model=model, query=query, priority=priority, wait_timeout=remaining,
                            **({"_selected_embedder": owner} if _selected_embedder is not None else {}),
                        ))
                    return reject_uncertain(owner.encode(batch, query=query, priority=priority, **encode_options))
                finally:
                    CURRENT_REQUEST_CANCEL_EVENT.reset(token)
            batch_size = max(1, int(config.get("rag", {}).get("embedding_batch_size", 12)))
            from .async_jobs import capture_job_cancellation
            from .client import CURRENT_REQUEST_CANCEL_EVENT

            inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
            job_stop = capture_job_cancellation()
            job_cancel = None
            if cancel_event is not None or inherited is not None or job_stop is not None:
                # A scheduler timeout signals only this job, never the parent.
                job_cancel = _LinkedCancelEvent(threading.Event(), lambda: bool(
                    (cancel_event is not None and cancel_event.is_set())
                    or (inherited is not None and inherited.is_set())
                    or (job_stop is not None and job_stop())))
            elif wait_timeout is not None:
                job_cancel = threading.Event()

            def run() -> dict[str, Any]:
                all_vectors: list[list[float]] = []
                observed_digest = None
                dimension = None
                for start in range(0, len(batch), batch_size):
                    if job_cancel is not None and job_cancel.is_set():
                        return cancelled
                    selected = batch[start:start + batch_size]
                    payload = {"model": model, "input": selected}
                    payload["truncate"] = False
                    # Preserve the scheduler's verified context when Ollama handles
                    # /api/embed. Omitting it can reload the runner at its default
                    # context, invalidating subsequent VRAM admission.
                    from .model_policy import ollama_embedding_options

                    payload["options"] = ollama_embedding_options(
                        config, model, config.get("models", {}).get("embedding_device", "")
                    )
                    try:
                        check_auxiliary_budget("embedding handoff")
                        # The transport validates the final payload at dispatch, including retries.
                        from .monotonic_deadline import current_deadline

                        deadline = current_deadline()
                        options = {}
                        if deadline is not None:
                            options.update(timeout=auxiliary_timeout(), deadline=deadline.deadline)
                        if job_cancel is not None:
                            options["should_stop"] = job_cancel.is_set
                        with auxiliary_boundary(config, "query" if query else "document"), auxiliary_call(model=model, kind="embedding", input_tokens=auxiliary_tokens(selected), completed=False):
                            response = self.runtime.request("/api/embed", payload, **options)
                    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                        return error.result()
                    response = reject_uncertain(response)
                    if not isinstance(response, dict):
                        return {"success": False, "error_code": "invalid_embedding_response",
                                "error": "The embedding backend returned an invalid response.",
                                "terminal": True, "retryable": False}
                    if response.get("success") is False:
                        return response
                    if "error" in response:
                        return {"success": False, "error": response["error"], "model": model}
                    vectors = response.get("embeddings")
                    dimension = _ollama_embedding_dimension(vectors, len(selected), dimension)
                    if dimension is None:
                        return {"success": False, "error_code": "invalid_embedding_vectors",
                                "error": "The embedding backend returned invalid vectors.",
                                "terminal": True, "retryable": False}
                    # A mutable Ollama tag may change while a batch is running.
                    # Publish vectors only with a freshly observed stable identity.
                    dispatch_digest = _normalize_ollama_embedding_digest(response.get("_lah_embedding_model_digest"))
                    digest = _observed_ollama_embedding_digest(self.runtime, model) if dispatch_digest is not None else None
                    if digest is None:
                        return {"success": False, "error_code": "embedding_identity_unavailable",
                                "error": "The embedding model identity could not be verified.",
                                "terminal": True, "retryable": False}
                    if dispatch_digest != digest or (observed_digest is not None and observed_digest != digest):
                        return {"success": False, "error_code": "embedding_identity_changed",
                                "error": "The embedding model changed during the request.",
                                "terminal": True, "retryable": False}
                    observed_digest = digest
                    all_vectors.extend(vectors)
                device = "cpu" if str(config.get("models", {}).get("embedding_device", "")).lower() == "cpu" else "unknown"
                return {"success": True, "model": model, "backend": "ollama", "device": device,
                        "model_digest": observed_digest, "embedding_dimension": dimension, "embeddings": all_vectors}

            is_bg = background if background is not None else (priority <= 1)
            submit_options = {"cancel_event": job_cancel} if job_cancel is not None else {}
            try:
                return reject_uncertain(self.scheduler.submit(
                    model, source="embed", execute=run, priority=priority,
                    background=is_bg, wait_timeout=wait_timeout, **submit_options,
                ))
            except SchedulerAdmissionTimeoutError as exc:
                return exc.result(model)
            except (SchedulerCancelledError, SchedulerTimeoutError) as exc:
                pending = exc.state == "pending"
                outcome = "cancelled" if isinstance(exc, SchedulerCancelledError) else "timed_out"
                result = {"success": False, outcome: True, "error": str(exc), "error_code": exc.error_code,
                          "job_id": exc.job_id, "scheduler_state": exc.state,
                          "terminal": pending, "retryable": False}
                if pending:
                    result.update(request_not_sent=True, operation_not_started=True)
                else:
                    result.update(outcome_unknown=True, cleanup_unconfirmed=True)
                return result

        if backend in {"auto", "sentence-transformers", "openvino"}:
            # EmbeddingModel owns the provenance-aware cache. The outer cache
            # is keyed only by the configured name and can mix model spaces.
            result = encode_uncached(list(texts))
            if not isinstance(result, dict):
                return {"success": False, "error": "embedding failed"}
            output = result
        else:
            # A mutable Ollama tag does not establish which model produced a
            # vector. Deduplicate within this request, but do not reuse a vector
            # across calls without an execution-bound model identity.
            unique_texts = list(dict.fromkeys(texts))
            result = encode_uncached(unique_texts)
            if not isinstance(result, dict) or result.get("success") is not True:
                return result if isinstance(result, dict) else {"success": False, "error": "embedding failed"}
            vectors = result.get("embeddings")
            if not isinstance(vectors, list) or len(vectors) != len(unique_texts):
                return {"success": False, "error": "embedding count mismatch"}
            by_text = dict(zip(unique_texts, vectors))
            output = dict(result)
            output["embeddings"] = [by_text[text] for text in texts]

        return output

    def _context_evidence_current(self, value: Any) -> bool:
        if not isinstance(value, dict) or value.get("success") is False:
            return True
        evidence = value.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            return True
        evidence_store = getattr(self, "evidence_store", None)
        if len(evidence) > 64:
            return False
        try:
            evidence_ids = [
                item.get("evidence_id")
                for item in evidence
                if isinstance(item, dict)
            ]
            if len(evidence_ids) != len(evidence):
                return False
            validate_many = getattr(evidence_store, "validate_current_many", None)
            if callable(validate_many):
                return validate_many(evidence_ids) is True
            validate = getattr(evidence_store, "validate_current", None)
            if not callable(validate):
                return False
            return all(isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
                       and bool(item["evidence_id"]) and validate(item["evidence_id"]) is True
                       for item in evidence)
        except Exception:
            return False

    def _repo_cached(
        self, operation: str, root: str, params: dict[str, Any], compute: Any,
        *, state_override: dict[str, Any] | None = None,
        cache_results: bool = True,
    ) -> dict[str, Any]:
        # Worktrees/temp repositories can disappear between an agent request and a
        # coalesced background computation. Treat that as a stale input, not a hub 500.
        try:
            self._touch_project(root)
            tracker = getattr(self, "repo_state", None)

            if not cache_results:
                state = state_override if isinstance(state_override, dict) else self._repo_cache_state(root) or {}
            elif operation in {"search", "det:extract-api-spec"} and tracker is not None:
                # Exact search counts and API inventories cover the whole repository.
                # A TTL-cached fingerprint cannot prove that new source files
                # have not appeared since the previous request.
                state = (
                    state_override if isinstance(state_override, dict)
                    else tracker.fingerprint(root, force=True) or {}
                )
            else:
                state = self._repo_cache_state(root) or {}
            fingerprint = state.get("fingerprint")
            changed_files = state.get("changed_files")
            search_state_incomplete = operation == "search" and (
                bool(state.get("degraded") or state.get("stale") or state.get("truncated"))
                or bool(params.get("force_include_patterns"))
                or (isinstance(changed_files, int) and not isinstance(changed_files, bool)
                    and changed_files > getattr(tracker, "max_changed_paths", changed_files))
            )
            if not cache_results:
                raw = compute()
                hit = coalesced = False
                cache_degraded = bool(state.get("degraded", False))
                cache_reason = ("inline_code_current_source" if operation == "code-index"
                                and params.get("include_code") is True else "live_source_search")
            elif not isinstance(fingerprint, str) or not fingerprint.strip() or search_state_incomplete:
                raw = compute()
                hit = coalesced = False
                cache_degraded = True
                cache_reason = "incomplete_search_fingerprint" if search_state_incomplete else "missing_or_invalid_fingerprint"
            else:
                # Physical-root identity isolates clean clones with otherwise
                # identical fingerprints while collapsing lexical aliases.
                cache_identity = {
                    "op": operation,
                    "root": canonical_root(root),
                    "state": fingerprint,
                    "params": params,
                }
                if operation in {"code-index", "deterministic"}:
                    # Older entries may contain answers from an incomplete foreground refresh.
                    cache_identity["version"] = 2
                key = stable_hash(cache_identity)
                raw, hit, coalesced = self.repo_flight.get_or_compute(key, compute)
                cache_degraded = bool(state.get("degraded", False))
                cache_reason = state.get("degraded_reason")
        except (FileNotFoundError, ValueError) as exc:
            return {
                "success": False,
                "stale_root": True,
                "error": str(exc),
                "error_type": type(exc).__name__,
                "error_code": "stale_repository_input",
                "status_code": 409,
                "terminal": True,
                "retryable": False,
                "operation": operation,
            }
        if operation in {"hybrid-context", "deterministic-context", "fast-context"}:
            # Reuse the existing bounded current-evidence proof once per
            # distinct result, including read-only fast context cache entries.
            current = self._context_evidence_current(raw)
            if not current and (hit or coalesced):
                raw = compute()
                hit = coalesced = False
                cache_degraded = True
                cache_reason = "stale_context_evidence"
                current = self._context_evidence_current(raw)
            if not current:
                failure = {"success": False, "terminal": True, "retryable": False, "stale": True,
                           "root": root, "operation": operation,
                           "error": "context source evidence is stale or cannot be verified"}
                if operation == "fast-context":
                    failure.update(status_code=409, error_code="stale_context_evidence", context="", evidence=[])
                return failure
        if isinstance(raw, dict):
            result = copy.deepcopy(raw)
            result.pop("_cacheable", None)
        elif raw is not None:
            result = {"result": raw, "success": True}
        else:
            result = {"success": False, "error": f"{operation} computation failed"}
        result["workspace_cache"] = {
            "hit": bool(hit), "coalesced": bool(coalesced), "operation": operation,
            "fingerprint": state.get("fingerprint"), "kind": state.get("kind"),
            "degraded": cache_degraded, "reason": cache_reason,
            "stale": bool(state.get("stale", False)),
        }
        # Promote mechanical cache reuse to the common HTTP contract. This lets
        # clients reuse repository answers and makes endpoint cache hit telemetry
        # comparable with generation cache telemetry.
        if operation == "det:extract-api-spec":
            result["workspace_cache"]["truncated"] = bool(state.get("truncated", False))
        result["cache_hit"] = bool(hit)
        result["coalesced"] = bool(coalesced)
        result["cache_layer"] = "workspace" if hit else "workspace-miss"
        if isinstance(raw, dict) and "preprocessed_hit" in raw:
            result["preprocessed_hit"] = bool(raw["preprocessed_hit"])
        return result

    def repo_profile(self, root: str) -> dict[str, Any]:
        return self._repo_cached("profile", root, {}, lambda: self.repo_tools.project_profile(root))

    @request_budgeted
    def repo_search(
        self,
        root: str,
        query: str,
        top_k: int = 12,
        context_lines: int | None = None,
        enrich: bool = False,
        path_hints: list[Any] | tuple[Any, ...] | None = None,
        scope: str = "repo_search",
        *,
        limit: int | None = None,
        offset: int = 0,
        search_mode: str | None = None,
        exact_count: bool = True,
        execution_budget: dict[str, int | float] | None = None,
        search_snapshot: bool = False,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        from .service_repo_search import repo_search as _impl_repo_search
        from .request_budget import ExecutionBudget, _validated_limits, current_execution_budget
        requested_budget = None
        if execution_budget is not None:
            # Nested requests share the active ledger, but must still validate
            # an explicitly supplied allowance against the server ceilings.
            ExecutionBudget.from_request(self.config, {"execution_budget": execution_budget}, action="search")
            requested_budget = _validated_limits(execution_budget, complete=False)
        if search_snapshot is not False or expected_revision is not None:
            if type(search_snapshot) is not bool:
                return {"success": False, "error": "search_snapshot must be a boolean", "status_code": 400,
                        "terminal": True, "retryable": False}
            from .search_snapshot import snapshot_search
            return snapshot_search(
                self.config, lambda root, query, **options: _impl_repo_search(self, root, query, **options),
                root=root, query=query, limit=limit if limit is not None else top_k, offset=offset,
                expected_revision=expected_revision,
                budget={"requested": requested_budget, "effective": dict(current_execution_budget().limits)
                        if current_execution_budget() is not None else None},
                options={"top_k": top_k, "context_lines": context_lines, "enrich": enrich,
                         "path_hints": path_hints, "scope": scope, "search_mode": search_mode,
                         "exact_count": exact_count},
            )
        return _impl_repo_search(
            self,
            root,
            query,
            top_k=top_k,
            context_lines=context_lines,
            enrich=enrich,
            path_hints=path_hints,
            scope=scope,
            limit=limit,
            offset=offset,
            search_mode=search_mode,
            exact_count=exact_count,
        )

    def _repo_rag_search(self, *args: Any, **kwargs: Any) -> Any:
        from .service_repo_search import _repo_rag_search as _impl_rag_search
        return _impl_rag_search(self, *args, **kwargs)

    def _hint_directory_candidates(self, *args: Any, **kwargs: Any) -> Any:
        from .service_repo_search import _hint_directory_candidates as _impl_hint_dir
        return _impl_hint_dir(*args, **kwargs)

    def _repo_search_lexical(self, *args: Any, **kwargs: Any) -> Any:
        from .service_repo_search import _repo_search_lexical as _impl_lexical
        return _impl_lexical(self, *args, **kwargs)

    def _refresh_changed_intelligence(self, root: str) -> bool:
        """Synchronize only Git-changed files before serving a cache-miss intelligence query.

        Preprocessing remains the bulk indexer. This foreground safety net prevents a
        just-edited file from forcing a full rebuild or returning stale deterministic
        facts while the background pipeline is still catching up.
        """
        try:
            state = self._repo_cache_state(root)
            # Background preprocessing owns incremental index updates while active.
            # Do not duplicate that work synchronously inside a foreground query;
            # the durable index is safer than making the feature wait on a large batch.
            if state.get("kind") == "preprocessed-watcher":
                return (state.get("status") == "complete" and state.get("phase") == "complete"
                        and state.get("changed_files") == 0
                        and not state.get("degraded") and not state.get("stale"))
            if state.get("degraded") or state.get("stale") or state.get("truncated"):
                return False
            if state.get("changed_paths"):
                from .operational_mode import load_operational_mode
                from .state_paths import configured_state_dir
                mode = load_operational_mode(configured_state_dir(getattr(self, "config", None), create=False))
                if mode.degraded or mode.mode != "active":
                    # Read-only lookup remains available. Do not turn it into
                    # synchronous indexing while foreground work is paused.
                    return False
            fp = str(state.get("fingerprint") or "")
            base = Path(root).expanduser().resolve()
            if not fp:
                return self._refresh_index_paths(base, fp, state)
            key = stable_hash({"op": "foreground-index-refresh", "root": str(base), "fingerprint": fp})
            refreshed, _ = self.flight_group.do(key, lambda: self._refresh_index_paths(base, fp, state))
            return refreshed
        except (OSError, sqlite3.Error, ValueError) as refresh_exc:
            logger.debug("Changed-file intelligence refresh skipped (%s)", type(refresh_exc).__name__)
            return False

    def _refresh_index_paths(self, base: Path, fp: str, state: dict[str, Any]) -> bool:
        root_key = str(base)
        try:
            with self._index_refresh_lock:
                if fp and self._index_refresh_state.get(root_key) == fp:
                    return True
            raw_paths = state.get("changed_paths", [])
            if (not isinstance(raw_paths, (list, tuple)) or len(raw_paths) > 256
                    or (type(state.get("changed_files")) is int and state["changed_files"] > len(raw_paths))):
                # Foreground work cannot prove the whole index current from a
                # bounded prefix. Leave reconciliation to preprocessing.
                return False
            paths = [str(x) for x in raw_paths]
            if not paths:
                with self._index_refresh_lock:
                    if fp:
                        self._index_refresh_state[root_key] = fp
                return True
            existing: list[tuple[str, str]] = []
            missing: list[str] = []
            complete = True
            for rel in paths:
                try:
                    target = (base / rel).resolve(strict=False)
                    target.relative_to(base)
                except (OSError, RuntimeError, ValueError) as path_exc:
                    if isinstance(path_exc, OSError):
                        complete = False
                    logger.debug(
                        "Changed-file path skipped (%s)",
                        type(path_exc).__name__,
                    )
                    continue
                try:
                    regular = stat.S_ISREG(target.stat().st_mode)
                except (FileNotFoundError, NotADirectoryError):
                    regular = False
                if regular:
                    try:
                        existing.append((rel, self.repo_tools._hash_file_only(target)))
                    except (OSError, ValueError) as hash_exc:
                        complete = False
                        logger.debug(
                            "Changed-file hash skipped (%s)",
                            type(hash_exc).__name__,
                        )
                else:
                    missing.append(rel)
            if self.code_index is not None:
                # A changed source path is not evidence that the Hub used it.
                # Refresh only paths already admitted by demand-driven
                # preprocessing; new paths wait for actual evidence use.
                reindex_existing = getattr(self.code_index, "files_needing_reindex", None)
                indexed_changes = (
                    reindex_existing(str(base), existing, only_existing=True)
                    if existing and callable(reindex_existing) else []
                )
                if indexed_changes and hasattr(self.code_index, "update_files_batch"):
                    outcome = self.code_index.update_files_batch(str(base), indexed_changes)
                    if outcome.get("success") is False or outcome.get("coverage_complete") is False:
                        complete = False
                for rel in missing:
                    try:
                        outcome = self.code_index.update_file(str(base), rel)
                        if outcome.get("success") is False:
                            complete = False
                    except (OSError, sqlite3.Error, ValueError) as index_exc:
                        complete = False
                        logger.debug(
                            "CodeIndex changed-file update skipped (%s)",
                            type(index_exc).__name__,
                        )
            if self.deterministic is not None and getattr(self.deterministic, "enabled", True):
                if existing and hasattr(self.deterministic, "update_files_batch"):
                    outcome = self.deterministic.update_files_batch(str(base), existing)
                    if outcome.get("success") is False or outcome.get("failed"):
                        complete = False
                for rel in missing:
                    try:
                        outcome = self.deterministic.update_file(str(base), rel)
                        if outcome.get("success") is False:
                            complete = False
                    except (OSError, sqlite3.Error, ValueError) as index_exc:
                        complete = False
                        logger.debug(
                            "Deterministic changed-file update skipped (%s)",
                            type(index_exc).__name__,
                        )
            with self._index_refresh_lock:
                if fp and complete:
                    self._index_refresh_state[root_key] = fp
                    if len(self._index_refresh_state) > 256:
                        self._index_refresh_state.pop(next(iter(self._index_refresh_state)), None)
            return complete
        except (OSError, sqlite3.Error, ValueError) as refresh_exc:
            # Query correctness still falls back to the last durable index plus exact
            # lexical/source tools; this accelerator must never turn a query into 500.
            logger.debug(
                "Changed-file intelligence refresh skipped (%s)",
                type(refresh_exc).__name__,
            )
            return False

    def deterministic_query(self, root: str, query: str, limit: int = 24) -> dict[str, Any]:
        if self.deterministic is None:
            return {"success": False, "error": "deterministic engine unavailable", "confidence": 0.0}
        if self.learner is not None:
            try: self.learner.record(root, query)
            except Exception: pass
        try:
            canonical = deterministic_query_cache_identity(
                query,
                self.deterministic.classify_intent(query).get("intent", "general"),
                self.deterministic._terms(query),
                limit,
            )
        except Exception:
            # If intent/terms are unavailable, never collapse distinct raw queries.
            canonical = {"query_shape_version": 2, "query": query, "limit": limit}
        def compute() -> dict[str, Any]:
            refreshed = self._refresh_changed_intelligence(root)
            result = self.deterministic.query(root, query, limit)
            if refreshed is False:
                result = {**result, "stale": True, "degraded": True, "_cacheable": False}
            return result
        return self._repo_cached("deterministic", root, canonical, compute)

    def code_query(self, root: str, query: str, limit: int = 24, include_code: bool = False, offset: int = 0) -> dict[str, Any]:
        bounds_error = pagination_bounds_error(limit, offset)
        if bounds_error:
            return {"success": False, "error": bounds_error, "status_code": 400,
                    "limit": limit if isinstance(limit, int) and not isinstance(limit, bool) and 1 <= limit <= MAX_PAGE_SIZE else None,
                    "offset": offset if isinstance(offset, int) and not isinstance(offset, bool) and 0 <= offset < MAX_PAGE_WINDOW else None,
                    "total_matches": 0, "has_more": False, "symbols": []}
        if self.code_index is None:
            return {"success": False, "error": "code index unavailable", "status_code": 503, "limit": limit, "offset": offset, "total_matches": 0, "has_more": False, "symbols": []}
        if self.learner is not None:
            try: self.learner.record(root, query)
            except Exception: pass
        try:
            # Exact identifier lookup differs from a token-equivalent fuzzy
            # query (generate_tests versus generate tests).
            canonical = {"query": query, "terms": sorted(set(self.code_index._query_terms(query))), "limit": limit, "offset": offset, "include_code": include_code}
        except Exception:
            canonical = {"query": " ".join(query.lower().split()), "limit": limit, "offset": offset, "include_code": include_code}
        # Refresh before selecting the cache key because a successful refresh
        # can advance the index generation.
        refreshed = self._refresh_changed_intelligence(root)
        canonical["index_generation"] = self._code_index_generation()
        def compute() -> dict[str, Any]:
            indexed_source_hashes: dict[str, str] = {}
            query_options = {"_indexed_source_hashes": indexed_source_hashes} if include_code else {}
            res = self.code_index.query(root, query, limit=limit, offset=offset, **query_options)
            if isinstance(res, dict):
                if refreshed is False:
                    res = {**res, "stale": True, "degraded": True, "_cacheable": False}
                res["preprocessed_hit"] = bool(res.get("success") and res.get("symbols"))
                if include_code and res.get("success") is True and isinstance(res.get("symbols"), list):
                    for sym in res["symbols"][:5]:
                        if not isinstance(sym, dict):
                            continue
                        for field in ("code", "code_snapshot_matches_index", "code_unavailable_reason", "code_truncated"):
                            sym.pop(field, None)
                        fp, sl, el = sym.get("path"), sym.get("line"), sym.get("end_line")
                        digest = indexed_source_hashes.get(fp) if type(fp) is str else None
                        if (refreshed is False or self.repo_tools is None or digest is None
                                or not isinstance(res.get("root"), str) or not res["root"]
                                or type(sl) is not int or type(el) is not int or not 1 <= sl <= el):
                            sym["code_unavailable_reason"] = "indexed_source_unverified"
                            continue
                        end = min(el, sl + 60)
                        try:
                            slice_res = self.repo_tools.file_slice(root, fp, start_line=sl, end_line=end, max_chars=2500)
                        except (OSError, RuntimeError, ValueError):
                            slice_res = None
                        if (isinstance(slice_res, dict) and slice_res.get("success") is True
                                and slice_res.get("root") == res["root"] and slice_res.get("path") == fp
                                and type(slice_res.get("start_line")) is int and slice_res["start_line"] == sl
                                and type(slice_res.get("end_line")) is int and slice_res["end_line"] == end
                                and slice_res.get("file_sha256") == digest and isinstance(slice_res.get("text"), str)):
                            sym["code"] = slice_res["text"]
                            sym["code_snapshot_matches_index"] = True
                            if slice_res.get("truncated") is True:
                                sym["code_truncated"] = True
                        else:
                            sym["code_unavailable_reason"] = "indexed_source_mismatch_or_unavailable"
            return res
        if refreshed is False or include_code:
            return self._repo_cached("code-index", root, canonical, compute, cache_results=False)
        return self._repo_cached("code-index", root, canonical, compute)

    def repo_investigate(
        self,
        root: str,
        query: str,
        path: str = "",
        include_code: bool = True,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Single-roundtrip smart investigation for cloud models."""
        cq_res = self.code_query(root, query, limit=limit, include_code=include_code)
        symbols = cq_res.get("symbols", []) if isinstance(cq_res, dict) else []

        search_hits = []
        if len(symbols) < 2:
            s_res = self.repo_search(root, query, top_k=limit)
            if isinstance(s_res, dict):
                search_hits = s_res.get("results", []) or s_res.get("hits", [])
                if include_code and self.repo_tools is not None:
                    for hit in search_hits[:3]:
                        h_path = hit.get("path") or hit.get("file")
                        h_line = int(hit.get("line") or 1)
                        if h_path:
                            sl_res = self.repo_tools.file_slice(root, h_path, start_line=max(1, h_line - 5), end_line=h_line + 30, max_chars=2000)
                            if sl_res.get("success"):
                                hit["code"] = sl_res.get("text")

        primary_sym = symbols[0].get("name", "") if symbols else (search_hits[0].get("name", "") if search_hits else query)
        callers: list[dict[str, Any]] = []
        if primary_sym and self.code_index is not None:
            try:
                ref_res = self.code_index.find_referencing_symbols(root, primary_sym)
                if isinstance(ref_res, dict) and ref_res.get("success"):
                    callers = ref_res.get("references", [])[:10]
            except (OSError, sqlite3.Error, ValueError) as reference_exc:
                logger.debug(
                    "Repository investigation references skipped (%s)",
                    type(reference_exc).__name__,
                )

        related_tests: list[str] = []
        try:
            target_files = [s.get("file") for s in symbols if s.get("file")]
            if target_files:
                aff_res = self.affected_tests(root, changed_paths=target_files)
                if isinstance(aff_res, dict):
                    related_tests = aff_res.get("test_files", [])[:5]
        except (OSError, sqlite3.Error, ValueError) as tests_exc:
            logger.debug(
                "Related test lookup skipped (%s)",
                type(tests_exc).__name__,
            )

        return {
            "success": True,
            "query": query,
            "root": root,
            "primary_symbol": primary_sym,
            "symbols": symbols[:limit],
            "search_hits": search_hits[:limit] if not symbols else [],
            "callers": callers[:10],
            "related_tests": related_tests,
            "cascade_layers": ["code_index", "tests"] if symbols else ["search", "tests"],
        }

    def repo_diagnose(self, root: str, text: str) -> dict[str, Any]:
        """Parse stack traces / crash logs and fetch inline code snippets for each frame."""
        resolved_root = canonical_root(root)
        if not Path(resolved_root).is_dir():
            return {"success": False, "error": "Root directory does not exist"}

        if not text or not text.strip():
            return {"success": False, "error": "No traceback or error log text provided"}

        py_pat = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>\w+))?')
        js_pat = re.compile(r'at\s+(?:(?P<func>[^\s(]+)\s+\()?(?P<file>[^:()\s]+):(?P<line>\d+):(?P<col>\d+)\)?')
        cs_pat = re.compile(r'at\s+(?P<func>[^\s]+)\s+in\s+(?P<file>[^:]+):line\s+(?P<line>\d+)')
        go_pat = re.compile(r'(?P<file>[^\s:]+\.go):(?P<line>\d+)(?:\s+\+0x[0-9a-f]+)?')
        rs_pat = re.compile(r'at\s+(?P<file>[^:]+\.rs):(?P<line>\d+):(?P<col>\d+)')
        gen_pat = re.compile(r'(?P<file>[a-zA-Z0-9_./\\-]+\.[a-zA-Z0-9_]+):(?P<line>\d+)')

        raw_frames: list[dict[str, Any]] = []
        lines = text.splitlines()

        error_type = ""
        error_message = ""
        for line in reversed(lines):
            line_str = line.strip()
            if not line_str:
                continue
            err_m = re.search(r'\b(?P<type>[A-Z][A-Za-z0-9_]*(?:Error|Exception|Panic|Failure))\s*:\s*(?P<msg>.*)', line_str)
            if err_m:
                error_type = err_m.group("type")
                error_message = err_m.group("msg").strip()
                break
            if line_str.startswith("AssertionError") or line_str.startswith("FAILED") or line_str.startswith("panic:"):
                parts = line_str.split(":", 1)
                error_type = parts[0].strip()
                error_message = parts[1].strip() if len(parts) > 1 else ""
                break

        for line in lines:
            m = py_pat.search(line) or js_pat.search(line) or cs_pat.search(line) or rs_pat.search(line) or go_pat.search(line) or gen_pat.search(line)
            if m:
                d = m.groupdict()
                raw_frames.append({
                    "file": d.get("file", "").replace("\\", "/").strip(),
                    "line": int(d.get("line", 1)),
                    "function": d.get("func", ""),
                })

        base_path = Path(resolved_root)
        processed_frames: list[dict[str, Any]] = []
        seen = set()

        for f in raw_frames:
            f_str = f["file"]
            ln = f["line"]
            rel = f_str
            in_project = False
            try:
                candidate = base_path / f_str
                if not candidate.is_absolute():
                    raise ValueError("traceback path is not absolute under the project")
                # Reject lexical escapes before resolving, then require physical
                # containment as well. Never search the Hub process cwd.
                Path(abspath(candidate)).relative_to(base_path)
                target = candidate.resolve(strict=False)
                rel = target.relative_to(base_path).as_posix()
                in_project = target.is_file()
            except (OSError, RuntimeError, ValueError):
                pass

            key = (rel, ln)
            if key in seen:
                continue
            seen.add(key)

            snippet = ""
            if in_project:
                slice_res = self.repo_tools.file_slice(resolved_root, rel, start_line=max(1, ln - 4), end_line=ln + 4, max_chars=1200)
                if slice_res.get("success"):
                    snippet = slice_res.get("text", "")

            processed_frames.append({
                "file": rel,
                "line": ln,
                "function": f.get("function", ""),
                "in_project": in_project,
                "snippet": snippet,
            })

        project_frames = [pf for pf in processed_frames if pf["in_project"]]
        root_cause = project_frames[-1] if project_frames else (processed_frames[-1] if processed_frames else None)

        return {
            "success": True,
            "root": resolved_root,
            "error_type": error_type or "UnknownError",
            "error_message": error_message,
            "frames_count": len(processed_frames),
            "project_frames_count": len(project_frames),
            "frames": processed_frames,
            "root_cause": root_cause,
        }

    def repo_briefing(self, root: str) -> dict[str, Any]:
        """Produce an ultra-compact (<300 token) project orientation snapshot for cloud models."""
        resolved_root = canonical_root(root)
        base = Path(resolved_root)
        if not base.is_dir():
            return {"success": False, "error": "Root directory does not exist"}

        manifests: list[str] = []
        stack_types: list[str] = []
        test_commands: list[str] = []

        if (base / "pyproject.toml").is_file() or (base / "setup.py").is_file() or (base / "requirements.txt").is_file():
            stack_types.append("Python")
            manifests.extend([m for m in ("pyproject.toml", "setup.py", "requirements.txt") if (base / m).is_file()])
            test_commands.append("pytest")
        if (base / "package.json").is_file():
            stack_types.append("TypeScript/JavaScript")
            manifests.append("package.json")
            test_commands.append("npm test")
        if any(base.glob("*.csproj")) or any(base.glob("*.sln")):
            stack_types.append("C# / .NET")
            test_commands.append("dotnet test")
        if (base / "Cargo.toml").is_file():
            stack_types.append("Rust")
            manifests.append("Cargo.toml")
            test_commands.append("cargo test")
        if (base / "go.mod").is_file():
            stack_types.append("Go")
            manifests.append("go.mod")
            test_commands.append("go test ./...")

        common_entries = [
            "src/main.py", "main.py", "app.py", "src/index.ts", "src/index.js",
            "Program.cs", "main.go", "src/main.rs"
        ]
        entry_points = [e for e in common_entries if (base / e).is_file()]

        branch = "unknown"
        dirty_files: int | None = None
        dirty_status_complete = False
        recent_commits: list[str] = []
        try:
            cp_branch = run_hidden(
                ["git", "branch", "--show-current"],
                cwd=str(base), capture_output=True, text=True, encoding="utf-8", errors="replace",
                check=False, timeout=2, max_output_bytes=8_000, **hidden_run_kwargs(),
            )
            if cp_branch.returncode == 0:
                branch = cp_branch.stdout.strip()

            cp_status = run_hidden(
                ["git", "status", "--porcelain"],
                cwd=str(base), capture_output=True, text=True, encoding="utf-8", errors="replace",
                check=False, timeout=2, max_output_bytes=1_000_000, **hidden_run_kwargs(),
            )
            if cp_status.returncode == 0 and not getattr(cp_status, "stdout_truncated", False):
                dirty_files = len([l for l in cp_status.stdout.splitlines() if l.strip()])
                dirty_status_complete = True

            cp_log = run_hidden(
                ["git", "log", "-n", "3", "--oneline"],
                cwd=str(base), capture_output=True, text=True, encoding="utf-8", errors="replace",
                check=False, timeout=2, max_output_bytes=8_000, **hidden_run_kwargs(),
            )
            if cp_log.returncode == 0 and not getattr(cp_log, "stdout_truncated", False):
                recent_commits = [l.strip() for l in cp_log.stdout.splitlines() if l.strip()]
        except Exception:
            pass

        active_task = None
        task_store = getattr(self, "task_store", None)
        if task_store is not None:
            try:
                active_task = task_store.get_active_task(repo_root=resolved_root)
            except Exception:
                active_task = None

        dirty_summary = f"{dirty_files} dirty" if dirty_status_complete else "dirty count unknown"
        brief_card = (
            f"**Repo**: {base.name} | **Branch**: {branch} ({dirty_summary})\n"
            f"**Stack**: {', '.join(stack_types) or 'Generic'} | **Manifests**: {', '.join(manifests) or 'None'}\n"
            f"**Test Runner**: {', '.join(test_commands) or 'None'}\n"
            f"**Entrypoints**: {', '.join(entry_points) or 'None'}\n"
            f"**Recent**: {recent_commits[0] if recent_commits else 'No git history'}"
        )

        return {
            "success": True,
            "root": resolved_root,
            "repo_name": base.name,
            "stack": stack_types,
            "manifests": manifests,
            "test_commands": test_commands,
            "entry_points": entry_points,
            "git": {
                "branch": branch,
                "dirty_files": dirty_files,
                "status_complete": dirty_status_complete,
                "recent_commits": recent_commits,
            },
            "active_task": active_task,
            "markdown_card": brief_card,
        }

    def repo_map(self, root: str, max_symbols: int = 120) -> dict[str, Any]:
        def compute() -> dict[str, Any]:
            indexed_paths = None
            if self.preprocessor is not None:
                try:
                    indexed_paths = self.preprocessor.indexed_paths(root)
                except Exception:
                    indexed_paths = None
            if indexed_paths:
                res = self.repo_tools.repo_map(root, max_symbols, paths=indexed_paths)
                if isinstance(res, dict):
                    res["preprocessed_hit"] = True
                return res
            res = self.repo_tools.repo_map(root, max_symbols)
            if isinstance(res, dict):
                res["preprocessed_hit"] = False
            return res

        return self._repo_cached("map", root, {"max_symbols": max_symbols}, compute)

    def deterministic_operation(self, operation: str, root: str, params: dict[str, Any], compute: Any, *, cache_results: bool = True) -> dict[str, Any]:
        """Cache expensive deterministic analyses by repository fingerprint.

        These operations are pure derived views of repository state. Sharing the same
        cache with search/context prevents HTTP, desktop, MCP and local-model callers from
        independently repeating AST/security/test/dependency scans.
        """
        def wrapped_compute() -> dict[str, Any]:
            res = compute()
            if isinstance(res, dict):
                res["preprocessed_hit"] = bool(res.get("success", True))
            return res
        return self._repo_cached(f"det:{operation}", root, params, wrapped_compute, cache_results=cache_results)

    def _repository_test_impact_service(self):
        from .repository_test_impact import RepositoryTestImpactService

        return RepositoryTestImpactService(
            self.deterministic,
            self.deterministic_operation,
        )

    def test_matrix(self, root: str, changed_paths: list[str] | None = None) -> dict[str, Any]:
        return self._repository_test_impact_service().test_matrix(root, changed_paths=changed_paths)

    def affected_tests(
        self,
        root: str,
        changed_paths: list[str] | None = None,
        base: str = "HEAD",
        path_hints: list[Any] | tuple[Any, ...] | None = None,
    ) -> dict[str, Any]:
        from .service_affected_tests import affected_tests
        return affected_tests(self, root, changed_paths=changed_paths, base=base, path_hints=path_hints)

    def repo_topology(self, root: str) -> dict[str, Any]:
        return self.deterministic_operation("repo-topology", root, {}, lambda: self.deterministic.repo_topology(root))

    def ast_rename(self, root: str, file_path: str, old_symbol: str, new_symbol: str, apply_changes: bool = False) -> dict[str, Any]:
        return self.deterministic.ast_rename(root, file_path, old_symbol, new_symbol, apply_changes=apply_changes)

    def generate_mocks(self, root: str, file_path: str, symbol: str) -> dict[str, Any]:
        return self.deterministic.generate_mocks(root, file_path, symbol)

    def _continue_change_snapshot(
        self, root: str, cursor: str, *, cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        from .change_snapshot_sessions import (
            DATABASE_NAME, INITIAL_SNAPSHOT_WORK_PAGE_PATHS, MAX_DEPENDENCY_GRAPH_PAGE_RECORDS,
            MAX_GRAPH_INDEX_PAGE_PATHS, MAX_PAGE_PATHS,
            MAX_REVALIDATION_PAGE_PATHS, MAX_SNAPSHOT_WORK_PAGE_PATHS,
            advance_session, count_pending_path_records, mark_stale,
            read_finalization_state, read_path_page, read_session, store_path_records,
        )
        from .change_dependencies import advance_snapshot_dependency_graph
        from .state_paths import configured_state_dir
        from .split_changes import _cancelled_observation
        cancel_options = {"cancel_event": cancel_event} if cancel_event is not None else {}

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_observation()

        canonical = str(Path(root).resolve())
        database = configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME
        try:
            session = read_session(database, cursor=cursor, canonical_root=canonical)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc), "terminal": True,
                    "retryable": False, "restart_required": True, "commit_ready": False,
                    "git_visible_observation_complete": False}
        payload = session["payload"]
        aggregate = payload.get("result")
        if not isinstance(aggregate, dict) or aggregate.get("success") is not True:
            return {"success": False, "error": "Git snapshot session payload is invalid",
                    "terminal": True, "retryable": False, "restart_required": True, "commit_ready": False}

        def recovered_response(recovered: dict[str, Any]) -> dict[str, Any]:
            output = dict(recovered["payload"]["result"])
            output["clusters"] = []
            output["unavailable_patch_scopes"] = []
            output["continuation_recovered"] = True
            output["continuation_sequence"] = recovered["sequence"]
            recovery_cursor = recovered["recovery_cursor"]
            if recovery_cursor:
                output["continuation_token"] = recovery_cursor
                output["continuation_state"] = recovered["state"]
                output["git_visible_observation_complete"] = False
                output["commit_ready"] = False
            else:
                output["continuation_state"] = "finalized"
                output["git_visible_observation_complete"] = recovered["state"] == "finalized"
                if recovered["state"] == "finalized":
                    records = read_path_page(database, session_id=recovered["session_id"], limit=MAX_PAGE_PATHS)
                    output["clusters"] = [record["cluster"] for record in records
                                          if isinstance(record.get("cluster"), dict)]
                    output["unavailable_patch_scopes"] = [
                        item for record in records for item in record.get("unavailable_patch_scopes", [])
                    ]
                else:
                    output["commit_ready"] = False
            return output

        if session.get("replayed"):
            return recovered_response(session)

        state = session["state"]
        session_id = session["session_id"]
        try:
            finalization_state = read_finalization_state(database, session_id=session_id)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc), "terminal": True,
                    "retryable": False, "restart_required": True, "commit_ready": False}
        final_result: dict[str, Any] | None = None
        retryable_revalidation_budget = False
        key = "capture_after_path" if state == "capturing" else "revalidation_after_path"
        pending_kind = "capture" if state == "capturing" else "revalidation"
        page_limit_key = f"{pending_kind}_page_limit"
        page_ceiling_key = f"{pending_kind}_page_ceiling"
        page_limit = payload.get(page_limit_key, INITIAL_SNAPSHOT_WORK_PAGE_PATHS)
        page_ceiling = payload.get(page_ceiling_key, MAX_SNAPSHOT_WORK_PAGE_PATHS)
        if (type(page_limit) is not int or not 1 <= page_limit <= MAX_SNAPSHOT_WORK_PAGE_PATHS
                or type(page_ceiling) is not int or not 1 <= page_ceiling <= MAX_SNAPSHOT_WORK_PAGE_PATHS
                or page_limit > page_ceiling):
            return {"success": False, "error": "Git snapshot work page limit is invalid",
                    "terminal": True, "retryable": False, "restart_required": True,
                    "commit_ready": False}
        selected_records = read_path_page(
            database, session_id=session_id, after_path=str(payload.get(key, "")),
            limit=page_limit, pending=pending_kind,
        )
        if not selected_records and count_pending_path_records(database, session_id=session_id, pending=pending_kind):
            payload[key] = ""
            selected_records = read_path_page(database, session_id=session_id, limit=page_limit, pending=pending_kind)
        current_page_records: list[dict[str, Any]] = []
        graph_records: list[tuple[str, str, dict[str, Any]]] = []
        if selected_records:
            selected = [record["path"] for record in selected_records]
            while True:
                current = self.deterministic.split_changes(
                    root, selected, path_scoped_inventory=True, **cancel_options,
                )
                if current.get("cancelled") is True:
                    return _cancelled_observation()
                if current.get("success") is not True:
                    return current
                meta = current.get("git_snapshot_metadata") or {}
                worktree_id = str(meta.get("git_dir", ""))
                if ((current.get("snapshot_fingerprint_scope") != "selected_paths"
                     and current.get("snapshot_fingerprint") != session["snapshot_fingerprint"])
                        or worktree_id != session["worktree_id"]):
                    mark_stale(database, session_id=session_id, canonical_root=canonical)
                    reason = "worktree_identity_changed" if worktree_id != session["worktree_id"] else "snapshot_fingerprint_changed"
                    return self._stale_snapshot_response(reason)
                for counter in ("summary_cache_hits", "persistent_summary_cache_hits", "patch_batch_reads"):
                    aggregate[counter] = int(aggregate.get(counter, 0)) + int(current.get(counter, 0))
                current_by_path = {cluster["files"][0]: cluster for cluster in current.get("clusters", []) if cluster.get("files")}
                scopes_by_path: dict[str, list[dict[str, Any]]] = {}
                for item in current.get("unavailable_patch_scopes", []):
                    scopes_by_path.setdefault(item["path"], []).append(item)
                transient_scopes = {
                    (item.get("path"), item.get("scope"))
                    for item in current.get("unavailable_patch_scopes", [])
                    if item.get("reason") in {"analysis_budget", "recheck_budget"}
                }
                if state == "capturing":
                    transient_page = bool(transient_scopes) or any(
                        item.get("reason") == "capture_budget_exhausted"
                        for item in current.get("unavailable_patch_scopes", [])
                    )
                else:
                    observed_atoms = _snapshot_atoms_by_path(current)
                    transient_page = any(
                        (missing := _snapshot_record_atoms(record) - set(observed_atoms.get(record["path"], ())))
                        and all((record["path"], atom.partition(":")[0]) in transient_scopes for atom in missing)
                        and not (set(observed_atoms.get(record["path"], ())) - _snapshot_record_atoms(record))
                        for record in selected_records
                    )
                if len(selected_records) == 1 or not transient_page:
                    break
                page_limit = max(1, min(page_limit, len(selected_records)) // 2)
                page_ceiling = min(page_ceiling, page_limit)
                payload[page_limit_key] = page_limit
                payload[page_ceiling_key] = page_ceiling
                selected_records = selected_records[:page_limit]
                selected = [record["path"] for record in selected_records]
            if not transient_page and page_limit < page_ceiling:
                page_limit = min(page_ceiling, page_limit * 2)
                payload[page_limit_key] = page_limit
            updated = []
            transient = {"analysis_budget", "recheck_budget"}
            if state == "capturing":
                transient.add("capture_budget_exhausted")
            for record in selected_records:
                path = record["path"]
                fresh = current_by_path.get(path)
                if fresh is None:
                    mark_stale(database, session_id=session_id, canonical_root=canonical)
                    return self._stale_snapshot_response("path_inventory_changed")
                fresh["cluster_id"] = record["cluster"].get("cluster_id", fresh.get("cluster_id"))
                prior_changes = record["cluster"].get("changes", [])
                fresh_changes = fresh.get("changes", [])
                # A path-scoped fingerprint cannot validate the original inventory.
                if prior_changes and "status" in prior_changes[0] and (
                    not fresh_changes or fresh_changes[0].get("status") != prior_changes[0]["status"]
                ):
                    mark_stale(database, session_id=session_id, canonical_root=canonical)
                    return self._stale_snapshot_response("path_inventory_changed")
                if prior_changes and fresh_changes and prior_changes[0].get("file_relations"):
                    fresh_changes[0]["file_relations"] = prior_changes[0]["file_relations"]
                fresh_scopes = scopes_by_path.get(path, [])
                if state == "capturing":
                    attempts = record["capture_attempts"] + (1 if any(item.get("reason") in transient for item in fresh_scopes) else 0)
                    capture_pending = any(item.get("reason") in transient for item in fresh_scopes) and attempts < 3
                    if any(item.get("reason") in transient for item in fresh_scopes) and not capture_pending:
                        for item in fresh_scopes:
                            if item.get("reason") in transient:
                                item["reason"] = "capture_budget_exhausted"
                    record.update(cluster=fresh, unavailable_patch_scopes=fresh_scopes,
                                  capture_pending=capture_pending, capture_attempts=attempts,
                                  revalidation_pending=not capture_pending and bool(_snapshot_record_atoms({"path": path, "cluster": fresh})))
                else:
                    prior, observed = _snapshot_record_atoms(record), set(_snapshot_atoms_by_path({"clusters": [fresh]}).get(path, ()))
                    missing = prior - observed
                    is_transient = bool(missing) and all(
                        (path, atom.partition(":")[0]) in {
                            (item.get("path"), item.get("scope")) for item in fresh_scopes if item.get("reason") in transient
                        } for atom in missing
                    )
                    if prior != observed and not is_transient:
                        mark_stale(database, session_id=session_id, canonical_root=canonical)
                        return self._stale_snapshot_response("patch_identity_changed")
                    attempts = record["revalidation_attempts"] + (1 if is_transient else 0)
                    retry = is_transient and attempts < 3
                    if is_transient and not retry:
                        for atom in missing:
                            scope = atom.partition(":")[0]
                            if not any(item.get("scope") == scope for item in fresh_scopes):
                                fresh_scopes.append({"path": path, "scope": scope, "reason": "revalidation_budget"})
                    record.update(cluster=fresh, unavailable_patch_scopes=fresh_scopes,
                                  revalidation_pending=retry, revalidation_attempts=attempts)
                updated.append(record)
            store_path_records(database, session_id=session_id, records=updated)
            current_page_records = updated[:MAX_PAGE_PATHS]
            payload[key] = selected[-1]

        if state == "capturing" and count_pending_path_records(database, session_id=session_id, pending="capture") == 0:
            state = "revalidating"
            payload["revalidation_after_path"] = ""
        if state == "revalidating" and count_pending_path_records(database, session_id=session_id, pending="revalidation") == 0:
            if finalization_state is None or finalization_state.get("phase") not in {
                "snapshot_projection", "post_graph_revalidation",
            }:
                graph_phase = finalization_state.get("phase") if isinstance(finalization_state, dict) else None
                graph_limit = (
                    MAX_GRAPH_INDEX_PAGE_PATHS
                    if graph_phase in {None, "graph_index", "graph_edges"}
                    else min(MAX_DEPENDENCY_GRAPH_PAGE_RECORDS, MAX_REVALIDATION_PAGE_PATHS)
                )
                try:
                    graph_step = advance_snapshot_dependency_graph(
                        database, session_id=session_id, finalization_state=finalization_state,
                        input_scope="git_visible_changes", max_records=graph_limit,
                    )
                except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                    return {
                        "success": False, "error": str(exc), "terminal": True, "retryable": False,
                        "commit_ready": False, "git_visible_observation_complete": False,
                        "restart_required": False, "continuation_token": cursor,
                        "continuation_state": state, "continuation_sequence": session["sequence"],
                    }
                graph_records = graph_step.get("graph_records", [])
                finalization_state = graph_step.get("finalization_state")
                if graph_step.get("complete") is True:
                    finalization_state = {
                        "phase": "snapshot_projection", "cursor": "",
                        "state": {"projection": _new_snapshot_projection(dict(aggregate), graph_step["dependency_plan"])},
                    }

        if state == "revalidating" and finalization_state is not None and finalization_state.get("phase") == "snapshot_projection":
            projection = finalization_state.get("state", {}).get("projection")
            if not isinstance(projection, dict):
                return {"success": False, "error": "Git snapshot projection state is invalid",
                        "terminal": True, "retryable": False, "restart_required": True,
                        "commit_ready": False}
            try:
                projection_complete = _advance_snapshot_projection(database, session_id, projection)
                if projection_complete:
                    computed = _finalize_snapshot_result(dict(aggregate), projection_state=projection)
                    current_snapshot = self.deterministic.split_changes(root, [], **cancel_options)
                    if current_snapshot.get("cancelled") is True:
                        return _cancelled_observation()
                    current_metadata = current_snapshot.get("git_snapshot_metadata") or {}
                    if (current_snapshot.get("success") is not True
                            or current_snapshot.get("snapshot_fingerprint") != session["snapshot_fingerprint"]
                            or current_metadata.get("git_dir") != session["worktree_id"]):
                        mark_stale(database, session_id=session_id, canonical_root=canonical)
                        return self._stale_snapshot_response("post_finalization_snapshot_changed")
                    finalization_state = {
                        "phase": "post_graph_revalidation", "cursor": "",
                        "state": {"result": {
                            key: value for key, value in computed.items()
                            if key not in {"clusters", "unavailable_patch_scopes"}
                        }},
                    }
                else:
                    finalization_state["cursor"] = projection["cursor"]
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                return {
                    "success": False, "error": str(exc), "terminal": True, "retryable": False,
                    "commit_ready": False, "git_visible_observation_complete": False,
                    "restart_required": False, "continuation_token": cursor,
                    "continuation_state": state, "continuation_sequence": session["sequence"],
                }

        if state == "revalidating" and finalization_state is not None and finalization_state.get("phase") == "post_graph_revalidation":
            finalization_result = finalization_state.get("state", {}).get("result")
            if not isinstance(finalization_result, dict):
                return {"success": False, "error": "Git snapshot finalization state is invalid",
                        "terminal": True, "retryable": False, "restart_required": True,
                        "commit_ready": False}
            page_state = finalization_state["state"]
            page_limit = page_state.get(
                "page_limit", min(INITIAL_SNAPSHOT_WORK_PAGE_PATHS, MAX_REVALIDATION_PAGE_PATHS),
            )
            page_ceiling = page_state.get("page_ceiling", min(MAX_SNAPSHOT_WORK_PAGE_PATHS, MAX_REVALIDATION_PAGE_PATHS))
            if type(page_limit) is not int or not 1 <= page_limit <= min(MAX_SNAPSHOT_WORK_PAGE_PATHS, MAX_REVALIDATION_PAGE_PATHS):
                return {"success": False, "error": "Git snapshot revalidation page limit is invalid",
                        "terminal": True, "retryable": False, "restart_required": True,
                        "commit_ready": False}
            if (type(page_ceiling) is not int
                    or not 1 <= page_ceiling <= min(MAX_SNAPSHOT_WORK_PAGE_PATHS, MAX_REVALIDATION_PAGE_PATHS)
                    or page_limit > page_ceiling):
                return {"success": False, "error": "Git snapshot revalidation page ceiling is invalid",
                        "terminal": True, "retryable": False, "restart_required": True,
                        "commit_ready": False}
            page = read_path_page(
                database, session_id=session_id, after_path=finalization_state["cursor"],
                limit=page_limit,
            )
            if page:
                paths = [record["path"] for record in page]
                try:
                    current_page = self.deterministic.split_changes(
                        root, paths, path_scoped_inventory=True, **cancel_options,
                    )
                except (OSError, ValueError, RuntimeError, sqlite3.Error):
                    current_page = {"success": False}
                if current_page.get("cancelled") is True:
                    return _cancelled_observation()
                page_metadata = current_page.get("git_snapshot_metadata") or {}
                if (current_page.get("success") is not True
                        or (current_page.get("snapshot_fingerprint_scope") != "selected_paths"
                            and current_page.get("snapshot_fingerprint") != session["snapshot_fingerprint"])
                        or page_metadata.get("git_dir") != session["worktree_id"]):
                    mark_stale(database, session_id=session_id, canonical_root=canonical)
                    return self._stale_snapshot_response("post_finalization_snapshot_changed")
                observed_atoms = _snapshot_atoms_by_path(current_page)
                transient = {
                    (item.get("path"), item.get("scope"))
                    for item in current_page.get("unavailable_patch_scopes", [])
                    if item.get("reason") in {"analysis_budget", "recheck_budget"}
                }
                retry_with_smaller_page = False
                for record in page:
                    prior_atoms = _snapshot_record_atoms(record)
                    observed = set(observed_atoms.get(record["path"], ()))
                    missing = prior_atoms - observed
                    only_transient_missing = bool(missing) and all(
                        (record["path"], atom.partition(":")[0]) in transient for atom in missing
                    ) and not (observed - prior_atoms)
                    if prior_atoms != observed and only_transient_missing:
                        smaller = max(1, min(page_limit, len(page)) // 2)
                        page_state["page_limit"] = smaller
                        page_state["page_ceiling"] = min(page_ceiling, smaller)
                        retryable_revalidation_budget = True
                        current_page_records = page[:MAX_PAGE_PATHS]
                        retry_with_smaller_page = True
                        break
                    if prior_atoms != observed:
                        mark_stale(database, session_id=session_id, canonical_root=canonical)
                        return self._stale_snapshot_response("post_finalization_patch_changed")
                if not retry_with_smaller_page:
                    current_page_records = page[:MAX_PAGE_PATHS]
                    finalization_state["cursor"] = page[-1]["path"]
                if not retry_with_smaller_page and not transient and page_limit < page_ceiling:
                    page_state["page_limit"] = min(
                        page_ceiling, page_limit * 2,
                    )
            else:
                # Earlier pages may have changed after their patch revalidation.
                current_snapshot = self.deterministic.split_changes(root, [], **cancel_options)
                if current_snapshot.get("cancelled") is True:
                    return _cancelled_observation()
                current_metadata = current_snapshot.get("git_snapshot_metadata") or {}
                if (current_snapshot.get("success") is not True
                        or current_snapshot.get("snapshot_fingerprint") != session["snapshot_fingerprint"]
                        or current_metadata.get("git_dir") != session["worktree_id"]):
                    mark_stale(database, session_id=session_id, canonical_root=canonical)
                    return self._stale_snapshot_response("post_revalidation_snapshot_changed")
                payload["result"] = finalization_result
                finalization_state = None
                final_result = finalization_result
                state = "finalized"
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_observation()
        try:
            advanced, next_cursor = advance_session(
                database, cursor=cursor, canonical_root=canonical,
                worktree_id=session["worktree_id"], snapshot_fingerprint=session["snapshot_fingerprint"],
                payload=payload, state=state, finalization_state=finalization_state,
                graph_records=graph_records,
            )
            if advanced.get("replayed"):
                return recovered_response(advanced)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc), "terminal": True,
                    "retryable": False, "restart_required": True, "commit_ready": False,
                    "git_visible_observation_complete": False, "continuation_token": cursor,
                    "continuation_state": state, "continuation_sequence": session["sequence"]}
        if retryable_revalidation_budget:
            return {
                "success": False,
                "error": "Git snapshot patch revalidation exceeded its per-page analysis budget",
                "terminal": False, "retryable": True, "commit_ready": False,
                "git_visible_observation_complete": False,
                "continuation_token": next_cursor, "continuation_state": state,
                "continuation_sequence": advanced["sequence"],
            }
        output = final_result or dict(advanced["payload"]["result"])
        if final_result is not None:
            current_page_records = read_path_page(
                database, session_id=session_id, limit=MAX_PAGE_PATHS,
            )
        output["clusters"] = [record["cluster"] for record in current_page_records
                               if isinstance(record.get("cluster"), dict)]
        output["unavailable_patch_scopes"] = [
            item for record in current_page_records for item in record.get("unavailable_patch_scopes", [])
        ]
        if next_cursor is not None:
            output["continuation_token"] = next_cursor
            output["continuation_state"] = state
            output["continuation_sequence"] = advanced["sequence"]
            output["git_visible_observation_complete"] = False
            output["commit_ready"] = False
        else:
            output.pop("continuation_token", None)
            output["continuation_state"] = "finalized"
            output["continuation_sequence"] = advanced["sequence"]
            output["git_visible_observation_complete"] = bool(
                output.get("patch_coverage_complete") is True
                and output.get("inventory_file_count") == output.get("total_files")
            )
        return output

    @staticmethod
    def _stale_snapshot_response(reason: str) -> dict[str, Any]:
        return {"success": False, "error": "Git snapshot changed during continuation; start a fresh observation",
                "terminal": True, "retryable": False, "restart_required": True,
                "stale_reason": reason, "git_visible_observation_complete": False, "commit_ready": False}

    def _complete_snapshot_delta_baseline(
        self, result: dict[str, Any], root: str, *, tasks: list[Any],
        revision_before: str, truncated: bool, validate_current: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any] | None:
        from .change_plan_delta import MAX_DELTA_GROUPS
        from .change_snapshot_sessions import (
            DATABASE_NAME, MAX_PAGE_PATHS, MAX_REVALIDATION_PAGE_PATHS,
            read_finalized_observation,
        )
        from .state_paths import configured_state_dir

        total = result.get("cluster_count")
        revision = result.get("observed_change_set_id")
        if result.get("continuation_state") != "finalized" or type(total) is not int:
            return result
        if not 0 <= total <= MAX_DELTA_GROUPS or not isinstance(revision, str):
            return None
        if validate_current and total == 0:
            live = self.deterministic.split_changes(
                root, [], **({"cancel_event": cancel_event} if cancel_event is not None else {}),
            )
            if live.get("cancelled") is True:
                from .split_changes import _cancelled_observation
                return _cancelled_observation()
            metadata = live.get("git_snapshot_metadata") or {}
            stored_metadata = result.get("git_snapshot_metadata") or {}
            if (live.get("success") is not True
                    or live.get("snapshot_fingerprint") != result.get("snapshot_fingerprint")
                    or metadata.get("git_dir") != stored_metadata.get("git_dir")):
                return None
        database = configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME
        clusters: list[dict[str, Any]] = []
        revalidation_clusters: list[dict[str, Any]] = []
        revalidation_paths: set[str] = set()
        try:
            for offset in range(0, total, MAX_PAGE_PATHS):
                page = read_finalized_observation(
                    database, observation_id=revision, canonical_root=str(Path(root).resolve()),
                    offset=offset, limit=MAX_PAGE_PATHS,
                )
                if page is None:
                    return None
                page_clusters = page.get("clusters", [])
                if validate_current:
                    revalidation_clusters.extend(page_clusters)
                    revalidation_paths.update(
                        path for group in page_clusters for path in group.get("files", [])
                        if isinstance(path, str)
                    )
                clusters.extend(page_clusters)
                if (validate_current and revalidation_paths
                        and (len(revalidation_paths) >= MAX_REVALIDATION_PAGE_PATHS
                             or offset + MAX_PAGE_PATHS >= total)):
                    expected_atoms = _snapshot_atoms_by_path({"clusters": revalidation_clusters})
                    paths = sorted(revalidation_paths)
                    for start in range(0, len(paths), MAX_REVALIDATION_PAGE_PATHS):
                        path_batch = paths[start:start + MAX_REVALIDATION_PAGE_PATHS]
                        current = self.deterministic.split_changes(
                            root, path_batch,
                            **({"cancel_event": cancel_event} if cancel_event is not None else {}),
                        )
                        if current.get("cancelled") is True:
                            from .split_changes import _cancelled_observation
                            return _cancelled_observation()
                        if current.get("success") is not True:
                            return None
                        metadata = current.get("git_snapshot_metadata") or {}
                        stored_metadata = result.get("git_snapshot_metadata") or {}
                        current_atoms = _snapshot_atoms_by_path({"clusters": current.get("clusters", [])})
                        expected_batch = {path: expected_atoms[path] for path in path_batch if path in expected_atoms}
                        if (current.get("snapshot_fingerprint") != result.get("snapshot_fingerprint")
                                or metadata.get("git_dir") != stored_metadata.get("git_dir")
                                or current_atoms != expected_batch):
                            return None
                    revalidation_clusters.clear()
                    revalidation_paths.clear()
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            return None
        if len(clusters) != total or any(not isinstance(group, dict) for group in clusters):
            return None
        if len({group.get("group_key") for group in clusters}) != total:
            return None
        complete = dict(result)
        complete["clusters"] = clusters
        complete["cluster_count"] = total
        from .change_task_context import attach_task_context
        attach_task_context(self, complete, tasks, root, revision_before=revision_before, truncated=truncated)
        from .change_ledger import ChangeLedger, attach_watcher_candidates
        try:
            ledger = ChangeLedger(configured_state_dir(getattr(self, "config", {})))
            ledger.observe(complete)
            ledger.attach(complete)
            ledger.attach_broker_transitions(complete)
        except (OSError, ValueError, sqlite3.Error):
            complete["local_ledger"] = {"status": "unavailable", "authoritative_ownership_proven": False}
        try:
            attach_watcher_candidates(complete, getattr(self, "preprocessor", None))
        except (OSError, ValueError, AttributeError, sqlite3.Error):
            complete["watcher_context"] = {
                "status": "unavailable", "coverage_complete": False,
                "authorship_proven": False, "verification_reuse_authorized": False,
            }
        return complete

    def split_changes(
        self, root: str, changed_paths: list[str] | None = None, *,
        mode: str = "summary", limit: int = 8, offset: int = 0,
        base: str | None = None, head: str = "HEAD", task_id: str = "",
        expected_revision: str | None = None, continuation_revision: str | None = None,
        current_observed_change_set_id: str | None = None,
        continuation_token: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        from .operation_contracts import contract_error, split_changes_argument_error
        from .change_commit_preflight import commit_preflight, revision_error
        from .change_plan_projection import project_change_plan

        error = split_changes_argument_error({
            "mode": mode, "limit": limit, "offset": offset, "changed_paths": changed_paths,
            "expected_revision": expected_revision,
            "current_observed_change_set_id": current_observed_change_set_id,
            "continuation_revision": continuation_revision,
            "continuation_token": continuation_token,
        })
        if error:
            return contract_error(error)
        from .repository_scope import authorized_repository_root
        from .change_task_context import attach_task_context, current_task_revision, scoped_tasks
        cancel_options = {"cancel_event": cancel_event} if cancel_event is not None else {}

        root = authorized_repository_root(getattr(self, "config", {}), root)
        session_observation = False
        finalized: dict[str, Any] | None = None
        if expected_revision is not None and base is None and changed_paths is None and mode != "delta":
            from .change_snapshot_sessions import DATABASE_NAME, read_finalized_observation
            from .state_paths import configured_state_dir

            try:
                finalized = read_finalized_observation(
                    configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME,
                    observation_id=expected_revision, canonical_root=str(Path(root).resolve()),
                    offset=offset, limit=limit,
                )
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                finalized = None
            session_observation = finalized is not None and mode in {"summary", "details", "semantic", "artifact"}
        if mode == "delta" and (base is not None or changed_paths is not None):
            return {"success": False, "error": "Delta requires the complete worktree scope"}
        if mode in {"preflight", "artifact"} and (limit != 8 or offset != 0):
            return {"success": False, "error": f"{mode} mode does not accept change-plan pagination"}
        if continuation_revision is not None and mode != "delta":
            return {"success": False, "error": "continuation_revision is only valid for delta mode"}
        if continuation_token is not None and (mode != "summary" or base is not None or changed_paths is not None or offset != 0):
            return {"success": False, "error": "continuation_token requires an unscoped summary request"}
        if continuation_token is not None and (
            not isinstance(continuation_token, str) or not 32 <= len(continuation_token) <= 128
            or re.fullmatch(r"[A-Za-z0-9_-]+", continuation_token) is None
        ):
            return {"success": False, "error": "continuation_token must be an opaque URL-safe cursor",
                    "terminal": True, "retryable": False, "commit_ready": False}
        if offset > 0 and mode != "delta" and expected_revision is None:
            return {"success": False, "error": "Continuation requires expected_revision from the prior page",
                    "restart_required": True, "commit_ready": False}
        if mode == "preflight":
            if base is not None:
                return {"success": False, "error": "Preflight requires a working tree"}
            return commit_preflight(
                self.deterministic.split_changes(root, None, **cancel_options),
                changed_paths, expected_revision,
            )
        if mode in {"pr", "release"} and base is None:
            return {"success": False, "error": "PR and release summaries require an explicit base revision"}
        tasks: list[Any] = []
        truncated = False
        revision_before = ""
        if base is None:
            try:
                tasks, truncated = scoped_tasks(getattr(self, "task_store", None), root, task_id)
            except ValueError as exc:
                return {"success": False, "error": str(exc), "status_code": 404 if task_id else 503,
                        "terminal": True, "retryable": False}
            except RuntimeError:
                return {"success": False, "error": "Task scope projection is temporarily unavailable",
                        "status_code": 503, "terminal": False, "retryable": True}
            if tasks:
                revision_before = current_task_revision(self, root)
        elif task_id:
            return {"success": False, "error": "task_id is only supported for worktree changes"}
        snapshot_started_in_request = False
        if cancel_event is not None and cancel_event.is_set():
            from .split_changes import _cancelled_observation
            return _cancelled_observation()
        if session_observation:
            result = finalized
        elif mode == "delta" and current_observed_change_set_id is not None:
            from .change_snapshot_sessions import DATABASE_NAME, read_finalized_observation
            from .state_paths import configured_state_dir

            database = configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME
            try:
                result = read_finalized_observation(
                    database, observation_id=current_observed_change_set_id,
                    canonical_root=str(Path(root).resolve()), offset=0,
                )
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                result = None
            if result is not None:
                result["continuation_state"] = "finalized"
                result = self._complete_snapshot_delta_baseline(
                    result, root, tasks=tasks, revision_before=revision_before, truncated=truncated,
                    validate_current=offset == 0, cancel_event=cancel_event,
                )
                if result is not None and result.get("cancelled") is True:
                    return result
                if result is None:
                    return self._stale_snapshot_response("current_delta_snapshot_changed")
            else:
                if offset != 0:
                    return self._stale_snapshot_response("current_delta_observation_unavailable")
                from .change_snapshot_sessions import (
                    DATABASE_NAME, MAX_PAGE_PATHS, advance_session, create_session,
                    mark_stale, read_finalized_observation,
                )

                inventory = self.deterministic.split_changes(root, [], **cancel_options)
                if inventory.get("cancelled") is True:
                    return inventory
                if (inventory.get("success") is not True
                        or type(inventory.get("inventory_file_count")) is not int
                        or inventory["inventory_file_count"] > MAX_PAGE_PATHS):
                    return self._stale_snapshot_response("current_delta_observation_unavailable")
                result = self.deterministic.split_changes(root, None, **cancel_options)
                if result.get("cancelled") is True:
                    return result
                if result.get("success") is not True or result.get("observed_change_set_id") != current_observed_change_set_id:
                    return self._stale_snapshot_response("current_delta_observation_unavailable")

                metadata = result.get("git_snapshot_metadata") or {}
                snapshot_fingerprint = result.get("snapshot_fingerprint")
                worktree_id = metadata.get("git_dir")
                canonical_root = str(Path(root).resolve())
                if not isinstance(snapshot_fingerprint, str) or not snapshot_fingerprint or not isinstance(worktree_id, str) or not worktree_id:
                    return self._stale_snapshot_response("current_delta_observation_unavailable")
                database = configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME
                session_id = None
                try:
                    session_payload = {"result": {
                        key: value for key, value in result.items()
                        if key not in {"clusters", "unavailable_patch_scopes"}
                    }}
                    session, cursor = create_session(
                        database, canonical_root=canonical_root, worktree_id=worktree_id,
                        snapshot_fingerprint=snapshot_fingerprint, payload=session_payload,
                        path_records=_snapshot_path_records(result, set(_snapshot_unobserved_paths(result))),
                    )
                    session_id = session["session_id"]
                    advance_session(
                        database, cursor=cursor, canonical_root=canonical_root, worktree_id=worktree_id,
                        snapshot_fingerprint=snapshot_fingerprint, payload=session_payload, state="finalized",
                    )
                except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                    try:
                        persisted = read_finalized_observation(
                            database, observation_id=current_observed_change_set_id,
                            canonical_root=canonical_root, offset=0, limit=MAX_PAGE_PATHS,
                        )
                    except (OSError, ValueError, RuntimeError, sqlite3.Error):
                        return _snapshot_session_create_error(exc)
                    if persisted is not None:
                        result = persisted
                    else:
                        if session_id is not None:
                            try:
                                mark_stale(database, session_id=session_id, canonical_root=canonical_root)
                            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                                pass
                        return _snapshot_session_create_error(exc)
                if result is None:
                    return self._stale_snapshot_response("current_delta_observation_unavailable")
                result["continuation_state"] = "finalized"
                result = self._complete_snapshot_delta_baseline(
                    result, root, tasks=tasks, revision_before=revision_before, truncated=truncated,
                    validate_current=True, cancel_event=cancel_event,
                )
                if result is None:
                    return self._stale_snapshot_response("current_delta_snapshot_changed")
        elif continuation_token is not None:
            result = self._continue_change_snapshot(root, continuation_token, cancel_event=cancel_event)
        elif base is not None:
            result = self.deterministic.split_changes(
                root, changed_paths, base=base, head=head, **cancel_options,
            )
        else:
            start_session = None
            session_path_limit = None
            if mode == "summary" and changed_paths is None:
                from .change_snapshot_sessions import DATABASE_NAME, MAX_PAGE_PATHS, create_session
                from .state_paths import configured_state_dir

                database = configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME

                def begin_snapshot_session(seed: dict[str, Any], path_records):
                    metadata = seed.get("git_snapshot_metadata") or {}
                    snapshot_fingerprint = seed.get("snapshot_fingerprint")
                    worktree_id = metadata.get("git_dir")
                    if (not isinstance(snapshot_fingerprint, str) or not snapshot_fingerprint
                            or not isinstance(worktree_id, str) or not worktree_id):
                        return {"success": False, "error": "Git snapshot identity is unavailable; cannot safely continue",
                                "terminal": True, "retryable": False, "commit_ready": False}
                    try:
                        session, cursor = create_session(
                            database, canonical_root=str(Path(root).resolve()), worktree_id=worktree_id,
                            snapshot_fingerprint=snapshot_fingerprint,
                            payload={"result": {key: value for key, value in seed.items()
                                                 if key not in {"clusters", "unavailable_patch_scopes"}}},
                            path_records=path_records,
                        )
                    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                        return _snapshot_session_create_error(exc)
                    return {"success": True, "session_id": session["session_id"], "continuation_token": cursor,
                            "continuation_state": session["state"], "continuation_sequence": 0}

                session_path_limit = MAX_PAGE_PATHS
                start_session = begin_snapshot_session
            result = self.deterministic.split_changes(
                root, changed_paths, snapshot_session_start=start_session,
                snapshot_session_path_limit=session_path_limit,
                **cancel_options,
            )
            if result.get("cancelled") is True:
                return result
            if result.pop("snapshot_session_started", False):
                snapshot_started_in_request = True
                result = self._continue_change_snapshot(
                    root, str(result["continuation_token"]), cancel_event=cancel_event,
                )
        if result.get("cancelled") is True:
            return result
        if (result.get("success") is True and continuation_token is None and mode == "summary"
                and base is None and changed_paths is None and not snapshot_started_in_request
                and _snapshot_unobserved_paths(result)):
            from .change_snapshot_sessions import (
                DATABASE_NAME, MAX_PAGE_PATHS, create_session as create_path_session, read_path_page,
            )
            from .state_paths import configured_state_dir

            metadata = result.get("git_snapshot_metadata") or {}
            snapshot_fingerprint = result.get("snapshot_fingerprint")
            worktree_id = metadata.get("git_dir")
            if not isinstance(snapshot_fingerprint, str) or not snapshot_fingerprint or not isinstance(worktree_id, str) or not worktree_id:
                return {"success": False, "error": "Git snapshot identity is unavailable; cannot safely continue",
                        "terminal": True, "retryable": False, "commit_ready": False}
            pending = set(_snapshot_unobserved_paths(result))
            try:
                path_records = _snapshot_path_records(result, pending)
                session_result = {
                    key: value for key, value in result.items()
                    if key not in {"clusters", "unavailable_patch_scopes"}
                }
                session, cursor = create_path_session(
                    configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME,
                    canonical_root=str(Path(root).resolve()), worktree_id=worktree_id,
                    snapshot_fingerprint=snapshot_fingerprint,
                    payload={"result": session_result}, path_records=path_records,
                )
                first_page = read_path_page(
                    configured_state_dir(getattr(self, "config", {})) / DATABASE_NAME,
                    session_id=session["session_id"], limit=MAX_PAGE_PATHS,
                )
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                return _snapshot_session_create_error(exc)
            _snapshot_records_result(result, first_page)
            result["continuation_token"] = cursor
            result["continuation_state"] = session["state"]
            result["continuation_sequence"] = 0
            result["git_visible_observation_complete"] = False
            result["commit_ready"] = False
        if (result.get("success") is True and mode != "delta" and continuation_token is None
                and not session_observation):
            error = revision_error(result, expected_revision)
            if error:
                return {"success": False, "error": error, "commit_ready": False}
        if base is None:
            attach_task_context(self, result, tasks, root, revision_before=revision_before, truncated=truncated)
        if (not session_observation and base is None and mode != "artifact"
                and result.get("git_visible_observation_complete") is True):
            from .change_ledger import ChangeLedger, attach_watcher_candidates
            from .state_paths import configured_state_dir

            try:
                ledger = ChangeLedger(configured_state_dir(getattr(self, "config", {})))
                if mode in {"summary", "delta"}:
                    ledger.observe(result)
                ledger.attach(result)
                ledger.attach_broker_transitions(result)
            except (OSError, ValueError, sqlite3.Error):
                result["local_ledger"] = {"status": "unavailable", "authoritative_ownership_proven": False}
            try:
                attach_watcher_candidates(result, getattr(self, "preprocessor", None))
            except (OSError, ValueError, AttributeError, sqlite3.Error):
                result["watcher_context"] = {"status": "unavailable", "coverage_complete": False,
                                             "authorship_proven": False, "verification_reuse_authorized": False}
        from .change_plan_delta import change_delta, remember_baseline

        cache = getattr(self.deterministic, "_change_summary_cache", None)
        if mode == "delta":
            return change_delta(result, cache, expected_revision, limit=limit, offset=offset,
                                continuation_revision=continuation_revision)
        if mode == "artifact":
            from .change_plan_artifact import publish_change_plan

            return publish_change_plan(result, getattr(self, "artifacts", None))
        if mode == "details" and base is None and not session_observation:
            from .change_task_context import attach_index_impact

            attach_index_impact(self, result, root)
        projected = project_change_plan(
            result, mode=mode, limit=limit, offset=0 if session_observation else offset,
            delegate=self.delegate if mode == "semantic" else None, root=root,
        )
        if session_observation and projected.get("success") is True:
            projected["historical_session_observation"] = True
            projected["offset"] = offset
            projected["has_more"] = offset + len(result.get("clusters", [])) < int(result.get("cluster_count", 0))
            projected["next_offset"] = offset + len(result.get("clusters", [])) if projected["has_more"] else None
            if mode == "details":
                from .change_plan_artifact import publish_change_plan

                artifact = publish_change_plan(dict(result), getattr(self, "artifacts", None))
                for name in ("artifact_id", "artifact_kind", "artifact_status", "artifact_bytes"):
                    if name in artifact:
                        projected[name] = artifact[name]
        if mode == "summary" and projected.get("success") is True and not projected.get("continuation_token") and not session_observation:
            baseline = self._complete_snapshot_delta_baseline(
                result, root, tasks=tasks, revision_before=revision_before, truncated=truncated,
            )
            projected["baseline_stored"] = remember_baseline(baseline, cache) if baseline is not None else False
        return projected

    def synthesize_rules(self, root: str, limit: int = 10) -> dict[str, Any]:
        return self.deterministic.synthesize_rules(root, limit)

    def code_invariants(self, root: str, path: str | None = None) -> dict[str, Any]:
        return self.deterministic.code_invariants(root, path)

    def generate_dataset(self, root: str, schema_or_model: Any, count: int = 10, format: str = "json") -> dict[str, Any]:
        return self.deterministic.generate_dataset(root, schema_or_model, count=count, format=format)

    def profile_digest(self, profile_path: str, top_n: int = 15) -> dict[str, Any]:
        return self.deterministic.profile_digest(profile_path, top_n=top_n)

    def worktree_lease(self, root: str, branch_name: str | None = None, worktree_path: str | None = None) -> dict[str, Any]:
        from .git_worktrees import create_git_worktree
        return create_git_worktree(root, branch_name=branch_name, worktree_path=worktree_path)

    def worktree_release(self, root: str, worktree_path: str, delete_branch: bool = True, branch_name: str | None = None, *, worktree_id: str = "") -> dict[str, Any]:
        from .git_worktrees import remove_git_worktree
        return remove_git_worktree(root, worktree_path, delete_branch=delete_branch, branch_name=branch_name, worktree_id=worktree_id)

    def list_worktrees(self, root: str) -> dict[str, Any]:
        from .git_worktrees import list_git_worktrees
        return list_git_worktrees(root)

    def prune_worktrees(self, root: str) -> dict[str, Any]:
        from .git_worktrees import prune_git_worktrees
        return prune_git_worktrees(root)

    def spawn_daemon(
        self,
        command: str | list[str],
        cwd: str,
        name: str = "",
        env: dict[str, str] | None = None,
        *,
        task_id: str = "",
    ) -> dict[str, Any]:
        if not self.commands:
            return {"success": False, "error": "command broker unavailable"}
        return self.commands.spawn_daemon(command, cwd, name=name, env=env, task_id=task_id)

    def daemon_status(
        self, daemon_id: str | None = None, *, task_id: str = ""
    ) -> dict[str, Any]:
        if not self.commands:
            return {"success": False, "error": "command broker unavailable"}
        if not task_id:
            return {
                "success": False,
                "error": "daemon status requires a registered task id",
                "policy_blocked": True,
                "terminal": True,
                "retryable": False,
            }
        denied = self._authorize_command_action(
            "daemon_status", endpoint="services.daemon_status", task_id=task_id
        )
        if denied is not None:
            return denied
        return self.commands.daemon_status(daemon_id, task_id=task_id)

    def stop_daemon(self, daemon_id: str, *, task_id: str = "") -> dict[str, Any]:
        if not self.commands:
            return {"success": False, "error": "command broker unavailable"}
        return self.commands.stop_daemon(daemon_id, task_id=task_id)

    def lint_fix(self, root: str, *, command: str | None = None, paths: list[str] | None = None, timeout: int | None = None) -> dict[str, Any]:
        if not self.commands:
            return {"success": False, "error": "command broker unavailable"}
        return self.commands.lint_fix(root, command=command, paths=paths,  timeout=timeout)

    def security_audit(self, root: str, limit: int = 200) -> dict[str, Any]:
        return self.deterministic_operation("security-audit", root, {"limit": int(limit), "scan_scope_version": 2}, lambda: self.deterministic.security_audit(root, int(limit)))

    def ast_outline(self, root: str, path: str) -> dict[str, Any]:
        return self.deterministic_operation("ast-outline", root, {"path": path}, lambda: self.deterministic.ast_outline(root, path))

    def batch_replace(
        self,
        root: str,
        edits: list[dict[str, Any]],
        dry_run: bool = False,
        *,
        owner: str | None = None,
        lease_id: str | None = None,
        lease_store: Any | None = None,
    ) -> dict[str, Any]:
        if not feature_allowed(self.config, "batch_replacement"):
            return {
                "success": False,
                "applied": False,
                "operation_not_started": True,
                "status_code": 403,
                "unsupported": True,
                "feature": "batch_replacement",
                "error": "batch replacement is disabled (features.batch_replacement=false)",
                "error_code": "batch_replace_disabled",
                "terminal": True,
                "retryable": False,
            }
        if not self.deterministic:
            return {
                "success": False,
                "applied": False,
                "operation_not_started": True,
                "status_code": 503,
                "error": "deterministic engine disabled",
                "error_code": "deterministic_engine_disabled",
                "terminal": True,
                "retryable": False,
            }
        if (owner is None) != (lease_id is None):
            return {
                "success": False,
                "applied": False,
                "operation_not_started": True,
                "status_code": 400,
                "error": "owner and lease_id must be supplied together",
                "error_code": "batch_replace_invalid_lease",
                "terminal": True,
                "retryable": False,
            }
        owned_paths: list[str] = []
        if owner is not None and lease_id is not None:
            if (
                not isinstance(owner, str) or not owner or owner != owner.strip() or "\x00" in owner
                or not isinstance(lease_id, str) or not lease_id or lease_id != lease_id.strip() or "\x00" in lease_id
            ):
                return {
                    "success": False,
                    "applied": False,
                    "operation_not_started": True,
                    "status_code": 400,
                    "error": "invalid owner or lease_id",
                    "error_code": "batch_replace_invalid_lease",
                    "terminal": True,
                    "retryable": False,
                }
            if lease_store is None or not callable(getattr(lease_store, "list", None)):
                return {
                    "success": False,
                    "applied": False,
                    "operation_not_started": True,
                    "status_code": 503,
                    "error": "lease store unavailable for owner verification",
                    "error_code": "lease_store_unavailable",
                    "terminal": False,
                    "retryable": True,
                }
            try:
                leases = lease_store.list(root)
            except Exception as exc:
                return {
                    "success": False,
                    "applied": False,
                    "operation_not_started": True,
                    "status_code": 503,
                    "error": f"unable to verify active lease: {type(exc).__name__}",
                    "error_code": "lease_verification_failed",
                    "terminal": False,
                    "retryable": True,
                }
            root_path = Path(root).expanduser().resolve()
            for lease in leases:
                if not isinstance(lease, dict) or lease.get("owner") != owner or lease.get("lease_id") != lease_id:
                    continue
                lease_root = lease.get("root")
                lease_path = lease.get("path")
                if not isinstance(lease_root, str) or not isinstance(lease_path, str) or not lease_path:
                    continue
                try:
                    if Path(lease_root).expanduser().resolve() != root_path:
                        continue
                    owned_paths.append(lease_path)
                except (OSError, RuntimeError, ValueError):
                    continue
            if not owned_paths:
                return {
                    "success": False,
                    "applied": False,
                    "operation_not_started": True,
                    "status_code": 409,
                    "error": "active lease not found for owner, lease_id, and repository root",
                    "error_code": "batch_replace_lease_not_found",
                    "terminal": True,
                    "retryable": False,
                }
        return self.deterministic.batch_replace(root, edits, dry_run=dry_run, owned_paths=owned_paths)

    def refactor_impact(self, root: str, file_path: str, symbol: str) -> dict[str, Any]:
        return self.deterministic_operation("refactor-impact", root, {"file": file_path, "symbol": symbol}, lambda: self.deterministic.refactor_impact(root, file_path, symbol))

    def resolve_imports(self, root: str, symbols: list[str], language: str = "auto") -> dict[str, Any]:
        # Revalidate source hashes rather than reuse workspace-only export proof.
        return self.deterministic.resolve_imports(root, symbols, language)

    def callers(self, root: str, symbol: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        bounds_error = pagination_bounds_error(limit, offset)
        if bounds_error:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": bounds_error}
        if not isinstance(symbol, str) or not symbol.strip():
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "symbol must be a non-empty string"}
        if self.code_index is not None:
            ci_res = self.code_index.find_callers(root, symbol, limit, offset)
            if ci_res.get("success"):
                if ci_res.get("count", 0) > 0 or ci_res.get("index_available") is not False:
                    return ci_res
        return self.deterministic_operation(
            "callers", root, {"symbol": symbol, "limit": limit, "offset": offset},
            lambda: self.deterministic.find_callers(root, symbol, limit, offset),
        )

    def callees(self, root: str, symbol: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        bounds_error = pagination_bounds_error(limit, offset)
        if bounds_error:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": bounds_error}
        if not isinstance(symbol, str) or not symbol.strip():
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "symbol must be a non-empty string"}
        if self.code_index is not None:
            ci_res = self.code_index.find_callees(root, symbol, limit, offset)
            if ci_res.get("success"):
                if ci_res.get("count", 0) > 0 or ci_res.get("index_available") is not False:
                    return ci_res
        return self.deterministic_operation(
            "callees", root, {"symbol": symbol, "limit": limit, "offset": offset},
            lambda: self.deterministic.find_callees(root, symbol, limit, offset),
        )

    def call_graph(
        self,
        root: str,
        symbol: str,
        path: str | None = None,
        depth: int = 1,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Aggregate caller and callee hierarchy for a symbol in a single structured response."""
        if not isinstance(symbol, str) or not symbol.strip():
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "symbol must be a non-empty string"}

        decl_res = self.code_find_declaration(root, symbol, path=path)
        found_in = None
        if isinstance(decl_res, dict) and decl_res.get("success"):
            declaration = decl_res.get("declaration")
            if isinstance(declaration, dict):
                found_in = {key: declaration.get(key) for key in ("path", "line", "kind")}

        callers_res = self.callers(root, symbol, limit=limit)
        callers_ok = isinstance(callers_res, dict) and callers_res.get("success") is True
        caller_items = callers_res.get("callers", []) if callers_ok else []

        callees_res = self.callees(root, symbol, limit=limit)
        callees_ok = isinstance(callees_res, dict) and callees_res.get("success") is True
        callee_items = callees_res.get("callees", []) if callees_ok else []

        queries = {
            "callers": callers_res if isinstance(callers_res, dict) else {},
            "callees": callees_res if isinstance(callees_res, dict) else {},
        }
        branch_limit_hit = False
        expanded_callers: list[dict[str, Any]] = []
        expanded_callees: list[dict[str, Any]] = []
        if depth > 1:
            for items, edge, query, direction, output, expanded in (
                (caller_items, "caller", self.callers, "callers", "called_by", expanded_callers),
                (callee_items, "callee", self.callees, "callees", "calls", expanded_callees),
            ):
                seen = {symbol}
                for item in items:
                    name = item.get(edge) if isinstance(item, dict) else str(item)
                    if not name or name in seen:
                        continue
                    if len(expanded) == 3:
                        branch_limit_hit = True
                        break
                    seen.add(name)
                    sub = query(root, name, limit=5)
                    if not isinstance(sub, dict):
                        sub = {}
                    ok = sub.get("success") is True
                    queries[f"{direction}:{name}"] = sub
                    expanded.append({"symbol": name, output: sub.get(direction, []) if ok else []})

        subquery_errors = {
            key: response.get("error") or "subquery failed"
            for key, response in queries.items() if response.get("success") is not True
        }
        truncated = branch_limit_hit or any(r.get("truncated") is True for r in queries.values())
        stale = any(r.get("stale") is True for r in queries.values())
        coverages = [r.get("coverage") for r in queries.values()]
        caller_coverage, callee_coverage = coverages[:2]
        coverage_complete = not subquery_errors and not truncated and all(
            isinstance(c, dict) and c.get("complete") is True for c in coverages
        )
        if coverage_complete:
            coverage_reason = None
        elif branch_limit_hit:
            coverage_reason = "hierarchy_branch_limit"
        elif any(not isinstance(c, dict) for c in coverages):
            coverage_reason = "subquery_coverage_missing"
        else:
            coverage_reason = "subquery_coverage_incomplete"

        freshness = [r.get("freshness") for r in queries.values()]
        caller_freshness, callee_freshness = freshness[:2]
        freshness_statuses = [
            item.get("status") for item in freshness
            if isinstance(item, dict) and isinstance(item.get("status"), str)
        ]
        if "not_checked" in freshness_statuses:
            freshness_status = "not_checked"
        elif not freshness_statuses:
            freshness_status = "not_reported"
        elif len(freshness_statuses) == len(queries) and len(set(freshness_statuses)) == 1:
            freshness_status = freshness_statuses[0]
        else:
            freshness_status = "mixed"

        index_states = [r.get("index_available") for r in queries.values()]
        index_available = False if False in index_states else True if all(v is True for v in index_states) else None

        result = {
            "success": not subquery_errors,
            "symbol": symbol,
            "found_in": found_in,
            "callers": caller_items,
            "caller_count": len(caller_items),
            "callees": callee_items,
            "callee_count": len(callee_items),
            "depth": depth,
            "partial": (not (callers_ok and callees_ok and coverage_complete)
                        or freshness_status in {"not_checked", "not_reported", "mixed"}
                        or any(isinstance(item, dict) and item.get("complete") is False for item in freshness)
                        or truncated or stale),
            "coverage": {
                "complete": coverage_complete,
                "reason": coverage_reason,
                "callers": caller_coverage,
                "callees": callee_coverage,
            },
            "freshness": {
                "status": freshness_status,
                "callers": caller_freshness,
                "callees": callee_freshness,
            },
            "index_available": index_available,
            "truncated": truncated,
            "stale": stale,
            "subquery_errors": subquery_errors,
        }
        if depth > 1:
            result["hierarchy"] = {
                "expanded_callers": expanded_callers,
                "expanded_callees": expanded_callees,
            }
        return result

    def dead_code(self, root: str, limit: int = 200) -> dict[str, Any]:
        return self.deterministic_operation("dead-code", root, {"limit": int(limit)}, lambda: getattr(self.deterministic, "find_dead_code", getattr(self.deterministic, "detect_dead_code", None))(root, int(limit)))

    def secret_scan(self, root: str, path: str | None = None, scan_git_history: bool = False, commit_depth: int = 20) -> dict[str, Any]:
        return self.deterministic_operation("secret-scan", root, {"path": path, "git": scan_git_history, "depth": commit_depth}, lambda: self.deterministic.secret_scan(root, path, scan_git_history=scan_git_history, commit_depth=commit_depth))

    def schema_inspect(self, root: str, db_path: str | None = None) -> dict[str, Any]:
        return self.deterministic_operation("schema-inspect", root, {"db_path": db_path}, lambda: self.deterministic.schema_inspect(root, db_path))

    def explain_query(self, root: str, query: str, db_path: str | None = None) -> dict[str, Any]:
        return self.deterministic_operation("explain-query", root, {"query": query, "db_path": db_path}, lambda: self.deterministic.explain_query(root, query, db_path))

    def env_compat(self, root: str) -> dict[str, Any]:
        return self.deterministic_operation("env-compat", root, {}, lambda: self.deterministic.env_compat(root))

    def circular_dependencies(self, root: str, language: str = "python") -> dict[str, Any]:
        return self.deterministic_operation("circular-dependencies", root, {"language": language}, lambda: self.deterministic.find_circular_dependencies(root, language))

    def generate_types(self, root: str, path: str) -> dict[str, Any]:
        return self.deterministic_operation("generate-types", root, {"path": path}, lambda: self.deterministic.generate_types(root, path))

    def code_complexity(
        self, root: str, path: str | None = None, max_results: int = 20, include_tests: bool = False
    ) -> dict[str, Any]:
        return self.deterministic_operation(
            "code-complexity", root,
            {"path": path, "max": max_results, "include_tests": include_tests},
            lambda: self.deterministic.code_complexity(root, path, max_results, include_tests),
        )

    def extract_api_spec(self, root: str, framework: str | None = None, *,
                         limit: int | None = None, offset: int = 0,
                         expected_revision: str | None = None) -> dict[str, Any]:
        from .api_spec_extraction import API_SPEC_SOURCE_SCOPE_REVISION, _api_spec_framework_name, _linked_stat
        from .api_spec_page import (API_SPEC_REVISION_SCOPE, API_SPEC_SNAPSHOT_CONTRACT,
            api_spec_paging_error, api_spec_snapshot_page, valid_api_spec_snapshot)
        from pathlib import Path

        error = api_spec_paging_error(limit, offset, expected_revision)
        try:
            framework = _api_spec_framework_name(framework)
        except ValueError as exc:
            error = str(exc)
        if error:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False,
                    "operation_not_started": True, "error": error}

        def root_identity() -> tuple[str, tuple[int, int]]:
            path = Path(root).resolve(strict=True)
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or _linked_stat(info) or info.st_ino <= 0:
                raise ValueError("repository directory identity unavailable")
            return str(path), (info.st_dev, info.st_ino)

        def stale(reason: str) -> dict[str, Any]:
            return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
                    "error_code": "stale_api_spec_snapshot", "error": reason,
                    "next_action": "restart_api_spec_at_offset_zero"}

        try:
            canonical, identity = root_identity()
        except (OSError, RuntimeError, TypeError, ValueError):
            return stale("API specification repository identity unavailable")
        params = {"framework": framework, "source_scope_revision": API_SPEC_SOURCE_SCOPE_REVISION,
                  "snapshot_contract": API_SPEC_SNAPSHOT_CONTRACT, "physical_root": list(identity)}

        def snapshot_key(state: dict[str, Any]) -> str | None:
            fingerprint = state.get("fingerprint")
            if (not isinstance(fingerprint, str) or not fingerprint.strip()
                    or state.get("stale") or state.get("degraded") or state.get("truncated")):
                return None
            # Same derived namespace/key as deterministic_operation/_repo_cached.
            return stable_hash({"op": "det:extract-api-spec", "root": canonical,
                                "state": fingerprint, "params": params})

        def lookup(key: str | None) -> dict[str, Any] | None:
            cache = getattr(self, "repo_cache", None)
            if key is None or cache is None:
                return None
            try:
                value = cache.get(key)
                if root_identity() != (canonical, identity):
                    return None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
                return None
            return value if valid_api_spec_snapshot(value, canonical, framework) else None

        if expected_revision is not None:
            # A continuation is a read of one known retained extraction, not
            # permission to rescan or substitute a fresh/foreign snapshot.
            try:
                tracker = getattr(self, "repo_state", None)
                observe = getattr(tracker, "last_cache_observation", None)
                if callable(observe):
                    state = observe(canonical)
                else:
                    preprocessor = getattr(self, "preprocessor", None)
                    state = preprocessor.cache_fingerprint(canonical) if preprocessor is not None else None
                snapshot = lookup(snapshot_key(state)) if isinstance(state, dict) else None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
                snapshot = None
            if snapshot is None or snapshot["inventory_revision"] != expected_revision:
                return stale("API specification snapshot changed or is no longer retained")
            assert limit is not None
            return api_spec_snapshot_page(snapshot, limit=limit, offset=offset, retained=True)

        def compute() -> dict[str, Any]:
            result = self.deterministic.extract_api_spec(canonical, framework)
            try:
                if root_identity() != (canonical, identity):
                    return stale("API specification repository changed during extraction")
            except (OSError, RuntimeError, TypeError, ValueError):
                return stale("API specification repository changed during extraction")
            if isinstance(result, dict) and result.get("success") is True:
                # Hash the actual extracted receipt once as part of computing
                # its cached snapshot, not file contents or each continuation.
                result["root"] = canonical
                result["framework"] = framework
                result["inventory_revision"] = stable_hash({"contract": API_SPEC_SNAPSHOT_CONTRACT,
                    "root": canonical, "physical_root": identity, "framework": framework,
                    "endpoints": result.get("endpoints"), "coverage": result.get("coverage")})
                result["revision_scope"] = API_SPEC_REVISION_SCOPE
            return result

        result = self.deterministic_operation("extract-api-spec", canonical, params, compute)
        if result.get("success") is not True:
            return result
        if not valid_api_spec_snapshot(result, canonical, framework):
            return stale("API specification snapshot receipt is unavailable or invalid")
        try:
            if root_identity() != (canonical, identity):
                return stale("API specification repository identity changed")
        except (OSError, RuntimeError, TypeError, ValueError):
            return stale("API specification repository identity unavailable")
        if limit is None:
            return result  # Preserve the ordinary direct full OpenAPI document.
        # A fresh compute may have failed to persist. Observe its existing
        # cache entry once before advertising a retained continuation.
        state = result.get("workspace_cache")
        key = snapshot_key(state) if isinstance(state, dict) else None
        stored = lookup(key) if result.get("cache_hit") is not True else result
        retained = key is not None and isinstance(stored, dict) and stored.get("inventory_revision") == result["inventory_revision"]
        return api_spec_snapshot_page(result, limit=limit, offset=offset, retained=retained)

    def slice_dependency_graph(self, root: str, symbol: str, path: str | None = None, depth: int = 2) -> dict[str, Any]:
        if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= 5:
            return {"success": False, "status_code": 400, "error": "depth must be between 1 and 5"}
        if not isinstance(symbol, str) or not symbol.isidentifier() or keyword.iskeyword(symbol):
            return {"success": False, "status_code": 400, "error": "symbol must be a valid Python identifier"}
        return self.deterministic_operation("slice-dependency-graph", root, {"symbol": symbol, "path": path, "depth": depth}, lambda: self.deterministic.slice_dependency_graph(root, symbol, path, depth))

    def migration_drift(self, root: str, db_path: str | None = None) -> dict[str, Any]:
        return self.deterministic_operation("migration-drift", root, {"db_path": db_path}, lambda: self.deterministic.migration_drift(root, db_path))

    def package_audit(self, root: str, lockfile_path: str | None = None) -> dict[str, Any]:
        return self.deterministic_operation("package-audit", root, {"lockfile": lockfile_path}, lambda: self.deterministic.package_audit(root, lockfile_path))

    def structural_search(self, root: str, pattern: str, path: str | None = None, max_results: int = 30, *, file_offset: int = 0, match_offset: int = 0, expected_revision: str | None = None) -> dict[str, Any]:
        try:
            return self.deterministic_operation(
                "structural-search", root,
                {"pattern": pattern, "path": path, "max_results": max_results,
                 "file_offset": file_offset, "match_offset": match_offset, "expected_revision": expected_revision},
                lambda: self.deterministic.structural_search(
                    root, pattern, path=path, max_results=max_results, file_offset=file_offset, match_offset=match_offset,
                    expected_revision=expected_revision,
                ),
                # Never serve cached search pages whose revision guard may be stale.
                cache_results=False,
            )
        except MemoryError:
            return {"success": False, "error": "Structural search exceeded available memory",
                    "error_code": "resource_exhausted", "status_code": 503,
                    "terminal": False, "retryable": True}

    def context_budget(self, root: str, files: list[str] | None = None, max_tokens: int = 4000) -> dict[str, Any]:
        return self.deterministic_operation("context-budget", root, {"files": files, "max_tokens": max_tokens}, lambda: self.deterministic.context_budget(root, files=files, max_tokens=max_tokens))

    def git_diff(self, root: str, path: str | None = None, staged: bool = False, max_lines: int = 1000,
                 *, rev1: str | None = None, rev2: str | None = None) -> dict[str, Any]:
        if rev1 is not None or rev2 is not None:
            # Moving refs must be pinned afresh, not served from a workspace-only cache.
            return self.deterministic.git_diff(root, path=path, staged=staged, max_lines=max_lines, rev1=rev1, rev2=rev2)
        return self.deterministic_operation("git-diff", root, {"path": path, "staged": staged, "max_lines": max_lines}, lambda: self.deterministic.git_diff(root, path=path, staged=staged, max_lines=max_lines))

    def git_history_search(
        self,
        root: str,
        query: str,
        max_commits: int = 20,
        *,
        author: str | None = None,
        since: str | None = None,
        until: str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        params = {
            "query": query,
            "max_commits": max_commits,
            "author": author,
            "since": since,
            "until": until,
            "path": path,
        }
        return self.deterministic_operation(
            "git-history-search", root, params,
            lambda: self.deterministic.git_history_search(
                root, query, max_commits=max_commits,
                author=author, since=since, until=until, path=path,
            ),
        )

    def find_hotspots(self, root: str, days: int = 30, limit: int = 20) -> dict[str, Any]:
        return self.deterministic_operation(
            "find-hotspots", root,
            {"days": days, "limit": limit, "algorithm": "git-recency-half-life-90d-v1"},
            lambda: self.deterministic.find_hotspots(root, days=days, limit=limit),
        )

    def generate_tests_for_diff(self, root: str, diff: str | None = None, path: str | None = None,
                                *, cancel_event: Any = None) -> dict[str, Any]:
        from .service_code_assist import generate_tests_for_diff
        return generate_tests_for_diff(self, root, diff=diff, path=path, cancel_event=cancel_event)

    def cross_repo_contract(self, backend_root: str, frontend_root: str) -> dict[str, Any]:
        return self.deterministic_operation("cross-repo-contract", backend_root, {"frontend_root": frontend_root}, lambda: self.deterministic.cross_repo_contract(backend_root, frontend_root))

