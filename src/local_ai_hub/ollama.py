from __future__ import annotations

from .managed_routes import (managed_model_names, managed_cuda_admission,
                             mapped_native_model_excluded, managed_model_scope_rejection,
                             is_vulkan_model_library, require_non_vulkan_model_backend)

import json
import hashlib
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from collections.abc import Callable, Iterator
from http.client import HTTPResponse
from typing import Any, TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from .magnitude_provider import MagnitudeProvider
    from .basalt_provider import BasaltProviderRouter

    class _StreamFlags(TypedDict, total=False):
        single_attempt: bool
        force_ollama: bool

    class _ProfileStrategy(TypedDict, total=False):
        task_strategy: str

    class _ObservationOptions(TypedDict):
        timeout: float
        should_stop: None
        deadline: float | None

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlparse

_ORIGINAL_URLOPEN = urlopen

from .llama_cpp import _TransportPhaseTimeout, LlamaCppRouter, _cancel_response_on_stop, _open_interruptible_response, _read_response_body, _set_response_timeout, _stop_requested
from .llama_cpp_runtime import LlamaCppManagedRuntime, catalog_pinned_model_entry, llama_cpp_managed_selected
from .inference_route import required_inference_device
from .llm_context_recovery import fit_recovered_context
from .ollama_models import (
    ModelPreparationAdmissionRejected,
    ModelPreparationCancelled,
    ModelPreparationNotStarted,
    OllamaModelNotFoundError,
    OllamaModelsMixin,
    ollama_model_identity,
)
from .ollama_benchmark import OllamaBenchmarkMixin
from .execution_admission import admit_transport, installed_policy, measured_usage, model_input_tokens
from .request_budget import BudgetExceededError, current_execution_budget
from .monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope
from .json_utils import dumps as json_dumps

__all__ = [
    "OllamaRuntime",
    "ModelPreparationAdmissionRejected",
    "ModelPreparationCancelled",
    "ModelPreparationNotStarted",
    "OllamaModelNotFoundError",
    "OllamaModelsMixin",
    "OllamaBenchmarkMixin",
]

logger = logging.getLogger(__name__)


_HTTP_ERROR_BODY_LIMIT = 65_536


def _uncertain_model_transport(endpoint: str, error: BaseException, *, response_received: bool = False) -> bool:
    """A model call may have reached the backend unless connection setup failed."""
    if endpoint not in {"/api/generate", "/api/chat", "/api/embed"}:
        return False
    if response_received:
        return True
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, _TransportPhaseTimeout) and reason.phase == "connect":
        return False
    return not isinstance(reason, (ConnectionRefusedError, socket.gaierror))


def _unknown_model_result(error: str, retries: int, *, provider: str = "ollama") -> dict[str, Any]:
    return {"error": error, "outcome_unknown": True, "terminal": True,
            "retryable": False, "_lah_retry_count": retries, "_lah_provider": provider}


def _model_http_failure(endpoint: str, status: int, error: str, retries: int) -> dict[str, Any] | None:
    """Do not replay a failed physical inference on a generic server error."""
    if endpoint not in {"/api/generate", "/api/chat", "/api/embed"} or status < 500:
        return None
    return {"error": error, "error_code": "provider_http_error", "status_code": status,
            "terminal": True, "retryable": False, "_lah_retry_count": retries,
            "_lah_provider": "ollama"}


def _admit_nested_model_retry(attempt: int, endpoint: str = "/api/generate") -> bool:
    """Charge physical provider attempts to an enclosing work budget."""
    if attempt <= 0 or endpoint not in {"/api/chat", "/api/generate"}:
        return True
    from .work_contracts import claim_work_model_first_attempt, reserve_work_model_attempt

    admitted = claim_work_model_first_attempt() if attempt == 1 else reserve_work_model_attempt()
    return admitted is not False


def _oom_context_request(payload: dict[str, Any], default_context: int) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Halve KV allocation only when retained input fits a conservative byte bound."""
    raw_options = payload.get("options")
    if raw_options is not None and not isinstance(raw_options, dict):
        return None, {"reason": "invalid_context_options"}
    options = dict(raw_options or {})
    try:
        original = int(options.get("num_ctx", default_context))
    except (TypeError, ValueError, OverflowError):
        return None, {"reason": "invalid_context_options"}
    reduced = original // 2
    metadata = {"original_num_ctx": original, "effective_num_ctx": reduced,
                "input_truncated": False, "device_changed": False}
    if reduced < 1024:
        return None, {**metadata, "reason": "context_floor"}
    adjusted, recovery = fit_recovered_context(payload, original, reduced)
    if recovery.get("reason") == "native_preset_context_halved":
        recovery["reason"] = "oom_context_halved"
    return adjusted, recovery


def _read_http_error_body(error: HTTPError, deadline: float | None = None, should_stop: Any | None = None) -> str:
    try:
        with _cancel_response_on_stop(error, should_stop, deadline):
            if deadline is None:
                raw = error.read(_HTTP_ERROR_BODY_LIMIT + 1)
            else:
                chunks: list[bytes] = []
                total = 0
                read_chunk = getattr(error, "read1", None) or error.read
                while total <= _HTTP_ERROR_BODY_LIMIT:
                    if _stop_requested(should_stop):
                        raise InterruptedError("request cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("request deadline expired")
                    _set_response_timeout(error, remaining)
                    chunk = read_chunk(min(65536, _HTTP_ERROR_BODY_LIMIT + 1 - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                if time.monotonic() >= deadline:
                    raise TimeoutError("request deadline expired")
                raw = b"".join(chunks)
    except Exception:
        if _stop_requested(should_stop):
            raise InterruptedError("request cancelled") from None
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("request deadline expired") from None
        raise
    finally:
        error.close()
    truncated = len(raw) > _HTTP_ERROR_BODY_LIMIT
    body = raw[:_HTTP_ERROR_BODY_LIMIT].decode("utf-8", errors="replace")
    return body + ("\n...[truncated]" if truncated else "")


def _normalise_keep_alive(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return an Ollama-valid keep_alive value without mutating caller input."""
    if payload is None:
        return None
    clean = dict(payload)
    if str(clean.get("keep_alive", "")).strip() == "-1":
        clean["keep_alive"] = "-1m"
    return clean

from .process_utils import (
    atomic_write_file,
    close_job_object,
    hidden_run_kwargs,
    managed_process_lock,
    open_named_job_object,
    popen_managed,
    pid_alive,
    process_owner_record,
    process_owner_state,
    set_process_priority,
    terminate_job_object,
    terminate_tree,
    wait_job_object_empty,
    windows_job_contains_process,
)
from .model_policy import ModelExecutionPolicy, resource_device_for_model


class RepetitionWatchdog:
    """Detects repetitive degenerative generation loops in streaming LLM responses."""

    def __init__(self, max_repeat: int = 3, min_line_len: int = 4):
        self.max_repeat = max_repeat
        self.min_line_len = min_line_len
        self.buffer = ""
        self.lines: list[str] = []
        self.word_buffer = ""
        self.loop_detected = False
        self.cycle_length: int = 0

    def push(self, delta: str) -> bool:
        """Push streaming delta. Returns True if a repetitive loop is detected."""
        if self.loop_detected or not delta:
            return self.loop_detected
        self.word_buffer = (self.word_buffer + delta)[-512:]
        self.buffer += delta
        if "\n" in self.buffer:
            parts = self.buffer.split("\n")
            self.buffer = parts[-1]
            for line in parts[:-1]:
                cleaned = line.strip()
                norm = cleaned.lstrip("-* \t").strip()
                if len(norm) >= self.min_line_len:
                    self.lines.append(norm)
                    if len(self.lines) > 30:
                        self.lines.pop(0)
                    if self._check_loop():
                        self.loop_detected = True
                        return True
        if self._check_ngram_loop() or self._check_word_loop():
            self.loop_detected = True
            return True
        return False
    def _check_word_loop(self) -> bool:
        words = re.findall(r"[\w]+(?:['’][\w]+)?", self.word_buffer.casefold())
        count = len(words)
        if count < self.max_repeat:
            return False
        for width in range(1, min(8, count // self.max_repeat) + 1):
            repeats = max(4, self.max_repeat + 1) if width == 1 else self.max_repeat
            if count < width * repeats:
                continue
            tail = words[-width * repeats:]
            cycle = tail[-width:]
            if all(tail[i:i + width] == cycle for i in range(0, len(tail), width)):
                return True
        return False

    def _check_ngram_loop(self) -> bool:
        """Catch repeated token cycles in streamed or complete responses."""
        tokens = [
            token.strip(".,!?;:()[]{}<>\\\"'").lower()
            for token in self.word_buffer.split()
        ]
        tail = [token for token in tokens if token][-64:]
        if len(tail) < self.max_repeat * 2:
            return False

        for end in range(len(tail), max(0, len(tail) - 12), -1):
            for width in range(1, min(12, end // self.max_repeat) + 1):
                minimum_repeats = self.max_repeat + (1 if width == 1 else 0)
                if end < width * minimum_repeats:
                    continue
                pattern = tail[end - width:end]
                repeats = 1
                cursor = end - width
                while cursor >= width and tail[cursor - width:cursor] == pattern:
                    repeats += 1
                    cursor -= width
                if repeats >= minimum_repeats:
                    return True
        return False
    def _check_loop(self) -> bool:
        n = len(self.lines)
        if n < self.max_repeat:
            return False
        # 1-line repetition: X, X, X
        last = self.lines[-1]
        if all(self.lines[-i] == last for i in range(1, self.max_repeat + 1)):
            self.cycle_length = 1
            return True
        # 2-line cycle: A, B, A, B, A, B
        if n >= self.max_repeat * 2:
            a, b = self.lines[-2], self.lines[-1]
            if a != b:
                is_2_cycle = True
                for k in range(1, self.max_repeat + 1):
                    if self.lines[-2 * k] != a or self.lines[-2 * k + 1] != b:
                        is_2_cycle = False
                        break
                if is_2_cycle:
                    self.cycle_length = 2
                    return True
        # 3-line cycle: A, B, C, A, B, C, A, B, C
        if n >= self.max_repeat * 3:
            a, b, c = self.lines[-3], self.lines[-2], self.lines[-1]
            if len({a, b, c}) >= 2:
                is_3_cycle = True
                for k in range(1, self.max_repeat + 1):
                    if (
                        self.lines[-3 * k] != a
                        or self.lines[-3 * k + 1] != b
                        or self.lines[-3 * k + 2] != c
                    ):
                        is_3_cycle = False
                        break
                if is_3_cycle:
                    self.cycle_length = 3
                    return True
        return False

    def trim_trailing_loop(self, text: str) -> str:
        """Trims redundant trailing repeated loop cycles from the generated response."""
        if not self.loop_detected or self.cycle_length <= 0 or not text:
            return text
        text_lines = text.splitlines(keepends=True)
        if not text_lines:
            return text
        # Remove (self.max_repeat - 1) * self.cycle_length trailing repeating lines
        lines_to_remove = (self.max_repeat - 1) * self.cycle_length
        removed = 0
        idx = len(text_lines) - 1
        while idx >= 0 and removed < lines_to_remove:
            line_content = text_lines[idx].strip()
            norm = line_content.lstrip("-* \t").strip()
            if len(norm) >= self.min_line_len:
                removed += 1
            idx -= 1
        if idx >= 0:
            return "".join(text_lines[:idx + 1]).rstrip() + "\n"
        return text


class OllamaRuntime(OllamaModelsMixin, OllamaBenchmarkMixin):
    # ServiceGenerationMixin may attach a private callback to record each Ollama
    # HTTP dispatch. Other runtimes do not inherit this contract implicitly.
    _supports_http_attempt_telemetry = True
    # Request strategy informs recovery, without splitting model residency.
    supports_task_strategy_requests = True

    def __init__(self, config: dict[str, Any], *, managed_name: str = "ollama"):
        require_non_vulkan_model_backend(config)
        self.config = config
        self.base_url = config["server"]["ollama_url"].rstrip("/")
        self.timeout = float(config["server"].get("request_timeout_seconds", 300))
        self.state_dir = Path(config["server"]["state_dir"])
        self.state_dir.mkdir(parents=True, exist_ok=True)
        safe_name = "".join(ch for ch in str(managed_name) if ch.isalnum() or ch in {"-", "_"}) or "ollama"
        self.managed_name = safe_name
        self.managed_pid_path = self.state_dir / f"{safe_name}.managed.pid"
        self.managed_owner_path = self.state_dir / f"{safe_name}.owner.json"
        self.managed_lock_path = self.state_dir / f"{safe_name}.managed.lock"
        self._managed_owner: dict[str, Any] | None = None
        self._managed_process: subprocess.Popen[Any] | None = None
        self.model_policy = ModelExecutionPolicy(config)
        from .basalt_provider import BasaltProviderRouter
        self.basalt = None
        self.basalt_error = None
        try:
            self.basalt = BasaltProviderRouter.from_config(config)
        except (ValueError, OSError) as exc:
            self.basalt_error = str(exc)
        self.llama_cpp_managed = LlamaCppManagedRuntime(config)
        mixed_managed = (isinstance(config.get("llama_cpp"), dict)
                         and config["llama_cpp"].get("managed_with_ollama") is True)
        self.llama_cpp = LlamaCppRouter(config, managed_runtime=(
            self.llama_cpp_managed if llama_cpp_managed_selected(config) or mixed_managed else None
        ))
        self.magnitude: MagnitudeProvider | None = None
        if isinstance(config.get("magnitude"), dict) and config["magnitude"].get("enabled") is True:
            from .basalt_routes import is_basalt_model_id
            from .magnitude_provider import MagnitudeProvider as _MagnitudeProvider, MagnitudeRoute
            magnitude_route = MagnitudeRoute.from_config(config)
            if magnitude_route is not None:
                if (is_basalt_model_id(magnitude_route.model)
                        or (self.basalt is not None and self.basalt.supports(magnitude_route.model))
                        or self.llama_cpp.supports_model(magnitude_route.model)):
                    raise ValueError("Magnitude model is also assigned to another native provider")
                self.magnitude = _MagnitudeProvider(magnitude_route)
        self._meta_cache: dict[str, Any] = {}
        self._meta_cache_at: dict[str, float] = {}
        self._ensure_lock = threading.Lock()
        self._mixed_provider_lock = threading.RLock()
        self._mixed_fallback_guard: socket.socket | None = None
        self._mixed_fallback_model: str | None = None
        self._mixed_fallback_preparing = False
        self._mixed_fallback_admitted = False

    def _is_embedding_model(self, model: str) -> bool:
        configured = str(self.config.get("models", {}).get("embedding", "") or "").strip()
        return bool(configured) and str(model or "").strip() == configured

    def cpu_route_device_for_model(self, model: str) -> str | None:
        return self.llama_cpp.cpu_route_device_for_model(model)

    def cpu_memory_estimate_for_model(
        self, model: str, context_tokens: int, *, deadline: float | None = None,
    ) -> dict[str, int] | None:
        return self.llama_cpp.cpu_memory_estimate_for_model(model, context_tokens, deadline=deadline)

    def adaptive_moe_fit_for_model(self, model: str, *, task_strategy: str | None = None) -> bool:
        basalt = getattr(self, "basalt", None)
        if basalt is not None and basalt.supports(model):
            return True
        return self.llama_cpp.adaptive_moe_fit_for_model(model, task_strategy=task_strategy)

    def _llama_version_label(self) -> str:
        if llama_cpp_managed_selected(self.config):
            mode = str(self.llama_cpp_managed.status().get("mode", ""))
            if mode.startswith("CUDA"):
                return "llama.cpp CUDA"
            if mode.startswith("Vulkan"):
                return "llama.cpp Vulkan"
            if mode.startswith("SYCL"):
                return "llama.cpp SYCL"
            return "llama.cpp CPU" if mode == "none" else "llama.cpp"
        return "llama.cpp external"

    def managed_vision_candidate(self, model: str) -> dict[str, Any] | None:
        """Recognize an exact local managed CUDA vision declaration without loading it."""
        settings = self.config.get("llama_cpp", {})
        if not managed_cuda_admission(settings) or model not in managed_model_names(settings):
            return None
        routes = settings.get("models", {})
        entry = routes.get(model) if isinstance(routes, dict) else None
        selected = self.config.get("models", {}).get("vision") == model
        if not selected and not (isinstance(entry, dict) and "mmproj_filename" in entry):
            return None
        basalt = getattr(self, "basalt", None)
        if basalt is not None and basalt.supports(model):
            return None  # The existing native Basalt vision route owns this model.

        def invalid() -> dict[str, Any]:
            return {"success": False, "error_code": "managed_vision_identity_invalid",
                    "error": "Managed CUDA vision needs an exact local model and projector, with fallback disabled.",
                    "terminal": True, "retryable": False, "operation_not_started": True, "request_not_sent": True}

        if isinstance(entry, dict):
            try:
                entry = catalog_pinned_model_entry(model, entry)
            except ValueError:
                return invalid()
        managed = getattr(self, "llama_cpp_managed", None)
        router = getattr(self, "llama_cpp", None)
        if (settings.get("mode") != "on" or settings.get("backend") != "cuda"
                or settings.get("fallback_to_ollama") is True or not isinstance(entry, dict)
                or managed is None or getattr(router, "managed_runtime", None) is not managed):
            return invalid()
        from .llama_cpp import _loopback_url
        try:
            url = _loopback_url(entry.get("url"))
            _, owned_url = managed._port_and_url()
        except (ValueError, TypeError):
            return invalid()
        alias = entry.get("served_model", model)
        if (not url or url != owned_url or not isinstance(alias, str) or not alias or alias != alias.strip()
                or any(name != model and isinstance(routes.get(name), dict)
                       and routes[name].get("served_model", name) == alias for name in managed_model_names(settings))):
            return invalid()
        identity = {"url": url, "alias": alias}
        try:
            model_dir = Path(managed.model_dir).resolve()
            paths = []
            for filename_key, digest_key in (("model_filename", "model_sha256"), ("mmproj_filename", "mmproj_sha256")):
                filename, digest = entry.get(filename_key), entry.get(digest_key)
                if (not isinstance(filename, str) or Path(filename).name != filename
                        or not filename.lower().endswith(".gguf") or not isinstance(digest, str)
                        or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
                    return invalid()
                directory = managed._route_model_dir(entry) if filename_key == "model_filename" else model_dir
                path = directory / filename
                if path.is_symlink() or path.resolve().parent != directory or not path.is_file():
                    return invalid()
                paths.append(path)
                identity.update({filename_key: filename, digest_key: digest})
                if digest is None:
                    stat = path.stat()
                    identity[f"{filename_key}_stat"] = (stat.st_size, stat.st_mtime_ns, getattr(stat, "st_ino", 0))
            if paths[0].samefile(paths[1]):
                return invalid()
        except (OSError, ValueError, TypeError):
            return invalid()
        # The managed preset builder verifies configured digests and records
        # local file identity for exact resident admission. This is only a
        # declaration, not a loaded or capable model claim.
        return identity

    def _managed_vision_identity(self, model: str, *, require_explicit_load: bool = False) -> tuple[Any, ...] | None:
        managed = self.llama_cpp_managed
        if require_explicit_load:
            verify = getattr(managed, "explicit_vision_load_identity", None)
            return verify(model) if callable(verify) else None
        identity = managed.process_identity()
        if identity is not None and managed.current_device() == "CUDA0":
            return identity
        verify = getattr(managed, "supervisor_vision_identity", None)
        return verify(model) if callable(verify) else None

    def managed_vision_preflight(self, model: str, candidate: dict[str, Any], *,
                                 deadline: float | None = None, should_stop: Any | None = None,
                                 proof: dict[str, Any] | None = None,
                                 resident_context_tokens: int | None = None) -> dict[str, Any] | None:
        """Check actual scheduler-prepared native residency and image capability before dispatch."""
        strict = resident_context_tokens is not None
        def unstarted(code: str, message: str, *, retryable: bool = False) -> dict[str, Any]:
            retryable = retryable and not strict
            return {"success": False, "error_code": code, "error": message, "terminal": not retryable,
                    "retryable": retryable, "operation_not_started": True, "request_not_sent": True}

        if strict and (type(resident_context_tokens) is not int or resident_context_tokens <= 0):
            return unstarted("invalid_request", "Resident vision requires a positive context.")

        def request_identity() -> tuple[Any, ...] | None:
            return self._managed_vision_identity(model, require_explicit_load=strict)

        if self.managed_vision_candidate(model) != candidate:
            return unstarted("managed_vision_identity_invalid", "Managed vision route changed before dispatch.")
        managed = self.llama_cpp_managed
        identity = request_identity()
        if identity is None:
            if strict:
                return unstarted("resident_vision_unsupported", "An exact owned native explicit-load vision generation is not verified.")
            return unstarted("managed_vision_not_resident", "Managed vision process ownership is not verified.", retryable=True)
        try:
            snapshot = self.loaded_model_inventory(force_refresh=True, should_stop=should_stop, deadline=deadline)
        except Exception:
            snapshot = None
        rows = snapshot.get("models") if isinstance(snapshot, dict) and snapshot.get("complete") is True else None
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or any(
            rows[0].get(key) != value for key, value in {"name": model, "model": model, "served_model": candidate["alias"],
                "endpoint_url": candidate["url"], "backend": "llama.cpp-cuda", "status": "loaded"}.items()
        ):
            return unstarted("managed_vision_not_resident", "Managed vision residency is not verified.", retryable=True)
        if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
            return unstarted("vision_preflight_failed", "Managed vision metadata preflight stopped.", retryable=True)
        # The fresh inventory above refreshes the same router's model metadata.
        # Read it directly; /api/show could fall through to a same-named Ollama model.
        try:
            metadata = self.llama_cpp.model_capabilities(model)
        except Exception:
            metadata = None
        details = metadata.get("details") if isinstance(metadata, dict) else None
        architecture = details.get("architecture") if isinstance(details, dict) else None
        modalities = architecture.get("input_modalities") if isinstance(architecture, dict) else None
        if not isinstance(metadata, dict) or metadata.get("error"):
            return unstarted("vision_preflight_failed", "Managed vision capability metadata is unavailable.", retryable=True)
        if request_identity() != identity:
            return unstarted("managed_vision_not_resident", "Managed vision process changed before dispatch.", retryable=True)
        if (metadata.get("model") != model or not isinstance(modalities, list) or not any(isinstance(value, str) and value.lower() == "image" for value in modalities)):
            return unstarted("vision_model_unsupported", "The loaded managed model does not verify image input capability.")
        if resident_context_tokens is not None:
            observed = rows[0].get("context_length")
            native_context = details.get("loaded_context_length") if isinstance(details, dict) else None
            contexts = [value for value in (observed, native_context) if type(value) is int and value > 0]
            if not contexts or len(set(contexts)) != 1 or contexts[0] < resident_context_tokens:
                return unstarted("resident_vision_unavailable", "The exact loaded vision context is not verified.")
        if proof is not None:
            proof.update(runtime=managed, model=model, alias=candidate["alias"], url=candidate["url"],
                         verify=lambda: self.managed_vision_candidate(model) == candidate and request_identity() == identity)
        return None

    def native_ollama_metadata(self, model: str, endpoint: str, *, timeout: float,
                               deadline: float | None = None) -> dict[str, Any]:
        """Read metadata from the Ollama origin without managed-provider substitution."""
        if endpoint not in {"/api/tags", "/api/show", "/api/version", "/api/ps"}:
            raise ValueError("unsupported native Ollama metadata endpoint")
        if not self.config.get("ollama", {}).get("enabled", False):
            return {"error": "native Ollama is disabled"}
        payload = {"model": model} if endpoint == "/api/show" else None
        return self._request_json_interruptible(endpoint, payload, timeout=timeout, should_stop=None,
                                                deadline=deadline, single_attempt=True)

    def request(
        self,
        endpoint: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None,
        single_attempt: bool = False,
    ) -> dict[str, Any]:
        from .model_retirement import retired_inference_response
        if rejection := retired_inference_response(endpoint, payload):
            return rejection
        parent_deadline = current_deadline()
        if parent_deadline is not None:
            deadline = min(deadline, parent_deadline.deadline) if deadline is not None else parent_deadline.deadline
        if (deadline is not None and time.monotonic() >= deadline) or (timeout is not None and timeout <= 0):
            return {"error": "Ollama request deadline expired", "timed_out": True,
                    "operation_not_started": True, "request_not_sent": True}
        if payload is not None and endpoint in {"/api/chat", "/api/generate"}:
            return self.request_stream(
                endpoint, payload, None, timeout, should_stop=should_stop, deadline=deadline,
                on_request_attempt=on_request_attempt, task_strategy=task_strategy,
                **({"single_attempt": True} if single_attempt else {}),
            )
        if endpoint == "/api/show":
            model = payload.get("name", payload.get("model", "")) if isinstance(payload, dict) else ""
            if isinstance(payload, dict) and payload.get("model", model) != model:
                return {"error": "Conflicting model identity"}
            magnitude = getattr(self, "magnitude", None)
            if magnitude is not None and magnitude.supports(str(model)):
                installed = magnitude.listing()
                if installed is None:
                    return {"error": "Magnitude model metadata unavailable", "status_code": 404}
                return {"model": model, "digest": installed.get("digest"),
                        "details": {"backend": "magnitude",
                                    "configured_context_length": installed.get("context_length")},
                        "capabilities_complete": False}
            basalt = getattr(self, "basalt", None)
            if basalt is not None and basalt.supports(str(model)):
                if isinstance(payload, dict) and payload.get("model", model) != model:
                    return {"error": "Conflicting Basalt model identity"}
                result = basalt.model_capability_metadata(str(model))
                return result if isinstance(result, dict) else {"error": "Basalt model metadata unavailable"}
            if mapped_native_model_excluded(getattr(self, "config", {}).get("llama_cpp"), model):
                return managed_model_scope_rejection()
            installed = self._lazy_installed_model(str(model))
            if installed is not None:
                return {"model": model, "digest": installed["digest"],
                        "details": {"backend": installed["backend"],
                                    "configured_context_length": installed.get("context_length")},
                        "capabilities_complete": False}
            if self._is_lazy_managed_model(str(model)):
                return {"error": "Installed managed model identity unavailable", "status_code": 404}
            router = getattr(self, "llama_cpp", None)
            describe = getattr(router, "model_capabilities", None)
            if callable(describe):
                result = describe(str(model))
                if isinstance(result, dict):
                    return result
        magnitude = getattr(self, "magnitude", None)
        if (endpoint in {"/api/embed", "/api/embeddings"} and isinstance(payload, dict)
                and magnitude is not None and magnitude.supports(str(payload.get("model", "")))):
            return {"success": False, "error": "Magnitude embedding capability is not qualified",
                    "request_not_sent": True, "operation_not_started": True, "terminal": True, "retryable": False,
                    "_lah_provider": "magnitude"}
        if not bool(self.config.get("ollama", {}).get("enabled", False)):
            basalt = getattr(self, "basalt", None)
            llama_off = str(self.config.get("llama_cpp", {}).get("mode", "auto")).lower() == "off"
            lazy = self.config.get("llama_cpp", {}).get("lazy_load_models") is True
            if endpoint == "/api/version":
                router = getattr(self, "llama_cpp", None)
                if not llama_off and router is not None and router.is_online():
                    return {"version": self._llama_version_label()}
                lazy_rows = self.llama_cpp_managed.lazy_model_listing() if lazy else []
                if lazy_rows:
                    return {"version": "llama.cpp managed CUDA provider", "provider": "llama.cpp-cuda", "model_loaded": None}
                # A provisioned Magnitude candidate is not a running model.
                # This stat-only observation never starts a service or hashes a file.
                magnitude_row = magnitude.listing() if magnitude is not None else None
                if magnitude is not None and magnitude_row is not None:
                    inventory = magnitude.inventory()
                    complete = inventory.get("complete") is True
                    return {"version": "Magnitude native provider", "provider": "magnitude",
                            "identity_verified": (isinstance(magnitude_row.get("digest"), str)
                                and magnitude_row["digest"] == getattr(getattr(magnitude, "route", None), "sha256", None)),
                            "resident_inventory_complete": complete,
                            "model_loaded": bool(inventory.get("models")) if complete else None}
                # Only this actual native fallback needs provisioned pack
                # metadata. A different authoritative version does not.
                basalt_rows = basalt.listing() if basalt is not None else []
                if basalt is not None and basalt_rows:
                    # Provisioned availability permits scheduler-driven first load;
                    # don't describe an unloaded candidate as a running model.
                    inventory = basalt.inventory()
                    return {"version": "Basalt native provider", "provider": "basalt-cuda",
                            "resident_inventory_complete": inventory.get("complete") is True,
                            "model_loaded": bool(inventory.get("models")) if inventory.get("complete") is True else None}
                return {"error": "No configured native runtime available"}
            if endpoint == "/api/tags":
                basalt_rows = basalt.listing() if basalt is not None else []
                magnitude_row = magnitude.listing() if magnitude is not None else None
                if magnitude_row is not None:
                    basalt_rows = [*basalt_rows, magnitude_row]
                lazy_rows = self.llama_cpp_managed.lazy_model_listing() if lazy else []
                if lazy:
                    return {"models": lazy_rows + [row for row in basalt_rows if row["name"] not in {item["name"] for item in lazy_rows}],
                            "complete": len(lazy_rows) == len(managed_model_names(self.config.get("llama_cpp", {})))}
                models = [] if llama_off else self._online_llama_cpp_models()
                if models is None and not basalt_rows:
                    return {"error": "llama.cpp router unavailable"}
                legacy_names = set(models or [])
                return {"models": [{"name": model} for model in (models or [])] +
                        [row for row in basalt_rows if row["name"] not in legacy_names],
                        "complete": models is not None}
            if endpoint == "/api/ps":
                try:
                    rows = [] if llama_off else self.llama_cpp.loaded_model_details()
                except Exception:
                    return {"error": "llama.cpp model inventory unavailable"}
                if basalt is not None:
                    snapshot = basalt.inventory()
                    if snapshot.get("complete") is not True:
                        return {"error": "Basalt resident inventory unavailable"}
                    rows = [*rows, *snapshot.get("models", [])]
                if magnitude is not None:
                    snapshot = magnitude.inventory()
                    if snapshot.get("complete") is not True:
                        return {"error": "Magnitude resident inventory unavailable"}
                    rows = [*rows, *snapshot.get("models", [])]
                return {"models": [
                    {"name": row["name"], "model": row["name"],
                     "backend": row.get("backend"), "context_length": row.get("context_length"),
                     **({"digest": row.get("digest")} if row.get("backend") == "magnitude" else {}),
                     "size": row.get("size_bytes"), "size_vram": row.get("vram_bytes"),
                     "details": {"quantization_level": row.get("quantization")}}
                    for row in rows
                ]}
            return {"error": "Ollama is not the selected backend and this endpoint is not provided by llama.cpp"}
        if (should_stop is not None or deadline is not None
                or (endpoint == "/api/embed" and urlopen is _ORIGINAL_URLOPEN)):
            return self._request_json_interruptible(
                endpoint, payload, timeout=timeout, should_stop=should_stop, deadline=deadline,
                single_attempt=single_attempt,
            )
        payload = _normalise_keep_alive(payload)
        body = json_dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        attempts = 1 if single_attempt else max(1, int(self.config.get("ollama", {}).get("request_attempts", 2)))
        retry_delay = max(0.0, float(self.config.get("ollama", {}).get("retry_delay_seconds", 0.6)))
        total_timeout = max(0.0, float(timeout if timeout is not None else self.timeout))
        request_deadline = time.monotonic() + total_timeout
        last_error = "unknown Ollama error"
        attempts_used = 0
        response_received = False
        for attempt in range(1, attempts + 1):
            if not _admit_nested_model_retry(attempt, endpoint):
                return {"error": "work model-call budget exhausted", "error_code": "work_model_call_budget_exhausted",
                        "terminal": True, "retryable": False, "_lah_retry_count": attempt - 1}
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                break
            embedding_identity: dict[str, Any] = {}
            if endpoint == "/api/embed":
                from .auxiliary_execution import _auxiliary_rejection, admit_auxiliary_attempt
                if payload is None:
                    return _auxiliary_rejection("Embedding request payload must be an object.", "invalid_auxiliary_input")
                denied = admit_auxiliary_attempt(self, payload, attempt, observed_identity=embedding_identity)
                if denied is not None:
                    return denied
            req = Request(f"{self.base_url}{endpoint}", data=body, headers=headers)
            try:
                attempts_used += 1
                with urlopen(req, timeout=remaining) as response, _cancel_response_on_stop(response, None, request_deadline):
                    response_received = True
                    raw = _read_response_body(response, request_deadline).decode("utf-8")
                    result = json.loads(raw) if raw else {}
                    if isinstance(result, dict):
                        result["_lah_retry_count"] = max(0, attempt - 1)
                        if endpoint == "/api/embed" and "model_digest" in embedding_identity:
                            result["_lah_embedding_model_digest"] = embedding_identity["model_digest"]
                    return result
            except HTTPError as exc:
                response_received = True
                try:
                    raw = _read_http_error_body(exc, request_deadline)
                except (socket.timeout, TimeoutError) as read_error:
                    last_error = f"Ollama request timed out: {read_error}"
                    break
                last_error = f"HTTP {exc.code}: {raw}"
                failure = _model_http_failure(endpoint, exc.code, last_error, max(0, attempt - 1))
                if failure is not None:
                    return failure
                if exc.code < 500 or attempt >= attempts:
                    return {"error": last_error, "_lah_retry_count": max(0, attempt - 1)}
            except URLError as exc:
                last_error = f"Ollama unavailable: {exc.reason}"
                if _uncertain_model_transport(endpoint, exc, response_received=response_received):
                    return _unknown_model_result(last_error, max(0, attempt - 1))
                if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)) or attempt >= attempts:
                    break
            except (socket.timeout, TimeoutError) as exc:
                last_error = f"Ollama request timed out: {exc}"
                if _uncertain_model_transport(endpoint, exc, response_received=response_received):
                    return {**_unknown_model_result(last_error, max(0, attempt - 1)), "timed_out": True}
                break
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if _uncertain_model_transport(endpoint, exc, response_received=response_received):
                    return _unknown_model_result(last_error, max(0, attempt - 1))
                if "timeout" in str(exc).lower() or "timed out" in str(exc).lower() or attempt >= attempts:
                    break
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                break
            if retry_delay:
                time.sleep(min(retry_delay, remaining))
        return {"error": last_error, "_lah_retry_count": max(0, attempts_used - 1),
                "timed_out": time.monotonic() >= request_deadline,
                **({"operation_not_started": True} if not response_received else {})}

    def _request_json_interruptible(
        self,
        endpoint: str,
        payload: dict[str, Any] | None,
        *,
        timeout: float | None,
        should_stop: Any | None,
        deadline: float | None,
        single_attempt: bool = False,
    ) -> dict[str, Any]:
        """Send bounded JSON requests with cancellation and retry handling."""
        started = time.monotonic()
        timeout_budget = max(0.0, float(timeout if timeout is not None else self.timeout))
        request_deadline = started + timeout_budget
        if deadline is not None:
            request_deadline = min(request_deadline, float(deadline))
        if _stop_requested(should_stop):
            return {"success": False, "preempted": True, "error": "request cancelled before Ollama request", "_lah_provider": "ollama"}
        if request_deadline <= time.monotonic():
            return {"error": "Ollama request deadline expired", "timed_out": True, "_lah_provider": "ollama"}

        clean = _normalise_keep_alive(payload)
        body = json_dumps(clean).encode("utf-8") if clean is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        # Startup owns its polling window; a version probe must not run a
        # nested transport retry sequence inside that window.
        attempts = 1 if single_attempt or endpoint == "/api/version" else max(1, int(self.config.get("ollama", {}).get("request_attempts", 2)))
        retry_delay = max(0.0, float(self.config.get("ollama", {}).get("retry_delay_seconds", 0.6)))
        last_error = "unknown Ollama error"
        attempts_used = 0
        response_received = False
        timeout_phase = None
        for attempt in range(1, attempts + 1):
            if not _admit_nested_model_retry(attempt, endpoint):
                return {"error": "work model-call budget exhausted", "error_code": "work_model_call_budget_exhausted",
                        "terminal": True, "retryable": False, "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
            if _stop_requested(should_stop):
                return {"success": False, "preempted": True, "error": "request cancelled during Ollama request", "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
            if time.monotonic() >= request_deadline:
                return {"error": last_error, "timed_out": True, "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
            embedding_identity: dict[str, Any] = {}
            if endpoint == "/api/embed":
                from .auxiliary_execution import _auxiliary_rejection, admit_auxiliary_attempt
                if payload is None:
                    return _auxiliary_rejection("Embedding request payload must be an object.", "invalid_auxiliary_input")
                denied = admit_auxiliary_attempt(self, payload, attempt, observed_identity=embedding_identity)
                if denied is not None:
                    return denied
            response_received = False
            req = Request(f"{self.base_url}{endpoint}", data=body, headers=headers)
            request_dispatched = False

            def mark_dispatch(*_args: Any) -> None:
                nonlocal request_dispatched
                request_dispatched = True

            def cancelled_result() -> dict[str, Any]:
                error = "request cancelled during Ollama request"
                result = {"success": False, "preempted": True, "error": error,
                          "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
                if (request_dispatched or response_received) and endpoint in {"/api/generate", "/api/chat", "/api/embed"}:
                    result.update(_unknown_model_result(error, attempt - 1))
                return result

            retryable = False
            try:
                attempts_used += 1
                with _open_interruptible_response(
                    req, request_deadline, should_stop, on_dispatch=mark_dispatch,
                ) as response, _cancel_response_on_stop(
                    response, should_stop, request_deadline,
                ):
                    response_received = True
                    raw = _read_response_body(response, request_deadline, should_stop).decode("utf-8", errors="replace")
                    status = int(getattr(response, "status", getattr(response, "code", 200)) or 200)
                if _stop_requested(should_stop):
                    return cancelled_result()
                if time.monotonic() >= request_deadline:
                    error = "Ollama request deadline expired"
                    result = {"error": error, "timed_out": True, "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
                    if request_dispatched or response_received:
                        if endpoint in {"/api/generate", "/api/chat", "/api/embed"}:
                            result.update(_unknown_model_result(error, attempt - 1))
                    return result
                if status >= 400:
                    last_error = f"HTTP {status}: {raw[:2000]}"
                    failure = _model_http_failure(endpoint, status, last_error, max(0, attempt - 1))
                    if failure is not None:
                        return failure
                    retryable = status >= 500
                else:
                    try:
                        result = json.loads(raw) if raw else {}
                    except (json.JSONDecodeError, UnicodeError) as exc:
                        return {"error": f"Invalid Ollama JSON response: {exc}", "error_code": "invalid_provider_response",
                                "terminal": True, "retryable": False, "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
                    if isinstance(result, dict):
                        result.setdefault("_lah_retry_count", attempt - 1)
                        if endpoint == "/api/embed" and "model_digest" in embedding_identity:
                            result["_lah_embedding_model_digest"] = embedding_identity["model_digest"]
                        return result
                    return {"error": "Ollama returned a non-object JSON response", "error_code": "invalid_provider_response",
                            "terminal": True, "retryable": False, "_lah_retry_count": attempt - 1, "_lah_provider": "ollama"}
            except HTTPError as exc:
                response_received = True
                try:
                    raw = _read_http_error_body(exc, request_deadline, should_stop)
                except InterruptedError:
                    return cancelled_result()
                except (socket.timeout, TimeoutError) as read_error:
                    last_error = f"Ollama request timed out: {read_error}"
                    result = {"error": last_error, "timed_out": True, "_lah_retry_count": attempt - 1,
                              "_lah_provider": "ollama"}
                    if endpoint in {"/api/generate", "/api/chat", "/api/embed"}:
                        result.update(_unknown_model_result(last_error, attempt - 1))
                    return result
                last_error = f"HTTP {exc.code}: {raw}"
                failure = _model_http_failure(endpoint, exc.code, last_error, max(0, attempt - 1))
                if failure is not None:
                    return failure
                retryable = exc.code >= 500
            except URLError as exc:
                if _stop_requested(should_stop):
                    return cancelled_result()
                reason = getattr(exc, "reason", exc)
                last_error = f"Ollama unavailable: {reason}"
                if _uncertain_model_transport(endpoint, exc, response_received=response_received):
                    return _unknown_model_result(last_error, max(0, attempt - 1))
                if isinstance(reason, (socket.timeout, TimeoutError)):
                    break
                retryable = True
            except (socket.timeout, TimeoutError) as exc:
                if _stop_requested(should_stop):
                    return cancelled_result()
                last_error = f"Ollama request timed out: {exc}"
                timeout_phase = exc.phase if isinstance(exc, _TransportPhaseTimeout) else None
                if _uncertain_model_transport(endpoint, exc, response_received=response_received):
                    return {**_unknown_model_result(last_error, max(0, attempt - 1)), "timed_out": True,
                            **({"timeout_phase": timeout_phase} if timeout_phase else {})}
                break
            except Exception as exc:
                if _stop_requested(should_stop):
                    return cancelled_result()
                last_error = f"{type(exc).__name__}: {exc}"
                if _uncertain_model_transport(endpoint, exc, response_received=response_received):
                    return _unknown_model_result(last_error, max(0, attempt - 1))
                if "timeout" in str(exc).lower() or "timed out" in str(exc).lower():
                    break
                retryable = True

            if not retryable or attempt >= attempts:
                break
            pause_until = min(request_deadline, time.monotonic() + retry_delay)
            while time.monotonic() < pause_until:
                if _stop_requested(should_stop):
                    return {"success": False, "preempted": True, "error": "request cancelled while retrying Ollama request", "_lah_retry_count": attempt, "_lah_provider": "ollama"}
                time.sleep(min(0.05, max(0.0, pause_until - time.monotonic())))

        if _stop_requested(should_stop):
            return {"success": False, "preempted": True, "error": "request cancelled during Ollama request", "_lah_retry_count": max(0, attempts_used - 1), "_lah_provider": "ollama"}
        return {"error": last_error, "_lah_retry_count": max(0, attempts_used - 1),
                "timed_out": bool(timeout_phase) or time.monotonic() >= request_deadline, "_lah_provider": "ollama",
                **({"timeout_phase": timeout_phase} if timeout_phase else {}),
                **({"operation_not_started": True} if not response_received else {})}

    def request_stream(
        self, endpoint: str, payload: dict[str, Any] | None, on_chunk: Any,
        timeout: float | None = None, *, on_thinking: Any | None = None,
        should_stop: Any | None = None, deadline: float | None = None,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None, single_attempt: bool = False, force_ollama: bool = False,
    ) -> dict[str, Any]:
        flags: _StreamFlags = {}
        if force_ollama:
            flags["force_ollama"] = True
        if single_attempt or force_ollama:
            flags["single_attempt"] = True
        return self._request_stream_tracked(endpoint, payload, on_chunk, timeout,
                                            on_thinking=on_thinking, should_stop=should_stop, deadline=deadline,
                                            on_request_attempt=on_request_attempt, task_strategy=task_strategy, **flags)

    def _recheck_expected_model_digest(
        self, endpoint: str, payload: dict[str, Any] | None, *, provider: str | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        if endpoint not in {"/api/chat", "/api/generate"} or not isinstance(payload, dict) or "expected_model_digest" not in payload:
            return payload, None
        expected_raw = payload.get("expected_model_digest")
        expected = expected_raw.removeprefix("sha256:").lower() if isinstance(expected_raw, str) else ""
        if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
            return None, {
                "success": False, "error_code": "model_identity_invalid",
                "status_code": 400,
                "error": "expected_model_digest must be a SHA-256 digest",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        model = payload.get("model")
        if not isinstance(model, str) or not model.strip():
            return None, {
                "success": False, "error_code": "model_identity_unknown",
                "status_code": 503,
                "error": "a model name is required to verify the requested digest",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        try:
            if provider and provider.startswith("llama.cpp"):
                managed = getattr(self, "llama_cpp_managed", None)
                listing = getattr(managed, "lazy_model_listing", None)
                rows = listing() if provider == "llama.cpp-cuda" and callable(listing) else []
                selected = next((row for row in rows if isinstance(row, dict)
                                 and row.get("name") == model and row.get("backend") == provider
                                 and row.get("installed") is True), {})
                actual_raw = selected.get("digest")
                if actual_raw is None and provider == "llama.cpp-cuda":
                    preset_digest = getattr(managed, "verified_preset_model_digest", None)
                    actual_raw = preset_digest(model) if callable(preset_digest) else None
                if actual_raw is None:
                    identity = self.execution_identity(model, provider=provider)
                    actual_raw = identity.get("model_digest") if identity else None
            else:
                actual_raw = self.model_digest(model, force_refresh=True, **(
                    {"native_ollama": True} if provider == "ollama" else {}
                ))
        except Exception:
            actual_raw = None
        actual = actual_raw.removeprefix("sha256:").lower() if isinstance(actual_raw, str) else ""
        if re.fullmatch(r"[0-9a-f]{64}", actual) is None:
            return None, {
                "success": False, "error_code": "model_identity_unknown",
                "status_code": 503,
                "error": "the selected provider cannot verify the current model digest",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        if actual != expected:
            return None, {
                "success": False, "error_code": "model_identity_changed",
                "status_code": 409,
                "error": "the selected model digest changed before dispatch",
                "expected_model_digest": expected, "actual_model_digest": actual,
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        return ({key: value for key, value in payload.items() if key != "expected_model_digest"}, None)

    def _matching_ollama_residents(self, rows: Any, model: str, context: int, *,
                                   require_digest: bool = False) -> list[dict[str, Any]]:
        """Match resident aliases using fresh artifact and exact context evidence."""
        if not isinstance(rows, list) or not rows or type(context) is not int or context <= 0:
            return []
        try:
            raw = self.model_digest(model, force_refresh=True, single_attempt=True, native_ollama=True)
        except Exception:
            if require_digest:
                raise ModelPreparationNotStarted("requested Ollama digest is unavailable")
            return []
        digest = raw.removeprefix("sha256:").lower() if isinstance(raw, str) else ""
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            if require_digest:
                raise ModelPreparationNotStarted("requested Ollama digest is unavailable")
            return []
        matches = []
        for row in rows:
            if not isinstance(row, dict) or row.get("backend") != "ollama":
                continue
            name, raw_digest = row.get("name"), row.get("digest")
            resident = raw_digest.removeprefix("sha256:").lower() if isinstance(raw_digest, str) else ""
            if require_digest and (not isinstance(name, str) or not name.strip()
                                   or not re.fullmatch(r"[0-9a-f]{64}", resident)
                                   or type(row.get("context_length")) is not int or row["context_length"] <= 0):
                raise ModelPreparationNotStarted("resident Ollama identity is unavailable")
            if (isinstance(name, str) and name.strip() and resident == digest
                    and type(row.get("context_length")) is int and row["context_length"] == context):
                matches.append(row)
        return matches

    def _has_verified_ollama_resident(self, rows: Any, model: str, context: int) -> bool:
        return bool(self._matching_ollama_residents(rows, model, context))

    def _stale_loaded_alias_error(
        self, model: str, *, deadline: float, should_stop: Any | None = None,
        exact_unload: tuple[str, str] | None = None,
    ) -> dict[str, Any] | None:
        """Reject a known stale worker before a name-based Ollama dispatch."""
        inventory_reader = getattr(self, "loaded_model_inventory", None)
        digest_reader = getattr(self, "model_digest", None)
        if not callable(inventory_reader) or not callable(digest_reader):
            return {
                "success": False, "error_code": "model_identity_unknown", "status_code": 503,
                "error": "resident model identity cannot be verified before dispatch",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        try:
            snapshot = inventory_reader(
                should_stop=should_stop, deadline=deadline, force_refresh=True,
                include_llama=False, include_basalt=False, single_attempt=True,
            )
        except Exception:
            snapshot = None
        if _stop_requested(should_stop):
            return {
                "success": False, "preempted": True,
                "error": "request cancelled during resident identity check",
                "request_not_sent": True, "operation_not_started": True,
            }
        if time.monotonic() >= deadline:
            return {
                "success": False, "timed_out": True,
                "error": "resident identity check exceeded request deadline",
                "request_not_sent": True, "operation_not_started": True,
            }
        rows = snapshot.get("models") if isinstance(snapshot, dict) else None
        if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                or not isinstance(rows, list)):
            return {
                "success": False, "error_code": "model_identity_unknown", "status_code": 503,
                "error": "resident model inventory cannot be verified before dispatch",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        target = ollama_model_identity(model)
        if exact_unload is not None:
            # This receipt is internal to unload_inventory_model. A stale
            # installed alias must not prevent release of the exact old worker;
            # nor may the name now target a replacement or another endpoint.
            endpoint, digest = exact_unload
            matches = [row for row in rows if isinstance(row, dict)
                       and isinstance(row.get("name"), str)
                       and ollama_model_identity(row["name"]) == target]
            if (endpoint == self.base_url.rstrip("/")
                    and isinstance(digest, str)
                    and re.fullmatch(r"[0-9a-f]{64}", digest.removeprefix("sha256:").lower())
                    and len(matches) == 1 and matches[0].get("backend") == "ollama"
                    and matches[0].get("endpoint_id") == endpoint
                    and matches[0].get("endpoint_url", endpoint) == endpoint
                    and matches[0].get("digest") == digest):
                return None
            return {
                "success": False, "error_code": "model_identity_changed", "status_code": 409,
                "error": "the resident model identity changed before unload",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        resident_digests: list[str] = []
        resident_identity_unknown = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("name", row.get("model"))
            if not isinstance(name, str) or ollama_model_identity(name) != target:
                continue
            row_digest = row.get("digest", row.get("model_digest"))
            if isinstance(row_digest, str):
                normalized = row_digest.removeprefix("sha256:").lower()
                if re.fullmatch(r"[0-9a-f]{64}", normalized):
                    resident_digests.append(normalized)
                    continue
            resident_identity_unknown = True
        if not resident_digests and not resident_identity_unknown:
            return None
        if resident_identity_unknown:
            return {
                "success": False,
                "error_code": "model_identity_unknown",
                "status_code": 503,
                "error": "the resident model identity cannot be verified before dispatch",
                "request_not_sent": True,
                "operation_not_started": True,
                "terminal": True,
                "retryable": False,
            }
        try:
            installed_raw = digest_reader(model, force_refresh=True, single_attempt=True, native_ollama=True)
        except Exception:
            installed_raw = None
        installed = installed_raw.removeprefix("sha256:").lower() if isinstance(installed_raw, str) else ""
        if re.fullmatch(r"[0-9a-f]{64}", installed) is None:
            return {
                "success": False,
                "error_code": "model_identity_unknown",
                "status_code": 503,
                "error": "the installed model identity cannot be verified before dispatch",
                "request_not_sent": True,
                "operation_not_started": True,
                "terminal": True,
                "retryable": False,
            }
        stale = next((digest for digest in resident_digests if digest != installed), None)
        if stale is None:
            return None
        return {
            "success": False,
            "error_code": "model_identity_changed",
            "status_code": 409,
            "error": "the loaded model digest does not match the currently installed model",
            "expected_model_digest": installed,
            "actual_model_digest": stale,
            "request_not_sent": True,
            "operation_not_started": True,
            "terminal": True,
            "retryable": False,
        }

    def _reserve_mixed_cuda_endpoint(self) -> socket.socket | None:
        managed = self.llama_cpp_managed
        guard: socket.socket | None = None
        try:
            if managed._managed_pid_alive() or managed.pid_path.exists():
                return None
            port, _ = managed._port_and_url()
            guard = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if os.name == "nt":
                guard.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            guard.bind(("127.0.0.1", port))
            guard.listen(1)
            if managed._managed_pid_alive() or managed.pid_path.exists():
                return None
            reserved = guard
            guard = None
            return reserved
        except (OSError, ValueError, TypeError):
            return None
        finally:
            if guard is not None:
                guard.close()

    def _release_mixed_fallback_guard(self, model: str) -> None:
        with self._mixed_provider_lock:
            if self._mixed_fallback_model == model and self._mixed_fallback_guard is not None:
                self._mixed_fallback_guard.close()
                self._mixed_fallback_guard = None
                self._mixed_fallback_model = None
                self._mixed_fallback_admitted = False

    def _confirm_mixed_fallback_unloaded(self, model: str, *, should_stop: Any | None, deadline: float | None) -> bool:
        limit = min(time.monotonic() + self.timeout, float(deadline)) if deadline is not None else time.monotonic() + self.timeout
        acquired = False
        try:
            while not acquired:
                if _stop_requested(should_stop):
                    return False
                remaining = limit - time.monotonic()
                if remaining <= 0:
                    return False
                acquired = self._mixed_provider_lock.acquire(timeout=min(0.1, remaining))
            if self._mixed_fallback_model != model or self._mixed_fallback_guard is None:
                return True
            snapshot = self.loaded_model_inventory(should_stop=should_stop, deadline=limit, force_refresh=True, include_llama=False)
            if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                    or not isinstance(snapshot.get("models"), list)
                    or any(not isinstance(row, dict) or row.get("name") == model for row in snapshot["models"])):
                return False
            if not self._mixed_fallback_preparing:
                self._release_mixed_fallback_guard(model)
            return True
        except Exception:
            return False
        finally:
            if acquired:
                self._mixed_provider_lock.release()

    def _excluded_native_request(self, endpoint: str, payload: dict[str, Any] | None, *,
                                 force_ollama: bool, exact_unload: tuple[str, str] | None) -> dict[str, Any] | None:
        if (endpoint not in {"/api/generate", "/api/chat"} or not isinstance(payload, dict)
                or not mapped_native_model_excluded(getattr(self, "config", {}).get("llama_cpp"), payload.get("model"))):
            return None
        if force_ollama:
            # Keep the existing, independently verified exact inventory unload
            # path. This exception is not authority to load or generate.
            from .model_retirement import is_model_unload
            if exact_unload is not None and is_model_unload(endpoint, payload):
                return None
            from .execution_admission import explicit_ollama_qualification_matches
            if explicit_ollama_qualification_matches(endpoint, payload):
                return None
        return managed_model_scope_rejection()

    def _request_stream_tracked(
        self, endpoint: str, payload: dict[str, Any] | None, on_chunk: Any,
        timeout: float | None = None, *, on_thinking: Any | None = None,
        should_stop: Any | None = None, deadline: float | None = None,
        single_attempt: bool = False,
        force_ollama: bool = False,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None,
        exact_unload: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        from .model_retirement import retired_inference_response
        if rejection := retired_inference_response(endpoint, payload):
            return rejection
        started = time.monotonic()
        parent_deadline = current_deadline()
        if parent_deadline is not None:
            deadline = min(deadline, parent_deadline.deadline) if deadline is not None else parent_deadline.deadline
        if timeout is not None:
            deadline = min(deadline, started + max(0.0, float(timeout))) if deadline is not None else started + max(0.0, float(timeout))
        elif getattr(self, "timeout", None) is not None:
            deadline = min(deadline, started + self.timeout) if deadline is not None else started + self.timeout
        if deadline is not None and time.monotonic() >= deadline:
            return {"error": "Ollama request deadline expired", "timed_out": True,
                    "operation_not_started": True, "request_not_sent": True}
        if _stop_requested(should_stop):
            return {"success": False, "preempted": True, "operation_not_started": True, "request_not_sent": True}
        emitted = False
        # A mixed route may fall back to a different provider. Keep its
        # expected digest until the actual transport is selected.
        config = getattr(self, "config", {})
        llama_cfg = config.get("llama_cpp", {}) if isinstance(config, dict) else {}
        mixed = isinstance(llama_cfg, dict) and (
            llama_cfg.get("managed_with_ollama") is True
            or (llama_cfg.get("lazy_load_models") is True
                and llama_cfg.get("managed_with_ollama") is not True
                and llama_cfg.get("fallback_to_ollama") is False
                and config.get("ollama", {}).get("enabled") is True)
        )
        basalt = getattr(self, "basalt", None)
        model = payload.get("model", "") if isinstance(payload, dict) else ""
        basalt_selected = not force_ollama and basalt is not None and basalt.supports(str(model))
        magnitude = getattr(self, "magnitude", None)
        magnitude_selected = magnitude is not None and magnitude.supports(str(model))
        if magnitude_selected and not force_ollama and isinstance(model, str):
            from .magnitude_provider import current_magnitude_job_binding
            from .magnitude_transport import predispatch_rejection
            binding = current_magnitude_job_binding()
            if binding is None or (magnitude is binding[0] and model == binding[1].route.model):
                if rejection := predispatch_rejection(self, model, endpoint, payload):
                    return rejection
        if not basalt_selected and not magnitude_selected:
            rejection = OllamaRuntime._excluded_native_request(self, endpoint, payload, force_ollama=force_ollama,
                                                                    exact_unload=exact_unload)
            if rejection is not None:
                return rejection
        if not mixed or force_ollama or basalt_selected or magnitude_selected:
            native = not magnitude_selected and (force_ollama or (isinstance(config, dict)
                and config.get("ollama", {}).get("enabled") is True and not basalt_selected))
            with (deadline_scope(MonotonicDeadline.from_deadline(deadline)) if deadline is not None else nullcontext()):
                payload, identity_error = self._recheck_expected_model_digest(
                    endpoint, payload, **({"provider": "ollama"} if native and isinstance(payload, dict)
                                           and "expected_model_digest" in payload else {})
                )
            if identity_error is not None:
                return identity_error
        if deadline is not None and time.monotonic() >= deadline:
            return {"error": "Ollama request deadline expired", "timed_out": True,
                    "operation_not_started": True, "request_not_sent": True}

        def track_output(callback: object) -> Callable[[str], None] | None:
            if not callable(callback):
                return None

            def forward(text: str) -> None:
                nonlocal emitted
                emitted = emitted or bool(text)
                callback(text)

            return forward

        chunk_callback = track_output(on_chunk)
        thinking_callback = track_output(on_thinking)

        def reserve_cuda_endpoint() -> bool:
            model = payload.get("model") if isinstance(payload, dict) else None
            # Only model preparation may reserve this port: it performs fresh
            # residency checks and VRAM admission before Ollama can load a runner.
            return bool(getattr(self, "_mixed_fallback_model", None) == model
                        and getattr(self, "_mixed_fallback_guard", None) is not None
                        and getattr(self, "_mixed_fallback_admitted", False))

        config = getattr(self, "config", None)
        llama_settings = config.get("llama_cpp") if isinstance(config, dict) else None
        llama_cfg = llama_settings if isinstance(llama_settings, dict) else {}
        mixed_provider_lock = getattr(self, "_mixed_provider_lock", None)
        mixed_lock = (mixed_provider_lock if managed_cuda_admission(llama_cfg) or magnitude is not None else None)
        acquired = False
        try:
            if mixed_lock is not None:
                default_timeout = getattr(self, "timeout", 300.0)
                limit = time.monotonic() + max(0.05, float(timeout if timeout is not None else default_timeout))
                if deadline is not None:
                    limit = min(limit, float(deadline))
                while not acquired:
                    if _stop_requested(should_stop):
                        return {"success": False, "preempted": True, "error": "request cancelled during provider admission"}
                    remaining = limit - time.monotonic()
                    if remaining <= 0:
                        return {"error": "provider admission timed out", "timed_out": True}
                    acquired = mixed_lock.acquire(timeout=min(0.1, remaining))
                deadline = limit
            result = self._request_stream_impl(endpoint, payload, chunk_callback, timeout,
                                               on_thinking=thinking_callback, should_stop=should_stop, deadline=deadline,
                                               single_attempt=single_attempt, force_ollama=force_ollama,
                                               fallback_guard=reserve_cuda_endpoint,
                                               on_request_attempt=on_request_attempt,
                                               task_strategy=task_strategy,
                                               **({"exact_unload": exact_unload} if exact_unload is not None else {}))
            if (mixed_lock is not None and llama_cfg.get("managed_with_ollama") is True and not force_ollama and isinstance(payload, dict)
                    and payload.get("model") in managed_model_names(llama_cfg)
                    and isinstance(result, dict) and "error" not in result and "_lah_provider" not in result):
                result = {**result, "_lah_provider": "ollama", "fallback_used": True}
        except Exception as exc:
            return {"success": False, "error": f"{type(exc).__name__}: {exc}",
                    "_lah_partial_response": emitted, "terminal": True, "retryable": False}
        finally:
            if acquired and mixed_lock is not None:
                mixed_lock.release()
        if emitted and "error" in result:
            return {**result, "_lah_partial_response": True}
        return result

    def _request_stream_impl(
        self,
        endpoint: str,
        payload: dict[str, Any] | None,
        on_chunk: Any,
        timeout: float | None = None,
        *,
        on_thinking: Any | None = None,
        should_stop: Any | None = None,
        deadline: float | None = None,
        single_attempt: bool = False,
        force_ollama: bool = False,
        fallback_guard: Any | None = None,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None,
        exact_unload: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        if exact_unload is not None:
            from .model_retirement import is_model_unload
            if not force_ollama or not is_model_unload(endpoint, payload):
                return {"success": False, "error": "Invalid exact resident unload request",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False}
            # Never repeat a name-based mutation after an uncertain dispatch.
            single_attempt = True
        started = time.monotonic()
        timeout_budget = max(0.0, float(timeout if timeout is not None else self.timeout))
        parent_deadline = current_deadline()
        if parent_deadline is not None:
            deadline = min(deadline, parent_deadline.deadline) if deadline is not None else parent_deadline.deadline
        request_deadline = started + timeout_budget
        if deadline is not None:
            request_deadline = min(request_deadline, float(deadline))
        total_timeout = max(0.0, request_deadline - started)
        remaining = request_deadline - time.monotonic()
        if remaining <= 0:
            return {"error": "Ollama request deadline expired", "timed_out": True, "_lah_provider": "ollama"}
        if _stop_requested(should_stop):
            return {"success": False, "preempted": True, "error": "request cancelled before start", "_lah_provider": "ollama"}
        def verify_dispatch(provider: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
            # Resolve the expected digest only after selecting the transport.
            # Keep the original payload for any separately verified fallback.
            if not isinstance(payload, dict) or "expected_model_digest" not in payload:
                return payload, None
            with deadline_scope(MonotonicDeadline.from_deadline(request_deadline)):
                clean, error = self._recheck_expected_model_digest(endpoint, payload, provider=provider)
            if time.monotonic() >= request_deadline:
                return None, {"error": "request deadline expired", "timed_out": True,
                              "request_not_sent": True, "operation_not_started": True}
            return clean, error

        llama_router: LlamaCppRouter | None = getattr(self, "llama_cpp", None)
        from .llama_cpp import current_managed_vision_proof
        vision = current_managed_vision_proof()
        if vision is not None and (force_ollama or not isinstance(payload, dict) or payload.get("model") != vision["model"]
                or getattr(llama_router, "managed_runtime", None) is not vision["runtime"] or not vision["verify"]()):
            return {"error": "Managed vision route changed before dispatch", "error_code": "managed_vision_not_resident",
                    "request_not_sent": True, "operation_not_started": True, "retryable": False, "terminal": True}
        required_device = required_inference_device()
        if required_device is not None:
            route_resolver = getattr(self, "cpu_route_device_for_model", None)
            route_model = str(payload.get("model", "")) if isinstance(payload, dict) else ""
            if (required_device != "none" or force_ollama or not callable(route_resolver)
                    or route_resolver(route_model) != required_device):
                return {
                    "success": False,
                    "error": "admitted CPU inference route is no longer enforced",
                    "error_code": "inference_route_changed",
                    "request_not_sent": True,
                    "terminal": True,
                    "retryable": False,
                    "_lah_provider": "llama.cpp-cpu",
                }
        basalt: BasaltProviderRouter | None = getattr(self, "basalt", None)
        from .basalt_routes import is_basalt_model_id
        model = payload.get("model") if isinstance(payload, dict) else None
        magnitude = getattr(self, "magnitude", None)
        from .magnitude_provider import current_magnitude_job_binding
        magnitude_job = current_magnitude_job_binding()
        if magnitude_job is not None and endpoint in {"/api/generate", "/api/chat"} and (
                force_ollama or magnitude is not magnitude_job[0] or model != magnitude_job[1].route.model):
            return {"success": False, "error": "Magnitude scheduler owner changed before dispatch",
                    "error_code": "magnitude_job_owner_changed", "request_not_sent": True,
                    "operation_not_started": True, "terminal": True, "retryable": False,
                    "_lah_provider": "magnitude"}
        # A separately verified internal inventory unload is not generation
        # fallback. It must remain able to release a same-name stale Ollama
        # worker before the explicit native route can be prepared.
        if (magnitude is not None and magnitude.supports(model)
                and not (force_ollama and exact_unload is not None)):
            if force_ollama:
                return {"success": False, "error": "Magnitude route cannot fall back to Ollama",
                        "request_not_sent": True, "operation_not_started": True, "terminal": True, "retryable": False,
                        "_lah_provider": "magnitude"}
            payload, identity_error = verify_dispatch("magnitude")
            if identity_error is not None:
                return identity_error
            from .work_contracts import claim_work_model_first_attempt
            rejection = admit_transport(self, endpoint, payload or {}, provider="magnitude", device_kind="gpu")
            if rejection is not None:
                return rejection
            if claim_work_model_first_attempt() is False:
                return {"success": False, "error": "work model-call budget exhausted", "terminal": True, "retryable": False,
                        "_lah_provider": "magnitude"}
            magnitude_dispatches: list[float] = []
            result = magnitude.request(endpoint, payload or {}, deadline=request_deadline, should_stop=should_stop,
                                       on_chunk=on_chunk, on_thinking=on_thinking, on_dispatch=magnitude_dispatches.append)
            LlamaCppRouter._report_request_attempts(on_request_attempt, magnitude_dispatches, result)
            return {**result, "_lah_provider": "magnitude"}
        if is_basalt_model_id(model) and (
            force_ollama or basalt is None or not isinstance(model, str) or not basalt.supports(model)
        ):
            return {"success": False, "error": "Selected Basalt native route is unavailable",
                    "error_code": "basalt_route_unavailable", "request_not_sent": True,
                    "operation_not_started": True, "terminal": True, "retryable": False,
                    "_lah_provider": "basalt-cuda"}
        from .basalt_profiles import experimental_mini
        if (isinstance(payload, dict) and experimental_mini(str(payload.get("model", "")))
                and (force_ollama or basalt is None or not basalt.supports(str(payload["model"])))):
            return {"error": "Experimental MiniCPM native route unavailable", "request_not_sent": True,
                    "retryable": False, "_lah_provider": "basalt-cuda"}
        if (not force_ollama and isinstance(payload, dict) and basalt is not None
                and basalt.supports(str(payload.get("model", "")))):
            payload, identity_error = verify_dispatch("basalt-cuda")
            if identity_error is not None:
                return identity_error
            assert payload is not None
            from .basalt_transport import PROVIDER
            from .work_contracts import claim_work_model_first_attempt
            rejection = admit_transport(self, endpoint, payload, provider=PROVIDER, device_kind="gpu")
            if rejection is not None:
                return rejection
            if claim_work_model_first_attempt() is False:
                return {"error": "work model-call budget exhausted", "terminal": True,
                        "retryable": False, "_lah_provider": PROVIDER}
            dispatches: list[float] = []
            effort = payload.get("reasoning_effort")
            if effort is None and payload.get("think") is True and not experimental_mini(str(payload["model"])):
                profile = self.model_policy.profile(str(payload["model"]), task_strategy=task_strategy)
                effort = profile.reasoning_effort
            result = basalt.request_stream(endpoint, payload, deadline=request_deadline,
                should_stop=should_stop, on_chunk=on_chunk, on_thinking=on_thinking,
                on_dispatch=dispatches.append, effort=effort)
            LlamaCppRouter._report_request_attempts(on_request_attempt, dispatches, result)
            return result
        rejection = OllamaRuntime._excluded_native_request(self, endpoint, payload, force_ollama=force_ollama,
                                                            exact_unload=exact_unload)
        if rejection is not None:
            return rejection
        llama_selected = not force_ollama and not bool(self.config.get("ollama", {}).get("enabled", False))
        llama_config = self.config.get("llama_cpp", {})
        lazy_selected = llama_selected and isinstance(llama_config, dict) and llama_config.get("lazy_load_models") is True
        if (force_ollama and isinstance(llama_config, dict) and llama_config.get("lazy_load_models") is True
                and isinstance(payload, dict) and payload.get("model") in managed_model_names(llama_config)):
            return {"error": "Ollama fallback is disabled for this managed native CUDA model", "operation_not_started": True,
                    "_lah_provider": "llama.cpp-cuda"}
        independent_lazy_route = (
            not force_ollama and isinstance(llama_config, dict)
            and llama_config.get("lazy_load_models") is True
            and llama_config.get("managed_with_ollama") is not True
            and llama_config.get("fallback_to_ollama") is False
            and self.config.get("ollama", {}).get("enabled") is True
        )
        mixed_selected = (
            not force_ollama and isinstance(llama_config, dict)
            and (lazy_selected or independent_lazy_route
                 or (not llama_selected and llama_config.get("managed_with_ollama") is True))
            and llama_config.get("mode") == "on" and llama_config.get("backend") == "cuda"
            and isinstance(payload, dict) and payload.get("model") in managed_model_names(llama_config)
        )
        llama_emitted = False

        def llama_chunk(value: Any) -> None:
            nonlocal llama_emitted
            llama_emitted = llama_emitted or bool(value)
            if callable(on_chunk):
                on_chunk(value)

        def llama_thinking(value: Any) -> None:
            nonlocal llama_emitted
            llama_emitted = llama_emitted or bool(value)
            if callable(on_thinking):
                on_thinking(value)

        mixed_ready = False
        if mixed_selected and payload is not None:
            try:
                snapshot = self.loaded_model_inventory(should_stop=should_stop, deadline=request_deadline, force_refresh=True)
            except Exception:
                snapshot = None
            if isinstance(snapshot, dict) and snapshot.get("complete") is True and isinstance(snapshot.get("models"), list):
                selected_model = payload.get("model")
                configured = llama_config.get("models", {}).get(selected_model, {})
                configured_url = str(configured.get("url", "")).rstrip("/") if isinstance(configured, dict) else ""
                rows = snapshot["models"]

                def expected(row: object) -> bool:
                    return (isinstance(row, dict) and row.get("backend") == "llama.cpp-cuda"
                         and row.get("name") == selected_model
                         and str(row.get("endpoint_url", "")).rstrip("/") == configured_url
                         and row.get("status") == "loaded"
                         and (vision is None or (row.get("model") == vision["model"]
                                                and row.get("served_model") == vision["alias"])))
                if any(not expected(row) for row in rows) and not all(isinstance(row, dict) and row.get("backend") == "ollama" for row in rows):
                    # Inventory rejected this request before provider dispatch.
                    # No inference is running that could require an uncertainty fence.
                    return {"error": "mixed-provider model residency is not exclusive",
                            "error_code": "model_residency_conflict", "_lah_provider": "llama.cpp",
                            "operation_not_started": True, "request_not_sent": True,
                            "outcome_unknown": False, "retryable": True, "status_code": 503}
                mixed_ready = len(rows) == 1 and expected(rows[0])
        if lazy_selected and not mixed_ready:
            return {"error": "Managed CUDA model residency is not verified; prepare the selected model first",
                    "error_code": "model_preparation_required", "operation_not_started": True, "_lah_provider": "llama.cpp-cuda"}
        if (llama_selected or mixed_ready) and llama_router is not None:
            backend = str(llama_config.get("backend", ""))
            provider_name = "llama.cpp-cuda" if backend == "cuda" else "llama.cpp-vulkan" if backend == "vulkan" else "llama.cpp-sycl" if backend == "sycl" else "llama.cpp-cpu" if backend == "cpu" else "llama.cpp"
            from .execution_admission import qualification_transport_active
            if installed_policy(self.config) and qualification_transport_active():
                from .backend_execution_identity import observe_llama_cpp_identity
                observed = observe_llama_cpp_identity(self, str((payload or {}).get("model", "")),
                    payload=payload, deadline=request_deadline, should_stop=should_stop)
                if observed is not None:
                    provider_name = str(observed["provider"])
            rejection = admit_transport(self, endpoint, payload or {}, provider=provider_name,
                                        device_kind="cpu" if provider_name == "llama.cpp-cpu" else "")
            if rejection is not None:
                return rejection
        llama_dispatch = bool((llama_selected or mixed_ready) and llama_router is not None)
        if vision is not None and not llama_dispatch:
            return {"error": "Managed vision route unavailable", "error_code": "managed_vision_not_resident",
                    "request_not_sent": True, "operation_not_started": True, "retryable": False, "terminal": True}
        llama_payload = payload
        if llama_dispatch:
            llama_payload, identity_error = verify_dispatch(provider_name)
            if identity_error is not None:
                return identity_error
        llama_attempt_admitted: bool | None = None
        if llama_dispatch:
            from .work_contracts import claim_work_model_first_attempt

            llama_attempt_admitted = claim_work_model_first_attempt()
            if llama_attempt_admitted is False:
                return {"error": "work model-call budget exhausted", "error_code": "work_model_call_budget_exhausted",
                        "terminal": True, "retryable": False, "_lah_provider": "llama.cpp"}
        llama_result = llama_router.request_stream(
            endpoint, llama_payload, llama_chunk if callable(on_chunk) else None, timeout=remaining,
            on_thinking=llama_thinking if callable(on_thinking) else None,
            should_stop=should_stop, deadline=request_deadline,
            work_attempt_admitted=llama_attempt_admitted is True,
            **({"on_request_attempt": on_request_attempt} if callable(on_request_attempt) else {}),
        ) if llama_dispatch and llama_router is not None else None
        if vision is not None:
            return llama_result if isinstance(llama_result, dict) else {"error": "Managed vision route unavailable", "terminal": True, "retryable": False}
        if not (isinstance(llama_result, dict) and (llama_result.get("preempted") or llama_result.get("timed_out"))):
            provider = "llama.cpp" if llama_selected else "ollama"
            if _stop_requested(should_stop):
                return {"success": False, "preempted": True, "error": "request cancelled before backend fallback", "_lah_provider": provider}
            if time.monotonic() >= request_deadline:
                return {"error": "request deadline expired before backend fallback", "timed_out": True, "_lah_provider": provider}
        if llama_result is not None:
            if "_lah_backend_unavailable" not in llama_result:
                if installed_policy(self.config):
                    llama_result["_lah_provider"] = provider_name
                elif llama_cpp_managed_selected(self.config) or mixed_selected:
                    device = str(self.llama_cpp_managed.status().get("mode", ""))
                    llama_result["_lah_provider"] = "llama.cpp-cuda" if device.startswith("CUDA") else "llama.cpp-vulkan" if device.startswith("Vulkan") else "llama.cpp-cpu" if device == "none" else "llama.cpp-sycl" if device else "llama.cpp"
                return llama_result
            backend_fallback = str(llama_result.get("_lah_backend_unavailable", "SYCL unavailable"))
            if mixed_selected and (llama_emitted or llama_result.get("_lah_partial_response")):
                return {**llama_result, "error": llama_result.get("error", backend_fallback), "_lah_partial_response": True}
            if mixed_selected and any(llama_result.get(key) for key in ("timed_out", "preempted", "cancelled", "outcome_unknown")):
                return llama_result
            if mixed_selected and llama_config.get("fallback_to_ollama") is not True:
                return {"error": f"llama.cpp unavailable: {backend_fallback}", "_lah_provider": "llama.cpp"}
            if llama_selected:
                if _stop_requested(should_stop):
                    return {"success": False, "preempted": True, "error": "request cancelled while llama.cpp was unavailable", "_lah_provider": "llama.cpp"}
                if time.monotonic() >= request_deadline:
                    return {"error": "request deadline expired while llama.cpp was unavailable", "timed_out": True, "_lah_provider": "llama.cpp"}
                return {"error": f"llama.cpp unavailable: {backend_fallback}", "_lah_provider": "llama.cpp"}
        else:
            backend_fallback = ""
            if mixed_selected and llama_config.get("fallback_to_ollama") is not True:
                return {"error": "Selected llama.cpp route is unavailable for this model", "_lah_provider": "llama.cpp"}
            if llama_selected:
                if _stop_requested(should_stop):
                    return {"success": False, "preempted": True, "error": "request cancelled while llama.cpp route was unavailable", "_lah_provider": "llama.cpp"}
                if time.monotonic() >= request_deadline:
                    return {"error": "request deadline expired while llama.cpp route was unavailable", "timed_out": True, "_lah_provider": "llama.cpp"}
                return {"error": "Selected llama.cpp route is unavailable for this model", "_lah_provider": "llama.cpp"}
        if _stop_requested(should_stop):
            return {"success": False, "preempted": True, "error": "request cancelled before Ollama backend", "_lah_provider": "ollama"}
        if time.monotonic() >= request_deadline:
            return {"error": "request deadline expired before Ollama backend", "timed_out": True, "_lah_provider": "ollama"}
        if mixed_selected and payload is not None:
            if not callable(fallback_guard) or not fallback_guard():
                return {"error": "CUDA endpoint state is not safely reserved; Ollama fallback blocked", "_lah_provider": "llama.cpp"}
            try:
                ollama_snapshot = self.loaded_model_inventory(should_stop=should_stop, deadline=request_deadline,
                                                              force_refresh=True, include_llama=False)
            except Exception:
                ollama_snapshot = None
            rows = ollama_snapshot.get("models") if isinstance(ollama_snapshot, dict) else None
            strategy_options: _ProfileStrategy = {"task_strategy": task_strategy} if task_strategy is not None else {}
            expected_context = self.model_policy.profile(
                str(payload["model"]), resource_device=resource_device_for_model(self, str(payload["model"])),
                **strategy_options,
            ).num_ctx
            options = payload.get("options")
            if isinstance(options, dict) and "num_ctx" in options:
                expected_context = options["num_ctx"]
            if (not isinstance(ollama_snapshot, dict) or ollama_snapshot.get("complete") is not True
                    or not self._has_verified_ollama_resident(rows, str(payload["model"]), expected_context)):
                return {"success": False, "error": "Ollama fallback digest or context is not verified; prepare the model again",
                        "error_code": "model_preparation_required", "operation_not_started": True, "_lah_provider": "ollama"}
        if llama_attempt_admitted is True:
            from .work_contracts import reserve_work_model_candidate_attempt

            if reserve_work_model_candidate_attempt() is False:
                return {"error": "work model-call budget exhausted", "error_code": "work_model_call_budget_exhausted",
                        "terminal": True, "retryable": False, "_lah_provider": "ollama"}
        if provider == "ollama" and endpoint in {"/api/chat", "/api/generate"}:
            payload, identity_error = verify_dispatch("ollama")
            if identity_error is not None:
                return identity_error
            model = payload.get("model") if isinstance(payload, dict) else None
            if isinstance(model, str) and model.strip():
                identity_error = self._stale_loaded_alias_error(
                    model, deadline=request_deadline, should_stop=should_stop,
                    **({"exact_unload": exact_unload} if exact_unload is not None else {}),
                )
                if identity_error is not None:
                    return {**identity_error, "_lah_provider": "ollama"}
        clean = dict(_normalise_keep_alive(payload) or {})
        clean["stream"] = clean.get("stream") is not False
        body = json_dumps(clean).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        attempts = 1 if single_attempt else max(1, int(self.config.get("ollama", {}).get("request_attempts", 2)))
        retry_delay = max(0.0, float(self.config.get("ollama", {}).get("retry_delay_seconds", 0.6)))
        deadline = request_deadline
        last_error = "unknown Ollama error"
        last_error_backend_completed = False
        response_received = False
        timed_out = False
        context_recovery: dict[str, Any] | None = None
        allowed_attempts = attempts
        generated: list[str] = []
        chat: list[str] = []
        thinking_parts: list[str] = []
        emitted_output = False
        for attempt in range(1, attempts + 2):
            if not _admit_nested_model_retry(attempt):
                return {"error": "work model-call budget exhausted", "error_code": "work_model_call_budget_exhausted",
                        "terminal": True, "retryable": False, "_lah_retry_count": attempt - 1,
                        "_lah_provider": provider}
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            generated = []
            chat = []
            thinking_parts = []
            tool_calls: list[Any] = []
            emitted_output = False
            stream_error = False
            transport_uncertain = False
            request_dispatch_started_at: list[float] = []
            request_attempt_error_type = "backend_attempt_failed"

            def cancelled_generation() -> dict[str, Any]:
                nonlocal request_attempt_error_type
                request_attempt_error_type = "cancelled"
                result: dict[str, Any] = {"success": False, "preempted": True,
                          "error": "request cancelled during generation", "_lah_provider": provider}
                if request_dispatch_started_at:
                    result.update(_unknown_model_result(result["error"], max(0, attempt - 1), provider=provider))
                else:
                    result["operation_not_started"] = True
                return result
            request_attempt_success = False
            last_error_backend_completed = False
            final: dict[str, Any] = {}
            watchdog = RepetitionWatchdog(max_repeat=3)
            rejection = admit_transport(self, endpoint, clean, provider="ollama",
                                        device_kind="cpu" if clean.get("options", {}).get("num_gpu") == 0 else "")
            if rejection is not None:
                return rejection
            retry_ticket = None
            active_budget = current_execution_budget()
            if active_budget is not None and (attempt > 1 or llama_result is not None):
                try:
                    retry_ticket = active_budget.reserve(
                        str(clean.get("model", "")), model_input_tokens(clean),
                        max(0, int(clean.get("options", {}).get("num_predict", 0))), retry=True,
                    )
                except BudgetExceededError as error:
                    return error.result()
            req = Request(f"{self.base_url}{endpoint}", data=body, headers=headers)
            try:
                if _stop_requested(should_stop):
                    return {"success": False, "preempted": True, "error": "request cancelled before Ollama request", "_lah_provider": "ollama"}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"error": f"Ollama request timed out after {total_timeout:g}s", "timed_out": True, "_lah_provider": "ollama"}
                import urllib.request
                from contextlib import contextmanager
                active_urlopen = urlopen if urlopen is not _ORIGINAL_URLOPEN else urllib.request.urlopen
                def mark_request_dispatch(*_args: Any) -> None:
                    request_dispatch_started_at.append(time.time())

                if active_urlopen is not _ORIGINAL_URLOPEN:
                    @contextmanager
                    def _custom_opener() -> Iterator[HTTPResponse]:
                        mark_request_dispatch()
                        resp = active_urlopen(req, timeout=remaining)
                        try:
                            yield resp
                        finally:
                            if hasattr(resp, "close"):
                                try:
                                    resp.close()
                                except Exception:
                                    pass
                    response_ctx = _custom_opener()
                else:
                    response_ctx = _open_interruptible_response(
                        req, deadline, should_stop, before_send=mark_request_dispatch,
                    )
                # The transport callback marks each HTTP request just before it is
                # sent (including redirects). Admission, connection setup,
                # cancellation and deadline failures do not create attempt rows.
                with response_ctx as response, _cancel_response_on_stop(response, should_stop, deadline):
                    response_received = True
                    response_lines = iter(response)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            last_error = f"Ollama request timed out after {total_timeout:g}s"
                            timed_out = True
                            break
                        if _stop_requested(should_stop):
                            return cancelled_generation()
                        _set_response_timeout(response, remaining)
                        try:
                            raw_line = next(response_lines)
                        except StopIteration:
                            break
                        except (socket.timeout, TimeoutError):
                            if _stop_requested(should_stop):
                                return cancelled_generation()
                            last_error = f"Ollama request timed out after {total_timeout:g}s"
                            timed_out = True
                            break
                        if time.monotonic() >= deadline:
                            last_error = f"Ollama request timed out after {total_timeout:g}s"
                            timed_out = True
                            break
                        if _stop_requested(should_stop):
                            return cancelled_generation()
                        if isinstance(raw_line, (bytes, bytearray)):
                            raw_text = raw_line.decode("utf-8", errors="replace").strip()
                        else:
                            raw_text = str(raw_line).strip()
                        if not raw_text:
                            continue
                        try:
                            chunk = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(chunk, dict):
                            continue
                        if chunk.get("error"):
                            last_error = str(chunk["error"])
                            stream_error = True
                            break
                        if watchdog.loop_detected:
                            # Drain within the original deadline without publishing
                            # more output, so a terminal backend response can prove
                            # GPU work has ended before the scheduler releases it.
                            if chunk.get("done") is True:
                                final.update(chunk)
                                break
                            continue
                        delta = chunk.get("response")
                        if delta is not None:
                            text = str(delta)
                            if text:
                                generated.append(text)
                                if on_chunk is not None:
                                    emitted_output = True
                                    try:
                                        on_chunk(text)
                                    except Exception as exc:
                                        logger.debug("on_chunk callback failed: %s", type(exc).__name__)
                                if watchdog.push(text):
                                    final["_lah_repetition_loop_detected"] = True
                                    if chunk.get("done") is True:
                                        final.update(chunk)
                                        break
                                    continue
                        message = chunk.get("message")
                        if isinstance(message, dict) and "tool_calls" in message:
                            calls = message["tool_calls"]
                            if not isinstance(calls, list):
                                return {"error": "invalid streamed tool_calls", "retryable": False}
                            tool_calls.extend(calls)
                        if isinstance(message, dict) and message.get("content") is not None:
                            text = str(message["content"])
                            if text:
                                chat.append(text)
                                if on_chunk is not None:
                                    emitted_output = True
                                    try:
                                        on_chunk(text)
                                    except Exception as exc:
                                        logger.debug("on_chunk callback failed: %s", type(exc).__name__)
                                if watchdog.push(text):
                                    final["_lah_repetition_loop_detected"] = True
                                    if chunk.get("done") is True:
                                        final.update(chunk)
                                        break
                                    continue
                        thinking_delta = chunk.get("thinking")
                        if thinking_delta is None and isinstance(message, dict):
                            thinking_delta = message.get("thinking")
                        if thinking_delta:
                            thinking_text = str(thinking_delta)
                            thinking_parts.append(thinking_text)
                            if on_thinking is not None:
                                emitted_output = True
                                try:
                                    on_thinking(thinking_text)
                                except Exception as exc:
                                    logger.debug("on_thinking callback failed: %s", type(exc).__name__)
                        final.update(chunk)
                        if chunk.get("done") is True:
                            break
                if timed_out:
                    request_attempt_error_type = "timeout"
                    return {
                        **_unknown_model_result(last_error, max(0, attempt - 1), provider=provider),
                        "timed_out": True,
                        **({"_lah_partial_response": True} if (emitted_output or generated or chat or thinking_parts) else {}),
                    }
                if watchdog.loop_detected:
                    request_attempt_error_type = "model_output_repetition"
                    result = {
                        "error": "model output repetition loop detected",
                        "_lah_repetition_loop_detected": True,
                        "_lah_retry_count": max(0, attempt - 1),
                        "model": str(clean.get("model", "")),
                    }
                    if final.get("done") is True and not stream_error:
                        result["_lah_backend_completed"] = True
                    return result
                if generated:
                    resp_text = "".join(generated)
                    if watchdog.loop_detected:
                        resp_text = watchdog.trim_trailing_loop(resp_text)
                    final["response"] = resp_text
                if chat:
                    message = dict(final.get("message") or {})
                    chat_text = "".join(chat)
                    if watchdog.loop_detected:
                        chat_text = watchdog.trim_trailing_loop(chat_text)
                    message["content"] = chat_text
                    final["message"] = message
                if tool_calls:
                    message = dict(final.get("message") or {})
                    message["tool_calls"] = tool_calls
                    final["message"] = message
                if thinking_parts:
                    final["thinking"] = "".join(thinking_parts)
                if final.get("done") is True and not final.get("error") and not stream_error:
                    request_attempt_success = final.get("done_reason") != "length"
                    if not request_attempt_success:
                        request_attempt_error_type = "model_output_truncated"
                    if retry_ticket is not None:
                        retry_ticket.complete(input_tokens=measured_usage(final, "prompt_eval_count"),
                                              output_tokens=measured_usage(final, "eval_count"), confirmed=True)
                    final["_lah_retry_count"] = max(0, attempt - 1)
                    final.setdefault("_lah_provider", provider)
                    if context_recovery is not None:
                        final["context_recovery"] = context_recovery
                    if backend_fallback:
                        final["_lah_backend_fallback"] = backend_fallback
                    return final
                if not stream_error:
                    request_attempt_error_type = "incomplete_stream"
                    return {**_unknown_model_result("Ollama stream ended before a completion marker",
                                                    max(0, attempt - 1), provider=provider),
                            "incomplete_stream": True,
                            "_lah_partial_response": bool(generated or chat or thinking_parts)}
            except HTTPError as exc:
                response_received = True
                status_code = getattr(exc, "code", None)
                if isinstance(status_code, int) and not isinstance(status_code, bool) and 100 <= status_code <= 599:
                    request_attempt_error_type = f"http_{status_code}"
                else:
                    request_attempt_error_type = "http_error"
                raw = _read_http_error_body(exc)
                last_error = f"HTTP {exc.code}: {raw}"
                last_error_backend_completed = True
                # Allocation failures have a separate, bounded context recovery below.
                failure = _model_http_failure(endpoint, exc.code, last_error, max(0, attempt - 1))
                if (failure is not None and not (emitted_output or generated or chat or thinking_parts or tool_calls)
                        and not any(marker in last_error.lower() for marker in (
                            "out of memory", "not enough memory", "insufficient memory", "failed to allocate",
                        ))):
                    return {**failure, "_lah_backend_completed": True}
                if exc.code < 500:
                    break
            except URLError as exc:
                request_attempt_error_type = "timeout" if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)) else "transport_error"
                if _stop_requested(should_stop):
                    return cancelled_generation()
                last_error = f"Ollama unavailable: {exc.reason}"
                transport_uncertain = _uncertain_model_transport(endpoint, exc, response_received=response_received)
                if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)):
                    timed_out = True
                    break
            except (socket.timeout, TimeoutError) as exc:
                request_attempt_error_type = "timeout"
                if _stop_requested(should_stop):
                    return cancelled_generation()
                if isinstance(exc, _TransportPhaseTimeout) and exc.phase == "connect":
                    return {"error": str(exc), "timed_out": True, "timeout_phase": "connect",
                            "operation_not_started": True, "_lah_retry_count": max(0, attempt - 1),
                            "_lah_provider": provider}
                return {
                    **_unknown_model_result(f"Ollama request timed out: {exc}", max(0, attempt - 1), provider=provider),
                    "timed_out": True,
                    **({"timeout_phase": exc.phase} if isinstance(exc, _TransportPhaseTimeout) else {}),
                    **({"_lah_partial_response": True} if (emitted_output or generated or chat or thinking_parts) else {}),
                }
            except Exception as exc:
                request_attempt_error_type = "transport_error"
                if _stop_requested(should_stop):
                    return cancelled_generation()
                if time.monotonic() >= deadline:
                    timeout_error = f"Ollama request timed out after {total_timeout:g}s"
                    return {
                        **(_unknown_model_result(timeout_error, max(0, attempt - 1), provider=provider)
                           if request_dispatch_started_at else {"error": timeout_error, "operation_not_started": True}),
                        "timed_out": True, "_lah_provider": provider,
                        **({"_lah_partial_response": True} if (emitted_output or generated or chat or thinking_parts) else {}),
                    }
                last_error = f"{type(exc).__name__}: {exc}"
                transport_uncertain = _uncertain_model_transport(endpoint, exc, response_received=response_received)
                if "timeout" in str(exc).lower() or "timed out" in str(exc).lower():
                    request_attempt_error_type = "timeout"
                    timed_out = True
                    break
            finally:
                if request_dispatch_started_at and callable(on_request_attempt):
                    for index, started_at in enumerate(request_dispatch_started_at):
                        is_final_dispatch = index == len(request_dispatch_started_at) - 1
                        success = is_final_dispatch and request_attempt_success
                        error_type = (
                            "" if success else request_attempt_error_type if is_final_dispatch else "http_redirect"
                        )
                        try:
                            on_request_attempt(started_at, success, error_type)
                        except Exception as exc:
                            logger.debug("request-attempt telemetry callback failed: %s", type(exc).__name__)
            if timed_out:
                if transport_uncertain or response_received:
                    return {**_unknown_model_result(last_error, max(0, attempt - 1), provider=provider),
                            "timed_out": True,
                            **({"_lah_partial_response": True} if (emitted_output or generated or chat or thinking_parts) else {})}
                return {
                    "error": last_error,
                    "_lah_retry_count": max(0, attempt - 1),
                    "timed_out": True,
                    **({"_lah_partial_response": True} if (emitted_output or generated or chat or thinking_parts) else {}),
                }
            if emitted_output or generated or chat or thinking_parts or tool_calls:
                return {
                    "error": last_error,
                    "_lah_retry_count": max(0, attempt - 1),
                    "_lah_partial_response": True,
                    "outcome_unknown": True,
                    "retryable": False,
                }
            if transport_uncertain:
                return _unknown_model_result(last_error, max(0, attempt - 1), provider=provider)
            memory_error = any(marker in last_error.lower() for marker in (
                "out of memory", "not enough memory", "insufficient memory", "failed to allocate",
            ))
            if memory_error:
                if context_recovery is not None:
                    break
                model = str(clean.get("model", ""))
                try:
                    recovery_options: _ProfileStrategy = {"task_strategy": task_strategy} if task_strategy is not None else {}
                    default_context = self.model_policy.profile(
                        model, resource_device=resource_device_for_model(self, model),
                        **recovery_options,
                    ).num_ctx
                except (AttributeError, TypeError, ValueError):
                    context_recovery = {"reason": "context_profile_unavailable"}
                    break
                adjusted, recovery = _oom_context_request(clean, default_context)
                context_recovery = recovery
                if adjusted is None:
                    break
                clean = adjusted
                body = json_dumps(clean).encode("utf-8")
                allowed_attempts = max(attempts, attempt + 1)
            if attempt >= allowed_attempts:
                break
            remaining = request_deadline - time.monotonic()
            if attempt < allowed_attempts and remaining > 0 and retry_delay:
                time.sleep(min(retry_delay, remaining))
        return {
            "error": last_error,
            "_lah_retry_count": max(0, attempt - 1),
            "timed_out": timed_out or time.monotonic() >= deadline,
            **({"operation_not_started": True} if not response_received else {}),
            **({"_lah_partial_response": True} if (emitted_output or generated or chat or thinking_parts) else {}),
            **({"_lah_backend_completed": True} if last_error_backend_completed and not timed_out and not (emitted_output or generated or chat or thinking_parts) else {}),
            **({"context_recovery": context_recovery} if context_recovery is not None else {}),
        }

    def request_interruptible(
        self, endpoint: str, payload: dict[str, Any] | None, should_stop: Any,
        *, timeout: float | None = None, deadline: float | None = None,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None,
    ) -> dict[str, Any]:
        """Use shared streaming with one generic attempt and bounded OOM recovery.

        Cancellation, partial output and transport failures are never replayed here.
        A confirmed pre-output allocation failure may use the single reduced-context
        attempt within the original deadline, as on the foreground streaming path.
        """
        return self._request_stream_tracked(endpoint, payload, None, timeout,
                                            should_stop=should_stop, deadline=deadline,
                                            single_attempt=True,
                                            on_request_attempt=on_request_attempt,
                                            task_strategy=task_strategy)

    def _separate_managed_ollama(self) -> bool:
        """The selected managed native routes do not replace enabled Ollama."""
        return (llama_cpp_managed_selected(self.config)
                and bool(self.config.get("ollama", {}).get("enabled", False)))

    def _invalidate_separate_backend_readiness(self) -> None:
        self._meta_cache.pop("separate_backend_version", None)
        self._meta_cache_at.pop("separate_backend_version", None)

    def is_online(self) -> bool:
        if self._separate_managed_ollama():
            return self.version() is not None
        now = time.monotonic()
        cache_seconds = 1.0 if self._meta_cache.get("online") else 0.25
        if now - self._meta_cache_at.get("online", 0) < cache_seconds:
            return bool(self._meta_cache.get("online", False))
        online = self.version() is not None
        self._meta_cache["online"] = online
        self._meta_cache_at["online"] = now
        return online

    def _managed_kv_cache_type(self) -> str:
        value = self.config.get("ollama", {}).get("kv_cache_type", "q4_0")
        if not isinstance(value, str) or value not in ("q4_0", "q8_0", "f16"):
            raise ValueError("ollama.kv_cache_type must be q4_0, q8_0 or f16")
        return value

    def _configured_environment(self) -> dict[str, str]:
        require_non_vulkan_model_backend(self.config)
        env = dict(os.environ)
        cfg = self.config.get("ollama", {})
        sched = self.config.get("scheduler", {})
        num_parallel = int(cfg.get("num_parallel", sched.get("max_parallel", 1)))
        env["OLLAMA_NUM_PARALLEL"] = str(num_parallel)
        env["OLLAMA_MAX_LOADED_MODELS"] = str(int(sched.get("max_loaded_models", 1)))
        if bool(cfg.get("allow_integrated_gpu", False)):
            env["OLLAMA_IGPU_ENABLE"] = "1"
        else:
            env.pop("OLLAMA_IGPU_ENABLE", None)
        # Never pass an inherited Vulkan toggle to a Hub-managed model process.
        env.pop("OLLAMA_VULKAN", None)
        if bool(cfg.get("flash_attention", True)):
            env["OLLAMA_FLASH_ATTENTION"] = "1"
        else:
            env.pop("OLLAMA_FLASH_ATTENTION", None)
        env["OLLAMA_KV_CACHE_TYPE"] = self._managed_kv_cache_type()
        llm_library = str(cfg.get("llm_library", "")).strip() or env.get("OLLAMA_LLM_LIBRARY", "")
        if is_vulkan_model_library(llm_library):
            raise ValueError("Managed Ollama cannot launch with a Vulkan LLM library")
        # On Windows SM 12.0, the bundled v13 backend can spend over a
        # minute compiling on first use. Prefer the installed v12 variant
        # only for this measured device class and only in automatic mode.
        if os.name == "nt" and not llm_library and not env.get("OLLAMA_VULKAN"):
            devices = [gpu for gpu in self.config.get("_hardware", {}).get("gpus", [])
                       if isinstance(gpu, dict) and gpu.get("backend") == "cuda"]
            if devices and all(gpu.get("compute_cap") == 12.0 for gpu in devices):
                executable = shutil.which(cfg.get("executable") or "ollama")
                if executable:
                    libs = Path(executable).parent / "lib" / "ollama"
                    if all((libs / version / "ggml-cuda.dll").is_file()
                           for version in ("cuda_v12", "cuda_v13")):
                        llm_library = "cuda_v12"
        if llm_library:
            env["OLLAMA_LLM_LIBRARY"] = llm_library
        # Reuse the driver's per-user JIT cache across managed server/runner
        # restarts. Multiple CUDA libraries and context sizes compete for it.
        # This is an upper bound on disk use, not a VRAM reservation.
        if (os.name == "nt" and env.get("CUDA_CACHE_DISABLE") != "1"
                and (not llm_library or llm_library.lower().startswith("cuda"))):
            env.setdefault("CUDA_CACHE_MAXSIZE", str(4 * 1024**3))
            env.setdefault("CUDA_MODULE_LOADING", "LAZY")
        overhead = int(cfg.get("gpu_overhead_bytes", 0) or 0)
        if overhead > 0:
            env["OLLAMA_GPU_OVERHEAD"] = str(overhead)
        parsed = urlparse(self.base_url)
        if parsed.hostname:
            host = parsed.hostname
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            env["OLLAMA_HOST"] = f"{host}:{parsed.port or 11434}"
        keep_alive = str(cfg.get("keep_alive", "")).strip()
        if keep_alive:
            env["OLLAMA_KEEP_ALIVE"] = keep_alive
        else:
            env.setdefault("OLLAMA_KEEP_ALIVE", "-1m")
        num_threads = cfg.get("num_threads")
        if num_threads:
            env["OLLAMA_NUM_THREADS"] = str(int(num_threads))
        return env

    def _read_managed_owner(self) -> dict[str, Any] | None:
        try:
            if self.managed_owner_path.stat().st_size > 16_384:
                return None
            owner = json.loads(self.managed_owner_path.read_text(encoding="utf-8"))
            return owner if isinstance(owner, dict) else None
        except (OSError, ValueError):
            return None

    def _remove_managed_markers(self, owner: dict[str, Any]) -> bool:
        # Called while holding the cross-process kernel lock. Never erase a
        # replacement owner's record after an uncertain cleanup.
        if not self.managed_owner_path.exists() and not self.managed_pid_path.exists():
            return True
        if self._read_managed_owner() != owner:
            return False
        try:
            if self.managed_pid_path.exists():
                if self.managed_pid_path.read_text(encoding="utf-8").strip() != str(owner["pid"]):
                    return False
                self.managed_pid_path.unlink()
            self.managed_owner_path.unlink()
            return True
        except (OSError, KeyError):
            return False

    def _cleanup_failed_start(self, proc: subprocess.Popen[Any]) -> bool:
        """Reap a child whose endpoint never became healthy."""
        try:
            running = proc.poll() is None
        except Exception:
            running = True
        tree_stopped = False
        if running or os.name == "nt":
            try:
                tree_stopped = terminate_tree(
                    proc.pid,
                    grace_seconds=2.0,
                    process_handle=proc,
                )
            except Exception:
                pass
        reaped = False
        try:
            proc.wait(timeout=3.0)
            reaped = True
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
                reaped = True
            except Exception:
                pass
        if not reaped or not tree_stopped:
            self._managed_process = proc
            return False
        if self._managed_process is proc:
            self._managed_process = None
        owner = self._managed_owner
        if owner is not None:
            removed = self._remove_managed_markers(owner)
            if removed:
                self._managed_owner = None
            return removed
        try:
            if self.managed_pid_path.read_text(encoding="utf-8").strip() == str(proc.pid):
                self.managed_pid_path.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        return True

    def _startup_online(self, *, should_stop: Callable[[], bool] | None = None, deadline: float | None = None) -> bool:
        """Probe Ollama without a cached negative result or an unbounded wait."""
        if should_stop is not None and should_stop():
            return False
        now = time.monotonic()
        if deadline is not None and now >= deadline:
            return False
        if self._meta_cache.get("ollama_startup_version") and now - self._meta_cache_at.get("ollama_startup_version", 0) < 1.0:
            return True
        result = self.request("/api/version", timeout=1.0, should_stop=should_stop, deadline=deadline)
        version = result.get("version")
        if isinstance(version, str) and version:
            self._meta_cache.update(online=True, version=version, ollama_startup_version=version)
            self._meta_cache_at.update(online=now, version=now, ollama_startup_version=now)
            return True
        return False

    def ensure_running(self, *, should_stop: object = None, deadline: float | None = None) -> bool:
        if should_stop is not None and not callable(should_stop):
            raise TypeError("should_stop must be callable")

        def stopped() -> bool:
            return bool((should_stop is not None and should_stop()) or
                        (deadline is not None and time.monotonic() >= deadline))

        if stopped():
            return False
        separate = self._separate_managed_ollama()
        if separate:
            self._invalidate_separate_backend_readiness()
        native_ready = True
        if llama_cpp_managed_selected(self.config):
            ready = self.llama_cpp_managed.ensure_running(should_stop=stopped)
            refresh = getattr(self.llama_cpp, "refresh_owned_startup_cache", None)
            if ready and callable(refresh) and refresh():
                for key in ("online", "version", "loaded_details"):
                    self._meta_cache.pop(key, None)
                    self._meta_cache_at.pop(key, None)
            if not separate:
                return ready
            native_ready = ready
            if stopped():
                return False
        if not bool(self.config.get("ollama", {}).get("enabled", False)):
            if self.llama_cpp.is_online():
                return True
            magnitude = getattr(self, "magnitude", None)
            row = magnitude.listing() if magnitude is not None else None
            # Only an exact verified artifact qualifies scheduler-driven first
            # load; a configured or merely present file is not native readiness.
            return bool(magnitude is not None and row is not None and row.get("digest") == magnitude.route.sha256)
        llama = self.config.get("llama_cpp", {})
        if (not separate and str(llama.get("mode", "auto")).strip().lower() != "off"
                and llama.get("managed_with_ollama") is not True
                and not bool(llama.get("fallback_to_ollama", True))):
            return False
        ollama_ready = self._ensure_ollama_running(stopped=stopped, deadline=deadline)
        return native_ready and ollama_ready

    def ensure_independent_ollama(self, *, should_stop: Callable[[], bool] | None = None, deadline: float | None = None) -> bool:
        """Keep the explicit ordinary Ollama listener available without starting lazy native routes."""
        def stopped() -> bool:
            return bool((should_stop is not None and should_stop()) or
                        (deadline is not None and time.monotonic() >= deadline))

        if not self._separate_managed_ollama() or stopped():
            return False
        self._invalidate_separate_backend_readiness()
        return self._ensure_ollama_running(stopped=stopped, deadline=deadline)

    def _ensure_ollama_running(self, *, stopped: Callable[[], bool], deadline: float | None = None) -> bool:
        # An already-running endpoint is borrowed. PID/name/port discovery
        # never grants permission to stop it or apply a different profile.
        if self._startup_online(should_stop=stopped, deadline=deadline):
            return True
        if not bool(self.config.get("headless", {}).get("autostart_ollama", True)):
            return False
        try:
            with self._ensure_lock, managed_process_lock(self.managed_lock_path) as acquired:
                return self._start_managed_server_locked(should_stop=stopped, deadline=deadline) if acquired and not stopped() else False
        except OSError:
            return False

    def _start_managed_server_locked(self, *, should_stop: Callable[[], bool] | None = None, deadline: float | None = None) -> bool:
        def stopped() -> bool:
            return bool((should_stop is not None and should_stop()) or
                        (deadline is not None and time.monotonic() >= deadline))

        if stopped():
            return False
        if self._startup_online(should_stop=stopped, deadline=deadline):
            return True
        # Validate the selected child environment before stopping any old owner.
        env = self._configured_environment()
        if not self._stop_managed_server_locked():
            return False

        executable = self.config.get("ollama", {}).get("executable") or "ollama"
        args = [executable, "serve"]
        popen_kwargs: dict[str, Any] = hidden_run_kwargs(new_group=True)
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
        proc: subprocess.Popen[Any] | None = None
        try:
            job_name = f"Local\\LocalAIHubManaged-{uuid.uuid4().hex}" if os.name == "nt" else None
            proc = popen_managed(
                args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, job_name=job_name, **popen_kwargs,
            )
            self._managed_process = proc
            owner = process_owner_record(proc.pid, self.state_dir, self.managed_name)
            if owner is None:
                raise OSError("Cannot retain managed Ollama process identity")
            if job_name:
                owner["windows_job_name"] = job_name
            owner["profile"] = self._expected_managed_profile()
            atomic_write_file(self.managed_owner_path, json_dumps(owner))
            self._managed_owner = owner
            priority = str(self.config.get("ollama", {}).get("process_priority", "") or "")
            if not priority and self.managed_name.startswith("ollama-background"):
                priority = str(self.config.get("background_gpu", {}).get("process_priority", "") or "")
            set_process_priority(proc.pid, priority)
            atomic_write_file(self.managed_pid_path, str(proc.pid))
        except Exception:
            if proc is not None:
                self._cleanup_failed_start(proc)
            return False

        startup_timeout = max(1.0, float(self.config.get("ollama", {}).get("startup_timeout_seconds", 12.0)))
        startup_deadline = time.monotonic() + startup_timeout
        if deadline is not None:
            startup_deadline = min(startup_deadline, deadline)
        while time.monotonic() < startup_deadline and not stopped():
            if self._startup_online(should_stop=stopped, deadline=startup_deadline):
                return True
            if proc.poll() is not None:
                break
            time.sleep(min(0.4, max(0.0, startup_deadline - time.monotonic())))
        if not stopped() and self._startup_online(should_stop=stopped, deadline=startup_deadline):
            return True
        self._cleanup_failed_start(proc)
        return False

    def _expected_managed_profile(self) -> dict[str, Any]:
        cfg = self.config.get("ollama", {})
        sched = self.config.get("scheduler", {})
        return {
            "num_parallel": int(cfg.get("num_parallel", sched.get("max_parallel", 1))),
            "max_loaded_models": int(sched.get("max_loaded_models", 1)),
            "allow_integrated_gpu": bool(cfg.get("allow_integrated_gpu", False)),
            "enable_vulkan": bool(cfg.get("enable_vulkan", False)),
            "flash_attention": bool(cfg.get("flash_attention", True)),
            "kv_cache_type": self._managed_kv_cache_type(),
            "gpu_overhead_bytes": int(cfg.get("gpu_overhead_bytes", 0) or 0),
        }

    def owns_inventory_row(self, row: dict[str, Any]) -> bool:
        """Only an owned listener authorizes an automatic handoff unload."""
        backend = row.get("backend")
        endpoint = row.get("endpoint_id") or row.get("endpoint_url")
        if not isinstance(endpoint, str) or not endpoint:
            return False
        if backend == "ollama":
            owner = self._read_managed_owner()
            return (owner is not None
                    and process_owner_state(owner, self.state_dir, self.managed_name) == "owned"
                    and endpoint.rstrip("/") == self.base_url.rstrip("/"))
        if backend in {"llama.cpp-sycl", "llama.cpp-cuda", "llama.cpp-cpu", "llama.cpp-vulkan"}:
            identity = self.llama_cpp_managed.process_identity()
            _, url = self.llama_cpp_managed._port_and_url()
            return identity is not None and isinstance(url, str) and endpoint.rstrip("/") == url.rstrip("/")
        return False

    def managed_profile_status(self) -> dict[str, Any]:
        owner = self._read_managed_owner()
        managed = owner is not None and process_owner_state(owner, self.state_dir, self.managed_name) == "owned"
        expected = self._expected_managed_profile()
        qualified_device = self.qualified_preprocessing_device()
        if isinstance(self.config.get("_preprocessing_cpu"), dict):
            qualified_device = "none" if self.llama_cpp_managed.current_device() == "none" else None
        if qualified_device is not None:
            identity = self.llama_cpp_managed.process_identity()
            if identity is not None:
                status = self.llama_cpp_managed.status()
                return {"managed": True, "managed_name": self.managed_name,
                        "url": status["url"], "pid": identity[0],
                        "profile_verifiable": True, "expected": expected,
                        "llama_cpp": status, "qualified_device": qualified_device}
        if isinstance(self.config.get("_preprocessing_igpu"), dict) or isinstance(self.config.get("_preprocessing_cpu"), dict) or isinstance(self.config.get("_preprocessing_cuda"), dict):
            # A leftover Ollama owner record is not proof of the separate SYCL
            # listener's identity. Never borrow or load against that endpoint.
            managed = False
        return {
            "managed": managed,
            "managed_name": self.managed_name,
            "url": self.base_url,
            "pid": owner["pid"] if managed and owner is not None else None,
            "profile_verifiable": bool(managed and owner is not None and owner.get("profile") == expected),
            "expected": expected,
            "llama_cpp": {
                "mode": str(self.config.get("llama_cpp", {}).get("mode", "auto")),
                "online_models": self.llama_cpp.available_models(),
                **self.llama_cpp_managed.status(),
            },
        }

    def qualified_preprocessing_device(self) -> str | None:
        if isinstance(self.config.get("_preprocessing_npu"), dict):
            return ("OPENVINO2" if self.llama_cpp_managed.current_device() == "OPENVINO2"
                    and self.llama_cpp_managed.npu_placement_receipt() is not None else None)
        if isinstance(self.config.get("_preprocessing_cuda"), dict):
            return "CUDA0" if self.llama_cpp_managed.current_device() == "CUDA0" else None
        if not isinstance(self.config.get("_preprocessing_igpu"), dict):
            return None
        device = self.llama_cpp_managed.current_device()
        return device if isinstance(device, str) and device.startswith("SYCL") else None

    def stop_managed_server(self) -> bool:
        separate = self._separate_managed_ollama()
        if separate:
            self._invalidate_separate_backend_readiness()
        magnitude = getattr(self, "magnitude", None)
        if magnitude is not None:
            try:
                magnitude.close()
            except (OSError, RuntimeError, TimeoutError):
                return False
        basalt = getattr(self, "basalt", None)
        if basalt is not None:
            try:
                basalt.close()
            except RuntimeError:
                return False
        native_stopped = True
        if llama_cpp_managed_selected(self.config):
            native_stopped = self.llama_cpp_managed.stop()
            if not separate:
                return native_stopped
        try:
            with self._ensure_lock:
                if (self._managed_process is None and not self.managed_owner_path.exists()
                        and not self.managed_pid_path.exists() and not self.managed_lock_path.exists()):
                    return native_stopped
                with managed_process_lock(self.managed_lock_path) as acquired:
                    ollama_stopped = self._stop_managed_server_locked() if acquired else False
                    return native_stopped and ollama_stopped
        except OSError:
            return False

    def _stop_managed_server_locked(self) -> bool:
        owner = self._read_managed_owner()
        process = self._managed_process
        if process is not None:
            return self._cleanup_failed_start(process)
        if owner is None:
            if self.managed_owner_path.exists():
                return False
            try:
                pid = int(self.managed_pid_path.read_text(encoding="utf-8").strip() or 0)
            except FileNotFoundError:
                return True
            except (OSError, ValueError):
                return False
            if pid > 0 and pid_alive(pid):
                return False  # A numeric PID is not an owner record.
            try:
                self.managed_pid_path.unlink(missing_ok=True)
                return True
            except OSError:
                return False
        state = process_owner_state(owner, self.state_dir, self.managed_name)
        name = owner.get("windows_job_name", "")
        if state == "unknown" or os.name != "nt" or not re.fullmatch(r"Local\\LocalAIHubManaged-[0-9a-f]{32}", str(name)):
            return False
        job = None
        try:
            job = open_named_job_object(name)
            if job is None:
                return self._remove_managed_markers(owner) if state == "stale" else False
            if state == "stale":
                return self._remove_managed_markers(owner) if wait_job_object_empty(job, 0) else False
            if not windows_job_contains_process(job, int(owner["pid"]), owner):
                return False
            if not terminate_job_object(job) or not wait_job_object_empty(job, 5000):
                return False
            return self._remove_managed_markers(owner)
        except (OSError, ValueError, TypeError, KeyError):
            return False
        finally:
            if job is not None:
                close_job_object(job)

    def version(self) -> str | None:
        now = time.monotonic()
        if self._separate_managed_ollama():
            # Cache only the Ollama endpoint result for this independent backend.
            key = "separate_backend_version"
            cached = self._meta_cache.get(key)
            if key in self._meta_cache and now - self._meta_cache_at.get(key, 0) < (1.0 if cached else 0.25):
                return cached
            result = self.request("/api/version", timeout=1.0)
            value = result.get("version") if isinstance(result, dict) and "error" not in result else None
            version = value if isinstance(value, str) and value else None
            self._meta_cache[key] = version
            self._meta_cache_at[key] = now
            return version
        if now - self._meta_cache_at.get("version", 0) < 5.0 and self._meta_cache.get("version"):
            return self._meta_cache.get("version")
        v = None
        if bool(self.config.get("ollama", {}).get("enabled", False)):
            result = self.request("/api/version", timeout=1.0)
            v = result.get("version") if "error" not in result else None
            if isinstance(v, str) and v:
                self._meta_cache["version"] = v
                self._meta_cache_at["version"] = now
                return v
        if self.llama_cpp.is_online():
            v = self._llama_version_label()
        elif not bool(self.config.get("ollama", {}).get("enabled", False)):
            magnitude = getattr(self, "magnitude", None)
            row = magnitude.listing() if magnitude is not None else None
            if magnitude is not None and row is not None and row.get("digest") == magnitude.route.sha256:
                v = "Magnitude native provider (verified candidate)"
        self._meta_cache["version"] = v
        self._meta_cache_at["version"] = now
        return v

    def _online_llama_cpp_models(self, *, deadline: float | None = None) -> list[str] | None:
        router = getattr(self, "llama_cpp", None)
        is_online = getattr(router, "is_online", None)
        available_models = getattr(router, "available_models", None)
        if not callable(is_online) or not callable(available_models):
            return None
        try:
            if deadline is not None:
                models = available_models(deadline=deadline)
                return [str(model) for model in models if str(model).strip()] or None
            if not is_online():
                return None
            return [str(model) for model in available_models() if str(model).strip()]
        except Exception:
            return None

    def installed_models(self, *, deadline: float | None = None) -> list[str]:
        now = time.monotonic()
        snapshot = self._meta_cache.get("model_listing_snapshot")
        cache_ttl = 5.0 if isinstance(snapshot, dict) and snapshot.get("complete") is True else 1.0
        if now - self._meta_cache_at.get("installed", 0) < cache_ttl and "installed" in self._meta_cache:
            return list(self._meta_cache.get("installed", []))
        if deadline is not None and time.monotonic() >= deadline:
            return []
        result = (self.request("/api/tags", timeout=min(1.0, max(0.001, deadline - time.monotonic())),
                               deadline=deadline, single_attempt=True)
                  if deadline is not None else self.request("/api/tags", timeout=1.0))
        if "error" not in result and "models" in result:
            raw_rows = result.get("models", [])
            inventory_complete = result.get("complete", True) is True and isinstance(raw_rows, list) and all(
                isinstance(row, dict) and isinstance(row.get("name"), str) and bool(row["name"].strip())
                for row in raw_rows
            )
            rows = raw_rows if isinstance(raw_rows, list) else []
            models = [m.get("name", "") for m in rows if isinstance(m, dict) and m.get("name")]
            digests: dict[str, str] = {}
            listing_details: dict[str, dict[str, Any]] = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name, digest = row.get("name"), row.get("digest")
                normalized_digest = None
                if isinstance(digest, str):
                    candidate = digest[7:] if digest.startswith("sha256:") else digest
                    if len(candidate) == 64 and all(char in "0123456789abcdefABCDEF" for char in candidate):
                        normalized_digest = candidate.lower()
                if isinstance(name, str) and name.strip():
                    model_details = details if isinstance(details := row.get("details"), dict) else {}
                    context_length = row.get("context_length")
                    if type(context_length) is not int or context_length <= 0:
                        context_length = model_details.get("context_length")
                    size_bytes = row.get("size")
                    listing_details[name.strip().casefold()] = {
                        "installed": True,
                        "backend": str(row.get("backend") or "ollama"),
                        "size_bytes": size_bytes if type(size_bytes) is int and size_bytes > 0 else None,
                        "context_length": (
                            context_length if type(context_length) is int and context_length > 0 else None
                        ),
                        "digest": normalized_digest,
                    }
                if not isinstance(name, str) or not isinstance(digest, str):
                    continue
                if normalized_digest is not None:
                    digests[name.strip().casefold()] = normalized_digest
            llama = getattr(self, "config", {}).get("llama_cpp", {})
            if (isinstance(llama, dict) and llama.get("lazy_load_models") is True
                    and llama.get("mode") == "on" and llama.get("backend") == "cuda"):
                managed = set(managed_model_names(llama))
                models = [name for name in models if name not in managed]
                for name in managed:
                    listing_details.pop(name.strip().casefold(), None)
                managed_runtime = getattr(self, "llama_cpp_managed", None)
                native_rows = managed_runtime.lazy_model_listing() if managed_runtime is not None else []
                inventory_complete = inventory_complete and managed == {row["name"] for row in native_rows}
                for row in native_rows:
                    models.append(row["name"])
                    listing_details[row["name"].strip().casefold()] = {
                        "installed": True, "backend": row["backend"], "size_bytes": row["size"],
                        "context_length": row.get("context_length"), "digest": row["digest"],
                    }
            elif isinstance(llama, dict) and llama.get("managed_with_ollama") is True:
                managed = set(managed_model_names(llama))
                online = (self._online_llama_cpp_models(deadline=deadline) if deadline is not None
                          else self._online_llama_cpp_models())
                if online is None:
                    inventory_complete = False
                    online = []
                if llama.get("fallback_to_ollama") is not True:
                    models = [name for name in models if name not in managed]
                routes = llama.get("models", {})
                for name in online:
                    if name not in managed:
                        continue
                    if name not in models:
                        models.append(name)
                    entry = routes.get(name, {}) if isinstance(routes, dict) else {}
                    context = entry.get("context_length") if isinstance(entry, dict) else None
                    digest_reader = getattr(getattr(self, "llama_cpp", None), "model_digest", None)
                    try:
                        digest = digest_reader(name) if callable(digest_reader) else None
                    except Exception:
                        digest = None
                    # Exact managed identity takes precedence over an Ollama tag
                    # of the same name, including its unrelated digest.
                    listing_details[name.strip().casefold()] = {
                        "installed": True, "backend": "llama.cpp", "size_bytes": None,
                        "context_length": context if type(context) is int and context > 0 else None,
                        "digest": digest if isinstance(digest, str) else None,
                    }
            self._append_basalt_listing(models, listing_details)
            # Native-only /api/tags already carries this exact same-call
            # Magnitude receipt. Mixed Ollama tags require one native listing.
            self._append_magnitude_listing(models, listing_details,
                observed_rows=rows if not getattr(self, "config", {}).get("ollama", {}).get("enabled", False) else None)
            self._meta_cache["installed"] = models
            self._meta_cache["model_listing_snapshot"] = {
                "complete": inventory_complete,
                "names": list(models),
                "models": [
                    {
                        "name": name,
                        **listing_details.get(str(name).strip().casefold(), {}),
                    }
                    for name in models
                ],
            }
            self._meta_cache_at["installed"] = now
            return models
        llama_models = (self._online_llama_cpp_models(deadline=deadline) if deadline is not None
                        else self._online_llama_cpp_models())
        if llama_models is not None:
            # Listing digests describe the Ollama /api/tags inventory only.
            # Never attach a stale Ollama digest to a same-named llama.cpp model.
            llama_listing_details = {
                str(name).strip().casefold(): {
                    "installed": None,
                    "backend": "llama.cpp",
                    "size_bytes": None,
                    "context_length": None,
                }
                for name in llama_models if isinstance(name, str) and name.strip()
            }
            self._append_basalt_listing(llama_models, llama_listing_details)
            self._append_magnitude_listing(llama_models, llama_listing_details)
            self._meta_cache["installed"] = llama_models
            self._meta_cache["model_listing_snapshot"] = {
                # A reachable llama.cpp tier cannot prove that a configured
                # Ollama inventory was empty after its request failed.
                "complete": not bool(self.config.get("ollama", {}).get("enabled", False)),
                "names": list(llama_models),
                "models": [
                    {
                        "name": name,
                        **llama_listing_details.get(str(name).strip().casefold(), {}),
                    }
                    for name in llama_models
                ],
            }
            self._meta_cache_at["installed"] = now
            return llama_models
        snapshot = self._meta_cache.get("model_listing_snapshot")
        if isinstance(snapshot, dict):
            self._meta_cache["model_listing_snapshot"] = {
                **snapshot,
                "complete": False,
            }
            names = snapshot.get("names", [])
            return list(names) if isinstance(names, list) else []
        return list(self._meta_cache.get("installed", []))

    def _append_basalt_listing(self, names: list[str], details: dict[str, Any]) -> None:
        basalt = getattr(self, "basalt", None)
        if basalt is None:
            return
        for row in basalt.listing():
            model = row["name"]
            if model not in names:
                names.append(model)
            details[model.casefold()] = {**row, "installed": True, "size_bytes": row["pack_size_bytes"]}

    def _append_magnitude_listing(self, names: list[str], details: dict[str, Any],
                                  *, observed_rows: list[Any] | None = None) -> None:
        magnitude = getattr(self, "magnitude", None)
        if magnitude is None:
            return
        name = magnitude.route.model
        row = (magnitude.listing() if observed_rows is None else next((item for item in observed_rows
               if isinstance(item, dict) and item.get("backend") == "magnitude" and item.get("name") == name), None))
        # An explicitly assigned native route may not inherit a same-name
        # Ollama tag when its actual artifact is missing or unverified.
        names[:] = [item for item in names if item.casefold() != name.casefold()]
        details.pop(name.casefold(), None)
        if row is not None:
            names.append(name)
            details[name.casefold()] = row

    def model_listing_inventory(self) -> dict[str, Any]:
        """Return installed rows with whether the active provider answered completely."""
        deadline = current_deadline()
        if deadline is not None:
            if deadline.is_expired:
                return {"complete": False, "models": []}
            self.installed_models(deadline=deadline.deadline)
            if deadline.is_expired:
                return {"complete": False, "models": []}
        else:
            self.installed_models()
        snapshot = getattr(self, "_meta_cache", {}).get("model_listing_snapshot")
        if not isinstance(snapshot, dict):
            return {"complete": False, "models": []}
        rows = snapshot.get("models", [])
        return {
            "complete": snapshot.get("complete") is True,
            "models": [dict(row) for row in rows if isinstance(row, dict)],
        }

    def model_listing_details(self) -> list[dict[str, Any]]:
        """Return details from the same cached inventory used by installed_models().

        Size is on-disk inventory size. Loaded state belongs to the resident
        inventory endpoint and is not inferred from installed or available names.
        """
        models = self.model_listing_inventory()["models"]
        assert isinstance(models, list)
        return models

    def model_listing_digest(self, model: str) -> str | None:
        """Return digest from the single /api/tags inventory used for the listing."""
        if installed_policy(getattr(self, "config", {})):
            self.installed_models()
            snapshot = getattr(self, "_meta_cache", {}).get("model_listing_snapshot", {})
            rows = snapshot.get("models", []) if isinstance(snapshot, dict) else []
            target = str(model or "").strip().casefold()
            for row in rows:
                if isinstance(row, dict) and str(row.get("name", "")).strip().casefold() == target:
                    digest = row.get("digest")
                    return digest if isinstance(digest, str) else None
            return None
        return self.model_digest(model)

    def _is_lazy_managed_model(self, model: str) -> bool:
        settings = getattr(self, "config", {}).get("llama_cpp", {})
        return (isinstance(settings, dict) and settings.get("lazy_load_models") is True
                and settings.get("mode") == "on" and settings.get("backend") == "cuda"
                and model in managed_model_names(settings))

    def _lazy_installed_model(self, model: str) -> dict[str, Any] | None:
        """Read verified installed identity without loading a managed runner."""
        if not self._is_lazy_managed_model(model):
            return None
        managed = getattr(self, "llama_cpp_managed", None)
        if managed is None:
            return None
        return next((row for row in managed.lazy_model_listing() if row.get("name") == model), None)

    def model_digest(
        self, model: str, *, force_refresh: bool = False, single_attempt: bool = False,
        native_ollama: bool = False,
    ) -> str | None:
        """Return the installed exact model artifact digest where observed."""
        if not native_ollama:
            magnitude: MagnitudeProvider | None = getattr(self, "magnitude", None)
            if magnitude is not None and magnitude.supports(model):
                return magnitude.model_digest(model)
            basalt: BasaltProviderRouter | None = getattr(self, "basalt", None)
            if basalt is not None and basalt.supports(model):
                return basalt.model_digest(model)
            if mapped_native_model_excluded(getattr(self, "config", {}).get("llama_cpp"), model):
                return None
            installed = self._lazy_installed_model(model)
            if installed is not None:
                installed_digest = installed["digest"]
                return installed_digest if isinstance(installed_digest, str) else None
            if self._is_lazy_managed_model(model):
                return None
        config = getattr(self, "config", {})
        if native_ollama and not config.get("ollama", {}).get("enabled", False):
            return None
        if not native_ollama and installed_policy(config) and not config.get("ollama", {}).get("enabled", False):
            from .backend_execution_identity import observe_llama_cpp_identity
            observed_identity = observe_llama_cpp_identity(self, model, deadline=current_deadline())
            return str(observed_identity["model_digest"]) if observed_identity is not None else None
        target = str(model or "").strip().casefold()
        if not target:
            return None
        # Ollama resolves an omitted tag to :latest. A registry port is
        # part of the prefix and must not be mistaken for a model tag.
        target_identity = ollama_model_identity(target)

        def lookup(digests: dict[str, str]) -> str | None:
            return digests.get(target_identity)

        now = time.monotonic()
        meta_cache = getattr(self, "_meta_cache", None)
        meta_cache = meta_cache if isinstance(meta_cache, dict) else {}
        cache_at = getattr(self, "_meta_cache_at", None)
        cache_at = cache_at if isinstance(cache_at, dict) else {}
        cached = meta_cache.get("model_digests")
        if (
            not force_refresh
            and not installed_policy(config)
            and now - cache_at.get("model_digests", 0) < 5.0
            and isinstance(cached, dict)
        ):
            return lookup(cached)

        deadline = current_deadline()
        if deadline is not None:
            deadline.check("model artifact identity")
        if deadline is not None:
            result = self.request("/api/tags", timeout=min(1.0, deadline.remaining_seconds),
                                  deadline=deadline.deadline, single_attempt=single_attempt)
        else:
            result = self.request("/api/tags", timeout=1.0, single_attempt=single_attempt)
        digests: dict[str, str] = {}
        ambiguous: set[str] = set()
        rows = result.get("models") if isinstance(result, dict) else None
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name, digest = row.get("name"), row.get("digest")
                if not isinstance(name, str) or not name.strip():
                    continue
                identity = ollama_model_identity(name)
                normalized = digest.removeprefix("sha256:").lower() if isinstance(digest, str) else ""
                if not re.fullmatch(r"[0-9a-f]{64}", normalized):
                    ambiguous.add(identity)
                elif identity in digests and digests[identity] != normalized:
                    ambiguous.add(identity)
                else:
                    digests[identity] = normalized
        # Duplicate aliases with conflicting or missing digests cannot attest
        # an artifact. Never let response order decide which identity wins.
        for identity in ambiguous:
            digests.pop(identity, None)
        self._meta_cache = meta_cache
        self._meta_cache_at = cache_at
        meta_cache["model_digests"] = digests
        cache_at["model_digests"] = now
        return lookup(digests)

    def execution_identity(self, model: str, *, provider: str, payload: Any = None) -> dict[str, Any] | None:
        if provider != "ollama":
            return self._execution_identity(model, provider=provider, payload=payload)
        # One budget covers tags, show, version, ps and the final tag fence.
        with deadline_scope(MonotonicDeadline.from_timeout(2.0)) as budget:
            if budget.is_expired:
                return None
            try:
                result = self._execution_identity(model, provider=provider, payload=payload)
            except TimeoutError:
                return None
            return None if budget.is_expired else result

    def _execution_identity(self, model: str, *, provider: str, payload: Any = None) -> dict[str, Any] | None:
        """Observe serving artifact, tokenizer, template and runtime identity.

        A configured backend name is insufficient provenance. Unsupported
        backends stay unverified until their adapter supplies equivalent data.
        Metadata is bounded by the same remaining request deadline.
        """
        if provider == "magnitude":
            magnitude = getattr(self, "magnitude", None)
            return magnitude.execution_identity(model, payload) if magnitude is not None else None
        if provider == "basalt-cuda":
            basalt = getattr(self, "basalt", None)
            return basalt.execution_identity(model, payload) if basalt is not None else None
        if provider.startswith("llama.cpp"):
            from .backend_execution_identity import observe_llama_cpp_identity
            identity = observe_llama_cpp_identity(self, model, payload=payload, deadline=current_deadline())
            return identity if identity is not None and identity.get("provider") == provider else None
        if provider != "ollama" or not self.config.get("ollama", {}).get("enabled", False):
            return None
        deadline = current_deadline()
        timeout = min(2.0, deadline.remaining_seconds) if deadline is not None else 2.0
        if timeout <= 0:
            return None
        options: _ObservationOptions = {"timeout": timeout, "should_stop": None,
                   "deadline": deadline.deadline if deadline is not None else None}
        initial_digest = self.model_digest(model, force_refresh=True, native_ollama=True)
        if not initial_digest:
            return None
        details = self._request_json_interruptible("/api/show", {"model": model}, **options)
        version = self._request_json_interruptible("/api/version", None, **options)
        if (not isinstance(details, dict) or type(details.get("template")) is not str
                or not details["template"] or not isinstance(version, dict) or not version.get("version")):
            return None
        placement = self._request_json_interruptible("/api/ps", None, **options)
        # Fence the entire show/version/ps observation, including alias changes
        # while the resident inventory is being read.
        digest = self.model_digest(model, force_refresh=True, native_ollama=True)
        if digest != initial_digest:
            return None
        info = details.get("model_info", {})
        if not isinstance(info, dict) or not isinstance(details.get("details"), dict):
            return None
        tokenizer = {"artifact": digest, "metadata": {key: value for key, value in info.items() if "tokenizer" in key}}
        rows = placement.get("models") if isinstance(placement, dict) else None
        if not isinstance(rows, list):
            return None
        def loaded_digest(item: Any) -> str | None:
            value = item.get("digest") if isinstance(item, dict) else None
            if not isinstance(value, str):
                return None
            normalized = value.removeprefix("sha256:").lower()
            return normalized if re.fullmatch(r"[0-9a-f]{64}", normalized) else None

        normalized_digest = digest.removeprefix("sha256:").lower()
        # Native show often omits a digest. If supplied, it must agree with
        # the fenced tags identity rather than attesting another artifact.
        if "digest" in details and loaded_digest(details) != normalized_digest:
            return None
        request_options = payload.get("options", {}) if isinstance(payload, dict) else {}
        if not isinstance(request_options, dict):
            return None
        expected_context = request_options.get("num_ctx")
        if expected_context is not None and (type(expected_context) is not int or expected_context <= 0):
            return None

        def same_name(item: dict[str, Any]) -> bool:
            def canonical(name: Any) -> str:
                value = name.strip().casefold() if isinstance(name, str) else ""
                return value + ":latest" if value and ":" not in value.rsplit("/", 1)[-1] else value

            return bool(canonical(model)) and canonical(item.get("name", item.get("model"))) == canonical(model)

        candidates = [item for item in rows if isinstance(item, dict)
                    and isinstance(candidate_name := item.get("name", item.get("model")), str)
                    and bool(candidate_name.strip())
                    and loaded_digest(item) == normalized_digest
                    and type(item.get("context_length")) is int
                    and item["context_length"] > 0
                    and (expected_context is not None or same_name(item))
                    and (type(expected_context) is not int
                         or item["context_length"] == expected_context)]
        # Prefer the requested resident name. If only aliases are present,
        # conflicting placements cannot establish the execution device.
        exact = [item for item in candidates if same_name(item)]
        candidates = exact or candidates
        if not candidates or any(
            (item.get("size"), item.get("size_vram")) !=
            (candidates[0].get("size"), candidates[0].get("size_vram"))
            for item in candidates[1:]
        ):
            return None
        row = candidates[0]
        device, device_kind = "", ""
        if (isinstance(row, dict) and type(row.get("size")) is int and row["size"] > 0
                and type(row.get("size_vram")) is int and row["size_vram"] == 0):
            device, device_kind = "cpu:" + platform.machine(), "cpu"
        elif (isinstance(row, dict) and type(row.get("size_vram")) is int
              and row["size_vram"] > 0 and row.get("size") == row["size_vram"]):
            hardware = self.config.get("_hardware", {})
            gpus = hardware.get("gpus", []) if isinstance(hardware, dict) else []
            if isinstance(gpus, list) and len(gpus) == 1 and isinstance(gpus[0], dict) and gpus[0].get("name"):
                device, device_kind = "gpu:" + str(gpus[0]["name"]), "gpu"
        return {"model_digest": digest, "provider": provider,
                "quantization": details["details"].get("quantization_level"),
                "template_digest": hashlib.sha256(details["template"].encode()).hexdigest(),
                "tokenizer_digest": hashlib.sha256(json.dumps(tokenizer, sort_keys=True, ensure_ascii=False,
                                                              separators=(",", ":"), allow_nan=False).encode()).hexdigest(),
                "runtime_version": str(version["version"]), "device": device, "device_kind": device_kind}

    def loaded_models(self) -> list[str]:
        details = self.loaded_model_details()
        return [d["name"] for d in details if d.get("name")]

    def loaded_model_details(
        self,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        now = time.monotonic()
        if (
            not force_refresh
            and now - self._meta_cache_at.get("loaded_details", 0) < 2.0
            and "loaded_details" in self._meta_cache
        ):
            return list(self._meta_cache.get("loaded_details", []))
        magnitude = getattr(self, "magnitude", None)
        config = getattr(self, "config", {})
        if (magnitude is not None and isinstance(config, dict) and config
                and not config.get("ollama", {}).get("enabled", False)
                and str(config.get("llama_cpp", {}).get("mode", "auto")).lower() == "off"
                and getattr(self, "basalt", None) is None):
            if _stop_requested(should_stop):
                raise ModelPreparationCancelled("model preparation cancelled while checking loaded models", operation_not_started=True)
            if deadline is not None and time.monotonic() >= deadline:
                raise ModelPreparationNotStarted("model preparation deadline expired while checking loaded models")
            snapshot = magnitude.inventory()
            magnitude_rows = snapshot.get("models", []) if snapshot.get("complete") is True else []
            self._meta_cache["loaded_details"] = magnitude_rows
            self._meta_cache_at["loaded_details"] = now
            return magnitude_rows
        result = self.request("/api/ps", timeout=1.0, should_stop=should_stop, deadline=deadline)
        if result.get("preempted") or _stop_requested(should_stop):
            raise ModelPreparationCancelled("model preparation cancelled while checking loaded models", operation_not_started=True)
        if deadline is not None and time.monotonic() >= deadline:
            raise ModelPreparationNotStarted("model preparation deadline expired while checking loaded models")
        if "error" in result or not isinstance(result, dict):
            if should_stop is not None or deadline is not None:
                llama_rows = self.llama_cpp.loaded_model_details(
                    should_stop=should_stop, deadline=deadline,
                )
                if _stop_requested(should_stop):
                    raise ModelPreparationCancelled("model preparation cancelled while checking adapter models", operation_not_started=True)
                if deadline is not None and time.monotonic() >= deadline:
                    raise ModelPreparationNotStarted("model preparation deadline expired while checking adapter models")
                return llama_rows or ([] if force_refresh else list(self._meta_cache.get("loaded_details", [])))
            llama_rows = self.llama_cpp.loaded_model_details()
            return llama_rows or ([] if force_refresh else list(self._meta_cache.get("loaded_details", [])))
        rows: list[dict[str, Any]] = []
        for raw in result.get("models", []):
            if not isinstance(raw, dict):
                continue
            details = raw.get("details", {}) if isinstance(raw.get("details"), dict) else {}
            raw_size = raw.get("size")
            raw_vram = raw.get("size_vram")
            size = raw_size if type(raw_size) is int and raw_size > 0 else None
            vram = raw_vram if type(raw_vram) is int and raw_vram >= 0 else None
            cpu: int | None = None
            gpu_fraction: float | None = None
            cpu_fraction: float | None = None
            if size is not None and vram is not None and vram <= size:
                cpu = size - vram
                gpu_fraction = round(vram / size, 4)
                cpu_fraction = round(cpu / size, 4)
            placement_observed = cpu is not None
            raw_context = raw.get("context_length")
            context_length = raw_context if type(raw_context) is int and raw_context > 0 else None
            rows.append({
                "name": str(raw.get("name", raw.get("model", ""))),
                "backend": "ollama",
                "digest": raw.get("digest"),
                "parameter_size": str(details["parameter_size"]) if details.get("parameter_size") else None,
                "quantization": str(details["quantization_level"]) if details.get("quantization_level") else None,
                "size_bytes": size,
                "vram_bytes": vram,
                "placement_observed": placement_observed,
                "placement_source": "ollama_loaded_inventory" if placement_observed else "unknown",
                "cpu_bytes": cpu,
                "gpu_fraction": gpu_fraction,
                "cpu_offload_fraction": cpu_fraction,
                "context_length": context_length,
                "expires_at": raw.get("expires_at"),
            })
        magnitude = getattr(self, "magnitude", None)
        if magnitude is not None:
            snapshot = magnitude.inventory()
            # This convenience projection represents the configured logical
            # route. The authoritative physical inventory retains other owners.
            rows = [row for row in rows if not magnitude.supports(row.get("name"))]
            if snapshot.get("complete") is True:
                rows.extend(snapshot.get("models", []))
        self._meta_cache["loaded_details"] = rows
        self._meta_cache_at["loaded_details"] = now
        return rows

    def _invalidate_loaded_cache(self) -> None:
        self._meta_cache.pop("loaded_details", None)
        self._meta_cache_at.pop("loaded_details", None)

    def generate(
        self,
        model: str,
        prompt: str,
        *,
        system: str | None = None,
        options: dict[str, Any] | None = None,
        keep_alive: str | None = None,
        project_settings: Any | None = None,
        role: str = "",
    ) -> dict[str, Any]:
        options = dict(options or {})
        payload: dict[str, Any] = {"model": model, "prompt": prompt, "stream": True, "options": options}
        # Ollama expects `think` at the request top level.  Accepting it in the
        # options mapping keeps small callers (benchmarks and probes) bounded and
        # prevents reasoning models from consuming the whole visible-output budget.
        if "think" in options:
            payload["think"] = bool(options.pop("think"))
        if "format" in options:
            response_format = options.pop("format")
            if isinstance(response_format, (str, dict)):
                payload["format"] = response_format
        if system:
            payload["system"] = system
        if keep_alive:
            payload["keep_alive"] = keep_alive
        model, payload = self.model_policy.apply_project_settings(
            model, payload, settings=project_settings, role=role,
        )
        return self.request("/api/generate", payload)

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        options: dict[str, Any] | None = None,
        keep_alive: str | None = None,
        project_settings: Any | None = None,
        role: str = "",
    ) -> dict[str, Any]:
        options = dict(options or {})
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": True, "options": options}
        if keep_alive:
            payload["keep_alive"] = keep_alive
        model, payload = self.model_policy.apply_project_settings(
            model, payload, settings=project_settings, role=role,
        )
        return self.request("/api/chat", payload)

    def embeddings(self, model: str, prompt: str) -> dict[str, Any]:
        return self.request("/api/embeddings", {"model": model, "prompt": prompt})

    def evict_if_needed(self, required_model: str) -> bool:
        if not bool(self.config.get("scheduler", {}).get("preempt_loaded_models", True)):
            return True
        details = self.loaded_model_details()
        for item in details:
            name = item.get("name")
            if name and name != required_model:
                self.unload_model(name)
        return True
