import json
from pathlib import Path

from test_gguf_inspect import write_gguf

import pytest

from tools.model_training.export_nomic_q5 import converter_source_digest
from tools.model_training.artifact_identity import read_pinned_json, sha256_file
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.export_gemma_qat import export_gemma_qat
from tools.model_training.train_gemma_qat import register_gemma_qat_trainer, train_gemma_qat


def test_pinned_json_parses_only_verified_bytes(tmp_path, monkeypatch):
    import hashlib

    path = tmp_path / "approved.json"
    original = b'{"approved": true}'
    digest = hashlib.sha256(original).hexdigest()
    reads = []

    def read_once(self):
        reads.append(self)
        return original if len(reads) == 1 else b'{"approved": false}'

    monkeypatch.setattr(Path, "read_bytes", read_once)
    assert read_pinned_json(path, digest) == {"approved": True}
    assert reads == [path]
    with pytest.raises(ValueError, match="identity mismatch"):
        read_pinned_json(path, digest)


@pytest.fixture
def inputs(tmp_path):
    store = tmp_path / "models"
    base, adapter, sidecars = (store / name for name in ("base", "adapter", "sidecars"))
    for path in (base, adapter, sidecars):
        path.mkdir(parents=True)
    (base / "model.fixture").write_bytes(b"base")
    (adapter / "qat_adapter.safetensors").write_bytes(b"adapter")
    (adapter / "qat_config.json").write_text("{}", encoding="utf-8")
    (sidecars / "tokenizer.json").write_text("{}", encoding="utf-8")
    receipt = store / "receipt.json"
    receipt.write_text(json.dumps({"schema": "gemma_q4_0_qat_training.v1", "qualified": False, "activated": False,
        "identity": {"base_model": "google/gemma-4-E2B-it", "base_revision": "a" * 40,
                     "base_sha256": base_snapshot_digest(base), "data_class": "synthetic-fixture"},
        "adapter_sha256": sha256_file(adapter / "qat_adapter.safetensors"),
        "adapter_config_sha256": sha256_file(adapter / "qat_config.json")}), encoding="utf-8")
    converter, quantizer = tmp_path / "llama" / "convert_hf_to_gguf.py", tmp_path / "quantize.exe"
    converter.parent.mkdir()
    (converter.parent / "conversion").mkdir()
    (converter.parent / "conversion" / "bert.py").write_text("fixture", encoding="utf-8")
    (converter.parent / "gguf-py" / "gguf").mkdir(parents=True)
    (converter.parent / "gguf-py" / "gguf" / "__init__.py").write_text("fixture", encoding="utf-8")
    converter.write_text("fixture", encoding="utf-8")
    quantizer.write_bytes(b"fixture")
    return dict(base=base, adapter=adapter, receipt=receipt, receipt_sha256=sha256_file(receipt), converter=converter,
                converter_sha256=sha256_file(converter), converter_source_sha256=converter_source_digest(converter),
                quantizer=quantizer, quantizer_sha256=sha256_file(quantizer),
                sidecars=sidecars, sidecar_hashes={"tokenizer.json": sha256_file(sidecars / "tokenizer.json")},
                output=store / "exports" / "gemma", model_store=store)


def test_export_bound_to_qat_receipt(inputs, monkeypatch):
    monkeypatch.setattr("tools.model_training.export_gemma_qat._merge_gemma", lambda a, b, c: c.mkdir())

    def run(command, *, check, env):
        assert check and env["CUDA_VISIBLE_DEVICES"] == ""
        path = command[command.index("--outfile") + 1] if "--outfile" in command else command[2]
        if "--outfile" not in command:
            assert command[-1] == "Q4_0"
        if "--outfile" in command:
            Path(path).write_bytes(b"GGUFfixture")
        else:
            write_gguf(Path(path), 2)

    monkeypatch.setattr("tools.model_training.export_gemma_qat.subprocess.run", run)
    assert export_gemma_qat(**inputs)["status"] == "planned"
    result = export_gemma_qat(**inputs, execute=True)
    assert result["data_class"] == "synthetic-fixture" and result["quantization_verified"] is False
    assert not result["qualified"] and not result["activated"]
    assert result["gguf_sha256"] == sha256_file(inputs["output"] / "model-Q4_0.gguf")


def test_rejects_modified_converter_dependency(inputs):
    (inputs["converter"].parent / "conversion" / "bert.py").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="converter source identity changed"):
        export_gemma_qat(**inputs, execute=True)
    assert not inputs["output"].exists()


def test_rejects_modified_adapter(inputs):
    (inputs["adapter"] / "qat_adapter.safetensors").write_bytes(b"modified")
    with pytest.raises(ValueError, match="pinned file"):
        export_gemma_qat(**inputs)


def test_registration_checks_queued_manifest(tmp_path):
    handlers = {}
    class Orchestrator:
        def register(self, name, handler):
            handlers[name] = handler

    name = register_gemma_qat_trainer(Orchestrator(), admitted=lambda _: False)
    manifest = tmp_path / "run.json"
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="pinned file"):
        handlers[name]({"recipe": {"task_type": "preprocessing_sft", "run_manifest_path": str(manifest)},
                        "manifest_sha256": "0" * 64})


def test_training_rejects_unadmitted_work(inputs, monkeypatch, tmp_path):
    approved = tmp_path / "approved.json"
    approved.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("tools.model_training.train_gemma_qat.validate_pipeline_manifest", lambda *_, **__: None)
    monkeypatch.setattr("tools.model_training.train_gemma_qat.validate_preprocessing_data_class", lambda *_: None)
    monkeypatch.setattr("tools.model_training.train_gemma_qat.export_preprocessing_sft_rows", lambda _: {
        split: [{"group_id": split, "source_sha256": split}] for split in ("train", "dev", "test")})
    with pytest.raises(RuntimeError, match="admission"):
        train_gemma_qat(base=inputs["base"], base_sha256=base_snapshot_digest(inputs["base"]), base_revision="a" * 40,
            approved=approved, approved_sha256=sha256_file(approved), output=inputs["output"], rank=2, alpha=4,
            epochs=1, learning_rate=.001, accumulation=1, max_length=16, seed=1, data_class="synthetic-fixture",
            admitted=lambda _: False, model_store=inputs["model_store"])
    assert not inputs["output"].exists()


def test_durable_dispatch_binds_manifest_and_target(tmp_path, monkeypatch):
    from local_ai_hub.model_pipeline import ModelPipelineStore
    from local_ai_hub.training_orchestrator import TrainingOrchestrator

    manifest = tmp_path / "run.json"
    manifest.write_text(json.dumps({"task_type": "preprocessing_sft", "base_model": "local-base", "output_dir": str(tmp_path / "output"),
        "approved_manifest_sha256": "b" * 64, "preprocessing_target": {"model_family": "gemma4-e2b",
            "deployment_quantization": "QAT-Q4_0", "base_model": "google/gemma-4-E2B-it",
            "base_snapshot_sha256": "c" * 64, "base_model_revision": "a" * 40},
        "training": {"rank": 2, "alpha": 4, "epochs": 1, "learning_rate": .001,
            "gradient_accumulation_steps": 1, "max_length": 16, "seed": 1, "data_class": "synthetic-fixture"}}), encoding="utf-8")
    calls = []

    def train(**kwargs):
        calls.append(kwargs)
        output = kwargs["output"] / "result"
        adapter = output / "adapter"
        adapter.mkdir(parents=True)
        (adapter / "qat_adapter.safetensors").write_bytes(b"synthetic adapter")
        (adapter / "qat_config.json").write_text("{}", encoding="utf-8")
        identity = {key: kwargs[key] for key in ("approved_sha256", "base_sha256", "base_revision", "data_class",
                                                "rank", "alpha", "epochs", "learning_rate", "accumulation",
                                                "max_length", "seed")}
        identity["base_model"] = "google/gemma-4-E2B-it"
        receipt = {"schema": "gemma_q4_0_qat_training.v1", "identity": identity, "qualified": False,
                   "activated": False, "holdout_used_for_training": False,
                   "adapter_sha256": sha256_file(adapter / "qat_adapter.safetensors"),
                   "adapter_config_sha256": sha256_file(adapter / "qat_config.json")}
        (output / "training_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        return receipt

    monkeypatch.setattr("tools.model_training.train_gemma_qat.train_gemma_qat", train)
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite"))
    name = register_gemma_qat_trainer(orchestrator, admitted=lambda _: True)
    recipe = {"trainer": name, "task_type": "preprocessing_sft", "run_manifest_path": str(manifest),
              "approved_manifest_path": str(tmp_path / "approved.json")}
    orchestrator.enqueue("synthetic-qat", recipe, sha256_file(manifest))
    result = orchestrator.run("synthetic-qat", admit=lambda _: True)
    assert result["state"] == "complete" and result["qualified"] is False
    assert calls[0]["approved_sha256"] == "b" * 64
    assert orchestrator.run("synthetic-qat")["reused"] is True and len(calls) == 1
    from tools.model_training.gemma_qat_shared_adapter import verify_gemma_receipt

    output = tmp_path / "output"
    receipt = json.loads((output / "result" / "training_receipt.json").read_text())
    (output / "result" / "adapter" / "qat_config.json").write_text("tampered", encoding="utf-8")
    settings = {key: calls[0][key] for key in ("rank", "alpha", "epochs", "learning_rate",
                                             "accumulation", "max_length", "seed")}
    with pytest.raises(ValueError, match="adapter differs"):
        verify_gemma_receipt(receipt, output=output, approved_sha256="b" * 64, base_sha256="c" * 64,
                             base_revision="a" * 40, data_class="synthetic-fixture", settings=settings)
