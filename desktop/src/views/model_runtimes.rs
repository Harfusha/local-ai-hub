//! Native views for runtime signals that used to be visible only in raw results.
//! Presentation never starts a model or infers readiness from configuration.
use super::super::*;

#[path = "i18n/model_runtimes.rs"]
mod translations;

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
    CompilePending,
    Idle,
    Enabled,
    Healthy,
    Observed,
}

impl Signal {
    fn label(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::NotLoaded => translations::text(locale, "Not loaded"),
            Self::Idle => translations::text(locale, "Enabled but not loaded"),
            Self::Unknown => translations::text(locale, "Not reported"),
            Self::Disabled => translations::text(locale, "Disabled"),
            Self::Warming => translations::text(locale, "Warming up"),
            Self::Stale => translations::text(locale, "Last reported"),
            Self::Unavailable => translations::text(locale, "Unavailable"),
            Self::Failed => translations::text(locale, "Load failed"),
            Self::Loaded => translations::text(locale, "Reported loaded"),
            Self::CompilePending => translations::text(locale, "Awaiting static compilation"),
            Self::Enabled => translations::text(locale, "Enabled"),
            Self::Healthy => translations::text(locale, "Healthy"),
            Self::Observed => translations::text(locale, "Observed"),
        }
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Failed | Self::Unavailable => ui.visuals().error_fg_color,
            Self::Warming | Self::Stale | Self::CompilePending => ui.visuals().warn_fg_color,
            Self::Loaded | Self::Enabled | Self::Healthy => theme::status_color(ui, Some(true)),
            _ => theme::muted(ui),
        }
    }
}

fn whole_hub_report_stale(snapshot: &Value, online: bool) -> bool {
    !online || snapshot["hub_online"] == false || snapshot["snapshot_stale"] == true
}

fn source_signal(snapshot: Option<&Value>, key: &str, online: bool) -> Signal {
    let Some(snapshot) = snapshot else {
        return Signal::NotLoaded;
    };
    let hub_report_stale = whole_hub_report_stale(snapshot, online);
    if snapshot["snapshot_warming"] == true && !hub_report_stale {
        return Signal::Warming;
    }
    let source = &snapshot[key];
    let dependency = &snapshot["dependency_status"][key];
    if dependency["degraded"] == true || source["healthy"] == false
        || snapshot["outcome_unknown"] == true || source["outcome_unknown"] == true
    {
        return Signal::Unavailable;
    }
    if hub_report_stale
        || dependency["stale"] == true
        || source["telemetry_stale"] == true
        || source["stale"] == true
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
        return if loaded {
            Signal::Loaded
        } else if source["enabled"] == true {
            Signal::Idle
        } else {
            Signal::Unknown
        };
    }
    if source["healthy"] == true {
        return Signal::Healthy;
    }
    if source["enabled"] == true {
        return Signal::Enabled;
    }
    Signal::Observed
}

fn scalar(locale: crate::settings::Locale, value: &Value) -> String {
    match value {
        Value::String(value) if !value.trim().is_empty() => {
            let mut result: String = value.chars().take(2048).collect();
            if value.chars().count() > 2048 {
                result.push('…');
            }
            result
        }
        Value::Bool(true) => translations::text(locale, "Yes").into(),
        Value::Bool(false) => translations::text(locale, "No").into(),
        Value::Number(value) => value.to_string(),
        _ => translations::text(locale, "Not reported").into(),
    }
}

fn measured(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
}

fn number(locale: crate::settings::Locale, value: &Value, unit: &str) -> String {
    if let Some(value) = value.as_u64() {
        return if unit.is_empty() {
            value.to_string()
        } else {
            format!("{value} {unit}")
        };
    }
    measured(value).map_or_else(
        || translations::text(locale, "Not reported").into(),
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
fn store_count(
    locale: crate::settings::Locale,
    snapshot: &Value,
    key: &str,
    field: &str,
) -> String {
    if snapshot[key]["healthy"] != true || snapshot["dependency_status"][key]["degraded"] == true {
        return translations::text(locale, "Unavailable").into();
    }
    number(locale, &snapshot[key][field], "")
}

fn field(ui: &mut egui::Ui, locale: crate::settings::Locale, label: &'static str, value: String) {
    ui.horizontal_wrapped(|ui| {
        ui.spacing_mut().item_spacing.x = 8.0;
        ui.label(
            egui::RichText::new(translations::text(locale, label))
                .size(12.0)
                .color(theme::muted(ui)),
        );
        ui.add(egui::Label::new(value).wrap());
    });
}

fn metric(ui: &mut egui::Ui, locale: crate::settings::Locale, label: &'static str, value: String) {
    ui.vertical(|ui| {
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, label))
                    .size(11.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        ui.add(egui::Label::new(theme::title(&value, 21.0)
            .color(theme::section_color(ui, 4))).wrap());
    });
}

fn card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: &Value,
    key: &str,
    signal: Signal,
    title: &'static str,
    description: &'static str,
    content: impl FnOnce(&mut egui::Ui),
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 8.0;
        ui.horizontal_wrapped(|ui| {
            ui.add(egui::Label::new(theme::title(translations::text(locale, title), 17.0)).wrap());
            theme::badge(ui, signal.label(locale), signal.color(ui));
        });
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, description))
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
                    egui::RichText::new(scalar(locale, &Value::String(reason.into())))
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

fn managed_vulkan_warning(profile: &Value, current: bool) -> Option<&'static str> {
    let runtime = &profile["llama_cpp"];
    // The managed status mode is a reported marker, not an inference receipt.
    if runtime["selected"] == true
        && runtime["online"] == true
        && runtime["mode"].as_str() == Some("Vulkan0")
    {
        return Some(if current {
            "Vulkan mode reported (not permitted)"
        } else {
            "Last reported Vulkan mode (not permitted)"
        });
    }
    // Expected Ollama settings are configuration, not an observed backend.
    if profile["expected"]["enable_vulkan"] == true {
        return Some(if current {
            "Vulkan enabled in expected settings (not permitted)"
        } else {
            "Last reported Vulkan setting (not permitted)"
        });
    }
    None
}

fn managed_profile_label(profile: &Value, current: bool) -> &'static str {
    if profile["enabled"] == false {
        return "Runtime disabled";
    }
    match (
        profile["managed"].as_bool(),
        profile["profile_verifiable"].as_bool(),
    ) {
        (Some(true), Some(true)) if managed_vulkan_warning(profile, current).is_some() => {
            if current { "Profile settings match" } else { "Last reported settings match" }
        }
        (Some(true), Some(true)) if current => "Profile verified",
        (Some(true), Some(true)) => "Last reported verified",
        (Some(true), Some(false)) => "Profile mismatch or unverified",
        (Some(true), None) => "Verification not reported",
        (Some(false), _) => "No Hub-owned Ollama process",
        (None, _) => "Ownership not reported",
    }
}

fn managed_profile_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: &Value,
    online: bool,
) {
    let signal = source_signal(Some(snapshot), "ollama_profile", online);
    card(
        ui,
        locale,
        snapshot,
        "ollama_profile",
        signal,
        "Managed Ollama profiles",
        "Process ownership and configuration verification reported by the Hub",
        |ui| {
            let data = &snapshot["ollama_profile"];
            if data.as_object().is_none_or(|value| value.is_empty()) {
                ui.small(translations::text(
                    locale,
                    "No managed profile observation was returned.",
                ));
                return;
            }
            let current = online
                && !matches!(
                    signal,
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
                    ui.label(theme::title(translations::text(locale, title), 16.0));
                    let label_key = managed_profile_label(profile, current);
                    let label = translations::text(locale, label_key);
                    let color = if label_key == "Profile verified" { theme::status_color(ui, Some(true)) }
                        else if label_key == "Profile mismatch or unverified" { ui.visuals().warn_fg_color }
                        else { theme::muted(ui) };
                    theme::badge(ui, label, color);
                    if let Some(warning) = managed_vulkan_warning(profile, current) {
                        theme::badge(
                            ui,
                            translations::text(locale, warning),
                            ui.visuals().warn_fg_color,
                        );
                    }
                    for (title, key) in [("Process name", "managed_name"), ("Process ID", "pid"), ("Endpoint", "url")] {
                        if !profile[key].is_null() {
                            field(ui, locale,  title, scalar(locale, &profile[key]));
                        }
                    }
                    if profile["managed"] == false && profile["enabled"] != false {
                        ui.small(translations::text(locale, "An external Ollama process or another backend may still be available."));
                    }
                    if profile["expected"].is_object() {
                        ui.collapsing(translations::text(locale, "Expected process settings"), |ui| {
                            for (label, key) in [
                                ("Parallel requests", "num_parallel"),
                                ("Loaded model limit", "max_loaded_models"),
                                ("Integrated GPU permitted", "allow_integrated_gpu"),
                                ("Vulkan enabled", "enable_vulkan"),
                                ("Flash attention", "flash_attention"),
                                ("KV cache type", "kv_cache_type"),
                                ("GPU overhead (bytes)", "gpu_overhead_bytes"),
                            ] {
                                field(ui, locale,  label, scalar(locale, &profile["expected"][key]));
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
                        locale,
                        "Active endpoint",
                        scalar(locale, &data["handoff"]["active_endpoint"]),
                    );
                    field(
                        ui,
                        locale,
                        "Handoffs",
                        number(locale, &data["handoff"]["count"], ""),
                    );
                    field(
                        ui,
                        locale,
                        "Unload failures",
                        number(locale, &data["handoff"]["unload_failures"], ""),
                    );
                });
                if data["handoff"]["last_error"]
                    .as_str()
                    .is_some_and(|value| !value.is_empty())
                {
                    field(
                        ui,
                        locale,
                        "Last handoff error",
                        scalar(locale, &data["handoff"]["last_error"]),
                    );
                }
            }
        },
    );
}

fn reported_runtime_value(
    locale: crate::settings::Locale,
    signal: Signal,
    value: String,
    present: bool,
) -> String {
    if !present {
        return translations::text(locale, "Not reported").into();
    }
    match signal {
        Signal::Loaded => value,
        Signal::Stale => format!("{}: {value}", translations::text(locale, "Last reported")),
        Signal::Unavailable => translations::text(locale, "Unavailable").into(),
        _ => translations::text(locale, "Not reported").into(),
    }
}

fn reported_runtime_number(
    locale: crate::settings::Locale,
    signal: Signal,
    value: &Value,
    unit: &str,
) -> String {
    reported_runtime_value(locale, signal, number(locale, value, unit),
                           value.as_u64().is_some_and(|value| value > 0))
}

fn static_sequence_label(
    locale: crate::settings::Locale,
    signal: Signal,
    pending: Option<bool>,
    width: Option<u64>,
) -> Option<String> {
    if pending.is_none() && width.is_none() {
        return None;
    }
    let (value, present) = match (pending, width) {
        (Some(true), None) => (translations::text(locale, "Awaiting static compilation").into(), true),
        (Some(false), Some(width)) if width > 0 => (format!("{width} {}", translations::text(locale, "tokens")), true),
        _ => (String::new(), false),
    };
    Some(reported_runtime_value(locale, signal, value, present))
}

/// The OpenVINO NPU wrapper is reported loaded before its deferred static
/// inference request exists. Neither state reports an on-disk compile-cache hit.
fn reported_npu_static_pending(data: &Value) -> Option<bool> {
    if data["loaded"] != true
        || data["active_backend"] != "openvino"
        || !data["active_device"].as_str().is_some_and(|device| {
            device.get(..3).is_some_and(|prefix| prefix.eq_ignore_ascii_case("NPU"))
        })
    {
        return None;
    }
    match (data["npu_static_compile_pending"].as_bool(), data.get("npu_static_sequence_length")) {
        (Some(true), Some(Value::Null)) => Some(true),
        (Some(false), Some(width)) if width.as_u64().is_some_and(|width| width > 0) => Some(false),
        _ => None,
    }
}

fn last_reported_value(locale: crate::settings::Locale, historical: bool, value: String) -> String {
    if historical && value != translations::text(locale, "Not reported") {
        format!("{}: {value}", translations::text(locale, "Last reported"))
    } else {
        value
    }
}

fn runtime_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: &Value,
    online: bool,
    key: &str,
    title: &'static str,
    description: &'static str,
) {
    let signal = source_signal(Some(snapshot), key, online);
    let data = &snapshot[key];
    let static_pending = reported_npu_static_pending(data);
    let card_signal = if signal == Signal::Loaded && static_pending == Some(true) {
        Signal::CompilePending
    } else {
        signal
    };
    let observed = |value| last_reported_value(locale, signal == Signal::Stale, value);
    card(ui, locale, snapshot, key, card_signal, title, description, |ui| {
        ui.add(egui::Label::new(theme::title(scalar(locale, &data["model"]), 15.0)).wrap());
        ui.columns(2, |columns| {
            field(
                &mut columns[0],
                locale,
                "Enabled",
                scalar(locale, &data["enabled"]),
            );
            field(
                &mut columns[0],
                locale,
                "Active backend",
                reported_runtime_value(locale, signal, scalar(locale, &data["active_backend"]),
                                       data["active_backend"].as_str().is_some_and(|value| !value.trim().is_empty())),
            );
            field(
                &mut columns[0],
                locale,
                "Configured backend",
                scalar(locale, &data["backend"]),
            );
            field(
                &mut columns[1],
                locale,
                "Loaded",
                match signal {
                    Signal::Loaded | Signal::Stale if static_pending == Some(true) =>
                        reported_runtime_value(locale, signal, translations::text(locale, "Model wrapper loaded").into(), true),
                    Signal::Stale | Signal::Unavailable => reported_runtime_value(
                        locale, signal, scalar(locale, &data["loaded"]), data["loaded"].is_boolean()),
                    Signal::Warming | Signal::Unknown | Signal::NotLoaded =>
                        translations::text(locale, "Not reported").into(),
                    _ => scalar(locale, &data["loaded"]),
                },
            );
            field(
                &mut columns[1],
                locale,
                "Active device",
                reported_runtime_value(locale, signal, scalar(locale, &data["active_device"]),
                                       data["active_device"].as_str().is_some_and(|value| !value.trim().is_empty())),
            );
            field(
                &mut columns[1],
                locale,
                "Configured device",
                scalar(locale, &data["device"]),
            );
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
                        egui::RichText::new(format!(
                            "{}: {}",
                            translations::text(locale, label),
                            scalar(locale, &data[key])
                        ))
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
                locale,
                "Reused this run",
                observed(number(locale, &data["cache_hits_runtime"], "")),
            );
            metric(
                &mut columns[1],
                locale,
                "Computed this run",
                observed(number(locale, &data["computed_runtime"], "")),
            );
        });
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 24.0;
            field(ui, locale, "Configured batch", number(locale, &data["batch_size"], ""));
            field(ui, locale, "Configured input limit", number(
                locale,
                &data[if key == "embeddings" { "max_seq_length" } else { "max_length" }],
                translations::text(locale, "tokens"),
            ));
            if key == "embeddings" {
                field(ui, locale, "Reported input limit", reported_runtime_number(
                    locale, signal, &data["effective_max_seq_length"], translations::text(locale, "tokens"),
                ));
            } else {
                field(ui, locale, "Reported batch", reported_runtime_number(
                    locale, signal, &data["effective_batch_size"], "",
                ));
            }
            if let Some(shape) = static_sequence_label(
                locale, signal, data["npu_static_compile_pending"].as_bool(),
                data["npu_static_sequence_length"].as_u64(),
            ) {
                field(ui, locale, "NPU static sequence", shape);
            }
        });
        if data["cache_enabled"].is_boolean() {
            field(
                ui,
                locale,
                "Persistent result cache",
                if data["cache_enabled"] == true {
                    translations::text(locale, "Enabled").into()
                } else {
                    translations::text(locale, "Disabled").into()
                },
            );
        }
        if signal == Signal::Loaded && static_pending.is_some() {
            ui.small(translations::text(locale, "Compiled-program cache readiness is not reported."));
        }
        if key == "embeddings" && data.get("batch_deduplicated_runtime").is_some() {
            field(
                ui,
                locale,
                "Batch duplicates reused",
                observed(number(locale, &data["batch_deduplicated_runtime"], "")),
            );
        }
        if data["priority_gate"].is_object() {
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().item_spacing.x = 24.0;
                field(
                    ui,
                    locale,
                    "CPU batch active",
                    observed(scalar(locale, &data["priority_gate"]["active"])),
                );
                field(
                    ui,
                    locale,
                    "Interactive requests waiting",
                    observed(number(locale, &data["priority_gate"]["foreground_waiters"], "")),
                );
            });
        }
    });
}

// The unavailable backend snapshot uses zero placeholders. Shared-pool capacity
// also must not be paired with raw dedicated-aperture usage fields.
fn observed_memory_fields(snapshot: &Value) -> Option<(&Value, &Value, &Value, &Value)> {
    let data = &snapshot["vram_balancer"];
    if data["available"] != true
        || !matches!(
            source_signal(Some(snapshot), "vram_balancer", true),
            Signal::Observed | Signal::Healthy | Signal::Enabled
        )
        || measured(&data["vram_total_mb"]).is_none_or(|total| total <= 0.0)
    {
        return None;
    }
    let fields = match data["policy_measurement_basis"].as_str() {
        Some("dedicated_observed") => (
            &data["vram_used_mb"], &data["vram_available_mb"], &data["vram_used_pct"],
        ),
        Some("shared_unified_observed") => (
            &Value::Null, &Value::Null, &Value::Null,
        ),
        _ => return None,
    };
    Some((fields.0, &data["vram_total_mb"], fields.1, fields.2))
}

fn measured_vram_percent(snapshot: &Value) -> Option<f32> {
    measured(observed_memory_fields(snapshot)?.3)
        .filter(|value| *value <= 100.0)
        .map(|value| value as f32)
}

fn vram_card(ui: &mut egui::Ui, locale: crate::settings::Locale, snapshot: &Value, online: bool) {
    let signal = source_signal(Some(snapshot), "vram_balancer", online);
    // Stale telemetry can produce a *current* conservative policy. Only a
    // retained whole-Hub report makes the policy itself historical.
    let historical_policy = whole_hub_report_stale(snapshot, online);
    let policy_reported = snapshot["outcome_unknown"] != true
        && snapshot["snapshot_warming"] != true
        && snapshot["vram_balancer"]["outcome_unknown"] != true;
    let policy = |value| {
        if policy_reported { last_reported_value(locale, historical_policy, value) }
        else { translations::text(locale, "Not reported").into() }
    };
    card(
        ui,
        locale,
        snapshot,
        "vram_balancer",
        signal,
        "Memory & background work",
        "GPU measurements and the current scheduling policy",
        |ui| {
            let data = &snapshot["vram_balancer"];
            ui.horizontal_wrapped(|ui| {
                ui.add(
                    egui::Label::new(theme::title(scalar(locale, &data["gpu_name"]), 15.0)).wrap(),
                );
                field(
                    ui,
                    locale,
                    "Pressure",
                    policy(scalar(locale, &data["pressure_level"])),
                );
            });
            let observed = observed_memory_fields(snapshot).filter(|_| online);
            // The producer normalizes either pool's capacity into vram_total_mb.
            // Report the shared pool as such; it is not dedicated GPU memory.
            let shared_pool_reported = observed.is_some()
                && data["policy_measurement_basis"] == "shared_unified_observed";
            if let Some(percent) = measured_vram_percent(snapshot).filter(|_| online) {
                theme::meter(ui, percent / 100.0, Some(&format!(
                    "{percent:.1}% {}",
                    translations::text(locale, "measured GPU memory use")
                )), 280.0, theme::accent(ui));
            } else if shared_pool_reported {
                ui.small(translations::text(
                    locale,
                    "Shared/unified memory capacity is not dedicated VRAM. GPU-only usage is unavailable.",
                ));
            } else {
                ui.small(translations::text(
                    locale,
                    "A current GPU memory measurement is unavailable.",
                ));
            }
            let (used, total, available, _) = observed
                .unwrap_or((&Value::Null, &Value::Null, &Value::Null, &Value::Null));
            ui.horizontal_wrapped(|ui| {
                field(
                    ui,
                    locale,
                    "Reported used",
                    number(locale, used, "MB"),
                );
                field(
                    ui,
                    locale,
                    if shared_pool_reported { "Reported shared/unified pool total" } else { "Reported total" },
                    number(locale, total, "MB"),
                );
                field(
                    ui,
                    locale,
                    "Reported available",
                    number(locale, available, "MB"),
                );
            });
            ui.separator();
            let columns = if ui.available_width() >= 600.0 { 3 } else { 1 };
            ui.columns(columns, |columns| {
                let count = columns.len();
                metric(
                    &mut columns[0],
                    locale,
                    "Policy headroom",
                    policy(number(locale, &data["policy_headroom_mb"], "MB")),
                );
                metric(
                    &mut columns[1 % count],
                    locale,
                    "Context budget",
                    policy(number(locale, &data["dynamic_context_tokens"], "tokens")),
                );
                metric(
                    &mut columns[2 % count],
                    locale,
                    "Background throttled",
                    policy(scalar(locale, &data["throttle_background"])),
                );
            });
            field(
                ui,
                locale,
                "Policy measurement basis",
                match data["policy_measurement_basis"].as_str() {
                    Some("dedicated_observed") => {
                        translations::text(locale, "Measured dedicated GPU memory").into()
                    }
                    Some("shared_unified_observed") => {
                        translations::text(locale, "Measured shared or unified memory").into()
                    }
                    Some("inventory_only") => {
                        translations::text(locale, "Device inventory; usage is not measured").into()
                    }
                    Some("unmeasured") => translations::text(locale, "No live measurement").into(),
                    _ => scalar(locale, &data["policy_measurement_basis"]),
                },
            );
            if data["policy_pressure_is_derived"] == true {
                ui.small(translations::text(
                    locale,
                    "Policy pressure is derived; it can differ from measured memory use.",
                ));
            }
            if data["speculative_inference"].is_object() {
                let speculative = &data["speculative_inference"];
                ui.horizontal_wrapped(|ui| {
                    field(
                        ui,
                        locale,
                        "Speculative inference recommended",
                        policy(scalar(locale, &speculative["recommended"])),
                    );
                    field(
                        ui,
                        locale,
                        "Actually active",
                        policy(scalar(locale, &speculative["runtime_active"])),
                    );
                });
                for (label, key) in [("Draft model", "draft_model"), ("Target model", "target_model")] {
                    field(ui, locale, label, scalar(locale, &speculative[key]));
                }
                let reason = match speculative["recommendation_reason"].as_str() {
                    Some("pressure_recommends_speculation") => "Memory policy recommends a trial; runtime support is not verified.",
                    Some("pressure_does_not_recommend") => "Memory policy does not recommend speculation.",
                    Some("unconfigured") => "No model pair is configured.",
                    Some("model_size_unknown") => "Model sizes are not known.",
                    Some("draft_not_smaller_than_target") => "Draft model is not smaller than the target.",
                    Some("telemetry_unavailable") => "Memory telemetry is unavailable.",
                    _ => "Not reported",
                };
                field(ui, locale, "Recommendation reason", translations::text(locale, reason).into());
            }
            if data["pinned_model"].is_object() {
                field(
                    ui,
                    locale,
                    "Pinned model",
                    scalar(locale, &data["pinned_model"]["model"]),
                );
                field(
                    ui,
                    locale,
                    "Pin expires in",
                    policy(number(
                        locale,
                        &data["pinned_model"]["ttl_remaining_seconds"],
                        "seconds",
                    )),
                );
            }
        },
    );
}

fn optimization_cards(ui: &mut egui::Ui, locale: crate::settings::Locale, snapshot: &Value, online: bool) {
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
            let signal = source_signal(Some(snapshot), key, online);
            card(ui, locale, snapshot, key, signal, title, description, |ui| {
                let data = &snapshot[key];
                match key {
                    "autotune" => {
                        metric(
                            ui,
                            locale,
                            "Observed models",
                            data["models"].as_object().map_or_else(
                                || translations::text(locale, "Not reported").into(),
                                |models| models.len().to_string(),
                            ),
                        );
                        field(
                            ui,
                            locale,
                            "Samples before tuning",
                            number(locale, &data["min_samples"], ""),
                        );
                        field(
                            ui,
                            locale,
                            "Saved between runs",
                            scalar(locale, &data["persistence_enabled"]),
                        );
                    }
                    "learning" => ui.columns(2, |columns| {
                        metric(
                            &mut columns[0],
                            locale,
                            "Intents",
                            store_count(locale, snapshot, key, "intents"),
                        );
                        metric(
                            &mut columns[1],
                            locale,
                            "Projects",
                            store_count(locale, snapshot, key, "projects"),
                        );
                    }),
                    "evidence_store" => ui.columns(2, |columns| {
                        metric(
                            &mut columns[0],
                            locale,
                            "Evidence entries",
                            store_count(locale, snapshot, key, "entries"),
                        );
                        metric(
                            &mut columns[1],
                            locale,
                            "Reuse hits",
                            store_count(locale, snapshot, key, "hits"),
                        );
                    }),
                    "lossless_router" => {
                        ui.columns(2, |columns| {
                            metric(
                                &mut columns[0],
                                locale,
                                "Cache hits",
                                number(locale, &data["hits"], ""),
                            );
                            metric(
                                &mut columns[1],
                                locale,
                                "Cache misses",
                                number(locale, &data["misses"], ""),
                            );
                        });
                        field(
                            ui,
                            locale,
                            "Fallbacks",
                            number(locale, &data["fallbacks"], ""),
                        );
                    }
                    _ => unreachable!(),
                }
            });
            ui.add_space(12.0);
        }
    });
}

// Keep the full matching count, but borrow only the rows the UI can present.
// The default empty search needs neither a full scan nor per-name allocations.
fn matching_tuning_models<'a>(
    models: &'a serde_json::Map<String, Value>,
    query: &str,
) -> (usize, Vec<(&'a String, &'a Value)>) {
    let query = query.trim().to_lowercase();
    if query.is_empty() {
        return (models.len(), models.iter().take(MAX_MODEL_ROWS).collect());
    }
    let mut matching_count = 0;
    let mut visible = Vec::new();
    for (name, model) in models {
        if name.to_lowercase().contains(&query) {
            matching_count += 1;
            if visible.len() < MAX_MODEL_ROWS {
                visible.push((name, model));
            }
        }
    }
    (matching_count, visible)
}

fn tuning_models(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: &Value,
    query: &mut String,
) {
    theme::section_heading(
        ui,
        translations::text(locale, "Model observations"),
        translations::text(locale, "Smoothed timings from completed inference requests"),
    );
    ui.small(translations::text(locale, "These observations describe speed. They do not establish task quality or model capability."));
    let label = ui.label(translations::text(locale, "Find an observed model"));
    let response = ui
        .add(
            egui::TextEdit::singleline(query)
                .hint_text(translations::text(locale, "Model name…"))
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
        ui.small(translations::text(
            locale,
            "No model observations were reported.",
        ));
        return;
    };
    if models.is_empty() {
        ui.small(translations::text(
            locale,
            "No completed inference observations yet.",
        ));
        return;
    }
    let (matching_count, matches) = matching_tuning_models(models, query);
    let matching_count_text = matching_count.to_string();
    let reported_count = models.len().to_string();
    let summary = translations::text(locale, "{0} matching models · {1} reported")
        .replace("{0}", &matching_count_text)
        .replace("{1}", &reported_count);
    ui.small(summary);
    let minimum = measured(&snapshot["autotune"]["min_samples"]).filter(|value| *value >= 1.0);
    for (name, model) in &matches {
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
                        Some(true) => translations::text(locale, "Sample threshold reached"),
                        Some(false) => translations::text(locale, "Collecting samples"),
                        None => translations::text(locale, "Sample threshold unknown"),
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
                        field(ui, locale, label, number(locale, &model[key], unit));
                    }
                });
            });
        ui.add_space(6.0);
    }
    if matching_count == 0 {
        ui.small(translations::text(
            locale,
            "No observed model matches this search.",
        ));
    } else if matching_count > MAX_MODEL_ROWS {
        ui.small(format!(
            "{} {MAX_MODEL_ROWS} {}. {}",
            translations::text(locale, "Showing the first"),
            translations::text(locale, "matching models"),
            translations::text(locale, "Narrow the search to see others.")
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
                    ui.label(translations::text(
                        self.locale,
                        "Loading runtime observations…",
                    ));
                });
            } else {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "Runtime observations not loaded"),
                    translations::text(self.locale, "Refresh to read the Hub’s current status."),
                );
            }
            return;
        };
        let online = self.service != Some(false);
        if whole_hub_report_stale(snapshot, online) {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Last reported values · refresh when the Hub is available.",
                ),
            );
        } else if snapshot["snapshot_warming"] == true {
            ui.small(translations::text(
                self.locale,
                "The Hub is preparing its first status snapshot.",
            ));
        }
        let search = view == "Search runtimes";
        let tabs: &[&str] = if search {
            &["Embeddings", "GPU memory", "Managed profiles"]
        } else {
            &["Runtime tuning", "Model observations"]
        };
        let id = egui::Id::unique(("runtime_tab", self.scope_id, view));
        let mut selected = ctx.data_mut(|d| d.get_temp::<usize>(id)).unwrap_or_default();
        ui.horizontal_wrapped(|ui| {
            for (index, &title) in tabs.iter().enumerate() {
                let mut label = translations::text(self.locale, title).to_string();
                if search && index == 0 {
                    let state = source_signal(Some(snapshot), "embeddings", online);
                    if matches!(state, Signal::Failed | Signal::Unavailable | Signal::Disabled) {
                        label.push_str(" · ");
                        label.push_str(state.label(self.locale));
                    }
                }
                if theme::tab(ui, &label, selected == index).clicked() {
                    selected = index;
                    ctx.data_mut(|d| d.insert_temp(id, index));
                }
            }
        });
        ui.add_space(10.0);
        match (search, selected) {
            (true, 0) => runtime_card(
                ui, self.locale, snapshot, online, "embeddings", "Embeddings",
                "Turns indexed content and queries into search vectors",
            ),
            (true, 1) => vram_card(ui, self.locale, snapshot, online),
            (true, _) => managed_profile_card(ui, self.locale, snapshot, online),
            (false, 0) => optimization_cards(ui, self.locale, snapshot, online),
            (false, _) => {
                let query_id = egui::Id::unique(("optimization_model_search", self.scope_id));
                let mut query =
                    ctx.data_mut(|data| data.get_temp::<String>(query_id).unwrap_or_default());
                tuning_models(ui, self.locale, snapshot, &mut query);
                ctx.data_mut(|data| data.insert_temp(query_id, query));
            }
        }
        ui.add_space(10.0);
        let mut destination = None;
        ui.horizontal_wrapped(|ui| {
            for (title, target) in if view == "Search runtimes" {
                [
                    ("Index inventory", "Search workspaces"),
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
                    .add_enabled(
                        self.can_navigate(),
                        egui::Button::new(translations::text(self.locale, title)),
                    )
                    .clicked()
                {
                    destination = view_destination(target);
                }
            }
        });
        if let Some((page, view)) = destination {
            self.open_destination(ctx, page, view);
        }
    }
}

#[cfg(test)]
#[path = "model_runtimes_tests.rs"]
mod tests;
