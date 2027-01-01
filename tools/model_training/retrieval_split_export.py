"""Build leakage-checked Nomic splits from frozen human-reviewed retrieval exports.

Each source export is scoped to one repository and contains only human-reviewed
labels. This adapter assigns whole repository groups to train, validation, or
holdout; it never creates or changes a relevance judgment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Sequence

from tools.model_training.train_nomic_v2_moe import validate_disjoint_partitions

SCHEMA = "nomic_reviewed_splits.v1"
SOURCE_SCHEMA = "retrieval-reviewed-train-v2"
GROUP_ID_SCHEME = "project-id-sha256-v1"
SPLITS = ("train", "validation", "holdout")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_frozen_reviewed_export(manifest_path: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load a retrieval export only when its adjacent manifest matches its bytes."""
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (manifest.get("schema") != SOURCE_SCHEMA or manifest.get("label_source") != "human_reviewed"
            or manifest.get("independent_evaluation_required") is not True
            or manifest.get("group_id_scheme") != GROUP_ID_SCHEME):
        raise ValueError(f"not a frozen human-reviewed retrieval export: {manifest_path.name}")
    export_path = manifest_path.with_name(manifest_path.name.removesuffix(".manifest.json") + ".jsonl")
    raw = export_path.read_bytes()
    if _sha256(raw) != manifest.get("content_sha256"):
        raise ValueError(f"retrieval export checksum mismatch: {export_path.name}")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    if len(rows) != manifest.get("rows") or not rows:
        raise ValueError(f"retrieval export row count mismatch or empty: {export_path.name}")
    return manifest, rows


def build_grouped_splits(exports: Sequence[tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]]], *,
                         seed: int = 0) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Assign complete project groups to disjoint splits deterministically."""
    if not exports:
        raise ValueError("at least three independent reviewed repository exports are required")
    groups: dict[str, list[dict[str, Any]]] = {}
    source_manifests: list[dict[str, Any]] = []
    for manifest, source_rows in exports:
        if (manifest.get("schema") != SOURCE_SCHEMA or manifest.get("label_source") != "human_reviewed"
                or manifest.get("independent_evaluation_required") is not True
                or manifest.get("group_id_scheme") != GROUP_ID_SCHEME):
            raise ValueError("only frozen human-reviewed retrieval exports are eligible")
        export_hash = manifest.get("content_sha256")
        if not isinstance(export_hash, str) or not _SHA256.fullmatch(export_hash):
            raise ValueError("reviewed export is missing its exact content checksum")
        if manifest.get("rows") != len(source_rows):
            raise ValueError("reviewed export row count does not match its manifest")
        project_ids = set()
        for raw in source_rows:
            row = dict(raw)
            project = row.get("project_id")
            if (not isinstance(project, str) or not _SHA256.fullmatch(project)
                    or row.get("group_id") != project or row.get("negative_group_id") != project
                    or row.get("group_id_scheme") != GROUP_ID_SCHEME):
                raise ValueError("reviewed triplet must bind both documents to its project group")
            if row.get("label_source") != "human_reviewed" or not row.get("label_reference"):
                raise ValueError("reviewed triplet is missing its human judgment reference")
            if row.get("split") != "train":
                raise ValueError("source retrieval exports must retain their train-only source contract")
            project_ids.add(project)
            groups.setdefault(project, []).append(row)
        if len(project_ids) != 1:
            raise ValueError("each frozen export must contain exactly one repository group")
        source_manifests.append({
            "content_sha256": manifest["content_sha256"],
            "rows": manifest["rows"],
            "project_id": next(iter(project_ids)),
            "group_id_scheme": GROUP_ID_SCHEME,
            "candidate_ids": manifest.get("candidate_ids", []),
            "document_identity_mode": manifest.get("document_identity_mode"),
        })
    if len(groups) < 3:
        raise ValueError("three independent repository groups are required for train/validation/holdout")
    ordered = sorted(groups, key=lambda group: hashlib.sha256(f"{seed}:{group}".encode()).hexdigest())
    assignment = {group: SPLITS[index % len(SPLITS)] for index, group in enumerate(ordered)}
    rows: list[dict[str, Any]] = []
    for group in ordered:
        for source in groups[group]:
            row = dict(source)
            row["split"] = assignment[group]
            rows.append(row)
    evidence = validate_disjoint_partitions(rows)
    counts = {split: sum(row["split"] == split for row in rows) for split in SPLITS}
    return rows, {
        "schema": SCHEMA,
        "seed": seed,
        "source_label": "human_reviewed",
        "group_id_scheme": GROUP_ID_SCHEME,
        "source_exports": sorted(source_manifests, key=lambda item: item["project_id"]),
        "project_counts": {split: sum(assignment[group] == split for group in groups) for split in SPLITS},
        "row_counts": counts,
        "leakage_validation": evidence,
    }


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            if path.read_bytes() == payload:
                temp.unlink()
                return
            raise FileExistsError(f"refusing to replace existing training artifact: {path}")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def export_reviewed_splits(manifest_paths: Sequence[str | Path], output: str | Path, *, seed: int = 0) -> dict[str, Any]:
    exports = [load_frozen_reviewed_export(path) for path in manifest_paths]
    rows, manifest = build_grouped_splits(exports, seed=seed)
    payload = ("".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                       for row in rows)).encode("utf-8")
    manifest["dataset_sha256"] = _sha256(payload)
    manifest["dataset_rows"] = len(rows)
    output = Path(output)
    manifest_path = output.with_suffix(output.suffix + ".manifest.json")
    manifest_payload = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    if output.exists() and output.read_bytes() != payload:
        raise FileExistsError(f"refusing to replace existing training artifact: {output}")
    if manifest_path.exists() and manifest_path.read_bytes() != manifest_payload:
        raise FileExistsError(f"refusing to replace existing training manifest: {manifest_path}")
    _atomic_write(output, payload)
    _atomic_write(manifest_path, manifest_payload)
    return {"dataset": str(output), "manifest": str(manifest_path), "dataset_sha256": manifest["dataset_sha256"],
            "row_counts": manifest["row_counts"], "project_counts": manifest["project_counts"]}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", action="append", required=True,
                        help="manifest from one human-reviewed retrieval export; repeat per repository")
    parser.add_argument("--output", required=True, help="new JSONL path outside the source exports")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    print(json.dumps(export_reviewed_splits(args.source_manifest, args.output, seed=args.seed), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
