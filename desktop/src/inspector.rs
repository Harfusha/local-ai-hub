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

fn execution_profile_section(
    locale: crate::settings::Locale,
    record: &Value,
) -> Option<DetailSection> {
    let profile = TASK_OUTPUT_PATHS
        .iter()
        .filter_map(|path| record.pointer(path))
        .find_map(|output| output.get("execution_profile"))?;
    let adjustment = profile.get("context_adjustment")?;
    if !adjustment.is_object() {
        return None;
    }
    let t = |key| translations::text(locale, key);
    let context = |key: &str| {
        adjustment[key]
            .as_u64()
            .filter(|value| *value > 0)
            .map(|value| format!("{value} {}", t("tokens")))
            .unwrap_or_else(|| t("Not reported").into())
    };
    let mut items = vec![
        format!("{}: {}", t("Planned context before resource limit"), context("pre_resource_num_ctx")),
        format!("{}: {}", t("Effective generation context"), context("effective_num_ctx")),
    ];
    if let Some(changed) = adjustment["changed"].as_bool() {
        items.push(format!(
            "{}: {}",
            t("Context changed by resource policy"),
            t(if changed { "Yes" } else { "No" }),
        ));
    }
    if let Some(reasons) = adjustment["reasons"].as_array() {
        let reasons = reasons
            .iter()
            .filter_map(Value::as_str)
            .filter(|reason| !reason.trim().is_empty())
            .take(8)
            .map(|reason| context_adjustment_reason(locale, reason))
            .collect::<Vec<_>>();
        if !reasons.is_empty() {
            items.push(format!(
                "{}: {}",
                t("Context adjustment reasons"),
                bounded_text(&reasons.join("; "), 500),
            ));
        }
    }
    items.push(format!(
        "{}: {}",
        t("Free VRAM reported when context was planned"),
        adjustment["vram_free_mb"]
            .as_u64()
            .map(|value| format!("{value} MB"))
            .unwrap_or_else(|| t("Not reported").into()),
    ));
    if let Some(factor) = adjustment["context_budget_factor"].as_f64().filter(|v| v.is_finite()) {
        items.push(format!("{}: {factor:.2}", t("Context budget factor")));
    }
    Some(DetailSection {
        title: "Execution context",
        total: items.len(),
        items,
        is_list: false,
    })
}

fn context_adjustment_reason(locale: crate::settings::Locale, reason: &str) -> &'static str {
    let label = match reason {
        "vram_headroom" => "Available VRAM limited the context.",
        "vram_telemetry_unknown" => {
            "VRAM telemetry was unavailable; conservative context was used."
        }
        "context_budget_factor" => "Configured context budget factor reduced the context.",
        _ => "Other resource limit",
    };
    translations::text(locale, label)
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
    requests_view: bool,
    endpoint_analytics_view: bool,
    compact_active_age_ms: Option<u64>,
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

fn incident_status(locale: crate::settings::Locale, record: &Value) -> String {
    crate::views::incident_cell(locale, "status", record)
        .unwrap_or_else(|| translations::text(locale, "Unknown").to_owned())
}

fn incident_origin_kind(locale: crate::settings::Locale, record: &Value) -> Option<String> {
    let origin_kind = [
        "/source/origin_kind",
        "/provenance/origin_kind",
        "/origin_kind",
    ]
    .iter()
    .find_map(|path| record.pointer(path).and_then(Value::as_str))?;
    let label = match origin_kind {
        "manual" => "Manual",
        "human_review" => "Human review",
        "runtime_incident" => "Runtime incident",
        "deterministic" => "Deterministic",
        "model" => "Model",
        "agent_preview" => "Agent preview",
        _ => "Unknown",
    };
    Some(translations::text(locale, label).to_owned())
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

#[cfg(test)]
fn projection(view: &str, record: &Value) -> RecordDetail {
    localized_projection(crate::settings::Locale::English, view, record)
}

pub(super) fn known_request_failure_cause(
    locale: crate::settings::Locale,
    code: &str,
) -> Option<&'static str> {
    let key = match code {
        "service_unavailable" => "Service unavailable",
        "request_journal_unavailable" => "Request journal is unavailable",
        "timeout" => "Timed out",
        _ => return None,
    };
    Some(translations::text(locale, key))
}

fn known_request_failure_next_step(
    locale: crate::settings::Locale,
    code: &str,
) -> Option<&'static str> {
    let key = match code {
        "RequestValidationError" => "Check the request fields against the endpoint requirements, then resubmit.",
        _ => return None,
    };
    Some(translations::text(locale, key))
}

fn localized_projection(locale: crate::settings::Locale, view: &str, record: &Value) -> RecordDetail {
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
        "Audit" if safe["event_type"].is_string() => "Event",
        _ => view,
    };
    let view_title = match view {
        "Activity" if safe["action"] == "local_ai_task" => None,
        "Requests" | "Active requests" => Some(
            safe["action"]
                .as_str()
                .and_then(|action| crate::views::known_request_action_label(locale, action))
                .map(str::to_owned)
                .unwrap_or_else(|| translations::text(locale, "Request details").to_owned()),
        ),
        "Activity" => safe["action"]
            .as_str()
            .and_then(|action| crate::views::known_request_action_label(locale, action))
            .map(str::to_owned),
        "Recent errors" => safe["error_type"].as_str()
            .map(|name| diagnostic_error_name(locale, name).to_owned()),
        "Recovery journal" => safe["action"].as_str().map(|name| journal_action_name(locale, name)),
        "Audit" => safe["action"].as_str()
            .and_then(|action| crate::views::known_request_action_label(locale, action))
            .map(str::to_owned)
            .or_else(|| first(&safe, &["/event_type"]).map(|kind| humanize(&kind))),
        "Incidents" => first(&safe, &["/error_class", "/error_type"]),
        "Trace index" => first(&safe, &["/title", "/name", "/action"]),
        "Worktrees" => first(&safe, &["/worktree"]),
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
        .unwrap_or_else(|| match locale {
            crate::settings::Locale::English => format!("{kind} details"),
            crate::settings::Locale::Czech => crate::view_destination(view)
                .map(|(page, index)| format!("{} · Podrobnosti",
                    crate::localized_view_label(locale, crate::PAGES[page].1[index])))
                .unwrap_or_else(|| "Podrobnosti záznamu".to_owned()),
        });
    let title = if task_activity(view, &safe) && title == "local_ai_task" {
        translations::text(locale, "Local AI task").to_owned()
    } else {
        title
    };
    let full_title = title.clone();
    let title = bounded_text(&title, 220);
    let status = if view == "Telemetry history" {
        "Status unavailable".into()
    } else if view == "Incidents" {
        incident_status(locale, &safe)
    } else if view == "Model inventory" && safe["id"].as_str().is_some() {
        "Reported in library".into()
    } else if view == "Resident inventory" && safe["name"].as_str().is_some() {
        "In memory at last refresh".into()
    } else if view == "Active requests" && safe["age_ms"].as_u64().is_some() {
        "Active at last refresh".into()
    } else if view == "Requests" {
        crate::records::request_outcome_label(&safe).to_owned()
    } else if view == "Endpoint analytics" && safe["status"].is_null() {
        match safe["calls"].as_u64() {
            Some(0) => "Unused".into(),
            Some(_) => "Used".into(),
            None => "Status unavailable".into(),
        }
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
    if view == "Recent errors" {
        if let Some(component) = first(&safe, &["/component"]) {
            facts.push(("Source", component));
        }
    }
    if view == "Process sessions" {
        if let Some(pid) = first(&safe, &["/pid"]) {
            facts.push(("PID", pid));
        }
    }
    if view == "Telemetry history" {
        if safe["event_type"] == "stage" && safe["stage"] == "inference_attempt" {
            let transport = match safe["attempt_transport_success"].as_bool() {
                Some(true) => "Transport succeeded",
                Some(false) => "Transport failed",
                None => "Transport result unknown",
            };
            let mut transport = translations::text(locale, transport).to_owned();
            if let Some(error_type) = safe["attempt_error_type"]
                .as_str()
                .map(str::trim)
                .filter(|error_type| !error_type.is_empty())
            {
                let error_label = if error_type.eq_ignore_ascii_case("timeout") {
                    translations::text(locale, "Timed out").to_owned()
                } else {
                    humanize(error_type)
                };
                transport = format!("{transport} · {error_label}");
            }
            facts.push(("Transport result", transport));
            facts.push((
                "Model result",
                crate::records::telemetry_outcome(locale, &safe),
            ));
        } else {
            facts.push(("Outcome", crate::records::telemetry_outcome(locale, &safe)));
        }
    }
    if matches!(view, "Plans" | "Plan board") {
        if let Some(tasks) = safe["tasks"].as_object() {
            let mut done = 0;
            let mut blocked = 0;
            let mut focus = None;
            let mut priority = 0;
            for (id, task) in tasks {
                let state = task["work_status"].as_str().unwrap_or_default();
                match state {
                    "done" | "completed" => {
                        done += 1;
                        continue;
                    }
                    "cancelled" => continue,
                    _ => {}
                }
                let blocker = task["blocker"].as_str().map(str::trim).filter(|s| !s.is_empty());
                let next = task["next_action"].as_str().map(str::trim).filter(|s| !s.is_empty());
                let rank = if state == "blocked" || blocker.is_some() {
                    blocked += 1;
                    3
                } else if next.is_some() && state == "in_progress" {
                    2
                } else {
                    usize::from(next.is_some())
                };
                if rank > priority {
                    priority = rank;
                    focus = Some((task["title"].as_str().filter(|s| !s.trim().is_empty()).unwrap_or(id), blocker, next));
                }
            }
            if !tasks.is_empty() {
                facts.push(("Marked complete in this record", format!("{done} / {}", tasks.len())));
            }
            if blocked > 0 {
                facts.push(("Tasks reporting blockers", blocked.to_string()));
            }
            if let Some((title, blocker, next)) = focus {
                facts.push((if blocked > 0 { "Blocked task" } else { "Task" }, bounded_text(title, 120)));
                if let Some(value) = blocker {
                    facts.push(("Blocker", bounded_text(value, 220)));
                }
                if let Some(value) = next {
                    facts.push(("Next step", bounded_text(value, 220)));
                }
            }
        }
    }
    if view == "Endpoint analytics" {
        let unknown_outcomes = crate::records::endpoint_unknown_outcomes(&safe);
        for (key, label) in [
            ("calls", "Calls"),
            ("fail_calls", "Failed calls"),
            ("success_rate", if unknown_outcomes.is_some() { "Known-outcome success" } else { "Success rate" }),
            ("p50_ms", "Median (ms)"),
            ("p95_ms", "95th percentile (ms)"),
            ("p99_ms", "99th percentile (ms)"),
        ] {
            facts.push((label, crate::records::endpoint_row_value(key, &safe)));
            if key == "success_rate" {
                if let Some(unknown) = unknown_outcomes {
                    facts.push(("Unknown outcomes", unknown.to_string()));
                }
            }
        }
    }
    if view == "Requests" {
        let cause = first(
            &safe,
            &[
                "/safe_message",
                "/redacted_message",
                "/error/safe_message",
                "/error/message",
                "/last_error_short",
                "/cause",
                "/root_cause",
            ],
        )
        .or_else(|| {
            safe["error_type"]
                .as_str()
                .filter(|error_type| !error_type.trim().is_empty())
                .map(|error_type| {
                    match error_type {
                        "model_output_truncated" => {
                            translations::text(locale, "Model output was truncated").to_owned()
                        }
                        "RequestValidationError" => translations::text(
                            locale,
                            "The request did not meet the endpoint's validation requirements.",
                        ).to_owned(),
                        _ => known_request_failure_cause(locale, error_type)
                            .map(str::to_owned)
                            .unwrap_or_else(|| humanize(error_type)),
                    }
                })
        });
        if let Some(cause) = cause {
            facts.push(("Cause", bounded_text(&cause, 220)));
        }
        if let Some(next_step) = safe["error_type"]
            .as_str()
            .and_then(|error_type| known_request_failure_next_step(locale, error_type))
        {
            facts.push(("Next step", next_step.to_owned()));
        }
        if safe["status_code"]
            .as_u64()
            .is_some_and(|status| (100..=599).contains(&status))
        {
            facts.push(("HTTP status", safe["status_code"].to_string()));
        }
        if let Some(model) = safe["model"]
            .as_str()
            .filter(|model| !model.trim().is_empty())
        {
            facts.push(("Reported model", bounded_text(model, 160)));
        }
        if let Some(duration) = safe["duration_ms"]
            .as_f64()
            .filter(|value| value.is_finite() && *value >= 0.0)
        {
            facts.push(("Duration (ms)", duration.to_string()));
        } else if let Some(duration) = safe["duration_seconds"]
            .as_f64()
            .filter(|value| value.is_finite() && *value >= 0.0)
        {
            facts.push(("Duration (seconds)", duration.to_string()));
        }
        for (label, key) in [
            ("Route", "route"),
            ("Bypass reason", "bypass_reason"),
            ("Cache layer", "cache_layer"),
        ] {
            let value = safe[key]
                .as_str()
                .filter(|s| !s.trim().is_empty())
                .or_else(|| {
                    (key == "route")
                        .then(|| safe["action"].as_str())
                        .flatten()
                        .filter(|action| action.starts_with("/api/"))
                });
            if let Some(value) = value {
                facts.push((
                    label,
                    if key == "route" {
                        value.to_owned()
                    } else {
                        bounded_text(value, 220)
                    },
                ));
            }
        }
        let hit = match safe["cache_hit"].as_u64() {
            Some(0) => Some(false),
            Some(1) => Some(true),
            _ => safe["cache_hit"].as_bool(),
        };
        if let Some(hit) = hit {
            let answer = translations::text(locale, if hit { "Yes" } else { "No" });
            facts.push(("Cache hit", answer.to_owned()));
        }
    }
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
            let omit_duplicate_request_fact =
                (view == "Requests"
                    && matches!(
                        label,
                        "Model" | "HTTP status" | "Duration (ms)" | "Duration (seconds)"
                    ))
                    || (view == "Requests"
                        && label == "Record ID"
                        && safe["id"] == safe["request_id"]);
            let omit_duplicate_endpoint_call_fact =
                view == "Endpoint analytics" && label == "Calls";
            if omit_duplicate_request_fact || omit_duplicate_endpoint_call_fact
                || (view == "Recent errors" && label == "Error type" && safe["error_type"].is_string())
            {
                return None;
            }
            safe.pointer(path).filter(|value| {
                !value.is_null()
                    && !(label == "Project"
                        && value.as_str().is_some_and(|project| {
                            project.trim().is_empty() || project.trim().eq_ignore_ascii_case("unknown")
                        }))
                    && !(view == "Telemetry history"
                        && matches!(label, "Project" | "Agent")
                        && scalar(value).is_none())
            }).map(|value| (*path, value))
        }) {
            if label == "HTTP status" && value.as_u64() == Some(0) {
                continue;
            }
            let value = match label {
                "Created" | "Updated" | "Expires" => {
                    crate::records::localized_relative_time(
                        locale,
                        path.trim_start_matches('/'),
                        value,
                        now,
                    )
                    .unwrap_or_else(|| crate::records::display(value))
                }
                "Source" if view == "Incidents" => incident_origin_kind(locale, &safe)
                    .or_else(|| first(&safe, paths))
                    .unwrap_or_else(|| translations::text(locale, "Unknown").to_owned()),
                _ => first(&safe, paths).unwrap_or_else(|| crate::records::display(value)),
            };
            facts.push((label, value));
        }
    }
    let mut sections = Vec::new();
    if view == "Semaphores" {
        let holders = safe["active_holders"].as_array();
        let known = holders.map_or(0, Vec::len);
        if let Some(rows) = holders.filter(|rows| !rows.is_empty()) {
            let items = rows.iter().take(MAX_DETAIL_ITEMS).map(|row| {
                let text = |key: &str| row[key].as_str().filter(|s| !s.trim().is_empty()).unwrap_or("—");
                let expiry = crate::records::localized_relative_time(
                    locale, "expires_at", &row["expires_at"], now,
                ).unwrap_or_else(|| "—".into());
                format!("{} · {} · {} · {expiry}", text("owner"), text("lease_id"),
                    translations::text(locale, "Reservation expires"))
            }).collect();
            sections.push(DetailSection {
                title: "Reported reservations",
                items,
                total: known,
                is_list: true,
            });
        }
        if safe["active_count"].as_u64().is_some_and(|count| count != known as u64) {
            facts.push(("Reported reservations", translations::text(locale,
                "The reservation list differs from the occupied count. Refresh before making changes."
            ).to_owned()));
        }
    }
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
        if let Some(section) = execution_profile_section(locale, &safe) {
            sections.push(section);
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
            if view == "Requests" && matches!(section_title, "Error" | "Cause") {
                continue;
            }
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
            if title == "Specification references" && items.is_empty() && view == "Plans" {
                continue;
            }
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
        requests_view: view == "Requests",
        endpoint_analytics_view: view == "Endpoint analytics",
        compact_active_age_ms: None,
        status,
        verification,
        facts,
        sections,
    }
}

/// Purpose-built, read-only detail content. The caller retains ownership of
/// navigation and server-authorized actions for this exact record and scope.
pub(super) fn diagnostic_error_name<'a>(locale: crate::settings::Locale, raw: &'a str) -> &'a str {
    let cz = locale == crate::settings::Locale::Czech;
    match raw {
        "http_error" => if cz { "Chyba HTTP" } else { "HTTP error" },
        "application_error" => if cz { "Chyba aplikace" } else { "Application error" },
        "QueueFullError" => if cz { "Plná fronta" } else { "Queue full" },
        "Error" => if cz { "Chyba" } else { "Error" },
        "timeout" => if cz { "Vypršel čas" } else { "Timeout" },
        "transport_error" => if cz { "Chyba přenosu" } else { "Transport error" },
        _ => raw,
    }
}

pub(super) fn journal_action_name(locale: crate::settings::Locale, raw: &str) -> String {
    let cz = locale == crate::settings::Locale::Czech;
    match raw {
        "/api/code/batch_replace" => if cz { "Hromadná úprava kódu" } else { "Batch code edit" },
        "/api/leases/release" => if cz { "Uvolnění zámku" } else { "Release lock" },
        "/api/leases/claim_batch" => if cz { "Rezervace souborů" } else { "Reserve files" },
        _ => return crate::views::known_request_action_label(locale, raw)
            .map(str::to_owned).unwrap_or_else(|| raw.to_owned()),
    }.to_owned()
}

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
    let compact_active_request = view == "Active requests" && ui.available_width() < 460.0;
    let mut detail = localized_projection(locale, view, record);
    detail.compact_active_age_ms = compact_active_request
        .then(|| record["age_ms"].as_u64())
        .flatten();
    crate::theme::hero(ui).inner_margin(14).show(ui, |ui| {
        ui.set_max_width(ui.available_width().min(1040.0));
        ui.set_min_width(ui.available_width());
        ui.add(egui::Label::new(crate::theme::title(&detail.title, 24.0)).wrap());
        ui.add_space(3.0);
        if view == "Requests" {
            if let Some((_, request_id)) = detail.facts.iter().find(|(label, _)| *label == "Request ID") {
                ui.add(egui::Label::new(egui::RichText::new(request_id).monospace()).wrap());
            }
            let http_status = detail
                .facts
                .iter()
                .find(|(label, _)| *label == "HTTP status")
                .map(|(_, value)| value.as_str());
            let duration = detail.facts.iter().find_map(|(label, value)| match *label {
                "Duration (ms)" => Some(format!("{value} ms")),
                "Duration (seconds)" => Some(format!("{value} s")),
                _ => None,
            });
            ui.horizontal_wrapped(|ui| {
                let status_color = crate::theme::state_color(ui, &detail.status);
                crate::theme::badge(
                    ui,
                    translations::display(locale, &detail.status),
                    status_color,
                );
                if let Some(status) = http_status {
                    ui.label(format!("HTTP {status}"));
                }
                if let Some(duration) = duration {
                    ui.label(egui::RichText::new(duration).color(crate::theme::muted(ui)));
                }
            });
        } else if compact_active_request {
            ui.horizontal_wrapped(|ui| {
                if detail.status != "Status unavailable" {
                    let status_color = crate::theme::state_color(ui, &detail.status);
                    crate::theme::badge(
                        ui,
                        translations::display(locale, &detail.status),
                        status_color,
                    );
                }
                if let Some(age_ms) = detail.compact_active_age_ms {
                    let accessible_label = format!(
                        "{} · {age_ms} ms",
                        translations::text(locale, "Elapsed")
                    );
                    let response = ui
                        .label(crate::window::elapsed_age(age_ms))
                        .on_hover_text(&accessible_label);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Label,
                            ui.is_enabled(),
                            &accessible_label,
                        )
                    });
                }
            });
        } else if view == "Endpoint analytics" {
            let safe = sanitized_record(record);
            ui.horizontal_wrapped(|ui| {
                let interface = crate::records::endpoint_value("type", &safe["type"]);
                ui.small(format!(
                    "{} · {interface}",
                    translations::text(locale, "Interface")
                ));
                let issues = [("slow", "Slow"), ("failing", "Failing")]
                    .into_iter()
                    .filter(|(key, _)| crate::records::endpoint_matches(&safe, key));
                let mut has_issue = false;
                for (key, label) in issues {
                    has_issue = true;
                    let color = if key == "failing" {
                        ui.visuals().error_fg_color
                    } else {
                        ui.visuals().warn_fg_color
                    };
                    crate::theme::badge(ui, translations::text(locale, label), color);
                }
                if !has_issue && detail.status == "Unused" {
                    crate::theme::badge(
                        ui,
                        translations::display(locale, &detail.status),
                        crate::theme::muted(ui),
                    );
                }
            });
        } else {
            ui.horizontal_wrapped(|ui| {
                crate::theme::section(ui, translations::display(locale, &detail.kind));
                if view != "Telemetry history" && !(view == "Audit" && detail.kind == "Event")
                    && (detail.status != "Status unavailable"
                        || !matches!(view, "Semaphores" | "File leases" | "Worktrees"))
                {
                    let status_color = crate::theme::state_color(ui, &detail.status);
                    crate::theme::badge(
                        ui,
                        translations::display(locale, &detail.status),
                        status_color,
                    );
                }
                if let Some(verification) = detail.verification {
                    let color = if verification == "Verified" {
                        crate::theme::status_color(ui, Some(true))
                    } else {
                        crate::theme::muted(ui)
                    };
                    crate::theme::badge(ui, translations::text(locale, verification), color);
                }
            });
        }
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
        (matches!(section.title, "Needs attention" | "Blockers" | "Next step")
            || (matches!(detail.kind.as_str(), "Incident" | "Error")
                && matches!(section.title, "Error" | "Cause")))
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
        .filter(|(label, _)| {
            !(detail.compact_active_age_ms.is_some()
                && *label == "Age (ms)")
        })
        .filter(|(label, _)| {
            !(detail.requests_view
                && matches!(*label, "HTTP status" | "Duration (ms)" | "Duration (seconds)"))
        })
        .filter(|(label, _)| {
            !(detail.requests_view
                && *label == "Error type"
                && detail.facts.iter().any(|(fact, _)| *fact == "Cause"))
        })
        .collect();
    context.sort_by_key(|(label, _)| match *label {
        "Cause" if detail.requests_view => 0,
        "Reported model" if detail.requests_view => 1,
        "Route" if detail.requests_view => 2,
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
        ui.add_space(if detail.requests_view { 10.0 } else { 18.0 });
        crate::theme::section(ui, translations::text(locale, "At a glance"));
        ui.add_space(4.0);
        if detail.endpoint_analytics_view && ui.available_width() < 460.0 {
            render_compact_endpoint_facts(ui, locale, &context);
        } else {
            render_facts(
                ui,
                locale,
                if detail.requests_view {
                    "request_context"
                } else {
                    "record_context"
                },
                &context,
            );
        }
    }
    for section in detail.sections.iter().filter(|section| {
        !is_next_step(section)
            && section.title != "Acceptance criteria"
            && !matches!(section.title, "Task input" | "Task output")
    }) {
        render_section(ui, locale, section);
    }
    if !identifiers.is_empty() {
        ui.add_space(10.0);
        let label = translations::text(locale, "Record identifiers");
        crate::theme::disclosure(ui, "record_identifiers", label, label, false, false, |ui| {
            render_facts(ui, locale, "record_identity", &identifiers)
        });
    }
    ui.add_space(8.0);
    let label = translations::text(locale, "Technical details");
    crate::theme::disclosure(ui, "record_technical", label, label, false, false, |ui| {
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

fn fact_color(ui: &egui::Ui, label: &str, value: &str) -> egui::Color32 {
    let count = value.parse::<u64>().unwrap_or_default();
    match label {
        "Failed calls" | "Failures" if count > 0 => ui.visuals().error_fg_color,
        "Unknown outcomes" if count > 0 => ui.visuals().warn_fg_color,
        "Cause" | "Error type" if value != "—" => ui.visuals().warn_fg_color,
        _ if value == "—" => crate::theme::muted(ui),
        _ => ui.visuals().strong_text_color(),
    }
}

fn fact_rate(label: &str, value: &str) -> Option<f32> {
    if !matches!(label, "Known-outcome success" | "Success rate") {
        return None;
    }
    let percent = value.strip_suffix('%')?.parse::<f32>().ok()?;
    (0.0..=100.0).contains(&percent).then_some(percent / 100.0)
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
        if id == "request_context" && columns == 1 {
            ui.scope(|ui| {
                ui.spacing_mut().interact_size.y = 22.0;
                ui.spacing_mut().item_spacing.y = 6.0;
                for (label, value) in compact {
                    ui.horizontal(|ui| {
                        ui.spacing_mut().item_spacing.x = 8.0;
                        let width = ui.available_width();
                        let label_width = (width * 0.4).clamp(104.0, 132.0).min(width);
                        ui.allocate_ui_with_layout(
                            egui::vec2(label_width, 22.0),
                            egui::Layout::left_to_right(egui::Align::Center),
                            |ui| {
                                ui.set_min_width(label_width);
                                ui.add(
                                    egui::Label::new(
                                        egui::RichText::new(translations::display(locale, label))
                                            .size(12.0)
                                            .color(crate::theme::muted(ui)),
                                    )
                                    .wrap(),
                                );
                            },
                        );
                        let text = crate::theme::title(value, 14.0).color(fact_color(ui, label, value));
                        ui.add(egui::Label::new(text).wrap());
                    });
                }
            });
        } else {
            for row in compact.chunks(columns) {
                ui.columns(columns.min(row.len()), |columns| {
                    for (ui, (label, value)) in columns.iter_mut().zip(row.iter().copied()) {
                        crate::theme::card(ui).inner_margin(12).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.spacing_mut().item_spacing.y = 6.0;
                            ui.label(
                                egui::RichText::new(translations::display(locale, label))
                                    .size(12.0)
                                    .color(crate::theme::muted(ui)),
                            );
                            let text = crate::theme::title(value, 14.0).color(fact_color(ui, label, value));
                            ui.add(egui::Label::new(text).wrap());
                            if let Some(rate) = fact_rate(label, value) {
                                let (track, _) = ui.allocate_exact_size(
                                    egui::vec2(ui.available_width(), 4.0),
                                    egui::Sense::hover(),
                                );
                                ui.painter().rect_filled(track, 2.0, ui.visuals().widgets.noninteractive.bg_stroke.color);
                                if rate > 0.0 {
                                    let fill = egui::Rect::from_min_size(track.min, egui::vec2(track.width() * rate, track.height()));
                                    ui.painter().rect_filled(fill, 2.0, crate::theme::accent(ui));
                                }
                            }
                        });
                    }
                });
                ui.add_space(10.0);
            }
        }
        for (label, value) in facts
            .iter()
            .copied()
            .filter(|(label, _)| matches!(*label, "Repository" | "Path"))
        {
            crate::theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = 6.0;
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

fn render_compact_endpoint_facts(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    facts: &[&(&str, String)],
) {
    egui::Grid::new("endpoint_compact_metrics")
        .num_columns(2)
        .min_row_height(24.0)
        .spacing(egui::vec2(14.0, 6.0))
        .show(ui, |ui| {
            ui.spacing_mut().interact_size.y = 24.0;
            for row in facts.chunks(2) {
                for fact in row {
                    let (label, value) = *fact;
                    ui.horizontal(|ui| {
                        ui.spacing_mut().item_spacing.x = 8.0;
                        ui.label(
                            egui::RichText::new(translations::display(locale, label))
                                .size(11.0)
                                .color(crate::theme::muted(ui)),
                        );
                        ui.label(egui::RichText::new(value).size(12.0).strong().color(fact_color(ui, label, value)));
                    });
                }
                if row.len() == 1 {
                    ui.label("");
                }
                ui.end_row();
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
        ui.add_space(6.0);
        if section.items.is_empty() {
            ui.label(egui::RichText::new(translations::text(locale, "None recorded")).weak());
        }
        for (index, item) in section.items.iter().enumerate() {
            if section.is_list {
                ui.horizontal_top(|ui| {
                    ui.spacing_mut().item_spacing.x = 10.0;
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
            .inner_margin(egui::Margin::symmetric(16, 14))
            .show(ui, body)
            .response;
        let accent = egui::Rect::from_min_max(
            response.rect.min + egui::vec2(0.0, 9.0),
            egui::pos2(response.rect.left() + 3.0, response.rect.bottom() - 9.0),
        );
        ui.painter().rect_filled(accent, 2.0, color);
    } else {
        crate::theme::card(ui).inner_margin(14).show(ui, body);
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
    fn detail_rates_do_not_turn_missing_or_invalid_metrics_into_zero() {
        assert_eq!(fact_rate("Success rate", "0.0%"), Some(0.0));
        assert_eq!(fact_rate("Known-outcome success", "75.0%"), Some(0.75));
        assert_eq!(fact_rate("Calls", "50%"), None);
        for value in ["—", "-1%", "101%", "NaN%", "100"] {
            assert_eq!(fact_rate("Success rate", value), None);
        }
    }

    #[test]
    fn incident_detail_matches_list_status_and_humanizes_origin_without_losing_identity() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            for record in [
                json!({"resolved":false}),
                json!({"resolved":true}),
                json!({"resolved":false,"ignored":true}),
                json!({}),
                json!({"status":"future_status"}),
            ] {
                let expected = crate::views::incident_cell(locale, "status", &record).unwrap();
                let detail = localized_projection(locale, "Incidents", &record);
                assert_eq!(detail.status, expected);
            }

            let record = json!({
                "incident_id":"incident-exact-42",
                "error_class":"Import42",
                "resolved":false,
                "provenance":{"origin_kind":"manual"},
            });
            let detail = localized_projection(locale, "Incidents", &record);
            assert_eq!(detail.title, "Import42");
            let source = detail
                .facts
                .iter()
                .find(|(label, _)| *label == "Source")
                .map(|(_, value)| value.as_str());
            assert_eq!(
                source,
                Some(if locale == crate::settings::Locale::Czech {
                    "Ruční"
                } else {
                    "Manual"
                })
            );
            assert!(!source.unwrap().contains('{'));
            assert!(detail.facts.iter().any(|(label, value)| {
                *label == "Incident ID" && value == "incident-exact-42"
            }));
            assert_eq!(
                sanitized_record(&record)["provenance"]["origin_kind"],
                "manual",
                "technical details must retain sanitized origin metadata"
            );
        }
    }

    #[test]
    fn telemetry_timeout_separates_transport_from_unknown_model_result_in_both_locales() {
        for (locale, transport, model_result) in [
            (
                crate::settings::Locale::English,
                "Transport failed · Timed out",
                "Model result unknown",
            ),
            (
                crate::settings::Locale::Czech,
                "Přenos selhal · Vypršel časový limit",
                "Výsledek modelu neznámý",
            ),
        ] {
            let detail = localized_projection(
                locale,
                "Telemetry history",
                &json!({
                    "event_type":"stage",
                    "stage":"inference_attempt",
                    "attempt_status":"unknown",
                    "attempt_transport_success":false,
                    "attempt_error_type":"timeout",
                    "success":false,
                    "status_code":504,
                    "error_type":"timeout",
                    "project":"",
                    "agent":""
                }),
            );
            assert_eq!(detail.status, "Status unavailable");
            assert!(detail.facts.contains(&("Transport result", transport.into())));
            assert!(detail.facts.contains(&("Model result", model_result.into())));
            assert!(!detail
                .facts
                .iter()
                .any(|(label, _)| matches!(*label, "Project" | "Agent")));
        }
    }

    #[test]
    fn incident_message_and_cause_precede_operation_and_confidence() {
        let context = egui::Context::default();
        context.enable_accesskit();
        crate::theme::install(&context);
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            ui.set_width(620.0);
            render_record(
                ui,
                crate::settings::Locale::English,
                "Incidents",
                &json!({
                    "incident_id":"incident-exact-42",
                    "resolved":false,
                    "operation_class":"command",
                    "confidence":1.0,
                    "redacted_message":"Missing sample input 12",
                    "root_cause":"Example data not supplied"
                }),
            );
        });
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let top = |label: &str| {
            nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label() == Some(label) || node.value() == Some(label))
                        .then(|| node.bounds().map(|bounds| bounds.y0))
                        .flatten()
                })
                .unwrap_or_else(|| panic!("Missing incident detail: {label}"))
        };
        let operation = top("Operation");
        let confidence = top("Confidence");
        assert!(top("Missing sample input 12") < operation);
        assert!(top("Missing sample input 12") < confidence);
        assert!(top("Example data not supplied") < operation);
        assert!(top("Example data not supplied") < confidence);
    }

    #[test]
    fn semaphore_details_preserve_holder_identity_and_warn_on_incomplete_inventory() {
        let locale = crate::settings::Locale::Czech;
        let detail = localized_projection(locale, "Semaphores", &json!({
            "name":"imports","capacity":3,"active_count":2,"queue_length":0,
            "active_holders":[{"owner":"tester-b","lease_id":"sem_test","expires_at":123}]
        }));
        let holders = detail.sections.iter().find(|s| s.title == "Reported reservations").unwrap();
        assert_eq!(holders.total, 1);
        assert!(holders.items[0].contains("tester-b · sem_test · Vyprší"));
        assert!(detail.facts.iter().any(|(label, _)| *label == "Reported reservations"));
    }

    #[test]
    fn plan_progress_pairs_blocker_and_next_step_from_the_same_task() {
        let locale = crate::settings::Locale::Czech;
        let detail = localized_projection(locale, "Plans", &json!({
            "lifecycle":"active","spec_refs":[],"tasks":{
                "a":{"work_status":"done","blocker":"obsolete"},
                "b":{"work_status":"source_ready","next_action":"other step"},
                "c":{"work_status":"blocked","title":"Import","blocker":"File missing","next_action":"Supply file"}
            }
        }));
        assert_eq!(translations::display(locale, &detail.status), "Aktivní");
        for (key, value) in [("Marked complete in this record", "1 / 3"),
            ("Tasks reporting blockers","1"), ("Blocked task","Import"),
            ("Blocker","File missing"), ("Next step","Supply file")] {
            assert!(detail.facts.contains(&(key, value.into())), "{key}");
        }
        assert!(!detail.sections.iter().any(|s| s.title == "Specification references"));
        let empty = localized_projection(
            locale,
            "Plans",
            &json!({"lifecycle":"active","spec_refs":[],"tasks":{}}),
        );
        assert_eq!(empty.status, "Active");
        assert!(empty.facts.is_empty(), "verified empty plans need no 0 / 0 fact or empty facts section");
        let missing = localized_projection(locale, "Plans", &json!({"task_count":3}));
        assert_eq!(missing.status, "Status unavailable");
        assert!(!missing.facts.iter().any(|(key,_)| *key == "Marked complete in this record"));
    }

    #[test]
    fn endpoint_details_expose_unknown_outcomes_and_known_success_denominator() {
        for (rate, unknown) in [(Some(100.0),9), (None,10)] {
            let endpoint = json!({"type":"endpoint","name":"demo","calls":10,"fail_calls":0,
                "unknown_calls":unknown,"success_rate":rate});
            let detail=localized_projection(crate::settings::Locale::English,"Endpoint analytics",&endpoint);
            let fact=|key| detail.facts.iter().find(|(k,_)| *k == key).map(|(_,v)|v.as_str());
            assert_eq!(fact("Known-outcome success"), Some(if rate.is_some() { "100.0%" } else { "—" }));
            assert_eq!(fact("Unknown outcomes"), Some(if unknown==9 { "9" } else { "10" }));
            assert!(fact("Success rate").is_none());
        }
    }

    #[test]
    fn endpoint_details_prioritize_interface_issues_then_call_and_latency_metrics() {
        let endpoint = json!({
            "type":"endpoint", "name":"demo", "calls":4, "fail_calls":1, "success_rate":75,
            "p50_ms":0, "p95_ms":5500, "p99_ms":60000, "latency_lower_bounds":["p99_ms"],
            "issues":["slow","failing"]
        });
        let detail = localized_projection(crate::settings::Locale::Czech, "Endpoint analytics", &endpoint);
        let fact = |key| detail.facts.iter().find(|(k, _)| *k == key).map(|(_, v)| v.as_str());
        let labels: Vec<_> = detail.facts.iter().map(|(label, _)| *label).collect();
        assert_eq!(labels, ["Calls", "Failed calls", "Success rate", "Median (ms)", "95th percentile (ms)", "99th percentile (ms)"]);
        assert_eq!(fact("Calls"), Some("4"));
        assert_eq!(fact("Failed calls"), Some("1"));
        assert_eq!(fact("Success rate"), Some("75.0%"));
        assert_eq!(fact("Median (ms)"), Some("≈0.0"));
        assert_eq!(fact("95th percentile (ms)"), Some("≈5500.0"));
        assert_eq!(fact("99th percentile (ms)"), Some("≥60000.0"));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let _initial_frame = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 260.0),
                )),
                ..Default::default()
            },
            |ui| {
                let detail = render_record_header(
                    ui,
                    crate::settings::Locale::Czech,
                    "Endpoint analytics",
                    &endpoint,
                );
                render_record_body(ui, crate::settings::Locale::Czech, &endpoint, &detail);
            },
        );
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 260.0),
                )),
                ..Default::default()
            },
            |ui| {
                let detail = render_record_header(
                    ui,
                    crate::settings::Locale::Czech,
                    "Endpoint analytics",
                    &endpoint,
                );
                render_record_body(ui, crate::settings::Locale::Czech, &endpoint, &detail);
            },
        );
        let rendered_text = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => {
                    Some((text.galley.text().to_owned(), text.pos.y))
                }
                _ => None,
            })
            .collect::<Vec<_>>();
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let visible: Vec<_> = nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for expected in [
            "Rozhraní · HTTP",
            "Pomalé",
            "Chybující",
            "Volání",
            "Neúspěšná volání",
            "Míra úspěšnosti",
            "Medián (ms)",
            "95. percentil (ms)",
            "99. percentil (ms)",
        ] {
            assert!(visible.contains(&expected), "missing {expected}: {visible:?}");
        }
        assert_eq!(
            rendered_text
                .iter()
                .filter(|(text, _)| text == "Volání")
                .count(),
            1,
            "one visible label shape; AccessKit may expose parent and child nodes"
        );
        let metric_y = |label: &str| {
            rendered_text
                .iter()
                .find(|(text, _)| text == label)
                .map(|(_, y)| *y)
                .unwrap_or_else(|| panic!("missing compact metric label: {label}"))
        };
        let metric_labels = [
            "Volání",
            "Neúspěšná volání",
            "Míra úspěšnosti",
            "Medián (ms)",
            "95. percentil (ms)",
            "99. percentil (ms)",
        ];
        let metric_rows = metric_labels.map(metric_y);
        assert!(
            metric_rows.iter().copied().max_by(f32::total_cmp).unwrap()
                - metric_rows.iter().copied().min_by(f32::total_cmp).unwrap()
                <= 60.0,
            "the six metrics should occupy three compact rows: {metric_rows:?}"
        );
        assert!(
            metric_rows.iter().copied().max_by(f32::total_cmp).unwrap() < 260.0,
            "all endpoint metrics should remain inside the narrow viewport: {metric_rows:?}"
        );
        assert!(!visible.contains(&"Použité"));
        assert!(!visible.contains(&"Aktuální problémy"));
    }

    #[test]
    fn request_detail_keeps_reported_cache_and_routing_separate_from_missing_data() {
        let locale = crate::settings::Locale::Czech;
        for (value, expected) in [
            (json!(true), Some("Ano")),
            (json!(0), Some("Ne")),
            (json!(2), None),
            (Value::Null, None),
        ] {
            let detail = localized_projection(locale, "Requests", &json!({
                "cache_hit": value, "route": "local", "bypass_reason": "capacity"
            }));
            let fact = |key| detail.facts.iter().find(|(k, _)| *k == key).map(|(_, v)| v.as_str());
            assert_eq!(fact("Cache hit"), expected);
            assert_eq!(fact("Route"), Some("local"));
            assert_eq!(fact("Bypass reason"), Some("capacity"));
            assert_eq!(fact("Cache layer"), None);
        }
    }

    #[test]
    fn request_detail_separates_operation_and_transport_in_czech() {
        let locale = crate::settings::Locale::Czech;
        let record = json!({
            "action":"local_ai_repo", "project":"Example",
            "success":false, "status_code":200,
            "created_at":std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH).unwrap().as_secs() - 86460
        });
        let detail = localized_projection(locale, "Requests", &record);
        assert_eq!(detail.title, "Nástroje repozitáře");
        assert_eq!(translations::display(locale, &detail.status), "Selhalo");
        assert!(detail.facts.contains(&("HTTP status", "200".into())));
        assert!(detail.facts.contains(&("Created", "Před 1 dnem".into())));
    }

    #[test]
    fn request_error_type_causes_are_localized_without_rewriting_safe_messages() {
        for (locale, codes) in [
            (
                crate::settings::Locale::English,
                [
                    ("service_unavailable", "Service unavailable"),
                    ("timeout", "Timed out"),
                    ("request_journal_unavailable", "Request journal is unavailable"),
                ],
            ),
            (
                crate::settings::Locale::Czech,
                [
                    ("service_unavailable", "Služba není dostupná"),
                    ("timeout", "Vypršel časový limit"),
                    ("request_journal_unavailable", "Záznam požadavků není dostupný"),
                ],
            ),
        ] {
            for (error_type, expected) in codes {
                let detail = localized_projection(
                    locale,
                    "Requests",
                    &json!({"error_type":error_type,"success":false}),
                );
                assert!(detail.facts.contains(&("Cause", expected.into())));
            }

            let safe_message = "The supplied safe explanation stays unchanged.";
            let safe = localized_projection(
                locale,
                "Requests",
                &json!({
                    "error_type":"service_unavailable",
                    "safe_message":safe_message,
                    "success":false
                }),
            );
            assert!(safe.facts.contains(&("Cause", safe_message.into())));

            let unknown = localized_projection(
                locale,
                "Requests",
                &json!({"error_type":"future_failure_code","success":false}),
            );
            assert!(unknown
                .facts
                .contains(&("Cause", "Future failure code".into())));
        }
    }

    #[test]
    fn request_validation_error_has_localized_guidance_and_hides_unknown_project() {
        for (locale, cause, next_step) in [
            (
                crate::settings::Locale::English,
                "The request did not meet the endpoint's validation requirements.",
                "Check the request fields against the endpoint requirements, then resubmit.",
            ),
            (
                crate::settings::Locale::Czech,
                "Požadavek nesplnil validační požadavky endpointu.",
                "Zkontrolujte pole požadavku podle požadavků endpointu a odešlete jej znovu.",
            ),
        ] {
            for project in ["", "unknown", "Unknown"] {
                let record = json!({
                    "error_type":"RequestValidationError",
                    "status_code":422,
                    "project":project,
                    "success":false
                });
                let detail = localized_projection(locale, "Requests", &record);
                assert!(detail.facts.contains(&("Cause", cause.into())));
                assert!(detail.facts.contains(&("Next step", next_step.into())));
                assert!(detail.facts.contains(&("HTTP status", "422".into())));
                assert!(!detail.facts.iter().any(|(label, _)| *label == "Project"));
                assert_eq!(sanitized_record(&record)["error_type"], "RequestValidationError");
            }
        }
    }

    #[test]
    fn unknown_request_action_uses_safe_title_and_compact_failure_facts() {
        let locale = crate::settings::Locale::Czech;
        let detail = localized_projection(locale, "Requests", &json!({
            "action":"/api/private-operation?mode=exact",
            "success":false,
            "status_code":422,
            "duration_ms":638,
            "error_type":"model_output_truncated",
            "safe_message":"The model output was truncated.",
            "model":"MiMo 9B",
            "request_id":"request_with_a_long_internal_identifier",
            "id":"request_with_a_long_internal_identifier"
        }));
        assert_eq!(detail.title, "Podrobnosti požadavku");
        assert_eq!(translations::display(locale, &detail.status), "Selhalo");
        assert!(detail.facts.contains(&("Cause", "The model output was truncated.".into())));
        assert!(detail.facts.contains(&("HTTP status", "422".into())));
        assert!(detail.facts.contains(&("Duration (ms)", "638".into())));
        assert!(detail.facts.contains(&("Reported model", "MiMo 9B".into())));
        assert!(detail.facts.contains(&("Route", "/api/private-operation?mode=exact".into())));
        let request_id = detail.facts.iter().find(|(label, _)| *label == "Request ID").unwrap();
        assert_eq!(request_id.1, "request_with_a_long_internal_identifier");
        assert!(!detail.facts.iter().any(|(label, _)| *label == "Record ID"));
        assert!(!detail.facts.iter().any(|(label, _)| *label == "Model"));
        assert!(!detail.sections.iter().any(|section| matches!(section.title, "Error" | "Cause")));

        let success = localized_projection(locale, "Requests", &json!({
            "action":"local_ai_repo", "success":true, "status_code":700, "error_type":""
        }));
        assert!(!success.facts.iter().any(|(label, _)| *label == "Cause"));
        assert!(!success.facts.iter().any(|(label, _)| *label == "HTTP status"));
    }

    #[test]
    fn request_header_keeps_operation_http_and_duration_together_without_body_duplicates() {
        let context = egui::Context::default();
        context.enable_accesskit();
        crate::theme::install(&context);
        let record = json!({
            "action":"local_ai_repo",
            "success":false,
            "status_code":422,
            "duration_ms":920,
            "error_type":"service_unavailable",
            "safe_message":"The service could not complete this request.",
            "agent":"builder-x",
            "model":"MiMo 9B",
            "route":"/api/reason",
            "root":"/workspace/demo"
        });
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            ui.set_width(390.0);
            render_record(ui, crate::settings::Locale::English, "Requests", &record);
        });
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let matching = |text: &str| {
            nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() != egui::accesskit::Role::TextRun
                        && (node.label() == Some(text) || node.value() == Some(text))
                })
                .collect::<Vec<_>>()
        };
        let y = |text: &str| {
            matching(text)
                .first()
                .and_then(|(_, node)| node.bounds())
                .map(|bounds| bounds.y0)
                .unwrap_or_else(|| panic!("Missing request detail: {text}"))
        };
        assert_eq!(matching("Failed").len(), 1);
        assert_eq!(matching("HTTP 422").len(), 1);
        assert_eq!(matching("920 ms").len(), 1);
        assert_eq!(matching("The service could not complete this request.").len(), 1);
        assert!(matching("HTTP status").is_empty());
        assert!(matching("Duration (ms)").is_empty());
        assert!(matching("Error type").is_empty());
        assert!(matching("/workspace/demo").len() >= 1);
        assert!(
            (y("Reported model") - y("MiMo 9B")).abs() < 4.0,
            "muted fact label and value should align in columns"
        );
        assert!(
            (y("Route") - y("/api/reason")).abs() < 4.0,
            "route label and full value should align in columns"
        );
        let short_fact_row_gap = y("Route") - y("Reported model");
        assert!(
            (24.0..=32.0).contains(&short_fact_row_gap),
            "short request facts should use compact rows, got {short_fact_row_gap}pt"
        );
        assert!(
            y("The service could not complete this request.") < y("builder-x"),
            "the human cause should lead the request facts"
        );
        assert!(
            (y("Failed") - y("HTTP 422")).abs() < 10.0,
            "operation and HTTP result should share the compact header line"
        );
        assert!(
            (y("HTTP 422") - y("920 ms")).abs() < 10.0,
            "HTTP result and duration should share the compact header line"
        );

        let transport_success_with_operation_failure = json!({
            "action":"local_ai_repo",
            "success":false,
            "status_code":200,
            "duration_ms":920,
            "safe_message":"The operation returned an unsuccessful result."
        });
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            ui.set_width(390.0);
            render_record(
                ui,
                crate::settings::Locale::English,
                "Requests",
                &transport_success_with_operation_failure,
            );
        });
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let labels: Vec<_> = nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Failed"));
        assert!(labels.contains(&"HTTP 200"));
        assert!(!labels.contains(&"Succeeded"));

        for view in ["Active requests", "Recovery journal"] {
            let record = json!({
                "action":"local_ai_repo",
                "success":false,
                "status_code":200,
                "duration_ms":920
            });
            let detail = localized_projection(
                crate::settings::Locale::English,
                view,
                &record,
            );
            assert!(detail.facts.contains(&("HTTP status", "200".into())));
            assert!(detail.facts.contains(&("Duration (ms)", "920".into())));
            let output = crate::run_ui_frame(&context, Default::default(), |ui| {
                ui.set_width(390.0);
                render_record(ui, crate::settings::Locale::English, view, &record);
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&"HTTP status"), "{view} keeps HTTP status in facts");
            assert!(labels.contains(&"Duration (ms)"), "{view} keeps duration in facts");
        }
    }

    #[test]
    fn active_request_age_is_compact_at_narrow_width_and_unknown_stays_unknown() {
        for (locale, expected) in [
            (crate::settings::Locale::English, "Elapsed · 820 ms"),
            (crate::settings::Locale::Czech, "Běží · 820 ms"),
        ] {
            let context = egui::Context::default();
            context.enable_accesskit();
            crate::theme::install(&context);
            let record = json!({"action":"local_ai_repo", "age_ms":820});
            let output = crate::run_ui_frame(&context, Default::default(), |ui| {
                ui.set_width(390.0);
                render_record(ui, locale, "Active requests", &record);
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&expected));
            assert!(!labels.contains(&"Request"));
            assert!(!labels.iter().any(|label| *label == "Age (ms)"));

            let unknown = json!({"action":"local_ai_repo"});
            let output = crate::run_ui_frame(&context, Default::default(), |ui| {
                ui.set_width(390.0);
                render_record(ui, locale, "Active requests", &unknown);
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(!labels.iter().any(|label| label.contains("ms")));
            assert!(!labels.iter().any(|label| label.contains("Běží") || label.contains("Elapsed")));
        }
    }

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
    fn task_activity_exposes_reported_generation_context_adjustment_and_unknown_vram() {
        for (locale, changed_label, changed_value, context_label, known_reason, unknown_reason) in [
            (
                crate::settings::Locale::English,
                "Context changed by resource policy",
                "Yes",
                "Effective generation context",
                "Available VRAM limited the context.",
                "Other resource limit",
            ),
            (
                crate::settings::Locale::Czech,
                "Zásah zásad změnil kontext",
                "Ano",
                "Efektivní kontext generování",
                "Volná VRAM omezila velikost kontextu.",
                "Další omezení zdrojů",
            ),
        ] {
            let detail = localized_projection(
                locale,
                "Home",
                &json!({
                    "action":"local_ai_task",
                    "output":{"execution_profile":{
                        "tier":"fast",
                        "num_ctx":4096,
                        "context_adjustment":{
                            "pre_resource_num_ctx":8192,
                            "effective_num_ctx":4096,
                            "changed":true,
                            "reasons":["vram_headroom","future_context_limit"],
                            "vram_free_mb":null,
                            "context_budget_factor":0.5
                        }
                    }}
                }),
            );
            let section = detail
                .sections
                .iter()
                .find(|section| section.title == "Execution context")
                .expect("reported execution profile should be projected");
            assert!(section.items.iter().any(|item| item.contains("8192")));
            assert!(section.items.iter().any(|item| item.contains("4096")));
            assert!(section.items.iter().any(|item| item.contains(known_reason)));
            assert!(section.items.iter().any(|item| item.contains(unknown_reason)));
            assert!(!section.items.iter().any(|item| item.contains("future_context_limit")));
            assert!(section.items.iter().any(|item| item.contains("Not reported")));
            assert!(section.items.iter().any(|item| {
                item.contains(changed_label) && item.contains(changed_value)
            }));
            assert!(section.items.iter().any(|item| item.contains(context_label)));
            for (code, expected) in [
                (
                    "vram_telemetry_unknown",
                    if locale == crate::settings::Locale::Czech {
                        "Telemetrie VRAM nebyla dostupná; použil se konzervativní kontext."
                    } else {
                        "VRAM telemetry was unavailable; conservative context was used."
                    },
                ),
                (
                    "context_budget_factor",
                    if locale == crate::settings::Locale::Czech {
                        "Nastavený koeficient rozpočtu snížil kontext."
                    } else {
                        "Configured context budget factor reduced the context."
                    },
                ),
            ] {
                assert_eq!(super::context_adjustment_reason(locale, code), expected);
            }
        }

        let absent = localized_projection(
            crate::settings::Locale::English,
            "Home",
            &json!({"action":"local_ai_task","output":{"execution_profile":{}}}),
        );
        assert!(!absent
            .sections
            .iter()
            .any(|section| section.title == "Execution context"));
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
