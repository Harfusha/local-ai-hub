from __future__ import annotations

import hashlib
import json
import random
import subprocess
import time
import gc
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable, Mapping

from .manifest import load_run_manifest, validate_dataset_pair
from .runtime import resolve_runtime


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input_ids(value: Any) -> list[int]:
    if isinstance(value, dict):
        value = value["input_ids"]
    elif hasattr(value, "input_ids"):
        value = value.input_ids
    if hasattr(value, "tolist"):
        value = value.tolist()
    if len(value) and isinstance(value[0], list):
        value = value[0]
    return [int(item) for item in value]


def _left_pad_causal_batch(batch: list[tuple[list[int], list[int]]], pad_id: int) -> tuple[list, list, list]:
    """Align assistant suffixes before requesting only their final logits."""
    if not batch:
        raise ValueError("empty causal batch")
    width = max(len(ids) for ids, _ in batch)
    inputs, targets, attention = [], [], []
    for ids, labels in batch:
        if len(ids) != len(labels) or not ids or labels[0] != -100:
            raise ValueError("causal batch requires aligned prompt and target")
        first_target = next((i for i, label in enumerate(labels) if label != -100), None)
        if first_target is None or any(label != token for token, label in zip(ids[first_target:], labels[first_target:])):
            raise ValueError("causal target must be a nonempty contiguous token suffix")
        padding = width - len(ids)
        inputs.append([pad_id] * padding + ids)
        targets.append([-100] * padding + labels)
        attention.append([0] * padding + [1] * len(ids))
    return inputs, targets, attention


def _encode_example(tokenizer: Any, row: dict[str, Any], max_length: int) -> tuple[list[int], list[int]]:
    messages = row["messages"]
    prefix = _input_ids(tokenizer.apply_chat_template(messages[:-1], tokenize=True, add_generation_prompt=True))
    full = _input_ids(tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=False))
    if full[: len(prefix)] != prefix:
        raise ValueError(f"chat template prefix mismatch in dataset row {row['id']}")
    answer = full[len(prefix) :]
    if not answer:
        raise ValueError(f"empty assistant target in dataset row {row['id']}")
    if len(answer) > max_length or len(prefix) + len(answer) > max_length:
        raise ValueError(f"prompt and assistant target exceed max_length in dataset row {row['id']}; refusing to remove system instructions or source context")
    input_ids = prefix + answer
    labels = [-100] * len(prefix) + answer
    return input_ids, labels


def _model_class_for_architectures(
    transformers_module: Any, architectures: Any, *, task_type: str = "preprocessing_sft",
) -> Any:
    """Select an explicitly supported Transformers class without loading weights."""
    if not isinstance(architectures, list) or not architectures or any(not isinstance(item, str) for item in architectures):
        raise ValueError("base model config must declare a non-empty architectures list")
    if task_type != "preprocessing_sft":
        raise ValueError(f"unsupported model-training task_type: {task_type}")
    preprocessing_architectures = {
        "Qwen3_5ForConditionalGeneration": "Qwen3_5ForConditionalGeneration",
        "Gemma4ForConditionalGeneration": "Gemma4ForConditionalGeneration",
    }
    if not any(item in preprocessing_architectures for item in architectures):
        raise ValueError("preprocessing_sft supports only the selected Qwen3.5 and Gemma 4 ConditionalGeneration checkpoints")
    if "Qwen3_5ForConditionalGeneration" in architectures:
        model_class = getattr(transformers_module, "Qwen3_5ForConditionalGeneration", None)
        if model_class is None:
            raise RuntimeError("Qwen3.5 training needs a Transformers build exposing Qwen3_5ForConditionalGeneration")
        return model_class
    if "Gemma4ForConditionalGeneration" in architectures:
        model_class = getattr(transformers_module, "Gemma4ForConditionalGeneration", None)
        if model_class is None:
            raise RuntimeError("Gemma 4 training needs a Transformers build exposing Gemma4ForConditionalGeneration")
        return model_class
    raise ValueError("preprocessing_sft supports only the selected Qwen3.5 and Gemma 4 ConditionalGeneration checkpoints")


def _git_revision() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def train_from_manifest(manifest_path: Path | str, *, allow_model_download: bool = False,
                        resume_from: Path | str | None = None,
                        gpu_admission_check: Callable[[], bool] | None = None,
                        input_pins: Mapping[str, str] | None = None,
                        approved_manifest_path: Path | str | None = None,
                        epoch_callback: Callable[[Path, int], None] | None = None) -> dict[str, Any]:
    if gpu_admission_check is not None and gpu_admission_check() is not True:
        raise RuntimeError("training GPU admission denied")
    manifest_bytes = Path(manifest_path).read_bytes()
    if input_pins is not None and hashlib.sha256(manifest_bytes).hexdigest() != input_pins["manifest"]:
        raise ValueError("training manifest changed")
    config = load_run_manifest(manifest_path, manifest_bytes=manifest_bytes)
    teacher_evidence = None
    if config["task_type"] == "preprocessing_sft":
        if config.get("backend", "transformers_lora") != "transformers_lora":
            raise ValueError("preprocessing SFT requires the selected Transformers backend")
        from .preprocessing_training_inputs import preprocessing_training_pins

        verified = preprocessing_training_pins(config, approved_manifest_path)
        training = config.get("training") or {}
        if training.get("data_class", config.get("data_class")) == "operator-reviewed-local":
            from .artifact_identity import read_pinned_json
            from .shared_training_service import _require_teacher_quality

            approved = read_pinned_json(Path(approved_manifest_path), config["approved_manifest_sha256"])
            teacher_evidence = _require_teacher_quality(
                {"training": {**training, "data_class": "operator-reviewed-local"}}, approved)
        verified["manifest"] = hashlib.sha256(manifest_bytes).hexdigest()
        if input_pins is not None and any(input_pins.get(key) != value for key, value in verified.items()):
            raise ValueError("preprocessing input pins differ from approved data")
        input_pins = verified
    if config.get("backend") == "laya":
        if resume_from is not None:
            raise ValueError("epoch resume is not supported by this backend")
        from .laya_backend import train_laya_from_config

        return train_laya_from_config(config, allow_model_download=allow_model_download)
    dataset_summary = validate_dataset_pair(
        config["train_file"], config["evaluation_file"],
        task_type=config["task_type"], output_schema=config["output_schema"],
    )
    if input_pins is not None and (_file_sha256(Path(config["train_file"])) != input_pins["train"]
            or _file_sha256(Path(config["evaluation_file"])) != input_pins["evaluation"]):
        raise ValueError("training datasets changed")
    training = config.get("training", {})
    runtime = resolve_runtime(device=str(training.get("device", "cuda")), precision=training.get("precision"))
    quantization = str(training.get("quantization", "4bit"))
    if quantization != "4bit":
        raise ValueError("training.quantization must be 4bit")
    if runtime["device"] != "cuda":
        raise ValueError("4bit QLoRA requires CUDA")
    epoch_checkpoints = training.get("epoch_checkpoints", False)
    if type(epoch_checkpoints) is not bool or (epoch_checkpoints and config["task_type"] != "preprocessing_sft"):
        raise ValueError("epoch_checkpoints requires a preprocessing_sft boolean option")
    if epoch_callback is not None and not epoch_checkpoints:
        raise ValueError("shared training requires epoch checkpoints")
    if resume_from is not None and not epoch_checkpoints:
        raise ValueError("resume requires training.epoch_checkpoints")
    output_dir = Path(config["output_dir"]).absolute()
    if epoch_checkpoints and output_dir.resolve() != output_dir:
        raise ValueError("checkpoint output directory must not be linked")
    if output_dir.exists() and any(output_dir.iterdir()):
        if resume_from is None or any(p.name != ".checkpoints" for p in output_dir.iterdir()):
            raise ValueError(f"output directory is not empty: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        import torch
        from peft import LoraConfig, get_peft_model
        import transformers
        from transformers import AutoConfig, AutoTokenizer
    except ImportError as exc:
        raise RuntimeError("training needs torch, transformers, peft, and accelerate") from exc

    if epoch_checkpoints:
        seed = int(training.get("seed", 20261110))
        random.seed(seed)
        torch.manual_seed(seed)
        torch.cuda.manual_seed_all(seed)
    quantization_format = "nf4"

    base_model = str(config["base_model"])
    base_digest = None
    if epoch_checkpoints:
        from .epoch_checkpoint import base_snapshot_digest
        if allow_model_download:
            raise ValueError("checkpointing requires a local base snapshot")
        base_digest = base_snapshot_digest(Path(base_model))
    is_local = Path(base_model).exists()
    if not is_local and not allow_model_download:
        raise ValueError("base model is not a local path; pass --allow-model-download to fetch it")
    local_files_only = not allow_model_download
    dtype_name = runtime["precision"]
    attention = str(training.get("attention", runtime["attention"]))
    if attention not in {"sdpa", "eager"}:
        raise ValueError("training.attention must be sdpa or eager")
    model_config = AutoConfig.from_pretrained(
        base_model,
        local_files_only=local_files_only,
        revision=config.get("revision"),
        trust_remote_code=False,
    )
    model_class = _model_class_for_architectures(
        transformers, getattr(model_config, "architectures", None), task_type=config["task_type"],
    )
    tokenizer = AutoTokenizer.from_pretrained(
        base_model, local_files_only=local_files_only, revision=config.get("revision"), trust_remote_code=False
    )
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    load_options: dict[str, Any] = {}
    if quantization == "4bit":
        try:
            from peft import prepare_model_for_kbit_training
            from transformers import BitsAndBytesConfig
        except ImportError as exc:
            raise RuntimeError("4bit QLoRA needs bitsandbytes and current transformers/peft") from exc
        load_options["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type=quantization_format,
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=runtime["dtype"],
        )
    model = model_class.from_pretrained(
        base_model,
        local_files_only=local_files_only,
        revision=config.get("revision"),
        trust_remote_code=False,
        dtype=runtime["dtype"],
        device_map={"": 0 if runtime["device"] == "cuda" else "cpu"},
        attn_implementation=attention,
        use_safetensors=True,
        **load_options,
    )
    model.config.use_cache = False
    checkpointing = bool(training.get("gradient_checkpointing", True))
    if quantization == "4bit":
        model = prepare_model_for_kbit_training(
            model,
            use_gradient_checkpointing=checkpointing,
            gradient_checkpointing_kwargs={"use_reentrant": False} if checkpointing else None,
        )
    if checkpointing:
        if quantization != "4bit":
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    lora = config.get("lora", {})
    lora_config = LoraConfig(
        r=int(lora.get("r", 8)),
        lora_alpha=int(lora.get("alpha", 16)),
        lora_dropout=float(lora.get("dropout", 0.05)),
        target_modules=lora.get("target_modules", ["q_proj", "k_proj", "v_proj", "o_proj"]),
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_config)
    model.train()
    train_bytes = Path(config["train_file"]).read_bytes()
    if input_pins is not None and hashlib.sha256(train_bytes).hexdigest() != input_pins["train"]:
        raise ValueError("training dataset changed before encoding")
    train_rows = [json.loads(line) for line in train_bytes.decode("utf-8").splitlines() if line.strip()]
    encoded = [
        _encode_example(tokenizer, row, int(training.get("max_length", 8192)))
        for row in train_rows
    ]
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    if not trainable:
        raise RuntimeError("LoRA produced no trainable parameters")
    try:
        import bitsandbytes as bnb
        optimizer = bnb.optim.PagedAdamW8bit(
            trainable,
            lr=float(training.get("learning_rate", 2e-4)),
        )
        optimizer_type = "paged_adamw_8bit"
    except Exception:
        try:
            optimizer = torch.optim.AdamW(
                trainable,
                lr=float(training.get("learning_rate", 2e-4)),
                fused=bool(runtime["fused_optimizer"]),
            )
            optimizer_type = "adamw_fused"
        except (TypeError, RuntimeError):
            optimizer = torch.optim.AdamW(trainable, lr=float(training.get("learning_rate", 2e-4)))
            optimizer_type = "adamw_standard"
    scaler = torch.amp.GradScaler("cuda", enabled=runtime["device"] == "cuda" and dtype_name == "fp16")
    batch_size = int(training.get("batch_size", 1))
    accumulation = int(training.get("gradient_accumulation_steps", 4))
    epochs = int(training.get("epochs", 3))
    max_length = int(training.get("max_length", 8192))
    if not (1 <= batch_size <= 32 and 1 <= accumulation <= 128 and 1 <= epochs <= 20 and 16 <= max_length <= 32768):
        raise ValueError("training batch/accumulation/epoch/max_length is outside safe bounds")
    seed = int(training.get("seed", 20261110))
    random.seed(seed)
    torch.manual_seed(seed)
    if runtime["device"] == "cuda":
        torch.cuda.manual_seed_all(seed)
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.set_float32_matmul_precision("high")
    pad_id = int(tokenizer.pad_token_id)
    run_started = time.time()
    epoch_metrics: list[dict[str, Any]] = []
    start_epoch = 0
    if epoch_checkpoints:
        from .epoch_checkpoint import load_lora_adapter, restore_epoch_checkpoint, save_epoch_checkpoint
        checkpoint_identity = {
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "train_sha256": input_pins["train"] if input_pins else _file_sha256(Path(config["train_file"])),
            "evaluation_sha256": input_pins["evaluation"] if input_pins else _file_sha256(Path(config["evaluation_file"])),
            "base_snapshot_sha256": base_digest, "optimizer": optimizer_type,
            "torch": str(torch.__version__), "transformers": str(transformers.__version__),
            "peft": str(__import__("peft").__version__),
            "trainer_sha256": _file_sha256(Path(__file__)),
            "checkpoint_code_sha256": _file_sha256(Path(__file__).with_name("epoch_checkpoint.py")),
            "device": torch.cuda.get_device_name(0), "precision": str(dtype_name),
        }
        if resume_from is not None:
            start_epoch, epoch_metrics = restore_epoch_checkpoint(
                directory=Path(resume_from), root=output_dir / ".checkpoints", identity=checkpoint_identity,
                model=model, optimizer=optimizer, scaler=scaler, torch=torch, load_adapter=load_lora_adapter,
            )
            if start_epoch > epochs:
                raise ValueError("checkpoint epoch exceeds requested training length")
    for epoch in range(start_epoch, epochs):
        indices = list(range(len(encoded)))
        random.Random(seed + epoch).shuffle(indices)
        # Sequence Length Bucketing: group similar length sequences into buckets of 32 to minimize padding waste & memory spikes
        bucket_size = 32
        bucketed_indices = []
        for b_start in range(0, len(indices), bucket_size):
            b_chunk = indices[b_start : b_start + bucket_size]
            b_chunk.sort(key=lambda idx, _enc=encoded: len(_enc[idx][0]))
            bucketed_indices.extend(b_chunk)
        indices = bucketed_indices
        loss_total = 0.0
        loss_count = 0
        optimizer.zero_grad(set_to_none=True)
        pending = 0
        for batch_start in range(0, len(indices), batch_size):
            if gpu_admission_check is not None and gpu_admission_check() is not True:
                raise RuntimeError("training GPU admission revoked")
            batch = [encoded[index] for index in indices[batch_start : batch_start + batch_size]]
            input_rows, target_rows, attention_rows = _left_pad_causal_batch(batch, pad_id)
            input_tensor = torch.tensor(input_rows, dtype=torch.long)
            labels_tensor = torch.tensor(target_rows, dtype=torch.long)
            attention = torch.tensor(attention_rows, dtype=torch.long)
            if runtime["device"] == "cuda":
                input_tensor = input_tensor.pin_memory().to("cuda", non_blocking=True)
                labels_tensor = labels_tensor.pin_memory().to("cuda", non_blocking=True)
                attention = attention.pin_memory().to("cuda", non_blocking=True)
            else:
                input_tensor, labels_tensor, attention = input_tensor, labels_tensor, attention
            amp_context = (
                torch.autocast("cuda", dtype=runtime["dtype"])
                if runtime["device"] == "cuda"
                else nullcontext()
            )
            target_len = int((labels_tensor != -100).sum(dim=1).max().item())
            logits_to_keep = target_len + 1
            with amp_context:
                out = model(input_ids=input_tensor, attention_mask=attention, logits_to_keep=logits_to_keep)
                shift_logits = out.logits[:, :-1, :].contiguous().float()
                shift_labels = labels_tensor[:, -target_len:].contiguous()
                loss = torch.nn.functional.cross_entropy(
                    shift_logits.view(-1, shift_logits.size(-1)),
                    shift_labels.view(-1),
                    ignore_index=-100,
                )
            if not torch.isfinite(loss).item():
                raise ValueError("non-finite QLoRA training loss")
            scaler.scale(loss).backward()
            loss_total += float(loss.detach().float().cpu())
            loss_count += 1
            pending += 1
            is_last_batch = batch_start + batch_size >= len(indices)
            if pending >= accumulation or is_last_batch:
                scaler.unscale_(optimizer)
                for parameter in trainable:
                    if parameter.grad is not None:
                        parameter.grad.div_(pending)
                torch.nn.utils.clip_grad_norm_(trainable, float(training.get("max_grad_norm", 1.0)),
                                                error_if_nonfinite=True)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
                pending = 0
        summary = {"epoch": epoch + 1, "mean_loss": round(loss_total / max(1, loss_count), 6)}
        epoch_metrics.append(summary)
        if epoch_checkpoints:
            checkpoint_path = save_epoch_checkpoint(root=output_dir / ".checkpoints", epoch=epoch + 1,
                                  identity=checkpoint_identity, model=model, optimizer=optimizer,
                                  scaler=scaler, torch=torch, metrics=epoch_metrics)
            if epoch_callback is not None:
                epoch_callback(checkpoint_path, epoch + 1)
        else:
            model.save_pretrained(output_dir, safe_serialization=True)
        print(json.dumps(summary), flush=True)

    if epoch_checkpoints:
        model.save_pretrained(output_dir, safe_serialization=True)
    tokenizer.save_pretrained(output_dir)
    try:
        gpu = torch.cuda.get_device_name(0) if runtime["device"] == "cuda" else None
    except Exception:
        gpu = None
    record = {
        "schema": "local-ai-hub-finetune-run-v1",
        "name": config["name"],
        "task_type": config["task_type"],
        "base_model": base_model,
        "base_revision": config.get("revision"),
        "resolved_model_revision": getattr(model.config, "_commit_hash", None),
        "model_architectures": list(getattr(model.config, "architectures", []) or []),
        "adapter_path": str(output_dir.resolve()),
        "run_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "train_file": str(Path(config["train_file"]).resolve()),
        "train_sha256": input_pins["train"] if input_pins else _file_sha256(Path(config["train_file"])),
        "evaluation_sha256": input_pins["evaluation"] if input_pins else _file_sha256(Path(config["evaluation_file"])),
        "dataset": dataset_summary,
        "runtime": {key: value for key, value in runtime.items() if key != "dtype"},
        "quantization": quantization,
        "quantization_format": quantization_format,
        "gpu": gpu,
        "torch": torch.__version__,
        "transformers": __import__("transformers").__version__,
        "peft": __import__("peft").__version__,
        "optimizer_type": optimizer_type,
        "optimizer_fused": optimizer_type == "adamw_fused",
        "seed": seed,
        "training": {key: value for key, value in training.items()},
        "lora": {key: value for key, value in lora.items()},
        "epochs": epoch_metrics,
        "elapsed_seconds": round(time.time() - run_started, 2),
        "repository_revision": _git_revision(),
    }
    if config["task_type"] == "preprocessing_sft":
        from .artifact_identity import artifact_sha256_map
        record["adapter_sha256"] = artifact_sha256_map(output_dir)
        record["teacher_evidence_identity"] = teacher_evidence
        record["training"].pop("teacher_quality", None)
    (output_dir / "training_run.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    del model, tokenizer, optimizer, train_rows, encoded
    gc.collect()
    if runtime["device"] == "cuda":
        torch.cuda.empty_cache()
    return record
