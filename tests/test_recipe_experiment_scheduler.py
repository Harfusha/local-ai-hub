from __future__ import annotations

from local_ai_hub.recipe_candidate_store import (
    RecipeCandidateStore,
    TrustedRecipeEvidence,
    canonical_experiment_identity,
)
from local_ai_hub.recipe_experiment_scheduler import (
    RecipeExperimentScheduleError,
    plan_recipe_experiment_schedule,
    run_recipe_experiment_schedule,
)


def test_scheduler_rejects_cross_runtime_baseline_before_admission(tmp_path):
    import pytest
    from local_ai_hub.recipe_experiment_scheduler import RecipeExperimentScheduleError

    baseline = _candidate("baseline")
    other = _candidate("other")
    other["runtime_identity"] = {**other["runtime_identity"], "closure_sha256": "e" * 64}
    spec = _spec()
    calls = []
    admit, run, verify = _callbacks(calls=calls)
    with pytest.raises(RecipeExperimentScheduleError, match="comparison_mismatch"):
        run_recipe_experiment_schedule(
            RecipeCandidateStore(tmp_path),
            [_item(baseline, spec, baseline=True), _item(other, spec)],
            authorized_experiment_ids=[], max_experiments=2,
            is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
        )
    assert calls == []


def test_discovery_rejects_mismatched_experiment_identity(tmp_path):
    import pytest
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_discovery_experiments

    candidate, spec = _candidate("other"), _spec()
    plan = {"benchmark": {"schedule": [{
        "candidate_id": "other", "kind": "baseline", "experiment_id": "f" * 64,
        "scheduler_input": {"candidate": candidate, "spec": spec},
    }]}}
    with pytest.raises(RecipeExperimentScheduleError, match="identity_mismatch"):
        plan_recipe_discovery_experiments(RecipeCandidateStore(tmp_path), plan, max_experiments=1)


def test_select_independent_candidate_schedule(tmp_path):
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_discovery_experiments

    candidate, spec = _candidate("other"), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    plan = {"benchmark": {"schedule": [], "candidate_schedules": [
        {"candidate_id": "other", "schedule": [{
            "candidate_id": "other", "kind": "baseline", "experiment_id": identity,
            "scheduler_input": {"candidate": candidate, "spec": spec},
        }]},
    ]}}
    result = plan_recipe_discovery_experiments(RecipeCandidateStore(tmp_path), plan,
                                               max_experiments=1, candidate_id="other")
    assert result["results"][0]["candidate_id"] == "other"


def test_concurrent_execution_claim_is_single_use(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = RecipeCandidateStore(tmp_path)
    candidate, spec = _candidate(), _spec()
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(lambda _: store.claim_experiment(candidate, spec), range(8)))
    assert claims.count(True) == 1
    assert claims.count(False) == 7
    plan = plan_recipe_experiment_schedule(store, [_item(candidate, spec, baseline=True)], max_experiments=1)
    assert plan["results"][0]["status"] == "already_claimed_or_attempted"


def test_orphan_claim_is_never_scheduled_again(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    claims = tmp_path / "recipe-candidates" / "execution-claims"
    claims.mkdir(parents=True)
    (claims / (identity + ".claim")).write_text(identity, encoding="ascii")
    assert not store.claim_experiment(candidate, spec)
    plan = plan_recipe_experiment_schedule(store, [_item(candidate, spec, baseline=True)], max_experiments=1)
    assert plan["results"][0]["status"] == "already_claimed_or_attempted"


def _candidate(candidate_id: str = "recipe-cpu", *, threads: int = 4) -> dict:
    return {
        "id": candidate_id,
        "qualification_status": "candidate",
        "role": "embedding",
        "model_identity": {"id": "approved/nomic", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "llama-cpu", "version": "b13584", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"], "min_ram_gib": 8},
        "recipe": {"threads": threads, "batch_size": 16},
    }


def _spec(*, suite: str = "embedding-v1", seed: int = 7) -> dict:
    return {
        "workload": {"suite_id": suite, "data_sha256": "c" * 64},
        "seed": seed,
        "methodology": {"id": "quality-latency-v1"},
    }


def _item(candidate: dict, spec: dict, *, baseline: bool = False) -> dict:
    return {"candidate": candidate, "spec": spec, "baseline": baseline}


def _measurement(candidate: dict, spec: dict, *, experiment_id: str | None = None) -> dict:
    model = candidate["model_identity"]
    runtime = candidate["runtime_identity"]
    identity = experiment_id or canonical_experiment_identity(candidate, spec)
    return {
        "measurement_id": "measurement-1",
        "experiment_id": identity,
        "candidate_id": candidate["id"],
        "model_id": model["id"],
        "model_revision": model["revision"],
        "model_sha256": model["sha256"],
        "runtime_id": runtime["id"],
        "runtime_version": runtime["version"],
        "runtime_sha256": runtime["closure_sha256"],
        "completed": True,
        "truncated": False,
        "fallback_used": False,
        "synthetic": False,
        "native_execution": True,
        "physical_device_placement": True,
        "cleanup_confirmed": True,
        "receipt_sha256": "d" * 64,
        "quality_score": 0.91,
        "duration_ms": 600,
    }


def _callbacks(*, calls: list[str], admission: bool = True, result=None, raises=False):
    def admit(_candidate, _spec, experiment_id):
        calls.append("admit:" + experiment_id[:8])
        return admission

    def run(_candidate, _spec, experiment_id):
        calls.append("run:" + experiment_id[:8])
        if raises:
            raise RuntimeError("runner fault")
        return result if result is not None else {"outcome": {"status": "completed"}}

    def verify(candidate, spec, experiment_id, run_result):
        calls.append("verify:" + experiment_id[:8])
        if result is not None:
            return result
        return None

    return admit, run, verify


def test_scheduler_runs_supplied_baseline_first_and_keeps_order(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls)
    ids = {
        canonical_experiment_identity(row["candidate"], row["spec"])
        for row in (baseline, tuned)
    }

    def verified(candidate, spec, identity, result):
        verify(candidate, spec, identity, result)
        return [{**_measurement(candidate, spec, experiment_id=identity), "measurement_id": f"measurement-{i}",
                 "receipt_sha256": f"{i:064x}"} for i in range(3)]

    result = run_recipe_experiment_schedule(
        RecipeCandidateStore(tmp_path), [baseline, tuned], authorized_experiment_ids=ids,
        max_experiments=2, baseline_policy={"quality_floor": 0.9, "maximum_quality_spread": 0.02,
                                           "maximum_duration_ratio": 1.1},
        is_installed_and_admitted=admit, runner=run, verify_receipts=verified,
    )

    assert result["run_count"] == 2
    assert [row["baseline"] for row in result["results"]] == [True, False]
    assert [call.split(":", 1)[0] for call in calls] == ["admit", "run", "verify"] * 2


def test_unstable_or_below_floor_baseline_never_starts_optimization(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    ids = {canonical_experiment_identity(row["candidate"], row["spec"]) for row in (baseline, tuned)}
    policy = {"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1}
    for index, (quality, duration, current_policy) in enumerate([
        (0.89, 600, policy), (0.94, 600, policy), (0.91, 800, policy), (0.91, 600, None),
    ]):
        calls = []
        admit, run, _ = _callbacks(calls=calls)

        def verify(candidate, spec, identity, result):
            return [{**_measurement(candidate, spec, experiment_id=identity),
                     "measurement_id": f"measurement-{i}", "receipt_sha256": f"{i:064x}",
                     "quality_score": quality if i == 0 else 0.91,
                     "duration_ms": duration if i == 0 else 600} for i in range(3)]

        result = run_recipe_experiment_schedule(
            RecipeCandidateStore(tmp_path / str(index)), [baseline, tuned], authorized_experiment_ids=ids,
            max_experiments=2, baseline_policy=current_policy, is_installed_and_admitted=admit,
            runner=run, verify_receipts=verify,
        )
        assert result["run_count"] == 1
        assert result["results"][1]["status"] == "baseline_not_verified"


def test_unverified_baseline_never_starts_optimization(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    ids = {canonical_experiment_identity(row["candidate"], row["spec"]) for row in (baseline, tuned)}
    calls = []
    admit, run, verify = _callbacks(calls=calls)
    result = run_recipe_experiment_schedule(
        RecipeCandidateStore(tmp_path), [baseline, tuned], authorized_experiment_ids=ids, max_experiments=2,
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )
    assert [row["status"] for row in result["results"]] == ["unverified_attempt", "baseline_not_verified"]
    assert result["run_count"] == 1


def test_scheduler_rejects_different_workloads_before_execution(tmp_path):
    import pytest

    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    for spec in (_spec(seed=8), _spec(suite="other")):
        tuned = _item(_candidate("tuned", threads=8), spec)
        calls = []
        admit, run, verify = _callbacks(calls=calls)
        with pytest.raises(RecipeExperimentScheduleError, match="comparison_mismatch"):
            run_recipe_experiment_schedule(
                RecipeCandidateStore(tmp_path), [baseline, tuned], authorized_experiment_ids=set(), max_experiments=2,
                is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
            )
        assert calls == []


def test_scheduler_rejects_non_baseline_first_order(tmp_path):
    candidate = _item(_candidate(), _spec())
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls)

    try:
        run_recipe_experiment_schedule(
            RecipeCandidateStore(tmp_path), [candidate], authorized_experiment_ids=set(),
            max_experiments=1, is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
        )
    except RecipeExperimentScheduleError as exc:
        assert str(exc) == "recipe_experiment_baseline_order_invalid"
    else:
        raise AssertionError("non-baseline first item was accepted")


def test_scheduler_never_runs_without_exact_authorization(tmp_path):
    item = _item(_candidate(), _spec(), baseline=True)
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls)

    result = run_recipe_experiment_schedule(
        RecipeCandidateStore(tmp_path), [item], authorized_experiment_ids=set(), max_experiments=1,
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert result["results"][0]["status"] == "not_authorized"
    assert result["run_count"] == 0
    assert calls == []


def test_scheduler_respects_positive_run_budget(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    ids = {canonical_experiment_identity(row["candidate"], row["spec"]) for row in (baseline, tuned)}
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls)

    result = run_recipe_experiment_schedule(
        RecipeCandidateStore(tmp_path), [baseline, tuned], authorized_experiment_ids=ids, max_experiments=1,
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert result["run_count"] == 1
    assert [row["status"] for row in result["results"]] == ["unverified_attempt", "budget_exhausted"]
    assert sum(call.startswith("run:") for call in calls) == 1


def test_scheduler_skips_only_a_trusted_verified_result(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    store = RecipeCandidateStore(tmp_path)
    baseline_id = canonical_experiment_identity(baseline["candidate"], baseline["spec"])
    store.record_experiment(
        baseline["candidate"], baseline["spec"],
        evidence=TrustedRecipeEvidence._from_trusted_caller([
            {**_measurement(baseline["candidate"], baseline["spec"], experiment_id=baseline_id),
             "measurement_id": f"measurement-{i}", "receipt_sha256": f"{i:064x}"} for i in range(3)
        ]),
    )
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls)

    result = run_recipe_experiment_schedule(
        store, [baseline, tuned],
        authorized_experiment_ids={baseline_id, canonical_experiment_identity(tuned["candidate"], tuned["spec"])},
        max_experiments=2, baseline_policy={"quality_floor": 0.9, "maximum_quality_spread": 0.02,
                                           "maximum_duration_ratio": 1.1},
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert [row["status"] for row in result["results"]] == ["verified_result_exists", "unverified_attempt"]
    assert not any(call.endswith(baseline_id[:8]) for call in calls)
    assert result["run_count"] == 1


def test_admission_denial_prevents_runner_and_store_attempt(tmp_path):
    item = _item(_candidate(), _spec(), baseline=True)
    identity = canonical_experiment_identity(item["candidate"], item["spec"])
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls, admission=False)
    store = RecipeCandidateStore(tmp_path)

    result = run_recipe_experiment_schedule(
        store, [item], authorized_experiment_ids={identity}, max_experiments=1,
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert result["results"][0]["status"] == "admission_denied"
    assert calls == ["admit:" + identity[:8]]
    assert store.find_experiment(identity) is None


def test_runner_failure_records_unverified_attempt_and_does_not_retry(tmp_path):
    item = _item(_candidate(), _spec(), baseline=True)
    identity = canonical_experiment_identity(item["candidate"], item["spec"])
    calls: list[str] = []
    admit, run, verify = _callbacks(calls=calls, raises=True)
    store = RecipeCandidateStore(tmp_path)

    result = run_recipe_experiment_schedule(
        store, [item], authorized_experiment_ids={identity}, max_experiments=1,
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert result["results"][0]["status"] == "runner_error"
    assert store.find_experiment(identity)["status"] == "unverified_attempt"
    assert "verify:" not in " ".join(calls)


def test_receipt_verifier_controls_qualification_and_store_binds_identity(tmp_path):
    item = _item(_candidate(), _spec(), baseline=True)
    identity = canonical_experiment_identity(item["candidate"], item["spec"])
    valid = _measurement(item["candidate"], item["spec"], experiment_id=identity)
    calls: list[str] = []
    admit, run, _ = _callbacks(calls=calls)
    store = RecipeCandidateStore(tmp_path)

    result = run_recipe_experiment_schedule(
        store, [item], authorized_experiment_ids={identity}, max_experiments=1,
        is_installed_and_admitted=admit,
        runner=lambda *_args: {"outcome": {"quality": 0.91}},
        verify_receipts=lambda *_args: [valid],
    )
    assert result["results"][0]["status"] == "verified_result"
    assert store.find_experiment(identity)["status"] == "verified_result"

    other_item = _item(_candidate("other"), _spec(), baseline=True)
    other_id = canonical_experiment_identity(other_item["candidate"], other_item["spec"])
    wrong_receipt = _measurement(other_item["candidate"], other_item["spec"], experiment_id="e" * 64)
    rejected_store = RecipeCandidateStore(tmp_path / "other")
    rejected = run_recipe_experiment_schedule(
        rejected_store, [other_item], authorized_experiment_ids={other_id}, max_experiments=1,
        is_installed_and_admitted=lambda *_args: True,
        runner=lambda *_args: {"outcome": {"quality": 0.92}},
        verify_receipts=lambda *_args: [wrong_receipt],
    )
    assert rejected["results"][0]["status"] == "receipt_rejected"
    assert rejected_store.find_experiment(other_id)["status"] == "unverified_attempt"


def test_scheduler_binds_callbacks_and_records_to_prepared_snapshot(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    supplied = [baseline, tuned]
    identities = [
        canonical_experiment_identity(item["candidate"], item["spec"])
        for item in supplied
    ]
    calls = []
    store = RecipeCandidateStore(tmp_path)

    def observe(phase, candidate, spec, experiment_id):
        calls.append((phase, experiment_id, canonical_experiment_identity(candidate, spec)))

    def admit(candidate, spec, experiment_id):
        observe("admit", candidate, spec, experiment_id)
        if experiment_id == identities[0]:
            # A caller updates its editable schedule while the baseline is
            # running. The already prepared schedule must not change.
            for item in supplied:
                item["candidate"]["recipe"]["threads"] += 1
                item["spec"]["seed"] += 20
        # The callback's own isolated arguments are also writable.
        candidate["recipe"]["threads"] = 100
        spec["seed"] = 100
        return True

    def run(candidate, spec, experiment_id):
        observe("run", candidate, spec, experiment_id)
        candidate["recipe"]["threads"] = 200
        spec["seed"] = 200
        return {"outcome": {"status": "completed"}}

    def verify(candidate, spec, experiment_id, run_result):
        observe("verify", candidate, spec, experiment_id)
        measurements = [{**_measurement(candidate, spec), "measurement_id": f"measurement-{i}",
                         "receipt_sha256": f"{i:064x}"} for i in range(3)]
        candidate["recipe"]["threads"] = 300
        spec["seed"] = 300
        return measurements

    result = run_recipe_experiment_schedule(
        store, supplied, authorized_experiment_ids=set(identities), max_experiments=2,
        baseline_policy={"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1},
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert result["run_count"] == 2
    assert calls == [
        (phase, identity, identity)
        for identity in identities
        for phase in ("admit", "run", "verify")
    ]
    assert [row["status"] for row in result["results"]] == ["verified_result"] * 2
    for identity, row in zip(identities, result["results"], strict=True):
        assert row["experiment_id"] == identity
        assert store.find_experiment(identity)["record_id"] == row["record_id"]
        assert store.should_run_experiment(identity) is False
    for item in supplied:
        changed_id = canonical_experiment_identity(item["candidate"], item["spec"])
        assert changed_id not in identities
        assert store.find_experiment(changed_id) is None


def test_read_only_plan_preserves_exact_ids_budget_and_no_execution(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())

    result = plan_recipe_experiment_schedule(store, [baseline, tuned], max_experiments=1)

    assert result["execution"] == {
        "performed": False, "install_performed": False, "activation_performed": False,
    }
    assert result["authorization_required"] is True
    assert [row["experiment_id"] for row in result["results"]] == [
        canonical_experiment_identity(item["candidate"], item["spec"])
        for item in (baseline, tuned)
    ]
    assert [row["status"] for row in result["results"]] == [
        "awaiting_explicit_authorization", "budget_exhausted",
    ]
    assert result["results"][0]["recipe"] == baseline["candidate"]["recipe"]
    assert store.list_versions() == []


def test_read_only_plan_suppresses_only_verified_results(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    candidate = baseline["candidate"]
    spec = baseline["spec"]
    store.record_experiment(
        candidate, spec, outcome={"status": "verified"},
        evidence=TrustedRecipeEvidence._from_trusted_caller([_measurement(candidate, spec)]),
    )
    tuned = _item(_candidate("tuned", threads=8), _spec())

    result = plan_recipe_experiment_schedule(store, [baseline, tuned], max_experiments=2)

    assert [row["status"] for row in result["results"]] == [
        "verified_result_exists", "awaiting_explicit_authorization",
    ]
    assert result["authorization_required"] is True


def test_read_only_plan_rejects_non_baseline_first_schedule(tmp_path):
    store = RecipeCandidateStore(tmp_path)

    try:
        plan_recipe_experiment_schedule(
            store, [_item(_candidate("tuned"), _spec())], max_experiments=1,
        )
    except RecipeExperimentScheduleError as exc:
        assert str(exc) == "recipe_experiment_baseline_order_invalid"
    else:
        raise AssertionError("candidate-only experiment plan must require baseline first")


def test_scheduler_binds_callbacks_and_records_to_prepared_snapshot(tmp_path):
    baseline = _item(_candidate("baseline"), _spec(), baseline=True)
    tuned = _item(_candidate("tuned", threads=8), _spec())
    supplied = [baseline, tuned]
    identities = [
        canonical_experiment_identity(item["candidate"], item["spec"])
        for item in supplied
    ]
    calls = []
    store = RecipeCandidateStore(tmp_path)

    def observe(phase, candidate, spec, experiment_id):
        calls.append((phase, experiment_id, canonical_experiment_identity(candidate, spec)))

    def admit(candidate, spec, experiment_id):
        observe("admit", candidate, spec, experiment_id)
        if experiment_id == identities[0]:
            # Caller updates editable schedule while baseline runs.
            for item in supplied:
                item["candidate"]["recipe"]["threads"] += 1
                item["spec"]["seed"] += 20
        # Callback arguments must stay isolated too.
        candidate["recipe"]["threads"] = 100
        spec["seed"] = 100
        return True

    def run(candidate, spec, experiment_id):
        observe("run", candidate, spec, experiment_id)
        candidate["recipe"]["threads"] = 200
        spec["seed"] = 200
        return {"outcome": {"status": "completed"}}

    def verify(candidate, spec, experiment_id, run_result):
        observe("verify", candidate, spec, experiment_id)
        measurements = [{**_measurement(candidate, spec), "measurement_id": f"measurement-{i}",
                         "receipt_sha256": f"{i:064x}"} for i in range(3)]
        candidate["recipe"]["threads"] = 300
        spec["seed"] = 300
        return measurements

    result = run_recipe_experiment_schedule(
        store, supplied, authorized_experiment_ids=set(identities), max_experiments=2,
        baseline_policy={"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1},
        is_installed_and_admitted=admit, runner=run, verify_receipts=verify,
    )

    assert result["run_count"] == 2
    assert calls == [
        (phase, identity, identity)
        for identity in identities
        for phase in ("admit", "run", "verify")
    ]
    assert [row["status"] for row in result["results"]] == ["verified_result"] * 2
    for identity, row in zip(identities, result["results"], strict=True):
        assert row["experiment_id"] == identity
        assert store.find_experiment(identity)["record_id"] == row["record_id"]
        assert store.should_run_experiment(identity) is False
    for item in supplied:
        changed_id = canonical_experiment_identity(item["candidate"], item["spec"])
        assert changed_id not in identities
        assert store.find_experiment(changed_id) is None
