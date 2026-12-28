"""Reviewed, opt-in behavioral bindings. Runtime results remain candidate-bound."""

import ast
from pathlib import Path
from typing import Any


# Each entry names a test that asserts the operation's domain result. The marker
# protects against stale selectors; it does not establish behavioral correctness.
REVIEWED = {
    "HTTP POST::/api/rerank": ("tests/test_http_route_operation_acceptance.py::test_http_rerank_reports_candidate_limit_without_dispatch", "/api/rerank", "Reports the candidate limit before reranker dispatch."),
    "HTTP POST::/api/patch/validate": ("tests/test_http_route_operation_acceptance.py::test_http_patch_validate_returns_successful_result_for_invalid_diff", "/api/patch/validate", "Returns the validation result for an invalid diff."),
    "MCP action local_ai_coord::task_claim": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_claim_checkpoint_and_stale_fence_rejection", "task_claim", "Claims a scoped task and returns the owner fence."),
    "MCP action local_ai_coord::task_checkpoint": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_claim_checkpoint_and_stale_fence_rejection", "task_checkpoint", "Persists the checkpoint and renews the fence."),
    "MCP action local_ai_coord::task_heartbeat": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_claim_checkpoint_and_stale_fence_rejection", "task_heartbeat", "Rejects a heartbeat with an expired fence without mutation."),
    "MCP action local_ai_coord::task_complete": ("tests/test_mcp_explicit_task_fencing.py::test_generic_memory_private_binding_claim_checkpoint_resume_and_complete", "task_complete", "Completes a bound task with a verification receipt."),
    "MCP action local_ai_coord::task_resume": ("tests/test_mcp_explicit_task_fencing.py::test_generic_memory_private_binding_claim_checkpoint_resume_and_complete", "task_resume", "Resumes a bound task and completes its audited checkpoint."),
    "MCP action local_ai_artifact::get": ("tests/test_mcp_evidence_slices.py::test_evidence_slices_use_one_verified_read", "get", "Returns verified slices from one evidence read."),
    "MCP action local_ai_artifact::slice": ("tests/test_mcp_evidence_slices.py::test_evidence_slices_use_one_verified_read", "slice", "Returns the requested verified text slice and rejects invalid offsets."),
    "MCP action local_ai_artifact::list": ("tests/test_mcp_evidence_slices.py::test_mcp_artifact_list_returns_stored_metadata", "list", "Lists stored artifact identities, kinds and sizes."),
    "MCP action local_ai_artifact::source": ("tests/test_mcp_evidence_recovery_projection.py::test_mcp_search_retains_recovery_and_reauthorizes_source", "source", "Reads matching source identity and rejects changed or unauthorized source."),
    "MCP action local_ai_repo::source": ("tests/test_mcp_repo_source_range.py::test_repo_source_minimal_preserves_identity_and_continuation", "local_ai_repo", "Returns bounded source text with file identity and continuation."),
    "HTTP GET::/api/agent-state/tasks": ("tests/test_agent_os_surface_behavior.py::test_task_listing_returns_scoped_persisted_task", "/api/agent-state/tasks", "Returns the scoped persisted task and goal."),
    "HTTP GET::/api/agent-state/memory": ("tests/test_agent_os_surface_behavior.py::test_memory_lookup_returns_only_requested_session", "/api/agent-state/memory", "Returns only the requested session's memory."),
    "HTTP POST::/api/coord/plan_task_edit": ("tests/test_agent_os_surface_behavior.py::test_plan_edit_persists_revision_and_board", "/api/coord/plan_task_edit", "Persists the edited task and advances the revision."),
    "HTTP GET::/api/hardware/gpu": ("tests/test_gpu_surface_behavior.py::test_gpu_telemetry_http", "/api/hardware/gpu", "Returns the observed GPU memory value."),
    "HTTP GET::/api/hardware/system": ("tests/test_gpu_surface_behavior.py::test_system_telemetry_http", "/api/hardware/system", "Returns the system memory value."),
    "HTTP POST::/api/gpu-reservation": ("tests/test_gpu_surface_behavior.py::test_gpu_reservation_http", "/api/gpu-reservation", "Returns the reservation generation and active state."),
    "MCP action local_ai_coord::gpu_reservation_status": ("tests/test_gpu_surface_behavior.py::test_gpu_reservation_mcp", "gpu_reservation_status", "Returns the reservation generation and active state."),
    "HTTP GET::/api/project/config": ("tests/test_http_settings_diagnostics_behavior.py::test_http_get_project_config_returns_effective_settings_and_revision", "/api/project/config", "Returns effective settings and revision."),
    "HTTP POST::/api/project/config": ("tests/test_http_settings_diagnostics_behavior.py::test_http_post_project_config_persists_and_rejects_stale_revision", "/api/project/config", "Persists settings and rejects stale revisions."),
    "HTTP GET::/api/code/diagnostics": ("tests/test_http_settings_diagnostics_behavior.py::test_http_get_code_diagnostics_reports_python_syntax_error", "/api/code/diagnostics", "Reports the Python syntax error and location."),
    "HTTP POST::/api/code/diagnostics": ("tests/test_http_settings_diagnostics_behavior.py::test_http_post_code_diagnostics_reports_clean_json_and_rejects_escape", "/api/code/diagnostics", "Reports clean JSON and rejects a path escape."),
    "HTTP GET::/api/config": ("tests/test_http_settings_diagnostics_behavior.py::test_http_get_config_returns_redacted_settings_provenance", "/api/config", "Returns provenance with secrets redacted."),
    "HTTP POST::/api/config/update": ("tests/test_http_settings_diagnostics_behavior.py::test_http_post_config_update_persists_and_rejects_stale_revision", "/api/config/update", "Persists settings and rejects stale revisions."),
    "MCP action local_ai_repo::preprocess": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_registers_real_project", "preprocess", "Registers the project in preprocessing storage."),
    "MCP action local_ai_repo::preprocess_status": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_status_reports_registered_root", "preprocess_status", "Reports the registered root."),
    "MCP action local_ai_repo::preprocess_pause": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_pause_persists_state", "preprocess_pause", "Persists the paused state."),
    "MCP action local_ai_repo::preprocess_resume": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_resume_clears_pause", "preprocess_resume", "Clears the paused state."),
    "MCP action local_ai_repo::preprocess_cancel": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_cancel_pauses_project", "preprocess_cancel", "Pauses the project on cancellation."),
    "MCP action local_ai_repo::preprocess_unregister": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_unregister_removes_project", "preprocess_unregister", "Removes the registered project."),
    "MCP action local_ai_repo::code_index": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_code_index_returns_real_symbol", "code_index", "Returns the indexed symbol and path."),
    "HTTP POST::/api/repo/code-index": ("tests/test_preprocess_behavioral_bindings.py::test_http_code_index_returns_real_symbol", "/api/repo/code-index", "Returns the indexed symbol and path."),
    "HTTP GET::/api/models": ("tests/test_model_benchmark_surface_behavior.py::test_http_models_lists_installed_identity_without_claiming_residency", "/api/models", "Reports installed identities without claiming residency."),
    "HTTP GET::/api/tags": ("tests/test_model_benchmark_surface_behavior.py::test_http_tags_and_ps_preserve_verified_inventory_and_placement", "/api/tags", "Reports verified installed model identity."),
    "HTTP GET::/api/ps": ("tests/test_model_benchmark_surface_behavior.py::test_http_tags_and_ps_preserve_verified_inventory_and_placement", "/api/ps", "Reports verified placement and rejects stale identity."),
    "HTTP GET::/api/models/manage": ("tests/test_model_benchmark_surface_behavior.py::test_http_model_management_enriches_exact_tags_and_rejects_missing_name", "/api/models/manage", "Enriches exact tags with residency."),
    "HTTP POST::/api/models/manage": ("tests/test_model_benchmark_surface_behavior.py::test_http_model_management_enriches_exact_tags_and_rejects_missing_name", "/api/models/manage", "Rejects missing model before dispatch."),
    "HTTP GET::/api/telemetry/timeline": ("tests/test_hub_064_home_activity_acceptance.py::test_http_activity_timeline_and_reports_include_recorded_operation", "/api/telemetry/timeline?event_type=system&search=hub064_fixture_action", "Returns the recorded system event and duration."),
    "HTTP GET::/api/metrics": ("tests/test_hub_064_home_activity_acceptance.py::test_http_activity_timeline_and_reports_include_recorded_operation", "/api/metrics?scope=process", "Reports recorded event counts."),
    "HTTP GET::/api/telemetry/report": ("tests/test_hub_064_home_activity_acceptance.py::test_http_activity_timeline_and_reports_include_recorded_operation", "/api/telemetry/report?scope=process", "Reports recorded events in the summary."),
}


if __package__:
    from .behavioral_bindings_registry import bindings_unchanged, load_reviewed
else:
    from behavioral_bindings_registry import bindings_unchanged, load_reviewed

REVIEWED = load_reviewed(REVIEWED)


def reviewed_source(root: Path, selector: str, marker: str) -> bool:
    """Require the exact maintained test and its operation marker and assertions."""
    path, separator, name = selector.partition("::")
    if not separator or not path.startswith("tests/") or not name.startswith("test_"):
        return False
    target = (root / path).resolve()
    if not target.is_relative_to((root / "tests").resolve()):
        return False
    try:
        tree = ast.parse(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, SyntaxError):
        return False
    functions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]
    if len(functions) != 1 or not marker:
        return False
    nodes = list(ast.walk(functions[0]))
    return any(isinstance(node, ast.Assert) for node in nodes) and any(
        isinstance(node, ast.Constant) and node.value == marker for node in nodes
    )


def _checkout_root() -> Path:
    return Path(__file__).resolve().parents[1]


def run_gate(root: Path, inventory_module: Any) -> dict[str, Any]:
    """Fingerprint before inventory collection and after all selected runtime tests."""
    root = root.resolve()
    if root != _checkout_root():
        return {"success": False, "scope": "reviewed_operation_behavior",
                "error": "behavioral gate root must match the loaded checkout"}
    if not bindings_unchanged():
        return {"success": False, "scope": "reviewed_operation_behavior",
                "error": "loaded behavioral bindings changed"}
    before = inventory_module._behavioral_candidate_identity(root)
    inventory = inventory_module.collect_inventory(root)
    rows = inventory_module.coverage_rows(inventory_module._findings(inventory))
    uncovered, excluded, eligible = [], [], []
    for row in rows:
        surface = row["surface"]
        if not (surface in {"HTTP GET", "HTTP POST", "HTTP OPTIONS", "MCP tool", "MCP detail local_ai_status"} or surface.startswith("MCP action ")):
            continue
        key = f"{surface}::{row['name']}"
        if row.get("evidence_status") != "confirmed":
            excluded.append({"operation": key, "reason": row.get("evidence_status") or "unknown"})
            continue
        binding = REVIEWED.get(key)
        if binding:
            selector, marker, claim = binding
            linked = reviewed_source(root, selector, marker)
        else:
            original = inventory_module.BEHAVIORAL_BINDINGS.get(key)
            if not original:
                uncovered.append({"operation": key, "reason": "no reviewed behavioral binding"})
                continue
            selector, claim = original
            linked = selector in row.get("test_ids", []) and row.get("behavioral_disposition") == "asserted behavior test linked"
        if not linked or not claim:
            uncovered.append({"operation": key, "reason": "reviewed selector lacks current static linkage"})
            continue
        eligible.append((key, selector, claim))
    if __package__:
        from .behavioral_selector_runner import run_behavioral_selectors
    else:
        from behavioral_selector_runner import run_behavioral_selectors

    outcomes = run_behavioral_selectors(root, (selector for _, selector, _ in eligible))
    after = inventory_module._behavioral_candidate_identity(root)
    unchanged = before == after and bindings_unchanged()
    passed = []
    for key, selector, claim in eligible:
        outcome = outcomes[selector] if unchanged else "candidate_changed"
        if outcome == "passed":
            passed.append({"operation": key, "selector": selector, "claim": claim})
        else:
            uncovered.append({"operation": key, "reason": outcome, "selector": selector})
    return {"success": unchanged and bool(passed) and not uncovered and not inventory.get("drift"),
            "scope": "reviewed_operation_behavior", "candidate": before,
            "candidate_after": after, "candidate_unchanged": unchanged,
            "passed": passed, "uncovered": uncovered, "excluded": excluded,
            "diagnostic_selector_outcomes": outcomes if not unchanged else {},
            "drift": inventory.get("drift", [])}
