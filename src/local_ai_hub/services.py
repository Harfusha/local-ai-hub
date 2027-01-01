from __future__ import annotations

# Retain module globals as monkeypatch targets for service mixins.
# ruff: noqa: F401

from .service_helpers import (
    _active_sqlite_databases as _active_sqlite_databases,
    _backend_completion_metadata as _backend_completion_metadata,
    _generation_cache_dispatch as _generation_cache_dispatch,
    cache_decision_reason as cache_decision_reason,
    generation_cache_key as generation_cache_key,
    is_retryable_local_backend_error as is_retryable_local_backend_error,
    normalize_context_for_hash as normalize_context_for_hash,
    normalize_generation_cache_prompt as normalize_generation_cache_prompt,
)
from .json_utils import dumps as json_dumps

import copy
import hashlib
import json
import keyword
import logging
import math
import os
import stat
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
import threading
import sys
import types
from collections.abc import Sequence
from concurrent.futures import wait as wait
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable, Mapping

from . import __version__
from .artifacts import ArtifactStore
from .budget import estimate_tokens, fit_text
from .cache import MemoryLRUCache, SQLiteCache, TieredCache, SingleFlightCache, SingleFlightGroup, stable_hash
from .conversations import ConversationStore
from .repository_scope import reject_retired_tenancy_fields
from .features import rollout_feature_enabled
from .normalizer import normalize_query, postprocess_model_output
from .semantic_cache import SemanticGenerationCache
from .model_policy import ModelExecutionPolicy
from .ollama_subagents import OllamaSubagentCatalog
from .process_utils import canonical_root
from .retrieval import fuse_ranked_paths
from .repo_tools import RepositoryTools
from .search_pagination import MAX_PAGE_SIZE, MAX_PAGE_WINDOW, pagination_bounds_error
from .scheduler import SchedulerCancelledError, SchedulerTimeoutError
from .router import ModelRouter, review_diff_complexity
from .sqlite_support import connect_sqlite
from .adoption_metrics import AdoptionMetricsStore
from .state_paths import configured_state_dir
from .speculative_lint import apply_path_coverage, normalize_changed_paths
from .lint_daemon import RuffDaemonPool, OwnedBiomeDaemonPool
from .async_jobs import capture_job_cancellation, current_job_should_stop
from .telemetry import TelemetryStore

logger = logging.getLogger(__name__)
from .agent_consistency import ConsistencyRequest, GuardWarning
from .agent_context import ContextCompiler, ContextRequest
from .agent_events import AgentStateStore
from .semantic_quality import assess_semantic_result
from .prompt_contracts import build_prompt
from .model_fallback_policy import configured_model_fallback_limit


from .service_repo_search import (
    _SOURCE_FOCUS_TERMS as _SOURCE_FOCUS_TERMS,
    _SOURCE_SUFFIXES as _SOURCE_SUFFIXES,
    _context_path_priority as _context_path_priority,
    _rag_fragment_matches_source as _rag_fragment_matches_source,
    _source_focused_query as _source_focused_query,
    enclosing_symbol_at_line as enclosing_symbol_at_line,
)


from .service_cancellation import _LinkedCancelEvent


from . import service_hybrid_context as _service_hybrid_context
from .service_hybrid_context import _CONTEXT_BACKEND_POOLS as _CONTEXT_BACKEND_POOLS


def _safe_int(val: Any, default: int, min_val: int | None = None, max_val: int | None = None) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        res = int(val)
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _safe_float(val: Any, default: float, min_val: float | None = None, max_val: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        res = float(val)
        if not math.isfinite(res):
            return default
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res










# enclosing_symbol_at_line re-exported above


from .service_review_diff import (
    _MAX_REVIEW_DIFF_CHUNKS,
    _REVIEW_DIFF_CONTEXT_FRACTION,
    _REVIEW_DIFF_MIN_CHUNK_TOKENS,
    _REVIEW_SYNTHESIS_CONTEXT_TOKENS,
    _merge_review_segment_results,
    _review_failure_details,
    _review_model_identity,
    _review_text_error,
    _split_review_diff,
)
_GUARD_REASON_SECRET_RE = re.compile(
    r"(?i)\b((?:token|api[-_]?key|access[-_]?token|refresh[-_]?token|auth(?:orization)?|bearer|secret|password|passwd|credential|cookie|private[-_]?key)\b\s*[:=]\s*)(?!Bearer\b)([\"']?)([^\"'\s,;]+)\2"
)
_GUARD_REASON_PROMPT_RE = re.compile(r"(?is)\b(?:system\s+|user\s+)?(?:prompt|instructions?)\s*[:=].*$")


def _redact_guard_reason(reason: Any) -> str:
    """Keep a short operator reason without persisting secret or prompt content."""
    text = str(reason or "").replace("\x00", "").strip()
    if not text:
        return ""
    text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [REDACTED]", text)
    text = _GUARD_REASON_SECRET_RE.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
    text = _GUARD_REASON_PROMPT_RE.sub("prompt: [REDACTED]", text)
    return text[:500]




from .resilience import CircuitBreakerRegistry

_GLOBAL_VRAM_LOCK = threading.RLock()


@contextmanager
def vram_priority(is_generation: bool = True):
    """Global lock to serialize heavy batch operations and prioritize LLM inference against VRAM thrashing."""
    with _GLOBAL_VRAM_LOCK:
        yield




# _SOURCE_FOCUS_TERMS / _context_path_priority re-exported above




from . import service_generation as _service_generation
from .service_generation import ServiceGenerationMixin
from . import service_delegation as _service_delegation
from .service_delegation import ServiceDelegationMixin
from .service_bounded_assist import ServiceBoundedAssistMixin
from . import service_repository as _service_repository
from .service_repository import ServiceRepositoryMixin
from . import service_coordination as _service_coordination
from .service_coordination import ServiceCoordinationMixin
from . import service_context as _service_context
from .service_context import ServiceContextMixin
from . import service_review as _service_review
from .service_review import ServiceReviewMixin
from . import service_commands as _service_commands
from .service_commands import ServiceCommandMixin

class _LegacySemanticEmbedding:
    """Keep the semantic generation cache on the incumbent managed route."""

    def __init__(self, services: Any):
        self.services = services

    @property
    def model_name(self):
        return self.services.embeddings.model_name

    def embedding_space_id(self):
        return self.services.embeddings.embedding_space_id()

    def encode(self, texts, **kwargs):
        owner = self.services.embeddings
        return self.services._run_embedding_route(owner, lambda: owner.encode(texts, **kwargs))


class LocalAIServices(ServiceGenerationMixin, ServiceBoundedAssistMixin, ServiceDelegationMixin, ServiceRepositoryMixin, ServiceCoordinationMixin, ServiceContextMixin, ServiceReviewMixin, ServiceCommandMixin):
    commands: Any = None
    task_store: Any = None
    verification_store: Any = None
    incident_store: Any = None
    adoption_metrics: Any = None
    rag: Any = None
    token_router: Any = None
    pipeline: Any = None
    preprocessor: Any = None
    tool_agent: Any = None
    blackboard: Any = None
    agent_state: Any = None
    semaphores: Any = None
    _VISION_MAX_OUTPUT_TOKENS = 4096
    consistency_guard: Any = None
    _adaptive_relevance_backoff_init_lock = threading.Lock()
    _ADAPTIVE_RELEVANCE_QUEUE_BACKOFF_SECONDS = 5.0
    _ADAPTIVE_RELEVANCE_TIMEOUT_BACKOFF_SECONDS = 30.0

    def _initialize_embedding_routes(self) -> None:
        self._embedding_route_lock = threading.RLock()
        self._embedding_route_owner = self.embeddings
        self._embedding_route_calls = 0
        self._embedding_candidate_route_calls = 0
        self._embedding_candidate_shutdown = threading.Event()
        self._embedding_route_epoch = 0
        self._embedding_routes_closed = False
        self._embedding_closed_owners: set[int] = set()
        self._structural_embedding_model = None
        self._structural_embedding_route_key = None

    @staticmethod
    def _normalize_structural_embedding_route(backend: str, device: str) -> tuple[str, str, bool]:
        if not isinstance(backend, str) or not isinstance(device, str):
            raise ValueError("explicit structural embedding backend/device required")
        backend, device = backend.casefold(), device.casefold()
        cuda = backend == "sentence-transformers" and re.fullmatch(r"cuda:(?:0|[1-9][0-9]{0,2})", device) is not None
        if not cuda and (backend != "openvino" or not re.fullmatch(r"cpu|(?:npu|gpu)(?:\.[0-9]+)?", device)):
            raise ValueError("verified offline OpenVINO or explicit CUDA structural embedding route required")
        return backend,device,cuda

    def _structural_embedding_legacy_model(self) -> Any:
        # The native model lifecycle cannot release an unrelated Ollama
        # resident runner. Do not select an unproven incumbent owner.
        legacy_backend = getattr(self.embeddings, "backend", None)
        legacy_model = getattr(self.embeddings, "model_name", "")
        if (legacy_backend not in {"openvino", "sentence-transformers"}
                and not (legacy_backend == "auto" and isinstance(legacy_model, str) and "/" in legacy_model
                         and getattr(self.embeddings, "active_backend", None) != "ollama")):
            raise ValueError("structural embedding requires a managed native incumbent")
        features = self.config.get("features", {})
        if features.get("rag", True) is not True or features.get("local_models", True) is not True:
            raise ValueError("embedding features disabled")
        return legacy_model

    def _structural_embedding_config(self, backend: str, device: str, cuda: bool) -> dict[str, Any]:
        from .embedding_contracts import _E5_MODEL, _E5_REVISION, _E5_SOURCE_FILES, _E5_CUDA_PRECISION
        models = {**self.config.get("models", {})}
        models.pop("embedding_sha256", None)
        models.pop("embedding_precision_contract", None)
        if cuda:
            models["embedding_precision_contract"] = _E5_CUDA_PRECISION
        models.update(embedding=_E5_MODEL, embedding_revision=_E5_REVISION,
                      embedding_digest=_E5_SOURCE_FILES["model.safetensors"][1],
                      embedding_backend=backend, embedding_device=device,
                      embedding_dimension=384, embedding_normalized=True, allow_hf_downloads=False)
        # Exact same canonical state, OpenVINO artifact cache and reservations.
        return {**self.config, "models": models,
                "cpu_retrieval": {**self.config.get("cpu_retrieval", {}),
                                  "embedding_max_seq_length": 512, "embedding_trust_remote_code": False},
                "openvino": {**self.config.get("openvino", {}), "cpu_fallback": False}}

    def structural_e5_metadata_config(self, *, backend: str, device: str) -> dict[str, Any]:
        """Resolve only configured structural storage identity, never an embedding owner."""
        from .embedding_contracts import _E5_MODEL
        backend,device,cuda=self._normalize_structural_embedding_route(backend,device)
        lock=self._embedding_route_lock
        # A passive status observation must not wait for a physical owner
        # cleanup/transition. The ordinary owner creation gate is unchanged.
        if not lock.acquire(blocking=False):
            raise RuntimeError("structural embedding metadata busy")
        try:
            if self._embedding_routes_closed:
                raise RuntimeError("embedding routes closed")
            incumbent=self._structural_embedding_model
            if incumbent is not None:
                if self._structural_embedding_route_key != (backend,device) or not self._structural_embedding_route_matches(incumbent):
                    raise ValueError("a different structural embedding route already selected")
                cfg=incumbent.config
            else:
                legacy_model=self._structural_embedding_legacy_model()
                if legacy_model == _E5_MODEL:
                    if not self._structural_embedding_owner_matches(self.embeddings,(backend,device)):
                        raise ValueError("incumbent E5 route differs from the verified structural configuration")
                    cfg=self.embeddings.config
                else:
                    cfg=self._structural_embedding_config(backend,device,cuda)
            # Copy only the identity inputs used by the storage metadata reader.
            return {key:dict(cfg.get(key,{})) for key in ("server","models","cpu_retrieval","openvino","rag")}
        finally:
            lock.release()

    def structural_e5_embedding(self, *, backend: str, device: str) -> Any:
        """Create one explicitly selected host route, never a project-local encoder."""
        from .embedding_contracts import _E5_MODEL
        from .embeddings import EmbeddingModel

        backend,device,cuda=self._normalize_structural_embedding_route(backend,device)
        with self._embedding_route_lock:
            if self._embedding_routes_closed:
                raise RuntimeError("embedding routes closed")
            incumbent = self._structural_embedding_model
            if incumbent is not None:
                if self._structural_embedding_route_key != (backend, device) or not self._structural_embedding_route_matches(incumbent):
                    raise ValueError("a different structural embedding route already selected")
                return incumbent
            legacy_model=self._structural_embedding_legacy_model()
            cfg=self._structural_embedding_config(backend,device,cuda)
            if legacy_model == _E5_MODEL:
                # An exact incumbent E5 owner must not be duplicated.
                owner = self.embeddings
            else:
                owner = EmbeddingModel(cfg)
                owner.telemetry = self.telemetry
            self._structural_embedding_model = owner
            self._structural_embedding_route_key = (backend, device)
            if not self._structural_embedding_route_matches(owner):
                self._structural_embedding_model = None
                self._structural_embedding_route_key = None
                raise ValueError("incumbent E5 route differs from the verified structural configuration")
            return owner

    def _structural_embedding_route_matches(self, owner: Any) -> bool:
        return (owner is getattr(self,"_structural_embedding_model",None)
                and self._structural_embedding_owner_matches(owner,getattr(self,"_structural_embedding_route_key",None)))

    def _structural_embedding_owner_matches(self, owner: Any, route: Any) -> bool:
        from .embedding_contracts import _E5_MODEL, _E5_REVISION, _E5_SOURCE_FILES, _E5_CUDA_PRECISION, e5_cuda_precision_contract

        try:
            models = owner.config["models"]
            features = self.config.get("features", {})
            return (features.get("rag", True) is True and features.get("local_models", True) is True
                    and route == (owner.backend.casefold(),owner.device.casefold())
                    and route == (models["embedding_backend"].casefold(),models["embedding_device"].casefold())
                    and owner.model_name == models["embedding"] == _E5_MODEL
                    and models.get("embedding_revision") == _E5_REVISION
                    and models.get("embedding_digest") == _E5_SOURCE_FILES["model.safetensors"][1]
                    and models.get("embedding_dimension") == 384 and models.get("embedding_normalized") is True
                    and models.get("allow_hf_downloads") is False
                    and owner.config["cpu_retrieval"].get("embedding_max_seq_length") == 512
                    and owner.config["openvino"].get("cpu_fallback") is False
                    and e5_cuda_precision_contract(owner.config) == (_E5_CUDA_PRECISION if route[0] == "sentence-transformers" else None)
                    and Path(owner.config["server"]["state_dir"]).resolve() == Path(self.config["server"]["state_dir"]).resolve())
        except (AttributeError, KeyError, TypeError, ValueError, OSError):
            return False

    @staticmethod
    def _embedding_route_rejection(code: str, *, retryable: bool = True) -> dict[str, Any]:
        return {"success": False, "error_code": code, "operation_not_started": True,
                "request_not_sent": True, "retryable": retryable, "terminal": not retryable}

    @staticmethod
    def _embedding_owner_idle(owner: Any) -> bool:
        try:
            count = owner.flight_group.stats()["inflight"]
            return type(count) is int and count == 0
        except (AttributeError, KeyError, TypeError, RuntimeError, ValueError, OSError):
            return False

    def _run_embedding_route(self, owner: Any, run: Any, *, wait_timeout: float | None = None,
                             require_current_owner: bool = False) -> Any:
        # Legacy fixture/mixin callers constructed without the app owner retain
        # their old path. An actual LocalAIServices always initializes this gate.
        lock = getattr(self, "_embedding_route_lock", None)
        if lock is None:
            if require_current_owner:
                return self._embedding_route_rejection("embedding_route_unowned", retryable=False)
            return run() if owner is getattr(self, "embeddings", None) else self._embedding_route_rejection("embedding_route_unowned", retryable=False)
        with lock:
            if self._embedding_routes_closed:
                return self._embedding_route_rejection("embedding_routes_closed", retryable=False)
            if owner is not self.embeddings and owner is not self._structural_embedding_model:
                return self._embedding_route_rejection("embedding_route_unowned", retryable=False)
            previous = self._embedding_route_owner
            if owner is not previous:
                if require_current_owner or self._embedding_route_calls or not self._embedding_owner_idle(previous):
                    return self._embedding_route_rejection("embedding_route_busy")
                # The physical worker stays registered through retained drains.
                # A subscriber timeout alone does not establish an idle owner.
                from .auxiliary_execution import auxiliary_timeout
                try:
                    timeout = auxiliary_timeout(3.0 if wait_timeout is None else min(3.0, wait_timeout))
                    if timeout <= 0:
                        return self._embedding_route_rejection("embedding_route_busy")
                    cleaned = previous.close(timeout_seconds=timeout)
                except Exception:
                    cleaned = False
                if cleaned is not True or not self._embedding_owner_idle(previous) or getattr(previous, "_model", None) is not None:
                    return self._embedding_route_rejection("embedding_route_cleanup_unconfirmed")
                self._embedding_route_owner = owner
                self._embedding_route_epoch += 1
            self._embedding_route_calls += 1
            if require_current_owner:
                self._embedding_candidate_route_calls += 1
                shutdown = self._embedding_candidate_shutdown
        try:
            # The explicit candidate receives a cancellation signal without
            # acquiring this route lock while waiting for the GPU/encoder.
            return run(shutdown) if require_current_owner else run()
        finally:
            with lock:
                if require_current_owner:
                    self._embedding_candidate_route_calls -= 1
                self._embedding_route_calls -= 1

    def embedding_route_status(self) -> dict[str, Any]:
        lock = getattr(self, "_embedding_route_lock", None)
        if lock is None:
            return self.embeddings.status()

        def transition(result: dict[str, Any] | None = None, *, selected: bool | None = None) -> dict[str, Any]:
            # A passive snapshot cannot establish readiness while the physical
            # route is changing. Preserve safe diagnostic fields, not a stale
            # positive loaded/active claim.
            return {**(result or {}), "loaded": None, "status_available": False,
                    "reason": "route_transition",
                    "structural_e5": {"selected": selected, "loaded": None,
                                      "status_available": False, "reason": "route_transition"},
                    "managed_embedding_route": None, "active_embedding_route": None}

        def observe_route() -> tuple[Any, Any, int, bool] | None:
            if not lock.acquire(blocking=False):
                return None
            try:
                return (self._structural_embedding_model, self._embedding_route_owner,
                        self._embedding_route_epoch, self._embedding_routes_closed)
            finally:
                lock.release()

        observed = observe_route()
        if observed is None:
            return transition()
        owner, active, epoch, closed = observed

        def same_route(current: tuple[Any, Any, int, bool]) -> bool:
            return (owner is current[0] and active is current[1]
                    and epoch == current[2] and closed == current[3])

        result = self.embeddings.status()
        if owner is not None and owner is not self.embeddings:
            # If a transition started during the first probe, do not begin a
            # second potentially blocking owner probe on the outdated route.
            current = observe_route()
            if current is None or not same_route(current):
                return transition(result, selected=(current[0] is not None) if current is not None else True)
            structural = owner.status()
        else:
            structural = result if owner is not None else None
        current = observe_route()
        if current is None or not same_route(current):
            # Structural owner selection itself may not advance the physical
            # route epoch until the first use. Check owner identity as well.
            return transition(result, selected=(current[0] is not None) if current is not None
                              else True if owner is not None else None)
        if owner is None:
            return result
        role = "structural_e5" if active is owner else "legacy"
        loaded = structural.get("loaded") if active is owner else result.get("loaded")
        return {**result, "structural_e5": {**structural, "selected": True},
                "managed_embedding_route": role,
                "active_embedding_route": role if loaded is True else None}

    def close_embedding_routes(self, *, timeout_seconds: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        with self._embedding_route_lock:
            self._embedding_routes_closed = True
            self._embedding_candidate_shutdown.set()
            # A candidate is registered before it can acquire the physical
            # GPU/encoder. Even with only the incumbent owner selected, do
            # not close or mark it closed until that registration drains.
            if (self._embedding_candidate_route_calls
                    or (self._structural_embedding_model is not None and self._embedding_route_calls)):
                return False
            owners = [self.embeddings]
            if self._structural_embedding_model is not None and self._structural_embedding_model is not self.embeddings:
                owners.append(self._structural_embedding_model)
            if len(owners) > 1 and not all(self._embedding_owner_idle(owner) for owner in owners):
                return False
            # Preserve the old shutdown callback contract for the incumbent;
            # optional owner is closed within the same remaining deadline.
            for owner in owners:
                if id(owner) in self._embedding_closed_owners:
                    continue
                callback = getattr(owner, "close", None)
                if callable(callback):
                    result = callback(timeout_seconds=max(0.0, deadline-time.monotonic()))
                    if result is False or (isinstance(result, Mapping)
                            and (result.get("cleanup_unconfirmed") is True or result.get("success") is False)):
                        return False
                self._embedding_closed_owners.add(id(owner))
            return True

    def _adaptive_relevance_queue_state(self) -> dict[str, Any]:
        state = getattr(self, "_adaptive_relevance_queue_backoff", None)
        if isinstance(state, dict):
            return state
        with self._adaptive_relevance_backoff_init_lock:
            state = getattr(self, "_adaptive_relevance_queue_backoff", None)
            if not isinstance(state, dict):
                state = {"lock": threading.Lock(), "until": 0.0, "reason": "backend_queue_full"}
                self._adaptive_relevance_queue_backoff = state
        return state

    def __init__(
        self,
        config: dict[str, Any],
        runtime: Any,
        scheduler: Any,
        embeddings: Any,
        artifacts: ArtifactStore,
        telemetry: TelemetryStore,
        repo_tools: RepositoryTools,
        repo_state: Any | None = None,
        code_index: Any | None = None,
        evidence: Any | None = None,
        learner: Any | None = None,
        tuner: Any | None = None,
        deterministic: Any | None = None,
        external_tools: Any | None = None,
    ):
        from .model_capability_matrix import capability_evidence_path, load_execution_manifest
        # Configuration loading already resolves this snapshot. Reuse it for
        # service construction; explicit refresh and status paths load it again.
        if "_capability_evidence_path" not in config:
            config["_capability_evidence_path"] = str(capability_evidence_path(config) or "")
        if not isinstance(config.get("_execution_manifest"), dict):
            config["_execution_manifest"] = load_execution_manifest(config)
        self.config = config
        self.runtime = runtime
        self.scheduler = scheduler
        self.embeddings = embeddings
        self._initialize_embedding_routes()
        self.artifacts = artifacts
        self.telemetry = telemetry
        self.repo_tools = repo_tools
        if repo_state is None:
            from .repo_state import RepoStateTracker
            repo_state = RepoStateTracker(config)
        self.repo_state = repo_state
        self.code_index = code_index
        self.evidence_store = evidence
        self.learner = learner
        self.tuner = tuner
        self.deterministic = deterministic
        self.external_tools = external_tools
        self.commands: Any | None = None
        lint_config = config.get("speculative_lint", {})
        self._lint_daemons = RuffDaemonPool(
            max_sessions=lint_config.get("max_daemon_sessions", 4),
            idle_ttl=lint_config.get("daemon_idle_ttl_seconds", 300),
        )
        self._biome_daemons = OwnedBiomeDaemonPool(
            max_sessions=lint_config.get("max_daemon_sessions", 4),
            idle_ttl=lint_config.get("daemon_idle_ttl_seconds", 300),
        )
        self.task_store: Any | None = None
        self.laya_decision_evaluator: Any | None = None
        self.verification_store: Any | None = None
        self.incident_store: Any | None = None
        self.adoption_metrics = AdoptionMetricsStore(configured_state_dir(config))
        self.router = ModelRouter(config)
        self.model_policy = ModelExecutionPolicy(config)
        self.profile_catalog = OllamaSubagentCatalog(config)
        self.rag: Any | None = None
        self.token_router: Any | None = None
        self.pipeline: Any | None = None
        self.preprocessor: Any | None = None
        self.tool_agent: Any | None = None
        self.swarm: Any | None = None
        self.blackboard: Any | None = None
        self.agent_state: Any | None = None
        self.consistency_guard: Any | None = None
        self.flight_group = SingleFlightGroup(shards=32, default_timeout_seconds=60.0)

        cache_cfg = config.get("cache", {})
        persistent = SQLiteCache(
            Path(config["server"]["state_dir"]) / "cache.sqlite",
            namespace="generation",
            ttl_seconds=int(cache_cfg.get("generation_ttl_seconds", 7 * 86400)),
            max_entries=int(cache_cfg.get("generation_max_entries", 5000)),
        )
        generation_tier = TieredCache(
            persistent,
            l1_entries=int(cache_cfg.get("l1_generation_entries", 512)),
            l1_ttl_seconds=int(cache_cfg.get("l1_generation_ttl_seconds", 1800)),
        )
        self.generation_cache = SingleFlightCache(generation_tier, enabled=bool(cache_cfg.get("generation", True)), wait_timeout_seconds=float(config.get("resilience", {}).get("singleflight_wait_timeout_seconds", 45)))
        embedding_cache = SQLiteCache(
            Path(config["server"]["state_dir"]) / "cache.sqlite",
            namespace="embeddings",
            ttl_seconds=int(cache_cfg.get("embedding_ttl_seconds", 30 * 86400)),
            max_entries=int(cache_cfg.get("embedding_max_entries", 100000)),
        )
        self.embedding_cache = TieredCache(
            embedding_cache,
            l1_entries=int(cache_cfg.get("l1_embedding_entries", 16384)),
            l1_ttl_seconds=int(cache_cfg.get("l1_embedding_ttl_seconds", 7200)),
        )
        self.embedding_cache_enabled = bool(cache_cfg.get("embeddings", True))
        workspace_cfg = config.get("workspace_cache", {})
        self.repo_cache = TieredCache(
            SQLiteCache(
                Path(config["server"]["state_dir"]) / "cache.sqlite",
                namespace="repo-results",
                ttl_seconds=int(workspace_cfg.get("repo_result_ttl_seconds", 7 * 86400)),
                max_entries=int(workspace_cfg.get("repo_result_max_entries", 20000)),
            ),
            l1_entries=int(cache_cfg.get("l1_repo_entries", 512)),
            l1_ttl_seconds=int(cache_cfg.get("l1_repo_ttl_seconds", 900)),
        )
        self.repo_flight = SingleFlightCache(self.repo_cache, enabled=True, wait_timeout_seconds=float(config.get("resilience", {}).get("singleflight_wait_timeout_seconds", 45)))
        from .context_warmup import ContextWarmup
        self._context_warmup = ContextWarmup()
        self.semantic_cache = SemanticGenerationCache(config, _LegacySemanticEmbedding(self))
        resilience = config.get("resilience", {})
        self.breakers = CircuitBreakerRegistry(
            failure_threshold=int(resilience.get("circuit_failure_threshold", 3)),
            cooldown_seconds=float(resilience.get("circuit_cooldown_seconds", 20)),
        )
        self.stale_generation_cache = SQLiteCache(
            Path(config["server"]["state_dir"]) / "cache.sqlite",
            namespace="generation-stale",
            ttl_seconds=int(resilience.get("stale_generation_ttl_seconds", 30 * 86400)),
            max_entries=int(resilience.get("stale_generation_max_entries", 10000)),
        )
        self._recent_focus_symbols: dict[tuple[str, str], list[str]] = {}
        self._focus_lock = threading.Lock()
        self._vram_model_lock = threading.RLock()
        self.fallback_count = 0
        self._semantic_lock_guard = threading.Lock()
        self._semantic_scope_locks: dict[str, threading.Lock] = {}
        self._index_refresh_lock = threading.Lock()
        self._index_refresh_state: dict[str, str] = {}
        self._query_expansion_l1 = MemoryLRUCache(1024, ttl_seconds=3600)
        conversation_cfg = config.get("model_conversations", {})
        self.conversations = ConversationStore(
            idle_ttl_seconds=float(conversation_cfg.get("idle_ttl_seconds", 900)),
            max_turns=int(conversation_cfg.get("max_turns", 12)),
            max_conversations=int(conversation_cfg.get("max_conversations", 1000)),
        )

    def set_rag(self, rag: Any) -> None:
        self.rag = rag

    @contextmanager
    def vram_priority(self, is_generation: bool = True):
        """Acquire lock to serialize heavy batch operations and prioritize LLM inference against VRAM thrashing."""
        with self._vram_model_lock:
            yield

    def set_commands(self, commands: Any) -> None:
        self.commands = commands

    def set_task_store(self, task_store: Any) -> None:
        self.task_store = task_store

    def set_laya_decision_evaluator(self, evaluator: Any) -> None:
        if evaluator is not None and not callable(evaluator):
            raise TypeError("Laya decision evaluator must be callable")
        self.laya_decision_evaluator = evaluator
        # Repeated identical advisory requests can reuse a validated choice.
        # Keep it local, short-lived, and reset it when the evaluator changes.
        self._laya_advisory_cache = MemoryLRUCache(128, ttl_seconds=15)

    def laya_advisory_available(self) -> bool:
        """Check the typed decision surface and evaluator without loading a neural model."""
        cfg = self.config.get("decision_ml", {})
        if not isinstance(cfg, Mapping) or cfg.get("enabled", True) is not True:
            return False
        return callable(getattr(self, "laya_decision_evaluator", None))

    def evaluate_laya_advisory(
        self, operation: Mapping[str, Any], *, root: str, baseline: Mapping[str, str],
        observation: dict[str, str] | None = None,
    ) -> str | None:
        """Return a validated active advisory choice; unavailable paths use deterministic routing."""
        from .laya_usage import record_laya_usage
        if observation is not None:
            observation.clear()
        data = operation.get("decision") if isinstance(operation, Mapping) else None
        category = data.get("category") if isinstance(data, Mapping) else ""
        if not self.laya_advisory_available():
            record_laya_usage(self, category, "unavailable", "runtime_unavailable")
            return None
        evaluator = self.laya_decision_evaluator
        cache = getattr(self, "_laya_advisory_cache", None)
        cache_key = ""
        if cache is not None:
            try:
                cache_key = stable_hash({
                    "root": canonical_root(root), "operation": operation,
                    "baseline": baseline, "configuration": self.config.get("decision_ml", {}),
                    "evaluator": id(evaluator),
                    "decision_model_revision": self._decision_model_revision(),
                })
                cached = cache.get(cache_key)
                if cached is not None:
                    # A cached suggestion is not authority for mutable source
                    # evidence. Fresh inference already verifies in its scoped
                    # evaluator, so only revalidate here on a cache hit.
                    from .laya_candidates import LayaCandidateStore

                    evidence_store = getattr(self, "evidence_store", None)
                    evidence_ids = data.get("evidence_ids") if isinstance(data, Mapping) else None
                    if not isinstance(evidence_ids, list) or not evidence_ids or evidence_store is None:
                        record_laya_usage(self, category, "unavailable", "unverified_evidence")
                        return None
                    try:
                        LayaCandidateStore._validate_context_source_evidence(
                            data, evidence_store=evidence_store,
                            canonical_root=str(Path(root).resolve(strict=True)),
                        )
                    except Exception:
                        record_laya_usage(self, category, "unavailable", "unverified_evidence")
                        return None
                    record_laya_usage(self, category, "cached", "cache")
                    return cached
            except (TypeError, ValueError, OSError):
                cache_key = ""
        try:
            result = evaluator(operation, root=root, _server_baseline=baseline)
        except Exception as exc:
            logger.debug("Laya advisory unavailable: %s", type(exc).__name__)
            record_laya_usage(self, category, "unavailable", "runtime_unavailable")
            return None
        decision = result.get("decision") if isinstance(result, Mapping) else None
        data = operation.get("decision") if isinstance(operation, Mapping) else None
        options = data.get("options") if isinstance(data, Mapping) else None
        suggestion = decision.get("suggestion") if isinstance(decision, Mapping) else None
        if (
            not isinstance(result, Mapping)
            or result.get("success") is not True
            or not isinstance(decision, Mapping)
            or decision.get("mode") != "advisory"
            or decision.get("status") != "success"
            or not isinstance(options, list)
            or suggestion not in options
        ):
            unavailable = (
                isinstance(decision, Mapping)
                and decision.get("status") in {"error", "skipped"}
                and decision.get("reason_codes") == ["MODEL_UNAVAILABLE"]
            )
            record_laya_usage(
                self, category, "unavailable", "runtime_unavailable" if unavailable else "invalid_suggestion",
            )
            return None
        # The typed evaluator can return a successful deterministic fallback
        # after an unavailable or abstaining model. Never cache or attribute it
        # to the model as a fresh suggestion.
        codes = decision.get("reason_codes")
        if codes != ["EVIDENCE_SUFFICIENT"]:
            reason = ("runtime_unavailable" if codes == ["MODEL_UNAVAILABLE"] else
                      "quality_policy" if codes == ["LOW_SIGNAL"] else "invalid_suggestion")
            record_laya_usage(self, category, "unavailable", reason)
            return None
        # A receipt is only bound to an executed, fresh advisory. Cache reuse is
        # not a new inference and carries no fresh decision identity.
        if observation is not None:
            from .laya_usage import bind_laya_observation
            bind_laya_observation(observation, result, category, suggestion)
        record_laya_usage(self, category, "suggested", "provider")
        if cache is not None and cache_key:
            cache.set(cache_key, suggestion)
        return suggestion

    def _decision_model_revision(self) -> int | None:
        """Invalidate advisory reuse immediately when an artifact is activated or rolled back."""
        try:
            from .decision_artifacts import active_manifest_revision

            server = self.config.get("server", {})
            state_dir = server.get("state_dir") if isinstance(server, Mapping) else None
            return active_manifest_revision(state_dir) if isinstance(state_dir, str) else None
        except (OSError, TypeError, ValueError):
            return None

    def set_verification_store(self, verification_store: Any) -> None:
        self.verification_store = verification_store

    def set_incident_store(self, incident_store: Any) -> None:
        self.incident_store = incident_store

    def set_token_router(self, token_router: Any) -> None:
        self.token_router = token_router

    def set_pipeline(self, pipeline: Any) -> None:
        self.pipeline = pipeline

    def set_preprocessor(self, preprocessor: Any) -> None:
        self.preprocessor = preprocessor

    def set_tool_agent(self, tool_agent: Any) -> None:
        self.tool_agent = tool_agent

    def set_blackboard(self, blackboard: Any) -> None:
        self.blackboard = blackboard

    def set_swarm(self, swarm: Any) -> None:
        self.swarm = swarm

    def set_vram_balancer(self, vram_balancer: Any) -> None:
        self.vram_balancer = vram_balancer

    def set_agent_state(self, store: Any) -> None:
        self.agent_state = store
        from .agent_events import SwarmPubSub
        SwarmPubSub.get_default(state_store=store)

    def set_consistency_guard(self, guard: Any) -> None:
        self.consistency_guard = guard

    def set_semaphores(self, semaphores: Any) -> None:
        self.semaphores = semaphores

    @staticmethod
    def _guard_truthy(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() not in {"", "0", "false", "no", "off", "none"}

    def _guard_decision(self, request: ConsistencyRequest, revision: str, *, reason: str = "", approval: Any = "") -> tuple[bool, bool]:
        """Persist bounded operator decisions through the guard's existing memory store."""
        reason_text = str(reason or "").strip()
        if not reason_text and not self._guard_truthy(approval):
            return False, False
        store = getattr(self.consistency_guard, "memory_store", None)
        if store is None or not callable(getattr(store, "record", None)):
            return True, False
        state_store = getattr(store, "state_store", None)
        if state_store is not None and getattr(state_store, "enabled", True) is False:
            return True, False
        if getattr(store, "enabled", True) is False:
            return True, False
        try:
            token = hashlib.sha256(
                f"{request.root}:{request.task_id}:{request.phase}:{revision}:{reason_text}:{approval}".encode("utf-8", "replace")
            ).hexdigest()[:16]
            recorder = getattr(self.consistency_guard, "record_decision", None)
            if not callable(recorder):
                return True, False
            saved = recorder(
                request, decision="override", reason=_redact_guard_reason(reason_text),
                approved=self._guard_truthy(approval),
                repository_revision=revision,
                path_refs=tuple(request.changed_paths), stable_key=f"consistency_decision:{token}",
            )
            return True, saved is not None and saved is not False
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Consistency decision persistence unavailable (%s)", type(exc).__name__)
            return True, False
        except Exception as exc:
            logger.error("Unexpected consistency decision failure (%s)", type(exc).__name__)
            return True, False

    def preflight_guard_task_state(self, request: ConsistencyRequest) -> dict[str, Any] | None:
        """Reject unavailable guarded task state before repository retrieval starts."""
        store = getattr(self.consistency_guard, "task_store", None)
        getter = getattr(store, "get", None)
        if store is None or not callable(getter):
            return {
                "status_code": 503,
                "success": False,
                "terminal": False,
                "retryable": True,
                "stop_code": "context_task_state_unavailable",
                "error": "context task state store unavailable",
            }
        try:
            state = getter(request.task_id)
        except Exception as exc:
            return {
                "status_code": 503,
                "success": False,
                "terminal": False,
                "retryable": True,
                "stop_code": "context_task_state_unavailable",
                "error": f"context task state unavailable: {type(exc).__name__}",
            }
        if state is None:
            return {
                "status_code": 404,
                "success": False,
                "terminal": True,
                "retryable": False,
                "stop_code": "context_task_state_missing",
                "error": "context task does not exist",
            }
        try:
            from .agent_tasks import _task_scope_root

            trusted_root = Path(_task_scope_root(state)).expanduser().resolve(strict=True)
            requested_root = Path(request.root).expanduser().resolve(strict=True)
            task_context = getattr(state, "context", None)
            trusted_session = str(getattr(task_context, "session_id", "") or "")
            if (not trusted_root.is_dir() or requested_root != trusted_root
                    or request.session_id != trusted_session):
                return {
                    "status_code": 403,
                    "success": False,
                    "terminal": True,
                    "retryable": False,
                    "stop_code": "context_task_identity_mismatch",
                    "error": "task context identity does not match",
                }
        except (OSError, RuntimeError, TypeError, ValueError):
            return {
                "status_code": 403,
                "success": False,
                "terminal": True,
                "retryable": False,
                "stop_code": "context_task_identity_unavailable",
                "error": "task context identity could not be verified",
            }
        return None

    def _guard_task_state(self, request: ConsistencyRequest, warnings: tuple[GuardWarning, ...], revision: str) -> tuple[str, bool, bool]:
        store = getattr(self.consistency_guard, "task_store", None)
        if not request.task_id:
            return "", False, self._guard_truthy(request.approval)
        if store is None or not callable(getattr(store, "get", None)):
            return "", False, False
        try:
            state = store.get(request.task_id)
        except Exception as exc:
            raise RuntimeError("context task state could not be read") from exc
        if state is None:
            raise RuntimeError("context task state is missing")
        status = getattr(getattr(state, "status", None), "value", getattr(state, "status", ""))
        boundary = tuple(item for item in warnings if item.requires_approval or item.severity.lower() in {"boundary", "high", "high-risk"})
        checkpoint_data = getattr(getattr(state, "checkpoint", None), "state_data", {}) or {}
        checkpoint_approval = checkpoint_data.get("approval") or checkpoint_data.get("approved") or checkpoint_data.get("coordinator_decision")
        approved = self._guard_truthy(request.approval) or self._guard_truthy(checkpoint_approval)
        if boundary and not approved and status == "active":
            warning_ids = tuple(dict.fromkeys(evidence_id for item in boundary for evidence_id in item.evidence_ids))[:24]
            try:
                from .agent_tasks import TaskCheckpoint, TaskStatus

                store.transition(
                    request.task_id,
                    TaskStatus.WAITING,
                    reason="consistency guard boundary warning",
                    actor="consistency_guard",
                    idempotency_key=f"guard-wait:{request.task_id}:{revision}",
                )
                store.checkpoint(
                    request.task_id,
                    TaskCheckpoint(
                        phase=request.phase,
                        next_action=boundary[0].recommended_action or "obtain approval before continuing",
                        affected_paths=tuple(request.changed_paths),
                        evidence_ids=warning_ids,
                        blockers=tuple(item.code for item in boundary)[:24],
                        state_data={"warning_ids": list(warning_ids), "repository_revision": revision},
                    ),
                    actor="consistency_guard",
                    idempotency_key=f"guard-checkpoint:{request.task_id}:{revision}",
                )
            except Exception as exc:
                raise RuntimeError("context guard checkpoint could not be persisted") from exc
        elif approved and status == "waiting":
            try:
                store.resume(request.task_id, actor="consistency_guard", idempotency_key=f"guard-resume:{request.task_id}:{revision}")
            except Exception as exc:
                raise RuntimeError("context guard resume could not be persisted") from exc
        try:
            refreshed = store.get(request.task_id)
            refreshed_status = getattr(getattr(refreshed, "status", None), "value", getattr(refreshed, "status", ""))
            refreshed_status = str(refreshed_status)
            return (
                refreshed_status,
                bool(refreshed_status.lower() == "waiting" or (boundary and not approved)),
                approved,
            )
        except Exception as exc:
            raise RuntimeError("refreshed context task state could not be read") from exc

    def _guard_stop_code(self, request: ConsistencyRequest, boundary: bool) -> str:
        """Check task state only when a boundary request names a task."""
        if not boundary or not request.task_id:
            return ""
        agent_state = getattr(self, "agent_state", None)
        if agent_state is not None and getattr(agent_state, "enabled", True) is False:
            return "agent_os_disabled"
        store = getattr(self.consistency_guard, "task_store", None)
        if store is None or getattr(store, "enabled", True) is False:
            return "agent_os_disabled"
        state_store = getattr(store, "state_store", None)
        if state_store is not None and getattr(state_store, "enabled", True) is False:
            return "agent_os_disabled"
        getter = getattr(store, "get", None)
        if not callable(getter):
            return "guard_task_state_unavailable"
        try:
            if getter(request.task_id) is None:
                return "guard_task_state_unavailable"
        except Exception:
            return "guard_task_state_unavailable"
        return ""

    def _touch_project(self, root: str) -> None:
        # Local AI: repository reads refresh only explicitly registered projects.
        if self.preprocessor is not None:
            self.preprocessor.touch_if_registered(root)

    def _repo_cache_state(self, root: str) -> dict[str, Any]:
        """Prefer watcher-backed preprocessing state over spawning Git on hot reads."""
        if self.preprocessor is not None:
            fast = self.preprocessor.cache_fingerprint(root)
            if isinstance(fast, dict) and fast.get("fingerprint"):
                return fast
        tracker = getattr(self, "repo_state", None)
        if tracker is not None and hasattr(tracker, "fingerprint"):
            return tracker.fingerprint(root)
        return {}

    def _resident_optimize(self, route: dict[str, Any], task_type_override: str, complexity_override: str) -> dict[str, Any]:
        cfg = self.config.get("routing", {})
        # A configured primary owns foreground identity. Residency may optimize
        # legacy role-only configurations, but must not silently replace it.
        if self.config.get("models", {}).get("primary"):
            return route
        if (not cfg.get("prefer_resident_model", False)
                or complexity_override == "heavy" or route.get("model_override") is True):
            return route
        try:
            active = self.scheduler.status().get("active_model")
        except Exception:
            active = None
        if not active:
            return route

        models = self.config["models"]
        desired = route["model"]
        reason = None
        resident_execution_role = None
        if route["task_type"] in {"code", "review"}:
            if desired == models.get("fast_code") and active == models.get("heavy_code"):
                # Both roles are explicitly configured; timing history is optional.
                desired = active
                reason = "resident-heavy-substitutes-fast"
            elif desired == models.get("heavy_code") and active == models.get("fast_code"):
                margin = int(cfg.get("resident_fast_margin", 1))
                threshold = int(cfg.get("heavy_min_score", 3))
                # Do not override an explicit heavy request. Only collapse borderline auto-routing.
                borderline = complexity_override == "auto" and route.get("complexity_score", 0) < threshold + margin
                if borderline:
                    desired = active
                    reason = "resident-fast-borderline-heavy"
        elif (
            route["task_type"] == "reasoning"
            and cfg.get("reasoning_resident_fallback", False)
            and task_type_override == "auto"
            and active in {models.get("heavy_code"), models.get("fast_code")}
        ):
            desired = active
            reason = (
                "resident-heavy-reasoning-fallback"
                if active == models.get("heavy_code")
                else "resident-fast-reasoning-fallback"
            )
            if active == models.get("fast_code"):
                resident_execution_role = "fast_code"

        if desired != route["model"]:
            from .model_retirement import is_retired_model_on_host
            if is_retired_model_on_host(desired):
                return route
            route = dict(route)
            route["original_model"] = route["model"]
            route["model"] = desired
            route["resident_optimization"] = reason
            if resident_execution_role is not None:
                route["resident_execution_role"] = resident_execution_role
        return route

    def _fallback_models(self, requested: str, *, candidate_allowed: Callable[[str], bool] | None = None) -> list[str]:
        cfg = self.config.get("resilience", {})
        limit = configured_model_fallback_limit(self.config)
        if limit == 0:
            return []
        preprocessing = self.config.get("preprocessing", {})
        preprocessing_model = preprocessing.get("model") if isinstance(preprocessing, dict) else None
        if requested == preprocessing_model:
            return []
        preprocessing_draft_model = preprocessing.get("draft_model") if isinstance(preprocessing, dict) else None
        draft_fallback = (
            requested == preprocessing_draft_model
            and isinstance(preprocessing_model, str)
            and preprocessing_model.strip()
            and preprocessing_model != requested
        )
        # Role names do not establish model compatibility. Only an explicit
        # model-to-model mapping authorizes a foreground fallback.
        configured = cfg.get("model_fallbacks", {})
        candidates = ([preprocessing_model] if draft_fallback else
                      configured.get(requested, []) if isinstance(configured, dict) else [])
        if not isinstance(candidates, list):
            return []
        out: list[str] = []
        from .model_retirement import is_retired_model_on_host
        for candidate in candidates:
            if (isinstance(candidate, str) and candidate and candidate == candidate.strip()
                    and candidate != requested and candidate not in out and "\x00" not in candidate
                    and not is_retired_model_on_host(candidate)
                    and (candidate_allowed is None or candidate_allowed(candidate))):
                out.append(candidate)
        return out[:limit]

    def _semantic_scope_lock(self, scope: str) -> threading.Lock:
        with self._semantic_lock_guard:
            lock = self._semantic_scope_locks.get(scope)
            if lock is None:
                lock = threading.Lock()
                self._semantic_scope_locks[scope] = lock
                # Bound lock registry; correctness does not depend on preserving old unlocked keys.
                if len(self._semantic_scope_locks) > 2048:
                    for key in list(self._semantic_scope_locks)[:512]:
                        candidate = self._semantic_scope_locks.get(key)
                        if candidate is not None and not candidate.locked():
                            self._semantic_scope_locks.pop(key, None)
            return lock

    def _available_vram_mb(self) -> Any:
        balancer = getattr(self, "vram_balancer", None)
        if not balancer:
            return None
        status = balancer.status()
        if status.get("available", "vram_available_mb" in status):
            return status.get("vram_available_mb")
        return None

    def _battery_context_budget_factor(self) -> float:
        balancer = getattr(self, "vram_balancer", None)
        if balancer is None:
            return 1.0
        return 0.5 if balancer.status().get("battery_saver") is True else 1.0

    def _observe_tuner_safely(self, model: str, result: dict[str, Any], elapsed_ms: float) -> None:
        try:
            self.tuner.observe(model, result, elapsed_ms)
        except (TypeError, ValueError, OverflowError) as tuner_exc:
            logger.debug(
                "Model tuning observation skipped (%s)",
                type(tuner_exc).__name__,
            )








































































































































































    DOMAIN_SYNONYMS = {
        "save": ["Save", "Store", "Persist", "Write", "Dump"],
        "load": ["Load", "Read", "Fetch", "Get", "Parse"],
        "database": ["SQLite", "Database", "ExecuteQuery", "Connection", "Transaction", "Query"],
        "auth": ["Auth", "Login", "Token", "User", "Session", "Authenticate", "Permission"],
        "api": ["Endpoint", "Route", "Handler", "Request", "Response", "Client"],
        "cache": ["Cache", "LRU", "Evict", "TTL", "Hit", "Miss"],
        "config": ["Config", "Settings", "Options", "Environment", "Params"],
        "test": ["Test", "Assert", "Fixture", "Mock", "Suite"],
        "logging": ["Logger", "Log", "Info", "Warning", "Error", "Debug"],
        "event": ["Event", "Emit", "Subscribe", "Publish", "Listener", "Handler"],
    }





















from .execution_admission import request_budgeted as _request_budgeted

# These public request owners cover HTTP, MCP, SDK and internal entrypoints.
# Nested composition retains one ledger; status/cancel/recovery stays unbudgeted.
for _budgeted_method in (
    "delegate", "delegate_profile", "review", "reason", "second_opinion", "assist",
    "speculative_draft", "task_scaffold", "review_diff", "compress", "complete_code",
    "generate_tests", "delegate_repo", "solve_repo", "route_context", "vision", "transcribe",
    "batch_delegate", "continue_conversation",
):
    setattr(LocalAIServices, _budgeted_method, _request_budgeted(getattr(LocalAIServices, _budgeted_method)))


class _ServicesModuleProxy(types.ModuleType):
    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        for module in (_service_generation, _service_delegation, _service_repository, _service_coordination, _service_context, _service_review, _service_commands, _service_hybrid_context):
            if hasattr(module, name):
                setattr(module, name, value)

sys.modules[__name__].__class__ = _ServicesModuleProxy


__all__ = [
    'AdoptionMetricsStore',
    'AgentStateStore',
    'Any',
    'ArtifactStore',
    'CircuitBreakerRegistry',
    'ConsistencyRequest',
    'ContextCompiler',
    'ContextRequest',
    'ConversationStore',
    'GuardWarning',
    'LocalAIServices',
    'MAX_PAGE_SIZE',
    'MAX_PAGE_WINDOW',
    'Mapping',
    'MemoryLRUCache',
    'ModelExecutionPolicy',
    'ModelRouter',
    'OllamaSubagentCatalog',
    'OwnedBiomeDaemonPool',
    'Path',
    'RepositoryTools',
    'RuffDaemonPool',
    'SQLiteCache',
    'SchedulerCancelledError',
    'SchedulerTimeoutError',
    'SemanticGenerationCache',
    'Sequence',
    'ServiceCommandMixin',
    'ServiceContextMixin',
    'ServiceCoordinationMixin',
    'ServiceDelegationMixin',
    'ServiceGenerationMixin',
    'ServiceRepositoryMixin',
    'ServiceReviewMixin',
    'SingleFlightCache',
    'SingleFlightGroup',
    'TelemetryStore',
    'TieredCache',
    '_CONTEXT_BACKEND_POOLS',
    '_GLOBAL_VRAM_LOCK',
    '_GUARD_REASON_PROMPT_RE',
    '_GUARD_REASON_SECRET_RE',
    '_LinkedCancelEvent',
    '_MAX_REVIEW_DIFF_CHUNKS',
    '_REVIEW_DIFF_CONTEXT_FRACTION',
    '_REVIEW_DIFF_MIN_CHUNK_TOKENS',
    '_REVIEW_SYNTHESIS_CONTEXT_TOKENS',
    '_SOURCE_FOCUS_TERMS',
    '_SOURCE_SUFFIXES',
    '_ServicesModuleProxy',
    '__version__',
    '_active_sqlite_databases',
    '_backend_completion_metadata',
    '_context_path_priority',
    '_generation_cache_dispatch',
    '_merge_review_segment_results',
    '_rag_fragment_matches_source',
    '_redact_guard_reason',
    '_review_failure_details',
    '_review_model_identity',
    '_review_text_error',
    '_safe_float',
    '_safe_int',
    '_service_commands',
    '_service_context',
    '_service_coordination',
    '_service_delegation',
    '_service_generation',
    '_service_hybrid_context',
    '_service_repository',
    '_service_review',
    '_source_focused_query',
    '_split_review_diff',
    'annotations',
    'apply_path_coverage',
    'assess_semantic_result',
    'build_prompt',
    'cache_decision_reason',
    'canonical_root',
    'capture_job_cancellation',
    'closing',
    'configured_state_dir',
    'connect_sqlite',
    'contextmanager',
    'copy',
    'current_job_should_stop',
    'enclosing_symbol_at_line',
    'estimate_tokens',
    'fit_text',
    'fuse_ranked_paths',
    'generation_cache_key',
    'hashlib',
    'is_retryable_local_backend_error',
    'json',
    'json_dumps',
    'keyword',
    'logger',
    'logging',
    'math',
    'normalize_changed_paths',
    'normalize_context_for_hash',
    'normalize_generation_cache_prompt',
    'normalize_query',
    'os',
    'pagination_bounds_error',
    'postprocess_model_output',
    're',
    'reject_retired_tenancy_fields',
    'review_diff_complexity',
    'rollout_feature_enabled',
    'shlex',
    'shutil',
    'sqlite3',
    'stable_hash',
    'stat',
    'subprocess',
    'sys',
    'threading',
    'time',
    'types',
    'vram_priority',
    'wait',
]
