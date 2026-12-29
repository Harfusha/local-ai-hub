use super::super::*;
use crate::knowledge_workflow::{choice_labels, editor, graph_restart_query, Section, RESUMED_TASK_LABEL, TASKS_LABEL};

#[path = "i18n/knowledge.rs"]
mod translations;
#[path = "knowledge_flow.rs"]
mod knowledge_flow;

#[derive(Clone, Copy)]
enum KnowledgeEnum {
    RecordKind,
    Layer,
    Freshness,
    EditorMode,
}

fn knowledge_rag_result_path(locale: crate::settings::Locale, root: &str, path: &str) -> String {
    let path = path.replace('\\', "/");
    let root = root.replace('\\', "/").trim_end_matches('/').to_owned();
    if path.split('/').any(|part| part == "..") {
        return translations::text(locale, "Path is outside the selected project").into();
    }
    if path
        .get(..root.len())
        .is_some_and(|prefix| prefix.eq_ignore_ascii_case(&root))
        && path
            .as_bytes()
            .get(root.len())
            .is_none_or(|separator| *separator == b'/')
    {
        let relative = path[root.len()..].trim_start_matches('/');
        return if relative.is_empty() {
            translations::text(locale, "Project root").into()
        } else {
            relative.into()
        };
    }
    let is_absolute = path.starts_with('/') || path.as_bytes().get(1) == Some(&b':');
    if is_absolute {
        translations::text(locale, "Path is outside the selected project").into()
    } else {
        path
    }
}

fn rag_response_has_fallback(response: &Value, code: &str) -> bool {
    response["fallback"].as_str() == Some(code) || response["fallbacks"].as_array()
        .is_some_and(|codes| codes.iter().any(|entry| entry.as_str() == Some(code)))
}

fn rag_reranking_summary(response: &Value) -> (&'static str, bool) {
    let component = response["component_status"]["reranker"].as_str();
    let heuristic = rag_response_has_fallback(response, "heuristic_rerank");
    let failed = rag_response_has_fallback(response, "reranker");
    let requested = response["desktop_reranker_requested"].as_bool();
    let reranked = response["reranked"].as_bool();
    if requested == Some(false) && reranked == Some(true) {
        return ("Model reranking not reported", false);
    }
    let lexical = matches!(response["retrieval_mode"].as_str(), Some("lexical" | "lexical_fallback"))
        || response["semantic_fallback_used"] == true || response["result_source"] == "lexical_fallback";
    if requested == Some(true) && !heuristic && !failed && (reranked == Some(false) && component == Some("NOT_REQUESTED")
        || reranked != Some(true) && component.is_none() && lexical) {
        return ("Requested model reranker unavailable", true);
    }
    if requested == Some(false) && reranked != Some(true) && component.is_none() && !heuristic && !failed {
        return ("Model reranking not requested", false);
    }
    match (reranked, component) {
        (Some(true), None | Some("OK")) if !heuristic && !failed => ("Model reranking applied", false),
        (Some(false), Some("NOT_REQUESTED")) if !heuristic && !failed => ("Model reranking not requested", false),
        (Some(false), Some("NO_CANDIDATES")) if !heuristic && !failed => ("No candidates to rerank", false),
        (Some(false), Some("OK" | "NOT_REQUESTED" | "NO_CANDIDATES")) | (Some(true), _) => ("Model reranking not reported", false),
        (Some(false), _) if heuristic => ("Model reranking unavailable; fallback ranking used", true),
        (Some(false), Some(_)) => ("Model reranking not applied", true),
        (Some(false), None) => ("Model reranking not applied", failed),
        _ => ("Model reranking not reported", false),
    }
}

// Display the reported score for the ranking that actually produced this order.
// A missing model score must not silently become the initial vector/keyword score.
fn rag_result_score(response: &Value, item: &Value, mode: &str, reranking: &str) -> Option<(&'static str, f64)> {
    let (label, key) = match reranking {
        "Model reranking applied" => ("Model score", "rerank_score"),
        "Model reranking unavailable; fallback ranking used" => ("Fallback score", "heuristic_rerank_score"),
        "Model reranking not reported" if !response["reranked"].is_null()
            || !response["component_status"]["reranker"].is_null()
            || !item["rerank_score"].is_null() || !item["heuristic_rerank_score"].is_null() => return None,
        _ => match mode {
            "Semantic search" => ("Vector score", "embedding_score"),
            "Hybrid search" => ("Combined score", "rrf_score"),
            "Keyword search" | "Keyword fallback" => ("Keyword score", "score"),
            _ => ("Reported score", "score"),
        },
    };
    item[key].as_f64().filter(|value| value.is_finite()).map(|value| (label, value))
}

fn knowledge_enum_copy(group: KnowledgeEnum, raw: &str) -> Option<&'static str> {
    let pairs: &[(&str, &str)] = match group {
        KnowledgeEnum::RecordKind => &[
            ("requirement", "Requirement"),
            ("process", "Process"),
            ("entity", "Entity"),
            ("feature", "Feature"),
            ("business_rule", "Business rule"),
            ("observation", "Observation"),
            ("integration", "Integration"),
            ("glossary", "Glossary term"),
            ("runbook", "Runbook"),
            ("finding", "Finding"),
            ("review", "Review record"),
            ("handoff", "Task handoff"),
            ("task", "Task record"),
            ("memory", "Memory record"),
            ("incident", "Incident record"),
            ("question", "Question record"),
        ],
        KnowledgeEnum::Layer => &[
            ("intended", "Intended behavior"),
            ("observed", "Observed behavior"),
            ("interpretation", "Interpretation"),
        ],
        KnowledgeEnum::Freshness => &[
            ("fresh", "Fresh"),
            ("stale", "Stale"),
            ("unknown", "Unknown"),
            ("matching_sources", "Matching sources"),
        ],
        KnowledgeEnum::EditorMode => &[
            ("shared", "Shared"),
            ("review_only", "Review only"),
            ("read_only", "Read only"),
        ],
    };
    pairs
        .iter()
        .find_map(|(value, label)| (*value == raw).then_some(*label))
}

fn knowledge_enum_label(
    locale: crate::settings::Locale,
    group: KnowledgeEnum,
    raw: &str,
) -> String {
    knowledge_enum_copy(group, raw)
        .map(|copy| translations::text(locale, copy).to_owned())
        .unwrap_or_else(|| raw.to_owned())
}

fn knowledge_enum_tooltip(locale: crate::settings::Locale, raw: &str) -> String {
    format!("{}: {raw}", translations::text(locale, "Stored value"))
}

fn knowledge_heading(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    title: &'static str,
    description: &'static str,
) {
    let heading = ui.label(theme::title(translations::text(locale, title), 18.0));
    let rect = heading.rect;
    ui.painter().line_segment(
        [rect.left_bottom(), rect.left_bottom() + egui::vec2(rect.width().min(30.0), 0.0)],
        egui::Stroke::new(2.0, theme::accent(ui)),
    );
    if !description.is_empty() {
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, description))
                    .small()
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
    }
}

fn business_logic_count_text(locale: crate::settings::Locale, value: &Value) -> String {
    value.as_u64().map(|count| count.to_string())
        .unwrap_or_else(|| translations::text(locale, "Unknown").to_owned())
}

fn business_logic_omission_warning(locale: crate::settings::Locale, count: u64) -> Option<String> {
    (count > 0).then(|| {
        translations::text(locale, "Decision paths without process-flow graphs: {count}.")
            .replace("{count}", &count.to_string())
    })
}

fn project_business_logic_rows(rows: &[Value]) -> Vec<&Value> {
    rows.iter()
        .filter(|item| {
            matches!(
                item["record"]["kind"].as_str(),
                Some("process" | "business_rule" | "entity" | "feature" | "integration" | "requirement")
            ) || (item["record"]["kind"] == "observation"
                && item["record"]["payload"]["domain"] == "business_logic")
        })
        .collect()
}

pub(super) fn project_business_logic_claim_sources(draft: &Value, claim: &Value) -> Vec<Value> {
    let Some(ids) = claim["evidence_ids"].as_array() else {
        return Vec::new();
    };
    let Some(evidence) = draft["evidence"].as_array() else {
        return Vec::new();
    };
    let mut locators = Vec::new();
    for id in ids {
        let Some(id) = id.as_str() else { return Vec::new() };
        let Some(item) = evidence.iter().find(|item| item["id"] == id) else {
            return Vec::new();
        };
        let source = &item["source"];
        let (Some(path), Some(content_digest), Some(start_line), Some(end_line)) = (
            source["path"].as_str(),
            source["content_digest"].as_str(),
            source["start_line"].as_u64(),
            source["end_line"].as_u64(),
        ) else {
            return Vec::new();
        };
        if path.is_empty()
            || path.len() > 1024
            || path.contains(['\\', ':'])
            || path.chars().any(char::is_control)
            || path.split('/').any(|part| part.is_empty() || part == "." || part == ".." || part.eq_ignore_ascii_case(".git"))
            || content_digest.len() != 64
            || !content_digest.bytes().all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
            || start_line == 0
            || end_line < start_line
        {
            return Vec::new();
        }
        let locator = json!({
            "schema_version":1,
            "path":path,
            "content_digest":content_digest,
            "start_line":start_line,
            "end_line":end_line,
        });
        if !locators.contains(&locator) {
            locators.push(locator);
        }
    }
    if locators.len() != ids.len() || locators.len() > 16 {
        Vec::new()
    } else {
        locators
    }
}

fn business_observation_label(kind: Option<&str>) -> Option<&'static str> {
    match kind? {
        "python_guard" | "parsed_guard" => Some("Source guard observation"),
        "sql_constraint" => Some("SQL constraint observation"),
        "sql_table" => Some("SQL table observation"),
        "sql_foreign_key" => Some("SQL foreign key observation"),
        "test_observation" => Some("Test source observation"),
        "python_state_transition" => Some("Source state transition observation"),
        "python_call_sequence" | "parsed_call_sequence" => Some("Source sequence observation"),
        "python_return_decision" | "python_match_decision" | "parsed_return_decision" | "parsed_match_decision"
        | "parsed_switch_decision" => Some("Source decision observation"),
        "python_return_expression" | "parsed_return_expression" => Some("Source calculation observation"),
        "scenario_expectation" => Some("Scenario expectation observation"),
        "document_requirement" => Some("Documented requirement observation"),
        _ => None,
    }
}

fn show_project_business_logic_sources(ui: &mut egui::Ui, draft: &Value, ids: &Value) {
    let Some(ids) = ids.as_array() else { return };
    let Some(evidence) = draft["evidence"].as_array() else { return };
    for item in evidence {
        if !ids.iter().any(|id| id == &item["id"]) { continue; }
        let source = &item["source"];
        let path = source["path"].as_str().unwrap_or_default();
        let first = source["start_line"].as_u64().unwrap_or(0);
        let last = source["end_line"].as_u64().unwrap_or(first);
        ui.small(format!("{}:{}–{}", path, first, last));
        if let Some(quote) = source["quote"].as_str() {
            ui.add(egui::Label::new(egui::RichText::new(quote).small().monospace()).wrap());
        }
    }
}

fn project_business_logic_claim_flow(draft: &Value, claim: &Value) -> Option<Value> {
    let ids = claim["evidence_ids"].as_array()?;
    if ids.len() != 1 { return None; }
    let evidence = draft["evidence"].as_array()?.iter()
        .find(|item| item["id"] == ids[0] && item["kind"] == "process")?;
    let flow = evidence.get("flow")?.clone();
    if project_process_flow_overview(&json!({"payload": {"flow": flow}})).is_some() {
        Some(flow)
    } else {
        None
    }
}

fn business_logic_review_available(app: &Desktop, locators: &[Value]) -> bool {
    let editor = &app.knowledge_workflow.editor;
    !locators.is_empty() && editor.can_start_business_review()
}

fn private_chat_source_locators(statement: &Value) -> Vec<Value> {
    let Some(sources) = statement["sources"].as_array() else { return Vec::new() };
    if sources.is_empty() || sources.len() > 16 { return Vec::new(); }
    let mut locators = Vec::new();
    for source in sources {
        let (Some(path), Some(digest), Some(start), Some(end)) = (
            source["path"].as_str(), source["content_digest"].as_str(),
            source["start_line"].as_u64(), source["end_line"].as_u64(),
        ) else { return Vec::new() };
        if path.is_empty() || digest.len() != 64 || !digest.bytes().all(|c| c.is_ascii_hexdigit())
            || start == 0 || end < start {
            return Vec::new();
        }
        let locator = json!({"schema_version":1,"path":path,"content_digest":digest,
            "start_line":start,"end_line":end});
        if !locators.contains(&locator) { locators.push(locator); }
    }
    locators
}

fn open_business_logic_review(
    app: &mut Desktop, ctx: &egui::Context, kind: &str, title: &str,
    statement: &str, locators: Vec<Value>, flow: Option<Value>,
) {
    let locale = app.locale;
    if !business_logic_review_available(app, &locators) {
        return;
    }
    app.knowledge_workflow.editor.new_record();
    if let Some(edit) = app.knowledge_workflow.editor.draft.as_mut() {
        edit.record["kind"] = json!(kind);
        edit.record["payload"]["layer"] = json!("interpretation");
        if kind == "observation" {
            edit.record["payload"]["domain"] = json!("business_logic");
        }
        if kind == "process" {
            if let Some(flow) = flow { edit.record["payload"]["flow"] = flow; }
        }
        edit.layer = "interpretation".to_owned();
        edit.record["evidence"] = json!(locators);
        edit.title = title.chars().take(160).collect();
        edit.statement = statement.to_owned();
    }
    app.knowledge_workflow.section = Section::Records;
    app.knowledge_workflow.editor.notice = Some(translations::text(
        locale, "Review the wording and source before saving this interpretation.",
    ).to_owned());
    ctx.request_repaint();
}

fn project_business_logic_draft(
    app: &mut Desktop,
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    draft: &Value,
) {
    if !draft.is_object() {
        return;
    }
    let locale = app.locale;
    egui::CollapsingHeader::new(translations::text(locale, "Generated business logic draft"))
        .default_open(true)
        .show(ui, |ui| {
            if draft["generation_method"] == "php_graph_unavailable" {
                let message = match draft["status"].as_str() {
                    Some("scan_limit") => "PHP static-reference scan reached its limit; no partial links are shown.",
                    Some("source_incomplete") | Some("parser_unavailable") => "PHP static references require all indexed PHP sources to be parsed. Check syntax and parser availability.",
                    Some("unsupported_line_endings") => "PHP source line endings cannot be cited reliably. Use LF or CRLF and refresh.",
                    _ => "PHP static references could not verify all indexed PHP sources. Check preprocessing and refresh.",
                };
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, message));
                return;
            }
            if draft["generation_method"] == "go_graph_unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                    "Go calls could not be verified within the source scan limits."));
                return;
            }
            if draft["generation_method"] == "rust_graph_unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                    "Rust calls could not be verified within the source scan limits."));
                return;
            }
            if draft["generation_method"] == "csharp_graph_unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                    "C# calls could not be verified within the source scan limits."));
                return;
            }
            if draft["generation_method"] == "javascript_graph_unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                    "Module calls could not be verified within the source scan limits."));
                return;
            }
            if draft["generation_method"] == "python_graph_unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                    "Python calls could not be verified within the source scan limits."));
                return;
            }
            if draft["generation_method"] == "sql_graph_unavailable" {
                let message = match draft["status"].as_str() {
                    Some("scan_limit") => "The SQL graph exceeded its scan limit. Export the project report for broader coverage.",
                    _ => "The SQL graph could not verify all indexed SQL sources. Check preprocessing and refresh.",
                };
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, message));
                return;
            }
            if let Some(graph) = draft.get("sql_graph") {
                ui.small(translations::text(locale, "SQL files checked: {count}")
                    .replace("{count}", &graph["scanned_files"].as_u64().unwrap_or(0).to_string()));
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved cross-file SQL relationships."));
                }
            }
            if let Some(graph) = draft.get("python_graph") {
                ui.small(translations::text(locale, "Python files checked: {count}")
                    .replace("{count}", &graph["scanned_files"].as_u64().unwrap_or(0).to_string()));
                if let Some(count) = graph["unparsed_files"].as_u64().filter(|count| *count > 0) {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        translations::text(locale, "Python files with syntax errors skipped: {count}")
                            .replace("{count}", &count.to_string()));
                }
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved direct imported calls."));
                }
            }
            if let Some(graph) = draft.get("javascript_graph") {
                ui.small(translations::text(locale, "JavaScript/TypeScript files checked: {count}")
                    .replace("{count}", &graph["scanned_files"].as_u64().unwrap_or(0).to_string()));
                if let Some(count) = graph["unparsed_files"].as_u64().filter(|count| *count > 0) {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        translations::text(locale, "JavaScript/TypeScript files with syntax errors skipped: {count}")
                            .replace("{count}", &count.to_string()));
                }
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved direct imported calls."));
                }
            }
            if let Some(graph) = draft.get("csharp_graph") {
                ui.small(translations::text(locale, "C# files checked: {count}")
                    .replace("{count}", &graph["scanned_files"].as_u64().unwrap_or(0).to_string()));
                if let Some(count) = graph["unparsed_files"].as_u64().filter(|count| *count > 0) {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        translations::text(locale, "C# files with syntax errors skipped: {count}")
                            .replace("{count}", &count.to_string()));
                }
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved direct imported calls."));
                }
            }
            if let Some(graph) = draft.get("rust_graph") {
                ui.small(translations::text(locale, "Rust files checked: {count}")
                    .replace("{count}", &graph["scanned_files"].as_u64().unwrap_or(0).to_string()));
                if let Some(count) = graph["unparsed_files"].as_u64().filter(|count| *count > 0) {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        translations::text(locale, "Rust files with syntax errors skipped: {count}")
                            .replace("{count}", &count.to_string()));
                }
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved direct imported calls."));
                }
            }
            if let Some(graph) = draft.get("php_graph") {
                if let Some(count) = graph["scanned_files"].as_u64() {
                    ui.small(translations::text(locale, "PHP files checked: {count}")
                        .replace("{count}", &count.to_string()));
                } else {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, "PHP file coverage is unavailable."));
                }
                ui.small(translations::text(locale, "PHP static references are source observations, not verified runtime calls."));
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved explicit PHP static references."));
                }
            }
            if let Some(graph) = draft.get("go_graph") {
                ui.small(translations::text(locale, "Go files checked: {count}")
                    .replace("{count}", &graph["scanned_files"].as_u64().unwrap_or(0).to_string()));
                if draft["relationships"].as_array().is_some_and(|items| items.is_empty()) {
                    ui.label(translations::text(locale, "No uniquely resolved direct imported calls."));
                }
            }
            if draft["status"] == "catalog_changed" {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(locale, "The business logic draft changed. Restart browsing to load the current claims."),
                );
                if let Some(query) = draft["restart_query"].as_str() {
                    app.business_logic_draft_page_button(ui, ctx, "Restart business logic claims", query, true);
                }
                return;
            }
            if let Some(page) = draft.get("claim_page") {
                let observations = page["kind"] == "observations";
                if page["count"].as_u64().unwrap_or(0) > 0 {
                    let range = if observations {
                        "Source observations {shown}–{end} of {total}"
                    } else {
                        "Business logic claims {shown}–{end} of {total}"
                    };
                    ui.small(translations::text(locale, range)
                        .replace("{shown}", &page["offset"].as_u64().unwrap_or(0).saturating_add(1).to_string())
                        .replace("{end}", &page["offset"].as_u64().unwrap_or(0)
                            .saturating_add(page["count"].as_u64().unwrap_or(0)).to_string())
                        .replace("{total}", &page["total"].as_u64().unwrap_or(0).to_string()));
                }
                let graph_restart = graph_restart_query(&app.knowledge_query)
                    .or_else(|| draft["previous_query"].as_str().and_then(graph_restart_query))
                    .or_else(|| draft["next_query"].as_str().and_then(graph_restart_query));
                ui.horizontal_wrapped(|ui| {
                    if let Some(query) = draft["previous_query"].as_str() {
                        let label = if observations { "Previous source observations" } else { "Previous business logic claims" };
                        if let Some(restart) = graph_restart {
                            if let Some((previous, limit)) = app.knowledge_workflow.graph_previous(app.scope_id, app.view_id, &app.repo, &app.knowledge_query, draft) {
                                app.business_logic_graph_page_button(ui, ctx, label, &previous, limit, true);
                            } else {
                                ui.small(translations::text(locale, "Previous graph page was not verified in this view. Restart from the first graph page."));
                                app.business_logic_graph_page_button(ui, ctx, "Restart business logic claims", restart, app.knowledge_limit, true);
                            }
                        } else {
                            app.business_logic_draft_page_button(ui, ctx, label, query, true);
                        }
                    }
                    if let Some(query) = draft["next_query"].as_str() {
                        let label = if observations { "Next source observations" } else { "Next business logic claims" };
                        if graph_restart.is_some() {
                            app.business_logic_graph_page_button(ui, ctx, label, query, app.knowledge_limit, true);
                        } else {
                            app.business_logic_draft_page_button(ui, ctx, label, query, true);
                        }
                    }
                });
                if draft["projection_status"] == "claim_too_large" {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "A claim and its citations exceed the safe page size; it is hidden rather than shown without sources."));
                }
            }
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(locale, "Source observations and AI drafts are incomplete and not runtime-verified."),
            );
            if draft["synthesis_pending"] == true {
                ui.label(translations::text(locale, "Model synthesis is waiting for GPU admission."));
            }
            if draft["generation_method"] == "source_candidates" {
                ui.label(translations::text(locale, "These candidates come from source observations and need domain review."));
            }
            if draft["generation_method"] == "project_page_synthesis" {
                ui.label(translations::text(locale, "This file's business logic is an AI draft requiring domain review."));
            }
            if draft["synthesis_error"].is_string() {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, "Source synthesis was incomplete. Refresh to retry."));
            }
            if let Some(scan) = draft.get("source_scan") {
                ui.small(translations::text(locale, "Indexed paths scanned: {count}")
                    .replace("{count}", &business_logic_count_text(locale, &scan["scanned_files"])));
                if let Some(count) = scan["current_file_observations_processed"].as_u64() {
                    ui.small(translations::text(locale, "Current file observations processed: {count}")
                        .replace("{count}", &count.to_string()));
                }
                if scan["skipped_files"].as_u64().unwrap_or(0) > 0 {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "Source files exceeding the analysis limit: {count}")
                        .replace("{count}", &scan["skipped_files"].as_u64().unwrap_or(0).to_string()));
                }
                if scan["limited_files"].as_u64().unwrap_or(0) > 0 {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "Source files reaching the observation limit: {count}")
                        .replace("{count}", &scan["limited_files"].as_u64().unwrap_or(0).to_string()));
                }
                if scan["status"] == "pending" {
                    ui.label(translations::text(locale, "Source publication scan is running."));
                } else if scan["status"] == "authorization_unavailable" {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "Source publication is waiting for project authorization."));
                } else if scan["status"] == "publication_unavailable" {
                    let message = match scan["last_failure_code"].as_str() {
                        Some("source_unavailable") => "A source file is unavailable or outside the project root. Check project access and refresh.",
                        Some("source_changed") => "A source file changed after indexing. Refresh the project scan.",
                        Some("source_read_error") => "A source file could not be read. Check file access and refresh.",
                        Some("writer_unavailable") => "Business records could not be saved for this source. Refresh to retry.",
                        _ => "Source publication was incomplete. Refresh to retry.",
                    };
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        message));
                } else if scan["status"] == "complete" {
                    ui.small(translations::text(locale, "Source publication scan completed."));
                } else if scan["status"] == "partial" {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "Source publication scan was partial."));
                } else {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "Source publication scan status is unknown."));
                }
            }
            if let Some(scan) = draft.get("page_scan") {
                // Initial disabled scans have no counters; a scan disabled in
                // progress may retain its observed counters. Missing is not zero.
                if scan["status"] != "disabled" || ["processed_files", "generated_pages", "failed_pages"]
                    .iter().any(|key| scan[*key].as_u64().is_some())
                {
                    ui.small(translations::text(locale, "Source files processed: {count}; generated drafts: {generated}; failed: {failed}")
                        .replace("{count}", &business_logic_count_text(locale, &scan["processed_files"]))
                        .replace("{generated}", &business_logic_count_text(locale, &scan["generated_pages"]))
                        .replace("{failed}", &business_logic_count_text(locale, &scan["failed_pages"])));
                }
                if scan["status"] == "pending" {
                    ui.label(translations::text(locale, "Source synthesis is still running."));
                } else if scan["status"] == "partial" {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, "Source synthesis is incomplete."));
                    if scan["truncated_files"].as_u64().unwrap_or(0) > 0 {
                        ui.label(translations::text(locale, "Some files exceeded the source evidence limit."));
                    }
                    if scan["uncited_evidence"].as_u64().unwrap_or(0) > 0 {
                        ui.label(translations::text(locale, "Some source evidence was not cited by generated drafts."));
                    }
                    if scan["failed_pages"].as_u64().unwrap_or(0) > 0 {
                        ui.label(translations::text(locale, "Some source synthesis pages failed. Refresh to retry."));
                    }
                } else if scan["status"] == "disabled" {
                    ui.label(translations::text(locale, "Source synthesis is disabled in preprocessing settings."));
                } else if scan["status"] == "complete" {
                    ui.small(translations::text(locale, "Source synthesis scan completed."));
                } else {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale,
                        "Source synthesis scan status is unknown."));
                }
            }
            let coverage = &draft["coverage"];
            ui.small(
                translations::text(locale, "Evidence coverage: {covered} of {total} source files")
                    .replace("{covered}", &business_logic_count_text(locale, &coverage["files_with_business_evidence"]))
                    .replace("{total}", &business_logic_count_text(locale, &coverage["source_files"])),
            );
            if coverage["parsed_guard_scan_truncated"] == true {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(
                    locale, "Source guard scan was limited to a sample of files.",
                ));
            }
            if coverage["document_scan_truncated"] == true {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(
                    locale, "Document requirement scan was limited to a sample of files.",
                ));
            }
            if coverage["source_check_limit_reached"] == true {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(
                    locale, "Source rechecks reached their limit; some candidates were not checked.",
                ));
            }
            if let Some(warning) = business_logic_omission_warning(
                locale,
                coverage["decision_paths_without_process_flow"].as_u64().unwrap_or(0),
            ) {
                ui.colored_label(ui.visuals().warn_fg_color, warning);
            } else if coverage["truncated"] == true && !coverage["source_check_limit_reached"].as_bool().unwrap_or(false) {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(
                    locale, "Evidence collection reached its candidate limit.",
                ));
            }
            if draft["freshness"] != "matching_sources" {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(locale, "Some source evidence changed or is unavailable; only currently supported claims are shown."),
                );
            }
            if let Some(summary) = draft["summary"].as_str().filter(|value| !value.trim().is_empty()) {
                ui.separator();
                ui.strong(translations::text(locale, "Summary"));
                ui.add(egui::Label::new(summary).wrap());
                show_project_business_logic_sources(ui, draft, &draft["summary_evidence_ids"]);
            } else if draft["status"] == "evidence_only" {
                ui.label(translations::text(locale, "No synthesized claims passed evidence checks; showing source evidence only."));
            }
            let observations_only = draft["claim_page"]["kind"] == "observations" || draft["status"] == "evidence_only";
            if let Some(evidence) = draft["evidence"].as_array() {
                for item in evidence.iter().filter(|item| {
                    let is_observation = business_observation_label(item["source_kind"].as_str()).is_some();
                    let already_shown = draft["generation_method"] == "source_candidates" &&
                        ["rules", "processes", "entities", "relationships"].iter().filter_map(|key| draft[*key].as_array()).flatten()
                            .any(|claim| claim["evidence_ids"].as_array()
                                .is_some_and(|ids| ids.contains(&item["id"])));
                    (observations_only || is_observation) && !already_shown
                }) {
                    let Some(statement) = item["statement"].as_str().filter(|s| !s.is_empty()) else { continue; };
                    ui.separator();
                    ui.strong(translations::text(locale,
                        business_observation_label(item["source_kind"].as_str()).unwrap_or("Source observation")));
                    ui.add(egui::Label::new(statement).wrap());
                    show_project_business_logic_sources(ui, draft, &json!([item["id"]]));
                    let locators = project_business_logic_claim_sources(draft, &json!({"evidence_ids":[item["id"]]}));
                    if ui.add_enabled(
                        business_logic_review_available(app, &locators),
                        egui::Button::new(translations::text(locale, "Review and correct this claim")),
                    ).clicked() {
                        let kind = if observations_only || item["source_kind"] == "test_observation" {
                            "observation"
                        } else {
                            "business_rule"
                        };
                        open_business_logic_review(app, ctx, kind, statement, statement, locators, None);
                    }
                }
            }
            for (label, key) in [("Processes", "processes"), ("Business rule", "rules"), ("Entity", "entities")] {
                let Some(claims) = draft[key].as_array() else { continue };
                for claim in claims {
                    let statement = claim["statement"].as_str().unwrap_or_default();
                    if statement.is_empty() { continue; }
                    ui.separator();
                    let source_candidate = draft["generation_method"] == "source_candidates" || claim["source_candidate"] == true;
                    if key == "processes" && source_candidate {
                        ui.strong(translations::text(locale, "Source process candidate"));
                    } else if key == "processes" || key == "entities" {
                        ui.strong(claim["title"].as_str().filter(|title| !title.is_empty()).unwrap_or(translations::text(locale, label)));
                    } else {
                        ui.strong(translations::text(locale, if source_candidate {
                            "Source rule candidate"
                        } else { label }));
                    }
                    ui.add(egui::Label::new(statement).wrap());
                    let flow = if key == "processes" { project_business_logic_claim_flow(draft, claim) } else { None };
                    if let Some(ref flow) = flow {
                        if let Some((entry, transitions)) = project_process_flow_overview(&json!({"payload": {"flow": flow}})) {
                            knowledge_flow::show(ui, locale, flow, &claim.to_string());
                            ui.small(translations::text(locale, "Declared process flow"));
                            ui.small(entry);
                            for (from, condition, to) in transitions {
                                ui.small(format!("{from} → {to}  {condition}"));
                            }
                        }
                    }
                    show_project_business_logic_sources(ui, draft, &claim["evidence_ids"]);
                    let locators = project_business_logic_claim_sources(draft, claim);
                    if ui.add_enabled(
                        business_logic_review_available(app, &locators),
                        egui::Button::new(translations::text(locale, "Review and correct this claim")),
                    ).clicked() {
                        let kind = match key { "processes" => "process", "entities" => "entity", _ => "business_rule" };
                        let title = if key == "processes" || key == "entities" {
                            claim["title"].as_str().unwrap_or(label)
                        } else { statement };
                        open_business_logic_review(app, ctx, kind, title, statement, locators, flow);
                    }
                }
            }
            if let Some(relationships) = draft["relationships"].as_array() {
                for relationship in relationships {
                    let (Some(source), Some(target), Some(statement)) = (
                        relationship["source_entity"].as_str(), relationship["target_entity"].as_str(),
                        relationship["statement"].as_str(),
                    ) else { continue; };
                    ui.separator();
                    ui.strong(translations::text(locale, "Relationship"));
                    ui.label(format!("{source} → {target}"));
                    ui.add(egui::Label::new(statement).wrap());
                    show_project_business_logic_sources(ui, draft, &relationship["evidence_ids"]);
                    let locators = project_business_logic_claim_sources(draft, relationship);
                    if ui.add_enabled(
                        business_logic_review_available(app, &locators),
                        egui::Button::new(translations::text(locale, "Review and correct this claim")),
                    ).clicked() {
                        open_business_logic_review(app, ctx, "observation", &format!("{source} → {target}"),
                            statement, locators, None);
                    }
                }
            }
        });
}

fn project_process_flow_overview(
    record: &Value,
) -> Option<(String, Vec<(String, String, String)>)> {
    let flow = &record["payload"]["flow"];
    let entry_id = flow["entry"].as_str()?;
    let steps = flow["steps"].as_array()?;
    let titles = knowledge_flow::disambiguated_titles(
        steps.iter()
            .filter_map(|step| Some((step["id"].as_str()?, step["title"].as_str()?)))
            .collect(),
    );
    let entry_title = titles.get(entry_id)?.to_string();
    let transitions = flow["transitions"]
        .as_array()?
        .iter()
        .map(|transition| {
            Some((
                titles.get(transition["from"].as_str()?)?.to_string(),
                transition["condition"]
                    .as_str()
                    .unwrap_or_default()
                    .to_string(),
                titles.get(transition["to"].as_str()?)?.to_string(),
            ))
        })
        .collect::<Option<Vec<_>>>()?;
    Some((entry_title, transitions))
}

fn knowledge_primary(ui: &mut egui::Ui, label: &str, enabled: bool) -> egui::Response {
    ui.add_enabled_ui(enabled, |ui| theme::primary_button(ui, label))
        .inner
}

fn declaration_steps(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    active: usize,
    show_back_to_search: bool,
) -> Option<bool> {
    let mut back_clicked = None;
    ui.horizontal_wrapped(|ui| {
        for (index, label) in ["Write", "Review", "Save"].into_iter().enumerate() {
            let color = if index == active {
                theme::accent(ui)
            } else {
                theme::muted(ui)
            };
            theme::badge(ui, &(index + 1).to_string(), color);
            ui.label(egui::RichText::new(translations::text(locale, label)).color(color));
        }
        if show_back_to_search {
            let label = translations::text(locale, "Back to search results");
            let text_width = ui
                .painter()
                .layout_no_wrap(
                    label.to_owned(),
                    egui::TextStyle::Button.resolve(ui.style()),
                    ui.visuals().text_color(),
                )
                .size()
                .x;
            let needed_width = text_width
                + ui.spacing().button_padding.x * 2.0
                + ui.spacing().item_spacing.x;
            if ui.available_width() >= needed_width + 16.0 {
                ui.separator();
                let response = theme::quiet_button(ui, label).on_hover_text(translations::text(
                    locale,
                    "Your draft and edits stay in the Editor.",
                ));
                response.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), label)
                });
                back_clicked = Some(response.clicked());
            }
        }
    });
    back_clicked
}

fn knowledge_text(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    label: &'static str,
    value: &Value,
) {
    if let Some(text) = value.as_str().filter(|text| !text.trim().is_empty()) {
        theme::section(ui, translations::text(locale, label));
        ui.add(egui::Label::new(text).wrap());
        ui.add_space(5.0);
    }
}

fn knowledge_list(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    label: &'static str,
    value: &Value,
) {
    if let Some(rows) = value.as_array().filter(|rows| !rows.is_empty()) {
        ui.horizontal_wrapped(|ui| {
            theme::section(ui, translations::text(locale, label));
            let color = theme::muted(ui);
            theme::badge(ui, &rows.len().to_string(), color);
        });
        for (index, row) in rows.iter().take(64).filter_map(Value::as_str).enumerate() {
            ui.horizontal_top(|ui| {
                ui.label(
                    egui::RichText::new(format!("{:02}", index + 1))
                        .small()
                        .weak(),
                );
                ui.add(egui::Label::new(row).wrap());
            });
        }
        if rows.len() > 64 {
            ui.small(
                translations::text(locale, "Showing 64 of {count} entries")
                    .replace("{count}", &rows.len().to_string()),
            );
        }
        ui.add_space(5.0);
    }
}

fn handoff_contract(locale: crate::settings::Locale, ui: &mut egui::Ui, contract: &Value) {
    knowledge_text(locale, ui, "Goal", &contract["goal"]);
    knowledge_text(locale, ui, "Context", &contract["description"]);
    knowledge_list(
        locale,
        ui,
        "Acceptance criteria",
        &contract["acceptance_criteria"],
    );
    knowledge_list(locale, ui, "Constraints", &contract["constraints"]);
    knowledge_list(locale, ui, "Out of scope", &contract["non_goals"]);
}

fn knowledge_test_call_labels(item: &serde_json::Value) -> Vec<String> {
    item["test_reference_candidates"].as_array().into_iter().flatten().take(4).filter_map(|candidate| {
        let assertion = candidate["assertion_line"].as_u64().map(|line| format!(" · assert:{line}")).unwrap_or_default();
        Some(format!("{}:{} · {}{assertion}", candidate["test_path"].as_str()?, candidate["line"].as_u64()?, candidate["test_symbol"].as_str()?))
    }).collect()
}

fn edit_test_targets(locale: crate::settings::Locale, ui: &mut egui::Ui, record: &mut Value) -> bool {
    let eligible = matches!(record["kind"].as_str(), Some("business_rule" | "requirement"));
    let existing = record["payload"]["verification_targets"].as_array().cloned();
    if !eligible && existing.is_none() { return false; }
    let mut targets = existing.unwrap_or_default();
    let mut changed = false;
    let mut remove = None;
    ui.collapsing(translations::text(locale, "Declared test mapping"), |ui| {
        ui.small(translations::text(locale, "Static assertions do not establish test success or relevance."));
        for (index, target) in targets.iter_mut().enumerate() {
            ui.push_id(("test_target", index), |ui| {
                for (field, label) in [("path", "Test file path"), ("symbol", "Test symbol"),
                    ("assertion_digest", "Assertion digest (optional)")] {
                    let mut value = target[field].as_str().unwrap_or_default().to_owned();
                    ui.label(translations::text(locale, label));
                    if ui.text_edit_singleline(&mut value).changed() {
                        if field == "assertion_digest" && value.is_empty() {
                            if let Some(object) = target.as_object_mut() { object.remove(field); }
                        } else {
                            target[field] = json!(value);
                        }
                        changed = true;
                    }
                }
                if ui.button(translations::text(locale, "Remove test mapping")).clicked() {
                    remove = Some(index);
                }
            });
        }
        if eligible && targets.len() < 4 && ui.button(translations::text(locale, "Add test mapping")).clicked() {
            targets.push(json!({"path":"", "symbol":""}));
            changed = true;
        }
    });
    if let Some(index) = remove { targets.remove(index); changed = true; }
    if changed {
        if targets.is_empty() {
            if let Some(payload) = record["payload"].as_object_mut() { payload.remove("verification_targets"); }
        } else {
            record["payload"]["verification_targets"] = json!(targets);
        }
    }
    changed
}

fn knowledge_test_candidates(locale: crate::settings::Locale, ui: &mut egui::Ui, item: &serde_json::Value) {
    if let Some(targets) = item["verification_targets"].as_array() {
        ui.collapsing(translations::text(locale, "Declared test mapping"), |ui| {
            ui.small(translations::text(locale, "Static assertions do not establish test success or relevance."));
            for target in targets.iter().take(4) {
                ui.monospace(format!("{} · {}", target["path"].as_str().unwrap_or_default(),
                    target["symbol"].as_str().unwrap_or_default()));
                let state = match target["test_state"].as_str() {
                    Some("planned") => "Planned test",
                    Some("skip_marked") => "Skip marked",
                    Some("conditional_skip_marked") => "Conditional skip marked",
                    Some("xfail_marked") => "Expected failure marked",
                    Some("declared") => "Test declared",
                    Some("not_declared") => "Test not declared",
                    _ => "Unknown",
                };
                ui.small(translations::text(locale, state));
                let assertion = match target["assertion_status"].as_str() {
                    Some("selected") => "Selected assertion found",
                    Some("missing") => "Selected assertion missing",
                    Some("ambiguous") => "Selected assertion ambiguous",
                    Some("not_selected") => "Assertion relevance unconfirmed",
                    Some("no_assertions") => "No static assertions found",
                    _ => "Unknown",
                };
                ui.small(translations::text(locale, assertion));
                if let Some(assertions) = target["assertions"].as_array() {
                    for entry in assertions.iter().take(8) {
                        ui.monospace(format!("{}:{}–{} · {}", entry["source"]["path"].as_str().unwrap_or_default(),
                            entry["source"]["start_line"], entry["source"]["end_line"],
                            entry["digest"].as_str().unwrap_or_default()));
                    }
                }
                ui.small(translations::text(locale, "Runtime result unknown"));
            }
        });
    }
    let Some(candidates) = item["test_reference_candidates"].as_array() else { return };
    ui.collapsing(translations::text(locale, "Candidate test calls"), |ui| {
        ui.small(translations::text(locale, "Static calls do not establish rule coverage or test success."));
        if candidates.is_empty() {
            ui.small(translations::text(locale, "No candidate calls returned."));
        }
        for label in knowledge_test_call_labels(item) {
            ui.monospace(label);
        }
    });
}

fn knowledge_sources(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    record: &Value,
    freshness: Option<&str>,
) {
    let sources = record["evidence"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or(&[]);
    let links = record["relations"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or(&[]);
    if sources.is_empty() && links.is_empty() && !record["payload"]["source_assertion"].is_object()
    {
        return;
    }
    let summary = translations::text(locale, "{sources} source references · {relationships} relationships{freshness}")
        .replace("{sources}", &sources.len().to_string())
        .replace("{relationships}", &links.len().to_string())
        .replace("{freshness}", "");
    if !sources.is_empty() || !links.is_empty() || record["payload"]["source_assertion"].is_object()
    {
        ui.collapsing(
            translations::text(locale, "Sources and relationships"),
            |ui| {
                ui.small(summary);
                if let Some(state) = freshness {
                    ui.small(knowledge_enum_label(locale, KnowledgeEnum::Freshness, state));
                }
                for source in sources.iter().take(16) {
                    ui.horizontal_wrapped(|ui| {
                        ui.monospace(
                            source["path"]
                                .as_str()
                                .unwrap_or(translations::text(locale, "Source path unavailable")),
                        );
                        if let Some(start) = source["start_line"].as_u64() {
                            ui.small(
                                translations::text(locale, "lines {start}–{end}")
                                    .replace("{start}", &start.to_string())
                                    .replace(
                                        "{end}",
                                        &source["end_line"].as_u64().unwrap_or(start).to_string(),
                                    ),
                            );
                        }
                    });
                }
                if let Some(path) = record["payload"]["source_assertion"]["path"].as_str() {
                    ui.label(format!(
                        "{}: {path}",
                        translations::text(locale, "Static source assertion")
                    ));
                    ui.small(translations::text(
                        locale,
                        "A static declaration does not establish runtime behavior.",
                    ));
                }
                for link in links.iter().take(32) {
                    ui.label(format!(
                        "{} · {} · {}",
                        link["type"]
                            .as_str()
                            .unwrap_or(translations::text(locale, "Relationship")),
                        link["target_kind"]
                            .as_str()
                            .unwrap_or(translations::text(locale, "record")),
                        link["target_id"]
                            .as_str()
                            .unwrap_or(translations::text(locale, "Unknown"))
                    ));
                }
            },
        );
    }
}

#[derive(Clone, Copy, Debug, Hash)]
enum KnowledgeResultScope {
    Record,
    Export,
    Resume,
}

fn handoff_outcome(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    scope: KnowledgeResultScope,
    outcome: &crate::knowledge_workflow::Outcome,
) {
    let color = theme::status_color(ui, Some(outcome.confirmed));
    theme::card(ui)
        .stroke(egui::Stroke::new(1.0, color))
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::badge(
                ui,
                if outcome.confirmed {
                    translations::text(locale, "Confirmed")
                } else {
                    translations::text(locale, "Needs verification")
                },
                color,
            );
            ui.add(egui::Label::new(&outcome.message).wrap());
            knowledge_response_details(locale, ui, scope, outcome);
        });
}

fn knowledge_response_details(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    scope: KnowledgeResultScope,
    outcome: &crate::knowledge_workflow::Outcome,
) {
    egui::CollapsingHeader::new(translations::text(locale, "Response details"))
        .id_salt(("knowledge_result", scope, "response"))
        .show(ui, |ui| {
            ui.monospace(
                serde_json::to_string_pretty(&crate::inspector::sanitized_record(&outcome.detail))
                    .unwrap_or_default(),
            );
        });
}

fn handoff_preview_details(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    scope: KnowledgeResultScope,
    title: &'static str,
    fields: &[(&'static str, &str)],
) -> egui::Response {
    egui::CollapsingHeader::new(translations::text(locale, title))
        .id_salt(("knowledge_result", scope, "receipt"))
        .show(ui, |ui| {
            for (label, value) in fields {
                ui.small(translations::text(locale, label));
                ui.monospace(if value.is_empty() {
                    translations::text(locale, "New record")
                } else {
                    value
                });
            }
        })
        .header_response
}

fn knowledge_action_disabled_reason(
    root_ready: bool,
    inputs_ready: bool,
    registered: bool,
    unique_operation_id: bool,
) -> Option<&'static str> {
    if !root_ready {
        Some("Select a repository root before using this action.")
    } else if !registered {
        Some("This action is not available in the loaded Hub operator catalog.")
    } else if !unique_operation_id {
        Some("Choose an operation ID that is not assigned to another mutation.")
    } else if !inputs_ready {
        Some("Complete the required fields above to enable this action.")
    } else {
        None
    }
}

fn verified_knowledge_initialization<'a>(
    snapshot_view: &str,
    current_view: &str,
    requested_project_id: &str,
    snapshot: &'a Value,
) -> Option<&'a Value> {
    if snapshot_view != "Initialize knowledge"
        || current_view != "Knowledge"
        || snapshot["success"] != true
        || snapshot["exit_code"] != 0
    {
        return None;
    }
    let report = snapshot.get("report")?;
    let project_id = report["project_id"].as_str().filter(|id| !id.trim().is_empty())?;
    let revision = report["file_revision"].as_str()?;
    let revision_is_sha256 = revision.len() == 64
        && revision
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase());
    if report["success"] != true
        || report["saved"] != true
        || !revision_is_sha256
        || (!requested_project_id.trim().is_empty() && requested_project_id.trim() != project_id)
    {
        return None;
    }
    Some(report)
}

// Scope-only salts let the window restore each selected flow without a Ui borrow.
fn knowledge_advanced_panel_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("knowledge_advanced_panel", scope_id))
}

fn compact_knowledge_search(ctx: &egui::Context) -> bool {
    ctx.input(|input| {
        let size = input.content_rect().size();
        size.x < 650.0 || size.y < 560.0
    })
}

fn knowledge_search_source_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("knowledge_search_indexed", scope_id))
}

fn knowledge_search_query_id(scope_id: u64, indexed: bool) -> egui::Id {
    egui::Id::unique(("knowledge_search_query", scope_id, indexed))
}

fn knowledge_rag_choice_id(scope_id: u64, submitted: bool) -> egui::Id {
    egui::Id::unique(("knowledge_rag_rerank", scope_id, submitted))
}

fn knowledge_rag_search_request(root: &str, query: &str, use_reranker: bool) -> Value {
    crate::contracts::request("read", json!({
        "view":"RAG search", "root":root, "query":query, "use_reranker":use_reranker,
    }))
}

fn knowledge_search_source_controls(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    indexed: &mut bool,
    source_changed: &mut bool,
) {
    ui.strong(translations::text(locale, "Search in"));
    for (is_indexed, label) in [
        (false, "Declarations"),
        (true, "Indexed files"),
    ] {
        if ui
            .selectable_label(*indexed == is_indexed, translations::text(locale, label))
            .on_hover_text(translations::text(
                locale,
                if is_indexed {
                    "Find code and documentation passages in indexed project files."
                } else {
                    "Search behavior, requirements, and project declarations."
                },
            ))
            .clicked()
        {
            *source_changed = *indexed != is_indexed;
            *indexed = is_indexed;
        }
    }
}

fn knowledge_handoff_flow_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("knowledge_handoff_flow", scope_id))
}

fn knowledge_handoff_readiness_expanded_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("knowledge_handoff_readiness_expanded", scope_id))
}

fn knowledge_change_mode_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("knowledge_change_mode", scope_id))
}

fn knowledge_conflict_fields<'a>(
    current: &'a Value,
    reviewed: &'a Value,
) -> Vec<(&'static str, &'a str, &'a str)> {
    ["title", "statement", "layer"]
        .into_iter()
        .filter_map(|field| {
            let current_value = current["payload"][field].as_str()?;
            let reviewed_value = reviewed["payload"][field].as_str()?;
            (current_value != reviewed_value).then_some((field, current_value, reviewed_value))
        })
        .collect()
}

impl Desktop {
    fn knowledge_test_receipt(&mut self, ui: &mut egui::Ui, item: &Value) {
        let record = &item["record"];
        let kind = record["kind"].as_str().unwrap_or_default();
        let id = record["id"].as_str().unwrap_or_default();
        if !matches!(kind, "business_rule" | "requirement") || id.is_empty()
            || record["payload"]["verification_targets"].as_array().is_none_or(Vec::is_empty) { return; }
        ui.push_id(("test_receipt", kind, id), |ui| {
            ui.collapsing(translations::text(self.locale, "Inspect business test receipt"), |ui| {
                ui.small(translations::text(self.locale, "Use the task and command IDs from a verification receipt."));
                ui.label(translations::text(self.locale, "Task ID"));
                ui.text_edit_singleline(&mut self.knowledge_workflow.test_task_id);
                ui.label(translations::text(self.locale, "Command ID"));
                ui.text_edit_singleline(&mut self.knowledge_workflow.test_command_id);
                let task = self.knowledge_workflow.test_task_id.trim().to_owned();
                let command = self.knowledge_workflow.test_command_id.trim().to_owned();
                let available = self.operator_catalog.iter().any(|entry| entry["name"] == "Inspect business test receipt");
                if ui.add_enabled(available && !task.is_empty() && command.len() == 32
                    && command.bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
                    egui::Button::new(translations::text(self.locale, "Read test receipt"))).clicked() {
                    let ctx = ui.ctx().clone();
                    self.run_operator_operation(&ctx, "Inspect business test receipt", json!({
                        "kind":kind, "record-id":id, "task-id":task, "command-id":command
                    }));
                }
                if let Some(result) = &self.knowledge_workflow.test_receipt {
                    if result["record_id"] == id && result["kind"] == kind
                        && result["task_id"] == task && result["command_id"] == command {
                        let receipt = &result["receipt"];
                        let status = match receipt["status"].as_str() {
                            Some("current_receipt") => "Current test receipt",
                            Some("stale") => "Test receipt is stale",
                            _ => "Test receipt unavailable",
                        };
                        ui.small(translations::text(self.locale, status));
                        for target in receipt["targets"].as_array().into_iter().flatten() {
                            ui.monospace(format!("{} · {}", target["path"].as_str().unwrap_or_default(),
                                target["symbol"].as_str().unwrap_or_default()));
                            if target["status"] == "unknown" { ui.small(translations::text(self.locale, "Runtime result unknown")); }
                            if let Some(counts) = target["counts"].as_object() {
                                for (status, count) in counts { ui.small(format!("{status}: {count}")); }
                            }
                        }
                        ui.small(translations::text(self.locale, "A test result does not prove a specific assertion executed."));
                    }
                }
            });
        });
    }

    fn knowledge_private_chat(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let locale = self.locale;
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section(ui, translations::text(locale, "Private project chat"));
            ui.small(translations::text(locale, "Stored locally. Answers quote declarations and provisional drafts at the time of the question."));
            let ready = self.can_navigate() && !self.repo.trim().is_empty();
            let available = |name: &str| self.operator_catalog.iter().any(|entry| entry["name"] == name);
            let list_ready = ready && available("Private chat list");
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(list_ready, egui::Button::new(translations::text(locale, "List private conversations"))).clicked() {
                    self.run_operator_operation(ctx, "Private chat list", json!({}));
                }
                if ui.add_enabled(ready, egui::Button::new(translations::text(locale, "New private conversation"))).clicked() {
                    self.knowledge_workflow.chat_id = crate::knowledge_workflow::private_chat_id();
                    self.knowledge_workflow.chat_current = None;
                    self.knowledge_workflow.chat_follow_up = false;
                    self.knowledge_workflow.chat_notice = None;
                }
            });
            if let Some(chats) = self.knowledge_workflow.chat_list.as_ref().and_then(Value::as_array).cloned() {
                if chats.is_empty() {
                    ui.small(translations::text(locale, "No private conversations in this project."));
                } else {
                    let enabled = ready && self.operator_catalog.iter().any(|entry| entry["name"] == "Private chat get");
                    egui::ScrollArea::vertical()
                        .id_salt(("private_conversations", self.scope_id))
                        .max_height(144.0)
                    .show(ui, |ui| {
                        for chat in chats {
                            if let Some(id) = chat["id"].as_str() {
                                let title = chat["title"].as_str().unwrap_or(id);
                                let button = egui::Button::new(format!("{title} · {}", chat["revision"]))
                                    .selected(id == self.knowledge_workflow.chat_id)
                                    .wrap_mode(egui::TextWrapMode::Wrap);
                                if ui.add_enabled(enabled, button).on_hover_text(id).clicked() {
                                    self.run_operator_operation(ctx, "Private chat get", json!({"chat-id":id, "offset":"-1"}));
                                }
                            }
                        }
                    });
                }
            }
            if let Some(notice) = &self.knowledge_workflow.chat_notice {
                ui.colored_label(ui.visuals().warn_fg_color, notice);
            }
            let current = self.knowledge_workflow.chat_current.clone();
            if let Some(chat) = current.as_ref() {
                ui.small(chat["id"].as_str().unwrap_or_default());
                ui.horizontal_wrapped(|ui| {
                    for (field, label) in [("previous_offset", "Previous conversation turns"),
                                           ("next_offset", "Next conversation turns")] {
                        if let Some(offset) = chat[field].as_u64() {
                            if ui.add_enabled(ready, egui::Button::new(translations::text(locale, label))).clicked() {
                                self.run_operator_operation(ctx, "Private chat get", json!({
                                    "chat-id":chat["id"], "offset":offset.to_string()
                                }));
                            }
                        }
                    }
                });
                if let Some(turns) = chat["turns"].as_array() {
                    for turn in turns {
                        ui.separator();
                        ui.strong(turn["question"].as_str().unwrap_or_default());
                        let answer = &turn["answer"];
                        if let Some(statements) = answer["statements"].as_array() {
                            if statements.is_empty() {
                                ui.small(translations::text(locale, "No current cited declarations or drafts matched."));
                            }
                            for statement in statements {
                                let provisional_label = match statement["origin_kind"].as_str() {
                                    Some("source_candidate") => Some("Source candidate for review"),
                                    Some("generated_draft") => Some("Generated draft for review"),
                                    _ => None,
                                };
                                if let Some(label) = provisional_label {
                                    ui.small(translations::text(locale, label));
                                }
                                ui.add(egui::Label::new(statement["statement"].as_str().unwrap_or_default()).wrap());
                                if let Some(sources) = statement["sources"].as_array() {
                                    for source in sources {
                                        ui.small(format!("{}:{}–{}", source["path"].as_str().unwrap_or_default(),
                                            source["start_line"], source["end_line"]));
                                    }
                                }
                                let locators = private_chat_source_locators(statement);
                                if ui.add_enabled(business_logic_review_available(self, &locators),
                                    egui::Button::new(translations::text(locale, "Review answer for sharing"))).clicked() {
                                    open_business_logic_review(self, ctx, "observation",
                                        "Reviewed knowledge answer", statement["statement"].as_str().unwrap_or_default(),
                                        locators, None);
                                }
                            }
                        }
                        if answer["selection_complete"] != true {
                            ui.small(translations::text(locale, "The selection is incomplete."));
                        }
                    }
                }
                let delete_ready = ready && self.operator_catalog.iter().any(|entry| entry["name"] == "Private chat delete");
                if ui.add_enabled(delete_ready, egui::Button::new(translations::text(locale, "Delete private conversation"))).clicked() {
                    self.run_operator_operation(ctx, "Private chat delete", json!({
                        "chat-id":chat["id"], "expected-revision":chat["revision"].to_string(),
                        "operation-id":crate::knowledge_workflow::private_chat_operation_id()
                    }));
                }
            }
            let label = ui.label(translations::text(locale, "Private question"));
            ui.add(egui::TextEdit::multiline(&mut self.knowledge_workflow.chat_draft)
                .desired_width(f32::INFINITY).desired_rows(3).char_limit(1000).interactive(ready)).labelled_by(label.id);
            ui.add_enabled_ui(ready && current.is_some(), |ui| {
                ui.checkbox(&mut self.knowledge_workflow.chat_follow_up,
                    translations::text(locale, "Use previous question for search"));
            });
            let send = ready && !self.knowledge_workflow.chat_draft.trim().is_empty()
                && self.operator_catalog.iter().any(|entry| entry["name"] == "Private chat ask");
            let ask = ui.horizontal_wrapped(|ui| {
                let response = ui.add_enabled_ui(send, |ui| {
                    theme::primary_button(ui, translations::text(locale, "Ask privately"))
                }).inner;
                ui.small(format!("{} / 1000", self.knowledge_workflow.chat_draft.chars().count()));
                response
            }).inner;
            if ask.clicked() {
                if self.knowledge_workflow.chat_id.is_empty() {
                    self.knowledge_workflow.chat_id = crate::knowledge_workflow::private_chat_id();
                }
                let revision = current.as_ref().and_then(|chat| chat["revision"].as_u64()).unwrap_or(0);
                self.run_operator_operation(ctx, "Private chat ask", json!({
                    "chat-id":self.knowledge_workflow.chat_id, "expected-revision":revision.to_string(),
                    "operation-id":crate::knowledge_workflow::private_chat_operation_id(),
                    "question":self.knowledge_workflow.chat_draft,
                    "follow-up":self.knowledge_workflow.chat_follow_up
                }));
            }
        });
    }

    pub(crate) fn knowledge_scroll_section_key(&self) -> &'static str {
        match self.knowledge_workflow.section {
            Section::Explore | Section::Indexed => "declarations",
            Section::Chat => "chat",
            Section::Records => "editor",
            Section::Handoffs => "handoffs",
            Section::Advanced => "advanced",
        }
    }

    pub(crate) fn knowledge_scroll_flow_key(&self, ctx: &egui::Context) -> usize {
        let selected = |key| {
            ctx.data(|data| data.get_temp::<usize>(key).unwrap_or(0))
        };
        match self.knowledge_workflow.section {
            Section::Handoffs => selected(knowledge_handoff_flow_id(self.scope_id)).min(1),
            Section::Advanced => {
                let panel = selected(knowledge_advanced_panel_id(self.scope_id)).min(6);
                match panel {
                    5 => {
                        7 + selected(knowledge_change_mode_id(self.scope_id)).min(1)
                    }
                    6 => 9,
                    value => 2 + value,
                }
            }
            _ => 0,
        }
    }

    fn run_knowledge_draft(
        &mut self,
        ctx: &egui::Context,
        label: &str,
        operation: &str,
        fields: Value,
    ) {
        let Some(entry) = self
            .operator_catalog
            .iter()
            .find(|entry| entry["name"] == operation)
        else {
            return;
        };
        if self.repo.trim().is_empty() {
            return;
        }
        let confirmed = entry["requires_confirmation"] == true;
        let payload = operator_request(operation, &self.repo, fields, confirmed);
        if confirmed {
            self.confirm(label, payload);
        } else {
            self.submit(ctx, label.into(), payload);
        }
    }

    fn knowledge_editor_busy(&self) -> bool {
        !self.can_navigate()
            || self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id
                    && (operation.label.starts_with("Knowledge")
                        || [editor::SAVE, editor::RECOVER].contains(&operation.label.as_str()))
            })
    }

    fn knowledge_editor(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.knowledge_workflow.editor.locale = self.locale;
        let busy = self.knowledge_editor_busy();
        let unresolved = self.knowledge_workflow.editor.recovery_ready();
        let ready = !self.repo.trim().is_empty() && !busy;
        let can_return_to_search = self
            .knowledge_workflow
            .editor
            .can_return_to_search(&self.knowledge_query, self.knowledge_limit);
        let back_to_search = declaration_steps(
            self.locale,
            ui,
            if self
                .knowledge_workflow
                .editor
                .outcome
                .as_ref()
                .is_some_and(|outcome| outcome.confirmed)
            {
                2
            } else if self.knowledge_workflow.editor.preview.is_some() {
                1
            } else {
                0
            },
            can_return_to_search,
        );
        if can_return_to_search {
            let clicked = if let Some(clicked) = back_to_search {
                clicked
            } else {
                theme::quiet_button(
                    ui,
                    translations::text(self.locale, "Back to search results"),
                )
                .on_hover_text(translations::text(
                    self.locale,
                    "Your draft and edits stay in the Editor.",
                ))
                .clicked()
            };
            if clicked {
                self.knowledge_workflow.editor.arm_search_return_focus();
                self.knowledge_workflow.section = Section::Explore;
            }
        }
        let switching = self.knowledge_workflow.editor.pending_selection_title().is_some();
        // Once the catalog has been read, the original instruction to refresh
        // is stale. Keep the receipt and show the field comparison instead.
        let comparing = self.knowledge_workflow.editor.has_verified_conflict_readback()
            && self.knowledge_workflow.editor.recovery_ready()
            && self.knowledge_workflow.editor.conflicting_record.is_some()
            && self.knowledge_workflow.editor.reviewed_conflict_record().is_some();
        if !comparing {
            if let Some(outcome) = &self.knowledge_workflow.editor.outcome {
                handoff_outcome(self.locale, ui, KnowledgeResultScope::Record, outcome);
            }
        }
        if self.knowledge_workflow.editor.recovery_ready() {
            if let (Some(current), Some(reviewed)) = (
                self.knowledge_workflow.editor.conflicting_record.clone(),
                self.knowledge_workflow.editor.reviewed_conflict_record().cloned(),
            ) {
                let definite_conflict = self
                    .knowledge_workflow
                    .editor
                    .conflict_write_was_rejected();
                ui.strong(translations::text(
                    self.locale,
                    if definite_conflict {
                        "The write was explicitly rejected because the revision changed. Your draft and original revision remain unchanged; nothing was saved or merged."
                    } else {
                        "The save result is unknown. Different catalog values do not prove whether your save applied. Recover the exact operation before creating another draft."
                    },
                ));
                ui.label(translations::text(
                    self.locale,
                    if comparing {
                        "Select the fields to keep from your draft. Other fields will use the current catalog values."
                    } else if definite_conflict {
                        "Next step: refresh the catalog and compare values below. Current values stay selected until you choose reviewed values."
                    } else {
                        "The current catalog values are shown for comparison only. Keep the reviewed draft and recover the same operation."
                    },
                ));
                let changed = knowledge_conflict_fields(&current, &reviewed);
                if changed.is_empty() {
                    ui.label(translations::text(self.locale, "No editable fields differ. The catalog revision still changed."));
                } else {
                    ui.strong(translations::text(self.locale, "Changed fields"));
                    let side_by_side = ui.available_width() >= 640.0;
                    for (field, current_value, reviewed_value) in changed {
                        ui.separator();
                        let field_label = match field {
                            "title" => "Title",
                            "statement" => "Statement",
                            "layer" => "Layer",
                            _ => field,
                        };
                        ui.label(translations::text(self.locale, field_label));
                        let field_index = match field {
                            "title" => 0,
                            "statement" => 1,
                            "layer" => 2,
                            _ => continue,
                        };
                        if definite_conflict
                            && self.knowledge_workflow.editor.has_verified_conflict_readback()
                        {
                            let mut selected = self
                                .knowledge_workflow
                                .editor
                                .conflict_field_selected(field_index);
                            if ui
                                .checkbox(
                                    &mut selected,
                                    translations::text(
                                    self.locale,
                                    match field {
                                        "title" => "Use reviewed title",
                                        "statement" => "Use reviewed statement",
                                        _ => "Use reviewed layer",
                                    },
                                    ),
                                )
                                .changed()
                            {
                                self.knowledge_workflow
                                    .editor
                                    .set_conflict_field_selected(field_index, selected);
                            }
                        }
                        if side_by_side {
                            ui.columns(2, |columns| {
                                columns[0].small(translations::text(
                                    self.locale,
                                    "Current revision in the catalog",
                                ));
                                columns[0].add(egui::Label::new(current_value).wrap());
                                columns[1]
                                    .small(translations::text(self.locale, "Your reviewed draft"));
                                columns[1].add(egui::Label::new(reviewed_value).wrap());
                            });
                        } else {
                            ui.small(translations::text(
                                self.locale,
                                "Current revision in the catalog",
                            ));
                            ui.add(egui::Label::new(current_value).wrap());
                            ui.small(translations::text(self.locale, "Your reviewed draft"));
                            ui.add(egui::Label::new(reviewed_value).wrap());
                        }
                    }
                }

                if definite_conflict && self.knowledge_workflow.editor.has_verified_conflict_readback() {
                    let can_start = self.knowledge_workflow.editor.can_start_conflict_draft();
                    if ui
                        .add_enabled(
                            can_start && !busy,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Start a new draft from current revision",
                            )),
                        )
                        .clicked()
                    {
                        if let Err(message) = self.knowledge_workflow.editor.start_conflict_draft() {
                            self.knowledge_workflow.editor.notice = Some(message.into());
                        }
                    }
                }
                if self.handoff_button(ui, "Refresh catalog", "Knowledge catalog", true, busy) {
                    self.run_operator_operation(ctx, "Knowledge catalog", json!({}));
                }
                if !definite_conflict
                    && self.handoff_button(
                        ui,
                        "Recover the reviewed save",
                        "Knowledge batch recovery",
                        true,
                        busy,
                    )
                {
                    if let Some(fields) = self.knowledge_workflow.editor.apply_fields(true) {
                        self.run_knowledge_draft(
                            ctx,
                            editor::RECOVER,
                            "Knowledge batch recovery",
                            fields,
                        );
                    }
                }
            } else if self
                .knowledge_workflow
                .editor
                .conflict_write_was_rejected()
            {
                ui.label(translations::text(self.locale, "The current record and writable mode are not both verified. Keep the reviewed draft and refresh the catalog."));
                if self.handoff_button(ui, "Refresh catalog", "Knowledge catalog", true, busy) {
                    self.run_operator_operation(ctx, "Knowledge catalog", json!({}));
                }
                if let Some(draft) = self.knowledge_workflow.editor.draft.as_ref() {
                    ui.small(translations::text(self.locale, "Your reviewed draft"));
                    ui.add(egui::Label::new(draft.title.as_str()).wrap());
                    let statement = draft.statement.as_str();
                    if statement.chars().nth(240).is_some() {
                        ui.collapsing(translations::text(self.locale, "Read full statement"), |ui| {
                            ui.add(egui::Label::new(statement).wrap());
                        });
                    } else if !statement.trim().is_empty() {
                        ui.add(egui::Label::new(statement).wrap());
                    }
                }
            } else if self.handoff_button(
                ui,
                "Recover the reviewed save",
                "Knowledge batch recovery",
                true,
                busy,
            ) {
                if let Some(fields) = self.knowledge_workflow.editor.apply_fields(true) {
                    self.run_knowledge_draft(ctx, editor::RECOVER, "Knowledge batch recovery", fields);
                }
            }
            if comparing {
                if let Some(outcome) = &self.knowledge_workflow.editor.outcome {
                    knowledge_response_details(self.locale, ui, KnowledgeResultScope::Record, outcome);
                }
            }
            if let Some(path) = self.knowledge_workflow.editor.retained_path() {
                ui.collapsing(
                    translations::text(self.locale, "Retained recovery input"),
                    |ui| {
                        ui.monospace(path);
                    },
                );
            }
        }
        if self.knowledge_workflow.editor.recovery_ready()
            && self
                .knowledge_workflow
                .editor
                .conflict_write_was_rejected()
        {
            return;
        }
        if !switching && self.knowledge_workflow.editor.outcome.is_none() {
            if let Some(preview) = self.knowledge_workflow.editor.preview.clone() {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    knowledge_heading(self.locale, ui, "Reviewed publication", "");
                    let mut reviewed_values = vec![
                        ("Project root", self.repo.clone()),
                        (
                            "Record",
                            preview.record["id"].as_str().unwrap_or("—").to_owned(),
                        ),
                    ];
                    if let Some(draft) = self
                        .knowledge_workflow
                        .editor
                        .draft
                        .as_ref()
                        .filter(|draft| !draft.new_record)
                    {
                        let before = &draft.record["payload"];
                        if before["title"] != preview.record["payload"]["title"] {
                            if let Some(value) = before["title"]
                                .as_str()
                                .filter(|value| !value.trim().is_empty())
                            {
                                reviewed_values.push(("Previous title", value.to_owned()));
                            }
                        }
                    }
                    reviewed_values.push((
                        "Title",
                        preview.record["payload"]["title"]
                            .as_str()
                            .unwrap_or("—")
                            .to_owned(),
                    ));
                    if let Some(draft) = self
                        .knowledge_workflow
                        .editor
                        .draft
                        .as_ref()
                        .filter(|draft| !draft.new_record)
                    {
                        let before = &draft.record["payload"];
                        if before["statement"] != preview.record["payload"]["statement"] {
                            if let Some(value) = before["statement"]
                                .as_str()
                                .filter(|value| !value.trim().is_empty())
                            {
                                reviewed_values.push(("Previous statement", value.to_owned()));
                            }
                        }
                    }
                    reviewed_values.push((
                        "Statement",
                        preview.record["payload"]["statement"]
                            .as_str()
                            .unwrap_or("—")
                            .to_owned(),
                    ));
                    if let Some(draft) = self
                        .knowledge_workflow
                        .editor
                        .draft
                        .as_ref()
                        .filter(|draft| !draft.new_record)
                    {
                        let before = &draft.record["payload"];
                        if before["layer"] != preview.record["payload"]["layer"] {
                            let layer = |value: &Value| knowledge_enum_label(
                                self.locale,
                                KnowledgeEnum::Layer,
                                value.as_str().unwrap_or("unknown"),
                            );
                            reviewed_values.push((
                                "Layer",
                                format!(
                                    "{} → {}",
                                    layer(&before["layer"]),
                                    layer(&preview.record["payload"]["layer"])
                                ),
                            ));
                        }
                    }
                    if ui.available_width() > 500.0 {
                        egui::Grid::new("knowledge_reviewed_values")
                            .num_columns(2)
                            .max_col_width(ui.available_width() - 166.0)
                            .min_row_height(22.0)
                            .spacing(egui::vec2(12.0, 3.0))
                            .show(ui, |ui| {
                                ui.spacing_mut().interact_size.y = 22.0;
                                for (label, value) in &reviewed_values {
                                    ui.small(translations::text(self.locale, label));
                                    let value = egui::RichText::new(value.as_str());
                                    let value = if matches!(*label, "Project root" | "Record") {
                                        value.monospace()
                                    } else {
                                        value
                                    };
                                    ui.add(egui::Label::new(value).wrap());
                                    ui.end_row();
                                }
                            });
                    } else {
                        for (label, value) in &reviewed_values {
                            ui.small(translations::text(self.locale, label));
                            let value = egui::RichText::new(value.as_str());
                            let value = if matches!(*label, "Project root" | "Record") {
                                value.monospace()
                            } else {
                                value
                            };
                            ui.add(egui::Label::new(value).wrap());
                            ui.add_space(2.0);
                        }
                    }
                    ui.small(translations::text(
                        self.locale,
                        if preview.revision.is_empty() {
                            "Creates a new declaration in this repository."
                        } else {
                            "Updates only the exact revision selected from the catalog."
                        },
                    ));
                    if !preview.writable {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            translations::text(
                                self.locale,
                                "Repository knowledge is read only. This preview cannot be saved.",
                            ),
                        );
                    }
                    handoff_preview_details(
                        self.locale,
                        ui,
                        KnowledgeResultScope::Record,
                        "Bound review receipt",
                        &[
                            ("Expected revision", &preview.revision),
                            ("Preview digest", &preview.digest),
                        ],
                    );
                    ui.horizontal_wrapped(|ui| {
                        if ui.add_enabled(!busy, egui::Button::new(translations::text(self.locale, "Back to editing"))).clicked() {
                            self.knowledge_workflow.editor.discard_review();
                            return;
                        }
                        if self.handoff_button(
                            ui,
                            "Save reviewed record",
                            "Knowledge batch apply",
                            self.knowledge_workflow.editor.apply_ready(),
                            busy,
                        ) {
                            if let Some(fields) = self.knowledge_workflow.editor.apply_fields(false) {
                                self.run_knowledge_draft(
                                    ctx,
                                    editor::SAVE,
                                    "Knowledge batch apply",
                                    fields,
                                );
                            }
                        }
                    });
                });
                return;
            }
        }
        ui.horizontal_wrapped(|ui| {
            let valid = self
                .knowledge_workflow
                .editor
                .draft
                .as_ref()
                .is_some_and(|draft| draft.materialize(self.locale).is_ok());
            if self.handoff_button(
                ui,
                "Review changes",
                "Knowledge batch preview",
                valid && !unresolved && !switching && self.knowledge_workflow.editor.outcome.is_none(),
                busy,
            ) {
                match self.knowledge_workflow.editor.begin_preview() {
                    Ok(fields) => self.run_knowledge_draft(
                        ctx,
                        editor::PREVIEW,
                        "Knowledge batch preview",
                        fields,
                    ),
                    Err(error) => self.knowledge_workflow.editor.notice = Some(error),
                }
            }
            if self.handoff_button(ui, "Refresh catalog", "Knowledge catalog", true, busy) {
                self.run_operator_operation(ctx, "Knowledge catalog", json!({}));
            }
            if knowledge_primary(
                ui,
                translations::text(self.locale, "New declaration"),
                ready
                    && !unresolved
                    && self
                        .knowledge_workflow
                        .editor
                        .pending_selection_title()
                        .is_none()
                    && self.knowledge_workflow.editor.loaded
                    && self.knowledge_workflow.editor.mode != "read_only",
            )
            .clicked()
            {
                self.knowledge_workflow.editor.new_record();
            }
            if self.knowledge_workflow.editor.loaded {
                ui.small(
                    translations::text(self.locale, "{count} loaded · {mode}")
                        .replace(
                            "{count}",
                            &self.knowledge_workflow.editor.records.len().to_string(),
                        )
                        .replace(
                            "{mode}",
                            &knowledge_enum_label(
                                self.locale,
                                KnowledgeEnum::EditorMode,
                                &self.knowledge_workflow.editor.mode,
                            ),
                        ),
                )
                .on_hover_text(knowledge_enum_tooltip(
                    self.locale,
                    &self.knowledge_workflow.editor.mode,
                ));
            }
        });
        let editor_notice = self.knowledge_workflow.editor.notice.as_deref();
        let editor_unloaded = !self.knowledge_workflow.editor.loaded
            && self.knowledge_workflow.editor.draft.is_none();
        let missing_catalog = editor_unloaded
            && editor_notice
                .is_some_and(|notice| notice.to_ascii_lowercase().contains("filenotfounderror"));
        if editor_unloaded {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Declarations not loaded"),
                translations::text(
                    self.locale,
                    if missing_catalog {
                        "The knowledge catalog is not available. Initialize knowledge for this project, then load it again."
                    } else {
                        "Load the catalog to select or write a declaration. Find repository setup under Advanced."
                    },
                ),
            );
            if missing_catalog
                && ui
                    .button(translations::text(self.locale, "Open initialization form"))
                    .clicked()
            {
                self.knowledge_workflow.section = Section::Advanced;
                ui.ctx().data_mut(|data| {
                    data.insert_temp(knowledge_advanced_panel_id(self.scope_id), 1usize)
                });
            }
        }
        if let Some(notice) = editor_notice {
            if missing_catalog {
                ui.collapsing(translations::text(self.locale, "Technical details"), |ui| {
                    ui.add(egui::Label::new(notice).wrap());
                });
            } else {
                ui.colored_label(ui.visuals().warn_fg_color, notice);
            }
        }
        if self.knowledge_workflow.editor.incomplete {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "This catalog is incomplete. Only loaded, valid records can be selected; missing records have not been ruled out."));
        }
        let choices = self
            .knowledge_workflow
            .editor
            .records
            .iter()
            .enumerate()
            .filter(|(_, item)| self.knowledge_workflow.editor.can_select_record(item))
            .map(|(index, item)| {
                (
                    index,
                    item["record"]["id"].as_str().unwrap_or_default().to_owned(),
                    item["record"]["payload"]["title"]
                        .as_str()
                        .unwrap_or_default()
                        .to_owned(),
                    item["record"]["kind"]
                        .as_str()
                        .unwrap_or_default()
                        .to_owned(),
                )
            })
            .collect::<Vec<_>>();
        if !choices.is_empty() {
            let selected_id = self
                .knowledge_workflow
                .editor
                .draft
                .as_ref()
                .and_then(|draft| draft.record["id"].as_str())
                .unwrap_or_default()
                .to_owned();
            let selected = choices
                .iter()
                .find(|(_, id, _, _)| id == &selected_id)
                .map(|(_, _, title, _)| title.clone())
                .unwrap_or_else(|| {
                    translations::text(self.locale, "Select a declaration to edit…").into()
                });
            ui.add_enabled_ui(
                ready
                    && !unresolved
                    && self
                        .knowledge_workflow
                        .editor
                        .pending_selection_title()
                        .is_none(),
                |ui| {
                    egui::ComboBox::from_id_salt("knowledge_edit_record")
                        .selected_text(selected)
                        .width(ui.available_width().min(640.0))
                        .show_ui(ui, |ui| {
                            for (index, id, title, kind) in choices {
                                let response = ui.selectable_label(
                                    selected_id == id,
                                    format!(
                                        "{title} · {}",
                                        knowledge_enum_label(
                                            self.locale,
                                            KnowledgeEnum::RecordKind,
                                            &kind,
                                        )
                                    ),
                                );
                                let clicked = response.clicked();
                                response.on_hover_text(knowledge_enum_tooltip(self.locale, &kind));
                                if clicked {
                                    self.knowledge_workflow.editor.select(index);
                                }
                            }
                        });
                },
            );
        }
        if let Some(target) = self
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .map(|title| {
                if title == "New declaration" {
                    translations::text(self.locale, "New declaration").to_owned()
                } else {
                    title.to_owned()
                }
            })
        {
            ui.add_space(10.0);
            theme::card(ui).show(ui, |ui| {
                ui.strong(translations::text(
                    self.locale,
                    "Unsaved declaration changes",
                ));
                ui.label(translations::text(
                    self.locale,
                    "Switching declarations will discard the changes in the current form.",
                ));
                ui.label(
                    translations::text(self.locale, "Continue to: {target}")
                        .replace("{target}", &target),
                );
                ui.horizontal_wrapped(|ui| {
                    if ui
                        .button(translations::text(self.locale, "Keep editing"))
                        .clicked()
                    {
                        self.knowledge_workflow.editor.keep_editing();
                    }
                    if ui
                        .add_enabled(
                            ready && !unresolved,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Discard and continue",
                            )),
                        )
                        .clicked()
                    {
                        self.knowledge_workflow.editor.discard_and_continue();
                    }
                });
            });
        }
        let mut edited = false;
        if let Some(draft) = &mut self.knowledge_workflow.editor.draft {
            ui.add_space(10.0);
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.add_enabled_ui(ready && !unresolved && !switching && self.knowledge_workflow.editor.mode != "read_only", |ui| {
                    ui.horizontal_wrapped(|ui| {
                        let mut kind = draft.record["kind"].as_str().unwrap_or("requirement").to_owned();
                        if draft.new_record {
                            let before = kind.clone();
                            egui::ComboBox::from_id_salt("knowledge_record_kind")
                                .selected_text(editor::KINDS.iter().find(|(value, _)| *value == kind).map(|(_, label)| translations::text(self.locale, label)).unwrap_or(translations::text(self.locale, "Record type")))
                                .show_ui(ui, |ui| { for (value, label) in editor::KINDS { ui.selectable_value(&mut kind, (*value).into(), translations::text(self.locale, label)); } });
                            if kind != before { draft.record["kind"] = json!(kind); edited = true; }
                        } else {
                            ui.strong(knowledge_enum_label(self.locale, KnowledgeEnum::RecordKind, &kind))
                                .on_hover_text(knowledge_enum_tooltip(self.locale, &kind));
                        }
                        let before = draft.layer.clone();
                        egui::ComboBox::from_id_salt("knowledge_record_layer")
                            .selected_text(knowledge_enum_label(self.locale, KnowledgeEnum::Layer, &draft.layer))
                            .show_ui(ui, |ui| {
                            for (value, label) in [("intended", translations::text(self.locale, "Intended behavior")), ("observed", translations::text(self.locale, "Observed behavior")), ("interpretation", translations::text(self.locale, "Interpretation"))] {
                                ui.selectable_value(&mut draft.layer, value.into(), label);
                            }
                        }).response.on_hover_text(knowledge_enum_tooltip(self.locale, &draft.layer));
                        edited |= before != draft.layer;
                    });
                    let label = ui.label(translations::text(self.locale, "Title"));
                    edited |= ui.add(egui::TextEdit::singleline(&mut draft.title).desired_width(f32::INFINITY)
                        .hint_text(translations::text(self.locale, "A specific, readable name"))).labelled_by(label.id).changed();
                    let label = ui.label(translations::text(self.locale, "Statement"));
                    edited |= ui.add(egui::TextEdit::multiline(&mut draft.statement).desired_rows(3)
                        .desired_width(f32::INFINITY).hint_text(translations::text(self.locale, "Describe the requirement, behavior, or operational knowledge."))).labelled_by(label.id).changed();
                    edited |= edit_test_targets(self.locale, ui, &mut draft.record);
                    ui.small(translations::text(self.locale, "{title} / 160 title characters · {statement} / 2,000 statement characters").replace("{title}", &draft.title.chars().count().to_string()).replace("{statement}", &draft.statement.chars().count().to_string()));
                });
                knowledge_sources(self.locale, ui, &draft.record, None);
                if let Err(reason) = draft.materialize(self.locale) { ui.small(reason); }
            });
        }
        if edited {
            self.knowledge_workflow.editor.discard_review();
        }
        ui.small(translations::text(self.locale, "Finding reviews and JSON imports are available under Advanced. Generated records keep their original provenance."));
    }

    fn knowledge_browse_pending(&self) -> Option<&'static str> {
        self.operations.iter().find_map(|operation| {
            if operation.scope_id != self.scope_id {
                return None;
            }
            match operation.label.as_str() {
                "Knowledge query" => Some("Searching declarations…"),
                "Knowledge catalog" => Some("Loading declaration catalog…"),
                _ => None,
            }
        })
    }

    fn knowledge_catalog_loading(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id
                && operation.key.starts_with("operator_catalog:")
        }) {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(
                    self.locale,
                    "Loading knowledge actions…",
                ));
            });
            return;
        }
        ui.label(translations::text(
            self.locale,
            "Knowledge actions have not been loaded.",
        ));
        if theme::primary_button(
            ui,
            translations::text(self.locale, "Load knowledge actions"),
        )
        .clicked()
        {
            self.refresh(ctx);
        }
    }

    fn knowledge_catalog_results(&mut self, ui: &mut egui::Ui) {
        if let Some(message) = self.knowledge_browse_pending() {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(self.locale, message));
            });
            return;
        }
        let query_matches = ui.ctx().data(|data| {
            data.get_temp::<String>(knowledge_search_query_id(self.scope_id, false))
                .is_none_or(|submitted| submitted == self.knowledge_query)
        });
        if !query_matches
            && (self.knowledge_workflow.search_result.is_some()
                || self.knowledge_workflow.browse_error.is_some())
        {
            ui.small(translations::text(
                self.locale,
                "The query changed. Search again to refresh these results.",
            ));
            return;
        }
        if let Some(message) = &self.knowledge_workflow.browse_error {
            let missing_catalog = message.to_ascii_lowercase().contains("filenotfounderror");
            theme::empty_state(
                ui,
                translations::text(self.locale, "Could not load declarations"),
                translations::text(
                    self.locale,
                    if missing_catalog {
                        "Catalog unavailable yet. Choose Browse all after initialization."
                    } else {
                        "Run another search or choose Browse all to load the catalog."
                    },
                ),
            );
            if missing_catalog {
                if ui
                    .button(translations::text(self.locale, "Open initialization form"))
                    .clicked()
                {
                    self.knowledge_workflow.section = Section::Advanced;
                    ui.ctx().data_mut(|data| {
                        data.insert_temp(knowledge_advanced_panel_id(self.scope_id), 1usize)
                    });
                }
            }
            if !message.is_empty() {
                ui.collapsing(translations::text(self.locale, "Technical details"), |ui| {
                    ui.add(egui::Label::new(message).wrap());
                });
            }
            return;
        }
        let can_select = !self.knowledge_editor_busy()
            && !self.knowledge_workflow.editor.recovery_ready()
            && self
                .knowledge_workflow
                .editor
                .pending_selection_title()
                .is_none();
        let search_result = self.knowledge_workflow.search_result.clone();
        let search = search_result.as_ref();
        let rows = if let Some(search) = search {
            search["records"].as_array().cloned().unwrap_or_default()
        } else {
            self.knowledge_workflow.editor.records.clone()
        };
        let untitled = translations::text(self.locale, "Untitled declaration");
        let mut title_counts = std::collections::HashMap::<&str, usize>::with_capacity(rows.len());
        for item in &rows {
            let title = item["record"]["payload"]["title"]
                .as_str()
                .unwrap_or(untitled);
            *title_counts.entry(title).or_default() += 1;
        }
        let return_focus_index = self
            .knowledge_workflow
            .editor
            .pending_search_return_index(
                &rows,
                &self.knowledge_query,
                self.knowledge_limit,
            );
        if search.is_none() && !self.knowledge_workflow.editor.loaded {
            return;
        }
        ui.add_space(0.0);
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(if search.is_some() { translations::text(self.locale, "Search results") } else { translations::text(self.locale, "Repository declarations") }, 17.0));
            ui.small(translations::text(self.locale, "{count} loaded").replace("{count}", &rows.len().to_string()))
                .on_hover_text(translations::text(self.locale, "Declarations describe intended, observed or interpreted behavior. Source freshness and runtime verification are separate."));
        });
        let business_search = search.and_then(|value| value.get("business_logic_search"));
        if let Some(page) = search.and_then(|value| value.get("business_logic_record_page")) {
            let context = ui.ctx().clone();
            let ready = self.can_navigate();
            let offset = page["offset"].as_u64().unwrap_or(0);
            let total = page["total"].as_u64().unwrap_or(0);
            ui.small(format!("{} / {}", offset, total));
            if page["total_is_complete"] == false {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "Only part of the business record catalog is available. The total is incomplete."));
            }
            if page["status"] != "available" && page["status"] != "inventory_incomplete" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "The business record catalog changed or the page is unavailable. Restart browsing."));
            }
            ui.horizontal_wrapped(|ui| {
                for (field, label) in [
                    ("previous_query", "Previous business records"),
                    ("next_query", "Next business records"),
                    ("restart_query", "Restart business records"),
                ] {
                    if let Some(query) = page[field].as_str() {
                        if self.business_record_page_button(ui, &context, label, query, ready) {
                            break;
                        }
                    }
                }
            });
        }
        if search.is_some_and(|value| value["query_mode"] == "business_logic_overview") && business_search.is_none() {
            let page = search.and_then(|value| value.get("business_logic_source_page"));
            let current = page.and_then(|value| value["page"].as_u64());
            let context = ui.ctx().clone();
            let ready = self.can_navigate();
            let catalog_changed = page.is_some_and(|value| value["status"] == "catalog_changed");
            let draft_changed = page.is_some_and(|value| value["status"] == "draft_changed");
            if draft_changed {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "The business logic draft changed. Restart browsing to load the current claims."));
                if let Some(query) = page.and_then(|value| value["restart_query"].as_str()) {
                    self.business_logic_draft_page_button(ui, &context, "Restart business logic claims", query, ready);
                }
            } else if catalog_changed {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "Business logic sources changed while browsing. Restart from the first source."));
                if self.business_logic_source_page_button(ui, &context, "Restart source browsing", 0, None, ready) {
                    return;
                }
            } else {
                if let Some(page) = page {
                    ui.small(format!("{} / {} · {}", current.unwrap_or(0) + 1,
                        page["total_files"].as_u64().unwrap_or(0),
                        page["path"].as_str().unwrap_or("")));
                }
                let revision = page.and_then(|value| value["catalog_revision"].as_str());
                let next = page.and_then(|value| value["next_page"].as_u64());
            if let Some(links) = page.and_then(|value| value.get("scenario_links")) {
                ui.small(translations::text(self.locale, "Static scenario step matches. Test execution is unverified."));
                if links["status"] != "available" || links["unavailable_files"].as_u64().unwrap_or(0) > 0
                    || links["limited_files"].as_u64().unwrap_or(0) > 0 {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Some step definitions could not be checked."));
                }
                if let Some(matches) = links["links"].as_array() {
                    for item in matches {
                        let step = &item["scenario_step"];
                        let definition = &item["definition"];
                        ui.small(format!("{}:{} → {}:{} · {}", step["path"].as_str().unwrap_or(""),
                            step["line"].as_u64().unwrap_or(0), definition["path"].as_str().unwrap_or(""),
                            definition["line"].as_u64().unwrap_or(0), definition["symbol"].as_str().unwrap_or("")));
                        ui.monospace(definition["quote"].as_str().unwrap_or(""));
                    }
                }
                if let Some(query) = links["next_query"].as_str() {
                    let clicked = self.knowledge_button(ui, &context, "Next step definitions", "Knowledge query",
                        json!({"query":query,"limit":self.knowledge_limit.to_string()}), ready);
                    if clicked {
                        self.knowledge_query = query.to_owned();
                        self.knowledge_workflow.editor.clear_search_return();
                        context.data_mut(|data| data.insert_temp(knowledge_search_query_id(self.scope_id, false), self.knowledge_query.clone()));
                    }
                }
            }
            ui.horizontal_wrapped(|ui| {
                if self.business_record_page_button(ui, &context, "Browse business records",
                    "business logic records page 0", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file SQL relationships",
                    "business logic sql graph", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file Python calls",
                    "business logic python calls", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file JavaScript and TypeScript calls",
                    "business logic javascript calls", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file C# calls",
                    "business logic csharp calls", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file Rust calls",
                    "business logic rust calls", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file Go calls",
                    "business logic go calls", ready) {
                    return;
                }
                if self.business_logic_draft_page_button(ui, &context, "Cross-file PHP static references",
                    "business logic php calls", ready) {
                    return;
                }
                if ui.add_enabled(ready, egui::Button::new(translations::text(self.locale, "Search generated business logic"))).clicked() {
                    self.knowledge_query = "business logic search ".into();
                    self.knowledge_workflow.editor.clear_search_return();
                    context.memory_mut(|memory| memory.request_focus(
                        egui::Id::unique(("knowledge_query_input", self.scope_id, false)),
                    ));
                    context.request_repaint();
                }
                if current.is_none() && self.business_logic_source_page_button(ui, &context, "Browse business logic sources", 0, None, ready) {
                    return;
                }
                if let Some(current) = current {
                    if current > 0 && self.business_logic_source_page_button(ui, &context, "Previous source file", current - 1, revision, ready) {
                        return;
                    }
                    if let Some(next) = next {
                        self.business_logic_source_page_button(ui, &context, "Next source file", next, revision, ready);
                    }
                }
            });
            }
        }
        if let Some(results) = business_search {
            ui.small(translations::text(self.locale, "Generated business logic search results"));
            let context = ui.ctx().clone();
            let ready = self.can_navigate();
            if matches!(results["status"].as_str(), Some("search_changed" | "search_scan_budget_exceeded")) {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "Search results changed or could not be checked. Restart the search."));
                if let Some(query) = results["restart_query"].as_str() {
                    self.business_record_page_button(ui, &context, "Restart business search", query, ready);
                }
            }
            if results["pagination_status"] == "unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "Search continuation is unavailable. Browse business logic sources to continue."));
            }
            if let Some(query) = results["next_query"].as_str() {
                self.business_record_page_button(ui, &context, "Next business search results", query, ready);
            }
            if results["source_navigation"] == "unavailable" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                    "Source links are unavailable for this search. Browse sources to continue."));
            }
            if results["pagination_status"] == "unavailable" || results["source_navigation"] == "unavailable" {
                self.business_logic_source_page_button(ui, &context, "Browse business logic sources", 0, None, ready);
            }
            if results["status"] != "available" {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Business logic search is unavailable or the query is invalid."));
            }
            if results["truncated"] == true || results["page_scan_status"] != "complete"
                || results["stale_candidates"].as_u64().unwrap_or(0) > 0 {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Search coverage is incomplete. Some source drafts may be missing or stale."));
            }
            if let Some(matches) = results["matches"].as_array() {
                if matches.is_empty() && results["status"] == "available" {
                    let message = if results["next_query"].is_string() {
                        "No current matches on this page. Continue to search."
                    } else { "No matching current business logic drafts were found." };
                    ui.label(translations::text(self.locale, message));
                }
                let context = ui.ctx().clone();
                let ready = self.can_navigate();
                for item in matches {
                    let path = item["path"].as_str().unwrap_or("");
                    egui::CollapsingHeader::new(path).default_open(true).show(ui, |ui| {
                        if let Some(query) = item["source_query"].as_str() {
                            self.business_record_page_button(ui, &context, "Open matching source", query, ready);
                        }
                        project_business_logic_draft(self, ui, &context, &item["business_logic"]);
                    });
                }
            }
        }
        let business_draft = search
            .and_then(|search| search.get("business_logic_draft"))
            .or_else(|| {
                search
                    .and_then(|search| search.get("business_logic_source_page"))
                    .and_then(|page| page.get("business_logic"))
            })
            .filter(|draft| draft.is_object());
        if let Some(draft) = business_draft.cloned() {
            let context = ui.ctx().clone();
            project_business_logic_draft(self, ui, &context, &draft);
            super::business_logic_graph::show(ui, self.locale, &draft);
        } else if business_search.is_none() && search.is_some_and(|search| search["query_mode"] == "business_logic_overview") {
            let message = match search.and_then(|value| value.get("business_logic_source_page")) {
                Some(_) => "This source file has no current business logic evidence.",
                None => match search.and_then(|value| value["business_logic_status"].as_str()) {
                Some("card_too_large" | "invalid_card" | "store_unavailable") =>
                    "The stored business logic could not be read. Check preprocessing diagnostics.",
                Some("no_project_card") => "No project card exists yet. Check project preprocessing status.",
                _ => "No generated business logic draft is available. Check project preprocessing status.",
                },
            };
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, message));
        }
        if let Some(answer) = search.and_then(|search| search.get("grounded_answer")) {
            egui::CollapsingHeader::new(translations::text(self.locale, "Source-backed answer"))
                .default_open(true).show(ui, |ui| {
                ui.small(translations::text(self.locale, "This answer summarizes selected declarations. Runtime behavior is unverified."));
                if answer["selection_complete"] != true {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The selection is incomplete."));
                }
                if let Some(count) = answer["omitted_record_count"].as_u64().filter(|count| *count > 0) {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        translations::text(self.locale, "Declarations omitted from the answer: {count}.")
                            .replace("{count}", &count.to_string()));
                }
                if let Some(conflicts) = answer["conflicting_claim_keys"].as_array() {
                    for key in conflicts.iter().filter_map(Value::as_str) {
                        ui.colored_label(ui.visuals().warn_fg_color, format!("{} · {}", translations::text(self.locale, "Conflicting declarations"), key));
                    }
                }
                if let Some(statements) = answer["statements"].as_array() {
                    for statement in statements {
                        ui.strong(statement["title"].as_str().unwrap_or_default());
                        ui.label(statement["statement"].as_str().unwrap_or_default());
                        ui.small(format!("{} / {} · {} · {}", statement["kind"].as_str().unwrap_or_default(),
                            statement["id"].as_str().unwrap_or_default(), statement["layer"].as_str().unwrap_or_default(),
                            statement["origin_kind"].as_str().unwrap_or_default()));
                        if let Some(sources) = statement["sources"].as_array() {
                            for source in sources {
                                ui.monospace(format!("{}:{}–{}", source["path"].as_str().unwrap_or_default(),
                                    source["start_line"], source["end_line"]));
                            }
                        }
                    }
                }
            });
        }
        if let Some(graph) = search.and_then(|search| search.get("graph")) {
            egui::CollapsingHeader::new(translations::text(self.locale, "Declared knowledge graph"))
                .default_open(true).show(ui, |ui| {
                ui.small(translations::text(self.locale, "Relations describe repository declarations. Runtime behavior is unverified."));
                if graph["truncated"] == true {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(
                        self.locale, "Graph traversal reached a depth, node, or edge limit.",
                    ));
                }
                if let Some(nodes) = graph["nodes"].as_array() {
                    for node in nodes {
                        ui.monospace(format!("{} / {} · {}",
                            node["kind"].as_str().unwrap_or_default(),
                            node["id"].as_str().unwrap_or_default(),
                            node["depth"].as_u64().unwrap_or_default()));
                    }
                }
                if let Some(edges) = graph["edges"].as_array() {
                    for edge in edges {
                        ui.monospace(format!("{} / {} —{}→ {} / {} · {}",
                            edge["source"]["kind"].as_str().unwrap_or_default(),
                            edge["source"]["id"].as_str().unwrap_or_default(),
                            edge["type"].as_str().unwrap_or_default(),
                            edge["target"]["kind"].as_str().unwrap_or_default(),
                            edge["target"]["id"].as_str().unwrap_or_default(),
                            edge["target_status"].as_str().unwrap_or_default()));
                    }
                }
                });
            if let (Some(kind), Some(id)) = (graph["root"]["kind"].as_str(), graph["root"]["id"].as_str()) {
                let query = format!("graph-history: {kind}/{id}");
                let context = ui.ctx().clone();
                let ready = self.can_navigate();
                self.business_record_page_button(ui, &context, "Graph history", &query, ready);
            }
        }
        if let Some(history) = search.and_then(|search| search.get("graph_history")) {
            egui::CollapsingHeader::new(translations::text(self.locale, "Graph history"))
                .default_open(true).show(ui, |ui| {
                if history["status"] != "available" {
                    ui.label(translations::text(self.locale, "Local Git history is unavailable."));
                    return;
                }
                ui.small(translations::text(self.locale, "Relations describe repository declarations. Runtime behavior is unverified."));
                ui.monospace(history["head"].as_str().unwrap_or_default());
                if let Some(snapshots) = history["snapshots"].as_array() {
                    for snapshot in snapshots {
                        egui::CollapsingHeader::new(snapshot["commit"].as_str().unwrap_or_default())
                            .show(ui, |ui| {
                            let graph = &snapshot["graph"];
                            if graph["root_found"] == false {
                                ui.label(translations::text(self.locale, "No matching declarations"));
                            }
                            if graph["truncated"] == true {
                                ui.label(translations::text(self.locale, "Graph traversal reached a depth, node, or edge limit."));
                            }
                            if let Some(nodes) = graph["nodes"].as_array() {
                                for node in nodes {
                                    ui.monospace(format!("{} / {} · {}", node["kind"].as_str().unwrap_or_default(),
                                        node["id"].as_str().unwrap_or_default(), node["depth"].as_u64().unwrap_or_default()));
                                }
                            }
                            if let Some(edges) = graph["edges"].as_array() {
                                for edge in edges {
                                    ui.monospace(format!("{} / {} —{}→ {} / {} · {}",
                                        edge["source"]["kind"].as_str().unwrap_or_default(), edge["source"]["id"].as_str().unwrap_or_default(),
                                        edge["type"].as_str().unwrap_or_default(), edge["target"]["kind"].as_str().unwrap_or_default(),
                                        edge["target"]["id"].as_str().unwrap_or_default(), edge["target_status"].as_str().unwrap_or_default()));
                                }
                            }
                        });
                    }
                }
                if let Some(cursor) = history["next_cursor"].as_str() {
                    let base = self.knowledge_query.split('~').next().unwrap_or_default();
                    let query = format!("{base}~{cursor}");
                    let context = ui.ctx().clone();
                    let ready = self.can_navigate();
                    self.business_record_page_button(ui, &context, "Older graph history", &query, ready);
                }
                });
        }
        if let Some(history) = search.and_then(|search| search.get("record_history")) {
            egui::CollapsingHeader::new(translations::text(self.locale, "Local record history"))
                .default_open(true).show(ui, |ui| {
                if history["status"] != "available" {
                    ui.label(translations::text(self.locale, "Local Git history is unavailable."));
                } else {
                    ui.monospace(history["head"].as_str().unwrap_or_default());
                    if let Some(branch) = history["branch"].as_str() {
                        ui.monospace(branch);
                    }
                    if history["checkout_matches_ref"] == false {
                        ui.colored_label(ui.visuals().warn_fg_color, translations::text(
                            self.locale, "History revision differs from the checkout.",
                        ));
                    }
                    if history["rename_detection"] == "git_similarity_50_percent" {
                        ui.small(translations::text(self.locale, "Git follows renames using similarity detection."));
                    }
                    if history["working_tree_changed"] == true {
                        ui.label(translations::text(self.locale, "The working record differs from Git."));
                    }
                    if let Some(commits) = history["commits"].as_array() {
                        if commits.is_empty() {
                            ui.label(translations::text(self.locale, "No committed history for this path."));
                        }
                        for commit in commits {
                            ui.monospace(format!("{} · {}", commit["commit"].as_str().unwrap_or_default(),
                                commit["committed_at"].as_i64().unwrap_or_default()));
                        }
                    }
                    if history["truncated"] == true {
                        ui.label(translations::text(self.locale, "Older commits are omitted."));
                    }
                    if let Some(changes) = history.get("record_changes") {
                        egui::CollapsingHeader::new(translations::text(self.locale, "Record changes"))
                            .default_open(true).show(ui, |ui| {
                            if let Some(entries) = changes["changes"].as_array() {
                                for entry in entries {
                                    ui.monospace(entry["commit"].as_str().unwrap_or_default());
                                    if entry["status"] != "compared" {
                                        ui.label(translations::text(self.locale, "Historical comparison unavailable or rejected by privacy checks."));
                                        continue;
                                    }
                                    if entry["record_identity_changed"] == true {
                                        ui.label(translations::text(self.locale, "Record identity changed across the rename."));
                                    }
                                    if let Some(sections) = entry["changed_sections"].as_array() {
                                        ui.small(sections.iter().filter_map(Value::as_str).collect::<Vec<_>>().join(", "));
                                    }
                                    if let Some(values) = entry["values"].as_object() {
                                        for (field, value) in values {
                                            ui.strong(field);
                                            ui.label(format!("{} · {}", translations::text(self.locale, "Previous value"),
                                                value["before"].as_str().unwrap_or("—")));
                                            ui.label(format!("{} · {}", translations::text(self.locale, "New value"),
                                                value["after"].as_str().unwrap_or("—")));
                                        }
                                    }
                                    if let Some(deltas) = entry["deltas"].as_object() {
                                        for (section, delta) in deltas {
                                            ui.strong(section);
                                            for (key, label) in [("added", "Added"), ("removed", "Removed")] {
                                                if let Some(items) = delta[key].as_array() {
                                                    for item in items {
                                                        let description = if section == "evidence" {
                                                            format!("{} · {}–{}", item["path"].as_str().unwrap_or_default(),
                                                                item["start_line"], item["end_line"])
                                                        } else {
                                                            format!("{} · {}/{}", item["type"].as_str().unwrap_or_default(),
                                                                item["target_kind"].as_str().unwrap_or_default(),
                                                                item["target_id"].as_str().unwrap_or_default())
                                                        };
                                                        ui.label(format!("{} · {}", translations::text(self.locale, label), description));
                                                    }
                                                }
                                            }
                                            if delta["truncated"] == true {
                                                ui.small(translations::text(self.locale, "More changes are omitted."));
                                            }
                                        }
                                    }
                                }
                            }
                            if changes["truncated"] == true {
                                ui.label(translations::text(self.locale, "Older record comparisons are omitted."));
                            }
                            });
                    }
                    ui.small(translations::text(self.locale, "Commit times are Unix seconds."));
                }
                });
        }
        if search.is_some_and(|result| matches!(result["query_mode"].as_str(), Some("graph_history" | "record_history"))) {
            return;
        }
        if rows.is_empty() {
            let (title, detail) = match search {
                Some(result) if result["complete"] != true || result["truncated"] == true => (
                    translations::text(self.locale, "No declarations in these results"),
                    translations::text(
                        self.locale,
                        "The search was incomplete. Try a more specific query.",
                    ),
                ),
                Some(_) => (
                    translations::text(self.locale, "No matching declarations"),
                    translations::text(self.locale, "Try a different query or choose Browse all."),
                ),
                None => (
                    translations::text(self.locale, "No declarations yet"),
                    translations::text(
                        self.locale,
                        "Open Declarations to write the first record for this project.",
                    ),
                ),
            };
            theme::empty_state(ui, title, detail);
            return;
        }
        if search.is_some_and(|search| search["complete"] != true || search["truncated"] == true) {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Some search results may be missing. Try a more specific query.",
                ),
            );
        }
        if let Some(error) = search.and_then(|search| search["error"].as_str()) {
            ui.label(error);
        }
        if search.is_none() {
            let business_rows = project_business_logic_rows(&rows);
            if !business_rows.is_empty() {
                egui::CollapsingHeader::new(translations::text(
                    self.locale,
                    "Project business logic overview",
                ))
                .default_open(true)
                .show(ui, |ui| {
                    ui.add(
                        egui::Label::new(translations::text(
                            self.locale,
                            "Generated from the loaded project declarations. This is an evidence-linked interpretation, not proof of runtime behavior.",
                        ))
                        .wrap(),
                    );
                    if self.knowledge_workflow.editor.incomplete {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            translations::text(
                                self.locale,
                                "The catalog is incomplete; this overview includes only loaded records.",
                            ),
                        );
                    }
                    for item in business_rows {
                        let record = &item["record"];
                        let kind = match record["kind"].as_str().unwrap_or_default() {
                            "process" => "Process",
                            "business_rule" => "Business rule",
                            "entity" => "Entity",
                            "feature" => "Feature",
                            "integration" => "Integration",
                            "requirement" => "Requirement",
                            "observation" => "Observation",
                            _ => "Record",
                        };
                        ui.separator();
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(translations::text(self.locale, kind));
                            let title = record["payload"]["title"].as_str().unwrap_or(
                                translations::text(self.locale, "Untitled declaration"),
                            );
                            ui.add(egui::Label::new(title).wrap());
                        });
                        ui.add(
                            egui::Label::new(
                                record["payload"]["statement"]
                                    .as_str()
                                    .unwrap_or_default(),
                            )
                            .wrap(),
                        );
                        if record["kind"] == "process" {
                            if let Some((entry, transitions)) =
                                project_process_flow_overview(record)
                            {
                                knowledge_flow::show(ui, self.locale, &record["payload"]["flow"],
                                    record["id"].as_str().unwrap_or_default());
                                ui.small(translations::text(self.locale, "Declared process flow"));
                                ui.horizontal_wrapped(|ui| {
                                    let entry_color = theme::accent(ui);
                                    theme::badge(
                                        ui,
                                        translations::text(self.locale, "Entry"),
                                        entry_color,
                                    );
                                    ui.label(entry);
                                });
                                for (from, condition, to) in transitions {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.label(format!("{from} → {to}"));
                                        if !condition.is_empty() {
                                            ui.small(
                                                translations::text(self.locale, "Condition: {value}")
                                                    .replace("{value}", &condition),
                                            );
                                        }
                                    });
                                }
                            }
                        }
                        knowledge_sources(self.locale, ui, record, item["freshness"].as_str());
                        knowledge_test_candidates(self.locale, ui, item);
                        self.knowledge_test_receipt(ui, item);
                        if self.knowledge_workflow.editor.mode != "read_only"
                            && self.knowledge_workflow.editor.can_select_record(item)
                        {
                            let response = ui.add_enabled(
                                can_select,
                                egui::Button::new(translations::text(
                                    self.locale,
                                    "Review this declaration",
                                )),
                            );
                            if response.clicked() {
                                self.knowledge_workflow.editor.remember_search_result(
                                    item,
                                    &self.knowledge_query,
                                    self.knowledge_limit,
                                );
                                self.knowledge_workflow.editor.select_record(item);
                                self.knowledge_workflow.section = Section::Records;
                            }
                        }
                    }
                });
            }
        }
        for (row_index, item) in rows.iter().take(128).enumerate() {
            let record = &item["record"];
            let record_id = record["id"].as_str().unwrap_or_default();
            let record_kind = record["kind"].as_str().unwrap_or_default();
            let revision = item["revision"].as_str().unwrap_or_default();
            let title = record["payload"]["title"]
                .as_str()
                .unwrap_or(translations::text(self.locale, "Untitled declaration"));
            let duplicate_title = title_counts.get(title).is_some_and(|count| *count > 1);
            let mut focused_return_row = false;
            let row = ui.push_id(
                ("knowledge_result", self.scope_id, record_id, record_kind, revision),
                |ui| {
                ui.separator();
                egui::Frame::new().show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 4.0;
                    ui.horizontal_wrapped(|ui| {
                        ui.add(egui::Label::new(theme::title(title, 17.0)).wrap());
                        if self.knowledge_workflow.editor.mode != "read_only"
                            && self.knowledge_workflow.editor.can_select_record(item)
                        {
                            let edit = ui
                                .add_enabled(
                                    can_select,
                                    egui::Button::new(egui::RichText::new(translations::text(
                                        self.locale,
                                        "Edit this declaration",
                                    )).color(theme::accent(ui))).frame(false),
                                )
                                .on_hover_text(
                                    translations::text(self.locale, "{id} · revision {revision}")
                                        .replace(
                                            "{id}",
                                            record["id"].as_str().unwrap_or(translations::text(
                                                self.locale,
                                                "Unknown record",
                                            )),
                                        )
                                        .replace(
                                            "{revision}",
                                            item["revision"]
                                                .as_str()
                                                .unwrap_or(translations::text(self.locale, "Unknown")),
                                        ),
                                );
                            if edit.clicked() {
                                self.knowledge_workflow.editor.remember_search_result(
                                    item,
                                    &self.knowledge_query,
                                    self.knowledge_limit,
                                );
                                self.knowledge_workflow.editor.select_record(item);
                                self.knowledge_workflow.section = Section::Records;
                            }
                            if return_focus_index == Some(row_index)
                                && self.knowledge_workflow.editor.take_search_return_focus(
                                record_id,
                                record_kind,
                                revision,
                                &self.knowledge_query,
                                self.knowledge_limit,
                            )
                            {
                                edit.request_focus();
                                focused_return_row = true;
                            }
                        }
                    });
                    let statement = record["payload"]["statement"].as_str().unwrap_or_default();
                    let expansion_id = ui.scope_id().with((
                        "statement",
                        self.scope_id,
                        record["id"].as_str().unwrap_or_default(),
                    ));
                    let mut expanded =
                        ui.data(|data| data.get_temp::<bool>(expansion_id).unwrap_or(false));
                    let long = statement.chars().count() > 260;
                    let display = if long && !expanded {
                        format!("{}…", statement.chars().take(260).collect::<String>())
                    } else {
                        statement.to_owned()
                    };
                    ui.add(egui::Label::new(display).wrap());
                    if long
                        && ui
                            .small_button(translations::text(
                                self.locale,
                                if expanded {
                                    "Show less"
                                } else {
                                    "Read full statement"
                                },
                            ))
                            .clicked()
                    {
                        expanded = !expanded;
                        ui.data_mut(|data| data.insert_temp(expansion_id, expanded));
                    }
                    ui.horizontal_wrapped(|ui| {
                        for (group, value) in [
                            (KnowledgeEnum::RecordKind, &record["kind"]),
                            (KnowledgeEnum::Layer, &record["payload"]["layer"]),
                        ] {
                            let raw = value.as_str().unwrap_or("unknown");
                            ui.small(knowledge_enum_label(self.locale, group, raw))
                                .on_hover_text(knowledge_enum_tooltip(self.locale, raw));
                        }
                        if duplicate_title && !record_id.is_empty() {
                            let identity = format!(
                                "{}: {record_id}",
                                translations::text(self.locale, "Record")
                            );
                            ui.add(egui::Label::new(egui::RichText::new(identity).small()).wrap());
                        }
                        if let Some(state) = item["freshness"].as_str() {
                            let text = knowledge_enum_label(self.locale, KnowledgeEnum::Freshness, state);
                            ui.label(egui::RichText::new(text).small().color(theme::state_color(ui, state)))
                                .on_hover_text(knowledge_enum_tooltip(self.locale, state));
                        }
                    });
                    if !record_kind.is_empty() && !record_id.is_empty() {
                        let context = ui.ctx().clone();
                        let ready = self.can_navigate();
                        ui.horizontal_wrapped(|ui| {
                            self.business_record_page_button(ui, &context, "Declared knowledge graph",
                                &format!("graph: {record_kind}/{record_id}"), ready);
                            self.business_record_page_button(ui, &context, "Local record history",
                                &format!("history: {record_kind}/{record_id}"), ready);
                        });
                    }
                    knowledge_sources(self.locale, ui, record, item["freshness"].as_str());
                    knowledge_test_candidates(self.locale, ui, item);
                    self.knowledge_test_receipt(ui, item);
                })
                .response
                },
            );
            if focused_return_row {
                ui.scroll_to_rect(row.inner.rect, Some(egui::Align::Center));
            }
            ui.add_space(2.0);
        }
        if rows.len() > 128 {
            ui.small(translations::text(self.locale, "Showing 128 of {count} returned declarations. Refine the search to find a specific record.").replace("{count}", &rows.len().to_string()));
        }
    }

    fn knowledge_rag_search_results(&self, ui: &mut egui::Ui) {
        ui.separator();
        if self
            .operations
            .iter()
            .any(|operation| operation.scope_id == self.scope_id && operation.label == "RAG search")
        {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(
                    self.locale,
                    "Searching indexed content…",
                ));
            });
            return;
        }
        let query_matches = ui.ctx().data(|data| {
            data.get_temp::<String>(knowledge_search_query_id(self.scope_id, true))
                .is_none_or(|submitted| submitted == self.knowledge_query)
        });
        if !query_matches {
            ui.small(translations::text(
                self.locale,
                "The query changed. Search again to refresh these results.",
            ));
            return;
        }
        if self.snapshot_view != "RAG search" {
            if self.knowledge_query.trim().is_empty() {
                ui.label(translations::text(self.locale, "Enter a phrase to find passages in indexed project files."));
            }
            return;
        }
        ui.heading(translations::text(self.locale, "Indexed content results"));
        let Some(response) = self.snapshot.as_ref() else {
            ui.label(translations::text(
                self.locale,
                "No indexed content result is available.",
            ));
            return;
        };
        let receipt = response["desktop_reranker_requested"].as_bool();
        let (selected, submitted) = ui.ctx().data(|data| {
            let selected = data.get_temp::<bool>(knowledge_rag_choice_id(self.scope_id, false)).unwrap_or(false);
            let submitted = data.get_temp::<bool>(knowledge_rag_choice_id(self.scope_id, true)).or(receipt).unwrap_or(false);
            (selected, submitted)
        });
        if selected != submitted || receipt.is_some_and(|value| value != submitted) {
            ui.small(translations::text(self.locale, "Ranking option changed. Search again to refresh these results."));
            return;
        }
        if submitted && receipt.is_none() {
            ui.small(translations::text(self.locale, "The selected ranking option could not be confirmed."));
            return;
        }
        if response["success"] != true {
            ui.colored_label(
                ui.visuals().error_fg_color,
                translations::text(self.locale, "Indexed content search failed."),
            );
            if let Some(error) = response["error"].as_str().filter(|value| !value.is_empty()) {
                ui.collapsing(translations::text(self.locale, "Technical details"), |ui| {
                    ui.add(egui::Label::new(error).wrap());
                });
            }
            return;
        }
        let mode = response["retrieval_mode"].as_str().unwrap_or_default();
        let lexical_fallback = mode == "lexical_fallback"
            || response["result_source"] == "lexical_fallback"
            || response["semantic_fallback_used"] == true;
        if lexical_fallback {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Keyword search was used because semantic retrieval was unavailable.",
                ),
            );
            let reason = match response["semantic_fallback"].as_str() {
                Some("embedding_backend") => {
                    Some("The embedding runtime could not provide a query vector.")
                }
                Some("embedding_qualification_unavailable") => {
                    Some("The query embedding could not be matched to a verified runtime identity.")
                }
                Some("document_embedding_qualification_unavailable") => {
                    Some("Stored vectors could not be qualified for this query.")
                }
                Some("document_embedding_identity_mismatch" | "embedding_space_mismatch") => {
                    Some("Stored vectors use a different embedding space.")
                }
                _ => None,
            };
            if let Some(reason) = reason {
                ui.small(format!(
                    "{}: {}",
                    translations::text(self.locale, "Why keyword fallback?"),
                    translations::text(self.locale, reason),
                ));
            }
        }
        let mode_label = if lexical_fallback { "Keyword fallback" } else { match (mode, response["hybrid"].as_bool()) {
            ("semantic", _) | ("", Some(false)) => "Semantic search",
            ("hybrid", _) | ("", Some(true)) => "Hybrid search",
            ("lexical", _) => "Keyword search",
            _ => "Not reported",
        }};
        ui.small(format!(
            "{} · {}",
            translations::text(self.locale, "Retrieval mode"),
            translations::text(self.locale, mode_label)
        ));
        let provider = response["provider"]
            .as_str()
            .or_else(|| response["retrieval_provider"].as_str())
            .filter(|value| !value.is_empty())
            .unwrap_or(translations::text(self.locale, "Not reported"));
        ui.small(format!(
            "{} · {provider}",
            translations::text(self.locale, "Provider")
        ));
        let stale_index = response["reindex_required"] == true
            || response["index_state"] == "stale"
            || response["stale_reason"].as_str().is_some();
        if stale_index {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "This index needs updating. Select this project under Projects, then use Indexing controls.",
                ),
            );
        }
        let (reranking, ranking_warning) = rag_reranking_summary(response);
        let ranking_label = translations::text(self.locale, reranking);
        if ranking_warning {
            ui.colored_label(ui.visuals().warn_fg_color, ranking_label);
        } else {
            ui.small(ranking_label);
        }
        let incomplete_sources = rag_response_has_fallback(response, "source_read_uncertain");
        if incomplete_sources {
            ui.colored_label(ui.visuals().warn_fg_color,
                translations::text(self.locale, "Some indexed sources could not be verified; results may be incomplete."));
        }
        let degraded = response["degraded"] == true;
        if degraded && !lexical_fallback && !stale_index && !ranking_warning && !incomplete_sources {
            ui.colored_label(ui.visuals().warn_fg_color,
                translations::text(self.locale, "Search was limited; results may be incomplete."));
        }
        let Some(results) = response["results"].as_array() else {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "The search response did not include a result list.",
                ),
            );
            return;
        };
        if results.is_empty() {
            ui.label(translations::text(
                self.locale,
                if degraded || incomplete_sources || stale_index { "No results in the available index." } else { "No indexed content matched this query." },
            ));
            return;
        }
        let shown_count = results.len().min(8);
        ui.strong(
            translations::text(self.locale, "Ranked results ({count})")
                .replace("{count}", &shown_count.to_string()),
        );
        if shown_count < results.len() {
            ui.small(
                translations::text(
                    self.locale,
                    "Showing first {shown} of {count} returned results.",
                )
                .replace("{shown}", &shown_count.to_string())
                .replace("{count}", &results.len().to_string()),
            );
        }
        ui.small(translations::text(
            self.locale,
            "Select a result to expand its indexed excerpt.",
        ));
        for (index, item) in results.iter().take(shown_count).enumerate() {
            let path = item["path"]
                .as_str()
                .unwrap_or(translations::text(self.locale, "Path not reported"));
            let path = knowledge_rag_result_path(self.locale, &self.repo, path);
            let chunk = item["chunk_no"]
                .as_u64()
                .map(|value| format!(" · {} {value}", translations::text(self.locale, "Chunk")))
                .unwrap_or_default();
            let score = rag_result_score(response, item, mode_label, reranking)
                .map(|(label, value)| format!(" · {} {value:.3}", translations::text(self.locale, label)))
                .unwrap_or_default();
            let title = format!("{}. {}{chunk}{score}", index + 1, path);
            ui.collapsing(title, |ui| {
                let text = item["text"].as_str().unwrap_or_default();
                let excerpt = text.chars().take(700).collect::<String>();
                ui.add(egui::Label::new(excerpt).wrap());
                if text.chars().count() > 700 {
                    ui.small(translations::text(
                        self.locale,
                        "Excerpt shortened for display.",
                    ));
                }
            });
        }
    }

    fn handoff_button(
        &self,
        ui: &mut egui::Ui,
        label: &'static str,
        operation: &str,
        ready: bool,
        busy: bool,
    ) -> bool {
        let registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == operation)
            && KNOWLEDGE_OPERATIONS.contains(&operation);
        let reason = if busy {
            Some(translations::text(
                self.locale,
                "Wait for the current handoff operation to finish.",
            ))
        } else {
            knowledge_action_disabled_reason(!self.repo.trim().is_empty(), ready, registered, true)
                .map(|text| translations::text(self.locale, text))
        };
        let primary = match operation {
            "Knowledge batch preview" => {
                label == "Review changes" && self.knowledge_workflow.editor.preview.is_none()
            }
            "Knowledge batch apply" => label == "Save reviewed record",
            "Handoff export preview" => self.knowledge_workflow.export_preview.is_none(),
            "Handoff resume preview" => self.knowledge_workflow.resume_preview.is_none(),
            "Handoff export apply" | "Handoff resume apply" => true,
            _ => false,
        };
        let response = if primary {
            knowledge_primary(ui, translations::text(self.locale, label), reason.is_none())
        } else {
            ui.add_enabled(
                reason.is_none(),
                egui::Button::new(translations::text(self.locale, label)),
            )
        };
        if let Some(reason) = reason {
            response.on_disabled_hover_text(reason).clicked()
        } else {
            response.clicked()
        }
    }

    fn knowledge_handoffs(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let busy = self.pending.is_some()
            || self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id
                    && (operation.label.starts_with("Handoff")
                        || operation.label == "List task handoffs")
            });
        let ready = !self.repo.trim().is_empty() && !busy;
        let flow_key = knowledge_handoff_flow_id(self.scope_id);
        let mut flow = ui.data(|data| data.get_temp::<usize>(flow_key).unwrap_or(0).min(1));
        ui.horizontal_wrapped(|ui| {
            if theme::tab(ui, translations::text(self.locale, "Hand off"), flow == 0).clicked() {
                flow = 0;
            }
            if theme::tab(ui, translations::text(self.locale, "Take over"), flow == 1).clicked() {
                flow = 1;
            }
        });
        ui.data_mut(|data| data.insert_temp(flow_key, flow));
        if busy {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(
                    self.locale,
                    "Checking the current repository…",
                ));
            });
        }
        if let Some(notice) = &self.knowledge_workflow.notice {
            ui.colored_label(ui.visuals().warn_fg_color, notice);
        }
        ui.add_space(10.0);
        if flow == 0 {
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Hand off a task", "Find a task, review its export, publish after preview.");
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Find a task"));
                ui.add_enabled(ready, egui::TextEdit::singleline(&mut self.knowledge_workflow.task_query)
                    .hint_text(translations::text(self.locale, "Search by goal or task")).desired_width(300.0)).labelled_by(label.id);
                if ui.add_enabled(ready, egui::Button::new(if self.knowledge_workflow.tasks_loaded {
                    "Search tasks"
                } else { "Load tasks" })).clicked() {
                    self.knowledge_workflow.task_back.clear();
                    let fields = self.knowledge_workflow.task_page(&self.repo, 0);
                    self.submit(ctx, TASKS_LABEL.into(), request("task_page", fields));
                }
            });
            if self.knowledge_workflow.tasks_loaded {
                if self.knowledge_workflow.tasks.is_empty() {
                    ui.label(translations::text(self.locale, "No tasks matched this search in the selected repository."));
                } else {
                    let choices = self.knowledge_workflow.tasks.clone();
                    let labels = choice_labels(&choices, "");
                    let selected_index = choices.iter()
                        .position(|task| Some(&task.id) == self.knowledge_workflow.task_selection.as_ref());
                    let selected = selected_index.map(|index| labels[index].clone())
                        .unwrap_or_else(|| "Choose a task…".into());
                    ui.add_enabled_ui(ready, |ui| {
                        let response = egui::ComboBox::new("knowledge_export_task", translations::text(self.locale, "Source task"))
                            .selected_text(selected).width(ui.available_width().min(640.0)).show_ui(ui, |ui| {
                                for (task, label) in choices.iter().zip(&labels) {
                                    let selected = self.knowledge_workflow.task_selection.as_ref() == Some(&task.id);
                                    if ui.selectable_label(selected, label)
                                        .on_hover_text(translations::text(self.locale, "Select this task to review its handoff export.")).clicked() {
                                        self.knowledge_workflow.select_task(&task.id);
                                    }
                                }
                            });
                        if selected_index.is_some() {
                            response.response.on_hover_text(translations::text(self.locale, "Selected source task for handoff export."));
                        }
                    });
                }
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "{count} tasks loaded · page {page}").replace("{count}", &self.knowledge_workflow.tasks.len().to_string()).replace("{page}", &(self.knowledge_workflow.task_offset / 100 + 1).to_string()));
                    if ui.add_enabled(ready && !self.knowledge_workflow.task_back.is_empty(), egui::Button::new(translations::text(self.locale, "Previous"))).clicked() {
                        if let Some(offset) = self.knowledge_workflow.task_back.pop() {
                            let fields = self.knowledge_workflow.task_page(&self.repo, offset);
                            self.submit(ctx, TASKS_LABEL.into(), request("task_page", fields));
                        }
                    }
                    if ui.add_enabled(ready && self.knowledge_workflow.task_next.is_some()
                        && self.knowledge_workflow.task_back.len() < 500, egui::Button::new(translations::text(self.locale, "Next"))).clicked() {
                        if let Some(offset) = self.knowledge_workflow.task_next {
                            self.knowledge_workflow.task_back.push(self.knowledge_workflow.task_offset);
                            let fields = self.knowledge_workflow.task_page(&self.repo, offset);
                            self.submit(ctx, TASKS_LABEL.into(), request("task_page", fields));
                        }
                    }
                });
                if self.knowledge_workflow.tasks_incomplete {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The bounded search is incomplete. Narrow the search to find a specific task."));
                }
            }
            if let Some(task) = self.knowledge_workflow.tasks.iter()
                .find(|task| Some(&task.id) == self.knowledge_workflow.task_selection.as_ref()) {
                ui.strong(&task.title);
                let color = theme::state_color(ui, &task.status);
                theme::badge(ui, &translations::text(self.locale, "Current state: {status}").replace("{status}", &task.status), color);
                knowledge_text(self.locale, ui, "Next action", &task.detail["checkpoint"]["next_action"]);
            }
            let mut historical = self.knowledge_workflow.historical;
            if ui.add_enabled(ready, egui::Checkbox::new(&mut historical, translations::text(self.locale, "Include historical verification summaries"))).changed() {
                self.knowledge_workflow.set_historical(historical);
            }
            ui.small(translations::text(self.locale, "Shares bounded summaries; historical verification does not become current proof."));
            if self.handoff_button(ui, "Preview handoff", "Handoff export preview",
                self.knowledge_workflow.task_selection.is_some(), busy) {
                if let Some(fields) = self.knowledge_workflow.begin_export_preview() {
                    self.run_operator_operation(ctx, "Handoff export preview", fields);
                }
            }
            if let Some(preview) = self.knowledge_workflow.export_preview.clone() {
                ui.separator();
                ui.strong(translations::text(self.locale, "2. Review what will be shared"));
                handoff_contract(self.locale, ui, &preview.record["payload"]["contract"]);
                let checkpoint = &preview.record["payload"]["checkpoint"];
                knowledge_text(self.locale, ui, "Checkpoint phase", &checkpoint["phase"]);
                knowledge_text(self.locale, ui, "Suggested next action", &checkpoint["next_action"]);
                knowledge_list(self.locale, ui, "Known blockers", &checkpoint["blockers"]);
                knowledge_list(self.locale, ui, "Affected paths", &checkpoint["affected_paths"]);
                let dependencies = preview.record["payload"]["source_dependencies"].as_array().map_or(0, Vec::len);
                ui.small(translations::text(self.locale, "{dependencies} source dependencies will be checked when this handoff is resumed.").replace("{dependencies}", &dependencies.to_string()));
                if preview.revision.is_empty() { ui.label(translations::text(self.locale, "This creates a new shared handoff.")); }
                else { ui.label(translations::text(self.locale, "This updates the existing shared handoff at its reviewed revision.")); }
                handoff_preview_details(self.locale, ui, KnowledgeResultScope::Export, "Bound review receipt", &[
                    ("Source task", &preview.task_id), ("Handoff", &preview.handoff_id),
                    ("Expected revision", &preview.revision), ("Preview digest", &preview.digest),
                    ("Publication operation", &preview.operation_id),
                ]);
                let fields = self.knowledge_workflow.export_fields();
                if self.handoff_button(ui, "Publish reviewed handoff", "Handoff export apply", fields.is_some(), busy) {
                    if let Some(fields) = fields { self.run_operator_operation(ctx, "Handoff export apply", fields); }
                }
            } else {
                ui.small(translations::text(self.locale, "The preview captures the exact task, source state, and revision for publication."));
            }
            if let Some(outcome) = &self.knowledge_workflow.export_outcome { handoff_outcome(self.locale, ui, KnowledgeResultScope::Export, outcome); }
        });
        } else {
        if let Some(preflight) = &self.knowledge_workflow.preflight {
            ui.add_space(10.0);
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let rows = preflight["tasks"]
                    .as_array()
                    .or_else(|| preflight["records"].as_array());
                if let Some(rows) = rows {
                    let label = translations::text(self.locale, "Readiness report · {count} tasks")
                        .replace("{count}", &rows.len().to_string());
                    let expanded_id = knowledge_handoff_readiness_expanded_id(self.scope_id);
                    let mut expanded = ui.data(|data| data.get_temp::<bool>(expanded_id).unwrap_or(false));
                    if ui.add(egui::Button::new(label).selected(expanded)).clicked() {
                        expanded = !expanded;
                        ui.data_mut(|data| data.insert_temp(expanded_id, expanded));
                    }
                    if expanded {
                        ui.small(translations::text(self.locale, "Every returned task is shown. Readiness is advisory and does not create a task."));
                        let rows_text = rows
                            .iter()
                            .map(|row| {
                                let mut fields = vec![
                                    row["state"]
                                        .as_str()
                                        .unwrap_or(translations::text(self.locale, "Unknown"))
                                        .to_owned(),
                                    row["goal"]
                                        .as_str()
                                        .unwrap_or(translations::text(self.locale, "Task"))
                                        .to_owned(),
                                ];
                                if let Some(id) = row["task_id"].as_str().or_else(|| row["id"].as_str()) {
                                    fields.push(id.to_owned());
                                }
                                if let Some(reason) = row["reason"].as_str() {
                                    fields.push(reason.to_owned());
                                }
                                fields.join(" · ")
                            })
                            .collect::<Vec<_>>()
                            .join("\n");
                        ui.add(egui::Label::new(rows_text).wrap());
                    }
                } else {
                    ui.small(translations::text(self.locale, "No task readiness rows were returned."));
                }
                ui.collapsing(translations::text(self.locale, "Technical details"), |ui| {
                    ui.monospace(serde_json::to_string_pretty(preflight).unwrap_or_default());
                });
            });
        }
        ui.add_space(14.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Take over a handoff", "Load a handoff, check its sources, create a local task after preview.");
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                if self.handoff_button(ui, if self.knowledge_workflow.handoffs_loaded { "Refresh handoffs" } else { "Load shared handoffs" },
                    "List task handoffs", true, busy) {
                    self.run_operator_operation(ctx, "List task handoffs", json!({"limit":"64"}));
                }
                if self.handoff_button(ui, "Check task handoff readiness", "Handoff preflight", true, busy) {
                    self.run_operator_operation(ctx, "Handoff preflight", json!({"limit":"64"}));
                }
            });
            if self.knowledge_workflow.handoffs_loaded {
                if self.knowledge_workflow.handoffs.is_empty() {
                    ui.label(translations::text(self.locale, "No shared handoffs were found. Publish a task above or update this checkout from the shared repository."));
                } else {
                    let choices = self.knowledge_workflow.handoffs.clone();
                    let labels = choice_labels(&choices, "previously ");
                    let selected_index = choices.iter()
                        .position(|row| Some(&row.id) == self.knowledge_workflow.handoff_selection.as_ref());
                    let selected = selected_index.map(|index| labels[index].clone())
                        .unwrap_or_else(|| "Choose a shared handoff…".into());
                    ui.add_enabled_ui(ready, |ui| {
                        let response = egui::ComboBox::new("knowledge_resume_handoff", translations::text(self.locale, "Shared handoff"))
                            .selected_text(selected).width(ui.available_width().min(640.0)).show_ui(ui, |ui| {
                                for (handoff, label) in choices.iter().zip(&labels) {
                                    let selected = self.knowledge_workflow.handoff_selection.as_ref() == Some(&handoff.id);
                                    if ui.selectable_label(selected, label)
                                        .on_hover_text(translations::text(self.locale, "Review current source checks before creating a local task.")).clicked() {
                                        self.knowledge_workflow.select_handoff(&handoff.id);
                                    }
                                }
                            });
                        if selected_index.is_some() {
                            response.response.on_hover_text(translations::text(self.locale, "Selected shared handoff for source revalidation."));
                        }
                    });
                }
                if self.knowledge_workflow.handoffs_incomplete {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The handoff inventory is incomplete. Only validated records in the loaded batch are shown."));
                }
            }
            if self.handoff_button(ui, "Preview local task", "Handoff resume preview", self.knowledge_workflow.handoff_selection.is_some(), busy) {
                if let Some(fields) = self.knowledge_workflow.begin_resume_preview() {
                    self.run_operator_operation(ctx, "Handoff resume preview", fields);
                }
            }
            if let Some(preview) = self.knowledge_workflow.resume_preview.clone() {
                ui.separator();
                ui.strong(translations::text(self.locale, "2. Review the new task and current source checks"));
                handoff_contract(self.locale, ui, &preview.detail["contract"]);
                if preview.allowed {
                    ui.label(translations::text(self.locale, "Source checks passed for this preview. The new task starts with its own verification requirements."));
                } else {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "This preview does not authorize task creation. Review the source checks, resolve any missing or changed dependencies, then preview again."));
                }
                if let Some(rows) = preview.detail["dependencies"]["paths"].as_array() {
                    let label = translations::text(self.locale, "Source checks · {count} paths")
                        .replace("{count}", &rows.len().to_string());
                    egui::CollapsingHeader::new(label)
                        .id_salt(("knowledge_handoff_source_checks", self.scope_id))
                        .show(ui, |ui| {
                            for row in rows {
                                ui.horizontal_wrapped(|ui| {
                                    let status = row["status"].as_str().unwrap_or(translations::text(self.locale, "Unknown"));
                                    let color = theme::state_color(ui, status);
                                    theme::badge(ui, status, color);
                                    ui.monospace(row["path"].as_str().unwrap_or(translations::text(self.locale, "Source path unavailable")));
                                });
                            }
                        });
                }
                handoff_preview_details(self.locale, ui, KnowledgeResultScope::Resume, "Bound review receipt", &[
                    ("Shared handoff", &preview.handoff_id), ("Handoff revision", &preview.revision),
                    ("Preview digest", &preview.digest), ("New local task", &preview.task_id),
                ]);
                let fields = self.knowledge_workflow.resume_fields();
                if self.handoff_button(ui, "Create reviewed local task", "Handoff resume apply", fields.is_some(), busy) {
                    if let Some(fields) = fields { self.run_operator_operation(ctx, "Handoff resume apply", fields); }
                }
            }
            if let Some(outcome) = &self.knowledge_workflow.resume_outcome { handoff_outcome(self.locale, ui, KnowledgeResultScope::Resume, outcome); }
            if let Some(task_id) = self.knowledge_workflow.resumed_task_id().map(str::to_owned) {
                if self.knowledge_workflow.resume_outcome.is_some()
                    && ui.add_enabled(ready, egui::Button::new(translations::text(self.locale, "Check created task"))).clicked() {
                    self.submit(ctx, RESUMED_TASK_LABEL.into(), request("task", json!({"root":self.repo,
                        "id":task_id,"action":"get","reason":"","status":"","confirmed":true})));
                }
            }
        });
        }
    }

    fn business_record_page_button(
        &mut self, ui: &mut egui::Ui, ctx: &egui::Context, label: &'static str, query: &str, ready: bool,
    ) -> bool {
        let clicked = self.knowledge_button(ui, ctx, label, "Knowledge query",
            json!({"query":query,"limit":self.knowledge_limit.to_string()}), ready);
        if clicked {
            self.knowledge_query = query.to_owned();
            self.knowledge_workflow.editor.clear_search_return();
            ctx.data_mut(|data| {
                data.insert_temp(knowledge_search_query_id(self.scope_id, false), self.knowledge_query.clone());
            });
        }
        clicked
    }

    fn business_logic_source_page_button(
        &mut self, ui: &mut egui::Ui, ctx: &egui::Context, label: &'static str, page: u64,
        revision: Option<&str>, ready: bool,
    ) -> bool {
        let query = revision.map_or_else(
            || format!("business logic source page {page}"),
            |revision| format!("business logic source page {page} {revision}"),
        );
        let clicked = self.knowledge_button(ui, ctx, label, "Knowledge query",
            json!({"query":query,"limit":self.knowledge_limit.to_string()}), ready);
        if clicked {
            self.knowledge_query = query;
            self.knowledge_workflow.editor.clear_search_return();
            ctx.data_mut(|data| {
                data.insert_temp(knowledge_search_query_id(self.scope_id, false), self.knowledge_query.clone());
            });
        }
        clicked
    }

    fn business_logic_draft_page_button(
        &mut self, ui: &mut egui::Ui, ctx: &egui::Context, label: &'static str, query: &str, ready: bool,
    ) -> bool {
        if graph_restart_query(query).is_some() {
            return self.business_logic_graph_page_button(ui, ctx, label, query, self.knowledge_limit, ready);
        }
        let clicked = self.knowledge_button(ui, ctx, label, "Knowledge query",
            json!({"query":query,"limit":self.knowledge_limit.to_string()}), ready);
        if clicked {
            self.knowledge_query = query.to_owned();
            self.knowledge_workflow.editor.clear_search_return();
            ctx.data_mut(|data| {
                data.insert_temp(knowledge_search_query_id(self.scope_id, false), self.knowledge_query.clone());
            });
        }
        clicked
    }

    // Unlike an ordinary click, a graph navigation receipt is recorded only
    // when submit allocates an actual request ID. A declined submit does not
    // replace the visible query or its original page limit.
    fn business_logic_graph_page_button(
        &mut self, ui: &mut egui::Ui, ctx: &egui::Context, label: &'static str, query: &str, limit: i64, ready: bool,
    ) -> bool {
        let request_id = self.next_request_id;
        let clicked = self.knowledge_button(ui, ctx, label, "Knowledge query",
            json!({"query":query,"limit":limit.to_string()}), ready);
        if !clicked || self.next_request_id == request_id {
            return false;
        }
        self.knowledge_query = query.to_owned();
        self.knowledge_limit = limit;
        self.knowledge_workflow.editor.clear_search_return();
        ctx.data_mut(|data| {
            data.insert_temp(knowledge_search_query_id(self.scope_id, false), self.knowledge_query.clone());
        });
        true
    }

    fn knowledge_button(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        label: &'static str,
        operation: &str,
        fields: Value,
        inputs_ready: bool,
    ) -> bool {
        let root_ready = !self.repo.trim().is_empty();
        let registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == operation)
            && KNOWLEDGE_OPERATIONS.contains(&operation);
        let operation_id = fields["operation-id"].as_str().unwrap_or_default();
        let known_ids = [
            self.knowledge_init_operation_id.as_str(),
            self.knowledge_save_operation_id.as_str(),
            self.knowledge_review_operation_id.as_str(),
            self.knowledge_batch_operation_id.as_str(),
        ];
        let unique_operation_id = knowledge_operation_id_is_unique(operation_id, &known_ids);
        let disabled_reason = knowledge_action_disabled_reason(
            root_ready,
            inputs_ready,
            registered,
            unique_operation_id,
        )
        .map(|reason| if root_ready && self.operator_catalog.is_empty() {
            "Knowledge actions have not been loaded."
        } else {
            reason
        })
        .map(|text| translations::text(self.locale, text));
        let response = if operation == "Knowledge query" && ui.layout().main_wrap()
            && ui.layout().main_dir().is_horizontal()
        {
            // Wrap the whole action onto the next row. Wrapping its text in
            // the few pixels left after a long label can bury the results.
            ui.add_enabled(
                disabled_reason.is_none(),
                egui::Button::new(translations::text(self.locale, label))
                    .wrap_mode(egui::TextWrapMode::Extend)
                    .min_size(egui::vec2(0.0, 32.0)),
            )
        } else if operation == "Knowledge query" {
            knowledge_primary(
                ui,
                translations::text(self.locale, label),
                disabled_reason.is_none(),
            )
        } else {
            let button = egui::Button::new(translations::text(self.locale, label));
            let button = if operation == "Knowledge catalog" {
                button.wrap_mode(egui::TextWrapMode::Extend)
            } else {
                button
            };
            ui.add_enabled(
                disabled_reason.is_none(),
                button,
            )
        };
        let clicked = response.clicked();
        if clicked {
            if matches!(
                operation,
                "Knowledge batch preview" | "Handoff export preview" | "Handoff resume preview"
            ) {
                self.knowledge_preview_digest.clear();
            }
            self.run_operator_operation(ctx, operation, fields);
        }
        if let Some(reason) = disabled_reason {
            response.on_disabled_hover_text(translations::text(self.locale, reason));
        }
        clicked
    }

    fn business_overview_button(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, ready: bool) -> bool {
        let clicked = ui.add_enabled_ui(ready, |ui| {
            self.knowledge_button(
                ui, ctx, "Project business logic", "Knowledge query",
                json!({"query":"business logic","limit":self.knowledge_limit.to_string()}),
                true,
            )
        }).inner;
        if clicked {
            self.knowledge_query = "business logic".into();
            self.knowledge_workflow.editor.clear_search_return();
            ctx.data_mut(|data| {
                data.insert_temp(knowledge_search_query_id(self.scope_id, false), self.knowledge_query.clone());
            });
        }
        clicked
    }

    fn business_export_button(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, ready: bool) -> bool {
        let available = ready && self.operator_catalog.iter()
            .any(|operation| operation["name"] == "Export project business logic");
        let clicked = ui.add_enabled(available, egui::Button::new(
            translations::text(self.locale, "Export project business logic"),
        )).clicked();
        if clicked {
            if let Some(path) = rfd::FileDialog::new()
                .add_filter(translations::text(self.locale, "Business logic Markdown"), &["md"])
                .set_file_name("business-logic.md")
                .save_file()
            {
                self.run_operator_operation(ctx, "Export project business logic", json!({
                    "output": path.to_string_lossy(),
                }));
            }
        }
        clicked
    }

    fn knowledge_search_actions(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        ready: bool,
        browse_reason: Option<&'static str>,
    ) -> bool {
        let clicked = ui
            .add_enabled_ui(ready, |ui| {
                self.knowledge_button(
                    ui,
                    ctx,
                    "Browse all",
                    "Knowledge catalog",
                    json!({}),
                    true,
                )
            })
            .inner;
        ui.menu_button(translations::text(self.locale, "Search options"), |ui| {
            if compact_knowledge_search(ctx) && self.business_overview_button(ui, ctx, ready) {
                ui.close();
            }
            if compact_knowledge_search(ctx) && self.business_export_button(ui, ctx, ready) {
                ui.close();
            }
            ui.small(translations::text(
                self.locale,
                "Declarations capture behavior and requirements; indexed files find code and documentation passages.",
            ));
            ui.separator();
            ui.horizontal(|ui| {
                let label = ui.label(translations::text(self.locale, "Result limit"));
                ui.add(egui::DragValue::new(&mut self.knowledge_limit).range(1..=KNOWLEDGE_QUERY_MAX_RESULTS))
                    .labelled_by(label.id);
            });
            ui.separator();
            ui.strong(translations::text(self.locale, "Index tools"));
            if self.knowledge_button(ui, ctx, "Refresh project business logic", "Refresh project business logic", json!({}), ready) {
                ui.close();
            }
            for (label, operation) in [
                ("Validate index", "Knowledge validate"),
                ("Audit index", "Knowledge audit"),
                ("Sync status", "Knowledge sync status"),
            ] {
                if self.knowledge_button(ui, ctx, label, operation, json!({}), true) {
                    ui.close();
                }
            }
        });
        let inline_reason = ctx.input(|input| {
            let size = input.content_rect().size();
            size.x >= 520.0 && size.y < 560.0
        });
        if inline_reason {
            if let Some(reason) = browse_reason {
                ui.small(translations::text(self.locale, reason));
            }
        }
        clicked
    }

    fn knowledge_search(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let margin = if compact_knowledge_search(ctx) { 0 } else { 8 };
        theme::card(ui).inner_margin(margin).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            self.knowledge_search_content(ui, ctx);
        });
    }

    fn knowledge_search_content(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let source_id = knowledge_search_source_id(self.scope_id);
        let mut indexed = ctx.data(|data| data.get_temp::<bool>(source_id).unwrap_or(false));
        let ready = (indexed || self.knowledge_browse_pending().is_none()) && self.can_navigate();
        let root_ready = !self.repo.trim().is_empty();
        let catalog_registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == "Knowledge catalog");
        let browse_reason =
            knowledge_action_disabled_reason(root_ready, true, catalog_registered, true);
        let mut source_changed = false;
        let mut browse_clicked = false;
        let button_font = egui::TextStyle::Button.resolve(ui.style());
        let text_color = ui.visuals().text_color();
        let control_labels = [
            "Search in",
            "Declarations",
            "Indexed files",
            "Browse all",
            "Search options",
        ]
        .map(|label| translations::text(self.locale, label).to_owned());
        let control_widths = ui.fonts_mut(|fonts| {
            control_labels.map(|label| {
                fonts
                    .layout_no_wrap(label, button_font.clone(), text_color)
                    .size()
                    .x
            })
        });
        let button_padding = ui.spacing().button_padding.x * 2.0;
        let item_spacing = 8.0;
        let source_width = control_widths[0]
            + control_widths[1]
            + control_widths[2]
            + button_padding * 2.0
            + item_spacing * 2.0;
        let actions_width = control_widths[3]
            + control_widths[4]
            + button_padding * 2.0
            + item_spacing;
        let inline_width = source_width + actions_width + item_spacing + 16.0;
        let inline_controls = ui.available_width() >= inline_width;
        if inline_controls {
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing = egui::vec2(8.0, 4.0);
                knowledge_search_source_controls(
                    self.locale,
                    ui,
                    &mut indexed,
                    &mut source_changed,
                );
                if !indexed {
                    ui.add_space(4.0);
                    browse_clicked = self.knowledge_search_actions(ui, ctx, ready, browse_reason);
                }
            });
        } else {
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing = egui::vec2(8.0, 4.0);
                knowledge_search_source_controls(
                    self.locale,
                    ui,
                    &mut indexed,
                    &mut source_changed,
                );
            });
            if !indexed {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing = egui::vec2(8.0, 4.0);
                    browse_clicked = self.knowledge_search_actions(ui, ctx, ready, browse_reason);
                });
            }
        }
        ctx.data_mut(|data| data.insert_temp(source_id, indexed));
        if !indexed && self.operator_catalog.is_empty() && root_ready {
            ui.horizontal_wrapped(|ui| self.knowledge_catalog_loading(ui, ctx));
        } else if !indexed && !ctx.input(|input| {
            let size = input.content_rect().size();
            size.x >= 520.0 && size.y < 560.0
        }) {
            if let Some(reason) = browse_reason {
                ui.small(translations::text(self.locale, reason));
            }
        }
        let mut enter = false;
        let mut clicked = false;
        let rag_pending = self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id && operation.label == "RAG search"
        });
        let rerank_choice = knowledge_rag_choice_id(self.scope_id, false);
        let mut improve_ranking = ctx.data(|data| data.get_temp::<bool>(rerank_choice).unwrap_or(false));
        if indexed {
            ui.add_enabled(ready && !rag_pending, egui::Checkbox::new(&mut improve_ranking,
                translations::text(self.locale, "Improve ranking")))
                .on_hover_text(translations::text(self.locale, "Uses the local reranker. The first search may take longer."));
            ctx.data_mut(|data| data.insert_temp(rerank_choice, improve_ranking));
        }
        let mut rag_clicked = false;
        let search_registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == "Knowledge query");
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing = egui::vec2(6.0, 4.0);
            let label = ui.strong(translations::text(self.locale, "Search"));
            let stacked = ui.available_width() < 340.0;
            let field_width = if stacked {
                (ui.available_width() - 16.0).max(64.0)
            } else {
                (ui.available_width() - 238.0).max(110.0)
            };
            let query = ui
                .add(
                    egui::TextEdit::singleline(&mut self.knowledge_query)
                        .id(egui::Id::unique(("knowledge_query_input", self.scope_id, indexed)))
                        .hint_text(translations::text(
                            self.locale,
                            if indexed { "Search project files…" } else { "A behavior, requirement or source…" },
                        ))
                        .desired_width(field_width)
                        .min_size(egui::vec2(0.0, 30.0)),
                )
                .labelled_by(label.id);
            if self
                .knowledge_workflow
                .editor
                .pending_search_return_target(&self.knowledge_query, self.knowledge_limit)
                .is_some()
            {
                let target_is_selectable = if let Some(result) =
                    self.knowledge_workflow.search_result.as_ref()
                {
                    result["records"].as_array().is_some_and(|rows| {
                        self.knowledge_workflow
                            .editor
                            .pending_search_return_index(
                                rows,
                                &self.knowledge_query,
                                self.knowledge_limit,
                            )
                            .is_some()
                    })
                } else {
                    self.knowledge_workflow
                        .editor
                        .pending_search_return_index(
                            &self.knowledge_workflow.editor.records,
                            &self.knowledge_query,
                            self.knowledge_limit,
                        )
                        .is_some()
                };
                let return_link_available = !indexed
                    && ready
                    && !self.knowledge_editor_busy()
                    && !self.knowledge_workflow.editor.recovery_ready()
                    && self
                        .knowledge_workflow
                        .editor
                        .pending_selection_title()
                        .is_none()
                    && self.knowledge_workflow.editor.mode != "read_only"
                    && target_is_selectable;
                let user_is_typing = ui.ctx().input(|input| {
                    input.events.iter().any(|event| match event {
                        egui::Event::Text(_) | egui::Event::Paste(_) => true,
                        egui::Event::Key {
                            key: egui::Key::Backspace | egui::Key::Delete,
                            pressed: true,
                            ..
                        } => true,
                        _ => false,
                    })
                });
                if !source_changed {
                    if user_is_typing {
                        self.knowledge_workflow.editor.clear_search_return_focus();
                    } else if !indexed && !return_link_available && ready {
                        query.request_focus();
                        self.knowledge_workflow.editor.clear_search_return_focus();
                    }
                }
            }
            if stacked {
                ui.end_row();
            }
            enter = query.enabled()
                && query.lost_focus()
                && ui.input(|input| input.key_pressed(egui::Key::Enter));
            let query_valid = !self.knowledge_query.trim().is_empty()
                && self.knowledge_query.chars().count() <= 2000;
            if indexed {
                let enabled = ready && root_ready && query_valid && !rag_pending;
                rag_clicked = knowledge_primary(ui, translations::text(self.locale, "Run search"), enabled)
                    .on_disabled_hover_text(translations::text(self.locale, "Select a project and enter a search query first."))
                    .clicked() || (enter && enabled);
                return;
            }
            clicked = ui
                .add_enabled_ui(ready, |ui| {
                    self.knowledge_button(
                        ui, ctx, "Run search", "Knowledge query",
                        json!({"query":self.knowledge_query,"limit":self.knowledge_limit.to_string()}),
                        query_valid,
                    )
                })
                .inner;
            let search_reason = (query_valid || !root_ready)
                .then(|| {
                    knowledge_action_disabled_reason(
                        root_ready,
                        query_valid,
                        search_registered,
                        true,
                    )
                })
                .flatten();
            if let Some(reason) = search_reason.filter(|reason| Some(*reason) != browse_reason) {
                ui.small(translations::text(self.locale, reason));
            }
        });
        let query_valid =
            !self.knowledge_query.trim().is_empty() && self.knowledge_query.chars().count() <= 2000;
        if rag_clicked {
            ctx.data_mut(|data| {
                data.insert_temp(
                    knowledge_search_query_id(self.scope_id, true),
                    self.knowledge_query.clone(),
                );
                data.insert_temp(knowledge_rag_choice_id(self.scope_id, true), improve_ranking);
            });
            self.submit(
                ctx,
                "RAG search".into(),
                knowledge_rag_search_request(&self.repo, &self.knowledge_query, improve_ranking),
            );
        }
        let search_reason = (query_valid || !root_ready)
            .then(|| {
                knowledge_action_disabled_reason(root_ready, query_valid, search_registered, true)
            })
            .flatten();
        if !indexed && !compact_knowledge_search(ctx) {
            self.business_overview_button(ui, ctx, ready);
        }
        if !compact_knowledge_search(ctx) {
            self.business_export_button(ui, ctx, ready);
        }
        let can_search = query_valid && search_reason.is_none();
        if clicked || (enter && !clicked && can_search && ready) {
            self.knowledge_workflow
                .editor
                .keep_search_return_for(&self.knowledge_query, self.knowledge_limit);
            ctx.data_mut(|data| {
                data.insert_temp(
                    knowledge_search_query_id(self.scope_id, false),
                    self.knowledge_query.clone(),
                )
            });
        }
        if !indexed && enter && !clicked && can_search && ready {
            self.run_operator_operation(
                ctx,
                "Knowledge query",
                json!({"query":self.knowledge_query,"limit":self.knowledge_limit.to_string()}),
            );
        }
        if browse_clicked {
            self.knowledge_workflow.editor.clear_search_return();
        }
        if self.knowledge_query.chars().count() > 2000 {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Shorten the query to 2,000 characters or fewer.",
                ),
            );
        }
        if indexed {
            return;
        }
    }

    fn knowledge_changes(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mode_key = knowledge_change_mode_id(self.scope_id);
        let mut mode = ui.data(|data| data.get_temp::<usize>(mode_key).unwrap_or(0).min(1));
        ui.horizontal_wrapped(|ui| {
            if theme::tab(ui, translations::text(self.locale, "Compare revisions"), mode == 0).clicked() {
                mode = 0;
            }
            if theme::tab(ui, translations::text(self.locale, "Inspect file impact"), mode == 1).clicked() {
                mode = 1;
            }
        });
        ui.data_mut(|data| data.insert_temp(mode_key, mode));
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.add_space(8.0);
            if mode == 0 {
                knowledge_heading(self.locale, ui, "Compare repository revisions", "Review changes between two revisions.");
                ui.horizontal_wrapped(|ui| {
                    let label = ui.label(translations::text(self.locale, "Base revision"));
                    ui.text_edit_singleline(&mut self.knowledge_base)
                        .labelled_by(label.id);
                    let label = ui.label(translations::text(self.locale, "Head revision"));
                    ui.text_edit_singleline(&mut self.knowledge_head)
                        .labelled_by(label.id);
                });
                self.knowledge_button(
                    ui,
                    ctx,
                    "Compare knowledge revisions",
                    "Knowledge diff",
                    json!({"base":self.knowledge_base,"head":self.knowledge_head}),
                    !self.knowledge_base.trim().is_empty(),
                );
            } else {
                knowledge_heading(self.locale, ui, "Inspect file impact", "Check which records depend on changed paths.");
                let label = ui.label(translations::text(
                    self.locale,
                    "Changed repository-relative paths, one per line",
                ));
                ui.text_edit_multiline(&mut self.knowledge_paths)
                    .labelled_by(label.id);
                self.knowledge_button(
                    ui,
                    ctx,
                    "Inspect impact",
                    "Knowledge impact",
                    json!({"changed-path":self.knowledge_paths}),
                    !self.knowledge_paths.trim().is_empty(),
                );
            }
        });
    }

    pub(super) fn knowledge(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.knowledge_workflow.locale = self.locale;
        self.knowledge_workflow.editor.locale = self.locale;
        self.knowledge_workflow
            .ensure_scope(self.scope_id, &self.repo);
        // Keep the former Indexed section as a source preference when an old
        // in-memory view returns, then route it into the shared search page.
        if self.knowledge_workflow.section == Section::Indexed {
            ctx.data_mut(|data| {
                data.insert_temp(knowledge_search_source_id(self.scope_id), true)
            });
            self.knowledge_workflow.section = Section::Explore;
        }
        let root_ready = !self.repo.trim().is_empty();
        if root_ready
            && !std::path::Path::new(&self.repo).is_dir()
            && self
                .response_error
                .as_ref()
                .is_some_and(|failure| failure.selected_project_unavailable_for(&self.repo))
        {
            let select_another = self.response_error.as_ref().is_some_and(|failure| {
                failure.render_project_unavailable(self.locale, ui, self.can_navigate())
            });
            if select_another {
                self.select_registered_project();
            }
            return;
        }
        if !root_ready {
            ui.label(translations::text(
                self.locale,
                "Select the repository root in the toolbar first.",
            ));
        }

        let sections = [
            (Section::Explore, "Search"),
            (Section::Chat, "Chat"),
            (Section::Records, "Editor"),
            (Section::Handoffs, "Task handoffs"),
            (Section::Advanced, "Advanced"),
        ];
        let compact_sections = ctx.input(|input| {
            let size = input.content_rect().size();
            size.x < 520.0 || size.y < 560.0
        }) || ui.available_width() < 520.0;
        if compact_sections {
            let selected = sections
                .iter()
                .find_map(|(section, label)| {
                    (*section == self.knowledge_workflow.section).then_some(*label)
                })
                .unwrap_or("Search");
            ui.horizontal(|ui| {
                let row_width = ui.available_width();
                let label = ui.label(translations::text(self.locale, "Knowledge section"));
                let selector_width = (row_width - label.rect.width() - ui.spacing().item_spacing.x)
                    .min(300.0)
                    .max(64.0);
                egui::ComboBox::from_id_salt(("knowledge_section", self.scope_id))
                    .selected_text(translations::text(self.locale, selected))
                    .width(selector_width)
                    .show_ui(ui, |ui| {
                        for (section, label) in sections {
                            if ui
                                .selectable_label(
                                    self.knowledge_workflow.section == section,
                                    translations::text(self.locale, label),
                                )
                                .clicked()
                            {
                                self.knowledge_workflow.section = section;
                            }
                        }
                    })
                    .response
                    .labelled_by(label.id);
            });
        } else {
            ui.horizontal_wrapped(|ui| {
                for (section, label) in sections {
                if theme::tab(
                    ui,
                    translations::text(self.locale, label),
                    self.knowledge_workflow.section == section,
                )
                .clicked()
                {
                    self.knowledge_workflow.section = section;
                }
                }
            });
        }
        ui.add_space(if compact_sections { 0.0 } else { 4.0 });
        let section = self.knowledge_workflow.section;
        let advanced_key = knowledge_advanced_panel_id(self.scope_id);
        let mut advanced_panel = ui.data(|data| data.get_temp::<usize>(advanced_key).unwrap_or(0));
        if section == Section::Advanced {
            let actions = [
                    "Finding remediation",
                    "Initialize this repository",
                    "Import a knowledge record",
                    "Review a finding",
                    "Batch operations & projection",
                    "Repository changes",
                    "Agent memory",
                ];
            let selected = actions
                .get(advanced_panel)
                .copied()
                .unwrap_or("Finding remediation");
            let previous_panel = advanced_panel;
            let label = ui.label(translations::text(self.locale, "Advanced action"));
            egui::ComboBox::from_id_salt(("knowledge_advanced_action", self.scope_id))
                .selected_text(translations::text(self.locale, selected))
                .width(ui.available_width().min(480.0))
                .show_ui(ui, |ui| {
                    for (index, label) in actions.iter().enumerate() {
                        ui.selectable_value(
                            &mut advanced_panel,
                            index,
                            translations::text(self.locale, label),
                        );
                    }
                })
                .response
                .labelled_by(label.id);
            let open_agent_memory = previous_panel != 6 && advanced_panel == 6;
            if open_agent_memory {
                advanced_panel = previous_panel;
                ui.data_mut(|data| data.insert_temp(advanced_key, advanced_panel));
                if let Some((page, view)) = view_destination("Memory") {
                    self.open_destination(ctx, page, view);
                    if (self.page, self.view) == (page, view) {
                        return;
                    }
                }
            } else {
                ui.data_mut(|data| data.insert_temp(advanced_key, advanced_panel));
            }
            ui.add_space(10.0);
        }
        if section != Section::Explore && self.operator_catalog.is_empty() {
            self.knowledge_catalog_loading(ui, ctx);
            return;
        }
        if section == Section::Chat {
            self.knowledge_private_chat(ui, ctx);
            return;
        }
        if section == Section::Handoffs {
            self.knowledge_handoffs(ui, ctx);
            return;
        }
        if section == Section::Records {
            self.knowledge_editor(ui, ctx);
            return;
        }

        if section == Section::Explore {
            self.knowledge_search(ui, ctx);
            if ctx.data(|data| {
                data.get_temp::<bool>(knowledge_search_source_id(self.scope_id))
                    .unwrap_or(false)
            }) {
                self.knowledge_rag_search_results(ui);
            } else if self.operator_catalog.is_empty() && self.repo.trim().is_empty() {
                self.knowledge_catalog_loading(ui, ctx);
            } else if !self.operator_catalog.is_empty() {
                self.knowledge_catalog_results(ui);
            }
        }
        if section == Section::Advanced && advanced_panel == 5 {
            self.knowledge_changes(ui, ctx);
        }

        if section == Section::Advanced && advanced_panel == 0 {
            theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Finding remediation", "Review a finding, preview its proposed repair, then create a new Agent OS task.");
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Finding ID"));
                ui.text_edit_singleline(&mut self.knowledge_finding).labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Subject digest"));
                ui.text_edit_singleline(&mut self.knowledge_subject).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview remediation",
                "Knowledge remediation preview",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject}),
                !self.knowledge_finding.trim().is_empty() && !self.knowledge_subject.trim().is_empty(),
            );
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "New Agent OS task ID"));
                ui.text_edit_singleline(&mut self.knowledge_task_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Create remediation task",
                "Knowledge remediation apply",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject,"task-id":self.knowledge_task_id}),
                !self.knowledge_finding.trim().is_empty()
                    && !self.knowledge_subject.trim().is_empty()
                    && !self.knowledge_task_id.trim().is_empty(),
            );
        });
        }

        if section == Section::Advanced && (1..=3).contains(&advanced_panel) {
            theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            if advanced_panel != 1 {
                let heading = if advanced_panel == 2 {
                    "Import a knowledge record"
                } else {
                    "Review a finding"
                };
                knowledge_heading(self.locale, ui, heading, "");
                ui.add_space(8.0);
            }
            if advanced_panel == 1 {
            ui.horizontal_wrapped(|ui| {
                theme::section(ui, translations::text(self.locale, "Project root"));
                ui.monospace(&self.repo);
            });
            ui.horizontal_wrapped(|ui| {
                let modes = [
                    ("shared", "Shared"),
                    ("review_only", "Review only"),
                    ("read_only", "Read only"),
                ];
                let selected_mode = modes
                    .iter()
                    .find_map(|(value, label)| {
                        (*value == self.knowledge_mode.as_str())
                            .then_some(translations::text(self.locale, label))
                    })
                    .unwrap_or(self.knowledge_mode.as_str());
                egui::ComboBox::from_label(translations::text(self.locale, "Mode"))
                    .selected_text(selected_mode)
                    .show_ui(ui, |ui| {
                        for (mode, label) in modes {
                            ui.selectable_value(
                                &mut self.knowledge_mode,
                                mode.into(),
                                translations::text(self.locale, label),
                            );
                        }
                    })
                    .response
                    .on_hover_text(knowledge_enum_tooltip(self.locale, &self.knowledge_mode));
            });
            egui::CollapsingHeader::new(translations::text(self.locale, "Optional identifiers"))
                .id_salt(("knowledge_initialization_identifiers", self.scope_id))
                .default_open(
                    !self.knowledge_project_id.trim().is_empty()
                        || !self.knowledge_init_operation_id.trim().is_empty(),
                )
                .show(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(translations::text(self.locale, "Project UUID"));
                        ui.text_edit_singleline(&mut self.knowledge_project_id).labelled_by(label.id);
                    });
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(translations::text(self.locale, "Initialization operation ID (reuse only to retry)"));
                        ui.text_edit_singleline(&mut self.knowledge_init_operation_id).labelled_by(label.id);
                    });
                });
            self.knowledge_button(
                ui,
                ctx,
                "Initialize knowledge",
                "Initialize knowledge",
                json!({"project-id":self.knowledge_project_id,"knowledge-mode":self.knowledge_mode,"operation-id":self.knowledge_init_operation_id}),
                true,
            );
            if let Some(report) = self.snapshot.as_ref().and_then(|snapshot| {
                verified_knowledge_initialization(
                    &self.snapshot_view,
                    self.current(),
                    &self.knowledge_project_id,
                    snapshot,
                )
            }) {
                ui.separator();
                ui.strong(translations::text(self.locale, "Initialization verified"));
                ui.small(translations::text(self.locale, "The current operation snapshot confirms the saved project manifest."));
                ui.horizontal_wrapped(|ui| {
                    theme::section(ui, translations::text(self.locale, "Manifest path"));
                    ui.monospace(
                        std::path::Path::new(&self.repo)
                            .join(".local-ai-hub/project.json")
                            .display()
                            .to_string(),
                    );
                });
                ui.horizontal_wrapped(|ui| {
                    theme::section(ui, translations::text(self.locale, "Project UUID"));
                    ui.monospace(report["project_id"].as_str().unwrap_or_default());
                });
                ui.horizontal_wrapped(|ui| {
                    theme::section(ui, translations::text(self.locale, "File revision"));
                    ui.monospace(report["file_revision"].as_str().unwrap_or_default());
                });
            }
            }
            if advanced_panel == 2 {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Record JSON file"));
                ui.text_edit_singleline(&mut self.knowledge_record_file).labelled_by(label.id);
                if ui.button(translations::text(self.locale, "Browse…")).clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("JSON files", &["json"])
                        .pick_file()
                    {
                        self.knowledge_record_file = path.to_string_lossy().into_owned();
                    }
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Expected revision (blank for create)"));
                ui.text_edit_singleline(&mut self.knowledge_revision).labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Save operation ID (reuse only to retry)"));
                ui.text_edit_singleline(&mut self.knowledge_save_operation_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview record batch",
                "Knowledge batch preview",
                json!({"record-file":self.knowledge_record_file}),
                !self.knowledge_record_file.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Save knowledge record",
                "Save knowledge record",
                json!({"record-file":self.knowledge_record_file,"expected-revision":self.knowledge_revision,"operation-id":self.knowledge_save_operation_id}),
                !self.knowledge_record_file.trim().is_empty(),
            );
            }
            if advanced_panel == 3 {
            self.knowledge_button(
                ui,
                ctx,
                "Refresh finding inbox",
                "Knowledge audit",
                json!({}),
                true,
            );
            if let Some(findings) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Knowledge audit")
                .filter(|result| result["success"] == true && result["exit_code"] == 0)
                .and_then(|result| result["report"]["findings"].as_array())
            {
                ui.label(translations::text(self.locale, "Findings returned: {count}").replace("{count}", &findings.len().to_string()));
                egui::ComboBox::from_label(translations::text(self.locale, "Finding inbox"))
                    .height(300.0)
                    .selected_text(if self.knowledge_finding.is_empty() {
                        translations::text(self.locale, "Select a finding")
                    } else {
                        self.knowledge_finding.as_str()
                    })
                    .show_ui(ui, |ui| {
                        for finding in findings {
                            let (Some(id), Some(subject)) = (
                                finding["id"].as_str().filter(|id| !id.is_empty()),
                                finding["subject_digest"].as_str().filter(|digest| !digest.is_empty()),
                            ) else {
                                continue;
                            };
                            let label = format!(
                                "{} · {id}",
                                finding["type"].as_str().unwrap_or("finding")
                            );
                            if ui
                                .selectable_label(
                                    self.knowledge_finding == id
                                        && self.knowledge_subject == subject,
                                    label,
                                )
                                .clicked()
                            {
                                self.knowledge_finding = id.into();
                                self.knowledge_subject = subject.into();
                            }
                        }
                    });
            }
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Finding ID"));
                ui.text_edit_singleline(&mut self.knowledge_finding)
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Subject digest"));
                ui.text_edit_singleline(&mut self.knowledge_subject)
                    .labelled_by(label.id);
            });
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Decision"));
                let decisions = [
                    ("acceptable", "Acceptable"),
                    ("expected", "Expected"),
                    ("confirmed_issue", "Confirmed issue"),
                    ("false_positive", "False positive"),
                    ("deferred", "Deferred"),
                ];
                let selected_decision = decisions
                    .iter()
                    .find_map(|(value, label)| {
                        (*value == self.knowledge_decision.as_str())
                            .then_some(translations::text(self.locale, label))
                    })
                    .unwrap_or(self.knowledge_decision.as_str());
                egui::ComboBox::from_label(translations::text(self.locale, "Knowledge decision"))
                    .selected_text(selected_decision)
                    .show_ui(ui, |ui| {
                        for (decision, label) in decisions {
                            ui.selectable_value(
                                &mut self.knowledge_decision,
                                decision.into(),
                                translations::text(self.locale, label),
                            );
                        }
                    });
                let label = ui.label(translations::text(self.locale, "Expected revision"));
                ui.text_edit_singleline(&mut self.knowledge_revision)
                    .labelled_by(label.id);
            });
            let label = ui.label(translations::text(self.locale, "Reason for review decision"));
            ui.text_edit_multiline(&mut self.knowledge_reason)
                .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Review operation ID (reuse only to retry)"));
                ui.text_edit_singleline(&mut self.knowledge_review_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Record finding review",
                "Review knowledge finding",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject,"decision":self.knowledge_decision,"reason":self.knowledge_reason,"expected-revision":self.knowledge_revision,"operation-id":self.knowledge_review_operation_id}),
                !self.knowledge_finding.trim().is_empty()
                    && !self.knowledge_subject.trim().is_empty()
                    && !self.knowledge_reason.trim().is_empty(),
            );
            }
        });
        }

        if section == Section::Advanced && advanced_panel == 4 {
            theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Batch operations and projection", "Apply the reviewed batch, recover a save or rebuild the projection.");
            ui.add_space(8.0);
            ui.label(translations::text(self.locale, "Preview digest is captured from the latest successful preview."));
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Preview digest"));
                ui.monospace(if self.knowledge_preview_digest.is_empty() {
                    "Run preview first"
                } else {
                    &self.knowledge_preview_digest
                });
                let label = ui.label(translations::text(self.locale, "Batch operation ID (retain for recovery)"));
                ui.text_edit_singleline(&mut self.knowledge_batch_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Apply batch",
                "Knowledge batch apply",
                json!({"record-file":self.knowledge_record_file,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_batch_operation_id}),
                !self.knowledge_record_file.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_batch_operation_id.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Recover batch",
                "Knowledge batch recovery",
                json!({"record-file":self.knowledge_record_file,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_batch_operation_id}),
                !self.knowledge_record_file.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_batch_operation_id.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Rebuild projection",
                "Rebuild knowledge projection",
                json!({}),
                true,
            );
        });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn process_claim_flow_requires_one_matching_process_evidence() {
        let flow = json!({
            "entry":"check",
            "steps":[{"id":"check","title":"Check status","kind":"decision"},
                     {"id":"done","title":"Assign paid","kind":"action"}],
            "transitions":[{"from":"check","to":"done","condition":"pending"}]
        });
        let draft = json!({"evidence":[{"id":"e1","kind":"process","flow":flow},
                                        {"id":"e2","kind":"business_rule","flow":flow}]});
        assert_eq!(project_business_logic_claim_flow(&draft, &json!({"evidence_ids":["e1"]})), Some(flow));
        assert!(project_business_logic_claim_flow(&draft, &json!({"evidence_ids":["e2"]})).is_none());
        assert!(project_business_logic_claim_flow(&draft, &json!({"evidence_ids":["e1","e2"]})).is_none());
        assert!(project_business_logic_claim_flow(&draft, &json!({"evidence_ids":["missing"]})).is_none());
    }

    #[test]
    fn record_history_renders_validated_changes_and_branch_warning() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": true, "records": [], "query_mode": "record_history",
                "record_history": {
                    "status": "available", "head": "abc", "branch": "feature/rules",
                    "checkout_matches_ref": false, "rename_detection": "git_similarity_50_percent",
                    "commits": [], "record_changes": {"truncated": true, "changes": [{
                        "commit": "abc", "status": "compared", "changed_sections": ["payload"], "record_identity_changed": true,
                        "values": {"statement": {"before": "Old rule", "after": "New rule"}}
                    }]}
                }
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui));
            let visible = rendered_text(&output);
            assert!(visible.contains("feature/rules"));
            assert!(visible.contains("Old rule") && visible.contains("New rule"));
            assert!(visible.contains(translations::text(locale, "Record identity changed across the rename.")));
            assert!(visible.contains(translations::text(locale, "History revision differs from the checkout.")));
            assert!(visible.contains(translations::text(locale, "Older record comparisons are omitted.")));
        }
    }

    #[test]
    fn knowledge_records_link_to_graph_and_history_in_both_languages() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete":true, "records":[{"record":{"kind":"business_rule", "id":"paid",
                    "payload":{"title":"Payment", "statement":"Payment is recorded."}},
                    "revision":"a".repeat(64)}]
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui));
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale, "Declared knowledge graph")));
            assert!(visible.contains(translations::text(locale, "Local record history")));
        }
    }

    #[test]
    fn graph_history_renders_snapshots_in_both_languages() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete":true, "records":[], "query_mode":"graph_history",
                "graph_history":{"status":"available", "head":"abc", "next_cursor":"def",
                    "snapshots":[{"commit":"123", "graph":{"root_found":true,
                        "nodes":[{"kind":"business_rule","id":"paid","depth":0}],
                        "edges":[]}}]}
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui));
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale, "Graph history")));
            assert!(visible.contains("abc"));
            assert!(!visible.contains(translations::text(locale, "No matching declarations")));
        }
    }

    #[test]
    fn declared_graph_renders_relations_and_limits_in_both_languages() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": true, "records": [], "query_mode": "record_graph",
                "graph": {
                    "truncated": true,
                    "nodes": [{"kind": "business_rule", "id": "paid", "depth": 0}],
                    "edges": [{"type": "depends_on", "source": {"kind": "business_rule", "id": "paid"},
                               "target": {"kind": "business_rule", "id": "refund"}, "target_status": "unpinned"}]
                }
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui));
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale, "Declared knowledge graph")));
            assert!(visible.contains(translations::text(locale, "Graph traversal reached a depth, node, or edge limit.")));
            assert!(visible.contains("depends_on"));
        }
    }
    use crate::knowledge_workflow::{ExportPreview, Outcome, ResumePreview};

    #[test]
    fn test_call_labels_require_complete_locations() {
        let item = json!({"test_reference_candidates": [
            {"test_path": "tests/test_order.py", "line": 12, "test_symbol": "test_paid"},
            {"test_path": "tests/incomplete.py"}
        ]});
        assert_eq!(knowledge_test_call_labels(&item), vec!["tests/test_order.py:12 · test_paid"]);
    }

    #[test]
    fn knowledge_search_sources_share_one_scroll_section() {
        let mut app = Desktop::new();
        for (section, expected) in [
            (Section::Explore, "declarations"),
            (Section::Indexed, "declarations"),
            (Section::Chat, "chat"),
            (Section::Records, "editor"),
            (Section::Handoffs, "handoffs"),
            (Section::Advanced, "advanced"),
        ] {
            app.knowledge_workflow.section = section;
            assert_eq!(app.knowledge_scroll_section_key(), expected);
        }
    }

    #[test]
    #[ignore = "requires Python with Hub dependencies and the repository desktop bridge"]
    fn business_observation_review_through_python_bridge() {
        use std::{fs, io::Write, path::PathBuf, process::{Command, Stdio}};

        struct Project(PathBuf);
        impl Drop for Project {
            fn drop(&mut self) {
                let _ = fs::remove_dir_all(&self.0);
            }
        }
        let path = std::env::temp_dir().join(format!("hub-review-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let project = Project(path);
        let root = project.0.to_str().unwrap();
        let id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb";
        fs::create_dir(project.0.join(".local-ai-hub")).unwrap();
        fs::write(project.0.join(".local-ai-hub/project.json"),
            json!({"schema_version":1,"project_id":id,"mode":"shared"}).to_string()).unwrap();
        fs::write(project.0.join("test_order.py"), b"assert can_refund(10)\n").unwrap();
        let config = project.0.join("config.toml");
        fs::write(&config, format!("[security]\nallowed_roots = {}", json!([root]))).unwrap();
        let bridge_root = std::env::var_os("HUB_TEST_BRIDGE_ROOT").map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_owned());
        let run = |operation: &str, fields: Value, confirmed: bool| {
            let request = operator_request(operation, root, fields, confirmed);
            let mut child = Command::new(std::env::var_os("PYTHON").unwrap_or_else(|| "python".into()))
                .current_dir(&bridge_root)
                .args(["tools/desktop.py", "--bridge", "--config"]).arg(&config)
                .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
            child.stdin.take().unwrap().write_all(request.to_string().as_bytes()).unwrap();
            let output = child.wait_with_output().unwrap();
            assert!(output.status.success());
            let reply: Value = serde_json::from_slice(&output.stdout).unwrap();
            assert_eq!(reply["result"]["success"], true, "{reply}");
            reply["result"].clone()
        };
        let mut app = Desktop::new();
        let catalog = run("Knowledge catalog", json!({}), false);
        app.knowledge_workflow.editor.observe("Knowledge catalog", &catalog);
        let source = json!({"schema_version":1,"path":"test_order.py","start_line":1,"end_line":1,
            "content_digest":"d421515a0e9db64a0bfe2b3f5e84afdf37caddfd9fb0693a9316be872ec9b2c6"});
        open_business_logic_review(&mut app, &egui::Context::default(), "observation",
            "Vrácení zboží", "Test ověřuje lhůtu 10 dní.", vec![source], None);
        let editor = &mut app.knowledge_workflow.editor;
        let expected = editor.draft.as_ref().unwrap().materialize(editor.locale).unwrap();
        let preview = run("Knowledge batch preview", editor.begin_preview().unwrap(), false);
        editor.observe(editor::PREVIEW, &preview);
        let saved = run("Knowledge batch apply", editor.apply_fields(false).unwrap(), true);
        editor.observe(editor::SAVE, &saved);
        editor.observe("Knowledge catalog", &run("Knowledge catalog", json!({}), false));
        assert!(!editor.has_unsaved_changes());
        let rows = project_business_logic_rows(&editor.records);
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0]["record"], expected);
    }

    #[test]
    fn business_observation_review_retains_scope_and_protects_pending_preview() {
        let mut app = Desktop::new();
        let ctx = egui::Context::default();
        let editor = &mut app.knowledge_workflow.editor;
        editor.loaded = true;
        editor.mode = "shared".into();
        editor.project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb".into();
        let source = json!({"schema_version":1,"path":"test_order.py","start_line":1,
                            "end_line":1,"content_digest":"a".repeat(64)});
        open_business_logic_review(&mut app, &ctx, "observation", "Refund", "Refund test", vec![source.clone()], None);
        let editor = &mut app.knowledge_workflow.editor;
        let record = editor.draft.as_ref().unwrap().materialize(editor.locale).unwrap();
        assert_eq!(record["payload"]["domain"], "business_logic");
        assert_eq!(record["kind"], "observation");
        assert_eq!(record["evidence"], json!([source]));
        let rows = vec![json!({"record":record}), json!({"record":{"kind":"observation","payload":{}}})];
        assert_eq!(project_business_logic_rows(&rows), vec![&rows[0]]);
        // Simulate reopening the saved record. An unchanged draft has no
        // unsaved edits, so the pending preview must independently block it.
        editor.draft = None;
        editor.records = vec![json!({"record":record, "revision":"b".repeat(64)})];
        editor.select(0);
        assert!(editor.can_start_business_review());
        editor.begin_preview().unwrap();
        assert!(!editor.can_start_business_review());
        open_business_logic_review(&mut app, &ctx, "business_rule", "New", "New rule", vec![source], None);
        let editor = &app.knowledge_workflow.editor;
        assert_eq!(editor.draft.as_ref().unwrap().materialize(editor.locale).unwrap(), record);
    }

    #[test]
    fn project_business_logic_overview_selects_domain_records_only() {
        let rows = vec![
            json!({"record":{"kind":"process","payload":{"title":"Order fulfillment"}}}),
            json!({"record":{"kind":"business_rule","payload":{"title":"Refund window"}}}),
            json!({"record":{"kind":"entity","payload":{"title":"Order"}}}),
            json!({"record":{"kind":"feature","payload":{"title":"Checkout"}}}),
            json!({"record":{"kind":"integration","payload":{"title":"Payments"}}}),
            json!({"record":{"kind":"requirement","payload":{"title":"Keep evidence"},"provenance":{"origin_kind":"human_review"}}}),
            json!({"record":{"kind":"observation","payload":{"title":"Observed guard","domain":"business_logic"}}}),
            json!({"record":{"kind":"observation","payload":{"title":"Other observation","domain":"technical"}}}),
            json!({"record":{"kind":"task","payload":{"title":"Implementation task"}}}),
        ];

        let overview = project_business_logic_rows(&rows);

        assert_eq!(overview, rows[..7].iter().collect::<Vec<_>>());
        assert_eq!(
            overview
                .iter()
                .map(|item| item["record"]["kind"].as_str().unwrap())
                .collect::<Vec<_>>(),
            [
                "process",
                "business_rule",
                "entity",
                "feature",
                "integration",
                "requirement",
                "observation"
            ]
        );
    }

    #[test]
    fn reviewed_requirement_is_visible_in_business_overview_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.editor.records.truncate(1);
            app.knowledge_workflow.editor.records[0]["record"]["provenance"]["origin_kind"] =
                json!("human_review");
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 1200.0),
                    )),
                    ..Default::default()
                },
                |ui| app.knowledge_catalog_results(ui),
            );
            let visible = rendered_text(&output);
            let overview = translations::text(locale, "Project business logic overview");
            let label = translations::text(locale, "Requirement");
            let title = "Keep source evidence with every decision";
            let start = visible.find(overview).expect("requirement-only business overview");
            let detail = visible[start..].find(title).expect("requirement in overview");
            assert!(visible[start..start + detail].contains(label), "{visible}");
        }
    }

    #[test]
    fn grounded_answer_displays_sources_and_limits() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": true, "records": [], "grounded_answer": {
                    "selection_complete": false, "omitted_record_count": 2, "conflicting_claim_keys": ["paid.change"],
                    "statements": [{"kind":"business_rule", "id":"paid", "title":"Paid orders",
                        "statement":"Paid orders cannot change", "layer":"intended", "origin_kind":"manual",
                        "sources":[{"path":"order.py", "start_line":1, "end_line":2}]}]
                }
            }));
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(&context, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 1000.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale, "Source-backed answer")));
            assert!(visible.contains(translations::text(locale, "The selection is incomplete.")));
            assert!(visible.contains("Paid orders cannot change"));
            assert!(visible.contains("order.py:1–2"));
            let tree = output.platform_output.accesskit_update.as_ref().expect("accessibility tree");
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
            assert!(labels.contains(&"Paid orders cannot change"), "{labels:?}");
            assert!(labels.contains(&"order.py:1–2"), "{labels:?}");
            assert!(labels.contains(&translations::text(locale, "The selection is incomplete.")), "{labels:?}");
            assert!(labels.contains(&translations::text(locale, "Declarations omitted from the answer: {count}.")
                .replace("{count}", "2").as_str()), "{labels:?}");
        }
    }

    #[test]
    fn private_chat_sources_are_bound_and_workflow_is_scoped() {
        let statement = json!({"sources":[{"path":"orders.py","content_digest":"a".repeat(64),
            "start_line":1,"end_line":2}]});
        assert_eq!(private_chat_source_locators(&statement).len(), 1);
        let mut invalid = statement;
        invalid["sources"][0]["content_digest"] = json!("invalid");
        assert!(private_chat_source_locators(&invalid).is_empty());
        let mut workflow = crate::knowledge_workflow::Workflow::default();
        workflow.chat_draft = "Private question".into();
        workflow.observe(1, "project-a", "Private chat ask", &json!({
            "success":true,"chat":{"id":"chat-1","revision":1,"turns":[]}
        }));
        assert!(workflow.chat_draft.is_empty());
        assert!(workflow.chat_current.is_some());
        workflow.ensure_scope(2, "project-b");
        assert!(workflow.chat_current.is_none());
    }

    #[test]
    fn private_chat_distinguishes_source_candidates_from_generated_drafts() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.chat_current = Some(json!({
                "id":"synthetic-chat", "revision":1,
                "turns":[{
                    "question":"Synthetic question",
                    "answer":{"selection_complete":true,"statements":[
                        {"origin_kind":"source_candidate","layer":"interpretation","source_candidate":true,
                         "statement":"Source-only claim","sources":[{"path":"source.py","start_line":1,"end_line":2}]},
                        {"origin_kind":"generated_draft","layer":"interpretation",
                         "statement":"Generated-only claim","sources":[{"path":"generated.py","start_line":3,"end_line":4}]},
                        {"origin_kind":"human_review","layer":"intended",
                         "statement":"Reviewed claim","sources":[{"path":"reviewed.py","start_line":5,"end_line":6}]},
                        {"origin_kind":"future_kind","statement":"Unknown origin claim"},
                        {"statement":"Missing origin claim"}
                    ]}
                }]
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(1000.0, 1600.0),
                    )),
                    ..Default::default()
                },
                |ui| app.knowledge_private_chat(ui, &context),
            );
            let visible = rendered_text(&output);
            let source = translations::text(locale, "Source candidate for review");
            let generated = translations::text(locale, "Generated draft for review");
            assert!(visible.contains(&format!("{source}\nSource-only claim")));
            assert!(visible.contains(&format!("{generated}\nGenerated-only claim")));
            assert_eq!(visible.matches(source).count(), 1);
            assert_eq!(visible.matches(generated).count(), 1);
            for text in ["source.py:1–2", "generated.py:3–4", "reviewed.py:5–6",
                         "Reviewed claim", "Unknown origin claim", "Missing origin claim"] {
                assert!(visible.contains(text), "{text}: {visible}");
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn business_record_pages_show_catalog_changes_and_navigation() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": true, "records": [], "query_mode": "business_logic_record_page",
                "business_logic_record_page": {
                    "status": "catalog_changed", "offset": 4, "total": 8,
                    "restart_query": "business logic records page 0"
                }
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui));
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale,
                "The business record catalog changed or the page is unavailable. Restart browsing.")));
            assert!(visible.contains(translations::text(locale, "Restart business records")));
        }
    }

    #[test]
    fn business_record_pages_warn_about_incomplete_inventory() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_record_page",
                "business_logic_record_page": {
                    "status": "inventory_incomplete", "offset": 0, "total": 8,
                    "total_is_complete": false, "restart_query": "business logic records page 0"
                }
            }));
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui));
            assert!(rendered_text(&output).contains(translations::text(locale,
                "Only part of the business record catalog is available. The total is incomplete.")));
        }
    }

    #[test]
    fn project_business_logic_overview_renders_only_for_the_full_catalog() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.editor.records[0]["record"]["kind"] = json!("business_rule");
            app.knowledge_workflow.editor.records[0]["record"]["payload"]["title"] =
                json!("Refund eligibility");
            app.knowledge_workflow.editor.records[0]["record"]["payload"]["statement"] =
                json!("Refunds are allowed within thirty days.");
            app.knowledge_workflow.editor.records[1]["record"]["kind"] = json!("process");
            app.knowledge_workflow.editor.records[1]["record"]["payload"]["title"] =
                json!("Refund processing");
            app.knowledge_workflow.editor.records[1]["record"]["payload"]["statement"] =
                json!("Validate eligibility before issuing a refund.");
            app.knowledge_workflow.editor.records[1]["record"]["payload"]["flow"] = json!({
                "entry":"eligibility",
                "steps":[
                    {"id":"eligibility","title":"Check refund eligibility","kind":"decision"},
                    {"id":"issue","title":"Issue refund","kind":"action"}
                ],
                "transitions":[
                    {"from":"eligibility","to":"issue","condition":"eligible"}
                ]
            });
            app.knowledge_workflow.editor.incomplete = true;

            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 1200.0),
                    )),
                    ..Default::default()
                },
                |ui| app.knowledge_catalog_results(ui),
            );
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(
                locale,
                "Project business logic overview"
            )));
            assert!(visible.contains("Refund eligibility"));
            assert!(visible.contains("Refund processing"));
            assert!(visible.contains("Check refund eligibility → Issue refund"));
            assert!(visible.contains(
                &translations::text(locale, "Condition: {value}").replace("{value}", "eligible")
            ));
            assert!(visible.contains(translations::text(
                locale,
                "The catalog is incomplete; this overview includes only loaded records."
            )));

            app.knowledge_workflow.search_result = Some(json!({
                "complete":true,
                "records":app.knowledge_workflow.editor.records.clone(),
            }));
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 1200.0),
                    )),
                    ..Default::default()
                },
                |ui| app.knowledge_catalog_results(ui),
            );
            assert!(!rendered_text(&output).contains(translations::text(
                locale,
                "Project business logic overview"
            )));
        }
    }

    #[test]
    fn generated_project_business_logic_query_shows_cited_incomplete_draft() {
        for (locale, source_kind) in [
            (crate::settings::Locale::English, None),
            (crate::settings::Locale::Czech, None),
            (crate::settings::Locale::English, Some("parsed_guard")),
            (crate::settings::Locale::Czech, Some("parsed_guard")),
            (crate::settings::Locale::English, Some("sql_constraint")),
            (crate::settings::Locale::Czech, Some("sql_constraint")),
            (crate::settings::Locale::English, Some("test_observation")),
            (crate::settings::Locale::English, Some("sql_table")),
            (crate::settings::Locale::Czech, Some("sql_table")),
            (crate::settings::Locale::English, Some("sql_foreign_key")),
            (crate::settings::Locale::Czech, Some("sql_foreign_key")),
            (crate::settings::Locale::Czech, Some("test_observation")),
            (crate::settings::Locale::English, Some("python_state_transition")),
            (crate::settings::Locale::Czech, Some("python_state_transition")),
            (crate::settings::Locale::Czech, Some("python_call_sequence")),
            (crate::settings::Locale::English, Some("parsed_call_sequence")),
            (crate::settings::Locale::English, Some("document_requirement")),
            (crate::settings::Locale::Czech, Some("document_requirement")),
            (crate::settings::Locale::English, Some("python_return_decision")),
            (crate::settings::Locale::Czech, Some("python_match_decision")),
            (crate::settings::Locale::Czech, Some("parsed_return_decision")),
            (crate::settings::Locale::English, Some("python_return_expression")),
            (crate::settings::Locale::Czech, Some("python_return_expression")),
            (crate::settings::Locale::English, Some("parsed_return_expression")),
            (crate::settings::Locale::Czech, Some("parsed_return_expression")),
            (crate::settings::Locale::English, Some("scenario_expectation")),
            (crate::settings::Locale::Czech, Some("scenario_expectation")),
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            let mut draft = json!({
                    "status":"generated_draft",
                    "epistemic_class":"llm_draft",
                    "freshness":"matching_sources",
                    "summary":"Paid orders can be shipped.",
                    "summary_evidence_ids":["evidence-1"],
                    "processes":[],
                    "entities":[{"title":"Order","statement":"Order has a shipping status.","evidence_ids":["evidence-1"]}],
                    "relationships":[{"source_entity":"Order","target_entity":"Shipment","statement":"Order belongs to shipment.","evidence_ids":["evidence-1"]}],
                    "rules":[{"statement":"Paid orders may be shipped.","evidence_ids":["evidence-1"]}],
                    "coverage":{"complete":false,"source_files":3,"files_with_business_evidence":1,"parsed_guard_scan_truncated":true,"document_scan_truncated":true,"truncated":true,"source_check_limit_reached":true},
                    "evidence":[{"id":"evidence-1","source":{"path":"src/order.py","content_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","start_line":4,"end_line":5,"quote":"if order.paid: ship(order)"}}]
                });
            if let Some(kind) = source_kind {
                draft["evidence"][0]["source_kind"] = json!(kind);
                draft["evidence"][0]["statement"] = json!("Explicit entry condition");
            }
            assert_eq!(project_business_logic_claim_sources(&draft, &draft["rules"][0]), vec![json!({
                "schema_version":1,"path":"src/order.py",
                "content_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "start_line":4,"end_line":5
            })]);
            app.knowledge_workflow.search_result = Some(json!({
                "complete":true,
                "records":[],
                "query_mode":"business_logic_overview",
                "business_logic_draft":draft.clone(),
            }));

            let context = egui::Context::default();
            theme::install(&context);
            let frame = |app: &mut Desktop, offset: f32, events| {
                let mut bottom = 0.0;
                let output = crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 1000.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        let scroll = egui::ScrollArea::vertical()
                            .vertical_scroll_offset(offset)
                            .show(ui, |ui| app.knowledge_catalog_results(ui));
                        bottom = (scroll.content_size.y - scroll.inner_rect.height()).max(0.0);
                    },
                );
                (output, bottom)
            };
            // The final relationship can be below the fold. Verify it after
            // scrolling, then return to the first source-backed review action.
            let (_, bottom) = frame(&mut app, 0.0, vec![]);
            let (end, _) = frame(&mut app, bottom, vec![]);
            for statement in ["Order has a shipping status.", "Order belongs to shipment."] {
                assert!(rendered_text_bounds(&end, statement).is_some(), "{statement}");
            }
            let (output, _) = frame(&mut app, 0.0, vec![]);
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale, "Generated business logic draft")));
            assert!(visible.contains(translations::text(locale, "Source observations and AI drafts are incomplete and not runtime-verified.")));
            assert!(visible.contains("Paid orders can be shipped."));
            assert!(visible.contains("Paid orders may be shipped."));
            assert!(visible.contains(translations::text(locale, "Source guard scan was limited to a sample of files.")));
            assert!(visible.contains(translations::text(locale, "Document requirement scan was limited to a sample of files.")));
            assert!(visible.contains(translations::text(locale, "Source rechecks reached their limit; some candidates were not checked.")));
            if let Some(kind) = source_kind {
                assert!(visible.contains(translations::text(locale, business_observation_label(Some(kind)).unwrap())));
                assert!(visible.contains("Explicit entry condition"));
            }
            assert!(visible.contains("src/order.py:4–5"));
            assert!(visible.matches("src/order.py:4–5").count() >= 2,
                "Summary and rule must each show their cited source");
            assert!(visible.contains("if order.paid: ship(order)"));
            let review_label = translations::text(locale, "Review and correct this claim");
            let position = rendered_text_bounds(&output, review_label)
                .expect("visible source-backed review action")
                .center();
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    0.0,
                    vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            let reviewed = app.knowledge_workflow.editor.draft.as_ref().unwrap();
            assert!(matches!(app.knowledge_workflow.section, Section::Records));
            if source_kind == Some("test_observation") {
                assert_eq!(reviewed.record["kind"], "observation");
                assert_eq!(reviewed.record["payload"]["domain"], "business_logic");
            } else {
                assert_eq!(reviewed.record["kind"], "business_rule");
                assert!(reviewed.record["payload"].get("domain").is_none());
            }
            assert_eq!(reviewed.layer, "interpretation");
            assert_eq!(reviewed.title, if source_kind.is_some() { "Explicit entry condition" } else { "Paid orders may be shipped." });
            assert_eq!(reviewed.record["evidence"][0]["path"], "src/order.py");
            assert_eq!(reviewed.record["evidence"][0]["content_digest"], "a".repeat(64));
        }
    }

    #[test]
    fn project_business_logic_overview_opens_the_exact_declaration_for_review() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.editor.records[0]["record"]["kind"] = json!("business_rule");
            app.knowledge_workflow.editor.records[0]["record"]["payload"]["title"] =
                json!("Refund eligibility");
            app.knowledge_workflow.editor.records[0]["record"]["payload"]["statement"] =
                json!("Refunds are allowed within thirty days.");

            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 1200.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.knowledge_catalog_results(ui),
                )
            };
            let output = frame(&mut app, vec![]);
            let label = translations::text(locale, "Review this declaration");
            let statement = rendered_text_bounds(&output, "Refunds are allowed within thirty days.")
                .expect("refund declaration statement");
            // Both rows have a review button. Tree order is not visual order.
            let target = output
                .platform_output
                .accesskit_update
                .expect("accessible overview controls")
                .nodes
                .into_iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .filter_map(|(_, node)| node.bounds())
                .filter(|rect| rect.y0 >= f64::from(statement.bottom()))
                .min_by(|a, b| a.y0.total_cmp(&b.y0))
                .expect("review action for source-backed declaration");
            let position = egui::pos2(
                ((target.x0 + target.x1) / 2.0) as f32,
                ((target.y0 + target.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }

            assert!(app.knowledge_workflow.section == Section::Records);
            let draft = app
                .knowledge_workflow
                .editor
                .draft
                .as_ref()
                .expect("overview action selects a declaration draft");
            assert_eq!(draft.record["id"], app.knowledge_workflow.editor.records[0]["record"]["id"]);
            assert_eq!(
                draft.record["payload"]["title"],
                "Refund eligibility"
            );
        }
    }

    #[test]
    fn knowledge_scroll_flow_keys_follow_scoped_choices() {
        let mut app = Desktop::new();
        let ctx = egui::Context::default();
        app.knowledge_workflow.section = Section::Handoffs;
        for (flow, expected) in [(0_usize, 0_usize), (1, 1)] {
            ctx.data_mut(|data| data.insert_temp(knowledge_handoff_flow_id(app.scope_id), flow));
            assert_eq!(app.knowledge_scroll_flow_key(&ctx), expected);
        }
        app.knowledge_workflow.section = Section::Advanced;
        for (panel, mode, expected) in [
            (0_usize, 0_usize, 2_usize),
            (4, 0, 6),
            (5, 0, 7),
            (5, 1, 8),
            (6, 0, 9),
        ] {
            ctx.data_mut(|data| {
                data.insert_temp(knowledge_advanced_panel_id(app.scope_id), panel);
                data.insert_temp(knowledge_change_mode_id(app.scope_id), mode);
            });
            assert_eq!(app.knowledge_scroll_flow_key(&ctx), expected);
        }
        app.knowledge_workflow.section = Section::Explore;
        assert_eq!(app.knowledge_scroll_flow_key(&ctx), 0);
    }

    #[test]
    fn revision_conflict_comparison_shows_only_changed_editable_fields() {
        let current = json!({"payload":{
            "title":"Current title",
            "statement":"Same statement",
            "layer":"observed"
        }});
        let reviewed = json!({"payload":{
            "title":"Reviewed title",
            "statement":"Same statement",
            "layer":"intended"
        }});

        assert_eq!(
            knowledge_conflict_fields(&current, &reviewed),
            vec![
                ("title", "Current title", "Reviewed title"),
                ("layer", "observed", "intended"),
            ]
        );
    }

    #[test]
    fn knowledge_conflict_explains_rejection_and_compares_current_with_reviewed_draft() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            for width in [390.0, 800.0] {
                let mut app = browse_fixture();
                app.locale = locale;
                app.knowledge_workflow.section = Section::Records;
                let ctx = egui::Context::default();
                theme::install(&ctx);
                let frame = |app: &mut Desktop| {
                    crate::run_ui_frame(
                        &ctx,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width, 1000.0),
                            )),
                            ..Default::default()
                        },
                        |ui| app.knowledge_editor(ui, &ctx),
                    )
                };
                {
                    let editor = &mut app.knowledge_workflow.editor;
                    editor.locale = locale;
                    editor.select(0);
                    editor.draft.as_mut().unwrap().statement =
                        "Reviewed statement from my draft".into();
                    editor.begin_preview().unwrap();
                    let draft = editor.draft.as_ref().unwrap();
                    let reviewed = draft.materialize(locale).unwrap();
                    let original_revision = draft.revision.clone();
                    editor.observe(
                        editor::PREVIEW,
                        &json!({"success":true,"exit_code":0,"report":{
                            "success":true,"preview":true,"project_id":editor.project_id,
                            "preview_digest":"a".repeat(64),"writable_mode":true,
                            "records":[{"record":reviewed,"expected_revision":original_revision}]
                        }}),
                    );
                    assert!(editor.apply_fields(false).is_some());
                    editor.observe(
                        editor::SAVE,
                        &json!({"success":false,"exit_code":1,"report":{
                            "success":false,"error":"RepoPlanConflictError"
                        }}),
                    );
                    assert!(editor.recovery_ready());
                    assert!(editor.conflict_write_was_rejected());
                }

                let pre_readback = rendered_text(&frame(&mut app));
                assert!(pre_readback.contains("Reviewed statement from my draft"));
                assert!(pre_readback.contains("Keep source evidence with every decision"));
                assert!(pre_readback.contains(translations::text(locale, "Your reviewed draft")));
                assert!(!pre_readback.contains(translations::text(locale, "Review changes")));
                assert_eq!(
                    pre_readback
                        .matches(translations::text(locale, "Refresh catalog"))
                        .count(),
                    1,
                    "definite conflict should offer one catalog refresh before readback"
                );

                {
                    let editor = &mut app.knowledge_workflow.editor;
                    let mut current = editor.records[0]["record"].clone();
                    current["payload"]["statement"] =
                        json!("Another author's current statement");
                    editor.observe(
                        "Knowledge catalog",
                        &json!({"success":true,"exit_code":0,"report":{
                            "project_id":editor.project_id,"mode":"shared","complete":true,
                            "records":[{"record":current,"revision":"b".repeat(64)}]
                        }}),
                    );
                    assert!(editor.recovery_ready());
                    assert!(editor.has_verified_conflict_readback());
                    assert!(!editor.can_start_conflict_draft());
                }

                let output = frame(&mut app);
                let visible = rendered_text(&output);
                assert!(visible.contains(translations::text(
                    locale,
                    "The write was explicitly rejected because the revision changed. Your draft and original revision remain unchanged; nothing was saved or merged."
                )), "missing plain conflict explanation at {width}px: {visible}");
                assert!(visible.contains(translations::text(
                    locale,
                    "Current revision in the catalog"
                )));
                assert!(visible.contains(translations::text(locale, "Your reviewed draft")));
                assert!(visible.contains("Another author's current statement"));
                assert!(visible.contains(translations::text(
                    locale,
                    "Select the fields to keep from your draft. Other fields will use the current catalog values."
                )));
                assert!(visible.contains("Reviewed statement from my draft"));
                assert!(!visible.contains("RepoPlanConflictError"));
                assert_eq!(
                    visible
                        .matches(translations::text(locale, "Refresh catalog"))
                        .count(),
                    1,
                    "definite conflict should offer one catalog refresh after readback"
                );
                app.knowledge_workflow.editor.discard_review();
            }
        }
    }

    #[test]
    fn knowledge_catalog_shows_loading_only_for_its_current_scope() {
        let mut app = Desktop::new();
        app.repo = "/example".into();
        let (_sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "operator_catalog:{}".into(),
            conflict_scope: app.repo.clone(),
            label: "Operator catalog".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        let ctx = egui::Context::default();
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                app.knowledge(ui, &ctx)
            })
        };
        let loading = rendered_text(&frame(&mut app));
        assert!(loading.contains("Loading knowledge actions…"));
        assert!(!loading.contains("Load knowledge actions"));
        assert!(!loading.contains("not available in the loaded Hub operator catalog"));

        app.scope_id += 1;
        let idle = rendered_text(&frame(&mut app));
        assert!(idle.contains("Load knowledge actions"));
        assert!(!idle.contains("Loading knowledge actions…"));
        assert!(!idle.contains("not available in the loaded Hub operator catalog"));
        assert!(idle.find("Load knowledge actions").unwrap() < idle.find("Run search").unwrap());
    }

    #[test]
    fn known_knowledge_enums_have_ui_copy_and_unknown_values_stay_raw() {
        for (group, raw, expected) in [
            (KnowledgeEnum::RecordKind, "requirement", "Requirement"),
            (KnowledgeEnum::RecordKind, "process", "Process"),
            (KnowledgeEnum::RecordKind, "entity", "Entity"),
            (KnowledgeEnum::RecordKind, "feature", "Feature"),
            (KnowledgeEnum::RecordKind, "business_rule", "Business rule"),
            (KnowledgeEnum::RecordKind, "observation", "Observation"),
            (KnowledgeEnum::RecordKind, "integration", "Integration"),
            (KnowledgeEnum::RecordKind, "glossary", "Glossary term"),
            (KnowledgeEnum::RecordKind, "runbook", "Runbook"),
            (KnowledgeEnum::RecordKind, "finding", "Finding"),
            (KnowledgeEnum::RecordKind, "review", "Review record"),
            (KnowledgeEnum::RecordKind, "handoff", "Task handoff"),
            (KnowledgeEnum::RecordKind, "task", "Task record"),
            (KnowledgeEnum::RecordKind, "memory", "Memory record"),
            (KnowledgeEnum::RecordKind, "incident", "Incident record"),
            (KnowledgeEnum::RecordKind, "question", "Question record"),
            (KnowledgeEnum::Layer, "intended", "Intended behavior"),
            (KnowledgeEnum::Layer, "observed", "Observed behavior"),
            (KnowledgeEnum::Layer, "interpretation", "Interpretation"),
            (KnowledgeEnum::Freshness, "fresh", "Fresh"),
            (KnowledgeEnum::Freshness, "stale", "Stale"),
            (KnowledgeEnum::Freshness, "unknown", "Unknown"),
            (
                KnowledgeEnum::Freshness,
                "matching_sources",
                "Matching sources",
            ),
            (KnowledgeEnum::EditorMode, "shared", "Shared"),
            (KnowledgeEnum::EditorMode, "review_only", "Review only"),
            (KnowledgeEnum::EditorMode, "read_only", "Read only"),
        ] {
            assert_eq!(knowledge_enum_copy(group, raw), Some(expected));
        }
        assert_eq!(
            knowledge_enum_label(
                crate::settings::Locale::Czech,
                KnowledgeEnum::RecordKind,
                "business_rule"
            ),
            "Obchodní pravidlo"
        );
        assert_eq!(
            knowledge_enum_label(
                crate::settings::Locale::English,
                KnowledgeEnum::EditorMode,
                "review_only"
            ),
            "Review only"
        );
        for group in [
            KnowledgeEnum::RecordKind,
            KnowledgeEnum::Layer,
            KnowledgeEnum::Freshness,
            KnowledgeEnum::EditorMode,
        ] {
            assert_eq!(knowledge_enum_copy(group, "future_value"), None);
            assert_eq!(
                knowledge_enum_label(crate::settings::Locale::Czech, group, "future_value"),
                "future_value"
            );
        }
        assert_eq!(
            knowledge_enum_tooltip(crate::settings::Locale::Czech, "future_value"),
            "Uložená hodnota: future_value"
        );
    }

    fn browse_fixture() -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-knowledge-layout-fixture".into();
        app.installation_open = false;
        app.repo = "/fixture-repository".into();
        (app.page, app.view) = view_destination("Knowledge").unwrap();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.operator_catalog = KNOWLEDGE_OPERATIONS
            .iter()
            .map(|name| json!({"name":name}))
            .collect();
        let project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb";
        let records: Vec<_> = [("first", "a"), ("second", "b")].into_iter().map(|(id, revision)| json!({
            "revision":revision.repeat(64), "freshness":"fresh", "record":{
                "schema_version":1,"project_id":project,"id":id,"kind":"requirement",
                "payload":{"title":"Keep source evidence with every decision", "statement":"Review the declaration and its source before changing the implementation.", "layer":"intended"},
                "provenance":{"origin_kind":"manual"},"evidence":[],"relations":[]
            }
        })).collect();
        app.knowledge_workflow.editor.observe("Knowledge catalog", &json!({
            "success":true,"exit_code":0,"report":{"project_id":project,"mode":"shared","complete":true,"records":records}
        }));
        app
    }

    #[test]
    fn duplicate_knowledge_titles_show_record_ids_without_expanding_unique_rows() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            let records = &mut app.knowledge_workflow.editor.records;
            records[0]["record"]["id"] = json!("duplicate-id-a");
            records[0]["record"]["payload"]["title"] = json!("Repeated title");
            records[0]["revision"] = json!("a".repeat(64));
            records[1]["record"]["id"] = json!("duplicate-id-b");
            records[1]["record"]["payload"]["title"] = json!("Repeated title");
            records[1]["revision"] = json!("b".repeat(64));

            let mut untitled_a = records[0].clone();
            untitled_a["record"]["id"] = json!("untitled-id-a");
            untitled_a["record"]["payload"]
                .as_object_mut()
                .unwrap()
                .remove("title");
            untitled_a["revision"] = json!("c".repeat(64));
            let mut untitled_b = untitled_a.clone();
            untitled_b["record"]["id"] = json!("untitled-id-b");
            untitled_b["revision"] = json!("d".repeat(64));
            let mut unique = untitled_a.clone();
            unique["record"]["id"] = json!("unique-id-hidden");
            unique["record"]["payload"]["title"] = json!("One unique title");
            unique["revision"] = json!("e".repeat(64));
            records.extend([untitled_a, untitled_b, unique]);
            let search_records = records.clone();
            app.knowledge_workflow.search_result = Some(json!({
                "complete":true,
                "records":search_records
            }));

            for width in [390.0, 800.0] {
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 1200.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.knowledge_catalog_results(ui),
                );
                let visible = rendered_text(&output);
                for id in [
                    "duplicate-id-a",
                    "duplicate-id-b",
                    "untitled-id-a",
                    "untitled-id-b",
                ] {
                    assert!(visible.contains(id), "missing {id} at {width}px: {visible}");
                }
                assert!(visible.contains(translations::text(locale, "Untitled declaration")));
                assert!(!visible.contains("unique-id-hidden"));
                let tree = output.platform_output.accesskit_update.unwrap();
                assert_eq!(
                    tree.nodes
                        .iter()
                        .filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(translations::text(locale, "Edit this declaration"))
                        })
                        .count(),
                    3,
                    "only the three titled records are editable at {width}px"
                );
            }
        }
    }

    #[test]
    fn selected_project_missing_has_one_recovery_action_in_knowledge() {
        let mut app = browse_fixture();
        app.repo = "/nonexistent-knowledge-ui-test-root".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.response_error = Some(crate::feedback::Failure::new(
            "Knowledge catalog",
            "[WinError 3] The system cannot find the path specified: '/nonexistent-knowledge-ui-test-root'",
        ));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge(ui, &ctx),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .flat_map(|(_, node)| [node.label(), node.value()])
            .flatten()
            .collect();
        assert!(labels.contains(&"Selected project unavailable"));
        assert!(labels.contains(&"Select another project"));
        assert!(labels.contains(&"Error details"));
        assert!(!labels.contains(&"Browse all"));
    }

    #[test]
    fn uninitialized_knowledge_catalog_has_localized_recovery_without_raw_error() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.editor.loaded = false;
            app.knowledge_workflow.editor.draft = None;
            app.knowledge_workflow.editor.notice =
                Some("FileNotFoundError: catalog not found".into());
            let context = egui::Context::default();
            context.enable_accesskit();
            theme::install(&context);

            let output = editor_frame(&mut app, &context, vec![]);
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(
                locale,
                "The knowledge catalog is not available. Initialize knowledge for this project, then load it again.",
            )));
            assert!(visible.contains(translations::text(locale, "Open initialization form")));
            assert!(visible.contains(translations::text(locale, "Technical details")));
            assert!(!visible.contains("FileNotFoundError"));

            click_editor_control(
                &mut app,
                &context,
                translations::text(locale, "Open initialization form"),
            );
            assert!(app.knowledge_workflow.section == Section::Advanced);
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn selected_project_missing_renders_one_human_card_while_other_errors_stay_visible() {
        for (detail, expected) in [
            (
                "[WinError 3] The system cannot find the path specified: '/nonexistent-knowledge-ui-test-root'",
                "Selected project unavailable",
            ),
            (
                "[WinError 5] Access is denied: '/nonexistent-knowledge-ui-test-root'",
                "Request failed",
            ),
        ] {
            let mut app = browse_fixture();
            app.repo = "/nonexistent-knowledge-ui-test-root".into();
            app.knowledge_workflow
                .ensure_scope(app.scope_id, &app.repo);
            app.response_error = Some(crate::feedback::Failure::new("Knowledge catalog", detail));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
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
            let update = output.platform_output.accesskit_update.unwrap();
            let text: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            if expected == "Selected project unavailable" {
                assert!(text.contains(&expected));
                assert!(!text.contains(&"Request failed"));
                let action_count = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some("Select another project")
                    })
                    .count();
                assert_eq!(action_count, 1);
            } else {
                assert!(text.contains(&expected));
            }
        }
    }

    #[test]
    fn knowledge_record_preview_status_copy_uses_czech_locale() {
        let mut app = browse_fixture();
        app.locale = crate::settings::Locale::Czech;
        app.knowledge_workflow.section = Section::Records;
        app.knowledge_workflow.editor.preview = Some(editor::Preview {
            digest: "a".repeat(64),
            record: json!({"payload":{"title":"Ukázkový záznam","statement":"Ukázkové tvrzení"}}),
            revision: String::new(),
            writable: false,
        });
        let context = egui::Context::default();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1100.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge(ui, &context),
        );
        let text = rendered_text(&output);

        assert!(text.contains("V tomto repozitáři vytvoří novou deklaraci."));
        assert!(text
            .contains("Znalostní báze repozitáře je pouze pro čtení. Tento náhled nelze uložit."));
        assert!(!text.contains("Creates a new declaration in this repository."));
        assert!(!text.contains("Repository knowledge is read only."));
    }

    #[test]
    fn browse_keeps_search_and_first_statement_visible_in_the_compact_window() {
        for (size, compact_sections) in [
            (egui::vec2(390.0, 700.0), true),
            (egui::vec2(530.0, 700.0), true),
            (egui::vec2(800.0, 500.0), true),
            (egui::vec2(1200.0, 559.0), true),
            (egui::vec2(1200.0, 560.0), false),
            (egui::vec2(1200.0, 760.0), false),
        ] {
            let mut app = browse_fixture();
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.as_ref().unwrap();
            let mut required_labels = vec!["Run search", "Browse all", "Search options"];
            let compact_section_bounds = if compact_sections {
                let selected_label = translations::text(app.locale, "Search");
                let section_bounds = rendered_text_bounds(&output, selected_label)
                    .unwrap_or_else(|| panic!("Missing compact Knowledge section selector"));
                assert!(
                    section_bounds.min.x >= 0.0
                        && section_bounds.max.x <= size.x
                        && section_bounds.max.y <= size.y,
                    "Knowledge section: {section_bounds:?}"
                );
                Some(section_bounds)
            } else {
                required_labels.extend([
                    "Search",
                    "Editor",
                    "Task handoffs",
                    "Advanced",
                ]);
                None
            };
            for label in required_labels {
                let bounds = tree
                    .nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {label}"));
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= size.x as f64 && bounds.y1 <= size.y as f64,
                    "{label}: {bounds:?}"
                );
            }
            let button_bounds = |label| {
                tree.nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {label}"))
            };
            let search_bounds = button_bounds("Run search");
            let browse_bounds = button_bounds("Browse all");
            let options_bounds = button_bounds(translations::text(app.locale, "Search options"));
            let source_bounds = button_bounds(translations::text(app.locale, "Declarations"));
            if size.x < 520.0 {
                assert!(
                    browse_bounds.x1 - browse_bounds.x0 >= 64.0,
                    "Browse all label must not collapse to a narrow strip: {browse_bounds:?}"
                );
            }
            assert!(
                browse_bounds.y1 <= search_bounds.y0
                    && options_bounds.y1 <= search_bounds.y0
                    && source_bounds.y1 <= search_bounds.y0,
                "Source, Browse all and Search options must precede query/Search: source={source_bounds:?}, browse={browse_bounds:?}, options={options_bounds:?}, search={search_bounds:?}"
            );
            if size.x >= 520.0 {
                let center_y = |bounds: egui::accesskit::Rect| (bounds.y0 + bounds.y1) * 0.5;
                assert!(
                    (center_y(source_bounds) - center_y(browse_bounds)).abs() <= 4.0
                        && (center_y(browse_bounds) - center_y(options_bounds)).abs() <= 4.0,
                    "Source and action groups should share the row when available width fits: source={source_bounds:?}, browse={browse_bounds:?}, options={options_bounds:?}"
                );
            } else {
                assert!(
                    browse_bounds.y0 >= source_bounds.y1,
                    "Action group should wrap as a unit below source group: source={source_bounds:?}, browse={browse_bounds:?}"
                );
            }
            let statement =
                "Review the declaration and its source before changing the implementation.";
            let statement_layouts: Vec<_> = output
                .shapes
                .iter()
                .filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) if text.galley.text() == statement => Some((
                        text.galley.rect.translate(text.pos.to_vec2()),
                        shape.clip_rect,
                    )),
                    _ => None,
                })
                .collect();
            let visible = statement_layouts
                .iter()
                .any(|(text, clip)| clip.contains_rect(*text));
            assert!(
                visible,
                "The first statement must be painted inside its clip at {size:?}: {statement_layouts:?}"
            );
            if let Some(bounds) = compact_section_bounds {
                let position = bounds.center();
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed: true,
                            modifiers: egui::Modifiers::NONE,
                        },
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed: false,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
                let menu = frame(&mut app, vec![]);
                let menu_text = rendered_text(&menu);
                for section in ["Search", "Chat", "Editor", "Task handoffs", "Advanced"] {
                    assert!(menu_text.contains(section), "Missing visible compact section option {section}: {menu_text}");
                }
            }
            assert!(!rendered_text(&output).contains("Base revision"));
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn czech_knowledge_actions_keep_full_labels_at_125_percent_zoom() {
        let mut app = browse_fixture();
        app.locale = crate::settings::Locale::Czech;
        let ctx = egui::Context::default();
        ctx.set_zoom_factor(1.25);
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(530.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge_search(ui, &ctx),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = |label| {
            tree.nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        let browse = bounds("Procházet vše");
        let options = bounds("Možnosti hledání");
        assert!(browse.x1 - browse.x0 >= 90.0, "{browse:?}");
        assert!(options.x1 - options.x0 >= 100.0, "{options:?}");
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn knowledge_source_switch_localizes_and_preserves_query_without_searching() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_query = "preview mesh".into();
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(390.0, 700.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app, vec![]);
            let closed = frame(&mut app, vec![]);
            let item = app.knowledge_workflow.editor.records[0].clone();
            app.knowledge_workflow.editor.remember_search_result(
                &item,
                &app.knowledge_query,
                app.knowledge_limit,
            );
            app.knowledge_workflow.editor.arm_search_return_focus();
            assert!(app
                .knowledge_workflow
                .editor
                .pending_search_return_target("preview mesh", app.knowledge_limit)
                .is_some(), "fixture must arm an exact declaration return target before switching sources");
            let label = translations::text(locale, "Knowledge section");
            let closed_tree = closed.platform_output.accesskit_update.as_ref().unwrap();
            assert!(closed_tree.nodes.iter().any(|(_, node)| {
                node.label() == Some(label) || node.value() == Some(label)
            }), "Missing localized section selector: {label}");
            let indexed_label = translations::text(locale, "Indexed files");
            let indexed = rendered_text_bounds(&closed, indexed_label)
                .expect("Visible localized Indexed files source option bounds");
            let indexed_pos = indexed.center();
            let _ = frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(indexed_pos),
                    egui::Event::PointerButton {
                        pos: indexed_pos,
                        button: egui::PointerButton::Primary,
                        pressed: true,
                        modifiers: egui::Modifiers::NONE,
                    },
                    egui::Event::PointerButton {
                        pos: indexed_pos,
                        button: egui::PointerButton::Primary,
                        pressed: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
            let selected = frame(&mut app, vec![]);
            assert!(app.knowledge_workflow.section == Section::Explore);
            assert!(ctx.data(|data| {
                data.get_temp::<bool>(knowledge_search_source_id(app.scope_id)) == Some(true)
            }));
            assert_eq!(app.knowledge_query, "preview mesh");
            assert!(app
                .knowledge_workflow
                .editor
                .pending_search_return_target("preview mesh", app.knowledge_limit)
                .is_some(), "switching search source must preserve return focus");
            assert!(app.operations.is_empty() && app.pending.is_none());
            let visible = rendered_text(&selected);
            assert!(visible.contains(translations::text(locale, "Run search")));
            assert!(!visible.contains(translations::text(locale, "Browse all")));
            assert!(!visible.contains(translations::text(locale, "Repository declarations")));
        }
    }

    #[test]
    fn source_business_candidates_are_labeled_for_review() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let draft = json!({
                "status":"source_candidates", "generation_method":"source_candidates",
                "freshness":"matching_sources", "synthesis_pending":true,
                "source_scan":{"status":"pending", "scanned_files":16},
                "coverage":{"source_files":1,"files_with_business_evidence":1},
                "rules":[{"statement":"Payment is required.","evidence_ids":["e1"]}],
                "processes":[], "evidence":[{"id":"e1","source_kind":"python_guard",
                    "statement":"Payment is required.","source":{"path":"order.py",
                    "content_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "start_line":1,"end_line":2,"quote":"if not paid: reject()"}}]
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            let visible = rendered_text(&output);
            assert!(visible.contains(translations::text(locale, "These candidates come from source observations and need domain review.")));
            assert!(visible.contains(translations::text(locale, "Source rule candidate")));
            assert!(visible.contains(translations::text(locale, "Source publication scan is running.")));
            assert!(visible.contains(&translations::text(locale, "Indexed paths scanned: {count}").replace("{count}", "16")));
            assert_eq!(visible.matches("Payment is required.").count(), 1);
        }
    }

    #[test]
    fn business_logic_progress_shows_partial_file_and_unknown_counters_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let context = egui::Context::default();
            theme::install(&context);
            let mut draft = json!({
                "status":"source_candidates","generation_method":"source_candidates",
                "freshness":"matching_sources",
                "source_scan":{"status":"pending","scanned_files":0,"current_file_observations_processed":32},
                "page_scan":{"status":"disabled"},
                "coverage":{"source_files":10,"files_with_business_evidence":0},
                "rules":[],"processes":[],"entities":[],"relationships":[],"evidence":[]
            });
            let render = |app: &mut Desktop, draft: &Value| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(1000.0, 1000.0),
                        )),
                        ..Default::default()
                    },
                    |ui| project_business_logic_draft(app, ui, &context, draft),
                )
            };
            let count = |key: &'static str, value: &str| translations::text(locale, key).replace("{count}", value);
            let shown = rendered_text(&render(&mut app, &draft));
            assert!(shown.contains(&count("Indexed paths scanned: {count}", "0")));
            assert!(shown.contains(&count("Current file observations processed: {count}", "32")));
            assert!(shown.contains(translations::text(locale, "Source synthesis is disabled in preprocessing settings.")));
            let counters = translations::text(locale, "Source files processed: {count}; generated drafts: {generated}; failed: {failed}");
            let zero = counters.replace("{count}", "0").replace("{generated}", "0").replace("{failed}", "0");
            assert!(!shown.contains(&zero));
            draft["source_scan"] = json!({"status":"partial","scanned_files":1});
            draft["page_scan"] = json!({"status":"disabled","processed_files":0,"generated_pages":0,"failed_pages":0});
            let shown = rendered_text(&render(&mut app, &draft));
            assert!(shown.contains(&zero));
            assert!(shown.contains(translations::text(locale, "Source publication scan was partial.")));
            assert!(!shown.contains(&count("Current file observations processed: {count}", "32")));
            draft["source_scan"] = json!({"status":"unknown"});
            draft["page_scan"] = json!({"status":"future","processed_files":2,"generated_pages":null,"failed_pages":"0"});
            draft["coverage"] = json!({});
            let shown = rendered_text(&render(&mut app, &draft));
            let unknown = translations::text(locale, "Unknown");
            assert!(shown.contains(&count("Indexed paths scanned: {count}", unknown)));
            assert!(shown.contains(&counters.replace("{count}", "2").replace("{generated}", unknown).replace("{failed}", unknown)));
            assert!(shown.contains(&translations::text(locale, "Evidence coverage: {covered} of {total} source files")
                .replace("{covered}", unknown).replace("{total}", unknown)));
            assert!(shown.contains(translations::text(locale, "Source publication scan status is unknown.")));
            assert!(shown.contains(translations::text(locale, "Source synthesis scan status is unknown.")));
        }
    }

    #[test]
    fn business_logic_php_static_references_render_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let source = r"Calls.php:App\Controller\OrdersController::approve";
            let target = r"Rules.php:App\Service\Eligibility::check";
            let draft = json!({
                "status":"source_candidates", "generation_method":"source_candidates",
                "epistemic_class":"source_observation",
                "php_graph":{"scanned_files":2,"unparsed_files":0},
                "relationships":[{"source_entity":source,"target_entity":target,
                    "statement":"Explicit static source reference; verify runtime and business meaning.",
                    "source_candidate":true,"evidence_ids":["PHP1"]}],
                "evidence":[{"id":"PHP1","source":{"path":"Calls.php","start_line":6,"end_line":6,
                    "content_digest":"a".repeat(64),"quote":"Policy::check($order);"}}]
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(),
                |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            let visible = rendered_text(&output);
            assert!(visible.contains(&format!("{source} → {target}")));
            assert!(visible.contains(&translations::text(locale, "PHP files checked: {count}").replace("{count}", "2")));
            assert!(visible.contains(translations::text(locale,
                "PHP static references are source observations, not verified runtime calls.")));

            for (status, message) in [
                ("scan_limit", "PHP static-reference scan reached its limit; no partial links are shown."),
                ("source_incomplete", "PHP static references require all indexed PHP sources to be parsed. Check syntax and parser availability."),
                ("parser_unavailable", "PHP static references require all indexed PHP sources to be parsed. Check syntax and parser availability."),
                ("unsupported_line_endings", "PHP source line endings cannot be cited reliably. Use LF or CRLF and refresh."),
                ("source_unavailable", "PHP static references could not verify all indexed PHP sources. Check preprocessing and refresh."),
            ] {
                let unavailable = json!({"status":status,"generation_method":"php_graph_unavailable"});
                let ctx = egui::Context::default();
                theme::install(&ctx);
                let output = crate::run_ui_frame(&ctx, egui::RawInput::default(),
                    |ui| project_business_logic_draft(&mut app, ui, &ctx, &unavailable));
                let visible = rendered_text(&output);
                assert!(visible.contains(translations::text(locale, message)));
                assert!(!visible.contains(source));
            }
        }
    }

    #[test]
    fn business_logic_csharp_calls_render_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let draft = json!({
                "status":"source_candidates", "generation_method":"source_candidates",
                "csharp_graph":{"scanned_files":2,"unparsed_files":1},
                "relationships":[{"source_entity":"Orders.cs:Orders.Create","target_entity":"Rules.cs:Rules.Valid",
                    "statement":"Create directly calls static Rules.Valid.","evidence_ids":["CS1"]}],
                "evidence":[{"id":"CS1","source":{"path":"Orders.cs","start_line":1,"end_line":1,
                    "content_digest":"a".repeat(64),"quote":"public bool Create() => Rules.Valid();"}}]
            });
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(),
                |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            let visible = rendered_text(&output);
            assert!(visible.contains("Orders.cs:Orders.Create → Rules.cs:Rules.Valid"));
            assert!(visible.contains(&translations::text(locale, "C# files checked: {count}").replace("{count}", "2")));
            assert!(visible.contains(&translations::text(locale,
                "C# files with syntax errors skipped: {count}").replace("{count}", "1")));
        }
    }

    #[test]
    fn business_logic_module_calls_render_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let draft = json!({
                "status":"source_candidates", "generation_method":"source_candidates",
                "javascript_graph":{"scanned_files":2,"unparsed_files":1},
                "relationships":[{"source_entity":"orders.ts:create","target_entity":"rules.ts:valid",
                    "statement":"create directly calls imported valid.","evidence_ids":["JS1"]}],
                "evidence":[{"id":"JS1","source":{"path":"orders.ts","start_line":1,"end_line":1,
                    "content_digest":"a".repeat(64),"quote":"function create() {}"}}]
            });
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(),
                |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            let visible = rendered_text(&output);
            assert!(visible.contains("orders.ts:create → rules.ts:valid"));
            assert!(visible.contains(&translations::text(locale, "JavaScript/TypeScript files checked: {count}")
                .replace("{count}", "2")));
            assert!(visible.contains(&translations::text(locale,
                "JavaScript/TypeScript files with syntax errors skipped: {count}").replace("{count}", "1")));
        }
    }

    #[test]
    fn business_logic_python_calls_render_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let draft = json!({
                "status":"source_candidates", "generation_method":"source_candidates",
                "python_graph":{"scanned_files":2,"unparsed_files":1},
                "relationships":[{"source_entity":"orders:create","target_entity":"rules:eligible",
                    "statement":"create directly calls imported eligible.","evidence_ids":["PY1","PY2"]}],
                "evidence":[
                    {"id":"PY1","source":{"path":"orders.py","start_line":1,"end_line":1,
                        "content_digest":"a".repeat(64),"quote":"def create():"}},
                    {"id":"PY2","source":{"path":"rules.py","start_line":1,"end_line":1,
                        "content_digest":"b".repeat(64),"quote":"def eligible():"}}
                ]
            });
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(),
                |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            let visible = rendered_text(&output);
            assert!(visible.contains("orders:create → rules:eligible"));
            assert!(visible.contains("orders.py"));
            assert!(visible.contains(&translations::text(locale, "Python files checked: {count}").replace("{count}", "2")));
            assert!(visible.contains(&translations::text(locale,
                "Python files with syntax errors skipped: {count}").replace("{count}", "1")));
        }
    }

    #[test]
    fn business_logic_sql_graph_renders_citations_and_limits_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let draft = json!({
                "status":"source_candidates", "generation_method":"source_candidates",
                "sql_graph":{"scanned_files":3},
                "relationships":[{"source_entity":"orders","target_entity":"customers",
                    "statement":"Declared SQL foreign key.","evidence_ids":["SQL1","SQL2"]}],
                "evidence":[
                    {"id":"SQL1","source":{"path":"orders.sql","start_line":1,"end_line":2,
                        "content_digest":"a".repeat(64),"quote":"REFERENCES customers"}},
                    {"id":"SQL2","source":{"path":"customers.sql","start_line":1,"end_line":1,
                        "content_digest":"b".repeat(64),"quote":"CREATE TABLE customers"}}
                ]
            });
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            let visible = rendered_text(&output);
            assert!(visible.contains("orders → customers"));
            assert!(visible.contains("orders.sql"));
            assert!(visible.contains(&translations::text(locale, "SQL files checked: {count}").replace("{count}", "3")));
            let limited = json!({"status":"scan_limit","generation_method":"sql_graph_unavailable"});
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(),
                |ui| project_business_logic_draft(&mut app, ui, &ctx, &limited));
            assert!(rendered_text(&output).contains(translations::text(locale,
                "The SQL graph exceeded its scan limit. Export the project report for broader coverage.")));
        }
    }

    #[test]
    fn business_source_failure_codes_render_specific_messages_in_both_locales() {
        for (locale, code, expected) in [
            (crate::settings::Locale::English, "source_unavailable", "A source file is unavailable or outside the project root. Check project access and refresh."),
            (crate::settings::Locale::Czech, "source_unavailable", "Zdrojový soubor není dostupný nebo leží mimo kořen projektu. Zkontrolujte přístup a obnovte sken."),
            (crate::settings::Locale::English, "source_changed", "A source file changed after indexing. Refresh the project scan."),
            (crate::settings::Locale::Czech, "source_changed", "Zdrojový soubor se od indexování změnil. Obnovte sken projektu."),
            (crate::settings::Locale::English, "source_read_error", "A source file could not be read. Check file access and refresh."),
            (crate::settings::Locale::Czech, "source_read_error", "Zdrojový soubor se nepodařilo přečíst. Zkontrolujte přístup a obnovte sken."),
            (crate::settings::Locale::English, "writer_unavailable", "Business records could not be saved for this source. Refresh to retry."),
            (crate::settings::Locale::Czech, "writer_unavailable", "Obchodní záznamy pro tento zdroj se nepodařilo uložit. Obnovte sken a zkuste to znovu."),
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            let draft = json!({
                "status": "source_candidates", "generation_method": "source_candidates",
                "freshness": "matching_sources", "synthesis_pending": false,
                "source_scan": {"status": "publication_unavailable", "last_failure_code": code,
                    "scanned_files": 1, "skipped_files": 0, "limited_files": 0},
                "coverage": {}, "rules": [], "processes": [], "evidence": []
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| project_business_logic_draft(&mut app, ui, &ctx, &draft));
            assert!(rendered_text(&output).contains(expected), "missing localized failure message: {expected}");
        }
    }

    #[test]
    fn business_logic_draft_reports_omitted_process_flow_graphs_in_both_locales() {
        for (locale, expected) in [
            (crate::settings::Locale::English, "Decision paths without process-flow graphs: 2."),
            (crate::settings::Locale::Czech, "Rozhodovací větve bez diagramu průběhu procesu: 2."),
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            let draft = json!({
                "status": "evidence_only", "freshness": "matching_sources",
                "coverage": {"decision_paths_without_process_flow": 2, "truncated": true},
                "claim_page": {"kind": "observations", "count": 0}, "evidence": []
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let frame_ctx = ctx.clone();
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| project_business_logic_draft(&mut app, ui, &frame_ctx, &draft));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(expected), "missing localized warning: {expected}");
            assert!(!rendered.contains(translations::text(locale, "Evidence collection reached its candidate limit.")));
        }
        assert_eq!(business_logic_omission_warning(crate::settings::Locale::English, 0), None);
    }

    #[test]
    fn business_logic_overview_without_a_draft_explains_the_next_step() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
          for (status, message) in [
            ("no_draft", "No generated business logic draft is available. Check project preprocessing status."),
            ("no_project_card", "No project card exists yet. Check project preprocessing status."),
            ("invalid_card", "The stored business logic could not be read. Check preprocessing diagnostics."),
            ("card_too_large", "The stored business logic could not be read. Check preprocessing diagnostics."),
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": true, "records": [], "query_mode": "business_logic_overview",
                "business_logic_status": status
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            assert!(rendered_text(&output).contains(translations::text(locale, message)));
          }
        }
    }

    #[test]
    fn business_search_paging_and_changed_results_are_visible_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            for changed in [false, true] {
                let mut app = browse_fixture();
                app.locale = locale;
                app.knowledge_workflow.search_result = Some(json!({
                    "complete": false, "records": [], "query_mode": "business_logic_overview",
                    "business_logic_search": if changed {
                        json!({"status": "search_changed", "matches": [], "restart_query": "business logic search paid orders"})
                    } else {
                        json!({"status": "available", "page_scan_status": "complete", "matches": [],
                            "next_query": "business logic search page 64"})
                    }
                }));
                let ctx = egui::Context::default();
                theme::install(&ctx);
                let output = crate::run_ui_frame(&ctx, egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                    ..Default::default()
                }, |ui| app.knowledge_catalog_results(ui));
                let rendered = rendered_text(&output);
                let label = if changed { "Restart business search" } else { "Next business search results" };
                assert!(rendered.contains(translations::text(locale, label)));
            }
        }
    }

    #[test]
    fn business_search_without_source_links_offers_browsing_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_search": {"status": "available", "page_scan_status": "complete",
                    "source_navigation": "unavailable", "matches": []}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale,
                "Source links are unavailable for this search. Browse sources to continue.")));
            assert!(rendered.contains(translations::text(locale, "Browse business logic sources")));
        }
    }

    #[test]
    fn business_logic_search_shows_partial_coverage_and_source_paths() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_search": {"status": "available", "page_scan_status": "partial",
                    "matches": [{"path": "src/orders.py", "source_query": "business logic source page 3",
                        "business_logic": {}}]}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale, "Search coverage is incomplete. Some source drafts may be missing or stale.")));
            assert!(rendered.contains("src/orders.py"));
            assert!(rendered.contains(translations::text(locale, "Open matching source")));
        }
    }

    #[test]
    fn scenario_step_matches_show_sources_and_unverified_status() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_source_page": {"page": 0, "total_files": 2, "path": "shipping.feature",
                    "scenario_links": {"status": "available", "next_query": "business logic scenario links 0 1 0",
                        "links": [{"scenario_step": {"path": "shipping.feature", "line": 3},
                            "definition": {"path": "steps.py", "line": 4, "symbol": "label", "quote": "then('label')"}}]}}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale, "Static scenario step matches. Test execution is unverified.")));
            assert!(rendered.contains("steps.py:4"));
            assert!(rendered.contains(translations::text(locale, "Next step definitions")));
        }
    }

    #[test]
    fn business_logic_source_page_shows_navigation_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_source_page": {"page": 1, "total_files": 3,
                    "path": "src/order.py", "next_page": 2, "catalog_revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            for label in ["Previous source file", "Next source file",
                "This source file has no current business logic evidence."] {
                assert!(rendered.contains(translations::text(locale, label)));
            }
        }
    }

    #[test]
    fn business_logic_draft_pages_show_citations_and_navigation_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_draft": {
                    "epistemic_class": "llm_draft", "freshness": "matching_sources",
                    "claim_page": {"offset": 1, "count": 1, "total": 3,
                        "revision": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"},
                    "previous_query": "business logic draft page 0 cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
                    "next_query": "business logic draft page 2 cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
                    "summary": "", "rules": [{"statement": "Paid orders can ship.", "evidence_ids": ["e1"]}],
                    "processes": [], "entities": [], "relationships": [],
                    "evidence": [{"id": "e1", "statement": "order.paid", "source": {"path": "src/order.py", "start_line": 4, "quote": "ship(order)"}}],
                    "coverage": {"files_with_business_evidence": 1, "source_files": 3}
                }
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            let count_label = translations::text(locale, "Business logic claims {shown}–{end} of {total}")
                .replace("{shown}", "2").replace("{end}", "2").replace("{total}", "3");
            assert!(rendered.contains(&count_label), "missing claim count: {rendered}");
            for label in ["Previous business logic claims", "Next business logic claims"] {
                assert!(rendered.contains(translations::text(locale, label)), "missing {label}: {rendered}");
            }
            assert!(rendered.contains("src/order.py:4"));
        }
    }

    #[test]
    fn unknown_graph_predecessor_offers_localized_restart_without_request() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            let rev = "d".repeat(64);
            app.knowledge_query = format!("business logic python calls page 6 {rev}");
            app.knowledge_workflow.search_result = Some(json!({
                "success":true,"complete":false,"records":[],"query_mode":"business_logic_overview",
                "business_logic_draft":{
                    "status":"source_candidates","generation_method":"source_candidates","epistemic_class":"source_observation",
                    "freshness":"matching_sources","python_graph":{"scanned_files":1},
                    "relationships":[],"evidence":[],
                    "claim_page":{"offset":6,"count":0,"total":8,"revision":rev},
                    "previous_query":format!("business logic python calls page 5 {rev}")
                }
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale,
                "Previous graph page was not verified in this view. Restart from the first graph page.")));
            assert!(rendered.contains(translations::text(locale, "Restart business logic claims")));
            assert!(!rendered.contains(translations::text(locale, "Previous business logic claims")));
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn changed_business_logic_draft_page_offers_restart_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_draft": {"status": "catalog_changed", "restart_query": "business logic"}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale,
                "The business logic draft changed. Restart browsing to load the current claims.")));
            assert!(rendered.contains(translations::text(locale, "Restart business logic claims")));
        }
    }

    #[test]
    fn business_logic_source_draft_change_offers_restart_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_source_page": {"status": "draft_changed", "page": 2,
                    "restart_query": "business logic source page 2"}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale,
                "The business logic draft changed. Restart browsing to load the current claims.")));
            assert!(rendered.contains(translations::text(locale, "Restart business logic claims")));
            assert!(!rendered.contains(translations::text(locale, "Next source file")));
        }
    }

    #[test]
    fn business_logic_source_page_changed_catalog_offers_restart_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_source_page": {"status": "catalog_changed", "page": 1,
                    "total_files": 4, "catalog_revision": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    "restart_query": "business logic source page 0"}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale,
                "Business logic sources changed while browsing. Restart from the first source.")));
            assert!(rendered.contains(translations::text(locale, "Restart source browsing")));
            assert!(!rendered.contains(translations::text(locale, "Next source file")));
        }
    }

    #[test]
    fn business_logic_source_page_renders_its_cited_draft_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.search_result = Some(json!({
                "complete": false, "records": [], "query_mode": "business_logic_overview",
                "business_logic_source_page": {"page": 1, "total_files": 3,
                    "path": "src/order.py", "next_page": 2,
                    "business_logic": {
                        "status": "generated_draft", "epistemic_class": "llm_draft",
                        "freshness": "matching_sources", "summary": "Paid orders can be shipped.",
                        "summary_evidence_ids": ["E1"], "rules": [], "processes": [],
                        "entities": [], "relationships": [],
                        "coverage": {"source_files": 1, "files_with_business_evidence": 1},
                        "evidence": [{"id": "E1", "source": {"path": "src/order.py",
                            "start_line": 1, "end_line": 2, "quote": "ship(order)"}}]
                    }}
            }));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            }, |ui| app.knowledge_catalog_results(ui));
            let rendered = rendered_text(&output);
            assert!(rendered.contains(translations::text(locale, "Generated business logic draft")));
            assert!(rendered.contains("Paid orders can be shipped."));
            assert!(!rendered.contains(translations::text(locale,
                "This source file has no current business logic evidence.")));
        }
    }

    #[test]
    fn chat_has_its_own_workspace_without_displacing_declarations() {
        let mut app = browse_fixture();
        app.locale = crate::settings::Locale::English;
        app.knowledge_workflow.chat_draft = "Unsent question".into();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        for section in [Section::Chat, Section::Explore] {
            app.knowledge_workflow.section = section;
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                app.knowledge(ui, &ctx);
            });
            let text = rendered_text(&output);
            assert_eq!(text.contains("Private project chat"), section == Section::Chat);
            assert_eq!(text.contains("Browse all"), section == Section::Explore);
            assert_eq!(app.knowledge_workflow.chat_draft, "Unsent question");
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn project_business_logic_shortcut_runs_the_overview_query() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_query = "previous search".into();
            assert_eq!(app.knowledge_limit, KNOWLEDGE_QUERY_MAX_RESULTS);
            app.operator_catalog = vec![json!({
                "name":"Knowledge query","requires_confirmation":true,"requires_root":true
            })];
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events| crate::run_ui_frame(
                &ctx, egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                    events, ..Default::default()
                }, |ui| app.render_ui(ui),
            );
            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.as_ref().unwrap();
            let bounds = tree.nodes.iter().find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(translations::text(locale, "Project business logic"))
            }).and_then(|(_, node)| node.bounds()).expect("business logic shortcut");
            let pos = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32, ((bounds.y0 + bounds.y1) / 2.0) as f32);
            for pressed in [true, false] {
                let _ = frame(&mut app, vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton { pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE },
                ]);
            }
            assert_eq!(app.knowledge_query, "business logic");
            let pending = app.pending.as_ref().expect("overview request");
            assert_eq!(pending.label, "Knowledge query");
            assert_eq!(pending.payload["args"]["fields"], json!({
                "query":"business logic", "limit":KNOWLEDGE_QUERY_MAX_RESULTS.to_string()
            }));
        }
    }

    #[test]
    fn knowledge_browse_availability_reason_is_accessible_without_duplicate_noise() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            for (action_unavailable, action_available, query, root_ready, reason) in [
                (
                    "Browse all",
                    vec!["Knowledge query"],
                    "",
                    true,
                    Some("This action is not available in the loaded Hub operator catalog."),
                ),
                (
                    "Run search",
                    vec!["Knowledge catalog"],
                    "exact query",
                    true,
                    Some("This action is not available in the loaded Hub operator catalog."),
                ),
                (
                    "Browse all",
                    vec![],
                    "exact query",
                    true,
                    Some("This action is not available in the loaded Hub operator catalog."),
                ),
                ("Browse all", vec![], "exact query", false, None),
                (
                    "Run search",
                    vec!["Knowledge catalog"],
                    "",
                    true,
                    None,
                ),
            ] {
                let mut app = browse_fixture();
                app.locale = locale;
                app.operator_catalog = action_available
                    .iter()
                    .map(|name| json!({"name":name}))
                    .collect();
                if app.operator_catalog.is_empty() {
                    // Empty means the operator catalog has not loaded at all;
                    // keep this fixture in the loaded-but-partial state.
                    app.operator_catalog
                        .push(json!({"name":"Unrelated operator action"}));
                }
                app.knowledge_query = query.to_owned();
                if !root_ready {
                    app.repo.clear();
                }
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let frame = |app: &mut Desktop, events| {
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
                let _ = frame(&mut app, vec![]);
                let output = frame(&mut app, vec![]);
                let tree = output.platform_output.accesskit_update.as_ref().unwrap();
                let count_text = |text: &str| {
                    tree.nodes
                        .iter()
                        .filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::Label
                                && node.value() == Some(text)
                        })
                        .count()
                };
                if !root_ready {
                    let recovery = match locale {
                        crate::settings::Locale::English => "Select registered project",
                        crate::settings::Locale::Czech => "Vybrat registrovaný projekt",
                    };
                    assert!(tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label().is_some_and(|label| label.starts_with(recovery))
                            && !node.is_disabled()
                    }), "expected enabled registered-project recovery action");
                    assert!(!tree.nodes.iter().any(|(_, node)| {
                        node.label() == Some(translations::text(locale, action_unavailable))
                    }));
                }
                if let Some(reason) = reason {
                    let translated_reason = translations::text(locale, reason);
                    assert_eq!(
                        count_text(translated_reason),
                        1,
                        "{locale:?}, {action_unavailable}, {action_available:?}: expected one accessible reason: {translated_reason}"
                    );
                    let reason_bounds = tree
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Label
                                && node.value() == Some(translated_reason)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .expect("Accessible action reason");
                    let action_label = translations::text(locale, action_unavailable);
                    let action_bounds = tree
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(action_label)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .expect("Unavailable action button");
                    let vertical_gap = if reason_bounds.y1 < action_bounds.y0 {
                        action_bounds.y0 - reason_bounds.y1
                    } else if action_bounds.y1 < reason_bounds.y0 {
                        reason_bounds.y0 - action_bounds.y1
                    } else {
                        0.0
                    };
                    assert!(
                        vertical_gap <= 48.0,
                        "{locale:?}, {action_unavailable}: reason must stay beside its action: reason={reason_bounds:?}, action={action_bounds:?}"
                    );
                } else {
                    assert_eq!(
                        count_text(translations::text(
                            locale,
                            "This action is not available in the loaded Hub operator catalog.",
                        )),
                        0
                    );
                }
                if root_ready {
                    let statement =
                        "Review the declaration and its source before changing the implementation.";
                    assert!(
                        output.shapes.iter().any(|shape| match &shape.shape {
                            egui::Shape::Text(text) if text.galley.text() == statement => {
                                shape
                                    .clip_rect
                                    .contains_rect(text.galley.rect.translate(text.pos.to_vec2()))
                            }
                            _ => false,
                        }),
                        "The first statement must remain visible with the available Browse control"
                    );
                }
                if root_ready {
                    let translated_button = translations::text(locale, action_unavailable);
                    let bounds = tree
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(translated_button)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .expect("Unavailable action button");
                    let pos = egui::pos2(
                        ((bounds.x0 + bounds.x1) / 2.0) as f32,
                        ((bounds.y0 + bounds.y1) / 2.0) as f32,
                    );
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
                }
                assert!(app.pending.is_none() && app.operations.is_empty());
            }
        }
    }

    #[test]
    fn knowledge_sources_disclosure_opens_with_keyboard() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let record = json!({"evidence":[{"path":"src/main.rs","start_line":7,"end_line":9}],
                                "relations":[]});
            let frame = |events| crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0))),
                    events, ..Default::default()
                },
                |ui| knowledge_sources(locale, ui, &record, Some("matching_sources")),
            );
            let key = |key, pressed| egui::Event::Key {
                key, physical_key: Some(key), pressed, repeat: false, modifiers: egui::Modifiers::NONE,
            };
            let _ = frame(vec![]);
            let _ = frame(vec![key(egui::Key::Tab, true)]);
            let _ = frame(vec![key(egui::Key::Tab, false)]);
            assert!(context.memory(|memory| memory.focused().is_some()));
            let _ = frame(vec![key(egui::Key::Enter, true)]);
            let opened = frame(vec![key(egui::Key::Enter, false)]);
            let tree = opened.platform_output.accesskit_update.as_ref().unwrap();
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.label() == Some("src/main.rs") || node.value() == Some("src/main.rs")
            }));
        }
    }

    #[test]
    fn knowledge_sources_expose_paths_and_unavailable_references_accessibly() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let record = json!({
                "evidence":[
                    {"path":"src/main.rs","start_line":7,"end_line":9},
                    {"start_line":20,"end_line":21}
                ],
                "relations":[]
            });
            let frame = |events| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 500.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| knowledge_sources(locale, ui, &record, Some("stale")),
                )
            };
            let collapsed = frame(vec![]);
            let tree = collapsed.platform_output.accesskit_update.as_ref().unwrap();
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label() == Some(translations::text(locale, "Sources and relationships"))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Sources and relationships disclosure");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ]);
            let opened = frame(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ]);
            let tree = opened.platform_output.accesskit_update.as_ref().unwrap();
            let line = translations::text(locale, "lines {start}–{end}")
                .replace("{start}", "7")
                .replace("{end}", "9");
            for expected in [
                "src/main.rs".to_owned(),
                line,
                translations::text(locale, "Source path unavailable").to_owned(),
            ] {
                assert!(
                    tree.nodes.iter().any(|(_, node)| {
                        node.label() == Some(expected.as_str())
                            || node.value() == Some(expected.as_str())
                    }),
                    "Missing accessible source detail: {expected}"
                );
            }
        }
    }

    #[test]
    fn browse_replaces_previous_hits_during_loading_and_after_failure() {
        let mut app = browse_fixture();
        let ctx = egui::Context::default();
        let frame = |app: &mut Desktop| {
            rendered_text(&crate::run_ui_frame(
                &ctx,
                egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui),
            ))
        };
        let mut hit = app.knowledge_workflow.editor.records[0].clone();
        hit["record"]["payload"]["title"] = json!("Previous search hit");
        let query = "Knowledge query";
        let catalog = "Knowledge catalog";
        let observe = |app: &mut Desktop, label: &str, body: Value| {
            app.knowledge_workflow
                .observe(app.scope_id, &app.repo, label, &body);
        };
        let search =
            |records: Vec<Value>| json!({"success":true,"complete":true,"records":records});
        observe(&mut app, query, search(vec![hit]));
        assert!(frame(&mut app).contains("Previous search hit"));

        for (operation, loading) in [
            (query, "Searching declarations…"),
            (catalog, "Loading declaration catalog…"),
        ] {
            let (_sender, receiver) = std::sync::mpsc::channel();
            app.operations.push(crate::RunningOperation {
                request_id: 1,
                scope_id: app.scope_id,
                key: operation.into(),
                conflict_scope: app.repo.clone(),
                label: operation.into(),
                mutating: false,
                lifecycle_restart: false,
                receiver,
            });
            let text = frame(&mut app);
            assert!(text.contains(loading) && !text.contains("Previous search hit"));
            app.operations.clear();
        }

        app.knowledge_workflow
            .observe_error(app.scope_id, &app.repo, query, "Read interrupted");
        let failed = frame(&mut app);
        assert!(
            failed.contains("Could not load declarations")
                && failed.contains("Technical details")
                && !failed.contains("Read interrupted")
        );
        assert!(!failed.contains("Previous search hit"));
        observe(&mut app, query, search(vec![]));
        let empty = frame(&mut app);
        assert!(empty.contains("No matching declarations") && !empty.contains("Read interrupted"));

        observe(
            &mut app,
            catalog,
            json!({"success":false,"error":"Catalog unavailable"}),
        );
        let failed = frame(&mut app);
        assert!(
            failed.contains("Could not load declarations")
                && failed.contains("Technical details")
                && !failed.contains("Repository declarations")
        );
        let records = app.knowledge_workflow.editor.records.clone();
        observe(
            &mut app,
            catalog,
            json!({"success":true,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared","complete":true,"records":records}),
        );
        let catalog = frame(&mut app);
        assert!(
            catalog.contains("Repository declarations") && !catalog.contains("Catalog unavailable")
        );
        assert_eq!(app.knowledge_workflow.editor.records, records);
    }

    #[test]
    fn search_enter_preserves_exact_query_scope_and_catalog_authority() {
        for registered in [true, false] {
            let mut app = browse_fixture();
            // A reviewed test-catalog operation keeps the real keyboard request
            // observable before transport, without spawning a backend process.
            app.operator_catalog = if registered {
                vec![
                    json!({"name":"Knowledge query","requires_confirmation":true,"requires_root":true}),
                ]
            } else {
                vec![]
            };
            app.knowledge_query = "Přihlášení / exact=literal".into();
            app.knowledge_limit = 7;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(700.0, 300.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.knowledge_search(ui, &ctx),
                )
            };
            let output = frame(&mut app, vec![]);
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .find(|(_, node)| node.value() == Some("Přihlášení / exact=literal"))
                .and_then(|(_, node)| node.bounds())
                .expect("Search field");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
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
            frame(
                &mut app,
                vec![egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: Some(egui::Key::Enter),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            if registered {
                let pending = app
                    .pending
                    .as_ref()
                    .expect("Enter should use the registered operator path");
                assert_eq!(pending.label, "Knowledge query");
                assert_eq!(pending.payload["args"]["root"], "/fixture-repository");
                assert_eq!(
                    pending.payload["args"]["fields"],
                    json!({"query":"Přihlášení / exact=literal","limit":"7"})
                );
            } else {
                assert!(app.pending.is_none());
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn equal_title_result_actions_select_the_exact_record_and_revision() {
        for search in [false, true] {
            assert_equal_title_result_action(search);
        }
    }

    #[test]
    fn search_return_focus_waits_for_loading_and_yields_to_user_typing() {
        let mut app = browse_fixture();
        let item = app.knowledge_workflow.editor.records[0].clone();
        let query = "login timeout";
        let limit = 7;
        app.knowledge_query = query.into();
        app.knowledge_limit = limit;
        app.knowledge_workflow.editor.remember_search_result(&item, query, limit);
        app.knowledge_workflow.editor.arm_search_return_focus();
        app.knowledge_workflow.section = Section::Explore;
        let (_sender, receiver) = std::sync::mpsc::channel();
        app.operations.push(crate::RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "Knowledge query".into(),
            conflict_scope: app.repo.clone(),
            label: "Knowledge query".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        let ctx = egui::Context::default();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.knowledge_search(ui, &ctx),
            )
        };

        let _ = frame(&mut app, vec![]);
        assert!(app
            .knowledge_workflow
            .editor
            .pending_search_return_target(query, limit)
            .is_some());

        app.operations.clear();
        let _ = frame(&mut app, vec![egui::Event::Text("x".into())]);
        assert!(app
            .knowledge_workflow
            .editor
            .pending_search_return_target(query, limit)
            .is_none());
    }

    fn assert_equal_title_result_action(search: bool) {
        let mut app = browse_fixture();
        if search {
            let editor = std::mem::take(&mut app.knowledge_workflow.editor);
            app.knowledge_workflow.observe(
                app.scope_id,
                &app.repo,
                "Knowledge query",
                &json!({"success":true,"complete":true,"project_id":editor.project_id,
                    "mode":editor.mode,"records":editor.records}),
            );
            assert!(!app.knowledge_workflow.editor.loaded);
            assert!(app.knowledge_workflow.editor.records.is_empty());
        }
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 1000.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.knowledge_catalog_results(ui),
            )
        };
        let output = frame(&mut app, vec![]);
        let mut buttons: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Edit this declaration")
            })
            .filter_map(|(_, node)| node.bounds())
            .collect();
        buttons.sort_by(|left, right| left.y0.total_cmp(&right.y0));
        assert_eq!(buttons.len(), 2);
        let second = buttons[1];
        let pos = egui::pos2(
            ((second.x0 + second.x1) / 2.0) as f32,
            ((second.y0 + second.y1) / 2.0) as f32,
        );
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
        let draft = app
            .knowledge_workflow
            .editor
            .draft
            .as_ref()
            .expect("Selected declaration");
        assert_eq!(draft.record["id"], "second");
        assert_eq!(draft.revision, "b".repeat(64));
        assert_eq!(app.knowledge_workflow.editor.mode, "shared");
        assert!(app.knowledge_workflow.section == Section::Records);
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn advanced_review_controls_localize_labels_without_changing_values() {
        let mut app = browse_fixture();
        app.locale = crate::settings::Locale::Czech;
        app.knowledge_workflow.section = Section::Advanced;
        app.snapshot_view = "Knowledge audit".into();
        app.snapshot = Some(json!({
            "success":true,
            "exit_code":0,
            "report":{"findings":[{
                "id":"finding-1",
                "subject_digest":"subject-1",
                "type":"missing_source"
            }]}
        }));

        let context = egui::Context::default();
        for (mode, mode_label) in [
            ("shared", "Sdílený"),
            ("review_only", "Pouze pro kontrolu"),
            ("read_only", "Pouze pro čtení"),
        ] {
            app.knowledge_mode = mode.into();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput::default(),
                |ui| {
                    let key = knowledge_advanced_panel_id(app.scope_id);
                    ui.data_mut(|data| data.insert_temp(key, 1_usize));
                    app.knowledge(ui, &context);
                },
            );
            let text = rendered_text(&output);
            assert!(text.contains("Režim"), "{text}");
            assert!(text.contains(mode_label), "{text}");
            assert!(!text.contains(mode), "{text}");
            assert_eq!(app.knowledge_mode, mode);
        }
        for (decision, decision_label) in [
            ("acceptable", "Přijatelné"),
            ("expected", "Očekávané"),
            ("confirmed_issue", "Potvrzený problém"),
            ("false_positive", "Falešně pozitivní"),
            ("deferred", "Odložené"),
        ] {
            app.knowledge_decision = decision.into();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput::default(),
                |ui| {
                    let key = knowledge_advanced_panel_id(app.scope_id);
                    ui.data_mut(|data| data.insert_temp(key, 3_usize));
                    app.knowledge(ui, &context);
                },
            );
            let text = rendered_text(&output);
            for expected in ["Doručená pošta nálezů", "Vyberte nález", "Rozhodnutí o znalostní bázi", decision_label] {
                assert!(text.contains(expected), "Missing {expected}: {text}");
            }
            assert!(!text.contains(decision), "{text}");
            assert_eq!(app.knowledge_decision, decision);
        }

        app.knowledge_mode = "future_mode".into();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            let key = knowledge_advanced_panel_id(app.scope_id);
            ui.data_mut(|data| data.insert_temp(key, 1_usize));
            app.knowledge(ui, &context);
        });
        assert!(rendered_text(&output).contains("future_mode"));
        assert_eq!(app.knowledge_mode, "future_mode");
        app.knowledge_decision = "future_decision".into();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            let key = knowledge_advanced_panel_id(app.scope_id);
            ui.data_mut(|data| data.insert_temp(key, 3_usize));
            app.knowledge(ui, &context);
        });
        assert!(rendered_text(&output).contains("future_decision"));
        assert_eq!(app.knowledge_decision, "future_decision");
    }

    #[test]
    fn advanced_panels_keep_operations_reachable_and_preserve_inputs() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-knowledge".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.knowledge_workflow.section = Section::Advanced;
        app.knowledge_finding = "finding-to-review".into();
        app.knowledge_record_file = "/fixture/reviewed.json".into();
        app.operator_catalog = KNOWLEDGE_OPERATIONS
            .iter()
            .map(|name| json!({"name":name}))
            .collect();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        for (panel, selector, change_mode, actions, absent) in [
            (
                0_usize,
                "Finding remediation",
                None,
                &["Preview remediation", "Create remediation task"][..],
                "Initialize knowledge",
            ),
            (
                1_usize,
                "Initialize this repository",
                None,
                &["Initialize knowledge"][..],
                "Preview record batch",
            ),
            (
                2_usize,
                "Import a knowledge record",
                None,
                &["Preview record batch", "Save knowledge record"][..],
                "Refresh finding inbox",
            ),
            (
                3_usize,
                "Review a finding",
                None,
                &["Refresh finding inbox", "Record finding review"][..],
                "Preview record batch",
            ),
            (
                4_usize,
                "Batch operations & projection",
                None,
                &["Apply batch", "Recover batch", "Rebuild projection"][..],
                "Refresh finding inbox",
            ),
            (
                5_usize,
                "Repository changes",
                Some(0_usize),
                &["Compare knowledge revisions"][..],
                "Inspect impact",
            ),
            (
                5_usize,
                "Repository changes",
                Some(1_usize),
                &["Inspect impact"][..],
                "Compare knowledge revisions",
            ),
            (
                6_usize,
                "Agent memory",
                None,
                &[][..],
                "Initialize knowledge",
            ),
        ] {
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1100.0, 1800.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let key = knowledge_advanced_panel_id(app.scope_id);
                    ui.data_mut(|data| data.insert_temp(key, panel));
                    if let Some(mode) = change_mode {
                        let key = knowledge_change_mode_id(app.scope_id);
                        ui.data_mut(|data| data.insert_temp(key, mode));
                    }
                    app.knowledge(ui, &ctx);
                },
            );
            let update = output.platform_output.accesskit_update.unwrap();
            assert!(update
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.label() == Some("Advanced action")
                        || node.value() == Some("Advanced action")
                }));
            assert!(update.nodes.iter().any(|(_, node)| {
                node.label() == Some(selector) || node.value() == Some(selector)
            }), "Missing selected action: {selector}");
            for action in actions {
                assert!(
                    update
                        .nodes
                        .iter()
                        .any(|(_, node)| node.label() == Some(action)),
                    "Missing operation {action} in {selector}"
                );
            }
            assert!(
                !update.nodes.iter().any(|(_, node)| {
                    node.label() == Some(absent) || node.value() == Some(absent)
                }),
                "Unselected action is visible: {absent}"
            );
            assert_eq!(app.knowledge_finding, "finding-to-review");
            assert_eq!(app.knowledge_record_file, "/fixture/reviewed.json");
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn knowledge_change_modes_are_separate_localized_and_keep_both_inputs() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_workflow.section = Section::Advanced;
            app.knowledge_base = "base-revision".into();
            app.knowledge_head = "head-revision".into();
            app.knowledge_paths = "src/one.rs\nsrc/two.rs".into();
            app.operator_catalog = KNOWLEDGE_OPERATIONS
                .iter()
                .map(|name| json!({"name":name}))
                .collect();
            let context = egui::Context::default();
            context.enable_accesskit();
            for mode in [0_usize, 1_usize] {
                for width in [800.0, 1200.0] {
                    let output = crate::run_ui_frame(
                        &context,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width, 760.0),
                            )),
                            ..Default::default()
                        },
                        |ui| {
                            let panel_key = knowledge_advanced_panel_id(app.scope_id);
                            let mode_key = knowledge_change_mode_id(app.scope_id);
                            ui.data_mut(|data| {
                                data.insert_temp(panel_key, 5_usize);
                                data.insert_temp(mode_key, mode);
                            });
                            app.knowledge(ui, &context);
                        },
                    );
                    let text = rendered_text(&output);
                    let visible = if mode == 0 {
                        "Compare knowledge revisions"
                    } else {
                        "Inspect impact"
                    };
                    let hidden = if mode == 0 {
                        "Changed repository-relative paths, one per line"
                    } else {
                        "Base revision"
                    };
                    assert!(text.contains(translations::text(locale, visible)), "{text}");
                    assert!(!text.contains(translations::text(locale, hidden)), "{text}");
                    assert!(text.contains(translations::text(
                        locale,
                        if mode == 0 { "Compare revisions" } else { "Inspect file impact" }
                    )));
                    assert_eq!(app.knowledge_base, "base-revision");
                    assert_eq!(app.knowledge_head, "head-revision");
                    assert_eq!(app.knowledge_paths, "src/one.rs\nsrc/two.rs");
                    assert!(app.operations.is_empty() && app.pending.is_none());
                }
            }
        }
    }

    #[test]
    fn agent_memory_action_opens_existing_view_and_preserves_repository_scope() {
        let mut app = browse_fixture();
        app.knowledge_workflow.section = Section::Advanced;
        let repo = app.repo.clone();
        let scope_id = app.scope_id;
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events: Vec<egui::Event>, panel: Option<usize>| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    if let Some(panel) = panel {
                        let key = knowledge_advanced_panel_id(app.scope_id);
                        ui.data_mut(|data| data.insert_temp(key, panel));
                    }
                    app.knowledge(ui, &ctx);
                },
            )
        };
        let output = frame(&mut app, vec![], Some(2_usize));
        let selector_bounds = rendered_text_bounds(&output, "Import a knowledge record")
            .expect("Advanced action menu");
        let selector_pos = selector_bounds.center();
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(selector_pos),
                egui::Event::PointerButton {
                    pos: selector_pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos: selector_pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            None,
        );
        let menu = frame(&mut app, vec![], None);
        let menu_text = rendered_text(&menu);
        assert!(menu_text.contains("Agent memory"), "Menu did not display Agent memory: {menu_text}");
        let agent_memory = rendered_text_bounds(&menu, "Agent memory")
            .expect("Visible Agent memory menu action bounds");
        let pos = agent_memory.center();
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            None,
        );
        assert_eq!(
            (app.page, app.view),
            view_destination("Memory").expect("Agent memory destination")
        );
        assert_eq!(app.scope_id, scope_id);
        assert_eq!(app.repo, repo);
        assert!(app.navigate_history(crate::history::Direction::Back));
        let returned = frame(&mut app, vec![], None);
        let returned_text = rendered_text(&returned);
        assert!(returned_text.contains("Import a knowledge record"));
        let returned_accessibility = returned.platform_output.accesskit_update.unwrap();
        assert!(returned_accessibility
            .nodes
            .iter()
            .any(|(_, node)| node.label() == Some("Preview record batch")));
    }

    fn rendered_text(output: &egui::FullOutput) -> String {
        fn collect(shape: &egui::epaint::Shape, text: &mut Vec<String>) {
            match shape {
                egui::epaint::Shape::Text(shape) => text.push(shape.galley.text().to_owned()),
                egui::epaint::Shape::Vec(shapes) => {
                    for shape in shapes {
                        collect(shape, text);
                    }
                }
                _ => {}
            }
        }
        let mut text = Vec::new();
        for shape in &output.shapes {
            collect(&shape.shape, &mut text);
        }
        text.join("\n")
    }

    fn rendered_text_bounds(output: &egui::FullOutput, target: &str) -> Option<egui::Rect> {
        fn find(shape: &egui::epaint::Shape, target: &str) -> Option<egui::Rect> {
            match shape {
                egui::epaint::Shape::Text(text) if text.galley.text() == target => {
                    Some(text.galley.rect.translate(text.pos.to_vec2()))
                }
                egui::epaint::Shape::Vec(shapes) => {
                    shapes.iter().find_map(|shape| find(shape, target))
                }
                _ => None,
            }
        }
        output.shapes.iter().find_map(|shape| {
            find(&shape.shape, target).filter(|rect| shape.clip_rect.intersects(*rect))
        })
    }

    fn editor_frame(
        app: &mut Desktop,
        context: &egui::Context,
        events: Vec<egui::Event>,
    ) -> egui::FullOutput {
        crate::run_ui_frame(
            context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 900.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.knowledge_editor(ui, context),
        )
    }

    fn click_editor_control(app: &mut Desktop, context: &egui::Context, text: &str) {
        let output = editor_frame(app, context, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let bounds = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label().or_else(|| node.value()) == Some(text)
                    && matches!(
                        node.role(),
                        egui::accesskit::Role::Button
                            | egui::accesskit::Role::ComboBox
                            | egui::accesskit::Role::ListBoxOption
                    ))
                .then(|| node.bounds().unwrap())
            })
            .unwrap_or_else(|| {
                panic!(
                    "Missing interactive {text}: {:?}",
                    update
                        .nodes
                        .iter()
                        .map(|(_, node)| (node.role(), node.label(), node.value()))
                        .collect::<Vec<_>>()
                )
            });
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = editor_frame(
                app,
                context,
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
    fn declaration_switch_confirmation_keeps_or_discards_only_after_a_real_choice() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.installation_open = false;
        app.repo = "/fixture-repository".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        let project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb";
        let records: Vec<_> = ["first", "second"]
            .iter()
            .map(|id| {
                json!({
                    "revision":"a".repeat(64), "record":{"schema_version":1,"project_id":project,
                        "id":id,"kind":"business_rule","payload":{"title":format!("{id} declaration"),
                            "statement":"Saved declaration text","layer":"intended"},
                        "provenance":{"origin_kind":"manual"},"evidence":[],"relations":[]}
                })
            })
            .collect();
        app.knowledge_workflow.editor.observe(
            "Knowledge catalog",
            &json!({
                "success":true,"exit_code":0,"report":{"project_id":project,"mode":"shared",
                    "complete":true,"records":records}
            }),
        );
        app.knowledge_workflow.editor.select(0);
        app.knowledge_workflow
            .editor
            .draft
            .as_mut()
            .unwrap()
            .statement = "My unsaved declaration text".into();
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();

        click_editor_control(&mut app, &context, "first declaration");
        click_editor_control(&mut app, &context, "second declaration · Business rule");
        assert_eq!(
            app.knowledge_workflow.editor.pending_selection_title(),
            Some("second declaration")
        );
        assert_eq!(
            app.knowledge_workflow.editor.draft.as_ref().unwrap().record["id"],
            "first"
        );
        let output = editor_frame(&mut app, &context, vec![]);
        assert!(rendered_text(&output).contains("Unsaved declaration changes"));
        assert!(rendered_text(&output).contains("Continue to: second declaration"));
        click_editor_control(&mut app, &context, "Keep editing");
        assert!(app
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .is_none());
        assert_eq!(
            app.knowledge_workflow
                .editor
                .draft
                .as_ref()
                .unwrap()
                .statement,
            "My unsaved declaration text"
        );

        click_editor_control(&mut app, &context, "New declaration");
        assert_eq!(
            app.knowledge_workflow.editor.pending_selection_title(),
            Some("New declaration")
        );
        assert_eq!(
            app.knowledge_workflow
                .editor
                .draft
                .as_ref()
                .unwrap()
                .statement,
            "My unsaved declaration text"
        );
        click_editor_control(&mut app, &context, "Discard and continue");
        let draft = app.knowledge_workflow.editor.draft.as_ref().unwrap();
        assert!(draft.new_record && draft.title.is_empty() && draft.statement.is_empty());
        assert_ne!(draft.record["id"], "first");
        assert!(app
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .is_none());
        assert!(!app.knowledge_workflow.editor.has_unsaved_changes());
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn duplicate_choices_keep_their_distinct_label_when_selected() {
        use crate::knowledge_workflow::Choice;

        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        let choice = |id: &str| Choice {
            id: id.into(),
            title: "Continue the review".into(),
            status: "active".into(),
            detail: json!({}),
        };
        app.knowledge_workflow.tasks = vec![choice("task-A12345678"), choice("task-B12345678")];
        app.knowledge_workflow.handoffs =
            vec![choice("handoff-C12345678"), choice("handoff-D12345678")];
        app.knowledge_workflow.tasks_loaded = true;
        app.knowledge_workflow.handoffs_loaded = true;
        app.knowledge_workflow.select_task("task-B12345678");
        app.knowledge_workflow.select_handoff("handoff-C12345678");
        let context = egui::Context::default();
        for reverse in [false, true] {
            if reverse {
                app.knowledge_workflow.tasks.reverse();
                app.knowledge_workflow.handoffs.reverse();
            }
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1600.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let key = knowledge_handoff_flow_id(app.scope_id);
                    ui.data_mut(|data| data.insert_temp(key, 0_usize));
                    app.knowledge_handoffs(ui, &context)
                },
            );
            let text = rendered_text(&output);
            let task_ordinal = if reverse { 1 } else { 2 };
            let handoff_ordinal = if reverse { 2 } else { 1 };
            assert!(
                text.contains(&format!(
                    "Continue the review · active · option {task_ordinal} of 2"
                )),
                "{text}"
            );
            assert!(text.contains("Source task") && !text.contains("Shared handoff"));
            let resumed = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1600.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let key = knowledge_handoff_flow_id(app.scope_id);
                    ui.data_mut(|data| data.insert_temp(key, 1_usize));
                    app.knowledge_handoffs(ui, &context)
                },
            );
            let resumed_text = rendered_text(&resumed);
            assert!(
                resumed_text.contains(&format!(
                    "Continue the review · previously active · option {handoff_ordinal} of 2"
                )),
                "{resumed_text}"
            );
            assert!(resumed_text.contains("Shared handoff") && !resumed_text.contains("Source task"));
            assert_eq!(
                app.knowledge_workflow.begin_export_preview().unwrap()["task-id"],
                "task-B12345678"
            );
            assert_eq!(
                app.knowledge_workflow.begin_resume_preview().unwrap()["handoff-id"],
                "handoff-C12345678"
            );
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn handoff_modes_show_one_procedure_at_800_and_1200_in_both_locales() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            for (flow, visible, hidden) in [
                (0_usize, "Find a task", "Shared handoff"),
                (1_usize, "Load shared handoffs", "Find a task"),
            ] {
                let mut app = Desktop::new();
                app.auto_probe = false;
                app.locale = locale;
                app.repo = "/fixture-repository".into();
                app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
                app.knowledge_workflow.task_query = "unfinished draft query".into();
                app.knowledge_workflow.handoff_selection = Some("handoff-exact-id".into());
                let context = egui::Context::default();
                for width in [800.0, 1200.0] {
                    let output = crate::run_ui_frame(
                        &context,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width, 760.0),
                            )),
                            ..Default::default()
                        },
                        |ui| {
                            let key = knowledge_handoff_flow_id(app.scope_id);
                            ui.data_mut(|data| data.insert_temp(key, flow));
                            app.knowledge_handoffs(ui, &context)
                        },
                    );
                    let text = rendered_text(&output);
                    assert!(text.contains(translations::text(locale, visible)), "{text}");
                    assert!(!text.contains(translations::text(locale, hidden)), "{text}");
                    assert!(text.contains(translations::text(
                        locale,
                        if flow == 0 { "Hand off" } else { "Take over" }
                    )));
                    assert_eq!(app.knowledge_workflow.task_query, "unfinished draft query");
                    assert_eq!(
                        app.knowledge_workflow.handoff_selection.as_deref(),
                        Some("handoff-exact-id")
                    );
                    assert!(app.operations.is_empty() && app.pending.is_none());
                }
            }
        }
    }

    #[test]
    fn handoff_readiness_discloses_all_returned_rows_on_request() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.knowledge_workflow.preflight = Some(json!({
            "tasks": (0..70).map(|index| json!({
                "id":format!("task-{index}"),
                "state":"blocked",
                "goal":format!("Readiness row {index}")
            })).collect::<Vec<_>>()
        }));
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 2400.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    let flow_key = knowledge_handoff_flow_id(app.scope_id);
                    ui.data_mut(|data| data.insert_temp(flow_key, 1_usize));
                    app.knowledge_handoffs(ui, &context);
                },
            )
        };
        let closed = frame(&mut app, vec![]);
        let closed_text = rendered_text(&closed);
        assert!(closed_text.contains("Readiness report · 70 tasks"));
        assert!(!closed_text.contains("Readiness row 69"));
        let update = closed.platform_output.accesskit_update.unwrap();
        let bounds = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                node.label()
                    .filter(|label| label.contains("Readiness report · 70 tasks"))
                    .and_then(|_| node.bounds())
            })
            .expect("Readiness disclosure bounds");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        assert_eq!(
            context.data(|data| {
                data.get_temp::<bool>(knowledge_handoff_readiness_expanded_id(app.scope_id))
            }),
            Some(true),
            "Readiness disclosure click must persist its expanded state"
        );
        let opened = frame(&mut app, vec![]);
        let opened_text = rendered_text(&opened);
        assert!(opened_text.contains("Readiness row 0"));
        assert!(opened_text.contains("Readiness row 69"));
        assert!(opened_text.contains("task-69"));
    }

    #[test]
    fn export_and_resume_results_stay_with_the_selected_flow() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        let workflow = &mut app.knowledge_workflow;
        workflow.ensure_scope(app.scope_id, &app.repo);
        workflow.export_preview = Some(ExportPreview {
            task_id: "original-task".into(),
            handoff_id: "shared-handoff".into(),
            revision: String::new(),
            digest: "a".repeat(64),
            operation_id: "export-operation".into(),
            historical: false,
            record: json!({"payload":{"contract":{"goal":"Review the desktop"}}}),
            applied: true,
        });
        workflow.resume_preview = Some(ResumePreview {
            handoff_id: "shared-handoff".into(),
            revision: "b".repeat(64),
            digest: "c".repeat(64),
            task_id: "created-task".into(),
            allowed: true,
            detail: json!({"contract":{"goal":"Continue the desktop review"}}),
            applied: true,
        });
        workflow.export_outcome = Some(Outcome {
            confirmed: true,
            message: "Export was confirmed.".into(),
            detail: json!({"success":true}),
        });
        workflow.resume_outcome = Some(Outcome {
            confirmed: true,
            message: "Resume was confirmed.".into(),
            detail: json!({"success":true}),
        });
        let context = egui::Context::default();
        context.options_mut(|options| options.warn_on_id_clash = true);
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 2200.0),
                )),
                ..Default::default()
            },
            |ui| {
                let key = knowledge_handoff_flow_id(app.scope_id);
                ui.data_mut(|data| data.insert_temp(key, 0_usize));
                app.knowledge_handoffs(ui, &context)
            },
        );
        let text = rendered_text(&output);
        assert!(text.contains("Export was confirmed.") && !text.contains("Resume was confirmed."));
        assert_eq!(text.matches("Bound review receipt").count(), 1, "{text}");
        let resumed = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 2200.0),
                )),
                ..Default::default()
            },
            |ui| {
                let key = knowledge_handoff_flow_id(app.scope_id);
                ui.data_mut(|data| data.insert_temp(key, 1_usize));
                app.knowledge_handoffs(ui, &context)
            },
        );
        let resumed_text = rendered_text(&resumed);
        assert!(resumed_text.contains("Resume was confirmed.") && !resumed_text.contains("Export was confirmed."));
        assert_eq!(resumed_text.matches("Bound review receipt").count(), 1, "{resumed_text}");
        assert!(
            !text.contains("use of") || !text.contains(" ID "),
            "egui reported a duplicate ID:\n{text}"
        );
        app.knowledge_workflow.observe(
            app.scope_id,
            &app.repo,
            RESUMED_TASK_LABEL,
            &json!({
                "success":true, "task":{"task_id":"created-task", "status":"blocked",
                    "contract":{"goal":"Continue the desktop review"}}
            }),
        );
        let checked = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 2200.0),
                )),
                ..Default::default()
            },
            |ui| {
                let key = knowledge_handoff_flow_id(app.scope_id);
                ui.data_mut(|data| data.insert_temp(key, 1_usize));
                app.knowledge_handoffs(ui, &context)
            },
        );
        let checked_text = rendered_text(&checked);
        assert!(checked_text.contains("Created task checked in this repository."));
        assert!(checked_text.contains("Goal: Continue the desktop review"));
        assert!(checked_text.contains("Current state: Blocked."));
        assert!(checked_text.contains("Created task checked in this repository."));
        assert!(!checked_text.contains("Resume was confirmed."));
        assert!(!checked_text.contains("Export was confirmed."));
        assert!(!checked_text.contains("use of") || !checked_text.contains(" ID "));
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn receipt_expansion_is_scoped_and_stays_with_its_workflow_when_reordered() {
        let context = egui::Context::default();
        context.global_style_mut(|style| style.animation_time = 0.0);
        let receipts = [
            (KnowledgeResultScope::Record, "Record receipt details only"),
            (KnowledgeResultScope::Export, "Export receipt details only"),
            (KnowledgeResultScope::Resume, "Resume receipt details only"),
        ];
        let mut ids = Vec::new();
        let _ = crate::run_ui_frame(&context, Default::default(), |ui| {
            for (scope, label) in receipts {
                ids.push(
                    handoff_preview_details(
                        crate::settings::Locale::English,
                        ui,
                        scope,
                        "Bound review receipt",
                        &[(label, "fixture")],
                    )
                    .id,
                );
            }
        });
        assert_ne!(ids[0], ids[1]);
        assert_ne!(ids[0], ids[2]);
        assert_ne!(ids[1], ids[2]);
        let mut export = egui::collapsing_header::CollapsingState::load(&context, ids[1]).unwrap();
        export.set_open(true);
        export.store(&context);
        let mut reordered_ids = Vec::new();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            for (scope, label) in [receipts[2], receipts[0], receipts[1]] {
                reordered_ids.push(
                    handoff_preview_details(
                        crate::settings::Locale::English,
                        ui,
                        scope,
                        "Bound review receipt",
                        &[(label, "fixture")],
                    )
                    .id,
                );
            }
        });
        assert_eq!(reordered_ids, [ids[2], ids[0], ids[1]]);
        let text = rendered_text(&output);
        assert!(text.contains("Export receipt details only"), "{text}");
        assert!(!text.contains("Record receipt details only"));
        assert!(!text.contains("Resume receipt details only"));
    }

    #[test]
    fn knowledge_actions_explain_why_they_are_disabled() {
        assert_eq!(
            knowledge_action_disabled_reason(false, false, false, false),
            Some("Select a repository root before using this action.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, false, true),
            Some("This action is not available in the loaded Hub operator catalog.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, true, false),
            Some("Choose an operation ID that is not assigned to another mutation.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, false, true, true),
            Some("Complete the required fields above to enable this action.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, true, true),
            None
        );
    }

    #[test]
    fn initialization_result_requires_a_verified_current_snapshot() {
        let report = json!({
            "success":true,
            "saved":true,
            "project_id":"3f6b26f1-e8ac-4dcf-a48d-0c54cfe8d214",
            "file_revision":"a".repeat(64)
        });
        let snapshot = json!({
            "success":true,
            "exit_code":0,
            "report":report
        });
        assert!(verified_knowledge_initialization(
            "Initialize knowledge", "Knowledge", "", &snapshot
        ).is_some());
        assert!(verified_knowledge_initialization(
            "Initialize knowledge", "Knowledge", "another-project", &snapshot
        ).is_none());
        assert!(verified_knowledge_initialization(
            "Initialize knowledge", "Projects", "", &snapshot
        ).is_none());
        assert!(verified_knowledge_initialization(
            "Knowledge catalog", "Knowledge", "", &snapshot
        ).is_none());

        let accepted_without_report = json!({"success":true,"exit_code":0});
        assert!(verified_knowledge_initialization(
            "Initialize knowledge", "Knowledge", "", &accepted_without_report
        ).is_none());
        let incomplete = json!({
            "success":true,
            "exit_code":0,
            "report":{"success":true,"project_id":"generated-id"}
        });
        assert!(verified_knowledge_initialization(
            "Initialize knowledge", "Knowledge", "", &incomplete
        ).is_none());
        let failed = json!({
            "success":true,
            "exit_code":0,
            "report":{"success":false,"saved":true,"project_id":"generated-id",
                      "file_revision":"a".repeat(64)}
        });
        assert!(verified_knowledge_initialization(
            "Initialize knowledge", "Knowledge", "", &failed
        ).is_none());
    }

    #[test]
    fn rag_reranking_copy_requires_consistent_reported_evidence() {
        for (response, expected) in [
            (json!({"reranked":true,"component_status":{"reranker":"OK"}}), ("Model reranking applied", false)),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), ("Model reranking not requested", false)),
            (json!({"desktop_reranker_requested":true,"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), ("Requested model reranker unavailable", true)),
            (json!({"desktop_reranker_requested":true,"retrieval_mode":"lexical_fallback","semantic_fallback_used":true}), ("Requested model reranker unavailable", true)),
            (json!({"desktop_reranker_requested":false,"retrieval_mode":"lexical_fallback"}), ("Model reranking not requested", false)),
            (json!({"desktop_reranker_requested":false,"reranked":true,"component_status":{"reranker":"OK"}}), ("Model reranking not reported", false)),
            (json!({"reranked":false,"component_status":{"reranker":"NO_CANDIDATES"}}), ("No candidates to rerank", false)),
            (json!({"reranked":false,"component_status":{"reranker":"load_timeout"},"fallbacks":["heuristic_rerank","reranker"]}),
                ("Model reranking unavailable; fallback ranking used", true)),
            (json!({"reranked":false,"component_status":{"reranker":"STRUCTURAL_WINDOW_BUDGET"},"fallback":"reranker_window_budget"}),
                ("Model reranking not applied", true)),
            (json!({"reranked":false}), ("Model reranking not applied", false)),
            (json!({"reranked":true,"component_status":{"reranker":"DISABLED"}}), ("Model reranking not reported", false)),
            (json!({"reranked":false,"component_status":{"reranker":"OK"}}), ("Model reranking not reported", false)),
            (json!({"reranked":true,"component_status":{"reranker":"OK"},"fallback":"heuristic_rerank"}), ("Model reranking not reported", false)),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"},"fallback":"heuristic_rerank"}), ("Model reranking not reported", false)),
            (json!({"component_status":{"reranker":"OK"}}), ("Model reranking not reported", false)),
            (json!({}), ("Model reranking not reported", false)),
        ] { assert_eq!(rag_reranking_summary(&response), expected); }
        assert!(rag_response_has_fallback(&json!({"fallback":"source_read_uncertain"}), "source_read_uncertain"));
        assert!(rag_response_has_fallback(&json!({"fallbacks":["reranker","source_read_uncertain"]}), "source_read_uncertain"));
        assert!(!rag_response_has_fallback(&json!({"fallbacks":["source_read_uncertain_private"]}), "source_read_uncertain"));
    }

    #[test]
    fn indexed_search_shows_actual_reranking_and_partial_source_without_private_reason() {
        use crate::settings::Locale;
        let source_warning = "Some indexed sources could not be verified; results may be incomplete.";
        let generic_warning = "Search was limited; results may be incomplete.";
        for (response, expected, warning, mode) in [
            (json!({"reranked":true,"degraded":false,"hybrid":true,"component_status":{"reranker":"OK"},"results":[{"path":"src/one.py","text":"synthetic first"}]}),
                "Model reranking applied", None, "Hybrid search"),
            (json!({"reranked":false,"degraded":false,"hybrid":false,"component_status":{"reranker":"NOT_REQUESTED"},"results":[{"path":"src/one.py","text":"synthetic first"}]}),
                "Model reranking not requested", None, "Semantic search"),
            (json!({"reranked":false,"hybrid":false,"degraded":true,"fallbacks":["source_read_uncertain","heuristic_rerank","reranker"],
                "component_status":{"reranker":"private-path-error"},"reason":"private source path","results":[]}),
                "Model reranking unavailable; fallback ranking used", Some(source_warning), "Semantic search"),
            (json!({"degraded":true,"fallback":"unknown_private_code","reason":"private source path","results":[]}),
                "Model reranking not reported", Some(generic_warning), "Not reported"),
        ] {
            for locale in [Locale::English, Locale::Czech] {
                let mut app = Desktop::new();
                app.auto_probe = false;
                app.locale = locale;
                app.repo = "C:\\repo".into();
                app.snapshot_view = "RAG search".into();
                let mut response = response.clone();
                response["success"] = json!(true);
                let partial_empty = response["degraded"] == true && response["results"].as_array().is_some_and(|rows| rows.is_empty());
                app.snapshot = Some(response);
                let ctx = egui::Context::default();
                crate::theme::install(&ctx);
                let output = crate::run_ui_frame(&ctx, egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 1000.0))),
                    ..Default::default()
                }, |ui| app.knowledge_rag_search_results(ui));
                let visible = rendered_text(&output);
                let t = |label| translations::text(locale, label);
                assert!(visible.contains(t(expected)), "missing {expected}: {visible}");
                assert!(visible.contains(t(mode)));
                if let Some(warning) = warning { assert!(visible.contains(t(warning))); }
                else { assert!(!visible.contains(t(source_warning)) && !visible.contains(t(generic_warning))); }
                if warning == Some(source_warning) { assert!(!visible.contains(t(generic_warning))); }
                if partial_empty { assert!(visible.contains(t("No results in the available index."))); }
                assert!(!visible.contains("private-path-error") && !visible.contains("private source path") && !visible.contains("unknown_private_code"));
            }
        }
    }

    #[test]
    fn indexed_search_scores_follow_verified_ordering_and_omit_missing_or_contradictory_evidence() {
        let all = json!({"score":0.11,"embedding_score":-0.22,"rrf_score":0.033,
            "rerank_score":-1.25,"heuristic_rerank_score":0.81});
        for (response, mode, item, expected) in [
            (json!({"reranked":true,"component_status":{"reranker":"OK"}}), "Semantic search", all.clone(), Some(("Model score", -1.25))),
            (json!({"reranked":true,"component_status":{"reranker":"OK"}}), "Semantic search", json!({"score":0.11,"embedding_score":0.22}), None),
            (json!({"reranked":false,"fallbacks":["heuristic_rerank","reranker"]}), "Hybrid search", all.clone(), Some(("Fallback score", 0.81))),
            (json!({"reranked":false,"fallback":"heuristic_rerank"}), "Semantic search", json!({"embedding_score":0.22}), None),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), "Semantic search", all.clone(), Some(("Vector score", -0.22))),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), "Hybrid search", all.clone(), Some(("Combined score", 0.033))),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), "Semantic search", json!({"score":0.11}), None),
            (json!({"retrieval_mode":"lexical_fallback"}), "Keyword fallback", json!({"score":0.11}), Some(("Keyword score", 0.11))),
            (json!({}), "Not reported", json!({"score":0.11}), Some(("Reported score", 0.11))),
            (json!({}), "Semantic search", json!({"embedding_score":0.22,"rerank_score":0.99}), None),
            (json!({"reranked":true,"component_status":{"reranker":"DISABLED"}}), "Hybrid search", all.clone(), None),
            (json!({"reranked":false,"component_status":{"reranker":"OK"}}), "Semantic search", all.clone(), None),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), "Semantic search", json!({"embedding_score":"0.22"}), None),
            (json!({"reranked":false,"component_status":{"reranker":"NOT_REQUESTED"}}), "Semantic search", json!({"embedding_score":0.0}), Some(("Vector score", 0.0))),
        ] { assert_eq!(rag_result_score(&response, &item, mode, rag_reranking_summary(&response).0), expected); }
    }

    #[test]
    fn indexed_search_reranked_result_uses_model_score_and_keeps_backend_order_in_both_locales() {
        use crate::settings::Locale;
        for locale in [Locale::English, Locale::Czech] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "C:\\repo".into();
            app.snapshot_view = "RAG search".into();
            app.snapshot = Some(json!({"success":true,"reranked":true,"component_status":{"reranker":"OK"},"hybrid":false,
                "results":[{"path":"src/first.py","text":"synthetic first","embedding_score":0.111,"rerank_score":-1.25},
                           {"path":"src/second.py","text":"synthetic second","score":0.222}]}));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 1000.0))),
                ..Default::default()
            }, |ui| app.knowledge_rag_search_results(ui));
            let text = rendered_text(&output);
            let score = format!("{} -1.250", translations::text(locale, "Model score"));
            assert!(text.contains(&score));
            assert!(!text.contains("0.111") && !text.contains("0.222"));
            assert!(text.find("1. src/first.py").unwrap() < text.find("2. src/second.py").unwrap());
        }
    }

    #[test]
    fn rag_search_presentation_separates_lexical_fallback_from_stale_index() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "C:\\repo".into();
            app.snapshot_view = "RAG search".into();
            app.snapshot = Some(json!({
                "success":true,
                "retrieval_mode":"lexical_fallback",
                "provider":"Local index",
                "semantic_fallback_used":true,
                "semantic_fallback":"document_embedding_qualification_unavailable",
                "semantic_fallback_reason":"private path C:\\Users\\FixtureUser\\repo\\secret.py",
                "reindex_required":true,
                "stale_reason":"chunker_version_mismatch",
                "results":(0..10).map(|index| json!({
                    "path":if index == 0 { "C:\\repo\\src\\module.py".to_owned() } else { format!("C:\\repo\\src\\module-{index}.py") },
                    "chunk_no":3,
                    "score":0.42,
                    "text":if index == 0 { "Searchable source excerpt" } else { "Additional result" }
                })).collect::<Vec<_>>()
            }));
            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let frame = |events| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 800.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.knowledge_rag_search_results(ui),
                )
            };
            let output = frame(vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();
            for expected in [
                "Indexed content results",
                "Keyword search was used because semantic retrieval was unavailable.",
                "Why keyword fallback?",
                "Stored vectors could not be qualified for this query.",
                "This index needs updating. Select this project under Projects, then use Indexing controls.",
                "Retrieval mode",
                "Keyword fallback",
                "Provider",
                "Local index",
                "src/module.py",
            ] {
                assert!(
                    labels.contains(&translations::text(locale, expected).to_owned())
                        || labels.iter().any(|label| {
                            label.contains(translations::text(locale, expected))
                        }),
                    "missing {expected} for {locale:?}: {labels:?}"
                );
            }
            let ranked =
                translations::text(locale, "Ranked results ({count})").replace("{count}", "8");
            assert!(labels.iter().any(|label| label == &ranked));
            let truncated =
                translations::text(locale, "Showing first {shown} of {count} returned results.")
                    .replace("{shown}", "8")
                    .replace("{count}", "10");
            assert!(labels.iter().any(|label| label == &truncated));
            for expected in [
                format!("{} 3", translations::text(locale, "Chunk")),
                format!("{} 0.420", translations::text(locale, "Keyword score")),
            ] {
                assert!(labels.iter().any(|label| label.contains(&expected)));
            }
            assert!(!labels.iter().any(|label| label.contains("C:\\repo")));
            assert!(!labels.iter().any(|label| label.contains("private path")));
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        .is_some_and(|label| label.starts_with("1. src/module.py"))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("ranked indexed result disclosure");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ]);
            let expanded = frame(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ]);
            assert!(rendered_text(&expanded).contains("Searchable source excerpt"));
        }
    }

    #[test]
    fn indexed_search_uses_shared_source_control_without_declaration_controls() {
        let mut app = browse_fixture();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.knowledge_workflow.section = Section::Indexed;
        app.knowledge_query = "preview mesh".into();
        app.operator_catalog.clear();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let visible = rendered_text(&output);
        assert!(visible.contains("Run search"), "{visible}");
        assert!(visible.contains("Search in"), "{visible}");
        assert!(visible.contains("Indexed files"), "{visible}");
        assert!(!visible.contains("Load knowledge actions"));
        assert!(!visible.contains("Repository declarations"));
        assert!(!visible.contains("Browse all"));
        assert_eq!(app.knowledge_query, "preview mesh");
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn cached_results_are_hidden_when_shared_query_no_longer_matches() {
        let mut app = browse_fixture();
        app.knowledge_query = "new query".into();
        app.knowledge_workflow.search_result = Some(json!({
            "success":true,
            "complete":true,
            "records":[{"id":"old-declaration","payload":{"title":"Old result"}}]
        }));
        app.snapshot_view = "RAG search".into();
        app.snapshot = Some(json!({
            "success":true,
            "retrieval_mode":"semantic",
            "results":[{"text":"Old indexed result","path":"src/old.rs"}]
        }));
        let ctx = egui::Context::default();
        ctx.data_mut(|data| {
            data.insert_temp(
                knowledge_search_query_id(app.scope_id, false),
                "old query".to_owned(),
            );
            data.insert_temp(
                knowledge_search_query_id(app.scope_id, true),
                "old query".to_owned(),
            );
        });
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge_catalog_results(ui),
        );
        let declarations = rendered_text(&output);
        assert!(declarations.contains("The query changed. Search again to refresh these results."));
        assert!(!declarations.contains("Old result"));

        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge_rag_search_results(ui),
        );
        let indexed = rendered_text(&output);
        assert!(indexed.contains("The query changed. Search again to refresh these results."));
        assert!(!indexed.contains("Old indexed result"));
    }

    #[test]
    fn indexed_rerank_choice_is_visible_off_by_default_and_toggle_does_not_search() {
        use crate::settings::Locale;
        for locale in [Locale::English, Locale::Czech] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_query = "preview mesh".into();
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events| crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(850.0, 900.0))),
                events, ..Default::default()
            }, |ui| app.knowledge_search(ui, &ctx));
            let text = translations::text(locale, "Improve ranking");
            let declarations = frame(&mut app, vec![]);
            assert!(!rendered_text(&declarations).contains(text));
            ctx.data_mut(|data| data.insert_temp(knowledge_search_source_id(app.scope_id), true));
            let _ = frame(&mut app, vec![]);
            let indexed = frame(&mut app, vec![]);
            let tree = indexed.platform_output.accesskit_update.unwrap();
            let control = tree.nodes.iter().find(|(_, node)| node.role() == egui::accesskit::Role::CheckBox
                && node.label() == Some(text)).map(|(_, node)| node).expect("visible ranking choice");
            assert_eq!(control.toggled(), Some(egui::accesskit::Toggled::False));
            let bounds = control.bounds().expect("ranking choice bounds");
            let position = egui::pos2(((bounds.x0+bounds.x1)/2.0) as f32, ((bounds.y0+bounds.y1)/2.0) as f32);
            for pressed in [true, false] {
                let _ = frame(&mut app, vec![egui::Event::PointerMoved(position), egui::Event::PointerButton {
                    pos: position, button:egui::PointerButton::Primary, pressed, modifiers:egui::Modifiers::NONE,
                }]);
            }
            assert_eq!(ctx.data(|data| data.get_temp::<bool>(knowledge_rag_choice_id(app.scope_id, false))), Some(true));
            assert!(app.operations.is_empty() && app.pending.is_none());
            for choice in [false, true] {
                let request = knowledge_rag_search_request(&app.repo, &app.knowledge_query, choice);
                assert_eq!(request["op"], "read");
                assert_eq!(request["args"], json!({"view":"RAG search","root":app.repo,"query":"preview mesh","use_reranker":choice}));
            }
        }
    }

    #[test]
    fn indexed_rerank_results_bound_to_submitted_mode_and_local_receipt() {
        let mut app = browse_fixture();
        app.knowledge_query = "same query".into();
        app.snapshot_view = "RAG search".into();
        app.snapshot = Some(json!({"success":true,"desktop_reranker_requested":false,"reranked":false,
            "component_status":{"reranker":"NOT_REQUESTED"},"results":[{"path":"src/previous.py","text":"synthetic"}]}));
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.data_mut(|data| {
            data.insert_temp(knowledge_search_query_id(app.scope_id, true), app.knowledge_query.clone());
            data.insert_temp(knowledge_rag_choice_id(app.scope_id, true), false);
        });
        let frame = |app: &Desktop| rendered_text(&crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 900.0))),
            ..Default::default()
        }, |ui| app.knowledge_rag_search_results(ui)));
        assert!(frame(&app).contains("src/previous.py"));
        ctx.data_mut(|data| data.insert_temp(knowledge_rag_choice_id(app.scope_id, false), true));
        let stale = frame(&app);
        assert!(stale.contains("Ranking option changed. Search again to refresh these results."));
        assert!(!stale.contains("src/previous.py"));
        ctx.data_mut(|data| data.insert_temp(knowledge_rag_choice_id(app.scope_id, true), true));
        assert!(!frame(&app).contains("src/previous.py")); // mismatched bridge receipt
        app.snapshot.as_mut().unwrap().as_object_mut().unwrap().remove("desktop_reranker_requested");
        assert!(frame(&app).contains("The selected ranking option could not be confirmed."));
        assert!(!frame(&app).contains("src/previous.py"));
        app.snapshot.as_mut().unwrap()["desktop_reranker_requested"] = json!(true);
        let settled = frame(&app);
        assert!(settled.contains("src/previous.py") && settled.contains("Requested model reranker unavailable"));
        assert!(!settled.contains("Model reranking not requested"));
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn indexed_search_uses_shared_search_action_in_english_and_czech() {
        for (locale, width) in [
            (crate::settings::Locale::English, 800.0),
            (crate::settings::Locale::Czech, 1200.0),
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            app.knowledge_query = "preview mesh".into();
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            context.data_mut(|data| {
                data.insert_temp(knowledge_search_source_id(app.scope_id), true)
            });
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| app.knowledge_search(ui, &context),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(translations::text(locale, "Run search"))
            }));
            assert!(app.operations.is_empty());
        }
        assert_eq!(
            knowledge_rag_result_path(
                crate::settings::Locale::English,
                "C:\\repo",
                "C:\\repo\\..\\secret.txt"
            ),
            "Path is outside the selected project"
        );
        assert_eq!(
            knowledge_rag_result_path(crate::settings::Locale::English, "/repo", "../outside.txt"),
            "Path is outside the selected project"
        );
    }

    #[test]
    fn indexed_search_keyboard_rejects_empty_and_oversized_queries() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            for query in [String::new(), "x".repeat(2001)] {
                let mut app = browse_fixture();
                app.locale = locale;
                app.knowledge_query = query;
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                ctx.data_mut(|data| data.insert_temp(knowledge_search_source_id(app.scope_id), true));
                let frame = |app: &mut Desktop, events| {
                    crate::run_ui_frame(&ctx, egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0))),
                        events, ..Default::default()
                    }, |ui| app.knowledge_search(ui, &ctx))
                };
                let _ = frame(&mut app, vec![]);
                ctx.memory_mut(|memory| memory.request_focus(egui::Id::unique(("knowledge_query_input", app.scope_id, true))));
                let _ = frame(&mut app, vec![]);
                assert!(ctx.memory(|memory| memory.has_focus(egui::Id::unique(("knowledge_query_input", app.scope_id, true)))));
                let _ = frame(&mut app, vec![egui::Event::Key {
                    key: egui::Key::Enter, physical_key: Some(egui::Key::Enter), pressed: true,
                    repeat: false, modifiers: egui::Modifiers::NONE,
                }]);
                assert!(app.pending.is_none() && app.operations.is_empty());
            }
        }
    }

    #[test]
    fn rag_search_distinguishes_empty_failed_and_incomplete_responses() {
        for (response, expected, absent) in [
            (
                json!({"success":true,"results":[]}),
                "No indexed content matched this query.",
                "Indexed content search failed.",
            ),
            (
                json!({"success":false,"error":"Hub unavailable"}),
                "Indexed content search failed.",
                "No indexed content matched this query.",
            ),
            (
                json!({"success":true}),
                "The search response did not include a result list.",
                "No indexed content matched this query.",
            ),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.snapshot_view = "RAG search".into();
            app.snapshot = Some(response);
            let context = egui::Context::default();
            theme::install(&context);
            let output = crate::run_ui_frame(&context, egui::RawInput::default(), |ui| {
                app.knowledge_rag_search_results(ui)
            });
            let text = rendered_text(&output);
            assert!(
                text.contains(translations::text(app.locale, expected)),
                "{text}"
            );
            assert!(
                !text.contains(translations::text(app.locale, absent)),
                "{text}"
            );
        }
    }

    #[test]
    fn knowledge_review_target_shows_full_labeled_root_and_record_id_on_narrow_screen() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = browse_fixture();
            app.locale = locale;
            let root = r"C:\Projects\Customer portal\API gateway integration\service layer\beta\Shared";
            let record_id = "a".repeat(64);
            app.repo = root.into();
            app.knowledge_workflow.editor.preview = Some(editor::Preview {
                digest: "b".repeat(64),
                record: json!({
                    "id": record_id,
                    "payload": {
                        "title": "Reviewed declaration",
                        "statement": "Preserve the exact reviewed target."
                    }
                }),
                revision: "revision-1".into(),
                writable: true,
            });
            let context = egui::Context::default();
            theme::install(&context);
            let frame = |app: &mut Desktop| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(390.0, 620.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.knowledge_editor(ui, &context),
                )
            };
            let _ = frame(&mut app);
            let output = frame(&mut app);
            let text = rendered_text(&output);
            assert!(text.contains(translations::text(locale, "Project root")));
            assert!(text.contains(translations::text(locale, "Record")));
            assert!(text.contains(root), "full root missing at {locale:?}: {text}");
            assert!(text.contains(&record_id), "full record ID missing at {locale:?}");
            assert!(text.contains(translations::text(locale, "Back to editing")));
            assert!(text.contains(translations::text(locale, "Save reviewed record")));
            assert!(!text.contains(&format!("{root} · {record_id}")));

            for value in [root, record_id.as_str()] {
                let bounds = rendered_text_bounds(&output, value)
                    .unwrap_or_else(|| panic!("missing visible target value at {locale:?}"));
                assert!(bounds.left() >= 0.0 && bounds.right() <= 390.0, "{bounds:?}");
                assert!(bounds.height() > 14.0, "full value should wrap instead of truncating: {bounds:?}");
            }
        }
    }
}
