use super::super::*;
use crate::drafts::NewPlanItem;

#[path = "i18n/coordination.rs"]
mod translations;

fn worktree_path_parts(path: &str) -> Vec<String> {
    let normalized = path.replace('\\', "/");
    if normalized == "—" {
        return Vec::new();
    }
    if let Some(unc) = normalized.strip_prefix("//") {
        let mut parts = unc.split('/').filter(|part| !part.is_empty());
        let Some(server) = parts.next() else {
            return vec!["//".into()];
        };
        let mut result = vec![format!("//{server}")];
        result.extend(parts.map(str::to_owned));
        return result;
    }

    let absolute = normalized.starts_with('/');
    let mut result: Vec<String> = normalized
        .split('/')
        .filter(|part| !part.is_empty())
        .map(str::to_owned)
        .collect();
    if absolute {
        result.insert(0, "/".into());
    }
    result
}

// Equal folded trailing components are contiguous in a reverse-component order.
// Only the two sorted neighbours can share a longest suffix with a given path.
fn worktree_path_suffix_lengths(paths: &[Vec<String>]) -> Vec<usize> {
    let mut order: Vec<_> = (0..paths.len()).collect();
    order.sort_unstable_by(|&left, &right| {
        let left = &paths[left];
        let right = &paths[right];
        for (a, b) in left.iter().rev().zip(right.iter().rev()) {
            let comparison = a.bytes().map(|byte| byte.to_ascii_lowercase())
                .cmp(b.bytes().map(|byte| byte.to_ascii_lowercase()));
            if comparison != std::cmp::Ordering::Equal {
                return comparison;
            }
        }
        left.len().cmp(&right.len())
    });
    let mut lengths: Vec<_> = paths.iter().map(|parts| 2.min(parts.len())).collect();
    for pair in order.windows(2) {
        let (left, right) = (pair[0], pair[1]);
        let shared = paths[left].iter().rev().zip(paths[right].iter().rev())
            .take_while(|(a, b)| a.eq_ignore_ascii_case(b)).count();
        let needed = shared + 1;
        lengths[left] = lengths[left].max(needed.min(paths[left].len()));
        lengths[right] = lengths[right].max(needed.min(paths[right].len()));
    }
    lengths
}

fn worktree_path_label(parts: &[String], suffix_len: usize) -> String {
    if parts.is_empty() {
        return "—".into();
    }
    let suffix = &parts[parts.len() - suffix_len..];
    if suffix.len() == 1 && suffix[0] == "/" {
        "/".into()
    } else if suffix.len() == 1 && suffix[0].ends_with(':') {
        format!("{}/", suffix[0])
    } else if suffix[0] == "/" {
        format!("/{}", suffix[1..].join(" / "))
    } else {
        suffix.join(" / ")
    }
}

fn coordination_column_widths(available: f32, shares: &[f32]) -> Vec<f32> {
    let gaps = 8.0 * shares.len().saturating_sub(1) as f32;
    let content = (available - gaps).max(0.0);
    shares.iter().map(|share| content * share).collect()
}

fn coordination_table_header(ui: &mut egui::Ui, locale: crate::settings::Locale, key: &'static str, width: f32) {
    let label = translations::text(locale, key);
    let response = ui.add_sized([width, 22.0], egui::Label::new(egui::RichText::new(label).strong()));
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), label));
}

fn coordination_table_cell(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    key: &'static str,
    value: &str,
    accessible_value: &str,
    width: f32,
    height: f32,
) -> egui::Response {
    // Keep unbroken identifiers on one line. The grid otherwise justifies
    // the prefix across the cell and wraps the suffix onto a second line.
    let response = ui.add_sized([width, height], egui::Label::new(value).truncate())
        .on_hover_text(accessible_value);
    response.widget_info(|| egui::WidgetInfo::labeled(
        egui::Role::Label,
        ui.is_enabled(),
        format!("{} · {accessible_value}", translations::text(locale, key)),
    ));
    response
}

fn coordination_path_button(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    heading: &'static str,
    label: &str,
    path: &str,
    enabled: bool,
    width: f32,
) -> egui::Response {
    let response = ui.add_enabled_ui(enabled, |ui| {
        ui.add_sized([width, 34.0], egui::Button::new(egui::RichText::new(label).strong()).wrap())
    }).inner.on_hover_text(path);
    response.widget_info(|| egui::WidgetInfo::labeled(
        egui::Role::Button,
        enabled,
        format!("{} · {label} · {path}", translations::text(locale, heading)),
    ));
    response
}

fn worktree_status(locale: crate::settings::Locale, status: &str) -> String {
    match status.to_ascii_lowercase().as_str() {
        "active" => translations::text(locale, "Active").into(),
        "ready" => translations::text(locale, "Ready").into(),
        "merged" => translations::text(locale, "Merged").into(),
        "removed" => translations::text(locale, "Removed").into(),
        "unknown" => translations::text(locale, "Unknown status").into(),
        _ => status.into(),
    }
}

fn compact_value(value: &str, max_chars: usize) -> String {
    let mut chars = value.chars();
    let prefix: String = chars.by_ref().take(max_chars).collect();
    if chars.next().is_some() { format!("{prefix}…") } else { prefix }
}

impl Desktop {
    pub(crate) fn plan_coordination_menu(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let id = egui::Id::unique(("plan_coordination", self.scope_id, self.view_id, &self.entity));
        let mut open = ui.data_mut(|d| d.get_temp::<bool>(id)).unwrap_or_default();
        if ui.toggle_value(&mut open, translations::text(self.locale, "Coordination")).changed() {
            ui.data_mut(|d| d.insert_temp(id, open));
        }
        if !open {
            return false;
        }
        ui.end_row();
        for label in ["File leases", "Semaphores", "Worktrees", "Session briefing",
            "Agent swarms", "Task blackboard"] {
            let Some((page, view)) = view_destination(label) else { continue };
            if ui.add_enabled(self.can_navigate(), egui::Button::new(
                localized_view_label(self.locale, label)
            )).clicked() && self.navigate(page, view) {
                ui.data_mut(|d| d.remove::<bool>(id));
                self.prepare_plan_coordination();
                if label != "Task blackboard" {
                    self.refresh(ctx);
                }
                return true;
            }
        }
        false
    }

    fn worktree_inventory_rows(&self, ui: &mut egui::Ui, rows: &[&Value]) -> Option<Value> {
        let paths: Vec<String> = rows.iter().map(|row| {
            let safe = inspector::sanitized_record(row);
            safe["worktree"].as_str().filter(|path| !path.trim().is_empty())
                .unwrap_or("—").to_owned()
        }).collect();
        let path_parts: Vec<Vec<String>> = paths.iter().map(|path| worktree_path_parts(path)).collect();
        let suffix_lengths = worktree_path_suffix_lengths(&path_parts);
        let compact = ui.available_width() < 650.0;
        let mut selected = None;

        if compact {
            ui.horizontal_wrapped(|ui| {
                ui.strong(translations::text(self.locale, "Worktree / branch"));
                ui.strong(translations::text(self.locale, "Status / lock / HEAD"));
            });
            for (index, &row) in rows.iter().enumerate() {
                let safe = inspector::sanitized_record(row);
                let field = |key: &str| safe[key].as_str().filter(|s| !s.trim().is_empty()).unwrap_or("—");
                let path = field("worktree");
                let path_label = worktree_path_label(&path_parts[index], suffix_lengths[index]);
                let branch = field("branch");
                let branch_short = compact_value(branch, 15);
                let status = worktree_status(self.locale, field("status"));
                let head = field("head");
                let head_display = if matches!(head.len(), 40 | 64) && head.bytes().all(|c| c == b'0') {
                    translations::text(self.locale, "No commit yet").to_owned()
                } else if head == "—" { "—".to_owned() } else { compact_value(head, 10) };
                let (lock, lock_detail) = match safe.get("locked") {
                    Some(value) if value.as_bool() == Some(false) => (translations::text(self.locale, "Unlocked"), None),
                    Some(value) if !value.is_null() => (translations::text(self.locale, "Locked"), Some(records::display(value))),
                    _ => ("—", None),
                };
                ui.horizontal(|ui| {
                    let width = ui.available_width();
                    let path_width = width * 0.54;
                    let branch_width = (width - path_width - 8.0).max(0.0);
                    if coordination_path_button(ui, self.locale, "Worktree", &path_label, path,
                        self.can_navigate(), path_width).clicked() {
                        selected = Some(row.clone());
                    }
                    coordination_table_cell(ui, self.locale, "Branch", &branch_short, branch,
                        branch_width, 34.0).on_hover_text(branch);
                });
                ui.horizontal(|ui| {
                    let width = ui.available_width();
                    let status_width = width * 0.34;
                    let lock_width = width * 0.25;
                    let head_width = (width - status_width - lock_width - 16.0).max(0.0);
                    coordination_table_cell(ui, self.locale, "Status", &status, &status, status_width, 22.0);
                    let lock_response = coordination_table_cell(ui, self.locale, "Lock", lock, lock, lock_width, 22.0);
                    if let Some(detail) = lock_detail { lock_response.on_hover_text(detail); }
                    let head_response = coordination_table_cell(ui, self.locale, "HEAD", &head_display, &head_display, head_width, 22.0);
                    if head != "—" { head_response.on_hover_text(head); }
                });
                if index + 1 < rows.len() { ui.separator(); }
            }
            return selected;
        }

        let widths = coordination_column_widths(ui.available_width(), &[0.26, 0.24, 0.15, 0.12, 0.23]);
        egui::Grid::new("coordination-worktree-table").num_columns(5).spacing([8.0, 3.0]).striped(true).show(ui, |ui| {
            for (key, width) in ["Worktree", "Branch", "Status", "Lock", "HEAD"].into_iter().zip(&widths) {
                coordination_table_header(ui, self.locale, key, *width);
            }
            ui.end_row();
            for (index, &row) in rows.iter().enumerate() {
                let safe = inspector::sanitized_record(row);
                let field = |key: &str| safe[key].as_str().filter(|s| !s.trim().is_empty()).unwrap_or("—");
                let path = field("worktree");
                let label = worktree_path_label(&path_parts[index], suffix_lengths[index]);
                if coordination_path_button(ui, self.locale, "Worktree", &label, path,
                    self.can_navigate(), widths[0]).clicked() {
                    selected = Some(row.clone());
                }
                coordination_table_cell(ui, self.locale, "Branch", field("branch"), field("branch"), widths[1], 34.0);
                let status = worktree_status(self.locale, field("status"));
                coordination_table_cell(ui, self.locale, "Status", &status, &status, widths[2], 34.0);
                let (lock, lock_detail) = match safe.get("locked") {
                    Some(value) if value.as_bool() == Some(false) => (translations::text(self.locale, "Unlocked"), None),
                    Some(value) if !value.is_null() => (translations::text(self.locale, "Locked"), Some(records::display(value))),
                    _ => ("—", None),
                };
                let lock_response = coordination_table_cell(ui, self.locale, "Lock", lock, lock, widths[3], 34.0);
                if let Some(detail) = lock_detail { lock_response.on_hover_text(detail); }
                let head = field("head");
                let head_display = if matches!(head.len(), 40 | 64) && head.bytes().all(|c| c == b'0') {
                    translations::text(self.locale, "No commit yet").to_owned()
                } else if head == "—" { "—".to_owned() } else { head.chars().take(12).collect() };
                let head_response = coordination_table_cell(ui, self.locale, "HEAD", &head_display, &head_display, widths[4], 34.0);
                if head != "—" { head_response.on_hover_text(head); }
                ui.end_row();
            }
        });
        selected
    }

    fn file_lease_inventory_rows(&self, ui: &mut egui::Ui, rows: &[&Value]) -> Option<Value> {
        let paths: Vec<String> = rows.iter().map(|row| {
            let safe = inspector::sanitized_record(row);
            safe["path"].as_str().filter(|path| !path.trim().is_empty())
                .unwrap_or("—").to_owned()
        }).collect();
        let path_parts: Vec<Vec<String>> = paths.iter().map(|path| worktree_path_parts(path)).collect();
        let suffix_lengths = worktree_path_suffix_lengths(&path_parts);
        let compact = ui.available_width() < 650.0;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .ok().map(|duration| duration.as_secs_f64());
        let mut selected = None;

        if compact {
            ui.horizontal_wrapped(|ui| {
                ui.strong(translations::text(self.locale, "Path / Lease ID"));
                ui.strong(translations::text(self.locale, "Owner / Purpose / Expires"));
            });
            for (index, &row) in rows.iter().enumerate() {
                let safe = inspector::sanitized_record(row);
                let field = |key: &str| safe[key].as_str().filter(|s| !s.trim().is_empty()).unwrap_or("—");
                let path = field("path");
                let identity = if path == "—" { field("lease_id").to_owned() } else { worktree_path_label(&path_parts[index], suffix_lengths[index]) };
                let lease_id = field("lease_id");
                let purpose = field("purpose");
                let owner = field("owner");
                let expires = records::localized_relative_time(self.locale, "expires_at", &safe["expires_at"], now)
                    .unwrap_or_else(|| "—".into());
                ui.horizontal(|ui| {
                    let width = ui.available_width();
                    let path_width = width * 0.54;
                    let lease_width = (width - path_width - 8.0).max(0.0);
                    let heading = if path == "—" { "Lease ID" } else { "Path" };
                    if coordination_path_button(ui, self.locale, heading, &identity, path,
                        self.can_navigate(), path_width).clicked() {
                        selected = Some(row.clone());
                    }
                    coordination_table_cell(ui, self.locale, "Lease ID", lease_id, lease_id, lease_width, 34.0);
                });
                ui.horizontal(|ui| {
                    let width = ui.available_width();
                    let owner_width = width * 0.32;
                    let purpose_width = width * 0.35;
                    let expires_width = (width - owner_width - purpose_width - 16.0).max(0.0);
                    coordination_table_cell(ui, self.locale, "Lease holder", owner, owner, owner_width, 22.0);
                    coordination_table_cell(ui, self.locale, "Purpose", purpose, purpose, purpose_width, 22.0);
                    coordination_table_cell(ui, self.locale, "Expires", &expires, &expires, expires_width, 22.0);
                });
                if index + 1 < rows.len() { ui.separator(); }
            }
            return selected;
        }

        let widths = coordination_column_widths(ui.available_width(), &[0.28, 0.18, 0.19, 0.17, 0.18]);
        egui::Grid::new("coordination-file-lease-table").num_columns(5).spacing([8.0, 3.0]).striped(true).show(ui, |ui| {
            for (key, width) in ["Path", "Lease ID", "Lease holder", "Purpose", "Expires"].into_iter().zip(&widths) {
                coordination_table_header(ui, self.locale, key, *width);
            }
            ui.end_row();
            for (index, &row) in rows.iter().enumerate() {
                let safe = inspector::sanitized_record(row);
                let field = |key: &str| safe[key].as_str().filter(|s| !s.trim().is_empty()).unwrap_or("—");
                let path = field("path");
                let identity = if path == "—" { field("lease_id").to_owned() } else { worktree_path_label(&path_parts[index], suffix_lengths[index]) };
                let heading = if path == "—" { "Lease ID" } else { "Path" };
                if coordination_path_button(ui, self.locale, heading, &identity, path,
                    self.can_navigate(), widths[0]).clicked() {
                    selected = Some(row.clone());
                }
                coordination_table_cell(ui, self.locale, "Lease ID", field("lease_id"), field("lease_id"), widths[1], 34.0);
                coordination_table_cell(ui, self.locale, "Lease holder", field("owner"), field("owner"), widths[2], 34.0);
                coordination_table_cell(ui, self.locale, "Purpose", field("purpose"), field("purpose"), widths[3], 34.0);
                let expires = records::localized_relative_time(self.locale, "expires_at", &safe["expires_at"], now)
                    .unwrap_or_else(|| "—".into());
                coordination_table_cell(ui, self.locale, "Expires", &expires, &expires, widths[4], 34.0);
                ui.end_row();
            }
        });
        selected
    }

    pub(crate) fn coordination_rows(&self, ui: &mut egui::Ui, rows: &[&Value]) -> Option<Value> {
        match self.current() {
            "Worktrees" => return self.worktree_inventory_rows(ui, rows),
            "File leases" => return self.file_lease_inventory_rows(ui, rows),
            _ => {}
        }
        let mut selected = None;
        for (index, &row) in rows.iter().enumerate() {
            let safe = inspector::sanitized_record(row);
            let field = |key: &str| safe[key].as_str().filter(|s| !s.trim().is_empty()).unwrap_or("—");
            theme::card(ui).inner_margin(12).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.push_id((index, field("name")), |ui| {
                if ui.add_enabled(self.can_navigate(), egui::Button::new(
                    egui::RichText::new(field("name")).strong()).wrap()).clicked() {
                    selected = Some(row.clone());
                }
                let count = |key: &str| safe[key].as_u64().map(|n| n.to_string())
                    .unwrap_or_else(|| "—".into());
                ui.horizontal_wrapped(|ui| {
                    ui.label(format!("{} {} / {}", translations::text(self.locale, "Occupied"),
                        count("active_count"), count("capacity")));
                    ui.small(format!("{} {}", translations::text(self.locale, "Waiting"),
                        count("queue_length")));
                });
                if let (Some(used), Some(capacity)) = (safe["active_count"].as_u64(), safe["capacity"].as_u64()) {
                    if capacity > 0 {
                        let tint = if used >= capacity { ui.visuals().warn_fg_color } else { theme::accent(ui) };
                        theme::meter(ui, used as f32 / capacity as f32, None, ui.available_width(), tint);
                    }
                }
                if let Some(holders) = safe["active_holders"].as_array() {
                    let names: Vec<_> = holders.iter().filter_map(|h| h["owner"].as_str())
                        .filter(|s| !s.trim().is_empty()).take(3).collect();
                    if !names.is_empty() {
                        ui.small(format!("{} · {}{}", translations::text(self.locale, "Slot holders"),
                            names.join(", "), if holders.len() > names.len() { " …" } else { "" }));
                    }
                }
            });
            });
        }
        selected
    }
    pub(crate) fn apply_plan_chart_filter(&mut self, ctx: &egui::Context, state: String) {
        self.plan_lifecycle = state;
        self.plan_offset = 0;
        self.plan_page_offsets = vec![0];
        self.clear_response();
        self.refresh(ctx);
    }

    pub(crate) fn plan_inventory_rows(
        &self,
        ui: &mut egui::Ui,
        rows: &[&Value],
        lifecycle_choice: &mut Option<String>,
    ) -> Option<Value> {
        let mut title_counts = std::collections::HashMap::new();
        let displayed: Vec<_> = rows.iter().map(|row| inspector::sanitized_record(row)).collect();
        for display in &displayed {
            if let Some(title) = display["title"].as_str() {
                *title_counts.entry(title.trim()).or_insert(0usize) += 1;
            }
        }
        // Only summarize this filtered page. A plan's lifecycle says nothing
        // about what fraction of its tasks have been verified.
        if rows.len() > 1 {
            let mut counts = std::collections::BTreeMap::new();
            for row in rows {
                let state = row["lifecycle"].as_str().unwrap_or_default();
                let key = if lifecycle_label(state) == "Unknown lifecycle" { "" } else { state };
                *counts.entry(key).or_insert(0_u64) += 1;
            }
            if counts.len() > 1 {
                let parts: Vec<_> = counts.iter().map(|(state, &n)| {
                    let key = lifecycle_label(state);
                    (translations::text(self.locale, key), n, plan_lifecycle_color(ui, key))
                }).collect();
                // Never overwrite a pending choice or submit an unrecognized lifecycle.
                let can_filter = !counts.contains_key("")
                    && !self.repo.trim().is_empty()
                    && self.can_edit_context()
                    && !self.current_read_is_pending()
                    && self.plan_query == self.plan_request_query
                    && self.plan_lifecycle == self.plan_request_lifecycle
                    && self.plan_limit == self.plan_request_limit;
                if let Some(state) = theme::distribution(ui, &parts, can_filter)
                    .and_then(|index| counts.keys().nth(index))
                {
                    *lifecycle_choice = Some((*state).to_owned());
                    return None;
                }
            }
        }
        let mut selected = None;
        for (&row, display) in rows.iter().zip(&displayed) {
            let id = records::selection_id("Plans", row).unwrap_or("");
            let title = display["title"].as_str().map(str::trim).filter(|s| !s.is_empty())
                .unwrap_or_else(|| if id.is_empty() {
                    translations::text(self.locale, "Plan title")
                } else { id });
            let title = if title_counts.get(title).copied().unwrap_or_default() > 1 {
                format!("{title} · {id}")
            } else {
                title.to_owned()
            };
            let lifecycle = lifecycle_label(row["lifecycle"].as_str().unwrap_or_default());
            let width = ui.available_width();
            ui.push_id(id, |ui| {
                ui.horizontal_wrapped(|ui| {
                    let title_width = if width >= 600.0 { width - 262.0 } else { width };
                    let response = ui.allocate_ui_with_layout(
                        egui::vec2(title_width, 36.0),
                        egui::Layout::top_down(egui::Align::Min),
                        |ui| {
                            ui.set_width(title_width);
                            ui.spacing_mut().button_padding.x = 14.0;
                            ui.add_enabled(
                                self.can_edit_context() && !id.is_empty(),
                                egui::Button::selectable(!id.is_empty() && self.entity == id, ())
                                    .left_text(egui::RichText::new(title).strong())
                                    .min_size(egui::vec2(title_width, 36.0))
                                    .wrap(),
                            )
                        },
                    ).inner.on_hover_text(id);
                    if response.enabled() && title_width > 100.0 {
                        let color = if response.hovered() || response.has_focus() {
                            theme::accent(ui)
                        } else {
                            theme::muted(ui)
                        };
                        let tip = response.rect.right_center() - egui::vec2(4.0, 0.0);
                        ui.painter().add(egui::Shape::line(vec![
                            tip - egui::vec2(4.0, 4.0), tip, tip + egui::vec2(-4.0, 4.0),
                        ], egui::Stroke::new(1.5, color)));
                    }
                    self.restore_record_row_focus(ui, &response, "Plans", row);
                    if response.clicked() {
                        selected = Some(row.clone());
                    }
                    let status = translations::text(self.locale, lifecycle);
                    let color = plan_lifecycle_color(ui, lifecycle);
                    ui.allocate_ui_with_layout(
                        egui::vec2(115.0_f32.min(width), 36.0),
                        egui::Layout::left_to_right(egui::Align::Center),
                        |ui| {
                            ui.set_min_width(115.0_f32.min(width));
                            theme::badge(ui, status, color);
                        },
                    );
                    let count = row["task_count"].as_u64().map(|n| n.to_string())
                        .unwrap_or_else(|| "—".into());
                    ui.small(translations::text(self.locale, "Tasks in plan: {}").replace("{}", &count));
                });
            });
        }
        selected
    }
}

fn plan_lifecycle_color(ui: &egui::Ui, key: &str) -> egui::Color32 {
    match key {
        "Active" => theme::series_color(ui, 2),
        "Completed" => theme::status_color(ui, Some(true)),
        "Draft" => theme::accent(ui),
        "Paused" | "Cancelled" => ui.visuals().warn_fg_color,
        _ => theme::muted(ui),
    }
}

fn lifecycle_label(value: &str) -> &'static str {
    match value {
        "draft" => "Draft",
        "active" => "Active",
        "paused" => "Paused",
        "completed" => "Completed",
        "archived" => "Archived",
        "cancelled" => "Cancelled",
        _ => "Unknown lifecycle",
    }
}

fn plan_status_label(value: &str) -> &'static str {
    match value {
        "planned" => "Planned",
        "ready" => "Ready",
        "in_progress" => "In progress",
        "blocked" => "Blocked",
        "source_ready" => "Source ready",
        "done" | "completed" => "Completed",
        "cancelled" => "Cancelled",
        _ => "Unknown status",
    }
}

fn reported_plan_progress(plan: &Value, locale: crate::settings::Locale) -> (String, Option<f32>) {
    let Some(tasks) = plan["tasks"].as_object() else {
        return (translations::text(locale, "Progress not reported.").into(), None);
    };
    if tasks.is_empty() {
        return (translations::text(locale, "No tasks in this plan.").into(), None);
    }

    let mut completed = 0usize;
    for task in tasks.values() {
        let status = task["work_status"].as_str().unwrap_or_default();
        if plan_status_label(status) == "Unknown status" {
            return (translations::text(locale, "Progress cannot be calculated from the reported task statuses.").into(), None);
        }
        completed += usize::from(matches!(status, "done" | "completed"));
    }
    let label = translations::text(locale, "Progress: {done} of {total} tasks complete.")
        .replace("{done}", &completed.to_string())
        .replace("{total}", &tasks.len().to_string());
    (label, Some(completed as f32 / tasks.len() as f32))
}

fn selected_plan_response<'a>(
    detail: Option<&'a Value>,
    selected_id: &str,
    selected_task: &str,
    revision: &str,
) -> Option<&'a Value> {
    detail
        .filter(|_| !selected_id.is_empty() && selected_task.is_empty() && !revision.trim().is_empty())
        .filter(|plan| {
            plan["id"].as_str() == Some(selected_id)
                && plan["plan_id"].as_str() == Some(selected_id)
                && plan["tasks"].is_object()
        })
}

fn plan_observation_can_replace_draft(
    observed: Option<&PlanDraft>,
    selected_plan: &str,
    selected_task: &str,
    current_revision: &str,
    locale: crate::settings::Locale,
) -> bool {
    if selected_plan.is_empty() || current_revision.trim().is_empty() {
        return false;
    }
    observed.is_some_and(|draft| {
        let title = draft.edited.get("title").and_then(Value::as_str);
        draft.matches(selected_plan, selected_task, current_revision)
            && draft.patch().is_empty()
            && title.is_some_and(|title| {
                !title.trim().is_empty()
                    && title.chars().count() <= if selected_task.is_empty() { 160 } else { 240 }
            })
            && draft.validation_error(locale).is_none()
    })
}

fn plan_task_context(draft: &PlanDraft, locale: crate::settings::Locale) -> String {
    let title = draft.display_title(locale);
    if draft.plan_title.is_empty() {
        title.to_owned()
    } else {
        format!("{} {title}", translations::text(locale, "In"))
    }
}

fn new_plan_identity(prefix: &str) -> String {
    static NEXT_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let sequence = NEXT_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    format!("{prefix}_desktop_{timestamp:x}_{sequence:x}")
}

const PLAN_TASK_CRITERIA_LIMIT: usize = 12_000;

fn plan_task_criteria_fits(criteria: &str) -> bool {
    criteria.chars().count() <= PLAN_TASK_CRITERIA_LIMIT
}

fn create_plan_request(root: &str, id: &str, form: &NewPlanItem) -> Value {
    request(
        "plan_create",
        json!({"root": root, "id": id,
        "title": form.title.trim(), "description": form.description, "confirmed": true}),
    )
}

fn add_plan_task_request(
    root: &str,
    plan_id: &str,
    revision: &str,
    id: &str,
    form: &NewPlanItem,
) -> Value {
    request(
        "plan_task_create",
        json!({"root": root, "id": plan_id,
        "revision": revision, "task_id": id, "title": form.title.trim(),
        "description": form.description, "criteria": form.criteria, "confirmed": true}),
    )
}

impl NewPlanItem {
    fn render(&mut self, ui: &mut egui::Ui, task: bool, locale: crate::settings::Locale) {
        let label = ui.label(translations::text(
            locale,
            if task { "Task title" } else { "Plan title" },
        ));
        ui.add(
            egui::TextEdit::singleline(&mut self.title)
                .hint_text(if task {
                    translations::text(locale, "What needs to be delivered?")
                } else {
                    translations::text(locale, "What outcome are you planning?")
                })
                .char_limit(if task { 240 } else { 160 })
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
        let label = ui.label(translations::text(locale, "Description"));
        ui.add(
            egui::TextEdit::multiline(&mut self.description)
                .char_limit(16_000)
                .desired_rows(3)
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
        if task {
            let label = ui.label(translations::text(
                locale,
                "Acceptance criteria · evidence type and result",
            ));
            ui.add(
                egui::TextEdit::multiline(&mut self.criteria)
                    .char_limit(PLAN_TASK_CRITERIA_LIMIT)
                    .desired_rows(3)
                    .hint_text(translations::text(
                        locale,
                        "source_review: Review the implementation\ntest: Targeted tests pass",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.small(translations::text(locale, "Use source_review:, test:, or benchmark: on each line to prepare the task for verified execution."));
        }
    }
}

impl Desktop {
    pub(crate) fn plan_review_action(&mut self, ui: &mut egui::Ui) {
        if !matches!(self.current(), "Plans" | "Plan board") {
            return;
        }
        let Some(draft) = self
            .plan_draft
            .as_ref()
            .filter(|draft| draft.plan_id == self.entity && draft.task_id == self.plan_task)
        else {
            return;
        };
        let mut changes = draft.patch();
        let enabled = self.can_edit_context()
            && !self.repo.trim().is_empty()
            && !changes.is_empty()
            && !self.revision.is_empty()
            && draft.revision == self.revision
            && draft.validation_error(self.locale).is_none();
        if !ui
            .add_enabled_ui(enabled, |ui| {
                theme::primary_button(ui, translations::text(self.locale, "Review changes"))
            })
            .inner
            .on_disabled_hover_text(translations::text(
                self.locale,
                "Edit a plan or task with a current revision to review its changes.",
            ))
            .clicked()
        {
            return;
        }
        let (title, op) = if draft.task_id.is_empty() {
            (
                translations::text(self.locale, "Update plan"),
                "plan_update",
            )
        } else {
            (
                translations::text(self.locale, "Edit plan task"),
                "plan_task_edit",
            )
        };
        changes.insert("root".into(), json!(self.repo));
        changes.insert("id".into(), json!(draft.plan_id));
        changes.insert("task_id".into(), json!(draft.task_id));
        changes.insert("revision".into(), json!(draft.revision));
        changes.insert("confirmed".into(), json!(true));
        self.confirm(title, request(op, Value::Object(changes)));
    }

    pub(super) fn coordination(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if matches!(self.current(), "Semaphores" | "File leases" | "Worktrees") {
            let id = egui::Id::unique(("coordination_controls", self.scope_id, self.current(), &self.repo));
            let mut open = ui.data_mut(|d| d.get_temp::<bool>(id)).unwrap_or_default();
            let label = match self.current() {
                "Semaphores" => "Manage reservations",
                "Worktrees" => "Manage worktrees",
                _ => "Manage file leases",
            };
            if ui.selectable_label(open, translations::text(self.locale, label)).clicked() {
                open = !open;
                ui.data_mut(|d| d.insert_temp(id, open));
            }
            if !open {
                return;
            }
        }
        if self.current() == "Semaphores" {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Coordinate capacity"),
                translations::text(
                    self.locale,
                    "Inspect or release a recorded lease, or reserve available slots.",
                ),
            );
            let label = ui.label(translations::text(self.locale, "Semaphore name"));
            ui.text_edit_singleline(&mut self.semaphore)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Exact owner ID"));
            ui.text_edit_singleline(&mut self.lease_owner)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Lease ID (release only)"));
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Capacity (slots, 1–100)"));
            ui.add(egui::DragValue::new(&mut self.capacity).range(1..=100))
                .labelled_by(label.id);
            let label = ui.label(translations::text(
                self.locale,
                "Lease TTL (seconds, 1–3600)",
            ));
            ui.add(egui::DragValue::new(&mut self.semaphore_ttl_seconds).range(1..=3600))
                .labelled_by(label.id);
            let label = ui.label(translations::text(
                self.locale,
                "Wait timeout (seconds, 0–600)",
            ));
            ui.add(egui::DragValue::new(&mut self.semaphore_timeout).range(0..=600))
                .labelled_by(label.id);
            ui.horizontal(|ui| {
                for (title, op) in [
                    (
                        translations::text(self.locale, "Acquire"),
                        "semaphore_acquire",
                    ),
                    (
                        translations::text(self.locale, "Release"),
                        "semaphore_release",
                    ),
                ] {
                    let ready = !self.semaphore.trim().is_empty()
                        && !self.lease_owner.trim().is_empty()
                        && (op == "semaphore_acquire" || !self.entity.trim().is_empty());
                    if ui.add_enabled(ready, egui::Button::new(title)).clicked() {
                        let payload = if op == "semaphore_acquire" {
                            semaphore_acquire_request(
                                &self.semaphore,
                                &self.lease_owner,
                                self.capacity,
                                self.semaphore_ttl_seconds,
                                self.semaphore_timeout,
                            )
                        } else {
                            request(
                                op,
                                json!({"name": self.semaphore, "id": self.entity,
                                "owner": self.lease_owner, "confirmed": true}),
                            )
                        };
                        self.confirm(title, payload);
                    }
                }
            });
            return;
        }
        if self.current() == "File leases" {
            theme::section_heading(
                ui,
                translations::text(self.locale, "File lease"),
                translations::text(
                    self.locale,
                    "Use the recorded lease and writer to release ownership.",
                ),
            );
            let label = ui.label(translations::text(self.locale, "Lease ID"));
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Exact writer owner"));
            ui.text_edit_singleline(&mut self.lease_owner)
                .labelled_by(label.id);
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty()
                        && !self.entity.trim().is_empty()
                        && !self.lease_owner.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Release lease")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Release observed file lease"),
                    request(
                        "lease_release",
                        json!({"root": self.repo,
                    "id": self.entity, "owner": self.lease_owner, "confirmed": true}),
                    ),
                );
            }
            return;
        }
        if self.current() == "Worktrees" {
            self.worktrees(ui);
            return;
        }
        if self.current() == "Session briefing" {
            ui.small(translations::text(
                self.locale,
                "Refresh to see this project's plans, active tasks and next steps.",
            ));
            return;
        }
        ui.small(translations::text(self.locale, "Plan scope: {}").replace(
            "{}",
            if self.repo.trim().is_empty() {
                translations::text(self.locale, "select a repository root")
            } else {
                self.repo.trim()
            },
        ));
        let composer_id = egui::Id::unique(("plan_composer", self.scope_id, &self.entity));
        let mut composer = ui
            .data_mut(|data| data.get_temp::<u8>(composer_id))
            .unwrap_or_default();
        if self.drafts.open_new_plan {
            composer = 1;
        }
        if self.drafts.open_new_task {
            composer = 2;
        }
        ui.horizontal_wrapped(|ui| {
            let plans = self.current() == "Plans";
            let label = ui.label(if plans {
                translations::text(self.locale, "Find plans")
            } else {
                translations::text(self.locale, "Find board items")
            });
            let search = ui
                .add(
                    egui::TextEdit::singleline(&mut self.plan_query).hint_text(if plans {
                        translations::text(self.locale, "Plan title or ID…")
                    } else {
                        translations::text(self.locale, "Plan or task…")
                    }),
                )
                .labelled_by(label.id);
            let submit_search =
                search.lost_focus() && ui.input(|input| input.key_pressed(egui::Key::Enter));
            if plans {
                if ui.available_rect_before_wrap().width() < 245.0 {
                    ui.end_row();
                }
                let lifecycle_name = ui.label(translations::text(self.locale, "Plan lifecycle"));
                egui::ComboBox::from_id_salt(("plan_lifecycle", self.scope_id))
                    .selected_text(if self.plan_lifecycle.is_empty() {
                        translations::text(self.locale, "All lifecycles")
                    } else {
                        translations::text(self.locale, lifecycle_label(&self.plan_lifecycle))
                    })
                    .show_ui(ui, |ui| {
                        for lifecycle in [
                            "",
                            "draft",
                            "active",
                            "paused",
                            "completed",
                            "archived",
                            "cancelled",
                        ] {
                            ui.selectable_value(
                                &mut self.plan_lifecycle,
                                lifecycle.into(),
                                if lifecycle.is_empty() {
                                    translations::text(self.locale, "All lifecycles")
                                } else {
                                    translations::text(self.locale, lifecycle_label(lifecycle))
                                },
                            );
                        }
                    })
                    .response
                    .labelled_by(lifecycle_name.id);
                if ui.available_rect_before_wrap().width() < 225.0 {
                    ui.end_row();
                }
                let limit_label = ui.label(translations::text(self.locale, "Plan limit"));
                egui::ComboBox::from_id_salt(("plan_limit", self.scope_id))
                    .selected_text(if self.locale == crate::settings::Locale::Czech {
                        format!("{} plánů", self.plan_limit)
                    } else {
                        format!("{} plans", self.plan_limit)
                    })
                    .show_ui(ui, |ui| {
                        for limit in [25, 100, 250] {
                            ui.selectable_value(
                                &mut self.plan_limit,
                                limit,
                                if self.locale == crate::settings::Locale::Czech {
                                    format!("{limit} plánů")
                                } else {
                                    format!("{limit} plans")
                                },
                            );
                        }
                    })
                    .response
                    .labelled_by(limit_label.id);
                if ui
                    .add(
                        egui::Button::new(translations::text(self.locale, "Create a plan"))
                            .selected(composer == 1),
                    )
                    .clicked()
                {
                    composer = if composer == 1 { 0 } else { 1 };
                    ui.data_mut(|data| data.insert_temp(composer_id, composer));
                }
            } else {
                ui.label(if self.board_plan_filter.is_empty() {
                    translations::text(self.locale, "Showing all current plans.")
                } else {
                    translations::text(self.locale, "Showing the selected plan.")
                });
                if !self.board_plan_filter.is_empty()
                    && ui
                        .button(translations::text(self.locale, "Show all plans"))
                        .clicked()
                {
                    self.board_plan_filter.clear();
                    self.clear_response();
                    self.refresh(ctx);
                }
            }
            let apply = ui
                .add_enabled(
                    !self.repo.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Apply plan filters")),
                )
                .clicked();
            let reset = plans
                && (!self.plan_query.is_empty() || !self.plan_lifecycle.is_empty()
                    || !self.plan_request_query.is_empty() || !self.plan_request_lifecycle.is_empty()
                    || !self.filter.is_empty())
                && ui.button(translations::text(self.locale, "Clear plan filters")).clicked();
            if reset {
                self.plan_query.clear();
                self.plan_lifecycle.clear();
                self.filter.clear();
            }
            if !self.repo.trim().is_empty() && (apply || submit_search || reset) {
                if plans {
                    self.plan_offset = 0;
                    self.plan_page_offsets = vec![0];
                }
                self.clear_response();
                self.refresh(ctx);
            }
        });
        if self.current() == "Plans" {
            let snapshot = self
                .snapshot
                .as_ref()
                .filter(|snapshot| self.snapshot_view == "Plans" && snapshot["success"] == true);
            if let Some(snapshot) = snapshot {
                let offset = snapshot["offset"].as_i64().filter(|offset| *offset >= 0);
                if let Some(offset) = offset {
                    if let Some(rows) = snapshot["plans"].as_array() {
                        if rows.is_empty() {
                            ui.label(translations::text(self.locale, if offset > 0 {
                                "No plans on this page."
                            } else if self.plan_request_query.is_empty() && self.plan_request_lifecycle.is_empty() {
                                "No plans returned for this project."
                            } else {
                                "No plans returned for these filters."
                            }));
                        } else if offset > 0 || snapshot["has_more"] == true {
                            let first = offset.saturating_add(1);
                            let last = offset.saturating_add(rows.len() as i64);
                            ui.small(if self.locale == crate::settings::Locale::Czech {
                                format!("Plány {first}–{last}")
                            } else {
                                format!("Plans {first}–{last}")
                            });
                        }
                    }
                } else {
                    ui.small(translations::text(
                        self.locale,
                        "Plan position unavailable; refresh before paging.",
                    ));
                }
                match (
                    snapshot["partial"].as_bool(),
                    snapshot["complete"].as_bool(),
                    snapshot["truncated"].as_bool(),
                ) {
                    (Some(true), _, _) | (_, Some(false), _) | (_, _, Some(true)) => {
                        ui.small(translations::text(
                            self.locale,
                            "Partial plan results; the complete matching list is not shown.",
                        ));
                    }
                    (_, Some(true), _) => {}
                    _ => {
                        ui.small(translations::text(
                            self.locale,
                            "Plan-list completeness was not reported.",
                        ));
                    }
                }

                let current_offset = offset.filter(|offset| {
                    *offset == self.plan_offset
                        && self.plan_query == self.plan_request_query
                        && self.plan_lifecycle == self.plan_request_lifecycle
                        && self.plan_limit == self.plan_request_limit
                });
                let previous_offset = current_offset.and_then(|offset| {
                    (self.plan_page_offsets.last() == Some(&offset)
                        && self.plan_page_offsets.len() > 1)
                        .then(|| self.plan_page_offsets[self.plan_page_offsets.len() - 2])
                });
                let next_offset = current_offset.and_then(|offset| {
                    (snapshot["has_more"] == true)
                        .then(|| snapshot["next_offset"].as_i64())
                        .flatten()
                        .filter(|next| *next > offset && !self.plan_page_offsets.contains(next))
                });
                let mut target = None;
                if previous_offset.is_some() || snapshot["has_more"] == true {
                    ui.horizontal_wrapped(|ui| {
                        if ui
                            .add_enabled(
                                previous_offset.is_some(),
                                egui::Button::new(translations::text(self.locale, "Previous plans")),
                            )
                            .clicked()
                        {
                            target = previous_offset;
                        }
                        if ui
                            .add_enabled(
                                next_offset.is_some(),
                                egui::Button::new(translations::text(self.locale, "Next plans")),
                            )
                            .clicked()
                        {
                            target = next_offset;
                        }
                        if snapshot["has_more"] == true && next_offset.is_none() {
                            ui.small(translations::text(
                                self.locale,
                                "More plans reported, but no usable continuation cursor is available.",
                            ));
                        }
                    });

                }
                if let (Some(offset), Some(target)) = (current_offset, target) {
                    if Some(target) == previous_offset {
                        self.plan_page_offsets.pop();
                    } else {
                        if self.plan_page_offsets.last() != Some(&offset) {
                            self.plan_page_offsets.clear();
                            self.plan_page_offsets.push(offset);
                        }
                        self.plan_page_offsets.push(target);
                    }
                    self.plan_offset = target;
                    self.refresh(ctx);
                }
            }
        }
        if let Some(draft) = self
            .plan_draft
            .as_ref()
            .filter(|draft| draft.plan_id == self.entity && draft.task_id == self.plan_task)
        {
            ui.strong(
                draft
                    .edited
                    .get("title")
                    .and_then(Value::as_str)
                    .unwrap_or(translations::text(self.locale, "Selected item")),
            );
            if !draft.task_id.is_empty() {
                ui.small(plan_task_context(draft, self.locale));
                if let Some(status) = draft.original.get("work_status").and_then(Value::as_str) {
                    ui.small(format!(
                        "{}: {}",
                        translations::text(self.locale, "Work status"),
                        translations::text(self.locale, plan_status_label(status))
                    ));
                } else {
                    ui.small(translations::text(self.locale, "Work status not reported"));
                }
                for (field, label) in [("next_action", "Next action"), ("blocker", "Blocker")] {
                    if let Some(value) = draft
                        .edited
                        .get(field)
                        .and_then(Value::as_str)
                        .map(str::trim)
                        .filter(|value| !value.is_empty())
                    {
                        ui.small(format!(
                            "{}: {value}",
                            translations::text(self.locale, label)
                        ));
                    }
                }
            }
        } else if !self.entity.is_empty() {
            ui.small(translations::text(
                self.locale,
                "Load the selected item to edit its details and use its current revision.",
            ));
        }
        if self.current() == "Plans" && !self.entity.is_empty() {
            self.selected_plan_overview(ui);
        }
        if !self.entity.is_empty() {
            self.selected_plan_actions(ui, ctx);
        }
        self.plan_editor_controls(ui, ctx);
    }

    fn selected_plan_overview(&self, ui: &mut egui::Ui) {
        let Some(plan) = selected_plan_response(
            self.record_detail.as_ref(),
            &self.entity,
            &self.plan_task,
            &self.revision,
        ) else {
            ui.small(translations::text(self.locale, "Plan details are not loaded for this selection."));
            return;
        };
        self.render_plan_overview(ui, plan, true);
    }

    pub(crate) fn render_verified_plan_detail(&self, ui: &mut egui::Ui, record: &Value) {
        if self.current() != "Plans" {
            return;
        }
        let Some(plan) = selected_plan_response(
            Some(record),
            &self.entity,
            &self.plan_task,
            &self.revision,
        ) else {
            return;
        };
        self.render_plan_overview(ui, plan, false);
    }

    fn render_plan_overview(&self, ui: &mut egui::Ui, plan: &Value, show_title: bool) {
        // The record header already shows the plan title and lifecycle.
        if !show_title && plan["tasks"].as_object().is_some_and(|tasks| tasks.is_empty()) {
            ui.label(reported_plan_progress(plan, self.locale).0);
            return;
        }
        theme::card(ui).show(ui, |ui| {
            if show_title {
                ui.strong(plan["title"].as_str().filter(|s| !s.trim().is_empty())
                    .unwrap_or(translations::text(self.locale, "Selected plan")));
            }
            let lifecycle = plan["lifecycle"].as_str().unwrap_or_default();
            let label = lifecycle_label(lifecycle);
            theme::badge(ui, translations::text(self.locale, label), plan_lifecycle_color(ui, label));
            let (label, progress) = reported_plan_progress(plan, self.locale);
            if let Some(fraction) = progress {
                theme::meter(ui, fraction, Some(&label), ui.available_width(), theme::accent(ui));
            } else {
                ui.small(label);
            }

            let Some(tasks) = plan["tasks"].as_object() else {
                ui.small(translations::text(self.locale, "Task status, blockers and next actions are not reported."));
                return;
            };
            if tasks.is_empty() {
                return;
            }
            let mut rows: Vec<_> = tasks.iter().collect();
            rows.sort_by(|(left_id, left), (right_id, right)| {
                let priority = |task: &Value| {
                    let has_blocker = task["blocker"].as_str().is_some_and(|s| !s.trim().is_empty());
                    let blocked = task["work_status"].as_str() == Some("blocked");
                    (!has_blocker && !blocked, task["order"].as_u64().unwrap_or(u64::MAX))
                };
                priority(left)
                    .cmp(&priority(right))
                    .then_with(|| left_id.cmp(right_id))
            });
            let mut blocker_count = 0usize;
            let mut action_count = 0usize;
            let mut blocked_count = 0usize;
            for task in tasks.values() {
                blocker_count += usize::from(task["blocker"].as_str().is_some_and(|s| !s.trim().is_empty()));
                action_count += usize::from(task["next_action"].as_str().is_some_and(|s| !s.trim().is_empty()));
                blocked_count += usize::from(task["work_status"].as_str() == Some("blocked"));
            }
            let mut title_counts = std::collections::HashMap::new();
            for (_task_id, task) in &rows {
                let title = task["title"].as_str().map(str::trim).filter(|s| !s.is_empty())
                    .unwrap_or(translations::text(self.locale, "Untitled plan task"));
                *title_counts.entry(title).or_insert(0usize) += 1;
            }
            let task_rows_id = egui::Id::unique(("plan_overview_tasks", self.scope_id, &self.entity));
            let mut show_all = ui.data_mut(|d| d.get_temp::<bool>(task_rows_id)).unwrap_or_default();
            let visible_limit = rows.len().min(3);
            if rows.len() > visible_limit {
                let toggle_label = if show_all {
                    translations::text(self.locale, "Show fewer plan tasks").to_owned()
                } else {
                    translations::text(self.locale, "Show remaining plan tasks: {}")
                        .replace("{}", &(rows.len() - visible_limit).to_string())
                };
                if ui.selectable_label(show_all, toggle_label).clicked() {
                    show_all = !show_all;
                    ui.data_mut(|d| d.insert_temp(task_rows_id, show_all));
                }
            }
            let visible_rows: Vec<_> = if show_all { rows.iter().copied().collect() } else { rows.iter().take(visible_limit).copied().collect() };
            for (task_id, task) in &visible_rows {
                let blocker = task["blocker"].as_str().map(str::trim).filter(|s| !s.is_empty());
                let action = task["next_action"].as_str().map(str::trim).filter(|s| !s.is_empty());
                let title = task["title"].as_str().map(str::trim).filter(|s| !s.is_empty())
                    .unwrap_or(translations::text(self.locale, "Untitled plan task"));
                ui.separator();
                if title_counts.get(title).copied().unwrap_or_default() > 1 {
                    ui.strong(format!("{title} · {task_id}"));
                } else {
                    ui.strong(title);
                }
                if let Some(status) = task["work_status"].as_str() {
                    theme::badge(ui, &format!("{}: {}", translations::text(self.locale, "Work status"),
                        translations::text(self.locale, plan_status_label(status))), theme::state_color(ui, status));
                }
                if let Some(blocker) = blocker {
                    ui.colored_label(ui.visuals().warn_fg_color, format!("{}: {blocker}",
                        translations::text(self.locale, "Blocker")));
                }
                if let Some(action) = action {
                    ui.small(format!("{}: {action}", translations::text(self.locale, "Next action")));
                }
            }
            ui.collapsing(translations::text(self.locale, "Technical identities"), |ui| {
                ui.small(format!("{}: {}", translations::text(self.locale, "Plan ID"), self.entity));
                for (task_id, task) in &visible_rows {
                    let title = task["title"].as_str().map(str::trim).filter(|s| !s.is_empty())
                        .unwrap_or(translations::text(self.locale, "Untitled plan task"));
                    ui.small(format!("{title} · {}: {task_id}", translations::text(self.locale, "Task ID")));
                }
            });
            if blocker_count == 0 && blocked_count == 0 {
                ui.small(translations::text(self.locale, "No blockers reported."));
            }
            if action_count == 0 {
                ui.small(translations::text(self.locale, "No next actions reported."));
            }
        });
    }

    fn selected_plan_actions(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Plans"
            && ui.add_enabled_ui(
                self.can_navigate() && !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                |ui| theme::quiet_button(ui, translations::text(self.locale, "Open plan execution")),
            ).inner.clicked()
        {
            let plan_id = self.entity.clone();
            self.open_plan_execution(ctx, &plan_id);
            return;
        }
        if self.current() == "Plans"
            && ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Open selected plan board")),
                )
                .clicked()
        {
            let plan_filter = self.entity.clone();
            if let Some((page, view)) = view_destination("Plan board") {
                if self.navigate(page, view) {
                    self.board_plan_filter = plan_filter;
                    self.refresh(ctx);
                }
            }
        }
        if ui
            .add_enabled(
                !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                egui::Button::new(translations::text(self.locale, "Load selected details")),
            )
            .clicked()
        {
            self.revision.clear();
            self.submit(
                ctx,
                "Plan detail".into(),
                request("plan_detail", json!({"root": self.repo, "id": self.entity})),
            );
        }
        let maintenance_id = egui::Id::unique(("plan_maintenance", self.scope_id, &self.entity));
        let mut maintenance_open = ui.data_mut(|d| d.get_temp::<bool>(maintenance_id)).unwrap_or_default();
        if self.current() == "Plans" {
            if ui.selectable_label(maintenance_open,
                translations::text(self.locale, "Plan maintenance")).clicked() {
                maintenance_open = !maintenance_open;
                ui.data_mut(|d| d.insert_temp(maintenance_id, maintenance_open));
            }
            if !maintenance_open {
                return;
            }
        }
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Validate plan")),
                )
                .clicked()
            {
                self.submit(
                    ctx,
                    "Plan validation".into(),
                    request(
                        "plan_validate",
                        json!({"root": self.repo, "id": self.entity}),
                    ),
                );
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty()
                        && !self.entity.trim().is_empty()
                        && !self.revision.is_empty(),
                    egui::Button::new(translations::text(self.locale, "Archive plan")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Archive plan"),
                    request(
                        "plan_archive",
                        json!({"root": self.repo,
                    "id": self.entity, "revision": self.revision, "confirmed": true}),
                    ),
                );
            }
        });
    }

    fn plan_editor_controls(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if !self.plan_task.is_empty() {
            theme::card(ui).show(ui, |ui| {
            theme::section_heading(ui, translations::text(self.locale, "Link an execution task"), translations::text(self.locale, "Connect this plan task to its execution and evidence."));
            ui.small(translations::text(self.locale, "Select an execution task from the repository Tasks list. The server checks its persisted session and matching acceptance criteria before binding."));
            let ready = self.plan_draft.as_ref().is_some_and(|draft|
                !draft.task_id.is_empty() && draft.matches(&self.entity, &self.plan_task, &self.revision)
                    && draft.patch().is_empty());
            if self.plan_draft.as_ref().is_some_and(|draft| !draft.patch().is_empty()) {
                ui.small(translations::text(self.locale, "Save or restore your plan-task edits before linking an execution task."));
            }
            let mut choose_task = false;
            if ui.add_enabled(ready && !self.repo.trim().is_empty() && self.can_navigate(), egui::Button::new(translations::text(self.locale, "Choose execution task from Tasks"))).clicked() {
                choose_task = true;
            }
            if choose_task {
                if let Some(draft) = self.plan_draft.clone() {
                    let root = self.repo.clone();
                    self.choose_plan_execution_task(ctx, &root, self.scope_id, draft);
                }
            }
        });
        }
        if !matches!(self.current(), "Plans" | "Plan board") {
            return;
        }
        if !self.shell.expanded_actions {
            self.plan_review_action(ui);
        }
        let plan_detail_busy = self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id && operation.label == "Plan detail"
        });
        let mut read_latest_details = false;
        let mut use_loaded_details = false;
        if let Some(draft) = self
            .plan_draft
            .as_mut()
            .filter(|d| d.plan_id == self.entity && d.task_id == self.plan_task)
        {
            let current_revision = draft.revision == self.revision && !self.revision.is_empty();
            let loaded_details_can_replace = plan_observation_can_replace_draft(
                self.plan_observed_draft.as_ref(),
                &self.entity,
                &self.plan_task,
                &self.revision,
                self.locale,
            );
            if self.shell.open_plan_editor {
                ui.scroll_to_cursor(Some(egui::Align::Min));
            }
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                theme::section_heading(ui, translations::text(self.locale, if draft.task_id.is_empty() { "Plan details" } else { "Task details" }),
                    translations::text(self.locale, "Edit the selected item. Your draft is kept while you navigate."));
                if !current_revision {
                    if loaded_details_can_replace {
                        if let Some(observed) = self.plan_observed_draft.as_ref() {
                            ui.small(translations::text(self.locale, "Latest saved revision"));
                            if let Some(title) = observed.edited.get("title").and_then(Value::as_str) {
                                ui.strong(title);
                            }
                            if let Some(description) = observed.edited.get("description").and_then(Value::as_str) {
                                ui.small(translations::text(self.locale, "Description"));
                                ui.add(egui::Label::new(description).wrap());
                            }
                        }
                    } else {
                        ui.colored_label(ui.visuals().warn_fg_color,
                            translations::text(self.locale, "Loading the saved version keeps your draft."));
                    }
                    ui.horizontal_wrapped(|ui| {
                        if loaded_details_can_replace {
                            if ui.button(translations::text(
                                self.locale,
                                "Discard draft and use loaded revision",
                            )).clicked() {
                                use_loaded_details = true;
                            }
                        } else if ui.add_enabled(
                            !plan_detail_busy
                                && !self.repo.trim().is_empty()
                                && !self.entity.trim().is_empty(),
                            egui::Button::new(translations::text(self.locale, "Read latest plan details")),
                        ).clicked() {
                            read_latest_details = true;
                        }
                    });
                }
                draft.render(ui, self.locale);
            });
        }
        if read_latest_details {
            self.plan_observed_draft = None;
            let root = self.repo.clone();
            let plan_id = self.entity.clone();
            self.submit(
                ctx,
                "Plan detail".into(),
                request("plan_detail", json!({"root": root, "id": plan_id})),
            );
        }
        if use_loaded_details
            && plan_observation_can_replace_draft(
                self.plan_observed_draft.as_ref(),
                &self.entity,
                &self.plan_task,
                &self.revision,
                self.locale,
            )
        {
            self.plan_draft = self.plan_observed_draft.take();
            self.shell.open_plan_editor = true;
            self.status = translations::text(
                self.locale,
                "The draft was replaced with the loaded revision. Review it before saving.",
            )
            .into();
        }
        let mut new_plan = std::mem::take(&mut self.drafts.new_plan);
        if let Some(value) = self.drafts.created_plan.take() {
            if self.select_plan_target(
                value["plan"]["id"].as_str().unwrap_or(""),
                "",
                value["file_revision"].as_str().unwrap_or(""),
            ) {
                self.plan_draft = PlanDraft::from_response(&value, &self.entity, "");
            }
        }
        let composer_id = egui::Id::unique(("plan_composer", self.scope_id, &self.entity));
        let mut composer = ui
            .data_mut(|data| data.get_temp::<u8>(composer_id))
            .unwrap_or_default();
        if self.drafts.open_new_plan {
            composer = 1;
        }
        if self.drafts.open_new_task {
            composer = 2;
        }
        if self.current() == "Plans" && self.entity.is_empty() && composer == 0 {
            self.drafts.new_plan = new_plan;
            return;
        }
        ui.add_space(10.0);
        ui.horizontal_wrapped(|ui| {
            if self.current() == "Plan board"
                && ui
                    .add(
                        egui::Button::new(translations::text(self.locale, "Create a plan"))
                            .selected(composer == 1),
                    )
                    .clicked()
            {
                composer = if composer == 1 { 0 } else { 1 };
            }
            if !self.entity.is_empty()
                && ui
                    .add(
                        egui::Button::new(translations::text(
                            self.locale,
                            "Add a task to this plan",
                        ))
                        .selected(composer == 2),
                    )
                    .clicked()
            {
                composer = if composer == 2 { 0 } else { 2 };
            }
            if composer != 0
                && ui
                    .small_button(translations::text(self.locale, "Close editor"))
                    .on_hover_text(translations::text(
                        self.locale,
                        "Keep your draft and return to the plan.",
                    ))
                    .clicked()
            {
                composer = 0;
            }
        });
        ui.data_mut(|data| data.insert_temp(composer_id, composer));
        if composer == 1 {
            theme::card(ui).show(ui, |ui| {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "New plan"),
                    translations::text(
                        self.locale,
                        "Give the outcome a clear name, then add the work it needs.",
                    ),
                );
                if self.drafts.open_new_plan {
                    ui.scroll_to_cursor(Some(egui::Align::Min));
                }
                new_plan.render(ui, false, self.locale);
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty()
                            && !new_plan.title.trim().is_empty()
                            && new_plan.title.trim().chars().count() <= 160,
                        egui::Button::new(translations::text(self.locale, "Create plan")),
                    )
                    .clicked()
                {
                    if new_plan.pending_id.is_empty() {
                        new_plan.pending_id = new_plan_identity("plan");
                    }
                    self.confirm(
                        translations::text(self.locale, "Create plan"),
                        create_plan_request(&self.repo, &new_plan.pending_id, &new_plan),
                    );
                }
                if new_plan.is_dirty()
                    && ui
                        .small_button(translations::text(self.locale, "Discard new plan draft"))
                        .clicked()
                {
                    new_plan = NewPlanItem::default();
                }
            });
        }
        self.drafts.open_new_plan = false;
        self.drafts.new_plan = new_plan;
        if !self.entity.is_empty()
            && (self.drafts.new_plan_tasks.len() < 32
                || self.drafts.new_plan_tasks.contains_key(&self.entity))
        {
            let mut task = self
                .drafts
                .new_plan_tasks
                .remove(&self.entity)
                .unwrap_or_default();
            if let Some((plan_id, task_id)) = self.drafts.created_plan_task.take() {
                let selected =
                    self.entity == plan_id && self.select_plan_target(&plan_id, &task_id, "");
                if selected {
                    self.submit(
                        ctx,
                        "Plan detail".into(),
                        request("plan_detail", json!({"root":self.repo,"id":plan_id})),
                    );
                }
            }
            if composer == 2 {
                theme::card(ui).show(ui, |ui| {
                    theme::section_heading(
                        ui,
                        translations::text(self.locale, "New plan task"),
                        translations::text(
                            self.locale,
                            "Describe the deliverable and how to verify it.",
                        ),
                    );
                    if self.drafts.open_new_task {
                        ui.scroll_to_cursor(Some(egui::Align::Min));
                    }
                    task.render(ui, true, self.locale);
                    if self.revision.is_empty() {
                        ui.small(translations::text(
                            self.locale,
                            "Load the plan details first to add a task to its current revision.",
                        ));
                    }
                    if ui
                        .add_enabled(
                            !self.repo.trim().is_empty()
                                && !self.revision.is_empty()
                                && !task.title.trim().is_empty()
                                && task.title.trim().chars().count() <= 240
                                && plan_task_criteria_fits(&task.criteria),
                            egui::Button::new(translations::text(self.locale, "Add plan task")),
                        )
                        .clicked()
                    {
                        if task.pending_id.is_empty() {
                            task.pending_id = new_plan_identity("task");
                        }
                        self.confirm(
                            translations::text(self.locale, "Add plan task"),
                            add_plan_task_request(
                                &self.repo,
                                &self.entity,
                                &self.revision,
                                &task.pending_id,
                                &task,
                            ),
                        );
                    }
                    if task.is_dirty()
                        && ui
                            .small_button(translations::text(self.locale, "Discard new task draft"))
                            .clicked()
                    {
                        task = NewPlanItem::default();
                    }
                });
            }
            self.drafts.open_new_task = false;
            if task.is_dirty() || !task.pending_id.is_empty() {
                self.drafts.new_plan_tasks.insert(self.entity.clone(), task);
            }
        } else if !self.entity.is_empty() {
            ui.small(translations::text(
                self.locale,
                "Save or discard one of your retained task drafts before starting another.",
            ));
        }
        if !self.plan_task.is_empty() {
            theme::card(ui).show(ui, |ui| {
            theme::section_heading(ui, translations::text(self.locale, "Work status"), translations::text(self.locale, "Update where this task is in the plan."));
            ui.small(translations::text(self.locale, "Completion is verified through the linked execution task and its recorded evidence."));
            ui.horizontal_wrapped(|ui| {
            egui::ComboBox::from_label(translations::text(self.locale, "Move to"))
                .selected_text(translations::text(self.locale, if self.plan_status.is_empty() { "Choose a status…" } else { plan_status_label(&self.plan_status) }))
                .show_ui(ui, |ui| {
                    for status in ["planned", "ready", "in_progress", "blocked"] {
                        ui.selectable_value(&mut self.plan_status, status.into(), translations::text(self.locale, plan_status_label(status)));
                    }
                });
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty()
                        && !self.plan_task.trim().is_empty()
                        && !self.revision.is_empty()
                        && matches!(
                            self.plan_status.as_str(),
                            "planned" | "ready" | "in_progress" | "blocked"
                        ),
                    egui::Button::new(translations::text(self.locale, "Move task")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Move plan task"),
                    request(
                        "plan_task_move",
                        json!({
                    "root": self.repo, "id": self.entity, "task_id": self.plan_task,
                    "revision": self.revision, "status": self.plan_status, "confirmed": true}),
                    ),
                );
            }
            });
            ui.collapsing(translations::text(self.locale, "Remove this task"), |ui| {
                ui.small(translations::text(self.locale, "Review the selected task before removing it from the plan."));
                if ui.add_enabled(!self.repo.trim().is_empty() && !self.entity.is_empty()
                    && !self.revision.is_empty(), egui::Button::new(translations::text(self.locale, "Delete plan task"))).clicked() {
                    self.confirm(translations::text(self.locale, "Delete plan task"), request("plan_task_delete", json!({"root": self.repo,
                        "id": self.entity, "revision": self.revision, "task_id": self.plan_task, "confirmed": true})));
                }
            });
        });
        }
    }
}

#[cfg(test)]
mod plan_navigation_tests {
    use super::super::super::{egui, view_destination, Desktop, PlanDraft};
    use super::{add_plan_task_request, create_plan_request, new_plan_identity, plan_task_criteria_fits, NewPlanItem};
    use super::{worktree_path_label, worktree_path_parts, worktree_path_suffix_lengths};
    use serde_json::json;

    #[test]
    fn observed_plan_replacement_requires_exact_selection_current_revision_and_valid_data() {
        let response = json!({
            "success": true,
            "file_revision": "fresh-revision",
            "plan": {
                "id": "plan-a",
                "title": "Release plan",
                "description": "Prepare the release",
                "tasks": {
                    "task-a": {
                        "title": "Run acceptance",
                        "description": "Verify the candidate",
                        "work_status": "ready"
                    }
                }
            }
        });
        let observed_plan = PlanDraft::from_response(&response, "plan-a", "").unwrap();
        assert!(super::plan_observation_can_replace_draft(
            Some(&observed_plan),
            "plan-a",
            "",
            "fresh-revision",
            crate::settings::Locale::English,
        ));
        assert!(!super::plan_observation_can_replace_draft(
            Some(&observed_plan),
            "plan-a",
            "",
            "older-revision",
            crate::settings::Locale::English,
        ));
        assert!(!super::plan_observation_can_replace_draft(
            Some(&observed_plan),
            "different-plan",
            "",
            "fresh-revision",
            crate::settings::Locale::English,
        ));
        let observed_task = PlanDraft::from_response(&response, "plan-a", "task-a").unwrap();
        assert!(super::plan_observation_can_replace_draft(
            Some(&observed_task),
            "plan-a",
            "task-a",
            "fresh-revision",
            crate::settings::Locale::Czech,
        ));
        assert!(!super::plan_observation_can_replace_draft(
            Some(&observed_task),
            "plan-a",
            "different-task",
            "fresh-revision",
            crate::settings::Locale::Czech,
        ));

        let invalid = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"fresh-revision","plan":{
                "id":"plan-a","title":"","description":"Prepare the release","tasks":{}
            }}),
            "plan-a",
            "",
        )
        .unwrap();
        assert!(!super::plan_observation_can_replace_draft(
            Some(&invalid),
            "plan-a",
            "",
            "fresh-revision",
            crate::settings::Locale::English,
        ));
    }

    #[test]
    fn stale_plan_draft_can_use_a_matching_loaded_revision_after_detail_modal_closes() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/selected/repository".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.entity = "plan-a".into();
        app.plan_task.clear();
        app.revision = "fresh-revision".into();
        app.snapshot_view = "Plan detail".into();
        app.record_detail = None;

        let original = json!({"success":true,"file_revision":"old-revision","plan":{
            "id":"plan-a","title":"Original title","description":"Original description","tasks":{}
        }});
        let mut dirty = PlanDraft::from_response(&original, "plan-a", "").unwrap();
        dirty.edited.insert("title".into(), json!("Unsaved local title"));
        app.plan_draft = Some(dirty);
        app.plan_observed_draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"fresh-revision","plan":{
                "id":"plan-a","title":"Latest saved title",
                "description":"Latest saved description","tasks":{}
            }}),
            "plan-a",
            "",
        );

        let context = egui::Context::default();
        context.enable_accesskit();
        crate::theme::install(&context);
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(900.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| app.plan_editor_controls(ui, &context),
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let labels = nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"Latest saved title"));
        assert!(labels.contains(&"Latest saved description"));
        assert!(labels.contains(&"Discard draft and use loaded revision"));
        assert!(!labels.contains(&"Read latest plan details"));
        assert!(!labels.contains(&"Loading the saved version keeps your draft."));
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Unsaved local title",
            "rendering the loaded candidate must not replace the dirty draft"
        );
    }

    #[test]
    fn missing_plan_title_context_uses_clean_english_and_czech_fallbacks() {
        let draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_release",
                "tasks":{"task_ui":{"title":"Polish the UI","description":"Keep work discoverable"}}}}),
            "plan_release",
            "task_ui",
        )
        .unwrap();

        assert_eq!(
            super::plan_task_context(&draft, crate::settings::Locale::English),
            "Selected plan"
        );
        assert_eq!(
            super::plan_task_context(&draft, crate::settings::Locale::Czech),
            "Vybraný plán"
        );
    }

    fn click_plan_link(app: &mut Desktop, ctx: &egui::Context, label: &str, workspace: bool) {
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        if workspace {
                            egui::vec2(800.0, 500.0)
                        } else {
                            egui::vec2(1200.0, 1200.0)
                        },
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    if workspace {
                        ui.set_width(520.0);
                        assert!(app.render_task_result(ui, ctx));
                    } else {
                        app.coordination(ui, ctx);
                    }
                },
            )
        };
        let _ = frame(app, vec![]);
        let output = frame(app, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing {label}"));
        if workspace {
            assert!(
                bounds.x1 <= 520.0 && bounds.y1 < 200.0,
                "The conditional plan action must wrap inside the compact workspace: {bounds:?}"
            );
        }
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                app,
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
    }

    #[test]
    fn plan_review_is_visible_before_the_editor_scrolls() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "plan_exact".into();
        app.plan_task = "planned_task_exact".into();
        app.revision = "observed_plan_revision".into();
        let draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"observed_plan_revision",
            "plan":{"id":"plan_exact","title":"Desktop release",
                "tasks":{"planned_task_exact":{"title":"Polish the workspace",
                    "description":"Inspect the result in the desktop.",
                    "work_status":"blocked",
                    "next_action":"Review the result", "blocker":"Awaiting review"}}}}),
            "plan_exact",
            "planned_task_exact",
        )
        .unwrap();
        assert_eq!(draft.original["work_status"], "blocked");
        assert!(draft.patch().is_empty());
        app.plan_draft = Some(draft);
        app.plan_draft
            .as_mut()
            .unwrap()
            .edited
            .insert("next_action".into(), json!("Confirm desktop result"));
        app.plan_draft
            .as_mut()
            .unwrap()
            .edited
            .insert("blocker".into(), json!("Confirm reviewer"));
        app.shell.expanded_actions = true;
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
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
        let visible_text = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value())
            .collect::<Vec<_>>();
        assert!(visible_text.contains(&"Work status: Blocked"));
        assert!(visible_text.contains(&"Next action: Confirm desktop result"));
        assert!(visible_text.contains(&"Blocker: Confirm reviewer"));
        let move_task = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Move task"))
                    .then_some(node)
            })
            .expect("Status changes require an explicit target");
        assert!(move_task.is_disabled());

        app.plan_status = "ready".into();
        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let move_task = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Move task"))
                    .then_some(node)
            })
            .expect("Move task action remains visible");
        assert!(!move_task.is_disabled());
        let review = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Review changes"))
                .then_some(node)
            })
            .expect("Review action belongs in the editor toolbar");
        let bounds = review.bounds().unwrap();
        assert!(!review.is_disabled() && bounds.y1 <= 210.0, "{bounds:?}");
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
        let review = app.pending.unwrap();
        assert_eq!(review.label, "Edit plan task");
        assert_eq!(review.payload["args"]["revision"], "observed_plan_revision");
        assert_eq!(
            review.payload["args"]["next_action"],
            "Confirm desktop result"
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn explicit_plan_chooser_keeps_identity_through_readable_task_binding_confirmation() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.install.root = std::path::PathBuf::from("/nonexistent-plan-link-test-installation");
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "plan_exact".into();
        app.plan_task = "planned_task_exact".into();
        app.revision = "observed_plan_revision".into();
        app.plan_draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"observed_plan_revision",
            "plan":{"id":"plan_exact","title":"Desktop release","description":"Ship the desktop",
                "tasks":{"planned_task_exact":{"title":"Polish the workspace","description":"Complete the interface",
                    "acceptance_criteria":["Use readable results"],
                    "verified_execution":{"version":1,"units":{"Use readable results":{"evidence_type":"source_review"}}}}}}}),
            "plan_exact",
            "planned_task_exact",
        );
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        click_plan_link(&mut app, &ctx, "Choose execution task from Tasks", false);
        assert_eq!(app.current(), "Tasks");
        assert!(app.plan_draft.as_ref().unwrap().matches(
            "plan_exact",
            "planned_task_exact",
            "observed_plan_revision"
        ));
        assert!(app.entity.is_empty());
        assert_eq!(app.operations[0].label, "Tasks");
        assert!(app.pending.is_none());

        // Supply a recorded selection and successful scoped contract response;
        // this test exercises UI navigation/confirmation, not the Python bridge.
        app.operations.clear();
        app.operation_views.clear();
        app.sync_busy();
        assert!(app.select_task_target("execution_exact"));
        let task = json!({"task_id":"execution_exact","status":"active","context":{"session_id":"session_exact"},
            "contract":{"goal":"Polish the desktop workspace","description":"Complete the interface",
                "acceptance_criteria":["Use readable results"],"non_goals":[],"constraints":[],
                "scope":"task","risk_profile":"normal","slo_profile":{
                    "verified_execution":{"version":1,"units":{"Use readable results":{"evidence_type":"source_review"}}}}},
            "checkpoint":{"state_data":{"contract_revision":1}}});
        assert!(app.load_task_contract(&task));
        app.snapshot = Some(json!({"success":true,"task":task}));
        app.snapshot_view = "Inspect task contract".into();
        click_plan_link(&mut app, &ctx, "Link to plan task", true);
        let pending = app.pending.unwrap();
        assert_eq!(pending.label, "Bind execution task");
        assert_eq!(
            pending.payload,
            json!({"op":"plan_bind_task","args":{"root":"/repo",
            "id":"plan_exact","task_id":"planned_task_exact","execution_id":"execution_exact",
            "revision":"observed_plan_revision","confirmed":true}})
        );
        assert!(
            app.operations.is_empty(),
            "Binding must wait for explicit confirmation"
        );
    }

    #[test]
    fn selected_plan_has_an_existing_board_destination() {
        assert!(view_destination("Plan board").is_some());
    }

    #[test]
    fn changing_the_selected_plan_task_clears_the_previous_move_target() {
        let mut app = Desktop::ready_for_test();
        app.plan_status = "blocked".into();
        assert!(app.select_plan_target("plan_alpha", "task_alpha", "rev1"));
        assert!(app.plan_status.is_empty());

        app.plan_status = "ready".into();
        assert!(app.select_plan_target("plan_alpha", "task_alpha", "rev2"));
        assert_eq!(app.plan_status, "ready");

        assert!(app.select_plan_target("plan_beta", "task_beta", "rev3"));
        assert!(app.plan_status.is_empty());
    }

    #[test]
    fn coordination_release_requires_complete_identity_then_confirmation() {
        for (view, action) in [("File leases", "Release lease"), ("Semaphores", "Release")] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "/repo".into();
            app.semaphore = "import-slot".into();
            app.entity = "lease-test".into();
            app.lease_owner = " ".into();
            (app.page, app.view) = view_destination(view).unwrap();
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let id = egui::Id::unique(("coordination_controls", app.scope_id, app.current(), &app.repo));
            ctx.data_mut(|d| d.insert_temp(id, true));
            click_plan_link(&mut app, &ctx, action, false);
            assert!(app.pending.is_none());
            app.lease_owner = "tester-b".into();
            click_plan_link(&mut app, &ctx, action, false);
            let confirmation = app.pending.as_ref().expect("explicit confirmation");
            let payload = confirmation.payload.to_string();
            assert!(payload.contains("tester-b") && payload.contains("lease-test"));
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn coordination_path_labels_keep_shortest_suffix_in_original_row_order() {
        let fixture = [
            "—", "/", "C:/", "//", "//server", "/repo/feature", "C:/repo/feature",
            "//server/share/repo/feature", "D:/REPO/FEATURE", "d:/repo/feature",
            "C:/Project/Český/feature", "C:/Project/český/feature",
            "C:\\repo\\feature", "repo/feature", "feature", "other/feature", "",
        ];
        let paths: Vec<_> = fixture.iter().map(|path| worktree_path_parts(path)).collect();
        let expected = [
            "—", "/", "C:/", "//", "//server", "/repo / feature", "C: / repo / feature",
            "share / repo / feature", "D: / REPO / FEATURE", "d: / repo / feature",
            "Český / feature", "český / feature",
            "C: / repo / feature", "repo / feature", "feature", "other / feature", "—",
        ];
        let check = |paths: &[Vec<String>]| {
            let lengths = worktree_path_suffix_lengths(paths);
            assert_eq!(lengths.len(), paths.len());
            for (index, parts) in paths.iter().enumerate() {
                let mut expected = 2.min(parts.len());
                while expected < parts.len() && paths.iter().enumerate().any(|(other_index, other)| {
                    index != other_index && other.len() >= expected
                        && other[other.len() - expected..].iter()
                            .zip(&parts[parts.len() - expected..])
                            .all(|(left, right)| left.eq_ignore_ascii_case(right))
                }) {
                    expected += 1;
                }
                assert_eq!(lengths[index], expected, "{paths:?} row {index}");
            }
            lengths
        };
        let lengths = check(&paths);
        let labels: Vec<_> = paths.iter().zip(lengths).map(|(parts, len)| worktree_path_label(parts, len)).collect();
        assert_eq!(labels, expected);
        let reversed: Vec<_> = paths.iter().rev().cloned().collect();
        let lengths = check(&reversed);
        let labels: Vec<_> = reversed.iter().zip(lengths).map(|(parts, len)| worktree_path_label(parts, len)).collect();
        assert_eq!(labels, expected.into_iter().rev().collect::<Vec<_>>());
        for width in 0..=4usize {
            for mut encoded in 0..8usize.pow(width as u32) {
                let mut rows = Vec::new();
                for _ in 0..width {
                    rows.push(paths[encoded % 8].clone());
                    encoded /= 8;
                }
                check(&rows);
            }
        }
    }

    #[test]
    fn coordination_inventory_starts_with_read_only_rows_and_unknown_counts() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let other_worktree = json!({
            "worktree":"C:/another/release/feature",
            "branch":"codex/release",
            "head":"1".repeat(40),
            "status":"ready",
            "locked":false
        });
        for (view, item, expected, hidden) in [
            ("Semaphores", json!({"name":"import-slot","capacity":2,"active_count":1,
                "active_holders":[{"owner":"tester-b","lease_id":"sem_test"}]}),
                vec!["Manage reservations","import-slot","Occupied 1 / 2","Waiting —","Slot holders · tester-b"],
                vec!["Acquire","Release","Exact owner ID"]),
            ("File leases", json!({"path":"src/import.rs","owner":"tester-a",
                "lease_id":"lease_test","purpose":"Import"}),
                vec!["Manage file leases","Path · src / import.rs · src/import.rs",
                    "Lease ID · lease_test","Purpose · Import","Lease holder · tester-a","Expires · —"],
                vec!["Release lease","Exact writer owner"]),
            ("Worktrees", json!({"worktree":"C:/demo/agent-42/feature","branch":"master",
                "head":"0".repeat(40),"status":"active"}),
                vec!["Spravovat pracovní stromy",
                    "Pracovní strom · agent-42 / feature · C:/demo/agent-42/feature",
                    "Pracovní strom · release / feature · C:/another/release/feature",
                    "Větev · master","Stav · Aktivní","Zámek · —","HEAD · Zatím bez commitu",
                    "Větev · codex/release","Stav · Připraveno","Zámek · Odemčeno","HEAD · 111111111111"],
                vec!["Prune stale worktrees","Release worktree"]),
        ] {
            app.locale = if view == "Worktrees" {
                crate::settings::Locale::Czech
            } else {
                crate::settings::Locale::English
            };
            (app.page, app.view) = view_destination(view).unwrap();
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                app.coordination(ui, &ctx);
                let selection = if view == "Worktrees" {
                    app.coordination_rows(ui, &[&item, &other_worktree])
                } else {
                    app.coordination_rows(ui, &[&item])
                };
                assert!(selection.is_none());
            });
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_,node)| node.label().or_else(|| node.value())).collect();
            for label in expected {
                assert!(labels.contains(&label), "{label} missing in {labels:?}");
            }
            for label in hidden {
                assert!(!labels.contains(&label), "{label} visible before opening controls");
            }
            assert!(app.pending.is_none() && app.operations.is_empty());
        }
    }

    #[test]
    fn selected_plan_fallback_is_localized_in_coordination() {
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Selected plan"),
            "Vybraný plán"
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Next action"),
            "Další krok"
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Blocker"),
            "Překážka"
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Source ready"),
            "Připraveno ke kontrole"
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Work status not reported"),
            "Stav práce nebyl uveden."
        );
        assert_eq!(
            super::translations::text(
                crate::settings::Locale::Czech,
                "Save or discard one of your retained task drafts before starting another."
            ),
            "Než začnete další úkol, uložte nebo zahoďte některý ze zachovaných konceptů."
        );
    }

    #[test]
    fn selected_plan_overview_requires_the_exact_loaded_plan_and_complete_progress() {
        let response = json!({"plan_id":"plan_alpha","id":"plan_alpha","title":"Alpha",
            "file_revision":"rev1",
            "lifecycle":"active","tasks":{
                "task_a":{"work_status":"done","blocker":"","next_action":""},
                "task_b":{"work_status":"blocked","blocker":"Waiting on input","next_action":"Ask owner"}
            }});
        let plan = super::selected_plan_response(Some(&response), "plan_alpha", "", "rev1")
            .expect("matching detail");
        assert_eq!(super::reported_plan_progress(plan, crate::settings::Locale::English),
            ("Progress: 1 of 2 tasks complete.".to_owned(), Some(0.5)));
        assert!(super::selected_plan_response(Some(&response), "plan_beta", "", "rev1").is_none());
        assert!(super::selected_plan_response(Some(&response), "plan_alpha", "task_a", "rev1").is_none());
        assert!(super::selected_plan_response(Some(&response), "plan_alpha", "", "").is_none());
        let inventory_row = json!({"id":"plan_alpha","title":"Alpha","tasks":{"task_a":{}}});
        assert!(super::selected_plan_response(Some(&inventory_row), "plan_alpha", "", "rev1").is_none());

        let partial = json!({"tasks":{"task_a":{"work_status":"done"},"task_b":{}}});
        assert_eq!(super::reported_plan_progress(&partial, crate::settings::Locale::English),
            ("Progress cannot be calculated from the reported task statuses.".to_owned(), None));
        for absent in [json!({}), json!({"tasks":{}}), json!({"tasks":{"a":{"work_status":"unrecognized"}}})] {
            assert!(super::reported_plan_progress(&absent, crate::settings::Locale::English).1.is_none());
        }
    }

    #[test]
    fn selected_plan_overview_hides_stale_data_after_selection_changes() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.entity = "plan_beta".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.revision = "rev1".into();
        app.record_detail = Some(json!({"plan_id":"plan_alpha","id":"plan_alpha",
            "title":"Stale plan title","lifecycle":"active","tasks":{
                "task_stale":{"work_status":"blocked","blocker":"Stale blocker"}
            }}));
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            app.coordination(ui, &ctx);
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
        assert!(labels.contains(&"Plan details are not loaded for this selection."), "{labels:?}");
        assert!(!labels.iter().any(|label| label.contains("Stale plan title") || label.contains("Stale blocker")), "{labels:?}");
    }

    #[test]
    fn verified_plan_detail_shows_blockers_first_and_limits_initial_task_rows() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.entity = "plan_alpha".into();
        app.revision = "rev1".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        let record = json!({"id":"plan_alpha","plan_id":"plan_alpha","title":"Alpha",
            "lifecycle":"active","tasks":{
                "t1":{"title":"Ordinary one","order":1,"work_status":"ready"},
                "t2":{"title":"Ordinary two","order":2,"work_status":"ready"},
                "t3":{"title":"Ordinary three","order":3,"work_status":"ready"},
                "t4":{"title":"Blocked priority","order":4,"work_status":"blocked","blocker":""}
            }});
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            app.render_verified_plan_detail(ui, &record);
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
        assert!(labels.contains(&"Blocked priority"), "blockers sort before ordinary tasks: {labels:?}");
        assert!(!labels.contains(&"No blockers reported."), "a blocked status without blocker text remains visible: {labels:?}");
        assert!(labels.contains(&"Show remaining plan tasks: 1"), "remaining tasks stay available: {labels:?}");
        assert!(labels.contains(&"Technical identities"), "technical identifiers are grouped: {labels:?}");
        assert!(!labels.contains(&"Ordinary three"), "initial display is capped at three tasks: {labels:?}");

        let show_all_id = egui::Id::unique(("plan_overview_tasks", app.scope_id, &app.entity));
        ctx.data_mut(|data| data.insert_temp(show_all_id, true));
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            app.render_verified_plan_detail(ui, &record);
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
        assert!(labels.contains(&"Show fewer plan tasks") && labels.contains(&"Ordinary three"), "expanded details toggle back and reveal remaining tasks: {labels:?}");
    }

    #[test]
    fn plan_maintenance_actions_are_separate_from_selected_plan_read_actions() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.entity = "plan_alpha".into();
        app.revision = "rev1".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.snapshot_view = "Plan detail".into();
        app.snapshot = Some(json!({"success":true,"plan":{"id":"plan_alpha","title":"Alpha",
            "lifecycle":"active","tasks":{}}}));
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();

        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| app.coordination(ui, &ctx));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
        for visible in ["Open selected plan board", "Load selected details", "Plan maintenance"] {
            assert!(labels.contains(&visible), "{visible} missing from {labels:?}");
        }
        assert!(!labels.contains(&"Validate plan") && !labels.contains(&"Archive plan"), "{labels:?}");

        click_plan_link(&mut app, &ctx, "Plan maintenance", false);
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| app.coordination(ui, &ctx));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree.nodes.iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
        assert!(labels.contains(&"Validate plan") && labels.contains(&"Archive plan"), "{labels:?}");
    }

    #[test]
    fn plan_list_keeps_creation_visible_without_unavailable_actions_or_invented_counts() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.snapshot_view = "Plans".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        for empty in [true, false] {
            let rows = if empty { json!([]) } else { json!([
                {"id":"p1","title":"Import files","lifecycle":"active","task_count":0},
                {"id":"p2","title":"Prepare export","lifecycle":"paused"},
                {"id":"p3","title":"Prepare export","lifecycle":"active"}
            ]) };
            app.snapshot = Some(json!({
                "success":true,"plans":rows,"offset":0,"limit":100,
                "has_more":false,"partial":false,"complete":true
            }));
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                app.coordination(ui, &ctx);
                app.plan_inventory_rows(ui, &rows.as_array().unwrap().iter().collect::<Vec<_>>(), &mut None);
            });
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| {
                node.label().or_else(|| node.value())
            }).collect();
            assert!(labels.contains(&"Create a plan"), "{labels:?}");
            for hidden in ["Archive plan", "Validate plan", "Open selected plan board",
                "Load selected details", "Previous plans", "Next plans"] {
                assert!(!labels.contains(&hidden), "{hidden}");
            }
            assert_eq!(labels.contains(&"No plans returned for this project."), empty);
            if !empty {
                for text in ["Import files", "Prepare export · p2", "Prepare export · p3",
                    "Tasks in plan: 0", "Tasks in plan: —"] {
                    assert!(labels.contains(&text), "{labels:?}");
                }
            }
        }
    }

    #[test]
    fn plan_chart_filters_the_matching_lifecycle_and_respects_pending_search() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.plan_limit = 25;
        app.plan_request_limit = 25;
        app.plan_offset = 13;
        app.plan_page_offsets = vec![0, 13];
        app.entity = "selected_plan".into();
        let data = json!([
            {"id":"p1","title":"A","lifecycle":"draft"},
            {"id":"p2","title":"B","lifecycle":"active"}
        ]);
        let rows: Vec<_> = data.as_array().unwrap().iter().collect();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(&ctx, egui::RawInput { events, ..Default::default() }, |ui| {
                let mut choice = None;
                assert!(app.plan_inventory_rows(ui, &rows, &mut choice).is_none());
                if let Some(state) = choice {
                    app.apply_plan_chart_filter(&ctx, state);
                }
            }).platform_output.accesskit_update.unwrap().nodes.into_iter()
                .find(|(_, node)| node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Draft · 1"))
                .and_then(|(_, node)| node.bounds())
        };
        app.plan_query = "pending".into();
        assert!(frame(&mut app, vec![]).is_none());
        app.plan_query.clear();
        let _ = frame(&mut app, vec![]);
        let bounds = frame(&mut app, vec![]).expect("Draft filter in the legend");
        let pos = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32, ((bounds.y0 + bounds.y1) / 2.0) as f32);
        for pressed in [true, false] {
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.plan_lifecycle, "draft");
        assert_eq!(app.plan_offset, 0);
        assert_eq!(app.plan_page_offsets, vec![0]);
        assert_eq!(app.entity, "selected_plan");
    }

    #[test]
    fn plan_filter_reset_clears_both_searches_and_restarts_at_first_page() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.plan_query = "old".into();
        app.plan_lifecycle = "archived".into();
        app.filter = "local".into();
        app.plan_offset = 13;
        app.plan_page_offsets = vec![0, 13];
        app.entity = "selected_plan".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        click_plan_link(&mut app, &ctx, "Clear plan filters", false);
        assert!(app.plan_query.is_empty() && app.plan_lifecycle.is_empty() && app.filter.is_empty());
        assert_eq!(app.plan_offset, 0);
        assert_eq!(app.plan_page_offsets, vec![0]);
        assert_eq!(app.entity, "selected_plan");
    }

    #[test]
    fn plans_list_follows_server_next_offset_without_losing_selection_or_draft() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.plan_query = "desktop".into();
        app.plan_lifecycle = "active".into();
        app.plan_limit = 25;
        app.plan_request_query = app.plan_query.clone();
        app.plan_request_lifecycle = app.plan_lifecycle.clone();
        app.plan_request_limit = app.plan_limit;
        app.entity = "selected_plan".into();
        let response = json!({"success":true,"file_revision":"revision-a","plan":{
            "id":"selected_plan","title":"Selected plan","description":"","lifecycle":"active"
        }});
        app.plan_draft = PlanDraft::from_response(&response, "selected_plan", "");
        app.plan_draft
            .as_mut()
            .unwrap()
            .edited
            .insert("title".into(), json!("Unsaved title"));
        app.revision = "revision-a".into();
        app.snapshot_view = "Plans".into();
        app.snapshot = Some(json!({
            "success":true,"plans":[{"id":"first_plan"}],"offset":0,"limit":25,
            "has_more":true,"next_offset":13,"partial":true,"complete":false
        }));

        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 1200.0),
                )),
                ..Default::default()
            },
            |ui| app.coordination(ui, &ctx),
        );
        assert!(output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| {
                node.label().or_else(|| node.value())
                    == Some("Partial plan results; the complete matching list is not shown.")
            }));
        click_plan_link(&mut app, &ctx, "Next plans", false);

        assert_eq!(app.plan_offset, 13);
        assert!(app
            .operations
            .iter()
            .any(|operation| operation.label == "Plans"));
        assert_eq!(app.entity, "selected_plan");
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Unsaved title"
        );
    }

    #[test]
    fn plan_composer_can_close_and_reopen_without_losing_the_draft_or_submitting_it() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.drafts.new_plan = NewPlanItem {
            title: "Ship the readable workspace".into(),
            description: "Keep this exact unfinished draft.".into(),
            ..Default::default()
        };
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        click_plan_link(&mut app, &ctx, "Create a plan", false);
        click_plan_link(&mut app, &ctx, "Close editor", false);
        assert_eq!(app.drafts.new_plan.title, "Ship the readable workspace");
        assert_eq!(
            app.drafts.new_plan.description,
            "Keep this exact unfinished draft."
        );
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
        click_plan_link(&mut app, &ctx, "Create a plan", false);
        click_plan_link(&mut app, &ctx, "Create plan", false);
        let pending = app
            .pending
            .as_ref()
            .expect("Creation must still be reviewed");
        assert_eq!(pending.payload["args"]["root"], "/repo");
        assert_eq!(
            pending.payload["args"]["title"],
            "Ship the readable workspace"
        );
        assert_eq!(
            pending.payload["args"]["description"],
            "Keep this exact unfinished draft."
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn generated_plan_and_task_identities_are_distinct_and_schema_compatible() {
        let mut seen = std::collections::BTreeSet::new();
        for prefix in ["plan", "task"] {
            for _ in 0..100 {
                let id = new_plan_identity(prefix);
                let suffix = id.strip_prefix(&format!("{prefix}_")).unwrap();
                assert!(!suffix.is_empty() && suffix.len() <= 80);
                assert!(suffix.as_bytes()[0].is_ascii_alphanumeric());
                assert!(suffix
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-'));
                assert!(seen.insert(id));
            }
        }
    }

    #[test]
    fn plan_task_criteria_respects_the_dispatch_limit() {
        assert!(plan_task_criteria_fits(&"ž".repeat(12_000)));
        assert!(!plan_task_criteria_fits(&"ž".repeat(12_001)));
    }

    #[test]
    fn creation_uses_a_new_identity_and_preserves_exact_selected_plan_revision() {
        let form = NewPlanItem {
            title: "  Release the desktop  ".into(),
            description: "Keep every route usable".into(),
            criteria: "Fresh verification passes\nPrimary journeys are accessible".into(),
            pending_id: "task_new".into(),
        };
        assert_eq!(
            create_plan_request("/repo", "plan_new", &form),
            json!({"op":"plan_create","args":{
            "root":"/repo", "id":"plan_new", "title":"Release the desktop", "description":"Keep every route usable", "confirmed":true}})
        );
        assert_eq!(
            add_plan_task_request(
                "/repo",
                "plan_existing",
                "observed_revision",
                "task_new",
                &form
            ),
            json!({"op":"plan_task_create","args":{
            "root":"/repo", "id":"plan_existing", "revision":"observed_revision", "task_id":"task_new",
            "title":"Release the desktop", "description":"Keep every route usable", "criteria":"Fresh verification passes\nPrimary journeys are accessible", "confirmed":true}})
        );
    }
}
