from __future__ import annotations

import pytest

from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from local_ai_hub.recipe_experiment_scheduler import run_recipe_experiment_schedule
from local_ai_hub.recipe_task_execution_adapter import RecipeTaskExecutionAdapter


def _candidate() -> dict:
    return {
        "id": "recipe-cpu",
        "qualification_status": "candidate",
        "role": "embedding",
        "model_identity": {"id": "approved/nomic", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "llama-cpu", "version": "b13584", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"], "min_ram_gib": 8},
        "recipe": {"threads": 4},
    }


def _spec() -> dict:
    return {
        "workload": {"suite_id": "embedding-v1", "data_sha256": "c" * 64},
        "seed": 7,
        "methodology": {"id": "quality-latency-v1"},
    }


@pytest.mark.parametrize("provenance, accepted", [
    ({"model_sha256": "a" * 64, "declared_revision": "rev-1"}, True),
    ({"model_sha256": "d" * 64, "declared_revision": "rev-1"}, False),
    ({"model_sha256": "a" * 64, "declared_revision": "other"}, False),
    ({"model_sha256": "a" * 64}, False),
])
def test_owned_run_rejects_mismatched_model_provenance(monkeypatch, provenance, accepted):
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    adapter = RecipeTaskExecutionAdapter()
    result = {"recipe_experiment_id": identity, "candidate_provenance": provenance}
    adapter._last_run = (identity, result, adapter._run_digest(result))
    monkeypatch.setattr("local_ai_hub.task_qualification.evaluate_task_qualification",
                        lambda run, reviewed: {})
    if accepted:
        assert adapter.inspect_owned_run(candidate, spec, identity, result)["trusted_measurements"] == []
    else:
        with pytest.raises(ValueError, match="recipe_task_model_provenance_mismatch"):
            adapter.inspect_owned_run(candidate, spec, identity, result)


def test_owned_run_reports_observed_identity_but_keeps_missing_receipts_untrusted(monkeypatch):
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    adapter = RecipeTaskExecutionAdapter()
    result = {
        "recipe_experiment_id": identity,
        "candidate_provenance": {"model_sha256": "a" * 64, "declared_revision": "rev-1"},
        "inventory": {"model_digest": "a" * 64, "runtime_version": "b13584"},
        "cleanup_observation": "model_not_resident",
    }
    adapter._last_run = (identity, result, adapter._run_digest(result))
    monkeypatch.setattr("local_ai_hub.task_qualification.evaluate_task_qualification",
                        lambda run, reviewed: {"qualified": False})

    report = adapter.inspect_owned_run(candidate, spec, identity, result)

    assert report["observed_evidence"] == {
        "model": {
            "expected_sha256": "a" * 64,
            "observed_sha256": "a" * 64,
            "digest_status": "matched",
            "revision_status": "matched_observation",
        },
        "runtime": {
            "expected_version": "b13584",
            "observed_version": "b13584",
            "version_status": "matched",
            "expected_closure_sha256": "b" * 64,
            "observed_closure_sha256": None,
            "closure_status": "receipt_missing",
        },
        "cleanup": {"observation": "model_not_resident", "receipt_status": "receipt_missing"},
    }
    assert report["trusted_measurements"] == []
    assert report["blockers"] == [
        "exact_model_revision_receipt_missing", "runtime_closure_receipt_missing", "cleanup_receipt_missing",
    ]


def test_owned_run_marks_missing_observations_unknown_not_mismatch(monkeypatch):
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    adapter = RecipeTaskExecutionAdapter()
    result = {"recipe_experiment_id": identity}
    adapter._last_run = (identity, result, adapter._run_digest(result))
    monkeypatch.setattr("local_ai_hub.task_qualification.evaluate_task_qualification",
                        lambda run, reviewed: {"qualified": False})

    report = adapter.inspect_owned_run(candidate, spec, identity, result)

    assert report["observed_evidence"]["model"]["digest_status"] == "unknown"
    assert report["observed_evidence"]["runtime"]["version_status"] == "unknown"
    assert report["observed_evidence"]["runtime"]["closure_status"] == "receipt_missing"
    assert report["observed_evidence"]["cleanup"]["observation"] == "unknown"
    assert report["trusted_measurements"] == []


def test_adapter_reports_exact_missing_owned_evidence_services():
    adapter = RecipeTaskExecutionAdapter()

    assert adapter.blocker == {
        "schema": "hub-recipe-task-execution-adapter-blocker/1",
        "status": "blocked",
        "execution_supported": False,
        "trusted_measurements": [],
        "reasons": [
            "recipe_bound_task_execution_api_missing",
            "task_run_origin_authentication_missing",
            "exact_model_revision_receipt_missing",
            "installed_artifact_admission_unavailable",
            "runtime_closure_receipt_missing",
            "cleanup_receipt_missing",
        ],
    }


def test_scheduler_never_calls_runner_or_accepts_task_qualification_as_recipe_evidence(tmp_path):
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    adapter = RecipeTaskExecutionAdapter()
    runner_calls: list[str] = []

    def guarded_runner(candidate, spec, experiment_id):
        runner_calls.append(experiment_id)
        return adapter.runner(candidate, spec, experiment_id)

    result = run_recipe_experiment_schedule(
        RecipeCandidateStore(tmp_path),
        [{"candidate": candidate, "spec": spec, "baseline": True}],
        authorized_experiment_ids={identity},
        max_experiments=1,
        is_installed_and_admitted=adapter.is_installed_and_admitted,
        runner=guarded_runner,
        verify_receipts=adapter.verify_receipts,
    )

    assert result["run_count"] == 0
    assert result["execution"] == {
        "performed": False,
        "install_performed": False,
        "activation_performed": False,
    }
    assert result["results"] == [{"experiment_id": identity, "baseline": True, "status": "admission_denied"}]
    assert runner_calls == []


def test_runner_and_receipt_verifier_refuse_direct_untrusted_inputs():
    adapter = RecipeTaskExecutionAdapter()
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    task_qualification_claim = {
        "schema": "task_qualification_run.v1",
        "complete": True,
        "identity_recheck": "matched",
        "measurement_mode": "live",
        "inventory": {
            "model": candidate["model_identity"]["id"],
            "model_digest": candidate["model_identity"]["sha256"],
            "provider": candidate["runtime_identity"]["id"],
            "runtime_version": candidate["runtime_identity"]["version"],
        },
    }

    assert adapter.is_installed_and_admitted(candidate, spec, identity) is False
    with pytest.raises(RuntimeError, match="recipe_bound_task_execution_api_missing"):
        adapter.runner(candidate, spec, identity)
    assert adapter.verify_receipts(candidate, spec, identity, task_qualification_claim) is None


def test_recipe_suite_binds_data_seed_and_methodology(monkeypatch):
    import hashlib
    import json

    suite = {
        "schema": "task_qualification_suite.v1", "suite_version": "embedding-v1",
        "seed": 7, "methodology": {"id": "quality-latency-v1"},
        "scope": {"task_kind": "classify", "purpose": "log_level", "language": "en",
                  "domain": "general", "modality": "text", "output_schema_id": "bounded_assist.classify.v1",
                  "max_output_tokens": 128},
        "cases": [{"id": "case-1", "group": "repo-1", "text": "ERROR item",
                   "labels": ["ERROR", "INFO"], "expected": {"label": "ERROR"}}],
    }
    digest = hashlib.sha256(json.dumps(suite, sort_keys=True, ensure_ascii=False,
                                       separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    candidate, spec = _candidate(), _spec()
    spec["workload"]["data_sha256"] = digest
    identity = canonical_experiment_identity(candidate, spec)
    adapter = RecipeTaskExecutionAdapter()
    adapter.validate_suite(candidate, spec, identity, suite, max_calls=1)
    calls = []

    def run(runner, supplied_suite, **kwargs):
        calls.append((runner, supplied_suite, kwargs))
        return {"complete": True, "recipe_experiment_id": identity, "run_id": "test-run"}

    monkeypatch.setattr("local_ai_hub.task_qualification.run_task_cases", run)
    result = adapter.run_unverified_task(
        "runner", candidate, spec, identity, suite, authorized_experiment_id=identity,
        provider="llama_cpp", timeout_seconds=5, max_calls=1,
    )
    assert result["complete"] is True
    monkeypatch.setattr("local_ai_hub.task_qualification.evaluate_task_qualification",
                        lambda run, reviewed: {"reviewed": reviewed})
    summary = adapter.inspect_owned_run(candidate, spec, identity, result)
    assert summary["origin"] == "owned_in_process"
    assert summary["evaluation"] == {"reviewed": False}
    assert summary["trusted_measurements"] == []
    with pytest.raises(ValueError, match="recipe_task_run_origin_unverified"):
        adapter.inspect_owned_run(candidate, spec, identity, dict(result))
    assert adapter.is_owned_run(identity, result)
    assert not adapter.is_owned_run(identity, dict(result))
    assert not adapter.is_owned_run("wrong", result)
    result["complete"] = False
    assert not adapter.is_owned_run(identity, result)
    assert calls[0][2]["recipe_experiment_id"] == identity
    with pytest.raises(ValueError, match="recipe_experiment_not_authorized"):
        adapter.run_unverified_task(
            "runner", candidate, spec, identity, suite, authorized_experiment_id="wrong",
            provider="llama_cpp", timeout_seconds=5, max_calls=1,
        )
    assert len(calls) == 1

    def failed_run(*args, **kwargs):
        raise RuntimeError("runner failed")

    monkeypatch.setattr("local_ai_hub.task_qualification.run_task_cases", failed_run)
    with pytest.raises(RuntimeError, match="runner failed"):
        adapter.run_unverified_task(
            "runner", candidate, spec, identity, suite, authorized_experiment_id=identity,
            provider="llama_cpp", timeout_seconds=5, max_calls=1,
        )
    assert not adapter.is_owned_run(identity, result)
    with pytest.raises(ValueError, match="recipe_task_run_origin_unverified"):
        adapter.inspect_owned_run(candidate, spec, identity, result)
    changed = {**suite, "seed": 8}
    with pytest.raises(ValueError, match="recipe_task_suite_identity_mismatch"):
        adapter.validate_suite(candidate, spec, identity, changed, max_calls=1)


def test_adapter_rejects_mismatched_experiment_before_execution():
    adapter = RecipeTaskExecutionAdapter()
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    assert adapter.matches_experiment(candidate, spec, identity)
    changed = {**spec, "seed": spec["seed"] + 1}
    assert not adapter.matches_experiment(candidate, changed, identity)
    with pytest.raises(ValueError, match="recipe_experiment_identity_mismatch"):
        adapter.runner(candidate, changed, identity)
    assert not adapter.is_installed_and_admitted(candidate, changed, identity)
