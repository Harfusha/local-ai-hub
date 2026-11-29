use super::super::*;

impl Desktop {
    pub(super) fn transfers(&mut self, ui: &mut egui::Ui, _ctx: &egui::Context) {
        ui.horizontal(|ui| {
            let label = ui.label("ZIP path (export requires a new file)");
            ui.text_edit_singleline(&mut self.archive_path)
                .labelled_by(label.id);
        });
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
        ui.small("Import requires a selected repository root. Export destinations must not already exist.");
        ui.horizontal_wrapped(|ui| {
            for (title, op) in [
                ("Export project", "bundle_export"),
                ("Import project", "bundle_import"),
                ("Export encrypted diagnostics", "diagnostics_export"),
            ] {
                if ui.button(title).clicked() {
                    self.confirm(
                        title,
                        request(
                            op,
                            json!({"file": self.archive_path,
                        "root": self.repo, "confirmed": true}),
                        ),
                    );
                }
            }
        });
    }
}
