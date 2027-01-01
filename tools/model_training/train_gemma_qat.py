"""Admitted, offline Gemma Q4_0-aware LoRA training on approved pipeline data."""
from __future__ import annotations

import json
import math
from pathlib import Path
import random
import tempfile
from typing import Callable

from .epoch_checkpoint import base_snapshot_digest, restore_epoch_checkpoint, save_epoch_checkpoint
from .export_nomic_q5 import MODEL_STORE, _pinned, _within
from .artifact_identity import read_pinned_json, sha256_file
from .pipeline_export import export_preprocessing_sft_rows, validate_preprocessing_data_class
from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest


def validate_qat_settings(*, base_revision, rank, alpha, epochs, learning_rate, accumulation,
                          max_length, seed, data_class) -> None:
    import re

    if (type(base_revision) is not str or not re.fullmatch(r"[0-9a-f]{40}", base_revision)
            or type(rank) is not int or not 1 <= rank <= 256
            or type(epochs) is not int or not 1 <= epochs <= 20 or type(accumulation) is not int
            or not 1 <= accumulation <= 128 or type(max_length) is not int or not 16 <= max_length <= 32768
            or type(seed) is not int or not 0 <= seed < 2**32
            or type(alpha) not in (int, float) or not math.isfinite(alpha) or not 0 < alpha <= 1024
            or type(learning_rate) not in (int, float) or not math.isfinite(learning_rate)
            or not 0 < learning_rate <= 1 or data_class not in ("synthetic-fixture", "operator-reviewed-local")):
        raise ValueError("invalid QAT training settings")


def train_gemma_qat(*, base: Path, base_sha256: str, base_revision: str, approved: Path,
                    approved_sha256: str, output: Path, rank: int, alpha: float, epochs: int,
                    learning_rate: float, accumulation: int, max_length: int, seed: int,
                    data_class: str, admitted: Callable[[dict], bool], resume_from: Path | None = None,
                    model_store: Path = MODEL_STORE,
                    teacher_quality: dict | None = None,
                    epoch_callback: Callable[[Path, int], None] | None = None) -> dict:
    """Caller owns GPU admission. This function never downloads or activates."""
    validate_qat_settings(base_revision=base_revision, rank=rank, alpha=alpha, epochs=epochs,
                          learning_rate=learning_rate, accumulation=accumulation, max_length=max_length,
                          seed=seed, data_class=data_class)
    base, output = _within(base, model_store), _within(output, model_store)
    if output.is_relative_to(base):
        raise ValueError("output must be separate from base")
    approved_manifest = read_pinned_json(approved, approved_sha256)
    validate_pipeline_manifest(approved_manifest, task_type="preprocessing")
    validate_preprocessing_data_class(approved_manifest, data_class)
    teacher_evidence = None
    if data_class == "operator-reviewed-local":
        from .shared_training_service import _require_teacher_quality

        teacher_evidence = _require_teacher_quality({"training": {"data_class": data_class, "teacher_quality": teacher_quality}},
                                 approved_manifest)
    rows = export_preprocessing_sft_rows(approved_manifest)
    groups, sources = {}, {}
    for split, examples in rows.items():
        for example in examples:
            for key, seen in (("group_id", groups), ("source_sha256", sources)):
                value = example[key]
                if value in seen and seen[value] != split:
                    raise ValueError(f"{key} leaks across QAT splits")
                seen[value] = split
    if base_snapshot_digest(base) != base_sha256:
        raise ValueError("base snapshot identity mismatch")
    settings = dict(base_model="google/gemma-4-E2B-it", base_revision=base_revision, base_sha256=base_sha256,
                    approved_sha256=approved_sha256, data_class=data_class, rank=rank, alpha=alpha, epochs=epochs,
                    learning_rate=learning_rate, accumulation=accumulation, max_length=max_length, seed=seed,
                    trainer_sha256=sha256_file(Path(__file__)), qat_sha256=sha256_file(Path(__file__).with_name("gemma_qat.py")),
                    checkpoint_sha256=sha256_file(Path(__file__).with_name("epoch_checkpoint.py")),
                    exporter_sha256=sha256_file(Path(__file__).with_name("pipeline_export.py")),
                    teacher_evidence_identity=teacher_evidence)
    if output.exists() and (resume_from is None or any(p.name != ".checkpoints" for p in output.iterdir())):
        raise ValueError("output must be new or contain only resumable checkpoints")
    if admitted(dict(settings)) is not True:
        raise RuntimeError("GPU admission denied")

    import torch
    import transformers
    from .gemma_qat import GemmaQATSession
    from .train import _model_class_for_architectures

    if not torch.cuda.is_available() or torch.cuda.device_count() != 1 or not torch.cuda.is_bf16_supported():
        raise RuntimeError("Gemma QAT requires exactly one admitted BF16 CUDA device")
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    config = transformers.AutoConfig.from_pretrained(str(base), local_files_only=True, trust_remote_code=False)
    cls = _model_class_for_architectures(transformers, config.architectures, task_type="preprocessing_sft")
    if cls is not getattr(transformers, "Gemma4ForConditionalGeneration", None):
        raise ValueError("base architecture is not Gemma 4")
    tokenizer = transformers.AutoTokenizer.from_pretrained(str(base), local_files_only=True, trust_remote_code=False)
    model = cls.from_pretrained(str(base), local_files_only=True, trust_remote_code=False, dtype=torch.bfloat16,
                                device_map={"": 0}, use_safetensors=True)
    model.config.use_cache = False
    session = GemmaQATSession(model, rank=rank, alpha=alpha)
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    optimizer = torch.optim.AdamW(list(session.parameters()), lr=learning_rate)
    scaler = torch.amp.GradScaler("cuda", enabled=False)
    identity = {**settings, "torch": str(torch.__version__), "transformers": str(transformers.__version__),
                "device": torch.cuda.get_device_name(0)}
    output.mkdir(parents=True, exist_ok=True)
    start, metrics = 0, []
    if resume_from is not None:
        start, metrics = restore_epoch_checkpoint(directory=resume_from, root=output / ".checkpoints", identity=identity,
            model=session, optimizer=optimizer, scaler=scaler, torch=torch,
            load_adapter=lambda current, directory: current.load_adapter(directory))
        if start > epochs:
            raise ValueError("checkpoint exceeds requested epochs")
    for epoch in range(start, epochs):
        if admitted(dict(settings)) is not True:
            raise RuntimeError("GPU admission revoked")
        train_loss = run_epoch(model, tokenizer, rows["train"], max_length=max_length, device="cuda",
                               optimizer=optimizer, accumulation=accumulation, seed=seed + epoch,
                               admitted=lambda: admitted(dict(settings)))
        dev_loss = run_epoch(model, tokenizer, rows["dev"], max_length=max_length, device="cuda",
                             admitted=lambda: admitted(dict(settings)))
        metrics.append({"epoch": epoch + 1, "train_loss": train_loss, "dev_loss": dev_loss})
        checkpoint_path = save_epoch_checkpoint(root=output / ".checkpoints", epoch=epoch + 1, identity=identity, model=session,
                              optimizer=optimizer, scaler=scaler, torch=torch, metrics=metrics)
        if epoch_callback is not None:
            epoch_callback(checkpoint_path, epoch + 1)
    with tempfile.TemporaryDirectory(prefix="qat-result-", dir=output) as temporary:
        result = Path(temporary) / "result"
        result.mkdir()
        final = result / "adapter"
        session.save_pretrained(final)
        receipt = {"schema": "gemma_q4_0_qat_training.v1", "task_type": "preprocessing_sft", "identity": identity,
                   "metrics": metrics, "holdout_used_for_training": False, "qualified": False, "activated": False,
                   "adapter_sha256": sha256_file(final / "qat_adapter.safetensors"),
                   "adapter_config_sha256": sha256_file(final / "qat_config.json")}
        (result / "training_receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if (output / "result").exists():
            raise FileExistsError(output / "result")
        result.rename(output / "result")
    return receipt


def run_epoch(model, tokenizer, rows, *, max_length, device, optimizer=None, accumulation=1, seed=0, admitted=None):
    """Assistant-only loss. Evaluation never updates adapter weights."""
    import torch
    from .train import _encode_example

    if not rows or type(accumulation) is not int or accumulation < 1:
        raise ValueError("nonempty rows and positive accumulation required")
    training = optimizer is not None
    model.train(training)
    indices = list(range(len(rows)))
    if training:
        random.Random(seed).shuffle(indices)
        optimizer.zero_grad(set_to_none=True)
    total = 0.0
    with torch.set_grad_enabled(training):
        for position, index in enumerate(indices):
            if (training and admitted is None) or (admitted is not None and admitted() is not True):
                raise RuntimeError("GPU admission revoked")
            row = rows[index]
            if not training:
                row = {**row, "messages": [*row["messages"], {"role": "assistant", "content": row["expected"]}]}
            tokens, labels = _encode_example(tokenizer, row, max_length)
            inputs = torch.tensor([tokens], dtype=torch.long, device=device)
            targets = torch.tensor([labels], dtype=torch.long, device=device)
            loss = model(input_ids=inputs, attention_mask=torch.ones_like(inputs), labels=targets).loss
            if not torch.isfinite(loss).item():
                raise ValueError("non-finite QAT loss")
            total += float(loss.detach().cpu())
            if training:
                group_start = (position // accumulation) * accumulation
                group_size = min(accumulation, len(indices) - group_start)
                (loss / group_size).backward()
                if (position + 1) % accumulation == 0 or position + 1 == len(indices):
                    torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0, error_if_nonfinite=True)
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)
    return total / len(indices)


def register_gemma_qat_trainer(orchestrator, *, admitted: Callable[[dict], bool],
                               model_store: Path = MODEL_STORE) -> str:
    """Register a durable job handler. Admission must be supplied by the GPU owner."""
    def run(job):
        recipe = job.get("recipe")
        if not isinstance(recipe, dict) or recipe.get("task_type") != "preprocessing_sft":
            raise ValueError("invalid Gemma QAT job recipe")
        manifest_path = Path(recipe["run_manifest_path"])
        _pinned(manifest_path, job.get("manifest_sha256", ""))
        manifest = read_pinned_json(manifest_path, job.get("manifest_sha256", ""))
        target = manifest.get("preprocessing_target", {})
        if (manifest.get("task_type") != "preprocessing_sft" or target.get("model_family") != "gemma4-e2b"
                or target.get("deployment_quantization") != "QAT-Q4_0"
                or target.get("base_model") != "google/gemma-4-E2B-it"):
            raise ValueError("manifest does not identify the selected Gemma QAT target")
        from .orchestrator_adapters import epoch_control

        training = manifest["training"]
        saved = job.get("checkpoint") or {}
        resume_path = saved.get("checkpoint_path") or recipe.get("resume_from")
        receipt = train_gemma_qat(base=Path(manifest["base_model"]), base_sha256=target["base_snapshot_sha256"],
            teacher_quality=training.get("teacher_quality"),
            base_revision=target["base_model_revision"], approved=Path(recipe["approved_manifest_path"]),
            approved_sha256=manifest["approved_manifest_sha256"], output=Path(manifest["output_dir"]),
            rank=training["rank"], alpha=training["alpha"], epochs=training["epochs"],
            learning_rate=training["learning_rate"], accumulation=training["gradient_accumulation_steps"],
            max_length=training["max_length"], seed=training["seed"], data_class=training["data_class"], admitted=admitted,
            resume_from=Path(resume_path) if resume_path else None, model_store=model_store,
            epoch_callback=epoch_control(job))
        from .gemma_qat_shared_adapter import verify_gemma_receipt

        verify_gemma_receipt(receipt, output=Path(manifest["output_dir"]),
            approved_sha256=manifest["approved_manifest_sha256"], base_sha256=target["base_snapshot_sha256"],
            base_revision=target["base_model_revision"], data_class=training["data_class"],
            settings={"rank": training["rank"], "alpha": training["alpha"], "epochs": training["epochs"],
                      "learning_rate": training["learning_rate"], "accumulation": training["gradient_accumulation_steps"],
                      "max_length": training["max_length"], "seed": training["seed"]})
        return receipt

    name = "preprocessing_gemma_qat"
    orchestrator.register(name, run)
    return name
