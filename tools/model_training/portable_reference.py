"""Portable synthetic-only CPU reference trainer for embedding triplet pipeline smoke.

This tiny bilinear ranker exercises manifest, split, recipe, receipt, and output
fingerprint contracts. It is not a Nomic implementation or runtime artifact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
from pathlib import Path
from typing import Any, Mapping


_SCHEMA = 1
_DIMENSIONS = 256
_RECIPE = {
    "algorithm": "hashed-char-word-bilinear-pairwise-logistic",
    "dimensions": _DIMENSIONS,
    "epochs": 80,
    "learning_rate": 0.08,
    "l2": 0.0001,
    "seed": 17,
}
_SPLITS = {"train", "dev", "test"}
_MAX_EXAMPLES = 64
_MAX_TEXT_CHARS = 512
_MAX_SPLIT_COMPARISONS = 250_000
_WORD = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _text_hash(value: str) -> str:
    return _sha256(" ".join(value.casefold().split()).encode("utf-8"))


def _features(value: str) -> dict[int, float]:
    text = " ".join(value.casefold().split())
    grams = [f"w:{word}" for word in _WORD.findall(text)]
    padded = f"  {text}  "
    grams.extend(f"c:{padded[index:index + 3]}" for index in range(max(0, len(padded) - 2)))
    counts: dict[int, float] = {}
    for gram in grams:
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "little") % _DIMENSIONS
        sign = 1.0 if digest[4] & 1 else -1.0
        counts[index] = counts.get(index, 0.0) + sign
    norm = math.sqrt(sum(value * value for value in counts.values())) or 1.0
    return {index: value / norm for index, value in counts.items() if value}


def _normal(value: str) -> str:
    return " ".join(value.casefold().split())


def _shingles(value: str) -> set[str]:
    normalized = _normal(value)
    if len(normalized) > 1_000_003:
        raise ValueError("synthetic manifest text exceeds bounded leakage scan")
    return {normalized[index:index + 4] for index in range(max(0, len(normalized) - 3))}


def _validate_manifest(manifest: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str]:
    if set(manifest) != {"schema_version", "dataset_kind", "task", "examples", "sha256"}:
        raise ValueError("manifest fields do not match portable synthetic schema")
    if manifest.get("schema_version") != _SCHEMA or manifest.get("dataset_kind") != "synthetic_fixture":
        raise ValueError("portable reference trainer accepts synthetic_fixture only")
    if manifest.get("task") != "embedding_triplet":
        raise ValueError("manifest task must be embedding_triplet")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    digest = manifest.get("sha256")
    if not isinstance(digest, str) or _sha256(_canonical(body)) != digest:
        raise ValueError("manifest sha256 does not match contents")
    examples = manifest.get("examples")
    if not isinstance(examples, list) or not examples:
        raise ValueError("manifest needs examples")
    if len(examples) > _MAX_EXAMPLES:
        raise ValueError("synthetic manifest exceeds portable reference row limit")

    ids: set[str] = set()
    group_split: dict[str, str] = {}
    split_rows: dict[str, list[dict[str, Any]]] = {name: [] for name in _SPLITS}
    texts: dict[str, list[tuple[str, set[str]]]] = {name: [] for name in _SPLITS}
    hashes: dict[str, set[str]] = {name: set() for name in _SPLITS}
    for row in examples:
        if not isinstance(row, dict) or set(row) != {
            "example_id", "group_id", "split", "query", "positive", "negative", "source_sha256"
        }:
            raise ValueError("triplet row fields do not match schema")
        example_id, group, split = row["example_id"], row["group_id"], row["split"]
        if (not isinstance(example_id, str) or not example_id or example_id in ids
                or not isinstance(group, str) or not group
                or not isinstance(split, str) or split not in _SPLITS):
            raise ValueError("triplet row has duplicate ID or invalid group/split")
        ids.add(example_id)
        prior = group_split.setdefault(group, split)
        if prior != split:
            raise ValueError("independent group crosses dataset splits")
        fields = [row[name] for name in ("query", "positive", "negative")]
        if any(not isinstance(text, str) or not text.strip() for text in fields):
            raise ValueError("triplet text fields must be non-empty strings")
        if any(len(text) > _MAX_TEXT_CHARS for text in fields):
            raise ValueError("triplet text exceeds portable reference bound")
        expected_hashes = [_text_hash(text) for text in fields]
        if row["source_sha256"] != expected_hashes:
            raise ValueError("source_sha256 does not match normalized triplet text")
        for text, source_hash in zip(fields, expected_hashes):
            hashes[split].add(source_hash)
            texts[split].append((_normal(text), _shingles(text)))
        split_rows[split].append({"query": fields[0], "positive": fields[1], "negative": fields[2]})

    if any(not split_rows[name] for name in _SPLITS) or len(split_rows["train"]) < 2:
        raise ValueError("train, dev, and test need rows; train needs at least two")
    split_order = ("train", "dev", "test")
    comparison_count = sum(
        len(texts[left]) * len(texts[right])
        for left_index, left in enumerate(split_order)
        for right in split_order[left_index + 1:]
    )
    if comparison_count > _MAX_SPLIT_COMPARISONS:
        raise ValueError("synthetic manifest exceeds bounded split comparison budget")
    for left_index, left_split in enumerate(split_order):
        for right_split in split_order[left_index + 1:]:
            if hashes[left_split] & hashes[right_split]:
                raise ValueError("source hash crosses dataset splits")
            for left_text, left_set in texts[left_split]:
                for right_text, right_set in texts[right_split]:
                    if left_text == right_text:
                        raise ValueError("exact text duplicate crosses dataset splits")
                    if left_set and right_set and len(left_set | right_set) <= 1_000_000:
                        if len(left_set & right_set) / len(left_set | right_set) >= 0.80:
                            raise ValueError("near-duplicate text crosses dataset splits")
    return split_rows, digest


def _score(query: Mapping[int, float], document: Mapping[int, float],
           weights: Mapping[str, float]) -> float:
    return sum(q_value * d_value * weights.get(f"{q_index}:{d_index}", 0.0)
               for q_index, q_value in query.items() for d_index, d_value in document.items())


def _fit(rows: list[dict[str, Any]]) -> dict[str, float]:
    weights: dict[str, float] = {}
    prepared = [(_features(row["query"]), _features(row["positive"]), _features(row["negative"]))
                for row in rows]
    order = list(range(len(prepared)))
    rng = random.Random(_RECIPE["seed"])
    for _epoch in range(_RECIPE["epochs"]):
        rng.shuffle(order)
        for index in order:
            query, positive, negative = prepared[index]
            margin = _score(query, positive, weights) - _score(query, negative, weights)
            gradient = 1.0 / (1.0 + math.exp(max(-40.0, min(40.0, margin))))
            for q_index, q_value in query.items():
                for d_index in set(positive) | set(negative):
                    key = f"{q_index}:{d_index}"
                    delta = positive.get(d_index, 0.0) - negative.get(d_index, 0.0)
                    old = weights.get(key, 0.0)
                    weights[key] = old + _RECIPE["learning_rate"] * (
                        gradient * q_value * delta - _RECIPE["l2"] * old
                    )
    return {key: round(value, 12) for key, value in sorted(weights.items()) if abs(value) > 1e-10}


def _evaluate(rows: list[dict[str, Any]], weights: Mapping[str, float]) -> dict[str, Any]:
    margins = []
    for row in rows:
        query = _features(row["query"])
        margin = _score(query, _features(row["positive"]), weights) - _score(
            query, _features(row["negative"]), weights
        )
        margins.append(margin)
    return {
        "count": len(margins),
        "positive_ranked_first": sum(value > 0 for value in margins),
        "pairwise_accuracy": sum(value > 0 for value in margins) / len(margins),
        "mean_margin": round(sum(margins) / len(margins), 12),
    }


def train_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    rows, manifest_sha = _validate_manifest(manifest)
    weights = _fit(rows["train"])
    model = {"format": "portable-reference-bilinear-v1", "dimensions": _DIMENSIONS,
             "weights": weights, "recipe": dict(_RECIPE)}
    output_sha = _sha256(_canonical(model))
    return {
        "schema_version": 1,
        "trainer": "portable_reference_embedding_smoke",
        "dataset_kind": "synthetic_fixture",
        "dataset_manifest_sha256": manifest_sha,
        "manifest": dict(manifest),
        "recipe": dict(_RECIPE),
        "recipe_sha256": _sha256(_canonical(_RECIPE)),
        "split_counts": {name: len(rows[name]) for name in ("train", "dev", "test")},
        "dev": _evaluate(rows["dev"], weights),
        "test": _evaluate(rows["test"], weights),
        "output_sha256": output_sha,
        "model_summary": {"format": model["format"], "dimensions": _DIMENSIONS,
                          "parameter_count": len(weights)},
        "qualification": "not_qualified",
        "runtime_eligible": False,
        "synthetic_only": True,
    }


def synthetic_manifest() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    fixtures = [
        ("train", "set-a", "gull flight signal", "bird wing flight data", "copper wire current"),
        ("train", "set-b", "forest owl call", "night bird forest sound", "engine piston pressure"),
        ("train", "set-c", "river trout habitat", "fish stream water ecology", "battery voltage charge"),
        ("train", "set-d", "garden bee pollen", "insect flower nectar", "steel bolt torque"),
        ("dev", "set-e", "hawk sky pattern", "raptor wing aerial flight", "ceramic tile glaze"),
        ("dev", "set-f", "salmon stream route", "fish river migration", "plastic gear rotation"),
        ("test", "set-g", "eagle cloud travel", "bird soaring air movement", "granite stone density"),
        ("test", "set-h", "moth meadow search", "insect flower field", "aluminum pipe diameter"),
    ]
    for index, (split, group, query, positive, negative) in enumerate(fixtures):
        texts = [query, positive, negative]
        rows.append({
            "example_id": f"synthetic-triplet-{index:02d}", "group_id": group, "split": split,
            "query": query, "positive": positive, "negative": negative,
            "source_sha256": [_text_hash(text) for text in texts],
        })
    body = {"schema_version": _SCHEMA, "dataset_kind": "synthetic_fixture",
            "task": "embedding_triplet", "examples": rows}
    return {**body, "sha256": _sha256(_canonical(body))}


def orchestrator_adapter(manifest: Mapping[str, Any]):
    """Build test-only callback bound to one exact synthetic manifest digest."""
    expected = manifest.get("sha256")

    def run(job: Mapping[str, Any]) -> Mapping[str, Any]:
        if job.get("manifest_sha256") != expected:
            raise ValueError("job manifest digest differs from bound synthetic fixture")
        recipe = job.get("recipe")
        if not isinstance(recipe, Mapping) or recipe.get("trainer") != "portable_reference_embedding_smoke":
            raise ValueError("job recipe does not select portable reference trainer")
        result = train_manifest(manifest)
        return {key: result[key] for key in (
            "trainer", "dataset_manifest_sha256", "output_sha256", "split_counts",
            "qualification", "runtime_eligible", "synthetic_only",
        )}
    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="run only the built-in synthetic fixture")
    parser.add_argument("--manifest", type=Path, help="exact synthetic fixture manifest JSON")
    parser.add_argument("--write-manifest", type=Path, help="write built-in exact manifest once")
    args = parser.parse_args(argv)
    if args.smoke and args.manifest:
        parser.error("--smoke and --manifest are mutually exclusive")
    if args.write_manifest:
        if args.write_manifest.exists():
            raise FileExistsError(args.write_manifest)
        args.write_manifest.parent.mkdir(parents=True, exist_ok=True)
        args.write_manifest.write_bytes(_canonical(synthetic_manifest()) + b"\n")
        return 0
    if args.manifest:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    else:
        manifest = synthetic_manifest()
    if not args.smoke and not args.manifest:
        parser.error("use --smoke or provide --manifest")
    print(json.dumps(train_manifest(manifest), ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
