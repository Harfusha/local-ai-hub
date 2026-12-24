"""Conservative capacity admission for auxiliary models during OpenCode use."""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

_GIB = 1024**3
_PREFIX = "capacity:"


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
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
           for v in (total, free)) or total <= 0 or not 0 <= free <= total:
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
                          resident_bytes: int = 0, resident_since: float | None = None) -> tuple[str, str] | bool:
    from .gpu_monitor import get_gpu_telemetry

    if store is None or requested is None:
        return False
    try:
        def covers_residency(resource: dict[str, Any]) -> bool:
            timestamp = resource.get("timestamp")
            return (type(resident_bytes) is int and resident_bytes > 0
                    and type(resident_since) in (int, float) and math.isfinite(resident_since)
                    and type(timestamp) in (int, float) and math.isfinite(timestamp)
                    and timestamp >= resident_since)

        resource = get_gpu_telemetry()
        budget = sharing_budget(resource, config)
        if resident_bytes > 0:
            timestamp = resource.get("timestamp")
            # A resident credit needs an actual post-residency sample. Reuse
            # the monitor's existing <=1.5s sample only when it already proves
            # that occupancy, otherwise refresh once without weakening admission.
            recent = (type(timestamp) in (int, float) and math.isfinite(timestamp)
                      and 0 <= time.time() - timestamp <= 1.5)
            if budget is None or not recent or not covers_residency(resource):
                resource = get_gpu_telemetry(refresh=True)
                budget = sharing_budget(resource, config)
        if covers_residency(resource):
            requested = max(0, requested - resident_bytes)
        if budget is None or requested > budget[1]:
            return False
        lease = store.acquire_capacity_lease(owner=f"opencode-share:{kind}:{uuid.uuid4().hex}",
            requested_bytes=requested, total_bytes=min(budget), available_bytes=budget[1])
        if not isinstance(lease, dict):
            return False
        return f"{_PREFIX}{lease['lease_id']}:{lease['owner']}", lease["generation"]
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
    try:
        yield lost
    finally:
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
