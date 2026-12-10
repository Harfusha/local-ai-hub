use eframe::egui;
use serde_json::Value;

#[path = "i18n/inspector.rs"]
mod translations;

pub(super) const MAX_ROWS: usize = 12_000;

#[derive(Clone)]
pub(super) struct Row {
    pub(super) path: String,
    pub(super) value: String,
}

pub(super) fn flatten(value: &Value, path: &str, depth: usize, rows: &mut Vec<Row>) {
    if rows.len() >= MAX_ROWS {
        return;
    }
    if depth >= 16 {
        rows.push(Row {
            path: path.into(),
            value: "[Nested data omitted]".into(),
        });
        return;
    }
    match value {
        Value::Object(items) if !items.is_empty() => {
            for (key, item) in items {
                let next = if path.is_empty() {
                    key.clone()
                } else {
                    format!("{path}.{key}")
                };
                flatten(item, &next, depth + 1, rows);
                if rows.len() >= MAX_ROWS {
                    break;
                }
            }
        }
        Value::Array(items) if !items.is_empty() => {
            for (index, item) in items.iter().enumerate() {
                flatten(item, &format!("{path}[{index}]"), depth + 1, rows);
                if rows.len() >= MAX_ROWS {
                    break;
                }
            }
        }
        _ => {
            let value = value
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| value.to_string());
            rows.push(Row {
                path: path.into(),
                value,
            });
        }
    }
}

const MAX_DETAIL_TEXT: usize = 8_000;
const MAX_DETAIL_ITEMS: usize = 32;
const TASK_INPUT_PATHS: &[&str] = &[
    "/input",
    "/request",
    "/request_payload",
    "/prompt",
    "/payload/input",
    "/data/input",
];
const TASK_OUTPUT_PATHS: &[&str] = &[
    "/output",
    "/response",
    "/response_payload",
    "/result",
    "/payload/output",
    "/data/output",
];

fn task_activity(view: &str, record: &Value) -> bool {
    matches!(
        view,
        "Home" | "Activity" | "Agent event stream" | "Telemetry history"
    ) && ["/action", "/kind", "/event_type", "/title", "/name"]
        .iter()
        .filter_map(|path| record.pointer(path).and_then(Value::as_str))
        .any(|value| value == "local_ai_task")
}

fn has_task_payload(record: &Value, paths: &[&str]) -> bool {
    paths
        .iter()
        .filter_map(|path| record.pointer(path))
        .any(|value| !value.is_null())
}

pub(super) fn task_payload_missing(view: &str, record: &Value) -> bool {
    let safe = sanitized_record(record);
    task_activity(view, &safe)
        && (!has_task_payload(&safe, TASK_INPUT_PATHS)
            || !has_task_payload(&safe, TASK_OUTPUT_PATHS))
}

#[derive(Debug, PartialEq)]
struct DetailSection {
    title: &'static str,
    items: Vec<String>,
    total: usize,
    is_list: bool,
}

#[derive(Debug, PartialEq)]
pub(super) struct RecordDetail {
    title: String,
    kind: String,
    status: String,
    verification: Option<&'static str>,
    facts: Vec<(&'static str, String)>,
    sections: Vec<DetailSection>,
}

/// Reuse the trace policy for every record, including credential-shaped text
/// embedded in a JSON string. Plain token values are credentials; token counts
/// (tokens_used, prompt_tokens, etc.) remain useful operational metadata.
pub(super) fn sanitized_record(value: &Value) -> Value {
    fn embedded(value: &Value, depth: usize) -> Value {
        if depth >= 16 {
            return Value::String("[Nested data omitted]".into());
        }
        match value {
            Value::Object(fields) => Value::Object(
                fields
                    .iter()
                    .map(|(key, value)| {
                        let compact: String = key
                            .chars()
                            .filter(|character| character.is_ascii_alphanumeric())
                            .flat_map(char::to_lowercase)
                            .collect();
                        let value = if matches!(
                            compact.as_str(),
                            "token" | "auth" | "accesskey" | "signingkey"
                        ) {
                            Value::String("[redacted]".into())
                        } else {
                            embedded(value, depth + 1)
                        };
                        (key.clone(), value)
                    })
                    .collect(),
            ),
            Value::Array(items) => {
                Value::Array(items.iter().map(|item| embedded(item, depth + 1)).collect())
            }
            Value::String(text)
                if text.trim_start().starts_with('{') || text.trim_start().starts_with('[') =>
            {
                if text.len() > 64_000 {
                    return Value::String("[Large encoded content omitted]".into());
                }
                match serde_json::from_str::<Value>(text) {
                    Ok(decoded) => embedded(&decoded, depth + 1),
                    Err(_) if contains_inline_credentials(text) => {
                        Value::String("[Unparsed credential-shaped content omitted]".into())
                    }
                    Err(_) => value.clone(),
                }
            }
            Value::String(text) if contains_inline_credentials(text) => {
                Value::String("[redacted potential credentials]".into())
            }
            _ => value.clone(),
        }
    }
    crate::trace::sanitize(&embedded(value, 0))
}

fn contains_inline_credentials(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    let flags = [
        "--password ",
        "--token ",
        "--api-key ",
        "--secret ",
        "--password=",
        "--token=",
        "--api-key=",
        "--secret=",
    ]
    .iter()
    .any(|marker| lower.contains(marker));
    let compact = lower
        .chars()
        .filter(|c| !c.is_whitespace())
        .collect::<String>();
    let embedded_fields = [
        "\"password\":",
        "\"api_key\":",
        "\"apikey\":",
        "\"token\":",
        "\"access_token\":",
        "\"authorization\":",
        "\"cookie\":",
        "\"secret\":",
    ]
    .iter()
    .any(|marker| compact.contains(marker));
    let url_credentials = lower.split("://").skip(1).any(|rest| {
        let authority = rest
            .split(['/', '?', '#', ' ', '\n', '\r'])
            .next()
            .unwrap_or("");
        authority
            .split_once('@')
            .is_some_and(|(userinfo, _)| userinfo.contains(':'))
    });
    flags || embedded_fields || url_credentials
}

fn bounded_text(text: &str, limit: usize) -> String {
    let mut chars = text.chars();
    let mut result: String = chars.by_ref().take(limit).collect();
    if chars.next().is_some() {
        result.push_str("… [display shortened]");
    }
    result
}

fn scalar(value: &Value) -> Option<String> {
    match value {
        Value::String(text) if !text.trim().is_empty() => {
            Some(bounded_text(text.trim(), MAX_DETAIL_TEXT))
        }
        Value::Bool(value) => Some(if *value { "Yes" } else { "No" }.into()),
        Value::Number(value) => Some(value.to_string()),
        _ => None,
    }
}

fn first(record: &Value, paths: &[&str]) -> Option<String> {
    paths
        .iter()
        .find_map(|path| record.pointer(path).and_then(scalar))
}

fn humanize(value: &str) -> String {
    let value = value.replace(['_', '-'], " ");
    let mut chars = value.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
        None => value,
    }
}

fn item_summary(value: &Value) -> Option<String> {
    if let Some(text) = scalar(value) {
        return Some(text);
    }
    let mut title = first(
        value,
        &[
            "/title",
            "/criterion",
            "/description",
            "/summary",
            "/label",
            "/name",
            "/path",
            "/root",
            "/repository_root",
            "/workspace",
            "/source",
            "/task_id",
            "/record_id",
            "/evidence_id",
            "/receipt_id",
            "/id",
            "/kind",
        ],
    )?;
    if let (Some(plan), Some(task)) = (value["plan_id"].as_str(), value["task_id"].as_str()) {
        title = format!("{plan} / {task}");
    }
    let state = first(value, &["/status", "/state", "/outcome"]);
    let summary = match state {
        Some(state) => format!("{title} · {}", humanize(&state)),
        None => title,
    };
    Some(match value["root_available"].as_bool() {
        Some(true) => format!("{summary} · Available"),
        Some(false) => format!("{summary} · Missing"),
        None => summary,
    })
}

fn projection(view: &str, record: &Value) -> RecordDetail {
    let safe = sanitized_record(record);
    let kind = match view {
        "Tasks" | "Run history" | "Plan board" | "Session briefing" => "Task",
        "Plans" => "Plan",
        "Projects" => "Project",
        "Memory" => "Memory",
        "Async jobs" | "Scheduler queue" | "Scheduler running" => "Background job",
        "Work orders" => "Work order",
        "Requests" | "Active requests" | "Recovery journal" => "Request",
        "Trace index" => "Trace",
        "Recent errors" => "Error",
        "File leases" => "File reservation",
        "Semaphores" => "Shared resource",
        "Search workspaces" => "Search workspace",
        "Model inventory" | "Resident inventory" | "Ollama management" => "Model",
        "Incidents" => "Incident",
        "Commands" => "Command",
        "Process sessions" => "Process session",
        "Worktrees" => "Worktree",
        "Activity" | "Agent event stream" | "Telemetry history" => "Event",
        _ => view,
    };
    let view_title = match view {
        "Trace index" => first(&safe, &["/title", "/name", "/action"]),
        "Model inventory" => first(&safe, &["/title", "/name", "/id"]),
        _ => None,
    };
    let title = view_title
        .or_else(|| {
            first(
                &safe,
                &[
                    "/title",
                    "/name",
                    "/goal",
                    "/contract/goal",
                    "/key",
                    "/project",
                    "/action",
                    "/error_type",
                    "/component",
                    "/model",
                    "/purpose",
                ],
            )
        })
        .or_else(|| first(&safe, &["/kind", "/event_type"]).map(|kind| humanize(&kind)))
        .unwrap_or_else(|| format!("{kind} details"));
    let title = if task_activity(view, &safe) && title == "local_ai_task" {
        "Local AI task".into()
    } else {
        title
    };
    let full_title = title.clone();
    let title = bounded_text(&title, 220);
    let status = if view == "Model inventory" && safe["id"].as_str().is_some() {
        "Reported in library".into()
    } else if view == "Resident inventory" && safe["name"].as_str().is_some() {
        "In memory at last refresh".into()
    } else if view == "Active requests" && safe["age_ms"].as_u64().is_some() {
        "Active at last refresh".into()
    } else if view == "Requests" {
        crate::records::request_outcome(&safe)
    } else {
        first(&safe, &["/work_status", "/status", "/state", "/lifecycle"])
            .map(|status| humanize(&status))
            .unwrap_or_else(|| match safe["success"].as_bool() {
                Some(true) => "Succeeded".into(),
                Some(false) => "Failed".into(),
                None => "Status unavailable".into(),
            })
    };
    let verification = match safe["verified"].as_bool() {
        Some(true) => Some("Verified"),
        Some(false) => Some("Not verified"),
        None if matches!(
            view,
            "Tasks" | "Run history" | "Plan board" | "Session briefing"
        ) =>
        {
            Some("Verification not reported")
        }
        None => None,
    };
    let mut facts = Vec::new();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    for (label, paths) in [
        ("Project", &["/project", "/project_name"][..]),
        (
            "Repository",
            &[
                "/root",
                "/repository_root",
                "/context/repository_root",
                "/context/root",
                "/cwd",
            ],
        ),
        ("Path", &["/path"]),
        ("Branch", &["/branch"]),
        ("Task ID", &["/task_id"]),
        ("Plan ID", &["/plan_id"]),
        ("Request ID", &["/request_id"]),
        ("Trace ID", &["/trace_id"]),
        ("Job ID", &["/job_id"]),
        ("Record ID", &["/record_id", "/id"]),
        ("Work order ID", &["/work_id"]),
        ("Incident ID", &["/incident_id"]),
        ("Reservation ID", &["/lease_id"]),
        ("Session ID", &["/session_id"]),
        ("Agent", &["/agent", "/agent_name"]),
        ("Owner", &["/owner"]),
        ("Accountable role", &["/accountable_role"]),
        ("Model", &["/model"]),
        ("Source", &["/source", "/provenance"]),
        ("Scope", &["/scope", "/contract/scope"]),
        ("Phase", &["/phase", "/work_phase", "/checkpoint/phase"]),
        ("Risk", &["/risk_profile", "/contract/risk_profile"]),
        ("Updated", &["/updated_at", "/last_seen"]),
        ("Created", &["/created_at", "/started_at"]),
        ("Expires", &["/expires_at"]),
        ("Age (ms)", &["/age_ms"]),
        ("Duration (ms)", &["/duration_ms"]),
        ("Duration (seconds)", &["/duration_seconds"]),
        ("Wait (ms)", &["/wait_ms"]),
        ("Service time (ms)", &["/service_ms"]),
        ("HTTP status", &["/status_code"]),
        ("Error type", &["/error_type", "/error_class"]),
        ("Operation", &["/operation", "/operation_class"]),
        ("Occurrences", &["/count"]),
        ("Attempts", &["/attempts"]),
        ("Recovered", &["/recovered_count"]),
        ("Calls", &["/calls", "/requests"]),
        ("Failures", &["/failures"]),
        (
            "Tokens used",
            &["/tokens_used", "/checkpoint/state_data/tokens_used"],
        ),
        ("Confidence", &["/confidence"]),
        ("Files", &["/files"]),
        ("Documents", &["/documents"]),
        ("Chunks", &["/chunks"]),
        ("Context length", &["/context_length", "/num_ctx"]),
        ("Quantization", &["/quantization"]),
        ("Parameter size", &["/parameter_size"]),
        ("Model size (GB)", &["/size_gb"]),
        ("VRAM (MB)", &["/vram_mb"]),
        ("Active slots", &["/active_count"]),
        ("Capacity", &["/capacity"]),
        ("Waiting", &["/queue_length"]),
    ] {
        if let Some((path, value)) = paths.iter().find_map(|path| {
            safe.pointer(path)
                .filter(|value| !value.is_null())
                .map(|value| (*path, value))
        }) {
            if label == "HTTP status" && value.as_u64() == Some(0) {
                continue;
            }
            let value = match label {
                "Created" | "Updated" | "Expires" => {
                    crate::records::relative_time(path.trim_start_matches('/'), value, now)
                        .unwrap_or_else(|| crate::records::display(value))
                }
                _ => first(&safe, paths).unwrap_or_else(|| crate::records::display(value)),
            };
            facts.push((label, value));
        }
    }
    let mut sections = Vec::new();
    if full_title != title && safe.get("title").is_some() {
        sections.push(DetailSection {
            title: "Title",
            items: vec![full_title],
            total: 1,
            is_list: false,
        });
    }
    let task_event = task_activity(view, &safe);
    if task_event {
        for (title, paths) in [
            ("Task input", TASK_INPUT_PATHS),
            ("Task output", TASK_OUTPUT_PATHS),
        ] {
            let value = paths
                .iter()
                .filter_map(|path| safe.pointer(path))
                .find(|value| !value.is_null());
            let text = if let Some(value) = value {
                value.as_str().map(str::to_owned).unwrap_or_else(|| {
                    serde_json::to_string_pretty(value).unwrap_or_else(|_| value.to_string())
                })
            } else {
                "Unavailable in this Activity record.".into()
            };
            sections.push(DetailSection {
                title,
                items: vec![bounded_text(&text, MAX_DETAIL_TEXT)],
                total: 1,
                is_list: false,
            });
        }
    }
    for (section_title, paths) in [
        ("Goal", &["/goal", "/contract/goal"][..]),
        (
            "Description",
            &["/description", "/contract/description", "/summary"],
        ),
        ("Content", &["/content", "/value", "/text", "/body"]),
        (
            "Needs attention",
            &[
                "/blocker",
                "/checkpoint/blocker",
                "/wait_reason",
                "/waiting_reason",
                "/blocked_reason",
            ],
        ),
        ("Next step", &["/next_action", "/checkpoint/next_action"]),
        (
            "Error",
            &[
                "/safe_message",
                "/redacted_message",
                "/error/safe_message",
                "/error/message",
                "/last_error_short",
                "/error",
            ],
        ),
        ("Cause", &["/cause", "/root_cause"]),
        ("Resolution", &["/resolution", "/verified_fix", "/fix"]),
        ("Command", &["/command"]),
        ("Detail", &["/detail", "/active_detail"]),
        ("Review", &["/review_scope"]),
    ] {
        if let Some(text) = first(&safe, paths) {
            if text != title || section_title != "Goal" {
                sections.push(DetailSection {
                    title: section_title,
                    items: vec![text],
                    total: 1,
                    is_list: false,
                });
            }
        }
    }
    for (title, paths) in [
        ("Blockers", &["/blockers", "/checkpoint/blockers"][..]),
        (
            "Acceptance criteria",
            &["/acceptance_criteria", "/contract/acceptance_criteria"][..],
        ),
        ("Constraints", &["/constraints", "/contract/constraints"]),
        ("Outside scope", &["/non_goals", "/contract/non_goals"]),
        ("Dependencies", &["/depends_on", "/dependencies"]),
        (
            "Evidence references",
            &["/evidence", "/evidence_ids", "/checkpoint/evidence_ids"],
        ),
        (
            "Verification receipts",
            &["/receipts", "/verification_receipts"],
        ),
        (
            "Affected paths",
            &["/affected_paths", "/checkpoint/affected_paths"],
        ),
        ("Sources", &["/sources"]),
        ("Specification references", &["/spec_refs"]),
        ("Results", &["/results"]),
        ("Workspaces", &["/workspaces"]),
    ] {
        if let Some(items) = paths
            .iter()
            .find_map(|path| safe.pointer(path).and_then(Value::as_array))
        {
            let rendered: Vec<String> = items
                .iter()
                .take(MAX_DETAIL_ITEMS)
                .filter_map(item_summary)
                .collect();
            if !items.is_empty() && rendered.is_empty() {
                sections.push(DetailSection {
                    title,
                    items: vec!["Details are available in the technical record below.".into()],
                    total: items.len(),
                    is_list: true,
                });
            } else {
                sections.push(DetailSection {
                    title,
                    items: rendered,
                    total: items.len(),
                    is_list: true,
                });
            }
        }
    }
    RecordDetail {
        title,
        kind: kind.into(),
        status,
        verification,
        facts,
        sections,
    }
}

/// Purpose-built, read-only detail content. The caller retains ownership of
/// navigation and server-authorized actions for this exact record and scope.
pub(super) fn render_record(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    view: &str,
    record: &Value,
) {
    let detail = render_record_header(ui, locale, view, record);
    render_record_body(ui, locale, record, &detail);
}

pub(super) fn render_record_header(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    view: &str,
    record: &Value,
) -> RecordDetail {
    let detail = projection(view, record);
    ui.scope(|ui| {
        ui.set_max_width(ui.available_width().min(1040.0));
        ui.add(egui::Label::new(crate::theme::title(&detail.title, 24.0)).wrap());
        ui.add_space(3.0);
        ui.horizontal_wrapped(|ui| {
            crate::theme::section(ui, translations::display(locale, &detail.kind));
            let status_color = crate::theme::state_color(ui, &detail.status);
            crate::theme::badge(
                ui,
                translations::display(locale, &detail.status),
                status_color,
            );
            if let Some(verification) = detail.verification {
                let color = if verification == "Verified" {
                    crate::theme::status_color(ui, Some(true))
                } else {
                    crate::theme::muted(ui)
                };
                crate::theme::badge(ui, translations::text(locale, verification), color);
            }
        });
    });
    ui.add_space(8.0);
    detail
}

pub(super) fn render_record_body(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    record: &Value,
    detail: &RecordDetail,
) {
    ui.set_max_width(ui.available_width().min(1040.0));
    let is_next_step = |section: &&DetailSection| {
        matches!(section.title, "Needs attention" | "Blockers" | "Next step")
            && !section.items.is_empty()
    };
    for section in detail.sections.iter().filter(is_next_step) {
        render_section(ui, locale, section);
    }
    // The contract is actionable context: keep it ahead of repository paths
    // and other metadata on the full-page inspector.
    for section in detail
        .sections
        .iter()
        .filter(|section| section.title == "Acceptance criteria")
    {
        render_section(ui, locale, section);
    }
    for section in detail
        .sections
        .iter()
        .filter(|section| matches!(section.title, "Task input" | "Task output"))
    {
        render_section(ui, locale, section);
    }
    let mut context: Vec<_> = detail
        .facts
        .iter()
        .filter(|(label, _)| !label.ends_with(" ID"))
        .collect();
    context.sort_by_key(|(label, _)| match *label {
        "Owner" | "Accountable role" => 0,
        "Phase" | "Model" | "HTTP status" => 1,
        "Duration (ms)" | "Duration (seconds)" | "Updated" => 2,
        "Repository" | "Path" => 4,
        _ => 3,
    });
    let identifiers: Vec<_> = detail
        .facts
        .iter()
        .filter(|(label, _)| label.ends_with(" ID"))
        .collect();
    if !context.is_empty() {
        ui.add_space(18.0);
        crate::theme::section(ui, translations::text(locale, "At a glance"));
        ui.add_space(4.0);
        render_facts(ui, locale, "record_context", &context);
    }
    for section in detail.sections.iter().filter(|section| {
        !is_next_step(section)
            && section.title != "Acceptance criteria"
            && !matches!(section.title, "Task input" | "Task output")
    }) {
        render_section(ui, locale, section);
    }
    if !identifiers.is_empty() {
        ui.add_space(14.0);
        ui.separator();
        egui::CollapsingHeader::new(translations::text(locale, "Record identifiers"))
            .id_salt("record_identifiers")
            .show(ui, |ui| {
                render_facts(ui, locale, "record_identity", &identifiers)
            });
    }
    ui.add_space(14.0);
    egui::CollapsingHeader::new(translations::text(locale, "Technical details"))
        .id_salt("record_technical")
        .show(ui, |ui| {
            ui.small(translations::text(
                locale,
                "Credential-shaped values are redacted. Review the content before sharing it.",
            ));
            let text = serde_json::to_string_pretty(&sanitized_record(record)).unwrap_or_default();
            if crate::theme::quiet_button(ui, translations::text(locale, "Copy redacted record"))
                .clicked()
            {
                ui.ctx().copy_text(text.clone());
            }
            let visible = bounded_text(&text, 64_000);
            ui.add(egui::Label::new(egui::RichText::new(visible).monospace()).wrap());
        });
}

fn render_facts(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    id: &str,
    facts: &[&(&str, String)],
) {
    let columns = if ui.available_width() >= 840.0 {
        3
    } else if ui.available_width() >= 460.0 {
        2
    } else {
        1
    };
    ui.push_id(id, |ui| {
        let compact: Vec<_> = facts
            .iter()
            .copied()
            .filter(|(label, _)| !matches!(*label, "Repository" | "Path"))
            .collect();
        for row in compact.chunks(columns) {
            ui.columns(columns.min(row.len()), |columns| {
                for (ui, (label, value)) in columns.iter_mut().zip(row.iter().copied()) {
                    ui.scope(|ui| {
                        ui.spacing_mut().item_spacing.y = 3.0;
                        ui.label(
                            egui::RichText::new(translations::display(locale, label))
                                .size(12.0)
                                .color(crate::theme::muted(ui)),
                        );
                        ui.add(egui::Label::new(crate::theme::title(value, 14.0)).wrap());
                    });
                }
            });
            ui.add_space(10.0);
        }
        for (label, value) in facts
            .iter()
            .copied()
            .filter(|(label, _)| matches!(*label, "Repository" | "Path"))
        {
            ui.scope(|ui| {
                ui.spacing_mut().item_spacing.y = 3.0;
                ui.label(
                    egui::RichText::new(translations::display(locale, label))
                        .size(12.0)
                        .color(crate::theme::muted(ui)),
                );
                ui.add(egui::Label::new(value).wrap());
            });
            ui.add_space(8.0);
        }
    });
}

fn render_section(ui: &mut egui::Ui, locale: crate::settings::Locale, section: &DetailSection) {
    ui.add_space(14.0);
    let emphasis = match section.title {
        "Needs attention" | "Blockers" => Some(ui.visuals().warn_fg_color),
        "Error" => Some(ui.visuals().error_fg_color),
        "Next step" => Some(crate::theme::accent(ui)),
        _ => None,
    };
    let body = |ui: &mut egui::Ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.label(crate::theme::title(
                translations::text(locale, section.title),
                15.0,
            ));
            if section.is_list && section.total > 0 {
                ui.label(
                    egui::RichText::new(format!("({})", section.total))
                        .size(12.0)
                        .color(crate::theme::muted(ui)),
                );
            }
        });
        ui.add_space(3.0);
        if section.items.is_empty() {
            ui.label(egui::RichText::new(translations::text(locale, "None recorded")).weak());
        }
        for (index, item) in section.items.iter().enumerate() {
            if section.is_list {
                ui.horizontal_top(|ui| {
                    ui.label(
                        egui::RichText::new(format!("{}.", index + 1))
                            .color(crate::theme::muted(ui)),
                    );
                    ui.add(egui::Label::new(localize_section_item(locale, item)).wrap());
                });
                ui.add_space(4.0);
            } else {
                ui.add(egui::Label::new(localize_section_item(locale, item)).wrap());
            }
        }
        if section.total > section.items.len() {
            ui.small(
                translations::text(locale, "Showing {shown} of {total} entries. See the redacted technical record for the returned collection.")
                    .replace("{shown}", &section.items.len().to_string())
                    .replace("{total}", &section.total.to_string()),
            );
        }
    };
    if let Some(color) = emphasis {
        let response = egui::Frame::new()
            .fill(color.gamma_multiply(if ui.visuals().dark_mode { 0.09 } else { 0.05 }))
            .corner_radius(8)
            .inner_margin(egui::Margin::symmetric(14, 12))
            .show(ui, body)
            .response;
        let accent = egui::Rect::from_min_max(
            response.rect.min + egui::vec2(0.0, 9.0),
            egui::pos2(response.rect.left() + 3.0, response.rect.bottom() - 9.0),
        );
        ui.painter().rect_filled(accent, 2.0, color);
    } else {
        body(ui);
    }
}

fn localize_section_item(locale: crate::settings::Locale, item: &str) -> &str {
    match item {
        "Unavailable in this Activity record."
        | "Details are available in the technical record below." => {
            translations::display(locale, item)
        }
        _ => item,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn installed_model_details_use_the_exact_inventory_identifier() {
        let model = projection(
            "Model inventory",
            &json!({"id":"library/qwen3:8b-q4_K_M", "object":"model", "owned_by":"ollama"}),
        );
        assert_eq!(model.title, "library/qwen3:8b-q4_K_M");

        let request = projection("Requests", &json!({"id":"request-1"}));
        assert_eq!(request.title, "Request details");
    }

    #[test]
    fn task_activity_shows_redacted_input_and_output_before_technical_details() {
        let detail = projection(
            "Home",
            &json!({
                "action":"local_ai_task",
                "status_code":0,
                "created_at":std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64()-30.0,
                "input":{"prompt":"summarize this", "api_key":"secret"},
                "output":{"text":"summary"}
            }),
        );
        let section = |title| {
            detail
                .sections
                .iter()
                .find(|section| section.title == title)
                .unwrap()
        };
        assert!(section("Task input").items[0].contains("summarize this"));
        assert!(!section("Task input").items[0].contains("secret"));
        assert!(section("Task output").items[0].contains("summary"));
        assert!(!detail
            .facts
            .iter()
            .any(|(label, _)| *label == "HTTP status"));
        assert!(detail
            .facts
            .iter()
            .any(|(label, value)| { *label == "Created" && value.ends_with("sec ago") }));
        assert!(detail
            .sections
            .iter()
            .any(|section| section.title == "Task input"));

        let missing = projection("Home", &json!({"action":"local_ai_task"}));
        for title in ["Task input", "Task output"] {
            assert!(missing.sections.iter().any(|section| {
                section.title == title && section.items[0] == "Unavailable in this Activity record."
            }));
        }
        assert!(task_payload_missing(
            "Activity",
            &json!({"action":"local_ai_task"})
        ));
        assert!(!task_payload_missing(
            "Activity",
            &json!({"action":"local_ai_task","input":"prompt","output":"answer"})
        ));
    }

    #[test]
    fn task_activity_recognizes_the_visible_operation_title_or_name() {
        for record in [
            json!({
                "title":"local_ai_task",
                "input":{"prompt":"title input"},
                "output":{"text":"title output"}
            }),
            json!({
                "name":"local_ai_task",
                "request":{"prompt":"name input"},
                "response":{"text":"name output"}
            }),
        ] {
            let detail = projection("Home", &record);
            assert!(detail.sections.iter().any(|section| {
                section.title == "Task input" && section.items[0].contains("input")
            }));
            assert!(detail.sections.iter().any(|section| {
                section.title == "Task output" && section.items[0].contains("output")
            }));
        }
    }

    #[test]
    fn task_activity_humanizes_the_local_ai_task_title() {
        let detail = projection("Activity", &json!({"action":"local_ai_task"}));
        assert_eq!(detail.title, "Local AI task");
    }

    #[test]
    fn inspector_keeps_next_steps_and_criteria_ahead_of_context_paths() {
        let context = egui::Context::default();
        context.enable_accesskit();
        crate::theme::install(&context);
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            ui.set_width(620.0);
            render_record(
                ui,
                crate::settings::Locale::English,
                "Tasks",
                &json!({
                    "title":"Review the current result", "status":"active", "owner":"Reviewer",
                    "root":format!("/workspace/{}", "long-repository-path/".repeat(30)),
                    "checkpoint":{"next_action":"Compare the output with the contract"},
                    "contract":{"acceptance_criteria":["All returned records retain their exact identity"]}
                }),
            );
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let top = |label: &str| {
            update
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label() == Some(label) || node.value() == Some(label))
                        .then(|| node.bounds().map(|bounds| bounds.y0))
                        .flatten()
                })
                .unwrap_or_else(|| panic!("Missing inspector content: {label}"))
        };
        assert!(top("Next step") < top("Acceptance criteria"));
        assert!(top("Acceptance criteria") < top("At a glance"));
        assert!(top("Owner") < top("Repository"));
    }

    #[test]
    fn trace_projection_titles_the_action_and_keeps_exact_identity_in_facts() {
        let record = json!({
            "action":"/api/native-qa/progressive-fixture",
            "project":"Workspace sample",
            "trace_id":"trace_exact_42",
            "request_id":"request_exact_42",
            "status":"running"
        });
        let detail = projection("Trace index", &record);
        assert_eq!(detail.title, "/api/native-qa/progressive-fixture");
        assert!(detail
            .facts
            .contains(&("Project", "Workspace sample".into())));
        assert!(detail
            .facts
            .contains(&("Trace ID", "trace_exact_42".into())));
        assert!(detail
            .facts
            .contains(&("Request ID", "request_exact_42".into())));
    }

    #[test]
    fn task_projection_keeps_goal_blocker_next_step_and_verified_state_distinct() {
        let record = json!({"task_id":"task_a", "status":"completed", "contract":{"goal":"Fix indexing", "acceptance_criteria":["Index updates after a source change"]}, "checkpoint":{"next_action":"Review the result", "blocker":"Awaiting verification"}, "tokens_used":0});
        let detail = projection("Tasks", &record);
        assert_eq!(detail.title, "Fix indexing");
        assert_eq!(detail.status, "Completed");
        assert_eq!(detail.verification, Some("Verification not reported"));
        assert!(detail.facts.contains(&("Tokens used", "0".into())));
        assert!(detail
            .sections
            .iter()
            .any(|s| s.title == "Needs attention" && s.items == ["Awaiting verification"]));
        assert!(detail
            .sections
            .iter()
            .any(|s| s.title == "Acceptance criteria" && s.total == 1));
        let mut verified = record.clone();
        verified["verified"] = json!(true);
        assert_eq!(
            projection("Tasks", &verified).verification,
            Some("Verified")
        );
    }

    #[test]
    fn record_redaction_handles_nested_and_encoded_credentials_without_erasing_metrics() {
        let raw = json!({"token":"plain-token", "tokens_used":42, "error":"{\"api_key\":\"encoded-secret\",\"message\":\"Failed\"}", "nested":{"password":"nested-secret"}, "description":"Authorization: Bearer header-secret"});
        let safe = sanitized_record(&raw);
        let text = safe.to_string();
        for secret in [
            "plain-token",
            "encoded-secret",
            "nested-secret",
            "header-secret",
        ] {
            assert!(!text.contains(secret));
        }
        assert_eq!(safe["tokens_used"], 42);
        assert_eq!(safe["error"]["message"], "Failed");
        assert_eq!(raw["token"], "plain-token");
        assert!(!format!("{:?}", projection("Recent errors", &raw)).contains("secret"));
    }

    #[test]
    fn checkpoint_contract_and_cross_plan_dependencies_keep_their_meaning() {
        let record = json!({
            "status":"awaiting_verification",
            "contract":{
                "goal":"Finish the search experience",
                "description":"Use the selected repository throughout.",
                "constraints":["Preserve exact scope"],
                "non_goals":["Changing model defaults"],
                "scope":"repository"
            },
            "checkpoint":{
                "phase":"review",
                "next_action":"Run the scoped search checks",
                "blockers":["Awaiting source permission"],
                "affected_paths":["desktop/src/views/knowledge.rs"],
                "evidence_ids":["evidence_17"]
            },
            "depends_on":[{"plan_id":"plan_other", "task_id":"task_source"}]
        });
        let detail = projection("Tasks", &record);
        for (name, expected) in [
            ("Description", "Use the selected repository throughout."),
            ("Constraints", "Preserve exact scope"),
            ("Outside scope", "Changing model defaults"),
            ("Blockers", "Awaiting source permission"),
            ("Next step", "Run the scoped search checks"),
            ("Affected paths", "desktop/src/views/knowledge.rs"),
            ("Evidence references", "evidence_17"),
            ("Dependencies", "plan_other / task_source"),
        ] {
            assert!(
                detail
                    .sections
                    .iter()
                    .any(|section| section.title == name && section.items == [expected]),
                "missing {name}"
            );
        }
        assert!(detail.facts.contains(&("Scope", "repository".into())));
        assert!(detail.facts.contains(&("Phase", "review".into())));
        assert_eq!(detail.verification, Some("Verification not reported"));
    }

    #[test]
    fn redaction_preserves_plain_brackets_and_omits_malformed_or_large_credential_payloads() {
        let raw = json!({
            "summary":"[review] Continue with validation",
            "command":"tool --api-key command-credential inspect",
            "message":"Failed: {\"password\" \n: \"broken-credential\"",
            "url":"https://user:url-credential@example.invalid/path",
            "body":format!("{{\"api_key\":\"large-credential\",\"padding\":\"{}\"}}", "x".repeat(64_000)),
        });
        let safe = sanitized_record(&raw);
        assert_eq!(safe["summary"], raw["summary"]);
        for value in [
            "command-credential",
            "broken-credential",
            "url-credential",
            "large-credential",
        ] {
            assert!(!safe.to_string().contains(value));
        }
        assert_eq!(safe, sanitized_record(&safe));
    }

    #[test]
    fn details_are_accessible_and_wrap_long_content_in_narrow_panels() {
        let context = egui::Context::default();
        context.enable_accesskit();
        let record = json!({
            "goal":"Review a long-running indexing task",
            "status":"blocked",
            "root":format!("/workspace/{}", "repository/".repeat(30)),
            "checkpoint":{"blockers":["Awaiting review"],"next_action":"Inspect the source"},
            "acceptance_criteria":["The scoped result remains readable in a small window"],
            "description":"Authorization: Bearer never-show-this-value",
            "token":"never-show-this-value"
        });
        let mut rendered_width = 0.0;
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            ui.set_width(340.0);
            render_record(ui, crate::settings::Locale::English, "Tasks", &record);
            rendered_width = ui.min_rect().width();
        });
        assert!(
            rendered_width <= 341.0,
            "detail overflowed to {rendered_width}"
        );
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        let text = labels.join("\n");
        assert!(text.contains("Review a long-running indexing task"));
        assert!(text.contains("Awaiting review"));
        assert!(text.contains("Acceptance criteria"));
        assert!(text.contains("Technical details"));
        assert!(!text.contains("never-show-this-value"));
    }

    #[test]
    fn absent_status_and_collections_are_not_reported_as_success_or_empty() {
        let detail = projection("Tasks", &json!({"goal":"Review"}));
        assert_eq!(detail.status, "Status unavailable");
        assert!(!detail
            .sections
            .iter()
            .any(|section| section.title == "Acceptance criteria"));
        let empty = projection("Tasks", &json!({"acceptance_criteria":[]}));
        assert!(empty
            .sections
            .iter()
            .any(|section| section.title == "Acceptance criteria" && section.total == 0));
    }

    #[test]
    fn criteria_collections_are_bounded_and_preserve_reported_total() {
        let items: Vec<Value> = (0..50)
            .map(|i| json!({"criterion":format!("Criterion {i}"), "status":"missing"}))
            .collect();
        let detail = projection("Tasks", &json!({"acceptance_criteria":items}));
        let section = detail
            .sections
            .iter()
            .find(|section| section.title == "Acceptance criteria")
            .unwrap();
        assert_eq!(section.total, 50);
        assert_eq!(section.items.len(), MAX_DETAIL_ITEMS);
        assert_eq!(section.items[0], "Criterion 0 · Missing");
        assert_eq!(bounded_text("žluťoučký", 3), "žlu… [display shortened]");
    }
}
