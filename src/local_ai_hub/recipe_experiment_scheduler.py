"""Explicit, callback-driven scheduler for recipe qualification experiments.

This module never downloads weights, installs artifacts, activates routes, or
starts work on its own. A caller must explicitly supply the exact experiment
identities it authorizes. The admission callback must confirm that exact model
and runtime artifacts are already installed and available. Runner output stays
unverified unless a trusted in-process receipt verifier authenticates
measurements; the candidate store then checks their identity and structure.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence, Set
from copy import deepcopy
import math
import re
from typing import Any

from .recipe_candidate_store import (
    RecipeCandidateStore,
    RecipeCandidateStoreError,
    TrustedRecipeEvidence,
    canonical_experiment_identity,
    _resolve_experiment_role,
)
from .recipe_task_execution_adapter import RECIPE_EXECUTION_BLOCKERS


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class RecipeExperimentScheduleError(ValueError):
    """Malformed schedule or caller authorization contract."""


def _comparison_identity(candidate: Mapping[str, Any], spec: Mapping[str, Any]) -> tuple:
    return (_resolve_experiment_role(candidate, spec), candidate.get("model_identity"),
            candidate.get("runtime_identity"), spec["workload"], spec["seed"], spec["methodology"])


def _baseline_ready(record: Mapping[str, Any] | None, policy: Mapping[str, Any] | None) -> bool:
    """Require repeated, distinct trusted observations within explicit quality limits."""
    if not record or record.get("status") != "verified_result" or policy is None:
        return False
    rows = record.get("verified_measurements")
    if not isinstance(rows, list) or len(rows) < 3 or any(not isinstance(row, Mapping) for row in rows):
        return False
    if (len({row.get("measurement_id") for row in rows}) != len(rows)
            or len({row.get("receipt_sha256") for row in rows}) != len(rows)):
        return False
    qualities = [row.get("quality_score") for row in rows]
    durations = [row.get("duration_ms") for row in rows]
    if (any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in qualities)
            or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in durations)):
        return False
    return (min(qualities) >= policy["quality_floor"]
            and max(qualities) - min(qualities) <= policy["maximum_quality_spread"]
            and max(durations) / min(durations) <= policy["maximum_duration_ratio"])


def run_recipe_experiment_schedule(
    store: RecipeCandidateStore,
    experiments: Sequence[Mapping[str, Any]],
    *,
    authorized_experiment_ids: Set[str] | Sequence[str],
    max_experiments: int,
    baseline_policy: Mapping[str, float] | None = None,
    is_installed_and_admitted: Callable[[Mapping[str, Any], Mapping[str, Any], str], bool],
    runner: Callable[[Mapping[str, Any], Mapping[str, Any], str], Mapping[str, Any]],
    verify_receipts: Callable[
        [Mapping[str, Any], Mapping[str, Any], str, Mapping[str, Any]],
        Sequence[Mapping[str, Any]] | None,
    ],
) -> dict[str, Any]:
    """Run explicitly authorized exact experiments in baseline-first order.

    Each item must be ``{"candidate": ..., "spec": ..., "baseline": bool}``.
    Exactly one baseline is required and must be first. ``max_experiments``
    bounds runner invocations (including failed invocations). Previously claimed
    or attempted identities require review before any further execution.

    The admission callback is called before each runner invocation and must
    return the literal ``True``. The runner receives no install or activation
    callback. A receipt verifier must authenticate its own provenance before
    returning measurements; this function wraps only those returned records in
    the store's trusted in-process evidence envelope. Passing a verifier callback
    is an integration trust boundary, not a cryptographic proof by itself.
    """
    if not isinstance(store, RecipeCandidateStore):
        raise RecipeExperimentScheduleError("recipe_experiment_store_required")
    if not isinstance(experiments, Sequence) or isinstance(experiments, (str, bytes)) or not experiments:
        raise RecipeExperimentScheduleError("recipe_experiment_schedule_required")
    if type(max_experiments) is not int or max_experiments <= 0:
        raise RecipeExperimentScheduleError("recipe_experiment_budget_invalid")
    if not callable(is_installed_and_admitted) or not callable(runner) or not callable(verify_receipts):
        raise RecipeExperimentScheduleError("recipe_experiment_callbacks_required")
    if not isinstance(authorized_experiment_ids, (Set, Sequence)) or isinstance(
        authorized_experiment_ids, (str, bytes)
    ):
        raise RecipeExperimentScheduleError("recipe_experiment_authorization_invalid")
    if baseline_policy is not None:
        keys = {"quality_floor", "maximum_quality_spread", "maximum_duration_ratio"}
        if (not isinstance(baseline_policy, Mapping) or set(baseline_policy) != keys
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in baseline_policy.values())
                or not 0 <= baseline_policy["quality_floor"] <= 1
                or not 0 <= baseline_policy["maximum_quality_spread"] <= 1
                or baseline_policy["maximum_duration_ratio"] < 1):
            raise RecipeExperimentScheduleError("recipe_baseline_policy_invalid")
        baseline_policy = dict(baseline_policy)
    authorized = set(authorized_experiment_ids)
    if any(type(identity) is not str or _SHA256.fullmatch(identity) is None for identity in authorized):
        raise RecipeExperimentScheduleError("recipe_experiment_authorization_invalid")

    prepared: list[tuple[Mapping[str, Any], Mapping[str, Any], bool, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(experiments):
        if not isinstance(item, Mapping):
            raise RecipeExperimentScheduleError("recipe_experiment_item_invalid")
        candidate, spec, baseline = item.get("candidate"), item.get("spec"), item.get("baseline")
        if not isinstance(candidate, Mapping) or not isinstance(spec, Mapping) or type(baseline) is not bool:
            raise RecipeExperimentScheduleError("recipe_experiment_item_invalid")
        if baseline is not (index == 0):
            raise RecipeExperimentScheduleError("recipe_experiment_baseline_order_invalid")
        # Bind the authorization and every later callback to the same snapshot.
        # A previous callback may update the caller's mutable schedule objects.
        candidate, spec = deepcopy(candidate), deepcopy(spec)
        try:
            identity = canonical_experiment_identity(candidate, spec)
        except RecipeCandidateStoreError as exc:
            raise RecipeExperimentScheduleError(str(exc)) from exc
        if identity in seen:
            raise RecipeExperimentScheduleError("recipe_experiment_duplicate_identity")
        seen.add(identity)
        prepared.append((candidate, spec, baseline, identity))

    baseline_comparison = _comparison_identity(prepared[0][0], prepared[0][1])
    if any(_comparison_identity(candidate, spec) != baseline_comparison for candidate, spec, _, _ in prepared[1:]):
        raise RecipeExperimentScheduleError("recipe_experiment_comparison_mismatch")

    results: list[dict[str, Any]] = []
    run_count = 0
    baseline_verified = False
    for candidate, spec, baseline, identity in prepared:
        row: dict[str, Any] = {"experiment_id": identity, "baseline": baseline}
        if not store.should_run_experiment(identity):
            if baseline:
                baseline_verified = _baseline_ready(store.find_experiment(identity), baseline_policy)
            row["status"] = "verified_result_exists"
            results.append(row)
            continue
        if identity not in authorized:
            row["status"] = "not_authorized"
            results.append(row)
            continue
        if run_count >= max_experiments:
            row["status"] = "budget_exhausted"
            results.append(row)
            continue
        if not baseline and not baseline_verified:
            row["status"] = "baseline_not_verified"
            results.append(row)
            continue
        try:
            admitted = is_installed_and_admitted(deepcopy(candidate), deepcopy(spec), identity)
        except Exception as exc:
            row.update(status="admission_denied", reason=f"admission_error:{type(exc).__name__}")
            results.append(row)
            continue
        if admitted is not True:
            row["status"] = "admission_denied"
            results.append(row)
            continue

        if not store.claim_experiment(candidate, spec):
            row["status"] = "already_claimed_or_attempted"
            results.append(row)
            continue
        run_count += 1
        try:
            run_result = runner(deepcopy(candidate), deepcopy(spec), identity)
        except Exception as exc:
            store.record_experiment(
                candidate, spec, outcome={"status": "runner_error", "error_type": type(exc).__name__},
            )
            row.update(status="runner_error", error_type=type(exc).__name__)
            results.append(row)
            continue
        if not isinstance(run_result, Mapping):
            store.record_experiment(candidate, spec, outcome={"status": "runner_result_invalid"})
            row["status"] = "runner_result_invalid"
            results.append(row)
            continue

        outcome = run_result.get("outcome")
        try:
            measurements = verify_receipts(deepcopy(candidate), deepcopy(spec), identity, deepcopy(run_result))
        except Exception as exc:
            store.record_experiment(
                candidate,
                spec,
                outcome={"status": "receipt_verifier_error", "error_type": type(exc).__name__},
            )
            row.update(status="receipt_verifier_error", error_type=type(exc).__name__)
            results.append(row)
            continue
        if not isinstance(measurements, Sequence) or isinstance(measurements, (str, bytes)) or not measurements:
            record = store.record_experiment(candidate, spec, outcome=outcome)
            row.update(status=record["status"], record_id=record["record_id"])
            results.append(row)
            continue

        try:
            evidence = TrustedRecipeEvidence._from_trusted_caller(measurements)
            record = store.record_experiment(candidate, spec, outcome=outcome, evidence=evidence)
        except (RecipeCandidateStoreError, TypeError) as exc:
            record = store.record_experiment(
                candidate,
                spec,
                outcome={"status": "receipt_rejected", "error_type": type(exc).__name__},
            )
            row.update(status="receipt_rejected", record_id=record["record_id"])
            results.append(row)
            continue
        if baseline and record["status"] == "verified_result":
            baseline_verified = _baseline_ready(record, baseline_policy)
        row.update(status=record["status"], record_id=record["record_id"])
        results.append(row)

    return {
        "schema": "hub-recipe-experiment-schedule/1",
        "run_count": run_count,
        "execution": {
            "performed": run_count > 0,
            "install_performed": False,
            "activation_performed": False,
        },
        "results": results,
    }


def plan_recipe_experiment_schedule(
    store: RecipeCandidateStore,
    experiments: Sequence[Mapping[str, Any]],
    *,
    max_experiments: int,
) -> dict[str, Any]:
    """Build portable exact experiment IDs without authorizing or executing work.

    This read-only plan preserves baseline-first order, suppresses known verified
    identities, and bounds the candidates presented for authorization. Runtime
    admission and trusted receipt verification remain separate gates.
    """
    if not isinstance(store, RecipeCandidateStore):
        raise RecipeExperimentScheduleError("recipe_experiment_store_required")
    if not isinstance(experiments, Sequence) or isinstance(experiments, (str, bytes)) or not experiments:
        raise RecipeExperimentScheduleError("recipe_experiment_schedule_required")
    if type(max_experiments) is not int or not 1 <= max_experiments <= 128:
        raise RecipeExperimentScheduleError("recipe_experiment_budget_invalid")

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    budgeted = 0
    baseline_comparison = None
    for index, item in enumerate(experiments):
        if not isinstance(item, Mapping):
            raise RecipeExperimentScheduleError("recipe_experiment_item_invalid")
        candidate, spec, baseline = item.get("candidate"), item.get("spec"), item.get("baseline")
        if not isinstance(candidate, Mapping) or not isinstance(spec, Mapping) or type(baseline) is not bool:
            raise RecipeExperimentScheduleError("recipe_experiment_item_invalid")
        if baseline is not (index == 0):
            raise RecipeExperimentScheduleError("recipe_experiment_baseline_order_invalid")
        candidate, spec = deepcopy(candidate), deepcopy(spec)
        try:
            identity = canonical_experiment_identity(candidate, spec)
        except RecipeCandidateStoreError as exc:
            raise RecipeExperimentScheduleError(str(exc)) from exc
        if identity in seen:
            raise RecipeExperimentScheduleError("recipe_experiment_duplicate_identity")
        seen.add(identity)

        comparison = _comparison_identity(candidate, spec)
        if baseline:
            baseline_comparison = comparison
        elif comparison != baseline_comparison:
            raise RecipeExperimentScheduleError("recipe_experiment_comparison_mismatch")
        existing = store.find_experiment(identity)
        if existing is not None:
            status = ("verified_result_exists" if existing.get("status") == "verified_result"
                      else "already_claimed_or_attempted")
        elif store.has_execution_claim(identity):
            status = "already_claimed_or_attempted"
        elif budgeted >= max_experiments:
            status = "budget_exhausted"
        else:
            status = "awaiting_explicit_authorization"
            budgeted += 1
        model, runtime = candidate.get("model_identity"), candidate.get("runtime_identity")
        rows.append({
            "experiment_id": identity,
            "candidate_id": candidate.get("id"),
            "baseline": baseline,
            "status": status,
            "model_identity": deepcopy(model),
            "runtime_identity": deepcopy(runtime),
            "recipe": deepcopy(candidate.get("recipe")),
            "spec": spec,
        })

    pending = sum(row["status"] == "awaiting_explicit_authorization" for row in rows)
    return {
        "schema": "hub-recipe-experiment-plan/1",
        "execution": {"performed": False, "install_performed": False, "activation_performed": False},
        "authorization_required": pending > 0,
        "execution_blockers": list(RECIPE_EXECUTION_BLOCKERS),
        "results": rows,
    }


def plan_recipe_discovery_experiments(
    store: RecipeCandidateStore | None,
    discovery_plan: Mapping[str, Any],
    *,
    max_experiments: int,
    candidate_id: str | None = None,
) -> dict[str, Any]:
    """Bind generated discovery rows to exact scheduler identities without running them.

    Rows lacking a canonical scheduler_input stay visible as identity blockers.
    The baseline must remain first. Store lookup suppresses prior attempts and claims.
    """
    if not isinstance(discovery_plan, Mapping):
        raise RecipeExperimentScheduleError("recipe_discovery_plan_required")
    if type(max_experiments) is not int or not 1 <= max_experiments <= 128:
        raise RecipeExperimentScheduleError("recipe_experiment_budget_invalid")
    benchmark = discovery_plan.get("benchmark")
    schedule = benchmark.get("schedule", []) if isinstance(benchmark, Mapping) else []
    if candidate_id is not None:
        groups = benchmark.get("candidate_schedules", []) if isinstance(benchmark, Mapping) else []
        if not isinstance(candidate_id, str) or not isinstance(groups, Sequence):
            raise RecipeExperimentScheduleError("recipe_discovery_candidate_schedule_invalid")
        matches = [group for group in groups if isinstance(group, Mapping) and group.get("candidate_id") == candidate_id]
        if len(matches) != 1:
            raise RecipeExperimentScheduleError("recipe_discovery_candidate_schedule_missing")
        schedule = matches[0].get("schedule", [])
    if not isinstance(schedule, Sequence) or isinstance(schedule, (str, bytes)):
        raise RecipeExperimentScheduleError("recipe_discovery_schedule_invalid")

    complete: list[dict[str, Any]] = []
    incomplete: dict[int, dict[str, Any]] = {}
    deferred: dict[int, dict[str, Any]] = {}
    seen_ids: set[str] = set()
    for index, item in enumerate(schedule):
        if not isinstance(item, Mapping):
            raise RecipeExperimentScheduleError("recipe_discovery_schedule_item_invalid")
        baseline = item.get("kind") == "baseline"
        if baseline is not (index == 0):
            raise RecipeExperimentScheduleError("recipe_discovery_baseline_order_invalid")
        if not baseline and item.get("status") == "baseline_required":
            if (item.get("kind") != "optimization" or item.get("depends_on_experiment_id") != schedule[0].get("experiment_id")
                    or item.get("candidate_id") != schedule[0].get("candidate_id")):
                raise RecipeExperimentScheduleError("recipe_discovery_baseline_dependency_invalid")
            deferred[index] = {
                "experiment_id": item.get("experiment_id"), "candidate_id": item.get("candidate_id"),
                "baseline": False, "status": "baseline_required", "kind": item.get("kind"),
                "parameters": deepcopy(item.get("parameters")),
                "candidate_qualification_status": item.get("candidate_qualification_status"),
                "requires_approval": item.get("requires_approval", False),
                "expected_gain": item.get("expected_gain"),
                "depends_on_experiment_id": item.get("depends_on_experiment_id"),
            }
            continue
        scheduler_input = item.get("scheduler_input")
        candidate = scheduler_input.get("candidate") if isinstance(scheduler_input, Mapping) else None
        spec = scheduler_input.get("spec") if isinstance(scheduler_input, Mapping) else None
        experiment_id = item.get("experiment_id")
        if not isinstance(candidate, Mapping) or not isinstance(spec, Mapping):
            incomplete[index] = {
                "experiment_id": experiment_id,
                "candidate_id": item.get("candidate_id"),
                "baseline": baseline,
                "status": "identity_incomplete",
                "identity_type": item.get("experiment_identity_type"),
            }
            continue
        if not isinstance(experiment_id, str) or _SHA256.fullmatch(experiment_id) is None:
            raise RecipeExperimentScheduleError("recipe_discovery_experiment_identity_invalid")
        try:
            actual_id = canonical_experiment_identity(candidate, spec)
        except RecipeCandidateStoreError as exc:
            raise RecipeExperimentScheduleError(str(exc)) from exc
        if experiment_id != actual_id:
            raise RecipeExperimentScheduleError("recipe_discovery_experiment_identity_mismatch")
        if experiment_id in seen_ids:
            raise RecipeExperimentScheduleError("recipe_experiment_duplicate_identity")
        seen_ids.add(experiment_id)
        complete.append({"candidate": candidate, "spec": spec, "baseline": baseline})

    if schedule and (0 in incomplete or not complete):
        rows = [deferred.get(index, incomplete.get(index, {
            "experiment_id": item.get("experiment_id"),
            "candidate_id": item.get("candidate_id"),
            "baseline": item.get("kind") == "baseline",
            "status": "not_planned",
        })) for index, item in enumerate(schedule)]
        return {
            "schema": "hub-recipe-experiment-plan/1",
            "execution": {"performed": False, "install_performed": False, "activation_performed": False},
            "authorization_required": False,
            "execution_blockers": [
                "exact_baseline_scheduler_input_missing",
                "recipe_bound_task_execution_api_missing",
                "installed_artifact_admission_unavailable",
                "authenticated_runtime_closure_receipt_missing",
                "cleanup_receipt_missing",
            ],
            "results": rows,
        }

    if store is None:
        return {
            "schema": "hub-recipe-experiment-plan/1",
            "execution": {"performed": False, "install_performed": False, "activation_performed": False},
            "authorization_required": False,
            "execution_blockers": [
                "candidate_store_unavailable",
                "recipe_bound_task_execution_api_missing",
                "installed_artifact_admission_unavailable",
                "authenticated_runtime_closure_receipt_missing",
                "cleanup_receipt_missing",
            ],
            "results": [
                {
                    "experiment_id": item.get("experiment_id"),
                    "candidate_id": item.get("candidate_id"),
                    "baseline": item.get("kind") == "baseline",
                    "status": "candidate_store_unavailable",
                }
                for item in schedule if isinstance(item, Mapping)
            ],
        }

    if not complete:
        return {
            "schema": "hub-recipe-experiment-plan/1",
            "execution": {"performed": False, "install_performed": False, "activation_performed": False},
            "authorization_required": False,
            "execution_blockers": ["baseline_experiment_missing"],
            "results": [],
        }

    planned = plan_recipe_experiment_schedule(store, complete, max_experiments=max_experiments)
    by_id = {row["experiment_id"]: row for row in planned["results"]}
    results: list[dict[str, Any]] = []
    for index, item in enumerate(schedule):
        if index in deferred:
            results.append(deferred[index])
            continue
        if index in incomplete:
            results.append(incomplete[index])
            continue
        planned_row = by_id.get(item["experiment_id"])
        if planned_row is None:
            results.append({
                "experiment_id": item["experiment_id"],
                "candidate_id": item.get("candidate_id"),
                "baseline": item.get("kind") == "baseline",
                "status": "identity_missing_from_scheduler",
            })
            continue
        results.append({
            **planned_row,
            "kind": item.get("kind"),
            "parameters": deepcopy(item.get("parameters")),
            "candidate_qualification_status": item.get("candidate_qualification_status"),
            "requires_approval": item.get("requires_approval", False),
            "expected_gain": item.get("expected_gain"),
        })
    planned["results"] = results
    if incomplete:
        planned["authorization_required"] = False
        planned["execution_blockers"] = [
            *planned["execution_blockers"], "one_or_more_experiment_identities_incomplete",
        ]
    return planned
