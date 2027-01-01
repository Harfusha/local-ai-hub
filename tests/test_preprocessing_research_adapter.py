import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from test_pipeline_export import _example, _seal
from tools.model_training.artifact_identity import artifact_sha256_map
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.pipeline_export import write_preprocessing_sft_dataset
from tools.model_training.preprocessing_research_adapter import (
    preprocessing_research_contract, register_preprocessing_research,
)


def fixture(tmp_path, target="qwen35_4b_q4_dflash2"):
    examples = [
        _example("a", "train", "class Alpha: validates arithmetic addition and multiplication."),
        _example("b", "dev", "SELECT customer_id FROM invoices WHERE paid = true"),
        _example("c", "test", "struct Pixel { unsigned char red, green, blue; };"),
    ]
    for row in examples:
        row["sample"]["provenance"]["source"] = "synthetic-fixture"
    approved = _seal({"task_type": "preprocessing", "examples": examples})
    approved_path = tmp_path / "approved.json"
    approved_path.write_text(json.dumps(approved), encoding="utf-8")
    data = tmp_path / "data"
    write_preprocessing_sft_dataset(approved, data, data_class="synthetic-fixture")
    store = tmp_path / "models"
    base = store / "base"
    base.mkdir(parents=True)
    gemma = target == "gemma4_e2b_qat_q4"
    architecture = "Gemma4ForConditionalGeneration" if gemma else "Qwen3_5ForConditionalGeneration"
    (base / "config.json").write_text(json.dumps({"architectures": [architecture]}),
                                      encoding="utf-8")
    revision = "a" * 40
    run = {"schema_version": 1, "name": "synthetic-research", "task_type": "preprocessing_sft",
           "data_class": "synthetic-fixture",
           "base_model": str(base), "revision": revision, "train_file": str(data / "train.jsonl"),
           "evaluation_file": str(data / "dev.jsonl"), "output_dir": str(store / "research"),
           "system_prompt": "Return grounded JSON.",
           "output_schema": {"type": "object", "required": ["purpose"], "properties": {"purpose": {"type": "string"}}},
           "approved_manifest_sha256": hashlib.sha256(approved_path.read_bytes()).hexdigest(),
           "preprocessing_target": {"model_family": "gemma4-e2b" if gemma else "qwen3.5-4b",
                                    "deployment_quantization": "QAT-Q4_0" if gemma else "Q4_K_M",
                                    "base_model_revision": revision, "base_tree_sha256": base_snapshot_digest(base)},
           "training": {"device": "cuda", "quantization": "4bit", "epoch_checkpoints": True, "seed": 17}}
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    return run_path, approved_path, store


def test_research_dispatch_binds_export_and_requires_admission(tmp_path):
    run_path, approved, store = fixture(tmp_path)
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite3"))
    calls = []

    def fake_train(path, *, allow_model_download, gpu_admission_check, input_pins, approved_manifest_path):
        assert path == str(run_path) and not allow_model_download and gpu_admission_check()
        assert approved_manifest_path == str(approved)
        calls.append(input_pins)
        output = store / "research"
        output.mkdir()
        (output / "adapter_model.safetensors").write_bytes(b"synthetic fixture")
        (output / "adapter_config.json").write_text("{}", encoding="utf-8")
        return {"task_type": "preprocessing_sft", "run_manifest_sha256": input_pins["manifest"],
                "train_sha256": input_pins["train"], "evaluation_sha256": input_pins["evaluation"],
                "base_revision": "a" * 40, "adapter_path": str(output), "adapter_sha256": artifact_sha256_map(output)}

    recipe = register_preprocessing_research(orchestrator, target="qwen35_4b_q4_dflash2",
        run_manifest_path=run_path, approved_manifest_path=approved, model_store=store,
        admit=lambda _: True, train=fake_train)
    orchestrator.enqueue("research", recipe, recipe["run_manifest_sha256"])
    result = orchestrator.run("research", admit=lambda _: True)
    assert result["activation"] == "not_performed" and len(calls) == 1
    assert orchestrator.run("research", admit=lambda _: True)["reused"]
    assert len(calls) == 1


def test_research_rejects_re_pinned_but_unsealed_approved_manifest(tmp_path):
    run, approved, store = fixture(tmp_path)
    data = json.loads(approved.read_text())
    data["examples"][0]["sample"]["input"]["source"] += " changed"
    approved.write_text(json.dumps(data), encoding="utf-8")
    config = json.loads(run.read_text())
    config["approved_manifest_sha256"] = hashlib.sha256(approved.read_bytes()).hexdigest()
    run.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="seal mismatch"):
        preprocessing_research_contract(run, approved, target="qwen35_4b_q4_dflash2", model_store=store)


def test_gemma_cannot_use_qwen_qlora_research(tmp_path):
    run_path, approved, store = fixture(tmp_path, target="gemma4_e2b_qat_q4")
    with pytest.raises(ValueError, match="Gemma QAT"):
        preprocessing_research_contract(run_path, approved, target="gemma4_e2b_qat_q4", model_store=store)
    with pytest.raises(ValueError, match="target"):
        preprocessing_research_contract(run_path, approved, target="qwen35_4b_q4_dflash2", model_store=store)


def test_synthetic_data_cannot_be_reclassified(tmp_path):
    run_path, approved, store = fixture(tmp_path)
    run = json.loads(run_path.read_text(encoding="utf-8"))
    run["data_class"] = "operator-reviewed-local"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    with pytest.raises(ValueError, match="synthetic data"):
        preprocessing_research_contract(run_path, approved, target="qwen35_4b_q4_dflash2", model_store=store)


def test_changed_export_and_wrong_base_are_rejected(tmp_path):
    run_path, approved, store = fixture(tmp_path)
    run = json.loads(run_path.read_text(encoding="utf-8"))
    from pathlib import Path
    Path(run["train_file"]).write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="approved export"):
        preprocessing_research_contract(run_path, approved, target="qwen35_4b_q4_dflash2", model_store=store)
    run["preprocessing_target"]["model_family"] = "gemma4-e2b"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    with pytest.raises(ValueError, match="target"):
        preprocessing_research_contract(run_path, approved, target="qwen35_4b_q4_dflash2", model_store=store)


def test_resume_requires_exact_checkpoint_and_forwards_it(tmp_path):
    run_path, approved, store = fixture(tmp_path)
    checkpoint = store / "research" / ".checkpoints" / "epoch-000001"
    checkpoint.mkdir(parents=True)
    metadata = checkpoint / "checkpoint.json"
    metadata.write_text('{"epoch":1}', encoding="utf-8")
    digest = hashlib.sha256(metadata.read_bytes()).hexdigest()
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite3"))
    calls = []

    def worker(_path, **kwargs):
        calls.append(kwargs["resume_from"])
        raise RuntimeError("fixture worker reached")

    recipe = register_preprocessing_research(orchestrator, target="qwen35_4b_q4_dflash2",
        run_manifest_path=run_path, approved_manifest_path=approved, model_store=store,
        admit=lambda _: True, train=worker, resume_from=checkpoint, checkpoint_sha256=digest)
    orchestrator.enqueue("resume", recipe, recipe["run_manifest_sha256"])
    with pytest.raises(RuntimeError, match="fixture worker reached"):
        orchestrator.run("resume", admit=lambda _: True)
    assert calls == [str(checkpoint)]
    metadata.write_text('{"epoch":2}', encoding="utf-8")
    orchestrator.enqueue("changed", recipe, recipe["run_manifest_sha256"])
    with pytest.raises(ValueError, match="checkpoint identity changed"):
        orchestrator.run("changed", admit=lambda _: True)
    assert len(calls) == 1


def test_admission_denial_never_calls_worker(tmp_path):
    run_path, approved, store = fixture(tmp_path)
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite3"))
    recipe = register_preprocessing_research(orchestrator, target="qwen35_4b_q4_dflash2",
        run_manifest_path=run_path, approved_manifest_path=approved, model_store=store,
        admit=lambda _: False, train=lambda *a, **k: pytest.fail("worker must not run"))
    orchestrator.enqueue("research", recipe, recipe["run_manifest_sha256"])
    with pytest.raises(RuntimeError, match="admission denied"):
        orchestrator.run("research", admit=lambda _: True)
    assert not (store / "research").exists()
