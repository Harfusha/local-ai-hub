use crate::tray::{
    close_behavior, format_metric, mode_confirmation_label, should_refresh_after_action,
    snapshot_for_display, snapshot_from_value, stale_snapshot, tray_unavailable_close_warning,
    wait_for_refresh_or_poll, CloseBehavior, Metric, TrayCommand, TraySnapshot,
};
use std::sync::mpsc;
use std::sync::RwLock;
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
        CloseBehavior::TrayUnavailable
    );
    assert_eq!(close_behavior(true, true, true), CloseBehavior::ExitDesktop);
}

#[test]
fn closing_without_a_tray_never_exits_implicitly() {
    assert_eq!(
        close_behavior(false, false, false),
        CloseBehavior::TrayUnavailable
    );
    assert_eq!(
        close_behavior(false, true, false),
        CloseBehavior::TrayUnavailable
    );
    assert_eq!(
        close_behavior(false, true, true),
        CloseBehavior::ExitDesktop
    );
}

#[test]
fn tray_unavailable_close_warning_is_localized() {
    assert!(
        tray_unavailable_close_warning(crate::settings::Locale::English).contains("Exit desktop")
    );
    assert!(
        tray_unavailable_close_warning(crate::settings::Locale::Czech).contains("Ukončit desktop")
    );
}

#[test]
fn tray_status_worker_spawn_failure_keeps_localized_warning_and_unavailable_metrics() {
    for (locale, expected_warning, expected_mode) in [
        (
            crate::settings::Locale::English,
            "Tray status updates are unavailable",
            "unknown",
        ),
        (
            crate::settings::Locale::Czech,
            "Aktualizace stavu na liště nejsou dostupné",
            "neznámý",
        ),
    ] {
        let warning = crate::tray::status_worker_startup_warning::<()>(
            Err(std::io::Error::other("synthetic spawn failure")),
            locale,
        )
        .expect("failed status worker must leave a persistent warning");
        assert!(warning.contains(expected_warning), "{warning}");

        let fallback = crate::tray::unavailable_snapshot(locale);
        assert!(!fallback.hub_online);
        assert_eq!(fallback.mode, expected_mode);
        assert_eq!(fallback.cpu, Metric::Unavailable);
        assert_eq!(fallback.ram, Metric::Unavailable);
        assert_eq!(fallback.gpu, Metric::Unavailable);
        assert_eq!(fallback.vram, Metric::Unavailable);
        assert!(fallback
            .menu_lines()
            .iter()
            .any(|line| line.contains("N/A")));
    }
    assert_eq!(
        crate::tray::status_worker_startup_warning::<()>(Ok(()), crate::settings::Locale::English),
        None
    );
}

#[test]
fn tray_worker_snapshots_follow_live_locale_changes_and_relocalize_late_results() {
    let locale = RwLock::new(crate::settings::Locale::English);
    let value = serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "gaming",
            "active_tasks_count": 2,
            "preprocessing": {"paused": false, "projects": [{"status": "running"}]}
        },
        "resources": {"cpu_percent": 12.0}
    });

    let english = snapshot_from_value(&value, crate::tray::shared_locale(&locale));
    assert_eq!(english.mode, "Gaming");
    assert!(english
        .menu_lines()
        .iter()
        .any(|line| line.starts_with("Status:")));

    crate::tray::set_shared_locale(&locale, crate::settings::Locale::Czech);
    let czech = snapshot_from_value(&value, crate::tray::shared_locale(&locale));
    assert_eq!(czech.mode, "Hraní");
    assert!(czech
        .menu_lines()
        .iter()
        .any(|line| line.starts_with("Stav:")));
    assert!(czech.tooltip().starts_with("Pracuje · Hraní"));

    let restored = crate::tray::relocalize_snapshot(&english, crate::settings::Locale::Czech);
    assert_eq!(restored.mode, "Hraní");
    assert!(restored
        .menu_lines()
        .iter()
        .any(|line| line.starts_with("Stav: Připojeno")));
    assert!(restored
        .preprocessing
        .as_deref()
        .is_some_and(|summary| summary.starts_with("Projekty:")));

    let restored_english =
        crate::tray::relocalize_snapshot(&czech, crate::settings::Locale::English);
    assert_eq!(restored_english.mode, "Gaming");
    assert!(restored_english
        .menu_lines()
        .iter()
        .any(|line| line.starts_with("Status: Connected")));
    assert!(restored_english
        .preprocessing
        .as_deref()
        .is_some_and(|summary| summary.starts_with("Projects:")));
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
        preprocessing_tooltip: None,
        preprocessing_source: None,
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
        preprocessing_tooltip: Some("20 projects · 12 active".into()),
        preprocessing_source: None,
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
fn tray_tooltip_keeps_counts_and_metrics_visible_with_long_values_in_both_languages() {
    let mut snapshot = TraySnapshot {
        locale: crate::settings::Locale::English,
        status: "Connected".into(),
        mode: "active".into(),
        cpu: Metric::Current("cpu-123456".into()),
        ram: Metric::Current("ram-123456".into()),
        gpu: Metric::Current("gpu-123456".into()),
        vram: Metric::Current("vram-123456".into()),
        gpu_reservation: Metric::Unavailable,
        shared_backend: Metric::Unavailable,
        active_tasks: Some(42),
        preprocessing: Some(format!("37 of 400 files {}", "x".repeat(200))),
        preprocessing_tooltip: Some("37 projects, 2 active, 1 queued, 1 error".into()),
        preprocessing_source: None,
        idle: false,
        hub_online: true,
        hub_available: true,
        preprocessing_paused: None,
        restarting: false,
    };

    for (locale, tasks, prep, prep_summary, activity) in [
        (
            crate::settings::Locale::English,
            "Tasks 42",
            "37 projects",
            "37 projects, 2 active, 1 queued, 1 error",
            "Working",
        ),
        (
            crate::settings::Locale::Czech,
            "Úlohy 42",
            "37 projektů",
            "37 projektů, 2 běží, 1 čeká, 1 chyba",
            "Pracuje",
        ),
    ] {
        snapshot.locale = locale;
        snapshot.preprocessing_tooltip = Some(prep_summary.into());
        let tooltip = snapshot.tooltip();
        assert!(tooltip.chars().count() <= 120, "{tooltip}");
        assert!(tooltip.contains(tasks), "{tooltip}");
        assert!(tooltip.contains(prep), "{tooltip}");
        assert!(snapshot
            .menu_lines()
            .iter()
            .any(|line| line.contains("37 of 400")));
        assert!(tooltip.contains(activity), "{tooltip}");
        for field in ["CPU cpu-123456", "RAM ram-123456"] {
            assert!(tooltip.contains(field), "missing {field}: {tooltip}");
        }
        for (prefix, whole) in [("VRAM ", "VRAM vram-123456"), ("GPU ", "GPU gpu-123456")] {
            assert!(!tooltip.contains(prefix) || tooltip.contains(whole), "{tooltip}");
        }
    }
    let details = snapshot.menu_lines();
    assert!(details.iter().any(|line| line.contains("GPU: gpu-123456")));
    assert!(details
        .iter()
        .any(|line| line.contains("VRAM: vram-123456")));
}

#[test]
fn tray_action_refresh_is_success_gated_and_interrupts_poll_wait() {
    let success = Ok(serde_json::json!({"success": true}));
    assert!(should_refresh_after_action(
        "mutation:mode:change",
        &success
    ));
    assert!(should_refresh_after_action(
        "mutation:preprocessing:pause",
        &success
    ));
    assert!(!should_refresh_after_action(
        "mutation:mode:change",
        &Ok(serde_json::json!({"success": false}))
    ));
    assert!(!should_refresh_after_action(
        "mutation:tasks:create",
        &success
    ));
    assert!(!should_refresh_after_action(
        "mutation:mode:change",
        &Err("unknown".into())
    ));

    let (sender, receiver) = mpsc::sync_channel(1);
    sender.try_send(()).unwrap();
    assert!(wait_for_refresh_or_poll(&receiver, Duration::from_secs(60)));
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
        preprocessing_tooltip: Some("N/A".into()),
        preprocessing_source: None,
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
fn stale_tray_snapshot_marks_retained_values_as_last_known_in_both_languages() {
    let value = serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "gaming",
            "active_tasks_count": 3,
            "preprocessing": {"paused": false, "projects": [{"status": "running"}]}
        },
        "resources": {}
    });
    for (
        locale,
        label,
        mode,
        tasks,
        preprocessing,
        tooltip_mode,
        tooltip_tasks,
        tooltip_projects,
    ) in [
        (
            crate::settings::Locale::English,
            "Offline · last known",
            "Mode (last known): Gaming",
            "Active tasks (last known): 3",
            "Preprocessing (last known):",
            "Gaming",
            "Tasks 3",
            "1 project",
        ),
        (
            crate::settings::Locale::Czech,
            "Offline · poslední známé",
            "Režim (poslední známé): Hraní",
            "Aktivní úlohy (poslední známé): 3",
            "Předzpracování (poslední známé):",
            "Hraní",
            "Úlohy 3",
            "1 projekt",
        ),
    ] {
        let current = snapshot_from_value(&value, locale);
        let stale = stale_snapshot(&current, Duration::from_secs(31));
        let tooltip = stale.tooltip();
        assert!(tooltip.starts_with(label), "{tooltip}");
        assert!(stale.menu_summary().starts_with(label));
        for expected in [tooltip_mode, tooltip_tasks, tooltip_projects] {
            assert!(tooltip.contains(expected), "{tooltip}");
        }
        let lines = stale.menu_lines();
        for expected in [mode, tasks, preprocessing] {
            assert!(
                lines.iter().any(|line| line.starts_with(expected)),
                "{lines:?}"
            );
        }
    }
}

#[test]
fn late_stale_tray_snapshot_relocalizes_without_losing_offline_or_resource_state() {
    let value = serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "gaming",
            "active_tasks_count": 3,
            "preprocessing": {"paused": false, "projects": [{"status": "running"}]}
        },
        "resources": {"cpu_percent": 12.5, "shared_backend_state": "included"},
        "gpu": {
            "available": true,
            "gpu_utilization_pct": 31.5,
            "vram_used_mb": 512,
            "vram_total_mb": 4096,
            "gpu_reservation": {
                "success": true,
                "state": "unknown",
                "manual_intervention_required": true
            }
        }
    });
    let english = snapshot_from_value(&value, crate::settings::Locale::English);
    let age = Duration::from_secs(31);
    let stale = stale_snapshot(&english, age);

    let localized = crate::tray::relocalize_snapshot(&stale, crate::settings::Locale::Czech);

    assert_eq!(localized.status, "Offline · zastaralé");
    assert_eq!(localized.mode, "Hraní");
    assert_eq!(localized.locale, crate::settings::Locale::Czech);
    assert!(!localized.hub_online);
    assert!(!localized.hub_available);
    assert_eq!(
        localized.cpu,
        Metric::Stale {
            value: "12.5%".into(),
            age,
        }
    );
    assert_eq!(
        localized.gpu,
        Metric::Stale {
            value: "31.5% v celém systému".into(),
            age,
        }
    );
    assert_eq!(
        localized.vram,
        Metric::Stale {
            value: "512/4096 MiB v celém systému".into(),
            age,
        }
    );
    assert_eq!(
        localized.shared_backend,
        Metric::Stale {
            value: "zahrnuto v součtu Hubu".into(),
            age,
        }
    );
    assert_eq!(
        localized.gpu_reservation,
        Metric::Stale {
            value: "unknown · vyžaduje ruční zásah".into(),
            age,
        }
    );
    assert!(localized
        .preprocessing
        .as_deref()
        .is_some_and(|summary| summary.starts_with("Projekty:")));

    let restored = crate::tray::relocalize_snapshot(&localized, crate::settings::Locale::English);
    assert_eq!(restored.gpu, stale.gpu);
    assert_eq!(restored.vram, stale.vram);
    assert_eq!(restored.shared_backend, stale.shared_backend);
    assert_eq!(restored.gpu_reservation, stale.gpu_reservation);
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
fn tray_does_not_invent_zero_vram_from_windows_inventory() {
    for gpu in [
        serde_json::json!({"available":true,"live_metrics":true,"integrated":false,
            "reported_adapter_memory_mb":0.0,"vram_used_mb":0.0,"vram_total_mb":4096.0,
            "gpu_utilization_pct":12.0}),
        serde_json::json!({"available":true,"live_metrics":false,"integrated":false,
            "vram_used_mb":0.0,"vram_total_mb":4096.0}),
        serde_json::json!({"available":true,"integrated":false,"shared_memory":true,
            "vram_used_mb":0.0,"vram_total_mb":4096.0}),
    ] {
        let observed = snapshot(&serde_json::json!({"gpu":gpu}));
        assert_eq!(observed.vram, Metric::Unavailable);
        if gpu["gpu_utilization_pct"] == 12.0 {
            assert_eq!(observed.gpu, Metric::Current("12.0% system-wide".into()));
        }
    }
    let measured = snapshot(&serde_json::json!({"gpu":{"available":true,
        "vram_used_mb":0.0,"vram_total_mb":4096.0}}));
    assert_eq!(measured.vram, Metric::Current("0/4096 MiB system-wide".into()));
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
fn tray_preprocessing_errors_and_project_counts_survive_the_tooltip() {
    let error_only = snapshot(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{"project": "failed-index", "status": "error"}]}
        },
        "resources": {}
    }));
    assert!(!error_only.idle);
    assert!(error_only.tooltip().starts_with("Degraded"));

    let value = serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "active",
            "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [
                {"project": "active-project", "status": "running", "active_detail": "4 of 10 file cards"},
                {"project": "queued-project", "status": "queued"},
                {"project": "failed-project", "status": "error"},
                {"project": "paused-project", "status": "running", "paused": true}
            ]}
        },
        "resources": {}
    });
    for (locale, project_count, mode, activity) in [
        (
            crate::settings::Locale::English,
            "4 projects",
            "Active",
            "Degraded",
        ),
        (
            crate::settings::Locale::Czech,
            "4 projektů",
            "Aktivní",
            "Degradovaný",
        ),
    ] {
        let snapshot = snapshot_from_value(&value, locale);
        let tooltip = snapshot.tooltip();
        assert!(tooltip.chars().count() <= 120, "{tooltip}");
        assert!(tooltip.contains(project_count), "{tooltip}");
        assert!(tooltip.contains(mode), "{tooltip}");
        assert!(
            tooltip.contains("1 active") || tooltip.contains("1 běží"),
            "{tooltip}"
        );
        assert!(
            tooltip.contains("1 queued") || tooltip.contains("1 čeká"),
            "{tooltip}"
        );
        assert!(
            tooltip.contains("1 error") || tooltip.contains("1 chyba"),
            "{tooltip}"
        );
        assert!(
            tooltip.contains("paused") || tooltip.contains("pozastaveno"),
            "{tooltip}"
        );
        assert!(tooltip.starts_with(activity), "{tooltip}");
        assert!(
            !tooltip.contains("Unknown") && !tooltip.contains("Neznámý"),
            "{tooltip}"
        );
        assert!(snapshot
            .menu_lines()
            .iter()
            .any(|line| line.contains("4 of 10 file cards")));
    }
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
fn tray_preprocessing_summary_uses_canonical_project_statuses() {
    let indexing = snapshot(&serde_json::json!({
        "status": {"success": true, "degraded": false, "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{
                "project": "repo", "status": "indexing", "phase": "files", "active_detail": "4 files"
            }]}
        }, "resources": {}
    }));
    let failed = snapshot(&serde_json::json!({
        "status": {"success": true, "degraded": false, "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{"status": "failed"}]}
        }, "resources": {}
    }));
    let future_complete = snapshot(&serde_json::json!({
        "status": {"success": true, "degraded": false, "active_tasks_count": 0,
            "preprocessing": {"paused": false, "projects": [{
                "status": "future_backend_state", "phase": "complete"
            }]}
        }, "resources": {}
    }));

    assert!(!indexing.idle);
    assert!(indexing
        .preprocessing
        .as_deref()
        .unwrap()
        .contains("1 active"));
    assert!(indexing
        .preprocessing
        .as_deref()
        .unwrap()
        .contains("repo · files · 4 files"));
    assert!(!failed.idle);
    assert!(failed
        .preprocessing_tooltip
        .as_deref()
        .unwrap()
        .contains("1 error"));
    assert!(!future_complete.idle);
    assert!(future_complete
        .preprocessing
        .as_deref()
        .unwrap()
        .contains("unknown"));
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
    assert!(connected.tooltip().starts_with("Neznámý · "));
    assert_eq!(degraded.status, "Degradovaný");
    assert_eq!(degraded.mode, "Hraní");
    assert_eq!(degraded.active_tasks, Some(2));
    assert_eq!(degraded.cpu, Metric::Current("12.0%".into()));
    assert!(degraded.hub_online);
    assert!(degraded
        .menu_lines()
        .last()
        .unwrap()
        .contains("Projekty: 1 · aktivní · 1 aktivní"));
    assert_eq!(offline.status, "Offline");
    assert_eq!(
        degraded.action_enablement(),
        [false, false, false, false, false, false, true, false]
    );
}


#[test]
fn tray_preserves_transport_confirmed_degraded_liveness_without_action_authority() {
    use crate::settings::Locale;
    for (locale, degraded_label, unknown_mode) in [
        (Locale::English, "Degraded", "unknown"),
        (Locale::Czech, "Degradovaný", "neznámý"),
    ] {
        let confirmed = snapshot_from_value(&serde_json::json!({
            "status": {"success": false, "hub_online": true, "degraded": true,
                "dependency_status": {"scheduler": {"degraded": true}},
                "mode": "gaming", "active_tasks_count": 0,
                "preprocessing": {"paused": true, "projects": []}}
        }), locale);
        assert_eq!(confirmed.status, degraded_label);
        assert!(confirmed.hub_online);
        assert!(!confirmed.hub_available);
        assert!(!confirmed.idle);
        assert_eq!(confirmed.mode, unknown_mode);
        assert_eq!(confirmed.active_tasks, None);
        assert_eq!(confirmed.preprocessing_paused, None);
        assert!(confirmed.preprocessing_source.is_none());
        assert_eq!(
            confirmed.action_enablement(),
            [false, false, false, false, false, false, true, false]
        );
        // Missing/malformed dependency authority, explicit offline and unknown
        // transport outcomes cannot be promoted merely by other positive flags.
        for status in [
            serde_json::json!({"success": false, "hub_online": true, "degraded": true}),
            serde_json::json!({"success": false, "hub_online": true, "degraded": true, "dependency_status": []}),
            serde_json::json!({"success": false, "hub_online": true, "degraded": false, "dependency_status": {}}),
            serde_json::json!({"success": false, "hub_online": true, "degraded": true, "dependency_status": {}, "outcome_unknown": true}),
            serde_json::json!({"success": true, "hub_online": false}),
            serde_json::json!({"success": true, "hub_online": "true"}),
            serde_json::json!({"success": true, "hub_online": null}),
            serde_json::json!({"success": true, "hub_online": true, "outcome_unknown": true}),
            serde_json::json!({"success": true, "hub_online": true, "outcome_unknown": "unknown"}),
            serde_json::json!({"success": false, "degraded": true}),
        ] {
            let denied = snapshot_from_value(&serde_json::json!({"status": status}), locale);
            assert_eq!(denied.status, "Offline");
            assert!(!denied.hub_online);
            assert!(!denied.hub_available);
            assert_eq!(denied.action_enablement(), [false, false, false, false, false, false, true, false]);
        }
        // Legacy envelopes without hub_online and canonical connected receipts
        // retain their existing fields and mutation admission.
        for status in [
            serde_json::json!({"success": true, "degraded": false, "active_tasks_count": 2}),
            serde_json::json!({"success": true, "hub_online": true, "degraded": false, "active_tasks_count": 2}),
        ] {
            let healthy = snapshot_from_value(&serde_json::json!({"status": status}), locale);
            assert!(healthy.hub_online);
            assert!(healthy.hub_available);
            assert_eq!(healthy.active_tasks, Some(2));
        }
    }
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
fn tray_command_window_activation_requests_visibility_restore_and_focus() {
    let context = eframe::egui::Context::default();
    let output = crate::run_ui_frame(&context, eframe::egui::RawInput::default(), |_| {
        crate::tray::show_main_window(&context);
    });
    let root = output
        .viewport_output
        .get(&eframe::egui::ViewportId::ROOT)
        .unwrap();

    assert!(root.commands.windows(3).any(|commands| matches!(
        commands,
        [
            eframe::egui::ViewportCommand::Visible(true),
            eframe::egui::ViewportCommand::Minimized(false),
            eframe::egui::ViewportCommand::Focus,
        ]
    )));
}
