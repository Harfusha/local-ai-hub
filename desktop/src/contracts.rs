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

#[expect(
    clippy::too_many_arguments,
    reason = "The flat editor fields mirror the existing project-config update contract."
)]
pub(super) fn project_config_update_patch(
    baseline: &Value,
    exclude_paths: &str,
    force_include_paths: &str,
    model_profile: &str,
    skip_phases: &[bool; 3],
    text_extensions: &str,
    binary_extensions: &str,
    max_file_size_enabled: bool,
    max_file_size_bytes: u64,
    entry_points: &str,
    pinned_context: &str,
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
    let phases = ["rag", "call_graph", "modules"];
    let selected = phases
        .iter()
        .zip(skip_phases)
        .filter_map(|(phase, selected)| selected.then_some(*phase))
        .collect::<Vec<_>>();
    let phase_changed = baseline["skip_phases"]
        .as_array()
        .map_or(!selected.is_empty(), |values| {
            values.iter().filter_map(Value::as_str).collect::<Vec<_>>() != selected
        });
    if phase_changed {
        patch.insert("skip_phases".into(), json!(selected));
    }
    let text_extensions = project_config_lines(text_extensions);
    let binary_extensions = project_config_lines(binary_extensions);
    if baseline["custom_extensions"] != json!(text_extensions)
        || baseline["binary_extensions"] != json!(binary_extensions)
    {
        patch.insert(
            "custom_extensions".into(),
            json!({
                "text": text_extensions,
                "binary": binary_extensions
            }),
        );
    }
    let saved_max_file_size = baseline["max_file_size_bytes"].as_u64();
    if max_file_size_enabled && saved_max_file_size != Some(max_file_size_bytes) {
        patch.insert(
            "file_limits".into(),
            json!({"max_file_size_bytes":max_file_size_bytes}),
        );
    } else if !max_file_size_enabled && saved_max_file_size.is_some() {
        patch.insert("file_limits".into(), json!({"max_file_size_bytes":null}));
    }
    let entry_points = project_config_lines(entry_points);
    if baseline["entry_points"] != json!(entry_points) {
        patch.insert("entry_points".into(), json!(entry_points));
    }
    let pinned_context = project_config_lines(pinned_context);
    if baseline["pinned_context"] != json!(pinned_context) {
        patch.insert("pinned_context".into(), json!(pinned_context));
    }
    Value::Object(patch)
}

pub(super) fn rag_route_stage_request(root: &str, device: &str) -> Value {
    request("rag_route_action", json!({"action":"rag_route_stage","root":root,"device":device,"confirmed":true}))
}

pub(super) fn rag_route_switch_request(root: &str, action: &str, identity: &str) -> Value {
    request("rag_route_action", json!({"action":action,"root":root,"route_request_id":identity,"confirmed":true}))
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

pub(super) fn prepare_verified_task_creation(payload: &mut Value) -> Result<(), String> {
    let contract = payload["args"]["contract"]
        .as_object_mut()
        .ok_or_else(|| "Task creation requires its reviewed contract".to_string())?;
    let mut profile = contract
        .get("slo_profile")
        .and_then(Value::as_object)
        .cloned()
        .ok_or_else(|| "SLO profile must be a JSON object".to_string())?;
    if profile.contains_key("verified_execution") {
        // Explicit execution graphs are validated by the canonical bridge and Hub.
        return Ok(());
    }
    let criteria = contract["acceptance_criteria"]
        .as_array()
        .ok_or_else(|| "Task criteria must be a list".to_string())?;
    let mut units = serde_json::Map::new();
    let mut names = Vec::new();
    for criterion in criteria {
        let Some((kind, name)) = criterion.as_str().and_then(|text| text.split_once(':')) else {
            return Err(
                "Each new criterion needs an evidence type: source_review:, test:, or benchmark:."
                    .into(),
            );
        };
        let (kind, name) = (kind.trim(), name.trim());
        if !matches!(kind, "source_review" | "test" | "benchmark") || name.is_empty() {
            return Err(
                "Use source_review:, test:, or benchmark: followed by the criterion.".into(),
            );
        }
        if units.contains_key(name) {
            return Err("Acceptance criteria must have unique names.".into());
        }
        names.push(name.to_owned());
        units.insert(name.to_owned(), json!({"evidence_type":kind}));
    }
    if units.is_empty() {
        return Err("Add at least one typed acceptance criterion before creating the task.".into());
    }
    contract.insert("acceptance_criteria".into(), json!(names));
    profile.insert(
        "verified_execution".into(),
        json!({"version":1,"units":units}),
    );
    contract.insert("slo_profile".into(), json!(profile));
    Ok(())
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

pub(super) fn apply_task_contract_lists(payload: &mut Value, lists: &Value) -> Result<(), String> {
    let lists = lists
        .as_object()
        .ok_or_else(|| "Task list draft is unavailable".to_string())?;
    for (field, values) in lists {
        if !matches!(
            field.as_str(),
            "acceptance_criteria" | "non_goals" | "constraints"
        ) {
            return Err("Unsupported task contract list field".into());
        }
        let values = values
            .as_array()
            .ok_or_else(|| format!("{field} must be a list of text entries"))?;
        if values.iter().any(|value| {
            value
                .as_str()
                .is_none_or(|text| text.trim().is_empty() || text.contains('\0'))
        }) {
            return Err(format!(
                "Each {field} entry needs text. Fill in or remove the empty entry."
            ));
        }
    }
    let contract = payload
        .pointer_mut("/args/contract")
        .and_then(Value::as_object_mut)
        .ok_or_else(|| "Task contract payload is unavailable".to_string())?;
    for (field, values) in lists {
        contract.insert(field.clone(), values.clone());
    }
    Ok(())
}

pub(super) fn task_revision_from_observed(
    input: TaskCreateInput<'_>,
    task_id: &str,
    reason: &str,
    expected_revision: &str,
    observed_task: &Value,
    lists: &Value,
) -> Result<Value, String> {
    if observed_task["task_id"].as_str() != Some(task_id) {
        return Err("Inspect the selected task before revising its contract.".into());
    }
    let mut payload = task_revision_payload(input, task_id, reason, expected_revision)?;
    let observed_revision = observed_task
        .pointer("/checkpoint/state_data/contract_revision")
        .map(Value::as_u64)
        .unwrap_or(Some(1));
    if observed_revision
        != payload
            .pointer("/args/expected_revision")
            .and_then(Value::as_u64)
    {
        return Err(
            "The task contract revision changed. Inspect the task again before saving.".into(),
        );
    }
    // Item boundaries are intentional: one criterion may contain several lines.
    // Start with the exact observed arrays before applying per-item edits.
    let original_lists = json!({
        "acceptance_criteria": observed_task["contract"]["acceptance_criteria"],
        "non_goals": observed_task["contract"]["non_goals"],
        "constraints": observed_task["contract"]["constraints"],
    });
    apply_task_contract_lists(&mut payload, &original_lists)?;
    apply_task_contract_lists(&mut payload, lists)?;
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
pub(super) fn activity_older_page_request(before: i64, limit: i64) -> Value {
    request("read", json!({"view": "Activity", "before": before, "limit": limit}))
}
pub(super) fn update_check_request() -> Value {
    request("update_check", json!({"confirmed": true}))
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
        || snapshot["busy"] == true
        || snapshot.pointer("/check/status")?.as_str()? != "update_available"
    {
        return None;
    }
    let version = snapshot.pointer("/check/target_version")?.as_str()?;
    let revision = snapshot.pointer("/check/revision")?.as_str()?;
    (!version.is_empty()
        && revision.len() == 40
        && revision.bytes().all(|byte| byte.is_ascii_hexdigit()))
    .then_some((version, revision))
}
// Only follow an explicit trace identifier returned by the server. A request
// ID, task ID or job ID is not a trace ID and must never be guessed.
#[cfg(test)]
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

#[cfg(test)]
mod task_list_tests {
    use super::*;

    fn input() -> TaskCreateInput<'static> {
        TaskCreateInput {
            root: "/repo",
            goal: "Verify the desktop",
            criteria: "first\nsecond\nthird",
            scope: "task",
            risk_profile: "normal",
            description: "Review",
            non_goals: "line one\nline two",
            constraints: "Keep existing behavior",
            session_id: "persisted_session",
            slo_json: "{}",
        }
    }

    fn observed() -> Value {
        json!({"task_id":"task_selected","checkpoint":{"state_data":{"contract_revision":3}},
            "contract":{"acceptance_criteria":["first\nsecond","third"],"non_goals":["line one\nline two"],"constraints":["Keep existing behavior"]}})
    }

    #[test]
    fn revising_unrelated_fields_preserves_original_multiline_item_boundaries() {
        let task = observed();
        let payload = task_revision_from_observed(
            input(),
            "task_selected",
            "Clarify description",
            "3",
            &task,
            &json!({}),
        )
        .unwrap();
        for field in ["acceptance_criteria", "non_goals", "constraints"] {
            assert_eq!(payload["args"]["contract"][field], task["contract"][field]);
        }
        assert_eq!(payload["args"]["expected_revision"], 3);
        assert_eq!(
            payload["args"]["context"]["session_id"],
            "persisted_session"
        );
    }

    #[test]
    fn per_item_edits_preserve_multiline_entries_for_revision_and_duplicate_creation() {
        let lists = json!({"acceptance_criteria":["One criterion\nwith two lines", "Another criterion"],
            "non_goals":[], "constraints":["One constraint\ncontinued"]});
        let revised = task_revision_from_observed(
            input(),
            "task_selected",
            "Update criteria",
            "3",
            &observed(),
            &lists,
        )
        .unwrap();
        let mut created = task_create_payload(input()).unwrap();
        apply_task_contract_lists(&mut created, &lists).unwrap();
        for field in ["acceptance_criteria", "non_goals", "constraints"] {
            assert_eq!(revised["args"]["contract"][field], lists[field]);
            assert_eq!(created["args"]["contract"][field], lists[field]);
        }
    }

    #[test]
    fn exact_entity_and_revision_are_required_for_observed_contract_revision() {
        assert!(task_revision_from_observed(
            input(),
            "task_other",
            "Reason",
            "3",
            &observed(),
            &json!({})
        )
        .is_err());
        assert!(task_revision_from_observed(
            input(),
            "task_selected",
            "Reason",
            "4",
            &observed(),
            &json!({})
        )
        .is_err());
    }

    #[test]
    fn invalid_list_edits_do_not_partially_modify_the_contract() {
        let mut payload = task_create_payload(input()).unwrap();
        let unchanged = payload.clone();
        for invalid in [
            json!({"acceptance_criteria":[""]}),
            json!({"constraints":[false]}),
            json!({"scope":["global"]}),
        ] {
            assert!(apply_task_contract_lists(&mut payload, &invalid).is_err());
            assert_eq!(payload, unchanged);
        }
    }
}

#[cfg(test)]
mod verified_creation_tests {
    use super::*;

    #[test]
    fn creation_projects_explicit_evidence_types_without_dropping_rich_contract_fields() {
        let mut payload = task_create_payload(TaskCreateInput {
            root: "/repo",
            goal: "Ship verified work",
            criteria: "source_review: review source\ntest: suite passes",
            scope: "task",
            risk_profile: "high",
            description: "Preserve exact scope",
            non_goals: "Other repositories",
            constraints: "No network",
            session_id: "session-a",
            slo_json: "{\"latency_ms\":100}",
        })
        .unwrap();
        prepare_verified_task_creation(&mut payload).unwrap();
        assert_eq!(
            payload["args"]["contract"]["acceptance_criteria"],
            json!(["review source", "suite passes"])
        );
        assert_eq!(
            payload["args"]["contract"]["slo_profile"],
            json!({"latency_ms":100,
            "verified_execution":{"version":1,"units":{
                "review source":{"evidence_type":"source_review"},"suite passes":{"evidence_type":"test"}}}})
        );
        assert_eq!(payload["args"]["context"]["session_id"], "session-a");
        assert_eq!(
            payload["args"]["contract"]["constraints"],
            json!(["No network"])
        );
    }

    #[test]
    fn creation_preserves_explicit_execution_graphs_and_rejects_untyped_or_duplicate_criteria() {
        let mut explicit = json!({"args":{"contract":{"acceptance_criteria":["Exact criterion\nwith detail"],
            "slo_profile":{"verified_execution":{"version":1,"units":{
                "Exact criterion\nwith detail":{"evidence_type":"test","risk":90}}}}}}});
        let original = explicit.clone();
        prepare_verified_task_creation(&mut explicit).unwrap();
        assert_eq!(explicit, original);
        for criteria in [
            json!(["untyped criterion"]),
            json!(["test: same", "benchmark: same"]),
            json!([]),
        ] {
            let mut payload =
                json!({"args":{"contract":{"acceptance_criteria":criteria,"slo_profile":{}}}});
            let before = payload.clone();
            assert!(prepare_verified_task_creation(&mut payload).is_err());
            assert_eq!(payload, before);
        }
    }
}
