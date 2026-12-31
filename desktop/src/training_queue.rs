//! Explicit, revision-fenced controls for idle teacher queue entries.
use crate::settings::Locale;
use serde_json::{json, Value};

fn label(locale: Locale, en: &'static str, cs: &'static str) -> &'static str {
    if locale == Locale::Czech { cs } else { en }
}

fn list_request(offset: u64) -> Value {
    super::request("model_manage", json!({
        "action": "teacher_queue", "confirmed": true, "queue_action": "list", "offset": offset
    }))
}

fn control_request(id: &str, revision: u64, operation: &str) -> Option<Value> {
    if id.len() != 32 || !id.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
        || !matches!(operation, "pause" | "resume" | "cancel" | "requeue") {
        return None;
    }
    Some(super::request("model_manage", json!({
        "action": "teacher_queue", "confirmed": true, "queue_action": "control",
        "queue_id": id, "expected_revision": revision, "operation": operation, "confirm": operation
    })))
}

pub(super) fn controls(ui: &mut egui::Ui, snapshot: &Value, locale: Locale) -> Option<Value> {
    let mut request = None;
    ui.collapsing(label(locale, "Teacher queue controls", "Ovládání fronty učitele"), |ui| {
        let page = &snapshot["teacher_queue_page"];
        let offset = page["offset"].as_u64().unwrap_or(0);
        ui.small(label(locale, "Only idle jobs can be changed. Refresh after an uncertain result.",
            "Měnit lze jen neaktivní úlohy. Po nejasném výsledku obnovte seznam."));
        ui.horizontal(|ui| {
            if ui.button(label(locale, "Refresh queue", "Obnovit frontu")).clicked() {
                request = Some(list_request(0));
            }
            if page["success"] == true {
                if ui.add_enabled(offset >= 25, egui::Button::new(label(locale, "Previous", "Předchozí"))).clicked() {
                    request = Some(list_request(offset.saturating_sub(25)));
                }
                if ui.add_enabled(page["count"].as_u64() == Some(25), egui::Button::new(label(locale, "Next", "Další"))).clicked() {
                    request = Some(list_request(offset.saturating_add(25).min(1_000_000)));
                }
            }
        });
        if let Some(message) = snapshot.get("teacher_queue_result") {
            ui.label(if message["success"] == true {
                label(locale, "Control applied. Refresh queue to reload revisions.", "Změna provedena. Obnovte frontu pro nové revize.")
            } else {
                label(locale, "Control failed or outcome is unknown. Refresh before retrying.", "Změna selhala nebo výsledek není znám. Před opakováním obnovte frontu.")
            });
        }
        if let Some(jobs) = page["jobs"].as_array() {
            for job in jobs {
                let Some(id) = job["queue_id"].as_str() else { continue };
                let Some(revision) = job["revision"].as_u64() else { continue };
                let status = job["status"].as_str().unwrap_or("");
                ui.separator();
                ui.label(format!("{} · {} · {} · r{revision}", job["task"].as_str().unwrap_or("?"), status, id));
                let operations: &[&str] = match status {
                    "queued" => &["pause", "cancel"],
                    "paused" => &["resume", "cancel"],
                    "abstained" => &["requeue", "cancel"],
                    _ => &[],
                };
                for &operation in operations {
                    let confirm_id = egui::Id::new(("teacher_queue_confirm", id, revision, operation));
                    let mut confirmed = ui.ctx().data(|d| d.get_temp::<bool>(confirm_id)).unwrap_or(false);
                    ui.horizontal(|ui| {
                        ui.checkbox(&mut confirmed, operation);
                        if ui.add_enabled(confirmed, egui::Button::new(label(locale, "Apply", "Provést"))).clicked() {
                            request = control_request(id, revision, operation);
                            confirmed = false;
                        }
                    });
                    ui.ctx().data_mut(|d| d.insert_temp(confirm_id, confirmed));
                }
            }
        }
    });
    request
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn requests_are_bounded_and_revision_bound() {
        assert_eq!(list_request(25)["args"]["offset"], 25);
        let id = "a".repeat(32);
        let request = control_request(&id, 4, "pause").unwrap();
        assert_eq!(request["args"]["expected_revision"], 4);
        assert_eq!(request["args"]["confirm"], "pause");
        assert!(control_request("../bad", 4, "pause").is_none());
        assert!(control_request(&id, 4, "run").is_none());
    }
}
