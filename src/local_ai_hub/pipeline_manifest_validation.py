"""Verify sealed pipeline manifests and split isolation before training export."""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping

from .model_pipeline import (
    _char_shingles, _embedding_split_components, _MAX_DUPLICATE_COMPARISONS, _MAX_SPLIT_SHINGLES,
    _NEAR_DUPLICATE_JACCARD,
)


def validate_capture_time_split(manifest: Mapping) -> None:
    """Check declared chronological splits; legacy hash manifests have no policy."""
    if "split_policy" not in manifest:
        return
    if manifest["split_policy"] not in ("capture_time_v1", "forward_available_v1"):
        raise ValueError("unsupported pipeline split policy")
    ranges = {split: [] for split in ("train", "dev", "test")}
    approvals = {split: [] for split in ranges}
    examples = manifest.get("examples")
    if not isinstance(examples, list) or not examples:
        raise ValueError("capture-time split requires examples")
    for row in examples:
        if not isinstance(row, Mapping) or row.get("split") not in ranges:
            raise ValueError("invalid capture-time split")
        stamp = row.get("capture_time")
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0:
            raise ValueError("invalid capture timestamp")
        ranges[row["split"]].append(stamp)
        if manifest["split_policy"] == "forward_available_v1":
            events = row.get("events")
            if (not isinstance(events, list) or not events or not isinstance(events[-1], Mapping)
                    or events[-1].get("stage") != "approved"):
                raise ValueError("forward split requires final approval timestamps")
            approved = events[-1].get("created_at")
            if (type(approved) not in (int, float) or not math.isfinite(approved) or approved < stamp):
                raise ValueError("invalid approval timestamp")
            approvals[row["split"]].append(approved)
    if (not all(ranges.values()) or max(ranges["train"]) >= min(ranges["dev"])
            or max(ranges["dev"]) >= min(ranges["test"])):
        raise ValueError("capture-time split has overlapping group boundaries")
    if manifest["split_policy"] == "forward_available_v1" and (
            max(approvals["train"]) >= min(ranges["dev"])
            or max(approvals["dev"]) >= min(ranges["test"])):
        raise ValueError("labels unavailable at forward split cutoff")


def require_forward_available(manifest: Mapping) -> None:
    """Require historical label availability for reviewed training data."""
    if manifest.get("split_policy") != "forward_available_v1":
        raise ValueError("reviewed training requires forward-available splits")
    validate_capture_time_split(manifest)


def validate_pipeline_manifest(manifest: Mapping, *, task_type: str) -> None:
    if task_type not in ("preprocessing", "embedding"):
        raise ValueError("unsupported pipeline manifest task")
    if (not isinstance(manifest, Mapping) or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1 or manifest.get("task_type") != task_type):
        raise ValueError("invalid pipeline manifest identity")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if manifest.get("sha256") != hashlib.sha256(raw).hexdigest():
        raise ValueError("pipeline manifest seal mismatch")
    validate_capture_time_split(manifest)
    examples = manifest.get("examples")
    if not isinstance(examples, list) or not examples:
        raise ValueError("pipeline manifest has no examples")
    ids, groups, exact = set(), {}, {}
    shingles, splits, buckets = [], [], {}
    total = comparisons = 0
    for example in examples:
        if not isinstance(example, Mapping) or example.get("split") not in ("train", "dev", "test"):
            raise ValueError("invalid pipeline split")
        split = example["split"]
        rid, group = example.get("record_id"), example.get("group_id")
        sample = example.get("sample")
        inputs = sample.get("input") if isinstance(sample, Mapping) else None
        source = inputs.get("source") if isinstance(inputs, Mapping) else None
        sources = _embedding_split_components(inputs) if task_type == "embedding" else [source]
        if any(type(value) is not str or not value.strip() for value in (rid, group, *sources)):
            raise ValueError("pipeline example needs record, group and source")
        if rid in ids:
            raise ValueError("duplicate pipeline record")
        ids.add(rid)
        if group in groups and groups[group] != split:
            raise ValueError("group leaks across pipeline splits")
        groups[group] = split
        for component in sources:
            if len(component) > _MAX_SPLIT_SHINGLES + 3:
                raise ValueError("pipeline split scan exceeds shingle limit")
            digest = hashlib.sha256(component.encode()).hexdigest()
            if digest in exact:
                if exact[digest] != split:
                    raise ValueError("source leaks across pipeline splits")
                continue
            exact[digest] = split
            current = _char_shingles(component)
            total += len(current)
            if total > _MAX_SPLIT_SHINGLES:
                raise ValueError("pipeline split scan exceeds shingle limit")
            candidates = set()
            for token in current:
                candidates.update(buckets.get(token, ()))
            for index in sorted(candidates):
                if splits[index] == split:
                    continue
                comparisons += 1
                if comparisons > _MAX_DUPLICATE_COMPARISONS:
                    raise ValueError("pipeline split scan exceeds comparison limit")
                other = shingles[index]
                union = len(current | other)
                if union and len(current & other) / union >= _NEAR_DUPLICATE_JACCARD:
                    raise ValueError("near-duplicate source leaks across pipeline splits")
            index = len(shingles)
            shingles.append(current)
            splits.append(split)
            for token in current:
                buckets.setdefault(token, []).append(index)
    if set(splits) != {"train", "dev", "test"}:
        raise ValueError("pipeline manifest requires train, dev and test splits")
