use super::super::*;
use std::collections::BTreeSet;

impl Desktop {
    pub(super) fn activity(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Agent event stream" {
            ui.label("Scoped agent event stream ID (repository root required)");
            if ui.text_edit_singleline(&mut self.stream_id).changed() {
                self.event_cursor = 0;
                self.event_kind_filter.clear();
                self.clear_response();
            }
            let kinds: BTreeSet<String> = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Agent event stream")
                .and_then(|value| value["events"].as_array())
                .into_iter()
                .flatten()
                .filter_map(|event| event["kind"].as_str().map(str::to_owned))
                .collect();
            egui::ComboBox::from_id_salt("event_kind_filter")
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
