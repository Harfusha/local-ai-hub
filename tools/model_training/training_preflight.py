"""Read-only input checks for shared training jobs. Never dispatches a trainer."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_MAX_MANIFEST = 64 * 1024 * 1024


def _pinned_manifest(path: Path, expected: str) -> dict:
    if not isinstance(expected, str) or not _SHA.fullmatch(expected):
        raise ValueError("exact manifest file SHA-256 required")
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("absolute regular manifest required")
    with path.open("rb") as stream:
        raw = stream.read(_MAX_MANIFEST + 1)
    if len(raw) > _MAX_MANIFEST or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("manifest file identity mismatch")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("manifest must be an object")
    return value


def preflight(target: str, manifest: Path, expected_sha256: str, *, approved: Path | None = None,
              dataset: Path | None = None, role: str | None = None,
              model_store: Path | None = None) -> dict:
    """Validate existing inputs only. No queue, training, model load or activation."""
    manifest = Path(manifest)
    if any(not Path(path).is_absolute() for path in (approved, dataset) if path is not None):
        raise ValueError("input paths must be absolute")
    run = _pinned_manifest(manifest, expected_sha256)
    if target == "decision":
        if not role or approved is not None or dataset is not None:
            raise ValueError("Decision requires only a role and approved manifest")
        from .train_decision_classical import _validated_rows
        rows, _, identity = _validated_rows(run, role)
        counts = {split: sum(row["split"] == split for row in rows) for split in ("train", "dev", "test")}
    elif target == "nomic":
        if approved is None or dataset is None or role is not None:
            raise ValueError("Nomic requires approved manifest and dataset")
        from .orchestrator_adapters import _load_nomic_manifest, _validate_nomic_dataset
        from .pipeline_nomic_export import validate_nomic_training_approval
        _, sealed, file_sha = _load_nomic_manifest(manifest)
        if file_sha != expected_sha256:
            raise ValueError("Nomic manifest changed")
        _validate_nomic_dataset(dataset, sealed)
        validate_nomic_training_approval(sealed, approved)
        identity = sealed["manifest_sha256"]
        counts = dict(sealed["dataset_validation"]["counts"])
    elif target in ("qwen", "gemma"):
        if approved is None or dataset is not None or role is not None:
            raise ValueError("preprocessing requires an approved manifest")
        from .shared_training_service import _preprocessing_inputs, validate_qwen_shared_job, validate_gemma_shared_job
        from .export_nomic_q5 import MODEL_STORE
        store = MODEL_STORE if model_store is None else model_store
        validator = validate_qwen_shared_job if target == "qwen" else validate_gemma_shared_job
        pins = validator(manifest, approved, model_store=store)
        if pins["manifest"] != expected_sha256:
            raise ValueError("preprocessing manifest changed")
        bound, identity = _preprocessing_inputs(manifest, approved, target)
        counts = {split: len(rows) for split, rows in bound["rows"].items()}
    else:
        raise ValueError("unknown training target")
    _pinned_manifest(manifest, expected_sha256)
    return {"schema": "local-ai-hub-training-preflight-v1", "target": target,
            "manifest_file_sha256": expected_sha256, "identity_sha256": identity,
            "split_counts": counts, "inputs": "validated", "training": "not_started",
            "qualification": "not_assessed", "activation": "not_performed"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("decision", "nomic", "qwen", "gemma"))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--approved", type=Path)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--role")
    args = parser.parse_args(argv)
    try:
        result = preflight(args.target, args.manifest, args.manifest_sha256, approved=args.approved,
                           dataset=args.dataset, role=args.role)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"inputs": "rejected", "error_type": type(exc).__name__}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
