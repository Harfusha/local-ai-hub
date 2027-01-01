import hashlib
import json
from pathlib import Path

from test_gguf_inspect import write_gguf

import pytest

from tools.model_training.export_nomic_q5 import converter_source_digest, export_nomic_q5, verify_nomic_q5_export
from tools.model_training.nomic_training_runner import _tree_fingerprint


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def inputs(tmp_path):
    store = tmp_path / "models"
    run = store / "run"
    checkpoint = run / "final_model"
    checkpoint.mkdir(parents=True)
    (checkpoint / "weights.fixture").write_bytes(b"synthetic checkpoint")
    digest, count = _tree_fingerprint(checkpoint)
    receipt = run / "training_receipt.json"
    receipt.write_text(json.dumps({"task_type": "embedding_nomic_contrastive",
        "data_class": "synthetic-fixture", "teacher_evidence_identity": None,
        "base_model": "nomic-ai/nomic-embed-text-v2-moe", "base_model_revision": "a" * 40,
        "deploy_dimension": 256, "activated": False, "model_tree_sha256": digest,
        "model_file_count": count}), encoding="utf-8")
    converter, quantizer = tmp_path / "llama" / "convert_hf_to_gguf.py", tmp_path / "quantize.exe"
    converter.parent.mkdir()
    (converter.parent / "conversion").mkdir()
    (converter.parent / "conversion" / "bert.py").write_text("fixture", encoding="utf-8")
    (converter.parent / "gguf-py" / "gguf").mkdir(parents=True)
    (converter.parent / "gguf-py" / "gguf" / "__init__.py").write_text("fixture", encoding="utf-8")
    converter.write_text("fixture", encoding="utf-8")
    quantizer.write_bytes(b"fixture")
    return dict(checkpoint=checkpoint, receipt=receipt, receipt_sha256=sha(receipt),
                converter=converter, converter_sha256=sha(converter), quantizer=quantizer,
                quantizer_sha256=sha(quantizer), converter_source_sha256=converter_source_digest(converter),
                output=store / "exports" / "q5", model_store=store)


def test_plan_and_export_are_unqualified(inputs, monkeypatch):
    calls = []

    def run(command, *, check, env):
        assert check and env["HF_HUB_OFFLINE"] == "1"
        calls.append(command)
        target = Path(command[command.index("--outfile") + 1] if "--outfile" in command else command[2])
        if "--outfile" in command:
            target.write_bytes(b"GGUFsynthetic")
        else:
            write_gguf(target, 13, nomic=True)

    monkeypatch.setattr("tools.model_training.export_nomic_q5.subprocess.run", run)
    assert export_nomic_q5(**inputs)["status"] == "planned"
    assert not calls and not inputs["output"].exists()
    result = export_nomic_q5(**inputs, execute=True)
    assert result["status"] == "exported_unqualified"
    assert result["qualified"] is False and result["activated"] is False
    assert result["data_class"] == "synthetic-fixture"
    assert result["teacher_evidence_identity"] is None
    assert result["gguf_sha256"] == sha(inputs["output"] / "model-Q5_K_M.gguf")
    assert len(calls) == 2 and calls[1][-1] == "Q5_K_M"
    assert json.loads((inputs["output"] / "manifest.json").read_text()) == result
    verification = dict(directory=inputs["output"], manifest_sha256=sha(inputs["output"] / "manifest.json"),
                        checkpoint_tree_sha256=result["checkpoint_tree_sha256"], model_store=inputs["model_store"])
    assert verify_nomic_q5_export(**verification) == result
    manifest_path = inputs["output"] / "manifest.json"
    original = manifest_path.read_bytes()
    invalid = {**result, "data_class": "operator-reviewed-local"}
    manifest_path.write_text(json.dumps(invalid), encoding="utf-8")
    with pytest.raises(ValueError, match="teacher evidence identity"):
        verify_nomic_q5_export(**{**verification, "manifest_sha256": sha(manifest_path)})
    manifest_path.write_bytes(original)
    with pytest.raises(ValueError, match="checkpoint contract"):
        verify_nomic_q5_export(**{**verification, "checkpoint_tree_sha256": "0" * 64})
    (inputs["output"] / "model-Q5_K_M.gguf").write_bytes(b"GGUFmodified")
    with pytest.raises(ValueError, match="pinned file"):
        verify_nomic_q5_export(**verification)
    with pytest.raises(ValueError):
        export_nomic_q5(**inputs, execute=True)


def test_rejects_changed_checkpoint_and_tool(inputs):
    source = inputs["converter"].parent / "conversion" / "bert.py"
    source.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="converter source identity changed"):
        export_nomic_q5(**inputs)
    (inputs["checkpoint"] / "weights.fixture").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checkpoint differs"):
        export_nomic_q5(**inputs)
    inputs["converter"].write_bytes(b"changed")
    inputs["checkpoint"].joinpath("weights.fixture").write_bytes(b"synthetic checkpoint")
    with pytest.raises(ValueError, match="pinned file"):
        export_nomic_q5(**inputs)


def test_reviewed_evidence_is_bound_and_invalid_identity_is_rejected(inputs):
    identity = {"schema": "teacher-evidence-identity-v1", "teacher_model": "fixture/teacher",
                "teacher_revision": "a" * 40, "gold_sha256": "1" * 64,
                "policy_sha256": "2" * 64, "evaluation_sha256": "3" * 64,
                "review_sha256": "4" * 64}
    receipt = json.loads(inputs["receipt"].read_text(encoding="utf-8"))
    receipt.update(data_class="operator-reviewed-local", teacher_evidence_identity=identity)
    inputs["receipt"].write_text(json.dumps(receipt), encoding="utf-8")
    inputs["receipt_sha256"] = sha(inputs["receipt"])
    plan = export_nomic_q5(**inputs)
    assert plan["teacher_evidence_identity"] == identity
    assert plan["data_class"] == "operator-reviewed-local"
    receipt["teacher_evidence_identity"]["review_path"] = "private"
    inputs["receipt"].write_text(json.dumps(receipt), encoding="utf-8")
    inputs["receipt_sha256"] = sha(inputs["receipt"])
    with pytest.raises(ValueError, match="teacher evidence identity"):
        export_nomic_q5(**inputs)
    del receipt["teacher_evidence_identity"]
    inputs["receipt"].write_text(json.dumps(receipt), encoding="utf-8")
    inputs["receipt_sha256"] = sha(inputs["receipt"])
    with pytest.raises(ValueError, match="lacks teacher evidence identity"):
        export_nomic_q5(**inputs)


def test_rejects_invalid_conversion_without_publishing(inputs, monkeypatch):
    def run(command, **kwargs):
        Path(command[command.index("--outfile") + 1]).write_bytes(b"invalid")

    monkeypatch.setattr("tools.model_training.export_nomic_q5.subprocess.run", run)
    with pytest.raises(ValueError, match="converter did not produce GGUF"):
        export_nomic_q5(**inputs, execute=True)
    assert not inputs["output"].exists()


def test_rejects_outside_store_and_training_run_output(inputs, tmp_path):
    with pytest.raises(ValueError, match="canonical model store"):
        export_nomic_q5(**{**inputs, "output": tmp_path / "outside"})
    with pytest.raises(ValueError, match="separate"):
        export_nomic_q5(**{**inputs, "output": inputs["receipt"].parent / "export"})
