"""Scheduler-facing Basalt route. No automatic external endpoint adoption."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any, Callable

from .basalt_runtime import BasaltConfig, BasaltRuntime
from .basalt_transport import PROVIDER, build_chat_payload, parse_chat_stream
from .hardware import detect_hardware


@dataclass(frozen=True)
class BasaltRoute:
    logical_model: str
    native: BasaltConfig
    allow_tools: bool = False
    allow_images: bool = False

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> BasaltRoute | None:
        settings = config.get("basalt", {})
        if not isinstance(settings, dict) or settings.get("enabled") is not True:
            return None
        profile = config.get("hardware", {})
        requested = str(profile.get("profile", "auto")) if isinstance(profile, dict) else "auto"
        detected = detect_hardware(requested, include_openvino=False)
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
            if not target.is_absolute() or not target.is_file():
                raise ValueError(f"Basalt {key} must name an installed local file")
            return target
        logical = settings.get("model")
        alias = settings.get("alias")
        if not isinstance(logical, str) or not logical.strip() or not isinstance(alias, str) or not alias.strip():
            raise ValueError("Basalt logical and native model identities are required")
        context = settings.get("context_tokens", 32768)
        if type(context) is not int or context < 4096:
            raise ValueError("Invalid managed Basalt context")
        native = BasaltConfig(executable=path("executable"), python=path("python"), pack=path("pack"),
                              alias=alias, gpu_index=0, context=context, spec=settings.get("spec", 8),
                              resident_budget_gib=settings.get("resident_budget_gib", 6),
                              ram_cap_bytes=settings.get("ram_cap_bytes", 10_000_000_000),
                              vram_cap_bytes=settings.get("vram_cap_bytes", 13 * 1024**3),
                              ram_reserve_mib=settings.get("ram_reserve_mib", 6144),
                              vram_reserve_mib=settings.get("vram_reserve_mib", 2048),
                              cuda_dll_dir=Path(settings["cuda_dll_dir"]) if settings.get("cuda_dll_dir") else None,
                              vision=settings.get("allow_images") is True)
        return cls(logical.strip(), native, settings.get("allow_tools") is True, native.vision)


class BasaltProvider:
    """One logical model and one owned process. Scheduler owns all load permission."""
    def __init__(self, route: BasaltRoute, *, runtime: BasaltRuntime | None = None):
        self.route = route
        self.runtime = runtime or BasaltRuntime(route.native)

    def supports(self, model: str) -> bool:
        return model == self.route.logical_model

    def prepare(self, model: str, *, deadline: float, should_stop: Callable[[], bool] | None,
                admit: Callable[[], dict[str, Any]]) -> None:
        if not self.supports(model):
            raise ValueError("Basalt model identity mismatch")
        if self.runtime.ready is not None:
            return
        if should_stop and should_stop():
            raise InterruptedError("Basalt admission was cancelled")
        if deadline <= time.monotonic():
            raise TimeoutError("Basalt admission deadline expired")
        decision = admit()
        if not isinstance(decision, dict) or decision.get("state") != "admitted":
            raise RuntimeError("Basalt requires fresh scheduler resource admission")
        self.runtime.start(cancelled=should_stop, timeout=max(0.01, deadline - time.monotonic()))

    def inventory(self) -> dict[str, Any]:
        ready = self.runtime.ready
        if ready is None:
            return {"complete": True, "models": []}
        try:
            health = self.runtime.request_json("/health", timeout=2)
            if health.get("loaded") is not True or health.get("model") != ready.alias:
                raise RuntimeError("Basalt resident identity changed")
        except Exception:
            return {"complete": False, "models": [], "error": "Basalt live model inventory unavailable"}
        # Native planner figures remain estimates, not measured allocations.
        # Do not advertise physical residency values as facts.
        return {"complete": True, "models": [{"name": self.route.logical_model,
                "model": self.route.logical_model, "served_model": ready.alias, "backend": PROVIDER,
                "endpoint_url": self.runtime.base_url, "endpoint_id": self.runtime.base_url,
                "status": "loaded", "context_length": ready.context, "placement_observed": False,
                "placement_source": "basalt_native_plan", "native_plan": ready.plan}]}

    def unload(self, model: str, endpoint: str) -> bool:
        if not self.supports(model):
            return False
        ready = self.runtime.ready
        if ready is not None and endpoint != self.runtime.base_url:
            return False
        self.runtime.close()
        return self.runtime.ready is None

    def request_stream(self, endpoint: str, payload: dict[str, Any], *, deadline: float,
                       should_stop: Callable[[], bool] | None = None, on_chunk=None,
                       on_thinking=None, on_dispatch=None, effort: str | None = None) -> dict[str, Any]:
        if not self.supports(str(payload.get("model", ""))) or self.runtime.ready is None:
            return {"error": "Basalt model is not scheduler-resident", "request_not_sent": True,
                    "retryable": False, "_lah_provider": PROVIDER}
        try:
            body = build_chat_payload(endpoint, payload, self.route.native.alias,
                                      context=self.route.native.context, effort=effort,
                                      allow_tools=self.route.allow_tools, allow_images=self.route.allow_images)
        except ValueError as exc:
            return {"error": str(exc), "request_not_sent": True, "retryable": False, "_lah_provider": PROVIDER}
        sent = False
        def dispatch(started: float) -> None:
            nonlocal sent
            sent = True
            if on_dispatch:
                on_dispatch(started)
        try:
            with self.runtime.open_stream("/v1/chat/completions", body, deadline=deadline,
                                          should_stop=should_stop, on_dispatch=dispatch) as response:
                return parse_chat_stream(response, model=self.route.logical_model, endpoint=endpoint,
                                         alias=self.route.native.alias, on_chunk=on_chunk,
                                         on_thinking=on_thinking, should_stop=should_stop)
        except Exception as exc:
            return {"error": f"Basalt native stream failed: {type(exc).__name__}", "request_not_sent": not sent,
                    "outcome_unknown": sent, "retryable": False, "_lah_provider": PROVIDER}
