"""Privacy-safe projection of durable training jobs. No model or file loading."""

from collections.abc import Mapping
import math
import re
from typing import Any

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_TARGETS = {"qwen35_4b_q4_dflash2": "qwen", "gemma4_e2b_qat_q4": "gemma"}
_TRAINERS = {
    "preprocessing_qwen_shared": "qwen",
    "preprocessing_gemma_qat": "gemma",
    "preprocessing_sft_qwen35": "qwen",
    "preprocessing_shared:qwen35_4b_q4_dflash2": "qwen",
    "preprocessing_shared:gemma4_e2b_qat_q4": "gemma",
}


def _digest(value: Any) -> str | None:
    return value if isinstance(value, str) and _SHA.fullmatch(value) else None


def _project_triplet_metrics(value: Any) -> dict[str, dict[str, int | float]]:
    """Expose bounded numeric Nomic holdout metrics, never receipt payloads."""
    if not isinstance(value, Mapping):
        return {}
    dimensions = sorted(
        (key for key, metrics in value.items()
         if isinstance(key, str) and re.fullmatch(r"[1-9][0-9]{0,4}", key)
         and isinstance(metrics, Mapping)),
        key=int,
    )[:16]
    result: dict[str, dict[str, int | float]] = {}
    for dimension in dimensions:
        metrics = value[dimension]
        accuracy, count = metrics.get("triplet_accuracy"), metrics.get("triplet_count")
        accuracy_valid = (
            type(accuracy) is int and accuracy in (0, 1)
            or type(accuracy) is float and math.isfinite(accuracy) and 0 <= accuracy <= 1
        )
        if not accuracy_valid or type(count) is not int or not 1 <= count <= 1_000_000_000:
            continue
        projected: dict[str, int | float] = {
            "triplet_accuracy": accuracy, "triplet_count": count,
        }
        margin = metrics.get("mean_positive_negative_margin")
        if (type(margin) is int and -2 <= margin <= 2
                or type(margin) is float and math.isfinite(margin) and -2 <= margin <= 2):
            projected["mean_positive_negative_margin"] = margin
        result[dimension] = projected
    return result


def training_role_artifact_status(job: Mapping[str, Any] | None) -> dict[str, Any]:
    """Project one stored job, never treating recorded metadata as verified files.

    Caller selects the job from the durable store. Unknown recipes are ignored.
    Runtime activation and qualification require separate authoritative evidence.
    """
    result = {"role": None, "artifact_status": "not_assessed",
              "qualification_status": "not_assessed", "benchmark_status": "not_assessed",
              "hardware_compatibility_status": "not_assessed", "activation_status": "not_assessed",
              "artifact_sha256": None, "qualification_id": None, "activated_revision": None,
              "benchmark_metrics": None}
    if not isinstance(job, Mapping) or not isinstance(job.get("recipe"), Mapping):
        return result
    recipe = job["recipe"]
    task = recipe.get("task_type")
    if task == "embedding_nomic_contrastive":
        role = "nomic"
    elif task == "preprocessing_sft":
        target = _TARGETS.get(recipe.get("target")) if isinstance(recipe.get("target"), str) else None
        trainer = _TRAINERS.get(recipe.get("trainer")) if isinstance(recipe.get("trainer"), str) else None
        if ("target" in recipe and target is None) or ("trainer" in recipe and trainer is None):
            return result
        if target and trainer and target != trainer:
            return result
        role = target or trainer
    elif recipe.get("kind") == "decision_selected" and isinstance(recipe.get("role"), str):
        role = "decision"
    else:
        role = None
    if role is None:
        return result
    result["role"] = role
    if job.get("state") != "complete" or not _digest(job.get("manifest_sha256")):
        return result
    checkpoint = job.get("checkpoint")
    if not isinstance(checkpoint, Mapping):
        return result
    if role == "decision":
        digest = _digest(checkpoint.get("artifact_sha256"))
        if digest and _digest(checkpoint.get("report_sha256")):
            result.update(artifact_status="receipt_recorded", artifact_sha256=digest)
        return result
    # The shared Gemma trainer returns its receipt directly as the checkpoint.
    receipt = checkpoint if role == "gemma" and checkpoint.get("schema") == "gemma_q4_0_qat_training.v1" else checkpoint.get("training_receipt")
    if not isinstance(receipt, Mapping) or receipt.get("task_type") != task:
        return result
    if role == "nomic":
        if receipt.get("run_manifest_sha256") != job["manifest_sha256"]:
            return result
        digest = _digest(receipt.get("model_tree_sha256"))
    else:
        digest = _digest(receipt.get("adapter_sha256"))
        if digest is None and isinstance(receipt.get("adapter_sha256"), Mapping):
            digest = _digest(receipt["adapter_sha256"].get("adapter_model.safetensors"))
    if digest:
        result.update(artifact_status="receipt_recorded", artifact_sha256=digest)
        if role == "nomic":
            baseline = _project_triplet_metrics(receipt.get("baseline_holdout"))
            candidate = _project_triplet_metrics(receipt.get("candidate_holdout"))
            if candidate:
                result["benchmark_status"] = "metrics_recorded"
                result["benchmark_metrics"] = {
                    "baseline_holdout": baseline,
                    "candidate_holdout": candidate,
                }
    return result
