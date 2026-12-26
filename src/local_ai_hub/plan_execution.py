"""Read-only plan coverage derived from current Agent OS verification gates."""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, defaultdict, deque
from typing import Any

from .verified_execution import EXECUTION_KEY

DEFAULT_TASK_PAGE_SIZE = 64
MAX_TASK_PAGE_SIZE = 128
MAX_CROSS_PLAN_TASKS = 4096
MAX_PENDING_DEPENDENCIES = 4096
MAX_CROSS_PLAN_SECONDS = 15.0
RESTRICTED_VERIFICATION_PAGE = 64
RESTRICTED_EXTERNAL_TASKS = 32
RESTRICTED_EXTERNAL_PLANS = 16
RESTRICTED_EXTERNAL_ATTEMPTS = 64
RESTRICTED_EXTERNAL_SECONDS = 2.0


def partition_coverage(configs: list[dict[str, Any]], *,
                       verified: list[bool] | None = None) -> list[dict[str, Any]]:
    """Never combine different manifests or check matrices into one coverage claim."""
    if verified is not None and len(verified) != len(configs):
        raise ValueError("partition verification flags must match configurations")
    groups: dict[tuple[str, str, int, int, str, str, str, str, bool, str], list[tuple[int, bool]]] = defaultdict(list)
    for position, config in enumerate(configs):
        inventory = config.get("inventory", {})
        partition = inventory.get("partition")
        if not partition:
            continue
        policy_identity = json.dumps(
            {key: value for key, value in inventory.items() if key not in {"resources", "partition"}},
            sort_keys=True, separators=(",", ":"),
        )
        key = (
            partition["manifest_sha256"],
            json.dumps(inventory["checks"], sort_keys=True, separators=(",", ":")),
            partition["size"],
            partition["total"], inventory.get("scope", "repository"), inventory.get("base_revision", ""),
            inventory.get("policy_sha256", ""),
            json.dumps(inventory.get("exclusions", []), sort_keys=True, separators=(",", ":")),
            inventory.get("include_python_imports", False),
            policy_identity,
        )
        groups[key].append((partition["index"], verified[position] if verified is not None else False))
    result = []
    for (digest, _checks, size, total, _scope, _base, _policy, _exclusions,
         _python_imports, _policy_identity), entries in sorted(groups.items()):
        indices = [index for index, _ in entries]
        seen = set(indices)
        verified_indices = {index for index, passed in entries if passed}
        missing = sorted(set(range(total)) - seen)
        duplicate_count = len(indices) - len(seen)
        result.append({
            "manifest_sha256": digest, "partition_size": size,
            "expected_partitions": total, "present_partitions": len(seen),
            "missing_count": len(missing), "missing_preview": missing[:12],
            "duplicate_count": duplicate_count,
            "complete": not missing and not duplicate_count,
            **({"verified_partitions": len(verified_indices),
                "verified_complete": not missing and not duplicate_count and len(verified_indices) == total,
                "unverified_preview": sorted(seen - verified_indices)[:12]} if verified is not None else {}),
        })
    return result


def verified_dependency_closure(
    specs: dict[tuple[str, str], dict[str, Any]], candidates: set[tuple[str, str]],
) -> set[tuple[str, str]]:
    """Resolve verified prerequisites across the observed plan graph in O(V+E)."""
    remaining: dict[tuple[str, str], int] = {}
    dependents: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    ready: deque[tuple[str, str]] = deque()
    for key in candidates:
        spec = specs.get(key)
        if not isinstance(spec, dict):
            continue
        dependencies = {(item["plan_id"], item["task_id"])
                        for item in spec.get("depends_on", [])}
        remaining[key] = len(dependencies)
        if not dependencies:
            ready.append(key)
        for dependency in dependencies:
            if dependency in candidates:
                dependents[dependency].add(key)

    verified: set[tuple[str, str]] = set()
    while ready:
        key = ready.popleft()
        verified.add(key)
        for dependent in dependents.get(key, ()):
            remaining[dependent] -= 1
            if remaining[dependent] == 0:
                ready.append(dependent)
    return verified


def reconcile_plan_dependencies(
    plan_id: str, tasks: dict[str, Any], rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Single-plan closure for callers without external verification snapshots."""
    verified = verified_dependency_closure(
        {(plan_id, task_id): spec for task_id, spec in tasks.items()},
        {(plan_id, row["plan_task_id"]) for row in rows if row["status"] == "verified"},
    )
    return _apply_dependency_closure(plan_id, rows, verified)


def _apply_dependency_closure(
    plan_id: str, rows: list[dict[str, Any]], verified: set[tuple[str, str]],
) -> list[dict[str, Any]]:
    return [
        {**row, "status": "dependency_unverified", "receipt_status": "verified"}
        if row["status"] == "verified" and (plan_id, row["plan_task_id"]) not in verified
        else dict(row)
        for row in rows
    ]


def plan_actionability(plan_id: str, tasks: dict[str, Any], rows: list[dict[str, Any]], *,
                       external_verified: set[tuple[str, str]] | None = None,
                       external_observed: set[tuple[str, str]] | None = None) -> dict[str, Any]:
    """Conservative local-plan scheduling preview, not authorization to execute."""
    by_id = {row["plan_task_id"]: row for row in rows}
    verified = {task_id for task_id, row in by_id.items() if row["status"] == "verified"}
    verified_refs = {(plan_id, task_id) for task_id in verified} | (external_verified or set())
    observed_refs = external_observed or set()
    ready: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    for task_id, row in by_id.items():
        spec = tasks[task_id]
        if row["status"] == "verified" or spec.get("work_status") == "cancelled":
            continue
        dependencies = spec.get("depends_on", [])
        unresolved = [
            {"plan_id": dep["plan_id"], "task_id": dep["task_id"],
             "reason": ("local_dependency_unverified" if dep["plan_id"] == plan_id
                        else "external_dependency_unverified" if (dep["plan_id"], dep["task_id"]) in observed_refs
                        else "external_plan_unchecked")}
            for dep in dependencies
            if (dep["plan_id"], dep["task_id"]) not in verified_refs
        ]
        if unresolved:
            waiting.append({"plan_task_id": task_id, "reason": "dependencies_unverified",
                            "waiting_count": len(unresolved), "waiting_preview": unresolved[:12]})
        elif (row["status"] not in {"unbound", "incomplete"}
              or spec.get("work_status") == "blocked" or spec.get("blocker")):
            waiting.append({"plan_task_id": task_id, "reason": "task_blocked_or_binding_conflict"})
        else:
            ready.append({"plan_task_id": task_id, "status": row["status"],
                          "next_obligation": row.get("next_obligation")})
    ready.sort(key=lambda row: (row["status"] != "incomplete", row["plan_task_id"]))
    waiting.sort(key=lambda row: row["plan_task_id"])
    return {"ready_count": len(ready), "waiting_count": len(waiting),
            "next_plan_task": ready[0] if ready else None,
            "ready_preview": ready[:12], "waiting_preview": waiting[:12]}


def _revision(tracker: Any, root: str) -> str:
    if tracker is None:
        return ""
    state = tracker.fingerprint(root, force=True)
    if (not isinstance(state, dict) or state.get("success") is False
            or state.get("degraded") or state.get("stale")):
        return ""
    return str(state.get("fingerprint", "") or "").strip()


def plan_execution_preview(workspace: Any, plan_id: str, task_store: Any,
                           verifier: Any, tracker: Any, *, task_offset: int = 0,
                           task_limit: int = DEFAULT_TASK_PAGE_SIZE, restricted: bool = False) -> dict[str, Any]:
    """Bounded advisory snapshot; does not change plan status or issue receipts."""
    from .agent_tasks import _task_scope_root
    from .repo_plan.agent_bridge import TaskBindingManager
    from .verification_rules import evaluate_project_completion

    if (type(task_offset) is not int or task_offset < 0
            or type(task_limit) is not int or not 1 <= task_limit <= MAX_TASK_PAGE_SIZE):
        raise ValueError("task page offset must be non-negative and page size must be between 1 and 128")

    snapshot = workspace.get_plan(plan_id, canonical_only=True) if restricted else workspace.get_plan(plan_id)
    root = str(workspace.repo_root)
    tasks = snapshot["plan"].get("tasks", {})
    has_external = any(dep.get("plan_id") != plan_id for spec in tasks.values() for dep in spec.get("depends_on", []))
    edge_count = sum(len(spec.get("depends_on", [])) for spec in tasks.values())
    manager = TaskBindingManager(root)
    binding_snapshots = {plan_id: manager.bindings_for_plan(plan_id)}
    # Large graphs are read page by page. A page can report only its own
    # actionability; it cannot establish plan-wide completion.
    page_verification = restricted and (has_external or edge_count > MAX_PENDING_DEPENDENCIES
        or len(binding_snapshots[plan_id]) > 64 or (len(tasks) > 32 and bool(binding_snapshots[plan_id])))
    if page_verification and task_limit > RESTRICTED_VERIFICATION_PAGE:
        return {"complete": False, "status": "restricted_budget_exceeded", "total_tasks": len(tasks),
                "tasks": [], "truncated": True, "task_page": {"offset": task_offset, "limit": task_limit,
                "total": len(tasks), "next_offset": None, "has_more": False},
                "maximum_verification_page": RESTRICTED_VERIFICATION_PAGE}
    page_task_ids = set(sorted(tasks)[task_offset:task_offset + task_limit]) if page_verification else set()
    selected_tasks: set[str] = set()
    # Unbound restricted previews contain no repository verification claims.
    # Avoid a forced repository fingerprint for this structural-only read.
    needs_revision = not restricted or bool(binding_snapshots[plan_id]) or has_external
    revision = _revision(tracker, root) if needs_revision else ""
    if (needs_revision and not revision) or task_store is None or verifier is None:
        return {"complete": False, "status": "verification_unavailable",
                "total_tasks": len(tasks), "scanned_tasks": 0, "graph_tasks": 0,
                "truncated": bool(tasks), "tasks": [],
                "task_page": {"offset": task_offset, "limit": task_limit, "total": 0,
                              "next_offset": None, "has_more": False},
                "obligation_coverage": {"tasks_with_coverage": 0, "counts": {},
                                        "dimensions": {}, "partial": True}}
    from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanNotFoundError, RepoPlanValidationError

    snapshots = {plan_id: snapshot}
    # Unbound tasks require no verification-store evaluation. Their structural
    # projection is bounded by the plan schema and dependency-edge limit.
    binding_indexes: dict[str, dict[str, list[Any]]] = {}

    def bindings_index(ref_plan: str) -> dict[str, list[Any]]:
        if ref_plan not in binding_indexes:
            index: dict[str, list[Any]] = defaultdict(list)
            for binding in binding_snapshots[ref_plan]:
                index[binding.plan_task_id].append(binding)
            binding_indexes[ref_plan] = index
        return binding_indexes[ref_plan]

    if page_verification:
        remaining_attempts = RESTRICTED_VERIFICATION_PAGE
        for task_key in sorted(tasks)[task_offset:task_offset + task_limit]:
            attempts = len(bindings_index(plan_id).get(task_key, []))
            if attempts <= remaining_attempts:
                selected_tasks.add(task_key)
                remaining_attempts -= attempts

    rows: list[dict[str, Any]] = []
    configs: list[dict[str, Any]] = []
    config_task_ids: list[tuple[str, str]] = []
    obligation_counts: Counter[str] = Counter()
    dimension_counts: dict[str, Counter[str]] = defaultdict(Counter)
    tasks_with_coverage = 0
    counts: Counter[str] = Counter()
    observed: list[tuple[str, Any]] = []
    graph_specs: dict[tuple[str, str], dict[str, Any]] = {}
    graph_rows: dict[tuple[str, str], dict[str, Any]] = {}

    def evaluate_row(ref_plan: str, task_key: str, spec: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        row: dict[str, Any] = {"plan_task_id": task_key, "status": "unbound"}
        config: Any = None
        candidates = bindings_index(ref_plan).get(task_key, [])
        if not candidates:
            return row, config
        attempts = [(b, task_store.get(b.task_id)) for b in candidates]
        attempts.sort(key=lambda item: item[0].bound_at, reverse=True)
        binding, task = attempts[0]
        ambiguous = (len(attempts) > 1 and (
            binding.bound_at == attempts[1][0].bound_at or any(
                old is None or old.status.value not in {"completed", "cancelled"}
                for _, old in attempts[1:]
            )
        ))
        if ambiguous:
            row["status"] = "ambiguous_binding"
        elif (task is None or _task_scope_root(task) != root
              or binding.plan_rel_path != snapshots[ref_plan]["rel_path"]
              or not binding.session_id or binding.session_id != task.context.session_id
              or binding.contract_revision != task.checkpoint.state_data.get("contract_revision", 1)
              or tuple(spec.get("acceptance_criteria", ())) != task.contract.acceptance_criteria):
            row["status"] = "binding_conflict"
        else:
            # Observe all attempts: a stale/superseded attempt changing during
            # evaluation also invalidates the binding snapshot.
            observed.extend((attempt.task_id, state) for attempt, state in attempts)
            row["task_id"] = binding.task_id
            config = task.contract.slo_profile.get(EXECUTION_KEY)
            result = evaluate_project_completion(
                verifier, binding.task_id, root=root, current_revision=revision,
                state_dir=verifier.state_store.db_path.parent,
            )
            execution = result.execution
            row["coverage"] = execution.get("coverage", {})
            row["next_obligation"] = execution.get("next_obligation")
            row["status"] = (
                "verified" if result.complete and task.status.value == "completed"
                and spec.get("work_status") in {"done", "completed"}
                and not any(d.get("disposition") == "pending" for d in spec.get("deliveries", {}).values())
                else "incomplete"
            )
            row["_dimensions"] = execution.get("dimensions", {})
        return row, config

    pending: deque[tuple[str, str]] = deque()
    queued: set[tuple[str, str]] = set()
    omitted_dependency_edges = 0
    omitted_dependency_preview: set[tuple[str, str]] = set()
    dependency_truncated = False

    def enqueue_dependencies(spec: dict[str, Any], *, eligible: bool = True) -> None:
        nonlocal dependency_truncated, omitted_dependency_edges
        if page_verification and not eligible:
            return
        for dep in spec.get("depends_on", []):
            key = (dep["plan_id"], dep["task_id"])
            if page_verification:
                # All local rows already exist or will be added by the root
                # loop. Unchecked local prerequisites remain unverified.
                if key[0] == plan_id:
                    continue
            if key in queued or key in graph_rows:
                continue
            if len(pending) >= MAX_PENDING_DEPENDENCIES:
                dependency_truncated = True
                omitted_dependency_edges += 1
                if len(omitted_dependency_preview) < 12:
                    omitted_dependency_preview.add(key)
                continue
            queued.add(key)
            pending.append(key)

    for plan_task_id, spec in tasks.items():
        if page_verification and plan_task_id not in selected_tasks and bindings_index(plan_id).get(plan_task_id):
            row, config = {"plan_task_id": plan_task_id, "status": "unchecked"}, None
        else:
            row, config = evaluate_row(plan_id, plan_task_id, spec)
        coverage = row.get("coverage", {})
        dimensions = row.pop("_dimensions", {})
        if coverage:
            tasks_with_coverage += 1
            for key in ("total", "verified", "unverified", "stale", "dependency_blocked"):
                obligation_counts[key] += coverage.get(key, 0)
            for dimension, values in dimensions.items():
                for key in ("total", "verified"):
                    dimension_counts[dimension][key] += values.get(key, 0)
        if isinstance(config, dict):
            configs.append(config)
            config_task_ids.append((plan_id, plan_task_id))
        rows.append(row)
        graph_specs[(plan_id, plan_task_id)] = spec
        graph_rows[(plan_id, plan_task_id)] = row
        enqueue_dependencies(
            spec,
            eligible=not page_verification or plan_task_id in selected_tasks
            or plan_task_id in page_task_ids and not bindings_index(plan_id).get(plan_task_id),
        )

    missing: set[tuple[str, str]] = set()
    unavailable_plans: set[str] = set()
    dependency_scan_started = time.monotonic()
    scanned_dependency_tasks = 0
    external_attempts = 0
    while pending:
        if (scanned_dependency_tasks >= (RESTRICTED_EXTERNAL_TASKS if page_verification else MAX_CROSS_PLAN_TASKS)
                or time.monotonic() - dependency_scan_started >= (
                    RESTRICTED_EXTERNAL_SECONDS if page_verification else MAX_CROSS_PLAN_SECONDS)):
            dependency_truncated = True
            break
        key = pending.popleft()
        if key in graph_rows:
            continue
        scanned_dependency_tasks += 1
        ref_plan, ref_task = key
        if ref_plan in unavailable_plans:
            missing.add(key)
            continue
        if ref_plan not in snapshots:
            if page_verification and len(snapshots) - 1 >= RESTRICTED_EXTERNAL_PLANS:
                dependency_truncated = True
                missing.add(key)
                continue
            try:
                snapshots[ref_plan] = (workspace.get_plan(ref_plan, canonical_only=True) if page_verification
                                       else workspace.get_plan(ref_plan))
                binding_snapshots[ref_plan] = manager.bindings_for_plan(ref_plan)
            except (RepoPlanNotFoundError, RepoPlanValidationError, RepoPlanConflictError, OSError, ValueError):
                snapshots.pop(ref_plan, None)
                binding_snapshots.pop(ref_plan, None)
                unavailable_plans.add(ref_plan)
                missing.add(key)
                continue
        spec = snapshots[ref_plan]["plan"].get("tasks", {}).get(ref_task)
        if not isinstance(spec, dict):
            missing.add(key)
            continue
        attempts = len(bindings_index(ref_plan).get(ref_task, []))
        if page_verification and external_attempts + attempts > RESTRICTED_EXTERNAL_ATTEMPTS:
            dependency_truncated = True
            row, config = {"plan_task_id": ref_task, "status": "unchecked"}, None
        else:
            external_attempts += attempts
            row, config = evaluate_row(ref_plan, ref_task, spec)
        coverage = row.get("coverage", {})
        dimensions = row.pop("_dimensions", {})
        if coverage:
            tasks_with_coverage += 1
            for field in ("total", "verified", "unverified", "stale", "dependency_blocked"):
                obligation_counts[field] += coverage.get(field, 0)
            for dimension, values in dimensions.items():
                for field in ("total", "verified"):
                    dimension_counts[dimension][field] += values.get(field, 0)
        if isinstance(config, dict):
            configs.append(config)
            config_task_ids.append(key)
        graph_rows[key] = row
        graph_specs[key] = spec
        enqueue_dependencies(spec)

    verified = verified_dependency_closure(
        graph_specs, {key for key, row in graph_rows.items() if row["status"] == "verified"},
    )
    for key, row in graph_rows.items():
        if row["status"] == "verified" and key not in verified:
            graph_rows[key] = {**row, "status": "dependency_unverified", "receipt_status": "verified"}
    rows = [graph_rows[(plan_id, row["plan_task_id"])] for row in rows]
    counts.update(row["status"] for row in rows)
    partitions = partition_coverage(configs, verified=[key in verified for key in config_task_ids])
    try:
        stable = (
            all((workspace.get_plan(ref, canonical_only=True) if restricted else workspace.get_plan(ref))["file_revision"] == item["file_revision"]
                for ref, item in snapshots.items())
            and (not needs_revision or _revision(tracker, root) == revision)
            and all(manager.bindings_for_plan(ref) == items for ref, items in binding_snapshots.items())
            and all(task_store.get(task_id) == task for task_id, task in observed)
        )
    except (RepoPlanNotFoundError, RepoPlanValidationError, RepoPlanConflictError, OSError, ValueError):
        stable = False
    if not stable:
        # A changed snapshot cannot support any of the sampled proof claims.
        return {"complete": False, "status": "snapshot_changed", "total_tasks": len(tasks),
                "scanned_tasks": 0, "graph_tasks": 0, "truncated": True, "tasks": [],
                "task_page": {"offset": task_offset, "limit": task_limit, "total": len(tasks),
                              "next_offset": None, "has_more": False},
                "obligation_coverage": {"tasks_with_coverage": 0, "counts": {},
                                        "dimensions": {}, "partial": True},
                "actionability": {"status": "partial_or_changed_snapshot", "next_plan_task": None},
                "advisory": True}
    external_rows = {key: row for key, row in graph_rows.items() if key[0] != plan_id}
    external_verified = {key for key in verified if key[0] != plan_id}
    unresolved_pending = {key for key in pending if key not in graph_rows}
    external_observed = (set(external_rows) | {key for key in missing if key[0] != plan_id}
                         | {key for key in unresolved_pending if key[0] != plan_id}
                         | {key for key in omitted_dependency_preview if key[0] != plan_id})
    unresolved = sorted(key for key in external_observed if key not in external_verified)
    unresolved_pending_preview = sorted(unresolved_pending)[:12]
    dependency_truncated = dependency_truncated or bool(unresolved_pending)
    exhaustive = len(rows) == len(tasks)
    # Restricted mode bounds work, but does not make a fully observed small
    # graph incomplete. Unselected local tasks, unresolved dependencies and
    # budget exhaustion already fail the same evidence checks below.
    complete = bool(tasks) and stable and exhaustive and not dependency_truncated and not unresolved and counts["verified"] == len(tasks) and all(
        group["verified_complete"] for group in partitions
    )
    hierarchy_rows = [
        {
            **row,
            "plan_id": ref_plan,
            "title": graph_specs[(ref_plan, task_id)].get("title"),
            "description": graph_specs[(ref_plan, task_id)].get("description"),
            "work_status": graph_specs[(ref_plan, task_id)].get("work_status"),
            "depends_on": graph_specs[(ref_plan, task_id)].get("depends_on", []),
        }
        for (ref_plan, task_id), row in sorted(graph_rows.items())
    ]
    page_rows = [row for row in hierarchy_rows if row["plan_id"] == plan_id] if page_verification else hierarchy_rows
    task_page = page_rows[task_offset:task_offset + task_limit]
    next_offset = task_offset + len(task_page)
    binding_fingerprints = {
        ref_plan: sorted(
            (binding.plan_task_id, binding.task_id, str(binding.bound_at),
             binding.plan_rel_path, binding.session_id, binding.contract_revision)
            for binding in bindings
        )
        for ref_plan, bindings in binding_snapshots.items()
    }
    snapshot_id = hashlib.sha256(json.dumps({
        "repository_revision": revision,
        "plan_revisions": [(plan_id, snapshot["file_revision"])] if page_verification else sorted(
            (ref, item["file_revision"]) for ref, item in snapshots.items()),
        "bindings": {plan_id: binding_fingerprints[plan_id]} if page_verification else binding_fingerprints,
        "pending_dependencies": [] if page_verification else sorted(unresolved_pending),
        "omitted_dependency_edges": 0 if page_verification else omitted_dependency_edges,
        "omitted_dependency_preview": [] if page_verification else sorted(omitted_dependency_preview),
        "verification_scope": "page" if page_verification else "graph",
        # A page-scoped identity fences structure and bindings. Individual
        # verification results are sampled afresh and never certify the graph.
        "tasks": [] if page_verification else [(plan, task, row["status"], row.get("coverage", {}), row.get("next_obligation"))
                  for (plan, task), row in sorted(graph_rows.items())],
    }, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()
    return {
        "complete": complete, "status": "snapshot" if stable else "snapshot_changed",
        "total_tasks": len(tasks), "scanned_tasks": sum(row["status"] != "unchecked" for row in rows),
        "graph_tasks": len(graph_rows),
        "truncated": (not exhaustive or dependency_truncated
                      or page_verification and counts["unchecked"] > 0), "counts": dict(counts),
        "verification_scope": "page" if page_verification else "graph",
        "repository_revision": revision, "plan_revision": snapshot["file_revision"],
        "execution_snapshot_id": snapshot_id,
        "partition_groups": partitions, "tasks": task_page,
        "task_page": {"offset": task_offset, "limit": task_limit, "total": len(page_rows),
                       "next_offset": next_offset if next_offset < len(page_rows) else None,
                       "has_more": next_offset < len(page_rows)},
        "referenced_dependencies": {"scanned_plans": len((set(snapshots) | unavailable_plans) - {plan_id}),
                                    "scanned_tasks": len(external_rows),
                                    "scanned_references": scanned_dependency_tasks,
                                    "verified_tasks": len(external_verified), "unresolved_count": len(unresolved),
                                    "unresolved_preview": [{"plan_id": p, "task_id": t} for p, t in unresolved[:12]],
                                    "pending_preview": [{"plan_id": p, "task_id": t}
                                                        for p, t in unresolved_pending_preview],
                                    "omitted_dependency_edges": omitted_dependency_edges,
                                    "omitted_dependency_preview": [
                                        {"plan_id": p, "task_id": t}
                                        for p, t in sorted(omitted_dependency_preview)
                                    ],
                                    "limits": {"cross_plan_task_references": (RESTRICTED_EXTERNAL_TASKS if page_verification else MAX_CROSS_PLAN_TASKS),
                                               "pending_dependency_edges": MAX_PENDING_DEPENDENCIES,
                                               "evaluation_seconds": (RESTRICTED_EXTERNAL_SECONDS if page_verification else MAX_CROSS_PLAN_SECONDS),
                                               **({"cross_plan_plans": RESTRICTED_EXTERNAL_PLANS,
                                                   "cross_plan_attempts": RESTRICTED_EXTERNAL_ATTEMPTS} if page_verification else {})},
                                    "truncated": dependency_truncated},
        "actionability": plan_actionability(
            plan_id,
            ({key: tasks[key] for key in sorted(page_task_ids)} if page_verification else tasks),
            ([row for row in rows if row["plan_task_id"] in page_task_ids] if page_verification else rows),
            external_verified=external_verified, external_observed=external_observed,
        ) if stable and exhaustive and not dependency_truncated else {
            "status": "partial_or_changed_snapshot", "next_plan_task": None,
        },
        "obligation_coverage": {"tasks_with_coverage": tasks_with_coverage,
                                "counts": dict(obligation_counts),
                                "dimensions": {name: dict(values) for name, values in sorted(dimension_counts.items())},
                                "partial": (page_verification or not exhaustive or tasks_with_coverage != len(graph_rows)
                                            or dependency_truncated or bool(unresolved) or not stable)},
        "advisory": True,
    }
