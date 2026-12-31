import pytest
from contextlib import closing
import json
import sqlite3
import subprocess
import sys

from tools.model_training.select_review import select


def test_review_prioritizes_errors_and_balances_roles_without_group_repeats():
    def row(id, group, role, quality, feedback=None, stage="raw"):
        return {"record_id": id, "group_id": group, "task_types": [role], "stage": stage,
                "sample": {"quality": quality, "feedback": feedback}}

    records = [row("a", "g1", "decision", {}),
               row("b", "g2", "decision", {"confidence": .2, "disagreement": True}),
               row("c", "g2", "embedding", {"error": True}),
               row("d", "g3", "embedding", {}, {"corrected": True}),
               row("e", "g4", "decision", {}, stage="approved")]
    selected = select(records, 3)
    assert [item["record_id"] for item in selected] == ["b", "d", "a"]
    assert selected[0]["reasons"] == ["low_confidence", "disagreement"]
    with pytest.raises(ValueError):
        select(records, 0)


def test_review_uses_teacher_proposal_confidence():
    records = [{"record_id": "a", "group_id": "a", "task_types": ["embedding"],
                "stage": "candidate", "sample": {}, "proposal": {"confidence": .3}},
               {"record_id": "b", "group_id": "b", "task_types": ["embedding"],
                "stage": "raw", "sample": {}}]
    assert select(records, 1) == [{"record_id": "a", "role": "embedding", "reasons": ["low_confidence"]}]


def test_review_cli_reads_candidate_events_without_printing_content(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE examples(record_id, group_id, stage, task_types, sample_json)")
        db.execute("CREATE TABLE example_events(seq, record_id, stage, event_json)")
        db.execute("INSERT INTO examples VALUES (?, ?, ?, ?, ?)",
                   ("a", "g", "candidate", '["embedding"]', '{"input":"private fixture"}'))
        db.execute("INSERT INTO example_events VALUES (?, ?, ?, ?)",
                   (1, "a", "candidate", '{"confidence":0.2}'))
    output = subprocess.check_output([sys.executable, "-m", "tools.model_training.select_review",
                                      "--database", str(database), "--confirm-local-review"], text=True)
    assert "private fixture" not in output
    assert json.loads(output) == [{"record_id": "a", "role": "embedding", "reasons": ["low_confidence"]}]
