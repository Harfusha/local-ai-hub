# Reconciliation of plan tasks

## V4 acceptance evidence map

Source scenarios are [V4-E01–E18](superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md).
The following links identify source-level checks and remaining acceptance.
References alone do not certify a current candidate. The existing
`plan_git_first_project_intelligence_v4` tasks remain authoritative.

| Requirement | Source checks under `tests/` | Remaining acceptance |
|---|---|---|
| V4-E01 | `test_e2e_git_first_agent_os.py`, `test_preprocessing_enrichment.py` | Full ordinary workflow on installed candidate |
| V4-E02 | `test_e2e_git_first_agent_os.py`, `test_agent_state_projection_rebuild.py` | Installed cross-clone transfer |
| V4-E03 | `test_repo_knowledge_management.py` | Shallow history and missing artifacts on target host |
| V4-E04 | `test_e2e_git_first_agent_os.py`, `test_agent_task_cas.py` | Independent offline users and host permissions |
| V4-E05 | `test_agent_state_projection_rebuild.py`, `test_preprocessing_enrichment.py` | Complete affected-set and receipt lifecycle together |
| V4-E06 | `test_agent_state_projection_rebuild.py`, `test_repo_knowledge_discovery.py` | Current installed rebuild and rejection workflow |
| V4-E07 | `test_agent_state_projection_rebuild.py`, `test_pr9_business_acceptance_http.py` | External editor and asynchronous host handoff |
| V4-E08 | `test_agent_state_projection_rebuild.py`, `test_agent_task_cas.py` | Full disk/readonly interruption on target filesystem |
| V4-E09 | `test_agent_state_migrations.py`, `test_agent_state_migrations_root.py` | Installed interrupted migration and restart |
| V4-E10 | `test_repo_project_tasks.py`, `test_agent_task_cas.py` | Forged proof and stale waiver across hosts |
| V4-E11 | `test_repo_knowledge_quality.py`, `test_repo_project_incidents.py` | Real detector, human review and fix in one run |
| V4-E12 | `test_repo_knowledge.py` | Cosmetic and payment changes select different context |
| V4-E13 | `test_repo_project_memory.py`, `test_repo_project_incidents.py` | Installed trust, privacy and publication boundaries |
| V4-E14 | `test_pr9_business_acceptance_http.py`, `test_business_logic_acceptance.py`, `test_business_scan_refresh.py` | Bilingual cross-interface and headless host acceptance |
| V4-E15 | `test_preprocessing_enrichment.py` | Combined unavailable backends and network on target |
| V4-E16 | `test_repo_knowledge_discovery.py`, `test_business_scan_refresh.py` | Large-scale no-op latency and Git churn measurement |
| V4-E17 | `test_agent_state_projection_rebuild.py`, `test_repo_project_memory.py` | Full trust and lineage matrix on independent hosts |
| V4-E18 | `test_business_logic_acceptance.py` | Independently reviewed curated/private dataset acceptance |

Representative test anchors, in requirement order, are listed below. Each
tests a subset of its scenario. The named files above contain the full tests.

| Requirement | Test anchor |
|---|---|
| V4-E01 | `test_e2e_ups_01_real_clone_shares_business_records_plans_findings_and_tasks` |
| V4-E02 | `test_same_project_projection_survives_checkout_relocation` |
| V4-E03 | `test_handoff_resume_requires_matching_source_dependencies` |
| V4-E04 | `test_e2e_ups_13_offline_clones_publish_and_later_detect_competing_attempts` |
| V4-E05 | `test_project_business_logic_is_not_persisted_if_source_changes_during_synthesis` |
| V4-E06 | `test_rebuild_removes_deleted_canonical_records_without_touching_other_projects` |
| V4-E07 | `test_old_task_attempt_cannot_write_after_head_changes` |
| V4-E08 | `test_local_checkpoint_recovers_after_git_projection_write_fails` |
| V4-E09 | `test_one_time_memory_migration_maps_repository_and_task_scopes` |
| V4-E10 | `test_canonical_task_rejects_malformed_historical_verification` |
| V4-E11 | `test_stale_knowledge_creates_remediation_candidate_not_completion` |
| V4-E12 | `test_cosmetic_change_stays_compact_and_payment_change_gets_business_context` |
| V4-E13 | `test_memory_rejects_private_data_in_realistic_value_content` |
| V4-E14 | `test_real_http_publish_rebuild_and_read_business_state` |
| V4-E15 | `test_project_business_inventory_includes_source_guards_without_model` |
| V4-E16 | `test_source_scan_resumes_file_after_worker_restart_and_digest_change` |
| V4-E17 | `test_linked_worktree_reads_same_canonical_project_task` |
| V4-E18 | `test_review_and_coverage_fail_closed` |

Current checkout check `test_e2e_git_first_agent_os.py`,
`test_pr9_business_acceptance_http.py`, `test_agent_state_projection_rebuild.py`
and `test_agent_task_cas.py` passed 48/48. The dirty checkout changed during
this work, so this is focused source-test evidence without a stable candidate
receipt. The remaining files and installed scenarios are not covered by that run.

## Source-task crosswalk verification (2026-12-20)

The 23 source-task links in the acceptance crosswalk were checked individually
through `plan_board_view` using both plan ID and exact task ID. All 23 returned
the recorded status. The two `task_gci_audit_and_architecture` entries belong
to different plans and remain separate. The check confirms link identity and
board status. It does not establish acceptance of the linked requirements.
Plan revisions change as work proceeds, so the inventory below remains a dated
snapshot. The canonical plan continues to track current acceptance.

## Live inventory checkpoint (2026-12-20)

The supported plan API returned 45 plans and 202 of 202 tasks. All task pages
matched the plan revisions from the inventory. Plan lifecycles were 19 active,
11 completed, 7 archived and 8 draft. Task statuses were 13 blocked, 51 in
progress, 11 planned, 1 cancelled, 86 done and 40 completed. These are board
states. They do not prove the acceptance requirements have passed.

The duplicated task IDs are `task_gci_audit_and_architecture` in
`plan_7022c137eeae` and `plan_git_change_intelligence`, and `task_verify` in
`plan_managed_autoupdates` and `plan_sqlite_unify_and_performance_20261108`.
Use the plan ID with each task ID when updating or verifying a task.

| Plan | Revision | Tasks and statuses |
| --- | --- | --- |
| `plan_382d8377f040` | `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf` | `task_fp4_inventory` (blocked) |
| `plan_39c6482fb93b` | `f1fdd300561e2b48c0e866125f957f6b659bcdeaab4250def1431925a0ef7611` | `task_full_reinstall` (completed), `task_installer_wizard` (completed), `task_recovery_docs` (completed), `task_state_migration` (completed), `task_validation` (completed) |
| `plan_3a1fdfc49ddf` | `2b43da03a23cf75e559c70d603f645bfedfdf484162373d4cdb7c5d46cd9d1d7` | `task_endpoint_reliability_audit` (blocked) |
| `plan_4eaec0889497` | `bf23fc243d1e794ad17e4fac97a639f2249805590139fb130139878f2722141f` | `task_preprocessing_audit` (done) |
| `plan_4fc62af31642` | `cf88623bbdc736587b3591293a078da62b3a5b3dc1c3483c9a5f934306f5bb8e` | `task_endpoint_routing` (blocked), `task_opencode_max_integration` (blocked) |
| `plan_537b2483a0ca` | `71676a09c7d1b7ff19ee6e6d155c5e5a89486bf7960795f4c3675f2cbb5aa0ff` | `task_exclusive_preprocessing` (done) |
| `plan_5edb272644b5` | `58d5a0ea75a95ba789701bffee218d52703d9879634ecf44bb16bfd53d62b8e4` | `task_laya_advisory` (in_progress), `task_laya_evaluation` (in_progress), `task_laya_evidence` (in_progress), `task_laya_export` (in_progress), `task_laya_foundation` (in_progress), `task_laya_shadow` (in_progress) |
| `plan_7022c137eeae` | `c4183f789e0381a3bf38eae71331aadf6940b93d72d602df743ba715e69e4398` | `task_gci_audit_and_architecture` (in_progress) |
| `plan_764751f56a60` | `bb838d31fc9ca6c9e4d8c252122b6d50f5a9aa558db302e5ddabc8d95d8deb86` | `task_pr9_complete` (in_progress) |
| `plan_8a8d211b8ccc` | `73ed45fd61da067dfb3953251b3524a8c29ee0254a5a6f78939f6d50d39af651` | `task_hub_002` (blocked), `task_hub_001` (done), `task_hub_005` (done), `task_hub_006` (done), `task_hub_008` (in_progress), `task_hub_007` (done), `task_hub_009` (done), `task_hub_010` (done), `task_hub_011` (done), `task_hub_012` (done), `task_hub_013` (done), `task_hub_014` (done), `task_hub_015` (done), `task_hub_016` (done), `task_hub_017` (done), `task_hub_018` (done), `task_hub_019` (done), `task_hub_020` (done), `task_hub_021` (done), `task_hub_022` (done), `task_hub_023` (done), `task_hub_024` (done), `task_hub_025` (done), `task_hub_026` (done), `task_hub_027` (done), `task_hub_028` (done), `task_roadmap_001_030` (blocked), `task_hub_029` (done) |
| `plan_951fb1e76b30` | `300c4e2d71e938d3c2316cc14d65f487516b67a1ced8f0d0033a9bf95359c171` | `task_browser` (blocked), `task_embeddings` (blocked), `task_installer` (done), `task_retrieval` (done) |
| `plan_a169449339bc` | `2ed98cb88b9df85379c5b64a5b7ffea1175c528d56884c0e1f359ed9614d4bf6` | `task_export_diagnostics` (in_progress) |
| `plan_a543955bee5d` | `921fc1e2cc691fc85c4e6af6d89e8063f9cd1dcad6ec714efb1a7e3d16e06746` | `task_install` (planned), `task_contracts` (in_progress), `task_p0` (in_progress), `task_p1` (in_progress), `task_quality` (planned), `task_ui` (planned) |
| `plan_ad8164af4995` | `85fcdd6e7e23bc8245c5a07015b21e75891018f79a122ea3addc5a0386f68768` | `task_crossvendor_runtime_acceptance` (in_progress) |
| `plan_antigravity_auto_setup` | `503e9e8cb75d7902140524077e9ed14681b9f471d926bc134decd2aa874a4ff2` | `task_antigravity_install` (done) |
| `plan_audit_round3_fixes_20261108` | `43c6a65523045652f03a7b912f66f5ac5f6ce8fa1f2b131e1cede18918dd2c99` |  |
| `plan_audit_round4_fixes_20261108` | `f94f30eac3cd81ed5463bb143a7094e2700473170954dfa12cf9dbd51c89a620` | `task_t01_evidence_integrity` (done), `task_t02_evidence_hash_streaming` (done), `task_t03_worktree_locking` (done), `task_t04_stash_ownership` (done), `task_t05_learning_state_machine` (blocked), `task_t06_learning_atomicity` (done), `task_t07_slo_success_rate` (done), `task_t08_contract_mapping` (done), `task_t09_guard_reuse` (done), `task_t10_fencing_contention` (done), `task_t11_snapshot_optimization` (done), `task_t12_quality_receipts` (done), `task_t13_lint_completeness` (done), `task_t14_audit_contracts` (done) |
| `plan_audit_round5_fixes_20261108` | `042b5aac67134e940b1d810ca9b932f5924aaf74aff5731f9a89fb9a5ea76a6c` | `task_b01_root_family_admission` (done), `task_b02_model_policy` (done), `task_b03_php_psr4_discovery` (done), `task_b04_b05_unified_language_registry` (done), `task_b06_b07_b18_import_resolvers` (done), `task_b08_b19_indexed_dependency_lookup` (done), `task_b10_output_integrity` (blocked), `task_b09_circuit_breaker_generations` (done), `task_b11_speculative_inference_observability` (done), `task_b12_response_size_contract` (done), `task_b13_recovery_journal_cas` (blocked), `task_b14_retrieval_evaluation_contract` (done), `task_b15_b16_vision_contracts` (done), `task_b17_warmup_lifecycle` (done) |
| `plan_audit_round6_fixes_20261108` | `9346e9c0b94784076123474a06c61782eee7f3462b9ff402e119140252cb2a9d` | `task_c01_c05_proof_immutability` (in_progress), `task_c02_c03_pipeline_contracts` (done), `task_c04_gpu_lease_lifecycle` (in_progress), `task_c06_c07_preprocess_retry_schema` (in_progress), `task_c08_c09_c10_c11_c13_c14_p2_fixes` (in_progress), `task_c12_gpu_offload_admission` (in_progress), `task_regression_test_suite_round6` (in_progress) |
| `plan_canonical_cleanup_20261124` | `638156fd949af6719eddb2ecb07774705d404a2ca7e802df3d45e43a537a4da8` | `task_integrated_acceptance` (planned), `task_cleanup_inventory` (in_progress), `task_migration_boundary` (planned), `task_reconcile_docs` (planned), `task_remove_proven_ballast` (planned), `task_remove_runtime_compat` (planned), `task_unify_generators` (planned) |
| `plan_caveman_instructions` | `cb835d3af3ca1bc04db47fb701b325723fec56819cef025d74369f726472e55f` | `task_caveman_cli` (done) |
| `plan_e2840d6c5f47` | `f6f99d7232c887eb32851460b08c356d1840bbf470bf44132b22667e0cf0376d` | `task_audits` (in_progress), `task_canonical_cleanup` (in_progress), `task_host` (in_progress), `task_features` (done), `task_inventory` (in_progress), `task_laya` (in_progress), `task_ops_release` (in_progress), `task_runtime` (in_progress) |
| `plan_eed2783af553` | `0ae0f4fe5902528ffbc67aaf5fd53acee48102ec2f4f65f88c714e70b6f93c0a` | `task_preprocessing_card_pilot` (done) |
| `plan_eval_prompt_gaps_20261108` | `b5c3c878833cfd4ea3697754f380d23f2907a4042cce38189f67e91607ef71bc` | `task_coverage` (in_progress) |
| `plan_f0c6b798eaa8` | `07532d3700285e8cbe7450dad28dcbbe630ba2963e7c0dabf40213b4efd32210` |  |
| `plan_f0cdfd4d6330` | `fcd81e432ad48bcc8b942770ced0defff9fbac4e859b1bd72a646700d0393881` | `task_active_repository_priority` (in_progress), `task_dashboard_progress` (in_progress), `task_receipt_bridge` (blocked) |
| `plan_fourth_audit_20261114` | `5bb939ffaec3c7450e3985a8315008318081f08668a7719578d433829eb2957f` | `task_wave1_ci_and_data` (done), `task_wave2_quality_and_perf` (done), `task_wave4_live_hardware` (done), `task_wave5_final_release` (done) |
| `plan_git_change_intelligence` | `fe45e7c8f6839374a389ea2b75574d93280dda345a054e032dc9732c17ed9246` | `task_gci_audit_and_architecture` (in_progress) |
| `plan_git_change_intelligence_completion` | `a4b0c85daeefa308b1a31efad0751a85736b9b23509a0367edf7e21a331877b4` | `task_gci_completion` (in_progress) |
| `plan_git_first_project_intelligence_v4` | `dcd88b40423b98c2713cced590b848c976a6241f55618b78a175872019a0d3cf` | `task_v4_business` (in_progress), `task_v4_cutover` (in_progress), `task_v4_e2e` (in_progress), `task_v4_master` (in_progress) |
| `plan_hf_model_provision_20261123` | `259f4b5d10e69fd15a285e9a2366ee9d7129629281822ab0dd6306f273ecde81` | `task_lazy` (in_progress), `task_publish` (in_progress), `task_stage` (in_progress) |
| `plan_hub_mcp_responsiveness` | `7f0b32bfa0b25164cccac92d6e8349849c256f1b0c277bdca500b56b2c1957d1` | `task_repair_stale_rag_cleanup` (done) |
| `plan_lah_5_1_0_release_finalization` | `9409b239c1581b8bee2c0cc2200d26c7acae549aa93a9579bdf09693dd9c07f0` | `task_audit_ci_checkpoint` (done), `task_audit_coord_plan_discoverability` (done), `task_audit_lease_drive_relative_root` (done), `task_audit_plan_budget_projection` (done), `task_audit_plan_intent_capacity` (done), `task_audit_plan_write_path_race` (done), `task_audit_preprocessing_probe` (done), `task_audit_rag_diagram_path_race` (done), `task_audit_remaining_coverage` (done), `task_audit_search_context_fallback` (done), `task_audit_security_docs_trust` (done), `task_audit_security_triage` (done), `task_audit_slow_search` (done), `task_audit_surface_doc_parity` (done), `task_audit_token_efficiency` (done), `task_dashboard-7256b236-c512-4089-945a-afb6afe8a9f9` (done) |
| `plan_lah_8_1_0_completion` | `792ff2cf3edfd3fde130846d1d7c8263e8f31ca856c069556a4a5d3ea3318b13` | `task_etapa_0` (completed), `task_etapa_1` (completed), `task_etapa_2` (completed), `task_etapa_3` (completed), `task_etapa_4` (completed), `task_final_verification` (completed) |
| `plan_managed_autoupdates` | `22d3337b34821e9cffefac0fc7c304a6a9d9f46a68873a814981fb91124e6bb9` | `task_migrations` (completed), `task_updater` (completed), `task_verify` (in_progress), `task_versioning` (completed) |
| `plan_plan_led_work_skill` | `a1b65a3999bdeb4930e2ef83f127464adcc36244df208d8cbf1d5b335ea4554f` | `task_continuity_protocol` (done), `task_global_skill` (done), `task_ledger_and_done_reuse` (done), `task_wire_existing_hub_actions` (done) |
| `plan_pr10_native_desktop` | `937cb21e4928b3feb878e44082c34a81a30d5e88573ec36ec12cf1241eae5913` | `task_pr10_completion` (in_progress), `task_pr10_observability_workspace` (completed), `task_pr10_ux_acceptance` (in_progress), `task_pr10_sync_master` (completed), `task_pr10_ux_foundation` (in_progress), `task_pr10_ux_inventory` (in_progress), `task_pr10_ux_journeys` (in_progress), `task_pr10_ux_operations` (completed) |
| `plan_prompt_stress_coverage_followup_20261107` | `95b50a50319adbb91a45627c25d13cd7d40e835eed7045ed679137bfd0f03a1d` | `task_audit_coverage` (completed), `task_correct_findings` (completed), `task_deploy_verify` (completed), `task_gap_scenarios` (completed), `task_isolated_iteration` (completed) |
| `plan_release_dashboard_smoke_20261028` | `cf4e61d920db6fd0d404119b60e317ed02b089e3e0ab804d790660025128a60e` | `task_dashboard-bf8f54b9-6843-4d0b-9ae5-8d6e0f92a383` (planned) |
| `plan_release_dashboard_smoke_20261029_codex` | `2f971b8345b85da64c1bcc479985d0fc7da037b2d50fe3bae67f1ad6fe42ec9e` | `task_dashboard-8ae50b24-e8b6-46ea-9c06-d0d681e83a9a` (planned) |
| `plan_smart_polyglot_preprocessing` | `b2f8f3c44f7b871bfd1b2bd91ce76093e6e775d48669a93c578e7247abda0f27` |  |
| `plan_sqlite_unify_and_performance_20261108` | `a00f858e2a1a180bed5f971ec5e5dc4e36d47dee3852fa9bb7f58a94d0ae6c01` | `task_audit_loops` (completed), `task_logging` (completed), `task_plan_rules` (completed), `task_sqlite_unify` (completed), `task_verify` (in_progress), `task_test_suite` (completed) |
| `plan_technical_audit_v6_20261108` | `1e2cf2bf43bfcdfcec31e11ddb7bf57378a78530a8151ece405c05fcb69f5beb` | `task_p0_ci_pyflakes` (completed), `task_p0_model_timeout` (completed), `task_p1_ab_evaluation` (in_progress), `task_p0_upgrade_contract` (completed), `task_p1_feature_defaults` (done), `task_p1_fingerprint_profile` (completed), `task_p1_gpu_admission` (in_progress), `task_p1_query_classification` (completed), `task_p2_modularize` (in_progress), `task_p1_rag_lifecycle` (completed), `task_p2_opencode_e2e` (cancelled), `task_p2_sqlite_factory` (completed) |
| `plan_telemetry_summary_health` | `5f220bdbb2167d6d7a294124f8636df9fb68aece089573bf8736687af25f06b1` | `task_telemetry_summary_fix` (done) |
| `plan_vee_completion` | `dc8055769f7b8cb2aff1b77134cf800dfa211fd2afa42bd2bca660abb4e0a58d` | `task_desktop_ci_legacy` (in_progress), `task_graph_steering` (completed), `task_host_continuation` (blocked), `task_invalidation_retrieval` (completed), `task_problem_workflow` (completed), `task_semantic_evaluation` (completed), `task_semantic_graph` (completed), `task_typed_receipts` (completed) |

Requirement-level acceptance remains tracked in the repository audit. Refresh
the board before changing task state. This inventory is a point-in-time read.


Snapshot of the supported Hub plan board on 2026-12-16, master at `16de6a6789aee29580cbcae319bbc15db3881e35`. This document records board state, which may change. Refresh through `plan_list` and `plan_board_view` before making decisions.

All 45 plans were enumerated. The board returned 201 tasks, including 12 blocked, 51 in progress, 11 planned, 1 cancelled, 86 done and 40 completed. Plan lifecycle and task status are independent. A done task does not establish current candidate acceptance.

The boards were rechecked on 2026-12-16 after the audit updates. Four compact
board responses were partial. Exact task-ID queries recovered the missing
entries, giving 201 of 201 tasks. Revisions below reflect that read and the
subsequent inventory checkpoint. Requirement-level acceptance remains open.

Use the [repository audit](REPO_WIDE_END_TO_END_AUDIT_2026-12-16.md) for requirements and evidence. Update task state through the Hub plan API using the current revision.

After the snapshot, `task_inventory` in `plan_e2840d6c5f47` was updated through
the Hub API to reference this document. The returned plan revision was
`72be142ad9dafae15089088a6982e53d652b26be65ebc63ac2b156e2458a5675`.

## Audit navigation

These links identify relevant plan areas. Several plans overlap and their task
statuses require separate acceptance evidence.

| Audit finding | Relevant plans |
| --- | --- |
| F1 Business intelligence | `plan_git_first_project_intelligence_v4`, `plan_764751f56a60` |
| F2 Canonical state and migration | `plan_39c6482fb93b`, `plan_git_first_project_intelligence_v4` |
| F3 Verification and Git intelligence | `plan_vee_completion`, `plan_git_change_intelligence_completion` |
| F4 Model qualification | `plan_382d8377f040`, `plan_hf_model_provision_20261123` |
| F5 Laya and providers | `plan_5edb272644b5` |
| F6 Desktop and diagnostics | `plan_pr10_native_desktop`, `plan_a169449339bc` |
| F7 Installation and recovery | `plan_39c6482fb93b`, `plan_managed_autoupdates` |
| F8 Git economics and orchestration | `plan_7022c137eeae`, `plan_git_change_intelligence` |
| F9 Encrypted support export | `plan_a169449339bc` |
| F10 Plan reconciliation | `plan_e2840d6c5f47`, `plan_8a8d211b8ccc` |
| F11 Current candidate evidence | `plan_e2840d6c5f47`, `plan_lah_8_1_0_completion` |
| F12 Generated and package parity | `plan_canonical_cleanup_20261124`, `plan_e2840d6c5f47` |

## Overlap requiring review

Two task IDs occur in more than one plan. Always identify a task by both its
plan and task ID. The two GCI tasks both remain in progress and overlap in
scope. The two `task_verify` entries concern different workflows.

| Task | Plans | Assessment |
| --- | --- | --- |
| `task_gci_audit_and_architecture` | `plan_7022c137eeae`, `plan_git_change_intelligence` | Both cover GCI on master. The first retains native installation and CI gates, the second PR #11 acceptance with publication superseded. `task_gci_completion` in `plan_git_change_intelligence_completion` also retains older candidate evidence. Keep all open until F8 evidence is reconciled. |
| `task_verify` | `plan_managed_autoupdates`, `plan_sqlite_unify_and_performance_20261108` | Separate update and SQLite verification work. |

### GCI acceptance ownership

The three GCI entries share F8 evidence. Keep their distinct gates:

| Plan and task | Remaining acceptance |
| --- | --- |
| `plan_7022c137eeae/task_gci_audit_and_architecture` | Master implementation, native installation, current CI and matched provider measurements. |
| `plan_git_change_intelligence/task_gci_audit_and_architecture` | PR #11 requirements mapped to current master. Publication steps superseded by current user scope. |
| `plan_git_change_intelligence_completion/task_gci_completion` | Candidate-bound end-to-end acceptance, installed workflow and independently adjudicated provider measurements. |

All three remain in progress. The completion task now references the other
two through its next action. Historical HEAD and RAM observations are stale
and cannot serve as current blockers. Shared evidence may satisfy multiple
gates only when its candidate and scope match.

### HUB roadmap ownership

`plan_a543955bee5d` groups HUB-001–030. Its P0, P1 and architecture tasks
now reference the overlapping detailed tasks in `plan_8a8d211b8ccc`.
HUB-003/004 remain with the P0 group. HUB-013–015 remain with architecture.
The detailed plan records HUB-002 platform acceptance and HUB-008 real model
unload as outstanding. The parent roadmap remains blocked on those gates.
The grouped UI, onboarding and evidence tasks retain their own scopes.
This crosswalk was checked against both live boards on 2026-12-16.

The 12 blocked tasks include historical draft and archived plan entries. Their
status alone does not establish a current blocker. Review the relevant source
and acceptance evidence before closing or superseding any task.

## Pre-checked FP4 capability catalog

Plan `plan_382d8377f040`, lifecycle `active`, revision `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`.

| Task | Status | Title |
| --- | --- | --- |
| `task_fp4_inventory` | blocked | Run all-tier FP4 versus Q4 evaluation |

## Deterministic Local AI Hub installer

Plan `plan_39c6482fb93b`, lifecycle `completed`, revision `f1fdd300561e2b48c0e866125f957f6b659bcdeaab4250def1431925a0ef7611`.

| Task | Status | Title |
| --- | --- | --- |
| `task_full_reinstall` | completed | Safe full reinstall and data cleanup |
| `task_installer_wizard` | completed | Interactive installer and remembered choices |
| `task_recovery_docs` | completed | Installer report and manual recovery guide |
| `task_state_migration` | completed | Ordered offline state migration framework |
| `task_validation` | completed | Targeted installer validation and plan closeout |

## Local AI Hub endpoint reliability audit

Plan `plan_3a1fdfc49ddf`, lifecycle `active`, revision `4fdaf76d8f8ad2e6d17972dc4a95fcbcd8c0005e7bc3cee627cfff4e96f49473`.

| Task | Status | Title |
| --- | --- | --- |
| `task_endpoint_reliability_audit` | in_progress | Agent-facing endpoint and contract reliability audit |

## Preprocessing correctness and cache reuse audit

Plan `plan_4eaec0889497`, lifecycle `completed`, revision `bf23fc243d1e794ad17e4fac97a639f2249805590139fb130139878f2722141f`.

| Task | Status | Title |
| --- | --- | --- |
| `task_preprocessing_audit` | done | End-to-end preprocessing optimization and cache freshness |

## Make applicable Local AI Hub endpoints default in Codex and Antigravity

Plan `plan_4fc62af31642`, lifecycle `active`, revision `cf88623bbdc736587b3591293a078da62b3a5b3dc1c3483c9a5f934306f5bb8e`.

| Task | Status | Title |
| --- | --- | --- |
| `task_endpoint_routing` | blocked | Plná integrace Laya a všech podporovaných providerů |
| `task_opencode_max_integration` | blocked | Maximální bezpečná integrace Local AI Hub s OpenCode |

## Exclusive preprocessing mode

Plan `plan_537b2483a0ca`, lifecycle `completed`, revision `71676a09c7d1b7ff19ee6e6d155c5e5a89486bf7960795f4c3675f2cbb5aa0ff`.

| Task | Status | Title |
| --- | --- | --- |
| `task_exclusive_preprocessing` | done | Čtvrtý activity mode pro výhradní preprocessing |

## Laya decision service: safe staged integration

Plan `plan_5edb272644b5`, lifecycle `active`, revision `4c64422980a4e324e960603e12fd3eaa5364497cdb87aa14e01861f50cc51bae`.

| Task | Status | Title |
| --- | --- | --- |
| `task_laya_advisory` | in_progress | Activate Laya for eligible Hub decisions |
| `task_laya_evaluation` | in_progress | Review natural candidates and prepare later paired evaluation |
| `task_laya_evidence` | in_progress | Capture natural examples across Laya decision points |
| `task_laya_export` | in_progress | Extend existing reports and authorized ZIP |
| `task_laya_foundation` | in_progress | Udržet Laya službu trvale dostupnou s lazy load |
| `task_laya_shadow` | in_progress | Activate Laya across Hub decisions and capture natural outcomes |

## Git Change Intelligence end-to-end (master-only)

Plan `plan_7022c137eeae`, lifecycle `active`, revision `c4183f789e0381a3bf38eae71331aadf6940b93d72d602df743ba715e69e4398`.

| Task | Status | Title |
| --- | --- | --- |
| `task_gci_audit_and_architecture` | in_progress | Complete GCI requirements on master |

## PR #9 integration, repair, verification and publication

Plan `plan_764751f56a60`, lifecycle `active`, revision `bb838d31fc9ca6c9e4d8c252122b6d50f5a9aa558db302e5ddabc8d95d8deb86`.

| Task | Status | Title |
| --- | --- | --- |
| `task_pr9_complete` | in_progress | Integrate all branches and PRs; complete PR #9 acceptance |

## HUB-001–140 evidence reconciliation

Source and test pointers identify candidate locations, without asserting a test ran or a requirement passed. Group pointers apply only to the historical group and need the original individual definition before acceptance.

This crosswalk preserves the historical labels from the existing plan reconciliation,
November status report, and fifth-audit handoff. Grouped references do not establish
individual requirements. Historical PASS or done labels do not establish current
candidate acceptance. The repo-wide audit records subsequent focused evidence.
For each row, obtain the original requirement where the mapping is incomplete, then
bind implementation and test evidence to the current candidate. Runtime, platform,
installed and hardware gates require their corresponding real environments.

| Finding | Historical requirement or reference | Current acceptance |
| --- | --- | --- |
| HUB-001 | HUB-001 P0: CI pyflakes fail in scheduler | Candidate pointers: `src/local_ai_hub/scheduler.py` / `.github/workflows/ci.yml`. Full Ruff/Pyflakes passed on source snapshot `bc7237d9770ce1d96cbb7ecd94e4731c0de17ed644e985c0c2dcfaf705bba921`. The separate [v6 audit](AUDIT_6.0.0_FINDINGS_AND_ACTION_PLAN_2026-11-08.md) P0-1 requires `pyflakes src tools` across the CI matrix. Source release check on 4,478 inputs failed only `release-status`; hosted CI and release acceptance remain open. |
| HUB-002 | HUB-002 P0: Gitlink fixture without submodule manifest | `.github/workflows/ci.yml` and `tests/test_gitlink_fixtures.py` cover tracked Git links and clean-clone fixtures. The [2026-11-15 handoff](handoffs/2026-11-15-fifth-audit-followup.md) also requires clean install/update/uninstall and wheel/CLI smoke on Windows, Linux and macOS. Windows/Linux checkout evidence covers only part of that gate. Obtain exact-candidate platform receipts; macOS and full lifecycle acceptance remain open. |
| HUB-003 | Individual requirement unknown | The live `task_p0` group in `plan_a543955bee5d` retains ownership. Recover original individual criteria before recording acceptance. |
| HUB-004 | Individual requirement unknown | The live `task_p0` group in `plan_a543955bee5d` retains ownership. Recover original individual criteria before recording acceptance. |
| HUB-005 | HUB-005 P1: Preprocess cache identity / invalidation | Candidate pointers: `src/local_ai_hub/preprocess_ingest.py` / `tests/unit/test_hub_005_preprocess_cache_freshness.py`. Open: Verify invalidation under real source changes and restart. |
| HUB-006 | HUB-006 P1: Bounded workers / admission | Candidate pointers: `src/local_ai_hub/scheduler.py` / `tests/unit/test_hub_006_bounded_workers_admission.py`. Open: Measure contention and bounded admission on target host. |
| HUB-007 | HUB-007 P1: Atomic state lifecycle / crash recovery | Candidate pointers: `src/local_ai_hub/work_recovery.py` / `tests/unit/test_hub_007_atomic_lifecycle_crash_recovery.py`. Open: Verify interrupted writes and recovery on installed host. |
| HUB-008 | HUB-008 P1: GPU/CPU/NPU inference admission & unload | Candidate pointers: `src/local_ai_hub/scheduler.py` / `tests/unit/test_hub_008_gpu_cpu_npu_admission_and_unload.py`. Open: Verify physical device admission and unload. |
| HUB-009 | HUB-009 P1: Evidence/verification integrity | Candidate pointers: `src/local_ai_hub/agent_verification.py` / `tests/unit/test_hub_009_evidence_verification_integrity.py`. Open: Verify exact-candidate evidence through public surfaces. |
| HUB-010 | HUB-010 P1: Local security and debug data protection | Candidate pointers: `src/local_ai_hub/debug_traces.py` / `tests/unit/test_hub_010_local_security_and_debug_protection.py`. Open: Verify installed debug redaction and local access boundaries. |
| HUB-011 | HUB-011 P1: API schema and operation registry | Candidate pointers: `src/local_ai_hub/operation_contracts.py` / `tests/test_operation_contracts.py`. Open: Verify live HTTP/MCP behavior for supported actions. |
| HUB-012 | HUB-012 P2: Rozdělení monolitů v 5 nezávislých slices | Candidate pointers: `src/local_ai_hub/deterministic.py` / `tests/test_preprocessor_and_deterministic.py`. Open: Review all five slices and integration boundaries. |
| HUB-013 | HUB-013 P2: Type safety rollout | Candidate pointers: `pyproject.toml` / `.github/workflows/ci.yml`. Open: Run configured typing gates on exact candidate. |
| HUB-014 | HUB-014 P2: SQLite repository boundaries | Candidate pointers: `src/local_ai_hub/sqlite_support.py` / `tests/test_sqlite_support.py`. Open: Verify transaction and migration recovery under contention. |
| HUB-015 | HUB-015 P2: Tool schema / token budget guard | Candidate pointers: `src/local_ai_hub/mcp_response_budget.py` / `tests/test_mcp_response_budget.py`. Open: Verify live schemas and wire budgets at boundary sizes. |
| HUB-016 | HUB-016 P1: Frontend build-out a parity harness | Historical `task_hub_016` criteria remain “Static UI bundle packaged offline in wheel with zero Node.js runtime requirement”, “Strict CSP allowing only self-hosted assets and exact asset allowlist”, “11-page legacy navigation parity preserved across all section links”, and “All dashboard frontend asset tests passing green”. Deliberate native cutover at `232a4e23` / `dacc0525` retired the web assets. [Desktop parity](DESKTOP_PARITY.md#historical-web-operator-workflows) maps workflows; `tools/check_desktop_cutover.py` guards retirement. Native source and headless checks do not establish installed rendering or workflow acceptance, which remains unverified. |
| HUB-017 | HUB-017 P1: Design system + responsive shell | Historical `task_hub_017` criteria remain “Responsive dark shell with sidebar and mobile viewport adaptation”, “Accessible forms, semantic text nodes, keyboard navigation, and screen reader labels”, and “Zero external web font or tracking scripts loaded”. Native cutover at `232a4e23` / `dacc0525` superseded the web shell. [Desktop parity](DESKTOP_PARITY.md#historical-web-operator-workflows) records workflow and accessibility crosswalk; `desktop/src/theme.rs` and `desktop/src/knowledge_workflow_accessibility_tests.rs` provide source evidence. Installed display, keyboard and screen-reader acceptance remains unverified. |
| HUB-018 | HUB-018 P1: Overview health/action redesign | Candidate pointers: `desktop/src/views/home_global.rs` / `desktop/src/views/home_global_tests.rs`. Open: Verify native health actions on installed desktop. |
| HUB-019 | HUB-019 P1: Projects + indexing detail | Candidate pointers: `desktop/src/views/projects.rs` / `tests/acceptance/test_desktop_bridge_projects.py`. Open: Verify native project interactions and live watcher delivery. |
| HUB-020 | HUB-020 P1: Agent integrations diagnostics | Candidate pointers: `src/local_ai_hub/generator.py` / `tests/test_provider_diagnostics.py`. Open: Verify actual agent handshakes on supported hosts. |
| HUB-021 | HUB-021 P1: Model manager and Laya Studio | Candidate pointers: `desktop/src/views/models.rs` / `tests/test_desktop_installed_laya.py`. Open: Verify model/device behavior in installed manager and Laya. |
| HUB-022 | HUB-022 P1: Tasks/coordination/receipts experience | Candidate pointers: `src/local_ai_hub/agent_verification.py` / `tests/test_agent_receipt_completion_t09.py`. Open: Verify installed task and receipt journeys. |
| HUB-023 | HUB-023 P1: Settings Basic/Advanced and contextual help | Candidate pointers: `desktop/src/views/settings.rs` / `tests/test_operator_settings_contract.py`. Open: Verify native Basic/Advanced help and settings persistence. |
| HUB-024 | HUB-024 P2: Diagnostics, timelines and token savings | Candidate pointers: `src/local_ai_hub/token_accounting.py` / `tests/test_token_efficiency.py`. Open: Verify measured savings and native diagnostics on matched workloads. |
| HUB-025 | HUB-025 P1: Browser-assisted setup wizard | Candidate pointers: `tools/setup_wizard.py` / `tests/test_setup_preflight.py`. Open: Verify browser-assisted setup with explicit permissions. |
| HUB-026 | HUB-026 P1: Update / rollback assistant | Candidate pointers: `src/local_ai_hub/desktop_updates.py` / `tests/test_managed_updates.py`. Open: Verify installed upgrade and rollback on each OS. |
| HUB-027 | HUB-027 P1: Valid reproducible E2E / eval baseline | Candidate pointers: `tools/release_check.py` / `tests/test_release_check_live_smoke.py`. Open: Obtain exact-candidate CI and release receipts. |
| HUB-028 | HUB-028 P1: True local model capability matrix | Candidate pointers: `src/local_ai_hub/model_capability_matrix.py` / `tests/test_model_capability_matrix.py`. Open: Verify actual provider/model capabilities on target devices. |
| HUB-029 | HUB-029 P2: Docs and release onboarding | Candidate pointers: `README.md` / `tests/test_provider_documentation_sync.py`. Open: Verify onboarding instructions on supported clean hosts. |
| HUB-030 | Individual requirement unverified | `plan_a543955bee5d/task_quality` groups evidence and release, and `plan_8a8d211b8ccc/task_roadmap_001_030` lists repo hygiene in EPIC 5. Neither defines HUB-030 individually. Original `local_ai_hub_audit_roadmap_2026-11-12.md` is absent at its recorded Downloads path. Candidate hygiene evidence includes `tools/release_check.py` and `tests/test_release_hygiene_diagnostics.py`; recover the original criteria and verify the exact candidate before recording acceptance. |
| HUB-031 | Grouped historical reference: Installer safety and reversible agent ownership | Group pointers only: `tools/setup.py` / `tests/acceptance/test_uninstall_ownership_roundtrip.py`. Open: Verify installer safety and reversible ownership on supported hosts. |
| HUB-032 | Grouped historical reference: Installer safety and reversible agent ownership | Group pointers only: `tools/setup.py` / `tests/acceptance/test_uninstall_ownership_roundtrip.py`. Open: Verify installer safety and reversible ownership on supported hosts. |
| HUB-033 | Grouped historical reference: Installer safety and reversible agent ownership | Group pointers only: `tools/setup.py` / `tests/acceptance/test_uninstall_ownership_roundtrip.py`. Open: Verify installer safety and reversible ownership on supported hosts. |
| HUB-034 | Grouped historical reference: Installer safety and reversible agent ownership | Group pointers only: `tools/setup.py` / `tests/acceptance/test_uninstall_ownership_roundtrip.py`. Open: Verify installer safety and reversible ownership on supported hosts. |
| HUB-035 | Optional installer style policy | Candidate pointers: `tools/setup.py` / `tests/unit/test_setup_style_policy.py`. Open: Verify MCP-only Antigravity setup does not install optional Caveman style without opt-in. |
| HUB-036 | Grouped historical reference: Browser evidence, privacy and permissions | Group pointers only: `src/local_ai_hub/browser_bridge.py` / `tests/test_browser_bridge_privacy.py`. Open: Verify browser permissions, privacy and evidence in a real authorized browser. |
| HUB-037 | Grouped historical reference: Browser evidence, privacy and permissions | Group pointers only: `src/local_ai_hub/browser_bridge.py` / `tests/test_browser_bridge_privacy.py`. Open: Verify browser permissions, privacy and evidence in a real authorized browser. |
| HUB-038 | Grouped historical reference: Browser evidence, privacy and permissions | Group pointers only: `src/local_ai_hub/browser_bridge.py` / `tests/test_browser_bridge_privacy.py`. Open: Verify browser permissions, privacy and evidence in a real authorized browser. |
| HUB-039 | Grouped historical reference: Browser evidence, privacy and permissions | Group pointers only: `src/local_ai_hub/browser_bridge.py` / `tests/test_browser_bridge_privacy.py`. Open: Verify browser permissions, privacy and evidence in a real authorized browser. |
| HUB-040 | Grouped historical reference: Browser evidence, privacy and permissions | Group pointers only: `src/local_ai_hub/browser_bridge.py` / `tests/test_browser_bridge_privacy.py`. Open: Verify browser permissions, privacy and evidence in a real authorized browser. |
| HUB-041 | Grouped historical reference: Browser evidence, privacy and permissions | Group pointers only: `src/local_ai_hub/browser_bridge.py` / `tests/test_browser_bridge_privacy.py`. Open: Verify browser permissions, privacy and evidence in a real authorized browser. |
| HUB-042 | Automation navigation and network isolation metadata | Candidate pointers: `src/local_ai_hub/automation.py` / `tests/test_automation_broker.py`. Open: Verify redirect, iframe, subresource and proxy behavior on an authorized live host; network egress isolation remains unproven and unenforced. |
| HUB-043 | Grouped historical reference: Search evidence and FTS failure semantics | Group pointers only: `src/local_ai_hub/sqlite_fts_cdc.py` / `tests/unit/test_http_search_quality.py`. Open: Verify search evidence and FTS failure behavior on representative data. |
| HUB-044 | Grouped historical reference: Search evidence and FTS failure semantics | Group pointers only: `src/local_ai_hub/sqlite_fts_cdc.py` / `tests/unit/test_http_search_quality.py`. Open: Verify search evidence and FTS failure behavior on representative data. |
| HUB-045 | Grouped historical reference: Search evidence and FTS failure semantics | Group pointers only: `src/local_ai_hub/sqlite_fts_cdc.py` / `tests/unit/test_http_search_quality.py`. Open: Verify search evidence and FTS failure behavior on representative data. |
| HUB-046 | Grouped historical reference: Embedding qualification | Group pointers only: `src/local_ai_hub/embedding_contracts.py` / `tests/test_embedding_retrieval_capability_evidence.py`. Open: Qualify installed embedding models on independent bilingual data. |
| HUB-047 | Grouped historical reference: Search evidence and FTS failure semantics | Group pointers only: `src/local_ai_hub/sqlite_fts_cdc.py` / `tests/unit/test_http_search_quality.py`. Open: Verify search evidence and FTS failure behavior on representative data. |
| HUB-048 | Second-round cross-subsystem acceptance | Candidate pointers: `docs/AUDIT_ROUND2_ACCEPTANCE.md` / `tests/acceptance/test_uninstall_ownership_roundtrip.py` / `tests/acceptance/test_browser_capture_to_vision.py` / `tests/acceptance/test_search_evidence_pipeline.py` / `tests/acceptance/test_agent_instruction_cleanup.py`. Open: Reconcile exact-candidate acceptance across installer, browser, search and instruction cleanup, including full-suite and platform limitations. |
| HUB-049 | Restore HEAD lint gate after modularization | Candidate pointers: `pyproject.toml` / `tests/unit/test_surface_inventory_coverage_artifacts.py`. Open: Run lint on exact candidate in CI. |
| HUB-050 | CAS generation in stale RAG cleanup | Candidate pointers: `src/local_ai_hub/preprocess_rag.py` / `tests/unit/test_preprocess_rag_pending.py`. Open: Verify stale cleanup during concurrent writes and restart. |
| HUB-051 | Path containment in cleanup branch | Candidate pointers: `src/local_ai_hub/preprocess_rag.py` / `tests/unit/test_preprocess_rag_pending.py`. Open: Verify containment under link and path changes. |
| HUB-052 | Evidence merge root confinement & relative paths | Candidate pointers: `src/local_ai_hub/evidence_merge.py` / `tests/unit/test_evidence_merge.py`. Open: Verify root authorization through public recovery. |
| HUB-053 | Revision-bound evidence merge | Candidate pointers: `src/local_ai_hub/evidence_merge.py` / `tests/test_evidence_merge_stale_metadata.py`. Open: Verify hash-bound recovery against changed files. |
| HUB-054 | Deduplicated chunk fusion scoring | Candidate pointers: `src/local_ai_hub/search_fusion.py` / `tests/acceptance/test_search_evidence_pipeline.py`. Open: Measure distinct-match fusion on representative search. |
| HUB-055 | Structural brace scanner with byte budget | Candidate pointers: `src/local_ai_hub/source_outline.py` / `tests/unit/test_source_outline.py`. Open: Verify parser accuracy on representative source. |
| HUB-056 | Outline byte budget & streaming stat precheck | Candidate pointers: `src/local_ai_hub/source_outline.py` / `tests/unit/test_source_outline.py`. Open: Verify byte limits on large source files. |
| HUB-057 | Untrack install reports from git index | Candidate pointers: `tools/release_check.py` / `tests/test_release_check_working_tree.py`. Open: Inspect tracked outputs in release candidate. |
| HUB-058 | Reconcile release status & drop false 100% | Candidate pointers: `docs/FINAL_COMPLETION_PLAN.md` / `tools/release_check.py`. Open: Reconcile release claims against exact-candidate receipts. |
| HUB-059 | Route strategy & UI parity plan | Candidate pointers: `docs/REMAINING_WORK.md` / `tests/test_desktop_mcp_projects_parity.py`. Open: Verify native route parity and installed journeys. |
| HUB-060 | 7-Section operating parity shell | Candidate pointers: `desktop/src/window.rs` / `tests/test_desktop_mcp_projects_parity.py`. Open: Verify full native seven-area journeys. |
| HUB-061 | UX, accessibility & viewport contracts | Candidate pointers: `desktop/src/theme.rs` / `tests/test_desktop_mcp_projects_parity.py`. Open: Verify accessibility and viewport behavior on supported displays. |
| HUB-062 | Frontend/backend DTO contracts | Candidate pointers: `src/local_ai_hub/operation_contracts.py` / `tests/test_operation_contracts.py`. Open: Verify current native and HTTP/MCP projections. |
| HUB-063 | Strict mypy gate expansion | Candidate pointers: `pyproject.toml` / `tests/test_operation_contracts.py`. Open: Run configured strict typing gate on exact candidate. |
| HUB-064 | Behavioral HTTP/MCP operation matrix | Candidate pointers: `tools/surface_inventory.py` / `tests/test_surface_inventory.py`. Open: Verify behavioral surface coverage on exact candidate. |
| HUB-065 | Install/upgrade/uninstall round-trip on 3 OS | Candidate pointers: `tools/setup.py` / `tests/acceptance/test_uninstall_ownership_roundtrip.py`. Open: Run clean install, upgrade and uninstall on all three OS. |
| HUB-066 | Browser capture/permission & egress live qual | Candidate pointers: `src/local_ai_hub/browser_bridge.py` / `tests/acceptance/test_browser_capture_to_vision.py`. Open: Run permission and egress checks in an authorized browser. |
| HUB-067 | Bilingual retrieval benchmark on local models | Candidate pointers: `tools/qualify_embedding_retrieval.py` / `tests/test_embedding_retrieval_capability_evidence.py`. Open: Measure bilingual relevance on installed embedding models. |
| HUB-068 | RTX 5070 Ti 16GB, OOM & coexistence | Candidate pointers: `src/local_ai_hub/scheduler.py` / `tests/test_gpu_capacity_lease.py`. Open: Verify physical GPU coexistence, OOM and recovery. |
| HUB-069 | Real Codex host-session acceptance | Candidate pointers: `src/local_ai_hub/generator.py` / `tests/test_mcp_live_wire_schema.py`. Open: Capture actual Codex host-session handshake. |
| HUB-070 | Real Antigravity host-session acceptance | Candidate pointers: `src/local_ai_hub/generator.py` / `tests/test_antigravity_setup.py`. Open: Capture actual Antigravity host-session events. |
| HUB-071 | CASE131/132/134/135/136 closure on evidence | Candidate pointers: `src/local_ai_hub/agent_task_plan.py` / `tests/test_agent_task_cas.py`. Open: Recover exact CASE131/132/134/135/136 acceptance receipts. |
| HUB-072 | Performance profiling & regression budget | Candidate pointers: `tools/perf_gate.py` / `docs/PERFORMANCE_REGRESSION_BUDGET.md`. Open: Measure repeated full-pipeline cold/warm performance. |
| HUB-073 | Consolidated status report document | Candidate pointers: `docs/STATUS_REPORT_2026-11-14.md` / `docs/REPO_WIDE_END_TO_END_AUDIT_2026-12-16.md`. Open: Keep status tied to current candidate evidence. |
| HUB-074 | Second-audit live gate reconciliation | Candidate pointers: `docs/PLAN_TASK_RECONCILIATION_2026-12-16.md` / `docs/AUDIT_ROUND2_ACCEPTANCE.md`. Open: Verify live plan ownership and current acceptance. |
| HUB-075 | Release v6 candidate verification gate | Candidate pointers: `tools/release_check.py` / `tests/test_release_check_live_smoke.py`. Open: Obtain exact-candidate release and hosted CI receipts. |
| HUB-076 | Decouple strict typing from NumPy stubs on Python 3.11/3.13 | `src/local_ai_hub/agent_identity.py`, `src/local_ai_hub/operator_settings_contracts.py`, `.github/workflows/ci.yml`. Open: verify on the current candidate. |
| HUB-077 | Async job terminal callbacks outside lock & resource telemetry admission | `src/local_ai_hub/async_jobs.py`, `tests/test_async_jobs.py`. Open: verify on the current candidate. |
| HUB-078 | Python 3.13 release dependency constraints | `tools/ci-constraints-py3.13.txt`, `tools/release_check.py`, `.github/workflows/ci.yml`. Open: verify on the current candidate. |
| HUB-079 | Python 3.11 release dependency constraints | `tools/ci-constraints-py3.11.txt`, `tools/release_check.py`, `.github/workflows/ci.yml`. Open: verify on the current candidate. |
| HUB-080 | Python 3.14 alpha compatibility probe | `pyproject.toml` and `.github/workflows/ci.yml` already include Python 3.14. Matrix configuration is source evidence. Hosted execution and wheel/sdist provenance remain separate gates. |
| HUB-081 | CI baseline environment recording and drift prevention | `.github/workflows/ci.yml` already includes Python 3.14. `tools/release_check.py` checks release truth. Hosted baseline drift and exact-candidate CI evidence remain unverified. |
| HUB-082 | Content-addressed SQLite hash index on source_index(content_hash) | `src/local_ai_hub/preprocess_storage.py`. Open: verify on the current candidate. |
| HUB-083 | Search fusion candidate deduplication O(1) hash map | `src/local_ai_hub/search_fusion.py`, `src/local_ai_hub/search_modes.py`, `tests/unit/test_search_mode_fusion.py`. Open: verify on the current candidate. |
| HUB-084 | Search fusion max_input_candidates bounding ceiling | `src/local_ai_hub/search_fusion.py`, `src/local_ai_hub/search_modes.py`, `tests/unit/test_search_fusion.py`, `tests/unit/test_search_mode_fusion.py`. Open: verify on the current candidate. |
| HUB-085 | Evidence merge interval clustering linearized to O(n) | `src/local_ai_hub/evidence_merge.py`, `tests/unit/test_evidence_merge.py`. Open: verify on the current candidate. |
| HUB-086 | Safe line number and score parsing against NaN/inf/bool | `src/local_ai_hub/evidence_merge.py`, `tests/unit/test_evidence_merge.py`. Open: verify on the current candidate. |
| HUB-087 | Evidence merge 10MB file and 50k merged line boundaries | `src/local_ai_hub/evidence_merge.py`, `tests/unit/test_evidence_merge.py`. Open: verify on the current candidate. |
| HUB-088 | Evidence merge provenance & freshness flags | `src/local_ai_hub/evidence_merge.py`, `tests/unit/test_evidence_merge.py`. Open: verify on the current candidate. |
| HUB-089 | Source outline AST semantic consistency (truncated implies partial) | `src/local_ai_hub/source_outline.py`, `tests/unit/test_source_outline.py`. Open: verify on the current candidate. |
| HUB-090 | Source outline byte limits & exact identifier word boundary match | `src/local_ai_hub/source_outline.py`, `tests/unit/test_source_outline.py`. Open: verify on the current candidate. |
| HUB-091 | Idle RAG inventory digest bypass & cadence bounded audit | `src/local_ai_hub/preprocess_rag.py`, `tests/unit/test_preprocess_rag_pending.py`. Open: verify on the current candidate. |
| HUB-092 | Content-addressed preprocessing pipeline disk verification | `src/local_ai_hub/preprocess_rag.py`, `tests/unit/test_preprocess_rag_live_inventory_binding.py`. Open: verify on the current candidate. |
| HUB-093 | Truthful agent host inspection (Codex/Antigravity) | `docs/DASHBOARD_PARITY_PLAN.md` (historical), `desktop/src/views/commands.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-094 | Visibility-aware live health polling with adaptive backoff | `docs/DASHBOARD_PARITY_PLAN.md` (historical), `desktop/src/refresh.rs`, `desktop/src/views/service_health.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-095 | Complete 11->7 dashboard parity plan | `docs/DASHBOARD_PARITY_PLAN.md` (historical), `desktop/src/navigation.rs`, `desktop/src/views.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-096 | Task board & coordination UI in modern dashboard | `desktop/src/views/tasks.rs`, `desktop/src/views/coordination.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-097 | Model manager without automatic downloads | `desktop/src/views/models.rs`, `desktop/src/views/model_library.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-098 | Settings configuration typed snapshot | `desktop/src/views/settings.rs`, `src/local_ai_hub/operator_settings_contracts.py`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-099 | Request state management, error UX, and cancellation | `desktop/src/views/requests.rs`, `desktop/src/transport.rs`, `tests/test_desktop_active_request_identity.py`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-100 | Modern UI visual/a11y and asset tests | `desktop/src/ui_layout_audit.rs`, `desktop/src/ui_visual_review.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-101 | Lightweight CSP-strict frontend assets | `desktop/src/shell.rs`, `desktop/src/theme.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-102 | User guidance & conceptual distinction docs | `docs/INSTALLATION.md`, `desktop/src/i18n.rs`. Historical dashboard preview was user-cancelled; assess the native replacement on the current candidate. |
| HUB-103 | Bilingual retrieval benchmark on local models | `tools/benchmark_search_quality.py`, `tests/test_embedding_retrieval_capability_evidence.py`. Open: requires real bilingual model qualification; historical state was blocked. |
| HUB-104 | Real Codex host-session acceptance | `src/local_ai_hub/generator.py`, `tests/test_mcp_live_wire_schema.py`. Open: requires a live host-session handshake; historical preview was cancelled. |
| HUB-105 | Real Antigravity host-session acceptance | `src/local_ai_hub/generator.py`, `tests/test_antigravity_setup.py`. Open: requires a live host-session handshake; historical preview was cancelled. |
| HUB-106 | Browser automation live permissions and privacy boundary | `src/local_ai_hub/browser_bridge.py`, `tests/acceptance/test_browser_capture_to_vision.py`. Open: requires live browser permission and egress evidence; historically blocked. |
| HUB-107 | RTX 5070 Ti 16GB VRAM coexistence and OOM recovery | `src/local_ai_hub/scheduler.py`, `tests/test_gpu_capacity_lease.py`. Open: requires authorized live GPU coexistence and recovery evidence; historically blocked. |
| HUB-108 | Multiplatform service install/upgrade/uninstall (Linux/macOS) | `tools/setup.py`, `tests/acceptance/test_uninstall_ownership_roundtrip.py`. Open: requires isolated Linux/macOS install, upgrade and uninstall evidence; historically blocked. |
| HUB-109 | Performance observability quality gate runner | `tools/perf_gate.py`, `docs/PERFORMANCE_REGRESSION_BUDGET.md`. Open: synthetic gate exists; repository and model workloads are explicitly not run. |
| HUB-110 | Security and path confinement hardening | `tests/test_release_hardening.py`, `tests/test_audit_release_security.py`. Open: verify on the current candidate. |
| HUB-111 | Consolidated audit acceptance state generator and What Remains report | `tools/generate_audit_acceptance.py` resolves Git HEAD in the candidate root and fails closed on timeout. `tests/test_audit_acceptance_truth.py`: 19 scoped tests passed. Candidate-bound trusted receipts remain a separate gate. |
| HUB-112 | Release v6 candidate hygiene and no-regression closure | `tools/release_check.py`, `tools/selftest.py`, `tests/test_release_candidate_status.py`. Open: require exact-candidate release, self-test and hosted CI evidence. |
| HUB-113 | Pytest smoke and cache I/O | Historical handoff path is absent from this checkout; its recorded result was 12/12 platform smoke and `tests/conftest.py`. Recheck current matrix. |
| HUB-114 | Opt-in test-result cache (with 137) | Historical handoff: `--test-result-cache`, `NO_TEST_CACHE=1`; signature covers source, fixtures, config and platform. Current acceptance unverified. |
| HUB-115 | Critical rollback coverage | Historical handoff: CI critical cohort includes `tests/test_command_rollback.py`; historical coverage ratchet needed fresh CI. |
| HUB-116 | Dashboard model API contract (with 123) | Historical handoff: `ui_static/app.js` reads `/api/models` list DTO; no digest/VRAM readiness inferred. Live E2E unverified. |
| HUB-117 | Dashboard telemetry pagination | Historical handoff: `ui_static/app.js` uses timeline cursor and `has_more`; live E2E unverified. |
| HUB-118 | Host registration inspection (with 119/135) | Historical handoff: `dashboard_frontend.py` reads Codex TOML and Antigravity JSON, bounded and symlink-rejecting. Live handshake unverified. |
| HUB-119 | Host registration inspection (with 118/135) | Historical handoff: Registration, skills, installation and handshake remain separate. Historical implementation; live integration unverified. |
| HUB-120 | Release evidence gate (with 134/140) | `tools/generate_audit_acceptance.py` resolves candidate HEAD and rejects missing evidence. `tests/test_audit_acceptance_truth.py`: 19 scoped tests passed. Trusted CI/artifact binding for the exact SHA remains unverified. |
| HUB-121 | RAG source-change races (with 138) | Historical handoff: `preprocess.py` CAS invalidation and `rag.py` cache override checks. Fault injection during embedding and SQL publication remains open. |
| HUB-122 | Dashboard request cancellation | Historical handoff: `ui_static/app.js` supports abort/timeout, latest-wins and HTTP 200 application errors. Live browser E2E unverified. |
| HUB-123 | Dashboard model API contract (with 116) | Historical handoff: `ui_static/app.js` consumes actual model list DTO. Live E2E unverified. |
| HUB-124 | Dashboard behavior (with 132) | Historical handoff: `tests/test_dashboard_runtime_contracts.py` exercises JS with API DTOs. Full backend/browser E2E remains open. |
| HUB-125 | Root-scoped task pagination | `src/local_ai_hub/agent_task_core.py` filters persisted tasks by root before bounded pagination. `tests/test_task_root_pagination_scale.py`: 4 scoped tests passed with mixed persisted roots. Large production repositories remain unmeasured. |
| HUB-126 | Modern dashboard parity | [Historical followup](handoffs/2026-11-15-fifth-audit-followup.md) identifies 11→7 parity gaps including Work, Coordination, Models, Bundles, Settings and denied/offline states. Native browser acceptance unverified. |
| HUB-127 | PHP structural search and continuation (with 139) | `src/local_ai_hub/structural_search.py` and `tests/test_structural_search_php_contract.py`: 16 scoped tests passed for PHP structure and revision-safe continuation. No candidate-wide acceptance implied. |
| HUB-128 | Evidence truncation and recovery (with 129) | `src/local_ai_hub/evidence_merge.py` bounds verified source reads and retains explicit incomplete ranges. `tests/unit/test_evidence_merge.py` and `tests/test_evidence_merge_stale_metadata.py` provide scoped coverage; 7 targeted public root/hash and projection checks passed. |
| HUB-129 | Evidence provenance and reauthorization (with 128) | `src/local_ai_hub/evidence_merge.py` checks root confinement and content hashes before recovery; projections retain truthful ranges. `tests/unit/test_evidence_merge.py` and `tests/test_evidence_merge_stale_metadata.py`: 7 targeted checks passed. Candidate-wide public acceptance remains unverified. |
| HUB-130 | CI fresh test evidence (with 131) | `.github/workflows/ci.yml` records test artifacts. Hosted required matrix and fresh exact-candidate evidence remain unverified. |
| HUB-131 | CI fresh test evidence (with 130) | `.github/workflows/ci.yml` records fresh cache mode and CI artifacts. Local scoped test results do not establish the hosted required matrix. |
| HUB-132 | Dashboard behavior (with 124) | Historical handoff: JS/API DTO tests and host inspection existed historically. Full browser E2E remains open. |
| HUB-133 | Full-pipeline performance | `tools/pipeline_performance_probe.py` supports an isolated 100-file CPU pilot. This pilot does not establish cold/warm 10k/100k workloads, RSS/I/O or installed model/vector-store performance; those remain unverified. |
| HUB-134 | Release evidence gate (with 120/140) | `tools/generate_audit_acceptance.py` and `tests/test_audit_acceptance_truth.py` cover fail-closed candidate binding locally. Trusted hosted CI receipts and artifact digests for the exact SHA remain unverified. |
| HUB-135 | Host registration inspection (with 118/119) | Historical handoff: Historical TOML/JSON inspection distinguishes registration from live handshake. Current host integration unverified. |
| HUB-136 | Companion skill ownership | Historical handoff: `tests/test_companion_skill_installation.py` covers frontmatter, idempotence, user changes and MCP-only. Three-platform install/update/uninstall remains unverified. |
| HUB-137 | Opt-in test-result cache (with 114) | Historical handoff: Historical `--test-result-cache` and `NO_TEST_CACHE=1` protect authoritative runs. Current acceptance unverified. |
| HUB-138 | RAG index recovery (with 121) | Historical handoff: Historical idle fingerprint includes RAG file/chunk counts. Restart, concurrent writers, symlink swap and missing chunks need fault-injection proof. |
| HUB-139 | PHP structural search and continuation (with 127) | `src/local_ai_hub/structural_search.py` and `tests/test_structural_search_php_contract.py`: 16 scoped tests passed, including namespaces, multiline declarations, comments and revision guards. Candidate-wide acceptance remains separate. |
| HUB-140 | Release evidence gate (with 120/134) | Historical handoff: Followup requires exact SHA, trusted CI and wheel/sdist/provenance checks. Current release acceptance unverified. |

### Remaining acceptance boundaries

- HUB-002/065/108/136 require platform-specific install, checkout or recovery evidence. Windows or Linux results cannot establish macOS acceptance.
- HUB-008/067/068/103/107 require authorized physical model, GPU and retrieval workloads. Native metadata alone cannot establish qualification.
- HUB-066/069/070/104/105 require real browser or host-session evidence. Static registration is insufficient.
- HUB-121/138 and HUB-128/129 need current fault-injection and cross-surface recovery evidence. Preserve revision and authorization checks.
- HUB-124/126/132 need native interaction and installed behavior evidence. Fixture rendering is a separate boundary.
- HUB-133 needs real cold/warm pipeline measurements and resource observations.
- Unidentified individual findings require the original audit text before closure.

## Local AI Hub HUB-001–030 Audit Roadmap Implementation

Plan `plan_8a8d211b8ccc`, lifecycle `active`, revision `73ed45fd61da067dfb3953251b3524a8c29ee0254a5a6f78939f6d50d39af651`.

| Task | Status | Title |
| --- | --- | --- |
| `task_hub_002` | blocked | HUB-002 P0: Gitlink fixture without submodule manifest |
| `task_hub_001` | done | HUB-001 P0: CI pyflakes fail in scheduler |
| `task_hub_005` | done | HUB-005 P1: Preprocess cache identity / invalidation |
| `task_hub_008` | in_progress | HUB-008 P1: GPU/CPU/NPU inference admission & unload |
| `task_hub_006` | done | HUB-006 P1: Bounded workers / admission |
| `task_hub_007` | done | HUB-007 P1: Atomic state lifecycle / crash recovery |
| `task_hub_009` | done | HUB-009 P1: Evidence/verification integrity |
| `task_hub_010` | done | HUB-010 P1: Local security and debug data protection |
| `task_hub_011` | done | HUB-011 P1: API schema and operation registry |
| `task_hub_012` | done | HUB-012 P2: Rozdělení monolitů v 5 nezávislých slices |
| `task_hub_013` | done | HUB-013 P2: Type safety rollout |
| `task_hub_014` | done | HUB-014 P2: SQLite repository boundaries |
| `task_hub_015` | done | HUB-015 P2: Tool schema / token budget guard |
| `task_hub_016` | done | HUB-016 P1: Frontend build-out a parity harness |
| `task_hub_017` | done | HUB-017 P1: Design system + responsive shell |
| `task_hub_018` | done | HUB-018 P1: Overview health/action redesign |
| `task_hub_019` | done | HUB-019 P1: Projects + indexing detail |
| `task_hub_020` | done | HUB-020 P1: Agent integrations diagnostics |
| `task_hub_021` | done | HUB-021 P1: Model manager and Laya Studio |
| `task_hub_022` | done | HUB-022 P1: Tasks/coordination/receipts experience |
| `task_hub_023` | done | HUB-023 P1: Settings Basic/Advanced and contextual help |
| `task_hub_024` | done | HUB-024 P2: Diagnostics, timelines and token savings |
| `task_hub_025` | done | HUB-025 P1: Browser-assisted setup wizard |
| `task_hub_026` | done | HUB-026 P1: Update / rollback assistant |
| `task_hub_027` | done | HUB-027 P1: Valid reproducible E2E / eval baseline |
| `task_hub_028` | done | HUB-028 P1: True local model capability matrix |
| `task_hub_029` | done | HUB-029 P2: Docs and release onboarding |
| `task_roadmap_001_030` | blocked | Local AI Hub HUB-001–030 Roadmap Execution |

## Implement 2026-11-12 second audit HUB-031–048

Plan `plan_951fb1e76b30`, lifecycle `active`, revision `300c4e2d71e938d3c2316cc14d65f487516b67a1ced8f0d0033a9bf95359c171`.

| Task | Status | Title |
| --- | --- | --- |
| `task_browser` | blocked | HUB-036–042 Browser evidence, privacy, and permission contracts |
| `task_embeddings` | blocked | HUB-046, 048 Embedding qualification and second-round acceptance |
| `task_installer` | done | HUB-031–035 Installer safety and reversible agent ownership |
| `task_retrieval` | done | HUB-043–045, 047 Search evidence and FTS failure semantics |

## Encrypted Local AI Hub diagnostic export

Plan `plan_a169449339bc`, lifecycle `active`, revision `2ed98cb88b9df85379c5b64a5b7ffea1175c528d56884c0e1f359ed9614d4bf6`.

| Task | Status | Title |
| --- | --- | --- |
| `task_export_diagnostics` | in_progress | Expand encrypted diagnostics export into full support ZIP |

## Implement 2026-11-12 audit roadmap

Plan `plan_a543955bee5d`, lifecycle `archived`, revision `921fc1e2cc691fc85c4e6af6d89e8063f9cd1dcad6ec714efb1a7e3d16e06746`.

| Task | Status | Title |
| --- | --- | --- |
| `task_install` | planned | Onboarding HUB-025–026 |
| `task_contracts` | in_progress | Architecture HUB-011–015 |
| `task_p0` | in_progress | Release blockers HUB-001–004 |
| `task_quality` | planned | Evidence and release HUB-027–030 |
| `task_ui` | planned | Frontend HUB-016–024 |
| `task_p1` | in_progress | Runtime correctness and security HUB-005–010 |

## Cross-vendor retrieval acceleration

Plan `plan_ad8164af4995`, lifecycle `active`, revision `ec2c6e7a36f4201bede05dceec8576bdbf3e48a61f1ba7ed894acc4975151296`.

No tasks on board.

## Antigravity automatic setup

Plan `plan_antigravity_auto_setup`, lifecycle `completed`, revision `503e9e8cb75d7902140524077e9ed14681b9f471d926bc134decd2aa874a4ff2`.

| Task | Status | Title |
| --- | --- | --- |
| `task_antigravity_install` | done | Automatic Antigravity setup |

## Audit Round 3: findings and remediation plan (commit 2176b0e)

Plan `plan_audit_round3_fixes_20261108`, lifecycle `archived`, revision `43c6a65523045652f03a7b912f66f5ac5f6ce8fa1f2b131e1cede18918dd2c99`.

No tasks on board.

## Audit Round 4: fixes (commit 2176b0e)

Plan `plan_audit_round4_fixes_20261108`, lifecycle `draft`, revision `f94f30eac3cd81ed5463bb143a7094e2700473170954dfa12cf9dbd51c89a620`.

| Task | Status | Title |
| --- | --- | --- |
| `task_t01_evidence_integrity` | done | A01+A17 — EvidenceStore: source_verified a path confinement |
| `task_t02_evidence_hash_streaming` | done | A02 — EvidenceStore: inkrementální hashování souborů |
| `task_t03_worktree_locking` | done | A03+A04 — Worktrees: zjišťování a ruční odemykání zámků |
| `task_t05_learning_state_machine` | blocked | A06 — LearningStore: vynucené stavové přechody |
| `task_t04_stash_ownership` | done | A05 — TransactionStashHook: identita vlastního stashe |
| `task_t06_learning_atomicity` | done | A07 — LearningStore: atomický zápis event+projekce |
| `task_t07_slo_success_rate` | done | A08 — LearningStore: SLO min_success_rate jako agregace |
| `task_t08_contract_mapping` | done | A09 — ConsistencyGuard: párování backend/frontend kontraktů |
| `task_t09_guard_reuse` | done | A10+A11 — ConsistencyGuard: recyklace reuse candidates a analysis_status |
| `task_t10_fencing_contention` | done | A12 — Work fencing: izolace SQLite per projekt |
| `task_t11_snapshot_optimization` | done | A13 — Transaction snapshot: snížení I/O průchodů |
| `task_t12_quality_receipts` | done | A14 — Model quality: silné evaluation receipts |
| `task_t13_lint_completeness` | done | A15 — SpeculativeLint: explicitní příznak zkrácení |
| `task_t14_audit_contracts` | done | A16 — completion_audit(): typově přísné boolean výsledky |

## Audit Round 5: fixes and regression tests (commit 2176b0e)

Plan `plan_audit_round5_fixes_20261108`, lifecycle `draft`, revision `042b5aac67134e940b1d810ca9b932f5924aaf74aff5731f9a89fb9a5ea76a6c`.

| Task | Status | Title |
| --- | --- | --- |
| `task_b01_root_family_admission` | done | B01 — Root-family reservation ownership: zamezení dvojímu uvolnění |
| `task_b02_model_policy` | done | B02 — Model memory policy: přesná klasifikace velikosti modelu |
| `task_b03_php_psr4_discovery` | done | B03 — PHP dependency resolver: podpora Composer PSR-4 use imports |
| `task_b04_b05_unified_language_registry` | done | B04+B05 — Unified language registry a multilingvální source-context detekce |
| `task_b06_b07_b18_import_resolvers` | done | B06+B07+B18 — Import resolvery: TypeScript NodeNext, Rust nested mod a Go root package |
| `task_b08_b19_indexed_dependency_lookup` | done | B08+B19 — Indexed dependency lookup a přesný C# namespace matching |
| `task_b10_output_integrity` | blocked | B10 — Runtime output integrity: ochrana zdrojového kódu před nežádoucí substitucí |
| `task_b09_circuit_breaker_generations` | done | B09 — Circuit breaker generations: ochrana před opožděnými half-open výsledky |
| `task_b11_speculative_inference_observability` | done | B11 — Speculative inference observability: reálný stav a správná volba modelů |
| `task_b13_recovery_journal_cas` | blocked | B13 — Recovery journal terminal CAS: ochrana neměnnosti dokončených výsledků |
| `task_b12_response_size_contract` | done | B12 — Response size contract: tvrdý limit výstupní obálky a budget_rejected |
| `task_b14_retrieval_evaluation_contract` | done | B14 — Retrieval evaluation contract: oddělení path_only a symbol_ast benchmarků |
| `task_b15_b16_vision_contracts` | done | B15+B16 — Vision contracts: podpora custom JSON schema a multilingvální fix intent |
| `task_b17_warmup_lifecycle` | done | B17 — Context warmup lifecycle: zamezení blokování po chybě nebo timeoutu |

## Audit Round 6: fixes and regression tests (commit 2176b0e)

Plan `plan_audit_round6_fixes_20261108`, lifecycle `draft`, revision `9346e9c0b94784076123474a06c61782eee7f3462b9ff402e119140252cb2a9d`.

| Task | Status | Title |
| --- | --- | --- |
| `task_c01_c05_proof_immutability` | in_progress | P0-B: Proof immutability a adopce úloh (C01, C05) |
| `task_c04_gpu_lease_lifecycle` | in_progress | P0-A: GPU lease lifecycle, unnecessary reservations, and stale outcome recovery |
| `task_c02_c03_pipeline_contracts` | done | P1-A: Pipeline stage contracts a confidence gate (C02, C03) |
| `task_c06_c07_preprocess_retry_schema` | in_progress | P1-B: Preprocessing retry a schema validace (C06, C07) |
| `task_c08_c09_c10_c11_c13_c14_p2_fixes` | in_progress | P2: Optimalizace a opravy stability (C08-C11, C13-C14) |
| `task_c12_gpu_offload_admission` | in_progress | P1-C: Background GPU admission offload kontrola (C12) |
| `task_regression_test_suite_round6` | in_progress | Regresní testovací matice T6-01 až T6-14 |

## Local AI Hub canonical cleanup

Plan `plan_canonical_cleanup_20261124`, lifecycle `archived`, revision `638156fd949af6719eddb2ecb07774705d404a2ca7e802df3d45e43a537a4da8`.

| Task | Status | Title |
| --- | --- | --- |
| `task_integrated_acceptance` | planned | Verify integrated cleanup against full goal |
| `task_migration_boundary` | planned | Make update migrations sole old-format reader |
| `task_cleanup_inventory` | in_progress | Inventory contracts, legacy paths, generators, and ballast |
| `task_reconcile_docs` | planned | Reconcile operator documentation and historical evidence |
| `task_remove_proven_ballast` | planned | Remove proven dead code and repository ballast |
| `task_remove_runtime_compat` | planned | Remove retired runtime aliases and compatibility paths |
| `task_unify_generators` | planned | Unify MCP, provider, skill, and instruction generation |

## Caveman instruction compression

Plan `plan_caveman_instructions`, lifecycle `completed`, revision `cb835d3af3ca1bc04db47fb701b325723fec56819cef025d74369f726472e55f`.

| Task | Status | Title |
| --- | --- | --- |
| `task_caveman_cli` | done | Complete Caveman compression and repair task binding |

## Unified Local AI Hub completion plan

Plan `plan_e2840d6c5f47`, lifecycle `active`, revision `ad6ba78ae4ae3615c3c85de494b27e451246839e0ed8c7b5d3fc4c663cc3c873`.

| Task | Status | Title |
| --- | --- | --- |
| `task_audits` | in_progress | Close still-valid audit findings HUB-001 through HUB-140 |
| `task_canonical_cleanup` | in_progress | Unify and clean Local AI Hub |
| `task_features` | done | Reconcile remaining specification-led features |
| `task_host` | in_progress | Complete startup, client, and host-neutral shadow acceptance |
| `task_inventory` | in_progress | Reconcile all specs, audits, handoffs, and open plans |
| `task_laya` | in_progress | Finish Laya shadow capture and evaluation gates |
| `task_ops_release` | in_progress | Complete operational safety and final release evidence |
| `task_runtime` | in_progress | Align managed Hub runtime with current preprocessing source |

## Preprocessing file-card fine-tuning pilot

Plan `plan_eed2783af553`, lifecycle `draft`, revision `0ae0f4fe5902528ffbc67aaf5fd53acee48102ec2f4f65f88c714e70b6f93c0a`.

| Task | Status | Title |
| --- | --- | --- |
| `task_preprocessing_card_pilot` | done | Export existing preprocessing and embedding cards |

## Close missing evaluation prompt scenarios

Plan `plan_eval_prompt_gaps_20261108`, lifecycle `active`, revision `b5c3c878833cfd4ea3697754f380d23f2907a4042cce38189f67e91607ef71bc`.

| Task | Status | Title |
| --- | --- | --- |
| `task_coverage` | in_progress | Audit and stress-test prompt catalog |

## Installer FP4 model audit and routing

Plan `plan_f0c6b798eaa8`, lifecycle `archived`, revision `07532d3700285e8cbe7450dad28dcbbe630ba2963e7c0dabf40213b4efd32210`.

No tasks on board.

## Preprocessing progress overview

Plan `plan_f0cdfd4d6330`, lifecycle `draft`, revision `fcd81e432ad48bcc8b942770ced0defff9fbac4e859b1bd72a646700d0393881`.

| Task | Status | Title |
| --- | --- | --- |
| `task_active_repository_priority` | in_progress | Priorita aktuálně používaných repozitářů |
| `task_dashboard_progress` | in_progress | Přestavět přehled preprocessingu |
| `task_receipt_bridge` | blocked | Opravit cestu k ověřovacím záznamům |

## Local AI Hub: Fourth delta audit and implementation plan (HUB-076-112)

Plan `plan_fourth_audit_20261114`, lifecycle `completed`, revision `5bb939ffaec3c7450e3985a8315008318081f08668a7719578d433829eb2957f`.

| Task | Status | Title |
| --- | --- | --- |
| `task_wave1_ci_and_data` | done | Wave 0 & 1: CI, async jobs, search, evidence merge a preprocess (HUB-076-079, HUB-082-088, HUB-092) |
| `task_wave2_quality_and_perf` | done | Wave 2: Kvalita a vykon (HUB-089-091, HUB-109) |
| `task_wave4_live_hardware` | done | Wave 4: Live operation, hardware, and remaining integrations (HUB-103, 106-108) |
| `task_wave5_final_release` | done | Wave 5: Security, evidence, packaging a release uzaverka (HUB-080-081, HUB-110-112) |

## Git Change Intelligence & Commit Orchestration

Plan `plan_git_change_intelligence`, lifecycle `active`, revision `fe45e7c8f6839374a389ea2b75574d93280dda345a054e032dc9732c17ed9246`.

| Task | Status | Title |
| --- | --- | --- |
| `task_gci_audit_and_architecture` | in_progress | Complete GCI requirements and PR #11 acceptance |

## Git Change Intelligence end-to-end

Plan `plan_git_change_intelligence_completion`, lifecycle `active`, revision `a4b0c85daeefa308b1a31efad0751a85736b9b23509a0367edf7e21a331877b4`.

| Task | Status | Title |
| --- | --- | --- |
| `task_gci_completion` | in_progress | Close GCI end-to-end acceptance |

## Git-first unified project intelligence V4

Plan `plan_git_first_project_intelligence_v4`, lifecycle `active`, revision `4eb186374e7f3528fc9ffd71ee7dc15042c3c6d9b7376e58ed11cdfe825b1902`.

| Task | Status | Title |
| --- | --- | --- |
| `task_v4_business` | in_progress | Complete business intelligence and human workflow |
| `task_v4_cutover` | in_progress | Complete canonical Git-backed durable state |
| `task_v4_e2e` | in_progress | Close E2E, security, quality, and release gates |
| `task_v4_master` | in_progress | Integrate completed change into master |

## Publish selected models and auto-provision on demand

Plan `plan_hf_model_provision_20261123`, lifecycle `active`, revision `d885c05ccc131a8d748af3e09f20692dcd090fd916681167e56d3ac56b72f543`.

| Task | Status | Title |
| --- | --- | --- |
| `task_lazy` | in_progress | Wire pinned first-use downloads |
| `task_publish` | in_progress | Publish and verify Hugging Face repos |
| `task_stage` | in_progress | Stage selected inference artifacts |

## Bound stale RAG cleanup and restore MCP responsiveness

Plan `plan_hub_mcp_responsiveness`, lifecycle `archived`, revision `7f0b32bfa0b25164cccac92d6e8349849c256f1b0c277bdca500b56b2c1957d1`.

| Task | Status | Title |
| --- | --- | --- |
| `task_repair_stale_rag_cleanup` | done | Batch stale RAG reference invalidation |

## Local AI Hub: fix completion, installation and release

Plan `plan_lah_5_1_0_release_finalization`, lifecycle `completed`, revision `9409b239c1581b8bee2c0cc2200d26c7acae549aa93a9579bdf09693dd9c07f0`.

| Task | Status | Title |
| --- | --- | --- |
| `task_audit_ci_checkpoint` | done | P1: CI #369 selhává na checkpoint kontraktu |
| `task_audit_coord_plan_discoverability` | done | P2: dostupné plánové operace chybí v popisu MCP |
| `task_audit_lease_drive_relative_root` | done | P2: prověřit drive-relative root v lease store na POSIX |
| `task_audit_plan_budget_projection` | done | P1: plan_get ztrácí plán a revizi při limitu |
| `task_audit_plan_intent_capacity` | done | P2: ověřit kapacitu a obnovu zápisů plánů |
| `task_audit_plan_write_path_race` | done | P1: prověřit závod cesty při zápisu plánů |
| `task_audit_preprocessing_probe` | done | P1: preprocessing.stats timeout degraduje status |
| `task_audit_rag_diagram_path_race` | done | P1: prověřit závod kontroly cesty při RAG diagram ingest |
| `task_audit_remaining_coverage` | done | P1: dokončit pokrytí celého Hubu a evidenci |
| `task_audit_search_context_fallback` | done | P2: Python fallback search ignoruje context_lines |
| `task_audit_security_docs_trust` | done | P2: bezpečnostní dokumentace protiřečí výchozímu trust modelu |
| `task_audit_security_triage` | done | P2: roztřídit bezpečnostní nálezy a pokrytí |
| `task_audit_slow_search` | done | P2: dlouhé search/solve a HTTP 503 |
| `task_audit_surface_doc_parity` | done | P3: ověřit dokumentované a skutečné MCP rozhraní |
| `task_audit_token_efficiency` | done | P2: ověřit zápornou bilanci a využití modelů |
| `task_dashboard-7256b236-c512-4089-945a-afb6afe8a9f9` | done | Dokončit opravy, instalaci a release Local AI Hubu |

## Local AI Hub 8.1.0 Completion & Verification

Plan `plan_lah_8_1_0_completion`, lifecycle `completed`, revision `792ff2cf3edfd3fde130846d1d7c8263e8f31ca856c069556a4a5d3ea3318b13`.

| Task | Status | Title |
| --- | --- | --- |
| `task_etapa_0` | completed | Etapa 0: Restore CI and release credibility |
| `task_etapa_1` | completed | Etapa 1: Security, data protection, operational durability |
| `task_etapa_2` | completed | Etapa 2: Local AI Correctness, Preprocessing, RAG & Providers |
| `task_etapa_3` | completed | Etapa 3: Architecture, Type Safety & Maintainability |
| `task_etapa_4` | completed | Etapa 4: Performance Optimizations & High-Value Extensions |
| `task_final_verification` | completed | Final Independent Verification & Release Gate |

## Local AI Hub automatic releases and updates

Plan `plan_managed_autoupdates`, lifecycle `active`, revision `22d3337b34821e9cffefac0fc7c304a6a9d9f46a68873a814981fb91124e6bb9`.

| Task | Status | Title |
| --- | --- | --- |
| `task_verify` | in_progress | Verify and document operational workflow |
| `task_migrations` | completed | Apply consecutive offline migrations and recover |
| `task_updater` | completed | Update managed installs in a service window |
| `task_versioning` | completed | Automate release versioning |

## Plan-led work skill and Hub installation

Plan `plan_plan_led_work_skill`, lifecycle `completed`, revision `a1b65a3999bdeb4930e2ef83f127464adcc36244df208d8cbf1d5b335ea4554f`.

| Task | Status | Title |
| --- | --- | --- |
| `task_continuity_protocol` | done | Add clarification, continuity, and progress protocol |
| `task_global_skill` | done | Create and install plan-led-work skill |
| `task_ledger_and_done_reuse` | done | Add requirement ledger and verified-done reuse |
| `task_wire_existing_hub_actions` | done | Wire skill to existing Hub operations and verify |

## PR #10 — Native desktop replacement

Plan `plan_pr10_native_desktop`, lifecycle `active`, revision `937cb21e4928b3feb878e44082c34a81a30d5e88573ec36ec12cf1241eae5913`.

| Task | Status | Title |
| --- | --- | --- |
| `task_pr10_completion` | in_progress | Complete the native desktop cutover |
| `task_pr10_observability_workspace` | completed | Complete native operational observability and diagnostic journeys |
| `task_pr10_sync_master` | completed | Synchronize PR branch with current master |
| `task_pr10_ux_acceptance` | in_progress | Verify UX, accessibility and performance |
| `task_pr10_ux_foundation` | in_progress | Implement shared desktop UX foundation |
| `task_pr10_ux_inventory` | in_progress | Audit canonical workflows and PR #11/#12 |
| `task_pr10_ux_journeys` | in_progress | Complete operator workflow journeys |
| `task_pr10_ux_operations` | completed | Make operations independently navigable and cancellable |

## Agent prompt stress suite: complete audit and second iteration

Plan `plan_prompt_stress_coverage_followup_20261107`, lifecycle `completed`, revision `95b50a50319adbb91a45627c25d13cd7d40e835eed7045ed679137bfd0f03a1d`.

| Task | Status | Title |
| --- | --- | --- |
| `task_audit_coverage` | completed | Audit 105 prompts and reconcile execution evidence |
| `task_correct_findings` | completed | Repair confirmed production and fixture defects |
| `task_deploy_verify` | completed | Install, restart Hub, and verify repaired behavior |
| `task_gap_scenarios` | completed | Add missing practical scenarios and current coverage matrix |
| `task_isolated_iteration` | completed | Run second isolated-chat iteration for unresolved practical cases |

## Release dashboard CRUD smoke · edited

Plan `plan_release_dashboard_smoke_20261028`, lifecycle `archived`, revision `cf4e61d920db6fd0d404119b60e317ed02b089e3e0ab804d790660025128a60e`.

| Task | Status | Title |
| --- | --- | --- |
| `task_dashboard-bf8f54b9-6843-4d0b-9ae5-8d6e0f92a383` | planned | Dashboard task persistence smoke · edited |

## Release dashboard CRUD smoke 2026-10-29

Plan `plan_release_dashboard_smoke_20261029_codex`, lifecycle `archived`, revision `2f971b8345b85da64c1bcc479985d0fc7da037b2d50fe3bae67f1ad6fe42ec9e`.

| Task | Status | Title |
| --- | --- | --- |
| `task_dashboard-8ae50b24-e8b6-46ea-9c06-d0d681e83a9a` | planned | CRUD smoke task (edited) |

## Smart, Fast and Polyglot Preprocessing Pipeline

Plan `plan_smart_polyglot_preprocessing`, lifecycle `draft`, revision `b2f8f3c44f7b871bfd1b2bd91ce76093e6e775d48669a93c578e7247abda0f27`.

No tasks on board.

## SQLite factory and performance optimization

Plan `plan_sqlite_unify_and_performance_20261108`, lifecycle `draft`, revision `a00f858e2a1a180bed5f971ec5e5dc4e36d47dee3852fa9bb7f58a94d0ae6c01`.

| Task | Status | Title |
| --- | --- | --- |
| `task_audit_loops` | completed | Prověrka 80 smyček while True |
| `task_logging` | completed | Nahradit print logováním |
| `task_plan_rules` | completed | Pravidla správy generovaných plánů |
| `task_verify` | in_progress | Finální verifikace a testy |
| `task_sqlite_unify` | completed | Sjednotit SQLite připojení přes továrnu |
| `task_test_suite` | completed | Pomalé testy a rychlá testovací sada |

## Technical audit v6.0.0 and prioritized fix plan (commit 2176b0e)

Plan `plan_technical_audit_v6_20261108`, lifecycle `draft`, revision `1e2cf2bf43bfcdfcec31e11ddb7bf57378a78530a8151ece405c05fcb69f5beb`.

| Task | Status | Title |
| --- | --- | --- |
| `task_p0_ci_pyflakes` | completed | P0-1: Opravit CI pyflakes varování |
| `task_p0_model_timeout` | completed | P0-2: Opravit regresní test test_owned_model_timeout_reports_bounded_worker_stderr |
| `task_p0_upgrade_contract` | completed | P0-3: Sjednotit upgrade kontrakt v6.0.0 |
| `task_p1_ab_evaluation` | in_progress | P1-5: Provést A/B evaluaci reálné úspory tokenů a latence Hubu |
| `task_p1_feature_defaults` | done | P1-1: Sjednotit feature defaults |
| `task_p1_fingerprint_profile` | completed | P1-2: Profilovat a optimalizovat Git fingerprint na vyhledávací cestě |
| `task_p1_gpu_admission` | in_progress | P1-6: Zátěžové testy GPU admission a model routingu |
| `task_p1_query_classification` | completed | P1-3: Zlepšit klasifikaci dotazů v search_modes |
| `task_p1_rag_lifecycle` | completed | P1-4: Stabilizovat RAG embedding space a GPU reservation lifecycle |
| `task_p2_opencode_e2e` | cancelled | P2-1: Dokončit OpenCode E2E integraci |
| `task_p2_modularize` | in_progress | P2-3: Postupně rozdělit velké moduly |
| `task_p2_sqlite_factory` | completed | P2-2: Sjednotit SQLite přístup přes sqlite_support.py |

## Prevent telemetry summary timeout from degrading Hub status

Plan `plan_telemetry_summary_health`, lifecycle `completed`, revision `5f220bdbb2167d6d7a294124f8636df9fb68aece089573bf8736687af25f06b1`.

| Task | Status | Title |
| --- | --- | --- |
| `task_telemetry_summary_fix` | done | Fix recurring telemetry.summary status degradation |

## Verified Execution Engine completion

Plan `plan_vee_completion`, lifecycle `active`, revision `dc8055769f7b8cb2aff1b77134cf800dfa211fd2afa42bd2bca660abb4e0a58d`.

| Task | Status | Title |
| --- | --- | --- |
| `task_desktop_ci_legacy` | in_progress | Finish desktop parity, migration, and release gates |
| `task_host_continuation` | blocked | Verify host hooks and stagnation detection |
| `task_graph_steering` | completed | Reconcile graph steering and replay |
| `task_invalidation_retrieval` | completed | Implement selective invalidation and retrieval |
| `task_problem_workflow` | completed | Complete authenticated problem dispositions |
| `task_semantic_evaluation` | completed | Add semantic critic and seeded-defect evaluation |
| `task_semantic_graph` | completed | Complete semantic dependencies and hierarchy |
| `task_typed_receipts` | completed | Remove criterion-name evidence inference |

## Recheck on 2026-12-17

The supported plan APIs returned 45 plans and 201 tasks. All plan revisions
and task statuses matched the snapshot above. Compact boards omitted 34
entries from their displayed columns. Exact task-ID queries recovered all
34. Status totals were 12 blocked, 40 completed, 51 in progress, 86 done,
11 planned and 1 cancelled.

Two IDs occur in distinct plans. `task_gci_audit_and_architecture` appears
in `plan_7022c137eeae` and `plan_git_change_intelligence`. Their GCI scopes
overlap and require owner-aware reconciliation before archival.
`task_verify` appears in `plan_managed_autoupdates` and
`plan_sqlite_unify_and_performance_20261108` for separate work.
Use the plan ID together with the task ID when referring to these entries.
Matching board state does not establish the underlying acceptance evidence.

### Duplicate ID review

The exact-ID board views on 2026-12-17 distinguish these records by plan.
All four remain in progress.

| Plan and task | Scope and remaining acceptance |
| --- | --- |
| `plan_7022c137eeae` / `task_gci_audit_and_architecture` | GCI master implementation and matched provider usage/quality evidence. External provider measurement lacks authorization. Exact-head CI and native desktop acceptance remain open. |
| `plan_git_change_intelligence` / `task_gci_audit_and_architecture` | GCI specification and PR #11 acceptance. Current task limits work to implementation and validation on master. Compare its acceptance with the master implementation task before consolidating either. |
| `plan_managed_autoupdates` / `task_verify` | Managed update and operational workflow. Historical CI and candidate references do not establish the current installed upgrade and rollback. |
| `plan_sqlite_unify_and_performance_20261108` / `task_verify` | SQLite performance and correctness validation. Focused suites passed historically; final critical cohort, platform and package gates remain open. |

The two `task_verify` records have independent scopes and must remain distinct.
The GCI records overlap. Their acceptance and ownership require explicit
reconciliation before either is archived.

### Current audit acceptance crosswalk

The canonical plan is `plan_e2840d6c5f47`. The tasks below track the
remaining work for each finding. A finding can span several tasks. The audit
contains the source checkpoints and limitations. Task status applies to the
task's scope, and does not establish acceptance of the whole finding.

| Finding | Canonical tasks | Remaining acceptance |
| --- | --- | --- |
| F1 Business intelligence | `task_runtime`, `task_audits` | Independently reviewed representative holdout and live semantic quality on the installed candidate. Unsupported dynamic behavior stays explicit. |
| F2 Canonical state | `task_runtime`, `task_ops_release` | Installed multi-host migration and recovery acceptance. Independent clone and worktree source tests provide partial evidence. |
| F3 Verification and Git intelligence | `task_audits`, `task_ops_release` | Exact-tree receipts and real host Stop handoff on the final candidate. |
| F4 Profile-aware execution | `task_runtime` | Installed profile and actual model/device execution and unload evidence. |
| F5 Laya and providers | `task_laya` | Independently labeled holdout, predeclared thresholds and live provider qualification. |
| F6 Native desktop and setup | `task_host` | Installed accessibility and keyboard journeys on supported hosts. |
| F7 Installer and recovery | `task_ops_release` | Installed upgrade and rollback on the supported platforms. |
| F8 Git change intelligence | `task_audits`, `task_ops_release` | Matched provider usage and quality measurements and installed workflow. See the separate GCI tasks above. |
| F9 Support export | `task_host`, `task_ops_release` | Bound-session privacy review and interactive password display on the installed desktop. |
| F10 Plan reconciliation | `task_inventory` | Resolve remaining individual requirement ownership and duplicate acceptance before archiving source plans. |
| F11 Candidate evidence | `task_ops_release` | Final candidate checks, hosted CI and package provenance. |
| F12 Generated and package parity | `task_canonical_cleanup` | Preserve source/provider parity and verify installed surfaces on the final candidate. |

The source plans in the audit navigation retain their own acceptance criteria.
No source plan is archived by this crosswalk. The focused feature-reconciliation
task `task_features` is done within its recorded scope. The open gates above
remain independently tracked.

### Source-task acceptance links

Exact task-ID board views were checked on 2026-12-18. These links identify
the source tasks carrying the main acceptance gates. The complete task
inventories above retain the other work. A completed source task establishes
only its recorded scope. Current acceptance remains in the crosswalk above.

| Finding | Source plan / task | Board status | Recorded scope |
| --- | --- | --- | --- |
| F1 | `plan_git_first_project_intelligence_v4` / `task_v4_business` | in_progress | Complete business intelligence and human workflow |
| F2 | `plan_git_first_project_intelligence_v4` / `task_v4_cutover` | in_progress | Complete canonical Git-backed durable state |
| F2 | `plan_39c6482fb93b` / `task_state_migration` | completed | Ordered offline state migration framework |
| F3 | `plan_vee_completion` / `task_typed_receipts` | completed | Remove criterion-name evidence inference |
| F3 | `plan_vee_completion` / `task_host_continuation` | blocked | Verify host hooks and stagnation detection |
| F3 | `plan_vee_completion` / `task_semantic_evaluation` | completed | Add semantic critic and seeded-defect evaluation |
| F4 | `plan_382d8377f040` / `task_fp4_inventory` | blocked | Run all-tier FP4 versus Q4 evaluation |
| F5 | `plan_5edb272644b5` / `task_laya_evaluation` | in_progress | Review natural candidates and prepare later paired evaluation |
| F5 | `plan_5edb272644b5` / `task_laya_shadow` | in_progress | Activate Laya across Hub decisions and capture natural outcomes |
| F6 | `plan_pr10_native_desktop` / `task_pr10_ux_acceptance` | in_progress | Verify UX, accessibility and performance |
| F6 | `plan_pr10_native_desktop` / `task_pr10_ux_journeys` | in_progress | Complete operator workflow journeys |
| F7 | `plan_managed_autoupdates` / `task_verify` | in_progress | Verify and document operational workflow |
| F7 | `plan_managed_autoupdates` / `task_updater` | completed | Update managed installs in a service window |
| F7 | `plan_39c6482fb93b` / `task_validation` | completed | Targeted installer validation and plan closeout |
| F8 | `plan_7022c137eeae` / `task_gci_audit_and_architecture` | in_progress | Complete GCI requirements on master |
| F8 | `plan_git_change_intelligence` / `task_gci_audit_and_architecture` | in_progress | Complete GCI requirements and PR #11 acceptance |
| F8 | `plan_git_change_intelligence_completion` / `task_gci_completion` | in_progress | Close GCI end-to-end acceptance |
| F9 | `plan_a169449339bc` / `task_export_diagnostics` | in_progress | Expand encrypted diagnostics export into full support ZIP |
| F10 | `plan_e2840d6c5f47` / `task_inventory` | in_progress | Reconcile all specs, audits, handoffs, and open plans |
| F11 | `plan_lah_8_1_0_completion` / `task_final_verification` | completed | Final Independent Verification & Release Gate |
| F12 | `plan_canonical_cleanup_20261124` / `task_integrated_acceptance` | planned | Verify integrated cleanup against full goal |
| F12 | `plan_canonical_cleanup_20261124` / `task_migration_boundary` | planned | Make update migrations sole old-format reader |
| F12 | `plan_canonical_cleanup_20261124` / `task_unify_generators` | planned | Unify MCP, provider, skill, and instruction generation |

Source plan revisions from those exact views

| Plan | Revision |
| --- | --- |
| `plan_git_first_project_intelligence_v4` | `4eb186374e7f3528fc9ffd71ee7dc15042c3c6d9b7376e58ed11cdfe825b1902` |
| `plan_39c6482fb93b` | `f1fdd300561e2b48c0e866125f957f6b659bcdeaab4250def1431925a0ef7611` |
| `plan_vee_completion` | `dc8055769f7b8cb2aff1b77134cf800dfa211fd2afa42bd2bca660abb4e0a58d` |
| `plan_382d8377f040` | `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf` |
| `plan_5edb272644b5` | `4c64422980a4e324e960603e12fd3eaa5364497cdb87aa14e01861f50cc51bae` |
| `plan_pr10_native_desktop` | `937cb21e4928b3feb878e44082c34a81a30d5e88573ec36ec12cf1241eae5913` |
| `plan_managed_autoupdates` | `22d3337b34821e9cffefac0fc7c304a6a9d9f46a68873a814981fb91124e6bb9` |
| `plan_7022c137eeae` | `c4183f789e0381a3bf38eae71331aadf6940b93d72d602df743ba715e69e4398` |
| `plan_git_change_intelligence` | `fe45e7c8f6839374a389ea2b75574d93280dda345a054e032dc9732c17ed9246` |
| `plan_git_change_intelligence_completion` | `a4b0c85daeefa308b1a31efad0751a85736b9b23509a0367edf7e21a331877b4` |
| `plan_a169449339bc` | `2ed98cb88b9df85379c5b64a5b7ffea1175c528d56884c0e1f359ed9614d4bf6` |
| `plan_e2840d6c5f47` | `645e9c4334a887b6955255a5454b7f64ac9f76fe6a7646a467f7e387e6e5a45c` |
| `plan_lah_8_1_0_completion` | `792ff2cf3edfd3fde130846d1d7c8263e8f31ca856c069556a4a5d3ea3318b13` |
| `plan_canonical_cleanup_20261124` | `638156fd949af6719eddb2ecb07774705d404a2ca7e802df3d45e43a537a4da8` |

## Current checkpoint (2026-12-18)

The live board was queried for `plan_e2840d6c5f47` / `task_ops_release` and
`task_audits`. T19 passes on selected-source snapshot
`e4dcde021e822707d72b0725d00ed03a3a7810e88f39c50cae290ddb6172a86e`: 3309
inputs, sdist/wheel build, fresh `--no-deps` venv install, installed SDK and
seven MCP schemas. Post-run comparison confirms current selected inputs still
match. Internal audit and plan ledgers are now excluded from distributions.
Receipt sets `production_release_approved=false`. Three focused updater test
families passed 11 cases; both service activation and dependency operations
were stubbed in those tests. A separate disposable install transaction now
upgrades the T19 8.2.1 wheel from a locally built 8.2.0 baseline, installs 47
offline dependency wheels, passes `pip check`, and migrates state schema 23.
Injected candidate-start failure restores the previous payload, virtual
environment, configuration and state; restored CLI reports 8.2.0. Its receipt
is in `%TEMP%\lahub-real-update-acceptance-b6tmxlcw\receipt.json`. The 8.2.0
baseline uses current sources with version declarations adjusted, not an
archived release. Dependency-wheel preparation and service stop/start remain
stubbed in this first transaction. A follow-up used the real managed service:
candidate 8.2.1 passed readiness, injected post-readiness failure triggered
real stop, rollback and 8.2.0 service readiness, then cleanup stopped service
and freed port 59382. Receipt:
`%TEMP%\lahub-live-service-update-cj_nzwvz\receipt.json`. Its 8.2.0 baseline
is also rebuilt from current sources, and the 47-wheel dependency preparation
step is seeded from the previously downloaded wheelhouse. No archived-release
rollback, user live-install update, hosted CI, or other supported-host
acceptance is verified. Production approval remains false.

Business-logic source-generation smoke ran against checkout fingerprint
`36ff591fbe1d8a4b85481872ca47f1a9a27ec4cabdf4ca964b4aeb3daf2e9be4` / HEAD
`8649e5b73ab141836330957a65d64410159c2baa`: 30 tests passed across preprocessing,
refresh, HTTP projection, and Python/TypeScript/Go/Rust/C++ source fixtures.
The test environment used the optional tree-sitter dependencies outside Git.
Live model synthesis, independent labels, semantic accuracy, and broad arbitrary-
project acceptance remain unverified.

Two additional current-checkout project-card tests passed on fingerprint
`5c35cf2283dc0c3d8ac1c8c7e99e82ae9bc1877924dea05b4c0767860b7604af` / HEAD
`8649e5b73ab141836330957a65d64410159c2baa`: source-cited generation plus
stale-source rejection, **2 passed**. Generation response was stubbed. Current
one-shot Hub status showed `active_model=null` and
`gpu_admission_state=background_lease`, so live inference remains unverified.

`task_audits` now records Ed25519 gold-label and mapping signatures verified
against `[agent_state.problem_reviewers]`, distinct configured-key enforcement,
unsigned status `unverified`, and offline `promotion_authorized=false`. Focused
run on candidate fingerprint
`d7b27a7d27f91933b46126c6499e57513e2b47fa56b0c9e9b0b79d15776d6fae` / HEAD
`8649e5b73ab141836330957a65d64410159c2baa`: 11 passed in isolated Python 3.11
with `cryptography` 51.0.1. Tested code hashes are recorded in the repository
audit. The checkout's ordinary Python still lacks `cryptography`, and its
default pytest addopts reference unavailable xdist; the isolated focused run
overrode `addopts` and included authenticated CLI/config roundtrip. Real-human
independence, actual blindness, multilingual holdouts, semantic accuracy, and
full project acceptance remain open. The 2026-12-18 checkpoint below is newer
than this 2026-12-16 inventory. Current plan revision:
`ceedc08cb322e4b8bb3008bfbf6b8862f626f6e3b7d751e2976ef10f830cc16b`;
`plan_validate` returned `valid=true` for this revision. `task_audits` and
`task_ops_release` remain `in_progress`.

## Runtime and release checkpoint — 2026-12-18

- The live Hub reports 8.2.1, `qwen2.5-coder:3b` active, GPU admission
  available, and nominal VRAM. Its shared registered-root worker is already
  preprocessing 3,446 files (30 in semantic-card generation, 2,187 awaiting
  enrichment, 65.2% overall), so a competing arbitrary-project inference was
  deferred. The repository audit records the exact tree snapshot and keeps
  live business-logic generation unverified.
- The public GitHub releases collection returned only v5.1.4 with no assets;
  looking up v8.2.0 returned HTTP 404. The synthetic-history 8.2.1 rollback
  drill is not historical-release acceptance. Archived rollback, hosted CI,
  live installation and other supported-host gates remain open.
- GitHub check-runs for the exact local HEAD returned HTTP 422 `No commit found
  for SHA`. This is missing candidate-bound hosted evidence, not a workflow
  failure; the dirty checkout must first yield an intentionally scoped
  candidate.
- Path-scoped `git_status` had reported a descendant clean when Git returned
  only an untracked ancestor directory. The wrapper now includes matching
  ancestor entries; its focused regression module passes 10 tests. This is
  source/test evidence only; installed-runtime acceptance remains open, and
  semantic exploration failed with `gpu_outcome_unknown`.
- A later one-shot status showed `mimo-v2.6:9b-q4_K_M` active and GPU
  admission available, while preprocessing still waited for model/resources
  at 30/3,446 files and 2,203 cards awaiting enrichment. The failed
  `qwen2.5-coder:3b` request retained its reservation; no retry or release was
  attempted. Live business-logic generation remains unverified.
- The canonical plan was updated through `plan_task_edit` for both tasks; its
  structural validation returned `valid=true` at the revision above.
- A fresh path-scoped `git_status` still falsely returned clean for a child
  below untracked `.local-ai-hub/knowledge/`, while root status lists the
  untracked ancestor. The source fix is not loaded in the live runtime.
  `task_audits` remains in progress; the current plan revision above validates.
- The business-logic generation, refresh and query-projection regressions
  passed 30/30 on post-test tree fingerprint
  `fd4a40835ec56a85972c5efb35a5c89675462df9cd5cf1c7444f044fac2fcd3d`.
  This still does not verify live-model arbitrary-project generation or human
  reviewer/label quality.

## Live ownership recheck (2026-12-19)

Exact `plan_board_view(query="task_gci_audit_and_architecture")` checks confirm both `plan_7022c137eeae` and `plan_git_change_intelligence` still contain a distinct in-progress task with that ID. Revisions: `c4183f789e0381a3bf38eae71331aadf6940b93d72d602df743ba715e69e4398` and `fe45e7c8f6839374a389ea2b75574d93280dda345a054e032dc9732c17ed9246`. The related `plan_git_change_intelligence_completion/task_gci_completion` also remains in progress at revision `a4b0c85daeefa308b1a31efad0751a85736b9b23509a0367edf7e21a331877b4`. Their provider/CI/runtime gates remain separate. This confirms only these three live ownership rows; it does not refresh the remaining 198 tasks or close F10.

### Additional live ownership checks (2026-12-19)

- Exact `HUB-002` and `HUB-008` queries returned no direct matches in parent plan `plan_a543955bee5d` (`req_37a0e48bf7ba`, `req_c301f3dbf894`). The detailed roadmap `plan_8a8d211b8ccc` returned `task_hub_002` as blocked on direct macOS validation (`req_0d3c92360174`, revision `73ed45fd61da067dfb3953251b3524a8c29ee0254a5a6f78939f6d50d39af651`) and `task_hub_008` in progress pending physical loaded-model unload proof (`req_94d2dc822d73`, same revision).
- The two exact `task_verify` queries remain separate in-progress work: managed updates plan `plan_managed_autoupdates` / revision `22d3337b34821e9cffefac0fc7c304a6a9d9f46a68873a814981fb91124e6bb9` (`req_3643247a42b4`) and SQLite plan `plan_sqlite_unify_and_performance_20261108` / revision `a00f858e2a1a180bed5f971ec5e5dc4e36d47dee3852fa9bb7f58a94d0ae6c01` (`req_ef3617339409`). Their acceptance gates differ.

These six targeted queries plus the three GCI rows above verify only selected live ownership entries. They do not reconcile the remaining board tasks or authorize closing any of these gates.

## Full live board page walk (2026-12-19 00:20 UTC)

Supported `plan_list` pagination read 45/45 plans: 19 active, 11 completed, 7 archived, 8 draft. Supported `plan_board_view` read every board one task per page: 201/201 task rows, all 45 boards complete, zero page failures, task-count mismatches, or within-plan revision changes. Live task statuses: 12 blocked, 51 in progress, 11 planned, 1 cancelled, 86 done, 40 completed. Plan lifecycle, task total, and status totals match the existing snapshot above.

Exactly two task IDs occur in multiple plans: `task_gci_audit_and_architecture` in `plan_7022c137eeae` and `plan_git_change_intelligence`, both in progress with distinct acceptance gates; `task_verify` in `plan_managed_autoupdates` and `plan_sqlite_unify_and_performance_20261108`, also both in progress with distinct workflows. No other repeated task ID appeared in the 201 rows. Earlier targeted checks in this section are superseded by this complete page walk.

F10's plan/task count and duplicate-ID inventory is reconciled for this live snapshot. Requirement-to-task linkage, stale ownership/history, evidence-backed completion decisions, and publication of user-facing current status remain open; no task status was changed based on the inventory alone.

## F1 live plan ownership (2026-12-19)

The V4 project-intelligence board `plan_git_first_project_intelligence_v4` is at revision `4eb186374e7f3528fc9ffd71ee7dc15042c3c6d9b7376e58ed11cdfe825b1902`; all four tasks are in progress: `task_v4_business` (business intelligence/human workflow), `task_v4_cutover` (canonical Git-backed state), `task_v4_e2e` (E01-E18, security, quality and release), and `task_v4_master` (master integration). The PR #9 acceptance board `plan_764751f56a60` has `task_pr9_complete` in progress at revision `bb838d31fc9ca6c9e4d8c252122b6d50f5a9aa558db302e5ddabc8d95d8deb86`, requiring installed source-page synthesis/draft search with independently reviewed DRD-OS cases. These live task rows and their current next actions were returned by `plan_board_view` requests `req_d30544ba7046`, `req_0cf563527b20`, `req_3c8c9bae2d70`, `req_ab70742356e0`, and `req_76e8d7718bb2`.

The same reads show stale candidate text inside `task_v4_master`: it names master `8d9b838` and origin `bf9a41c`. Current root `git_status` reports `master` HEAD `8649e5b73ab141836330957a65d64410159c2baa`, 907 modified and 305 untracked paths, and no staged paths (`req_784e8d118df6`). Keep all five F1-related tasks open; the checkout state and source-level test results do not close live model quality, installed DRD-OS, or V4 cross-clone/security acceptance.

`task_v4_master` was refreshed through supported `plan_task_edit` (`req_d17d148a9b12`); the V4 plan is now revision `079638a75170ae6f9e93a949140026cf605bfe92d36043d26dcd09f01bff811a`. It retains `in_progress`, records current `master` HEAD and dirty counts, and removes stale candidate/remote-head instructions. No branch integration or publication was performed.

## F2 live plan ownership (2026-12-19)

The installer plan `plan_39c6482fb93b/task_state_migration` is currently `completed` at revision `f1fdd300561e2b48c0e866125f957f6b659bcdeaab4250def1431925a0ef7611`. Its current task notes that the migration registry remains empty because no verified older state schema exists; this is not evidence that a real legacy dataset migrated. The V4 `plan_git_first_project_intelligence_v4/task_v4_cutover` remains `in_progress` at revision `a28573300e111462d4afa250164a6c7b706e4b8e99e68d9ebda9e61ed4fc195a`, with current next action to reconcile canonical-store branch evidence before closure. Exact live board reads: `req_484a910f6e1c` and `req_dd377eeb1141`.

The F2 audit records 127 migration/recovery regressions passing while installed multi-clone acceptance remains open. Keep the two task states distinct: installer framework completed; V4 durable-state/cross-clone cutover still in progress. Neither task's status alone proves independent clone, interruption/restart, stale-writer, or installed migration acceptance.

## F3 live plan ownership (2026-12-19)

`plan_vee_completion` has 8 tasks at revision `dc8055769f7b8cb2aff1b77134cf800dfa211fd2afa42bd2bca660abb4e0a58d`: six completed (`task_graph_steering`, `task_invalidation_retrieval`, `task_problem_workflow`, `task_semantic_evaluation`, `task_semantic_graph`, `task_typed_receipts`), `task_desktop_ci_legacy` in progress, and `task_host_continuation` blocked. The blocker requires authentic Stop delivery in a fresh Codex session bound to a VEE task; the current user instruction prohibits creating a new Codex thread/session. A referenced `task_e76d9130e71a` is not present in this plan's exact-ID query, so its owning plan must be identified before any task-bound steering. Board pages: `req_7863a36fb22b`, `req_0e686f95b278`, `req_338f1011f2ad`, `req_5b6d35daab6c`, `req_74ee20bbcec0`, `req_07e4d3d620df`, `req_ed4a2b4e4832`, `req_957f42f1c1f0`.

F3's GCI acceptance task `plan_git_change_intelligence_completion/task_gci_completion` remains in progress at revision `a4b0c85daeefa308b1a31efad0751a85736b9b23509a0367edf7e21a331877b4` (`req_527dd46f3b73`); provider charges/quality adjudication, current hosted CI and installed workflow remain unverified. Completed VEE task status does not establish semantic correctness or whole-goal acceptance. No statuses changed from this read.

## F4 live model-provisioning ownership (2026-12-19)

`plan_hf_model_provision_20261123/task_stage` remains `in_progress`. The prior reservation-fence blocker was stale: one fresh `gpu_reservation_status` returned free reservation state and no manual intervention (`req_4f3df66933bf`). The task was corrected through `plan_task_edit` (`req_685d3715e280`) at plan revision `10034d719f12595d81a92a209e6a202a1c6a0a79eb8e79c4c6d97bc1c348997e`. Live inference and device-placement evidence remain required; current Hub status has `active_model=null`. `plan_382d8377f040/task_fp4_inventory` remains blocked on exact model-source/download approval and contact-sharing consent (`req_ae2fb91673f1`). No model pull, release, or contact occurred.

## F1 business-logic implementation continuation (2026-12-19)

The V4 plan `plan_git_first_project_intelligence_v4` now has revision `0974e44a2b59c851785199c91d105edcfea71d4d1a66cb19dd6b1b8e2cdb5631`; `task_v4_business` remains `in_progress` with live overview/source-page wire acceptance open. The unified audit plan `plan_e2840d6c5f47` now has revision `1b7858297e272a492cd066b9672f7f6798288e635db2c793a73550969363a95c`; both plans validate successfully (`req_b9fcb09c1403`, `req_b257bf1818a4`).

## F1 UI and live pipeline continuation (2026-12-19)

`desktop/src/views/knowledge.rs` now renders a source-page draft nested in `business_logic_source_page.business_logic`. Its focused English/Czech UI test passed **1 test**; full installed-desktop acceptance remains open. Fresh preprocessing reports `running` but waiting for worker/model resources, 31/3,625 current-phase files, 2,893 enrichments pending, 65.2% overall, and only 3 code-indexed files (`req_45d140766d41`). Current Hub readiness is online with `active_model=null`, GPU admission available, nominal VRAM (`req_581589800276`). No inference was started. `plan_hf_model_provision_20261123/task_lazy` remains in progress; the task now records the precise safe-idle gate at revision `259f4b5d10e69fd15a285e9a2366ee9d7129629281822ab0dd6306f273ecde81` (`req_17e199222f9c`).

## Current plan validation checkpoint (2026-12-19 01:00 UTC)

The unified audit plan `plan_e2840d6c5f47` is revision `1e505edf355610ba0f51a33f60141a93d0f7f22cce9bebb7a6d314e9c3f6bd92` and validates (`req_92eb37ac0829`). V4 plan `plan_git_first_project_intelligence_v4` is revision `4f4a42ec1bfb9bd89bba05ce324868a534abb7cf4250e1100504614c7e36d14f` and validates (`req_6e6ba076fa77`). Model provisioning plan `plan_hf_model_provision_20261123` is revision `259f4b5d10e69fd15a285e9a2366ee9d7129629281822ab0dd6306f273ecde81` and validates (`req_096c9b0fbbf2`). All relevant V4/model tasks remain open pending live acceptance; validation checks plan structure only.

## F5 Laya idle-unload policy correction (2026-12-19)

Repository and packaged defaults, runtime constant, config validation, and documentation now agree on 600 seconds by default, `0` disabled, and accepted range 0–86,400 seconds. This restores the user's prior ten-minute request and keeps the existing race-safe lifecycle semantics. `tests/test_laya_lifecycle.py` plus `tests/test_release_defaults_consistency.py` passed **64 tests**. No synthetic inference or model activation occurred. The existing Laya foundation task remains open for natural-request runtime proof, provider close, actual memory release, and reload timing.

## F10 live inventory comparison — 2026-12-25

The supported `plan_list` page walk returned 45 distinct plan IDs. All 45 appear in the existing inventory table. The following revisions were compared with the first inventory table and their boards were read in full. Six revisions differ; the Laya plan revision matches. This snapshot does not establish task acceptance.

| Plan | Observed revision | Tasks |
|---|---|---|
| `plan_5edb272644b5` | `58d5a0ea75a95ba789701bffee218d52703d9879634ecf44bb16bfd53d62b8e4` | 6 |
| `plan_7022c137eeae` | `f8d19f0e1bbbdb9b51024232ad20bbf74bb5b095383be9f35f614629278918e2` | 1 |
| `plan_a169449339bc` | `76b6a8fd632b6e267fb91770334a795c755e43b6d51d91e2347a708eef4424ca` | 1 |
| `plan_canonical_cleanup_20261124` | `563118f1b301d610683dfc343b7abe8ba59c28a4e38cd5f82c6b69ddbe9e7bf5` | 7 |
| `plan_e2840d6c5f47` | `dcfefe211579694c4fa1da82d78473c0e9e11ee32f759f365be9b3078466aeac` | 8 |
| `plan_git_first_project_intelligence_v4` | `e03615478f6abbeab97adf4a890037a36ebb9edf571f38067412db21212f609e` | 4 |
| `plan_pr10_native_desktop` | `9aa63fa09528526ca38045d3783310e60a995fb9acbc202e868e418daabef72f` | 8 |

The first four page entries were checked for identity only. The seven board walks covered 35 tasks with stable revisions. Compared with the historical table, `plan_7022c137eeae/task_gci_audit_and_architecture` and `plan_e2840d6c5f47/task_ops_release` are now blocked. The other observed task statuses match that table. The unified plan changed again during this checkpoint, so its revision needs a fresh read before further edits.

## F5 plan checkpoint (2026-12-19 01:07 UTC)

`plan_5edb272644b5/task_laya_foundation` remains `in_progress` at revision `58d5a0ea75a95ba789701bffee218d52703d9879634ecf44bb16bfd53d62b8e4`, recording the 600-second default, zero-disable behavior, 64 passing tests, and remaining natural-runtime evidence (`req_fb8f84e07609`). The unified plan is revision `24319957e77fe59edeec56455a7e3ff06c573f1270639c95268b5064919bfa4c`; both plans validate, with the unified validation to be refreshed after this edit.
