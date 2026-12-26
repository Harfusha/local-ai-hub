//! Registered operation summaries. All changes remain in the owning project.
use super::*;
use std::collections::BTreeSet;

const LIMIT: i64 = 50;

pub(super) fn kind(view: &str) -> Option<&'static str> {
    match view {
        "Async jobs" => Some("async_jobs"),
        "Work orders" => Some("work_orders"),
        "Agent swarms" => Some("swarms"),
        _ => None,
    }
}

fn id_field(kind: &str) -> Option<&'static str> {
    match kind {
        "async_jobs" => Some("job_id"),
        "work_orders" => Some("work_id"),
        "swarms" => Some("swarm_id"),
        _ => None,
    }
}

fn revision(value: &Value) -> Option<&str> {
    value.as_str().filter(|s| {
        s.len() == 64
            && s.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    })
}

fn valid_page<'a>(value: &'a Value, kind: &str, offset: i64) -> Option<&'a [Value]> {
    let field = id_field(kind)?;
    if value["success"] != true
        || value["kind"] != kind
        || value["offset"] != offset
        || value["limit"] != LIMIT
        || value["outcome_unknown"] == true
    {
        return None;
    }
    let rows = value["items"].as_array()?;
    let total = value["total"].as_u64()?;
    let count = rows.len() as u64;
    if count > LIMIT as u64
        || value["returned_count"].as_u64()? != count
        || value["count"].as_u64()? != count
        || offset < 0
    {
        return None;
    }
    let more = (offset as u64).checked_add(count)? < total;
    if value["has_more"].as_bool()? != more || (more && count == 0) {
        return None;
    }
    let expected = (offset as u64).checked_add(count)?;
    let next = value["next_offset"].as_u64();
    if (more && expected <= 100_000 && next != Some(expected))
        || ((!more || expected > 100_000) && next.is_some())
    {
        return None;
    }
    revision(&value["scope"]["revision"])?;
    value["scope"]["partial"].as_bool()?;
    let mut ids = BTreeSet::new();
    for row in rows {
        let root = row["root"]
            .as_str()
            .filter(|s| !s.is_empty() && s.trim() == *s && !s.contains('\0'))?;
        if !std::path::Path::new(root).is_absolute() {
            return None;
        }
        let id = row[field]
            .as_str()
            .filter(|s| !s.is_empty() && s.len() <= 256 && s.trim() == *s)?;
        row["state"]
            .as_str()
            .filter(|s| !s.is_empty() && s.len() <= 32)?;
        if !ids.insert((root, id)) {
            return None;
        }
    }
    Some(rows)
}

fn tr(locale: settings::Locale, en: &'static str, cs: &'static str) -> &'static str {
    match locale {
        settings::Locale::Czech => cs,
        _ => en,
    }
}

impl Desktop {
    pub(super) fn refresh_global_operations(&mut self, ctx: &egui::Context) {
        let Some(kind) = kind(self.current()) else {
            return;
        };
        if !self.repo.trim().is_empty() {
            return;
        }
        if self.global_operation_kind != kind {
            self.global_operation_kind = kind.to_owned();
            self.global_operation_offset = 0;
            self.global_operation_revision = None;
        }
        self.submit(
            ctx,
            self.current().into(),
            request(
                "registered_operations",
                json!({"kind":kind, "offset":self.global_operation_offset, "limit":LIMIT}),
            ),
        );
    }

    pub(super) fn render_global_operations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let Some(kind) = kind(self.current()) else {
            return;
        };
        let locale = self.locale;
        let t = |en, cs| tr(locale, en, cs);
        ui.heading(t("Operations across projects", "Operace napříč projekty"));
        ui.small(t(
            "Read-only summaries. Open the owning project for details and actions.",
            "Přehled pouze pro čtení. Podrobnosti a akce otevřete ve vlastním projektu.",
        ));
        let busy = self.current_read_is_pending();
        if busy {
            ui.spinner();
            return;
        }
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == self.current() && self.global_operation_kind == kind);
        let rows = snapshot
            .and_then(|v| valid_page(v, kind, self.global_operation_offset))
            .filter(|_| {
                self.global_operation_revision.as_deref().is_none_or(|r| {
                    snapshot.and_then(|v| revision(&v["scope"]["revision"])) == Some(r)
                })
            });
        let Some(rows) = rows else {
            ui.label(t(
                "Inventory unavailable or scope changed.",
                "Přehled není dostupný nebo se změnil rozsah.",
            ));
            if ui.button(t("Refresh", "Obnovit")).clicked() && self.can_edit_context() {
                self.global_operation_offset = 0;
                self.global_operation_revision = None;
                self.refresh_global_operations(ctx);
            }
            return;
        };
        let snapshot = snapshot.expect("validated inventory");
        ui.label(format!("{}: {}", t("Total", "Celkem"), snapshot["total"]));
        if snapshot["scope"]["partial"] == true || snapshot["pagination_limited"] == true {
            ui.small(t("Results are incomplete.", "Výsledky jsou neúplné."));
        }
        if rows.is_empty() {
            ui.small(t(
                "No operations on this page.",
                "Na této stránce nejsou operace.",
            ));
        }
        let mut open = None;
        for row in rows {
            let root = row["root"].as_str().unwrap_or_default();
            let id = row[id_field(kind).unwrap()].as_str().unwrap_or_default();
            ui.separator();
            ui.horizontal_wrapped(|ui| {
                ui.strong(id);
                ui.label(row["state"].as_str().unwrap_or_default());
                if ui
                    .add_enabled(
                        self.can_navigate(),
                        egui::Button::new(t("Open project", "Otevřít projekt")),
                    )
                    .clicked()
                {
                    open = Some(root.to_owned());
                }
            });
            ui.small(root);
            if row["cancel_requested"] == true {
                ui.small(t("Cancellation requested", "Vyžádáno zrušení"));
            }
        }
        let next = snapshot["next_offset"].as_i64();
        let rev = revision(&snapshot["scope"]["revision"]).map(str::to_owned);
        let mut page = None;
        ui.horizontal_wrapped(|ui| {
            if ui.button(t("Refresh", "Obnovit")).clicked() {
                page = Some(0);
            }
            if self.global_operation_offset > 0 && ui.button(t("Previous", "Předchozí")).clicked()
            {
                page = Some((self.global_operation_offset - LIMIT).max(0));
            }
            if let Some(next) = next {
                if ui.button(t("Next", "Další")).clicked() {
                    page = Some(next);
                }
            }
        });
        if let Some(root) = open {
            self.open_project_view(ctx, root, self.current());
        } else if let Some(offset) = page {
            self.global_operation_offset = offset;
            self.global_operation_revision = if offset == 0 { None } else { rev };
            self.clear_response();
            self.refresh_global_operations(ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn global_operations_renders_owning_project_and_read_only_action() {
        fn collect(shape: &egui::Shape, text: &mut Vec<String>) {
            match shape {
                egui::Shape::Text(shape) => text.push(shape.galley.text().to_owned()),
                egui::Shape::Vec(shapes) => shapes.iter().for_each(|shape| collect(shape, text)),
                _ => {}
            }
        }
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.locale = settings::Locale::English;
        app.service = Some(true);
        app.repo.clear();
        (app.page, app.view) = view_destination("Async jobs").unwrap();
        app.global_operation_kind = "async_jobs".into();
        let root = std::env::temp_dir().join("project").to_string_lossy().into_owned();
        app.snapshot = Some(json!({"success":true,"kind":"async_jobs","offset":0,"limit":LIMIT,
            "count":1,"returned_count":1,"total":1,"has_more":false,"next_offset":null,
            "scope":{"revision":"a".repeat(64),"partial":false},
            "items":[{"root":root,"job_id":"fixture-job","state":"done"}]}));
        app.snapshot_view = "Async jobs".into();
        let mut frame = || crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1400.0, 900.0))),
            focused: true, ..Default::default()
        }, |ui| app.render_ui(ui));
        let _ = frame();
        let output = frame();
        let mut text = Vec::new();
        for shape in &output.shapes { collect(&shape.shape, &mut text); }
        for expected in ["Operations across projects", "fixture-job", "Open project"] {
            assert!(text.iter().any(|s| s == expected), "missing {expected} in {text:?}");
        }
    }

    #[test]
    fn registered_operation_pages_require_scope_and_valid_continuation() {
        let root = std::env::temp_dir()
            .join("project")
            .to_string_lossy()
            .into_owned();
        let value = json!({"success":true,"kind":"async_jobs","offset":0,"limit":LIMIT,
            "count":1,"returned_count":1,"total":1,"has_more":false,"next_offset":null,
            "scope":{"revision":"a".repeat(64),"partial":false},
            "items":[{"root":root,"job_id":"job","state":"done"}]});
        assert!(valid_page(&value, "async_jobs", 0).is_some());
        let mut wrong = value.clone();
        wrong["scope"]["revision"] = json!("invalid");
        assert!(valid_page(&wrong, "async_jobs", 0).is_none());
        assert!(valid_page(&value, "work_orders", 0).is_none());
        let mut wrong = value.clone();
        wrong["next_offset"] = json!(1);
        assert!(valid_page(&wrong, "async_jobs", 0).is_none());
    }
}
