//! Dedicated model inventories and exact, reviewed Ollama management.
use super::*;

const MODEL_PAGE_SIZE: usize = 50;

fn model_identifier_valid(name: &str, limit: usize) -> bool {
    !name.is_empty()
        && name.len() <= limit
        && name.as_bytes()[0].is_ascii_alphanumeric()
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"_.:/-".contains(&byte))
        && !name.contains("..")
        && !name.contains("//")
        && !name.ends_with(['/', ':'])
}

fn model_delete_blocker(snapshot: Option<&Value>, name: &str) -> Option<&'static str> {
    if name.is_empty() {
        return Some("Select an installed model to remove it.");
    }
    if !model_identifier_valid(name, 256) {
        return Some("Use a model identifier such as namespace/model:tag.");
    }
    let Some(snapshot) =
        snapshot.filter(|data| data["success"] == true && data["snapshot_stale"] != true)
    else {
        return Some("Refresh the Ollama inventory before removing a model.");
    };
    let matches: Vec<_> = snapshot["models"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["name"].as_str() == Some(name))
        .collect();
    if matches.len() != 1 {
        return Some("Choose an exact model name from the installed inventory.");
    }
    if snapshot["running_status_available"] != true || !matches[0]["running"].is_boolean() {
        return Some("Memory status is unavailable. Refresh before removing this model.");
    }
    if matches[0]["running"] == true {
        return Some("This model is in memory. Wait until it is unloaded, then refresh.");
    }
    None
}

fn model_residency_state(snapshot: &Value) -> &'static str {
    let state = crate::summary::resident_inventory(snapshot);
    if state == "Stale" {
        return state;
    }
    if snapshot["ollama_online"] == false
        || snapshot["online"] == false
        || (snapshot["success"] == false
            && snapshot["dependency_status"]["runtime.loaded_model_details"]["degraded"] != false)
        || ["runtime.online", "runtime.loaded_model_details"]
            .iter()
            .any(|key| snapshot["dependency_status"][*key]["degraded"] == true)
    {
        return "Unknown";
    }
    state
}

fn model_size_label(bytes: &Value) -> String {
    match bytes
        .as_f64()
        .filter(|number| number.is_finite() && *number >= 0.0)
    {
        Some(bytes) if bytes >= 1024.0 * 1024.0 * 1024.0 => {
            format!("{:.2} GiB", bytes / (1024.0 * 1024.0 * 1024.0))
        }
        Some(bytes) => format!("{:.0} MiB", bytes / (1024.0 * 1024.0)),
        None => "Not reported".into(),
    }
}

fn model_number_label(value: &Value, unit: &str) -> String {
    value
        .as_f64()
        .filter(|number| number.is_finite() && *number >= 0.0)
        .map_or_else(
            || "Not reported".into(),
            |number| format!("{number:.1} {unit}"),
        )
}

fn model_memory_share(item: &Value) -> Option<f32> {
    item["gpu_fraction"]
        .as_f64()
        .filter(|number| number.is_finite() && (0.0..=1.0).contains(number))
        .map(|number| number as f32)
}

fn model_fact(ui: &mut egui::Ui, label: &str, value: impl Into<String>) {
    ui.vertical(|ui| {
        ui.small(label);
        ui.add(egui::Label::new(egui::RichText::new(value.into()).strong()).wrap());
    });
}

fn model_list_page<'a>(
    ui: &mut egui::Ui,
    scope_id: u64,
    view: &str,
    filter: &mut String,
    rows: &'a [Value],
    name_key: &str,
) -> Vec<&'a Value> {
    let page_id = egui::Id::unique(("model_library_page", scope_id, view));
    let mut page = ui
        .ctx()
        .data_mut(|data| data.get_temp::<usize>(page_id))
        .unwrap_or(0);
    if !rows.is_empty() {
        ui.horizontal_wrapped(|ui| {
            let label = ui.label("Find model");
            let response = ui
                .add(
                    egui::TextEdit::singleline(filter)
                        .hint_text("Search model names…")
                        .desired_width(ui.available_width().clamp(100.0, 320.0)),
                )
                .labelled_by(label.id);
            if ui
                .ctx()
                .input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F))
            {
                response.request_focus();
            }
            if response.changed() {
                page = 0;
            }
            if !filter.is_empty() && ui.small_button("Clear search").clicked() {
                filter.clear();
                page = 0;
            }
        });
    }
    let needle = filter.trim().to_lowercase();
    let mut filtered: Vec<_> = rows
        .iter()
        .filter(|item| {
            item[name_key].as_str().is_some_and(|name| {
                !name.trim().is_empty()
                    && (needle.is_empty() || name.to_lowercase().contains(&needle))
            })
        })
        .collect();
    filtered.sort_by(|left, right| {
        left[name_key]
            .as_str()
            .unwrap_or_default()
            .cmp(right[name_key].as_str().unwrap_or_default())
    });
    let count = filtered.len();
    page = page.min(count.saturating_sub(1) / MODEL_PAGE_SIZE);
    ui.horizontal_wrapped(|ui| {
        ui.small(if count == rows.len() {
            format!("{count} models in this observation")
        } else {
            format!("{count} matching models · {} reported", rows.len())
        });
        if count > MODEL_PAGE_SIZE {
            if ui
                .add_enabled(page > 0, egui::Button::new("Previous models"))
                .clicked()
            {
                page = page.saturating_sub(1);
            }
            ui.small(format!(
                "Page {} of {}",
                page + 1,
                count.div_ceil(MODEL_PAGE_SIZE)
            ));
            if ui
                .add_enabled(
                    (page + 1) * MODEL_PAGE_SIZE < count,
                    egui::Button::new("Next models"),
                )
                .clicked()
            {
                page += 1;
            }
        }
    });
    if !rows.is_empty() && count == 0 {
        theme::empty_state(
            ui,
            "No matching models",
            "Clear the search or try another model name.",
        );
    }
    ui.ctx().data_mut(|data| data.insert_temp(page_id, page));
    filtered
        .into_iter()
        .skip(page * MODEL_PAGE_SIZE)
        .take(MODEL_PAGE_SIZE)
        .collect()
}

impl Desktop {
    fn open_model_destination(&mut self, ctx: &egui::Context, target: &str, model: Option<&str>) {
        let Some((page, view)) = view_destination(target) else {
            return;
        };
        if !self.navigate(page, view) {
            return;
        }
        if let Some(model) = model {
            if target == "Benchmark" {
                self.benchmark_model = model.into();
                self.benchmark_operation = "Hardware benchmark".into();
            } else if target == "Ollama management" {
                self.entity = model.into();
            }
        }
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique(("workspace_panel", self.scope_id, target)),
                true,
            )
        });
        self.raw_view = false;
        self.read_after_navigation(ctx);
    }

    pub(super) fn model_library(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let resident = self.current() == "Resident inventory";
        let view = self.current();
        let mut destination = None;
        ui.horizontal_wrapped(|ui| {
            if theme::primary_button(ui, "Download or remove models").clicked() {
                destination = Some(("Ollama management", None));
            }
            for (label, target) in [
                (
                    if resident {
                        "Installed models"
                    } else {
                        "Loaded models"
                    },
                    if resident {
                        "Model inventory"
                    } else {
                        "Resident inventory"
                    },
                ),
                ("Routing & configuration", "Model configuration"),
            ] {
                if theme::quiet_button(ui, label).clicked() {
                    destination = Some((target, None));
                }
            }
        });
        ui.add_space(4.0);
        ui.add(egui::Label::new(egui::RichText::new(if resident {
            "Inspect model memory use and context size from the last runtime observation."
        } else {
            "Models reported by the Hub. Loading, routing and task quality are shown separately."
        }).color(theme::muted(ui))).wrap());
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == view);
        if let Some(data) = snapshot {
            let state = if data["snapshot_stale"] == true {
                "Stale"
            } else if resident {
                model_residency_state(data)
            } else if data["success"] == false {
                "Unavailable"
            } else if data["data"].is_array() {
                "Reported"
            } else {
                "Unknown"
            };
            if matches!(state, "Unknown" | "Unavailable" | "Stale") {
                theme::empty_state(
                    ui,
                    if state == "Stale" {
                        "Model inventory needs a refresh"
                    } else {
                        "Model inventory unavailable"
                    },
                    "Refresh to check the selected runtime and retrieve a current model inventory.",
                );
            } else {
                // Some backends report names before detailed memory measurements.
                // Retain those names and leave measurements explicitly unavailable.
                let mut rows = if resident {
                    data["loaded_model_details"]
                        .as_array()
                        .cloned()
                        .unwrap_or_default()
                } else {
                    data["data"].as_array().cloned().unwrap_or_default()
                };
                if resident {
                    for name in data["loaded_models"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(Value::as_str)
                    {
                        if !rows.iter().any(|row| row["name"].as_str() == Some(name)) {
                            rows.push(json!({"name":name}));
                        }
                    }
                }
                if rows.is_empty() {
                    theme::empty_state(
                        ui,
                        if resident {
                            "No models in memory"
                        } else {
                            "No models reported"
                        },
                        if resident {
                            "A model will appear when the runtime loads it. Installed models remain available in your library."
                        } else {
                            "Open model management to download a model, or check the configured runtime."
                        },
                    );
                } else {
                    let name_key = if resident { "name" } else { "id" };
                    let page =
                        model_list_page(ui, self.scope_id, view, &mut self.filter, &rows, name_key);
                    for (index, item) in page.iter().enumerate() {
                        let name = item[name_key].as_str().unwrap_or_default();
                        ui.push_id((view, index, name), |ui| {
                            theme::card(ui).inner_margin(14).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.add(egui::Label::new(theme::title(name, 16.0)).wrap());
                                ui.horizontal_wrapped(|ui| {
                                    theme::badge(ui, if resident { "In memory" } else { "Reported in library" }, theme::accent(ui));
                                    for key in ["parameter_size", "quantization"] {
                                        if let Some(value) = item[key].as_str().filter(|value| !value.is_empty()) {
                                            ui.small(value);
                                        }
                                    }
                                });
                                if resident {
                                    ui.horizontal_wrapped(|ui| {
                                        model_fact(ui, "Memory", model_size_label(&item["size_bytes"]));
                                        model_fact(ui, "GPU memory", model_size_label(&item["vram_bytes"]));
                                        model_fact(ui, "Context", item["context_length"].as_u64().map_or_else(|| "Not reported".into(), |tokens| format!("{tokens} tokens")));
                                    });
                                    if let Some(share) = model_memory_share(item) {
                                        ui.add(egui::ProgressBar::new(share).desired_width(ui.available_width()).text(format!("{:.0}% of model memory on GPU", share * 100.0)))
                                            .on_hover_text("Reported model memory placement, not GPU utilization.");
                                    }
                                }
                                ui.horizontal_wrapped(|ui| {
                                    if ui.button("Copy name").clicked() {
                                        ctx.copy_text(name.into());
                                    }
                                    if ui.add_enabled(model_identifier_valid(name, 160), egui::Button::new("Benchmark…"))
                                        .on_hover_text("Open a benchmark with this model selected. Inference starts only after review.")
                                        .on_disabled_hover_text("This reported name cannot be used as a benchmark model identifier.")
                                        .clicked() {
                                        destination = Some(("Benchmark", Some(name.to_owned())));
                                    }
                                    if ui.button("Details").clicked() {
                                        self.record_detail = Some((**item).clone());
                                    }
                                });
                            });
                        });
                        ui.add_space(6.0);
                    }
                }
            }
        } else if self.current_read_is_pending() {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label("Loading models…");
            });
        } else {
            theme::empty_state(
                ui,
                "Load your model library",
                "Use Refresh to read the models reported by the selected runtime.",
            );
        }
        if let Some((target, model)) = destination {
            self.open_model_destination(ctx, target, model.as_deref());
        }
    }

    pub(super) fn ollama_management(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let inventory = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Ollama management")
            .cloned();
        let mut destination = None;
        ui.horizontal_wrapped(|ui| {
            for (label, target) in [
                ("All models", "Model inventory"),
                ("Loaded models", "Resident inventory"),
                ("Routing & configuration", "Model configuration"),
            ] {
                if theme::quiet_button(ui, label).clicked() {
                    destination = Some(target);
                }
            }
        });
        ui.add(
            egui::Label::new(
                egui::RichText::new(ollama_inventory_status(inventory.as_ref()))
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        let name_input = theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section_heading(ui, "Download or update a model", "Enter a model name, or select one from the installed models below.");
            let label = ui.label("Model name");
            let input = ui.add(egui::TextEdit::singleline(&mut self.entity).hint_text("namespace/model:tag").desired_width(f32::INFINITY)).labelled_by(label.id);
            let name = self.entity.trim().to_owned();
            let valid = model_identifier_valid(&name, 256);
            let blocker = model_delete_blocker(inventory.as_ref(), &name);
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(valid, egui::Button::new("Review download"))
                    .on_hover_text("Download this exact model through the configured Ollama service. Downloads can take several minutes.")
                    .clicked() {
                    self.confirm("Download Ollama model", request("model_manage", json!({"action":"pull", "model":name, "confirmed":true})));
                }
                if ui.add_enabled(blocker.is_none(), egui::Button::new("Remove model…"))
                    .on_disabled_hover_text(blocker.unwrap_or_default()).clicked() {
                    self.confirm("Delete Ollama model", request("model_manage", json!({"action":"delete", "model":name, "confirmed":true})));
                }
            });
            if !name.is_empty() && !valid {
                ui.colored_label(ui.visuals().warn_fg_color, "Use a model identifier such as namespace/model:tag.");
            } else if let Some(reason) = blocker {
                ui.add(egui::Label::new(egui::RichText::new(reason).small().color(theme::muted(ui))).wrap());
            }
            input
        }).inner;
        if let Some(data) = inventory.as_ref().filter(|data| data["success"] == true) {
            if let Some(rows) = data["models"].as_array() {
                ui.add_space(8.0);
                theme::section_heading(ui, "Installed in Ollama", "Select a model to manage its download. Removal is available only after memory status is verified.");
                let page = model_list_page(
                    ui,
                    self.scope_id,
                    "Ollama management",
                    &mut self.filter,
                    rows,
                    "name",
                );
                for (index, item) in page.iter().enumerate() {
                    let name = item["name"].as_str().unwrap_or_default();
                    let running = (data["running_status_available"] == true
                        && data["snapshot_stale"] != true)
                        .then_some(item["running"].as_bool())
                        .flatten();
                    ui.push_id(("ollama_model", index, name), |ui| {
                        let selected = self.entity.trim() == name;
                        theme::card(ui)
                            .inner_margin(12)
                            .stroke(if selected {
                                egui::Stroke::new(1.0, theme::accent(ui))
                            } else {
                                ui.visuals().window_stroke
                            })
                            .show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.add(egui::Label::new(theme::title(name, 15.0)).wrap());
                                ui.horizontal_wrapped(|ui| {
                                    theme::badge(
                                        ui,
                                        match running {
                                            Some(true) => "In memory",
                                            Some(false) => "Not loaded",
                                            None => "Memory status unknown",
                                        },
                                        if running == Some(true) {
                                            theme::accent(ui)
                                        } else {
                                            theme::muted(ui)
                                        },
                                    );
                                    ui.small(format!(
                                        "Download size: {}",
                                        model_number_label(&item["size_gb"], "GiB")
                                    ));
                                    if running == Some(true) {
                                        ui.small(format!(
                                            "GPU memory: {}",
                                            model_number_label(&item["vram_mb"], "MiB")
                                        ));
                                    }
                                });
                                ui.horizontal_wrapped(|ui| {
                                    if ui
                                        .selectable_label(
                                            selected,
                                            if selected { "Selected" } else { "Select model" },
                                        )
                                        .on_hover_text("Fill the model name and return to its download and removal controls.")
                                        .clicked()
                                    {
                                        self.entity = name.into();
                                        name_input.request_focus();
                                        name_input.scroll_to_me(Some(egui::Align::Min));
                                    }
                                    if ui.button("Copy name").clicked() {
                                        ctx.copy_text(name.into());
                                    }
                                });
                            });
                    });
                    ui.add_space(4.0);
                }
            }
        }
        if let Some(target) = destination {
            self.open_model_destination(ctx, target, None);
        }
    }
}

#[cfg(test)]
#[path = "models_library_tests.rs"]
mod tests;
