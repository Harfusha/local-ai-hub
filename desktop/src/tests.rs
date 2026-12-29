use super::*;

#[test]
fn client_status_is_read_only_without_relaxing_other_operator_actions() {
    let status = contracts::operator_request("Client status", "root", json!({"client":"codex"}), false);
    let inject = contracts::operator_request("Inject client instructions", "root", json!({"client":"codex"}), true);
    let unknown = contracts::operator_request("Unknown", "root", json!({}), false);
    let (status_key, status_mutating) = request_operation_key(&status);
    let (inject_key, inject_mutating) = request_operation_key(&inject);
    assert!(!status_mutating);
    assert!(inject_mutating);
    assert!(request_operation_key(&unknown).1);
    assert_ne!(status_key, inject_key);
}

fn queue_completion(app: &mut Desktop, label: &str, result: Result<Value, String>, mutating: bool) {
    app.next_request_id = app.next_request_id.wrapping_add(1);
    let request_id = app.next_request_id;
    let scope_id = app.scope_id;
    let view_id = app.view_id;
    app.operation_views.insert(request_id, view_id);
    let key = if mutating {
        format!("mutation:test:{label}")
    } else {
        format!("read:{label}")
    };
    let (tx, receiver) = mpsc::channel();
    app.operations.push(RunningOperation {
        request_id,
        scope_id,
        key,
        conflict_scope: app.repo.clone(),
        label: label.into(),
        mutating,
        lifecycle_restart: false,
        receiver,
    });
    app.sync_busy();
    tx.send(Completed {
        request_id,
        scope_id,
        view_id,
        label: label.into(),
        result,
        probe: false,
        live: false,
    })
    .unwrap();
}

fn queue_running(app: &mut Desktop, label: &str, key: &str, mutating: bool) {
    let (tx, receiver) = mpsc::channel();
    drop(tx);
    app.next_request_id = app.next_request_id.wrapping_add(1);
    app.operation_views.insert(app.next_request_id, app.view_id);
    app.operations.push(RunningOperation {
        request_id: app.next_request_id,
        scope_id: app.scope_id,
        key: key.into(),
        conflict_scope: app.repo.clone(),
        label: label.into(),
        mutating,
        lifecycle_restart: false,
        receiver,
    });
    app.sync_busy();
}

#[test]
fn changing_selected_task_fences_even_an_empty_late_event_page() {
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Run history").unwrap();
    assert!(app.navigate(page, view));
    app.entity = "task_previous".into();
    queue_completion(
        &mut app,
        "Run events",
        Ok(json!({
            "success": true, "events": [], "next_seq": 88, "has_more": false,
        })),
        false,
    );
    let previous_epoch = app.view_id;
    assert!(app.select_task_target("task_next"));
    assert_ne!(app.view_id, previous_epoch);
    app.receive();
    assert_eq!(app.entity, "task_next");
    assert!(app.snapshot.is_none());
    assert_eq!(app.history_cursor, 0);
    assert_eq!(app.background_results.len(), 1);
}

#[test]
fn timestamps_are_readable_without_reinterpreting_identifiers_or_unknown_values() {
    assert_eq!(
        records::relative_time("updated_at", &json!(940.0), Some(1_000.0)).as_deref(),
        Some("1 min ago")
    );
    assert_eq!(
        records::relative_time("expires_at", &json!(4_600.0), Some(1_000.0)).as_deref(),
        Some("In 1 hr")
    );
    assert_eq!(
        records::relative_time("created_at", &json!(1_000.0), Some(1_000.0)).as_deref(),
        Some("Just now")
    );
    assert_eq!(
        records::relative_time("updated_at", &json!(1_000.0), Some(87_400.0)).as_deref(),
        Some("1 day ago")
    );
    assert!(records::relative_time("task_id", &json!(940), Some(1_000.0)).is_none());
    assert!(records::relative_time("updated_at", &json!(null), Some(1_000.0)).is_none());
    assert!(
        records::relative_time("updated_at", &json!("2026-11-30T10:00:00Z"), Some(1_000.0))
            .is_none()
    );
    assert!(records::relative_time("updated_at", &json!(940), None).is_none());
}

#[test]
fn visible_request_errors_remain_scoped_and_do_not_replay_failed_writes() {
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Tasks").unwrap();
    assert!(app.navigate(page, view));
    queue_completion(
        &mut app,
        "Revise task",
        Err("Connection lost; outcome unknown --token private-marker".into()),
        true,
    );
    app.receive();
    assert!(app.response_error.is_some());
    assert!(!app.status.contains("private-marker"));
    assert!(app.operations.is_empty());
    let count = app.next_request_id;
    let (page, view) = view_destination("Overview").unwrap();
    assert!(app.navigate(page, view));
    assert!(app.response_error.is_none());
    assert!(app.navigate_history(history::Direction::Back));
    assert!(app.response_error.is_some());
    assert_eq!(app.next_request_id, count, "History never repeats a write");
    app.reset_scope();
    assert!(app.response_error.is_none());
}

#[test]
fn semaphore_acquire_request_preserves_ttl_and_wait_timeout() {
    assert_eq!(
        semaphore_acquire_request("gpu", "worker", 3, 45, 12),
        json!({
            "op": "semaphore_acquire",
            "args": {"name": "gpu", "id": "worker", "capacity": 3,
                     "ttl_seconds": 45, "timeout": 12, "confirmed": true}
        })
    );
}

#[test]
fn activity_page_request_carries_sequence_cursor() {
    assert_eq!(
        activity_page_request(17),
        json!({
            "op": "read", "args": {"view": "Activity", "after": 17}
        })
    );
}

#[test]
fn activity_older_page_request_uses_before_without_changing_live_after_cursor() {
    assert_eq!(
        activity_older_page_request(42, 50),
        json!({
            "op": "read", "args": {"view": "Activity", "before": 42, "limit": 50}
        })
    );
}

#[test]
fn activity_paging_uses_retention_boundary_and_backward_progress() {
    let clamped_initial_page = (96..=100)
        .map(|seq| json!({"seq": seq}))
        .collect::<Vec<_>>();
    assert_eq!(
        older_activity_page_state(&clamped_initial_page, Some(1), None),
        OlderActivityPageState::More
    );

    let final_page = (1..=5).map(|seq| json!({"seq": seq})).collect::<Vec<_>>();
    assert_eq!(
        older_activity_page_state(&final_page, Some(1), Some(6)),
        OlderActivityPageState::Exhausted
    );
    assert_eq!(
        older_activity_page_state(&[], Some(1), Some(6)),
        OlderActivityPageState::Exhausted
    );

    let repeated_page = (6..=10)
        .map(|seq| json!({"seq": seq}))
        .collect::<Vec<_>>();
    assert_eq!(
        older_activity_page_state(&repeated_page, Some(1), Some(6)),
        OlderActivityPageState::Stalled
    );
}

#[test]
fn activity_paging_reports_when_local_byte_limit_discards_older_page() {
    let payload = "x".repeat(3_000_000);
    let mut buffer = vec![
        json!({"seq": 101, "payload": payload.clone()}),
        json!({"seq": 102, "payload": payload.clone()}),
    ];
    let previous_oldest = buffer
        .iter()
        .filter_map(|event| event["seq"].as_i64())
        .min();
    let page = vec![json!({"seq": 100, "payload": payload})];
    let server_state = older_activity_page_state(&page, Some(90), Some(101));
    assert_eq!(server_state, OlderActivityPageState::More);

    records::merge_events(&mut buffer, &page, 500);
    let retained_oldest = buffer
        .iter()
        .filter_map(|event| event["seq"].as_i64())
        .min();
    assert_eq!(buffer.len(), 2);
    assert_eq!(retained_oldest, Some(101));
    assert_eq!(
        older_activity_merged_page_state(server_state, previous_oldest, retained_oldest),
        OlderActivityPageState::LocallyLimited
    );
}

#[test]
fn incident_record_args_preserves_scoped_form_fields() {
    assert_eq!(
        incident_record_args(
            "command",
            "RuntimeError",
            "redacted failure",
            "cause",
            "fix",
            true,
            0.9
        ),
        json!({"operation_class": "command", "error_class": "RuntimeError",
              "redacted_message": "redacted failure", "root_cause": "cause",
              "verified_fix": "fix", "resolved": true, "confidence": 0.9})
    );
}

#[derive(Default)]
struct MemoryStorage(BTreeMap<String, String>);

impl eframe::Storage for MemoryStorage {
    fn get_string(&self, key: &str) -> Option<String> {
        self.0.get(key).cloned()
    }

    fn set_string(&mut self, key: &str, value: String) {
        self.0.insert(key.to_owned(), value);
    }

    fn remove_string(&mut self, key: &str) {
        self.0.remove(key);
    }

    fn flush(&mut self) {}
}

#[test]
fn pricing_profile_selection_persists_as_a_desktop_preference() {
    let mut storage = MemoryStorage::default();
    assert_eq!(load_pricing_profile(Some(&storage)), "");

    save_pricing_profile(&mut storage, "gpt-6");
    assert_eq!(load_pricing_profile(Some(&storage)), "gpt-6");

    save_pricing_profile(&mut storage, "");
    assert_eq!(load_pricing_profile(Some(&storage)), "");
}

#[test]
fn language_selection_persists_and_defaults_to_english() {
    let mut storage = MemoryStorage::default();
    assert_eq!(
        settings::Locale::load(Some(&storage)),
        settings::Locale::English
    );

    settings::Locale::Czech.save(&mut storage);
    assert_eq!(
        settings::Locale::load(Some(&storage)),
        settings::Locale::Czech
    );
}

#[test]
fn compact_board_uses_narrower_cards_and_shorter_titles() {
    assert!(Desktop::ready_for_test().board_compact);
    let (compact_width, compact_title_chars, compact_spacing) = board_density(true);
    let (full_width, full_title_chars, full_spacing) = board_density(false);

    assert!(compact_width < full_width);
    assert!(compact_title_chars < full_title_chars);
    assert!(compact_spacing < full_spacing);
}
#[test]
fn updates_view_loads_the_native_update_status_contract() {
    assert_eq!(view_request("Updates", "", "")["op"], "update_status");
}

#[test]
fn work_order_inventory_is_root_scoped_and_scope_reset_drops_its_cursor() {
    let request = work_order_inventory_request("C:/repo", "queued", 25, 50, "updated_at", false);
    assert_eq!(request["op"], "work_order");
    assert_eq!(
        request["args"],
        json!({
            "action":"inventory", "root":"C:/repo", "status":"queued", "limit":25, "offset":50,
            "sort":"updated_at", "descending":false,
        })
    );

    let mut app = Desktop::ready_for_test();
    app.work_order_status = "queued".into();
    app.work_order_offset = 50;
    app.work_order_sort = "state".into();
    app.async_job_state = "failed".into();
    app.async_job_action = "reason".into();
    app.async_job_offset = 50;
    app.reset_scope();
    assert!(app.work_order_status.is_empty());
    assert_eq!(app.work_order_offset, 0);
    assert_eq!(app.work_order_sort, "created_at");
    assert!(app.async_job_state.is_empty());
    assert!(app.async_job_action.is_empty());
    assert_eq!(app.async_job_offset, 0);
}

#[test]
fn async_job_inventory_request_preserves_repository_filters_and_cursor() {
    let mut app = Desktop::ready_for_test();
    app.repo = "C:/repo".into();
    app.async_job_state = "failed".into();
    app.async_job_action = "reason".into();
    app.async_job_since_seconds = 86400;
    app.async_job_limit = 25;
    app.async_job_offset = 50;
    app.async_job_sort = "updated_at".into();
    app.async_job_descending = false;
    assert_eq!(
        app.async_job_inventory_request(),
        json!({"op":"async_job","args":{
            "action":"inventory", "root":"C:/repo", "state":"failed", "job_action":"reason",
            "since_seconds":86400, "limit":25, "offset":50, "sort":"updated_at", "descending":false,
        }})
    );
}

#[test]
fn async_job_filter_reset_restores_inventory_defaults_and_keeps_repository() {
    let mut app = Desktop::ready_for_test();
    app.repo = "C:/repo".into();
    app.async_job_state = "failed".into();
    app.async_job_action = "reason".into();
    app.async_job_since_seconds = 86400;
    app.async_job_limit = 25;
    app.async_job_offset = 75;
    app.async_job_sort = "updated_at".into();
    app.async_job_descending = false;

    app.reset_async_job_filters();

    assert_eq!(app.repo, "C:/repo");
    assert!(app.async_job_state.is_empty());
    assert!(app.async_job_action.is_empty());
    assert_eq!(app.async_job_since_seconds, 0);
    assert_eq!(app.async_job_limit, 50);
    assert_eq!(app.async_job_offset, 0);
    assert_eq!(app.async_job_sort, "created_at");
    assert!(app.async_job_descending);
}

#[test]
fn recovery_journal_inventory_uses_bounded_paging() {
    let mut app = Desktop::ready_for_test();
    app.recovery_journal_limit = 100;
    app.recovery_journal_offset = 50;
    app.recovery_journal_state = "failed".into();
    app.recovery_journal_action = "write".into();
    app.recovery_journal_since_seconds = 86400;
    assert_eq!(
        app.recovery_journal_inventory_request(),
        json!({
            "op":"recovery_journal_inventory", "args":{
                "limit":100,"offset":50,"sort":"updated_at","descending":true,
            "state":"failed","journal_action":"write","since_seconds":86400,
            }
        })
    );
}

#[test]
fn async_job_inventory_refreshes_global_scope_without_selected_repository() {
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Async jobs").expect("async jobs view exists");
    app.page = page;
    app.view = view;
    app.repo.clear();
    app.service = Some(true);

    app.refresh(&egui::Context::default());

    assert_eq!(app.global_operation_kind, "async_jobs");
    assert_eq!(app.operations.len(), 1);
    assert_eq!(app.operations[0].label, "Async jobs");
}

#[test]
fn work_order_reset_restores_inventory_filter_and_paging_defaults() {
    let mut app = Desktop::ready_for_test();
    app.work_order_status = "failed".into();
    app.work_order_limit = 100;
    app.work_order_offset = 75;
    app.work_order_sort = "state".into();
    app.work_order_descending = false;

    app.reset_work_order_filters();

    assert!(app.work_order_status.is_empty());
    assert_eq!(app.work_order_limit, 50);
    assert_eq!(app.work_order_offset, 0);
    assert_eq!(app.work_order_sort, "created_at");
    assert!(app.work_order_descending);
}

#[test]
fn update_actions_use_explicit_check_and_exact_candidate_confirmation() {
    assert_eq!(update_check_request()["op"], "update_check");
    assert_eq!(update_check_request()["args"]["confirmed"], true);

    let install = update_install_request("8.2.0", "0123456789abcdef0123456789abcdef01234567");
    assert_eq!(install["op"], "update_install");
    assert_eq!(install["args"]["version"], "8.2.0");
    assert_eq!(
        install["args"]["revision"],
        "0123456789abcdef0123456789abcdef01234567"
    );
    assert_eq!(install["args"]["confirmed"], true);
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&install).into_iter().collect();
    assert_eq!(items.get("version").map(String::as_str), Some("8.2.0"));
    assert_eq!(
        items.get("revision").map(String::as_str),
        Some("0123456789abcdef0123456789abcdef01234567")
    );
}

#[test]
fn updates_shows_one_check_and_only_offers_an_eligible_release() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Updates").unwrap();
    app.navigate(page, view);
    app.snapshot_view = "Updates".into();
    app.snapshot = Some(json!({
        "success": true,
        "eligible": false,
        "check": {"status": "update_available", "target_version": "8.3.0", "revision": "a".repeat(40)},
    }));
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.operations(ui, &ctx));
    let tree = output.platform_output.accesskit_update.unwrap();
    let buttons: Vec<_> = tree
        .nodes
        .iter()
        .filter_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button)
                .then(|| node.label())
                .flatten()
        })
        .collect();
    assert_eq!(
        buttons
            .iter()
            .filter(|label| **label == "Check for updates")
            .count(),
        1
    );
    assert!(!buttons
        .iter()
        .any(|label| { *label == "Review installation" || label.starts_with("Install") }));
}

#[test]
fn benchmark_confirmation_shows_exact_model_prompt_and_limits() {
    let payload = request(
        "benchmark_run",
        json!({
            "model": "qwen:7b", "prompt": "def add(a, b):", "num_tokens": 40,
            "context_tokens": 8192, "confirmed": true
        }),
    );
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();
    assert_eq!(items.get("model").map(String::as_str), Some("qwen:7b"));
    assert_eq!(
        items.get("prompt").map(String::as_str),
        Some("def add(a, b):")
    );
    assert_eq!(items.get("num_tokens").map(String::as_str), Some("40"));
    assert_eq!(
        items.get("context_tokens").map(String::as_str),
        Some("8192")
    );
}

#[test]
fn update_install_requires_an_available_candidate_in_the_current_view() {
    let available = json!({
        "success": true,
        "eligible": true,
        "check": {
            "status": "update_available",
            "target_version": "8.2.0",
            "revision": "0123456789abcdef0123456789abcdef01234567"
        }
    });
    assert_eq!(
        update_candidate("Updates", &available),
        Some(("8.2.0", "0123456789abcdef0123456789abcdef01234567"))
    );
    assert_eq!(update_candidate("Overview", &available), None);
    let mut failed = available.clone();
    failed["success"] = json!(false);
    assert_eq!(update_candidate("Updates", &failed), None);
    let mut incomplete = available.clone();
    incomplete.as_object_mut().unwrap().remove("success");
    assert_eq!(update_candidate("Updates", &incomplete), None);
    assert_eq!(
        update_candidate(
            "Updates",
            &json!({"eligible":false,"check":{"status":"update_available","target_version":"8.2.0","revision":"0123456789abcdef0123456789abcdef01234567"}})
        ),
        None
    );
    assert_eq!(
        update_candidate(
            "Updates",
            &json!({"eligible":true,"check":{"status":"checking","target_version":"8.2.0","revision":"0123456789abcdef0123456789abcdef01234567"}})
        ),
        None
    );
}

#[test]
fn failed_request_history_shortcut_resets_filters_and_cursor() {
    let mut app = Desktop::ready_for_test();
    app.filter = "stale query".into();
    app.request_status = "all".into();
    app.request_action = "old.action".into();
    app.request_period = "3600".into();
    app.request_sort = "duration_ms".into();
    app.request_desc = false;
    app.telemetry_before = 250;

    app.select_failed_request_history();

    assert!(app.filter.is_empty());
    assert_eq!(app.request_status, "failed");
    assert!(app.request_action.is_empty());
    assert!(app.request_period.is_empty());
    assert_eq!(app.request_sort, "created_at");
    assert!(app.request_desc);
    assert_eq!(app.telemetry_before, 0);
}

#[test]
fn request_history_reset_restores_unfiltered_defaults() {
    let mut app = Desktop::ready_for_test();
    app.filter = "stale query".into();
    app.request_status = "failed".into();
    app.request_action = "old.action".into();
    app.request_period = "3600".into();
    app.request_sort = "duration_ms".into();
    app.request_desc = false;
    app.telemetry_before = 250;

    app.reset_request_filters();

    assert!(app.filter.is_empty());
    assert_eq!(app.request_status, "all");
    assert!(app.request_action.is_empty());
    assert!(app.request_period.is_empty());
    assert_eq!(app.request_sort, "created_at");
    assert!(app.request_desc);
    assert_eq!(app.telemetry_before, 0);
}

#[test]
fn telemetry_history_paging_tracks_newer_and_newest_page_cursors() {
    let mut app = Desktop::ready_for_test();

    app.telemetry_page_older(90);
    app.telemetry_page_older(40);
    assert_eq!(app.telemetry_before, 40);
    assert_eq!(app.telemetry_page_back, [0, 90]);

    assert!(app.telemetry_page_newer());
    assert_eq!(app.telemetry_before, 90);
    assert!(app.telemetry_page_newer());
    assert_eq!(app.telemetry_before, 0);
    assert!(!app.telemetry_page_newer());

    app.telemetry_page_older(90);
    app.reset_telemetry_paging();
    assert_eq!(app.telemetry_before, 0);
    assert!(app.telemetry_page_back.is_empty());
}

#[test]
fn client_workflows_are_named_and_cover_preview_before_mutation() {
    assert_eq!(
        CLIENT_OPERATIONS,
        [
            ("Client status", "Client status"),
            ("Detect clients", "Detect client"),
            ("Preview instruction install", "Preview client instructions"),
            ("Install client instructions", "Inject client instructions"),
            ("Preview instruction removal", "Preview instruction removal"),
            ("Remove client instructions", "Remove client instructions"),
            ("Preview client configuration", "Preview client config"),
            ("Apply VS Code configuration", "Apply VS Code config"),
        ]
    );
}

#[test]
fn client_mutation_confirmation_shows_exact_root_and_client() {
    let payload = operator_request(
        "Inject client instructions",
        "C:\\repo",
        json!({"client":"codex"}),
        true,
    );
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();
    assert_eq!(items.get("root").map(String::as_str), Some("C:\\repo"));
    assert_eq!(
        items.get("name").map(String::as_str),
        Some("Inject client instructions")
    );
    assert_eq!(items.get("client").map(String::as_str), Some("codex"));
    assert_eq!(payload["args"]["confirmed"], true);
}

#[test]
fn native_renderer_is_glow() {
    assert!(matches!(
        native_options(true).renderer,
        eframe::Renderer::Glow
    ));
}

#[test]
fn agent_operations_have_named_native_destinations() {
    assert_eq!(
        AGENT_OPERATIONS,
        [
            ("Inspect agent storage", "Agent storage inventory"),
            ("Generate agent artifacts", "Generate agent artifacts"),
        ]
    );
}

#[test]
fn agent_artifact_confirmation_shows_deploy_choice() {
    let payload = operator_request(
        "Generate agent artifacts",
        "",
        json!({"install":true}),
        true,
    );
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();
    assert_eq!(items.get("install").map(String::as_str), Some("true"));
}

#[test]
fn instruction_stage_confirmation_shows_exact_model_and_scope() {
    let single = instruction_stage_request("C:\\repo", "model-a", "C:\\stage", false);
    assert_eq!(single["args"]["root"], "C:\\repo");
    assert_eq!(single["args"]["fields"]["all-agents"], false);
    let items: std::collections::BTreeMap<_, _> = confirmation_items(&single).into_iter().collect();
    assert_eq!(
        items.get("staging-dir").map(String::as_str),
        Some("C:\\stage")
    );

    let all_agents = instruction_stage_request("", "model-b", "", true);
    assert_eq!(all_agents["args"]["root"], "");
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&all_agents).into_iter().collect();
    assert_eq!(items.get("all-agents").map(String::as_str), Some("true"));
    assert_eq!(items.get("model").map(String::as_str), Some("model-b"));
}

#[test]
fn project_config_patch_contains_only_changed_fields_and_revision() {
    let baseline = json!({
        "exclude_paths": ["build"],
        "force_include_paths": [],
        "model_profile": "balanced",
        "skip_phases": [],
        "custom_extensions": [],
        "binary_extensions": [],
        "max_file_size_bytes": null,
        "entry_points": [],
        "pinned_context": []
    });
    let patch = project_config_update_patch(
        &baseline,
        "build\n.cache\n",
        "",
        "balanced",
        &[true, false, false],
        ".md",
        ".bin",
        true,
        2048,
        "src/main.py",
        "docs/start.md",
    );
    assert_eq!(
        patch,
        json!({"exclude_paths":["build", ".cache"], "skip_phases":["rag"],
            "custom_extensions":{"text":[".md"],"binary":[".bin"]},
            "file_limits":{"max_file_size_bytes":2048},
            "entry_points":["src/main.py"],"pinned_context":["docs/start.md"]})
    );
    assert_eq!(
        project_config_update_patch(
            &baseline,
            "build",
            "",
            "balanced",
            &[false; 3],
            "",
            "",
            false,
            1_048_576,
            "",
            ""
        ),
        json!({})
    );
    let request = project_config_update_request("C:/repo", "a".repeat(64).as_str(), patch);
    assert_eq!(request["op"], "project_config_update");
    assert_eq!(request["args"]["root"], "C:/repo");
    assert_eq!(request["args"]["expected_revision"], "a".repeat(64));
    assert_eq!(request["args"]["confirmed"], true);
}

#[test]
fn approved_all_agent_action_confirmation_omits_repository_root() {
    let fields = json!({"all-agents":true,"model":"model-b"});
    let root = operator_scope_root("Stage compressed instructions", "C:\\repo", &fields);
    let payload = operator_request("Stage compressed instructions", root, fields, true);
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();
    assert_eq!(payload["args"]["root"], "");
    assert!(!items.contains_key("root"));
    assert_eq!(items.get("all-agents").map(String::as_str), Some("true"));
    assert_eq!(items.get("model").map(String::as_str), Some("model-b"));
}

#[test]
fn knowledge_operations_are_named_and_bounded() {
    assert_eq!(KNOWLEDGE_OPERATIONS.len(), 29);
    assert!(KNOWLEDGE_OPERATIONS.contains(&"Inspect business test receipt"));
    assert_eq!(KNOWLEDGE_OPERATIONS.iter().collect::<std::collections::BTreeSet<_>>().len(), KNOWLEDGE_OPERATIONS.len());
    assert!(KNOWLEDGE_OPERATIONS.contains(&"Refresh project business logic"));
    assert_eq!(KNOWLEDGE_OPERATIONS.first(), Some(&"Knowledge catalog"));
    assert_eq!(KNOWLEDGE_OPERATIONS.last(), Some(&"Handoff resume apply"));
}

#[test]
fn knowledge_mutations_use_only_successful_current_preview_values() {
    let export = json!({"preview":true,"expected_revision":"rev-a","preview_digest":"digest-a"});
    assert_eq!(
        knowledge_preview_values("Handoff export preview", &export),
        Some(("digest-a", Some("rev-a")))
    );
    let resume = json!({"preview":true,"resume_allowed":true,"revision":"rev-b","preview_digest":"digest-b"});
    assert_eq!(
        knowledge_preview_values("Handoff resume preview", &resume),
        Some(("digest-b", Some("rev-b")))
    );
    let batch = json!({"success":true,"preview":true,"preview_digest":"digest-c"});
    assert_eq!(
        knowledge_preview_values("Knowledge batch preview", &batch),
        Some(("digest-c", None))
    );
    let blocked = json!({"preview":true,"resume_allowed":false,"revision":"rev-b","preview_digest":"digest-b"});
    assert_eq!(
        knowledge_preview_values("Handoff resume preview", &blocked),
        None
    );
    assert_eq!(
        knowledge_preview_values("Handoff export preview", &json!({"preview":false})),
        None
    );
    assert_eq!(knowledge_preview_values("unrelated preview", &export), None);
}

#[test]
fn maintenance_cli_operations_have_named_native_destinations() {
    assert_eq!(
        MAINTENANCE_OPERATIONS,
        [
            ("Clean build/cache files", "Clean build/cache files"),
            (
                "Cleanup agent state and inspect ports",
                "Cleanup agent state and inspect ports",
            ),
            ("Optimize offline databases", "Optimize offline databases"),
        ]
    );
    assert!(view_destination("Maintenance").is_some());
    assert!(!PAGES
        .iter()
        .any(|(_, views)| views.contains(&"Operator tools")));
}

#[test]
fn project_inventory_links_only_to_existing_scoped_views() {
    for target in [
        "Project config",
        "Plans",
        "Tasks",
        "Memory",
        "Incidents",
        "Worktrees",
        "Endpoint analytics",
    ] {
        assert!(
            view_destination(target).is_some(),
            "missing project destination: {target}"
        );
    }
}

#[test]
fn task_creation_sends_canonical_nested_contract() {
    let payload = task_create_payload(TaskCreateInput {
        root: "/repo",
        goal: "  Build a native app  ",
        criteria: "first criterion\n\n second criterion  \n",
        scope: "repository",
        risk_profile: "high",
        description: "  Scoped description  ",
        non_goals: "one\ntwo",
        constraints: "constraint",
        session_id: "session-1",
        slo_json: "{\"max_runtime_seconds\":30}",
    })
    .unwrap();

    assert_eq!(payload["op"], "task_create");
    assert_eq!(payload["args"]["root"], "/repo");
    assert_eq!(
        payload["args"]["contract"],
        json!({
            "goal":"  Build a native app  ",
            "acceptance_criteria":["first criterion", "second criterion"],
            "scope":"repository",
            "risk_profile":"high",
            "description":"  Scoped description  ",
            "non_goals":["one", "two"],
            "constraints":["constraint"],
            "slo_profile":{"max_runtime_seconds":30}
        })
    );
    assert_eq!(
        payload["args"]["context"],
        json!({"session_id":"session-1"})
    );
    assert_eq!(payload["args"]["confirmed"], true);
    assert!(payload["args"].get("criteria").is_none());
}

#[test]
fn task_creation_rejects_non_object_slo_json() {
    for invalid in ["not json", "[]", "42", "null"] {
        assert!(task_create_payload(TaskCreateInput {
            root: "/repo",
            goal: "goal",
            criteria: "criterion",
            scope: "task",
            risk_profile: "normal",
            description: "",
            non_goals: "",
            constraints: "",
            session_id: "",
            slo_json: invalid,
        })
        .is_err());
    }
}

#[test]
fn task_revision_uses_full_contract_and_explicit_session_scope() {
    let payload = task_revision_payload(
        TaskCreateInput {
            root: "/repo",
            goal: "Updated goal",
            criteria: "one\ntwo",
            scope: "repository",
            risk_profile: "high",
            description: "Updated details",
            non_goals: "unrelated",
            constraints: "stay local",
            session_id: "session-2",
            slo_json: "{\"max_runtime_seconds\":30}",
        },
        "task-1",
        "requirements clarified",
        "4",
    )
    .unwrap();

    assert_eq!(payload["op"], "task");
    assert_eq!(payload["args"]["action"], "revise");
    assert_eq!(payload["args"]["id"], "task-1");
    assert_eq!(payload["args"]["reason"], "requirements clarified");
    assert_eq!(payload["args"]["root"], "/repo");
    assert_eq!(payload["args"]["context"]["session_id"], "session-2");
    assert_eq!(payload["args"]["contract"]["goal"], "Updated goal");
    assert_eq!(
        payload["args"]["contract"]["acceptance_criteria"],
        json!(["one", "two"])
    );
    assert_eq!(payload["args"]["contract"]["risk_profile"], "high");
    assert_eq!(
        payload["args"]["contract"]["slo_profile"]["max_runtime_seconds"],
        30
    );
    assert_eq!(payload["args"]["confirmed"], true);
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();
    assert_eq!(items.get("id").map(String::as_str), Some("task-1"));
    assert_eq!(
        items.get("reason").map(String::as_str),
        Some("requirements clarified")
    );
    assert_eq!(
        items.get("contract.goal").map(String::as_str),
        Some("Updated goal")
    );
    assert_eq!(
        items.get("session_id").map(String::as_str),
        Some("session-2")
    );
}

#[test]
fn task_creation_confirmation_shows_nested_contract_fields() {
    let payload = task_create_payload(TaskCreateInput {
        root: "/repo",
        goal: "Build a native app",
        criteria: "Tests pass",
        scope: "repository",
        risk_profile: "high",
        description: "Replace dashboard",
        non_goals: "No web UI",
        constraints: "No legacy behavior",
        session_id: "session-2",
        slo_json: "{\"max_runtime_seconds\":30}",
    })
    .unwrap();
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();

    assert_eq!(items.get("root").map(String::as_str), Some("/repo"));
    assert_eq!(
        items.get("contract.goal").map(String::as_str),
        Some("Build a native app")
    );
    assert_eq!(
        items
            .get("contract.acceptance_criteria")
            .map(String::as_str),
        Some("[\"Tests pass\"]")
    );
    assert_eq!(
        items.get("contract.scope").map(String::as_str),
        Some("repository")
    );
    assert_eq!(
        items.get("contract.risk_profile").map(String::as_str),
        Some("high")
    );
    assert_eq!(
        items.get("contract.description").map(String::as_str),
        Some("Replace dashboard")
    );
    assert_eq!(
        items.get("contract.non_goals").map(String::as_str),
        Some("[\"No web UI\"]")
    );
    assert_eq!(
        items.get("contract.constraints").map(String::as_str),
        Some("[\"No legacy behavior\"]")
    );
    assert_eq!(
        items.get("contract.slo_profile").map(String::as_str),
        Some("{\"max_runtime_seconds\":30}")
    );
    assert_eq!(
        items.get("session_id").map(String::as_str),
        Some("session-2")
    );
}

#[test]
fn scoped_views_are_named_operations() {
    assert_eq!(
        view_request("Plan board", "/repo", "plan_1"),
        json!({"op":"plan_board","args":{"view":"Plan board","root":"/repo","id":"plan_1"}})
    );
}
#[test]
fn rows_are_bounded() {
    let mut rows = Vec::new();
    flatten(&json!(vec![1; MAX_ROWS + 10]), "", 0, &mut rows);
    assert_eq!(rows.len(), MAX_ROWS);
}
#[test]
fn context_switch_discards_scope_bound_targets_and_cursors() {
    let mut app = Desktop::ready_for_test();
    app.entity = "old-task".into();
    app.plan_task = "old-plan-card".into();
    app.revision = "old-revision".into();
    app.memory_scope_id = "old-session".into();
    app.goal = "old repository goal".into();
    app.task_contract_revision = "17".into();
    app.task_scope = "repository".into();
    app.task_risk = "critical".into();
    app.prompt = "old prompt".into();
    app.archive_path = "old export path".into();
    app.stream_id = "old-stream".into();
    app.history_cursor = 42;
    app.event_cursor = 42;
    app.trace_offset = 100;
    app.trace_content_offset = 200;
    app.task_offset = 100;
    app.incident_message = "old incident".into();
    app.incident_root_cause = "old cause".into();
    app.incident_verified_fix = "old fix".into();
    app.incident_resolved = true;
    app.snapshot = Some(json!({"old": true}));
    app.pending = Some(Pending {
        label: "old operation".into(),
        payload: json!({}),
    });
    assert!(!app.can_edit_context());
    app.reset_scope();
    assert!(app.can_edit_context());
    assert!(app.pending.is_none() && app.snapshot.is_none());
    assert!(app.entity.is_empty() && app.plan_task.is_empty() && app.revision.is_empty());
    assert!(app.task_contract_revision.is_empty());
    assert_eq!(app.task_scope, "task");
    assert_eq!(app.task_risk, "normal");
    assert!(app.incident_message.is_empty() && app.incident_root_cause.is_empty());
    assert!(app.incident_verified_fix.is_empty() && !app.incident_resolved);
    assert!(app.memory_scope_id.is_empty() && app.stream_id.is_empty());
    assert!(app.goal.is_empty() && app.prompt.is_empty() && app.archive_path.is_empty());
    assert_eq!(
        (
            app.history_cursor,
            app.event_cursor,
            app.trace_offset,
            app.trace_content_offset,
            app.task_offset
        ),
        (0, 0, 0, 0, 0)
    );
    app.installation_open = true;
    assert!(!app.can_edit_context());
}
#[test]
fn inspecting_exact_task_loads_full_contract_and_revision_into_editor() {
    let mut app = Desktop::ready_for_test();
    app.entity = "task-1".into();
    app.repo = "/repo".into();
    let task = json!({
        "task_id": "task-1",
        "contract": {
            "goal": "Goal", "description": "Description", "acceptance_criteria": ["one", "two"],
            "scope": "repository", "non_goals": ["outside"], "constraints": ["local"],
            "risk_profile": "high", "slo_profile": {"max_runtime_seconds": 30}
        },
        "context": {"session_id": "session-1"},
        "checkpoint": {"state_data": {"contract_revision": 7}}
    });

    assert!(app.load_task_contract(&task));
    assert_eq!(app.goal, "Goal");
    assert_eq!(app.description, "Description");
    assert_eq!(app.criteria, "one\ntwo");
    assert_eq!(app.task_scope, "repository");
    assert_eq!(app.task_risk, "high");
    assert_eq!(app.task_non_goals, "outside");
    assert_eq!(app.task_constraints, "local");
    assert_eq!(app.task_session, "session-1");
    assert_eq!(
        serde_json::from_str::<Value>(&app.task_slo).unwrap(),
        json!({"max_runtime_seconds":30})
    );
    assert_eq!(app.task_contract_revision, "7");
    assert_eq!(app.repo, "/repo");
    let different = json!({"task_id":"task-2","contract":{"goal":"Do not load"}});
    assert!(!app.load_task_contract(&different));
    assert_eq!(app.goal, "Goal");
}

#[test]
fn confirmation_includes_exact_mutation_identity_and_excludes_binary_or_secrets() {
    let payload = request(
        "model_manage",
        json!({"model":"fixture:7b", "action":"delete",
        "execution_id":"task_a","revision":"rev_1","depends_on_json":"[]",
        "archive_password":"secret","image":"large-bytes"}),
    );
    let items: std::collections::BTreeMap<_, _> =
        confirmation_items(&payload).into_iter().collect();
    assert_eq!(items.get("model").map(String::as_str), Some("fixture:7b"));
    assert_eq!(
        items.get("execution_id").map(String::as_str),
        Some("task_a")
    );
    assert_eq!(items.get("revision").map(String::as_str), Some("rev_1"));
    assert_eq!(items.get("depends_on_json").map(String::as_str), Some("[]"));
    assert!(!items.contains_key("archive_password") && !items.contains_key("image"));
}

#[test]
fn all_native_views_render_offline_without_spawning_adapter() {
    for (layout, size) in [
        ("compact", egui::vec2(800.0, 500.0)),
        // An 800×600 physical window at 125% maps to these logical points.
        ("125%-scaled compact", egui::vec2(640.0, 480.0)),
        ("standard", egui::vec2(1200.0, 760.0)),
    ] {
        for (locale, refresh_label) in [
            (settings::Locale::English, "Refresh"),
            (settings::Locale::Czech, "Obnovit"),
        ] {
            for appearance in [settings::Appearance::Light, settings::Appearance::Dark] {
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.repo = "/repo".into();
                app.locale = locale;
                app.appearance = appearance;
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                theme::install(&ctx);
                ctx.set_theme(appearance.preference());
                for (page, (_, views)) in PAGES.iter().enumerate() {
                    for (view, name) in views.iter().enumerate() {
                        assert!(app.navigate(page, view), "Could not navigate to {name}");
                        assert_eq!(
                            app.current(),
                            *name,
                            "Rendered the wrong destination for {name}"
                        );
                        let input = egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                            ..Default::default()
                        };
                        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
                        assert!(
                            !output.shapes.is_empty(),
                            "No {layout} rendering for {name} in {locale:?}/{appearance:?}"
                        );
                        assert!(
                            output.platform_output.accesskit_update.is_some(),
                            "No {layout} accessibility tree for {name} in {locale:?}/{appearance:?}"
                        );
                        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
                        let unnamed_buttons = tree
                            .nodes
                            .iter()
                            .filter(|(_, node)| {
                                node.role() == egui::accesskit::Role::Button
                                    && !node.label().is_some_and(|label| {
                                        label.trim().chars().any(char::is_alphanumeric)
                                    })
                            })
                            .map(|(_, node)| format!("{:?} at {:?}", node.label(), node.bounds()))
                            .collect::<Vec<_>>();
                        assert!(
                            unnamed_buttons.is_empty(),
                            "Unnamed accessible button for {name} in the {layout} layout and {locale:?}/{appearance:?}: {unnamed_buttons:?}"
                        );
                        let unnamed_inputs = tree
                            .nodes
                            .iter()
                            .filter(|(_, node)| {
                                matches!(
                                    node.role(),
                                    egui::accesskit::Role::CheckBox
                                        | egui::accesskit::Role::RadioButton
                                        | egui::accesskit::Role::TextInput
                                        | egui::accesskit::Role::MultilineTextInput
                                        | egui::accesskit::Role::ComboBox
                                        | egui::accesskit::Role::EditableComboBox
                                        | egui::accesskit::Role::Slider
                                        | egui::accesskit::Role::SpinButton
                                ) && !node.label().is_some_and(|label| {
                                    label.trim().chars().any(char::is_alphanumeric)
                                }) && node.labelled_by().is_empty()
                            })
                            .map(|(_, node)| format!("{:?} at {:?}", node.role(), node.bounds()))
                            .collect::<Vec<_>>();
                        assert!(
                            unnamed_inputs.is_empty(),
                            "Unnamed accessible input for {name} in the {layout} layout and {locale:?}/{appearance:?}: {unnamed_inputs:?}"
                        );
                        if *name == "Settings" {
                            let theme_labels = if locale == settings::Locale::Czech {
                                ["Systém", "Světlý", "Tmavý"]
                            } else {
                                ["System", "Light", "Dark"]
                            };
                            for label in theme_labels {
                                assert!(
                                    tree.nodes.iter().any(|(_, node)| {
                                        node.role() == egui::accesskit::Role::Button
                                            && node.label() == Some(label)
                                    }),
                                    "Missing accessible theme option {label} in {locale:?}"
                                );
                            }
                        }
                        assert!(
                            tree.nodes.iter().any(|(_, node)| {
                                node.role() == egui::accesskit::Role::Button
                                    && node.label() == Some(refresh_label)
                                    && !node.is_disabled()
                                    && node.bounds().is_some_and(|bounds| {
                                        bounds.x0 >= 0.0
                                            && bounds.y0 >= 0.0
                                            && bounds.x1 <= size.x as f64
                                            && bounds.y1 <= size.y as f64
                                    })
                            }),
                            "No on-screen {refresh_label} control for {name} in the {layout} layout and {locale:?}/{appearance:?}"
                        );
                        if layout == "125%-scaled compact" {
                            let refresh_bounds = tree
                                .nodes
                                .iter()
                                .find(|(_, node)| {
                                    node.role() == egui::accesskit::Role::Button
                                        && node.label() == Some(refresh_label)
                                        && !node.is_disabled()
                                })
                                .and_then(|(_, node)| node.bounds())
                                .unwrap_or_else(|| {
                                    panic!(
                                        "Missing accessible {refresh_label} control for {name} in {locale:?}/{appearance:?}"
                                    )
                                });
                            assert!(
                                refresh_bounds.x1 - refresh_bounds.x0 >= 40.0
                                    && refresh_bounds.y1 - refresh_bounds.y0 >= 24.0
                                    && refresh_bounds.x0 >= 0.0
                                    && refresh_bounds.y0 >= 0.0
                                    && refresh_bounds.x1 <= size.x as f64
                                    && refresh_bounds.y1 <= size.y as f64,
                                "Accessible {refresh_label} control must remain meaningful and on-screen for {name} in {locale:?}/{appearance:?}: {refresh_bounds:?}"
                            );

                            ctx.memory_mut(|memory| {
                                if let Some(focused) = memory.focused() {
                                    memory.surrender_focus(focused);
                                }
                            });
                            let tab_output = crate::run_ui_frame(
                                &ctx,
                                egui::RawInput {
                                    screen_rect: Some(egui::Rect::from_min_size(
                                        egui::Pos2::ZERO,
                                        size,
                                    )),
                                    events: vec![egui::Event::Key {
                                        key: egui::Key::Tab,
                                        physical_key: None,
                                        pressed: true,
                                        repeat: false,
                                        modifiers: egui::Modifiers::NONE,
                                    }],
                                    ..Default::default()
                                },
                                |ui| app.render_ui(ui),
                            );
                            let focused = ctx.memory(|memory| memory.focused());
                            let focused_response = focused.and_then(|id| ctx.read_response(id));
                            assert!(
                                focused_response.as_ref().is_some_and(|response| {
                                    response.has_focus()
                                        && response.rect.width() >= 24.0
                                        && response.rect.height() >= 24.0
                                        && egui::Rect::from_min_size(egui::Pos2::ZERO, size)
                                            .contains_rect(response.rect)
                                }),
                                "Tab after navigating to {name} must focus a meaningful control fully inside {layout} in {locale:?}/{appearance:?}; focus={focused:?}, response={:?}",
                                focused_response.as_ref().map(|response| response.rect)
                            );
                            assert!(
                                app.busy.is_none()
                                    && app.operations.is_empty()
                                    && app.pending.is_none(),
                                "Keyboard navigation must not launch backend work for {name} in {locale:?}/{appearance:?}: busy={:?}, operations={}, pending={}, output_shapes={}",
                                &app.busy,
                                app.operations.len(),
                                app.pending.is_some(),
                                tab_output.shapes.len(),
                            );
                        }
                        assert!(
                            app.busy.is_none() && app.operations.is_empty(),
                            "Unexpected adapter for {name} in the {layout} layout"
                        );
                        assert!(
                            app.pending.is_none(),
                            "Unexpected confirmation for {name} in the {layout} layout"
                        );
                    }
                }
            }
        }
    }
}

#[test]
fn compact_task_workspace_leaves_room_for_the_result_below_app_navigation() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.repo = "/repo".into();
    let (page, view) = view_destination("Tasks").unwrap();
    assert!(app.navigate(page, view));
    app.entity = "task_compact".into();
    app.snapshot_view = "Inspect task contract".into();
    app.snapshot = Some(json!({"success":true,"task":{
        "task_id":"task_compact", "status":"active", "owner":"Reviewer",
        "contract":{"goal":"A deliberately long task title that should not consume the workspace ".repeat(8),
                    "acceptance_criteria":["Read the next step without scrolling the surrounding application."]},
        "checkpoint":{"phase":"verification","next_action":"Review the exact current evidence.","blockers":[]}
    }}));
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    theme::install(&ctx);
    let input = || egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 500.0),
        )),
        ..Default::default()
    };
    let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
    let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
    let tree = output.platform_output.accesskit_update.unwrap();
    let accessible_names = tree
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or(node.value()))
        .map(str::to_owned)
        .collect::<Vec<_>>();
    for expected in [
        "Contract",
        "Run history",
        "Verification",
        "More actions",
        "Back to task list",
        "Details",
        "Next step",
        "Review the exact current evidence.",
    ] {
        let node = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label() == Some(expected) || node.value() == Some(expected)).then_some(node)
            })
            .unwrap_or_else(|| {
                panic!(
                    "Missing compact task content: {expected}; accessible names at this viewport: {accessible_names:?}"
                )
            });
        let bounds = node.bounds().unwrap();
        assert!(
            bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y0 >= 0.0 && bounds.y1 < 470.0,
            "Task content is outside usable workspace: {expected}: {bounds:?}"
        );
    }
    assert!(app.operations.is_empty());
}
#[test]
fn log_follow_is_opt_in_and_stops_on_navigation_or_failed_read() {
    let mut app = Desktop::ready_for_test();
    assert!(!app.auto_log);
    let (service_page, service_view) = view_destination("Service health").unwrap();
    let (health_page, health_view) = view_destination("Runtime health").unwrap();
    app.navigate(service_page, service_view);
    assert_eq!(app.current(), "Service health");
    app.auto_log = true;
    app.navigate(health_page, health_view);
    assert!(!app.auto_log);
    app.navigate(service_page, service_view);
    app.auto_log = true;
    queue_completion(&mut app, "Service health", Err("offline".into()), false);
    app.receive();
    assert!(!app.auto_log);
    assert!(app.status.contains("offline"));
}

#[test]
fn log_catalog_receipt_keeps_the_accepted_tail_and_navigation_reloads_it() {
    let mut app = Desktop::ready_for_test();
    let logs = view_destination("Service health").unwrap();
    let health = view_destination("Runtime health").unwrap();
    app.navigate(logs.0, logs.1);
    let tail = json!({"success":true,"source":"hub","before":null,
        "lines":["INFO current tail"],"available":true,"has_more":false,
        "next_cursor":null,"range_start":0,"range_end":18,"snapshot_end":18});
    queue_completion(&mut app, "Service health", Ok(tail.clone()), false);
    app.logs.record_request(
        app.next_request_id,
        app.scope_id,
        &app.logs.tail_request(250),
    );
    app.receive();
    assert_eq!(app.snapshot.as_ref(), Some(&tail));
    assert!(app.logs.can_follow(app.scope_id));

    queue_completion(
        &mut app,
        "Log sources",
        Ok(json!({"success":true,"default_source":"hub",
        "sources":[{"id":"hub","label":"Hub","family":"hub","archived":false,"available":true}],
        "sources_truncated":false})),
        false,
    );
    app.logs.record_request(
        app.next_request_id,
        app.scope_id,
        &log_workspace::State::sources_request(),
    );
    app.receive();
    assert_eq!(app.snapshot.as_ref(), Some(&tail));
    assert_eq!(app.snapshot_view, "Service health");
    assert!(app.logs.sources_loaded());

    app.auto_log = true;
    assert!(app.navigate(health.0, health.1));
    assert!(app.navigate(logs.0, logs.1));
    assert!(
        app.snapshot.is_none(),
        "A generic cached snapshot cannot restore a log cursor session"
    );
    assert!(!app.auto_log);
    assert!(!app.logs.can_follow(app.scope_id));
}

#[test]
fn named_observability_reads_have_distinct_keys_and_bounded_deadlines() {
    for operation in [
        "log_sources",
        "log_tail",
        "repair_priorities",
        "swarm_page",
        "swarm_detail",
        "task_blackboard",
        "daemon_status",
    ] {
        let first = request(operation, json!({"root":"repo-a","offset":0}));
        let second = request(operation, json!({"root":"repo-a","offset":100}));
        let (key, mutating) = request_operation_key(&first);
        assert!(!mutating, "{operation} is a fixed read");
        assert_ne!(key, request_operation_key(&second).0);
        assert_eq!(transport::adapter_timeout(&first), Duration::from_secs(60));
    }
}

#[test]
fn a_fresh_degraded_health_receipt_updates_connectivity_without_rewriting_failure() {
    let mut app = Desktop::ready_for_test();
    let health = view_destination("Runtime health").unwrap();
    app.navigate(health.0, health.1);
    app.service = Some(false);
    let report = json!({"success":false,"hub_online":true,"degraded":true,
        "dependency_status":{"scheduler.status":{"degraded":true,"error":"unavailable"}}});
    queue_completion(&mut app, "Runtime health", Ok(report.clone()), false);
    app.receive();
    assert_eq!(app.service, Some(true));
    assert_eq!(app.snapshot.as_ref(), Some(&report));
    assert!(app.status.contains("degraded Hub state received"));
    assert!(app.response_error.is_none());
}
#[test]
fn support_archive_password_is_not_indexed_by_generic_search() {
    let mut app = Desktop::ready_for_test();
    queue_completion(
        &mut app,
        "Export encrypted diagnostics",
        Ok(
            json!({"success":true,"file":"support.zip","bytes":100,"archive_password":"fixture-secret"}),
        ),
        true,
    );
    app.receive();
    assert!(app
        .rows
        .iter()
        .all(|row| !row.path.contains("password") && !row.value.contains("fixture-secret")));
    assert_eq!(
        app.snapshot.as_ref().unwrap()["archive_password"],
        "fixture-secret"
    );
    assert!(!app.reveal_trace);
    app.navigate(
        view_destination("Project and diagnostics archives")
            .unwrap()
            .0,
        view_destination("Project and diagnostics archives")
            .unwrap()
            .1,
    );
    assert!(app.snapshot.is_none());
}
#[test]
fn failed_worker_invalidates_previous_snapshot_and_mutation_revision() {
    let mut app = Desktop::ready_for_test();
    app.snapshot = Some(json!({"success":true}));
    app.revision = "stale".into();
    queue_completion(&mut app, "Edit plan task", Err("conflict".into()), true);
    app.receive();
    assert!(app.snapshot.is_none() && app.revision.is_empty());
    assert!(app.busy.is_none() && app.operations.is_empty());
    assert!(app.status.contains("conflict"));
}

#[test]
fn rejected_plan_write_preserves_edits_without_authorizing_a_retry() {
    let mut app = Desktop::ready_for_test();
    app.entity = "plan_alpha".into();
    app.revision = "r1".into();
    app.plan_draft = PlanDraft::from_response(
        &json!({"success":true,"file_revision":"r1","plan":{
            "id":"plan_alpha","title":"Original","description":""
        }}),
        "plan_alpha",
        "",
    );
    app.plan_draft
        .as_mut()
        .unwrap()
        .edited
        .insert("title".into(), json!("My edits"));
    queue_completion(
        &mut app,
        "Update plan",
        Ok(json!({"success":false,"error":"revision conflict"})),
        true,
    );
    app.receive();
    let draft = app.plan_draft.as_ref().unwrap();
    assert_eq!(draft.edited["title"], "My edits");
    assert_eq!(draft.revision, "r1");
    assert!(app.revision.is_empty());
    assert!(!draft.matches(&app.entity, &app.plan_task, &app.revision));
    assert!(app.status.contains("operation failed"));
}

#[test]
fn plan_task_save_reuses_only_an_exact_receipt_without_losing_later_edits() {
    for (scenario, title, view_changed) in [
        ("saved", "Saved title", false),
        ("later edit", "Typed after confirmation", false),
        ("wrong task", "Submitted title", false),
        ("incomplete", "Submitted title", false),
        ("unknown", "Submitted title", false),
        ("other selection", "Other title", true),
    ] {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = PathBuf::from("/nonexistent-plan-save-test-installation");
        app.repo = "/plan-save-repo".into();
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "plan_work".into();
        app.plan_task = "task_card".into();
        app.revision = "rev1".into();
        let plan = json!({"success":true,"file_revision":"rev1","plan":{
            "id":"plan_work","title":"Prepare the release","tasks":{
                "task_card":{"title":"Original","description":"Plan description"},
                "task_other":{"title":"Other title","description":"Other card"}
            }
        }});
        let mut draft = PlanDraft::from_response(&plan, "plan_work", "task_card").unwrap();
        draft
            .edited
            .insert("title".into(), json!("Submitted title"));
        app.plan_draft = Some(draft);
        let mut receipt = json!({"success":true,"plan_id":"plan_work","task_id":"task_card",
            "file_revision":"rev2","task":{"title":"Saved title","description":"Plan description",
                "next_action":"Use the saved result","acceptance_criteria":["Confirm the next step"]}});
        match scenario {
            "wrong task" => receipt["task_id"] = json!("task_other"),
            "incomplete" => receipt["task"] = json!(null),
            "unknown" => receipt["outcome_unknown"] = json!(true),
            _ => {}
        }
        queue_completion(&mut app, "Edit plan task", Ok(receipt), true);
        app.remember_draft_submission(
            app.next_request_id,
            &request(
                "plan_task_edit",
                json!({
                    "root":app.repo,"id":"plan_work","task_id":"task_card","revision":"rev1",
                    "title":"Submitted title","confirmed":true
                }),
            ),
        );
        if scenario == "later edit" {
            app.plan_draft
                .as_mut()
                .unwrap()
                .edited
                .insert("title".into(), json!(title));
        }
        if view_changed {
            assert!(app.select_plan_target("plan_work", "task_other", "rev1"));
            app.plan_draft = PlanDraft::from_response(&plan, "plan_work", "task_other");
            app.snapshot_view = "Plan board".into();
        }
        app.receive();
        let draft = app.plan_draft.as_ref().unwrap();
        assert_eq!(draft.edited["title"], title, "{scenario}");
        assert!(app.operations.is_empty(), "{scenario}");
        if scenario == "saved" {
            assert!(draft.matches("plan_work", "task_card", "rev2"));
            assert!(draft.patch().is_empty());
            assert_eq!(draft.plan_title, "Prepare the release");
            assert_eq!(draft.original["next_action"], "Use the saved result");
            assert_eq!(draft.acceptance_criteria(), &["Confirm the next step"]);
            let root = app.repo.clone();
            let scope = app.scope_id;
            let draft = draft.clone();
            assert!(app.choose_plan_execution_task(&egui::Context::default(), &root, scope, draft));
            assert_eq!(app.current(), "Tasks");
            assert_eq!(app.revision, "rev2");
        } else if view_changed {
            assert_eq!(app.revision, "rev1");
            assert_eq!(app.snapshot_view, "Plan board");
            assert_eq!(app.background_results.len(), 1);
        } else {
            assert!(app.revision.is_empty(), "{scenario}");
            assert!(
                draft.matches("plan_work", "task_card", "rev1"),
                "{scenario}"
            );
        }
    }
}

#[test]
fn ui_async_stale_view_completion_does_not_replace_current_view() {
    let mut app = Desktop::ready_for_test();
    queue_completion(
        &mut app,
        "Plans",
        Ok(json!({"success": true, "items": ["old scope"]})),
        false,
    );

    app.navigate(1, 0);
    app.receive();

    assert!(app.snapshot.is_none());
    assert!(app.busy.is_none() && app.operations.is_empty());
    assert!(app.status.contains("previous view; result retained"));
}

#[test]
fn root_scope_change_discards_cached_view_payloads_and_fences_late_results() {
    let mut app = Desktop::ready_for_test();
    app.repo = "/repo-a".into();
    app.snapshot_view = "Projects".into();
    app.snapshot = Some(json!({"success":true,"items":["repo-a"]}));
    app.entity = "repo-a selection".into();
    app.cache_current_view();
    queue_completion(
        &mut app,
        "Projects",
        Ok(json!({"success":true,"items":["late repo-a response"]})),
        false,
    );
    let old_scope = app.scope_id;

    app.repo = "/repo-b".into();
    app.reset_scope();
    app.receive();

    assert_ne!(app.scope_id, old_scope);
    assert!(app.snapshot.is_none());
    assert!(app.rows.is_empty());
    assert!(app.entity.is_empty());
    assert!(app.view_cache.is_empty());
    assert!(app
        .status
        .contains("previous repository scope; result retained"));
}

#[test]
fn navigating_restores_this_views_response_and_shared_draft_without_changing_scope() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.repo = "/repo".into();
    app.snapshot_view = "Overview".into();
    app.snapshot = Some(json!({"success":true,"home":true}));
    app.status = "Overview: response received".into();
    app.entity = "overview selection".into();
    let scope_id = app.scope_id;
    let (projects_page, projects_view) = view_destination("Projects").unwrap();
    let (home_page, home_view) = view_destination("Overview").unwrap();

    app.navigate(projects_page, projects_view);
    assert!(app.snapshot.is_none());
    assert!(app.entity.is_empty());
    assert_eq!(app.scope_id, scope_id);
    app.snapshot_view = "Projects".into();
    app.snapshot = Some(json!({"success":true,"projects":true}));
    app.entity = "project selection".into();

    app.navigate(home_page, home_view);

    assert_eq!(app.scope_id, scope_id);
    assert_eq!(app.snapshot_view, "Overview");
    assert_eq!(app.snapshot.as_ref().unwrap()["home"], true);
    assert_eq!(app.status, "Overview: response received");
    assert_eq!(app.entity, "overview selection");
}

#[test]
fn evicted_view_response_is_reported_when_reopened() {
    let mut app = Desktop::ready_for_test();
    app.snapshot_view = "Overview".into();
    app.snapshot = Some(json!({"success":true}));
    app.cache_current_view();
    app.trim_view_cache(0);

    app.restore_view(0, 0);

    assert!(app.snapshot.is_none());
    assert!(app.status.contains("was evicted"));
    assert!(app.status.contains("Refresh to load it again"));
}

#[test]
fn ui_async_trace_index_destination_follows_page_order() {
    let (page, view) = view_destination("Trace index").unwrap();
    assert_eq!(PAGES[page].1[view], "Trace index");
}

#[test]
fn ui_async_read_and_mutation_navigation_preserves_operation_scope() {
    let mut app = Desktop::ready_for_test();
    queue_running(&mut app, "Overview", "read:{\"view\":\"Overview\"}", false);
    assert!(app.can_navigate());
    assert!(app.can_edit_context());
    app.navigate(1, 0);
    assert_eq!(app.page, 1);

    queue_running(&mut app, "Save settings", "mutation:settings:null", true);
    assert!(app.can_navigate());
}

#[test]
fn ui_async_operation_admission_allows_distinct_keys_and_rejects_same_scope_conflict() {
    let mut app = Desktop::ready_for_test();
    let first = json!({"op":"read", "args":{"view":"Overview"}});
    let second = json!({"op":"read", "args":{"view":"Projects"}});
    let (first_key, _) = request_operation_key(&first);
    let (second_key, _) = request_operation_key(&second);
    queue_running(&mut app, "Overview", &first_key, false);

    assert!(!app.operation_conflicts_in_scope(&second_key, false, &app.repo));
    assert!(app.operation_conflicts_in_scope(&first_key, false, &app.repo));

    let (mutation_key, mutation) = request_operation_key(&json!({"op":"save_settings"}));
    assert!(mutation);
    queue_running(&mut app, "Save settings", &mutation_key, true);
    app.navigate(2, 0);
    assert!(app.operation_conflicts_in_scope(&mutation_key, mutation, &app.repo));
    let (other_mutation, _) = request_operation_key(&json!({"op":"other_write"}));
    assert!(!app.operation_conflicts_in_scope(&other_mutation, true, &app.repo));
}

#[test]
fn ui_async_stale_mutation_completion_is_retained_without_replacing_new_view() {
    let mut app = Desktop::ready_for_test();
    queue_completion(
        &mut app,
        "Save settings",
        Ok(json!({"success": true, "revision": "r2"})),
        true,
    );
    let request_id = app.next_request_id;
    app.navigate(2, 0);
    app.receive();

    assert!(app.snapshot.is_none());
    assert_eq!(
        app.background_results[&request_id].result.as_ref().unwrap()["revision"],
        "r2"
    );
    assert!(app.status.contains("previous view; result retained"));
}

#[test]
fn ui_async_mismatched_request_id_is_marked_unknown() {
    let mut app = Desktop::ready_for_test();
    queue_completion(&mut app, "Overview", Ok(json!({"success": true})), false);
    app.operations[0].request_id += 1;
    app.receive();
    assert!(app.snapshot.is_none());
    assert_eq!(app.background_results.len(), 1);
}

#[test]
fn ui_async_escape_does_not_claim_running_worker_was_cancelled() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (tx, receiver) = mpsc::channel();
    app.operations.push(RunningOperation {
        request_id: 1,
        scope_id: app.scope_id,
        key: "mutation:test:Save settings".into(),
        conflict_scope: app.repo.clone(),
        label: "Save settings".into(),
        mutating: true,
        lifecycle_restart: false,
        receiver,
    });
    app.sync_busy();
    let ctx = egui::Context::default();
    let _ = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            events: vec![egui::Event::Key {
                key: egui::Key::Escape,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            ..Default::default()
        },
        |ui| app.render_ui(ui),
    );
    assert_eq!(app.operations.len(), 1);
    assert!(!app.status.contains("cancelled"));
    drop(tx);
}

#[test]
fn macos_command_m_minimizes_before_focused_text_input_without_changing_draft() {
    let ctx = egui::Context::default();
    ctx.set_os(egui::os::OperatingSystem::Mac);
    install_native_window_shortcuts(&ctx);
    let editor = egui::Id::unique("minimize-draft");
    let mut draft = "Unsaved plan title".to_owned();
    let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
        ui.add(egui::TextEdit::singleline(&mut draft).id(editor))
            .request_focus();
    });
    assert!(ctx.memory(|memory| memory.has_focus(editor)));
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            events: vec![egui::Event::Key {
                key: egui::Key::M,
                physical_key: Some(egui::Key::M),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::MAC_CMD | egui::Modifiers::COMMAND,
            }],
            ..Default::default()
        },
        |ui| {
            assert!(!ui.input(|input| input.key_pressed(egui::Key::M)));
            ui.add(egui::TextEdit::singleline(&mut draft).id(editor));
        },
    );
    assert_eq!(
        output.viewport_output[&egui::ViewportId::ROOT].commands,
        [egui::ViewportCommand::Minimized(true)]
    );
    assert_eq!(draft, "Unsaved plan title");
}

#[test]
fn macos_minimize_shortcut_does_not_capture_other_keys_platforms_or_unfocused_windows() {
    use egui::os::OperatingSystem::{Mac, Nix, Windows};
    let mac_command = egui::Modifiers::MAC_CMD | egui::Modifiers::COMMAND;
    for (os, modifiers, focused, pressed) in [
        (Mac, egui::Modifiers::NONE, true, true),
        (Mac, egui::Modifiers::CTRL, true, true),
        (Mac, mac_command | egui::Modifiers::SHIFT, true, true),
        (Mac, mac_command | egui::Modifiers::ALT, true, true),
        (Mac, mac_command, false, true),
        (Mac, mac_command, true, false),
        (Windows, mac_command, true, true),
        (Nix, mac_command, true, true),
    ] {
        let ctx = egui::Context::default();
        ctx.set_os(os);
        install_native_window_shortcuts(&ctx);
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused,
                events: vec![egui::Event::Key {
                    key: egui::Key::M,
                    physical_key: Some(egui::Key::M),
                    pressed,
                    repeat: false,
                    modifiers,
                }],
                ..Default::default()
            },
            |ui| {
                if focused && pressed {
                    assert!(ui.input(|input| input.key_pressed(egui::Key::M)));
                }
            },
        );
        assert!(
            !output.viewport_output[&egui::ViewportId::ROOT]
                .commands
                .contains(&egui::ViewportCommand::Minimized(true)),
            "unexpected minimize for {os:?}, {modifiers:?}, focused={focused}, pressed={pressed}"
        );
    }
}

#[test]
fn ui_async_disconnected_worker_reports_unknown_outcome() {
    let mut app = Desktop::ready_for_test();
    queue_running(&mut app, "Save settings", "mutation", true);
    app.receive();
    assert!(app.operations.is_empty());
    assert!(app.status.contains("outcome unknown"));
}

#[test]
fn overview_workload_drilldowns_resolve_to_existing_native_views() {
    let expected = [
        ("Active API requests", "Active requests"),
        ("Queued work", "Scheduler queue"),
        ("Running work", "Scheduler running"),
        ("Async jobs", "Async jobs"),
        ("Work orders", "Work orders"),
        ("Health and dependencies", "Runtime health"),
        ("Endpoint analytics", "Endpoint analytics"),
        ("Model and route utilization", "Model statistics"),
        ("Cache layers", "Cache layers"),
        ("Token efficiency", "Telemetry report"),
        ("Hardware and accelerators", "Hardware"),
        ("Preprocessing projects", "Projects"),
    ];
    assert_eq!(OVERVIEW_DRILLDOWNS, expected.as_slice());
    let mut app = Desktop::ready_for_test();
    for (_, target) in OVERVIEW_DRILLDOWNS {
        let (page, view) = view_destination(target).expect("drilldown target exists");
        assert_eq!(PAGES[page].1[view], *target);
        app.navigate(page, view);
        assert_eq!(app.current(), *target);
    }
}

#[test]
fn navigation_preserves_view_state_and_repository_scope() {
    let mut app = Desktop::ready_for_test();
    app.repo = "/repo".into();
    app.entity = "old".into();
    app.memory_record_id = "old-record".into();
    app.lease_owner = "old-owner".into();
    app.reason = "old continuation".into();
    app.event_cursor = 123;
    app.task_offset = 100;
    app.knowledge_init_operation_id = "init".into();
    app.knowledge_save_operation_id = "save".into();
    app.knowledge_review_operation_id = "review".into();
    app.knowledge_batch_operation_id = "batch".into();
    app.incident_message = "old incident".into();
    let scope_id = app.scope_id;
    let (memory_page, memory_view) = view_destination("Memory").unwrap();
    app.navigate(memory_page, memory_view);
    assert_eq!(app.current(), "Memory");
    assert_eq!(app.repo, "/repo");
    assert_eq!(app.scope_id, scope_id);
    assert!(app.entity.is_empty() && app.reason.is_empty());
    assert_eq!(app.memory_record_id, "old-record");
    assert_eq!(app.lease_owner, "old-owner");
    assert_eq!(app.knowledge_init_operation_id, "init");
    assert_eq!(app.knowledge_save_operation_id, "save");
    assert_eq!(app.knowledge_review_operation_id, "review");
    assert_eq!(app.knowledge_batch_operation_id, "batch");
    assert_eq!(app.incident_message, "old incident");
    assert_eq!((app.event_cursor, app.task_offset), (123, 100));
    app.pending = Some(Pending {
        label: "pending".into(),
        payload: json!({}),
    });
    let (projects_page, projects_view) = view_destination("Projects").unwrap();
    app.navigate(projects_page, projects_view);
    assert_eq!(app.current(), "Memory");
    assert!(app.pending.is_some());
}
#[test]
fn knowledge_operation_id_must_not_be_reused_by_another_mutation() {
    assert!(knowledge_operation_id_is_unique(
        " batch-1 ",
        &["init-1", "save-1", "review-1", "batch-1", "handoff-1"]
    ));
    assert!(!knowledge_operation_id_is_unique(
        "same",
        &["same", "save-1", "same", "batch-1", "handoff-1"]
    ));
    assert!(knowledge_operation_id_is_unique("", &["", "save-1"]));
}
#[test]
fn trace_links_use_only_explicit_valid_trace_ids() {
    assert_eq!(
        linked_trace(&json!({"trace_id":"trace_1-2","request_id":"different"})),
        Some("trace_1-2")
    );
    assert_eq!(linked_trace(&json!({"request_id":"req_1"})), None);
    for id in ["", "../config", "a/b", "a?b", "a b", "č"] {
        assert_eq!(linked_trace(&json!({"trace_id":id})), None);
    }
    assert_eq!(linked_trace(&json!({"trace_id":123})), None);
}
#[test]
fn vision_trace_link_requires_success_and_bounded_request_id() {
    assert_eq!(
        vision_request_id(&json!({"success":true,"request_id":"req_123"})),
        Some("req_123")
    );
    assert_eq!(
        vision_request_id(&json!({"success":false,"request_id":"req_123"})),
        None
    );
    assert_eq!(
        vision_request_id(&json!({"success":true,"request_id":"  "})),
        None
    );
    assert_eq!(
        vision_request_id(&json!({"success":true,"request_id":"x".repeat(129)})),
        None
    );
}
#[test]
fn operational_log_filter_is_case_insensitive_and_missing_is_unknown() {
    let response = json!({"lines": ["INFO ready", "ERROR timeout", "error retry"]});
    assert_eq!(
        filtered_log_lines(&response, " ERROR ").unwrap(),
        vec!["ERROR timeout", "error retry"]
    );
    assert_eq!(filtered_log_lines(&response, "").unwrap().len(), 3);
    assert!(filtered_log_lines(&json!({}), "").is_none());
    assert!(filtered_log_lines(&response, "absent").unwrap().is_empty());
}
#[test]
fn plan_draft_preserves_unedited_fields_and_binds_target_revision() {
    let response = json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_a",
        "title":"Plan","description":"Plan description","tasks":{"task_a":{"title":"Task",
        "description":"Complete task description","acceptance_criteria":["first","second"],
        "next_action":"test","blocker":null,"accountable_role":"developer"}}}});
    let mut draft = PlanDraft::from_response(&response, "plan_a", "task_a").unwrap();
    assert!(draft.matches("plan_a", "task_a", "rev1"));
    assert!(!draft.matches("plan_a", "task_b", "rev1"));
    assert!(!draft.matches("plan_a", "task_a", "rev2"));
    assert!(draft.patch().is_empty());
    draft.edited.insert("next_action".into(), json!("review"));
    assert_eq!(
        Value::Object(draft.patch()),
        json!({"next_action":"review"})
    );
    assert!(PlanDraft::from_response(&response, "other", "task_a").is_none());
    assert!(PlanDraft::from_response(&response, "plan_a", "missing").is_none());
}
#[test]
fn plan_draft_edits_spec_refs_for_plans_and_tasks() {
    let spec_refs = json!([{"path":"docs/spec.md","revision":{"kind":"working",
        "content_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}]);
    let response = json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_a",
        "title":"Plan","description":"Description","spec_refs":spec_refs,"tasks":{"task_a":{
        "title":"Task","description":"Task description","spec_refs":spec_refs}}}});
    for task_id in ["", "task_a"] {
        let mut draft = PlanDraft::from_response(&response, "plan_a", task_id).unwrap();
        let loaded: Value =
            serde_json::from_str(draft.edited["spec_refs_json"].as_str().unwrap()).unwrap();
        assert_eq!(loaded, spec_refs);
        draft.edited.insert("spec_refs_json".into(), json!("[]"));
        assert_eq!(draft.patch()["spec_refs_json"], json!("[]"));
    }
}
#[test]
fn plan_draft_preserves_multiline_criteria_without_lossy_editing() {
    let response = json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_a",
        "tasks":{"task_a":{"title":"Task","description":"Text","acceptance_criteria":["one\ntwo"]}}}});
    let draft = PlanDraft::from_response(&response, "plan_a", "task_a").unwrap();
    assert!(!draft.edited.contains_key("criteria"));
    assert!(draft.patch().is_empty());
}
#[test]
fn response_paths_are_stable() {
    let mut rows = Vec::new();
    flatten(&json!({"tasks":[{"id":"x"}]}), "", 0, &mut rows);
    assert_eq!(rows[0].path, "tasks[0].id");
    assert_eq!(rows[0].value, "x");
}

#[test]
fn navigation_restores_exact_task_form_with_its_selection() {
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Tasks").unwrap();
    app.navigate(page, view);
    app.entity = "task-original".into();
    app.goal = "Keep the original goal".into();
    app.criteria = "First criterion".into();
    app.description = "Draft description".into();
    app.task_contract_revision = "3".into();
    let (history_page, history_view) = view_destination("Run history").unwrap();
    app.navigate(history_page, history_view);
    app.entity = "another-task".into();
    app.goal = "Another goal".into();
    app.task_contract_revision = "9".into();
    app.navigate(page, view);
    assert_eq!(app.entity, "task-original");
    assert_eq!(app.goal, "Keep the original goal");
    assert_eq!(app.criteria, "First criterion");
    assert_eq!(app.description, "Draft description");
    assert_eq!(app.task_contract_revision, "3");
    app.reset_scope();
    assert!(app.goal.is_empty() && app.task_contract_revision.is_empty());
}

#[test]
fn operator_batch_preview_unwraps_only_a_successful_cli_envelope() {
    let receipt = json!({"preview":true,"preview_digest":"digest"});
    let success = json!({"success":true,"exit_code":0,"report":receipt});
    assert_eq!(
        knowledge_preview_values("Knowledge batch preview", &success),
        Some(("digest", None))
    );
    let failure = json!({"success":false,"exit_code":1,"report":receipt});
    assert!(knowledge_preview_values("Knowledge batch preview", &failure).is_none());
}

#[test]
fn selecting_another_plan_preserves_and_restores_dirty_revision_bound_draft() {
    let mut app = Desktop::ready_for_test();
    let value = json!({"success":true,"file_revision":"r1","plan":{"id":"plan_alpha", "title":"Original", "description":""}});
    app.plan_draft = PlanDraft::from_response(&value, "plan_alpha", "");
    app.plan_draft
        .as_mut()
        .unwrap()
        .edited
        .insert("title".into(), json!("Unsaved title"));
    assert!(app.select_plan_target("plan_beta", "", "r2"));
    assert!(app.plan_draft.is_none());
    assert_eq!(app.parked_plan_drafts.len(), 1);
    assert!(app.select_plan_target("plan_alpha", "", "r3"));
    let draft = app.plan_draft.as_ref().unwrap();
    assert_eq!(draft.edited["title"], "Unsaved title");
    assert_eq!(draft.revision, "r1");
    assert!(!draft.matches(&app.entity, &app.plan_task, &app.revision));
    app.reset_scope();
    assert!(app.plan_draft.is_none() && app.parked_plan_drafts.is_empty());
}

#[test]
fn plan_list_and_board_restore_their_own_selection_and_dirty_draft() {
    let mut app = Desktop::ready_for_test();
    let plans = view_destination("Plans").unwrap();
    let board = view_destination("Plan board").unwrap();
    app.navigate(plans.0, plans.1);
    app.entity = "plan_alpha".into();
    app.plan_task = "task_one".into();
    app.revision = "r1".into();
    app.plan_draft = PlanDraft::from_response(
        &json!({"success":true,"file_revision":"r1","plan":{
            "id":"plan_alpha","title":"Alpha","description":"","tasks":{
                "task_one":{"title":"One","description":""}
            }
        }}),
        "plan_alpha",
        "task_one",
    );
    app.plan_draft
        .as_mut()
        .unwrap()
        .edited
        .insert("title".into(), json!("Unsaved one"));
    app.navigate(board.0, board.1);
    assert!(app.plan_task.is_empty() && app.plan_draft.is_none());
    app.entity = "plan_beta".into();
    app.plan_task = "task_two".into();
    app.revision = "r2".into();
    app.navigate(plans.0, plans.1);
    let draft = app.plan_draft.as_ref().unwrap();
    assert_eq!(draft.edited["title"], "Unsaved one");
    assert!(draft.matches(&app.entity, &app.plan_task, &app.revision));
    assert_eq!(app.plan_task, "task_one");
    app.navigate(board.0, board.1);
    assert_eq!(app.entity, "plan_beta");
    assert_eq!(app.plan_task, "task_two");
    assert!(app.plan_draft.is_none());
}

#[test]
fn plan_detail_keeps_the_board_and_uses_the_observed_record_revision() {
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Plan board").unwrap();
    app.navigate(page, view);
    app.entity = "plan_alpha".into();
    app.plan_task = "task_one".into();
    let board = json!({"success":true,"columns":{}});
    app.snapshot = Some(board.clone());
    app.snapshot_view = "Plan board".into();
    queue_completion(
        &mut app,
        "Plan detail",
        Ok(
            json!({"success":true,"file_revision":"observed-r2", "plan":{
                "id":"plan_alpha", "title":"Plan", "description":"", "tasks":{"task_one":{"title":"The selected task", "description":"Task details"}}
            }}),
        ),
        false,
    );
    app.receive();
    assert_eq!(app.snapshot, Some(board));
    assert_eq!(app.snapshot_view, "Plan board");
    assert_eq!(app.revision, "observed-r2");
    assert_eq!(
        app.record_detail.as_ref().unwrap()["title"],
        "The selected task"
    );
    assert!(app
        .plan_draft
        .as_ref()
        .unwrap()
        .matches("plan_alpha", "task_one", "observed-r2"));
}
