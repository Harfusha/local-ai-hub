from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.model_training.manifest import load_run_manifest, validate_dataset_pair
from tools.model_training.run_matrix import load_matrix_manifest
from tools.model_training.train import _model_class_for_architectures


OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["cards"],
    "properties": {"cards": {"type": "array", "items": {"type": "object"}}},
    "additionalProperties": False,
}


def _row(item_id: str, group_id: str, source: str, *, split: str) -> dict[str, object]:
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    label: dict[str, object] = {
        "status": "teacher_verified",
        "confidence": 0.98,
        "teacher": {
            "model_id": "local-teacher-fixture",
            "revision": "fixture-rev-1",
            "validator_version": "source-grounding-v1",
            "verified_source_sha256": digest,
            "evidence": [{"start": 0, "end": len(source), "quote": source}],
        },
    }
    target = '{"cards":[]}'
    messages = [
        {"role": "system", "content": "Return grounded JSON cards."},
        {"role": "user", "content": f"Summarize this source exactly:\n{source}"},
    ]
    row: dict[str, object] = {
        "id": item_id,
        "group_id": group_id,
        "source_text": source,
        "source_sha256": digest,
        "contract_version": "file-card-v1",
        "model_version": "preprocess-fixture-v1",
        "provenance": {"dataset": "approved-teacher-fixture", "source_path": f"{item_id}.py", "source_sha256": digest},
        "label_provenance": label,
        "messages": messages,
    }
    if split == "train":
        messages.append({"role": "assistant", "content": target})
    else:
        row["expected"] = target
    return row


def _write_jsonl(path: Path, row: dict[str, object]) -> None:
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")


def _pair(tmp_path: Path, train_source: str, eval_source: str) -> tuple[Path, Path]:
    train = tmp_path / "train.jsonl"
    evaluation = tmp_path / "evaluation.jsonl"
    _write_jsonl(train, _row("train-1", "train-group", train_source, split="train"))
    _write_jsonl(evaluation, _row("eval-1", "eval-group", eval_source, split="evaluation"))
    return train, evaluation


def test_preprocessing_sft_accepts_teacher_verified_source_grounded_json(tmp_path: Path) -> None:
    train, evaluation = _pair(
        tmp_path,
        "def summarize_alpha(): return 'alpha settings'",
        "def summarize_beta(): return 'beta records'",
    )

    result = validate_dataset_pair(
        train, evaluation, task_type="preprocessing_sft", output_schema=OUTPUT_SCHEMA,
    )

    assert result["train_rows"] == result["evaluation_rows"] == 1
    assert result["group_overlap"] == []
    assert result["source_hash_overlap"] == []


def test_preprocessing_sft_rejects_source_hash_or_teacher_grounding_mismatch(tmp_path: Path) -> None:
    train, evaluation = _pair(tmp_path, "alpha source body", "beta source body")
    row = json.loads(train.read_text(encoding="utf-8"))
    row["source_sha256"] = "0" * 64
    row["provenance"]["source_sha256"] = "0" * 64
    row["label_provenance"]["teacher"]["verified_source_sha256"] = "0" * 64
    _write_jsonl(train, row)

    with pytest.raises(ValueError, match="does not match exact source_text"):
        validate_dataset_pair(train, evaluation, task_type="preprocessing_sft", output_schema=OUTPUT_SCHEMA)


def test_preprocessing_sft_rejects_near_duplicate_source_leakage(tmp_path: Path) -> None:
    train_source = "Project alpha module obtains settings from repository configuration and returns structured summary cards."
    eval_source = "Project alpha module obtains settings from repository configuration and returns structured summary card."
    train, evaluation = _pair(tmp_path, train_source, eval_source)

    with pytest.raises(ValueError, match="near-duplicate preprocessing source leakage"):
        validate_dataset_pair(train, evaluation, task_type="preprocessing_sft", output_schema=OUTPUT_SCHEMA)


def test_run_and_matrix_manifests_accept_preprocessing_sft_without_training(tmp_path: Path) -> None:
    train, evaluation = _pair(tmp_path, "alpha source body", "beta source body")
    run = {
        "schema_version": 1,
        "name": "preprocess-fixture",
        "task_type": "preprocessing_sft",
        "base_model": "Qwen/Qwen3.5-4B",
        "train_file": str(train),
        "evaluation_file": str(evaluation),
        "output_dir": str(tmp_path / "adapter"),
        "system_prompt": "Return source-grounded JSON.",
        "output_schema": OUTPUT_SCHEMA,
    }
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    loaded_run = load_run_manifest(run_path)
    assert loaded_run["task_type"] == "preprocessing_sft"

    matrix = {
        "schema_version": 1,
        "name": "preprocess-matrix-fixture",
        "task_type": "preprocessing_sft",
        "train_file": str(train),
        "evaluation_file": str(evaluation),
        "output_root": str(tmp_path / "matrix"),
        "output_schema": OUTPUT_SCHEMA,
        "models": [{"name": "qwen35-local", "base_model": "Qwen/Qwen3.5-4B"}],
    }
    matrix_path = tmp_path / "matrix.json"
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")
    assert load_matrix_manifest(matrix_path)["task_type"] == "preprocessing_sft"


def test_preprocessing_sft_rejects_other_model_architectures() -> None:
    qwen = type("QwenClass", (), {})
    gemma = type("GemmaClass", (), {})
    auto = type("AutoClass", (), {})
    module = SimpleNamespace(
        Qwen3_5ForConditionalGeneration=qwen,
        Gemma4ForConditionalGeneration=gemma,
        AutoModelForCausalLM=auto,
    )

    assert _model_class_for_architectures(
        module, ["Qwen3_5ForConditionalGeneration"], task_type="preprocessing_sft",
    ) is qwen
    assert _model_class_for_architectures(
        module, ["Gemma4ForConditionalGeneration"], task_type="preprocessing_sft",
    ) is gemma
    with pytest.raises(ValueError, match="selected Qwen3.5 and Gemma 4"):
        _model_class_for_architectures(module, ["Gemma4ForCausalLM"], task_type="preprocessing_sft")


def test_preprocessing_sft_fails_when_exact_gemma_class_is_unavailable() -> None:
    with pytest.raises(RuntimeError, match="Gemma4ForConditionalGeneration"):
        _model_class_for_architectures(
            SimpleNamespace(AutoModelForCausalLM=object),
            ["Gemma4ForConditionalGeneration"],
            task_type="preprocessing_sft",
        )
