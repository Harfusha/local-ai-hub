from copy import deepcopy
import hashlib
import json

import pytest

from local_ai_hub.recipe_preprocessing_baselines import load_preprocessing_baseline
from local_ai_hub.recipe_preprocessing_benchmark import METHOD, preprocessing_comparison_identity
from local_ai_hub.recipe_preprocessing_recording import run_recorded_preprocessing_comparison
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates
from local_ai_hub.recipe_candidate_store import canonical_experiment_identity


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def fixture():
    cases = [{"id": "a", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    candidate = selected_stock_recipe_candidates("preprocessing")[-1]
    spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": digest({
        "cases": cases, "output_schema": schema})}, "seed": 0, "methodology": {"id": METHOD}}
    arms = {"baseline": {"candidate": candidate, "spec": {**spec, "config": candidate["recipe"]}},
            "candidate": {"candidate": candidate, "spec": {**spec, "config": {"batch_size": 128}}}}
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


def test_second_candidate_reuses_signed_baseline(tmp_path):
    arms, inputs = fixture()
    owner = Owner(arms)
    first = run_recorded_preprocessing_comparison(
        tmp_path, owner, arms, **inputs, authorized_comparison_id=preprocessing_comparison_identity(arms, **inputs))
    assert first["baseline_cache_saved"] and owner.calls == ["baseline", "candidate"]
    second_arms = deepcopy(arms)
    second_arms["candidate"]["spec"]["config"] = {"threads": 2}
    owner = Owner(second_arms)
    second = run_recorded_preprocessing_comparison(
        tmp_path, owner, second_arms, **inputs,
        authorized_comparison_id=preprocessing_comparison_identity(second_arms, **inputs))
    assert second["baseline_reused"] and owner.calls == ["candidate"]
    assert second["evaluation"]["cases"]["baseline"] == first["evaluation"]["cases"]["baseline"]
    assert second["trusted_measurements"] == []


def test_tampered_baseline_fails_closed(tmp_path):
    arms, inputs = fixture()
    first = run_recorded_preprocessing_comparison(
        tmp_path, Owner(arms), arms, **inputs,
        authorized_comparison_id=preprocessing_comparison_identity(arms, **inputs))
    path = next((tmp_path / "recipe-preprocessing-baselines").glob("*.json"))
    envelope = json.loads(path.read_text())
    envelope["body"]["rows"][0]["elapsed_ms"] = 1
    path.write_text(json.dumps(envelope))
    baseline = arms["baseline"]
    identity = first["evaluation"]["identities"]["baseline"]
    with pytest.raises(ValueError, match="verification_failed"):
        load_preprocessing_baseline(tmp_path,
            experiment_id=canonical_experiment_identity(baseline["candidate"], baseline["spec"]),
            identity=identity, cases=inputs["cases"], output_schema=inputs["output_schema"])


def test_candidate_failure_keeps_cleaned_baseline_for_next_experiment(tmp_path):
    arms, inputs = fixture()
    owner = Owner(arms)
    original = owner.execute

    def fail_candidate(prompt, arm, experiment_id):
        if arm == "candidate":
            raise RuntimeError("candidate failed")
        return original(prompt, arm, experiment_id)

    owner.execute = fail_candidate
    with pytest.raises(RuntimeError, match="candidate failed"):
        run_recorded_preprocessing_comparison(
            tmp_path, owner, arms, **inputs, authorized_comparison_id=preprocessing_comparison_identity(arms, **inputs))
    next_arms = deepcopy(arms)
    next_arms["candidate"]["spec"]["config"] = {"threads": 2}
    next_owner = Owner(next_arms)
    result = run_recorded_preprocessing_comparison(
        tmp_path, next_owner, next_arms, **inputs,
        authorized_comparison_id=preprocessing_comparison_identity(next_arms, **inputs))
    assert result["baseline_reused"] and next_owner.calls == ["candidate"]


def test_unconfirmed_baseline_cleanup_never_signs_or_runs_candidate(tmp_path):
    arms, inputs = fixture()
    owner = Owner(arms)
    owner.close = lambda: False
    with pytest.raises(RuntimeError, match="cleanup_unconfirmed"):
        run_recorded_preprocessing_comparison(
            tmp_path, owner, arms, **inputs, authorized_comparison_id=preprocessing_comparison_identity(arms, **inputs))
    assert owner.calls == ["baseline"]
    assert not (tmp_path / "recipe-preprocessing-baselines").exists()
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    candidate = arms["candidate"]
    store = RecipeCandidateStore(tmp_path)
    candidate_id = canonical_experiment_identity(candidate["candidate"], candidate["spec"])
    assert store.find_experiment(candidate_id) is None
    assert not store.has_execution_claim(candidate_id)
