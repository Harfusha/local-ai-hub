import sqlite3
from contextlib import closing

import pytest

from tools.model_training.data_readiness import readiness


def test_readiness_counts_approved_groups_without_exposing_samples(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE examples(stage TEXT, task_types TEXT, group_id TEXT)")
        db.executemany("INSERT INTO examples VALUES (?, ?, ?)", [
            ("approved", '["embedding"]', "a"),
            ("approved", '["embedding"]', "a"),
            ("raw", '["embedding", "decision"]', "b"),
        ])
    result = readiness(database, {"embedding": 3, "decision": 2})
    assert result["roles"]["embedding"] == {
        "stages": {"approved": 2, "raw": 1}, "approved_groups": 1,
        "target_groups": 3, "missing_groups": 2,
    }
    assert result["roles"]["decision"]["missing_groups"] == 2
    assert result["qualification"] == "not_assessed"
    with pytest.raises(ValueError):
        readiness(database, {"embedding": True})
