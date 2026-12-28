"""Pure arithmetic for a *proposed* install disk estimate; no setup authority.

Every allocation is additional concurrent disk demand, rounded by the caller.
Existing files are not credited as available space. Volume IDs must already be
canonical physical-volume identities, not paths or drive aliases.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class Allocation:
    volume: str
    bytes: int


@dataclass(frozen=True)
class DiskEstimate:
    # None is unknown/unbounded; () is a positively established zero demand.
    staged_payload: tuple[Allocation, ...] | None
    runtime_copy: tuple[Allocation, ...] | None
    state_migration: tuple[Allocation, ...] | None
    dependency_expansion: tuple[Allocation, ...] | None


@dataclass(frozen=True)
class VolumeEstimate:
    volume: str
    required_bytes: int
    free_bytes: int | None


@dataclass(frozen=True)
class BudgetEstimate:
    status: str
    volumes: tuple[VolumeEstimate, ...]
    unknown_components: tuple[str, ...]


def evaluate_disk_estimate(
    estimate: DiskEstimate, free_bytes_by_volume: Mapping[str, int | None],
) -> BudgetEstimate:
    """Compare simultaneous additional estimates, never authorize installation.

    No filesystem, volume probing, I/O, rounding, reserve policy or cleanup.
    Caller must provide complete declared demand and measured free-byte data.
    """
    required: dict[str, int] = {}
    unknown: list[str] = []
    for component in ("staged_payload", "runtime_copy", "state_migration", "dependency_expansion"):
        allocations = getattr(estimate, component)
        if type(allocations) is not tuple or any(
            type(item) is not Allocation or type(item.volume) is not str
            or not item.volume or not item.volume.strip()
            or type(item.bytes) is not int or item.bytes < 0
            for item in allocations or ()
        ):
            unknown.append(component)
            continue
        for item in allocations:
            required[item.volume] = required.get(item.volume, 0) + item.bytes

    volumes = []
    for volume, demand in sorted(required.items()):
        free = free_bytes_by_volume.get(volume)
        if type(free) is not int or free < 0:
            free = None
        volumes.append(VolumeEstimate(volume, demand, free))
    if unknown or any(item.free_bytes is None for item in volumes):
        status = "unknown"
    elif any(item.required_bytes > item.free_bytes for item in volumes):
        status = "insufficient"
    else:
        status = "within_estimate"
    return BudgetEstimate(status, tuple(volumes), tuple(unknown))
