use std::{
    sync::mpsc::{self, Receiver},
    thread,
    time::Duration,
};

use super::{view_destination, Desktop};
use eframe::egui;
#[cfg(target_os = "linux")]
use std::sync::mpsc::{Sender, TryRecvError};
#[cfg(not(target_os = "linux"))]
use tray_icon::TrayIcon;
use tray_icon::{
    menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem},
    Icon, MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent,
};

#[derive(Clone, Debug, PartialEq)]
pub(super) enum Metric<T> {
    Current(T),
    Stale { value: T, age: Duration },
    Unavailable,
}

pub(super) fn format_metric(metric: Metric<String>) -> String {
    match metric {
        Metric::Current(value) => value,
        Metric::Stale { value, age } => {
            format!("{value} · last seen {}s ago", age.as_secs())
        }
        Metric::Unavailable => "N/A".into(),
    }
}

#[derive(Clone, Debug, PartialEq)]
pub(super) struct TraySnapshot {
    pub status: String,
    pub mode: String,
    pub cpu: Metric<String>,
    pub ram: Metric<String>,
    pub gpu: Metric<String>,
    pub vram: Metric<String>,
    pub active_tasks: Option<usize>,
    pub preprocessing: Option<String>,
}

impl TraySnapshot {
    pub(super) fn menu_lines(&self) -> Vec<String> {
        vec![
            format!("Status: {}", self.status),
            format!("Mode: {}", self.mode),
            format!("CPU: {}", format_metric(self.cpu.clone())),
            format!("RAM: {}", format_metric(self.ram.clone())),
            format!("GPU: {}", format_metric(self.gpu.clone())),
            format!("VRAM: {}", format_metric(self.vram.clone())),
            format!(
                "Active tasks: {}",
                self.active_tasks
                    .map_or_else(|| "N/A".into(), |count| count.to_string())
            ),
            format!(
                "Preprocessing: {}",
                self.preprocessing.as_deref().unwrap_or("N/A")
            ),
        ]
    }

    #[cfg(any(not(target_os = "linux"), test))]
    pub(super) fn tooltip(&self) -> String {
        let full = format!(
            "{} · {} · CPU {} · RAM {} · GPU {} · VRAM {} · tasks {} · prep {}",
            self.status,
            self.mode,
            format_metric(self.cpu.clone()),
            format_metric(self.ram.clone()),
            format_metric(self.gpu.clone()),
            format_metric(self.vram.clone()),
            self.active_tasks
                .map_or_else(|| "N/A".into(), |count| count.to_string()),
            self.preprocessing.as_deref().unwrap_or("N/A")
        );
        if full.chars().count() <= 120 {
            full
        } else {
            full.chars().take(119).chain(std::iter::once('…')).collect()
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum CloseBehavior {
    HideToTray,
    ConfirmDiscard,
    ExitDesktop,
}

pub(super) fn close_behavior(
    tray_available: bool,
    has_unsaved_drafts: bool,
    allow_close: bool,
) -> CloseBehavior {
    if allow_close {
        CloseBehavior::ExitDesktop
    } else if tray_available {
        CloseBehavior::HideToTray
    } else if has_unsaved_drafts {
        CloseBehavior::ConfirmDiscard
    } else {
        CloseBehavior::ExitDesktop
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum TrayCommand {
    Open,
    Resources,
    Tasks,
    Logs,
    SetMode(&'static str),
    PausePreprocessing,
    ResumePreprocessing,
    RestartHub,
    StopHub,
    ExitDesktop,
}

impl TrayCommand {
    pub(super) fn from_id(id: &str) -> Option<Self> {
        Some(match id {
            "open" => Self::Open,
            "resources" => Self::Resources,
            "tasks" => Self::Tasks,
            "logs" => Self::Logs,
            "mode-active" => Self::SetMode("active"),
            "mode-gaming" => Self::SetMode("gaming"),
            "mode-maintenance" => Self::SetMode("maintenance"),
            "mode-preprocessing" => Self::SetMode("preprocessing"),
            "preprocessing-pause" => Self::PausePreprocessing,
            "preprocessing-resume" => Self::ResumePreprocessing,
            "hub-restart" => Self::RestartHub,
            "hub-stop" => Self::StopHub,
            "desktop-exit" => Self::ExitDesktop,
            _ => return None,
        })
    }
}

pub(super) struct Runtime {
    #[cfg(not(target_os = "linux"))]
    _icon: TrayIcon,
    commands: Receiver<TrayCommand>,
    snapshots: Receiver<TraySnapshot>,
    #[cfg(not(target_os = "linux"))]
    status_items: Vec<MenuItem>,
    #[cfg(target_os = "linux")]
    status_updates: Sender<TraySnapshot>,
}

impl Runtime {
    pub(super) fn new(
        ctx: &egui::Context,
        locale: crate::settings::Locale,
        install: crate::transport::Install,
    ) -> Result<Self, String> {
        let (sender, commands) = mpsc::channel();
        let (snapshot_sender, snapshots) = mpsc::channel();

        #[cfg(not(target_os = "linux"))]
        let (icon, status_items) = {
            let initial = initial_snapshot(locale);
            let (menu, status_items) = build_menu(locale, &initial)?;
            let icon = TrayIconBuilder::new()
                .with_menu(Box::new(menu))
                .with_icon(app_icon()?)
                .with_tooltip(initial.tooltip())
                .build()
                .map_err(|error| error.to_string())?;
            install_event_handlers(ctx.clone(), sender.clone());
            (icon, status_items)
        };

        #[cfg(target_os = "linux")]
        let status_updates = {
            let (status_updates, status_receiver) = mpsc::channel();
            let (startup_sender, startup_receiver) = mpsc::sync_channel(1);
            let tray_ctx = ctx.clone();
            thread::Builder::new()
                .name("local-ai-hub-tray".into())
                .spawn(move || {
                    let startup: Result<(), String> = (|| {
                        gtk::init().map_err(|error| error.to_string())?;
                        let initial = initial_snapshot(locale);
                        let (menu, status_items) = build_menu(locale, &initial)?;
                        let icon = TrayIconBuilder::new()
                            .with_menu(Box::new(menu))
                            .with_icon(app_icon()?)
                            .build()
                            .map_err(|error| error.to_string())?;
                        install_event_handlers(tray_ctx, sender);
                        gtk::glib::timeout_add_local(Duration::from_millis(100), move || {
                            loop {
                                match status_receiver.try_recv() {
                                    Ok(snapshot) => update_status_items(&status_items, &snapshot),
                                    Err(TryRecvError::Empty) => break,
                                    Err(TryRecvError::Disconnected) => {
                                        gtk::main_quit();
                                        return gtk::glib::ControlFlow::Break;
                                    }
                                }
                            }
                            gtk::glib::ControlFlow::Continue
                        });
                        startup_sender
                            .send(Ok(()))
                            .map_err(|error| error.to_string())?;
                        gtk::main();
                        drop(icon);
                        Ok(())
                    })();
                    if let Err(error) = startup {
                        let _ = startup_sender.send(Err(error));
                    }
                })
                .map_err(|error| error.to_string())?;
            startup_receiver
                .recv()
                .map_err(|error| format!("Tray startup thread stopped: {error}"))??;
            status_updates
        };

        let snapshot_ctx = ctx.clone();
        let mut previous: Option<(TraySnapshot, std::time::Instant)> = None;
        thread::spawn(move || loop {
            let result = install.call(
                &super::request("tray_snapshot", serde_json::json!({})),
                |_| {},
            );
            let now = std::time::Instant::now();
            let snapshot = match result {
                Ok(value) => {
                    let current = snapshot_from_value(&value);
                    if current.status == "Connected" {
                        current
                    } else {
                        previous
                            .as_ref()
                            .map(|(snapshot, sampled_at)| {
                                stale_snapshot(snapshot, now.duration_since(*sampled_at))
                            })
                            .unwrap_or(current)
                    }
                }
                Err(_) => previous
                    .as_ref()
                    .map(|(snapshot, sampled_at)| {
                        stale_snapshot(snapshot, now.duration_since(*sampled_at))
                    })
                    .unwrap_or_else(unavailable_snapshot),
            };
            if snapshot.status == "Connected" {
                previous = Some((snapshot.clone(), now));
            }
            let _ = snapshot_sender.send(snapshot);
            snapshot_ctx.request_repaint();
            thread::sleep(Duration::from_secs(30));
        });

        Ok(Self {
            #[cfg(not(target_os = "linux"))]
            _icon: icon,
            commands,
            snapshots,
            #[cfg(not(target_os = "linux"))]
            status_items,
            #[cfg(target_os = "linux")]
            status_updates,
        })
    }
    pub(super) fn drain_commands(&self) -> impl Iterator<Item = TrayCommand> + '_ {
        self.commands.try_iter()
    }

    pub(super) fn drain_snapshots(&self) -> impl Iterator<Item = TraySnapshot> + '_ {
        self.snapshots.try_iter()
    }

    pub(super) fn update(&self, snapshot: &TraySnapshot) {
        #[cfg(target_os = "linux")]
        let _ = self.status_updates.send(snapshot.clone());
        #[cfg(not(target_os = "linux"))]
        update_status_items(&self.status_items, snapshot);
        #[cfg(not(target_os = "linux"))]
        let _ = self._icon.set_tooltip(Some(snapshot.tooltip()));
    }
}

fn initial_snapshot(locale: crate::settings::Locale) -> TraySnapshot {
    TraySnapshot {
        status: localized(locale, "Checking Hub", "Ověřuji Hub").into(),
        mode: localized(locale, "unknown", "neznámý").into(),
        cpu: Metric::Unavailable,
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        active_tasks: None,
        preprocessing: Some("N/A".into()),
    }
}

fn build_menu(
    locale: crate::settings::Locale,
    initial: &TraySnapshot,
) -> Result<(Menu, Vec<MenuItem>), String> {
    let menu = Menu::new();
    let status_items: Vec<_> = initial
        .menu_lines()
        .iter()
        .enumerate()
        .map(|(index, line)| MenuItem::with_id(format!("status-{index}"), line, false, None))
        .collect();
    for item in &status_items {
        menu.append(item).map_err(|error| error.to_string())?;
    }
    menu.append(&PredefinedMenuItem::separator())
        .map_err(|error| error.to_string())?;
    let open = menu_item(
        "open",
        localized(locale, "Open Local AI Hub", "Otevřít Local AI Hub"),
    );
    let resources = menu_item(
        "resources",
        localized(locale, "Open resources", "Otevřít zdroje"),
    );
    let tasks = menu_item("tasks", localized(locale, "Open tasks", "Otevřít úlohy"));
    let logs = menu_item("logs", localized(locale, "Open logs", "Otevřít logy"));
    menu.append(&PredefinedMenuItem::separator())
        .map_err(|error| error.to_string())?;
    for (id, label) in [
        (
            "mode-active",
            localized(locale, "Mode: Active", "Režim: Aktivní"),
        ),
        (
            "mode-gaming",
            localized(locale, "Mode: Gaming", "Režim: Hraní"),
        ),
        (
            "mode-maintenance",
            localized(locale, "Mode: Maintenance", "Režim: Údržba"),
        ),
        (
            "mode-preprocessing",
            localized(locale, "Mode: Preprocessing", "Režim: Indexování"),
        ),
    ] {
        let item = menu_item(id, label);
        menu.append(&item).map_err(|error| error.to_string())?;
    }
    let pause = menu_item(
        "preprocessing-pause",
        localized(locale, "Pause all preprocessing", "Pozastavit indexování"),
    );
    let resume = menu_item(
        "preprocessing-resume",
        localized(
            locale,
            "Resume all preprocessing",
            "Pokračovat v indexování",
        ),
    );
    menu.append(&pause).map_err(|error| error.to_string())?;
    menu.append(&resume).map_err(|error| error.to_string())?;
    menu.append(&PredefinedMenuItem::separator())
        .map_err(|error| error.to_string())?;
    let restart = menu_item(
        "hub-restart",
        localized(locale, "Restart Hub…", "Restartovat Hub…"),
    );
    let stop = menu_item("hub-stop", localized(locale, "Stop Hub…", "Zastavit Hub…"));
    menu.append(&restart).map_err(|error| error.to_string())?;
    menu.append(&stop).map_err(|error| error.to_string())?;
    menu.append(&PredefinedMenuItem::separator())
        .map_err(|error| error.to_string())?;
    let exit = menu_item(
        "desktop-exit",
        localized(locale, "Exit desktop", "Ukončit desktop"),
    );
    for item in [&open, &resources, &tasks, &logs] {
        menu.append(item).map_err(|error| error.to_string())?;
    }
    menu.append(&PredefinedMenuItem::separator())
        .map_err(|error| error.to_string())?;
    menu.append(&exit).map_err(|error| error.to_string())?;
    Ok((menu, status_items))
}

fn update_status_items(status_items: &[MenuItem], snapshot: &TraySnapshot) {
    for (item, line) in status_items.iter().zip(snapshot.menu_lines()) {
        item.set_text(line);
    }
}

fn install_event_handlers(ctx: egui::Context, sender: mpsc::Sender<TrayCommand>) {
    let menu_sender = sender.clone();
    let menu_ctx = ctx.clone();
    MenuEvent::set_event_handler(Some(move |event: MenuEvent| {
        if let Some(command) = TrayCommand::from_id(event.id.as_ref()) {
            let _ = menu_sender.send(command);
            menu_ctx.request_repaint();
        }
    }));
    TrayIconEvent::set_event_handler(Some(move |event: TrayIconEvent| {
        let open = matches!(
            event,
            TrayIconEvent::DoubleClick { .. }
                | TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                }
        );
        if open {
            let _ = sender.send(TrayCommand::Open);
            ctx.request_repaint();
        }
    }));
}

pub(super) fn snapshot_from_value(value: &serde_json::Value) -> TraySnapshot {
    let status = &value["status"];
    let resources = &value["resources"];
    let current = status["success"] == true && status["degraded"] != true;
    let cpu = resources["cpu_percent"].as_f64();
    let memory = resources["memory_bytes"].as_u64();
    let active_tasks = if current {
        status["active_tasks_count"]
            .as_u64()
            .map(|value| value as usize)
    } else {
        None
    };
    let preprocessing = if current {
        status["preprocessing"]["projects"]
            .as_array()
            .map(|projects| {
                format!(
                    "{} registered{}",
                    projects.len(),
                    if status["preprocessing"]["paused"] == true {
                        " · paused"
                    } else {
                        " · active"
                    }
                )
            })
            .unwrap_or_else(|| "N/A".into())
    } else {
        "N/A".into()
    };
    TraySnapshot {
        status: if current { "Connected" } else { "Unavailable" }.into(),
        mode: if current {
            status["mode"].as_str().unwrap_or("unknown")
        } else {
            "unknown"
        }
        .into(),
        cpu: cpu
            .map(|value| Metric::Current(format!("{value:.1}%")))
            .unwrap_or(Metric::Unavailable),
        ram: memory
            .map(|value| Metric::Current(format!("{:.0} MiB", value as f64 / 1_048_576.0)))
            .unwrap_or(Metric::Unavailable),
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        active_tasks,
        preprocessing: Some(preprocessing),
    }
}

fn unavailable_snapshot() -> TraySnapshot {
    TraySnapshot {
        status: "Unavailable".into(),
        mode: "unknown".into(),
        cpu: Metric::Unavailable,
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        active_tasks: None,
        preprocessing: Some("N/A".into()),
    }
}

pub(super) fn stale_snapshot(snapshot: &TraySnapshot, age: Duration) -> TraySnapshot {
    let stale = |metric: &Metric<String>| match metric {
        Metric::Current(value) | Metric::Stale { value, .. } => Metric::Stale {
            value: value.clone(),
            age,
        },
        Metric::Unavailable => Metric::Unavailable,
    };
    TraySnapshot {
        status: "Unavailable · stale".into(),
        mode: snapshot.mode.clone(),
        cpu: stale(&snapshot.cpu),
        ram: stale(&snapshot.ram),
        gpu: stale(&snapshot.gpu),
        vram: stale(&snapshot.vram),
        active_tasks: snapshot.active_tasks,
        preprocessing: snapshot.preprocessing.clone(),
    }
}

impl Desktop {
    pub(super) fn handle_tray_commands(&mut self, ctx: &egui::Context) {
        if let Some(tray) = &self.tray {
            for snapshot in tray.drain_snapshots() {
                tray.update(&snapshot);
            }
        }
        let commands: Vec<_> = self
            .tray
            .as_ref()
            .map(|tray| tray.drain_commands().collect())
            .unwrap_or_default();
        for command in commands {
            match command {
                TrayCommand::Open => {
                    ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
                    ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
                }
                TrayCommand::Resources => navigate_to(self, ctx, "Hardware"),
                TrayCommand::Tasks => navigate_to(self, ctx, "Tasks"),
                TrayCommand::Logs => navigate_to(self, ctx, "Service health"),
                TrayCommand::ExitDesktop => {
                    self.request_workspace_transition(ctx, crate::drafts::Transition::Close)
                }
                TrayCommand::SetMode(mode) => self.confirm(
                    &format!("Set Hub activity mode to {mode}"),
                    super::request("mode", serde_json::json!({"mode":mode,"confirmed":true})),
                ),
                TrayCommand::PausePreprocessing | TrayCommand::ResumePreprocessing => {
                    let action = if command == TrayCommand::PausePreprocessing {
                        "pause"
                    } else {
                        "resume"
                    };
                    self.confirm(
                        if action == "pause" {
                            "Pause all preprocessing"
                        } else {
                            "Resume all preprocessing"
                        },
                        super::request(
                            "global_preprocess",
                            serde_json::json!({"action":action,"confirmed":true}),
                        ),
                    );
                }
                TrayCommand::RestartHub => self.lifecycle(ctx, "restart"),
                TrayCommand::StopHub => self.lifecycle(ctx, "stop"),
            }
        }
    }
}

fn navigate_to(desktop: &mut Desktop, ctx: &egui::Context, destination: &str) {
    if let Some((page, view)) = view_destination(destination) {
        desktop.open_destination(ctx, page, view);
    }
}

fn menu_item(id: &str, text: &str) -> MenuItem {
    MenuItem::with_id(id, text, true, None)
}

fn localized(
    locale: crate::settings::Locale,
    english: &'static str,
    czech: &'static str,
) -> &'static str {
    if locale == crate::settings::Locale::Czech {
        czech
    } else {
        english
    }
}

fn app_icon() -> Result<Icon, String> {
    let mut rgba = vec![0; 32 * 32 * 4];
    for y in 0..32_u32 {
        for x in 0..32_u32 {
            let dx = x as i32 - 16;
            let dy = y as i32 - 16;
            if dx * dx + dy * dy <= 14 * 14 {
                let index = ((y * 32 + x) * 4) as usize;
                rgba[index..index + 4].copy_from_slice(&[42, 105, 220, 255]);
            }
            if (13..19).contains(&x) && (9..23).contains(&y) {
                let index = ((y * 32 + x) * 4) as usize;
                rgba[index..index + 4].copy_from_slice(&[255, 255, 255, 255]);
            }
        }
    }
    Icon::from_rgba(rgba, 32, 32).map_err(|error| error.to_string())
}
