"""Measure streaming chat on an already owned, identity-verified llama.cpp server.

The caller owns admission, process containment, identity verification and
cleanup. No server is launched here. A missing measurement fails closed.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import re
import time
from collections.abc import Callable

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_IDENTITY = {"artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}
_MAX_LINE = 1024 * 1024
_MAX_OUTPUT = 4 * 1024 * 1024


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def measure_owned_llama_chat(
    *, port: int, model_alias: str, identity: dict, prompt: dict, seed: int,
    max_tokens: int, timeout_seconds: float, current: Callable[[], bool],
    sample_memory: Callable[[], tuple[int, int]], sample_power: Callable[[], float] | None = None,
) -> dict:
    """Return one measured response for the paired evaluator.

    current must verify the live process, model and resource lease. Memory
    samples must come from that owner; CPU-only owners may report verified
    zero VRAM. A length-limited response is explicitly incomplete.
    """
    if (type(port) is not int or not 1 <= port <= 65535
            or type(model_alias) is not str or not model_alias
            or type(identity) is not dict or set(identity) != _IDENTITY
            or any(type(v) is not str or not _SHA.fullmatch(v) for v in identity.values())
            or type(prompt) is not dict or set(prompt) != {"id", "language", "messages", "phase"}
            or type(prompt["messages"]) is not list or not prompt["messages"]
            or type(seed) is not int or not 0 <= seed <= 2**31 - 1
            or type(max_tokens) is not int or not 1 <= max_tokens <= 32768
            or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 300):
        raise ValueError("recipe_llama_measurement_input_invalid")
    started = time.monotonic()
    deadline = started + timeout_seconds

    def guard() -> None:
        if time.monotonic() >= deadline or current() is not True:
            raise RuntimeError("recipe_llama_measurement_owner_lost")

    peak = [0, 0]
    power_samples = []

    def sample() -> None:
        values = sample_memory()
        if (type(values) is not tuple or len(values) != 2
                or any(type(v) is not int or v < 0 for v in values)):
            raise ValueError("recipe_llama_measurement_memory_invalid")
        for i, value in enumerate(values):
            peak[i] = max(peak[i], value)
        if sample_power is not None:
            power_samples.append((time.monotonic(), sample_power()))

    guard()
    sample()
    body = json.dumps({"model": model_alias, "messages": prompt["messages"],
                       "seed": seed, "temperature": 0, "max_tokens": max_tokens,
                       "stream": True, "stream_options": {"include_usage": True}},
                      ensure_ascii=False, allow_nan=False).encode()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=min(5, timeout_seconds))
    chunks: list[str] = []
    size = 0
    first = finish = tokens = None
    done = False
    try:
        connection.request("POST", "/v1/chat/completions", body,
                           {"Content-Type": "application/json", "Accept": "text/event-stream"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("recipe_llama_measurement_http_failed")
        while True:
            guard()
            line = response.readline(_MAX_LINE + 1)
            if not line or len(line) > _MAX_LINE:
                raise ValueError("recipe_llama_measurement_stream_invalid")
            line = line.strip()
            if not line or line.startswith(b":"):
                continue
            if not line.startswith(b"data:"):
                raise ValueError("recipe_llama_measurement_stream_invalid")
            data = line[5:].strip()
            if data == b"[DONE]":
                done = True
                break
            event = json.loads(data)
            if type(event) is not dict or event.get("model") != model_alias:
                raise ValueError("recipe_llama_measurement_identity_mismatch")
            usage = event.get("usage")
            choices = event.get("choices")
            if type(choices) is not list or len(choices) > 1:
                raise ValueError("recipe_llama_measurement_choices_invalid")
            # After the unique finish, only its optional usage-only receipt
            # may precede [DONE]. Do not accept further generation frames.
            if finish is not None and (choices or usage is None):
                raise ValueError("recipe_llama_measurement_finish_invalid")
            for choice in choices:
                if type(choice) is not dict or choice.get("index") != 0:
                    raise ValueError("recipe_llama_measurement_choices_invalid")
                delta = choice.get("delta")
                if type(delta) is not dict:
                    raise ValueError("recipe_llama_measurement_delta_invalid")
                if delta.get("tool_calls") or delta.get("function_call"):
                    raise ValueError("recipe_llama_measurement_unexpected_tool")
                content = delta.get("content")
                if content is not None:
                    if type(content) is not str or finish is not None:
                        raise ValueError("recipe_llama_measurement_delta_invalid")
                    if content and first is None:
                        first = time.monotonic()
                    size += len(content.encode())
                    if size > _MAX_OUTPUT:
                        raise ValueError("recipe_llama_measurement_output_limit")
                    chunks.append(content)
                reason = choice.get("finish_reason")
                if reason is not None:
                    if finish is not None or reason not in ("stop", "length"):
                        raise ValueError("recipe_llama_measurement_finish_invalid")
                    finish = reason
            if usage is not None:
                count = usage.get("completion_tokens") if type(usage) is dict else None
                # Usage may share the finish frame or follow it once. Earlier
                # counters cannot establish the completed output's token count.
                if type(count) is not int or count < 0 or tokens is not None or finish is None:
                    raise ValueError("recipe_llama_measurement_usage_invalid")
                tokens = count
            sample()
        guard()
        sample()
        ended = time.monotonic()
    finally:
        connection.close()
    if not done or finish is None or tokens is None:
        raise ValueError("recipe_llama_measurement_incomplete_stream")
    from .recipe_energy import integrate_power_samples
    energy_j = integrate_power_samples(power_samples) if sample_power is not None else None
    return {"identity": dict(identity), "input_sha256": _digest(prompt), "text": "".join(chunks),
            "complete": finish == "stop" and first is not None, "elapsed_ms": (ended - started) * 1000,
            "ttft_ms": (first - started) * 1000 if first is not None else None, "energy_j": energy_j,
            "prefill_ms": None, "output_tokens": tokens, "ram_bytes": peak[0], "vram_bytes": peak[1]}
