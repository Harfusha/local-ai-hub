use crate::tray::{
    close_behavior, format_metric, mode_confirmation_label, snapshot_for_display,
    snapshot_from_value, stale_snapshot, CloseBehavior, Metric, TrayCommand, TraySnapshot,
};
use std::time::Duration;

fn snapshot(value: &serde_json::Value) -> TraySnapshot {
    snapshot_from_value(value, crate::settings::Locale::English)
}

#[test]
fn tray_metrics_label_missing_and_time_stamped_stale_values() {
    assert_eq!(
        format_metric(Metric::Unavailable, crate::settings::Locale::English),
        "N/A"
    );
    assert_eq!(
        format_metric(
            Metric::Stale {
                value: "1.4 GB".into(),
                age: Duration::from_secs(12),
            },
            crate::settings::Locale::English
        ),
        "1.4 GB · last seen 12s ago"
    );
    assert_eq!(
        format_metric(
            Metric::Stale {
                value: "1.4 GB".into(),
                age: Duration::from_secs(12),
            },
            crate::settings::Locale::Czech,
        ),
        "1.4 GB · naposledy před 12 s"
    );
}

#[test]
fn closing_to_available_tray_preserves_even_unsaved_drafts() {
    assert_eq!(close_behavior(true, true, false), CloseBehavior::HideToTray);
    assert_eq!(
        close_behavior(false, true, false),
        CloseBehavior::ConfirmDiscard
    );
    assert_eq!(close_behavior(true, true, true), CloseBehavior::ExitDesktop);
}

#[test]
fn tray_menu_ids_map_only_to_supported_commands() {
    assert_eq!(TrayCommand::from_id("open"), Some(TrayCommand::Open));
    assert_eq!(
        TrayCommand::from_id("mode-active"),
        Some(TrayCommand::SetMode("active"))
    );
    assert_eq!(
        TrayCommand::from_id("mode-gaming"),
        Some(TrayCommand::SetMode("gaming"))
    );
    assert_eq!(
        TrayCommand::from_id("mode-maintenance"),
        Some(TrayCommand::SetMode("maintenance"))
    );
    assert_eq!(
        TrayCommand::from_id("mode-preprocessing"),
        Some(TrayCommand::SetMode("preprocessing"))
    );
    assert_eq!(
        TrayCommand::from_id("preprocessing-pause"),
        Some(TrayCommand::PausePreprocessing)
    );
    assert_eq!(TrayCommand::from_id("hub-stop"), Some(TrayCommand::StopHub));
    assert_eq!(TrayCommand::from_id("unknown"), None);
}

#[test]
fn current_tray_modes_are_localized_in_english_and_czech() {
    for (mode, english, czech) in [
        ("active", "Active", "Aktivní"),
        ("gaming", "Gaming", "Hraní"),
        ("maintenance", "Maintenance", "Údržba"),
        ("preprocessing", "Preprocessing", "Indexování"),
    ] {
        let value = serde_json::json!({"status": {"success": true, "mode": mode}});
        assert_eq!(
            snapshot_from_value(&value, crate::settings::Locale::English).mode,
            english,
            "English mode label for {mode}"
        );
        assert_eq!(
            snapshot_from_value(&value, crate::settings::Locale::Czech).mode,
            czech,
            "Czech mode label for {mode}"
        );
    }
}

#[test]
fn tray_mode_confirmation_is_localized_with_the_selected_mode() {
    assert_eq!(
        mode_confirmation_label("gaming", crate::settings::Locale::English),
        "Set Hub activity mode to Gaming"
    );
    assert_eq!(
        mode_confirmation_label("gaming", crate::settings::Locale::Czech),
        "Nastavit režim aktivity Hubu na Hraní"
    );
}

#[test]
fn tray_keeps_restart_available_offline_but_disables_duplicate_during_restart() {
    let offline = TraySnapshot {
        locale: crate::settings::Locale::English,
        status: "Offline".into(),
        mode: "active".into(),
        cpu: Metric::Unavailable,
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        gpu_reservation: Metric::Unavailable,
        shared_backend: Metric::Unavailable,
        active_tasks: None,
        preprocessing: None,
        idle: false,
        hub_online: false,
        hub_available: false,
        preprocessing_paused: None,
        restarting: false,
    };

    assert!(offline.action_enablement()[6]);

    let restarting = snapshot_for_display(&offline, true);
    assert_eq!(restarting.status, "Restarting");
    assert!(restarting.restarting);
    assert!(!restarting.action_enablement()[6]);
}

#[test]
fn tray_status_and_resources_keep_truthful_details_when_tooltip_is_shortened() {
    let snapshot = TraySnapshot {
        locale: crate::settings::Locale::English,
        status: "degraded".into(),
        mode: "preprocessing".into(),
        cpu: Metric::Current("12.0%".into()),
        ram: Metric::Stale {
            value: "1.4 GB".into(),
            age: Duration::from_secs(8),
        },
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        gpu_reservation: Metric::Unavailable,
        shared_backend: Metric::Unavailable,
        active_tasks: Some(3),
        preprocessing: Some("12 of 20 files".into()),
        idle: false,
        hub_online: true,
        hub_available: false,
        preprocessing_paused: None,
        restarting: false,
    };

    assert!(snapshot.tooltip().chars().count() <= 120);
    let details = snapshot.menu_lines();
    assert!(details.iter().any(|line| line.contains("GPU: N/A")));
    assert!(details.iter().any(|line| line.contains("VRAM: N/A")));
    assert!(details
        .iter()
        .any(|line| line.contains("Shared backend: N/A")));
    assert!(details
        .iter()
        .any(|line| line.contains("GPU reservation (scheduler state; not usage): N/A")));
    assert!(details.iter().any(|line| line.contains("last seen 8s ago")));
    assert!(details.iter().any(|line| line.contains("12 of 20 files")));
}

#[test]
fn tray_marks_last_resource_reading_stale_after_a_poll_failure() {
    let snapshot = TraySnapshot {
        locale: crate::settings::Locale::English,
        status: "Connected".into(),
        mode: "active".into(),
        cpu: Metric::Current("5.0%".into()),
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        gpu_reservation: Metric::Current("reserved".into()),
        shared_backend: Metric::Current("CPU 5.0%, RAM 3 MiB (PSS)".into()),
        active_tasks: None,
        preprocessing: Some("N/A".into()),
        idle: false,
        hub_online: true,
        hub_available: true,
        preprocessing_paused: Some(false),
        restarting: false,
    };

    let stale = stale_snapshot(&snapshot, Duration::from_secs(31));
    assert_eq!(stale.status, "Offline · stale");
    assert_eq!(
        stale.shared_backend,
        Metric::Stale {
            value: "CPU 5.0%, RAM 3 MiB (PSS)".into(),
            age: Duration::from_secs(31)
        }
    );
    assert_eq!(
        stale.cpu,
        Metric::Stale {
            value: "5.0%".into(),
            age: Duration::from_secs(31)
        }
    );
    assert_eq!(stale.ram, Metric::Unavailable);
    assert_eq!(
        stale.gpu_reservation,
        Metric::Stale {
            value: "reserved".into(),
            age: Duration::from_secs(31)
        }
    );
}

#[test]
fn tray_reads_canonical_task_preprocessing_and_hub_resource_fields() {
    let snapshot = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "gaming",
            "active_tasks_count": 2,
            "preprocessing": {"paused": true, "projects": [{"status":"running"}]}
        },
        "resources": {
            "cpu_percent": 12.5,
            "memory_bytes": 1048576,
            "memory_basis": "proportional",
            "shared_backend_state": "separate",
            "shared_backend_cpu_percent": 4.0,
            "shared_backend_memory_bytes": 1048576,
            "shared_backend_memory_basis": "proportional"
        },
        "gpu": {
            "available": true,
            "gpu_utilization_pct": 31.5,
            "vram_used_mb": 512.0,
            "vram_total_mb": 4096.0,
            "integrated": false,
            "gpu_reservation": {"success": true, "state": "reserved"}
        }
    }));

    assert_eq!(snapshot.status, "Connected");
    assert_eq!(snapshot.mode, "Gaming");
    assert_eq!(snapshot.active_tasks, Some(2));
    let preprocessing = snapshot.preprocessing.as_deref().unwrap();
    assert!(preprocessing.contains("pausing"));
    assert!(preprocessing.contains("1 active"));
    assert_eq!(snapshot.cpu, Metric::Current("12.5%".into()));
    assert_eq!(snapshot.ram, Metric::Current("1 MiB (PSS)".into()));
    assert_eq!(snapshot.gpu, Metric::Current("31.5% system-wide".into()));
    assert_eq!(
        snapshot.vram,
        Metric::Current("512/4096 MiB system-wide".into())
    );
    assert_eq!(snapshot.gpu_reservation, Metric::Current("reserved".into()));
    assert_eq!(
        snapshot.shared_backend,
        Metric::Current("CPU 4.0%, RAM 1 MiB (PSS)".into())
    );
    assert!(snapshot
        .menu_lines()
        .iter()
        .any(|line| line.contains("shared or external backends")));
    assert!(snapshot
        .menu_lines()
        .iter()
        .any(|line| line.contains("GPU reservation (scheduler state; not usage): reserved")));
    assert!(snapshot
        .menu_lines()
        .iter()
        .any(|line| line.contains("Shared backend: CPU 4.0%, RAM 1 MiB (PSS)")));
}

#[test]
fn tray_labels_a_backend_inside_hub_totals_without_adding_a_second_usage_value() {
    let snapshot = snapshot(&serde_json::json!({
        "resources": {"shared_backend_state": "included"}
    }));

    assert_eq!(
        snapshot.shared_backend,
        Metric::Current("included in Hub totals".into())
    );
}

#[test]
fn tray_marks_unknown_gpu_reservation_as_needing_manual_intervention() {
    let manual_snapshot = snapshot_from_value(
        &serde_json::json!({
            "gpu": {"gpu_reservation": {
                "success": true,
                "state": "unknown",
                "manual_intervention_required": true
            }}
        }),
        crate::settings::Locale::Czech,
    );

    assert_eq!(
        manual_snapshot.gpu_reservation,
        Metric::Current("unknown · vyžaduje ruční zásah".into())
    );
    assert!(manual_snapshot.menu_lines().iter().any(|line| {
        line.contains("Rezervace GPU (stav plánovače; ne využití): unknown · vyžaduje ruční zásah")
    }));

    let unavailable = snapshot(&serde_json::json!({
        "gpu": {"gpu_reservation": {"success": false}}
    }));
    assert_eq!(unavailable.gpu_reservation, Metric::Unavailable);
}

#[test]
fn tray_does_not_label_integrated_memory_as_vram() {
    let snapshot = snapshot(&serde_json::json!({
        "status": {"success": true, "degraded": false, "mode": "active"},
        "resources": {},
        "gpu": {
            "available": true,
            "gpu_utilization_pct": 12.0,
            "vram_used_mb": 512.0,
            "vram_total_mb": 4096.0,
            "integrated": true,
            "shared_memory": true
        }
    }));

    assert_eq!(snapshot.gpu, Metric::Current("12.0% system-wide".into()));
    assert_eq!(snapshot.vram, Metric::Unavailable);
}

#[test]
fn tray_uses_idle_polling_only_without_tasks_or_preprocessing_work() {
    let idle = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": []}
        },
        "resources": {}
    }));
    let active = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{"status": "running"}]}
        },
        "resources": {}
    }));

    assert!(idle.idle);
    assert!(!active.idle);
}

#[test]
fn tray_preprocessing_summary_uses_live_project_states_and_progress() {
    let complete = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{"status": "complete"}]}
        },
        "resources": {}
    }));
    let active = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{
                "project": "local-ai-hub",
                "status": "running",
                "phase": "files",
                "overall_progress_pct": 35.0,
                "active_detail": "4 of 10 file cards"
            }]}
        },
        "resources": {}
    }));
    let waiting = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{
                "status": "queued",
                "waiting": true,
                "waiting_reason": "Waiting for preprocessing slot"
            }]}
        },
        "resources": {}
    }));
    let pausing = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": true, "projects": [{"status": "running"}]}
        },
        "resources": {}
    }));

    assert!(complete.idle);
    assert!(complete
        .preprocessing
        .as_deref()
        .unwrap()
        .contains("1 complete"));
    assert!(!active.idle);
    let active_summary = active.preprocessing.as_deref().unwrap();
    assert!(active_summary.contains("1 active"));
    assert!(active_summary.contains("local-ai-hub · files · 35% · 4 of 10 file cards"));
    assert!(!waiting.idle);
    let waiting_summary = waiting.preprocessing.as_deref().unwrap();
    assert!(waiting_summary.contains("1 waiting"));
    assert!(waiting_summary.contains("Waiting for preprocessing slot"));
    assert!(!pausing.idle);
    assert!(pausing
        .preprocessing
        .as_deref()
        .unwrap()
        .contains("pausing"));
}

#[test]
fn tray_menu_disables_backend_actions_when_unavailable() {
    let active = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "active",
            "preprocessing": {"paused": false, "projects": []}
        },
        "resources": {}
    }));
    let paused = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "active",
            "preprocessing": {"paused": true, "projects": []}
        },
        "resources": {}
    }));
    let offline = snapshot(&serde_json::json!({
        "status": {"success": false, "degraded": true},
        "resources": {}
    }));

    assert_eq!(
        active.action_enablement(),
        [true, true, true, true, true, false, true, true]
    );
    assert_eq!(
        paused.action_enablement(),
        [true, true, true, true, false, true, true, true]
    );
    assert_eq!(
        offline.action_enablement(),
        [false, false, false, false, false, false, true, false]
    );
}

#[test]
fn tray_distinguishes_offline_from_degraded_in_czech() {
    let connected = snapshot_from_value(
        &serde_json::json!({"status": {"success": true, "degraded": false}}),
        crate::settings::Locale::Czech,
    );
    let degraded = snapshot_from_value(
        &serde_json::json!({
            "status": {
                "success": true,
                "degraded": true,
                "mode": "gaming",
                "active_tasks_count": 2,
                "preprocessing": {"paused": false, "projects": [{"status": "running"}]}
            },
            "resources": {"cpu_percent": 12.0}
        }),
        crate::settings::Locale::Czech,
    );
    let offline = snapshot_from_value(
        &serde_json::json!({"status": {"success": false, "degraded": true}}),
        crate::settings::Locale::Czech,
    );

    assert_eq!(connected.status, "Připojeno");
    assert!(connected.hub_online);
    assert!(connected
        .menu_lines()
        .iter()
        .any(|line| line.starts_with("Stav: Připojeno")));
    assert!(connected
        .menu_lines()
        .iter()
        .any(|line| line.contains("CPU (strom procesů Hubu)")));
    assert!(connected
        .tooltip()
        .starts_with("Stav: Připojeno · Režim: neznámý"));
    assert_eq!(degraded.status, "Degradovaný");
    assert_eq!(degraded.mode, "Hraní");
    assert_eq!(degraded.active_tasks, Some(2));
    assert_eq!(degraded.cpu, Metric::Current("12.0%".into()));
    assert!(degraded.hub_online);
    assert!(degraded
        .menu_lines()
        .last()
        .unwrap()
        .contains("Projekty: 1 registrováno · aktivní · 1 aktivní"));
    assert_eq!(offline.status, "Offline");
    assert_eq!(
        degraded.action_enablement(),
        [false, false, false, false, false, false, true, false]
    );
}

#[test]
fn tray_marks_a_confirmed_restart_in_progress_and_disables_backend_actions() {
    let snapshot = snapshot_from_value(
        &serde_json::json!({"status": {"success": true, "degraded": false}}),
        crate::settings::Locale::Czech,
    );

    let restarting = snapshot_for_display(&snapshot, true);

    assert_eq!(restarting.status, "Restartuje se");
    assert_eq!(restarting.action_enablement(), [false; 8]);
    assert!(!restarting.idle);
    assert!(snapshot.hub_available);

    let restored = snapshot_for_display(&snapshot, false);
    assert_eq!(restored.status, "Připojeno");
    assert!(restored.action_enablement()[6]);
}

#[test]
fn tray_command_window_activation_requests_visibility_and_focus() {
    let context = eframe::egui::Context::default();
    let output = crate::run_ui_frame(&context, eframe::egui::RawInput::default(), |_| {
        crate::tray::show_main_window(&context);
    });
    let root = output
        .viewport_output
        .get(&eframe::egui::ViewportId::ROOT)
        .unwrap();

    assert!(root
        .commands
        .iter()
        .any(|command| matches!(command, eframe::egui::ViewportCommand::Visible(true))));
    assert!(root
        .commands
        .iter()
        .any(|command| matches!(command, eframe::egui::ViewportCommand::Focus)));
}
