"""Ollama-shaped bridge to an explicitly configured qualified CPU owner."""
from __future__ import annotations

import time
from typing import Any, Callable

from .basalt_transport import parse_chat_stream
from .llama_cpp import LlamaCppRouter
from .qualified_preprocessing_owner import QualifiedPreprocessingOwner


class QualifiedPreprocessingRuntime:
    _supports_http_attempt_telemetry = True

    def __init__(self, config: dict, model: str, scheduler: Any, authority_current: Callable[[], bool]):
        self.config, self.model, self.scheduler = config, model, scheduler
        self.authority_current = authority_current
        self.owner: QualifiedPreprocessingOwner | None = None
        self.recipe: dict | None = None

    def ensure_running(self) -> bool:
        if self.authority_current() is not True:
            return False
        if self.owner is None:
            from .recipe_stock_installation import plan_local_qualified_stock_installation
            from .selected_pack_installer import stock
            from .state_paths import configured_state_dir

            preprocessing = self.config.get("preprocessing", {})
            markers = [(kind, preprocessing.get("qualified_" + kind + "_recipe")) for kind in ("cpu", "cuda")
                       if isinstance(preprocessing.get("qualified_" + kind + "_recipe"), dict)
                       and preprocessing["qualified_" + kind + "_recipe"].get("enabled") is True]
            if len(markers) != 1:
                raise ValueError("qualified_preprocessing_configuration_invalid")
            kind, marker = markers[0]
            required = {"enabled", "plan_sha256", "install_receipt_sha256", "memory_limit_mib"}
            if (not isinstance(marker, dict) or not required <= set(marker)
                    or set(marker) - required - {"selection_policy"} or marker["enabled"] is not True):
                raise ValueError("qualified_preprocessing_configuration_invalid")
            state = configured_state_dir(self.config, create=False)
            trust = self.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
            keys = tuple(k for k in trust if isinstance(k, str)) if isinstance(trust, list) else ()
            policy = marker.get("selection_policy")
            local = plan_local_qualified_stock_installation(state, "preprocessing", trusted_public_keys=keys,
                **({"selection_policy": policy} if policy is not None else {}))
            plan, hardware = local["plan"], local["hardware_evidence"]
            from .recipe_cuda_preprocessing_owner import _PROFILES
            if (not (plan["profile_id"] in _PROFILES if kind == "cuda" else plan["profile_id"] == "gemma-cpu-short-4k")
                    or plan["plan_sha256"] != marker["plan_sha256"]
                    or stock._profile(plan["profile_id"])["model"] != self.model):
                raise ValueError("qualified_preprocessing_configuration_changed")
            ram = hardware["static_capabilities"]["installed_physical_ram_bytes"]
            self.owner = QualifiedPreprocessingOwner(state=state, hardware=hardware,
                hardware_ceiling={"ram_mib": ram // (1024 * 1024)}, actual_capabilities=[plan["actual_capability"]],
                expected_plan_sha256=marker["plan_sha256"], install_receipt_sha256=marker["install_receipt_sha256"],
                scheduler=self.scheduler, memory_limit_mib=marker["memory_limit_mib"], activation_authorized=True,
                authority_current=self.authority_current, trusted_public_keys=keys, selection_policy=policy)
            self.recipe = self.owner._candidate["recipe"]
        return self.owner.start()

    def is_online(self) -> bool:
        return bool(self.owner and self.owner._owner.current(self.owner._identity))

    def capacity_reserved(self) -> bool:
        return bool(self.owner and self.owner._owner._lease is not None)

    def managed_profile_status(self) -> dict:
        return {"managed": self.is_online(), "mode": "qualified_" + (self.owner.device if self.owner else "pending")}

    def qualified_preprocessing_device(self) -> str | None:
        return self.owner.device if self.is_online() else None

    def cpu_route_device_for_model(self, model: str) -> str | None:
        return "none" if model == self.model and self.qualified_preprocessing_device() == "cpu" else None

    def stop_managed_server(self) -> bool:
        return self.owner is None or self.owner.close() is True

    def request_interruptible(self, endpoint: str, payload: dict | None, should_stop: Any, *,
                              timeout: float | None = None, deadline: float | None = None,
                              on_request_attempt: Any = None, task_strategy: str | None = None) -> dict:
        if (endpoint != "/api/generate" or not isinstance(payload, dict) or payload.get("model") != self.model
                or not self.is_online() or payload.get("think") not in (False, None)):
            return {"error": "qualified preprocessing request unsupported", "request_not_sent": True,
                    "operation_not_started": True, "terminal": True, "retryable": False}
        options = payload.get("options") or {}
        sent = False

        def dispatched(started: float) -> None:
            nonlocal sent
            sent = True
            if callable(on_request_attempt):
                on_request_attempt(started)

        try:
            if not isinstance(options, dict) or set(options) - {"num_predict", "temperature", "seed", "num_gpu",
                    "num_thread", "num_ctx", "repeat_penalty", "repeat_last_n"}:
                raise ValueError("unsupported generation options")
            device = self.qualified_preprocessing_device()
            expected_layers = self.recipe.get("gpu_layers", 0) if device == "cuda" and self.recipe else 0
            if device not in ("cpu", "cuda") or options.get("num_gpu", expected_layers) != expected_layers:
                raise ValueError("qualified device placement required")
            if self.recipe is None or options.get("num_thread", self.recipe["threads"]) != self.recipe["threads"]:
                raise ValueError("qualified thread count required")
            context = options.get("num_ctx", self.recipe["context_length"])
            if type(context) is not int or not 1 <= context <= self.recipe["context_length"]:
                raise ValueError("qualified context limit exceeded")
            max_tokens = options.get("num_predict", 512)
            if type(max_tokens) is not int or not 1 <= max_tokens < context:
                raise ValueError("qualified output limit exceeded")
            body = LlamaCppRouter._openai_payload(endpoint, payload, {"served_model": self.model})
            if any(key in body for key in ("tools", "tool_choice", "prompt")):
                raise ValueError("text chat required")
            request = {key: body[key] for key in ("messages", "response_format") if key in body}
            request["stream"] = True
            limit = time.monotonic() + (timeout if timeout is not None else 120)
            if deadline is not None:
                limit = min(limit, deadline)
            with self.owner.open_chat(request, deadline=limit, should_stop=should_stop,
                max_tokens=max_tokens, temperature=options.get("temperature", 0),
                seed=options.get("seed", 0), repeat_penalty=options.get("repeat_penalty", 1.0),
                repeat_last_n=options.get("repeat_last_n", 64), on_dispatch=dispatched) as response:
                return parse_chat_stream(response, model=self.model, endpoint=endpoint, alias=self.owner._owner._alias,
                    should_stop=should_stop, provider="qualified_cpu", provider_name="Qualified CPU",
                    allow_tool_calls=False)
        except Exception as exc:
            # A dispatched request may have reached the server. Never replay it.
            return {"error": f"qualified CPU request failed: {type(exc).__name__}", "outcome_unknown": sent,
                    "request_not_sent": not sent, "operation_not_started": not sent,
                    "terminal": not sent, "retryable": False}
