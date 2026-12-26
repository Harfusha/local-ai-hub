//! Visible failures are observations, never an instruction to repeat a write.
use super::*;

#[path = "i18n/feedback.rs"]
mod translations;

fn is_plan_revision_conflict(label: &str, error: &str) -> bool {
    if !matches!(
        label,
        "Update plan"
            | "Edit plan task"
            | "Aktualizovat plán"
            | "Upravit úkol plánu"
    ) {
        return false;
    }
    let Some(conflict) = error
        .trim()
        .strip_prefix("Revision conflict on plan '")
    else {
        return false;
    };
    let Some((plan_id, revisions)) = conflict.split_once("': expected ") else {
        return false;
    };
    let Some((expected, current)) = revisions.split_once(", current ") else {
        return false;
    };
    !plan_id.trim().is_empty() && !expected.trim().is_empty() && !current.trim().is_empty()
}

#[derive(Clone)]
pub(super) struct Failure {
    label: String,
    detail: String,
    unknown: bool,
    plan_revision_conflict: bool,
    selected_project_unavailable: bool,
    detailed_telemetry_disabled: bool,
    incident_knowledge_unavailable: bool,
}

impl Failure {
    pub(super) fn has_label(&self, label: &str) -> bool {
        self.label == label
    }

    pub(super) fn detail(&self) -> &str {
        &self.detail
    }

    pub(super) fn outcome_unknown(&self) -> bool {
        self.unknown
    }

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
        let unknown = error.to_ascii_lowercase().contains("outcome unknown");
        Self {
            label: safe(label, 160),
            detail: safe(error, 4_000),
            unknown,
            plan_revision_conflict: !unknown && is_plan_revision_conflict(label, error),
            selected_project_unavailable: label == "Knowledge catalog"
                && error.contains("[WinError 3] The system cannot find the path specified"),
            detailed_telemetry_disabled: error.contains("Telemetry > Detailed telemetry."),
            incident_knowledge_unavailable: label == "Incident preview"
                && error.trim() == "Knowledge project is uninitialized or unavailable",
        }
    }

    pub(super) fn render_incident_knowledge_recovery(
        &self,
        locale: crate::settings::Locale,
        ui: &mut egui::Ui,
        enabled: bool,
    ) -> bool {
        if !self.incident_knowledge_unavailable {
            return false;
        }
        ui.horizontal_wrapped(|ui| {
            ui.label(translations::text(
                locale,
                "Review Knowledge for this project, then return to the incident draft. This error does not mean initialization is always required.",
            ));
            let label = translations::text(locale, "Open this project's Knowledge");
            let button = ui
                .add_enabled(enabled, egui::Button::new(label))
                .on_disabled_hover_text(translations::text(
                    locale,
                    "Resolve the current prompt first.",
                ));
            button.widget_info(|| {
                egui::WidgetInfo::labeled(egui::Role::Button, enabled, label)
            });
            button.clicked()
        })
        .inner
    }

    pub(super) fn detailed_telemetry_disabled(&self) -> bool {
        self.detailed_telemetry_disabled && !self.unknown
    }

    fn recovery_view(&self, current: &str) -> Option<&'static str> {
        if self.unknown || self.access_denied() || self.label != current
            || crate::navigation::view_destination(current).is_none()
        {
            return None;
        }
        if self.detail.trim().eq_ignore_ascii_case("internal server error") {
            return (current != "Service health").then_some("Service health");
        }
        let detail = self.detail.to_ascii_lowercase();
        if detail.contains("timed out") || detail.contains("timeout") {
            return match current {
                "Tasks" => Some("Run history"),
                "Runtime health" => None,
                _ => Some("Runtime health"),
            };
        }
        None
    }

    pub(super) fn recovery_link(
        &self,
        ui: &mut egui::Ui,
        current: &str,
        locale: crate::settings::Locale,
        enabled: bool,
    ) -> Option<(usize, usize)> {
        let target = self.recovery_view(current)?;
        let label = crate::navigation::localized_view_label(locale, target);
        if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
            crate::navigation::view_destination(target)
        } else {
            None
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
        if self.incomplete_export_download() {
            format!("{}: {}", self.display_label(locale), detail)
        } else if self.plan_revision_conflict {
            format!(
                "{}: {}",
                self.display_label(locale),
                translations::text(locale, "Plan changed")
            )
        } else {
            format!(
                "{}: {} — {}",
                self.display_label(locale),
                detail,
                translations::text(locale, "reload to obtain fresh state")
            )
        }
    }

    fn display_label(&self, locale: crate::settings::Locale) -> String {
        crate::navigation::view_destination(&self.label)
            .map(|(page, view)| crate::navigation::localized_view_label(locale, PAGES[page].1[view]).to_owned())
            .unwrap_or_else(|| self.label.clone())
    }

    fn access_denied(&self) -> bool {
        !self.unknown && matches!(
            self.detail.split(':').next().unwrap_or_default().trim(),
            "forbidden" | "permission_denied" | "access_denied"
        )
    }

    fn incomplete_export_download(&self) -> bool {
        !self.unknown
            && self.label == "Export project"
            && self.detail.trim().eq_ignore_ascii_case("Incomplete archive.")
    }

    fn explanation(&self, locale: crate::settings::Locale) -> Option<&'static str> {
        if self.detail.contains("system_commit_reserve_low") {
            return Some(translations::text(locale, "Model preparation stopped because Windows had too little available commit memory. Check memory usage before starting another model."));
        }
        if self.unknown {
            return None;
        }
        let message = if self.detailed_telemetry_disabled {
            "Detailed telemetry is off. Select Telemetry > Detailed telemetry in Settings to enable this view. Detailed telemetry may retain sensitive request content."
        } else if self.incomplete_export_download() {
            "Check the selected target, then confirm Export project again."
        } else if self.plan_revision_conflict {
            "This plan changed. Read the latest version, reapply your edits, then save again."
        } else if self.access_denied() {
            "The Hub denied this request. Check the selected project and your permissions before trying again."
        } else if self.detail.trim().eq_ignore_ascii_case("internal server error") {
            "The Hub encountered an internal error. Open Service logs in Diagnostics and check the latest errors for this request."
        } else if self.detail.starts_with("Hub is not reachable") {
            "Local AI Hub isn't responding."
        } else if self.recovery_view(&self.label) == Some("Run history") {
            "The current task list timed out. Run history shows recorded attempts and may be out of date."
        } else if self.recovery_view(&self.label) == Some("Runtime health") {
            "The Hub did not respond in time. Check the queue and running jobs."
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
            ui.set_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                let heading = if self.unknown {
                    "Outcome needs checking"
                } else if self.incomplete_export_download() {
                    "ZIP download incomplete"
                } else if self.plan_revision_conflict {
                    "Plan changed"
                } else if self.detailed_telemetry_disabled {
                    "Telemetry disabled"
                } else if self.access_denied() {
                    "Access denied"
                } else {
                    "Request failed"
                };
                ui.colored_label(
                    if self.unknown || self.detailed_telemetry_disabled {
                        ui.visuals().warn_fg_color
                    } else {
                        ui.visuals().error_fg_color
                    },
                    egui::RichText::new(translations::text(locale, heading)).strong(),
                );
                ui.label(self.display_label(locale));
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
            if !self.incomplete_export_download() && !self.plan_revision_conflict {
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
            }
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

    #[test]
    fn commit_reserve_failure_explains_memory_without_hiding_unknown_outcome() {
        let failure = Failure::new("Reason", "native_readiness: system_commit_reserve_low; outcome unknown");
        assert!(failure.outcome_unknown());
        assert!(failure.explanation(crate::settings::Locale::English).unwrap().contains("commit memory"));
        assert!(failure.explanation(crate::settings::Locale::Czech).unwrap().contains("paměti Windows"));
    }

    #[test]
    fn recovery_links_are_scoped_to_failed_reads() {
        let failure = Failure::new("Tasks", "Read timed out");
        assert_eq!(failure.recovery_view("Tasks"), Some("Run history"));
        assert_eq!(failure.recovery_view("Commands"), None);
        assert_eq!(Failure::new("Projects", "timeout").recovery_view("Projects"), Some("Runtime health"));
        assert_eq!(Failure::new("Projects", "internal server error").recovery_view("Projects"), Some("Service health"));
        for reason in ["access_denied: timeout", "timeout; outcome unknown"] {
            assert_eq!(Failure::new("Tasks", reason).recovery_view("Tasks"), None);
        }
        assert_eq!(Failure::new("Save", "timeout").recovery_view("Tasks"), None);
        assert_eq!(Failure::new("Runtime health", "timeout").recovery_view("Runtime health"), None);
    }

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
        app.installation_open = false;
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
    fn plan_revision_conflicts_are_concise_localized_and_keep_raw_details_collapsed() {
        let expected_revision = "a".repeat(64);
        let current_revision = "b".repeat(64);
        let technical = format!(
            "Revision conflict on plan 'plan_demo': expected {expected_revision}, current {current_revision}"
        );
        for (locale, label, heading, explanation, status, details) in [
            (
                crate::settings::Locale::English,
                "Update plan",
                "Plan changed",
                "This plan changed. Read the latest version, reapply your edits, then save again.",
                "Update plan: Plan changed",
                "Error details",
            ),
            (
                crate::settings::Locale::Czech,
                "Aktualizovat plán",
                "Plán se změnil",
                "Plán se změnil. Načtěte aktuální verzi, znovu proveďte úpravy a uložte je.",
                "Aktualizovat plán: Plán se změnil",
                "Podrobnosti chyby",
            ),
        ] {
            let failure = Failure::new(label, &technical);
            assert!(failure.plan_revision_conflict);
            assert!(!failure.unknown);
            assert_eq!(failure.status_for(locale), status);
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| {
                assert!(!failure.render(locale, ui, true));
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .flat_map(|(_, node)| [node.label(), node.value()])
                .flatten()
                .collect();
            assert!(labels.contains(&heading));
            assert!(labels.contains(&explanation));
            assert!(labels.contains(&details));
            assert!(!labels.contains(&"Reload current view"));
            assert!(!labels.iter().any(|label| {
                label.contains(expected_revision.as_str())
                    || label.contains(current_revision.as_str())
            }));
        }

        assert!(Failure::new("Edit plan task", &technical).plan_revision_conflict);
        assert!(Failure::new("Upravit úkol plánu", &technical).plan_revision_conflict);
        let unknown = Failure::new("Update plan", &format!("Outcome unknown: {technical}"));
        assert!(unknown.unknown);
        assert!(!unknown.plan_revision_conflict);
        let ordinary = Failure::new("Update plan", "revision conflict");
        assert!(!ordinary.plan_revision_conflict);
    }

    #[test]
    fn disabled_detailed_telemetry_is_an_actionable_warning_not_a_request_failure() {
        let detail = "In Local AI Hub Desktop Settings, select Telemetry > Detailed telemetry.";
        let failure = Failure::new("Requests", detail);
        assert!(failure.detailed_telemetry_disabled);

        for (locale, title, explanation, operation_label) in [
            (
                crate::settings::Locale::English,
                "Telemetry disabled",
                "Detailed telemetry is off. Select Telemetry > Detailed telemetry in Settings to enable this view. Detailed telemetry may retain sensitive request content.",
                "Request history",
            ),
            (
                crate::settings::Locale::Czech,
                "Telemetrie je vypnutá",
                "Toto zobrazení zapnete v Nastavení výběrem Telemetrie > Podrobná telemetrie. Podrobná telemetrie může uchovávat citlivý obsah požadavků.",
                "Historie požadavků",
            ),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| {
                assert!(!failure.render(locale, ui, true));
            });
            let explanation_shape = output
                .shapes
                .iter()
                .find_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) if text.galley.text() == explanation => {
                        Some((shape.clip_rect, text))
                    }
                    _ => None,
                })
                .expect("Localized telemetry explanation is rendered");
            assert!(
                explanation_shape.0.contains_rect(egui::Rect::from_min_size(
                    explanation_shape.1.pos,
                    explanation_shape.1.galley.size(),
                )),
                "Localized telemetry explanation must not be clipped at 800 px"
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .flat_map(|(_, node)| [node.label(), node.value()])
                .flatten()
                .collect();
            assert!(labels.contains(&title));
            assert!(labels.contains(&explanation));
            assert!(labels.contains(&operation_label));
            assert!(!labels.contains(&"Request failed"));
        }
        assert!(!Failure::new("Save", "Request failed").detailed_telemetry_disabled);
        assert!(failure
            .status_for(crate::settings::Locale::Czech)
            .starts_with("Historie požadavků:"));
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

        let denied = Failure::new("Agent swarms", "forbidden: Permission denied");
        let cs = crate::settings::Locale::Czech;
        assert!(denied.access_denied());
        assert_eq!(denied.display_label(cs), "Skupiny agentů");
        assert!(denied.status_for(cs).contains("oprávnění"));
        assert_eq!(denied.detail, "forbidden: Permission denied");
        assert!(!Failure::new("Write", "forbidden: outcome unknown").access_denied());
        let permission_error = Failure::new(
            "Knowledge catalog",
            "[WinError 5] Access is denied: 'C:\\staging\\project'",
        );
        assert!(!permission_error.selected_project_unavailable_for("C:\\staging\\project"));
        assert!(!permission_error.access_denied());
        let unrelated_missing_path = Failure::new(
            "Open source",
            "[WinError 3] The system cannot find the path specified: 'C:\\staging\\project'",
        );
        assert!(!unrelated_missing_path.selected_project_unavailable_for("C:\\staging\\project"));
    }

    #[test]
    fn incident_preview_knowledge_unavailable_offers_localized_project_recovery() {
        let failure = Failure::new(
            "Incident preview",
            "Knowledge project is uninitialized or unavailable",
        );
        assert!(failure.incident_knowledge_unavailable);
        assert!(!Failure::new(
            "Incident list",
            "Knowledge project is uninitialized or unavailable",
        )
        .incident_knowledge_unavailable);
        assert!(!Failure::new(
            "Incident preview",
            "Knowledge project is unavailable",
        )
        .incident_knowledge_unavailable);

        for (locale, explanation, action) in [
            (
                crate::settings::Locale::English,
                "Review Knowledge for this project, then return to the incident draft. This error does not mean initialization is always required.",
                "Open this project's Knowledge",
            ),
            (
                crate::settings::Locale::Czech,
                "Zkontrolujte Knowledge tohoto projektu a vraťte se ke konceptu incidentu. Tato chyba neznamená, že je vždy nutná inicializace.",
                "Otevřít Knowledge tohoto projektu",
            ),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, compact_input(vec![]), |ui| {
                assert!(!failure.render(locale, ui, true));
                assert!(!failure.render_incident_knowledge_recovery(locale, ui, true));
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            assert!(nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some(explanation)
            }));
            let button = nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(action)
                })
                .expect("Project Knowledge recovery action should be accessible");
            assert!(!button.1.is_disabled());
        }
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
