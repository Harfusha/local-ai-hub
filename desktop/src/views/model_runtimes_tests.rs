use super::*;

fn fixture() -> Value {
    json!({
        "hub_online": true,
        "embeddings": {
            "enabled": true, "model": "embedding-model", "backend": "openvino",
            "active_backend": "sentence_transformers", "device": "NPU", "active_device": "CPU",
            "loaded": true, "fallback_reason": "NPU model is unavailable",
            "cache_hits_runtime": 23, "computed_runtime": 12, "batch_size": 8,
            "max_seq_length": 512, "cache_enabled": true, "batch_deduplicated_runtime": 3
        },
        "vram_balancer": {
            "available": true, "telemetry_stale": false, "gpu_name": "Example accelerator",
            "vram_used_pct": 25.0, "vram_used_mb": 4096, "vram_total_mb": 16384,
            "vram_available_mb": 12288, "pressure_level": "nominal", "policy_headroom_mb": 11000,
            "policy_measurement_basis": "dedicated_observed", "dynamic_context_tokens": 32768,
            "throttle_background": false, "speculative_inference": {"recommended": true, "runtime_active": false, "draft_model":"draft-example", "target_model":"target-example", "recommendation_reason":"pressure_recommends_speculation"}
        },
        "autotune": {"enabled": true, "min_samples": 2, "persistence_enabled": true,
            "models": {"model-a": {"samples": 5, "latency_ms": 1234.5, "load_ms": 0, "tps": 25.3}}},
        "learning": {"enabled": true, "healthy": true, "intents": 12, "projects": 3},
        "evidence_store": {"healthy": true, "entries": 4, "hits": 10},
        "lossless_router": {"enabled": true, "hits": 12, "misses": 3, "fallbacks": 1}
    })
}

fn app(view: &str, snapshot: Value) -> Desktop {
    let mut app = Desktop::new();
    app.auto_probe = false;
    app.install.root = "/nonexistent-runtime-view-test-installation".into();
    (app.page, app.view) = view_destination(view).unwrap();
    app.snapshot_view = view.into();
    app.snapshot = Some(snapshot);
    app
}

fn render(app: &mut Desktop, width: f32) -> egui::FullOutput {
    render_tab(app, width, 0)
}

fn render_tab(app: &mut Desktop, width: f32, index: usize) -> egui::FullOutput {
    let context = egui::Context::default();
    let id = egui::Id::unique(("runtime_tab", app.scope_id, app.current()));
    context.data_mut(|d| d.insert_temp(id, index));
    theme::install(&context);
    context.enable_accesskit();
    let input = egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(width, 2200.0),
        )),
        ..Default::default()
    };
    let _ = crate::run_ui_frame(&context, input.clone(), |ui| {
        app.model_runtimes(ui, &context)
    });
    crate::run_ui_frame(&context, input, |ui| app.model_runtimes(ui, &context))
}

fn labels(output: &egui::FullOutput) -> String {
    output
        .shapes
        .iter()
        .filter_map(|shape| match &shape.shape {
            egui::Shape::Text(text) => Some(text.galley.text()),
            _ => None,
        })
        .collect::<Vec<_>>()
        .join("\n")
}

#[test]
fn runtime_signals_preserve_disabled_unknown_failed_stale_and_degraded_states() {
    assert_eq!(source_signal(None, "embeddings", true), Signal::NotLoaded);
    for data in [
        json!({}),
        json!({"embeddings": {}}),
        json!({"embeddings": []}),
    ] {
        assert_eq!(source_signal(Some(&data), "embeddings", true), Signal::Unknown);
    }
    for (data, expected) in [
        (
            json!({"embeddings":{"enabled":false,"loaded":true}}),
            Signal::Disabled,
        ),
        (
            json!({"embeddings":{"enabled":true,"loaded":false}}),
            Signal::Idle,
        ),
        (
            json!({"embeddings":{"loaded":false}}),
            Signal::Unknown,
        ),
        (
            json!({"embeddings":{"enabled":true,"loaded":true}}),
            Signal::Loaded,
        ),
        (
            json!({"embeddings":{"enabled":true,"loaded":false,"load_error":"No model"}}),
            Signal::Failed,
        ),
        (
            json!({"embeddings":{"enabled":true,"loaded":true},"snapshot_stale":true}),
            Signal::Stale,
        ),
        (
            json!({"embeddings":{"enabled":true},"dependency_status":{"embeddings":{"degraded":true}}}),
            Signal::Unavailable,
        ),
        (json!({"snapshot_warming":true}), Signal::Warming),
        (json!({"hub_online":false,"embeddings":{"enabled":true,"loaded":true}}), Signal::Stale),
        (json!({"embeddings":{"enabled":true,"loaded":true,"stale":true}}), Signal::Stale),
        (json!({"outcome_unknown":true,"embeddings":{"enabled":true,"loaded":true}}), Signal::Unavailable),
        (json!({"snapshot_cached":true,"status_age_ms":1000,"hub_online":true,
                "embeddings":{"enabled":true,"loaded":true}}), Signal::Loaded),
    ] {
        assert_eq!(source_signal(Some(&data), "embeddings", true), expected);
    }
    let retained = fixture();
    assert_eq!(source_signal(Some(&retained), "embeddings", false), Signal::Stale);
    assert_eq!(source_signal(Some(&retained), "learning", false), Signal::Stale);
    assert_eq!(source_signal(Some(&json!({"snapshot_warming":true})), "embeddings", false), Signal::Stale);
}

#[test]
fn offline_retained_runtime_cards_never_present_old_devices_or_policy_as_current() {
    use crate::settings::Locale;
    for locale in [Locale::English, Locale::Czech] {
        let tr = |key| translations::text(locale,key);
        for service_offline in [true,false] {
            let mut snapshot = fixture();
            snapshot["embeddings"]["effective_max_seq_length"] = json!(384);
            snapshot["vram_balancer"]["speculative_inference"]["runtime_active"] = json!(true);
            if !service_offline {
                snapshot["hub_online"] = json!(false);
            }
            let mut app = app("Search runtimes",snapshot);
            app.locale=locale;
            app.service=Some(!service_offline);
            let text=labels(&render(&mut app,900.0));
            assert!(text.contains(tr("Last reported values · refresh when the Hub is available.")));
            assert!(!text.contains(tr("Reported loaded")));
            assert!(text.contains(&format!("{}: CPU",tr("Last reported"))));
            assert!(text.contains(&format!("{}: sentence_transformers",tr("Last reported"))));
            assert!(text.contains(&format!("{}: 384 {}",tr("Last reported"),tr("tokens"))));
            assert!(text.contains("NPU"), "configured device is still visible");
            let gpu=labels(&render_tab(&mut app,900.0,2));
            assert!(gpu.contains(tr("A current GPU memory measurement is unavailable.")));
            assert!(!gpu.contains(tr("measured GPU memory use")));
            assert!(gpu.contains(&format!("{}: 32768 tokens",tr("Last reported"))));
            assert!(gpu.contains(&format!("{}: {}",tr("Last reported"),tr("Yes"))));
            assert!(app.operations.is_empty());
        }
    }
}

#[test]
fn current_conservative_memory_policy_and_recent_cache_are_not_discarded() {
    let mut snapshot=fixture();
    snapshot["snapshot_cached"]=json!(true);
    snapshot["status_age_ms"]=json!(1000);
    let mut current=app("Search runtimes",snapshot.clone());
    current.service=Some(true);
    let gpu=labels(&render_tab(&mut current,900.0,2));
    assert!(gpu.contains("25.0% measured GPU memory use"));
    assert!(!gpu.contains("Last reported: 32768 tokens"));
    snapshot["vram_balancer"]["available"]=json!(false);
    snapshot["vram_balancer"]["telemetry_stale"]=json!(true);
    snapshot["vram_balancer"]["dynamic_context_tokens"]=json!(0);
    snapshot["vram_balancer"]["throttle_background"]=json!(true);
    snapshot["vram_balancer"]["speculative_inference"]["runtime_active"]=Value::Null;
    let mut fallback=app("Search runtimes",snapshot);
    fallback.service=Some(true);
    let gpu=labels(&render_tab(&mut fallback,900.0,2));
    assert!(gpu.contains("A current GPU memory measurement is unavailable."));
    assert!(gpu.contains("0 tokens"));
    assert!(!gpu.contains("Last reported: 0 tokens"));
    assert!(gpu.contains("Not reported"), "unknown actual speculation must not turn into a false No");
}

#[test]
fn unhealthy_store_fallback_zeros_are_unavailable_while_observed_zero_is_preserved() {
    for key in ["learning", "evidence_store"] {
        let mut snapshot = json!({});
        snapshot[key] = json!({"healthy": false, "entries": 0});
        assert_eq!(
            store_count(crate::settings::Locale::English, &snapshot, key, "entries"),
            "Unavailable"
        );
        snapshot[key]["healthy"] = json!(true);
        assert_eq!(
            store_count(crate::settings::Locale::English, &snapshot, key, "entries"),
            "0"
        );
        assert_eq!(
            store_count(crate::settings::Locale::English, &snapshot, key, "missing"),
            "Not reported"
        );
        snapshot["dependency_status"][key] = json!({"degraded": true});
        assert_eq!(
            store_count(crate::settings::Locale::English, &snapshot, key, "entries"),
            "Unavailable"
        );
    }
    assert_eq!(
        number(crate::settings::Locale::English, &json!(null), "tokens/s"),
        "Not reported"
    );
    assert_eq!(
        number(crate::settings::Locale::English, &json!(-5), "tokens/s"),
        "Not reported"
    );
    assert_eq!(
        number(crate::settings::Locale::English, &json!(false), ""),
        "Not reported"
    );
    assert_eq!(
        number(crate::settings::Locale::English, &json!(0), "ms"),
        "0 ms"
    );
}

#[test]
fn memory_gauge_requires_current_valid_measurements_and_never_uses_policy_pressure() {
    let mut snapshot = fixture();
    snapshot["vram_balancer"]["policy_pressure_pct"] = json!(85);
    assert_eq!(measured_vram_percent(&snapshot), Some(25.0));
    for value in [json!(-1), json!(101), json!(null), json!("25")] {
        snapshot["vram_balancer"]["vram_used_pct"] = value;
        assert_eq!(measured_vram_percent(&snapshot), None);
    }
    snapshot["vram_balancer"]["vram_used_pct"] = json!(0);
    assert_eq!(measured_vram_percent(&snapshot), Some(0.0));
    for flag in ["telemetry_stale", "available"] {
        let mut snapshot = fixture();
        snapshot["vram_balancer"][flag] = json!(flag == "telemetry_stale");
        assert_eq!(measured_vram_percent(&snapshot), None);
    }
    let mut snapshot = fixture();
    snapshot["snapshot_stale"] = json!(true);
    assert_eq!(measured_vram_percent(&snapshot), None);
}

#[test]
fn memory_amounts_hide_unavailable_sentinels_and_do_not_mix_shared_pool_with_aperture() {
    let mut snapshot = fixture();
    let data = &mut snapshot["vram_balancer"];
    data["vram_used_mb"] = json!(0);
    data["vram_used_pct"] = json!(0);
    let (used, total, available, _) = observed_memory_fields(&snapshot).unwrap();
    assert_eq!((used, total, available), (&json!(0), &json!(16384), &json!(12288)));
    assert_eq!(measured_vram_percent(&snapshot), Some(0.0));
    snapshot["vram_balancer"]["policy_measurement_basis"] = json!("shared_unified_observed");
    let (used, total, available, _) = observed_memory_fields(&snapshot).unwrap();
    assert!(used.is_null() && available.is_null());
    assert_eq!(*total, json!(16384));
    assert_eq!(measured_vram_percent(&snapshot), None);
    for basis in ["inventory_only", "unmeasured", "unknown"] {
        snapshot["vram_balancer"]["policy_measurement_basis"] = json!(basis);
        assert!(observed_memory_fields(&snapshot).is_none());
    }
    snapshot["vram_balancer"] = json!({"available":false,"vram_used_mb":0,"vram_total_mb":0,"vram_available_mb":0,"vram_used_pct":0});
    assert!(observed_memory_fields(&snapshot).is_none());
    assert_eq!(measured_vram_percent(&snapshot), None);
}

#[test]
fn shared_memory_capacity_is_not_presented_as_dedicated_gpu_capacity() {
    use crate::settings::Locale;
    for locale in [Locale::English, Locale::Czech] {
        let tr = |key| translations::text(locale, key);
        for width in [420.0, 900.0] {
            let mut snapshot = fixture();
            let data = &mut snapshot["vram_balancer"];
            data["gpu_name"] = json!("Intel Arc Graphics");
            data["integrated"] = json!(true);
            data["shared_memory"] = json!(true);
            data["policy_measurement_basis"] = json!("shared_unified_observed");
            // Actual balancer status uses the normalized shared-pool total in
            // this legacy field. The other VRAM fields may be aperture zeros.
            data["vram_total_mb"] = json!(32768);
            data["vram_used_mb"] = json!(0);
            data["vram_used_pct"] = json!(0);
            data["vram_available_mb"] = Value::Null;
            data["policy_pressure_pct"] = json!(50.0);
            data["policy_headroom_mb"] = json!(16384);
            let mut current = app("Search runtimes", snapshot.clone());
            current.locale = locale;
            current.service = Some(true);
            let text = labels(&render_tab(&mut current, width, 2));
            assert!(text.contains(tr("Reported shared/unified pool total")));
            assert!(text.contains(tr("Shared/unified memory capacity is not dedicated VRAM. GPU-only usage is unavailable.")));
            assert!(text.contains("32768 MB"));
            assert!(!text.contains(tr("measured GPU memory use")));
            assert!(!text.contains(tr("A current GPU memory measurement is unavailable.")));
            assert!(!text.contains(tr("Reported total")));
            assert!(text.contains(tr("Policy headroom")));
            assert!(current.operations.is_empty());

            for (field, value) in [
                ("telemetry_stale", json!(true)),
                ("available", json!(false)),
                ("policy_measurement_basis", json!("inventory_only")),
                ("vram_total_mb", json!(0)),
            ] {
                let mut unavailable = snapshot.clone();
                unavailable["vram_balancer"][field] = value;
                let mut inactive = app("Search runtimes", unavailable);
                inactive.locale = locale;
                inactive.service = Some(true);
                let text = labels(&render_tab(&mut inactive, width, 2));
                assert!(text.contains(tr("A current GPU memory measurement is unavailable.")));
                assert!(text.contains(tr("Reported total")));
                assert!(!text.contains(tr("Reported shared/unified pool total")));
                assert!(!text.contains("32768 MB"));
                assert!(inactive.operations.is_empty());
            }
        }
    }
}

#[test]
fn search_runtime_workspace_shows_actual_devices_fallback_and_policy_without_writes() {
    for width in [420.0, 800.0, 1200.0] {
        let mut app = app("Search runtimes", fixture());
        let output = render(&mut app, width);
        let first = labels(&output);
        assert!(first.contains("embedding-model"));
        assert!(!first.contains("measured GPU memory use"));
        assert!(!first.contains("Actually active"));
        let mut text = first;
        for index in 1..4 {
            let other = labels(&render_tab(&mut app, width, index));
            assert!(!other.contains("embedding-model"));
            assert_eq!(other.contains("measured GPU memory use"), index == 2);
            assert_eq!(other.contains("Actually active"), index == 2);
            assert_eq!(other.contains("Managed Ollama profiles"), index == 3);
            text.push_str(&other);
        }
        for label in [
            "Embeddings",
            "Enabled",
            "Loaded",
            "Yes",
            "No",
            "Active backend",
            "sentence_transformers",
            "Active device",
            "CPU",
            "NPU",
            "Fallback: NPU model is unavailable",
            "Disabled",
            "25.0% measured GPU memory use",
            "Background throttled",
            "Actually active",
            "draft-example",
            "target-example",
            "runtime support is not verified",
        ] {
            assert!(
                text.contains(label),
                "Missing runtime presentation: {label} at {width}"
            );
        }
        for (_, node) in &output.platform_output.accesskit_update.unwrap().nodes {
            if node.role() == egui::accesskit::Role::Button {
                let bounds = node.bounds().unwrap();
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                    "Runtime navigation overflow: {bounds:?}"
                );
            }
        }
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}

#[test]
fn enabled_embedding_not_loaded_is_distinct_from_failed_load() {
    let mut snapshot = fixture();
    snapshot["embeddings"]["loaded"] = json!(false);
    snapshot["embeddings"]["active_backend"] = Value::Null;
    snapshot["embeddings"]["active_device"] = Value::Null;
    snapshot["embeddings"]["computed_runtime"] = json!(0);
    snapshot["embeddings"]["fallback_reason"] = Value::Null;
    for width in [800.0, 1200.0] {
        let mut app = app("Search runtimes", snapshot.clone());
        let text = labels(&render(&mut app, width));
        assert!(text.contains("Enabled but not loaded"));
        assert!(text.contains("Enabled"));
        assert!(text.contains("Loaded"));
        assert!(!text.contains("Load failed"));
        assert!(!text.contains("Load error"));
    }

    let mut app = app("Search runtimes", snapshot);
    app.locale = crate::settings::Locale::Czech;
    let text = labels(&render(&mut app, 800.0));
    assert!(text.contains("Zapnuto, ale nenačteno"));
    assert!(text.contains("Načteno"));
}

#[test]
fn optimization_workspace_exposes_tuning_and_reuse_with_sample_and_quality_limits() {
    for width in [420.0, 960.0] {
        let mut app = app("Optimization", fixture());
        let output = render(&mut app, width);
        let mut text = labels(&output);
        assert!(!text.contains("model-a"));
        let samples = labels(&render_tab(&mut app, width, 1));
        assert!(!samples.contains("Adaptive learning"));
        text.push_str(&samples);
        for label in [
            "Runtime tuning",
            "Adaptive learning",
            "Evidence reuse",
            "Lossless token routing",
            "Model observations",
            "model-a",
            "Sample threshold reached",
            "1234.5 ms",
            "25.3 tokens/s",
            "They do not establish task quality or model capability.",
        ] {
            assert!(
                text.contains(label),
                "Missing optimization presentation: {label} at {width}"
            );
        }
        assert!(app.operations.is_empty());
    }
}

#[test]
fn wrong_view_response_does_not_populate_runtime_cards() {
    let mut app = app("Search runtimes", fixture());
    app.snapshot_view = "Optimization".into();
    let output = render(&mut app, 900.0);
    let text = labels(&output);
    assert!(text.contains("Runtime observations not loaded"));
    assert!(!text.contains("embedding-model"));
    assert!(app.operations.is_empty());
}

#[test]
fn observed_model_search_is_bounded_and_can_reach_rows_beyond_first_hundred() {
    let context = egui::Context::default();
    theme::install(&context);
    let mut snapshot = json!({"autotune":{"min_samples":2,"models":{}}});
    for index in 0..105 {
        snapshot["autotune"]["models"][format!("observed-model-{index:03}")] =
            json!({"samples": 1});
    }
    let mut query = "observed-model-104".into();
    let output = crate::run_ui_frame(&context, egui::RawInput::default(), |ui| {
        tuning_models(ui, crate::settings::Locale::English, &snapshot, &mut query)
    });
    let text = labels(&output);
    assert!(text.contains("observed-model-104"));
    assert!(text.contains("Collecting samples"));
    assert!(text.contains("1 matching models · 105 reported"));
    assert!(!text.contains("observed-model-000"));
}

#[test]
fn observed_model_matching_borrows_only_visible_rows_without_changing_full_count_or_order() {
    for size in [0, 1, 99, 100, 101, 105, 1000] {
        let mut models = serde_json::Map::new();
        for index in 0..size {
            let prefix = ["Model", "ČESKÝ", "İSTANBUL", "ΣΙΓΜΑ", "ẞ", "rare-end"][index % 6];
            models.insert(format!("{prefix}-{index:04}"), json!({"samples": index}));
        }
        for query in ["", " \t\n ", "MODEL", " český ", "İ", "i\u{307}", "Σ", "ß", "rare-end", "-0999", "absent"] {
            let normalized = query.trim().to_lowercase();
            let legacy: Vec<_> = models.iter()
                .filter(|(name, _)| name.to_lowercase().contains(&normalized))
                .collect();
            let (count, visible) = matching_tuning_models(&models, query);
            assert_eq!(count, legacy.len(), "{size} rows, {query:?}");
            assert_eq!(visible.len(), legacy.len().min(MAX_MODEL_ROWS));
            for ((actual_name, actual_model), (expected_name, expected_model)) in
                visible.iter().zip(legacy.iter())
            {
                assert!(std::ptr::eq(*actual_name, *expected_name));
                assert!(std::ptr::eq(*actual_model, *expected_model));
            }
        }
    }
}

#[test]
fn managed_profiles_require_reported_ownership_and_verification_in_both_shapes() {
    let single =
        json!({"managed":true,"profile_verifiable":true,"managed_name":"primary","pid":123});
    assert_eq!(managed_profiles(&single).len(), 1);
    assert_eq!(managed_profile_label(&single, true), "Profile verified");
    assert_eq!(
        managed_profile_label(&single, false),
        "Last reported verified"
    );
    assert_eq!(
        managed_profile_label(&json!({"owned":true}), true),
        "Ownership not reported"
    );
    assert_eq!(
        managed_profile_label(&json!({"managed":false,"profile_verifiable":false}), true),
        "No Hub-owned Ollama process"
    );
    assert_eq!(
        managed_profile_label(&json!({"managed":true,"profile_verifiable":false}), true),
        "Profile mismatch or unverified"
    );
    let tiered = json!({"fast":single,"smart":{"managed":false,"enabled":false}});
    let profiles = managed_profiles(&tiered);
    assert_eq!(profiles.len(), 2);
    assert_eq!(profiles[0].0, "Fast runtime");
    assert_eq!(
        managed_profile_label(profiles[1].1, true),
        "Runtime disabled"
    );
}

#[test]
fn managed_profile_view_keeps_tiered_verification_and_handoff_failure_visible_without_writes() {
    for width in [420.0, 960.0] {
        let mut snapshot = fixture();
        snapshot["ollama_profile"] = json!({
            "fast":{"managed":true,"managed_name":"primary","profile_verifiable":true,"pid":42},
            "smart":{"managed":true,"managed_name":"smart","profile_verifiable":false,"pid":84},
            "handoff":{"count":3,"unload_failures":1,"active_endpoint":"smart","last_error":"Unload was not confirmed"}
        });
        let mut app = app("Search runtimes", snapshot);
        let output = render_tab(&mut app, width, 3);
        let text = labels(&output);
        for label in [
            "Managed Ollama profiles",
            "Fast runtime",
            "Smart runtime",
            "Profile verified",
            "Profile mismatch or unverified",
            "Unload was not confirmed",
        ] {
            assert!(
                text.contains(label),
                "Missing managed profile {label} at {width}"
            );
        }
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}

#[test]
fn moe_runner_observation_labels_are_localized_and_unknown_is_explicit() {
    for (english, czech) in [
        ("Runner-reported load mode", "Režim načítání nahlášený runnerem"),
        ("Runner-reported MoE cache", "MoE cache nahlášená runnerem"),
        ("Effective context", "Efektivní kontext"),
        ("Runner details are not reported in this snapshot.", "Tento snímek neobsahuje podrobnosti runneru."),
    ] {
        assert_eq!(super::translations::text(crate::settings::Locale::Czech, english), czech);
        assert_eq!(super::translations::text(crate::settings::Locale::English, english), english);
    }
}

#[test]
fn actual_retrieval_settings_and_npu_static_compile_state_are_explicit() {
    use crate::settings::Locale;
    let mut snapshot = fixture();
    snapshot["embeddings"]["effective_max_seq_length"] = json!(384);
    snapshot["embeddings"]["npu_static_compile_pending"] = json!(true);
    snapshot["embeddings"]["npu_static_sequence_length"] = Value::Null;
    snapshot["embeddings"]["active_backend"] = json!("openvino");
    snapshot["embeddings"]["active_device"] = json!("NPU");
    let mut view = app("Search runtimes", snapshot.clone());
    let text = labels(&render(&mut view, 800.0));
    for value in ["Configured input limit", "512 tokens", "Reported input limit", "384 tokens",
                  "Configured batch", "Awaiting static compilation", "NPU static sequence",
                  "Model wrapper loaded", "Persistent result cache",
                  "Compiled-program cache readiness is not reported."] {
        assert!(text.contains(value), "Missing actual/configured value: {value}");
    }
    assert!(!text.contains("Reported loaded"));
    let mut czech = app("Search runtimes", snapshot.clone());
    czech.locale = Locale::Czech;
    let text = labels(&render(&mut czech, 800.0));
    assert!(text.contains("Nahlášený limit vstupu"));
    assert!(text.contains("384 tokenů"));
    assert!(text.contains("Čeká na statickou kompilaci"));
    assert!(text.contains("Načten obal modelu"));
    assert!(text.contains("Trvalá mezipaměť výsledků"));
    assert!(text.contains("Stav mezipaměti zkompilovaných programů není hlášen."));
    assert!(!text.contains("Hub hlásí načteno"));

    let mut compiled_snapshot = snapshot.clone();
    compiled_snapshot["embeddings"]["npu_static_compile_pending"] = json!(false);
    compiled_snapshot["embeddings"]["npu_static_sequence_length"] = json!(128);
    let mut compiled = app("Search runtimes", compiled_snapshot);
    let text = labels(&render(&mut compiled, 800.0));
    assert!(text.contains("Reported loaded"));
    assert!(text.contains("128 tokens"));
    assert!(text.contains("Compiled-program cache readiness is not reported."));
    assert!(!text.contains("Awaiting static compilation"));
    assert!(!text.contains("Model wrapper loaded"));

    snapshot["snapshot_stale"] = json!(true);
    let mut stale = app("Search runtimes", snapshot);
    let text = labels(&render(&mut stale, 800.0));
    assert!(text.contains("Last reported: 384 tokens"));
    assert!(text.contains("Last reported: NPU"));
    assert!(text.contains("Last reported: Awaiting static compilation"));
    assert!(text.contains("Last reported: Model wrapper loaded"));
    assert!(!text.contains("Reported loaded"));
    assert!(!text.contains("Compiled-program cache readiness is not reported."));
}

#[test]
fn runtime_shape_projection_does_not_infer_missing_or_contradictory_evidence() {
    use crate::settings::Locale::English;
    for (pending, width) in [(Some(false), None), (Some(true), Some(128)), (None, Some(128)), (Some(false), Some(0))] {
        assert_eq!(static_sequence_label(English, Signal::Loaded, pending, width).as_deref(), Some("Not reported"));
    }
    assert_eq!(static_sequence_label(English, Signal::Loaded, None, None), None);
    let mut pending = json!({"loaded":true,"active_backend":"openvino","active_device":"NPU.0",
                            "npu_static_compile_pending":true,"npu_static_sequence_length":null});
    assert_eq!(reported_npu_static_pending(&pending), Some(true));
    for (field, invalid) in [
        ("loaded", json!(false)), ("active_backend", json!("sentence-transformers")),
        ("active_device", json!("CPU")), ("npu_static_sequence_length", json!(128)),
        ("npu_static_compile_pending", json!("true")),
    ] {
        let mut malformed = pending.clone();
        malformed[field] = invalid;
        assert_eq!(reported_npu_static_pending(&malformed), None);
    }
    pending.as_object_mut().unwrap().remove("npu_static_sequence_length");
    assert_eq!(reported_npu_static_pending(&pending), None);
    pending["npu_static_compile_pending"] = json!(false);
    pending["npu_static_sequence_length"] = json!(128);
    assert_eq!(reported_npu_static_pending(&pending), Some(false));
    assert_eq!(reported_runtime_number(English, Signal::Loaded, &Value::Null, "tokens"), "Not reported");
    assert_eq!(reported_runtime_number(English, Signal::Idle, &json!(384), "tokens"), "Not reported");
    assert_eq!(reported_runtime_number(English, Signal::Unavailable, &json!(384), "tokens"), "Unavailable");
    assert_eq!(reported_runtime_number(English, Signal::Stale, &json!(384), "tokens"), "Last reported: 384 tokens");
}


#[test]
fn managed_vulkan_warning_distinguishes_policy_conflict_from_profile_match() {
    let legacy = json!({"managed":true,"profile_verifiable":true,
                        "expected":{"enable_vulkan":true}});
    assert_eq!(managed_profile_label(&legacy, true), "Profile settings match");
    assert_eq!(managed_profile_label(&legacy, false), "Last reported settings match");
    assert_eq!(managed_vulkan_warning(&legacy, true), Some("Vulkan enabled in expected settings (not permitted)"));
    assert_eq!(managed_vulkan_warning(&legacy, false), Some("Last reported Vulkan setting (not permitted)"));

    let reported = json!({"managed":true,"profile_verifiable":true,
                          "expected":{"enable_vulkan":false},
                          "llama_cpp":{"selected":true,"online":true,"mode":"Vulkan0"}});
    assert_eq!(managed_profile_label(&reported, true), "Profile settings match");
    assert_eq!(managed_vulkan_warning(&reported, true), Some("Vulkan mode reported (not permitted)"));
    assert_eq!(managed_vulkan_warning(&reported, false), Some("Last reported Vulkan mode (not permitted)"));
    let disabled = json!({"enabled":false,"expected":{"enable_vulkan":true}});
    assert_eq!(managed_profile_label(&disabled, true), "Runtime disabled");
    assert!(managed_vulkan_warning(&disabled, true).is_some());

    for harmless in [
        json!({"managed":true,"profile_verifiable":true,"expected":{"enable_vulkan":false}}),
        json!({"managed":true,"profile_verifiable":true,"expected":{"enable_vulkan":"true"}}),
        json!({"managed":true,"profile_verifiable":true,"llama_cpp":{"selected":true,"online":false,"mode":"Vulkan0"}}),
        json!({"managed":true,"profile_verifiable":true,"llama_cpp":{"selected":false,"online":true,"mode":"Vulkan0"}}),
        json!({"managed":true,"profile_verifiable":true,"llama_cpp":{"selected":"true","online":true,"mode":"Vulkan0"}}),
        json!({"managed":true,"profile_verifiable":true,"llama_cpp":{"selected":true,"online":true,"mode":"CUDA0"}}),
        json!({"managed":true,"profile_verifiable":true,"llama_cpp":{"selected":true,"online":true,"mode":"SYCL0"}}),
        json!({"managed":true,"profile_verifiable":true,"llama_cpp":{"selected":true,"online":true,"mode":"none"}}),
    ] {
        assert_eq!(managed_vulkan_warning(&harmless, true), None);
        assert_eq!(managed_profile_label(&harmless, true), "Profile verified");
        assert_eq!(managed_profile_label(&harmless, false), "Last reported verified");
    }
}

#[test]
fn managed_vulkan_warning_is_visible_without_config_or_runtime_operations() {
    use crate::settings::Locale;
    for locale in [Locale::English, Locale::Czech] {
        let tr = |key| translations::text(locale, key);
        for current in [true, false] {
            let mut snapshot = fixture();
            snapshot["ollama_profile"] = json!({
                "fast":{"managed":true,"profile_verifiable":true,"expected":{"enable_vulkan":true}},
                "smart":{"managed":true,"profile_verifiable":true,
                         "llama_cpp":{"selected":true,"online":true,"mode":"Vulkan0"}}
            });
            let mut app = app("Search runtimes", snapshot);
            app.locale = locale;
            app.service = Some(current);
            let text = labels(&render_tab(&mut app, 960.0, 3));
            let (expected, mode, label) = if current {
                ("Vulkan enabled in expected settings (not permitted)", "Vulkan mode reported (not permitted)", "Profile settings match")
            } else {
                ("Last reported Vulkan setting (not permitted)", "Last reported Vulkan mode (not permitted)", "Last reported settings match")
            };
            assert!(text.contains(tr(expected)));
            assert!(text.contains(tr(mode)));
            assert!(text.contains(tr(label)));
            assert!(!text.contains(tr("Profile verified")));
            assert!(!text.contains(tr("Last reported verified")));
            assert!(app.operations.is_empty());
            assert!(app.pending.is_none());
        }
    }
}
