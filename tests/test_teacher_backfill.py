import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training.teacher_backfill import enqueue_teacher_backfill, plan_teacher_backfill


def test_backlog_counts_match_eligible_unqueued_plans(tmp_path):
    from tools.model_training.teacher_backfill import teacher_backlog_counts

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    first, second = _record(store, 0), _record(store, 1)
    store.enqueue_teacher(first, "embedding", capture_authorized=True)
    store.record({"task_types": ["embedding"], "input": {}, "group_id": "invalid",
                  "contract_version": "v1", "provenance": {"source": "synthetic"}},
                 capture_authorized=True)
    counts = teacher_backlog_counts(store)
    assert counts == {"decision": 0, "embedding": 1, "preprocessing": 0}
    assert [row["record_id"] for row in plan_teacher_backfill(store, task="embedding")["entries"]] == [second]


def test_diverse_backfill_prefers_unqueued_independent_groups(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")

    def record(group, index):
        return store.record({
            "task_types": ["embedding"], "group_id": group, "contract_version": "fixture-v1",
            "input": {"query": f"synthetic {group} query {index}"},
            "provenance": {"source": "synthetic-fixture"},
        }, capture_authorized=True)["record_id"]

    a = [record("group-a", i) for i in range(3)]
    b = record("group-b", 0)
    c = record("group-c", 0)
    store.enqueue_teacher(a[0], "embedding", capture_authorized=True)
    plan = plan_teacher_backfill(store, task="embedding", limit=2, strategy="diverse")
    assert {row["record_id"] for row in plan["entries"]} == {b, c}
    assert "synthetic group" not in json.dumps(plan)
    with pytest.raises(ValueError, match="plan changed"):
        enqueue_teacher_backfill(store, task="embedding", limit=2,
                                 confirm_plan=plan["plan_sha256"], capture_authorized=True)
    result = enqueue_teacher_backfill(store, task="embedding", limit=2, strategy="diverse",
                                      confirm_plan=plan["plan_sha256"], capture_authorized=True)
    assert len(result["queued_ids"]) == 2 and result["model_started"] is False
    with pytest.raises(ValueError, match="strategy"):
        plan_teacher_backfill(store, task="embedding", strategy="unknown")


def _record(store, index):
    return store.record({
        "task_types": ["embedding"], "group_id": f"fixture-group-{index}", "contract_version": "fixture-v1",
        "input": {"query": f"synthetic query {index}"},
        "provenance": {"source": "synthetic-fixture"},
    }, capture_authorized=True)["record_id"]


def test_backfill_requires_exact_local_confirmation_and_never_runs_model(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    first, second, existing = [_record(store, i) for i in range(3)]
    store.enqueue_teacher(existing, "embedding", capture_authorized=True)
    plan = plan_teacher_backfill(store, task="embedding")
    assert {row["record_id"] for row in plan["entries"]} == {first, second}
    assert "synthetic query" not in json.dumps(plan)
    with pytest.raises(PermissionError):
        enqueue_teacher_backfill(store, task="embedding", confirm_plan=plan["plan_sha256"])
    with pytest.raises(ValueError, match="plan changed"):
        enqueue_teacher_backfill(store, task="embedding", confirm_plan="0" * 64, capture_authorized=True)
    result = enqueue_teacher_backfill(store, task="embedding", confirm_plan=plan["plan_sha256"],
                                      capture_authorized=True)
    assert len(result["queued_ids"]) == 2 and not result["failed_record_ids"]
    assert result["model_started"] is False
    with pytest.raises(ValueError, match="plan changed"):
        enqueue_teacher_backfill(store, task="embedding", confirm_plan=plan["plan_sha256"], capture_authorized=True)
    assert not plan_teacher_backfill(store, task="embedding")["entries"]


def test_backfill_cli_previews_then_confirms_without_starting_teacher(tmp_path, monkeypatch, capsys):
    from tools.model_training import pipeline_cli

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    _record(store, 0)
    monkeypatch.setattr(pipeline_cli, "_store", lambda _, **kwargs: store)
    args = ["--state-dir", str(tmp_path), "teacher-backfill", "--task", "embedding", "--strategy", "diverse"]
    assert pipeline_cli.main(args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["model_started"] is False
    assert pipeline_cli.main([*args, "--confirm-plan", preview["plan_sha256"], "--confirm-local-capture"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert len(result["queued_ids"]) == 1 and result["model_started"] is False


def test_backfill_rejects_changed_records_and_invalid_bounds(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = _record(store, 0)
    plan = plan_teacher_backfill(store, task="embedding")
    store.transition(record, "normalized", {"normalizer": "fixture"})
    with pytest.raises(ValueError, match="plan changed"):
        enqueue_teacher_backfill(store, task="embedding", confirm_plan=plan["plan_sha256"], capture_authorized=True)
    for limit, offset in ((True, 0), (129, 0), (1, -1)):
        with pytest.raises(ValueError, match="bounds"):
            plan_teacher_backfill(store, task="embedding", limit=limit, offset=offset)


def test_backfill_rejects_revision_changed_during_enqueue(tmp_path, monkeypatch):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = _record(store, 0)
    plan = plan_teacher_backfill(store, task="embedding")
    enqueue = store.enqueue_teacher

    def change_then_enqueue(record_id, task, **kwargs):
        store.transition(record_id, "normalized", {"normalizer": "fixture"})
        return enqueue(record_id, task, **kwargs)

    monkeypatch.setattr(store, "enqueue_teacher", change_then_enqueue)
    result = enqueue_teacher_backfill(store, task="embedding", confirm_plan=plan["plan_sha256"],
                                      capture_authorized=True)
    assert result["failed_record_ids"] == [record]
    assert result["queued_ids"] == []
    assert len(plan_teacher_backfill(store, task="embedding")["entries"]) == 1


@pytest.mark.parametrize(("task", "bad", "good"), [
    ("embedding", {"input": {}}, {"input": {"query": "fixture"}}),
    ("preprocessing", {"input": {}}, {"input": {"source": "fixture"}}),
    ("decision", {"input": {}, "role": "fixture"}, {"input": {}, "role": "fixture", "allowed_options": []}),
])
def test_backfill_skips_records_ineligible_for_teacher(tmp_path, task, bad, good):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    base = {"task_types": [task], "contract_version": "fixture-v1", "provenance": {"source": "synthetic"}}
    store.record({**base, **bad, "group_id": "bad"}, capture_authorized=True)
    record = store.record({**base, **good, "group_id": "good"}, capture_authorized=True)["record_id"]
    plan = plan_teacher_backfill(store, task=task, limit=1)
    assert [row["record_id"] for row in plan["entries"]] == [record]
    result = enqueue_teacher_backfill(store, task=task, limit=1, confirm_plan=plan["plan_sha256"],
                                      capture_authorized=True)
    assert len(result["queued_ids"]) == 1 and not result["failed_record_ids"]
