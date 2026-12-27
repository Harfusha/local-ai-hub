//! Read-only aggregate navigation. No empty/fabricated root is dispatched to a scoped operation.
use super::*;
use std::collections::BTreeSet;

pub(super) fn plan_view(view: &str) -> bool {
    matches!(view, "Plans" | "Plan board" | "Plan execution")
}

const TEXT: &[(&str, &str)] = &[
    ("Plans across projects", "Plány napříč projekty"),
    ("Open a plan to view its current execution or board. Changes always belong to its own project.", "Otevřete plán pro aktuální průběh nebo nástěnku. Změny vždy patří jeho vlastnímu projektu."),
    ("Projects checked on this page", "Zkontrolované projekty na této stránce"),
    ("Registered projects", "Registrované projekty"),
    ("Plans on this page", "Plány na této stránce"),
    ("Project count unknown", "Neznámý počet projektů"),
    ("Unavailable projects", "Nedostupné projekty"),
    ("Excluded projects", "Vynechané projekty"),
    ("Projects not verified", "Neověřené projekty"),
    ("Invalid plans", "Neplatné plány"),
    ("Plan metadata only. Open a plan for verified execution details.", "Pouze údaje o plánech. Pro ověřené podrobnosti provádění otevřete plán."),
    ("Local registry snapshot. Hub is unavailable.", "Místní snímek registru. Hub není dostupný."),
    ("Results are incomplete.", "Výsledky nejsou úplné."),
    ("Project results incomplete.", "Výsledky projektu nejsou úplné."),
    ("No registered projects.", "Žádné registrované projekty."),
    ("No plans in this project.", "Projekt nemá žádné plány."),
    ("Project unavailable", "Projekt nedostupný"),
    ("Availability not confirmed", "Dostupnost nepotvrzena"),
    ("Catalog unavailable or scope not confirmed.", "Seznam plánů není dostupný nebo nelze ověřit jeho rozsah."),
    ("Showing previous plan catalog. Refresh to confirm current data.", "Zobrazen předchozí seznam plánů. Obnovte jej pro ověření aktuálních dat."),
    ("Loading plans…", "Načítají se plány…"),
    ("Load plans", "Načíst plány"),
    ("Refresh", "Obnovit"),
    ("First page", "První stránka"),
    ("Next projects", "Další projekty"),
    ("Next plans", "Další plány"),
    ("Open project", "Otevřít projekt"),
    ("Open plan execution", "Otevřít provádění plánu"),
    ("Open plan board", "Otevřít nástěnku plánu"),
    ("Draft", "Koncept"), ("Active", "Aktivní"), ("Paused", "Pozastaveno"),
    ("Completed", "Dokončeno"), ("Archived", "Archivováno"), ("Cancelled", "Zrušeno"),
    ("Unknown", "Neznámé"), ("Tasks", "Úlohy"),
    ("Plan catalog loaded", "Seznam plánů načten"),
];
fn tr(locale: settings::Locale, key: &'static str) -> &'static str {
    crate::i18n::text(locale, key, TEXT)
}

fn identity(value: &Value) -> Option<&str> {
    value.as_str().filter(|s| !s.is_empty() && s.trim() == *s && !s.contains('\0'))
}

fn actual_root(value: &Value) -> Option<&str> {
    identity(value).filter(|root| std::path::Path::new(root).is_absolute())
}

fn plan_identity(plan: &Value) -> Option<&str> {
    let id = identity(&plan["id"]).filter(|id| {
        let Some(suffix) = id.strip_prefix("plan_") else { return false; };
        let mut bytes = suffix.bytes();
        suffix.len() <= 80 && bytes.next().is_some_and(|b| b.is_ascii_alphanumeric())
            && bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    })?;
    registry_revision(&plan["file_revision"])?;
    plan["task_count"].as_u64()?;
    (plan["invalid"] != true).then_some(id)
}

fn registry_revision(value: &Value) -> Option<&str> {
    value.as_str().filter(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)))
}

// Matches MAX_REGISTRY_OFFSET in registered_project_snapshot.py.
const MAX_CATALOG_OFFSET: i64 = i32::MAX as i64;

fn valid_catalog_cursor(root: i64, plan: i64, registry: Option<&str>, revision: Option<&str>) -> bool {
    let valid_revision = |value: &str| value.len() == 64 && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    (0..=MAX_CATALOG_OFFSET).contains(&root) && (0..=MAX_CATALOG_OFFSET).contains(&plan) && (root == 0 && plan == 0 || registry.is_some_and(valid_revision))
        && (plan == 0 || revision.is_some_and(valid_revision))
}

fn plan_catalog_projects(value: &Value, offset: i64) -> Option<&Vec<Value>> {
    if value["success"] != true || value["scope"] != "all_projects"
        || value["root_offset"].as_i64() != Some(offset)
        || !value["partial"].is_boolean() || value["outcome_unknown"] == true {
        return None;
    }
    let registered = value["registered_count"].as_u64();
    let checked = value["checked_count"].as_u64()?;
    let page_size = value["page_root_count"].as_u64()?;
    let unavailable = value["unavailable_count"].as_u64()?;
    let excluded = value["excluded_count"].as_u64()?;
    let unknown = value["unknown_count"].as_u64()?;
    let rows = value["projects"].as_array()?;
    if value["registered_count"].is_null() {
        return (offset == 0 && value["registry_revision"].is_null() && checked == 0
            && rows.is_empty() && page_size == 0 && value["partial"] == true
            && value["next_root_offset"].is_null()).then_some(rows);
    }
    let registered = registered?;
    registry_revision(&value["registry_revision"])?;
    if checked > page_size || page_size > 32 || rows.len() as u64 > page_size
        || offset as u64 > registered || page_size > registered.saturating_sub(offset as u64)
        || unavailable > page_size || excluded > page_size || unknown > page_size
        || checked < rows.iter().filter(|row| row["state"] == "loaded").count() as u64 {
        return None;
    }
    let next_plan = value["next_plan_offset"].as_i64();
    let next_root = value["next_root_offset"].as_i64();
    let page_end = (offset as u64).checked_add(page_size)?;
    if next_plan.is_some_and(|n| n <= 0 || n > MAX_CATALOG_OFFSET)
        || next_plan.is_some() != registry_revision(&value["next_plan_revision"]).is_some()
        || (!value["next_plan_offset"].is_null() && next_plan.is_none())
        || (!value["next_plan_revision"].is_null() && next_plan.is_none())
        || (!value["next_root_offset"].is_null() && next_root.is_none())
        || next_plan.is_some() && next_root.is_none()
        || next_root.is_some_and(|next| next < offset || (next == offset && next_plan.is_none())
            || next > MAX_CATALOG_OFFSET || next as u64 >= registered || next as u64 > page_end)
        || next_plan.is_some() && (page_size == 0 || next_root.map(|n| n as u64) != page_end.checked_sub(1)) {
        return None;
    }
    let mut roots = BTreeSet::new();
    let mut plans_total = 0usize;
    for row in rows {
        if !matches!(row["state"].as_str(), Some("loaded" | "unavailable" | "unknown"))
            || !row["partial"].is_boolean()
            || !(row["has_more_plans"].is_boolean()
                || (row["state"] != "loaded" && row["partial"] == true && row["has_more_plans"].is_null()))
            || row["invalid_plan_count"].as_u64().is_none() {
            return None;
        }
        let plans = row["plans"].as_array()?;
        plans_total = plans_total.checked_add(plans.len())?;
        if plans.len() > 25 || (row["state"] != "loaded" && !plans.is_empty()) {
            return None;
        }
        if row["state"] == "loaded" && actual_root(&row["root"]).is_none() {
            return None;
        }
        if let Some(root) = actual_root(&row["root"]) {
            if !roots.insert(root) { return None; }
        }
        let mut ids = BTreeSet::new();
        for plan in plans {
            if !ids.insert(plan_identity(plan)?) { return None; }
        }
    }
    (plans_total <= 250).then_some(rows)
}

fn lifecycle_label(value: &Value) -> &'static str {
    match value.as_str() {
        Some("draft") => "Draft", Some("active") => "Active", Some("paused") => "Paused",
        Some("completed") => "Completed", Some("archived") => "Archived", Some("cancelled") => "Cancelled",
        _ => "Unknown",
    }
}

impl Desktop {
    pub(super) fn refresh_plan_catalog(&mut self, ctx: &egui::Context) {
        if self.repo.is_empty() && plan_view(self.current()) {
            if !valid_catalog_cursor(self.plan_offset, self.global_plan_item_offset,
                self.global_plan_registry_revision.as_deref(), self.global_plan_item_revision.as_deref()) {
                self.plan_offset = 0;
                self.global_plan_item_offset = 0;
                self.global_plan_item_revision = None;
                self.global_plan_registry_revision = None;
            }
            let mut args = if self.plan_offset > 0 || self.global_plan_item_offset > 0 {
                if let Some(revision) = &self.global_plan_registry_revision {
                    json!({"root_offset": self.plan_offset, "registry_revision": revision})
                } else {
                    self.plan_offset = 0;
                    json!({"root_offset": 0})
                }
            } else {
                json!({"root_offset": 0})
            };
            if self.global_plan_item_offset > 0 {
                if let Some(revision) = &self.global_plan_item_revision {
                    args["plan_offset"] = json!(self.global_plan_item_offset);
                    args["plan_revision"] = json!(revision);
                }
            }
            self.submit(ctx, self.current().into(), request("plan_catalog", args));
        }
    }

    pub(super) fn accept_plan_catalog(&mut self, label: &str, result: Result<Value, String>) {
        // receive() already fences exact scope, view generation, and newer read owners.
        if !self.repo.is_empty() || self.current() != label || !plan_view(label) { return; }
        self.response_error = None;
        match result {
            Ok(value) if plan_catalog_projects(&value, self.plan_offset).is_some()
                && ((self.plan_offset == 0 && self.global_plan_item_offset == 0)
                    || registry_revision(&value["registry_revision"]) == self.global_plan_registry_revision.as_deref())
                && (self.global_plan_item_offset == 0
                    || value["next_root_offset"].as_i64() != Some(self.plan_offset)
                    || (value["next_plan_offset"].as_i64().is_some_and(|next| next > self.global_plan_item_offset)
                        && registry_revision(&value["next_plan_revision"]) == self.global_plan_item_revision.as_deref())) => {
                self.global_plan_registry_revision = registry_revision(&value["registry_revision"]).map(str::to_owned);
                self.snapshot = Some(value);
                self.snapshot_view = label.to_owned();
                self.inventory_loaded_at = Some(Instant::now());
                self.status = tr(self.locale, "Plan catalog loaded").to_owned();
            }
            Ok(_) => {
                self.plan_offset = 0;
                self.global_plan_item_offset = 0;
                self.global_plan_item_revision = None;
                self.global_plan_registry_revision = None;
                self.response_error = Some(feedback::Failure::new(label, "Catalog unavailable or scope not confirmed."));
                self.status = tr(self.locale, "Catalog unavailable or scope not confirmed.").to_owned();
            }
            Err(error) => {
                // A failed/changed continuation must not be replayed as a new inventory.
                self.plan_offset = 0;
                self.global_plan_item_offset = 0;
                self.global_plan_item_revision = None;
                self.global_plan_registry_revision = None;
                self.response_error = Some(feedback::Failure::new(label, &error));
                self.status = tr(self.locale, "Catalog unavailable or scope not confirmed.").to_owned();
            }
        }
    }

    fn open_catalog_plan(&mut self, ctx: &egui::Context, root: String, id: String, target: &'static str) {
        if !self.can_navigate() || !self.repo.is_empty()
            || !matches!(target, "Plan execution" | "Plan board") { return; }
        self.request_workspace_transition(ctx, drafts::Transition::ProjectItem {
            root, destination: target, id,
        });
    }

    pub(super) fn render_plan_catalog(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let locale = self.locale;
        let t = |key| tr(locale, key);
        let current = self.current();
        let busy = self.current_read_is_pending();
        let enabled = self.can_edit_context() && !busy;
        ui.heading(t("Plans across projects"));
        ui.label(t("Open a plan to view its current execution or board. Changes always belong to its own project."));
        if let Some(error) = &self.response_error {
            if error.render(locale, ui, enabled) { self.refresh_plan_catalog(ctx); }
            if self.snapshot.as_ref().is_none_or(|_| self.snapshot_view != current) { return; }
            ui.small(t("Showing previous plan catalog. Refresh to confirm current data."));
        }
        if busy {
            ui.horizontal(|ui| { ui.spinner(); ui.label(t("Loading plans…")); });
            return;
        }
        let Some(snapshot) = self.snapshot.as_ref().filter(|_| self.snapshot_view == current) else {
            ui.label(t("Catalog unavailable or scope not confirmed."));
            if ui.add_enabled(enabled, egui::Button::new(t("Load plans"))).clicked() { self.refresh_plan_catalog(ctx); }
            return;
        };
        let snapshot_offset = snapshot["root_offset"].as_i64().unwrap_or(-1);
        let Some(projects) = plan_catalog_projects(snapshot, snapshot_offset) else {
            ui.label(t("Catalog unavailable or scope not confirmed."));
            return;
        };
        if snapshot["desktop_read_source"] == "local_registry_hub_unavailable" {
            ui.small(t("Local registry snapshot. Hub is unavailable."));
        }
        let checked = snapshot["checked_count"].as_u64().unwrap_or(0);
        let registered = snapshot["registered_count"].as_u64();
        let count: usize = projects.iter().filter_map(|row| row["plans"].as_array()).map(Vec::len).sum();
        let registered_text = registered.map(|n| n.to_string()).unwrap_or_else(|| t("Unknown").to_owned());
        ui.label(format!("{}: {checked} · {}: {registered_text} · {}: {count}", t("Projects checked on this page"), t("Registered projects"), t("Plans on this page")));
        ui.small(t("Plan metadata only. Open a plan for verified execution details."));
        if snapshot["partial"] == true { ui.small(t("Results are incomplete.")); }
        if registered == Some(0) { ui.label(t("No registered projects.")); }
        if registered.is_none() { ui.small(t("Project count unknown")); }
        for (key, label) in [("unavailable_count", "Unavailable projects"), ("excluded_count", "Excluded projects"), ("unknown_count", "Projects not verified")] {
            if let Some(n) = snapshot[key].as_u64().filter(|n| *n > 0) { ui.small(format!("{}: {n}", t(label))); }
        }
        let mut selected_project = None;
        let mut selected_plan = None;
        let next = snapshot["next_root_offset"].as_i64();
        let next_plan = snapshot["next_plan_offset"].as_i64();
        let next_plan_revision = registry_revision(&snapshot["next_plan_revision"]).map(str::to_owned);
        for project in projects {
            let root = actual_root(&project["root"]);
            let label = project["label"].as_str().filter(|s| !s.trim().is_empty()).or(root).unwrap_or(t("Unknown"));
            ui.separator();
            ui.horizontal_wrapped(|ui| {
                ui.strong(label);
                if project["state"] == "loaded" {
                    if let Some(root) = root {
                        if ui.add_enabled(enabled, egui::Button::new(t("Open project"))).clicked() {
                            selected_project = Some(root.to_owned());
                        }
                    }
                } else {
                    ui.small(t(if project["state"] == "unavailable" { "Project unavailable" } else { "Availability not confirmed" }));
                }
            });
            if let Some(root) = root { ui.small(root); }
            if project["partial"] == true || project["has_more_plans"] == true { ui.small(t("Project results incomplete.")); }
            if let Some(n) = project["invalid_plan_count"].as_u64().filter(|n| *n > 0) { ui.small(format!("{}: {n}", t("Invalid plans"))); }
            let Some(plans) = project["plans"].as_array() else { continue; };
            if project["state"] == "loaded" && plans.is_empty() && project["partial"] == false {
                ui.small(t("No plans in this project."));
            }
            for plan in plans {
                let (Some(root), Some(id)) = (root, plan_identity(plan)) else { continue; };
                ui.push_id((root,id), |ui| {
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(plan["title"].as_str().filter(|s| !s.trim().is_empty()).unwrap_or(id));
                        ui.small(t(lifecycle_label(&plan["lifecycle"])));
                        ui.small(format!("{}: {}", t("Tasks"), plan["task_count"].as_u64().unwrap_or(0)));
                        let target = if current == "Plan board" { "Plan board" } else { "Plan execution" };
                        if ui.add_enabled(enabled, egui::Button::new(t(if target == "Plan board" { "Open plan board" } else { "Open plan execution" }))).clicked() {
                            selected_plan = Some((root.to_owned(), id.to_owned(), target));
                        }
                    });
                    ui.small(id);
                });
            }
        }
        let mut page = None;
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(enabled, egui::Button::new(t("Refresh"))).clicked() {
                page = Some((self.plan_offset, self.global_plan_item_offset, self.global_plan_item_revision.clone()));
            }
            if self.response_error.is_some() { return; }
            if (self.plan_offset > 0 || self.global_plan_item_offset > 0) && ui.add_enabled(enabled, egui::Button::new(t("First page"))).clicked() { page = Some((0, 0, None)); }
            if let Some(next) = next {
                if ui.add_enabled(enabled, egui::Button::new(t(if next_plan.is_some() { "Next plans" } else { "Next projects" }))).clicked() {
                    page = Some((next, next_plan.unwrap_or(0), next_plan_revision));
                }
            }
        });
        if let Some((root,id,target)) = selected_plan { self.open_catalog_plan(ctx,root,id,target); }
        else if let Some(root) = selected_project { self.open_project_view(ctx,root,current); }
        else if let Some((offset, item_offset, item_revision)) = page {
            self.plan_offset = offset;
            self.global_plan_item_offset = item_offset;
            self.global_plan_item_revision = item_revision;
            if offset == 0 && item_offset == 0 { self.global_plan_registry_revision = None; }
            self.response_error = None;
            self.refresh_plan_catalog(ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn root(name: &str) -> String { std::env::temp_dir().join(name).to_string_lossy().into_owned() }
    fn catalog() -> Value {
        json!({"success":true,"scope":"all_projects","root_offset":0,"registered_count":3,"registry_revision":"a".repeat(64),"page_root_count":3,"checked_count":2,"unavailable_count":0,"excluded_count":0,"unknown_count":1,"partial":true,"next_root_offset":null,"projects":[
            {"root":root("a"),"label":"A","state":"loaded","partial":false,"has_more_plans":false,"invalid_plan_count":0,"plans":[{"id":"plan_same","title":"A plan","lifecycle":"active","task_count":1,"file_revision":"a".repeat(64)}]},
            {"root":root("b"),"label":"B","state":"loaded","partial":false,"has_more_plans":false,"invalid_plan_count":0,"plans":[{"id":"plan_same","title":"B plan","lifecycle":"draft","task_count":2,"file_revision":"b".repeat(64)}]},
            {"root":root("c"),"label":"C","state":"unknown","partial":true,"has_more_plans":false,"invalid_plan_count":0,"plans":[]}]})
    }
    fn continuation_catalog() -> Value {
        let mut value = catalog();
        value["page_root_count"] = json!(1);
        value["checked_count"] = json!(1);
        value["unknown_count"] = json!(0);
        value["projects"].as_array_mut().unwrap().truncate(1);
        value
    }
    #[test]
    fn catalog_checks_exact_scope_page_counts_and_owner_not_global_plan_id() {
        let value = catalog();
        assert_eq!(plan_catalog_projects(&value,0).unwrap().len(),3);
        assert!(plan_catalog_projects(&value,1).is_none());
        let mut wrong = value.clone(); wrong["scope"] = json!("repository");
        assert!(plan_catalog_projects(&wrong,0).is_none());
        wrong = value.clone(); wrong["projects"][2]["plans"] = value["projects"][0]["plans"].clone();
        assert!(plan_catalog_projects(&wrong,0).is_none());
        wrong = value.clone(); wrong["projects"][1]["root"] = value["projects"][0]["root"].clone();
        assert!(plan_catalog_projects(&wrong,0).is_none());
        wrong = value.clone(); wrong["checked_count"] = json!(4);
        assert!(plan_catalog_projects(&wrong,0).is_none());
        wrong = value.clone(); wrong["projects"][0]["plans"][0]["file_revision"] = Value::Null;
        assert!(plan_catalog_projects(&wrong,0).is_none());
    }
    #[test]
    fn catalog_rejects_malformed_plan_identity_and_revision() {
        let value = catalog();
        for id in ["same", "plan_", "plan_-bad", "plan_a/../../x", "plan_é"] {
            let mut wrong = value.clone();
            wrong["projects"][0]["plans"][0]["id"] = json!(id);
            assert!(plan_catalog_projects(&wrong, 0).is_none());
        }
        for revision in ["a1".to_owned(), "A".repeat(64), "g".repeat(64)] {
            let mut wrong = value.clone();
            wrong["projects"][0]["plans"][0]["file_revision"] = json!(revision);
            assert!(plan_catalog_projects(&wrong, 0).is_none());
        }
    }
    #[test]
    fn global_catalog_accepts_fenced_same_root_plan_continuation() {
        let mut value = continuation_catalog();
        value["next_root_offset"] = json!(0);
        value["next_plan_offset"] = json!(25);
        value["next_plan_revision"] = json!("b".repeat(64));
        assert!(plan_catalog_projects(&value, 0).is_some());
        value["next_plan_offset"] = json!(4097);
        assert!(plan_catalog_projects(&value, 0).is_some());
        let revision = "b".repeat(64);
        assert!(valid_catalog_cursor(10001, 4097, Some(&revision), Some(&revision)));
        assert!(!valid_catalog_cursor(MAX_CATALOG_OFFSET + 1, 0, Some(&revision), None));
        let mut skipped = value.clone();
        skipped["next_root_offset"] = json!(2);
        assert!(plan_catalog_projects(&skipped, 0).is_none());
        let mut wrong_owner = value.clone();
        wrong_owner["page_root_count"] = json!(2);
        assert!(plan_catalog_projects(&wrong_owner, 0).is_none());
        value["next_plan_revision"] = Value::Null;
        assert!(plan_catalog_projects(&value, 0).is_none());
    }

    #[test]
    fn plan_continuation_must_advance_with_the_same_revision() {
        for (next, revision, accepted) in [(26, "b", true), (25, "b", false),
                                          (24, "b", false), (26, "c", false)] {
            let mut app = Desktop::ready_for_test();
            app.repo.clear();
            (app.page, app.view) = view_destination("Plans").unwrap();
            app.plan_offset = 0;
            app.global_plan_item_offset = 25;
            app.global_plan_registry_revision = Some("a".repeat(64));
            app.global_plan_item_revision = Some("b".repeat(64));
            let mut value = continuation_catalog();
            value["next_root_offset"] = json!(0);
            value["next_plan_offset"] = json!(next);
            value["next_plan_revision"] = json!(revision.repeat(64));
            app.accept_plan_catalog("Plans", Ok(value));
            assert_eq!(app.response_error.is_none(), accepted);
        }
    }
    #[test]
    fn catalog_accepts_unknown_continuation_only_for_partial_unloaded_rows() {
        let mut value = catalog();
        value["projects"][2]["has_more_plans"] = Value::Null;
        assert!(plan_catalog_projects(&value, 0).is_some());
        value["projects"][0]["has_more_plans"] = Value::Null;
        assert!(plan_catalog_projects(&value, 0).is_none());
        value["projects"][0]["has_more_plans"] = json!(false);
        value["projects"][2]["partial"] = json!(false);
        assert!(plan_catalog_projects(&value, 0).is_none());
    }
    #[test]
    fn failed_catalog_refresh_retains_previous_page() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.snapshot = Some(catalog());
        app.snapshot_view = "Plans".into();
        app.plan_offset = 2;
        app.accept_plan_catalog("Plans", Err("offline".into()));
        assert!(app.response_error.is_some());
        assert_eq!(app.snapshot.as_ref().unwrap()["projects"][0]["label"], "A");
        assert_eq!(app.plan_offset, 0);
        assert!(plan_catalog_projects(app.snapshot.as_ref().unwrap(), 0).is_some());
    }

    #[test]
    fn global_catalog_next_plans_click_sends_fenced_read() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = settings::Locale::English;
        app.service = Some(true);
        app.repo.clear();
        (app.page, app.view) = view_destination("Plans").unwrap();
        let mut value = continuation_catalog();
        value["next_root_offset"] = json!(0);
        value["next_plan_offset"] = json!(25);
        value["next_plan_revision"] = json!("b".repeat(64));
        app.accept_plan_catalog("Plans", Ok(value));
        fn frame(app: &mut Desktop, ctx: &egui::Context, events: Vec<egui::Event>) -> egui::FullOutput {
            crate::run_ui_frame(ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1400.0, 900.0))),
                focused: true, events, ..Default::default()
            }, |ui| app.render_ui(ui))
        }
        let _ = frame(&mut app, &ctx, vec![]);
        let output = frame(&mut app, &ctx, vec![]);
        let bounds = output.platform_output.accesskit_update.unwrap().nodes.into_iter()
            .find(|(_, node)| node.role() == egui::accesskit::Role::Button && node.label() == Some("Next plans"))
            .and_then(|(_, node)| node.bounds()).expect("Next plans button");
        let pos = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32, ((bounds.y0 + bounds.y1) / 2.0) as f32);
        for pressed in [true, false] {
            let _ = frame(&mut app, &ctx, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.global_plan_item_offset, 25);
        let expected = request("plan_catalog", json!({"root_offset": 0, "registry_revision": "a".repeat(64),
            "plan_offset": 25, "plan_revision": "b".repeat(64)}));
        let operation = app.operations.last().expect("catalog read");
        assert_eq!(operation.key, request_operation_key(&expected).0);
        assert!(!operation.mutating);
        let mut changed = catalog();
        changed["registry_revision"] = json!("c".repeat(64));
        app.accept_plan_catalog("Plans", Ok(changed));
        assert!(app.response_error.is_some());
        assert_eq!(app.global_plan_item_offset, 0);
    }

    #[test]
    fn global_catalog_renders_project_plan_and_open_action() {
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
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.snapshot = Some(catalog());
        app.snapshot_view = "Plans".into();
        let mut frame = || crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1400.0, 900.0))),
            focused: true, ..Default::default()
        }, |ui| app.render_ui(ui));
        let _ = frame();
        let output = frame();
        let mut text = Vec::new();
        for shape in &output.shapes { collect(&shape.shape, &mut text); }
        for expected in ["Plans across projects", "A plan", "B plan", "Open plan execution"] {
            assert!(text.iter().any(|s| s == expected), "missing {expected} in {text:?}");
        }
    }
    #[test]
    fn global_plan_row_switches_to_exact_owner_and_plan_in_one_read() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo.clear();
        (app.page,app.view) = view_destination("Plan execution").unwrap();
        app.open_catalog_plan(&ctx,root("b"),"same".to_owned(),"Plan execution");
        assert_eq!(app.repo,root("b"));
        assert_eq!(app.plan_execution_id,"same");
        assert_eq!(app.current(),"Plan execution");
        assert_eq!(app.operations.len(),1);
        assert_eq!(app.operations[0].conflict_scope,root("b"));
    }
}
