use super::super::*;
use std::collections::BTreeSet;

#[path = "i18n/activity.rs"]
mod translations;

fn event_severity_label(locale: crate::settings::Locale, severity: &str) -> &str {
    match severity {
        "failure" => translations::text(locale, "Failures"),
        "warning" => translations::text(locale, "Warnings"),
        "success" => translations::text(locale, "Successful"),
        "info" => translations::text(locale, "Informational / result unreported"),
        _ => match locale {
            crate::settings::Locale::English => "Unknown",
            crate::settings::Locale::Czech => "Neznámé",
        },
    }
}

fn recent_event_title(locale: crate::settings::Locale, event: &Value) -> &'static str {
    let kind = event["kind"].as_str().unwrap_or_default();
    let event_type = event["event_type"].as_str().unwrap_or_default();
    let key = match kind {
        "session.initialized" => "Session started",
        "tool.completed" => "Tool completed",
        "tool.failed" => "Tool failed",
        "thread.started" => "Conversation started",
        "thread.status.changed" => "Conversation updated",
        "thread.token_usage.updated" => "Usage updated",
        kind if kind.starts_with("step_update.") => "Work updated",
        _ => match event_type {
            "http" => "Request completed",
            "request_start" => "Request started",
            "inference" => "Model response",
            "tool_accounting" => "Tool usage",
            "system" => "Hub activity",
            "error" => "Something went wrong",
            "stage" => "Processing step",
            "coordination" => "Coordination activity",
            _ => "Other activity",
        },
    };
    translations::text(locale, key)
}

fn recent_event_result(locale: crate::settings::Locale, event: &Value) -> &'static str {
    let status_failed = event["status_code"]
        .as_i64()
        .is_some_and(|status| status >= 400);
    let success = event["success"]
        .as_bool()
        .or_else(|| event["success"].as_i64().map(|value| value != 0));
    if status_failed || success == Some(false) {
        translations::text(locale, "Failed")
    } else if success == Some(true) {
        translations::text(locale, "Successful")
    } else {
        translations::text(locale, "Result not reported")
    }
}

fn recent_event_order(event: &Value) -> f64 {
    event["created_at"]
        .as_f64()
        .or_else(|| event["seq"].as_f64())
        .or_else(|| event["id"].as_f64())
        .unwrap_or(f64::NEG_INFINITY)
}

fn render_recent_activity(ui: &mut egui::Ui, app: &Desktop, snapshot: &Value) {
    theme::section_heading(
        ui,
        translations::text(app.locale, "Recent activity"),
        translations::text(app.locale, "Latest Hub events, newest first."),
    );

    if app
        .pending
        .as_ref()
        .is_some_and(|pending| pending.label == "Activity")
    {
        ui.small(translations::text(app.locale, "Updating recent activity…"));
    }

    if snapshot["success"] == false {
        ui.colored_label(
            ui.visuals().error_fg_color,
            translations::text(app.locale, "Recent activity could not be loaded."),
        );
        return;
    }
    let Some(events) = snapshot["events"].as_array() else {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(app.locale, "Recent activity data is incomplete."),
        );
        return;
    };
    if events.is_empty() {
        ui.label(translations::text(app.locale, "No recent activity yet."));
        return;
    }

    let mut ordered: Vec<_> = events.iter().collect();
    ordered.sort_by(|left, right| recent_event_order(right).total_cmp(&recent_event_order(left)));

    egui::Grid::new("activity_recent_events")
        .striped(true)
        .num_columns(3)
        .show(ui, |ui| {
            ui.strong(translations::text(app.locale, "Activity"));
            ui.strong(translations::text(app.locale, "Result"));
            ui.strong(translations::text(app.locale, "Duration"));
            ui.end_row();
            for (index, event) in ordered.into_iter().take(50).enumerate() {
                egui::CollapsingHeader::new(recent_event_title(app.locale, event))
                    .id_salt(("activity_recent_event", index))
                    .default_open(false)
                    .show(ui, |ui| {
                        ui.label(translations::text(app.locale, "Technical details"));
                        ui.code(event.to_string());
                    });
                ui.label(recent_event_result(app.locale, event));
                if let Some(duration) = event["duration_ms"].as_f64() {
                    ui.label(format!("{duration:.0} ms"));
                } else {
                    ui.label(translations::text(app.locale, "Not available"));
                }
                ui.end_row();
            }
        });
}

impl Desktop {
    pub(super) fn activity(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Activity" {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Home activity"),
                translations::text(self.locale, "Current Hub status and recent events."),
            );
            ui.horizontal_wrapped(|ui| {
                let refresh = translations::text(self.locale, "Refresh now");
                let response = if self.activity_follow {
                    ui.button(refresh)
                } else {
                    theme::primary_button(ui, refresh)
                };
                if response.clicked() {
                    self.activity_follow = false;
                    self.refresh(ctx);
                }
                if ui
                    .checkbox(
                        &mut self.activity_follow,
                        translations::text(self.locale, "Follow status and events while focused"),
                    )
                    .changed()
                    && self.activity_follow
                {
                    self.refresh(ctx);
                }
            });
            ui.small(translations::text(
                self.locale,
                "Live updates pause when this window loses focus.",
            ));
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Activity")
            {
                if snapshot["success"] == false {
                    ui.colored_label(
                        ui.visuals().error_fg_color,
                        translations::text(self.locale, "Activity status could not be loaded"),
                    );
                } else if snapshot.get("watch_status").is_some() {
                    summary::render_realtime_watch_status(
                        ui,
                        &snapshot["watch_status"],
                        self.locale,
                    );
                } else {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "Activity response did not include watch status.",
                        ),
                    );
                }
            } else {
                let loading = self
                    .pending
                    .as_ref()
                    .is_some_and(|pending| pending.label == "Activity");
                ui.label(translations::text(
                    self.locale,
                    if loading {
                        "Loading recent activity…"
                    } else {
                        "Recent activity has not been loaded."
                    },
                ));
                if !loading {
                    ui.small(translations::text(
                        self.locale,
                        "Refresh to load Hub status and recent events.",
                    ));
                }
            }
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Activity")
            {
                render_recent_activity(ui, self, snapshot);
            }
            if self.activity_reset_from.is_some() {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(self.locale, "The activity history was reset."),
                );
            }
            if self.activity_gap.is_some() {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(self.locale, "Some events are missing."),
                );
            }
            egui::CollapsingHeader::new(translations::text(self.locale, "Event details"))
            .id_salt("activity_stream_controls")
            .default_open(false)
            .show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    let label =
                        ui.label(translations::text(self.locale, "Resume after sequence"));
                    if ui
                        .add(egui::DragValue::new(&mut self.activity_after).range(0..=i64::MAX))
                        .labelled_by(label.id)
                        .changed()
                    {
                        self.activity_follow = false;
                        self.activity_events.clear();
                        self.activity_gap = None;
                        self.activity_reset_from = None;
                        self.snapshot = None;
                        self.snapshot_view.clear();
                        self.rows.clear();
                        self.visible.clear();
                    }
                });
                if let Some(snapshot) = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Activity")
                {
                    if snapshot["success"] == false && snapshot["error"].is_string() {
                        let error = inspector::sanitized_record(&snapshot["error"]);
                        if let Some(message) = error.as_str() {
                            ui.label(message);
                        }
                    }
                    ui.small(format!(
                        "{} {}–{} · {} {} · {} {}",
                        translations::text(self.locale, "Retained sequence"),
                        snapshot["oldest"],
                        snapshot["cursor"],
                        translations::text(self.locale, "current cursor"),
                        self.activity_after,
                        translations::text(self.locale, "local buffer limit"),
                        snapshot["desktop_event_buffer_limit"]
                    ));
                }
                if let Some(previous) = self.activity_reset_from {
                    ui.small(translations::text(self.locale, "Hub event sequence reset after {previous}; intervening process history is unavailable.").replace("{previous}", &previous.to_string()));
                }
                if let Some((first, last)) = self.activity_gap {
                    ui.small(translations::text(self.locale, "Activity feed gap: sequences {first}–{last} were skipped or are unavailable through this bounded feed.").replace("{first}", &first.to_string()).replace("{last}", &last.to_string()));
                }
            });
            return;
        }
        if self.current() == "Agent event stream" {
            let scope_ready = !self.repo.trim().is_empty() && !self.stream_id.trim().is_empty();
            theme::section_heading(
                ui,
                translations::text(self.locale, "Event stream"),
                translations::text(
                    self.locale,
                    "Read a recorded page or collect live activity for the selected stream.",
                ),
            );
            let label = ui.label(translations::text(
                self.locale,
                "Scoped agent event stream ID (repository root required)",
            ));
            if ui
                .text_edit_singleline(&mut self.stream_id)
                .labelled_by(label.id)
                .changed()
            {
                self.event_cursor = 0;
                self.event_kind_filter.clear();
                self.event_severity_filter.clear();
                self.event_source_filter.clear();
                self.clear_response();
            }
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Event severity"))
                    .selected_text(if self.event_severity_filter.is_empty() {
                        translations::text(self.locale, "All severities")
                    } else {
                        event_severity_label(self.locale, &self.event_severity_filter)
                    })
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("", translations::text(self.locale, "All severities")),
                            ("failure", translations::text(self.locale, "Failures")),
                            ("warning", translations::text(self.locale, "Warnings")),
                            ("success", translations::text(self.locale, "Successful")),
                            (
                                "info",
                                translations::text(
                                    self.locale,
                                    "Informational / result unreported",
                                ),
                            ),
                        ] {
                            ui.selectable_value(
                                &mut self.event_severity_filter,
                                value.to_owned(),
                                label,
                            );
                        }
                    });
                let label = ui.label(translations::text(self.locale, "Event source"));
                ui.text_edit_singleline(&mut self.event_source_filter)
                    .labelled_by(label.id);
            });
            let kinds: BTreeSet<String> = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Agent event stream")
                .and_then(|value| value["events"].as_array())
                .into_iter()
                .flatten()
                .filter_map(|event| event["kind"].as_str().map(str::to_owned))
                .collect();
            egui::ComboBox::from_label(translations::text(self.locale, "Event kind filter"))
                .selected_text(if self.event_kind_filter.is_empty() {
                    translations::text(self.locale, "All event kinds")
                } else {
                    &self.event_kind_filter
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(
                        &mut self.event_kind_filter,
                        String::new(),
                        translations::text(self.locale, "All event kinds"),
                    );
                    for kind in kinds {
                        ui.selectable_value(&mut self.event_kind_filter, kind.clone(), kind);
                    }
                });
            ui.small(translations::text(
                self.locale,
                "Filter by event kind; open a record for its full detail.",
            ));
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Resume after sequence"));
                if ui
                    .add(egui::DragValue::new(&mut self.event_cursor).range(0..=i64::MAX))
                    .labelled_by(label.id)
                    .changed()
                {
                    self.auto_live = false;
                    self.live_events.clear();
                }
                if ui
                    .add_enabled(
                        scope_ready,
                        egui::Button::new(translations::text(self.locale, "Read history page")),
                    )
                    .clicked()
                {
                    self.auto_live = false;
                    self.live_events.clear();
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        scope_ready,
                        egui::Button::new(translations::text(self.locale, "Collect live SSE (5 seconds)")),
                    )
                    .clicked()
                {
                    self.submit(ctx, "Agent event stream".into(), request("event_stream",
                        json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
                }
            });
            ui.small(translations::text(self.locale, "Retention gaps and cursor resets are reported in Raw fields. Live follow is opt-in, pauses when hidden or unfocused, and retains at most 500 records."));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recent_activity_titles_localize_known_kinds_and_hide_unknown_values() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            assert_eq!(
                recent_event_title(locale, &json!({"kind":"tool.completed"})),
                translations::text(locale, "Tool completed")
            );
            assert_eq!(
                recent_event_title(locale, &json!({"event_type":"http"})),
                translations::text(locale, "Request completed")
            );
            assert_eq!(
                recent_event_title(locale, &json!({"kind":"future-internal-event"})),
                translations::text(locale, "Other activity")
            );
            assert_ne!(
                recent_event_title(locale, &json!({"kind":"future-internal-event"})),
                "future-internal-event"
            );
        }
    }

    #[test]
    fn recent_activity_uses_numeric_live_timestamps_and_prefers_http_failure_status() {
        let newer = json!({"created_at":1_731_000_002.5,"seq":4});
        let older = json!({"created_at":1_731_000_001.5,"seq":5});
        assert!(recent_event_order(&newer) > recent_event_order(&older));
        assert_eq!(
            recent_event_order(&json!({"created_at":"2031-02-03T04:05:06Z","seq":6})),
            6.0
        );
        let locale = crate::settings::Locale::English;
        assert_eq!(
            recent_event_result(locale, &json!({"success":1,"status_code":200})),
            translations::text(locale, "Successful")
        );
        assert_eq!(
            recent_event_result(locale, &json!({"success":1,"status_code":503})),
            translations::text(locale, "Failed")
        );
        assert_eq!(
            recent_event_result(locale, &json!({"success":0,"status_code":503})),
            translations::text(locale, "Failed")
        );
    }

    #[test]
    fn recent_activity_feed_distinguishes_empty_incomplete_and_failed_states() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;

        let labels_for = |app: &Desktop, snapshot: Value| {
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| render_recent_activity(ui, app, &snapshot),
            );
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>()
        };

        assert!(labels_for(&app, json!({"success":true,"events":[]}))
            .contains(&"No recent activity yet.".into()));
        assert!(labels_for(&app, json!({"success":true}))
            .contains(&"Recent activity data is incomplete.".into()));
        assert!(labels_for(&app, json!({"success":false,"events":[]}))
            .contains(&"Recent activity could not be loaded.".into()));
    }

    #[test]
    fn event_severity_filter_labels_are_localized_without_changing_keys() {
        let locale = crate::settings::Locale::Czech;
        for (key, translation) in [
            ("failure", "Failures"),
            ("warning", "Warnings"),
            ("success", "Successful"),
            ("info", "Informational / result unreported"),
        ] {
            assert_eq!(
                event_severity_label(locale, key),
                translations::text(locale, translation)
            );
            assert_ne!(event_severity_label(locale, key), key);
        }
        for (locale, expected) in [
            (crate::settings::Locale::English, "Unknown"),
            (crate::settings::Locale::Czech, "Neznámé"),
        ] {
            assert_eq!(event_severity_label(locale, "custom-severity"), expected);
        }
    }

    #[test]
    fn event_severity_combo_localizes_selection_and_open_menu_in_both_locales() {
        for (locale, selected_key, selected_label, menu_labels) in [
            (
                crate::settings::Locale::English,
                "warning",
                "Warnings",
                [
                    "All severities",
                    "Failures",
                    "Warnings",
                    "Successful",
                    "Informational / result unreported",
                ],
            ),
            (
                crate::settings::Locale::Czech,
                "warning",
                "Varování",
                [
                    "Všechny závažnosti",
                    "Selhání",
                    "Varování",
                    "Úspěšné",
                    "Informativní / výsledek neuveden",
                ],
            ),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "/repo".into();
            app.stream_id = "stream".into();
            app.event_severity_filter = selected_key.into();
            (app.page, app.view) =
                crate::navigation::view_destination("Agent event stream").unwrap();

            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 800.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.activity(ui, &ctx),
                )
            };

            let initial = frame(&mut app, vec![]);
            let tree = initial.platform_output.accesskit_update.unwrap();
            let combo = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::ComboBox && node.value() == Some(selected_label)
                })
                .map(|(_, node)| node);
            let combo = combo.expect("Selected Event severity ComboBox should be accessible");
            assert!(
                combo.bounds().is_some(),
                "ComboBox should have visible bounds"
            );
            for key in [egui::Key::Tab, egui::Key::Tab, egui::Key::Enter] {
                let _ = frame(
                    &mut app,
                    vec![egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    }],
                );
            }
            let opened = frame(&mut app, vec![]);
            let nodes = opened.platform_output.accesskit_update.unwrap().nodes;
            for label in menu_labels {
                assert!(
                    nodes.iter().any(|(_, node)| node.label() == Some(label)),
                    "Open severity menu should expose {label:?}"
                );
            }
            assert_eq!(app.event_severity_filter, "warning");
        }
    }

    #[test]
    fn activity_controls_are_visible_on_open() {
        for (locale, refresh, follow, details_label, sequence) in [
            (
                crate::settings::Locale::English,
                "Refresh now",
                "Follow status and events while focused",
                "Event details",
                "Resume after sequence",
            ),
            (
                crate::settings::Locale::Czech,
                "Obnovit nyní",
                "Sledovat stav a události, když je okno aktivní",
                "Podrobnosti událostí",
                "Pokračovat po pořadovém čísle",
            ),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = crate::navigation::view_destination("Activity").unwrap();

            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.activity(ui, &ctx),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let details = nodes
                .iter()
                .find(|(_, node)| node.label() == Some(details_label))
                .and_then(|(_, node)| node.is_expanded());

            assert_eq!(
                details,
                Some(false),
                "technical details should start collapsed"
            );
            for label in [refresh, follow] {
                assert!(
                    nodes.iter().any(|(_, node)| node.label() == Some(label)),
                    "primary Activity control should be visible: {label}"
                );
            }
            assert!(
                !nodes.iter().any(|(_, node)| node.label() == Some(sequence)),
                "technical sequence position should stay inside collapsed details"
            );
        }
    }

    #[test]
    fn event_stream_reads_require_a_project_and_stream_id() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        (app.page, app.view) = crate::navigation::view_destination("Agent event stream").unwrap();
        app.repo.clear();
        app.stream_id.clear();

        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.activity(ui, &ctx),
            )
        };
        let _ = frame(&mut app);
        let tree = frame(&mut app).platform_output.accesskit_update.unwrap();
        for label in ["Read history page", "Collect live SSE (5 seconds)"] {
            let button = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                button.1.is_disabled(),
                "{label} needs project and stream scope"
            );
        }

        app.repo = "/repo".into();
        app.stream_id = "stream-1".into();
        let _ = frame(&mut app);
        let tree = frame(&mut app).platform_output.accesskit_update.unwrap();
        for label in ["Read history page", "Collect live SSE (5 seconds)"] {
            let button = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                !button.1.is_disabled(),
                "{label} needs an accepted project and stream"
            );
        }
    }
}
