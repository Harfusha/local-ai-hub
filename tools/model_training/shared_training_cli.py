"""Local shared-training queue controls. GPU execution requires the host owner."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .export_nomic_q5 import MODEL_STORE
from .orchestrator_adapters import enqueue_nomic_contrastive
from .shared_training_service import SharedTrainingService, enqueue_shared_preprocessing


def _absolute(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("paths must be absolute")
    return path.resolve()


def _database(state_dir: Path) -> Path:
    directory = state_dir / "model_training"
    if directory.exists() and (directory.is_symlink() or
            (hasattr(directory, "is_junction") and directory.is_junction())):
        raise ValueError("model-training directory cannot be a symlink or junction")
    database = directory / "pipeline.sqlite3"
    if database.is_symlink():
        raise ValueError("pipeline database cannot be a symlink")
    return database


def _decision_spec(args):
    root, output = _absolute(args.output_root), _absolute(args.output_dir)
    if not root.is_relative_to(MODEL_STORE.resolve()) or output == root or not output.is_relative_to(root):
        raise ValueError("Decision output must be inside the canonical model store")
    manifest = json.loads(_absolute(args.manifest).read_bytes())
    limits = json.loads(_absolute(args.limits).read_bytes())
    if not isinstance(manifest, dict) or not isinstance(limits, dict):
        raise ValueError("Decision manifest and limits must be JSON objects")
    return {"manifest": manifest, "role": args.role, "limits": limits, "output_root": root,
            "output_dir": output, "seed": args.seed, "include_tfidf": args.include_tfidf,
            "include_stumps": args.include_stumps, "include_mlp": args.include_mlp, "include_hybrid": args.include_hybrid}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    nomic = commands.add_parser("enqueue-nomic")
    nomic.add_argument("job_id")
    nomic.add_argument("--manifest", required=True)
    nomic.add_argument("--dataset", required=True)
    nomic.add_argument("--approved", required=True)
    prep = commands.add_parser("enqueue-preprocessing")
    prep.add_argument("job_id")
    prep.add_argument("--target", choices=("qwen", "gemma"), required=True)
    prep.add_argument("--manifest", required=True)
    prep.add_argument("--approved", required=True)
    prep.add_argument("--resume-from")
    status = commands.add_parser("status")
    status.add_argument("job_id")
    cancel = commands.add_parser("cancel")
    cancel.add_argument("job_id")
    cancel.add_argument("--expected-revision", required=True, type=int)
    run = commands.add_parser("run-nomic-cpu")
    run.add_argument("job_id")
    run.add_argument("--allow-cpu-training", action="store_true")
    for command in ("enqueue-decision", "run-decision-cpu"):
        decision = commands.add_parser(command)
        decision.add_argument("job_id")
        for field in ("manifest", "limits", "role", "output-root", "output-dir"):
            decision.add_argument(f"--{field}", required=True)
        decision.add_argument("--seed", type=int, default=17)
        decision.add_argument("--teacher-quality", help="Pinned teacher quality evidence JSON for reviewed data")
        decision.add_argument("--include-tfidf", action="store_true")
        decision.add_argument("--include-stumps", action="store_true")
        decision.add_argument("--include-mlp", action="store_true")
        decision.add_argument("--include-hybrid", action="store_true")
        if command == "run-decision-cpu":
            decision.add_argument("--allow-cpu-training", action="store_true")
    args = parser.parse_args(argv)
    try:
        state = _absolute(args.state_dir)
        database = _database(state)
        if args.command in ("status", "cancel", "run-nomic-cpu", "run-decision-cpu") and not database.is_file():
            raise ValueError("pipeline database does not exist")
        # This CLI never grants GPU admission. A host-owned service must do so.
        spec = None
        quality = None
        if args.command in ("enqueue-decision", "run-decision-cpu"):
            if args.command == "run-decision-cpu" and not args.allow_cpu_training:
                raise ValueError("explicit CPU training permission required")
            spec = _decision_spec(args)
            if args.teacher_quality:
                quality = json.loads(_absolute(args.teacher_quality).read_bytes())
                if not isinstance(quality, dict):
                    raise ValueError("Decision teacher quality must be a JSON object")
        def admit(request):
            trainer = request.get("recipe", {}).get("trainer", "")
            return (request.get("phase") == "dispatch" and getattr(args, "allow_cpu_training", False)
                    and ((args.command == "run-nomic-cpu" and trainer == "embedding_nomic_contrastive")
                         or (args.command == "run-decision-cpu" and trainer.startswith("decision_selected:"))))
        service = SharedTrainingService(database, admit=admit,
            decision_selection_specs=(spec,) if spec is not None and args.command == "run-decision-cpu" else (),
            decision_teacher_quality={spec["role"]: quality} if quality is not None else None)
        if args.command == "enqueue-nomic":
            result = enqueue_nomic_contrastive(service.orchestrator, args.job_id,
                _absolute(args.manifest), dataset_path=_absolute(args.dataset),
                approved_manifest_path=_absolute(args.approved))
        elif args.command == "enqueue-decision":
            from .selected_decision_adapter import enqueue_selected_decision
            result = enqueue_selected_decision(service.orchestrator, args.job_id, **spec, teacher_quality=quality)
        elif args.command == "enqueue-preprocessing":
            result = enqueue_shared_preprocessing(service.orchestrator, args.job_id,
                target=args.target, manifest=_absolute(args.manifest), approved=_absolute(args.approved),
                resume_from=_absolute(args.resume_from) if args.resume_from else None)
        else:
            job = service.orchestrator.store.get_job(args.job_id)
            if job is None:
                raise ValueError("unknown job")
            if args.command == "cancel":
                if job["state"] not in ("queued", "paused", "failed"):
                    raise ValueError("only queued, paused or failed jobs can be cancelled here")
                revision = service.orchestrator.store.save_job(args.job_id, job["recipe"],
                    job["manifest_sha256"], "cancelled", job["checkpoint"], expected_revision=args.expected_revision)
                result = {"job_id": args.job_id, "state": "cancelled", "revision": revision}
            elif args.command == "run-decision-cpu":
                if not job["recipe"].get("trainer", "").startswith("decision_selected:"):
                    raise ValueError("selected Decision job required")
                outcome = service.run(args.job_id)
                result = {key: outcome[key] for key in ("job_id", "state", "revision") if key in outcome}
            elif args.command == "run-nomic-cpu":
                if not args.allow_cpu_training or job["recipe"].get("trainer") != "embedding_nomic_contrastive":
                    raise ValueError("explicit CPU permission and a Nomic job are required")
                outcome = service.run(args.job_id)
                result = {key: outcome[key] for key in ("job_id", "state", "revision") if key in outcome}
            else:
                result = {"job_id": args.job_id, "state": job["state"], "revision": job["revision"],
                          "trainer": job["recipe"].get("trainer"), "manifest_sha256": job["manifest_sha256"]}
        print(json.dumps(result, sort_keys=True))
        return 0
    except (ValueError, KeyError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
