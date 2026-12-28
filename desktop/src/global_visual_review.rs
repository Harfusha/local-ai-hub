//! Native screenshots of the all-project views using isolated fixture data.
use super::*;
use std::io::Write;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    mpsc, Arc,
};

struct Review {
    app: Desktop,
    stage: usize,
    frames: usize,
    requested: bool,
    sender: mpsc::Sender<Arc<egui::ColorImage>>,
    receiver: mpsc::Receiver<Arc<egui::ColorImage>>,
    complete: Arc<AtomicBool>,
    output: PathBuf,
    started: std::time::Instant,
}

#[test]
fn operation_states_use_selected_locale() {
    use settings::Locale;
    for (state, english, czech) in [
        ("running", "Running", "Běží"),
        ("done", "Done", "Hotovo"),
        ("needs_agent", "Needs agent", "Vyžaduje agenta"),
        ("outcome_unknown", "Outcome unknown", "Výsledek neznámý"),
        ("future_state", "future_state", "future_state"),
    ] {
        assert_eq!(
            global_operations::operation_state_label(Locale::English, state),
            english
        );
        assert_eq!(
            global_operations::operation_state_label(Locale::Czech, state),
            czech
        );
    }
}

fn fixture(stage: usize) -> Desktop {
    let mut app = Desktop::ready_for_test();
    app.locale = if stage < 2 {
        settings::Locale::English
    } else {
        settings::Locale::Czech
    };
    app.service = Some(true);
    app.auto_probe = false;
    app.auto_log = false;
    app.auto_live = false;
    app.test_transport = Some(Default::default());
    app.installation_open = false;
    app.drafts.allow_close = true;
    app.repo.clear();
    if stage >= 4 {
        app.locale = if stage == 4 { settings::Locale::English } else { settings::Locale::Czech };
        app.repo = "/projects/atlas".into();
        (app.page, app.view) = view_destination("Projects").unwrap();
        app.snapshot_view = "Projects".into();
        app.snapshot = Some(json!({"success":true,"enabled":true,"paused":false,"projects":[{
            "project":"Atlas","root":app.repo,"status":"running","phase":"rag",
            "phase_progress_measured":true,"overall_progress_pct":47.0,
            "phase_index":6,"total_phases":14,
            "phase_progress_counts":{"basis":"rag_file_refs_synced","unit":"files",
                "scope":"registered_files","completed":1528,"total":2787},
            "files":2787,"file_cards":1522,"hashed_files":2767,"code_index_files":2787,
            "step_activity":{"state":"executing","phase":"rag","age_seconds":49.1},
            "speed_str":"14.2 / s","eta_str":"1 min 29 s","progress_age_seconds":3,
            "git_common_dir":"/projects/atlas/.git"
        }]}));
        return app;
    }
    let root = |name| {
        std::env::temp_dir()
            .join(name)
            .to_string_lossy()
            .into_owned()
    };
    let view = if stage % 2 == 0 {
        "Plans"
    } else {
        "Async jobs"
    };
    (app.page, app.view) = view_destination(view).unwrap();
    app.snapshot_view = view.into();
    if stage % 2 == 0 {
        app.snapshot = Some(json!({
            "success":true,"scope":"all_projects","root_offset":0,"registered_count":2,
            "registry_revision":"a".repeat(64),"page_root_count":2,"checked_count":2,
            "unavailable_count":0,"excluded_count":0,"unknown_count":0,"partial":false,
            "next_root_offset":null,"projects":[
                {"root":root("atlas"),"label":"Atlas","state":"loaded","partial":false,
                 "has_more_plans":false,"invalid_plan_count":0,
                 "plans":[{"id":"plan_atlas","title":"Release plan","lifecycle":"active","task_count":3,"file_revision":"a".repeat(64)}]},
                {"root":root("lumen"),"label":"Lumen","state":"loaded","partial":false,
                 "has_more_plans":false,"invalid_plan_count":0,
                 "plans":[{"id":"plan_lumen","title":"Review plan","lifecycle":"draft","task_count":2,"file_revision":"b".repeat(64)}]}
            ]
        }));
    } else {
        app.global_operation_kind = "async_jobs".into();
        app.snapshot = Some(json!({
            "success":true,"kind":"async_jobs","offset":0,"limit":50,"count":2,
            "returned_count":2,"total":2,"has_more":false,"next_offset":null,
            "scope":{"revision":"a".repeat(64),"partial":false},
            "items":[{"root":root("atlas"),"job_id":"atlas-job","state":"running"},
                     {"root":root("lumen"),"job_id":"lumen-job","state":"done"}]
        }));
    }
    app
}

#[test]
fn operation_project_partition_button_requests_next_scope() {
    let mut app = fixture(1);
    let registry = "b".repeat(64);
    let snapshot = app.snapshot.as_mut().unwrap();
    snapshot["scope"]["registry_revision"] = json!(registry);
    snapshot["scope"]["offset"] = json!(0);
    snapshot["scope"]["end"] = json!(1);
    snapshot["scope"]["next_offset"] = json!(1);
    snapshot["scope"]["partial"] = json!(true);
    app.locale = settings::Locale::English;
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    theme::install(&ctx);
    let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
        crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1000.0))),
            events, ..Default::default()
        }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
    };
    for _ in 0..3 { frame(&mut app, vec![]); }
    let tree = frame(&mut app, vec![]);
    let bounds = tree.nodes.iter().find(|(_, node)| node.role() == egui::accesskit::Role::Button
        && node.label() == Some("Next projects") && !node.is_disabled())
        .and_then(|(_, node)| node.bounds()).expect("next projects button");
    let pos = egui::pos2((bounds.x0 + bounds.x1) as f32 * 0.5, (bounds.y0 + bounds.y1) as f32 * 0.5);
    for pressed in [true, false] {
        frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
            pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
        }]);
    }
    assert_eq!(app.global_operation_scope, Some((1, None, registry.clone())));
    let expected = request("registered_operations", json!({"kind":"async_jobs", "offset":0,
        "limit":50, "scope_offset":1, "registry_revision":registry}));
    assert_eq!(app.operations.last().expect("scope read admitted").key, request_operation_key(&expected).0);
}

#[test]
fn global_views_open_the_selected_project_item() {
    for (stage, button, destination) in [
        (0, "Open plan execution", "Plan execution"),
        (0, "Open plan board", "Plan board"),
        (1, "Open details", "Async jobs"),
    ] {
        let mut app = fixture(stage);
        if destination == "Plan board" {
            (app.page, app.view) = view_destination(destination).unwrap();
            app.snapshot_view = destination.into();
        }
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(1440.0, 1000.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            ).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 { frame(&mut app, vec![]); }
        let tree = frame(&mut app, vec![]);
        let mut buttons: Vec<_> = tree.nodes.iter()
            .filter(|(_, node)| node.role() == egui::accesskit::Role::Button
                && node.label() == Some(button) && !node.is_disabled())
            .filter_map(|(_, node)| node.bounds()).collect();
        buttons.sort_by(|a, b| a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(), 2, "stage {stage}, button {button}, labels {:?}", tree.nodes.iter().filter(|(_, node)| node.role() == egui::accesskit::Role::Button).filter_map(|(_, node)| node.label()).collect::<Vec<_>>());
        let b = buttons[1];
        let pos = egui::pos2((b.x0 + b.x1) as f32 * 0.5, (b.y0 + b.y1) as f32 * 0.5);
        frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true, false] {
            frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.current(), destination);
        assert_eq!(app.repo, std::env::temp_dir().join("lumen").to_string_lossy());
        let expected = if destination == "Plan execution" {
            assert_eq!(app.plan_execution_id, "plan_lumen");
            app.execution.request(destination, &app.repo, "plan_lumen")
        } else if destination == "Plan board" {
            assert_eq!(app.board_plan_filter, "plan_lumen");
            request("plan_board", json!({"root":app.repo, "id":"plan_lumen", "query":app.plan_query}))
        } else {
            assert_eq!(app.entity, "lumen-job");
            request("async_job", json!({"id":"lumen-job", "action":"status"}))
        };
        let operation = app.operations.last().expect("selected item read admitted");
        assert_eq!(operation.key, request_operation_key(&expected).0);
        assert!(!operation.mutating);
    }
}

impl eframe::App for Review {
    fn ui(&mut self, ui: &mut egui::Ui, _: &mut eframe::Frame) {
        self.app.render_ui(ui);
        self.frames += 1;
        if self.frames >= 8 && !self.requested {
            self.requested = true;
            let sender = self.sender.clone();
            ui.ctx().request_screenshot(move |image| {
                let _ = sender.send(image);
            });
        }
        if let Ok(image) = self.receiver.try_recv() {
            let name = match self.stage {
                0 => "global-plans.ppm",
                1 => "global-operations.ppm",
                2 => "global-plans-cs.ppm",
                3 => "global-operations-cs.ppm",
                4 => "project-progress.ppm",
                _ => "project-progress-compact-cs.ppm",
            };
            let mut file =
                std::io::BufWriter::new(std::fs::File::create(self.output.join(name)).unwrap());
            write!(file, "P6\n{} {}\n255\n", image.size[0], image.size[1]).unwrap();
            for pixel in &image.pixels {
                file.write_all(&pixel.to_array()[..3]).unwrap();
            }
            file.flush().unwrap();
            if self.stage == 5 {
                self.complete.store(true, Ordering::SeqCst);
                ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
                return;
            }
            self.stage += 1;
            if self.stage >= 4 {
                let width = if self.stage == 4 { 1400.0 } else { 820.0 };
                ui.ctx().send_viewport_cmd(egui::ViewportCommand::InnerSize(egui::vec2(width, 1160.0)));
            }
            self.app = fixture(self.stage);
            self.frames = 0;
            self.requested = false;
        }
        if self.started.elapsed() > std::time::Duration::from_secs(30) {
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
        }
        ui.ctx().request_repaint();
    }
}

#[test]
#[ignore = "opens a native fixture window and writes screenshots"]
fn native_global_views() {
    let output = PathBuf::from(
        std::env::var_os("LOCAL_AI_UI_REVIEW_DIR").expect("explicit output directory"),
    );
    assert!(output.is_absolute());
    std::fs::create_dir_all(&output).unwrap();
    let complete = Arc::new(AtomicBool::new(false));
    let done = complete.clone();
    let (sender, receiver) = mpsc::channel();
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1200.0, 760.0]),
        persist_window: false,
        renderer: eframe::Renderer::Glow,
        #[cfg(windows)]
        event_loop_builder: Some(Box::new(|builder| {
            use winit::platform::windows::EventLoopBuilderExtWindows;
            builder.with_any_thread(true);
        })),
        ..Default::default()
    };
    eframe::run_native(
        "Local AI Hub global view review",
        options,
        Box::new(move |cc| {
            theme::install(&cc.egui_ctx);
            Ok(Box::new(Review {
                app: fixture(0),
                stage: 0,
                frames: 0,
                requested: false,
                sender,
                receiver,
                complete: done,
                output,
                started: std::time::Instant::now(),
            }))
        }),
    )
    .unwrap();
    assert!(complete.load(Ordering::SeqCst));
}
