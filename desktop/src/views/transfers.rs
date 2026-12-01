use super::super::*;

impl Desktop {
    pub(super) fn transfers(&mut self, ui: &mut egui::Ui, _ctx: &egui::Context) {
        let project_selected = !self.repo.trim().is_empty();
        ui.horizontal_wrapped(|ui| {
            if project_selected {
                ui.label(format!("Project: {}", shell::repository_name(&self.repo)))
                    .on_hover_text(&self.repo);
            } else {
                ui.label("Choose a project to import or export its data.");
                if theme::quiet_button(ui, "Choose project…").clicked() {
                    self.choose_repository();
                }
            }
        });
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(
                ui,
                "Archive file",
                "Choose an existing ZIP to import or a new ZIP path to export.",
            );
            let label = ui.label("ZIP path");
            ui.add(
                egui::TextEdit::singleline(&mut self.archive_path)
                    .hint_text("Choose a ZIP file or destination…")
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                if ui.button("Choose ZIP to import…").clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("ZIP archive", &["zip"])
                        .pick_file()
                    {
                        self.archive_path = path.to_string_lossy().into_owned();
                    }
                }
                if ui.button("Choose export destination…").clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("ZIP archive", &["zip"])
                        .save_file()
                    {
                        self.archive_path = path.to_string_lossy().into_owned();
                    }
                }
            });
        });
        let file_selected = !self.archive_path.trim().is_empty();
        for (title, description, op) in [
            (
                "Export project",
                "Save the selected project's portable data to a new ZIP archive.",
                "bundle_export",
            ),
            (
                "Import project",
                "Restore data from the ZIP into the project shown above.",
                "bundle_import",
            ),
            (
                "Export encrypted diagnostics",
                "Save an encrypted support archive. Its password is shown in the result.",
                "diagnostics_export",
            ),
        ] {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, title, description);
                if ui.add_enabled(
                    file_selected && (project_selected || op == "diagnostics_export"),
                    egui::Button::new(title),
                ).clicked() {
                    self.confirm(title, request(op, json!({"file": self.archive_path, "root": self.repo, "confirmed": true})));
                }
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archive_actions_require_their_file_and_project_inputs() {
        let mut app = Desktop::new();
        for (root, path, expected) in [
            ("", "", [false, false, false]),
            ("", "archive.zip", [false, false, true]),
            ("/repo", "archive.zip", [true, true, true]),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            app.repo = root.into();
            app.archive_path = path.into();
            let output =
                crate::run_ui_frame(&ctx, Default::default(), |ui| app.transfers(ui, &ctx));
            let tree = output.platform_output.accesskit_update.unwrap();
            for (label, enabled) in [
                "Export project",
                "Import project",
                "Export encrypted diagnostics",
            ]
            .into_iter()
            .zip(expected)
            {
                let button = tree
                    .nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(label))
                        .then_some(node)
                    })
                    .unwrap_or_else(|| panic!("Missing archive action: {label}"));
                assert_eq!(!button.is_disabled(), enabled, "{label}");
            }
        }
    }
}
