"""Reviewed, opt-in behavioral bindings. Runtime results remain candidate-bound."""

import ast
from pathlib import Path
from typing import Any


# Each entry names a test that asserts the operation's domain result. The marker
# protects against stale selectors; it does not establish behavioral correctness.
REVIEWED = {
    "HTTP POST::/api/task/browser": ("tests/test_agentos_behavioral_bindings.py::test_http_browser_capture_loopback", "/api/task/browser", "Checks real loopback Chromium capture via MCP and HTTP."),
    "MCP action local_ai_task::browser": ("tests/test_agentos_behavioral_bindings.py::test_http_browser_capture_loopback", "browser", "Checks real loopback Chromium capture via MCP and HTTP."),
    "HTTP POST::/api/browser/capture/purge": ("tests/test_agentos_behavioral_bindings.py::test_http_purge_browser_capture_preserves_shared_artifacts", "/api/browser/capture/purge", "Checks authorized purge and retention of shared fixture artifacts."),
    "HTTP POST::/api/task/automation": ("tests/test_automation_integration.py::test_actual_http_task_root_binding_and_session_lifecycle", "/api/task/automation", "Checks HTTP session lifecycle and root binding with a fixture browser backend."),
    "HTTP POST::/api/conversations/continue": ("tests/test_conversation_continue_route_contract.py::test_hub_client_continues_through_production_route_and_preserves_transcript", "/api/conversations/continue", "Checks the HTTP conversation transcript with a fixture generator."),
    "HTTP POST::/api/coord/worktrees": ("tests/test_agentos_behavioral_bindings.py::test_http_git_coordination_on_isolated_repository", "/api/coord/worktrees", "Checks Git coordination on an isolated repository."),
    "HTTP POST::/api/coord/simulate_merge": ("tests/test_agentos_behavioral_bindings.py::test_http_git_coordination_on_isolated_repository", "/api/coord/simulate_merge", "Checks Git coordination on an isolated repository."),
    "HTTP POST::/api/coord/worktree_prune": ("tests/test_agentos_behavioral_bindings.py::test_http_git_coordination_on_isolated_repository", "/api/coord/worktree_prune", "Checks Git coordination on an isolated repository."),
    "HTTP POST::/api/coord/session_briefing": ("tests/test_desktop_http_acceptance.py::test_desktop_bridge_roundtrip_and_scoped_reset", "session_briefing", "Checks scoped briefing through the desktop HTTP bridge."),
    "HTTP POST::/api/coord/plan_bind_task": ("tests/test_desktop_http_acceptance.py::test_desktop_bridge_roundtrip_and_scoped_reset", "plan_bind_task", "Checks binding, scope and revision through the desktop HTTP bridge."),
    "MCP action local_ai_coord::task_rollback": ("tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_task_rollback_restores_and_persists_previous_checkpoint", "task_rollback", "Checks rollback against isolated persisted task and file state."),
    "HTTP POST::/api/agent-state/learning": ("tests/test_agentos_behavioral_bindings.py::test_mcp_learning_candidate_lifecycle", "/api/agent-state/learning", "Checks /api/agent-state/learning through a persisted MCP lifecycle."),
    "HTTP POST::/api/agent-state/verification": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_create_and_verify_without_receipt", "/api/agent-state/verification", "Checks /api/agent-state/verification through a persisted MCP lifecycle."),
    "MCP action local_ai_coord::task_sync": ("tests/test_agentos_behavioral_bindings.py::test_mcp_task_sync_scoped_export_and_import_denial", "task_sync", "Checks scoped export and denies global import over MCP."),
    "HTTP POST::/api/agent-state/events/delta": ("tests/test_agentos_behavioral_bindings.py::test_mcp_task_sync_scoped_export_and_import_denial", "/api/agent-state/events/delta", "Checks task-scoped export and import denial over HTTP."),
    "HTTP POST::/api/admin/mode": ("tests/test_agentos_behavioral_bindings.py::test_http_operational_mode_rejects_invalid_and_keeps_active", "/api/admin/mode", "Checks /api/admin/mode in isolated HTTP state."),
    "HTTP POST::/api/agent-state/swarm/step": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "/api/agent-state/swarm/step", "Checks /api/agent-state/swarm/step in isolated HTTP state."),
    "HTTP POST::/api/agent-state/swarm/cancel": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "/api/agent-state/swarm/cancel", "Checks /api/agent-state/swarm/cancel in isolated HTTP state."),
    "HTTP POST::/api/maintenance/optimize_db": ("tests/test_agentos_behavioral_bindings.py::test_http_database_maintenance_counts_success", "/api/maintenance/optimize_db", "Checks optimize_db against isolated maintenance state."),
    "HTTP POST::/api/maintenance/purge_cache": ("tests/test_agentos_behavioral_bindings.py::test_http_maintenance_purges_only_stale_fixture_cache", "/api/maintenance/purge_cache", "Checks purge_cache against isolated maintenance state."),
    "HTTP POST::/api/maintenance/resolve_errors": ("tests/test_agentos_behavioral_bindings.py::test_http_maintenance_purges_only_stale_fixture_cache", "/api/maintenance/resolve_errors", "Checks resolve_errors against isolated maintenance state."),
    "HTTP GET::/api/desktop/resources": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/api/desktop/resources", "Checks /api/desktop/resources read or method-denial behavior over HTTP."),
    "HTTP GET::/api/preprocess": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/api/preprocess?", "Checks /api/preprocess read or method-denial behavior over HTTP."),
    "HTTP GET::/api/security_audit": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/api/security_audit?", "Checks /api/security_audit read or method-denial behavior over HTTP."),
    "HTTP GET::/api/maintenance/optimize_db": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/api/maintenance/optimize_db", "Checks /api/maintenance/optimize_db read or method-denial behavior over HTTP."),
    "HTTP GET::/api/maintenance/purge_cache": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/api/maintenance/purge_cache", "Checks /api/maintenance/purge_cache read or method-denial behavior over HTTP."),
    "HTTP GET::/api/maintenance/resolve_errors": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/api/maintenance/resolve_errors", "Checks /api/maintenance/resolve_errors read or method-denial behavior over HTTP."),
    "HTTP GET::/favicon.ico": ("tests/test_agentos_behavioral_bindings.py::test_http_read_only_resources_and_method_guards", "/favicon.ico", "Checks /favicon.ico read or method-denial behavior over HTTP."),
    "MCP action local_ai_coord::task_create": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_create_and_verify_without_receipt", "task_create", "Checks task_create against isolated persisted task state over MCP."),
    "MCP action local_ai_coord::verify_completion": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_create_and_verify_without_receipt", "verify_completion", "Checks verify_completion against isolated persisted task state over MCP."),
    "MCP action local_ai_coord::task_transition": ("tests/test_mcp_explicit_task_fencing.py::test_generic_binding_digest_cancellation_and_explicit_conflict", "task_transition", "Checks task_transition against isolated persisted task state over MCP."),
    "HTTP POST::/api/resolve_imports": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/resolve_imports", "Checks /api/resolve_imports against an isolated Git project."),
    "HTTP POST::/api/test_matrix": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/test_matrix", "Checks /api/test_matrix against an isolated Git project."),
    "HTTP POST::/api/repo/call_graph_diff": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/call_graph_diff", "Checks /api/repo/call_graph_diff against an isolated Git project."),
    "HTTP POST::/api/repo/dependency_slice": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/dependency_slice", "Checks /api/repo/dependency_slice against an isolated Git project."),
    "HTTP POST::/api/security_audit": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/security_audit", "Checks /api/security_audit against an isolated Git project."),
    "HTTP POST::/api/symbol_callgraph": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/symbol_callgraph", "Checks /api/symbol_callgraph against an isolated Git project."),
    "MCP action local_ai_coord::context_compile": ("tests/test_audit_context_transport_contract.py::test_large_task_context_is_recoverable_with_exact_artifact_identity", "context_compile", "Checks bounded context recovery with exact artifact identity over MCP."),
    "HTTP POST::/api/agent-state/context": ("tests/test_audit_context_transport_contract.py::test_large_task_context_is_recoverable_with_exact_artifact_identity", "/api/agent-state/context", "Checks context artifact recovery over real HTTP."),
    "MCP action local_ai_repo::generate_tests": ("tests/test_agentos_behavioral_bindings.py::test_mcp_fast_repo_context_and_pipeline", "generate_tests", "Checks deterministic test scaffolding with explicit review required."),
    "HTTP POST::/api/generate_tests": ("tests/test_agentos_behavioral_bindings.py::test_mcp_fast_repo_context_and_pipeline", "/api/generate_tests", "Checks template-only generation through MCP and HTTP."),
    "MCP action local_ai_repo::context": ("tests/test_agentos_behavioral_bindings.py::test_mcp_fast_repo_context_and_pipeline", "context", "Checks context against an isolated source project with models disabled."),
    "MCP action local_ai_repo::pipeline": ("tests/test_agentos_behavioral_bindings.py::test_mcp_fast_repo_context_and_pipeline", "pipeline", "Checks pipeline against an isolated source project with models disabled."),
    "MCP action local_ai_repo::route": ("tests/test_http_route_operation_acceptance.py::test_http_lexical_file_route_without_model_preserves_source_lines", "route", "Checks route over MCP with isolated state and no model inference."),
    "MCP action local_ai_repo::preprocess_refresh": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_refreshes_isolated_project", "preprocess_refresh", "Checks preprocess_refresh over MCP with isolated state and no model inference."),
    "MCP action local_ai_repo::preprocess_business_logic_refresh": ("tests/test_preprocess_behavioral_bindings.py::test_mcp_preprocess_refreshes_isolated_project", "preprocess_business_logic_refresh", "Checks preprocess_business_logic_refresh over MCP with isolated state and no model inference."),
    "HTTP POST::/api/coord/semaphore_acquire": ("tests/test_agentos_behavioral_bindings.py::test_http_coordination_semaphore_and_event", "/api/coord/semaphore_acquire", "Checks live semaphore contention and event delivery in isolated HTTP state."),
    "HTTP POST::/api/coord/semaphore_status": ("tests/test_agentos_behavioral_bindings.py::test_http_coordination_semaphore_and_event", "/api/coord/semaphore_status", "Checks live semaphore contention and event delivery in isolated HTTP state."),
    "HTTP POST::/api/coord/wait_for_event": ("tests/test_agentos_behavioral_bindings.py::test_http_coordination_semaphore_and_event", "/api/coord/wait_for_event", "Checks live semaphore contention and event delivery in isolated HTTP state."),
    "HTTP POST::/api/code/batch_replace": ("tests/test_agentos_behavioral_bindings.py::test_http_batch_replace_is_atomic", "/api/code/batch_replace", "Checks atomic preview, apply and conflict handling over HTTP."),
    "MCP action local_ai_task::candidate_promote": ("tests/test_agentos_behavioral_bindings.py::test_mcp_learning_candidate_lifecycle", "candidate_promote", "Rejects a forged promotion receipt and preserves approved state."),
    "MCP action local_ai_coord::memory_promote": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_memory_lifecycle", "memory_promote", "Rejects unauthorized promotion of scoped memory."),
    "MCP action local_ai_task::transcribe": ("tests/test_agentos_behavioral_bindings.py::test_mcp_transcription_forwards_audio_and_language", "transcribe", "Checks audio path and language over MCP/HTTP with a fixture transcriber."),
    "HTTP POST::/api/code/generate_mocks": ("tests/test_generate_mocks_scope.py::test_generate_mocks_scope_through_mcp_http", "/api/code/generate_mocks", "Checks scoped generation and rename through MCP and HTTP on temporary files."),
    "HTTP POST::/api/code/ast_rename": ("tests/test_generate_mocks_scope.py::test_generate_mocks_scope_through_mcp_http", "/api/code/ast_rename", "Checks scoped generation and rename through MCP and HTTP on temporary files."),
    "MCP action local_ai_repo::generate_mocks": ("tests/test_generate_mocks_scope.py::test_generate_mocks_scope_through_mcp_http", "generate_mocks", "Checks scoped generation and rename through MCP and HTTP on temporary files."),
    "HTTP POST::/api/assist": ("tests/test_http_route_operation_acceptance.py::test_http_supplied_task_without_replay_key_does_not_require_journal", "/api/assist", "Checks HTTP dispatch and journal failure handling with a fixture service."),
    "HTTP POST::/api/task/scaffold": ("tests/test_http_route_operation_acceptance.py::test_http_supplied_task_without_replay_key_does_not_require_journal", "/api/task/scaffold", "Checks HTTP dispatch and journal failure handling with a fixture service."),
    "HTTP POST::/api/task/speculative_draft": ("tests/test_http_route_operation_acceptance.py::test_http_supplied_task_without_replay_key_does_not_require_journal", "/api/task/speculative_draft", "Checks HTTP dispatch and journal failure handling with a fixture service."),
    "HTTP POST::/api/task/transcribe": ("tests/test_http_route_operation_acceptance.py::test_http_supplied_task_without_replay_key_does_not_require_journal", "/api/task/transcribe", "Checks HTTP dispatch and journal failure handling with a fixture service."),
    "HTTP POST::/api/delegate/batch": ("tests/test_http_route_operation_acceptance.py::test_batch_http_returns_completed_items_when_another_item_fails", "/api/delegate/batch", "Checks /api/delegate/batch in an isolated HTTP acceptance test."),
    "HTTP POST::/api/solve/repo": ("tests/test_http_route_operation_acceptance.py::test_http_named_source_solve_with_pipeline_disabled", "/api/solve/repo", "Checks /api/solve/repo in an isolated HTTP acceptance test."),
    "HTTP POST::/api/coord/plan_reconcile_steering": ("tests/test_plan_reconcile_steering.py::test_http_reconcile_updates_bound_task_and_plan", "/api/coord/plan_reconcile_steering", "Checks /api/coord/plan_reconcile_steering in an isolated HTTP acceptance test."),
    "HTTP POST::/api/memory/put": ("tests/test_agentos_behavioral_bindings.py::test_http_workspace_memory_lifecycle", "/api/memory/put", "Checks scoped memory lifecycle, version conflicts and missing entries over HTTP."),
    "HTTP POST::/api/memory/get": ("tests/test_agentos_behavioral_bindings.py::test_http_workspace_memory_lifecycle", "/api/memory/get", "Checks scoped memory lifecycle, version conflicts and missing entries over HTTP."),
    "HTTP POST::/api/memory/search": ("tests/test_agentos_behavioral_bindings.py::test_http_workspace_memory_lifecycle", "/api/memory/search", "Checks scoped memory lifecycle, version conflicts and missing entries over HTTP."),
    "HTTP POST::/api/memory/delete": ("tests/test_agentos_behavioral_bindings.py::test_http_workspace_memory_lifecycle", "/api/memory/delete", "Checks scoped memory lifecycle, version conflicts and missing entries over HTTP."),
    "HTTP POST::/api/repo/map": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/map", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/repo/profile": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/profile", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/repo/investigate": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/investigate", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/repo/call_graph": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/call_graph", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/refactor_impact": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/refactor_impact", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/repo/skeletonize": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/skeletonize", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/repo/reachability_dead_code": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/reachability_dead_code", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/repo/api_spec": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/api_spec", "Checks observed HTTP dispatch and repository analysis results on an isolated Git project."),
    "HTTP POST::/api/coord/plan_init": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_direct_http", "/api/coord/plan_init", "Checks plan_init over real HTTP in a temporary project."),
    "HTTP POST::/api/coord/plan_validate": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_direct_http", "/api/coord/plan_validate", "Checks plan_validate over real HTTP in a temporary project."),
    "HTTP POST::/api/coord/plan_archive": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_direct_http", "/api/coord/plan_archive", "Checks plan_archive over real HTTP in a temporary project."),
    "HTTP POST::/api/artifact/get": ("tests/test_agentos_behavioral_bindings.py::test_http_artifact_and_evidence_roundtrip", "/api/artifact/get", "Checks persisted artifact retrieval and evidence freshness over HTTP."),
    "HTTP POST::/api/artifact/list": ("tests/test_agentos_behavioral_bindings.py::test_http_artifact_and_evidence_roundtrip", "/api/artifact/list", "Checks persisted artifact retrieval and evidence freshness over HTTP."),
    "HTTP POST::/api/evidence/get": ("tests/test_agentos_behavioral_bindings.py::test_http_artifact_and_evidence_roundtrip", "/api/evidence/get", "Checks persisted artifact retrieval and evidence freshness over HTTP."),
    "HTTP POST::/api/evidence/verify": ("tests/test_agentos_behavioral_bindings.py::test_http_artifact_and_evidence_roundtrip", "/api/evidence/verify", "Checks persisted artifact retrieval and evidence freshness over HTTP."),
    "MCP action local_ai_task::retry": ("tests/test_agentos_behavioral_bindings.py::test_mcp_async_retry_lifecycle", "retry", "Checks safe retry and rejects uncertain or cross-root jobs over MCP/HTTP."),
    "MCP action local_ai_coord::swarm_dispatch": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "swarm_dispatch", "Checks swarm_dispatch in an isolated swarm lifecycle, including evidence rejection."),
    "MCP action local_ai_coord::swarm_step": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "swarm_step", "Checks swarm_step in an isolated swarm lifecycle, including evidence rejection."),
    "MCP action local_ai_coord::swarm_status": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "swarm_status", "Checks swarm_status in an isolated swarm lifecycle, including evidence rejection."),
    "MCP action local_ai_coord::swarm_list": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "swarm_list", "Checks swarm_list in an isolated swarm lifecycle, including evidence rejection."),
    "MCP action local_ai_coord::swarm_cancel": ("tests/test_agentos_behavioral_bindings.py::test_mcp_swarm_lifecycle", "swarm_cancel", "Checks swarm_cancel in an isolated swarm lifecycle, including evidence rejection."),
    "MCP action local_ai_coord::plan_init": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_through_mcp_http", "plan_init", "Checks plan_init in an isolated MCP/HTTP plan lifecycle."),
    "MCP action local_ai_coord::plan_task_delete": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_through_mcp_http", "plan_task_delete", "Checks plan_task_delete in an isolated MCP/HTTP plan lifecycle."),
    "MCP action local_ai_coord::plan_validate": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_through_mcp_http", "plan_validate", "Checks plan_validate in an isolated MCP/HTTP plan lifecycle."),
    "MCP action local_ai_coord::plan_archive": ("tests/test_plan_mcp_http_roundtrip.py::test_plan_lifecycle_through_mcp_http", "plan_archive", "Checks plan_archive in an isolated MCP/HTTP plan lifecycle."),
    "MCP action local_ai_coord::plan_bind_task": ("tests/test_plan_reconcile_steering.py::test_http_reconcile_updates_bound_task_and_plan", "plan_bind_task", "Checks plan_bind_task in an isolated MCP/HTTP plan lifecycle."),
    "MCP action local_ai_coord::plan_reconcile_steering": ("tests/test_plan_reconcile_steering.py::test_http_reconcile_updates_bound_task_and_plan", "plan_reconcile_steering", "Checks plan_reconcile_steering in an isolated MCP/HTTP plan lifecycle."),
    "MCP action local_ai_repo::security_audit": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "security_audit", "Checks security_audit in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::reachability_dead_code": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "reachability_dead_code", "Checks reachability_dead_code in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::api_spec": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "api_spec", "Checks api_spec in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::map": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "map", "Checks map in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::profile": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "profile", "Checks profile in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::investigate": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "investigate", "Checks investigate in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::call_graph": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "call_graph", "Checks call_graph in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::implementations": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "implementations", "Checks implementations in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::refactor_impact": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "refactor_impact", "Checks refactor_impact in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::skeletonize": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "skeletonize", "Checks skeletonize in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::ast_refactor": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "ast_refactor", "Checks ast_refactor in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::semantic": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "semantic", "Checks semantic in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::intelligence": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "intelligence", "Checks intelligence in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::package_audit": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "package_audit", "Checks package_audit in an isolated Git-project MCP roundtrip."),
    "MCP action local_ai_repo::secret_scan": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "secret_scan", "Checks secret_scan in an isolated Git-project MCP roundtrip."),
    "HTTP POST::/api/code/symbol": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "symbol", "Checks symbol against an indexed Git fixture over HTTP."),
    "HTTP POST::/api/code/find_symbol": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "find_symbol", "Checks find_symbol against an indexed Git fixture over HTTP."),
    "HTTP POST::/api/code/symbols_overview": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "symbols_overview", "Checks symbols_overview against an indexed Git fixture over HTTP."),
    "HTTP POST::/api/code/callees": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "callees", "Checks callees against an indexed Git fixture over HTTP."),
    "HTTP POST::/api/code/find_implementations": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "find_implementations", "Checks find_implementations against an indexed Git fixture over HTTP."),
    "HTTP POST::/api/code/implementations": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "implementations", "Checks implementations against an indexed Git fixture over HTTP."),
    "HTTP GET::/api/coord/plan-catalog": ("tests/test_registered_operations_wire.py::test_registered_operation_pages_across_surfaces", "invalid_catalog_pagination", "Checks real catalog pagination and stale revision rejection."),
    "HTTP GET::/api/operations/inventory": ("tests/test_registered_operations_wire.py::test_registered_operation_pages_across_surfaces", "async_jobs", "Checks paginated inventory across HTTP, desktop and MCP and rejects invalid queries."),
    "HTTP GET::/api/code/ast_outline": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "PRIVATE_FIXTURE_SENTINEL", "Checks source outline and rejects missing and outside-root files over HTTP."),
    "HTTP GET::/api/agent-state/events/stream": ("tests/test_coord_http_roundtrip.py::test_live_event_stream_replays_and_resumes", "text/event-stream", "Checks task-scoped live delivery and Last-Event-ID replay."),
    "HTTP GET::/api/agent-state/daemons": ("tests/test_coord_http_roundtrip.py::test_incident_and_daemon_http_project_scope", "daemons", "Checks scoped daemons listing over HTTP."),
    "HTTP GET::/api/agent-state/incidents": ("tests/test_coord_http_roundtrip.py::test_incident_and_daemon_http_project_scope", "/api/agent-state/incidents", "Checks scoped incidents listing over HTTP."),
    "MCP action local_ai_task::candidate_create": ("tests/test_agentos_behavioral_bindings.py::test_mcp_learning_candidate_lifecycle", "candidate_create", "Checks candidate_create in an isolated operator-enabled lifecycle."),
    "MCP action local_ai_task::candidate_advance": ("tests/test_agentos_behavioral_bindings.py::test_mcp_learning_candidate_lifecycle", "candidate_advance", "Checks candidate_advance in an isolated operator-enabled lifecycle."),

    "HTTP POST::/api/repo/revert": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/revert", "Checks revert through the isolated Git-project roundtrip."),
    "HTTP POST::/api/audit_dependencies": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/audit_dependencies", "Checks audit_dependencies through the isolated Git-project roundtrip."),
    "HTTP POST::/api/code/ast_outline": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/code/ast_outline", "Checks ast_outline through the isolated Git-project roundtrip."),
    "HTTP POST::/api/repo/diagnose": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/diagnose", "Checks diagnose through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/briefing": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/briefing", "Checks briefing through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/deterministic": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/deterministic", "Checks deterministic through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/impact": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/impact", "Checks impact through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/synthesize_rules": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/synthesize_rules", "Checks synthesize_rules through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/state": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/state", "Checks state through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/code_invariants": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/code_invariants", "Checks code_invariants through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/profile_digest": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/profile_digest", "Checks profile_digest through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/callers": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/callers", "Checks callers through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/find_files": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/find_files", "Checks find_files through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/dead_code": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/dead_code", "Checks dead_code through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/secret_scan": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/secret_scan", "Checks secret_scan through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/migration_drift": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/migration_drift", "Checks migration_drift through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/package_audit": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/package_audit", "Checks package_audit through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/file_info": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/file_info", "Checks file_info through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/hotspots": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/hotspots", "Checks hotspots through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/cross_repo_contract": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/cross_repo_contract", "Checks cross_repo_contract through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/type_stubs": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/type_stubs", "Checks type_stubs through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/schema_inspect": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/schema_inspect", "Checks schema_inspect through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/explain_query": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/explain_query", "Checks explain_query through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/env_compat": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/env_compat", "Checks env_compat through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/circular_dependencies": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/circular_dependencies", "Checks circular_dependencies through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/generate_types": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/generate_types", "Checks generate_types through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/complexity": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/complexity", "Checks complexity through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/mutation_test": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/mutation_test", "Checks mutation_test through MCP and records HTTP dispatch."),
    "HTTP POST::/api/repo/generate_dataset": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/generate_dataset", "Checks generate_dataset through MCP and records HTTP dispatch."),
    "MCP action local_ai_coord::wait_for_event": ("tests/test_agentos_behavioral_bindings.py::test_mcp_wait_for_event_filters_and_times_out", "wait_for_event", "Filters published events and reports an immediate timeout."),
    "MCP action local_ai_coord::semaphore_acquire": ("tests/test_agentos_behavioral_bindings.py::test_mcp_semaphore_ownership_roundtrip", "semaphore_acquire", "Checks semaphore acquire with competing owners over MCP."),
    "MCP action local_ai_coord::semaphore_release": ("tests/test_agentos_behavioral_bindings.py::test_mcp_semaphore_ownership_roundtrip", "semaphore_release", "Checks semaphore release with competing owners over MCP."),
    "MCP action local_ai_coord::semaphore_status": ("tests/test_agentos_behavioral_bindings.py::test_mcp_semaphore_ownership_roundtrip", "semaphore_status", "Checks semaphore status with competing owners over MCP."),
    "MCP action local_ai_coord::ask": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_question_lifecycle", "ask", "Checks session question ask over MCP and HTTP."),
    "MCP action local_ai_coord::answer": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_question_lifecycle", "answer", "Checks session question answer over MCP and HTTP."),

    "MCP action local_ai_coord::negative_knowledge_preview": ("tests/test_agentos_behavioral_bindings.py::test_mcp_incident_preview_and_record", "negative_knowledge_preview", "Checks incident preview with an isolated Git project."),
    "MCP action local_ai_coord::negative_knowledge_record": ("tests/test_agentos_behavioral_bindings.py::test_mcp_incident_preview_and_record", "negative_knowledge_record", "Checks incident record with an isolated Git project."),
    "MCP action local_ai_coord::negative_knowledge_find": ("tests/test_agentos_behavioral_bindings.py::test_mcp_incident_preview_and_record", "negative_knowledge_find", "Checks incident find with an isolated Git project."),
    "MCP action local_ai_coord::blackboard_update": ("tests/test_agentos_behavioral_bindings.py::test_mcp_blackboard_lifecycle", "blackboard_update", "Checks task-scoped blackboard update over MCP and HTTP."),
    "MCP action local_ai_coord::blackboard_get": ("tests/test_agentos_behavioral_bindings.py::test_mcp_blackboard_lifecycle", "blackboard_get", "Checks task-scoped blackboard get over MCP and HTTP."),
    "MCP action local_ai_coord::blackboard_merge": ("tests/test_agentos_behavioral_bindings.py::test_mcp_blackboard_lifecycle", "blackboard_merge", "Checks task-scoped blackboard merge over MCP and HTTP."),
    "MCP action local_ai_coord::blackboard_delete": ("tests/test_agentos_behavioral_bindings.py::test_mcp_blackboard_lifecycle", "blackboard_delete", "Checks task-scoped blackboard delete over MCP and HTTP."),
    "MCP action local_ai_coord::memory_record": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_memory_lifecycle", "memory_record", "Checks session-scoped memory record over MCP and HTTP."),
    "MCP action local_ai_coord::memory_get": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_memory_lifecycle", "memory_get", "Checks session-scoped memory get over MCP and HTTP."),
    "MCP action local_ai_coord::memory_find": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_memory_lifecycle", "memory_find", "Checks session-scoped memory find over MCP and HTTP."),
    "MCP action local_ai_coord::memory_delete": ("tests/test_agentos_behavioral_bindings.py::test_mcp_session_memory_lifecycle", "memory_delete", "Checks session-scoped memory delete over MCP and HTTP."),
    "HTTP GET::/api/symbol_callgraph": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "edges", "Returns the fixture caller and callee edge."),
    "HTTP GET::/api/refactor_impact": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "gamma.py", "Finds the dependent fixture file."),
    "HTTP GET::/api/resolve_imports": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "alpha", "Resolves the fixture symbol import."),
    "HTTP POST::/api/repo/topology": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "module_graph", "Returns the fixture module graph."),

    "HTTP GET::/api/capabilities": ("tests/test_http_route_operation_acceptance.py::test_http_get_capabilities_returns_surface_and_features", "embedding_retrieval", "Checks capability projection against model readiness details."),
    "MCP action local_ai_task::submit": ("tests/test_async_lifecycle_availability.py::test_mcp_async_lifecycle_over_real_http", "submit", "Queues a durable job without running inference."),
    "MCP action local_ai_task::status": ("tests/test_async_lifecycle_availability.py::test_mcp_async_lifecycle_over_real_http", "status", "Reads a queued job over HTTP."),
    "MCP action local_ai_task::wait": ("tests/test_async_lifecycle_availability.py::test_mcp_async_lifecycle_over_real_http", "wait", "Waits with an explicit zero timeout."),
    "MCP action local_ai_task::cancel": ("tests/test_async_lifecycle_availability.py::test_mcp_async_lifecycle_over_real_http", "cancel", "Cancels a queued job after submissions are disabled."),
    "MCP action local_ai_task::result": ("tests/test_async_lifecycle_availability.py::test_mcp_async_lifecycle_over_real_http", "result", "Retrieves the cancelled job result."),
    "MCP action local_ai_work::status": ("tests/test_work_order_http_commands.py::test_mcp_work_order_management_roundtrip", "status", "Reports the queued work order."),
    "MCP action local_ai_work::get": ("tests/test_work_order_http_commands.py::test_mcp_work_order_management_roundtrip", "get", "Retrieves the work order detail."),
    "MCP action local_ai_work::cancel": ("tests/test_work_order_http_commands.py::test_mcp_work_order_management_roundtrip", "cancel", "Cancels the queued work order."),
    "MCP action local_ai_work::wait": ("tests/test_work_order_http_commands.py::test_mcp_work_order_management_roundtrip", "wait", "Returns the cancelled terminal state from wait."),
    "MCP action local_ai_coord::leases": ("tests/test_mcp_repo_source_range.py::test_mcp_batch_replace_roundtrip", "leases", "Lists the claimed file lease in its repository."),
    "MCP action local_ai_coord::renew": ("tests/test_mcp_repo_source_range.py::test_mcp_batch_replace_roundtrip", "renew", "Renews the lease and extends its expiration."),
    "MCP action local_ai_coord::claim": ("tests/test_mcp_repo_source_range.py::test_mcp_batch_replace_roundtrip", "claim", "Claims a file lease required for a dirty-file replacement."),
    "MCP action local_ai_coord::release": ("tests/test_mcp_repo_source_range.py::test_mcp_batch_replace_roundtrip", "release", "Releases the claimed file lease after replacement."),
    "MCP action local_ai_repo::batch_replace": ("tests/test_mcp_repo_source_range.py::test_mcp_batch_replace_roundtrip", "batch_replace", "Previews and applies a leased replacement, rejects an unleased write and a conflicting replacement."),
    "HTTP POST::/api/rerank": ("tests/test_http_route_operation_acceptance.py::test_http_rerank_reports_candidate_limit_without_dispatch", "/api/rerank", "Reports the candidate limit before reranker dispatch."),
    "HTTP POST::/api/patch/validate": ("tests/test_http_route_operation_acceptance.py::test_http_patch_validate_returns_successful_result_for_invalid_diff", "/api/patch/validate", "Returns the validation result for an invalid diff."),
    "MCP action local_ai_coord::task_claim": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_claim_checkpoint_and_stale_fence_rejection", "task_claim", "Claims a scoped task and returns the owner fence."),
    "MCP action local_ai_coord::task_checkpoint": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_claim_checkpoint_and_stale_fence_rejection", "task_checkpoint", "Persists the checkpoint and renews the fence."),
    "MCP action local_ai_coord::task_heartbeat": ("tests/test_mcp_explicit_task_fencing.py::test_generic_mcp_claim_checkpoint_and_stale_fence_rejection", "task_heartbeat", "Rejects a heartbeat with an expired fence without mutation."),
    "MCP action local_ai_coord::task_complete": ("tests/test_mcp_explicit_task_fencing.py::test_generic_memory_private_binding_claim_checkpoint_resume_and_complete", "task_complete", "Completes a bound task with a verification receipt."),
    "MCP action local_ai_coord::task_resume": ("tests/test_mcp_explicit_task_fencing.py::test_generic_memory_private_binding_claim_checkpoint_resume_and_complete", "task_resume", "Resumes a bound task and completes its audited checkpoint."),
    "HTTP GET::/api/agent-state/swarm": ("tests/test_http_route_operation_acceptance.py::test_http_get_agent_state_swarm_forwards_state_and_limit", "swarm", "Forwards scoped swarm filters and returns the selected states."),
    "HTTP GET::/api/audit_dependencies": ("tests/test_http_route_operation_acceptance.py::test_http_get_audit_dependencies_forwards_root", "audit_dependencies", "Forwards the requested root and serializes dependency issues."),
    "HTTP GET::/api/repo/affected_tests": ("tests/test_http_route_operation_acceptance.py::test_http_get_affected_tests_forwards_root_and_repeated_paths", "affected_tests", "Forwards changed paths and returns affected tests."),
    "HTTP POST::/api/agent-state/memory": ("tests/test_agent_memory_http_identity.py::test_http_repository_memory_is_git_owned_and_global_identity_stays_scoped", "repository-provenance-global-http", "Checks scoped memory reads and deletes over HTTP."),
    "HTTP POST::/api/query/expand": ("tests/test_http_query_expansion_scope.py::test_query_expansion_over_tcp_enforces_origin_and_root", "/api/query/expand", "Separates expanded terms by repository and session."),
    "HTTP GET::/api/leases": ("tests/test_t16_http_lease_routes.py::test_http_lease_routes_resolve_namespace_and_isolate_linked_worktrees", "/api/leases?", "Returns leases scoped to the selected worktree namespace."),
    "HTTP POST::/api/leases/claim_batch": ("tests/test_t16_http_lease_routes.py::test_http_lease_routes_resolve_namespace_and_isolate_linked_worktrees", "/api/leases/claim_batch", "Claims scoped paths and reports conflicting worktrees."),
    "HTTP POST::/api/leases/renew": ("tests/test_t16_http_lease_routes.py::test_http_lease_routes_resolve_namespace_and_isolate_linked_worktrees", "/api/leases/renew", "Renews only the owning lease."),
    "HTTP POST::/api/leases/release": ("tests/test_t16_http_lease_routes.py::test_http_lease_routes_resolve_namespace_and_isolate_linked_worktrees", "/api/leases/release", "Releases the owned lease without releasing another owner's lease."),
    "HTTP GET::/api/repo/state": ("tests/test_http_repository_read_scope.py::test_repository_reads_bind_explicit_authorized_root", "/api/repo/state", "Returns repository state for the explicitly selected root."),
    "HTTP GET::/api/repo/topology": ("tests/test_http_repository_read_scope.py::test_repository_reads_bind_explicit_authorized_root", "/api/repo/topology", "Returns topology for the explicitly selected root."),
    "HTTP POST::/api/coord/plan_get": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_get_returns_created_task", "plan_get", "Returns the created task through MCP and HTTP."),
    "HTTP POST::/api/coord/plan_list": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_list_filters_created_plan", "plan_list", "Filters persisted plans through MCP and HTTP."),
    "HTTP POST::/api/coord/plan_update": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_update_persists_title", "plan_update", "Persists the updated plan title through MCP and HTTP."),
    "HTTP POST::/api/evaluation": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "evaluation_record", "Records and reports paired evaluation cohorts over HTTP."),
    "HTTP POST::/api/task/prompt_eval": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "prompt_eval", "Renders supplied prompt variables."),
    "HTTP POST::/api/task/eval_drift": ("tests/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_draft_through_mcp_http", "eval_drift", "Reports baseline and changed evaluation rates."),
    "MCP action local_ai_task::eval_drift": ("tests/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_draft_through_mcp_http", "eval_drift", "Reports baseline and changed evaluation rates."),
    "MCP action local_ai_task::speculative_draft": ("tests/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_draft_through_mcp_http", "speculative_draft", "Checks syntax of generated fixture drafts."),
    "MCP action local_ai_repo::delegate": ("tests/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_draft_through_mcp_http", "delegate", "Forwards repository evidence to the delegate."),
    "MCP action local_ai_repo::generate_tests_for_diff": ("tests/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_draft_through_mcp_http", "generate_tests_for_diff", "Returns an unvalidated test skeleton for the supplied diff."),
    "MCP action local_ai_task::evaluation_record": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "evaluation_record", "Checks evaluation record over the isolated MCP/HTTP roundtrip."),
    "MCP action local_ai_task::evaluation_report": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "evaluation_report", "Checks evaluation report over the isolated MCP/HTTP roundtrip."),
    "MCP action local_ai_task::prompt_eval": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "prompt_eval", "Checks prompt eval over the isolated MCP/HTTP roundtrip."),
    "MCP action local_ai_task::route": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "route", "Checks route over the isolated MCP/HTTP roundtrip."),

    "MCP action local_ai_status::brief": ("tests/unit/test_evaluation_mcp_http_roundtrip.py::test_evaluation_and_prompt_rendering_over_real_mcp_http", "brief", "Returns the Hub version in brief status."),
    "MCP action local_ai_repo::circular_dependencies": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "circular_dependencies", "Returns the alpha/beta dependency cycle."),
    "MCP action local_ai_repo::complexity": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "complexity", "Reports complexity for calculate."),
    "MCP action local_ai_repo::mutation_test": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "mutation_test", "Finds mutants without altering source."),
    "MCP action local_ai_repo::repo_state": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "repo_state", "Returns isolated repository state."),
    "MCP action local_ai_repo::validate_patch": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "validate_patch", "Validates a patch without applying it."),
    "MCP action local_ai_repo::verify": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "verify", "Distinguishes current and stale file evidence."),
    "MCP action local_ai_repo::schema_inspect": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "schema_inspect", "Inspects the fixture SQLite table."),
    "MCP action local_ai_repo::explain_query": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "explain_query", "Reports use of the fixture index."),
    "MCP action local_ai_repo::topology": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "topology", "Reports edges in the module graph."),
    "MCP action local_ai_repo::generate_types": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "generate_types", "Generates a stub for calculate."),
    "MCP action local_ai_repo::audit_dependencies": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "audit_dependencies", "Reports dependency counts and freshness."),
    "MCP action local_ai_repo::env_compat": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "env_compat", "Reports the requirements file."),
    "MCP action local_ai_repo::generate_dataset": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "generate_dataset", "Generates three rows with the expected values."),
    "MCP action local_ai_repo::profile_digest": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "profile_digest", "Returns the repository profile digest."),
    "MCP action local_ai_repo::dead_code": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "dead_code", "Reports dead code in the fixture."),
    "MCP action local_ai_repo::hotspots": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "hotspots", "Returns hotspot results."),
    "MCP action local_ai_repo::type_stubs": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "type_stubs", "Returns the calculate stub."),
    "MCP action local_ai_repo::impact": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "impact", "Returns the calculated impact result."),
    "MCP action local_ai_repo::deterministic": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "deterministic", "Finds calculate in deterministic evidence."),
    "MCP action local_ai_repo::diagnose": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "diagnose", "Extracts the supplied error type."),
    "MCP action local_ai_repo::briefing": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "briefing", "Reports the Python stack."),
    "MCP action local_ai_repo::migration_drift": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "migration_drift", "Detects the fixture schema drift."),
    "MCP action local_ai_repo::synthesize_rules": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "synthesize_rules", "Preserves unknown package status."),
    "MCP action local_ai_repo::cross_repo_contract": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "cross_repo_contract", "Reports matched and unmatched contracts."),
    "MCP action local_ai_repo::file_info": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "file_info", "Returns alpha.py file information."),
    "MCP action local_ai_repo::structural_search": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "structural_search", "Returns matches in alpha.py."),
    "MCP action local_ai_repo::patch": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "patch", "Applies a patch to the temporary project."),
    "MCP action local_ai_repo::revert": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "revert", "Restores the temporary project source."),
    "HTTP GET::/api/coord/worktrees": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/coord/worktrees?", "Lists the isolated Git worktree."),
    "HTTP GET::/api/repo/dead_code": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/repo/dead_code?", "Returns dead code from the isolated project."),
    "HTTP GET::/api/code/symbol": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "symbol", "Returns the indexed symbol."),
    "HTTP GET::/api/code/find_implementations": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "find_implementations", "Returns the implementation lookup result."),
    "HTTP POST::/api/chat": ("tests/acceptance/test_ollama_business_loopback.py::test_ollama_metadata_and_chat_cross_http_boundary", "/api/chat", "Forwards chat to a synthetic native Ollama server once."),
    "HTTP POST::/api/show": ("tests/acceptance/test_ollama_business_loopback.py::test_installed_cold_model_metadata_does_not_warm_model", "/api/show", "Returns cold model metadata without warming it."),
    "HTTP POST::/api/reason": ("tests/acceptance/test_ollama_business_loopback.py::test_reason_fallback_across_http_boundary", "/api/reason", "Checks reason fallback across the HTTP boundary."),
    "HTTP POST::/api/browser/capability": ("tests/test_http_vision_routes.py::test_browser_capability_capture_and_review_routes_are_explicit_and_origin_scoped", "/api/browser/capability", "Issues origin-scoped one-use capabilities."),
    "HTTP POST::/api/browser/capture": ("tests/test_http_vision_routes.py::test_browser_capability_capture_and_review_routes_are_explicit_and_origin_scoped", "/api/browser/capture", "Validates capture provenance and stores the bundle."),
    "HTTP POST::/api/task/vision": ("tests/test_http_vision_routes.py::test_browser_capability_capture_and_review_routes_are_explicit_and_origin_scoped", "/api/task/vision", "Returns the selected browser bundle for review."),
    "HTTP POST::/api/browser/capture/stage": ("tests/test_http_vision_routes.py::test_browser_stage_commit_and_abandon_http_lifecycle", "/api/browser/capture/stage", "Stages a capture without publishing a bundle."),
    "HTTP POST::/api/browser/capture/commit": ("tests/test_http_vision_routes.py::test_browser_stage_commit_and_abandon_http_lifecycle", "/api/browser/capture/commit", "Commits once and rejects expired or abandoned captures."),
    "HTTP POST::/api/browser/capture/abandon": ("tests/test_http_vision_routes.py::test_browser_stage_commit_and_abandon_http_lifecycle", "/api/browser/capture/abandon", "Abandons a staged capture and preserves its terminal result."),
    "HTTP GET::/api/db/query": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "SELECT number FROM fixture_query_rows ORDER BY number", "Returns bounded read-only database query rows."),
    "HTTP POST::/api/db/query": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/db/query", "Rejects a database write and preserves fixture rows."),
    "HTTP GET::/api/test_matrix": ("tests/unit/test_repository_analysis_mcp_http.py::test_repository_analysis_on_isolated_git_project", "/api/test_matrix?", "Returns the test matrix for the isolated project."),
    "HTTP POST::/api/code/declaration": ("tests/test_http_route_operation_acceptance.py::test_http_post_declaration_not_found_returns_http_404", "/api/code/declaration", "Returns the not-found declaration response."),
    "HTTP POST::/api/agent-state/tasks": ("tests/test_http_route_operation_acceptance.py::test_http_post_agent_state_tasks_captures_laya_candidate_without_echoing_state", "/api/agent-state/tasks", "Rejects an untrusted Laya candidate without exposing its state."),
    "HTTP POST::/api/coord/plan_task_delete": ("tests/test_http_route_operation_acceptance.py::test_http_post_coord_plan_routes_acceptance", "/api/coord/plan_task_delete", "Checks scoped plan-task deletion and cross-root rejection."),
    "HTTP POST::/api/complete": ("tests/test_http_route_operation_acceptance.py::test_http_post_complete_acceptance", "/api/complete", "Returns completion output through the HTTP route."),
    "HTTP POST::/api/coord/worktree_lease": ("tests/test_http_route_operation_acceptance.py::test_http_post_worktree_routes_acceptance", "/api/coord/worktree_lease", "Checks worktree lease authorization and dispatch."),
    "HTTP POST::/api/coord/worktree_release": ("tests/test_http_route_operation_acceptance.py::test_http_post_worktree_routes_acceptance", "/api/coord/worktree_release", "Checks worktree release authorization and dispatch."),
    "HTTP POST::/api/coord/semaphore_release": ("tests/test_http_route_operation_acceptance.py::test_http_post_coord_board_and_semaphore_acceptance", "/api/coord/semaphore_release", "Releases a scoped semaphore through HTTP."),
    "HTTP POST::/api/route": ("tests/test_http_route_operation_acceptance.py::test_http_lexical_file_route_without_model_preserves_source_lines", "/api/route", "Returns source lines for a lexical file route without a model."),
    "HTTP POST::/api/review/diff": ("tests/test_http_route_operation_acceptance.py::test_http_review_diff_returns_context_budget_error_before_provider_dispatch", "/api/review/diff", "Rejects an insufficient context budget before provider dispatch."),
    "HTTP POST::/api/delegate": ("tests/test_http_route_operation_acceptance.py::test_http_delegate_decides_delivery_once_and_excludes_replay", "/api/delegate", "Replays the original delivery without a second dispatch."),
    "HTTP POST::/api/async-jobs": ("tests/test_http_route_operation_acceptance.py::test_http_retry_rechecks_current_feature_before_dispatch", "/api/async-jobs", "Rechecks feature enablement before retrying an async job."),
    "HTTP POST::/api/search": ("tests/test_http_route_operation_acceptance.py::test_http_repository_search_preserves_rag_refusal", "/api/search", "Preserves terminal and retryable search refusals."),
    "HTTP POST::/api/agent-state/cleanup": ("tests/test_http_route_operation_acceptance.py::test_http_post_agent_state_cleanup_forwards_retention_policy", "/api/agent-state/cleanup", "Forwards the requested retention policy."),
    "HTTP POST::/api/agent-state/swarm/dispatch": ("tests/test_http_route_operation_acceptance.py::test_http_post_agent_state_swarm_dispatch_forwards_explicit_scope", "/api/agent-state/swarm/dispatch", "Forwards the explicit swarm dispatch scope."),
    "HTTP POST::/api/repo/affected_tests": ("tests/test_http_route_operation_acceptance.py::test_http_post_affected_tests_forwards_json_paths", "/api/repo/affected_tests", "Forwards changed paths and returns affected tests."),
    "HTTP POST::/api/repo/structural_search": ("tests/test_http_route_operation_acceptance.py::test_http_structural_search_rejects_stale_inventory_revision", "/api/repo/structural_search", "Rejects continuation against a stale inventory revision."),
    "HTTP POST::/api/repo/patch": ("tests/test_http_route_operation_acceptance.py::test_http_post_repo_patch_acceptance", "/api/repo/patch", "Checks patch authorization and successful dispatch."),
    "HTTP POST::/api/repo/context_budget": ("tests/test_http_route_operation_acceptance.py::test_http_post_context_budget_acceptance", "/api/repo/context_budget", "Checks context-budget authorization and dispatch."),
    "MCP tool::local_ai_work": ("tests/test_work_order_http_commands.py::test_mcp_work_order_management_roundtrip", "local_ai_work", "Submits and controls a queued order through MCP and HTTP."),
    "MCP tool::local_ai_artifact": ("tests/test_mcp_evidence_slices.py::test_mcp_artifact_list_returns_stored_metadata", "local_ai_artifact", "Lists stored artifact metadata over MCP and HTTP."),
    "MCP tool::local_ai_repo": ("tests/test_mcp_repo_source_range.py::test_explicit_source_limit_bypasses_virtualization", "local_ai_repo", "Returns a bounded source slice over MCP."),
    "MCP tool::local_ai_coord": ("tests/test_mcp_explicit_task_fencing.py::test_budgeted_adoption_response_keeps_explicit_fence", "local_ai_coord", "Preserves the explicit fence in a budgeted MCP response."),
    "MCP tool::local_ai_rag": ("tests/test_rag_quality_contract.py::test_mcp_rag_search_preserves_bounded_embedding_failure_metadata", "local_ai_rag", "Preserves degraded retrieval metadata through MCP."),
    "MCP tool::local_ai_task": ("tests/test_http_route_operation_acceptance.py::test_mcp_direct_supplied_without_journal", "local_ai_task", "Dispatches the requested task operation once."),
    "MCP action local_ai_work::submit": ("tests/test_work_order_http_commands.py::test_mcp_work_order_management_roundtrip", "submit", "Submits a bounded order and verifies its queued identity through HTTP."),
    "HTTP POST::/api/work-orders": ("tests/test_work_order_http_commands.py::test_http_work_order_runs_only_explicit_commands", "/api/work-orders", "Executes only explicitly approved commands in isolated work orders."),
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


def _candidate_summary(identity: Any) -> Any:
    if not isinstance(identity, dict):
        return identity
    return {key: value for key, value in identity.items() if key not in {"file_fingerprints", "index_entries"}}


def _candidate_changes(before: Any, after: Any) -> dict[str, Any]:
    if not isinstance(before, dict) or not isinstance(after, dict):
        return {"paths": [], "count": 0, "head_changed": False}
    paths = set()
    for field in ("file_fingerprints", "index_entries"):
        old, new = before.get(field, {}), after.get(field, {})
        paths.update(path for path in old.keys() | new.keys() if old.get(path) != new.get(path))
    return {"paths": sorted(paths)[:100], "count": len(paths), "head_changed": before.get("head") != after.get("head")}


def run_gate(root: Path, inventory_module: Any) -> dict[str, Any]:
    """Fingerprint before inventory collection and after all selected runtime tests."""
    root = root.resolve()
    if root != _checkout_root():
        return {"success": False, "scope": "reviewed_operation_behavior",
                "error": "behavioral gate root must match the loaded checkout"}
    if not bindings_unchanged():
        return {"success": False, "scope": "reviewed_operation_behavior",
                "error": "loaded behavioral bindings changed"}
    before = inventory_module._behavioral_candidate_identity(root, include_file_fingerprints=True)
    inventory = inventory_module.collect_inventory(root)
    rows = inventory_module.coverage_rows(inventory_module._findings(inventory))
    prefix_routes = {f"HTTP {route['method']}::{route['path']}"
                     for route in inventory.get("http_routes", ()) if route.get("match") == "prefix"}
    uncovered, excluded, eligible = [], [], []
    for row in rows:
        surface = row["surface"]
        if not (surface in {"HTTP GET", "HTTP POST", "HTTP OPTIONS", "MCP tool", "MCP detail local_ai_status"} or surface.startswith("MCP action ")):
            continue
        key = f"{surface}::{row['name']}"
        if row.get("evidence_status") != "confirmed":
            excluded.append({"operation": key, "reason": row.get("evidence_status") or "unknown"})
            continue
        if key in prefix_routes:
            uncovered.append({"operation": key, "reason": "prefix requires concrete route coverage"})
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
    after = inventory_module._behavioral_candidate_identity(root, include_file_fingerprints=True)
    unchanged = before == after and bindings_unchanged()
    passed = []
    for key, selector, claim in eligible:
        outcome = outcomes[selector] if unchanged else "candidate_changed"
        if outcome == "passed":
            passed.append({"operation": key, "selector": selector, "claim": claim})
        else:
            uncovered.append({"operation": key, "reason": outcome, "selector": selector})
    return {"success": unchanged and bool(passed) and not uncovered and not inventory.get("drift"),
            "scope": "reviewed_operation_behavior", "candidate": _candidate_summary(before),
            "candidate_after": _candidate_summary(after), "candidate_unchanged": unchanged,
            "candidate_changes": _candidate_changes(before, after),
            "passed": passed, "uncovered": uncovered, "excluded": excluded,
            "diagnostic_selector_outcomes": outcomes if not unchanged else {},
            "drift": inventory.get("drift", [])}
