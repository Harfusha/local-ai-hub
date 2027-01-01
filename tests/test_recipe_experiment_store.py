from __future__ import annotations

from local_ai_hub.recipe_candidate_store import (
    RecipeCandidateStore,
    TrustedRecipeEvidence,
    canonical_experiment_identity,
)


def _candidate():
    return {
        "id": "nomic-cuda-batch64",
        "qualification_status": "qualified",
        "role": "embedding",
        "roles": ["embedding", "preprocessing"],
        "model_identity": {"id": "approved/nomic", "revision": "r7", "sha256": "a" * 64},
        "runtime_identity": {"id": "cuda", "version": "12.8", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["cuda", "sm_120"], "min_vram_gib": 8},
        "recipe": {"batch_size": 64, "pooling": "mean"},
    }


def _spec(**updates):
    value = {
        "workload": {
            "suite_id": "retrieval-small-v3",
            "data_sha256": "d" * 64,
            "context_tokens": 8192,
        },
        "seed": 31,
        "config": {},
        "methodology": {"id": "recall-latency-v2", "quality_metric": "recall_at_10"},
    }
    value.update(updates)
    return value


def _receipt(candidate, experiment_id, **updates):
    model = candidate["model_identity"]
    runtime = candidate["runtime_identity"]
    value = {
        "measurement_id": "m-31",
        "experiment_id": experiment_id,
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
        "receipt_sha256": "e" * 64,
        "quality_score": 0.94,
        "duration_ms": 730.0,
    }
    value.update(updates)
    return value


def test_experiment_identity_ignores_equivalent_host_names():
    candidate = _candidate()
    first = _spec(workload={**_spec()["workload"], "hostname": "build-node-1"})
    second = _spec(workload={**_spec()["workload"], "hostname": "laptop-2"})

    first_id = canonical_experiment_identity(candidate, first)
    second_id = canonical_experiment_identity(candidate, second)

    assert first_id == second_id


def test_changed_workload_seed_or_config_creates_new_identity():
    candidate = _candidate()
    baseline = canonical_experiment_identity(candidate, _spec())
    changed_data = canonical_experiment_identity(
        candidate, _spec(workload={**_spec()["workload"], "data_sha256": "f" * 64}),
    )
    changed_seed = canonical_experiment_identity(candidate, _spec(seed=32))
    changed_config = canonical_experiment_identity(candidate, _spec(config={"batch_size": 32}))

    assert len({baseline, changed_data, changed_seed, changed_config}) == 4


def test_role_difference_creates_new_identity_and_is_bound_to_supported_roles():
    candidate = _candidate()
    embedding = canonical_experiment_identity(candidate, _spec(role="embedding"))
    preprocessing = canonical_experiment_identity(candidate, _spec(role="preprocessing"))

    assert embedding != preprocessing


def test_missing_or_ambiguous_role_is_rejected():
    candidate = _candidate()
    candidate.pop("role")
    with_role_options = _spec()

    try:
        canonical_experiment_identity(candidate, with_role_options)
    except ValueError as exc:
        assert "role_required_or_ambiguous" in str(exc)
    else:
        raise AssertionError("ambiguous candidate roles must be rejected")

    unique = _candidate()
    unique.pop("role")
    unique["roles"] = ["embedding"]
    assert canonical_experiment_identity(unique, _spec())


def test_explicit_unsupported_role_is_rejected():
    try:
        canonical_experiment_identity(_candidate(), _spec(role="fast_code"))
    except ValueError as exc:
        assert "role_not_supported" in str(exc)
    else:
        raise AssertionError("unsupported role must be rejected")


def test_out_of_range_quality_cannot_suppress_future_experiments(tmp_path):
    import pytest
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStoreError

    store = RecipeCandidateStore(tmp_path)
    candidate = _candidate()
    spec = _spec()
    identity = canonical_experiment_identity(candidate, spec)
    for quality in (-0.01, 1.01, float("nan"), float("inf"), True):
        evidence = TrustedRecipeEvidence._from_trusted_caller([_receipt(candidate, identity, quality_score=quality)])
        with pytest.raises(RecipeCandidateStoreError, match="quality_or_duration_missing"):
            store.record_experiment(candidate, spec, evidence=evidence)
        assert store.should_run_experiment(identity)


def test_duplicate_receipt_cannot_count_as_independent_measurements(tmp_path):
    import pytest
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStoreError

    store = RecipeCandidateStore(tmp_path)
    candidate, spec = _candidate(), _spec()
    identity = canonical_experiment_identity(candidate, spec)
    rows = [_receipt(candidate, identity, measurement_id=f"repeat-{i}") for i in range(3)]
    with pytest.raises(RecipeCandidateStoreError, match="duplicate_measurement"):
        store.record_experiment(candidate, spec, evidence=TrustedRecipeEvidence._from_trusted_caller(rows))
    assert store.should_run_experiment(identity)


def _record(store, spec, *, trusted):
    candidate = _candidate()
    experiment_id = canonical_experiment_identity(candidate, spec)
    evidence = None
    if trusted:
        evidence = TrustedRecipeEvidence._from_trusted_caller([_receipt(candidate, experiment_id)])
    store.record_experiment(candidate, spec, outcome={"completed": True}, evidence=evidence)
    return experiment_id


def test_list_verified_ids_excludes_unverified_attempts(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    verified_id = _record(store, _spec(seed=11), trusted=True)
    unverified_id = _record(store, _spec(seed=12), trusted=False)

    assert store.list_verified_experiment_ids() == [verified_id]
    assert store.should_run_experiment(unverified_id) is True


def test_list_verified_ids_is_empty_when_only_unverified_records_exist(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    _record(store, _spec(seed=13), trusted=False)
    _record(store, _spec(seed=14), trusted=False)

    assert store.list_verified_experiment_ids() == []


def test_list_verified_ids_returns_stable_sorted_output(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    specs = [_spec(seed=seed) for seed in (19, 3, 27)]
    expected = sorted(_record(store, spec, trusted=True) for spec in specs)

    assert store.list_verified_experiment_ids() == expected


def test_list_verified_ids_rejects_malformed_experiment_paths(tmp_path):
    experiments_root = tmp_path / "recipe-candidates" / "experiments"
    (experiments_root / "not-a-sha256-id").mkdir(parents=True)

    try:
        RecipeCandidateStore(tmp_path).list_verified_experiment_ids()
    except ValueError as exc:
        assert "store_path_invalid" in str(exc)
    else:
        raise AssertionError("malformed experiment directory must be rejected")


def test_list_verified_ids_validates_every_record(tmp_path):
    experiment_id = "f" * 64
    bad_dir = tmp_path / "recipe-candidates" / "experiments" / experiment_id
    bad_dir.mkdir(parents=True)
    (bad_dir / "bad.json").write_text("{}", encoding="utf-8")

    try:
        RecipeCandidateStore(tmp_path).list_verified_experiment_ids()
    except ValueError as exc:
        assert "record_schema_invalid" in str(exc)
    else:
        raise AssertionError("malformed experiment record must be rejected")


def test_external_receipt_is_recorded_unverified_and_does_not_suppress(tmp_path):
    candidate = _candidate()
    spec = _spec()
    experiment_id = canonical_experiment_identity(candidate, spec)
    store = RecipeCandidateStore(tmp_path)

    record = store.record_experiment(
        candidate, spec, outcome={"claimed_success": True},
        evidence=[_receipt(candidate, experiment_id)],
    )

    assert record["status"] == "unverified_attempt"
    assert record["evidence_provenance"]["trust"] == "unverified_external_or_missing"
    assert record["identity"]["workload"]["data_sha256"] == "d" * 64
    assert "hostname" not in record["identity"]["workload"]
    assert store.should_run_experiment(experiment_id) is True
    assert store.find_experiment(experiment_id)["status"] == "unverified_attempt"


def test_trusted_receipt_is_persisted_and_suppresses_duplicate_identity(tmp_path):
    candidate = _candidate()
    spec = _spec()
    experiment_id = canonical_experiment_identity(candidate, spec)
    receipt = _receipt(candidate, experiment_id)
    evidence = TrustedRecipeEvidence._from_trusted_caller([receipt])
    store = RecipeCandidateStore(tmp_path)

    first = store.record_experiment(candidate, spec, outcome={"completed": True}, evidence=evidence)
    duplicate = store.record_experiment(candidate, spec, outcome={"completed": True}, evidence=evidence)

    assert first == duplicate
    assert first["status"] == "verified_result"
    assert first["evidence_provenance"]["receipt_sha256"] == ["e" * 64]
    assert store.should_run_experiment(experiment_id) is False


def test_receipt_for_other_experiment_cannot_mark_identity_known(tmp_path):
    candidate = _candidate()
    spec = _spec()
    experiment_id = canonical_experiment_identity(candidate, spec)
    other_receipt = _receipt(candidate, "0" * 64)
    store = RecipeCandidateStore(tmp_path)

    try:
        store.record_experiment(
            candidate, spec, evidence=TrustedRecipeEvidence._from_trusted_caller([other_receipt]),
        )
    except ValueError as exc:
        assert "receipt_identity_mismatch" in str(exc)
    else:
        raise AssertionError("mismatched receipt must be rejected")

    assert store.should_run_experiment(experiment_id) is True
