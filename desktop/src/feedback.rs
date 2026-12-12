//! Visible failures are observations, never an instruction to repeat a write.
use super::*;

#[path = "i18n/feedback.rs"]
mod translations;

#[derive(Clone)]
pub(super) struct Failure {
    label: String,
    detail: String,
    unknown: bool,
    selected_project_unavailable: bool,
}

impl Failure {
    pub(super) fn new(label: &str, error: &str) -> Self {
        let safe = |text: &str, limit| {
            let value = inspector::sanitized_record(&json!(text));
            let text = value.as_str().unwrap_or("Details unavailable");
            let mut chars = text.chars();
            let mut result: String = chars.by_ref().take(limit).collect();
            if chars.next().is_some() {
                result.push('…');
            }
            result
        };
        Self {
            label: safe(label, 160),
            detail: safe(error, 4_000),
            unknown: error.to_ascii_lowercase().contains("outcome unknown"),
            selected_project_unavailable: label == "Knowledge catalog"
                && error.contains("[WinError 3] The system cannot find the path specified"),
        }
    }

    pub(super) fn selected_project_unavailable_for(&self, root: &str) -> bool {
        !root.trim().is_empty()
            && self.selected_project_unavailable
            && self.detail.contains(&format!("'{root}'"))
    }

    pub(super) fn render_project_unavailable(
        &self,
        locale: crate::settings::Locale,
        ui: &mut egui::Ui,
        enabled: bool,
    ) -> bool {
        let mut select_another = false;
        theme::card(ui).inner_margin(12).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(
                translations::text(locale, "Selected project unavailable"),
                17.0,
            ));
            ui.label(translations::text(
                locale,
                "Choose another project, or restore this folder and reload.",
            ));
            let button = ui
                .add_enabled_ui(enabled, |ui| {
                    theme::primary_button(ui, translations::text(locale, "Select another project"))
                })
                .inner
                .on_disabled_hover_text(translations::text(
                    locale,
                    "Resolve the current prompt first.",
                ));
            if button.clicked() {
                select_another = true;
            }
            ui.collapsing(translations::text(locale, "Error details"), |ui| {
                egui::ScrollArea::vertical()
                    .max_height(160.0)
                    .show(ui, |ui| {
                        ui.add(egui::Label::new(&self.detail).wrap());
                    });
            });
        });
        select_another
    }

    pub(super) fn status(&self) -> String {
        self.status_for(crate::settings::Locale::English)
    }

    pub(super) fn status_for(&self, locale: crate::settings::Locale) -> String {
        let detail = match self.explanation(locale) {
            Some(message) => message,
            None => self.detail.as_str(),
        };
        format!(
            "{}: {} — {}",
            self.label,
            detail,
            translations::text(locale, "reload to obtain fresh state")
        )
    }

    fn explanation(&self, locale: crate::settings::Locale) -> Option<&'static str> {
        if self.unknown {
            return None;
        }
        let message = if self.detail.starts_with("Hub is not reachable") {
            "Local AI Hub isn't responding."
        } else if self.selected_project_unavailable {
            "The requested project path could not be found."
        } else if self
            .detail
            .contains("repository scope changed during task paging")
        {
            "Couldn't verify the selected project's current state."
        } else {
            return None;
        };
        Some(translations::text(locale, message))
    }

    pub(super) fn estimated_bytes(&self) -> usize {
        self.label.len() + self.detail.len()
    }

    /// Returns a request to reload the view's normal read, not the failed command.
    pub(super) fn render(
        &self,
        locale: crate::settings::Locale,
        ui: &mut egui::Ui,
        enabled: bool,
    ) -> bool {
        let mut reload = false;
        theme::card(ui).inner_margin(12).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.colored_label(
                    if self.unknown {
                        ui.visuals().warn_fg_color
                    } else {
                        ui.visuals().error_fg_color
                    },
                    egui::RichText::new(if self.unknown {
                        translations::text(locale, "Outcome needs checking")
                    } else {
                        translations::text(locale, "Request failed")
                    })
                    .strong(),
                );
                ui.label(&self.label);
            });
            let explanation = self.explanation(locale);
            let summary = explanation.map_or_else(
                || {
                    self.detail
                        .split_whitespace()
                        .collect::<Vec<_>>()
                        .join(" ")
                        .chars()
                        .take(220)
                        .collect()
                },
                str::to_owned,
            );
            ui.add(egui::Label::new(summary).wrap());
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        enabled,
                        egui::Button::new(translations::text(locale, "Reload current view")),
                    )
                    .on_hover_text(translations::text(
                        locale,
                        "Read current state. This does not repeat the failed operation.",
                    ))
                    .clicked()
                {
                    reload = true;
                }
                if self.unknown {
                    ui.small(translations::text(
                        locale,
                        "Check what happened before repeating this operation.",
                    ));
                }
            });
            if explanation.is_some()
                || self.detail.chars().count() > 220
                || self.detail.contains('\n')
            {
                ui.collapsing(translations::text(locale, "Error details"), |ui| {
                    egui::ScrollArea::vertical()
                        .max_height(160.0)
                        .show(ui, |ui| {
                            ui.add(egui::Label::new(&self.detail).wrap());
                        });
                });
            }
        });
        reload
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn compact_input(events: Vec<egui::Event>) -> egui::RawInput {
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 500.0),
            )),
            events,
            ..Default::default()
        }
    }

    fn home() -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/workspace/project".into();
        app.scope_id = 10;
        app.install.root = PathBuf::from("/nonexistent-home-feedback-test-installation");
        app
    }

    fn queue_failure(app: &mut Desktop, label: &str, error: &str, scope_id: u64) {
        app.next_request_id += 1;
        let request_id = app.next_request_id;
        let (sender, receiver) = mpsc::channel();
        app.operation_views.insert(request_id, app.view_id);
        app.operations.push(RunningOperation {
            request_id,
            scope_id,
            key: format!("test:{label}"),
            conflict_scope: app.repo.clone(),
            label: label.into(),
            mutating: label != "Overview",
            lifecycle_restart: false,
            receiver,
        });
        app.sync_busy();
        sender
            .send(Completed {
                request_id,
                scope_id,
                view_id: app.view_id,
                label: label.into(),
                result: Err(error.into()),
                probe: false,
                live: false,
            })
            .unwrap();
    }

    #[test]
    fn failures_redact_credentials_and_bound_text_before_display_or_status() {
        let failure = Failure::new("Save contract", "Request failed --token private-marker");
        assert!(!failure.status().contains("private-marker"));
        let long = Failure::new(&"ž".repeat(500), &"é".repeat(8_000));
        assert_eq!(long.label.chars().count(), 161);
        assert_eq!(long.detail.chars().count(), 4_001);
        assert!(Failure::new("Save", "OUTCOME UNKNOWN after timeout").unknown);
    }

    #[test]
    fn known_read_failures_use_plain_language_and_keep_technical_details_available() {
        for (locale, detail, expected, details) in [
            (
                crate::settings::Locale::English,
                "Hub is not reachable. Start Hub first.",
                "Local AI Hub isn't responding.",
                "Error details",
            ),
            (
                crate::settings::Locale::Czech,
                "repository scope changed during task paging",
                "Aktuální stav vybraného projektu se nepodařilo ověřit.",
                "Podrobnosti chyby",
            ),
        ] {
            let failure = Failure::new("Work", detail);
            assert!(failure.status_for(locale).contains(expected));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| {
                assert!(!failure.render(locale, ui, true));
            });
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .flat_map(|(_, node)| [node.label(), node.value()])
                .flatten()
                .collect();
            assert!(labels.contains(&expected));
            assert!(labels.contains(&details));
            assert!(!labels.contains(&detail));
        }
    }

    #[test]
    fn selected_project_missing_error_is_localized_and_matches_its_exact_root() {
        let detail =
            "[WinError 3] The system cannot find the path specified: 'C:\\staging\\project'";
        let failure = Failure::new("Knowledge catalog", detail);
        assert!(failure.selected_project_unavailable_for("C:\\staging\\project"));
        assert!(!failure.selected_project_unavailable_for("C:\\staging\\other"));
        assert!(!failure.selected_project_unavailable_for("C:\\staging"));
        assert!(!failure.selected_project_unavailable_for("project"));

        for (locale, expected, raw) in [
            (
                crate::settings::Locale::English,
                "The requested project path could not be found.",
                "WinError 3",
            ),
            (
                crate::settings::Locale::Czech,
                "Požadovanou cestu k projektu se nepodařilo najít.",
                "WinError 3",
            ),
        ] {
            assert!(failure.status_for(locale).contains(expected));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| {
                assert!(!failure.render(locale, ui, true));
            });
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&expected));
            assert!(!labels.contains(&raw));
            assert!(labels.contains(&"Knowledge catalog"));
            assert!(failure.detail.contains(detail));
        }

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| {
            let _ = failure.render_project_unavailable(crate::settings::Locale::English, ui, false);
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let select = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Select another project"))
                .then_some(node)
            })
            .expect("The recovery action remains accessible");
        assert!(select.is_disabled());

        let permission_error = Failure::new(
            "Knowledge catalog",
            "[WinError 5] Access is denied: 'C:\\staging\\project'",
        );
        assert!(!permission_error.selected_project_unavailable_for("C:\\staging\\project"));
        let unrelated_missing_path = Failure::new(
            "Open source",
            "[WinError 3] The system cannot find the path specified: 'C:\\staging\\project'",
        );
        assert!(!unrelated_missing_path.selected_project_unavailable_for("C:\\staging\\project"));
    }

    #[test]
    fn home_shows_current_read_and_unknown_lifecycle_failures_before_workspace_content() {
        for (label, error, expected) in [
            ("Overview", "Hub is not reachable", "Request failed"),
            (
                "Start Hub",
                "Connection lost; outcome unknown",
                "Outcome needs checking",
            ),
        ] {
            for current_scope in [true, false] {
                let mut app = home();
                queue_failure(&mut app, label, error, if current_scope { 10 } else { 9 });
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                theme::install(&ctx);
                let _ = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| app.render_ui(ui));
                let output =
                    crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| app.render_ui(ui));
                let tree = output.platform_output.accesskit_update.unwrap();
                let failure = tree
                    .nodes
                    .iter()
                    .find_map(|(_, node)| (node.value() == Some(expected)).then_some(node));
                if !current_scope {
                    assert!(
                        failure.is_none(),
                        "Previous workspace failure leaked into Home"
                    );
                    assert!(app.response_error.is_none());
                    assert_eq!(app.background_results.len(), 1);
                    continue;
                }
                let failure = failure.expect("Home displays the current failure");
                let failure_bounds = failure.bounds().unwrap();
                assert!(failure_bounds.y0 >= 0.0 && failure_bounds.y1 < 470.0);
                let workspace = tree
                    .nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.value() == Some(shell::repository_name(&app.repo))).then_some(node)
                    })
                    .expect("Home workspace follows feedback");
                assert!(failure_bounds.y1 < workspace.bounds().unwrap().y0);
                let reload = tree
                    .nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some("Reload current view"))
                        .then_some(node)
                    })
                    .expect("Home exposes the ordinary read action");
                assert!(!reload.is_disabled());
                assert!(reload.bounds().unwrap().y1 < 470.0);
                assert!(
                    app.operations.is_empty(),
                    "Showing feedback must not dispatch a request"
                );
            }
        }
    }

    #[test]
    fn home_reload_after_unknown_lifecycle_outcome_only_queues_the_normal_read() {
        let mut app = home();
        app.response_error = Some(Failure::new(
            "Start Hub",
            "Connection lost; outcome unknown",
        ));
        let (sender, receiver) = mpsc::channel();
        let (key, mutating) = request_operation_key(&app.current_read_request());
        assert!(!mutating);
        app.next_request_id = 20;
        app.operation_views.insert(20, app.view_id);
        app.operations.push(RunningOperation {
            request_id: 20,
            scope_id: app.scope_id,
            key: key.clone(),
            conflict_scope: app.repo.clone(),
            label: "Overview".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.sync_busy();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let _ = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| app.render_ui(ui));
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Reload current view"))
                .then(|| node.bounds().unwrap())
            })
            .expect("Home reload button");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let _ = crate::run_ui_frame(
            &ctx,
            compact_input(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ]),
            |ui| app.render_ui(ui),
        );
        // Only the exact canonical GET-backed read can enter this queue. A
        // replayed lifecycle request would instead register a new operation.
        assert!(app.deferred_read_refresh.is_some());
        assert_eq!(app.next_request_id, 20);
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].key, key);
        assert!(!app.operations[0].mutating);
        drop(sender);
    }

    #[test]
    fn home_reload_stays_disabled_while_an_operation_confirmation_is_pending() {
        let mut app = home();
        app.response_error = Some(Failure::new(
            "Start Hub",
            "Connection lost; outcome unknown",
        ));
        app.pending = Some(Pending {
            label: "Stop Hub".into(),
            payload: request("lifecycle", json!({"action":"stop","confirmed":true})),
        });
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let reload = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Reload current view"))
                .then_some(node)
            })
            .expect("Home still shows feedback during confirmation");
        assert!(reload.is_disabled());
        assert_eq!(app.pending.as_ref().unwrap().label, "Stop Hub");
        assert!(app.operations.is_empty());
        assert!(app.deferred_read_refresh.is_none());
    }
}
