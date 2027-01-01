from __future__ import annotations

import copy
import hashlib
import json

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training import train_decision_classical
from tools.model_training.orchestrator_adapters import (
    enqueue_classical_decision,
    register_classical_decision_trainer,
    run_classical_decision,
)
from tools.model_training.train_decision_classical import (
    orchestrator_adapter,
    train_manifest,
    write_artifact,
    write_report,
)


def test_variable_legal_masks_are_used_for_training_and_evaluation():
    rows = [
        {"features": {"signal": 1.0}, "label": "a", "legal_options": ["a", "b"]},
        {"features": {"signal": -1.0}, "label": "b", "legal_options": ["b", "a"]},
    ]
    bias, weights = train_decision_classical._fit(rows, ["a", "b", "forbidden"], seed=1, epochs=20)
    assert bias["forbidden"] == 0
    assert weights["signal"].get("forbidden", 0) == 0
    bias["forbidden"] = 1000
    metrics = train_decision_classical._metrics(rows, bias, weights, ["a", "b", "forbidden"], 1, 0, 0)
    assert metrics["accuracy_all"] == 1
    calibration = train_decision_classical._calibration_metrics(rows, bias, weights, ["a", "b", "forbidden"], 1)
    assert calibration["multiclass_brier"] < 1
    temperature, minimum, _ = train_decision_classical._dev_thresholds(rows, bias, weights, ["a", "b", "forbidden"])
    assert temperature > 0 and 0 <= minimum <= 1


def test_manifest_accepts_different_masks_but_rejects_unseen_heldout_options():
    manifest = _manifest()
    for row in manifest["examples"][::4]:
        row["sample"]["allowed_options"].append("extended")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = train_decision_classical._sha256(train_decision_classical._canonical(body))
    rows, options, _ = train_decision_classical._validated_rows(manifest, "context_budget")
    assert options == ["compact", "extended", "standard"]
    assert {len(row["legal_options"]) for row in rows} == {2, 3}
    manifest["examples"][-1]["sample"]["allowed_options"].append("unseen")
    manifest["sha256"] = train_decision_classical._sha256(train_decision_classical._canonical(body))
    with pytest.raises(ValueError, match="not present in training"):
        train_decision_classical._validated_rows(manifest, "context_budget")


def test_masked_tfidf_and_typed_artifacts_share_runtime_legal_contract():
    from tools.model_training.train_decision_tfidf import train

    manifest = _manifest()
    for index, row in enumerate(manifest["examples"]):
        row["sample"]["input"]["text"] = f"context request {index} {row['events'][0]['label']}"
        if index % 4 == 0:
            row["sample"]["allowed_options"].append("extended")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = train_decision_classical._sha256(train_decision_classical._canonical(body))
    typed, _ = train_manifest(manifest, role="context_budget")
    text, _ = train(manifest, role="context_budget")
    for artifact, features in ((typed, manifest["examples"][0]["sample"]["input"]["features"]),
                               (text, {"text": manifest["examples"][0]["sample"]["input"]["text"]})):
        prediction = LinearDecisionModel.from_dict(artifact).predict(features, ["compact", "standard"])
        assert prediction.suggestion in (None, "compact", "standard")


def _manifest() -> dict:
    rows = []
    for split, start in (("train", 0), ("dev", 20), ("test", 40)):
        for offset in range(8):
            index = start + offset
            label = "compact" if index % 2 == 0 else "standard"
            rows.append({
                "record_id": f"record-{index}",
                "group_id": f"independent-group-{index}",
                "split": split,
                "task_types": ["context_budget"],
                "sample": {
                    "role": "context_budget",
                    "input": {"features": {
                        "tokens": 500 + index * 10 if label == "compact" else 6000 + index * 10,
                        "pressure": "high" if label == "compact" else "low",
                    }},
                    "allowed_options": ["compact", "standard"],
                    "contract_version": "laya-decision-v1",
                    "provenance": {"source": "synthetic-fixture", "event": str(index)},
                },
                "events": [{"stage": "approved", "reviewer": "reviewer-1",
                            "reason": "verified expected result", "label": label,
                            "human_approved": True, "decision": "human_approved"}],
            })
    body = {"schema_version": 1, "task_type": "context_budget", "examples": rows}
    body["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    return body


def _resign(manifest: dict) -> None:
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def test_shared_orchestrator_runs_bound_decision_trainer_without_persisting_rows(tmp_path):
    manifest = _manifest()
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    trainer_id = "decision_classical"
    orchestrator.register(trainer_id, orchestrator_adapter(
        manifest,
        role="context_budget",
        artifact_path=tmp_path / "candidate.json",
        report_path=tmp_path / "training-report.json",
        output_root=tmp_path,
        model_store_root=tmp_path,
    ))
    recipe = {
        "trainer": trainer_id, "kind": trainer_id,
        "role": "context_budget", "seed": 17, "trainer_version": 1,
    }
    queued = orchestrator.enqueue("decision-cpu-fixture", recipe, manifest["sha256"])

    receipt = orchestrator.run("decision-cpu-fixture", admit=lambda _recipe: True)
    stored = store.get_job("decision-cpu-fixture")

    assert queued["state"] == "queued"
    assert receipt["state"] == "complete"
    assert receipt["dataset_manifest_sha256"] == manifest["sha256"]
    assert receipt["qualification"] == "training_only_not_qualified"
    assert receipt["activation"] == "not_performed"
    assert "examples" not in stored["checkpoint"]
    assert "record-0" not in json.dumps(stored["checkpoint"])
    assert json.loads((tmp_path / "candidate.json").read_text())["role"] == "context_budget"
    assert json.loads((tmp_path / "training-report.json").read_text())["activation"] == "not_performed"
    assert orchestrator.run("decision-cpu-fixture")["reused"] is True


def test_shared_adapter_runs_decision_through_sealed_queue_and_cpu_admission(tmp_path):
    manifest = _manifest()
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    register_classical_decision_trainer(
        orchestrator,
        manifest=manifest,
        role="context_budget",
        artifact_path=tmp_path / "candidate.json",
        report_path=tmp_path / "training-report.json",
        output_root=tmp_path,
        model_store_root=tmp_path,
    )
    queued = enqueue_classical_decision(
        orchestrator, "decision-role-adapter", manifest, role="context_budget",
    )

    with pytest.raises(ValueError, match="explicit resource admission"):
        run_classical_decision(orchestrator, "decision-role-adapter", admit=None)
    assert store.get_job("decision-role-adapter")["state"] == "queued"

    result = run_classical_decision(
        orchestrator, "decision-role-adapter", admit=lambda _recipe: True,
    )

    assert queued["state"] == "queued"
    assert result["state"] == "complete"
    assert result["qualification"] == "training_only_not_qualified"
    assert result["activation"] == "not_performed"
    assert "examples" not in store.get_job("decision-role-adapter")["checkpoint"]


def test_shared_decision_enqueue_rejects_manifest_tampering(tmp_path):
    manifest = _manifest()
    manifest["examples"][0]["events"][0]["label"] = "changed-after-review"
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite"))

    with pytest.raises(ValueError, match="SHA-256 seal is invalid"):
        enqueue_classical_decision(orchestrator, "tampered-decision", manifest, role="context_budget")

    assert orchestrator.store.get_job("tampered-decision") is None


def test_shared_orchestrator_retries_after_partial_decision_output_write(tmp_path, monkeypatch):
    import tools.model_training.train_decision_classical as trainer_module

    manifest = _manifest()
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    artifact_path = tmp_path / "candidate.json"
    report_path = tmp_path / "training-report.json"
    orchestrator.register("decision_classical", trainer_module.orchestrator_adapter(
        manifest,
        role="context_budget",
        artifact_path=artifact_path,
        report_path=report_path,
        output_root=tmp_path,
        model_store_root=tmp_path,
    ))
    recipe = {
        "trainer": "decision_classical", "kind": "decision_classical",
        "role": "context_budget", "seed": 17, "trainer_version": 1,
    }
    orchestrator.enqueue("decision-cpu-retry", recipe, manifest["sha256"])
    original_write_report = trainer_module.write_report

    def fail_once(*_args, **_kwargs):
        raise OSError("synthetic report write interruption")

    monkeypatch.setattr(trainer_module, "write_report", fail_once)
    with pytest.raises(OSError, match="synthetic report write interruption"):
        orchestrator.run("decision-cpu-retry", admit=lambda _recipe: True)
    assert store.get_job("decision-cpu-retry")["state"] == "failed"
    assert artifact_path.exists()
    assert not report_path.exists()

    monkeypatch.setattr(trainer_module, "write_report", original_write_report)
    failed = store.get_job("decision-cpu-retry")
    orchestrator.resume("decision-cpu-retry", expected_revision=failed["revision"])
    receipt = orchestrator.run("decision-cpu-retry", admit=lambda _recipe: True)

    assert receipt["state"] == "complete"
    assert report_path.exists()
    assert receipt["activation"] == "not_performed"


def test_rejects_identical_decision_features_across_grouped_splits():
    manifest = _manifest()
    train_sample = next(row["sample"] for row in manifest["examples"] if row["split"] == "train")
    test_row = next(row for row in manifest["examples"] if row["split"] == "test")
    test_row["sample"] = copy.deepcopy(train_sample)
    _resign(manifest)

    with pytest.raises(ValueError, match="identical decision features cross dataset splits"):
        train_manifest(manifest, role="context_budget")


def test_rejects_near_duplicate_typed_features_across_splits():
    manifest = _manifest()
    train_sample = next(row["sample"] for row in manifest["examples"] if row["split"] == "train")
    test_row = next(row for row in manifest["examples"] if row["split"] == "test")
    test_row["sample"] = copy.deepcopy(train_sample)
    test_row["sample"]["input"]["features"]["tokens"] = 500.1
    _resign(manifest)

    with pytest.raises(ValueError, match="near-duplicate decision features cross dataset splits"):
        train_manifest(manifest, role="context_budget")


def test_trains_matching_runtime_artifact_and_reports_only_final_test_metrics():
    artifact, report = train_manifest(_manifest(), role="context_budget", seed=17)
    model = LinearDecisionModel(artifact)
    assert model.predict({"tokens": 400, "pressure": "high"}, artifact["options"]).suggestion == "compact"
    assert report["split_counts"] == {"train": 8, "dev": 8, "test": 8}
    assert report["group_counts"] == report["split_counts"]
    assert report["dataset_manifest_sha256"] == _manifest()["sha256"]
    assert report["qualification"] == "training_only_not_qualified"
    assert report["activation"] == "not_performed"
    assert set(report["test"]) == {
        "count", "coverage", "accuracy_all", "selective_accuracy", "macro_f1", "confusion",
        "abstention_examples", "false_acceptance", "false_acceptance_rate", "selective_error_rate",
        "false_accepts", "false_accept_rate",
    }


def test_test_labels_do_not_change_trained_artifact_or_dev_thresholds():
    first = _manifest()
    second = copy.deepcopy(first)
    for row in second["examples"]:
        if row["split"] == "test":
            row["events"][-1]["label"] = "standard" if row["events"][-1]["label"] == "compact" else "compact"
    body = {key: value for key, value in second.items() if key != "sha256"}
    second["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    artifact_a, report_a = train_manifest(first, role="context_budget", seed=19)
    artifact_b, report_b = train_manifest(second, role="context_budget", seed=19)
    assert artifact_a == artifact_b
    assert report_a["dev_tuning"] == report_b["dev_tuning"]
    assert report_a["test"] != report_b["test"]


def test_manifest_requires_human_approved_labels_and_disjoint_groups():
    manifest = _manifest()
    manifest["examples"][0]["events"][-1]["reviewer"] = ""
    _resign(manifest)
    with pytest.raises(ValueError, match="human reviewer"):
        train_manifest(manifest, role="context_budget")

    manifest = _manifest()
    manifest["examples"][0]["group_id"] = manifest["examples"][-1]["group_id"]
    _resign(manifest)
    with pytest.raises(ValueError, match="crosses dataset splits"):
        train_manifest(manifest, role="context_budget")


def test_manifest_digest_and_atomic_no_overwrite_output(tmp_path):
    manifest = _manifest()
    manifest["examples"][0]["sample"]["provenance"]["event"] = "tampered"
    with pytest.raises(ValueError, match="SHA-256"):
        train_manifest(manifest, role="context_budget")

    artifact, _report = train_manifest(_manifest(), role="context_budget")
    path = tmp_path / "candidate.json"
    digest = write_artifact(path, artifact)
    assert digest == hashlib.sha256(json.dumps(
        artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    with pytest.raises(FileExistsError):
        write_artifact(path, artifact)


def test_report_output_is_atomic_no_overwrite_and_stays_unqualified(tmp_path):
    artifact, report = train_manifest(_manifest(), role="context_budget")
    artifact_path = tmp_path / "candidate.json"
    report_path = tmp_path / "candidate.report.json"
    report["artifact_sha256"] = write_artifact(artifact_path, artifact)
    write_report(report_path, report)
    persisted = json.loads(report_path.read_text(encoding="utf-8"))
    assert persisted["artifact_sha256"] == hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    assert persisted["qualification"] == "training_only_not_qualified"
    assert persisted["activation"] == "not_performed"
    with pytest.raises(FileExistsError):
        write_report(report_path, report)


def test_runtime_artifact_limit_checked_before_file_creation(tmp_path):
    path = tmp_path / "too-large.json"
    oversized = {"padding": "x" * (4 * 1024 * 1024)}
    with pytest.raises(ValueError, match="serialized output exceeds"):
        write_artifact(path, oversized)
    assert not path.exists()


def test_multiple_decision_roles_keep_distinct_orchestrator_trainers(tmp_path, monkeypatch):
    def fake_adapter(manifest, *, role, trainer_id, **_kwargs):
        def run(job):
            return {"role": role, "trainer_id": job["recipe"]["trainer"]}
        return run

    monkeypatch.setattr(train_decision_classical, "orchestrator_adapter", fake_adapter)
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    manifests = []
    for role in ("context_budget", "model_route"):
        manifest = _manifest()
        manifest["task_type"] = role
        _resign(manifest)
        manifests.append(manifest)
        register_classical_decision_trainer(
            orchestrator, manifest=manifest, role=role,
            artifact_path=tmp_path / f"{role}.json",
            report_path=tmp_path / f"{role}.report.json",
            output_root=tmp_path,
            model_store_root=tmp_path,
        )
        enqueue_classical_decision(orchestrator, f"job-{role}", manifest, role=role)

    results = [
        run_classical_decision(orchestrator, f"job-{role}", admit=lambda _recipe: True)
        for role in ("context_budget", "model_route")
    ]
    assert [result["role"] for result in results] == ["context_budget", "model_route"]
    assert [result["trainer_id"] for result in results] == [
        "decision_classical:context_budget", "decision_classical:model_route",
    ]


def test_pipeline_cli_keeps_decision_weights_in_model_store(tmp_path, monkeypatch):
    from tools.model_training.pipeline_cli import _run_decision_training

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    store = ModelPipelineStore(state_dir / "pipeline.sqlite")
    manifest = _manifest()
    monkeypatch.setattr(store, "build_manifest", lambda **_kwargs: manifest)

    result = _run_decision_training(
        store, state_dir, task_type="context_budget", job_id="fixture-job", seed=17,
        model_store_root=model_store,
    )

    artifact = model_store / "decision_ml" / "trained" / "context_budget" / f"{manifest['sha256']}.json"
    report = state_dir / "model_training" / "jobs" / "fixture-job" / "training-report.json"
    assert artifact.is_file()
    assert report.is_file()
    assert result["qualification"] == "training_only_not_qualified"
    assert result["activation"] == "not_performed"
    assert not (state_dir / "model_training" / "jobs" / "fixture-job" / "candidate.json").exists()


def test_training_cli_rejects_candidate_outside_canonical_store(tmp_path, monkeypatch):
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    monkeypatch.setattr(train_decision_classical, "MODEL_STORE_ROOT", model_store)
    with pytest.raises(ValueError, match="Decision model output"):
        train_decision_classical.main([
            "--manifest", str(tmp_path / "missing-manifest.json"),
            "--role", "context_budget",
            "--output", str(tmp_path / "outside" / "candidate.json"),
            "--report-output", str(tmp_path / "report.json"),
        ])
