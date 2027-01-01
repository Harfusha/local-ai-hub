import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training.pipeline_cli import main
from tools.model_training.record_retention import capture_retention_plan


def fixture(tmp_path):
    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite3")
    records = []
    for i in range(3):
        sample = {"task_types": ["decision"], "role": "synthetic", "allowed_options": ["yes", "no"],
                  "input": {"text": f"Synthetic fixture {i}"},
                  "group_id": f"synthetic-group-{i}", "contract_version": "test-v1",
                  "provenance": {"source": "synthetic-fixture"}, "quality": {"status": "unreviewed"}}
        records.append(store.record(sample, capture_authorized=True)["record_id"])
    with store._connect() as db:
        db.execute("UPDATE examples SET created_at=100,updated_at=100")
        db.execute("UPDATE examples SET updated_at=950 WHERE record_id=?", (records[2],))
    return store, records


def test_fixed_cutoff_snapshot_and_pending_teacher(tmp_path):
    store, records = fixture(tmp_path)
    queue = store.enqueue_teacher(records[0], "decision", capture_authorized=True)
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET status='running',lease_expires=1100 WHERE queue_id=?", (queue["queue_id"],))
    plan = capture_retention_plan(store, as_of=1000, min_age_seconds=200)
    assert set(plan["candidate_record_ids"]) == set(records[:2])
    assert plan["blocked_by_pending_teacher"] == [records[0]]
    assert plan["active_teacher_leases"][0]["lease_expires"] == 1100
    assert plan["managed_export_impact"] == "separate_record_impact_required"
    assert plan["deleted"] is False and plan["deletion_authorized"] is False
    assert plan == capture_retention_plan(store, as_of=1000, min_age_seconds=200)
    assert "Synthetic fixture" not in json.dumps(plan)
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET revision=revision+1 WHERE queue_id=?", (queue["queue_id"],))
    assert plan["plan_fingerprint"] != capture_retention_plan(store, as_of=1000, min_age_seconds=200)["plan_fingerprint"]


def test_limits_and_expired_running_work_still_blocked(tmp_path):
    store, records = fixture(tmp_path)
    queue = store.enqueue_teacher(records[0], "decision", capture_authorized=True)
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET status='running',lease_expires=500 WHERE queue_id=?", (queue["queue_id"],))
    plan = capture_retention_plan(store, as_of=1000, min_age_seconds=200)
    assert plan["active_teacher_leases"] == []
    assert plan["blocked_by_pending_teacher"] == [records[0]]
    with pytest.raises(ValueError, match="limit exceeded"):
        capture_retention_plan(store, as_of=1000, min_age_seconds=200, limit=1)
    for age in (0, -1, True, 1001):
        with pytest.raises(ValueError):
            capture_retention_plan(store, as_of=1000, min_age_seconds=age)


def test_cli_read_only_and_missing_database(tmp_path, capsys):
    args = ["--state-dir", str(tmp_path), "retention-plan", "--as-of", "1000", "--min-age-seconds", "200"]
    assert main(args) == 2
    assert not (tmp_path / "model_training").exists()
    store, records = fixture(tmp_path)
    capsys.readouterr()
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert set(result["candidate_record_ids"]) == set(records[:2])
    assert store.get_record(records[0], retrieval_authorized=True) is not None


def test_independent_review_lease_and_unknown_status_fail_closed(tmp_path):
    store, records = fixture(tmp_path)
    queue = store.enqueue_teacher(records[0], "decision", capture_authorized=True)
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET status='verified' WHERE queue_id=?", (queue["queue_id"],))
        db.execute("""CREATE TABLE teacher_reviews (
            queue_id TEXT, reviewer_model TEXT, reviewer_revision TEXT,
            primary_sha256 TEXT, status TEXT, revision INTEGER, lease_expires REAL)""")
        db.execute("INSERT INTO teacher_reviews VALUES (?, 'fixture', 'v1', ?, 'running', 1, 1200)",
                   (queue["queue_id"], "a" * 64))
    plan = capture_retention_plan(store, as_of=1000, min_age_seconds=200)
    assert plan["blocked_by_pending_teacher"] == [records[0]]
    assert plan["active_teacher_leases"][0]["kind"] == "review"
    with store._connect() as db:
        db.execute("UPDATE teacher_reviews SET status='unknown'")
    assert capture_retention_plan(store, as_of=1000, min_age_seconds=200)["blocked_by_pending_teacher"] == [records[0]]
