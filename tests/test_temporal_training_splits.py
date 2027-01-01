import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore


def fixture_store(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    topics = ("astronomy", "ceramic glazing", "railway signals", "bread baking",
              "piano tuning", "ocean tides", "forest ecology", "algebra proofs",
              "bee colonies", "volcano ash")
    ids = []
    for index, topic in enumerate(topics):
        record = store.record({
            "task_types": ["decision"], "role": "decision",
            "input": {"request": topic, "features": {"topic": topic, "complexity": index}},
            "allowed_options": ["a", "b"],
            "contract_version": "v1", "group_id": f"group-{index}",
            "provenance": {"source": "synthetic-fixture"},
        }, capture_authorized=True)
        rid = record["record_id"]
        ids.append(rid)
        store.transition(rid, "normalized", {"normalizer": "fixture"})
        store.transition(rid, "candidate", {"task": "decision", "source": "synthetic-fixture"})
        store.transition(rid, "approved", {"reviewer": "fixture", "reason": "synthetic",
                                           "human_approved": True, "decision": "human_approved",
                                           "label": "a" if index % 2 == 0 else "b"})
    with closing(sqlite3.connect(store.path)) as db:
        db.executemany("UPDATE examples SET created_at=? WHERE record_id=?",
                       [(100.0 + index, rid) for index, rid in enumerate(ids)])
        db.commit()
    return store, ids


def test_capture_time_split_is_ordered_and_bound_to_manifest(tmp_path):
    store, _ = fixture_store(tmp_path)
    original = store.build_manifest(task_type="decision")
    assert "split_policy" not in original
    manifest = store.build_manifest(task_type="decision", split_policy="capture_time_v1")
    assert manifest == store.build_manifest(task_type="decision", split_policy="capture_time_v1")
    assert manifest["split_policy"] == "capture_time_v1"
    times = {split: [r["capture_time"] for r in manifest["examples"] if r["split"] == split]
             for split in ("train", "dev", "test")}
    assert max(times["train"]) < min(times["dev"])
    assert max(times["dev"]) < min(times["test"])
    assert manifest["sha256"] != original["sha256"]
    with pytest.raises(ValueError, match="unsupported split policy"):
        store.build_manifest(task_type="decision", split_policy="unknown")


def test_capture_time_rejects_tied_boundaries_and_invalid_times(tmp_path):
    store, ids = fixture_store(tmp_path)
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("UPDATE examples SET created_at=100 WHERE record_id=?", (ids[-1],))
        db.execute("UPDATE examples SET created_at=109 WHERE record_id=?", (ids[-2],))
        db.execute("UPDATE examples SET created_at=109 WHERE record_id=?", (ids[-3],))
        db.commit()
    with pytest.raises(ValueError, match="overlapping group boundaries"):
        store.build_manifest(task_type="decision", split_policy="capture_time_v1")
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("UPDATE examples SET created_at=0 WHERE record_id=?", (ids[0],))
        db.commit()
    with pytest.raises(ValueError, match="invalid capture timestamp"):
        store.build_manifest(task_type="decision", split_policy="capture_time_v1")


def test_cli_builds_requested_time_split(tmp_path, capsys):
    import json
    from tools.model_training.pipeline_cli import main

    fixture_store(tmp_path / "model_training")
    assert main(["--state-dir", str(tmp_path), "build-manifest", "--task-type", "decision",
                 "--split-policy", "capture_time_v1"]) == 0
    result = json.loads(capsys.readouterr().out)
    with open(result["output"], encoding="utf-8") as stream:
        manifest = json.load(stream)
    assert manifest["split_policy"] == "capture_time_v1"
    assert manifest["sha256"] == result["manifest_sha256"]


def test_time_split_reaches_cpu_training_and_rejects_bad_times(tmp_path):
    from tools.model_training.train_decision_classical import train_manifest
    from local_ai_hub.pipeline_manifest_validation import validate_capture_time_split

    store, _ = fixture_store(tmp_path)
    manifest = store.build_manifest(task_type="decision", split_policy="capture_time_v1")
    artifact, report = train_manifest(manifest, role="decision")
    assert artifact and report
    manifest["examples"][0]["capture_time"] = float("nan")
    with pytest.raises(ValueError, match="invalid capture timestamp"):
        validate_capture_time_split(manifest)


def test_forward_split_requires_labels_available_before_next_split(tmp_path):
    from tools.model_training.train_decision_classical import train_manifest

    store, ids = fixture_store(tmp_path)
    with pytest.raises(ValueError, match="labels unavailable"):
        store.build_manifest(task_type="decision", split_policy="forward_available_v1")
    with closing(sqlite3.connect(store.path)) as db:
        db.executemany("UPDATE example_events SET created_at=? WHERE record_id=? AND stage='approved'",
                       [(100.5 + index, rid) for index, rid in enumerate(ids)])
        db.commit()
    manifest = store.build_manifest(task_type="decision", split_policy="forward_available_v1")
    artifact, report = train_manifest(manifest, role="decision")
    assert artifact and report
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("UPDATE example_events SET created_at=109 WHERE record_id=? AND stage='approved'", (ids[8],))
        db.commit()
    with pytest.raises(ValueError, match="labels unavailable"):
        store.build_manifest(task_type="decision", split_policy="forward_available_v1")
