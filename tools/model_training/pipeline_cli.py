"""Local operator controls for the shared model-training evidence store.

This CLI reviews one exact sample at a time. It does not infer labels, run a
teacher, train a model, qualify a candidate, or activate an artifact.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Sequence

try:
    from local_ai_hub.model_pipeline import ModelPipelineStore
    from local_ai_hub.decision_artifacts import activate_candidate, rollback_role
except ImportError:  # Running the module from a source checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from local_ai_hub.model_pipeline import ModelPipelineStore
    from local_ai_hub.decision_artifacts import activate_candidate, rollback_role


def _state_dir(raw: str) -> Path:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("--state-dir must be absolute")
    if candidate.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
        raise ValueError("state directory cannot be a symlink or junction")
    return candidate.resolve()


def _store(state_dir: Path) -> ModelPipelineStore:
    directory = state_dir / "model_training"
    if directory.exists() and (directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction())):
        raise ValueError("model-training directory cannot be a symlink or junction")
    return ModelPipelineStore(directory / "pipeline.sqlite3")


def _manifest_target(state_dir: Path, raw: str | None, task_type: str, digest: str) -> Path:
    target = (state_dir / "model_training" / "datasets" / f"{task_type}-{digest}.json"
              if raw is None else Path(raw).expanduser())
    if not target.is_absolute():
        target = state_dir / target
    # Check lexical containment before resolving. Resolving first could hide a
    # symlink that points back inside state_dir and make its traversal invisible.
    target = Path(os.path.abspath(os.path.normpath(str(target))))
    try:
        parts = target.relative_to(state_dir).parts
    except ValueError as exc:
        raise ValueError("manifest output must stay under state_dir") from exc
    current = state_dir
    for part in parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise ValueError("manifest output path cannot traverse a symlink or junction")
    resolved = target.resolve(strict=False)
    try:
        resolved.relative_to(state_dir)
    except ValueError as exc:
        raise ValueError("manifest output must stay under state_dir") from exc
    return resolved


def _reviewer() -> str:
    value = getpass.getuser()
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("operating-system user identity is unavailable")
    return value.strip()


def _approve(store: ModelPipelineStore, record_id: str, label: str, reason: str) -> dict[str, Any]:
    record = store.get_record(record_id, retrieval_authorized=True)
    if record is None:
        raise KeyError(record_id)
    sample = record["sample"]
    options = sample.get("allowed_options") if isinstance(sample, dict) else None
    if not isinstance(options, list) or not options or any(not isinstance(item, str) for item in options):
        raise ValueError("sample has no reviewable allowed_options")
    if not isinstance(label, str) or label not in options:
        raise ValueError("label must match one supplied allowed_option")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("approval reason is required")
    if record["stage"] not in {"raw", "normalized", "candidate"}:
        raise ValueError("only an unreviewed record can be approved")
    if record["stage"] == "raw":
        store.transition(record_id, "normalized", {"normalizer": "operator-review-v1"})
    if record["stage"] in {"raw", "normalized"}:
        store.transition(record_id, "candidate", {"selection": "explicit-local-review"})
    store.transition(record_id, "approved", {
        "reviewer": _reviewer(), "reason": reason.strip(), "label": label,
    })
    updated = store.get_record(record_id, retrieval_authorized=True)
    if updated is None:
        raise RuntimeError("approved record disappeared")
    return {"record_id": record_id, "stage": updated["stage"], "label": label}


def _reject(store: ModelPipelineStore, record_id: str, reason: str) -> dict[str, Any]:
    record = store.get_record(record_id, retrieval_authorized=True)
    if record is None:
        raise KeyError(record_id)
    if record["stage"] not in {"raw", "normalized", "candidate"}:
        raise ValueError("only an unreviewed record can be rejected")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("rejection reason is required")
    store.transition(record_id, "rejected", {"reviewer": _reviewer(), "reason": reason.strip()})
    return {"record_id": record_id, "stage": "rejected"}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("summary")
    listing = sub.add_parser("list")
    listing.add_argument("--stage", choices=("raw", "normalized", "candidate", "approved", "rejected"))
    listing.add_argument("--task-type")
    listing.add_argument("--limit", type=int, default=100)
    listing.add_argument("--offset", type=int, default=0)
    show = sub.add_parser("show")
    show.add_argument("record_id")
    approve = sub.add_parser("approve")
    approve.add_argument("record_id")
    approve.add_argument("--label", required=True)
    approve.add_argument("--reason", required=True)
    reject = sub.add_parser("reject")
    reject.add_argument("record_id")
    reject.add_argument("--reason", required=True)
    delete = sub.add_parser("delete")
    delete.add_argument("record_id")
    delete.add_argument("--confirm-record-id", required=True)
    manifest = sub.add_parser("build-manifest")
    manifest.add_argument("--task-type", required=True)
    manifest.add_argument("--output")
    activate = sub.add_parser("activate")
    activate.add_argument("--role", required=True)
    activate.add_argument("--artifact", required=True)
    activate.add_argument("--qualification", required=True)
    activate.add_argument("--contract-version", required=True)
    activate.add_argument("--expected-revision", type=int, required=True)
    activate.add_argument("--reason", required=True)
    activate.add_argument("--confirm-role", required=True)
    rollback = sub.add_parser("rollback")
    rollback.add_argument("--role", required=True)
    rollback.add_argument("--target-revision", type=int, required=True)
    rollback.add_argument("--expected-revision", type=int, required=True)
    rollback.add_argument("--reason", required=True)
    rollback.add_argument("--confirm-role", required=True)
    args = parser.parse_args(argv)

    try:
        state_dir = _state_dir(args.state_dir)
        store = _store(state_dir)
        if args.command == "summary":
            result: Any = {"storage_status": "available", **store.summary()}
        elif args.command == "list":
            result = {"records": store.list_records(
                retrieval_authorized=True, stage=args.stage, task_type=args.task_type,
                limit=args.limit, offset=args.offset,
            )}
        elif args.command == "show":
            result = store.get_record(args.record_id, retrieval_authorized=True)
            if result is None:
                raise KeyError(args.record_id)
        elif args.command == "approve":
            result = _approve(store, args.record_id, args.label, args.reason)
        elif args.command == "reject":
            result = _reject(store, args.record_id, args.reason)
        elif args.command == "delete":
            if args.confirm_record_id != args.record_id:
                raise ValueError("--confirm-record-id must exactly match record_id")
            result = {"record_id": args.record_id,
                      "deleted": store.delete_record(args.record_id, deletion_authorized=True)}
        elif args.command == "build-manifest":
            value = store.build_manifest(task_type=args.task_type)
            target = _manifest_target(state_dir, args.output, args.task_type, value["sha256"])
            byte_digest = store.write_manifest(target, value)
            result = {"output": str(target), "manifest_sha256": value["sha256"],
                      "file_sha256": byte_digest, "examples": len(value["examples"])}
        elif args.command == "activate":
            if args.confirm_role != args.role:
                raise ValueError("--confirm-role must exactly match role")
            result = activate_candidate(
                state_dir, role=args.role, artifact_path=args.artifact,
                qualification_path=args.qualification, contract_version=args.contract_version,
                operator_reason=args.reason, operator_approved=True,
                expected_revision=args.expected_revision,
            )
        elif args.command == "rollback":
            if args.confirm_role != args.role:
                raise ValueError("--confirm-role must exactly match role")
            result = rollback_role(
                state_dir, role=args.role, target_revision=args.target_revision,
                expected_revision=args.expected_revision, operator_reason=args.reason,
            )
        else:  # pragma: no cover - argparse enforces command choices.
            raise ValueError("unsupported command")
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))
        return 0
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError) as exc:
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False,
                         sort_keys=True, allow_nan=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
