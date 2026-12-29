from types import SimpleNamespace

import pytest

from tools import candidate_check


def test_reopen_gpu_and_desktop_selectors():
    expected = {
        "telemetry_reopen": (
            "tests/unit/test_mcp_retry_telemetry_reopen.py",
            "tests/test_telemetry_writer_recovery.py",
            "tests/unit/test_telemetry_recovery_reopen.py",
        ),
        "task_checkpoint_reopen": ("tests/test_task_checkpoint_reopen_regression.py",),
        "gpu_freshness_and_sharing": (
            "tests/unit/test_gpu_capacity_budget_freshness.py",
            "tests/unit/test_gpu_sharing_sample_expiry.py",
        ),
        "laya_annotation_contracts": (
            "tests/test_desktop_laya_annotation.py",
            "tests/test_laya_operator_annotation_auth.py",
            "tests/test_laya_decision_input_mutability_regression.py",
        ),
        "desktop_release_staging": ("tests/test_desktop_release_stage_atomic.py",),
        "model_lifecycle": (
            "tests/test_desktop_model_lifecycle_outcomes.py",
            "tests/test_retired_model_http_route.py",
            "tests/test_client_model_delivery.py",
        ),
    }
    for name, selectors in expected.items():
        assert candidate_check.CHECKS[name] == selectors


def test_freshness_recovery_and_pagination_selectors():
    expected = {
        "home_activity_freshness": ("tests/unit/test_home_activity_freshness.py",),
        "rag_source_recovery": (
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
    }
    for name, selectors in expected.items():
        assert candidate_check.CHECKS[name] == selectors


def test_candidate_checks_include_release_search_and_configuration_contracts():
    assert "tests/test_search_count_projection.py" in candidate_check.CHECKS["search_provenance"]
    assert "tests/test_search_response_provenance.py" in candidate_check.CHECKS["search_provenance"]
    assert "tests/test_project_config_write.py" in candidate_check.CHECKS["project_configuration"]
    assert "tests/test_release_hygiene_diagnostics.py" in candidate_check.CHECKS["release_contracts"]
    assert "tests/test_audit_critical_coverage_contract.py" in candidate_check.CHECKS["release_contracts"]
    assert "tests/test_release_candidate_status.py" in candidate_check.CHECKS["release_contracts"]
    assert "tests/test_install_bootstrap.py" in candidate_check.CHECKS["release_contracts"]
    assert "tests/test_release_assets_root_policy.py" in candidate_check.CHECKS["release_contracts"]
    assert "tests/test_release_setup_copy_failure_rollback.py" in candidate_check.CHECKS["release_contracts"]
    assert "tests/test_preprocess_watcher_recovery.py" in candidate_check.CHECKS["deterministic_preprocessing"]
    assert "tests/test_agent_diagnostic_surface.py" in candidate_check.CHECKS["diagnostics"]
    assert "tests/test_candidate_check.py" in candidate_check.CHECKS["release_candidate_identity"]
    assert "tests/test_release_candidate_identity.py" in candidate_check.CHECKS["release_candidate_identity"]
    assert "tests/test_models_resident_benchmark_behavior.py" in candidate_check.CHECKS["qualification"]
    assert "tests/test_resident_vision_prepare.py" in candidate_check.CHECKS["qualification"]
    assert "tests/unit/test_feature_manifest_not_dispatch_gate.py::test_missing_green_evaluation_manifest_does_not_disable_configured_model_routes" in candidate_check.CHECKS["qualification"]
    assert "tests/unit/test_feature_status_evidence.py::test_missing_task_qualification_does_not_disable_configured_model_actions" in candidate_check.CHECKS["qualification"]
    assert "tests/unit/test_mcp_status_adapter_capabilities.py::test_advisory_status_omits_qualification_fields_when_no_quality_gate" in candidate_check.CHECKS["qualification"]
    assert "tests/acceptance/test_preprocess_cross_surface_lifecycle.py" in candidate_check.CHECKS["project_transport_lifecycle"]
    assert "tests/test_native_fallback_loopback.py" in candidate_check.CHECKS["transport_reranker"]
    assert "tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_session_briefing_forwards_scope_and_selection" in candidate_check.CHECKS["execution"]
    assert "tests/test_agent_task_budget_increase.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/acceptance/test_ollama_business_loopback.py::test_ollama_metadata_and_chat_cross_http_boundary" in candidate_check.CHECKS["ollama_native_identity"]
    assert "tests/test_laya_decisions.py::test_direct_decision_input_construction_uses_validation_and_redaction" in candidate_check.CHECKS["laya"]
    assert "tests/test_laya_decisions.py::test_direct_decision_input_construction_rejects_untyped_state" in candidate_check.CHECKS["laya"]
    assert "tests/test_laya_decisions.py" not in candidate_check.CHECKS["laya"]


def test_evidence_and_source_bounds_covers_each_contract_once():
    assert candidate_check.CHECKS["evidence_and_source_bounds"] == (
        "tests/unit/test_evidence_merge.py",
        "tests/unit/test_source_outline.py",
        "tests/test_audit_acceptance_truth.py",
        "tests/test_mcp_search_budget_provenance.py",
    )


def test_status_and_qualification_selects_only_offline_regressions():
    assert candidate_check.CHECKS["status_and_qualification"] == (
        "tests/test_task_qualification_restart_selection.py",
        "tests/unit/test_brief_status_authority.py",
        "tests/unit/test_preprocess_qualification_comparison.py",
        "tests/test_task_qualification.py::test_persist_insufficient_evidence_keeps_registry_unchanged",
        "tests/test_task_qualification.py::test_persist_short_verified_failure_still_revokes_route",
    )


def test_checkpoint_and_lifecycle_selectors_match_platform():
    import os

    selectors = candidate_check.CHECKS["checkpoint_and_lifecycle"]
    expected = {
        "tests/test_http_checkpoint_cas.py",
        "tests/test_mcp_checkpoint_replay.py",
        "tests/test_mcp_task_idempotent_retry_http_acceptance.py",
        "tests/test_agent_task_query.py::test_opencode_cached_fence_expiry",
        "tests/test_agent_task_query.py::test_opencode_mcp_reclaims_expired_cached_attempt_fence",
        "tests/test_rag_golden_lifecycle.py",
    }
    if os.name == "nt":
        expected.add("tests/test_project_junction_status.py")
    assert set(selectors) == expected
    assert len(selectors) == len(expected)


def test_scoped_identity_ignores_only_unselected_files(tmp_path):
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    for name in ("selected.py", "other.py"):
        (tmp_path / name).write_text("initial", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "initial")
    selected = ("selected.py",)
    scoped = candidate_check.candidate_identity(tmp_path, scope_paths=selected)
    full = candidate_check.candidate_identity(tmp_path)
    (tmp_path / "other.py").write_text("changed", encoding="utf-8")
    (tmp_path / "new.py").write_text("new", encoding="utf-8")
    assert candidate_check.candidate_identity(tmp_path, scope_paths=selected) == scoped
    assert candidate_check.candidate_identity(tmp_path) != full
    (tmp_path / "selected.py").write_text("changed", encoding="utf-8")
    assert candidate_check.candidate_identity(tmp_path, scope_paths=selected) != scoped
    git("add", "selected.py")
    assert candidate_check.candidate_identity(tmp_path, scope_paths=selected) != scoped
    with pytest.raises(ValueError):
        candidate_check.candidate_identity(tmp_path, scope_paths=("missing.py",))
    with pytest.raises(ValueError):
        candidate_check.candidate_identity(tmp_path, scope_paths=("../outside.py",))


def test_scoped_receipt_cannot_satisfy_full_gate(tmp_path, monkeypatch):
    result = _successful_receipt_result()
    paths = candidate_check._scope_for_checks(["knowledge"], ["src/example.py"])
    assert {"tools/checkout_source.py", "tools/__init__.py", "tests/conftest.py", "pyproject.toml"} <= set(paths)
    result["candidate"].update(scope="explicit-git-visible-files", scope_paths=list(paths))
    result["evidence_scope"] = "scoped_local_focused_checks"
    receipt = {"schema_version": 3, "result": result}
    assert candidate_check.validate_scoped_candidate_receipt(receipt) == result
    with pytest.raises(ValueError):
        candidate_check.validate_candidate_receipt(receipt)
    root = tmp_path / "checkout"
    root.mkdir()
    path = tmp_path / "receipt.json"
    candidate_check.write_candidate_receipt(path, root, result)
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda root, scope_paths: result["candidate_after"])
    assert candidate_check.verify_candidate_receipt(path, root, scope_paths=["src/example.py"])["success"]
    with pytest.raises(ValueError):
        candidate_check.verify_candidate_receipt(path, root)
    with pytest.raises(ValueError):
        candidate_check.verify_candidate_receipt(path, root, scope_paths=["src/other.py"])
    result["candidate"]["scope_paths"] = ["src/example.py"]
    with pytest.raises(ValueError):
        candidate_check.validate_scoped_candidate_receipt(receipt)


def test_concurrent_mutation_selectors():
    assert candidate_check.CHECKS["concurrent_mutation_contracts"] == (
        "tests/test_plan_concurrent_edit_regression.py",
        "tests/test_settings_concurrent_http_acceptance.py",
    )


def test_latest_restart_and_source_regression_selectors():
    expected = {
        "deterministic_preprocessing": "tests/unit/test_hot_query_source_verification.py",
        "telemetry_reopen": "tests/unit/test_mcp_retry_telemetry_reopen.py",
        "project_transport_lifecycle": "tests/acceptance/test_http_project_lifecycle_restart.py",
        "status_and_qualification": "tests/test_task_qualification_restart_selection.py",
        "concurrent_mutation_contracts": "tests/test_plan_concurrent_edit_regression.py",
    }
    for name, selector in expected.items():
        assert selector in candidate_check.CHECKS[name]
    assert "tests/test_settings_concurrent_http_acceptance.py" in candidate_check.CHECKS["concurrent_mutation_contracts"]
    assert "tests/test_client_model_delivery.py" in candidate_check.CHECKS["model_lifecycle"]


def test_latest_lifecycle_and_drift_selectors():
    expected = {
        "rag_source_recovery": (
            "tests/test_rag_lexical_lifecycle.py",
        ),
        "ollama_native_identity": (
            "tests/test_process_utils_startup_cleanup_regression.py",
        ),
        "git_change_evidence": (
            "tests/test_change_commit_execution.py",
            "tests/test_split_changes_status_drift.py",
        ),
        "project_configuration": (
            "tests/test_settings_agent_sync_http_acceptance.py",
            "tests/test_settings_persistence_http_acceptance.py",
            "tests/test_settings_refresh_recovery_http_acceptance.py",
        ),
        "release_contracts": (
            "tests/test_release_assets_ancestor_escape_acceptance.py",
        ),
    }
    for group, paths in expected.items():
        selected = {selector.split("::", 1)[0] for selector in candidate_check.CHECKS[group]}
        assert set(paths).issubset(selected)


def test_latest_restart_and_producer_selectors():
    expected = {
        "project_transport_lifecycle": "tests/acceptance/test_http_project_unregister_restart.py",
        "execution_budget": "tests/unit/test_scheduler_capacity_restart_fence.py",
        "task_checkpoint_reopen": "tests/test_receipt_timestamp_ambiguity_regression.py",
        "qualification": "tests/test_task_qualification_producer_routing.py",
        "inventory_and_probes": "tests/test_pipeline_performance_probe.py",
    }
    for group, path in expected.items():
        assert path in candidate_check.CHECKS[group]


def test_search_snapshot_and_recovery_selectors():
    expected = {
        "search_provenance": (
            "tests/test_search_pagination_budget_acceptance.py",
            "tests/test_search_snapshot.py",
        ),
        "rag_source_recovery": (
            "tests/unit/test_rag_disabled_embedding_route.py",
            "tests/test_managed_structural_search.py",
        ),
        "deterministic_preprocessing": (
            "tests/unit/test_preprocess_hash_replacement.py",
        ),
    }
    for group, paths in expected.items():
        selected = {selector.split("::", 1)[0] for selector in candidate_check.CHECKS[group]}
        assert set(paths).issubset(selected)


def test_nested_execution_budget_selectors():
    selected = candidate_check.CHECKS["execution_budget"]
    assert "tests/test_nested_execution_admission_budget.py" in selected
    assert "tests/test_nested_request_budget_limits.py" in selected


def test_failure_diagnostics_are_opt_in_bounded_and_exclusive(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda *_args, **_kwargs: {"sha256": "same"})
    monkeypatch.setattr(candidate_check, "CHECKS", {f"check{i}": ("tests/test_example.py",) for i in range(10)})

    def run(*_args, stdout, **_kwargs):
        stdout.write(b"x" * (candidate_check.MAX_DIAGNOSTIC_TAIL_BYTES + 20) + b"private traceback")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    ordinary = candidate_check.run_candidate_checks(root, ["check0"])
    assert "private traceback" not in str(ordinary)
    failures = []
    result = candidate_check.run_candidate_checks(root, list(candidate_check.CHECKS), failure_diagnostics=failures)
    assert "private traceback" not in str(result)
    assert len(failures) == candidate_check.MAX_DIAGNOSTIC_CHECKS
    assert all(f["tail_truncated"] and f["output_tail"].endswith("private traceback") for f in failures)
    assert all(len(f["output_tail"]) == candidate_check.MAX_DIAGNOSTIC_TAIL_BYTES for f in failures)
    assert failures[0]["output_sha256"] == result["checks"][0]["output_sha256"]
    destination = tmp_path / "failure.json"
    candidate_check.write_failure_diagnostics(destination, root, failures)
    import json
    assert json.loads(destination.read_text(encoding="utf-8"))["failures"] == failures
    with pytest.raises(FileExistsError):
        candidate_check.write_failure_diagnostics(destination, root, failures)
    with pytest.raises(ValueError):
        candidate_check.write_failure_diagnostics(root / "failure.json", root, failures)
    with pytest.raises(ValueError):
        candidate_check.write_failure_diagnostics(candidate_check.Path("relative.json"), root, failures)


def test_latest_recovery_privacy_and_publication_selectors():
    expected = {
        "diagnostics": (
            "tests/unit/test_sqlite_contention_recovery.py",
            "tests/test_browser_bridge_capture_failure_privacy.py",
        ),
        "rag_source_recovery": (
            "tests/unit/test_rag_fts_status.py",
        ),
        "laya": (
            "tests/test_laya_split_publication.py",
        ),
        "release_contracts": (
            "tests/test_package_artifact_parity.py",
            "tests/test_config_recovery_cli.py",
        ),
        "business_evidence": (
            "tests/unit/test_business_writer_failure_codes.py",
        ),
    }
    for group, paths in expected.items():
        selected = {selector.split("::", 1)[0] for selector in candidate_check.CHECKS[group]}
        assert set(paths).issubset(selected)


def _successful_receipt_result():
    identity = {"head": "a" * 40, "sha256": "b" * 64}
    return {
        "success": True,
        "candidate": {**identity, "unchanged": True, "scope": "git-index-and-physical-visible-content"},
        "candidate_after": identity,
        "changed_path_count": 0, "changed_paths": [], "changed_paths_truncated": False,
        "evidence_scope": "local_focused_checks",
        "checks": [{"check": "knowledge", "status": "passed", "exit_code": 0,
                    "output_sha256": "c" * 64, "output_bytes": 10,
                    "test_counts": {"passed": 1, "skipped": 0, "failed": 0, "errors": 0}}],
    }


def test_local_receipt_requires_unchanged_candidate_and_new_external_file(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    receipt = tmp_path / "receipt.json"
    result = _successful_receipt_result()
    with pytest.raises(ValueError, match="outside"):
        candidate_check.write_candidate_receipt(root / "receipt.json", root, result)
    candidate_check.write_candidate_receipt(receipt, root, result)
    original = receipt.read_bytes()
    with pytest.raises(FileExistsError):
        candidate_check.write_candidate_receipt(receipt, root, result)
    assert receipt.read_bytes() == original
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _: result["candidate_after"])
    verified = candidate_check.verify_candidate_receipt(receipt, root)
    assert verified["success"] and verified["authenticated"] is False
    missing = candidate_check.verify_candidate_receipt(receipt, root, ("knowledge", "migration"))
    assert missing["success"] is False and missing["missing_checks"] == ["migration"]
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _: {"head": "a" * 40, "sha256": "d" * 64})
    assert candidate_check.verify_candidate_receipt(receipt, root)["success"] is False


@pytest.mark.parametrize("change", ["failed", "changed", "duplicate", "unknown", "bad_hash"])
def test_local_receipt_rejects_invalid_evidence(tmp_path, change):
    result = _successful_receipt_result()
    if change == "failed":
        result["checks"][0]["exit_code"] = 1
    elif change == "changed":
        result["candidate"]["unchanged"] = False
    elif change == "duplicate":
        result["checks"].append(result["checks"][0])
    elif change == "unknown":
        result["checks"][0]["check"] = []
    else:
        result["candidate_after"]["sha256"] = "invalid"
    with pytest.raises(ValueError):
        candidate_check.validate_candidate_receipt({"schema_version": 2, "result": result})


def test_candidate_check_rejects_all_skipped_and_missing_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda *_args, **_kwargs: {"sha256": "same"})

    def run(command, **_kwargs):
        from pathlib import Path

        report = Path(next(arg.split("=", 1)[1] for arg in command if arg.startswith("--junitxml=")))
        report.write_text('<testsuites><testsuite><testcase><skipped /></testcase></testsuite></testsuites>',
                          encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert not result["success"]
    assert result["checks"][0]["status"] == "no_tests_executed"
    assert result["checks"][0]["test_counts"]["skipped"] == 1
    monkeypatch.setattr(candidate_check.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0))
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["checks"][0]["status"] == "report_unavailable"
    assert not result["success"]


def test_candidate_check_requires_each_selector_and_clears_ambient_options(tmp_path, monkeypatch):
    from pathlib import Path

    selectors = ("tests/test_alpha.py::test_one", "tests/test_beta.py")
    monkeypatch.setitem(candidate_check.CHECKS, "coverage_probe", selectors)
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k test_one")
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda *_args, **_kwargs: {"sha256": "same"})

    def run(command, *, env, **_kwargs):
        assert "PYTEST_ADDOPTS" not in env
        assert "addopts=" in command
        report = Path(next(arg.split("=", 1)[1] for arg in command if arg.startswith("--junitxml=")))
        report.write_text('<testsuite><testcase classname="tests.test_alpha" name="test_one" />'
                          '<testcase classname="tests.test_beta" name="test_two"><skipped /></testcase>'
                          '</testsuite>', encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    result = candidate_check.run_candidate_checks(tmp_path, ["coverage_probe"])
    assert not result["success"]
    assert result["checks"][0]["status"] == "incomplete_selector_coverage"


def test_candidate_checks_pin_checkout_before_desktop_import(monkeypatch):
    selectors = (
        "tests/test_desktop_control.py::test_async_job_safe_retry_uses_selected_root_and_requires_confirmation",
        "tests/unit/test_rag_integrity_safe_open.py::test_integrity_content_check_fails_closed_when_open_is_rejected",
    )
    monkeypatch.setitem(candidate_check.CHECKS, "source_binding", selectors)
    identity = {"head": "test", "sha256": "same", "file_fingerprints": {}, "index_entries": {}}
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda *_args, **_kwargs: identity)
    result = candidate_check.run_candidate_checks(candidate_check.ROOT, ["source_binding"])
    assert result["success"], result["checks"]


def test_focused_checks_include_search_and_project_journeys():
    expected = {
        "agent_reads": {"tests/test_exact_search_performance_probe.py",
                        "tests/unit/test_exact_search_count_contract.py"},
        "registered_lifecycle": {"tests/test_preprocess_rag_lexical_integration.py"},
        "project_transport_lifecycle": {"tests/test_project_restart_journey.py",
                                        "tests/test_project_rag_workflow_acceptance.py"},
    }
    for name, selectors in expected.items():
        assert selectors.issubset(candidate_check.CHECKS[name])


def test_candidate_checks_include_cross_module_recovery_and_safety_regressions():
    expected = {
        "registered_lifecycle": {"tests/test_rag_atomic_rescan.py", "tests/unit/test_rag_integrity_safe_open.py"},
        "transport_reranker": {"tests/test_owned_cleanup_heartbeat.py", "tests/test_rag_reranker_uncertainty.py",
                               "tests/test_reranker_idle_reclaim.py"},
        "diagnostics": {"tests/test_home_overview_http_journey.py", "tests/unit/test_telemetry_reset_failure.py",
                        "tests/unit/test_telemetry_reset_serialization.py"},
        "laya": {"tests/test_laya_label_event_binding.py", "tests/test_laya_snapshot_all_split_integrity.py"},
        "project_transport_lifecycle": {"tests/test_project_lifecycle_journey.py"},
        "project_configuration": {"tests/test_project_workspace_initialization.py", "tests/test_project_policy_restart.py"},
        "qualification": {"tests/test_prepared_benchmark_runtime.py"},
        "execution_budget": {"tests/test_scheduler_worker_cancellation.py", "tests/test_cli_mode_validation.py"},
        "wire_and_evidence_regressions": {"tests/test_http_json_depth.py"},
        "ollama_native_identity": {"tests/test_windows_model_digest.py", "tests/test_auxiliary_startup_cleanup.py"},
    }
    for group, paths in expected.items():
        assert paths.issubset({selector.split("::", 1)[0] for selector in candidate_check.CHECKS[group]})


def test_qualification_checks_include_magnitude_contracts():
    selected = candidate_check.CHECKS["qualification"]
    assert {
        "tests/test_magnitude_qualification_deadlines.py",
        "tests/test_magnitude_benchmark_scheduler.py",
        "tests/test_magnitude_benchmark_owned_identity.py",
        "tests/test_magnitude_benchmark_payload.py",
        "tests/test_magnitude_benchmark_preverification.py",
    }.issubset(selected)


def test_selector_coverage_rejects_missing_ambiguous_and_accepts_parameterized(tmp_path):
    report = tmp_path / "report.xml"
    report.write_text('<testsuite><testcase classname="tests.test_alpha.C" name="test_one[1]" />'
                      '<testcase classname="tests.test_alpha.C" name="test_one[2]" />'
                      '</testsuite>', encoding="utf-8")
    selector = "tests/test_alpha.py::C::test_one"
    assert candidate_check._selector_coverage(report, (selector,))
    assert not candidate_check._selector_coverage(report, (selector, "tests/test_beta.py"))
    assert not candidate_check._selector_coverage(report, (selector, "tests/test_alpha.py"))
    report.write_text('<testsuite><testcase classname="tests.test_alpha.C" name="test_one" />'
                      '<testcase classname="tests.test_alpha.C" name="test_one" /></testsuite>',
                      encoding="utf-8")
    assert not candidate_check._selector_coverage(report, (selector,))


def test_candidate_check_reports_selected_node_failure_without_parameters():
    selected = candidate_check.CHECKS["project_transport_lifecycle"]
    tail = (b"FAILED tests/test_preprocess_unregister_fence.py::"
            b"test_step_recovery_cannot_clear_a_new_checkpoint[False] - error\n"
            b"FAILED tests/unrelated.py::test_other - error\n")
    assert candidate_check._failure_locations(tail, selected) == [
        "tests/test_preprocess_unregister_fence.py::test_step_recovery_cannot_clear_a_new_checkpoint"
    ]


def test_candidate_checks_include_reachability_and_paired_evidence():
    assert "tests/unit/test_reachability_analysis.py" in candidate_check.CHECKS["reachability"]
    assert "tests/unit/test_reachability_traversal.py" in candidate_check.CHECKS["reachability"]
    assert any("test_historical_corpus_pins_deleted_evidence_to_base" in path
               for path in candidate_check.CHECKS["git_change_evidence"])
    assert any("test_paired_benchmark_refuses_estimated_or_inconsistent_usage" in path
               for path in candidate_check.CHECKS["git_change_evidence"])


def test_candidate_checks_include_current_budget_and_laya_regressions():
    assert "tests/unit/test_plan_catalog_continuation.py" in candidate_check.CHECKS["all_projects_wire"]
    assert "tests/test_registered_catalog_http_mcp.py" in candidate_check.CHECKS["all_projects_wire"]
    assert "tests/unit/test_evaluate_business_evidence.py" in candidate_check.CHECKS["business_evidence"]
    assert any("test_publication_deduplicates_processes_only_at_same_source_location" in path
               for path in candidate_check.CHECKS["business_evidence"])
    assert any("test_rule_candidates_preserve_identical_guards_at_distinct_lines" in path
               for path in candidate_check.CHECKS["business_evidence"])
    assert "tests/unit/test_basalt_change_identity.py" in candidate_check.CHECKS["basalt_identity"]
    assert "tests/unit/test_basalt_switch_identity.py" in candidate_check.CHECKS["basalt_identity"]
    assert any("test_light_live_http_preserves_passive_project_inventory" in path
               for path in candidate_check.CHECKS["project_status"])
    assert any("test_passive_metadata_never_creates_owner_or_waits_for_route_lock" in path
               for path in candidate_check.CHECKS["project_status"])
    assert any("test_passive_metadata_requires_existing_exact_binding_without_mutation" in path
               for path in candidate_check.CHECKS["project_status"])
    assert "tests/unit/test_prewarm_retired_model.py" in candidate_check.CHECKS["ollama_native_identity"]
    assert "tests/unit/test_retired_model_pull.py" in candidate_check.CHECKS["ollama_native_identity"]
    assert "tests/test_request_budget.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/test_generation_execution_policy.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/test_review_claim_grounding.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/test_laya_evaluation_policy.py" in candidate_check.CHECKS["laya"]
    assert "tests/test_business_logic_export.py" in candidate_check.CHECKS["knowledge"]
    assert "tests/test_desktop_diagnostics_roundtrip.py" in candidate_check.CHECKS["diagnostics"]
    assert "tests/test_diagnostics_http_roundtrip.py" in candidate_check.CHECKS["diagnostics"]
    assert "tests/unit/test_diagnostics_import.py" in candidate_check.CHECKS["diagnostics"]
    assert "tests/test_diagnostics_real_http_export.py" in candidate_check.CHECKS["diagnostics"]


def test_candidate_check_rejects_changed_candidate(tmp_path, monkeypatch):
    identities = iter([
        {"head": "a", "sha256": "first", "file_fingerprints": {"docs/before.md": "1"}, "index_entries": {}},
        {"head": "a", "sha256": "second", "file_fingerprints": {"docs/after.md": "2"}, "index_entries": {}},
    ])
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _root, **_kwargs: next(identities))

    def run(command, *, cwd, env, stdout, stderr, timeout):
        assert cwd == tmp_path.resolve() and timeout == 600
        assert command[1] == "-c" and command[3] == "-q"
        assert "bind_checkout_source(Path.cwd())" in command[2]
        assert command[2].index("import local_ai_hub") < command[2].index("import pytest")
        stdout.write(b"passed")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    monkeypatch.setattr(candidate_check, "_test_counts", lambda _report: {
        "passed": 1, "skipped": 0, "failed": 0, "errors": 0,
    })
    monkeypatch.setattr(candidate_check, "_selector_coverage", lambda *_args: True)
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["success"] is False and result["candidate"]["unchanged"] is False
    assert result["candidate"]["sha256"] == "first"
    assert result["candidate_after"] == {"head": "a", "sha256": "second"}
    assert result["changed_path_count"] == 2
    assert result["changed_paths"] == ["docs/after.md", "docs/before.md"]
    assert result["checks"][0]["status"] == "passed"
    assert result["checks"][0]["output_bytes"] == 6


def test_candidate_check_bounds_changed_paths_and_omits_file_fingerprints(tmp_path, monkeypatch):
    before_files = {f"before/{i:02}.md": str(i) for i in range(25)}
    after_files = {f"after/{i:02}.md": str(i) for i in range(25)}
    identities = iter([
        {"head": "a", "sha256": "first", "file_fingerprints": before_files, "index_entries": {}},
        {"head": "a", "sha256": "second", "file_fingerprints": after_files, "index_entries": {}},
    ])
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _root, **_kwargs: next(identities))
    monkeypatch.setattr(candidate_check.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0))

    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])

    assert result["changed_path_count"] == 50
    assert len(result["changed_paths"]) == candidate_check.MAX_CHANGED_PATHS
    assert result["changed_paths_truncated"] is True
    assert "file_fingerprints" not in result["candidate"]
    assert "file_fingerprints" not in result["candidate_after"]


def test_candidate_check_reports_bounded_identity_failure(tmp_path, monkeypatch):
    calls = 0

    def identity(root, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"head": "a", "sha256": "first"}
        raise FileNotFoundError(2, "missing", str(root / "src" / "changed.py"))

    monkeypatch.setattr(candidate_check, "candidate_identity", identity)
    monkeypatch.setattr(candidate_check.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0))
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["success"] is False
    assert result["candidate_after"] is None
    assert result["candidate_after_error"] == {"type": "FileNotFoundError", "path": "src/changed.py"}
    assert candidate_check._identity_error(ValueError("candidate file link is unsupported: private/path"), tmp_path) == {
        "type": "ValueError", "reason": "candidate file link is unsupported",
    }
    assert candidate_check._identity_error(ValueError("candidate file changed during hashing"), tmp_path) == {
        "type": "ValueError", "reason": "candidate file changed during hashing",
    }
    assert candidate_check._identity_error(FileNotFoundError(2, "missing", str(tmp_path.parent / "private")), tmp_path) == {
        "type": "FileNotFoundError",
    }


def test_failed_check_reports_only_selected_test_names(tmp_path, monkeypatch):
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda *_args, **_kwargs: {"sha256": "same"})

    def run(*args, stdout, **kwargs):
        stdout.write(b"FAILED tests/other.py::test_other\n")
        stdout.write(b"FAILED tests\\test_preprocessing_enrichment.py::test_rule[private value] - detail\r\n")
        stdout.write(b"FAILED tests/test_preprocessing_enrichment.py::test_rule[another]\n")
        stdout.write(b"ERROR tests/test_business_logic_acceptance.py - private detail\n")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["success"] is False
    assert result["checks"][0]["failure_locations"] == [
        "tests/test_preprocessing_enrichment.py::test_rule", "tests/test_business_logic_acceptance.py",
    ]
    assert "private" not in str(result)


@pytest.mark.parametrize("names", [[], ["unknown"], ["laya", "laya"]])
def test_candidate_check_requires_distinct_named_checks(tmp_path, names):
    with pytest.raises(ValueError):
        candidate_check.run_candidate_checks(tmp_path, names)
