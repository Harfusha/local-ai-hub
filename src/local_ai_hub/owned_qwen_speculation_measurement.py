"""Measure a Qwen completion on an already owned, admitted llama.cpp server.

The caller owns model/runtime verification, mode selection, leases and cleanup.
This module never launches a process or changes a route.
"""
from __future__ import annotations

import http.client
import json
import math
import re
import socket
import threading
import time
from collections.abc import Callable

from .recipe_llama_measurement import _digest

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_MAX_RESPONSE = 4 * 1024 * 1024
_IDENTITY = {"target_sha256", "draft_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}


def measure_owned_qwen_speculation(*, port: int, model_alias: str, identity: dict, mode: str,
                                   prompt: dict, seed: int, max_tokens: int, timeout_seconds: float,
                                   current: Callable[[], bool],
                                   sample_memory: Callable[[], tuple[int, int]]) -> dict:
    """Return one native non-streaming response with sampled resource peaks.

    current must verify the live process, exact target/draft and resource lease.
    sample_memory must return owned RAM and VRAM bytes, or raise on uncertainty.
    """
    if (type(port) is not int or not 1 <= port <= 65535 or type(model_alias) is not str or not model_alias
            or type(identity) is not dict or set(identity) != _IDENTITY
            or any(type(v) is not str or not _SHA.fullmatch(v) for v in identity.values())
            or mode not in ("target_only", "with_draft")
            or type(prompt) is not dict or set(prompt) != {"id", "language", "messages"}
            or type(prompt["messages"]) is not list or not prompt["messages"]
            or type(seed) is not int or not 0 <= seed <= 2**31 - 1
            or type(max_tokens) is not int or not 1 <= max_tokens <= 32768
            or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 300):
        raise ValueError("owned_qwen_measurement_input_invalid")
    started = time.monotonic()
    deadline = started + timeout_seconds
    peak = [0, 0]
    stop = threading.Event()
    failures = []
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout_seconds)

    def sample():
        if time.monotonic() >= deadline or current() is not True:
            raise RuntimeError("owned_qwen_measurement_owner_lost")
        values = sample_memory()
        if (type(values) is not tuple or len(values) != 2
                or any(type(v) is not int or v < 0 for v in values)):
            raise ValueError("owned_qwen_measurement_memory_invalid")
        for i, value in enumerate(values):
            peak[i] = max(peak[i], value)

    def monitor():
        try:
            while not stop.wait(.05):
                sample()
        except Exception as exc:
            failures.append(exc)
            sock = connection.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    sample()
    worker = threading.Thread(target=monitor, daemon=True)
    worker.start()
    try:
        body = json.dumps({"model": model_alias, "messages": prompt["messages"], "seed": seed,
                           "temperature": 0, "max_tokens": max_tokens, "stream": False},
                          ensure_ascii=False, allow_nan=False).encode()
        connection.request("POST", "/v1/chat/completions", body,
                           {"Content-Type": "application/json", "Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("owned_qwen_measurement_http_failed")
        chunks, size = [], 0
        while True:
            if failures:
                raise RuntimeError("owned_qwen_measurement_monitor_failed") from failures[0]
            if time.monotonic() >= deadline:
                raise RuntimeError("owned_qwen_measurement_deadline")
            chunk = response.read(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > _MAX_RESPONSE:
                raise ValueError("owned_qwen_measurement_response_limit")
            chunks.append(chunk)
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate native response key")
                result[key] = value
            return result

        native = json.loads(b"".join(chunks), object_pairs_hook=unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        if type(native) is not dict or native.get("model") != model_alias:
            raise ValueError("owned_qwen_measurement_model_mismatch")
    finally:
        stop.set()
        worker.join(timeout=5)
        connection.close()
        if worker.is_alive():
            raise RuntimeError("owned_qwen_measurement_monitor_cleanup_unconfirmed")
    if failures:
        raise RuntimeError("owned_qwen_measurement_monitor_failed") from failures[0]
    sample()
    return {"identity": {**identity, "draft_sha256": identity["draft_sha256"] if mode == "with_draft" else None},
            "input_sha256": _digest(prompt["messages"]), "response": native,
            "elapsed_ms": (time.monotonic() - started) * 1000,
            "peak_ram_bytes": peak[0], "peak_vram_bytes": peak[1]}
