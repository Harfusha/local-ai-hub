use super::*;

#[path = "training_queue.rs"]
mod training_queue;

#[path = "i18n/window.rs"]
mod translations;

fn concise_duration_ms(value: &Value) -> String {
    value
        .as_f64()
        .filter(|value| value.is_finite())
        .map(|value| {
            if (value - value.round()).abs() < 0.05 {
                format!("{value:.0}")
            } else {
                format!("{value:.1}")
            }
        })
        .unwrap_or_else(|| records::display(value))
}

pub(super) fn elapsed_age(ms: u64) -> String {
    match ms {
        0..=999 => format!("{ms} ms"),
        1000..=59999 => format!("{}.{:01} s", ms / 1000, ms / 100 % 10),
        60000..=3599999 => format!("{} min {:02} s", ms / 60000, ms / 1000 % 60),
        _ => format!("{} h {:02} min", ms / 3600000, ms / 60000 % 60),
    }
}

fn request_duration_labels(value: &Value) -> (String, String) {
    let Some(milliseconds) = value.as_f64().filter(|value| value.is_finite()) else {
        return ("—".to_owned(), "—".to_owned());
    };
    let full_milliseconds = format!("{} ms", records::display(value));
    let visible = if milliseconds >= 10_000.0 {
        format!("{:.2} s", milliseconds / 1000.0)
    } else {
        format!("{} ms", concise_duration_ms(value))
    };
    (visible, full_milliseconds)
}

const TASK_IDENTITY_BOOTSTRAP_ERROR: &str =
    "A stable project identity must be bootstrapped before project task operations";

fn render_task_identity_recovery(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    root: &str,
    enabled: bool,
) -> bool {
    theme::card(ui).inner_margin(12).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.label(theme::title(
            translations::text(locale, "Project setup needed"),
            17.0,
        ));
        ui.add(egui::Label::new(translations::text(
            locale,
            "Tasks need project setup first. Open Knowledge initialization for this root, then return to your saved task draft.",
        )).wrap());
        ui.horizontal_wrapped(|ui| {
            ui.strong(translations::text(locale, "Project folder"));
            ui.add(egui::Label::new(egui::RichText::new(root).monospace()).wrap());
        });
        ui.small(translations::text(
            locale,
            "Opening the form makes no changes. Initialization runs only after you review and confirm it.",
        ));
        let label = translations::text(locale, "Open Knowledge initialization form");
        let button = ui
            .add_enabled_ui(enabled, |ui| theme::primary_button(ui, label))
            .inner
            .on_disabled_hover_text(translations::text(
                locale,
                "Resolve the current prompt first.",
            ));
        button.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, label));
        let open_initialization = button.clicked();
        ui.collapsing(translations::text(locale, "Error details"), |ui| {
            ui.add(egui::Label::new(TASK_IDENTITY_BOOTSTRAP_ERROR).wrap());
        });
        open_initialization
    }).inner
}

fn trace_index_state_label(locale: settings::Locale, state: &str) -> String {
    let label = match state {
        "running" => "Running",
        "queued" => "Queued",
        "done" => "Done",
        "completed" => "Completed",
        "failed" => "Failed",
        "error" => "Failed",
        "cancelled" | "canceled" => "Cancelled",
        "expired" => "Expired",
        "outcome_unknown" => "Outcome unknown",
        "interrupted" => "Interrupted",
        _ => return format!("{} · {state}", translations::text(locale, "Unknown state")),
    };
    translations::text(locale, label).to_owned()
}

fn compact_trace_state_badge(ui: &mut egui::Ui, label: &str, width: f32) -> String {
    let max_text_width = (width - 20.0).max(0.0);
    let color = ui.visuals().text_color();
    let font = egui::FontId::proportional(12.0);
    let measured_width = |text: String, ui: &mut egui::Ui| {
        ui.fonts_mut(|fonts| fonts.layout_no_wrap(text, font.clone(), color).size().x)
    };
    if measured_width(label.to_owned(), ui) <= max_text_width {
        return label.to_owned();
    }
    let chars = label.chars().take(256).collect::<Vec<_>>();
    let mut low = 0;
    let mut high = chars.len();
    while low < high {
        let middle = (low + high + 1) / 2;
        let candidate = format!("{}…", chars.iter().take(middle).collect::<String>());
        if measured_width(candidate, ui) <= max_text_width {
            low = middle;
        } else {
            high = middle - 1;
        }
    }
    if low == 0 {
        String::new()
    } else {
        format!("{}…", chars.iter().take(low).collect::<String>())
    }
}

fn compact_trace_identifier(value: &str, available_width: f32) -> String {
    let already_compact = value.contains('…') || value.contains("...");
    let unmarked = value.replace('…', "").replace("...", "");
    let chars = unmarked.chars().collect::<Vec<_>>();
    if chars.is_empty() {
        return value.to_owned();
    }
    let side_chars = if available_width < 112.0 { 4 } else { 6 };
    if chars.len() <= side_chars * 2 + 1 && !already_compact {
        value.to_owned()
    } else {
        let side_chars = if already_compact {
            side_chars.min((chars.len() / 2).max(1))
        } else {
            side_chars
        };
        let prefix = chars.iter().take(side_chars).copied().collect::<String>();
        let suffix = chars.iter().rev().take(side_chars).rev().copied().collect::<String>();
        format!("{prefix}…{suffix}")
    }
}

fn compact_duration_header(locale: settings::Locale) -> &'static str {
    match locale {
        settings::Locale::Czech => "Doba",
        settings::Locale::English => "Time",
    }
}

fn compact_trace_duration_header(locale: settings::Locale) -> &'static str {
    match locale {
        settings::Locale::Czech => "Doba (ms)",
        settings::Locale::English => "Time (ms)",
    }
}

fn settings_tab_scroll_id(
    ctx: &egui::Context,
    scope_id: u64,
    view_id: u64,
    telemetry_focus: bool,
) -> egui::Id {
    let selection_id = egui::Id::unique(("settings_tab_selection", scope_id, view_id));
    let tab_key = if telemetry_focus {
        "telemetry"
    } else {
        ctx.data_mut(|data| data.get_temp::<&'static str>(selection_id))
            .unwrap_or("desktop")
    };
    egui::Id::unique(("settings_tab_content", scope_id, view_id, tab_key))
}

fn transfer_tab_scroll_id(ctx: &egui::Context, scope_id: u64) -> egui::Id {
    let selection_id = egui::Id::unique(("transfers_tab_selection", scope_id));
    let mode = ctx
        .data_mut(|data| data.get_temp::<usize>(selection_id))
        .unwrap_or_default();
    let tab_key = match mode {
        1 => "restore",
        2 => "maintenance",
        _ => "export",
    };
    egui::Id::unique(("transfers_tab_content", scope_id, tab_key))
}

fn results_content_scroll_id(app: &Desktop, ctx: &egui::Context) -> egui::Id {
    if app.raw_view {
        return egui::Id::unique(("technical_content", app.scope_id, app.page, app.view));
    }
    let view = app.current();
    if view == "Memory" {
        return egui::Id::unique(("results_content", app.scope_id, app.page, app.view,
            app.memory_panel_key(ctx)));
    }
    if view == "Overview" {
        return egui::Id::unique(("results_content", app.scope_id, app.page, app.view,
            app.home_overview_scroll_key(ctx)));
    }
    if view == "Knowledge" {
        return egui::Id::unique(("results_content", app.scope_id, app.page, app.view,
            app.knowledge_scroll_section_key(), app.knowledge_scroll_flow_key(ctx)));
    }
    if matches!(view, "Tasks" | "Run history") {
        return if app.is_task_result() {
            egui::Id::unique(("results_content", app.scope_id, app.page, app.view,
                "task_detail", &app.entity))
        } else {
            egui::Id::unique(("results_content", app.scope_id, app.page, app.view, "task_list"))
        };
    }
    egui::Id::unique(("results_content", app.scope_id, app.page, app.view, app.raw_view))
}

fn memory_repository_project_id<'a>(
    records: &[&'a Value],
    repo: &str,
) -> Result<Option<&'a str>, ()> {
    if repo.trim().is_empty() {
        return Err(());
    }
    let mut project_id = None;
    for record in records {
        if record["scope"].as_str() != Some("repository") {
            return Err(());
        }
        let Some(record_project_id) = record["scope_id"].as_str()
            .filter(|id| !id.trim().is_empty())
        else {
            return Err(());
        };
        if project_id.is_some_and(|known| known != record_project_id) {
            return Err(());
        }
        project_id = Some(record_project_id);
    }
    Ok(project_id)
}

fn memory_record_id_for_scope<'a>(
    record: &'a Value,
    scope: &str,
    scope_id: &str,
    repo: &str,
    repository_project_id: Option<&str>,
) -> Option<&'a str> {
    if record["scope"].as_str() != Some(scope) {
        return None;
    }
    let expected_scope_id = match scope {
        "repository" => {
            if repo.trim().is_empty() {
                return None;
            }
            repository_project_id.filter(|id| !id.trim().is_empty())?
        }
        "task" | "session" | "clone" | "worktree" | "branch" => scope_id,
        _ => "",
    };
    if matches!(scope, "task" | "session" | "clone" | "worktree" | "branch")
        && expected_scope_id.trim().is_empty()
    {
        return None;
    }
    if record["scope_id"].as_str() != Some(expected_scope_id) {
        return None;
    }
    record["record_id"].as_str().filter(|id| !id.trim().is_empty())
}

fn memory_result_selection<'a>(
    record: &'a Value,
    scope: &str,
    scope_id: &str,
    repo: &str,
    repository_project_id: Option<&str>,
    reason: &str,
) -> Option<&'a str> {
    let id = memory_record_id_for_scope(record, scope, scope_id, repo, repository_project_id)?;
    if !reason.trim().is_empty() {
        return None;
    }
    Some(id)
}

fn record_detail_identity(view: &str, record: &Value) -> egui::Id {
    if let Some(id) = records::selection_id(view, record) {
        return egui::Id::unique((view, "selection", id));
    }
    if view == "Incidents" {
        if let Some(id) = record["incident_id"].as_str().filter(|id| !id.trim().is_empty()) {
            return egui::Id::unique((view, "incident_id", id));
        }
    }
    for field in ["_desktop_modal", "root", "path", "id", "record_id", "request_id", "trace_id", "task_id", "job_id", "work_id", "name", "worktree"] {
        if let Some(value) = record[field].as_str().filter(|value| !value.trim().is_empty()) {
            return egui::Id::unique((view, field, value));
        }
    }
    egui::Id::unique((view, "unidentified_record"))
}

fn inventory_records<'a>(view: &str, snapshot: &'a Value) -> Option<records::Records<'a>> {
    if view != "Audit" {
        return records::records(view, snapshot);
    }
    // A failed or disabled audit read is a diagnostic result, not an empty page.
    if snapshot["success"] != true || snapshot["state"] != "available" {
        return None;
    }
    Some(records::Records {
        columns: &["action", "success", "created_at", "duration_ms", "agent"],
        values: snapshot["events"].as_array()?.iter().take(100).collect(),
        present: true,
    })
}

fn record_row_focus_identity(view: &str, record: &Value) -> Option<String> {
    if matches!(view, "Telemetry history" | "Audit") {
        return record["id"].as_i64().map(|id| id.to_string())
            .or_else(|| record["id"].as_str().map(str::to_owned));
    }
    if matches!(view, "Requests" | "Active requests" | "Plans") {
        return records::selection_id(view, record).map(str::to_owned);
    }
    if view == "Endpoint analytics" {
        let endpoint_type = record["type"].as_str()?;
        let name = record["name"].as_str()?;
        if endpoint_type.trim().is_empty() || name.trim().is_empty() {
            return None;
        }
        return Some(format!(
            "endpoint:{}",
            serde_json::json!([endpoint_type, name])
        ));
    }
    (view == "Incidents")
        .then(|| record["incident_id"].as_str())
        .flatten()
        .filter(|id| !id.trim().is_empty())
        .map(str::to_owned)
}

fn request_detail_accessible_label(locale: settings::Locale, action: &str, request_id: &str) -> String {
    translations::text(locale, "Open details · {} · {}")
        .replacen("{}", action, 1)
        .replacen("{}", request_id, 1)
}

fn request_trace_accessible_label(locale: settings::Locale, request_id: &str) -> String {
    translations::text(locale, "Search trace events for request {}").replace("{}", request_id)
}

fn request_outcome_text(locale: settings::Locale, record: &Value) -> String {
    let outcome = translations::text(locale, records::request_outcome_label(record));
    match record["status_code"].as_u64().filter(|code| (100..=599).contains(code)) {
        Some(code) => format!("{outcome} · {code}"),
        None => outcome.to_owned(),
    }
}

fn endpoint_analytics_loaded_match_count(app: &Desktop) -> Option<(usize, usize)> {
    let snapshot = app.snapshot.as_ref().filter(|_| {
        app.current() == "Endpoint analytics" && app.snapshot_view == "Endpoint analytics"
    })?;
    let table = records::records("Endpoint analytics", snapshot)?;
    let loaded = table.values.len();
    if !table.present || (snapshot["success"] == false && loaded == 0) {
        return None;
    }
    let needle = app.filter.to_lowercase();
    let matching = table.values.iter().filter(|item| {
        (needle.is_empty() || item.to_string().to_lowercase().contains(&needle))
            && records::endpoint_matches(item, &app.endpoint_scope)
            && records::endpoint_type_matches(item, &app.endpoint_type)
    }).count();
    Some((matching, loaded))
}

fn record_focus_restore_key(scope_id: u64, page: usize, view: usize) -> egui::Id {
    egui::Id::unique(("record_focus_restore", scope_id, page, view))
}

fn record_focus_restore_repo_key(scope_id: u64, page: usize, view: usize) -> egui::Id {
    egui::Id::unique(("record_focus_restore_repo", scope_id, page, view))
}

fn record_focus_restore_allow_click_key(scope_id: u64, page: usize, view: usize) -> egui::Id {
    egui::Id::unique(("record_focus_restore_allow_back_click", scope_id, page, view))
}

fn arm_request_restore_after_back(
    ctx: &egui::Context,
    scope_id: u64,
    page: usize,
    view: usize,
    repo: &str,
) {
    let target_key = record_focus_restore_key(scope_id, page, view);
    let repo_key = record_focus_restore_repo_key(scope_id, page, view);
    let matches_repo = ctx.data(|data| {
        data.get_temp::<String>(repo_key).as_deref() == Some(repo)
            && data.get_temp::<String>(target_key).is_some()
    });
    if matches_repo {
        ctx.data_mut(|data| data.insert_temp(
            record_focus_restore_allow_click_key(scope_id, page, view), true,
        ));
    }
}

#[cfg(test)]
#[derive(Clone, Copy, Debug)]
struct PointerWidgetProbe {
    rect: egui::Rect,
    interact_rect: egui::Rect,
    clip_rect: egui::Rect,
    widget_layer: egui::LayerId,
    pointer_layer: Option<egui::LayerId>,
    hovered: bool,
    contains_pointer: bool,
    clicked: bool,
    enabled: bool,
    matches_pending: bool,
}

#[cfg(test)]
#[derive(Clone, Debug)]
struct RecordFocusIndexProbe {
    view: String,
    target: String,
    repo: String,
    expected_repo: Option<String>,
    row_identities: Vec<Option<String>>,
    matching_indexes: Vec<usize>,
}

#[cfg(test)]
#[derive(Clone, Debug)]
struct RecordFocusRenderGateProbe {
    current: String,
    snapshot_view: String,
    snapshot_matches: bool,
    pending_read: bool,
    response_error_present: bool,
    table_present: bool,
    records_available: bool,
    filtered_request_ids: Vec<String>,
}

#[cfg(test)]
fn assert_record_focus_probes(
    index: Option<RecordFocusIndexProbe>,
    gate: Option<RecordFocusRenderGateProbe>,
    view: &str,
    repo: &str,
    target: &str,
) {
    let index = index.expect("request row focus index probe should be recorded");
    assert_eq!(index.view, view);
    assert_eq!(index.target, target);
    assert_eq!(index.repo, repo);
    assert_eq!(index.expected_repo.as_deref(), Some(repo));
    assert_eq!(index.matching_indexes.len(), 1);
    let matching_index = index.matching_indexes[0];
    assert_eq!(
        index
            .row_identities
            .get(matching_index)
            .and_then(|identity| identity.as_deref()),
        Some(target),
    );

    let gate = gate.expect("request row render gate probe should be recorded");
    assert_eq!(gate.current, view);
    assert_eq!(gate.snapshot_view, view);
    assert!(gate.snapshot_matches);
    assert!(!gate.pending_read);
    assert!(!gate.response_error_present);
    assert!(gate.table_present);
    assert!(gate.records_available);
    assert!(gate
        .filtered_request_ids
        .iter()
        .any(|request_id| request_id == target));
}

#[cfg(test)]
fn record_pointer_widget_probe(
    ctx: &egui::Context,
    key: egui::Id,
    response: &egui::Response,
    clip_rect: egui::Rect,
    contains_pointer: bool,
    enabled: bool,
    matches_pending: bool,
) {
    let pointer_state = ctx.input(|input| {
        (
            input.pointer.hover_pos(),
            input.pointer.any_down(),
            input.pointer.any_click(),
        )
    });
    let pointer_layer = pointer_state.0.and_then(|position| ctx.layer_id_at(position));
    let probe = PointerWidgetProbe {
        rect: response.rect,
        interact_rect: response.interact_rect,
        clip_rect,
        widget_layer: response.layer_id,
        pointer_layer,
        hovered: response.hovered(),
        contains_pointer,
        clicked: response.clicked(),
        enabled,
        matches_pending,
    };
    ctx.data_mut(|data| data.insert_temp(key, probe));
}

fn request_record_focus_restore(
    ctx: &egui::Context,
    scope_id: u64,
    page: usize,
    view: usize,
    view_name: &str,
    record: &Value,
    repo: &str,
) {
    if matches!(view_name, "Requests" | "Active requests")
        && records::recovery_request_id(record).is_none()
    {
        return;
    }
    let Some(identity) = record_row_focus_identity(view_name, record) else {
        return;
    };
    ctx.data_mut(|data| {
        data.insert_temp(record_focus_restore_key(scope_id, page, view), identity);
        data.insert_temp(record_focus_restore_repo_key(scope_id, page, view), repo.to_owned());
    });
}

fn pending_record_focus_index(
    ctx: &egui::Context,
    scope_id: u64,
    page: usize,
    view: usize,
    view_name: &str,
    rows: &[&Value],
    repo: &str,
) -> Option<usize> {
    if !matches!(
        view_name,
        "Requests" | "Active requests" | "Plans" | "Incidents" | "Endpoint analytics"
    ) {
        return None;
    }
    let key = record_focus_restore_key(scope_id, page, view);
    let target = ctx.data(|data| data.get_temp::<String>(key))?;
    let repo_key = record_focus_restore_repo_key(scope_id, page, view);
    let expected_repo = ctx.data(|data| data.get_temp::<String>(repo_key));
    if expected_repo.as_deref() != Some(repo) {
        ctx.data_mut(|data| {
            data.remove::<String>(key);
            data.remove::<String>(repo_key);
            data.remove::<bool>(record_focus_restore_allow_click_key(scope_id, page, view));
        });
        return None;
    }
    #[cfg(test)]
    {
        let row_identities = rows.iter()
            .map(|row| record_row_focus_identity(view_name, row))
            .collect::<Vec<_>>();
        let matching_indexes = row_identities.iter().enumerate()
            .filter_map(|(index, identity)| (identity.as_deref() == Some(target.as_str())).then_some(index))
            .collect::<Vec<_>>();
        let probe = RecordFocusIndexProbe {
            view: view_name.to_owned(),
            target: target.clone(),
            repo: repo.to_owned(),
            expected_repo: expected_repo.clone(),
            row_identities,
            matching_indexes,
        };
        ctx.data_mut(|data| data.insert_temp(
                egui::Id::unique(("record_focus_index_probe", scope_id, page, view)),
            probe,
        ));
    }
    let allow_back_click = ctx.data_mut(|data| {
        data.remove_temp::<bool>(record_focus_restore_allow_click_key(scope_id, page, view))
            .unwrap_or(false)
    });
    if ctx.input(|input| {
        (!allow_back_click && input.pointer.any_click())
            || input.events.iter().any(|event| match event {
                egui::Event::Text(_) | egui::Event::Paste(_) => true,
                egui::Event::Key { key, pressed: true, modifiers, .. } => {
                    !(allow_back_click && *key == egui::Key::ArrowLeft && modifiers.alt)
                }
                _ => false,
            })
    }) {
        ctx.data_mut(|data| {
            data.remove::<String>(key);
            data.remove::<String>(repo_key);
        });
        return None;
    }
    let mut matching_indices = rows.iter().enumerate().filter_map(|(index, row)| {
        (record_row_focus_identity(view_name, row).as_deref() == Some(target.as_str()))
            .then_some(index)
    });
    match (matching_indices.next(), matching_indices.next()) {
        (Some(index), None) => Some(index),
        _ => {
            ctx.data_mut(|data| {
                data.remove::<String>(key);
                data.remove::<String>(repo_key);
            });
            None
        }
    }
}

fn next_record_detail_scroll_epoch() -> egui::Id {
    static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    egui::Id::unique(("record_detail_instance", NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)))
}

fn record_detail_scroll_epoch(
    ctx: &egui::Context,
    scope_id: u64,
    page: usize,
    view: usize,
    record: Option<(&str, &Value)>,
) -> Option<egui::Id> {
    let identity_key = egui::Id::unique(("record_detail_identity", scope_id, page, view));
    let epoch_key = egui::Id::unique(("record_detail_scroll_epoch", scope_id, page, view));
    let Some((view_name, record)) = record else {
        ctx.data_mut(|data| {
            data.remove::<egui::Id>(identity_key);
            data.remove::<egui::Id>(epoch_key);
        });
        return None;
    };
    let identity = record_detail_identity(view_name, record);
    let previous = ctx.data(|data| data.get_temp::<egui::Id>(identity_key));
    if previous != Some(identity) {
        let epoch = next_record_detail_scroll_epoch();
        ctx.data_mut(|data| {
            data.insert_temp(identity_key, identity);
            data.insert_temp(epoch_key, epoch);
        });
    }
    ctx.data(|data| data.get_temp::<egui::Id>(epoch_key))
}

fn table_row_range(
    viewport: egui::Rect,
    rows_top: f32,
    row_height: f32,
    row_count: usize,
) -> std::ops::Range<usize> {
    if row_count == 0
        || !rows_top.is_finite()
        || !row_height.is_finite()
        || row_height <= 0.0
        || !viewport.min.y.is_finite()
        || !viewport.max.y.is_finite()
        || viewport.max.y <= viewport.min.y
    {
        return 0..0;
    }

    let rows_bottom = rows_top + row_height * row_count as f32;
    if !rows_bottom.is_finite() || viewport.max.y <= rows_top || viewport.min.y >= rows_bottom {
        return 0..0;
    }
    let first = ((viewport.min.y.max(rows_top) - rows_top) / row_height).floor() as usize;
    let end = ((viewport.max.y.min(rows_bottom) - rows_top) / row_height).ceil() as usize;
    first.min(row_count)..end.min(row_count)
}

fn show_virtual_rows(
    ui: &mut egui::Ui,
    viewport: egui::Rect,
    content_viewport_top: f32,
    row_height_sans_spacing: f32,
    row_count: usize,
    add_rows: impl FnOnce(&mut egui::Ui, std::ops::Range<usize>),
) {
    let spacing = ui.spacing().item_spacing;
    let row_height = row_height_sans_spacing + spacing.y;
    let rows_screen_top = ui.cursor().min.y;
    let rows_top = rows_screen_top - content_viewport_top + viewport.min.y;
    let visible_rows = table_row_range(viewport, rows_top, row_height, row_count);
    // set_height measures from the UI origin. Reserve the table header too,
    // or the scroll limit grows only once the final rows have been rendered.
    let before_rows = (rows_screen_top - ui.min_rect().top()).max(0.0);
    ui.set_height(before_rows + (row_height * row_count as f32 - spacing.y).max(0.0));

    let y_min = rows_screen_top + visible_rows.start as f32 * row_height;
    let y_max = rows_screen_top + visible_rows.end as f32 * row_height;
    let visible_rect = egui::Rect::from_x_y_ranges(ui.max_rect().x_range(), y_min..=y_max);
    ui.scope_builder(egui::UiBuilder::new().max_rect(visible_rect), |ui| {
        ui.skip_ahead_auto_ids(visible_rows.start);
        add_rows(ui, visible_rows);
    });
}

impl Desktop {
    pub(crate) fn restore_record_row_focus(
        &self,
        ui: &egui::Ui,
        response: &egui::Response,
        view_name: &str,
        record: &Value,
    ) {
        let Some(identity) = record_row_focus_identity(view_name, record) else {
            return;
        };
        let ctx = ui.ctx();
        let key = record_focus_restore_key(self.scope_id, self.page, self.view);
        let pending = ctx.data(|data| data.get_temp::<String>(key));
        let matches_pending = pending.as_deref() == Some(identity.as_str());
        #[cfg(test)]
        {
            let probe_id = egui::Id::unique((
                "record_focus_widget_probe",
                self.scope_id,
                self.page,
                self.view,
                identity.as_str(),
            ));
            let previously_matched = ctx.data(|data| {
                data.get_temp::<PointerWidgetProbe>(probe_id)
                    .is_some_and(|probe| probe.matches_pending)
            });
            if matches_pending || !previously_matched {
                record_pointer_widget_probe(
                    ctx,
                    probe_id,
                    response,
                    ui.clip_rect(),
                    ui.rect_contains_pointer(response.rect),
                    ui.is_enabled(),
                    matches_pending,
                );
            }
        }
        if !matches_pending {
            return;
        }
        response.request_focus();
        ctx.data_mut(|data| {
            data.remove::<String>(key);
            data.remove::<String>(record_focus_restore_repo_key(self.scope_id, self.page, self.view));
            data.insert_temp(egui::Id::unique(("record_focus_restore_last", self.scope_id, self.page, self.view)), response.id);
        });
    }

    fn refresh_active_requests_if_due(&mut self, ctx: &egui::Context) {
        const INTERVAL: Duration = Duration::from_secs(2);
        let now = Instant::now();
        let elapsed = ctx.data_mut(|data| {
            let id = egui::Id::unique("active_requests_auto_refresh");
            let last = data.get_temp::<Instant>(id);
            let elapsed = last
                .map(|last| now.saturating_duration_since(last))
                .unwrap_or_default();
            if last.is_none() || elapsed >= INTERVAL {
                data.insert_temp(id, now);
            }
            elapsed
        });
        if elapsed >= INTERVAL {
            self.refresh(ctx);
        } else {
            ctx.request_repaint_after(INTERVAL.saturating_sub(elapsed));
        }
    }

    fn open_raster_review(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Vision review").expect("Vision review view");
        self.open_destination(ctx, page, view);
        if self.current() == "Vision review" && self.prompt.trim().is_empty() {
            self.prompt = "Review this raster diagram for visible components, relationships, and labels. Flag anything unreadable or uncertain.".into();
        }
    }

    pub(super) fn render_ui(&mut self, ui: &mut egui::Ui) {
        // Keep long status lists readable on large displays while leaving
        // room above or below the trigger on short windows.
        ui.spacing_mut().combo_height = (ui.available_height() * 0.46).clamp(120.0, 480.0);
        let ctx_handle = ui.ctx().clone();
        let ctx = &ctx_handle;
        let route_at_frame_start = (self.page, self.view);
        let repo_at_frame_start = self.repo.clone();
        // Eframe shows the root window on first paint, then applies this pass's commands.
        if std::mem::take(&mut self.hide_on_first_paint) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
        } else {
            self.window_geometry.repair_if_needed(ctx);
        }
        self.receive();
        self.receive_inventory_prefetch();
        self.start_requested_projects_inventory(ctx);
        self.poll_global_tasks(ctx);
        self.poll_architecture(ctx);
        self.poll_retrieval_review(ctx);
        self.protect_window_close(ctx);
        self.shell_shortcuts(ctx);
        // Keyboard navigation never confirms a mutation implicitly.
        if self.drafts.pending.is_none()
            && !egui::Popup::is_any_open(ctx)
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape))
        {
            if self.pending.take().is_some() {
                self.status =
                    translations::text(self.locale, "Operation cancelled before dispatch.").into();
            } else if self.installation_open {
                self.installation_open = false;
            } else if self.task_editor_visible(ctx) {
                self.close_task_editor(ctx);
            } else if self.shell.expanded_actions {
                self.shell.expanded_actions = false;
            } else {
                self.detail = None;
                if let Some(record) = self.record_detail.as_ref() {
                    request_record_focus_restore(
                        ctx,
                        self.scope_id,
                        self.page,
                        self.view,
                        self.current(),
                        record,
                        &self.repo,
                    );
                }
                self.record_detail = None;
            }
        }
        let record_detail_epoch = record_detail_scroll_epoch(
            ctx,
            self.scope_id,
            self.page,
            self.view,
            self.record_detail.as_ref().map(|record| (self.current(), record)),
        );
        if self.can_edit_context()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::F5))
        {
            self.refresh(ctx);
        }
        self.dispatch_deferred_read_refresh(ctx);
        self.dispatch_reconnect_inventory_refresh(ctx);
        // Only wake for health checks while focused, never continuously repaint an idle window.
        let focused = ctx.input(|i| i.focused);
        let detail_snapshot_open = self.record_detail.is_some();
        let follow_activity = self.current() == "Activity" && self.activity_follow && !detail_snapshot_open;
        let follow_agent_events = self.current() == "Agent event stream" && self.auto_live && !detail_snapshot_open
            && !self.repo.trim().is_empty() && !self.stream_id.trim().is_empty();
        self.follow_selected_trace(ctx);
        if self.window_wake_health_check_due {
            if !self.auto_probe || self.service != Some(false) {
                self.window_wake_health_check_due = false;
            } else if self.busy.is_none()
                && self.pending.is_none()
                && !self.installation_open
            {
                self.window_wake_health_check_due = false;
                self.last_probe = Instant::now();
                if matches!(self.current(), "Overview" | "Runtime health") {
                    self.refresh(ctx);
                } else {
                    self.submit(
                        ctx,
                        "Check service".into(),
                        request("probe", json!({"inventory_watch":true})),
                    );
                }
            }
        }
        if (follow_activity || follow_agent_events)
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
        {
            if self.last_live.elapsed() >= Duration::from_secs(1) {
                if follow_activity {
                    self.refresh(ctx);
                } else {
                    self.submit(ctx, "Agent event stream".into(), request("event_stream",
                        json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
                }
            } else {
                ctx.request_repaint_after(
                    Duration::from_secs(1).saturating_sub(self.last_live.elapsed()),
                );
            }
        }
        if self.active_requests_follow
            && self.current() == "Active requests"
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
            && !detail_snapshot_open
            && self.can_edit_context()
        {
            self.refresh_active_requests_if_due(ctx);
        }
        if self.auto_probe
            && !follow_activity
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
        {
            let interval = refresh::health_probe_interval(self.health_probe_failures);
            if self.last_probe.elapsed() >= interval {
                self.last_probe = Instant::now();
                if matches!(self.current(), "Overview" | "Runtime health") {
                    self.refresh(ctx);
                } else {
                    self.submit(
                        ctx,
                        "Check service".into(),
                        request("probe", json!({"inventory_watch":true})),
                    );
                }
            } else {
                ctx.request_repaint_after(
                    interval.saturating_sub(self.last_probe.elapsed()),
                );
            }
        }
        if self.auto_log
            && self.current() == "Service health"
            && self.logs.can_follow(self.scope_id)
            && !self.raw_view
            && focused
            && self.can_edit_context()
        {
            let interval = Duration::from_secs(5);
            if self.last_log.elapsed() >= interval {
                self.refresh(ctx);
            } else {
                ctx.request_repaint_after(interval.saturating_sub(self.last_log.elapsed()));
            }
        }
        if focused {
            self.watch_inventory_changes(ctx);
            self.prefetch_inventory_when_idle(ctx);
        }
        self.shell_toolbar(ui, ctx);
        egui::Panel::bottom("status")
            .frame(
                egui::Frame::new()
                    .fill(theme::sidebar_fill(ui))
                    .inner_margin(egui::Margin::symmetric(14, 5)),
            )
            .show(ui, |ui| {
                theme::navigation_visuals(ui);
                let draft_count = self.draft_inventory().len();
                if self.drafts.tray_unavailable_close_warning {
                    ui.horizontal_wrapped(|ui| {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            crate::tray::tray_unavailable_close_warning(self.locale),
                        );
                    });
                    ui.horizontal_wrapped(|ui| {
                        ui.small(translations::text(
                            self.locale,
                            "The Hub service will keep running.",
                        ));
                        if ui.button(translations::text(self.locale, "Exit desktop")).clicked() {
                            self.request_workspace_transition(ctx, crate::drafts::Transition::Close);
                        }
                    });
                }
                if self.tray_status_warning {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "Tray status updates failed. The tray icon and its actions remain available.",
                        ),
                    );
                }
                ui.horizontal(|ui| {
                    if draft_count > 0
                        && ui
                            .small_button(format!(
                                "{} ({draft_count})",
                                translations::text(self.locale, "Unsaved work")
                            ))
                            .clicked()
                    {
                        self.shell.drafts_open = true;
                    }
                    let activity_count = self.background_results.len() + self.operations.len();
                    if ui
                        .small_button(if activity_count == 0 {
                            translations::text(self.locale, "Operations").into()
                        } else {
                            format!(
                                "{} ({activity_count})",
                                translations::text(self.locale, "Operations")
                            )
                        })
                        .on_hover_text(translations::text(
                            self.locale,
                            "Review running operations and retained results",
                        ))
                        .clicked()
                    {
                        self.shell.results_open = true;
                    }
                    if let Some(label) = &self.busy {
                        let readable_label = view_destination(label)
                            .map(|(page, view)| {
                                localized_view_label(self.locale, navigation::PAGES[page].1[view])
                            })
                            .unwrap_or(label);
                        // A short periodic probe must not start a continuous
                        // animation/repaint loop on otherwise idle desktops.
                        if label != "Check service" {
                            ui.spinner();
                        }
                        ui.add(
                            egui::Label::new(format!(
                                "{readable_label} — {}",
                                translations::text(self.locale, "running")
                            ))
                            .truncate(),
                        );
                    } else if !self.installation_open {
                        if self.installation_error.is_some() {
                            ui.label(translations::text(
                                self.locale,
                                "Hub installation not found",
                            ));
                            if ui
                                .small_button(translations::text(self.locale, "Choose folder"))
                                .clicked()
                            {
                                self.installation_open = true;
                            }
                        } else {
                            let footer_status = self.localized_footer_status();
                            ui.add(
                                egui::Label::new(
                                    egui::RichText::new(&footer_status)
                                        .size(11.5)
                                        .color(theme::muted(ui)),
                                )
                                .truncate(),
                            )
                            .on_hover_text(footer_status);
                        }
                    }
                });
                if self.busy.is_some() {
                    if let Some(progress) = self
                        .transfer_progress
                        .lock()
                        .ok()
                        .and_then(|progress| progress.values().next().cloned())
                    {
                        let direction = if progress.direction == "upload" {
                            translations::text(self.locale, "Uploading archive")
                        } else {
                            translations::text(self.locale, "Downloading archive")
                        };
                        theme::meter(ui, progress.fraction(), Some(&format!(
                            "{direction}: {} / {} B",
                            progress.completed, progress.total
                        )), 220.0, theme::accent(ui));
                    }
                }
            });
        self.shell_navigation(ui, ctx);
        if matches!(self.current(), "Requests" | "Active requests")
            && matches!(crate::PAGES[route_at_frame_start.0].1[route_at_frame_start.1], "Trace index" | "Service health")
            && repo_at_frame_start == self.repo
        {
            arm_request_restore_after_back(ctx, self.scope_id, self.page, self.view, &self.repo);
        }
        self.draft_dialogs(ctx);
        let mut open_filtered_requests = false;
        let mut plan_lifecycle_choice = None;
        let mut open_trace = None;
        let mut open_request_trace = None;
        let mut open_request_logs = None;
        let mut open_project = None;
        let mut open_telemetry_settings = false;
        let mut review_raster = false;
        let mut edit_plan_details = false;
        let mut close_record_detail = false;
        let mut open_task_payload = None;
        let current_view = self.current().to_owned();
        let request_return_source = (self.scope_id, self.page, self.view, current_view.clone(), self.repo.clone());
        let can_navigate = self.can_edit_context();
        let has_plan_draft = self.plan_draft.is_some();
        let record_detail = self.record_detail.clone();
        let workspace_width = ctx.input(|input| input.content_rect().width());
        let workspace_margin = if workspace_width < 540.0 {
            8
        } else if workspace_width < 1000.0 {
            14
        } else {
            24
        };
        egui::CentralPanel::default()
            .frame(egui::Frame::new().fill(ui.visuals().panel_fill).inner_margin(workspace_margin))
            .show(ui, |ui| {
            const MAX_CONTENT_WIDTH: f32 = 1520.0;
            let available_width = ui.available_width();
            let available_height = ui.available_height();
            let content_width = available_width.min(MAX_CONTENT_WIDTH);
            let content_side_margin = ((available_width - content_width) * 0.5).max(0.0);
            {
            let mut render_content = |ui: &mut egui::Ui| {
            if let Some(record) = record_detail.as_ref() {
                ui.horizontal_wrapped(|ui| {
                    if theme::quiet_button(ui, &format!("{} {}", translations::text(self.locale, "Back to"), localized_view_label(self.locale, self.current()))).clicked() {
                        close_record_detail = true;
                    }
                    if record["_desktop_modal"] == "rag_workspace_review" {
                        ui.heading(translations::text(self.locale, "RAG workspace review"));
                    }
                });
                ui.separator();
                if matches!(current_view.as_str(), "Telemetry history" | "Audit") {
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(translations::text(self.locale, "Event result"));
                        ui.label(records::telemetry_outcome(self.locale, record));
                    });
                }
                let detail = inspector::render_record_header(ui, self.locale, &current_view, record);
                let follow_after_return = match current_view.as_str() {
                    "Activity" => self.activity_follow,
                    "Agent event stream" => self.auto_live,
                    "Active requests" => self.active_requests_follow,
                    _ => false,
                };
                if matches!(current_view.as_str(), "Activity" | "Agent event stream" | "Active requests") {
                    ui.small(translations::text(self.locale, if follow_after_return {
                        "This is a snapshot. Automatic following will resume when you return."
                    } else {
                        "This is a snapshot. Automatic following is off."
                    }));
                }
                if self.model_detail_actions(ui, ctx, record) {
                    return;
                }
                if matches!(current_view.as_str(), "Plans" | "Plan board") {
                    let navigated = ui.horizontal_wrapped(|ui| {
                        if has_plan_draft && ui.button(translations::text(self.locale, "Edit details in workspace")).clicked() {
                            edit_plan_details = true;
                        }
                        self.plan_coordination_menu(ui, ctx)
                    }).inner;
                    if navigated { return; }
                }
                let task_payload_missing = inspector::task_payload_missing(&current_view, record);
                let exact_activity_request = current_view == "Activity" && record["request_id_exact"] == true;
                // A live correlation ID may differ from the stored trace ID.
                let record_trace = if exact_activity_request { None } else { linked_trace(record) };
                if task_payload_missing {
                    if let Some(id) = record_trace {
                        ui.strong(translations::text(self.locale, "Task input/output"));
                        ui.small(translations::text(self.locale, "Read either retained value directly. Each read asks for confirmation."));
                        ui.horizontal_wrapped(|ui| {
                            if ui
                                .add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Read task input")))
                                .clicked()
                            {
                                open_task_payload = Some((id.to_owned(), "request"));
                            }
                            if ui
                                .add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Read task output")))
                                .clicked()
                            {
                                open_task_payload = Some((id.to_owned(), "output"));
                            }
                        });
                    }
                }
                if current_view == "Projects" || current_view == "Search workspaces" {
                    if let Some(root) = record["root"].as_str().filter(|r| !r.trim().is_empty()) {
                        if ui
                            .add_enabled(
                                can_navigate && crate::records::project_state(record) != "missing",
                                egui::Button::new(translations::text(self.locale, "Select repository and inspect configuration")),
                            )
                            .clicked()
                        {
                            open_project = Some(root.to_owned());
                        }
                    }
                }
                let inline_link = matches!(current_view.as_str(), "Requests" | "Active requests")
                    && records::recovery_request_id(record).is_some();
                let mut linked_action = |ui: &mut egui::Ui, id: &str| {
                    let label_key = if task_payload_missing {
                        "Open trace for input/output"
                    } else {
                        "Open linked trace"
                    };
                    let label = if inline_link && !task_payload_missing {
                        translations::text(self.locale, "Trace")
                    } else {
                        translations::text(self.locale, label_key)
                    };
                    let response = ui
                        .add_enabled(
                            can_navigate,
                            egui::Button::new(label),
                        )
                        .on_hover_text(format!("{} · {id}", translations::text(self.locale, label_key)));
                    if current_view == "Requests" {
                        let accessible = translations::text(self.locale, "Open trace {}").replace("{}", id);
                        response.widget_info(|| egui::WidgetInfo::labeled(
                            egui::Role::Button, can_navigate, &accessible,
                        ));
                    } else if current_view == "Active requests" {
                        let accessible = translations::text(self.locale, label_key);
                        response.widget_info(|| egui::WidgetInfo::labeled(
                            egui::Role::Button, can_navigate, accessible,
                        ));
                    }
                    if response.clicked() {
                        open_trace = Some(id.to_owned());
                    }
                };
                if let Some(id) = record_trace.filter(|_| !inline_link) {
                    linked_action(ui, id);
                }
                if task_payload_missing {
                    ui.horizontal_wrapped(|ui| {
                        ui.label(translations::text(self.locale, "Task input/output is missing from this Activity record."));
                        if ui
                            .add_enabled(
                                can_navigate,
                                egui::Button::new(translations::text(self.locale, "Open telemetry settings")),
                            )
                            .clicked()
                        {
                            open_telemetry_settings = true;
                        }
                    });
                    ui.small(translations::text(self.locale, "Detailed telemetry enables reading retained content and records content for future requests."));
                }
                if matches!(
                    current_view.as_str(),
                    "Requests" | "Active requests" | "Recovery journal" | "Activity" | "Agent event stream" | "Telemetry history" | "Audit"
                ) {
                    if let Some(request_id) = records::recovery_request_id(record)
                        .filter(|_| current_view != "Activity" || exact_activity_request)
                    {
                        ui.horizontal_wrapped(|ui| {
                            if let Some(id) = record_trace.filter(|_| inline_link) {
                                linked_action(ui, id);
                            }
                            let trace_search = if task_payload_missing && exact_activity_request {
                                "Find retained task content"
                            } else {
                                "Search trace events for this request"
                            };
                            let trace_search_text = translations::text(self.locale, trace_search);
                            let trace_visible_label = if matches!(current_view.as_str(), "Requests" | "Active requests")
                                && trace_search == "Search trace events for this request"
                            {
                                if record_trace.is_some() {
                                    "Find traces"
                                } else {
                                    "Trace"
                                }
                            } else {
                                trace_search
                            };
                            let trace_tooltip = if current_view == "Active requests" {
                                format!(
                                    "{}\n{}",
                                    trace_search_text,
                                    translations::text(
                                        self.locale,
                                        "Age is elapsed time so far. The trace shows recorded input and any available live output."
                                    )
                                )
                            } else {
                                trace_search_text.to_owned()
                            };
                            let response = ui
                                .add_enabled(
                                    can_navigate,
                                    egui::Button::new(translations::text(self.locale, trace_visible_label)),
                                )
                                .on_hover_text(trace_tooltip);
                            #[cfg(test)]
                            if matches!(current_view.as_str(), "Requests" | "Active requests") {
                                record_pointer_widget_probe(
                                    ctx,
                                    egui::Id::unique(("request_detail_trace_widget_probe", self.scope_id, request_id)),
                                    &response,
                                    ui.clip_rect(),
                                    ui.rect_contains_pointer(response.rect),
                                    can_navigate,
                                    false,
                                );
                            }
                            if matches!(current_view.as_str(), "Requests" | "Active requests") {
                                let accessible = request_trace_accessible_label(self.locale, request_id);
                                response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::Role::Button, can_navigate, &accessible,
                                ));
                            }
                            if response.clicked() {
                                open_request_trace = Some(request_id.to_owned());
                            }
                            if matches!(current_view.as_str(), "Requests" | "Active requests") {
                                let logs_tooltip = translations::text(self.locale, "Filter service logs by request ID");
                                let response = ui
                                    .add_enabled(
                                        can_navigate,
                                        egui::Button::new(translations::text(self.locale, "Logs")),
                                    )
                                    .on_hover_text(logs_tooltip);
                                response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::Role::Button,
                                    can_navigate,
                                    logs_tooltip,
                                ));
                                if response.clicked() {
                                    open_request_logs = Some(request_id.to_owned());
                                }
                            }
                        });
                    } else if matches!(current_view.as_str(), "Requests" | "Active requests") {
                        ui.add(egui::Label::new(translations::text(self.locale, "Request ID is unavailable or unverified, so its trace cannot be linked.")).wrap());
                    }
                }
                egui::ScrollArea::vertical()
                    .id_salt(("record_detail_page", self.scope_id, self.page, self.view,
                        record_detail_epoch.unwrap_or_else(|| egui::Id::unique("missing_detail_epoch"))))
                    .auto_shrink([false, false])
                    .show(ui, |ui| {
                        if current_view == "Plans" {
                            self.render_verified_plan_detail(ui, record);
                        }
                        inspector::render_record_body(ui, self.locale, record, &detail);
                    });
                return;
            }
            if self.current() == "Architecture connections" {
                self.shell_page_heading(ui, ctx);
                egui::ScrollArea::vertical().id_salt("architecture_content").show(ui, |ui| {
                    if self.raw_view {
                        self.render_architecture_technical(ui);
                    } else {
                        self.render_architecture(ui, ctx);
                    }
                });
                return;
            }
            if global_tasks::catalog_view(self.current()) && self.repo.trim().is_empty() {
                self.shell_page_heading(ui, ctx);
                if !global_tasks::catalog_view(self.current()) {
                    return;
                }
                egui::ScrollArea::vertical().id_salt(match self.current() {
                    "Run history" => "global_run_history_content",
                    "Work Center" => "global_work_center_content",
                    "Incidents" => "global_incidents_content",
                    "File leases" => "global_file_leases_content",
                    "Worktrees" => "global_registered_checkouts_content",
                    "Project config" => "global_project_config_metadata_content",
                    "Session briefing" => "global_session_briefing_content",
                    "Task blackboard" => "global_task_board_metadata_content",
                    "Agent event stream" => "global_task_event_metadata_content",
                    "Changes & commits" => "global_recorded_changes_content",
                    "Knowledge" => "global_declaration_metadata_content",
                    "Managed processes" => "global_recorded_process_metadata_content",
                    _ => "global_tasks_content",
                }).show(ui, |ui| {
                    self.render_global_tasks(ui, ctx);
                });
                return;
            }
            let compact_selected_trace = self.uses_compact_trace_toolbar(ctx);
            if self.current() == "Trace index" && !compact_selected_trace {
                let refresh = translations::text(self.locale, "Refresh");
                ui.horizontal(|ui| {
                    ui.add(
                        egui::Label::new(theme::title(
                            localized_view_label(self.locale, "Trace index"),
                            28.0,
                        ))
                        .truncate(),
                    );
                    ui.with_layout(
                        egui::Layout::right_to_left(egui::Align::Center),
                        |ui| {
                            self.shell_view_controls(ui);
                            if (!self.has_selected_trace()
                                || self.raw_view
                                || self.shell.expanded_actions)
                                && ui
                                    .add_enabled(
                                        self.can_edit_context(),
                                        egui::Button::new(refresh).frame(false),
                                    )
                                    .clicked()
                            {
                                self.refresh(ctx);
                            }
                        },
                    );
                });
                ui.add_space(4.0);
            } else if self.current() != "Trace index" {
                self.shell_page_heading(ui, ctx);
            }
            if !self.raw_view && self.current() == "Trace index" && !self.has_selected_trace() {
                ui.add_enabled_ui(self.can_edit_context(), |ui| self.operations(ui, ctx));
                ui.add_space(8.0);
            }
            if self.current() == "Overview" && !self.raw_view {
                egui::ScrollArea::vertical().id_salt("home_content").show(ui, |ui| {
                    if let Some(error) = &self.response_error {
                        if error.render(self.locale, ui, self.can_edit_context()) {
                            self.refresh(ctx);
                        } else if let Some((page, view)) = error.recovery_link(ui, self.current(), self.locale, can_navigate) {
                            self.open_destination(ctx, page, view);
                            return;
                        }
                        ui.add_space(8.0);
                    }
                    self.home_with_heading(ui, ctx, !self.overview_toolbar_controls(ctx));
                });
                return;
            }
            if self.repo.trim().is_empty() && global_scope::plan_view(self.current()) {
                egui::ScrollArea::vertical().id_salt("global_plan_catalog").show(ui, |ui| {
                    self.render_plan_catalog(ui, ctx);
                });
                return;
            }
            if self.repo.trim().is_empty() && global_operations::kind(self.current()).is_some() {
                egui::ScrollArea::vertical().id_salt("global_operation_inventory").show(ui, |ui| {
                    self.render_global_operations(ui, ctx);
                });
                return;
            }
            if needs_repository(self.current()) && self.repo.trim().is_empty() {
                let short_window = ctx.input(|i| i.content_rect().height() < 650.0);
                theme::card(ui).inner_margin(if short_window { 8 } else { 16 }).show(ui, |ui| {
                    ui.heading(translations::text(self.locale, "Choose a project to continue"));
                    ui.label(translations::text(self.locale, match self.current() {
                        "Tasks" | "Run history" => "Select a project to see its tasks and runs.",
                        "Incidents" => "Select a project to see its incidents.",
                        _ => "This view uses data from the selected project.",
                    }));
                    ui.horizontal_wrapped(|ui| {
                        if theme::primary_button(ui, translations::text(self.locale, "Select registered project…")).clicked() {
                            self.select_registered_project();
                        }
                        if theme::quiet_button(ui, translations::text(self.locale, "Manage projects")).clicked() {
                            self.browse_projects(ctx);
                        }
                    });
                });
                return;
            }
            if let Some(error) = &self.response_error {
                let project_recovery_visible = !self.raw_view
                    && matches!(self.current(), "Projects" | "Knowledge")
                    && !std::path::Path::new(&self.repo).is_dir()
                    && error.selected_project_unavailable_for(&self.repo);
                let task_identity_recovery = !self.raw_view
                    && self.current() == "Tasks"
                    && error.status().contains(TASK_IDENTITY_BOOTSTRAP_ERROR);
                if task_identity_recovery {
                    self.status = translations::text(
                        self.locale,
                        "Draft preserved. Review project initialization before proceeding.",
                    )
                    .into();
                    if render_task_identity_recovery(
                        ui,
                        self.locale,
                        &self.repo,
                        can_navigate,
                    ) {
                        // Clear old error before navigation so the cached task draft is clean.
                        // Navigation preserves the draft; initialization remains explicit.
                        self.response_error = None;
                        let (page, view) =
                            view_destination("Knowledge").expect("Knowledge view exists");
                        if self.navigate(page, view) {
                            self.knowledge_workflow
                                .ensure_scope(self.scope_id, &self.repo);
                            self.knowledge_workflow.section = knowledge_workflow::Section::Advanced;
                            let initialization_panel = egui::Id::unique((
                                "knowledge_advanced_panel",
                                self.scope_id,
                            ));
                            ctx.data_mut(|data| data.insert_temp(initialization_panel, 1usize));
                            if self.operator_catalog.is_empty() {
                                self.refresh(ctx);
                            }
                        }
                    }
                    ui.add_space(8.0);
                } else if !project_recovery_visible {
                    let history_disabled = !self.raw_view
                        && self.current() == "Requests"
                        && error.detailed_telemetry_disabled();
                    let reload = error.render(self.locale, ui, self.can_edit_context());
                    if !self.raw_view && !reload {
                        if let Some((page, view)) = error.recovery_link(ui, self.current(), self.locale, can_navigate) {
                            self.open_destination(ctx, page, view);
                            return;
                        }
                    }
                    let open_incident_knowledge = !reload
                        && !self.raw_view
                        && self.current() == "Incidents"
                        && error.render_incident_knowledge_recovery(
                            self.locale,
                            ui,
                            can_navigate,
                        );
                    if reload {
                        self.refresh(ctx);
                    } else if open_incident_knowledge {
                        let (page, view) =
                            view_destination("Knowledge").expect("Knowledge view exists");
                        if self.navigate(page, view) {
                            self.refresh(ctx);
                        }
                    }
                    ui.add_space(8.0);
                    if history_disabled {
                        if ui.add_enabled(
                            can_navigate,
                            egui::Button::new(translations::text(self.locale, "Open telemetry settings")),
                        ).clicked() {
                            open_telemetry_settings = true;
                        }
                        return;
                    }
                }
            }
            if !self.raw_view && self.render_trace_workspace(ui, ctx) {
                return;
            }
            if !self.raw_view && self.current() == "Trace index" && self.snapshot_view == "Trace index"
                && self.snapshot.as_ref().is_some_and(|snapshot| snapshot["success"] == true && snapshot["enabled"] == false)
            {
                theme::empty_state(ui, translations::text(self.locale, "Detailed telemetry is off"),
                    translations::text(self.locale, "Enable Detailed telemetry to read retained traces and record future requests."));
                if ui.add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Open telemetry settings"))).clicked() {
                    open_telemetry_settings = true;
                }
                return;
            }
            if !self.raw_view && self.current() == "Activity" {
                self.activity_workspace(ui, ctx);
                return;
            }
            if !self.raw_view && self.current() == "Incidents" && self.incident_result(ui, ctx) {
                return;
            }
            if !self.raw_view && self.current() == "Runtime health" {
                egui::ScrollArea::vertical().id_salt(("observability_content", self.scope_id, self.health_tab(ctx)))
                    .auto_shrink([false, false]).show(ui, |ui| self.observability_overview(ui, ctx));
                return;
            }
            if !self.raw_view && self.current() == "Service health" {
                self.log_workspace(ui, ctx);
                return;
            }
            if !self.raw_view && self.render_insight(ui, ctx) {
                return;
            }
            if !self.raw_view && self.current() == "Model statistics"
                && self.model_statistics_links(ui, ctx) {
                return;
            }
            let form_first = self.workspace_first();
            let workspace_key = egui::Id::unique(("workspace_panel", self.scope_id, self.current()));
            let show_workspace = ctx.data_mut(|data| data.get_temp::<bool>(workspace_key)).unwrap_or(form_first);
            if self.shell.open_plan_editor { self.shell.expanded_actions = true; }
            if !self.shell.expanded_actions && matches!(self.current(), "Commands" | "Models & search") {
                ui.horizontal_wrapped(|ui| {
                    let previous = self.metrics_period.clone();
                    let period_label = ui.label(translations::text(self.locale, "Metrics period"));
                    egui::ComboBox::from_id_salt(("models_metrics_period", self.scope_id))
                        .selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" })).show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                        ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                    }).response.labelled_by(period_label.id);
                    if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                });
            }
            if !self.raw_view && (self.shell.expanded_actions || (form_first && show_workspace)) {
                if self.task_editor_visible(ctx) {
                    self.task_editor_header(ui);
                    if !self.shell.expanded_actions {
                        ctx.request_repaint();
                        return;
                    }
                } else if self.shell.expanded_actions {
                    ui.horizontal_wrapped(|ui| {
                        if theme::quiet_button(ui, translations::text(self.locale, "Back to results")).on_hover_text(translations::text(self.locale, "Keep your edits and return to results · Esc")).clicked() {
                            self.shell.expanded_actions = false;
                        } else {
                            self.plan_review_action(ui);
                        }
                    });
                }
                let scroll = egui::ScrollArea::vertical();
                let scroll = match self.current() {
                    "Async jobs" | "Work orders" => {
                        let panel = egui::Id::unique(("work_item_detail", self.scope_id, self.current()));
                        let detail = ui.data_mut(|d| d.get_temp::<bool>(panel)).unwrap_or(false)
                            || (self.current() == "Work orders" && !self.reason.is_empty());
                        scroll.id_salt(("item_workspace", self.scope_id, self.current(), detail))
                    }
                    "Search runtimes" | "Optimization" => {
                        let tab = egui::Id::unique(("runtime_tab", self.scope_id, self.current()));
                        let index = ui.data_mut(|d| d.get_temp::<usize>(tab)).unwrap_or_default();
                        scroll.id_salt(("runtime_workspace", self.scope_id, self.current(), index))
                    }
                    "Changes & commits" => scroll.id_salt(("git_workspace", self.scope_id, self.change_scroll_key(ui.available_width()))),
                    "Vision review" => scroll.id_salt(("vision_workspace", self.scope_id, self.vision_local, self.vision_selected_bundle.is_some())),
                    "Settings" => scroll.id_salt(settings_tab_scroll_id(
                        ctx,
                        self.scope_id,
                        self.view_id,
                        self.shell.telemetry_focus_view == Some(self.view_id),
                    )),
                    "Memory" => scroll.id_salt(("memory_workspace", self.scope_id, self.memory_panel_key(ctx))),
                    "Project and diagnostics archives" => scroll.id_salt(transfer_tab_scroll_id(ctx, self.scope_id)),
                    _ => scroll.id_salt(("workspace_content", self.page, self.view)),
                };
                scroll
                    .auto_shrink([false, false]).show(ui, |ui| {
                        ui.add_enabled_ui(self.can_edit_context(), |ui| self.operations(ui, ctx));
                    });
                self.shell.open_plan_editor = false;
                return;
            }
            let content_viewport_top = ui.cursor().min.y;
            egui::ScrollArea::vertical()
                .id_salt(results_content_scroll_id(self, ctx))
                .auto_shrink([false, false])
                .show_viewport(ui, |ui, viewport| {
            let has_controls = !matches!(self.current(), "Models & search" | "Hardware" | "GPU" | "Model inventory" | "Resident inventory" | "Telemetry report" | "Model statistics" | "Execution profiles" | "Cache layers" | "Agent statistics" | "Execution routes" | "Laya" | "Laya capture" | "Active requests" | "Scheduler queue" | "Scheduler running" | "Session briefing" | "Plan board" | "Diagnostics" | "Trace index");
            if !self.raw_view && !form_first && !self.is_task_result() && has_controls && self.current() != "Tasks" {
                ui.add_enabled_ui(self.can_edit_context(), |ui| {
                    if matches!(self.current(), "Requests" | "Endpoint analytics" | "Incidents" | "Plans" | "Semaphores" | "File leases" | "Worktrees" | "Work Center" | "Plan execution" | "Telemetry history") {
                        self.operations(ui, ctx);
                        return;
                    }
                    theme::card(ui).inner_margin(12).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            if self.current() != "Memory" {
                                theme::section(ui, translations::text(self.locale, "ACTIONS"));
                                if ui.button(translations::text(self.locale, "Expand workspace")).on_hover_text(translations::text(self.locale, "Open all controls with more room. Your result and edits are kept.")).clicked() {
                                    self.shell.expanded_actions = true;
                                }
                        }
                            if matches!(self.current(), "Async jobs" | "Work orders" | "Commands" | "Process sessions" | "Recent errors" | "Runtime health" | "Models & search" | "Execution profiles" | "Cache layers" | "Agent statistics" | "Execution routes" | "Laya" | "Laya capture") {
                                let previous = self.metrics_period.clone();
                                let period = ui.label(translations::text(self.locale, "Metrics period"));
                                egui::ComboBox::from_id_salt("metrics_period").selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" })).show_ui(ui, |ui| {
                                    ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                                    ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                                }).response.labelled_by(period.id);
                                if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                            }
                        });
                        self.operations(ui, ctx);
                    });
                });
                // Keep one widget tree while entering IDs. Only independent
                // receipts, errors and raw results need the generic inspector.
                if matches!(self.current(), "Work Center" | "Plan execution")
                    && !self.raw_view && self.response_error.is_none()
                    && (self.snapshot.is_none() || self.snapshot_view == self.current()) {
                    return;
                }
                if self.current() == "Incidents" && !self.raw_view
                    && ctx.data(|data| data.get_temp::<bool>(egui::Id::unique(("incident_editing", self.scope_id))).unwrap_or(false)) {
                    return;
                }
            }
            ui.add_space(8.0);
            if !form_first && !has_controls && matches!(self.current(), "Models & search" | "Telemetry report" | "Execution profiles" | "Cache layers" | "Agent statistics" | "Execution routes" | "Laya" | "Laya capture") {
                ui.horizontal_wrapped(|ui| {
                    let previous = self.metrics_period.clone();
                    let period = ui.label(translations::text(self.locale, "Metrics period"));
                    egui::ComboBox::from_id_salt("metrics_period").selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" })).show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                        ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                    }).response.labelled_by(period.id);
                    if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                });
            }
            if self.current() == "Active requests" {
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "Across all projects"));
                    ui.checkbox(&mut self.active_requests_follow, translations::text(self.locale, "Follow live"))
                        .on_hover_text(translations::text(
                            self.locale,
                            "Refresh every two seconds while this window is focused and idle.",
                        ));
                });
                let mut next_offset = None;
                if self.snapshot_view == "Active requests" && self.response_error.is_none() && self.service != Some(false) {
                    if let Some(snapshot) = self.snapshot.as_ref().filter(|snapshot| {
                        snapshot["snapshot_stale"] != true
                            && snapshot["snapshot_warming"] != true
                            && snapshot["outcome_unknown"] != true
                            && snapshot["hub_online"] != false
                            && snapshot["observability"]["enabled"] != false
                            && snapshot["observability"]["active_requests_offset"].as_u64().is_some()
                            && snapshot["dependency_status"]["telemetry.summary"]["stale"] != true
                            && snapshot["dependency_status"]["telemetry.summary"]["degraded"] != true
                    }) {
                        if let (Some(total), Some(rows)) = (
                            snapshot.pointer("/observability/active_request_count").and_then(Value::as_u64),
                            snapshot.pointer("/observability/active_requests").and_then(Value::as_array),
                        ) {
                            let running = translations::text(self.locale, "Running now");
                            if u64::try_from(rows.len()).ok() == Some(total) {
                                ui.small(format!("{running}: {total}"));
                            } else {
                                let on_this_page = translations::text(self.locale, "On this page");
                                ui.small(format!("{running}: {total} · {on_this_page}: {}", rows.len()));
                            }
                            let more = snapshot["observability"]["active_requests_has_more"] == true;
                            if let Some(offset) = snapshot["observability"]["active_requests_offset"].as_u64().filter(|offset| *offset > 0 || more) {
                                let page_offset_next = offset.checked_add(24).filter(|next| *next <= 1_000_000);
                                let can_page = self.can_edit_context()
                                    && !self.operations.iter().any(|operation| operation.label == "Active requests");
                                if rows.is_empty() && offset > 0 {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.label(format!("{} {}", translations::text(self.locale, "Page"), offset / 24 + 1));
                                        ui.label(translations::text(self.locale, "Activity changed; this page is empty."));
                                        if ui.add_enabled(can_page, egui::Button::new(translations::text(self.locale, "Return to page 1"))).clicked() {
                                            next_offset = Some(0);
                                        }
                                    });
                                } else {
                                    ui.horizontal(|ui| {
                                        ui.label(format!("{} {}", translations::text(self.locale, "Page"), offset / 24 + 1));
                                        if ui.add_enabled(offset > 0 && can_page, egui::Button::new(translations::text(self.locale, "Previous"))).clicked() {
                                            next_offset = Some(offset.saturating_sub(24) as usize);
                                        }
                                        if ui.add_enabled(more && page_offset_next.is_some() && can_page, egui::Button::new(translations::text(self.locale, "Next"))).clicked() {
                                            next_offset = page_offset_next.map(|offset| offset as usize);
                                        }
                                    });
                                }
                                ui.small(translations::text(self.locale, "Requests may move between pages as activity changes. Filter searches the loaded page only."));
                            }
                        }
                    }
                }
                if let Some(offset) = next_offset {
                    self.active_requests_offset = offset;
                    self.refresh(ctx);
                }
            }
            let memory_panel = if self.current() == "Memory" { self.memory_panel_key(ctx) } else { "search" };
            let has_inventory = self.current() == "Plan board"
                || (self.current() != "Memory" || memory_panel == "search")
                    && self.snapshot.as_ref().is_some_and(|snapshot| {
                        inventory_records(self.current(), snapshot).is_some_and(|rows| {
                            !matches!(self.current(), "Memory" | "Audit" | "Recent errors" | "Process sessions" | "Recovery journal" | "File leases" | "Worktrees")
                                || !rows.values.is_empty() || !self.filter.is_empty()
                        })
                    });
            let plan_filter_id = egui::Id::unique(("plan_local_filter", self.scope_id));
            let plan_filter = self.current() == "Plans" && self.filter.is_empty()
                && !ctx.memory(|m| m.has_focus(plan_filter_id))
                && !ctx.input(|i| i.modifiers.command && i.key_pressed(egui::Key::F));
            if (has_inventory
                && !self.is_task_result()
                && self.current() != "Tasks"
                && self.current() != "Trace index"
                && (self.current() != "Requests" || self.raw_view)
                && !plan_filter)
                || self.raw_view
                || self.current() == "Model statistics"
            {
            ui.horizontal_wrapped(|ui| {
                let is_model_statistics = self.current() == "Model statistics";
                if is_model_statistics {
                    let previous = self.metrics_period.clone();
                    let period_label = ui.label(translations::text(self.locale, "Metrics period"));
                    egui::ComboBox::from_id_salt(("model_statistics_metrics_period", self.scope_id))
                        .selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" }))
                        .show_ui(ui, |ui| {
                            ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                            ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                        }).response.labelled_by(period_label.id);
                    if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                    ui.add_space(4.0);
                }
                let is_plan = self.current() == "Plans";
                let is_endpoint_analytics = self.current() == "Endpoint analytics";
                let compact_endpoint_filter = is_endpoint_analytics && ui.available_width() < 500.0;
                let filter_label = translations::text(
                    self.locale,
                    if self.current() == "Session briefing" {
                        "Filter active tasks"
                    } else if self.current() == "Requests" {
                        "Search requests"
                    } else if self.current() == "Memory" {
                        "Filter loaded memory results"
                    } else {
                        "Filter"
                    },
                );
                let label = (!compact_endpoint_filter).then(|| ui.label(filter_label));
                let filter_hint = translations::text(self.locale, match self.current() {
                    "Endpoint analytics" => "Search…",
                    "Plan board" => "Search task, plan, blocker or next step…",
                    "Requests" => "Search request ID, route, model, project, agent, or error…",
                    _ => "Filter this view…",
                });
                let endpoint_filter_id = egui::Id::unique(("endpoint_text_filter", self.scope_id));
                let endpoint_count_label = is_endpoint_analytics
                    .then(|| endpoint_analytics_loaded_match_count(self))
                    .flatten()
                    .map(|(shown, loaded)| {
                        translations::text(self.locale, "Matches: {shown}/{loaded} loaded")
                            .replace("{shown}", &shown.to_string())
                            .replace("{loaded}", &loaded.to_string())
                    });
                let compact_endpoint_filter_width = if compact_endpoint_filter {
                    let count_width = endpoint_count_label.as_ref().map_or(0.0, |text| {
                        ui.fonts_mut(|fonts| {
                            fonts
                                .layout_no_wrap(
                                    text.clone(),
                                    egui::TextStyle::Small.resolve(ui.style()),
                                    ui.visuals().text_color(),
                                )
                                .size()
                                .x
                        })
                    });
                    let clear_width = if self.filter.is_empty() { 0.0 } else { 58.0 };
                    (ui.available_width()
                        - count_width
                        - clear_width
                        - ui.spacing().item_spacing.x * 2.0)
                        .clamp(120.0, 240.0)
                } else {
                    240.0
                };
                let edit = egui::TextEdit::singleline(&mut self.filter);
                let edit = if is_plan {
                    edit.id(plan_filter_id)
                } else if is_endpoint_analytics {
                    edit.id(endpoint_filter_id)
                } else {
                    edit
                };
                let response = ui.add(
                    edit.hint_text(filter_hint).desired_width(if is_model_statistics {
                        200.0
                    } else if compact_endpoint_filter {
                        compact_endpoint_filter_width
                    } else {
                        240.0
                    }),
                );
                let response = match label {
                    Some(label) => response.labelled_by(label.id),
                    None => {
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::TextInput,
                                ui.is_enabled(),
                                filter_label,
                            )
                        });
                        response
                    }
                };
                if is_model_statistics {
                    if let Some(snapshot) = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Model statistics") {
                        match snapshot["observability"]["scope"].as_str() {
                            None => { ui.small(translations::text(self.locale, "Server metric scope unavailable.")); }
                            Some(scope) if scope != self.metrics_period.as_str() => {
                                ui.small(translations::text(self.locale, "Reported metrics scope differs from selected period."));
                            }
                            _ => {}
                        }
                    }
                }
                if self.can_edit_context() && ctx.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::F)) {
                    response.request_focus();
                    response.scroll_to_me(None);
                }
                if response.changed() { self.refilter(); }
                if !self.filter.is_empty() {
                    let clear_response = ui.small_button(translations::text(self.locale, "Clear search"));
                    #[cfg(test)]
                    record_pointer_widget_probe(
                        ctx,
                        egui::Id::unique(("endpoint_clear_widget_probe", self.scope_id)),
                        &clear_response,
                        ui.clip_rect(),
                        ui.rect_contains_pointer(clear_response.rect),
                        ui.is_enabled(),
                        false,
                    );
                    if clear_response.clicked() {
                        self.filter.clear();
                        self.refilter();
                        response.request_focus();
                    }
                }
                if self.current() == "Endpoint analytics" {
                    if let Some(count) = endpoint_count_label {
                        ui.small(count);
                    }
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if self.current() == "Plan board" && theme::primary_button(ui, translations::text(self.locale, "Manage plans")).on_hover_text(translations::text(self.locale, "Create or edit a plan and its tasks")).clicked() { self.shell.expanded_actions = true; }
                    if self.current() == "Agent event stream" { ui.checkbox(&mut self.auto_live, translations::text(self.locale, "Follow live")); }
                });
            });
            }
            if self.current() == "Tasks" && !self.is_task_result() {
                ui.add_enabled_ui(self.can_edit_context(), |ui| self.operations(ui, ctx));
                ui.add_space(8.0);
            }
            if self.render_diagnostic_result(ui, ctx) {
                return;
            }
            if self.render_archive_result(ui, ctx) {
                return;
            }
            if self.render_model_comparison(ui, ctx) {
                return;
            }
            if self.render_benchmark_result(ui, ctx) {
                return;
            }
            if self.render_model_evaluation(ui) {
                return;
            }
            if self.render_laya_annotation_panel(ui) {
                return;
            }
            self.render_laya_capture_summary(ui);
            self.render_retrieval_review(ui, ctx);
            if self.snapshot_view == "Operator catalog" && !self.raw_view {
                ui.small(translations::text(self.locale, "Actions are ready. Choose an action above to view its result."));
                return;
            }
            if self.render_task_result(ui, ctx) {
                return;
            }
            if self.snapshot.is_none() && self.response_error.is_none()
                && (self.current() != "Tasks" || self.is_task_result()) {
                ui.add_space(16.0);
                if self.current_read_is_pending() {
                    ui.horizontal(|ui| { ui.spinner(); ui.label(translations::text(self.locale, "Loading current state…")); });
                } else if self.current() != "Agent event stream" {
                    let purpose = localized_view_description(self.locale, self.current());
                    let hint = translations::text(self.locale, "Use Refresh to load data for this view.");
                    theme::empty_state(ui, translations::text(self.locale, "No data loaded"),
                        &format!("{purpose} {hint}"));
                }
            }
            if self.current() == "Instruction compression" && self.snapshot_view == "Instruction review" && !self.raw_view {
                if let Some(receipt) = self.snapshot.as_ref() {
                    ui.heading(translations::text(self.locale, "Exact staged instruction review"));
                    ui.label(format!("{} {}", translations::text(self.locale, "Source:"), records::display(&receipt["source"])));
                    ui.label(format!("{} {} — {} B → {} B", translations::text(self.locale, "State:"), records::display(&receipt["status"]),
                        records::display(&receipt["original_bytes"]), records::display(&receipt["candidate_bytes"])));
                    ui.small(format!("{} {}", translations::text(self.locale, "Manifest SHA-256:"), records::display(&receipt["manifest_sha256"])));
                    ui.small(translations::text(self.locale, "Local semantic review is advisory. Compare actual text before approving; no new inference occurs on apply."));
                    let narrow = ui.available_width() < 800.0;
                    let render_text = |ui: &mut egui::Ui, key: &str, heading: &str, copy_label: &str| {
                        ui.heading(heading);
                        let text = receipt[key].as_str().unwrap_or("");
                        if ui.button(copy_label).clicked() { ui.ctx().copy_text(text.to_owned()); }
                        let lines: Vec<&str> = text.lines().collect();
                        let row_height = ui.text_style_height(&egui::TextStyle::Monospace) + 3.0;
                        egui::ScrollArea::horizontal().id_salt(("instruction_review", key)).show(ui, |ui| {
                            show_virtual_rows(ui, viewport, content_viewport_top, row_height, lines.len(), |ui, range| {
                                for line in range {
                                    ui.add(egui::Label::new(egui::RichText::new(lines[line]).monospace())
                                        .wrap_mode(egui::TextWrapMode::Extend));
                                }
                            });
                        });
                    };
                    if narrow {
                        render_text(ui, "original", translations::text(self.locale, "Original"), translations::text(self.locale, "Copy original text"));
                        ui.separator();
                        render_text(ui, "candidate", translations::text(self.locale, "Candidate"), translations::text(self.locale, "Copy candidate text"));
                    } else {
                        ui.columns(2, |columns| {
                            render_text(&mut columns[0], "original", translations::text(self.locale, "Original"), translations::text(self.locale, "Copy original text"));
                            render_text(&mut columns[1], "candidate", translations::text(self.locale, "Candidate"), translations::text(self.locale, "Copy candidate text"));
                        });
                    }
                }
                return;
            }
            if self.snapshot_view == "Trace content" {
                if let Some(page) = self.snapshot.as_ref().and_then(|response| response.get("content_page")) {
                    ui.label(format!("{} {} · {} {} · {} {} · {} {} · {} {}", translations::text(self.locale, "Stored content:"),
                        page["field"], translations::text(self.locale, "offset"), page["offset"], translations::text(self.locale, "next"),
                        page["next_offset"], translations::text(self.locale, "more"), page["has_more"], translations::text(self.locale, "storage truncated"), page["storage_truncated"]));
                    if page["has_more"] == true && ui.button(translations::text(self.locale, "Use next content offset")).clicked() {
                        if let Some(offset) = page["next_offset"].as_i64() { self.trace_content_offset = offset; }
                    }
                    match page["text"].as_str() {
                        Some(text) if !text.is_empty() => {
                            if ui.button(translations::text(self.locale, "Copy sensitive content")).clicked() { ui.ctx().copy_text(text.to_owned()); }
                            ui.add(egui::Label::new(egui::RichText::new(text).monospace()).wrap());
                        }
                        Some("") if page["total_chars"] == 0 => {
                            ui.label(translations::text(self.locale, "No captured characters in this field."));
                        }
                        _ => {
                            ui.label(translations::text(self.locale, "Stored content unavailable"));
                        }
                    }
                    return;
                }
            }
            if !self.raw_view && self.snapshot_view == self.current() {
                if let Some(snapshot) = &self.snapshot {
                    open_filtered_requests = summary::render(
                        ui,
                        self.current(),
                        snapshot,
                        &mut self.selected_pricing_profile,
                        &mut self.request_period,
                        self.locale,
                    );
                    if self.current() == "Overview" {
                        if let Some(payload) = training_queue::controls(ui, snapshot, self.locale) {
                            self.submit(ui.ctx(), "Teacher queue".into(), payload);
                            return;
                        }
                        summary::render_live_telemetry(
                            ui,
                            &self.live_telemetry_samples,
                            self.auto_probe,
                            self.locale,
                        );
                    }
                    if self.current() == "Plan board" {
                        let can_select = self.can_edit_context();
                        let board = ui.push_id(("plan_board_scope", self.scope_id), |ui| {
                            work_board::render(ui, snapshot, self.locale, &mut self.board_filter,
                                &mut self.filter, &mut self.board_compact, can_select)
                        }).inner;
                        if let Some(out) = board {
                            if out.query_changed { self.refilter(); }
                            if let Some(card) = out.selected {
                                if self.select_plan_target(
                                    card["plan_id"].as_str().unwrap_or(""),
                                    card["task_id"].as_str().unwrap_or(""),
                                    card["plan_file_revision"].as_str().unwrap_or(""),
                                ) {
                                    self.record_detail = Some(card);
                                    self.submit(ctx, "Plan detail".into(), request("plan_detail", json!({"root":self.repo,"id":self.entity})));
                                }
                            }
                            return;
                        }
                    }
                    if self.current() == "Search workspaces" {
                        ui.label(translations::text(self.locale, "Read-only inventory. Unknown status is not proof of a missing index. No automatic removal."));
                        egui::ComboBox::from_label(translations::text(self.locale, "Workspace availability"))
                            .selected_text(match self.workspace_availability_filter.as_str() {
                                "available" => translations::text(self.locale, "Available"),
                                "missing" => translations::text(self.locale, "Reported missing"),
                                "unverified" => translations::text(self.locale, "Unverified"),
                                "unknown" => translations::text(self.locale, "Root unknown"),
                                _ => translations::text(self.locale, "All root states"),
                            })
                            .show_ui(ui, |ui| {
                                for (value, label) in [
                                    ("", translations::text(self.locale, "All root states")),
                                    ("available", translations::text(self.locale, "Available")),
                                    ("missing", translations::text(self.locale, "Reported missing")),
                                    ("unverified", translations::text(self.locale, "Unverified")),
                                    ("unknown", translations::text(self.locale, "Root unknown")),
                                ] {
                                    ui.selectable_value(
                                        &mut self.workspace_availability_filter,
                                        value.into(),
                                        label,
                                    );
                                }
                            });
                        ui.horizontal_wrapped(|ui| {
                            if ui.button(translations::text(self.locale, "Review indexes")).clicked() {
                                self.record_detail = records::workspace_review(snapshot);
                            }
                            review_raster = ui
                                .add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Review raster with vision")))
                                .clicked();
                        });
                    }
                    let show_endpoint_rankings = self.current() == "Endpoint analytics"
                        && self.endpoint_scope != "unused"
                        && ui.data_mut(|data| {
                            data.get_temp::<bool>(Self::endpoint_rankings_id(
                                self.scope_id,
                                &self.endpoint_scope,
                            ))
                            .unwrap_or(false)
                        });
                    if show_endpoint_rankings {
                        ui.small(translations::text(self.locale, "Up to 5 matches per ranking · API and MCP calls can run without a model."));
                        self.render_endpoint_benchmarks(ui);
                    }
                    if let Some(table) = inventory_records(self.current(), snapshot)
                        .filter(|_| self.current() != "Memory" || memory_panel == "search")
                    {
                        let repository_memory_scope = self.current() == "Memory"
                            && self.memory_scope == "repository";
                        let mut repository_identity_unavailable = false;
                        let repository_project_id = if repository_memory_scope {
                            if self.repo.trim().is_empty()
                                || self.current_read_is_pending()
                                || self.response_error.is_some()
                                || snapshot["success"] != true
                            {
                                repository_identity_unavailable = !table.values.is_empty();
                                None
                            } else {
                                match memory_repository_project_id(&table.values, &self.repo) {
                                    Ok(project_id) => project_id.map(str::to_owned),
                                    Err(()) => {
                                        repository_identity_unavailable = !table.values.is_empty();
                                        None
                                    }
                                }
                            }
                        } else { None };
                        if repository_memory_scope && repository_identity_unavailable {
                            ui.small(translations::text(self.locale,
                                "Repository memory identity is missing or inconsistent. Selection is disabled."));
                        }
                        let loaded_count = table.values.len();
                        let records_available = table.present
                            && (snapshot["success"] != false || !table.values.is_empty());
                        let needle = if self.current() == "Trace index" {
                            String::new()
                        } else {
                            self.filter.to_lowercase()
                        };
                        let mut filtered: Vec<&Value> = table.values.into_iter().filter(|item| {
                            needle.is_empty() || item.to_string().to_lowercase().contains(&needle)
                                || match self.current() {
                                    "Recent errors" => item["error_type"].as_str().is_some_and(|name|
                                        inspector::diagnostic_error_name(self.locale, name).to_lowercase().contains(&needle)),
                                    "Recovery journal" => item["action"].as_str().is_some_and(|name|
                                        inspector::journal_action_name(self.locale, name).to_lowercase().contains(&needle)),
                                    "Audit" => records::telemetry_outcome(self.locale, item).to_lowercase().contains(&needle)
                                        || item["action"].as_str().and_then(|action| views::known_request_action_label(self.locale, action))
                                            .is_some_and(|title| title.to_lowercase().contains(&needle)),
                                    _ => false,
                                }
                        }).collect();
                        if self.current() == "Memory" {
                            filtered.retain(|item| memory_record_id_for_scope(
                                item, &self.memory_scope, &self.memory_scope_id, &self.repo,
                                repository_project_id.as_deref(),
                            ).is_some());
                            if !self.reason.trim().is_empty() {
                                ui.small(translations::text(self.locale,
                                    "A quarantine reason is in progress. Clear it before selecting a memory record."));
                            }
                        }
                        if self.current() == "Endpoint analytics" {
                            filtered.retain(|item| {
                                records::endpoint_matches(item, &self.endpoint_scope)
                                    && records::endpoint_type_matches(item, &self.endpoint_type)
                            });
                            records::sort_records(&mut filtered, &self.endpoint_sort, self.endpoint_desc);
                        }
                        if self.current() == "Search workspaces" {
                            filtered.retain(|item| {
                                records::workspace_matches_availability(
                                    item,
                                    &self.workspace_availability_filter,
                                )
                            });
                        }
                        if self.current() == "Requests" {
                            let now_epoch_seconds = if self.request_period.is_empty() {
                                None
                            } else {
                                std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .ok()
                                    .map(|duration| duration.as_secs_f64())
                            };
                            let fields_match = self.request_fields.predicate();
                            filtered.retain(|item| {
                                records::request_matches(item, &self.request_status, &self.request_action)
                                    && fields_match(item)
                                    && (self.request_period.is_empty()
                                        || now_epoch_seconds.is_some_and(|now| {
                                            records::request_period_matches(item, &self.request_period, now)
                                        }))
                            });
                            records::sort_records(&mut filtered, &self.request_sort, self.request_desc);
                        }
                        #[cfg(test)]
                        if matches!(self.current(), "Requests" | "Active requests") {
                            let gate_probe = RecordFocusRenderGateProbe {
                                current: self.current().to_owned(),
                                snapshot_view: self.snapshot_view.clone(),
                                snapshot_matches: self.snapshot_view == self.current(),
                                pending_read: self.current_read_is_pending(),
                                response_error_present: self.response_error.is_some(),
                                table_present: table.present,
                                records_available,
                                filtered_request_ids: filtered.iter()
                                    .filter_map(|record| records::recovery_request_id(record).map(str::to_owned))
                                    .collect(),
                            };
                            ctx.data_mut(|data| data.insert_temp(
                                egui::Id::unique(("record_focus_render_gate_probe", self.scope_id, self.page, self.view)),
                                gate_probe,
                            ));
                        }
                        if self.current() == "Agent event stream" {
                            filtered.retain(|item| {
                                records::event_matches_filters(
                                    item,
                                    &self.event_kind_filter,
                                    &self.event_severity_filter,
                                    &self.event_source_filter,
                                )
                            });
                        }
                        if self.current() == "Trace index" {
                            filtered.retain(|item| records::trace_matches(item, &self.trace_query));
                            records::sort_trace_records(&mut filtered, &self.trace_sort);
                            let matched = filtered.first().filter(|item| {
                                filtered.len() == 1
                                    && snapshot["total"] == 1
                                    && !self.trace_request_id.is_empty()
                                    && item["request_id"].as_str() == Some(self.trace_request_id.as_str())
                            });
                            if let Some(id) = matched.and_then(|item| linked_trace(item)) {
                                let label = match self.locale {
                                    settings::Locale::Czech => "Uchovaný obsah",
                                    settings::Locale::English => "Retained content",
                                };
                                ui.push_id(("trace_retained_actions", self.scope_id, id), |ui| {
                                    egui::CollapsingHeader::new(label)
                                        .default_open(false)
                                        .show(ui, |ui| {
                                            ui.horizontal_wrapped(|ui| {
                                                for (label, field) in [("Read retained input", "request"), ("Read retained output", "output")] {
                                                    if ui.add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, label))).clicked() {
                                                        open_task_payload = Some((id.to_owned(), field));
                                                    }
                                                }
                                            });
                                        });
                                });
                            }
                        }
                        let plan_list = self.current() == "Plans" && records_available && self.filter.is_empty()
                            && snapshot["offset"].as_u64().is_some() && snapshot["success"] == true;
                        if !plan_list && self.current() != "Endpoint analytics" {
                        let compact_request_reset = self.current() == "Requests"
                            && !self.raw_view
                            && ui.available_width() < 640.0;
                        let compact_active_filter_count = if compact_request_reset {
                            crate::views::request_history_filter_count(
                                &self.request_fields,
                                &self.filter,
                                &self.request_status,
                                &self.request_action,
                                &self.request_period,
                            )
                        } else {
                            0
                        };
                        let compact_request_summary = self.current() == "Requests"
                            && ui.available_width() < 420.0;
                        let mut compact_reset_clicked = false;
                        let show_empty_record_count = !records_available
                            || !filtered.is_empty()
                            || loaded_count > 0
                            || self.current() == "Requests";
                        ui.horizontal_wrapped(|ui| {
                            if ui.available_width() >= 540.0 {
                                ui.spacing_mut().item_spacing.x = 14.0;
                            }
                            if self.current() != "Requests" && show_empty_record_count {
                                let heading = match self.current() {
                                    "Tasks" => "Tasks",
                                    "Session briefing" => "Active task preview",
                                    _ => "Records",
                                };
                                ui.label(egui::RichText::new(translations::text(self.locale, heading)).size(13.0).strong());
                            }
                            let summary = if !show_empty_record_count {
                                String::new()
                            } else if !records_available {
                                translations::text(self.locale, "Records unavailable").to_owned()
                            } else if compact_request_summary && compact_active_filter_count > 0 {
                                format!("{}/{}", filtered.len(), loaded_count)
                            } else if filtered.len() == loaded_count && self.locale == settings::Locale::Czech {
                                format!("Načteno {loaded_count}")
                            } else if filtered.len() == loaded_count {
                                format!("{} {}", loaded_count, translations::text(self.locale, "loaded"))
                            } else {
                                translations::text(self.locale, "Showing {shown} of {loaded}")
                                    .replace("{shown}", &filtered.len().to_string())
                                    .replace("{loaded}", &loaded_count.to_string())
                            };
                            let summary = if !summary.is_empty() && self.current() == "Requests" {
                                format!(
                                    "{summary} · {}",
                                    translations::text(self.locale, "Across all projects")
                                )
                            } else {
                                summary
                            };
                            if !summary.is_empty() {
                                let summary = ui.small(summary);
                                if self.current() == "Requests" {
                                    let page_scope = translations::text(
                                        self.locale,
                                        "Search covers retained history; other filters apply to the loaded page.",
                                    );
                                    let tooltip = if compact_request_summary
                                        && compact_active_filter_count > 0
                                    {
                                        format!(
                                            "{page_scope} · {}: {}",
                                            translations::text(self.locale, "Active filters"),
                                            compact_active_filter_count,
                                        )
                                    } else {
                                        page_scope.to_owned()
                                    };
                                    summary.on_hover_text(tooltip);
                                }
                            }
                            let compact_reset_available = compact_active_filter_count > 0
                                || self.telemetry_before != 0
                                || !self.telemetry_page_back.is_empty();
                            if compact_request_reset && compact_reset_available {
                                if !compact_request_summary && compact_active_filter_count > 0 {
                                    ui.small(crate::views::request_history_active_filter_label(
                                        self.locale,
                                        compact_active_filter_count,
                                    ));
                                }
                                let reset = ui.button(translations::text(
                                    self.locale,
                                    "Reset filters",
                                ));
                                let reset = if compact_request_summary {
                                    reset.on_hover_text(format!(
                                        "{}: {}",
                                        translations::text(self.locale, "Active filters"),
                                        compact_active_filter_count,
                                    ))
                                } else {
                                    reset
                                };
                                reset.widget_info(|| {
                                    egui::WidgetInfo::labeled(
                                        egui::Role::Button,
                                        ui.is_enabled(),
                                        translations::text(self.locale, "Reset filters"),
                                    )
                                });
                                compact_reset_clicked = reset.clicked();
                            }
                            if !matches!(self.current(), "Requests" | "Endpoint analytics") && records_available && !filtered.is_empty() {
                                ui.add(egui::Label::new(egui::RichText::new(translations::text(self.locale, "Select to open details")).size(12.0).color(theme::muted(ui))).truncate());
                            }
                        });
                        if compact_reset_clicked {
                            self.reset_request_history_controls(ctx);
                            ctx.request_repaint();
                            return;
                        }
                        }
                        if snapshot["success"] == true && !table.present {
                            ui.colored_label(
                                ui.visuals().warn_fg_color,
                                translations::text(self.locale, "Response did not include the expected record collection."),
                            );
                        }
                        if self.current() == "Plans" && snapshot["count"].as_u64().zip(snapshot["desktop_list_limit"].as_u64())
                            .is_some_and(|(count, limit)| count >= limit) {
                            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Plan list reached its bound. Narrow the server search or increase the limit."));
                        }
                        if show_endpoint_rankings {
                            return;
                        }
                        if self.current() == "Session briefing" && records_available {
                            let preview = &snapshot["active_tasks_preview"];
                            if !preview.is_null() && preview["complete"] != true {
                                ui.small(global_tasks::briefing_incomplete_label(self.locale));
                            }
                            if loaded_count == 0 {
                                if preview.is_null() || preview["complete"] == true {
                                    ui.small(translations::text(self.locale, "No active tasks in this preview."));
                                }
                                return;
                            }
                        }
                        if filtered.is_empty() && records_available && !plan_list {
                            let trace_query_active = self.current() == "Trace index"
                                && !self.trace_query.trim().is_empty();
                            let suppress_redundant_empty = loaded_count == 0
                                && self.filter.is_empty()
                                && !self.raw_view
                                && matches!(self.current(), "Model statistics" | "Agent statistics" | "Cache layers" | "Execution routes" | "Laya" | "Laya capture");
                            let run_history_waiting_for_task = self.current() == "Run history"
                                && self.entity.trim().is_empty();
                            if suppress_redundant_empty || run_history_waiting_for_task {
                                return;
                            }
                            let mut clear_search = false;
                            let mut clear_task_search = false;
                            let task_inventory = self.current() == "Tasks";
                            let compact_empty_inventory = matches!(self.current(), "Incidents" | "File leases" | "Semaphores" | "Worktrees");
                            let local_filter_active = !self.filter.is_empty() || trace_query_active;
                            let incident_server_filter_active = loaded_count == 0
                                && self.current() == "Incidents"
                                && !self.incident_status.trim().is_empty();
                            let mut list_incidents_all_states = false;
                            let task_search_active = !self.task_query.trim().is_empty() || !self.task_status.is_empty();
                            if compact_empty_inventory {
                                let title = if local_filter_active {
                                    translations::text(self.locale, "No loaded rows match the local text filter.")
                                } else if incident_server_filter_active {
                                    translations::text(self.locale, "No incidents in these results.")
                                } else if self.current() == "Incidents" {
                                    translations::text(self.locale, "No incidents in this list.")
                                } else if self.current() == "File leases" {
                                    translations::text(self.locale, "No file leases in this list.")
                                } else if self.current() == "Semaphores" {
                                    translations::text(self.locale, "No semaphores in this list.")
                                } else {
                                    translations::text(self.locale, "No worktrees in this list.")
                                };
                                theme::empty_state(ui, title, localized_view_description(self.locale, self.current()));
                                if incident_server_filter_active {
                                    if ui.button(translations::text(self.locale, "List incidents in all states")).clicked() {
                                        list_incidents_all_states = true;
                                    }
                                } else if local_filter_active
                                    && ui.button(translations::text(self.locale, "Clear text filter")).clicked()
                                {
                                    clear_search = true;
                                }
                            } else {
                            let active_request_count_zero = self.current() == "Active requests"
                                && snapshot["success"] == true
                                && snapshot["snapshot_stale"] != true
                                && snapshot["snapshot_warming"] != true
                                && snapshot["outcome_unknown"] != true
                                && snapshot["partial"] != true
                                && snapshot["degraded"] != true
                                && snapshot["hub_online"] != false
                                && snapshot["observability"]["enabled"] != false
                                && snapshot["dependency_status"]["telemetry.summary"]["stale"] != true
                                && snapshot["dependency_status"]["telemetry.summary"]["degraded"] != true
                                && snapshot["observability"]["active_request_count"].as_u64() == Some(0)
                                && snapshot["observability"]["active_requests_offset"].as_u64() == Some(0)
                                && snapshot["observability"]["active_requests_has_more"] != true;
                            let scheduler = &snapshot["scheduler"];
                            let scheduler_enabled = scheduler["enabled"] != false
                                && snapshot["success"] == true
                                && snapshot["snapshot_stale"] != true
                                && snapshot["snapshot_warming"] != true
                                && snapshot["outcome_unknown"] != true
                                && snapshot["partial"] != true
                                && snapshot["degraded"] != true
                                && snapshot["hub_online"] != false;
                            let queue_count = scheduler["pending_jobs_total"].as_u64()
                                .or_else(|| scheduler["queued"].as_u64())
                                .or_else(|| scheduler["pending_jobs"].as_array().and_then(|rows| {
                                    (scheduler["pending_jobs_truncated"] != true && scheduler["has_more"] != true)
                                        .then_some(rows.len() as u64)
                                }));
                            let running_count = scheduler["inflight"].as_u64()
                                .or_else(|| scheduler["inflight_jobs"].as_array().and_then(|rows| {
                                    (scheduler["inflight_jobs_truncated"] != true && scheduler["has_more"] != true)
                                        .then_some(rows.len() as u64)
                                }));
                            let trace_empty_copy = if trace_query_active
                                && snapshot["success"] == true
                                && snapshot["partial"] != true
                                && snapshot["outcome_unknown"] != true
                                && snapshot["degraded"] != true
                                && snapshot["snapshot_stale"] != true
                                && snapshot["snapshot_warming"] != true
                            {
                                Some(("No traces match this query", "No trace rows match the current search. Reset trace filters to broaden the search."))
                            } else if trace_query_active {
                                Some(("Trace results are incomplete", "This response does not establish whether traces match this query."))
                            } else if self.current() == "Trace index" && loaded_count == 0 {
                                Some(("No trace records returned", "No trace records are available in this response."))
                            } else {
                                None
                            };
                            let route_empty_copy = if loaded_count == 0 && !local_filter_active {
                                match self.current() {
                                    "Active requests" if active_request_count_zero => Some(("No active requests", "The server reports no active requests right now.")),
                                    "Active requests" => Some(("No active request rows returned", "This response does not confirm whether requests are running.")),
                                    "Scheduler queue" if scheduler_enabled && queue_count == Some(0) => Some(("No queued scheduler jobs", "The scheduler reports no pending jobs.")),
                                    "Scheduler queue" => Some(("No scheduler queue rows returned", "No queue rows are listed in this response.")),
                                    "Scheduler running" if scheduler_enabled && running_count == Some(0) => Some(("No running scheduler jobs", "The scheduler reports no running jobs.")),
                                    "Scheduler running" => Some(("No running scheduler rows returned", "No running job rows are listed in this response.")),
                                    "Run history" => Some(("No run events recorded for this task", "The selected task has no run events in this response.")),
                                    "Endpoint analytics" if snapshot["success"] == true
                                        && snapshot["partial"] != true
                                        && snapshot["degraded"] != true
                                        && snapshot["outcome_unknown"] != true
                                        && snapshot["snapshot_stale"] != true
                                        && snapshot["snapshot_warming"] != true =>
                                        Some(("No endpoint rows returned", "The endpoint report returned no rows. Change the project scope or refresh to check again.")),
                                    "Endpoint analytics" =>
                                        Some(("Endpoint results are incomplete", "The response is partial or its freshness is unverified; an empty endpoint list does not confirm that no endpoint records exist.")),
                                    "Recent errors" if snapshot["success"] == true && snapshot["partial"] != true
                                        && snapshot["snapshot_stale"] != true && snapshot["degraded"] != true
                                        && snapshot["snapshot_warming"] != true && snapshot["outcome_unknown"] != true =>
                                        Some(("No errors in this response", "Refresh to check for new entries or open Service logs for earlier events.")),
                                    _ => None,
                                }
                            } else {
                                None
                            };
                            let response_incomplete = snapshot["success"] != true
                                || snapshot["partial"] == true
                                || snapshot["degraded"] == true
                                || snapshot["outcome_unknown"] == true
                                || snapshot["snapshot_stale"] == true
                                || snapshot["snapshot_warming"] == true;
                            let diagnostic_empty = if loaded_count == 0 && !local_filter_active && !response_incomplete {
                                match (self.current(), self.locale) {
                                    ("Audit", settings::Locale::Czech) => Some(("V auditu nejsou žádné události", "Po další akci obnovte seznam.")),
                                    ("Audit", _) => Some(("No audit events returned", "Refresh after your next operation.")),
                                    ("Process sessions", settings::Locale::Czech) => Some(("Žádné relace v tomto období", "Vyberte delší období metrik a obnovte seznam.")),
                                    ("Process sessions", _) => Some(("No sessions in this period", "Choose a longer metrics period and refresh.")),
                                    ("Recovery journal", settings::Locale::Czech) => Some(("Žádné záznamy obnovy", "Rozšiřte období nebo vyberte všechny stavy.")),
                                    ("Recovery journal", _) => Some(("No recovery entries returned", "Try a longer period or select all states.")),
                                    _ => None,
                                }
                            } else { None };
                            let route_empty_copy = trace_empty_copy.or(route_empty_copy).or(diagnostic_empty);
                            let request_search_empty = self.current() == "Requests"
                                && !self.filter.trim().is_empty()
                                && loaded_count == 0;
                            let task_inventory_loading = self.task_inventory_loading();
                            let memory_view = self.current() == "Memory";
                            theme::card(ui).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(theme::title(if task_inventory {
                                    if task_search_active || loaded_count > 0 { translations::text(self.locale, "No tasks match this search") } else { translations::text(self.locale, "Start with a clear outcome") }
                                } else if memory_view && loaded_count == 0 && !response_incomplete && !local_filter_active {
                                    if self.locale == settings::Locale::Czech { "Hledání v paměti nevrátilo žádné záznamy" } else { "No memory entries returned" }
                                } else if request_search_empty && response_incomplete {
                                    translations::text(self.locale, "Records unavailable")
                                } else if let Some((title, _)) = route_empty_copy {
                                    translations::text(self.locale, title)
                                } else if local_filter_active {
                                    translations::text(self.locale, "No matching records")
                                } else if loaded_count == 0 { translations::text(self.locale, "No records returned") } else { translations::text(self.locale, "No matching records") }, 18.0));
                                ui.label(if task_inventory && !task_search_active && loaded_count == 0 {
                                    translations::text(self.locale, "Choose New task to describe what you want to achieve and how you will check the result.")
                                } else if task_inventory {
                                    translations::text(self.locale, "Try a different goal, choose another state, or clear the search.")
                                } else if memory_view && loaded_count == 0 && !response_incomplete && !local_filter_active {
                                    if self.locale == settings::Locale::Czech {
                                        "Zkuste kratší dotaz nebo ověřte, že hledáte ve správném projektu."
                                    } else {
                                        "Try a shorter query or check that you’re searching the right project."
                                    }
                                } else if request_search_empty && response_incomplete {
                                    translations::text(self.locale, "The response is partial or its freshness is unverified; an empty list does not confirm that no records exist.")
                                } else if request_search_empty {
                                    translations::text(self.locale, "This request returned an empty list. Review the search and filters, or refresh for current data.")
                                } else if let Some((_, detail)) = route_empty_copy {
                                    translations::text(self.locale, detail)
                                } else if local_filter_active {
                                    translations::text(self.locale, "No returned rows match the current text filter.")
                                } else if loaded_count == 0 {
                                    translations::text(self.locale, if snapshot["success"] != true
                                        || snapshot["partial"] == true
                                        || snapshot["degraded"] == true
                                        || snapshot["outcome_unknown"] == true
                                        || snapshot["snapshot_stale"] == true
                                        || snapshot["snapshot_warming"] == true
                                    {
                                        "The response is partial or its freshness is unverified; an empty list does not confirm that no records exist."
                                    } else {
                                        "This request returned an empty list. Review the search and filters, or refresh for current data."
                                    })
                                } else {
                                    translations::text(self.locale, "The loaded records do not match the current filters. Adjust the search to see more.")
                                });
                                ui.horizontal_wrapped(|ui| {
                                    if !self.filter.is_empty() && ui.button(translations::text(self.locale, "Clear text filter")).clicked() { clear_search = true; }
                                    if task_inventory {
                                        if task_search_active && ui.add_enabled(!task_inventory_loading, egui::Button::new(translations::text(self.locale, "Clear task search"))).clicked() { clear_task_search = true; }
                                    } else if trace_query_active && ui.button(translations::text(self.locale, "Review actions & filters")).clicked() { self.shell.expanded_actions = true; }
                                    else if !memory_view && route_empty_copy.is_none() && loaded_count == 0
                                        && !local_filter_active && !response_incomplete
                                        && ui.button(translations::text(self.locale, "Review actions & filters")).clicked() { self.shell.expanded_actions = true; }
                                });
                            });
                            }
                            if clear_search { self.filter.clear(); self.refilter(); }
                            if list_incidents_all_states {
                                self.incident_status.clear();
                                self.clear_response();
                                self.refresh(ctx);
                                return;
                            }
                            if clear_task_search {
                                self.task_query.clear(); self.task_status.clear(); self.task_offset = 0; self.task_back.clear();
                                self.clear_response(); self.refresh(ctx);
                            }
                            return;
                        }
                        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                            .ok().map(|duration| duration.as_secs_f64());
                        let request_content_width = ui.available_width();
                        let compact_request_history_table = self.current() == "Requests"
                            && (640.0..760.0).contains(&request_content_width);
                        let narrow_request_history = self.current() == "Requests" && request_content_width < 640.0;
                        let mid_request_history = narrow_request_history
                            && request_content_width >= 500.0;
                        let mid_request_row_widths = mid_request_history.then(|| {
                            let outcome = 118.0;
                            let age = 72.0;
                            let duration = 65.0;
                            let trace = 62.0;
                            let action = (request_content_width - outcome - age - duration - trace - 24.0 - 8.0)
                                .max(0.0);
                            (action, outcome, age, duration, trace)
                        });
                        let request_filter_active = self.current() == "Requests"
                            && (!self.filter.is_empty()
                                || (!self.request_status.is_empty() && self.request_status != "all")
                                || !self.request_action.is_empty() || !self.request_period.is_empty()
                                || self.request_fields.active_count() > 0);
                        let focus_restore_index = if self.snapshot_view == self.current()
                            && !self.current_read_is_pending()
                            && self.response_error.is_none()
                            && records_available
                        {
                            pending_record_focus_index(
                                ctx, self.scope_id, self.page, self.view, self.current(), &filtered, &self.repo,
                            )
                        } else { None };
                        let mut selected = if self.current() == "Tasks" {
                            Self::task_inventory_cards(ui, self.locale, &filtered, self.can_edit_context())
                        } else if self.current() == "Plans" {
                            self.plan_inventory_rows(ui, &filtered, &mut plan_lifecycle_choice)
                        } else if matches!(self.current(), "Semaphores" | "File leases" | "Worktrees") {
                            self.coordination_rows(ui, &filtered)
                        } else { None };
                        if narrow_request_history {
                            let row_spacing_y = ui.spacing().item_spacing.y;
                            if mid_request_history {
                                ui.spacing_mut().item_spacing.y = (row_spacing_y - 2.0).max(0.0);
                            }
                            for (index, item) in filtered.iter().enumerate() {
                                let displayed = inspector::sanitized_record(item);
                                let agent = records::field(item, "agent")
                                    .as_str().filter(|name| !name.trim().is_empty());
                                let model = records::field(item, "model")
                                    .as_str().filter(|name| !name.trim().is_empty());
                                let root = records::field(item, "root")
                                    .as_str().filter(|path| !path.trim().is_empty());
                                let action = self.request_action_title(item["action"].as_str().unwrap_or(""));
                                let outcome = request_outcome_text(self.locale, item);
                                let duration = records::field(&displayed, "duration_ms");
                                let created_at_field = records::field(&displayed, "created_at");
                                let created_at = records::localized_relative_time(self.locale, "created_at", created_at_field, now);
                                let request_id = records::recovery_request_id(item);
                                if mid_request_history {
                                    let (action_width, outcome_width, age_width, duration_width, trace_width) =
                                        mid_request_row_widths.expect("Mid-width request columns are measured before rendering rows");
                                    ui.push_id(("request_history_row", self.scope_id, index, request_id.unwrap_or("")), |ui| {
                                        ui.horizontal_wrapped(|ui| {
                                            ui.spacing_mut().item_spacing.x = 6.0;
                                            let mut details = vec![action.clone()];
                                            for (label, value) in [
                                                ("agent", agent),
                                                ("model", model),
                                                ("root", root),
                                            ] {
                                                if let Some(value) = value {
                                                    details.push(format!(
                                                        "{}: {value}",
                                                        records::localized_column_label(self.locale, label)
                                                    ));
                                                }
                                            }
                                            if let Some(request_id) = request_id {
                                                details.push(format!(
                                                    "{}: {request_id}",
                                                    records::localized_column_label(self.locale, "request_id")
                                                ));
                                            }
                                            let accessible_action = request_id.map_or_else(
                                                || action.clone(),
                                                |request_id| request_detail_accessible_label(self.locale, &action, request_id),
                                            );
                                            let can_navigate = self.can_navigate();
                                            let response = ui
                                                .add_enabled_ui(can_navigate, |ui| {
                                                    ui.add_sized(
                                                        [action_width, 28.0],
                                                        egui::Button::new(
                                                            egui::RichText::new(&action)
                                                                .color(theme::accent(ui)),
                                                        )
                                                        .truncate(),
                                                    )
                                                })
                                                .inner
                                                .on_hover_text(details.join("\n"));
                                            response.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Button,
                                                can_navigate,
                                                &accessible_action,
                                            ));
                                            self.restore_record_row_focus(ui, &response, "Requests", item);
                                            if focus_restore_index == Some(index) {
                                                ui.scroll_to_rect(response.rect, Some(egui::Align::Center));
                                            }
                                            if response.clicked() {
                                                selected = Some((**item).clone());
                                            }

                                            let outcome_response = ui
                                                .allocate_ui_with_layout(
                                                    egui::vec2(outcome_width, 28.0),
                                                    egui::Layout::left_to_right(egui::Align::Center),
                                                    |ui| {
                                                        ui.set_width(outcome_width);
                                                        ui.set_min_width(outcome_width);
                                                        ui.set_max_width(outcome_width);
                                                        theme::badge(
                                                            ui,
                                                            &outcome,
                                                            theme::state_color(ui, records::request_outcome_label(item)),
                                                        )
                                                        .on_hover_text(&outcome)
                                                    },
                                                )
                                                .inner;
                                            outcome_response.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Label,
                                                true,
                                                &outcome,
                                            ));

                                            let time_text = created_at.as_deref().unwrap_or("—");
                                            let time_response = ui
                                                .add_sized(
                                                    [age_width, 28.0],
                                                    egui::Label::new(egui::RichText::new(time_text).size(12.0)).truncate(),
                                                )
                                                .on_hover_text(records::display(created_at_field));
                                            time_response.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Label,
                                                true,
                                                time_text,
                                            ));

                                            let (duration_text, full_duration_ms) =
                                                request_duration_labels(duration);
                                            let mut source_details = Vec::new();
                                            for (label, value) in [
                                                ("agent", agent),
                                                ("model", model),
                                                ("root", root),
                                            ] {
                                                if let Some(value) = value {
                                                    source_details.push(format!(
                                                        "{}: {value}",
                                                        records::localized_column_label(self.locale, label)
                                                    ));
                                                }
                                            }
                                            let duration_accessible = if source_details.is_empty() {
                                                full_duration_ms.clone()
                                            } else {
                                                format!("{} · {}", full_duration_ms, source_details.join(" · "))
                                            };
                                            let duration_hover = if source_details.is_empty() {
                                                full_duration_ms.clone()
                                            } else {
                                                format!("{}\n{}", full_duration_ms, source_details.join("\n"))
                                            };
                                            let duration_response = ui
                                                .add_sized(
                                                    [duration_width, 28.0],
                                                    egui::Label::new(egui::RichText::new(&duration_text).monospace().size(12.0)).truncate(),
                                                )
                                                .on_hover_text(duration_hover);
                                            duration_response.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Label,
                                                true,
                                                &duration_accessible,
                                            ));

                                            if let Some(request_id) = request_id {
                                                let accessible = request_trace_accessible_label(self.locale, request_id);
                                                let response = ui
                                                    .add_enabled(
                                                        can_navigate,
                                                        egui::Button::new(translations::text(self.locale, "Trace"))
                                                            .min_size(egui::vec2(trace_width, 28.0)),
                                                    )
                                                    .on_hover_text(request_id);
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Button,
                                                    can_navigate,
                                                    &accessible,
                                                ));
                                                #[cfg(test)]
                                                record_pointer_widget_probe(
                                                    ctx,
                                                    egui::Id::unique(("request_trace_row_widget_probe", self.scope_id, request_id)),
                                                    &response,
                                                    ui.clip_rect(),
                                                    ui.rect_contains_pointer(response.rect),
                                                    can_navigate,
                                                    false,
                                                );
                                                if response.clicked() {
                                                    open_request_trace = Some(request_id.to_owned());
                                                }
                                            } else {
                                                let model_text = model.unwrap_or("—");
                                                let response = ui
                                                    .add_sized(
                                                        [trace_width, 28.0],
                                                        egui::Label::new(model_text).truncate(),
                                                    )
                                                    .on_hover_text(model_text);
                                                if model.is_some() {
                                                    response.widget_info(|| egui::WidgetInfo::labeled(
                                                        egui::Role::Label,
                                                        true,
                                                        model_text,
                                                    ));
                                                }
                                            }
                                        });
                                    });
                                } else {
                                ui.push_id(("request_history_row", self.scope_id, index, request_id.unwrap_or("")), |ui| ui.vertical(|ui| {
                                    ui.spacing_mut().item_spacing.y = 4.0;
                                    let outcome_color = ui.visuals().text_color();
                                    let outcome_width = ui.fonts_mut(|fonts| {
                                        fonts.layout_no_wrap(
                                            outcome.clone(),
                                            egui::FontId::proportional(12.0),
                                            outcome_color,
                                        ).size().x + 16.0
                                    }).min(ui.available_width());
                                    ui.horizontal(|ui| {
                                        let action_width = (ui.available_width()
                                            - outcome_width
                                            - ui.spacing().item_spacing.x)
                                            .max(72.0);
                                        let can_navigate = self.can_navigate();
                                        let response = ui
                                            .add_enabled_ui(can_navigate, |ui| {
                                                ui.add_sized(
                                                    [action_width, 28.0],
                                                    egui::Button::new(
                                                        egui::RichText::new(&action)
                                                            .color(theme::accent(ui)),
                                                    )
                                                    .truncate(),
                                                )
                                            })
                                            .inner
                                            .on_hover_text(&action);
                                        if let Some(request_id) = request_id {
                                            let accessible = request_detail_accessible_label(self.locale, &action, request_id);
                                            response.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Button, can_navigate, &accessible,
                                            ));
                                        }
                                        self.restore_record_row_focus(ui, &response, "Requests", item);
                                        if focus_restore_index == Some(index) {
                                            ui.scroll_to_rect(response.rect, Some(egui::Align::Center));
                                        }
                                        if response.clicked() {
                                            selected = Some((**item).clone());
                                        }
                                        theme::badge(ui, &outcome, theme::state_color(ui, records::request_outcome_label(item)));
                                    });
                                    ui.horizontal_wrapped(|ui| {
                                        if let Some(time) = created_at {
                                            ui.weak(time).on_hover_text(records::display(created_at_field));
                                        }
                                        if duration.is_number() {
                                            ui.small(format!("{} ms", concise_duration_ms(duration)));
                                        }
                                        if let Some(agent) = agent {
                                            let agent_name = agent.rsplit(['/', '\\']).next().unwrap_or(agent);
                                            ui.small(agent_name).on_hover_text(agent);
                                        }
                                        if let Some(request_id) = request_id {
                                            let accessible = request_trace_accessible_label(self.locale, request_id);
                                            let can_navigate = self.can_navigate();
                                            let response = ui.add_enabled(
                                                can_navigate,
                                                egui::Button::new(translations::text(self.locale, "Trace")).small(),
                                            ).on_hover_text(request_id);
                                            response.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Button, can_navigate, &accessible,
                                            ));
                                            #[cfg(test)]
                                            record_pointer_widget_probe(
                                                ctx,
                                                egui::Id::unique(("request_trace_row_widget_probe", self.scope_id, request_id)),
                                                &response,
                                                ui.clip_rect(),
                                                ui.rect_contains_pointer(response.rect),
                                                can_navigate,
                                                false,
                                            );
                                            if response.clicked() {
                                                open_request_trace = Some(request_id.to_owned());
                                            }
                                        }
                                    });
                                    if request_filter_active {
                                        if let Some(root) = root {
                                            let root_width = ui.available_width();
                                            let path = ui.add_sized(
                                                [root_width, 18.0],
                                                egui::Label::new(root).truncate(),
                                            ).on_hover_text(root);
                                            path.widget_info(|| egui::WidgetInfo::labeled(
                                                egui::Role::Label, true, root,
                                            ));
                                        }
                                    }
                                    if let Some(model) = model {
                                        let label = format!(
                                            "{}: {model}",
                                            records::localized_column_label(self.locale, "model")
                                        );
                                        let model_width = ui.available_width();
                                        let response = ui.add_sized(
                                            [model_width, 18.0],
                                            egui::Label::new(&label).truncate(),
                                        ).on_hover_text(&label);
                                        response.widget_info(|| egui::WidgetInfo::labeled(
                                            egui::Role::Label, true, &label,
                                        ));
                                    }
                                }));
                                }
                                ui.separator();
                            }
                            if mid_request_history {
                                ui.spacing_mut().item_spacing.y = row_spacing_y;
                            }
                        }
                        if self.current() == "Incidents" && records_available {
                            let row_width = ui.available_width();
                            ui.add_space(4.0);
                            for item in &filtered {
                                let displayed = inspector::sanitized_record(item);
                                let incident_id = item["incident_id"].as_str().unwrap_or("");
                                let fact = |key| match records::field(&displayed, key) {
                                    Value::Null => "—".to_owned(),
                                    value => records::display(value),
                                };
                                let error_class = fact("error_class");
                                let status = views::incident_cell(self.locale, "status", &displayed)
                                    .unwrap_or_else(|| records::display(records::field(&displayed, "status")));
                                let message = fact("redacted_message");
                                let summary = format!("{error_class} · {status} · {message}");
                                let visible = if row_width >= 760.0 && !incident_id.is_empty() {
                                    format!("{} · {summary}", compact_trace_identifier(incident_id, 120.0))
                                } else {
                                    summary.clone()
                                };
                                let enabled = self.can_edit_context();
                                let response = ui.add_enabled_ui(enabled, |ui| {
                                    ui.add_sized(
                                        [row_width, 40.0],
                                        egui::Button::new(egui::RichText::new(&visible).size(13.0))
                                            .truncate(),
                                    )
                                }).inner
                                    .on_hover_text(format!("{incident_id}\n{message}"));
                                let accessible = format!("{incident_id} · {summary}");
                                response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::Role::Button,
                                    enabled,
                                    &accessible,
                                ));
                                self.restore_record_row_focus(ui, &response, self.current(), item);
                                if response.clicked() {
                                    self.entity = incident_id.to_owned();
                                    self.record_detail = Some((*item).clone());
                                }
                            }
                        }
                        if matches!(self.current(), "Telemetry history" | "Audit") && records_available {
                            let row_width = ui.available_width();
                            let wide_rows = row_width >= 760.0;
                            let outcome_width = (row_width * 0.36).min(155.0);
                            let timestamp_width = (row_width * 0.23).min(96.0);
                            let duration_width = if wide_rows { 98.0 } else { 0.0 };
                            let agent_width = if wide_rows { 132.0 } else { 0.0 };
                            let spacing = if wide_rows { 12.0 } else { 8.0 };
                            let action_inset = if wide_rows { 14.0 } else { 10.0 };
                            let action_width = (row_width - outcome_width - timestamp_width - duration_width
                                - agent_width - spacing * if wide_rows { 4.0 } else { 2.0 }).max(40.0);
                            ui.add_space(4.0);
                            let header_bg = ui.painter().add(egui::Shape::Noop);
                            let header = ui.horizontal(|ui| {
                                ui.spacing_mut().item_spacing.x = spacing;
                                for (field, width) in [
                                    ("action", action_width), ("outcome", outcome_width),
                                    ("timestamp", timestamp_width), ("duration_ms", duration_width), ("agent", agent_width),
                                ] {
                                    if width <= 0.0 { continue; }
                                    let title = records::localized_column_label(self.locale, field);
                                    let label = egui::Label::new(egui::RichText::new(&title).size(12.0).strong().color(theme::muted(ui))).truncate();
                                    if field == "action" {
                                        ui.allocate_ui_with_layout(egui::vec2(width, 28.0), egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                            ui.set_width(width);
                                            ui.add_space(action_inset);
                                            ui.add(label).on_hover_text(title);
                                        });
                                    } else {
                                        ui.add_sized([width, 28.0], label).on_hover_text(title);
                                    }
                                }
                            });
                            ui.painter().set(header_bg, egui::Shape::rect_filled(
                                header.response.rect, 5.0, ui.visuals().widgets.inactive.weak_bg_fill,
                            ));
                            for item in &filtered {
                                let event_id = item["id"].as_i64().map(|id| id.to_string())
                                    .or_else(|| item["id"].as_str().map(str::to_owned))
                                    .unwrap_or_default();
                                let mapped_action = item["action"].as_str()
                                    .filter(|action| !action.trim().is_empty())
                                    .and_then(|action| views::known_request_action_label(self.locale, action).map(str::to_owned));
                                let fallback_action = mapped_action.is_none();
                                let action = mapped_action.or_else(|| item["event_type"].as_str()
                                        .filter(|event_type| !event_type.trim().is_empty())
                                        .map(str::to_owned))
                                    .unwrap_or_else(|| translations::text(self.locale, "Telemetry history").to_owned());
                                let safe_category = ["attempt_error_type", "error_type"].into_iter()
                                    .filter_map(|field| item[field].as_str())
                                    .find(|value| matches!(*value,
                                        "timeout" | "transport_error" | "backend_attempt_failed"
                                        | "http_error" | "http_redirect" | "model_output_truncated"
                                        | "model_output_repetition"
                                    ) || value.strip_prefix("http_").is_some_and(|code|
                                        code.len() == 3 && code.bytes().all(|byte| byte.is_ascii_digit())
                                            && code.parse::<u16>().is_ok_and(|status| (400..=599).contains(&status))))
                                    .or_else(|| (item["stage"].as_str() == Some("inference_attempt"))
                                        .then_some("inference_attempt"))
                                    .map(|value| value.replace('_', " "));
                                let short_id = item["id"].as_i64().filter(|id| *id >= 0)
                                    .map(|id| id.to_string().chars().rev().take(6).collect::<String>()
                                        .chars().rev().collect::<String>())
                                    .unwrap_or_default();
                                let action = if fallback_action && !short_id.is_empty() {
                                    let category = safe_category.as_deref()
                                        .filter(|category| !category.eq_ignore_ascii_case(&action));
                                    format!("{action} #{short_id}{}", category.map(|category| format!(" · {category}")).unwrap_or_default())
                                } else {
                                    action
                                };
                                let outcome = records::telemetry_outcome(self.locale, item);
                                let time_field = if self.current() == "Audit" { "created_at" } else { "timestamp" };
                                let timestamp = records::localized_relative_time(
                                    self.locale, time_field, &item[time_field], now,
                                ).unwrap_or_else(|| if item[time_field].is_null() {
                                    "—".to_owned()
                                } else { records::display(&item[time_field]) });
                                let duration = item["duration_ms"].as_f64()
                                    .filter(|duration| duration.is_finite())
                                    .map(|_| format!("{} ms", concise_duration_ms(&item["duration_ms"])));
                                let agent = item["agent"].as_str()
                                    .filter(|agent| !agent.trim().is_empty());
                                let mut summary = format!("{action} · {outcome} · {timestamp}");
                                if wide_rows {
                                    if let Some(duration) = &duration {
                                        summary.push_str(&format!(" · {duration}"));
                                    }
                                }
                                if wide_rows {
                                    if let Some(agent) = agent {
                                        summary.push_str(&format!(" · {agent}"));
                                    }
                                }
                                let enabled = self.can_edit_context();
                                let outcome_color = match records::telemetry_outcome(settings::Locale::English, item).as_str() {
                                    "Model succeeded" | "Succeeded" => theme::status_color(ui, Some(true)),
                                    "Model failed" | "Failed" => ui.visuals().error_fg_color,
                                    _ => theme::muted(ui),
                                };
                                let response = ui.add_enabled_ui(enabled, |ui| {
                                    ui.allocate_ui_with_layout(
                                        egui::vec2(row_width, 40.0),
                                        egui::Layout::left_to_right(egui::Align::Center),
                                        |row_ui| {
                                            let row_rect = row_ui.max_rect();
                                            let (background_shape, border_shape, painter) = row_ui.horizontal(|ui| {
                                                ui.spacing_mut().item_spacing.x = spacing;
                                                let action_cell = ui.allocate_ui_with_layout(
                                                    egui::vec2(action_width, 40.0),
                                                    egui::Layout::left_to_right(egui::Align::Center),
                                                    |cell_ui| {
                                                        cell_ui.set_width(action_width);
                                                        cell_ui.add_space(action_inset);
                                                        let painter = cell_ui.painter().clone();
                                                        let background_shape = painter.add(egui::Shape::Noop);
                                                        let border_shape = painter.add(egui::Shape::Noop);
                                                        cell_ui.add(
                                                            egui::Label::new(egui::RichText::new(&action).size(13.0))
                                                                .halign(egui::Align::LEFT)
                                                                .truncate(),
                                                        );
                                                        (background_shape, border_shape, painter)
                                                    },
                                                ).inner;
                                                ui.add_sized(
                                                    [outcome_width, 40.0],
                                                    egui::Label::new(egui::RichText::new(&outcome).size(12.0).strong().color(outcome_color)).truncate(),
                                                ).on_hover_text(&outcome);
                                                ui.add_sized(
                                                    [timestamp_width, 40.0],
                                                    egui::Label::new(egui::RichText::new(&timestamp).size(12.0)).truncate(),
                                                ).on_hover_text(&timestamp);
                                                if wide_rows {
                                                    let duration = duration.as_deref().unwrap_or("—");
                                                    ui.add_sized(
                                                        [duration_width, 40.0],
                                                        egui::Label::new(egui::RichText::new(duration).monospace().size(11.0)).truncate(),
                                                    ).on_hover_text(duration);
                                                }
                                                if wide_rows {
                                                    let agent = agent.unwrap_or("—");
                                                    ui.add_sized(
                                                        [agent_width, 40.0],
                                                        egui::Label::new(egui::RichText::new(agent).size(12.0)).truncate(),
                                                    ).on_hover_text(agent);
                                                }
                                                action_cell
                                            }).inner;
                                            let response = row_ui.interact(
                                                row_rect,
                                                egui::Id::unique(("telemetry_event_row", self.scope_id, self.page, self.view, event_id.as_str())),
                                                egui::Sense::click(),
                                            );
                                            #[cfg(test)]
                                            record_pointer_widget_probe(
                                                ctx,
                                                egui::Id::unique(("telemetry_event_row_widget_probe", self.scope_id, event_id.as_str())),
                                                &response,
                                                row_ui.clip_rect(),
                                                row_ui.rect_contains_pointer(response.rect),
                                                enabled,
                                                false,
                                            );
                                            let highlighted = response.hovered() || response.has_focus();
                                            let visuals = if highlighted {
                                                &row_ui.visuals().widgets.hovered
                                            } else {
                                                &row_ui.visuals().widgets.inactive
                                            };
                                            painter.set(background_shape, egui::Shape::rect_filled(
                                                row_rect,
                                                4.0,
                                                visuals.bg_fill,
                                            ));
                                            painter.rect_filled(
                                                egui::Rect::from_min_size(row_rect.min + egui::vec2(1.0, 7.0), egui::vec2(3.0, 26.0)),
                                                1.5, outcome_color,
                                            );
                                            painter.set(border_shape, egui::Shape::rect_stroke(
                                                row_rect,
                                                4.0,
                                                visuals.bg_stroke,
                                                egui::StrokeKind::Inside,
                                            ));
                                            response
                                        },
                                    ).inner
                                }).inner.on_hover_text(format!(
                                    "{event_id}\n{action}\n{outcome}\n{timestamp}{}{}",
                                    duration.as_ref().map(|duration| format!("\n{duration}")).unwrap_or_default(),
                                    agent.map(|agent| format!("\n{agent}")).unwrap_or_default(),
                                ));
                                let accessible = format!("{event_id} · {summary}");
                                response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::Role::Button,
                                    enabled,
                                    &accessible,
                                ));
                                self.restore_record_row_focus(ui, &response, self.current(), item);
                                if response.clicked() {
                                    self.entity = event_id.clone();
                                    self.record_detail = Some((*item).clone());
                                }
                            }
                        }
                        if !matches!(self.current(), "Tasks" | "Plans" | "Semaphores" | "File leases" | "Worktrees" | "Incidents" | "Telemetry history" | "Audit") && !narrow_request_history {
                        let has_request_ids = self.current() == "Requests" && filtered.iter()
                            .any(|item| records::recovery_request_id(item).is_some());
                        let has_request_projects = self.current() == "Requests"
                            && request_content_width >= 900.0
                            && filtered.iter().any(|item| {
                                ["project", "root"].into_iter().any(|field| {
                                    item[field].as_str().is_some_and(|value| !value.trim().is_empty())
                                })
                            });
                        let has_active_request_ids = self.current() == "Active requests" && filtered.iter()
                            .any(|item| records::recovery_request_id(item).is_some());
                        let compact_trace_index_table = self.current() == "Trace index"
                            && ui.available_width() < 850.0;
                        let compact_trace_index_columns = compact_trace_index_table;
                        let agent_event_stream_wide_width = table.columns
                            .iter()
                            .map(|column| records::column_width(column))
                            .sum::<f32>()
                            + 10.0 * table.columns.len().saturating_sub(1) as f32;
                        let compact_agent_event_stream_table = self.current() == "Agent event stream"
                            && agent_event_stream_wide_width > ui.available_width();
                        let compact_endpoint_table = self.current() == "Endpoint analytics"
                            && ui.available_width() < 500.0;
                        let compact_endpoint_p95_header = self.current() == "Endpoint analytics"
                            && ui.available_width() < 850.0;
                        let columns: &[&str] = match self.current() {
                            "Endpoint analytics" if ui.available_width() < 500.0 => &["name", "calls", "success_rate"],
                            "Endpoint analytics" if ui.available_width() < 850.0 => &["name", "type", "calls", "success_rate", "p95_ms"],
                            "Endpoint analytics" => &["name", "type", "calls", "success_rate", "p50_ms", "p95_ms", "p99_ms"],
                            "Requests" if compact_request_history_table && has_request_ids => &["action", "outcome", "created_at", "duration_ms", "agent", "request_id"],
                            "Requests" if compact_request_history_table => &["action", "outcome", "created_at", "duration_ms", "agent", "model"],
                            "Requests" if has_request_projects && has_request_ids => &["action", "outcome", "created_at", "duration_ms", "agent", "project", "request_id"],
                            "Requests" if has_request_projects => &["action", "outcome", "created_at", "duration_ms", "agent", "project", "model"],
                            "Requests" if has_request_ids => &["action", "outcome", "created_at", "duration_ms", "agent", "request_id"],
                            "Requests" => &["action", "outcome", "created_at", "duration_ms", "agent", "model"],
                            "Trace index" if compact_trace_index_table => {
                                &["trace_id", "action", "status", "duration_ms"]
                            },
                            "Trace index" => table.columns,
                            "Agent event stream" if compact_agent_event_stream_table => {
                                records::AGENT_EVENT_STREAM_COMPACT_COLUMNS
                            },
                            "Active requests" if ui.available_width() >= 720.0 && has_active_request_ids => &["action", "agent", "age_ms", "request_id"],
                            "Active requests" if ui.available_width() >= 720.0 => &["action", "agent", "age_ms"],
                            "Active requests" => &["action", "age_ms"],
                            "Recent errors" if ui.available_width() >= 900.0 => &["error_type", "component", "operation", "count", "recovered_count", "last_seen"],
                            "Recent errors" if ui.available_width() >= 540.0 => &["error_type", "component", "count", "last_seen"],
                            "Recent errors" => &["error_type", "count", "last_seen"],
                            "Process sessions" if ui.available_width() >= 800.0 => &["session_id", "pid", "status", "started_at", "events", "version"],
                            "Process sessions" if ui.available_width() >= 540.0 => &["session_id", "pid", "status", "started_at"],
                            "Process sessions" => &["session_id", "pid", "status"],
                            "Recovery journal" if ui.available_width() >= 800.0 => &["action", "state", "updated_at", "status_code", "request_id"],
                            "Recovery journal" if ui.available_width() >= 560.0 => &["action", "state", "updated_at", "request_id"],
                            "Recovery journal" => &["action", "state", "updated_at"],
                            _ if table.columns.iter().map(|column| records::column_width(column)).sum::<f32>()
                                + 10.0 * table.columns.len().saturating_sub(1) as f32 > ui.available_width() =>
                            {
                                // Keep the leading fields readable. The record detail retains every field.
                                &table.columns[..table.columns.len().min(3)]
                            },
                            _ => table.columns,
                        };
                        let request_table = matches!(self.current(), "Requests" | "Active requests");
                        let column_spacing = if compact_request_history_table
                            || compact_agent_event_stream_table
                        {
                            6.0
                        } else {
                            10.0
                        };
                        let leading_text_column = matches!(columns.first().copied(),
                            Some("action" | "goal" | "name" | "title" | "path" | "error_type"));
                        let leading_inset = if ui.available_width() < 640.0 { 6.0 } else { 10.0 };
                        let fit_table_width = true;
                        let table_available_width = ui.available_width();
                        let compact_trace_width_scale = if compact_trace_index_columns {
                            ((table_available_width - 30.0) / 460.0).clamp(0.35, 1.0)
                        } else {
                            1.0
                        };
                        let compact_trace_action_width = if compact_trace_index_columns {
                            let scale = compact_trace_width_scale;
                            (table_available_width
                                - column_spacing * 3.0
                                - (120.0 + 125.0 + 95.0) * scale)
                                .max(120.0 * scale)
                        } else {
                            0.0
                        };
                        let width_scale = if fit_table_width {
                            let preferred_width = columns.iter().map(|column| records::column_width(column)).sum::<f32>();
                            let trace_action_width = if has_request_ids {
                                64.0 + column_spacing
                            } else {
                                0.0
                            };
                            let gaps = column_spacing * columns.len().saturating_sub(1) as f32
                                + trace_action_width;
                            // Short inventories used to stop halfway across the workspace.
                            // Use the same proportions for headers, cells and selection.
                            ((ui.available_width() - gaps) / preferred_width.max(1.0)).max(0.35)
                        } else { 1.0 };
                        let compact_width_scale = if compact_request_history_table {
                            ((ui.available_width() - 100.0) / 586.0).clamp(0.0, 1.0)
                        } else {
                            1.0
                        };
                        let column_width = |column: &str| {
                            if compact_agent_event_stream_table {
                                records::agent_event_stream_compact_column_width(column)
                                    .unwrap_or_else(|| records::column_width(column))
                            } else if compact_trace_index_columns {
                                match column {
                                    "trace_id" => 120.0 * compact_trace_width_scale,
                                    "action" => compact_trace_action_width,
                                    "status" | "state" => 125.0 * compact_trace_width_scale,
                                    "duration_ms" => 95.0 * compact_trace_width_scale,
                                    _ => records::column_width(column) * width_scale
                                        * compact_trace_width_scale,
                                }
                            } else if compact_request_history_table {
                                let width = match column {
                                    "action" => 135.0,
                                    "outcome" => 115.0,
                                    "created_at" => 80.0,
                                    "duration_ms" => 75.0,
                                    "agent" => 83.0,
                                    "request_id" | "model" => 98.0,
                                    _ => records::column_width(column),
                                };
                                width * compact_width_scale
                            } else {
                                records::column_width(column) * width_scale
                            }
                        };
                        let mut focus_restore_scroll_target = None;
                        egui::ScrollArea::horizontal().id_salt((
                            "records", self.scope_id, self.page, self.view, self.raw_view,
                        )).show(ui, |ui| {
                            if self.current() == "Endpoint analytics" {
                                ui.spacing_mut().item_spacing.y = 6.0;
                            }
                            let header_bg = ui.painter().add(egui::Shape::Noop);
                            let header = ui.horizontal(|ui| {
                                if fit_table_width { ui.spacing_mut().item_spacing.x = column_spacing; }
                                for column in columns {
                                    let full_label = if self.current() == "Active requests" && *column == "age_ms" {
                                        (if self.locale == settings::Locale::Czech { "Uplynulo" } else { "Elapsed" }).to_owned()
                                    } else {
                                        records::localized_column_label(self.locale, column)
                                    };
                                    let label = if compact_endpoint_table && *column == "success_rate" {
                                        translations::text(self.locale, "Success")
                                    } else if compact_endpoint_p95_header && *column == "p95_ms" {
                                        "p95 (ms)"
                                    } else if compact_request_history_table && *column == "duration_ms" {
                                        compact_duration_header(self.locale)
                                    } else if compact_trace_index_table && *column == "duration_ms" {
                                        compact_trace_duration_header(self.locale)
                                    } else {
                                        &full_label
                                    };
                                    let width = column_width(column);
                                    let header = egui::Label::new(
                                            egui::RichText::new(label)
                                            .size(11.0)
                                            .strong()
                                            .color(theme::muted(ui)),
                                        )
                                        .truncate();
                                    let response = if leading_text_column && Some(column) == columns.first() {
                                        ui.allocate_ui_with_layout(
                                            egui::vec2(width, 32.0),
                                            egui::Layout::left_to_right(egui::Align::Center),
                                            |ui| {
                                                ui.set_width(width);
                                                ui.set_min_width(width);
                                                ui.set_max_width(width);
                                                ui.add_space(leading_inset);
                                                ui.add(header.halign(egui::Align::Min))
                                            },
                                        )
                                        .inner
                                    } else {
                                        ui.add_sized([width, 32.0], header)
                                    }
                                    .on_hover_text(full_label.clone());
                                    response.widget_info(|| egui::WidgetInfo::labeled(
                                        egui::Role::Label,
                                        true,
                                        &full_label,
                                    ));
                                }
                                if has_request_ids {
                                    ui.add_sized(
                                        [64.0, 32.0],
                                        egui::Label::new(
                                            egui::RichText::new(translations::text(self.locale, "Trace"))
                                                .size(11.0)
                                                .strong()
                                                .color(theme::muted(ui)),
                                        )
                                        .truncate(),
                                    );
                                }
                            });
                            ui.painter().set(header_bg, egui::Shape::rect_filled(
                                header.response.rect, 5.0, ui.visuals().widgets.inactive.weak_bg_fill,
                            ));
                            ui.add_space(if request_table { 1.0 } else { 3.0 });
                            let height = if request_table {
                                28.0
                            } else if self.current() == "Endpoint analytics" {
                                34.0
                            } else {
                                40.0
                            };
                            if let Some(index) = focus_restore_index {
                                let row_height = height + ui.spacing().item_spacing.y;
                                let rows_screen_top = ui.cursor().min.y;
                                let rows_top = rows_screen_top - content_viewport_top + viewport.min.y;
                                let visible_rows = table_row_range(viewport, rows_top, row_height, filtered.len());
                                if index < visible_rows.start || index >= visible_rows.end {
                                    let target = egui::Rect::from_min_size(
                                        ui.cursor().min + egui::vec2(0.0, index as f32 * row_height),
                                        egui::vec2(ui.available_width(), height),
                                    );
                                    focus_restore_scroll_target = Some(target);
                                }
                            }
                            let call_peak = if columns.contains(&"calls") && (2..=5000).contains(&filtered.len()) {
                                filtered.iter().filter_map(|row| row["calls"].as_u64()).max().filter(|n| *n > 0)
                            } else { None };
                            let duration_peak = if request_table && columns.contains(&"duration_ms") && (2..=5000).contains(&filtered.len()) {
                                filtered.iter().filter_map(|row| row["duration_ms"].as_f64())
                                    .filter(|ms| ms.is_finite() && *ms > 0.0).reduce(f64::max)
                            } else { None };
                            show_virtual_rows(ui, viewport, content_viewport_top, height, filtered.len(), |ui, range| {
                                for index in range {
                                    let item = filtered[index];
                                    let displayed = inspector::sanitized_record(item);
                                    let background = ui.painter().add(egui::Shape::Noop);
                                    let row_response = ui.horizontal(|ui| {
                                        ui.spacing_mut().item_spacing.x = column_spacing;
                                        for (col, field) in columns.iter().enumerate() {
                                            let width = column_width(field);
                                            let value = if self.current() == "Requests" && *field == "outcome" {
                                                request_outcome_text(self.locale, item)
                                            } else if self.current() == "Agent event stream" && *field == "success" {
                                                records::telemetry_outcome(self.locale, item)
                                            } else if self.current() == "Requests" && *field == "request_id" {
                                                records::recovery_request_id(item)
                                                    .map(|request_id| compact_trace_identifier(request_id, width))
                                                    .unwrap_or_default()
                                            } else if self.current() == "Requests" && *field == "project" {
                                                let recorded_project = displayed["project"]
                                                    .as_str()
                                                    .map(str::trim)
                                                    .filter(|value| !value.is_empty());
                                                let safe_root = displayed["root"]
                                                    .as_str()
                                                    .map(str::trim)
                                                    .filter(|value| !value.is_empty());
                                                recorded_project
                                                    .or(safe_root)
                                                    .and_then(|value| {
                                                        value
                                                            .rsplit(['/', '\\'])
                                                            .find(|part| !part.is_empty())
                                                    })
                                                    .unwrap_or("—")
                                                    .to_owned()
                                            } else if self.current() == "Requests" && matches!(*field, "agent" | "model") {
                                                records::display(records::field(item, field))
                                            } else if self.current() == "Incidents" {
                                                views::incident_cell(self.locale, field, &displayed).unwrap_or_else(|| records::display(records::field(&displayed, field)))
                                            } else if self.current() == "Search workspaces" && *field == "root_availability" {
                                                records::workspace_availability(item).to_owned()
                                            } else if self.current() == "Search workspaces" && *field == "project" && item["project"].is_null() {
                                                match item["registration_status"].as_str() {
                                                    Some("unregistered") => translations::text(self.locale, "Unregistered index"),
                                                    _ => translations::text(self.locale, "Project unknown"),
                                                }.to_owned()
                                            } else if self.current() == "Trace index" {
                                                records::display(&trace::sanitize(records::field(item, field)))
                                            } else {
                                                records::display(records::field(&displayed, field))
                                            };
                                            let presented = if self.current() == "Recent errors" && *field == "error_type" {
                                                inspector::diagnostic_error_name(self.locale, &value).to_owned()
                                            } else if self.current() == "Recovery journal" && *field == "action" {
                                                inspector::journal_action_name(self.locale, &value)
                                            } else if request_table && *field == "action" {
                                                self.request_action_title(item["action"].as_str().unwrap_or(""))
                                            } else if self.current() == "Trace index" && *field == "action" {
                                                views::known_request_action_label(self.locale, &value)
                                                    .map(str::to_owned)
                                                    .unwrap_or_else(|| value.clone())
                                            } else if request_table && *field == "outcome" {
                                                value.clone()
                                            } else if self.current() == "Requests" && *field == "project" {
                                                value.clone()
                                            } else if self.current() == "Active requests" && *field == "age_ms" {
                                                item["age_ms"].as_u64().map(elapsed_age).unwrap_or_else(|| "—".to_owned())
                                            } else if self.current() == "Requests" && *field == "duration_ms"
                                                && value != "—"
                                            {
                                                format!("{} ms", concise_duration_ms(records::field(&displayed, field)))
                                            } else if self.current() == "Trace index" && matches!(*field, "status" | "state") {
                                                trace_index_state_label(self.locale, records::field(item, field).as_str().unwrap_or(""))
                                            } else if self.current() == "Trace index" && matches!(*field, "trace_id" | "request_id") {
                                                compact_trace_identifier(&value, column_width(field))
                                            } else if self.current() == "Endpoint analytics" {
                                                records::endpoint_row_value(field, &displayed)
                                            } else if request_table && records::field(&displayed, field).is_null() {
                                                "—".to_owned()
                                            } else if matches!(*field, "request_id" | "trace_id")
                                                && value.is_ascii() && value.len() > 19
                                            {
                                                format!("{}…{}", &value[..8], &value[value.len() - 8..])
                                            } else {
                                                records::localized_relative_time(self.locale, field, records::field(&displayed, field), now)
                                                    .unwrap_or_else(|| value.clone())
                                            };
                                            let presented = if presented == "Unavailable" && records::field(&displayed, field).is_null() {
                                                "—".to_owned()
                                            } else if matches!(*field, "state" | "status" | "health") && self.locale == settings::Locale::Czech {
                                                match presented.as_str() {
                                                    "running" => "Běží".to_owned(),
                                                    "queued" => "Ve frontě".to_owned(),
                                                    "active" => "Aktivní".to_owned(),
                                                    "failed" => "Selhalo".to_owned(),
                                                    "blocked" => "Blokováno".to_owned(),
                                                    "completed" => "Dokončeno".to_owned(),
                                                    "pending" => "Čeká".to_owned(),
                                    "planned" => "Naplánováno".to_owned(),
                                    "clean_stop" => "Řádně ukončeno".to_owned(),
                                    "done" => "Hotovo".to_owned(),
                                    "cancelled" => "Zrušeno".to_owned(),
                                                    _ => presented,
                                                }
                                            } else { presented };
                                            if col == 0 {
                                                let enabled = if request_table {
                                                    self.can_navigate()
                                                } else {
                                                    self.can_edit_context()
                                                };
                                                let hover = if self.current() == "Recent errors" {
                                                    let fingerprint = displayed["fingerprint"].as_str().unwrap_or("—");
                                                    format!("{value}\n{fingerprint}")
                                                } else if self.current() == "Requests" {
                                                    let mut details = vec![presented.clone()];
                                                    if let Some(agent) = records::field(item, "agent")
                                                        .as_str().filter(|agent| !agent.trim().is_empty())
                                                    {
                                                        details.push(format!(
                                                            "{}: {agent}",
                                                            records::localized_column_label(self.locale, "agent")
                                                        ));
                                                    }
                                                    if let Some(request_id) = records::recovery_request_id(item) {
                                                        details.push(format!(
                                                            "{}: {request_id}",
                                                            records::localized_column_label(self.locale, "request_id")
                                                        ));
                                                    }
                                                    details.join("\n")
                                                } else {
                                                    value.clone()
                                                };
                                                let endpoint_name = self.current() == "Endpoint analytics"
                                                    && *field == "name";
                                                let button = if leading_text_column {
                                                    egui::Button::new(())
                                                        .left_text(
                                                            egui::RichText::new(&presented)
                                                                .color(theme::accent(ui)),
                                                        )
                                                        .frame(false)
                                                        .truncate()
                                                } else {
                                                    egui::Button::new(
                                                        egui::RichText::new(&presented)
                                                            .color(theme::accent(ui)),
                                                    )
                                                    .frame(false)
                                                    .truncate()
                                                };
                                                let response = ui
                                                    .add_enabled_ui(enabled, |ui| {
                                                        let inset = if leading_text_column { leading_inset } else { 0.0 };
                                                        if inset > 0.0 {
                                                            ui.add_space(inset);
                                                        }
                                                        ui.add_sized([width - inset, height], button)
                                                    })
                                                    .inner
                                                    .on_hover_text(hover);
                                                if endpoint_name {
                                                    response.widget_info(|| egui::WidgetInfo::labeled(
                                                        egui::Role::Button, enabled, &value,
                                                    ));
                                                }
                                                if matches!(self.current(), "Requests" | "Active requests") && *field == "action" {
                                                    if let Some(request_id) = records::recovery_request_id(item) {
                                                        let accessible = request_detail_accessible_label(self.locale, &presented, request_id);
                                                        response.widget_info(|| egui::WidgetInfo::labeled(
                                                            egui::Role::Button, enabled, &accessible,
                                                        ));
                                                    }
                                                }
                                                if matches!(*field, "request_id" | "trace_id") {
                                                    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, &value));
                                                }
                                                self.restore_record_row_focus(ui, &response, self.current(), item);
                                                if response.clicked() { selected = Some(item.clone()); }
                                            } else if request_table && *field == "outcome" {
                                                let text = egui::RichText::new(&presented).color(theme::state_color(ui, records::request_outcome_label(item))).strong().size(12.0);
                                                let response = ui.add_sized([width, height], egui::Label::new(text).truncate());
                                                response.on_hover_text(&value);
                                            } else if self.current() == "Requests" && *field == "agent" {
                                                let agent = records::field(item, "agent").as_str().unwrap_or("");
                                                let response = ui.add_sized(
                                                    [width, height],
                                                    egui::Label::new(egui::RichText::new(&presented).size(12.0)).truncate(),
                                                ).on_hover_text(agent);
                                                let accessible = format!(
                                                    "{}: {agent}",
                                                    records::localized_column_label(self.locale, "agent")
                                                );
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Label, true, &accessible,
                                                ));
                                            } else if self.current() == "Requests" && *field == "request_id" {
                                                let request_id = records::recovery_request_id(item).unwrap_or("");
                                                let response = ui.add_sized(
                                                    [width, height],
                                                    egui::Label::new(egui::RichText::new(&presented).monospace().size(11.0)).truncate(),
                                                ).on_hover_text(request_id);
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Label, true, request_id,
                                                ));
                                            } else if self.current() == "Trace index" && matches!(*field, "status" | "state") {
                                                let badge_text = compact_trace_state_badge(ui, &presented, width);
                                                let badge_text_width = ui.fonts_mut(|fonts| {
                                                    fonts.layout_no_wrap(
                                                        badge_text.clone(),
                                                        egui::FontId::proportional(12.0),
                                                        ui.visuals().text_color(),
                                                    ).size().x
                                                });
                                                let badge_width = badge_text_width + 14.0;
                                                let response = ui.allocate_ui_with_layout(egui::vec2(width, height), egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                                    ui.set_width(width);
                                                    ui.set_min_width(width);
                                                    ui.set_max_width(width);
                                                    ui.add_space(((width - badge_width) / 2.0).max(0.0));
                                                    theme::badge(ui, &badge_text, theme::state_color(ui, &value))
                                                        .on_hover_text(&presented)
                                                }).inner;
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Label, true, &presented,
                                                ));
                                            } else if self.current() == "Trace index" && *field == "request_id" {
                                                let request_id = records::field(item, field).as_str().unwrap_or(&value);
                                                let response = ui.add_sized(
                                                    [width, height],
                                                    egui::Label::new(egui::RichText::new(&presented).monospace().size(12.0)).truncate(),
                                                ).on_hover_text(request_id);
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Label, true, request_id,
                                                ));
                                            } else if self.current() == "Trace index" && *field == "action" {
                                                let response = ui.add_sized(
                                                    [width, height],
                                                    egui::Label::new(egui::RichText::new(&presented).size(13.0)).truncate(),
                                                ).on_hover_text(&value);
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Label, true, &value,
                                                ));
                                            } else if matches!(*field, "state" | "status" | "outcome" | "health" | "root_availability") {
                                                ui.allocate_ui_with_layout(egui::vec2(width, height), egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                                ui.set_width(width);
                                                let label_width = ui.fonts_mut(|fonts| {
                                                    fonts.layout_no_wrap(presented.clone(), egui::FontId::proportional(12.0),
                                                        ui.visuals().text_color()).size().x
                                                });
                                                ui.add_space(((width - label_width - 16.0) / 2.0).max(0.0));
                                                    theme::badge(ui, &presented, theme::state_color(ui, &value)).on_hover_text(&value);
                                                });
                                            } else {
                                                let text = if field.contains("duration") || field.contains("latency") || field.ends_with("_ms") || field.ends_with("_count") {
                                                    egui::RichText::new(&presented).monospace().size(12.0)
                                                } else { egui::RichText::new(&presented).size(13.0) };
                                                let number = records::field(&displayed, field);
                                                let failed = matches!(*field, "failures" | "fail_calls") && number.as_u64().is_some_and(|n| n > 0);
                                                let text = if failed { text.strong().color(ui.visuals().error_fg_color) } else { text };
                                                let cell = ui.add_sized([width, height], egui::Label::new(text).truncate());
                                                let fraction = match *field {
                                                    "success_rate" if self.current() == "Endpoint analytics" => number.as_f64()
                                                        .filter(|n| (0.0..=100.0).contains(n)).map(|n| n / 100.0),
                                                    "calls" => number.as_u64().zip(call_peak).map(|(n, peak)| n as f64 / peak as f64),
                                                    "duration_ms" => number.as_f64().filter(|ms| ms.is_finite() && *ms >= 0.0)
                                                        .zip(duration_peak).map(|(ms, peak)| ms / peak),
                                                    _ => None,
                                                };
                                                if let Some(fraction) = fraction.filter(|_| width > 28.0 && height >= 28.0) {
                                                    let start = cell.rect.left_bottom() + egui::vec2(6.0, -3.0);
                                                    let span = egui::vec2(width - 12.0, 0.0);
                                                    let color = if matches!(*field, "calls" | "duration_ms") { theme::series_color(ui, 2) } else { theme::accent(ui) };
                                                    ui.painter().line_segment([start, start + span], egui::Stroke::new(3.0, ui.visuals().widgets.noninteractive.bg_stroke.color));
                                                    if fraction > 0.0 {
                                                        ui.painter().line_segment([start, start + span * fraction as f32], egui::Stroke::new(3.0, color));
                                                    }
                                                }
                                                if let ("calls", Some(peak)) = (*field, call_peak) {
                                                    let max = if self.locale == settings::Locale::Czech { "Maximum ve výběru" } else { "Largest filtered count" };
                                                    cell.on_hover_text(format!("{value} · {max} {peak}"));
                                                } else if let ("duration_ms", Some(peak)) = (*field, duration_peak) {
                                                    let max = if self.locale == settings::Locale::Czech { "Maximum ve výběru" } else { "Longest filtered duration" };
                                                    cell.on_hover_text(format!("{value} ms · {max} {peak} ms"));
                                                } else if *field == "age_ms" && item["age_ms"].is_u64() {
                                                    cell.on_hover_text(format!("{value} ms"));
                                                } else { cell.on_hover_text(&value); }
                                            }
                                        }
                                        if has_request_ids {
                                            if let Some(request_id) = records::recovery_request_id(item) {
                                                let accessible_label = request_trace_accessible_label(self.locale, request_id);
                                                let response = ui.add_sized(
                                                    [64.0, height],
                                                    egui::Button::new(translations::text(self.locale, "Trace")),
                                                )
                                                .on_hover_text(request_id);
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Button,
                                                    self.can_navigate(),
                                                    &accessible_label,
                                                ));
                                                let can_navigate = self.can_navigate();
                                                #[cfg(test)]
                                                record_pointer_widget_probe(
                                                    ctx,
                                                    egui::Id::unique(("request_trace_row_widget_probe", self.scope_id, request_id)),
                                                    &response,
                                                    ui.clip_rect(),
                                                    ui.rect_contains_pointer(response.rect),
                                                    can_navigate,
                                                    false,
                                                );
                                                if response.clicked() && can_navigate {
                                                    open_request_trace = Some(request_id.to_owned());
                                                }
                                            } else {
                                                ui.add_space(64.0);
                                            }
                                        }
                                    }).response;
                                    let separator_y = row_response.rect.bottom() + ui.spacing().item_spacing.y * 0.5;
                                    ui.painter().line_segment(
                                        [egui::pos2(row_response.rect.left(), separator_y), egui::pos2(row_response.rect.right(), separator_y)],
                                        egui::Stroke::new(1.0, ui.visuals().widgets.noninteractive.bg_stroke.color.gamma_multiply(0.55)),
                                    );
                                    let hovered = ui.rect_contains_pointer(row_response.rect);
                                    if hovered || index % 2 == 0 {
                                        ui.painter().set(background, egui::Shape::rect_filled(row_response.rect.expand2(egui::vec2(0.0, 3.0)), 5.0,
                                            if hovered { ui.visuals().selection.bg_fill } else { ui.visuals().faint_bg_color }));
                                    }
                                }
                            });
                        });
                        if let Some(target) = focus_restore_scroll_target {
                            ui.scroll_to_rect(target, Some(egui::Align::Center));
                        }
                        }
                        if let Some(item) = selected {
                            if self.current() == "Trace index" {
                                if let Some(trace_id) = records::selection_id("Trace index", &item) {
                                    self.open_linked_trace(ctx, trace_id.to_owned());
                                    return;
                                }
                            }
                            if self.current() == "Plans" {
                                if self.select_plan_target(
                                    records::selection_id("Plans", &item).unwrap_or(""), "",
                                    item["file_revision"].as_str().unwrap_or(""),
                                ) {
                                    self.record_detail = Some(item);
                                    self.submit(ctx, "Plan detail".into(), request("plan_detail", json!({"root":self.repo,"id":self.entity})));
                                }
                                return;
                            }
                            if let Some(id) = records::selection_id(self.current(), &item) {
                                if matches!(self.current(), "Tasks" | "Run history") && !self.select_task_target(id) { return; }
                                if self.entity != id { self.task_contract_revision.clear(); self.history_cursor = 0; self.trace_cursor = 0; self.trace_before = 0; self.trace_content_offset = 0; }
                                self.entity = id.to_owned();
                            } else if matches!(self.current(), "Requests" | "Active requests" | "Worktrees") {
                                self.entity.clear();
                            }
                            if self.current() == "Tasks" {
                                self.record_detail = None;
                                self.open_selected_task(ctx);
                                return;
                            }
                            if self.current() == "Run history" {
                                self.record_detail = None;
                                self.open_selected_task_run(ctx);
                                return;
                            }
                            if self.current() == "Memory" {
                                let Some(id) = memory_result_selection(
                                    &item,
                                    &self.memory_scope,
                                    &self.memory_scope_id,
                                    &self.repo,
                                    repository_project_id.as_deref(),
                                    &self.reason,
                                ) else {
                                    return;
                                };
                                if self.memory_record_id != id { self.reason.clear(); }
                                self.memory_record_id = id.to_owned();
                                self.set_memory_panel_key(ctx, "manage");
                                return;
                            }
                            if self.current() == "File leases" {
                                self.entity = records::selection_id("File leases", &item).unwrap_or_default().into();
                                self.lease_owner = item["owner"].as_str().unwrap_or("").to_owned();
                            }
                            if self.current() == "Telemetry history" {
                                self.entity = record_row_focus_identity("Telemetry history", &item)
                                    .unwrap_or_default();
                            }
                            if self.current() == "Semaphores" {
                                self.semaphore = item["name"].as_str().unwrap_or("").to_owned();
                                self.lease_owner.clear();
                                self.entity.clear();
                            }
                            self.record_detail = Some(if self.current() == "Trace index" { trace::sanitize(&item) } else { item });
                        }
                        return;
                    }
                }
            }
            if !self.raw_view {
                // These views already render their dedicated visual summary above.
                // The complete response remains available under View options.
                let has_dedicated_summary = matches!(
                    self.current(),
                    "Runtime health"
                        | "Hardware"
                        | "GPU"
                        | "Models & search"
                        | "Telemetry report"
                        | "Laya"
                        | "Session briefing"
                        | "Activity"
                );
                if self.snapshot_view == self.current() && has_dedicated_summary {
                    return;
                }
                if let Some(snapshot) = self.snapshot.as_ref() {
                    inspector::render_record(ui, self.locale, &self.snapshot_view, snapshot);
                }
                return;
            }
            let row_height = ui.text_style_height(&egui::TextStyle::Body) + 8.0;
            show_virtual_rows(ui, viewport, content_viewport_top, row_height, self.visible.len(), |ui, range| {
                for pos in range {
                    let index = self.visible[pos];
                    let row = &self.rows[index];
                    ui.horizontal(|ui| {
                        let path: String = row.path.chars().take(100).collect();
                        let preview: String = row.value.chars().take(180).collect();
                        if ui.selectable_label(self.detail == Some(index), path).clicked() { self.detail = Some(index); }
                        ui.label(preview.replace(['\n', '\r'], " "));
                    });
                }
            });
            });
            };
            if content_side_margin > 0.0 {
                ui.horizontal(|ui| {
                    ui.add_space(content_side_margin);
                    ui.allocate_ui_with_layout(
                        egui::vec2(content_width, available_height),
                        egui::Layout::top_down(egui::Align::Min),
                        |ui| render_content(ui),
                    );
                });
            } else {
                render_content(ui);
            }
            }
        });
        if review_raster {
            self.open_raster_review(ctx);
        }
        if let Some(state) = plan_lifecycle_choice {
            self.apply_plan_chart_filter(ctx, state);
        }
        if open_filtered_requests {
            if let Some((page, view)) = view_destination("Requests") {
                if self.navigate(page, view) {
                    self.refresh(ctx);
                }
            }
        }
        if close_record_detail {
            if let Some(record) = self.record_detail.as_ref() {
                request_record_focus_restore(
                    ctx,
                    self.scope_id,
                    self.page,
                    self.view,
                    self.current(),
                    record,
                    &self.repo,
                );
            }
            self.record_detail = None;
        }
        if edit_plan_details {
            self.record_detail = None;
            self.shell.open_plan_editor = true;
        }
        if open_telemetry_settings {
            self.open_telemetry_settings(ctx);
            let telemetry_tab = egui::Id::unique(("settings_tab_selection", self.scope_id, self.view_id));
            ctx.data_mut(|data| data.insert_temp(telemetry_tab, "telemetry"));
        }
        if let Some(root) = open_project {
            self.open_project(ctx, root);
        } else if let Some(id) = open_trace {
            if self.open_linked_trace(ctx, id) {
                if matches!(request_return_source.3.as_str(), "Requests" | "Active requests") {
                    if let Some(record) = record_detail.as_ref() {
                        request_record_focus_restore(ctx, request_return_source.0, request_return_source.1,
                            request_return_source.2, "Requests", record, &request_return_source.4);
                    }
                }
                self.record_detail = None;
            }
        } else if let Some((id, field)) = open_task_payload {
            if self.open_linked_trace_content(id, field) {
                self.record_detail = None;
            }
        } else if let Some(request_id) = open_request_trace {
            if self.open_request_trace_search(ctx, request_id) {
                if matches!(request_return_source.3.as_str(), "Requests" | "Active requests") {
                    let request_record = json!({"request_id": self.trace_request_id});
                    request_record_focus_restore(ctx, request_return_source.0, request_return_source.1,
                        request_return_source.2, "Requests", &request_record, &request_return_source.4);
                }
                self.record_detail = None;
            }
        } else if let Some(request_id) = open_request_logs {
            let source_page = self.page;
            let source_view = self.view;
            self.open_request_logs(ctx, &request_id);
            if matches!(request_return_source.3.as_str(), "Requests" | "Active requests")
                && (self.page, self.view) != (source_page, source_view)
                && self.current() == "Service health"
            {
                let request_record = json!({"request_id": request_id});
                request_record_focus_restore(ctx, request_return_source.0, request_return_source.1,
                    request_return_source.2, "Requests", &request_record, &request_return_source.4);
                self.record_detail = None;
            }
        }
        if let Some(index) = self.detail {
            let mut open = true;
            if let Some(row) = self.rows.get(index) {
                egui::Window::new(translations::text(self.locale, "Field detail"))
                    .open(&mut open)
                    .resizable(true)
                    .show(ctx, |ui| {
                        ui.label(&row.path);
                        if ui
                            .button(translations::text(self.locale, "Copy value"))
                            .clicked()
                        {
                            ui.ctx().copy_text(row.value.clone());
                        }
                        egui::ScrollArea::both().show(ui, |ui| {
                            ui.label(&row.value);
                        });
                    });
            }
            if !open {
                self.detail = None;
            }
        }
        self.shell_dialogs(ctx);
        self.apply_pending_archive_result_auto_open(ctx);
        if self.pending.is_some() {
            let mut decision = None;
            egui::Window::new(translations::text(self.locale, "Confirm operation")).collapsible(false).resizable(true).default_width(550.0).anchor(egui::Align2::CENTER_CENTER, egui::Vec2::ZERO).show(ctx, |ui| {
                let pending = self.pending.as_ref().unwrap();
                let payload = &pending.payload;
                let args = &payload["args"];
                let transfer_operation = match payload["op"].as_str() {
                    Some("bundle_export") => Some("export"),
                    Some("bundle_import") => Some("import"),
                    _ => None,
                };
                let knowledge_initialization = payload["op"] == "operator_run"
                    && args["name"] == "Initialize knowledge";
                let incident_record = payload["op"] == "incident_record_save";
                let task_create = payload["op"] == "task_create";
                let plan_edit = matches!(payload["op"].as_str(), Some("plan_update" | "plan_task_edit"));
                let known_activity_mode = if payload["op"] == "mode" {
                    match args["mode"].as_str() {
                        Some("active") => Some("Hub-wide effect: regular agent work and model requests are available."),
                        Some("gaming") => Some("Hub-wide effect: background work pauses and model unloading is requested to free resources."),
                        Some("maintenance") => Some("Hub-wide effect: normal agent execution pauses while maintenance remains available."),
                        Some("preprocessing") => Some("Hub-wide effect: repository indexes are prepared before regular work resumes."),
                        _ => None,
                    }
                } else {
                    None
                };
                let reviewed = self.knowledge_workflow.editor.preview.as_ref().filter(|preview| {
                    payload["op"] == "operator_run"
                        && matches!(
                            (pending.label.as_str(), args["name"].as_str()),
                            (knowledge_workflow::editor::SAVE, Some("Knowledge batch apply"))
                                | (knowledge_workflow::editor::RECOVER, Some("Knowledge batch recovery"))
                        )
                        && args["fields"]["preview-digest"] == preview.digest
                        && !preview.digest.is_empty()
                });
                if let Some(preview) = reviewed {
                    let action = if pending.label == knowledge_workflow::editor::SAVE {
                        knowledge_workflow::editor::SAVE
                    } else {
                        knowledge_workflow::editor::RECOVER
                    };
                    ui.strong(translations::text(self.locale, action));
                    ui.label(format!("{} · {}",
                        preview.record["payload"]["title"].as_str().unwrap_or("—"),
                        preview.record["id"].as_str().unwrap_or("—")));
                } else {
                    ui.label(match (transfer_operation, pending.label.as_str()) {
                        (Some("export"), "Export project") => translations::text(self.locale, "Export project"),
                        (Some("import"), "Import project") => translations::text(self.locale, "Import project"),
                        _ if knowledge_initialization => translations::text(self.locale, "Initialize knowledge"),
                        _ if incident_record => translations::text(self.locale, "Save reviewed incident"),
                        _ if task_create => translations::text(self.locale, "Create task"),
                        _ => &pending.label,
                    });
                }
                let reading_trace = payload["op"] == "trace_content";
                let resident_vision_prepare = payload["op"] == "model_manage"
                    && args["action"] == "prepare_resident_vision";
                let consequence = match transfer_operation {
                    Some("export") => "Export this project's indexes and file cards to a ZIP archive. Source files stay unchanged.",
                    Some("import") => "Restore indexes and file cards for this project. Source files stay unchanged.",
                    _ if knowledge_initialization => "Initialize the selected project's knowledge index using this mode.",
                    _ if incident_record => "Record this reviewed incident for the selected project.",
                    _ if resident_vision_prepare => "This can load the configured vision model and use GPU memory. The Hub may unload another model to make room. It does not send an image or run inference.",
                    _ if known_activity_mode.is_some() => known_activity_mode.unwrap(),
                    _ if reading_trace => "Display the selected retained content. It may contain sensitive data.",
                    _ => "This operation may change Hub state. Verify the selected repository and target.",
                };
                if !task_create {
                    ui.add(egui::Label::new(translations::text(self.locale, consequence)).wrap());
                }
                if transfer_operation == Some("export") {
                    let root = args["root"].as_str().unwrap_or_default();
                    let (notice, limited) = self.export_confirmation_notice(root);
                    let mut text = egui::RichText::new(notice);
                    if limited {
                        text = text.color(ui.visuals().warn_fg_color);
                    }
                    ui.add(egui::Label::new(text).wrap());
                }
                let max_height = (ctx.input(|i| i.content_rect().height()) * 0.5).max(120.0);
                egui::ScrollArea::vertical().max_height(max_height).show(ui, |ui| {
                    if task_create {
                        let contract = &args["contract"];
                        ui.strong(translations::text(self.locale, "Project folder"));
                        ui.add(egui::Label::new(egui::RichText::new(
                            args["root"].as_str().unwrap_or("—"),
                        ).monospace()).wrap());

                        if let Some(goal) = contract["goal"].as_str()
                            .filter(|value| !value.trim().is_empty())
                        {
                            ui.strong(translations::text(self.locale, "Goal"));
                            ui.add(egui::Label::new(goal).wrap());
                        }
                        ui.horizontal_wrapped(|ui| {
                            for (key, label) in [("scope", "Scope"), ("risk_profile", "Risk profile")] {
                                let Some(value) = contract.get(key).and_then(Value::as_str)
                                    .filter(|value| !value.trim().is_empty()) else { continue };
                                let localized = match (key, value) {
                                    ("scope", "task") => "Task",
                                    ("scope", "session") => "Session",
                                    ("scope", "repository") => "Repository",
                                    ("scope", "branch") => "Branch",
                                    ("scope", "worktree") => "Worktree",
                                    ("scope", "clone") => "Clone",
                                    ("scope", "global") => "Global",
                                    ("risk_profile", "low") => "Low risk",
                                    ("risk_profile", "normal") => "Normal risk",
                                    ("risk_profile", "high") => "High risk",
                                    ("risk_profile", "critical") => "Critical risk",
                                    _ => "Unknown",
                                };
                                ui.strong(format!("{}:", translations::text(self.locale, label)));
                                ui.label(translations::text(self.locale, localized));
                            }
                        });
                        if let Some(criteria) = contract["acceptance_criteria"].as_array() {
                            ui.strong(translations::text(self.locale, "Criteria and evidence"));
                            let units = contract["slo_profile"]["verified_execution"]["units"]
                                .as_object();
                            for criterion in criteria.iter().filter_map(Value::as_str) {
                                ui.horizontal_wrapped(|ui| {
                                    ui.label("•");
                                    ui.add(egui::Label::new(criterion).wrap());
                                    let evidence_type = units
                                        .and_then(|units| units.get(criterion))
                                        .and_then(|unit| unit["evidence_type"].as_str());
                                    if let Some(evidence_type) = evidence_type {
                                        let evidence = match evidence_type {
                                            "source_review" => translations::text(self.locale, "Source review").to_owned(),
                                            "test" => translations::text(self.locale, "Test").to_owned(),
                                            "benchmark" => translations::text(self.locale, "Benchmark").to_owned(),
                                            _ => format!(
                                                "{}: {evidence_type}",
                                                translations::text(self.locale, "Unknown evidence type"),
                                            ),
                                        };
                                        ui.label(format!(
                                            "{}: {evidence}",
                                            translations::text(self.locale, "Evidence type"),
                                        ));
                                    } else {
                                        ui.label(translations::text(self.locale, "Evidence type unavailable"));
                                    }
                                });
                            }
                        }

                        if let Some(description) = contract["description"].as_str()
                            .filter(|value| !value.trim().is_empty())
                        {
                            ui.strong(translations::text(self.locale, "Description"));
                            ui.add(egui::Label::new(description).wrap());
                        }

                        for (key, label) in [("non_goals", "Non-goals"), ("constraints", "Constraints")] {
                            if let Some(values) = contract.get(key).and_then(Value::as_array)
                                .filter(|values| !values.is_empty())
                            {
                                ui.strong(translations::text(self.locale, label));
                                for value in values.iter().filter_map(Value::as_str) {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.label("•");
                                        ui.add(egui::Label::new(value).wrap());
                                    });
                                }
                            }
                        }
                        if let Some(session_id) = args["context"]["session_id"].as_str()
                            .filter(|value| !value.trim().is_empty())
                        {
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(translations::text(self.locale, "Session ID"));
                                ui.add(egui::Label::new(session_id).wrap());
                            });
                        }
                        ui.collapsing(translations::text(self.locale, "Technical task payload"), |ui| {
                            ui.monospace(serde_json::to_string_pretty(args).unwrap_or_default());
                        });
                    }
                    if plan_edit {
                        ui.strong(translations::text(self.locale, "Plan changes"));
                    }
                    for (key, value) in confirmation_items(payload) {
                        if task_create {
                            continue;
                        }
                        if plan_edit {
                            match key.as_str() {
                                "root" => {
                                    ui.strong(translations::text(self.locale, "Project folder"));
                                    ui.add(egui::Label::new(value).wrap());
                                }
                                "id" => {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.strong(translations::text(self.locale, "Plan ID"));
                                        ui.add(egui::Label::new(value).wrap());
                                    });
                                }
                                "task_id" if !value.trim().is_empty() => {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.strong(translations::text(self.locale, "Task ID"));
                                        ui.add(egui::Label::new(value).wrap());
                                    });
                                }
                                "task_id" | "revision" => {}
                                _ => {
                                    let label = match key.as_str() {
                                        "title" if payload["op"] == "plan_update" => "Plan title",
                                        "title" => "Task title",
                                        "description" => "Description",
                                        "criteria" => "Acceptance criteria",
                                        "next_action" => "Next action",
                                        "accountable_role" => "Accountable role",
                                        "blocker" => "Blocker",
                                        "lifecycle" => "Plan lifecycle",
                                        "default_target_ref" => "Default target reference",
                                        "work_status" => "Work status",
                                        "verified_execution_json" => "Verified execution",
                                        "kind" => "Task kind",
                                        "work_phase" => "Work phase",
                                        "order" => "Task order",
                                        "depends_on_json" => "Dependencies",
                                        "spec_refs_json" => "Specification references",
                                        _ => "",
                                    };
                                    if label.is_empty() {
                                        ui.add(egui::Label::new(format!("{key}: {value}")).wrap());
                                    } else {
                                        ui.strong(translations::text(self.locale, label));
                                        ui.add(egui::Label::new(value).wrap());
                                    }
                                }
                            }
                            continue;
                        }
                        if known_activity_mode.is_some() && key == "mode" {
                            continue;
                        }
                        if reviewed.is_some() && key == "name" {
                            continue;
                        }
                        if reviewed.is_some() && args["fields"].get(&key).is_some_and(|field| field.as_str() == Some(value.as_str())) {
                            continue;
                        }
                        if let Some(operation) = transfer_operation {
                            let label = match (operation, key.as_str()) {
                                ("export", "root") => Some("Project to export"),
                                ("export", "file") => Some("ZIP destination"),
                                ("import", "root") => Some("Project receiving import"),
                                ("import", "file") => Some("ZIP to import"),
                                _ => None,
                            };
                            if let Some(label) = label {
                                ui.strong(translations::text(self.locale, label));
                                ui.add(egui::Label::new(egui::RichText::new(value).monospace()).wrap());
                                continue;
                            }
                        }
                        if knowledge_initialization {
                            if key == "name" || value.trim().is_empty() {
                                continue;
                            }
                            let (label, display_value) = match key.as_str() {
                                "root" => ("Project folder", value.as_str()),
                                "knowledge-mode" => (
                                    "Knowledge mode",
                                    match value.as_str() {
                                        "shared" => translations::text(self.locale, "Shared"),
                                        "review_only" => translations::text(self.locale, "Review only"),
                                        "read_only" => translations::text(self.locale, "Read only"),
                                        _ => value.as_str(),
                                    },
                                ),
                                "project-id" => ("Project ID", value.as_str()),
                                "operation-id" => ("Operation ID", value.as_str()),
                                _ => {
                                    ui.label(format!("{key}: {value}"));
                                    continue;
                                }
                            };
                            ui.strong(translations::text(self.locale, label));
                            ui.label(display_value);
                            continue;
                        }
                        if reviewed.is_some() && key == "root" {
                            ui.strong(translations::text(self.locale, "Project folder"));
                            ui.add(egui::Label::new(value).wrap());
                            continue;
                        }
                        if incident_record && key == "root" {
                            ui.strong(translations::text(self.locale, "Project folder"));
                            ui.label(value);
                            continue;
                        }
                        ui.label(format!("{key}: {value}"));
                    }
                    if plan_edit {
                        for (key, label) in [
                            ("spec_refs_json", "Specification references"),
                            ("work_status", "Work status"),
                            ("verified_execution_json", "Verified execution"),
                        ] {
                            if let Some(value) = args.get(key).filter(|value| !value.is_null()) {
                                ui.strong(translations::text(self.locale, label));
                                ui.add(egui::Label::new(records::display(value)).wrap());
                            }
                        }
                    }
                    if incident_record {
                        let incident = inspector::sanitized_record(&args["incident"]);
                        let render_fact = |ui: &mut egui::Ui, label: &str, value: &str| {
                            ui.horizontal(|ui| {
                                ui.strong(format!("{label}:"));
                                ui.add(egui::Label::new(value).wrap());
                            });
                        };
                        for (key, label) in [
                            ("error_class", "Error class"),
                            ("redacted_message", "Reported message"),
                        ] {
                            if let Some(value) = incident.get(key).and_then(Value::as_str)
                                .filter(|value| !value.trim().is_empty())
                            {
                                render_fact(ui, translations::text(self.locale, label), value);
                            }
                        }
                        if let Some(status) = views::incident_cell(self.locale, "status", &incident) {
                            render_fact(ui, translations::text(self.locale, "Status"), &status);
                        }
                        for (key, label) in [("root_cause", "Root cause"), ("verified_fix", "Verified fix")] {
                            if let Some(value) = incident.get(key).and_then(Value::as_str)
                                .filter(|value| !value.trim().is_empty())
                            {
                                render_fact(ui, translations::text(self.locale, label), value);
                            }
                        }
                        if let Some(raw) = incident.get("operation_class").and_then(Value::as_str)
                            .filter(|value| !value.trim().is_empty())
                        {
                            let humanized = views::incident_cell(self.locale, "operation_class", &incident)
                                .unwrap_or_else(|| raw.to_owned());
                            let value = match raw {
                                "agent" | "command" | "tool" | "mcp" | "verification" => humanized.as_str(),
                                _ => raw,
                            };
                            render_fact(ui, translations::text(self.locale, "Operation"), value);
                        }
                        let known = [
                            "error_class", "redacted_message", "resolved", "status", "root_cause",
                            "verified_fix", "operation_class", "confidence",
                        ];
                        for (key, value) in incident.as_object().into_iter().flatten() {
                            if known.contains(&key.as_str()) || value.is_null()
                                || value.as_str().is_some_and(|text| text.trim().is_empty())
                            {
                                continue;
                            }
                            render_fact(ui, key, &records::display(value));
                        }
                        if let Some(value) = incident.get("confidence")
                            .filter(|value| !value.is_null())
                        {
                            render_fact(ui, translations::text(self.locale, "Confidence"), &records::display(value));
                        }
                    }
                    if let Some(changes) = args["settings"].as_object() {
                        for (key, value) in changes { ui.label(format!("{key}: {value}")); }
                    }
                    if let Some(fields) = args["fields"].as_object() {
                        ui.collapsing(translations::text(self.locale, "Reviewed operator parameters"), |ui| {
                            if reviewed.is_some() {
                                if let Some(action) = args["name"].as_str() {
                                    ui.label(format!("{}: {action}", translations::text(self.locale, "Operator action")));
                                }
                            }
                            for (key, value) in fields {
                                if knowledge_initialization
                                    && value.as_str().is_some_and(|text| text.trim().is_empty())
                                {
                                    continue;
                                }
                                ui.label(format!("{key}: {value}"));
                            }
                        });
                    }
                    if plan_edit {
                        if let Some(revision) = args.get("revision").filter(|value| !value.is_null()) {
                            ui.collapsing(translations::text(self.locale, "Technical details"), |ui| {
                                ui.label(format!(
                                    "{}: {}",
                                    translations::text(self.locale, "Revision"),
                                    records::display(revision),
                                ));
                            });
                        }
                    }
                    if payload["op"] == "change_transaction" {
                        ui.collapsing(translations::text(self.locale, "Exact reviewed Git transaction"), |ui| {
                            for key in ["expected_tree", "expected_change_set_id", "operation_id", "paths", "hunk_ids", "message", "sequence", "record", "allow_mixed_staged", "verification_manifest"] {
                                if let Some(value) = args.get(key).filter(|value| !value.is_null()) {
                                    ui.label(key);
                                    ui.monospace(serde_json::to_string_pretty(value).unwrap_or_default());
                                }
                            }
                        });
                    }
                });
                if !reading_trace {
                    ui.small(translations::text(self.locale, "Escape cancels without applying changes."));
                }
                ui.horizontal(|ui| {
                    if ui.button(translations::text(self.locale, "Cancel")).clicked() { decision = Some(false); }
                    if ui.button(translations::text(self.locale, "Confirm")).clicked() { decision = Some(true); }
                });
            });
            if let Some(accepted) = decision {
                if let Some(pending) = self.pending.take() {
                    if accepted {
                        self.changes.confirmed(&pending.label);
                        if self.current() == "Project and diagnostics archives"
                            && matches!(
                                pending.payload["op"].as_str(),
                                Some("bundle_export" | "bundle_import" | "diagnostics_export")
                            )
                        {
                            self.shell.expanded_actions = false;
                            let workspace_panel = egui::Id::unique((
                                "workspace_panel",
                                self.scope_id,
                                self.current(),
                            ));
                            ctx.data_mut(|data| data.insert_temp(workspace_panel, false));
                        }
                        if pending.payload["op"] == "incident_record_save" {
                            self.entity = self.snapshot.as_ref()
                                .filter(|_| self.snapshot_view == "Incident preview")
                                .filter(|preview| preview["preview_digest"] == pending.payload["args"]["preview_digest"])
                                .and_then(|preview| preview["after"]["id"].as_str())
                                .unwrap_or_default().to_owned();
                        }
                        self.submit(ctx, pending.label, pending.payload);
                    }
                }
            }
        }
        if self.installation_open {
            let mut open = true;
            let mut apply = false;
            let window_width = (ctx.input(|i| i.content_rect().width()) - 64.0).clamp(360.0, 640.0);
            let body_height =
                (ctx.input(|i| i.content_rect().height()) - 180.0).clamp(150.0, 520.0);
            egui::Window::new(translations::text(self.locale, "Hub installation"))
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .default_width(window_width)
                .show(ctx, |ui| {
                    egui::ScrollArea::vertical()
                        .id_salt("hub_installation_fields")
                        .max_height(body_height)
                        .auto_shrink([false, true])
                        .show(ui, |ui| {
                            if self.installation_error.is_some() {
                                ui.strong(translations::text(self.locale, "Hub installation not found"));
                                ui.label(translations::text(self.locale, "Choose a trusted Hub checkout folder, then retry the connection."));
                                if let Some(details) = &self.installation_error {
                                    ui.collapsing(translations::text(self.locale, "Technical details"), |ui| { ui.monospace(details); });
                                }
                            }
                            let root_label = ui.label(translations::text(self.locale, "Trusted Hub checkout (contains tools/hubctl.py)"));
                            ui.text_edit_singleline(&mut self.root_input).labelled_by(root_label.id);
                            if ui.button(translations::text(self.locale, "Choose Hub folder…")).clicked() {
                                if let Some(path) = rfd::FileDialog::new().pick_folder() {
                                    self.root_input = path.to_string_lossy().into_owned();
                                }
                            }
                            let python_label = ui.label(translations::text(self.locale, "Python interpreter used by that Hub installation"));
                            ui.text_edit_singleline(&mut self.python_input).labelled_by(python_label.id);
                            let config_label = ui.label(translations::text(self.locale, "Config path (optional)"));
                            ui.text_edit_singleline(&mut self.config_input).labelled_by(config_label.id);
                            ui.label(translations::text(self.locale, "Only select installations and interpreters you trust. No credentials are saved by this GUI."));
                        });
                    ui.separator();
                    if ui.add_enabled(!self.root_input.trim().is_empty(), egui::Button::new(translations::text(self.locale, if self.installation_error.is_some() { "Retry connection" } else { "Apply for this session" }))).clicked() { apply = true; }
                });
            if apply {
                self.request_workspace_transition(
                    ctx,
                    drafts::Transition::Installation {
                        root: self.root_input.clone(),
                        python: self.python_input.clone(),
                        config: self.config_input.clone(),
                    },
                );
                open = self.installation_open;
            }
            self.installation_open = open;
        }
    }

    fn apply_pending_archive_result_auto_open(&mut self, ctx: &egui::Context) {
        let Some((scope_id, view_id, _request_id)) =
            self.pending_archive_result_auto_open.take()
        else {
            return;
        };
        let workspace_panel = egui::Id::unique((
            "workspace_panel",
            self.scope_id,
            self.current(),
        ));
        let workspace_form_open = !self.raw_view
            && ctx.data_mut(|data| data.get_temp::<bool>(workspace_panel))
                .unwrap_or(true);
        let current_receipt_is_target = self.snapshot.as_ref().is_some_and(|receipt| {
            views::should_auto_open_archive_receipt(
                &self.snapshot_view,
                self.current(),
                scope_id == self.scope_id,
                view_id == self.view_id,
                workspace_form_open,
                receipt,
            )
        });
        if current_receipt_is_target {
            ctx.data_mut(|data| data.insert_temp(workspace_panel, false));
        }
    }
}

impl eframe::App for Desktop {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if single_instance::take_restore_request(ctx) {
            self.restore_main_window(ctx);
        }
        self.handle_tray_commands(ctx);
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let previous_locale = self.locale;
        self.render_ui(ui);
        if self.locale != previous_locale {
            if let Some(tray) = &mut self.tray {
                if tray.set_locale(self.locale).is_err() {
                    self.tray_status_warning = true;
                }
            }
        }
    }

    fn save(&mut self, storage: &mut dyn eframe::Storage) {
        save_pricing_profile(storage, &self.selected_pricing_profile);
        save_startup_preference(storage, self.start_at_login);
        self.locale.save(storage);
        self.shell.save(storage);
    }
}

#[cfg(test)]
mod settings_tab_scroll_tests {
    use super::*;

    #[test]
    fn settings_tab_scroll_id_tracks_each_active_tab_independently() {
        let ctx = egui::Context::default();
        let scope_id = 7;
        let view_id = 11;
        let selection_id = egui::Id::unique(("settings_tab_selection", scope_id, view_id));

        let desktop = settings_tab_scroll_id(&ctx, scope_id, view_id, false);
        let focused_telemetry = settings_tab_scroll_id(&ctx, scope_id, view_id, true);
        assert_ne!(desktop, focused_telemetry);
        ctx.data_mut(|data| data.insert_temp(selection_id, "telemetry"));
        let telemetry = settings_tab_scroll_id(&ctx, scope_id, view_id, false);
        assert_ne!(desktop, telemetry);
        assert_eq!(telemetry, focused_telemetry);
        assert_eq!(telemetry, settings_tab_scroll_id(&ctx, scope_id, view_id, false));

        ctx.data_mut(|data| data.insert_temp(selection_id, "hub_settings"));
        let hub_settings = settings_tab_scroll_id(&ctx, scope_id, view_id, false);
        assert_ne!(telemetry, hub_settings);
        assert_ne!(desktop, hub_settings);
    }
}

#[cfg(test)]
mod transfer_tab_scroll_tests {
    use super::*;

    #[test]
    fn transfer_mode_scroll_id_is_independent_for_export_restore_and_maintenance() {
        let ctx = egui::Context::default();
        let scope_id = 17;
        let selection_id = egui::Id::unique(("transfers_tab_selection", scope_id));

        let export = transfer_tab_scroll_id(&ctx, scope_id);
        ctx.data_mut(|data| data.insert_temp(selection_id, 1usize));
        let restore = transfer_tab_scroll_id(&ctx, scope_id);
        assert_ne!(export, restore);
        assert_eq!(restore, transfer_tab_scroll_id(&ctx, scope_id));

        ctx.data_mut(|data| data.insert_temp(selection_id, 2usize));
        let maintenance = transfer_tab_scroll_id(&ctx, scope_id);
        assert_ne!(restore, maintenance);
        assert_ne!(export, maintenance);
    }
}

#[cfg(test)]
mod table_row_range_tests {
    use super::*;

    #[test]
    fn returns_visible_ranges_for_large_tables_and_handles_empty_or_invalid_inputs() {
        let viewport =
            |top, bottom| egui::Rect::from_min_max(egui::pos2(0.0, top), egui::pos2(500.0, bottom));
        let count = 12_000;
        assert_eq!(table_row_range(viewport(0.0, 40.0), 0.0, 20.0, count), 0..2);
        assert_eq!(
            table_row_range(viewport(100_000.0, 100_060.0), 0.0, 20.0, count),
            5000..5003
        );
        assert_eq!(
            table_row_range(viewport(239_960.0, 240_000.0), 0.0, 20.0, count),
            11998..12000
        );
        assert_eq!(table_row_range(viewport(0.0, 40.0), 0.0, 20.0, 0), 0..0);
        assert_eq!(table_row_range(viewport(0.0, 40.0), 0.0, 0.0, count), 0..0);
        assert_eq!(
            table_row_range(viewport(0.0, 40.0), 0.0, f32::NAN, count),
            0..0
        );
    }
}

#[cfg(test)]
mod unified_results_scroll_tests {
    use super::*;

    #[test]
    fn results_scroll_reaches_first_and_last_request_and_preserves_filter_focus_and_selection() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Requests").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Requests".into();
        app.snapshot = Some(json!({
            "timeline": (0..12_000).map(|index| json!({
                "request_id": format!("request-{index:05}"),
                "action": "read",
                "success": true,
                "status_code": 200,
                "duration_ms": 10_000 + index
            })).collect::<Vec<_>>()
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut frame_time = 0.0;
        let mut frame = |app: &mut Desktop, events| {
            frame_time += 1.0 / 60.0;
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    time: Some(frame_time),
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let has_label = |output: &egui::FullOutput, label| {
            output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
        };

        app.filter = "read".into();
        app.refilter();
        let filtered = frame(&mut app, vec![]);
        assert!(has_label(&filtered, "10000 ms"));
        assert_eq!(app.filter, "read");

        let initial = frame(&mut app, vec![]);
        assert!(
            has_label(&initial, "10000 ms"),
            "first row should be visible at the top"
        );
        let access_node = |output: &egui::FullOutput, label| {
            output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .map(|(_, node)| {
                    node.bounds()
                        .unwrap_or_else(|| panic!("{label} should expose bounds"))
                })
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        let request_identity_for_duration = |output: &egui::FullOutput, duration, request_id| {
            let update = output.platform_output.accesskit_update.as_ref().unwrap();
            let row = access_node(output, duration);
            let row_center_y = (row.y0 + row.y1) * 0.5;
            update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label().is_some_and(|label| label.contains(request_id))
                        && node.bounds().is_some_and(|bounds| {
                            bounds.y0 <= row_center_y && row_center_y <= bounds.y1
                        })
                })
                .and_then(|(_, node)| node.bounds())
                .expect("request row should expose its exact selectable identity")
        };
        let click = |bounds: egui::accesskit::Rect| {
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) * 0.5) as f32,
                ((bounds.y0 + bounds.y1) * 0.5) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            (position, pointer(true), pointer(false))
        };

        let (first_row_position, first_row_press, first_row_release) =
            click(request_identity_for_duration(
                &initial,
                "10000 ms",
                "request-00000",
            ));
        frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(first_row_position),
                first_row_press,
            ],
        );
        frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(first_row_position),
                first_row_release,
            ],
        );
        assert_eq!(
            app.record_detail
                .as_ref()
                .and_then(|record| record["request_id"].as_str()),
            Some("request-00000"),
            "selecting the first row should open its request detail"
        );
        let selected = frame(&mut app, vec![]);
        let back_to_history = access_node(&selected, "Back to Request history");
        let (back_position, back_press, back_release) = click(back_to_history);
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(back_position), back_press],
        );
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(back_position), back_release],
        );
        let history = frame(&mut app, vec![]);
        assert!(app.record_detail.is_none());
        assert_eq!(app.entity, "request-00000", "return should preserve the selected request identity");

        let history_tree = history
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap();
        let filter = history_tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::TextInput
                    && (node.value() == Some("read")
                        || node
                            .label()
                            .is_some_and(|label| label.to_ascii_lowercase().contains("filter")))
            })
            .and_then(|(_, node)| node.bounds())
            .expect("returned request history should restore its filter text input");
        let (filter_position, filter_press, filter_release) = click(filter);
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(filter_position), filter_press],
        );
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(filter_position), filter_release],
        );
        let focused_before_scroll = ctx.memory(|memory| memory.focused());
        assert!(
            focused_before_scroll.is_some(),
            "filter should receive keyboard focus"
        );

        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(filter_position),
                egui::Event::MouseWheel {
                    unit: egui::MouseWheelUnit::Point,
                    delta: egui::vec2(0.0, -1_000_000.0),
                    phase: egui::TouchPhase::Move,
                    source: egui::MouseWheelSource::Wheel,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        let mut bottom = frame(&mut app, vec![]);
        for _ in 0..30 {
            if has_label(&bottom, "21999 ms") {
                break;
            }
            bottom = frame(&mut app, vec![]);
        }
        assert!(
            has_label(&bottom, "21999 ms"),
            "scrolling from the controls area should reach the final row"
        );
        assert_eq!(
            app.filter, "read",
            "the filter control state should survive scrolling"
        );
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            focused_before_scroll,
            "scrolling should preserve keyboard focus"
        );
        assert_eq!(
            app.entity, "request-00000",
            "scrolling should preserve the selected request identity"
        );

        let last_row_bounds = request_identity_for_duration(
            &bottom,
            "21999 ms",
            "request-11999",
        );
        let (last_row_position, last_row_press, last_row_release) = click(last_row_bounds);
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(last_row_position), last_row_press],
        );
        frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(last_row_position),
                last_row_release,
            ],
        );
        assert_eq!(
            app.record_detail
                .as_ref()
                .and_then(|record| record["request_id"].as_str()),
            Some("request-11999")
        );
        let selected_last = frame(&mut app, vec![]);
        let back = access_node(&selected_last, "Back to Request history");
        let (back_position, back_press, back_release) = click(back);
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(back_position), back_press],
        );
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(back_position), back_release],
        );
        let returned_bottom = frame(&mut app, vec![]);
        assert!(app.record_detail.is_none());
        let restored_last_row = request_identity_for_duration(
            &returned_bottom,
            "21999 ms",
            "request-11999",
        );
        assert!(
            (restored_last_row.y0 - last_row_bounds.y0).abs() < 2.0,
            "closing the detail should return to the same virtualized row position"
        );
        let last_focus_id = ctx.data(|data| data.get_temp::<egui::Id>(egui::Id::unique((
            "record_focus_restore_last", app.scope_id, app.page, app.view,
        ))));
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            last_focus_id,
            "closing the detail should return keyboard focus to the exact request row link"
        );
        assert!(last_focus_id.is_some(), "exact request link should receive focus");
    }
}

#[cfg(test)]
mod record_scroll_isolation_tests {
    use super::*;

    #[test]
    fn results_scroll_isolated_by_scope_and_task_list_or_detail() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        let (page, view) = view_destination("Projects").unwrap();
        app.navigate(page, view);
        let projects = results_content_scroll_id(&app, &ctx);
        assert_eq!(projects, results_content_scroll_id(&app, &ctx));

        let mut another_scope = Desktop::ready_for_test();
        another_scope.page = app.page;
        another_scope.view = app.view;
        another_scope.scope_id = app.scope_id.wrapping_add(1);
        assert_ne!(projects, results_content_scroll_id(&another_scope, &ctx));

        let (page, view) = view_destination("Tasks").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Tasks".into();
        let task_list = results_content_scroll_id(&app, &ctx);
        app.snapshot_view = "Inspect task contract".into();
        app.entity = "task-one".into();
        let task_detail = results_content_scroll_id(&app, &ctx);
        assert_ne!(task_list, task_detail);
        assert_eq!(task_detail, results_content_scroll_id(&app, &ctx));
        app.entity = "task-two".into();
        assert_ne!(task_detail, results_content_scroll_id(&app, &ctx));

        let (page, view) = view_destination("Memory").unwrap();
        app.navigate(page, view);
        app.set_memory_panel_key(&ctx, "search");
        let memory_search = results_content_scroll_id(&app, &ctx);
        app.set_memory_panel_key(&ctx, "create");
        let memory_create = results_content_scroll_id(&app, &ctx);
        app.set_memory_panel_key(&ctx, "manage");
        let memory_manage = results_content_scroll_id(&app, &ctx);
        assert_ne!(memory_search, memory_create);
        assert_ne!(memory_search, memory_manage);
        assert_ne!(memory_create, memory_manage);
    }

    #[test]
    fn detail_scroll_starts_fresh_per_open_and_list_identity_is_preserved() {
        let ctx = egui::Context::default();
        let (page, view) = view_destination("Requests").unwrap();
        let list_app = {
            let mut app = Desktop::ready_for_test();
            app.navigate(page, view);
            app
        };
        let list_scroll = results_content_scroll_id(&list_app, &ctx);
        let first = json!({"request_id":"request-a"});
        let first_epoch = record_detail_scroll_epoch(&ctx, list_app.scope_id, page, view,
            Some(("Requests", &first))).unwrap();
        assert_eq!(first_epoch, record_detail_scroll_epoch(&ctx, list_app.scope_id, page, view,
            Some(("Requests", &first))).unwrap());

        let second = json!({"request_id":"request-b"});
        let second_epoch = record_detail_scroll_epoch(&ctx, list_app.scope_id, page, view,
            Some(("Requests", &second))).unwrap();
        assert_ne!(first_epoch, second_epoch);
        assert_eq!(list_scroll, results_content_scroll_id(&list_app, &ctx),
            "opening a record detail must not change the virtualized list area identity");

        assert!(record_detail_scroll_epoch(&ctx, list_app.scope_id, page, view, None).is_none());
        let reopened = record_detail_scroll_epoch(&ctx, list_app.scope_id, page, view,
            Some(("Requests", &first))).unwrap();
        assert_ne!(first_epoch, reopened, "reopening a detail starts at its beginning");
    }

    #[test]
    fn focus_restore_uses_exact_ids_for_requests_plans_and_incidents() {
        let request = json!({"request_id":"request-exact", "title":"same title"});
        let plan = json!({"id":"plan-exact", "title":"same title"});
        let incident = json!({"incident_id":"incident-exact", "title":"same title"});
        assert_eq!(record_row_focus_identity("Requests", &request).as_deref(), Some("request-exact"));
        assert_eq!(record_row_focus_identity("Plans", &plan).as_deref(), Some("plan-exact"));
        assert_eq!(record_row_focus_identity("Incidents", &incident).as_deref(), Some("incident-exact"));
        assert_ne!(record_row_focus_identity("Incidents", &incident), record_row_focus_identity("Incidents", &json!({"title":"same title"})));
    }

    #[test]
    fn memory_selection_requires_exact_scope_and_does_not_replace_a_reason_draft() {
        let record = json!({
            "record_id":"memory-17",
            "scope":"session",
            "scope_id":"session-a"
        });
        assert_eq!(memory_result_selection(
            &record, "session", "session-a", "C:/repo", None, "",
        ), Some("memory-17"));
        assert_eq!(memory_result_selection(
            &record, "task", "session-a", "C:/repo", None, "",
        ), None, "records from another scope must not be selectable");
        assert_eq!(memory_result_selection(
            &record, "session", "session-b", "C:/repo", None, "",
        ), None, "records from another exact scope identity must not be selectable");
        assert_eq!(memory_result_selection(
            &record, "session", "session-a", "C:/repo", None, "keep this reason",
        ), None, "a drafted reason blocks all row selection");
    }

    #[test]
    fn repository_memory_uses_api_project_id_not_the_root_path() {
        let project_id = "project-42";
        let root = "C:/projects/repo";
        let repo_record = json!({
            "record_id":"memory-repo-1",
            "scope":"repository",
            "scope_id":project_id
        });
        let id = memory_repository_project_id(&[&repo_record], root)
            .expect("one root-bound project identity");
        assert_eq!(id, Some(project_id));
        assert_ne!(id, Some(root), "API project ID is distinct from filesystem path");
        assert_eq!(memory_result_selection(
            &repo_record, "repository", "", root, id, "",
        ), Some("memory-repo-1"));

        let another_project = json!({
            "record_id":"memory-repo-2",
            "scope":"repository",
            "scope_id":"project-99"
        });
        assert!(memory_repository_project_id(&[&repo_record, &another_project], root).is_err(),
            "mixed project identities in one answer must block selection");
        assert_eq!(memory_result_selection(
            &another_project, "repository", "", root, None, "",
        ), None);
    }
}

#[cfg(test)]
mod event_follow_tests {
    use super::*;

    #[test]
    fn live_views_pause_follow_for_record_details_and_explain_the_snapshot() {
        for (view, locale, expected) in [
            ("Activity", settings::Locale::English, "This is a snapshot. Automatic following will resume when you return."),
            ("Agent event stream", settings::Locale::Czech, "Toto je snímek. Automatické sledování se po návratu obnoví."),
            ("Active requests", settings::Locale::English, "This is a snapshot. Automatic following will resume when you return."),
        ] {
            let mut app = Desktop::ready_for_test();
            let (page, view_id) = view_destination(view).unwrap();
            app.navigate(page, view_id);
            app.auto_probe = false;
            app.locale = locale;
            app.activity_follow = true;
            app.auto_live = true;
            app.active_requests_follow = true;
            app.last_live = Instant::now() - Duration::from_secs(2);
            app.record_detail = Some(json!({"request_id":"req-1","request_id_exact":true,"action":"Observed"}));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    focused: true,
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 650.0))),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
            assert!(labels.contains(&expected), "{view} snapshot notice missing: {labels:?}");
            assert!(app.operations.is_empty(), "{view} automatic follow must pause with detail open");
            assert_eq!(app.activity_follow, true);
            assert_eq!(app.auto_live, true);
            assert_eq!(app.active_requests_follow, true);
        }
    }

    #[test]
    fn task_editor_has_one_exit_and_escape_keeps_the_draft() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = std::env::temp_dir().to_string_lossy().into_owned();
        (app.page, app.view) = view_destination("Tasks").unwrap();
        app.goal = "Keep draft 42".into();
        app.shell.open_plan_editor = true;
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO, egui::vec2(800.0, 600.0),
                )),
                events,
                ..Default::default()
            }, |ui| app.render_ui(ui))
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label()).collect();
        assert_eq!(labels.iter().filter(|&&s| s == "Close editor").count(), 1, "{labels:?}");
        assert!(!labels.contains(&"Back to results"));
        assert!(app.task_editor_visible(&ctx));
        let _ = frame(&mut app, vec![egui::Event::Key {
            key: egui::Key::Escape,
            physical_key: Some(egui::Key::Escape),
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        }]);
        assert!(!app.shell.expanded_actions);
        assert!(!app.shell.open_plan_editor);
        assert_eq!(app.goal, "Keep draft 42");
        assert!(app.pending.is_none());
    }

    #[test]
    fn plan_record_leads_with_the_task_and_opens_its_exact_draft() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/plan-detail-fixture".into();
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "selected_plan".into();
        app.plan_task = "selected_card".into();
        let title = "Review the published workflow";
        let task = json!({
            "id": "selected_card",
            "title": title,
            "description": "Check the desktop plan workflow.",
            "next_action": "Run its scoped verification."
        });
        let response = json!({"success":true,"file_revision":"revision-a","plan":{
            "id":"selected_plan","title":"Desktop plan","tasks":{"selected_card":task}
        }});
        app.plan_draft = PlanDraft::from_response(&response, "selected_plan", "selected_card");
        assert!(app.plan_draft.is_some());
        app.record_detail = Some(task);
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(&mut app, vec![]);
        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = |label| {
            tree.nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        let edit = bounds("Edit details in workspace");
        assert!(output.shapes.iter().any(|entry| {
            let egui::Shape::Text(text) = &entry.shape else {
                return false;
            };
            let bounds = text.galley.rect.translate(text.pos.to_vec2());
            text.galley.text() == title
                && entry.clip_rect.contains_rect(bounds)
                && f64::from(bounds.max.y) < edit.y0
        }));
        let pos = egui::pos2(
            ((edit.x0 + edit.x1) / 2.0) as f32,
            ((edit.y0 + edit.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            render(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert!(app.record_detail.is_none() && app.shell.open_plan_editor);
        assert_eq!(app.entity, "selected_plan");
        assert_eq!(app.plan_task, "selected_card");
        assert!(app.plan_draft.is_some() && app.pending.is_none() && app.operations.is_empty());
    }

    #[test]
    fn tray_startup_hides_only_on_the_first_ui_pass() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.hide_on_first_paint = true;
        (app.page, app.view) = view_destination("Settings").expect("Settings view");
        let previous_view = (app.page, app.view);

        for expected_hide in [true, false] {
            let output =
                crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| app.render_ui(ui));
            let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
            assert_eq!(
                commands.contains(&egui::ViewportCommand::Visible(false)),
                expected_hide
            );
            assert_eq!(
                (app.page, app.view),
                previous_view,
                "tray startup must preserve the selected view"
            );
        }
    }

    #[test]
    fn missing_install_probe_uses_one_recovery_prompt_and_clears_stale_results() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_prompted = false;
        app.response_error = Some(feedback::Failure::new("Projects", "old error"));
        app.report_missing_install("missing root details");

        assert!(app.installation_open);
        assert!(app.installation_prompted);
        assert!(app.installation_error.as_deref() == Some("missing root details"));
        assert!(app.response_error.is_none());

        app.installation_open = false;
        app.report_missing_install("updated root details");
        assert!(
            !app.installation_open,
            "do not reopen a dismissed prompt every probe"
        );
        assert!(app.installation_error.as_deref() == Some("updated root details"));
    }

    #[test]
    fn missing_install_recovery_is_actionable_without_duplicate_footer_status() {
        for size in [
            egui::vec2(800.0, 500.0),
            egui::vec2(800.0, 760.0),
            egui::vec2(1200.0, 760.0),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.install.root = std::path::PathBuf::new();
            app.installation_error = app.install.root_error();
            app.installation_open = true;

            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let input = || egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            assert!(app.installation_open);
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(
                labels.contains(&"Choose Hub folder…"),
                "{size:?}: {labels:?}"
            );
            assert!(labels.contains(&"Retry connection"), "{size:?}: {labels:?}");
            assert!(
                labels.contains(&"Technical details"),
                "{size:?}: {labels:?}"
            );
            assert!(
                labels.contains(&"Hub installation not found"),
                "{size:?}: {labels:?}"
            );
            assert!(
                !labels.contains(&"Choose folder"),
                "the footer recovery action is suppressed while the dialog is open"
            );
            for label in ["Choose Hub folder…", "Retry connection"] {
                let bounds = tree
                    .nodes
                    .iter()
                    .find(|(_, node)| node.label() == Some(label))
                    .and_then(|(_, node)| node.bounds())
                    .expect("primary installation recovery action has bounds");
                assert!(
                    bounds.y0 >= 0.0 && bounds.y1 <= f64::from(size.y),
                    "{label} is clipped at {size:?}: {bounds:?}"
                );
            }
        }
    }

    #[test]
    fn tray_failure_keeps_an_accessible_persistent_warning_and_explicit_exit() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.drafts.tray_unavailable_close_warning = true;
        let (tx, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "read:active-requests".into(),
            conflict_scope: app.repo.clone(),
            label: "Active requests".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.sync_busy();

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(
            labels
                .iter()
                .any(|label| label.contains("System tray unavailable")),
            "{labels:?}"
        );
        assert!(
            labels.contains(&"The Hub service will keep running."),
            "{labels:?}"
        );
        assert!(labels.contains(&"Exit desktop"), "{labels:?}");
        let exit = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Exit desktop"))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing Exit desktop button: {labels:?}"));
        let exit_pos = egui::pos2(
            ((exit.x0 + exit.x1) / 2.0) as f32,
            ((exit.y0 + exit.y1) / 2.0) as f32,
        );
        let mut last_output = None;
        for pressed in [true, false] {
            last_output = Some(crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    events: vec![
                        egui::Event::PointerMoved(exit_pos),
                        egui::Event::PointerButton {
                            pos: exit_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            ));
        }
        assert!(
            last_output.unwrap().viewport_output[&egui::ViewportId::ROOT]
                .commands
                .contains(&egui::ViewportCommand::Close)
        );
        assert_eq!(app.busy.as_deref(), Some("Active requests"));
        assert_eq!(
            app.operations.len(),
            1,
            "explicit exit does not cancel work"
        );
        drop(tx);
    }

    #[test]
    fn tray_failure_warning_and_exit_action_use_czech_copy() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = settings::Locale::Czech;
        app.drafts.tray_unavailable_close_warning = true;

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(
            labels
                .iter()
                .any(|label| label.contains("Systémová lišta není k dispozici")),
            "{labels:?}"
        );
        assert!(
            labels.contains(&"Služba Hubu poběží dál."),
            "{labels:?}"
        );
        assert!(labels.contains(&"Ukončit desktop"), "{labels:?}");
    }

    #[test]
    fn tray_status_worker_failure_has_persistent_localized_diagnostic() {
        for (locale, expected) in [
            (
                settings::Locale::English,
                "Tray status updates failed. The tray icon and its actions remain available.",
            ),
            (
                settings::Locale::Czech,
                "Aktualizace stavu na liště selhala. Ikona i její akce zůstávají dostupné.",
            ),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.tray_status_warning = true;

            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let input = || egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 700.0),
                )),
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();

            assert!(labels.contains(&expected), "{labels:?}");
        }
    }

    #[test]
    fn missing_install_recovery_uses_czech_copy_when_selected() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = settings::Locale::Czech;
        app.install.root = std::path::PathBuf::new();
        app.installation_error = app.install.root_error();
        app.installation_open = true;

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Vybrat složku Hubu…"), "{labels:?}");
        assert!(labels.contains(&"Zkusit připojení znovu"));
        assert!(labels.contains(&"Technické podrobnosti"));
        assert!(labels.contains(&"Instalaci Hubu se nepodařilo najít"));
    }

    #[test]
    fn window_catalog_translates_common_workspace_and_empty_state_copy() {
        for (english, czech) in [
            ("Workspace", "Pracovní prostor"),
            ("Metrics period", "Období metrik"),
            ("No data loaded", "Nejsou načtena žádná data"),
            ("No matching records", "Žádné odpovídající záznamy"),
            ("No endpoint rows returned", "Nebyla vrácena žádná data endpointů"),
            (
                "The endpoint report returned no rows. Change the project scope or refresh to check again.",
                "Přehled endpointů nevrátil žádné řádky. Změňte rozsah projektu nebo obnovte data.",
            ),
            ("Endpoint results are incomplete", "Výsledky endpointů nejsou úplné"),
            (
                "The response is partial or its freshness is unverified; an empty endpoint list does not confirm that no endpoint records exist.",
                "Odpověď je částečná nebo její aktuálnost není ověřená; prázdný seznam nepotvrzuje, že neexistují žádné záznamy endpointů.",
            ),
            ("Confirm operation", "Potvrdit operaci"),
            ("Select registered project…", "Vybrat registrovaný projekt…"),
            ("Manage projects", "Spravovat projekty"),
        ] {
            assert_eq!(translations::text(settings::Locale::Czech, english), czech);
        }
    }

    #[test]
    fn raster_review_prefills_a_prompt_without_overwriting_existing_text() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Vision review").unwrap();
        app.snapshot = Some(json!({"success": true, "artifacts": []}));
        let ctx = egui::Context::default();

        app.open_raster_review(&ctx);
        assert!(app.prompt.contains("raster diagram"));
        app.prompt = "Ask only about the labels".into();
        app.open_raster_review(&ctx);

        assert_eq!(app.prompt, "Ask only about the labels");
        assert!(app.pending.is_none() && app.operations.is_empty());
    }

    #[test]
    fn confirmed_trace_content_is_visible_without_a_second_reveal_step() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Trace index").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Trace content".into();

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        for (text, expected) in [
            ("retained task input", "retained task input"),
            ("", "No captured characters in this field."),
        ] {
            app.snapshot = Some(json!({
                "success":true,
                "content_page":{"field":"request","offset":0,"total_chars":text.len(),"text":text}
            }));
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&expected));
            assert_eq!(labels.contains(&"Copy sensitive content"), !text.is_empty());
            assert!(!labels.contains(&"Reveal raw stored content (sensitive)"));
        }
    }

    #[test]
    fn disabled_trace_index_explains_the_gate_and_loads_telemetry_settings() {
        check_telemetry_settings_link("Trace index", false);
    }

    #[test]
    fn request_history_disabled_error_links_settings_without_empty_filters() {
        check_telemetry_settings_link("Requests", true);
    }

    fn check_telemetry_settings_link(source: &str, disabled_error: bool) {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = PathBuf::from("/nonexistent-telemetry-link-test-installation");
        let (page, view) = view_destination(source).unwrap();
        assert!(app.navigate(page, view));
        if disabled_error {
            app.response_error = Some(feedback::Failure::new(
                source,
                "Detailed telemetry is off. Select Telemetry > Detailed telemetry.",
            ));
        } else {
            app.snapshot_view = source.into();
            app.snapshot = Some(json!({"success":true,"enabled":false,"items":[],"total":0}));
        }

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(&mut app, vec![]);
        let tree = render(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        if disabled_error {
            assert!(labels.iter().any(|label| label.contains("sensitive request content")));
            assert!(!labels.contains(&"Request status"));
            assert!(!labels.contains(&"Reset filters"));
        } else {
            assert!(labels.contains(&"Detailed telemetry is off"));
        }
        assert!(!labels.contains(&"No records returned"));
        let button = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Open telemetry settings")
                    && node.role() == egui::accesskit::Role::Button)
                    .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((button.x0 + button.x1) / 2.0) as f32,
            ((button.y0 + button.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            render(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert_eq!(app.current(), "Settings");
        assert_eq!(app.shell.telemetry_focus_view, Some(app.view_id));
        app.operations.clear();
        let (_pending_settings_sender, pending_settings_receiver) =
            std::sync::mpsc::channel::<Completed>();
        let pending_request_id = u64::MAX;
        app.operations.push(RunningOperation {
            request_id: pending_request_id,
            scope_id: app.scope_id,
            key: "settings-read-fixture".into(),
            conflict_scope: String::new(),
            label: "Settings".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver: pending_settings_receiver,
        });
        app.latest_view_read = Some((app.scope_id, app.view_id, pending_request_id));
        assert!(app.operations.iter().any(|op| op.label == "Settings"));

        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(
            labels.contains(&"Detailed telemetry may retain sensitive request content."),
            "the pending settings read must not prevent selecting Telemetry: {labels:?}"
        );
        assert!(!labels.contains(&"Appearance and language"), "{labels:?}");
        let selection_id = egui::Id::unique(("settings_tab_selection", app.scope_id, app.view_id));
        assert_eq!(
            ctx.data(|data| data.get_temp::<&'static str>(selection_id)),
            Some("telemetry"),
            "the deep link must persist Telemetry selection after its one-shot focus marker is consumed",
        );
        assert!(
            app.operations.iter().any(|op| op.label == "Settings"),
            "the settings read remains pending while Telemetry tab is selected"
        );
    }

    #[test]
    fn selected_record_replaces_workspace_with_readable_details() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Activity".into();
        app.snapshot = Some(json!({
            "success":true,
            "events":[{"seq":41,"kind":"event","agent":"codex","action":"local_ai_task","success":true,"duration_ms":12}]
        }));
        app.record_detail = Some(json!({
            "seq":41,
            "kind":"event",
            "agent":"codex",
            "action":"local_ai_task",
            "input":"retained task input",
            "output":"retained task output"
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1600.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Back to Activity"));
        assert!(labels.contains(&"retained task input"));
        assert!(labels.contains(&"retained task output"));
        assert!(!labels.contains(&"Read task input"));
        assert!(!labels.contains(&"Read task output"));
        assert!(!labels.contains(&"Records"));

        let bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Back to Activity"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = render(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let output = render(&mut app, vec![]);
        assert!(
            app.record_detail.is_none(),
            "Back action should close record detail"
        );
        assert_eq!(app.current(), "Activity");
        assert_eq!(app.snapshot.as_ref().unwrap()["events"][0]["seq"], 41);
        let _ = output;
    }

    #[test]
    fn empty_activity_does_not_show_successful_response_as_an_event() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Activity".into();
        app.snapshot = Some(json!({"success":true,"events":[]}));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 500.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(labels.contains(&"No recent activity yet."));
        assert!(!labels.contains(&"Succeeded"));
        assert!(!labels.contains(&"Copy redacted record"));
    }

    #[test]
    fn task_payload_actions_are_directly_available_from_activity_detail() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(app.navigate(page, view));
        app.record_detail = Some(json!({
            "seq":42,
            "kind":"event",
            "agent":"codex",
            "action":"local_ai_task",
            "trace_id":"trace-task-42"
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 800.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Read task input"));
        assert!(labels.contains(&"Read task output"));
        assert!(labels.contains(&"Open trace for input/output"));

        let bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Read task input"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 800.0),
                    )),
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
        }
        assert_eq!(app.current(), "Trace index");
        assert_eq!(app.trace_content_field, "request");
        let pending = app.pending.as_ref().expect("explicit content confirmation");
        assert_eq!(pending.label, "Read locally retained task input");
        assert_eq!(pending.payload["args"]["field"], "request");

        let mut output_app = Desktop::ready_for_test();
        output_app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(output_app.navigate(page, view));
        assert!(output_app.open_linked_trace_content("trace-task-42".into(), "output"));
        assert_eq!(output_app.trace_content_field, "output");
        assert_eq!(
            output_app.pending.as_ref().unwrap().payload["args"]["field"],
            "output"
        );
    }

    #[test]
    fn a_background_read_does_not_make_another_view_look_like_it_is_loading() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Endpoint analytics").unwrap();
        app.navigate(page, view);
        let (_sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "test:requests".into(),
            conflict_scope: app.repo.clone(),
            label: "Requests".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.latest_view_read = Some((app.scope_id, app.view_id.wrapping_sub(1), 1));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"No data loaded"));
        assert!(!labels.contains(&"Loading current state…"));
    }

    #[test]
    fn summary_views_keep_period_selection_with_label_before_control() {
        for target in ["Telemetry report", "Laya", "Models & search"] {
            for loaded in [false, true] {
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.service = Some(true);
                let (page, view) = view_destination(target).unwrap();
                app.navigate(page, view);
                if loaded {
                    app.snapshot_view = target.into();
                    app.snapshot = Some(json!({
                        "success":true,
                        "observability":{"data_available":true,"scope":"process"}
                    }));
                }
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 500.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let tree = output.platform_output.accesskit_update.unwrap();
                let period = tree
                    .nodes
                    .iter()
                    .map(|(_, node)| node)
                    .find(|node| {
                        node.role() == egui::accesskit::Role::ComboBox
                            && node.value() == Some("Since restart")
                    })
                    .unwrap_or_else(|| panic!("{target} lost Metrics period; loaded={loaded}"));
                assert!(!period.is_disabled());
                assert!(!period.labelled_by().is_empty());
                let bounds = period.bounds().unwrap();
                assert!(bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 500.0);
                assert!(tree.nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some("Metrics period")
                }));
                if target == "Models & search" {
                    let label = tree
                        .nodes
                        .iter()
                        .map(|(_, node)| node)
                        .find(|node| node.label().or_else(|| node.value()) == Some("Metrics period"))
                        .unwrap()
                        .bounds()
                        .unwrap();
                    assert!(label.x1 <= bounds.x0, "period label must precede selected value");
                }
                assert!(!tree
                    .nodes
                    .iter()
                    .any(|(_, node)| { node.label().or_else(|| node.value()) == Some("Filter") }));
                assert!(!app.raw_view);
                assert!(app.operations.is_empty());
            }
        }
    }

    #[test]
    fn workspace_tab_exits_technical_results_and_preserves_project_draft() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Project config").unwrap();
        app.navigate(page, view);
        app.project_config_baseline = Some(json!({}));
        app.project_config_exclude_paths = "keep-this-draft".into();
        app.project_config_revision = "a".repeat(64);
        app.snapshot_view = "Project config".into();
        app.snapshot = Some(json!({"success":true}));
        app.raw_view = true;
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 500.0),
        ));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Workspace"))
                    .then(|| node.bounds().unwrap())
            })
            .expect("Workspace selector remains accessible above technical results");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect,
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
        }
        assert!(
            !app.raw_view,
            "Workspace must reopen the form after technical inspection"
        );
        assert_eq!(app.project_config_exclude_paths, "keep-this-draft");
        assert_eq!(app.project_config_revision, "a".repeat(64));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn board_cards_stack_vertically_inside_separate_columns() {
        for (width, height) in [(1200.0, 1000.0), (800.0, 500.0)] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "/repo".into();
            let (page, view) = view_destination("Plan board").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Plan board".into();
            app.snapshot = Some(json!({"success":true,"columns":{
                "planned":[{"title":"First planned card"},{"title":"Second planned card"}],
                "blocked":[{"title":"Blocked card"}]
            }}));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, height),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let bounds = |label| {
                tree.nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(label))
                        .then(|| node.bounds().unwrap())
                    })
                    .expect("Board card is accessible")
            };
            let first = bounds("First planned card");
            let second = bounds("Second planned card");
            let blocked = bounds("Blocked card");
            assert!((first.x0 - second.x0).abs() < 1.0);
            assert!(
                second.y0 >= first.y1,
                "Cards must not overlap or share a row"
            );
            assert!(blocked.x0 > first.x1, "States occupy separate columns");
            assert!(
                second.y1 < f64::from(height) - 24.0,
                "The compact window must leave space for task content: {second:?}, window {width}x{height}"
            );
        }
    }

    #[test]
    fn overview_drilldowns_do_not_escape_pending_confirmation() {
        for root in ["", "/repo"] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = root.into();
            app.busy = Some("Loading Overview".into());
            let payload = request("write", json!({}));
            app.pending = Some(Pending {
                label: "Review write".into(),
                payload: payload.clone(),
            });
            app.snapshot_view = "Overview".into();
            app.snapshot = Some(serde_json::json!({
                "success": true,
                "observability": {"active_request_count": 1}
            }));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let screen_rect = Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1400.0, 1000.0),
            ));
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button
                        && node.label() == Some("Open active requests"))
                    .then(|| node.bounds().unwrap())
                })
                .unwrap_or_else(|| panic!("Overview active requests drilldown should be accessible"));
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect,
                        events: vec![
                            egui::Event::PointerMoved(pos),
                            egui::Event::PointerButton {
                                pos,
                                button: egui::PointerButton::Primary,
                                pressed,
                                modifiers: egui::Modifiers::NONE,
                            },
                        ],
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
            }
            assert_eq!(
                app.current(),
                "Overview",
                "Active requests escaped confirmation"
            );
            assert_eq!(app.repo, root);
            assert_eq!(app.busy.as_deref(), Some("Loading Overview"));
            let pending = app.pending.as_ref().expect("Confirmation must remain open");
            assert_eq!(pending.label, "Review write");
            assert_eq!(pending.payload, payload);
            assert!(
                app.operations.is_empty(),
                "Active requests dispatched an operation"
            );
            assert!(app.background_results.is_empty());
        }
    }

    #[test]
    fn escape_cancels_pending_confirmation_without_dispatch() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.pending = Some(Pending {
            label: "Delete project".into(),
            payload: request("project", serde_json::json!({"confirmed": true})),
        });
        let ctx = egui::Context::default();

        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                events: vec![egui::Event::Key {
                    key: egui::Key::Escape,
                    physical_key: Some(egui::Key::Escape),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );

        assert!(app.pending.is_none());
        assert!(app.busy.is_none());
        assert!(app.operations.is_empty());
        assert_eq!(app.status, "Operation cancelled before dispatch.");
    }

    #[test]
    fn project_export_confirmation_warns_when_exact_project_index_is_partial() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Project and diagnostics archives").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Project and diagnostics archives".into();
        app.snapshot = Some(serde_json::json!({
            "success":true,
            "projects":[{"root":"/repo","status":"running"}]
        }));
        let payload = request(
            "bundle_export",
            serde_json::json!({"file":"/exports/project.zip","root":"/repo","confirmed":true}),
        );
        app.pending = Some(Pending {
            label: "Export project".into(),
            payload: payload.clone(),
        });
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();

        let mut render = || {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = render();
        let output = render();
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(labels.iter().any(|label| label.contains("Indexing is partial")));
        assert!(labels
            .iter()
            .any(|label| label.contains("separate code symbols")));
        let (warning, limited) = app.export_confirmation_notice("/repo");
        assert!(limited);
        assert_eq!(warning.matches('.').count(), 2);
        assert_eq!(app.pending.as_ref().unwrap().payload, payload);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn confirmations_summarize_knowledge_initialization_and_incident_without_changing_payloads() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = settings::Locale::Czech;
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };

        let init_payload = request(
            "operator_run",
            json!({
                "name":"Initialize knowledge",
                "root":"C:\\Projects\\alpha",
                "fields":{
                    "knowledge-mode":"shared",
                    "project-id":"project-42",
                    "operation-id":"",
                    "future-option":"preserve this value"
                }
            }),
        );
        app.pending = Some(Pending {
            label: "Initialize knowledge".into(),
            payload: init_payload.clone(),
        });
        let _ = render(&mut app);
        let output = render(&mut app);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label()).collect();
        let values: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.value()).collect();
        let operation_title = translations::text(app.locale, "Initialize knowledge");
        assert_eq!(operation_title, "Inicializovat znalostní bázi");
        assert!(
            labels.contains(&operation_title) || values.contains(&operation_title),
            "Missing translated operation title in AX label/value; labels={labels:?}, values={values:?}"
        );
        for expected in [
            "Inicializuje znalostní index vybrané složky v tomto režimu.",
            "Složka projektu",
            "C:\\Projects\\alpha",
            "Režim znalostní báze",
            "Sdílený",
            "ID projektu",
            "project-42",
            "future-option: preserve this value",
        ] {
            assert!(
                labels.contains(&expected) || values.contains(&expected),
                "Missing {expected:?} in AX label/value; labels={labels:?}, values={values:?}"
            );
        }
        assert!(!labels.contains(&"name: Initialize knowledge") && !values.contains(&"name: Initialize knowledge"));
        assert!(!labels.iter().chain(values.iter()).any(|label| {
            label.contains("ID operace:") || label.contains("operation-id: \"\"")
        }));
        assert_eq!(app.pending.as_ref().unwrap().payload, init_payload);
        assert!(app.operations.is_empty());

        let incident_payload = request(
            "incident_record_save",
            json!({
                "root":"C:\\Projects\\alpha",
                "incident":{
                    "operation_class":"command",
                    "error_class":"MissingInput",
                    "redacted_message":"Missing sample input 12",
                    "root_cause":"Input was not provided",
                    "verified_fix":"Provide the input file",
                    "resolved":false,
                    "confidence":0.75,
                    "future-field":"preserve incident value"
                },
                "operation_id":"incident-test"
            }),
        );
        app.pending = Some(Pending {
            label: "Save reviewed incident".into(),
            payload: incident_payload.clone(),
        });
        let _ = render(&mut app);
        let output = render(&mut app);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label()).collect();
        let values: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.value()).collect();
        for expected in [
            "Uložit posouzený incident",
            "Zaznamená tento posouzený incident pro vybraný projekt.",
            "Složka projektu",
            "Třída chyby:",
            "MissingInput",
            "Hlášená zpráva:",
            "Missing sample input 12",
            "Stav:",
            "Nevyřešeno",
            "Příčina:",
            "Input was not provided",
            "Ověřená oprava:",
            "Provide the input file",
            "Operace:",
            "Příkaz",
            "Míra jistoty:",
            "0.75",
            "future-field:",
            "preserve incident value",
        ] {
            assert!(
                labels.contains(&expected) || values.contains(&expected),
                "Missing {expected:?} in AX label/value; labels={labels:?}, values={values:?}"
            );
        }
        let label_y = |expected: &str| {
            tree.nodes.iter().find_map(|(_, node)| {
                (node.label() == Some(expected) || node.value() == Some(expected))
                    .then(|| node.bounds().map(|bounds| bounds.y0))
                    .flatten()
            })
        };
        let ordered_labels = [
            "Třída chyby:",
            "Hlášená zpráva:",
            "Stav:",
            "Příčina:",
            "Ověřená oprava:",
            "Operace:",
            "Míra jistoty:",
        ];
        let ordered_y: Vec<_> = ordered_labels
            .iter()
            .map(|label| label_y(label).unwrap_or_else(|| panic!("Missing ordered label {label:?}: {labels:?}")))
            .collect();
        assert!(ordered_y.windows(2).all(|pair| pair[0] < pair[1]), "Incident fields are not in the requested compact order: {ordered_y:?}");
        assert_eq!(app.pending.as_ref().unwrap().payload, incident_payload);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn task_creation_confirmation_summarizes_contract_and_preserves_technical_payload() {
        for (locale, expected) in [
            (
                settings::Locale::English,
                [
                    "Create task",
                    "Project folder",
                    "Goal",
                    "Scope:",
                    "Task",
                    "Risk profile:",
                    "Normal risk",
                    "Criteria and evidence",
                    "Evidence type: Source review",
                    "Evidence type: Test",
                    "Non-goals",
                    "Constraints",
                    "Technical task payload",
                ],
            ),
            (
                settings::Locale::Czech,
                [
                    "Vytvořit úkol",
                    "Složka projektu",
                    "Cíl",
                    "Rozsah:",
                    "Úloha",
                    "Profil rizika:",
                    "Běžné riziko",
                    "Kritéria a důkazy",
                    "Typ důkazu: Kontrola zdrojového kódu",
                    "Typ důkazu: Test",
                    "Mimo rozsah",
                    "Omezení",
                    "Technické údaje úkolu",
                ],
            ),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let payload = request(
                "task_create",
                json!({
                    "root":"C:\\Projects\\alpha",
                    "contract":{
                        "goal":"Ship readable task results",
                        "acceptance_criteria":["Review source","Run checks"],
                        "scope":"task",
                        "risk_profile":"normal",
                        "description":"Keep verified evidence attached",
                        "non_goals":["Change unrelated projects"],
                        "constraints":["Preserve task identity"],
                        "slo_profile":{"verified_execution":{"version":1,"units":{
                            "Review source":{"evidence_type":"source_review"},
                            "Run checks":{"evidence_type":"test"}
                        }}}
                    },
                    "context":{"session_id":"session-42"},
                    "internal_extension":"preserve exact extension",
                    "confirmed":true
                }),
            );
            app.pending = Some(Pending {
                label: "Create task".into(),
                payload: payload.clone(),
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |width, height| egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, height),
                )),
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, frame(1200.0, 900.0), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, frame(1200.0, 900.0), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            let visible: Vec<_> = tree
                .nodes
                .iter()
                .filter(|(_, node)| node.role() != egui::accesskit::Role::TextRun)
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            for expected_text in expected.iter().copied() {
                assert!(
                    visible.contains(&expected_text),
                    "Missing {expected_text:?} for {locale:?}; visible={visible:?}"
                );
            }
            assert!(!visible.contains(&"Task contract summary"));
            assert!(!visible.contains(&"Create a task in this project with the reviewed goal and contract."));
            let confirmation_bounds = tree.nodes.iter().find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Window
                    && node.label() == Some(translations::text(locale, "Confirm operation")))
                .then(|| node.bounds())
                .flatten()
            }).expect("confirmation window bounds");
            let modal_title_count = tree.nodes.iter().filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Label
                    && node.role() != egui::accesskit::Role::TextRun
                    && node.label().or_else(|| node.value()) == Some(expected[0])
                    && node.bounds().is_some_and(|bounds| {
                        bounds.x0 >= confirmation_bounds.x0
                            && bounds.y0 >= confirmation_bounds.y0
                            && bounds.x1 <= confirmation_bounds.x1
                            && bounds.y1 <= confirmation_bounds.y1
                    })
            }).count();
            assert_eq!(modal_title_count, 1, "modal should show one task title: {visible:?}");
            for value in [
                "C:\\Projects\\alpha",
                "Ship readable task results",
                "Review source",
                "Run checks",
                "Change unrelated projects",
                "Preserve task identity",
                "session-42",
            ] {
                assert!(
                    visible.contains(&value),
                    "Missing contract value {value:?}; visible={visible:?}"
                );
            }
            assert!(!visible.iter().any(|label| {
                label.contains("preserve exact extension") || label.contains("internal_extension")
            }));
            assert_eq!(app.pending.as_ref().unwrap().payload, payload);
            assert!(app.operations.is_empty());

            let compact = crate::run_ui_frame(&ctx, frame(800.0, 600.0), |ui| app.render_ui(ui));
            let compact_tree = compact.platform_output.accesskit_update.unwrap();
            for action in [
                translations::text(locale, "Confirm"),
                translations::text(locale, "Cancel"),
            ] {
                let bounds = compact_tree.nodes.iter().find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(action))
                    .then(|| node.bounds().unwrap())
                }).unwrap_or_else(|| panic!("Missing {action} at 800×600"));
                assert!(bounds.y0 >= 0.0 && bounds.y1 <= 600.0,
                    "{action} falls outside 800×600 viewport: {bounds:?}");
            }
        }
    }

    #[test]
    fn escape_closes_open_menu_before_collapsing_task_workspace() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Tasks").unwrap();
        app.shell.expanded_actions = true;
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    focused: true,
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };

        let initial = frame(&mut app, vec![]);
        let data_bounds = initial
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Details")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Details menu button is accessible");
        let data_position = egui::pos2(
            ((data_bounds.x0 + data_bounds.x1) * 0.5) as f32,
            ((data_bounds.y0 + data_bounds.y1) * 0.5) as f32,
        );
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(data_position),
                egui::Event::PointerButton {
                    pos: data_position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        let _ = frame(
            &mut app,
            vec![egui::Event::PointerButton {
                pos: data_position,
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert!(egui::Popup::is_any_open(&ctx), "menu should open from real click frames");

        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::Escape,
                physical_key: Some(egui::Key::Escape),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );

        assert!(!egui::Popup::is_any_open(&ctx), "Escape should close topmost menu");
        assert!(app.shell.expanded_actions, "Escape must not cascade to parent workspace");
        assert!(app.pending.is_none());
    }

    #[test]
    fn ui_async_close_without_tray_is_vetoed_while_operation_is_busy() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (tx, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "mutation:lifecycle:\"restart\"".into(),
            conflict_scope: app.repo.clone(),
            label: "Restart Hub".into(),
            mutating: true,
            lifecycle_restart: true,
            receiver,
        });
        app.sync_busy();
        let ctx = egui::Context::default();
        let mut input = egui::RawInput::default();
        input
            .viewports
            .get_mut(&egui::ViewportId::ROOT)
            .unwrap()
            .events
            .push(egui::ViewportEvent::Close);

        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        assert!(output.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::CancelClose));
        assert_eq!(app.busy.as_deref(), Some("Restart Hub"));
        assert_eq!(app.operations.len(), 1, "close must not claim cancellation");
        assert!(app.drafts.tray_unavailable_close_warning);
        drop(tx);
    }

    #[test]
    fn project_inventory_paging_responds_to_next_and_previous_clicks() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Projects").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Projects".into();
        app.snapshot = Some(json!({
            "success": true,
            "enabled": true,
            "paused": false,
            "projects": (0..101).map(|index| json!({
                "root": format!("/project-{index:03}"),
                "project": format!("Project {index:03}"),
                "status": "ready",
                "phase": "rag"
            })).collect::<Vec<_>>()
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(1400.0, 1600.0),
        ));
        let input = egui::RawInput {
            screen_rect,
            ..Default::default()
        };
        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let next = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Next page"))
                    .then(|| node.bounds().unwrap())
            })
            .expect("Next page button should be accessible");
        let click = |ctx: &egui::Context, app: &mut Desktop, bounds: egui::accesskit::Rect| {
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            let down = egui::RawInput {
                screen_rect,
                events: vec![egui::Event::PointerMoved(pos), pointer(true)],
                ..Default::default()
            };
            let _ = crate::run_ui_frame(ctx, down, |ui| app.render_ui(ui));
            let up = egui::RawInput {
                screen_rect,
                events: vec![egui::Event::PointerMoved(pos), pointer(false)],
                ..Default::default()
            };
            let _ = crate::run_ui_frame(ctx, up, |ui| app.render_ui(ui));
        };

        click(&ctx, &mut app, next);
        assert_eq!(app.project_page, 1, "Next page click advances inventory");

        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let previous = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Previous page"))
                .then(|| node.bounds().unwrap())
            })
            .expect("Previous page button should be accessible");
        click(&ctx, &mut app, previous);
        assert_eq!(
            app.project_page, 0,
            "Previous page click returns to first page"
        );
    }

    #[test]
    fn endpoint_analytics_rankings_show_only_selected_presentation() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Endpoint analytics").unwrap();
        app.page = page;
        app.view = view;
        app.snapshot_view = "Endpoint analytics".into();
        app.snapshot = Some(json!({"items":[
            {"name":"http.read","type":"endpoint","calls":10,"success_rate":99.0,
             "p50_ms":10.0,"p95_ms":20.0,"p99_ms":30.0},
            {"name":"mcp.unknown","type":"mcp","calls":2,"p95_ms":5.0}
        ]}));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.data_mut(|data| {
            data.insert_temp(
                Desktop::endpoint_rankings_id(app.scope_id, &app.endpoint_scope),
                true,
            )
        });
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashSet<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.contains("Latency · highest p95"));
        assert!(labels.contains("Traffic · most calls"));
        assert!(labels.contains("List"));
        assert!(labels.contains("Rankings"));
        assert!(!labels.contains("Records"), "list must be hidden in Rankings mode");
        assert!(!labels.contains("Select to open details"));
        assert!(labels.contains("Matches: 2/2 loaded"));
        assert!(labels.contains("HTTP · http.read"));
        assert!(labels.iter().any(|label| label.contains("success unknown")));
    }

    #[test]
    fn endpoint_analytics_defaults_to_list_and_unused_hides_rankings() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Endpoint analytics").unwrap();
        app.page = page;
        app.view = view;
        app.snapshot_view = "Endpoint analytics".into();
        app.snapshot = Some(json!({"items":[
            {"name":"http.used","type":"endpoint","calls":10,"p95_ms":20.0},
            {"name":"http.unused","type":"endpoint","calls":0,"p95_ms":0.0}
        ]}));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect::<std::collections::HashSet<_>>()
        };

        let list = render(&mut app);
        assert!(list.contains("List"));
        assert!(list.contains("Rankings"));
        assert!(list.contains("Matches: 2/2 loaded"));
        assert!(!list.contains("Records"));
        assert!(!list.contains("Select to open details"));
        assert!(!list.contains("Latency · highest p95"));

        app.filter = "http.used".into();
        app.refilter();
        let searched = render(&mut app);
        assert!(searched.contains("Matches: 1/2 loaded"));
        assert!(searched.contains("http.used"));
        assert!(!searched.contains("http.unused"));
        app.filter.clear();
        app.refilter();

        app.endpoint_scope = "unused".into();
        let unused = render(&mut app);
        assert!(unused.contains("List"));
        assert!(!unused.contains("Rankings"));
        assert!(unused.contains("Matches: 1/2 loaded"));
        assert!(unused.contains("http.unused"));
        assert!(!unused.contains("Latency · highest p95"));
    }

    #[test]
    fn endpoint_focus_restore_uses_exact_type_name_pair_and_rejects_duplicates() {
        let http = json!({"type":"http","name":"shared.lookup"});
        let mcp = json!({"type":"mcp","name":"shared.lookup"});
        let duplicate_http = json!({"type":"http","name":"shared.lookup"});
        assert_ne!(
            record_row_focus_identity("Endpoint analytics", &http),
            record_row_focus_identity("Endpoint analytics", &mcp),
            "same name across HTTP and MCP keeps distinct identity"
        );
        assert_eq!(record_row_focus_identity("Endpoint analytics", &json!({"type":"http"})), None);
        assert_eq!(record_row_focus_identity("Endpoint analytics", &json!({"type":" ","name":"x"})), None);

        let (page, view) = view_destination("Endpoint analytics").unwrap();
        let scope_id = 42;
        let repo = "/repo";
        let ctx = egui::Context::default();
        let identity = record_row_focus_identity("Endpoint analytics", &http).unwrap();
        ctx.data_mut(|data| {
            data.insert_temp(record_focus_restore_key(scope_id, page, view), identity.clone());
            data.insert_temp(record_focus_restore_repo_key(scope_id, page, view), repo.to_owned());
        });
        let mixed_rows = [&http, &mcp];
        assert_eq!(
            pending_record_focus_index(
                &ctx, scope_id, page, view, "Endpoint analytics", &mixed_rows, repo,
            ),
            Some(0)
        );

        ctx.data_mut(|data| {
            data.insert_temp(record_focus_restore_key(scope_id, page, view), identity.clone());
            data.insert_temp(record_focus_restore_repo_key(scope_id, page, view), repo.to_owned());
        });
        assert_eq!(
            pending_record_focus_index(
                &ctx, scope_id, page, view, "Endpoint analytics", &mixed_rows, "/other-repo",
            ),
            None,
            "focus restore remains bound to its original repository scope"
        );

        ctx.data_mut(|data| {
            data.insert_temp(record_focus_restore_key(scope_id, page, view), identity);
            data.insert_temp(record_focus_restore_repo_key(scope_id, page, view), repo.to_owned());
        });
        let duplicate_rows = [&http, &duplicate_http];
        assert_eq!(
            pending_record_focus_index(
                &ctx, scope_id, page, view, "Endpoint analytics", &duplicate_rows, repo,
            ),
            None,
            "duplicate exact type/name pair cannot select an ambiguous row"
        );
    }

    #[test]
    fn endpoint_analytics_clear_search_refilters_and_restores_text_focus() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        app.installation_error = None;
        let (page, view) = view_destination("Endpoint analytics").unwrap();
        app.page = page;
        app.view = view;
        app.snapshot_view = "Endpoint analytics".into();
        app.endpoint_scope = "slow".into();
        app.endpoint_type = "mcp".into();
        app.endpoint_sort = "p95_ms".into();
        app.filter = "mcp.slow".into();
        app.snapshot = Some(json!({"items":[
            {"name":"mcp.slow","type":"mcp","calls":10,"issues":["slow"],"p95_ms":900.0},
            {"name":"mcp.fast","type":"mcp","calls":2,"issues":[],"p95_ms":20.0},
            {"name":"http.slow","type":"endpoint","calls":3,"issues":["slow"],"p95_ms":800.0}
        ]}));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut frame_time = 0.0;
        let mut frame = |app: &mut Desktop, events| {
            frame_time += 1.0 / 60.0;
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    time: Some(frame_time),
                    focused: true,
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let visible = frame(&mut app, vec![]);
        let bounds = visible.platform_output.accesskit_update.unwrap().nodes.into_iter()
            .find(|(_, node)| node.role() == egui::Role::Button
                && node.label() == Some(translations::text(app.locale, "Clear search")))
            .and_then(|(_, node)| node.bounds())
            .expect("nonempty endpoint search should expose Clear search");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        let pointer = |pressed| egui::Event::PointerButton {
            pos: position,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: egui::Modifiers::NONE,
        };
        assert_eq!(app.filter, "mcp.slow", "fixture filter before click");
        let hover = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
        let hover_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
        let press = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
        let press_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
        let release = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
        let release_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
        let widget_probe = ctx.data(|data| data.get_temp::<PointerWidgetProbe>(
            egui::Id::unique(("endpoint_clear_widget_probe", app.scope_id)),
        ));

        assert!(app.filter.is_empty(),
            "Clear search click did not apply: filter={:?}, view={}, enabled={}, bounds={bounds:?}, position={position:?}, widget_probe={widget_probe:?}, pointer=(hover:{hover_pointer:?}, press:{press_pointer:?}, release:{release_pointer:?}), hover_nodes={}, press_nodes={}, release_nodes={}, focus={:?}",
            app.filter, app.current(), app.can_navigate(),
            hover.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            press.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            release.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            ctx.memory(|memory| memory.focused()),
        );
        let probe = widget_probe.expect("Clear search widget probe should be recorded");
        assert_eq!(probe.pointer_layer, Some(probe.widget_layer),
            "Clear search pointer should hit its own layer: {probe:?}");
        assert!(probe.hovered && probe.contains_pointer && probe.clicked,
            "Clear search response should receive actual pointer click: {probe:?}");
        assert_eq!(app.endpoint_scope, "slow");
        assert_eq!(app.endpoint_type, "mcp");
        assert_eq!(app.endpoint_sort, "p95_ms");
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            Some(egui::Id::unique(("endpoint_text_filter", app.scope_id))),
        );
        let cleared = frame(&mut app, vec![]);
        assert!(!cleared.platform_output.accesskit_update.unwrap().nodes.iter().any(|(_, node)| {
            node.role() == egui::Role::Button
                && node.label() == Some(translations::text(app.locale, "Clear search"))
        }));
    }

    #[test]
    fn stop_and_restart_require_explicit_lifecycle_confirmation() {
        for action in ["stop", "restart"] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.lifecycle(&egui::Context::default(), action);

            let pending = app.pending.expect("lifecycle action needs confirmation");
            assert!(pending.label.to_lowercase().contains(action));
            assert!(pending.label.contains("may interrupt active work"));
            assert_eq!(pending.payload["op"], "lifecycle");
            assert_eq!(pending.payload["args"]["action"], action);
            assert_eq!(pending.payload["args"]["confirmed"], true);
            assert!(app.busy.is_none(), "dispatch waits for user confirmation");
        }
    }

    #[test]
    fn task_contract_inputs_expose_accesskit_names() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Tasks").unwrap();
        app.navigate(page, view);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        app.shell.expanded_actions = true;
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique(("task_contract_composer", app.scope_id, &app.entity)),
                true,
            )
        });

        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashMap<_, _> = update
            .nodes
            .iter()
            .filter_map(|(id, node)| node.value().map(|value| (*id, value.to_owned())))
            .collect();
        let input_names: Vec<_> = update
            .nodes
            .iter()
            .filter(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::TextInput | egui::accesskit::Role::MultilineTextInput
                )
            })
            .flat_map(|(_, node)| node.labelled_by().iter())
            .filter_map(|id| labels.get(id))
            .map(String::as_str)
            .collect();

        assert!(
            input_names.contains(&"Goal"),
            "input names: {input_names:?}"
        );
        assert!(
            input_names.contains(&"Acceptance criteria"),
            "input names: {input_names:?}"
        );
        assert!(
            input_names.contains(&"SLO profile (optional JSON object)"),
            "input names: {input_names:?}"
        );
    }

    #[test]
    fn project_config_inputs_expose_accesskit_names() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Project config").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Project config".into();
        app.snapshot = Some(serde_json::json!({"success":true,"sources":[]}));
        app.project_config_baseline = Some(serde_json::json!({
            "exclude_paths": [], "force_include_paths": [], "model_profile": "balanced"
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashMap<_, _> = update
            .nodes
            .iter()
            .filter_map(|(id, node)| node.value().map(|value| (*id, value.to_owned())))
            .collect();
        let input_names: Vec<_> = update
            .nodes
            .iter()
            .filter(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::TextInput | egui::accesskit::Role::MultilineTextInput
                )
            })
            .flat_map(|(_, node)| node.labelled_by().iter())
            .filter_map(|id| labels.get(id))
            .map(String::as_str)
            .collect();

        assert!(input_names.contains(&"Excluded paths"));
        assert!(input_names.contains(&"Always include"));
    }

    #[test]
    fn instruction_review_copy_controls_identify_their_content_at_each_width() {
        for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "/repo".into();
            let (page, view) = view_destination("Instruction compression").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Instruction review".into();
            app.snapshot = Some(
                json!({"success":true,"source":"Notes.md","status":"reviewed", "original_bytes":15,"candidate_bytes":11,"manifest_sha256":"fixture-digest","original":"Original sample","candidate":"New sample"}),
            );
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique(("workspace_panel", app.scope_id, app.current())),
                    false,
                )
            });
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter(|(_, node)| node.role() == egui::accesskit::Role::Button)
                .filter_map(|(_, node)| node.label())
                .collect();
            for expected in ["Copy original text", "Copy candidate text"] {
                assert_eq!(
                    labels.iter().filter(|label| **label == expected).count(),
                    1,
                    "Expected one {expected} at {size:?}, buttons: {labels:?}"
                );
            }
            assert!(!labels.contains(&"Copy text"));
            let bounds = |expected: &str| {
                update
                    .nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(expected))
                        .then(|| node.bounds().unwrap())
                    })
                    .unwrap()
            };
            let original = bounds("Copy original text");
            let candidate = bounds("Copy candidate text");
            assert!(original.x0 >= 0.0 && original.x1 <= size.x as f64);
            assert!(candidate.x0 >= 0.0 && candidate.x1 <= size.x as f64);
            if size.x == 800.0 {
                assert!(
                    (candidate.x0 - original.x0).abs() < 5.0 && candidate.y0 > original.y1,
                    "Narrow comparison must stack the reviewed texts: {original:?} {candidate:?}"
                );
            } else {
                assert!(
                    candidate.x0 > original.x1 && (candidate.y0 - original.y0).abs() < 5.0,
                    "Wide comparison should put texts side by side: {original:?} {candidate:?}"
                );
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn request_history_without_ids_uses_action_and_keeps_model_on_both_layouts() {
        for width in [640.0, 1200.0] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = settings::Locale::Czech;
            let (page, view) = view_destination("Requests").unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(json!({"success":true,"timeline":[{
                "action":"local_ai_status","status_code":200,"success":false,"model":"model-z"
            }]}));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 1200.0))),
                ..Default::default()
            }, |ui| app.render_ui(ui));
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes.iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.iter().any(|label| label.contains("model-z")));
            assert!(labels.iter().any(|label| label.starts_with("Selhalo")));
            assert!(nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("Stav Hubu")
            }));
            assert!(!labels.contains(&"Unavailable"));
        }
    }

    #[test]
    fn medium_request_history_uses_aligned_single_line_rows_with_exact_trace_targets() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = settings::Locale::Czech;
        let (page, view) = view_destination("Requests").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Requests".into();
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        app.snapshot = Some(json!({
            "success": true,
            "timeline": [
                {"request_id":"request-a","action":"local_ai_status","success":true,"status_code":200,"created_at":now - 3600,"duration_ms":31},
                {"request_id":"request-b","action":"local_ai_status","success":false,"status_code":422,"created_at":now - 7200,"duration_ms":82},
                {"request_id":"request-c","action":"local_ai_status","success":true,"status_code":200,"created_at":now - 10800,"duration_ms":47}
            ]
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let size = egui::vec2(640.0, 600.0);
        let output = crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
            ..Default::default()
        }, |ui| app.render_ui(ui));
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let action_positions: Vec<_> = ["request-a", "request-b", "request-c"]
            .into_iter()
            .map(|request_id| {
                let label = request_detail_accessible_label(
                    app.locale,
                    "Stav Hubu",
                    request_id,
                );
                nodes.iter()
                    .find(|(_, node)| node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(label.as_str()))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing exact request detail target {request_id}"))
            })
            .collect();
        let trace_positions: Vec<_> = ["request-a", "request-b", "request-c"]
            .into_iter()
            .map(|request_id| {
                let label = request_trace_accessible_label(app.locale, request_id);
                nodes.iter()
                    .find(|(_, node)| node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(label.as_str()))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing exact trace target {request_id}"))
            })
            .collect();
        let mut outcome_positions: Vec<_> = nodes
            .iter()
            .filter(|(_, node)| node.role() == egui::accesskit::Role::Label)
            .filter(|(_, node)| matches!(node.label().or_else(|| node.value()), Some("Dokončeno · 200" | "Selhalo · 422")))
            .filter_map(|(_, node)| node.bounds())
            .collect();
        outcome_positions.sort_by(|left, right| left.y0.total_cmp(&right.y0));
        assert_eq!(outcome_positions.len(), 3, "Expected the three localized HTTP outcome cells");
        let expected_ages: Vec<_> = [3600, 7200, 10800]
            .into_iter()
            .map(|age| {
                records::localized_relative_time(
                    app.locale,
                    "created_at",
                    &json!(now - age),
                    Some(now as f64),
                )
                .unwrap()
            })
            .collect();
        let age_positions: Vec<_> = expected_ages
            .iter()
            .map(|label| {
                nodes.iter()
                    .find(|(_, node)| node.role() == egui::accesskit::Role::Label
                        && node.label().or_else(|| node.value()) == Some(label.as_str()))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing age cell {label}"))
            })
            .collect();
        for (action, trace) in action_positions.iter().zip(&trace_positions) {
            assert!((action.y0 - trace.y0).abs() < 2.0, "Action and Trace must share one row: {action:?} {trace:?}");
            assert!(trace.x0 > action.x1, "Trace action must remain a distinct trailing control: {action:?} {trace:?}");
            assert!(trace.y1 <= 580.0, "All three rows should remain in the viewport: {trace:?}");
        }
        for rows in action_positions.windows(2) {
            assert!((rows[1].x0 - rows[0].x0).abs() < 2.0, "Action column drifted horizontally: {rows:?}");
            assert!((rows[1].x1 - rows[0].x1).abs() < 2.0, "Action column width drifted: {rows:?}");
        }
        for rows in trace_positions.windows(2) {
            assert!((rows[1].x0 - rows[0].x0).abs() < 2.0, "Trace column drifted horizontally: {rows:?}");
            assert!((rows[1].x1 - rows[0].x1).abs() < 2.0, "Trace column width drifted: {rows:?}");
        }
        for (outcome, age) in outcome_positions.iter().zip(&age_positions) {
            assert!((outcome.x0 - outcome_positions[0].x0).abs() < 2.0, "Outcome column left edge drifted: {outcome:?}");
            assert!(outcome.x1 < age.x0, "Status text overlaps the age column: {outcome:?} {age:?}");
        }
        assert!((outcome_positions[0].x1 - outcome_positions[2].x1).abs() < 2.0,
            "Identical completed badges should have matching text bounds: {:?} {:?}",
            outcome_positions[0], outcome_positions[2]);
        for rows in action_positions.windows(2) {
            assert!(rows[1].y0 - rows[0].y0 <= 38.0, "Mid-width history rows should be one line: {rows:?}");
        }
    }

    #[test]
    fn wide_request_history_shows_only_safe_recorded_project_names() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Requests").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Requests".into();
        app.snapshot = Some(json!({
            "success": true,
            "timeline": [
                {"request_id":"project-a","action":"local_ai_status","success":true,"status_code":200,"created_at":1,"duration_ms":31,"project":"/private/root/Alpha"},
                {"request_id":"project-b","action":"local_ai_status","success":true,"status_code":200,"created_at":2,"duration_ms":32,"root":"C:\\Private\\Beta"},
                {"request_id":"project-c","action":"local_ai_status","success":true,"status_code":200,"created_at":3,"duration_ms":33}
            ]
        }));

        for (width, expect_project) in [(800.0, false), (1200.0, true)] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 900.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            let project_header = records::localized_column_label(app.locale, "project");
            if expect_project {
                assert!(labels.contains(&project_header.as_str()), "missing project column at {width}px: {labels:?}");
                for project in ["Alpha", "Beta", "—"] {
                    assert!(labels.contains(&project), "missing safe project value {project}: {labels:?}");
                }
                assert!(!labels.iter().any(|label| label.contains("/private/root") || label.contains("C:\\Private")),
                    "full project roots leaked into table: {labels:?}");
                for request_id in ["project-a", "project-b", "project-c"] {
                    let trace = request_trace_accessible_label(app.locale, request_id);
                    assert!(nodes.iter().any(|(_, node)| node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(trace.as_str())), "missing trace action for {request_id}");
                }
            } else {
                assert!(!labels.contains(&project_header.as_str()), "compact history should remain unchanged");
            }
        }
    }

    #[test]
    fn request_time_uses_localized_relative_units() {
        let show = |offset: i64| records::localized_relative_time(
            settings::Locale::Czech, "created_at", &json!(1_000_000 + offset), Some(1_000_000.0)
        );
        assert_eq!(show(0).as_deref(), Some("Právě teď"));
        assert_eq!(show(-3600).as_deref(), Some("Před 1 h"));
        assert_eq!(show(-86400).as_deref(), Some("Před 1 dnem"));
        assert_eq!(show(-172800).as_deref(), Some("Před 2 dny"));
        assert_eq!(show(432000).as_deref(), Some("Za 5 dní"));
    }

    #[test]
    fn medium_request_duration_shortens_long_visible_values_and_keeps_exact_milliseconds() {
        assert_eq!(
            request_duration_labels(&json!(16281.8)),
            ("16.28 s".into(), "16281.8 ms".into()),
        );
        assert_eq!(
            request_duration_labels(&json!(83)),
            ("83 ms".into(), "83 ms".into()),
        );
        assert_eq!(
            request_duration_labels(&Value::Null),
            ("—".into(), "—".into()),
        );
    }

    #[test]
    fn request_table_shows_localized_operation_failure_before_http_details() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        for (locale, action_title, outcome) in [
            (settings::Locale::English, "Hub status", "Failed"),
            (settings::Locale::Czech, "Stav Hubu", "Selhalo"),
        ] {
          for width in [390.0, 800.0, 1200.0] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = view_destination("Requests").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(json!({
                "timeline": [{
                    "request_id": "request-1",
                    "action": "local_ai_status",
                    "success": false,
                    "status_code": 422,
                    "created_at": now - 86_400 * 3,
                    "duration_ms": 83,
                    "agent": "agent-7",
                    "model": "model-z",
                    "root": "/repo/hidden-project"
                }]
            }));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 760.0),
                )),
                ..Default::default()
            };
            let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
            let update = output.platform_output.accesskit_update.unwrap();
            let text: Vec<_> = update
                .nodes
                .iter()
                .flat_map(|(_, node)| [node.label(), node.value()])
                .flatten()
                .collect();
            let expected_detail = request_detail_accessible_label(locale, action_title, "request-1");
            let expected_trace = request_trace_accessible_label(locale, "request-1");
            let expected_outcome = format!("{} · 422", translations::text(locale, outcome));
            let expected_time = records::localized_relative_time(
                locale, "created_at", &json!(now - 86_400 * 3), Some(now as f64),
            ).unwrap();
            let count = if locale == settings::Locale::Czech { "Načteno 1" } else { "1 loaded" };
            let loaded_summary = format!("{count} · {}", translations::text(locale, "Across all projects"));
            assert!(text.contains(&translations::text(locale, "Request history")));
            assert!(text.contains(&expected_detail.as_str()));
            assert!(text.contains(&expected_trace.as_str()));
            assert!(text.contains(&expected_outcome.as_str()));
            assert!(text.contains(&expected_time.as_str()));
            assert!(text.contains(&"83 ms"));
            assert!(text.iter().any(|label| label.contains("agent-7")));
            assert!(text.contains(&loaded_summary.as_str()));
            assert!(!text.contains(&"Records"));
            assert!(!text.contains(&translations::text(locale, "Select to open details")));
            if width == 390.0 {
                assert!(text.iter().any(|label| label.contains("model-z")));
            } else {
                assert!(!text.iter().any(|label| label.contains("model-z")));
            }
            assert!(!text.contains(&"/repo/hidden-project"));
          }
        }
    }

    #[test]
    fn request_detail_keeps_failure_readable_and_labels_exact_trace_actions() {
        let request_id = "request-exact-422";
        let trace_id = "trace-exact-422";
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Requests").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Requests".into();
        app.snapshot = Some(json!({
            "timeline": [{
                "request_id": request_id,
                "trace_id": trace_id,
                "action": "local_ai_status",
                "success": false,
                "status_code": 422,
                "duration_ms": 638,
                "error_type": "model_output_truncated"
            }]
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(1000.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let list = frame(&mut app, vec![]);
        let detail_label = request_detail_accessible_label(
            app.locale, &app.request_action_title("local_ai_status"), request_id,
        );
        let bounds = list.platform_output.accesskit_update.unwrap().nodes.into_iter()
            .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(detail_label.as_str()))
            .and_then(|(_, node)| node.bounds())
            .expect("exact request detail action should expose bounds");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        let pointer = |pressed| egui::Event::PointerButton {
            pos: position,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: egui::Modifiers::NONE,
        };
        let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
        let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
        assert_eq!(app.record_detail.as_ref().and_then(|record| record["request_id"].as_str()), Some(request_id));

        let detail = frame(&mut app, vec![]);
        let nodes = detail.platform_output.accesskit_update.unwrap().nodes;
        let labels: Vec<_> = nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
        assert!(labels.contains(&request_id));
        assert!(labels.contains(&"HTTP 422"));
        assert!(labels.contains(&translations::text(app.locale, "Failed")));
        assert!(nodes.iter().any(|(_, node)| node.role() == egui::Role::Button
            && node.label() == Some(translations::text(app.locale, "Open trace {}").replace("{}", trace_id).as_str())));
        assert!(nodes.iter().any(|(_, node)| node.role() == egui::Role::Button
            && node.label() == Some(request_trace_accessible_label(app.locale, request_id).as_str())));
    }

    #[test]
    fn request_filters_apply_to_loaded_timeline_rows_before_render() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Requests").unwrap();
        app.navigate(page, view);
        app.repo = "/repo/alpha".into();
        app.snapshot_view = "Requests".into();
        app.request_status = "failed".into();
        app.request_action = "read".into();
        app.request_period = "3600".into();
        app.snapshot = Some(json!({
            "timeline": [
                {"request_id":"failed-read-recent","root":"/repo/alpha","agent":"codex","action":"read","success":false,"status_code":503,"created_at":now - 10,"duration_ms":171},
                {"request_id":"success-read-recent","action":"read","success":true,"status_code":200,"created_at":now - 10,"duration_ms":172},
                {"request_id":"failed-write-recent","action":"write","success":false,"status_code":503,"created_at":now - 10,"duration_ms":173},
                {"request_id":"failed-read-old","action":"read","success":false,"status_code":503,"created_at":now - 3_601,"duration_ms":174}
            ]
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(640.0, 720.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let visible: Vec<_> = update
            .nodes
            .iter()
            .flat_map(|(_, node)| [node.label(), node.value()])
            .flatten()
            .collect();

        assert!(visible.iter().any(|label| {
            label.contains(translations::text(app.locale, "Across all projects"))
        }), "Request history scope remains global with a project selected: {visible:?}");
        assert!(visible.iter().any(|label| label.contains("171 ms")));
        assert!(visible.iter().any(|label| label.contains("/repo/alpha")));
        assert!(visible.iter().any(|label| label.contains("codex")));
        assert!(!visible.contains(&"172"));
        assert!(!visible.contains(&"173"));
        assert!(!visible.contains(&"174"));
        let reset_label = translations::text(app.locale, "Reset filters");
        let reset_controls = update
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().or_else(|| node.value()) == Some(reset_label)
            })
            .collect::<Vec<_>>();
        assert_eq!(reset_controls.len(), 1, "one narrow request reset control");
        let reset_bounds = reset_controls[0].1.bounds().expect("visible narrow reset");
        let loaded_summary = translations::text(app.locale, "Showing {shown} of {loaded}")
            .replace("{shown}", "1")
            .replace("{loaded}", "4");
        let loaded_summary = format!(
            "{loaded_summary} · {}",
            translations::text(app.locale, "Across all projects")
        );
        let summary_bounds = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.label().or_else(|| node.value()) == Some(loaded_summary.as_str())
            })
            .and_then(|(_, node)| node.bounds())
            .expect("loaded request summary bounds");
        assert!(
            (((reset_bounds.y0 + reset_bounds.y1) / 2.0)
                - ((summary_bounds.y0 + summary_bounds.y1) / 2.0))
                .abs()
                <= 2.0
                && reset_bounds.x0 >= summary_bounds.x1,
            "narrow reset shares loaded-count row: {summary_bounds:?} {reset_bounds:?}"
        );
    }

    #[test]
    fn request_text_search_matches_id_route_model_project_agent_and_error_fields() {
        let row = json!({
            "request_id":"req-123",
            "route":"/api/infer",
            "model":"local-inference",
            "root":"C:/projects/alpha",
            "agent":"codex-worker",
            "error":"backend unavailable"
        });
        for (locale, search_label) in [
            (crate::settings::Locale::English, "Search requests"),
            (crate::settings::Locale::Czech, "Hledat požadavky"),
        ] {
            for query in ["req-123", "/api/infer", "local-inference", "alpha", "codex-worker", "backend unavailable"] {
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                let (page, view) = view_destination("Requests").unwrap();
                assert!(app.navigate(page, view));
                app.filter = query.into();
                app.snapshot_view = "Requests".into();
                app.snapshot = Some(json!({"timeline":[row]}));

                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(900.0, 760.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let visible: Vec<_> = output
                    .platform_output
                    .accesskit_update
                    .unwrap()
                    .nodes
                    .into_iter()
                    .flat_map(|(_, node)| {
                        [
                            node.label().map(str::to_owned),
                            node.value().map(str::to_owned),
                        ]
                    })
                    .flatten()
                    .collect();
                assert!(
                    visible.iter().any(|label| label == "req-123"),
                    "query {query:?} should match the request row"
                );
                assert!(visible.iter().any(|label| label == search_label));
            }
        }
    }

    #[test]
    fn trace_index_table_localizes_states_and_preserves_full_identifier_access() {
        let trace_id = "trace-0123456789abcdef0123456789abcdef";
        let request_id = "request-0123456789abcdef0123456789abcdef";
        for (locale, failed, unknown, duration) in [
            (
                settings::Locale::English,
                "Failed",
                "Unknown state · future_state",
                "Duration (ms)",
            ),
            (
                settings::Locale::Czech,
                "Selhalo",
                "Neznámý stav · future_state",
                "Doba trvání (ms)",
            ),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.installation_open = false;
            app.installation_error = None;
            app.locale = locale;
            let (page, view) = view_destination("Trace index").unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = "Trace index".into();
            app.snapshot = Some(json!({
                "success":true,
                "total":10,
                "items":[
                    {"trace_id":trace_id,"request_id":request_id,"action":"/api/command","agent":"desktop-smoke","kind":"request","status":"failed","duration_ms":66,"updated_at":20},
                    {"trace_id":"trace-other-id","request_id":"request-other-id","action":"/api/reason","agent":"fixture","kind":"request","status":"future_state","duration_ms":90,"updated_at":19},
                    {"trace_id":"trace-done","action":"/api/done","status":"done"},
                    {"trace_id":"trace-error","action":"/api/error","status":"error"},
                    {"trace_id":"trace-cancelled","action":"/api/cancelled","status":"cancelled"},
                    {"trace_id":"trace-canceled","action":"/api/canceled","status":"canceled"},
                    {"trace_id":"trace-expired","action":"/api/expired","status":"expired"},
                    {"trace_id":"trace-outcome-unknown","action":"/api/unknown","status":"outcome_unknown"},
                    {"trace_id":"trace-completed","action":"/api/completed","status":"completed"},
                    {"trace_id":"trace-interrupted","action":"/api/interrupted","status":"interrupted"}
                ]
            }));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1400.0, 900.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&failed));
            assert!(labels.contains(&unknown));
            for (raw, expected) in [
                ("done", "Done"),
                ("error", "Failed"),
                ("cancelled", "Cancelled"),
                ("canceled", "Cancelled"),
                ("expired", "Expired"),
                ("outcome_unknown", "Outcome unknown"),
                ("completed", "Completed"),
                ("interrupted", "Interrupted"),
            ] {
                let expected = translations::text(locale, expected);
                assert!(labels.contains(&expected), "missing {raw} state {expected:?}");
            }
            assert!(labels.contains(&duration));
            assert!(labels.contains(&trace_id));
            assert!(labels.contains(&request_id));
            if locale == settings::Locale::English {
                assert!(!labels.contains(&"Succeeded"));
            }
        }

        assert_eq!(compact_duration_header(settings::Locale::English), "Time");
        assert_eq!(compact_duration_header(settings::Locale::Czech), "Doba");
        assert_eq!(compact_trace_duration_header(settings::Locale::English), "Time (ms)");
        assert_eq!(compact_trace_duration_header(settings::Locale::Czech), "Doba (ms)");
        assert_eq!(compact_trace_identifier(trace_id, 90.0), "trac…cdef");
        assert_eq!(compact_trace_identifier(trace_id, 130.0), "trace-…abcdef");
        let abbreviated = "trace-0123…cdef";
        assert_eq!(compact_trace_identifier(abbreviated, 90.0), "trac…cdef");
    }

    #[test]
    fn narrow_request_failure_keeps_action_and_outcome_on_one_line() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let request_id = "request-failed-503";
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        let (page, view) = view_destination("Requests").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Requests".into();
        app.snapshot = Some(json!({
            "timeline": [{
                "request_id": request_id,
                "action": "local_ai_repo",
                "success": false,
                "status_code": 503,
                "created_at": now - 36,
                "duration_ms": 920,
                "agent": "codex",
                "model": "model-z",
                "root": "C:\\preview\\atlas\\nested\\project"
            }]
        }));
        app.filter = "preview".into();

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let size = egui::vec2(390.0, 760.0);
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let nodes = &output.platform_output.accesskit_update.as_ref().unwrap().nodes;
        let action_name = request_detail_accessible_label(app.locale, "Repository tools", request_id);
        let bounds = |label: &str| {
            nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing narrow Requests label {label:?}"))
        };
        let action = bounds(&action_name);
        let outcome = bounds("Failed · 503");
        let trace_name = request_trace_accessible_label(app.locale, request_id);
        let trace = bounds(&trace_name);
        let time = nodes.iter().find_map(|(_, node)| {
            let label = node.label().or_else(|| node.value())?;
            label.ends_with(" sec ago").then(|| node.bounds()).flatten()
        }).expect("relative age in seconds");
        let duration = bounds("920 ms");
        let agent = bounds("codex");
        assert!(
            ((action.y0 + action.y1) - (outcome.y0 + outcome.y1)).abs() <= 2.0,
            "action and full outcome should share the leading row: {action:?} {outcome:?}"
        );
        assert!(
            outcome.y1 - outcome.y0 <= 28.0,
            "outcome badge should remain one line: {outcome:?}"
        );
        assert!(trace.x0 >= 0.0 && trace.x1 <= f64::from(size.x));
        let metadata_center = (time.y0 + time.y1) / 2.0;
        for (name, bounds) in [("duration", duration), ("agent", agent), ("Trace", trace)] {
            assert!(
                ((bounds.y0 + bounds.y1) / 2.0 - metadata_center).abs() <= 2.0,
                "{name} should stay with time on metadata row: {time:?} {bounds:?}"
            );
        }
        assert!(nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()).is_some_and(|label| label.contains("model-z"))
        }), "model remains available in compact metadata");
        let root = bounds("C:\\preview\\atlas\\nested\\project");
        assert!(root.x0 >= 0.0 && root.x1 <= f64::from(size.x));
        let text = nodes
            .iter()
            .flat_map(|(_, node)| [node.label(), node.value()])
            .flatten()
            .collect::<Vec<_>>();
        let visible_id_labels = text
            .iter()
            .filter(|label| label.contains(request_id))
            .collect::<Vec<_>>();
        assert!(visible_id_labels.iter().all(|label| {
            **label == trace_name.as_str() || **label == action_name.as_str()
        }), "request ID stays in tooltip, details and accessibility names only");
        assert!(action.x0 >= 0.0 && action.x1 <= outcome.x0);
    }

    #[test]
    fn request_trace_action_is_visible_and_targets_the_exact_search_on_wide_and_narrow_rows() {
        let request_id = "0123456789ab00000000000000000002";
        for width in [390.0, 800.0, 1200.0] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.installation_open = false;
            app.installation_error = None;
            let (page, view) = view_destination("Requests").unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(json!({
                "success":true,
                "enabled":true,
                "timeline":[{"request_id":request_id,"agent":"agent-compact","action":"local_ai_repo","status_code":200}]
            }));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut frame_time = 0.0;
            let mut frame = |app: &mut Desktop, events| {
                frame_time += 1.0 / 60.0;
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        time: Some(frame_time),
                        focused: true,
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 1000.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app, vec![]);
            let visible = frame(&mut app, vec![]);
            assert_eq!(app.current(), "Requests", "trace test must render Request history panel");
            assert!(visible.platform_output.accesskit_update.as_ref().unwrap().nodes.iter()
                .any(|(_, node)| node.label().or_else(|| node.value())
                    == Some(translations::text(app.locale, "Request history"))),
                "trace test must expose Request history panel before pointer input");
            assert!(app.can_navigate(), "trace test requires enabled navigation before click");
            let expected_trace_label = request_trace_accessible_label(app.locale, request_id);
            let access_nodes = visible
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes;
            if width == 800.0 {
                let expected_agent_label = format!(
                    "{}: agent-compact",
                    records::localized_column_label(app.locale, "agent")
                );
                assert!(access_nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(expected_agent_label.as_str())
                }), "compact request row should expose Agent through AccessKit");
                assert!(access_nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(request_id)
                }), "compact request row should expose the full Request ID through AccessKit");
            }
            let trace_action = access_nodes
                .into_iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node.label() == Some(expected_trace_label.as_str())
                })
                .unwrap_or_else(|| panic!("{width}px request row should expose its trace action"));
            let bounds = trace_action.1.bounds().expect("trace action should have bounds");
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                "{width}px trace action should stay in the window: {bounds:?}"
            );
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) * 0.5) as f32,
                ((bounds.y0 + bounds.y1) * 0.5) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            let hover = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
            let hover_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
            let press = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
            let press_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
            let release = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
            let release_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
            let widget_probe = ctx.data(|data| data.get_temp::<PointerWidgetProbe>(
                egui::Id::unique(("request_trace_row_widget_probe", app.scope_id, request_id)),
            ));
            assert_eq!(app.current(), "Trace index",
                "trace click failed at width={width}: current={}, can_navigate={}, installation_open={}, pending={}, bounds={bounds:?}, position={position:?}, widget_probe={widget_probe:?}, pointer=(hover:{hover_pointer:?}, press:{press_pointer:?}, release:{release_pointer:?}), hover_nodes={}, press_nodes={}, release_nodes={}, trace_request_id={:?}",
                app.current(), app.can_navigate(), app.installation_open, app.pending.is_some(),
                hover.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
                press.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
                release.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
                app.trace_request_id,
            );
            assert_eq!(app.trace_request_id, request_id);
            let probe = widget_probe.expect("Request trace row widget probe should be recorded");
            assert_eq!(probe.pointer_layer, Some(probe.widget_layer),
                "{width}px trace pointer should hit its own layer: {probe:?}");
            assert!(probe.hovered && probe.contains_pointer && probe.clicked && probe.enabled,
                "{width}px Trace response should receive actual click: {probe:?}");
            let _ = frame(&mut app, vec![egui::Event::Key {
                key: egui::Key::ArrowLeft,
                physical_key: Some(egui::Key::ArrowLeft),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::ALT,
            }]);
            let returned = frame(&mut app, vec![]);
            assert_eq!(app.current(), "Requests");
            let focus_id = ctx.data(|data| data.get_temp::<egui::Id>(egui::Id::unique((
                "record_focus_restore_last", app.scope_id, app.page, app.view,
            ))));
            let focus_probe = ctx.data(|data| data.get_temp::<PointerWidgetProbe>(
                egui::Id::unique(("record_focus_widget_probe", app.scope_id, app.page, app.view, request_id)),
            ));
            let index_probe = ctx.data(|data| data.get_temp::<RecordFocusIndexProbe>(
                egui::Id::unique(("record_focus_index_probe", app.scope_id, app.page, app.view)),
            ));
            let gate_probe = ctx.data(|data| data.get_temp::<RecordFocusRenderGateProbe>(
                egui::Id::unique(("record_focus_render_gate_probe", app.scope_id, app.page, app.view)),
            ));
            let route_name = crate::PAGES.get(app.page)
                .and_then(|page| page.1.get(app.view)).copied().unwrap_or("<invalid route>");
            let returned_request_ids = app.snapshot.as_ref()
                .and_then(|snapshot| records::records(&app.current(), snapshot))
                .map(|table| table.values.iter()
                    .filter_map(|record| records::recovery_request_id(record).map(str::to_owned))
                    .collect::<Vec<_>>());
            let accessible_request_buttons = returned.platform_output.accesskit_update.as_ref()
                .map(|update| update.nodes.iter()
                    .filter(|(_, node)| node.role() == egui::Role::Button
                        && node.label().is_some_and(|label| label.contains(request_id)))
                    .count()).unwrap_or_default();
            assert!(focus_id.is_some(),
                "{width}px return should focus exact request row: route=({},{},{route_name}), expected_source=Requests, scope={}, target={:?}, target_repo={:?}, repo={}, snapshot_view={}, pending_read={}, response_error_present={}, returned_request_ids={returned_request_ids:?}, accessible_request_buttons={accessible_request_buttons}, gate_probe={gate_probe:?}, focus={:?}, index_probe={index_probe:?}, widget_probe={focus_probe:?}",
                app.page, app.view, app.scope_id,
                ctx.data(|data| data.get_temp::<String>(record_focus_restore_key(app.scope_id, app.page, app.view))),
                ctx.data(|data| data.get_temp::<String>(record_focus_restore_repo_key(app.scope_id, app.page, app.view))),
                app.repo, app.snapshot_view, app.current_read_is_pending(), app.response_error.is_some(),
                ctx.memory(|memory| memory.focused()),
            );
            let focus_probe = focus_probe.expect("exact request row focus probe should be recorded");
            assert!(focus_probe.matches_pending && focus_probe.enabled,
                "exact request row should match pending ID and be enabled: {focus_probe:?}");
            assert_record_focus_probes(index_probe, gate_probe, "Requests", &app.repo, request_id);
            assert_eq!(ctx.memory(|memory| memory.focused()), focus_id,
                "{width}px return should focus exact request row");
            assert!(returned.platform_output.accesskit_update.as_ref().unwrap().nodes.iter()
                .any(|(_, node)| node.role() == egui::Role::Button
                    && node.label().is_some_and(|label| label.contains(request_id))),
                "{width}px returned request row should be visible");
        }
    }

    #[test]
    fn clicking_request_trace_action_opens_request_id_filtered_trace_index() {
        let request_id = "0123456789ab00000000000000000003";
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        app.installation_error = None;
        app.install.root = PathBuf::from("/nonexistent-history-return-test");
        let (page, view) = view_destination("Requests").unwrap();
        assert!(app.navigate(page, view));
        app.filter = "shared-agent".into();
        app.request_fields.agent = "SHARED".into();
        app.request_action = "local_ai_repo".into();
        app.telemetry_limit = 50;
        app.telemetry_page_older(800);
        app.telemetry_page_older(700);
        app.snapshot_view = "Requests".into();
        app.snapshot = Some(json!({
            "success":true,
            "enabled":true,
            "timeline":[
                {"request_id":"0123456789ab00000000000000000002","action":"local_ai_repo",
                 "created_at":200,"status_code":200,"agent":"shared-agent","success":true,"cache_hit":true},
                {"request_id":request_id,"action":"local_ai_repo",
                 "created_at":100,"status_code":422,"agent":"shared-agent","success":false}
            ]
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut frame_time = 0.0;
        let mut frame = |app: &mut Desktop, events| {
            frame_time += 1.0 / 60.0;
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    time: Some(frame_time),
                    focused: true,
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1000.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let visible = frame(&mut app, vec![]);
        let update = visible.platform_output.accesskit_update.unwrap();
        let failed = update.nodes.iter().find_map(|(_, node)| {
            node.label().or_else(|| node.value())
                .is_some_and(|label| label.starts_with("Failed · 422"))
                .then(|| node.bounds()).flatten()
        }).expect("failed outcome");
        let expected_trace_label = request_trace_accessible_label(app.locale, request_id);
        let actions: Vec<_> = update.nodes.iter()
            .filter(|(_, node)| {
                node.role() == egui::Role::Button
                    && node.label() == Some(expected_trace_label.as_str())
            })
            .filter_map(|(_, node)| node.bounds())
            .collect();
        let bounds = actions.iter().copied()
            .find(|bounds| bounds.y0 <= failed.y1 && bounds.y1 >= failed.y0)
            .unwrap_or_else(|| panic!("failed request row must expose its exact trace action: {actions:?}, {failed:?}"));
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        let pointer = |pressed| egui::Event::PointerButton {
            pos: position,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: egui::Modifiers::NONE,
        };
        let hover = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
        let press = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
        let release = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
        assert_eq!(app.current(), "Trace index",
            "trace click failed: current={}, can_navigate={}, installation_open={}, pending={}, bounds={bounds:?}, position={position:?}, request_id={request_id}, active_trace_request_id={:?}, filter={:?}, hover_nodes={}, press_nodes={}, release_nodes={}",
            app.current(), app.can_navigate(), app.installation_open, app.pending.is_some(),
            app.trace_request_id, app.filter,
            hover.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            press.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            release.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
        );
        assert_eq!(app.trace_request_id, request_id);
        assert!(app.navigate_history(history::Direction::Back));
        assert_eq!(app.current(), "Requests");
        assert_eq!(app.filter, "shared-agent");
        assert_eq!(app.request_fields.agent, "SHARED");
        assert_eq!(app.request_action, "local_ai_repo");
        assert_eq!(app.telemetry_limit, 50);
        assert_eq!(app.telemetry_before, 700);
        assert_eq!(app.telemetry_page_back, vec![0, 800]);
        assert_eq!(app.snapshot.as_ref().unwrap()["timeline"][1]["request_id"], request_id);
        assert!(app.navigate_history(history::Direction::Forward));
        assert_eq!(app.trace_request_id, request_id);
    }

    #[test]
    fn request_detail_trace_and_logs_return_focus_to_exact_request_row() {
        let request_id = "0123456789ab00000000000000000019";
        for (source, action_label, expected_view) in [
            ("Requests", "Search trace events for this request", "Trace index"),
            ("Requests", "Filter service logs by request ID", "Service health"),
            ("Active requests", "Search trace events for this request", "Trace index"),
            ("Active requests", "Filter service logs by request ID", "Service health"),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.installation_open = false;
            app.installation_error = None;
            let (page, view) = view_destination(source).unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = source.into();
            let row = json!({
                "request_id":request_id,
                "action":"local_ai_repo",
                "status_code":200,
                "success":true
            });
            app.snapshot = Some(if source == "Active requests" {
                json!({"success":true,"observability":{"active_requests":[row.clone()],"active_request_count":1}})
            } else { json!({
                "success":true,
                "enabled":true,
                "timeline":[row.clone()]
            }) });
            app.record_detail = Some(row);

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut frame_time = 0.0;
            let mut frame = |app: &mut Desktop, events| {
                frame_time += 1.0 / 60.0;
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        time: Some(frame_time),
                        focused: true,
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(1000.0, 800.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let expected_accessible_label = if action_label == "Search trace events for this request" {
                request_trace_accessible_label(app.locale, request_id)
            } else {
                action_label.to_owned()
            };
            let bounds = output.platform_output.accesskit_update.unwrap().nodes.into_iter()
                .find(|(_, node)| node.role() == egui::Role::Button
                    && node.label() == Some(expected_accessible_label.as_str()))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("missing request detail action {action_label}"));
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) * 0.5) as f32,
                ((bounds.y0 + bounds.y1) * 0.5) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
            assert_eq!(app.current(), expected_view,
                "detail action navigation failed: source={source}, action={action_label}, current={}, can_navigate={}, installation_open={}, pending={}, bounds={bounds:?}, position={position:?}, request_id={request_id}, trace_request_id={:?}",
                app.current(), app.can_navigate(), app.installation_open, app.pending.is_some(), app.trace_request_id,
            );
            assert!(app.record_detail.is_none());

            let _ = frame(&mut app, vec![egui::Event::Key {
                key: egui::Key::ArrowLeft,
                physical_key: Some(egui::Key::ArrowLeft),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::ALT,
            }]);
            let returned = frame(&mut app, vec![]);
            assert_eq!(app.current(), source);
            let row_focus = ctx.data(|data| data.get_temp::<egui::Id>(egui::Id::unique((
                "record_focus_restore_last", app.scope_id, app.page, app.view,
            ))));
            let focus_probe = ctx.data(|data| data.get_temp::<PointerWidgetProbe>(
                egui::Id::unique(("record_focus_widget_probe", app.scope_id, app.page, app.view, request_id)),
            ));
            let index_probe = ctx.data(|data| data.get_temp::<RecordFocusIndexProbe>(
                egui::Id::unique(("record_focus_index_probe", app.scope_id, app.page, app.view)),
            ));
            let gate_probe = ctx.data(|data| data.get_temp::<RecordFocusRenderGateProbe>(
                egui::Id::unique(("record_focus_render_gate_probe", app.scope_id, app.page, app.view)),
            ));
            let route_name = crate::PAGES.get(app.page)
                .and_then(|page| page.1.get(app.view)).copied().unwrap_or("<invalid route>");
            let returned_request_ids = app.snapshot.as_ref()
                .and_then(|snapshot| records::records(source, snapshot))
                .map(|table| table.values.iter()
                    .filter_map(|record| records::recovery_request_id(record).map(str::to_owned))
                    .collect::<Vec<_>>());
            let accessible_request_buttons = returned.platform_output.accesskit_update.as_ref()
                .map(|update| update.nodes.iter()
                    .filter(|(_, node)| node.role() == egui::Role::Button
                        && node.label().is_some_and(|label| label.contains(request_id)))
                    .count()).unwrap_or_default();
            assert!(row_focus.is_some(),
                "{expected_view} return must focus request row: source={source}, route=({},{},{route_name}), scope={}, request_id={request_id}, target={:?}, target_repo={:?}, repo={}, snapshot_view={}, pending_read={}, response_error_present={}, returned_request_ids={returned_request_ids:?}, accessible_request_buttons={accessible_request_buttons}, gate_probe={gate_probe:?}, focus={:?}, index_probe={index_probe:?}, widget_probe={focus_probe:?}",
                app.page, app.view, app.scope_id,
                ctx.data(|data| data.get_temp::<String>(record_focus_restore_key(app.scope_id, app.page, app.view))),
                ctx.data(|data| data.get_temp::<String>(record_focus_restore_repo_key(app.scope_id, app.page, app.view))),
                app.repo, app.snapshot_view, app.current_read_is_pending(), app.response_error.is_some(),
                ctx.memory(|memory| memory.focused()),
            );
            assert_record_focus_probes(index_probe, gate_probe, source, &app.repo, request_id);
            assert_eq!(ctx.memory(|memory| memory.focused()), row_focus);
            assert!(returned.platform_output.accesskit_update.unwrap().nodes.iter()
                .any(|(_, node)| node.role() == egui::Role::Button
                    && node.label().is_some_and(|label| label.contains(request_id))),
                "{expected_view} return must show exact request row");
        }
    }

    #[test]
    fn narrow_request_detail_keeps_linked_trace_search_and_logs_distinct_and_on_one_row() {
        let request_id = "request-detail-390";
        let trace_id = "trace-linked-390";
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for source in ["Requests", "Active requests"] {
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.installation_open = false;
                app.locale = locale;
                let (page, view) = view_destination(source).unwrap();
                assert!(app.navigate(page, view));
                app.snapshot_view = source.into();
                let row = json!({
                    "request_id":request_id,
                    "trace_id":trace_id,
                    "action":"local_ai_repo",
                    "status_code":503,
                    "success":false
                });
                app.snapshot = Some(if source == "Active requests" {
                    json!({"success":true,"observability":{"active_requests":[row.clone()],"active_request_count":1}})
                } else {
                    json!({"success":true,"enabled":true,"timeline":[row.clone()]})
                });
                app.record_detail = Some(row);

                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let width = 390.0;
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 760.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                let linked_accessible = if source == "Requests" {
                    translations::text(locale, "Open trace {}").replace("{}", trace_id)
                } else {
                    translations::text(locale, "Open linked trace").to_owned()
                };
                let trace_search_accessible = request_trace_accessible_label(locale, request_id);
                let logs_accessible = translations::text(locale, "Filter service logs by request ID");
                let find_bounds = |label: &str| {
                    nodes
                        .iter()
                        .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                        .and_then(|(_, node)| node.bounds())
                        .unwrap_or_else(|| panic!("missing action {label:?} for {source}/{locale:?}"))
                };
                let linked = find_bounds(&linked_accessible);
                let search = find_bounds(&trace_search_accessible);
                let logs = find_bounds(logs_accessible);
                assert!(linked.x1 - linked.x0 <= 90.0,
                    "linked action should use concise visible label, while AX keeps full target: {linked:?}");
                for (name, bounds) in [("linked trace", linked), ("trace search", search), ("logs", logs)] {
                    assert!(bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "{name} exceeds narrow viewport: {bounds:?}");
                    assert!(((bounds.y0 + bounds.y1) - (linked.y0 + linked.y1)).abs() <= 2.0,
                        "{name} wrapped away from linked-trace action: {linked:?} {bounds:?}");
                }
                assert!(linked.x1 < search.x0 && search.x1 < logs.x0,
                    "actions should remain distinct and ordered: {linked:?} {search:?} {logs:?}");
                assert_eq!(
                    translations::text(locale, "Find traces"),
                    if locale == settings::Locale::Czech { "Hledat stopy" } else { "Find traces" }
                );
                assert_eq!(
                    translations::text(locale, "Logs"),
                    if locale == settings::Locale::Czech { "Protokoly" } else { "Logs" }
                );
                if source == "Active requests" {
                    assert!(nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value())
                            == Some(translations::text(locale, "This is a snapshot. Automatic following will resume when you return."))
                    }), "active request snapshot/follow state remains visible");
                }
            }
        }
    }

    #[test]
    fn request_table_distinguishes_missing_collection_from_empty_results() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                ctx.memory_mut(|memory| memory.set_everything_is_visible(true));

                for (response, expected_key, records_available, expected_row) in [
                    (
                        json!({"success":true}),
                        "Response did not include the expected record collection.",
                        false,
                        None,
                    ),
                    (
                        json!({"success":true,"timeline":null}),
                        "Response did not include the expected record collection.",
                        false,
                        None,
                    ),
                    (
                        json!({"success":true,"timeline":{}}),
                        "Response did not include the expected record collection.",
                        false,
                        None,
                    ),
                    (
                        json!({"success":true,"timeline":[]}),
                        "No records returned",
                        true,
                        None,
                    ),
                    (
                        json!({"success":false,"timeline":[]}),
                        "Records unavailable",
                        false,
                        None,
                    ),
                    (
                        json!({"success":false,"timeline":[{"request_id":"known-failed-row"}]}),
                        "Request history",
                        true,
                        Some("known-failed-row"),
                    ),
                ] {
                    let mut app = Desktop::ready_for_test();
                    app.auto_probe = false;
                    app.locale = locale;
                    let (page, view) = view_destination("Requests").unwrap();
                    app.navigate(page, view);
                    app.snapshot_view = "Requests".into();
                    app.snapshot = Some(response);

                    let input = egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    };
                    let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
                    let update = output.platform_output.accesskit_update.unwrap();
                    let expected = translations::text(locale, expected_key);
                    let expected = if expected_key == "Records unavailable" {
                        format!("{expected} · {}", translations::text(locale, "Across all projects"))
                    } else {
                        expected.to_owned()
                    };
                    assert!(
                        update.nodes.iter().any(|(_, node)| {
                            node.label() == Some(expected.as_str()) || node.value() == Some(expected.as_str())
                        }),
                        "expected visible state {expected:?} at {size:?} for {locale:?}"
                    );
                    let contains = |text| {
                        update.nodes.iter().any(|(_, node)| {
                            node.label() == Some(text) || node.value() == Some(text)
                        })
                    };
                    if records_available {
                        let count = if expected_row.is_some() { "1" } else { "0" };
                        let count = if locale == settings::Locale::Czech {
                            format!("Načteno {count}")
                        } else {
                            format!("{count} loaded")
                        };
                        let summary = format!("{count} · {}", translations::text(locale, "Across all projects"));
                        assert!(contains(&summary));
                        if let Some(expected_row) = expected_row {
                            let trace_label = request_trace_accessible_label(locale, expected_row);
                            assert!(contains(&trace_label));
                        }
                    } else {
                        let unavailable_summary = format!(
                            "{} · {}",
                            translations::text(locale, "Records unavailable"),
                            translations::text(locale, "Across all projects")
                        );
                        assert!(contains(&unavailable_summary));
                        let zero_loaded = if locale == settings::Locale::Czech { "Načteno 0" } else { "0 loaded" };
                        assert!(!update.nodes.iter().any(|(_, node)| {
                            [node.label(), node.value()].into_iter().flatten().any(|label| label.starts_with(zero_loaded))
                        }));
                        assert!(!contains(translations::text(locale, "Select to open details")));
                    }
                }
            }
        }
    }

    #[test]
    fn endpoint_table_empty_state_distinguishes_confirmed_empty_from_unverified() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for (snapshot, title, detail) in [
                (
                    json!({"success":true,"available":true,"items":[]}),
                    "No endpoint rows returned",
                    "The endpoint report returned no rows. Change the project scope or refresh to check again.",
                ),
                (
                    json!({"success":true,"available":true,"items":[],"snapshot_stale":true}),
                    "Endpoint results are incomplete",
                    "The response is partial or its freshness is unverified; an empty endpoint list does not confirm that no endpoint records exist.",
                ),
            ] {
                let context = egui::Context::default();
                context.enable_accesskit();
                context.memory_mut(|memory| memory.set_everything_is_visible(true));
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                let (page, view) = view_destination("Endpoint analytics").unwrap();
                assert!(app.navigate(page, view));
                app.snapshot_view = "Endpoint analytics".into();
                app.snapshot = Some(snapshot);
                let output = crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(920.0, 620.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let update = output.platform_output.accesskit_update.unwrap();
                let labels = update
                    .nodes
                    .iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect::<Vec<_>>();
                assert!(labels.contains(&translations::text(locale, title)));
                assert!(labels.contains(&translations::text(locale, detail)));
            }
        }
    }

    #[test]
    fn empty_incident_and_coordination_lists_use_compact_source_aware_copy() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for (view, response, empty_label) in [
                ("Incidents", json!({"success":true,"incidents":[]}), "No incidents in this list."),
                ("File leases", json!({"success":true,"leases":[]}), "No file leases in this list."),
                ("Semaphores", json!({"success":true,"semaphores":{}}), "No semaphores in this list."),
                ("Worktrees", json!({"success":true,"worktrees":[]}), "No worktrees in this list."),
            ] {
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                app.repo = "C:/fixture".into();
                let (page, index) = view_destination(view).unwrap();
                app.navigate(page, index);
                app.snapshot_view = view.into();
                app.snapshot = Some(response);
                let input = egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
                    ..Default::default()
                };
                let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
                let update = output.platform_output.accesskit_update.unwrap();
                let label = translations::text(locale, empty_label);
                let accessible: Vec<_> = update.nodes.iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect();
                assert!(accessible.contains(&label), "{view} empty state missing for {locale:?}: {accessible:?}");
                assert!(!accessible.contains(&translations::text(locale, "Review actions & filters")));
                assert!(!accessible.iter().any(|label| label.contains("loaded")),
                    "{view} should not repeat empty record count for {locale:?}: {accessible:?}");
            }
        }

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "C:/fixture".into();
        let (page, index) = view_destination("Incidents").unwrap();
        app.navigate(page, index);
        app.incident_status = "resolved".into();
        app.snapshot_view = "Incidents".into();
        app.snapshot = Some(json!({"success":true,"incidents":[]}));
        let input = egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
            ..Default::default()
        };
        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        assert!(update.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some(translations::text(
                settings::Locale::English,
                "No incidents in these results.",
            ))
        }));
        assert!(update.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some(translations::text(
                settings::Locale::English,
                "List incidents in all states",
            ))
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "C:/fixture".into();
        let (page, index) = view_destination("Incidents").unwrap();
        app.navigate(page, index);
        app.incident_status = "resolved".into();
        app.filter = "definitely-no-match".into();
        app.snapshot_view = "Incidents".into();
        app.snapshot = Some(json!({"success":true,"incidents":[{
            "incident_id":"incident-one", "status":"resolved", "title":"known item"
        }]}));
        let input = egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
            ..Default::default()
        };
        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update.nodes.iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&translations::text(
            settings::Locale::English,
            "No loaded rows match the local text filter.",
        )));
        assert!(labels.contains(&translations::text(settings::Locale::English, "Clear text filter")));
        assert!(!labels.contains(&translations::text(
            settings::Locale::English,
            "List incidents in all states",
        )));
    }

    #[test]
    fn request_search_empty_state_distinguishes_confirmed_and_incomplete_results() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            let expected_scope = if locale == settings::Locale::Czech {
                "Hledání prochází uchovanou historií; ostatní filtry platí pro načtenou stránku."
            } else {
                "Search covers retained history; other filters apply to the loaded page."
            };
            assert_eq!(
                translations::text(
                    locale,
                    "Search covers retained history; other filters apply to the loaded page.",
                ),
                expected_scope
            );
            for width in [390.0, 1000.0] {
                for (snapshot, title, detail) in [
                (
                    json!({"success":true,"enabled":true,"timeline":[],"has_more":false}),
                    "No matching records",
                    "This request returned an empty list. Review the search and filters, or refresh for current data.",
                ),
                (
                    json!({"success":true,"partial":true,"enabled":true,"timeline":[],"has_more":false}),
                    "Records unavailable",
                    "The response is partial or its freshness is unverified; an empty list does not confirm that no records exist.",
                ),
                ] {
                    let ctx = egui::Context::default();
                    theme::install(&ctx);
                    ctx.enable_accesskit();
                    let mut app = Desktop::ready_for_test();
                    app.auto_probe = false;
                    app.locale = locale;
                    let (page, view) = view_destination("Requests").unwrap();
                    assert!(app.navigate(page, view));
                    app.filter = "not-present".into();
                    app.snapshot_view = "Requests".into();
                    app.snapshot = Some(snapshot);

                    let output = crate::run_ui_frame(
                        &ctx,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width, 700.0),
                            )),
                            ..Default::default()
                        },
                        |ui| app.render_ui(ui),
                    );
                    let labels: Vec<_> = output
                        .platform_output
                        .accesskit_update
                        .unwrap()
                        .nodes
                        .iter()
                        .filter_map(|(_, node)| {
                            node.label()
                                .or_else(|| node.value())
                                .map(str::to_owned)
                        })
                        .collect();
                    assert!(
                        labels.contains(&translations::text(locale, title).to_owned()),
                        "missing empty title at {width}px {locale:?}"
                    );
                    assert!(
                        labels.contains(&translations::text(locale, detail).to_owned()),
                        "missing empty detail at {width}px {locale:?}"
                    );
                    assert!(labels
                        .contains(&translations::text(locale, "Clear text filter").to_owned()));
                }
            }
        }
    }

    #[test]
    fn empty_shared_views_keep_route_specific_status_without_repeated_zero_count() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for (view, snapshot, expected) in [
                (
                    "Active requests",
                    json!({
                        "success":true,"hub_online":true,"snapshot_stale":false,
                        "snapshot_warming":false,"outcome_unknown":false,
                        "observability":{
                            "enabled":true,"active_request_count":0,"active_requests":[],
                            "active_requests_offset":0,"active_requests_has_more":false
                        },
                        "dependency_status":{"telemetry.summary":{"stale":false,"degraded":false}}
                    }),
                    "No active requests",
                ),
                (
                    "Scheduler queue",
                    json!({"success":true,"scheduler":{"enabled":true,"pending_jobs_total":0,"pending_jobs":[]}}),
                    "No queued scheduler jobs",
                ),
                (
                    "Scheduler running",
                    json!({"success":true,"scheduler":{"enabled":true,"inflight":0,"inflight_jobs":[]}}),
                    "No running scheduler jobs",
                ),
                (
                    "Scheduler queue",
                    json!({"success":true,"scheduler":{"enabled":false,"pending_jobs_total":0,"pending_jobs":[]}}),
                    "No scheduler queue rows returned",
                ),
                (
                    "Scheduler queue",
                    json!({"success":true,"partial":true,"scheduler":{"enabled":true,"pending_jobs_total":0,"pending_jobs":[]}}),
                    "No scheduler queue rows returned",
                ),
                (
                    "Execution routes",
                    json!({"success":true,"observability":{"data_available":true,"scope":"process","execution_routes":[]}}),
                    "No measured counts in the returned records",
                ),
            ] {
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                app.repo = "C:/fixture".into();
                let (page, index) = view_destination(view).unwrap();
                app.navigate(page, index);
                app.snapshot_view = view.into();
                app.snapshot = Some(snapshot);
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(900.0, 620.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let update = output.platform_output.accesskit_update.unwrap();
                let accessible: Vec<_> = update.nodes.iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect();
                assert!(accessible.contains(&translations::text(locale, expected)),
                    "{view} specific empty state missing for {locale:?}: {accessible:?}");
                assert!(!accessible.contains(&translations::text(locale, "No records returned")),
                    "{view} should not add generic empty coach for {locale:?}: {accessible:?}");
                assert!(!accessible.contains(&translations::text(locale, "Review actions & filters")),
                    "{view} should not add irrelevant filter coach for {locale:?}: {accessible:?}");
                assert!(!accessible.iter().any(|label| label.contains("0 loaded")),
                    "{view} should not repeat empty count for {locale:?}: {accessible:?}");
            }
        }
    }

    #[test]
    fn agent_event_stream_empty_and_manual_error_avoid_generic_refresh_coach() {
        for with_error in [false, true] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "C:/fixture".into();
            let (page, index) = view_destination("Agent event stream").unwrap();
            app.navigate(page, index);
            if with_error {
                app.response_error = Some(feedback::Failure::new(
                    "Agent event stream",
                    "manual history read failed",
                ));
            }
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 620.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let accessible: Vec<_> = update.nodes.iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(accessible.contains(&translations::text(settings::Locale::English, "Choose a task")),
                "Agent event stream discovery UI missing: {accessible:?}");
            assert!(!accessible.contains(&translations::text(settings::Locale::English, "No data loaded")),
                "Agent event stream must not add generic no-data coach: {accessible:?}");
            assert!(!accessible.contains(&translations::text(settings::Locale::English, "Use Refresh to load data for this view.")),
                "Agent event stream must not direct to generic Refresh: {accessible:?}");
            if with_error {
                assert!(accessible.contains(&"manual history read failed"),
                    "manual error must remain visible alongside discovery UI: {accessible:?}");
            }
        }
    }

    #[test]
    fn task_identity_error_opens_only_explicit_knowledge_initialization_and_keeps_draft() {
        for (locale, title, action, recovery_copy, no_write_copy) in [
            (
                settings::Locale::English,
                "Project setup needed",
                "Open Knowledge initialization form",
                "Tasks need project setup first. Open Knowledge initialization for this root, then return to your saved task draft.",
                "Opening the form makes no changes. Initialization runs only after you review and confirm it.",
            ),
            (
                settings::Locale::Czech,
                "Je potřeba nastavit projekt",
                "Otevřít formulář inicializace znalostní báze",
                "Před vytvořením úkolu je potřeba nastavit projekt. Otevřete inicializaci znalostní báze pro tuto složku a potom se vraťte k uloženému konceptu úkolu.",
                "Otevřením formuláře se nic nezmění. Inicializace proběhne až po vašem posouzení a potvrzení.",
            ),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "C:\\Projects\\identity-project".into();
            let (page, view) = view_destination("Tasks").unwrap();
            assert!(app.navigate(page, view));
            assert_eq!(app.current(), "Tasks");
            app.goal = "Preserve draft through identity recovery".into();
            app.criteria = "test: task draft remains exact".into();
            app.task_scope = "task".into();
            app.response_error = Some(feedback::Failure::new(
                "Create task",
                TASK_IDENTITY_BOOTSTRAP_ERROR,
            ));

            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let render = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 700.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = render(&mut app, vec![]);
            let output = render(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let visible: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            for expected in [
                title,
                action,
                recovery_copy,
                no_write_copy,
                "C:\\Projects\\identity-project",
            ] {
                assert!(visible.contains(&expected), "Missing {expected:?}: {visible:?}");
            }
            assert!(!visible.contains(&"Reload current view"));
            assert!(!visible.contains(&"Request failed"));
            assert!(!visible.contains(&TASK_IDENTITY_BOOTSTRAP_ERROR));
            let bounds = tree
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(action))
                    .then(|| node.bounds().unwrap())
                })
                .expect("visible Knowledge initialization action");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let request_id_before_recovery = app.next_request_id;
            for pressed in [true, false] {
                let _ = render(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            let _ = render(&mut app, vec![]);
            let _ = render(&mut app, vec![]);
            assert_eq!(app.current(), "Knowledge");
            assert_eq!(app.repo, "C:\\Projects\\identity-project");
            assert!(app.knowledge_workflow.section == knowledge_workflow::Section::Advanced);
            let initialization_panel =
                egui::Id::unique(("knowledge_advanced_panel", app.scope_id));
            assert_eq!(
                ctx.data(|data| data.get_temp::<usize>(initialization_panel)),
                Some(1),
                "the Knowledge Advanced action must be initialization form"
            );
            assert!(app.response_error.is_none());
            assert!(app.pending.is_none());
            assert_eq!(
                app.next_request_id,
                request_id_before_recovery + 1,
                "recovery should issue one normal catalog read"
            );
            assert!(app.operations.iter().all(|operation| !operation.mutating));
            assert!(app.operations.iter().all(|operation| operation.label == "Operator catalog"));

            let (page, view) = view_destination("Tasks").unwrap();
            assert!(app.navigate(page, view));
            assert_eq!(app.goal, "Preserve draft through identity recovery");
            assert_eq!(app.criteria, "test: task draft remains exact");
            assert_eq!(app.repo, "C:\\Projects\\identity-project");
        }

        let mut conflict = Desktop::ready_for_test();
        conflict.auto_probe = false;
        conflict.repo = "C:\\Projects\\identity-project".into();
        let (page, view) = view_destination("Tasks").unwrap();
        assert!(conflict.navigate(page, view));
        conflict.response_error = Some(feedback::Failure::new(
            "Create task",
            "Git project migration conflict: project identity belongs to another checkout",
        ));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let frame = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 600.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, frame(), |ui| conflict.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, frame(), |ui| conflict.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let visible: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(visible.contains(&"Git project migration conflict: project identity belongs to another checkout"));
        assert!(!visible.contains(&"Open Knowledge initialization form"));
    }

    #[test]
    fn incident_rows_keep_exact_identity_and_summary_inside_available_width() {
        let incident_id = "inc-84b8452510ef3496";
        let summary = format!("{incident_id} · Import42 · Unresolved · Missing sample input 12");
        for width in [530.0, 920.0] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "C:/fixture".into();
            let (page, index) = view_destination("Incidents").unwrap();
            app.navigate(page, index);
            app.snapshot_view = "Incidents".into();
            app.snapshot = Some(json!({"success":true,"incidents":[{
                "incident_id":incident_id,
                "error_class":"Import42",
                "status":"unresolved",
                "redacted_message":"Missing sample input 12"
            }]}));
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 600.0))),
                ..Default::default()
            };
            let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
            let update = output.platform_output.accesskit_update.unwrap();
            let row = update.nodes.iter().find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some(summary.as_str())
            }).expect("incident row must be an accessible keyboard button with full identity");
            let bounds = row.1.bounds().expect("incident row button bounds");
            assert!(bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                "incident row extends past available width {width}: {bounds:?}");
        }
    }

    #[test]
    fn audit_records_distinguish_empty_events_from_disabled_or_failed_reads() {
        let response = json!({"success":true, "state":"available", "events":[{"id":123,"created_at":47}]});
        let table = inventory_records("Audit", &response).unwrap();
        assert_eq!(table.values.len(), 1);
        assert_eq!(record_row_focus_identity("Audit", table.values[0]).as_deref(), Some("123"));
        let empty = json!({"success":true,"state":"available","events":[]});
        assert!(inventory_records("Audit", &empty).unwrap().values.is_empty());
        for state in ["disabled", "flush_incomplete", "storage_unavailable"] {
            let failed = json!({"success":false,"state":state,"events":[]});
            assert!(inventory_records("Audit", &failed).is_none());
        }
    }

    #[test]
    fn telemetry_history_rows_fit_and_keep_result_action_and_event_identity() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for width in [530.0, 1280.0] {
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                let (page, index) = view_destination("Telemetry history").unwrap();
                app.navigate(page, index);
                app.snapshot_view = "Telemetry history".into();
                app.snapshot = Some(json!({"success":true,"timeline":[
                    {
                        "id":701,"event_type":"stage","stage":"inference_attempt",
                        "action":"/api/reason","timestamp":1.0,"duration_ms":1543.5,
                        "agent":"Primary Agent","success":false,
                        "attempt_transport_success":false,"attempt_status":"unknown"
                    },
                    {
                        "id":702,"event_type":"stage","stage":"inference_attempt",
                        "action":"","timestamp":2.0,"success":false,
                        "attempt_transport_success":false,"attempt_status":"failure"
                    }
                ]}));
                let input = egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 600.0))),
                    ..Default::default()
                };
                let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
                let update = output.platform_output.accesskit_update.unwrap();
                let rows: Vec<_> = update.nodes.iter()
                    .filter(|(_, node)| node.role() == egui::Role::Button
                        && node.label().is_some_and(|label| label.starts_with("701 ·") || label.starts_with("702 ·")))
                    .collect();
                assert_eq!(rows.len(), 2, "expected two exact event rows at {width} {locale:?}");
                for (_, node) in &rows {
                    let bounds = node.bounds().expect("telemetry row bounds");
                    assert!(bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "telemetry row extends past width {width}: {bounds:?}");
                }
                let first = rows.iter().find(|(_, node)| node.label().is_some_and(|label| label.starts_with("701 ·")))
                    .and_then(|(_, node)| node.label()).unwrap();
                let second = rows.iter().find(|(_, node)| node.label().is_some_and(|label| label.starts_with("702 ·")))
                    .and_then(|(_, node)| node.label()).unwrap();
                let human_action = views::known_request_action_label(locale, "/api/reason").unwrap();
                let timeline = app.snapshot.as_ref().unwrap()["timeline"].as_array().unwrap();
                let unknown_model_result = records::telemetry_outcome(locale, &timeline[0]);
                let failed_model_result = records::telemetry_outcome(locale, &timeline[1]);
                assert!(first.contains(human_action), "known action should be humanized: {first}");
                assert!(first.contains(unknown_model_result.as_str()));
                assert!(!first.contains(translations::text(locale, "Failed")),
                    "transport failure must not imply model failure: {first}");
                assert!(second.contains("stage"), "missing action should fall back to event type: {second}");
                assert!(second.contains(failed_model_result.as_str()));
                if width >= 760.0 {
                    assert!(first.contains("1543.5 ms") && first.contains("Primary Agent"),
                        "wide row should add available duration and agent: {first}");
                } else {
                    assert!(!first.contains("Primary Agent"), "narrow row keeps priority fields: {first}");
                }
                for id in ["701", "702"] {
                    let row = timeline.iter().find(|row| row["id"].as_i64().is_some_and(|value| value.to_string() == id)).unwrap();
                    assert_eq!(record_row_focus_identity("Telemetry history", row), Some(id.to_owned()));
                }
            }
        }
    }

    #[test]
    fn timeline_history_pagers_require_cursor_metadata_and_preserve_filters() {
        for view_name in ["Telemetry history", "Requests"] {
            let older_label = translations::text(
                settings::Locale::English,
                if view_name == "Telemetry history" { "Older" } else { "Older requests" },
            );
            let newer_label = translations::text(
                settings::Locale::English,
                if view_name == "Telemetry history" { "Newer" } else { "Newer requests" },
            );
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.installation_open = false;
            app.telemetry_limit = 50;
            let (page, view) = view_destination(view_name).unwrap();
            assert!(app.navigate(page, view));
            app.filter = "needle".into();
            app.request_action = "local_ai_repo".into();
            app.snapshot_view = view_name.into();
            app.snapshot = Some(json!({
                "success": true,
                "enabled": true,
                "timeline": [],
                "has_more": true,
                "next_cursor": 900
            }));
            if view_name == "Requests" {
                // This synthetic snapshot represents an accepted exact query.
                app.request_history_page_authority = Some(RequestHistoryPageAuthority {
                    before: app.telemetry_before,
                    limit: app.telemetry_limit,
                    search: app.filter.trim().to_owned(),
                });
            }

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut frame_time = 0.0;
            let mut frame = |app: &mut Desktop, events: Vec<egui::Event>| {
                frame_time += 1.0 / 60.0;
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        time: Some(frame_time),
                        focused: true,
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1200.0, 900.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let visible = frame(&mut app, Vec::new());
            let tree = visible.platform_output.accesskit_update.unwrap();
            let older = tree.nodes.iter().find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some(older_label)
            }).map(|(_, node)| node).unwrap_or_else(|| {
                panic!("{view_name} should expose its accessible Older control")
            });
            assert!(!older.is_disabled(), "explicit cursor should enable Older in {view_name}");
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::Button
                    && node.label() == Some(newer_label)
                    && node.is_disabled()
            }), "Newer should be disabled without a prior page in {view_name}");

            let bounds = older.bounds().expect("Older button bounds");
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) * 0.5) as f32,
                ((bounds.y0 + bounds.y1) * 0.5) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
            assert_eq!(app.telemetry_before, 900, "Older should use the server cursor in {view_name}");
            assert_eq!(app.telemetry_page_back, vec![0], "Older should preserve the current page in {view_name}");
            assert_eq!(app.filter, "needle", "paging must preserve the search filter in {view_name}");
            assert_eq!(app.request_action, "local_ai_repo", "paging must preserve request filters in {view_name}");

            let visible = frame(&mut app, Vec::new());
            let tree = visible.platform_output.accesskit_update.unwrap();
            let newer = tree.nodes.iter().find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some(newer_label)
            }).map(|(_, node)| node).expect("Newer remains accessible after paging older");
            assert!(!newer.is_disabled(), "back stack should enable Newer in {view_name}");
            let bounds = newer.bounds().expect("Newer button bounds");
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) * 0.5) as f32,
                ((bounds.y0 + bounds.y1) * 0.5) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
            assert_eq!(app.telemetry_before, 0, "Newer should restore the saved page in {view_name}");
            assert!(app.telemetry_page_back.is_empty(), "Newer should pop the saved page in {view_name}");
            assert_eq!(app.filter, "needle", "Newer must preserve the search filter in {view_name}");

            app.snapshot = Some(json!({"success":true,"enabled":true,"timeline":[],"has_more":true}));
            app.snapshot_view = view_name.into();
            let visible = frame(&mut app, Vec::new());
            let tree = visible.platform_output.accesskit_update.unwrap();
            if view_name == "Telemetry history" {
                assert!(tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node.label() == Some(older_label)
                        && node.is_disabled()
                }), "has_more without an integer cursor must not enable Older");
            } else {
                assert!(!tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::Button && node.label() == Some(older_label)
                }), "Requests should not expose an actionable pager without cursor metadata");
            }
            assert_eq!(app.filter, "needle");
        }
    }

    #[test]
    fn telemetry_history_full_row_click_opens_the_exact_event_detail() {
        let event_id = 702_i64;
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        let (page, index) = view_destination("Telemetry history").unwrap();
        app.navigate(page, index);
        app.snapshot_view = "Telemetry history".into();
        app.snapshot = Some(json!({"success":true,"timeline":[{
            "id":event_id,"event_type":"stage","stage":"inference_attempt",
            "timestamp":1.0,"attempt_status":"unknown","success":false
        }]}));
        let mut frame_time = 0.0;
        let mut frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            frame_time += 1.0 / 60.0;
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    time: Some(frame_time),
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, Vec::new());
        let visible = frame(&mut app, Vec::new());
        let bounds = visible.platform_output.accesskit_update.unwrap().nodes.into_iter()
            .find(|(_, node)| node.role() == egui::Role::Button
                && node.label().is_some_and(|label| label.starts_with("702 ·")))
            .and_then(|(_, node)| node.bounds())
            .expect("telemetry row action should expose its button bounds");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        let pointer = |pressed| egui::Event::PointerButton {
            pos: position,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: egui::Modifiers::NONE,
        };
        assert!(app.can_edit_context(), "fixture must leave the telemetry row enabled");
        let hover = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
        let hover_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
        let press = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(true)]);
        let press_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
        let release = frame(&mut app, vec![egui::Event::PointerMoved(position), pointer(false)]);
        let release_pointer = ctx.input(|input| (input.pointer.any_down(), input.pointer.any_click()));
        let event_id_text = event_id.to_string();
        let widget_probe = ctx.data(|data| data.get_temp::<PointerWidgetProbe>(
            egui::Id::unique(("telemetry_event_row_widget_probe", app.scope_id, event_id_text.as_str())),
        ));
        let probe = widget_probe.expect("telemetry row response probe should be recorded");
        assert!(probe.rect.contains(position) && probe.interact_rect.contains(position)
            && probe.clip_rect.contains(position),
            "pointer position must be within response and clip: bounds={bounds:?}, position={position:?}, probe={probe:?}");
        assert_eq!(probe.pointer_layer, Some(probe.widget_layer),
            "telemetry click must hit the row layer: bounds={bounds:?}, position={position:?}, probe={probe:?}");
        assert!(probe.enabled && probe.hovered && probe.contains_pointer && probe.clicked,
            "telemetry row must receive click: enabled={}, probe={probe:?}, pointer=(hover:{hover_pointer:?}, press:{press_pointer:?}, release:{release_pointer:?}), frame_nodes=(hover:{}, press:{}, release:{})",
            app.can_edit_context(),
            hover.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            press.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
            release.platform_output.accesskit_update.as_ref().map_or(0, |update| update.nodes.len()),
        );
        assert_eq!(app.entity, event_id_text, "pointer={position:?}, probe={probe:?}");
        assert_eq!(app.record_detail.as_ref().and_then(|row| row["id"].as_i64()), Some(event_id));
    }

    #[test]
    fn telemetry_history_row_supports_enter_space_and_escape_focus_return() {
        let event_id = 702_i64;
        let event_id_text = event_id.to_string();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        let (page, index) = view_destination("Telemetry history").unwrap();
        app.navigate(page, index);
        app.snapshot_view = "Telemetry history".into();
        app.snapshot = Some(json!({"success":true,"timeline":[{
            "id":event_id,"event_type":"stage","stage":"inference_attempt",
            "timestamp":1.0,"attempt_status":"unknown","success":false
        }]}));
        let row_id = egui::Id::unique((
            "telemetry_event_row", app.scope_id, app.page, app.view, event_id_text.as_str(),
        ));
        let mut frame_time = 0.0;
        let mut frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            frame_time += 1.0 / 60.0;
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    time: Some(frame_time),
                    focused: true,
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, Vec::new());
        let visible = frame(&mut app, Vec::new());
        assert!(visible.platform_output.accesskit_update.unwrap().nodes.iter().any(|(_, node)| {
            node.role() == egui::Role::Button
                && node.label().is_some_and(|label| label.starts_with("702 ·"))
        }), "telemetry row must be exposed as an accessible button");
        ctx.memory_mut(|memory| memory.request_focus(row_id));
        let _ = frame(&mut app, Vec::new());
        assert_eq!(ctx.memory(|memory| memory.focused()), Some(row_id),
            "exact telemetry row should be keyboard focusable");

        let key = |key| egui::Event::Key {
            key,
            physical_key: Some(key),
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        };
        let _ = frame(&mut app, vec![key(egui::Key::Enter)]);
        let detail = frame(&mut app, Vec::new());
        assert_eq!(app.entity, event_id_text);
        assert_eq!(app.record_detail.as_ref().and_then(|row| row["id"].as_i64()), Some(event_id));
        let detail_labels: Vec<String> = detail.platform_output.accesskit_update.as_ref()
            .map(|update| update.nodes.iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect())
            .unwrap_or_default();
        assert!(detail_labels.iter().any(|label| label.contains("Event result")),
            "English event result label should be accessible: {detail_labels:?}");
        assert!(detail_labels.iter().any(|label| label.contains("Model result unknown")),
            "event result should remain readable: {detail_labels:?}");

        let _ = frame(&mut app, vec![key(egui::Key::Escape)]);
        assert!(app.record_detail.is_none(), "Escape returns to the telemetry list");
        assert_eq!(app.entity, event_id_text, "return preserves the selected event ID");
        assert_eq!(ctx.memory(|memory| memory.focused()), Some(row_id),
            "return restores focus to the same event row");

        let _ = frame(&mut app, vec![key(egui::Key::Space)]);
        assert_eq!(app.entity, event_id_text);
        assert_eq!(app.record_detail.as_ref().and_then(|row| row["id"].as_i64()), Some(event_id));
    }

    #[test]
    fn rendered_native_views_name_every_interactive_control() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
                for appearance in [settings::Appearance::Light, settings::Appearance::Dark] {
                    assert_accessible_views(size, appearance, locale);
                }
            }
        }
    }

    fn assert_accessible_views(
        size: egui::Vec2,
        appearance: settings::Appearance,
        locale: settings::Locale,
    ) {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.appearance = appearance;
        app.locale = locale;
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.set_theme(appearance.preference());
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));

        for (page, (_, views)) in PAGES.iter().enumerate() {
            for (view, title) in views.iter().enumerate() {
                app.navigate(page, view);
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let update = output.platform_output.accesskit_update.unwrap();
                let unnamed: Vec<_> = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        matches!(
                            node.role(),
                            egui::accesskit::Role::Button
                                | egui::accesskit::Role::CheckBox
                                | egui::accesskit::Role::TextInput
                                | egui::accesskit::Role::MultilineTextInput
                                | egui::accesskit::Role::ComboBox
                        ) && node.labelled_by().is_empty()
                            && node.label().is_none_or(str::is_empty)
                    })
                    .map(|(_, node)| (node.role(), node.label().unwrap_or_default().to_owned()))
                    .collect();
                let unlabelled_inputs: Vec<_> = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        matches!(
                            node.role(),
                            egui::accesskit::Role::TextInput
                                | egui::accesskit::Role::MultilineTextInput
                        ) && node.labelled_by().is_empty()
                    })
                    .map(|(_, node)| (node.role(), node.label().unwrap_or_default().to_owned()))
                    .collect();
                assert!(
                    unnamed.is_empty(),
                    "{title} has unnamed controls at {size:?} in {}: {unnamed:?}",
                    appearance.label()
                );
                assert!(
                    unlabelled_inputs.is_empty(),
                    "{title} has text inputs without linked labels at {size:?} in {}: {unlabelled_inputs:?}",
                    appearance.label()
                );
            }
        }
    }

    #[test]
    fn live_sse_follow_is_opt_in_and_pauses_when_unfocused() {
        let mut app = Desktop::ready_for_test();
        let (page, view) = view_destination("Agent event stream").unwrap();
        app.navigate(page, view);
        app.auto_probe = false;
        app.last_live = Instant::now() - Duration::from_secs(2);
        let ctx = egui::Context::default();

        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(app.busy.is_none(), "live SSE must be opt-in");

        app.auto_live = true;
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: false,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(app.busy.is_none(), "unfocused windows must pause live SSE");
    }

    #[test]
    fn activity_follow_is_opt_in_and_pauses_when_unfocused() {
        let mut app = Desktop::ready_for_test();
        let (page, view) = view_destination("Activity").unwrap();
        app.navigate(page, view);
        app.auto_probe = false;
        app.last_live = Instant::now() - Duration::from_secs(2);
        let ctx = egui::Context::default();

        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(app.busy.is_none(), "Activity follow must be opt-in");

        app.activity_follow = true;
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: false,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(
            app.busy.is_none(),
            "unfocused windows must pause Activity follow"
        );
    }

    #[test]
    fn active_request_pager_requires_a_fresh_snapshot_and_another_page() {
        let mut app = Desktop::ready_for_test();
        let (page, view) = view_destination("Active requests").unwrap();
        app.navigate(page, view);
        app.auto_probe = false;
        app.service = Some(true);
        app.snapshot_view = "Active requests".into();
        app.snapshot = Some(json!({
            "observability": {
                "enabled": true,
                "active_request_count": 30,
                "active_requests": [
                    {"request_id":"0123456789ab00000000000000000024","action":"read","agent":"agent-24","age_ms":42},
                    {"request_id":"0123456789ab00000000000000000025","action":"read","agent":"agent-25","age_ms":43}
                ],
                "active_requests_offset": 24,
                "active_requests_has_more": false
            },
            "dependency_status": {"telemetry.summary": {"stale": false, "degraded": false}}
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1200.0, 800.0),
            )),
            ..Default::default()
        };
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let labels = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = labels
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(
            labels
                .iter()
                .any(|label| label.contains("Running now: 30 · On this page: 2")),
            "{labels:?}"
        );
        assert!(labels.contains(&"Page 2"), "{labels:?}");
        assert!(labels.contains(&"Previous"), "{labels:?}");
        assert!(labels.contains(&"Next"), "{labels:?}");
        assert!(labels.contains(&"agent-24") && labels.contains(&"agent-25"), "{labels:?}");
        assert!(labels.contains(&"01234567…00000024") && labels.contains(&"01234567…00000025"), "{labels:?}");
        assert!(labels.contains(&request_detail_accessible_label(
            app.locale, &app.request_action_title("read"), "0123456789ab00000000000000000024",
        ).as_str()));

        app.snapshot.as_mut().unwrap()["observability"]["active_requests_offset"] = json!(999_984);
        app.snapshot.as_mut().unwrap()["observability"]["active_requests_has_more"] = json!(true);
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let next = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Next"))
            .map(|(_, node)| node)
            .expect("Next page button");
        assert!(
            next.is_disabled(),
            "Next must not exceed the API offset bound"
        );

        for (stale, enabled) in [(true, true), (false, false)] {
            app.snapshot.as_mut().unwrap()["snapshot_stale"] = json!(stale);
            app.snapshot.as_mut().unwrap()["observability"]["enabled"] = json!(enabled);
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(tree.nodes.iter().all(|(_, node)| {
                !node.label().or_else(|| node.value()).is_some_and(|text| {
                    text.starts_with("Running now:") || matches!(text, "Previous" | "Next")
                })
            }));
        }

        for (total, loaded, has_more) in [(0, 0, false), (5, 5, false), (25, 24, true)] {
            app.snapshot.as_mut().unwrap()["observability"] = json!({
                "enabled": true,
                "active_request_count": total,
                "active_requests": (0..loaded).map(|id| json!({"request_id": id.to_string()})).collect::<Vec<_>>(),
                "active_requests_offset": 0,
                "active_requests_has_more": has_more
            });
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            let summary = if total == loaded {
                format!("Running now: {total}")
            } else {
                format!("Running now: {total} · On this page: {loaded}")
            };
            assert_eq!(
                tree.nodes
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::Role::Label
                            && node.label().or_else(|| node.value()) == Some(&summary)
                    })
                    .count(),
                1,
                "one authoritative request summary for {total} active requests"
            );
            assert_eq!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some("Page 1")),
                has_more,
                "pager visibility for {total} active requests"
            );
            assert_eq!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label() == Some("Next") && !node.is_disabled()),
                has_more,
                "next page availability for {total} active requests"
            );
            if total == 0 {
                assert!(
                    !tree.nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value())
                            == Some("Activity changed; this page is empty.")
                    }),
                    "page one must keep its authoritative zero-count state"
                );
            }
        }
        app.snapshot.as_mut().unwrap()["observability"] = json!({
            "enabled": true,
            "active_request_count": 10,
            "active_requests": [],
            "active_requests_offset": 24,
            "active_requests_has_more": false
        });
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(
            tree.nodes
                .iter()
                .any(|(_, node)| node.label().or_else(|| node.value()) == Some("Page 2")),
            "page 2 accessible text missing"
        );
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Activity changed; this page is empty.")
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Return to page 1") && !node.is_disabled()
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("No active requests")
        }));
        assert!(
            app.operations.is_empty(),
            "Rendering a page must not dispatch requests"
        );

        app.snapshot.as_mut().unwrap()["observability"] = json!({
            "enabled": true,
            "active_request_count": 0,
            "active_requests": [],
            "active_requests_offset": 48,
            "active_requests_has_more": false
        });
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| { node.label().or_else(|| node.value()) == Some("Page 3") }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Activity changed; this page is empty.")
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Return to page 1") && !node.is_disabled()
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("No active requests")
        }));
        assert!(app.operations.is_empty(), "recovery stays manual");

        let return_bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some("Return to page 1"))
            .and_then(|(_, node)| node.bounds())
            .expect("Return to page 1 button bounds");
        let pos = egui::pos2(
            ((return_bounds.x0 + return_bounds.x1) / 2.0) as f32,
            ((return_bounds.y0 + return_bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 800.0),
                    )),
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
        }
        let request = app.current_read_request();
        let (expected_key, expected_mutating) = request_operation_key(&request);
        assert_eq!(app.active_requests_offset, 0);
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], 0);
        assert_eq!(request["args"]["limit"], 24);
        assert!(!expected_mutating);
        assert_eq!(app.operations.len(), 1, "button and live follow coalesce");
        assert_eq!(app.operations[0].label, "Active requests");
        assert_eq!(app.operations[0].key, expected_key);
        assert!(!app.operations[0].mutating);
    }

    #[test]
    fn active_request_page_one_click_does_not_duplicate_due_follow() {
        let mut app = Desktop::ready_for_test();
        let (page, view) = view_destination("Active requests").unwrap();
        assert!(app.navigate(page, view));
        app.auto_probe = false;
        app.active_requests_follow = true;
        app.service = Some(true);
        app.snapshot_view = "Active requests".into();
        app.snapshot = Some(json!({
            "observability": {
                "enabled": true,
                "active_request_count": 25,
                "active_requests": [],
                "active_requests_offset": 24,
                "active_requests_has_more": false
            },
            "dependency_status": {"telemetry.summary": {"stale": false, "degraded": false}}
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let input = |events| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1200.0, 800.0),
            )),
            focused: true,
            events,
            ..Default::default()
        };
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(&ctx, input(events), |ui| app.render_ui(ui))
        };

        let initial = frame(&mut app, vec![]);
        let tree = initial.platform_output.accesskit_update.unwrap();
        let button = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Return to page 1"))
            .expect("Return to page 1 button");
        assert!(!button.1.is_disabled());
        let bounds = button.1.bounds().expect("Return to page 1 bounds");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );

        let timer = egui::Id::unique("active_requests_auto_refresh");
        ctx.data_mut(|data| data.insert_temp(timer, Instant::now() + Duration::from_secs(60)));
        for pressed in [true, false] {
            frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }

        ctx.data_mut(|data| data.insert_temp(timer, Instant::now() - Duration::from_secs(3)));
        frame(&mut app, vec![]);

        let request = app.current_read_request();
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], 0);
        assert_eq!(request["args"]["limit"], 24);
        assert_eq!(app.active_requests_offset, 0);
        assert_eq!(
            app.operations.len(),
            1,
            "due follow must not duplicate the click read"
        );
        assert_eq!(app.operations[0].label, "Active requests");
        assert!(!app.operations[0].mutating);
    }

    #[test]
    fn active_requests_auto_refresh_is_focused_idle_and_keeps_the_current_read_page() {
        let mut app = Desktop::ready_for_test();
        assert!(app.active_requests_follow, "follow live defaults on");
        app.auto_probe = false;
        app.install.root = PathBuf::from("/nonexistent-active-requests-refresh-test-installation");
        let ctx = egui::Context::default();
        let timer = egui::Id::unique("active_requests_auto_refresh");
        ctx.data_mut(|data| {
            data.insert_temp(timer, Instant::now() - Duration::from_secs(3));
        });
        let frame = |app: &mut Desktop, focused| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    focused,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };

        assert_ne!(app.current(), "Active requests");
        frame(&mut app, true);
        assert!(
            app.operations.is_empty(),
            "other views must not auto-refresh"
        );

        let (page, view) = view_destination("Active requests").unwrap();
        assert!(app.navigate(page, view));
        app.active_requests_offset = 24;
        frame(&mut app, false);
        assert!(app.operations.is_empty(), "unfocused refresh must pause");

        app.busy = Some("Existing read".into());
        frame(&mut app, true);
        assert!(app.operations.is_empty(), "refresh must wait while busy");

        app.busy = None;
        frame(&mut app, true);
        assert_eq!(app.operations.len(), 1);
        let operation = &app.operations[0];
        let request = app.current_read_request();
        assert!(!operation.mutating, "automatic refresh must stay read-only");
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Active requests");
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], 24);
        assert_eq!(request["args"]["limit"], 24);
        assert_eq!(operation.key, crate::request_operation_key(&request).0);

        let request_count = app.next_request_id;
        frame(&mut app, true);
        assert_eq!(
            app.next_request_id, request_count,
            "same interval must not dispatch another read"
        );
        assert!(
            app.operations.len() <= 1,
            "same interval must not leave duplicate reads pending"
        );
        assert!(app.deferred_read_refresh.is_none());

        let mut disabled = Desktop::ready_for_test();
        disabled.auto_probe = false;
        disabled.active_requests_follow = false;
        disabled.install.root =
            PathBuf::from("/nonexistent-active-requests-refresh-disabled-test-installation");
        let (page, view) = view_destination("Active requests").unwrap();
        assert!(disabled.navigate(page, view));
        let disabled_ctx = egui::Context::default();
        disabled_ctx.data_mut(|data| {
            data.insert_temp(timer, Instant::now() - Duration::from_secs(3));
        });
        crate::run_ui_frame(
            &disabled_ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| disabled.render_ui(ui),
        );
        assert!(
            disabled.operations.is_empty(),
            "disabled Follow live must pause refresh"
        );
    }

    #[test]
    fn due_active_requests_follow_precedes_due_generic_probe() {
        let mut app = Desktop::ready_for_test();
        app.install.root = PathBuf::from("/nonexistent-active-requests-priority-test-installation");
        app.service = Some(true);
        app.last_probe = Instant::now() - Duration::from_secs(31);
        let (page, view) = view_destination("Active requests").unwrap();
        assert!(app.navigate(page, view));

        let ctx = egui::Context::default();
        let timer = egui::Id::unique("active_requests_auto_refresh");
        ctx.data_mut(|data| {
            data.insert_temp(timer, Instant::now() - Duration::from_secs(3));
        });
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );

        assert_eq!(app.operations.len(), 1, "only one read should be submitted");
        assert_eq!(app.operations[0].label, "Active requests");
        assert!(!app.operations[0].mutating);
        let request = app.current_read_request();
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Active requests");
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], app.active_requests_offset);
        assert_eq!(request["args"]["limit"], 24);
    }

    #[test]
    fn restoring_stale_offline_overview_dispatches_one_read_without_focus_race() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = true;
        app.install.root = PathBuf::from("/nonexistent-window-wake-probe-test-installation");
        app.service = Some(false);
        app.last_probe = Instant::now() - Duration::from_secs(2);
        let (page, view) = view_destination("Overview").unwrap();
        assert!(app.navigate(page, view));

        let ctx = egui::Context::default();
        app.restore_main_window(&ctx);
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                focused: false,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );

        assert_eq!(app.operations.len(), 1, "restore should schedule one read");
        assert_eq!(app.operations[0].label, "Overview");
        assert!(!app.operations[0].mutating, "restore must remain read-only");
        let request = app.current_read_request();
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Overview");
        assert!(!app.window_wake_health_check_due);
        assert!(app.last_probe.elapsed() < Duration::from_secs(30));
    }
}
