"""Fail-closed inspection of task qualification records for recipe evidence.

Task qualification receipts evaluate task quality and selected-route evidence.
They are not, by themselves, authenticated recipe qualification receipts. This
module checks compatibility and reports missing proof, but intentionally never
constructs ``TrustedRecipeEvidence`` or upgrades caller-provided JSON.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .recipe_candidate_store import RecipeCandidateStoreError, canonical_experiment_identity


_MODEL_DIGEST_PREFIX = "sha256:"


def inspect_task_qualification_for_recipe(
    candidate: Mapping[str, Any],
    spec: Mapping[str, Any],
    run: Mapping[str, Any] | None,
    qualification: Mapping[str, Any] | None,
    *,
    run_artifact_id: str | None = None,
) -> dict[str, Any]:
    """Explain whether task qualification records can support a recipe receipt.

    ``run`` and ``qualification`` are treated as untrusted data regardless of
    their claimed schema, status, receipt IDs, or measurement flags. The result
    is diagnostic only and never contains benchmark measurements accepted by
    ``RecipeCandidateStore``. A production caller must still authenticate the
    record origin and supply independently verified runtime-closure and cleanup
    receipts before the recipe scheduler can qualify a result.
    """
    reasons: set[str] = {"task_qualification_origin_unattested"}
    experiment_id: str | None = None
    try:
        experiment_id = canonical_experiment_identity(candidate, spec)
    except (RecipeCandidateStoreError, TypeError, ValueError):
        reasons.add("recipe_experiment_identity_invalid")

    if not isinstance(run, Mapping):
        reasons.update({"task_qualification_run_missing", "task_qualification_receipt_unverified"})
        run = {}
    if not isinstance(qualification, Mapping):
        reasons.update({"task_qualification_receipt_missing", "task_qualification_receipt_unverified"})
        qualification = {}

    if run.get("schema") != "task_qualification_run.v1":
        reasons.add("task_qualification_run_schema_unverified")
    if not isinstance(run_artifact_id, str) or not run_artifact_id:
        reasons.add("persisted_run_artifact_link_missing")
    elif qualification.get("evidence_artifact_id") != run_artifact_id:
        reasons.add("persisted_run_artifact_link_mismatch")
    if (qualification.get("passed") is not True
            or qualification.get("operator_reviewed") is not True):
        reasons.add("reviewed_task_quality_pass_missing")
    if run.get("complete") is not True:
        reasons.add("task_qualification_run_incomplete")
    if run.get("identity_recheck") != "matched":
        reasons.add("task_qualification_execution_identity_unconfirmed")
    if run.get("measurement_mode") != "live":
        reasons.add("live_task_measurement_missing")

    inventory = run.get("inventory")
    model_identity = candidate.get("model_identity") if isinstance(candidate, Mapping) else None
    runtime_identity = candidate.get("runtime_identity") if isinstance(candidate, Mapping) else None
    if not isinstance(inventory, Mapping):
        reasons.add("task_qualification_inventory_missing")
    else:
        digest = inventory.get("model_digest")
        if isinstance(digest, str) and digest.startswith(_MODEL_DIGEST_PREFIX):
            digest = digest[len(_MODEL_DIGEST_PREFIX):]
        if not isinstance(model_identity, Mapping):
            reasons.add("recipe_model_identity_missing")
        else:
            if inventory.get("model") != model_identity.get("id"):
                reasons.add("recipe_model_id_mismatch_or_unattested")
            if digest != model_identity.get("sha256"):
                reasons.add("recipe_model_digest_mismatch_or_unattested")
            # Task qualification records do not bind the exact model revision.
            reasons.add("recipe_model_revision_unattested")
        if not isinstance(runtime_identity, Mapping):
            reasons.add("recipe_runtime_identity_missing")
        else:
            provider = inventory.get("provider")
            runtime_version = inventory.get("runtime_version")
            if provider != runtime_identity.get("id") or runtime_version != runtime_identity.get("version"):
                reasons.add("recipe_runtime_identity_mismatch_or_unattested")
            # Existing execution identity records version/provider, but no hash
            # of the complete executable/dependency closure.
            reasons.add("runtime_closure_sha256_unattested")

    if run.get("recipe_experiment_id") != experiment_id:
        reasons.add("recipe_experiment_identity_mismatch_or_unattested")

    run_id = run.get("run_id")
    if (not isinstance(run_id, str) or not run_id.strip()
            or qualification.get("run_id") != run_id):
        reasons.add("qualification_run_binding_mismatch_or_unattested")
    scope = run.get("scope")
    workload = spec.get("workload") if isinstance(spec, Mapping) else None
    if isinstance(scope, Mapping) and isinstance(workload, Mapping):
        suite_id = workload.get("suite_id")
        if (not isinstance(suite_id, str) or not suite_id.strip()
                or run.get("suite_version") != suite_id
                or qualification.get("suite_version") != suite_id):
            reasons.add("qualification_suite_identity_mismatch_or_unattested")
        if qualification.get("dataset_hash") != workload.get("data_sha256"):
            reasons.add("qualification_dataset_identity_mismatch_or_unattested")
    else:
        reasons.add("qualification_workload_identity_unattested")

    # Current task qualification host buckets report observed device/RAM data,
    # but do not attest the recipe store's required cleanup receipt.
    reasons.add("cleanup_receipt_unattested")

    return {
        "schema": "hub-recipe-task-qualification-inspection/1",
        "experiment_id": experiment_id,
        "status": "unverified_attempt",
        "trusted_measurements": [],
        "qualification_receipt_id": qualification.get("receipt_id"),
        "evidence_origin_authenticated": False,
        "reasons": sorted(reasons),
    }
