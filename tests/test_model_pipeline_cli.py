from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training import pipeline_cli
from tools.model_training.pipeline_cli import _manifest_target, main


def _store(state_dir):
    store = ModelPipelineStore(state_dir / "model_training" / "pipeline.sqlite3")
    return store


def _sample(index: int, *, group: str | None = None):
    return {
        "task_types": ["context_budget"],
        "role": "context_budget",
        "input": {"features": {"tokens": 400 + index}},
        "allowed_options": ["compact", "standard"],
        "contract_version": "laya-decision-v1",
        "model_version": "deterministic-baseline",
        "group_id": group or f"project-{index}",
        "provenance": {"source": "synthetic-fixture", "source_id": f"fixture-{index}"},
        "quality": {"status": "unreviewed"},
    }


def _run(state_dir, capsys, *args):
    code = main(["--state-dir", str(state_dir), *args])
    output = capsys.readouterr().out
    return code, json.loads(output)


def test_cli_feedback_creates_review_queue_without_approving(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(pipeline_cli, "_reviewer", lambda: "fixture-operator")
    store = _store(tmp_path)
    sample = {**_sample(1), "task_types": ["decision", "context_budget"],
              "result": {"suggestion": "compact"}}
    original = store.record(sample, capture_authorized=True)
    (tmp_path / "correction.json").write_text('{"selected":"standard"}', encoding="utf-8")
    args = ("feedback", original["record_id"], "--task", "decision",
            "--correction-json", "correction.json", "--reason", "Synthetic correction",
            "--confirm-record-id")
    code, _ = _run(tmp_path, capsys, *args, "wrong")
    assert code != 0
    code, result = _run(tmp_path, capsys, *args, original["record_id"])
    assert code == 0 and result["record_id"] != original["record_id"]
    assert result["teacher"]["status"] == "queued"
    saved = store.get_record(result["record_id"], retrieval_authorized=True)
    assert saved["stage"] == "normalized"
    assert saved["sample"]["result"] == sample["result"]
    assert saved["sample"]["feedback"]["correction"] == {"selected": "standard"}
    assert store.get_record(original["record_id"], retrieval_authorized=True)["stage"] == "raw"
    code, repeated = _run(tmp_path, capsys, *args, original["record_id"])
    assert code == 0 and repeated["record_id"] == result["record_id"]
    assert repeated["teacher"]["queue_id"] == result["teacher"]["queue_id"]


def test_cli_lists_metadata_and_shows_only_exact_record(tmp_path, capsys):
    store = _store(tmp_path)
    inserted = store.record(_sample(1), capture_authorized=True)
    code, listed = _run(tmp_path, capsys, "list", "--task-type", "context_budget")
    assert code == 0
    assert listed["records"][0]["record_id"] == inserted["record_id"]
    assert "sample" not in listed["records"][0]

    code, shown = _run(tmp_path, capsys, "show", inserted["record_id"])
    assert code == 0 and shown["sample"]["input"]["features"] == {"tokens": 401}


def test_cli_reset_capture_requires_exact_preview_fingerprint(tmp_path, capsys):
    store = _store(tmp_path)
    inserted = store.record(_sample(2), capture_authorized=True)
    store.enqueue_teacher(inserted["record_id"], "decision", capture_authorized=True)
    dataset_dir = tmp_path / "model_training" / "datasets"
    dataset_dir.mkdir()
    managed_export = dataset_dir / ("context_budget-" + "a" * 64 + ".json")
    managed_export.write_text('{"synthetic":true}', encoding="utf-8")
    custom_export = tmp_path / "custom-dataset.json"
    custom_export.write_text('{"synthetic":"custom"}', encoding="utf-8")

    code, preview = _run(tmp_path, capsys, "reset-capture")
    assert code == 0
    assert preview["deleted"] is False
    assert preview["counts"]["examples"] == 1
    assert preview["counts"]["teacher_queue"] == 1
    assert [item["name"] for item in preview["dataset_files"]] == [managed_export.name]

    code, reset = _run(tmp_path, capsys, "reset-capture", "--confirm-plan", preview["plan_fingerprint"])
    assert code == 0
    assert reset["managed_dataset_exports_deleted"] == 1
    assert reset["custom_exports_out_of_scope"] is True
    assert not managed_export.exists()
    assert custom_export.is_file()
    assert _store(tmp_path).summary()["example_count"] == 0
    assert _store(tmp_path).summary()["teacher_queue_count"] == 0


def test_synthetic_decision_fixture_runs_through_shared_training_job_receipt(tmp_path, capsys, monkeypatch):
    original_train = pipeline_cli._run_decision_training
    model_store = tmp_path / "models"
    model_store.mkdir()
    monkeypatch.setattr(
        pipeline_cli, "_run_decision_training",
        lambda store, state_dir, **kwargs: original_train(
            store, state_dir, model_store_root=model_store, **kwargs,
        ),
    )
    store = _store(tmp_path)
    for index in range(100):
        label = "compact" if index % 2 == 0 else "standard"
        sample = {
            "task_types": ["context_budget"], "role": "context_budget",
                "input": {"features": {"current_tokens": (500 + index * 10) if label == "compact" else (6000 + index * 100)}},
            "allowed_options": ["compact", "standard"],
            "contract_version": "laya-decision-v1", "model_version": "synthetic-baseline",
            "group_id": f"synthetic-project-{index}",
            "provenance": {"source": "synthetic-fixture", "source_id": f"synthetic-{index}"},
            "quality": {"status": "unreviewed"},
        }
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"normalizer": "fixture-v1"})
        store.transition(record["record_id"], "candidate", {"selection": "fixture"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "fixture-reviewer", "reason": "synthetic pipeline test only", "label": label,
            "human_approved": True,
        })

    code, trained = _run(
        tmp_path, capsys, "train-decision", "--task-type", "context_budget",
        "--job-id", "synthetic-context-budget", "--seed", "17",
    )
    assert code == 0
    assert trained["state"] == "complete"
    assert trained["qualification"] == "training_only_not_qualified"
    artifact_path = Path(model_store, trained["artifact"])
    report_path = Path(tmp_path, trained["report"])
    assert artifact_path.is_file()
    assert report_path.is_file()
    assert hashlib.sha256(artifact_path.read_bytes()).hexdigest() == trained["artifact_sha256"]
    assert hashlib.sha256(report_path.read_bytes()).hexdigest() == trained["report_sha256"]
    job = store.get_job("synthetic-context-budget")
    assert job["state"] == "complete"
    assert job["manifest_sha256"] == trained["manifest_sha256"]

    code, reused = _run(
        tmp_path, capsys, "train-decision", "--task-type", "context_budget",
        "--job-id", "synthetic-context-budget", "--seed", "17",
    )
    assert code == 0 and reused["reused"] is True
    assert reused["artifact_sha256"] == trained["artifact_sha256"]
    assert reused["report_sha256"] == trained["report_sha256"]


def test_teacher_queue_cli_persists_claim_and_grounded_response_in_state_dir(tmp_path, capsys):
    store = _store(tmp_path)
    sample = {**_sample(12), "role": "routing"}
    record = store.record(sample, capture_authorized=True)
    code, queued = _run(tmp_path, capsys, "teacher-enqueue", record["record_id"], "--task", "decision")
    assert code == 0 and queued["status"] == "queued"
    code, claimed = _run(tmp_path, capsys, "teacher-claim", queued["queue_id"], "--worker-id", "local-teacher")
    assert code == 0 and claimed["status"] == "running"
    proposal = {
        "schema_version": 1, "example_id": record["record_id"], "task": "decision",
        "input": {
            "request": json.dumps({"role": sample["role"], "features": sample["input"]["features"]},
                                  ensure_ascii=False, sort_keys=True),
            "options": sample["allowed_options"], "contract_version": sample["contract_version"],
        },
        "raw_output": None,
        "ideal_output": {"selected": "compact", "abstain": False},
        "label": {"selected": "compact", "abstain": False},
        "reason": "Select legal option from captured contract.", "confidence": 0.7,
        "teacher": {"model": "synthetic-teacher", "revision": "fixture-v1"}, "evidence": [],
    }
    proposal_path = tmp_path / "model_training" / "proposals" / "reply.json"
    proposal_path.parent.mkdir(parents=True)
    proposal_path.write_text(json.dumps(proposal), encoding="utf-8")
    code, submitted = _run(
        tmp_path, capsys, "teacher-submit", queued["queue_id"], "--worker-id", "local-teacher",
        "--expected-revision", str(claimed["revision"]), "--proposal-json", str(proposal_path),
    )
    assert code == 0 and submitted["status"] == "verified", submitted
    assert store.get_record(record["record_id"], retrieval_authorized=True)["stage"] == "candidate"

    code, listed = _run(tmp_path, capsys, "teacher-list", "--status", "verified")
    assert code == 0 and listed["jobs"][0]["queue_id"] == queued["queue_id"]


def test_cli_approve_valid_label_then_build_immutable_manifest(tmp_path, capsys, monkeypatch):
    store = _store(tmp_path)
    for index in range(40):
        inserted = store.record(_sample(index), capture_authorized=True)
        code, result = _run(
            tmp_path, capsys, "approve", inserted["record_id"],
            "--label", "compact" if index % 2 == 0 else "standard",
            "--reason", "synthetic CLI wiring fixture",
        )
        assert code == 0 and result["stage"] == "approved"
    code, built = _run(tmp_path, capsys, "build-manifest", "--task-type", "context_budget")
    assert code == 0 and built["examples"] == 40
    path = tmp_path / "model_training" / "datasets" / f"context_budget-{built['manifest_sha256']}.json"
    assert path.is_file()
    code, _failed = _run(tmp_path, capsys, "build-manifest", "--task-type", "context_budget")
    assert code == 2


def test_cli_rejects_bad_label_and_delete_confirmation_without_mutating(tmp_path, capsys):
    store = _store(tmp_path)
    inserted = store.record(_sample(2), capture_authorized=True)
    code, error = _run(tmp_path, capsys, "approve", inserted["record_id"], "--label", "wrong", "--reason", "manual check")
    assert code == 2 and "allowed_option" in error["error"]
    code, error = _run(tmp_path, capsys, "delete", inserted["record_id"], "--confirm-record-id", "different")
    assert code == 2 and "exactly match" in error["error"]
    assert store.get_record(inserted["record_id"], retrieval_authorized=True)["stage"] == "raw"


def test_cli_rejects_and_deletes_only_after_exact_confirmation(tmp_path, capsys):
    store = _store(tmp_path)
    rejected = store.record(_sample(3), capture_authorized=True)
    code, result = _run(
        tmp_path, capsys, "reject", rejected["record_id"], "--reason", "out of scope",
    )
    assert code == 0 and result["stage"] == "rejected"

    removable = store.record(_sample(4), capture_authorized=True)
    code, result = _run(
        tmp_path, capsys, "delete", removable["record_id"],
        "--confirm-record-id", removable["record_id"],
    )
    assert code == 0 and result["deleted"] is True
    assert store.get_record(removable["record_id"], retrieval_authorized=True) is None


def test_cli_confines_manifest_output_to_state_dir(tmp_path, capsys):
    store = _store(tmp_path)
    for index in range(30):
        inserted = store.record(_sample(index), capture_authorized=True)
        _run(tmp_path, capsys, "approve", inserted["record_id"], "--label", "compact", "--reason", "fixture")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.json"
    code, error = _run(
        tmp_path, capsys, "build-manifest", "--task-type", "context_budget", "--output", str(outside),
    )
    assert code == 2 and "under state_dir" in error["error"]
    assert not outside.exists()


def test_cli_requires_absolute_state_dir(tmp_path, capsys):
    code, error = main(["--state-dir", "relative", "summary"]), json.loads(capsys.readouterr().out)
    assert code == 2 and "absolute" in error["error"]


def test_cli_activation_requires_exact_role_confirmation_and_forwards_cas(tmp_path, capsys, monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline_cli, "activate_candidate", lambda *args, **kwargs: calls.append((args, kwargs)) or {"revision": 4})
    command = [
        "activate", "--role", "context_budget", "--artifact", "candidate.json",
        "--qualification", "qualified.json", "--contract-version", "laya-decision-v1",
        "--expected-revision", "3", "--reason", "paired qualification passed",
    ]
    code, error = _run(tmp_path, capsys, *command, "--confirm-role", "routing")
    assert code == 2 and "exactly match role" in error["error"]
    assert not calls

    code, result = _run(tmp_path, capsys, *command, "--confirm-role", "context_budget")
    assert code == 0 and result["revision"] == 4
    assert calls[0][1] == {
        "role": "context_budget", "artifact_path": "candidate.json",
        "qualification_path": "qualified.json", "contract_version": "laya-decision-v1",
        "operator_reason": "paired qualification passed", "operator_approved": True,
        "expected_revision": 3,
    }


def test_cli_rollback_requires_exact_role_confirmation_and_forwards_cas(tmp_path, capsys, monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline_cli, "rollback_role", lambda *args, **kwargs: calls.append((args, kwargs)) or {"revision": 5})
    command = [
        "rollback", "--role", "context_budget", "--target-revision", "2",
        "--expected-revision", "4", "--reason", "restore prior qualified model",
    ]
    code, error = _run(tmp_path, capsys, *command, "--confirm-role", "routing")
    assert code == 2 and "exactly match role" in error["error"]
    assert not calls

    code, result = _run(tmp_path, capsys, *command, "--confirm-role", "context_budget")
    assert code == 0 and result["revision"] == 5
    assert calls[0][1] == {
        "role": "context_budget", "target_revision": 2,
        "expected_revision": 4, "operator_reason": "restore prior qualified model",
    }


def test_manifest_target_rejects_symlink_even_when_it_points_inside(tmp_path):
    state_dir = tmp_path / "state"
    target_dir = state_dir / "model_training" / "real"
    target_dir.mkdir(parents=True)
    link = state_dir / "model_training" / "alias"
    try:
        link.symlink_to(target_dir, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlink unavailable: {exc}")
    with pytest.raises(ValueError, match="symlink or junction"):
        _manifest_target(state_dir, str(link / "manifest.json"), "context_budget", "abc")


def test_legacy_retrieval_import_requires_explicit_confirmation(tmp_path, capsys):
    source = tmp_path / "retrieval_triplets.jsonl"
    source.write_text("{}\\n", encoding="utf-8")

    code, result = _run(tmp_path, capsys, "import-legacy-retrieval")

    assert code == 2
    assert "--confirm-local-import is required" in result["error"]
    assert not (tmp_path / "model_training" / "pipeline.sqlite3").exists()


def test_legacy_retrieval_import_is_idempotent_raw_only_and_rejects_sensitive_rows(tmp_path, capsys):
    source = tmp_path / "retrieval_triplets.jsonl"
    accepted = {
        "schema_version": 2, "split": "train", "query": "local query",
        "positive": "relevant passage", "negative": "unrelated passage",
    }
    rows = [accepted, accepted, {
        "schema_version": 2, "split": "val", "query": "person@example.com",
        "positive": "relevant passage", "negative": "unrelated passage",
    }]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    code, first = _run(tmp_path, capsys, "import-legacy-retrieval", "--confirm-local-import")
    assert code == 0
    assert first["inserted"] == 1
    assert first["duplicates"] == 1
    assert first["rejected"] == 1
    assert first["stage"] == "raw"
    assert first["teacher_enqueued"] is False
    assert "local query" not in json.dumps(first)

    store = _store(tmp_path)
    records = store.list_records(retrieval_authorized=True, stage="raw", task_type="embedding")
    assert len(records) == 1
    record = store.get_record(records[0]["record_id"], retrieval_authorized=True)
    assert record["stage"] == "raw"
    assert record["sample"]["quality"]["status"] == "unreviewed"
    assert store.list_teacher_queue() == []

    code, second = _run(tmp_path, capsys, "import-legacy-retrieval", "--confirm-local-import")
    assert code == 0
    assert second["inserted"] == 0
    assert second["duplicates"] == 2
    assert second["rejected"] == 1
    assert len(store.list_records(retrieval_authorized=True, stage="raw", task_type="embedding")) == 1
    assert store.list_teacher_queue() == []
