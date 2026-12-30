use super::super::*;

#[path = "i18n/home.rs"]
mod translations;

#[path = "home_global.rs"]
mod global;

#[cfg(test)]
pub(crate) use global::select_usage_panel_for_visual_review;

#[cfg(test)]
fn metric(
    snapshot: Option<&Value>,
    component: &str,
    dependency: &str,
    field: &str,
) -> String {
    global::component(snapshot, component, dependency)
        .filter(|value| value["enabled"] != false)
        .and_then(|value| value.get(field))
        .and_then(Value::as_u64)
        .map(|value| value.to_string())
        .unwrap_or_else(|| "—".into())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum HomePrimaryAction {
    Resume,
    ChooseProject,
    StartHub,
    CheckConnection,
    OpenTasks,
}

#[derive(Clone, Copy)]
struct HomeConnection {
    status: settings::HubEntryStatus,
    online: Option<bool>,
    checking: bool,
}

impl HomePrimaryAction {
    fn label(self, locale: settings::Locale) -> &'static str {
        translations::text(
            locale,
            match self {
                Self::Resume => "Continue draft",
                Self::ChooseProject => "Choose project",
                Self::StartHub => "Start Hub",
                Self::CheckConnection => "Check connection",
                Self::OpenTasks => "Open tasks",
            },
        )
    }
}

fn home_primary_action(
    status: settings::HubEntryStatus,
    has_project: bool,
    has_draft: bool,
) -> HomePrimaryAction {
    if has_draft {
        HomePrimaryAction::Resume
    } else if status == settings::HubEntryStatus::Offline {
        HomePrimaryAction::StartHub
    } else if matches!(
        status,
        settings::HubEntryStatus::Unknown | settings::HubEntryStatus::Error
    ) {
        HomePrimaryAction::CheckConnection
    } else if !has_project {
        HomePrimaryAction::ChooseProject
    } else {
        HomePrimaryAction::OpenTasks
    }
}

fn show_home_heading_title(
    ui: &egui::Ui,
    locale: settings::Locale,
    title: &str,
    shell_heading_visible: bool,
) -> bool {
    title != translations::text(locale, "Hub overview")
        || (!shell_heading_visible && ui.available_width() >= 640.0)
}

fn home_heading(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    title: &str,
    subtitle: &str,
    root: &str,
    connection: HomeConnection,
    shell_heading_visible: bool,
) {
    ui.horizontal_wrapped(|ui| {
        if !root.is_empty() || show_home_heading_title(ui, locale, title, shell_heading_visible) {
            let size = if root.is_empty() { 28.0 } else { 23.0 };
            ui.add(egui::Label::new(theme::title(title, size)).truncate())
                .on_hover_text(if root.is_empty() { title } else { root });
        }
        if root.is_empty() {
            let color = match connection.status {
                settings::HubEntryStatus::Error => ui.visuals().error_fg_color,
                settings::HubEntryStatus::Checking => theme::accent(ui),
                _ => theme::status_color(ui, connection.online),
            };
            theme::badge(
                ui,
                translations::text(locale, connection.status.label()),
                color,
            );
            if connection.checking {
                ui.spinner();
            }
        }
    });
    if !subtitle.is_empty() {
        ui.add(egui::Label::new(egui::RichText::new(subtitle).color(theme::muted(ui))).wrap());
    }
}

fn home_workspace_button(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    label: &'static str,
    icon: usize,
) -> egui::Response {
    let label = translations::text(locale, label);
    let mut font = egui::TextStyle::Button.resolve(ui.style());
    font.size = 13.0;
    let text_color = ui.visuals().text_color();
    let galley = ui
        .painter()
        .layout_no_wrap(label.to_owned(), font, text_color);
    let pad_x = 7.0;
    let icon_size = 14.0;
    let gap = 5.0;
    // Measure against a full line so the last shortcut wraps as a unit.
    let available_width = ui.max_rect().width().max(1.0);
    let natural_width = pad_x * 2.0 + icon_size + gap + galley.size().x;
    let width = natural_width.min(available_width);
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(width, 30.0),
        egui::Sense::click(),
    );
    let hovered = response.hovered();
    let focused = response.has_focus();
    let fill = if hovered || focused {
        ui.visuals().widgets.hovered.bg_fill
    } else {
        ui.visuals().faint_bg_color
    };
    let stroke = if focused {
        egui::Stroke::new(1.0, theme::accent(ui))
    } else {
        ui.visuals().widgets.inactive.bg_stroke
    };
    ui.painter().rect_filled(rect, 6.0, fill);
    ui.painter()
        .rect_stroke(rect, 6.0, stroke, egui::StrokeKind::Inside);
    let icon_rect = egui::Rect::from_center_size(
        egui::pos2(rect.left() + pad_x + icon_size * 0.5, rect.center().y),
        egui::vec2(icon_size, icon_size),
    );
    theme::icon(ui.painter(), icon_rect, icon, theme::section_color(ui, icon));
    let text_rect = egui::Rect::from_min_max(
        egui::pos2(icon_rect.right() + gap, rect.top()),
        egui::pos2((rect.right() - pad_x).max(icon_rect.right() + gap), rect.bottom()),
    );
    ui.painter()
        .with_clip_rect(text_rect)
        .galley(
            egui::pos2(text_rect.left(), rect.center().y - galley.size().y * 0.5),
            galley,
            text_color,
        );
    response.widget_info(|| {
        egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), label)
    });
    let response = if width < natural_width { response.on_hover_text(label) } else { response };
    response.on_hover_cursor(egui::CursorIcon::PointingHand)
}

fn home_latency_values(samples: &[summary::LiveTelemetrySample]) -> Vec<Option<f64>> {
    samples
        .iter()
        .map(|sample| {
            sample
                .p95_ms
                .filter(|value| value.is_finite() && *value >= 0.0)
        })
        .collect()
}

#[cfg(test)]
#[test]
fn home_http_labels_describe_the_reported_cohort() {
    assert_eq!(home_http_event_label("process"), "HTTP events since Hub restart");
    assert_eq!(home_http_event_label("window"), "HTTP events in selected period");
    assert_eq!(translations::text(settings::Locale::Czech, "HTTP counts and latency exclude policy rejections."),
        "Počty a latence HTTP nezahrnují odmítnutí zásadami.");
}

fn home_http_event_label(scope: &str) -> &'static str {
    match scope {
        "process" => "HTTP events since Hub restart",
        "window" => "HTTP events in selected period",
        _ => "HTTP events in selected period",
    }
}

fn home_latest_metric(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    label: &'static str,
    compact_label: &'static str,
    value: Option<String>,
) {
    let has_value = value.is_some();
    let value = value.unwrap_or_else(|| "—".to_owned());
    let full_label = if has_value {
        format!("{} · {value}", translations::text(locale, label))
    } else {
        format!(
            "{} · {value}. {}",
            translations::text(locale, label),
            translations::text(locale, "No sample reported for this metric.")
        )
    };
    let title = translations::text(locale, label);
    let font = egui::TextStyle::Small.resolve(ui.style());
    let color = ui.visuals().text_color();
    let needed = ui.fonts_mut(|fonts| {
        fonts.layout_no_wrap(full_label.clone(), font, color).size().x
    });
    let visible = if needed + 12.0 <= ui.available_width() {
        title
    } else {
        translations::text(locale, compact_label)
    };
    ui.horizontal(|ui| {
        ui.add(
            egui::Label::new(
                egui::RichText::new(visible)
                    .text_style(egui::TextStyle::Small)
                    .strong(),
            )
            .truncate(),
        )
        .on_hover_text(&full_label)
        .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, title));
        ui.add(
            egui::Label::new(
                egui::RichText::new(&value)
                    .text_style(egui::TextStyle::Small)
                    .strong(),
            )
            .truncate(),
        )
        .on_hover_text(&full_label);
    });
}

pub(super) fn home_live_charts(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    samples: &[summary::LiveTelemetrySample],
    sampling: bool,
) {
    let request_values = samples
        .iter()
        .map(|sample| sample.requests.map(|value| value as f64))
        .collect::<Vec<_>>();
    let latency_values = home_latency_values(samples);
    let wait_values = samples
        .iter()
        .map(|sample| {
            sample
                .queue_ms
                .filter(|value| value.is_finite() && *value >= 0.0)
        })
        .collect::<Vec<_>>();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs());
    let sample_ages = samples
        .iter()
        .map(|sample| home_observation_age(sample.observed_at_s, now, locale))
        .collect::<Vec<_>>();
    let series = [
        (
            home_http_event_label(samples.last().map_or("", |sample| sample.scope.as_str())),
            "HTTP events",
            request_values,
            "events",
            theme::status_color(ui, Some(true)),
        ),
        (
            "Response time · p95",
            "Response time · p95",
            latency_values,
            "ms",
            ui.visuals().warn_fg_color,
        ),
        ("Average queue wait", "Queue wait", wait_values, "ms", theme::accent(ui)),
    ];
    if samples.is_empty() {
        ui.small(translations::text(locale, "No current-session telemetry samples."));
        return;
    }
    if let Some(sample) = samples.last() {
        let period = match sample.scope.as_str() {
            "process" => translations::text(locale, "Since Hub restart"),
            "window" => translations::text(locale, "Selected period"),
            scope if !scope.is_empty() => scope,
            _ => translations::text(locale, "Current-session samples"),
        };
        let age = home_observation_age(sample.observed_at_s, now, locale);
        let updated = if age == translations::text(locale, "Updated time unavailable") {
            age
        } else if locale == settings::Locale::Czech {
            format!("{} před {age}", translations::text(locale, "Updated"))
        } else {
            format!("{} {age} ago", translations::text(locale, "Updated"))
        };
        if samples.len() == 1 {
            let request_value = sample.requests.map(|value| value.to_string());
            let latency_value = sample
                .p95_ms
                .filter(|value| value.is_finite() && *value >= 0.0)
                .map(|value| format!("{value} ms"));
            let queue_value = sample
                .queue_ms
                .filter(|value| value.is_finite() && *value >= 0.0)
                .map(|value| format!("{value} ms"));
            let metrics = [
                (home_http_event_label(&sample.scope), "HTTP events", request_value),
                ("Response time · p95", "Response time · p95", latency_value),
                ("Average queue wait", "Queue wait", queue_value),
            ];
            let width_metrics = metrics.each_ref().map(|(full, short, value)| {
                (*full, *short, value.as_deref().unwrap_or("—").to_owned())
            });
            let columns = home_metric_columns(ui, locale, &width_metrics);
            ui.columns(columns, |uis| {
                for (index, (label, short, value)) in metrics.iter().enumerate() {
                    home_latest_metric(
                        &mut uis[index % columns],
                        locale,
                        label,
                        short,
                        value.clone(),
                    );
                }
            });
            ui.small(format!(
                "{period} · {updated} · {}",
                translations::text(locale, "One sample · trend needs another observation.")
            ));
        } else {
            let metric_headers = [
                (
                    home_http_event_label(samples.last().map_or("", |sample| sample.scope.as_str())),
                    "HTTP events",
                    samples.last().and_then(|sample| sample.requests).map(|value| value as f64).map_or_else(
                        || "—".to_owned(),
                        |value| format!("{value:.0}"),
                    ),
                ),
                (
                    "Response time · p95",
                    "Response time · p95",
                    samples.last().and_then(|sample| sample.p95_ms).filter(|value| value.is_finite() && *value >= 0.0).map_or_else(
                        || "—".to_owned(), |value| format!("{value:.1} ms")
                    ),
                ),
                (
                    "Average queue wait",
                    "Queue wait",
                    samples.last().and_then(|sample| sample.queue_ms).filter(|value| value.is_finite() && *value >= 0.0).map_or_else(
                        || "—".to_owned(), |value| format!("{value:.1} ms")
                    ),
                ),
            ];
            let columns = home_metric_columns(ui, locale, &metric_headers);
            ui.columns(columns, |uis| {
                for (index, (label, short, values, unit, color)) in series.iter().enumerate() {
                    home_mini_chart(
                        &mut uis[index % columns],
                        locale,
                        label,
                        short,
                        values,
                        unit,
                        *color,
                        &sample_ages,
                    );
                }
            });
            let sample_kind = if sampling {
                translations::text(locale, "Focused current-session samples")
            } else {
                translations::text(locale, "Current-session samples")
            };
            let caption = if period == sample_kind {
                format!("{period} · {} · {updated}", samples.len())
            } else {
                format!("{period} · {sample_kind} · {} · {updated}", samples.len())
            };
            ui.small(caption);
        }
        ui.small(translations::text(locale, "HTTP counts and latency exclude policy rejections."));
        home_sample_history(ui, locale, samples, &sample_ages);
    }
}

fn home_metric_columns(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    metrics: &[(&str, &'static str, String); 3],
) -> usize {
    let font = egui::TextStyle::Small.resolve(ui.style());
    let spacing = ui.spacing().item_spacing.x;
    let color = ui.visuals().text_color();
    let widths = metrics.iter().map(|(_, short, value)| {
        ui.fonts_mut(|fonts| {
            let label_width = fonts.layout_no_wrap(
                translations::text(locale, short).to_owned(), font.clone(), color,
            ).size().x;
            let value_width = fonts.layout_no_wrap(
                value.clone(), font.clone(), color,
            ).size().x;
            label_width + value_width + spacing + 18.0
        })
    }).collect::<Vec<_>>();
    let three_column_width = widths.iter().copied().fold(0.0, f32::max) * 3.0 + spacing * 2.0;
    let two_column_width = widths.iter().copied().fold(0.0, f32::max) * 2.0 + spacing;
    if ui.available_width() >= three_column_width {
        3
    } else if ui.available_width() >= two_column_width {
        2
    } else {
        1
    }
}

fn home_observation_age(observed_at_s: u64, now: Option<u64>, locale: settings::Locale) -> String {
    now.map_or_else(
        || translations::text(locale, "Updated time unavailable").to_owned(),
        |now| {
            let Some(seconds) = now.checked_sub(observed_at_s) else {
                return translations::text(locale, "Updated time unavailable").to_owned();
            };
            if seconds < 60 {
                format!("{seconds} s")
            } else if seconds < 3_600 {
                format!("{} min", seconds / 60)
            } else if seconds < 86_400 {
                format!("{} h", seconds / 3_600)
            } else if locale == settings::Locale::Czech {
                let days = seconds / 86_400;
                let unit = if days == 1 {
                    "den"
                } else if days <= 4 {
                    "dny"
                } else {
                    "dní"
                };
                format!("{days} {unit}")
            } else {
                let days = seconds / 86_400;
                let unit = if days == 1 { "day" } else { "days" };
                format!("{days} {unit}")
            }
        },
    )
}

fn home_chart_value(value: f64, unit: &'static str, locale: settings::Locale) -> String {
    if unit == "events" {
        format!("{value:.0}")
    } else {
        format!("{value:.1} {}", translations::text(locale, unit))
    }
}

fn home_mini_chart(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    label: &'static str,
    compact_label: &'static str,
    values: &[Option<f64>],
    unit: &'static str,
    color: egui::Color32,
    sample_ages: &[String],
) {
    let latest = values.last().copied().flatten();
    let metric_label = translations::text(locale, label);
    let value_text = latest.map_or_else(
        || "—".to_owned(),
        |value| home_chart_value(value, unit, locale),
    );
    let heading = format!("{metric_label} · {value_text}");
    ui.horizontal(|ui| {
        let response = ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, compact_label))
                    .text_style(egui::TextStyle::Small)
                    .strong(),
            ).truncate(),
        ).on_hover_text(&heading);
        response.widget_info(|| {
        let label = if latest.is_some() {
            metric_label.to_owned()
        } else {
            format!(
                "{heading}. {}",
                translations::text(locale, "No sample reported for this metric.")
            )
        };
        egui::WidgetInfo::labeled(egui::Role::Label, true, label)
        });
        ui.add(egui::Label::new(
            egui::RichText::new(&value_text).text_style(egui::TextStyle::Small)
                .strong().color(if latest.is_some() { color } else { theme::muted(ui) }),
        ).truncate()).on_hover_text(&heading);
    });
    if values.iter().all(Option::is_none) {
        return;
    }
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width().max(1.0), 40.0),
        egui::Sense::hover(),
    );
    ui.painter().rect_filled(rect, 5.0, color.gamma_multiply(0.06));
    let plot = rect.shrink2(egui::vec2(8.0, 6.0));
    let grid = egui::Stroke::new(1.0, ui.visuals().window_stroke.color.gamma_multiply(0.6));
    for fraction in [0.0, 0.5, 1.0] {
        let y = plot.bottom() - plot.height() * fraction;
        ui.painter().line_segment(
            [egui::pos2(plot.left(), y), egui::pos2(plot.right(), y)],
            grid,
        );
    }
    let max = values.iter().flatten().copied().fold(1.0, f64::max);
    let denominator = values.len().saturating_sub(1).max(1) as f32;
    let points = values
        .iter()
        .enumerate()
        .map(|(index, value)| {
            value.map(|value| {
                egui::pos2(
                    plot.left() + plot.width() * index as f32 / denominator,
                    plot.bottom() - (value / max) as f32 * plot.height(),
                )
            })
        })
        .collect::<Vec<_>>();
    for pair in points.windows(2) {
        if let [Some(from), Some(to)] = pair {
            ui.painter()
                .line_segment([*from, *to], egui::Stroke::new(1.8, color));
        }
    }
    // Keep dense histories legible without implying continuity through missing samples.
    let sparse = plot.width() / denominator >= 6.0;
    for (index, point) in points.iter().enumerate() {
        let Some(point) = point else { continue };
        if index + 1 == points.len() {
            ui.painter().circle_filled(*point, 6.0, color.gamma_multiply(0.2));
            ui.painter().circle_filled(*point, 3.0, color);
        } else if sparse || ((index == 0 || points[index - 1].is_none()) && points[index + 1].is_none()) {
            ui.painter().circle_filled(*point, 2.0, color);
        }
    }
    if let Some(pointer) = response.hover_pos() {
        let index = (((pointer.x - plot.left()) / plot.width().max(1.0)).clamp(0.0, 1.0)
            * denominator)
            .round() as usize;
        let x = plot.left() + plot.width() * index as f32 / denominator;
        ui.painter().vline(x, plot.y_range(), egui::Stroke::new(1.0, theme::muted(ui)));
        if let Some(Some(point)) = points.get(index) {
            ui.painter().circle_filled(*point, 3.5, color);
        }
        let detail = values.get(index).copied().flatten().map_or_else(
            || translations::text(locale, "No sample reported for this metric.").to_owned(),
            |value| {
                let age = sample_ages
                    .get(index)
                    .map(String::as_str)
                    .unwrap_or(translations::text(locale, "Updated time unavailable"));
                format!(
                    "{} · {} {} · {} · {age}",
                    metric_label,
                    translations::text(locale, "Observation"),
                    index + 1,
                    home_chart_value(value, unit, locale)
                )
            },
        );
        response.on_hover_text(detail);
    }
}

fn home_sample_history(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    samples: &[summary::LiveTelemetrySample],
    sample_ages: &[String],
) {
    let title = format!(
        "{} · {}",
        translations::text(locale, "Sample history"),
        samples.len()
    );
    let id = ui.make_persistent_id("home_live_sample_history");
    if ui.memory(|memory| memory.focused()) == Some(id) {
        let requested_open = ui.input(|input| {
            if input.key_pressed(egui::Key::ArrowRight) {
                Some(true)
            } else if input.key_pressed(egui::Key::ArrowLeft) {
                Some(false)
            } else if input.key_pressed(egui::Key::Enter) || input.key_pressed(egui::Key::Space) {
                let state = egui::containers::collapsing_header::CollapsingState::load_with_default_open(
                    ui.ctx(), id, false,
                );
                Some(!state.is_open())
            } else {
                None
            }
        });
        if let Some(open) = requested_open {
            let mut state = egui::containers::collapsing_header::CollapsingState::load_with_default_open(
                ui.ctx(), id, false,
            );
            state.set_open(open);
            state.store(ui.ctx());
            ui.ctx().request_repaint();
        }
    }
    egui::CollapsingHeader::new(title.clone())
        .id_salt("home_live_sample_history")
        .show(ui, |ui| {
            egui::Grid::new("home_live_sample_history_grid")
                .striped(true)
                .show(ui, |ui| {
                    for (short, full) in [
                        ("Age", "Sample age"),
                        ("HTTP", "HTTP events"),
                        ("p95", "Response time · p95"),
                        ("Queue wait", "Average queue wait"),
                    ] {
                        let label = translations::text(locale, short);
                        ui.strong(label)
                            .on_hover_text(translations::text(locale, full))
                            .widget_info(|| {
                                egui::WidgetInfo::labeled(
                                    egui::Role::Label,
                                    true,
                                    translations::text(locale, full),
                                )
                            });
                    }
                    ui.end_row();
                    for (index, sample) in samples.iter().enumerate() {
                        ui.label(
                            sample_ages
                                .get(index)
                                .map(String::as_str)
                                .unwrap_or(translations::text(locale, "Updated time unavailable")),
                        );
                        home_history_value(
                            ui,
                            sample.requests.map(|value| {
                                format!("{value} {}", translations::text(locale, "events"))
                            }),
                            locale,
                        );
                        home_history_value(
                            ui,
                            sample
                                .p95_ms
                                .filter(|value| value.is_finite() && *value >= 0.0)
                                .map(|value| format!("{value:.1} ms")),
                            locale,
                        );
                        home_history_value(
                            ui,
                            sample
                                .queue_ms
                                .filter(|value| value.is_finite() && *value >= 0.0)
                                .map(|value| format!("{value:.1} ms")),
                            locale,
                        );
                        ui.end_row();
                    }
                });
        });
}

fn home_history_value(ui: &mut egui::Ui, value: Option<String>, locale: settings::Locale) {
    if let Some(value) = value {
        ui.label(value);
    } else {
        let unavailable = translations::text(locale, "No sample reported for this metric.");
        ui.label("—").on_hover_text(unavailable).widget_info(|| {
            egui::WidgetInfo::labeled(egui::Role::Label, true, unavailable)
        });
    }
}

impl Desktop {
    pub(crate) fn home_global_links(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        show_overview_actions: bool,
    ) -> bool {
        let mut destination = None;
        if show_overview_actions {
            let requests_label = translations::text(self.locale, "View all requests");
            let projects_label = translations::text(self.locale, "Browse projects");
            let short_labels = {
                let font = egui::TextStyle::Button.resolve(ui.style());
                let color = ui.visuals().text_color();
                let requests_width = ui
                    .painter()
                    .layout_no_wrap(requests_label.to_owned(), font.clone(), color)
                    .size()
                    .x;
                let projects_width = ui
                    .painter()
                    .layout_no_wrap(projects_label.to_owned(), font, color)
                    .size()
                    .x;
                requests_width + projects_width + 48.0 > ui.available_width()
            };
            let requests_visible = if short_labels {
                translations::text(self.locale, "All requests")
            } else {
                requests_label
            };
            let request_button = ui
                .add_enabled(
                    self.can_navigate(),
                    egui::Button::new(
                        egui::RichText::new(requests_visible).color(theme::accent(ui)),
                    )
                    .frame(false),
                )
                .on_hover_text(requests_label);
            request_button.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    self.can_navigate(),
                    requests_label,
                )
            });
            if request_button.clicked() {
                destination = Some("Requests");
            }
            ui.add_space(8.0);
            let projects_visible = if short_labels {
                translations::text(self.locale, "All projects")
            } else {
                projects_label
            };
            let browse = ui
                .add_enabled(
                    self.can_navigate(),
                    egui::Button::new(
                        egui::RichText::new(projects_visible).color(theme::accent(ui)),
                    )
                    .frame(false)
                    .wrap_mode(egui::TextWrapMode::Wrap)
                    .min_size(egui::vec2(0.0, 32.0)),
                )
                .on_hover_text(projects_label);
            browse.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    self.can_navigate(),
                    projects_label,
                )
            });
            if browse.clicked() {
                destination = Some("Projects");
            }
        }
        match destination {
            Some("Requests") => self.open_home_request_history(ctx),
            Some(destination) => {
                let (page, view) = view_destination(destination).expect("Home destination");
                self.open_destination(ctx, page, view);
            }
            None => {}
        }
        destination.is_some()
    }

    pub(crate) fn home_links_in_shell(&self, ctx: &egui::Context) -> bool {
        if !self.repo.is_empty()
            || self.current() != "Overview"
            || self.raw_view
            || !self.draft_inventory().is_empty()
            || self.overview_toolbar_controls(ctx)
            || ctx.input(|input| input.content_rect().width()) < 740.0
            || ctx
                .data(|data| data.get_temp::<bool>(egui::Id::unique(("home_insights", self.scope_id))))
                .unwrap_or(false)
        {
            return false;
        }
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let failed = self.probe_failed;
        let reported_online = if failed {
            None
        } else {
            self.service
                .or_else(|| snapshot.and_then(|value| value["hub_online"].as_bool()))
        };
        let checking = self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id
                && matches!(operation.label.as_str(), "Check service" | "Overview")
        });
        let status = settings::HubEntryStatus::from_signals(reported_online, checking, failed);
        reported_online == Some(true)
            && (status == settings::HubEntryStatus::Online
                || (checking
                    && snapshot.is_some()
                    && status == settings::HubEntryStatus::Checking))
    }

    fn home_projects_summary(
        &self,
        ui: &mut egui::Ui,
        preprocessing: Option<&Value>,
        status_stale: bool,
    ) {
        ui.scope(|ui| {
            ui.set_min_width(ui.available_width());
            if !global::project_overview_totals(ui, self.locale, preprocessing, status_stale) {
                ui.horizontal_wrapped(|ui| {
                    ui.label(theme::title(
                        translations::text(self.locale, "Project groups"),
                        17.0,
                    ));
                    ui.strong("—");
                    ui.separator();
                    ui.add(
                        egui::Label::new(format!(
                            "{} · {}",
                            translations::text(self.locale, "Registered roots: {}")
                                .replace("{}", "—"),
                            translations::text(self.locale, "Worktrees: {}")
                                .replace("{}", "—"),
                        ))
                        .wrap(),
                    );
                });
            }
        });
    }

    fn continue_working(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let entries = self.draft_inventory();
        if entries.is_empty() {
            return false;
        }
        let can_resume = self.can_navigate();
        let mut resume = None;
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(translations::text(self.locale, "Continue working"), 18.0));
            ui.small(translations::text(self.locale, "Unsaved changes stay in this window until you save them."));
            ui.add_space(4.0);
            for (index, entry) in entries.iter().take(3).enumerate() {
                if index > 0 {
                    ui.separator();
                }
                ui.push_id(("home_draft", index), |ui| {
                    ui.horizontal_top(|ui| {
                        let button_width = 82.0;
                        let text_width = (ui.available_width()
                            - button_width
                            - ui.spacing().item_spacing.x)
                            .max(0.0);
                        ui.allocate_ui_with_layout(
                            egui::vec2(text_width, 0.0),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| {
                                ui.set_width(text_width);
                                ui.add(egui::Label::new(theme::title(&entry.title, 14.0)).truncate())
                                    .on_hover_text(&entry.title);
                                let detail = format!("{} · {}", translations::text(self.locale, view_label(entry.view)), entry.detail);
                                ui.add(egui::Label::new(egui::RichText::new(&detail).small()).truncate())
                                    .on_hover_text(&detail);
                            },
                        );
                        if ui.add_enabled(can_resume, egui::Button::new(translations::text(self.locale, "Resume"))
                            .min_size(egui::vec2(button_width, 30.0)))
                            .on_disabled_hover_text(translations::text(self.locale, "Close the current confirmation or installation dialog before resuming a draft."))
                            .clicked() {
                            resume = Some(entry.clone());
                        }
                    });
                });
            }
            if entries.len() > 3 {
                ui.add_space(4.0);
                if ui.add_enabled(can_resume, egui::Button::new(translations::text(self.locale, "Review all drafts"))).clicked() {
                    self.shell.drafts_open = true;
                }
            }
        });
        ui.add_space(10.0);
        resume
            .as_ref()
            .is_some_and(|entry| self.resume_draft(ctx, entry))
    }

    pub(crate) fn home_overview_scroll_key(&self, ctx: &egui::Context) -> &'static str {
        global::home_panel_scroll_key(ctx, self.scope_id)
    }

    #[cfg(test)]
    pub(crate) fn home(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.home_with_heading(ui, ctx, false);
    }

    pub(crate) fn home_with_heading(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        shell_heading_visible: bool,
    ) {
        let insight_id = egui::Id::unique(("home_insights", self.scope_id));
        let insights = ctx
            .data(|data| data.get_temp::<bool>(insight_id))
            .unwrap_or(false);
        if insights {
            ui.horizontal_wrapped(|ui| {
                if theme::quiet_button(ui, translations::text(self.locale, "Back to overview"))
                    .clicked()
                {
                    ctx.data_mut(|data| data.insert_temp(insight_id, false));
                }
                ui.label(theme::title(
                    translations::text(self.locale, "Performance & health"),
                    23.0,
                ));
            });
            self.home_metrics_period(ui, ctx, None);
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Overview")
            {
                summary::render_live_telemetry(
                    ui,
                    &self.live_telemetry_samples,
                    self.auto_probe,
                    self.locale,
                );
                if summary::render(
                    ui,
                    "Overview",
                    snapshot,
                    &mut self.selected_pricing_profile,
                    &mut self.request_period,
                    self.locale,
                ) {
                    let (page, view) = view_destination("Requests").unwrap();
                    self.open_destination(ctx, page, view);
                }
            } else {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "No observations yet"),
                    translations::text(
                        self.locale,
                        "Refresh to load health, capacity and performance from the Hub.",
                    ),
                );
            }
            return;
        }
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let check_failed = self.probe_failed;
        let reported_online = if check_failed {
            None
        } else {
            self.service
                .or_else(|| snapshot.and_then(|value| value["hub_online"].as_bool()))
        };
        let checking = self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id
                && matches!(operation.label.as_str(), "Check service" | "Overview")
        });
        let entry = settings::HubEntryStatus::from_signals(reported_online, checking, check_failed);
        let connection = HomeConnection {
            status: entry,
            online: reported_online,
            checking,
        };
        let drafts = self.draft_inventory();
        let primary = home_primary_action(entry, !self.repo.is_empty(), !drafts.is_empty());
        let title = if self.repo.is_empty() {
            translations::text(self.locale, "Hub overview").to_owned()
        } else {
            shell::repository_name(&self.repo).to_owned()
        };
        let subtitle = translations::text(
            self.locale,
            match primary {
                HomePrimaryAction::Resume => {
                    "Continue where you left off. Your draft is still open."
                }
                HomePrimaryAction::StartHub => {
                    "Start the local Hub to load project data and run operations."
                }
                HomePrimaryAction::ChooseProject if self.repo.is_empty() => {
                    "Hub health and current work across all registered projects."
                }
                HomePrimaryAction::ChooseProject => "Choose a project to open its tasks and plans.",
                HomePrimaryAction::CheckConnection => {
                    "Check the connection to load current project data."
                }
                HomePrimaryAction::OpenTasks => "Open project tasks or choose a workspace below.",
            },
        );
        let subtitle = if primary == HomePrimaryAction::OpenTasks
            || (primary == HomePrimaryAction::Resume
                && connection.status == settings::HubEntryStatus::Online)
        {
            ""
        } else {
            subtitle
        };
        let show_header_action = !(primary == HomePrimaryAction::Resume
            && connection.status == settings::HubEntryStatus::Online)
            && !(self.repo.is_empty() && primary == HomePrimaryAction::ChooseProject);
        let can_act = if matches!(
            primary,
            HomePrimaryAction::Resume | HomePrimaryAction::ChooseProject
        ) {
            self.can_navigate()
        } else {
            self.can_edit_context()
        };
        let mut primary_clicked = false;
        let wide = ui.available_width() >= 680.0;
        let compact = self.repo.is_empty()
            && primary == HomePrimaryAction::ChooseProject
            && connection.online == Some(true)
            && (!connection.checking || snapshot.is_some());
        if compact {
            let show_title = show_home_heading_title(
                ui,
                self.locale,
                &title,
                shell_heading_visible,
            );
            let shell_has_links = shell_heading_visible && self.home_links_in_shell(ctx);
            let compact_header_has_content = show_title || !shell_has_links;
            let navigated = if compact_header_has_content {
                ui.horizontal_wrapped(|ui| {
                    if show_title {
                        if ui.available_width() >= 900.0 {
                            theme::page_title(ui, &title, 0);
                        } else {
                            ui.label(theme::title(&title, 23.0)).on_hover_text(subtitle);
                        }
                    }
                    if show_title {
                        ui.add_space(12.0);
                    }
                    if shell_has_links {
                        false
                    } else {
                        self.home_global_links(ui, ctx, true)
                    }
                })
                .inner
            } else {
                false
            };
            if navigated {
                return;
            }
            if show_title && ui.available_width() >= 680.0 && !subtitle.is_empty() {
                ui.add(egui::Label::new(
                    egui::RichText::new(subtitle).color(theme::muted(ui)).size(14.0),
                ).wrap());
                ui.add_space(4.0);
            }
        } else if wide && show_header_action {
            ui.horizontal_top(|ui| {
                let text_width = (ui.available_width() - 176.0).max(0.0);
                ui.allocate_ui_with_layout(
                    egui::vec2(text_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(text_width);
                        home_heading(
                            ui,
                            self.locale,
                            &title,
                            subtitle,
                            &self.repo,
                            connection,
                            shell_heading_visible,
                        );
                    },
                );
                ui.vertical(|ui| {
                    primary_clicked = ui
                        .add_enabled_ui(can_act, |ui| {
                            theme::primary_button(ui, primary.label(self.locale))
                        })
                        .inner
                        .clicked();
                });
            });
        } else {
            home_heading(
                ui,
                self.locale,
                &title,
                subtitle,
                &self.repo,
                connection,
                shell_heading_visible,
            );
            if show_header_action {
                ui.add_space(3.0);
                primary_clicked = ui
                    .add_enabled_ui(can_act, |ui| {
                        theme::primary_button(ui, primary.label(self.locale))
                    })
                    .inner
                    .clicked();
            }
        }
        if primary_clicked {
            match primary {
                HomePrimaryAction::Resume => {
                    if let Some(draft) = drafts.first() {
                        if self.resume_draft(ctx, draft) {
                            return;
                        }
                    }
                }
                HomePrimaryAction::ChooseProject => {
                    self.choose_repository();
                    return;
                }
                HomePrimaryAction::StartHub => self.lifecycle(ctx, "start"),
                HomePrimaryAction::CheckConnection => {
                    self.submit(ctx, "Check service".into(), request("probe", json!({})))
                }
                HomePrimaryAction::OpenTasks => {
                    let (page, view) = view_destination("Tasks").unwrap();
                    self.open_destination(ctx, page, view);
                    return;
                }
            }
        }
        ui.add_space(6.0);
        if self.continue_working(ui, ctx) {
            return;
        }
        if self.repo.is_empty() {
            if !compact && ui.horizontal_wrapped(|ui| {
                self.home_global_links(ui, ctx, primary == HomePrimaryAction::ChooseProject)
            }).inner {
                return;
            }
            self.home_global_overview(ui, ctx, connection, insight_id);
            return;
        }
        let mut target = self
            .home_project_tools(ui, primary != HomePrimaryAction::OpenTasks);
        ui.add_space(8.0);
        target = self.home_health_card(ui, ctx, connection, primary, insight_id).or(target);
        ui.add_space(8.0);
        target = self.home_monitoring_shortcuts(ui).or(target);
        if let Some(destination) = target {
            let (page, view) = view_destination(destination).unwrap();
            self.open_destination(ctx, page, view);
        }
    }

    fn home_monitoring_shortcuts(&mut self, ui: &mut egui::Ui) -> Option<&'static str> {
        let mut target = None;
        theme::card(ui).show(ui, |ui| {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Monitor & troubleshoot"),
                translations::text(
                    self.locale,
                    "Follow current work or go straight to the evidence.",
                ),
            );
            let columns = if ui.available_width() >= 760.0 {
                4
            } else if ui.available_width() >= 420.0 {
                2
            } else {
                1
            };
            for row in [
                ("Live requests", "See what is running", "Active requests"),
                (
                    "Request traces",
                    "Input, output and thinking",
                    "Trace index",
                ),
                (
                    "Service logs",
                    "Search errors and live logs",
                    "Service health",
                ),
                (
                    "Changes & commits",
                    "Review your repository changes",
                    "Changes & commits",
                ),
            ]
            .chunks(columns)
            {
                ui.columns(row.len(), |uis| {
                    for (ui, (label, detail, destination)) in uis.iter_mut().zip(row) {
                        let label = translations::text(self.locale, label);
                        let response = ui.add_sized(
                            [ui.available_width(), 32.0],
                            egui::Button::new("")
                                .left_text(theme::title(label, 13.0).color(theme::accent(ui)))
                                .right_text("›")
                                .frame_when_inactive(false),
                        );
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), label)
                        });
                        if response.clicked() {
                            target = Some(*destination);
                        }
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(translations::text(self.locale, detail))
                                    .size(11.0)
                                    .color(theme::muted(ui)),
                            )
                            .wrap(),
                        );
                    }
                });
                ui.add_space(4.0);
            }
            ui.add_space(8.0);
            let groups = [("Jobs and queues", true), ("Usage and diagnostics", false)];
            let group_columns = if ui.available_width() >= 760.0 { 2 } else { 1 };
            for row in groups.chunks(group_columns) {
                ui.columns(row.len(), |columns| {
                    for (column, &(heading, show_jobs)) in columns.iter_mut().zip(row) {
                        theme::card(column).show(column, |column| {
                            theme::section_heading(
                                column,
                                translations::text(self.locale, heading),
                                "",
                            );
                            column.horizontal_wrapped(|ui| {
                                for &(label, destination) in OVERVIEW_DRILLDOWNS {
                                    let is_job = matches!(
                                        destination,
                                        "Scheduler queue"
                                            | "Scheduler running"
                                            | "Async jobs"
                                            | "Work orders"
                                    );
                                    if is_job != show_jobs || destination == "Active requests" {
                                        continue;
                                    }
                                    if theme::quiet_button(ui, translations::text(self.locale, label))
                                        .clicked()
                                    {
                                        target = Some(destination);
                                    }
                                }
                                if !show_jobs {
                                    if theme::quiet_button(
                                        ui,
                                        translations::text(self.locale, "Recent errors"),
                                    )
                                    .clicked()
                                    {
                                        target = Some("Recent errors");
                                    }
                                    if theme::quiet_button(
                                        ui,
                                        translations::text(self.locale, "Failed request history"),
                                    )
                                    .clicked()
                                    {
                                        self.open_failed_request_history(ui.ctx());
                                    }
                                }
                            });
                        });
                    }
                });
                if group_columns == 1 {
                    ui.add_space(6.0);
                }
            }
        });
        target
    }

    fn home_project_tools(
        &mut self,
        ui: &mut egui::Ui,
        include_open_tasks: bool,
    ) -> Option<&'static str> {
        let mut target = None;
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing = egui::vec2(7.0, 6.0);
            for (label, destination, icon) in [
                ("View plan board", "Plan board", 2),
                ("Open knowledge", "Knowledge", 3),
                ("Open activity", "Activity", 5),
                ("Explore models", "Models & search", 4),
                ("Browse projects", "Projects", 1),
                ("Open tasks", "Tasks", 2),
                ("Plans", "Plans", 2),
                ("Settings", "Settings", 6),
            ] {
                if destination == "Tasks" && !include_open_tasks {
                    continue;
                }
                if home_workspace_button(ui, self.locale, label, icon).clicked() {
                    target = Some(destination);
                }
            }
        });
        target
    }

    fn home_health_card(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        connection: HomeConnection,
        primary: HomePrimaryAction,
        insight_id: egui::Id,
    ) -> Option<&'static str> {
        let HomeConnection {
            online: reported_online,
            checking,
            ..
        } = connection;
        let mut target = None;
        let mut trace_request = None;
        let mut snapshot_value = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview")
            .cloned();
        // The last successful read may still report online after a newer probe
        // failed. Mark only this view's copy so worker retries never look live.
        if reported_online != Some(true) {
            if let Some(Value::Object(fields)) = snapshot_value.as_mut() {
                fields.insert("snapshot_cached".into(), Value::Bool(true));
            }
        }
        let snapshot = snapshot_value.as_ref();
        let observability = global::component(snapshot, "observability", "telemetry.summary");
        let scheduler = global::component(snapshot, "scheduler", "scheduler");
        let measured = global::measured_summary(observability);
        theme::card(ui).inner_margin(16).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            if let Some(snapshot) = snapshot {
                let stale = snapshot["snapshot_stale"] == true || snapshot["snapshot_warming"] == true;
                let notice = if reported_online != Some(true) {
                    Some("Last reported · Showing cached observations. Refresh after the Hub reconnects.")
                } else if stale {
                    Some("These observations are stale or warming. Refresh before acting on them.")
                } else {
                    None
                };
                if let Some(notice) = notice {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, notice));
                }
                if let Some(note) = global::cached_snapshot_note(self.locale, self.snapshot.as_ref()) {
                    ui.small(egui::RichText::new(note).color(theme::muted(ui)));
                }
                let (health, notes) = summary::health(snapshot, self.locale);
                if health == translations::text(self.locale, "Attention") {
                    let warning = ui.visuals().warn_fg_color;
                    theme::series_card(ui, 1).inner_margin(10).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            theme::badge(ui, translations::text(self.locale, "Needs attention"), warning);
                            if let Some(note) = notes.first() {
                                let message = match (self.locale, note.as_str()) {
                                    (settings::Locale::Czech, "preprocessing.status: probe_timeout") =>
                                        "Kontrola stavu indexace překročila časový limit.",
                                    (settings::Locale::English, "preprocessing.status: probe_timeout") =>
                                        "The indexing status check timed out.",
                                    _ => note.as_str(),
                                };
                                let response = ui.add(egui::Label::new(egui::RichText::new(message).size(13.0)).wrap());
                                if message != note.as_str() {
                                    response.on_hover_text(note);
                                }
                            }
                            if ui.button(translations::text(self.locale, "Inspect health")).clicked() {
                                target = Some("Runtime health");
                            }
                        });
                        for note in notes.iter().skip(1).take(2) {
                            ui.add(egui::Label::new(egui::RichText::new(note).size(13.0)).wrap());
                        }
                        if notes.len() > 3 {
                            ui.small(format!("{} {}", notes.len() - 3, translations::text(self.locale, "more observations in health")));
                        }
                    });
                }
            }
            let profile = snapshot.and_then(|value| value["hardware_profile"].as_str());
            self.home_metrics_period(ui, ctx, Some((profile, insight_id)));
            if snapshot.is_none() {
                global::current_work_not_reported(ui, self.locale);
            } else {
                let restore_target = global::take_overview_restore_target(
                    ctx, self.scope_id, !self.current_read_is_pending() && snapshot.is_some(),
                );
                if let Some(action) = global::current_work(
                    ui,
                    self.locale,
                    snapshot,
                    observability,
                    scheduler,
                    measured,
                    self.can_navigate(),
                    restore_target.as_ref(),
                    Some(ctx),
                    Some((ctx, self.scope_id)),
                ) {
                    match action {
                        global::Action::Trace(id) => trace_request = Some(id),
                        global::Action::View(view) => target = Some(view),
                        global::Action::Project(_)
                        | global::Action::Endpoints(_)
                        | global::Action::LinkedTrace(_)
                        | global::Action::RequestHistory => {}
                    }
                }
            }
            if !self.live_telemetry_samples.is_empty() || self.auto_probe {
                home_live_charts(ui, self.locale, &self.live_telemetry_samples, self.auto_probe);
            }
            if reported_online != Some(true) {
                ui.horizontal_wrapped(|ui| {
                    if reported_online == Some(false) && primary != HomePrimaryAction::StartHub
                        && ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Start Hub"))).inner.clicked() {
                        self.lifecycle(ctx, "start");
                    }
                    if primary != HomePrimaryAction::CheckConnection
                        && ui.add_enabled_ui(self.can_edit_context() && !checking, |ui| theme::quiet_button(ui, translations::text(self.locale, "Check connection"))).inner.clicked() {
                        self.submit(ctx, "Check service".into(), request("probe", json!({})));
                    }
                    if theme::quiet_button(ui, translations::text(self.locale, "Check installation")).clicked() { self.installation_open = true; }
                });
            }
        });
        target = global::runtime_metrics(
            ui,
            self.locale,
            measured,
            &mut self.selected_pricing_profile,
        )
        .and_then(|action| match action {
            global::Action::View(view) => Some(view),
            _ => None,
        })
        .or(target);
        if let Some(global::Action::Endpoints(group)) = global::endpoint_metrics(ui, self.locale, snapshot, false) {
            self.open_endpoint_group(ctx, group);
            return None;
        }
        summary::render_recent_patterns(ui, snapshot.unwrap_or(&Value::Null), self.locale,
            reported_online != Some(true));
        if let Some(id) = trace_request {
            self.open_request_trace_search(ctx, id);
            return None;
        }
        target
    }

    fn home_metrics_period(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        overview: Option<(Option<&str>, egui::Id)>,
    ) {
        let previous = self.metrics_period.clone();
        let locale = self.locale;
        let scope_id = self.scope_id;
        ui.horizontal_wrapped(|ui| {
            ui.add_enabled_ui(self.can_edit_context(), |ui| {
                let period_label = ui.label(translations::text(locale, "Metrics period"));
                egui::ComboBox::from_id_salt(("home_metrics_period", scope_id))
                    .selected_text(if self.metrics_period == "process" {
                        translations::text(locale, "Since restart")
                    } else {
                        translations::text(locale, "Last 30 days")
                    })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(
                            &mut self.metrics_period,
                            "process".into(),
                            translations::text(locale, "Since restart"),
                        );
                        ui.selectable_value(
                            &mut self.metrics_period,
                            "window".into(),
                            translations::text(locale, "Last 30 days"),
                        );
                    })
                    .response
                    .labelled_by(period_label.id);
            });
            if let Some((profile, insight_id)) = overview {
                if let Some(profile) = profile {
                    theme::badge(ui, &format!("{}: {profile}", translations::text(locale, "Hardware profile")),
                        theme::section_color(ui, 4));
                }
                if theme::quiet_button(ui, translations::text(locale, "Performance & health")).clicked() {
                    ctx.data_mut(|data| data.insert_temp(insight_id, true));
                }
            }
        });
        if self.metrics_period != previous {
            self.clear_response();
            self.refresh(ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn degraded_home_health_matches_the_localized_attention_action() {
        let snapshot = json!({
            "hub_online": true,
            "dependency_status": {"scheduler": {"degraded": true}}
        });
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let (health, _) = summary::health(&snapshot, locale);
            assert_eq!(health, translations::text(locale, "Attention"));
        }
    }

    #[test]
    fn degraded_home_health_action_is_visible_and_opens_runtime_health_in_czech() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::Czech;
        app.snapshot_view = "Overview".into();
        app.snapshot = Some(json!({
            "hub_online": true,
            "dependency_status": {"scheduler": {"degraded": true}}
        }));
        let insight_id = egui::Id::unique("home-health-test");
        let connection = HomeConnection {
            status: settings::HubEntryStatus::Online,
            online: Some(true),
            checking: false,
        };
        let screen_rect = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1200.0, 900.0));
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(screen_rect),
                    events,
                    ..Default::default()
                },
                |ui| {
                    let _ = app.home_health_card(
                        ui,
                        &ctx,
                        connection,
                        HomePrimaryAction::OpenTasks,
                        insight_id,
                    );
                },
            )
        };

        let initial = render(&mut app, vec![]);
        let action = initial
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some("Zkontrolovat stav"))
            .expect("Degraded Czech health must expose Inspect health");
        let bounds = action.1.bounds().expect("Inspect health must have bounds");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let mut target = None;
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(screen_rect),
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| {
                    target = app.home_health_card(
                        ui,
                        &ctx,
                        connection,
                        HomePrimaryAction::OpenTasks,
                        insight_id,
                    )
                },
            );
        }
        assert_eq!(target, Some("Runtime health"));
    }

    fn edited_plan(plan_id: &str, title: &str) -> PlanDraft {
        let observed = json!({
            "success":true, "file_revision":"reviewed-plan-revision",
            "plan":{"id":plan_id, "title":"Desktop redesign", "description":"Improve daily work",
                "tasks":{"task_ui":{"title":"Review the layout", "description":"Preserve useful context",
                    "acceptance_criteria":["Drafts can be resumed without losing edits"]}}}
        });
        let mut draft = PlanDraft::from_response(&observed, plan_id, "task_ui").unwrap();
        draft.edited.insert("title".into(), json!(title));
        draft
    }

    fn click_button(
        context: &egui::Context,
        bounds: egui::accesskit::Rect,
        screen_rect: egui::Rect,
        mut render: impl FnMut(&mut egui::Ui),
    ) {
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                context,
                egui::RawInput {
                    screen_rect: Some(screen_rect),
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| render(ui),
            );
        }
    }

    #[test]
    fn project_workspace_link_row_supports_pointer_and_keyboard_navigation() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(720.0, 160.0));
        let mut app = Desktop::ready_for_test();
        app.locale = settings::Locale::English;
        let mut destination = None;
        let mut render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(screen),
                    events,
                    ..Default::default()
                },
                |ui| destination = app.home_project_tools(ui, true),
            )
        };
        let _ = render(&mut app, vec![]);
        let output = render(&mut app, vec![]);
        drop(render);
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("View plan board")
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        click_button(&ctx, bounds, screen, |ui| {
            destination = app.home_project_tools(ui, true);
        });
        assert_eq!(destination, Some("Plan board"));

        let keyboard_context = egui::Context::default();
        theme::install(&keyboard_context);
        keyboard_context.enable_accesskit();
        let mut keyboard_app = Desktop::ready_for_test();
        keyboard_app.locale = settings::Locale::English;
        let mut keyboard_destination = None;
        for key in [egui::Key::Tab, egui::Key::Enter] {
            let _ = crate::run_ui_frame(
                &keyboard_context,
                egui::RawInput {
                    screen_rect: Some(screen),
                    events: vec![egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    }],
                    ..Default::default()
                },
                |ui| keyboard_destination = keyboard_app.home_project_tools(ui, true),
            );
        }
        assert_eq!(
            keyboard_destination,
            Some("Plan board"),
            "Keyboard focus must activate the first production workspace link"
        );
    }

    #[test]
    fn project_workspace_shortcuts_stay_distinct_inside_narrow_windows() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for width in [390.0, 800.0, 1200.0] {
                let context = egui::Context::default();
                theme::install(&context);
                context.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.locale = locale;
                let output = crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 220.0),
                        )),
                        ..Default::default()
                    },
                    |ui| {
                        let _ = app.home_project_tools(ui, true);
                    },
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                for label in [
                    "View plan board",
                    "Open knowledge",
                    "Open activity",
                    "Explore models",
                    "Browse projects",
                    "Open tasks",
                    "Plans",
                    "Settings",
                ] {
                    let label = translations::text(locale, label);
                    let bounds = nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::Role::Button && node.label() == Some(label)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .unwrap_or_else(|| panic!("Missing {label} shortcut at {width}px"));
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "{label} shortcut overflows {width}px: {bounds:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn narrow_current_work_keeps_reported_rows_and_unknown_scheduler_state_visible() {
        let snapshot = json!({
            "hub_online":true,
            "observability":{
                "enabled":true,
                "active_request_count":1,
                "active_requests":[{
                    "request_id":"current-narrow",
                    "request_id_exact":true,
                    "action":"local_ai_repo",
                    "agent":"codex",
                    "age_ms":1200
                }]
            }
        });
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let width = 620.0;
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 420.0),
                )),
                ..Default::default()
            },
            |ui| {
                let _ = global::current_work(
                    ui,
                    settings::Locale::English,
                    Some(&snapshot),
                    Some(&snapshot["observability"]),
                    None,
                    None,
                    true,
                    None,
                    None,
                    None,
                );
            },
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        for expected in [
            "Current work",
            "API request",
            "Active requests",
            "Running jobs",
            "Queued jobs",
            "Scheduler state not reported.",
            "Find trace",
        ] {
            assert!(
                labels.contains(&expected),
                "Missing {expected} at {width}px: {labels:?}"
            );
        }
        for (_, node) in &update.nodes {
            if matches!(node.label().or_else(|| node.value()), Some("API request" | "Find trace")) {
                let bounds = node.bounds().unwrap();
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                    "Current-work operation overflows {width}px: {bounds:?}"
                );
            }
        }
    }

    #[test]
    fn home_next_step_prioritizes_retained_work_and_connection_recovery() {
        use settings::HubEntryStatus as Status;

        assert_eq!(
            home_primary_action(Status::Offline, true, true),
            HomePrimaryAction::Resume,
            "An offline Hub must not hide work retained in this window"
        );
        assert_eq!(
            home_primary_action(Status::Offline, true, false),
            HomePrimaryAction::StartHub
        );
        assert_eq!(
            home_primary_action(Status::Unknown, false, false),
            HomePrimaryAction::CheckConnection
        );
        for state in [Status::Unknown, Status::Error] {
            assert_eq!(
                home_primary_action(state, true, false),
                HomePrimaryAction::CheckConnection
            );
        }
        for state in [Status::Online, Status::Checking] {
            assert_eq!(
                home_primary_action(state, false, false),
                HomePrimaryAction::ChooseProject,
                "Global Home should offer the project picker without a duplicate connection check"
            );
            assert_eq!(
                home_primary_action(state, true, false),
                HomePrimaryAction::OpenTasks,
                "A running probe should not invite a duplicate check"
            );
        }
    }

    #[test]
    fn global_home_describes_projects_and_reports_missing_inventory_honestly() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.service = Some(true);
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(900.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.home(ui, &context),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value().map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|label| label == "Current work"));
        assert!(labels.iter().any(|label| label == "Hub overview"));
        assert!(labels.iter().any(|label| {
            label == "Overview not loaded. Refresh to try again."
        }));
        assert!(!labels.iter().any(|label| label == "Project inventory not reported"));
        assert!(!labels
            .iter()
            .any(|label| label.contains("Loading projects")));
    }

    #[test]
    fn overview_latency_preserves_missing_observations_and_real_zero() {
        let samples: Vec<_> = [
            Some(0.0),
            Some(28.5),
            None,
            Some(f64::NAN),
            Some(f64::INFINITY),
            Some(-1.0),
            Some(41.0),
        ]
        .into_iter()
        .map(|p95_ms| summary::LiveTelemetrySample {
            scope: "fixture-project".into(),
            observed_at_s: 1,
            requests: None,
            p95_ms,
            queue_ms: None,
        })
        .collect();
        assert_eq!(
            home_latency_values(&samples),
            vec![Some(0.0), Some(28.5), None, None, None, None, Some(41.0)]
        );
        assert!(home_latency_values(&[]).is_empty());
        assert_eq!(
            metric(
                Some(&json!({"success":false,"observability":{"active_request_count":0}})),
                "observability",
                "telemetry.summary",
                "active_request_count"
            ),
            "—",
            "Failed observations must not look like a healthy empty queue"
        );
        assert_eq!(
            metric(
                Some(&json!({
                    "success":true,
                    "observability":{"active_request_count":0},
                    "dependency_status":{"telemetry.summary":{"degraded":true}}
                })),
                "observability",
                "telemetry.summary",
                "active_request_count"
            ),
            "—",
            "A degraded telemetry source must not look like an empty queue"
        );
        assert_eq!(
            metric(
                Some(&json!({
                    "success":true,
                    "scheduler":{"pending_jobs_total":0,"inflight":2},
                    "dependency_status":{"scheduler":{"degraded":true}}
                })),
                "scheduler",
                "scheduler",
                "pending_jobs_total"
            ),
            "—",
            "A degraded scheduler must not report its old total as current"
        );
        assert_eq!(
            metric(
                Some(&json!({
                    "success":true,
                    "observability":{"active_request_count":0},
                    "scheduler":{"pending_jobs_total":0},
                    "dependency_status":{"telemetry.summary":{"degraded":false},"scheduler":{"degraded":false}}
                })),
                "observability",
                "telemetry.summary",
                "active_request_count"
            ),
            "0",
            "An explicit zero from a healthy source remains visible"
        );
    }

    #[test]
    fn overview_chart_values_keep_count_and_duration_units_distinct() {
        assert_eq!(
            home_chart_value(7.0, "events", settings::Locale::English),
            "7"
        );
        assert_eq!(
            home_chart_value(12.5, "ms", settings::Locale::English),
            "12.5 ms"
        );
        assert_eq!(
            home_chart_value(7.0, "events", settings::Locale::Czech),
            "7"
        );
        assert_eq!(
            translations::text(settings::Locale::Czech, "HTTP events"),
            "Události HTTP"
        );
    }

    #[test]
    fn overview_chart_summaries_expose_sample_age_values_and_missing_metrics() {
        use eframe::egui;

        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let samples = vec![
            summary::LiveTelemetrySample {
                scope: "fixture-project".into(),
                observed_at_s: now.saturating_sub(90),
                requests: Some(4),
                p95_ms: Some(12.5),
                queue_ms: None,
            },
            summary::LiveTelemetrySample {
                scope: "fixture-project".into(),
                observed_at_s: now,
                requests: None,
                p95_ms: None,
                queue_ms: Some(0.0),
            },
        ];
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(535.0, 500.0),
                )),
                ..Default::default()
            },
            |ui| home_live_charts(ui, crate::settings::Locale::English, &samples, false),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value().or_else(|| node.label()).map(str::to_owned))
            .collect::<Vec<_>>();
        assert!(labels.iter().any(|label| label.contains("Sample history · 2")));
        assert!(update.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::DisclosureTriangle
                && node.label() == Some("Sample history · 2")
                && node.is_expanded() == Some(false)
        }));
        assert!(
            labels.iter().any(|label| label == "Response time · p95")
                && labels.iter().any(|label| label == "—"),
            "Missing p95 label or unavailable value in chart accessibility output: {labels:?}"
        );
        assert!(
            labels.iter().any(|label| label == "Average queue wait")
                && labels.iter().any(|label| label == "0.0 ms"),
            "Missing queue-wait label or zero value with milliseconds in chart accessibility output: {labels:?}"
        );
        assert!(!labels.iter().any(|label| label.contains("Recent observations")));
        assert!(!labels.iter().any(|label| label.contains("12.5 ms")));

        let keyboard_input = |key| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(535.0, 500.0),
            )),
            events: vec![egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&context, keyboard_input(egui::Key::Tab), |ui| {
            home_live_charts(ui, crate::settings::Locale::English, &samples, false)
        });
        let expanded = crate::run_ui_frame(&context, keyboard_input(egui::Key::Enter), |ui| {
            home_live_charts(ui, crate::settings::Locale::English, &samples, false)
        });
        let expanded_update = expanded.platform_output.accesskit_update.unwrap();
        let expanded_labels = expanded_update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value().or_else(|| node.label()).map(str::to_owned))
            .collect::<Vec<_>>();
        assert!(expanded_update.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::DisclosureTriangle
                && node.label() == Some("Sample history · 2")
                && node.is_expanded() == Some(true)
        }));
        assert!(expanded_labels.iter().any(|label| label.contains("12.5 ms")));
        assert!(expanded_labels.iter().any(|label| label.contains("4 events")));
        assert!(expanded_labels.iter().any(|label| label.contains("No sample reported")));

        let czech_now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let mut czech_samples = samples.clone();
        czech_samples[1].observed_at_s = czech_now.saturating_sub(30);
        let czech_context = egui::Context::default();
        theme::install(&czech_context);
        czech_context.enable_accesskit();
        let czech_output = crate::run_ui_frame(
            &czech_context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(535.0, 500.0),
                )),
                ..Default::default()
            },
            |ui| home_live_charts(ui, crate::settings::Locale::Czech, &czech_samples, false),
        );
        let czech_update = czech_output.platform_output.accesskit_update.unwrap();
        let czech_labels = czech_update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value().or_else(|| node.label()))
            .collect::<Vec<_>>();
        assert!(czech_labels.iter().any(|label| label.contains("Historie vzorků · 2")));
        let updated_age = czech_labels.iter().find_map(|label| {
            label
                .split_once("Aktualizováno před ")
                .and_then(|(_, updated)| updated.split_once(" s"))
                .map(|(age, _)| age)
                .and_then(|age| age.parse::<u64>().ok())
        });
        let age_limit = 30 + std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs()
            .saturating_sub(czech_now);
        assert!(
            updated_age.is_some_and(|age| (30..=age_limit).contains(&age)),
            "Expected measured Czech sample age in 30..={age_limit}s, got {updated_age:?}: {czech_labels:?}"
        );
        assert!(!czech_labels.iter().any(|label| label.contains("Nedávná pozorování")));
    }

    #[test]
    fn overview_live_charts_choose_readable_measured_columns_at_compact_widths() {
        use eframe::egui;

        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let samples = [
            summary::LiveTelemetrySample {
                scope: "process".into(),
                observed_at_s: now.saturating_sub(30),
                requests: Some(5),
                p95_ms: Some(10.0),
                queue_ms: Some(2.0),
            },
            summary::LiveTelemetrySample {
                scope: "process".into(),
                observed_at_s: now,
                requests: Some(7),
                p95_ms: Some(12.5),
                queue_ms: Some(3.0),
            },
        ];
        for (locale, width) in [
            (settings::Locale::English, 535.0),
            (settings::Locale::English, 659.0),
            (settings::Locale::Czech, 535.0),
            (settings::Locale::Czech, 659.0),
        ] {
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 420.0),
                    )),
                    ..Default::default()
                },
                |ui| home_live_charts(ui, locale, &samples, false),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let find = |expected: &str| {
                update.nodes.iter()
                    .find(|(_, node)| node.label() == Some(expected) || node.value() == Some(expected))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing chart value {expected} at {width}pt / {locale:?}"))
            };
            let full_labels = [
                translations::text(locale, "HTTP events since Hub restart").to_owned(),
                translations::text(locale, "Response time · p95").to_owned(),
                translations::text(locale, "Average queue wait").to_owned(),
            ];
            let values = ["7", "12.5 ms", "3.0 ms"];
            let bounds = [
                find(full_labels[0].as_str()),
                find(values[0]),
                find(full_labels[1].as_str()),
                find(values[1]),
                find(full_labels[2].as_str()),
                find(values[2]),
            ];
            let centers = [
                (bounds[0].y0 + bounds[0].y1) / 2.0,
                (bounds[2].y0 + bounds[2].y1) / 2.0,
                (bounds[4].y0 + bounds[4].y1) / 2.0,
            ];
            let first_row_count = centers.iter().filter(|center| (**center - centers[0]).abs() < 5.0).count();
            assert!(first_row_count >= 2, "charts should avoid a full vertical tower at {width}pt / {locale:?}: {centers:?}");
            if width >= 659.0 {
                assert!(centers.iter().all(|center| (*center - centers[0]).abs() < 5.0),
                    "three charts should share one row when translated headers fit at {width}pt / {locale:?}: {centers:?}");
            }
            assert!(bounds.iter().all(|rect| rect.x0 >= 0.0 && rect.x1 <= f64::from(width)),
                "chart labels/values must remain within viewport at {width}pt / {locale:?}: {bounds:?}");
        }

        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        context.style_mut_of(context.theme(), |style| {
            if let Some(font) = style.text_styles.get_mut(&egui::TextStyle::Small) {
                font.size *= 1.7;
            }
        });
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(535.0, 500.0),
                )),
                ..Default::default()
            },
            |ui| home_live_charts(ui, settings::Locale::Czech, &samples, false),
        );
        let nodes = output.platform_output.accesskit_update.unwrap();
        for expected in [
            "Události HTTP od restartu Hubu",
            "7",
            "Doba odezvy · p95",
            "12.5 ms",
            "Průměrné čekání ve frontě",
            "3.0 ms",
        ] {
            assert!(nodes.nodes.iter().any(|(_, node)| {
                node.label() == Some(expected) || node.value() == Some(expected)
            }), "enlarged Czech chart label missing: {expected}");
        }
    }

    #[test]
    fn overview_http_event_chart_names_cumulative_scope() {
        use eframe::egui;

        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        for (scope, locale, expected) in [
            (
                "process",
                settings::Locale::English,
                "HTTP events since Hub restart",
            ),
            (
                "window",
                settings::Locale::English,
                "HTTP events in selected period",
            ),
            (
                "process",
                settings::Locale::Czech,
                "Události HTTP od restartu Hubu",
            ),
            (
                "window",
                settings::Locale::Czech,
                "Požadavky HTTP ve zvoleném období",
            ),
        ] {
            let samples = [summary::LiveTelemetrySample {
                scope: scope.into(),
                observed_at_s: now,
                requests: Some(4),
                p95_ms: Some(12.5),
                queue_ms: Some(0.0),
            }];
            for width in [800.0, 1200.0] {
                let context = egui::Context::default();
                theme::install(&context);
                context.enable_accesskit();
                let output = crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 500.0),
                        )),
                        ..Default::default()
                    },
                    |ui| home_live_charts(ui, locale, &samples, false),
                );
                let labels = output
                    .platform_output
                    .accesskit_update
                    .unwrap()
                    .nodes
                    .iter()
                    .filter_map(|(_, node)| {
                        node.value().or_else(|| node.label()).map(str::to_owned)
                    })
                    .collect::<Vec<_>>();
                assert!(
                    labels.iter().any(|label| label == expected),
                    "missing {expected} for {scope} at {width}px"
                );
            }
        }
    }

    #[test]
    fn home_health_section_returns_to_the_same_project_and_unsaved_work() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.service = Some(true);
        app.parked_plan_drafts
            .push_back(edited_plan("plan_desktop", "Keep this unsaved title"));
        let expected = app.parked_plan_drafts[0].patch();
        let expected_scope = app.scope_id;
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 1200.0));
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(screen),
                    ..Default::default()
                },
                |ui| app.home(ui, &context),
            )
        };
        let find_button = |output: egui::FullOutput, label: &str| {
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button && node.label() == Some(label))
                        .then(|| node.bounds().unwrap())
                })
                .unwrap_or_else(|| panic!("Missing navigation action: {label}"))
        };
        let details = find_button(render(&mut app), "Performance & health");
        click_button(&context, details, screen, |ui| app.home(ui, &context));
        let back = find_button(render(&mut app), "Back to overview");
        assert_eq!(app.current(), "Overview");
        assert_eq!(app.scope_id, expected_scope);
        click_button(&context, back, screen, |ui| app.home(ui, &context));
        let overview = render(&mut app);
        assert!(overview
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| node.value() == Some("Keep this unsaved title")));
        assert_eq!(app.parked_plan_drafts[0].patch(), expected);
        assert_eq!(app.repo, "/fixture-repository");
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn wide_home_keeps_project_tools_and_live_chart_on_the_first_screen() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.service = Some(true);
        app.live_telemetry_samples
            .push(summary::LiveTelemetrySample {
                scope: "fixture-project".into(),
                observed_at_s: 1,
                requests: Some(3),
                p95_ms: Some(17.0),
                queue_ms: Some(0.0),
            });
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        for label in [
            "View plan board",
            "Open knowledge",
            "Open activity",
            "Explore models",
            "Response time · p95",
            "17 ms",
            "Browse projects",
        ] {
            let bounds = update
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label().or_else(|| node.value()) == Some(label))
                        .then(|| node.bounds().unwrap())
                })
                .unwrap_or_else(|| panic!("Missing overview content: {label}"));
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= 1200.0 && bounds.y1 <= 760.0,
                "Project tools and live health should be visible together: {label} at {bounds:?}"
            );
        }
        {
            let label = "Browse projects";
            assert!(
                output.shapes.iter().any(|clipped| {
                    if let egui::Shape::Text(text) = &clipped.shape {
                        text.galley.text() == label
                            && clipped.clip_rect.contains_rect(egui::Rect::from_min_size(
                                text.pos,
                                text.galley.size(),
                            ))
                    } else {
                        false
                    }
                }),
                "{label} must be painted inside the first overview viewport"
            );
        }
        {
            let label = "17 ms";
            assert!(
                output.shapes.iter().any(|clipped| {
                    if let egui::Shape::Text(text) = &clipped.shape {
                        text.galley.text() == label
                            && clipped.clip_rect.contains_rect(egui::Rect::from_min_size(
                                text.pos,
                                text.galley.size(),
                            ))
                    } else {
                        false
                    }
                }),
                "{label} must be painted inside the first overview viewport"
            );
        }
        assert!(app.operations.is_empty());
    }

    #[test]
    fn home_resumes_a_real_cached_plan_draft_at_both_window_sizes() {
        for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "/fixture-repository".into();
            let (page, view) = view_destination("Plans").unwrap();
            app.navigate(page, view);
            let draft = edited_plan("plan_desktop", "Finish the native task editor");
            let expected_patch = draft.patch();
            app.entity = draft.plan_id.clone();
            app.plan_task = draft.task_id.clone();
            app.revision = draft.revision.clone();
            app.plan_draft = Some(draft);
            let (page, view) = view_destination("Overview").unwrap();
            app.navigate(page, view);
            assert!(
                app.plan_draft.is_none(),
                "The draft should be retained in the Plans cache"
            );

            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let screen_rect = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(screen_rect),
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
            assert!(text.contains(&"Continue working"));
            assert!(text.contains(&"Finish the native task editor"));
            assert!(text.contains(&"Unsaved changes stay in this window until you save them."));
            assert!(!text.contains(&"Review all drafts"));
            let resume: Vec<_> = update
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some("Resume")
                })
                .map(|(_, node)| node.bounds().unwrap())
                .collect();
            assert_eq!(resume.len(), 1);
            assert!(
                resume[0].x1 <= f64::from(size.x) && resume[0].y1 <= f64::from(size.y),
                "The first Resume action must remain visible at {size:?}: {:?}",
                resume[0]
            );
            click_button(&context, resume[0], screen_rect, |ui| app.render_ui(ui));

            assert_eq!(app.current(), "Plans");
            assert_eq!(app.entity, "plan_desktop");
            assert_eq!(app.plan_task, "task_ui");
            let restored = app.plan_draft.as_ref().unwrap();
            assert_eq!(restored.patch(), expected_patch);
            assert_eq!(restored.revision, "reviewed-plan-revision");
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn online_resume_header_keeps_project_and_draft_without_duplicate_action() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.service = Some(true);
        app.parked_plan_drafts
            .push_back(edited_plan("plan_desktop", "Finish the native task editor"));
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(900.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"fixture-repository"));
        assert!(
            !labels.contains(&"Online") && !labels.contains(&"Připojeno"),
            "Project Home must not duplicate the shell connection status: {labels:?}"
        );
        assert!(labels.contains(&"Continue working"));
        assert!(labels.contains(&"Finish the native task editor"));
        assert!(labels.contains(&"Resume"));
        assert!(!labels.contains(&"Continue draft"));
        assert!(!labels.contains(&"Continue where you left off. Your draft is still open."));
        assert!(!labels.contains(&"Start Hub") && !labels.contains(&"Check connection"));
    }

    #[test]
    fn global_home_header_groups_history_and_project_browse_actions() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            assert!(!app.home_global_links(ui, &context, true));
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"View all requests"));
        assert!(labels.contains(&"Browse projects"));
    }

    #[test]
    fn continue_working_shows_three_real_drafts_and_opens_the_full_inventory() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        for index in 1..=4 {
            app.parked_plan_drafts.push_back(edited_plan(
                &format!("plan_{index}"),
                &format!("Draft work item {index}"),
            ));
        }
        let inventory = app.draft_inventory();
        assert_eq!(inventory.len(), 4);
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let screen_rect = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0));
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(screen_rect),
                ..Default::default()
            },
            |ui| {
                assert!(!app.continue_working(ui, &context));
            },
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let text: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert_eq!(text.iter().filter(|&&label| label == "Resume").count(), 3);
        for entry in inventory.iter().take(3) {
            assert!(text.contains(&entry.title.as_str()));
        }
        assert!(!text.contains(&inventory[3].title.as_str()));
        let review = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Review all drafts"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        click_button(&context, review, screen_rect, |ui| {
            app.continue_working(ui, &context);
        });
        assert!(app.shell.drafts_open);
        assert_eq!(app.draft_inventory().len(), 4);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn clean_plan_data_does_not_create_continue_working_activity() {
        let mut app = Desktop::ready_for_test();
        let mut draft = edited_plan("plan_desktop", "Already saved title");
        draft.edited = draft.original.clone();
        app.parked_plan_drafts.push_back(draft);
        assert!(app.draft_inventory().is_empty());
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            assert!(!app.continue_working(ui, &context));
        });
        let update = output.platform_output.accesskit_update.unwrap();
        assert!(!update.nodes.iter().any(|(_, node)| {
            matches!(
                node.label().or_else(|| node.value()),
                Some("Continue working" | "Resume" | "Review all drafts")
            )
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn home_cards_keep_long_project_names_and_large_observed_metrics_inside_the_window() {
        for (width, height) in [(800.0, 500.0), (1200.0, 760.0)] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            let project_name = "a-very-long-project-name-".repeat(10);
            app.repo = format!("/fixture/{project_name}");
            app.service = Some(true);
            app.snapshot_view = "Overview".into();
            app.snapshot = Some(json!({
                "hub_online":true,
                "observability":{"active_request_count":u64::MAX},
                "scheduler":{"pending_jobs_total":u64::MAX,"inflight":u64::MAX}
            }));
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, height),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let value = u64::MAX.to_string();
            let mut inspected = 0;
            for (_, node) in &update.nodes {
                if node.label().or_else(|| node.value()).is_some_and(|label| {
                    label == project_name
                        || label == value
                        || label == "View plan board"
                        || label.starts_with("Active requests · ")
                        || label.starts_with("Queued jobs · ")
                        || label.starts_with("Running jobs · ")
                }) {
                    let bounds = node.bounds().unwrap();
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "Home content overflows {width}×{height}: {:?} at {bounds:?}",
                        node.label().or_else(|| node.value())
                    );
                    inspected += 1;
                }
            }
            assert!(
                inspected >= 8,
                "All Home metrics and workspace labels must be rendered: {:?}",
                update
                    .nodes
                    .iter()
                    .filter_map(|(_, node)| node.label())
                    .collect::<Vec<_>>()
            );
            assert!(
                !update.nodes.iter().any(|(_, node)| {
                    matches!(node.label().or_else(|| node.value()), Some("Online" | "Připojeno"))
                }),
                "Scoped Home should leave connection status to the shell"
            );
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn home_prefers_fresh_service_status_and_exposes_metrics_period_for_cached_data() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.service = Some(false);
        app.snapshot_view = "Overview".into();
        app.snapshot = Some(json!({"hub_online":true,"observability":{"active_request_count":3}}));
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| app.home(ui, &context));
        let update = output.platform_output.accesskit_update.unwrap();
        let period_label = translations::text(app.locale, "Metrics period");
        let cached_warning = translations::text(
            app.locale,
            "Last reported · Showing cached observations. Refresh after the Hub reconnects.",
        );
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|text| text == period_label));
        let period_label_id = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Label
                    && node.label().or_else(|| node.value()) == Some(period_label)
            })
            .map(|(id, _)| id.to_owned())
            .unwrap_or_else(|| panic!("{} label should be rendered", period_label));
        assert!(update.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::ComboBox
                && node.labelled_by().contains(&period_label_id)
        }), "Overview metrics period ComboBox must be labelled by {period_label}");
        assert!(labels.iter().any(|text| text == cached_warning));
        assert!(
            !labels
                .iter()
                .any(|text| matches!(text.as_str(), "Online" | "Offline" | "Připojeno")),
            "Project Home should leave the connection badge to the shell: {labels:?}"
        );
    }

    #[test]
    fn failed_service_check_does_not_reuse_a_cached_online_label() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::Czech;
        app.probe_failed = true;
        app.service = None;
        app.snapshot_view = "Overview".into();
        app.snapshot = Some(json!({"hub_online":true}));
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| app.home(ui, &context));
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|text| text == "Kontrola selhala"));
        assert!(!labels.iter().any(|text| text == "Online" || text == "Připojeno"));
    }

    #[test]
    fn shell_heading_hides_only_duplicate_global_home_title() {
        let context = egui::Context::default();
        context.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.service = Some(false);
        app.snapshot_view = "Overview".into();
        app.snapshot = Some(json!({"hub_online":false}));
        let size = egui::vec2(650.0, 500.0);
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput { screen_rect: Some(screen), ..Default::default() },
            |ui| app.home_with_heading(ui, &context, true),
        );
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(!labels.iter().any(|text| text == "Hub overview"));
        assert!(labels.iter().any(|text| text == "Offline"));
        assert!(labels.iter().any(|text| text == "Start Hub"));
        assert!(!labels.iter().any(|text| text == "View all requests"));

        app.service = Some(true);
        app.snapshot = Some(json!({"hub_online":true}));
        let online = crate::run_ui_frame(
            &context,
            egui::RawInput { screen_rect: Some(screen), ..Default::default() },
            |ui| app.home_with_heading(ui, &context, true),
        );
        let nodes = online.platform_output.accesskit_update.unwrap().nodes;
        for action in ["Browse projects", "View all requests"] {
            assert!(nodes.iter().any(|(_, node)| node.label() == Some(action)));
        }

        let mut scoped = Desktop::ready_for_test();
        scoped.auto_probe = false;
        scoped.service = Some(true);
        scoped.repo = "C:/projects/atlas".into();
        scoped.snapshot_view = "Overview".into();
        scoped.snapshot = Some(json!({"hub_online":true}));
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput { screen_rect: Some(screen), ..Default::default() },
            |ui| scoped.home_with_heading(ui, &context, true),
        );
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|text| text == "atlas"));
        assert!(
            !labels.iter().any(|text| text == "Online" || text == "Připojeno"),
            "Project overview repeated the shell connection status: {labels:?}"
        );
        assert!(!labels.iter().any(|text| text == "Hub overview"));
    }

    #[test]
    fn empty_project_overview_exposes_one_browse_route_in_both_locales() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.service = Some(true);
            (app.page, app.view) = view_destination("Overview").unwrap();
            app.snapshot_view = "Overview".into();
            app.snapshot = Some(json!({
                "success":true,
                "hub_online":true,
                "preprocessing":{"success":true,"enabled":false,"projects":[]},
                "observability":{"enabled":true,"active_request_count":0,"active_requests":[]},
                "scheduler":{"enabled":true,"inflight":0,"pending_jobs_total":0,"pending_jobs":[]}
            }));
            app.inventory_loaded_at = Some(std::time::Instant::now());
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let size = egui::vec2(800.0, 500.0);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
            let render = |app: &mut Desktop| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput { screen_rect: Some(screen), ..Default::default() },
                    |ui| app.home(ui, &context),
                )
            };
            let _ = render(&mut app);
            let initial = render(&mut app);
            let initial_tree = initial.platform_output.accesskit_update.unwrap();
            let browse = translations::text(locale, "Browse projects");
            let projects_tab_label = match locale {
                crate::settings::Locale::English => "Projects",
                crate::settings::Locale::Czech => "Projekty",
            };
            let accessible_has_text = |node: &egui::accesskit::Node, expected: &str| {
                [node.label(), node.value()].into_iter().flatten().any(|text| {
                    !text.trim().is_empty() && text.starts_with(expected)
                })
            };
            assert_eq!(
                initial_tree.nodes.iter().filter(|(_, node)| {
                    node.role() == egui::Role::Button
                        && accessible_has_text(node, browse)
                }).count(),
                1,
                "Overview should expose one project route for {locale:?}"
            );
            let directory_tab = initial_tree.nodes.iter().find(|(_, node)| {
                accessible_has_text(node, projects_tab_label)
            }).and_then(|(_, node)| node.bounds()).unwrap_or_else(|| {
                let accessible: Vec<_> = initial_tree.nodes.iter().map(|(_, node)| {
                    (node.role(), node.label(), node.value())
                }).collect();
                panic!("Projects tab unavailable for {locale:?}; accessible role/label/value: {accessible:?}")
            });
            click_button(&context, directory_tab, screen, |ui| app.home(ui, &context));
            let output = render(&mut app);
            let update = output.platform_output.accesskit_update.unwrap();
            let project_groups_label = match locale {
                crate::settings::Locale::English => "Project groups",
                crate::settings::Locale::Czech => "Skupiny projektů",
            };
            assert!(
                update.nodes.iter().any(|(_, node)| accessible_has_text(node, project_groups_label)),
                "Projects panel was not selected for {locale:?}; accessible role/label/value: {:?}",
                update.nodes.iter().map(|(_, node)| (node.role(), node.label(), node.value())).collect::<Vec<_>>()
            );
            let empty_state_label = match locale {
                crate::settings::Locale::English => "No registered projects yet",
                crate::settings::Locale::Czech => "Zatím nejsou registrované žádné projekty",
            };
            assert!(
                update.nodes.iter().any(|(_, node)| accessible_has_text(node, empty_state_label)),
                "Empty project state was not exposed for {locale:?}; expected {empty_state_label:?}, accessible role/label/value: {:?}",
                update.nodes.iter().map(|(_, node)| (node.role(), node.label(), node.value())).collect::<Vec<_>>()
            );
            assert_eq!(
                update.nodes.iter().filter(|(_, node)| {
                    node.role() == egui::Role::Button
                        && accessible_has_text(node, browse)
                }).count(),
                1,
                "Project picker must not be duplicated in the empty-project panel"
            );
            let browse_bounds = update.nodes.iter().find(|(_, node)| {
                node.role() == egui::Role::Button
                    && accessible_has_text(node, browse)
            }).and_then(|(_, node)| node.bounds()).expect("Browse projects action");
            click_button(&context, browse_bounds, screen, |ui| app.home(ui, &context));
            assert_eq!(app.current(), "Projects");
        }
    }

    #[test]
    fn project_group_heading_scopes_root_and_worktree_counts() {
        for (locale, group_label, scoped_counts) in [
            (
                crate::settings::Locale::English,
                "Project groups",
                "Registered roots: 3 · Worktrees: 1",
            ),
            (
                crate::settings::Locale::Czech,
                "Skupiny projektů",
                "Registrované kořenové složky: 3 · Pracovní stromy: 1",
            ),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.snapshot_view = "Projects".into();
            app.snapshot = Some(json!({
                "success": true,
                "projects": [
                    {
                        "name": "repo",
                        "canonical_root": "C:/repo/.git",
                        "root": "C:/repo",
                        "status": "ready",
                        "is_worktree": false
                    },
                    {
                        "name": "repo-worktree",
                        "canonical_root": "C:/repo/.git",
                        "root": "C:/repo/.worktrees/a",
                        "status": "running",
                        "is_worktree": true
                    },
                    {
                        "name": "other",
                        "canonical_root": "C:/other/.git",
                        "root": "C:/other",
                        "status": "unavailable",
                        "is_worktree": false
                    }
                ]
            }));
            app.inventory_loaded_at = Some(std::time::Instant::now());
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    assert!(!app.home_global_links(ui, &context, false));
                    app.home_projects_summary(
                        ui,
                        app.snapshot.as_ref(),
                        app.snapshot
                            .as_ref()
                            .is_some_and(crate::records::preprocessing_status_stale),
                    );
                },
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            let heading_count = update.nodes.iter().filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Label
                    && node.label().or_else(|| node.value()) == Some(group_label)
            }).count();
            assert_eq!(heading_count, 1, "one rendered group heading: {labels:?}");
            assert!(labels.iter().any(|text| *text == "2"), "group count should be 2: {labels:?}");
            assert!(labels.iter().any(|text| text.contains(scoped_counts)), "root and worktree scope should be explicit: {labels:?}");
            assert!(!labels.iter().any(|text| text.starts_with("Project overview")));
            assert!(!labels.iter().any(|text| text.starts_with("Přehled projektů")));
        }
    }
}
