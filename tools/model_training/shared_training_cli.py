"""Local shared-training queue controls. GPU execution requires the host owner."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

try:
    from local_ai_hub.model_pipeline import ModelPipelineStore
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from local_ai_hub.model_pipeline import ModelPipelineStore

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    nomic = commands.add_parser("enqueue-nomic")
    nomic.add_argument("job_id")
    nomic.add_argument("--manifest", required=True)
    nomic.add_argument("--dataset", required=True)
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
    args = parser.parse_args(argv)
    try:
        state = _absolute(args.state_dir)
        database = _database(state)
        if args.command in ("status", "cancel", "run-nomic-cpu") and not database.is_file():
            raise ValueError("pipeline database does not exist")
        # This CLI never grants GPU admission. A host-owned service must do so.
        service = SharedTrainingService(database, admit=lambda request:
            args.command == "run-nomic-cpu" and args.allow_cpu_training and
            request.get("phase") == "dispatch" and
            request.get("recipe", {}).get("trainer") == "embedding_nomic_contrastive")
        if args.command == "enqueue-nomic":
            result = enqueue_nomic_contrastive(service.orchestrator, args.job_id,
                _absolute(args.manifest), dataset_path=_absolute(args.dataset))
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
