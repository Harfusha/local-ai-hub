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
            style.spacing.item_spacing = egui::vec2(10.0, 10.0);
            style.spacing.button_padding = egui::vec2(12.0, 8.0);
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
        .stroke(ui.visuals().window_stroke)
        .corner_radius(12)
        .inner_margin(16)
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
    ui.add(
        egui::Button::new(title(label, 13.0).color(Color32::WHITE))
            .fill(fill)
            .stroke(Stroke::NONE)
            .corner_radius(8)
            .min_size(egui::vec2(0.0, 36.0)),
    )
}

pub(super) fn quiet_button(ui: &mut egui::Ui, label: &str) -> egui::Response {
    ui.add(
        egui::Button::new(label)
            .frame(false)
            .min_size(egui::vec2(0.0, 32.0)),
    )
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
            Stroke::new(1.0, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response
}

pub(super) fn tab(ui: &mut egui::Ui, label: &str, selected: bool) -> egui::Response {
    let color = if selected {
        ui.visuals().text_color()
    } else {
        muted(ui)
    };
    let mut font = TextStyle::Heading.resolve(ui.style());
    font.size = 13.0;
    let width = ui
        .painter()
        .layout_no_wrap(label.to_owned(), font.clone(), color)
        .size()
        .x
        + 28.0;
    let (rect, response) = ui.allocate_exact_size(egui::vec2(width, 34.0), egui::Sense::click());
    response.widget_info(|| {
        egui::WidgetInfo::selected(egui::Role::Button, ui.is_enabled(), selected, label)
    });
    if response.hovered() || response.has_focus() {
        ui.painter()
            .rect_filled(rect, 6.0, ui.visuals().faint_bg_color);
    }
    ui.painter().text(
        rect.center(),
        egui::Align2::CENTER_CENTER,
        label,
        font,
        color,
    );
    if selected {
        ui.painter().line_segment(
            [
                rect.left_bottom() + egui::vec2(12.0, -1.0),
                rect.right_bottom() + egui::vec2(-12.0, -1.0),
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
    ui.label(title(text, 10.5).color(ui.visuals().weak_text_color()));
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
            ui.label(egui::RichText::new(text).color(color).size(11.0).strong())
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
            let (rect, _) = ui.allocate_exact_size(egui::vec2(4.0, 12.0), egui::Sense::hover());
            ui.painter().rect_filled(rect, 2.0, color);
            ui.add(
                egui::Label::new(egui::RichText::new(label).color(muted(ui)).size(12.0)).truncate(),
            )
            .on_hover_text(label);
        });
        ui.add(egui::Label::new(title(value, 27.0)).truncate())
            .on_hover_text(value);
        if !detail.is_empty() {
            ui.add(
                egui::Label::new(egui::RichText::new(detail).color(muted(ui)).size(11.0)).wrap(),
            );
        }
    });
}

pub(super) fn empty_state(ui: &mut egui::Ui, title: &str, detail: &str) {
    card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.add_space(8.0);
        ui.label(self::title(title, 17.0));
        ui.add(egui::Label::new(egui::RichText::new(detail).color(muted(ui))).wrap());
        ui.add_space(8.0);
    });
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
) -> egui::Response {
    let height = if compact { 50.0 } else { 38.0 };
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width(), height),
        egui::Sense::click(),
    );
    response.widget_info(|| {
        egui::WidgetInfo::selected(
            egui::Role::Button,
            ui.is_enabled(),
            selected,
            format!("{label} section"),
        )
    });
    let color = if selected {
        accent(ui)
    } else if response.hovered() {
        ui.visuals().text_color()
    } else {
        muted(ui)
    };
    if selected || response.hovered() || response.has_focus() {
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
            Stroke::new(1.0, accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    let icon_rect = if compact {
        egui::Rect::from_center_size(rect.center() - egui::vec2(0.0, 8.0), egui::vec2(17.0, 17.0))
    } else {
        egui::Rect::from_center_size(
            egui::pos2(rect.left() + 21.0, rect.center().y),
            egui::vec2(18.0, 18.0),
        )
    };
    icon(ui.painter(), icon_rect, page, color);
    ui.painter().text(
        if compact {
            egui::pos2(rect.center().x, rect.bottom() - 11.0)
        } else {
            egui::pos2(rect.left() + 44.0, rect.center().y)
        },
        if compact {
            egui::Align2::CENTER_CENTER
        } else {
            egui::Align2::LEFT_CENTER
        },
        label,
        {
            let mut font = if selected {
                TextStyle::Heading.resolve(ui.style())
            } else {
                TextStyle::Body.resolve(ui.style())
            };
            font.size = if compact { 10.0 } else { 13.0 };
            font
        },
        color,
    );
    response
}

/// A compact, full-width destination with a persistent selected-state marker.
pub(super) fn view_button(ui: &mut egui::Ui, label: &str, selected: bool) -> egui::Response {
    let color = if selected { accent(ui) } else { muted(ui) };
    let response = ui.add_sized(
        [ui.available_width(), 29.0],
        egui::Button::new("")
            .left_text(egui::RichText::new(label).size(12.0).color(color))
            .selected(selected)
            .frame_when_inactive(selected)
            .corner_radius(6)
            .truncate(),
    );
    response.widget_info(|| {
        egui::WidgetInfo::selected(egui::Role::Button, ui.is_enabled(), selected, label)
    });
    if selected {
        let rect = response.rect;
        ui.painter().rect_filled(
            egui::Rect::from_min_size(
                egui::pos2(rect.left() + 2.0, rect.top() + 7.0),
                egui::vec2(3.0, rect.height() - 14.0),
            ),
            2.0,
            color,
        );
    }
    response
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vector_navigation_exposes_its_name_and_accepts_keyboard_activation() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        install(&ctx);
        let mut clicked = false;
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            ui.set_width(68.0);
            let response = nav_button(ui, "Knowledge", 3, true, true);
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
        assert!(output.shapes.iter().any(|clipped| matches!(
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
                clicked = nav_button(ui, "Knowledge", 3, true, true).clicked();
            },
        );
        assert!(
            clicked,
            "The vector control must remain usable without a pointer"
        );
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
