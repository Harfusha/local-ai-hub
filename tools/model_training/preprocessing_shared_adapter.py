"""Fail-closed contracts for preprocessing jobs on the shared trainer.

The current QLoRA worker can make research adapters. It cannot export the
selected deployment quantizations or prove speculative-draft compatibility.
This module validates and records that boundary without loading model code.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping


TARGETS = {
    "qwen35_4b_q4_dflash2": {
        "model_family": "qwen3.5-4b",
        "deployment_quantization": "Q4_K_M",
        "draft_family": "DFlash2",
    },
    "gemma4_e2b_qat_q4": {
        "model_family": "gemma4-e2b",
        "deployment_quantization": "QAT-Q4_0",
        "draft_family": None,
    },
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def preprocessing_job_contract(
    run_manifest_path: str | Path,
    *,
    target: str,
    approved_manifest_path: str | Path,
) -> dict[str, Any]:
    """Return exact provenance and blockers for one proposed preprocessing job.

    No model, data row, or training dependency is loaded. A runnable contract
    requires the approved pipeline manifest and its digest to be bound into the
    run manifest, three disjoint splits, exact base revision, deployment export
    details, and verified sidecar/draft provenance.
    """
    if target not in TARGETS:
        raise ValueError(f"unsupported preprocessing target: {target}")
    run_path = Path(run_manifest_path).resolve(strict=True)
    approved_path = Path(approved_manifest_path).resolve(strict=True)
    run_digest, approved_digest = _sha256(run_path), _sha256(approved_path)
    try:
        run = json.loads(run_path.read_text(encoding="utf-8"))
        approved = json.loads(approved_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("run and approved manifests must be readable JSON") from exc
    if not isinstance(run, dict) or not isinstance(approved, dict):
        raise ValueError("run and approved manifests must be objects")

    spec = TARGETS[target]
    target_meta = run.get("preprocessing_target")
    if not isinstance(target_meta, dict):
        target_meta = {}
    training = run.get("training") if isinstance(run.get("training"), dict) else {}
    blockers: list[str] = []
    if run.get("task_type") != "preprocessing_sft":
        blockers.append("run manifest task_type must be preprocessing_sft")
    if approved.get("task_type") != "preprocessing":
        blockers.append("approved manifest must be the shared pipeline preprocessing manifest")
    if run.get("approved_manifest_sha256") != approved_digest:
        blockers.append("run manifest must pin the exact approved_manifest_sha256")
    examples = approved.get("examples")
    split_counts = {key: 0 for key in ("train", "dev", "test")}
    if isinstance(examples, list):
        for example in examples:
            if isinstance(example, dict) and example.get("split") in split_counts:
                split_counts[example["split"]] += 1
    if not isinstance(examples, list) or any(split_counts[key] < 1 for key in split_counts):
        blockers.append("approved manifest must contain non-empty grouped train/dev/test splits")
    if target_meta.get("model_family") != spec["model_family"]:
        blockers.append(f"preprocessing_target.model_family must equal {spec['model_family']}")
    revision = target_meta.get("base_model_revision")
    if not isinstance(revision, str) or len(revision) != 40 or any(ch not in "0123456789abcdef" for ch in revision):
        blockers.append("preprocessing target needs an exact pinned 40-character base_model_revision")
    if target_meta.get("deployment_quantization") != spec["deployment_quantization"]:
        blockers.append(f"deployment export must target {spec['deployment_quantization']}")
    sidecars = target_meta.get("sidecars")
    if not isinstance(sidecars, list) or not sidecars:
        blockers.append("exact tokenizer/config/projector sidecar identities and hashes are required")
    elif any(not isinstance(item, dict) or set(item) != {"name", "sha256"}
             or not isinstance(item.get("name"), str)
             or not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64
             or any(ch not in "0123456789abcdef" for ch in item["sha256"]) for item in sidecars):
        blockers.append("each sidecar needs exact name and lowercase SHA-256")
    if spec["draft_family"] is not None:
        draft = target_meta.get("draft")
        if not isinstance(draft, dict) or draft.get("family") != spec["draft_family"] or draft.get("compatibility") != "verified":
            blockers.append("DFlash2 draft identity and measured compatibility receipt are required")
    if training.get("quantization") != "4bit":
        blockers.append("current Transformers trainer only supports NF4 4-bit QLoRA")
    if training.get("device", "cuda") != "cuda":
        blockers.append("current QLoRA trainer requires CUDA; CPU fitting is not implemented")
    if not isinstance(training.get("seed"), int) or isinstance(training.get("seed"), bool):
        blockers.append("training.seed must be explicit")
    if not all(run.get(key) for key in ("train_file", "evaluation_file", "output_dir")):
        blockers.append("run manifest needs train_file, evaluation_file, and output_dir")
    blockers.append(
        "current trainer writes a research adapter; deployment Q4/QAT conversion is not implemented"
    )
    return {
        "schema_version": 1,
        "target": target,
        "task_type": "preprocessing_sft",
        "run_manifest_path": str(run_path),
        "run_manifest_sha256": run_digest,
        "approved_manifest_path": str(approved_path),
        "approved_manifest_sha256": approved_digest,
        "base_model": run.get("base_model"),
        "base_model_revision": revision,
        "training_seed": training.get("seed"),
        "approved_split_counts": split_counts,
        "training_quantization": training.get("quantization", "4bit"),
        "deployment_quantization": spec["deployment_quantization"],
        "sidecars": sidecars if isinstance(sidecars, list) else [],
        "draft": target_meta.get("draft"),
        "resource_admission_required": True,
        "model_resume_supported": training.get("epoch_checkpoints") is True,
        "runnable": not blockers,
        "blockers": blockers,
    }


def register_preprocessing_shared_adapter(
    orchestrator: Any,
    *,
    target: str,
    run_manifest_path: str | Path,
    approved_manifest_path: str | Path,
    train: Callable[..., Mapping[str, Any]] | None = None,
) -> str:
    """Register a pinned adapter; fail before trainer invocation if unsupported."""
    if target not in TARGETS:
        raise ValueError(f"unsupported preprocessing target: {target}")
    if train is None:
        from .train import train_from_manifest

        train = train_from_manifest
    contract = preprocessing_job_contract(
        run_manifest_path, target=target, approved_manifest_path=approved_manifest_path,
    )
    trainer_id = f"preprocessing_shared:{target}"

    def run(job: Mapping[str, Any]) -> Mapping[str, Any]:
        if job.get("manifest_sha256") != contract["run_manifest_sha256"]:
            raise ValueError("queued preprocessing run manifest identity changed")
        current = preprocessing_job_contract(
            contract["run_manifest_path"], target=target,
            approved_manifest_path=contract["approved_manifest_path"],
        )
        if current != contract:
            raise ValueError("preprocessing contract changed after enqueue")
        if not current["runnable"]:
            raise RuntimeError("preprocessing target is not runnable: " + "; ".join(current["blockers"]))
        receipt = train(current["run_manifest_path"], allow_model_download=False)
        if not isinstance(receipt, Mapping) or receipt.get("task_type") != "preprocessing_sft":
            raise ValueError("preprocessing trainer returned an invalid receipt")
        return {"contract": current, "training_receipt": dict(receipt)}

    orchestrator.register(trainer_id, run)
    return trainer_id


def enqueue_preprocessing_shared_job(
    orchestrator: Any,
    job_id: str,
    *,
    target: str,
    run_manifest_path: str | Path,
    approved_manifest_path: str | Path,
) -> dict[str, Any]:
    """Queue only a fully runnable, exact-manifest-bound preprocessing job."""
    contract = preprocessing_job_contract(
        run_manifest_path, target=target, approved_manifest_path=approved_manifest_path,
    )
    if not contract["runnable"]:
        raise RuntimeError("preprocessing target is not runnable: " + "; ".join(contract["blockers"]))
    recipe = {
        "trainer": f"preprocessing_shared:{target}",
        "task_type": "preprocessing_sft",
        "target": target,
        "run_manifest_path": contract["run_manifest_path"],
        "approved_manifest_path": contract["approved_manifest_path"],
        "run_manifest_sha256": contract["run_manifest_sha256"],
        "approved_manifest_sha256": contract["approved_manifest_sha256"],
        "base_model_revision": contract["base_model_revision"],
        "training_seed": contract["training_seed"],
        "training_quantization": contract["training_quantization"],
        "deployment_quantization": contract["deployment_quantization"],
        "sidecars": contract["sidecars"],
        "draft": contract["draft"],
    }
    return orchestrator.enqueue(job_id, recipe, contract["run_manifest_sha256"])


def run_preprocessing_shared_job(orchestrator: Any, job_id: str, *, admit: Callable[[Mapping[str, Any]], bool]) -> dict[str, Any]:
    """Run through shared durable state only after caller-provided admission."""
    if not callable(admit):
        raise ValueError("an explicit current resource admission callback is required")
    return orchestrator.run(job_id, admit=admit)
