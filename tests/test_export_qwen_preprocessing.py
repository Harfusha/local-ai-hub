import json
from pathlib import Path

from test_gguf_inspect import write_gguf

import pytest

from tools.model_training.artifact_identity import artifact_sha256_map, sha256_file
from tools.model_training.export_nomic_q5 import converter_source_digest
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.export_qwen_preprocessing import export_qwen_preprocessing


@pytest.fixture
def inputs(tmp_path):
    store = tmp_path / "models"
    base, adapter, sidecars = (store / name for name in ("base", "adapter", "sidecars"))
    for path in (base, adapter, sidecars):
        path.mkdir(parents=True)
    (base / "model.safetensors").write_bytes(b"base fixture")
    (adapter / "adapter_model.safetensors").write_bytes(b"adapter fixture")
    (adapter / "adapter_config.json").write_text("{}", encoding="utf-8")
    (sidecars / "tokenizer.json").write_text("{}", encoding="utf-8")
    run = tmp_path / "run.json"
    run.write_text(json.dumps({"task_type": "preprocessing_sft", "data_class": "synthetic-fixture",
        "base_model": str(base),
        "preprocessing_target": {
        "model_family": "qwen3.5-4b", "base_model_revision": "a" * 40, "deployment_quantization": "Q4_K_M",
        "base_snapshot_sha256": base_snapshot_digest(base),
        "sidecars": [{"name": "tokenizer.json", "sha256": sha256_file(sidecars / "tokenizer.json")}]}}), encoding="utf-8")
    adapter_hashes = artifact_sha256_map(adapter)
    receipt = adapter / "training_run.json"
    receipt.write_text(json.dumps({"task_type": "preprocessing_sft", "base_model": str(base), "adapter_path": str(adapter),
        "base_revision": "a" * 40, "run_manifest_sha256": sha256_file(run), "adapter_sha256": adapter_hashes}), encoding="utf-8")
    converter, quantizer = tmp_path / "llama" / "convert_hf_to_gguf.py", tmp_path / "quantize.exe"
    converter.parent.mkdir()
    (converter.parent / "conversion").mkdir()
    (converter.parent / "conversion" / "bert.py").write_text("fixture", encoding="utf-8")
    (converter.parent / "gguf-py" / "gguf").mkdir(parents=True)
    (converter.parent / "gguf-py" / "gguf" / "__init__.py").write_text("fixture", encoding="utf-8")
    converter.write_text("fixture", encoding="utf-8")
    quantizer.write_bytes(b"fixture")
    return dict(base=base, adapter=adapter, receipt=receipt, receipt_sha256=sha256_file(receipt), run_manifest=run,
                base_tree_sha256=base_snapshot_digest(base), adapter_sha256=adapter_hashes, sidecars=sidecars,
                converter=converter, converter_sha256=sha256_file(converter),
                converter_source_sha256=converter_source_digest(converter), quantizer=quantizer,
                quantizer_sha256=sha256_file(quantizer), output=store / "exports" / "qwen", model_store=store)


def test_rejects_modified_converter_dependency(inputs):
    (inputs["converter"].parent / "conversion" / "bert.py").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="converter source identity changed"):
        export_qwen_preprocessing(**inputs, execute=True)
    assert not inputs["output"].exists()


def test_qwen_export_plan_and_atomic_export(inputs, monkeypatch):
    def merge(base, adapter, destination):
        destination.mkdir()

    def run(command, *, check, env):
        assert check and env["CUDA_VISIBLE_DEVICES"] == "" and env["HF_HUB_OFFLINE"] == "1"
        path = command[command.index("--outfile") + 1] if "--outfile" in command else command[2]
        if "--outfile" in command:
            Path(path).write_bytes(b"GGUFfixture")
        else:
            write_gguf(Path(path), 12)

    monkeypatch.setattr("tools.model_training.export_qwen_preprocessing._merge_qwen", merge)
    monkeypatch.setattr("tools.model_training.export_qwen_preprocessing.subprocess.run", run)
    assert export_qwen_preprocessing(**inputs)["status"] == "planned"
    assert not inputs["output"].exists()
    result = export_qwen_preprocessing(**inputs, execute=True)
    assert result["status"] == "exported_unqualified" and result["draft_compatibility"] == "unverified"
    assert result["qualified"] is False and result["activated"] is False
    assert sha256_file(inputs["output"] / "model-Q4_K_M.gguf") == result["gguf_sha256"]
    assert (inputs["output"] / "sidecars" / "tokenizer.json").read_bytes() == b"{}"
    with pytest.raises(ValueError, match="new directory"):
        export_qwen_preprocessing(**inputs, execute=True)


def test_rejects_changed_adapter_even_if_caller_updates_hashes(inputs):
    (inputs["adapter"] / "adapter_model.safetensors").write_bytes(b"changed")
    inputs["adapter_sha256"] = artifact_sha256_map(inputs["adapter"])
    with pytest.raises(ValueError, match="adapter differs"):
        export_qwen_preprocessing(**inputs)


def test_rejects_changed_sidecar_and_failed_conversion(inputs, monkeypatch):
    sidecar = inputs["sidecars"] / "tokenizer.json"
    sidecar.write_bytes(b"changed")
    with pytest.raises(ValueError, match="pinned file"):
        export_qwen_preprocessing(**inputs)
    sidecar.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("tools.model_training.export_qwen_preprocessing._merge_qwen", lambda *args: None)

    def invalid(command, **kwargs):
        Path(command[command.index("--outfile") + 1]).write_bytes(b"invalid")

    monkeypatch.setattr("tools.model_training.export_qwen_preprocessing.subprocess.run", invalid)
    with pytest.raises(ValueError, match="GGUF"):
        export_qwen_preprocessing(**inputs, execute=True)
    assert not inputs["output"].exists()
