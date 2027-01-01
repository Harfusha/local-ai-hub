from __future__ import annotations

import copy
import math
import threading
import time
from typing import Any, Mapping, cast

from .model_policy import ModelExecutionPolicy
from .ollama import ModelPreparationCancelled, OllamaRuntime
from .ollama_models import ManagedNativeModelNotSelected, ModelPreparationAdmissionRejected, ModelPreparationNotStarted
from .managed_routes import runtime_native_scope_rejection


class _HandoffCancelled(Exception):
    pass


class _CPUDispatchRejected(RuntimeError):
    def result(self) -> dict[str, Any]:
        from .execution_admission import capability_rejection
        return capability_rejection(str(self))


class _IdentityDispatchRejected(RuntimeError):
    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__("model identity rejected before handoff")
        self.result = result


def _foreground_identity(models: Mapping[str, Any]) -> str:
    for role in ("primary", "general", "fast_code"):
        value = models.get(role)
        if isinstance(value, str) and value.strip() == value and value and "\x00" not in value:
            return value
    return ""


def configured_sidecar_model(config: Mapping[str, Any]) -> str:
    settings = config.get("smart_ollama", {})
    models = config.get("models", {})
    if not isinstance(settings, Mapping) or not isinstance(models, Mapping) or settings.get("enabled") is not True:
        return ""
    model = settings.get("model")
    if not isinstance(model, str) or not model.strip():
        return ""
    return model.strip() if model.strip() != _foreground_identity(models) else ""


class TieredOllamaRuntime:
    """Route smart models through a Hub-owned Ollama sidecar.

    The external runtime stays user-managed. This facade owns only the smart
    runtime and serializes model residency across both endpoints.
    """

    supports_task_strategy_routing = True

    def __init__(
        self,
        config: dict[str, Any],
        *,
        fast_runtime: Any | None = None,
        smart_runtime: Any | None = None,
    ) -> None:
        self.config = config
        self.policy = ModelExecutionPolicy(config)
        self.fast = fast_runtime or OllamaRuntime(config)
        self.smart = smart_runtime or OllamaRuntime(self._smart_config(), managed_name="ollama-smart")
        self._supports_http_attempt_telemetry = all(
            getattr(runtime, "_supports_http_attempt_telemetry", False) is True
            for runtime in (self.fast, self.smart)
        )
        self._lock = threading.RLock()
        self._handoff_count = 0
        self._unload_failures = 0
        self._last_handoff_error: str | None = None
        self._active_endpoint: str | None = None
        # Dispatch evidence only. CPU/RAM ownership remains in the scheduler.
        self._cpu_dispatch: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}
        self._hub_models = {str(model) for model in config.get("models", {}).values() if str(model or "")}
        llama_models = config.get("llama_cpp", {}).get("models", {})
        if isinstance(llama_models, dict):
            for key, value in llama_models.items():
                if key:
                    self._hub_models.add(str(key))
                if isinstance(value, dict):
                    for field in ("served_model", "served_id", "model", "name"):
                        if value.get(field):
                            self._hub_models.add(str(value[field]))

    def _smart_config(self) -> dict[str, Any]:
        smart_cfg = self.config.get("smart_ollama", {})
        cfg = copy.deepcopy(self.config)
        # Only the fast runtime owns the native Basalt router. A second
        # sidecar must never start another copy of the same pack.
        cfg["basalt"] = {**cfg.get("basalt", {}), "enabled": False}
        # Magnitude also has a single scheduler-owned service and grant.
        if "magnitude" in cfg:
            cfg["magnitude"] = {**cfg.get("magnitude", {}), "enabled": False}
        cfg.setdefault("server", {})["ollama_url"] = str(smart_cfg.get("url", "http://127.0.0.1:11437")).rstrip("/")
        cfg.setdefault("headless", {})["autostart_ollama"] = True
        cfg.setdefault("scheduler", {})["max_parallel"] = 1
        cfg["scheduler"]["max_loaded_models"] = 1
        ollama = cfg.setdefault("ollama", {})
        ollama["num_parallel"] = max(1, int(smart_cfg.get("num_parallel", 1)))
        ollama["keep_alive"] = str(smart_cfg.get("keep_alive", "10m"))
        ollama["flash_attention"] = bool(smart_cfg.get("flash_attention", True))
        ollama["kv_cache_type"] = "q4_0"
        ollama["startup_timeout_seconds"] = float(smart_cfg.get("startup_timeout_seconds", 30))
        model = self._sidecar_model()
        if model:
            cfg.setdefault("models", {})["heavy_code"] = model
            cfg["models"]["reasoning"] = model
        execution = cfg.setdefault("model_execution", {}).setdefault("smart", {})
        context = max(4096, int(smart_cfg.get("context_length", 32768)))
        execution["context_tokens"] = context
        execution["large_context_tokens"] = context
        execution["max_context_tokens"] = context
        execution["parallel"] = 1
        return cfg

    def _sidecar_model(self) -> str:
        # A separate runtime is opt-in by model identity. Task-role aliases
        # must not silently select a second model or process.
        return configured_sidecar_model(self.config)

    def _runtime_for_model(self, model: str, task_strategy: str | None = None) -> tuple[str, Any, Any]:
        basalt = getattr(self.fast, "basalt", None)
        if basalt is not None and basalt.supports(model):
            return "fast", self.fast, self.smart
        magnitude = getattr(self.fast, "magnitude", None)
        if magnitude is not None and magnitude.supports(model):
            return "fast", self.fast, self.smart
        # A task strategy changes request options, never the physical provider
        # owning a model identity. The sidecar may not have arbitrary models.
        config = self.config
        models = config.get("models", {})
        primary = _foreground_identity(models) if isinstance(models, Mapping) else ""
        smart_model = self._sidecar_model()
        if model and model == smart_model and model != primary:
            return "smart", self.smart, self.fast
        return "fast", self.fast, self.smart

    def managed_vision_candidate(self, model: str) -> dict[str, Any] | None:
        """Resolve managed vision identity from the runtime that owns the model."""
        _, owner, _ = self._runtime_for_model(model)
        candidate = getattr(owner, "managed_vision_candidate", None)
        return candidate(model) if callable(candidate) else None

    def _managed_vision_identity(self, model: str, *, require_explicit_load: bool = False) -> tuple[Any, ...] | None:
        """Verify the current generation through the runtime that owns the model."""
        _, owner, _ = self._runtime_for_model(model)
        verify = getattr(owner, "_managed_vision_identity", None)
        if not callable(verify):
            return None
        try:
            identity = verify(model, require_explicit_load=require_explicit_load)
        except Exception:
            return None
        if self._runtime_for_model(model)[1] is not owner:
            return None
        return identity if identity else None

    def managed_vision_preflight(self, model: str, candidate: dict[str, Any], **kwargs: Any) -> dict[str, Any] | None:
        """Keep managed vision preflight on same selected runtime as candidate resolution."""
        _, owner, _ = self._runtime_for_model(model)
        preflight = getattr(owner, "managed_vision_preflight", None)
        if not callable(preflight):
            return {
                "success": False,
                "error_code": "managed_vision_preflight_unavailable",
                "error": "The selected vision runtime cannot verify managed model identity.",
                "operation_not_started": True,
                "request_not_sent": True,
                "terminal": True,
                "retryable": False,
            }
        result = preflight(model, candidate, **kwargs)
        if self._runtime_for_model(model)[1] is not owner:
            return {
                "success": False,
                "error_code": "managed_vision_owner_changed",
                "error": "The selected vision runtime changed during preflight.",
                "operation_not_started": True,
                "request_not_sent": True,
                "terminal": True,
                "retryable": False,
            }
        return result

    @property
    def magnitude(self) -> Any:
        """The facade exposes the existing fast owner, never a second service."""
        return getattr(self.fast, "magnitude", None)

    def residency_route_key(self, model: str, task_strategy: str | None) -> str | None:
        """Coalesce only proven same-runner, equal-context foreground strategies."""
        if task_strategy not in {"fast", "smart"}:
            return None
        # Strategy compatibility depends on the physical runner and its
        # residency settings, even when only primary is configured.
        if self._runtime_for_model(model, "fast")[1] is not self._runtime_for_model(model, "smart")[1]:
            return None
        fast = self.policy.profile(model, task_strategy="fast", resource_device="cpu")
        smart = self.policy.profile(model, task_strategy="smart", resource_device="cpu")
        if (fast.num_ctx, fast.max_ctx, fast.parallel_limit, fast.prompt_budget_tokens) != (
            smart.num_ctx, smart.max_ctx, smart.parallel_limit, smart.prompt_budget_tokens
        ):
            return None
        # Equal measured default/max alone is insufficient if configured
        # expansion thresholds or context reserves differ.
        keys = ("context_tokens", "large_context_tokens", "max_context_tokens", "context_reserve_tokens", "parallel")
        if any(self.policy._tier_cfg("fast").get(key) != self.policy._tier_cfg("smart").get(key) for key in keys):
            return None
        return "shared-foreground:fast"

    def adaptive_moe_fit_for_model(self, model: str, *, task_strategy: str | None = None) -> bool:
        _, runtime, _ = self._runtime_for_model(model, task_strategy)
        provider = getattr(runtime, "adaptive_moe_fit_for_model", None)
        try:
            return provider(model, task_strategy=task_strategy) is True if callable(provider) else False
        except Exception:
            return False

    def cpu_route_device_for_model(self, model: str) -> str | None:
        """Expose only the selected physical provider's guaranteed CPU route."""
        _, target, _ = self._runtime_for_model(model)
        reader = getattr(target, "cpu_route_device_for_model", None)
        return reader(model) if callable(reader) else None

    def cpu_memory_estimate_for_model(
        self, model: str, context_tokens: int, *, deadline: float | None = None,
    ) -> dict[str, int] | None:
        """Keep CPU admission on the same provider as the eventual dispatch."""
        _, target, _ = self._runtime_for_model(model)
        reader = getattr(target, "cpu_memory_estimate_for_model", None)
        return reader(model, context_tokens, deadline=deadline) if callable(reader) else None

    def moe_replan_reserve_mib(self, model: str) -> int | None:
        _, target, _ = self._runtime_for_model(model)
        reader = getattr(target, "moe_replan_reserve_mib", None)
        return reader(model) if callable(reader) else None

    def moe_ram_replan_budget(self, model: str) -> dict[str, Any] | None:
        _, target, _ = self._runtime_for_model(model)
        reader = getattr(target, "moe_ram_replan_budget", None)
        return reader(model) if callable(reader) else None

    def moe_gpu_replan_enabled(self, model: str) -> bool:
        _, target, _ = self._runtime_for_model(model)
        reader = getattr(target, "moe_gpu_replan_enabled", None)
        return reader(model) is True if callable(reader) else False

    def replan_moe_model(self, model: str, *, post_unload_admission: Any,
                         should_stop: Any, deadline: float | None = None,
                         task_strategy: str | None = None) -> list[str]:
        failure = self._acquire_request_lock(should_stop, deadline)
        if failure is not None:
            raise ModelPreparationCancelled("MoE replan cancelled", operation_not_started=True)
        try:
            _, target, _ = self._runtime_for_model(model)
            replan = getattr(target, "replan_moe_model", None)
            if not callable(replan):
                raise ModelPreparationNotStarted("native MoE replan unavailable")
            return replan(model, post_unload_admission=post_unload_admission,
                          should_stop=should_stop, deadline=deadline, task_strategy=task_strategy)
        finally:
            self._lock.release()

    def native_ollama_metadata(self, model: str, endpoint: str, *, timeout: float,
                               deadline: float | None = None, tier: str | None = None) -> dict[str, Any]:
        if tier is None:
            _, runtime, _ = self._runtime_for_model(model)
        elif tier in {"fast", "smart"}:
            runtime = self.fast if tier == "fast" else self.smart
        else:
            return {"error": "unknown Ollama tier"}
        reader = getattr(runtime, "native_ollama_metadata", None)
        if not callable(reader):
            return {"error": "native Ollama metadata unavailable"}
        return reader(model, endpoint, timeout=timeout, deadline=deadline)

    def model_digest(self, model: str, *, force_refresh: bool = False, single_attempt: bool = False,
                     native_ollama: bool = False) -> str | None:
        """Read identity from the serving tier without initiating a handoff."""
        _, runtime, _ = self._runtime_for_model(model)
        reader = getattr(runtime, "model_digest", None)
        if not callable(reader):
            return None
        if native_ollama:
            if not isinstance(runtime, OllamaRuntime):
                return None
            return reader(model, force_refresh=force_refresh, single_attempt=single_attempt, native_ollama=True)
        options = {"force_refresh": True} if force_refresh else {}
        if single_attempt and isinstance(runtime, OllamaRuntime):
            options["single_attempt"] = True
        return reader(model, **options)

    def resident_model_digest(self, model: str, *, task_strategy: str | None = None) -> str | None:
        """Check the selected resident route once, without retrying metadata reads."""
        _, runtime, _ = self._runtime_for_model(model, task_strategy)
        reader = getattr(runtime, "model_digest", None)
        if not callable(reader):
            return None
        if isinstance(runtime, OllamaRuntime):
            return reader(model, force_refresh=True, single_attempt=True)
        return reader(model, force_refresh=True)

    def _recheck_expected_model_digest(
        self, endpoint: str, payload: dict[str, Any] | None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        model = payload.get("model") if isinstance(payload, dict) else None
        if not isinstance(model, str) or not model.strip():
            return None, {
                "success": False, "error_code": "model_identity_unknown", "status_code": 503,
                "error": "the selected model runtime cannot verify identity without a model name",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        _tier, runtime, _peer = self._runtime_for_model(model)
        checker = getattr(runtime, "_recheck_expected_model_digest", None)
        if not callable(checker):
            return None, {
                "success": False, "error_code": "model_identity_unknown", "status_code": 503,
                "error": "the selected provider cannot verify the current model digest",
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        return checker(endpoint, payload)

    def model_listing_digest(self, model: str) -> str | None:
        """Expose a listing digest only from the tier selected for this identity."""
        _tier, runtime, _peer = self._runtime_for_model(model)
        reader = getattr(runtime, "model_listing_digest", None)
        return reader(model) if callable(reader) else None

    def execution_identity(self, model: str, *, provider: str, payload: Any = None) -> dict[str, Any] | None:
        _, runtime, _ = self._runtime_for_model(model)
        reader = getattr(runtime, "execution_identity", None)
        return reader(model, provider=provider, payload=payload) if callable(reader) else None

    @staticmethod
    def _details(runtime: Any, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        try:
            rows = runtime.loaded_model_details(force_refresh=force_refresh)
        except TypeError:
            try:
                rows = runtime.loaded_model_details()
            except Exception:
                return []
        except Exception:
            return []
        return [row for row in rows if isinstance(row, dict)]

    @staticmethod
    def _inventory(runtime: Any, *, deadline: float | None = None) -> list[dict[str, Any]]:
        reader = getattr(runtime, "loaded_model_inventory", None)
        if not callable(reader):
            raise RuntimeError("peer runtime has no strict loaded-model inventory")
        snapshot = reader(force_refresh=True, deadline=deadline)
        if not isinstance(snapshot, dict) or snapshot.get("complete") is not True:
            raise RuntimeError("peer runtime inventory incomplete")
        backends = snapshot.get("backends")
        if not isinstance(backends, dict) or any(
            not isinstance(details, dict)
            or details.get("complete") is not True
            or not isinstance(details.get("endpoints"), dict)
            or any(state != "complete" for state in details["endpoints"].values())
            for details in backends.values()
        ):
            raise RuntimeError("peer runtime endpoint inventory incomplete")
        rows = snapshot.get("models")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("peer runtime inventory malformed")
        return rows

    @staticmethod
    def _check_handoff(should_stop: Any, deadline: float) -> None:
        try:
            if callable(should_stop) and should_stop():
                raise _HandoffCancelled("request cancelled during model handoff")
        except _HandoffCancelled:
            raise
        except Exception as exc:
            raise _HandoffCancelled("request cancellation check failed") from exc
        if time.monotonic() >= deadline:
            raise TimeoutError("model handoff deadline expired")

    def _unload_peer(self, peer: Any, *, deadline: float, should_stop: Any = None) -> None:
        self._check_handoff(should_stop, deadline)
        rows = self._inventory(peer, deadline=deadline)
        self._check_handoff(should_stop, deadline)
        foreign = [str(row.get("name", "")) for row in rows if str(row.get("name", "")) not in self._hub_models]
        if foreign:
            self._last_handoff_error = f"peer runtime holds externally managed model: {foreign[0]}"
            raise RuntimeError(self._last_handoff_error)
        owns_row = getattr(peer, "owns_inventory_row", None)
        def confirmed_owned(row: dict[str, Any]) -> bool:
            try:
                return callable(owns_row) and owns_row(row) is True
            except (OSError, RuntimeError, ValueError):
                return False

        if any(not confirmed_owned(row) for row in rows):
            self._last_handoff_error = "peer runtime contains models without confirmed Hub ownership"
            raise RuntimeError(self._last_handoff_error)
        for row in rows:
            self._check_handoff(should_stop, deadline)
            if not confirmed_owned(row):
                raise RuntimeError("peer runtime ownership changed before unload")
            model = str(row.get("name", "") or "")
            unload_inventory_row = getattr(peer, "unload_inventory_model", None)
            try:
                unloaded = (
                    unload_inventory_row(row, deadline=deadline, **({"should_stop": should_stop} if should_stop is not None else {}))
                    if callable(unload_inventory_row) and row.get("backend") else peer.unload_model(model)
                )
            except Exception as exc:
                unloaded = False
                self._last_handoff_error = f"cannot unload {model} from peer runtime: {type(exc).__name__}"
            if model and not unloaded:
                self._check_handoff(should_stop, deadline)
                self._unload_failures += 1
                self._last_handoff_error = self._last_handoff_error or f"cannot unload {model} from peer runtime"
                raise RuntimeError(self._last_handoff_error)

    def _handoff(self, name: str, target: Any, peer: Any, *, should_stop: Any = None, deadline: float | None = None) -> None:
        timeout = max(0.1, float(self.config.get("smart_ollama", {}).get("handoff_timeout_seconds", 10)))
        handoff_deadline = time.monotonic() + timeout
        deadline = min(deadline, handoff_deadline) if deadline is not None else handoff_deadline
        self._unload_peer(peer, deadline=deadline, should_stop=should_stop)
        while True:
            self._check_handoff(should_stop, deadline)
            if not self._inventory(peer, deadline=deadline):
                break
            if time.monotonic() >= deadline:
                self._unload_failures += 1
                self._last_handoff_error = "peer runtime remained loaded after handoff deadline"
                raise RuntimeError(self._last_handoff_error)
            time.sleep(0.05)
        self._check_handoff(should_stop, deadline)
        if not target.ensure_running():
            self._last_handoff_error = f"{name} runtime unavailable"
            raise RuntimeError(self._last_handoff_error)
        self._handoff_count += 1
        self._last_handoff_error = None
        self._active_endpoint = name

    def _cpu_dispatch_current(self, name: str, target: Any, model: str, payload: Mapping[str, Any]) -> bool:
        from .model_capability_matrix import execution_settings_identity

        entry = self._cpu_dispatch.get((name, model))
        if entry is None or entry[0] is not target:
            return False
        resource = entry[1]
        options = payload.get("options", {})
        prepared_payload = resource.get("payload")
        prepared_options = prepared_payload.get("options", {}) if isinstance(prepared_payload, Mapping) else {}
        if (not isinstance(options, Mapping) or payload.get("model") != model
                or type(options.get("num_gpu")) is not int or options["num_gpu"] != 0
                or type(options.get("num_thread")) is not int or options["num_thread"] != resource.get("cpu_threads")
                or type(options.get("num_ctx")) is not int or options["num_ctx"] != prepared_options.get("num_ctx")
                or type(options.get("num_predict")) is not int or options["num_predict"] < 1
                or execution_settings_identity(payload) != resource.get("execution_settings_hash")):
            return False
        if resource.get("route_kind") == "runtime_cpu":
            digest = resource.get("model_digest")
            model_size = resource.get("model_size_bytes")
            required_memory = resource.get("required_memory_bytes")
            admitted_output = prepared_options.get("num_predict")
            return (
                resource.get("provider") == "ollama"
                and resource.get("device_kind") == "cpu"
                and (digest is None or (
                    isinstance(digest, str) and len(digest) == 64
                    and all(character in "0123456789abcdef" for character in digest.lower())
                ))
                and type(model_size) is int and model_size > 0
                and type(required_memory) is int and required_memory >= model_size
                and type(resource.get("cpu_threads")) is int
                and 1 <= resource["cpu_threads"] <= 256
                and isinstance(prepared_payload, Mapping)
                and isinstance(prepared_options, Mapping)
                and prepared_payload.get("model") == model
                and type(prepared_options.get("num_gpu")) is int and prepared_options["num_gpu"] == 0
                and type(prepared_options.get("num_thread")) is int
                and prepared_options["num_thread"] == resource["cpu_threads"]
                and type(prepared_options.get("num_ctx")) is int and prepared_options["num_ctx"] > 0
                and type(admitted_output) is int and admitted_output > 0
                and options["num_predict"] <= admitted_output
                and execution_settings_identity(prepared_payload) == resource.get("execution_settings_hash")
            )
        if resource.get("route_kind") != "managed_native_cpu":
            return False
        identity_reader = getattr(target, "execution_identity", None)
        identity = identity_reader(model, provider="llama.cpp-cpu", payload=payload) if callable(identity_reader) else None
        return (
            resource.get("provider") == "llama.cpp-cpu"
            and resource.get("device_kind") == "cpu"
            and isinstance(identity, Mapping)
            and all(identity.get(key) == resource.get(key) for key in (
                "model", "model_digest", "provider", "device", "device_kind", "runtime_version",
                "provider_settings_hash", "cpu_threads",
            ))
            and options.get("native_backend_settings_hash") == resource.get("provider_settings_hash")
            and type(identity.get("max_context_tokens")) is int
            and options["num_ctx"] <= identity["max_context_tokens"]
            and type(identity.get("allocated_context_tokens")) is int
            and options["num_ctx"] <= identity["allocated_context_tokens"]
        )

    def _target(self, model: str, *, payload: Mapping[str, Any] | None = None,
                task_strategy: str | None = None,
                should_stop: Any = None, deadline: float | None = None) -> tuple[Any, str]:
        name, target, peer = self._runtime_for_model(model, task_strategy)
        if isinstance(payload, Mapping) and "expected_model_digest" in payload:
            checker = getattr(target, "_recheck_expected_model_digest", None)
            if not callable(checker) and callable(getattr(target, "model_digest", None)):
                checker = lambda endpoint, body: OllamaRuntime._recheck_expected_model_digest(target, endpoint, body)
            if not callable(checker):
                raise _IdentityDispatchRejected({
                    "success": False, "error_code": "model_identity_unknown", "status_code": 503,
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False,
                })
            from .monotonic_deadline import MonotonicDeadline, deadline_scope
            from contextlib import nullcontext
            with (deadline_scope(MonotonicDeadline.from_deadline(deadline)) if deadline is not None else nullcontext()):
                _, error = checker("/api/chat", dict(payload))
            if error is not None:
                raise _IdentityDispatchRejected(error)
        options = payload.get("options", {}) if isinstance(payload, Mapping) else {}
        if isinstance(options, Mapping) and options.get("num_gpu") == 0:
            self._check_handoff(should_stop, deadline if deadline is not None else float("inf"))
            if not self._cpu_dispatch_current(name, target, model, payload):
                raise _CPUDispatchRejected("CPU dispatch requires a current scheduler resource admission.")
            return target, name
        self._cpu_dispatch.clear()
        self._handoff(name, target, peer, should_stop=should_stop, deadline=deadline)
        return target, name

    def _magnitude_predispatch_rejection(self, model: str, endpoint: str, payload: Any, *,
                                         should_stop: Any, deadline: float | None) -> dict[str, Any] | None:
        from .magnitude_transport import predispatch_rejection
        rejection = predispatch_rejection(self, model, endpoint, payload)
        if rejection is None:
            return None
        # A cancelled/expired call keeps the same pre-handoff result and never
        # acquires the tier lock just to reject an unsupported dialect.
        try:
            if callable(should_stop) and should_stop():
                return {"success": False, "preempted": True, "error": "request cancelled while waiting for model handoff"}
        except Exception:
            return {"success": False, "preempted": True, "error": "request cancellation check failed"}
        if deadline is not None and deadline <= time.monotonic():
            return {"success": False, "timed_out": True, "error": "model handoff deadline expired"}
        return rejection

    def _acquire_request_lock(self, should_stop: Any, deadline: float | None) -> dict[str, Any] | None:
        while True:
            try:
                if callable(should_stop) and should_stop():
                    return {"success": False, "preempted": True, "error": "request cancelled while waiting for model handoff"}
            except Exception:
                return {"success": False, "preempted": True, "error": "request cancellation check failed"}
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return {"success": False, "timed_out": True, "error": "model handoff deadline expired"}
            if self._lock.acquire(timeout=0.05 if remaining is None else min(0.05, remaining)):
                return None

    def request(self, endpoint: str, payload: dict[str, Any] | None = None, timeout: float | None = None, *,
                should_stop: Any = None, deadline: float | None = None,
                on_request_attempt: Any | None = None,
                task_strategy: str | None = None, single_attempt: bool = False) -> dict[str, Any]:
        limits = {"should_stop": should_stop, "deadline": deadline} if should_stop is not None or deadline is not None else {}
        if single_attempt:
            limits["single_attempt"] = True
        if endpoint in {"/api/show", "/api/tags", "/api/version", "/api/ps"}:
            name = (payload or {}).get("model", (payload or {}).get("name"))
            runtime = self._runtime_for_model(name, task_strategy)[1] if isinstance(name, str) and name else self.fast
            return runtime.request(endpoint, payload, timeout, **limits)
        model = str((payload or {}).get("model", ""))
        if not model:
            attempt_telemetry = (
                {"on_request_attempt": on_request_attempt}
                if callable(on_request_attempt)
                and getattr(self.fast, "_supports_http_attempt_telemetry", False) is True
                else {}
            )
            return self.fast.request(endpoint, payload, timeout, **limits, **attempt_telemetry)
        if endpoint in {"/api/generate", "/api/chat"} and (rejection := runtime_native_scope_rejection(getattr(self, "config", {}), self, model)):
            return rejection
        effective_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None and timeout is not None else deadline if deadline is not None else time.monotonic() + timeout if timeout is not None else None
        if rejection := self._magnitude_predispatch_rejection(model, endpoint, payload, should_stop=should_stop, deadline=effective_deadline):
            return {**rejection, "operation_not_started": True, "terminal": True, "retryable": False}
        failure = self._acquire_request_lock(should_stop, effective_deadline)
        if failure is not None:
            return {**failure, "operation_not_started": True, "terminal": True, "retryable": False}
        try:
            try:
                target, _ = self._target(model, payload=payload, task_strategy=task_strategy,
                                         should_stop=should_stop, deadline=effective_deadline)
            except _IdentityDispatchRejected as exc:
                return exc.result
            except _CPUDispatchRejected as exc:
                return exc.result()
            except _HandoffCancelled as exc:
                return {"success": False, "preempted": True, "error": str(exc), "operation_not_started": True}
            except TimeoutError as exc:
                return {"success": False, "timed_out": True, "error": str(exc)}
            except RuntimeError as exc:
                return {"error": str(exc), "retryable": True}
            remaining = None if effective_deadline is None else effective_deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return {"success": False, "timed_out": True, "error": "model handoff deadline expired", "operation_not_started": True}
            target_timeout = min(timeout, remaining) if timeout is not None and remaining is not None else remaining if remaining is not None else timeout
            if effective_deadline is not None:
                limits["deadline"] = effective_deadline
            attempt_telemetry = (
                {"on_request_attempt": on_request_attempt}
                if callable(on_request_attempt)
                and getattr(target, "_supports_http_attempt_telemetry", False) is True
                else {}
            )
            strategy = {"task_strategy": task_strategy} if task_strategy is not None else {}
            return target.request(endpoint, payload, target_timeout, **limits, **attempt_telemetry, **strategy)
        finally:
            self._lock.release()

    def request_stream(
        self,
        endpoint: str,
        payload: dict[str, Any] | None,
        on_chunk: Any,
        timeout: float | None = None,
        *,
        on_thinking: Any | None = None,
        should_stop: Any | None = None,
        deadline: float | None = None,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None,
        force_ollama: bool = False,
    ) -> dict[str, Any]:
        if endpoint in {"/api/show", "/api/tags", "/api/version", "/api/ps"}:
            return self.request(endpoint, payload, timeout, should_stop=should_stop, deadline=deadline,
                                task_strategy=task_strategy)
        cancellation = {"should_stop": should_stop, "deadline": deadline} if should_stop is not None or deadline is not None else {}
        model = str((payload or {}).get("model", ""))
        if not model:
            attempt_telemetry = (
                {"on_request_attempt": on_request_attempt}
                if callable(on_request_attempt)
                and getattr(self.fast, "_supports_http_attempt_telemetry", False) is True
                else {}
            )
            return self.fast.request_stream(
                endpoint, payload, on_chunk, timeout, on_thinking=on_thinking,
                **cancellation, **attempt_telemetry,
                **({"task_strategy": task_strategy} if task_strategy is not None else {}),
            )
        lock_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None and timeout is not None else deadline if deadline is not None else time.monotonic() + timeout if timeout is not None else None
        if endpoint in {"/api/generate", "/api/chat"} and (rejection := runtime_native_scope_rejection(getattr(self, "config", {}), self, model)):
            from .execution_admission import explicit_ollama_qualification_matches
            if not (force_ollama and isinstance(payload, dict) and explicit_ollama_qualification_matches(endpoint, payload)):
                return rejection
        if not force_ollama and (rejection := self._magnitude_predispatch_rejection(model, endpoint, payload, should_stop=should_stop, deadline=lock_deadline)):
            return rejection
        failure = self._acquire_request_lock(should_stop, lock_deadline)
        if failure is not None:
            return failure
        try:
            if callable(should_stop) and should_stop():
                return {"success": False, "preempted": True, "error": "request cancelled before model handoff"}
            try:
                target, _ = self._target(model, payload=payload, task_strategy=task_strategy,
                                         should_stop=should_stop, deadline=lock_deadline)
            except _IdentityDispatchRejected as exc:
                return exc.result
            except _CPUDispatchRejected as exc:
                return exc.result()
            except _HandoffCancelled as exc:
                return {"success": False, "preempted": True, "error": str(exc)}
            except TimeoutError as exc:
                return {"success": False, "timed_out": True, "error": str(exc)}
            except RuntimeError as exc:
                return {"error": str(exc), "retryable": True}
            if callable(should_stop) and should_stop():
                return {"success": False, "preempted": True, "error": "request cancelled during model handoff"}
            remaining = None if lock_deadline is None else lock_deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return {"success": False, "timed_out": True, "error": "model handoff deadline expired"}
            target_timeout = min(timeout, remaining) if timeout is not None and remaining is not None else timeout
            attempt_telemetry = (
                {"on_request_attempt": on_request_attempt}
                if callable(on_request_attempt)
                and getattr(target, "_supports_http_attempt_telemetry", False) is True
                else {}
            )
            if force_ollama and not isinstance(target, OllamaRuntime):
                return {"success": False, "operation_not_started": True,
                        "error": "selected tier cannot dispatch native Ollama"}
            return target.request_stream(
                endpoint, payload, on_chunk, target_timeout, on_thinking=on_thinking,
                **cancellation, **attempt_telemetry,
                **({"force_ollama": True} if force_ollama else {}),
                **({"task_strategy": task_strategy} if task_strategy is not None else {}),
            )
        finally:
            self._lock.release()

    def request_interruptible(
        self,
        endpoint: str,
        payload: dict[str, Any] | None,
        should_stop: Any,
        *,
        timeout: float | None = None,
        deadline: float | None = None,
        on_request_attempt: Any | None = None,
        task_strategy: str | None = None,
    ) -> dict[str, Any]:
        if endpoint in {"/api/show", "/api/tags", "/api/version", "/api/ps"}:
            return self.request(endpoint, payload, timeout, should_stop=should_stop, deadline=deadline,
                                task_strategy=task_strategy)
        model = str((payload or {}).get("model", ""))
        lock_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None and timeout is not None else deadline if deadline is not None else time.monotonic() + timeout if timeout is not None else None
        if endpoint in {"/api/generate", "/api/chat"} and (rejection := runtime_native_scope_rejection(getattr(self, "config", {}), self, model)):
            return rejection
        if rejection := self._magnitude_predispatch_rejection(model, endpoint, payload, should_stop=should_stop, deadline=lock_deadline):
            return rejection
        failure = self._acquire_request_lock(should_stop, lock_deadline)
        if failure is not None:
            return failure
        try:
            if callable(should_stop) and should_stop():
                return {"success": False, "preempted": True, "error": "request cancelled before model handoff"}
            try:
                target, _ = self._target(model, payload=payload, task_strategy=task_strategy,
                                         should_stop=should_stop, deadline=lock_deadline)
            except _IdentityDispatchRejected as exc:
                return exc.result
            except _CPUDispatchRejected as exc:
                return exc.result()
            except _HandoffCancelled as exc:
                return {"success": False, "preempted": True, "error": str(exc)}
            except TimeoutError as exc:
                return {"success": False, "timed_out": True, "error": str(exc)}
            except RuntimeError as exc:
                return {"error": str(exc), "retryable": True}
            if callable(should_stop) and should_stop():
                return {"success": False, "preempted": True, "error": "request cancelled during model handoff"}
            remaining = None if lock_deadline is None else lock_deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return {"success": False, "timed_out": True, "error": "model handoff deadline expired"}
            target_timeout = min(timeout, remaining) if timeout is not None and remaining is not None else timeout
            attempt_telemetry = (
                {"on_request_attempt": on_request_attempt}
                if callable(on_request_attempt)
                and getattr(target, "_supports_http_attempt_telemetry", False) is True
                else {}
            )
            return target.request_interruptible(
                endpoint, payload, should_stop, timeout=target_timeout,
                deadline=deadline, **attempt_telemetry,
                **({"task_strategy": task_strategy} if task_strategy is not None else {}),
            )
        finally:
            self._lock.release()

    def run_benchmark_scenario(
        self,
        *,
        name: str,
        contract: dict[str, Any],
        scheduler: Any,
        resource_sampler: Any | None = None,
    ) -> dict[str, Any]:
        # Reuse the Ollama executor on this facade. Its scheduled callback resolves
        # the selected tier through request_interruptible, so handoff/load stays
        # inside the measured queue and deadline window.
        return OllamaRuntime.run_benchmark_scenario(
            cast(Any, self), name=name, contract=contract, scheduler=scheduler,
            resource_sampler=resource_sampler,
        )

    def prepare_model(
        self,
        model: str,
        *,
        unload_others: bool = True,
        post_unload_admission: Any | None = None,
        should_stop: Any | None = None,
        deadline: float | None = None,
        execution_admission: Mapping[str, Any] | None = None,
        task_strategy: str | None = None,
    ) -> list[str]:
        if runtime_native_scope_rejection(getattr(self, "config", {}), self, model) is not None:
            raise ManagedNativeModelNotSelected("configured native model is not selected; Ollama fallback is disabled")
        failure = self._acquire_request_lock(should_stop, deadline)
        if failure is not None:
            if failure.get("preempted"):
                raise ModelPreparationCancelled(str(failure["error"]), operation_not_started=True)
            raise ModelPreparationNotStarted(str(failure["error"]))
        try:
            if execution_admission is not None:
                if not isinstance(execution_admission, Mapping) or execution_admission.get("device_kind") != "cpu":
                    error = ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_execution_intent_invalid",
                                                               "operation_not_started": True})
                    error.operation_not_started = True
                    raise error
                name, target, _peer = self._runtime_for_model(model, task_strategy)
                self._cpu_dispatch.pop((name, model), None)
                prepare_kwargs: dict[str, Any] = {
                    "unload_others": False, "execution_admission": execution_admission,
                    "should_stop": should_stop, "deadline": deadline,
                }
                if task_strategy is not None:
                    prepare_kwargs["task_strategy"] = task_strategy
                prepared = target.prepare_model(model, **prepare_kwargs)
                if not isinstance(prepared, list) or prepared:
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_execution_prepare_unconfirmed"})
                self._cpu_dispatch[(name, model)] = (target, copy.deepcopy(dict(execution_admission)))
                return prepared
            try:
                target, _ = self._target(model, task_strategy=task_strategy,
                                         should_stop=should_stop, deadline=deadline)
            except _HandoffCancelled as exc:
                raise ModelPreparationCancelled(str(exc)) from exc
            kwargs: dict[str, Any] = {"unload_others": unload_others}
            if post_unload_admission is not None:
                kwargs["post_unload_admission"] = post_unload_admission
            if should_stop is not None or deadline is not None:
                kwargs.update(should_stop=should_stop, deadline=deadline)
            if task_strategy is not None:
                kwargs["task_strategy"] = task_strategy
            return target.prepare_model(model, **kwargs)
        finally:
            self._lock.release()

    def prepare_model_for_strategy(self, model: str, *, task_strategy: str, **kwargs: Any) -> list[str]:
        """Prepare through task intent when one model serves multiple roles."""
        return self.prepare_model(model, task_strategy=task_strategy, **kwargs)

    def supports_post_unload_admission(self, model: str, *, task_strategy: str | None = None) -> bool:
        _, target, _ = self._runtime_for_model(model, task_strategy)
        capability = getattr(target, "supports_post_unload_admission", None)
        if not callable(capability):
            return False
        try:
            return bool(capability(model))
        except Exception:
            return False

    def unload(self, model: str) -> bool:
        return self.unload_model(model)

    def unload_model(self, model: str, *, should_stop: Any | None = None, deadline: float | None = None) -> bool:
        name, target, _ = self._runtime_for_model(model)
        with self._lock:
            self._cpu_dispatch.pop((name, model), None)
            if should_stop is not None or deadline is not None:
                return bool(target.unload_model(model, should_stop=should_stop, deadline=deadline))
            return bool(target.unload_model(model))

    def unload_configured_models(
        self,
        *,
        timeout_seconds: float = 3.0,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> dict[str, Any]:
        """Unload both Ollama tiers and shared llama.cpp endpoints with receipts."""
        try:
            timeout = float(timeout_seconds)
        except (TypeError, ValueError):
            timeout = 0.0
        if not math.isfinite(timeout) or timeout <= 0:
            return {
                "success": False, "backend_available": False, "requested": [], "unloaded": [],
                "remaining": None, "failed": {"operation": "timeout_seconds must be positive"},
                "verified": False, "complete": False, "unverified": True,
                "by_runtime": {}, "physical_vram_reclaimed": False,
            }
        if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline)):
            return {
                "success": False, "backend_available": False, "requested": [], "unloaded": [],
                "remaining": None, "failed": {"operation": "deadline must be a finite monotonic timestamp"},
                "verified": False, "complete": False, "unverified": True,
                "by_runtime": {}, "physical_vram_reclaimed": False,
            }
        end = min(time.monotonic() + timeout, float(deadline) if deadline is not None else float("inf"))
        reports: dict[str, dict[str, Any]] = {}
        with self._lock:
            self._cpu_dispatch.clear()
            for name, runtime, include_llama in (("fast", self.fast, True), ("smart", self.smart, False)):
                remaining_seconds = max(0.001, end - time.monotonic())
                unload = getattr(runtime, "unload_configured_models", None)
                if not callable(unload):
                    reports[name] = {
                        "success": False, "backend_available": False, "requested": [], "unloaded": [],
                        "remaining": None, "failed": {"operation": "unload receipt unavailable"},
                        "verified": False, "complete": False, "physical_vram_reclaimed": False,
                    }
                    continue
                try:
                    reports[name] = unload(
                        timeout_seconds=remaining_seconds,
                        should_stop=should_stop,
                        deadline=end,
                        include_llama=include_llama,
                    )
                except Exception as exc:
                    reports[name] = {
                        "success": False, "backend_available": False, "requested": [], "unloaded": [],
                        "remaining": None, "failed": {"operation": type(exc).__name__},
                        "verified": False, "complete": False, "physical_vram_reclaimed": False,
                    }
        complete = all(isinstance(report, dict) and report.get("complete") is True for report in reports.values())
        verified = complete and all(report.get("verified") is True for report in reports.values())
        requested = [f"{tier}:{model}" for tier, report in reports.items() for model in (report.get("requested") or [])]
        unloaded = [f"{tier}:{model}" for tier, report in reports.items() for model in (report.get("unloaded") or [])]
        remaining: list[str] | None = []
        for tier, report in reports.items():
            models = report.get("remaining")
            if not isinstance(models, list):
                remaining = None
                break
            remaining.extend(f"{tier}:{model}" for model in models)
        failed = {
            f"{tier}:{key}": value
            for tier, report in reports.items()
            for key, value in (report.get("failed") or {}).items()
        }
        return {
            "success": complete and verified and remaining == [] and not failed,
            "backend_available": any(bool(report.get("backend_available")) for report in reports.values()),
            "requested": requested,
            "unloaded": unloaded,
            "remaining": remaining,
            "failed": failed,
            "verified": verified,
            "complete": complete,
            "unverified": not complete or remaining is None,
            "by_runtime": reports,
            "physical_vram_reclaimed": False,
        }

    def is_online(self) -> bool:
        if bool(self.config.get("smart_ollama", {}).get("enabled", False)):
            return bool(self.fast.is_online() or self.smart.is_online())
        return bool(self.fast.is_online())

    def ensure_running(self) -> bool:
        return bool(self.fast.ensure_running())

    def version(self) -> str | None:
        return self.fast.version()

    def installed_models(self) -> list[str]:
        inventory = self.model_listing_inventory()
        return [row["name"] for row in inventory["models"]]

    def model_listing_details(self) -> list[dict[str, Any]]:
        return self.model_listing_inventory()["models"]

    def model_listing_inventory(self) -> dict[str, Any]:
        """List installed models from the tier selected for each exact identity."""
        from .monotonic_deadline import current_deadline

        deadline = current_deadline()
        complete = True
        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tier, runtime in (("fast", self.fast), ("smart", self.smart)):
            if deadline is not None and deadline.is_expired:
                complete = False
                break
            inventory_reader = getattr(runtime, "model_listing_inventory", None)
            reader = getattr(runtime, "model_listing_details", None)
            try:
                if callable(inventory_reader):
                    snapshot = inventory_reader()
                    if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("models"), list):
                        complete = False
                        continue
                    complete = complete and snapshot.get("complete") is True
                    rows = snapshot["models"]
                elif callable(reader):
                    rows = reader()
                else:
                    installed_reader = getattr(runtime, "installed_models", None)
                    names = installed_reader() if callable(installed_reader) else None
                    if (not isinstance(names, list)
                            or any(not isinstance(name, str) or not name.strip() for name in names)):
                        complete = False
                        continue
                    rows = [{"name": name, "installed": True} for name in names]
            except Exception:
                complete = False
                continue
            if not isinstance(rows, list):
                complete = False
                continue
            for row in rows:
                if not isinstance(row, Mapping) or not isinstance(row.get("name"), str):
                    complete = False
                    continue
                name = row["name"].strip()
                key = name.casefold()
                if not name or key in seen:
                    continue
                selected_tier, selected_runtime, _peer = self._runtime_for_model(name)
                if selected_runtime is not runtime:
                    continue
                seen.add(key)
                models.append({**dict(row), "name": name, "tier": selected_tier})
        return {"complete": complete, "models": models}

    def loaded_model_details(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for endpoint, runtime in (("fast", self.fast), ("smart", self.smart)):
            for row in self._details(runtime, force_refresh=force_refresh):
                item = dict(row)
                item["endpoint"] = endpoint
                rows.append(item)
        return rows

    def loaded_model_details_for_strategy(
        self, model: str, *, task_strategy: str | None = None, force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Return resident rows only from the runtime selected for this request strategy."""
        endpoint, runtime, _peer = self._runtime_for_model(model, task_strategy)
        return [
            {**row, "endpoint": endpoint}
            for row in self._details(runtime, force_refresh=force_refresh)
        ]

    def loaded_model_inventory(
        self,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
        force_refresh: bool = True,
    ) -> dict[str, Any]:
        """Return fresh tiered inventory with endpoint identity and completeness."""
        tiers: dict[str, dict[str, Any]] = {}
        models: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        endpoint_status: dict[str, str] = {}
        for tier, runtime, include_llama in (("fast", self.fast, True), ("smart", self.smart, False)):
            reader = getattr(runtime, "loaded_model_inventory", None)
            if not callable(reader):
                tiers[tier] = {"complete": False, "endpoints": {}, "models": []}
                errors[tier] = "strict inventory unavailable"
                continue
            try:
                snapshot = reader(
                    should_stop=should_stop, deadline=deadline,
                    force_refresh=force_refresh, include_llama=include_llama,
                )
                if not isinstance(snapshot, dict) or not isinstance(snapshot.get("models"), list):
                    raise RuntimeError("inventory malformed")
                backends = snapshot.get("backends")
                if not isinstance(backends, dict):
                    raise RuntimeError("backend inventory missing")
                tier_errors = snapshot.get("errors", {})
                if not isinstance(tier_errors, dict):
                    raise RuntimeError("inventory errors malformed")
                tier_models: list[dict[str, Any]] = []
                tier_endpoints: dict[str, str] = {}
                for backend, details in backends.items():
                    if not isinstance(details, dict) or not isinstance(details.get("endpoints"), dict):
                        raise RuntimeError("endpoint inventory malformed")
                    if snapshot.get("complete") is True and details.get("complete") is not True:
                        raise RuntimeError("backend inventory completeness mismatch")
                    for endpoint_id, state in details["endpoints"].items():
                        key = f"{tier}:{backend}:{endpoint_id}"
                        tier_endpoints[key] = str(state)
                        endpoint_status[key] = str(state)
                for row in snapshot["models"]:
                    if not isinstance(row, dict):
                        raise RuntimeError("model inventory row malformed")
                    item = {**row, "tier": tier}
                    tier_models.append(item)
                models.extend(tier_models)
                tiers[tier] = {
                    "complete": snapshot.get("complete") is True,
                    "endpoints": tier_endpoints,
                    "models": tier_models,
                    "errors": {str(key): str(value) for key, value in tier_errors.items()},
                }
                if snapshot.get("complete") is not True:
                    errors.update({f"{tier}:{key}": str(value) for key, value in tier_errors.items()} or {tier: "inventory incomplete"})
            except Exception as exc:
                tiers[tier] = {"complete": False, "endpoints": {}, "models": [], "errors": {"inventory": str(exc) or type(exc).__name__}}
                errors[tier] = type(exc).__name__
        complete = all(item["complete"] for item in tiers.values())
        return {
            "complete": complete,
            "backend_available": bool(tiers) and any(
                state == "complete" for item in tiers.values() for state in item["endpoints"].values()
            ),
            "observed_at_monotonic": time.monotonic(),
            "tiers": tiers,
            "endpoints": endpoint_status,
            "models": models,
            "errors": errors,
        }

    def loaded_models(self) -> list[str]:
        return [str(row.get("name", "")) for row in self.loaded_model_details() if row.get("name")]

    def managed_profile_status(self) -> dict[str, Any]:
        fast = dict(self.fast.managed_profile_status())
        if bool(self.config.get("smart_ollama", {}).get("enabled", False)):
            smart = dict(self.smart.managed_profile_status())
            smart["owned"] = True
        else:
            smart = {"managed": False, "enabled": False}
        return {
            "fast": fast,
            "smart": smart,
            "handoff": {
                "count": self._handoff_count,
                "unload_failures": self._unload_failures,
                "active_endpoint": self._active_endpoint,
                "last_error": self._last_handoff_error,
            },
        }

    def stop_managed_server(self) -> bool:
        with self._lock:
            self._cpu_dispatch = {key: value for key, value in self._cpu_dispatch.items() if key[0] != "smart"}
            magnitude = self.magnitude
            if magnitude is not None:
                # The fast Ollama server remains user-managed. Only the exact
                # retained native service is ours to close on Hub shutdown.
                try:
                    magnitude.close()
                except (OSError, RuntimeError, TimeoutError):
                    return False
            return bool(self.smart.stop_managed_server())

    def unload_managed_models(self, *, timeout_seconds: float = 5.0) -> dict[str, Any]:
        """Unload Hub-owned sidecar models and verify absence within a deadline."""
        timeout = min(30.0, max(0.05, float(timeout_seconds)))
        deadline = time.monotonic() + timeout
        unloaded: list[str] = []
        remaining: list[str] = []

        def loaded_names() -> list[str]:
            budget = max(0.001, min(1.0, deadline - time.monotonic()))
            status = self.smart.request("/api/ps", timeout=budget)
            if not isinstance(status, dict) or "error" in status:
                error = status.get("error", "invalid loaded-model status") if isinstance(status, dict) else "invalid loaded-model status"
                raise RuntimeError(f"loaded-model status unavailable: {error}")
            rows = status.get("models")
            if not isinstance(rows, list):
                raise RuntimeError("loaded-model status omitted models")
            names: list[str] = []
            for row in rows:
                if not isinstance(row, dict) or not str(row.get("name", row.get("model", ""))).strip():
                    raise RuntimeError("incomplete loaded-model status")
                names.append(str(row.get("name", row.get("model", ""))))
            remaining[:] = names
            return names

        with self._lock:
            self._cpu_dispatch = {key: value for key, value in self._cpu_dispatch.items() if key[0] != "smart"}
            try:
                names = loaded_names()
                unknown = [name for name in names if name not in self._hub_models]
                if unknown:
                    raise RuntimeError(f"refusing to unload externally managed model: {unknown[0]}")
                for model in names:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("managed model unload deadline exceeded")
                    if not self.smart.unload_model(model):
                        raise RuntimeError(f"cannot unload {model}")
                    unloaded.append(model)
                while True:
                    remaining = loaded_names()
                    if not remaining:
                        return {"success": True, "unloaded": unloaded, "remaining": [], "terminal": True, "retryable": False}
                    if time.monotonic() >= deadline:
                        raise TimeoutError("managed models remained loaded after deadline")
                    time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
            except TimeoutError as exc:
                return {"success": False, "unloaded": unloaded, "remaining": remaining, "error": str(exc), "terminal": False, "retryable": True}
            except Exception as exc:
                return {"success": False, "unloaded": unloaded, "remaining": remaining, "error": str(exc), "terminal": True, "retryable": False}

    def generate(self, model: str, prompt: str, **kwargs: Any) -> dict[str, Any]:
        payload = {"model": model, "prompt": prompt, "stream": False, **kwargs}
        return self.request("/api/generate", payload)

    def chat(self, model: str, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        payload = {"model": model, "messages": messages, "stream": False, **kwargs}
        return self.request("/api/chat", payload)

    def embeddings(self, model: str, prompt: str) -> dict[str, Any]:
        return self.request("/api/embeddings", {"model": model, "prompt": prompt})

    def evict_if_needed(self, required_model: str) -> bool:
        from .monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope

        _, target, peer = self._runtime_for_model(required_model)
        timeout = min(30.0, max(0.1, float(self.config.get("smart_ollama", {}).get("handoff_timeout_seconds", 10))))
        deadline = time.monotonic() + timeout
        inherited = current_deadline()
        if inherited is not None:
            deadline = min(deadline, inherited.deadline)
        if self._acquire_request_lock(None, deadline) is not None:
            return False
        try:
            with deadline_scope(MonotonicDeadline(deadline=deadline)):
                self._cpu_dispatch.clear()
                try:
                    self._unload_peer(peer, deadline=deadline)
                    self._check_handoff(None, deadline)
                except (RuntimeError, TimeoutError):
                    return False
                return bool(target.evict_if_needed(required_model))
        finally:
            self._lock.release()
