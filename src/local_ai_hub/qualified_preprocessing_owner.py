"""Explicitly authorized, isolated native owner for a verified preprocessing install.

No model is started by construction. The caller owns activation authority and
the scheduler; failed cleanup retains the existing CPU owner's reservation.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import time
from typing import Any, Callable, Iterator
from urllib.request import Request

from .llama_cpp import _open_interruptible_response, _stop_requested
from .recipe_candidate_store import canonical_experiment_identity
from .recipe_cpu_preprocessing_owner import CpuPreprocessingOwner
from .recipe_preprocessing_install_evidence import preprocessing_install_binding
from .recipe_stock_installation import _read_evidence
from .selected_pack_installer import parse_stage_receipt, selected_stock_recipe_candidates


class QualifiedPreprocessingOwner:
    """Serve bounded OpenAI-compatible text requests through the pinned CPU owner."""

    def __init__(self, *, state: Any, hardware: dict, hardware_ceiling: dict, actual_capabilities: list,
                 expected_plan_sha256: str, install_receipt_sha256: str, scheduler: Any,
                 memory_limit_mib: int, activation_authorized: bool, authority_current: Callable[[], bool],
                 trusted_public_keys: tuple[str, ...] = (), selection_policy: dict | None = None) -> None:
        if activation_authorized is not True or not callable(authority_current):
            raise ValueError("qualified_preprocessing_activation_required")
        binding = preprocessing_install_binding(state, hardware=hardware, hardware_ceiling=hardware_ceiling,
            actual_capabilities=actual_capabilities, expected_plan_sha256=expected_plan_sha256,
            install_receipt_sha256=install_receipt_sha256, trusted_public_keys=trusted_public_keys,
            selection_policy=selection_policy)
        from .recipe_cuda_preprocessing_owner import CudaPreprocessingOwner, _PROFILES
        cuda = binding["profile_id"] in _PROFILES
        if not cuda and binding["profile_id"] != "gemma-cpu-short-4k":
            raise ValueError("qualified_preprocessing_owner_profile_unsupported")
        if binding.get("smoke_memory_limit_mib") not in (None, memory_limit_mib):
            raise ValueError("qualified_preprocessing_smoke_memory_mismatch")
        stage_sha = binding["stage_receipt_sha256"]
        stage = parse_stage_receipt(_read_evidence(state, "stage", stage_sha), expected_sha256=stage_sha)
        base = next(c for c in selected_stock_recipe_candidates("preprocessing") if c["id"] == binding["profile_id"])
        candidate = {**base, "recipe": binding["recipe"], "experiment_options": []}
        spec = {"role": "preprocessing", "config": binding["recipe"], "seed": 0,
                "workload": {"suite_id": "qualified-preprocessing-runtime", "data_sha256": expected_plan_sha256},
                "methodology": {"id": "qualified-native-serving/1"}}
        identity = canonical_experiment_identity(candidate, spec)
        self._candidate, self._spec, self._identity = candidate, spec, identity
        hardware_sha = hashlib.sha256(json.dumps(hardware, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        self.device = "cuda" if cuda else "cpu"
        gpu = {}
        if cuda:
            from .gpu_monitor import get_gpu_telemetry
            telemetry = get_gpu_telemetry(refresh=True)
            gpu_id, limit = telemetry.get("capacity_gpu_identity"), binding.get("smoke_gpu_limit_mib")
            if (telemetry.get("available") is not True or telemetry.get("live_metrics") is not True
                    or telemetry.get("vendor") != "nvidia" or telemetry.get("backend") != "cuda"
                    or telemetry.get("integrated") is not False or telemetry.get("shared_memory") is not False
                    or type(gpu_id) is not str or len(gpu_id) != 64
                    or type(limit) is not int or limit <= 0 or not isinstance(binding.get("cuda_device"), dict)):
                raise ValueError("qualified_preprocessing_cuda_unreported")
            gpu = {"gpu_identity": gpu_id, "gpu_limit_bytes": limit * 1024**2}
        owner_type = CudaPreprocessingOwner if cuda else CpuPreprocessingOwner
        self._owner = owner_type(scheduler=scheduler, stages={identity: stage},
            authorized_ids=frozenset({identity}), hardware_sha256=hardware_sha,
            memory_limit_mib=memory_limit_mib, authority_current=authority_current, **gpu)
        if cuda and self._owner.portable_device_matches(binding["cuda_device"]) is not True:
            raise ValueError("qualified_preprocessing_cuda_identity_mismatch")

    def start(self) -> bool:
        """Acquire the existing scheduler lease and launch only the verified pack."""
        return self._owner.admit(self._candidate, self._spec, self._identity)

    def close(self) -> bool:
        return self._owner.close()

    @contextmanager
    def open_chat(self, payload: dict, *, deadline: float, should_stop: Any = None,
                  max_tokens: int = 512, temperature: float = 0, seed: int = 0,
                  repeat_penalty: float = 1.0, repeat_last_n: int = 64, on_dispatch: Any = None) -> Iterator[Any]:
        """Pin the connection to the owned listener before sending request bytes.

        The response is streamed under the existing interruptible transport.
        Callers may supply text messages and a JSON response schema only.
        """
        if (not isinstance(payload, dict) or set(payload) - {"messages", "response_format", "stream"}
                or not isinstance(payload.get("messages"), list) or not payload["messages"]
                or any(not isinstance(m, dict) or set(m) != {"role", "content"}
                       or m["role"] not in ("system", "user", "assistant")
                       or not isinstance(m["content"], str) for m in payload["messages"])
                or type(max_tokens) is not int or not 1 <= max_tokens < self._candidate["recipe"]["context_length"]
                or type(temperature) not in (int, float) or not 0 <= temperature <= 1
                or type(seed) is not int or not 0 <= seed <= 2**31 - 1
                or type(repeat_penalty) not in (int, float) or not 0.1 <= repeat_penalty <= 3
                or type(repeat_last_n) is not int or not 0 <= repeat_last_n <= 4096
                or type(payload.get("stream", False)) is not bool
                or ("response_format" in payload and not isinstance(payload["response_format"], dict))):
            raise ValueError("qualified_preprocessing_request_invalid")
        owner = self._owner
        with owner._lock:
            if not owner.current(self._identity) or not owner._listener_owned() or time.monotonic() >= deadline:
                raise RuntimeError("qualified_preprocessing_owner_unavailable")
            port, alias = owner._port, owner._alias
            url = f"http://127.0.0.1:{port}/v1/chat/completions"
            body = {**payload, "model": alias, "temperature": temperature, "seed": seed, "max_tokens": max_tokens,
                    "reasoning_effort": "none", "repeat_penalty": repeat_penalty, "repeat_last_n": repeat_last_n,
                    **({"stream_options": {"include_usage": True}} if payload.get("stream") else {})}
            data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
            if len(data) > 256 * 1024:
                raise ValueError("qualified_preprocessing_request_too_large")
            request = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
            attempted = False

            def before_send(target: str, peer: Any) -> None:
                nonlocal attempted
                if (attempted or target != url or not isinstance(peer, tuple) or len(peer) < 2
                        or peer[0] != "127.0.0.1" or peer[1] != port
                        or not owner.current(self._identity) or not owner._listener_owned()):
                    raise RuntimeError("qualified_preprocessing_listener_changed")
                attempted = True

            def stopped() -> bool:
                return _stop_requested(should_stop) or not owner.current(self._identity)

            with _open_interruptible_response(request, deadline, stopped, before_send=before_send,
                    **({"on_dispatch": on_dispatch} if callable(on_dispatch) else {})) as response:
                yield response
            if not owner.current(self._identity) or not owner._listener_owned():
                raise RuntimeError("qualified_preprocessing_listener_changed")
