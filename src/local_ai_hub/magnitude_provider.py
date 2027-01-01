"""Opt-in Magnitude provider using an owned service and scheduler capacity grant."""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import os
import threading
import time
from typing import Any, Iterator

from .basalt_capacity import NativeCapacityGrant, current_native_capacity_grant
from .magnitude_candidate import inspect_magnitude_candidate
from .magnitude_service import MagnitudeOwnedService
from .magnitude_transport import request_stream
from .model_file_identity import model_file_stat_identity


def _host_memory_available() -> int | None:
    """Return fresh physical and Windows commit headroom, failing closed."""
    try:
        import psutil
        available = psutil.virtual_memory().available
        if type(available) is not int or available < 0:
            return None
        if os.name == "nt":
            from .hardware import _windows_commit_available_bytes
            commit = _windows_commit_available_bytes()
            if type(commit) is not int or commit < 0:
                return None
            available = min(available, commit)
        return available
    except (OSError, RuntimeError, ValueError):
        return None


@dataclass(frozen=True)
class MagnitudeRoute:
    model: str
    model_path: Path
    revision: str
    sha256: str
    executable: Path
    installation: Path
    model_store: Path
    cache_root: Path
    port: int
    context: int
    vram_cap_bytes: int
    vram_reserve_mib: int
    gpu_index: int = 0
    kv: str = "magnitude-native"
    host_reserve_bytes: int = 6 * 1024**3

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> MagnitudeRoute | None:
        settings = config.get("magnitude")
        if not isinstance(settings, dict) or settings.get("enabled") is not True:
            return None
        def path(key: str) -> Path:
            value = settings.get(key)
            if not isinstance(value, str) or not Path(value).is_absolute():
                raise ValueError(f"Magnitude {key} must be an absolute path")
            return Path(value)
        model, revision, sha = (settings.get(key) for key in ("model", "revision", "sha256"))
        import re
        if (not isinstance(model, str) or not model or model != model.strip() or "\x00" in model
                or not isinstance(revision, str)
                or not re.fullmatch(r"[a-fA-F0-9]{40}", revision) or not isinstance(sha, str)
                or not re.fullmatch(r"[a-fA-F0-9]{64}", sha)):
            raise ValueError("Magnitude requires exact model identity")
        port, context, cap, reserve = (settings.get(key) for key in (
            "port", "context_tokens", "vram_cap_bytes", "vram_reserve_mib"))
        host_reserve = settings.get("host_reserve_bytes", 6 * 1024**3)
        if (type(host_reserve) is not int or host_reserve <= 0
                or type(port) is not int or not 1 <= port <= 65535 or type(context) is not int or context < 1
                or type(cap) is not int or cap <= 0 or type(reserve) is not int or reserve <= 0
                or type(settings.get("gpu_index", 0)) is not int or settings.get("gpu_index", 0) != 0):
            raise ValueError("Invalid Magnitude capacity configuration")
        model_path, model_store = path("model_path"), path("model_store")
        if not model_path.resolve().is_relative_to(model_store.resolve()):
            raise ValueError("Magnitude model must reside in the configured model store")
        return cls(model, model_path, revision.lower(), sha.lower(), path("executable"),
                   path("installation"), model_store, path("cache_root"), port, context, cap, reserve,
                   host_reserve_bytes=host_reserve)


@dataclass(frozen=True)
class MagnitudeJobBinding:
    """One physical service generation created under one scheduler grant."""

    route: MagnitudeRoute
    grant: NativeCapacityGrant
    service: MagnitudeOwnedService


_CURRENT_MAGNITUDE_JOB: ContextVar[tuple[Any, MagnitudeJobBinding] | None] = ContextVar(
    "current_magnitude_job_binding", default=None)


def current_magnitude_job_binding() -> tuple[Any, MagnitudeJobBinding] | None:
    return _CURRENT_MAGNITUDE_JOB.get()


@contextmanager
def scoped_magnitude_job_binding(binding: tuple[Any, MagnitudeJobBinding] | None) -> Iterator[None]:
    token = _CURRENT_MAGNITUDE_JOB.set(binding)
    try:
        yield
    finally:
        _CURRENT_MAGNITUDE_JOB.reset(token)


class MagnitudeProvider:
    def __init__(self, route: MagnitudeRoute):
        self.route = route
        self.service: MagnitudeOwnedService | None = None
        self.native_id: str | None = None
        self.instance: dict[str, Any] | None = None
        self.grant: Any = None
        self._candidate: dict[str, Any] | None = None
        self._model_stat: tuple[int, ...] | None = None
        self._candidate_files_stat: tuple[tuple[int, ...], ...] | None = None
        self._candidate_runtime_file_stats: tuple[tuple[int, ...], ...] | None = None
        self._execution_proof: dict[str, Any] | None = None
        self._lock = threading.RLock()

    def _host_memory_admitted(self) -> bool:
        available = _host_memory_available()
        return available is not None and available >= self.route.host_reserve_bytes

    def supports(self, model: str) -> bool:
        return model == self.route.model

    def model_digest(self, model: str) -> str | None:
        """Return the verified digest only while the candidate files remain unchanged."""
        with self._lock:
            if not self.supports(model) or self._candidate is None or self._candidate_files_stat is None:
                return None
            try:
                if not self.route.model_path.resolve().is_relative_to(self.route.model_store.resolve()):
                    return None
                paths = (self.route.model_path, self.route.executable, self.route.installation)
                if tuple(model_file_stat_identity(path) for path in paths) != self._candidate_files_stat:
                    return None
                runtime_files = self._candidate.get("runtime_files", [])
                current_runtime = tuple(model_file_stat_identity(Path(row["path"])) for row in runtime_files)
                if current_runtime != self._candidate_runtime_file_stats:
                    return None
            except (OSError, ValueError):
                return None
            digest = self._candidate.get("model_sha256")
            return digest if isinstance(digest, str) and digest == self.route.sha256 else None

    def verify_candidate(self, *, deadline: float, should_stop: Any = None) -> dict[str, Any]:
        """Verify local bytes before acquiring GPU capacity when possible."""
        with self._lock:
            if (should_stop and should_stop()) or time.monotonic() >= deadline:
                raise InterruptedError("Magnitude candidate verification cancelled or expired")
            if not self.route.model_path.resolve().is_relative_to(self.route.model_store.resolve()):
                raise ValueError("Magnitude model must reside in the configured model store")
            paths = (self.route.model_path, self.route.executable, self.route.installation)
            identities = tuple(model_file_stat_identity(path) for path in paths)
            identity = identities[0]
            cache_valid = self._candidate is not None and self._candidate_files_stat == identities
            if cache_valid:
                try:
                    runtime_files = self._candidate.get("runtime_files", [])
                    current_runtime = tuple(model_file_stat_identity(Path(row["path"])) for row in runtime_files)
                    cache_valid = current_runtime == self._candidate_runtime_file_stats
                except (KeyError, OSError, TypeError, ValueError):
                    cache_valid = False
            if not cache_valid:
                candidate = inspect_magnitude_candidate(
                    self.route.model_path, self.route.executable, self.route.installation,
                    revision=self.route.revision, expected_sha256=self.route.sha256,
                    deadline=deadline, should_stop=should_stop)
                if tuple(model_file_stat_identity(path) for path in paths) != identities:
                    raise ValueError("Magnitude candidate changed during verification")
                runtime_files = candidate.get("runtime_files", [])
                runtime_file_stats = tuple(model_file_stat_identity(Path(row["path"])) for row in runtime_files)
                self._candidate, self._model_stat = candidate, identity
                self._candidate_files_stat = identities
                self._candidate_runtime_file_stats = runtime_file_stats
            return dict(self._candidate)

    def listing(self) -> dict[str, Any] | None:
        """Report local file presence without claiming its configured digest was verified."""
        try:
            identity = model_file_stat_identity(self.route.model_path)
            size = identity[2]
            if not self.route.model_path.is_file() or size <= 0:
                return None
        except OSError:
            return None
        return {"name": self.route.model, "installed": True, "backend": "magnitude",
                "size_bytes": size, "context_length": self.route.context,
                "digest": self._candidate.get("model_sha256") if self._candidate and self._model_stat == identity else None}

    def inventory(self) -> dict[str, Any]:
        """Observe only this provider's retained service; never adopt or unload a listener."""
        if not self._lock.acquire(blocking=False):
            return {"complete": False, "models": []}
        try:
            if self.service is None:
                return {"complete": True, "models": []}
            guard = self.service.guard
            if (guard is None or self.instance is None or self.grant is None or not self.grant.valid()
                    or not guard(("127.0.0.1", self.route.port))):
                return {"complete": False, "models": []}
            row = {
                "name": self.route.model, "model": self.route.model, "backend": "magnitude",
                "endpoint_id": guard.instance_id, "digest": self.route.sha256,
                "context_length": self.route.context, "status": "loaded", "placement_observed": False,
            }
            lifecycle = self.instance.get("lifecycle", {})
            device = lifecycle.get("device", {})
            domains = lifecycle.get("allocation", {}).get("memoryDomains", [])
            if isinstance(device, dict) and device.get("backend") == "cuda" and device.get("id"):
                row["placement_observed"] = True
                row["placement_source"] = "magnitude_native_lifecycle"
            if row["placement_observed"] and isinstance(domains, list):
                matches = [domain for domain in domains if isinstance(domain, dict)
                           and domain.get("memoryDomainId") == device.get("id")]
                if len(matches) == 1:
                    values = [matches[0].get(key) for key in ("modelBytes", "contextBytes", "computeBytes", "auxiliaryBytes")]
                    if all(type(value) is int and value >= 0 for value in values):
                        total = sum(value for value in values if isinstance(value, int))
                        if total > 0:
                            row["vram_bytes"] = total
            return {"complete": True, "models": [row]}
        finally:
            self._lock.release()

    def owned_process_identity(self) -> tuple[int, float] | None:
        """Return the retained listener identity for bounded benchmark sampling."""
        if not self._lock.acquire(blocking=False):
            return None
        try:
            guard = self.service.guard if self.service is not None else None
            if guard is None or not guard(("127.0.0.1", self.route.port)):
                return None
            return guard.process.pid, guard.created
        finally:
            self._lock.release()

    def _require_grant(self, model: str, post_unload_admission: Any) -> NativeCapacityGrant:
        grant = current_native_capacity_grant(model)
        if (not self.supports(model) or grant is None or grant.context_tokens != self.route.context
                or grant.kv != self.route.kv or grant.model_budget_bytes > self.route.vram_cap_bytes
                or grant.reserve_bytes != self.route.vram_reserve_mib * 1024**2
                or not grant.valid() or not callable(post_unload_admission)):
            raise PermissionError("Magnitude requires an exact live scheduler grant")
        return grant

    def preflight(self, model: str, *, deadline: float, should_stop: Any,
                  post_unload_admission: Any) -> NativeCapacityGrant:
        """Verify and return this exact candidate grant before evicting resident models."""
        with self._lock:
            grant = self._require_grant(model, post_unload_admission)
            self.verify_candidate(deadline=deadline, should_stop=should_stop)
            if not grant.valid() or time.monotonic() >= deadline or (should_stop and should_stop()):
                raise InterruptedError("Magnitude admission expired during candidate inspection")
            return grant

    def preflight_grant_current(self, model: str, route: MagnitudeRoute, grant: NativeCapacityGrant) -> bool:
        """Recheck the same preflight authority, never substitute a new grant."""
        with self._lock:
            return (self.route is route and self.supports(model)
                    and current_native_capacity_grant(model) is grant and grant.valid())

    def prepare(self, model: str, *, deadline: float, should_stop: Any, post_unload_admission: Any,
                preflight_grant: NativeCapacityGrant | None = None,
                preflight_route: MagnitudeRoute | None = None) -> None:
        with self._lock:
            if self.service is not None:
                raise PermissionError("Magnitude service already owned by another job")
            grant = self._require_grant(model, post_unload_admission)
            if preflight_grant is not None and (grant is not preflight_grant or self.route is not preflight_route):
                raise PermissionError("Magnitude preflight owner changed before preparation")
            decision = post_unload_admission()
            if not isinstance(decision, dict) or decision.get("state") != "admitted":
                raise PermissionError("Magnitude post-unload admission rejected")
            if should_stop and should_stop() or time.monotonic() >= deadline:
                raise InterruptedError("Magnitude preparation cancelled")
            if not self._host_memory_admitted():
                raise PermissionError("Magnitude host memory reserve unavailable")
            candidate = self.verify_candidate(deadline=deadline, should_stop=should_stop)
            if candidate.get("runtime_closure_verified") is not True or not candidate.get("runtime_files"):
                raise PermissionError("Magnitude runtime dependency closure is not verified")
            if (not self._host_memory_admitted() or not grant.valid() or time.monotonic() >= deadline
                    or (should_stop and should_stop())):
                raise InterruptedError("Magnitude admission expired during candidate inspection")
            service = MagnitudeOwnedService(
                executable=self.route.executable, installation=self.route.installation,
                executable_sha256=candidate["executable_sha256"], manifest_sha256=candidate["manifest_sha256"],
                runtime_files=tuple(candidate["runtime_files"]),
                model_store=self.route.model_store, cache_root=self.route.cache_root,
                start_deadline=deadline, should_stop=should_stop,
                model_folder=self.route.model_path.parent, port=self.route.port,
                admission_valid=lambda: grant.valid() and self._host_memory_admitted())
            self.service = service
            self.grant = grant
            try:
                service.start()
                service.wait_listener(deadline=deadline, should_stop=should_stop)
                service.inspect_protocol(deadline=deadline, should_stop=should_stop)
                native_id = service.find_local_model(self.route.model_path, candidate["model_bytes"],
                                                     deadline=deadline, should_stop=should_stop)
                service.configure_context(native_id, self.route.context, deadline=deadline, should_stop=should_stop)
                plan = service.plan_load(native_id, deadline=deadline, should_stop=should_stop)
                self._check_model_unchanged()
                instance = service.ensure_instance(plan, logical_model=model, grant=grant,
                                                   deadline=deadline, should_stop=should_stop)
                self.native_id, self.instance = native_id, instance
            except BaseException:
                self.close()
                raise

    def _check_model_unchanged(self) -> None:
        if self._model_stat != model_file_stat_identity(self.route.model_path):
            raise ValueError("Magnitude model changed after identity verification")

    def request(self, endpoint: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            binding = current_magnitude_job_binding()
            if binding is not None:
                expected_provider, expected = binding
                if (self is not expected_provider or self.route is not expected.route
                        or self.service is not expected.service or self.grant is not expected.grant):
                    return {"success": False, "error": "Magnitude scheduler owner changed before dispatch",
                            "error_code": "magnitude_job_owner_changed", "request_not_sent": True,
                            "operation_not_started": True, "terminal": True, "retryable": False}
            if (not self.supports(str(payload.get("model", ""))) or self.service is None
                    or self.native_id is None or self.instance is None or self.grant is None
                    or not self.grant.valid()):
                return {"success": False, "error": "Magnitude instance is not admitted", "request_not_sent": True,
                        "operation_not_started": True, "terminal": True, "retryable": False}
            try:
                self._check_model_unchanged()
            except (OSError, ValueError):
                return {"success": False, "error": "Magnitude model identity changed", "request_not_sent": True,
                        "operation_not_started": True, "terminal": True, "retryable": False}
            alias, opener = self.native_id, self.service.stream_opener()
        return request_stream(endpoint, payload, alias=alias, context=self.route.context, open_stream=opener, **kwargs)

    def execution_identity(self, model: str, payload: Any = None) -> dict[str, Any] | None:
        """Observe native template and verified GGUF metadata only for the owned ready instance."""
        import hashlib
        from .backend_execution_identity import _file_identity
        from .monotonic_deadline import MonotonicDeadline, current_deadline

        with self._lock:
            if (not self.supports(model) or self.service is None or self.instance is None
                    or self.native_id is None or self.grant is None or not self.grant.valid()
                    or self._candidate is None):
                return None
            try:
                guard = self.service.guard
                if guard is None or not guard(("127.0.0.1", self.route.port)):
                    return None
                if isinstance(payload, dict):
                    options = payload.get("options", {})
                    context = options.get("num_ctx") if isinstance(options, dict) else None
                    if context is not None and (type(context) is not int or not 1 <= context <= self.route.context):
                        return None
                self._check_model_unchanged()
                deadline = current_deadline() or MonotonicDeadline.from_timeout(2.0)
                if self._execution_proof is None:
                    def verified_digest(path: Path, identity: tuple[int, ...]) -> str:
                        if identity != self._model_stat:
                            raise ValueError("Magnitude model identity changed")
                        return self.route.sha256
                    artifact = _file_identity(self.route.model_path, deadline, gguf=True,
                                              verified_digest=verified_digest)
                else:
                    # GGUF metadata is immutable while the checked file identity holds.
                    artifact = {"digest": self._execution_proof["model_digest"],
                                "quantization": self._execution_proof["quantization"],
                                "tokenizer_digest": self._execution_proof["tokenizer_digest"],
                                "size_bytes": self._execution_proof["size_bytes"]}
                # Native properties can change within the same owned process.
                props = self.service.model_properties(self.native_id, deadline=deadline.deadline)
                if (self.service.guard is not guard or not self.grant.valid()
                        or not guard(("127.0.0.1", self.route.port))):
                    return None
                self._check_model_unchanged()
                device = self.instance.get("lifecycle", {}).get("device", {})
                if (Path(props.get("model_path", "")).resolve() != self.route.model_path.resolve()
                        or props.get("model_size_bytes") != self._candidate["model_bytes"]
                        or not isinstance(props.get("chat_template"), str) or not props["chat_template"]
                        or not isinstance(props.get("build_info"), str) or not props["build_info"]
                        or device.get("backend") != "cuda" or not isinstance(device.get("id"), str)
                        or artifact["digest"] != self.route.sha256):
                    return None
                self._execution_proof = {
                    "model": model, "model_digest": artifact["digest"], "provider": "magnitude",
                    "quantization": artifact["quantization"], "tokenizer_digest": artifact["tokenizer_digest"],
                    "template_digest": hashlib.sha256(props["chat_template"].encode()).hexdigest(),
                    "runtime_version": props["build_info"] + ":sha256:" + self._candidate["executable_sha256"],
                    "device_kind": "gpu", "device": device["id"],
                    "device_observation": "owned_ready_instance_at_creation",
                    "max_context_tokens": self.route.context, "model_path": str(self.route.model_path.resolve()),
                    "size_bytes": artifact["size_bytes"], "served_model": self.native_id,
                    "identity_source": "owned_magnitude_native_properties_and_verified_gguf",
                }
                return dict(self._execution_proof)
            except (OSError, ValueError, RuntimeError, TimeoutError, KeyError, TypeError):
                return None

    def unload(self, row: dict[str, Any], *, deadline: float | None = None, should_stop: Any = None) -> bool:
        """Stop only the retained service matching a fresh inventory identity."""
        with self._lock:
            if (should_stop and should_stop()) or (deadline is not None and time.monotonic() >= deadline):
                return False
            snapshot = self.inventory()
            rows = snapshot.get("models", [])
            keys = ("name", "model", "backend", "endpoint_id", "digest")
            if (snapshot.get("complete") is not True or len(rows) != 1
                    or any(not row.get(key) or row.get(key) != rows[0].get(key) for key in keys)):
                return False
            timeout = 10.0 if deadline is None else min(10.0, deadline - time.monotonic())
            if timeout <= 0 or (should_stop and should_stop()):
                return False
            try:
                self.close(timeout=timeout)
            except (OSError, RuntimeError, TimeoutError):
                return False
            return self.service is None

    def capture_job_cleanup(self, route: MagnitudeRoute, grant: NativeCapacityGrant) -> tuple[bool, MagnitudeJobBinding | None]:
        """After preparation, distinguish a proven empty provider from its exact owned service."""
        with self._lock:
            if self.route is not route:
                return False, None
            if self.service is None and self.grant is None and self.instance is None and self.native_id is None:
                return True, None
            if self.service is not None and self.grant is grant:
                return True, MagnitudeJobBinding(route, grant, self.service)
            return False, None

    def close_job_cleanup(self, binding: MagnitudeJobBinding) -> bool:
        """Never close a replacement service or grant, even for the same logical model."""
        with self._lock:
            if (self.route is not binding.route or self.grant is not binding.grant
                    or self.service is not binding.service):
                return False
            self.close()
            return self.service is None and self.grant is None

    def close(self, *, timeout: float = 10.0) -> None:
        with self._lock:
            if self.service is not None:
                self.service.close(timeout=timeout)
            self.service = self.native_id = self.instance = self.grant = None
            self._execution_proof = None
