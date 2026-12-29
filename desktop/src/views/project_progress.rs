use super::*;
use crate::settings::Locale;

fn coverage(value: &Value, total: Option<u64>) -> Option<f32> {
    let count = value.as_u64()?;
    let total = total.filter(|n| *n > 0 && count <= *n)?;
    Some(count as f32 / total as f32)
}

// A rounded display must not announce completion while a file is still pending.
fn file_percent(done: u64, total: u64) -> String {
    let percent = done as f64 / total as f64 * 100.0;
    if done < total && percent >= 99.95 {
        ">99.9%".to_owned()
    } else if done > 0 && percent < 0.05 {
        "<0.1%".to_owned()
    } else {
        format!("{percent:.1}%")
    }
}

#[test]
fn file_percent_keeps_the_last_pending_file_visible() {
    assert_eq!(file_percent(2056, 2057), ">99.9%");
    assert_eq!(file_percent(2057, 2057), "100.0%");
    assert_eq!(file_percent(1, 10000), "<0.1%");
    assert_eq!(file_percent(0, 10000), "0.0%");
    assert_eq!(file_percent(1528, 2787), "54.8%");
}

pub(super) fn phase_summary(
    ui: &mut egui::Ui,
    locale: Locale,
    project: &Value,
    done: u64,
    total: u64,
    inventory: Option<&str>,
) {
    let (label, _) = preprocessing_phase_display(locale, project["phase"].as_str().unwrap_or_default());
    let ratio = done as f64 / total as f64;
    let numbers = format!("{done}/{total}  ·  {}", file_percent(done, total));
    let color = theme::series_color(ui, 2);
    ui.horizontal_wrapped(|ui| {
        ui.spacing_mut().interact_size.y = 18.0;
        ui.small(&label);
        ui.label(theme::title(&numbers, 13.0).color(color));
    });
    let response = theme::progress_track(ui, ratio as f32, ui.available_width(), color);
    let mut caption = format!("{label}  ·  {numbers}");
    if let Some(inventory) = inventory {
        caption.push_str("  ·  ");
        caption.push_str(inventory);
    }
    response.widget_info(|| egui::WidgetInfo::labeled(
        egui::accesskit::Role::ProgressIndicator, true, &caption,
    ));
    response.on_hover_text(caption);
}

fn phase_panel(ui: &mut egui::Ui, locale: Locale, project: &Value, stale: bool) {
    let Some(phase) = project["phase"].as_str() else {
        if !stale && project.get("step_activity").is_some() {
            ui.horizontal_wrapped(|ui| step_activity(ui, locale, project));
        }
        return;
    };
    let (label, _) = preprocessing_phase_display(locale, phase);
    if stale {
        ui.small(label);
        return;
    }
    let in_summary = records::project_state(project) == "running" && phase_counts(project).is_some();
    let position = preprocessing_phase_position(project, locale);
    if in_summary && position.is_none() {
        if project.get("step_activity").is_some() {
            ui.horizontal_wrapped(|ui| step_activity(ui, locale, project));
        }
        return;
    }
    theme::series_card(ui, 0).inner_margin(10).show(ui, |ui| {
        ui.spacing_mut().item_spacing.y = 5.0;
        ui.set_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            if !in_summary {
                ui.label(theme::title(&label, 16.0));
            }
            if let Some(position) = position {
                theme::badge(ui, &position, theme::accent(ui));
                let total = project["total_phases"].as_u64().unwrap_or_default();
                let current = project["phase_index"].as_u64().unwrap_or_default();
                // Only mark the configured position. Earlier steps may have been skipped.
                if total <= 24 && ui.available_size_before_wrap().x >= total as f32 * 12.0 {
                    let (rect, _) = ui.allocate_exact_size(
                        egui::vec2(total as f32 * 12.0, 10.0), egui::Sense::hover(),
                    );
                    for index in 1..=total {
                        let center = rect.left_center() + egui::vec2(index as f32 * 12.0 - 6.0, 0.0);
                        if index == current {
                            ui.painter().circle_filled(center, 4.0, theme::accent(ui));
                        } else {
                            ui.painter().circle_stroke(center, 2.5, egui::Stroke::new(1.0, theme::muted(ui)));
                        }
                    }
                }
            }
            step_activity(ui, locale, project);
        });
        if !in_summary {
            if let Some((done, total)) = phase_counts(project) {
                let ratio = done as f64 / total as f64;
                let caption = format!("{done} / {total}  ·  {}", file_percent(done, total));
                theme::meter(ui, ratio as f32, Some(&caption), ui.available_width(), theme::accent(ui));
            }
        }
    });
}

fn rate_text(raw: &str, locale: Locale) -> String {
    if locale != Locale::Czech {
        return raw.to_owned();
    }
    match raw {
        "batch in progress" => "Probíhá dávka",
        "measuring…" => "Měří se…",
        "idle" => "Neaktivní",
        "ready" => "Hotovo",
        "finalizing" => "Dokončování",
        "next phase" => "Další fáze",
        "next checkpoint" => "Další kontrolní bod",
        _ => {
            for (unit, translated) in [(" files/s", "souborů/s"), (" cards/s", "karet/s")] {
                if let Some(rate) = raw.strip_suffix(unit).filter(|v| v.parse::<f64>().is_ok()) {
                    return format!("{} {translated}", rate.replace('.', ","));
                }
            }
            raw
        }
    }.to_owned()
}

fn fact_label(locale: Locale, label: &'static str) -> &'static str {
    match (locale, label) {
        (Locale::Czech, "Last completed (timestamp)") => "Poslední dokončení",
        (Locale::English, "Last completed (timestamp)") => "Last completed run",
        (Locale::Czech, "Progress age (seconds)") => "Od posledního posunu",
        (Locale::English, "Progress age (seconds)") => "Since last progress",
        (Locale::Czech, "Time remaining") => "Odhad do dokončení",
        (Locale::Czech, "Files with indexed code symbols") => "Soubory s indexem symbolů",
        _ => translations::text(locale, label),
    }
}

fn facts(
    ui: &mut egui::Ui,
    locale: Locale,
    project: &Value,
    fields: &[(&'static str, &str)],
    columns: usize,
) {
    for row in fields.chunks(columns) {
        ui.columns(columns, |cells| {
            for (cell, &(label, key)) in cells.iter_mut().zip(row) {
                cell.spacing_mut().item_spacing.y = 2.0;
                let value = &project[key];
                let raw = records::display(value);
                let name = fact_label(locale, label);
                let text = if key == "last_complete_at" {
                    let now = std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .ok()
                        .map(|t| t.as_secs_f64());
                    records::localized_relative_time(locale, "timestamp", value, now)
                        .unwrap_or_else(|| raw.clone())
                } else if key == "progress_age_seconds" && value.is_number() {
                    let seconds = if locale == Locale::Czech { raw.replace('.', ",") } else { raw.clone() };
                    format!("{seconds} s")
                } else if matches!(key, "speed_str" | "eta_str") {
                    rate_text(&raw, locale)
                } else {
                    raw.clone()
                };
                let color = cell.visuals().text_color();
                cell.small(name);
                let tooltip = if key == "last_complete_at" { &raw } else { &text };
                cell.add(egui::Label::new(theme::title(&text, 15.0).color(color)).wrap())
                    .on_hover_text(format!("{name}: {tooltip}"));
            }
        });
    }
}

fn step_activity(ui: &mut egui::Ui, locale: Locale, project: &Value) {
    let Some(detail) = preprocessing_step_detail(project, locale, true) else { return };
    let activity = &project["step_activity"];
    let state = activity["state"].as_str().unwrap_or_default();
    let czech = locale == Locale::Czech;
    let (label, color) = match state {
        "executing" => (
            if czech { "Probíhá zpracování" } else { "Processing" },
            theme::accent(ui),
        ),
        "reserved" => (
            if czech { "Rezervováno" } else { "Reserved" },
            ui.visuals().warn_fg_color,
        ),
        "idle" => (
            if czech { "Aktivní krok nezjištěn" } else { "No active step observed" },
            theme::muted(ui),
        ),
        _ => (
            if czech { "Aktivita není známá" } else { "Activity unknown" },
            theme::muted(ui),
        ),
    };
    theme::badge(ui, label, color).on_hover_text(&detail)
        .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, &detail));
    if matches!(state, "executing" | "reserved") {
        if let Some(phase) = activity["phase"].as_str().filter(|v| !v.trim().is_empty()) {
            if Some(phase) != project["phase"].as_str() {
                ui.strong(preprocessing_phase_display(locale, phase).0);
            }
        }
        if let Some(age) = activity["age_seconds"].as_f64().filter(|age| age.is_finite() && *age >= 0.0) {
            let caption = match (czech, state) {
                (true, "executing") => "Doba kroku",
                (true, _) => "Doba rezervace",
                (false, "executing") => "Step duration",
                (false, _) => "Reservation duration",
            };
            let seconds = format!("{age:.1}");
            let seconds = if czech { seconds.replace('.', ",") } else { seconds };
            ui.small(format!("{caption} · {seconds} s"));
        }
    }
}

pub(super) fn show(ui: &mut egui::Ui, locale: Locale, project: &Value, stale: bool) {
    phase_panel(ui, locale, project, stale);
    let total = project["files"].as_u64();
    let fields = [
        ("Hashed files", "hashed_files"),
        ("Files with indexed code symbols", "code_index_files"),
        ("File summaries", "file_cards"),
        ("Files in document search (RAG)", "rag_indexed_files"),
    ];
    let mut unavailable = Vec::new();
    let mut available = Vec::new();
    for (label, key) in fields {
        if project[key].is_null() {
            unavailable.push(fact_label(locale, label));
        } else {
            available.push((label, key));
        }
    }
    // Avoid a single orphan metric below a row of three.
    let columns = match (available.len(), ui.available_width()) {
        (4, w) if w >= 980.0 => 4,
        (3, w) if w >= 700.0 => 3,
        (2.., w) if w >= 460.0 => 2,
        _ => 1,
    };
    for row in available.chunks(columns) {
        ui.columns(columns, |cells| {
            for (cell, &(label, key)) in cells.iter_mut().zip(row) {
                let value = &project[key];
                let name = fact_label(locale, label);
                let count = records::display(value);
                let ratio = coverage(value, total);
                let color = theme::series_color(cell, 2);
                cell.spacing_mut().item_spacing.y = 3.0;
                cell.small(name);
                if let (Some(ratio), Some(done), Some(total)) = (ratio, value.as_u64(), total) {
                    let caption = format!("{count}  ·  {}", file_percent(done, total));
                    cell.label(theme::title(caption, 17.0).color(color));
                    theme::meter(cell, ratio, None, cell.available_width(), color);
                } else {
                    cell.label(theme::title(count, 17.0));
                }
            }
        });
    }
    if !available.is_empty() {
        ui.separator();
    }
    let mut fields = vec![("Files", "files"), ("Search chunks", "rag_chunks")];
    if !stale {
        fields.extend([
            ("Speed", "speed_str"),
            ("Time remaining", "eta_str"),
            ("Progress age (seconds)", "progress_age_seconds"),
        ]);
    }
    fields.push(("Last completed (timestamp)", "last_complete_at"));
    fields.retain(|&(label, key)| {
        if project[key].is_null() {
            unavailable.push(fact_label(locale, label));
            return false;
        }
        true
    });
    let count = fields.len().max(1);
    facts(
        ui,
        locale,
        project,
        &fields,
        count.min((ui.available_width() / 158.0).floor().max(1.0) as usize),
    );
    if !unavailable.is_empty() {
        let title = format!(
            "{} · {}: {}",
            translations::text(locale, "Not reported"),
            if locale == Locale::Czech { "Počet chybějících údajů" } else { "Missing metrics" },
            unavailable.len()
        );
        ui.collapsing(title, |ui| {
            ui.small(unavailable.join("  ·  "));
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn czech_rate_labels_preserve_unrecognized_values_and_english() {
        assert_eq!(rate_text("batch in progress", Locale::Czech), "Probíhá dávka");
        assert_eq!(rate_text("measuring…", Locale::Czech), "Měří se…");
        assert_eq!(rate_text("14.2 files/s", Locale::Czech), "14,2 souborů/s");
        assert_eq!(rate_text("14.2 cards/s", Locale::English), "14.2 cards/s");
        assert_eq!(rate_text("~1m 10s", Locale::Czech), "~1m 10s");
    }

    #[test]
    fn measured_phase_and_live_rates_disappear_on_a_stale_snapshot() {
        let project = json!({
            "phase":"rag", "phase_index":6, "total_phases":14,
            "phase_progress_measured":true, "speed_str":"14.2 / s",
            "phase_progress_counts":{"basis":"rag_file_refs_synced", "unit":"files",
                "scope":"registered_files", "completed":1528, "total":2787},
            "files":2787, "file_cards":1522, "hashed_files":2767, "code_index_files":2787
        });
        for locale in [Locale::Czech, Locale::English] {
            for width in [320.0, 760.0, 1180.0] {
                for stale in [false, true] {
                    let ctx = egui::Context::default();
                    theme::install(&ctx);
                    let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                        ui.set_width(width);
                        show(ui, locale, &project, stale);
                    });
                    let visible = |needle: &str| {
                        output.shapes.iter().any(|shape| {
                        matches!(&shape.shape, egui::Shape::Text(text)
                            if text.galley.text().contains(needle)
                            && shape.clip_rect.contains_rect(text.galley.rect.translate(text.pos.to_vec2())))
                    })
                    };
                    assert_eq!(visible("1528 / 2787"), !stale);
                    assert_eq!(visible("14.2 / s"), !stale);
                    assert!(visible("1522"));
                    assert!(visible(translations::text(locale, "Not reported")));
                }
            }
        }
    }

    #[test]
    fn coverage_requires_bounded_counts_and_a_nonempty_inventory() {
        assert_eq!(coverage(&json!(0), Some(4)), Some(0.0));
        assert_eq!(coverage(&json!(3), Some(4)), Some(0.75));
        assert_eq!(coverage(&json!(5), Some(4)), None);
        assert_eq!(coverage(&Value::Null, Some(4)), None);
        assert_eq!(coverage(&json!(0), Some(0)), None);
        assert_eq!(coverage(&json!(1), None), None);
    }
}
