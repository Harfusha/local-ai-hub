from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
from local_ai_hub.recipe_task_qualification_adapter import inspect_task_qualification_for_recipe


def _candidate():
    return {
        "id": "candidate-nomic-cpu",
        "qualification_status": "candidate",
        "role": "embedding",
        "model_identity": {"id": "approved/nomic", "revision": "q5-r1", "sha256": "a" * 64},
        "runtime_identity": {"id": "llama-cpp", "version": "b13584", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"], "min_ram_gib": 8},
        "recipe": {"threads": 4, "context": 4096},
    }


def _spec():
    return {
        "workload": {"suite_id": "embedding-heldout-v1", "data_sha256": "c" * 64},
        "seed": 13,
        "methodology": {"id": "task-quality-latency-v1"},
    }


def test_missing_records_produce_only_unverified_refusal():
    candidate, spec = _candidate(), _spec()

    result = inspect_task_qualification_for_recipe(candidate, spec, None, None)

    assert result["experiment_id"] == canonical_experiment_identity(candidate, spec)
    assert result["status"] == "unverified_attempt"
    assert result["trusted_measurements"] == []
    assert result["evidence_origin_authenticated"] is False
    assert "task_qualification_run_missing" in result["reasons"]
    assert "task_qualification_receipt_missing" in result["reasons"]


def test_caller_claimed_success_cannot_clear_recipe_proof_gaps():
    candidate, spec = _candidate(), _spec()
    run = {
        "schema": "task_qualification_run.v1",
        "run_id": "run-1",
        "complete": True,
        "identity_recheck": "matched",
        "measurement_mode": "live",
        "suite_version": spec["workload"]["suite_id"],
        "inventory": {
            "model": candidate["model_identity"]["id"],
            "model_digest": candidate["model_identity"]["sha256"],
            "provider": candidate["runtime_identity"]["id"],
            "runtime_version": candidate["runtime_identity"]["version"],
        },
        "scope": {"task_kind": "embedding"},
        "host_measurements": [{"device_kind": "cpu", "measured": True}],
        # Deliberately hostile input claims every required recipe flag.
        "native_execution": True,
        "physical_device_placement": True,
        "cleanup_confirmed": True,
        "runtime_closure_sha256": candidate["runtime_identity"]["closure_sha256"],
    }
    qualification = {
        "receipt_id": "task-eval-run-1",
        "run_id": "run-1",
        "suite_version": spec["workload"]["suite_id"],
        "dataset_hash": spec["workload"]["data_sha256"],
        "evidence_artifact_id": "art_run",
        "passed": True,
        "operator_reviewed": True,
        "physical_device_placement": True,
        "cleanup_confirmed": True,
        "runtime_closure_sha256": candidate["runtime_identity"]["closure_sha256"],
    }

    result = inspect_task_qualification_for_recipe(
        candidate, spec, run, qualification, run_artifact_id="art_run",
    )

    assert result["status"] == "unverified_attempt"
    assert result["trusted_measurements"] == []
    assert "task_qualification_origin_unattested" in result["reasons"]
    assert "runtime_closure_sha256_unattested" in result["reasons"]
    assert "cleanup_receipt_unattested" in result["reasons"]


def test_mismatched_artifact_link_is_reported_without_elevating_evidence():
    candidate, spec = _candidate(), _spec()
    run = {"schema": "task_qualification_run.v1", "run_id": "run-1"}
    qualification = {"run_id": "run-1", "evidence_artifact_id": "art-other"}

    result = inspect_task_qualification_for_recipe(
        candidate, spec, run, qualification, run_artifact_id="art-run",
    )

    assert result["status"] == "unverified_attempt"
    assert result["trusted_measurements"] == []
    assert "persisted_run_artifact_link_mismatch" in result["reasons"]


def test_run_must_bind_canonical_recipe_experiment_identity():
    candidate, spec = _candidate(), _spec()
    run = {"schema": "task_qualification_run.v1", "recipe_experiment_id": canonical_experiment_identity(candidate, spec)}

    result = inspect_task_qualification_for_recipe(candidate, spec, run, {})

    assert "recipe_experiment_identity_mismatch_or_unattested" not in result["reasons"]
    assert result["status"] == "unverified_attempt"
    assert result["trusted_measurements"] == []

    run["recipe_experiment_id"] = "0" * 64
    result = inspect_task_qualification_for_recipe(candidate, spec, run, {})
    assert "recipe_experiment_identity_mismatch_or_unattested" in result["reasons"]
    assert result["trusted_measurements"] == []


def test_invalid_candidate_identity_does_not_issue_recipe_evidence():
    result = inspect_task_qualification_for_recipe({}, {}, {}, {})

    assert result["experiment_id"] is None
    assert result["status"] == "unverified_attempt"
    assert result["trusted_measurements"] == []
    assert "recipe_experiment_identity_invalid" in result["reasons"]


def test_suite_binding_requires_matching_actual_run_and_qualification():
    candidate, spec = _candidate(), _spec()
    suite_id = spec["workload"]["suite_id"]
    run = {"schema": "task_qualification_run.v1", "run_id": "run-1",
           "suite_version": suite_id, "scope": {"task_kind": "embedding"}}
    qualification = {"run_id": "run-1", "suite_version": suite_id,
                     "dataset_hash": spec["workload"]["data_sha256"]}
    reason = "qualification_suite_identity_mismatch_or_unattested"

    matching = inspect_task_qualification_for_recipe(candidate, spec, run, qualification)
    assert reason not in matching["reasons"]
    assert matching["status"] == "unverified_attempt"
    assert matching["trusted_measurements"] == []

    for run_suite, receipt_suite in (
        ("previous-suite", suite_id),
        (None, suite_id),
        (suite_id, "previous-suite"),
        (suite_id, None),
    ):
        result = inspect_task_qualification_for_recipe(
            candidate, spec, {**run, "suite_version": run_suite},
            {**qualification, "suite_version": receipt_suite},
        )
        assert reason in result["reasons"]
        assert result["status"] == "unverified_attempt"
        assert result["trusted_measurements"] == []
        assert result["evidence_origin_authenticated"] is False


def test_run_binding_requires_an_explicit_matching_run_id():
    candidate, spec = _candidate(), _spec()
    reason = "qualification_run_binding_mismatch_or_unattested"
    for run_id, qualification_id in (
        ("run-1", "run-1"),
        ("run-1", "run-2"),
        ("run-1", None),
        (None, None),
        ("", ""),
        (" ", " "),
        (1, 1),
    ):
        result = inspect_task_qualification_for_recipe(
            candidate, spec, {"run_id": run_id}, {"run_id": qualification_id},
        )
        assert (reason in result["reasons"]) == (run_id != "run-1" or qualification_id != "run-1")
        assert result["status"] == "unverified_attempt"
        assert result["trusted_measurements"] == []
