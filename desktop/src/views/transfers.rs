use super::super::*;

impl Desktop {
    pub(super) fn transfers(&mut self, ui: &mut egui::Ui, _ctx: &egui::Context) {
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(ui, "Archive location", "Choose an existing ZIP to import, or a new file for an export.");
            let label = ui.label("ZIP path (export requires a new file)");
            ui.add(egui::TextEdit::singleline(&mut self.archive_path)
                .hint_text("Choose a ZIP file or destination…")
                .desired_width(f32::INFINITY))
                .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                if ui.button("Choose ZIP to import…").clicked() {
                    if let Some(path) = rfd::FileDialog::new().add_filter("ZIP archive", &["zip"]).pick_file() {
                        self.archive_path = path.to_string_lossy().into_owned();
                    }
                }
                if ui.button("Choose export destination…").clicked() {
                    if let Some(path) = rfd::FileDialog::new().add_filter("ZIP archive", &["zip"]).save_file() {
                        self.archive_path = path.to_string_lossy().into_owned();
                    }
                }
            });
            ui.small("Import requires a selected repository root. Export destinations must not already exist.");
        });
        for (title, description, op) in [
            (
                "Export project",
                "Save the selected project's portable data to a new ZIP archive.",
                "bundle_export",
            ),
            (
                "Import project",
                "Restore project data from the chosen archive into the selected repository.",
                "bundle_import",
            ),
            (
                "Export encrypted diagnostics",
                "Create an encrypted diagnostics archive for investigating Hub issues.",
                "diagnostics_export",
            ),
        ] {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, title, description);
                if ui.button(title).clicked() {
                    self.confirm(title, request(op, json!({"file": self.archive_path, "root": self.repo, "confirmed": true})));
                }
            });
        }
    }
}
