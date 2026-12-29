# Ollama model preparation, admission, and unloading extracted from ollama.py
from __future__ import annotations

from .managed_routes import managed_model_names, managed_cuda_admission, mapped_native_model_excluded

import json
import logging
import math
import re
import time
from typing import TYPE_CHECKING, Any, Mapping, NoReturn, TypedDict

from .llama_cpp import _stop_requested
from .inference_route import required_inference_device

logger = logging.getLogger(__name__)

_GAMING_UNLOAD_MAX_TIMEOUT_SECONDS = 5.0
_BASALT_INVENTORY_WAIT_SECONDS = 3.0


class _BasaltInventoryIncomplete(RuntimeError):
    """An incomplete observation, not an empty or identity-verified inventory."""


def ollama_model_identity(name: str) -> str:
    """Normalize Ollama's implicit latest tag without changing registry ports."""
    name = name.strip().casefold()
    return name if ':' in name.rsplit('/', 1)[-1] else f'{name}:latest'


class ModelPreparationCancelled(InterruptedError):
    """Preparation stopped because no active scheduler caller still needs it."""

    preparation_cancelled = True

    def __init__(self, message: str, *, operation_not_started: bool = False) -> None:
        super().__init__(message)
        self.operation_not_started = operation_not_started


class ModelPreparationNotStarted(TimeoutError):
    """Provider admission expired before model preparation began."""

    operation_not_started = True


class ManagedNativeModelNotSelected(ModelPreparationNotStarted):
    """The configured native route is excluded, before any provider preparation."""


class OllamaModelNotFoundError(RuntimeError):
    """Ollama confirmed that the requested model is absent before inference."""

    operation_not_started = True


class ModelPreparationAdmissionRejected(RuntimeError):
    """A fresh resource check rejected loading after existing models were unloaded."""

    def __init__(self, admission: dict[str, Any], evicted_models: list[str] | None = None):
        self.admission = dict(admission)
        self.evicted_models = list(evicted_models or [])
        self.operation_not_started = self.admission.get("operation_not_started") is True
        super().__init__(str(self.admission.get("reason", "post-unload admission rejected")))


if TYPE_CHECKING:
    import socket
    import threading
    from typing import Protocol

    from .basalt_provider import BasaltProviderRouter
    from .llama_cpp import LlamaCppRouter
    from .llama_cpp_runtime import LlamaCppManagedRuntime
    from .magnitude_provider import MagnitudeProvider
    from .model_policy import ModelExecutionPolicy

    class _ModelHost(Protocol):
        """Operations supplied by OllamaRuntime to its model lifecycle mixin."""

        def _invalidate_loaded_cache(self) -> None: ...
        def _is_embedding_model(self, model: str) -> bool: ...
        def _reserve_mixed_cuda_endpoint(self) -> socket.socket | None: ...
        def _confirm_mixed_fallback_unloaded(self, model: str, *, should_stop: object,
                                             deadline: float | None) -> bool: ...
        def ensure_running(self, *, should_stop: object, deadline: float | None) -> bool: ...
        def loaded_model_details(self, *, should_stop: object, deadline: float | None) -> list[dict[str, Any]]: ...
        def _matching_ollama_residents(self, rows: list[dict[str, Any]], model: str, context: int,
                                       *, require_digest: bool = False) -> list[dict[str, Any]]: ...
        def _has_verified_ollama_resident(self, rows: list[dict[str, Any]], model: str, context: int) -> bool: ...
        def request(self, endpoint: str, payload: dict[str, Any] | None = None, timeout: float | None = None,
                    *, should_stop: object = None, deadline: float | None = None,
                    single_attempt: bool = False) -> dict[str, Any]: ...
        def _request_stream_tracked(self, endpoint: str, payload: dict[str, Any], on_chunk: None,
                                    timeout: float | None = None, *, should_stop: object = None,
                                    deadline: float | None = None, force_ollama: bool = False,
                                    exact_unload: tuple[str, str] | None = None) -> dict[str, Any]: ...

    class _ProfileOptions(TypedDict, total=False):
        background: bool
        resource_device: str
        task_strategy: str
else:
    _ModelHost = object


class OllamaModelsMixin(_ModelHost):
    config: dict[str, Any]
    base_url: str
    timeout: float
    model_policy: ModelExecutionPolicy
    llama_cpp: LlamaCppRouter
    llama_cpp_managed: LlamaCppManagedRuntime
    basalt: BasaltProviderRouter | None
    _meta_cache: dict[str, Any]
    _mixed_provider_lock: threading.RLock
    _mixed_fallback_guard: socket.socket | None
    _mixed_fallback_model: str | None
    _mixed_fallback_preparing: bool
    _mixed_fallback_admitted: bool

    def moe_replan_reserve_mib(self, model: str) -> int | None:
        return self.llama_cpp.moe_replan_reserve_mib(model)

    def moe_ram_replan_budget(self, model: str) -> dict[str, Any] | None:
        return self.llama_cpp.moe_ram_replan_budget(model)

    def moe_gpu_replan_enabled(self, model: str) -> bool:
        return self.llama_cpp.moe_gpu_replan_enabled(model)

    def replan_moe_model(self, model: str, *, post_unload_admission: Any,
                         should_stop: Any, deadline: float | None = None,
                         task_strategy: str | None = None) -> list[str]:
        """Refit an owned native model between requests, retaining its exact context."""
        router = self.llama_cpp
        if router.moe_replan_reserve_mib(model) is None:
            raise ModelPreparationNotStarted("native MoE replan unavailable")
        config = getattr(self, "config", {})
        duration = float(config.get("llama_cpp", {}).get("model_load_timeout_seconds", 300))
        if not math.isfinite(duration) or (deadline is not None and not math.isfinite(deadline)):
            raise ValueError("MoE replan deadline must be finite")
        limit = time.monotonic() + max(0.05, duration)
        if deadline is not None:
            limit = min(limit, deadline)
        with router._managed_slot(limit, should_stop) as acquired:
            if not acquired or _stop_requested(should_stop):
                raise ModelPreparationCancelled("MoE replan cancelled", operation_not_started=True)
            selected = router._entry(model)
            managed = router.managed_runtime
            def keep_existing() -> list[str]:
                # Refitting is optional. Verify the ordinary preparation path when
                # ownership or placement cannot be established for a refit.
                return self.prepare_model(model, unload_others=False, should_stop=should_stop,
                                          deadline=limit, task_strategy=task_strategy)

            owner = router._owned_exclusive_inventory_route(selected[1]) if selected is not None else None
            if selected is None or managed is None or managed.current_device() != "CUDA0" or not owner:
                return keep_existing()
            snapshot = router.loaded_model_inventory(should_stop=should_stop, deadline=limit, force_refresh=True)
            rows = snapshot.get("models") if isinstance(snapshot, dict) and snapshot.get("complete") is True else None
            from .llama_cpp import measured_cuda_resident_bytes
            row = next((r for r in rows if isinstance(r, dict) and r.get("name") == model
                        and r.get("endpoint_url") == selected[1] and r.get("status") == "loaded"), None) if isinstance(rows, list) else None
            context = selected[0].get("context_length")
            if row is None or type(context) is not int or not measured_cuda_resident_bytes(row, context):
                return keep_existing()
            expected_digest = router.model_digest(model, force_refresh=True)
            if (not isinstance(expected_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_digest)
                    or row.get("digest") != expected_digest):
                return keep_existing()
            cap = None
            old_plan = getattr(managed, "_moe_ram_cache_plan", None)
            planner = getattr(managed, "_plan_moe_ram_cache", None)
            if isinstance(old_plan, dict) and callable(planner):
                previous = old_plan.get("effective_mib")
                requested = old_plan.get("requested_mib")
                if type(previous) is int and previous >= 0 and type(requested) is int and requested > 0:
                    new_plan = planner(requested)
                    effective = new_plan.get("effective_mib")
                    if type(effective) is int and 0 <= effective <= requested and effective != previous:
                        cap = effective
            if not router._quiesce_for_recovery(model, selected[1], limit, should_stop):
                raise RuntimeError("native MoE unload unconfirmed")
            admission = post_unload_admission()
            if not isinstance(admission, dict) or admission.get("state") != "admitted":
                raise ModelPreparationAdmissionRejected(
                    {**(admission if isinstance(admission, dict) else {}), "state": "rejected",
                     "reason": "moe_refit_admission_rejected"}, [model])
            if _stop_requested(should_stop) or time.monotonic() >= limit:
                raise ModelPreparationCancelled("MoE replan cancelled after unload")
            previous_cap = getattr(managed, "_moe_ram_cache_cap_mib", None)
            # The RAM cache is a process environment setting. Reloading only the
            # model cannot change it. Recycle only our verified exclusive router
            # after confirming no other model remains loaded.
            if cap is not None:
                managed._moe_ram_cache_cap_mib = cap
            try:
                if cap is not None:
                    remaining = router.loaded_model_inventory(should_stop=should_stop, deadline=limit, force_refresh=True)
                    process_identity = getattr(managed, "process_identity", None)
                    if (not isinstance(remaining, dict) or remaining.get("complete") is not True
                            or remaining.get("models") != []
                            or router._owned_exclusive_inventory_route(selected[1]) != owner
                            or not callable(process_identity) or process_identity() != owner[0]):
                        raise RuntimeError("native MoE router recycle ownership unconfirmed")
                    if _stop_requested(should_stop) or time.monotonic() >= limit:
                        raise ModelPreparationCancelled("MoE replan cancelled before router recycle")
                    if not managed.stop():
                        raise RuntimeError("native MoE router stop unconfirmed")
                    if _stop_requested(should_stop) or time.monotonic() >= limit:
                        raise ModelPreparationCancelled("MoE replan cancelled after router stop")
                    if not managed.ensure_running(should_stop=lambda: _stop_requested(should_stop) or time.monotonic() >= limit):
                        if _stop_requested(should_stop) or time.monotonic() >= limit:
                            raise ModelPreparationCancelled("MoE replan cancelled during router startup")
                        raise RuntimeError("native MoE router restart unconfirmed")
                    if _stop_requested(should_stop) or time.monotonic() >= limit:
                        raise ModelPreparationCancelled("MoE replan cancelled after router startup")
                    new_owner = router._owned_exclusive_inventory_route(selected[1])
                    new_plan = getattr(managed, "_moe_ram_cache_plan", None)
                    if (not new_owner or new_owner == owner or new_owner[1] != owner[1]
                            or process_identity() != new_owner[0]
                            or managed.current_device() != "CUDA0" or not isinstance(new_plan, dict)
                            or type(new_plan.get("effective_mib")) is not int
                            or not 0 <= new_plan["effective_mib"] <= cap):
                        raise RuntimeError("native MoE router cache configuration unconfirmed")
                    # Do not let readiness or inventory cached for the old
                    # listener survive the new process generation.
                    router.refresh_owned_startup_cache()
                    self._invalidate_loaded_cache()
                    for key in ("online", "version"):
                        self._meta_cache.pop(key, None)
                    # Process startup changes available memory. Re-admit the
                    # model against the new process before requesting its load.
                    admission = post_unload_admission()
                    if not isinstance(admission, dict) or admission.get("state") != "admitted":
                        raise ModelPreparationAdmissionRejected(
                            {**(admission if isinstance(admission, dict) else {}), "state": "rejected",
                             "reason": "moe_refit_admission_rejected"}, [model])
                if not router.ensure_model(model, timeout=max(0.05, limit - time.monotonic()),
                                           should_stop=should_stop, deadline=limit):
                    raise RuntimeError("native MoE refit load unconfirmed")
                observed = router.loaded_model_inventory(should_stop=should_stop, deadline=limit, force_refresh=True)
                matches = ([r for r in observed["models"] if isinstance(r, dict)
                            and r.get("name") == model and r.get("endpoint_url") == selected[1]
                            and r.get("status") == "loaded"]
                           if isinstance(observed, dict) and observed.get("complete") is True
                           and isinstance(observed.get("models"), list) else [])
                context = selected[0].get("context_length")
                if (len(matches) != 1 or matches[0].get("digest") != expected_digest
                        or type(context) is not int or not measured_cuda_resident_bytes(matches[0], context)):
                    raise RuntimeError("native MoE refit residency unconfirmed")
            finally:
                managed._moe_ram_cache_cap_mib = previous_cap
            return [model]

    def _prepare_runtime_cpu_model(
        self, model: str, admission: Mapping[str, Any], *,
        should_stop: Any | None, deadline: float | None,
    ) -> list[str]:
        """Prepare the selected Ollama model under a live RAM/CPU lease."""
        from .model_capability_matrix import execution_settings_identity
        from .monotonic_deadline import current_deadline

        limit = time.monotonic() + max(0.05, float(self.config.get("llama_cpp", {}).get("model_load_timeout_seconds", 90)))
        inherited = current_deadline()
        if inherited is not None:
            limit = min(limit, inherited.deadline)
        if deadline is not None:
            if type(deadline) not in (int, float) or not math.isfinite(deadline):
                raise ValueError("CPU model preparation deadline must be finite")
            limit = min(limit, float(deadline))
        started = False

        def check() -> None:
            if _stop_requested(should_stop):
                raise ModelPreparationCancelled("CPU model preparation cancelled", operation_not_started=not started)
            if time.monotonic() >= limit:
                if not started:
                    raise ModelPreparationNotStarted("CPU model preparation deadline expired")
                raise TimeoutError("CPU model preparation deadline expired")

        payload = admission.get("payload")
        options = payload.get("options") if isinstance(payload, Mapping) else None
        if (self.config.get("ollama", {}).get("enabled") is not True or self._is_embedding_model(model)
                or admission.get("state") != "accepted" or admission.get("model") != model
                or admission.get("provider") != "ollama" or admission.get("device_kind") != "cpu"
                or not isinstance(admission.get("owner"), str) or not admission["owner"]
                or not isinstance(admission.get("lease_id"), str) or not admission["lease_id"]
                or type(admission.get("required_memory_bytes")) is not int
                or type(admission.get("model_size_bytes")) is not int or admission["model_size_bytes"] <= 0
                or admission["required_memory_bytes"] < admission["model_size_bytes"]
                or type(admission.get("cpu_threads")) is not int or not 1 <= admission["cpu_threads"] <= 256
                or not isinstance(payload, Mapping) or payload.get("model") != model
                or not isinstance(options, Mapping) or type(options.get("num_gpu")) is not int or options["num_gpu"] != 0
                or type(options.get("num_thread")) is not int or options["num_thread"] != admission["cpu_threads"]
                or type(options.get("num_ctx")) is not int or options["num_ctx"] <= 0
                or execution_settings_identity(payload) != admission.get("execution_settings_hash")):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_runtime_intent_invalid",
                                                       "operation_not_started": True})

        def inventory() -> list[dict[str, Any]]:
            check()
            snapshot = self.loaded_model_inventory(should_stop=should_stop, deadline=limit,
                force_refresh=True, include_llama=False)
            rows = snapshot.get("models") if isinstance(snapshot, dict) else None
            if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                    or snapshot.get("backend_available") is not True or not isinstance(rows, list)):
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_runtime_inventory_unavailable",
                                                          "operation_not_started": not started})
            return rows

        tags = self.request("/api/tags", timeout=max(0.001, min(2.0, limit - time.monotonic())),
                            should_stop=should_stop, deadline=limit)
        check()
        tag = next((row for row in tags.get("models", ()) if isinstance(row, dict)
                    and row.get("name", row.get("model")) == model), {}) if isinstance(tags, dict) else {}
        actual_size = tag.get("size")
        actual_digest = tag.get("digest")
        actual_digest = actual_digest.removeprefix("sha256:") if isinstance(actual_digest, str) else None
        expected_digest = admission.get("model_digest")
        if (type(actual_size) is not int or actual_size != admission["model_size_bytes"]
                or (expected_digest is not None and actual_digest != expected_digest.removeprefix("sha256:"))):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_runtime_model_changed",
                                                      "operation_not_started": True})

        rows = [row for row in inventory() if row.get("name", row.get("model")) == model]
        if rows and (len(rows) != 1 or rows[0].get("backend") != "ollama"
                     or type(rows[0].get("size_vram")) is not int or rows[0]["size_vram"] != 0):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_runtime_residency_conflict",
                                                      "operation_not_started": True})
        if rows and type(rows[0].get("context_length")) is int and rows[0]["context_length"] == options["num_ctx"]:
            return []

        load_payload = {"model": model, "prompt": "", "stream": False,
            "keep_alive": self.config.get("ollama", {}).get("keep_alive", "24h"),
            "options": {"num_ctx": options["num_ctx"], "num_predict": 0,
                        "num_gpu": 0, "num_thread": admission["cpu_threads"]}}
        started = True
        result = self._request_stream_tracked("/api/generate", load_payload, None,
            timeout=max(0.001, limit - time.monotonic()), should_stop=should_stop,
            deadline=limit, force_ollama=True)
        check()
        if (not isinstance(result, dict) or "error" in result or any(result.get(flag) for flag in (
                "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out", "preempted", "cancelled"))):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_runtime_load_unconfirmed",
                                                      "operation_not_started": False})
        self._invalidate_loaded_cache()
        placed = [row for row in inventory() if row.get("name", row.get("model")) == model]
        if (len(placed) != 1 or placed[0].get("backend") != "ollama"
                or type(placed[0].get("size")) is not int or placed[0]["size"] > admission["required_memory_bytes"]
                or type(placed[0].get("size_vram")) is not int or placed[0]["size_vram"] != 0
                or type(placed[0].get("context_length")) is not int
                or placed[0]["context_length"] != options["num_ctx"]):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "cpu_runtime_residency_unverified",
                                                      "operation_not_started": False})
        return []

    def _prepare_cpu_model(
        self, model: str, admission: Mapping[str, Any], *,
        should_stop: Any | None, deadline: float | None,
    ) -> list[str]:
        """Prepare a CPU route from current runtime identity and scheduler lease."""
        if admission.get("route_kind") == "runtime_cpu":
            return self._prepare_runtime_cpu_model(model, admission,
                should_stop=should_stop, deadline=deadline)
        started = False
        limit = time.monotonic() + max(0.05, float(self.config.get("llama_cpp", {}).get("model_load_timeout_seconds", 90)))
        from .monotonic_deadline import current_deadline
        inherited = current_deadline()
        if inherited is not None:
            limit = min(limit, inherited.deadline)
        if deadline is not None:
            if type(deadline) not in (int, float) or not math.isfinite(deadline):
                raise ValueError("CPU model preparation deadline must be finite")
            limit = min(limit, float(deadline))

        def check() -> None:
            if _stop_requested(should_stop):
                raise ModelPreparationCancelled("CPU model preparation cancelled", operation_not_started=not started)
            if time.monotonic() >= limit:
                if not started:
                    raise ModelPreparationNotStarted("CPU model preparation deadline expired")
                raise TimeoutError("CPU model preparation deadline expired")

        def reject(reason: str) -> NoReturn:
            error = ModelPreparationAdmissionRejected({"state": "rejected", "reason": reason,
                "device_kind": "cpu", "operation_not_started": not started})
            error.operation_not_started = not started
            raise error

        payload = admission.get("payload")
        options = payload.get("options") if isinstance(payload, Mapping) else None
        from .model_capability_matrix import execution_settings_identity
        if (admission.get("route_kind") != "managed_native_cpu"
                or admission.get("state") != "accepted" or admission.get("model") != model
                or admission.get("provider") != "llama.cpp-cpu" or admission.get("device_kind") != "cpu"
                or not isinstance(admission.get("owner"), str) or not admission["owner"]
                or not isinstance(admission.get("lease_id"), str) or not admission["lease_id"]
                or type(admission.get("required_memory_bytes")) is not int or admission["required_memory_bytes"] <= 0
                or type(admission.get("cpu_threads")) is not int or not 1 <= admission["cpu_threads"] <= 256
                or not isinstance(payload, Mapping) or payload.get("model") != model
                or not isinstance(options, Mapping) or type(options.get("num_gpu")) is not int or options["num_gpu"] != 0
                or type(options.get("num_thread")) is not int or options["num_thread"] != admission["cpu_threads"]
                or type(options.get("num_ctx")) is not int or options["num_ctx"] <= 0
                or options.get("native_backend_settings_hash") != admission.get("provider_settings_hash")
                or execution_settings_identity(payload) != admission.get("execution_settings_hash")):
            reject("cpu_runtime_identity_invalid")

        identity_keys = ("model", "model_digest", "provider", "device", "device_kind", "runtime_version",
                         "provider_settings_hash", "cpu_threads")

        def matches(identity: Any) -> bool:
            return (isinstance(identity, Mapping)
                and all(identity.get(key) == admission.get(key) for key in identity_keys)
                and type(identity.get("max_context_tokens")) is int
                and options["num_ctx"] <= identity["max_context_tokens"]
                and type(identity.get("allocated_context_tokens")) is int
                and options["num_ctx"] <= identity["allocated_context_tokens"])

        check()
        from .backend_execution_identity import observe_llama_cpp_identity, verify_llama_cpp_cpu_load_plan
        observed = observe_llama_cpp_identity(self, model, payload=payload, deadline=limit, should_stop=should_stop)
        check()
        if observed is not None:
            if not matches(observed):
                reject("cpu_runtime_identity_changed")
            return []

        plan = verify_llama_cpp_cpu_load_plan(self, model, payload=payload, deadline=limit, should_stop=should_stop)
        check()
        if not matches(plan):
            reject("cpu_runtime_plan_unavailable")
        started = True
        loaded = self.llama_cpp.ensure_model(model, timeout=max(0.001, limit - time.monotonic()),
            should_stop=should_stop, deadline=limit)
        check()
        if loaded is not True:
            reject("cpu_runtime_load_unconfirmed")
        self._invalidate_loaded_cache()
        observed = observe_llama_cpp_identity(self, model, payload=payload, deadline=limit, should_stop=should_stop)
        check()
        if not matches(observed):
            reject("cpu_runtime_identity_unverified")
        return []

    def _prepare_ollama_fallback(
        self, model: str, *, unload_others: bool, post_unload_admission: Any | None,
        should_stop: Any, deadline: float, task_strategy: str | None = None,
    ) -> list[str]:
        def check() -> None:
            if should_stop():
                raise ModelPreparationCancelled("model preparation cancelled", operation_not_started=True)
            if time.monotonic() >= deadline:
                raise ModelPreparationNotStarted("model preparation deadline expired")

        check()
        if self._is_embedding_model(model):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_unavailable"})
        if not self.ensure_running(should_stop=should_stop, deadline=deadline):
            check()
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_unavailable"})
        check()
        snapshot = self.loaded_model_inventory(should_stop=should_stop, deadline=deadline, force_refresh=True, include_llama=False)
        if not isinstance(snapshot, dict) or snapshot.get("complete") is not True or not isinstance(snapshot.get("models"), list):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_inventory_incomplete"})
        profile_kwargs: _ProfileOptions = {"task_strategy": task_strategy} if task_strategy is not None else {}
        profile = self.model_policy.profile(model, **profile_kwargs)
        evicted: list[str] = []
        keep_current = False
        matching = self._matching_ollama_residents(snapshot["models"], model, profile.num_ctx, require_digest=True)
        for row in snapshot["models"]:
            check()
            if not isinstance(row, dict) or row.get("backend") != "ollama":
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_inventory_invalid"}, evicted)
            name = str(row.get("name") or row.get("model") or "")
            if not name:
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_inventory_invalid"}, evicted)
            if row in matching:
                keep_current = True
                continue
            if ollama_model_identity(name) != ollama_model_identity(model) and not unload_others:
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_other_model_loaded"}, evicted)
            if not self.unload_inventory_model(row, should_stop=should_stop, deadline=deadline):
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_unload_unconfirmed"}, evicted)
            evicted.append(name)
        if evicted:
            check()
            verified = self.loaded_model_inventory(should_stop=should_stop, deadline=deadline, force_refresh=True, include_llama=False)
            remaining = verified.get("models") if isinstance(verified, dict) else None
            verified_matches = self._matching_ollama_residents(remaining, model, profile.num_ctx, require_digest=True) if remaining else []
            if (not isinstance(verified, dict) or verified.get("complete") is not True
                    or not isinstance(remaining, list)
                    or any(row not in verified_matches or row.get("name") in evicted for row in remaining)):
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_unload_unconfirmed"}, evicted)
        if keep_current:
            return evicted
        if post_unload_admission is not None:
            check()
            try:
                admission = post_unload_admission()
            except Exception as exc:
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "post_unload_admission_failed", "failure_type": type(exc).__name__}, evicted) from exc
            if not isinstance(admission, dict) or admission.get("state") != "admitted":
                rejected = dict(admission) if isinstance(admission, dict) else {}
                rejected.update({"state": "rejected", "reason": rejected.get("reason", "post_unload_admission_rejected")})
                raise ModelPreparationAdmissionRejected(rejected, evicted)
        check()
        payload = {"model": model, "prompt": "", "stream": False,
                   "keep_alive": self.config.get("ollama", {}).get("keep_alive", "24h"),
                   "options": {"num_ctx": profile.num_ctx, "num_predict": 0}}
        result = self._request_stream_tracked("/api/generate", payload, None,
            timeout=max(0.05, min(self.timeout, deadline - time.monotonic())),
            should_stop=should_stop, deadline=deadline, force_ollama=True)
        check()
        if (not isinstance(result, dict) or "error" in result or result.get("done") is not True
                or any(result.get(flag) for flag in (
                    "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out", "preempted", "cancelled"))):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_load_failed"}, evicted)
        self._invalidate_loaded_cache()
        verified = self.loaded_model_inventory(should_stop=should_stop, deadline=deadline, force_refresh=True, include_llama=False)
        rows = verified.get("models") if isinstance(verified, dict) and verified.get("complete") is True else None
        if (not isinstance(rows, list) or len(rows) != 1
                or not self._has_verified_ollama_resident(rows, model, profile.num_ctx)):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_fallback_residency_unverified"}, evicted)
        return evicted

    def prepare_model(
        self,
        model: str,
        *,
        unload_others: bool = True,
        post_unload_admission: Any | None = None,
        should_stop: Any | None = None,
        deadline: float | None = None,
        execution_admission: Mapping[str, Any] | None = None,
        cpu_only: bool = False,
        task_strategy: str | None = None,
    ) -> list[str]:
        """Ensure ``model`` is resident with the execution policy's context size.

        The scheduler treats this as the authoritative model-switch primitive. Keep
        the method in the runtime rather than duplicating load/unload/context logic in
        scheduler/background callers so all adapters share one contract.
        ``cpu_only`` is for the background worker after it verifies endpoint ownership.
        """
        from .model_retirement import is_retired_model_on_host
        if is_retired_model_on_host(model):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "model_retired_on_host",
                                                       "operation_not_started": True, "retryable": False})
        magnitude = getattr(self, "magnitude", None)
        magnitude_target = magnitude is not None and magnitude.supports(model)
        if magnitude_target and (cpu_only or execution_admission is not None or required_inference_device() is not None):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "magnitude_gpu_only",
                                                       "operation_not_started": True, "retryable": False})
        basalt = getattr(self, "basalt", None)
        basalt_target = basalt is not None and basalt.supports(model)
        from .basalt_profiles import experimental_mini
        if experimental_mini(model) and not basalt_target:
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "basalt_experimental_route_unavailable",
                                                       "operation_not_started": True})
        from .basalt_routes import is_basalt_model_id
        if is_basalt_model_id(model) and not basalt_target:
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "basalt_route_unavailable",
                                                       "operation_not_started": True, "retryable": False})
        if not basalt_target and not magnitude_target and mapped_native_model_excluded(self.config.get("llama_cpp"), model):
            raise ManagedNativeModelNotSelected("configured native model is not selected; Ollama fallback is disabled")
        required_device = required_inference_device()
        if basalt_target and (cpu_only or execution_admission is not None or required_device is not None):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "basalt_gpu_only", "operation_not_started": True})
        if required_device is not None:
            route_resolver = getattr(self.llama_cpp, "cpu_route_device_for_model", None)
            if (required_device != "none" or not callable(route_resolver)
                    or route_resolver(model) != required_device):
                raise ModelPreparationAdmissionRejected({
                    "state": "rejected",
                    "reason": "inference_route_changed",
                    "retryable": False,
                })
        if execution_admission is not None:
            return self._prepare_cpu_model(model, execution_admission, should_stop=should_stop, deadline=deadline)
        mixed = managed_cuda_admission(self.config.get("llama_cpp"))
        if mixed or basalt is not None or magnitude is not None:
            limit = time.monotonic() + max(0.05, float(self.config.get("llama_cpp", {}).get("model_load_timeout_seconds", 90)))
            if deadline is not None:
                limit = min(limit, float(deadline))
            acquired = False
            try:
                while not acquired:
                    if _stop_requested(should_stop):
                        raise ModelPreparationCancelled(
                            "model preparation cancelled during provider admission",
                            operation_not_started=True,
                        )
                    remaining = limit - time.monotonic()
                    if remaining <= 0:
                        raise ModelPreparationNotStarted(
                            "model preparation deadline expired during provider admission"
                        )
                    acquired = self._mixed_provider_lock.acquire(timeout=min(0.1, remaining))
                if magnitude_target:
                    return self._prepare_magnitude_model(model, unload_others=unload_others,
                        post_unload_admission=post_unload_admission, should_stop=should_stop, deadline=limit)
                if magnitude is not None and magnitude.service is not None:
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "magnitude_other_model_resident",
                                                               "operation_not_started": True})
                return self._prepare_model_with_basalt(model, unload_others=unload_others, post_unload_admission=post_unload_admission,
                                                should_stop=should_stop, deadline=limit, cpu_only=cpu_only,
                                                task_strategy=task_strategy)
            finally:
                if acquired:
                    self._mixed_provider_lock.release()
        return self._prepare_model_with_basalt(model, unload_others=unload_others, post_unload_admission=post_unload_admission,
                                        should_stop=should_stop, deadline=deadline, cpu_only=cpu_only,
                                        task_strategy=task_strategy)

    def _magnitude_inventory_rows(self) -> list[dict[str, Any]]:
        magnitude = getattr(self, "magnitude", None)
        if magnitude is None:
            return []
        snapshot = magnitude.inventory()
        rows = snapshot.get("models") if isinstance(snapshot, dict) else None
        if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                or not isinstance(rows, list) or len(rows) > 1):
            raise RuntimeError("Magnitude resident inventory incomplete")
        for row in rows:
            if (not isinstance(row, dict) or row.get("backend") != "magnitude"
                    or not isinstance(row.get("name"), str) or not magnitude.supports(row["name"])
                    or row.get("model") != row["name"] or row.get("status") != "loaded"
                    or not isinstance(row.get("endpoint_id"), str) or not row["endpoint_id"]
                    or row.get("digest") != magnitude.route.sha256):
                raise RuntimeError("Magnitude resident identity unverified")
        return rows

    def _prepare_magnitude_model(self, model: str, *, unload_others: bool,
                                  post_unload_admission: Any | None, should_stop: Any | None,
                                  deadline: float) -> list[str]:
        magnitude: MagnitudeProvider | None = getattr(self, "magnitude", None)
        evicted: list[str] = []

        def reject(reason: str, **extra: Any) -> NoReturn:
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": reason,
                                                       "operation_not_started": True, **extra}, evicted)

        def check() -> None:
            if _stop_requested(should_stop):
                raise ModelPreparationCancelled("Magnitude preparation cancelled", operation_not_started=True)
            if time.monotonic() >= deadline:
                raise ModelPreparationNotStarted("Magnitude preparation deadline expired")

        check()
        if magnitude is None or not magnitude.supports(model) or not callable(post_unload_admission):
            reject("magnitude_preflight_failed_PermissionError", failure_type="PermissionError")
        if magnitude.service is not None:
            reject("magnitude_service_already_owned")
        route = magnitude.route
        try:
            grant = magnitude.preflight(model, deadline=deadline, should_stop=should_stop,
                                         post_unload_admission=post_unload_admission)
        except Exception as exc:
            failure = type(exc).__name__
            safe_failure = failure if failure.isascii() and failure.isidentifier() and len(failure) <= 64 else "Other"
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": f"magnitude_preflight_failed_{safe_failure}",
                "failure_type": safe_failure, "operation_not_started": True}, evicted) from exc
        check()
        snapshot = self.loaded_model_inventory(should_stop=should_stop, deadline=deadline, force_refresh=True)
        check()
        if not isinstance(snapshot, dict) or snapshot.get("complete") is not True or not isinstance(snapshot.get("models"), list):
            reject("inventory_incomplete")
        for row in snapshot["models"]:
            check()
            # Inventory may take time after preflight. Never physically evict
            # an ordinary resident when the native planning owner has drifted.
            same_owner = getattr(self, "magnitude", None) is magnitude
            if (not same_owner
                    or not magnitude.preflight_grant_current(model, route, grant)):
                reject("magnitude_capacity_owner_changed")
            if (not isinstance(row, dict) or row.get("backend") == "magnitude" or not unload_others
                    or not self.unload_inventory_model(row, should_stop=should_stop, deadline=deadline)):
                reject("other_model_resident")
            evicted.append(str(row.get("name") or row.get("model") or ""))
        check()
        verified = self.loaded_model_inventory(should_stop=should_stop, deadline=deadline, force_refresh=True)
        check()
        if not isinstance(verified, dict) or verified.get("complete") is not True or verified.get("models") != []:
            reject("unload_unconfirmed")
        same_owner = getattr(self, "magnitude", None) is magnitude
        if (not same_owner
                or not magnitude.preflight_grant_current(model, route, grant)):
            reject("magnitude_capacity_owner_changed")
        admitted = False

        def admit() -> dict[str, Any]:
            nonlocal admitted
            check()
            if admitted:
                reject("magnitude_duplicate_admission")
            decision = post_unload_admission()
            if not isinstance(decision, dict) or decision.get("state") != "admitted":
                reject("magnitude_post_unload_admission_rejected")
            admitted = True
            return decision

        try:
            magnitude.prepare(model, deadline=deadline, should_stop=should_stop, post_unload_admission=admit,
                              preflight_grant=grant, preflight_route=route)
            self._invalidate_loaded_cache()
            loaded = self._magnitude_inventory_rows()
            if not admitted or len(loaded) != 1 or loaded[0]["name"] != model:
                raise RuntimeError("Magnitude residency unverified")
        except ModelPreparationAdmissionRejected:
            raise
        except Exception as exc:
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "magnitude_preparation_failed",
                "failure_type": type(exc).__name__, "operation_not_started": not admitted}, evicted) from exc
        return evicted

    def _basalt_inventory_rows(self, *, deadline: float | None = None,
                               should_stop: Any | None = None,
                               selected_readiness_model: str | None = None) -> list[dict[str, Any]]:
        """Strict native inventory; an explicit readiness-only read cannot authorize mutation."""
        basalt = getattr(self, "basalt", None)
        if basalt is None:
            return []
        if selected_readiness_model is not None:
            snapshot = basalt.selected_readiness_inventory(selected_readiness_model,
                                                           deadline=deadline, should_stop=should_stop)
        else:
            snapshot = basalt.inventory() if deadline is None else basalt.inventory(deadline=deadline, should_stop=should_stop)
        if (isinstance(snapshot, dict) and snapshot.get("complete") is False
                and snapshot.get("models") == []
                and snapshot.get("error") not in {"Basalt resident identity changed",
                    "Basalt native image capability changed", "Basalt inventory identity mismatch",
                    "Basalt exclusive residency violated"}):
            raise _BasaltInventoryIncomplete("Basalt inventory incomplete")
        if not isinstance(snapshot, dict) or snapshot.get("complete") is not True or not isinstance(snapshot.get("models"), list):
            raise RuntimeError("Basalt inventory incomplete")
        rows = snapshot["models"]
        if len(rows) > 1:
            raise RuntimeError("Basalt inventory has more than one owned model")
        for row in rows:
            if (not isinstance(row, dict) or row.get("backend") != "basalt-cuda"
                    or not isinstance(row.get("name"), str) or not basalt.supports(row["name"])
                    or row.get("model") != row["name"] or row.get("status") != "loaded"
                    or not isinstance(row.get("endpoint_id"), str) or not row["endpoint_id"]
                    or row.get("endpoint_url") != row["endpoint_id"]):
                raise RuntimeError("Basalt resident identity incomplete")
        return [{**row, "placement_observed": False} for row in rows]

    def _prepare_model_with_basalt(self, model: str, *, unload_others: bool, post_unload_admission: Any | None,
                                   should_stop: Any | None, deadline: float | None, cpu_only: bool,
                                   task_strategy: str | None = None) -> list[str]:
        basalt: BasaltProviderRouter | None = getattr(self, "basalt", None)

        def prepare_other(until: float | None) -> list[str]:
            return self._prepare_model_impl(model, unload_others=unload_others,
                post_unload_admission=post_unload_admission, should_stop=should_stop,
                deadline=until, cpu_only=cpu_only, task_strategy=task_strategy)

        if basalt is None or cpu_only:
            return prepare_other(deadline)
        limit = min(deadline if deadline is not None else float("inf"),
                    time.monotonic() + max(0.05, float(self.config.get("llama_cpp", {}).get("model_load_timeout_seconds", 90))))
        evicted: list[str] = []

        def reject(reason: str) -> NoReturn:
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": reason,
                                                       "operation_not_started": True}, evicted)

        def check() -> None:
            if _stop_requested(should_stop):
                raise ModelPreparationCancelled("Basalt provider admission cancelled", operation_not_started=True)
            if time.monotonic() >= limit:
                raise ModelPreparationNotStarted("Basalt provider admission deadline expired")

        check()
        selected = basalt.supports(model)
        native_route = None
        requires_resident_identity = False
        if selected:
            blocker = basalt.preparation_blocker(model)
            if blocker:
                reject(blocker)
            from .basalt_distribution import STQ3_REFERENCE
            if model == STQ3_REFERENCE["logical_model"] and not basalt.native_admission_valid(model):
                reject("basalt_native_identity_unverified")
            from .basalt_profiles import experimental_mini
            if experimental_mini(model):
                if not basalt.native_admission_valid(model):
                    reject("basalt_experimental_identity_missing")
            elif model != STQ3_REFERENCE["logical_model"] and not basalt.native_admission_valid(model):
                reject("basalt_native_identity_unverified")
            from .basalt_provider import BasaltProvider
            native_route = basalt.route_for_model(model)
            if native_route is None or native_route.logical_model != model:
                reject("basalt_native_identity_unverified")
            requires_resident_identity = experimental_mini(model) or BasaltProvider._native_proof_required(native_route)
        if selected and not callable(post_unload_admission):
            reject("basalt_post_unload_admission_required")
        # Before any mutation, wait briefly for a fresh authoritative inventory.
        # Never act on partial rows or retry the unload/load itself.
        inventory_limit = min(limit, time.monotonic() + _BASALT_INVENTORY_WAIT_SECONDS)

        def wait_for_inventory() -> None:
            check()
            remaining = inventory_limit - time.monotonic()
            if remaining <= 0:
                reject("basalt_inventory_incomplete")
            time.sleep(min(0.1, remaining))
            check()
            if time.monotonic() >= inventory_limit:
                reject("basalt_inventory_incomplete")

        while True:
            check()
            try:
                # This first selected-route observation only bounds startup
                # readiness; only the full mixed inventory below can authorize
                # action. Preserve the full read for the non-selected unload.
                own_rows = self._basalt_inventory_rows(deadline=inventory_limit, should_stop=should_stop,
                                                       selected_readiness_model=model if selected else None)
                check()
                if time.monotonic() >= inventory_limit:
                    reject("basalt_inventory_incomplete")
                break
            except _BasaltInventoryIncomplete:
                wait_for_inventory()
            except (ModelPreparationCancelled, ModelPreparationNotStarted, ModelPreparationAdmissionRejected):
                raise
            except Exception:
                reject("basalt_inventory_incomplete")
        if not selected:
            if own_rows:
                if not unload_others:
                    reject("basalt_other_model_loaded")
                if not self.unload_inventory_model(own_rows[0], should_stop=should_stop, deadline=limit):
                    reject("basalt_unload_unconfirmed")
                evicted.append(own_rows[0]["name"])
            try:
                return evicted + prepare_other(limit)
            except ModelPreparationAdmissionRejected as exc:
                raise ModelPreparationAdmissionRejected(exc.admission, evicted + exc.evicted_models) from exc
        # A healthy initial mixed-backend scan keeps the existing preparation
        # deadline; the brief readiness window bounds only repeated reads.
        first_mixed_read = True
        while True:
            check()
            snapshot = self.loaded_model_inventory(should_stop=should_stop,
                deadline=limit if first_mixed_read else inventory_limit, force_refresh=True)
            check()
            if not first_mixed_read and time.monotonic() >= inventory_limit:
                reject("basalt_inventory_incomplete")
            if isinstance(snapshot, dict) and snapshot.get("complete") is True and isinstance(snapshot.get("models"), list):
                break
            # Only a transiently unknown Basalt observation is eligible here;
            # malformed/other backends remain an immediate rejection.
            if (not isinstance(snapshot, dict) or snapshot.get("complete") is not False
                    or not isinstance(snapshot.get("models"), list)
                    or snapshot.get("errors") != {"basalt": "Basalt inventory incomplete"}
                    or any(isinstance(row, dict) and row.get("backend") == "basalt-cuda" for row in snapshot["models"])):
                reject("basalt_inventory_incomplete")
            first_mixed_read = False
            wait_for_inventory()
        def is_selected(row: Any) -> bool:
            return isinstance(row, dict) and row.get("backend") == "basalt-cuda" and row.get("name") == model

        def route_current() -> bool:
            same_owner = getattr(self, "basalt", None) is basalt
            return (native_route is not None and same_owner
                    and basalt.route_for_model(model) is native_route)

        def required_identity_verified(rows: list[Any]) -> bool:
            if not requires_resident_identity:
                return True
            if native_route is None or len(rows) != 1 or not route_current():
                return False
            row = rows[0]
            digest = row.get("digest")
            return (row.get("identity_verified") is True
                    and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest) is not None
                    and (model != STQ3_REFERENCE["logical_model"] or digest == STQ3_REFERENCE["sha256"])
                    and row.get("served_model") == native_route.native.alias
                    and type(row.get("context_length")) is int
                    and row["context_length"] == native_route.native.context)

        def reject_residency() -> None:
            # No generation was dispatched. Only a wholly non-mutating warm
            # refusal can also prove that preparation did not start.
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "basalt_residency_unverified",
                "operation_not_started": not evicted}, evicted)

        selected_rows = [row for row in snapshot["models"] if is_selected(row)]
        if not route_current() or (selected_rows and not required_identity_verified(selected_rows)):
            reject_residency()
        for row in snapshot["models"]:
            check()
            if is_selected(row):
                continue
            if not route_current():
                reject_residency()
            if not unload_others:
                reject("basalt_other_model_loaded")
            if not self.unload_inventory_model(row, should_stop=should_stop, deadline=limit):
                reject("basalt_unload_unconfirmed")
            evicted.append(str(row.get("name") or row.get("model") or ""))
        check()
        verified = self.loaded_model_inventory(should_stop=should_stop, deadline=limit, force_refresh=True)
        if (not isinstance(verified, dict) or verified.get("complete") is not True or not isinstance(verified.get("models"), list)
                or any(not is_selected(row) for row in verified["models"])):
            reject("basalt_unload_unconfirmed")
        if not route_current():
            reject_residency()
        if verified["models"]:
            if not required_identity_verified(verified["models"]):
                reject_residency()
            return evicted  # Already resident; mandatory bound identity confirmed.
        assert callable(post_unload_admission)
        admitted = False
        def admit() -> dict[str, Any]:
            nonlocal admitted
            check()
            if not route_current():
                reject_residency()
            if admitted:
                reject("basalt_duplicate_admission")
            try:
                decision = post_unload_admission()
            except Exception as exc:
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "post_unload_admission_failed",
                    "failure_type": type(exc).__name__}, evicted) from exc
            if not isinstance(decision, dict) or decision.get("state") != "admitted":
                rejected = dict(decision) if isinstance(decision, dict) else {}
                rejected.update(state="rejected", reason=rejected.get("reason", "post_unload_admission_rejected"))
                raise ModelPreparationAdmissionRejected(rejected, evicted)
            if not route_current():
                reject_residency()
            admitted = True
            return decision
        from .basalt_provider import BasaltPreStartRefusal
        try:
            basalt.prepare(model, deadline=limit, should_stop=should_stop, admit=admit)
        except BasaltPreStartRefusal as exc:
            # The selected native worker did not start, but the mixed-route
            # preparation may already have evicted other models. Preserve
            # those receipts and do not claim a wholly unstarted operation.
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": exc.reason,
                "operation_not_started": not evicted}, evicted) from exc
        self._invalidate_loaded_cache()
        loaded = self.loaded_model_inventory(should_stop=should_stop, deadline=limit, force_refresh=True)
        if (not admitted or not isinstance(loaded, dict) or loaded.get("complete") is not True or not isinstance(loaded.get("models"), list)
                or len(loaded["models"]) != 1 or not is_selected(loaded["models"][0])
                or not route_current() or not required_identity_verified(loaded["models"])):
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "basalt_residency_unverified"}, evicted)
        return evicted

    def _prepare_model_impl(
        self, model: str, *, unload_others: bool, post_unload_admission: Any | None,
        should_stop: Any | None, deadline: float | None, cpu_only: bool,
        task_strategy: str | None = None,
    ) -> list[str]:
        model = str(model or "").strip()
        if not model:
            raise ValueError("model is required")

        load_timeout = max(0.05, float(self.config.get("llama_cpp", {}).get("model_load_timeout_seconds", 90)))
        prepare_deadline = time.monotonic() + load_timeout
        if deadline is not None:
            prepare_deadline = min(prepare_deadline, float(deadline))

        def stopped() -> bool:
            return _stop_requested(should_stop)

        load_started = False

        def check_active() -> None:
            if stopped():
                raise ModelPreparationCancelled("model preparation cancelled", operation_not_started=not load_started)
            if time.monotonic() >= prepare_deadline:
                if not load_started:
                    raise ModelPreparationNotStarted("model preparation deadline expired")
                raise TimeoutError("model preparation deadline expired")

        def require_model_residency(row: dict[str, Any] | None, *, allow_resident_hybrid: bool = False) -> None:
            size = row.get("size_bytes") if isinstance(row, dict) else None
            vram = row.get("vram_bytes") if isinstance(row, dict) else None
            cpu = row.get("cpu_bytes") if isinstance(row, dict) else None
            placement_observed = isinstance(row, dict) and row.get("placement_observed") is True
            if type(size) is not int or size <= 0:
                size = 0
            if type(vram) is not int or vram < 0:
                vram = -1
            if type(cpu) is not int or cpu < 0:
                cpu = -1
            if cpu_only:
                if placement_observed and size > 0 and vram == 0 and cpu == size:
                    return
                reason = "ollama_cpu_residency_unverified"
            else:
                if placement_observed and size > 0 and vram >= size and cpu == 0:
                    return
                if (
                    allow_resident_hybrid
                    and row is not None
                    and row.get("placement_observed") is True
                    and size > 0 and 0 < vram <= size and cpu >= 0
                    and vram + cpu == size and cpu > 0
                ):
                    return
                reason = "ollama_cpu_offload_forbidden" if cpu > 0 else "ollama_gpu_residency_unverified"
            resident_name = row.get("name") if isinstance(row, dict) else None
            unloaded = self.unload_model(resident_name or model, should_stop=stopped, deadline=prepare_deadline)
            raise ModelPreparationAdmissionRejected({
                "state": "rejected",
                "reason": reason,
                "cpu_bytes": cpu if cpu >= 0 else None,
                "unload_confirmed": unloaded,
            })

        check_active()
        llama_options = self.config.get("llama_cpp", {})
        mixed_target = (managed_cuda_admission(llama_options)
                        and model in managed_model_names(llama_options))
        if mixed_target:
            if not callable(post_unload_admission):
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_vram_admission_required"})
            selected = self.llama_cpp._entry(model)
            if selected is None:
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_cuda_route_unavailable"})
            managed_status = self.llama_cpp_managed.status()
            managed_online = isinstance(managed_status, dict) and managed_status.get("online") is True
            if (isinstance(managed_status, dict) and managed_status.get("online") is True
                    and not str(managed_status.get("mode", "")).startswith("CUDA")):
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_cuda_device_unavailable"})

            def fallback_to_ollama(already_evicted: list[str]) -> list[str] | None:
                if llama_options.get("lazy_load_models") is True or llama_options.get("fallback_to_ollama") is not True:
                    return None
                reused = self._mixed_fallback_model == model and self._mixed_fallback_guard is not None
                guard = self._mixed_fallback_guard if reused else self._reserve_mixed_cuda_endpoint()
                if guard is None:
                    return None
                if not reused:
                    # Retain ownership even on an uncertain load outcome. Ollama
                    # can remain resident after a timeout or transport failure.
                    self._mixed_fallback_guard = guard
                    self._mixed_fallback_model = model
                self._mixed_fallback_admitted = False
                self._mixed_fallback_preparing = True
                try:
                    prepared = self._prepare_ollama_fallback(model, unload_others=unload_others,
                        post_unload_admission=post_unload_admission, should_stop=stopped,
                        deadline=prepare_deadline, task_strategy=task_strategy)
                    self._mixed_fallback_admitted = True
                    return already_evicted + prepared
                finally:
                    self._mixed_fallback_preparing = False

            if not managed_online:
                managed_should_stop = lambda: stopped() or time.monotonic() >= prepare_deadline
                if not self.llama_cpp_managed.ensure_running(should_stop=managed_should_stop):
                    check_active()
                    fallback = fallback_to_ollama([])
                    if fallback is not None:
                        return fallback
                    try:
                        startup_error = str(self.llama_cpp_managed.status().get("last_error", ""))
                    except Exception:
                        startup_error = "managed runtime status unavailable"
                    import logging
                    logging.getLogger(__name__).warning(
                        "Managed llama.cpp startup rejected reason=%s detail=%s",
                        getattr(self.llama_cpp_managed, "_startup_failure_reason", None), startup_error,
                    )
                    admission = {
                        "state": "rejected",
                        "reason": "mixed_managed_backend_unavailable",
                    }
                    if startup_error:
                        admission["detail"] = startup_error
                    raise ModelPreparationAdmissionRejected(admission)

            snapshot = self.loaded_model_inventory(should_stop=stopped, deadline=prepare_deadline, force_refresh=True)
            if not isinstance(snapshot, dict) or snapshot.get("complete") is not True or not isinstance(snapshot.get("models"), list):
                fallback = fallback_to_ollama([])
                if fallback is not None:
                    return fallback
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_inventory_incomplete"})
            configured_context = selected[0].get("context_length")
            profile_kwargs: _ProfileOptions = {"task_strategy": task_strategy} if task_strategy is not None else {}
            if (not isinstance(configured_context, int) or isinstance(configured_context, bool)
                    or configured_context < self.model_policy.profile(model, **profile_kwargs).num_ctx):
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_cuda_context_insufficient"})
            evicted: list[str] = []

            def is_selected_cuda(row: Any) -> bool:
                return (isinstance(row, dict) and row.get("backend") == "llama.cpp-cuda"
                        and row.get("name") == model and row.get("endpoint_url") == selected[1])

            selected_loaded = False
            for row in snapshot["models"]:
                check_active()
                if is_selected_cuda(row):
                    if row.get("status") != "loaded":
                        raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_cuda_residency_unverified"}, evicted)
                    selected_loaded = True
                    continue
                if not isinstance(row, dict) or not unload_others:
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_other_model_loaded"}, evicted)
                if not self.unload_inventory_model(row, should_stop=stopped, deadline=prepare_deadline):
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_unload_unconfirmed"}, evicted)
                evicted.append(str(row.get("name") or row.get("model") or ""))
            if evicted:
                check_active()
                verified = self.loaded_model_inventory(should_stop=stopped, deadline=prepare_deadline, force_refresh=True)
                if (not isinstance(verified, dict) or verified.get("complete") is not True or not isinstance(verified.get("models"), list)
                        or any(not is_selected_cuda(row) or row.get("status") != "loaded" for row in verified["models"])):
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_unload_unconfirmed"}, evicted)
                selected_loaded = any(is_selected_cuda(row) for row in verified["models"])
            if post_unload_admission is not None and not selected_loaded:
                check_active()
                try:
                    admission = post_unload_admission()
                except Exception as exc:
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "post_unload_admission_failed",
                        "failure_type": type(exc).__name__}, evicted) from exc
                if not isinstance(admission, dict) or admission.get("state") != "admitted":
                    rejected = dict(admission) if isinstance(admission, dict) else {}
                    rejected.update({"state": "rejected", "reason": rejected.get("reason", "post_unload_admission_rejected")})
                    raise ModelPreparationAdmissionRejected(rejected, evicted)
            check_active()
            load_started = True
            if self.llama_cpp.ensure_model(model, timeout=max(0.05, prepare_deadline - time.monotonic()),
                                           should_stop=stopped, deadline=prepare_deadline):
                check_active()
                loaded = self.loaded_model_inventory(should_stop=stopped, deadline=prepare_deadline, force_refresh=True)
                if (isinstance(loaded, dict) and loaded.get("complete") is True
                        and isinstance(loaded.get("models"), list) and len(loaded["models"]) == 1
                        and is_selected_cuda(loaded["models"][0]) and loaded["models"][0].get("status") == "loaded"):
                    return evicted
                raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_cuda_residency_unverified"}, evicted)
            check_active()
            fallback = fallback_to_ollama(evicted)
            if fallback is not None:
                return fallback
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "mixed_cuda_load_unavailable"}, evicted)
        # llama.cpp loads the configured GGUF in its local server. Avoid also
        # loading that same model into Ollama when the SYCL endpoint is ready.
        llama_enabled = str(self.config.get("llama_cpp", {}).get("mode", "auto")).strip().lower() != "off"
        if post_unload_admission is not None and llama_enabled and self.llama_cpp.supports_model(model):
            raise ModelPreparationAdmissionRejected({
                "state": "rejected", "reason": "post_unload_admission_unsupported_backend",
                "vram_admission": "rejected", "vram_admission_phase": "post_unload",
            })
        load_started = True
        if self.llama_cpp.ensure_model(
            model,
            timeout=max(0.05, min(load_timeout, prepare_deadline - time.monotonic())),
            should_stop=stopped,
            deadline=prepare_deadline,
        ):
            return []
        if self.config.get("_preprocessing_cuda") or self.config.get("_preprocessing_igpu"):
            defer_reason = getattr(self.llama_cpp, "model_preparation_defer_reason", None)
            reason = defer_reason() if callable(defer_reason) else None
            if reason:
                # Route publication/admission failed before sending a model-load
                # request. This is a safe deferred preprocessing attempt, not a
                # failed physical model startup.
                raise ModelPreparationNotStarted(f"native preprocessing {reason}")
        if required_inference_device() is not None:
            raise ModelPreparationAdmissionRejected({
                "state": "rejected",
                "reason": "inference_route_unavailable",
                "retryable": False,
            })
        check_active()
        if llama_enabled and not bool(self.config.get("llama_cpp", {}).get("fallback_to_ollama", True)) and self.llama_cpp.supports_model(model):
            raise RuntimeError("configured llama.cpp SYCL model is not available")
        if not self.ensure_running(should_stop=stopped, deadline=prepare_deadline):
            check_active()
            raise RuntimeError("Ollama is not available")
        check_active()

        profile_kwargs = {"background": True, "resource_device": "cpu"} if cpu_only else {}
        if task_strategy is not None:
            profile_kwargs["task_strategy"] = task_strategy
        profile = self.model_policy.profile(model, **profile_kwargs)
        self._invalidate_loaded_cache()
        details = self.loaded_model_details(should_stop=stopped, deadline=prepare_deadline)
        check_active()
        evicted = []
        if self._is_embedding_model(model):
            current = next((row for row in details if str(row.get("name", "")) == model), None)
        else:
            matches = self._matching_ollama_residents(details, model, profile.num_ctx, require_digest=True)
            current = matches[0] if matches else None

        if unload_others:
            for row in details:
                check_active()
                name = str(row.get("name", "") or "")
                if row is not current and name and self.unload_model(name, should_stop=stopped, deadline=prepare_deadline):
                    evicted.append(name)
                check_active()

        # A same-name runner with a different or unknown digest/context must
        # not be reused, even when unrelated models are allowed to remain.
        if current is None and not self._is_embedding_model(model) and model not in evicted:
            stale = next((row for row in details if row.get("name") == model), None)
            if stale is not None:
                check_active()
                if self.unload_model(model, should_stop=stopped, deadline=prepare_deadline):
                    evicted.append(model)
                else:
                    raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": "ollama_unload_unconfirmed"}, evicted)
                check_active()

        if current is not None:
            current_context = current.get("context_length")
            context_sufficient = type(current_context) is int and current_context >= profile.num_ctx
            require_model_residency(current, allow_resident_hybrid=context_sufficient)
            if context_sufficient:
                return evicted

        # A runner loaded with a smaller context cannot be safely reused for a larger
        # request. Explicitly unload it so Ollama recreates the runner with num_ctx.
        if current is not None:
            check_active()
            if self.unload_model(model, should_stop=stopped, deadline=prepare_deadline):
                evicted.append(model)
            check_active()

        if post_unload_admission is not None:
            check_active()
            try:
                admission = post_unload_admission()
            except Exception as exc:
                raise ModelPreparationAdmissionRejected({
                    "state": "rejected", "reason": "post_unload_admission_failed",
                    "vram_admission": "rejected", "vram_admission_phase": "post_unload",
                    "failure_type": type(exc).__name__,
                }, evicted) from exc
            if not isinstance(admission, dict) or admission.get("state") != "admitted":
                rejected_admission = dict(admission) if isinstance(admission, dict) else {}
                rejected_admission["state"] = "rejected"
                rejected_admission.setdefault("reason", "post_unload_admission_rejected")
                rejected_admission.setdefault("vram_admission", "rejected")
                rejected_admission.setdefault("vram_admission_phase", "post_unload")
                raise ModelPreparationAdmissionRejected(rejected_admission, evicted)
            check_active()

        load_started = True
        keep_alive = self.config.get("ollama", {}).get("keep_alive", "24h")
        if self._is_embedding_model(model):
            # Ollama's EmbedHandler returns after loading when input is an
            # empty list. A list containing an empty string still runs the
            # encoder and would be an additional, unbudgeted inference.
            payload = {"model": model, "input": [], "keep_alive": keep_alive}
            result = self.request(
                "/api/embed", payload,
                timeout=max(0.05, min(self.timeout, prepare_deadline - time.monotonic())),
                should_stop=stopped, deadline=prepare_deadline,
            )
        else:
            payload = {
                "model": model,
                "prompt": "",
                "stream": False,
                "keep_alive": keep_alive,
                "options": {"num_ctx": profile.num_ctx, "num_predict": 0},
            }
            if cpu_only:
                payload["options"].update(num_gpu=0, num_thread=int(self.config["ollama"].get("num_threads", 1)))
            result = self.request(
                "/api/generate", payload,
                timeout=max(0.05, min(self.timeout, prepare_deadline - time.monotonic())),
                should_stop=stopped, deadline=prepare_deadline,
            )
        if result.get("preempted") or stopped():
            raise ModelPreparationCancelled("model preparation cancelled")
        if time.monotonic() >= prepare_deadline:
            raise TimeoutError("model preparation deadline expired")
        if "error" in result:
            error = str(result.get("error", "model load failed"))
            if error.startswith("HTTP 404:"):
                try:
                    error_payload = json.loads(error.partition(":")[2].strip())
                except (json.JSONDecodeError, TypeError, UnicodeError):
                    error_payload = None
                detail = error_payload.get("error") if isinstance(error_payload, dict) else None
                if isinstance(detail, str) and re.search(
                    r"\bmodel\b.*\bnot found\b", detail, re.IGNORECASE | re.DOTALL,
                ):
                    raise OllamaModelNotFoundError(error)
            raise RuntimeError(error)
        self._invalidate_loaded_cache()
        details = self.loaded_model_details(should_stop=stopped, deadline=prepare_deadline)
        check_active()
        if self._is_embedding_model(model):
            resident = next((row for row in details if str(row.get("name", "")) == model), None)
        else:
            matches = self._matching_ollama_residents(details, model, profile.num_ctx)
            resident = matches[0] if matches else None
        require_model_residency(resident)
        return evicted

    def supports_post_unload_admission(self, model: str) -> bool:
        """Whether this model uses Ollama's unload-then-load preparation path."""
        try:
            magnitude = getattr(self, "magnitude", None)
            if magnitude is not None and magnitude.supports(model):
                return True
            if (basalt := getattr(self, "basalt", None)) is not None and basalt.supports(model):
                return True
            llama = self.config.get("llama_cpp", {})
            if managed_cuda_admission(llama) and model in managed_model_names(llama):
                return True
            if str(self.config.get("llama_cpp", {}).get("mode", "auto")).strip().lower() == "off":
                return bool(self.config.get("ollama", {}).get("enabled", False))
            return not bool(self.llama_cpp.supports_model(model))
        except Exception:
            return False

    def requires_post_unload_admission(self, model: str) -> bool:
        magnitude = getattr(self, "magnitude", None)
        if magnitude is not None and magnitude.supports(model):
            return True
        if (basalt := getattr(self, "basalt", None)) is not None and basalt.supports(model):
            return True
        llama = self.config.get("llama_cpp", {})
        return bool(managed_cuda_admission(llama)
                    and model in managed_model_names(llama))

    def unload_model(
        self,
        model: str,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> bool:
        magnitude = getattr(self, "magnitude", None)
        if magnitude is not None and magnitude.supports(model):
            # Name-only unload has no retained owner proof.
            return magnitude.service is None
        if (basalt := getattr(self, "basalt", None)) is not None and basalt.supports(model):
            try:
                rows = self._basalt_inventory_rows()
                return not rows or self.unload_inventory_model(rows[0], should_stop=should_stop, deadline=deadline)
            except Exception:
                return False
        if self._mixed_fallback_model == model and self._mixed_fallback_guard is not None:
            return self.unload_inventory_model({"name": model, "backend": "ollama"},
                                               should_stop=should_stop, deadline=deadline)
        if self.llama_cpp.supports_model(model) and (
            self.llama_cpp.ready_for_model(model)
            if should_stop is None and deadline is None
            else self.llama_cpp.ready_for_model(model, should_stop=should_stop, deadline=deadline)
        ):
            if should_stop is None and deadline is None:
                return self.llama_cpp.unload_model(model)
            return self.llama_cpp.unload_model(model, should_stop=should_stop, deadline=deadline)
        if not bool(self.config.get("llama_cpp", {}).get("fallback_to_ollama", True)):
            return False
        endpoint = "/api/generate"
        payload: dict[str, Any] = {"model": model, "prompt": "", "keep_alive": 0, "options": {"num_predict": 0}}
        if self._is_embedding_model(model):
            payload = {"model": model, "keep_alive": 0, "input": []}
            endpoint = "/api/embed"
        result = self.request(endpoint, payload, should_stop=should_stop, deadline=deadline)
        ok = isinstance(result, dict) and "error" not in result
        if endpoint == "/api/generate":
            # A completed generation alone does not acknowledge the unload.
            ok = ok and result.get("done_reason") == "unload"
        if ok:
            self._invalidate_loaded_cache()
        return ok

    def loaded_model_inventory(
        self,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
        force_refresh: bool = True,
        include_llama: bool = True,
        include_basalt: bool = True,
        include_magnitude: bool | None = None,
        single_attempt: bool = False,
    ) -> dict[str, Any]:
        """Read fresh, endpoint-identified inventory without empty-on-error fallback."""
        backends: dict[str, dict[str, Any]] = {}
        rows: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        if bool(self.config.get("ollama", {}).get("enabled", False)):
            endpoint_id = self.base_url
            endpoint_status = "unknown"
            endpoint_rows: list[dict[str, Any]] = []
            try:
                if _stop_requested(should_stop):
                    raise InterruptedError("inventory cancelled")
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("inventory deadline exceeded")
                response = self.request(
                    "/api/ps",
                    timeout=None if deadline is None else max(0.0, deadline - time.monotonic()),
                    should_stop=should_stop,
                    deadline=deadline,
                    single_attempt=single_attempt,
                )
                if not isinstance(response, dict) or "error" in response or not isinstance(response.get("models"), list):
                    raise RuntimeError("Ollama inventory unavailable or malformed")
                malformed = False
                identities: set[str] = set()
                for index, row in enumerate(response["models"]):
                    if not isinstance(row, dict):
                        errors[f"ollama:{endpoint_id}:row:{index}"] = "model row is not an object"
                        malformed = True
                        continue
                    name = next(
                        (value.strip() for field in ("name", "model") if isinstance((value := row.get(field)), str) and value.strip()),
                        "",
                    )
                    if not name:
                        errors[f"ollama:{endpoint_id}:row:{index}"] = "model row has no usable name or model"
                        malformed = True
                        continue
                    identity = ollama_model_identity(name)
                    if identity in identities:
                        errors[f"ollama:{endpoint_id}:row:{index}"] = "duplicate model identity"
                        malformed = True
                        continue
                    identities.add(identity)
                    endpoint_rows.append({**row, "name": name, "model": str(row.get("model") or name), "backend": "ollama", "endpoint_id": endpoint_id})
                endpoint_status = "unknown" if malformed else "complete"
                if malformed:
                    raise ValueError("Ollama inventory contains malformed model rows")
                rows.extend(endpoint_rows)
            except Exception as exc:
                errors.setdefault(f"ollama:{endpoint_id}", "cancelled" if _stop_requested(should_stop) else str(exc) or type(exc).__name__)
            backends["ollama"] = {
                "complete": endpoint_status == "complete",
                "endpoints": {endpoint_id: endpoint_status},
                "models": endpoint_rows,
            }

        llama_settings = self.config.get("llama_cpp", {})
        llama_models = llama_settings.get("models", {}) if isinstance(llama_settings, dict) else {}
        llama_mode = str(llama_settings.get("mode", "auto")).strip().lower() if isinstance(llama_settings, dict) else "off"
        include_llama_inventory = bool(include_llama and llama_mode in {"auto", "on"}
                                       and isinstance(llama_models, dict) and llama_models)
        lazy_llama_inventory = include_llama_inventory and llama_settings.get("lazy_load_models") is True

        def collect_llama_inventory() -> None:
            endpoint_status: dict[str, str] = {}
            endpoint_rows: list[dict[str, Any]] = []
            dormant_endpoints: dict[str, float] = {}
            try:
                snapshot = self.llama_cpp.loaded_model_inventory(
                    should_stop=should_stop, deadline=deadline, force_refresh=force_refresh,
                )
                if not isinstance(snapshot, dict) or snapshot.get("complete") is not True or not isinstance(snapshot.get("models"), list):
                    raise RuntimeError("llama.cpp inventory incomplete")
                raw_endpoints = snapshot.get("endpoints")
                if not isinstance(raw_endpoints, dict) or any(value != "complete" for value in raw_endpoints.values()):
                    raise RuntimeError("llama.cpp endpoint inventory incomplete")
                endpoint_status = {str(key): str(value) for key, value in raw_endpoints.items()}
                raw_dormant = snapshot.get("dormant_endpoints", {})
                if (not isinstance(raw_dormant, dict)
                        or any(endpoint_status.get(url) != "complete"
                               or type(observed) not in (int, float) or not math.isfinite(observed)
                               or observed < 0 or observed > time.monotonic()
                               for url, observed in raw_dormant.items())):
                    raise RuntimeError("llama.cpp dormant inventory receipt is malformed")
                dormant_endpoints = dict(raw_dormant)
                for index, row in enumerate(snapshot["models"]):
                    if not isinstance(row, dict):
                        raise ValueError(f"llama.cpp model row {index} is not an object")
                    name = next(
                        (value.strip() for field in ("name", "model") if isinstance((value := row.get(field)), str) and value.strip()),
                        "",
                    )
                    endpoint_id = str(row.get("endpoint_url", "")).strip()
                    if (not name or not endpoint_id or endpoint_status.get(endpoint_id) != "complete"
                            or endpoint_id in dormant_endpoints):
                        raise ValueError(f"llama.cpp model row {index} has incomplete identity")
                    endpoint_rows.append({**row, "name": name, "model": str(row.get("model") or name), "backend": str(row.get("backend") or "llama.cpp-sycl"), "endpoint_id": endpoint_id})
                rows.extend(endpoint_rows)
            except Exception as exc:
                errors["llama.cpp"] = "cancelled" if _stop_requested(should_stop) else str(exc) or type(exc).__name__
                if not endpoint_status:
                    endpoint_status = {"llama.cpp": "unknown"}
            backends["llama_cpp"] = {
                "complete": not any(value != "complete" for value in endpoint_status.values()) and "llama.cpp" not in errors,
                "endpoints": endpoint_status,
                "models": endpoint_rows,
                **({"dormant_endpoints": dormant_endpoints} if dormant_endpoints and "llama.cpp" not in errors else {}),
            }

        if include_llama_inventory and not lazy_llama_inventory:
            collect_llama_inventory()

        if include_basalt and getattr(self, "basalt", None) is not None:
            try:
                if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
                    raise RuntimeError("Basalt inventory cancelled or expired")
                native_rows = self._basalt_inventory_rows(deadline=deadline, should_stop=should_stop)
                rows.extend(native_rows)
                backends["basalt"] = {"complete": True, "models": native_rows,
                                      "endpoints": {row["endpoint_id"]: "complete" for row in native_rows}}
            except Exception as exc:
                errors["basalt"] = ("Basalt inventory incomplete" if isinstance(exc, _BasaltInventoryIncomplete)
                                    else "Basalt inventory identity unverified")
                backends["basalt"] = {"complete": False, "models": [], "endpoints": {"basalt": "unknown"}}

        # Existing callers excluding native providers via include_basalt=False
        # need only Ollama inventory (not a same-name Magnitude model).
        if (include_basalt if include_magnitude is None else include_magnitude) and getattr(self, "magnitude", None) is not None:
            try:
                if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
                    raise RuntimeError("Magnitude inventory cancelled or expired")
                native_rows = self._magnitude_inventory_rows()
                rows.extend(native_rows)
                backends["magnitude"] = {"complete": True, "models": native_rows,
                    "endpoints": {row["endpoint_id"]: "complete" for row in native_rows} or {"magnitude": "complete"}}
            except Exception:
                errors["magnitude"] = "Magnitude resident inventory incomplete or identity unverified"
                backends["magnitude"] = {"complete": False, "models": [], "endpoints": {"magnitude": "unknown"}}

        # A dormant local socket witness is request-local, not a standing
        # empty inventory. Observe lazy native last, after ordinary/other
        # native provider reads, so no unrelated wait ages the receipt.
        if lazy_llama_inventory:
            collect_llama_inventory()

        return {
            "complete": all(item["complete"] for item in backends.values()),
            "backend_available": bool(backends) and any(item["complete"] for item in backends.values()),
            "observed_at_monotonic": time.monotonic(),
            "backends": backends,
            "models": rows,
            "errors": errors,
        }

    def unload_inventory_model(
        self,
        row: dict[str, Any],
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> bool:
        """Unload one inventory row through the backend and endpoint that owns it."""
        name = str(row.get("name") or row.get("model") or "").strip()
        if not name:
            return False
        backend = str(row.get("backend", ""))
        if backend == "magnitude":
            magnitude = getattr(self, "magnitude", None)
            if magnitude is None or not magnitude.supports(name):
                return False
            try:
                result = magnitude.unload(row, deadline=deadline, should_stop=should_stop)
                if result:
                    self._invalidate_loaded_cache()
                return bool(result)
            except (OSError, RuntimeError, TimeoutError, ValueError):
                return False
        if backend == "basalt-cuda":
            basalt = getattr(self, "basalt", None)
            endpoint = row.get("endpoint_id")
            if basalt is None or not isinstance(endpoint, str) or not endpoint:
                return False
            try:
                if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
                    return False
                fresh = self._basalt_inventory_rows()
                if len(fresh) != 1 or fresh[0]["name"] != name or fresh[0]["endpoint_id"] != endpoint:
                    return False
                if not basalt.unload(name, endpoint):
                    return False
                self._invalidate_loaded_cache()
                return not self._basalt_inventory_rows()
            except Exception:
                return False
        if backend == "ollama":
            if not bool(self.config.get("ollama", {}).get("enabled", False)):
                return False
            endpoint = str(getattr(self, "base_url", "")).rstrip("/")
            if not endpoint or any(
                not isinstance(row[key], str) or row[key].rstrip("/") != endpoint
                for key in ("endpoint_id", "endpoint_url") if key in row
            ):
                # Inventory from another server must never unload a local model
                # with the same name. Internal name-only requests target base_url.
                return False
            exact_unload: tuple[str, str] | None = None
            if "endpoint_id" in row or "endpoint_url" in row or "digest" in row:
                digest = row.get("digest")
                if not isinstance(digest, str) or not digest.strip():
                    return False
                inventory = self.loaded_model_inventory(should_stop=should_stop, deadline=deadline,
                                                   force_refresh=True, include_llama=False, include_basalt=False)
                matches = [item for item in inventory.get("models", []) if isinstance(item, dict)
                           and ollama_model_identity(str(item.get("name") or "")) == ollama_model_identity(name)]
                if (inventory.get("complete") is not True or len(matches) != 1
                        or matches[0].get("backend") != "ollama"
                        or matches[0].get("endpoint_id") != endpoint or matches[0].get("digest") != digest):
                    return False
                exact_unload = (endpoint, digest)
            response = self._request_stream_tracked(
                "/api/generate", {"model": name, "prompt": "", "keep_alive": 0, "options": {"num_predict": 0}}, None,
                timeout=None if deadline is None else max(0.0, deadline - time.monotonic()),
                should_stop=should_stop, deadline=deadline, force_ollama=True,
                **({"exact_unload": exact_unload} if exact_unload is not None else {}),
            )
            ok = isinstance(response, dict) and "error" not in response and response.get("done_reason") == "unload"
            if ok:
                self._invalidate_loaded_cache()
                ok = self._confirm_mixed_fallback_unloaded(name, should_stop=should_stop, deadline=deadline)
            return ok
        endpoint_url = str(row.get("endpoint_id") or row.get("endpoint_url") or "").strip()
        if backend in {"llama.cpp-sycl", "llama.cpp-cuda", "llama.cpp-cpu", "llama.cpp-vulkan"} and endpoint_url:
            served = str(row.get("served_model") or name).strip()
            if not self.llama_cpp.inventory_route_matches(name, served, endpoint_url):
                return False
            return bool(self.llama_cpp.unload_model(served, endpoint_url=endpoint_url, should_stop=should_stop, deadline=deadline))
        return False

    def unload_configured_models(
        self,
        *,
        timeout_seconds: float = 3.0,
        should_stop: Any | None = None,
        deadline: float | None = None,
        include_llama: bool = True,
    ) -> dict[str, Any]:
        """Request bounded unload and verify the resulting loaded-model state.

        Pause never starts a backend or loads a model. One deadline covers both
        ``/api/ps`` queries and all unload requests. An unload acknowledgement alone
        is not treated as proof that the model left the loaded set. An empty loaded
        set does not prove that physical VRAM was reclaimed.
        """
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a finite positive number")

        timeout = min(float(timeout_seconds), _GAMING_UNLOAD_MAX_TIMEOUT_SECONDS)
        unload_deadline = time.monotonic() + timeout
        if deadline is not None:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
                raise ValueError("deadline must be a finite monotonic timestamp")
            unload_deadline = min(unload_deadline, float(deadline))
        unloaded: list[str] = []
        failed: dict[str, str] = {}
        ollama_enabled = bool(self.config.get("ollama", {}).get("enabled", False))
        ollama_endpoint = str(
            getattr(self, "base_url", "")
            or self.config.get("server", {}).get("ollama_url", "")
            or "default"
        ).rstrip("/")

        def request_ollama(endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            remaining = min(timeout, max(0.0, unload_deadline - time.monotonic()))
            return self.request(
                endpoint, payload, timeout=remaining,
                should_stop=should_stop, deadline=unload_deadline,
            )

        if _stop_requested(should_stop):
            return {
                "success": False,
                "backend_available": False,
                "unloaded": unloaded,
                "failed": {"operation": "unload cancelled"},
                "cancelled": True,
                "requested": [],
                "remaining": None,
                "verified": False,
                "complete": False,
                "unverified": True,
                "physical_vram_reclaimed": False,
            }
        if time.monotonic() >= unload_deadline:
            return {
                "success": False,
                "backend_available": False,
                "unloaded": unloaded,
                "failed": {"operation": "unload deadline exceeded"},
                "requested": [],
                "remaining": None,
                "verified": False,
                "complete": False,
                "unverified": True,
                "physical_vram_reclaimed": False,
            }

        llama_settings = self.config.get("llama_cpp", {})
        llama_models = llama_settings.get("models", {}) if isinstance(llama_settings, dict) else {}
        llama_mode = str(llama_settings.get("mode", "auto")).strip().lower() if isinstance(llama_settings, dict) else "off"
        llama_configured = llama_mode in {"auto", "on"} and isinstance(llama_models, dict) and bool(llama_models)
        # Pause checks every configured auto/on endpoint. A failed or empty
        # convenience probe cannot distinguish an empty inventory from failure.
        llama_active = include_llama and llama_configured

        backend_names = ((["ollama"] if ollama_enabled else []) + (["llama_cpp"] if llama_active else [])
                         + (["basalt"] if getattr(self, "basalt", None) is not None else [])
                         + (["magnitude"] if getattr(self, "magnitude", None) is not None else []))
        if not backend_names:
            reason = "no configured llama.cpp models" if not llama_configured else "backend unavailable"
            return {
                "success": False, "backend_available": False, "unloaded": unloaded,
                "failed": {"backend": reason}, "requested": [], "remaining": None,
                "verified": False, "complete": False, "unverified": True,
                "physical_vram_reclaimed": False,
            }

        last_llama_endpoint_status: dict[str, str] = {}
        last_llama_urls: dict[str, str] = {}
        last_basalt_urls: dict[str, str] = {}
        last_magnitude_endpoints: dict[str, str] = {}

        def read_magnitude_inventory() -> tuple[list[dict[str, Any]], dict[str, str]]:
            rows = self._magnitude_inventory_rows()
            if rows:
                last_magnitude_endpoints.clear()
                last_magnitude_endpoints.update({row["endpoint_id"]: "complete" for row in rows})
            elif not last_magnitude_endpoints:
                last_magnitude_endpoints["owned-magnitude"] = "complete"
            return rows, dict(last_magnitude_endpoints)

        def read_basalt_inventory() -> tuple[list[dict[str, Any]], dict[str, str]]:
            rows = self._basalt_inventory_rows()
            if rows:
                last_basalt_urls.clear()
                last_basalt_urls.update({row["endpoint_id"]: "complete" for row in rows})
            elif not last_basalt_urls:
                last_basalt_urls["owned-basalt"] = "complete"
            return rows, dict(last_basalt_urls)

        def read_llama_inventory() -> tuple[list[dict[str, Any]], dict[str, str]]:
            inventory_reader = getattr(self.llama_cpp, "loaded_model_inventory", None)
            if callable(inventory_reader):
                snapshot = inventory_reader(
                    should_stop=should_stop, deadline=unload_deadline, force_refresh=True,
                )
                if not isinstance(snapshot, dict):
                    raise RuntimeError("llama.cpp inventory incomplete")
                rows = snapshot.get("models")
                if not isinstance(rows, list):
                    raise RuntimeError("llama.cpp inventory incomplete")
                configured_endpoints = {
                    cfg["url"]: "complete"
                    for cfg in llama_models.values()
                    if isinstance(cfg, dict) and cfg.get("url")
                }
                if "endpoints" not in snapshot:
                    endpoints = {
                        str(row["endpoint_url"]): "complete"
                        for row in rows
                        if isinstance(row, dict) and row.get("endpoint_url")
                    } or dict(configured_endpoints)
                else:
                    observed_endpoints = snapshot.get("endpoints")
                    if not isinstance(observed_endpoints, dict):
                        raise RuntimeError("llama.cpp endpoint receipts unavailable")
                    endpoints = observed_endpoints

                if "endpoint_status" not in snapshot:
                    endpoint_status = {
                        str(model_name): "complete" for model_name in llama_models
                    } or {
                        str(row.get("name") or row.get("model")): "complete"
                        for row in rows
                        if isinstance(row, dict) and (row.get("name") or row.get("model"))
                    } or dict(endpoints)
                else:
                    observed_endpoint_status = snapshot.get("endpoint_status")
                    if not isinstance(observed_endpoint_status, dict):
                        raise RuntimeError("llama.cpp endpoint status unavailable")
                    endpoint_status = observed_endpoint_status

                if isinstance(endpoint_status, dict) and endpoint_status:
                    last_llama_endpoint_status.clear()
                    last_llama_endpoint_status.update({str(key): str(value) for key, value in endpoint_status.items()})
                if isinstance(endpoints, dict) and endpoints:
                    last_llama_urls.clear()
                    last_llama_urls.update({str(key): str(value) for key, value in endpoints.items()})

                errors = snapshot.get("errors")
                if snapshot.get("complete") is not True or not isinstance(errors, dict) or errors:
                    raise RuntimeError("llama.cpp inventory incomplete")
                if not rows and not endpoint_status and not endpoints:
                    last_llama_endpoint_status.clear()
                    last_llama_urls.clear()
                    return rows, {}
                if (
                    not endpoints
                    or not endpoint_status
                    or any(
                        not isinstance(endpoint, str)
                        or not endpoint.strip()
                        or status != "complete"
                        for endpoint, status in endpoints.items()
                    )
                ):
                    raise RuntimeError("llama.cpp endpoint receipts unavailable")
                last_llama_endpoint_status.clear()
                last_llama_endpoint_status.update({str(key): str(value) for key, value in endpoint_status.items()})
                last_llama_urls.clear()
                last_llama_urls.update({str(key): str(value) for key, value in endpoints.items()})
                if any(
                    status != "complete" for status in endpoint_status.values()
                ):
                    raise RuntimeError("llama.cpp endpoint status unavailable")
                for index, row in enumerate(rows):
                    if (
                        not isinstance(row, dict)
                        or not isinstance(name_or_model := row.get("name") or row.get("model"), str)
                        or not name_or_model.strip()
                        or row.get("endpoint_url") not in endpoints
                    ):
                        raise RuntimeError(f"llama.cpp inventory row {index} is incomplete")
                return rows, dict(last_llama_endpoint_status)
            raise RuntimeError("llama.cpp canonical inventory contract unavailable")

        loaded_rows_by_backend: dict[str, list[dict[str, Any]]] = {}
        failed_by_backend: dict[str, dict[str, str]] = {name: {} for name in backend_names}
        backend_inventory_ok: dict[str, bool] = {}
        backend_inventory_status: dict[str, dict[str, str]] = {}
        for backend in backend_names:
            if _stop_requested(should_stop):
                failed["operation"] = "unload cancelled"
                break
            if time.monotonic() >= unload_deadline:
                failed[backend] = "unload deadline exceeded before inventory"
                backend_inventory_ok[backend] = False
                continue
            try:
                if backend == "ollama":
                    response = request_ollama("/api/ps")
                    if not isinstance(response, dict) or "error" in response or not isinstance(response.get("models"), list):
                        raise RuntimeError("backend unavailable")
                    rows = response["models"]
                    backend_inventory_status[backend] = {"ollama": "complete"}
                elif backend == "basalt":
                    rows, backend_inventory_status[backend] = read_basalt_inventory()
                elif backend == "magnitude":
                    rows, backend_inventory_status[backend] = read_magnitude_inventory()
                else:
                    rows, backend_inventory_status[backend] = read_llama_inventory()
                if _stop_requested(should_stop):
                    raise InterruptedError("unload cancelled")
                loaded_rows_by_backend[backend] = rows
                backend_inventory_ok[backend] = True
            except Exception as exc:
                stopped = _stop_requested(should_stop)
                failed[backend] = "unload cancelled" if stopped else ("backend unavailable" if isinstance(exc, RuntimeError) else type(exc).__name__)
                backend_inventory_ok[backend] = False
                configured_llama_status = {
                    cfg["url"]: "unknown"
                    for cfg in llama_models.values()
                    if isinstance(cfg, dict) and cfg.get("url")
                }
                backend_inventory_status[backend] = (
                    dict(last_llama_endpoint_status) or configured_llama_status or {"llama.cpp": "unknown"}
                    if backend == "llama_cpp" else ({"owned-basalt": "unknown"} if backend == "basalt" else
                        {"owned-magnitude": "unknown"} if backend == "magnitude" else {"ollama": "unknown"})
                )

        loaded_by_backend: dict[str, list[str]] = {name: [] for name in backend_names}
        loaded_targets_by_backend: dict[str, list[tuple[str, str]]] = {name: [] for name in backend_names}
        requested_by_endpoint: dict[str, list[str]] = {}
        remaining_by_endpoint: dict[str, list[str] | None] = {}
        if "ollama" in backend_names:
            remaining_by_endpoint[f"ollama:{ollama_endpoint}"] = None
        for endpoint_url in last_llama_urls:
            remaining_by_endpoint[f"llama_cpp:{endpoint_url}"] = None
        for backend, rows in loaded_rows_by_backend.items():
            for row_index, row in enumerate(rows):
                if not isinstance(row, dict):
                    failed_by_backend[backend][f"model_row_{row_index}"] = "loaded model row is not an object"
                    backend_inventory_ok[backend] = False
                    if backend == "ollama":
                        backend_inventory_status[backend] = {"ollama": "unknown"}
                    continue
                model = next(
                    (value.strip() for field in ("name", "model") if isinstance((value := row.get(field)), str) and value.strip()),
                    "",
                )
                if not model:
                    failed_by_backend[backend][f"model_row_{row_index}"] = "loaded model row has no usable name or model"
                    backend_inventory_ok[backend] = False
                    if backend == "ollama":
                        backend_inventory_status[backend] = {"ollama": "unknown"}
                    continue
                endpoint_url = (ollama_endpoint if backend == "ollama" else
                                str(row.get("endpoint_id" if backend == "magnitude" else "endpoint_url", "")).strip())
                if not endpoint_url:
                    failed_by_backend[backend][f"model_row_{row_index}"] = "loaded llama.cpp row has no endpoint identity"
                    backend_inventory_ok[backend] = False
                    for known_endpoint in list(last_llama_urls):
                        last_llama_urls[known_endpoint] = "unknown"
                    continue
                if (model, endpoint_url) not in loaded_targets_by_backend[backend]:
                    loaded_targets_by_backend[backend].append((model, endpoint_url))
                remaining_by_endpoint.setdefault(f"{backend}:{endpoint_url}", None)
                if model not in loaded_by_backend[backend]:
                    loaded_by_backend[backend].append(model)

        cancelled = bool(_stop_requested(should_stop))
        requested_by_backend: dict[str, list[str]] = {name: [] for name in backend_names}
        for backend, targets in loaded_targets_by_backend.items():
            for model_index, (model, endpoint_url) in enumerate(targets):
                if _stop_requested(should_stop):
                    cancelled = True
                    for pending, _endpoint in targets[model_index:]:
                        failed_by_backend[backend][pending] = "unload cancelled"
                    break
                if time.monotonic() >= unload_deadline:
                    failed_by_backend[backend][model] = "unload deadline exceeded"
                    continue
                requested_by_backend[backend].append(model)
                requested_by_endpoint.setdefault(f"{backend}:{endpoint_url}", []).append(model)
                try:
                    if backend == "ollama":
                        response = request_ollama(
                            "/api/generate", {"model": model, "prompt": "", "keep_alive": 0, "options": {"num_predict": 0}},
                        )
                        ok = isinstance(response, dict) and "error" not in response and response.get("done_reason") == "unload"
                        if ok:
                            self._invalidate_loaded_cache()
                    elif backend == "basalt":
                        ok = self.unload_inventory_model({"name": model, "backend": "basalt-cuda", "endpoint_id": endpoint_url},
                                                         should_stop=should_stop, deadline=unload_deadline)
                    elif backend == "magnitude":
                        # Keep the complete initial owner receipt, including its
                        # digest. The provider verifies it again before close.
                        matches = [row for row in loaded_rows_by_backend[backend]
                                   if row.get("name") == model and row.get("endpoint_id") == endpoint_url]
                        ok = len(matches) == 1 and self.unload_inventory_model(matches[0],
                            should_stop=should_stop, deadline=unload_deadline)
                    else:
                        ok = self.llama_cpp.unload_model(
                            model, endpoint_url=endpoint_url,
                            should_stop=should_stop, deadline=unload_deadline,
                        )
                except Exception as exc:
                    ok = False
                    failed_by_backend[backend][model] = "unload cancelled" if _stop_requested(should_stop) else type(exc).__name__
                if not ok and model not in failed_by_backend[backend]:
                    failed_by_backend[backend][model] = "unload cancelled" if _stop_requested(should_stop) else "unload failed or timed out"
                cancelled = cancelled or _stop_requested(should_stop)

        requested = [model for backend in backend_names for model in requested_by_backend[backend]]
        for backend, errors in failed_by_backend.items():
            for key, value in errors.items():
                failed[f"{backend}:{key}" if len(backend_names) > 1 else key] = value

        remaining_by_backend: dict[str, list[str] | None] = {name: None for name in backend_names}
        verification_errors: list[str] = []
        if _stop_requested(should_stop):
            cancelled = True
            verification_errors.append("unload cancelled before verification")
        elif time.monotonic() >= unload_deadline:
            verification_errors.append("unload deadline exceeded before verification")
        else:
            for backend in backend_names:
                try:
                    if backend == "ollama":
                        response = request_ollama("/api/ps")
                        if not isinstance(response, dict) or "error" in response or not isinstance(response.get("models"), list):
                            raise RuntimeError("post-unload /api/ps unavailable")
                        rows = response["models"]
                        endpoint_rows: dict[str, list[str]] = {ollama_endpoint: []}
                    elif backend == "basalt":
                        rows, post_endpoint_status = read_basalt_inventory()
                        backend_inventory_status[backend] = post_endpoint_status
                        endpoint_rows = {url: [] for url in last_basalt_urls}
                    elif backend == "magnitude":
                        rows, post_endpoint_status = read_magnitude_inventory()
                        backend_inventory_status[backend] = post_endpoint_status
                        endpoint_rows = {identity: [] for identity in last_magnitude_endpoints}
                    else:
                        rows, post_endpoint_status = read_llama_inventory()
                        backend_inventory_status[backend] = post_endpoint_status
                        endpoint_rows = {url: [] for url, state in last_llama_urls.items() if state == "complete"}
                    parsed: list[str] = []
                    for row_index, row in enumerate(rows):
                        if not isinstance(row, dict):
                            raise ValueError(f"post-unload model row {row_index} is not an object")
                        name = next(
                            (value.strip() for field in ("name", "model") if isinstance((value := row.get(field)), str) and value.strip()),
                            "",
                        )
                        if not name:
                            raise ValueError(f"post-unload model row {row_index} has no usable name or model")
                        endpoint_url = (ollama_endpoint if backend == "ollama" else
                                str(row.get("endpoint_id" if backend == "magnitude" else "endpoint_url", "")).strip())
                        if not endpoint_url or endpoint_url not in endpoint_rows:
                            raise ValueError(f"post-unload model row {row_index} has unknown endpoint identity")
                        endpoint_rows[endpoint_url].append(name)
                        if name not in parsed:
                            parsed.append(name)
                    if _stop_requested(should_stop):
                        cancelled = True
                        raise InterruptedError("unload cancelled during verification")
                    if time.monotonic() >= unload_deadline:
                        raise TimeoutError("unload deadline exceeded during verification")
                    remaining_by_backend[backend] = parsed
                    for endpoint_url, endpoint_models in endpoint_rows.items():
                        remaining_by_endpoint[f"{backend}:{endpoint_url}"] = endpoint_models
                except Exception as exc:
                    if backend == "llama_cpp":
                        backend_inventory_status[backend] = dict(last_llama_endpoint_status) or {"llama.cpp": "unknown"}
                    elif backend == "basalt":
                        last_basalt_urls = {url: "unknown" for url in (last_basalt_urls or {"owned-basalt": "unknown"})}
                        backend_inventory_status[backend] = dict(last_basalt_urls)
                    elif backend == "magnitude":
                        last_magnitude_endpoints = {identity: "unknown" for identity in (last_magnitude_endpoints or {"owned-magnitude": "unknown"})}
                        backend_inventory_status[backend] = dict(last_magnitude_endpoints)
                    reason = "unload cancelled during verification" if _stop_requested(should_stop) else str(exc) if isinstance(exc, (RuntimeError, ValueError, TimeoutError)) else f"post-unload verification failed: {type(exc).__name__}"
                    verification_errors.append(f"{backend}: {reason}")

        remaining_models = None if any(value is None for value in remaining_by_backend.values()) else [
            model for backend in backend_names for model in (remaining_by_backend[backend] or [])
        ]
        if verification_errors:
            failed["verification"] = "; ".join(verification_errors)
        verified = (
            not verification_errors
            and all(backend_inventory_ok.get(name, False) for name in backend_names)
            and not any(failed_by_backend.values())
            and all(name not in (remaining_by_backend[backend] or []) for backend in backend_names for name in requested_by_backend[backend])
        )
        inventory_complete = all(backend_inventory_ok.get(name, False) for name in backend_names)
        complete = remaining_models is not None and not remaining_models and inventory_complete
        if remaining_models is not None:
            unloaded = [
                name for backend in backend_names for name in requested_by_backend[backend]
                if name not in (remaining_by_backend[backend] or [])
            ]
        else:
            unloaded = [
                name for backend in backend_names for name in requested_by_backend[backend]
                if remaining_by_backend.get(backend) is not None
                and name not in (remaining_by_backend[backend] or [])
            ]
        backend_available = bool(loaded_rows_by_backend)
        endpoint_receipts: dict[str, dict[str, Any]] = {}
        for backend in backend_names:
            endpoints = (
                {ollama_endpoint: backend_inventory_status.get(backend, {}).get("ollama", "unknown")}
                if backend == "ollama" else ((last_basalt_urls or {"owned-basalt": "unknown"}) if backend == "basalt" else
                    (last_magnitude_endpoints or {"owned-magnitude": "unknown"}) if backend == "magnitude" else (last_llama_urls or {"llama.cpp": "unknown"}))
            )
            for endpoint_id, endpoint_state in endpoints.items():
                receipt_key = f"{backend}:{endpoint_id}"
                requested_at_endpoint = requested_by_endpoint.get(receipt_key, [])
                remaining_at_endpoint = remaining_by_endpoint.get(receipt_key)
                receipt_state = endpoint_state if backend_inventory_ok.get(backend, False) else "unknown"
                endpoint_receipts[f"{backend}:{endpoint_id}"] = {
                    "backend": backend,
                    "endpoint_id": endpoint_id,
                    "inventory_status": receipt_state,
                    "requested": requested_at_endpoint,
                    "remaining": remaining_at_endpoint,
                    "complete": receipt_state == "complete" and isinstance(remaining_at_endpoint, list),
                }
        result = {
            "success": complete and not failed,
            "backend_available": backend_available,
            "unloaded": unloaded,
            "failed": failed,
            "requested": requested,
            "remaining": remaining_models,
            "requested_by_backend": requested_by_backend,
            "remaining_by_backend": remaining_by_backend,
            "backend_inventory_status": backend_inventory_status,
            "endpoint_receipts": endpoint_receipts,
            "verified": verified,
            "complete": complete,
            "unverified": remaining_models is None or not inventory_complete,
            "physical_vram_reclaimed": False,
        }
        if cancelled:
            result["cancelled"] = True
        return result

