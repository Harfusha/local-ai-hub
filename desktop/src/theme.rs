//! Native design system. Components share geometry, semantic color and focus states.
#[path = "i18n/theme.rs"]
mod translations;

use eframe::egui::{self, Color32, CornerRadius, FontId, Margin, Stroke, TextStyle};

pub(super) fn install(ctx: &egui::Context) {
    let mut fonts = egui::FontDefinitions::default();
    fonts.font_data.insert(
        "hub-regular".into(),
        egui::FontData::from_static(include_bytes!("../assets/fonts/OpenSans-Regular.ttf")).into(),
    );
    fonts.font_data.insert(
        "hub-semibold".into(),
        egui::FontData::from_static(include_bytes!("../assets/fonts/OpenSans-Semibold.ttf")).into(),
    );
    let proportional = fonts
        .families
        .entry(egui::FontFamily::Proportional)
        .or_default();
    proportional.insert(0, "hub-regular".into());
    let mut semibold = proportional.clone();
    semibold.insert(0, "hub-semibold".into());
    fonts
        .families
        .insert(egui::FontFamily::Name("hub-semibold".into()), semibold);
    ctx.set_fonts(fonts);
    for theme in [egui::Theme::Light, egui::Theme::Dark] {
        ctx.style_mut_of(theme, |style| {
            let dark = theme == egui::Theme::Dark;
            let background = if dark {
                rgb(17, 20, 27)
            } else {
                rgb(245, 247, 251)
            };
            let surface = if dark {
                rgb(25, 29, 38)
            } else {
                Color32::WHITE
            };
            let border = if dark {
                rgb(43, 49, 62)
            } else {
                rgb(226, 231, 240)
            };
            let ink = if dark {
                rgb(235, 239, 247)
            } else {
                rgb(31, 39, 55)
            };
            let secondary = if dark {
                rgb(157, 169, 189)
            } else {
                rgb(94, 108, 129)
            };
            let accent = if dark {
                rgb(139, 173, 255)
            } else {
                rgb(49, 91, 214)
            };
            let selection = if dark {
                rgb(35, 50, 77)
            } else {
                rgb(231, 239, 255)
            };
            style.text_styles.insert(
                TextStyle::Heading,
                FontId::new(26.0, egui::FontFamily::Name("hub-semibold".into())),
            );
            style
                .text_styles
                .insert(TextStyle::Body, FontId::proportional(14.0));
            style
                .text_styles
                .insert(TextStyle::Button, FontId::proportional(13.0));
            style
                .text_styles
                .insert(TextStyle::Small, FontId::proportional(12.0));
            style
                .text_styles
                .insert(TextStyle::Monospace, FontId::monospace(12.0));
            style.spacing.item_spacing = egui::vec2(8.0, 8.0);
            style.spacing.button_padding = egui::vec2(10.0, 6.0);
            style.spacing.interact_size = egui::vec2(40.0, 32.0);
            style.spacing.window_margin = Margin::same(20);
            style.spacing.indent = 16.0;
            style.visuals.panel_fill = background;
            style.visuals.window_fill = surface;
            style.visuals.extreme_bg_color = background;
            style.visuals.text_edit_bg_color = Some(surface);
            style.visuals.faint_bg_color = if dark {
                rgb(33, 37, 45)
            } else {
                rgb(239, 242, 247)
            };
            style.visuals.code_bg_color = background;
            style.visuals.weak_text_color = Some(secondary);
            style.visuals.hyperlink_color = accent;
            style.visuals.selection.bg_fill = selection;
            style.visuals.selection.stroke = Stroke::new(1.0, accent);
            style.visuals.window_stroke = Stroke::new(1.0, border);
            style.visuals.window_corner_radius = CornerRadius::same(12);
            style.visuals.menu_corner_radius = CornerRadius::same(8);
            style.visuals.warn_fg_color = if dark {
                rgb(248, 195, 107)
            } else {
                rgb(139, 86, 16)
            };
            style.visuals.error_fg_color = if dark {
                rgb(255, 145, 152)
            } else {
                rgb(180, 44, 63)
            };
            for widget in [
                &mut style.visuals.widgets.noninteractive,
                &mut style.visuals.widgets.inactive,
                &mut style.visuals.widgets.hovered,
                &mut style.visuals.widgets.active,
                &mut style.visuals.widgets.open,
            ] {
                widget.corner_radius = CornerRadius::same(7);
                widget.fg_stroke = Stroke::new(1.0, ink);
                widget.bg_stroke = Stroke::new(1.0, border);
                widget.bg_fill = surface;
                widget.weak_bg_fill = surface;
                widget.expansion = 0.0;
            }
            style.visuals.widgets.hovered.bg_fill = selection;
            style.visuals.widgets.hovered.weak_bg_fill = selection;
            style.visuals.widgets.hovered.bg_stroke = Stroke::new(1.0, accent);
            style.visuals.widgets.active.bg_stroke = Stroke::new(1.5, accent);
            style.visuals.widgets.active.bg_fill = selection;
            style.visuals.widgets.active.weak_bg_fill = selection;
            style.visuals.widgets.active.fg_stroke = Stroke::new(1.0, ink);
            style.visuals.widgets.open.weak_bg_fill = selection;
            style.visuals.widgets.noninteractive.fg_stroke.color = ink;
            style.visuals.widgets.inactive.weak_bg_fill = Color32::TRANSPARENT;
            style.visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0, border);
            style.visuals.striped = false;
        });
    }
}

fn rgb(r: u8, g: u8, b: u8) -> Color32 {
    Color32::from_rgb(r, g, b)
}

pub(super) fn card(ui: &egui::Ui) -> egui::Frame {
    egui::Frame::new()
        .fill(ui.visuals().window_fill)
        .corner_radius(9)
        .inner_margin(14)
}

/// Product headings use the embedded semibold face while default test contexts
/// can still fall back to their standard Heading style.
pub(super) fn title(text: impl Into<String>, size: f32) -> egui::RichText {
    egui::RichText::new(text)
        .text_style(TextStyle::Heading)
        .size(size)
        .strong()
}

pub(super) fn primary_button(ui: &mut egui::Ui, label: &str) -> egui::Response {
    let fill = if ui.visuals().dark_mode {
        rgb(64, 101, 225)
    } else {
        rgb(45, 87, 214)
    };
    let response = ui.add(
        egui::Button::new(title(label, 13.0).color(Color32::WHITE))
            .fill(fill)
            .stroke(Stroke::NONE)
            .corner_radius(8)
            .wrap_mode(egui::TextWrapMode::Wrap)
            .min_size(egui::vec2(0.0, 36.0)),
    );
    if response.has_focus() {
        ui.painter().rect_stroke(
            response.rect,
            8.0,
            Stroke::new(1.0, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response
}

pub(super) fn quiet_button(ui: &mut egui::Ui, label: &str) -> egui::Response {
    let response = ui.add(
        egui::Button::new(label)
            .frame(false)
            .wrap_mode(egui::TextWrapMode::Wrap)
            .min_size(egui::vec2(0.0, 32.0)),
    );
    if response.has_focus() {
        ui.painter().rect_stroke(
            response.rect,
            4.0,
            Stroke::new(1.0, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response
}

pub(super) fn navigation_toggle(
    ui: &mut egui::Ui,
    collapsed: bool,
    locale: crate::settings::Locale,
) -> egui::Response {
    let (rect, response) = ui.allocate_exact_size(egui::vec2(30.0, 30.0), egui::Sense::click());
    let english = if collapsed {
        "Expand navigation"
    } else {
        "Collapse navigation"
    };
    let label = translations::text(locale, english);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), label));
    if response.hovered() || response.has_focus() {
        ui.painter()
            .rect_filled(rect, 6.0, ui.visuals().faint_bg_color);
    }
    for y in [-5.0, 0.0, 5.0] {
        ui.painter().line_segment(
            [
                rect.center() + egui::vec2(-7.0, y),
                rect.center() + egui::vec2(7.0, y),
            ],
            Stroke::new(1.5, muted(ui)),
        );
    }
    if response.has_focus() {
        ui.painter().rect_stroke(
            rect,
            6.0,
            Stroke::new(1.5, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response
}

pub(super) fn tab(ui: &mut egui::Ui, label: &str, selected: bool) -> egui::Response {
    let enabled = ui.is_enabled();
    let color = if !enabled {
        ui.visuals().widgets.inactive.fg_stroke.color
    } else if selected {
        ui.visuals().text_color()
    } else {
        muted(ui)
    };
    let mut font = TextStyle::Heading.resolve(ui.style());
    font.size = 13.0;
    let natural = ui
        .painter()
        .layout_no_wrap(label.to_owned(), font.clone(), color)
        .size()
        .x;
    // In a wrapped row `available_width` is only the remainder after earlier
    // items. Use the full inner row width so egui can move an oversized tab
    // intact to the next line instead of squeezing it into that remainder.
    let row_rect = ui.max_rect();
    let cursor = ui.cursor();
    let has_preceding_item = cursor.left() > row_rect.left() + 1.0;
    let width_limit = if has_preceding_item {
        row_rect.width()
    } else {
        ui.available_width()
    };
    let available = width_limit
        .min((ui.clip_rect().right() - row_rect.left()).max(0.0))
        .max(1.0);
    let width = (natural + 20.0).min(available);
    let text_width = (width - 20.0).max(1.0);
    let galley = ui
        .painter()
        .layout(label.to_owned(), font, color, text_width);
    let height = 34.0_f32.max(galley.size().y + 12.0);
    // Add directly to the caller's layout. A per-tab child scope resets the
    // cursor to the leftover width and prevents horizontal_wrapped from
    // moving a full-width tab intact to the next line.
    let response = ui.add_sized(
        egui::vec2(width, height),
        egui::Button::new(egui::RichText::new(label).color(Color32::TRANSPARENT))
            .selected(selected)
            .frame(false)
            .wrap_mode(egui::TextWrapMode::Truncate),
    );
    let rect = response.rect;
    response.widget_info(|| {
        egui::WidgetInfo::selected(egui::Role::Button, ui.is_enabled(), selected, label)
    });
    if enabled && (response.hovered() || response.has_focus()) {
        ui.painter()
            .rect_filled(rect, 6.0, ui.visuals().faint_bg_color);
    }
    ui.painter()
        .with_clip_rect(rect.shrink(5.0))
        .galley(rect.center() - galley.size() * 0.5, galley, color);
    if selected && enabled {
        ui.painter().line_segment(
            [
                rect.left_bottom() + egui::vec2(8.0, -1.0),
                rect.right_bottom() + egui::vec2(-8.0, -1.0),
            ],
            Stroke::new(2.0, accent(ui)),
        );
    }
    if response.has_focus() {
        ui.painter().rect_stroke(
            rect,
            6.0,
            Stroke::new(1.0, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response
}

pub(super) fn section(ui: &mut egui::Ui, text: &str) {
    ui.label(title(text, 11.5).color(ui.visuals().weak_text_color()));
}

pub(super) fn status_color(ui: &egui::Ui, state: Option<bool>) -> Color32 {
    match state {
        Some(true) if ui.visuals().dark_mode => rgb(110, 216, 175),
        Some(true) => rgb(30, 120, 87),
        Some(false) => ui.visuals().warn_fg_color,
        None => ui.visuals().weak_text_color(),
    }
}

pub(super) fn accent(ui: &egui::Ui) -> Color32 {
    ui.visuals().hyperlink_color
}

pub(super) fn muted(ui: &egui::Ui) -> Color32 {
    ui.visuals().weak_text_color()
}

/// A compact semantic label, with readable text as well as color.
pub(super) fn badge(ui: &mut egui::Ui, text: &str, color: Color32) -> egui::Response {
    egui::Frame::new()
        .fill(color.gamma_multiply(if ui.visuals().dark_mode { 0.13 } else { 0.08 }))
        .corner_radius(5)
        .inner_margin(egui::Margin::symmetric(7, 3))
        .show(ui, |ui| {
            ui.label(egui::RichText::new(text).color(color).size(12.0).strong())
        })
        .inner
}

pub(super) fn section_heading(ui: &mut egui::Ui, title: &str, subtitle: &str) {
    ui.add(egui::Label::new(self::title(title, 17.0)).wrap());
    if !subtitle.is_empty() {
        ui.add(egui::Label::new(egui::RichText::new(subtitle).color(muted(ui)).size(12.0)).wrap());
    }
    ui.add_space(4.0);
}

pub(super) fn metric(ui: &mut egui::Ui, label: &str, value: &str, detail: &str, color: Color32) {
    card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal(|ui| {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(7.0, 16.0), egui::Sense::hover());
            ui.painter().circle_filled(egui::pos2(rect.center().x, rect.center().y), 3.0, color);
            ui.add(egui::Label::new(egui::RichText::new(label).color(muted(ui)).size(12.0)).wrap());
        });
        ui.add(egui::Label::new(title(value, 27.0)).wrap());
        if !detail.is_empty() {
            ui.add(
                egui::Label::new(egui::RichText::new(detail).color(muted(ui)).size(11.0)).wrap(),
            );
        }
    });
}

pub(super) fn empty_state(ui: &mut egui::Ui, title: &str, detail: &str) {
    ui.add(egui::Label::new(self::title(title, 17.0)).wrap());
    ui.add(egui::Label::new(egui::RichText::new(detail).color(muted(ui))).wrap());
}

pub(super) fn state_color(ui: &egui::Ui, state: &str) -> Color32 {
    match state.to_ascii_lowercase().as_str() {
        "completed" | "done" | "success" | "succeeded" | "healthy" | "online" | "verified"
        | "ready" | "available" => status_color(ui, Some(true)),
        "failed" | "error" | "critical" | "unhealthy" => ui.visuals().error_fg_color,
        "blocked" | "warning" | "cancelled" | "offline" | "stale" => ui.visuals().warn_fg_color,
        "running" | "in_progress" | "active" | "queued" | "pending" | "loading" => accent(ui),
        _ => muted(ui),
    }
}

/// Small vector icons keep navigation crisp at any display scale, without a font dependency.
pub(super) fn icon(painter: &egui::Painter, rect: egui::Rect, kind: usize, color: Color32) {
    let stroke = Stroke::new(1.6, color);
    let p = |x: f32, y: f32| {
        egui::pos2(
            rect.left() + x * rect.width(),
            rect.top() + y * rect.height(),
        )
    };
    let line = |points: &[(f32, f32)]| {
        painter.add(egui::Shape::line(
            points.iter().map(|&(x, y)| p(x, y)).collect(),
            stroke,
        ));
    };
    match kind {
        0 => {
            for (x, y) in [(0.08, 0.08), (0.56, 0.08), (0.08, 0.56), (0.56, 0.56)] {
                painter.rect_stroke(
                    egui::Rect::from_min_max(p(x, y), p(x + 0.34, y + 0.34)),
                    2.0,
                    stroke,
                    egui::StrokeKind::Inside,
                );
            }
        }
        1 => line(&[
            (0.08, 0.80),
            (0.08, 0.20),
            (0.40, 0.20),
            (0.50, 0.34),
            (0.92, 0.34),
            (0.92, 0.80),
            (0.08, 0.80),
        ]),
        2 => {
            for y in [0.20, 0.50, 0.80] {
                painter.circle_filled(p(0.15, y), 1.7, color);
                line(&[(0.35, y), (0.88, y)]);
            }
        }
        3 => {
            line(&[(0.5, 0.25), (0.5, 0.90)]);
            line(&[
                (0.5, 0.25),
                (0.30, 0.12),
                (0.08, 0.12),
                (0.08, 0.74),
                (0.30, 0.74),
                (0.5, 0.90),
                (0.70, 0.74),
                (0.92, 0.74),
                (0.92, 0.12),
                (0.70, 0.12),
                (0.5, 0.25),
            ]);
        }
        4 => {
            painter.rect_stroke(
                egui::Rect::from_min_max(p(0.23, 0.23), p(0.77, 0.77)),
                3.0,
                stroke,
                egui::StrokeKind::Inside,
            );
            for a in [0.36, 0.64] {
                line(&[(a, 0.04), (a, 0.23)]);
                line(&[(a, 0.77), (a, 0.96)]);
                line(&[(0.04, a), (0.23, a)]);
                line(&[(0.77, a), (0.96, a)]);
            }
        }
        5 => line(&[
            (0.04, 0.55),
            (0.24, 0.55),
            (0.40, 0.12),
            (0.59, 0.88),
            (0.75, 0.40),
            (0.96, 0.40),
        ]),
        _ => {
            for (y, x) in [(0.22, 0.65), (0.50, 0.32), (0.78, 0.60)] {
                line(&[(0.08, y), (x - 0.12, y)]);
                line(&[(x + 0.12, y), (0.92, y)]);
                painter.circle_stroke(p(x, y), 2.6, stroke);
            }
        }
    }
}

pub(super) fn nav_button(
    ui: &mut egui::Ui,
    label: &str,
    page: usize,
    selected: bool,
    compact: bool,
    locale: crate::settings::Locale,
) -> egui::Response {
    // A long subsection label can grow the scroll area's measured content.
    // Primary hit targets must stay within the fixed rail on later frames.
    let width = ui.available_width().min(ui.clip_rect().right() - ui.cursor().left()).max(0.0);
    let enabled = ui.is_enabled();
    let mut font = if selected {
        TextStyle::Heading.resolve(ui.style())
    } else {
        TextStyle::Body.resolve(ui.style())
    };
    font.size = 13.0;
    let galley = (!compact).then(|| {
        ui.painter()
            .layout_no_wrap(label.to_owned(), font.clone(), Color32::PLACEHOLDER)
    });
    let height = if compact {
        40.0
    } else {
        38.0_f32.max(galley.as_ref().map_or(0.0, |galley| galley.size().y + 8.0))
    };
    let accessible_label = navigation_accessible_label(locale, label);
    let response = ui
        .push_id(("theme_nav", page), |ui| {
            ui.add_sized(
                egui::vec2(width, height),
                egui::Button::new(
                    egui::RichText::new(accessible_label.clone()).color(Color32::TRANSPARENT),
                )
                    .selected(selected)
                    .frame(false)
                    .wrap_mode(egui::TextWrapMode::Truncate),
            )
        })
        .inner
        .on_hover_text(label);
    let rect = response.rect;
    response.widget_info(|| {
        egui::WidgetInfo::selected(
            egui::Role::Button,
            ui.is_enabled(),
            selected,
            accessible_label.clone(),
        )
    });
    let color = if !enabled {
        ui.visuals().widgets.inactive.fg_stroke.color
    } else if selected {
        accent(ui)
    } else if response.hovered() {
        ui.visuals().text_color()
    } else {
        muted(ui)
    };
    if enabled && (selected || response.hovered() || response.has_focus()) {
        ui.painter().rect_filled(
            rect,
            8.0,
            if selected {
                ui.visuals().selection.bg_fill
            } else {
                ui.visuals().faint_bg_color
            },
        );
    }
    if response.has_focus() {
        ui.painter().rect_stroke(
            rect,
            8.0,
            Stroke::new(1.5, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    if enabled && selected {
        ui.painter().rect_filled(
            egui::Rect::from_min_size(
                egui::pos2(rect.left() + 2.0, rect.top() + 8.0),
                egui::vec2(3.0, (rect.height() - 16.0).max(0.0)),
            ),
            2.0,
            accent(ui),
        );
    }
    let icon_rect = if compact {
        egui::Rect::from_center_size(rect.center(), egui::vec2(18.0, 18.0))
    } else {
        egui::Rect::from_center_size(
            egui::pos2(rect.left() + 21.0, rect.center().y),
            egui::vec2(18.0, 18.0),
        )
    };
    icon(ui.painter(), icon_rect, page, color);
    if let Some(galley) = galley {
        let text_origin = egui::pos2(rect.left() + 44.0, rect.center().y - galley.size().y * 0.5);
        ui.painter()
            .with_clip_rect(rect.shrink(3.0))
            .galley(text_origin, galley, color);
    }
    response
}

pub(super) fn navigation_accessible_label(
    locale: crate::settings::Locale,
    label: &str,
) -> String {
    translations::text(locale, "{} section").replace("{}", label)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_components_wrap_long_copy_and_keep_button_focus_visible() {
        let ctx = egui::Context::default();
        install(&ctx);

        for dark_mode in [false, true] {
            let mut visuals = if dark_mode {
                egui::Visuals::dark()
            } else {
                egui::Visuals::light()
            };
            visuals.dark_mode = dark_mode;
            ctx.set_visuals(visuals);

            let primary = "Připravit bezpečnou konfiguraci pro vyhledávací zařízení";
            let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(132.0);
                primary_button(ui, primary).request_focus();
            });
            let mut primary_height = 0.0;
            let mut primary_focused = false;
            let primary_output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(132.0);
                let response = primary_button(ui, primary);
                primary_height = response.rect.height();
                primary_focused = response.has_focus();
            });
            assert!(primary_height > 36.0);
            assert!(primary_focused);
            assert!(primary_output.shapes.iter().any(|shape| matches!(
                &shape.shape,
                egui::Shape::Text(text) if text.galley.text() == primary
            )));

            let quiet = "Otevřít podrobnosti a zkontrolovat úplnou historii požadavku";
            let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(132.0);
                quiet_button(ui, quiet).request_focus();
            });
            let mut quiet_height = 0.0;
            let mut quiet_focused = false;
            let quiet_output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(132.0);
                let response = quiet_button(ui, quiet);
                quiet_height = response.rect.height();
                quiet_focused = response.has_focus();
            });
            assert!(quiet_height > 32.0);
            assert!(quiet_focused);
            assert!(quiet_output.shapes.iter().any(|shape| matches!(
                &shape.shape,
                egui::Shape::Text(text) if text.galley.text() == quiet
            )));

            let mut component_text = Vec::new();
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(140.0);
                metric(
                    ui,
                    "Completed requests with full unit label",
                    "12,345 requests · 987,654 tokens",
                    "Counts include retained requests from the selected period.",
                    rgb(45, 170, 95),
                );
                empty_state(
                    ui,
                    "No matching requests",
                    "Try a wider time range or clear one of the active filters.",
                );
            });
            for shape in &output.shapes {
                if let egui::Shape::Text(text) = &shape.shape {
                    component_text.push(text.galley.text().to_owned());
                }
            }
            assert!(component_text.iter().any(|text| text == "Completed requests with full unit label"));
            assert!(component_text.iter().any(|text| text == "12,345 requests · 987,654 tokens"));
            assert!(component_text.iter().any(|text| text == "No matching requests"));
        }
    }

    #[test]
    fn vector_navigation_exposes_its_name_and_accepts_keyboard_activation() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        install(&ctx);
        let mut clicked = false;
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            ui.set_width(68.0);
            let response = nav_button(
                ui,
                "Knowledge",
                3,
                true,
                true,
                crate::settings::Locale::English,
            );
            response.request_focus();
        });
        let tree = output
            .platform_output
            .accesskit_update
            .expect("Accessible navigation");
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Knowledge section")
                && node.toggled() == Some(egui::accesskit::Toggled::True)));
        assert!(!output.shapes.iter().any(|clipped| matches!(
            &clipped.shape,
            egui::Shape::Text(text) if text.galley.text() == "Knowledge"
        )));
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                events: vec![egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
                ..Default::default()
            },
            |ui| {
                ui.set_width(68.0);
                clicked = nav_button(
                    ui,
                    "Knowledge",
                    3,
                    true,
                    true,
                    crate::settings::Locale::English,
                )
                .clicked();
            },
        );
        assert!(
            clicked,
            "The vector control must remain usable without a pointer"
        );
    }

    #[test]
    fn tab_button_accepts_enter_and_keeps_its_id_and_selected_state() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        install(&ctx);
        let mut initial_id = None;
        let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            let response = tab(ui, "All", false);
            initial_id = Some(response.id);
            response.request_focus();
        });
        let mut clicked = false;
        let mut activated_id = None;
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                events: vec![egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
                ..Default::default()
            },
            |ui| {
                let response = tab(ui, "All", false);
                activated_id = Some(response.id);
                clicked = response.clicked();
            },
        );
        assert!(clicked);
        assert_eq!(activated_id, initial_id);
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            tab(ui, "All", true);
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("All")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
        }));
    }

    #[test]
    fn long_tabs_wrap_inside_the_available_width_and_keep_the_full_accessible_name() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        install(&ctx);

        for label in [
            "Device search status and configuration",
            "Stav a konfigurace vyhledávacího zařízení",
        ] {
            let mut tab_rect = egui::Rect::NOTHING;
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(112.0);
                tab_rect = tab(ui, label, true).rect;
            });
            assert!(tab_rect.width() <= 112.0);
            assert!(tab_rect.height() > 34.0, "{label}");
            assert!(output.shapes.iter().any(|clipped| matches!(
                &clipped.shape,
                egui::Shape::Text(text) if text.galley.text() == label
                    && clipped.clip_rect.contains_rect(egui::Rect::from_min_size(text.pos, text.galley.size()))
            )));
            let tree = output.platform_output.accesskit_update.expect("Accessible tab");
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(label)
                    && node.toggled() == Some(egui::accesskit::Toggled::True)
            }));
        }
    }

    #[test]
    fn tab_with_only_a_few_points_left_moves_intact_to_the_next_wrapped_line() {
        let ctx = egui::Context::default();
        install(&ctx);
        let mut remainder = 0.0;
        let mut row_top = 0.0;
        let mut inner_left = 0.0;
        let mut tab_rect = egui::Rect::NOTHING;
        let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            ui.set_width(160.0);
            egui::Frame::new().inner_margin(12.0).show(ui, |ui| {
                let full_row_width = ui.max_rect().width();
                let full_row_right = ui.max_rect().right();
                ui.horizontal_wrapped(|ui| {
                    row_top = ui.cursor().top();
                    inner_left = ui.max_rect().left();
                    ui.spacing_mut().item_spacing.x = 0.0;
                    ui.allocate_space(egui::vec2(full_row_width - 6.0, 1.0));
                    // max_rect can grow after allocation; use original row edge
                    // against the advanced cursor to measure true pre-wrap space.
                    remainder = (full_row_right - ui.cursor().left()).max(0.0);
                    tab_rect = tab(ui, "Short", false).rect;
                });
            });
        });
        assert!((3.0..=8.0).contains(&remainder), "remaining width: {remainder}");
        assert!(tab_rect.width() > remainder + 20.0);
        assert_eq!(tab_rect.height(), 34.0);
        assert!(tab_rect.top() > row_top, "tab should start on another row");
        assert!(tab_rect.left() >= inner_left, "tab escaped frame padding");
    }

    #[test]
    fn compact_navigation_uses_icon_only_buttons_with_full_names_and_enter() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        install(&ctx);

        for (locale, page, label, expected_accessible_label) in [
            (
                crate::settings::Locale::English,
                0,
                "Settings, model and device configuration",
                "Settings, model and device configuration section",
            ),
            (
                crate::settings::Locale::Czech,
                1,
                "Nastavení modelů a vyhledávacího zařízení",
                "Sekce Nastavení modelů a vyhledávacího zařízení",
            ),
        ] {
            let mut rect = egui::Rect::NOTHING;
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(68.0);
                rect = nav_button(ui, label, page, false, true, locale).rect;
            });
            assert!(rect.width() <= 68.0);
            assert_eq!(rect.height(), 40.0, "{label}");
            assert!(!output.shapes.iter().any(|clipped| matches!(
                &clipped.shape,
                egui::Shape::Text(text) if text.galley.text() == label
            )));
            let tree = output.platform_output.accesskit_update.expect("Accessible navigation");
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(expected_accessible_label)
            }));

            let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                ui.set_width(68.0);
                nav_button(ui, label, page, false, true, locale).request_focus();
            });
            let mut clicked = false;
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    events: vec![egui::Event::Key {
                        key: egui::Key::Enter,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    }],
                    ..Default::default()
                },
                |ui| {
                    ui.set_width(68.0);
                    clicked = nav_button(ui, label, page, false, true, locale).clicked();
                },
            );
            assert!(clicked, "Enter should activate {label}");
        }
    }

    #[test]
    fn navigation_toggle_accessible_name_follows_locale_and_state() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        install(&ctx);

        for (locale, collapsed, expected) in [
            (crate::settings::Locale::English, true, "Expand navigation"),
            (crate::settings::Locale::Czech, true, "Rozbalit navigaci"),
            (
                crate::settings::Locale::English,
                false,
                "Collapse navigation",
            ),
            (crate::settings::Locale::Czech, false, "Sbalit navigaci"),
        ] {
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                navigation_toggle(ui, collapsed, locale);
            });
            let tree = output
                .platform_output
                .accesskit_update
                .expect("Accessible navigation toggle");
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(expected)
            }));
        }
    }
}
