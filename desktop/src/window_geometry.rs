use eframe::egui::{self, Pos2, Rect, Vec2};

pub(super) const DEFAULT_SIZE: Vec2 = egui::vec2(1200.0, 760.0);
pub(super) const MIN_SIZE: Vec2 = egui::vec2(390.0, 500.0);
const FALLBACK_CHROME: Vec2 = egui::vec2(16.0, 40.0);
const FALLBACK_WORK_MARGIN: Vec2 = egui::vec2(48.0, 64.0);

fn positive(size: Vec2) -> bool {
    size.is_finite() && size.x > 0.0 && size.y > 0.0
}

fn below(size: Vec2, minimum: Vec2) -> bool {
    // Native logical-to-physical rounding can differ by less than one point.
    size.x + 0.5 < minimum.x || size.y + 0.5 < minimum.y
}

fn available_content(work_size: Vec2, chrome: Vec2) -> Vec2 {
    (work_size - chrome).max(egui::vec2(1.0, 1.0))
}

fn corrected_size(size: Vec2, available: Vec2) -> (Vec2, Vec2) {
    let minimum = MIN_SIZE.min(available);
    let resize = if size.x + 0.5 < minimum.x && size.y + 0.5 < minimum.y {
        DEFAULT_SIZE.min(available)
    } else if below(size, minimum) {
        size.max(minimum).min(available)
    } else {
        // Restored windows must also fit a smaller monitor's work area.
        size.min(available)
    };
    (minimum, resize)
}

fn corrected_position(outer: Rect, size: Vec2, chrome: Vec2, work: Rect) -> Option<Pos2> {
    let latest = (work.max - size - chrome).max(work.min);
    let target = outer.min.max(work.min).min(latest);
    (target.distance(outer.min) > 0.5).then_some(target)
}

#[cfg(windows)]
fn work_area(outer: Rect, pixels_per_point: f32) -> Option<Rect> {
    use windows_sys::Win32::{
        Foundation::POINT,
        Graphics::Gdi::{GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTONEAREST},
    };
    if !outer.is_finite() || !pixels_per_point.is_finite() || pixels_per_point <= 0.0 {
        return None;
    }
    // egui-winit reports global native pixels divided by pixels_per_point.
    // Use the nearest screen to the existing window, not the primary screen.
    let center = outer.center() * pixels_per_point;
    let point = POINT {
        x: center.x.round() as i32,
        y: center.y.round() as i32,
    };
    let mut info = MONITORINFO {
        cbSize: std::mem::size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    // SAFETY: POINT is passed by value; the writable structure has the
    // documented size and remains valid for the duration of both native calls.
    let monitor = unsafe { MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST) };
    if monitor.is_null() || unsafe { GetMonitorInfoW(monitor, &mut info) } == 0 {
        return None;
    }
    let work = Rect::from_min_max(
        egui::pos2(info.rcWork.left as f32, info.rcWork.top as f32) / pixels_per_point,
        egui::pos2(info.rcWork.right as f32, info.rcWork.bottom as f32) / pixels_per_point,
    );
    positive(work.size()).then_some(work)
}

#[cfg(not(windows))]
fn work_area(_outer: Rect, _pixels_per_point: f32) -> Option<Rect> {
    None
}

#[derive(Default)]
pub(super) struct Recovery {
    last_checked: Option<(Vec2, Option<Vec2>, Vec2, f32)>,
    reduced_minimum: Option<Vec2>,
}

impl Recovery {
    pub(super) fn repair_if_needed(&mut self, ctx: &egui::Context) {
        let (normal, inner, outer, monitor) = ctx.input(|input| {
            let viewport = input.viewport();
            (
                viewport.minimized != Some(true)
                    && viewport.maximized != Some(true)
                    && viewport.fullscreen != Some(true),
                viewport.inner_rect,
                viewport.outer_rect,
                viewport.monitor_size,
            )
        });
        if !normal {
            self.last_checked = None;
            return;
        }
        let size = inner
            .map(|rect| rect.size())
            .unwrap_or_else(|| ctx.viewport_rect().size());
        if !positive(size) {
            return;
        }
        let monitor = monitor.filter(|size| positive(*size));
        let chrome = outer
            .zip(inner)
            .map(|(outer, inner)| (outer.size() - inner.size()).max(Vec2::ZERO))
            .filter(|size| size.is_finite())
            .unwrap_or(FALLBACK_CHROME);
        let small_monitor = monitor.is_some_and(|size| {
            below(
                available_content(size - FALLBACK_WORK_MARGIN, chrome),
                MIN_SIZE,
            )
        });
        // Even a normally sized restored window can exceed a smaller monitor.
        // Use the full monitor minus measured chrome as the definite overflow
        // threshold; the repair below uses the real work area when available.
        let oversized = monitor.is_some_and(|monitor| {
            below(available_content(monitor, chrome), size)
        });
        if !below(size, MIN_SIZE) && !small_monitor && !oversized {
            self.last_checked = None;
            if self.reduced_minimum.take().is_some() {
                ctx.send_viewport_cmd(egui::ViewportCommand::MinInnerSize(MIN_SIZE));
            }
            return;
        }
        let scale = ctx.pixels_per_point();
        let sample = (size, monitor, chrome, scale);
        if self.last_checked == Some(sample) {
            // Avoid repeatedly asking the window manager to fix the same size.
            return;
        }
        self.last_checked = Some(sample);
        let work = outer.and_then(|outer| work_area(outer, scale));
        let available = if let Some(work) = work {
            available_content(work.size(), chrome)
        } else if let Some(monitor) = monitor {
            available_content(monitor - FALLBACK_WORK_MARGIN, chrome)
        } else {
            // Unknown monitor geometry: request only the ordinary safe minimum.
            size.max(MIN_SIZE)
        };
        let (minimum, corrected) = corrected_size(size, available);
        let reduced = (minimum != MIN_SIZE).then_some(minimum);
        if self.reduced_minimum != reduced {
            self.reduced_minimum = reduced;
            ctx.send_viewport_cmd(egui::ViewportCommand::MinInnerSize(minimum));
        }
        if (corrected - size).length() > 0.5 {
            ctx.send_viewport_cmd(egui::ViewportCommand::InnerSize(corrected));
        }
        if let Some(position) = outer
            .zip(work)
            .and_then(|(outer, work)| corrected_position(outer, corrected, chrome, work))
        {
            ctx.send_viewport_cmd(egui::ViewportCommand::OuterPosition(position));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tiny_restored_window_recovers_without_maximizing() {
        assert_eq!(
            corrected_size(egui::vec2(64.0, 64.0), egui::vec2(1522.0, 778.0)),
            (MIN_SIZE, DEFAULT_SIZE)
        );
    }

    #[test]
    fn retains_valid_user_size_and_valid_axis() {
        let available = egui::vec2(1522.0, 778.0);
        let user = egui::vec2(1240.0, 760.0);
        assert_eq!(corrected_size(user, available), (MIN_SIZE, user));
        assert_eq!(
            corrected_size(egui::vec2(700.0, 64.0), available),
            (MIN_SIZE, egui::vec2(700.0, 500.0))
        );
        assert_eq!(
            corrected_size(egui::vec2(390.0, 499.8), available).1,
            egui::vec2(390.0, 499.8)
        );
    }

    #[test]
    fn restored_window_larger_than_work_area_is_constrained() {
        let available = egui::vec2(900.0, 620.0);
        assert_eq!(
            corrected_size(egui::vec2(1200.0, 760.0), available),
            (MIN_SIZE, available)
        );
    }

    #[test]
    fn dpi_scaled_small_work_area_reduces_minimum_and_stays_inside() {
        // A 450 x 600 physical-pixel work area at 125% DPI.
        let work = egui::vec2(450.0, 600.0) / 1.25;
        let available = available_content(work, egui::vec2(14.0, 38.0));
        assert_eq!(available, egui::vec2(346.0, 442.0));
        assert_eq!(
            corrected_size(egui::vec2(64.0, 64.0), available),
            (available, available)
        );
        assert_eq!(corrected_size(MIN_SIZE, available), (available, available));
    }

    #[test]
    fn position_is_preserved_unless_repaired_window_would_not_fit() {
        let work = Rect::from_min_max(egui::pos2(-1536.0, 0.0), egui::pos2(0.0, 816.0));
        let chrome = egui::vec2(14.0, 38.0);
        let rect = |x, y| Rect::from_min_size(egui::pos2(x, y), egui::vec2(78.0, 102.0));
        assert_eq!(
            corrected_position(rect(-1450.0, 10.0), DEFAULT_SIZE, chrome, work),
            None
        );
        assert_eq!(
            corrected_position(rect(-70.0, 700.0), DEFAULT_SIZE, chrome, work),
            Some(egui::pos2(-1214.0, 18.0))
        );
    }

    #[test]
    fn normal_restore_that_exceeds_smaller_monitor_reaches_size_repair() {
        let ctx = egui::Context::default();
        let mut recovery = Recovery::default();
        let mut frame = |size| {
            let mut input = egui::RawInput::default();
            input.viewports.insert(
                egui::ViewportId::ROOT,
                egui::ViewportInfo {
                    inner_rect: Some(Rect::from_min_size(Pos2::ZERO, size)),
                    monitor_size: Some(egui::vec2(1024.0, 768.0)),
                    minimized: Some(false),
                    maximized: Some(false),
                    fullscreen: Some(false),
                    ..Default::default()
                },
            );
            let output = crate::run_ui_frame(&ctx, input, |ui| recovery.repair_if_needed(ui.ctx()));
            output.viewport_output[&egui::ViewportId::ROOT]
                .commands
                .clone()
        };

        let oversized = egui::vec2(1200.0, 760.0);
        let repair = egui::ViewportCommand::InnerSize(egui::vec2(960.0, 664.0));
        assert!(frame(oversized).contains(&repair));
        assert!(!frame(oversized).contains(&repair));

        // A normal window that fits the full monitor must not be resized merely
        // because the work-area fallback is conservative.
        for size in [egui::vec2(900.0, 640.0), egui::vec2(1000.0, 700.0)] {
            assert!(!frame(size)
                .iter()
                .any(|cmd| matches!(cmd, egui::ViewportCommand::InnerSize(_))));
        }
    }

    #[test]
    fn normal_restore_repairs_once_but_respects_minimized_maximized_and_fullscreen() {
        let ctx = egui::Context::default();
        let mut recovery = Recovery::default();
        let mut frame = |size, minimized, maximized, fullscreen| {
            let mut input = egui::RawInput::default();
            input.viewports.insert(
                egui::ViewportId::ROOT,
                egui::ViewportInfo {
                    // No outer rectangle in this headless fixture: no native monitor call.
                    inner_rect: Some(Rect::from_min_size(Pos2::ZERO, size)),
                    monitor_size: Some(egui::vec2(1536.0, 864.0)),
                    native_pixels_per_point: Some(1.25),
                    minimized: Some(minimized),
                    maximized: Some(maximized),
                    fullscreen: Some(fullscreen),
                    ..Default::default()
                },
            );
            let output = crate::run_ui_frame(&ctx, input, |ui| recovery.repair_if_needed(ui.ctx()));
            output.viewport_output[&egui::ViewportId::ROOT]
                .commands
                .clone()
        };
        let tiny = egui::vec2(64.0, 64.0);
        let repair = egui::ViewportCommand::InnerSize(DEFAULT_SIZE);
        assert!(frame(tiny, false, false, false).contains(&repair));
        assert!(!frame(tiny, false, false, false).contains(&repair));
        for (minimized, maximized, fullscreen) in [
            (true, false, false),
            (false, true, false),
            (false, false, true),
        ] {
            assert!(!frame(tiny, minimized, maximized, fullscreen).contains(&repair));
            assert!(frame(tiny, false, false, false).contains(&repair));
        }
        assert!(!frame(egui::vec2(1240.0, 760.0), false, false, false)
            .iter()
            .any(|cmd| matches!(cmd, egui::ViewportCommand::InnerSize(_))));
    }
}
