from __future__ import annotations

import json
import hashlib

import pytest

from tools.model_training.qualification import (
    bind_artifact_identity,
    main as qualification_main,
    measure_cpu_inference,
    qualify_candidate,
    validate_splits,
    write_manifest,
)


def _splits(tmp_path):
    paths = {}
    for name in ("train", "dev", "test"):
        path = tmp_path / f"{name}.jsonl"
        row = {"id": f"{name}-1", "group_id": f"{name}-group", "label": "yes", "source_sha256": hashlib.sha256(name.encode()).hexdigest()}
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        paths[name] = path
    return paths


def _report(digest, *, candidate=False, case_id="test-1"):
    return {
        "model": {"name": "candidate" if candidate else "baseline", "revision": "rev-1", "artifact_sha256": ("b" if candidate else "a") * 64},
        "dataset_sha256": digest,
        "cases": [{"id": case_id, "expected": "yes", "prediction": "yes" if candidate else "no",
                   "confidence": .9 if candidate else .6, "latency_ms": 1.0, "abstained": False}],
    }


def test_qualification_requires_same_heldout_cases_and_recommends_shadow(tmp_path):
    splits = _splits(tmp_path)
    digest = validate_splits(splits)["sha256"]
    result = qualify_candidate(
        role="intent", splits=splits,
        baseline_report=_report(digest), candidate_report=_report(digest, candidate=True),
        thresholds={"accuracy_delta_min": .5, "coverage": 1.0, "false_accepts": 0},
    )
    assert result["recommendation"] == "shadow_candidate"
    assert result["activation"] == "not_performed"
    assert result["schema_version"] == 2
    assert result["activation_eligible"] is False
    assert result["trust_class"] == "local-content-bound-not-cryptographically-authenticated"
    assert len(result["baseline"]["cases"]) == len(result["candidate"]["cases"]) == 1
    assert result["candidate"]["metrics"]["macro_f1"] == 1.0


def test_qualification_rejects_split_group_leakage(tmp_path):
    splits = _splits(tmp_path)
    rows = json.loads((tmp_path / "dev.jsonl").read_text(encoding="utf-8"))
    rows["group_id"] = "train-group"
    (tmp_path / "dev.jsonl").write_text(json.dumps(rows) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="group_id leakage"):
        validate_splits(splits)


def test_qualification_rejects_nonpaired_case_ids(tmp_path):
    splits = _splits(tmp_path)
    digest = validate_splits(splits)["sha256"]
    with pytest.raises(ValueError, match="identical test case IDs"):
        qualify_candidate(role="intent", splits=splits, baseline_report=_report(digest),
                          candidate_report=_report(digest, candidate=True, case_id="other"),
                          thresholds={"accuracy": .5})


def test_qualification_rejects_fabricated_heldout_evidence(tmp_path):
    splits = _splits(tmp_path)
    digest = validate_splits(splits)["sha256"]
    for case_id, expected in (("invented", "yes"), ("test-1", "invented")):
        baseline = _report(digest, case_id=case_id)
        candidate = _report(digest, candidate=True, case_id=case_id)
        baseline["cases"][0]["expected"] = candidate["cases"][0]["expected"] = expected
        with pytest.raises(ValueError, match="test case IDs|expected label"):
            qualify_candidate(role="intent", splits=splits, baseline_report=baseline,
                              candidate_report=candidate, thresholds={"accuracy": .5})


def test_calibration_uses_bin_accuracy_and_requires_complete_measurements(tmp_path):
    splits = _splits(tmp_path)
    test_path = splits["test"]
    rows = [{"id": f"case-{i}", "group_id": f"group-{i}", "label": "yes"} for i in range(2)]
    test_path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    digest = validate_splits(splits)["sha256"]
    report = _report(digest)
    report["cases"] = [
        {"id": "case-0", "expected": "yes", "prediction": "yes", "confidence": .5},
        {"id": "case-1", "expected": "yes", "prediction": "no", "confidence": .5},
    ]
    result = qualify_candidate(role="intent", splits=splits, baseline_report=report,
                               candidate_report=report, thresholds={"ece_10": .01})
    assert result["candidate"]["metrics"]["ece_10"] == 0
    del report["cases"][1]["confidence"]
    with pytest.raises(ValueError, match="unsupported threshold"):
        qualify_candidate(role="intent", splits=splits, baseline_report=report,
                          candidate_report=report, thresholds={"ece_10": .01})


def test_threshold_failure_keeps_baseline(tmp_path):
    splits = _splits(tmp_path)
    digest = validate_splits(splits)["sha256"]
    result = qualify_candidate(role="intent", splits=splits, baseline_report=_report(digest),
                               candidate_report=_report(digest, candidate=True),
                               thresholds={"p95_latency_ms": .5})
    assert result["recommendation"] == "retain_baseline"


def test_cpu_measurement_reports_latency_and_optional_memory():
    report = measure_cpu_inference(lambda number: number + 1, range(4), warmups=1)
    assert report["device"] == "cpu"
    assert report["samples"] == 4
    assert report["p50_latency_ms"] >= 0
    assert isinstance(report["memory"]["available"], bool)


def test_manifest_write_is_atomic_and_refuses_overwrite(tmp_path):
    target = tmp_path / "qualification.json"
    write_manifest(target, {"recommendation": "retain_baseline"})
    assert json.loads(target.read_text(encoding="utf-8"))["recommendation"] == "retain_baseline"
    with pytest.raises(FileExistsError):
        write_manifest(target, {})


def test_qualification_cli_binds_synthetic_evidence_to_exact_artifact(tmp_path, capsys):
    splits = _splits(tmp_path)
    digest = validate_splits(splits)["sha256"]
    artifact_dir = tmp_path / "adapter"
    artifact_dir.mkdir()
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic weights")
    training_run = artifact_dir / "training_run.json"
    training_run.write_text(json.dumps({
        "base_model": "Qwen/Qwen3.5-4B",
        "resolved_model_revision": "a" * 40,
    }), encoding="utf-8")
    candidate_report = _report(digest, candidate=True)
    candidate_report["model"]["artifact_sha256"] = hashlib.sha256(b"synthetic weights").hexdigest()
    config_path = tmp_path / "qualification-input.json"
    config_path.write_text(json.dumps({
        "role": "synthetic-role",
        "splits": {name: path.name for name, path in splits.items()},
        "baseline": _report(digest),
        "candidate": candidate_report,
        "thresholds": {"accuracy_delta_min": 0.5, "coverage": 1.0, "false_accepts": 0},
        "candidate_artifact_dir": "adapter",
        "training_run": "adapter/training_run.json",
    }), encoding="utf-8")
    output_path = tmp_path / "qualification.json"

    assert qualification_main(["--input", str(config_path), "--output", str(output_path)]) == 0
    capsys.readouterr()
    qualification = json.loads(output_path.read_text(encoding="utf-8"))
    assert qualification["recommendation"] == "shadow_candidate"
    assert qualification["activation"] == "not_performed"
    assert qualification["activation_eligible"] is False
    assert qualification["provenance"]["evidence_class"] == "unverified"
    assert qualification["candidate"]["model"]["artifact_sha256"] == hashlib.sha256(b"synthetic weights").hexdigest()
    assert len(qualification["provenance"]["candidate_artifact_bundle_sha256"]) == 64
    assert qualification["provenance"]["training_run_sha256"] == hashlib.sha256(training_run.read_bytes()).hexdigest()
    assert len(qualification["qualification_id"]) == 64


def test_artifact_binding_changes_when_candidate_weights_change(tmp_path):
    artifact_dir = tmp_path / "adapter"
    artifact_dir.mkdir()
    weight_path = artifact_dir / "adapter_model.safetensors"
    weight_path.write_bytes(b"first synthetic weights")
    training_run = artifact_dir / "training_run.json"
    training_run.write_text(json.dumps({
        "base_model": "Qwen/Qwen3.5-4B", "resolved_model_revision": "a" * 40,
    }), encoding="utf-8")
    result = {
        "schema": "local-ai-hub-decision-qualification",
        "schema_version": 2,
        "decision_contract": {"role": "synthetic", "version": None, "legal_options": None},
        "provenance": {"baseline_report_sha256": "1" * 64, "candidate_report_sha256": "2" * 64},
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
        "activation_eligible": False,
        "candidate": {"model": {"artifact_sha256": hashlib.sha256(b"first synthetic weights").hexdigest()}},
    }

    first = bind_artifact_identity(result, artifact_dir, training_run)
    weight_path.write_bytes(b"different synthetic weights")
    changed_result = {
        **result,
        "candidate": {"model": {"artifact_sha256": hashlib.sha256(weight_path.read_bytes()).hexdigest()}},
    }
    second = bind_artifact_identity(changed_result, artifact_dir, training_run)

    assert first["qualification_id"] != second["qualification_id"]


def test_artifact_binding_rejects_candidate_report_for_different_weights(tmp_path):
    artifact_dir = tmp_path / "adapter"
    artifact_dir.mkdir()
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic weights")
    training_run = artifact_dir / "training_run.json"
    training_run.write_text(json.dumps({
        "base_model": "Qwen/Qwen3.5-4B", "resolved_model_revision": "a" * 40,
    }), encoding="utf-8")
    result = {
        "provenance": {"baseline_report_sha256": "1" * 64, "candidate_report_sha256": "2" * 64},
        "candidate": {"model": {"artifact_sha256": "0" * 64}},
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
    }

    with pytest.raises(ValueError, match="does not match bound model files"):
        bind_artifact_identity(result, artifact_dir, training_run)
