"""Conservative capacity admission for auxiliary models during OpenCode use."""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

_GIB = 1024**3
_PREFIX = "capacity:"
_ORDINARY_CUDA_KINDS: ContextVar[frozenset[str]] = ContextVar("ordinary_cuda_kinds", default=frozenset())


def ordinary_cuda_route_matches(kind: str, backend: Any, device: Any) -> bool:
    expected = {"embedding": "sentence-transformers", "reranker": "torch"}.get(kind)
    return expected is not None and backend == expected and isinstance(device, str) and device.casefold() in {"cuda", "cuda:0"}


def ordinary_cuda_route_allowed(kind: str, backend: Any, device: Any, gpu_route: bool) -> bool:
    # The measured lease covers this exact CUDA route, not a later GPU fallback.
    return not gpu_route or kind not in _ORDINARY_CUDA_KINDS.get() or ordinary_cuda_route_matches(kind, backend, device)


def sharing_budget(resource: dict[str, Any], config: dict[str, Any]) -> tuple[int, int] | None:
    """Leave headroom for OpenCode. Unknown or stale telemetry admits nothing."""
    from .scheduler import _gpu_telemetry_freshness_reason

    if resource.get("live_metrics") is False:
        return None
    if "sample_age_seconds" not in resource:
        timestamp = resource.get("timestamp")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
            return None
        resource = {**resource, "sample_age_seconds": time.time() - timestamp}
    if resource.get("available") is not True or _gpu_telemetry_freshness_reason(resource):
        return None
    total, free = resource.get("vram_total_mb"), resource.get("vram_available_mb")
    if (isinstance(total, bool) or not isinstance(total, (int, float)) or not math.isfinite(total)
            or isinstance(free, bool) or not isinstance(free, (int, float)) or not math.isfinite(free)
            or total <= 0 or not 0 <= free <= total):
        return None
    scheduler = config.get("scheduler", {}) if isinstance(config, dict) else {}
    fraction = scheduler.get("opencode_gpu_headroom_fraction", 0.20)
    minimum = scheduler.get("opencode_gpu_headroom_bytes", 2 * _GIB)
    if (isinstance(fraction, bool) or not isinstance(fraction, (int, float))
            or not math.isfinite(fraction) or not 0 <= fraction <= 1
            or type(minimum) is not int or minimum < 0):
        return None
    total_bytes, free_bytes = int(total * 1024**2), int(free * 1024**2)
    reserve = max(minimum, math.ceil(total_bytes * fraction))
    return max(0, total_bytes - reserve), max(0, free_bytes - reserve)


def estimate_weight_budget(weight_bytes: int | None) -> int | None:
    """Conservative admission estimate for weights and execution workspace."""
    if type(weight_bytes) is not int or weight_bytes <= 0:
        return None
    return weight_bytes * 3 + 512 * 1024**2


def local_weight_bytes(directory: Path | None) -> int | None:
    if directory is None:
        return None
    try:
        files = list(directory.glob("*.safetensors"))
        if not files:
            files = list(directory.glob("pytorch_model*.bin"))
        if not files or len(files) > 128:
            return None
        return sum(path.stat().st_size for path in files if path.is_file()) or None
    except OSError:
        return None


def cached_snapshot(model: str) -> Path | None:
    import os
    import re

    try:
        direct = Path(model).expanduser()
        if direct.is_dir() and not direct.is_symlink():
            return direct.resolve(strict=True)
        if "/" not in model or ".." in model or "\\" in model:
            return None
        bases = [Path(os.environ["HF_HOME"]) / "hub"] if os.environ.get("HF_HOME") else []
        bases.append(Path.home() / ".cache" / "huggingface" / "hub")
        for base in bases:
            repo = base / ("models--" + model.replace("/", "--"))
            if not (repo / "refs" / "main").is_file():
                continue
            revision = (repo / "refs" / "main").read_text(encoding="ascii").strip()
            if re.fullmatch(r"[0-9a-f]{40}", revision):
                path = repo / "snapshots" / revision
                if path.is_dir() and not path.is_symlink():
                    return path.resolve(strict=True)
    except (OSError, UnicodeError, RuntimeError):
        pass
    return None


def ollama_weight_bytes(base_url: str, model: str) -> int | None:
    """Read exact installed model size from a local Ollama inventory."""
    try:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            return None
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/tags", timeout=1.0) as response:
            raw = response.read(4 * 1024**2 + 1)
        if len(raw) > 4 * 1024**2:
            return None
        rows = json.loads(raw).get("models", [])
        return next((row["size"] for row in rows if isinstance(row, dict)
                     and row.get("name") == model and type(row.get("size")) is int
                     and row["size"] > 0), None)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def claim_shared_capacity(store: Any, requested: int | None, config: dict[str, Any], kind: str, *,
                          resident_bytes: int = 0, resident_since: float | None = None,
                          ordinary_cuda: bool = False,
                          native_floor: Callable[[], int] | None = None,
                          native_reclaim: Callable[[int], dict[str, Any] | None] | None = None) -> tuple[str, str] | bool:
    from .gpu_monitor import get_gpu_telemetry

    if store is None or requested is None:
        return False
    try:
        def covers_residency(resource: dict[str, Any]) -> bool:
            timestamp = resource.get("timestamp")
            return (type(resident_bytes) is int and resident_bytes > 0
                    and isinstance(resident_since, (int, float)) and not isinstance(resident_since, bool)
                    and math.isfinite(resident_since)
                    and isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and math.isfinite(timestamp)
                    and timestamp >= resident_since)

        def capacity_budget(resource: dict[str, Any]) -> tuple[int, int] | None:
            if not ordinary_cuda:
                return sharing_budget(resource, config)
            from .scheduler import _gpu_capacity_bytes, _gpu_telemetry_freshness_reason

            if "sample_age_seconds" not in resource:
                timestamp = resource.get("timestamp")
                if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
                    return None
                resource = {**resource, "sample_age_seconds": time.time() - timestamp}
            if ((callable(native_floor) or callable(native_reclaim))
                    and (type(resource.get("capacity_gpu_index")) is not int or resource["capacity_gpu_index"] != 0
                         or not isinstance(resource.get("capacity_gpu_identity"), str))):
                return None  # The actual wired CUDA0 route must use its own measured device.
            if (resource.get("live_metrics") is False or resource.get("integrated") is True
                    or resource.get("shared_memory") is True
                    or resource.get("policy_measurement_basis") == "shared_unified_observed"
                    or _gpu_telemetry_freshness_reason(resource)):
                return None
            # Ordinary pinned CUDA auxiliary work uses measured dedicated
            # headroom, not the unrelated OpenCode reservation. All leases
            # compete for the same current free budget atomically.
            return _gpu_capacity_bytes(resource)

        resource = get_gpu_telemetry()
        budget = capacity_budget(resource)
        if ordinary_cuda and budget is None:
            resource = get_gpu_telemetry(refresh=True)
            budget = capacity_budget(resource)
        if resident_bytes > 0:
            timestamp = resource.get("timestamp")
            # A resident credit needs an actual post-residency sample. Reuse
            # the monitor's existing <=1.5s sample only when it already proves
            # that occupancy, otherwise refresh once without weakening admission.
            recent = (isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and math.isfinite(timestamp)
                      and 0 <= time.time() - timestamp <= 1.5)
            if budget is None or not recent or not covers_residency(resource):
                resource = get_gpu_telemetry(refresh=True)
                budget = capacity_budget(resource)
        initial_requested = requested
        owner_kind = "auxiliary-share" if ordinary_cuda else "opencode-share"
        def attempt(current: dict[str, Any], current_budget: tuple[int, int] | None) -> tuple[tuple[str, str] | bool, int]:
            effective = max(0, initial_requested - resident_bytes) if covers_residency(current) else initial_requested
            floor = native_floor() if ordinary_cuda and callable(native_floor) else 0
            if (current_budget is None or type(floor) is not int or floor < 0
                    or effective + floor > current_budget[1]):
                return False, effective
            timestamp = current.get("timestamp")
            if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
                    or not math.isfinite(timestamp)):
                return False, effective
            measured = ordinary_cuda
            identity = current.get("capacity_gpu_identity") if measured else None
            if not (isinstance(identity, str) and len(identity) == 64 and all(c in "0123456789abcdef" for c in identity)):
                identity = None
            lease = store.acquire_capacity_lease(owner=f"{owner_kind}:{kind}:{uuid.uuid4().hex}",
                requested_bytes=effective, total_bytes=current_budget[0] if measured else min(current_budget),
                available_bytes=current_budget[1], **({"require_unreserved": True} if ordinary_cuda else {}),
                free_sample_timestamp=timestamp,
                **({"capacity_gpu_identity": identity} if identity is not None else {}),
                **({"protected_free_bytes": floor} if floor else {}))
            if not isinstance(lease, dict) or not isinstance(lease.get("generation"), str):
                return False, effective
            return (f"{_PREFIX}{lease['lease_id']}:{lease['owner']}", lease["generation"]), effective
        claim, effective = attempt(resource, budget)
        if not claim and ordinary_cuda and budget is not None and callable(native_reclaim) and effective > 0:
            # Only an exact scheduler-owned idle resize may return a new
            # physical sample. One atomic retry, never another native control.
            refreshed = native_reclaim(effective)
            if isinstance(refreshed, dict):
                claim, _ = attempt(refreshed, capacity_budget(refreshed))
        return claim
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _shared_identity(token: str) -> tuple[str, str] | None:
    if not token.startswith(_PREFIX):
        return None
    parts = token.split(":", 2)
    return (parts[1], parts[2]) if len(parts) == 3 else None


def shared_capacity_valid(store: Any, token: str, generation: str | None = None) -> bool:
    identity = _shared_identity(token)
    if identity is None or store is None:
        return False
    try:
        snapshot = store.capacity_snapshot()
        return bool(snapshot and any(lease.get("lease_id") == identity[0] and lease.get("owner") == identity[1]
            and (generation is None or lease.get("generation") == generation) for lease in snapshot["leases"]))
    except (OSError, ValueError, KeyError):
        return False


@contextmanager
def capacity_guard(store: Any, token: str, generation: str) -> Iterator[threading.Event | None]:
    if _shared_identity(token) is None:
        with store.keepalive(token, generation, state="active") as lost:
            yield lost
        return
    lost = threading.Event()
    if not shared_capacity_valid(store, token, generation):
        lost.set()
    stop = threading.Event()

    def monitor() -> None:
        while not stop.wait(1.0):
            if not shared_capacity_valid(store, token, generation):
                lost.set()
                return

    worker = threading.Thread(target=monitor, name="gpu-capacity-guard", daemon=True)
    worker.start()
    identity = _shared_identity(token)
    kind = identity[1].split(":", 2)[1] if identity and identity[1].startswith("auxiliary-share:") else None
    route_token = _ORDINARY_CUDA_KINDS.set(_ORDINARY_CUDA_KINDS.get() | {kind}) if kind in {"embedding", "reranker"} else None
    try:
        yield lost
    finally:
        if route_token is not None:
            _ORDINARY_CUDA_KINDS.reset(route_token)
        stop.set()
        worker.join(timeout=1.0)
        if not shared_capacity_valid(store, token, generation):
            lost.set()


def release_shared_capacity(store: Any, token: str, generation: str) -> bool | None:
    identity = _shared_identity(token)
    if identity is None:
        return None
    try:
        return store.release_capacity_lease(identity[0], identity[1], generation) is True
    except (OSError, ValueError, AttributeError):
        return False
