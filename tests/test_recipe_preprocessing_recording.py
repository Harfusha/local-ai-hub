import hashlib
import json

import pytest

from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from local_ai_hub.recipe_preprocessing_benchmark import METHOD, preprocessing_comparison_identity
from local_ai_hub.recipe_preprocessing_recording import run_recorded_preprocessing_comparison
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@pytest.fixture
def inputs():
    cases = [{"id": "case", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    candidates = selected_stock_recipe_candidates("preprocessing")
    arms = {arm: {"candidate": candidate, "spec": {
        "role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": digest({
            "cases": cases, "output_schema": schema})}, "seed": 0,
        "methodology": {"id": METHOD}, "config": candidate["recipe"],
    }} for arm, candidate in zip(("baseline", "candidate"), candidates)}
    return arms, dict(cases=cases, output_schema=schema, hardware_sha256="a" * 64)


class Owner:
    def __init__(self, arms):
        self.arms, self.calls = arms, []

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
        return True


def test_record_once_without_trusting_measurements(tmp_path, inputs):
    arms, kwargs = inputs
    owner = Owner(arms)
    auth = preprocessing_comparison_identity(arms, **kwargs)
    result = run_recorded_preprocessing_comparison(tmp_path, owner, arms, **kwargs, authorized_comparison_id=auth)
    assert result["status"] == "observed_unreviewed"
    store = RecipeCandidateStore(tmp_path)
    for arm in arms.values():
        record = store.find_experiment(canonical_experiment_identity(arm["candidate"], arm["spec"]))
        assert record["status"] == "unverified_attempt"
    repeat = run_recorded_preprocessing_comparison(tmp_path, owner, arms, **kwargs, authorized_comparison_id=auth)
    assert repeat["status"] == "already_claimed_or_attempted"
    assert owner.calls == ["baseline", "candidate"]


def test_invalid_authorization_creates_no_store(tmp_path, inputs):
    arms, kwargs = inputs
    with pytest.raises(ValueError, match="authorization_required"):
        run_recorded_preprocessing_comparison(tmp_path, Owner(arms), arms, **kwargs, authorized_comparison_id="wrong")
    assert not list(tmp_path.iterdir())
