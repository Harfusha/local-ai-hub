use super::*;

fn app(view: &str, snapshot: Value) -> Desktop {
    let mut app = Desktop::new();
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
            "Details",
        ),
        (
            "Resident inventory",
            json!({"loaded_models":["exact-model:9b"], "loaded_model_details":[]}),
            "Details",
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
            .find(|(_, node)| node.label() == Some(action))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing {view}: {action}"));
        assert!(
            bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 675.0,
            "{view}: {action} must fit the real window: {bounds:?}"
        );
        if action == "Details" {
            click_in_window(&mut app, &ctx, "Details", true);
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
    let mut invalid = ready.clone();
    invalid["snapshot_stale"] = json!(true);
    assert!(
        model_delete_blocker(crate::settings::Locale::English, Some(&invalid), "qwen:7b").is_some()
    );
    invalid = ready.clone();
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
        assert_eq!(labels.contains(&"ollama"), confirmed);
        assert_eq!(labels.contains(&"Benchmark…"), confirmed);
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
            for label in ["Benchmark…", "Details"] {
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
    assert!(before_details.contains(&"More details"));
    click(&mut app, &ctx, "More details");
    let output = frame(&mut app, &ctx, 600.0, vec![]);
    let labels = labels(&output);
    for label in ["Memory", "GPU memory", "Context", "Not reported"] {
        assert!(labels.contains(&label));
    }
    assert!(!labels.iter().any(|label| label.contains("0 MiB")));
    assert!(app.operations.is_empty());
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
        if width < 900.0 {
            assert!(labels(&output).contains(&"More model actions"));
            click_at_width(&mut app, &ctx, "More model actions", width, false);
            output = frame(&mut app, &ctx, width, vec![]);
        }
        for label in [
            "Download or remove models",
            "Copy name",
            "Benchmark…",
            "Details",
        ] {
            let node = output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing {label}"));
            let bounds = node.1.bounds().unwrap();
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                "{label} overflows at {width}: {bounds:?}"
            );
        }
        if width < 900.0 {
            click_at_width(&mut app, &ctx, "More model actions", width, false);
        }
        click_at_width(&mut app, &ctx, "More details", width, false);
        output = frame(&mut app, &ctx, width, vec![]);
        assert!(labels(&output).contains(&"8.00 GiB"));
        assert!(labels(&output).contains(&"6.00 GiB"));
        assert!(labels(&output).contains(&"32768 tokens"));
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
        for column in ["Model", "State", "Source", "Utilization", "Action"] {
            assert!(labels.contains(&column), "Missing {column} at {width}px");
        }
        assert!(labels.contains(&"Ollama"));
        for required in [
            "Model",
            "State",
            "Source",
            "Utilization",
            "Action",
            "Ollama",
        ] {
            let node = update
                .nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(required))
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
            assert!(labels.contains(&"More model actions"));
            assert!(
                model_bounds.y1 - model_bounds.y0 >= 28.0,
                "Long model name did not wrap at compact width: {model_bounds:?}"
            );
        }
        let action = update
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Details"))
            .unwrap_or_else(|| panic!("Missing row action at {width}px"));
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
fn selecting_installed_model_only_prepares_exact_review() {
    let ctx = context();
    let mut app = app(
        "Ollama management",
        json!({"success":true, "running_status_available":true,
        "models":[{"name":"namespace/model:7b", "running":false, "size_gb":4.2}]}),
    );
    click(&mut app, &ctx, "Select model");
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
fn selected_model_benchmark_preserves_prompt_and_never_starts_inference() {
    let ctx = context();
    let mut app = app(
        "Model inventory",
        json!({"object":"list", "data":[{"id":"exact-model:9b"}]}),
    );
    app.benchmark_prompt = "Keep my existing benchmark prompt".into();
    click(&mut app, &ctx, "Benchmark…");
    assert_eq!(app.current(), "Benchmark");
    assert_eq!(app.benchmark_model, "exact-model:9b");
    assert_eq!(app.benchmark_prompt, "Keep my existing benchmark prompt");
    assert_eq!(app.benchmark_operation, "Hardware benchmark");
    assert!(app.pending.is_none());
    assert!(app.operations.iter().all(|operation| !operation.mutating));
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
    click_in_window(&mut app, &ctx, "Details", true);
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
    click(&mut app, &ctx, "More details");
    for width in [390.0, 800.0] {
        let output = frame(&mut app, &ctx, width, vec![]);
        let text = labels(&output);
        assert!(text.contains(&"model-120:tag"));
        assert!(text.contains(&"Intel NPU"));
        assert!(text.contains(&"Translate documents"));
        assert!(!text.contains(&"model-000:tag"));
    }
    assert!(app.operations.is_empty());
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
