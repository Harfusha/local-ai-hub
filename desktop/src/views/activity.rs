use super::super::*;
use std::collections::BTreeSet;

impl Desktop {
    pub(super) fn activity(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Activity" {
            let follow_label = if self.activity_follow {
                "Following"
            } else {
                "Paused"
            };
            egui::CollapsingHeader::new(format!(
                "Home activity · {follow_label} · {} events retained",
                self.activity_events.len()
            ))
            .id_salt("activity_stream_controls")
            .default_open(false)
            .show(ui, |ui| {
                ui.small(
                    "Live updates pause when this window loses focus.",
                );
                ui.horizontal_wrapped(|ui| {
                    ui.label("Resume after sequence");
                    if ui
                        .add(egui::DragValue::new(&mut self.activity_after).range(0..=i64::MAX))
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
                    if ui.button("Refresh status / replay events").clicked() {
                        self.activity_follow = false;
                        self.refresh(ctx);
                    }
                    if ui
                        .checkbox(
                            &mut self.activity_follow,
                            "Follow status and events while focused",
                        )
                        .changed()
                        && self.activity_follow
                    {
                        self.refresh(ctx);
                    }
                });
                if let Some(snapshot) = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Activity")
                {
                    if snapshot["success"] == false {
                        ui.colored_label(
                            ui.visuals().error_fg_color,
                            snapshot["error"]
                                .as_str()
                                .unwrap_or("Activity status could not be loaded"),
                        );
                    } else if snapshot.get("watch_status").is_some() {
                        summary::render_realtime_watch_status(ui, &snapshot["watch_status"]);
                    } else {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            "Activity response did not include watch status.",
                        );
                    }
                } else {
                    theme::empty_state(
                        ui,
                        "Status has not been loaded for this view yet.",
                        "Refresh to load Hub status and recent events.",
                    );
                }
                if let Some(previous) = self.activity_reset_from {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        format!("Hub event sequence reset after {previous}; intervening process history is unavailable."));
                }
                if let Some((first, last)) = self.activity_gap {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        format!("Activity feed gap: sequences {first}–{last} were skipped or are unavailable through this bounded feed."));
                }
                if let Some(snapshot) = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Activity")
                {
                    ui.small(format!(
                        "Retained sequence {}–{} · current cursor {} · local buffer limit {}",
                        snapshot["oldest"],
                        snapshot["cursor"],
                        self.activity_after,
                        snapshot["desktop_event_buffer_limit"]
                    ));
                }
            });
            return;
        }
        if self.current() == "Agent event stream" {
            theme::section_heading(
                ui,
                "Event stream",
                "Read a recorded page or collect live activity for the selected stream.",
            );
            let label = ui.label("Scoped agent event stream ID (repository root required)");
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
                egui::ComboBox::from_label("Event severity")
                    .selected_text(if self.event_severity_filter.is_empty() {
                        "All severities"
                    } else {
                        &self.event_severity_filter
                    })
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("", "All severities"),
                            ("failure", "Failures"),
                            ("warning", "Warnings"),
                            ("success", "Successful"),
                            ("info", "Informational / result unreported"),
                        ] {
                            ui.selectable_value(
                                &mut self.event_severity_filter,
                                value.to_owned(),
                                label,
                            );
                        }
                    });
                let label = ui.label("Event source");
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
            egui::ComboBox::from_label("Event kind filter")
                .selected_text(if self.event_kind_filter.is_empty() {
                    "All event kinds"
                } else {
                    &self.event_kind_filter
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(
                        &mut self.event_kind_filter,
                        String::new(),
                        "All event kinds",
                    );
                    for kind in kinds {
                        ui.selectable_value(&mut self.event_kind_filter, kind.clone(), kind);
                    }
                });
            ui.small("Filter by event kind; open a record for its full detail.");
            ui.horizontal_wrapped(|ui| {
                ui.label("Resume after sequence");
                if ui.add(egui::DragValue::new(&mut self.event_cursor).range(0..=i64::MAX)).changed() { self.auto_live = false; self.live_events.clear(); }
                if ui.button("Read history page").clicked() { self.auto_live = false; self.live_events.clear(); self.refresh(ctx); }
                if ui.button("Collect live SSE (5 seconds)").clicked() {
                    self.submit(ctx, "Agent event stream".into(), request("event_stream",
                        json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
                }
            });
            ui.small("Retention gaps and cursor resets are reported in Raw fields. Live follow is opt-in, pauses when hidden or unfocused, and retains at most 500 records.");
        }
    }
}
