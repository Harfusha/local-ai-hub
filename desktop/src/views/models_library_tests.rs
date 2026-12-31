use super::*;

fn app(view: &str, snapshot: Value) -> Desktop {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.install.root = "/nonexistent-model-ui-test-installation".into();
    (app.page, app.view) = view_destination(view).unwrap();
    app.snapshot_view = view.into();
    app.snapshot = Some(snapshot);
    app
}

fn context() -> egui::Context {
    let context = egui::Context::default();
    theme::install(&context);
    context.enable_accesskit();
    context
}

fn frame(
    app: &mut Desktop,
    ctx: &egui::Context,
    width: f32,
    events: Vec<egui::Event>,
) -> egui::FullOutput {
    render_frame(app, ctx, width, events, false)
}

fn render_frame(
    app: &mut Desktop,
    ctx: &egui::Context,
    width: f32,
    events: Vec<egui::Event>,
    full_window: bool,
) -> egui::FullOutput {
    crate::run_ui_frame(
        ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(width, if full_window { 720.0 } else { 1600.0 }),
            )),
            events,
            ..Default::default()
        },
        |ui| {
            if full_window {
                app.render_ui(ui);
            } else {
                app.models(ui, ctx);
            }
        },
    )
}

fn labels(output: &egui::FullOutput) -> Vec<&str> {
    output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect()
}

fn click(app: &mut Desktop, ctx: &egui::Context, label: &str) {
    click_in_window(app, ctx, label, false);
}

fn click_in_window(app: &mut Desktop, ctx: &egui::Context, label: &str, full_window: bool) {
    click_at_width(app, ctx, label, 800.0, full_window);
}

fn click_at_width(
    app: &mut Desktop,
    ctx: &egui::Context,
    label: &str,
    width: f32,
    full_window: bool,
) {
    let _ = render_frame(app, ctx, width, vec![], full_window);
    let output = render_frame(app, ctx, width, vec![], full_window);
    let bounds = output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .iter()
        .find(|(_, node)| {
            node.label().or_else(|| node.value()) == Some(label) && node.bounds().is_some()
        })
        .and_then(|(_, node)| node.bounds())
        .unwrap_or_else(|| panic!("Missing model action {label}"));
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = render_frame(
            app,
            ctx,
            width,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            full_window,
        );
    }
}

#[test]
fn native_model_workspace_keeps_details_and_management_actions_reachable() {
    for (view, data, action) in [
        (
            "Model inventory",
            json!({"object":"list", "data":[{"id":"exact-model:9b"}]}),
            "exact-model:9b",
        ),
        (
            "Resident inventory",
            json!({"loaded_models":["exact-model:9b"], "loaded_model_details":[]}),
            "exact-model:9b",
        ),
        (
            "Ollama management",
            json!({"success":true, "running_status_available":true,
            "models":[{"name":"exact-model:9b", "running":false}]}),
            "Review download",
        ),
    ] {
        let ctx = context();
        let mut app = app(view, data);
        let _ = render_frame(&mut app, &ctx, 800.0, vec![], true);
        let output = render_frame(&mut app, &ctx, 800.0, vec![], true);
        let bounds = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(action)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing {view}: {action}"));
        assert!(
            bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 675.0,
            "{view}: {action} must fit the real window: {bounds:?}"
        );
        if action == "exact-model:9b" {
            click_in_window(&mut app, &ctx, action, true);
            assert!(app.record_detail.is_some());
            let _ = render_frame(&mut app, &ctx, 800.0, vec![], true);
            let output = render_frame(&mut app, &ctx, 800.0, vec![], true);
            assert!(labels(&output).contains(&"exact-model:9b"));
            assert!(labels(&output).contains(&"Technical details"));
        }
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
    }
}

#[test]
fn model_title_return_focus_requires_the_same_scope_view_filter_and_page() {
    let tag = "long-exact-model:Q4_K_M";
    let pending = super::ModelLibraryFocusReturn {
        name: tag.into(),
        filter: "model".into(),
        page_names: vec!["long-exact-model:Q4_K_M".into(), "other:tag".into()],
    };
    let page = pending.page_names.clone();
    assert_eq!(super::model_library_return_focus_target(&pending, "model", &page), Some(tag.into()));
    assert_eq!(super::model_library_return_focus_target(&pending, "changed", &page), None);
    assert_eq!(super::model_library_return_focus_target(&pending, "model", &["other:tag".into()]), None);
    let ambiguous_page = vec![tag.into(), tag.into()];
    let mut ambiguous = pending.clone();
    ambiguous.page_names = ambiguous_page.clone();
    assert_eq!(
        super::model_library_return_focus_target(&ambiguous, "model", &ambiguous_page),
        None
    );
    assert_ne!(
        super::model_library_focus_return_id(1, "Model inventory", tag),
        super::model_library_focus_return_id(2, "Model inventory", tag)
    );
    assert_ne!(
        super::model_library_focus_return_id(1, "Model inventory", tag),
        super::model_library_focus_return_id(1, "Resident inventory", tag)
    );
}

#[test]
fn model_inventory_totals_count_valid_names_and_distinct_families() {
    let rows = json!([
        {"id":"family-a:latest"},
        {"id":"family-a:q4"},
        {"id":"family-b:latest"},
        {"id":" "},
        {"id":null},
        {"other":"missing-name"}
    ]);
    assert_eq!(
        super::model_inventory_totals(rows.as_array().unwrap(), "id", true),
        (2, 3)
    );
    assert_eq!(
        super::model_inventory_totals(rows.as_array().unwrap(), "id", false),
        (3, 3)
    );
}

#[test]
fn catalog_groups_preserve_exact_family_tag_and_duplicate_row_order() {
    let rows = json!([
        {"name":"z:latest", "row":0},
        {"name":"a:Q4_K_M", "row":1, "purpose":"Vision"},
        {"name":"a:latest", "row":2, "backend":"CPU"},
        {"name":"a:Q4_K_M", "row":3, "device":"vision"},
        {"name":"a:7b-q4", "row":4, "quantization":"Q4"},
        {"name":"Ár:fp16", "row":5, "parameter_size":"7B"},
        {"name":" ", "row":6, "purpose":"Vision"},
        {"name":null, "row":7, "purpose":"Vision"},
        {"row":8, "purpose":"Vision"}
    ]);
    let rows = rows.as_array().unwrap();
    let projection = |groups: Vec<(String, Vec<&Value>)>| {
        groups.into_iter().map(|(name, rows)| {
            (name, rows.iter().map(|row| row["row"].as_u64().unwrap()).collect::<Vec<_>>())
        }).collect::<Vec<_>>()
    };
    assert_eq!(
        projection(group_model_rows(rows, "name", true, "")),
        vec![("a".to_owned(), vec![1, 3, 2]), ("a:7b-q4".to_owned(), vec![4]),
             ("z".to_owned(), vec![0]), ("Ár".to_owned(), vec![5])],
    );
    assert_eq!(
        projection(group_model_rows(rows, "name", false, "")),
        vec![("a:7b-q4".to_owned(), vec![4]), ("a:Q4_K_M".to_owned(), vec![1, 3]),
             ("a:latest".to_owned(), vec![2]), ("z:latest".to_owned(), vec![0]),
             ("Ár:fp16".to_owned(), vec![5])],
    );
    assert_eq!(
        projection(group_model_rows(rows, "name", true, "vision")),
        vec![("a".to_owned(), vec![1, 3])],
    );
    assert_eq!(
        projection(group_model_rows(rows, "name", true, "cpu")),
        vec![("a".to_owned(), vec![2])],
    );
    assert_eq!(
        projection(group_model_rows(rows, "name", true, "7b")),
        vec![("a:7b-q4".to_owned(), vec![4]), ("Ár".to_owned(), vec![5])],
    );
    assert!(group_model_rows(rows, "name", true, "no match").is_empty());
}

#[test]
fn exact_model_tag_opens_details_and_return_focus_is_consumed_once() {
    let ctx = context();
    let tag = "selected-model:Q4_K_M";
    let mut app = app("Resident inventory", json!({"loaded_model_details":[{"name":tag}]}));
    let _ = render_frame(&mut app, &ctx, 800.0, vec![], true);
    let output = render_frame(&mut app, &ctx, 800.0, vec![], true);
    let update = output.platform_output.accesskit_update.as_ref().unwrap();
    assert!(update.nodes.iter().any(|(_, node)| {
        node.role() == egui::accesskit::Role::Button && node.label() == Some(tag)
    }));
    click_in_window(&mut app, &ctx, tag, true);
    assert_eq!(app.record_detail.as_ref().and_then(|record| record["name"].as_str()), Some(tag));
    let pointer_id = super::model_library_focus_pointer_id(app.scope_id, "Resident inventory");
    assert_eq!(ctx.data(|data| data.get_temp::<String>(pointer_id)), Some(tag.into()));

    app.record_detail = None;
    let _ = render_frame(&mut app, &ctx, 800.0, vec![], true);
    let returned = render_frame(&mut app, &ctx, 800.0, vec![], true);
    let returned_update = returned.platform_output.accesskit_update.as_ref().unwrap();
    assert!(returned_update.nodes.iter().any(|(_, node)| {
        node.role() == egui::accesskit::Role::Button && node.label() == Some(tag)
    }));
    assert_eq!(ctx.data(|data| data.get_temp::<String>(pointer_id)), None);
    assert_eq!(app.filter, "");
}

#[test]
fn offline_or_failed_residency_probe_is_not_an_empty_memory_inventory() {
    for snapshot in [
        json!({"success":false, "loaded_models":[]}),
        json!({"loaded_models":[], "loaded_model_details":[], "ollama_online":false}),
        json!({"loaded_models":[], "dependency_status":{"runtime.loaded_model_details":{"degraded":true}}}),
        json!({"loaded_model_details":[{"name":"retained:model"}], "dependency_status":{"runtime.online":{"degraded":true}}}),
    ] {
        assert_eq!(model_residency_state(&snapshot), "Unknown");
        let mut app = app("Resident inventory", snapshot);
        let output = frame(&mut app, &context(), 600.0, vec![]);
        assert!(labels(&output).contains(&"Model inventory unavailable"));
        assert!(!labels(&output).contains(&"No models in memory"));
    }
    assert_eq!(
        model_residency_state(&json!({"loaded_models":[]})),
        "None loaded"
    );
    assert_eq!(
        model_residency_state(&json!({"success":false, "loaded_models":["qwen:7b"],
            "dependency_status":{"runtime.loaded_model_details":{"degraded":false}, "scheduler":{"degraded":true}}})),
        "Loaded"
    );
    assert_eq!(
        model_residency_state(&json!({"loaded_models":[], "snapshot_stale":true})),
        "Stale"
    );
}

#[test]
fn same_name_resident_provider_rows_do_not_claim_identical_weights() {
    // The projected resident inventory can contain independent provider rows
    // with an identical reported tag and no disclosed digest.
    let snapshot = json!({
        "success": true,
        "loaded_models_available": true,
        "loaded_model_details": [
            {"name": "synthetic:tag", "backend": "ollama", "placement_observed": true,
                "size_bytes": 2048, "vram_bytes": 1024},
            {"name": "synthetic:tag", "backend": "llama.cpp-cuda", "placement_observed": false}
        ],
    });
    for (locale, truthful, false_claim) in [
        (crate::settings::Locale::English, "Weight set count unknown", "Same weights"),
        (crate::settings::Locale::Czech, "Počet sad vah není znám", "Stejné váhy"),
    ] {
        for width in [460.0, 1000.0] {
            let mut app = app("Resident inventory", snapshot.clone());
            app.locale = locale;
            let output = frame(&mut app, &context(), width, vec![]);
            let visible = labels(&output);
            assert!(visible.iter().any(|label| label.contains(truthful)),
                "Missing exact uncertainty label: {visible:?}");
            assert!(!visible.iter().any(|label| label.contains(false_claim)),
                "A same-name row is not a shared-weight proof: {visible:?}");
        }
    }
}

#[test]
fn authoritative_native_residency_does_not_depend_on_ollama_online() {
    let mut snapshot = json!({
        "success": true, "ollama_online": false, "online": false,
        "loaded_models_available": true,
        "loaded_model_details": [{"name": "basalt:35b", "backend": "basalt-cuda", "context_length": 32768}],
        "dependency_status": {"runtime.online": {"degraded": true}},
    });
    assert_eq!(model_residency_state(&snapshot), "Loaded");
    snapshot["loaded_models_available"] = json!(false);
    snapshot["loaded_model_inventory_partial"] = json!(true);
    assert_eq!(model_residency_state(&snapshot), "Partial");
    snapshot["dependency_status"]["runtime.loaded_model_details"] = json!({"degraded": true});
    assert_eq!(model_residency_state(&snapshot), "Unknown");
    snapshot["snapshot_stale"] = json!(true);
    assert_eq!(model_residency_state(&snapshot), "Stale");
}

#[test]
fn model_removal_requires_exact_fresh_successful_nonresident_inventory() {
    let ready = json!({"success":true, "running_status_available":true, "models":[
        {"name":"qwen:7b", "running":false},
        {"name":"qwen:7b-large", "running":true}
    ]});
    assert!(
        model_delete_blocker(crate::settings::Locale::English, Some(&ready), "qwen:7b").is_none()
    );
    assert!(
        model_delete_blocker(crate::settings::Locale::English, Some(&ready), "qwen")
            .unwrap()
            .contains("exact")
    );
    assert!(model_delete_blocker(
        crate::settings::Locale::English,
        Some(&ready),
        "qwen:7b-large"
    )
    .unwrap()
    .contains("in memory"));
    for field in ["success", "running_status_available"] {
        let mut invalid = ready.clone();
        invalid[field] = json!(false);
        assert!(
            model_delete_blocker(crate::settings::Locale::English, Some(&invalid), "qwen:7b")
                .is_some()
        );
    }
    for field in ["snapshot_stale", "snapshot_cached", "snapshot_warming", "outcome_unknown"] {
        let mut invalid = ready.clone();
        invalid[field] = json!(true);
        assert!(!ollama_inventory_is_current(&invalid));
        assert!(model_delete_blocker(crate::settings::Locale::English, Some(&invalid), "qwen:7b")
            .unwrap().contains("Refresh"));
        assert!(ollama_inventory_status_for(crate::settings::Locale::English, Some(&invalid))
            .contains("out of date"));
        invalid["models"] = json!([]);
        assert!(!ollama_inventory_is_current(&invalid));
        assert!(ollama_inventory_status_for(crate::settings::Locale::English, Some(&invalid))
            .contains("out of date"));
    }
    assert!(ollama_inventory_is_current(&ready));
    let mut invalid = ready.clone();
    invalid["models"][0]["running"] = Value::Null;
    assert!(
        model_delete_blocker(crate::settings::Locale::English, Some(&invalid), "qwen:7b").is_some()
    );
    invalid = ready.clone();
    invalid["models"]
        .as_array_mut()
        .unwrap()
        .push(ready["models"][0].clone());
    assert!(
        model_delete_blocker(crate::settings::Locale::English, Some(&invalid), "qwen:7b").is_some()
    );
}

#[test]
fn model_identifier_and_display_values_do_not_invent_valid_inputs_or_measurements() {
    for name in [
        "",
        "../model",
        "https://host/model",
        "model\n",
        "model:",
        "/model",
        "C:\\model",
    ] {
        assert!(
            !model_identifier_valid(name, 256),
            "Invalid identifier {name:?}"
        );
    }
    for name in ["qwen:7b", "namespace/model:tag", "model-name.Q4_K_M"] {
        assert!(model_identifier_valid(name, 256));
    }
    assert!(!model_identifier_valid(&"a".repeat(161), 160));
    assert_eq!(
        model_size_label(crate::settings::Locale::English, &json!(0)),
        "0 MiB"
    );
    assert_eq!(
        model_size_label(crate::settings::Locale::English, &json!(1073741824_u64)),
        "1.00 GiB"
    );
    assert_eq!(
        model_size_label(crate::settings::Locale::English, &json!(-1)),
        "Not reported"
    );
    assert_eq!(
        model_size_label(crate::settings::Locale::English, &Value::Null),
        "Not reported"
    );
    assert_eq!(model_memory_share(&json!({"gpu_fraction":0})), Some(0.0));
    assert_eq!(model_memory_share(&json!({"gpu_fraction":1.5})), None);
    assert_eq!(model_memory_share(&json!({})), None);
    let mut resident = json!({"backend":"ollama","size_bytes":1024,"vram_bytes":768});
    assert_eq!(model_memory_share(&resident), None);
    resident["placement_observed"] = json!(false);
    resident["gpu_fraction"] = json!(0.75);
    assert_eq!(model_memory_share(&resident), None);
}

#[test]
fn partial_resident_inventory_surfaces_confirmed_rows_without_claiming_an_empty_inventory() {
    let rows = json!([{
        "name":"confirmed:7b","backend":"ollama","vram_bytes":6442450944_u64,
        "size_bytes":8589934592_u64,"context_length":8192,"gpu_fraction":0.75
    }]);
    for (details, confirmed) in [(rows, true), (json!([]), false)] {
        let snapshot = json!({
            "success":true, "loaded_models_available":false, "loaded_model_inventory_partial":true,
            "loaded_model_details":details,
        });
        assert_eq!(model_residency_state(&snapshot), "Partial");
        let mut app = app("Resident inventory", snapshot);
        let output = frame(&mut app, &context(), 680.0, vec![]);
        let labels = labels(&output);
        assert!(labels
            .contains(&"Some runtimes could not be checked. Showing confirmed loaded models."));
        assert!(!labels.contains(&"No models in memory"));
        assert_eq!(labels.contains(&"confirmed:7b"), confirmed);
        assert_eq!(
            labels
                .iter()
                .any(|label| label.to_ascii_lowercase().contains("ollama")),
            confirmed
        );
        assert_eq!(labels.contains(&"Benchmark… · confirmed:7b"), confirmed);
        if confirmed {
            let ctx = context();
            let mut render_compact = || {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 600.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            render_compact();
            let compact = render_compact();
            for label in ["Benchmark…", "confirmed:7b"] {
                assert!(
                    compact.shapes.iter().any(|entry| {
                        let egui::Shape::Text(text) = &entry.shape else {
                            return false;
                        };
                        text.galley.text() == label
                            && entry
                                .clip_rect
                                .contains_rect(text.galley.rect.translate(text.pos.to_vec2()))
                    }),
                    "Action must be visible before scrolling: {label}"
                );
            }
        }
    }
}

#[test]
fn named_resident_models_remain_visible_without_fabricated_memory() {
    let mut app = app(
        "Resident inventory",
        json!({"loaded_models":["qwen:7b"], "loaded_model_details":[]}),
    );
    let ctx = context();
    let output = frame(&mut app, &ctx, 600.0, vec![]);
    let before_details = labels(&output);
    assert!(before_details.contains(&"qwen:7b"));
    assert!(before_details.contains(&"In memory"));
    assert!(!before_details.contains(&"More details"));
    click_at_width(&mut app, &ctx, "qwen:7b", 600.0, true);
    let output = render_frame(&mut app, &ctx, 600.0, vec![], true);
    let labels = labels(&output);
    for label in ["Memory", "GPU memory", "Context", "Not reported"] {
        assert!(labels.contains(&label));
    }
    assert!(!labels.iter().any(|label| label.contains("0 MiB")));
    assert!(app.operations.is_empty());
}

#[test]
fn library_activity_matches_the_exact_tag_and_accepts_attempts_without_events() {
    let rows = json!([
        {"model":"A:tag","calls":0,"inference_attempts":1,"inference_attempts_status":"observed",
            "last_attempt_at":1800000000.0,"last_attempt_success":false},
        {"model":"A:other-tag","calls":5,"last_used_at":1900000000.0},
        {"model":"D:configured","calls":0,"inference_attempts":0,"inference_attempts_status":"unavailable"}
    ]);
    let rows = rows.as_array().unwrap();
    let exact = super::super::exact_model_activity(rows, "A:tag", Some(0)).unwrap();
    assert_eq!(super::super::attempt_count(exact), Some(1));
    assert_eq!(super::super::exact_model_activity(rows, "A", Some(0)), None);
    assert_eq!(super::super::exact_model_activity(rows, "D:configured", Some(0)), None);
}

#[test]
fn model_library_actions_fit_compact_and_wide_layouts() {
    for width in [420.0, 920.0] {
        let ctx = context();
        let mut app = app(
            "Resident inventory",
            json!({"loaded_model_details":[{
                "name":"namespace/model-with-a-long-name-and-explicit-quantization:Q4_K_M",
                "size_bytes":8589934592_u64, "vram_bytes":6442450944_u64,
                "context_length":32768, "gpu_fraction":0.75,
                "parameter_size":"9B", "quantization":"Q4_K_M"
            }]}),
        );
        let _ = frame(&mut app, &ctx, width, vec![]);
        let mut output = frame(&mut app, &ctx, width, vec![]);
        for label in ["Installed models", "Model management"] {
            let node = output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing visible model action {label} at {width}px"));
            let bounds = node.1.bounds().unwrap();
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                "{label} overflows at {width}: {bounds:?}"
            );
        }
        assert!(!labels(&output).contains(&"More model views"));
        click_at_width(
            &mut app,
            &ctx,
            "namespace/model-with-a-long-name-and-explicit-quantization:Q4_K_M",
            width,
            true,
        );
        output = render_frame(&mut app, &ctx, width, vec![], true);
        assert!(labels(&output).contains(&"Copy name"));
        assert!(labels(&output).contains(&"Q4_K_M"));
        assert!(labels(&output).contains(&"8.00 GiB"));
        assert!(labels(&output).contains(&"6.00 GiB"));
        assert!(labels(&output).contains(&"32768 tokens"));
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
    }
}

#[test]
fn model_management_is_visible_and_opens_ollama_management() {
    for width in [390.0, 1200.0] {
        let ctx = context();
        let mut app = app(
            "Model inventory",
            json!({"object":"list", "data":[{"id":"exact-model:9b"}]}),
        );
        let output = frame(&mut app, &ctx, width, vec![]);
        assert!(labels(&output).contains(&"Model management"));
        assert!(app.operations.is_empty());

        click_at_width(&mut app, &ctx, "Model management", width, false);
        assert_eq!(app.current(), "Ollama management");
        assert!(app
            .operations
            .iter()
            .all(|operation| !operation.mutating));
    }
}

#[test]
fn model_inventory_distinguishes_reported_installation_from_residency() {
    for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
        let expected = match locale {
            crate::settings::Locale::English => ["Installed", "Not installed", "Installation unverified"],
            crate::settings::Locale::Czech => ["Nainstalováno", "Nenainstalováno", "Instalace neověřena"],
        };
        for width in [390.0, 1200.0] {
            let mut app = app("Model inventory", json!({"object":"list", "data":[
                {"id":"exact/installed:1b","installed":true,"size_bytes":1048576_u64},
                {"id":"exact/missing:2b","installed":false},
                {"id":"external/unknown:3b","installed":null,"backend":"llama.cpp"},
                {"id":"legacy/unknown:4b"},
            ]}));
            app.locale = locale;
            let output = frame(&mut app, &context(), width, vec![]);
            let rendered = labels(&output);
            for label in expected {
                assert!(rendered.contains(&label), "Missing {label}: {rendered:?}");
            }
            assert_eq!(rendered.iter().filter(|label| **label == expected[2]).count(), 2);
            assert!(!rendered.contains(&translations::text(locale, "In memory")));
            assert!(app.operations.is_empty());
        }
    }
}

#[test]
fn installed_model_facts_remain_visible_with_four_or_more_results() {
    let names = ["qwen:7b", "llama:8b", "mistral:7b", "phi:3b"];
    for locale in [
        crate::settings::Locale::English,
        crate::settings::Locale::Czech,
    ] {
        for width in [390.0, 1200.0] {
            let rows = names
                .iter()
                .map(|name| {
                    json!({
                        "id": name,
                        "backend": "Ollama",
                        "size_bytes": 8589934592_u64,
                        "context_length": 8192
                    })
                })
                .collect::<Vec<_>>();
            let mut app = app("Model inventory", json!({"object":"list", "data":rows}));
            app.locale = locale;
            let output = frame(&mut app, &context(), width, vec![]);
            let rendered = labels(&output);
            for name in names {
                assert!(rendered.iter().any(|label| label.contains(name)));
            }

            let (on_disk, size, context, tokens, runtime, backend, old_memory) = match locale {
                crate::settings::Locale::English => (
                    "On disk", "8.00 GiB", "Context", "8192 tokens", "Runtime", "Ollama", "Memory",
                ),
                crate::settings::Locale::Czech => (
                    "Na disku", "8.00 GiB", "Kontext", "8192 tokenů", "Běhové prostředí", "Ollama", "Paměť",
                ),
            };
            for required in [on_disk, size, context, tokens, runtime, backend] {
                let count = rendered.iter().filter(|label| **label == required).count();
                assert!(
                    count >= names.len(),
                    "Expected one {required} fact per installed model at {width}px in {locale:?}, got {count}: {rendered:?}"
                );
            }
            assert!(
                !rendered.contains(&old_memory),
                "Installed model size was labeled as memory at {width}px in {locale:?}: {rendered:?}"
            );
        }
    }
}

#[test]
fn ollama_inventory_shows_multiple_compact_keyboard_actions_in_english_and_czech() {
    for locale in [
        crate::settings::Locale::English,
        crate::settings::Locale::Czech,
    ] {
        let names = [
            "qwen2.5-coder:14b",
            "llama-3.1:8b",
            "smoke/alpha:latest",
        ];
        let mut app = app(
            "Ollama management",
            json!({"success":true,"running_status_available":true,"models":[
                {"name":names[0],"running":false,"size_gb":8.2},
                {"name":names[1],"running":true,"size_gb":4.6,"vram_mb":4096},
                {"name":names[2],"running":false,"size_gb":1.8}
            ]}),
        );
        app.locale = locale;
        let ctx = context();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        for name in names {
            let row = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label() == Some(name)
                        && node.role() != egui::accesskit::Role::Label
                })
                .unwrap_or_else(|| panic!("Missing Ollama model row {name} in {locale:?}"));
            let bounds = row.1.bounds().unwrap();
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= 1000.0 && bounds.y1 <= 716.0,
                "Ollama row {name} is not fully visible at {locale:?}: {bounds:?}"
            );
        }
        let selectable = update
            .nodes
            .iter()
            .filter(|(_, node)| {
                names.contains(&node.label().unwrap_or_default())
                    && node.role() != egui::accesskit::Role::Label
            })
            .collect::<Vec<_>>();
        assert!(
            selectable.len() >= names.len(),
            "Expected keyboard-reachable model-name selectors in {locale:?}, got {}",
            selectable.len()
        );
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
    }
}

#[test]
fn model_library_columns_and_primary_action_reflow_for_compact_windows() {
    let name = "namespace/model-with-a-long-name-and-explicit-quantization:Q4_K_M";
    for width in [390.0, 1200.0] {
        let ctx = context();
        let mut app = app(
            "Resident inventory",
            json!({"loaded_models":[name], "loaded_model_details":[{
                "name":name, "backend":"Ollama",
                "size_bytes":8589934592_u64, "vram_bytes":6442450944_u64,
                "context_length":32768, "gpu_fraction":0.75,
                "parameter_size":"9B", "quantization":"Q4_K_M"
            }]}),
        );
        let output = render_frame(&mut app, &ctx, width, vec![], true);
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        let labels = labels(&output);
        for required in [
            "In memory",
            "Resident size 8.00 GiB",
            "GPU memory 6.00 GiB",
            "Context 32768 tokens",
            "Benchmark… · namespace/model-with-a-long-name-and-explicit-quantization:Q4_K_M",
        ] {
            let node = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .is_some_and(|label| label.contains(required))
                })
                .unwrap_or_else(|| panic!("Missing {required} at {width}px"));
            let bounds = node.1.bounds().unwrap();
            assert!(
                bounds.x0 >= 0.0
                    && bounds.x1 <= f64::from(width)
                    && bounds.y0 >= 0.0
                    && bounds.y1 <= 720.0,
                "{required} is outside the viewport at {width}px: {bounds:?}"
            );
        }
        let runtime = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.label()
                    .or_else(|| node.value())
                    .is_some_and(|label| label.to_ascii_lowercase().contains("runtime ollama"))
            })
            .unwrap_or_else(|| panic!("Missing reported runtime at {width}px"));
        let bounds = runtime.1.bounds().unwrap();
        assert!(
            bounds.x0 >= 0.0
                && bounds.x1 <= f64::from(width)
                && bounds.y0 >= 0.0
                && bounds.y1 <= 720.0,
            "Reported runtime is outside the viewport at {width}px: {bounds:?}"
        );
        let model = update
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some(name) || node.value() == Some(name))
            .unwrap_or_else(|| panic!("Missing full model name at {width}px"));
        let model_bounds = model.1.bounds().unwrap();
        assert!(
            model_bounds.x0 >= 0.0 && model_bounds.x1 <= f64::from(width),
            "Model name overflows at {width}px: {model_bounds:?}"
        );
        if width < 500.0 {
            assert!(!labels.contains(&"More model views"));
            assert!(
                model_bounds.y1 - model_bounds.y0 >= 28.0,
                "Long model name did not wrap at compact width: {model_bounds:?}"
            );
        }
        let action = update
            .nodes
            .iter()
            .find(|(_, node)| node.role() == egui::accesskit::Role::Button && node.label() == Some(name))
            .unwrap_or_else(|| panic!("Missing accessible model title button at {width}px"));
        let action_bounds = action.1.bounds().unwrap();
        assert!(
            action_bounds.x0 >= 0.0
                && action_bounds.x1 <= f64::from(width)
                && action_bounds.y0 >= 0.0
                && action_bounds.y1 <= 720.0,
            "Primary row action is not visible at {width}px: {action_bounds:?}"
        );
        for capacity in ["8.00 GiB", "6.00 GiB"] {
            let node = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .is_some_and(|label| label.contains(capacity))
                })
                .unwrap_or_else(|| panic!("Missing {capacity} at {width}px"));
            let bounds = node.1.bounds().unwrap();
            assert!(
                bounds.y0 >= 0.0 && bounds.y1 <= 720.0,
                "{capacity} is outside the viewport at {width}px: {bounds:?}"
            );
        }
        assert!(app.operations.is_empty());
    }
}

#[test]
fn wide_model_inventory_keeps_nine_complete_rows_visible() {
    let rows = [
        "smoke/alpha:latest",
        "smoke/beta:latest",
        "smoke/gamma:latest",
        "smoke/delta:latest",
        "smoke/epsilon:latest",
        "smoke/zeta:latest",
        "smoke/eta:latest",
        "smoke/theta:latest",
        "smoke/iota:latest",
        "smoke/kappa:latest",
        "smoke/long-shared-model-name-for-layout-review:revision-q4_K_M",
        "smoke/long-shared-model-name-for-layout-review:revision-q8_0",
        "smoke/long-shared-model-name-for-layout-review:revision-q6_K",
    ]
    .into_iter()
    .map(|name| json!({"id":name,"installed":true}))
    .collect::<Vec<_>>();
    let mut app = app("Model inventory", json!({"object":"list", "data":rows}));
    let ctx = context();
    let mut render = || {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
    };
    render();
    let output = render();
    let update = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap();
    let visible = [
        "smoke/alpha:latest",
        "smoke/beta:latest",
        "smoke/gamma:latest",
        "smoke/delta:latest",
        "smoke/epsilon:latest",
        "smoke/zeta:latest",
        "smoke/eta:latest",
        "smoke/theta:latest",
        "smoke/iota:latest",
        "smoke/kappa:latest",
        "smoke/long-shared-model-name-for-layout-review:revision-q4_K_M",
        "smoke/long-shared-model-name-for-layout-review:revision-q8_0",
        "smoke/long-shared-model-name-for-layout-review:revision-q6_K",
    ]
    .into_iter()
    .filter_map(|name| {
        let tag = update.nodes.iter().find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button && node.label() == Some(name)
        })?;
        let tag_bounds = tag.1.bounds()?;
        let benchmark_label = format!("Benchmark… · {name}");
        let benchmark = update.nodes.iter().find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some(benchmark_label.as_str())
        })?;
        let benchmark_bounds = benchmark.1.bounds()?;
        let in_viewport = |bounds: egui::accesskit::Rect| {
            bounds.x0 >= 0.0
                && bounds.x1 <= 1200.0
                && bounds.y0 >= 0.0
                && bounds.y1 <= 716.0
        };
        (in_viewport(tag_bounds) && in_viewport(benchmark_bounds)).then(|| {
            (name, tag_bounds, benchmark_bounds)
        })
    })
    .collect::<Vec<_>>();
    let action_bounds = update
        .nodes
        .iter()
        .filter_map(|(_, node)| {
            let label = node.label()?;
            (node.role() == egui::accesskit::Role::Button
                && (label.starts_with("smoke/") || label.starts_with("Benchmark… · smoke/")))
                .then(|| (label.to_owned(), node.bounds()))
        })
        .collect::<Vec<_>>();
    assert!(
        visible.len() >= 9,
        "Expected nine complete model tags and benchmark actions within 1200×760 shell bounds (footer at y=716); complete rows: {visible:?}; accessible actions and bounds: {action_bounds:?}"
    );
}

#[test]
fn selecting_installed_model_only_prepares_exact_review() {
    let ctx = context();
    let mut app = app(
        "Ollama management",
        json!({"success":true, "running_status_available":true,
        "models":[{"name":"namespace/model:7b", "running":false, "size_gb":4.2}]}),
    );
    click(&mut app, &ctx, "namespace/model:7b");
    assert_eq!(app.entity, "namespace/model:7b");
    assert!(app.pending.is_none());
    assert!(app.operations.is_empty());
    click(&mut app, &ctx, "Remove model…");
    let pending = app.pending.as_ref().unwrap();
    assert_eq!(pending.payload["op"], "model_manage");
    assert_eq!(pending.payload["args"]["action"], "delete");
    assert_eq!(pending.payload["args"]["model"], "namespace/model:7b");
    assert!(app.operations.is_empty(), "Removal must await confirmation");
}

#[test]
fn running_model_displays_reason_and_cannot_stage_removal() {
    let ctx = context();
    let mut app = app(
        "Ollama management",
        json!({"success":true, "running_status_available":true,
        "models":[{"name":"qwen:7b", "running":true}]}),
    );
    app.entity = "qwen:7b".into();
    let output = frame(&mut app, &ctx, 600.0, vec![]);
    let remove = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .find(|(_, node)| node.label() == Some("Remove model…"))
        .unwrap();
    assert!(remove.1.is_disabled());
    assert!(labels(&output)
        .iter()
        .any(|label| label.contains("This model is in memory")));
    click(&mut app, &ctx, "Remove model…");
    assert!(app.pending.is_none());
    assert!(app.operations.is_empty());
}

#[test]
fn benchmark_context_presets_change_only_the_draft_in_both_languages() {
    for (locale, width) in [
        (crate::settings::Locale::English, 390.0),
        (crate::settings::Locale::Czech, 1100.0),
    ] {
        let ctx = context();
        let mut app = app("Benchmark", json!({"available": false}));
        app.locale = locale;
        app.benchmark_operation = "Hardware benchmark".into();
        app.benchmark_model = "exact-model:9b".into();
        app.benchmark_prompt = "Keep this draft".into();
        click_at_width(&mut app, &ctx, "16k", width, false);
        assert_eq!(app.benchmark_context_tokens, 16384);
        assert_eq!(app.benchmark_model, "exact-model:9b");
        assert_eq!(app.benchmark_prompt, "Keep this draft");
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
    }
}

#[test]
fn selected_model_benchmark_preserves_prompt_and_never_starts_inference() {
    let ctx = context();
    let mut app = app(
        "Model inventory",
        json!({"object":"list", "data":[{"id":"exact-model:9b"}]}),
    );
    app.benchmark_prompt = "Keep my existing benchmark prompt".into();
    click(&mut app, &ctx, "Benchmark… · exact-model:9b");
    assert_eq!(app.current(), "Benchmark");
    assert_eq!(app.benchmark_model, "exact-model:9b");
    assert_eq!(app.benchmark_prompt, "Keep my existing benchmark prompt");
    assert_eq!(app.benchmark_operation, "Hardware benchmark");
    let pointer_id = super::model_library_focus_pointer_id(app.scope_id, "Model inventory");
    assert_eq!(
        ctx.data(|data| data.get_temp::<String>(pointer_id)),
        Some("exact-model:9b".into())
    );
    let return_id = super::model_library_focus_return_id(
        app.scope_id,
        "Model inventory",
        "exact-model:9b",
    );
    let pending_return = ctx
        .data(|data| data.get_temp::<super::ModelLibraryFocusReturn>(return_id))
        .unwrap();
    assert_eq!(pending_return.filter, "");
    assert_eq!(pending_return.page_names, vec!["exact-model:9b".to_owned()]);
    assert_eq!(
        super::model_library_return_focus_target(
            &pending_return,
            &app.filter,
            &["exact-model:9b".into()]
        ),
        Some("exact-model:9b".into())
    );
    assert!(app.pending.is_none());
    assert!(app.operations.iter().all(|operation| !operation.mutating));

    let (page, view) = view_destination("Model inventory").unwrap();
    assert!(app.navigate(page, view));
    app.snapshot_view = "Model inventory".into();
    app.snapshot = Some(json!({"object":"list", "data":[{"id":"exact-model:9b"}]}));
    let returned = render_frame(&mut app, &ctx, 800.0, vec![], true);
    assert!(labels(&returned).contains(&"Benchmark… · exact-model:9b"));
    assert_eq!(ctx.data(|data| data.get_temp::<String>(pointer_id)), None);
}

#[test]
fn loaded_model_detail_shows_identity_before_metrics_and_opens_exact_benchmark() {
    let ctx = context();
    let mut app = app(
        "Resident inventory",
        json!({"loaded_model_details":[{
            "name":"selected-model:8b","backend":"ollama","context_length":8192,
            "size_bytes":8589934592_u64,"vram_bytes":6442450944_u64
        }]}),
    );
    click_in_window(&mut app, &ctx, "selected-model:8b", true);
    assert!(app.record_detail.is_some());
    render_frame(&mut app, &ctx, 800.0, vec![], true);
    let output = render_frame(&mut app, &ctx, 800.0, vec![], true);
    let top = |label: &str| {
        output
            .shapes
            .iter()
            .find_map(|entry| {
                let egui::Shape::Text(text) = &entry.shape else {
                    return None;
                };
                let bounds = text.galley.rect.translate(text.pos.to_vec2());
                (text.galley.text() == label && entry.clip_rect.contains_rect(bounds))
                    .then_some(bounds.min.y)
            })
            .unwrap_or_else(|| panic!("Missing {label}"))
    };
    assert!(top("selected-model:8b") < top("Benchmark…"));
    assert!(top("selected-model:8b") < top("GPU memory"));
    assert!(!labels(&output).contains(&"Record detail"));

    click_in_window(&mut app, &ctx, "Benchmark…", true);
    assert_eq!(app.current(), "Benchmark");
    assert_eq!(app.benchmark_model, "selected-model:8b");
    assert!(app.record_detail.is_none());
    assert!(app.pending.is_none());
    assert!(app.operations.iter().all(|operation| !operation.mutating));
}

#[test]
fn loaded_model_reports_missing_gpu_memory_without_fabricating_a_value() {
    let ctx = context();
    let mut app = app(
        "Resident inventory",
        json!({"loaded_model_details":[{
            "name":"selected-model:8b","backend":"ollama","context_length":8192,
            "size_bytes":8589934592_u64
        }]}),
    );
    let output = render_frame(&mut app, &ctx, 800.0, vec![], true);
    assert!(labels(&output).contains(&"GPU memory Not reported"));
    assert!(!labels(&output).iter().any(|label| label.starts_with("GPU memory 0")));
}

#[test]
fn model_library_search_and_paging_keep_every_loaded_name_reachable() {
    let ctx = context();
    let rows: Vec<_> = (0..121)
        .map(|index| {
            let mut row = json!({"id":format!("model-{index:03}:tag")});
            if index == 120 {
                row["purpose"] = json!("Translate documents");
                row["device"] = json!("Intel NPU");
            }
            row
        })
        .collect();
    let mut app = app("Model inventory", json!({"object":"list", "data":rows}));
    let output = frame(&mut app, &ctx, 800.0, vec![]);
    assert!(labels(&output).contains(&"model-000:tag"));
    assert!(!labels(&output).contains(&"model-050:tag"));
    click(&mut app, &ctx, "Next models");
    let output = frame(&mut app, &ctx, 800.0, vec![]);
    assert!(!labels(&output).contains(&"model-000:tag"));
    assert!(labels(&output).contains(&"model-050:tag"));
    app.filter = "model-120".into();
    let output = frame(&mut app, &ctx, 800.0, vec![]);
    assert!(labels(&output).contains(&"model-120:tag"));
    assert!(!labels(&output).contains(&"model-050:tag"));
    assert!(!labels(&output).contains(&"Next models"));
    app.filter = "intel npu".into();
    click_in_window(&mut app, &ctx, "model-120:tag", true);
    for width in [390.0, 800.0] {
        let output = render_frame(&mut app, &ctx, width, vec![], true);
        let text = labels(&output);
        assert!(text.contains(&"model-120:tag"));
        assert!(text.contains(&"Intel NPU"));
        assert!(text.contains(&"Translate documents"));
        assert!(!text.contains(&"model-000:tag"));
    }
    assert!(app.operations.is_empty());
}

#[test]
fn model_library_search_and_page_label_update_on_the_input_frame() {
    use crate::settings::Locale;
    for locale in [Locale::English, Locale::Czech] {
        for group_variants in [false, true] {
            let ctx = context();
            let rows: Vec<_> = (0..121)
                .map(|index| json!({"id":format!("model-{index:03}:latest")}))
                .collect();
            let mut query = "model-120".to_owned();
            let render = |filter: &mut String, events| {
                let mut names = Vec::new();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(1200.0, 700.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        names = model_list_page(
                            ui, locale, filter,
                            ModelListPage {
                                scope_id: 1, view: "Model inventory", rows: &rows,
                                name_key: "id", group_variants,
                            },
                        ).into_iter().flat_map(|(_, rows)| rows.into_iter()
                            .filter_map(|row| row["id"].as_str().map(str::to_owned)))
                            .collect();
                    },
                );
                (output, names)
            };
            let bounds_for = |output: &egui::FullOutput, role, label: Option<&str>| {
                let tree = output.platform_output.accesskit_update.as_ref().unwrap();
                let bounds = tree.nodes.iter().find(|(_, node)| {
                    node.role() == role && label.is_none_or(|label|
                        node.label().or_else(|| node.value()) == Some(label))
                }).and_then(|(_, node)| node.bounds()).expect("accessible model list control");
                egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32,
                    ((bounds.y0 + bounds.y1) / 2.0) as f32)
            };
            let pointer = |pos, pressed| vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ];
            let _ = render(&mut query, vec![]);
            let (initial, names) = render(&mut query, vec![]);
            assert_eq!(names, vec!["model-120:latest"]);
            let clear = bounds_for(&initial, egui::Role::Button,
                Some(translations::text(locale, "Clear search")));
            let _ = render(&mut query, pointer(clear, true));
            let (cleared, names) = render(&mut query, pointer(clear, false));
            assert!(query.is_empty());
            assert_eq!(names.len(), 50);
            assert_eq!(names[0], "model-000:latest");
            assert!(labels(&cleared).iter().any(|label| *label ==
                format!("{} 1 / 3", translations::text(locale, "Page"))));

            let next = bounds_for(&cleared, egui::Role::Button,
                Some(translations::text(locale, "Next models")));
            let _ = render(&mut query, pointer(next, true));
            let (advanced, names) = render(&mut query, pointer(next, false));
            assert_eq!(names[0], "model-050:latest");
            assert!(labels(&advanced).iter().any(|label| *label ==
                format!("{} 2 / 3", translations::text(locale, "Page"))));

            let input = bounds_for(&advanced, egui::Role::TextInput, None);
            let _ = render(&mut query, pointer(input, true));
            let _ = render(&mut query, pointer(input, false));
            let (edited, names) = render(&mut query, vec![egui::Event::Text("model-120".into())]);
            assert_eq!(query, "model-120");
            assert_eq!(names, vec!["model-120:latest"]);
            assert!(!labels(&edited).contains(&translations::text(locale, "Next models")));
        }
    }
}

#[test]
fn model_view_never_consumes_an_unrelated_response_as_inventory() {
    let mut app = app(
        "Model inventory",
        json!({"data":[{"id":"wrong-response:7b"}]}),
    );
    app.snapshot_view = "Requests".into();
    let output = frame(&mut app, &context(), 600.0, vec![]);
    assert!(labels(&output).contains(&"Load your model library"));
    assert!(!labels(&output).contains(&"wrong-response:7b"));
}

#[test]
fn loaded_model_size_is_labeled_as_resident_memory() {
    let snapshot = json!({
        "loaded_models": ["qwen2.5-coder:3b"],
        "loaded_model_details": [{
            "name": "qwen2.5-coder:3b",
            "size_bytes": 3_690_000_000_u64,
            "vram_bytes": 3_690_000_000_u64,
            "context_length": 32768,
            "backend": "ollama"
        }]
    });
    let mut app = app("Resident inventory", snapshot);

    for (locale, expected) in [
        (crate::settings::Locale::English, "Resident size"),
        (crate::settings::Locale::Czech, "Velikost v paměti"),
    ] {
        app.locale = locale;
        let output = frame(&mut app, &context(), 980.0, vec![]);
        let rendered = labels(&output);
        assert!(rendered.iter().any(|label| label.contains(expected)), "{rendered:?}");
        assert!(!rendered.iter().any(|label| label.contains("On disk")), "{rendered:?}");
    }
}
