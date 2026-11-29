//! Shared native presentation. Both appearances use the same readable geometry.
use eframe::egui::{self, Color32, CornerRadius, FontId, Margin, Stroke, TextStyle};

pub(super) fn install(ctx: &egui::Context) {
    for theme in [egui::Theme::Light, egui::Theme::Dark] {
        ctx.style_mut_of(theme, |style| {
            let dark = theme == egui::Theme::Dark;
            let background = if dark {
                rgb(19, 23, 32)
            } else {
                rgb(246, 248, 252)
            };
            let surface = if dark {
                rgb(27, 32, 43)
            } else {
                Color32::WHITE
            };
            let border = if dark {
                rgb(49, 58, 75)
            } else {
                rgb(222, 228, 237)
            };
            let ink = if dark {
                rgb(227, 233, 244)
            } else {
                rgb(29, 40, 61)
            };
            let secondary = if dark {
                rgb(156, 169, 190)
            } else {
                rgb(91, 106, 127)
            };
            let accent = if dark {
                rgb(144, 178, 255)
            } else {
                rgb(44, 88, 197)
            };
            let selection = if dark {
                rgb(39, 58, 94)
            } else {
                rgb(228, 237, 255)
            };
            style
                .text_styles
                .insert(TextStyle::Heading, FontId::proportional(24.0));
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
            style.spacing.item_spacing = egui::vec2(10.0, 8.0);
            style.spacing.button_padding = egui::vec2(11.0, 7.0);
            style.spacing.interact_size = egui::vec2(40.0, 30.0);
            style.spacing.window_margin = Margin::same(20);
            style.spacing.indent = 16.0;
            style.visuals.panel_fill = background;
            style.visuals.window_fill = surface;
            style.visuals.extreme_bg_color = background;
            style.visuals.text_edit_bg_color = Some(surface);
            style.visuals.faint_bg_color = if dark {
                rgb(31, 37, 49)
            } else {
                rgb(240, 244, 250)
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
                widget.corner_radius = CornerRadius::same(6);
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
            style.visuals.widgets.active.fg_stroke = Stroke::new(1.0, accent);
            style.visuals.widgets.open.weak_bg_fill = selection;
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
        .corner_radius(10)
        .inner_margin(16)
}

pub(super) fn section(ui: &mut egui::Ui, text: &str) {
    ui.label(
        egui::RichText::new(text)
            .size(11.0)
            .strong()
            .color(ui.visuals().weak_text_color()),
    );
}

pub(super) fn status_color(ui: &egui::Ui, state: Option<bool>) -> Color32 {
    match state {
        Some(true) if ui.visuals().dark_mode => rgb(110, 216, 175),
        Some(true) => rgb(30, 120, 87),
        Some(false) => ui.visuals().warn_fg_color,
        None => ui.visuals().weak_text_color(),
    }
}
