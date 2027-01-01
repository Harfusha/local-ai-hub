from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore


def _sample(index: int, *, task: str = "routing") -> dict:
    return {
        "task_types": [task],
        "input": {"request": f"request {index}"},
        "allowed_options": ["fast", "quality"],
        "contract_version": "routing.v1",
        "model_version": "baseline.v1",
        "group_id": f"project-{index}",
        "provenance": {"source": "authorized-local", "source_id": f"event-{index}"},
        "quality": {"status": "unreviewed"},
    }


def test_store_rejects_sensitive_capture_payload_before_persisting(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    sample = _sample(0)
    sample["input"]["request"] = "fixture api_key=synthetic-do-not-store"

    with pytest.raises(ValueError, match="training capture payload fails local safety checks"):
        store.record(sample, capture_authorized=True)

    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM examples").fetchone()[0] == 0


@pytest.mark.parametrize("operation", ["manifest", "record"])
def test_reads_keep_evidence_in_one_snapshot(tmp_path, monkeypatch, operation):
    path = tmp_path / "pipeline.sqlite"
    store = ModelPipelineStore(path)
    ids = []
    for index in range(3):
        row = store.record(_sample(index), capture_authorized=True)
        ids.append(row["record_id"])
        store.transition(ids[-1], "normalized", {"normalizer": "fixture"})
        store.transition(ids[-1], "candidate", {"stage": "approved", "created_at": -1})
        store.transition(ids[-1], "approved", {
            "reviewer": "fixture", "reason": "synthetic", "label": "fast",
        })
    candidate = store.get_record(ids[0], retrieval_authorized=True)["events"][2]
    assert candidate["stage"] == "candidate" and candidate["created_at"] > 0

    original_connect = store._connect
    deleted = []
    errors = []

    @contextmanager
    def connect():
        with original_connect() as db:
            db.set_trace_callback(trace)
            yield db

    def trace(sql):
        if deleted or not ("JOIN examples x" in sql or
                           "SELECT stage, event_json, created_at FROM example_events" in sql):
            return
        try:
            with closing(sqlite3.connect(path)) as writer, writer:
                writer.execute("DELETE FROM example_events WHERE record_id=?", (ids[0],))
                writer.execute("DELETE FROM examples WHERE record_id=?", (ids[0],))
            deleted.append(True)
        except sqlite3.Error as exc:
            errors.append(str(exc))

    monkeypatch.setattr(store, "_connect", connect)
    if operation == "manifest":
        result = store.build_manifest(task_type="routing")
        events = next(row["events"] for row in result["examples"] if row["record_id"] == ids[0])
    else:
        events = store.get_record(ids[0], retrieval_authorized=True)["events"]
    assert not errors and deleted == [True]
    assert [event["stage"] for event in events] == ["raw", "normalized", "candidate", "approved"]
    assert store.get_record(ids[0], retrieval_authorized=True) is None


def test_changed_capture_outcome_is_new_unreviewed_evidence(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    sample = {**_sample(1), "result": {"suggestion": "fast"}}
    original = store.record(sample, capture_authorized=True)
    store.transition(original["record_id"], "normalized", {"normalizer": "fixture"})
    store.transition(original["record_id"], "candidate", {"selection": "fixture"})
    store.transition(original["record_id"], "approved", {
        "reviewer": "fixture", "reason": "checked", "label": "fast",
    })
    corrected = {**sample, "result": {"suggestion": "quality"}, "feedback": {"correction": "quality"}}
    variant = store.record(corrected, capture_authorized=True)
    assert variant["record_id"] != original["record_id"]
    assert variant["variant_of"] == original["record_id"]
    assert variant["stage"] == "raw" and not variant["duplicate"]
    repeated = store.record({**corrected, "task_types": ["retrieval"]}, capture_authorized=True)
    assert repeated["duplicate"] and repeated["record_id"] == variant["record_id"]
    assert store.get_record(original["record_id"], retrieval_authorized=True)["sample"]["result"] == sample["result"]
    saved = store.get_record(variant["record_id"], retrieval_authorized=True)
    assert saved["sample"]["feedback"] == corrected["feedback"]
    assert saved["events"][0]["variant_of"] == original["record_id"]
    assert saved["stage"] == "raw"
    assert store.record(sample, capture_authorized=True)["stage"] == "approved"


def test_capture_requires_authorization_and_deduplicates_across_roles(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    sample = _sample(1)
    with pytest.raises(PermissionError):
        store.record(sample, capture_authorized=False)
    first = store.record(sample, capture_authorized=True)
    second = store.record({**sample, "task_types": ["retrieval"]}, capture_authorized=True)
    assert first["duplicate"] is False
    assert second["record_id"] == first["record_id"]
    assert second["duplicate"] is True


def test_manifest_contains_approved_evidence_and_group_holdout(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    for index in range(40):
        item = store.record(_sample(index), capture_authorized=True)
        store.transition(item["record_id"], "normalized", {"normalizer": "v1"})
        store.transition(item["record_id"], "candidate", {"teacher": "local-test-model", "label": "fast"})
        store.transition(item["record_id"], "approved", {"reviewer": "local-operator", "reason": "verified expected result", "label": "fast"})
    manifest = store.build_manifest(task_type="routing", dev_fraction=0.2, test_fraction=0.2)
    groups: dict[str, set[str]] = {}
    for row in manifest["examples"]:
        groups.setdefault(row["group_id"], set()).add(row["split"])
        approval = row["events"][-1]
        assert {key: value for key, value in approval.items() if key != "created_at"} == {
            "stage": "approved", "reviewer": "local-operator",
            "reason": "verified expected result", "label": "fast",
        }
        assert isinstance(approval.get("created_at"), (int, float))
    assert {row["split"] for row in manifest["examples"]} == {"train", "dev", "test"}
    assert all(len(splits) == 1 for splits in groups.values())
    unsigned = {key: value for key, value in manifest.items() if key != "sha256"}
    encoded = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert manifest["sha256"] == hashlib.sha256(encoded).hexdigest()


def test_manifest_keeps_exact_content_duplicates_in_one_split_across_groups(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first_input = {"request": "same exact request"}
    for index in range(8):
        sample = _sample(index)
        if index == 1:
            sample["input"] = first_input
        else:
            sample["input"] = first_input if index == 0 else {"request": f"request {index}"}
        row = store.record(sample, capture_authorized=True)
        store.transition(row["record_id"], "normalized", {"normalizer": "v1"})
        store.transition(row["record_id"], "candidate", {"selection": "fixture"})
        store.transition(row["record_id"], "approved", {
            "reviewer": "fixture-reviewer", "reason": "split leakage fixture",
            "label": "fast" if index % 2 == 0 else "quality",
        })

    manifest = store.build_manifest(task_type="routing", dev_fraction=0.2, test_fraction=0.2)
    duplicate_splits = {
        row["split"] for row in manifest["examples"]
        if row["sample"]["input"] == first_input
    }
    assert len(duplicate_splits) == 1


def test_manifest_keeps_near_duplicate_text_groups_in_one_split(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    requests = [
        "Find the precise project task that handles typed context budget routing in source.",
        "Find the precise project task that handles typed context budget route in source.",
        "Explain SQLite transaction locking behavior in this data service.",
        "Locate the function that normalizes Windows volume paths safely.",
        "Summarize how GPU capacity leases expire after worker crashes.",
        "Describe the JSON schema required for preprocessing file cards.",
        "Which telemetry counters report completed embedding retrievals?",
        "Find the installer logic that selects the desktop release package.",
    ]
    for index, request in enumerate(requests):
        sample = _sample(index)
        sample["input"] = {"request": request}
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"normalizer": "v1"})
        store.transition(record["record_id"], "candidate", {"selection": "fixture"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "fixture-reviewer", "reason": "fuzzy split fixture",
            "label": "fast" if index % 2 == 0 else "quality",
        })

    manifest = store.build_manifest(task_type="routing", dev_fraction=0.2, test_fraction=0.2)
    near_splits = {
        row["split"] for row in manifest["examples"]
        if row["sample"]["input"]["request"] in requests[:2]
    }
    assert len(near_splits) == 1


def test_durable_teacher_queue_recovers_expired_worker_and_waits_for_human_review(tmp_path):
    db_path = tmp_path / "pipeline.sqlite"
    store = ModelPipelineStore(db_path)
    sample = {**_sample(20), "role": "routing"}
    inserted = store.record(sample, capture_authorized=True)
    queued = store.enqueue_teacher(inserted["record_id"], "decision", capture_authorized=True)
    assert store.enqueue_teacher(inserted["record_id"], "decision", capture_authorized=True)["duplicate"]
    claimed = store.claim_teacher_job(queued["queue_id"], "teacher-a", lease_seconds=60)

    # Simulate host crash after durable claim; lease expiry lets a new worker resume.
    db = sqlite3.connect(db_path)
    try:
        db.execute("UPDATE teacher_queue SET lease_expires=0 WHERE queue_id=?", (queued["queue_id"],))
        db.commit()
    finally:
        db.close()
    restarted_store = ModelPipelineStore(db_path)
    resumed = restarted_store.claim_teacher_job(queued["queue_id"], "teacher-b", lease_seconds=60)
    assert resumed["attempts"] == 2 and resumed["revision"] > claimed["revision"]

    proposal = {
        "schema_version": 1,
        "example_id": inserted["record_id"],
        "task": "decision",
        "input": {"request": sample["input"]["request"],
                  "options": sample["allowed_options"],
                  "contract_version": sample["contract_version"]},
        "raw_output": None,
        "ideal_output": {"selected": "fast"},
        "label": {"selected": "fast", "abstain": False},
        "reason": "Fixture teacher selected legal option from captured contract.",
        "confidence": 0.8,
        "teacher": {"model": "synthetic-teacher", "revision": "fixture-v1"},
        "evidence": [],
    }
    proposal["label"]["selected"] = "not-legal"

    def repair(last, errors, attempt):
        assert errors and attempt == 1
        return {**last, "label": {"selected": "fast", "abstain": False}}

    completed = restarted_store.submit_teacher_response(
        queued["queue_id"], "teacher-b", resumed["revision"], proposal,
        repair=repair, max_repairs=1,
    )
    assert completed["status"] == "verified"
    assert completed["attempts"] == 2
    assert completed["events"][-1]["repair_attempts"] == 1
    stored = restarted_store.get_record(inserted["record_id"], retrieval_authorized=True)
    assert stored["stage"] == "candidate"
    assert stored["events"][-1]["human_approved"] is False
    with pytest.raises(ValueError, match="no approved examples"):
        restarted_store.build_manifest(task_type="routing")

    with pytest.raises(ValueError, match="bound human adjudication"):
        restarted_store.transition(inserted["record_id"], "approved", {
            "reviewer": "fixture-reviewer", "reason": "Reviewed teacher candidate", "label": "fast",
        })
    assert restarted_store.summary()["by_stage"]["approved"] == 0
    assert restarted_store.get_record(inserted["record_id"], retrieval_authorized=True)["stage"] == "candidate"


    second = restarted_store.record({**_sample(21), "role": "routing"}, capture_authorized=True)
    second_queue = restarted_store.enqueue_teacher(second["record_id"], "decision", capture_authorized=True)
    second_claim = restarted_store.claim_teacher_job(second_queue["queue_id"], "teacher-a")
    paused_revision = restarted_store.pause_teacher_job(
        second_queue["queue_id"], "teacher-a", expected_revision=second_claim["revision"],
    )
    resumed_claim = restarted_store.claim_teacher_job(second_queue["queue_id"], "teacher-b")
    assert resumed_claim["revision"] > paused_revision
    cancelled_revision = restarted_store.cancel_teacher_job(
        second_queue["queue_id"], expected_revision=resumed_claim["revision"], worker_id="teacher-b",
    )
    final = restarted_store.get_teacher_job(second_queue["queue_id"], retrieval_authorized=True)
    assert final["status"] == "cancelled" and final["revision"] == cancelled_revision
    with pytest.raises(ValueError, match="not available for claim"):
        restarted_store.claim_teacher_job(second_queue["queue_id"], "teacher-c")


def test_near_duplicate_shingle_scan_rejects_oversize_text_before_materialization():
    from local_ai_hub.model_pipeline import _MAX_SPLIT_SHINGLES, _char_shingles

    with pytest.raises(ValueError, match="bounded shingle limit"):
        _char_shingles("x" * (_MAX_SPLIT_SHINGLES + 4))


def test_rejected_example_cannot_be_promoted_and_is_not_exported(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    row = store.record(_sample(1), capture_authorized=True)
    store.transition(row["record_id"], "rejected", {"reason": "source mismatch"})
    with pytest.raises(ValueError, match="invalid stage transition"):
        store.transition(row["record_id"], "approved", {"label": "fast"})
    with pytest.raises(ValueError, match="no approved examples"):
        store.build_manifest(task_type="routing")


def test_job_checkpoint_is_revision_gated_and_manifest_is_write_once(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    manifest_sha = "a" * 64
    assert store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "queued") == 1
    assert store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "running", {"epoch": 1}, expected_revision=1) == 2
    assert store.get_job("job-1")["checkpoint"] == {"epoch": 1}
    assert store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "paused", {"epoch": 2}, expected_revision=2) == 3
    with pytest.raises(ValueError, match="revision changed"):
        store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "running", expected_revision=2)
    target = tmp_path / "manifest.json"
    digest = store.write_manifest(target, {"schema_version": 1})
    assert digest == hashlib.sha256(target.read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        store.write_manifest(target, {"schema_version": 1})


def test_job_resume_keeps_recipe_and_manifest_and_enforces_terminal_states(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    recipe = {"kind": "decision", "seed": 7}
    digest = "b" * 64
    assert store.save_job("job-2", recipe, digest, "queued") == 1
    with pytest.raises(ValueError, match="expected_revision"):
        store.save_job("job-2", recipe, digest, "running")
    assert store.save_job("job-2", recipe, digest, "running", expected_revision=1) == 2
    assert store.save_job("job-2", recipe, digest, "paused", {"epoch": 2}, expected_revision=2) == 3
    assert store.save_job("job-2", recipe, digest, "running", {"epoch": 2}, expected_revision=3) == 4
    with pytest.raises(ValueError, match="immutable"):
        store.save_job("job-2", {**recipe, "seed": 8}, digest, "paused", expected_revision=4)
    with pytest.raises(ValueError, match="immutable"):
        store.save_job("job-2", recipe, "c" * 64, "paused", expected_revision=4)
    assert store.save_job("job-2", recipe, digest, "complete", {"epoch": 4}, expected_revision=4) == 5
    with pytest.raises(ValueError, match="invalid job state transition"):
        store.save_job("job-2", recipe, digest, "running", expected_revision=5)


def test_approval_requires_human_evidence_and_split_fails_closed_for_tiny_data(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    row = store.record(_sample(1), capture_authorized=True)
    store.transition(row["record_id"], "normalized", {"normalizer": "v1"})
    store.transition(row["record_id"], "candidate", {"teacher": "local-model", "label": "fast"})
    with pytest.raises(ValueError, match="human reviewer, reason, and label"):
        store.transition(row["record_id"], "approved", {"label": "fast"})
    store.transition(row["record_id"], "approved", {"reviewer": "operator", "reason": "checked", "label": "fast"})
    with pytest.raises(ValueError, match="three independent groups"):
        store.build_manifest(task_type="routing")
