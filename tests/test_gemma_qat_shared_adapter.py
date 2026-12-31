import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from test_preprocessing_research_adapter import fixture
from tools.model_training.artifact_identity import sha256_file
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.gemma_qat_shared_adapter import register_gemma_qat


def setup(tmp_path):
    _, approved, models = fixture(tmp_path, target="gemma4_e2b_qat_q4")
    base = models / "base"
    args = {"base": base, "base_sha256": base_snapshot_digest(base), "base_revision": "a" * 40,
            "approved": approved, "approved_sha256": sha256_file(approved), "output": models / "qat",
            "settings": {"rank": 4, "alpha": 8, "epochs": 2, "learning_rate": .001,
                         "accumulation": 1, "max_length": 256, "seed": 17},
            "data_class": "synthetic-fixture", "model_store": models}
    return args, TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite3"))


def test_gemma_dispatch_binds_dedicated_qat_receipt(tmp_path):
    args, orchestrator = setup(tmp_path)
    calls = []

    def worker(**kwargs):
        assert kwargs["admitted"]({}) is True
        calls.append(kwargs)
        adapter = kwargs["output"] / "result" / "adapter"
        adapter.mkdir(parents=True)
        (adapter / "qat_adapter.safetensors").write_bytes(b"synthetic")
        (adapter / "qat_config.json").write_text("{}", encoding="utf-8")
        receipt = {"schema": "gemma_q4_0_qat_training.v1", "qualified": False, "activated": False,
                   "holdout_used_for_training": False,
                   "identity": {},
                   "adapter_sha256": sha256_file(adapter / "qat_adapter.safetensors"),
                   "adapter_config_sha256": sha256_file(adapter / "qat_config.json")}
        receipt["identity"] = {"base_model": "google/gemma-4-E2B-it",
            **{key: kwargs[key] for key in ("approved_sha256", "base_sha256", "base_revision", "data_class",
               "rank", "alpha", "epochs", "learning_rate", "accumulation", "max_length", "seed")}}
        (adapter.parent / "training_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        return receipt

    recipe = register_gemma_qat(orchestrator, **args, admit=lambda _: True, train=worker)
    orchestrator.enqueue("qat", recipe, args["approved_sha256"])
    result = orchestrator.run("qat", admit=lambda _: True)
    assert result["activation"] == "not_performed"
    assert result["training_receipt"]["schema"] == "gemma_q4_0_qat_training.v1"
    assert orchestrator.run("qat", admit=lambda _: True)["reused"]
    assert len(calls) == 1


def test_caller_cannot_mutate_registered_recipe(tmp_path):
    args, orchestrator = setup(tmp_path)
    recipe = register_gemma_qat(orchestrator, **args, admit=lambda _: False)
    recipe["settings"]["seed"] = 99
    orchestrator.enqueue("changed", recipe, args["approved_sha256"])
    with pytest.raises(ValueError, match="job identity mismatch"):
        orchestrator.run("changed", admit=lambda _: True)


def test_gemma_denies_unadmitted_and_changed_data(tmp_path):
    args, orchestrator = setup(tmp_path)
    recipe = register_gemma_qat(orchestrator, **args, admit=lambda _: False,
                                train=lambda **_: pytest.fail("worker must not run"))
    orchestrator.enqueue("denied", recipe, args["approved_sha256"])
    with pytest.raises(RuntimeError, match="admission denied"):
        orchestrator.run("denied", admit=lambda _: True)
    args["approved"].write_text(json.dumps({}), encoding="utf-8")
    orchestrator.enqueue("changed", recipe, args["approved_sha256"])
    with pytest.raises(ValueError, match="manifest identity changed"):
        orchestrator.run("changed", admit=lambda _: True)
