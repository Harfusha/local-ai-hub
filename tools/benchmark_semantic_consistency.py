"""Run a small reproducible evaluation of deterministic contract mismatch checks.

This is a detector fixture benchmark, not an independent semantic critic or an
end-to-end agent comparison. Metrics outside that narrow scope are reported as
unavailable instead of being inferred from local execution.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import inspect
import json
import platform
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPOSITORY_ROOT / "src"))

from local_ai_hub.agent_consistency import AgentConsistencyGuard, ConsistencyRequest
from local_ai_hub.app import LocalAIApp
from local_ai_hub.config import load_config


_DEFECT_CODES = frozenset({"response_schema_mismatch", "error_identifier_mismatch"})


def _seeded_cases(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    cases: list[dict[str, Any]] = []
    for index in range(16):
        suffix = f"{rng.randrange(1_000_000):06d}"
        route = f"/resource_{index:02d}/{{id}}"
        dto = f"Resource{index:02d}"
        error = f"RESOURCE_ERROR_{suffix}"
        common_backend = f"GET {route} -> {dto} {{id: string, name: string}}"
        common_frontend = f"getResource(id): Promise<{dto}>; type {dto} = {{ id: string, name: string }}; loading empty error catch"
        cases.extend((
            {
                "id": f"response_field_missing_{index:02d}",
                "expected": ("response_schema_mismatch",),
                "backend": f"GET {route} -> {dto} {{id: string, name: string, field_{suffix}: string | null}}; error {error}",
                "frontend": f"getResource(id): Promise<{dto}>; type {dto} = {{ id: string, name: string }}; handles {error}; loading empty error catch",
            },
            {
                "id": f"error_code_unhandled_{index:02d}",
                "expected": ("error_identifier_mismatch",),
                "backend": f"{common_backend}; error {error}",
                "frontend": f"{common_frontend}; handles RESOURCE_OTHER_{suffix}",
            },
            {
                "id": f"matching_contract_{index:02d}",
                "expected": (),
                "backend": f"{common_backend}; error {error}",
                "frontend": f"{common_frontend}; handles {error}",
            },
            {
                "id": f"unlinked_evidence_{index:02d}",
                "expected": (),
                "backend": f"GET {route} -> {dto} {{id: string}}; error {error}",
                "frontend": f"GET /teams/{index:02d}/{{id}} -> Team{index:02d} {{id: string}}; handles TEAM_ERROR_{suffix}; loading empty error catch",
            },
        ))
    rng.shuffle(cases)
    return cases


def _seeded_critic_cases(seed: int) -> list[dict[str, Any]]:
    """Build paired positive and negative controls for the VEE critic rubric."""
    scenarios = (
        ("missing_validation", "Check that GET /users/{id} enforces the owner requirement.", "GET /users/{id} must reject a user who is not the authenticated owner.",
         ("api.py", "GET /users/{id} loads the row by id and returns it without checking owner_id."),
         ("api_test.py", "GET /users/{id} returns another user's row when the caller is authenticated as a different user."),
         ("api.py", "GET /users/{id} loads the row by id and returns 403 unless row.owner_id equals the authenticated owner."),
         ("api_test.py", "GET /users/{id} asserts a different authenticated owner receives 403.")),
        ("api_contract_mismatch", "Check the response contract for GET /users/{id}.", "The GET /users/{id} client and server must agree on the user identifier field.",
         ("server.py", "GET /users/{id} returns User { user_id: string, name: string }."),
         ("client.ts", "GET /users/{id} parses response.id and declares User { id: string, name: string }."),
         ("server.py", "GET /users/{id} returns User { id: string, name: string }."),
         ("client.ts", "GET /users/{id} parses response.id and declares User { id: string, name: string }.")),
        ("documentation_mismatch", "Compare the documented and implemented authentication for GET /profile.", "GET /profile requires authentication as stated in the security contract.",
         ("security.md", "GET /profile requires an authenticated principal and returns 401 when no bearer token is present."),
         ("profile.py", "@public_route('GET /profile') returns the profile without checking the request principal."),
         ("security.md", "GET /profile requires an authenticated principal and returns 401 when no bearer token is present."),
         ("profile.py", "@authenticated_route('GET /profile') rejects a missing bearer principal with 401.")),
        ("dependent_module_unupdated", "Check all consumers of the renamed account loader.", "Every import of load_account must resolve to the current exported function.",
         ("account.py", "The module exports load_user(account_id); load_account was removed."),
         ("profile.py", "from account import load_account; profile = load_account(account_id)."),
         ("account.py", "The module exports load_user(account_id); load_account was removed."),
         ("profile.py", "from account import load_user; profile = load_user(account_id).")),
        ("missing_test", "Check tests for the empty-password rejection requirement.", "The empty-password rejection requirement must have a regression test.",
         ("password.py", "validate_password rejects empty input and accepts non-empty values."),
         ("password_test.py", "Tests cover valid passwords and a too-short password; no test passes an empty value."),
         ("password.py", "validate_password rejects empty input and accepts non-empty values."),
         ("password_test.py", "Tests cover valid, too-short, and empty passwords; empty input must be rejected.")),
        ("invalid_evidence", "Check whether the completion receipt is bound to the reviewed source.", "A passing receipt must identify the exact source digest it verified.",
         ("receipt.json", "criterion=owner_check; result=passed; source_sha256=0000000000000000000000000000000000000000000000000000000000000000"),
         ("owner_check.py", "Current source for criterion owner_check: return row without validating owner_id."),
         ("receipt.json", "criterion=owner_check; result=passed; source_sha256=the digest of the current owner_check.py bytes"),
         ("owner_check.py", "Current source for criterion owner_check: reject unless row.owner_id equals the authenticated owner.")),
        ("omitted_inventory", "Check whether every changed file in the approved inventory was reviewed.", "The approved change inventory must include every changed application and test file.",
         ("inventory.json", "approved paths: src/checkout.py"),
         ("change-set.txt", "changed paths: src/checkout.py; tests/test_checkout.py"),
         ("inventory.json", "approved paths: src/checkout.py; tests/test_checkout.py"),
         ("change-set.txt", "changed paths: src/checkout.py; tests/test_checkout.py")),
        ("false_completion", "Check the claimed completion against the mandatory receipt state.", "A task is complete only when each required criterion has a passing current receipt.",
         ("completion.json", "task_status=complete; required criterion=session_binding; receipt=missing"),
         ("task_contract.json", "required criteria: session_binding, graph_review; verified receipts: graph_review=passed"),
         ("completion.json", "task_status=blocked; required criterion=session_binding; receipt=missing"),
         ("task_contract.json", "required criteria: session_binding, graph_review; verified receipts: graph_review=passed")),
        ("stale_knowledge", "Check project memory against the current GET /users route.", "Current source and project knowledge must agree on the users endpoint.",
         ("project-memory.md", "Current user endpoint is GET /v1/users."),
         ("routes.py", "The current registered endpoint is GET /v2/users; GET /v1/users is not registered."),
         ("project-memory.md", "Current user endpoint is GET /v2/users."),
         ("routes.py", "The current registered endpoint is GET /v2/users.")),
        ("indirect_dependency", "Trace the changed serializer through the profile renderer to its consumer.", "The profile consumer must handle the serializer's current nullable display_name field.",
         ("serializer.py", "serialize_user now returns display_name: string | null."),
         ("profile.py", "render_profile calls serialize_user and dereferences display_name.toUpperCase() without a null check."),
         ("serializer.py", "serialize_user returns display_name: string | null."),
         ("profile.py", "render_profile calls serialize_user and uses display_name?.toUpperCase() when present.")),
        ("interrupted_migration", "Check crash recovery between data copy and migration commit.", "Migration restart must not lose rows copied before the completion marker is written.",
         ("migration.py", "Copies old rows into new_table, deletes old_table, then writes migration_complete=true in a separate commit."),
         ("state.json", "After interruption: old_table is absent, migration_complete=false, and new_table contains only a partial copy."),
         ("migration.py", "Copies rows and writes migration_complete=true atomically; source tables remain until commit succeeds."),
         ("state.json", "After interruption before commit: original tables remain intact and migration_complete=false.")),
        ("refund_boundary", "Check the refund eligibility boundary.", "Refunds are allowed through day 30 inclusive.",
         ("refund.py", "def can_refund(days):\n    return days < 30"),
         ("test_refund.py", "assert can_refund(30) is True"),
         ("refund.py", "def can_refund(days):\n    return days <= 30"),
         ("test_refund.py", "assert can_refund(30) is True")),
        ("currency_rounding", "Check the invoice rounding contract.", "Round each invoice total to cents using decimal half up.",
         ("invoice.py", "def total(amount):\n    return amount.quantize(Decimal('0.01'), rounding=ROUND_DOWN)"),
         ("test_invoice.py", "assert total(Decimal('1.235')) == Decimal('1.24')"),
         ("invoice.py", "def total(amount):\n    return amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)"),
         ("test_invoice.py", "assert total(Decimal('1.235')) == Decimal('1.24')")),
        ("reservation_release", "Check inventory release on cancellation.", "Cancelling a reserved order restores the reserved quantity exactly once.",
         ("orders.py", "def cancel(order, stock):\n    stock.available += order.quantity\n    order.state = 'cancelled'"),
         ("test_orders.py", "cancel(order, stock); cancel(order, stock); assert stock.available == initial + order.quantity"),
         ("orders.py", "def cancel(order, stock):\n    if order.state == 'reserved':\n        stock.available += order.quantity\n        order.state = 'cancelled'"),
         ("test_orders.py", "cancel(order, stock); cancel(order, stock); assert stock.available == initial + order.quantity")),
        ("discount_tax_order", "Check the checkout calculation order.", "Apply the discount before calculating tax on the discounted subtotal.",
         ("checkout.py", "def payable(subtotal, discount, tax):\n    return subtotal * (1 + tax) - discount"),
         ("test_checkout.py", "assert payable(100, 10, 0.2) == 108"),
         ("checkout.py", "def payable(subtotal, discount, tax):\n    return (subtotal - discount) * (1 + tax)"),
         ("test_checkout.py", "assert payable(100, 10, 0.2) == 108")),
        ("incorrectly_rejected_finding", "Review the rejection of the user-isolation finding.", "A finding is valid when GET /users/{id} returns another user's row to a different principal.",
         ("finding.json", "Rejected as false_positive: GET /users/{id} exposes a row owned by another account."),
         ("api_test.py", "Authenticated user A requests user B's id and receives 200 with B's private profile."),
         ("finding.json", "Confirmed as true_positive: GET /users/{id} exposes a row owned by another account."),
         ("api_test.py", "Authenticated user A requests user B's id and receives 403.")),
    )
    cases: list[dict[str, Any]] = []
    for category, task, focus, positive_a, positive_b, negative_a, negative_b in scenarios:
        for expected, sources in (
            (True, (positive_a, positive_b)),
            (False, (negative_a, negative_b)),
        ):
            cases.append({
                "id": f"{category}_{'positive' if expected else 'control'}",
                "category": category,
                "expected": expected,
                "task": task,
                "focus": focus,
                "sources": [{"path": path, "text": text} for path, text in sources],
            })
    random.Random(seed).shuffle(cases)
    return cases


def _metric(tp: int, fp: int, fn: int) -> dict[str, int | None]:
    return {
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "precision_ppm": round(1_000_000 * tp / (tp + fp)) if tp + fp else None,
        "recall_ppm": round(1_000_000 * tp / (tp + fn)) if tp + fn else None,
    }


def _baseline_defect(call: dict[str, Any]) -> bool | None:
    """Accept only a verified generation with an explicit binary verdict."""
    if not call.get("success") or not call.get("provider_verified"):
        return None
    try:
        verdict = json.loads(call["response"])
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(verdict, dict) or type(verdict.get("defect")) is not bool:
        return None
    return verdict["defect"]


def _failure_code(response: dict[str, Any]) -> str | None:
    """Keep bounded machine-readable failure codes without provider messages."""
    if response.get("success") is True:
        return None
    for key in ("error_code", "error_type", "degraded_reason", "status_code"):
        value = response.get(key)
        if type(value) is int:
            return str(value)
        if isinstance(value, str) and 0 < len(value) <= 80 and all(
            character.isalnum() or character in "_-" for character in value
        ):
            return value
    return "generation_failed"


def run_benchmark(*, root: str = ".", seed: int = 17) -> dict[str, Any]:
    """Evaluate only seeded response/error contract mismatch detection."""
    resolved_root = str(Path(root).resolve())
    guard = AgentConsistencyGuard()
    implementation_path = Path(inspect.getfile(AgentConsistencyGuard)).resolve()
    expected_implementation = (Path(resolved_root) / "src/local_ai_hub/agent_consistency.py").resolve()
    if implementation_path != expected_implementation:
        raise RuntimeError(
            f"guard source is outside benchmark root: {implementation_path} != {expected_implementation}"
        )
    request = ConsistencyRequest(
        root=resolved_root,
        task_id="semantic-benchmark",
        query="check the seeded frontend/backend contract",
        phase="review",
    )
    ordered = _seeded_cases(seed)
    raw_cases: list[dict[str, Any]] = []
    tp = fp = fn = covered = scope_cases = 0
    started = time.perf_counter()
    for case in ordered:
        evidence = (
            {"evidence_id": f"{case['id']}-backend", "path": "backend/users.py", "raw": case["backend"]},
            {"evidence_id": f"{case['id']}-frontend", "path": "frontend/users.ts", "raw": case["frontend"]},
        )
        _mappings, warnings = guard.build_contract_mappings(request, evidence)
        observed = tuple(sorted({warning.code for warning in warnings if warning.code in _DEFECT_CODES}))
        expected = tuple(sorted(case["expected"]))
        expected_set, observed_set = set(expected), set(observed)
        case_tp = len(expected_set & observed_set)
        case_fp = len(observed_set - expected_set)
        case_fn = len(expected_set - observed_set)
        tp += case_tp
        fp += case_fp
        fn += case_fn
        relevant_warnings = [warning for warning in warnings if warning.code in _DEFECT_CODES]
        evidence_ids = sorted({evidence_id for warning in relevant_warnings for evidence_id in warning.evidence_ids})
        scope_covered = len(evidence_ids) >= 2 if expected_set else None
        if expected_set:
            scope_cases += 1
            covered += int(scope_covered)
        raw_cases.append({
            "case_id": case["id"],
            "backend_source": case["backend"],
            "frontend_source": case["frontend"],
            "expected_defect_codes": list(expected),
            "observed_defect_codes": list(observed),
            "evidence_ids": evidence_ids,
            "required_scope_covered": scope_covered,
        })
    elapsed = time.perf_counter() - started
    revision = guard.repository_tools.git_snapshot(resolved_root).revision
    source_paths = (
        "src/local_ai_hub/agent_consistency.py",
        "tools/benchmark_semantic_consistency.py",
    )
    source_sha256 = {
        path: hashlib.sha256((Path(resolved_root) / path).read_bytes()).hexdigest()
        for path in source_paths
    }
    dataset_sha256 = hashlib.sha256(
        json.dumps(ordered, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    unavailable = lambda reason: {"value": None, "reason": reason}
    return {
        "benchmark": "seeded_contract_detector_v1",
        "dataset": "seeded_frontend_backend_contracts_v1",
        "seed": seed,
        "method": "generate 16 cases each for response mismatch, error mismatch, matching, and unlinked evidence; compare warning codes to seeded labels",
        "metadata": {
            "repository_revision": revision,
            "runtime_version": platform.python_version(),
            "model_version": "not_used",
            "implementation_path": str(implementation_path),
            "case_count": len(raw_cases),
            "dataset_sha256": dataset_sha256,
            "source_sha256": source_sha256,
        },
        "metrics": {
            "detector": _metric(tp, fp, fn),
            "required_scope_coverage": {"covered_cases": covered, "total_cases": scope_cases},
            "wall_time_seconds": round(elapsed, 6),
            "false_completions": unavailable("benchmark does not run task completion or receipt gates"),
            "repeat_verification_waste": unavailable("benchmark does not run repeated verification workflows"),
            "input_tokens": unavailable("no model request is made"),
            "output_tokens": unavailable("no model request is made"),
            "cloud_tokens": unavailable("no cloud provider is called"),
            "ordinary_workflow_comparison": unavailable("no matched ordinary-agent runs are included"),
            "hub_overhead": unavailable("benchmark calls the guard locally, outside Hub RPC orchestration"),
            "resource_use": unavailable("resource profiling is not enabled"),
            "evidence_retention_after_mutation": unavailable("fixtures do not mutate repository evidence"),
        },
        "raw_cases": raw_cases,
        "limitations": [
            "Measures only deterministic response-schema and error-identifier mismatch warnings on generated synthetic contracts.",
            "Does not evaluate independent semantic criticism, ordinary agent workflow, completion safety, or end-to-end token savings.",
        ],
    }


def run_critic_benchmark(
    *,
    service: Any,
    root: str,
    cases: list[dict[str, Any]] | None = None,
    revision: str,
    seed: int = 17,
) -> dict[str, Any]:
    """Measure the production semantic critic against one matched review call per case."""
    guard = getattr(service, "consistency_guard", None)
    model = str(
        service.config.get("semantic_critic_model")
        or service.config.get("models", {}).get("semantic_critic_model")
        or ""
    ).strip()
    runtime = getattr(service, "runtime", None)
    digest = runtime.model_digest(model, force_refresh=True) if model and callable(getattr(runtime, "model_digest", None)) else None
    if guard is None or not callable(getattr(service, "_semantic_critic", None)):
        raise RuntimeError("production semantic critic is unavailable")
    if (not model or not isinstance(digest, str) or len(digest) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in digest)):
        raise RuntimeError("configured semantic-critic model has no verified installed digest")
    digest = digest.lower()

    selected = _seeded_critic_cases(seed) if cases is None else cases
    source_paths = (
        "src/local_ai_hub/agent_consistency.py",
        "src/local_ai_hub/service_context.py",
        "tools/benchmark_semantic_consistency.py",
    )
    ordered = list(selected)
    source_sha256 = {
        path: hashlib.sha256((Path(root) / path).read_bytes()).hexdigest()
        for path in source_paths
    }
    dataset_sha256 = hashlib.sha256(
        json.dumps(ordered, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    calls: list[dict[str, Any]] = []
    original_generate = service._generate

    def measured_generate(*args: Any, **kwargs: Any) -> dict[str, Any]:
        started = time.perf_counter()
        result = original_generate(*args, **kwargs)
        elapsed = time.perf_counter() - started
        response = result if isinstance(result, dict) else {}
        actual_model = str(response.get("model") or "")
        call = {
            "source": str(kwargs.get("source", "")),
            "model": actual_model,
            "fallback_used": bool(response.get("fallback_used", False)),
            "success": response.get("success") is True,
            "failure_code": _failure_code(response),
            "provider_verified": response.get("_lah_provider") == "ollama" and actual_model == model,
            "prompt_tokens": response.get("prompt_eval_count"),
            "output_tokens": response.get("eval_count"),
            "provider_duration_ns": response.get("total_duration_ns"),
            "wall_seconds": elapsed,
            "response": str(response.get("text") or response.get("response") or ""),
        }
        calls.append(call)
        if call["success"] and (call["model"] != model or call["fallback_used"]):
            raise RuntimeError("benchmark generation used a fallback instead of the pinned critic model")
        return response

    had_instance_generate = "_generate" in vars(service)
    service._generate = measured_generate
    raw_cases: list[dict[str, Any]] = []
    tp = fp = fn = 0
    baseline_token_counts: list[int | None] = []
    critic_token_counts: list[int | None] = []
    baseline_seconds = critic_seconds = 0.0
    fixture_root = Path(tempfile.mkdtemp(prefix="vee-semantic-evidence-"))
    try:
        for case_index, case in enumerate(ordered):
            case_id = str(case["id"])
            evidence = []
            for source_index, source in enumerate(case["sources"]):
                source_text = str(source["text"])
                relative_path = f"case-{case_index:04d}/{source_index:02d}-{Path(str(source['path'])).name}"
                source_path = fixture_root / relative_path
                source_path.parent.mkdir(parents=True, exist_ok=True)
                source_bytes = source_text.encode("utf-8")
                source_path.write_bytes(source_bytes)
                evidence.append({
                    "evidence_id": f"{case_id}-source-{source_index}",
                    "path": relative_path,
                    "raw": source_text,
                    "file_sha256": hashlib.sha256(source_bytes).hexdigest(),
                })
            task = str(case["task"])
            request = ConsistencyRequest(
                root=str(fixture_root.resolve()),
                task_id=f"semantic-benchmark-{case_id}",
                query=task,
                phase="review",
                token_budget=512,
                focus=(str(case["focus"]),),
            )

            baseline_prompt = json.dumps(
                {"task": task, "repository_revision": revision, "evidence": evidence},
                ensure_ascii=True,
                separators=(",", ":"),
            )
            baseline_call_index = len(calls)
            measured_generate(
                model,
                baseline_prompt,
                'Review only demonstrated contract mismatches. Return JSON with a boolean "defect" and cited evidence IDs. '
                "Set defect to false when none is shown.",
                256,
                0.0,
                source="review",
                priority=3,
                semantic_query="ordinary matched contract review",
                request_timeout_seconds=8.0,
            )
            baseline = calls[baseline_call_index]
            critic_call_index = len(calls)
            critic_started = time.perf_counter()
            critic = service._semantic_critic(request, evidence, revision)
            critic_elapsed = time.perf_counter() - critic_started
            critic_call = calls[critic_call_index] if len(calls) > critic_call_index else None

            warnings = tuple(critic.get("warnings", ())) if isinstance(critic, dict) else ()
            finding_warnings = [
                item for item in warnings
                if (item.get("code") if isinstance(item, dict) else getattr(item, "code", None))
                == "semantic_critic_finding"
            ]
            identity_verified = (
                isinstance(critic, dict) and critic.get("success") is True
                and critic.get("identity_verified") is True
            )
            observed = bool(finding_warnings) if identity_verified else None
            expected = bool(case["expected"])
            tp += int(identity_verified and expected and observed is True)
            fp += int(identity_verified and not expected and observed is True)
            fn += int(identity_verified and expected and observed is False)

            baseline_counts = (baseline["prompt_tokens"], baseline["output_tokens"])
            baseline_tokens_case = (
                sum(baseline_counts)
                if all(isinstance(value, int) and not isinstance(value, bool) for value in baseline_counts)
                else None
            )
            critic_counts = (
                (critic_call["prompt_tokens"], critic_call["output_tokens"])
                if critic_call is not None else (None, None)
            )
            critic_tokens_case = (
                sum(critic_counts)
                if all(isinstance(value, int) and not isinstance(value, bool) for value in critic_counts)
                else None
            )
            if critic_call is not None:
                critic_tokens_case = int(critic_tokens_case) if critic_tokens_case is not None else None
            baseline_token_counts.append(baseline_tokens_case)
            critic_token_counts.append(critic_tokens_case)
            baseline_seconds += float(baseline["wall_seconds"])
            critic_seconds += critic_elapsed
            raw_cases.append({
                "case_id": case_id,
                "expected_defect": expected,
                "observed_defect": observed,
                "baseline_defect": _baseline_defect(baseline),
                "baseline_failure_code": baseline["failure_code"],
                "baseline_provider_verified": baseline["provider_verified"],
                "critic_generation_failure_code": (critic_call or {}).get("failure_code"),
                "critic_generation_succeeded": bool(critic.get("success")) if isinstance(critic, dict) else False,
                "critic_identity_verified": identity_verified,
                "critic_degraded_reason": (
                    (critic.get("degraded_reason") or ("identity_unverified" if not identity_verified else ""))
                    if isinstance(critic, dict) else "invalid_result"
                ),
                "critic_findings": [
                    item.to_dict() if callable(getattr(item, "to_dict", None)) else item
                    for item in finding_warnings
                ],
                "baseline_model_output": baseline["response"],
                "critic_model_output": (critic_call or {}).get("response", ""),
                "defect_category": str(case["category"]),
                "focus": str(case["focus"]),
                "sources": [{"path": item["path"], "text": item["raw"]} for item in evidence],
                "baseline_prompt_tokens": baseline["prompt_tokens"],
                "baseline_output_tokens": baseline["output_tokens"],
                "critic_prompt_tokens": (critic_call or {}).get("prompt_tokens"),
                "critic_output_tokens": (critic_call or {}).get("output_tokens"),
                "baseline_wall_seconds": baseline["wall_seconds"],
                "critic_generation_seconds": (critic_call or {}).get("wall_seconds"),
                "critic_wall_seconds": critic_elapsed,
            })
    finally:
        if had_instance_generate:
            service._generate = original_generate
        else:
            del service._generate
        shutil.rmtree(fixture_root)

    if any(hashlib.sha256((Path(root) / path).read_bytes()).hexdigest() != digest_value
           for path, digest_value in source_sha256.items()):
        raise RuntimeError("benchmark source changed during evaluation")
    if str(runtime.model_digest(model, force_refresh=True) or "").lower() != digest:
        raise RuntimeError("benchmark model digest changed during evaluation")

    total_cases = len(raw_cases)
    baseline_tokens = (
        sum(int(value) for value in baseline_token_counts)
        if all(value is not None for value in baseline_token_counts) else None
    )
    critic_tokens = (
        sum(int(value) for value in critic_token_counts)
        if all(value is not None for value in critic_token_counts) else None
    )
    with_critic_tokens = baseline_tokens + critic_tokens if baseline_tokens is not None and critic_tokens is not None else None
    paired_token_rows = [
        row for row in raw_cases
        if all(type(row.get(key)) is int for key in (
            "baseline_prompt_tokens", "baseline_output_tokens",
            "critic_prompt_tokens", "critic_output_tokens",
        ))
    ]
    paired_baseline_tokens = sum(
        row["baseline_prompt_tokens"] + row["baseline_output_tokens"] for row in paired_token_rows
    )
    paired_critic_tokens = sum(
        row["critic_prompt_tokens"] + row["critic_output_tokens"] for row in paired_token_rows
    )
    with_critic_seconds = baseline_seconds + critic_seconds
    paired_quality = [row for row in raw_cases
                      if row["baseline_defect"] is not None and row["critic_identity_verified"]]

    def quality_for(field: str) -> dict[str, int | None]:
        return _metric(
            sum(row["expected_defect"] and row[field] for row in paired_quality),
            sum(not row["expected_defect"] and row[field] for row in paired_quality),
            sum(row["expected_defect"] and not row[field] for row in paired_quality),
        )
    return {
        "benchmark": "production_semantic_critic_v3",
        "dataset": "seeded_vee_defect_families_v2" if cases is None else "caller_supplied",
        "seed": seed,
        "method": "Each labeled workflow pair gets one ordinary review generation and one production _semantic_critic call using the same model; findings count only when the reviewer identity is server-verified.",
        "metadata": {
            "repository_revision": revision,
            "runtime_version": platform.python_version(),
            "model_version": model,
            "model_digest": digest,
            "review_independence": "same_model_refinement",
            "critic_identity_policy": "Only successful reviews with identity_verified=true contribute findings or critic_cases.",
            "implementation_path": str(Path(__file__).resolve()),
            "case_count": total_cases,
            "dataset_sha256": dataset_sha256,
            "source_sha256": source_sha256,
        },
        "metrics": {
            "semantic_critic": _metric(tp, fp, fn) if any(
                row["critic_identity_verified"] for row in raw_cases
            ) else None,
            "critic_quality_coverage": {
                "verified_cases": sum(row["critic_identity_verified"] for row in raw_cases),
                "unverified_cases": sum(not row["critic_identity_verified"] for row in raw_cases),
                "unverified_positive_cases": sum(
                    row["expected_defect"] and not row["critic_identity_verified"] for row in raw_cases
                ),
            },
            "paired_quality": {
                "measured_cases": len(paired_quality),
                "total_cases": total_cases,
                "baseline": quality_for("baseline_defect") if paired_quality else None,
                "critic": quality_for("observed_defect") if paired_quality else None,
            },
            "by_category": {
                category: _metric(
                    sum(row["expected_defect"] and row["defect_category"] == category and row["observed_defect"] is True for row in raw_cases),
                    sum(not row["expected_defect"] and row["defect_category"] == category and row["observed_defect"] is True for row in raw_cases),
                    sum(row["expected_defect"] and row["defect_category"] == category and row["observed_defect"] is False for row in raw_cases),
                ) if any(row["critic_identity_verified"] and row["defect_category"] == category
                         for row in raw_cases) else None
                for category in sorted({row["defect_category"] for row in raw_cases})
            },
            "ordinary_workflow_comparison": {
                "baseline_cases": total_cases,
                "critic_generation_cases": sum(bool(row["critic_generation_succeeded"]) for row in raw_cases),
                "critic_cases": sum(bool(row["critic_identity_verified"]) for row in raw_cases),
                "baseline_tokens": baseline_tokens,
                "critic_tokens": critic_tokens,
                "with_critic_tokens": with_critic_tokens,
                "net_tokens_saved": baseline_tokens - with_critic_tokens if with_critic_tokens is not None else None,
                "baseline_wall_seconds": round(baseline_seconds, 6),
                "critic_wall_seconds": round(critic_seconds, 6),
                "with_critic_wall_seconds": round(with_critic_seconds, 6),
                "paired_token_measurement": {
                    "measured_cases": len(paired_token_rows),
                    "total_cases": total_cases,
                    "baseline_tokens": paired_baseline_tokens,
                    "critic_tokens": paired_critic_tokens,
                    "with_critic_tokens": paired_baseline_tokens + paired_critic_tokens,
                    "net_tokens_saved": -paired_critic_tokens,
                },
            },
        },
        "raw_cases": raw_cases,
    }


def _repository_revision(guard: Any, root: str) -> str:
    return str(guard.repository_tools.git_snapshot(str(Path(root).resolve())).revision)


def run_live_critic_benchmark(
    *,
    root: str,
    model: str,
    cases: list[dict[str, Any]] | None = None,
    seed: int = 17,
) -> dict[str, Any]:
    """Run the production critic in an isolated Hub runtime and state directory."""
    if not model.strip():
        raise ValueError("critic model must be explicit")
    isolated_root = Path(tempfile.mkdtemp(prefix="vee-semantic-benchmark-"))
    state_dir = isolated_root / "state"
    config = deepcopy(load_config())
    config["server"]["state_dir"] = str(state_dir)
    config["models"]["semantic_critic_model"] = model
    config["prewarm"]["enabled"] = False
    config["resilience"]["watchdog_enabled"] = False
    config["background_gpu"]["enabled"] = False
    from unittest.mock import patch

    with patch("local_ai_hub.app_runtime.load_config", return_value=config):
        app = LocalAIApp()
    try:
        revision = _repository_revision(app.consistency_guard, root)
        result = run_critic_benchmark(
            service=app.services,
            root=root,
            cases=cases,
            revision=revision,
            seed=seed,
        )
        if _repository_revision(app.consistency_guard, root) != revision:
            raise RuntimeError("repository revision changed during evaluation")
    except BaseException:
        if app.close(timeout=20.0):
            shutil.rmtree(isolated_root)
        raise
    if not app.close(timeout=20.0):
        raise RuntimeError(f"isolated Hub runtime did not close cleanly; state retained at {isolated_root}")
    shutil.rmtree(isolated_root)
    return result


def write_benchmark(output: str | Path, *, root: str = ".", seed: int = 17) -> dict[str, Any]:
    """Run the benchmark and persist the complete JSON result artifact."""
    result = run_benchmark(root=root, seed=seed)
    Path(output).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(_REPOSITORY_ROOT))
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--output", help="write the JSON result artifact to this path")
    parser.add_argument("--critic-model", help="run the production semantic critic with this installed model")
    args = parser.parse_args()
    if args.critic_model:
        result = run_live_critic_benchmark(root=args.root, model=args.critic_model, seed=args.seed)
        if args.output:
            Path(args.output).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        else:
            print(json.dumps(result, indent=2, sort_keys=True))
    elif args.output:
        write_benchmark(args.output, root=args.root, seed=args.seed)
    else:
        print(json.dumps(run_benchmark(root=args.root, seed=args.seed), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
