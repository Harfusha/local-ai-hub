"""Read-only aggregate counts for planning local annotation work."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from local_ai_hub.model_pipeline import ModelPipelineStore


MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT = 3


def _add_split_group_floor(counts: dict) -> dict:
    for entry in counts.values():
        entry["minimum_groups_for_split"] = MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT
        entry["missing_approved_groups_for_split"] = max(
            0, MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT - entry["approved_groups"]
        )
    return counts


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
    from local_ai_hub.pipeline_readiness import role_review_counts

    inventory = role_review_counts(database, roles)
    results = {}
    reasons = {
        "no approved examples for task_type": "no_approved_examples",
        "at least three independent groups are required for train/dev/test": "too_few_groups",
        "too few independent groups for non-empty train/dev/test": "too_few_groups",
        "labels unavailable at forward split cutoff": "labels_unavailable_at_cutoff",
        "capture-time split has overlapping group boundaries": "overlapping_capture_groups",
    }
    for role in roles:
        try:
            manifest = store.build_manifest(task_type=role, split_policy="forward_available_v1")
        except ValueError as exc:
            approved_groups = inventory[role]["approved_groups"]
            results[role] = {
                "status": "not_buildable", "reason": reasons.get(str(exc), "validation_failed"),
                "approved_groups": approved_groups,
                "minimum_groups_for_split": MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT,
                "missing_approved_groups_for_split": max(
                    0, MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT - approved_groups
                ),
            }
            continue
        examples = manifest["examples"]
        splits = {}
        for split in ("train", "dev", "test"):
            selected = [row for row in examples if row["split"] == split]
            splits[split] = {"examples": len(selected), "declared_groups": len({row["group_id"] for row in selected})}
        results[role] = {
            "status": "buildable", "manifest_sha256": manifest["sha256"],
            "approved_groups": inventory[role]["approved_groups"],
            "minimum_groups_for_split": MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT,
            "missing_approved_groups_for_split": 0, "splits": splits,
        }
    return {"roles": results, "split_policy": "forward_available_v1", "qualification": "not_assessed",
            "note": "Three approved independent groups are only the manifest split floor. Leakage merges, label coverage, teacher quality and locked-test size may require more; buildable does not qualify a model."}


def decision_preflight(database: Path, role: str) -> dict:
    """Check the actual role trainer contract and report only closed-label counts."""
    from local_ai_hub.laya_decisions import allowed_decision_options
    if __package__:
        from .train_decision_classical import _validated_rows
    else:
        from train_decision_classical import _validated_rows

    legal = allowed_decision_options(role)
    from local_ai_hub.pipeline_readiness import role_review_counts

    inventory = role_review_counts(database, (role,))[role]
    group_floor = {
        "approved_groups": inventory["approved_groups"],
        "minimum_groups_for_split": MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT,
        "missing_approved_groups_for_split": max(
            0, MINIMUM_INDEPENDENT_GROUPS_FOR_SPLIT - inventory["approved_groups"]
        ),
        "allowed_labels": sorted(legal),
        "abstention_supported": True,
    }
    store = _ReadOnlyPipeline(database)
    try:
        manifest = store.build_manifest(task_type=role, split_policy="forward_available_v1")
        rows, _, digest = _validated_rows(manifest, role)
        if any(set(row["legal_options"]) - legal for row in rows):
            return {"status": "not_trainable", "reason": "unknown_role_options"}
    except ValueError as exc:
        reasons = {
            "no approved examples for task_type": "no_approved_examples",
            "at least three independent groups are required for train/dev/test": "too_few_groups",
            "too few independent groups for non-empty train/dev/test": "too_few_groups",
            "train split needs at least two observed labels": "insufficient_training_classes",
        }
        return {"status": "not_trainable", "reason": reasons.get(str(exc), "validation_failed"), **group_floor}
    splits = {}
    for split in ("train", "dev", "test"):
        selected = [row for row in rows if row["split"] == split]
        counts = {label: sum(row["label"] == label for row in selected) for label in sorted(legal)}
        splits[split] = {
            "examples": len(selected),
            "groups": len({row["group_id"] for row in selected}),
            "labels": counts,
            "abstentions": sum(row["label"] is None for row in selected),
        }
    return {"status": "trainable", "manifest_sha256": digest, "split_policy": "forward_available_v1",
            "splits": splits, "qualification": "not_assessed", **group_floor}


def readiness(database: Path, targets: dict[str, int] | None = None) -> dict:
    from local_ai_hub.pipeline_readiness import role_review_counts

    if targets is None:
        return {
            "roles": _add_split_group_floor(role_review_counts(database)),
            "qualification": "not_assessed",
            "target_status": "not_configured",
            "group_count_note": "Role-bound review metadata only; label validation and split leakage checks still required.",
        }
    if not isinstance(targets, dict) or not targets or any(
        not isinstance(role, str) or not role or type(count) is not int or count < 1
        for role, count in targets.items()
    ):
        raise ValueError("targets must map task types to positive group counts")

    counts = _add_split_group_floor(role_review_counts(database, targets))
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
    parser.add_argument("--teacher-backlog", action="store_true", help="Count eligible unqueued captures by role")
    parser.add_argument("--check-manifests", action="store_true",
                        help="Run read-only split and leakage preflight for requested roles")
    parser.add_argument("--decision-role", action="append", default=[],
                        help="Check a specific Decision role against its trainer contract; repeatable")
    args = parser.parse_args()
    from local_ai_hub.laya_decisions import DecisionCategory
    roles = args.decision_role
    if len(roles) != len(set(roles)) or any(role not in {item.value for item in DecisionCategory} for role in roles):
        parser.error("--decision-role requires distinct known Decision categories")
    targets = json.loads(args.targets.read_text(encoding="utf-8")) if args.targets else None
    if args.targets is not None and not isinstance(targets, dict):
        parser.error("--targets must contain a JSON object mapping task types to positive group counts")
    result = readiness(args.database, targets)
    if args.teacher_backlog:
        if __package__:
            from .teacher_backfill import teacher_backlog_counts
        else:
            from teacher_backfill import teacher_backlog_counts

        result["teacher_backlog"] = teacher_backlog_counts(_ReadOnlyPipeline(args.database))
    if args.check_manifests:
        from local_ai_hub.pipeline_readiness import TRAINING_ROLES

        result["manifest_preflight"] = manifest_preflight(args.database, tuple(targets) if targets else TRAINING_ROLES)
    if roles:
        result["decision_preflight"] = {role: decision_preflight(args.database, role) for role in roles}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
