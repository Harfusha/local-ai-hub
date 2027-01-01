import json
import math
import subprocess
import sys

import pytest

from tools.model_training.annotation_plan import plan_groups, with_readiness
from local_ai_hub.model_pipeline import ModelPipelineStore


def policy():
    return {"train_groups": 100, "dev_groups": 30,
            "accuracy_error": 0.05, "false_accept_limit": 0.01}


def test_bounds_and_multiple_roles():
    plan = plan_groups({"decision": policy(), "embedding": policy()}, 0.95)
    row = plan["roles"]["decision"]
    alpha = 0.05 / 4
    assert row["accuracy_test_groups"] == math.ceil(math.log(2 / alpha) / (2 * 0.05**2))
    assert row["zero_false_accept_negative_groups"] == math.ceil(math.log(alpha) / math.log1p(-0.01))
    assert row["conservative_total_groups"] == 130 + row["accuracy_test_groups"] + row["zero_false_accept_negative_groups"]
    assert plan["qualification"] == "not_assessed"
    assert plan_groups({"decision": policy()}, 0.95)["roles"]["decision"]["accuracy_test_groups"] < row["accuracy_test_groups"]


@pytest.mark.parametrize("field,value", [
    ("train_groups", True), ("dev_groups", 0), ("accuracy_error", float("nan")),
    ("accuracy_error", 1e-300), ("false_accept_limit", 1),
])
def test_invalid_policy(field, value):
    p = policy()
    p[field] = value
    with pytest.raises(ValueError):
        plan_groups({"decision": p}, 0.95)


def test_readiness_does_not_expose_samples(tmp_path):
    db = tmp_path / "fixture.sqlite3"
    store = ModelPipelineStore(db)
    store.record({"task_types": ["decision"], "role": "fixture",
                  "input": {"request": "synthetic private marker"},
                  "allowed_options": ["a", "b"], "contract_version": "v1",
                  "group_id": "fixture-1", "provenance": {"source": "synthetic-fixture"}},
                 capture_authorized=True)
    report = with_readiness(plan_groups({"decision": policy()}, 0.95), db)
    row = report["roles"]["decision"]
    assert row["reviewed_metadata"]["approved_groups"] == 0
    assert row["manifest_preflight"]["status"] == "not_buildable"
    assert "synthetic private marker" not in json.dumps(report)


def test_cli_policy(tmp_path):
    config = tmp_path / "policy.json"
    config.write_text(json.dumps({"confidence": 0.95, "roles": {"decision": policy()}}), encoding="utf-8")
    output = subprocess.check_output([sys.executable, "-B", "-m", "tools.model_training.annotation_plan",
                                      "--policy", str(config)], text=True)
    assert json.loads(output) == plan_groups({"decision": policy()}, 0.95)
