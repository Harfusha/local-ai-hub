//! Registered operation summaries. All changes remain in the owning project.
use super::*;
use std::collections::BTreeSet;

const LIMIT: i64 = 50;
const MAX_OFFSET: u64 = i32::MAX as u64;

fn operation_page_args(kind: &str, offset: i64, scope_revision: Option<&str>,
                       scope: Option<&(i64, Option<i64>, String)>) -> Value {
    let mut args = json!({"kind":kind, "offset":offset, "limit":LIMIT});
    if let Some(revision) = scope_revision {
        args["scope_revision"] = json!(revision);
    }
    if let Some((start, end, registry)) = scope {
        args["scope_offset"] = json!(start);
        args["registry_revision"] = json!(registry);
        if let Some(end) = end { args["scope_end"] = json!(end); }
    }
    args
}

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

fn page_total(value: &Value) -> Option<u64> {
    if let Some(total) = value["total"].as_u64() {
        return Some(total);
    }
    if value["total"].is_null()
        && value["total_complete"] == false
        && value["scope"]["partial"] == true
    {
        return value["known_total"].as_u64();
    }
    None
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
    let total = page_total(value)?;
    let count = rows.len() as u64;
    if count > LIMIT as u64
        || value["returned_count"].as_u64()? != count
        || value["count"].as_u64()? != count
        || offset < 0
    {
        return None;
    }
    let expected = (offset as u64).checked_add(count)?;
    if expected > total {
        return None;
    }
    let more = expected < total;
    if value["has_more"].as_bool()? != more || (more && count == 0) {
        return None;
    }
    let next = value["next_offset"].as_u64();
    if !value["next_offset"].is_null() && next.is_none() {
        return None;
    }
    if (more && expected <= MAX_OFFSET && next != Some(expected))
        || ((!more || expected > MAX_OFFSET) && next.is_some())
    {
        return None;
    }
    revision(&value["scope"]["revision"])?;
    value["scope"]["partial"].as_bool()?;
    let valid_identity = |s: &str, max: usize| {
        !s.is_empty() && s.trim() == s && s.chars().count() <= max
            && !s.chars().any(|c| c < ' ')
    };
    let mut ids = BTreeSet::new();
    for row in rows {
        let root = row["root"].as_str().filter(|s| valid_identity(s, 4096))?;
        if !std::path::Path::new(root).is_absolute() {
            return None;
        }
        let id = row[field].as_str().filter(|s| valid_identity(s, 256))?;
        row["state"].as_str().filter(|s| valid_identity(s, 32))?;
        if !row["root_available"].is_null() && !row["root_available"].is_boolean() {
            return None;
        }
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

// The page can be partial. Count only its visible rows, never extrapolate from known_total.
fn operation_buckets(rows: &[Value]) -> [u64; 5] {
    let mut counts = [0; 5];
    for row in rows {
        let index = match row["state"].as_str().unwrap_or_default() {
            "queued" | "pending" => 0,
            "running" | "planning" | "executing" | "integrating" | "verifying" | "finalizing" => 1,
            "complete" | "completed" | "done" => 2,
            "failed" | "error" => 3,
            _ => 4,
        };
        counts[index] += 1;
    }
    counts
}

pub(super) fn operation_state_label<'a>(locale: settings::Locale, state: &'a str) -> &'a str {
    let (en, cs) = match state {
        "queued" => ("Queued", "Ve frontě"),
        "running" => ("Running", "Běží"),
        "done" | "complete" | "completed" => ("Done", "Hotovo"),
        "failed" | "error" => ("Failed", "Selhalo"),
        "cancelled" | "canceled" => ("Cancelled", "Zrušeno"),
        "expired" => ("Expired", "Vypršelo"),
        "outcome_unknown" => ("Outcome unknown", "Výsledek neznámý"),
        "planning" => ("Planning", "Plánování"),
        "executing" => ("Executing", "Provádění"),
        "integrating" => ("Integrating", "Integrace"),
        "verifying" => ("Verifying", "Ověřování"),
        "needs_agent" => ("Needs agent", "Vyžaduje agenta"),
        "partial" => ("Partial", "Částečně"),
        "finalizing" => ("Finalizing", "Dokončování"),
        "paused" => ("Paused", "Pozastaveno"),
        "blocked" => ("Blocked", "Blokováno"),
        "pending" => ("Pending", "Čeká"),
        _ => return state,
    };
    tr(locale, en, cs)
}

impl Desktop {
    fn reset_global_operation_paging(&mut self) {
        self.global_operation_offset = 0;
        self.global_operation_revision = None;
        self.global_operation_scope = None;
    }

    pub(super) fn refresh_global_operations_first_page(&mut self, ctx: &egui::Context) {
        if kind(self.current()).is_none() || !self.repo.trim().is_empty()
            || !self.can_edit_context() || self.current_read_is_pending()
        {
            return;
        }
        // An explicit refresh starts from a new registry receipt, not a
        // continuation of a possibly invalidated project partition.
        self.reset_global_operation_paging();
        self.clear_response();
        self.refresh_global_operations(ctx);
    }

    pub(super) fn refresh_global_operations(&mut self, ctx: &egui::Context) {
        let Some(kind) = kind(self.current()) else {
            return;
        };
        if !self.repo.trim().is_empty() {
            return;
        }
        if self.global_operation_kind != kind {
            self.global_operation_kind = kind.to_owned();
            self.reset_global_operation_paging();
        }
        if self.global_operation_offset > 0 && self.global_operation_revision.is_none() {
            self.global_operation_offset = 0;
        }
        let args = operation_page_args(kind, self.global_operation_offset,
            self.global_operation_revision.as_deref(), self.global_operation_scope.as_ref());
        self.submit(
            ctx,
            self.current().into(),
            request(
                "registered_operations",
                args,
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
                && self.global_operation_scope.as_ref().is_none_or(|(offset, end, registry)| {
                    snapshot.is_some_and(|v| v["scope"]["offset"].as_i64() == Some(*offset)
                        && revision(&v["scope"]["registry_revision"]) == Some(registry.as_str())
                        && end.is_none_or(|n| v["scope"]["end"].as_i64() == Some(n)))
                })
            });
        let Some(rows) = rows else {
            ui.label(t(
                "Inventory unavailable or scope changed.",
                "Přehled není dostupný nebo se změnil rozsah.",
            ));
            if let Some(error) = self.response_error.as_ref().filter(|error| error.has_label(self.current())) {
                ui.small(error.status_for(locale).chars().take(320).collect::<String>());
            }
            ui.small(t("Refresh starts from the first project page.", "Obnovení začne od první stránky projektů."));
            if ui.add_enabled(self.can_edit_context(), egui::Button::new(t("Refresh", "Obnovit"))).clicked() {
                self.refresh_global_operations_first_page(ctx);
            }
            return;
        };
        let snapshot = snapshot.expect("validated inventory");
        if snapshot["desktop_read_source"] == "local_registry_hub_unavailable" {
            ui.small(t("Local registry snapshot. Hub is unavailable.", "Místní snímek registru. Hub není dostupný."));
        }
        let total_label = if snapshot["scope"]["partial"] == true {
            t("Known total", "Známý počet")
        } else {
            t("Total", "Celkem")
        };
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(format!("{}: {}", total_label, page_total(snapshot).expect("validated total")), 20.0));
            if !rows.is_empty() {
                ui.small(format!("{}: {}", t("On this page", "Na této stránce"), rows.len()));
            }
        });
        if !rows.is_empty() {
            let counts = operation_buckets(rows);
            let labels = [
                (t("Waiting", "Čeká"), "queued"),
                (t("In progress", "Probíhá"), "running"),
                (t("Done", "Hotovo"), "done"),
                (t("Failed", "Selhalo"), "failed"),
                (t("Other", "Ostatní"), "other"),
            ];
            let parts: Vec<_> = labels.iter().zip(counts)
                .filter(|(_, n)| *n > 0)
                .map(|(&(label, state), n)| (label, n, theme::state_color(ui, state)))
                .collect();
            let _ = theme::distribution(ui, &parts, false);
        }
        if snapshot["scope"]["partial"] == true {
            let scope_counts = [
                ("registered_count", t("Registered projects", "Registrované projekty")),
                ("authorized_count", t("Authorized projects", "Povolené projekty")),
                ("excluded_count", t("Excluded projects", "Vynechané projekty")),
                ("unchecked_count", t("Unchecked projects", "Neověřené projekty")),
                ("unavailable_count", t("Unavailable projects", "Nedostupné projekty")),
                ("invalid_count", t("Invalid registrations", "Neplatné registrace")),
            ];
            ui.horizontal_wrapped(|ui| {
                for (key, label) in scope_counts {
                    if let Some(count) = snapshot["scope"][key].as_u64() {
                        let color = match key {
                            "registered_count" | "authorized_count" => theme::accent(ui),
                            _ if count > 0 => ui.visuals().warn_fg_color,
                            _ => theme::muted(ui),
                        };
                        theme::badge(ui, &format!("{label}: {count}"), color);
                    }
                }
            });
        }
        if snapshot["scope"]["partial"] == true || snapshot["pagination_limited"] == true {
            ui.colored_label(ui.visuals().warn_fg_color, t("Results are incomplete.", "Výsledky jsou neúplné."));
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
                let state = row["state"].as_str().unwrap_or_default();
                theme::badge(ui, operation_state_label(locale, state), theme::state_color(ui, state));
                if ui
                    .add_enabled(
                        self.can_navigate() && row["root_available"] != false,
                        egui::Button::new(t("Open details", "Otevřít podrobnosti")),
                    )
                    .clicked()
                {
                    open = Some((root.to_owned(), id.to_owned()));
                }
            });
            ui.small(root);
            if row["root_available"] == false {
                ui.small(t("Project unavailable", "Projekt nedostupný"));
            }
            if row["cancel_requested"] == true {
                ui.small(t("Cancellation requested", "Vyžádáno zrušení"));
            }
        }
        let next = snapshot["next_offset"].as_i64();
        let rev = revision(&snapshot["scope"]["revision"]).map(str::to_owned);
        let registry = revision(&snapshot["scope"]["registry_revision"]).map(str::to_owned);
        let scope_offset = snapshot["scope"]["offset"].as_i64();
        let scope_end = snapshot["scope"]["end"].as_i64();
        let next_scope = snapshot["scope"]["next_offset"].as_i64().filter(|n|
            scope_end == Some(*n) && scope_offset.is_some_and(|start| *n > start));
        let mut page = None;
        let mut next_projects = false;
        let mut first_projects = false;
        ui.horizontal_wrapped(|ui| {
            if ui.button(t("Refresh", "Obnovit")).clicked() {
                page = Some(0);
                first_projects = true;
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
            if next_scope.is_some() && registry.is_some()
                && ui.button(t("Next projects", "Další projekty")).clicked() {
                next_projects = true;
            }
            if self.global_operation_scope.is_some()
                && ui.button(t("First projects", "První projekty")).clicked() {
                page = Some(0);
                first_projects = true;
            }
        });
        if let Some((root, id)) = open {
            let destination = self.current();
            self.request_workspace_transition(ctx, drafts::Transition::ProjectItem {
                root, destination, id,
            });
        } else if next_projects {
            self.global_operation_scope = Some((next_scope.unwrap(), None, registry.unwrap()));
            self.global_operation_offset = 0;
            self.global_operation_revision = None;
            self.clear_response();
            self.refresh_global_operations(ctx);
        } else if first_projects {
            self.refresh_global_operations_first_page(ctx);
        } else if let Some(offset) = page {
            self.global_operation_offset = offset;
            // Returning to the first item page still belongs to the same
            // project scope; only an explicit project refresh starts over.
            self.global_operation_revision = rev;
            if let (Some(start), Some(end), Some(registry)) = (scope_offset, scope_end, registry) {
                self.global_operation_scope = Some((start, Some(end), registry));
            }
            self.clear_response();
            self.refresh_global_operations(ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chart_counts_each_loaded_operation_once_including_unknown_states() {
        let rows = ["queued", "pending", "executing", "verifying", "done", "completed",
            "error", "failed", "paused", "outcome_unknown", "unrecognized"]
            .map(|state| json!({"state": state}));
        assert_eq!(operation_buckets(&rows), [2, 2, 2, 2, 3]);
        assert_eq!(operation_buckets(&[]), [0; 5]);
    }

    #[test]
    fn continuation_sends_observed_scope_revision() {
        let revision = "a".repeat(64);
        assert!(operation_page_args("work_orders", 0, None, None).get("scope_revision").is_none());
        let args = operation_page_args("work_orders", LIMIT, Some(&revision), Some(&(2, Some(5), revision.clone())));
        assert_eq!(args["scope_revision"], revision);
        assert_eq!(args["offset"], LIMIT);
        assert_eq!(args["scope_offset"], 2);
        assert_eq!(args["scope_end"], 5);
        assert_eq!(args["registry_revision"], revision);
    }

    fn partitioned_app(view: &'static str) -> Desktop {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.auto_probe = false;
        app.service = Some(true);
        (app.page,app.view) = view_destination(view).unwrap();
        app.global_operation_kind = kind(view).unwrap().to_owned();
        app.global_operation_offset = LIMIT;
        app.global_operation_revision = Some("b".repeat(64));
        app.global_operation_scope = Some((2,Some(5),"a".repeat(64)));
        app
    }

    fn assert_first_request(app: &Desktop, view: &'static str) {
        assert_eq!(app.global_operation_offset,0);
        assert!(app.global_operation_revision.is_none() && app.global_operation_scope.is_none());
        let expected = request("registered_operations",json!({"kind":kind(view).unwrap(),"offset":0,"limit":LIMIT}));
        assert_eq!(app.operations.len(),1);
        let operation=app.operations.last().expect("explicit fresh inventory request");
        assert_eq!(operation.key,request_operation_key(&expected).0);
        assert!(!operation.mutating);
        assert!(app.response_error.is_none());
    }

    fn click_catalog_control(app: &mut Desktop, ctx: &egui::Context, label: &str) {
        let frame=|app:&mut Desktop,events| crate::run_ui_frame(ctx,egui::RawInput {
            screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1000.0))),
            focused:true, events, ..Default::default()
        },|ui| app.render_global_operations(ui,ctx)).platform_output.accesskit_update.unwrap();
        for _ in 0..3 {frame(app,vec![]);}
        let tree=frame(app,vec![]);
        let bounds=tree.nodes.iter().find(|(_,node)|node.role()==egui::accesskit::Role::Button
            && node.label()==Some(label) && !node.is_disabled())
            .and_then(|(_,node)|node.bounds()).expect("enabled catalog control");
        let pos=egui::pos2(((bounds.x0+bounds.x1)/2.0) as f32,((bounds.y0+bounds.y1)/2.0) as f32);
        for pressed in [true,false] {frame(app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
    }

    #[test]
    fn invalidated_global_operation_partition_refresh_recovers_from_first_project_in_both_languages() {
        for view in ["Async jobs","Work orders","Agent swarms"] {
            for locale in [settings::Locale::English,settings::Locale::Czech] {
                let mut app=partitioned_app(view);
                app.locale=locale;
                app.response_error=Some(feedback::Failure::new(view,"Registered operation scope changed"));
                let ctx=egui::Context::default();
                ctx.enable_accesskit();
                theme::install(&ctx);
                assert!(app.operations.is_empty(), "failure itself does not retry");
                click_catalog_control(&mut app,&ctx,tr(locale,"Refresh","Obnovit"));
                assert_first_request(&app,view);
                // The toolbar/F5 cannot replace this in-flight request.
                app.refresh(&ctx);
                assert_first_request(&app,view);
            }
            let mut app=partitioned_app(view);
            app.response_error=Some(feedback::Failure::new(view,"Registered operation scope changed"));
            app.refresh(&egui::Context::default()); // shared toolbar/F5 route
            assert_first_request(&app,view);
        }
    }

    #[test]
    fn first_projects_resets_partition_but_previous_items_keep_exact_registry_fence() {
        let view="Async jobs";
        for (label,fresh) in [("Refresh",true),("First projects",true),("Previous",false)] {
            let mut app=partitioned_app(view);
            let root=std::env::temp_dir().join("operation-partition").to_string_lossy().into_owned();
            let revision="b".repeat(64);
            let registry="a".repeat(64);
            app.snapshot_view=view.into();
            app.snapshot=Some(json!({"success":true,"kind":"async_jobs","offset":LIMIT,"limit":LIMIT,
                "count":1,"returned_count":1,"total":LIMIT+1,"has_more":false,"next_offset":null,
                "scope":{"revision":revision,"partial":false,"registry_revision":registry,"offset":2,"end":5},
                "items":[{"root":root,"job_id":"fixture-job","state":"done"}]}));
            let ctx=egui::Context::default();ctx.enable_accesskit();theme::install(&ctx);
            click_catalog_control(&mut app,&ctx,label);
            if fresh {
                assert_first_request(&app,view);
            } else {
                assert_eq!(app.global_operation_offset,0);
                assert_eq!(app.global_operation_revision.as_deref(),Some(revision.as_str()));
                assert_eq!(app.global_operation_scope,Some((2,Some(5),registry.clone())));
                let expected=request("registered_operations",operation_page_args("async_jobs",0,
                    Some(&revision),Some(&(2,Some(5),registry))));
                let operation=app.operations.last().expect("scoped previous page");
                assert_eq!(operation.key,request_operation_key(&expected).0);
                assert!(!operation.mutating);
            }
        }
    }

    #[test]
    fn page_accepts_backend_cursor_above_previous_limit() {
        let root = std::env::temp_dir().join("project").to_string_lossy().into_owned();
        let rows: Vec<_> = (0..LIMIT).map(|id| json!({"root":root,"job_id":id.to_string(),"state":"done"})).collect();
        let value = json!({"success":true,"kind":"async_jobs","offset":100000,"limit":LIMIT,
            "count":LIMIT,"returned_count":LIMIT,"total":100051,"has_more":true,"next_offset":100050,
            "scope":{"revision":"a".repeat(64),"partial":false},"items":rows});
        assert!(valid_page(&value, "async_jobs", 100000).is_some());
    }

    #[test]
    fn partial_empty_inventory_labels_the_known_scope() {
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
        (app.page, app.view) = view_destination("Work orders").unwrap();
        app.global_operation_kind = "work_orders".into();
        app.snapshot_view = "Work orders".into();
        app.snapshot = Some(json!({"success":true,"kind":"work_orders","offset":0,"limit":LIMIT,
            "count":0,"returned_count":0,"total":null,"known_total":0,"total_complete":false,"has_more":false,"next_offset":null,
            "scope":{"revision":"a".repeat(64),"partial":true,"registered_count":62,
                "authorized_count":30,"excluded_count":0,"unchecked_count":0,
                "unavailable_count":30,"invalid_count":2},"items":[]}));
        let mut output = None;
        for _ in 0..2 {
            output = Some(crate::run_ui_frame(&ctx, Default::default(), |ui| {
                app.render_global_operations(ui, &ctx);
            }));
        }
        let mut text = Vec::new();
        for shape in &output.unwrap().shapes { collect(&shape.shape, &mut text); }
        for expected in ["Known total: 0", "Registered projects: 62", "Authorized projects: 30",
                         "Excluded projects: 0", "Unavailable projects: 30", "Invalid registrations: 2",
                         "Results are incomplete."] {
            assert!(text.iter().any(|s| s == expected), "missing {expected} in {text:?}");
        }
    }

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
        for expected in ["Operations across projects", "fixture-job", "Open details"] {
            assert!(text.iter().any(|s| s == expected), "missing {expected} in {text:?}");
        }
    }

    #[test]
    fn project_item_selection_opens_exact_operation() {
        let ctx = egui::Context::default();
        for (view, op) in [("Async jobs", "async_job"), ("Work orders", "work_order"), ("Agent swarms", "swarm_detail")] {
            let mut app = Desktop::ready_for_test();
            app.repo.clear();
            let root = std::env::temp_dir().join("project").to_string_lossy().into_owned();
            app.request_workspace_transition(&ctx, drafts::Transition::ProjectItem {
                root: root.clone(), destination: view, id: "exact-id".into(),
            });
            assert_eq!(app.repo, root);
            assert_eq!(app.current(), view);
            let operation = app.operations.last().expect("detail read admitted");
            let args = if view == "Agent swarms" {
                assert_eq!(app.insights.swarm_id, "exact-id");
                json!({"root":root,"id":"exact-id"})
            } else {
                assert_eq!(app.entity, "exact-id");
                let panel = egui::Id::unique(("work_item_detail", app.scope_id, view));
                assert_eq!(ctx.data(|data| data.get_temp::<bool>(panel)), Some(true));
                json!({"id":"exact-id","action":"status"})
            };
            assert_eq!(operation.key, request_operation_key(&request(op, args)).0);
            assert!(!operation.mutating);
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

    #[test]
    fn operation_pages_reject_invalid_identities_and_inconsistent_totals() {
        let root = std::env::temp_dir().join("project").to_string_lossy().into_owned();
        let value = json!({"success":true,"kind":"async_jobs","offset":0,"limit":LIMIT,
            "count":1,"returned_count":1,"total":1,"has_more":false,"next_offset":null,
            "scope":{"revision":"a".repeat(64),"partial":false},
            "items":[{"root":root,"job_id":"job","state":"done"}]});
        assert!(valid_page(&value, "async_jobs", 0).is_some());
        for (field, invalid) in [("job_id", json!("job\nother")), ("state", json!(" done")),
                                  ("root_available", json!("false"))] {
            let mut wrong = value.clone();
            wrong["items"][0][field] = invalid;
            assert!(valid_page(&wrong, "async_jobs", 0).is_none());
        }
        for (field, invalid) in [("total", json!(0)), ("next_offset", json!("bad"))] {
            let mut wrong = value.clone();
            wrong[field] = invalid;
            assert!(valid_page(&wrong, "async_jobs", 0).is_none());
        }
    }

    #[test]
    fn partial_operation_pages_use_known_total_without_claiming_completeness() {
        let root = std::env::temp_dir().join("project").to_string_lossy().into_owned();
        let value = json!({"success":true,"kind":"async_jobs","offset":0,"limit":LIMIT,
            "count":1,"returned_count":1,"total":null,"known_total":2,"total_complete":false,
            "has_more":true,"next_offset":1,"scope":{"revision":"a".repeat(64),"partial":true},
            "items":[{"root":root,"job_id":"job","state":"running"}]});
        assert_eq!(page_total(&value), Some(2));
        assert!(valid_page(&value, "async_jobs", 0).is_some());
        let mut wrong = value.clone();
        wrong["scope"]["partial"] = json!(false);
        assert!(valid_page(&wrong, "async_jobs", 0).is_none());
        let mut wrong = value.clone();
        wrong["total_complete"] = json!(true);
        assert!(valid_page(&wrong, "async_jobs", 0).is_none());
    }
}
