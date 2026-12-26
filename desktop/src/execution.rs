//! Native, read-only view of the canonical Hub verification projection.
use crate::settings::Locale;
use eframe::egui;
use serde_json::Value;
#[path = "i18n/execution.rs"]
mod translations;

fn translated_line(locale: Locale, mut line: String) -> String {
    if locale == Locale::English {
        return line;
    }
    if let Some((from, dependency)) = line.split_once(" depends on ") {
        return format!(
            "{from} {} {dependency}",
            translations::text(locale, "depends on")
        );
    }
    for english in [
        " coverage complete: ",
        "; dependency graph complete: ",
        "; truncated: ",
        " · checked=",
        " · verified=",
        " · stale=",
        " · unknown=",
        "; dependency relation remains unverified",
        " · criterion: ",
        " · evidence: ",
        " · paths: ",
        " edges at its queue limit.",
    ] {
        line = line.replace(english, translations::text(locale, english));
    }
    let labels = [
        (
            "Declared verification cost estimate: ",
            "Odhad deklarovaných nákladů na ověření: ",
        ),
        ("Declared risk score: ", "Deklarované skóre rizika: "),
        ("Target: ", "Cíl: "),
        ("Target resource: ", "Cílový zdroj: "),
        (
            "Required independent critic review: blocked · ",
            "Povinná nezávislá kontrola kritika: blokováno · ",
        ),
        ("Status: ", "Stav: "),
        (
            "Completion gate: blocked · ",
            "Brána dokončení: blokováno · ",
        ),
        ("Reviewer identity: ", "Totožnost kontrolující osoby: "),
        ("Repository revision: ", "Revize repozitáře: "),
        ("Reason: ", "Důvod: "),
        ("Finding: ", "Nález: "),
        ("Criterion: ", "Kritérium: "),
        ("Current state: ", "Aktuální stav: "),
        ("Receipt result: ", "Výsledek dokladu: "),
        ("Receipt ID: ", "ID dokladu: "),
        ("Evidence type: ", "Typ důkazu: "),
        ("Evidence ID: ", "ID důkazu: "),
        ("Command ID: ", "ID příkazu: "),
        ("Mutation generation: ", "Generace změn: "),
        ("Owner: ", "Vlastník: "),
        ("Observed at: ", "Zaznamenáno: "),
        ("Expires at: ", "Platnost do: "),
        ("Details: ", "Podrobnosti: "),
        ("Added resources: ", "Přidané zdroje: "),
        ("Removed resources: ", "Odebrané zdroje: "),
        ("Added: ", "Přidáno: "),
        ("Removed: ", "Odebráno: "),
        (
            "Additional Added paths omitted: ",
            "Další přidané cesty vynechány: ",
        ),
        (
            "Additional Removed paths omitted: ",
            "Další odebrané cesty vynechány: ",
        ),
        ("Additional exclusions: ", "Další výjimky: "),
        (
            "Additional Added paths omitted: ",
            "Další přidané cesty vynechány: ",
        ),
        (
            "Additional Removed paths omitted: ",
            "Další odebrané cesty vynechány: ",
        ),
        (
            "Additional receipt records omitted from this view.",
            "Další záznamy dokladů jsou v tomto zobrazení vynechány.",
        ),
        (
            "Reverify after prerequisite: ",
            "Znovu ověřit po splnění předpokladu: ",
        ),
        ("Dependency preview omitted ", "Náhled závislostí vynechal "),
        ("{from} depends on ", "{from} závisí na "),
        (
            "Additional critic findings omitted: ",
            "Další nálezy kritika vynechány: ",
        ),
        (
            "Indexed impact candidates (unverified; full repository remains required): ",
            "Kandidáti dopadu z indexu (neověřeno; stále je nutné prověřit celý repozitář): ",
        ),
        ("Analysis: ", "Analýza: "),
        (
            "Source hash freshness only: ",
            "Pouze aktuálnost otisku zdroje: ",
        ),
        (
            "Additional impact candidates omitted from preview.",
            "Další kandidáti dopadu jsou v náhledu vynecháni.",
        ),
        ("Other progress status: ", "Jiný stav postupu: "),
        (
            "Running operations: ",
            "Probíhající operace: ",
        ),
        (
            "Repeated attempts to finish: ",
            "Opakované pokusy o dokončení: ",
        ),
        (
            "Additional exclusions: inspect the task contract.",
            "Další výjimky: zkontrolujte kontrakt úkolu.",
        ),
        ("Parent obligation: ", "Nadřazená povinnost: "),
        ("Required evidence: ", "Požadovaný důkaz: "),
        (
            "Reverify after prerequisite: ",
            "Znovu ověřit po předpokladu: ",
        ),
        ("Dimension: ", "Dimenze: "),
        ("Parent: ", "Nadřazená položka: "),
        ("Verified receipt: ", "Ověřený doklad: "),
        (
            "Verified receipt IDs (preview)",
            "ID ověřených dokladů (náhled)",
        ),
        (
            "Additional verified receipts are omitted from this bounded preview.",
            "Další ověřené doklady jsou v tomto omezeném náhledu vynechány.",
        ),
        (
            "Verified receipt count unavailable.",
            "Počet ověřených dokladů není k dispozici.",
        ),
        (
            "Receipt history unavailable.",
            "Historie dokladů není k dispozici.",
        ),
        ("Independent critic", "Nezávislý kritik"),
        ("Problem reports", "Hlášení problémů"),
        ("Blocking", "Blokující"),
        ("Additional reports exist.", "Existují další hlášení."),
        (
            "Plan verification unavailable.",
            "Ověření plánu není k dispozici.",
        ),
        ("Plan execution", "Provádění plánu"),
        ("Plan task graph", "Graf úkolů plánu"),
        ("Dependency graph", "Graf závislostí"),
        ("Partition manifests", "Manifesty oddílů"),
    ];
    for (english, _) in labels {
        if let Some(rest) = line.strip_prefix(english) {
            let rest = if rest == "unknown" { translations::text(locale, "unknown") } else { rest };
            return format!("{}{rest}", translations::text(locale, english));
        }
    }
    match line.as_str() {
        "No independent critic result recorded." => translations::text(locale, "No independent critic result recorded.").into(),
        "No new verified results" => translations::text(locale, "No new verified results").into(),
        "Alternating steps without new evidence" => translations::text(locale, "Alternating steps without new evidence").into(),
        "Task blocked" => translations::text(locale, "Task blocked").into(),
        "Repository contents changed" => translations::text(locale, "Repository contents changed").into(),
        "Repository scope incomplete" => translations::text(locale, "Repository scope incomplete").into(),
        "Knowledge needs review" => translations::text(locale, "Knowledge needs review").into(),
        "Step blocked" => translations::text(locale, "Step blocked").into(),
        "Steps changed without new evidence" => translations::text(locale, "Steps changed without new evidence").into(),
        "Completion history unavailable" => translations::text(locale, "Completion history unavailable").into(),
        "Verification repeatedly failed" => translations::text(locale, "Verification repeatedly failed").into(),
        "Repeated work without new evidence" => translations::text(locale, "Repeated work without new evidence").into(),
        _ => line,
    }
}

fn localized(locale: Locale, english: &'static str, values: &[String]) -> String {
    let mut result = translations::text(locale, english).to_owned();
    for value in values {
        if let Some(start) = result.find('{') {
            if let Some(end) = result[start..].find('}') {
                result.replace_range(start..=start + end, value);
            }
        }
    }
    result
}

fn count(value: &Value, key: &str) -> Option<u64> {
    value.get(key)?.as_u64()
}

fn reported_count(locale: Locale, value: &Value, key: &str) -> String {
    count(value, key).map_or_else(
        || translations::text(locale, "unknown").into(),
        |number| number.to_string(),
    )
}

fn progress(value: &Value) -> Option<(u64, u64)> {
    let total = count(value, "total")?;
    let verified = count(value, "verified")?;
    if total == 0 || verified > total {
        return None;
    }
    Some((verified, total))
}

fn label(value: &Value, key: &str) -> String {
    value
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or("unknown")
        .to_owned()
}

fn verification_cost_label(obligation: &Value) -> Option<String> {
    let cost = obligation.get("verification_cost")?.as_u64()?;
    (1..=100)
        .contains(&cost)
        .then(|| format!("Declared verification cost estimate: {cost}/100"))
}

fn obligation_risk_label(obligation: &Value) -> Option<String> {
    let risk = obligation.get("risk")?.as_u64()?;
    (1..=100)
        .contains(&risk)
        .then(|| format!("Declared risk score: {risk}/100"))
}

fn next_obligation_target_label(obligation: &Value) -> Option<String> {
    let resource = obligation.get("resource")?.as_str()?.trim();
    if resource.is_empty() {
        return None;
    }
    let check = obligation
        .get("check")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty());
    Some(match check {
        Some(check) => format!("Target: {resource} · {check}"),
        None => format!("Target resource: {resource}"),
    })
}

fn critic_review_lines(execution: &Value) -> Vec<String> {
    let required = execution
        .get("critic_review_required")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let Some(review) = execution
        .get("critic_review")
        .filter(|value| value.is_object())
    else {
        return vec![if required {
            format!(
                "Required independent critic review: blocked · {}",
                label(execution, "critic_review_blocker")
            )
        } else {
            "No independent critic result recorded.".into()
        }];
    };
    let verified = review["identity_verified"]
        .as_bool()
        .map_or("unknown", |verified| if verified { "yes" } else { "no" });
    let mut lines = vec![format!(
        "Status: {} · identity verified: {verified}",
        label(review, "status")
    )];
    if required
        && execution
            .get("ready_for_completion_attempt")
            .and_then(Value::as_bool)
            == Some(false)
    {
        lines.push(format!(
            "Completion gate: blocked · {}",
            label(execution, "critic_review_blocker")
        ));
    }
    if let Some(identity) = review.get("reviewer_identity").and_then(Value::as_str) {
        lines.push(format!("Reviewer identity: {identity}"));
    }
    if let Some(revision) = review.get("repository_revision").and_then(Value::as_str) {
        lines.push(format!("Repository revision: {revision}"));
    }
    if let Some(reason) = review.get("reason").and_then(Value::as_str) {
        lines.push(format!("Reason: {reason}"));
    }
    if let Some(findings) = review.get("findings").and_then(Value::as_array) {
        for finding in findings.iter().take(12) {
            let evidence = finding
                .get("evidence_ids")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .collect::<Vec<_>>()
                .join(", ");
            let paths = finding
                .get("paths")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .collect::<Vec<_>>()
                .join(", ");
            let criterion = finding
                .get("criterion")
                .and_then(Value::as_str)
                .filter(|value| !value.is_empty())
                .unwrap_or("unmapped");
            lines.push(format!(
                "Finding: {} · criterion: {} · evidence: {} · paths: {}",
                label(finding, "claim"),
                criterion,
                if evidence.is_empty() {
                    "none"
                } else {
                    &evidence
                },
                if paths.is_empty() { "none" } else { &paths }
            ));
        }
        if findings.len() > 12 {
            lines.push(format!(
                "Additional critic findings omitted: {}",
                findings.len() - 12
            ));
        }
    }
    lines
}

fn semantic_impact_lines(inventory: &Value) -> Vec<String> {
    let impact = &inventory["semantic_impact"];
    if impact.is_null() {
        return Vec::new();
    }
    let analysis = &impact["analysis"];
    let mut lines = vec![format!(
        "Indexed impact candidates (unverified; full repository remains required): {}",
        count(impact, "candidate_count")
            .map(|n| n.to_string())
            .unwrap_or_else(|| "unknown".into())
    )];
    lines.push(format!(
        "Analysis: {}; coverage complete: {}; dependency graph complete: {}; truncated: {}",
        label(analysis, "status"),
        analysis["coverage_complete"]
            .as_bool()
            .map(|v| v.to_string())
            .unwrap_or_else(|| "unknown".into()),
        analysis["dependency_graph_complete"]
            .as_bool()
            .map(|v| v.to_string())
            .unwrap_or_else(|| "unknown".into()),
        analysis["truncated"]
            .as_bool()
            .map(|v| v.to_string())
            .unwrap_or_else(|| "unknown".into())
    ));
    let freshness = &analysis["freshness"];
    if !freshness.is_null() {
        lines.push(format!(
            "Source hash freshness only: {} · checked={} · verified={} · stale={} · unknown={}; dependency relation remains unverified",
            label(freshness, "status"),
            count(freshness, "checked_paths").map(|n| n.to_string()).unwrap_or_else(|| "unknown".into()),
            count(freshness, "verified_count").map(|n| n.to_string()).unwrap_or_else(|| "unknown".into()),
            count(freshness, "stale_count").map(|n| n.to_string()).unwrap_or_else(|| "unknown".into()),
            count(freshness, "unknown_count").map(|n| n.to_string()).unwrap_or_else(|| "unknown".into()),
        ));
    }
    if let Some(links) = impact["candidate_links_preview"].as_array() {
        lines.extend(links.iter().take(12).map(|link| {
            format!(
                "{} — {} · count={} · {}",
                label(link, "path"),
                label(link, "relation"),
                count(link, "count")
                    .map(|n| n.to_string())
                    .unwrap_or_else(|| "unknown".into()),
                link["symbols"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str)
                    .collect::<Vec<_>>()
                    .join(", ")
            )
        }));
    }
    if impact["preview_truncated"].as_bool() == Some(true) {
        lines.push("Additional impact candidates omitted from preview.".into());
    }
    lines
}

// Preserve the exact server messages as match keys. Return short display copy;
// unfamiliar recommendations stay visible so newly added server recovery steps
// never disappear from the UI.
fn progress_recommendation_key(action: &str) -> Option<&'static str> {
    match action {
        "Resolve the blocking problem or record an authorized signed disposition before proceeding." => Some("Resolve the blocker or record an authorized signed decision."),
        "Resolve the checkpoint blocker or wait for its approval before proceeding." => Some("Resolve the blocker or wait for approval."),
        "Reconcile the changed repository inventory, then verify affected obligations before proceeding." => Some("Review changes to the repository inventory, then reverify affected criteria."),
        "Restore a complete approved inventory or revise the task scope through authorized steering." => Some("Restore the approved inventory or make an authorized scope change."),
        "Review the reported knowledge gap or contradiction and resolve it with current evidence." => Some("Resolve the knowledge gap or contradiction with current evidence."),
        "Change the verification approach or record the blocker; do not repeat the same check." => Some("Try a different check or record the blocker."),
        "Stop retrying completion against the same evidence snapshot; resolve the blockers or obtain new evidence first." => Some("Resolve blockers or obtain new evidence before trying again."),
        "Completion-attempt history is incomplete; inspect the task event stream before retrying completion." => Some("Check task events before trying to finish again."),
        "Wait for the task-bound operation to finish, or inspect its job state before changing strategy." => Some("Wait for the running operation or view its status."),
        "Stop alternating steps; choose the current unresolved obligation and produce new evidence or a concrete blocker." => Some("Focus on one unresolved criterion: add evidence or record a blocker."),
        "Choose the current unresolved obligation and record new evidence or a concrete blocker." => Some("Add new evidence for the next criterion or record a blocker."),
        "Confirm no long-running operation or approval wait is active; otherwise choose one unresolved obligation and obtain a verified receipt before changing checkpoints." => Some("Check for running work or pending approvals; otherwise verify one unmet criterion."),
        "Check for an active long-running operation or approval wait before changing strategy." => Some("Check for running work or pending approvals."),
        _ => None,
    }
}

fn progress_status_label(progress: &Value) -> Option<String> {
    let status = progress.get("status")?.as_str()?;
    let label = match status {
        "recent_or_not_active" => return None,
        "open_blocking_problem" => "Task blocked",
        "scope_drift" => "Repository contents changed",
        "scope_incomplete" => "Repository scope incomplete",
        "knowledge_incomplete" => "Knowledge needs review",
        "checkpoint_blocked" => "Step blocked",
        "checkpoint_cycle" => "Alternating steps without new evidence",
        "checkpoint_churn_without_evidence" => "Steps changed without new evidence",
        "completion_attempt_history_unavailable" => "Completion history unavailable",
        "repeated_failed_verification" => "Verification repeatedly failed",
        "repeated_checkpoint_pattern" => {
            "Repeated work without new evidence"
        }
        "no_recent_verified_evidence" => "No new verified results",
        "active_operation" => {
            return Some(format!(
                "Running operations: {}",
                count(progress, "active_operation_count")
                    .map(|n| n.to_string())
                    .unwrap_or_else(|| "unknown".into()),
            ))
        }
        "repeated_completion_attempts" => {
            return Some(format!(
                "Repeated attempts to finish: {}",
                count(progress, "repeated_completion_attempts")
                    .map(|n| n.to_string())
                    .unwrap_or_else(|| "unknown".into()),
            ))
        }
        _ => return Some(format!("Other progress status: {status}")),
    };
    Some(label.to_owned())
}

fn next_obligation_is_blocked(execution: &Value) -> bool {
    let problems = &execution["problems"];
    let preview = problems["open_preview"].as_array();
    let has_blocking_problem = problems["blocking_open"]
        .as_u64()
        .is_some_and(|count| count > 0)
        || execution["progress"]["status"].as_str() == Some("open_blocking_problem")
        || preview.is_some_and(|rows| {
            rows.iter()
                .any(|row| row["blocking"].as_bool() == Some(true))
        });
    if !has_blocking_problem {
        return false;
    }
    let Some(criterion) = execution["next_obligation"]["criterion"].as_str() else {
        return true;
    };
    let Some(reports) = preview else {
        return true;
    };
    !reports.iter().any(|report| {
        report["blocking"].as_bool() == Some(true)
            && (report["criterion"].as_str() == Some(criterion)
                || report["resolution_criterion"].as_str() == Some(criterion))
    })
}

fn migration_recovery_lines(execution: &Value) -> Vec<String> {
    let recovery = &execution["migration_recovery"];
    if recovery["required"].as_bool() != Some(true) {
        return Vec::new();
    }
    vec![label(recovery, "reason"), label(recovery, "action")]
}

fn scope_change_lines(scope: &Value) -> Vec<String> {
    let mut lines = Vec::new();
    for (count_key, preview_key, label) in [
        ("added_count", "added_preview", "Added"),
        ("removed_count", "removed_preview", "Removed"),
    ] {
        let Some(count) = scope.get(count_key).and_then(Value::as_u64) else {
            continue;
        };
        if count == 0 {
            continue;
        }
        lines.push(format!("{label} resources: {count}"));
        let paths = scope.get(preview_key).and_then(Value::as_array);
        let mut shown = 0;
        for path in paths
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .take(12)
        {
            lines.push(format!("{label}: {path}"));
            shown += 1;
        }
        if count > shown {
            lines.push(format!(
                "Additional {label} paths omitted: {}",
                count - shown
            ));
        }
    }
    lines
}

#[derive(Default)]
pub struct ExecutionPageRequest {
    pub obligation_offset: Option<i64>,
    pub receipt_history_offset: Option<i64>,
    pub critic_review_requested: bool,
}

fn receipt_history_status(receipt: &Value, completion: &Value) -> &'static str {
    let criterion = label(receipt, "criterion");
    let receipt_id = label(receipt, "receipt_id");
    let current = completion["receipts"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|item| label(item, "criterion") == criterion);
    let Some(current) = current else {
        return "historical";
    };
    if label(current, "receipt_id") != receipt_id {
        return "superseded";
    }
    if completion["stale_criteria"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|value| value.as_str() == Some(criterion.as_str()))
    {
        return "stale";
    }
    if completion["satisfied_criteria"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|value| value.as_str() == Some(criterion.as_str()))
    {
        return "verified";
    }
    if receipt["passed"].as_bool() == Some(false) {
        "failed"
    } else {
        "not verified"
    }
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
            if edges.len() == 256 {
                return edges;
            }
            edges.push(format!(
                "{from} depends on {}/{}",
                label(dependency, "plan_id"),
                label(dependency, "task_id")
            ));
        }
    }
    edges
}

pub fn render(ui: &mut egui::Ui, snapshot: &Value, locale: Locale) -> Option<ExecutionPageRequest> {
    let completion = &snapshot["completion"];
    let execution = &completion["execution"];
    let mut requested_page = ExecutionPageRequest::default();
    if snapshot["success"].as_bool() != Some(true) || !execution.is_object() {
        ui.label(translations::text(
            locale,
            "Verification status unavailable.",
        ));
        return None;
    }
    if execution["profile"].as_str().is_some_and(|s| !s.trim().is_empty()) {
        ui.small(format!(
            "{}: {}",
            translations::text(locale, "Profile"),
            label(execution, "profile")
        ));
    }
    let ready = completion["complete"].as_bool() == Some(true)
        && execution["ready_for_completion_attempt"].as_bool() == Some(true);
    ui.label(if ready {
        translations::text(
            locale,
            "Ready for final check",
        )
    } else {
        translations::text(locale, "Not ready to finish")
    });
    if let Some(status) = progress_status_label(&execution["progress"]) {
        ui.label(format!(
            "{}: {}",
            translations::text(locale, "Progress"),
            translated_line(locale, status)
        ));
    }
    if let Some(action) = execution["progress"]["recommended_action"].as_str().filter(|value| !value.trim().is_empty()) {
        let copy = progress_recommendation_key(action)
            .map(|key| translations::text(locale, key)).unwrap_or(action);
        ui.label(format!("{}: {copy}", translations::text(locale, "Next step")));
    }
    let coverage = &execution["coverage"];
    if let Some((verified, total)) = progress(coverage) {
        ui.label(localized(
            locale,
            "{}/{} verified obligations",
            &[verified.to_string(), total.to_string()],
        ));
        crate::theme::meter(ui, verified as f32 / total as f32, None, 280.0, crate::theme::accent(ui));
    } else {
        ui.label(translations::text(locale, "Coverage unavailable."));
    }
    ui.horizontal_wrapped(|ui| {
        for (key, display) in [("unverified", "Not verified"), ("stale", "Outdated"), ("dependency_blocked", "Blocked by dependencies")] {
            if let Some(n) = count(coverage, key) {
                ui.label(format!("{}: {n}", translations::text(locale, display)));
            }
        }
    });
    ui.label(localized(
        locale,
        "Step blockers: {}",
        &[count(execution, "checkpoint_blocker_count")
            .map(|n| n.to_string())
            .unwrap_or_else(|| translations::text(locale, "unknown").into())],
    ));
    let migration_lines = migration_recovery_lines(execution);
    if !migration_lines.is_empty() {
        ui.heading(translations::text(locale, "Update migration recovery"));
        for line in migration_lines {
            ui.label(translated_line(locale, line));
        }
    }
    if let Some(scope) = execution.get("scope_check") {
        ui.label(format!(
            "{}: {}",
            translations::text(locale, "Scope"),
            label(scope, "status")
        ));
        for line in scope_change_lines(scope) {
            ui.small(translated_line(locale, line));
        }
    }
    let inventory = &execution["inventory"];
    if let Some(excluded) = count(inventory, "excluded_count") {
        if excluded > 0 {
            ui.label(localized(
                locale,
                "Explicit scope exclusions: {} (not covered)",
                &[excluded.to_string()],
            ));
            if let Some(entries) = inventory["exclusions_preview"].as_array() {
                for entry in entries.iter().take(12) {
                    ui.small(format!(
                        "{} — {}",
                        label(entry, "path"),
                        label(entry, "reason")
                    ));
                }
            }
            if excluded > 12 {
                ui.small(translations::text(
                    locale,
                    "Additional exclusions: inspect the task contract.",
                ));
            }
        }
    }
    for line in semantic_impact_lines(inventory) {
        ui.small(translated_line(locale, line));
    }
    if let Some(dimensions) = execution["dimensions"].as_object() {
        ui.heading(translations::text(locale, "Coverage by dimension"));
        for (name, counts) in dimensions.iter().take(512) {
            if let Some((verified, total)) = progress(counts) {
                ui.label(format!("{name}: {verified}/{total}"));
            } else {
                ui.label(format!(
                    "{name}: {}",
                    translations::text(locale, "unavailable")
                ));
            }
        }
    }
    let withheld_next_obligation = next_obligation_is_blocked(execution);
    if execution["next_obligation"].is_object() && !withheld_next_obligation {
        ui.heading(translations::text(locale, "Next obligation"));
        let next = &execution["next_obligation"];
        ui.label(label(next, "criterion"));
        if let Some(risk) = obligation_risk_label(next) {
            ui.small(translated_line(locale, risk));
        }
        if let Some(cost) = verification_cost_label(next) {
            ui.small(translated_line(locale, cost));
        }
        if let Some(target) = next_obligation_target_label(next) {
            ui.small(translated_line(locale, target));
        }
        if let Some(parent) = next["parent"].as_str() {
            ui.small(format!(
                "{}: {parent}",
                translations::text(locale, "Parent obligation")
            ));
        }
        if let Some(kind) = next["evidence_type"].as_str() {
            ui.small(format!(
                "{}: {kind}",
                translations::text(locale, "Required evidence")
            ));
        }
        if let Some(superseded) = next["superseded_by"].as_array() {
            for prerequisite in superseded.iter().filter_map(Value::as_str).take(12) {
                ui.small(format!(
                    "{}: {prerequisite}",
                    translations::text(locale, "Reverify after prerequisite")
                ));
            }
        }
    } else if withheld_next_obligation {
        ui.heading(translations::text(locale, "Next obligation"));
        ui.label(translations::text(
            locale,
            "Withheld while an unrelated blocking problem remains unresolved.",
        ));
    }
    if let Some(page) = execution["obligation_page"].as_object() {
        let offset = page.get("offset").and_then(Value::as_u64).unwrap_or(0);
        let limit = page.get("limit").and_then(Value::as_u64).unwrap_or(12);
        let total = page.get("total").and_then(Value::as_u64).unwrap_or(0);
        ui.heading(localized(
            locale,
            "Obligations ({}–{} of {})",
            &[
                if total == 0 { 0 } else { offset + 1 }.to_string(),
                (offset + limit).min(total).to_string(),
                total.to_string(),
            ],
        ));
        for row in execution["obligations_preview"]
            .as_array()
            .into_iter()
            .flatten()
        {
            ui.label(format!(
                "{} — {}",
                label(row, "status"),
                label(row, "criterion")
            ));
            if let Some(value) = row["dimension"].as_str() {
                ui.small(format!(
                    "{}: {value}",
                    translations::text(locale, "Dimension")
                ));
            }
            if let Some(value) = row["evidence_type"].as_str() {
                ui.small(format!(
                    "{}: {value}",
                    translations::text(locale, "Required evidence")
                ));
            }
            if let Some(value) = row["parent"].as_str() {
                ui.small(format!("{}: {value}", translations::text(locale, "Parent")));
            }
            for key in ["depends_on", "waiting_on", "superseded_by"] {
                if let Some(values) = row[key].as_array().filter(|values| !values.is_empty()) {
                    let names = values
                        .iter()
                        .filter_map(Value::as_str)
                        .collect::<Vec<_>>()
                        .join(", ");
                    ui.small(format!(
                        "{}: {names}",
                        translated_line(locale, key.to_owned())
                    ));
                }
            }
            if let Some(value) = row["verified_receipt_id"].as_str() {
                ui.small(format!(
                    "{}: {value}",
                    translations::text(locale, "Verified receipt")
                ));
            }
        }
        ui.horizontal(|ui| {
            if ui
                .add_enabled(
                    offset > 0,
                    egui::Button::new(translations::text(locale, "Previous 12")),
                )
                .clicked()
            {
                requested_page.obligation_offset =
                    obligation_page_target(page, false).map(|offset| offset as i64);
            }
            if ui
                .add_enabled(
                    page.get("has_more").and_then(Value::as_bool) == Some(true),
                    egui::Button::new(translations::text(locale, "Next 12")),
                )
                .clicked()
            {
                requested_page.obligation_offset =
                    obligation_page_target(page, true).map(|offset| offset as i64);
            }
        });
    }
    if let Some(receipts) = execution["verified_receipts_preview"].as_array() {
        ui.heading(translations::text(locale, "Verified receipt IDs (preview)"));
        if let Some(count) = count(execution, "verified_receipt_count") {
            ui.small(format!(
                "{count} {}",
                translations::text(locale, "verified receipts")
            ));
        } else {
            ui.small(translations::text(
                locale,
                "Verified receipt count unavailable.",
            ));
        }
        for receipt in receipts.iter().take(12) {
            ui.label(translated_line(locale, verified_receipt_label(receipt)));
        }
        if execution["verified_receipts_truncated"].as_bool() == Some(true) {
            ui.small(translations::text(
                locale,
                "Additional verified receipts are omitted from this bounded preview.",
            ));
        }
    }
    if let Some(receipts) = completion["receipts"]
        .as_array()
        .filter(|rows| !rows.is_empty())
    {
        ui.collapsing(
            format!(
                "{} ({})",
                translations::text(locale, "Current receipt details"),
                receipts.len()
            ),
            |ui| {
                for receipt in receipts.iter().take(12) {
                    ui.group(|ui| {
                        for line in receipt_detail_lines(receipt, completion) {
                            ui.small(translated_line(locale, line));
                        }
                    });
                }
                if receipts.len() > 12 {
                    ui.small(localized(
                        locale,
                        "{} additional receipt records omitted from this view.",
                        &[(receipts.len() - 12).to_string()],
                    ));
                }
            },
        );
    }
    let receipt_history = &snapshot["receipt_history"];
    if receipt_history["success"].as_bool() == Some(true) {
        if let Some(page) = receipt_history.as_object() {
            let offset = page.get("offset").and_then(Value::as_u64).unwrap_or(0);
            let total = page.get("total").and_then(Value::as_u64);
            let shown = receipt_history["receipts"].as_array().map(|rows| rows.len().min(12) as u64);
            let title = match (total, shown) {
                (Some(0), Some(0)) => translations::text(locale, "No receipts recorded").to_string(),
                (Some(n), Some(k)) if k > 0 && offset.saturating_add(k) <= n => localized(
                    locale,
                    "Receipt history ({}–{} of {})",
                    &[offset.saturating_add(1).to_string(), offset.saturating_add(k).to_string(), n.to_string()],
                ),
                _ => translations::text(locale, "Receipt count unavailable").to_string(),
            };
            ui.strong(title);
            for receipt in receipt_history["receipts"]
                .as_array()
                .into_iter()
                .flatten()
                .take(12)
            {
                ui.group(|ui| {
                    ui.label(format!(
                        "{} — {} — receipt {}",
                        translated_line(
                            locale,
                            receipt_history_status(receipt, completion).to_owned()
                        ),
                        label(receipt, "criterion"),
                        label(receipt, "receipt_id")
                    ));
                    for (key, title) in [
                        ("evidence_type", "Evidence type"),
                        ("evidence_id", "Evidence ID"),
                        ("command_id", "Command ID"),
                        ("repository_revision", "Repository revision"),
                        ("observed_at", "Observed at"),
                        ("expires_at", "Expires at"),
                    ] {
                        if let Some(value) = receipt.get(key).filter(|value| !value.is_null()) {
                            ui.small(format!("{}: {value}", translations::text(locale, title)));
                        }
                    }
                });
            }
            ui.horizontal_wrapped(|ui| {
                if offset == 0 && page.get("has_more").and_then(Value::as_bool) != Some(true) {
                    return;
                }
                if ui
                    .add_enabled(
                        offset > 0,
                        egui::Button::new(translations::text(locale, "Previous receipts")),
                    )
                    .clicked()
                {
                    requested_page.receipt_history_offset =
                        receipt_history_page_target(page, false).map(|offset| offset as i64);
                }
                if ui
                    .add_enabled(
                        page.get("has_more").and_then(Value::as_bool) == Some(true),
                        egui::Button::new(translations::text(locale, "Next receipts")),
                    )
                    .clicked()
                {
                    requested_page.receipt_history_offset =
                        receipt_history_page_target(page, true).map(|offset| offset as i64);
                }
            });
        }
    } else {
        ui.label(translations::text(locale, "Receipt history unavailable."));
    }
    let knowledge = &execution["knowledge_check"];
    if knowledge.is_object() {
        ui.heading(translations::text(
            locale,
            "Repository knowledge consistency",
        ));
        ui.label(localized(
            locale,
            "Status: {} · blocking findings: {}",
            &[
                label(knowledge, "status"),
                reported_count(locale, knowledge, "blocking_count"),
            ],
        ));
        if let Some(findings) = knowledge["findings_preview"].as_array() {
            for finding in findings.iter().take(12) {
                ui.small(format!(
                    "{} — {}",
                    label(finding, "id"),
                    label(finding, "type")
                ));
            }
        }
    }
    ui.add_space(8.0);
    let review_required = execution["critic_review_required"].as_bool() == Some(true);
    ui.strong(translations::text(locale, if review_required {
        "Required independent review"
    } else {
        "Optional independent review"
    }));
    if !review_required {
        ui.small(translations::text(locale, "Not part of automatic task preparation or solving."));
    }
    for line in critic_review_lines(execution) {
        ui.label(translated_line(locale, line));
    }
    if ui
        .button(translations::text(locale, "Run independent critic review"))
        .clicked()
    {
        requested_page.critic_review_requested = true;
    }
    let problems = &execution["problems"];
    ui.add_space(8.0);
    ui.strong(translations::text(locale, "Problem reports"));
    ui.label(localized(
        locale,
        "Open: {} · blocking: {} · resolved: {}",
        &[
            count(problems, "open").map_or(translations::text(locale, "unknown").into(), |n| {
                n.to_string()
            }),
            count(problems, "blocking_open")
                .map_or(translations::text(locale, "unknown").into(), |n| {
                    n.to_string()
                }),
            count(problems, "resolved").map_or(translations::text(locale, "unknown").into(), |n| {
                n.to_string()
            }),
        ],
    ));
    if problems["dispositions_preview"].is_array() {
        ui.small(localized(
            locale,
            "Deferred open: {} · verified rejections: {} · rejection awaiting evidence: {}",
            &[
                reported_count(locale, problems, "deferred_open"),
                reported_count(locale, problems, "rejected_verified"),
                reported_count(locale, problems, "rejection_pending_evidence"),
            ],
        ));
        if let Some(decisions) = problems["dispositions_preview"].as_array() {
            for decision in decisions.iter().take(12) {
                ui.small(format!(
                    "{}: {} by {} — {}",
                    label(decision, "id"),
                    label(decision, "action"),
                    label(decision, "actor"),
                    label(decision, "reason")
                ));
            }
        }
    }
    if let Some(reports) = problems["open_preview"].as_array() {
        for report in reports.iter().take(12) {
            ui.label(format!(
                "{}: {}",
                label(report, "id"),
                label(report, "title")
            ));
            if report["blocking"].as_bool() == Some(true) {
                ui.small(translations::text(locale, "Blocking"));
            }
            if let Some(criterion) = report["resolution_criterion"].as_str() {
                ui.small(format!(
                    "{}: {} — {}",
                    translations::text(locale, "Confirmation"),
                    criterion,
                    translated_line(locale, label(report, "resolution_status")),
                ));
            }
        }
    }
    if problems["preview_truncated"].as_bool() == Some(true) {
        ui.label(translations::text(locale, "Additional reports exist."));
    }
    (requested_page.obligation_offset.is_some()
        || requested_page.receipt_history_offset.is_some()
        || requested_page.critic_review_requested)
        .then_some(requested_page)
}

fn obligation_page_target(page: &serde_json::Map<String, Value>, next: bool) -> Option<u64> {
    let offset = page.get("offset")?.as_u64()?;
    let limit = page.get("limit")?.as_u64()?;
    if next {
        page.get("has_more")?
            .as_bool()?
            .then(|| page.get("next_offset")?.as_u64())?
    } else if offset > 0 {
        Some(offset.saturating_sub(limit))
    } else {
        None
    }
}

fn receipt_history_page_target(page: &serde_json::Map<String, Value>, next: bool) -> Option<u64> {
    let offset = page.get("offset")?.as_u64()?;
    let limit = page.get("limit")?.as_u64()?;
    if next {
        page.get("has_more")?
            .as_bool()?
            .then(|| page.get("next_offset")?.as_u64())?
    } else if offset > 0 {
        Some(offset.saturating_sub(limit))
    } else {
        None
    }
}

#[cfg(test)]
mod obligation_page_tests {
    use super::*;

    #[test]
    fn critic_review_shows_unrecorded_unavailable_and_grounded_findings() {
        assert_eq!(
            critic_review_lines(&serde_json::json!({})),
            ["No independent critic result recorded."]
        );
        let unavailable = serde_json::json!({"critic_review": {
            "status":"unavailable", "identity_verified":false, "reason":"model route missing"
        }});
        assert!(
            critic_review_lines(&unavailable).contains(&"Reason: model route missing".to_owned())
        );
        let findings = serde_json::json!({"status":"complete", "identity_verified":true,
            "reviewer_identity":"critic-model:sha256:abc", "repository_revision":"rev-1",
            "findings":[{"claim":"API contract mismatch", "criterion":"review API",
                "evidence_ids":["ev-1"], "paths":["api.py"]}]});
        let lines = critic_review_lines(&serde_json::json!({"critic_review":findings}));
        assert!(lines.iter().any(|line| {
            line.contains("API contract mismatch")
                && line.contains("ev-1")
                && line.contains("review API")
                && line.contains("api.py")
        }));
        assert!(lines
            .iter()
            .any(|line| line.contains("identity verified: yes")));
    }

    #[test]
    fn required_critic_gate_is_visible_before_a_review_exists() {
        let lines = critic_review_lines(&serde_json::json!({
            "critic_review_required": true,
            "critic_review_blocker": "required independent critic review is missing",
        }));
        assert!(lines[0].contains("Required independent critic review: blocked"));
        assert!(lines[0].contains("required independent critic review is missing"));
    }

    #[test]
    fn page_navigation_is_bounded_by_server_metadata() {
        let page = serde_json::json!({
            "offset": 12, "limit": 12, "total": 30, "has_more": true, "next_offset": 24
        });
        assert_eq!(
            obligation_page_target(page.as_object().unwrap(), false),
            Some(0)
        );
        assert_eq!(
            obligation_page_target(page.as_object().unwrap(), true),
            Some(24)
        );

        let last = serde_json::json!({
            "offset": 24, "limit": 12, "total": 30, "has_more": false, "next_offset": null
        });
        assert_eq!(
            obligation_page_target(last.as_object().unwrap(), true),
            None
        );
    }

    #[test]
    fn receipt_history_navigation_is_bounded_by_server_metadata() {
        let page = serde_json::json!({
            "offset": 12, "limit": 12, "total": 30, "has_more": true, "next_offset": 24
        });
        assert_eq!(
            receipt_history_page_target(page.as_object().unwrap(), false),
            Some(0)
        );
        assert_eq!(
            receipt_history_page_target(page.as_object().unwrap(), true),
            Some(24)
        );
    }

    #[test]
    fn historical_receipts_show_current_invalidated_or_superseded_state() {
        let current = serde_json::json!({
            "receipts": [{"criterion":"tests", "receipt_id":"r2"}],
            "satisfied_criteria": ["tests"], "stale_criteria": []
        });
        assert_eq!(
            receipt_history_status(
                &serde_json::json!({
                    "criterion":"tests", "receipt_id":"r1", "passed":true
                }),
                &current
            ),
            "superseded"
        );
        assert_eq!(
            receipt_history_status(
                &serde_json::json!({
                    "criterion":"tests", "receipt_id":"r2", "passed":true
                }),
                &current
            ),
            "verified"
        );
        let stale = serde_json::json!({
            "receipts": [{"criterion":"tests", "receipt_id":"r2"}],
            "satisfied_criteria": [], "stale_criteria": ["tests"]
        });
        assert_eq!(
            receipt_history_status(
                &serde_json::json!({
                    "criterion":"tests", "receipt_id":"r2", "passed":true
                }),
                &stale
            ),
            "stale"
        );
    }
}

pub fn render_plan(ui: &mut egui::Ui, snapshot: &Value, locale: Locale) {
    let plan = &snapshot["execution"];
    if !plan.is_object() {
        ui.label(translations::text(locale, "Plan verification unavailable."));
        return;
    }
    ui.heading(translations::text(locale, "Plan execution"));
    ui.label(if plan["complete"].as_bool() == Some(true) {
        translations::text(
            locale,
            "All scanned plan tasks and partitions verified (snapshot).",
        )
    } else {
        translations::text(locale, "Plan incomplete or verification unavailable.")
    });
    if plan["verification_scope"] == "page" {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(locale, "Verification is limited to this page and bounded dependencies. Other tasks may remain unchecked."),
        );
    }
    ui.label(format!(
        "{}: {}",
        translations::text(locale, "Status"),
        label(plan, "status")
    ));
    ui.small(localized(
        locale,
        "Repository revision: {} · plan revision: {}",
        &[
            label(plan, "repository_revision"),
            label(plan, "plan_revision"),
        ],
    ));
    ui.small(localized(
        locale,
        "Execution snapshot: {}",
        &[label(plan, "execution_snapshot_id")],
    ));
    if let (Some(scanned), Some(total)) = (count(plan, "scanned_tasks"), count(plan, "total_tasks"))
    {
        ui.label(localized(
            locale,
            "Scanned {scanned}/{total} tasks",
            &[scanned.to_string(), total.to_string()],
        ));
    }
    if plan["truncated"].as_bool() == Some(true) {
        ui.label(translations::text(
            locale,
            "Scan limit reached. Unscanned tasks cannot be counted as complete.",
        ));
    }
    let aggregate = &plan["obligation_coverage"];
    if let Some((verified, total)) = progress(&aggregate["counts"]) {
        ui.label(localized(
            locale,
            "Observed plan obligations: {verified}/{total} verified",
            &[verified.to_string(), total.to_string()],
        ));
        if aggregate["partial"].as_bool() == Some(true) {
            ui.small(translations::text(
                locale,
                "Partial coverage: not all task obligations are available in this snapshot.",
            ));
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
    if let (Some(verified), Some(scanned)) = (
        count(referenced, "verified_tasks"),
        count(referenced, "scanned_tasks"),
    ) {
        ui.label(localized(
            locale,
            "Referenced plan tasks: {verified}/{scanned} verified",
            &[verified.to_string(), scanned.to_string()],
        ));
        if referenced["truncated"].as_bool() == Some(true) {
            ui.small(translations::text(locale, "Referenced dependency scan incomplete; next task is not authorized by this preview."));
        }
        if let Some(notice) = omitted_dependency_notice(referenced) {
            ui.small(translated_line(locale, notice));
        }
        if let Some(rows) = referenced["unresolved_preview"].as_array() {
            for row in rows.iter().take(12) {
                ui.small(localized(
                    locale,
                    "Unresolved: {}/{}",
                    &[label(row, "plan_id"), label(row, "task_id")],
                ));
            }
        }
    }
    let actionable = &plan["actionability"];
    if let Some(next) = actionable["next_plan_task"].as_object() {
        if let Some(task_id) = next.get("plan_task_id").and_then(Value::as_str) {
            ui.label(format!(
                "{}: {task_id}",
                translations::text(locale, "Next actionable plan task")
            ));
        }
    }
    if let Some(waiting) = count(actionable, "waiting_count") {
        ui.small(localized(
            locale,
            "{waiting} tasks waiting for dependencies or reconciliation",
            &[waiting.to_string()],
        ));
        if let Some(rows) = actionable["waiting_preview"].as_array() {
            for row in rows.iter().take(12) {
                ui.small(format!(
                    "{} — {}",
                    label(row, "plan_task_id"),
                    label(row, "reason")
                ));
            }
        }
    }
    if let Some(tasks) = plan["tasks"].as_array() {
        ui.heading(translations::text(locale, "Plan task graph"));
        for task in tasks.iter().take(64) {
            ui.separator();
            ui.label(format!(
                "{} — {} · {}",
                label(task, "title"),
                label(task, "plan_task_id"),
                label(task, "status")
            ));
            ui.small(localized(
                locale,
                "Plan: {} · work status: {}",
                &[label(task, "plan_id"), label(task, "work_status")],
            ));
            if let Some(description) = task["description"]
                .as_str()
                .filter(|value| !value.is_empty())
            {
                ui.small(description);
            }
            if let Some((verified, total)) = progress(&task["coverage"]) {
                ui.label(localized(
                    locale,
                    "{}/{} obligations verified",
                    &[verified.to_string(), total.to_string()],
                ));
            }
            if task["next_obligation"].is_object() {
                ui.small(format!(
                    "{}: {}",
                    translations::text(locale, "Next"),
                    label(&task["next_obligation"], "criterion")
                ));
            }
        }
        let edges = dependency_edges(&plan["tasks"]);
        if !edges.is_empty() {
            ui.heading(translations::text(locale, "Dependency graph"));
            for edge in &edges {
                ui.small(translated_line(locale, edge.clone()));
            }
            if tasks
                .iter()
                .flat_map(|task| task["depends_on"].as_array().into_iter().flatten())
                .count()
                > edges.len()
            {
                ui.small(translations::text(
                    locale,
                    "Dependency edge display capped at 256; use task pages for remaining edges.",
                ));
            }
        }
    }
    if let Some(partitions) = plan["partition_groups"].as_array() {
        ui.heading(translations::text(locale, "Partition manifests"));
        for group in partitions.iter().take(64) {
            ui.label(localized(
                locale,
                "{} — {}/{} partitions, missing {}, duplicate {}",
                &[
                    label(group, "manifest_sha256"),
                    reported_count(locale, group, "present_partitions"),
                    reported_count(locale, group, "expected_partitions"),
                    reported_count(locale, group, "missing_count"),
                    reported_count(locale, group, "duplicate_count"),
                ],
            ));
            if let Some(verified) = count(group, "verified_partitions") {
                ui.small(localized(
                    locale,
                    "Verified partitions: {verified}/{}",
                    &[
                        verified.to_string(),
                        reported_count(locale, group, "expected_partitions"),
                    ],
                ));
            }
        }
    }
}

fn omitted_dependency_notice(referenced: &Value) -> Option<String> {
    count(referenced, "omitted_dependency_edges")
        .filter(|count| *count > 0)
        .map(|count| format!("Dependency preview omitted {count} edges at its queue limit."))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn page_verification_warning_is_localized() {
        let key = "Verification is limited to this page and bounded dependencies. Other tasks may remain unchecked.";
        assert_eq!(translations::text(Locale::English, key), key);
        assert_eq!(translations::text(Locale::Czech, key), "Ověření je omezeno na tuto stránku a vybrané závislosti. Ostatní úlohy mohou zůstat neověřené.");
    }
    #[test]
    fn missing_execution_counts_are_unknown_not_zero() {
        let values = json!({"zero": 0, "present": 7, "invalid": "0", "null": null});
        for locale in [Locale::English, Locale::Czech] {
            assert_eq!(reported_count(locale, &values, "zero"), "0");
            assert_eq!(reported_count(locale, &values, "present"), "7");
            for key in ["missing", "invalid", "null"] {
                assert_eq!(
                    reported_count(locale, &values, key),
                    translations::text(locale, "unknown")
                );
            }
        }
    }

    #[test]
    fn execution_progress_copy_keeps_normal_state_quiet_and_recovery_clear() {
        assert_eq!(progress_status_label(&json!({"status":"recent_or_not_active"})), None);
        assert_eq!(progress_status_label(&json!({"status":"repeated_checkpoint_pattern"})).as_deref(), Some("Repeated work without new evidence"));
        let raw = "Choose the current unresolved obligation and record new evidence or a concrete blocker.";
        let key = progress_recommendation_key(raw).unwrap();
        assert_eq!(translations::text(Locale::English, key), "Add new evidence for the next criterion or record a blocker.");
        assert_eq!(translations::text(Locale::Czech, key), "Doplňte nové podklady k dalšímu kritériu nebo zaznamenejte překážku.");
        assert_eq!(progress_recommendation_key("Future server recovery."), None);
        let raw = "Resolve the blocking problem or record an authorized signed disposition before proceeding.";
        assert_eq!(progress_recommendation_key(raw), Some("Resolve the blocker or record an authorized signed decision."));
    }

    #[test]
    fn progress_status_label_exposes_unmapped_server_states() {
        assert_eq!(
            progress_status_label(&json!({"status": "future_server_state"})).as_deref(),
            Some("Other progress status: future_server_state")
        );
    }

    #[test]
    fn progress_status_label_names_scope_drift() {
        assert_eq!(
            progress_status_label(&json!({"status": "scope_drift"})).as_deref(),
            Some("Repository contents changed")
        );
    }

    #[test]
    fn scope_drift_preview_shows_added_and_removed_resources() {
        assert_eq!(
            scope_change_lines(&json!({
                "added_count": 2, "added_preview": ["new.py", "new_test.py"],
                "removed_count": 1, "removed_preview": ["old.py"],
            })),
            vec![
                "Added resources: 2",
                "Added: new.py",
                "Added: new_test.py",
                "Removed resources: 1",
                "Removed: old.py",
            ]
        );
    }

    #[test]
    fn progress_status_label_names_checkpoint_cycles_and_blockers() {
        assert_eq!(
            progress_status_label(&json!({"status": "checkpoint_cycle"})).as_deref(),
            Some("Alternating steps without new evidence")
        );
        assert_eq!(
            progress_status_label(&json!({"status": "checkpoint_churn_without_evidence"}))
                .as_deref(),
            Some("Steps changed without new evidence")
        );
        assert_eq!(
            progress_status_label(&json!({"status": "open_blocking_problem"})).as_deref(),
            Some("Task blocked")
        );
        assert_eq!(
            progress_status_label(&json!({"status": "checkpoint_blocked"})).as_deref(),
            Some("Step blocked")
        );
    }

    #[test]
    fn unrelated_next_obligation_is_withheld_while_blocking_problem_is_open() {
        let execution = json!({
            "progress": {"status": "checkpoint_blocked"},
            "next_obligation": {"criterion": "run unrelated tests"},
            "problems": {"blocking_open": 1, "open_preview": [{"blocking": true,
                "criterion": "review API", "resolution_criterion": "confirm API"}]}
        });
        assert!(next_obligation_is_blocked(&execution));
        let resolving = json!({
            "progress": {"status": "checkpoint_blocked"},
            "next_obligation": {"criterion": "confirm API"},
            "problems": {"blocking_open": 1, "open_preview": [{"blocking": true,
                "criterion": "review API", "resolution_criterion": "confirm API"}]}
        });
        assert!(!next_obligation_is_blocked(&resolving));
        assert!(!next_obligation_is_blocked(&json!({
            "next_obligation": {"criterion": "run tests"}
        })));
    }

    #[test]
    fn next_obligation_displays_only_bounded_declared_verification_cost() {
        assert_eq!(
            verification_cost_label(&json!({"verification_cost": 30})).as_deref(),
            Some("Declared verification cost estimate: 30/100")
        );
        assert_eq!(
            verification_cost_label(&json!({"verification_cost": 0})),
            None
        );
        assert_eq!(
            verification_cost_label(&json!({"verification_cost": "30"})),
            None
        );
    }

    #[test]
    fn next_obligation_shows_declared_resource_and_check() {
        assert_eq!(
            next_obligation_target_label(&json!({
                "resource": "src/api.py", "check": "review contract",
            }))
            .as_deref(),
            Some("Target: src/api.py · review contract")
        );
        assert_eq!(
            next_obligation_target_label(&json!({"criterion": "review source"})),
            None
        );
    }

    #[test]
    fn next_obligation_displays_only_bounded_declared_risk() {
        assert_eq!(
            obligation_risk_label(&json!({"risk": 90})).as_deref(),
            Some("Declared risk score: 90/100")
        );
        assert_eq!(obligation_risk_label(&json!({"risk": 0})), None);
        assert_eq!(obligation_risk_label(&json!({"risk": "90"})), None);
    }

    #[test]
    fn progress_status_label_exposes_task_bound_operation_and_history_state() {
        assert_eq!(
            progress_status_label(&json!({
                "status": "active_operation", "active_operation_count": 2,
            }))
            .as_deref(),
            Some("Running operations: 2")
        );
        assert_eq!(
            progress_status_label(&json!({
                "status": "repeated_completion_attempts", "repeated_completion_attempts": 3,
            }))
            .as_deref(),
            Some("Repeated attempts to finish: 3")
        );
        assert_eq!(
            progress_status_label(&json!({
                "status": "completion_attempt_history_unavailable",
            }))
            .as_deref(),
            Some("Completion history unavailable")
        );
    }

    #[test]
    fn progress_status_label_surfaces_server_drift_warnings() {
        assert_eq!(
            progress_status_label(&json!({"status": "repeated_failed_verification"})).as_deref(),
            Some("Verification repeatedly failed")
        );
        assert_eq!(
            progress_status_label(&json!({"status": "repeated_checkpoint_pattern"})).as_deref(),
            Some("Repeated work without new evidence")
        );
        assert_eq!(
            progress_status_label(&json!({"status": "no_recent_verified_evidence"})).as_deref(),
            Some("No new verified results")
        );
    }

    #[test]
    fn progress_status_label_keeps_unmapped_server_states_visible() {
        assert_eq!(
            progress_status_label(&json!({"status": "waiting_for_policy_review"})).as_deref(),
            Some("Other progress status: waiting_for_policy_review")
        );
    }

    #[test]
    fn migration_recovery_shows_the_explicit_recontract_action() {
        let lines = migration_recovery_lines(&json!({"migration_recovery": {
            "required": true,
            "reason": "The update migrated this task with placeholder evidence types.",
            "action": "The task owner must review every criterion and set evidence_type.",
        }}));
        assert_eq!(lines.len(), 2);
        assert!(lines[0].contains("placeholder evidence types"));
        assert!(lines[1].contains("task owner"));
        assert!(migration_recovery_lines(&json!({})).is_empty());
    }

    #[test]
    fn coverage_requires_valid_denominator() {
        assert_eq!(progress(&json!({"total": 4, "verified": 3})), Some((3, 4)));
        for value in [
            json!({}),
            json!({"total": 0, "verified": 0}),
            json!({"total": 2, "verified": 3}),
        ] {
            assert_eq!(progress(&value), None);
        }
    }

    #[test]
    fn semantic_impact_is_displayed_as_unverified_and_never_as_complete_coverage() {
        let inventory = json!({"semantic_impact": {
            "status":"candidate_only", "coverage":"conservative_full_repository", "candidate_count":13,
            "preview_truncated":true, "analysis":{"status":"candidate_scan", "coverage_complete":false,
                "dependency_graph_complete":false, "truncated":true, "freshness":{
                    "status":"verified_current", "checked_paths":3, "verified_count":3,
                    "stale_count":0, "unknown_count":0}},
            "candidate_links_preview":[{"path":"src/api.rs", "relation":"likely_dependent", "count":2, "symbols":["serve"]}]
        }});
        let lines = semantic_impact_lines(&inventory);
        assert_eq!(
            lines[0],
            "Indexed impact candidates (unverified; full repository remains required): 13"
        );
        assert!(lines
            .iter()
            .any(|line| line.contains("dependency graph complete: false")));
        assert!(lines.iter().any(|line| line.contains(
            "Source hash freshness only: verified_current · checked=3 · verified=3 · stale=0 · unknown=0; dependency relation remains unverified"
        )));
        assert!(lines
            .iter()
            .any(|line| line.contains("src/api.rs — likely_dependent · count=2 · serve")));
        assert!(lines
            .last()
            .unwrap()
            .contains("Additional impact candidates omitted"));
    }
    #[test]
    fn plan_dependency_edges_keep_both_plan_and_task_identity() {
        let tasks = json!([{"plan_id":"plan_main","plan_task_id":"build",
            "depends_on":[{"plan_id":"plan_shared","task_id":"api"}]}]);
        assert_eq!(
            dependency_edges(&tasks),
            ["plan_main/build depends on plan_shared/api"]
        );
    }

    #[test]
    fn omitted_dependency_notice_reports_only_positive_counts() {
        assert_eq!(
            omitted_dependency_notice(&json!({"omitted_dependency_edges": 3})).as_deref(),
            Some("Dependency preview omitted 3 edges at its queue limit.")
        );
        assert_eq!(
            omitted_dependency_notice(&json!({"omitted_dependency_edges": 0})),
            None
        );
        assert_eq!(
            omitted_dependency_notice(&json!({"omitted_dependency_edges": "3"})),
            None
        );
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
