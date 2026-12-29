use std::{
    sync::{
        mpsc::{self, Receiver},
        Arc, RwLock,
    },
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
    menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu},
    Icon, MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent,
};

#[derive(Clone, Debug, PartialEq)]
pub(super) enum Metric<T> {
    Current(T),
    Stale { value: T, age: Duration },
    Unavailable,
}

const SYSTEM_WIDE: (&str, &str) = (" system-wide", " v celém systému");
const INCLUDED_IN_HUB_TOTALS: (&str, &str) = ("included in Hub totals", "zahrnuto v součtu Hubu");
const MANUAL_INTERVENTION: (&str, &str) =
    (" · manual intervention required", " · vyžaduje ruční zásah");

pub(super) fn format_metric(metric: Metric<String>, locale: crate::settings::Locale) -> String {
    match metric {
        Metric::Current(value) => value,
        Metric::Stale { value, age } => {
            format!(
                "{value} · {} {}{}",
                localized(locale, "last seen", "naposledy před"),
                age.as_secs(),
                localized(locale, "s ago", " s")
            )
        }
        Metric::Unavailable => "N/A".into(),
    }
}

fn compact_tooltip_value(value: &str, limit: usize) -> String {
    if value.chars().count() <= limit {
        value.to_owned()
    } else {
        value
            .chars()
            .take(limit.saturating_sub(1))
            .chain(std::iter::once('…'))
            .collect()
    }
}

#[derive(Clone, Debug, PartialEq)]
pub(super) struct TraySnapshot {
    pub(super) locale: crate::settings::Locale,
    pub status: String,
    pub mode: String,
    pub cpu: Metric<String>,
    pub ram: Metric<String>,
    pub gpu: Metric<String>,
    pub vram: Metric<String>,
    pub gpu_reservation: Metric<String>,
    pub shared_backend: Metric<String>,
    pub active_tasks: Option<usize>,
    pub preprocessing: Option<String>,
    pub preprocessing_tooltip: Option<String>,
    pub(super) preprocessing_source: Option<serde_json::Value>,
    pub(super) idle: bool,
    pub(super) hub_online: bool,
    pub(super) hub_available: bool,
    pub(super) preprocessing_paused: Option<bool>,
    pub(super) restarting: bool,
}

#[derive(Clone, Copy)]
enum TrayActivity {
    Checking,
    Offline,
    OfflineStale,
    Degraded,
    Idle,
    Unknown,
    Working,
    Restarting,
}

impl TrayActivity {
    fn label(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Checking => localized(locale, "Checking", "Ověřuji"),
            Self::Offline => localized(locale, "Offline", "Offline"),
            Self::OfflineStale => {
                localized(locale, "Offline · last known", "Offline · poslední známé")
            }
            Self::Degraded => localized(locale, "Degraded", "Degradovaný"),
            Self::Idle => localized(locale, "Idle", "Klid"),
            Self::Unknown => localized(locale, "Unknown", "Neznámý"),
            Self::Working => localized(locale, "Working", "Pracuje"),
            Self::Restarting => localized(locale, "Restarting", "Restartuje se"),
        }
    }

    fn badge_color(self) -> [u8; 4] {
        match self {
            Self::Checking => [59, 130, 246, 255],
            Self::Offline | Self::OfflineStale => [220, 53, 69, 255],
            Self::Idle => [46, 160, 67, 255],
            Self::Unknown => [128, 128, 128, 255],
            Self::Degraded | Self::Working | Self::Restarting => [245, 166, 35, 255],
        }
    }
}

impl TraySnapshot {
    fn activity(&self) -> TrayActivity {
        if self.restarting {
            TrayActivity::Restarting
        } else if self.status == localized(self.locale, "Checking Hub", "Ověřuji Hub") {
            TrayActivity::Checking
        } else if self.status == localized(self.locale, "Offline · stale", "Offline · zastaralé")
        {
            TrayActivity::OfflineStale
        } else if !self.hub_online {
            TrayActivity::Offline
        } else if !self.hub_available
            || self.status == localized(self.locale, "Degraded", "Degradovaný")
        {
            TrayActivity::Degraded
        } else if self.idle {
            TrayActivity::Idle
        } else if self.active_tasks.is_none()
            || self
                .preprocessing
                .as_deref()
                .is_none_or(|value| value == "N/A")
        {
            TrayActivity::Unknown
        } else {
            TrayActivity::Working
        }
    }

    pub(super) fn mark_restarting(&mut self) {
        self.status = localized(self.locale, "Restarting", "Restartuje se").into();
        self.hub_available = false;
        self.idle = false;
        self.restarting = true;
    }

    pub(super) fn action_enablement(&self) -> [bool; 8] {
        [
            self.hub_available,
            self.hub_available,
            self.hub_available,
            self.hub_available,
            self.hub_available && self.preprocessing_paused == Some(false),
            self.hub_available && self.preprocessing_paused == Some(true),
            !self.restarting,
            self.hub_available,
        ]
    }

    pub(super) fn menu_lines(&self) -> Vec<String> {
        let last_known =
            if self.status == localized(self.locale, "Offline · stale", "Offline · zastaralé") {
                localized(self.locale, " (last known)", " (poslední známé)")
            } else {
                ""
            };
        vec![
            format!("{}: {}", localized(self.locale, "Status", "Stav"), self.status),
            format!("{}{last_known}: {}", localized(self.locale, "Mode", "Režim"), self.mode),
            format!(
                "{}: {}",
                localized(self.locale, "CPU (Hub process tree)", "CPU (strom procesů Hubu)"),
                format_metric(self.cpu.clone(), self.locale)
            ),
            format!(
                "{}: {}",
                localized(self.locale, "RAM (Hub process tree)", "RAM (strom procesů Hubu)"),
                format_metric(self.ram.clone(), self.locale)
            ),
            format!("GPU: {}", format_metric(self.gpu.clone(), self.locale)),
            format!("VRAM: {}", format_metric(self.vram.clone(), self.locale)),
            format!(
                "{}: {}",
                localized(self.locale, "Shared backend", "Sdílený backend"),
                format_metric(self.shared_backend.clone(), self.locale)
            ),
            format!(
                "{}: {}",
                localized(
                    self.locale,
                    "GPU reservation (scheduler state; not usage)",
                    "Rezervace GPU (stav plánovače; ne využití)"
                ),
                format_metric(self.gpu_reservation.clone(), self.locale)
            ),
            localized(
                self.locale,
                "CPU/RAM: Hub process tree; GPU/VRAM: system total, may include shared or external backends",
                "CPU/RAM: strom procesů Hubu; GPU/VRAM: souhrn systému, může zahrnovat sdílené nebo externí backendy",
            )
            .into(),
            format!(
                "{}: {}",
                format!("{}{last_known}", localized(self.locale, "Active tasks", "Aktivní úlohy")),
                self.active_tasks
                    .map_or_else(|| "N/A".into(), |count| count.to_string())
            ),
            format!(
                "{}: {}",
                format!("{}{last_known}", localized(self.locale, "Preprocessing", "Předzpracování")),
                self.preprocessing.as_deref().unwrap_or("N/A")
            ),
        ]
    }

    pub(super) fn menu_summary(&self) -> String {
        let task_count = self
            .active_tasks
            .map_or_else(|| "N/A".into(), |count| count.to_string());
        format!(
            "{} · {}: {} · {}: {}",
            self.activity().label(self.locale),
            localized(self.locale, "Mode", "Režim"),
            self.mode,
            localized(self.locale, "Active tasks", "Aktivní úlohy"),
            task_count
        )
    }

    #[cfg(any(not(target_os = "linux"), test))]
    pub(super) fn tooltip(&self) -> String {
        let mut parts = vec![
            self.activity().label(self.locale).to_owned(),
            compact_tooltip_value(&display_mode(&self.mode, self.locale), 7),
        ];
        let preprocessing = self.preprocessing_tooltip.as_deref().unwrap_or("N/A");
        // Leave room for the task counter, and never split a measurement or its unit.
        if parts.join(" · ").encode_utf16().count() + preprocessing.encode_utf16().count() + 3 <= 90 {
            parts.push(preprocessing.to_owned());
        }
        if let Some(count) = self.active_tasks.filter(|count| *count > 0) {
            parts.push(format!(
                "{} {count}",
                localized(self.locale, "Tasks", "Úlohy")
            ));
        }
        for (label, metric) in [
            ("CPU", &self.cpu),
            ("RAM", &self.ram),
            ("VRAM", &self.vram),
            ("GPU", &self.gpu),
        ] {
            if matches!(metric, Metric::Unavailable) {
                continue;
            }
            let part = format!("{label} {}", format_metric(metric.clone(), self.locale));
            if parts.join(" · ").encode_utf16().count() + part.encode_utf16().count() + 3 <= 120 {
                parts.push(part);
            }
        }
        parts.join(" · ")
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum CloseBehavior {
    HideToTray,
    TrayUnavailable,
    ExitDesktop,
}

pub(super) fn close_behavior(
    tray_available: bool,
    _has_unsaved_drafts: bool,
    allow_close: bool,
) -> CloseBehavior {
    if allow_close {
        CloseBehavior::ExitDesktop
    } else if tray_available {
        CloseBehavior::HideToTray
    } else {
        CloseBehavior::TrayUnavailable
    }
}

pub(super) fn tray_unavailable_close_warning(locale: crate::settings::Locale) -> &'static str {
    localized(
        locale,
        "System tray unavailable. The window stayed open. Use Exit desktop to quit.",
        "Systémová lišta není k dispozici. Okno zůstalo otevřené. K ukončení použijte Ukončit desktop.",
    )
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum TrayCommand {
    Open,
    Resources,
    Tasks,
    Logs,
    Settings,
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
            "settings" => Self::Settings,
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
    latest_snapshot: TraySnapshot,
    locale: crate::settings::Locale,
    worker_locale: Arc<RwLock<crate::settings::Locale>>,
    startup_warning: Option<String>,
    restarting: bool,
    #[cfg(not(target_os = "linux"))]
    _icon: TrayIcon,
    commands: Receiver<TrayCommand>,
    snapshots: Receiver<TraySnapshot>,
    #[cfg(not(target_os = "linux"))]
    status_items: Vec<MenuItem>,
    #[cfg(not(target_os = "linux"))]
    action_items: Vec<MenuItem>,
    #[cfg(target_os = "linux")]
    status_updates: Sender<TrayStatusUpdate>,
    refresh_status: mpsc::SyncSender<()>,
}

#[cfg(target_os = "linux")]
enum TrayStatusUpdate {
    Snapshot(TraySnapshot),
    Locale(crate::settings::Locale),
}

pub(super) fn set_shared_locale(
    shared_locale: &RwLock<crate::settings::Locale>,
    locale: crate::settings::Locale,
) {
    *shared_locale
        .write()
        .unwrap_or_else(std::sync::PoisonError::into_inner) = locale;
}

pub(super) fn shared_locale(
    shared_locale: &RwLock<crate::settings::Locale>,
) -> crate::settings::Locale {
    *shared_locale
        .read()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

fn tray_status_worker_warning(locale: crate::settings::Locale) -> String {
    localized(
        locale,
        "Tray status updates are unavailable because the status worker could not start.",
        "Aktualizace stavu na liště nejsou dostupné, protože se nepodařilo spustit pracovní vlákno.",
    )
    .into()
}

pub(super) fn status_worker_startup_warning<T>(
    result: Result<T, std::io::Error>,
    locale: crate::settings::Locale,
) -> Option<String> {
    result.err().map(|_| tray_status_worker_warning(locale))
}

pub(super) fn relocalize_snapshot(
    snapshot: &TraySnapshot,
    locale: crate::settings::Locale,
) -> TraySnapshot {
    let mut localized_snapshot = snapshot.clone();
    let previous_locale = localized_snapshot.locale;
    for (english, czech) in [
        ("Checking Hub", "Ověřuji Hub"),
        ("Offline", "Offline"),
        ("Offline · stale", "Offline · zastaralé"),
        ("Degraded", "Degradovaný"),
        ("Connected", "Připojeno"),
        ("Restarting", "Restartuje se"),
    ] {
        if localized_snapshot.status == localized(previous_locale, english, czech) {
            localized_snapshot.status = localized(locale, english, czech).into();
            break;
        }
    }
    for (english, czech) in [
        ("Active", "Aktivní"),
        ("Gaming", "Hraní"),
        ("Maintenance", "Údržba"),
        ("Preprocessing", "Indexování"),
        ("unknown", "neznámý"),
    ] {
        if localized_snapshot.mode == localized(previous_locale, english, czech) {
            localized_snapshot.mode = localized(locale, english, czech).into();
            break;
        }
    }
    if previous_locale != locale {
        for (metric, (english, czech)) in [
            (&mut localized_snapshot.gpu, SYSTEM_WIDE),
            (&mut localized_snapshot.vram, SYSTEM_WIDE),
            (&mut localized_snapshot.gpu_reservation, MANUAL_INTERVENTION),
            (
                &mut localized_snapshot.shared_backend,
                INCLUDED_IN_HUB_TOTALS,
            ),
        ] {
            let value = match metric {
                Metric::Current(value) | Metric::Stale { value, .. } => value,
                Metric::Unavailable => continue,
            };
            if let Some(prefix) = value.strip_suffix(localized(previous_locale, english, czech)) {
                *value = format!("{prefix}{}", localized(locale, english, czech));
            }
        }
    }
    if let Some(source) = &localized_snapshot.preprocessing_source {
        let (summary, tooltip, _, _) = preprocessing_summary(source, locale);
        localized_snapshot.preprocessing = Some(summary);
        localized_snapshot.preprocessing_tooltip = Some(tooltip);
    }
    localized_snapshot.locale = locale;
    localized_snapshot
}

#[cfg(test)]
mod snapshot_locale_tests {
    use super::{initial_snapshot, relocalize_snapshot, snapshot_from_value, TrayActivity};
    use crate::settings::Locale;
    use serde_json::json;

    #[test]
    fn unavailable_preprocessing_never_claims_zero_projects_or_idle() {
        for (dependency, preprocessing) in [
            (json!({"degraded": true}), json!({"success": false, "projects": [], "paused": false})),
            (json!({"stale": true}), json!({"success": true, "projects": [], "paused": false})),
            (json!({}), json!({"success": false, "projects": [], "paused": false})),
            (json!({"degraded": false}), json!({"success": true, "stale": true, "projects": [], "paused": false})),
            (json!({"degraded": false}), json!({"success": true, "degraded": true, "projects": [], "paused": false})),
        ] {
            let value = json!({"status": {
                "success": true, "hub_online": true, "active_tasks_count": 0,
                "mode": "active", "preprocessing": preprocessing,
                "dependency_status": {"preprocessing.status": dependency},
            }});
            let snapshot = snapshot_from_value(&value, Locale::English);
            assert!(snapshot.hub_online && snapshot.hub_available);
            assert_eq!(snapshot.active_tasks, Some(0));
            assert_eq!(snapshot.preprocessing.as_deref(), Some("N/A"));
            assert_eq!(snapshot.preprocessing_tooltip.as_deref(), Some("N/A"));
            assert!(snapshot.preprocessing_source.is_none());
            assert!(!snapshot.idle);
            assert!(matches!(snapshot.activity(), TrayActivity::Unknown));
            // The unavailable display is independent of existing action
            // readiness; this patch does not change action admission.
            assert_eq!(snapshot.preprocessing_paused, Some(false));
            assert!(snapshot.action_enablement()[0]);
            let translated = relocalize_snapshot(&snapshot, Locale::Czech);
            assert_eq!(translated.preprocessing.as_deref(), Some("N/A"));
            assert!(translated.preprocessing_source.is_none());
        }
    }

    #[test]
    fn globally_paused_unknown_project_never_claims_idle() {
        for (project, idle) in [
            // Global pause and per-project lifecycle are independent observations.
            (json!({"status":"unavailable","root_available":null,"paused":false,"waiting":false}), false),
            (json!({"status":"missing","root_available":false,"paused":false,"waiting":false}), false),
            (json!({"status":"stale","root_available":true,"paused":false,"waiting":false}), false),
            (json!({"status":"future_backend_state","paused":false}), false),
            (json!({"status":"waiting","paused":false,"waiting":true}), true),
            (json!({"status":"queued","paused":false,"waiting":true}), true),
            (json!({"status":"paused","paused":true}), true),
            (json!({"status":"complete","root_available":true,"paused":false}), true),
            (json!({"status":"running","root_available":true,"paused":false}), false),
        ] {
            let value = json!({"status": {
                "success": true, "hub_online": true, "degraded": false,
                "active_tasks_count": 0, "mode": "active",
                "preprocessing": {"success": true, "paused": true, "projects": [project]},
                "dependency_status": {"preprocessing.status": {"degraded": false}},
            }});
            let snapshot = snapshot_from_value(&value, Locale::English);
            assert_eq!(snapshot.idle, idle);
            assert_eq!(snapshot.active_tasks, Some(0));
            assert_eq!(snapshot.preprocessing_paused, Some(true));
            assert!(snapshot.preprocessing_source.is_some());
            assert!(snapshot.preprocessing.as_deref().unwrap().starts_with("Projects: 1"));
            assert_eq!(snapshot.action_enablement(), [true, true, true, true, false, true, true, true]);
            // Retain the existing non-idle classification for a known inventory.
            assert!(if idle {
                matches!(snapshot.activity(), TrayActivity::Idle)
            } else {
                matches!(snapshot.activity(), TrayActivity::Working)
            });
            let translated = relocalize_snapshot(&snapshot, Locale::Czech);
            assert_eq!(translated.idle, idle);
            assert!(translated.preprocessing.as_deref().unwrap().starts_with("Projekty: 1"));
            assert_eq!(translated.action_enablement(), snapshot.action_enablement());
        }
        let empty = snapshot_from_value(
            &json!({"status":{"success":true,"hub_online":true,"active_tasks_count":0,
                "preprocessing":{"success":true,"paused":true,"projects":[]}}}),
            Locale::English,
        );
        assert!(empty.idle);
        assert!(matches!(empty.activity(), TrayActivity::Idle));
    }

    #[test]
    fn actual_empty_fresh_inventory_still_reports_zero_and_idle() {
        for cached in [false, true] {
            let value = json!({"status": {
                "success": true, "hub_online": true, "active_tasks_count": 0,
                "snapshot_cached": cached, "mode": "active",
                "preprocessing": {"success": true, "projects": [], "paused": false},
                "dependency_status": {"preprocessing.status": {"degraded": false}},
            }});
            let snapshot = snapshot_from_value(&value, Locale::English);
            assert_eq!(snapshot.active_tasks, Some(0));
            assert!(snapshot.preprocessing.as_deref().unwrap().starts_with("Projects: 0"));
            assert!(snapshot.preprocessing_source.is_some());
            assert!(snapshot.idle);
            assert!(matches!(snapshot.activity(), TrayActivity::Idle));
        }
    }

    #[test]
    fn stale_whole_overview_does_not_display_last_task_count_as_current() {
        for degraded in [false, true] {
            let value = json!({"status": {
                "success": true, "hub_online": true, "degraded": degraded,
                "snapshot_stale": true, "active_tasks_count": 0,
                "preprocessing": {"success": true, "projects": [], "paused": false},
            }});
            let snapshot = snapshot_from_value(&value, Locale::English);
            assert!(snapshot.hub_online);
            assert_eq!(snapshot.hub_available, !degraded);
            assert_eq!(snapshot.active_tasks, None);
            assert_eq!(snapshot.preprocessing.as_deref(), Some("N/A"));
            assert!(snapshot.preprocessing_source.is_none());
            assert!(!snapshot.idle);
            if degraded {
                assert!(matches!(snapshot.activity(), TrayActivity::Degraded));
            } else {
                assert!(matches!(snapshot.activity(), TrayActivity::Unknown));
            }
        }
    }

    #[test]
    fn tray_reads_current_producers_nested_task_count() {
        let mut value = json!({"status": {
            "success": true, "hub_online": true,
            "agent_state": {"enabled": true, "status": "healthy", "active_tasks_count": 0},
            "preprocessing": {"success": true, "projects": [], "paused": false},
            "dependency_status": {
                "agent_state": {"degraded": false},
                "preprocessing.status": {"degraded": false},
            },
        }});
        for cached in [false, true] {
            value["status"]["snapshot_cached"] = json!(cached);
            let fresh = snapshot_from_value(&value, Locale::English);
            assert_eq!(fresh.active_tasks, Some(0));
            assert!(fresh.idle);
            assert!(matches!(fresh.activity(), TrayActivity::Idle));
            assert!(fresh.tooltip().contains("0 projects"));
        }

        value["status"]["agent_state"]["active_tasks_count"] = json!(2);
        let working = snapshot_from_value(&value, Locale::English);
        assert_eq!(working.active_tasks, Some(2));
        assert!(!working.idle);
        assert!(matches!(working.activity(), TrayActivity::Working));
        assert!(working.tooltip().contains("Tasks 2"));

        value["status"]["agent_state"]["active_tasks_count"] = json!(0);
        value["status"]["preprocessing"]["success"] = json!(false);
        value["status"]["dependency_status"]["preprocessing.status"]["degraded"] = json!(true);
        let failed_prep = snapshot_from_value(&value, Locale::English);
        assert_eq!(failed_prep.active_tasks, Some(0));
        assert_eq!(failed_prep.preprocessing.as_deref(), Some("N/A"));
        assert!(!failed_prep.idle);
        assert!(matches!(failed_prep.activity(), TrayActivity::Unknown));
        assert!(failed_prep.tooltip().contains("N/A"));
    }

    #[test]
    fn unavailable_nested_task_count_never_falls_back_to_legacy_zero() {
        for (agent_state, dependency) in [
            (json!({"enabled": true, "active_tasks_count": 0}), json!({"stale": true})),
            (json!({"enabled": true, "active_tasks_count": 0}), json!({"degraded": true})),
            (json!({"enabled": false}), json!({"degraded": false})),
            (json!({"enabled": true, "active_tasks_count": null}), json!({"degraded": false})),
        ] {
            let value = json!({"status": {
                "success": true, "hub_online": true, "active_tasks_count": 0,
                "agent_state": agent_state,
                "preprocessing": {"success": true, "projects": [], "paused": false},
                "dependency_status": {"agent_state": dependency},
            }});
            let snapshot = snapshot_from_value(&value, Locale::English);
            assert_eq!(snapshot.active_tasks, None);
            assert!(!snapshot.idle);
            assert!(matches!(snapshot.activity(), TrayActivity::Unknown));
        }
    }

    #[test]
    fn queued_snapshot_uses_current_locale_in_both_directions() {
        for (queued_locale, current_locale, status, mode) in [
            (Locale::English, Locale::Czech, "Ověřuji Hub", "neznámý"),
            (Locale::Czech, Locale::English, "Checking Hub", "unknown"),
        ] {
            let queued = initial_snapshot(queued_locale);
            let visible = relocalize_snapshot(&queued, current_locale);

            assert_eq!(visible.locale, current_locale);
            assert_eq!(visible.status, status);
            assert_eq!(visible.mode, mode);
        }
    }
}

impl Runtime {
    pub(super) fn new(
        ctx: &egui::Context,
        locale: crate::settings::Locale,
        install: crate::transport::Install,
    ) -> Result<Self, String> {
        let (sender, commands) = mpsc::channel();
        let (snapshot_sender, snapshots) = mpsc::channel();
        let (refresh_status, refresh_receiver) = mpsc::sync_channel(1);
        let worker_locale = Arc::new(RwLock::new(locale));

        #[cfg(not(target_os = "linux"))]
        let (icon, status_items, action_items) = {
            let initial = initial_snapshot(locale);
            let (menu, status_items, action_items) = build_menu(locale, &initial)?;
            let icon = TrayIconBuilder::new()
                .with_menu(Box::new(menu))
                // The Windows popup on button-down consumes the release used to open the window.
                .with_menu_on_left_click(!cfg!(target_os = "windows"))
                .with_icon(app_icon(&initial)?)
                .with_tooltip(initial.tooltip())
                .build()
                .map_err(|error| error.to_string())?;
            install_event_handlers(ctx.clone(), sender.clone());
            (icon, status_items, action_items)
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
                        let (menu, status_items, action_items) = build_menu(locale, &initial)?;
                        let icon = TrayIconBuilder::new()
                            .with_menu(Box::new(menu))
                            .with_icon(app_icon(&initial)?)
                            .build()
                            .map_err(|error| error.to_string())?;
                        let status_icon = icon.clone();
                        let mut current_snapshot = initial;
                        install_event_handlers(tray_ctx, sender);
                        let mut status_items = status_items;
                        let mut action_items = action_items;
                        gtk::glib::timeout_add_local(Duration::from_secs(1), move || {
                            loop {
                                match status_receiver.try_recv() {
                                    Ok(TrayStatusUpdate::Snapshot(snapshot)) => {
                                        current_snapshot = snapshot.clone();
                                        update_status_items(
                                            &status_items,
                                            &action_items,
                                            &snapshot,
                                        );
                                        if let Ok(updated_icon) = app_icon(&snapshot) {
                                            let _ = status_icon.set_icon(Some(updated_icon));
                                        }
                                    }
                                    Ok(TrayStatusUpdate::Locale(locale)) => {
                                        let (menu, new_status_items, new_action_items) =
                                            match build_menu(locale, &current_snapshot) {
                                                Ok(menu) => menu,
                                                Err(_) => continue,
                                            };
                                        status_icon.set_menu(Some(Box::new(menu)));
                                        status_items = new_status_items;
                                        action_items = new_action_items;
                                        update_status_items(
                                            &status_items,
                                            &action_items,
                                            &current_snapshot,
                                        );
                                    }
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
        let status_worker_locale = worker_locale.clone();
        let mut previous: Option<(TraySnapshot, std::time::Instant)> = None;
        let status_worker_result = thread::Builder::new()
            .name("local-ai-hub-tray-status".into())
            .spawn(move || loop {
                let result = install.call(
                    &super::request("tray_snapshot", serde_json::json!({})),
                    |_| {},
                );
                let locale = shared_locale(&status_worker_locale);
                let now = std::time::Instant::now();
                let snapshot = match result {
                    Ok(value) => {
                        let current = snapshot_from_value(&value, locale);
                        if current.hub_online {
                            previous = Some((current.clone(), now));
                            current
                        } else {
                            previous
                                .as_ref()
                                .map(|(previous_snapshot, sampled_at)| {
                                    stale_snapshot(
                                        previous_snapshot,
                                        now.duration_since(*sampled_at),
                                    )
                                })
                                .unwrap_or(current)
                        }
                    }
                    Err(_) => previous
                        .as_ref()
                        .map(|(previous_snapshot, sampled_at)| {
                            stale_snapshot(previous_snapshot, now.duration_since(*sampled_at))
                        })
                        .unwrap_or_else(|| unavailable_snapshot(locale)),
                };
                let idle = snapshot.idle;
                if snapshot_sender.send(snapshot).is_err() {
                    break;
                }
                snapshot_ctx.request_repaint();
                let interval = Duration::from_secs(if idle { 60 } else { 30 });
                if !wait_for_refresh_or_poll(&refresh_receiver, interval) {
                    break;
                }
            });
        let startup_warning = status_worker_startup_warning(status_worker_result, locale);

        let runtime = Self {
            latest_snapshot: if startup_warning.is_some() {
                unavailable_snapshot(locale)
            } else {
                initial_snapshot(locale)
            },
            locale,
            worker_locale,
            startup_warning,
            restarting: false,
            #[cfg(not(target_os = "linux"))]
            _icon: icon,
            commands,
            snapshots,
            #[cfg(not(target_os = "linux"))]
            status_items,
            #[cfg(not(target_os = "linux"))]
            action_items,
            #[cfg(target_os = "linux")]
            status_updates,
            refresh_status,
        };
        runtime.render_snapshot();
        Ok(runtime)
    }
    pub(super) fn drain_commands(&self) -> impl Iterator<Item = TrayCommand> + '_ {
        self.commands.try_iter()
    }

    pub(super) fn request_refresh(&self) {
        let _ = self.refresh_status.try_send(());
    }

    pub(super) fn startup_warning(&self) -> Option<&str> {
        self.startup_warning.as_deref()
    }

    pub(super) fn set_locale(&mut self, locale: crate::settings::Locale) -> Result<(), String> {
        if self.locale == locale {
            return Ok(());
        }

        let snapshot = relocalize_snapshot(&self.latest_snapshot, locale);
        #[cfg(not(target_os = "linux"))]
        {
            let (menu, status_items, action_items) = build_menu(locale, &snapshot)?;
            self._icon.set_menu(Some(Box::new(menu)));
            self.status_items = status_items;
            self.action_items = action_items;
        }
        #[cfg(target_os = "linux")]
        self.status_updates
            .send(TrayStatusUpdate::Locale(locale))
            .map_err(|error| error.to_string())?;

        self.locale = locale;
        self.latest_snapshot = snapshot;
        set_shared_locale(&self.worker_locale, locale);
        self.render_snapshot();
        self.request_refresh();
        Ok(())
    }

    pub(super) fn drain_snapshots(&self) -> impl Iterator<Item = TraySnapshot> + '_ {
        self.snapshots.try_iter()
    }

    pub(super) fn update(&mut self, snapshot: &TraySnapshot) {
        self.latest_snapshot = relocalize_snapshot(snapshot, self.locale);
        self.render_snapshot();
    }

    pub(super) fn set_restarting(&mut self, restarting: bool) {
        if self.restarting == restarting {
            return;
        }
        self.restarting = restarting;
        self.render_snapshot();
    }

    fn render_snapshot(&self) {
        let snapshot = snapshot_for_display(&self.latest_snapshot, self.restarting);
        #[cfg(target_os = "linux")]
        let _ = self
            .status_updates
            .send(TrayStatusUpdate::Snapshot(snapshot));
        #[cfg(not(target_os = "linux"))]
        update_status_items(&self.status_items, &self.action_items, &snapshot);
        #[cfg(not(target_os = "linux"))]
        let _ = self._icon.set_tooltip(Some(snapshot.tooltip()));
        #[cfg(not(target_os = "linux"))]
        if let Ok(icon) = app_icon(&snapshot) {
            let _ = self._icon.set_icon(Some(icon));
        }
    }
}

pub(super) fn wait_for_refresh_or_poll(receiver: &Receiver<()>, interval: Duration) -> bool {
    match receiver.recv_timeout(interval) {
        Ok(()) => {
            while receiver.try_recv().is_ok() {}
            true
        }
        Err(mpsc::RecvTimeoutError::Timeout) => true,
        Err(mpsc::RecvTimeoutError::Disconnected) => false,
    }
}

pub(super) fn should_refresh_after_action(
    operation_key: &str,
    result: &Result<serde_json::Value, String>,
) -> bool {
    (operation_key.starts_with("mutation:mode:")
        || operation_key.starts_with("mutation:preprocessing:"))
        && matches!(result, Ok(value) if value["success"] == true)
}

fn initial_snapshot(locale: crate::settings::Locale) -> TraySnapshot {
    TraySnapshot {
        locale,
        status: localized(locale, "Checking Hub", "Ověřuji Hub").into(),
        mode: localized(locale, "unknown", "neznámý").into(),
        cpu: Metric::Unavailable,
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        gpu_reservation: Metric::Unavailable,
        shared_backend: Metric::Unavailable,
        active_tasks: None,
        preprocessing: Some("N/A".into()),
        preprocessing_tooltip: Some("N/A".into()),
        preprocessing_source: None,
        idle: false,
        hub_online: false,
        hub_available: false,
        preprocessing_paused: None,
        restarting: false,
    }
}

pub(super) fn snapshot_for_display(snapshot: &TraySnapshot, restarting: bool) -> TraySnapshot {
    let mut visible = snapshot.clone();
    if restarting {
        visible.mark_restarting();
    }
    visible
}

fn build_menu(
    locale: crate::settings::Locale,
    initial: &TraySnapshot,
) -> Result<(Menu, Vec<MenuItem>, Vec<MenuItem>), String> {
    let menu = Menu::new();
    let summary = MenuItem::with_id("status-summary", initial.menu_summary(), false, None);
    menu.append(&summary).map_err(|error| error.to_string())?;
    let open = menu_item(
        "open",
        localized(locale, "Open Local AI Hub", "Otevřít Local AI Hub"),
    );
    menu.append(&open).map_err(|error| error.to_string())?;
    let details = Submenu::new(localized(locale, "Hub status", "Stav Hubu"), true);
    let detail_items: Vec<_> = initial
        .menu_lines()
        .iter()
        .enumerate()
        .map(|(index, line)| MenuItem::with_id(format!("status-{index}"), line, false, None))
        .collect();
    for item in &detail_items {
        details.append(item).map_err(|error| error.to_string())?;
    }
    menu.append(&details).map_err(|error| error.to_string())?;
    let mut status_items = vec![summary];
    status_items.extend(detail_items);
    let resources = menu_item(
        "resources",
        localized(locale, "Open resources", "Otevřít zdroje"),
    );
    let tasks = menu_item("tasks", localized(locale, "Open tasks", "Otevřít úlohy"));
    let logs = menu_item("logs", localized(locale, "Open logs", "Otevřít logy"));
    let settings = menu_item("settings", localized(locale, "Settings", "Nastavení"));
    let mut action_items = Vec::with_capacity(8);
    let modes = Submenu::new(localized(locale, "Mode", "Režim"), true);
    for (id, label) in [
        ("mode-active", localized(locale, "Active", "Aktivní")),
        ("mode-gaming", localized(locale, "Gaming", "Hraní")),
        (
            "mode-maintenance",
            localized(locale, "Maintenance", "Údržba"),
        ),
        (
            "mode-preprocessing",
            localized(locale, "Preprocessing", "Indexování"),
        ),
    ] {
        let item = menu_item_enabled(id, label, false);
        modes.append(&item).map_err(|error| error.to_string())?;
        action_items.push(item);
    }
    menu.append(&modes).map_err(|error| error.to_string())?;
    let preprocessing = Submenu::new(localized(locale, "Preprocessing", "Předzpracování"), true);
    let pause = menu_item_enabled(
        "preprocessing-pause",
        localized(locale, "Pause all", "Pozastavit vše"),
        false,
    );
    let resume = menu_item_enabled(
        "preprocessing-resume",
        localized(locale, "Resume all", "Pokračovat v indexování"),
        false,
    );
    preprocessing
        .append(&pause)
        .map_err(|error| error.to_string())?;
    preprocessing
        .append(&resume)
        .map_err(|error| error.to_string())?;
    action_items.extend([pause, resume]);
    menu.append(&preprocessing)
        .map_err(|error| error.to_string())?;
    let open_menu = Submenu::with_items(
        localized(locale, "More views…", "Další pohledy…"),
        true,
        &[&resources, &tasks, &logs, &settings],
    )
    .map_err(|error| error.to_string())?;
    menu.append(&open_menu).map_err(|error| error.to_string())?;
    let hub_controls = Submenu::new(localized(locale, "Hub controls…", "Ovládání Hubu…"), true);
    let restart = menu_item_enabled(
        "hub-restart",
        localized(locale, "Restart Hub…", "Restartovat Hub…"),
        !initial.restarting,
    );
    let stop = menu_item_enabled(
        "hub-stop",
        localized(locale, "Stop Hub…", "Zastavit Hub…"),
        false,
    );
    hub_controls
        .append(&restart)
        .map_err(|error| error.to_string())?;
    action_items.push(restart);
    hub_controls
        .append(&stop)
        .map_err(|error| error.to_string())?;
    action_items.push(stop);
    menu.append(&hub_controls)
        .map_err(|error| error.to_string())?;
    menu.append(&PredefinedMenuItem::separator())
        .map_err(|error| error.to_string())?;
    let exit = menu_item(
        "desktop-exit",
        localized(
            locale,
            "Exit desktop (keep Hub running)",
            "Ukončit desktop (ponechat Hub spuštěný)",
        ),
    );
    menu.append(&exit).map_err(|error| error.to_string())?;
    Ok((menu, status_items, action_items))
}

fn update_status_items(
    status_items: &[MenuItem],
    action_items: &[MenuItem],
    snapshot: &TraySnapshot,
) {
    if let Some(summary) = status_items.first() {
        summary.set_text(snapshot.menu_summary());
    }
    for (item, line) in status_items.iter().skip(1).zip(snapshot.menu_lines()) {
        item.set_text(line);
    }
    for (item, enabled) in action_items.iter().zip(snapshot.action_enablement()) {
        item.set_enabled(enabled);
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

fn preprocessing_summary(
    value: &serde_json::Value,
    locale: crate::settings::Locale,
) -> (String, String, bool, bool) {
    let Some(projects) = value["projects"].as_array() else {
        return ("N/A".into(), "N/A".into(), false, false);
    };
    let mut active = 0;
    let mut waiting = 0;
    let mut paused = 0;
    let mut complete = 0;
    let mut errors = 0;
    let mut unknown = 0;
    for project in projects {
        match crate::records::project_state(project) {
            "paused" => paused += 1,
            "waiting" | "queued" => waiting += 1,
            "running" => active += 1,
            "ready" => complete += 1,
            "error" => errors += 1,
            _ => unknown += 1,
        }
    }
    let globally_paused = value["paused"] == true;
    let state = if globally_paused && active > 0 {
        localized(locale, "pausing", "pozastavuje se")
    } else if globally_paused {
        localized(locale, "paused", "pozastaveno")
    } else if active > 0 {
        localized(locale, "active", "aktivní")
    } else if waiting > 0 {
        localized(locale, "waiting", "čeká")
    } else if paused > 0 {
        localized(locale, "paused", "pozastaveno")
    } else if errors > 0 {
        localized(locale, "error", "chyba")
    } else if unknown > 0 {
        localized(locale, "unknown", "neznámý")
    } else {
        localized(locale, "idle", "nečinné")
    };
    let mut compact = vec![format!(
        "{} {}",
        projects.len(),
        if projects.len() == 1 {
            localized(locale, "project", "projekt")
        } else {
            localized(locale, "projects", "projektů")
        }
    )];
    if errors > 0 {
        compact.push(format!(
            "{} {}",
            errors,
            if errors == 1 {
                localized(locale, "error", "chyba")
            } else {
                localized(locale, "errors", "chyb")
            }
        ));
    }
    if active > 0 {
        compact.push(format!(
            "{} {}",
            active,
            localized(locale, "active", "běží")
        ));
    }
    if waiting > 0 {
        compact.push(format!(
            "{} {}",
            waiting,
            localized(locale, "queued", "čeká")
        ));
    }
    if paused > 0 || globally_paused {
        compact.push(localized(locale, "paused", "pozastaveno").into());
    }
    let compact = compact.join(", ");
    let mut summary = format!(
        "{}: {} · {} · {} {} · {} {} · {} {} · {} {} · {} {}",
        localized(locale, "Projects", "Projekty"),
        projects.len(),
        state,
        active,
        localized(locale, "active", "aktivní"),
        waiting,
        localized(locale, "waiting", "čeká"),
        paused,
        localized(locale, "paused", "pozastaveno"),
        complete,
        localized(locale, "complete", "dokončeno"),
        errors,
        localized(locale, "errors", "chyb"),
    );
    let current = projects
        .iter()
        .find(|project| crate::records::project_state(project) == "running");
    let waiting_project = projects
        .iter()
        .find(|project| matches!(crate::records::project_state(project), "queued" | "waiting"));
    if let Some(project) = current.or(waiting_project) {
        let name = project["project"].as_str().unwrap_or("Project");
        let phase = project["phase"]
            .as_str()
            .filter(|value| !value.is_empty())
            .map(|value| format!(" · {value}"))
            .unwrap_or_default();
        let progress = project["overall_progress_pct"]
            .as_f64()
            .filter(|value| (0.0..=100.0).contains(value))
            .map(|value| format!(" · {value:.0}%"))
            .unwrap_or_default();
        let detail = if current.is_some() {
            project["active_detail"].as_str()
        } else {
            project["waiting_reason"].as_str()
        }
        .filter(|value| !value.is_empty())
        .map(|value| format!(" · {value}"))
        .unwrap_or_default();
        summary.push_str(&format!(" · {name}{phase}{progress}{detail}"));
    }
    // Global pause suppresses known queued work, not uncertainty about a project.
    let idle = errors == 0 && active == 0 && unknown == 0 && (globally_paused || waiting == 0);
    (summary, compact, idle, errors > 0)
}

pub(super) fn snapshot_from_value(
    value: &serde_json::Value,
    locale: crate::settings::Locale,
) -> TraySnapshot {
    let status = &value["status"];
    let resources = &value["resources"];
    let gpu_telemetry = &value["gpu"];
    // The Overview transport preserves a reachable Hub's typed degraded
    // aggregate even when success is false. Liveness is not action readiness.
    let outcome_known = status["outcome_unknown"].is_null() || status["outcome_unknown"] == false;
    let status_success = status["success"] == true && outcome_known;
    let degraded_receipt = status["success"] == false
        && status["hub_online"] == true
        && status["degraded"] == true
        && status["dependency_status"].is_object()
        && outcome_known;
    let online = match status["hub_online"].as_bool() {
        Some(true) => status_success || degraded_receipt,
        Some(false) => false,
        None => status.get("hub_online").is_none() && status_success,
    };
    let status_fields_available = online && status_success;
    let healthy = status_fields_available && status["degraded"] != true;
    let preprocessing_paused = if status_fields_available {
        status["preprocessing"]["paused"].as_bool()
    } else {
        None
    };
    let cpu = resources["cpu_percent"].as_f64();
    let memory = resources["memory_bytes"].as_u64();
    let memory_basis = match resources["memory_basis"].as_str() {
        Some("proportional") => "PSS",
        Some("unique") => "USS",
        _ => "N/A",
    };
    let gpu_available =
        gpu_telemetry["available"] == true && gpu_telemetry["telemetry_stale"] != true;
    let system_wide = localized(locale, SYSTEM_WIDE.0, SYSTEM_WIDE.1);
    let gpu = (if gpu_available {
        gpu_telemetry["gpu_utilization_pct"]
            .as_f64()
            .or_else(|| gpu_telemetry["igpu_utilization_pct"].as_f64())
    } else {
        None
    })
    .filter(|value| (0.0..=100.0).contains(value))
    .map(|value| Metric::Current(format!("{value:.1}%{system_wide}")))
    .unwrap_or(Metric::Unavailable);
    let vram = if gpu_available && super::summary::dedicated_memory_sample_allowed(
        gpu_telemetry["integrated"] == true,
        gpu_telemetry["shared_memory"] == true,
        gpu_telemetry.get("reported_adapter_memory_mb").is_some(),
        gpu_telemetry["live_metrics"].as_bool(),
    ) {
        match (
            gpu_telemetry["vram_used_mb"].as_f64(),
            gpu_telemetry["vram_total_mb"].as_f64(),
        ) {
            (Some(used), Some(total)) if total > 0.0 && 0.0 <= used && used <= total => {
                Metric::Current(format!("{used:.0}/{total:.0} MiB{system_wide}"))
            }
            _ => Metric::Unavailable,
        }
    } else {
        Metric::Unavailable
    };
    let reservation = &gpu_telemetry["gpu_reservation"];
    let gpu_reservation = if reservation["success"] == true {
        let state = reservation["state"].as_str().unwrap_or("unknown");
        let state = if reservation["manual_intervention_required"] == true {
            format!(
                "{state}{}",
                localized(locale, MANUAL_INTERVENTION.0, MANUAL_INTERVENTION.1)
            )
        } else {
            state.to_owned()
        };
        Metric::Current(state)
    } else {
        Metric::Unavailable
    };
    let shared_backend = match resources["shared_backend_state"].as_str() {
        Some("included") => Metric::Current(
            localized(locale, INCLUDED_IN_HUB_TOTALS.0, INCLUDED_IN_HUB_TOTALS.1).into(),
        ),
        Some("separate") => {
            let cpu = resources["shared_backend_cpu_percent"]
                .as_f64()
                .filter(|value| *value >= 0.0)
                .map_or_else(|| "CPU N/A".into(), |value| format!("CPU {value:.1}%"));
            let memory_basis = match resources["shared_backend_memory_basis"].as_str() {
                Some("proportional") => "PSS",
                Some("unique") => "USS",
                _ => "N/A",
            };
            let memory = resources["shared_backend_memory_bytes"]
                .as_u64()
                .map_or_else(
                    || "RAM N/A".into(),
                    |value| format!("RAM {:.0} MiB ({memory_basis})", value as f64 / 1_048_576.0),
                );
            Metric::Current(format!("{cpu}, {memory}"))
        }
        _ => Metric::Unavailable,
    };
    // A cached-but-stale Overview cannot establish current work counts.
    let status_values_current = status_fields_available && status["snapshot_stale"] != true;
    let active_tasks = if status_values_current {
        // Current live/status publishes task counts within agent_state.
        // Fall back to the older top-level shape only when that receipt is absent;
        // an explicitly unavailable or stale nested receipt is not a zero count.
        let count = if let Some(agent_state) = status.get("agent_state") {
            let dependency = &status["dependency_status"]["agent_state"];
            if agent_state["enabled"] == true
                && dependency["stale"] != true
                && dependency["degraded"] != true
            {
                agent_state["active_tasks_count"].as_u64()
            } else {
                None
            }
        } else {
            status["active_tasks_count"].as_u64()
        };
        count.and_then(|value| usize::try_from(value).ok())
    } else {
        None
    };
    // Preprocessing is an optional dependency: a healthy Hub can return a
    // failed probe's empty fallback. It must not be presented as zero projects
    // or an idle worker, nor resurrected by a locale change.
    let preprocessing_current = status_values_current
        && !crate::records::preprocessing_status_stale(status)
        // Current producer also marks the nested receipt before public
        // projection can compact dependency diagnostics.
        && status["preprocessing"]["stale"] != true
        && status["preprocessing"]["degraded"] != true
        && status["preprocessing"]["success"] != false;
    let (preprocessing, preprocessing_tooltip, preprocessing_idle, preprocessing_error) = if preprocessing_current
    {
        preprocessing_summary(&status["preprocessing"], locale)
    } else {
        ("N/A".into(), "N/A".into(), false, false)
    };
    let idle = healthy && active_tasks == Some(0) && preprocessing_idle;
    TraySnapshot {
        locale,
        status: if !online {
            localized(locale, "Offline", "Offline")
        } else if status["degraded"] == true || preprocessing_error {
            localized(locale, "Degraded", "Degradovaný")
        } else {
            localized(locale, "Connected", "Připojeno")
        }
        .into(),
        mode: display_mode(
            if status_fields_available {
                status["mode"].as_str().unwrap_or("unknown")
            } else {
                "unknown"
            },
            locale,
        ),
        cpu: cpu
            .map(|value| Metric::Current(format!("{value:.1}%")))
            .unwrap_or(Metric::Unavailable),
        ram: memory
            .map(|value| {
                Metric::Current(format!(
                    "{:.0} MiB ({memory_basis})",
                    value as f64 / 1_048_576.0
                ))
            })
            .unwrap_or(Metric::Unavailable),
        gpu,
        vram,
        gpu_reservation,
        shared_backend,
        active_tasks,
        preprocessing: Some(preprocessing),
        preprocessing_tooltip: Some(preprocessing_tooltip),
        preprocessing_source: preprocessing_current.then(|| status["preprocessing"].clone()),
        idle,
        hub_online: online,
        hub_available: healthy,
        preprocessing_paused,
        restarting: false,
    }
}

pub(super) fn unavailable_snapshot(locale: crate::settings::Locale) -> TraySnapshot {
    TraySnapshot {
        locale,
        status: localized(locale, "Offline", "Offline").into(),
        mode: display_mode("unknown", locale),
        cpu: Metric::Unavailable,
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        gpu_reservation: Metric::Unavailable,
        shared_backend: Metric::Unavailable,
        active_tasks: None,
        preprocessing: Some("N/A".into()),
        preprocessing_tooltip: Some("N/A".into()),
        preprocessing_source: None,
        idle: false,
        hub_online: false,
        hub_available: false,
        preprocessing_paused: None,
        restarting: false,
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
        locale: snapshot.locale,
        status: localized(snapshot.locale, "Offline · stale", "Offline · zastaralé").into(),
        mode: snapshot.mode.clone(),
        cpu: stale(&snapshot.cpu),
        ram: stale(&snapshot.ram),
        gpu: stale(&snapshot.gpu),
        vram: stale(&snapshot.vram),
        gpu_reservation: stale(&snapshot.gpu_reservation),
        shared_backend: stale(&snapshot.shared_backend),
        active_tasks: snapshot.active_tasks,
        preprocessing: snapshot.preprocessing.clone(),
        preprocessing_tooltip: snapshot.preprocessing_tooltip.clone(),
        preprocessing_source: snapshot.preprocessing_source.clone(),
        idle: false,
        hub_online: false,
        hub_available: false,
        preprocessing_paused: None,
        restarting: false,
    }
}

impl Desktop {
    pub(super) fn handle_tray_commands(&mut self, ctx: &egui::Context) {
        let snapshots = self
            .tray
            .as_ref()
            .map(|tray| tray.drain_snapshots().collect::<Vec<_>>())
            .unwrap_or_default();
        if let Some(tray) = &mut self.tray {
            for snapshot in snapshots {
                tray.update(&snapshot);
            }
        }
        let commands: Vec<_> = self
            .tray
            .as_ref()
            .map(|tray| tray.drain_commands().collect())
            .unwrap_or_default();
        for command in commands {
            self.handle_tray_command(ctx, command);
        }
        let restarting = self
            .operations
            .iter()
            .any(|operation| operation.lifecycle_restart);
        if let Some(tray) = &mut self.tray {
            tray.set_restarting(restarting);
        }
    }

    pub(super) fn handle_tray_command(&mut self, ctx: &egui::Context, command: TrayCommand) {
        if command != TrayCommand::ExitDesktop {
            self.restore_main_window(ctx);
        }
        match command {
            TrayCommand::Open => {}
            TrayCommand::Resources => navigate_to(self, ctx, "Hardware"),
            TrayCommand::Tasks => navigate_to(self, ctx, "Tasks"),
            TrayCommand::Logs => navigate_to(self, ctx, "Service health"),
            TrayCommand::Settings => navigate_to(self, ctx, "Settings"),
            TrayCommand::ExitDesktop => {
                self.request_workspace_transition(ctx, crate::drafts::Transition::Close);
                // Clean exit can close in the tray. A blocked exit must show the
                // existing unsaved-work prompt or retrieval review warning.
                if !self.drafts.allow_close {
                    self.restore_main_window(ctx);
                }
            }
            TrayCommand::SetMode(mode) => {
                let label = mode_confirmation_label(mode, self.locale);
                self.confirm(
                    &label,
                    super::request("mode", serde_json::json!({"mode":mode,"confirmed":true})),
                )
            }
            TrayCommand::PausePreprocessing | TrayCommand::ResumePreprocessing => {
                let action = if command == TrayCommand::PausePreprocessing {
                    "pause"
                } else {
                    "resume"
                };
                self.confirm(
                    if action == "pause" {
                        localized(
                            self.locale,
                            "Pause all preprocessing",
                            "Pozastavit indexování",
                        )
                    } else {
                        localized(
                            self.locale,
                            "Resume all preprocessing",
                            "Pokračovat v indexování",
                        )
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

pub(super) fn show_main_window(ctx: &egui::Context) {
    ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
    ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(false));
    ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
}

fn navigate_to(desktop: &mut Desktop, ctx: &egui::Context, destination: &str) {
    if let Some((page, view)) = view_destination(destination) {
        desktop.open_destination(ctx, page, view);
    }
}

fn menu_item(id: &str, text: &str) -> MenuItem {
    MenuItem::with_id(id, text, true, None)
}

fn menu_item_enabled(id: &str, text: &str, enabled: bool) -> MenuItem {
    MenuItem::with_id(id, text, enabled, None)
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

fn display_mode(mode: &str, locale: crate::settings::Locale) -> String {
    match mode {
        "active" => localized(locale, "Active", "Aktivní").into(),
        "gaming" => localized(locale, "Gaming", "Hraní").into(),
        "maintenance" => localized(locale, "Maintenance", "Údržba").into(),
        "preprocessing" => localized(locale, "Preprocessing", "Indexování").into(),
        "unknown" => localized(locale, "unknown", "neznámý").into(),
        other => other.into(),
    }
}

pub(super) fn mode_confirmation_label(mode: &str, locale: crate::settings::Locale) -> String {
    format!(
        "{} {}",
        localized(
            locale,
            "Set Hub activity mode to",
            "Nastavit režim aktivity Hubu na"
        ),
        display_mode(mode, locale)
    )
}

fn app_icon(snapshot: &TraySnapshot) -> Result<Icon, String> {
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
    let badge = snapshot.activity().badge_color();
    for y in 22..32_u32 {
        for x in 22..32_u32 {
            let dx = x as i32 - 27;
            let dy = y as i32 - 27;
            let distance = dx * dx + dy * dy;
            if distance <= 25 {
                let index = ((y * 32 + x) * 4) as usize;
                rgba[index..index + 4].copy_from_slice(&[255, 255, 255, 255]);
            }
            if distance <= 12 {
                let index = ((y * 32 + x) * 4) as usize;
                rgba[index..index + 4].copy_from_slice(&badge);
            }
        }
    }
    Icon::from_rgba(rgba, 32, 32).map_err(|error| error.to_string())
}
