use crate::tray::{
    close_behavior, format_metric, snapshot_from_value, stale_snapshot, CloseBehavior, Metric,
    TrayCommand, TraySnapshot,
};
use std::time::Duration;

#[test]
fn tray_metrics_label_missing_and_time_stamped_stale_values() {
    assert_eq!(format_metric(Metric::Unavailable), "N/A");
    assert_eq!(
        format_metric(Metric::Stale {
            value: "1.4 GB".into(),
            age: Duration::from_secs(12),
        }),
        "1.4 GB · last seen 12s ago"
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
        TrayCommand::from_id("mode-gaming"),
        Some(TrayCommand::SetMode("gaming"))
    );
    assert_eq!(
        TrayCommand::from_id("preprocessing-pause"),
        Some(TrayCommand::PausePreprocessing)
    );
    assert_eq!(TrayCommand::from_id("hub-stop"), Some(TrayCommand::StopHub));
    assert_eq!(TrayCommand::from_id("unknown"), None);
}

#[test]
fn tray_status_and_resources_keep_truthful_details_when_tooltip_is_shortened() {
    let snapshot = TraySnapshot {
        status: "degraded".into(),
        mode: "preprocessing".into(),
        cpu: Metric::Current("12.0%".into()),
        ram: Metric::Stale {
            value: "1.4 GB".into(),
            age: Duration::from_secs(8),
        },
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        active_tasks: Some(3),
        preprocessing: Some("12 of 20 files".into()),
    };

    assert!(snapshot.tooltip().chars().count() <= 120);
    let details = snapshot.menu_lines();
    assert!(details.iter().any(|line| line.contains("GPU: N/A")));
    assert!(details.iter().any(|line| line.contains("VRAM: N/A")));
    assert!(details.iter().any(|line| line.contains("last seen 8s ago")));
    assert!(details.iter().any(|line| line.contains("12 of 20 files")));
}

#[test]
fn tray_marks_last_resource_reading_stale_after_a_poll_failure() {
    let snapshot = TraySnapshot {
        status: "Connected".into(),
        mode: "active".into(),
        cpu: Metric::Current("5.0%".into()),
        ram: Metric::Unavailable,
        gpu: Metric::Unavailable,
        vram: Metric::Unavailable,
        active_tasks: None,
        preprocessing: Some("N/A".into()),
    };

    let stale = stale_snapshot(&snapshot, Duration::from_secs(31));
    assert_eq!(stale.status, "Unavailable · stale");
    assert_eq!(
        stale.cpu,
        Metric::Stale {
            value: "5.0%".into(),
            age: Duration::from_secs(31)
        }
    );
    assert_eq!(stale.ram, Metric::Unavailable);
}

#[test]
fn tray_reads_canonical_task_preprocessing_and_hub_resource_fields() {
    let snapshot = snapshot_from_value(&serde_json::json!({
        "status": {
            "success": true,
            "degraded": false,
            "mode": "gaming",
            "active_tasks_count": 2,
            "preprocessing": {"paused": true, "projects": [{"status":"running"}]}
        },
        "resources": {"cpu_percent": 12.5, "memory_bytes": 1048576}
    }));

    assert_eq!(snapshot.status, "Connected");
    assert_eq!(snapshot.mode, "gaming");
    assert_eq!(snapshot.active_tasks, Some(2));
    assert_eq!(
        snapshot.preprocessing.as_deref(),
        Some("1 registered · paused")
    );
    assert_eq!(snapshot.cpu, Metric::Current("12.5%".into()));
    assert_eq!(snapshot.ram, Metric::Current("1 MiB".into()));
    assert_eq!(snapshot.gpu, Metric::Unavailable);
}
