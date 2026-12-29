//! One scope-bound follow-up when a refresh arrives before its read retires.

use super::*;

pub(super) fn health_probe_interval(failures: u8) -> std::time::Duration {
    std::time::Duration::from_secs((30_u64 << failures.min(4)).min(300))
}

pub(super) struct DeferredReadRefresh {
    request_id: u64,
    scope_id: u64,
    view_id: u64,
    key: String,
    label: String,
    payload: Value,
    ready: bool,
}

impl Desktop {
    pub(super) fn current_read_request(&self) -> Value {
        if self.current() == "Activity" {
            return activity_page_request(self.activity_after);
        }
        if self.current() == "Search workspaces" {
            return workspace_page_request(
                view_request("Search workspaces", &self.repo, ""),
                self.workspace_page_offset,
                &self.filter,
            );
        }
        let mut payload = view_request(self.current(), &self.repo, &self.entity);
        payload["args"]["period"] = json!(self.metrics_period);
        if self.current() == "Active requests" {
            payload["args"]["period"] = json!("process");
            payload["args"]["offset"] = json!(self.active_requests_offset);
            payload["args"]["limit"] = json!(24);
        }
        payload
    }

    pub(super) fn defer_project_registry_refresh(&mut self) {
        let payload = self.current_read_request();
        let (key, _) = request_operation_key(&payload);
        self.deferred_read_refresh = Some(DeferredReadRefresh {
            request_id: self.next_request_id,
            scope_id: self.scope_id,
            view_id: self.view_id,
            key,
            label: "Projects".into(),
            payload,
            ready: true,
        });
    }

    pub(super) fn queue_read_refresh(&mut self, key: &str, label: &str, payload: &Value) -> bool {
        // Only the canonical GET-backed view read may be repeated. Never infer
        // retry permission from a label, a mutation name, or an error string.
        if payload["op"] != "read"
            || *payload != self.current_read_request()
            || self.operations.iter().any(|operation| operation.mutating)
        {
            return false;
        }
        let Some(operation) = self.operations.iter().find(|operation| {
            operation.key == key
                && operation.scope_id == self.scope_id
                && self.operation_views.get(&operation.request_id) == Some(&self.view_id)
                && !operation.mutating
        }) else {
            return false;
        };
        self.deferred_read_refresh = Some(DeferredReadRefresh {
            request_id: operation.request_id,
            scope_id: self.scope_id,
            view_id: self.view_id,
            key: key.into(),
            label: label.into(),
            payload: payload.clone(),
            ready: false,
        });
        true
    }

    pub(super) fn finish_deferred_read_refresh(
        &mut self,
        operation: &RunningOperation,
        done: &Completed,
        operation_view_id: u64,
    ) {
        let observed_success = done.request_id == operation.request_id
            && done.scope_id == operation.scope_id
            && done.view_id == operation_view_id
            && done
                .result
                .as_ref()
                .is_ok_and(|value| value["success"] != false && value["outcome_unknown"] != true);
        let Some(queued) = self.deferred_read_refresh.as_mut() else {
            return;
        };
        // Completion runs before the view's stale-response check. An unrelated
        // read cannot arm or cancel the refresh owned by this request.
        if !operation.mutating && queued.request_id != operation.request_id {
            return;
        }
        if !operation.mutating
            && observed_success
            && queued.key == operation.key
            && queued.scope_id == operation.scope_id
            && queued.view_id == operation_view_id
        {
            queued.ready = true;
        } else {
            self.deferred_read_refresh = None;
        }
    }

    pub(super) fn dispatch_deferred_read_refresh(&mut self, ctx: &egui::Context) {
        let Some(queued) = self.deferred_read_refresh.as_ref() else {
            return;
        };
        if queued.scope_id != self.scope_id
            || queued.view_id != self.view_id
            || queued.payload != self.current_read_request()
            || !self.can_edit_context()
            || self.operations.iter().any(|operation| operation.mutating)
        {
            self.deferred_read_refresh = None;
            return;
        }
        if !queued.ready || self.operation_conflicts_in_scope(&queued.key, false, &self.repo) {
            return;
        }
        let queued = self.deferred_read_refresh.take().unwrap();
        self.submit(ctx, queued.label, queued.payload);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn health_polling_backs_off_and_resets_after_recovery() {
        let mut app = Desktop::new();
        for seconds in [30, 60, 120, 240, 300, 300] {
            assert_eq!(health_probe_interval(app.health_probe_failures).as_secs(), seconds);
            app.record_health_result(Some(false));
        }
        app.record_health_result(None);
        assert_eq!(health_probe_interval(app.health_probe_failures).as_secs(), 300);
        app.record_health_result(Some(true));
        assert_eq!(health_probe_interval(app.health_probe_failures).as_secs(), 30);
    }

    fn running_read(app: &mut Desktop) -> mpsc::Sender<Completed> {
        app.auto_probe = false;
        // A dispatched follow-up must not start an external adapter in these
        // scheduling tests; the operation is registered before path validation.
        app.install.root = PathBuf::from("/nonexistent-refresh-test-installation");
        app.next_request_id += 1;
        let (sender, receiver) = mpsc::channel();
        let (key, mutating) = request_operation_key(&app.current_read_request());
        assert!(!mutating);
        app.operations.push(RunningOperation {
            request_id: app.next_request_id,
            scope_id: app.scope_id,
            key,
            conflict_scope: app.repo.clone(),
            label: app.current().into(),
            mutating,
            lifecycle_restart: false,
            receiver,
        });
        app.operation_views.insert(app.next_request_id, app.view_id);
        app.sync_busy();
        sender
    }

    fn complete_read(
        app: &mut Desktop,
        sender: &mpsc::Sender<Completed>,
        result: Result<Value, String>,
    ) {
        let operation = &app.operations[0];
        sender
            .send(Completed {
                request_id: operation.request_id,
                scope_id: operation.scope_id,
                view_id: app.operation_views[&operation.request_id],
                label: operation.label.clone(),
                result,
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
    }

    fn press_f5(app: &mut Desktop, ctx: &egui::Context) {
        let input = egui::RawInput {
            events: vec![egui::Event::Key {
                key: egui::Key::F5,
                physical_key: Some(egui::Key::F5),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            ..Default::default()
        };
        let _ = crate::run_ui_frame(ctx, input, |ui| app.render_ui(ui));
    }

    #[test]
    fn f5_during_read_dispatches_exactly_one_followup_after_completion() {
        let mut app = Desktop::new();
        app.installation_open = false;
        let ctx = egui::Context::default();
        let sender = running_read(&mut app);
        let original_key = app.operations[0].key.clone();
        let original_id = app.operations[0].request_id;
        for _ in 0..3 {
            press_f5(&mut app, &ctx);
            assert_eq!(app.operations.len(), 1, "no concurrent duplicate read");
            assert_eq!(app.next_request_id, original_id);
        }
        assert!(app.deferred_read_refresh.is_some());
        complete_read(&mut app, &sender, Ok(json!({"success": true})));
        assert!(app.operations.is_empty());
        let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| app.render_ui(ui));
        assert!(app.deferred_read_refresh.is_none());
        assert_eq!(app.operations.len(), 1, "queued intent reached submit");
        assert_eq!(app.operations[0].request_id, original_id + 1);
        assert_eq!(app.operations[0].key, original_key);
        assert!(!app.operations[0].mutating);
        app.dispatch_deferred_read_refresh(&ctx);
        assert_eq!(
            app.next_request_id,
            original_id + 1,
            "follow-up consumed once"
        );
    }

    #[test]
    fn queued_refresh_cancels_for_obsolete_context_and_confirmation() {
        for change in 0..6 {
            let mut app = Desktop::new();
            let ctx = egui::Context::default();
            let sender = running_read(&mut app);
            press_f5(&mut app, &ctx);
            let original_id = app.next_request_id;
            match change {
                0 => app.reset_scope(),
                1 => {
                    app.navigate(1, 0);
                }
                2 => app.metrics_period = "window".into(),
                3 => app.entity = "a different selected record".into(),
                4 => app.confirm("Stop Hub", request("lifecycle", json!({"action":"stop"}))),
                _ => app.installation_open = true,
            }
            complete_read(&mut app, &sender, Ok(json!({"success": true})));
            app.dispatch_deferred_read_refresh(&ctx);
            assert!(
                app.deferred_read_refresh.is_none(),
                "cancel context {change}"
            );
            assert!(
                app.operations.is_empty(),
                "no obsolete read for context {change}"
            );
            assert_eq!(app.next_request_id, original_id);
        }
    }

    #[test]
    fn stale_read_failure_cannot_cancel_or_arm_a_newer_queued_refresh() {
        for failure in [
            Err("worker disconnected".to_owned()),
            Ok(json!({"success": false, "error": "old request failed"})),
        ] {
            let mut app = Desktop::new();
            let old = running_read(&mut app);
            app.operations[0].key = "read:previous-filter".into();
            let current = running_read(&mut app);
            let owner = app.next_request_id;
            app.latest_view_read = Some((app.scope_id, app.view_id, owner));
            let payload = app.current_read_request();
            let key = app.operations[1].key.clone();
            assert!(app.queue_read_refresh(&key, app.current(), &payload));

            complete_read(&mut app, &old, failure);
            let queued = app.deferred_read_refresh.as_ref().unwrap();
            assert_eq!(queued.request_id, owner);
            assert!(!queued.ready);

            complete_read(&mut app, &current, Ok(json!({"success": true})));
            assert!(app.deferred_read_refresh.as_ref().unwrap().ready);
        }
    }

    #[test]
    fn queued_refresh_never_replays_failed_unknown_or_mismatched_read() {
        for outcome in 0..4 {
            let mut app = Desktop::new();
            let ctx = egui::Context::default();
            let sender = running_read(&mut app);
            press_f5(&mut app, &ctx);
            let original_id = app.next_request_id;
            let result = match outcome {
                0 => Err("outcome unknown: worker disconnected".into()),
                1 => Ok(json!({"success": false})),
                2 => Ok(json!({"success": true, "outcome_unknown": true})),
                _ => {
                    app.operations[0].scope_id += 1;
                    Ok(json!({"success": true}))
                }
            };
            complete_read(&mut app, &sender, result);
            app.dispatch_deferred_read_refresh(&ctx);
            assert!(app.deferred_read_refresh.is_none());
            assert!(app.operations.is_empty());
            assert_eq!(app.next_request_id, original_id);
        }
    }

    #[test]
    fn mutation_is_never_queued_and_cancels_a_pending_read_refresh() {
        let mut app = Desktop::new();
        let ctx = egui::Context::default();
        let sender = running_read(&mut app);
        press_f5(&mut app, &ctx);
        let payload = request("lifecycle", json!({"action":"stop","confirmed":true}));
        app.submit(&ctx, "Stop Hub".into(), payload.clone());
        assert!(app.deferred_read_refresh.is_none());
        let dispatched = app.next_request_id;
        app.submit(&ctx, "Stop Hub".into(), payload);
        assert_eq!(app.next_request_id, dispatched, "mutation is not replayed");
        assert!(app.deferred_read_refresh.is_none());
        complete_read(&mut app, &sender, Ok(json!({"success": true})));
        app.dispatch_deferred_read_refresh(&ctx);
        assert_eq!(app.next_request_id, dispatched);
    }
}
