import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from tools.model_training.data_readiness import _ReadOnlyPipeline, manifest_preflight, readiness
from local_ai_hub.model_pipeline import ModelPipelineStore


def test_manifest_preflight_rejects_retrospective_labels(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    records = []
    for index, value in enumerate(("astronomy", "ceramic glazing", "railway signals", "bread baking", "piano tuning")):
        record = store.record({"task_types": ["decision"], "role": "fixture",
            "input": {"request": value}, "allowed_options": ["a", "b"], "contract_version": "v1",
            "group_id": f"group-{index}", "provenance": {"source": "synthetic-fixture"}},
            capture_authorized=True)
        records.append(record["record_id"])
    for record_id in records:
        store.transition(record_id, "normalized", {"normalizer": "fixture"})
        store.transition(record_id, "candidate", {"task": "decision", "teacher_verified": False})
        store.transition(record_id, "approved", {
            "reviewer": "fixture", "reason": "synthetic", "label": "a", "human_approved": True,
        })
    assert store.build_manifest(task_type="decision")["examples"]
    report = manifest_preflight(database, ("decision",))
    assert report["split_policy"] == "forward_available_v1"
    assert report["roles"]["decision"] == {
        "status": "not_buildable", "reason": "labels_unavailable_at_cutoff",
        "approved_groups": 5, "minimum_groups_for_split": 3,
        "missing_approved_groups_for_split": 0,
    }


def test_manifest_preflight_uses_real_split_builder_without_writes(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    for index, value in enumerate(("astronomy", "ceramic glazing", "railway signals", "bread baking", "piano tuning")):
        record = store.record({"task_types": ["decision"], "role": "fixture",
            "input": {"request": value}, "allowed_options": ["a", "b"], "contract_version": "v1",
            "group_id": f"group-{index}", "provenance": {"source": "synthetic-fixture"}},
            capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"normalizer": "fixture"})
        store.transition(record["record_id"], "candidate", {"task": "decision", "teacher_verified": False})
        store.transition(record["record_id"], "approved", {"reviewer": "fixture", "reason": "synthetic", "label": "a"})
    expected = store.build_manifest(task_type="decision", split_policy="forward_available_v1")
    report = manifest_preflight(database, ("decision", "embedding"))
    assert report["roles"]["decision"]["manifest_sha256"] == expected["sha256"]
    assert report["roles"]["decision"]["minimum_groups_for_split"] == 3
    assert report["roles"]["decision"]["missing_approved_groups_for_split"] == 0
    assert report["roles"]["embedding"] == {
        "status": "not_buildable", "reason": "no_approved_examples",
        "approved_groups": 0, "minimum_groups_for_split": 3,
        "missing_approved_groups_for_split": 3,
    }
    assert report["qualification"] == "not_assessed"
    assert all(row["examples"] for row in report["roles"]["decision"]["splits"].values())
    assert "astronomy" not in str(report)
    with _ReadOnlyPipeline(database)._connect() as db, pytest.raises(sqlite3.OperationalError):
        db.execute("DELETE FROM examples")
    with pytest.raises(ValueError):
        manifest_preflight(tmp_path / "missing.sqlite3", ("decision",))
    assert not (tmp_path / "missing.sqlite3").exists()


def test_readiness_counts_approved_groups_without_exposing_samples(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE examples(record_id TEXT, stage TEXT, task_types TEXT, group_id TEXT, sample_json TEXT DEFAULT '{}')")
        db.execute("CREATE TABLE example_events(seq INTEGER PRIMARY KEY, record_id TEXT, stage TEXT, event_json TEXT)")
        db.executemany("INSERT INTO examples(record_id, stage, task_types, group_id) VALUES (?, ?, ?, ?)", [
            ("one", "approved", '["embedding"]', "a"),
            ("two", "approved", '["embedding"]', "a"),
            ("three", "raw", '["embedding", "decision"]', "b"),
        ])
        for record, candidate, approval in (
            ("one", '{"task":"embedding","teacher_verified":true}',
             '{"reviewer":"fixture","reason":"checked","label":"{}"}'),
            ("two", '{"task":"embedding","teacher_verified":false}',
             '{"decision":"human_approved","human_approved":true,"reviewer":"fixture","reason":"checked","label":"{}"}'),
        ):
            db.execute("INSERT INTO example_events(record_id, stage, event_json) VALUES (?, 'candidate', ?)",
                       (record, candidate))
            db.execute("INSERT INTO example_events(record_id, stage, event_json) VALUES (?, 'approved', ?)",
                       (record, approval))
    result = readiness(database, {"embedding": 3, "decision": 2})
    assert result["roles"]["embedding"] == {
        "stages": {"approved": 2, "raw": 1}, "groups_by_stage": {"approved": 1, "raw": 1},
        "approved_groups": 1, "unbound_approved_examples": 1,
        "target_groups": 3, "missing_groups": 2,
        "minimum_groups_for_split": 3, "missing_approved_groups_for_split": 2,
    }
    assert result["roles"]["decision"]["missing_groups"] == 2
    assert result["qualification"] == "not_assessed"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE examples SET task_types=? WHERE record_id='one'", ('["embedding","decision"]',))
    result = readiness(database, {"embedding": 3, "decision": 2})
    assert result["roles"]["decision"]["approved_groups"] == 0
    assert result["roles"]["decision"]["groups_by_stage"]["approved"] == 1
    assert result["roles"]["decision"]["unbound_approved_examples"] == 1
    with pytest.raises(ValueError):
        readiness(database, {"embedding": True})

def test_readiness_without_targets_reports_counts_only(tmp_path):
    from local_ai_hub.model_pipeline import ModelPipelineStore

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    result = readiness(store.path)

    assert result["qualification"] == "not_assessed"
    assert result["target_status"] == "not_configured"
    assert set(result["roles"]) == {"decision", "embedding", "preprocessing"}
    assert all(role["approved_groups"] == 0 for role in result["roles"].values())
    assert all(role["minimum_groups_for_split"] == 3 for role in result["roles"].values())
    assert all(role["missing_approved_groups_for_split"] == 3 for role in result["roles"].values())
    assert all("target_groups" not in role for role in result["roles"].values())


def test_readiness_cli_supports_counts_only(capsys, monkeypatch, tmp_path):
    import json
    import sys

    from local_ai_hub.model_pipeline import ModelPipelineStore
    from tools.model_training.data_readiness import main

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    monkeypatch.setattr(sys, "argv", ["data_readiness", "--database", str(store.path)])

    main()
    result = json.loads(capsys.readouterr().out)

    assert result["qualification"] == "not_assessed"
    assert result["target_status"] == "not_configured"
    assert set(result["roles"]) == {"decision", "embedding", "preprocessing"}


@pytest.mark.parametrize("targets", [["embedding"], 1, True, "embedding"])
def test_readiness_rejects_non_mapping_targets_before_database_access(tmp_path, targets):
    with pytest.raises(ValueError, match="targets must map"):
        readiness(tmp_path / "does-not-exist.sqlite3", targets)


@pytest.mark.parametrize("targets", [None, ["embedding"], 1, True, "embedding"])
def test_readiness_cli_rejects_explicit_non_object_targets(capsys, monkeypatch, tmp_path, targets):
    import json
    import sys

    from tools.model_training.data_readiness import main

    targets_file = tmp_path / "targets.json"
    targets_file.write_text(json.dumps(targets), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "data_readiness", "--database", str(tmp_path / "does-not-exist.sqlite3"),
        "--targets", str(targets_file),
    ])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "--targets must contain a JSON object" in captured.err


def test_unbound_direct_decision_approval_does_not_count_as_reviewed(tmp_path):
    from local_ai_hub.model_pipeline import ModelPipelineStore

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    row = store.record({
        "task_types": ["decision"], "role": "context_budget",
        "input": {"features": {"current_tokens": 400}},
        "contract_version": "fixture-v1", "group_id": "unbound-group",
        "provenance": {"source": "synthetic-fixture"},
    }, capture_authorized=True)
    store.transition(row["record_id"], "normalized", {"fixture": True})
    store.transition(row["record_id"], "candidate", {"teacher_verified": False})
    store.transition(row["record_id"], "approved", {
        "reviewer": "fixture", "reason": "unbound synthetic approval", "label": "compact",
    })

    result = readiness(store.path, {"decision": 1})
    assert result["roles"]["decision"]["approved_groups"] == 0
    assert result["roles"]["decision"]["unbound_approved_examples"] == 1


def test_decision_review_counts_bind_specific_category(tmp_path):
    from local_ai_hub.model_pipeline import ModelPipelineStore

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    for index, category in enumerate(("context_budget", "model_route")):
        row = store.record({
            "task_types": ["decision", "context_budget", "model_route"],
            "role": category, "input": {"features": {"size": index + 1}},
            "contract_version": "fixture-v1", "group_id": f"fixture-group-{index}",
            "provenance": {"source": "synthetic-fixture"},
        }, capture_authorized=True)
        for stage, event in (
            ("normalized", {"fixture": True}),
            ("candidate", {"task": "decision", "teacher_verified": False}),
            ("approved", {"reviewer": "fixture", "reason": "checked", "label": "compact",
                          "human_approved": True}),
        ):
            store.transition(row["record_id"], stage, event)

    result = readiness(store.path, {"decision": 3, "context_budget": 2, "model_route": 2})
    assert result["roles"]["decision"]["approved_groups"] == 2
    for category in ("context_budget", "model_route"):
        assert result["roles"][category]["approved_groups"] == 1
        assert result["roles"][category]["groups_by_stage"]["approved"] == 1
        assert result["roles"][category]["missing_groups"] == 1


def test_decision_preflight_checks_trainer_and_reports_closed_labels(tmp_path):
    from test_shared_training_pipeline_acceptance import _sample
    from tools.model_training.data_readiness import decision_preflight

    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    empty_decision = decision_preflight(database, "context_budget")
    assert empty_decision["reason"] == "no_approved_examples"
    assert empty_decision["minimum_groups_for_split"] == 3
    assert empty_decision["missing_approved_groups_for_split"] == 3
    assert empty_decision["allowed_labels"]
    assert empty_decision["abstention_supported"] is True
    with pytest.raises(ValueError, match="invalid decision category"):
        decision_preflight(database, "unknown")
    for index in range(40):
        row = store.record(_sample(index), capture_authorized=True)
        for stage, event in (
            ("normalized", {"fixture": True}),
            ("candidate", {"fixture": True}),
            ("approved", {"reviewer": "fixture", "reason": "synthetic",
                          "label": "compact" if index % 2 == 0 else "standard", "human_approved": True}),
        ):
            store.transition(row["record_id"], stage, event)
    result = decision_preflight(database, "context_budget")
    assert result["status"] == "trainable"
    assert result["split_policy"] == "forward_available_v1"
    assert result["qualification"] == "not_assessed"
    assert sum(split["examples"] for split in result["splits"].values()) == 40
    assert sum(sum(split["labels"].values()) for split in result["splits"].values()) == 40
    assert "synthetic-fixture" not in str(result)


@pytest.mark.parametrize("arguments", [("--teacher-backlog",), ("--decision-role", "context_budget")])
def test_readiness_script_direct_entrypoint_resolves_role_imports(tmp_path, arguments):
    database = tmp_path / "pipeline.sqlite3"
    ModelPipelineStore(database)
    root = Path(__file__).resolve().parents[1]
    script = root / "tools" / "model_training" / "data_readiness.py"
    result = subprocess.run(
        [sys.executable, str(script), "--database", str(database), *arguments],
        cwd=root, capture_output=True, text=True, timeout=15,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    if arguments[0] == "--teacher-backlog":
        assert payload["teacher_backlog"] == {"decision": 0, "embedding": 0, "preprocessing": 0}
    else:
        assert payload["decision_preflight"]["context_budget"]["reason"] == "no_approved_examples"


def test_readiness_does_not_count_blank_approved_group_as_independent(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    record = store.record({
        "task_types": ["embedding"],
        "input": {"query": "synthetic fixture"},
        "contract_version": "fixture-v1",
        "group_id": "fixture-group",
        "provenance": {"source": "synthetic-fixture"},
    }, capture_authorized=True)
    record_id = record["record_id"]
    store.transition(record_id, "normalized", {"normalizer": "fixture"})
    store.transition(record_id, "candidate", {
        "task": "embedding", "teacher_verified": True,
    })
    with closing(sqlite3.connect(database)) as db, db:
        # Model a legacy unbound approved row to exercise readiness defenses.
        db.execute("UPDATE examples SET stage='approved', group_id='' WHERE record_id=?", (record_id,))
        db.execute(
            "INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, 'approved', ?, ?)",
            (record_id, json.dumps({"reviewer": "fixture-reviewer", "reason": "synthetic check", "label": "positive"}), 0.0),
        )

    report = readiness(database, {"embedding": 3})

    assert report["roles"]["embedding"]["approved_groups"] == 0
    assert report["roles"]["embedding"]["unbound_approved_examples"] == 1
    assert report["roles"]["embedding"]["missing_approved_groups_for_split"] == 3
