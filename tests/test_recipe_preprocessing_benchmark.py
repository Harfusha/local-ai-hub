import hashlib
import json

import pytest

from local_ai_hub.recipe_preprocessing_benchmark import (
    METHOD, preprocessing_comparison_identity, run_recipe_preprocessing_comparison,
)
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@pytest.fixture
def comparison():
    cases = [{"id": "case1", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    dataset = digest({"cases": cases, "output_schema": schema})
    candidates = selected_stock_recipe_candidates("preprocessing")
    arms = {arm: {"candidate": candidate, "spec": {
        "role": "preprocessing", "workload": {"suite_id": "grounded-fixture", "data_sha256": dataset},
        "seed": 7, "methodology": {"id": METHOD}, "config": candidate["recipe"],
    }} for arm, candidate in zip(("baseline", "candidate"), candidates)}
    return arms, {"cases": cases, "output_schema": schema, "hardware_sha256": "a" * 64}


class Owner:
    def __init__(self):
        self.active = None
        self.closed = False
        self.calls = []

    def admit(self, candidate, spec, experiment_id):
        self.active = experiment_id
        return True

    def current(self, experiment_id):
        return self.active == experiment_id

    def execute(self, prompt, arm, experiment_id):
        self.calls.append(arm)
        candidate, spec = self.arms[arm]["candidate"], self.arms[arm]["spec"]
        return {"identity": {"artifact_sha256": candidate["model_identity"]["sha256"],
                             "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
                             "hardware_sha256": "a" * 64, "generation_sha256": digest(spec["config"])},
                "input_sha256": digest(prompt), "text": '{"name":"Alpha"}', "complete": True,
                "elapsed_ms": 10, "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 0}

    def close(self):
        self.closed = True
        return True


def test_paired_results_are_bound_and_never_promoted(comparison):
    arms, inputs = comparison
    owner = Owner()
    owner.arms = arms
    identity = preprocessing_comparison_identity(arms, **inputs)
    result = run_recipe_preprocessing_comparison(owner, arms, authorized_comparison_id=identity, **inputs)
    assert owner.calls == ["baseline", "candidate"] and owner.closed
    assert result["measurements"]["candidate"]["quality_score"] == 1
    assert result["measurements"]["candidate"]["duration_ms"] == 10
    assert result["trusted_measurements"] == [] and result["activation_authorized"] is False


def test_power_and_startup_observations_reach_recipe_metrics(comparison):
    arms, inputs = comparison
    owner = Owner()
    owner.arms = arms
    execute = owner.execute

    def measured(prompt, arm, experiment_id):
        return {**execute(prompt, arm, experiment_id), "energy_j": 2.5, "cold_start_ms": 3}

    owner.execute = measured
    identity = preprocessing_comparison_identity(arms, **inputs)
    result = run_recipe_preprocessing_comparison(owner, arms, authorized_comparison_id=identity, **inputs)
    for metrics in result["measurements"].values():
        assert metrics["energy_j"] == 2.5
        assert metrics["cold_start_ms"] == 3
        assert metrics["duration_ms"] == 10


def test_changed_workload_and_missing_cleanup_fail_closed(comparison):
    arms, inputs = comparison
    identity = preprocessing_comparison_identity(arms, **inputs)
    owner = Owner()
    owner.arms = arms
    with pytest.raises(ValueError, match="authorization_required"):
        run_recipe_preprocessing_comparison(owner, arms, authorized_comparison_id="wrong", **inputs)
    assert not owner.calls
    owner.close = lambda: False
    with pytest.raises(RuntimeError, match="cleanup_unconfirmed"):
        run_recipe_preprocessing_comparison(owner, arms, authorized_comparison_id=identity, **inputs)
    inputs["cases"][0]["source"] = "changed"
    with pytest.raises(ValueError, match="workload_mismatch"):
        preprocessing_comparison_identity(arms, **inputs)


def test_bad_baseline_never_executes_candidate(comparison):
    arms, inputs = comparison
    owner = Owner()
    owner.arms = arms
    original = owner.execute

    def bad_baseline(*args):
        response = original(*args)
        response["text"] = '{"name":"Wrong"}'
        return response

    owner.execute = bad_baseline
    identity = preprocessing_comparison_identity(arms, **inputs)
    with pytest.raises(RuntimeError, match="baseline_quality_gate_failed"):
        run_recipe_preprocessing_comparison(owner, arms, authorized_comparison_id=identity, **inputs)
    assert owner.calls == ["baseline"] and owner.closed


def test_external_schema_reference_is_rejected_before_execution(comparison):
    from local_ai_hub.preprocessing_paired_benchmark import validate_grounded_cases

    _, inputs = comparison
    inputs["output_schema"]["properties"]["name"] = {"$ref": "https://example.org/schema"}
    with pytest.raises(ValueError, match="references are not allowed"):
        validate_grounded_cases(inputs["cases"], inputs["output_schema"])
