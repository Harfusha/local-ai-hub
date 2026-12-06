use crate::tray::{
    aggregate_managed_process_usage, close_behavior, format_metric, stale_snapshot, CloseBehavior,
    Metric, ProcessSample, TrayCommand, TraySnapshot,
};
use std::{collections::HashSet, time::Duration};

#[test]
fn tray_resource_totals_deduplicate_and_exclude_shared_backend_processes() {
    let managed = HashSet::from([10, 11]);
    let usage = aggregate_managed_process_usage(
        [
            ProcessSample {
                pid: 10,
                cpu_percent: 8.0,
                memory_bytes: 200,
            },
            ProcessSample {
                pid: 11,
                cpu_percent: 3.0,
                memory_bytes: 300,
            },
            ProcessSample {
                pid: 10,
                cpu_percent: 8.0,
                memory_bytes: 200,
            },
            ProcessSample {
                pid: 99,
                cpu_percent: 90.0,
                memory_bytes: 900,
            },
        ],
        &managed,
    );

    assert_eq!(usage.process_count, 2);
    assert_eq!(usage.cpu_percent, 11.0);
    assert_eq!(usage.memory_bytes, 500);
}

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
        running_tasks: Some(3),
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
        running_tasks: None,
        preprocessing: Some("status not reported".into()),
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
