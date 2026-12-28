use super::*;
#[path = "ui_conditional_review.rs"]
mod conditional;
use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;

thread_local! {
    static SWEEP_REQUESTS: std::cell::RefCell<Option<Vec<Value>>> = const { std::cell::RefCell::new(None) };
}

pub(super) fn observe_test_request(payload: &Value) {
    SWEEP_REQUESTS.with_borrow_mut(|requests| {
        if let Some(requests) = requests {
            requests.push(payload.clone());
        }
    });
}

fn start_capture() {
    SWEEP_REQUESTS.set(Some(Vec::new()));
}

fn finish_capture(route: &str, label: &str, conditional: bool) -> Vec<Value> {
    let payloads = SWEEP_REQUESTS.take().unwrap_or_default();
    for payload in &payloads {
        eprintln!("BRIDGE\t{}", json!([route, label, conditional, payload]));
    }
    payloads
}

const SECTION_REVIEW_ROUTES: [(&str, &str); 7] = [
    ("home", "Overview"),
    ("projects", "Projects"),
    ("work", "Plan board"),
    ("knowledge", "Knowledge"),
    ("models", "Model inventory"),
    ("diagnostics", "Runtime health"),
    ("settings", "Settings"),
];

fn section_review_desktop(route: &str) -> Desktop {
    let mut desktop = Desktop::new();
    desktop.service = Some(true);
    desktop.auto_probe = false;
    desktop.auto_log = false;
    desktop.auto_live = false;
    desktop.installation_open = false;
    desktop.drafts.allow_close = true;
    desktop.locale = settings::Locale::Czech;
    if route == "Overview" {
        desktop.selected_pricing_profile = "gpt-6".into();
    }
    desktop.repo = if route == "Overview" { "".into() } else { "/projects/atlas".into() };
    (desktop.page, desktop.view) = view_destination(route).expect("review route");
    desktop.snapshot_view = route.into();
    desktop.snapshot = Some(json!({
        "success":true,"hub_online":true,"degraded":false,
        "dependency_status":{"preprocessing.status":{"degraded":false},"telemetry.summary":{"degraded":false},"scheduler":{"degraded":false}},
        "preprocessing":{"success":true,"enabled":true,"paused":false,"projects":[
            {"root":"/projects/atlas","project":"Atlas","status":"running","phase":"code_index","overall_progress_pct":45.0},
            {"root":"/projects/lumen","project":"Lumen","status":"waiting","waiting":true,"waiting_reason":"GPU busy"}
        ]},
        "scheduler":{"inflight":1,"inflight_jobs":[{"job_id":"running-1","state":"running"}],"queued":3,"pending_jobs_total":3,"pending_jobs_truncated":true},
        "observability":{
            "enabled":true,"data_available":true,"scope":"process","active_request_count":1,
            "active_requests":[{"request_id":"request-1","action":"local_ai_repo","agent":"codex","age_ms":3200}],
            "inference_events":4,"generation_cache_hit_rate":0.43,"tool_accounting_events":4,
            "net_cloud_token_delta_est":-120,"active_pricing_profile":"gpt-6",
            "pricing_profiles":{
                "gpt-6":{"name":"GPT-6","input":2.0,"output":8.0,"cache_read":0.8},
                "gpt-6-mini":{"name":"GPT-6 mini","input":0.1,"output":0.4,"cache_read":0.04}
            },
            "cloud_usage_scenario":{
                "kind":"discovery_heuristic_v1","interpretation":"modeled_not_measured","status":"available",
                "recorded_accounting":{"status":"available","estimated_tokens":{"input":-100,"output":-20}},
                "estimated_tokens":{"repository_slice":600,"agent_output":250,"cache_read":120},
                "assumptions":{"repository_slice_tokens_per_event":600,"agent_output_tokens_per_event":250,"cache_read_tokens_per_event":120,"calls_per_session_estimate":4},
                "pricing":{"profile":"GPT-6","input_usd_per_million":2.0,"output_usd_per_million":8.0,"cache_read_usd_per_million":0.8},
                "delta_convention":"positive_is_modeled_savings"
            }
        },
        "enabled":true,
        "projects":[{"project":"Atlas","root":"/projects/atlas","status":"running","phase":"code_index","phase_progress_measured":true,"overall_progress_pct":45.0},
                    {"project":"Lumen","root":"/projects/lumen","status":"waiting","waiting":true,"waiting_reason":"GPU busy"}],
        "columns":{"planned":[{"plan_id":"plan_fixture","task_id":"task_one","title":"Review project workspace","next_action":"Check layout"}],
                   "in_progress":[{"plan_id":"plan_fixture","task_id":"task_two","title":"Polish task editor","next_action":"Review draft workflow"}],
                   "blocked":[{"plan_id":"plan_fixture","task_id":"task_three","title":"Resolve evidence","blocker":"Verification receipt missing"}]},
        "data":[{"id":"local-model","owned_by":"local","size_bytes":8589934592_u64,"context_length":8192,"backend":"Ollama"}],
        "items":[{"name":"local_ai_repo","type":"mcp","calls":42,"success_rate":97.5,"p95_ms":1200}]
    }));
    desktop
}

fn review_route(index: usize) -> Desktop {
    let (page, view, route) = PAGES.iter().enumerate().flat_map(|(page, (_, views))|
        views.iter().enumerate().map(move |(view, &name)| (page, view, name))
    ).nth(index).unwrap();
    let mut desktop = section_review_desktop(route);
    desktop.page = page;
    desktop.view = view;
    desktop.scope_id += index as u64;
    desktop.active_requests_follow = false;
    desktop.activity_follow = false;
    if !SECTION_REVIEW_ROUTES.iter().any(|(_, name)| *name == route) {
        desktop.snapshot = super::ui_layout_audit::populated_snapshot(route);
    }
    if route == "Changes & commits" {
        let inventory = json!({"success":true,"quick_status":true,"total_files":5,
            "clusters":[{"changes":[
                {"path":"desktop/src/main.rs","status":" M"},
                {"path":"desktop/src/views/changes.rs","status":"MM"},
                {"path":"docs/DESKTOP.md","status":"M "},
                {"path":"tests/test_desktop_control.py","status":"??"},
                {"path":"tools/desktop.py","status":" M"}
            ]}]});
        desktop.changes.observe(route, &inventory);
        desktop.snapshot = Some(inventory);
    }
    desktop
}


/// Exercise actual pointer hit testing with a fresh, transport-isolated
/// desktop per control. Never run the workstation's adapter for these clicks.
#[test]
#[ignore = "exhaustive fixture pointer sweep"]
fn route_action_sweep() {
    exercise_route_actions(false);
}

#[test]
#[ignore = "interactive: dismiss each native chooser with Cancel"]
fn native_file_dialogs() {
    exercise_route_actions(true);
}

fn exercise_route_actions(native_only: bool) {
    use egui::accesskit::Role;
    let size = egui::vec2(1440.0, 1000.0);
    let mut routes = 0;
    let mut dialogs = 0;
    let mut failures = Vec::new();
    for (index, route) in PAGES.iter().flat_map(|(_, views)| views.iter()).enumerate() {
        let fresh = || {
            let mut app = review_route(index);
            app.test_transport = Some(Default::default());
            app.auto_live = false;
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            // Opening animations otherwise leave transient clipped bounds.
            for theme in [egui::Theme::Light, egui::Theme::Dark] {
                ctx.style_mut_of(theme, |style| style.animation_time = 0.0);
            }
            (app, ctx)
        };
        let frame = |app: &mut Desktop, ctx: &egui::Context, events| {
            crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
            .platform_output
        };
        let (mut app, ctx) = fresh();
        for _ in 0..3 {
            frame(&mut app, &ctx, vec![]);
        }
        let tree = frame(&mut app, &ctx, vec![]).accesskit_update.unwrap();
        let mut clicked = 0;
        let mut unconfirmed = Vec::new();
        let mut seen: std::collections::BTreeSet<_> = tree
            .nodes
            .iter()
            .map(|(_, n)| {
                (
                    format!("{:?}", n.role()),
                    n.label()
                        .or_else(|| n.value())
                        .unwrap_or_default()
                        .to_owned(),
                    n.is_disabled(),
                )
            })
            .collect();
        let mut pending: std::collections::VecDeque<(
            Option<(egui::accesskit::NodeId, String, egui::Pos2)>, bool, _
        )> = std::collections::VecDeque::from([(None, false, tree)]);
        while let Some((parent, dropdown, tree)) = pending.pop_front() {
            for (id, node) in tree.nodes {
                if !matches!(
                    node.role(),
                    Role::Button
                        | Role::CheckBox
                        | Role::RadioButton
                        | Role::Tab
                        | Role::ComboBox
                        | Role::TextInput
                        | Role::DisclosureTriangle
                ) {
                    continue;
                }
                let Some(b) = node.bounds() else { continue };
                let label = node.label().or_else(|| node.value()).unwrap_or_default();
                let pos = egui::pos2((b.x0 + b.x1) as f32 * 0.5, (b.y0 + b.y1) as f32 * 0.5);
                let log = |result: &str| {
                    eprintln!(
                        "ACTION\t{index}\t{route}\t{result}\t{:?}\t{:?}\t{label:?}\t{parent:?}",
                        node.role(),
                        pos
                    )
                };
                if pos.x < 0. || pos.x >= size.x {
                    log("outside");
                    continue;
                }
                if index != 0 && (b.x1 <= 210. || b.y1 < 52.) && !label.starts_with("Související")
                {
                    log("shared");
                    continue;
                }
                if parent.is_some()
                    && !seen.insert((
                        format!("{:?}", node.role()),
                        label.to_owned(),
                        node.is_disabled(),
                    ))
                {
                    continue;
                }
                if node.is_disabled() {
                    log("disabled");
                    continue;
                }
                let chooser = matches!(
                    label,
                    "Vybrat místo pro export…"
                        | "Vybrat ZIP k importu…"
                        | "Vybrat jinou složku…"
                        | "Procházet…"
                        | "Vybrat soubor…"
                        | "Vybrat složku…"
                        | "Vybrat připravený manifest…"
                );
                if chooser && !native_only {
                    log("native");
                    continue;
                }
                if native_only && !chooser && !(parent.is_none() && matches!(
                    (*route, label),
                    ("Projects", "Otevřít složku…")
                    | ("Vision review", "Místní obrázek")
                    | ("Project and diagnostics archives", "Obnova" | "Změnit projekt…")
                    | ("Instruction compression", "Pokročilé volby")
                )) { continue; }
                let (mut app, ctx) = fresh();
                for _ in 0..4 {
                    frame(&mut app, &ctx, vec![]);
                }
                start_capture();
                let click = |app: &mut Desktop, pos| {
                    frame(app, &ctx, vec![egui::Event::PointerMoved(pos)]);
                    let mut hit = false;
                    for pressed in [true, false] {
                        let out = frame(
                            app,
                            &ctx,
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
                        hit |= !out.events.is_empty();
                    }
                    for _ in 0..2 {
                        frame(app, &ctx, vec![]);
                    }
                    (hit, frame(app, &ctx, vec![]).accesskit_update.unwrap())
                };
                let mut origin = None;
                let mut target_pos = pos;
                if let Some((parent_id, parent_label, initial)) = parent.as_ref() {
                    // Recreate the parent at its current bounds. Its original
                    // coordinates may precede the scroll that exposed it.
                    let mut point = *initial;
                    for _ in 0..25 {
                        let current = frame(&mut app, &ctx, vec![]).accesskit_update.unwrap();
                        let Some(bounds) = current.nodes.iter().find(|(key, n)|
                            key == parent_id && n.label().or_else(|| n.value()) == Some(parent_label.as_str())
                        ).and_then(|(_, n)| n.bounds()) else { break };
                        point = egui::pos2(((bounds.x0 + bounds.x1) * 0.5) as f32,
                                           ((bounds.y0 + bounds.y1) * 0.5) as f32);
                        if (65.0..size.y - 80.0).contains(&point.y) {
                            click(&mut app, point);
                            origin = Some(point);
                            break;
                        }
                        let anchor = egui::pos2(point.x.clamp(10.0, size.x - 24.0), size.y * 0.5);
                        let direction = if point.y < size.y * 0.5 { 220.0 } else { -220.0 };
                        frame(&mut app, &ctx, vec![
                            egui::Event::PointerMoved(anchor),
                            egui::Event::MouseWheel {
                                unit: egui::MouseWheelUnit::Point,
                                delta: egui::vec2(0.0, direction),
                                phase: egui::TouchPhase::Move,
                                modifiers: egui::Modifiers::NONE,
                                source: egui::MouseWheelSource::Wheel,
                            },
                        ]);
                        for _ in 0..5 { frame(&mut app, &ctx, vec![]); }
                    }
                    let current = frame(&mut app, &ctx, vec![]).accesskit_update.unwrap();
                    if let Some(bounds) = current.nodes.iter().find(|(key, n)|
                        *key == id && n.label().or_else(|| n.value()).unwrap_or_default() == label
                    ).and_then(|(_, n)| n.bounds()) {
                        target_pos = egui::pos2(((bounds.x0 + bounds.x1) * 0.5) as f32,
                                               ((bounds.y0 + bounds.y1) * 0.5) as f32);
                    }
                }
                if chooser {
                    eprintln!("DIALOG {route} {label}");
                    let (hit, _) = click(&mut app, pos);
                    assert!(hit && app.operations.is_empty(), "Expected cancellation of {label}");
                    dialogs += 1;
                    continue;
                }
                // A pointer press below a clipped popup closes it. Scroll
                // before trying to select the entries beyond the visible end.
                let below_menu = dropdown && origin.is_some_and(|origin| target_pos.y - origin.y > 410.);
                let (mut hit, mut after) = if below_menu || target_pos.y >= size.y || target_pos.y < 0. {
                    (
                        false,
                        frame(&mut app, &ctx, vec![]).accesskit_update.unwrap(),
                    )
                } else {
                    click(&mut app, target_pos)
                };
                // AccessKit includes clipped children in scrolling panels.
                // Track the original node through scrolling, never click a
                // different row just because it moved into the same position.
                if let Some(origin) = origin.filter(|_| !hit && app.operations.is_empty()) {
                    // The last entry may be only partly visible at the popup edge.
                    let top = egui::pos2(pos.x, b.y0 as f32 + 3.);
                    if !below_menu && top.y > 0. && top.y < size.y {
                        (hit, after) = click(&mut app, top);
                    }
                    let anchor = egui::pos2(target_pos.x.clamp(220.0, size.x - 24.0), size.y * 0.5);
                    let direction = if target_pos.y < 65.0 { 220.0 } else { -220.0 };
                    // Long dashboard panels can place nested controls well
                    // beyond one viewport; allow enough bounded wheel steps
                    // to bring the original control into view.
                    for _ in 0..24 {
                        if hit || !app.operations.is_empty() {
                            break;
                        }
                        frame(
                            &mut app,
                            &ctx,
                            vec![
                                egui::Event::PointerMoved(anchor),
                                egui::Event::MouseWheel {
                                    unit: egui::MouseWheelUnit::Point,
                                    delta: egui::vec2(0., direction),
                                    phase: egui::TouchPhase::Move,
                                    modifiers: egui::Modifiers::NONE,
                                    source: egui::MouseWheelSource::Wheel,
                                },
                            ],
                        );
                        for _ in 0..5 {
                            frame(&mut app, &ctx, vec![]);
                        }
                        let updated = frame(&mut app, &ctx, vec![]).accesskit_update.unwrap();
                        let Some(bounds) = updated
                            .nodes
                            .iter()
                            .find(|(key, n)| {
                                *key == id
                                    && n.label().or_else(|| n.value()).unwrap_or_default() == label
                            })
                            .and_then(|(_, n)| n.bounds())
                        else {
                            break;
                        };
                        let y = ((bounds.y0 + bounds.y1) * 0.5) as f32;
                        if !(65.0..size.y - 80.0).contains(&y) {
                            continue;
                        }
                        (hit, after) = click(
                            &mut app,
                            egui::pos2(((bounds.x0 + bounds.x1) * 0.5) as f32, y),
                        );
                        if hit || !app.operations.is_empty() {
                            break;
                        }
                    }
                }
                // AccessKit reports top-level controls in the full scroll
                // content, even when their bounds sit below the viewport.
                // Scroll the current view until this same node is visible,
                // then hit-test its refreshed bounds instead of reporting it
                // as an unconfirmed control.
                if parent.is_none() && !hit && app.operations.is_empty() {
                    let anchor = egui::pos2(pos.x.clamp(10.0, size.x - 24.0), size.y * 0.5);
                    let direction = if pos.y < size.y * 0.5 { 220.0 } else { -220.0 };
                    for _ in 0..24 {
                        frame(
                            &mut app,
                            &ctx,
                            vec![
                                egui::Event::PointerMoved(anchor),
                                egui::Event::MouseWheel {
                                    unit: egui::MouseWheelUnit::Point,
                                    delta: egui::vec2(0.0, direction),
                                    phase: egui::TouchPhase::Move,
                                    modifiers: egui::Modifiers::NONE,
                                    source: egui::MouseWheelSource::Wheel,
                                },
                            ],
                        );
                        let updated = frame(&mut app, &ctx, vec![]).accesskit_update.unwrap();
                        let Some(bounds) = updated
                            .nodes
                            .iter()
                            .find(|(key, n)| {
                                *key == id
                                    && n.label().or_else(|| n.value()).unwrap_or_default() == label
                            })
                            .and_then(|(_, n)| n.bounds())
                        else {
                            break;
                        };
                        let y = ((bounds.y0 + bounds.y1) * 0.5) as f32;
                        if (65.0..size.y - 80.0).contains(&y) {
                            (hit, after) = click(
                                &mut app,
                                egui::pos2(((bounds.x0 + bounds.x1) * 0.5) as f32, y),
                            );
                            if hit || !app.operations.is_empty() {
                                break;
                            }
                        }
                    }
                }
                if parent.is_none()
                    && app.current() == *route
                    && app.operations.is_empty()
                    && pos.x > 210.
                    && pos.y > 52.
                {
                    pending.push_back((Some((id, label.to_owned(), pos)), node.role() == Role::ComboBox, after));
                }
                assert!(app.test_transport.is_some());
                if !app.operations.is_empty() {
                    finish_capture(route, label, false);
                    log("request");
                    clicked += 1;
                } else if hit {
                    log("event");
                    clicked += 1;
                } else {
                    log("unconfirmed");
                    unconfirmed.push(format!("{label} at {pos:?}"));
                }
            }
        }
        if !native_only && (!unconfirmed.is_empty() || clicked == 0) {
            failures.push(format!("{route}: {clicked} responses, unconfirmed {unconfirmed:?}"));
        }
        routes += 1;
    }
    assert_eq!(routes, PAGES.iter().map(|(_, views)| views.len()).sum::<usize>());
    assert!(failures.is_empty(), "Unconfirmed route controls: {failures:#?}");
    if native_only { assert_eq!(dialogs, 7); }
}

struct SectionReviewWindow {
    all_routes: bool,
    live: bool,
    desktop: Desktop,
    stage: usize,
    frame: usize,
    requested: bool,
    started: std::time::Instant,
    completed: Arc<AtomicBool>,
    sender: mpsc::Sender<Arc<egui::ColorImage>>,
    receiver: mpsc::Receiver<Arc<egui::ColorImage>>,
}

impl eframe::App for SectionReviewWindow {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        if !self.all_routes && !self.live && self.stage < 2 {
            crate::views::select_usage_panel_for_visual_review(
                ui.ctx(),
                self.desktop.scope_id,
            );
        }
        self.desktop.render_ui(ui);
        let inventory_pending = self.desktop.current() == "Architecture connections"
            && self.desktop.architecture.loading_for_review();
        if self.live && (!self.desktop.operations.is_empty() || self.desktop.busy.is_some() || inventory_pending) {
            self.frame = 0;
            if self.started.elapsed() > Duration::from_secs(60) {
                ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
            }
            ui.ctx().request_repaint_after(Duration::from_millis(100));
            return;
        }
        self.frame += 1;
        let compact = !self.all_routes && self.stage % 2 == 1;
        if !self.all_routes && !self.live && self.stage < 2 && self.frame == 4 {
            let rect = ui.ctx().input(|input| input.content_rect());
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::InnerSize(rect.size()));
            ui.ctx().input(|_| {});
        }
        let width = ui.ctx().input(|input| input.content_rect().width());
        if self.frame >= 5 && !self.requested && if compact { width < 960.0 } else { width >= 1000.0 } {
            self.requested = true;
            let sender = self.sender.clone();
            ui.ctx().request_screenshot(move |image| { let _ = sender.send(image); });
        }
        if let Ok(image) = self.receiver.try_recv() {
            let directory = review_directory();
            std::fs::create_dir_all(&directory).unwrap();
            let filename = if self.live {
                eprintln!("CAPTURE {} {} {:?}", self.stage, self.desktop.current(),
                    self.desktop.response_error.as_ref().map(|error| error.status()));
                assert!(self.desktop.response_error.is_none(),
                    "Live capture failed on {}", self.desktop.current());
                format!("live-{:02}.ppm", self.stage)
            } else if self.all_routes {
                format!("route-{:02}.ppm", self.stage)
            } else {
                let name = SECTION_REVIEW_ROUTES[self.stage / 2].0;
                let size = if compact { "compact" } else { "wide" };
                format!("section-{name}-{size}.ppm")
            };
            let mut file = std::io::BufWriter::new(std::fs::File::create(directory.join(filename)).unwrap());
            write!(file, "P6\n{} {}\n255\n", image.size[0], image.size[1]).unwrap();
            for pixel in &image.pixels {
                file.write_all(&pixel.to_array()[..3]).unwrap();
            }
            file.flush().unwrap();
            self.stage += 1;
            let total = if self.all_routes { PAGES.iter().map(|(_, views)| views.len()).sum() }
                else { SECTION_REVIEW_ROUTES.len() * 2 };
            if self.stage == total {
                self.completed.store(true, Ordering::SeqCst);
                ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
                return;
            }
            if self.live {
                let route = PAGES.iter().flat_map(|(_, views)| views.iter()).nth(self.stage).unwrap();
                let (page, view) = view_destination(route).unwrap();
                assert!(self.desktop.navigate(page, view));
                self.desktop.read_after_navigation(ui.ctx());
            } else {
                self.desktop = if self.all_routes { review_route(self.stage) }
                    else { section_review_desktop(SECTION_REVIEW_ROUTES[self.stage / 2].1) };
            }
            self.frame = 0;
            self.requested = false;
            self.started = std::time::Instant::now();
            if !self.all_routes {
            let size = if self.stage % 2 == 1 { egui::vec2(837.0, 1200.0) } else { egui::vec2(1200.0, 1300.0) };
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::InnerSize(size));
            }
        }
        ui.ctx().request_repaint();
        if self.started.elapsed() > Duration::from_secs(if self.live { 60 } else { 20 }) {
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
        }
    }
}

#[test]
#[ignore = "opens a native window for section visual review"]
fn native_section_visual_review() {
    capture_routes(false, false);
}

#[test]
#[ignore = "opens a native window and captures every registered view"]
fn native_all_routes_visual_review() {
    capture_routes(true, false);
}

#[test]
#[ignore = "opens a native window and saves private live Hub screenshots locally"]
fn native_live_visual_review() {
    capture_routes(true, true);
}

fn review_directory() -> PathBuf {
    std::env::var_os("LOCAL_AI_UI_REVIEW_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/ui-review"))
}

fn capture_routes(all_routes: bool, live: bool) {
    let (sender, receiver) = mpsc::channel();
    let completed = Arc::new(AtomicBool::new(false));
    let review_completed = completed.clone();
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1200.0, 1300.0]),
        renderer: eframe::Renderer::Glow,
        persist_window: false,
        #[cfg(windows)]
        event_loop_builder: Some(Box::new(|builder| {
            use winit::platform::windows::EventLoopBuilderExtWindows;
            builder.with_any_thread(true);
        })),
        ..Default::default()
    };
    eframe::run_native("Local AI Hub section review", options, Box::new(move |cc| {
        theme::install(&cc.egui_ctx);
        Ok(Box::new(SectionReviewWindow {
            all_routes, live,
            desktop: if live {
                let mut desktop = live_desktop();
                desktop.read_after_navigation(&cc.egui_ctx);
                desktop
            } else { review_route(0) },
            stage: 0, frame: 0, requested: false,
            started: std::time::Instant::now(), completed: review_completed, sender, receiver,
        }))
    })).expect("native section review");
    assert!(completed.load(Ordering::SeqCst), "all section screenshots captured");
}

struct ReviewWindow {
    desktop: Desktop,
    frame: usize,
    stage: usize,
    requested: bool,
    completed: Arc<AtomicBool>,
    started: std::time::Instant,
    receiver: mpsc::Receiver<Arc<egui::ColorImage>>,
    sender: mpsc::Sender<Arc<egui::ColorImage>>,
}

impl eframe::App for ReviewWindow {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        self.desktop.render_ui(ui);
        self.frame += 1;
        if self.frame == 1 && self.stage == 0 {
            ui.ctx()
                .send_viewport_cmd(egui::ViewportCommand::InnerSize(egui::vec2(1200.0, 760.0)));
        }
        let width = ui.ctx().input(|input| input.content_rect().width());
        let size_ready = if self.stage != 1 {
            width >= 1000.0
        } else {
            width < 960.0
        };
        if self.frame >= 8 && size_ready && !self.requested {
            self.requested = true;
            let sender = self.sender.clone();
            ui.ctx().request_screenshot(move |image| {
                let _ = sender.send(image);
            });
        }
        if let Ok(image) = self.receiver.try_recv() {
            let directory = review_directory();
            std::fs::create_dir_all(&directory).unwrap();
            let name = match self.stage {
                0 => "overview-wide.ppm",
                1 => "projects-compact.ppm",
                2 => "incident-detail-wide.ppm",
                3 => "work-board-wide.ppm",
                4 => "chat-wide.ppm",
                _ => "recent-views-wide.ppm",
            };
            let mut file = std::fs::File::create(directory.join(name)).unwrap();
            write!(file, "P6\n{} {}\n255\n", image.size[0], image.size[1]).unwrap();
            for pixel in &image.pixels {
                file.write_all(&pixel.to_array()[..3]).unwrap();
            }
            if self.stage == 0 {
                self.stage = 1;
                self.frame = 0;
                self.started = std::time::Instant::now();
                self.requested = false;
                (self.desktop.page, self.desktop.view) = view_destination("Projects").unwrap();
                self.desktop.snapshot_view = "Projects".into();
                self.desktop.snapshot = Some(json!({
                    "success":true,"enabled":true,"projects":[
                        {"project":"Atlas","root":"/projects/atlas","status":"running","phase":"code_index","overall_progress_pct":45.0},
                        {"project":"Lumen","root":"/projects/lumen","status":"waiting","waiting":true,"waiting_reason":"GPU busy"},
                        {"project":"Orion","root":"/projects/orion","status":"complete","overall_progress_pct":100.0}
                    ]
                }));
                ui.ctx()
                    .send_viewport_cmd(egui::ViewportCommand::InnerSize(egui::vec2(837.0, 660.0)));
            } else if self.stage == 1 {
                self.stage = 2;
                self.frame = 0;
                self.started = std::time::Instant::now();
                self.requested = false;
                (self.desktop.page, self.desktop.view) = view_destination("Incidents").unwrap();
                self.desktop.snapshot_view = "Incidents".into();
                let incident = json!({
                    "incident_id":"incident-42", "error_class":"Indexing timeout",
                    "resolved":false, "source":"preprocessing",
                    "description":"The project index exceeded its time limit.",
                    "root":"/projects/atlas"
                });
                self.desktop.snapshot = Some(json!({"success":true,"incidents":[incident.clone()]}));
                self.desktop.record_detail = Some(incident);
                ui.ctx()
                    .send_viewport_cmd(egui::ViewportCommand::InnerSize(egui::vec2(1200.0, 760.0)));
            } else if self.stage == 2 {
                self.stage = 3;
                self.frame = 0;
                self.started = std::time::Instant::now();
                self.requested = false;
                self.desktop.record_detail = None;
                self.desktop.repo = "/projects/atlas".into();
                (self.desktop.page, self.desktop.view) = view_destination("Plan board").unwrap();
                self.desktop.snapshot_view = "Plan board".into();
                self.desktop.snapshot = Some(json!({
                    "success":true,"columns":{
                        "planned":[{"title":"Review project workspace","plan_title":"Desktop release","next_action":"Check layout"}],
                        "in_progress":[{"title":"Polish task editor","next_action":"Review draft workflow"}],
                        "blocked":[{"title":"Resolve evidence","blocker":"Verification receipt missing"}]
                    }
                }));
            } else if self.stage == 3 {
                self.stage = 4;
                self.frame = 0;
                self.started = Instant::now();
                self.requested = false;
                let app = &mut self.desktop;
                let (page, view) = view_destination("Knowledge").unwrap();
                assert!(app.navigate(page, view));
                app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
                app.knowledge_workflow.section = knowledge_workflow::Section::Chat;
                app.operator_catalog = ["Private chat list", "Private chat get", "Private chat ask"]
                    .into_iter().map(|name| json!({"name":name})).collect();
                app.knowledge_workflow.chat_list = Some(json!([
                    {"id":"a","title":"Pravidla pro načítání projektů","revision":2},
                    {"id":"b","title":"Kontrola změn před vydáním","revision":1}
                ]));
                app.knowledge_workflow.chat_draft = "Kde se nastavuje velikost stránky?".into();
            } else if self.stage == 4 {
                self.stage = 5;
                self.frame = 0;
                self.started = Instant::now();
                self.requested = false;
                self.desktop.shell.command_open = true;
            } else {
                self.completed.store(true, Ordering::SeqCst);
                ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
            }
        }
        ui.ctx().request_repaint();
        if self.started.elapsed() > std::time::Duration::from_secs(15) {
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
        }
    }
}

/// Run explicitly with --ignored to inspect native renderer output using local fixtures.
#[test]
#[ignore = "opens a native window for visual review"]
fn native_visual_review() {
    let mut desktop = Desktop::new();
    desktop.service = Some(true);
    desktop.auto_probe = false;
    desktop.auto_log = false;
    desktop.auto_live = false;
    desktop.installation_open = false;
    desktop.drafts.allow_close = true;
    desktop.locale = settings::Locale::Czech;
    desktop.snapshot_view = "Overview".into();
    desktop.snapshot = Some(json!({
        "success":true,"hub_online":true,"degraded":false,
        "dependency_status":{"preprocessing.status":{"degraded":false},"telemetry.summary":{"degraded":false},"scheduler":{"degraded":false}},
        "preprocessing":{"success":true,"enabled":true,"paused":false,"projects":[
            {"root":"/projects/atlas","project":"Atlas","status":"running","phase":"code_index","overall_progress_pct":45.0},
            {"root":"/projects/lumen","project":"Lumen","status":"waiting","waiting":true,"waiting_reason":"GPU busy"}
        ]},
        "scheduler":{"inflight":1,"inflight_jobs":[{"job_id":"running-1","state":"running"}],"queued":3,"pending_jobs_total":3,"pending_jobs_truncated":true,"pending_jobs":[]},
        "observability":{"enabled":true,"scope":"process","active_request_count":1,"active_requests":[
            {"request_id":"request-1","action":"local_ai_repo","agent":"codex","age_ms":3200}
        ]}
    }));
    let (sender, receiver) = mpsc::channel();
    let completed = Arc::new(AtomicBool::new(false));
    let review_completed = completed.clone();
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1200.0, 760.0]),
        renderer: eframe::Renderer::Glow,
        persist_window: false,
        #[cfg(windows)]
        event_loop_builder: Some(Box::new(|builder| {
            use winit::platform::windows::EventLoopBuilderExtWindows;
            builder.with_any_thread(true);
        })),
        ..Default::default()
    };
    eframe::run_native(
        "Local AI Hub UI review",
        options,
        Box::new(move |cc| {
            theme::install(&cc.egui_ctx);
            Ok(Box::new(ReviewWindow {
                desktop,
                frame: 0,
                stage: 0,
                requested: false,
                completed: review_completed,
                started: std::time::Instant::now(),
                receiver,
                sender,
            }))
        }),
    )
    .expect("Native visual review window");
    assert!(
        completed.load(Ordering::SeqCst),
        "All native screenshots must be captured at their requested sizes"
    );
}

#[test]
fn technical_data_is_scoped_to_the_original_view() {
    let mut app = Desktop::ready_for_test();
    app.repo = "/repo".into();
    let (page, view) = view_destination("Trace index").unwrap();
    assert!(app.navigate(page, view));
    app.raw_view = true;
    let (tasks, list) = view_destination("Tasks").unwrap();
    assert!(app.navigate(tasks, list));
    assert!(!app.raw_view);
    assert!(app.navigate(page, view));
    assert!(app.raw_view);
    app.reset_scope();
    assert!(!app.raw_view);
}

fn live_desktop() -> Desktop {
    let root = std::env::var("LOCAL_AI_HUB_ROOT").expect("explicit live project");
    let mut app = Desktop::new();
    assert!(!app.installation_open);
    app.repo = root;
    app.locale = settings::Locale::Czech;
    app.auto_probe = false;
    app.auto_log = false;
    app.auto_live = false;
    app.drafts.allow_close = true;
    app
}

/// Opt-in only. Uses the real adapter and never clicks operation buttons.
#[test]
#[ignore = "requires running Hub and LOCAL_AI_HUB_ROOT"]
fn live_route_clicks() {
    exercise_live_views(LiveReview::RouteActions);
}

#[test]
#[ignore = "requires running Hub and LOCAL_AI_HUB_ROOT"]
fn live_route_locale_width_matrix() {
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        for width in [1280.0, 860.0] {
            eprintln!("LIVE locale={locale:?} width={width}");
            exercise_live_views_at(LiveReview::Routes, locale, width);
        }
    }
}

#[test]
#[ignore = "requires running Hub and LOCAL_AI_HUB_ROOT"]
fn live_route_czech_compact() {
    exercise_live_views_at(LiveReview::Routes, settings::Locale::Czech, 860.0);
}

#[test]
#[ignore = "reads the running Hub and exercises local filters, history and tabs"]
fn live_workspace_controls() {
    exercise_live_views(LiveReview::Controls);
}

#[test]
#[ignore = "opens project filters and task/plan choosers on the running Hub"]
fn live_selection_workflows() {
    exercise_live_views(LiveReview::Selection);
}

#[derive(PartialEq)]
enum LiveReview { Routes, RouteActions, Controls, Selection }

fn exercise_live_views(review: LiveReview) {
    exercise_live_views_at(review, settings::Locale::Czech, 1280.0);
}

fn exercise_live_views_at(review: LiveReview, locale: settings::Locale, standard_width: f32) {
    let controls = review == LiveReview::Controls;
    let route_actions = review == LiveReview::RouteActions;
    let standard_layout = standard_width >= 1000.0;
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    theme::install(&ctx);
    let mut app = live_desktop();
    app.locale = locale;
    app.filter.clear();
    let frame = |app: &mut Desktop, events| {
        // Exercise the project menu below its breakpoint. The route pass
        // and the wide project header test cover inline controls.
        let width = if review == LiveReview::Selection && app.current() == "Projects"
            && !app.shell.command_open { 860.0 } else { standard_width };
        crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO, egui::vec2(width, 850.0))),
            events,
            ..Default::default()
        }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
    };
    let mut count = 0;
    let mut details = 0;
    let mut searches = 0;
    let mut responses = 0;
    let mut panel_failures = Vec::new();
    let mut read_failures = Vec::new();
    for &(section, views) in PAGES {
        for &route in views {
            if review == LiveReview::Selection && !matches!(route, "Agent event stream" | "Projects"
                | "Tasks" | "Work Center" | "Plan execution" | "Task blackboard"
                | "Managed processes" | "Instruction compression") {
                continue;
            }
            if controls && !matches!(route, "Overview" | "Requests" | "Changes & commits" | "Settings"
                | "Commands" | "Vision review" | "Knowledge" | "Memory" | "Model configuration"
                | "Search runtimes" | "Optimization" | "Project and diagnostics archives") {
                continue;
            }
            let label = localized_view_label(app.locale, route);
            let group = localized_page_label(app.locale, section);
            let expected = if label == group { label.to_owned() } else { format!("{group}  /  {label}") };
            frame(&mut app, vec![]);
            frame(&mut app, vec![egui::Event::Key {
                key: egui::Key::K, physical_key: None, pressed: true,
                repeat: false, modifiers: egui::Modifiers::COMMAND,
            }]);
            frame(&mut app, vec![egui::Event::Key {
                key: egui::Key::K, physical_key: None, pressed: false,
                repeat: false, modifiers: egui::Modifiers::COMMAND,
            }]);
            frame(&mut app, vec![egui::Event::Text(label.to_owned())]);
            let click_button = |app: &mut Desktop, name: &str, palette: bool, tab: bool| {
                frame(app, vec![]);
                let tree = frame(app, vec![]);
                let disclosure = review == LiveReview::Selection && matches!(name,
                    "Zadat ID úlohy ručně" | "Zadat ID plánu ručně" | "Pokročilé možnosti toku" | "Pokročilé volby");
                let Some(b) = tree.nodes.iter().filter(|(_, n)| (disclosure || n.role() == egui::accesskit::Role::Button)
                    && (!tab || n.toggled().is_some())
                    && (n.label() == Some(name) || (disclosure && n.value() == Some(name)))).filter_map(|(_,n)| n.bounds())
                    // Same-named section buttons remain underneath the centered palette.
                    .find(|b| if palette { b.x0 < 640.0 && b.x1 > 640.0 }
                        else if tab { b.x0 >= 220.0 && b.y0 >= 150.0 && b.y1 < 785.0 }
                        else if matches!(name, "Podrobnosti" | "Details") { b.y0 < 150.0 }
                        else { true })
                    else {
                        eprintln!("Missing {name} on {route}, raw={}", app.raw_view);
                        return false;
                    };
                let pos = egui::pos2((b.x0+b.x1) as f32 * 0.5, (b.y0+b.y1) as f32 * 0.5);
                frame(app, vec![egui::Event::PointerMoved(pos)]);
                for pressed in [true, false] {
                    frame(app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                        pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                    }]);
                }
                true
            };
            let click = |app: &mut Desktop, name: &str, palette: bool| click_button(app, name, palette, false);
            assert!(click(&mut app, &expected, true));
            assert_eq!(app.current(), route);
            assert!(!app.shell.command_open);
            if count == 0 { app.read_after_navigation(&ctx); }
            let start = Instant::now();
            loop {
                frame(&mut app, vec![]);
                if app.busy.is_none() && app.operations.is_empty() { break; }
                assert!(start.elapsed() < Duration::from_secs(45), "Timeout {route}");
                thread::sleep(Duration::from_millis(80));
            }
            let tree = frame(&mut app, vec![]);
            if let Some(error) = &app.response_error {
                eprintln!("READ FAILURE {route}: {}", error.status());
                read_failures.push(route);
            }
            let buttons = tree.nodes.iter().filter(|(_,n)| n.role()==egui::accesskit::Role::Button).count();
            if app.snapshot.is_some() { responses += 1; }
            let key = |app: &mut Desktop, key, modifiers| {
                    for pressed in [true, false] {
                        frame(app, vec![egui::Event::Key {
                            key, physical_key: None, pressed, repeat: false, modifiers,
                        }]);
                    }
            };
            if review == LiveReview::Selection {
                let (header, destination) = match route {
                    "Projects" => ("Filtry a řazení", None),
                    "Tasks" => ("Další filtry", None),
                    "Instruction compression" => ("Pokročilé volby", None),
                    "Agent event stream" => ("Pokročilé možnosti toku", Some(("Vybrat úlohu", "Tasks"))),
                    "Work Center" => ("Zadat ID úlohy ručně", Some(("Vybrat úlohu", "Tasks"))),
                    "Plan execution" => ("Zadat ID plánu ručně", Some(("Vybrat plán", "Plans"))),
                    "Task blackboard" | "Managed processes" => ("Zadat ID úlohy ručně", Some(("Vybrat z úloh", "Tasks"))),
                    _ => unreachable!(),
                };
                let field = match route {
                    "Projects" => "Seřadit projekty",
                    "Tasks" => "Načtené výsledky",
                    "Instruction compression" => "Přepsání modelu (volitelné)",
                    "Agent event stream" => "ID toku",
                    "Work Center" => "ID úkolu Agent OS",
                    "Plan execution" => "ID plánu repozitáře",
                    "Task blackboard" | "Managed processes" => "Načíst data úlohy",
                    _ => unreachable!(),
                };
                let clicked = click(&mut app, header, false);
                frame(&mut app, vec![]);
                let opened = frame(&mut app, vec![]);
                if !clicked || !opened.nodes.iter().any(|(_, n)| n.label() == Some(field) || n.value() == Some(field)) {
                    eprintln!("Missing field {field} on {route}");
                    panel_failures.push(route);
                } else {
                    details += 1;
                    if matches!(route, "Projects" | "Tasks") {
                        key(&mut app, egui::Key::Escape, egui::Modifiers::NONE);
                    } else {
                        assert!(click(&mut app, header, false));
                    }
                }
                if let Some((button, target)) = destination {
                    assert!(click(&mut app, button, false));
                    assert_eq!(app.current(), target, "Chooser on {route}, navigable={}, busy={}, operations={}, pending={}, draft_pending={}",
                        app.can_navigate(), app.busy.is_some(), app.operations.len(),
                        app.pending.is_some(), app.drafts.pending.is_some());
                    let entered = Instant::now();
                    loop {
                        frame(&mut app, vec![]);
                        if app.busy.is_none() && app.operations.is_empty() { break; }
                        assert!(entered.elapsed() < Duration::from_secs(45), "Timeout {target}");
                        thread::sleep(Duration::from_millis(80));
                    }
                    assert!(app.snapshot.is_some() && app.snapshot_view == target && app.response_error.is_none(),
                        "List from {route} to {target}, snapshot={}, error={:?}",
                        app.snapshot_view, app.response_error.as_ref().map(|error| error.status()));
                }
                eprintln!("SELECTION {route} -> {}", app.current());
                count += 1;
                continue;
            }
            if controls {
                let sections: &[&str] = match route {
                    "Commands" => &["Probíhá", "Nedávná spuštění", "Blokováno", "Všechny běhy"],
                    "Vision review" => &["Místní obrázek", "Snímky z prohlížeče"],
                    "Knowledge" => &["Chat", "Editor", "Předání úloh", "Pokročilé", "Hledat"],
                    "Memory" => &["Přidat", "Spravovat", "Hledat"],
                    "Search runtimes" => &["Paměť GPU", "Spravované profily", "Přeřazovač výsledků", "Vektorové reprezentace"],
                    "Optimization" => &["Pozorování modelů", "Ladění běhového prostředí"],
                    "Project and diagnostics archives" => &["Obnova", "Údržba", "Export"],
                    _ => &[],
                };
                for &name in sections {
                    let panel = frame(&mut app, vec![]);
                    let tab = panel.nodes.iter().filter(|(_, n)| n.toggled().is_some())
                        .filter_map(|(_, n)| n.label())
                        .find(|label| label.split(" · ").next() == Some(name)).unwrap_or(name);
                    if !click_button(&mut app, tab, false, true) ||
                        !frame(&mut app, vec![]).nodes.iter().any(|(_, n)| n.label() == Some(tab)
                            && n.toggled() == Some(egui::accesskit::Toggled::True)) {
                        eprintln!("Inactive {name} on {route}");
                        panel_failures.push(route);
                    } else {
                        assert_eq!(app.current(), route);
                        eprintln!("TAB {route} / {name}");
                    }
                }
                if route == "Model configuration" {
                    key(&mut app, egui::Key::F, egui::Modifiers::COMMAND);
                    frame(&mut app, vec![egui::Event::Text("ui-no-match-7db4".into())]);
                    let empty = "Žádné nastavení neodpovídá hledání";
                    let clear = "Zrušit filtry";
                    assert!(frame(&mut app, vec![]).nodes.iter().any(|(_, n)| n.label() == Some(empty) || n.value() == Some(empty)));
                    assert!(click(&mut app, clear, false));
                    assert!(!frame(&mut app, vec![]).nodes.iter().any(|(_, n)| n.label() == Some(empty) || n.value() == Some(empty)));
                }
                let tabs: &[&str] = match route {
                    "Requests" => {
                        key(&mut app, egui::Key::F, egui::Modifiers::COMMAND);
                        frame(&mut app, vec![egui::Event::Text("ui-no-match-7db4".into())]);
                        assert_eq!(app.filter, "ui-no-match-7db4");
                        assert!(app.visible.is_empty());
                        key(&mut app, egui::Key::A, egui::Modifiers::COMMAND);
                        key(&mut app, egui::Key::Backspace, egui::Modifiers::NONE);
                        assert!(app.filter.is_empty());
                        for (name, field) in [
                            ("Model, projekt, agent a trasa", "Model obsahuje"),
                            ("Řazení, velikost stránky a ID", "Počet požadavků na stránku"),
                        ] {
                            assert!(click(&mut app, name, false));
                            let panel = frame(&mut app, vec![]);
                            assert!(panel.nodes.iter().any(|(_, n)| {
                                n.label().or_else(|| n.value()) == Some(field)
                            }), "Panel {name} did not expose {field}");
                            assert!(click(&mut app, name, false));
                        }
                        &[]
                    }
                    "Changes & commits" => {
                        assert!(app.response_error.is_none(), "Change inventory failed");
                        if let Some(total) = app.snapshot.as_ref().and_then(|v| v["total_files"].as_u64()) {
                            assert_eq!(app.snapshot.as_ref().unwrap()["quick_status"], true);
                            assert!(app.snapshot.as_ref().unwrap().get("observed_change_set_id").is_none());
                            if total > 0 {
                                assert!(tree.nodes.iter().any(|(_, n)|
                                    n.label().or_else(|| n.value()) == Some("Najít soubor")));
                            }
                            eprintln!("LIVE working tree files {total}");
                        }
                        if app.snapshot.as_ref().is_some_and(|v| v["git_visible_observation_complete"] == false
                            && v["continuation_token"].as_str().unwrap_or("").is_empty()) {
                            assert!(!tree.nodes.iter().any(|(_, n)| n.label() == Some("Načíst další soubory")));
                            assert!(click(&mut app, "Načíst skupiny změn", false));
                            let scan_start = Instant::now();
                            while !app.operations.is_empty() {
                                assert!(scan_start.elapsed() < Duration::from_secs(45));
                                thread::sleep(Duration::from_millis(80));
                                frame(&mut app, vec![]);
                            }
                            assert!(app.response_error.is_none(), "Change group scan failed");
                            assert!(app.snapshot.is_some());
                            eprintln!("LIVE change group scan received");
                        }
                        &["Příprava", "Commity", "Obnova", "Soubory"]
                    }
                    "Settings" => &["Telemetrie", "Nastavení Hubu", "Plocha"],
                    _ => &[],
                };
                for name in tabs {
                    assert!(click(&mut app, name, false));
                    let result = frame(&mut app, vec![]);
                    assert!(result.nodes.iter().any(|(_, n)| n.label() == Some(*name)
                        && n.toggled() == Some(egui::accesskit::Toggled::True)), "Inactive {name}");
                }
                if route == "Settings" {
                    key(&mut app, egui::Key::ArrowLeft, egui::Modifiers::ALT);
                    assert_eq!(app.current(), "Project and diagnostics archives");
                    key(&mut app, egui::Key::ArrowRight, egui::Modifiers::ALT);
                    assert_eq!(app.current(), route);
                }
            }
            let details_label = match app.locale {
                settings::Locale::English => "Details",
                settings::Locale::Czech => "Podrobnosti",
            };
            if route_actions && standard_layout && route != "Instruction compression" {
                assert!(tree.nodes.iter().any(|(_, n)| n.label() == Some(details_label)
                    && n.role() == egui::accesskit::Role::Button
                    && n.bounds().is_some_and(|b| b.x0 >= 0.0 && b.y0 < 150.0)),
                    "Missing standard details control on {route}");
                assert!(click(&mut app, details_label, false));
                frame(&mut app, vec![]);
                let technical_data = match app.locale {
                    settings::Locale::English => "Technical data",
                    settings::Locale::Czech => "Technická data",
                };
                assert!(click(&mut app, &technical_data, false), "Could not click {technical_data} on {route}");
                assert!(app.raw_view, "Technical-data mode did not open on {route}");
                frame(&mut app, vec![]);
            }
            if route_actions && standard_layout && route != "Instruction compression" {
                if route != "Architecture connections" {
                    app.filter.clear();
                    key(&mut app, egui::Key::F, egui::Modifiers::COMMAND);
                    frame(&mut app, vec![egui::Event::Text("ui-no-match-7db4".into())]);
                    if app.filter == "ui-no-match-7db4" {
                        let clear_search = match app.locale {
                            settings::Locale::English => "Clear search",
                            settings::Locale::Czech => "Vymazat hledání",
                        };
                        assert!(click(&mut app, clear_search, false), "Clear filter on {route}");
                        assert!(app.filter.is_empty(), "Filter remained on {route}");
                        searches += 1;
                    } else {
                        eprintln!("FILTER unavailable {route}");
                    }
                }
                let close_details = match app.locale {
                    settings::Locale::English => "Close technical data",
                    settings::Locale::Czech => "Zavřít technická data",
                };
                if click(&mut app, close_details, false) && !app.raw_view {
                    details += 1;
                } else {
                    panel_failures.push(route);
                }
            }
            eprintln!("LIVE {count:02} {route} buttons={buttons} rows={} data={} error={} ms={}",
                app.rows.len(), app.snapshot.is_some(), app.response_error.is_some(), start.elapsed().as_millis());
            if controls && route == "Overview" {
                assert!(click(&mut app, "Otevřít aktivitu", false));
                assert_eq!(app.current(), "Activity");
                let opened = Instant::now();
                while app.busy.is_some() || !app.operations.is_empty() {
                    assert!(opened.elapsed() < Duration::from_secs(45));
                    thread::sleep(Duration::from_millis(80));
                    frame(&mut app, vec![]);
                }
                assert!(app.response_error.is_none());
            }
            count += 1;
        }
    }
    eprintln!("Visited {count} routes, {details} panels, {responses} snapshots, {searches} searches");
    let route_count = PAGES.iter().map(|(_, views)| views.len()).sum::<usize>();
    if review == LiveReview::Routes {
        assert_eq!(count, route_count);
    } else if route_actions {
        // Instruction compression uses its own editor instead of the
        // standard technical-data and search panels.
        let standard_routes = PAGES.iter().flat_map(|(_, views)| views.iter())
            .filter(|&&route| route != "Instruction compression").count();
        assert_eq!((count, details, searches), (route_count, standard_routes, standard_routes - 1),
            "Panel failures: {panel_failures:?}");
    }
    assert!(responses > 0);
    assert!(panel_failures.is_empty(), "Panel failures: {panel_failures:?}");
    if route_actions && standard_layout {
        assert!(details > 0, "No details panels were verified");
    }
    assert!(read_failures.is_empty(), "Live read failures: {read_failures:?}");
}
