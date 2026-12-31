//! End-to-end benchmark results using the measurements and evidence returned by the Hub.
use super::super::*;

#[path = "i18n/benchmark_results.rs"]
mod translations;

const MAX_CASES: usize = 32;
const PREVIEW_CHARS: usize = 8192;

const OPERATIONS: &[(&str, &str, &str, &str)] = &[
    ("Hardware benchmark", "Measure model speed", "Measure response timing, output rate and observed memory for one model.", "Runs inference"),
    ("Evaluation suite", "Check model output", "Run the two built-in completion cases and inspect their output and quality checks.", "Runs inference"),
    ("Compare model routes", "Compare two routes", "Send the same prompt through the automatic and high-complexity routes.", "Runs two inference requests"),
    ("Prompt evaluation", "Preview a prompt", "Expand template variables and estimate the resulting prompt size locally.", "Local preview"),
    ("Evaluation drift", "Check for regression", "Run the built-in suite using the configured model, compare its saved history and record this result.", "Runs inference and saves history"),
    ("Evaluation report", "Compare Hub on/off", "Review matched task outcomes, measured quality and the server's evaluation gate.", "Reads existing evidence"),
    ("Record evaluation result", "Record a task result", "Add a measured Hub-on or Hub-off outcome to a matched task comparison.", "Records evaluation evidence"),
];

pub(super) fn operation_title(locale: crate::settings::Locale, operation: &str) -> String {
    OPERATIONS
        .iter()
        .find(|row| row.0 == operation)
        .map_or_else(
            || operation.to_owned(),
            |row| translations::text(locale, row.1).to_owned(),
        )
}

pub(super) fn prompt_variables_error(text: &str) -> Option<&'static str> {
    if text.chars().count() > 16_384 {
        return Some("Variables must contain at most 16,384 characters.");
    }
    let Ok(value) = serde_json::from_str::<Value>(text) else {
        return Some("Enter a valid JSON object, for example {\"name\": \"Ada\"}.");
    };
    let Some(values) = value.as_object() else {
        return Some("Variables must be a JSON object.");
    };
    if values.len() > 32 {
        return Some("Use at most 32 variables.");
    }
    for (name, value) in values {
        if !(1..=128).contains(&name.chars().count()) {
            return Some("Variable names must contain 1–128 characters.");
        }
        if !matches!(value, Value::String(_) | Value::Number(_) | Value::Bool(_)) {
            return Some("Variable values must be text, numbers or booleans; nested objects, arrays and null are unsupported.");
        }
        if value
            .as_str()
            .is_some_and(|text| text.chars().count() > 2048)
        {
            return Some("Each text value must contain at most 2,048 characters.");
        }
    }
    None
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ResultKind {
    Hardware,
    Suite,
    Prompt,
    Drift,
}

fn result_kind(view: &str) -> Option<ResultKind> {
    match view {
        "Run hardware benchmark" => Some(ResultKind::Hardware),
        "Run evaluation suite" => Some(ResultKind::Suite),
        "Evaluate prompt template" => Some(ResultKind::Prompt),
        "Run evaluation drift" => Some(ResultKind::Drift),
        _ => None,
    }
}

fn preview(text: &str) -> &str {
    text.char_indices()
        .nth(PREVIEW_CHARS)
        .map_or(text, |(at, _)| &text[..at])
}

fn scalar(value: &Value) -> String {
    match value {
        Value::String(value) if !value.is_empty() => preview(value).into(),
        Value::Number(value) => value.to_string(),
        Value::Bool(true) => "Yes".into(),
        Value::Bool(false) => "No".into(),
        _ => "Not reported".into(),
    }
}

fn measured(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
}

fn count(value: &Value) -> String {
    value
        .as_u64()
        .map_or_else(|| "Not reported".into(), |value| value.to_string())
}

fn number(value: &Value, suffix: &str) -> String {
    measured(value).map_or_else(
        || "Not reported".into(),
        |value| format!("{value:.1}{suffix}"),
    )
}

fn ratio(summary: &Value, key: &str, locale: crate::settings::Locale) -> String {
    if summary["benchmark_valid"] == false || summary["role_mismatch"] == true {
        return translations::text(locale, "Not graded").into();
    }
    match (summary[key].as_u64(), summary["total"].as_u64()) {
        (Some(passed), Some(total)) if total > 0 && passed <= total => {
            format!(
                "{passed} / {total} · {:.1}%",
                passed as f64 / total as f64 * 100.0
            )
        }
        _ => translations::text(locale, "Not reported").into(),
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum TokenBasis {
    Backend,
    Estimated,
    Unknown,
}

fn token_basis(result: &Value) -> TokenBasis {
    if result["token_count_estimated"] == true
        && result["token_count_method"] == "whitespace_token_estimate_not_model_tokenization"
    {
        TokenBasis::Estimated
    } else if result["token_count_estimated"] == false
        && result["token_count_method"] == "backend_eval_count"
    {
        TokenBasis::Backend
    } else {
        TokenBasis::Unknown
    }
}

/// The suite producer returns these counts even when execution fails.
/// A failed operation is not a valid quality comparison, but its captured
/// per-case evidence remains useful when the receipt is internally consistent.
fn suite_attempt_counts(summary: &Value) -> Option<(u64, u64)> {
    let total = summary["total"].as_u64()?;
    let attempted = summary["attempted"].as_u64()?;
    let not_run = summary["not_run"].as_u64()?;
    (total > 0 && attempted <= total && not_run == total - attempted)
        .then_some((attempted, not_run))
}

fn failed_suite_evidence_returned(result: &Value) -> bool {
    if result["success"] != false || result["summary"]["benchmark_valid"] != false {
        return false;
    }
    let Some((attempted, _)) = suite_attempt_counts(&result["summary"]) else {
        return false;
    };
    result["cases"].as_array().is_some_and(|cases| {
        usize::try_from(attempted).ok() == Some(cases.len())
    })
}

fn incomplete_case_output_note(case: &Value) -> Option<&'static str> {
    if case["output_truncated"] == true {
        Some("The runtime reported truncated model output; completion was not confirmed.")
    } else if case["partial"] == true {
        Some("The runtime reported a partial response; completion was not confirmed.")
    } else if case["error"] == "Evaluation did not return a confirmed complete response" {
        Some("Response completion was not confirmed.")
    } else {
        None
    }
}

fn case_state(case: &Value) -> &'static str {
    if case["outcome_unknown"] == true || case["in_progress"] == true {
        "Outcome unknown"
    } else if case["request_not_sent"] == true || case["operation_not_started"] == true {
        "Not started"
    } else if case["status"] == "role_mismatch" {
        "Role mismatch"
    } else if case["status"] == "unavailable" {
        "Unavailable"
    } else if case["status"] == "error"
        || case
            .get("error")
            .is_some_and(|value| !value.is_null() && value != "")
    {
        "Execution failed"
    } else if case["passed"] == true {
        "Expected text found"
    } else if case["passed"] == false {
        "Expected text missing"
    } else {
        "Outcome not reported"
    }
}

fn operation_state(result: &Value) -> &'static str {
    if result["outcome_unknown"] == true || result["in_progress"] == true {
        "Outcome unknown"
    } else if result["request_not_sent"] == true || result["operation_not_started"] == true {
        "Not started"
    } else if result["success"] == false {
        "Operation failed"
    } else if result["success"] == true {
        "Result returned"
    } else {
        "Outcome not reported"
    }
}

fn field(ui: &mut egui::Ui, locale: crate::settings::Locale, title: &'static str, value: String) {
    let value = if value == "Not reported" {
        translations::text(locale, "Not reported").to_owned()
    } else {
        value
    };
    ui.horizontal_wrapped(|ui| {
        ui.small(translations::text(locale, title));
        ui.add(egui::Label::new(value).wrap());
    });
}

fn metrics(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    values: &[(&'static str, String, &'static str)],
) {
    metrics_with_tracks(ui, locale, values, &[]);
}

fn metrics_with_tracks(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    values: &[(&'static str, String, &'static str)],
    tracks: &[Option<f32>],
) {
    let compact = ui.available_width() < 900.0;
    let columns = if !compact {
        4
    } else if ui.available_width() >= 560.0 {
        2
    } else {
        1
    };
    ui.columns(columns.min(values.len()), |columns| {
        let count = columns.len();
        for (index, (label, value, detail)) in values.iter().enumerate() {
            let ui = &mut columns[index % count];
            let value = if value == "Not reported" {
                translations::text(locale, "Not reported")
            } else {
                value
            };
            let fraction = tracks.get(index).copied().flatten();
            let color = theme::series_color(ui, [0, 2, 1][index % 3]);
            if compact {
                ui.spacing_mut().item_spacing.y = 4.0;
                theme::card(ui)
                    .inner_margin(egui::Margin::symmetric(10, if fraction.is_some() { 3 } else { 6 }))
                    .show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.spacing_mut().item_spacing.y = 2.0;
                        ui.horizontal_wrapped(|ui| {
                            ui.add(
                                egui::Label::new(
                                    egui::RichText::new(translations::text(locale, label))
                                        .size(11.0)
                                        .color(theme::muted(ui)),
                                )
                                .wrap(),
                            )
                            .on_hover_text(translations::text(locale, detail));
                            ui.add(egui::Label::new(theme::title(value, 18.0)).wrap())
                                .on_hover_text(format!(
                                    "{}: {value}\n{}",
                                    translations::text(locale, label),
                                    translations::text(locale, detail)
                                ));
                        });
                        if let Some(fraction) = fraction {
                            theme::progress_track(ui, fraction, ui.available_width(), color);
                        }
                    });
            } else {
                theme::metric(
                    ui,
                    translations::text(locale, label),
                    value,
                    translations::text(locale, detail),
                    color,
                );
                if let Some(fraction) = fraction {
                    theme::progress_track(ui, fraction, ui.available_width(), color);
                } else {
                    ui.add_space(10.0);
                }
            }
        }
    });
}

fn error_details(ui: &mut egui::Ui, result: &Value, locale: crate::settings::Locale) {
    let explanation = match result["error_code"].as_str() {
        Some("invalid_eval_history") => {
            Some("The saved evaluation history could not be read or validated.")
        }
        Some("invalid_eval_result") => {
            Some("The suite did not return valid, completed evidence for a regression comparison.")
        }
        Some("eval_history_write_failed") => {
            Some("Saving the new evaluation history was not confirmed.")
        }
        _ => None,
    };
    if let Some(explanation) = explanation {
        ui.add(egui::Label::new(translations::text(locale, explanation)).wrap());
    }
    for (title, key) in [
        ("Error", "error"),
        ("Explanation", "message"),
        ("Error code", "error_code"),
        ("Scheduler state", "scheduler_state"),
        ("Wait reason", "wait_reason"),
        ("VRAM admission", "vram_admission"),
        ("VRAM admission phase", "vram_admission_phase"),
        ("VRAM estimate source", "vram_estimate_source"),
        ("Required VRAM (bytes)", "vram_required_bytes"),
        (
            "Incremental VRAM (bytes)",
            "vram_incremental_required_bytes",
        ),
        ("Available VRAM (bytes)", "vram_available_bytes"),
        (
            "VRAM admission budget (bytes)",
            "vram_admission_budget_bytes",
        ),
        ("Job", "job_id"),
    ] {
        if result
            .get(key)
            .is_some_and(|value| !value.is_null() && value != "")
        {
            field(ui, locale, title, scalar(&result[key]));
        }
    }
    if operation_state(result) == "Outcome unknown" {
        ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, "The operation may still be running. Inspect the recorded request before deciding whether to run it again."));
    }
}

#[derive(Debug, PartialEq, Eq)]
enum Destination {
    Trace(String),
    Request(String),
}

fn trace_destination(result: &Value) -> Option<Destination> {
    result["trace_id"]
        .as_str()
        .filter(|id| !id.trim().is_empty())
        .map(|id| Destination::Trace(id.into()))
        .or_else(|| {
            result["request_id"]
                .as_str()
                .filter(|id| !id.trim().is_empty())
                .map(|id| Destination::Request(id.into()))
        })
}

fn trace_button(
    ui: &mut egui::Ui,
    result: &Value,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<Destination> {
    let destination = trace_destination(result)?;
    let (field, id) = match &destination {
        Destination::Trace(id) => ("trace_id", id),
        Destination::Request(id) => ("request_id", id),
    };
    let title = translations::text(locale, "Inspect request trace");
    let accessible_name = format!("{title} · {field}: {id}");
    let response = ui.add_enabled(enabled, egui::Button::new(title))
        .on_hover_text(accessible_name.as_str());
    response.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Button, ui.is_enabled() && enabled, accessible_name.as_str(),
        )
    });
    response.clicked().then_some(destination)
}

fn text_block(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    text: Option<&str>,
    source_truncated: bool,
    id: &str,
) {
    ui.horizontal_wrapped(|ui| {
        ui.label(theme::title(title, 14.0));
        if let Some(text) = text {
            if ui
                .small_button(translations::text(locale, "Copy captured text"))
                .clicked()
            {
                ui.ctx().copy_text(text.to_owned());
            }
        }
    });
    let Some(text) = text else {
        ui.small(translations::text(
            locale,
            "No text was returned for this field.",
        ));
        return;
    };
    if source_truncated {
        ui.small(translations::text(
            locale,
            "The Hub returned a shortened excerpt. Copy contains that captured excerpt.",
        ));
    }
    let displayed = preview(text);
    if displayed.len() < text.len() {
        ui.small(translations::text(
            locale,
            "Preview shortened for display. Copy keeps all text returned by the Hub.",
        ));
    }
    if text.is_empty() {
        ui.small(translations::text(locale, "The captured text is empty."));
    }
    egui::ScrollArea::vertical()
        .id_salt(id)
        .max_height(280.0)
        .show(ui, |ui| {
            ui.add(egui::Label::new(egui::RichText::new(displayed).monospace().size(12.0)).wrap());
        });
}

pub(super) fn output_rate(result: &Value, locale: crate::settings::Locale) -> (&'static str, String, &'static str) {
    let (label, unit, detail) = match token_basis(result) {
        TokenBasis::Backend => ("Generation speed", "tokens/s", "Backend output token count"),
        TokenBasis::Estimated => ("Estimated output rate", "est. words/s", "Whitespace estimate, not model tokenization"),
        TokenBasis::Unknown => ("Reported output rate", "units/s", "Token-count basis not reported"),
    };
    let value = measured(&result["tokens_per_second"]).map_or_else(
        || translations::text(locale, "Not reported").into(),
        |value| format!("{value:.1} {}", translations::text(locale, unit)),
    );
    (translations::text(locale, label), value, translations::text(locale, detail))
}

fn reported_sha256(value: &Value) -> Option<&str> {
    value
        .as_str()
        .filter(|value| value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit()))
}

fn hardware_identity_fields(
    result: &Value,
    locale: crate::settings::Locale,
) -> Vec<(&'static str, String)> {
    let unavailable = || translations::text(locale, "Not reported").to_owned();
    let mut fields = Vec::new();
    // An installed digest is reported by the backend, not necessarily a hash
    // of weights independently read from the execution process.
    if matches!(
        result["model_digest_status"].as_str(),
        Some("backend_reported_installed" | "owned_magnitude_verified")
    ) {
        fields.push((
            "Reported installed model SHA-256",
            reported_sha256(&result["model_digest"])
                .map(str::to_owned)
                .unwrap_or_else(unavailable),
        ));
    }
    let request = &result["request_identity"];
    if request.is_object() {
        fields.push((
            "Requested prompt SHA-256",
            reported_sha256(&request["prompt_sha256"])
                .map(str::to_owned)
                .unwrap_or_else(unavailable),
        ));
        fields.push((
            "Requested output token limit",
            request["max_output_tokens"]
                .as_u64()
                .filter(|count| *count > 0)
                .map(|count| count.to_string())
                .unwrap_or_else(unavailable),
        ));
        fields.push((
            "Requested thinking",
            match request["thinking"].as_bool() {
                Some(true) => translations::text(locale, "Yes").into(),
                Some(false) => translations::text(locale, "No").into(),
                None => unavailable(),
            },
        ));
    }
    let execution = &result["execution_identity"];
    if execution.is_object() {
        for (label, key) in [
            ("Reported execution provider", "provider"),
            ("Reported execution quantization", "quantization"),
            ("Reported execution device", "device"),
            ("Reported runtime version", "runtime_version"),
        ] {
            fields.push((
                label,
                execution[key]
                    .as_str()
                    .filter(|value| !value.trim().is_empty())
                    .map(|value| preview(value).into())
                    .unwrap_or_else(unavailable),
            ));
        }
    }
    fields
}

fn hardware_result(ui: &mut egui::Ui, result: &Value, locale: crate::settings::Locale) {
    let (speed_label, speed_value, basis_detail) = output_rate(result, locale);
    let first_token = if result["streaming"] == false {
        translations::text(locale, "Not measured").into()
    } else {
        number(&result["ttft_ms"], " ms")
    };
    metrics(
        ui,
        locale,
        &[
            (
                "First visible token",
                first_token,
                "Measured only with streamed output",
            ),
            (
                "Full call latency",
                number(&result["call_latency_ms"], " ms"),
                "Queue wait is shown separately",
            ),
            (
                speed_label,
                speed_value,
                basis_detail,
            ),
            (
                "Output count",
                count(&result["tokens_generated"]),
                basis_detail,
            ),
        ],
    );
    let requested = result["requested_context_tokens"].as_u64().filter(|n| *n > 0);
    let observed = result["loaded_model_context_tokens"].as_u64().filter(|n| *n > 0);
    if let (Some(target), Some(actual)) = (requested, observed) {
        if target != actual {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                format!("{} · {actual} / {target}",
                    translations::text(locale, "Different context · observed / requested")),
            );
        }
    } else {
        ui.small(translations::text(locale, "Cannot compare context sizes"));
    }
    if result
        .get("measurement_warning")
        .is_some_and(|value| !value.is_null() && value != "")
    {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            format!(
                "{}: {}",
                translations::text(locale, "Measurement limitation"),
                crate::records::localized_column_label(
                    locale,
                    &scalar(&result["measurement_warning"]),
                )
            ),
        );
    }
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        theme::section_heading(
            ui,
            translations::text(locale, "Measurement details"),
            translations::text(locale, "Speed measurements do not establish task quality"),
        );
        for (label, key) in [
            ("Queue wait", "queue_wait_ms"),
            ("Generation duration", "generation_duration_ms"),
            ("Model load", "load_duration_ms"),
            ("Prompt processing", "prompt_eval_duration_ms"),
        ] {
            field(ui, locale, label, number(&result[key], " ms"));
        }
        field(
            ui,
            locale,
            "Prompt tokens",
            count(&result["prompt_eval_count"]),
        );
        field(
            ui,
            locale,
            "Prompt token basis",
            if result["prompt_eval_count_method"] == "backend_prompt_eval_count" {
                "Backend prompt token count".into()
            } else {
                scalar(&result["prompt_eval_count_method"])
            },
        );
        field(
            ui,
            locale,
            "Prompt processing rate",
            number(&result["prefill_tokens_per_second"], " tokens/s"),
        );
        let score = measured(&result["hardware_score"])
            .filter(|score| *score <= 100.0)
            .map_or_else(
                || translations::text(locale, "Not reported").into(),
                |score| format!("{score:.1} / 100"),
            );
        field(ui, locale, "Composite speed score", score);
        field(ui, locale, "Backend", scalar(&result["backend_provider"]));
        if result.get("requested_context_tokens").is_some() {
            ui.separator();
            field(
                ui,
                locale,
                "Requested context",
                count(&result["requested_context_tokens"]),
            );
            field(
                ui,
                locale,
                "Observed model context",
                count(&result["loaded_model_context_tokens"]),
            );
            let qualification = match result["context_qualification_status"].as_str() {
                Some("verified") => {
                    translations::text(locale, "Verified against observed context").into()
                }
                Some("below_requested") => {
                    translations::text(locale, "Observed context is below the request").into()
                }
                Some("unknown") => translations::text(locale, "Not verified").into(),
                _ => scalar(&result["context_qualification_status"]),
            };
            field(ui, locale, "Context qualification", qualification);
        }
        if result["context_recovery"].is_object() {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(locale, "Context recovery was reported for this run."),
            );
            for (title, key) in [
                ("Original context", "original_num_ctx"),
                ("Effective context", "effective_num_ctx"),
                ("Input truncated", "input_truncated"),
                ("Device changed", "device_changed"),
                ("Recovery reason", "reason"),
            ] {
                field(ui, locale, title, scalar(&result["context_recovery"][key]));
            }
        }
        ui.separator();
        let model_memory = if result["loaded_model_vram_status"] == "observed_loaded_model" {
            measured(&result["loaded_model_vram_bytes"]).filter(|bytes| *bytes > 0.0)
        } else {
            None
        };
        field(
            ui,
            locale,
            "Observed model VRAM",
            model_memory.map_or_else(
                || translations::text(locale, "Not reported").into(),
                |bytes| format!("{:.1} MiB", bytes / 1_048_576.0),
            ),
        );
        let peak = measured(&result["peak_vram_bytes"]);
        field(
            ui,
            locale,
            "Sampled peak VRAM",
            peak.map_or_else(
                || translations::text(locale, "Not reported").into(),
                |bytes| format!("{:.1} MiB", bytes / 1_048_576.0),
            ),
        );
        field(
            ui,
            locale,
            "Peak memory scope",
            if result["peak_vram_scope"] == "device_wide_sampled_during_inference" {
                translations::text(locale, "Whole device during inference").into()
            } else {
                scalar(&result["peak_vram_scope"])
            },
        );
        field(
            ui,
            locale,
            "Installed model identity",
            scalar(&result["model_digest_status"]),
        );
        let identity = hardware_identity_fields(result, locale);
        if !identity.is_empty() {
            ui.separator();
            for (label, value) in identity {
                field(ui, locale, label, value);
            }
        }
    });
}

#[derive(Clone, Default)]
struct CaseFilter {
    query: String,
    attention_only: bool,
}

fn case_matches(case: &Value, filter: &CaseFilter) -> bool {
    if filter.attention_only
        && case_state(case) == "Expected text found"
        && case["style_quality"]["quality_pass"] == true
    {
        return false;
    }
    let query = filter.query.trim().to_lowercase();
    query.is_empty()
        || [
            "case_id",
            "model",
            "status",
            "error",
            "response_preview",
            "response_text",
        ]
        .iter()
        .any(|key| {
            case[*key]
                .as_str()
                .is_some_and(|text| text.to_lowercase().contains(&query))
        })
}

fn suite_summary(ui: &mut egui::Ui, summary: &Value, locale: crate::settings::Locale) {
    if summary["benchmark_valid"] == false || summary["role_mismatch"] == true {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(
                locale,
                "This run is not a valid quality comparison. Review the case reasons below.",
            ),
        );
    } else if summary["benchmark_valid"] != true {
        ui.small(translations::text(
            locale,
            "Benchmark validity was not reported.",
        ));
    }
    let tracks = ["passed", "quality_passed", "execution_failures"].map(|key| {
        if summary["benchmark_valid"] != true || summary["role_mismatch"] == true {
            return None;
        }
        let total = summary["total"].as_u64()?;
        let n = summary[key].as_u64()?;
        (total > 0 && n <= total).then(|| (n as f64 / total as f64) as f32)
    });
    metrics_with_tracks(
        ui,
        locale,
        &[
            (
                "Expected-text checks",
                ratio(summary, "passed", locale),
                "Passed / all requested cases",
            ),
            (
                "Quality checks",
                ratio(summary, "quality_passed", locale),
                "Passed / all requested cases",
            ),
            (
                "Execution failures",
                count(&summary["execution_failures"]),
                "Cases that could not execute",
            ),
            (
                "Total cases",
                count(&summary["total"]),
                "Reported by the suite",
            ),
        ],
        &tracks,
    );
    if summary["benchmark_valid"] == false {
        if let Some((attempted, not_run)) = suite_attempt_counts(summary) {
            ui.horizontal_wrapped(|ui| {
                field(ui, locale, "Cases attempted", attempted.to_string());
                field(ui, locale, "Cases not run", not_run.to_string());
            });
        }
    }
    let explanation = "Quality checks cover expected text, concision and style rules. Failed and unavailable cases remain in the suite denominator.";
    if ui.available_width() < 900.0 {
        ui.small(translations::text(
            locale,
            "Checks: expected text, concision and style. All cases remain in the denominator.",
        ))
        .on_hover_text(translations::text(locale, explanation));
    } else {
        ui.small(translations::text(locale, explanation));
    }
}

fn case_card(
    ui: &mut egui::Ui,
    case: &Value,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<Destination> {
    let mut destination = None;
    let state = case_state(case);
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(scalar(&case["case_id"]), 15.0));
            let color = match state {
                "Expected text found" => theme::status_color(ui, Some(true)),
                "Outcome unknown" | "Not started" | "Role mismatch" => ui.visuals().warn_fg_color,
                "Outcome not reported" => theme::muted(ui),
                _ => ui.visuals().error_fg_color,
            };
            theme::badge(ui, translations::text(locale, state), color);
            ui.small(format!(
                "{} · {}",
                scalar(&case["model"]),
                number(&case["duration_ms"], " ms")
            ));
        });
        error_details(ui, case, locale);
        let incomplete = incomplete_case_output_note(case);
        if let Some(note) = incomplete {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(locale, note));
        }
        if let Some(link) = trace_button(ui, case, enabled, locale) {
            destination = Some(link);
        }
        let show = state != "Expected text found" || case["style_quality"]["quality_pass"] != true;
        egui::CollapsingHeader::new(translations::text(locale, "Captured output and checks"))
            .default_open(show)
            .show(ui, |ui| {
                let full = case["response_text"].as_str();
                let text = full.or_else(|| case["response_preview"].as_str());
                let truncated = if full.is_some() {
                    case["response_text_truncated"] == true
                } else {
                    case["response_preview_truncated"] == true
                };
                text_block(
                    ui, locale, translations::text(locale, "Model output"), text, truncated, "case_output",
                );
                let case_count = |value: &Value| {
                    value.as_u64().map_or_else(
                        || translations::text(locale, "Not reported").to_owned(),
                        |count| count.to_string(),
                    )
                };
                ui.horizontal_wrapped(|ui| {
                    ui.small(
                        translations::text(locale, "Response characters: {}")
                            .replace("{}", &case_count(&case["response_chars"])),
                    );
                    ui.small(
                        translations::text(locale, "Estimated response tokens: {}")
                            .replace("{}", &case_count(&case["response_tokens_est"])),
                    );
                });
                if case["style_quality"].is_object() {
                    ui.separator();
                    if incomplete.is_some() {
                        ui.small(translations::text(
                            locale,
                            "These checks describe the captured response, not a confirmed completed answer.",
                        ));
                    }
                    for (title, key, inverted) in [
                        ("Contains expected text", "contains_expected", false),
                        ("Exact expected text", "exact_expected", false),
                        ("No generic filler", "generic_filler", true),
                        ("Concise", "concise", false),
                        ("Citation precision", "citation_precision", false),
                        (
                            "Required citations present",
                            "required_citations_present",
                            false,
                        ),
                        (
                            "Forbidden phrases absent",
                            "forbidden_phrases_absent",
                            false,
                        ),
                        ("Combined quality check", "quality_pass", false),
                    ] {
                        if let Some(value) = case["style_quality"][key].as_bool() {
                            field(
                                ui,
                                locale,
                                title,
                                translations::text(
                                    locale,
                                    if value != inverted { "Pass" } else { "Fail" },
                                ).to_owned(),
                            );
                        }
                    }
                } else {
                    ui.small(translations::text(
                        locale,
                        "Detailed quality checks were not returned for this case.",
                    ));
                }
            });
    });
    destination
}

fn suite_result(
    ui: &mut egui::Ui,
    result: &Value,
    filter: &mut CaseFilter,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<Destination> {
    suite_summary(ui, &result["summary"], locale);
    let Some(cases) = result["cases"].as_array().filter(|cases| !cases.is_empty()) else {
        theme::empty_state(
            ui,
            translations::text(locale, "Case evidence unavailable"),
            translations::text(
                locale,
                "The Hub did not return per-case results for this run.",
            ),
        );
        return None;
    };
    ui.add_space(6.0);
    if ui.available_width() >= 900.0 {
        theme::section_heading(
            ui,
            translations::text(locale, "Case results"),
            translations::text(
                locale,
                "Inspect failures, captured output and the checks behind each result",
            ),
        );
    }
    let input_width = (ui.available_width() - 300.0).clamp(110.0, 240.0);
    ui.horizontal_wrapped(|ui| {
        let label = ui.label(translations::text(locale, "Search cases"));
        ui.add(
            egui::TextEdit::singleline(&mut filter.query)
                .char_limit(256)
                .desired_width(input_width),
        )
        .labelled_by(label.id);
        ui.checkbox(
            &mut filter.attention_only,
            translations::text(locale, "Needs attention"),
        );
    });
    let matches: Vec<_> = cases
        .iter()
        .enumerate()
        .filter(|(_, case)| case_matches(case, filter))
        .collect();
    ui.small(
        translations::text(locale, "{matching} matching · {returned} case records returned")
            .replace("{matching}", &matches.len().to_string())
            .replace("{returned}", &cases.len().to_string()),
    );
    let mut destination = None;
    for (index, case) in matches.iter().take(MAX_CASES) {
        let link = ui
            .push_id(("evaluation_case", *index), |ui| {
                case_card(ui, case, enabled, locale)
            })
            .inner;
        if link.is_some() {
            destination = link;
        }
        ui.add_space(8.0);
    }
    if matches.is_empty() {
        ui.small(translations::text(locale, "No case matches these filters."));
    }
    if matches.len() > MAX_CASES {
        ui.small(translations::text(
            locale,
            "Showing the first 32 matching cases. Narrow the search to inspect another case.",
        ));
    }
    destination
}

fn prompt_result(ui: &mut egui::Ui, result: &Value, locale: crate::settings::Locale) {
    metrics(
        ui,
        locale,
        &[(
            "Estimated prompt tokens",
            count(&result["token_estimate"]),
            "Text estimate from template expansion",
        )],
    );
    ui.small(translations::text(locale, "This result contains template expansion and a token estimate; model quality has not been evaluated."));
    if let Some(variables) = result["variables_applied"].as_array() {
        ui.horizontal_wrapped(|ui| {
            ui.small(translations::text(locale, "Supplied variable names:"));
            if variables.is_empty() {
                ui.small(translations::text(locale, "None"));
            }
            for variable in variables.iter().take(32).filter_map(Value::as_str) {
                theme::badge(ui, preview(variable), theme::muted(ui));
            }
        });
    } else {
        ui.small(translations::text(
            locale,
            "Supplied variable names were not returned.",
        ));
    }
    ui.add_space(10.0);
    let count = if ui.available_width() >= 800.0 { 2 } else { 1 };
    ui.columns(count, |columns| {
        for (index, (label, key)) in [
            ("Template", "template"),
            ("Rendered prompt", "rendered_prompt"),
        ]
        .into_iter()
        .enumerate()
        {
            let ui = &mut columns[index % count];
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                text_block(
                    ui,
                    locale,
                    translations::text(locale, label),
                    result[key].as_str(),
                    false,
                    key,
                );
            });
            ui.add_space(12.0);
        }
    });
}

fn pass_rate(value: &Value) -> String {
    measured(value).filter(|rate| *rate <= 1.0).map_or_else(
        || "Not reported".into(),
        |rate| {
            let rounded = format!("{:.1}%", rate * 100.0);
            // Do not turn a nonterminal measured rate into a displayed endpoint.
            if rate > 0.0 && rounded == "0.0%" {
                "<0.1%".into()
            } else if rate < 1.0 && rounded == "100.0%" {
                ">99.9%".into()
            } else {
                rounded
            }
        },
    )
}

fn pass_rate_locale(value: &Value, locale: crate::settings::Locale) -> String {
    if measured(value).is_some_and(|rate| rate <= 1.0) {
        pass_rate(value)
    } else {
        translations::text(locale, "Not reported").into()
    }
}

fn drift_change_locale(result: &Value, locale: crate::settings::Locale) -> String {
    if result["status"] == "baseline" {
        return translations::text(locale, "No previous run").into();
    }
    let rate = |key: &str| measured(&result[key]).filter(|v| *v <= 1.0);
    if let (Some(before), Some(after), Some(delta)) = (
        rate("previous_pass_rate"),
        rate("current_pass_rate"),
        result["drift_delta"].as_f64(),
    ) {
        if (-1.0..=1.0).contains(&delta) && (after - before - delta).abs() < 0.0005 {
            return format!(
                "{:+.1} {}",
                delta * 100.0,
                translations::text(locale, "percentage points")
            );
        }
    }
    translations::text(locale, "Not reported").into()
}

fn drift_result(ui: &mut egui::Ui, result: &Value, locale: crate::settings::Locale) {
    let status = match result["status"].as_str() {
        Some("baseline") => "Baseline recorded",
        Some("improved") => "Reported improvement",
        Some("regressed") => "Reported regression",
        Some("stable") => "Reported stable",
        _ => "Drift status not reported",
    };
    let color = if result["status"] == "regressed" {
        ui.visuals().error_fg_color
    } else {
        theme::muted(ui)
    };
    theme::badge(ui, translations::text(locale, status), color);
    ui.add_space(10.0);
    let previous = if result["status"] == "baseline" {
        translations::text(locale, "No previous run").into()
    } else {
        pass_rate_locale(&result["previous_pass_rate"], locale)
    };
    let rate = |key: &str| measured(&result[key]).filter(|v| *v <= 1.0).map(|v| v as f32);
    let tracks = [
        rate("current_pass_rate"),
        (result["status"] != "baseline").then(|| rate("previous_pass_rate")).flatten(),
    ];
    metrics_with_tracks(
        ui,
        locale,
        &[
            (
                "Current expected-text rate",
                pass_rate_locale(&result["current_pass_rate"], locale),
                "Current suite result",
            ),
            (
                "Previous expected-text rate",
                previous,
                "Previous sample count was not returned",
            ),
            (
                "Change",
                drift_change_locale(result, locale),
                "Difference between reported pass rates",
            ),
        ],
        &tracks,
    );
    suite_summary(ui, &result["summary"], locale);
    if result["status"] != "baseline" {
        ui.small(translations::text(locale, "Only the suite label is matched. Previous inputs and settings cannot be verified."));
    }
}

impl Desktop {
    pub(super) fn benchmark_operation_chooser(&mut self, ui: &mut egui::Ui) {
        let selected = OPERATIONS
            .iter()
            .find(|row| row.0 == self.benchmark_operation);
        let operation_label = translations::text(self.locale, "Operation");
        let effect = selected.map(|row| translations::text(self.locale, row.3));
        let description = ui
            .horizontal_wrapped(|ui| {
                let operation_label_width = ui.fonts_mut(|fonts| {
                    fonts
                        .layout_no_wrap(
                            operation_label.to_owned(),
                            ui.style().text_styles[&egui::TextStyle::Button].clone(),
                            ui.visuals().text_color(),
                        )
                        .size()
                        .x
                });
                let effect_width = effect.map_or(0.0, |text| {
                    ui.fonts_mut(|fonts| {
                        fonts
                            .layout_no_wrap(
                                text.to_owned(),
                                egui::FontId::proportional(12.0),
                                ui.visuals().text_color(),
                            )
                            .size()
                            .x
                    }) + 22.0
                });
                let reserved_width = operation_label_width
                    + effect_width
                    + ui.spacing().item_spacing.x * 2.0
                    + 6.0;
                let selector_width = (ui.available_width() - reserved_width).clamp(120.0, 360.0);
                egui::ComboBox::from_label(operation_label)
                    .width(selector_width)
                    .selected_text(operation_title(self.locale, &self.benchmark_operation))
                    .show_ui(ui, |ui| {
                        for (key, title, description, _) in OPERATIONS {
                            ui.selectable_value(
                                &mut self.benchmark_operation,
                                (*key).into(),
                                translations::text(self.locale, title),
                            )
                            .on_hover_text(translations::text(self.locale, description));
                        }
                    });
                // Reflect a changed selection in the same frame as the new form.
                OPERATIONS.iter().find(|row| row.0 == self.benchmark_operation)
                    .map(|(operation, _, description, effect)| {
                        let color = match *operation {
                            "Prompt evaluation" | "Evaluation report" => theme::accent(ui),
                            "Record evaluation result" => theme::series_color(ui, 2),
                            _ => ui.visuals().warn_fg_color,
                        };
                        theme::badge(ui, translations::text(self.locale, effect), color);
                        *description
                    })
            })
            .inner;
        if let Some(description) = description {
            ui.add(egui::Label::new(translations::text(self.locale, description)).wrap());
        }
    }

    pub(crate) fn render_benchmark_result(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
    ) -> bool {
        if self.current() != "Benchmark" || self.raw_view {
            return false;
        }
        let Some(kind) = result_kind(&self.snapshot_view) else {
            return false;
        };
        let Some(result) = self.snapshot.as_ref() else {
            return false;
        };
        let (title, subtitle) = match kind {
            ResultKind::Hardware => (
                translations::text(self.locale, "Model speed measurement"),
                translations::text(
                    self.locale,
                    "Timing, token-count basis and runtime evidence from this run",
                ),
            ),
            ResultKind::Suite => (
                translations::text(self.locale, "Model quality check"),
                translations::text(
                    self.locale,
                    "Built-in case checks and the evidence returned for each case",
                ),
            ),
            ResultKind::Prompt => (
                translations::text(self.locale, "Prompt preview"),
                translations::text(
                    self.locale,
                    "Local template expansion and estimated prompt size",
                ),
            ),
            ResultKind::Drift => (
                translations::text(self.locale, "Regression check"),
                translations::text(
                    self.locale,
                    "The current suite compared with its last saved result",
                ),
            ),
        };
        theme::section_heading(ui, title, subtitle);
        let state = operation_state(result);
        ui.horizontal_wrapped(|ui| {
            let color = if state == "Operation failed" {
                ui.visuals().error_fg_color
            } else if state == "Outcome unknown" {
                ui.visuals().warn_fg_color
            } else {
                theme::muted(ui)
            };
            theme::badge(ui, translations::text(self.locale, state), color);
            if let Some(model) = result["model"].as_str() {
                ui.label(preview(model));
            }
            if let Some(suite) = result["suite"].as_str() {
                ui.label(format!(
                    "{}: {}",
                    translations::text(self.locale, "Suite"),
                    preview(suite)
                ));
            }
            if ui
                .small_button(translations::text(self.locale, "Copy result"))
                .clicked()
            {
                if let Ok(text) = serde_json::to_string_pretty(result) {
                    ui.ctx().copy_text(text);
                }
            }
        });
        let mut destination = trace_button(ui, result, self.can_navigate(), self.locale);
        error_details(ui, result, self.locale);
        ui.add_space(12.0);
        if result["success"] == true || (kind == ResultKind::Suite && failed_suite_evidence_returned(result)) {
            match kind {
                ResultKind::Hardware => hardware_result(ui, result, self.locale),
                ResultKind::Suite => {
                    let id = egui::Id::unique((
                        "benchmark_case_filter",
                        self.scope_id,
                        &self.snapshot_view,
                    ));
                    let mut filter =
                        ctx.data_mut(|data| data.get_temp::<CaseFilter>(id).unwrap_or_default());
                    let selected =
                        suite_result(ui, result, &mut filter, self.can_navigate(), self.locale);
                    ctx.data_mut(|data| data.insert_temp(id, filter));
                    if selected.is_some() {
                        destination = selected;
                    }
                }
                ResultKind::Prompt => prompt_result(ui, result, self.locale),
                ResultKind::Drift => drift_result(ui, result, self.locale),
            }
        } else if result["success"] != false && state == "Outcome not reported" {
            theme::empty_state(ui, translations::text(self.locale, "No confirmed result"), translations::text(self.locale, "The response did not establish a completed operation or provide a failure outcome."));
        }
        match destination {
            Some(Destination::Trace(id)) => {
                self.open_linked_trace(ctx, id);
            }
            Some(Destination::Request(id)) => {
                self.open_request_trace_search(ctx, id);
            }
            None => {}
        }
        true
    }
}

#[cfg(test)]
#[path = "benchmark_results_tests.rs"]
mod tests;
