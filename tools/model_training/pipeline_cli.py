"""Local operator controls for the shared model-training evidence store.

This CLI reviews one exact sample at a time. It does not infer labels, run a
teacher, train a model, qualify a candidate, or activate an artifact.
"""
from __future__ import annotations

import argparse
import hashlib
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
    from tools.model_training.train_decision_classical import orchestrator_adapter
    from local_ai_hub.training_orchestrator import TrainingOrchestrator
except ImportError:  # Running the module from a source checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from local_ai_hub.model_pipeline import ModelPipelineStore
    from local_ai_hub.decision_artifacts import activate_candidate, rollback_role
    from tools.model_training.train_decision_classical import orchestrator_adapter
    from local_ai_hub.training_orchestrator import TrainingOrchestrator


def _state_dir(raw: str) -> Path:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("--state-dir must be absolute")
    if candidate.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
        raise ValueError("state directory cannot be a symlink or junction")
    return candidate.resolve()


def _store(state_dir: Path, *, read_only: bool = False) -> ModelPipelineStore:
    directory = state_dir / "model_training"
    if directory.exists() and (directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction())):
        raise ValueError("model-training directory cannot be a symlink or junction")
    if read_only:
        from .data_readiness import _ReadOnlyPipeline

        return _ReadOnlyPipeline(directory / "pipeline.sqlite3")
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


def _read_state_json(state_dir: Path, raw: str) -> dict[str, Any]:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = state_dir / candidate
    target = Path(os.path.abspath(os.path.normpath(str(candidate))))
    try:
        parts = target.relative_to(state_dir).parts
    except ValueError as exc:
        raise ValueError("JSON input must stay under state_dir") from exc
    current = state_dir
    for part in parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise ValueError("JSON input cannot traverse a symlink or junction")
    if not target.is_file() or target.stat().st_size > 1_000_000:
        raise ValueError("JSON input must be an existing file no larger than 1000000 bytes")
    value = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON input must contain an object")
    return value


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
        "human_approved": True, "decision": "human_approved",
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


def _import_legacy_retrieval(state_dir: Path) -> dict[str, Any]:
    """Import the retained local triplet inbox as raw examples, never as labels."""
    source = state_dir / "retrieval_triplets.jsonl"
    if (source.is_symlink() or (hasattr(source, "is_junction") and source.is_junction())
            or not source.is_file()):
        raise ValueError("legacy retrieval source must be a regular local file")
    try:
        source.resolve(strict=True).relative_to(state_dir.resolve(strict=True))
        if source.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("legacy retrieval source exceeds the 16 MiB import limit")
        raw = source.read_bytes()
    except (OSError, ValueError) as exc:
        raise ValueError("legacy retrieval source is unavailable or outside state_dir") from exc
    source_sha256 = hashlib.sha256(raw).hexdigest()
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("legacy retrieval source must be UTF-8") from exc

    from local_ai_hub.training_capture import capture_payload_is_safe

    samples: list[dict[str, Any]] = []
    rejected = 0
    split_counts: dict[str, int] = {}
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            rejected += 1
            continue
        if (not isinstance(row, dict) or row.get("schema_version") != 2
                or row.get("split") not in {"train", "val", "test"}
                or any(not isinstance(row.get(key), str) or not row[key].strip()
                       for key in ("query", "positive", "negative"))):
            rejected += 1
            continue
        sample = {
            "task_types": ["embedding"],
            "input": {"query": row["query"], "positive": row["positive"], "negative": row["negative"]},
            "contract_version": "legacy-retrieval-triplet-v2",
            "group_id": "retrieval-query-" + hashlib.sha256(row["query"].encode("utf-8")).hexdigest()[:32],
            "provenance": {
                "source": "legacy-retrieval-triplets",
                "source_sha256": source_sha256,
                "source_schema_version": 2,
            },
            "quality": {"status": "unreviewed"},
        }
        if not capture_payload_is_safe(sample):
            rejected += 1
            continue
        samples.append(sample)
        split_counts[row["split"]] = split_counts.get(row["split"], 0) + 1

    store = _store(state_dir)
    inserted = duplicates = 0
    for sample in samples:
        result = store.record(sample, capture_authorized=True)
        if result["duplicate"]:
            duplicates += 1
        else:
            inserted += 1
    return {
        "source_sha256": source_sha256,
        "valid_rows": len(samples),
        "inserted": inserted,
        "duplicates": duplicates,
        "rejected": rejected,
        "legacy_split_counts": split_counts,
        "stage": "raw",
        "teacher_enqueued": False,
    }


def _run_decision_training(store: ModelPipelineStore, state_dir: Path, *, task_type: str,
                           job_id: str, seed: int, split_policy: str = "hash",
                           model_store_root: Path = Path("C:/AI/models")) -> dict[str, Any]:
    if not isinstance(job_id, str) or not job_id or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for char in job_id):
        raise ValueError("job_id must contain only letters, digits, dot, underscore, or hyphen")
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError("seed must be an integer from 0 through 2147483647")
    if not task_type or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for char in task_type):
        raise ValueError("task_type must contain only letters, digits, dot, underscore, or hyphen")
    manifest = store.build_manifest(task_type=task_type, split_policy=split_policy)
    manifest_sha = manifest["sha256"]
    model_dir = state_dir / "model_training"
    datasets = model_dir / "datasets"
    jobs = model_dir / "jobs"
    for path in (datasets, jobs):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("job output directory cannot be a symlink or junction")
        path.mkdir(parents=True, exist_ok=True)
    manifest_path = datasets / f"{task_type}-{manifest_sha}.json"
    expected_manifest = (json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    if manifest_path.exists():
        if manifest_path.is_symlink() or manifest_path.read_bytes() != expected_manifest:
            raise ValueError("existing content-addressed manifest does not match")
    else:
        store.write_manifest(manifest_path, manifest)
    job_dir = jobs / job_id
    if job_dir.is_symlink() or (hasattr(job_dir, "is_junction") and job_dir.is_junction()):
        raise ValueError("job output directory cannot be a symlink or junction")
    job_dir.mkdir(parents=True, exist_ok=True)
    recipe = {"trainer": "decision_classical", "kind": "decision_classical",
              "role": task_type, "seed": seed, "trainer_version": 1}
    artifact_path = model_store_root / "decision_ml" / "trained" / task_type / f"{manifest_sha}.json"
    report_path = job_dir / "training-report.json"
    if any(path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())
           for path in (artifact_path, report_path)):
        raise ValueError("job artifacts cannot be symlinks or junctions")
    run_decision = orchestrator_adapter(
        manifest,
        role=task_type,
        seed=seed,
        artifact_path=artifact_path,
        report_path=report_path,
        output_root=state_dir,
        model_store_root=model_store_root,
    )
    orchestrator = TrainingOrchestrator(store)
    orchestrator.register("decision_classical", run_decision)
    orchestrator.enqueue(job_id, recipe, manifest_sha)
    # This CLI only registers the bounded classical CPU trainer.
    admit_cpu_decision = lambda queued_recipe: (
        queued_recipe.get("trainer") == "decision_classical"
        and queued_recipe.get("kind") == "decision_classical"
    )
    return {"manifest_sha256": manifest_sha, **orchestrator.run(job_id, admit=admit_cpu_decision)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("summary")
    legacy_import = sub.add_parser("import-legacy-retrieval")
    legacy_import.add_argument("--confirm-local-import", action="store_true")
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
    feedback = sub.add_parser("feedback")
    feedback.add_argument("record_id")
    feedback.add_argument("--task", choices=("decision", "embedding", "preprocessing"), required=True)
    feedback.add_argument("--correction-json", required=True, help="local JSON object under state-dir")
    feedback.add_argument("--reason", required=True)
    feedback.add_argument("--confirm-record-id", required=True)
    reject = sub.add_parser("reject")
    reject.add_argument("record_id")
    reject.add_argument("--reason", required=True)
    retention = sub.add_parser("retention-plan", help="Preview age-based capture metadata without deleting")
    retention.add_argument("--as-of", type=int, required=True, help="fixed Unix timestamp in seconds")
    retention.add_argument("--min-age-seconds", type=int, required=True)
    retention.add_argument("--limit", type=int, default=1000)
    impact = sub.add_parser("record-impact", help="Inspect managed export references without deleting")
    impact.add_argument("record_id")
    delete = sub.add_parser("delete")
    delete.add_argument("record_id")
    delete.add_argument("--confirm-record-id", required=True)
    reset = sub.add_parser("reset-capture")
    reset.add_argument("--confirm-plan", help="exact fingerprint returned by a prior reset-capture preview")
    manifest = sub.add_parser("build-manifest")
    manifest.add_argument("--task-type", required=True)
    manifest.add_argument("--output")
    manifest.add_argument("--split-policy", choices=("hash", "capture_time_v1", "forward_available_v1"), default="hash")
    train = sub.add_parser("train-decision")
    train.add_argument("--task-type", required=True)
    train.add_argument("--job-id", required=True)
    train.add_argument("--seed", type=int, default=17)
    train.add_argument("--split-policy", choices=("hash", "capture_time_v1", "forward_available_v1"), default="forward_available_v1")
    backfill = sub.add_parser("teacher-backfill")
    backfill.add_argument("--task", choices=("decision", "embedding", "preprocessing"), required=True)
    backfill.add_argument("--limit", type=int, default=16)
    backfill.add_argument("--offset", type=int, default=0)
    backfill.add_argument("--strategy", choices=("oldest", "diverse"), default="oldest")
    backfill.add_argument("--confirm-plan")
    backfill.add_argument("--confirm-local-capture", action="store_true")
    enqueue = sub.add_parser("teacher-enqueue")
    enqueue.add_argument("record_id")
    enqueue.add_argument("--task", choices=("decision", "embedding", "preprocessing"), required=True)
    teacher_list = sub.add_parser("teacher-list")
    teacher_list.add_argument("--status", choices=("queued", "running", "paused", "verified", "abstained", "cancelled"))
    teacher_list.add_argument("--limit", type=int, default=100)
    teacher_list.add_argument("--offset", type=int, default=0)
    teacher_show = sub.add_parser("teacher-show")
    teacher_show.add_argument("queue_id")
    claim = sub.add_parser("teacher-claim")
    claim.add_argument("queue_id")
    claim.add_argument("--worker-id", required=True)
    claim.add_argument("--lease-seconds", type=int, default=300)
    submit = sub.add_parser("teacher-submit")
    submit.add_argument("queue_id")
    submit.add_argument("--worker-id", required=True)
    submit.add_argument("--expected-revision", type=int, required=True)
    submit.add_argument("--proposal-json", required=True)
    requeue = sub.add_parser("teacher-requeue")
    requeue.add_argument("queue_id")
    requeue.add_argument("--expected-revision", type=int, required=True)
    pause = sub.add_parser("teacher-pause")
    pause.add_argument("queue_id")
    pause.add_argument("--worker-id", required=True)
    pause.add_argument("--expected-revision", type=int, required=True)
    cancel = sub.add_parser("teacher-cancel")
    cancel.add_argument("queue_id")
    cancel.add_argument("--expected-revision", type=int, required=True)
    cancel.add_argument("--worker-id")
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
        if args.command == "import-legacy-retrieval":
            if not args.confirm_local_import:
                raise PermissionError("--confirm-local-import is required")
            result = _import_legacy_retrieval(state_dir)
        else:
            if args.command == "teacher-backfill" and args.confirm_plan is not None:
                if not args.confirm_local_capture:
                    raise PermissionError("explicit local capture authorization required")
                from .teacher_backfill import plan_teacher_backfill

                preview = plan_teacher_backfill(_store(state_dir, read_only=True), task=args.task,
                    limit=args.limit, offset=args.offset, strategy=args.strategy)
                if args.confirm_plan != preview["plan_sha256"]:
                    raise ValueError("teacher backfill plan changed or was not confirmed")
            read_only = (args.command in {"record-impact", "retention-plan"} or
                         (args.command == "teacher-backfill" and args.confirm_plan is None))
            store = _store(state_dir, read_only=read_only)
        if args.command == "import-legacy-retrieval":
            pass
        elif args.command == "summary":
            result = {"storage_status": "available", **store.summary()}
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
        elif args.command == "feedback":
            if args.confirm_record_id != args.record_id:
                raise ValueError("--confirm-record-id must exactly match record_id")
            result = store.record_feedback(
                args.record_id, args.task, _read_state_json(state_dir, args.correction_json),
                reviewer=_reviewer(), reason=args.reason, capture_authorized=True,
            )
            if result["stage"] == "raw":
                store.transition(result["record_id"], "normalized", {"normalizer": "local-feedback-v1"})
            if result["stage"] in ("raw", "normalized"):
                result["teacher"] = store.enqueue_teacher(result["record_id"], args.task, capture_authorized=True)
        elif args.command == "reject":
            result = _reject(store, args.record_id, args.reason)
        elif args.command == "retention-plan":
            from .record_retention import capture_retention_plan

            result = capture_retention_plan(store, as_of=args.as_of, min_age_seconds=args.min_age_seconds,
                                            limit=args.limit)
        elif args.command == "record-impact":
            from .record_retention import record_export_impact

            result = record_export_impact(store, args.record_id)
        elif args.command == "delete":
            if args.confirm_record_id != args.record_id:
                raise ValueError("--confirm-record-id must exactly match record_id")
            result = {"record_id": args.record_id,
                      "deleted": store.delete_record(args.record_id, deletion_authorized=True)}
        elif args.command == "reset-capture":
            if args.confirm_plan is None:
                result = {**store.capture_reset_plan(), "deleted": False,
                          "custom_exports_out_of_scope": True}
            else:
                result = store.reset_captured_data(args.confirm_plan, deletion_authorized=True)
        elif args.command == "build-manifest":
            value = store.build_manifest(task_type=args.task_type, split_policy=args.split_policy)
            target = _manifest_target(state_dir, args.output, args.task_type, value["sha256"])
            byte_digest = store.write_manifest(target, value)
            result = {"output": str(target), "manifest_sha256": value["sha256"],
                      "file_sha256": byte_digest, "examples": len(value["examples"])}
        elif args.command == "train-decision":
            result = _run_decision_training(store, state_dir, task_type=args.task_type,
                                            job_id=args.job_id, seed=args.seed,
                                            split_policy=args.split_policy)
        elif args.command == "teacher-backfill":
            from .teacher_backfill import enqueue_teacher_backfill, plan_teacher_backfill

            if args.confirm_plan is None:
                result = plan_teacher_backfill(store, task=args.task, limit=args.limit, offset=args.offset,
                                               strategy=args.strategy)
            else:
                result = enqueue_teacher_backfill(store, task=args.task, limit=args.limit, offset=args.offset,
                    confirm_plan=args.confirm_plan, capture_authorized=args.confirm_local_capture,
                    strategy=args.strategy)
        elif args.command == "teacher-enqueue":
            result = store.enqueue_teacher(args.record_id, args.task, capture_authorized=True)
        elif args.command == "teacher-list":
            result = {"jobs": store.list_teacher_queue(status=args.status,
                        limit=args.limit, offset=args.offset)}
        elif args.command == "teacher-show":
            result = store.get_teacher_job(args.queue_id, retrieval_authorized=True)
            if result is None:
                raise KeyError(args.queue_id)
        elif args.command == "teacher-claim":
            result = store.claim_teacher_job(args.queue_id, args.worker_id,
                                              lease_seconds=args.lease_seconds)
        elif args.command == "teacher-submit":
            proposal = _read_state_json(state_dir, args.proposal_json)
            result = store.submit_teacher_response(args.queue_id, args.worker_id,
                args.expected_revision, proposal)
        elif args.command == "teacher-requeue":
            result = {"queue_id": args.queue_id, "revision": store.requeue_teacher_job(
                args.queue_id, expected_revision=args.expected_revision)}
        elif args.command == "teacher-pause":
            result = {"queue_id": args.queue_id, "revision": store.pause_teacher_job(
                args.queue_id, args.worker_id, expected_revision=args.expected_revision)}
        elif args.command == "teacher-cancel":
            result = {"queue_id": args.queue_id, "revision": store.cancel_teacher_job(
                args.queue_id, expected_revision=args.expected_revision, worker_id=args.worker_id)}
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
