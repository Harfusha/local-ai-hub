from __future__ import annotations

import math
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any


def _safe_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return min(maximum, max(minimum, result))


def _safe_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(result):
        return default
    return min(maximum, max(minimum, result))


def normalize_changed_paths(
    root: str | os.PathLike[str],
    paths: list[str] | tuple[str, ...] | set[str] | frozenset[str],
) -> list[str]:
    """Return unique project-relative paths, rejecting root escapes."""
    if isinstance(root, bool) or not isinstance(root, (str, os.PathLike)) or "\x00" in str(root):
        raise ValueError("root directory cannot contain null bytes or invalid types")
    root_path = Path(root).expanduser().resolve(strict=False)
    if not root_path.is_dir():
        raise ValueError(f"root directory does not exist: {root}")
    if not isinstance(paths, (list, tuple, set, frozenset)) or not paths:
        raise ValueError("changed paths must be a non-empty list or set")
    normalized: set[str] = set()
    for raw in paths:
        if raw is None or isinstance(raw, bool) or not isinstance(raw, (str, os.PathLike)):
            continue
        value = str(raw).strip()
        if not value:
            continue
        if "\x00" in value:
            raise ValueError("changed path cannot contain null bytes")
        candidate = (root_path / value).resolve(strict=False) if not Path(value).is_absolute() else Path(value).expanduser().resolve(strict=False)
        try:
            relative = candidate.relative_to(root_path)
        except ValueError as exc:
            raise ValueError(f"changed path must remain within root: {value}") from exc
        if relative == Path("."):
            raise ValueError("changed path must name a file")
        normalized.add(relative.as_posix())
    if not normalized:
        raise ValueError("changed paths must contain at least one non-empty path")
    return sorted(normalized)


def path_coverage_metadata(requested_paths_count: int, accepted_paths_count: int) -> dict[str, Any]:
    omitted_paths_count = max(0, requested_paths_count - accepted_paths_count)
    return {
        "requested_paths_count": requested_paths_count,
        "accepted_paths_count": accepted_paths_count,
        "truncated": omitted_paths_count > 0,
        "omitted_paths_count": omitted_paths_count,
    }


def apply_path_coverage(result: dict[str, Any], args: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    requested = args.get("requested_paths_count")
    if isinstance(requested, bool) or not isinstance(requested, int) or requested < len(paths):
        requested = len(paths)
    metadata = path_coverage_metadata(requested, len(paths))
    # Queue metadata identifies an actual max_paths cap. Direct service calls have no cap.
    metadata["truncated"] = args.get("truncated") is True and metadata["truncated"]
    if not metadata["truncated"]:
        metadata["omitted_paths_count"] = 0
    result.update(metadata)
    if metadata["truncated"]:
        result["partial"] = True
    return result


class SpeculativeLintQueue:
    """Opt-in debounce/cancellation facade over durable async jobs."""

    def __init__(self, async_jobs: Any, config: dict[str, Any]):
        self.async_jobs = async_jobs
        cfg = config.get("speculative_lint", {}) if isinstance(config, dict) else {}
        if not isinstance(cfg, dict):
            cfg = {}
        from .features import FeatureSet

        self.enabled = FeatureSet(config).operation_enabled("local_ai_task", "speculative_lint")
        self.debounce_seconds = _safe_float(cfg.get("debounce_seconds"), 1.0, 0.0, 30.0)
        self.max_paths = _safe_int(cfg.get("max_paths"), 64, 1, 256)
        self.max_tracked_roots = _safe_int(cfg.get("max_tracked_roots"), 128, 1, 1024)
        self._lock = threading.RLock()
        self._root_jobs: OrderedDict[str, str] = OrderedDict()

    def submit(
        self,
        root: str,
        paths: list[str] | tuple[str, ...] | set[str] | frozenset[str],
        command: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            return {
                "success": False,
                "unsupported": True,
                "feature": "speculative_lint",
                "error": "speculative lint is disabled (speculative_lint.enabled=false)",
                "terminal": True,
                "retryable": False,
            }
        try:
            if isinstance(root, bool) or not isinstance(root, (str, os.PathLike)) or "\x00" in str(root):
                raise ValueError("root must be a path without null bytes")
            if not isinstance(paths, (list, tuple, set, frozenset)):
                raise ValueError("changed paths must be a list or set")
            normalized_root = str(Path(root).expanduser().resolve(strict=False))
            ordered_paths = sorted(paths) if isinstance(paths, (set, frozenset)) else paths
            requested_paths = normalize_changed_paths(normalized_root, list(ordered_paths))
            selected_paths = list(ordered_paths)[: self.max_paths]
            normalized_paths = normalize_changed_paths(normalized_root, selected_paths)
            coverage = path_coverage_metadata(len(requested_paths), len(normalized_paths))
        except (TypeError, ValueError, OSError, RuntimeError, OverflowError) as exc:
            return {"success": False, "error": f"invalid root or changed paths: {exc}",
                    "terminal": True, "retryable": False}
        key = os.path.normcase(normalized_root)
        with self._lock:
            previous = self._root_jobs.get(key)
            result = self.async_jobs.submit(
                "speculative_lint",
                {"root": normalized_root, "paths": normalized_paths, "command": str(command or "")[:4000], **coverage},
                dispatch_delay_seconds=self.debounce_seconds,
            )
            if result.get("success") is True and result.get("job_id"):
                current = str(result["job_id"])
                # Keep the existing job if submission failed or coalesced.
                # Cancel only after a distinct replacement was accepted.
                if previous and previous != current:
                    self.async_jobs.cancel(previous)
                self._root_jobs[key] = current
                self._root_jobs.move_to_end(key)
                while len(self._root_jobs) > self.max_tracked_roots:
                    self._root_jobs.popitem(last=False)
        result.update({"read_only": True, "auto_fix": False, "paths": normalized_paths, "debounce_seconds": self.debounce_seconds, **coverage})
        return result

    def status(self, job_id: str) -> dict[str, Any]:
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id cannot be empty")
        return self.async_jobs.status(job_id)

    def cancel(self, job_id: str) -> dict[str, Any]:
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id cannot be empty")
        result = self.async_jobs.cancel(job_id)
        if isinstance(result, dict) and result.get("success") is True:
            with self._lock:
                for key, tracked_job_id in tuple(self._root_jobs.items()):
                    if tracked_job_id == job_id:
                        self._root_jobs.pop(key, None)
        return result
