//! Native, read-only view of the canonical Hub verification projection.
use eframe::egui;
use serde_json::Value;

fn count(value: &Value, key: &str) -> Option<u64> {
    value.get(key)?.as_u64()
}

fn progress(value: &Value) -> Option<(u64, u64)> {
    let total = count(value, "total")?;
    let verified = count(value, "verified")?;
    if total == 0 || verified > total { return None; }
    Some((verified, total))
}

fn label(value: &Value, key: &str) -> String {
    value.get(key).and_then(Value::as_str).unwrap_or("unknown").to_owned()
}

fn verified_receipt_label(receipt: &Value) -> String {
    let mut line = format!(
        "{} — receipt {}",
        label(receipt, "criterion"),
        label(receipt, "receipt_id")
    );
    if let Some(kind) = receipt["evidence_type"].as_str() {
        line.push_str(&format!(" · {kind}"));
    }
    if let Some(parent) = receipt["parent"].as_str() {
        line.push_str(&format!(" · parent {parent}"));
    }
    line
}

fn receipt_detail_lines(receipt: &Value, completion: &Value) -> Vec<String> {
    let criterion = label(receipt, "criterion");
    let contains_criterion = |key: &str| {
        completion
            .get(key)
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .any(|value| value.as_str() == Some(criterion.as_str()))
    };
    let current_state = if contains_criterion("stale_criteria") {
        "stale"
    } else if receipt.get("passed").and_then(Value::as_bool) == Some(false) {
        "not verified"
    } else if contains_criterion("satisfied_criteria") {
        "verified"
    } else {
        "not verified"
    };
    let mut lines = vec![
        format!("Criterion: {criterion}"),
        format!("Current state: {current_state}"),
    ];
    if let Some(passed) = receipt.get("passed").and_then(Value::as_bool) {
        lines.push(format!(
            "Receipt result: {}",
            if passed { "passed" } else { "failed" }
        ));
    }
    for (key, title) in [
        ("receipt_id", "Receipt ID"),
        ("evidence_type", "Evidence type"),
        ("evidence_id", "Evidence ID"),
        ("command_id", "Command ID"),
        ("repository_revision", "Repository revision"),
        ("mutation_generation", "Mutation generation"),
        ("owner", "Owner"),
        ("observed_at", "Observed at"),
        ("expires_at", "Expires at"),
    ] {
        if let Some(value) = receipt.get(key).filter(|value| !value.is_null()) {
            let text = value
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| value.to_string());
            lines.push(format!("{title}: {text}"));
        }
    }
    if let Some(details) = receipt
        .get("details")
        .filter(|value| value.as_object().is_some_and(|v| !v.is_empty()))
    {
        let text = details.to_string();
        let mut chars = text.chars();
        let bounded: String = chars.by_ref().take(2048).collect();
        lines.push(format!(
            "Details: {}{}",
            bounded,
            if chars.next().is_some() { "…" } else { "" }
        ));
    }
    lines
}

fn dependency_edges(tasks: &Value) -> Vec<String> {
    let mut edges = Vec::new();
    for task in tasks.as_array().into_iter().flatten() {
        let from = format!("{}/{}", label(task, "plan_id"), label(task, "plan_task_id"));
        for dependency in task["depends_on"].as_array().into_iter().flatten() {
            if edges.len() == 256 { return edges; }
            edges.push(format!("{from} depends on {}/{}",
                label(dependency, "plan_id"), label(dependency, "task_id")));
        }
    }
    edges
}

pub fn render(ui: &mut egui::Ui, snapshot: &Value) {
    let completion = &snapshot["completion"];
    let execution = &completion["execution"];
    if snapshot["success"].as_bool() != Some(true) || !execution.is_object() {
        ui.label("Verification status unavailable.");
        return;
    }
    ui.heading("Verified execution");
    ui.label(format!("Profile: {}", label(execution, "profile")));
    let ready = completion["complete"].as_bool() == Some(true)
        && execution["ready_for_completion_attempt"].as_bool() == Some(true);
    ui.label(if ready { "Ready for completion attempt — not a completed task." }
        else { "Incomplete or blocked." });
    if execution["progress"]["status"].as_str() == Some("no_recent_verified_evidence") {
        ui.label("No recent verified evidence. Check for blocked or repetitive work.");
    }
    if execution["progress"]["status"].as_str() == Some("repeated_checkpoint_pattern") {
        ui.label("Repeated checkpoint pattern without a new receipt; diagnose the loop or hand off.");
    }
    if execution["progress"]["status"].as_str() == Some("repeated_failed_verification") {
        ui.label("Repeated failed verification. Diagnose the failure before retrying.");
    }
    let coverage = &execution["coverage"];
    if let Some((verified, total)) = progress(coverage) {
        ui.label(format!("{verified}/{total} verified obligations"));
        ui.add(egui::ProgressBar::new(verified as f32 / total as f32).show_percentage());
    } else { ui.label("Coverage unavailable."); }
    for key in ["unverified", "stale", "dependency_blocked"] {
        if let Some(n) = count(coverage, key) { ui.label(format!("{key}: {n}")); }
    }
    ui.label(format!("Checkpoint blockers: {}", count(execution, "checkpoint_blocker_count")
        .map(|n| n.to_string()).unwrap_or_else(|| "unknown".into())));
    if let Some(scope) = execution.get("scope_check") {
        ui.label(format!("Scope: {}", label(scope, "status")));
    }
    let inventory = &execution["inventory"];
    if let Some(excluded) = count(inventory, "excluded_count") {
        if excluded > 0 {
            ui.label(format!("Explicit scope exclusions: {excluded} (not covered)"));
            if let Some(entries) = inventory["exclusions_preview"].as_array() {
                for entry in entries.iter().take(12) {
                    ui.small(format!("{} — {}", label(entry, "path"), label(entry, "reason")));
                }
            }
            if excluded > 12 { ui.small("Additional exclusions: inspect the task contract."); }
        }
    }
    if let Some(dimensions) = execution["dimensions"].as_object() {
        ui.heading("Coverage by dimension");
        for (name, counts) in dimensions.iter().take(512) {
            if let Some((verified, total)) = progress(counts) {
                ui.label(format!("{name}: {verified}/{total}"));
            } else { ui.label(format!("{name}: unavailable")); }
        }
    }
    if execution["next_obligation"].is_object() {
        ui.heading("Next obligation");
        let next = &execution["next_obligation"];
        ui.label(label(next, "criterion"));
        if let Some(parent) = next["parent"].as_str() {
            ui.small(format!("Parent obligation: {parent}"));
        }
        if let Some(kind) = next["evidence_type"].as_str() { ui.small(format!("Required evidence: {kind}")); }
        if let Some(superseded) = next["superseded_by"].as_array() {
            for prerequisite in superseded.iter().filter_map(Value::as_str).take(12) {
                ui.small(format!("Reverify after prerequisite: {prerequisite}"));
            }
        }
    }
    if let Some(remaining) = execution["remaining_preview"].as_array() {
        ui.heading("Remaining obligations (bounded preview)");
        for row in remaining.iter().take(12) {
            ui.label(format!("{} — {}", label(row, "status"), label(row, "criterion")));
            if let Some(parent) = row["parent"].as_str() {
                ui.small(format!("Parent obligation: {parent}"));
            }
            if let Some(superseded) = row["superseded_by"].as_array() {
                for prerequisite in superseded.iter().filter_map(Value::as_str).take(12) {
                    ui.small(format!("Superseded by: {prerequisite}"));
                }
            }
            if let Some(waiting) = row["waiting_on"].as_array() {
                for dependency in waiting.iter().filter_map(Value::as_str).take(12) {
                    ui.small(format!("Depends on: {dependency}"));
                }
            }
        }
        if execution["preview_truncated"].as_bool() == Some(true) {
            ui.label("Additional obligations exist. Inspect the full task contract.");
        }
    }
    if let Some(receipts) = execution["verified_receipts_preview"].as_array() {
        ui.heading("Verified receipt IDs (preview)");
        if let Some(count) = count(execution, "verified_receipt_count") {
            ui.small(format!("{count} verified receipts"));
        } else {
            ui.small("Verified receipt count unavailable.");
        }
        for receipt in receipts.iter().take(12) {
            ui.label(verified_receipt_label(receipt));
        }
        if execution["verified_receipts_truncated"].as_bool() == Some(true) {
            ui.small("Additional verified receipts are omitted from this bounded preview.");
        }
    }
    if let Some(receipts) = completion["receipts"].as_array().filter(|rows| !rows.is_empty()) {
        ui.collapsing(format!("Current receipt details ({})", receipts.len()), |ui| {
            for receipt in receipts.iter().take(12) {
                ui.group(|ui| {
                    for line in receipt_detail_lines(receipt, completion) {
                        ui.small(line);
                    }
                });
            }
            if receipts.len() > 12 {
                ui.small(format!("{} additional receipt records omitted from this view.", receipts.len() - 12));
            }
        });
    }
    let knowledge = &execution["knowledge_check"];
    if knowledge.is_object() {
        ui.heading("Repository knowledge consistency");
        ui.label(format!("Status: {} · blocking findings: {}", label(knowledge, "status"),
            count(knowledge, "blocking_count").unwrap_or(0)));
        if let Some(findings) = knowledge["findings_preview"].as_array() {
            for finding in findings.iter().take(12) {
                ui.small(format!("{} — {}", label(finding, "id"), label(finding, "type")));
            }
        }
    }
    let problems = &execution["problems"];
    ui.heading("Problem reports");
    ui.label(format!("Open: {} · blocking: {} · resolved: {}",
        count(problems, "open").map_or("unknown".into(), |n| n.to_string()),
        count(problems, "blocking_open").map_or("unknown".into(), |n| n.to_string()),
        count(problems, "resolved").map_or("unknown".into(), |n| n.to_string())));
    if problems["dispositions_preview"].is_array() {
        ui.small(format!("Deferred open: {} · verified rejections: {} · rejection awaiting evidence: {}",
            count(problems, "deferred_open").unwrap_or(0),
            count(problems, "rejected_verified").unwrap_or(0),
            count(problems, "rejection_pending_evidence").unwrap_or(0)));
        if let Some(decisions) = problems["dispositions_preview"].as_array() {
            for decision in decisions.iter().take(12) {
                ui.small(format!("{}: {} by {} — {}", label(decision, "id"), label(decision, "action"),
                    label(decision, "actor"), label(decision, "reason")));
            }
        }
    }
    if let Some(reports) = problems["open_preview"].as_array() {
        for report in reports.iter().take(12) {
            ui.label(format!("{}: {}", label(report, "id"), label(report, "title")));
            if report["blocking"].as_bool() == Some(true) { ui.small("Blocking"); }
            if let Some(criterion) = report["resolution_criterion"].as_str() {
                ui.small(format!("Confirmation: {criterion} — {}", label(report, "resolution_status")));
            }
        }
    }
    if problems["preview_truncated"].as_bool() == Some(true) { ui.label("Additional reports exist."); }
}

pub fn render_plan(ui: &mut egui::Ui, snapshot: &Value) {
    let plan = &snapshot["execution"];
    if !plan.is_object() {
        ui.label("Plan verification unavailable.");
        return;
    }
    ui.heading("Plan execution");
    ui.label(if plan["complete"].as_bool() == Some(true) {
        "All scanned plan tasks and partitions verified (snapshot)."
    } else { "Plan incomplete or verification unavailable." });
    ui.label(format!("Status: {}", label(plan, "status")));
    ui.small(format!("Repository revision: {} · plan revision: {}",
        label(plan, "repository_revision"), label(plan, "plan_revision")));
    ui.small(format!("Execution snapshot: {}", label(plan, "execution_snapshot_id")));
    if let (Some(scanned), Some(total)) = (count(plan, "scanned_tasks"), count(plan, "total_tasks")) {
        ui.label(format!("Scanned {scanned}/{total} tasks"));
    }
    if plan["truncated"].as_bool() == Some(true) {
        ui.label("Scan limit reached. Unscanned tasks cannot be counted as complete.");
    }
    let aggregate = &plan["obligation_coverage"];
    if let Some((verified, total)) = progress(&aggregate["counts"]) {
        ui.label(format!("Observed plan obligations: {verified}/{total} verified"));
        if aggregate["partial"].as_bool() == Some(true) {
            ui.small("Partial coverage: not all task obligations are available in this snapshot.");
        }
        if let Some(dimensions) = aggregate["dimensions"].as_object() {
            for (name, counts) in dimensions.iter().take(64) {
                if let Some((verified, total)) = progress(counts) {
                    ui.small(format!("{name}: {verified}/{total}"));
                }
            }
        }
    }
    let referenced = &plan["referenced_dependencies"];
    if let (Some(verified), Some(scanned)) = (count(referenced, "verified_tasks"), count(referenced, "scanned_tasks")) {
        ui.label(format!("Referenced plan tasks: {verified}/{scanned} verified"));
        if referenced["truncated"].as_bool() == Some(true) {
            ui.small("Referenced dependency scan incomplete; next task is not authorized by this preview.");
        }
        if let Some(rows) = referenced["unresolved_preview"].as_array() {
            for row in rows.iter().take(12) {
                ui.small(format!("Unresolved: {}/{}", label(row, "plan_id"), label(row, "task_id")));
            }
        }
    }
    let actionable = &plan["actionability"];
    if let Some(next) = actionable["next_plan_task"].as_object() {
        if let Some(task_id) = next.get("plan_task_id").and_then(Value::as_str) {
            ui.label(format!("Next actionable plan task: {task_id}"));
        }
    }
    if let Some(waiting) = count(actionable, "waiting_count") {
        ui.small(format!("{waiting} tasks waiting for dependencies or reconciliation"));
        if let Some(rows) = actionable["waiting_preview"].as_array() {
            for row in rows.iter().take(12) {
                ui.small(format!("{} — {}", label(row, "plan_task_id"), label(row, "reason")));
            }
        }
    }
    if let Some(tasks) = plan["tasks"].as_array() {
        ui.heading("Plan task graph");
        for task in tasks.iter().take(64) {
            ui.separator();
            ui.label(format!("{} — {} · {}", label(task, "title"), label(task, "plan_task_id"), label(task, "status")));
            ui.small(format!("Plan: {} · work status: {}", label(task, "plan_id"), label(task, "work_status")));
            if let Some(description) = task["description"].as_str().filter(|value| !value.is_empty()) {
                ui.small(description);
            }
            if let Some((verified, total)) = progress(&task["coverage"]) {
                ui.label(format!("{verified}/{total} obligations verified"));
            }
            if task["next_obligation"].is_object() {
                ui.small(format!("Next: {}", label(&task["next_obligation"], "criterion")));
            }
        }
        let edges = dependency_edges(&plan["tasks"]);
        if !edges.is_empty() {
            ui.heading("Dependency graph");
            for edge in &edges { ui.small(edge); }
            if tasks.iter().flat_map(|task| task["depends_on"].as_array().into_iter().flatten()).count() > edges.len() {
                ui.small("Dependency edge display capped at 256; use task pages for remaining edges.");
            }
        }
    }
    if let Some(partitions) = plan["partition_groups"].as_array() {
        ui.heading("Partition manifests");
        for group in partitions.iter().take(64) {
            ui.label(format!("{} — {}/{} partitions, missing {}, duplicate {}",
                label(group, "manifest_sha256"),
                count(group, "present_partitions").unwrap_or(0),
                count(group, "expected_partitions").unwrap_or(0),
                count(group, "missing_count").unwrap_or(0),
                count(group, "duplicate_count").unwrap_or(0)));
            if let Some(verified) = count(group, "verified_partitions") {
                ui.small(format!("Verified partitions: {verified}/{}", count(group, "expected_partitions").unwrap_or(0)));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn coverage_requires_valid_denominator() {
        assert_eq!(progress(&json!({"total": 4, "verified": 3})), Some((3,4)));
        for value in [json!({}), json!({"total": 0, "verified": 0}), json!({"total": 2, "verified": 3})] {
            assert_eq!(progress(&value), None);
        }
    }
    #[test]
    fn plan_dependency_edges_keep_both_plan_and_task_identity() {
        let tasks = json!([{"plan_id":"plan_main","plan_task_id":"build",
            "depends_on":[{"plan_id":"plan_shared","task_id":"api"}]}]);
        assert_eq!(dependency_edges(&tasks), ["plan_main/build depends on plan_shared/api"]);
    }

    #[test]
    fn verified_receipt_label_keeps_obligation_evidence_and_hierarchy() {
        let row = json!({"criterion":"review source", "receipt_id":"receipt-1",
            "evidence_type":"source_review", "parent":"audit"});
        assert_eq!(
            verified_receipt_label(&row),
            "review source — receipt receipt-1 · source_review · parent audit"
        );
    }

    #[test]
    fn receipt_detail_exposes_current_validity_and_provenance() {
        let receipt = json!({"criterion":"critical tests", "receipt_id":"r1", "passed":true,
            "evidence_type":"test", "evidence_id":"e1", "command_id":"c1",
            "repository_revision":"abc123", "mutation_generation":4, "owner":"reviewer",
            "observed_at":10, "expires_at":20, "details":{"suite":"critical"}});
        let completion = json!({"satisfied_criteria":["critical tests"], "stale_criteria":[]});
        assert_eq!(
            receipt_detail_lines(&receipt, &completion),
            [
                "Criterion: critical tests",
                "Current state: verified",
                "Receipt result: passed",
                "Receipt ID: r1",
                "Evidence type: test",
                "Evidence ID: e1",
                "Command ID: c1",
                "Repository revision: abc123",
                "Mutation generation: 4",
                "Owner: reviewer",
                "Observed at: 10",
                "Expires at: 20",
                "Details: {\"suite\":\"critical\"}",
            ]
        );
    }

    #[test]
    fn failed_receipt_is_never_labeled_verified() {
        let receipt = json!({"criterion":"critical tests", "passed":false});
        let completion = json!({"satisfied_criteria":["critical tests"], "stale_criteria":[]});
        assert!(receipt_detail_lines(&receipt, &completion)
            .contains(&"Current state: not verified".to_owned()));
    }
}
