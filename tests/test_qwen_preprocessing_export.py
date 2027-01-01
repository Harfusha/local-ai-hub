import json

import pytest

from tools.model_training.export_nomic_q5 import converter_source_digest
from tools.model_training.artifact_identity import artifact_sha256_map, sha256_file
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.export_qwen_preprocessing import export_qwen_preprocessing


def test_qwen_export_plan_binds_data_class_and_never_activates(tmp_path):
    models = tmp_path / "models"
    base, adapter, sidecars, run_dir = (models / name for name in ("base", "adapter", "sidecars", "run"))
    for path in (base, adapter, sidecars, run_dir):
        path.mkdir(parents=True)
    (base / "config.json").write_text("{}", encoding="utf-8")
    (adapter / "adapter_model.safetensors").write_bytes(b"synthetic adapter")
    (adapter / "adapter_config.json").write_text("{}", encoding="utf-8")
    (sidecars / "tokenizer.json").write_text("{}", encoding="utf-8")
    converter, quantizer = tmp_path / "llama" / "convert_hf_to_gguf.py", tmp_path / "quantizer"
    converter.parent.mkdir()
    (converter.parent / "conversion").mkdir()
    (converter.parent / "conversion" / "bert.py").write_text("fixture", encoding="utf-8")
    (converter.parent / "gguf-py" / "gguf").mkdir(parents=True)
    (converter.parent / "gguf-py" / "gguf" / "__init__.py").write_text("fixture", encoding="utf-8")
    converter.write_bytes(b"synthetic converter")
    quantizer.write_bytes(b"synthetic quantizer")
    run = {"task_type": "preprocessing_sft", "base_model": str(base),
           "training": {"data_class": "synthetic-fixture"},
           "preprocessing_target": {"model_family": "qwen3.5-4b", "deployment_quantization": "Q4_K_M",
               "base_model_revision": "a" * 40, "base_snapshot_sha256": base_snapshot_digest(base), "sidecars": [
                   {"name": "tokenizer.json", "sha256": sha256_file(sidecars / "tokenizer.json")}]}}
    run_path = run_dir / "run.json"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    receipt = {"task_type": "preprocessing_sft", "base_model": str(base), "adapter_path": str(adapter),
               "base_revision": "a" * 40, "run_manifest_sha256": sha256_file(run_path),
               "adapter_sha256": artifact_sha256_map(adapter)}
    receipt_path = run_dir / "training_run.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    args = {"base": base, "adapter": adapter, "receipt": receipt_path, "receipt_sha256": sha256_file(receipt_path),
            "run_manifest": run_path, "base_tree_sha256": base_snapshot_digest(base),
            "adapter_sha256": artifact_sha256_map(adapter), "sidecars": sidecars,
            "converter": converter, "converter_sha256": sha256_file(converter),
            "converter_source_sha256": converter_source_digest(converter),
            "quantizer": quantizer, "quantizer_sha256": sha256_file(quantizer),
            "output": models / "export", "model_store": models}
    plan = export_qwen_preprocessing(**args)
    assert plan["data_class"] == "synthetic-fixture"
    assert plan["status"] == "planned" and not plan["activated"]
    assert not args["output"].exists()
    with pytest.raises(ValueError, match="pin the requested base snapshot"):
        export_qwen_preprocessing(**{**args, "base_tree_sha256": "0" * 64})
    from tools.model_training.teacher_evidence_identity import teacher_evidence_identity

    quality = {"teacher_model": "fixture/teacher", "teacher_revision": "fixture-revision",
               **{key: "a" * 64 for key in ("gold_sha256", "policy_sha256", "evaluation_sha256", "review_sha256")}}
    run["training"].update(data_class="operator-reviewed-local", teacher_quality=quality)
    run_path.write_text(json.dumps(run), encoding="utf-8")
    receipt["run_manifest_sha256"] = sha256_file(run_path)
    receipt["teacher_evidence_identity"] = teacher_evidence_identity(quality, "operator-reviewed-local")
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    args["receipt_sha256"] = sha256_file(receipt_path)
    assert export_qwen_preprocessing(**args)["teacher_evidence_identity"] == receipt["teacher_evidence_identity"]
    receipt["teacher_evidence_identity"]["review_sha256"] = "b" * 64
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    args["receipt_sha256"] = sha256_file(receipt_path)
    with pytest.raises(ValueError, match="teacher evidence differs"):
        export_qwen_preprocessing(**args)
    run["training"].pop("teacher_quality")
    run["training"].pop("data_class")
    run_path.write_text(json.dumps(run), encoding="utf-8")
    receipt["run_manifest_sha256"] = sha256_file(run_path)
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    args["receipt_sha256"] = sha256_file(receipt_path)
    with pytest.raises(ValueError, match="selected Qwen"):
        export_qwen_preprocessing(**args)
