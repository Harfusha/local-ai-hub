from __future__ import annotations

import copy
import hashlib
import json

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from tools.model_training.train_decision_classical import train_manifest, write_artifact, write_report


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
                        "tokens": 500 if label == "compact" else 6000,
                        "pressure": "high" if label == "compact" else "low",
                    }},
                    "allowed_options": ["compact", "standard"],
                    "contract_version": "laya-decision-v1",
                    "provenance": {"source": "operator-reviewed", "event": str(index)},
                },
                "events": [{"stage": "approved", "reviewer": "reviewer-1",
                            "reason": "verified expected result", "label": label}],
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
    with pytest.raises(ValueError, match="sha256"):
        train_manifest(manifest, role="context_budget")

    artifact, _report = train_manifest(_manifest(), role="context_budget")
    path = tmp_path / "candidate.json"
    digest = write_artifact(path, artifact)
    assert digest == hashlib.sha256(json.dumps(
        artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode() + b"\n").hexdigest()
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

