"""Run approved preprocessing SFT as an unqualified local research adapter."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
from .artifact_identity import artifact_sha256_map
from .epoch_checkpoint import base_snapshot_digest
from .manifest import load_run_manifest, validate_dataset_pair
from .pipeline_export import export_preprocessing_sft_rows
from .preprocessing_shared_adapter import TARGETS

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_REVISION = re.compile(r"[0-9a-f]{40}\Z")
MODEL_STORE = Path("C:/AI/models")


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inside(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()) or resolved == root.resolve():
        raise ValueError("model path must be inside the canonical model store")
    return resolved


def preprocessing_research_contract(run_manifest_path, approved_manifest_path, *, target,
                                    model_store=MODEL_STORE) -> dict[str, Any]:
    """Verify exact exported splits without loading a model or starting training."""
    if target != "qwen35_4b_q4_dflash2":
        raise ValueError("this research adapter supports Qwen QLoRA only; use the Gemma QAT adapter")
    run_path = Path(run_manifest_path).resolve(strict=True)
    approved_path = Path(approved_manifest_path).resolve(strict=True)
    run_sha, approved_sha = _sha(run_path), _sha(approved_path)
    config = load_run_manifest(run_path)
    approved = json.loads(approved_path.read_text(encoding="utf-8"))
    validate_pipeline_manifest(approved, task_type="preprocessing")
    data_class = config.get("data_class")
    if data_class not in ("synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("explicit preprocessing data class required")
    if data_class == "operator-reviewed-local":
        for row in approved["examples"]:
            provenance = row["sample"].get("provenance", {})
            source = provenance.get("source", "")
            if (provenance.get("synthetic") is True or provenance.get("evidence_class") == "synthetic-fixture"
                    or isinstance(source, str) and source.casefold().startswith("synthetic")):
                raise ValueError("synthetic data cannot be operator-reviewed")
    meta = config.get("preprocessing_target", {})
    training = config.get("training", {})
    spec = TARGETS[target]
    if (config.get("backend") != "transformers_lora" or config.get("task_type") != "preprocessing_sft"
            or config.get("approved_manifest_sha256") != approved_sha or not isinstance(meta, dict)
            or meta.get("model_family") != spec["model_family"]
            or meta.get("deployment_quantization") != spec["deployment_quantization"]):
        raise ValueError("preprocessing target or approved manifest mismatch")
    revision, tree = meta.get("base_model_revision"), meta.get("base_tree_sha256")
    if (not isinstance(revision, str) or not _REVISION.fullmatch(revision)
            or config.get("revision") != revision or not isinstance(tree, str) or not _SHA.fullmatch(tree)):
        raise ValueError("exact base revision and snapshot digest required")
    if (not isinstance(training, dict) or training.get("device") != "cuda"
            or training.get("quantization") != "4bit" or training.get("epoch_checkpoints") is not True
            or type(training.get("seed")) is not int or training["seed"] < 0):
        raise ValueError("CUDA QLoRA with explicit seed and epoch checkpoints required")
    if not Path(config["base_model"]).is_absolute():
        raise ValueError("base model must be an absolute local path")
    base = _inside(Path(config["base_model"]), Path(model_store))
    output = Path(config["output_dir"])
    if output.absolute() != output.resolve():
        raise ValueError("linked output directory is not allowed")
    output = _inside(output, Path(model_store))
    if not base.is_dir() or output == base or output.is_relative_to(base) or base.is_relative_to(output):
        raise ValueError("base and output must be separate local model directories")
    for entry in base.rglob("*"):
        if entry.is_file() and not entry.resolve().is_relative_to(Path(model_store).resolve()):
            raise ValueError("base snapshot points outside canonical model store")
    architecture = {"qwen35_4b_q4_dflash2": "Qwen3_5ForConditionalGeneration",
                    "gemma4_e2b_qat_q4": "Gemma4ForConditionalGeneration"}[target]
    base_config = json.loads((base / "config.json").read_text(encoding="utf-8"))
    if not isinstance(base_config, dict) or base_config.get("architectures") != [architecture]:
        raise ValueError("local base architecture differs from selected target")
    rows = export_preprocessing_sft_rows(approved)
    pins = {"manifest": run_sha}
    for key, split, config_key in (("train", "train", "train_file"), ("evaluation", "dev", "evaluation_file")):
        path = Path(config[config_key])
        expected = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows[split]).encode()
        if _sha(path) != hashlib.sha256(expected).hexdigest():
            raise ValueError(f"{split} dataset differs from approved export")
        pins[key] = hashlib.sha256(expected).hexdigest()
    validate_dataset_pair(config["train_file"], config["evaluation_file"], task_type="preprocessing_sft",
                          output_schema=config["output_schema"])
    if _sha(run_path) != run_sha or _sha(approved_path) != approved_sha:
        raise ValueError("manifest changed during validation")
    return {"schema": "preprocessing-research-v1", "target": target,
            "run_manifest_path": str(run_path), "approved_manifest_path": str(approved_path),
            "run_manifest_sha256": run_sha, "approved_manifest_sha256": approved_sha,
            "pipeline_manifest_sha256": approved["sha256"], "input_pins": pins,
            "base_model": str(base), "base_revision": revision, "base_tree_sha256": tree,
            "output_dir": str(output), "seed": training["seed"], "data_class": data_class,
            "split_counts": {key: len(value) for key, value in rows.items()},
            "qualification": "not_performed", "activation": "not_performed"}


def register_preprocessing_research(orchestrator, *, target, run_manifest_path, approved_manifest_path,
                                    admit: Callable[[Mapping[str, Any]], bool], model_store=MODEL_STORE,
                                    train=None, resume_from=None, checkpoint_sha256=None) -> dict[str, Any]:
    """Register a resource-gated research worker and return its immutable recipe."""
    if not callable(admit):
        raise ValueError("explicit current resource admission required")
    contract = preprocessing_research_contract(run_manifest_path, approved_manifest_path,
                                               target=target, model_store=model_store)
    resume = None
    if resume_from is not None or checkpoint_sha256 is not None:
        if resume_from is None or not isinstance(checkpoint_sha256, str) or not _SHA.fullmatch(checkpoint_sha256):
            raise ValueError("resume requires a pinned checkpoint")
        directory = Path(resume_from)
        root = Path(contract["output_dir"]) / ".checkpoints"
        if directory.absolute() != directory.resolve() or directory.parent != root or not directory.is_dir():
            raise ValueError("resume checkpoint must be a direct unlinked run checkpoint")
        if (directory / "checkpoint.json").is_symlink() or _sha(directory / "checkpoint.json") != checkpoint_sha256:
            raise ValueError("resume checkpoint identity mismatch")
        resume = {"path": str(directory), "sha256": checkpoint_sha256}
    identity = hashlib.sha256(json.dumps([contract, resume], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    recipe = {"trainer": f"preprocessing_research:{target}:{identity}", **contract, "resume": resume}

    def run(job):
        current = preprocessing_research_contract(run_manifest_path, approved_manifest_path,
                                                 target=target, model_store=model_store)
        if current != contract or job.get("recipe") != recipe or job.get("manifest_sha256") != contract["run_manifest_sha256"]:
            raise ValueError("preprocessing research job identity changed")
        if admit(deepcopy(recipe)) is not True:
            raise RuntimeError("preprocessing research resource admission denied")
        if resume is not None:
            metadata = Path(resume["path"]) / "checkpoint.json"
            if metadata.is_symlink() or _sha(metadata) != resume["sha256"]:
                raise ValueError("resume checkpoint identity changed")
        if base_snapshot_digest(Path(contract["base_model"])) != contract["base_tree_sha256"]:
            raise ValueError("local base snapshot differs from pinned identity")
        worker = train
        if worker is None:
            from .train import train_from_manifest
            worker = train_from_manifest
        resume_args = {"resume_from": resume["path"]} if resume is not None else {}
        receipt = worker(contract["run_manifest_path"], allow_model_download=False,
                         gpu_admission_check=lambda: admit(deepcopy(recipe)) is True,
                         input_pins=deepcopy(contract["input_pins"]), **resume_args)
        if (not isinstance(receipt, Mapping) or receipt.get("task_type") != "preprocessing_sft"
                or receipt.get("run_manifest_sha256") != contract["run_manifest_sha256"]
                or receipt.get("train_sha256") != contract["input_pins"]["train"]
                or receipt.get("evaluation_sha256") != contract["input_pins"]["evaluation"]
                or receipt.get("adapter_path") != contract["output_dir"]
                or receipt.get("base_revision") != contract["base_revision"]
                or not isinstance(receipt.get("adapter_sha256"), Mapping)):
            raise ValueError("preprocessing trainer receipt mismatch")
        actual = artifact_sha256_map(Path(contract["output_dir"]))
        declared = dict(receipt["adapter_sha256"])
        if (not {"adapter_model.safetensors", "adapter_config.json"} <= declared.keys()
                or any(actual.get(name) != digest for name, digest in declared.items())):
            raise ValueError("trained adapter differs from receipt")
        return {"contract": contract, "adapter_sha256": declared,
                "qualification": "not_performed", "activation": "not_performed"}

    orchestrator.register(recipe["trainer"], run)
    return deepcopy(recipe)
