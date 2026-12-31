"""Task-specific adapters for the shared durable training job orchestrator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from local_ai_hub.training_orchestrator import TrainingOrchestrator


TrainManifest = Callable[..., Mapping[str, Any]]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def register_preprocessing_sft_trainer(
    orchestrator: TrainingOrchestrator,
    *,
    train: TrainManifest | None = None,
) -> None:
    """Register Qwen SFT worker; require exact manifest identity and no pulls."""
    if train is None:
        from .train import train_from_manifest

        train = train_from_manifest

    def run(job: Mapping[str, Any]) -> Mapping[str, Any]:
        recipe = job.get("recipe")
        if not isinstance(recipe, Mapping) or recipe.get("task_type") != "preprocessing_sft":
            raise ValueError("job recipe must declare preprocessing_sft")
        manifest_value = recipe.get("run_manifest_path")
        expected = job.get("manifest_sha256")
        if not isinstance(manifest_value, str) or not manifest_value.strip():
            raise ValueError("job recipe needs an exact run_manifest_path")
        manifest_path = Path(manifest_value).resolve()
        if not manifest_path.is_file() or not isinstance(expected, str) or _sha256(manifest_path) != expected:
            raise ValueError("training run manifest identity does not match queued job")
        try:
            run_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read preprocessing SFT run manifest: {exc}") from exc
        if not isinstance(run_manifest, dict) or run_manifest.get("task_type") != "preprocessing_sft":
            raise ValueError("run manifest must target preprocessing_sft")
        if run_manifest.get("backend", "transformers_lora") != "transformers_lora":
            raise ValueError("preprocessing SFT requires the transformers_lora backend")
        receipt = train(manifest_path, allow_model_download=False)
        if not isinstance(receipt, Mapping) or receipt.get("task_type") != "preprocessing_sft":
            raise ValueError("trainer did not return a preprocessing_sft receipt")
        return {
            "run_manifest_path": str(manifest_path),
            "run_manifest_sha256": expected,
            "training_receipt": dict(receipt),
        }

    orchestrator.register("preprocessing_sft_qwen35", run)


def enqueue_preprocessing_sft(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    run_manifest_path: str | Path,
    *,
    recipe: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pin exact run-manifest bytes before enqueue; never author data labels."""
    manifest_path = Path(run_manifest_path).resolve()
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)
    config = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or config.get("task_type") != "preprocessing_sft":
        raise ValueError("run manifest must target preprocessing_sft")
    job_recipe = dict(recipe or {})
    if job_recipe.get("trainer", "preprocessing_sft_qwen35") != "preprocessing_sft_qwen35":
        raise ValueError("preprocessing SFT jobs require preprocessing_sft_qwen35 trainer")
    job_recipe.update({
        "trainer": "preprocessing_sft_qwen35",
        "task_type": "preprocessing_sft",
        "run_manifest_path": str(manifest_path),
    })
    return orchestrator.enqueue(job_id, job_recipe, _sha256(manifest_path))


def run_preprocessing_sft(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    *,
    admit: Callable[[Mapping[str, Any]], bool],
) -> dict[str, Any]:
    """Run only after caller supplies current hardware/resource admission."""
    if not callable(admit):
        raise ValueError("an explicit resource admission callback is required")
    return orchestrator.run(job_id, admit=admit)
