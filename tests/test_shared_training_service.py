import json

import hashlib

import pytest


def _seal(manifest):
    manifest["schema_version"] = 1
    manifest.pop("sha256", None)
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    manifest["sha256"] = hashlib.sha256(raw).hexdigest()
    return manifest

from file_card_fixture import CONTRACT, file_card_response
from local_ai_hub.preprocess import FILE_CARD_GENERATION_SCHEMA
from local_ai_hub.teacher_independent_review import _digest
from tools.model_training.artifact_identity import sha256_file
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.pipeline_export import write_preprocessing_sft_dataset
from tools.model_training.shared_training_service import SharedTrainingService, enqueue_shared_preprocessing


@pytest.fixture
def job(tmp_path):
    store = tmp_path / "models"
    base = store / "base"
    base.mkdir(parents=True)
    (base / "model.fixture").write_bytes(b"base")
    examples = []
    for split in ("train", "dev", "test"):
        source = f"Synthetic {split} module defines a field."
        card = file_card_response(source)
        proposal = {
            "schema_version": 1,
            "example_id": split,
            "task": "preprocessing",
            "input": {"source": source, "contract_version": CONTRACT},
            "raw_output": "synthetic raw output",
            "ideal_output": card["ideal_output"],
            "label": card["label"],
            "reason": "Synthetic source checked.",
            "confidence": 0.9,
            "teacher": {"model": "fixture-teacher", "revision": "fixture-r1"},
            "evidence": card["evidence"],
        }
        proposal_sha256 = _digest(proposal)
        examples.append({"record_id": split, "group_id": split, "split": split,
            "sample": {"input": {"source": source, "contract_version": CONTRACT},
                       "contract_version": CONTRACT, "model_version": "fixture",
                       "provenance": {"source": "synthetic-fixture"}},
            "events": [{"stage": "candidate", "task": "preprocessing", "proposal_schema_version": 1,
                "input": {"source": source, "contract_version": CONTRACT},
                "raw_output": "synthetic raw output", "reason": "Synthetic source checked.",
                "teacher_verified": True, "validator_version": "fixture-v1",
                "teacher": {"model": "fixture-teacher", "revision": "fixture-r1"}, "confidence": .9,
                **card},
                {"stage": "approved", "reviewer": "fixture", "reason": "Synthetic source checked.",
                 "label": card["ideal_output"], "decision": "primary", "human_approved": True,
                 "approved_proposal": proposal,
                 "review_receipt": {"status": "agreement", "proposal_sha256": [proposal_sha256, proposal_sha256]}}]})
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps(_seal({"task_type": "preprocessing", "examples": examples})), encoding="utf-8")
    splits = tmp_path / "splits"
    write_preprocessing_sft_dataset(json.loads(approved.read_text()), splits, data_class="synthetic-fixture")
    manifest = tmp_path / "run.json"
    manifest.write_text(json.dumps({"schema_version": 1, "name": "fixture", "task_type": "preprocessing_sft",
        "base_model": str(base), "revision": "a" * 40, "train_file": str(splits / "train.jsonl"),
        "evaluation_file": str(splits / "dev.jsonl"), "output_dir": str(store / "output"),
        "system_prompt": "Return JSON", "output_schema": FILE_CARD_GENERATION_SCHEMA,
        "approved_manifest_sha256": sha256_file(approved),
        "preprocessing_target": {"model_family": "qwen3.5-4b", "base_model": "Qwen/Qwen3.5-4B",
            "deployment_quantization": "Q4_K_M", "base_model_revision": "a" * 40,
            "base_snapshot_sha256": base_snapshot_digest(base)},
        "training": {"device": "cuda", "quantization": "4bit", "epoch_checkpoints": True,
                     "data_class": "synthetic-fixture"}}), encoding="utf-8")
    return store, manifest, approved, splits


def test_nomic_reused_job_checks_model_tree_after_restart(tmp_path, monkeypatch):
    from tools.model_training.nomic_training_runner import _tree_fingerprint
    from tools.model_training.orchestrator_adapters import NOMIC_TRAINING_TASK

    store = tmp_path / "models"
    dataset = tmp_path / "triplets.jsonl"
    dataset.write_text("synthetic fixture", encoding="utf-8")
    dataset_sha = sha256_file(dataset)
    manifest = tmp_path / "run.json"
    manifest.write_text(json.dumps({"dataset_input": {"sha256": dataset_sha},
                                    "data_class": "synthetic-fixture",
                                    "base_model_revision": "a" * 40}), encoding="utf-8")
    manifest_sha = sha256_file(manifest)
    run_id = hashlib.sha256((manifest_sha + dataset_sha).encode()).hexdigest()
    directory = store / "local-ai-hub" / "trained" / "nomic-v2-moe" / run_id
    model = directory / "final_model"
    model.mkdir(parents=True)
    (model / "weights.fixture").write_bytes(b"synthetic weights")
    digest, count = _tree_fingerprint(model)
    receipt = {"task_type": NOMIC_TRAINING_TASK, "activated": False, "run_manifest_sha256": manifest_sha,
               "dataset_sha256": dataset_sha, "base_model_revision": "a" * 40,
               "model_tree_sha256": digest, "model_file_count": count}
    (directory / "training_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    database = tmp_path / "pipeline.sqlite3"
    service = SharedTrainingService(database, admit=lambda _: True, model_store=store)
    approved = tmp_path / "approved.json"
    approved.write_text("synthetic", encoding="utf-8")
    monkeypatch.setattr("tools.model_training.pipeline_nomic_export.validate_nomic_training_approval",
                        lambda *_: approved)
    service.orchestrator._trainers[NOMIC_TRAINING_TASK] = lambda _: {"training_receipt": receipt}
    service.orchestrator.enqueue("fixture", {"trainer": NOMIC_TRAINING_TASK, "run_manifest_path": str(manifest),
        "approved_manifest_path": str(approved), "dataset_path": str(dataset), "dataset_sha256": dataset_sha,
        "base_model_revision": "a" * 40}, manifest_sha)
    assert service.run("fixture")["state"] == "complete"
    restarted = SharedTrainingService(database, admit=lambda _: False, model_store=store)
    assert restarted.run("fixture")["reused"] is True

    def reject_approval(*_):
        raise ValueError("approval changed")

    with monkeypatch.context() as patch:
        patch.setattr("tools.model_training.pipeline_nomic_export.validate_nomic_training_approval", reject_approval)
        with pytest.raises(ValueError, match="approval changed"):
            restarted.run("fixture")
    (model / "weights.fixture").write_bytes(b"changed")
    with pytest.raises(ValueError, match="fingerprint changed"):
        restarted.run("fixture")


def test_gemma_reused_job_rechecks_persisted_artifacts_after_restart(tmp_path):
    from tools.model_training.shared_training_service import GEMMA_TRAINER

    store = tmp_path / "models"
    output = store / "result-output"
    adapter = output / "result" / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "qat_adapter.safetensors").write_bytes(b"synthetic adapter")
    (adapter / "qat_config.json").write_text("{}", encoding="utf-8")
    settings = {"rank": 2, "alpha": 4, "epochs": 1, "learning_rate": .001,
                "accumulation": 1, "max_length": 16, "seed": 1}
    training = {**settings, "gradient_accumulation_steps": settings["accumulation"], "data_class": "synthetic-fixture"}
    training.pop("accumulation")
    identity = {**settings, "base_model": "google/gemma-4-E2B-it", "base_sha256": "c" * 64,
                "base_revision": "a" * 40, "approved_sha256": "b" * 64, "data_class": "synthetic-fixture"}
    receipt = {"schema": "gemma_q4_0_qat_training.v1", "identity": identity, "qualified": False,
               "activated": False, "holdout_used_for_training": False,
               "adapter_sha256": sha256_file(adapter / "qat_adapter.safetensors"),
               "adapter_config_sha256": sha256_file(adapter / "qat_config.json")}
    (output / "result" / "training_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    manifest = tmp_path / "run.json"
    manifest.write_text(json.dumps({"output_dir": str(output), "approved_manifest_sha256": "b" * 64,
        "preprocessing_target": {"base_snapshot_sha256": "c" * 64, "base_model_revision": "a" * 40},
        "training": training}), encoding="utf-8")
    database = tmp_path / "pipeline.sqlite3"
    service = SharedTrainingService(database, admit=lambda _: True, model_store=store)
    service.orchestrator._trainers[GEMMA_TRAINER] = lambda _: receipt
    service.orchestrator.enqueue("fixture", {"trainer": GEMMA_TRAINER, "run_manifest_path": str(manifest)},
                                 sha256_file(manifest))
    assert service.run("fixture")["state"] == "complete"
    restarted = SharedTrainingService(database, admit=lambda _: False, model_store=store)
    assert restarted.run("fixture")["reused"] is True
    original = manifest.read_bytes()
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="identity mismatch"):
        restarted.run("fixture")
    manifest.write_bytes(original)
    (adapter / "qat_config.json").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="adapter differs"):
        restarted.run("fixture")


def test_gemma_preflight_rejects_bad_recipe_before_queue(job):
    from tools.model_training.shared_training_service import validate_gemma_shared_job

    store, manifest, approved, _ = job
    config = json.loads(manifest.read_text())
    config["preprocessing_target"].update(model_family="gemma4-e2b", base_model="google/gemma-4-E2B-it",
                                         deployment_quantization="QAT-Q4_0")
    config["training"].update(rank=8, alpha=16, epochs=1, learning_rate=.001,
                              gradient_accumulation_steps=1, max_length=128, seed=17)
    manifest.write_text(json.dumps(config), encoding="utf-8")
    pins = validate_gemma_shared_job(manifest, approved, model_store=store)
    assert pins["manifest"] == sha256_file(manifest)

    class NoQueue:
        def enqueue(self, *args):
            pytest.fail("invalid Gemma recipe reached the queue")

    config["training"]["alpha"] = float("nan")
    manifest.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="QAT training settings"):
        enqueue_shared_preprocessing(NoQueue(), "bad", target="gemma", manifest=manifest,
                                     approved=approved, model_store=store)
    config["training"]["alpha"] = 16
    config["preprocessing_target"]["base_snapshot_sha256"] = "0" * 64
    manifest.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="snapshot identity"):
        enqueue_shared_preprocessing(NoQueue(), "bad", target="gemma", manifest=manifest,
                                     approved=approved, model_store=store)


def test_trainer_validates_the_same_manifest_bytes_it_parses(tmp_path, monkeypatch):
    from pathlib import Path
    from tools.model_training import train

    manifest = tmp_path / "run.json"
    raw = b'{"fixture": true}'
    manifest.write_bytes(raw)
    reads = []
    original_read = Path.read_bytes

    def read_once(path):
        reads.append(path)
        return original_read(path) if len(reads) == 1 else b'{}'

    def validate_snapshot(path, *, manifest_bytes):
        assert path == manifest
        assert manifest_bytes == raw
        raise ValueError("snapshot validated")

    monkeypatch.setattr(Path, "read_bytes", read_once)
    monkeypatch.setattr(train, "load_run_manifest", validate_snapshot)
    with pytest.raises(ValueError, match="snapshot validated"):
        train.train_from_manifest(manifest, input_pins={"manifest": hashlib.sha256(raw).hexdigest()})
    assert reads == [manifest]


def test_gemma_worker_rejects_unsealed_manifest_before_admission(job):
    from tools.model_training.train_gemma_qat import train_gemma_qat

    store, _, approved, _ = job
    data = json.loads(approved.read_text())
    data["examples"][0]["sample"]["input"]["source"] += " changed"
    approved.write_text(json.dumps(data), encoding="utf-8")
    calls = []
    with pytest.raises(ValueError, match="seal mismatch"):
        train_gemma_qat(base=store / "base", base_sha256="a" * 64, base_revision="a" * 40,
                        approved=approved, approved_sha256=sha256_file(approved),
                        output=store / "output", rank=2, alpha=2, epochs=1,
                        learning_rate=.001, accumulation=1, max_length=32, seed=7,
                        data_class="synthetic-fixture", model_store=store,
                        admitted=lambda value: calls.append(value) or True)
    assert calls == []


def test_qwen_rejects_re_pinned_but_unsealed_approved_manifest(job):
    from tools.model_training.shared_training_service import validate_qwen_shared_job

    store, manifest, approved, _ = job
    data = json.loads(approved.read_text())
    data["examples"][0]["sample"]["input"]["source"] += " changed"
    approved.write_text(json.dumps(data), encoding="utf-8")
    config = json.loads(manifest.read_text())
    config["approved_manifest_sha256"] = sha256_file(approved)
    manifest.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="seal mismatch"):
        validate_qwen_shared_job(manifest, approved, model_store=store)


def test_qwen_contract_uses_one_snapshot_per_manifest(job, monkeypatch):
    from pathlib import Path
    from tools.model_training.shared_training_service import validate_qwen_shared_job

    store, manifest, approved, _ = job
    original_read = Path.read_bytes
    reads = {}

    def read_once(path):
        if path in (manifest, approved):
            reads[path] = reads.get(path, 0) + 1
            if reads[path] > 1:
                return b'{}'
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    pins = validate_qwen_shared_job(manifest, approved, model_store=store)
    assert reads == {manifest: 1, approved: 1}
    assert pins["manifest"] == hashlib.sha256(original_read(manifest)).hexdigest()


def test_shared_preprocessing_rejects_reclassified_synthetic_data(job, tmp_path):
    store, manifest, approved, _ = job
    config = json.loads(manifest.read_text())
    config["training"]["data_class"] = "operator-reviewed-local"
    manifest.write_text(json.dumps(config), encoding="utf-8")
    service = SharedTrainingService(tmp_path / "jobs.sqlite", admit=lambda _: True, model_store=store)
    with pytest.raises(ValueError, match="synthetic data"):
        enqueue_shared_preprocessing(service.orchestrator, "invalid", target="qwen", manifest=manifest,
                                     approved=approved, model_store=store)
    assert service.orchestrator.store.get_job("invalid") is None


def test_synthetic_class_requires_explicit_synthetic_provenance(job):
    from tools.model_training.pipeline_export import validate_preprocessing_data_class

    _, _, approved, _ = job
    data = json.loads(approved.read_text())
    data["examples"][0]["sample"]["provenance"]["source"] = "local-repository"
    with pytest.raises(ValueError, match="explicit synthetic provenance"):
        validate_preprocessing_data_class(_seal(data), "synthetic-fixture")


def test_shared_dispatch_pins_approved_data_and_gpu_admission(job, tmp_path, monkeypatch):
    store, manifest, approved, _ = job
    phases = []

    def admit(request):
        phases.append(request["phase"])
        return True

    def train(path, *, allow_model_download, gpu_admission_check, input_pins, resume_from, epoch_callback,
              approved_manifest_path):
        assert callable(epoch_callback)
        assert approved_manifest_path == approved
        assert path == manifest and allow_model_download is False and gpu_admission_check() is True
        assert resume_from is None
        assert input_pins["manifest"] == sha256_file(manifest)
        from tools.model_training.artifact_identity import artifact_sha256_map

        output = store / "output"
        output.mkdir()
        (output / "adapter_model.safetensors").write_bytes(b"synthetic adapter")
        (output / "adapter_config.json").write_text("{}", encoding="utf-8")
        receipt = {"schema": "local-ai-hub-finetune-run-v1", "task_type": "preprocessing_sft",
                   "base_model": str(store / "base"), "adapter_path": str(output),
                   "run_manifest_sha256": input_pins["manifest"], "base_revision": "a" * 40,
                   "train_sha256": input_pins["train"], "evaluation_sha256": input_pins["evaluation"],
                   "adapter_sha256": artifact_sha256_map(output)}
        (output / "training_run.json").write_text(json.dumps(receipt), encoding="utf-8")
        return receipt

    monkeypatch.setattr("tools.model_training.train.train_from_manifest", train)
    service = SharedTrainingService(tmp_path / "jobs.sqlite", admit=admit, model_store=store)
    enqueue_shared_preprocessing(service.orchestrator, "fixture", target="qwen", manifest=manifest,
                                 approved=approved, model_store=store)
    result = service.run("fixture")
    assert result["state"] == "complete" and result["activated"] is False
    assert phases == ["dispatch", "gpu"]
    assert service.run("fixture")["reused"] is True


def test_rejects_split_changed_after_enqueue(job, tmp_path, monkeypatch):
    store, manifest, approved, splits = job
    service = SharedTrainingService(tmp_path / "jobs.sqlite", admit=lambda _: True, model_store=store)
    enqueue_shared_preprocessing(service.orchestrator, "fixture", target="qwen", manifest=manifest,
                                 approved=approved, model_store=store)
    (splits / "train.jsonl").write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr("tools.model_training.train.train_from_manifest", lambda *a, **k: pytest.fail("training started"))
    with pytest.raises(ValueError, match="approved train split"):
        service.run("fixture")


def test_rejects_holdout_group_leak_even_when_train_files_match(job):
    store, manifest, approved, _ = job
    data = json.loads(approved.read_text())
    data["examples"][2]["group_id"] = data["examples"][0]["group_id"]
    approved.write_text(json.dumps(_seal(data)), encoding="utf-8")
    config = json.loads(manifest.read_text())
    config["approved_manifest_sha256"] = sha256_file(approved)
    manifest.write_text(json.dumps(config), encoding="utf-8")
    service = SharedTrainingService(store / "jobs.sqlite", admit=lambda _: True, model_store=store)
    with pytest.raises(ValueError, match="group leaks"):
        enqueue_shared_preprocessing(service.orchestrator, "bad", target="qwen", manifest=manifest,
                                     approved=approved, model_store=store)


def test_qwen_reused_job_revalidates_inputs_and_adapter(job, tmp_path):
    from tools.model_training.artifact_identity import artifact_sha256_map
    from tools.model_training.shared_training_service import QWEN_TRAINER, validate_qwen_shared_job

    store, manifest, approved, _ = job
    pins = validate_qwen_shared_job(manifest, approved, model_store=store)
    output = store / "output"
    output.mkdir()
    (output / "adapter_model.safetensors").write_bytes(b"synthetic adapter")
    (output / "adapter_config.json").write_text("{}", encoding="utf-8")
    receipt = {"schema": "local-ai-hub-finetune-run-v1", "task_type": "preprocessing_sft",
               "base_model": str(store / "base"), "adapter_path": str(output),
               "run_manifest_sha256": pins["manifest"], "base_revision": "a" * 40,
               "train_sha256": pins["train"], "evaluation_sha256": pins["evaluation"],
               "adapter_sha256": artifact_sha256_map(output)}
    (output / "training_run.json").write_text(json.dumps(receipt), encoding="utf-8")
    result = {"run_manifest_sha256": pins["manifest"], "training_receipt": receipt,
              "qualified": False, "activated": False}
    database = tmp_path / "jobs.sqlite"
    service = SharedTrainingService(database, admit=lambda _: True, model_store=store)
    service.orchestrator._trainers[QWEN_TRAINER] = lambda _: result
    enqueue_shared_preprocessing(service.orchestrator, "fixture", target="qwen", manifest=manifest,
                                 approved=approved, model_store=store)
    assert service.run("fixture")["state"] == "complete"
    restarted = SharedTrainingService(database, admit=lambda _: False, model_store=store)
    assert restarted.run("fixture")["reused"] is True
    (output / "adapter_model.safetensors").write_bytes(b"modified")
    with pytest.raises(ValueError, match="adapter differs"):
        restarted.run("fixture")
    (output / "adapter_model.safetensors").write_bytes(b"synthetic adapter")
    (output / "training_run.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="receipt differs"):
        restarted.run("fixture")


def test_qwen_does_not_complete_with_unverifiable_training_result(job, tmp_path, monkeypatch):
    store, manifest, approved, _ = job
    monkeypatch.setattr("tools.model_training.train.train_from_manifest", lambda *a, **k: {"invalid": True})
    service = SharedTrainingService(tmp_path / "jobs.sqlite", admit=lambda _: True, model_store=store)
    enqueue_shared_preprocessing(service.orchestrator, "fixture", target="qwen", manifest=manifest,
                                 approved=approved, model_store=store)
    with pytest.raises(ValueError, match="receipt identity changed"):
        service.run("fixture")
    assert service.orchestrator.store.get_job("fixture")["state"] == "failed"


@pytest.mark.parametrize("tamper", [False, True])
def test_nomic_first_completion_verifies_persisted_model(tmp_path, monkeypatch, tamper):
    from tools.model_training.nomic_training_runner import _tree_fingerprint
    from tools.model_training.orchestrator_adapters import enqueue_nomic_contrastive

    store = tmp_path / "models"
    dataset = tmp_path / "triplets.jsonl"
    dataset.write_text("synthetic\nsynthetic\nsynthetic\n", encoding="utf-8")
    dataset_sha = sha256_file(dataset)
    body = {"schema": "nomic_v2_moe_training_manifest.v1", "data_class": "synthetic-fixture",
            "base_model": "nomic-ai/nomic-embed-text-v2-moe",
            "base_model_revision": "a" * 40, "dataset_input": {"sha256": dataset_sha, "row_count": 3},
            "dataset_validation": {"valid": True, "disjoint_checks_passed": True,
                                   "counts": {"train": 1, "validation": 1, "holdout": 1}}}
    manifest = tmp_path / "run.json"
    manifest.write_text(json.dumps({**body, "manifest_sha256": hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()}),
        encoding="utf-8")
    approved = tmp_path / "approved.json"
    approved.write_text("synthetic", encoding="utf-8")
    monkeypatch.setattr("tools.model_training.pipeline_nomic_export.validate_nomic_training_approval",
                        lambda *_: approved)
    manifest_sha = sha256_file(manifest)
    run_id = hashlib.sha256((manifest_sha + dataset_sha).encode()).hexdigest()
    directory = store / "local-ai-hub" / "trained" / "nomic-v2-moe" / run_id

    def train(*args, **kwargs):
        model = directory / "final_model"
        model.mkdir(parents=True)
        weights = model / "weights.fixture"
        weights.write_bytes(b"synthetic")
        digest, count = _tree_fingerprint(model)
        receipt = {"task_type": "embedding_nomic_contrastive", "activated": False,
                   "run_manifest_sha256": manifest_sha, "dataset_sha256": dataset_sha,
                   "base_model_revision": "a" * 40, "model_tree_sha256": digest, "model_file_count": count}
        (directory / "training_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        if tamper:
            weights.write_bytes(b"changed")
        return receipt

    monkeypatch.setattr("tools.model_training.nomic_training_runner.make_local_nomic_trainer", lambda **_: train)
    service = SharedTrainingService(tmp_path / "jobs.sqlite", admit=lambda _: True, model_store=store)
    enqueue_nomic_contrastive(service.orchestrator, "fixture", manifest, dataset_path=dataset,
                              approved_manifest_path=approved)
    if tamper:
        with pytest.raises(ValueError, match="fingerprint changed"):
            service.run("fixture")
        assert service.orchestrator.store.get_job("fixture")["state"] == "failed"
    else:
        assert service.run("fixture")["state"] == "complete"
        assert service.run("fixture")["reused"] is True
