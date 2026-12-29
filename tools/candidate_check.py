"""Run named focused checks against an unchanged Git-visible candidate.

Results are local observations. They do not establish hosted CI or installation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

if __package__:
    from .release_check import ROOT, candidate_identity, normalize_scope_paths
else:
    from release_check import ROOT, candidate_identity, normalize_scope_paths


CHECKS = {
    "concurrent_mutation_contracts": (
        "tests/test_plan_concurrent_edit_regression.py",
        "tests/test_settings_concurrent_http_acceptance.py",
    ),
    "telemetry_reopen": (
        "tests/unit/test_mcp_retry_telemetry_reopen.py",
        "tests/test_telemetry_writer_recovery.py",
        "tests/unit/test_telemetry_recovery_reopen.py",
    ),
    "task_checkpoint_reopen": (
        "tests/test_receipt_timestamp_ambiguity_regression.py",
        "tests/test_task_checkpoint_reopen_regression.py",
    ),
    "gpu_freshness_and_sharing": (
        "tests/unit/test_gpu_capacity_budget_freshness.py",
        "tests/unit/test_gpu_sharing_sample_expiry.py",
    ),
    "laya_annotation_contracts": (
        "tests/test_desktop_laya_annotation.py",
        "tests/test_laya_operator_annotation_auth.py",
        "tests/test_laya_decision_input_mutability_regression.py",
    ),
    "desktop_release_staging": (
        "tests/test_desktop_release_stage_atomic.py",
    ),
    "model_lifecycle": (
        "tests/test_desktop_model_lifecycle_outcomes.py",
        "tests/test_retired_model_http_route.py",
        "tests/test_client_model_delivery.py",
    ),
    "home_activity_freshness": (
        "tests/unit/test_home_activity_freshness.py",
    ),
    "rag_source_recovery": (
        "tests/unit/test_rag_fts_status.py",
        "tests/unit/test_rag_disabled_embedding_route.py",
        "tests/test_managed_structural_search.py",
        "tests/test_rag_lexical_lifecycle.py",
        "tests/test_rag_http_source_freshness.py",
        "tests/test_rag_idle_chunk_recovery.py",
        "tests/test_rag_maintenance_publish_rollback.py",
        "tests/test_rag_preempted_delete.py",
        "tests/unit/test_watcher_rag_retry_lifecycle.py",
    ),
    "mcp_project_and_rag_wire": (
        "tests/test_mcp_all_projects_http_paging.py",
        "tests/test_mcp_rag_result_projection.py",
    ),
    "project_read_pagination": (
        "tests/test_project_missing_pagination.py",
        "tests/unit/test_reference_http_pagination.py",
    ),
    "evidence_and_source_bounds": (
        "tests/unit/test_evidence_merge.py",
        "tests/unit/test_source_outline.py",
        "tests/test_audit_acceptance_truth.py",
        "tests/test_mcp_search_budget_provenance.py",
    ),
    "search_provenance": (
        "tests/test_search_pagination_budget_acceptance.py",
        "tests/test_search_snapshot.py",
        "tests/test_search_count_projection.py", "tests/test_search_response_provenance.py",
        "tests/unit/test_search_pagination_contract_edges.py",
    ),
    "project_configuration": (
        "tests/test_settings_agent_sync_http_acceptance.py",
        "tests/test_settings_persistence_http_acceptance.py",
        "tests/test_settings_refresh_recovery_http_acceptance.py",
        "tests/test_project_config_sync_failure.py",
        "tests/test_project_verification_rules.py",

        "tests/test_project_policy_restart.py",

        "tests/test_project_workspace_initialization.py",

        "tests/test_project_config_write.py", "tests/test_config_runtime_override_toml.py",
        "tests/test_project_config_inventory_refresh.py",
        "tests/test_config_numeric_limits.py",
    ),
    "release_contracts": (
        "tests/test_package_artifact_parity.py",
        "tests/test_config_recovery_cli.py",
        "tests/test_release_assets_ancestor_escape_acceptance.py",
        "tests/test_prepare_release.py",
        "tests/test_release_asset_set.py",
        "tests/test_install_update_surface_behavior.py",
        "tests/test_auto_update.py",

        "tests/test_release_hygiene_diagnostics.py", "tests/test_release_toolchain.py",
        "tests/test_release_setup_copy.py",
        "tests/test_release_setup_copy_failure_rollback.py",
        "tests/test_install_bootstrap.py",
        "tests/test_release_assets_root_policy.py",
        "tests/test_service_cooperative_shutdown.py", "tests/unit/test_update_transaction.py",
        "tests/test_release_candidate_status.py",
        "tests/test_audit_critical_coverage_contract.py",
    ),
    "reachability": (
        "tests/unit/test_reachability_analysis.py",
        "tests/unit/test_reachability_traversal.py",
    ),
    "git_change_evidence": (
        "tests/test_change_commit_execution.py",
        "tests/test_split_changes_status_drift.py",
        "tests/test_git_change_benchmark.py::test_historical_corpus_pins_deleted_evidence_to_base",
        "tests/test_git_change_benchmark.py::test_corpus_evaluation_rejects_result_drift",
        "tests/test_git_change_benchmark.py::test_checked_in_corpus_has_synthetic_and_historical_adjudicated_cases",
        "tests/test_git_change_intelligence.py::test_paired_benchmark_keeps_quality_regression_visible",
        "tests/test_git_change_intelligence.py::test_paired_benchmark_refuses_estimated_or_inconsistent_usage",
    ),
    "release_candidate_identity": (
        "tests/test_candidate_check.py",

        "tests/test_release_candidate_identity.py",
    ),
    "business_evidence": (
        "tests/unit/test_business_writer_failure_codes.py",
        "tests/unit/test_evaluate_business_evidence.py",
        "tests/test_source_business_guards.py",
        "tests/test_business_source_quality_matrix.py",
        "tests/unit/test_business_candidate_coverage.py::test_publication_deduplicates_processes_only_at_same_source_location",
        "tests/unit/test_business_candidate_coverage.py::test_rule_candidates_preserve_identical_guards_at_distinct_lines",
        "tests/test_source_business_sequences.py::test_python_sequence_dedup_preserves_distinct_transition_in_same_file",
        "tests/test_business_logic_query_projection.py",
    ),
    "deterministic_preprocessing": (
        "tests/unit/test_preprocess_hash_replacement.py",
        "tests/unit/test_hot_query_source_verification.py",
        "tests/unit/test_project_hash_safe_open.py",

        "tests/unit/test_deterministic_fact_blob_retention.py",
        "tests/unit/test_deterministic_file_card_batch.py",
        "tests/test_snapshot_memory_budget.py", "tests/unit/test_code_index_parse_blobs.py",
        "tests/test_preprocess_watcher_recovery.py",
        "tests/test_preprocess_watchdog_daemon.py",
        "tests/test_preprocess_inventory_cache_identity.py",
        "tests/unit/test_preprocess_unknown_recovery.py",
    ),
    "basalt_identity": (
        "tests/unit/test_basalt_change_identity.py",
        "tests/unit/test_basalt_identity.py",
        "tests/unit/test_basalt_switch_identity.py",
    ),
    "ollama_native_identity": (
        "tests/test_process_utils_startup_cleanup_regression.py",
        "tests/test_windows_model_digest.py",
        "tests/test_auxiliary_startup_cleanup.py",

        "tests/test_ollama_execution_identity.py",
        "tests/unit/test_prewarm_retired_model.py",
        "tests/unit/test_retired_model_pull.py",
        "tests/unit/test_http_ollama_compat.py",
        "tests/unit/test_ollama_transport_deadline.py",
        "tests/test_proxy_execution_admission.py",
        "tests/acceptance/test_ollama_business_loopback.py::test_ollama_metadata_and_chat_cross_http_boundary",
    ),
    "project_transport_lifecycle": (
        "tests/acceptance/test_http_project_unregister_restart.py",
        "tests/acceptance/test_http_project_lifecycle_restart.py",
        "tests/test_project_lifecycle_journey.py",

        "tests/test_project_restart_journey.py",
        "tests/test_project_rag_workflow_acceptance.py",
        "tests/test_preprocess_page_scope_privacy.py",
        "tests/test_mcp_project_page_summaries.py::test_http_mcp_budgeted_pages_over_loopback",
        "tests/test_desktop_mcp_projects_parity.py",
        "tests/test_preprocess_unregister_fence.py::test_step_recovery_cannot_clear_a_new_checkpoint",
        "tests/test_preprocessor_and_deterministic.py::test_successful_preprocess_step_clears_stale_error_state",
        "tests/acceptance/test_preprocess_cross_surface_lifecycle.py",
    ),
    "all_projects_wire": (
        "tests/test_registered_catalog_wire.py",
        "tests/test_registered_operations_wire.py",
        "tests/test_registered_operation_real_store.py",
        "tests/unit/test_registered_plan_catalog.py",
        "tests/unit/test_plan_catalog_continuation.py",
        "tests/test_registered_catalog_http_mcp.py",
    ),
    "projection_watch": (
        "tests/test_iocp_file_watcher.py",
        "tests/test_cold_task_reads.py::test_projection_watch_does_not_cache_before_first_arm",
        "tests/test_cold_task_reads.py::test_projection_watch_caches_warm_inventory_and_invalidates_direct_edit",
        "tests/test_cold_task_reads.py::test_projection_watch_rescans_if_direct_edit_arrives_during_generation_scan",
        "tests/test_cold_task_reads.py::test_scoped_task_pages_reuse_warm_projection_generation",
    ),
    "business_record_pages": ("tests/test_business_logic_record_pages.py", "tests/test_business_page_dependencies.py"),
    "checkpoint_and_lifecycle": (
        "tests/test_http_checkpoint_cas.py",
        "tests/test_mcp_checkpoint_replay.py",
        "tests/test_mcp_task_idempotent_retry_http_acceptance.py",
        "tests/test_agent_task_query.py::test_opencode_cached_fence_expiry",
        "tests/test_agent_task_query.py::test_opencode_mcp_reclaims_expired_cached_attempt_fence",
        "tests/test_rag_golden_lifecycle.py",
        # Each selector must pass at least one test. Junctions require Windows.
        *(("tests/test_project_junction_status.py",) if os.name == "nt" else ()),
    ),
    "registered_lifecycle": (
        "tests/unit/test_lost_watch_content_recheck_generation.py",
        "tests/unit/test_preprocess_metadata_alias_status.py",
        "tests/test_preprocess_shutdown_checkpoint.py",
        "tests/unit/test_preprocess_rag_pending.py",

        "tests/test_rag_atomic_rescan.py",
        "tests/test_rag_index_recovery_injections.py",
        "tests/test_rag_work_operation_acceptance.py",
        "tests/unit/test_rag_integrity_safe_open.py",
"tests/test_preprocess_rag_lexical_integration.py",
                             "tests/test_preprocess_registered_lifecycle.py",
                             "tests/test_preprocess_deleted_source_lifecycle.py",
                             "tests/test_preprocess_retry_projection.py",
                             "tests/test_preprocess_slot_checkout_hint.py",
                             "tests/unit/test_preprocess_checkout_slots.py",
                             "tests/test_preprocess_watch_admission.py",
                             "tests/test_pipeline_vector_probe.py",
                             "tests/unit/test_preprocess_lifecycle_isolated.py::test_watch_events_during_admission_pause_are_reconciled"),
    "business_flow_review": ("tests/test_business_logic_acceptance.py", "tests/test_business_logic_query_projection.py"),
    "preprocess_code_index_recovery": (
        "tests/test_preprocess_code_index_memory_retry.py",
    ),
    "registered_wire": ("tests/test_registered_catalog_wire.py", "tests/test_registered_operations_wire.py",
                        "tests/test_registered_inventory_budget.py"),
    "business_links": (
        "tests/test_business_logic_python_graph.py", "tests/test_business_logic_sql_graph.py",
        "tests/test_business_logic_js_graph.py", "tests/test_business_logic_csharp_graph.py",
        "tests/test_business_logic_rust_graph.py", "tests/test_module_link_cache.py",
        "tests/test_business_logic_go_graph.py",
        "tests/test_business_logic_export.py", "tests/test_t10_treesitter_parser_thread_safety.py",
        "tests/unit/test_treesitter_native_parser.py",
    ),
    "wire_and_evidence_regressions": (
        "tests/test_mcp_docset_receipt.py",
        "tests/test_mcp_evidence_slices.py",
        "tests/test_mcp_http_transport_guard.py",
        "tests/test_mcp_repo_source_range.py",
        "tests/test_http_phase_telemetry.py",
        "tests/test_coord_http_roundtrip.py",

        "tests/test_http_status_trace_wire.py",

        "tests/test_http_json_depth.py",

        "tests/test_http_trace_references.py",
        "tests/unit/test_telemetry_debug_trace_link.py",
        "tests/test_evidence_projection_ranges.py",
        "tests/test_mcp_evidence_minimal_projection.py",
        "tests/test_task_root_pagination_scale.py",
        "tests/test_structural_search_php_contract.py",
        "tests/test_mcp_stdio_schema_acceptance.py",
        "tests/test_hubctl_task_receipts.py",
    ),
    "project_status": (
        "tests/test_preprocess_status_scaling.py",
        "tests/unit/test_live_preprocess_scope.py::test_light_live_http_preserves_passive_project_inventory",
        "tests/unit/test_structural_rag_status_batch.py",
        "tests/test_managed_structural_embedding_route.py::test_passive_metadata_never_creates_owner_or_waits_for_route_lock",
        "tests/unit/test_rag_repository_binding_no_tenancy.py::test_passive_metadata_requires_existing_exact_binding_without_mutation",
    ),
    "recovery_journal": (
        "tests/test_recovery_journal_contract.py", "tests/unit/test_recovery_journal_write_behind.py",
        "tests/test_project_task_recovery_replay.py",
        "tests/unit/test_single_owner_request_journal.py", "tests/test_t19_recovery_journal_schema.py",
        "tests/unit/test_response_protocol_edge_cases.py", "tests/test_response_budget_failure_identity.py",
        "tests/test_mcp_response_budget.py",
    ),
    "package_native": (
        "tests/test_native_kernels.py", "tests/test_packaging_assets.py", "tests/test_t19_packaging_contract.py",
    ),
    "transport_reranker": (
        "tests/test_embedding_gpu_gate.py",
        "tests/test_gpu_capacity_status.py",
        "tests/test_vram_balancer.py",
        "tests/test_rag_hybrid.py",
        "tests/test_rag_quality_contract.py",
        "tests/test_rag_scoped_fts_map.py",
        "tests/test_rag_search_deadlines.py",
        "tests/test_rag_search_execution_receipts.py",
        "tests/test_t12_scheduler_scenarios.py",

        "tests/test_rag_reranker_scores.py", "tests/test_rag_fallback_execution_evidence.py",

        "tests/test_owned_cleanup_heartbeat.py",
        "tests/test_rag_reranker_uncertainty.py",
        "tests/test_reranker_idle_reclaim.py",

        "tests/test_client_transport.py",
        "tests/test_native_fallback_loopback.py",
        "tests/unit/test_fast_reranker_output_integrity.py",
        "tests/test_async_jobs.py", "tests/test_rag_route_reauthorization.py",
    ),
    "agent_reads": (
        "tests/unit/test_source_outline.py",

        "tests/test_exact_search_performance_probe.py",
        "tests/unit/test_exact_search_count_contract.py",
        "tests/test_cold_task_reads.py", "tests/test_review_claim_grounding.py",
        "tests/test_semantic_quality.py", "tests/unit/test_semantic_quality_and_services_edge_cases.py",
        "tests/test_auxiliary_action_policy.py",
    ),
    "qualification": (
        "tests/test_task_qualification_producer_routing.py",
        "tests/test_benchmark_embedding_metrics.py",
        "tests/test_benchmark_failure_receipt.py",
        "tests/test_benchmark_suite.py",
        "tests/test_magnitude_provider.py",

        "tests/test_prepared_benchmark_runtime.py",
        "tests/test_task_qualification.py",
        "tests/test_qualification_harness_integration.py",
        "tests/test_magnitude_qualification_deadlines.py",
        "tests/test_magnitude_benchmark_scheduler.py",
        "tests/test_magnitude_benchmark_owned_identity.py",
        "tests/test_magnitude_benchmark_payload.py",
        "tests/test_magnitude_benchmark_preverification.py",
        "tests/test_models_resident_benchmark_behavior.py",
        "tests/test_resident_vision_contract.py",
        "tests/test_resident_vision_prepare.py",
        "tests/test_http_route_operation_acceptance.py",
        "tests/unit/test_feature_manifest_not_dispatch_gate.py::test_missing_green_evaluation_manifest_does_not_disable_configured_model_routes",
        "tests/unit/test_feature_status_evidence.py::test_missing_task_qualification_does_not_disable_configured_model_actions",
        "tests/unit/test_mcp_status_adapter_capabilities.py::test_advisory_status_omits_qualification_fields_when_no_quality_gate",
    ),
    "status_and_qualification": (
        "tests/test_task_qualification_restart_selection.py",
        "tests/unit/test_brief_status_authority.py",
        "tests/unit/test_preprocess_qualification_comparison.py",
        "tests/test_task_qualification.py::test_persist_insufficient_evidence_keeps_registry_unchanged",
        "tests/test_task_qualification.py::test_persist_short_verified_failure_still_revokes_route",
    ),
    "qualification_advisory": (
        "tests/unit/test_feature_manifest_not_dispatch_gate.py::test_missing_green_evaluation_manifest_does_not_disable_configured_model_routes",
        "tests/unit/test_feature_status_evidence.py::test_missing_task_qualification_does_not_disable_configured_model_actions",
        "tests/unit/test_mcp_status_adapter_capabilities.py::test_advisory_status_omits_qualification_fields_when_no_quality_gate",
        "tests/test_features.py::test_capability_status_reports_profile_ceiling_and_non_quality_gates",
    ),
    "laya": (
        "tests/test_laya_split_publication.py",
        "tests/test_laya_decisions.py::test_direct_decision_input_construction_uses_validation_and_redaction",
        "tests/test_laya_decisions.py::test_direct_decision_input_construction_rejects_untyped_state",
        "tests/test_laya_label_event_binding.py",
        "tests/test_laya_snapshot_all_split_integrity.py",
        "tests/test_laya_evaluation_policy.py",
    ),
    "execution_budget": (
        "tests/test_nested_execution_admission_budget.py",
        "tests/test_nested_request_budget_limits.py",
        "tests/unit/test_scheduler_capacity_restart_fence.py",
        "tests/test_scheduler_unknown_gpu_reaps_expired_external_reservation.py",
        "tests/test_generation_subsecond_deadline.py",
        "tests/test_client_error_receipts.py",
        "tests/test_client_offline_native_read.py",

        "tests/test_cli_mode_validation.py",
        "tests/test_scheduler_worker_cancellation.py",
        "tests/unit/test_scheduler_cpu_capacity.py",
        "tests/test_agent_task_budget_increase.py",
"tests/test_request_budget.py", "tests/test_generation_execution_policy.py",
                         "tests/test_review_claim_grounding.py"),
    "status_staleness": (
        "tests/test_status_snapshot_quality.py::test_expired_status_cache_returns_stale_snapshot_while_refresh_runs",
    ),
    "diagnostics": (
        "tests/unit/test_sqlite_contention_recovery.py",
        "tests/test_browser_bridge_capture_failure_privacy.py",
        "tests/unit/test_diagnostic_config_redaction_segments.py",
        "tests/unit/test_diagnostic_state_export_fence.py",
        "tests/unit/test_telemetry_writer_accounting.py",

        "tests/test_home_overview_http_journey.py",
        "tests/unit/test_telemetry_reset_failure.py",
        "tests/unit/test_telemetry_reset_serialization.py",
"tests/test_diagnostics_http_roundtrip.py", "tests/test_desktop_diagnostics_roundtrip.py",
                    "tests/test_desktop_archive_receipts.py", "tests/unit/test_diagnostics_import.py",
                    "tests/test_diagnostics_real_http_export.py", "tests/unit/test_telemetry_minimal_reset.py",
        "tests/test_agent_diagnostic_surface.py",
    ),
    "migration": ("tests/test_state_migration_registry.py", "tests/test_state_migration_composition.py"),
    "execution": (
        "tests/test_agentos_behavioral_bindings.py",
        "tests/test_agent_events_fresh_init.py",
        "tests/test_agent_verification.py",
        "tests/test_verification_rules.py",
        "tests/test_async_lifecycle_availability.py",
        "tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_session_briefing_forwards_scope_and_selection",

        "tests/test_git_first_verified_execution.py", "tests/unit/test_verified_execution.py",
        "tests/test_verified_execution_handoff.py", "tests/unit/test_verified_execution_host_stop.py",
        "tests/test_git_change_intelligence.py",
        "tests/test_change_snapshot_sessions.py::test_snapshot_rejects_edit_after_its_patch_was_revalidated",
        "tests/test_change_snapshot_sessions.py::test_finalized_page_counts_paths_once",
    ),
    "inventory_and_probes": (
        "tests/test_preprocess_inventory_completeness.py",
        "tests/test_preprocess_incremental_subtrees.py",
        "tests/unit/test_preprocess_incremental_policy.py",
        "tests/test_preprocess_watchdog.py",
        "tests/test_pipeline_performance_probe.py",
    ),
    "knowledge": (
        "tests/test_repo_knowledge_answer.py", "tests/test_repo_knowledge_business_generation.py",
        "tests/test_source_business_sql.py", "tests/test_source_business_guards.py",
        "tests/test_source_business_sequences.py", "tests/test_source_business_documents.py",
        "tests/test_business_source_quality_matrix.py",
        "tests/test_business_logic_acceptance.py", "tests/test_repo_knowledge_discovery.py",
        "tests/test_business_logic_export.py", "tests/test_desktop_business_logic_export.py",
        "tests/test_business_logic_sql_graph.py",
        "tests/test_business_logic_query_projection.py", "tests/test_business_logic_record_pages.py",
        "tests/test_preprocessing_enrichment.py",
    ),
}

MAX_CHANGED_PATHS = 20
MAX_RECEIPT_BYTES = 65536
MAX_DIAGNOSTIC_CHECKS = 8
MAX_DIAGNOSTIC_TAIL_BYTES = 65536


def _identity_error(exc: Exception, root: Path) -> dict[str, str]:
    result = {"type": type(exc).__name__}
    known_reasons = {
        "candidate file changed before hashing", "candidate file changed during hashing",
        "candidate Git state changed during fingerprinting", "candidate root must be the Git checkout root",
        "candidate path escapes checkout", "candidate contains an unsupported file type",
        "candidate directory link changed during hashing",
    }
    if isinstance(exc, ValueError) and str(exc) in known_reasons:
        result["reason"] = str(exc)
    if isinstance(exc, ValueError) and str(exc).startswith("candidate file link is unsupported: "):
        result["reason"] = "candidate file link is unsupported"
    if isinstance(exc, OSError) and isinstance(exc.filename, str):
        path = Path(exc.filename)
        if path.is_absolute():
            try:
                path = path.relative_to(root)
            except ValueError:
                return result
        if ".." not in path.parts and len(path.as_posix()) <= 240 and not any(ord(c) < 32 for c in path.as_posix()):
            result["path"] = path.as_posix()
    return result


def _changed_paths(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    before_files = before.get("file_fingerprints", {})
    after_files = after.get("file_fingerprints", {})
    before_index = before.get("index_entries", {})
    after_index = after.get("index_entries", {})
    names = {
        name for name in set(before_files) | set(after_files)
        if before_files.get(name) != after_files.get(name)
    }
    names.update(
        name for name in set(before_index) | set(after_index)
        if before_index.get(name) != after_index.get(name)
    )
    return sorted(names)


def _failure_locations(tail: bytes, paths: tuple[str, ...]) -> list[str]:
    """Keep only selected pytest paths and identifiers, never parameters or messages."""
    locations: list[str] = []
    for line in tail.decode("utf-8", errors="replace").splitlines():
        if not line.startswith(("FAILED ", "ERROR ")):
            continue
        location = line.partition(" ")[2].partition("[")[0].partition(" ")[0].replace("\\", "/")
        path, *names = location.split("::")
        if path not in {selected.split("::", 1)[0] for selected in paths} or any(not re.fullmatch(r"[A-Za-z_]\w{0,127}", name) for name in names):
            continue
        if len(location) <= 320 and location not in locations:
            locations.append(location)
            if len(locations) == 20:
                break
    return locations


def _test_counts(report: Path) -> dict[str, int] | None:
    """Count actual pytest outcomes. Missing or malformed reports cannot prove a pass."""
    try:
        if report.stat().st_size > 64 * 1024 * 1024:
            return None
        tree = ET.parse(report)
        if tree.getroot().tag not in {"testsuite", "testsuites"}:
            return None
        counts = {"passed": 0, "skipped": 0, "failed": 0, "errors": 0}
        for case in tree.iter("testcase"):
            outcome = ("errors" if case.find("error") is not None else
                       "failed" if case.find("failure") is not None else
                       "skipped" if case.find("skipped") is not None else "passed")
            counts[outcome] += 1
        return counts
    except (OSError, ET.ParseError, ValueError):
        return None


def _selector_coverage(report: Path, selectors: tuple[str, ...]) -> bool:
    """Require unambiguous executed evidence for every requested selector."""
    try:
        if report.stat().st_size > 64 * 1024 * 1024:
            return False
        tree = ET.parse(report)
        if tree.getroot().tag not in {"testsuite", "testsuites"}:
            return False
        matched = dict.fromkeys(selectors, 0)
        seen: set[tuple[str, str]] = set()
        for case in tree.iter("testcase"):
            classname, name = case.get("classname", ""), case.get("name", "")
            if (classname, name) in seen:
                return False
            seen.add((classname, name))
            matches = []
            for selector in selectors:
                path, *nodes = selector.split("::")
                module = Path(path).with_suffix("").as_posix().replace("/", ".")
                expected_class = ".".join([module, *nodes[:-1]]) if nodes else module
                if nodes:
                    matches_node = (classname == expected_class
                                    and (name == nodes[-1] or name.startswith(nodes[-1] + "[")))
                else:
                    matches_node = classname == module or classname.startswith(module + ".")
                if matches_node:
                    matches.append(selector)
            if len(matches) != 1 or not name:
                return False
            if all(case.find(tag) is None for tag in ("skipped", "failure", "error")):
                matched[matches[0]] += 1
        return bool(matched) and all(count > 0 for count in matched.values())
    except (OSError, ET.ParseError, ValueError):
        return False


def _scope_for_checks(names: list[str], paths: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Bind the runner and selected tests automatically. Callers must name other dependencies."""
    extra = normalize_scope_paths(paths)
    if not names or len(set(names)) != len(names) or any(name not in CHECKS for name in names):
        raise ValueError("Select distinct known checks")
    required = {"tools/candidate_check.py", "tools/release_check.py", "tools/checkout_source.py",
                "tools/__init__.py", "tests/conftest.py", "pyproject.toml", *extra}
    required.update(selector.split("::", 1)[0] for name in names for selector in CHECKS[name])
    return normalize_scope_paths(tuple(sorted(required)))


def run_candidate_checks(root: Path, names: list[str], scope_paths: list[str] | None = None,
                         failure_diagnostics: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if not names or len(set(names)) != len(names) or any(name not in CHECKS for name in names):
        raise ValueError("Select distinct known checks")
    root = root.resolve()
    scope = _scope_for_checks(names, scope_paths) if scope_paths is not None else None
    identity_options = {"scope_paths": scope} if scope else {}
    before = candidate_identity(root, include_file_fingerprints=True, **identity_options)
    results = []
    for name in names:
        # Pin the checkout package before collection. Desktop imports may later
        # prepend the managed service installation to sys.path.
        bootstrap = (
            "from pathlib import Path; "
            "from tools.checkout_source import bind_checkout_source; "
            "bind_checkout_source(Path.cwd()); "
            "import local_ai_hub; import pytest; "
            "raise SystemExit(pytest.main())"
        )
        command = [sys.executable, "-c", bootstrap, "-q", "-n", "0", "-o", "addopts=",
                   "--import-mode=importlib", *CHECKS[name]]
        started = time.monotonic()
        with tempfile.TemporaryFile() as output, tempfile.TemporaryDirectory() as report_dir:
            report = Path(report_dir) / "pytest.xml"
            command.append(f"--junitxml={report}")
            try:
                environment = os.environ.copy()
                environment.pop("PYTEST_ADDOPTS", None)
                process = subprocess.run(command, cwd=root, env=environment, stdout=output, stderr=subprocess.STDOUT, timeout=600)
                code, status = process.returncode, "passed" if process.returncode == 0 else "failed"
            except subprocess.TimeoutExpired:
                code, status = None, "timed_out"
            except OSError:
                code, status = None, "launch_failed"
            counts = _test_counts(report)
            if status == "passed":
                if counts is None:
                    status = "report_unavailable"
                elif counts["failed"] or counts["errors"]:
                    status = "failed"
                elif not counts["passed"]:
                    status = "no_tests_executed"
                elif not _selector_coverage(report, CHECKS[name]):
                    status = "incomplete_selector_coverage"
            output.seek(0)
            digest = hashlib.sha256()
            while chunk := output.read(65536):
                digest.update(chunk)
            size = output.tell()
            locations = []
            if status == "failed":
                output.seek(max(0, size - 65536))
                tail = output.read(MAX_DIAGNOSTIC_TAIL_BYTES)
                locations = _failure_locations(tail, CHECKS[name])
                if failure_diagnostics is not None and len(failure_diagnostics) < MAX_DIAGNOSTIC_CHECKS:
                    failure_diagnostics.append({"check": name, "output_sha256": digest.hexdigest(),
                                                "tail_truncated": size > len(tail),
                                                "output_tail": tail.decode("utf-8", errors="replace")})
        results.append({"check": name, "status": status, "exit_code": code,
                        "test_counts": counts,
                        **({"failure_locations": locations} if locations else {}),
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "output_sha256": digest.hexdigest(), "output_bytes": size})
    identity_error = None
    try:
        after = candidate_identity(root, include_file_fingerprints=True, **identity_options)
        unchanged = after == before
        changed_paths = _changed_paths(before, after) if not unchanged else []
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        after = None
        unchanged = False
        changed_paths = None
        identity_error = _identity_error(exc, root)
    candidate = {key: value for key, value in before.items() if key not in {"file_fingerprints", "index_entries"}}
    candidate_after = None
    if after is not None:
        candidate_after = {key: value for key, value in after.items() if key not in {"file_fingerprints", "index_entries"}}
    return {"success": unchanged and all(item["status"] == "passed" for item in results),
            "candidate": {**candidate, "unchanged": unchanged,
                          "scope": "explicit-git-visible-files" if scope else "git-index-and-physical-visible-content",
                          **({"scope_paths": list(scope)} if scope else {})},
            "candidate_after": candidate_after,
            **({"candidate_after_error": identity_error} if identity_error else {}),
            "changed_path_count": len(changed_paths) if changed_paths is not None else None,
            "changed_paths": changed_paths[:MAX_CHANGED_PATHS] if changed_paths is not None else None,
            "changed_paths_truncated": bool(changed_paths and len(changed_paths) > MAX_CHANGED_PATHS),
            "evidence_scope": "scoped_local_focused_checks" if scope else "local_focused_checks", "checks": results}


def _receipt_destination(path: Path, root: Path) -> Path:
    destination = path.expanduser()
    if not destination.is_absolute():
        raise ValueError("Receipt path must be absolute")
    if destination.name in {"", ".", ".."} or destination.is_symlink():
        raise ValueError("Receipt must be a regular file path")
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.is_relative_to(root.resolve()) or not destination.parent.is_dir():
        raise ValueError("Receipt must be outside the checkout")
    return destination


def write_failure_diagnostics(path: Path, root: Path, failures: list[dict[str, Any]]) -> None:
    """Create an opt-in local file. Raw test output may contain sensitive data."""
    destination = _receipt_destination(path, root)
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump({"failures": failures[:MAX_DIAGNOSTIC_CHECKS]}, stream, ensure_ascii=True)


def write_candidate_receipt(path: Path, root: Path, result: dict[str, Any]) -> None:
    """Publish a local receipt only for a successful, unchanged candidate."""
    destination = _receipt_destination(path, root)
    if result.get("success") is not True:
        raise ValueError("Cannot issue a receipt for a failed check")
    schema = 3 if result.get("candidate", {}).get("scope") == "explicit-git-visible-files" else 2
    receipt = {"schema_version": schema, "result": result}
    if schema == 3:
        validate_scoped_candidate_receipt(receipt)
    else:
        validate_candidate_receipt(receipt)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(receipt, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def validate_candidate_receipt(receipt: Any) -> dict[str, Any]:
    if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 2:
        raise ValueError("Unsupported candidate receipt")
    result = receipt.get("result")
    if not isinstance(result, dict) or result.get("success") is not True:
        raise ValueError("Receipt does not contain a successful check")
    candidate, after, checks = result.get("candidate"), result.get("candidate_after"), result.get("checks")
    if (not isinstance(candidate, dict) or candidate.get("unchanged") is not True
            or candidate.get("scope") != "git-index-and-physical-visible-content"
            or not isinstance(after, dict) or set(after) != {"head", "sha256"}
            or candidate.get("head") != after.get("head") or candidate.get("sha256") != after.get("sha256")
            or not isinstance(after.get("head"), str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", after["head"])
            or not isinstance(after.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", after["sha256"])
            or type(result.get("changed_path_count")) is not int or result["changed_path_count"] != 0
            or result.get("changed_paths") != [] or result.get("changed_paths_truncated") is not False
            or result.get("evidence_scope") != "local_focused_checks"
            or not isinstance(checks, list) or not checks or len(checks) > len(CHECKS)):
        raise ValueError("Invalid candidate receipt")
    names = set()
    for check in checks:
        if (not isinstance(check, dict) or not isinstance(check.get("check"), str) or check["check"] not in CHECKS
                or check["check"] in names or check.get("status") != "passed"
                or type(check.get("exit_code")) is not int or check["exit_code"] != 0
                or not isinstance(check.get("output_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", check["output_sha256"])
                or type(check.get("output_bytes")) is not int or check["output_bytes"] < 0):
            raise ValueError("Invalid candidate check receipt")
        counts = check.get("test_counts")
        if (not isinstance(counts, dict) or set(counts) != {"passed", "skipped", "failed", "errors"}
                or any(type(value) is not int or value < 0 for value in counts.values())
                or counts["passed"] < 1 or counts["failed"] or counts["errors"]):
            raise ValueError("Invalid candidate test counts")
        names.add(check["check"])
    return result


def validate_scoped_candidate_receipt(receipt: Any) -> dict[str, Any]:
    """Validate scoped evidence separately. Full-release receipt validation rejects schema 3."""
    if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 3:
        raise ValueError("Unsupported scoped candidate receipt")
    result = receipt.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("candidate"), dict):
        raise ValueError("Invalid scoped candidate receipt")
    candidate = result["candidate"]
    paths = candidate.get("scope_paths")
    if candidate.get("scope") != "explicit-git-visible-files":
        raise ValueError("Invalid scoped candidate scope")
    normalized = normalize_scope_paths(paths)
    # Reuse the full receipt's structural validation without making this a full receipt.
    full_shape = {**result, "candidate": {key: value for key, value in candidate.items() if key != "scope_paths"}}
    if result.get("evidence_scope") != "scoped_local_focused_checks":
        raise ValueError("Invalid scoped evidence scope")
    full_shape["evidence_scope"] = "local_focused_checks"
    full_shape["candidate"]["scope"] = "git-index-and-physical-visible-content"
    validate_candidate_receipt({"schema_version": 2, "result": full_shape})
    names = [item["check"] for item in result["checks"]]
    if list(normalized) != paths or not set(_scope_for_checks(names, list(normalized))).issubset(normalized):
        raise ValueError("Scoped candidate omits required paths")
    return result


def verify_candidate_receipt(path: Path, root: Path, required_checks: tuple[str, ...] = (),
                             scope_paths: list[str] | None = None) -> dict[str, Any]:
    """Check local receipt shape and current identity. This does not authenticate its author."""
    source = _receipt_destination(path, root)
    with source.open("rb") as stream:
        raw = stream.read(MAX_RECEIPT_BYTES + 1)
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("Candidate receipt exceeds size limit")
    receipt = json.loads(raw)
    if scope_paths is None:
        result = validate_candidate_receipt(receipt)
    else:
        result = validate_scoped_candidate_receipt(receipt)
    checks = [item["check"] for item in result["checks"]]
    if scope_paths is None:
        current = candidate_identity(root.resolve())
    else:
        scope = _scope_for_checks(checks, scope_paths)
        if list(scope) != result["candidate"]["scope_paths"]:
            raise ValueError("Requested scope does not match receipt")
        current = candidate_identity(root.resolve(), scope_paths=scope)
    if len(set(required_checks)) != len(required_checks) or any(name not in CHECKS for name in required_checks):
        raise ValueError("Select distinct known required checks")
    missing = sorted(set(required_checks) - set(checks))
    return {"success": current == result["candidate_after"] and not missing, "candidate": current,
            "receipt_candidate": result["candidate_after"],
            "checks": checks, "missing_checks": missing,
            "evidence_scope": "scoped_local_focused_checks" if scope_paths is not None else "local_focused_checks",
            **({"scope_paths": list(scope)} if scope_paths is not None else {}), "authenticated": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="append", choices=sorted(CHECKS))
    mode.add_argument("--verify-receipt", type=Path)
    parser.add_argument("--receipt", type=Path, help="Publish a new local receipt outside the checkout after success")
    parser.add_argument("--failure-diagnostics", type=Path,
                        help="Create a new external file with bounded raw pytest failure tails. Output may contain sensitive data.")
    parser.add_argument("--scope-path", action="append",
                        help="Exact extra dependency file for scoped evidence; repeat as needed. "
                             "Selected tests and checker files are included automatically. "
                             "Other dependencies must be listed explicitly.")
    parser.add_argument("--require-check", action="append", choices=sorted(CHECKS),
                        help="Require a named check in the verified receipt")
    args = parser.parse_args()
    if args.verify_receipt and (args.receipt or args.failure_diagnostics):
        parser.error("--receipt and --failure-diagnostics require --check")
    if args.require_check and not args.verify_receipt:
        parser.error("--require-check requires --verify-receipt")
    try:
        if args.verify_receipt:
            result = verify_candidate_receipt(args.verify_receipt, ROOT, tuple(args.require_check or ()), args.scope_path)
        else:
            if args.receipt:
                if _receipt_destination(args.receipt, ROOT).exists():
                    raise FileExistsError("Receipt already exists")
            if args.failure_diagnostics:
                destination = _receipt_destination(args.failure_diagnostics, ROOT)
                if destination.exists() or (args.receipt and destination == _receipt_destination(args.receipt, ROOT)):
                    raise FileExistsError("Diagnostics destination already exists or conflicts with receipt")
            failures = [] if args.failure_diagnostics else None
            result = run_candidate_checks(ROOT, args.check, args.scope_path, failure_diagnostics=failures)
            if args.failure_diagnostics and failures:
                write_failure_diagnostics(args.failure_diagnostics, ROOT, failures)
            if args.receipt and result["success"]:
                write_candidate_receipt(args.receipt, ROOT, result)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"success": False, "error": type(exc).__name__}
    print(json.dumps(result, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
