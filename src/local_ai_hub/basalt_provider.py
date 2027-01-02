"""Scheduler-facing Basalt route. No automatic external endpoint adoption."""
from __future__ import annotations

from .monotonic_deadline import current_resident_relevance_deadline, resident_relevance_stage

from dataclasses import dataclass
from pathlib import Path
import json
import hashlib
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Iterable, TypedDict
from urllib.error import HTTPError

from .basalt_runtime import BasaltConfig, BasaltRuntime, native_image_metadata
from .basalt_identity import observe_basalt_identity, read_basalt_execution_proof, valid_basalt_artifact_proof
from .basalt_profiles import MINICPM_PROFILE, experimental_mini, mini_route_valid, valid_prefill_chunk
from .basalt_routes import configured_basalt_routes
from .basalt_transport import PROVIDER, build_chat_payload, native_chat_request_id, native_tool_result_names, parse_chat_stream
from .hardware import detect_hardware

if TYPE_CHECKING:
    from .basalt_capacity import NativeCapacityGrant


class _StartOptions(TypedDict, total=False):
    capacity_grant: NativeCapacityGrant
    verified_inkling2_pinned_spill: bool


@dataclass(frozen=True)
class BasaltRoute:
    logical_model: str
    native: BasaltConfig
    allow_tools: bool = False
    allow_images: bool = False
    identity_proof: Path | None = None

    @classmethod
    def from_config(cls, config: dict[str, Any], *, detected_hardware: dict[str, Any] | None = None) -> BasaltRoute | None:
        settings = config.get("basalt", {})
        if not isinstance(settings, dict) or settings.get("enabled") is not True:
            return None
        profile = config.get("hardware", {})
        requested = str(profile.get("profile", "auto")) if isinstance(profile, dict) else "auto"
        detected = detected_hardware if detected_hardware is not None else detect_hardware(requested, include_openvino=False)
        capability = detected.get("basalt", {})
        # A theoretical tier is not sufficient. The operator must select a
        # provisioned pack, and actual native admission is repeated on load.
        if capability.get("compatible") is not True or not capability.get("candidate"):
            return None
        def path(key: str) -> Path:
            value = settings.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError(f"Missing Basalt {key}")
            target = Path(value)
            if not target.is_absolute():
                raise ValueError(f"Basalt {key} must name an absolute local path")
            return target
        logical = settings.get("model")
        alias = settings.get("alias")
        if not isinstance(logical, str) or not logical.strip() or not isinstance(alias, str) or not alias.strip():
            raise ValueError("Basalt logical and native model identities are required")
        mini = experimental_mini(logical)
        if mini and not mini_route_valid(settings) or not mini and settings.get("native_profile", "stable") != "stable":
            raise ValueError("Invalid experimental Basalt route")
        context = settings.get("context_tokens", 32768)
        if type(context) is not int or context < 4096:
            raise ValueError("Invalid managed Basalt context")
        prefill = settings.get("prefill_chunk_tokens")
        if not valid_prefill_chunk(prefill, context):
            raise ValueError("Invalid managed Basalt prefill chunk")
        kv = settings.get("kv", "fp16" if mini else "int8")
        if not isinstance(kv, str) or kv not in {"fp16", "fp8", "int8", "nvfp4", "k8v4", "k8v5", "f32"}:
            raise ValueError("Invalid managed Basalt KV mode")
        native = BasaltConfig(executable=path("executable"), python=path("python"), pack=path("pack"),
                              alias=alias, gpu_index=0, context=context, kv=kv, spec=settings.get("spec", 8),
                              resident_budget_gib=None if mini else settings.get("resident_budget_gib", 6),
                              ram_cap_bytes=settings.get("ram_cap_bytes", 10_000_000_000),
                              vram_cap_bytes=settings.get("vram_cap_bytes", (12 if mini else 13) * 1024**3),
                              physical_ram_reserve_mib=settings.get("physical_ram_reserve_mib", 512),
                              ram_reserve_mib=settings.get("commit_reserve_mib", settings.get("ram_reserve_mib", 6144)),
                              vram_reserve_mib=settings.get("vram_reserve_mib", 2048),
                              cuda_dll_dir=Path(settings["cuda_dll_dir"]) if settings.get("cuda_dll_dir") else None,
                              vision=settings.get("allow_images") is True, native_profile=MINICPM_PROFILE if mini else "stable",
                              prefill_chunk_tokens=prefill)
        proof = settings.get("identity_proof")
        proof_path = Path(proof) if isinstance(proof, str) and proof else None
        if proof_path is not None and not proof_path.is_absolute():
            raise ValueError("Basalt identity proof must be a local absolute path")
        if mini and (proof_path is None or not proof_path.is_file()):
            raise ValueError("Experimental MiniCPM native identity proof required")
        return cls(logical.strip(), native, settings.get("allow_tools") is True, native.vision, proof_path)


def _native_request_failure(result: dict[str, Any], *, sent: bool, guard: dict[str, Any] | None = None) -> dict[str, Any]:
    """Do not fence a proven predispatch refusal; preserve post-dispatch uncertainty."""
    terminal = result.get("_lah_backend_completed") is True
    result = {**result, "native_transport_phase": "terminal" if terminal else "dispatched" if sent else "predispatch",
              "request_not_sent": not sent, "retryable": False}
    if not sent:
        result.update(operation_not_started=True, outcome_unknown=False, terminal=True)
    elif not terminal:
        result.update(outcome_unknown=True)
    if guard is not None:
        result["native_guard"] = guard
    return result


class BasaltPreStartRefusal(RuntimeError):
    """Scheduler admission completed but no native start was attempted."""

    operation_not_started = True

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class BasaltProvider:
    """One logical model and one owned process. Scheduler owns all load permission."""
    def __init__(self, route: BasaltRoute, *, runtime: BasaltRuntime | None = None):
        self.route = route
        self.runtime = runtime or BasaltRuntime(route.native)
        self._loaded_proof_binding: tuple[Any, str] | None = None
        self._proof_digest_lock = threading.Lock()
        self._proof_digest_cache: tuple[str, str] | None = None

    def _proof_identity(self, proof: dict[str, Any]) -> str:
        content = json.dumps(proof, sort_keys=True, separators=(",", ":"))
        with self._proof_digest_lock:
            if self._proof_digest_cache is not None and self._proof_digest_cache[0] == content:
                return self._proof_digest_cache[1]
            digest = hashlib.sha256(content.encode()).hexdigest()
            self._proof_digest_cache = (content, digest)
            return digest

    def supports(self, model: str) -> bool:
        return model == self.route.logical_model

    def _read_identity_proof(self) -> dict[str, Any] | None:
        path = self.route.identity_proof
        if path is None:
            return None
        return read_basalt_execution_proof(path)

    def _identity_proof(self) -> dict[str, Any] | None:
        proof = self._read_identity_proof()
        if proof is None:
            return None
        return proof if valid_basalt_artifact_proof(self.route.native, proof) else None

    @staticmethod
    def _native_proof_required(route: BasaltRoute) -> bool:
        from .basalt_distribution import STQ3_REFERENCE
        return (route.logical_model == STQ3_REFERENCE["logical_model"]
                or route.native.native_profile == MINICPM_PROFILE or route.identity_proof is not None)

    @classmethod
    def _verified_native_proof_allowed(cls, route: BasaltRoute, proof: dict[str, Any] | None) -> bool:
        from .basalt_distribution import STQ3_REFERENCE, WINDOWS_X64_V011

        if route.logical_model == STQ3_REFERENCE["logical_model"]:
            return (proof is not None and proof.get("runtime_version") == WINDOWS_X64_V011["version"]
                    and proof.get("pack", {}).get("sha256") == STQ3_REFERENCE["sha256"]
                    and proof.get("engine", {}).get("sha256") == WINDOWS_X64_V011["engine_sha256"])
        return not cls._native_proof_required(route) or proof is not None

    def native_admission_valid(self) -> bool:
        route = self.route
        proof = self._identity_proof() if self._native_proof_required(route) else None
        return self.route is route and self._verified_native_proof_allowed(route, proof)

    def model_digest(self, model: str) -> str | None:
        if not self.supports(model):
            return None
        proof = self._identity_proof()
        return proof["pack"]["sha256"] if proof is not None else None

    def explicit_long_context_limit(self, model: str) -> int | None:
        """Existing measured STQ3 placement setting, not residency or a load permit."""
        from .basalt_distribution import reference_long_context_limit
        c = self.route.native
        if not self.supports(model) or c.context <= 65536 or c.prefill_chunk_tokens is None:
            return None
        proof = self._identity_proof()
        if proof is None:
            return None
        return reference_long_context_limit({"context_tokens": c.context,
            "native_profile": c.native_profile, "prefill_chunk_tokens": c.prefill_chunk_tokens,
            "kv": c.kv, "spec": c.spec, "resident_budget_gib": c.resident_budget_gib,
            "allow_images": c.vision, "gpu_index": c.gpu_index,
            "ram_cap_bytes": c.ram_cap_bytes, "vram_cap_bytes": c.vram_cap_bytes,
            "physical_ram_reserve_mib": c.physical_ram_reserve_mib,
            "commit_reserve_mib": c.commit_reserve_mib,
            "ram_reserve_mib": c.ram_reserve_mib if c.native_profile == MINICPM_PROFILE else c.physical_ram_reserve_mib,
            "vram_reserve_mib": c.vram_reserve_mib}, proof)

    def execution_identity(self, model: str, payload: Any = None) -> dict[str, Any] | None:
        route, runtime, binding = self.route, self.runtime, self._loaded_proof_binding
        ready = runtime.ready
        if route.logical_model != model or ready is None or binding is None or binding[0] is not ready:
            return None
        if isinstance(payload, dict):
            options = payload.get("options", {})
            context = options.get("num_ctx") if isinstance(options, dict) else None
            if context is not None and (type(context) is not int or not 1 <= context <= route.native.context):
                return None
        # The same fresh, stat-verified inventory observation supplies the
        # identity. A second proof read/renderer walk cannot strengthen it and
        # could accidentally use a different worker's readiness object.
        snapshot, identity = self._inventory_observation()
        if (snapshot.get("complete") is not True or identity is None
                or self.route is not route or self.runtime is not runtime or runtime.ready is not ready
                or self._loaded_proof_binding is not binding):
            return None
        try:
            return identity if runtime.base_url == identity.get("endpoint_url") else None
        except RuntimeError:
            return None

    def prepare(self, model: str, *, deadline: float, should_stop: Callable[[], bool] | None,
                admit: Callable[[], dict[str, Any]]) -> None:
        route, runtime, binding = self.route, self.runtime, self._loaded_proof_binding
        if route.logical_model != model:
            raise ValueError("Basalt model identity mismatch")
        native_config = getattr(runtime, "config", None)
        ready_before = runtime.ready

        def route_current() -> bool:
            return (self.route is route and self.runtime is runtime
                    and self._loaded_proof_binding is binding
                    and getattr(runtime, "config", None) is native_config
                    and (native_config is None or native_config == route.native))

        def owner_current() -> bool:
            return (route_current() and runtime.ready is ready_before
                    and getattr(runtime, "_process", None) is process
                    and getattr(runtime, "_process_created_at", None) == created
                    and getattr(runtime, "_port", None) == port)

        process = getattr(runtime, "_process", None)
        created = getattr(runtime, "_process_created_at", None)
        port = getattr(runtime, "_port", None)
        required = self._native_proof_required(route)
        initial = self._identity_proof() if required else None
        if not owner_current() or not self._verified_native_proof_allowed(route, initial):
            raise ValueError("Basalt native identity proof invalid")
        if ready_before is not None:
            return
        if should_stop and should_stop():
            raise InterruptedError("Basalt admission was cancelled")
        if deadline <= time.monotonic():
            raise TimeoutError("Basalt admission deadline expired")
        initial_digest = self._proof_identity(initial) if initial is not None else None
        decision = admit()
        if not isinstance(decision, dict) or decision.get("state") != "admitted":
            raise RuntimeError("Basalt requires fresh scheduler resource admission")

        def check_pre_start() -> None:
            if should_stop and should_stop():
                raise BasaltPreStartRefusal("basalt_preparation_cancelled")
            if time.monotonic() >= deadline:
                raise BasaltPreStartRefusal("basalt_preparation_deadline_expired")
            if not owner_current():
                raise BasaltPreStartRefusal("basalt_native_identity_unverified")

        check_pre_start()
        # Admission can wait or invoke a resource callback. Reuse the existing
        # raw pre-start reread, but require the same verified artifact receipt
        # again before the native plan/launch boundary. Never reopen weights.
        before = self._read_identity_proof()
        before_digest = self._proof_identity(before) if before is not None else None
        if required and (before is None or before_digest != initial_digest
                         or not valid_basalt_artifact_proof(route.native, before)
                         or not self._verified_native_proof_allowed(route, before)):
            raise BasaltPreStartRefusal("basalt_native_identity_unverified")
        check_pre_start()
        from .basalt_capacity import current_native_capacity_grant
        grant = current_native_capacity_grant(model)
        check_pre_start()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BasaltPreStartRefusal("basalt_preparation_deadline_expired")
        start_options: _StartOptions = {"capacity_grant": grant} if grant is not None else {}
        if required and before is not None and before.get("metadata", {}).get("architecture") == "inkling2":
            # 'before' has already passed the same current stat-bound proof
            # and digest fence above; the exact published MX8 receipt is the
            # architecture authority, not a route name or a native plan label.
            from .basalt_identity import _inkling_mx8_receipt_matches
            if _inkling_mx8_receipt_matches(before):
                start_options["verified_inkling2_pinned_spill"] = True
        runtime.start(cancelled=should_stop, timeout=remaining, **start_options)
        if not route_current():
            raise RuntimeError("Basalt resident identity changed during preparation")
        ready = runtime.ready
        owner_after = (getattr(runtime, "_process", None), getattr(runtime, "_process_created_at", None),
                       getattr(runtime, "_port", None))
        after = self._read_identity_proof() if before is not None and ready is not None else None
        after_digest = self._proof_identity(after) if after is not None else None
        if (not route_current() or runtime.ready is not ready
                or getattr(runtime, "_process", None) is not owner_after[0]
                or getattr(runtime, "_process_created_at", None) != owner_after[1]
                or getattr(runtime, "_port", None) != owner_after[2]):
            raise RuntimeError("Basalt resident identity changed during preparation")
        self._loaded_proof_binding = (
            (ready, before_digest) if before_digest is not None and before_digest == after_digest else None
        )

    def inventory(self, *, deadline: float | None = None,
                  should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        # Keep the public inventory DTO unchanged; full verified identity is
        # request-local and never serialized here.
        return self._inventory_observation(deadline=deadline, should_stop=should_stop)[0]

    @resident_relevance_stage("provider_inventory")
    def _inventory_observation(self, *, deadline: float | None = None,
                               should_stop: Callable[[], bool] | None = None,
                               verify_identity: bool = True
                               ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        route, runtime, binding = self.route, self.runtime, self._loaded_proof_binding
        ready = runtime.ready
        process = getattr(runtime, "_process", None)

        def unavailable(message: str = "Basalt live model inventory unavailable") -> tuple[dict[str, Any], None]:
            return {"complete": False, "models": [], "error": message}, None

        if ready is None:
            # Native cleanup can fail after clearing readiness, retaining the
            # owned process handle. Never advertise that unknown state as empty.
            if process is not None and process.poll() is None:
                return unavailable("Basalt owned process not confirmed stopped")
            if (self.runtime is not runtime or runtime.ready is not ready or self.route is not route
                    or self._loaded_proof_binding is not binding
                    or getattr(runtime, "_process", None) is not process):
                return unavailable("Basalt resident identity changed")
            return {"complete": True, "models": []}, None
        try:
            endpoint = runtime.base_url
            capture = getattr(runtime, "_stream_owner", None)
            same_owner = getattr(runtime, "_same_stream_owner", None)
            owner = capture() if callable(capture) else None

            def changed() -> bool:
                return (self.route is not route or self.runtime is not runtime or runtime.ready is not ready
                        or self._loaded_proof_binding is not binding or runtime.base_url != endpoint
                        or getattr(runtime, "_process", None) is not process
                        or (callable(same_owner) and (owner is None or not same_owner(owner))))

            relevance = current_resident_relevance_deadline()
            if relevance is not None:
                deadline = min(deadline if deadline is not None else float("inf"), relevance.deadline)

            def stopped() -> bool:
                return (deadline is not None and time.monotonic() >= deadline
                        or bool(should_stop and should_stop()))

            if deadline is not None:
                if stopped():
                    raise TimeoutError("Basalt inventory deadline expired or cancelled")
                health = runtime.request_json("/health", timeout=min(2, max(0.0, deadline - time.monotonic())),
                                                   should_stop=stopped)
                if stopped():
                    raise TimeoutError("Basalt inventory deadline expired or cancelled")
            else:
                health = runtime.request_json("/health", timeout=2)
            if changed():
                return unavailable("Basalt resident identity changed")
            if health.get("loaded") is not True:
                return unavailable()
            # Managed native startup already requires this exact health
            # contract, including unpinned routes. A fresh contradictory or
            # incomplete receipt cannot authorize the old readiness object.
            if (health.get("service") != "basalt" or health.get("api_key") is not True
                    or health.get("model") != ready.alias or ready.alias != route.native.alias
                    or type(health.get("max_context")) is not int
                    or health["max_context"] != ready.context or ready.context != route.native.context):
                return unavailable("Basalt resident identity changed")
            if route.allow_images and not native_image_metadata(health, getattr(ready, "model", None)):
                return unavailable("Basalt native image capability changed")
            # Verify the bound receipt once, *after* observing a current owned
            # worker. Reading it before health and then again is redundant and
            # cannot establish one generation's identity.
            proof = self._read_identity_proof() if verify_identity and binding is not None and binding[0] is ready else None
            identity = None
            bound_digest = None
            if proof is not None and binding is not None and binding[1] == self._proof_identity(proof):
                observed = observe_basalt_identity(route, ready, proof)
                digest = observed.get("model_digest") if observed else None
                if (observed is not None and isinstance(digest, str) and len(digest) == 64
                        and all(c in "0123456789abcdef" for c in digest)):
                    bound_digest = digest
                    identity = {**observed, "endpoint_url": endpoint}
            if changed():
                return unavailable("Basalt resident identity changed")
            if deadline is not None and stopped():
                return unavailable()
        except Exception:
            return unavailable()
        # Native planner figures remain estimates, not measured allocations.
        return {"complete": True, "models": [{"name": route.logical_model,
                "model": route.logical_model, "served_model": ready.alias, "backend": PROVIDER,
                "digest": bound_digest, "identity_verified": bound_digest is not None,
                "endpoint_url": endpoint, "endpoint_id": endpoint,
                "status": "loaded", "context_length": ready.context, "placement_observed": False,
                "placement_source": "basalt_native_plan", "native_plan": ready.plan}]}, identity

    def _native_images_ready(self) -> bool:
        ready = self.runtime.ready
        return bool(self.route.allow_images and ready is not None
                    and native_image_metadata(getattr(ready, "health", None), getattr(ready, "model", None)))

    def model_capability_metadata(self, model: str) -> dict[str, Any] | None:
        """Ollama-shaped metadata; configured image permission is not qualification."""
        result, _reason = self._capability_metadata_observation(model)
        return result

    def _capability_metadata_observation(self, model: str) -> tuple[dict[str, Any] | None, str | None]:
        """One current artifact observation shared by the direct and routed metadata views."""
        route, runtime = self.route, self.runtime
        if model != route.logical_model:
            return None, None
        unavailable = {"model": model, "capabilities": [], "capabilities_complete": False,
                       "_lah_provider": PROVIDER}
        ready = runtime.ready if route.allow_images else None
        if (not self.native_admission_valid() or self.route is not route or self.runtime is not runtime):
            return unavailable, "basalt_native_identity_unverified"
        if not route.allow_images:
            return {"model": model, "capabilities": ["completion"], "capabilities_complete": True,
                    "details": {"architecture": {"input_modalities": ["text"]}}, "_lah_provider": PROVIDER}, None
        if (ready is None or runtime.ready is not ready
                or not native_image_metadata(getattr(ready, "health", None), getattr(ready, "model", None))):
            # VisionService permits an unknown preflight to reach scheduler
            # admission. Native startup/transport still enforce actual metadata.
            return unavailable, None
        result = {"model": model, "capabilities": ["completion", "vision"], "capabilities_complete": True,
                  "details": {"architecture": ready.model["architecture"]}, "_lah_provider": PROVIDER}
        if self.route is not route or self.runtime is not runtime or runtime.ready is not ready:
            return unavailable, None
        return result, None

    def unload(self, model: str, endpoint: str) -> bool:
        if not self.supports(model):
            return False
        ready = self.runtime.ready
        if ready is None or endpoint != self.runtime.base_url:
            return False
        self.runtime.close()
        snapshot = self.inventory()
        return snapshot.get("complete") is True and not snapshot.get("models")

    @resident_relevance_stage("provider_request")
    def request_stream(self, endpoint: str, payload: dict[str, Any], *, deadline: float,
                       should_stop: Callable[[], bool] | None = None,
                       on_chunk: Callable[[str], None] | None = None,
                       on_thinking: Callable[[str], None] | None = None,
                       on_dispatch: Callable[[float], None] | None = None, effort: str | None = None,
                       _selected_authority: Callable[[], bool] | None = None) -> dict[str, Any]:
        route, runtime, binding = self.route, self.runtime, self._loaded_proof_binding
        ready = runtime.ready
        if route.logical_model != str(payload.get("model", "")) or ready is None:
            return _native_request_failure({"error": "Basalt model is not scheduler-resident", "_lah_provider": PROVIDER}, sent=False)
        try:
            capture = getattr(runtime, "_stream_owner", None)
            same_owner = getattr(runtime, "_same_stream_owner", None)
            owner = capture() if callable(capture) else None
            process = getattr(runtime, "_process", None)
            native_cfg = getattr(runtime, "config", None)
            endpoint_url = getattr(runtime, "base_url", None)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return _native_request_failure({"error": "Basalt resident identity changed",
                "error_code": "model_identity_changed", "_lah_provider": PROVIDER}, sent=False)

        def authority_current() -> bool:
            try:
                return (self.route is route and self.runtime is runtime and runtime.ready is ready
                        and self._loaded_proof_binding is binding
                        and getattr(runtime, "_process", None) is process
                        and getattr(runtime, "config", None) is native_cfg
                        and getattr(runtime, "base_url", None) == endpoint_url
                        and (not callable(same_owner) or (owner is not None and same_owner(owner)))
                        and (_selected_authority is None or _selected_authority()))
            except (AttributeError, RuntimeError, TypeError, ValueError):
                return False

        def changed_identity() -> dict[str, Any]:
            return _native_request_failure({"error": "Basalt resident identity changed",
                "error_code": "model_identity_changed", "_lah_provider": PROVIDER}, sent=False)

        # The exact pre-proof worker remains the authority through transport
        # send. Exclusive occupancy alone grants no proof or load permission.
        if not authority_current():
            return changed_identity()
        proof = self._read_identity_proof() if binding is not None else None
        if ((route.identity_proof is not None or binding is not None)
                and (binding is None or binding[0] is not ready or proof is None
                     or binding[1] != self._proof_identity(proof))):
            return changed_identity()
        if not authority_current():
            return changed_identity()
        verified = (proof if self._native_proof_required(route) and proof is not None
                    and valid_basalt_artifact_proof(route.native, proof) else None)
        if not authority_current():
            return changed_identity()
        if not self._verified_native_proof_allowed(route, verified):
            return _native_request_failure({"error": "Basalt native identity proof invalid", "_lah_provider": PROVIDER}, sent=False)
        try:
            body = build_chat_payload(endpoint, payload, route.native.alias,
                                      context=route.native.context, effort=effort,
                                      allow_tools=route.allow_tools, allow_images=bool(route.allow_images and native_image_metadata(
                                          getattr(ready, "health", None), getattr(ready, "model", None))),
                                      native_profile=route.native.native_profile)
            allowed_tool_names = native_tool_result_names(
                endpoint, body, allow_tools=route.allow_tools and route.native.native_profile == "stable")
        except ValueError as exc:
            return _native_request_failure({"error": str(exc), "_lah_provider": PROVIDER}, sent=False)
        if not authority_current():
            return changed_identity()
        sent = False

        def failure(result: dict[str, Any]) -> dict[str, Any]:
            snapshot = getattr(runtime, "guard_failure_diagnostic", None)
            guard = snapshot(owner) if owner is not None and callable(snapshot) else None
            return _native_request_failure(result, sent=sent, guard=guard)

        def dispatch(started: float) -> None:
            nonlocal sent
            sent = True
            if on_dispatch:
                on_dispatch(started)
        try:
            with runtime.open_stream("/v1/chat/completions", body, deadline=deadline,
                                          should_stop=should_stop, on_dispatch=dispatch,
                                          expected_owner=owner, authority_guard=authority_current) as response:
                request_id = native_chat_request_id(response)
                make_control = getattr(runtime, "answer_now_for", None)
                answer_now = (make_control(response, request_id, deadline=deadline, should_stop=should_stop)
                              if request_id and callable(make_control) and route.native.native_profile != MINICPM_PROFILE else None)
                result = parse_chat_stream(response, model=route.logical_model, endpoint=endpoint,
                                         alias=route.native.alias, on_chunk=on_chunk,
                                         on_thinking=on_thinking, should_stop=should_stop,
                                         request_id=request_id, answer_now=answer_now,
                                         allowed_tool_names=allowed_tool_names)
                return failure(result) if "error" in result or result.get("success") is False else result
        except HTTPError as exc:
            # Never include the native message/body/URL: it can contain prompt data.
            status = exc.code if type(exc.code) is int and 100 <= exc.code <= 599 else None
            try:
                exc.close()
            except OSError:
                pass
            return failure({"error": f"Basalt native HTTP {status}" if status is not None else "Basalt native HTTP failure",
                            "error_code": f"basalt_http_{status}" if status is not None else "basalt_http_error",
                            "backend_status_code": status, "_lah_provider": PROVIDER})
        except Exception as exc:
            if not sent and (not authority_current() or (isinstance(exc, RuntimeError) and str(exc) == "Basalt route identity changed")):
                return failure({"error": "Basalt resident identity changed",
                                "error_code": "model_identity_changed", "_lah_provider": PROVIDER})
            return failure({"error": f"Basalt native stream failed: {type(exc).__name__}", "_lah_provider": PROVIDER})


class BasaltProviderRouter:
    """Explicit registered packs with at most one owned resident native process."""

    def __init__(self, providers: list[BasaltProvider]):
        self._providers = {provider.route.logical_model: provider for provider in providers}
        if len(self._providers) != len(providers) or not providers:
            raise ValueError("Basalt logical identities must be unique and non-empty")
        self._lock = threading.RLock()

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> BasaltProviderRouter | None:
        settings = config.get("basalt", {})
        if not isinstance(settings, dict) or settings.get("enabled") is not True:
            return None
        models = settings.get("models")
        if models is None or models == {}:
            raise ValueError("Enabled Basalt requires basalt.models; run the Local AI Hub updater")
        if not isinstance(models, dict):
            raise ValueError("Basalt models must be a mapping")
        if "prefill_chunk_tokens" in settings:
            raise ValueError("Basalt prefill chunk must be explicit per model")
        common = {key: value for key, value in settings.items() if key != "models"}
        routes: list[BasaltProvider] = []
        detected = None
        for logical, model_settings in models.items():
            if not isinstance(logical, str) or not logical.strip() or not isinstance(model_settings, dict):
                raise ValueError("Invalid Basalt logical model mapping")
            if model_settings.get("enabled") is False:
                continue
            if "model" in model_settings and model_settings["model"] != logical:
                raise ValueError("Basalt model mapping identity mismatch")
            merged = {**common, **model_settings, "model": logical}
            if experimental_mini(logical):
                mini_route = configured_basalt_routes(config).get(logical)
                if mini_route is None:
                    raise ValueError("Invalid experimental MiniCPM route")
                merged = mini_route
            if detected is None:
                profile = config.get("hardware", {})
                requested = str(profile.get("profile", "auto")) if isinstance(profile, dict) else "auto"
                detected = detect_hardware(requested, include_openvino=False)
            route = BasaltRoute.from_config({**config, "basalt": merged}, detected_hardware=detected)
            if route is None:
                return None  # Incompatible hardware: never partially enable routes.
            routes.append(BasaltProvider(route))
        return cls(routes) if routes else None

    def provider_for_model(self, model: str) -> BasaltProvider | None:
        return self._providers.get(model)

    def route_for_model(self, model: str) -> BasaltRoute | None:
        provider = self.provider_for_model(model)
        return provider.route if provider else None

    def supports(self, model: str) -> bool:
        return model in self._providers

    def inventory(self, *, deadline: float | None = None,
                  should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        return self._inventory_snapshot(deadline=deadline, should_stop=should_stop)

    def resident_role_inventory(self, model: str) -> dict[str, Any]:
        """One read-only verified inventory with a final selected-owner fence."""
        return self._inventory_snapshot(authority_model=model)

    def selected_readiness_inventory(self, model: str, *, deadline: float | None = None,
                                     should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Observe exclusive occupancy for the preparatory wait only; no artifact authority."""
        return self._inventory_snapshot(deadline=deadline, should_stop=should_stop,
                                        authority_model=model, verify_identity=False)

    @resident_relevance_stage("router_inventory")
    def _inventory_snapshot(self, *, deadline: float | None = None,
                            should_stop: Callable[[], bool] | None = None,
                            authority_model: str | None = None, verify_identity: bool = True) -> dict[str, Any]:
        relevance = current_resident_relevance_deadline()
        if relevance is not None:
            deadline = min(deadline if deadline is not None else float("inf"), relevance.deadline)
        if (deadline is not None and time.monotonic() >= deadline) or (should_stop and should_stop()):
            return {"complete": False, "models": [], "error": "Basalt inventory deadline expired"}
        if deadline is not None:
            # Join a brief overlapping inventory read without granting any new
            # deadline or waiting for a model transition. Existing hard timeout
            # and cancellation still fence the actual health probe.
            acquired = self._lock.acquire(timeout=max(0.0, min(.040, deadline - time.monotonic())))
        else:
            acquired = self._lock.acquire()
        if not acquired:
            return {"complete": False, "models": [], "error": "Basalt inventory busy"}
        try:
            if (deadline is not None and time.monotonic() >= deadline) or (should_stop and should_stop()):
                return {"complete": False, "models": [], "error": "Basalt inventory deadline expired"}
            authority_current: Callable[[], bool] | None = None
            providers: Iterable[BasaltProvider] = self._providers.values()
            if authority_model is not None:
                selected = self.provider_for_model(authority_model)
                if selected is None:
                    return {"complete": False, "models": [], "error": "Basalt inventory identity mismatch"}
                # Finish the other owned-process observations before the one
                # selected artifact proof, not another potentially slow probe
                # after it. The original authority is still fenced below.
                providers = tuple(provider for provider in providers if provider is not selected) + (selected,)
                runtime = selected.runtime
                route, ready, binding = selected.route, runtime.ready, selected._loaded_proof_binding
                process = getattr(runtime, "_process", None)
                capture = getattr(runtime, "_stream_owner", None)
                same_owner = getattr(runtime, "_same_stream_owner", None)
                try:
                    endpoint = runtime.base_url if ready is not None else None
                    owner = capture() if ready is not None and callable(capture) else None
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    return {"complete": False, "models": [], "error": "Basalt resident identity changed"}

                def check_authority_current() -> bool:
                    try:
                        return (self.provider_for_model(authority_model) is selected and selected.runtime is runtime
                                and selected.route is route and runtime.ready is ready
                                and selected._loaded_proof_binding is binding
                                and getattr(runtime, "_process", None) is process
                                and (ready is None or (runtime.base_url == endpoint
                                     and (not callable(same_owner) or (owner is not None and same_owner(owner))))))
                    except (AttributeError, RuntimeError, TypeError, ValueError):
                        return False

                authority_current = check_authority_current

            rows: list[dict[str, Any]] = []
            for provider in providers:
                try:
                    if verify_identity:
                        snapshot = provider.inventory() if deadline is None else provider.inventory(deadline=deadline, should_stop=should_stop)
                    else:
                        snapshot, _ = provider._inventory_observation(
                            deadline=deadline, should_stop=should_stop, verify_identity=False)
                    if snapshot.get("complete") is not True or not isinstance(snapshot.get("models"), list):
                        if snapshot.get("error") in {"Basalt resident identity changed", "Basalt native image capability changed"}:
                            return {"complete": False, "models": [], "error": snapshot["error"]}
                        raise RuntimeError("Basalt inventory incomplete")
                    for row in snapshot["models"]:
                        if (not isinstance(row, dict) or row.get("name") != provider.route.logical_model
                                or row.get("model") != provider.route.logical_model or row.get("backend") != PROVIDER):
                            return {"complete": False, "models": [], "error": "Basalt inventory identity mismatch"}
                    rows.extend(snapshot["models"])
                except Exception:
                    # No fallback to a different pack if any owned process state is unknown.
                    return {"complete": False, "models": [], "error": "Basalt owned inventory incomplete"}
            if len(rows) > 1:
                return {"complete": False, "models": [], "error": "Basalt exclusive residency violated"}
            if authority_current is not None and not authority_current():
                return {"complete": False, "models": [], "error": "Basalt resident identity changed"}
            return {"complete": True, "models": rows}
        finally:
            self._lock.release()

    def native_admission_valid(self, model: str) -> bool:
        provider = self.provider_for_model(model)
        return provider is not None and provider.native_admission_valid()

    def preparation_blocker(self, model: str) -> str | None:
        provider = self.provider_for_model(model)
        if provider is None:
            return "basalt_route_missing"
        try:
            if not provider.route.native.pack.is_file():
                return "basalt_model_pack_missing"
            if not provider.route.native.executable.is_file():
                return "basalt_executable_missing"
            if not provider.route.native.python.is_file():
                return "basalt_python_missing"
        except OSError:
            return "basalt_model_files_unavailable"
        return None

    def ready_for_model(self, model: str) -> bool:
        snapshot = self.inventory()
        return (snapshot.get("complete") is True and len(snapshot["models"]) == 1
                and snapshot["models"][0].get("name") == model)

    def prepare(self, model: str, *, deadline: float, should_stop: Callable[[], bool] | None,
                admit: Callable[[], dict[str, Any]]) -> None:
        with self._lock:
            provider = self.provider_for_model(model)
            if provider is None:
                raise ValueError("Basalt model identity mismatch")
            snapshot = self.inventory()
            if snapshot.get("complete") is not True:
                raise RuntimeError("Basalt exclusive residency unverified")
            if snapshot["models"]:
                if snapshot["models"][0].get("name") != model:
                    raise RuntimeError("Another Basalt pack is resident; scheduler must unload it first")
                return
            provider.prepare(model, deadline=deadline, should_stop=should_stop, admit=admit)
            if not self.ready_for_model(model):
                raise RuntimeError("Basalt resident identity not confirmed")

    def unload(self, model: str, endpoint: str) -> bool:
        with self._lock:
            provider = self.provider_for_model(model)
            if provider is None:
                return False
            snapshot = self.inventory()
            if snapshot.get("complete") is not True or len(snapshot["models"]) != 1:
                return False
            resident = snapshot["models"][0]
            if resident.get("name") != model or resident.get("endpoint_id") != endpoint:
                return False
            if not provider.unload(model, endpoint):
                return False
            verified = self.inventory()
            return verified.get("complete") is True and not verified["models"]

    def request_stream(self, endpoint: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        model = payload.get("model")
        not_resident = {"error": "Basalt model is not scheduler-resident", "_lah_provider": PROVIDER}
        if not isinstance(model, str):
            return _native_request_failure(not_resident, sent=False)
        provider = self.provider_for_model(model)
        changed = {"error": "Basalt resident identity changed", "error_code": "model_identity_changed",
                   "_lah_provider": PROVIDER}
        if provider is None or getattr(provider, "runtime", None) is None:
            return _native_request_failure(not_resident, sent=False)
        route, runtime, binding = provider.route, provider.runtime, provider._loaded_proof_binding
        ready = runtime.ready
        if ready is None:
            return _native_request_failure(not_resident, sent=False)
        try:
            process = getattr(runtime, "_process", None)
            capture = getattr(runtime, "_stream_owner", None)
            same_owner = getattr(runtime, "_same_stream_owner", None)
            owner = capture() if callable(capture) else None
            native_cfg = getattr(runtime, "config", None)
            endpoint_url = getattr(runtime, "base_url", None)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return _native_request_failure(changed, sent=False)

        def selected_authority() -> bool:
            try:
                return (self.provider_for_model(model) is provider and provider.route is route
                        and provider.runtime is runtime and runtime.ready is ready
                        and provider._loaded_proof_binding is binding
                        and getattr(runtime, "_process", None) is process
                        and getattr(runtime, "config", None) is native_cfg
                        and getattr(runtime, "base_url", None) == endpoint_url
                        and (not callable(same_owner) or (owner is not None and same_owner(owner))))
            except (AttributeError, RuntimeError, TypeError, ValueError):
                return False

        snapshot = self._inventory_snapshot(authority_model=model, verify_identity=False)
        if not selected_authority():
            return _native_request_failure(changed, sent=False)
        if (snapshot.get("complete") is not True or len(snapshot["models"]) != 1
                or snapshot["models"][0].get("name") != model):
            return _native_request_failure(not_resident, sent=False)
        return provider.request_stream(endpoint, payload, _selected_authority=selected_authority, **kwargs)

    def model_capability_metadata(self, model: str) -> dict[str, Any] | None:
        provider = self.provider_for_model(model)
        if provider is None:
            return None
        route = provider.route

        def current() -> bool:
            return self.provider_for_model(model) is provider and provider.route is route

        def unavailable(reason: str) -> dict[str, Any]:
            return {"model": model, "capabilities": [], "capabilities_complete": False,
                    "_lah_provider": PROVIDER, "unavailable_reason": reason}

        blocker = self.preparation_blocker(model)
        if not current():
            return unavailable("basalt_native_identity_unverified")
        if blocker:
            return unavailable(blocker)
        # Provider already performs the exact artifact check. Doing it here as
        # well repeats the whole renderer observation without a stronger fence.
        result, reason = provider._capability_metadata_observation(model)
        if not current():
            return unavailable("basalt_native_identity_unverified")
        return unavailable(reason) if reason else result

    def model_digest(self, model: str) -> str | None:
        provider = self.provider_for_model(model)
        return provider.model_digest(model) if provider else None

    def explicit_long_context_limit(self, model: str) -> int | None:
        provider = self.provider_for_model(model)
        return provider.explicit_long_context_limit(model) if provider else None

    def execution_identity(self, model: str, payload: Any = None) -> dict[str, Any] | None:
        provider = self.provider_for_model(model)
        if provider is None:
            return None
        identity = provider.execution_identity(model, payload)
        return identity if self.provider_for_model(model) is provider else None

    def listing(self) -> list[dict[str, Any]]:
        """Provisioned file metadata only; not a residency or quality proof."""
        output = []
        for model, provider in self._providers.items():
            route = provider.route
            try:
                if not route.native.pack.is_file():
                    continue
                size = route.native.pack.stat().st_size
            except OSError:
                continue
            output.append({"name": model, "model": model, "served_model": route.native.alias,
                           "backend": PROVIDER, "digest": provider.model_digest(model), "qualification": "unverified",
                           "pack_size_bytes": size, "context_length": route.native.context,
                           "allow_tools": route.allow_tools, "allow_images": route.allow_images,
                           **({"native_profile": MINICPM_PROFILE} if route.native.native_profile == MINICPM_PROFILE else {})})
        return output

    def close(self) -> None:
        with self._lock:
            failed = []
            for model, provider in self._providers.items():
                try:
                    provider.runtime.close()
                except Exception:
                    failed.append(model)
            if failed:
                raise RuntimeError("One or more owned Basalt runtimes could not be stopped")
