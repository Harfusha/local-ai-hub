use super::super::*;

#[path = "i18n/projects.rs"]
mod translations;

const PROJECT_PAGE_SIZE: usize = 100;

fn rag_stage_permitted(route: &Value) -> bool {
    route["active_profile"] == "legacy" && (route["recorded_status"] == "not_requested"
        || matches!(route["readiness"].as_str(), Some("stale" | "error")))
}


fn passive_content_coverage(project: &Value) -> Option<(&str, &str, Option<u64>, bool)> {
    let coverage = project.get("content_coverage")?;
    if coverage["scope"].as_str()? != "inventory_metadata_only"
        || !["source_index_current_files", "linked_current_card_files", "content_ready"]
            .iter().all(|key| coverage.get(*key).is_some_and(Value::is_null)) {
        return None;
    }
    let eligibility = coverage["preprocessing_eligibility"].as_str()?;
    let inventory = coverage["inventory_state"].as_str()?;
    let files = coverage.get("observed_inventory_files")?;
    let complete = coverage["configured_phases_complete"].as_bool()?;
    let available = project["root_available"].as_bool();
    match eligibility {
        "checkout_candidate" if available == Some(true)
            && coverage["state"] == "not_measured" => {
            let count = match inventory {
                "known_empty" if files.as_u64() == Some(0) => Some(0),
                "known_nonempty" => Some(files.as_u64().filter(|count| *count > 0)?),
                "unknown" if files.is_null() => None,
                _ => return None,
            };
            Some((eligibility, inventory, count, complete))
        }
        "metadata_only" | "missing" | "uninspectable"
            if coverage["state"] == "unavailable" && inventory == "unknown"
                && files.is_null() && !complete
                && (match eligibility {
                    "metadata_only" => available == Some(true),
                    "missing" => available == Some(false),
                    _ => available != Some(false),
                }) => Some((eligibility, inventory, None, false)),
        _ => None,
    }
}

fn project_passive_inventory_label(project: &Value, locale: crate::settings::Locale) -> Option<String> {
    project.get("content_coverage")?;
    let Some((eligibility, inventory, files, _)) = passive_content_coverage(project) else {
        return Some(translations::text(locale, "Recorded inventory unavailable").to_owned());
    };
    let label = match (eligibility, inventory, files) {
        ("checkout_candidate", "known_nonempty", Some(files)) =>
            return Some(translations::text(locale, "Recorded inventory: {files} files")
                .replace("{files}", &files.to_string())),
        ("checkout_candidate", "known_empty", Some(0)) => "Recorded inventory empty",
        ("checkout_candidate", _, _) => "Recorded inventory unavailable",
        ("metadata_only", _, _) => "Metadata-only registration",
        ("missing", _, _) => "Folder missing",
        _ => "Folder inspection unavailable",
    };
    Some(translations::text(locale, label).to_owned())
}

fn empty_project_state(snapshot: &Value, stale: bool) -> (&'static str, &'static str) {
    let invalid_only = !stale && snapshot["scope"] == "all_projects"
        && snapshot["total_projects"].as_u64() == Some(0)
        && snapshot["invalid_count"].as_u64().is_some_and(|count| {
            count > 0 && snapshot["registered_count"].as_u64() == Some(count)
        });
    if invalid_only {
        ("No valid project registrations", "Hub reported invalid registrations. Review Hub diagnostics before retrying.")
    } else if snapshot["scope"] == "all_projects"
        && snapshot["registered_count"].as_u64().is_some_and(|count| count > 0) {
        ("No projects loaded on this page", "Reload projects to return to the registered inventory.")
    } else {
        ("No registered projects yet", "Open a folder to use its plans, tasks and knowledge. Register it to index its files.")
    }
}

fn project_content_summary(snapshot: &Value, locale: crate::settings::Locale) -> Option<String> {
    let rows = snapshot["projects"].as_array();
    let typed = snapshot.get("registered_content_summary").is_some()
        || rows.is_some_and(|rows| rows.iter().any(|row| row.get("content_coverage").is_some()));
    if !typed {
        // The legacy counters describe phase checkpoints and linked card
        // pointers, not verified current source/card coverage.
        let (Some(ready), Some(empty), Some(aliases)) = (
            snapshot["content_ready_projects"].as_u64(), snapshot["empty_projects"].as_u64(),
            snapshot["metadata_only_aliases"].as_u64(),
        ) else {
            return rows.map(|_| translations::text(locale, "Current source/card coverage not measured").to_owned());
        };
        return Some(translations::text(locale,
            "Checkpoint report: {ready} linked · {empty} reported empty · {aliases} metadata only · current source/card coverage not measured")
            .replace("{ready}", &ready.to_string())
            .replace("{empty}", &empty.to_string())
            .replace("{aliases}", &aliases.to_string()));
    }
    let unavailable = || translations::text(locale, "Loaded inventory coverage unavailable · current source/card coverage not measured").to_owned();
    let Some(rows) = rows else { return Some(unavailable()); };
    // Aggregate exactly the loaded rows, not a single page summary that may
    // have been retained while the bridge assembled several pages.
    let parsed = (|| {
        let mut seen = std::collections::BTreeSet::new();
        let (mut checkout, mut metadata, mut missing, mut uninspectable) = (0usize, 0usize, 0usize, 0usize);
        let (mut complete, mut nonempty, mut empty, mut unknown) = (0usize, 0usize, 0usize, 0usize);
        let mut observed_files = 0u64;
        for row in rows {
            let root = row["root"].as_str().filter(|value| !value.trim().is_empty())?;
            if !seen.insert(root) { return None; }
            let (eligibility, inventory, files, configured_complete) = passive_content_coverage(row)?;
            match eligibility {
                "checkout_candidate" => {
                    checkout += 1;
                    if configured_complete { complete += 1; }
                    match inventory {
                        "known_empty" => empty += 1,
                        "known_nonempty" => nonempty += 1,
                        _ => unknown += 1,
                    }
                    if let Some(files) = files {
                        observed_files = observed_files.checked_add(files)?;
                    }
                }
                "metadata_only" => metadata += 1,
                "missing" => missing += 1,
                "uninspectable" => uninspectable += 1,
                _ => return None,
            }
        }
        let mut parts = vec![translations::text(locale, "Loaded coverage: {checkout}/{loaded} checkout candidates · {complete} phases complete")
            .replace("{checkout}", &checkout.to_string()).replace("{loaded}", &rows.len().to_string())
            .replace("{complete}", &complete.to_string())];
        if snapshot["scope"] == "all_projects" {
            if let (Some(registered), Some(total), Some(revision)) = (
                snapshot["registered_count"].as_u64(), snapshot["total_projects"].as_u64(),
                snapshot["inventory_revision"].as_str(),
            ) {
                let counts_consistent = snapshot.get("invalid_count").map_or(true, |value| {
                    value.as_u64().and_then(|invalid| total.checked_add(invalid)) == Some(registered)
                });
                if registered >= total && counts_consistent && total >= rows.len() as u64 && revision.len() == 64
                    && revision.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)) {
                    parts.push(translations::text(locale, "{registered} registrations reported by Hub")
                        .replace("{registered}", &registered.to_string()));
                    if let Some(invalid) = snapshot["invalid_count"].as_u64().filter(|count| *count > 0) {
                        parts.push(translations::text(locale, "Invalid registrations: {invalid}")
                            .replace("{invalid}", &invalid.to_string()));
                    }
                }
            }
        }
        parts.push(translations::text(locale, "Inventory: {nonempty} nonempty · {empty} known empty · {unknown} unknown")
            .replace("{nonempty}", &nonempty.to_string()).replace("{empty}", &empty.to_string())
            .replace("{unknown}", &unknown.to_string()));
        if nonempty + empty > 0 {
            parts.push(translations::text(locale, "Known inventories: {files} files")
                .replace("{files}", &observed_files.to_string()));
        }
        if metadata + missing + uninspectable > 0 {
            parts.push(translations::text(locale, "Excluded: {metadata} metadata only · {missing} missing · {uninspectable} uninspectable")
                .replace("{metadata}", &metadata.to_string()).replace("{missing}", &missing.to_string())
                .replace("{uninspectable}", &uninspectable.to_string()));
        }
        parts.push(translations::text(locale, "Current source/card coverage not measured").to_owned());
        Some(parts.join(" · "))
    })();
    Some(parsed.unwrap_or_else(unavailable))
}



fn project_card_failure_summary(project: &Value, locale: crate::settings::Locale) -> Option<String> {
    let reasons = project["file_card_failure_reasons"].as_object()?;
    let mut parts = Vec::new();
    for (code, count) in reasons {
        let Some(count) = count.as_u64().filter(|count| *count > 0) else { continue };
        let label = match code.as_str() {
            "output_truncated" => "Card output truncated",
            "output_incomplete" => "Card output incomplete",
            "source_validation_failed" => "Card source validation failed",
            "compact_expansion_failed" => "Card expansion failed",
            "card_schema_failed" => "Card schema validation failed",
            "source_changed" => "Card source changed",
            "context_budget_exceeded_pre_dispatch" => "Card input exceeds context budget",
            "outcome_unknown" => "Card outcome unknown",
            "unclassified_failure" => "Unclassified card failure",
            _ => continue,
        };
        parts.push(format!("{count} × {}", translations::text(locale, label)));
    }
    (!parts.is_empty()).then(|| parts.join(" · "))
}

fn missing_folder_count_label(locale: crate::settings::Locale, count: usize) -> &'static str {
    if count == 1 {
        translations::text(locale, "missing folder")
    } else if locale == crate::settings::Locale::Czech && (2..=4).contains(&count) {
        translations::text(locale, "missing folders 2-4")
    } else {
        translations::text(locale, "missing folders")
    }
}

#[path = "project_progress.rs"]
mod project_progress;

fn business_progress_state_key(value: &Value) -> Option<&'static str> {
    if value["scope"] != "selected_project_cached_card_metadata"
        || value["source_freshness_checked"].as_bool() != Some(false) {
        return None;
    }
    Some(match value["state"].as_str()? {
        "recorded" => "Stored business metadata available",
        "partial" => "Stored business metadata partial",
        "no_project_card" => "No stored project card",
        "invalid_card" => "Stored project card invalid",
        "card_too_large" => "Stored project card exceeds safe read limit",
        "not_reported" => "Cached business progress not reported",
        "unavailable" => "Cached business progress unavailable",
        _ => return None,
    })
}

fn business_progress_scan_key(value: &Value) -> &'static str {
    match value.as_str() {
        Some("pending") => "Pending",
        Some("complete") => "Complete",
        Some("partial") => "Partial",
        Some("disabled") => "Disabled",
        Some("authorization_unavailable") => "Source authorization unavailable",
        Some("publication_unavailable") => "Source publication unavailable",
        Some("unknown") => "Unknown",
        _ => "Not reported",
    }
}

fn business_progress_failure_key(value: &Value) -> Option<&'static str> {
    Some(match value.as_str()? {
        "not_authorized" => "Source authorization unavailable",
        "not_shared" => "Source is not shared",
        "uninitialized" => "Source analysis not initialized",
        "changed" | "source_changed" => "Source changed during analysis",
        "source_unavailable" => "Source unavailable",
        "source_read_error" => "Source read failed",
        "writer_unavailable" => "Source analysis writer unavailable",
        "analysis_limited" => "Source analysis limit reached",
        "unexpected_publication_outcome" => "Source publication outcome unconfirmed",
        _ => return None,
    })
}

fn business_progress_count(locale: crate::settings::Locale, value: &Value) -> String {
    value.as_u64().map(|count| count.to_string())
        .unwrap_or_else(|| translations::text(locale, "Not reported").into())
}

fn business_progress_flag(locale: crate::settings::Locale, value: &Value) -> &'static str {
    translations::text(locale, match value.as_bool() {
        Some(true) => "Yes",
        Some(false) => "No",
        None => "Not reported",
    })
}

fn project_business_progress_lines(locale: crate::settings::Locale, progress: Option<&Value>,
    now: Option<f64>) -> Vec<String> {
    let unavailable = || vec![translations::text(locale, "Cached business progress unavailable").into()];
    let Some(progress) = progress else { return unavailable() };
    if progress.is_null() {
        return vec![translations::text(locale, "Cached business progress not reported").into()];
    }
    let Some(state) = business_progress_state_key(progress) else { return unavailable() };
    let mut lines = vec![translations::text(locale, state).to_owned()];
    let updated = records::localized_relative_time(locale, "updated_at", &progress["card_updated_at"], now)
        .unwrap_or_else(|| translations::text(locale, "Not reported").into());
    lines.push(format!("{}: {updated}", translations::text(locale, "Stored project-card update")));
    if !matches!(progress["state"].as_str(), Some("recorded" | "partial")) {
        return lines;
    }
    for (heading, section, fields) in [
        ("Business source scan", "source_scan", &[
            ("Source paths scanned", "scanned_files"),
            ("Source files skipped", "skipped_files"),
            ("Source files limited", "limited_files"),
            ("Current-file observations processed", "current_file_observations_processed"),
        ][..]),
        ("Business page scan", "page_scan", &[
            ("Files processed", "processed_files"),
            ("Pages generated", "generated_pages"),
            ("Pages failed", "failed_pages"),
            ("Files truncated", "truncated_files"),
            ("Uncited evidence", "uncited_evidence"),
        ][..]),
    ] {
        let section = &progress[section];
        lines.push(format!("{}: {}", translations::text(locale, heading),
            translations::text(locale, business_progress_scan_key(&section["status"]))));
        if section.is_object() {
            lines.push(fields.iter().map(|(label, key)| format!("{}: {}",
                translations::text(locale, *label), business_progress_count(locale, &section[*key])))
                .collect::<Vec<_>>().join(" · "));
        }
    }
    if let Some(failure) = business_progress_failure_key(&progress["source_scan"]["last_failure_code"]) {
        lines.push(format!("{}: {}", translations::text(locale, "Last recorded source failure"),
            translations::text(locale, failure)));
    }
    let coverage = &progress["coverage"];
    lines.push(format!("{}: {}", translations::text(locale, "Stored coverage marked complete"),
        business_progress_flag(locale, &coverage["complete"])));
    if coverage.is_object() {
        lines.push([
            ("Recorded source files", "source_files"),
            ("Files with recorded current cards", "files_with_current_cards"),
            ("Files with business evidence", "files_with_business_evidence"),
        ].iter().map(|(label, key)| format!("{}: {}", translations::text(locale, *label),
            business_progress_count(locale, &coverage[*key]))).collect::<Vec<_>>().join(" · "));
        lines.push([
            ("Stored coverage truncated", "truncated"),
            ("Stored source check limit reached", "source_check_limit_reached"),
        ].iter().map(|(label, key)| format!("{}: {}", translations::text(locale, *label),
            business_progress_flag(locale, &coverage[*key]))).collect::<Vec<_>>().join(" · "));
    }
    lines.push(format!("{}: {}", translations::text(locale, "Model synthesis marked pending"),
        business_progress_flag(locale, &progress["synthesis_pending"])));
    lines
}

fn stored_vector_counts(measurement: &Value) -> Option<(u64, u64)> {
    if measurement["state"] != "measured" {
        return None;
    }
    let vectors = measurement["vectors"].as_u64()?;
    let empty = measurement["empty"].as_u64()?;
    vectors.checked_add(empty)?;
    Some((vectors, empty))
}

// Only drop notes already presented by the localized failure summary.
// Preserve new diagnostics and any count that disagrees with the card.
fn repeats_phase_count(project: &Value, detail: &str) -> bool {
    let detail = match detail.split_once(" · ") {
        Some((count, notice)) => {
            let Some(unknown) = project["file_card_failure_reasons"]["outcome_unknown"]
                .as_u64().filter(|n| *n > 0) else { return false };
            if notice != format!("{unknown} card enrichment outcomes unknown") {
                return false;
            }
            count
        }
        None => detail,
    };
    let Some((done, total)) = phase_counts(project) else { return false };
    let prefix = match project["phase"].as_str() {
        Some("hash") => "Hashing content",
        Some("code_index") => "AST symbol extraction",
        Some("deterministic") => "Facts & routes extraction",
        Some("lexical") => "FTS5 full-text indexing",
        Some("rag") => "RAG-synced files",
        Some("files") => "Generating semantic cards",
        _ => return false,
    };
    detail.strip_prefix(&format!("{prefix}: {done}/{total} files ("))
        .and_then(|text| text.strip_suffix("%)"))
        .and_then(|value| value.parse::<f64>().ok())
        .is_some_and(|percent| (percent - done as f64 / total as f64 * 100.0).abs() <= 0.051)
}

fn phase_message(locale: crate::settings::Locale, detail: &str) -> String {
    if locale != crate::settings::Locale::Czech {
        return detail.to_owned();
    }
    // Translate the fixed phrases emitted by preprocess_status. Preserve values
    // and unfamiliar diagnostics verbatim so they remain useful when troubleshooting.
    detail.split(" · ").map(|part| {
        let known = match part {
            "Discovering file inventory" => "Zjišťují se soubory projektu",
            "total unknown" => "celkový počet není znám",
            "progress unavailable" => "průběh není znám",
            "no registered files" => "žádné registrované soubory",
            "Project architecture synthesis" => "Zpracovává se architektura projektu",
            "Pre-warming top query embeddings & capsules" => "Připravují se data pro časté dotazy",
            "AST symbol extraction" => "Získávání symbolů z kódu",
            "Facts & routes extraction" => "Získávání údajů a vazeb",
            _ => {
                for (suffix, label) in [
                    (" awaiting enrichment", "Čeká na doplnění"),
                    (" card enrichment outcomes unknown", "Neověřené výsledky doplnění karet"),
                ] {
                    if let Some(count) = part.strip_suffix(suffix).and_then(|n| n.parse::<u64>().ok()) {
                        return format!("{label}: {count}");
                    }
                }
                if let Some(count) = part.strip_prefix("Module graph synthesis (")
                    .and_then(|text| text.strip_suffix(" modules)")).and_then(|n| n.parse::<u64>().ok()) {
                    return format!("Vytváření grafu modulů · počet modulů: {count}");
                }
                for (prefix, phase) in [
                    ("Hashing content: ", "hash"),
                    ("AST symbol extraction: ", "code_index"),
                    ("Facts & routes extraction: ", "deterministic"),
                    ("FTS5 full-text indexing: ", "lexical"),
                    ("RAG-synced files: ", "rag"),
                    ("Generating semantic cards: ", "files"),
                ] {
                    if let Some(counts) = part.strip_prefix(prefix) {
                        return format!("{}: {}", preprocessing_phase_display(locale, phase).0,
                            counts.replace(" files (", " souborů ("));
                    }
                }
                part
            }
        };
        known.to_owned()
    }).collect::<Vec<_>>().join(" · ")
}

fn phase_files(project: &Value) -> Option<String> {
    phase_counts(project).map(|(done, total)| format!("{done}/{total}"))
}

fn phase_counts(project: &Value) -> Option<(u64, u64)> {
    if project["phase_progress_measured"].as_bool() != Some(true) {
        return None;
    }
    let basis = match project["phase"].as_str()? {
        "hash" => "hashed",
        "code_index" => "code_indexed",
        "deterministic" => "deterministic_indexed",
        "lexical" => "lexical_indexed",
        "rag" => "rag_file_refs_synced",
        "files" => "file_cards_usable",
        _ => return None,
    };
    let counts = &project["phase_progress_counts"];
    if counts["basis"].as_str()? != basis || counts["unit"].as_str()? != "files"
        || counts["scope"].as_str()? != "registered_files" {
        return None;
    }
    let done = counts["completed"].as_u64()?;
    let total = counts["total"].as_u64()?;
    (total > 0 && done <= total).then_some((done, total))
}

fn project_status_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "error" | "failed" | "missing" => ui.visuals().error_fg_color,
        "running" | "indexing" => theme::accent(ui),
        "ready" | "complete" | "completed" | "idle" => theme::status_color(ui, Some(true)),
        "waiting" | "queued" | "paused" | "degraded" | "unavailable" | "stale" => {
            ui.visuals().warn_fg_color
        }
        _ => theme::muted(ui),
    }
}

fn project_badge(
    ui: &mut egui::Ui,
    label: &str,
    color: egui::Color32,
    width: f32,
) -> egui::Response {
    let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 20.0), egui::Sense::hover());
    let mut child = ui.new_child(egui::UiBuilder::new().max_rect(rect)
        .layout(egui::Layout::left_to_right(egui::Align::Center)));
    theme::badge(&mut child, label, color)
}

fn project_status_display(
    locale: crate::settings::Locale,
    state: &str,
) -> (String, Option<String>) {
    let label = match state {
        "complete" | "completed" | "ready" | "idle" => Some("Ready"),
        "running" | "indexing" => Some("Indexing"),
        "error" | "failed" => Some("Needs attention"),
        "degraded" => Some("Degraded"),
        "unavailable" => Some("Unavailable"),
        "missing" => Some("Folder missing"),
        "stale" => Some("Indexing status stale"),
        "paused" => Some("Paused"),
        "waiting" => Some("Waiting"),
        "queued" => Some("Queued"),
        "unknown" => Some("State unknown"),
        _ => None,
    };
    match label {
        Some(label) => (translations::text(locale, label).into(), None),
        None => (
            translations::text(locale, "Other status").into(),
            Some(format!(
                "{}: {state}",
                translations::text(locale, "Reported status")
            )),
        ),
    }
}

fn offline_project_recorded_status(
    snapshot: &Value,
    project: &Value,
    locale: crate::settings::Locale,
) -> Option<String> {
    if snapshot["desktop_read_source"] != "local_registry_hub_unavailable" {
        return None;
    }
    let status = project["recorded_status"].as_str().filter(|s| !s.is_empty())?;
    let (label, _) = project_status_display(locale, status);
    let prefix = match locale {
        crate::settings::Locale::Czech => "Zaznamenaný stav",
        crate::settings::Locale::English => "Recorded state",
    };
    Some(format!("{prefix}: {label}"))
}

fn offline_project_recorded_guidance(
    snapshot: &Value,
    project: &Value,
    locale: crate::settings::Locale,
) -> Option<&'static str> {
    if snapshot["desktop_read_source"] != "local_registry_hub_unavailable" {
        return None;
    }
    let message = match project["error_code"].as_str()? {
        "checkpoint_outcome_unknown" => "Indexing was interrupted. Inspect the checkpoint before resuming.",
        "project_cleanup_pending" => "Project cleanup is incomplete. Inspect cleanup diagnostics before retrying removal.",
        "project_root_missing" => "Restore project access, then reload projects.",
        "code_index_budget_limited" => return Some(match locale {
            crate::settings::Locale::Czech => "Indexování dosáhlo limitu. Po spuštění Hubu zkontrolujte rozpočet indexování.",
            crate::settings::Locale::English => "Indexing reached its budget. Check the indexing budget when the Hub is available.",
        }),
        _ => return None,
    };
    Some(translations::text(locale, message))
}

fn inventory_project_status_display(
    locale: crate::settings::Locale,
    state: &str,
    project: &Value,
) -> (String, Option<String>) {
    if state == "ready" && passive_content_coverage(project).is_some_and(|(_, _, _, complete)| complete) {
        return (translations::text(locale, "Phases complete").to_owned(), None);
    }
    project_status_display(locale, state)
}

// Local folder observations are advisory and live only for this render. Reuse
// the same exact root result across summary, navigation and card actions without
// retaining stale filesystem facts into another frame.
fn observe_project_folder(
    observations: &mut BTreeMap<String, bool>,
    root: &str,
    probe: impl FnOnce(&str) -> bool,
) -> bool {
    if let Some(available) = observations.get(root) {
        return *available;
    }
    let available = probe(root);
    observations.insert(root.to_owned(), available);
    available
}

fn project_folder_available(observations: &mut BTreeMap<String, bool>, root: &str) -> bool {
    observe_project_folder(observations, root, |root| std::path::Path::new(root).is_dir())
}

fn project_root_recovered(project: &Value, observations: &mut BTreeMap<String, bool>) -> bool {
    project_is_missing(project)
        && project["root"]
            .as_str()
            .is_some_and(|root| project_folder_available(observations, root))
}

fn project_waiting_reason_summary(
    locale: crate::settings::Locale,
    detail: &str,
) -> Option<&'static str> {
    if detail.starts_with("Waiting for preprocessing slot") {
        Some(translations::text(locale, "Preprocessing slot"))
    } else if detail.starts_with("Queued for worker execution") {
        Some(translations::text(locale, "Worker queue"))
    } else {
        None
    }
}

fn project_inventory_has_oversized_file(project: &Value) -> bool {
    project["error_code"].as_str() == Some("inventory_incomplete")
        && project["active_detail"]
            .as_str()
            .and_then(|detail| detail.strip_prefix("Inventory incomplete ("))
            .and_then(|detail| detail.split_once(')').map(|(causes, _)| causes))
            .is_some_and(|causes| {
                causes
                    .split(|character| matches!(character, ',' | ';' | '|'))
                    .any(|cause| cause.trim() == "oversized_file")
            })
}

fn project_index_error_explanation_for_project(
    locale: crate::settings::Locale,
    code: &str,
    project: &Value,
) -> Option<&'static str> {
    if code == "inventory_incomplete" && project_inventory_has_oversized_file(project) {
        return Some(translations::text(
            locale,
            "One or more files exceed the configured preprocessing inventory size limit.",
        ));
    }
    project_index_error_explanation(locale, code)
}

fn project_inventory_recovery_guidance(project: &Value) -> Option<&'static str> {
    project_inventory_has_oversized_file(project).then_some(
        "Review the configured file-size limit or exclude oversized files, then use Indexing controls > Reindex to rebuild the inventory.",
    )
}

fn project_index_error_explanation(locale: crate::settings::Locale, code: &str) -> Option<&'static str> {
    let message = match code {
        "rag_outcome_unknown" => "Embedding outcome unconfirmed. Check the GPU reservation and runtime before resuming.",
        "rag_embedding_incomplete" => "Embedding output incomplete. Check the embedding runtime before resuming.",
        "storage_full" => "Index storage is full. Free space on the Hub state volume before retrying.",
        "storage_busy" => "Index storage is busy. Check for competing writers if retries continue.",
        "storage_corrupt" => "Index storage may be damaged. Inspect the Hub storage diagnostics before retrying.",
        "access_denied" => "Access was denied. Check project and Hub state folder permissions.",
        "file_not_found" => "A required file disappeared. Check project access and refresh the index.",
        "operation_timeout" => "An indexing operation timed out. Check the affected service if retries continue.",
        "write_outcome_unknown" => "Index write outcome is unconfirmed. Inspect project diagnostics before resuming.",
        "checkpoint_outcome_unknown" => "Indexing was interrupted. Inspect the checkpoint before resuming.",
        "project_retry_state_unreadable" => "The saved retry time is invalid. Inspect project diagnostics before resuming to recheck inventory.",
        "project_stats_unreadable" => "The project checkpoint cannot be read. Inspect Hub state storage before resuming.",
        _ => return None,
    };
    Some(translations::text(locale, message))
}

fn project_preprocessing_route_guidance(locale: crate::settings::Locale, project: &Value) -> Option<&'static str> {
    match project["preprocessing_route_error"].as_str() {
        Some("registered_preprocessing_cpu_route_unavailable") => Some(translations::text(
            locale, "Check configured preprocessing model files and isolated port.",
        )),
        _ => None,
    }
}

fn project_path_field(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    label: &'static str,
    value: &mut String,
) {
    let label = ui.label(translations::text(locale, label));
    ui.add(
        egui::TextEdit::multiline(value)
            .desired_width(f32::INFINITY)
            .desired_rows(2)
            .hint_text(translations::text(locale, "One per line")),
    )
    .labelled_by(label.id);
}

fn project_path_pair(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    first: (&'static str, &mut String),
    second: (&'static str, &mut String),
) {
    if ui.available_width() >= 680.0 {
        ui.columns(2, |columns| {
            project_path_field(&mut columns[0], locale, first.0, first.1);
            project_path_field(&mut columns[1], locale, second.0, second.1);
        });
    } else {
        project_path_field(ui, locale, first.0, first.1);
        project_path_field(ui, locale, second.0, second.1);
    }
}

fn project_path_preview(root: &str) -> String {
    const MAX_CHARS: usize = 56;
    if root.chars().count() <= MAX_CHARS {
        return root.to_owned();
    }
    let separator = if root.contains('\\') { '\\' } else { '/' };
    let mut tail = root
        .trim_end_matches(['/', '\\'])
        .rsplit(['/', '\\'])
        .take(3)
        .collect::<Vec<_>>();
    tail.reverse();
    let tail = tail.join(&separator.to_string());
    let tail = tail
        .chars()
        .skip(tail.chars().count().saturating_sub(MAX_CHARS - 2))
        .collect::<String>();
    format!("…{separator}{tail}")
}

fn project_path_row_preview(root: &str) -> String {
    const MAX_UNSHORTENED_CHARS: usize = 28;
    if root.chars().count() <= MAX_UNSHORTENED_CHARS {
        return root.to_owned();
    }
    let separator = if root.contains('\\') { '\\' } else { '/' };
    let mut tail = root
        .trim_end_matches(['/', '\\'])
        .rsplit(['/', '\\'])
        .take(2)
        .collect::<Vec<_>>();
    if tail.len() < 2 {
        return project_path_preview(root);
    }
    tail.reverse();
    format!("…{separator}{}", tail.join(&separator.to_string()))
}

// Compare the entire inventory before filtering or paging. Adjacent reversed
// paths share the longest suffix, including across sibling worktrees.
fn project_path_previews(projects: &[Value]) -> BTreeMap<&str, String> {
    let mut paths = BTreeMap::new();
    let mut collisions = BTreeMap::<String, Vec<&str>>::new();
    for root in projects.iter().filter_map(|row| row["root"].as_str()) {
        let preview = project_path_row_preview(root);
        collisions.entry(preview).or_default().push(root);
    }
    for (preview, roots) in collisions {
        if roots.len() == 1 {
            paths.insert(roots[0], preview);
            continue;
        }
        let mut reversed: Vec<_> = roots.into_iter().map(|root| {
            let parts = root.trim_end_matches(['/', '\\']).rsplit(['/', '\\']).collect::<Vec<_>>();
            (parts, root)
        }).collect();
        reversed.sort_unstable();
        for (index, (parts, root)) in reversed.iter().enumerate() {
            let shared = [index.checked_sub(1), Some(index + 1)].into_iter().flatten()
                .filter_map(|n| reversed.get(n))
                .map(|(other, _)| parts.iter().zip(other).take_while(|(a, b)| a == b).count())
                .max().unwrap_or(0);
            let label = if shared + 1 >= parts.len() {
                (*root).to_owned()
            } else {
                let sep = if root.contains('\\') { "\\" } else { "/" };
                let suffix = parts[..=shared].iter().rev().copied().collect::<Vec<_>>().join(sep);
                format!("…{sep}{suffix}")
            };
            paths.insert(*root, label);
        }
    }
    paths
}

impl Desktop {
    pub(super) fn projects(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let locale = self.locale;
        if self.current() == "Project config" {
            self.project_configuration(ui, ctx);
            return;
        }
        let mut folder_observations = BTreeMap::new();
        if !self.repo.trim().is_empty()
            && self
                .response_error
                .as_ref()
                .is_some_and(|failure| failure.selected_project_unavailable_for(&self.repo))
            && !project_folder_available(&mut folder_observations, &self.repo)
        {
            let select_another = self.response_error.as_ref().is_some_and(|failure| {
                failure.render_project_unavailable(self.locale, ui, self.can_navigate())
            });
            if select_another {
                self.select_registered_project();
            }
            return;
        }
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Projects")
            .cloned();
        let Some(snapshot) = snapshot else {
            ui.horizontal_wrapped(|ui| self.project_library_toolbar(ui));
            if self.inventory_prefetch_pending()
                || self.operations.iter().any(|operation| {
                    operation.scope_id == self.scope_id && operation.label == "Projects"
                })
            {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(translations::text(locale, "Loading your projects…"));
                });
            } else {
                theme::empty_state(
                    ui,
                    translations::text(locale, "Project list not loaded"),
                    translations::text(
                        locale,
                        "Load registered repositories or open a local folder.",
                    ),
                );
                if theme::primary_button(ui, translations::text(locale, "Load projects")).clicked()
                {
                    self.refresh(ctx);
                }
            }
            return;
        };
        if snapshot["success"] == false {
            ui.horizontal_wrapped(|ui| self.project_library_toolbar(ui));
            theme::empty_state(
                ui,
                translations::text(locale, "Projects could not be loaded"),
                snapshot["error"].as_str().unwrap_or(translations::text(
                    locale,
                    "The Hub did not return the project inventory.",
                )),
            );
            if theme::primary_button(ui, translations::text(locale, "Try again")).clicked() {
                self.refresh(ctx);
            }
            return;
        }
        let Some(projects) = snapshot["projects"].as_array() else {
            ui.horizontal_wrapped(|ui| self.project_library_toolbar(ui));
            theme::empty_state(
                ui,
                translations::text(locale, "Project inventory unavailable"),
                translations::text(
                    locale,
                    "The response did not include a project list. Try loading it again.",
                ),
            );
            if theme::primary_button(ui, translations::text(locale, "Reload projects")).clicked() {
                self.refresh(ctx);
            }
            return;
        };
        let restore_row_id = egui::Id::unique(("restore_project_row", self.scope_id));
        let restore_target_id = egui::Id::unique(("project_row_return_target", self.scope_id));
        let status_stale =
            self.response_error.is_some() || records::preprocessing_status_stale(&snapshot);
        if snapshot["desktop_read_source"] == "local_registry_hub_unavailable" {
            ui.small(match locale {
                crate::settings::Locale::Czech => "Místní registr. Hub není dostupný, průběh není živý.",
                crate::settings::Locale::English => "Local registry. Hub is unavailable; progress is not live.",
            });
        }
        if !status_stale {
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique("registered_project_inventory"),
                    projects.clone(),
                );
            });
        }
        let running = projects
            .iter()
            .filter(|project| records::project_state(project) == "running")
            .count();
        let errors = projects
            .iter()
            .filter(|project| matches!(records::project_state(project), "error" | "missing" | "degraded" | "unavailable"))
            .count();
        let missing = projects
            .iter()
            .filter(|project| project_is_missing(project))
            .count();
        let missing_status_may_be_stale = projects.iter().any(|project| project_root_recovered(project, &mut folder_observations));
        let project_width = ui.available_width();
        let compact_header = project_width < 900.0;
        let compact = project_width < 360.0;
        let indexing = (snapshot["enabled"].as_bool(), snapshot["paused"].as_bool());
        let project_states_unknown = projects
            .iter()
            .any(|project| records::project_state(project) == "unknown");
        let project_count_label = if projects.len() == 1 {
            "{projects} project loaded"
        } else {
            "{projects} projects loaded"
        };
        let mut summary = translations::text(locale, project_count_label)
            .replace("{projects}", &projects.len().to_string());
        if status_stale {
            summary.push_str(" · ");
            summary.push_str(translations::text(locale, "Status counts unavailable"));
        } else {
            if running > 0
                || project_states_unknown
                || !matches!(
                    indexing,
                    (Some(false), _) | (Some(true), Some(true)) | (Some(true), Some(false))
                )
            {
                summary.push_str(" · ");
                summary.push_str(
                    &translations::text(locale, "Projects indexing in progress: {running}")
                        .replace("{running}", &running.to_string()),
                );
            }
            if errors > 0 {
                summary.push_str(" · ");
                summary.push_str(
                    &translations::text(locale, "{errors} need attention")
                        .replace("{errors}", &errors.to_string()),
                );
            }
            if project_states_unknown {
                summary.push_str(" · ");
                summary.push_str(translations::text(locale, "Some project statuses unknown"));
            }
        }
        if compact_header {
            ui.horizontal_wrapped(|ui| self.project_library_toolbar(ui));
        }
        ui.horizontal_wrapped(|ui| {
            if !compact_header {
                self.project_library_toolbar(ui);
            }
            self.project_inventory_summary(
                ui, locale, &summary, missing, compact, projects.len(), errors,
                status_stale, project_states_unknown, running, indexing,
            );
        });
        if !status_stale {
            // Keep coverage visible even when the compact toolbar hides its
            // general status summary. No refresh or additional request.
            if let Some(content) = project_content_summary(&snapshot, locale) {
                // Registration errors must remain visible even if no valid rows exist.
                if !projects.is_empty() && content.chars().count() > 100 {
                    if let Some(invalid) = snapshot["invalid_count"].as_u64().filter(|n| *n > 0) {
                        ui.colored_label(ui.visuals().warn_fg_color,
                            translations::text(locale, "Invalid registrations: {invalid}")
                                .replace("{invalid}", &invalid.to_string()));
                    }
                    let title = match locale {
                        crate::settings::Locale::Czech => "Přehled inventáře projektů",
                        crate::settings::Locale::English => "Project inventory breakdown",
                    };
                    egui::CollapsingHeader::new(title).id_salt("inventory-coverage").show(ui, |ui| {
                        for part in content.split(" · ") {
                            ui.small(part);
                        }
                    });
                } else {
                    ui.add(egui::Label::new(egui::RichText::new(content).size(12.0).color(theme::muted(ui))).wrap());
                }
            }
        }
        if !status_stale
            && !projects.is_empty()
            && indexing == (Some(true), Some(false))
            && snapshot["scheduler_background_allowed"].as_bool() == Some(false)
        {
            let message = match snapshot["cpu_background_allowed"].as_bool() {
                Some(true) => "Model-backed indexing is waiting for capacity. CPU indexing can continue.",
                Some(false) => "Background indexing is waiting for capacity. It resumes automatically.",
                None => "Model-backed indexing is waiting for capacity.",
            };
            ui.label(translations::text(locale, message));
        }
        if status_stale && missing == 0 {
            let refresh_in_flight = self.inventory_prefetch_pending()
                || self.operations.iter().any(|operation| {
                    operation.scope_id == self.scope_id && operation.label == "Projects"
                });
            if ui
                .add_enabled_ui(!refresh_in_flight, |ui| {
                    theme::quiet_button(ui, translations::text(locale, "Reload projects"))
                })
                .inner
                .clicked()
            {
                self.refresh(ctx);
            }
        }
        if projects.is_empty() {
            let (title, description) = empty_project_state(&snapshot, status_stale);
            theme::empty_state(
                ui, translations::text(locale, title), translations::text(locale, description),
            );
            if self.selected_indexing_actions().0
                && theme::primary_button(
                    ui,
                    translations::text(locale, "Register selected project"),
                )
                .on_hover_text(&self.repo)
                .clicked()
            {
                self.confirm(
                    translations::text(locale, "Register selected project"),
                    request(
                        "project",
                        json!({"root":self.repo, "action":"register", "confirmed":true}),
                    ),
                );
            }
            return;
        }
        ui.add_space(3.0);
        let previous = (
            self.filter.clone(),
            self.project_status_filter.clone(),
            self.project_sort.clone(),
            self.project_group_worktrees,
        );
        let mut search_has_focus = false;
        ui.horizontal_wrapped(|ui| {
            let search_label = translations::text(locale, "Find project");
            let label = (project_width >= 900.0).then(|| ui.label(search_label));
            // Give each filter group a larger gutter than its label/control gap.
            // Reserve those gutters from the search field to keep the same wrap point.
            let gutter = 6.0;
            let width = (project_width - if compact_header { 158.0 } else { 750.0 + gutter * 3.0 })
                .clamp(100.0, 420.0);
            let search = ui.add(
                egui::TextEdit::singleline(&mut self.filter)
                    .hint_text(if label.is_none() {
                        search_label
                    } else {
                        translations::text(locale, "Name, path or activity…")
                    })
                    .desired_width(width),
            );
            search_has_focus = search.has_focus();
            if let Some(label) = label {
                search.labelled_by(label.id);
            } else {
                search.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::TextInput, ui.is_enabled(), search_label)
                });
            }
            let mut status_control = |ui: &mut egui::Ui| {
                let label = ui.label(translations::text(locale, "Status"));
                egui::ComboBox::from_id_salt("project-status-filter")
                    .selected_text(project_filter_label(locale, &self.project_status_filter))
                    .show_ui(ui, |ui| {
                        for value in [
                            "all",
                            "running",
                            "waiting",
                            "queued",
                            "error",
                            "missing",
                            "paused",
                            "degraded",
                            "unavailable",
                            "ready",
                            "unknown",
                        ] {
                            ui.selectable_value(
                                &mut self.project_status_filter,
                                value.to_owned(),
                                project_filter_label(locale, value),
                            );
                        }
                    }).response.labelled_by(label.id);
            };
            let sort_choices = [
                ("priority", "Operational priority"),
                ("name", "Name"),
                ("progress", "Progress"),
                ("recent", "Recent activity"),
            ];
            let selected_sort = sort_choices.iter()
                .find(|(value, _)| *value == self.project_sort)
                .map_or("Operational priority", |(_, label)| *label);
            let mut sort_options = |ui: &mut egui::Ui| {
                for (value, label) in sort_choices {
                    ui.selectable_value(
                        &mut self.project_sort,
                        value.to_owned(),
                        translations::text(locale, label),
                    );
                }
            };
            let mut group_control = |ui: &mut egui::Ui| {
                ui.checkbox(
                    &mut self.project_group_worktrees,
                    translations::text(locale, "Group worktrees"),
                );
            };
            let sort_label = translations::text(locale, "Sort projects");
            if compact_header {
                ui.menu_button(translations::text(locale, "Filters & sort"), |ui| {
                    if compact {
                        ui.small(&summary);
                    }
                    status_control(ui);
                    ui.label(sort_label);
                    sort_options(ui);
                    ui.separator();
                    group_control(ui);
                });
            } else {
                ui.add_space(gutter);
                status_control(ui);
                ui.add_space(gutter);
                let label = ui.label(sort_label);
                egui::ComboBox::from_id_salt("project-sort")
                    .selected_text(translations::text(locale, selected_sort))
                    .show_ui(ui, sort_options).response.labelled_by(label.id);
                ui.add_space(gutter);
                group_control(ui);
            }
        });
        let filters_changed = previous
            != (
                self.filter.clone(),
                self.project_status_filter.clone(),
                self.project_sort.clone(),
                self.project_group_worktrees,
            );
        if filters_changed {
            self.project_page = 0;
        }
        let restore_pending = ctx.data(|data| data.get_temp::<bool>(restore_row_id).unwrap_or(false));
        let inventory_loading = self.inventory_prefetch_pending()
            || self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id && operation.label == "Projects"
            });
        let restore_requested = restore_pending && !inventory_loading && !filters_changed && !search_has_focus;
        let pending_target = restore_requested
            .then(|| ctx.data(|data| data.get_temp::<(String, String)>(restore_target_id)))
            .flatten();
        if restore_pending && filters_changed {
            ctx.data_mut(|data| {
                data.remove::<(String, String)>(restore_target_id);
                if !inventory_loading {
                    data.remove::<bool>(restore_row_id);
                }
            });
        } else if restore_pending && restore_requested {
            ctx.data_mut(|data| {
                data.remove::<bool>(restore_row_id);
                data.remove::<(String, String)>(restore_target_id);
            });
        }
        let query = self.filter.trim().to_lowercase();
        let visible_projects = projects
            .iter()
            .filter(|project| {
                self.project_status_filter == "all"
                    || (self.project_status_filter == "missing" && project_is_missing(project))
                    || (self.project_status_filter == "error"
                        && !status_stale
                        && records::project_state(project) == "error")
                    || (self.project_status_filter == "unknown"
                        && status_stale
                        && records::project_state(project) == "error")
                    || (self.project_status_filter != "error"
                        && records::project_state(project) == self.project_status_filter)
            })
            .cloned()
            .collect();
        let mut matching =
            records::group_project_rows(visible_projects, self.project_group_worktrees);
        matching.retain(|group| {
            if group.is_empty() {
                return false;
            }
            query.is_empty()
                || group.iter().any(|project| {
                    [
                        "project",
                        "root",
                        "git_common_dir",
                        "active_detail",
                        "phase",
                    ]
                    .iter()
                    .filter_map(|key| project[*key].as_str())
                    .any(|value| value.to_lowercase().contains(&query))
                })
        });
        records::sort_project_groups(&mut matching, &self.project_sort);
        let restore_target = pending_target.filter(|(target_root, action)| {
            matches!(action.as_str(), "Open project" | "Project knowledge")
                && projects
                    .iter()
                    .filter(|project| project["root"].as_str() == Some(target_root.as_str()))
                    .count()
                    == 1
                && self.can_navigate()
                && matching.iter().flatten().any(|project| {
                    project["root"].as_str() == Some(target_root.as_str())
                        && (!project_is_missing(project) || project_root_recovered(project, &mut folder_observations))
                })
        });
        if let Some((target_root, _)) = restore_target.as_ref() {
            if let Some(target_index) = matching.iter().position(|group| {
                group
                    .iter()
                    .any(|project| project["root"].as_str() == Some(target_root.as_str()))
            }) {
                self.project_page = target_index / PROJECT_PAGE_SIZE;
            }
        }
        let project_count: usize = matching.iter().map(Vec::len).sum();
        let group_count = matching.len();
        if group_count == 0 {
            ui.add_space(8.0);
            theme::empty_state(
                ui,
                translations::text(locale, "No matching projects"),
                translations::text(
                    locale,
                    "Try another name or path, or clear the current filters.",
                ),
            );
            if theme::quiet_button(ui, translations::text(locale, "Clear project filters"))
                .clicked()
            {
                self.filter.clear();
                self.project_status_filter = "all".into();
                self.project_page = 0;
            }
            return;
        }
        let page_count = group_count.saturating_sub(1) / PROJECT_PAGE_SIZE + 1;
        self.project_page = self.project_page.min(page_count - 1);
        // Render both navigation controls before resolving the range. The
        // caption and rows must follow the same page in the click frame.
        let page_range = if project_count != projects.len() || page_count > 1 {
            ui.horizontal_wrapped(|ui| {
                if page_count > 1 {
                    if ui
                        .add_enabled(
                            self.project_page > 0,
                            egui::Button::new(translations::text(locale, "Previous page")),
                        )
                        .clicked()
                    {
                        self.project_page -= 1;
                    }
                    if ui
                        .add_enabled(
                            self.project_page + 1 < page_count,
                            egui::Button::new(translations::text(locale, "Next page")),
                        )
                        .clicked()
                    {
                        self.project_page += 1;
                    }
                    ui.small(format!(
                        "{} {} {} {page_count}",
                        translations::text(locale, "Page"),
                        self.project_page + 1,
                        translations::text(locale, "of")
                    ));
                }
                let page_range =
                    records::project_page_range(group_count, self.project_page, PROJECT_PAGE_SIZE);
                ui.small(
                    translations::text(
                        locale,
                        if self.project_group_worktrees {
                            "Showing {start}–{end} of {count} matching repository groups"
                        } else {
                            "Showing {start}–{end} of {count} matching projects"
                        },
                    )
                    .replace("{start}", &(page_range.start + 1).to_string())
                    .replace("{end}", &page_range.end.to_string())
                    .replace("{count}", &group_count.to_string()),
                );
                page_range
            })
            .inner
        } else {
            records::project_page_range(group_count, self.project_page, PROJECT_PAGE_SIZE)
        };
        let previews = project_path_previews(projects);
        let page_groups = matching[page_range].to_vec();
        let page_projects = page_groups.into_iter().flatten().collect::<Vec<_>>();
        let (available_projects, missing_projects): (Vec<_>, Vec<_>) = page_projects
            .into_iter()
            .partition(|project| !project_is_missing(project));
        let mut page_groups =
            records::group_project_rows(available_projects, self.project_group_worktrees);
        let mut missing_groups =
            records::group_project_rows(missing_projects, self.project_group_worktrees);
        records::sort_project_groups(&mut page_groups, &self.project_sort);
        records::sort_project_groups(&mut missing_groups, &self.project_sort);
        ui.add_space(4.0);
        for group in &page_groups {
            render_project_group(
                self,
                ui,
                ctx,
                group,
                locale,
                &previews,
                &mut folder_observations,
                restore_target.as_ref(),
                !search_has_focus,
            );
        }
        let missing_count = missing_groups.iter().map(Vec::len).sum::<usize>();
        if missing_count > 0 {
            egui::CollapsingHeader::new(format!(
                "{} · {missing_count}",
                translations::text(locale, "Missing folders")
            ))
            .id_salt("missing-project-roots")
            .default_open(self.project_status_filter == "missing" || missing_count <= 3)
            .show(ui, |ui| {
                let refresh_in_flight = self.inventory_prefetch_pending()
                    || self.operations.iter().any(|operation| {
                        operation.scope_id == self.scope_id && operation.label == "Projects"
                    });
                ui.label(translations::text(
                    locale,
                    if refresh_in_flight {
                        "Loading your projects…"
                    } else if status_stale || missing_status_may_be_stale {
                        "Missing-folder status may be stale. Reload to check again, or choose another project."
                    } else {
                        "Registered folders are missing. Restore and reload them, or choose another project."
                    },
                ));
                let mut choose_another = false;
                let mut reload_projects = false;
                ui.horizontal_wrapped(|ui| {
                    choose_another = theme::primary_button(
                        ui,
                        translations::text(locale, "Choose another project"),
                    )
                    .clicked();
                    reload_projects = ui
                        .add_enabled_ui(!refresh_in_flight, |ui| {
                            theme::quiet_button(ui, translations::text(locale, "Reload projects"))
                        })
                        .inner
                        .clicked();
                });
                if choose_another {
                    self.select_registered_project();
                }
                if reload_projects {
                    self.refresh(ctx);
                }
                for group in &missing_groups {
                    render_project_group(
                        self,
                        ui,
                        ctx,
                        group,
                        locale,
                        &previews,
                        &mut folder_observations,
                        restore_target.as_ref(),
                        !search_has_focus,
                    );
                }
            });
        }
    }

    fn selected_indexing_actions(&self) -> (bool, bool) {
        if self.repo.trim().is_empty() || self.response_error.is_some() {
            return (false, false);
        }
        // Selection survives paging and filtering. Check the full inventory,
        // never the visible page or the previously cached picker rows.
        if let Some(snapshot) = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Projects") {
            let Some(projects) = snapshot["projects"].as_array() else {
                return (false, false);
            };
            if snapshot["success"] != true
                || snapshot.get("partial").is_some_and(|flag| flag != false)
                || snapshot.get("complete").is_some_and(|flag| flag != true)
                || snapshot.get("has_more").is_some_and(|flag| flag != false)
                || snapshot.get("total_projects").is_some_and(|n| n.as_u64() != Some(projects.len() as u64))
                || !snapshot["next_offset"].is_null()
                || snapshot.get("offset").is_some_and(|offset| offset.as_u64() != Some(0))
                || snapshot["desktop_read_source"] == "local_registry_hub_unavailable"
                || records::preprocessing_status_stale(snapshot)
            {
                return (false, false);
            }
            let mut selected = projects.iter().filter(|row| row["root"].as_str() == Some(self.repo.as_str()));
            if let Some(row) = selected.next() {
                let available = selected.next().is_none() && !project_is_missing(row);
                return (available, available);
            }
        }
        // A local folder can still be registered after unregistering it.
        (std::path::Path::new(&self.repo).is_dir(), false)
    }

    fn project_library_toolbar(&mut self, ui: &mut egui::Ui) {
        if theme::primary_button(ui, translations::text(self.locale, "Open folder…")).clicked() {
            self.choose_repository();
        }
        ui.menu_button(translations::text(self.locale, "Indexing controls"), |ui| {
            ui.set_max_width(440.0);
            ui.label(theme::title(
                translations::text(self.locale, "Selected project"),
                14.0,
            ));
            if self.repo.trim().is_empty() {
                ui.small(translations::text(
                    self.locale,
                    "Choose a project to use these actions.",
                ));
            } else {
                ui.add(egui::Label::new(egui::RichText::new(&self.repo).small()).wrap());
            }
            let (can_register, can_manage) = self.selected_indexing_actions();
            ui.add_enabled_ui(can_register || can_manage, |ui| {
                for (title, action) in [
                    ("Register", "register"),
                    ("Reindex", "refresh"),
                    ("Pause", "pause"),
                    ("Cancel indexing (keep cache)", "cancel"),
                    ("Resume", "resume"),
                    ("Unregister (keep data)", "unregister"),
                ] {
                    let title = translations::text(self.locale, title);
                    let enabled = if action == "register" { can_register } else { can_manage };
                    if ui.add_enabled(enabled, egui::Button::new(title)).clicked() {
                        self.confirm(
                            title,
                            request(
                                "project",
                                json!({"root":self.repo, "action":action, "confirmed":true}),
                            ),
                        );
                        ui.close();
                    }
                }
                if ui
                    .add_enabled(
                        can_manage,
                        egui::Button::new(translations::text(self.locale, "Unregister and purge project data")),
                    )
                    .clicked()
                {
                    self.confirm(
                        translations::text(
                            self.locale,
                            "Unregister and permanently purge selected project data",
                        ),
                        request(
                            "project",
                            json!({"root":self.repo, "action":"unregister", "purge_data":true, "confirmed":true}),
                        ),
                    );
                    ui.close();
                }
            });
            ui.separator();
            ui.label(theme::title(
                translations::text(self.locale, "All projects"),
                14.0,
            ));
            for (title, action) in [
                ("Pause all", "pause"),
                ("Resume all", "resume"),
                ("Recheck all inventories", "recheck_all"),
                ("Cleanup missing", "cleanup_deleted"),
            ] {
                let title = translations::text(self.locale, title);
                if ui.button(title).clicked() {
                    self.confirm(
                        title,
                        request(
                            "global_preprocess",
                            json!({"action":action, "confirmed":true}),
                        ),
                    );
                    ui.close();
                }
            }
        });
    }

    fn project_inventory_summary(
        &mut self,
        ui: &mut egui::Ui,
        locale: crate::settings::Locale,
        summary: &str,
        missing: usize,
        compact: bool,
        loaded: usize,
        errors: usize,
        status_stale: bool,
        project_states_unknown: bool,
        running: usize,
        indexing: (Option<bool>, Option<bool>),
    ) {
        let projects_empty = loaded == 0;
        if !compact || projects_empty {
            // Keep the full summary in accessibility and hover text. Only compress
            // confirmed counts; unknown and stale states need the explicit wording.
            if !status_stale && !project_states_unknown && running > 0 && errors > 0 {
                let labels = match locale {
                    crate::settings::Locale::Czech => ["Načteno", "Indexuje se", "K řešení"],
                    crate::settings::Locale::English => ["Loaded", "Indexing", "Attention"],
                };
                let colors = [ui.visuals().text_color(), theme::accent(ui), ui.visuals().warn_fg_color];
                let mut summary_text = egui::text::LayoutJob::default();
                for ((label, count), color) in labels.into_iter().zip([loaded, running, errors]).zip(colors) {
                    let spacing = if summary_text.text.is_empty() { 0.0 } else { 14.0 };
                    summary_text.append(&format!("{label}\u{a0}{count}"), spacing, egui::TextFormat {
                        font_id: egui::FontId::proportional(12.0),
                        color,
                        valign: egui::Align::Center,
                        ..Default::default()
                    });
                }
                ui.label(summary_text).on_hover_text(summary).widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Label, true, summary)
                });
            } else {
                ui.small(summary);
            }
        }
        if missing > 0
            && ui
                .selectable_label(
                    self.project_status_filter == "missing",
                    format!(
                        "{} {missing} {}",
                        translations::text(locale, "Show"),
                        missing_folder_count_label(locale, missing)
                    ),
                )
                .clicked()
        {
            self.project_status_filter = if self.project_status_filter == "missing" {
                "all".into()
            } else {
                "missing".into()
            };
            self.project_page = 0;
        }
        if status_stale {
            theme::badge(
                ui,
                translations::text(locale, "Global indexing status unknown"),
                theme::muted(ui),
            );
        } else if !compact || projects_empty || indexing != (Some(true), Some(false)) {
            let (label, color) = match indexing {
                (Some(false), _) => (
                    translations::text(locale, "Indexing disabled"),
                    theme::muted(ui),
                ),
                (Some(true), Some(true)) => (
                    translations::text(locale, "Indexing paused"),
                    ui.visuals().warn_fg_color,
                ),
                (Some(true), Some(false)) => (
                    if running == 0 && !project_states_unknown {
                        translations::text(locale, "Indexing idle")
                    } else {
                        translations::text(locale, "Indexing enabled")
                    },
                    theme::status_color(ui, Some(true)),
                ),
                _ => (
                    translations::text(locale, "Global indexing status unknown"),
                    theme::muted(ui),
                ),
            };
            theme::badge(ui, label, color);
        }
    }

    fn project_entry(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        project: &Value,
        previews: &BTreeMap<&str, String>,
        folder_observations: &mut BTreeMap<String, bool>,
        restore_target: Option<&(String, String)>,
        restore_focus: bool,
    ) {
        let root = project["root"].as_str().unwrap_or("").to_owned();
        if root.is_empty() {
            theme::empty_state(ui, translations::text(self.locale, "Project path unavailable"), translations::text(self.locale, "The Hub did not report this project's path. Reload the inventory before opening it."));
            return;
        }
        let name = project["project"]
            .as_str()
            .filter(|name| !name.is_empty())
            .unwrap_or(translations::text(self.locale, "Project"));
        let reported_state = records::project_state(project);
        let root_recovered = project_root_recovered(project, folder_observations);
        let status_stale = root_recovered
            || self.response_error.is_some()
            || self
                .snapshot
                .as_ref()
                .is_some_and(records::preprocessing_status_stale);
        let state = if status_stale { "stale" } else { reported_state };
        let phase = project["phase"]
            .as_str()
            .unwrap_or(translations::text(self.locale, "Phase not reported"));
        let overall_label = match self.locale {
            crate::settings::Locale::Czech => "Celkový postup",
            crate::settings::Locale::English => "Overall progress",
        };
        // A single project can report a stale checkpoint in a fresh inventory.
        // Keep its diagnostic explanation, but don't present old rates as live.
        let progress_stale = status_stale || reported_state == "stale";
        let progress = (!progress_stale
            && project["phase_progress_measured"].as_bool() == Some(true))
        .then(|| project["overall_progress_pct"].as_f64())
        .flatten()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        .filter(|_| state != "missing");
        let current_detail = (!status_stale)
            .then(|| records::project_current_detail(project))
            .flatten();
        let waiting_summary = current_detail
            .filter(|(label, _)| *label == "Waiting")
            .and_then(|(_, detail)| project_waiting_reason_summary(self.locale, detail));
        let recorded_status = self.snapshot.as_ref()
            .and_then(|snapshot| offline_project_recorded_status(snapshot, project, self.locale));
        let recorded_guidance = self.snapshot.as_ref()
            .and_then(|snapshot| offline_project_recorded_guidance(snapshot, project, self.locale));
        ui.push_id(&root, |ui| {
                let structured = ui.available_width() >= 720.0;
                let actions_inline = ui.available_width() >= 620.0;
                let measured = (state == "running").then(|| phase_counts(project)).flatten();
                let inventory = (!status_stale).then(|| project_passive_inventory_label(project, self.locale)).flatten();
                let same_inventory = measured.is_some_and(|(_, total)| {
                    passive_content_coverage(project).is_some_and(|(_, _, files, _)| files == Some(total))
                });
                let shared_count = inventory.as_deref().filter(|_| same_inventory);
                // Keep compact rows readable without forcing the expanded detail
                // panel, menus and metadata to inherit a zero-height gap.
                ui.spacing_mut().item_spacing.y = if progress.is_some() || inventory.is_some() { 4.0 } else { 2.0 };
                let full_root_id = ui.make_persistent_id("full_root");
                let locale = self.locale;
                let is_current = root == self.repo;
                let preview = previews.get(root.as_str()).map(String::as_str).unwrap_or(&root);
                let mut visible_progress = PreprocessingProgressVisible {
                    overall: progress.is_some(),
                    // Both layouts render measured counts in phase_summary.
                    phase: measured.is_some(),
                    phase_files: measured.is_some(),
                };
                let mut identity = |ui: &mut egui::Ui| {
                    if let Some(recorded) = &recorded_status {
                        ui.small(recorded.as_str());
                    }
                    if let Some(guidance) = recorded_guidance {
                        ui.small(guidance);
                    }
                    if structured {
                        ui.horizontal_wrapped(|ui| {
                            let label = if is_current {
                                format!("{}: {name}", translations::text(locale, "Current"))
                            } else {
                                name.to_owned()
                            };
                            let response = ui.label(theme::title(name, 19.0).color(
                                if is_current { theme::accent(ui) } else { ui.visuals().text_color() }
                            ));
                            response.widget_info(|| egui::WidgetInfo::labeled(
                                egui::Role::Label, ui.is_enabled(), label.clone(),
                            ));
                            let (status, _) = inventory_project_status_display(locale, state, project);
                            let width = ((status.chars().count() as f32 * 7.0) + 18.0).clamp(64.0, 150.0);
                            project_badge(ui, &status, project_status_color(ui, state), width);
                        });
                        let path = ui.add(egui::Label::new(
                            egui::RichText::new(preview).monospace().size(12.0).color(theme::muted(ui))
                        ).truncate()).on_hover_text(&root);
                        path.widget_info(|| egui::WidgetInfo::labeled(
                            egui::Role::Label, ui.is_enabled(),
                            format!("{}: {root}", translations::text(locale, "Project root")),
                        ));
                        if let Some((done, total)) = measured {
                            project_progress::phase_summary(ui, locale, project, done, total, shared_count);
                        } else if progress.is_some() {
                            let (phase_label, _) = preprocessing_phase_display(locale, phase);
                            ui.small(phase_label);
                            visible_progress.phase = true;
                        } else if let Some(reason) = waiting_summary {
                            let response = ui.add(egui::Label::new(egui::RichText::new(reason).size(12.0)
                                .color(theme::muted(ui))).wrap());
                            if let Some((_, detail)) = current_detail {
                                response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::Role::Label, ui.is_enabled(), format!("{reason}: {detail}"),
                                ));
                                response.on_hover_text(detail);
                            }
                        }
                        return;
                    }
                    ui.horizontal_wrapped(|ui| {
                        let identity_width = ui.available_width();
                        // Keep identity columns fixed across wide inventory rows. The compact
                        // layout below keeps its existing wrapping behavior on narrow windows.
                        let aligned_columns = identity_width >= 560.0;
                        let name_width = if aligned_columns {
                            if identity_width >= 850.0 { 150.0 } else if identity_width >= 700.0 { 125.0 } else { 100.0 }
                        } else if identity_width < 340.0 {
                            (identity_width * 0.26).clamp(64.0, 90.0)
                        } else {
                            (identity_width * 0.28).clamp(110.0, 150.0)
                        };
                        let name_response = if is_current {
                            let accent = theme::accent(ui);
                            let (rect, _) = ui.allocate_exact_size(
                                egui::vec2(name_width, 22.0), egui::Sense::hover(),
                            );
                            {
                                let mut child = ui.new_child(egui::UiBuilder::new().max_rect(rect)
                                    .layout(egui::Layout::left_to_right(egui::Align::Center)));
                                let ui = &mut child;
                                    ui.spacing_mut().item_spacing.x = 4.0;
                                    let (marker, _) = ui.allocate_exact_size(
                                        egui::vec2(3.0, 14.0),
                                        egui::Sense::hover(),
                                    );
                                    ui.painter().rect_filled(marker, 1.5, accent);
                                    ui.add_sized(
                                        egui::vec2((name_width - 7.0).max(0.0), 22.0),
                                        egui::Label::new(theme::title(name, 15.0).color(accent))
                                            .truncate(),
                                    )
                            }
                        } else {
                            let (rect, _) = ui.allocate_exact_size(
                                egui::vec2(name_width, 22.0), egui::Sense::hover(),
                            );
                            ui.scope_builder(
                                egui::UiBuilder::new().max_rect(rect)
                                    .layout(egui::Layout::left_to_right(egui::Align::Center)),
                                |ui| {
                                    ui.add(egui::Label::new(theme::title(name, 15.0)).truncate())
                                },
                            )
                            .inner
                        };
                        let accessible_name = if is_current {
                            format!("{}: {name}", translations::text(locale, "Current"))
                        } else {
                            name.to_owned()
                        };
                        name_response
                            .on_hover_text(name)
                            .widget_info(|| egui::WidgetInfo::labeled(
                                egui::Role::Label,
                                ui.is_enabled(),
                                accessible_name.clone(),
                            ));
                        let expanded = ui.data_mut(|d| d.get_temp::<bool>(full_root_id).unwrap_or(false));
                        let path = if expanded { root.as_str() } else { preview };
                        let (status_label, _) = inventory_project_status_display(locale, state, project);
                        let compact_progress = if actions_inline && !aligned_columns {
                            progress.map(|progress| {
                                let (phase_label, detail) =
                                    preprocessing_phase_display(locale, phase);
                                let percent = progress.floor() as u32;
                                let visible = format!("{status_label} · {percent}%");
                                let accessible = format!("{status_label} · {phase_label} · {overall_label}: {percent}%");
                                let hover = phase_files(project)
                                    .map(|files| format!("{accessible} · {files}"))
                                    .unwrap_or_else(|| detail.unwrap_or(accessible.clone()));
                                let hover = current_detail
                                    .filter(|(label, _)| *label == "Waiting")
                                    .map(|(_, reason)| format!("{hover}\n{reason}"))
                                    .unwrap_or(hover);
                                (visible, accessible, hover)
                            })
                        } else {
                            None
                        };
                        let display_status_label = compact_progress
                            .as_ref()
                            .map(|(visible, _, _)| visible.as_str())
                            .unwrap_or(&status_label);
                        let status_width = if aligned_columns {
                            112.0
                        } else {
                            ((display_status_label.chars().count() as f32 * 7.0) + 18.0)
                                .clamp(64.0, 130.0)
                        };
                        let base_gaps = ui.spacing().item_spacing.x * 3.0;
                        let path_without_reason = identity_width - name_width - status_width - base_gaps;
                        let visible_waiting_summary = waiting_summary
                            .filter(|_| path_without_reason >= 280.0);
                        let trailing_width = if aligned_columns {
                            184.0
                        } else if visible_waiting_summary.is_some() {
                            124.0
                        } else {
                            0.0
                        };
                        let gaps = base_gaps
                            + if visible_waiting_summary.is_some() && !aligned_columns {
                                ui.spacing().item_spacing.x
                            } else {
                                0.0
                            };
                        let path_width = if aligned_columns {
                            if identity_width >= 850.0 { 280.0 } else if identity_width >= 700.0 { 240.0 } else { 136.0 }
                        } else {
                            (identity_width - name_width - status_width - trailing_width - gaps)
                                .max(48.0)
                        };
                        let shortened = preview != root;
                        let path_label = egui::Label::new(
                            egui::RichText::new(path)
                                .monospace()
                                .size(12.0)
                                .color(theme::muted(ui)),
                        )
                        .truncate();
                        let (path_rect, _) = ui.allocate_exact_size(
                            egui::vec2(path_width, 20.0), egui::Sense::hover(),
                        );
                        let response = {
                            let mut child = ui.new_child(egui::UiBuilder::new().max_rect(path_rect)
                                .layout(egui::Layout::left_to_right(egui::Align::Center)));
                            child.add(if shortened {
                                path_label.sense(egui::Sense::click())
                            } else {
                                path_label
                            })
                        }.on_hover_text(&root);
                        if shortened && response.clicked() {
                            ui.data_mut(|d| d.insert_temp(full_root_id, !expanded));
                        }
                        response.widget_info(|| egui::WidgetInfo::labeled(
                            if shortened { egui::Role::Button } else { egui::Role::Label },
                            ui.is_enabled(),
                            format!("{}: {root}", translations::text(locale, "Project root")),
                        ));
                        let (_, detail) = inventory_project_status_display(locale, state, project);
                        let badge = project_badge(
                            ui,
                            display_status_label,
                            project_status_color(ui, state),
                            status_width,
                        );
                        if let Some((_, accessible, hover)) = compact_progress.as_ref() {
                            badge.widget_info(|| egui::WidgetInfo::labeled(
                                egui::Role::Label,
                                ui.is_enabled(),
                                accessible.clone(),
                            ));
                            badge.on_hover_text(hover.clone());
                        } else if let Some(("Waiting", detail)) = current_detail {
                            badge.on_hover_text(detail);
                        } else if let Some(detail) = detail {
                            badge.on_hover_text(detail);
                        } else if root_recovered {
                            badge.on_hover_text(translations::text(
                                locale,
                                "Folder was last reported missing. Refresh projects to check again.",
                            ));
                        }
                        if aligned_columns {
                            ui.allocate_ui_with_layout(
                                egui::vec2(trailing_width, 20.0),
                                egui::Layout::left_to_right(egui::Align::Center),
                                |ui| {
                                    if let Some(reason) = visible_waiting_summary {
                                        let detail = current_detail
                                            .map(|(_, detail)| detail)
                                            .unwrap_or(reason);
                                        let response = ui.add_sized(
                                            egui::vec2(trailing_width, 18.0),
                                            egui::Label::new(
                                                egui::RichText::new(reason)
                                                    .size(12.0)
                                                    .color(theme::muted(ui)),
                                            )
                                            .truncate(),
                                        )
                                        .on_hover_text(detail);
                                        response.widget_info(|| egui::WidgetInfo::labeled(
                                            egui::Role::Label,
                                            ui.is_enabled(),
                                            format!("{reason}: {detail}"),
                                        ));
                                    } else if let Some(progress) = progress {
                                        let (phase_label, detail) =
                                            preprocessing_phase_display(locale, phase);
                                        let percent = progress.floor() as u32;
                                        let accessible = format!("{phase_label} · {percent}%");
                                        let hover = phase_files(project)
                                            .map(|files| format!("{accessible} · {files}"))
                                            .unwrap_or_else(|| detail.unwrap_or(accessible.clone()));
                                        let response = ui.label(
                                            egui::RichText::new(format!("{percent}%")).strong(),
                                        );
                                        response.widget_info(|| egui::WidgetInfo::labeled(
                                            egui::Role::Label,
                                            ui.is_enabled(),
                                            accessible.clone(),
                                        ));
                                        response.on_hover_text(hover);
                                        let color = project_status_color(ui, state);
                                        theme::progress_track(ui, progress as f32 / 100.0, 72.0, color);
                                    } else if state == "running" {
                                        let (label, _) =
                                            preprocessing_phase_display(locale, phase);
                                        let count = phase_files(project);
                                        let detail = count.as_ref()
                                            .map(|count| format!("{label} · {count}"))
                                            .unwrap_or(label);
                                        ui.label(detail);
                                        visible_progress.phase = true;
                                        visible_progress.phase_files = count.is_some();
                                    }
                                },
                            );
                        } else if trailing_width > 0.0 {
                            if let Some(reason) = visible_waiting_summary {
                                let detail = current_detail.map(|(_, detail)| detail).unwrap_or(reason);
                                let reason_response = ui.add_sized(
                                    egui::vec2(trailing_width, 18.0),
                                    egui::Label::new(
                                        egui::RichText::new(reason).size(12.0).color(theme::muted(ui)),
                                    )
                                    .truncate(),
                                )
                                .on_hover_text(detail);
                                reason_response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::Role::Label,
                                    ui.is_enabled(),
                                    format!("{reason}: {detail}"),
                                ));
                            }
                        }
                        if !status_stale && project["paused"] == true && state != "paused" {
                            let label = translations::text(locale, "Paused");
                            let width = ((label.chars().count() as f32 * 7.0) + 18.0)
                                .clamp(64.0, 130.0);
                            project_badge(
                                ui,
                                label,
                                ui.visuals().warn_fg_color,
                                width,
                            );
                        }
                        if !status_stale && project["waiting"] == true && state != "waiting" {
                            let label = translations::text(locale, "Waiting");
                            let width = ((label.chars().count() as f32 * 7.0) + 18.0)
                                .clamp(64.0, 130.0);
                            project_badge(
                                ui,
                                label,
                                ui.visuals().warn_fg_color,
                                width,
                            );
                        }
                        if !aligned_columns && !(actions_inline && progress.is_some()) {
                            if let Some(progress) = progress {
                                let (phase_label, detail) =
                                    preprocessing_phase_display(locale, phase);
                                let phase_response = ui.label(
                                    egui::RichText::new(format!(
                                        "{phase_label} · {overall_label}: {}%",
                                        progress.floor() as u32
                                    ))
                                    .strong(),
                                );
                                visible_progress.phase = true;
                                if let Some(detail) = detail {
                                    phase_response.on_hover_text(detail);
                                }
                                if ui.available_size_before_wrap().x >= 78.0 {
                                    let color = project_status_color(ui, state);
                                    theme::progress_track(ui, progress as f32 / 100.0, 72.0, color);
                                }
                            } else if state == "running" && measured.is_none() {
                                let (label, _) = preprocessing_phase_display(locale, phase);
                                visible_progress.phase = true;
                                if project["phase"].as_str().is_some() {
                                    ui.small(label);
                                } else {
                                    ui.small(translations::text(locale, "Phase not reported"));
                                }
                            }
                        }
                    });
                };
                if actions_inline {
                    ui.horizontal_top(|ui| {
                        let ring = progress.filter(|_| structured).map(|p| p.floor());
                        let gap = ui.spacing().item_spacing.x;
                        let action_width = if ring.is_some() && ui.available_width() >= 840.0 { 350.0 } else { 318.0 };
                        let ring_width = if ring.is_some() { 158.0 + gap } else { 0.0 };
                        let space = ui.available_width() - action_width - gap - ring_width;
                        ui.allocate_ui_with_layout(
                            egui::vec2(space, 0.0),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| {
                                ui.set_width(space);
                                identity(ui);
                            },
                        );
                        if let Some(percent) = ring {
                            ui.allocate_ui_with_layout(egui::vec2(158.0, 48.0),
                                egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                ui.set_width(158.0);
                                let color = project_status_color(ui, state);
                                let (ring, response) = ui.allocate_exact_size(egui::vec2(48.0, 48.0), egui::Sense::hover());
                                let center = ring.center();
                                ui.painter().circle_stroke(center, 20.0, egui::Stroke::new(
                                    5.0, ui.visuals().widgets.noninteractive.bg_stroke.color));
                                if percent > 0.0 {
                                    let points = (0..=64).map(|i| {
                                        let angle = std::f32::consts::TAU * (i as f32 / 64.0 * percent as f32 / 100.0 - 0.25);
                                        center + egui::vec2(angle.cos(), angle.sin()) * 20.0
                                    }).collect();
                                    ui.painter().add(egui::Shape::line(points, egui::Stroke::new(5.0, color)));
                                }
                                response.widget_info(|| egui::WidgetInfo::labeled(
                                    egui::accesskit::Role::ProgressIndicator, true,
                                    format!("{overall_label}: {percent:.0}%")));
                                ui.vertical(|ui| {
                                    ui.small(overall_label);
                                    ui.label(theme::title(format!("{percent:.0}%"), 19.0).color(color));
                                });
                            });
                        }
                        self.project_entry_actions(
                            ui, ctx, project, name, &root, folder_observations, restore_target, restore_focus,
                        );
                    });
                } else {
                    identity(ui);
                    self.project_entry_actions(
                        ui, ctx, project, name, &root, folder_observations, restore_target, restore_focus,
                    );
                }
                if !structured {
                    if let Some((done, total)) = measured {
                        project_progress::phase_summary(ui, locale, project, done, total, shared_count);
                    }
                }
                if ui.data_mut(|d| d.get_temp::<bool>(full_root_id).unwrap_or(false)) {
                    ui.small(&root).on_hover_text(&root);
                }
                let live_progress = project_live_preprocessing_summary(
                    project, locale, status_stale, visible_progress,
                );
                if let Some(summary) = &live_progress {
                    ui.add_space(2.0);
                    ui.add(egui::Label::new(egui::RichText::new(summary.as_str()).size(12.0)).wrap());
                }
                if !status_stale {
                    if let Some(inventory) = inventory.filter(|_| !same_inventory) {
                        let unavailable = translations::text(locale, "Recorded inventory unavailable");
                        let caption = if measured.is_some() && inventory == unavailable {
                            match locale {
                                crate::settings::Locale::Czech => "Počty platí pro tuto fázi. Celkový inventář není znám.",
                                crate::settings::Locale::English => "Counts apply to this phase. The full inventory is unknown.",
                            }
                        } else {
                            inventory.as_str()
                        };
                        ui.add(egui::Label::new(egui::RichText::new(caption).size(12.0).color(theme::muted(ui))).wrap());
                    }
                    if project["paused"] == true && project["step_activity"]["state"] == "executing" {
                        ui.small(translations::text(self.locale,
                            "Finishing the current checkpoint. No new work will be scheduled."));
                    }
                    if let Some(message) = project_preprocessing_route_guidance(self.locale, project) {
                        ui.small(message);
                    }
                    // Waiting rows suppress the generic detail line, but can
                    // still carry a specific, actionable indexing failure.
                    if current_detail.is_none_or(|(label, _)| label != "Last indexing error") {
                        if let Some(message) = project["error_code"].as_str()
                            .and_then(|code| project_index_error_explanation_for_project(self.locale, code, project)) {
                            ui.small(message);
                        }
                    }
                    let recovery = project_inventory_recovery_guidance(project).or_else(|| {
                        match project["recovery_action"].as_str() {
                            Some("preprocess_resume") => Some("Fix the cause, then use Resume to retry preprocessing."),
                            Some("wait_for_retry") => Some("Preprocessing will retry automatically."),
                            Some("inspect_unknown_outcome") => Some("Previous outcome is unknown. Inspect diagnostics before retrying."),
                            Some("inspect_cleanup_pending") => Some("Project cleanup is incomplete. Inspect cleanup diagnostics before retrying removal."),
                            Some("restore_project_access") => Some("Restore project access, then reload projects."),
                            Some("preprocess_refresh") => Some("Index inventory is incomplete. Use Indexing controls > Reindex to rebuild missing data."),
                            _ => None,
                        }
                    });
                    if let Some(message) = recovery {
                        ui.small(translations::text(self.locale, message));
                    }
                    if let Some(summary) = project_card_failure_summary(project, self.locale) {
                        ui.small(summary);
                    }
                    if let Some((label, detail)) = current_detail.filter(|(label, _)| {
                        *label != "Waiting" && !(live_progress.is_some() && label.is_empty())
                    }) {
                        let text = if label == "Last indexing error" {
                            project_index_error_explanation_for_project(self.locale, detail, project)
                                .map(|message| format!("{}: {message}", translations::text(self.locale, label)))
                                .unwrap_or_else(|| format!("{}: {detail}", translations::text(self.locale, label)))
                        } else if label.is_empty() {
                            phase_message(self.locale, detail)
                        } else {
                            format!("{}: {detail}", translations::text(self.locale, label))
                        };
                        let color = match label {
                            "Waiting" => ui.visuals().warn_fg_color,
                            "Last indexing error" => ui.visuals().error_fg_color,
                            _ => theme::muted(ui),
                        };
                        let color = if label == "Waiting" {
                            theme::muted(ui)
                        } else {
                            color
                        };
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(text).size(12.0).color(color),
                            )
                            .wrap(),
                        );
                    }
                }
                if progress.is_some() || measured.is_some() {
                    ui.add_space(3.0);
                }
                egui::CollapsingHeader::new(translations::text(locale, "Preprocessing details"))
                    .id_salt(("preprocessing-details", &root))
                    .default_open(root == self.repo)
                    .show(ui, |ui| self.project_preprocessing_details(
                        ui, ctx, project, &root, status_stale, live_progress.is_some() && !status_stale,
                    ));
                ui.add_space(2.0);
        });
    }

    fn project_preprocessing_details(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        project: &Value,
        root: &str,
        status_stale: bool,
        live_summary_visible: bool,
    ) {
        if status_stale {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(self.locale, "Indexing status stale"),
            );
        }
        ui.add(
            egui::Label::new(format!(
                "{}: {root}",
                translations::text(self.locale, "Project root")
            ))
            .wrap(),
        );
        if live_summary_visible {
            // The producer's free-form detail can repeat the visible phase
            // and counts, but may also carry diagnostic context.
            if let Some(("", detail)) = records::project_current_detail(project) {
                ui.add(egui::Label::new(format!(
                    "{}: {detail}", translations::text(self.locale, "Reported phase detail"),
                )).wrap());
            }
        } else {
            if let Some(phase) = project["phase"].as_str() {
                let (label, _) = preprocessing_phase_display(self.locale, phase);
                if let Some(count) = (!status_stale).then(|| phase_files(project)).flatten() {
                    ui.label(format!("{label} · {count}"));
                } else {
                    ui.label(label);
                }
            }
            if !status_stale {
                if let Some(position) = preprocessing_phase_position(project, self.locale) {
                    ui.small(position);
                }
                if let Some(step) = preprocessing_step_detail(project, self.locale, false) {
                    ui.add(egui::Label::new(step).wrap());
                }
            }
        }
        for (label, key) in [
            ("Files", "files"),
            ("File summaries", "file_cards"),
            ("Hashed files", "hashed_files"),
            ("Files in document search (RAG)", "rag_indexed_files"),
            ("Files with indexed code symbols", "code_index_files"),
            ("Search chunks", "rag_chunks"),
            ("Speed", "speed_str"),
            ("Time remaining", "eta_str"),
            ("Progress age (seconds)", "progress_age_seconds"),
            ("Last completed (timestamp)", "last_complete_at"),
        ] {
            if live_summary_visible && matches!(key, "speed_str" | "eta_str") {
                continue;
            }
            let value = if project[key].is_null()
                || (status_stale && matches!(key, "speed_str" | "eta_str" | "progress_age_seconds")) {
                translations::text(self.locale, "Not reported").into()
            } else {
                records::display(&project[key])
            };
            ui.add(
                egui::Label::new(format!(
                    "{}: {value}",
                    translations::text(self.locale, label)
                ))
                .wrap(),
            );
        }
        ui.separator();
        let locale = self.locale;
        let note = translations::text(locale, "Counts describe stored workspace chunks, not live retrieval.");
        let vector_request = request("preprocess_vector_coverage", json!({"root":root}));
        let (vector_key, _) = request_operation_key(&vector_request);
        let vector_pending = self.operation_conflicts_in_scope(&vector_key, false, root);
        let vector_available = !status_stale && !project_is_missing(project);
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(vector_available && !vector_pending,
                egui::Button::new(translations::text(locale, "Measure stored vectors")))
                .on_hover_text(note).clicked() {
                self.submit(ctx, translations::text(locale, "Measure stored vectors").into(), vector_request);
            }
            if let Some(branch) = project["branch"].as_str().filter(|v| !v.is_empty()) {
                ui.small(format!("{}: {branch}", translations::text(locale, "Branch")));
            }
            if project["is_worktree"] == true {
                theme::badge(ui, translations::text(locale, "Worktree"), theme::series_color(ui, 2));
            }
        });
        if !vector_available {
            ui.small(translations::text(locale, "Reload the project inventory before measuring stored vectors."));
        }
        if vector_pending {
            ui.small(translations::text(locale, "Measuring stored vector coverage…"));
        }
        if let Some(receipt) = self.project_vector_coverage.get(root)
            .filter(|receipt| receipt.scope_id == self.scope_id) {
            let mut fence = json!({});
            self.fence_project_registry_read("Projects", receipt.request_id, &mut fence);
            if fence["registry_invalidated"] == true {
                ui.small(translations::text(locale, "Project registration changed. Measure stored vectors again."));
            } else {
                let latest_known = stored_vector_counts(&receipt.measurement).is_some();
                if !vector_pending && !latest_known {
                    ui.small(translations::text(locale, "Stored vector coverage unknown"));
                }
                let historical = receipt.last_verified.as_ref().and_then(|(read_id, value)| {
                    let mut fence = json!({});
                    self.fence_project_registry_read("Projects", *read_id, &mut fence);
                    (fence["registry_invalidated"] != true).then_some(value)
                });
                if let Some((vectors, empty)) = historical.and_then(stored_vector_counts) {
                    let previous_only = vector_pending || !latest_known || !vector_available;
                    ui.strong(translations::text(locale, if previous_only {
                        "Previous verified workspace measurement"
                    } else { "Last workspace measurement" }));
                    let parts = [
                        (translations::text(locale, "With vectors"), vectors, theme::accent(ui)),
                        (translations::text(locale, "Empty vectors"), empty, theme::series_color(ui, 2)),
                    ];
                    if vectors == 0 && empty == 0 {
                        ui.small(format!("{}: 0  ·  {}: 0", parts[0].0, parts[1].0));
                    } else {
                        theme::distribution(ui, &parts, false);
                    }
                    ui.small(note);
                }
            }
        }
        ui.separator();
        ui.strong(translations::text(locale, "Cached business logic progress"));
        ui.small(translations::text(locale, "Stored project-card metadata only. Current source freshness was not checked."));
        let business_request = request("preprocess_business_progress", json!({"root":root}));
        let (business_key, _) = request_operation_key(&business_request);
        let business_pending = self.operation_conflicts_in_scope(&business_key, false, root);
        let business_available = !status_stale && !project_is_missing(project);
        if ui.add_enabled(business_available && !business_pending,
            egui::Button::new(translations::text(locale, "Read cached business progress"))).clicked() {
            self.submit(ctx, "Read cached business progress".into(), business_request);
        }
        let receipt = self.project_business_progress.get(root)
            .filter(|(scope, view, _, _)| *scope == self.scope_id && *view == self.view_id);
        if !business_available {
            ui.small(translations::text(locale, "Reload the project inventory before reading cached business progress."));
        } else if business_pending {
            ui.small(translations::text(locale, "Reading cached business progress…"));
        } else if let Some((_, _, read_id, progress)) = receipt {
            let mut fence = json!({});
            self.fence_project_registry_read("Projects", *read_id, &mut fence);
            if fence["registry_invalidated"] == true {
                ui.small(translations::text(locale, "Project registration changed. Read cached business progress again."));
            } else {
                let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                    .ok().map(|duration| duration.as_secs_f64());
                for line in project_business_progress_lines(locale, progress.as_ref(), now) {
                    ui.add(egui::Label::new(line).wrap());
                }
            }
        } else {
            ui.small(translations::text(locale, "Cached business progress not loaded."));
        }
        let directory = translations::text(locale, "Repository directory");
        egui::CollapsingHeader::new(directory)
            .id_salt(("repository-paths", root))
            .show(ui, |ui| {
                ui.add(egui::Label::new(format!("{}: {root}", translations::text(locale, "Project root"))).wrap());
                if let Some(path) = project["git_common_dir"].as_str().filter(|s| !s.is_empty()) {
                    ui.add(egui::Label::new(format!("{directory}: {path}")).wrap());
                }
            });
        if let Some(indexes) = project["external_indexes"].as_object() {
            for (index, item) in indexes {
                let (status, detail) = item["status"]
                    .as_str()
                    .map(|state| project_status_display(self.locale, state))
                    .unwrap_or_else(|| {
                        (
                            translations::text(self.locale, "Not reported")
                                .into(),
                            None,
                        )
                    });
                let response = ui.label(format!("{index}: {status}"));
                if let Some(detail) = detail {
                    response.on_hover_text(detail);
                }
            }
        }
    }

    fn project_entry_actions(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        project: &Value,
        name: &str,
        root: &str,
        folder_observations: &mut BTreeMap<String, bool>,
        restore_target: Option<&(String, String)>,
        restore_focus: bool,
    ) {
        let compact = ui.available_width() < 340.0;
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.y = 6.0;
            let root_recovered = project_root_recovered(project, folder_observations);
            let status_stale = root_recovered
                || self.response_error.is_some()
                || self
                    .snapshot
                    .as_ref()
                    .is_some_and(records::preprocessing_status_stale);
            let available = if status_stale {
                project_folder_available(folder_observations, root)
            } else {
                !project_is_missing(project) || root_recovered
            };
            let root_hint = if root_recovered {
                format!(
                    "{root}\n{}",
                    translations::text(
                        self.locale,
                        "Folder was last reported missing. Refresh projects to check again.",
                    )
                )
            } else {
                root.to_owned()
            };
            let can_select = available && self.can_navigate();
            let response = ui
                .add_enabled_ui(can_select, |ui| {
                    theme::quiet_button(ui, translations::text(self.locale, "Open project"))
                })
                .inner
                .on_hover_text(&root_hint)
                .on_disabled_hover_text(translations::text(
                    self.locale,
                    if available {
                        "Resolve the open prompt before switching projects."
                    } else if status_stale {
                        if project_is_missing(project) {
                            "Folder was last reported missing. Refresh projects to check again."
                        } else {
                            "Indexing status stale"
                        }
                    } else {
                        "This registered folder is missing."
                    },
                ));
            response.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    can_select,
                    format!(
                        "{}: {name} — {root}",
                        translations::text(self.locale, "Open project")
                    ),
                )
            });
            if can_select
                && restore_focus
                && restore_target.is_some_and(|(target_root, action)| {
                    target_root == root && action == "Open project"
                })
            {
                response.scroll_to_me(Some(egui::Align::Center));
                response.request_focus();
            }
            if response.clicked() {
                self.open_project_view(ctx, root.to_owned(), "Overview");
                if self.current() != "Projects" {
                    ctx.data_mut(|data| {
                        data.insert_temp(
                            egui::Id::unique(("project_row_return_target", self.scope_id)),
                            (root.to_owned(), "Open project".to_owned()),
                        );
                    });
                }
            }
            let can_open_knowledge = available && self.can_navigate();
            let knowledge_label = translations::text(self.locale, "Project knowledge");
            let knowledge_button = if compact {
                translations::text(self.locale, "Knowledge")
            } else {
                knowledge_label
            };
            let knowledge = ui
                .add_enabled(
                    can_open_knowledge,
                    egui::Button::new(knowledge_button).frame(false),
                )
                .on_hover_text(&root_hint)
                .on_disabled_hover_text(translations::text(
                    self.locale,
                    if available {
                        "Resolve the open prompt before switching projects."
                    } else if status_stale && project_is_missing(project) {
                        "Folder was last reported missing. Refresh projects to check again."
                    } else if status_stale {
                        "Indexing status stale"
                    } else {
                        "This registered folder is missing."
                    },
                ));
            knowledge.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    can_open_knowledge,
                    format!("{knowledge_label}: {name} — {root}"),
                )
            });
            if can_open_knowledge
                && restore_focus
                && restore_target.is_some_and(|(target_root, action)| {
                    target_root == root && action == "Project knowledge"
                })
            {
                knowledge.scroll_to_me(Some(egui::Align::Center));
                knowledge.request_focus();
            }
            if knowledge.clicked() {
                self.open_project_view(ctx, root.to_owned(), "Knowledge");
                if self.current() != "Projects" {
                    ctx.data_mut(|data| {
                        data.insert_temp(
                            egui::Id::unique(("project_row_return_target", self.scope_id)),
                            (root.to_owned(), "Project knowledge".to_owned()),
                        );
                    });
                }
            }
            ui.menu_button(translations::text(self.locale, "More"), |ui| {
                for (label, target) in [
                    ("Settings", "Project config"),
                    ("Plans", "Plans"),
                    ("Tasks", "Tasks"),
                    ("Results", "Run history"),
                    ("Memory", "Memory"),
                    ("Incidents", "Incidents"),
                    ("Worktrees", "Worktrees"),
                    ("Endpoint analytics", "Endpoint analytics"),
                ] {
                    if ui
                        .add_enabled(
                            can_select,
                            egui::Button::new(translations::text(self.locale, label)),
                        )
                        .on_disabled_hover_text(translations::text(
                            self.locale,
                            if available {
                                "Resolve the open prompt before switching projects."
                            } else if status_stale && project_is_missing(project) {
                                "Folder was last reported missing. Refresh projects to check again."
                            } else if status_stale {
                                "Indexing status stale"
                            } else {
                                "This registered folder is missing."
                            },
                        ))
                        .clicked()
                    {
                        self.open_project_view(ctx, root.into(), target);
                        ui.close();
                    }
                }
            });
        });
    }

    fn project_config_actions(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, baseline: &Value) {
        let patch = project_config_update_patch(
            baseline,
            &self.project_config_exclude_paths,
            &self.project_config_force_include_paths,
            &self.project_config_model_profile,
            &self.project_config_skip_phases,
            &self.project_config_text_extensions,
            &self.project_config_binary_extensions,
            self.project_config_max_file_size_enabled,
            self.project_config_max_file_size_bytes,
            &self.project_config_entry_points,
            &self.project_config_pinned_context,
        );
        let dirty = !patch.as_object().is_some_and(serde_json::Map::is_empty);
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled_ui(
                    dirty && !self.project_config_revision.is_empty() && self.can_edit_context(),
                    |ui| {
                        theme::primary_button(
                            ui,
                            translations::text(self.locale, "Save project settings"),
                        )
                    },
                )
                .inner
                .clicked()
            {
                self.confirm(
                    &format!(
                        "{}: {}",
                        translations::text(self.locale, "Update .local-ai.toml"),
                        self.repo
                    ),
                    project_config_update_request(&self.repo, &self.project_config_revision, patch),
                );
            }
            ui.small(if dirty {
                translations::text(self.locale, "Unsaved changes")
            } else {
                translations::text(self.locale, "No changes to save")
            });
            if dirty
                && theme::quiet_button(
                    ui,
                    translations::text(self.locale, "Discard changes and reload"),
                )
                .clicked()
            {
                self.project_config_baseline = None;
                self.project_config_revision.clear();
                self.refresh(ctx);
            }
        });
        if self.project_config_revision.is_empty() && dirty {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Your edits are kept, but the saved revision could not be confirmed. Review or copy them before reloading."));
        }
        ui.small(translations::text(
            self.locale,
            "Saving opens a review of the changed settings.",
        ));
        ui.add_space(5.0);
    }

    fn project_rag_route(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let (project, device_inventory) = self.snapshot.as_ref().filter(|v| self.snapshot_view == "Project config"
            && v["root"].as_str() == Some(self.repo.as_str())).map(|v|
            (v["rag_route_project"].clone(), v["rag_route_devices"].clone())).unwrap_or((Value::Null, Value::Null));
        let route = &project["route"];
        let ready = project["available"] == true && project["root"].as_str() == Some(self.repo.as_str());
        let allowed = ready && project["eligible"] == true && self.can_edit_context()
            && !self.operation_conflicts_in_scope("mutation:rag_route_action", true, &self.repo);
        let stage = allowed && rag_stage_permitted(route);
        let switch = allowed && route["source_revision_current"] == true;
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(ui,
                translations::text(self.locale, "Document search model (this computer)"),
                translations::text(self.locale, "Only this registered project is affected. Repository settings and other projects remain unchanged."));
            if !ready {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Project search route unavailable. Refresh before making changes."));
            } else {
                let profile = match route["active_profile"].as_str() {
                    Some("legacy") => "Existing document search",
                    Some("structural_e5") => "Structural E5 (selected)",
                    _ => "Not reported",
                };
                ui.label(format!("{}: {}", translations::text(self.locale, "Selected search model"), translations::text(self.locale, profile)));
                let coverage = match project["coverage_state"].as_str() {
                    Some("available") => "Coverage available",
                    Some("unavailable") => "Coverage unavailable",
                    _ => "Coverage not reported",
                };
                ui.small(translations::text(self.locale, coverage));
                let readiness = match (route["recorded_status"].as_str(), route["readiness"].as_str()) {
                    (Some("not_requested"), _) => "No alternative index requested",
                    (_, Some("pending")) => "Preparing alternative index; current search remains active",
                    (_, Some("recorded_ready")) => "Preparation recorded; activation will verify current source and both indexes",
                    (_, Some("stale")) => "Source changed; refresh or prepare again before activation",
                    (_, Some("active")) => "Alternative index selected",
                    (_, Some("error")) => "Preparation ended or was rolled back",
                    _ => "Not reported",
                };
                ui.label(translations::text(self.locale, readiness));
                if let (Some(device), Some(files)) = (route["device"].as_str(), route["target_files"].as_u64()) {
                    ui.small(format!("{}: {device} · {}: {files}", translations::text(self.locale, "Requested device"), translations::text(self.locale, "Recorded prepared files")));
                }
                if let Some(code) = route["error_code"].as_str() {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Route action needs attention"));
                    ui.small(code);
                }
                if project["eligible"] != true {
                    ui.small(translations::text(self.locale, "Project is paused, empty or unavailable for route changes."));
                }
                if stage {
                    ui.small(translations::text(self.locale, "Detected OpenVINO devices are candidates; preparation verifies actual model support."));
                    let devices = device_inventory.as_array();
                    if devices.is_none() {
                        ui.small(translations::text(self.locale, "Device inventory unavailable. Refresh the project."));
                    } else if devices.is_some_and(|rows| rows.is_empty()) {
                        ui.small(translations::text(self.locale, "No supported device reported. Refresh the project."));
                    } else if let Some(devices) = devices {
                        ui.horizontal_wrapped(|ui| {
                            for device in devices.iter().filter_map(Value::as_str) {
                                let label = format!("{} · {device}", translations::text(self.locale, "Prepare E5"));
                                if theme::primary_button(ui, &label).clicked() {
                                    self.submit(ctx, label, rag_route_stage_request(&self.repo, device));
                                }
                            }
                        });
                    }
                }
                if let Some(identity) = route["route_request_id"].as_str().filter(|v| v.len() == 32 && v.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))) {
                    if route["active_profile"] == "legacy" && route["readiness"] == "recorded_ready" {
                        if ui.add_enabled_ui(switch, |ui| theme::primary_button(ui, translations::text(self.locale, "Verify and activate E5"))).inner.clicked() {
                            self.confirm(&format!("{}: {}", translations::text(self.locale, "Verify and activate E5"), self.repo), rag_route_switch_request(&self.repo, "rag_route_activate", identity));
                        }
                    } else if route["active_profile"] == "structural_e5" && route["readiness"] == "active" {
                        if ui.add_enabled_ui(switch, |ui| theme::quiet_button(ui, translations::text(self.locale, "Restore retained search index"))).inner.clicked() {
                            self.confirm(&format!("{}: {}", translations::text(self.locale, "Restore retained search index"), self.repo), rag_route_switch_request(&self.repo, "rag_route_rollback", identity));
                        }
                        if route["source_revision_current"] != true {
                            ui.small(translations::text(self.locale, "Source changed since activation; the retained index cannot be restored without new verification."));
                        }
                    }
                }
            }
            if theme::quiet_button(ui, translations::text(self.locale, "Refresh project search route")).clicked() {
                self.refresh(ctx);
            }
        });
        ui.add_space(5.0);
    }

    fn project_configuration(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.project_rag_route(ui, ctx);
        if let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Project config")
        {
            if snapshot["success"] == true {
                ui.small(format!(
                    "{} · {}",
                    snapshot["config_file"].as_str().unwrap_or(".local-ai.toml"),
                    snapshot["sources"].as_array().map_or_else(
                        || translations::text(self.locale, "Sources not reported").into(),
                        |sources| format!(
                            "{} {}",
                            sources.len(),
                            translations::text(self.locale, "configuration sources")
                        ),
                    ),
                ));
            } else {
                ui.colored_label(
                    egui::Color32::LIGHT_RED,
                    snapshot["error"].as_str().unwrap_or(translations::text(
                        self.locale,
                        "Project configuration unavailable",
                    )),
                );
            }
        }
        if let Some(baseline) = self.project_config_baseline.clone() {
            self.project_config_actions(ui, ctx, &baseline);
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Indexing scope"),
                    translations::text(self.locale, "Use repository-relative paths, one per line."),
                );
                project_path_pair(
                    ui,
                    self.locale,
                    ("Excluded paths", &mut self.project_config_exclude_paths),
                    (
                        "Always include",
                        &mut self.project_config_force_include_paths,
                    ),
                );
                ui.add_space(4.0);
                ui.label(translations::text(self.locale, "Skip these indexing steps"));
                ui.horizontal_wrapped(|ui| {
                    for (index, phase) in ["Search index", "Call graph", "Module summaries"]
                        .iter()
                        .enumerate()
                    {
                        ui.checkbox(
                            &mut self.project_config_skip_phases[index],
                            translations::text(self.locale, phase),
                        );
                    }
                });
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Model & context"),
                    translations::text(
                        self.locale,
                        "Keep the right model profile and project entry points together.",
                    ),
                );
                egui::ComboBox::from_label(translations::text(self.locale, "Model profile"))
                    .selected_text(translations::model_profile_label(
                        self.locale,
                        &self.project_config_model_profile,
                    ))
                    .show_ui(ui, |ui| {
                        for profile in ["integrated", "balanced", "medium", "high", "max"] {
                            ui.selectable_value(
                                &mut self.project_config_model_profile,
                                profile.to_owned(),
                                translations::model_profile_label(self.locale, profile),
                            );
                        }
                    });
                project_path_pair(
                    ui,
                    self.locale,
                    ("Entry points", &mut self.project_config_entry_points),
                    ("Pinned context", &mut self.project_config_pinned_context),
                );
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "File handling"),
                    translations::text(self.locale, "Control file types and optional size limits."),
                );
                project_path_pair(
                    ui,
                    self.locale,
                    ("Text extensions", &mut self.project_config_text_extensions),
                    (
                        "Binary extensions",
                        &mut self.project_config_binary_extensions,
                    ),
                );
                ui.checkbox(
                    &mut self.project_config_max_file_size_enabled,
                    translations::text(self.locale, "Limit maximum file size"),
                );
                if self.project_config_max_file_size_enabled {
                    let label =
                        ui.label(translations::text(self.locale, "Maximum file size (bytes)"));
                    ui.add(
                        egui::DragValue::new(&mut self.project_config_max_file_size_bytes)
                            .range(1..=u64::MAX),
                    )
                    .labelled_by(label.id);
                }
            });
        } else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Load this project’s settings"),
                translations::text(
                    self.locale,
                    "Review indexing, model and file preferences before making changes.",
                ),
            );
            if theme::primary_button(ui, translations::text(self.locale, "Load project settings"))
                .clicked()
            {
                self.refresh(ctx);
            }
        }
    }
}

fn project_is_missing(project: &Value) -> bool {
    project["root_available"] == false
        || project["status"].as_str() == Some("missing")
        || records::project_state(project) == "missing"
}

fn render_project_group(
    app: &mut Desktop,
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    group: &[Value],
    locale: crate::settings::Locale,
    previews: &BTreeMap<&str, String>,
    folder_observations: &mut BTreeMap<String, bool>,
    restore_target: Option<&(String, String)>,
    restore_focus: bool,
) {
    let content_width = (ui.available_width().min(ui.clip_rect().right() - ui.cursor().min.x) - 32.0).max(0.0);
    let current = group.iter().any(|project| project["root"].as_str() == Some(app.repo.as_str()));
    let card = if current { theme::selected_card(ui) } else { theme::card(ui) }
        .inner_margin(egui::Margin::symmetric(12, 8));
    let surface = card.show(ui, |ui| {
        ui.set_width(content_width);
        if group.len() > 1 {
            let name = group[0]["project"]
                .as_str()
                .unwrap_or(translations::text(locale, "Repository"));
            let identity = group[0]["git_common_dir"]
                .as_str()
                .or_else(|| group[0]["canonical_root"].as_str())
                .or_else(|| group[0]["root"].as_str())
                .unwrap_or("unknown");
            let restore_group_open = restore_focus
                && restore_target.is_some_and(|(target_root, _)| {
                    group
                        .iter()
                        .any(|project| project["root"].as_str() == Some(target_root))
                });
            egui::CollapsingHeader::new(format!(
                "{name} · {} {}",
                group.len(),
                translations::text(locale, "related folders")
            ))
            .id_salt(identity)
            .open(restore_group_open.then_some(true))
            .show(ui, |ui| {
                for project in group {
                    app.project_entry(ui, ctx, project, previews, folder_observations, restore_target, restore_focus);
                }
            })
            .header_response
            .on_hover_text(identity);
        } else if let Some(project) = group.first() {
            app.project_entry(ui, ctx, project, previews, folder_observations, restore_target, restore_focus);
        }
    });
    if current {
        let rect = surface.response.rect;
        ui.painter().line_segment(
            [egui::pos2(rect.left() + 2.0, rect.top() + 12.0),
             egui::pos2(rect.left() + 2.0, rect.bottom() - 12.0)],
            egui::Stroke::new(3.0, theme::accent(ui)),
        );
    }
    ui.add_space(4.0);
}

fn preprocessing_phase_display(
    locale: crate::settings::Locale,
    phase: &str,
) -> (String, Option<String>) {
    let label = match phase {
        "inventory" => Some("Inventory"),
        "hash" => Some("File hashing"),
        "code_index" => Some("Code indexing"),
        "deterministic" => Some("Deterministic processing"),
        "lexical" => Some("Lexical indexing"),
        "rag" => Some("RAG indexing"),
        "files" => Some("File processing"),
        "serena" | "serena_optional" => Some("Optional Serena integration"),
        "modules" => Some("Module summaries"),
        "project" => Some("Project summary"),
        "hot_queries" => Some("Hot queries"),
        "file_card_enrichment" => Some("File card enrichment"),
        "diagnostics" => Some("Diagnostics"),
        "complete" => Some("Complete"),
        _ => None,
    };
    match label {
        Some(label) => (translations::text(locale, label).into(), None),
        None => (
            translations::text(locale, "Other phase").into(),
            Some(format!(
                "{}: {phase}",
                translations::text(locale, "Reported phase")
            )),
        ),
    }
}

fn preprocessing_phase_position(project: &Value, locale: crate::settings::Locale) -> Option<String> {
    let index = project["phase_index"].as_u64()?;
    let total = project["total_phases"].as_u64()?;
    if index == 0 || total == 0 || index > total { return None; }
    Some(translations::text(locale, "Configured step {step}/{total}")
        .replace("{step}", &index.to_string()).replace("{total}", &total.to_string()))
}

fn preprocessing_step_detail(
    project: &Value, locale: crate::settings::Locale, hide_matching_phase: bool,
) -> Option<String> {
    let activity = project.get("step_activity")?;
    let state = activity["state"].as_str()?;
    let label = match state {
        "executing" => "Worker executing admitted step",
        "reserved" => "Worker slot reserved",
        "idle" => "No admitted step observed",
        _ => "Worker activity unknown",
    };
    let mut parts = vec![translations::text(locale, label).to_owned()];
    if matches!(state, "executing" | "reserved") {
        if let Some(phase) = activity["phase"].as_str().filter(|value| !value.trim().is_empty())
            .filter(|value| !hide_matching_phase || project["phase"].as_str() != Some(*value)) {
            let (phase_label, _) = preprocessing_phase_display(locale, phase);
            let key = if state == "executing" { "Observed step entry: {phase}" } else { "Reserved phase: {phase}" };
            parts.push(translations::text(locale, key).replace("{phase}", &phase_label));
        }
        if let Some(age) = activity["age_seconds"].as_f64().filter(|age| age.is_finite() && *age >= 0.0) {
            let key = if state == "executing" { "Observed step age: {seconds} s" } else { "Reservation age: {seconds} s" };
            parts.push(translations::text(locale, key).replace("{seconds}", &format!("{age:.1}")));
        }
    }
    Some(parts.join(" · "))
}

#[derive(Clone, Copy, Default)]
pub(super) struct PreprocessingProgressVisible {
    overall: bool,
    phase: bool,
    phase_files: bool,
}

fn preprocessing_phase_metric(
    project: &Value, key: &str, locale: crate::settings::Locale,
) -> String {
    let value = project[key].as_str().map(str::trim).unwrap_or_default();
    let label = match value {
        "" | "—" | "idle" | "ready" => Some("Not reported"),
        "batch in progress" => Some("Batch in progress"),
        "measuring…" => Some("Measuring…"),
        "finalizing" => Some("Finalizing"),
        "next phase" => Some("Next phase"),
        "next checkpoint" => Some("Next checkpoint"),
        _ => None,
    };
    label.map(|label| translations::text(locale, label).to_owned())
        .unwrap_or_else(|| value.to_owned())
}

/// Show only the current, already-loaded preprocessing observation. The
/// phase estimate is not an ETA for the whole project or a model-ready claim.
pub(super) fn project_live_preprocessing_summary(
    project: &Value, locale: crate::settings::Locale, stale: bool,
    visible: PreprocessingProgressVisible,
) -> Option<String> {
    if records::project_state(project) != "running" {
        return None;
    }
    if stale {
        return Some(translations::text(locale, "Live progress unavailable (stale or cached)").to_owned());
    }
    let unknown = translations::text(locale, "Not reported");
    let mut parts = Vec::new();
    if !visible.overall {
        let percent = if project["phase_progress_measured"].as_bool() == Some(true) {
            project["overall_progress_pct"].as_f64()
                .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        } else {
            None
        };
        let value = percent.map(|value| format!("{}%", value.floor() as u32))
            .unwrap_or_else(|| unknown.to_owned());
        parts.push(format!("{}: {value}", translations::text(locale, "Overall progress")));
    }
    if !visible.phase {
        let phase = project["phase"].as_str().filter(|value| !value.trim().is_empty())
            .map(|phase| {
                let (label, detail) = preprocessing_phase_display(locale, phase);
                detail.unwrap_or(label)
            })
            .unwrap_or_else(|| translations::text(locale, "Phase not reported").to_owned());
        parts.push(format!("{}: {phase}", translations::text(locale, "Current phase")));
    }
    parts.push(preprocessing_phase_position(project, locale).unwrap_or_else(||
        translations::text(locale, "Configured step not reported").to_owned()));
    if !visible.phase_files {
        let files = phase_files(project).unwrap_or_else(|| unknown.to_owned());
        parts.push(format!("{}: {files}", translations::text(locale, "Phase files")));
    }
    let speed = preprocessing_phase_metric(project, "speed_str", locale);
    let eta = preprocessing_phase_metric(project, "eta_str", locale);
    parts.push(format!("{}: {speed}", translations::text(locale, "Phase speed")));
    parts.push(format!("{}: {eta}", translations::text(locale, "Phase time remaining")));
    parts.push(preprocessing_step_detail(project, locale, true).unwrap_or_else(||
        translations::text(locale, "Worker activity unknown").to_owned()));
    Some(parts.join(" · "))
}

fn project_filter_label(locale: crate::settings::Locale, value: &str) -> &'static str {
    match value {
        "running" => translations::text(locale, "Indexing"),
        "waiting" => translations::text(locale, "Waiting"),
        "error" => translations::text(locale, "Needs attention"),
        "missing" => translations::text(locale, "Folder missing"),
        "paused" => translations::text(locale, "Paused"),
        "degraded" => translations::text(locale, "Degraded"),
        "unavailable" => translations::text(locale, "Unavailable"),
        "ready" => translations::text(locale, "Ready"),
        "queued" => translations::text(locale, "Queued"),
        "unknown" => translations::text(locale, "State unknown"),
        _ => translations::text(locale, "All states"),
    }
}

#[cfg(test)]
mod project_context_tests {
    use super::*;

    #[test]
    fn offline_recorded_state_is_labeled_and_never_used_for_live_rows() {
        let locale = crate::settings::Locale::English;
        let offline = serde_json::json!({"desktop_read_source":"local_registry_hub_unavailable"});
        let row = serde_json::json!({"status":"unavailable","recorded_status":"paused"});
        assert_eq!(offline_project_recorded_status(&offline, &row, locale).as_deref(),
                   Some("Recorded state: Paused"));
        assert!(offline_project_recorded_status(&serde_json::json!({}), &row, locale).is_none());
        assert!(offline_project_recorded_status(&offline, &serde_json::json!({}), locale).is_none());
        let error = serde_json::json!({"error_code":"checkpoint_outcome_unknown"});
        assert!(offline_project_recorded_guidance(&offline, &error, locale).unwrap().contains("checkpoint"));
        assert!(offline_project_recorded_guidance(&serde_json::json!({}), &error, locale).is_none());
        assert!(offline_project_recorded_guidance(&offline, &serde_json::json!({"error_code":"private"}), locale).is_none());
    }

    #[test]
    fn card_failure_summary_localizes_known_reasons_only() {
        use crate::settings::Locale;
        let project = json!({"file_card_failure_reasons": {
            "output_truncated": 2, "outcome_unknown": 1, "private text": 5,
            "compact_expansion_failed": 1, "card_schema_failed": 3
        }});
        let english = project_card_failure_summary(&project, Locale::English).unwrap();
        let czech = project_card_failure_summary(&project, Locale::Czech).unwrap();
        assert!(english.contains("2 × Card output truncated"));
        assert!(czech.contains("Výstup karty byl zkrácen"));
        assert!(english.contains("1 × Card expansion failed"));
        assert!(czech.contains("3 × Ověření schématu karty selhalo"));
        assert!(!english.contains("private text"));
        assert!(project_card_failure_summary(&json!({}), Locale::English).is_none());
    }

    #[test]
    fn project_card_renders_recovery_and_failure_reasons() {
        use crate::settings::Locale;
        for (locale, guidance, reason) in [
            (Locale::English, "Previous outcome is unknown. Inspect diagnostics before retrying.", "1 × Card outcome unknown"),
            (Locale::Czech, "Výsledek předchozí operace není znám. Před opakováním zkontrolujte diagnostiku.", "1 × Výsledek karty není znám"),
        ] {
            let mut app = fixture();
            app.locale = locale;
            app.snapshot.as_mut().unwrap()["projects"][0] = json!({
                "project":"Shared", "root":"/repo/alpha/shared", "status":"complete",
                "recovery_action":"inspect_unknown_outcome", "file_card_failure_reasons":{"outcome_unknown":1}
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let output = frame(&mut app, &ctx, egui::vec2(1200.0, 760.0), false, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
            assert!(labels.contains(&guidance), "{labels:?}");
            assert!(labels.contains(&reason), "{labels:?}");
        }
    }
    use serde_json::json;

    #[test]
    fn oversized_inventory_error_shows_limit_guidance_in_both_languages() {
        use crate::settings::Locale;
        for (locale, full_error, guidance) in [
            (
                Locale::English,
                "Last indexing error: One or more files exceed the configured preprocessing inventory size limit.",
                "Review the configured file-size limit or exclude oversized files, then use Indexing controls > Reindex to rebuild the inventory.",
            ),
            (
                Locale::Czech,
                "Poslední chyba indexování: Jeden nebo více souborů překračuje nakonfigurovaný limit velikosti inventáře preprocessingu.",
                "Zkontrolujte nakonfigurovaný limit velikosti souborů nebo příliš velké soubory vylučte, potom v části Ovládání indexování zvolte Znovu indexovat a obnovte inventář.",
            ),
        ] {
            let mut app = fixture();
            app.locale = locale;
            app.snapshot.as_mut().unwrap()["projects"][0] = json!({
                "project":"Shared", "root":"/repo/alpha/shared", "status":"error",
                "error_code":"inventory_incomplete",
                "active_detail":"Inventory incomplete (oversized_file); check limits and refresh preprocessing",
                "recovery_action":"preprocess_refresh"
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let output = frame(&mut app, &ctx, egui::vec2(1200.0, 760.0), false, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
            assert!(labels.contains(&full_error), "{labels:?}");
            assert!(labels.contains(&guidance), "{labels:?}");
            assert!(!labels.iter().any(|label| label.contains("inventory_incomplete")), "{labels:?}");
        }
    }

    #[test]
    fn structural_route_actions_are_selected_and_not_pending_or_active_stage() {
        assert!(rag_stage_permitted(&json!({"active_profile":"legacy","recorded_status":"not_requested"})));
        assert!(rag_stage_permitted(&json!({"active_profile":"legacy","recorded_status":"ready","readiness":"stale"})));
        for route in [json!({"active_profile":"legacy","recorded_status":"pending","readiness":"pending"}),
                      json!({"active_profile":"legacy","recorded_status":"ready","readiness":"recorded_ready"}),
                      json!({"active_profile":"structural_e5","readiness":"error"}),Value::Null] {
            assert!(!rag_stage_permitted(&route));
        }
        let stage = rag_route_stage_request("project-a", "NPU.0");
        assert_eq!(stage["args"]["root"], "project-a");
        assert_eq!(stage["args"]["device"], "NPU.0");
        let switch = rag_route_switch_request("project-a", "rag_route_activate", &"a".repeat(32));
        assert_eq!(switch["args"]["route_request_id"], "a".repeat(32));
        assert_eq!(switch["args"]["confirmed"], true);
        assert_eq!(crate::request_operation_key(&stage), crate::request_operation_key(&switch));
    }

    #[test]
    fn content_summary_distinguishes_empty_aliases_and_unknown_counts() {
        let locale = crate::settings::Locale::Czech;
        assert!(project_content_summary(&json!({"content_ready_projects": 0}), locale).is_none());
        let summary = project_content_summary(
            &json!({"content_ready_projects": 1, "empty_projects": 2, "metadata_only_aliases": 7}),
            locale,
        ).unwrap();
        assert_eq!(summary, "Kontrolní stav: 1 s odkazy · 2 hlášené prázdné · 7 pouze metadata · aktuální pokrytí zdrojů a karet neměřeno");
    }

    #[test]
    fn empty_inventory_distinguishes_invalid_registrations_from_paging() {
        let snapshot = json!({"scope":"all_projects","registered_count":2,"total_projects":0,"invalid_count":2});
        assert_eq!(empty_project_state(&snapshot, false).0, "No valid project registrations");
        assert_eq!(empty_project_state(&snapshot, true).0, "No projects loaded on this page");
        let page = json!({"scope":"all_projects","registered_count":2,"total_projects":2,"invalid_count":0});
        assert_eq!(empty_project_state(&page, false).0, "No projects loaded on this page");
        let empty = json!({"scope":"all_projects","registered_count":0,"total_projects":0,"invalid_count":0});
        assert_eq!(empty_project_state(&empty, false).0, "No registered projects yet");
        assert_eq!(translations::text(crate::settings::Locale::Czech, "No valid project registrations"), "Žádné platné registrace projektů");
    }

    #[test]
    fn passive_content_coverage_uses_loaded_rows_and_not_raw_ready_counts() {
        let row = |root: &str, available: bool, eligibility: &str, inventory: &str,
                   files: Value, complete: bool| json!({
            "root":root,"root_available":available,
            "content_coverage":{"scope":"inventory_metadata_only",
                "state":if eligibility=="checkout_candidate" {"not_measured"} else {"unavailable"},
                "preprocessing_eligibility":eligibility,"configured_phases_complete":complete,
                "inventory_state":inventory,"observed_inventory_files":files,
                "source_index_current_files":null,"linked_current_card_files":null,"content_ready":null}
        });
        let locale = crate::settings::Locale::English;
        let mut snapshot = json!({
            "scope":"all_projects","inventory_revision":"a".repeat(64),"registered_count":61,"total_projects":60,
            "content_ready_projects":99,"empty_projects":99,"metadata_only_aliases":99,
            "registered_content_summary":{"scope":"page","registered_projects":1},
            "projects":[row("a",true,"checkout_candidate","known_nonempty",json!(5),true),
                row("b",true,"checkout_candidate","known_empty",json!(0),false),
                row("c",true,"checkout_candidate","unknown",Value::Null,false),
                row("d",true,"metadata_only","unknown",Value::Null,false),
                row("e",false,"missing","unknown",Value::Null,false)]
        });
        let summary=project_content_summary(&snapshot,locale).unwrap();
        assert!(summary.contains("Loaded coverage: 3/5 checkout candidates · 1 phases complete"));
        assert!(summary.contains("61 registrations reported by Hub"));
        snapshot["invalid_count"] = json!(1);
        assert!(project_content_summary(&snapshot,locale).unwrap().contains("Invalid registrations: 1"));
        assert!(project_content_summary(&snapshot,crate::settings::Locale::Czech).unwrap().contains("Neplatné registrace: 1"));
        snapshot["invalid_count"] = json!(2);
        let inconsistent = project_content_summary(&snapshot,locale).unwrap();
        assert!(!inconsistent.contains("Invalid registrations"));
        assert!(!inconsistent.contains("61 registrations reported by Hub"));
        snapshot.as_object_mut().unwrap().remove("invalid_count");
        assert!(summary.contains("1 nonempty · 1 known empty · 1 unknown"));
        assert!(summary.contains("Known inventories: 5 files"));
        assert!(summary.contains("Current source/card coverage not measured"));
        assert!(!summary.contains("99"));
        assert_eq!(project_passive_inventory_label(&snapshot["projects"][0],locale).as_deref(),Some("Recorded inventory: 5 files"));
        assert_eq!(project_passive_inventory_label(&snapshot["projects"][1],locale).as_deref(),Some("Recorded inventory empty"));
        assert_eq!(project_passive_inventory_label(&snapshot["projects"][2],locale).as_deref(),Some("Recorded inventory unavailable"));
        assert_eq!(inventory_project_status_display(locale,"ready",&snapshot["projects"][0]).0,"Phases complete");
        assert_eq!(inventory_project_status_display(locale,"waiting",&snapshot["projects"][0]).0,"Waiting");
        assert_eq!(inventory_project_status_display(locale,"ready",&json!({})).0,"Ready");
        snapshot["projects"][1]["content_coverage"]["source_index_current_files"]=json!(0);
        let unavailable=project_content_summary(&snapshot,locale).unwrap();
        assert!(unavailable.contains("Loaded inventory coverage unavailable"));
        assert!(!unavailable.contains("99"));
        snapshot["projects"][1]["content_coverage"]["source_index_current_files"]=Value::Null;
        snapshot["projects"][1]["root"]=json!("a");
        assert!(project_content_summary(&snapshot,locale).unwrap().contains("Loaded inventory coverage unavailable"));
    }

    #[test]
    fn phase_diagnostics_translate_known_phrases_and_retain_unknowns() {
        use crate::settings::Locale;
        let message = "Generating semantic cards: 4/6 files (66.7%) · 2 awaiting enrichment";
        assert_eq!(phase_message(Locale::English, message), message);
        let translated = phase_message(Locale::Czech, message);
        assert!(translated.contains("4/6 souborů (66.7%)"));
        assert!(translated.ends_with("Čeká na doplnění: 2"));
        assert_eq!(phase_message(Locale::Czech, "unknown cause 921"), "unknown cause 921");
    }

    #[test]
    fn cached_business_progress_labels_separate_unknown_partial_zero_and_disabled() {
        use crate::settings::Locale;
        let progress = json!({"scope":"selected_project_cached_card_metadata","state":"partial",
            "source_freshness_checked":false,"source_scan":{"status":"partial","scanned_files":0,
                "current_file_observations_processed":16,"last_failure_code":"source_read_error"},
            "page_scan":{"status":"disabled"},"coverage":{"complete":false,"source_files":17,
                "files_with_current_cards":4},"synthesis_pending":true});
        for (locale, zero, unknown, offset, partial, disabled, missing, failure) in [
            (Locale::English, "Source paths scanned: 0", "Source files skipped: Not reported",
                "Current-file observations processed: 16", "Stored business metadata partial",
                "Business page scan:", "Cached business progress not reported", "Source read failed"),
            (Locale::Czech, "Prohledané zdrojové cesty: 0", "Přeskočené zdrojové soubory: Neuvedeno",
                "Zpracované poznatky aktuálního souboru: 16", "Uložená metadata logiky projektu jsou částečná",
                "Analýza stránek logiky projektu:", "Průběh logiky projektu v uložených datech nebyl uveden", "Čtení zdroje selhalo"),
        ] {
            let lines = project_business_progress_lines(locale, Some(&progress), None).join("\n");
            for label in [zero, unknown, offset, partial, disabled, failure] {
                assert!(lines.contains(label), "{label}: {lines}");
            }
            assert!(!lines.contains("Pages generated: 0"));
            assert_eq!(project_business_progress_lines(locale, Some(&Value::Null), None), vec![missing.to_owned()]);
            let mut foreign = progress.clone();
            foreign["scope"] = json!("all_projects");
            assert_eq!(project_business_progress_lines(locale, Some(&foreign), None),
                project_business_progress_lines(locale, None, None));
            let mut malformed = progress.clone();
            malformed["source_scan"]["scanned_files"] = json!("0");
            assert!(!project_business_progress_lines(locale, Some(&malformed), None).join("\n").contains(zero));
        }
    }

    #[test]
    fn preprocessing_details_position_and_observed_worker_are_not_model_readiness() {
        let locale = crate::settings::Locale::English;
        let mut row = json!({"phase_index":3,"total_phases":12,
            "step_activity":{"state":"executing","phase":"hash","age_seconds":2.5}});
        assert_eq!(preprocessing_phase_position(&row,locale).as_deref(),Some("Configured step 3/12"));
        assert_eq!(preprocessing_step_detail(&row,locale,false).as_deref(),
            Some("Worker executing admitted step · Observed step entry: File hashing · Observed step age: 2.5 s"));
        row["phase_index"]=json!(13);
        assert!(preprocessing_phase_position(&row,locale).is_none());
        row["step_activity"]["state"]=json!("reserved");
        row["step_activity"]["age_seconds"]=json!(-1);
        assert_eq!(preprocessing_step_detail(&row,locale,false).as_deref(),
            Some("Worker slot reserved · Reserved phase: File hashing"));
        row["step_activity"]["state"]=json!("unknown");
        assert_eq!(preprocessing_step_detail(&row,locale,false).as_deref(),Some("Worker activity unknown"));
        assert!(preprocessing_step_detail(&json!({}),locale,false).is_none());
    }

    #[test]
    fn live_preprocessing_projection_respects_visible_fields_and_receipt_freshness() {
        use crate::settings::Locale;
        let mut row = json!({
            "status":"running", "root_available":true, "phase":"hash",
            "phase_index":3, "total_phases":12, "phase_progress_measured":true,
            "overall_progress_pct":42.8,
            "phase_progress_counts":{"basis":"hashed","unit":"files","scope":"registered_files","completed":24,"total":120},
            "speed_str":"20.0 files/s", "eta_str":"~5s",
            "step_activity":{"state":"executing","phase":"hash","age_seconds":2.5}
        });
        let english = project_live_preprocessing_summary(&row, Locale::English, false, Default::default()).unwrap();
        for part in ["Overall progress: 42%", "Current phase: File hashing", "Configured step 3/12",
            "Phase files: 24/120", "Phase speed: 20.0 files/s", "Phase time remaining: ~5s",
            "Worker executing admitted step", "Observed step age: 2.5 s"] {
            assert!(english.contains(part), "{part}: {english}");
        }
        assert!(!english.contains("Observed step entry:"), "same phase must not be repeated");
        let czech = project_live_preprocessing_summary(&row, Locale::Czech, false, Default::default()).unwrap();
        for part in ["Celkový postup: 42%", "Aktuální fáze: Hašování souborů",
            "Krok preprocessingu 3/12", "Soubory ve fázi: 24/120",
            "Rychlost fáze: 20.0 files/s", "Zbývající čas fáze: ~5s"] {
            assert!(czech.contains(part), "{part}: {czech}");
        }
        let already_visible = PreprocessingProgressVisible {overall:true, phase:true, phase_files:true};
        let compact = project_live_preprocessing_summary(&row, Locale::English, false, already_visible).unwrap();
        for duplicate in ["Overall progress", "Current phase", "Phase files", "24/120", "File hashing"] {
            assert!(!compact.contains(duplicate), "{duplicate}: {compact}");
        }
        assert!(compact.contains("Configured step 3/12") && compact.contains("Phase time remaining: ~5s"));
        row["step_activity"]["phase"] = json!("rag");
        let different = project_live_preprocessing_summary(&row, Locale::English, false, already_visible).unwrap();
        assert!(different.contains("Observed step entry: RAG indexing"), "{different}");
        let stale = project_live_preprocessing_summary(&row, Locale::English, true, Default::default()).unwrap();
        assert_eq!(stale, "Live progress unavailable (stale or cached)");
        row["phase_progress_measured"] = json!(false);
        row["phase_index"] = json!(0);
        row["speed_str"] = json!("batch in progress");
        row["eta_str"] = json!("—");
        let unknown = project_live_preprocessing_summary(&row, Locale::Czech, false, Default::default()).unwrap();
        assert!(unknown.contains("Celkový postup: Neuvedeno"));
        assert!(unknown.contains("Krok předzpracování neuveden"));
        assert!(unknown.contains("Soubory ve fázi: Neuvedeno"));
        assert!(unknown.contains("Rychlost fáze: Dávka se zpracovává"));
        assert!(unknown.contains("Zbývající čas fáze: Neuvedeno"));
        row["waiting"] = json!(true);
        assert!(project_live_preprocessing_summary(&row, Locale::English, false, Default::default()).is_none());
    }

    #[test]
    fn nonselected_project_progress_is_visible_without_opening_preprocessing_details() {
        use crate::settings::Locale;
        for (locale, step, eta) in [
            (Locale::English, "Configured step 3/12", "Phase time remaining: ~5s"),
            (Locale::Czech, "Krok preprocessingu 3/12", "Zbývající čas fáze: ~5s"),
        ] {
            for size in [egui::vec2(440.0, 900.0), egui::vec2(1200.0, 900.0)] {
                let mut app = fixture();
                app.locale = locale;
                app.snapshot.as_mut().unwrap()["projects"][0] = json!({
                    "project":"Shared", "root":"/repo/alpha/shared", "status":"running",
                    "phase":"hash", "phase_index":3, "total_phases":12,
                    "phase_progress_measured":true, "overall_progress_pct":42.8,
                    "phase_progress_counts":{"basis":"hashed","unit":"files","scope":"registered_files","completed":24,"total":120},
                    "speed_str":"20.0 files/s", "eta_str":"~5s",
                    "active_detail":"Hashing content: 24/120 files (20%)",
                    "step_activity":{"state":"executing","phase":"hash","age_seconds":2.5}
                });
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = frame(&mut app, &ctx, size, false, vec![]);
                let tree = output.platform_output.accesskit_update.unwrap();
                use egui::accesskit::Role;
                // Count whole labels separately from wrapped text runs and the progress bar.
                let indicators = tree.nodes.iter().filter(|(_, node)| {
                    node.role() == Role::ProgressIndicator
                        && node.label().is_some_and(|s| s.contains("24/120"))
                }).count();
                assert_eq!(indicators, 1, "{locale:?} at {size:?}");
                let labels: Vec<_> = tree.nodes.iter()
                    .filter(|(_, node)| !matches!(node.role(), Role::ProgressIndicator | Role::TextRun))
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect();
                for part in [step, eta, "24/120", "20.0 files/s"] {
                    assert_eq!(labels.iter().filter(|label| label.contains(part)).count(), 1, "{part}: {labels:?}");
                }
                assert!(labels.iter().any(|label| label.contains(translations::text(locale, "Preprocessing details"))));
                assert!(app.operations.is_empty());
            }
        }
    }

    #[test]
    fn missing_folder_summary_uses_czech_plural_forms() {
        assert_eq!(
            missing_folder_count_label(crate::settings::Locale::Czech, 1),
            "chybějící složku"
        );
        for count in [2, 3, 4] {
            assert_eq!(
                missing_folder_count_label(crate::settings::Locale::Czech, count),
                "chybějící složky"
            );
        }
        assert_eq!(
            missing_folder_count_label(crate::settings::Locale::Czech, 5),
            "chybějících složek"
        );
        assert_eq!(
            missing_folder_count_label(crate::settings::Locale::English, 2),
            "missing folders"
        );
    }

    #[test]
    fn project_status_labels_localize_known_states_and_keep_unknown_values_in_details() {
        assert_eq!(
            project_status_display(crate::settings::Locale::English, "indexing"),
            ("Indexing".to_owned(), None)
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "failed"),
            ("Vyžaduje pozornost".to_owned(), None)
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "unavailable"),
            ("Nedostupné".to_owned(), None)
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "degraded"),
            ("Degradováno".to_owned(), None)
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::English, "unavailable"),
            "Unavailable"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::Czech, "degraded"),
            "Degradováno"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::English, "queued"),
            "Queued"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::Czech, "queued"),
            "Ve frontě"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::English, "unknown"),
            "State unknown"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::Czech, "unknown"),
            "Neznámý stav"
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "future_state"),
            (
                "Jiný stav".to_owned(),
                Some("Nahlášený stav: future_state".to_owned())
            )
        );
    }

    #[test]
    fn preprocessing_phase_labels_are_localized_and_unknown_phases_remain_visible() {
        let phases = [
            ("inventory", "Inventory", "Inventář"),
            ("hash", "File hashing", "Hašování souborů"),
            ("code_index", "Code indexing", "Indexování kódu"),
            (
                "deterministic",
                "Deterministic processing",
                "Deterministické zpracování",
            ),
            ("lexical", "Lexical indexing", "Lexikální indexování"),
            ("rag", "RAG indexing", "Indexování RAG"),
            ("files", "File processing", "Zpracování souborů"),
            (
                "serena_optional",
                "Optional Serena integration",
                "Volitelná integrace Serena",
            ),
            (
                "serena",
                "Optional Serena integration",
                "Volitelná integrace Serena",
            ),
            ("modules", "Module summaries", "Souhrny modulů"),
            ("project", "Project summary", "Souhrn projektu"),
            ("hot_queries", "Hot queries", "Často používané dotazy"),
            (
                "file_card_enrichment",
                "File card enrichment",
                "Obohacení karet souborů",
            ),
            ("diagnostics", "Diagnostics", "Diagnostika"),
            ("complete", "Complete", "Dokončeno"),
        ];
        for (phase, english, czech) in phases {
            assert_eq!(
                preprocessing_phase_display(crate::settings::Locale::English, phase),
                (english.to_owned(), None)
            );
            assert_eq!(
                preprocessing_phase_display(crate::settings::Locale::Czech, phase),
                (czech.to_owned(), None)
            );
        }
        assert_eq!(
            preprocessing_phase_display(crate::settings::Locale::Czech, "future_phase"),
            (
                "Jiná fáze".to_owned(),
                Some("Nahlášená fáze: future_phase".to_owned())
            )
        );
    }

    #[test]
    fn index_inventory_command_route_preserves_the_selected_project_scope() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        app.shell.command_open = true;
        app.shell.command_query = "Index inventory".into();
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let mut inventory_buttons = tree.nodes.iter().filter(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label().is_some_and(|label| label.ends_with("Index inventory"))
        });
        let bounds = inventory_buttons
            .next()
            .and_then(|(_, node)| node.bounds())
            .expect("The current navigation route is accessible in view search");
        assert!(inventory_buttons.next().is_none());
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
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

        assert_eq!(app.current(), "Search workspaces");
        assert_eq!(app.repo, "/repo/current");
        let request = app.inventory_request("Search workspaces", true);
        assert_eq!(request.payload["args"]["root"], "/repo/current");
        assert!(app
            .operations
            .iter()
            .any(|operation| { operation.label == "Search workspaces" }));
    }

    #[test]
    fn empty_project_library_hides_filters_and_reports_indexing_disabled() {
        let mut app = fixture();
        app.snapshot =
            Some(json!({"success": true, "projects": [], "enabled": false, "paused": false}));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let _ = frame(&mut app, &ctx, egui::vec2(800.0, 500.0), true, vec![]);
        let output = frame(&mut app, &ctx, egui::vec2(800.0, 500.0), true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Indexing disabled"));
        assert!(!labels.contains(&"Active"));
        assert!(!labels.contains(&"Find project"));
    }

    #[test]
    fn single_missing_project_uses_singular_folder_label() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["status"] = json!("missing");
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);

        assert!(output.shapes.iter().any(|clipped| matches!(
            &clipped.shape,
            egui::Shape::Text(text) if text.galley.job.text == "Show 1 missing folder"
        )));
    }

    #[test]
    fn missing_folder_summary_toggles_filter_and_resets_paging() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let mut output = frame(&mut app, &ctx, size, true, vec![]);
        app.project_page = 4;

        for expected_filter in ["missing", "all"] {
            let tree = output
                .platform_output
                .accesskit_update
                .as_ref()
                .expect("Projects screen exposes accessible controls");
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| node.label() == Some("Show 1 missing folder"))
                .and_then(|(_, node)| node.bounds())
                .expect("Missing-folder summary is accessible");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed: true,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
            output = frame(
                &mut app,
                &ctx,
                size,
                true,
                vec![egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            assert_eq!(app.project_status_filter, expected_filter);
            assert_eq!(app.project_page, 0);
        }
    }

    fn fixture() -> Desktop {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.service = Some(true);
        app.install.root = "/nonexistent-project-ui-test-installation".into();
        app.repo = "/repo/current".into();
        (app.page, app.view) = view_destination("Projects").unwrap();
        app.snapshot_view = "Projects".into();
        app.project_group_worktrees = false;
        app.snapshot = Some(
            json!({"success":true,"enabled":true,"paused":false,"projects":[
                {"project":"Shared","root":"/repo/alpha/shared","status":"running","phase":"files","phase_progress_measured":true,"overall_progress_pct":40.0,"files":20,"file_cards":8,"rag_indexed_files":8,"rag_chunks":47},
                {"project":"Shared","root":"/repo/beta/shared","status":"complete","phase":"complete","files":12,"file_cards":12,"rag_indexed_files":12}
            ]}),
        );
        app
    }

    #[test]
    fn project_pagination_navigation_selects_exact_project_on_second_page() {
        let mut app = fixture();
        app.snapshot = Some(json!({
            "success":true,
            "enabled":true,
            "paused":false,
            "projects":(0..121).map(|index| json!({
                "project":format!("Project {index:03}"),
                "root":format!("/repo/project-{index:03}"),
                "status":"ready",
                "root_available":true
            })).collect::<Vec<_>>()
        }));
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 900.0);
        // Assert the release frame itself, before any subsequent repaint.
        let output = click_project_button_output(&mut app, &ctx, size, "Next page");
        assert_eq!(app.project_page, 1);
        assert!(output.shapes.iter().any(|shape| matches!(
            &shape.shape, egui::Shape::Text(text)
                if text.galley.text() == "Page 2 of 2"
        )));
        assert!(output.shapes.iter().any(|shape| matches!(
            &shape.shape, egui::Shape::Text(text)
                if text.galley.text() == "Showing 101–121 of 121 matching projects"
        )));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project: Project 100 — /repo/project-100")
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project: Project 000 — /repo/project-000")
        }));

        let output = click_project_button_output(&mut app, &ctx, size, "Previous page");
        assert_eq!(app.project_page, 0);
        assert!(output.shapes.iter().any(|shape| matches!(
            &shape.shape, egui::Shape::Text(text)
                if text.galley.text() == "Page 1 of 2"
        )));
        assert!(output.shapes.iter().any(|shape| matches!(
            &shape.shape, egui::Shape::Text(text)
                if text.galley.text() == "Showing 1–100 of 121 matching projects"
        )));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project: Project 000 — /repo/project-000")
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project: Project 100 — /repo/project-100")
        }));

        click_project_button(&mut app, &ctx, size, "Next page");
        let _ = frame(&mut app, &ctx, size, false, vec![]);
        click_project_button(
            &mut app,
            &ctx,
            size,
            "Open project: Project 100 — /repo/project-100",
        );
        assert_eq!(app.repo, "/repo/project-100");
        assert_eq!(app.current(), "Overview");
        assert!(app.pending.is_none());
    }

    #[test]
    fn invalid_only_inventory_renders_diagnostics_at_both_widths() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            for size in [egui::vec2(390.0, 700.0), egui::vec2(1200.0, 760.0)] {
                let mut app = fixture();
                app.locale = locale;
                app.snapshot = Some(json!({
                    "success":true,"enabled":true,"paused":false,"scope":"all_projects",
                    "inventory_revision":"a".repeat(64),"registered_count":2,"total_projects":0,
                    "invalid_count":2,"registered_content_summary":{"scope":"page"},"projects":[]
                }));
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = frame(&mut app, &ctx, size, false, vec![]);
                let title = translations::text(locale, "No valid project registrations");
                let count = translations::text(locale, "Invalid registrations: {invalid}").replace("{invalid}", "2");
                assert!(output.shapes.iter().any(|shape| matches!(
                    &shape.shape, egui::Shape::Text(text) if text.galley.text() == title
                )), "{title} at {size:?}");
                assert!(output.shapes.iter().any(|shape| matches!(
                    &shape.shape, egui::Shape::Text(text) if text.galley.text().contains(&count)
                )), "{count} at {size:?}");
            }
        }
    }

    #[test]
    fn inventory_states_remain_distinguishable_at_both_widths() {
        for size in [egui::vec2(640.0, 480.0), egui::vec2(1600.0, 900.0)] {
            for (snapshot, expected) in [
                (None, "Project list not loaded"),
                (Some(json!({"success": true, "projects": []})), "No registered projects yet"),
                (Some(json!({"success": false, "error": "Inventory unavailable"})), "Projects could not be loaded"),
            ] {
                let mut app = fixture();
                app.locale = crate::settings::Locale::English;
                app.snapshot = snapshot;
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = frame(&mut app, &ctx, size, false, vec![]);
                assert!(output.shapes.iter().any(|shape| matches!(
                    &shape.shape,
                    egui::Shape::Text(text) if text.galley.text() == expected
                )), "{expected} at {size:?}");
            }
            let mut app = fixture();
            app.locale = crate::settings::Locale::English;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let data = frame(&mut app, &ctx, size, false, vec![]);
            assert!(data.shapes.iter().any(|shape| matches!(
                &shape.shape, egui::Shape::Text(text) if text.galley.text() == "Shared"
            )), "project data at {size:?}");
            app.snapshot = None;
            let (_sender, receiver) = std::sync::mpsc::channel();
            app.operations.push(crate::RunningOperation {
                request_id: 1,
                scope_id: app.scope_id,
                key: "read".into(),
                conflict_scope: String::new(),
                label: "Projects".into(),
                mutating: false,
                lifecycle_restart: false,
                receiver,
            });
            let loading = frame(&mut app, &ctx, size, false, vec![]);
            assert!(loading.shapes.iter().any(|shape| matches!(
                &shape.shape, egui::Shape::Text(text) if text.galley.text() == "Loading your projects…"
            )), "loading projects at {size:?}");
        }
    }

    #[test]
    fn project_knowledge_back_restores_only_global_query_in_new_scope() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        app.filter = "beta".into();
        let beta = "/repo/beta/workspace/src/Shared";
        let rows = &mut app.snapshot.as_mut().unwrap()["projects"];
        rows[0]["root"] = json!("/repo/alpha/workspace/src/Shared");
        rows[1]["root"] = json!(beta);
        app.history.record(view_destination("Overview").unwrap(), (app.page, app.view));
        click_project_button(
            &mut app,
            &ctx,
            egui::vec2(800.0, 600.0),
            &format!("Project knowledge: Shared — {beta}"),
        );
        assert_eq!(app.current(), "Knowledge");
        assert_eq!(app.repo, beta);
        assert!(app.filter.is_empty());
        assert!(app.navigate_history(crate::history::Direction::Back));
        assert_eq!(app.current(), "Projects");
        assert_eq!(app.filter, "beta");
        assert_eq!(app.repo, beta);
        assert!(app.snapshot.is_none());
        app.snapshot_view = "Projects".into();
        app.snapshot = Some(json!({
            "success":true,"enabled":true,"paused":false,
            "projects":[{"project":"Shared","root":beta,"root_available":true,
                "status":"complete","phase":"complete"}]
        }));
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique(("restore_project_row", app.scope_id)),
                true,
            );
        });
        let output = frame(&mut app, &ctx, egui::vec2(800.0, 600.0), false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let focused = tree
            .nodes
            .iter()
            .find(|(id, _)| *id == tree.focus)
            .map(|(_, node)| node)
            .expect("return should focus exact project action");
        assert_eq!(
            focused.label(),
            Some("Project knowledge: Shared — /repo/beta/workspace/src/Shared")
        );
        assert!(!app.navigate_history(crate::history::Direction::Back));
    }

    #[test]
    fn project_return_restores_exact_group_after_page_and_collapsed_group_change() {
        let mut app = fixture();
        app.project_group_worktrees = true;
        app.project_sort = "name".into();
        app.project_page = 0;
        let mut projects: Vec<_> = (0..100)
            .map(|index| {
                json!({
                    "project":format!("A Project {index:03}"),
                    "root":format!("/repo/projects/{index:03}"),
                    "status":"complete",
                    "root_available":true
                })
            })
            .collect();
        projects.extend([
            json!({
                "project":"Zeta Shared",
                "root":"/repo/alpha/shared",
                "root_available":true,
                "status":"complete",
                "is_worktree":true,
                "git_common_dir":"/repo/shared.git"
            }),
            json!({
                "project":"Zeta Shared",
                "root":"/repo/beta/shared",
                "root_available":true,
                "status":"complete",
                "is_worktree":true,
                "git_common_dir":"/repo/shared.git"
            }),
        ]);
        app.snapshot = Some(json!({
            "success":true,"enabled":true,"paused":false,"projects":projects
        }));
        app.snapshot_view = "Projects".into();

        let target_root = "/repo/beta/shared";
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique(("restore_project_row", app.scope_id)),
                true,
            );
            data.insert_temp(
                egui::Id::unique(("project_row_return_target", app.scope_id)),
                (target_root.to_owned(), "Project knowledge".to_owned()),
            );
        });
        let output = frame(&mut app, &ctx, egui::vec2(1000.0, 700.0), false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        assert_eq!(app.project_page, 1);
        let focused = tree
            .nodes
            .iter()
            .find(|(id, _)| *id == tree.focus)
            .map(|(_, node)| node)
            .expect("the restored action should receive focus");
        assert_eq!(
            focused.label(),
            Some("Project knowledge: Zeta Shared — /repo/beta/shared")
        );
    }

    #[test]
    fn project_return_waits_for_inventory_and_skips_duplicate_exact_roots() {
        let mut app = fixture();
        let duplicate_root = "/repo/alpha/shared";
        app.snapshot.as_mut().unwrap()["projects"].as_array_mut().unwrap()[1]["root"] =
            json!(duplicate_root);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let restore_row_id = egui::Id::unique(("restore_project_row", app.scope_id));
        let restore_target_id = egui::Id::unique(("project_row_return_target", app.scope_id));
        ctx.data_mut(|data| {
            data.insert_temp(restore_row_id, true);
            data.insert_temp(
                restore_target_id,
                (duplicate_root.to_owned(), "Project knowledge".to_owned()),
            );
        });

        let loaded_snapshot = app.snapshot.take();
        let _ = frame(&mut app, &ctx, egui::vec2(900.0, 700.0), false, vec![]);
        assert!(ctx.data(|data| data.get_temp::<bool>(restore_row_id).unwrap_or(false)));

        app.snapshot = loaded_snapshot;
        let _ = frame(&mut app, &ctx, egui::vec2(900.0, 700.0), false, vec![]);
        let output = frame(&mut app, &ctx, egui::vec2(900.0, 700.0), false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let focused = tree
            .nodes
            .iter()
            .find(|(id, _)| *id == tree.focus)
            .map(|(_, node)| node);
        assert!(!focused.is_some_and(|node| {
            node.label() == Some("Project knowledge: Shared — /repo/alpha/shared")
        }));
        assert_eq!(
            tree.nodes
                .iter()
                .filter(|(_, node)| {
                    node.label() == Some("Project knowledge: Shared — /repo/alpha/shared")
                })
                .count(),
            2,
            "Same-name rows with an identical root stay visible without arbitrary restoration"
        );
        assert!(!ctx.data(|data| data.get_temp::<bool>(restore_row_id).unwrap_or(false)));
        assert!(ctx
            .data(|data| data.get_temp::<(String, String)>(restore_target_id))
            .is_none());
    }

    #[test]
    fn project_summary_separates_measured_phase_from_stale_checkpoint() {
        for status in ["running", "stale"] {
            let mut app = fixture();
            let project = &mut app.snapshot.as_mut().unwrap()["projects"][0];
            project["status"] = json!(status);
            project["phase_progress_counts"] = json!({
                "basis":"file_cards_usable", "unit":"files", "scope":"registered_files",
                "completed":8, "total":20
            });
            project["overall_progress_pct"] = json!(61.0);
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let size = egui::vec2(1280.0, 900.0);
            let _ = frame(&mut app, &ctx, size, true, vec![]);
            let output = frame(&mut app, &ctx, size, true, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let has_measurement = |needle: &str| tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::ProgressIndicator
                    && node.label().is_some_and(|label| label.contains(needle))
            });
            assert_eq!(has_measurement("61%"), status == "running");
            assert_eq!(has_measurement("8/20"), status == "running");
            if status == "running" {
                let top = |text: &str| tree.nodes.iter().filter_map(|(_, node)| {
                    node.label().or_else(|| node.value()).is_some_and(|s| s.contains(text))
                        .then(|| node.bounds()).flatten().map(|bounds| bounds.y0)
                }).reduce(f64::min).unwrap_or_else(|| panic!("Missing {text}"));
                assert!(top("8/20") < top("Preprocessing details"));
                assert!(top("Open project: Shared — /repo/alpha/shared") < top("8/20"));
            }
        }
    }

    #[test]
    fn stored_vectors_keep_zero_measurements_distinct_from_unknown_counts() {
        assert_eq!(stored_vector_counts(&json!({"state":"measured","vectors":0,"empty":0})), Some((0, 0)));
        assert_eq!(stored_vector_counts(&json!({"state":"measured","vectors":6,"empty":2})), Some((6, 2)));
        for row in [
            json!({"state":"unknown","vectors":2,"empty":1}),
            json!({"state":"measured","vectors":4}),
            json!({"state":"measured","vectors":u64::MAX,"empty":1}),
        ] {
            assert_eq!(stored_vector_counts(&row), None);
        }
    }

    #[test]
    fn project_phase_files_need_matching_counts_and_never_estimate_completion() {
        let mut row = json!({"phase":"code_index","phase_progress_measured":true,"files":5695,"code_index_files":5694,
            "phase_progress_counts":{"basis":"code_indexed","unit":"files",
                "scope":"registered_files","completed":5694,"total":5695}});
        assert_eq!(phase_files(&row).as_deref(), Some("5694/5695"));
        row["phase_progress_counts"] = Value::Null;
        assert_eq!(phase_files(&row), None);
        row["phase_progress_counts"] = json!({"basis":"code_indexed","unit":"files",
            "scope":"registered_files","completed":5696,"total":5695});
        assert_eq!(phase_files(&row), None);
        let rag = json!({"phase":"rag", "phase_progress_measured":true, "files":100, "rag_files":60, "rag_indexed_files":45,
            "phase_progress_counts":{"basis":"rag_file_refs_synced","unit":"files",
                "scope":"registered_files","completed":60,"total":100}});
        assert_eq!(phase_files(&rag).as_deref(), Some("60/100"));
        assert!(repeats_phase_count(&rag, "RAG-synced files: 60/100 files (60.0%)"));
        assert!(!repeats_phase_count(&rag, "RAG-synced files: 60/100 files (60.0%) · pending"));
        let mut warned = rag.clone();
        let notice = "RAG-synced files: 60/100 files (60.0%) · 1 card enrichment outcomes unknown";
        assert!(!repeats_phase_count(&warned, notice));
        warned["file_card_failure_reasons"] = json!({"outcome_unknown": 1});
        assert!(repeats_phase_count(&warned, notice));
        assert!(!repeats_phase_count(&warned, &format!("{notice} · pending")));
        warned["file_card_failure_reasons"]["outcome_unknown"] = json!(2);
        assert!(!repeats_phase_count(&warned, notice));
        assert!(!repeats_phase_count(&rag, "RAG-synced files: 40/100 files (40.0%)"));
        assert_eq!(phase_files(&json!({"phase":"rag", "files":100, "rag_indexed_files":45})), None);
        row["phase_progress_counts"]["basis"] = json!("hashed");
        row["phase_progress_counts"]["completed"] = json!(12);
        assert_eq!(phase_files(&row), None);
        let mut unmeasured = rag;
        unmeasured["phase_progress_measured"] = json!(false);
        assert_eq!(phase_files(&unmeasured), None);
    }

    #[test]
    fn selected_project_missing_shows_recovery_action_and_preserves_error_details() {
        let mut app = fixture();
        app.repo = "/nonexistent-project-ui-test-root".into();
        app.response_error = Some(feedback::Failure::new(
            "Knowledge catalog",
            "[WinError 3] The system cannot find the path specified: '/nonexistent-project-ui-test-root'",
        ));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let output = frame(&mut app, &ctx, egui::vec2(390.0, 700.0), false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Selected project unavailable"));
        assert!(labels.contains(&"Select another project"));
        assert!(labels.contains(&"Error details"));
        assert!(!labels.contains(&"Index inventory"));
        assert!(app
            .response_error
            .as_ref()
            .unwrap()
            .selected_project_unavailable_for(&app.repo),);
    }

    fn frame(
        app: &mut Desktop,
        ctx: &egui::Context,
        size: egui::Vec2,
        full_window: bool,
        events: Vec<egui::Event>,
    ) -> egui::FullOutput {
        crate::run_ui_frame(
            ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            },
            |ui| {
                if full_window {
                    app.render_ui(ui);
                } else {
                    app.projects(ui, ctx);
                }
            },
        )
    }

    fn click_project_button(app: &mut Desktop, ctx: &egui::Context, size: egui::Vec2, label: &str) {
        let _ = click_project_button_output(app, ctx, size, label);
    }

    fn click_project_button_output(
        app: &mut Desktop, ctx: &egui::Context, size: egui::Vec2, label: &str,
    ) -> egui::FullOutput {
        let _ = frame(app, ctx, size, false, vec![]);
        let output = frame(app, ctx, size, false, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing project action {label}"));
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let pointer_events = |pressed| vec![
            egui::Event::PointerMoved(pos),
            egui::Event::PointerButton {
                pos,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            },
        ];
        let _ = frame(app, ctx, size, false, pointer_events(true));
        frame(app, ctx, size, false, pointer_events(false))
    }

    #[test]
    fn paged_refresh_rechecks_selected_registration_before_indexing() {
        let mut app = fixture();
        let selected = std::env::temp_dir().to_string_lossy().into_owned();
        app.repo = selected.clone();
        app.project_page = 1;
        let mut projects: Vec<_> = (0..PROJECT_PAGE_SIZE)
            .map(|index| json!({"root":format!("/repo/project-{index:03}"), "status":"ready"}))
            .collect();
        projects.push(json!({"root":selected, "status":"ready", "root_available":true}));
        app.snapshot = Some(json!({"success":true, "projects":projects}));
        assert_eq!(app.selected_indexing_actions(), (true, true));
        app.project_page = 0;
        assert_eq!(app.selected_indexing_actions(), (true, true));

        app.snapshot.as_mut().unwrap()["next_offset"] = json!(101);
        assert_eq!(app.selected_indexing_actions(), (false, false));
        app.snapshot.as_mut().unwrap()["next_offset"] = Value::Null;
        app.snapshot.as_mut().unwrap()["projects"][PROJECT_PAGE_SIZE]["status"] = json!("missing");
        assert_eq!(app.selected_indexing_actions(), (false, false));
        app.snapshot.as_mut().unwrap()["projects"].as_array_mut().unwrap().pop();
        assert_eq!(app.selected_indexing_actions(), (true, false));
        assert_eq!(app.repo, selected);
        assert!(app.pending.is_none());
    }

    #[test]
    fn incomplete_inventory_and_failed_reads_do_not_enable_selected_actions() {
        let mut app = fixture();
        app.repo = std::env::temp_dir().to_string_lossy().into_owned();
        for (field, value) in [
            ("partial", json!(true)),
            ("complete", json!(false)),
            ("has_more", json!(true)),
            ("total_projects", json!(2)),
            ("success", json!(false)),
        ] {
            for projects in [json!([]), json!([{"root":app.repo, "status":"ready"}])] {
                let mut snapshot = json!({"success":true, "projects":projects});
                snapshot[field] = value.clone();
                app.snapshot = Some(snapshot);
                assert_eq!(app.selected_indexing_actions(), (false, false), "{field}");
            }
        }
        app.snapshot = Some(json!({"success":true}));
        assert_eq!(app.selected_indexing_actions(), (false, false));
        app.snapshot = None;
        app.response_error = Some(feedback::Failure::new("Projects", "Read failed"));
        assert_eq!(app.selected_indexing_actions(), (false, false));

        // A newly chosen local folder has no inventory or failed read yet.
        app.response_error = None;
        assert_eq!(app.selected_indexing_actions(), (true, false));
    }

    #[test]
    fn cancel_indexing_requires_confirmation_for_selected_project() {
        let mut app = fixture();
        app.repo = "/repo/alpha/shared".into();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 700.0);
        click_project_button(&mut app, &ctx, size, "Indexing controls");
        click_project_button(&mut app, &ctx, size, "Cancel indexing (keep cache)");
        let pending = app.pending.as_ref().expect("Cancellation requires confirmation");
        assert_eq!(pending.payload, json!({"op":"project", "args":{
            "root":"/repo/alpha/shared", "action":"cancel", "confirmed":true
        }}));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn cleanup_missing_is_accessible_and_waits_for_confirmation() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 700.0);

        click_project_button(&mut app, &ctx, size, "Indexing controls");
        click_project_button(&mut app, &ctx, size, "Cleanup missing");

        let pending = app
            .pending
            .as_ref()
            .expect("Cleanup must request confirmation");
        assert_eq!(pending.label, "Cleanup missing");
        assert_eq!(
            pending.payload,
            json!({
                "op":"global_preprocess",
                "args":{"action":"cleanup_deleted", "confirmed":true}
            })
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn compact_project_library_keeps_first_workspace_action_and_path_visible() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["files"] = json!(1);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        for label in [
            "Open project: Shared — /repo/alpha/shared",
            "Project knowledge: Shared — /repo/alpha/shared",
        ] {
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 444.0,
                "Primary project action must fit: {label} {bounds:?}"
            );
        }
        let (clip, text) = output
            .shapes
            .iter()
            .find_map(|clipped| {
                if let egui::Shape::Text(shape) = &clipped.shape {
                    if shape.galley.job.text == "/repo/alpha/shared" {
                        return Some((
                            clipped.clip_rect,
                            shape.galley.rect.translate(shape.pos.to_vec2()),
                        ));
                    }
                }
                None
            })
            .expect("The exact project path must be painted");
        assert!(
            clip.contains_rect(text),
            "The identifying path must be fully visible: {clip:?}, {text:?}"
        );
        assert!(
            !tree
                .nodes
                .iter()
                .any(|(_, node)| node.label() == Some("Previous page")),
            "One-page inventories should not spend space on pagination"
        );
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Indexing · File processing · Overall progress: 40%")
        }), "Compact measured phase remains available to assistive technology");
        assert!(output.shapes.iter().any(|clipped| {
            matches!(&clipped.shape, egui::Shape::Text(text)
                if text.galley.job.text == "Indexing · 40%"
                    && clipped.clip_rect.contains_rect(text.galley.rect.translate(text.pos.to_vec2())))
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn project_toolbar_shows_open_search_and_summary_without_extra_header_rows() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1200.0, 760.0);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = |label: &str| {
            tree.nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing Projects control or summary: {label}"))
        };
        let open = bounds("Open folder…");
        let controls = bounds("Indexing controls");
        let summary = bounds("2 projects loaded · Projects indexing in progress: 1");
        let indexing = bounds("Indexing enabled");
        let search = bounds("Find project");
        for header in [controls, summary, indexing] {
            assert!(
                (((header.y0 + header.y1) - (open.y0 + open.y1)) / 2.0).abs() <= 24.0,
                "Summary and controls should share compact header row: {open:?}, {header:?}"
            );
        }
        assert!(search.y0 > open.y0, "Search remains visible below header row");
        for control in ["Status", "Sort projects", "Group worktrees"] {
            let direct = bounds(control);
            assert!((direct.y0 - search.y0).abs() <= 24.0, "{control}: {direct:?}, {search:?}");
        }
    }

    #[test]
    fn czech_project_toolbar_keeps_direct_controls_on_the_search_row() {
        let mut app = fixture();
        app.locale = crate::settings::Locale::Czech;
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1200.0, 760.0);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = |label: &str| {
            tree.nodes.iter().find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing Projects control: {label}"))
        };
        let search = bounds("Naj\u{ed}t projekt");
        let status = bounds("Stav");
        let sort = bounds("Se\u{159}adit projekty");
        let group = bounds("Seskupit pracovn\u{ed} stromy");
        for control in [status, sort, group] {
            assert!((control.y0 - search.y0).abs() <= 24.0, "{control:?}, {search:?}");
        }
        assert!(search.x0 < status.x0 && status.x0 < sort.x0 && sort.x0 < group.x0);
    }

    #[test]
    fn project_toolbar_separates_actions_status_and_search_at_compact_width() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 600.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = |label: &str| {
            tree.nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing Projects control or summary: {label}"))
        };
        let open = bounds("Open folder…");
        let controls = bounds("Indexing controls");
        let summary = bounds("2 projects loaded · Projects indexing in progress: 1");
        let indexing = bounds("Indexing enabled");
        let search = bounds("Find project");
        assert!(
            (((controls.y0 + controls.y1) - (open.y0 + open.y1)) / 2.0).abs() <= 24.0,
            "Project actions stay together: {open:?}, {controls:?}"
        );
        assert!(
            summary.y0 >= controls.y1,
            "Counts start below the project actions: {controls:?}, {summary:?}"
        );
        assert!(
            indexing.y0 >= summary.y0 - 4.0,
            "Indexing state stays with the count summary: {summary:?}, {indexing:?}"
        );
        assert!(
            search.y0 > summary.y0 && search.y0 > indexing.y0,
            "Search has its own row below status: {summary:?}, {indexing:?}, {search:?}"
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn project_toolbar_suppresses_known_zero_counts_and_keeps_idle_states_explicit() {
        let mut app = fixture();
        let projects = app.snapshot.as_mut().unwrap()["projects"].as_array_mut().unwrap();
        for project in projects {
            project["status"] = json!("complete");
            project["phase"] = json!("complete");
        }
        app.snapshot.as_mut().unwrap()["paused"] = json!(true);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = frame(&mut app, &ctx, egui::vec2(800.0, 600.0), true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"2 projects loaded"));
        assert!(labels.contains(&"Indexing paused"));
        assert!(!labels.iter().any(|label| {
            label.contains("0 indexing") || label.contains("0 need attention")
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn offline_project_workspace_renders_recorded_state_without_live_progress() {
        let mut app = fixture();
        app.locale = crate::settings::Locale::English;
        let snapshot = app.snapshot.as_mut().unwrap();
        snapshot["snapshot_stale"] = json!(true);
        snapshot["desktop_read_source"] = json!("local_registry_hub_unavailable");
        let project = &mut snapshot["projects"][0];
        project["recorded_status"] = json!("paused");
        project["status"] = json!("unavailable");
        project["error_code"] = json!("checkpoint_outcome_unknown");
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = frame(&mut app, &ctx, egui::vec2(1200.0, 760.0), true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"Local registry. Hub is unavailable; progress is not live."));
        assert!(labels.contains(&"Recorded state: Paused"));
        assert!(labels.contains(&"Indexing was interrupted. Inspect the checkpoint before resuming."));
        assert!(!labels.iter().any(|label| label.starts_with("Overall progress:")));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn project_toolbar_marks_stale_status_counts_unavailable() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["snapshot_stale"] = json!(true);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = frame(&mut app, &ctx, egui::vec2(800.0, 600.0), true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"2 projects loaded · Status counts unavailable"));
        assert!(labels.contains(&"Global indexing status unknown"));
        assert!(!labels.iter().any(|label| {
            label.contains("0 indexing") || label.contains("0 need attention")
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn preprocessing_route_guidance_is_bounded_and_localized() {
        use crate::settings::Locale;
        let project = json!({"preprocessing_route_error":"registered_preprocessing_cpu_route_unavailable"});
        assert!(project_preprocessing_route_guidance(Locale::English, &project).unwrap().contains("model files"));
        assert!(project_preprocessing_route_guidance(Locale::Czech, &project).unwrap().contains("Zkontrolujte"));
        assert!(project_preprocessing_route_guidance(Locale::Czech, &json!({"preprocessing_route_error":"private"})).is_none());
    }

    #[test]
    fn indexing_errors_explain_unsafe_resume_in_both_languages() {
        use crate::settings::Locale;
        for locale in [Locale::English, Locale::Czech] {
            assert!(project_index_error_explanation(locale, "rag_outcome_unknown").is_some());
            assert!(project_index_error_explanation(locale, "rag_embedding_incomplete").is_some());
            for code in ["storage_full", "storage_busy", "storage_corrupt", "access_denied", "file_not_found",
                         "operation_timeout", "project_retry_state_unreadable", "project_stats_unreadable"] {
                assert!(project_index_error_explanation(locale, code).is_some());
            }
            assert!(project_index_error_explanation(locale, "other_error").is_none());
        }
        assert!(project_index_error_explanation(Locale::Czech, "rag_outcome_unknown")
            .unwrap().contains("GPU"));
        assert!(project_index_error_explanation(Locale::Czech, "project_retry_state_unreadable")
            .unwrap().contains("čas"));
    }

    #[test]
    fn paused_project_shows_only_observed_finishing_checkpoint() {
        use crate::settings::Locale;
        for (locale, expected) in [
            (Locale::English, "Finishing the current checkpoint. No new work will be scheduled."),
            (Locale::Czech, "Dokončuje se aktuální krok. Nová práce se nenaplánuje."),
        ] {
            for state in ["executing", "idle", "unknown", "reserved"] {
                let mut app = fixture();
                app.locale = locale;
                app.snapshot.as_mut().unwrap()["projects"][0] = json!({
                    "project":"Shared", "root":"/repo/alpha/shared", "status":"paused",
                    "paused":true, "step_activity":{"state":state, "phase":"hash"}
                });
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = frame(&mut app, &ctx, egui::vec2(1200.0, 760.0), false, vec![]);
                let labels = output.platform_output.accesskit_update.unwrap().nodes;
                let visible = labels.iter().any(|(_, node)| node.label().or_else(|| node.value()) == Some(expected));
                assert_eq!(visible, state == "executing", "state={state}");
            }
        }
    }

    #[test]
    fn interrupted_checkpoint_guidance_renders_in_project_card() {
        use crate::settings::Locale;
        for (locale, expected) in [
            (Locale::English, "Indexing was interrupted. Inspect the checkpoint before resuming."),
            (Locale::Czech, "Indexování bylo přerušeno. Před obnovením zkontrolujte poslední uložený stav."),
        ] {
            for waiting in [false, true] {
                let mut app = fixture();
                app.locale = locale;
                app.snapshot.as_mut().unwrap()["projects"][0] = json!({
                    "project":"Shared", "root":"/repo/alpha/shared",
                    "status": if waiting { "waiting" } else { "error" },
                    "paused": !waiting, "waiting": waiting,
                    "error_code":"checkpoint_outcome_unknown",
                    "recovery_action":"inspect_unknown_outcome"
                });
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = frame(&mut app, &ctx, egui::vec2(1200.0, 760.0), false, vec![]);
                let tree = output.platform_output.accesskit_update.unwrap();
                let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
                assert!(labels.iter().any(|label| label.contains(expected)),
                    "Checkpoint guidance missing for waiting={waiting}: {labels:?}");
            }
        }
    }

    #[test]
    fn waiting_project_keeps_single_status_and_reason_visible() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0] = json!({
            "project":"Shared",
            "root":"/repo/alpha/shared",
            "status":"running",
            "waiting":true,
            "waiting_reason":"Waiting for preprocessing slot (max 6)"
        });
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = frame(&mut app, &ctx, egui::vec2(1200.0, 760.0), false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        let name_top = output.shapes.iter().find_map(|clipped| match &clipped.shape {
            egui::Shape::Text(text) if text.galley.job.text == "Shared" => {
                Some(text.galley.rect.translate(text.pos.to_vec2()).top())
            }
            _ => None,
        }).expect("Project name remains visible");
        let reason_tops: Vec<_> = output.shapes.iter().filter_map(|clipped| match &clipped.shape {
            egui::Shape::Text(text) if text.galley.job.text == "Preprocessing slot" => {
                Some(text.galley.rect.translate(text.pos.to_vec2()).top())
            }
            _ => None,
        }).collect();
        assert!(labels.contains(&"Waiting"));
        assert!(labels.iter().any(|label| label.contains("Waiting for preprocessing slot (max 6)")));
        assert_eq!(reason_tops.len(), 1, "Concise waiting reason appears once");
        assert!(reason_tops[0] >= name_top && reason_tops[0] - name_top < 70.0,
            "Waiting reason stays in the project card: {name_top:?}, {reason_tops:?}");
    }

    #[test]
    fn project_cards_keep_multiple_open_actions_visible() {
        for (size, expected) in [(egui::vec2(1200.0, 760.0), 4), (egui::vec2(800.0, 600.0), 2)] {
            let mut app = fixture();
            let projects: Vec<_> = (0..10)
                .map(|index| {
                    json!({
                        "project":format!("Project {index}"),
                        "root":format!("/repo/projects/project-{index}"),
                        "root_available":true,
                        "status":"complete",
                        "phase":"complete"
                    })
                })
                .collect();
            app.snapshot = Some(json!({
                "success":true,"enabled":true,"paused":false,"projects":projects
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let _ = frame(&mut app, &ctx, size, true, vec![]);
            let output = frame(&mut app, &ctx, size, true, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let visible = tree
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node
                            .label()
                            .is_some_and(|label| label.starts_with("Open project: Project "))
                        && node
                            .bounds()
                            .is_some_and(|bounds| bounds.y1 <= f64::from(size.y - 56.0))
                })
                .count();
            assert!(
                visible >= expected,
                "Expected at least {expected} compact project rows at {:?}, got {visible}",
                size
            );
        }
    }

    #[test]
    fn wide_project_row_keeps_measured_summary_together_and_visible() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let size = egui::vec2(1200.0, 700.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let text_bounds = |expected: &str| {
            output
                .shapes
                .iter()
                .filter_map(|clipped| match &clipped.shape {
                    egui::Shape::Text(text) if text.galley.job.text == expected => {
                        let bounds = text.galley.rect.translate(text.pos.to_vec2());
                        clipped.clip_rect.contains_rect(bounds).then_some(bounds)
                    }
                    _ => None,
                })
                .min_by(|left, right| left.top().total_cmp(&right.top()))
                .unwrap_or_else(|| panic!("Missing visible project summary {expected}"))
        };

        let name = text_bounds("Shared");
        let status = text_bounds("Indexing");
        let ready = text_bounds("Ready");
        let phase = text_bounds("File processing");
        let overall = text_bounds("Overall progress");
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let root_bounds = |root: &str| {
            let expected = format!("Project root: {root}");
            tree.nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(expected.as_str()))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing accessible project root: {root}"))
        };
        let alpha_path = root_bounds("/repo/alpha/shared");
        let beta_path = root_bounds("/repo/beta/shared");
        assert!(
            (alpha_path.x0 - beta_path.x0).abs() <= 1.0,
            "Folder column should align across rows: {alpha_path:?}, {beta_path:?}"
        );
        assert!(
            (status.left() - ready.left()).abs() <= 1.0,
            "Status column should align across rows: {status:?}, {ready:?}"
        );
        assert!((status.center().y - name.center().y).abs() <= 4.0,
            "Project status belongs beside its name: {name:?}, {status:?}");
        assert!(phase.top() > name.bottom() && phase.top() - name.bottom() < 65.0,
            "Measured phase belongs below the project identity: {name:?}, {phase:?}");
        assert!(overall.left() > phase.right(), "Overall progress belongs beside the phase, not in its label");
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(
            labels.contains(&"File processing") && labels.contains(&"Overall progress: 40%"),
            "The current phase and overall progress have distinct names: {labels:?}"
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn medium_project_row_keeps_measured_progress_with_status_and_full_actions() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let size = egui::vec2(695.0, 700.0);
        let _ = frame(&mut app, &ctx, size, false, vec![]);
        let output = frame(&mut app, &ctx, size, false, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = |label: &str| {
            tree.nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing accessible project detail: {label}"))
        };
        let status_progress = bounds("Indexing · File processing · Overall progress: 40%");
        for label in [
            "Open project: Shared — /repo/alpha/shared",
            "Project knowledge: Shared — /repo/alpha/shared",
        ] {
            let action = bounds(label);
            assert!(
                action.x0 >= 0.0 && action.x1 <= f64::from(size.x),
                "Project actions keep full labels and fit at 695pt: {label} {action:?}"
            );
            let action_center = (action.y0 + action.y1) / 2.0;
            let status_center = (status_progress.y0 + status_progress.y1) / 2.0;
            assert!(
                (action_center - status_center).abs() <= 6.0,
                "Project actions, state and measured percent share one row: {label} {action:?}, {status_progress:?}"
            );
        }
        let visible_status_progress_labels = output
            .shapes
            .iter()
            .filter(|clipped| matches!(&clipped.shape, egui::Shape::Text(text)
                if text.galley.job.text == "Indexing · 40%"
                    && clipped.clip_rect.contains_rect(text.galley.rect.translate(text.pos.to_vec2()))))
            .count();
        assert_eq!(visible_status_progress_labels, 1, "State badge shows measured percent once");
        assert!(app.operations.is_empty());
    }

    #[test]
    fn selected_project_has_localized_name_indicator_without_wrapped_badge() {
        let mut app = fixture();
        app.locale = crate::settings::Locale::Czech;
        app.repo = "/repo/alpha/shared".into();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let size = egui::vec2(696.0, 600.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Aktuální: Shared"));
        assert!(!labels.contains(&"Aktuální"));
        assert!(labels.contains(&"Otevřít projekt: Shared — /repo/alpha/shared"));
        let selected_name_bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.label().or_else(|| node.value()) == Some("Aktuální: Shared")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Selected project name keeps its localized accessible label");

        let status_bounds = output.shapes.iter().find_map(|clipped| match &clipped.shape {
            egui::Shape::Text(text) if text.galley.job.text == "Indexuje se"
                || text.galley.job.text.starts_with("Indexuje se ·") => {
                Some(text.galley.rect.translate(text.pos.to_vec2()))
            }
            _ => None,
        }).expect("Localized project status remains visible");
        assert!(status_bounds.width() >= 48.0 && status_bounds.height() <= 20.0,
            "Status badge text must stay horizontal: {status_bounds:?}");
        assert!((f64::from(status_bounds.top()) - selected_name_bounds.y0).abs() <= 6.0,
            "Selection marker stays on project row: {status_bounds:?}, {selected_name_bounds:?}");
        assert!(app.operations.is_empty());
    }

    #[test]
    fn narrow_project_row_keeps_identity_status_and_primary_actions_accessible() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(390.0, 700.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.value().or_else(|| node.label()) == Some("Indexing")));

        for label in [
            "Open project: Shared — /repo/alpha/shared",
            "Project knowledge: Shared — /repo/alpha/shared",
        ] {
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= 390.0 && bounds.y1 <= 700.0,
                "Project action must remain visible at 390px: {label} {bounds:?}"
            );
        }
        let text_bounds = |expected: &str| {
            output
                .shapes
                .iter()
                .filter_map(|clipped| match &clipped.shape {
                    egui::Shape::Text(text) if text.galley.job.text == expected => {
                        let bounds = text.galley.rect.translate(text.pos.to_vec2());
                        let painted = bounds.intersect(clipped.clip_rect);
                        painted.is_positive().then_some(painted)
                    }
                    _ => None,
                })
                .collect::<Vec<_>>()
        };
        let button_top = |label: &str| {
            tree.nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .map(|bounds| bounds.y0)
                .unwrap_or_else(|| panic!("Missing button {label}"))
        };
        let name_bounds = text_bounds("Shared");
        let path_bounds = text_bounds("/repo/alpha/shared");
        let status_bounds = text_bounds("Indexing");
        let path_center = path_bounds
            .iter()
            .map(|bounds| bounds.center().y)
            .min_by(f32::total_cmp)
            .expect("Project row paints its disambiguating path");
        let nearest_center = |bounds: &[egui::Rect]| {
            bounds
                .iter()
                .min_by(|left, right| {
                    (left.center().y - path_center)
                        .abs()
                        .total_cmp(&(right.center().y - path_center).abs())
                })
                .map(|bounds| bounds.center().y)
        };
        let name_center = nearest_center(&name_bounds).expect("Project name remains painted");
        let status_center = nearest_center(&status_bounds)
            .expect("Project row paints its state beside the identity");
        let open_top = button_top("Open project: Shared — /repo/alpha/shared");
        let knowledge_top = button_top("Project knowledge: Shared — /repo/alpha/shared");
        assert!(
            (name_center - status_center).abs() <= 8.0,
            "Name and state share a visual row: name={name_center}, status={status_center}"
        );
        assert!(path_bounds.iter().any(|bounds| bounds.is_positive()));
        assert!(
            f64::from(path_center) <= open_top,
            "Primary action must follow project identity"
        );
        assert!(
            open_top <= knowledge_top,
            "Open action must lead secondary knowledge action"
        );
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.value().or_else(|| node.label()) == Some("Project root: /repo/alpha/shared")
        }));
        assert!(output.shapes.iter().any(|clipped| {
            matches!(&clipped.shape, egui::Shape::Text(text)
                if text.galley.job.text == "/repo/alpha/shared"
                    && clipped.clip_rect.contains_rect(text.galley.rect.translate(text.pos.to_vec2())))
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn missing_project_remains_visible_without_enabling_workspace_navigation() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Open project: Shared — /repo/alpha/shared") && node.is_disabled()
        }));
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some("Folder missing")
            }),
            "Missing-folder status is absent from the accessible tree: {:?}",
            tree.nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>()
        );
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label()
                .or_else(|| node.value())
                .is_some_and(|label| label.starts_with("Folder missing · "))
        }), "Missing-folder state must not claim current progress");
    }

    #[test]
    fn missing_project_offers_direct_registered_project_picker() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 720.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let choose = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Choose another project")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Missing projects expose a direct project-switch action");
        let pos = egui::pos2(
            ((choose.x0 + choose.x1) / 2.0) as f32,
            ((choose.y0 + choose.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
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
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(app.shell.project_open);
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Select a registered project")
        }));
        assert!(app.operations.is_empty(), "Opening the picker must not trigger an inventory read");
    }

    #[test]
    fn missing_project_reload_is_accessible_deduplicated_and_restores_open_action() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 720.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let reload = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Reload projects")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Missing projects expose an accessible reload action");
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Registered folders are missing. Restore and reload them, or choose another project.")
        }));
        let pos = egui::pos2(
            ((reload.x0 + reload.x1) / 2.0) as f32,
            ((reload.y0 + reload.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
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
        assert_eq!(
            app.operations
                .iter()
                .filter(|operation| operation.label == "Projects")
                .count(),
            1,
            "Reload submits one Projects inventory request"
        );

        // The real worker can finish before the next frame. Control the reply
        // so the loading and recovery states each render at least once.
        let operation = app
            .operations
            .iter_mut()
            .find(|operation| operation.label == "Projects")
            .unwrap();
        let (sender, receiver) = std::sync::mpsc::channel();
        operation.receiver = receiver;
        let request_id = operation.request_id;
        let scope_id = operation.scope_id;

        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Reload projects")
                && node.is_disabled()
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Loading your projects…")
        }));

        let mut recovered = app.snapshot.clone().unwrap();
        recovered["projects"][0]["root_available"] = json!(true);
        sender
            .send(crate::Completed {
                request_id,
                scope_id,
                view_id: app.view_id,
                label: "Projects".into(),
                result: Ok(recovered),
                probe: false,
                live: false,
            })
            .unwrap();
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project: Shared — /repo/alpha/shared")
                && !node.is_disabled()
        }));
    }

    #[test]
    fn missing_roots_are_separated_and_large_missing_section_starts_collapsed() {
        let mut app = fixture();
        let projects = app.snapshot.as_mut().unwrap()["projects"]
            .as_array_mut()
            .unwrap();
        projects[0]["root_available"] = json!(false);
        projects[1]["root_available"] = json!(false);
        for index in 0..3 {
            let mut project = projects[0].clone();
            project["root"] = json!(format!("/repo/missing-{index}"));
            projects.push(project);
        }
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 700.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| { node.label() == Some("Missing folders · 5") }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Open project: Shared — /repo/alpha/shared")
        }));
    }

    #[test]
    fn project_groups_use_repository_identity_and_never_project_name_alone() {
        let groups = records::group_project_rows(
            vec![
                json!({"project":"Shared", "root":"/repo/one"}),
                json!({"project":"Shared", "root":"/repo/two"}),
                json!({"project":"Other", "root":"/worktrees/feature", "git_common_dir":"/repo/.git"}),
                json!({"project":"Different display name", "root":"/repo", "git_common_dir":"/repo/.git"}),
            ],
            true,
        );
        let mut sizes = groups.iter().map(Vec::len).collect::<Vec<_>>();
        sizes.sort_unstable();
        assert_eq!(sizes, [1, 1, 2]);
    }

    #[test]
    fn canonical_group_pagination_keeps_all_seventy_two_roots_on_one_page() {
        let projects = (0..72)
            .map(|index| {
                json!({
                    "project":"Hub",
                    "root":format!("/worktrees/hub-{index}"),
                    "git_common_dir":"/hub/.git",
                    "is_worktree":true,
                    "root_available":true
                })
            })
            .collect();
        let groups = records::group_project_rows(projects, true);
        let page_range = records::project_page_range(groups.len(), 0, PROJECT_PAGE_SIZE);
        let page_roots = groups[page_range].iter().map(Vec::len).sum::<usize>();
        assert_eq!(groups.len(), 1);
        assert_eq!(page_roots, 72);
    }

    #[test]
    fn project_folder_observations_probe_each_exact_root_once_per_render() {
        let mut observations = BTreeMap::new();
        let mut calls = 0;
        for index in 0..6 {
            let root = format!("missing-{index}");
            for _ in 0..4 {
                assert!(!observe_project_folder(&mut observations, &root, |_| {
                    calls += 1;
                    false
                }));
            }
        }
        assert_eq!(calls, 6);
        assert!(observe_project_folder(&mut observations, "recovered", |_| {
            calls += 1;
            true
        }));
        assert!(observe_project_folder(&mut observations, "recovered", |_| {
            panic!("same render must reuse the observed root")
        }));
        assert_eq!(calls, 7);
        let mut next_render = BTreeMap::new();
        assert!(!observe_project_folder(&mut next_render, "recovered", |_| {
            calls += 1;
            false
        }));
        assert_eq!(calls, 8);
    }

    #[test]
    fn explicit_missing_status_is_classified_as_missing_even_when_root_is_available() {
        assert!(project_is_missing(
            &json!({"root_available":true, "status":"missing"})
        ));
        assert!(project_is_missing(
            &json!({"root_available":false, "status":"ready"})
        ));
        assert!(!project_is_missing(
            &json!({"root_available":true, "status":"ready"})
        ));
    }

    #[test]
    fn same_name_projects_open_the_exact_root_from_their_own_card() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 900.0);
        let _ = frame(&mut app, &ctx, size, false, vec![]);
        let output = frame(&mut app, &ctx, size, false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let buttons = tree
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node
                        .label()
                        .is_some_and(|label| label.starts_with("Open project: Shared — "))
            })
            .collect::<Vec<_>>();
        assert_eq!(buttons.len(), 2);
        assert_ne!(
            buttons[0].0, buttons[1].0,
            "Project roots must provide distinct widget identities"
        );
        let bounds = buttons
            .iter()
            .find(|(_, node)| node.label() == Some("Open project: Shared — /repo/beta/shared"))
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                false,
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
        assert_eq!(app.repo, "/repo/beta/shared");
        assert_eq!(app.current(), "Overview");
        assert!(
            app.pending.is_none(),
            "Opening a workspace must not stage a mutation"
        );
    }

    #[test]
    fn long_unicode_windows_project_path_is_compact_but_keeps_exact_identity() {
        let mut app = fixture();
        let root = r"C:\Users\FixtureUser\资料\非常長いプロジェクト名\nested-checkout-location-name\Répô\東京\repo";
        app.snapshot.as_mut().unwrap()["projects"][0]["root"] = json!(root);
        let preview = project_path_row_preview(root);
        assert!(preview.starts_with("…\\"));
        assert!(preview.chars().count() <= 28);
        assert!(preview.ends_with("東京\\repo"));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 900.0);
        let _ = frame(&mut app, &ctx, size, false, vec![]);
        let output = frame(&mut app, &ctx, size, false, vec![]);
        assert!(output.shapes.iter().any(|clipped| matches!(
            &clipped.shape,
            egui::Shape::Text(text) if text.galley.job.text == preview
        )));
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(format!("Open project: Shared — {root}").as_str())
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Open project action retains the exact root identity");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                false,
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
        assert_eq!(app.repo, root);
    }

    #[test]
    fn project_context_actions_resolve_to_existing_views() {
        for target in [
            "Overview",
            "Project config",
            "Plans",
            "Tasks",
            "Run history",
            "Memory",
            "Incidents",
            "Worktrees",
            "Endpoint analytics",
        ] {
            assert!(
                view_destination(target).is_some(),
                "missing project target: {target}"
            );
        }
    }
}
