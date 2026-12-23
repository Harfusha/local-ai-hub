use super::*;

pub(super) fn begin_read(
    app: &mut Desktop,
    label: &str,
    payload: Value,
) -> (u64, mpsc::Sender<Completed>) {
    // Exercise actual admission and request registration without an external
    // service. The invalid install returns locally; replace only its receiver
    // to deliver responses in a deterministic order.
    app.install.root = PathBuf::from("/nonexistent-read-order-test-installation");
    app.submit(&egui::Context::default(), label.into(), payload);
    let (sender, receiver) = mpsc::channel();
    let operation = app.operations.last_mut().expect("read was admitted");
    operation.receiver = receiver;
    (operation.request_id, sender)
}

pub(super) fn finish_read(
    app: &mut Desktop,
    pending: &(u64, mpsc::Sender<Completed>),
    result: Result<Value, String>,
) {
    let operation = app
        .operations
        .iter()
        .find(|operation| operation.request_id == pending.0)
        .unwrap();
    pending
        .1
        .send(Completed {
            request_id: pending.0,
            scope_id: operation.scope_id,
            view_id: app.operation_views[&pending.0],
            label: operation.label.clone(),
            result,
            probe: false,
            live: false,
        })
        .unwrap();
    app.receive();
}

#[test]
fn paging_reads_are_not_misclassified_as_mutations_or_dropped() {
    let mut app = Desktop::new();
        app.installation_open = false;
    app.auto_probe = false;
    for (operation, args) in [
        ("timeline_page", json!({"before":10})),
        ("trace_page", json!({"offset":100})),
        ("trace_detail", json!({"id":"trace_a","after":10})),
        ("task_page", json!({"root":"repo-a","offset":100})),
        ("plan_detail", json!({"root":"repo-a","id":"plan_a"})),
        (
            "task",
            json!({"root":"repo-a","action":"get","id":"task_a"}),
        ),
        ("async_job", json!({"root":"repo-a","action":"inventory"})),
        (
            "work_order",
            json!({"root":"repo-a","action":"status","id":"work_a"}),
        ),
    ] {
        assert!(
            !request_operation_key(&request(operation, args)).1,
            "{operation} must be a read"
        );
    }
    let first = begin_read(
        &mut app,
        "Requests",
        request("timeline_page", json!({"before":0})),
    );
    let second = begin_read(
        &mut app,
        "Requests",
        request("timeline_page", json!({"before":20})),
    );
    assert_ne!(first.0, second.0, "a changed page must be dispatched");
    assert_eq!(app.operations.len(), 2);
    assert!(app.operations.iter().all(|operation| !operation.mutating));
}

#[test]
fn late_page_or_error_cannot_replace_the_latest_filtered_response() {
    for older_result in [
        Ok(json!({"success":true,"timeline":[{"id":11}],"next_cursor":11})),
        Err("Old page failed".into()),
    ] {
        let mut app = Desktop::new();
        app.installation_open = false;
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Requests").unwrap();
        let older = begin_read(
            &mut app,
            "Requests",
            request("timeline_page", json!({"before":0})),
        );
        let newer = begin_read(
            &mut app,
            "Requests",
            request("timeline_page", json!({"before":10})),
        );
        let latest = json!({"success":true,"timeline":[{"id":5}],"next_cursor":5});
        finish_read(&mut app, &newer, Ok(latest.clone()));
        finish_read(&mut app, &older, older_result);
        assert_eq!(app.snapshot.as_ref(), Some(&latest));
        assert_eq!(app.snapshot_view, "Requests");
        assert!(app.response_error.is_none());
        assert!(app.background_results.contains_key(&older.0));
    }
}

#[test]
fn late_success_cannot_hide_a_newer_read_failure() {
    let mut app = Desktop::new();
        app.installation_open = false;
    app.auto_probe = false;
    let older = begin_read(
        &mut app,
        "Overview",
        request("read", json!({"view":"Overview","period":"process"})),
    );
    let newer = begin_read(
        &mut app,
        "Overview",
        request("read", json!({"view":"Overview","period":"window"})),
    );
    finish_read(&mut app, &newer, Err("Newest period failed".into()));
    assert!(app.response_error.is_some());
    finish_read(&mut app, &older, Ok(json!({"success":true,"total":100})));
    assert!(app.snapshot.is_none());
    assert!(app.response_error.is_some());
    assert!(app.background_results.contains_key(&older.0));
}

#[test]
fn diagnostic_reads_do_not_reclassify_or_replay_mutations() {
    for (operation, action) in [
        ("task", "complete"),
        ("task", "revise"),
        ("async_job", "retry"),
        ("work_order", "cancel"),
        ("instruction_manifest", "apply"),
        ("trace_export", ""),
        ("evaluation_record", ""),
        ("future_operation", "get"),
    ] {
        assert!(request_operation_key(&request(operation, json!({"action":action}))).1);
    }
    let mut app = Desktop::new();
        app.installation_open = false;
    app.auto_probe = false;
    let write = request(
        "task",
        json!({"action":"revise","root":"repo-a","id":"task_a","confirmed":true}),
    );
    let first = begin_read(&mut app, "Revise task", write.clone());
    app.submit(&egui::Context::default(), "Revise task".into(), write);
    assert_eq!(app.operations.len(), 1);
    assert_eq!(app.next_request_id, first.0);
    assert!(app.operations[0].mutating);
}
