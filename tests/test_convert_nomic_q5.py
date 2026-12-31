import hashlib
import json
import struct
import subprocess
from pathlib import Path

import pytest

from tools.model_training.convert_nomic_q5 import convert_nomic_q5, _gguf_metadata, _converter_source_digest
from tools.model_training.nomic_training_runner import _tree_fingerprint


def _gguf(path, file_type):
    def string(value):
        raw = value.encode()
        return struct.pack("<Q", len(raw)) + raw
    data = b"GGUF" + struct.pack("<IQQ", 3, 1, 3)
    data += string("general.architecture") + struct.pack("<I", 8) + string("nomic-bert-moe")
    data += string("general.file_type") + struct.pack("<II", 4, file_type)
    data += string("nomic-bert-moe.embedding_length") + struct.pack("<II", 4, 768)
    data += string("fixture.weight") + struct.pack("<IQIQ", 1, 256, 13 if file_type == 17 else 1, 0)
    data += b"\0" * (-len(data) % 32) + b"\0" * 512
    path.write_bytes(data)


@pytest.fixture
def conversion(tmp_path):
    store = tmp_path / "models"
    checkpoint = store / "run" / "final_model"
    checkpoint.mkdir(parents=True)
    (checkpoint / "weights.fixture").write_bytes(b"synthetic checkpoint")
    digest, count = _tree_fingerprint(checkpoint)
    receipt = {"task_type": "embedding_nomic_contrastive",
               "base_model": "nomic-ai/nomic-embed-text-v2-moe", "base_model_revision": "a" * 40,
               "run_manifest_sha256": "b" * 64, "dataset_sha256": "c" * 64,
               "base_snapshot_tree_sha256": "d" * 64, "activated": False,
               "model_tree_sha256": digest, "model_file_count": count, "deploy_dimension": 256}
    (checkpoint.parent / "training_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    tools = {"architecture": "nomic-bert-moe"}
    for key in ("python", "converter", "quantizer"):
        path = tmp_path / "llama" / "convert_hf_to_gguf.py" if key == "converter" else tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key.encode())
        tools[key] = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    source = tmp_path / "llama"
    (source / "conversion").mkdir()
    (source / "conversion" / "bert.py").write_text("# fixture", encoding="utf-8")
    (source / "gguf-py" / "gguf").mkdir(parents=True)
    (source / "gguf-py" / "gguf" / "__init__.py").write_text("# fixture", encoding="utf-8")
    tools["converter_source_sha256"] = _converter_source_digest(Path(tools["converter"]["path"]))
    return store, checkpoint, store / "converted", tools


def test_offline_conversion_binds_inputs_tools_and_output(conversion):
    store, checkpoint, output, tools = conversion
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        assert kwargs["env"]["CUDA_VISIBLE_DEVICES"] == ""
        if command[0] == tools["python"]["path"]:
            _gguf(Path(command[command.index("--outfile") + 1]), 1)
        else:
            _gguf(Path(command[2]), 17)
        return subprocess.CompletedProcess(command, 0)

    result = convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output,
                              tools=tools, admit=lambda: True, run=run)
    assert len(calls) == 2 and result["activated"] is False
    assert result["qualification"] == "not_assessed"
    assert not (output / "model-f16.gguf").exists()
    _gguf_metadata(output / "model-Q5_K_M.gguf", "nomic-bert-moe", 17)
    assert str(store) not in json.dumps(result)
    with pytest.raises(ValueError, match="new separate"):
        convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output,
                         tools=tools, admit=lambda: True, run=run)


def test_conversion_rejects_unadmitted_changed_tools_and_bad_metadata(conversion):
    store, checkpoint, output, tools = conversion
    with pytest.raises(PermissionError):
        convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output, tools=tools, admit=lambda: False)
    Path(tools["quantizer"]["path"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="tool identity changed"):
        convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output, tools=tools, admit=lambda: True)
    assert not output.exists()


def test_source_changes_and_wrong_architecture_rejected(conversion):
    store, checkpoint, output, tools = conversion
    entry = Path(tools["converter"]["path"])
    cache = entry.parent / "conversion" / "__pycache__"
    cache.mkdir()
    (cache / "bert.pyc").write_bytes(b"ignored")
    assert _converter_source_digest(entry) == tools["converter_source_sha256"]
    (entry.parent / "conversion" / "bert.py").write_text("# changed", encoding="utf-8")
    with pytest.raises(ValueError, match="source identity changed"):
        convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output, tools=tools, admit=lambda: True)
    tools["architecture"] = "bert"
    with pytest.raises(ValueError, match="Nomic MoE"):
        convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output, tools=tools, admit=lambda: True)
    assert not output.exists()
    bad = store / "bad.gguf"
    _gguf(bad, 1)
    with pytest.raises(ValueError, match="quantization"):
        _gguf_metadata(bad, "fixture-bert", 17)


def test_failed_conversion_preserves_partial_without_publishing(conversion):
    store, checkpoint, output, tools = conversion

    def fail(*_args, **_kwargs):
        raise subprocess.CalledProcessError(1, "fixture")

    with pytest.raises(subprocess.CalledProcessError):
        convert_nomic_q5(model_store=store, checkpoint=checkpoint, output=output,
                         tools=tools, admit=lambda: True, run=fail)
    assert not output.exists()
    assert (store / ".converted.conversion-incomplete").is_dir()


def test_q5_metadata_without_q5_tensors_or_payload_is_rejected(tmp_path):
    path = tmp_path / "fixture.gguf"
    _gguf(path, 17)
    raw = path.read_bytes()
    descriptor = struct.pack("<IQIQ", 1, 256, 13, 0)
    path.write_bytes(raw.replace(descriptor, struct.pack("<IQIQ", 1, 256, 1, 0)))
    with pytest.raises(ValueError, match="no Q5_K tensors"):
        _gguf_metadata(path, "nomic-bert-moe", 17)
    path.write_bytes(raw[:-512])
    with pytest.raises(ValueError, match="truncated GGUF tensor data"):
        _gguf_metadata(path, "nomic-bert-moe", 17)
