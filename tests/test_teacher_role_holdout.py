import hashlib
import json

import pytest

from test_decision_teacher_training import _resign, _synthetic_manifest
from tools.model_training.evaluate_teacher_holdout import evaluate_teacher_holdout


def test_teacher_holdout_accepts_bound_decision_role(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    gold = []
    for row in manifest["examples"]:
        if row["split"] != "test":
            continue
        pressure = row["sample"]["input"]["features"]["pressure"]
        encoded = json.dumps(row["sample"]["input"], ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()
        gold.append({"record_id": row["record_id"], "group_id": row["group_id"],
                     "input_sha256": hashlib.sha256(encoded).hexdigest(),
                     "independent_of_teacher": True, "reviewer": "synthetic-fixture",
                     "reviewed_at": "2026-01-01T00:00:00Z",
                     "label": {"selected": None if pressure == "uncertain" else pressure,
                               "abstain": pressure == "uncertain"}})
    result = evaluate_teacher_holdout(tmp_path / "synthetic.sqlite3", manifest, gold,
                                      teacher_model="primary", teacher_revision="r1")
    assert result["task"] == "decision"
    assert result["manifest_task_type"] == "context_budget"
    assert result["accuracy_all"] == 1
    manifest["examples"][0]["sample"]["role"] = "different_role"
    _resign(manifest)
    with pytest.raises(ValueError, match="manifest role"):
        evaluate_teacher_holdout(tmp_path / "synthetic.sqlite3", manifest, gold,
                                 teacher_model="primary", teacher_revision="r1")
