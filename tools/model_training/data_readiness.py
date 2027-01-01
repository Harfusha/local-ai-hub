"""Read-only aggregate counts for planning local annotation work."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from local_ai_hub.model_pipeline import ModelPipelineStore


class _ReadOnlyPipeline(ModelPipelineStore):
    """Reuse the actual manifest builder with SQLite writes disabled."""
    def __init__(self, path: Path) -> None:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) or not path.is_file():
            raise ValueError("existing regular database required")
        self.path = path.resolve(strict=True)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA query_only=ON")
            yield db
        finally:
            db.close()


def manifest_preflight(database: Path, roles: tuple[str, ...]) -> dict:
    """Check actual split construction without writing manifests or exposing samples."""
    if not roles or len(roles) > 32 or len(set(roles)) != len(roles):
        raise ValueError("distinct bounded roles required")
    store = _ReadOnlyPipeline(database)
    results = {}
    reasons = {
        "no approved examples for task_type": "no_approved_examples",
        "at least three independent groups are required for train/dev/test": "too_few_groups",
        "too few independent groups for non-empty train/dev/test": "too_few_groups",
    }
    for role in roles:
        try:
            manifest = store.build_manifest(task_type=role)
        except ValueError as exc:
            results[role] = {"status": "not_buildable", "reason": reasons.get(str(exc), "validation_failed")}
            continue
        examples = manifest["examples"]
        splits = {}
        for split in ("train", "dev", "test"):
            selected = [row for row in examples if row["split"] == split]
            splits[split] = {"examples": len(selected), "declared_groups": len({row["group_id"] for row in selected})}
        results[role] = {"status": "buildable", "manifest_sha256": manifest["sha256"], "splits": splits}
    return {"roles": results, "qualification": "not_assessed",
            "note": "Declared groups may be merged by leakage checks. Buildable does not establish label quality."}


def readiness(database: Path, targets: dict[str, int] | None = None) -> dict:
    from local_ai_hub.pipeline_readiness import role_review_counts

    if targets is None:
        return {
            "roles": role_review_counts(database),
            "qualification": "not_assessed",
            "target_status": "not_configured",
            "group_count_note": "Role-bound review metadata only; label validation and split leakage checks still required.",
        }
    if not isinstance(targets, dict) or not targets or any(
        not isinstance(role, str) or not role or type(count) is not int or count < 1
        for role, count in targets.items()
    ):
        raise ValueError("targets must map task types to positive group counts")

    counts = role_review_counts(database, targets)
    for role, entry in counts.items():
        entry["target_groups"] = targets[role]
        entry["missing_groups"] = max(0, targets[role] - entry["approved_groups"])
    return {"roles": counts, "qualification": "not_assessed",
            "target_status": "configured",
            "group_count_note": "Role-bound review metadata only; label validation and split leakage checks still required."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--targets", type=Path, help="Optional JSON mapping task types to required group counts")
    parser.add_argument("--check-manifests", action="store_true",
                        help="Run read-only split and leakage preflight for requested roles")
    args = parser.parse_args()
    targets = json.loads(args.targets.read_text(encoding="utf-8")) if args.targets else None
    if args.targets is not None and not isinstance(targets, dict):
        parser.error("--targets must contain a JSON object mapping task types to positive group counts")
    result = readiness(args.database, targets)
    if args.check_manifests:
        from local_ai_hub.pipeline_readiness import TRAINING_ROLES

        result["manifest_preflight"] = manifest_preflight(args.database, tuple(targets) if targets else TRAINING_ROLES)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
