from __future__ import annotations

import copy
import json

import pytest

from local_ai_hub.recipe_candidate_store import (
    RecipeCandidateStore,
    RecipeCandidateStoreError,
    TrustedRecipeEvidence,
)


@pytest.mark.parametrize("field,value", [
    ("id", None), ("version", ""), ("closure_sha256", None),
    ("closure_sha256", "invalid"), ("closure_sha256", int("1" * 64)),
])
def test_runtime_identity_requires_all_exact_fields(field, value):
    from local_ai_hub.recipe_candidate_store import _identity

    candidate = _candidate()
    candidate["runtime_identity"][field] = value
    with pytest.raises(RecipeCandidateStoreError, match="runtime_identity_invalid"):
        _identity(candidate)


def test_model_identity_rejects_numeric_hash():
    from local_ai_hub.recipe_candidate_store import _identity

    candidate = _candidate()
    candidate["model_identity"]["sha256"] = int("1" * 64)
    with pytest.raises(RecipeCandidateStoreError, match="model_identity_invalid"):
        _identity(candidate)


def test_workload_and_receipt_reject_numeric_hashes(tmp_path):
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity

    spec = {"workload": {"suite_id": "suite", "data_sha256": int("1" * 64)},
            "seed": 1, "methodology": {"id": "method"}}
    with pytest.raises(RecipeCandidateStoreError, match="workload_identity_invalid"):
        canonical_experiment_identity(_candidate(), spec)
    evidence = TrustedRecipeEvidence._from_trusted_caller([_measurement(receipt_sha256=int("1" * 64))])
    with pytest.raises(RecipeCandidateStoreError, match="receipt_identity_invalid"):
        RecipeCandidateStore(tmp_path).publish(_candidate(), evidence)


def _candidate(**updates):
    value = {
        "id": "nomic-cuda-batch64",
        "qualification_status": "qualified",
        "role": "embedding",
        "model_identity": {
            "id": "approved/nomic-embed",
            "revision": "rev-2026-10",
            "sha256": "a" * 64,
        },
        "runtime_identity": {
            "id": "cuda-runtime",
            "version": "12.8.1+build.4",
            "closure_sha256": "b" * 64,
        },
        "capability_predicates": {"requires": ["cuda", "sm_120"], "min_vram_gib": 8},
        "recipe": {"batch_size": 64, "device": "cuda", "pooling": "mean"},
    }
    value.update(updates)
    return value


def _measurement(candidate=None, **updates):
    candidate = candidate or _candidate()
    model = candidate["model_identity"]
    runtime = candidate["runtime_identity"]
    value = {
        "measurement_id": "measurement-001",
        "experiment_id": "exp-baseline-001",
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
        "receipt_sha256": "c" * 64,
        "quality_score": 0.94,
        "duration_ms": 730.0,
    }
    value.update(updates)
    return value


def test_publish_reload_is_portable_and_does_not_activate(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    record = store.publish(_candidate(), TrustedRecipeEvidence._from_trusted_caller([_measurement()]))
    reloaded = RecipeCandidateStore(tmp_path).list_versions("nomic-cuda-batch64")

    assert reloaded == [record]
    assert record["capability_predicates"] == {"requires": ["cuda", "sm_120"], "min_vram_gib": 8}
    assert record["runtime_identity"]["id"] == "cuda-runtime"
    assert "activation" not in record
    assert not any("computer" in key.lower() or "hostname" in key.lower() for key in record)


def test_publish_preserves_training_provenance_and_versions_its_exact_manifest(tmp_path):
    candidate = _candidate(training_provenance={
        "schema": "hub-model-training-provenance/1",
        "manifest_sha256": "d" * 64,
        "run_id": "training-run-2027-01",
        "base_model_identity": {"id": "base/model", "revision": "base-r1", "sha256": "e" * 64},
        "dataset_sha256": "f" * 64,
        "training_recipe_sha256": "1" * 64,
        "training_code_revision": "2" * 40,
        "output_model_sha256": "a" * 64,
    })
    store = RecipeCandidateStore(tmp_path)
    evidence = TrustedRecipeEvidence._from_trusted_caller([_measurement(candidate)])

    first = store.publish(candidate, evidence)
    changed = copy.deepcopy(candidate)
    changed["training_provenance"]["manifest_sha256"] = "3" * 64
    second = store.publish(changed, evidence)
    reloaded = RecipeCandidateStore(tmp_path).list_versions(candidate["id"])

    assert first["training_provenance"] == candidate["training_provenance"]
    assert first["training_provenance_status"] == "unverified_claim"
    assert second["training_provenance"] == changed["training_provenance"]
    assert first["version"] != second["version"]
    assert {row["version"] for row in reloaded} == {first["version"], second["version"]}


def test_publish_rejects_training_provenance_not_bound_to_exact_output_model(tmp_path):
    candidate = _candidate(training_provenance={
        "schema": "hub-model-training-provenance/1",
        "manifest_sha256": "d" * 64,
        "run_id": "training-run-2027-01",
        "base_model_identity": {"id": "base/model", "revision": "base-r1", "sha256": "e" * 64},
        "dataset_sha256": "f" * 64,
        "training_recipe_sha256": "1" * 64,
        "training_code_revision": "2" * 40,
        "output_model_sha256": "9" * 64,
    })

    with pytest.raises(RecipeCandidateStoreError, match="training_provenance_invalid"):
        RecipeCandidateStore(tmp_path).publish(
            candidate, TrustedRecipeEvidence._from_trusted_caller([_measurement(candidate)])
        )


def test_new_configuration_keeps_prior_version_and_is_keyed_by_capabilities(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    first = store.publish(_candidate(), TrustedRecipeEvidence._from_trusted_caller([_measurement()]))
    revised = _candidate(recipe={"batch_size": 32, "device": "cuda", "pooling": "mean"})
    second = store.publish(revised, TrustedRecipeEvidence._from_trusted_caller([_measurement(revised)]))

    assert first["version"] != second["version"]
    versions = store.list_versions("nomic-cuda-batch64")
    assert {row["version"] for row in versions} == {first["version"], second["version"]}
    assert all(row["capability_predicates"] == first["capability_predicates"] for row in versions)


@pytest.mark.parametrize(
    "candidate_updates,measurement_updates,trusted,expected",
    [
        ({}, {}, False, "trusted_measurements_required"),
        ({"qualification_status": "candidate"}, {}, True, "qualification_required"),
        ({}, {"truncated": True}, True, "measurement_not_qualified"),
        ({}, {"fallback_used": True}, True, "measurement_not_qualified"),
        ({}, {"synthetic": True}, True, "measurement_not_qualified"),
        ({}, {"physical_device_placement": False}, True, "measurement_not_qualified"),
        ({}, {"cleanup_confirmed": False}, True, "measurement_not_qualified"),
        ({}, {"receipt_sha256": "not-a-hash"}, True, "receipt_identity_invalid"),
        ({}, {"runtime_id": "other-runtime"}, True, "measurement_identity_mismatch"),
        ({"capability_predicates": {"hostname": "workstation-a"}}, {}, True, "machine_identity"),
    ],
)
def test_rejects_unqualified_or_machine_bound_input(tmp_path, candidate_updates, measurement_updates, trusted, expected):
    candidate = _candidate(**candidate_updates)
    measurement = _measurement(candidate, **measurement_updates)
    evidence = TrustedRecipeEvidence._from_trusted_caller([measurement]) if trusted else [measurement]
    with pytest.raises(RecipeCandidateStoreError, match=expected):
        RecipeCandidateStore(tmp_path).publish(candidate, evidence)


def test_invalid_publish_preserves_previous_valid_version(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    valid = store.publish(_candidate(), TrustedRecipeEvidence._from_trusted_caller([_measurement()]))
    before = json.dumps(store.list_versions(), sort_keys=True)

    broken = _candidate()
    bad_receipt = _measurement(broken, truncated=True)
    with pytest.raises(RecipeCandidateStoreError, match="measurement_not_qualified"):
        store.publish(broken, TrustedRecipeEvidence._from_trusted_caller([bad_receipt]))

    assert json.dumps(store.list_versions(), sort_keys=True) == before
    assert store.list_versions()[0]["version"] == valid["version"]


def test_duplicate_receipt_is_rejected(tmp_path):
    candidate = _candidate()
    measurement = _measurement(candidate)
    duplicate = copy.deepcopy(measurement)
    with pytest.raises(RecipeCandidateStoreError, match="duplicate_measurement"):
        RecipeCandidateStore(tmp_path).publish(
            candidate, TrustedRecipeEvidence._from_trusted_caller([measurement, duplicate]),
        )


def test_corrupt_persisted_version_is_rejected(tmp_path):
    store = RecipeCandidateStore(tmp_path)
    store.publish(_candidate(), TrustedRecipeEvidence._from_trusted_caller([_measurement()]))
    path = next((tmp_path / "recipe-candidates").glob("*/*.json"))
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(RecipeCandidateStoreError, match="schema_invalid"):
        store.list_versions()


def test_publish_rejects_raw_receipts_and_untrusted_envelope_construction(tmp_path):
    candidate = _candidate()
    measurement = _measurement(candidate)
    store = RecipeCandidateStore(tmp_path)

    with pytest.raises(RecipeCandidateStoreError, match="trusted_caller_required"):
        TrustedRecipeEvidence(object(), [measurement])
    with pytest.raises(RecipeCandidateStoreError, match="trusted_measurements_required"):
        store.publish(candidate, [measurement])
