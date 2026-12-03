//! Native views for runtime signals that used to be visible only in raw results.
//! Presentation never starts a model or infers readiness from configuration.
use super::super::*;

const MAX_MODEL_ROWS: usize = 100;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Signal {
    NotLoaded,
    Unknown,
    Disabled,
    Warming,
    Stale,
    Unavailable,
    Failed,
    Loaded,
    Idle,
    Enabled,
    Healthy,
    Observed,
}

impl Signal {
    fn label(self) -> &'static str {
        match self {
            Self::NotLoaded => "Not loaded",
            Self::Unknown => "Not reported",
            Self::Disabled => "Disabled",
            Self::Warming => "Warming up",
            Self::Stale => "Last reported",
            Self::Unavailable => "Unavailable",
            Self::Failed => "Load failed",
            Self::Loaded => "Reported loaded",
            Self::Idle => "Not loaded",
            Self::Enabled => "Enabled",
            Self::Healthy => "Healthy",
            Self::Observed => "Observed",
        }
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Failed | Self::Unavailable => ui.visuals().error_fg_color,
            Self::Warming | Self::Stale => ui.visuals().warn_fg_color,
            Self::Loaded | Self::Enabled | Self::Healthy => theme::status_color(ui, Some(true)),
            _ => theme::muted(ui),
        }
    }
}

fn source_signal(snapshot: Option<&Value>, key: &str) -> Signal {
    let Some(snapshot) = snapshot else {
        return Signal::NotLoaded;
    };
    if snapshot["snapshot_warming"] == true {
        return Signal::Warming;
    }
    let source = &snapshot[key];
    let dependency = &snapshot["dependency_status"][key];
    if dependency["degraded"] == true || source["healthy"] == false {
        return Signal::Unavailable;
    }
    if snapshot["snapshot_stale"] == true
        || dependency["stale"] == true
        || source["telemetry_stale"] == true
    {
        return Signal::Stale;
    }
    if source.as_object().is_none_or(|object| object.is_empty()) {
        return Signal::Unknown;
    }
    if source["enabled"] == false {
        return Signal::Disabled;
    }
    if source["load_error"]
        .as_str()
        .is_some_and(|value| !value.trim().is_empty())
    {
        return Signal::Failed;
    }
    if source["available"] == false {
        return Signal::Unavailable;
    }
    if let Some(loaded) = source["loaded"].as_bool() {
        return if loaded { Signal::Loaded } else { Signal::Idle };
    }
    if source["healthy"] == true {
        return Signal::Healthy;
    }
    if source["enabled"] == true {
        return Signal::Enabled;
    }
    Signal::Observed
}

fn scalar(value: &Value) -> String {
    match value {
        Value::String(value) if !value.trim().is_empty() => {
            let mut result: String = value.chars().take(2048).collect();
            if value.chars().count() > 2048 {
                result.push('…');
            }
            result
        }
        Value::Bool(true) => "Yes".into(),
        Value::Bool(false) => "No".into(),
        Value::Number(value) => value.to_string(),
        _ => "Not reported".into(),
    }
}

fn measured(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
}

fn number(value: &Value, unit: &str) -> String {
    if let Some(value) = value.as_u64() {
        return if unit.is_empty() {
            value.to_string()
        } else {
            format!("{value} {unit}")
        };
    }
    measured(value).map_or_else(
        || "Not reported".into(),
        |value| {
            let value = if value.fract() == 0.0 {
                format!("{value:.0}")
            } else {
                format!("{value:.1}")
            };
            if unit.is_empty() {
                value
            } else {
                format!("{value} {unit}")
            }
        },
    )
}

// Both stores return placeholder zeros on a read failure. Do not present those
// fallback values as measured empty stores.
fn store_count(snapshot: &Value, key: &str, field: &str) -> String {
    if snapshot[key]["healthy"] != true || snapshot["dependency_status"][key]["degraded"] == true {
        return "Unavailable".into();
    }
    number(&snapshot[key][field], "")
}

fn field(ui: &mut egui::Ui, label: &str, value: String) {
    ui.horizontal_wrapped(|ui| {
        ui.label(
            egui::RichText::new(label)
                .size(12.0)
                .color(theme::muted(ui)),
        );
        ui.add(egui::Label::new(value).wrap());
    });
}

fn metric(ui: &mut egui::Ui, label: &str, value: String) {
    ui.vertical(|ui| {
        ui.add(
            egui::Label::new(
                egui::RichText::new(label)
                    .size(11.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        ui.add(egui::Label::new(theme::title(&value, 20.0)).wrap());
    });
}

fn card(
    ui: &mut egui::Ui,
    snapshot: &Value,
    key: &str,
    title: &str,
    description: &str,
    content: impl FnOnce(&mut egui::Ui),
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 8.0;
        let signal = source_signal(Some(snapshot), key);
        ui.horizontal_wrapped(|ui| {
            ui.add(egui::Label::new(theme::title(title, 17.0)).wrap());
            theme::badge(ui, signal.label(), signal.color(ui));
        });
        ui.add(
            egui::Label::new(
                egui::RichText::new(description)
                    .size(12.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        if let Some(reason) = snapshot["dependency_status"][key]["reason"]
            .as_str()
            .filter(|value| !value.is_empty())
        {
            ui.add(
                egui::Label::new(
                    egui::RichText::new(scalar(&Value::String(reason.into())))
                        .color(ui.visuals().warn_fg_color),
                )
                .wrap(),
            );
        }
        ui.add_space(3.0);
        content(ui);
    });
}

fn managed_profiles(data: &Value) -> Vec<(&'static str, &Value)> {
    if data.get("fast").is_some() || data.get("smart").is_some() {
        vec![
            ("Fast runtime", &data["fast"]),
            ("Smart runtime", &data["smart"]),
        ]
    } else {
        vec![("Default runtime", data)]
    }
}

fn managed_profile_label(profile: &Value, current: bool) -> &'static str {
    if profile["enabled"] == false {
        return "Runtime disabled";
    }
    match (
        profile["managed"].as_bool(),
        profile["profile_verifiable"].as_bool(),
    ) {
        (Some(true), Some(true)) if current => "Profile verified",
        (Some(true), Some(true)) => "Last reported verified",
        (Some(true), Some(false)) => "Profile mismatch or unverified",
        (Some(true), None) => "Verification not reported",
        (Some(false), _) => "No Hub-owned Ollama process",
        (None, _) => "Ownership not reported",
    }
}

fn managed_profile_card(ui: &mut egui::Ui, snapshot: &Value, online: bool) {
    card(
        ui,
        snapshot,
        "ollama_profile",
        "Managed Ollama profiles",
        "Process ownership and configuration verification reported by the Hub",
        |ui| {
            let data = &snapshot["ollama_profile"];
            if data.as_object().is_none_or(|value| value.is_empty()) {
                ui.small("No managed profile observation was returned.");
                return;
            }
            let current = online
                && !matches!(
                    source_signal(Some(snapshot), "ollama_profile"),
                    Signal::Stale | Signal::Warming | Signal::Unavailable
                );
            let profiles = managed_profiles(data);
            let count = if profiles.len() > 1 && ui.available_width() >= 700.0 {
                2
            } else {
                1
            };
            ui.columns(count, |columns| {
            for (index, (title, profile)) in profiles.iter().enumerate() {
                let ui = &mut columns[index % count];
                ui.push_id(title, |ui| {
                    ui.label(theme::title(*title, 16.0));
                    let label = managed_profile_label(profile, current);
                    let color = if label == "Profile verified" { theme::status_color(ui, Some(true)) }
                        else if label == "Profile mismatch or unverified" { ui.visuals().warn_fg_color }
                        else { theme::muted(ui) };
                    theme::badge(ui, label, color);
                    for (title, key) in [("Process name", "managed_name"), ("Process ID", "pid"), ("Endpoint", "url")] {
                        if !profile[key].is_null() {
                            field(ui, title, scalar(&profile[key]));
                        }
                    }
                    if profile["managed"] == false && profile["enabled"] != false {
                        ui.small("An external Ollama process or another backend may still be available.");
                    }
                    if profile["expected"].is_object() {
                        ui.collapsing("Expected process settings", |ui| {
                            for (label, key) in [
                                ("Parallel requests", "num_parallel"),
                                ("Loaded model limit", "max_loaded_models"),
                                ("Integrated GPU permitted", "allow_integrated_gpu"),
                                ("Vulkan enabled", "enable_vulkan"),
                                ("Flash attention", "flash_attention"),
                                ("KV cache type", "kv_cache_type"),
                                ("GPU overhead (bytes)", "gpu_overhead_bytes"),
                            ] {
                                field(ui, label, scalar(&profile["expected"][key]));
                            }
                        });
                    }
                });
                ui.add_space(10.0);
            }
        });
            if data["handoff"].is_object() {
                ui.separator();
                ui.horizontal_wrapped(|ui| {
                    field(
                        ui,
                        "Active endpoint",
                        scalar(&data["handoff"]["active_endpoint"]),
                    );
                    field(ui, "Handoffs", number(&data["handoff"]["count"], ""));
                    field(
                        ui,
                        "Unload failures",
                        number(&data["handoff"]["unload_failures"], ""),
                    );
                });
                if data["handoff"]["last_error"]
                    .as_str()
                    .is_some_and(|value| !value.is_empty())
                {
                    field(
                        ui,
                        "Last handoff error",
                        scalar(&data["handoff"]["last_error"]),
                    );
                }
            }
        },
    );
}

fn runtime_card(ui: &mut egui::Ui, snapshot: &Value, key: &str, title: &str, description: &str) {
    card(ui, snapshot, key, title, description, |ui| {
        let data = &snapshot[key];
        ui.add(egui::Label::new(theme::title(scalar(&data["model"]), 15.0)).wrap());
        ui.columns(2, |columns| {
            field(
                &mut columns[0],
                "Active backend",
                scalar(&data["active_backend"]),
            );
            field(&mut columns[0], "Configured", scalar(&data["backend"]));
            field(
                &mut columns[1],
                "Active device",
                scalar(&data["active_device"]),
            );
            field(&mut columns[1], "Configured", scalar(&data["device"]));
        });
        for (label, key) in [
            ("Load error", "load_error"),
            ("Fallback", "fallback_reason"),
        ] {
            if data[key]
                .as_str()
                .is_some_and(|value| !value.trim().is_empty())
            {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(format!("{label}: {}", scalar(&data[key])))
                            .color(ui.visuals().warn_fg_color),
                    )
                    .wrap(),
                );
            }
        }
        ui.separator();
        ui.columns(2, |columns| {
            metric(
                &mut columns[0],
                "Reused this run",
                number(&data["cache_hits_runtime"], ""),
            );
            metric(
                &mut columns[1],
                "Computed this run",
                number(&data["computed_runtime"], ""),
            );
        });
        ui.horizontal_wrapped(|ui| {
            ui.small(format!("Batch {}", number(&data["batch_size"], "")));
            ui.small(format!(
                "Input limit {}",
                number(
                    &data[if key == "embeddings" {
                        "max_seq_length"
                    } else {
                        "max_length"
                    }],
                    "tokens"
                )
            ));
        });
        if data["cache_enabled"].is_boolean() {
            field(
                ui,
                "Persistent cache",
                if data["cache_enabled"] == true {
                    "Enabled".into()
                } else {
                    "Disabled".into()
                },
            );
        }
        if key == "embeddings" && data.get("batch_deduplicated_runtime").is_some() {
            field(
                ui,
                "Batch duplicates reused",
                number(&data["batch_deduplicated_runtime"], ""),
            );
        }
        if data["priority_gate"].is_object() {
            ui.horizontal_wrapped(|ui| {
                field(
                    ui,
                    "CPU batch active",
                    scalar(&data["priority_gate"]["active"]),
                );
                field(
                    ui,
                    "Interactive requests waiting",
                    number(&data["priority_gate"]["foreground_waiters"], ""),
                );
            });
        }
    });
}

fn measured_vram_percent(snapshot: &Value) -> Option<f32> {
    let data = &snapshot["vram_balancer"];
    if data["available"] != true
        || !matches!(
            source_signal(Some(snapshot), "vram_balancer"),
            Signal::Observed | Signal::Healthy | Signal::Enabled
        )
    {
        return None;
    }
    measured(&data["vram_used_pct"])
        .filter(|value| *value <= 100.0)
        .map(|value| value as f32)
}

fn vram_card(ui: &mut egui::Ui, snapshot: &Value, online: bool) {
    card(
        ui,
        snapshot,
        "vram_balancer",
        "Memory & background work",
        "GPU measurements and the current scheduling policy",
        |ui| {
            let data = &snapshot["vram_balancer"];
            ui.horizontal_wrapped(|ui| {
                ui.add(egui::Label::new(theme::title(scalar(&data["gpu_name"]), 15.0)).wrap());
                field(ui, "Pressure", scalar(&data["pressure_level"]));
            });
            if let Some(percent) = measured_vram_percent(snapshot).filter(|_| online) {
                ui.add(
                    egui::ProgressBar::new(percent / 100.0)
                        .text(format!("{percent:.1}% measured GPU memory use")),
                );
            } else {
                ui.small("A current GPU memory measurement is unavailable.");
            }
            ui.horizontal_wrapped(|ui| {
                field(ui, "Reported used", number(&data["vram_used_mb"], "MB"));
                field(ui, "Reported total", number(&data["vram_total_mb"], "MB"));
                field(
                    ui,
                    "Reported available",
                    number(&data["vram_available_mb"], "MB"),
                );
            });
            ui.separator();
            let columns = if ui.available_width() >= 600.0 { 3 } else { 1 };
            ui.columns(columns, |columns| {
                let count = columns.len();
                metric(
                    &mut columns[0],
                    "Policy headroom",
                    number(&data["policy_headroom_mb"], "MB"),
                );
                metric(
                    &mut columns[1 % count],
                    "Context budget",
                    number(&data["dynamic_context_tokens"], "tokens"),
                );
                metric(
                    &mut columns[2 % count],
                    "Background throttled",
                    scalar(&data["throttle_background"]),
                );
            });
            field(
                ui,
                "Policy measurement basis",
                match data["policy_measurement_basis"].as_str() {
                    Some("dedicated_observed") => "Measured dedicated GPU memory".into(),
                    Some("shared_unified_observed") => "Measured shared or unified memory".into(),
                    Some("inventory_only") => "Device inventory; usage is not measured".into(),
                    Some("unmeasured") => "No live measurement".into(),
                    _ => scalar(&data["policy_measurement_basis"]),
                },
            );
            if data["policy_pressure_is_derived"] == true {
                ui.small("Policy pressure is derived; it can differ from measured memory use.");
            }
            if data["speculative_inference"].is_object() {
                let speculative = &data["speculative_inference"];
                ui.horizontal_wrapped(|ui| {
                    field(
                        ui,
                        "Speculative inference recommended",
                        scalar(&speculative["recommended"]),
                    );
                    field(
                        ui,
                        "Actually active",
                        scalar(&speculative["runtime_active"]),
                    );
                });
            }
            if data["pinned_model"].is_object() {
                field(ui, "Pinned model", scalar(&data["pinned_model"]["model"]));
                field(
                    ui,
                    "Pin expires in",
                    number(&data["pinned_model"]["ttl_remaining_seconds"], "seconds"),
                );
            }
        },
    );
}

fn optimization_cards(ui: &mut egui::Ui, snapshot: &Value) {
    let count = if ui.available_width() >= 700.0 { 2 } else { 1 };
    ui.columns(count, |columns| {
        for (index, (key, title, description)) in [
            (
                "autotune",
                "Runtime tuning",
                "Latency and throughput learned from completed inference",
            ),
            (
                "learning",
                "Adaptive learning",
                "Retained intent patterns across projects",
            ),
            (
                "evidence_store",
                "Evidence reuse",
                "Stored evidence and recorded reuse",
            ),
            (
                "lossless_router",
                "Lossless token routing",
                "Exact reusable context and fallback activity",
            ),
        ]
        .into_iter()
        .enumerate()
        {
            let ui = &mut columns[index % count];
            card(ui, snapshot, key, title, description, |ui| {
                let data = &snapshot[key];
                match key {
                    "autotune" => {
                        metric(
                            ui,
                            "Observed models",
                            data["models"].as_object().map_or_else(
                                || "Not reported".into(),
                                |models| models.len().to_string(),
                            ),
                        );
                        field(
                            ui,
                            "Samples before tuning",
                            number(&data["min_samples"], ""),
                        );
                        field(
                            ui,
                            "Saved between runs",
                            scalar(&data["persistence_enabled"]),
                        );
                    }
                    "learning" => ui.columns(2, |columns| {
                        metric(
                            &mut columns[0],
                            "Intents",
                            store_count(snapshot, key, "intents"),
                        );
                        metric(
                            &mut columns[1],
                            "Projects",
                            store_count(snapshot, key, "projects"),
                        );
                    }),
                    "evidence_store" => ui.columns(2, |columns| {
                        metric(
                            &mut columns[0],
                            "Evidence entries",
                            store_count(snapshot, key, "entries"),
                        );
                        metric(
                            &mut columns[1],
                            "Reuse hits",
                            store_count(snapshot, key, "hits"),
                        );
                    }),
                    "lossless_router" => {
                        ui.columns(2, |columns| {
                            metric(&mut columns[0], "Cache hits", number(&data["hits"], ""));
                            metric(&mut columns[1], "Cache misses", number(&data["misses"], ""));
                        });
                        field(ui, "Fallbacks", number(&data["fallbacks"], ""));
                    }
                    _ => unreachable!(),
                }
            });
            ui.add_space(12.0);
        }
    });
}

fn tuning_models(ui: &mut egui::Ui, snapshot: &Value, query: &mut String) {
    theme::section_heading(
        ui,
        "Model observations",
        "Smoothed timings from completed inference requests",
    );
    ui.small("These observations describe speed. They do not establish task quality or model capability.");
    let label = ui.label("Find an observed model");
    let response = ui
        .add(
            egui::TextEdit::singleline(query)
                .hint_text("Model name…")
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
    if ui
        .ctx()
        .input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F))
    {
        response.request_focus();
    }
    let Some(models) = snapshot["autotune"]["models"].as_object() else {
        ui.small("No model observations were reported.");
        return;
    };
    if models.is_empty() {
        ui.small("No completed inference observations yet.");
        return;
    }
    let query = query.trim().to_lowercase();
    let matches: Vec<_> = models
        .iter()
        .filter(|(name, _)| name.to_lowercase().contains(&query))
        .collect();
    ui.small(format!(
        "{} matching models · {} reported",
        matches.len(),
        models.len()
    ));
    let minimum = measured(&snapshot["autotune"]["min_samples"]).filter(|value| *value >= 1.0);
    for (name, model) in matches.iter().take(MAX_MODEL_ROWS) {
        egui::Frame::new()
            .fill(ui.visuals().faint_bg_color)
            .corner_radius(6)
            .inner_margin(10)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.add(egui::Label::new(theme::title(*name, 14.0)).wrap());
                    let ready = measured(&model["samples"])
                        .zip(minimum)
                        .map(|(samples, minimum)| samples >= minimum);
                    let label = match ready {
                        Some(true) => "Sample threshold reached",
                        Some(false) => "Collecting samples",
                        None => "Sample threshold unknown",
                    };
                    theme::badge(ui, label, theme::muted(ui));
                });
                ui.horizontal_wrapped(|ui| {
                    for (label, key, unit) in [
                        ("Samples", "samples", ""),
                        ("Request latency", "latency_ms", "ms"),
                        ("Model load", "load_ms", "ms"),
                        ("Generation", "tps", "tokens/s"),
                    ] {
                        field(ui, label, number(&model[key], unit));
                    }
                });
            });
        ui.add_space(6.0);
    }
    if matches.is_empty() {
        ui.small("No observed model matches this search.");
    } else if matches.len() > MAX_MODEL_ROWS {
        ui.small(format!(
            "Showing the first {MAX_MODEL_ROWS} matching models. Narrow the search to see others."
        ));
    }
}

impl Desktop {
    pub(super) fn model_runtimes(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let view = self.current();
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == view);
        let Some(snapshot) = snapshot else {
            if self.current_read_is_pending() {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label("Loading runtime observations…");
                });
            } else {
                theme::empty_state(
                    ui,
                    "Runtime observations not loaded",
                    "Refresh to read the Hub’s current status.",
                );
            }
            return;
        };
        if snapshot["snapshot_stale"] == true || self.service == Some(false) {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                "Last reported values · refresh when the Hub is available.",
            );
        } else if snapshot["snapshot_warming"] == true {
            ui.small("The Hub is preparing its first status snapshot.");
        }
        let mut destination = None;
        ui.horizontal_wrapped(|ui| {
            for (title, target) in if view == "Search runtimes" {
                [
                    ("Search indexes", "Search workspaces"),
                    ("Accelerators", "GPU"),
                    ("Optimization", "Optimization"),
                ]
            } else {
                [
                    ("Model statistics", "Model statistics"),
                    ("Search runtimes", "Search runtimes"),
                    ("Preferences", "Settings"),
                ]
            } {
                if ui
                    .add_enabled(self.can_navigate(), egui::Button::new(title))
                    .clicked()
                {
                    destination = view_destination(target);
                }
            }
        });
        ui.add_space(10.0);
        if view == "Search runtimes" {
            let count = if ui.available_width() >= 700.0 { 2 } else { 1 };
            ui.columns(count, |columns| {
                runtime_card(
                    &mut columns[0],
                    snapshot,
                    "embeddings",
                    "Embeddings",
                    "Turns indexed content and queries into search vectors",
                );
                if count == 1 {
                    columns[0].add_space(12.0);
                }
                runtime_card(
                    &mut columns[1 % count],
                    snapshot,
                    "reranker",
                    "Reranker",
                    "Reorders retrieved results for the current query",
                );
            });
            ui.add_space(12.0);
            vram_card(ui, snapshot, self.service != Some(false));
            ui.add_space(12.0);
            managed_profile_card(ui, snapshot, self.service != Some(false));
        } else {
            optimization_cards(ui, snapshot);
            let query_id = egui::Id::unique(("optimization_model_search", self.scope_id));
            let mut query =
                ctx.data_mut(|data| data.get_temp::<String>(query_id).unwrap_or_default());
            tuning_models(ui, snapshot, &mut query);
            ctx.data_mut(|data| data.insert_temp(query_id, query));
        }
        if let Some((page, view)) = destination {
            self.open_destination(ctx, page, view);
        }
    }
}

#[cfg(test)]
#[path = "model_runtimes_tests.rs"]
mod tests;
