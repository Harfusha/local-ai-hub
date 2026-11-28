//! Native schema-aware presentation of operational records. Missing data stays unknown.
use serde_json::Value;

pub struct Records<'a> {
    pub columns: &'static [&'static str],
    pub values: Vec<&'a Value>,
}

pub fn records<'a>(view: &str, response: &'a Value) -> Option<Records<'a>> {
    if view == "Semaphores" {
        let semaphores = response.get("semaphores")?.as_object()?;
        return Some(Records {
            columns: &[
                "name",
                "capacity",
                "active_count",
                "queue_length",
                "updated_at",
            ],
            values: semaphores.values().take(12_000).collect(),
        });
    }
    let (paths, columns): (&[&str], &[&str]) = match view {
        "Requests" => (
            &["/timeline"],
            &[
                "request_id",
                "project",
                "agent",
                "action",
                "status_code",
                "duration_ms",
                "error_type",
            ],
        ),
        "Telemetry history" => (
            &["/timeline"],
            &[
                "id",
                "timestamp",
                "event_type",
                "agent",
                "action",
                "duration_ms",
                "success",
                "route",
                "stage",
                "error_type",
            ],
        ),
        "Diagnostics" => (&["/checks"], &["component", "status", "detail"]),
        "Active requests" => (
            &["/observability/active_requests"],
            &[
                "request_id",
                "agent",
                "action",
                "project",
                "duration_ms",
                "state",
            ],
        ),
        "Scheduler queue" => (
            &["/scheduler/pending_jobs"],
            &[
                "job_id",
                "state",
                "model",
                "source",
                "agent",
                "wait_ms",
                "wait_reason",
            ],
        ),
        "Scheduler running" => (
            &["/scheduler/inflight_jobs"],
            &[
                "job_id",
                "state",
                "model",
                "source",
                "agent",
                "wait_ms",
                "service_ms",
            ],
        ),
        "Recovery journal" => (
            &["/recovery/recent"],
            &["request_id", "action", "state", "updated_at", "detail"],
        ),
        "Async jobs" => (
            &[
                "/async_jobs/recent",
                "/async_jobs/jobs",
                "/async_jobs/items",
            ],
            &[
                "job_id",
                "action",
                "state",
                "created_at",
                "updated_at",
                "error",
            ],
        ),
        "Work orders" => (
            &[
                "/work_orchestrator/recent",
                "/work_orchestrator/orders",
                "/work_orchestrator/items",
            ],
            &["work_id", "goal", "state", "updated_at", "error"],
        ),
        "Trace index" => (
            &["/items"],
            &[
                "trace_id",
                "request_id",
                "action",
                "agent",
                "kind",
                "status",
                "duration_ms",
                "updated_at",
            ],
        ),
        "Commands" => (
            &["/runtime_stats/commands/active"],
            &["command", "cwd", "class", "age_ms", "timeout_seconds"],
        ),
        "Process sessions" => (
            &["/observability/sessions"],
            &[
                "session_id",
                "pid",
                "status",
                "started_at",
                "duration_seconds",
                "events",
                "cache_hit_rate",
                "version",
            ],
        ),
        "Recent errors" => (
            &["/observability/recent_errors"],
            &[
                "component",
                "operation",
                "safe_message",
                "count",
                "recovered_count",
                "last_seen",
            ],
        ),
        "Run history" => (
            &["/tasks", "/items"],
            &[
                "task_id",
                "goal",
                "status",
                "owner",
                "tokens_used",
                "updated_at",
            ],
        ),
        "Tasks" => (
            &["/tasks", "/items"],
            &["task_id", "goal", "status", "updated_at", "root"],
        ),
        "Memory" => (
            &["/records", "/memory", "/items"],
            &[
                "record_id",
                "key",
                "scope",
                "kind",
                "status",
                "confidence",
                "provenance",
                "created_at",
                "updated_at",
            ],
        ),
        "Search workspaces" => (
            &["/workspaces"],
            &["root", "path", "workspace", "status", "documents", "chunks"],
        ),
        "Endpoint analytics" => (
            &["/items"],
            &[
                "name",
                "type",
                "calls",
                "success_rate",
                "p50_ms",
                "p95_ms",
                "p99_ms",
                "status",
            ],
        ),
        "Incidents" => (
            &["/incidents", "/items"],
            &[
                "incident_id",
                "operation_class",
                "error_class",
                "redacted_message",
                "status",
                "resolved",
                "attempts",
                "confidence",
                "updated_at",
            ],
        ),
        "Projects" => (
            &["/projects", "/preprocessing/projects"],
            &[
                "root",
                "project",
                "status",
                "phase",
                "overall_progress_pct",
                "phase_progress_pct",
                "phase_progress_measured",
                "speed_str",
                "eta_str",
                "progress_age_seconds",
                "paused",
                "waiting",
                "active_detail",
                "waiting_reason",
                "last_error_short",
                "files",
                "hashed_files",
                "file_cards",
                "pending_file_card_enrichment",
                "code_index_files",
                "rag_files",
                "rag_indexed_files",
                "rag_chunked_files",
                "rag_chunks",
            ],
        ),
        "Plans" => (
            &["/plans", "/items"],
            &["id", "title", "lifecycle", "file_revision"],
        ),
        "Worktrees" => (
            &["/worktrees", "/items"],
            &["path", "branch", "head", "status"],
        ),
        "File leases" => (
            &["/leases"],
            &["lease_id", "owner", "root", "path", "purpose", "expires_at"],
        ),
        "Session briefing" => (&["/active_tasks"], &["task_id", "goal", "status", "phase"]),
        "Model inventory" => (&["/data"], &["id", "owned_by", "object"]),
        "Ollama management" => (
            &["/models"],
            &["name", "size_gb", "modified_at", "running", "vram_mb"],
        ),
        "Resident inventory" => (
            &["/loaded_model_details"],
            &[
                "name",
                "context_length",
                "parameter_size",
                "quantization",
                "vram_bytes",
                "size_bytes",
                "gpu_fraction",
                "cpu_offload_fraction",
                "expires_at",
            ],
        ),
        "Execution profiles" => (
            &[
                "/runtime_profile/execution/models",
                "/model_execution/models",
            ],
            &[
                "model",
                "tier",
                "num_ctx",
                "max_ctx",
                "parallel_limit",
                "think",
                "prompt_budget_tokens",
            ],
        ),
        "Model statistics" => (
            &["/observability/by_model"],
            &["model", "calls", "avg_ms", "avg_load_ms", "failures"],
        ),
        "Cache layers" => (
            &["/observability/cache_layers"],
            &["layer", "calls", "avg_ms", "context_tokens_avoided_est"],
        ),
        "Agent statistics" => (
            &["/observability/by_agent"],
            &[
                "agent",
                "requests",
                "local_inference_calls",
                "avg_ms",
                "failures",
            ],
        ),
        "Execution routes" => (
            &["/observability/execution_routes"],
            &[
                "route",
                "task_type",
                "complexity",
                "calls",
                "avg_ms",
                "failures",
            ],
        ),
        "Laya capture" => (
            &[
                "/observability/laya_capture_reasons",
                "/observability/laya_capture_stages",
            ],
            &["stage", "reason", "error_type", "calls", "failures"],
        ),
        "Activity" | "Agent event stream" => (
            &["/events", "/items"],
            &["seq", "kind", "agent", "action", "success", "duration_ms"],
        ),
        _ => return None,
    };
    if view == "Resident inventory" && crate::summary::resident_inventory(response) != "Loaded" {
        return None;
    }
    let values = paths
        .iter()
        .find_map(|p| response.pointer(p).and_then(Value::as_array))?;
    let values = if view == "Laya capture" && values.is_empty() {
        response
            .pointer("/observability/laya_capture_stages")
            .and_then(Value::as_array)
            .unwrap_or(values)
    } else {
        values
    };
    Some(Records {
        columns,
        values: values.iter().take(12_000).collect(),
    })
}

pub fn selection_id<'a>(view: &str, item: &'a Value) -> Option<&'a str> {
    let key = match view {
        "Requests" => "request_id",
        "Trace index" => "trace_id",
        "Tasks" | "Run history" => "task_id",
        "Async jobs" | "Scheduler queue" | "Scheduler running" => "job_id",
        "Work orders" => "work_id",
        "Plans" => "id",
        "Ollama management" => "name",
        "File leases" => "lease_id",
        "Worktrees" => "path",
        _ => return None,
    };
    item.get(key)?.as_str().filter(|id| !id.trim().is_empty())
}

pub fn event_matches(event: &Value, kind_filter: &str) -> bool {
    kind_filter.is_empty() || event.get("kind").and_then(Value::as_str) == Some(kind_filter)
}

pub fn field<'a>(item: &'a Value, name: &str) -> &'a Value {
    item.get(name)
        .filter(|v| !v.is_null())
        .or_else(|| match name {
            "goal" => item.pointer("/contract/goal"),
            "tokens_used" => item.pointer("/checkpoint/state_data/tokens_used"),
            "status" => item.get("state"),
            _ => None,
        })
        .unwrap_or(&Value::Null)
}

pub fn request_matches(item: &Value, status: &str, action: &str) -> bool {
    if !action.is_empty() && item["action"].as_str() != Some(action) {
        return false;
    }
    let code = item["status_code"].as_u64();
    match status {
        "failed" => item["success"].as_bool() == Some(false) || code.is_some_and(|n| n >= 400),
        "2xx" => code.is_some_and(|n| (200..300).contains(&n)),
        "4xx" => code.is_some_and(|n| (400..500).contains(&n)),
        "5xx" => code.is_some_and(|n| (500..600).contains(&n)),
        _ => true,
    }
}

pub fn request_period_matches(item: &Value, period: &str, now_epoch_seconds: f64) -> bool {
    let window_seconds = match period {
        "" => return true,
        "3600" => 3600.0,
        "86400" => 86_400.0,
        "604800" => 604_800.0,
        "2592000" => 2_592_000.0,
        _ => return false,
    };
    item.get("created_at")
        .and_then(Value::as_f64)
        .or_else(|| {
            item.get("created_at")
                .and_then(Value::as_i64)
                .map(|value| value as f64)
        })
        .is_some_and(|created_at| created_at >= now_epoch_seconds - window_seconds)
}

pub fn endpoint_matches(item: &Value, scope: &str) -> bool {
    match scope {
        "active" => item["calls"].as_u64().is_some_and(|n| n > 0),
        "unused" => item["calls"].as_u64() == Some(0),
        _ => true,
    }
}

pub fn sort_records(values: &mut [&Value], key: &str, descending: bool) {
    use std::cmp::Ordering;
    values.sort_by(|a, b| {
        let a = field(a, key);
        let b = field(b, key);
        match (a.is_null(), b.is_null()) {
            (true, true) => Ordering::Equal,
            (true, false) => Ordering::Greater,
            (false, true) => Ordering::Less,
            _ => {
                let order = match (a.as_f64(), b.as_f64()) {
                    (Some(a), Some(b)) => a.total_cmp(&b),
                    _ => display(a).to_lowercase().cmp(&display(b).to_lowercase()),
                };
                if descending {
                    order.reverse()
                } else {
                    order
                }
            }
        }
    });
}

pub fn trace_matches(item: &Value, query: &str) -> bool {
    let query = query.trim().to_lowercase();
    query.is_empty()
        || [
            "trace_id",
            "request_id",
            "action",
            "source",
            "kind",
            "project",
            "agent",
            "model",
            "error_type",
            "error",
        ]
        .iter()
        .filter_map(|field| item.get(field))
        .filter(|value| !value.is_null())
        .any(|value| display(value).to_lowercase().contains(&query))
}

pub fn sort_trace_records(values: &mut [&Value], mode: &str) {
    let time = |item: &Value| {
        item["updated_at"]
            .as_f64()
            .or_else(|| item["created_at"].as_f64())
            .unwrap_or(0.0)
    };
    values.sort_by(|a, b| {
        let latest = || time(b).total_cmp(&time(a));
        match mode {
            "oldest" => time(a).total_cmp(&time(b)),
            "action" => display(&a["action"])
                .to_lowercase()
                .cmp(&display(&b["action"]).to_lowercase())
                .then_with(latest),
            "duration" => {
                let duration = |item: &Value| {
                    item["updated_at"].as_f64().unwrap_or(0.0)
                        - item["created_at"].as_f64().unwrap_or(0.0)
                };
                duration(b).total_cmp(&duration(a)).then_with(latest)
            }
            "state" => display(&a["status"])
                .to_lowercase()
                .cmp(&display(&b["status"]).to_lowercase())
                .then_with(latest),
            _ => latest(),
        }
    });
}

pub fn display(value: &Value) -> String {
    match value {
        Value::Null => "Unavailable".into(),
        Value::String(s) => s.clone(),
        _ => value.to_string(),
    }
}

pub fn board_columns(response: &Value) -> Option<Vec<(&str, &[Value])>> {
    let columns = response.get("columns")?.as_object()?;
    let mut result = Vec::new();
    for state in [
        "planned",
        "ready",
        "in_progress",
        "blocked",
        "source_ready",
        "done",
    ] {
        if let Some(items) = columns.get(state) {
            result.push((state, items.as_array()?.as_slice()));
        }
    }
    if result.len() != columns.len() {
        for (state, items) in columns {
            if !result.iter().any(|(key, _)| *key == state.as_str()) {
                result.push((state.as_str(), items.as_array()?.as_slice()));
            }
        }
    }
    Some(result)
}

pub fn progress(response: &Value) -> Option<(usize, usize, usize)> {
    let columns = board_columns(response)?;
    let total = columns.iter().map(|(_, cards)| cards.len()).sum();
    let declared = columns
        .iter()
        .filter(|(state, _)| *state == "done")
        .map(|(_, cards)| cards.len())
        .sum();
    let verified = columns
        .iter()
        .filter(|(state, _)| *state == "done")
        .flat_map(|(_, cards)| cards.iter())
        .filter(|card| card["verified"].as_bool() == Some(true))
        .count();
    Some((total, declared, verified))
}

pub fn merge_events(buffer: &mut Vec<Value>, incoming: &[Value], limit: usize) {
    use std::collections::BTreeSet;
    let mut ids: BTreeSet<i64> = buffer.iter().filter_map(|v| v["seq"].as_i64()).collect();
    for event in incoming {
        if let Some(id) = event["seq"].as_i64() {
            if ids.insert(id) {
                buffer.push(event.clone());
            }
        }
    }
    buffer.sort_by_key(|v| v["seq"].as_i64().unwrap_or_default());
    if buffer.len() > limit {
        buffer.drain(..buffer.len() - limit);
    }
    let mut bytes = 0usize;
    let retained = buffer
        .iter()
        .rev()
        .take_while(|event| {
            bytes = bytes.saturating_add(event.to_string().len());
            bytes <= 8_000_000
        })
        .count();
    if retained < buffer.len() {
        buffer.drain(..buffer.len() - retained);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn selection_uses_view_specific_identity() {
        let item = json!({"trace_id":"trace_a","request_id":"request_a","task_id":"task_a","job_id":"job_a","lease_id":"lease_a"});
        assert_eq!(selection_id("Tasks", &item), Some("task_a"));
        assert_eq!(selection_id("Trace index", &item), Some("trace_a"));
        assert_eq!(selection_id("Requests", &item), Some("request_a"));
        assert_eq!(selection_id("Async jobs", &item), Some("job_a"));
        assert_eq!(selection_id("File leases", &item), Some("lease_a"));
        assert_eq!(selection_id("Work orders", &item), None);
        assert_eq!(selection_id("Memory", &item), None);
    }
    #[test]
    fn semaphore_and_lease_tables_use_canonical_shapes() {
        let response = json!({"semaphores":{"gpu":{"name":"gpu","capacity":1}}});
        assert_eq!(records("Semaphores", &response).unwrap().values.len(), 1);
        assert!(records("Semaphores", &json!({})).is_none());
        let leases = json!({"leases":[{"lease_id":"lease_a","owner":"writer"}]});
        assert_eq!(
            records("File leases", &leases).unwrap().values[0]["owner"],
            "writer"
        );
    }
    #[test]
    fn missing_is_not_empty() {
        assert!(records("Requests", &json!({})).is_none());
        assert!(records("Requests", &json!({"observability":{"recent_http":[]}})).is_none());
        assert!(records("Requests", &json!({"timeline":[]}))
            .unwrap()
            .values
            .is_empty());
    }

    #[test]
    fn requests_read_the_paged_http_timeline() {
        let response = json!({"timeline":[{"request_id":"request-1"}],"observability":{"recent_http":[{"request_id":"legacy"}]}});
        let table = records("Requests", &response).unwrap();
        assert_eq!(table.values.len(), 1);
        assert_eq!(table.values[0]["request_id"], "request-1");
    }
    #[test]
    fn verified_completion_is_not_declared_completion() {
        let board =
            json!({"columns":{"done":[{"verified":true},{"verified":false},{}],"blocked":[{}]}});
        assert_eq!(progress(&board), Some((4, 3, 1)));
    }
    #[test]
    fn live_event_buffer_deduplicates_and_caps() {
        let mut buffer = vec![json!({"seq": 1}), json!({"seq": 2})];
        merge_events(
            &mut buffer,
            &[json!({"seq": 2}), json!({"seq": 3}), json!({"seq": 4})],
            3,
        );
        assert_eq!(
            buffer,
            vec![json!({"seq": 2}), json!({"seq": 3}), json!({"seq": 4})]
        );
    }
    #[test]
    fn event_kind_filter_matches_exact_kind_and_keeps_all_when_unset() {
        let event = json!({"seq": 1, "kind": "task.created"});
        assert!(event_matches(&event, ""));
        assert!(event_matches(&event, "task.created"));
        assert!(!event_matches(&event, "task.updated"));
        assert!(!event_matches(&json!({"seq": 2}), "task.created"));
    }
    #[test]
    fn memory_provenance_is_not_discarded() {
        let response = json!({"records":[{"key":"fact","provenance":{"root":"/project","repository":"repo"},"created_at":123}]});
        let table = records("Memory", &response).unwrap();
        assert!(table.columns.contains(&"provenance"));
        assert_eq!(table.values[0]["provenance"]["root"], "/project");
    }
    #[test]
    fn workspace_inventory_is_read_only_and_missing_is_unknown() {
        assert!(records("Search workspaces", &json!({})).is_none());
        let response = json!({"workspaces":[{"root":"/project","status":"unknown"}]});
        let table = records("Search workspaces", &response).unwrap();
        assert_eq!(table.values[0]["status"], "unknown");
    }
    #[test]
    fn project_inventory_surfaces_progress_and_index_health_metrics() {
        let response = json!({"projects":[{"root":"/project","status":"running","phase":"rag","overall_progress_pct":72.0,"phase_progress_pct":40.0,"phase_progress_measured":true,"speed_str":"20 files/min","eta_str":"2m","progress_age_seconds":3.0,"paused":false,"waiting":true,"waiting_reason":"Waiting for scheduler background capacity","last_error_short":"","files":120,"hashed_files":115,"file_cards":110,"code_index_files":100,"rag_files":90,"rag_indexed_files":80,"rag_chunked_files":75,"rag_chunks":240,"pending_file_card_enrichment":13}]});
        let table = records("Projects", &response).unwrap();
        for column in [
            "status",
            "overall_progress_pct",
            "phase_progress_pct",
            "phase_progress_measured",
            "speed_str",
            "eta_str",
            "progress_age_seconds",
            "paused",
            "waiting",
            "waiting_reason",
            "last_error_short",
            "files",
            "hashed_files",
            "file_cards",
            "code_index_files",
            "rag_files",
            "rag_indexed_files",
            "rag_chunked_files",
            "rag_chunks",
            "pending_file_card_enrichment",
        ] {
            assert!(
                table.columns.contains(&column),
                "missing project column {column}"
            );
        }
        assert_eq!(table.values[0]["rag_chunks"], 240);
        assert_eq!(table.values[0]["pending_file_card_enrichment"], 13);
    }
    #[test]
    fn unavailable_fields_are_not_zero() {
        assert_eq!(display(&Value::Null), "Unavailable");
        assert_eq!(display(&json!(false)), "false");
    }
}

#[cfg(test)]
mod endpoint_filter_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn unknown_counts_are_neither_active_nor_unused() {
        assert!(!endpoint_matches(&json!({}), "active"));
        assert!(!endpoint_matches(&json!({}), "unused"));
        assert!(endpoint_matches(&json!({"calls": 0}), "unused"));
    }

    #[test]
    fn missing_metric_sorts_after_measured_zero_in_both_directions() {
        let a = json!({"calls": 0});
        let b = json!({});
        let c = json!({"calls": 2});
        let mut rows = vec![&b, &a, &c];
        sort_records(&mut rows, "calls", true);
        assert_eq!(rows, vec![&c, &a, &b]);
        sort_records(&mut rows, "calls", false);
        assert_eq!(rows, vec![&a, &c, &b]);
    }
}

#[cfg(test)]
mod request_filter_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn request_period_filter_uses_epoch_window_and_keeps_all_loaded() {
        let item = json!({"created_at": 9_900});
        assert!(request_period_matches(&item, "3600", 13_500.0));
        assert!(!request_period_matches(&item, "3600", 13_500.1));
        assert!(request_period_matches(&json!({}), "", 13_500.0));
        assert!(!request_period_matches(&json!({}), "3600", 13_500.0));
        assert!(!request_period_matches(&item, "invalid", 13_500.0));
    }

    #[test]
    fn request_filters_preserve_unknown_status_and_exact_action() {
        assert!(!request_matches(&json!({"action":"read"}), "2xx", ""));
        assert!(request_matches(
            &json!({"action":"read","status_code":503}),
            "failed",
            "read"
        ));
        assert!(!request_matches(
            &json!({"action":"read","status_code":503}),
            "failed",
            "re"
        ));
        assert!(request_matches(&json!({"success":false}), "failed", ""));
    }
}

#[cfg(test)]
mod trace_sort_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn trace_sort_matches_table_modes_and_uses_latest_as_tie_breaker() {
        let older = json!({"action":"zeta","status":"failed","created_at":10,"updated_at":20,"duration_ms":10});
        let longer = json!({"action":"alpha","status":"running","created_at":10,"updated_at":40,"duration_ms":30});
        let newest = json!({"action":"alpha","status":"failed","created_at":30,"updated_at":50,"duration_ms":20});
        let mut rows = vec![&older, &newest, &longer];

        sort_trace_records(&mut rows, "newest");
        assert_eq!(rows, vec![&newest, &longer, &older]);
        sort_trace_records(&mut rows, "oldest");
        assert_eq!(rows, vec![&older, &longer, &newest]);
        sort_trace_records(&mut rows, "action");
        assert_eq!(rows, vec![&newest, &longer, &older]);
        sort_trace_records(&mut rows, "duration");
        assert_eq!(rows, vec![&longer, &newest, &older]);
        sort_trace_records(&mut rows, "state");
        assert_eq!(rows, vec![&newest, &older, &longer]);
    }

    #[test]
    fn trace_search_checks_dashboard_metadata_fields_case_insensitively() {
        let item = json!({"trace_id":"trace-1","request_id":"req-2","action":"MCP Call","project":"alpha","error":"timeout"});
        assert!(trace_matches(&item, "REQ-2"));
        assert!(trace_matches(&item, "timeout"));
        assert!(trace_matches(&item, ""));
        assert!(!trace_matches(&item, "missing"));
        assert!(!trace_matches(&item, "unavailable"));
    }
}
