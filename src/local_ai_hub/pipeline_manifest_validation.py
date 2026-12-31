"""Verify sealed pipeline manifests and split isolation before training export."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from .model_pipeline import (
    _char_shingles, _MAX_DUPLICATE_COMPARISONS, _MAX_SPLIT_SHINGLES, _NEAR_DUPLICATE_JACCARD,
)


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
        if task_type == "embedding" and isinstance(inputs, Mapping):
            query, texts = inputs.get("query"), inputs.get("candidate_texts")
            if (not isinstance(query, str) or not query.strip() or not isinstance(texts, list)
                    or not 2 <= len(texts) <= 16
                    or any(not isinstance(text, str) or not text.strip() for text in texts)):
                raise ValueError("embedding example needs query and candidate texts")
            source = json.dumps([query, *texts], ensure_ascii=False, separators=(",", ":"))
        if any(type(value) is not str or not value.strip() for value in (rid, group, source)):
            raise ValueError("pipeline example needs record, group and source")
        if rid in ids:
            raise ValueError("duplicate pipeline record")
        ids.add(rid)
        digest = hashlib.sha256(source.encode()).hexdigest()
        for value, owners, kind in ((group, groups, "group"), (digest, exact, "source")):
            if value in owners and owners[value] != split:
                raise ValueError(f"{kind} leaks across pipeline splits")
            owners[value] = split
        current = _char_shingles(source)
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
