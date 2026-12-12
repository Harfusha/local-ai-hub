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
                theme::empty_state(
                    ui,
                    translations::text(
                        self.locale,
                        "Status has not been loaded for this view yet.",
                    ),
                    translations::text(
                        self.locale,
                        "Refresh to load Hub status and recent events.",
                    ),
                );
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
