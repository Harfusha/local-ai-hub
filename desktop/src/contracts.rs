use serde_json::{json, Value};

pub(super) fn request(op: &str, args: Value) -> Value {
    json!({"op": op, "args": args})
}
pub(super) fn semaphore_acquire_request(
    name: &str,
    owner: &str,
    capacity: i64,
    ttl_seconds: i64,
    timeout: i64,
) -> Value {
    request(
        "semaphore_acquire",
        json!({"name": name, "id": owner,
        "capacity": capacity, "ttl_seconds": ttl_seconds, "timeout": timeout,
        "confirmed": true}),
    )
}
pub(super) fn incident_record_args(
    operation_class: &str,
    error_class: &str,
    redacted_message: &str,
    root_cause: &str,
    verified_fix: &str,
    resolved: bool,
    confidence: f64,
) -> Value {
    json!({"operation_class": operation_class, "error_class": error_class,
        "redacted_message": redacted_message, "root_cause": root_cause,
        "verified_fix": verified_fix, "resolved": resolved, "confidence": confidence})
}
pub(super) fn operator_request(name: &str, root: &str, fields: Value, confirmed: bool) -> Value {
    request(
        "operator_run",
        json!({"name": name, "root": root, "fields": fields, "confirmed": confirmed}),
    )
}
pub(super) fn operator_scope_root<'a>(name: &str, root: &'a str, fields: &Value) -> &'a str {
    if name == "Stage compressed instructions" && fields["all-agents"] == true {
        ""
    } else {
        root
    }
}
pub(super) fn instruction_stage_request(
    root: &str,
    model: &str,
    staging_dir: &str,
    all_agents: bool,
) -> Value {
    let mut fields = json!({"model": model, "all-agents": all_agents});
    if !staging_dir.trim().is_empty() {
        fields["staging-dir"] = json!(staging_dir);
    }
    operator_request(
        "Stage compressed instructions",
        if all_agents { "" } else { root },
        fields,
        true,
    )
}

pub(super) fn project_config_lines(value: &str) -> Vec<String> {
    value
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(str::to_owned)
        .collect()
}

pub(super) fn project_config_update_patch(
    baseline: &Value,
    exclude_paths: &str,
    force_include_paths: &str,
    model_profile: &str,
) -> Value {
    let mut patch = serde_json::Map::new();
    let excludes = project_config_lines(exclude_paths);
    let includes = project_config_lines(force_include_paths);
    if baseline["exclude_paths"] != json!(excludes) {
        patch.insert("exclude_paths".into(), json!(excludes));
    }
    if baseline["force_include_paths"] != json!(includes) {
        patch.insert("force_include_paths".into(), json!(includes));
    }
    if baseline["model_profile"].as_str() != Some(model_profile) {
        patch.insert("model_profile".into(), json!(model_profile));
    }
    Value::Object(patch)
}

pub(super) fn project_config_update_request(root: &str, revision: &str, patch: Value) -> Value {
    request(
        "project_config_update",
        json!({"root": root, "expected_revision": revision, "patch": patch, "confirmed": true}),
    )
}

pub(super) struct TaskCreateInput<'a> {
    pub(super) root: &'a str,
    pub(super) goal: &'a str,
    pub(super) criteria: &'a str,
    pub(super) scope: &'a str,
    pub(super) risk_profile: &'a str,
    pub(super) description: &'a str,
    pub(super) non_goals: &'a str,
    pub(super) constraints: &'a str,
    pub(super) session_id: &'a str,
    pub(super) slo_json: &'a str,
}

pub(super) fn task_create_payload(input: TaskCreateInput<'_>) -> Result<Value, String> {
    let slo_profile = if input.slo_json.trim().is_empty() {
        json!({})
    } else {
        let value: Value = serde_json::from_str(input.slo_json)
            .map_err(|error| format!("SLO profile must be a JSON object: {error}"))?;
        if !value.is_object() {
            return Err("SLO profile must be a JSON object".into());
        }
        value
    };
    let lines = |value: &str| {
        value
            .lines()
            .map(str::trim)
            .filter(|line| !line.is_empty())
            .map(str::to_owned)
            .collect::<Vec<_>>()
    };
    let mut context = serde_json::Map::new();
    if !input.session_id.trim().is_empty() {
        context.insert("session_id".into(), json!(input.session_id.trim()));
    }

    Ok(request(
        "task_create",
        json!({
            "root": input.root,
            "contract": {
                "goal": input.goal,
                "acceptance_criteria": lines(input.criteria),
                "scope": input.scope,
                "risk_profile": input.risk_profile,
                "description": input.description,
                "non_goals": lines(input.non_goals),
                "constraints": lines(input.constraints),
                "slo_profile": slo_profile
            },
            "context": context,
            "confirmed": true
        }),
    ))
}

pub(super) fn task_revision_payload(
    input: TaskCreateInput<'_>,
    task_id: &str,
    reason: &str,
    expected_revision: &str,
) -> Result<Value, String> {
    let revision = expected_revision
        .trim()
        .parse::<u64>()
        .ok()
        .filter(|value| *value > 0)
        .ok_or_else(|| "Inspect task and enter its positive contract revision".to_string())?;
    let session_id = input.session_id.trim().to_owned();
    let mut payload = task_create_payload(input)?;
    payload["op"] = json!("task");
    let args = payload["args"]
        .as_object_mut()
        .ok_or_else(|| "Task revision payload is invalid".to_string())?;
    args.insert("action".into(), json!("revise"));
    args.insert("id".into(), json!(task_id));
    args.insert("reason".into(), json!(reason));
    args.insert("expected_revision".into(), json!(revision));
    args.get_mut("context")
        .and_then(Value::as_object_mut)
        .ok_or_else(|| "Task revision context is invalid".to_string())?
        .insert("session_id".into(), json!(session_id));
    Ok(payload)
}

// The confirmation shows the exact target and reviewed mutation fields.
// Never dump an arbitrary request (e.g. image bytes, archive passwords).
pub(super) fn confirmation_items(payload: &Value) -> Vec<(String, String)> {
    let args = &payload["args"];
    if payload["op"] == "operator_run" {
        let mut items = Vec::new();
        for key in ["root", "name"] {
            if let Some(value) = args.get(key).and_then(Value::as_str) {
                if key == "root" && value.is_empty() {
                    continue;
                }
                items.push((key.into(), value.into()));
            }
        }
        if let Some(fields) = args["fields"].as_object() {
            for (key, value) in fields {
                let text = value
                    .as_str()
                    .map(str::to_owned)
                    .unwrap_or_else(|| value.to_string());
                items.push((key.clone(), text));
            }
        }
        return items;
    }
    if payload["op"] == "task_create" || payload["args"]["action"] == "revise" {
        let mut items = Vec::new();
        if let Some(root) = args["root"].as_str() {
            items.push(("root".into(), root.into()));
        }
        if payload["args"]["action"] == "revise" {
            for key in ["id", "reason", "expected_revision"] {
                if let Some(value) = args[key].as_str() {
                    items.push((key.into(), value.into()));
                } else if let Some(value) = args[key].as_u64() {
                    items.push((key.into(), value.to_string()));
                }
            }
        }
        for key in [
            "goal",
            "acceptance_criteria",
            "scope",
            "risk_profile",
            "description",
            "non_goals",
            "constraints",
            "slo_profile",
        ] {
            if let Some(value) = args["contract"].get(key) {
                let text = value
                    .as_str()
                    .map(str::to_owned)
                    .unwrap_or_else(|| value.to_string());
                items.push((format!("contract.{key}"), text));
            }
        }
        if let Some(session_id) = args["context"]["session_id"].as_str() {
            items.push(("session_id".into(), session_id.into()));
        }
        return items;
    }
    [
        "root",
        "id",
        "task_id",
        "execution_id",
        "action",
        "file",
        "revision",
        "version",
        "manifest",
        "manifest_sha256",
        "staging_dir",
        "image_sha256",
        "key",
        "status",
        "scope",
        "kind",
        "name",
        "client",
        "model",
        "mode",
        "stream",
        "session_id",
        "record_id",
        "owner",
        "clone_id",
        "worktree_id",
        "branch",
        "global",
        "purge",
        "capacity",
        "title",
        "description",
        "criteria",
        "next_action",
        "accountable_role",
        "blocker",
        "lifecycle",
        "default_target_ref",
        "work_phase",
        "order",
        "depends_on_json",
        "goal",
        "risk",
        "reason",
        "non_goals",
        "constraints",
        "slo",
        "resolution",
        "message",
        "root_cause",
        "fix",
        "feature",
        "enabled",
        "prompt",
        "template",
        "variables_json",
        "suite_name",
        "num_tokens",
        "context_tokens",
        "quality_pass",
        "test_pass",
        "duration_ms",
    ]
    .iter()
    .filter_map(|key| {
        let value = args.get(*key)?;
        if value.is_null() {
            return None;
        }
        let text = value
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| value.to_string());
        Some(((*key).to_owned(), text))
    })
    .collect()
}
pub(super) fn view_request(view: &str, root: &str, id: &str) -> Value {
    let op = match view {
        "Updates" => "update_status",
        "Plans" => "plans",
        "Plan board" => "plan_board",
        "Semaphores" => "semaphores",
        "Worktrees" => "worktrees",
        "Project config" => "project_config",
        _ => "read",
    };
    request(op, json!({"view": view, "root": root, "id": id}))
}
pub(super) fn activity_page_request(after: i64) -> Value {
    request("read", json!({"view": "Activity", "after": after}))
}
pub(super) fn update_check_request() -> Value {
    request("update_check", json!({}))
}
pub(super) fn work_order_inventory_request(
    root: &str,
    status: &str,
    limit: i64,
    offset: i64,
    sort: &str,
    descending: bool,
) -> Value {
    request(
        "work_order",
        json!({
            "action":"inventory", "root":root, "status":status, "limit":limit, "offset":offset,
            "sort":sort, "descending":descending,
        }),
    )
}
pub(super) fn update_install_request(version: &str, revision: &str) -> Value {
    request(
        "update_install",
        json!({"version": version, "revision": revision, "confirmed": true}),
    )
}
pub(super) fn update_candidate<'a>(view: &str, snapshot: &'a Value) -> Option<(&'a str, &'a str)> {
    if view != "Updates"
        || snapshot["success"] != true
        || snapshot["eligible"] != true
        || snapshot.pointer("/check/status")?.as_str()? != "update_available"
    {
        return None;
    }
    let version = snapshot.pointer("/check/target_version")?.as_str()?;
    let revision = snapshot.pointer("/check/revision")?.as_str()?;
    (!version.is_empty() && !revision.is_empty()).then_some((version, revision))
}
// Only follow an explicit trace identifier returned by the server. A request
// ID, task ID or job ID is not a trace ID and must never be guessed.
pub(super) fn filtered_log_lines<'a>(response: &'a Value, filter: &str) -> Option<Vec<&'a str>> {
    let lines = response.get("lines")?.as_array()?;
    let needle = filter.trim().to_lowercase();
    Some(
        lines
            .iter()
            .filter_map(Value::as_str)
            .filter(|line| needle.is_empty() || line.to_lowercase().contains(&needle))
            .collect(),
    )
}
pub(super) fn linked_trace(record: &Value) -> Option<&str> {
    record.get("trace_id").and_then(Value::as_str).filter(|id| {
        !id.is_empty()
            && id.len() <= 200
            && id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
    })
}

pub(super) fn vision_request_id(response: &Value) -> Option<&str> {
    if response["success"] != true {
        return None;
    }
    response["request_id"].as_str().filter(|id| {
        !id.trim().is_empty()
            && id.len() <= 128
            && id.is_ascii()
            && id.bytes().all(|byte| (0x21..=0x7e).contains(&byte))
    })
}
// Plan edits are based on the complete server document, not the potentially
// truncated Kanban projection. An omitted field is never silently overwritten.
