//! Dedicated model inventories and exact, reviewed Ollama management.
use super::*;

#[path = "i18n/model_library.rs"]
mod translations;

const MODEL_PAGE_SIZE: usize = 50;

struct ModelListPage<'a> {
    scope_id: u64,
    view: &'a str,
    rows: &'a [Value],
    name_key: &'a str,
    group_variants: bool,
}

struct ModelLibraryGroup<'a> {
    view: &'a str,
    index: usize,
    family: &'a str,
    variants: &'a [&'a Value],
    resident: bool,
    name_key: &'a str,
}

fn model_variant_family(name: &str) -> String {
    let Some((model, tag)) = name.rsplit_once(':') else {
        return name.to_owned();
    };
    let Some((base, suffix)) = tag.split_once('-') else {
        return name.to_owned();
    };
    let marker = suffix
        .split(['-', '_'])
        .next()
        .unwrap_or_default()
        .to_ascii_lowercase();
    if [
        "128k", "256k", "512k", "it", "instruct", "chat", "q2", "q3", "q4", "q5", "q6", "q8",
        "bf16", "f16", "fp16", "fp32", "fp8", "nvfp4", "qat", "mtp", "mlx",
    ]
    .contains(&marker.as_str())
    {
        format!("{model}:{base}")
    } else {
        name.to_owned()
    }
}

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

fn model_delete_blocker(
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    name: &str,
) -> Option<&'static str> {
    if name.is_empty() {
        return Some(translations::text(
            locale,
            "Select an installed model to remove it.",
        ));
    }
    if !model_identifier_valid(name, 256) {
        return Some(translations::text(
            locale,
            "Use a model identifier such as namespace/model:tag.",
        ));
    }
    let Some(snapshot) =
        snapshot.filter(|data| data["success"] == true && data["snapshot_stale"] != true)
    else {
        return Some(translations::text(
            locale,
            "Refresh the Ollama inventory before removing a model.",
        ));
    };
    let matches: Vec<_> = snapshot["models"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["name"].as_str() == Some(name))
        .collect();
    if matches.len() != 1 {
        return Some(translations::text(
            locale,
            "Choose an exact model name from the installed inventory.",
        ));
    }
    if snapshot["running_status_available"] != true || !matches[0]["running"].is_boolean() {
        return Some(translations::text(
            locale,
            "Memory status is unavailable. Refresh before removing this model.",
        ));
    }
    if matches[0]["running"] == true {
        return Some(translations::text(
            locale,
            "This model is in memory. Wait until it is unloaded, then refresh.",
        ));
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

fn model_size_label(locale: crate::settings::Locale, bytes: &Value) -> String {
    match bytes
        .as_f64()
        .filter(|number| number.is_finite() && *number >= 0.0)
    {
        Some(bytes) if bytes >= 1024.0 * 1024.0 * 1024.0 => {
            format!("{:.2} GiB", bytes / (1024.0 * 1024.0 * 1024.0))
        }
        Some(bytes) => format!("{:.0} MiB", bytes / (1024.0 * 1024.0)),
        None => translations::text(locale, "Not reported").into(),
    }
}

fn model_number_label(locale: crate::settings::Locale, value: &Value, unit: &str) -> String {
    value
        .as_f64()
        .filter(|number| number.is_finite() && *number >= 0.0)
        .map_or_else(
            || translations::text(locale, "Not reported").into(),
            |number| format!("{number:.1} {unit}"),
        )
}

fn model_memory_share(item: &Value) -> Option<f32> {
    item["gpu_fraction"]
        .as_f64()
        .filter(|number| number.is_finite() && (0.0..=1.0).contains(number))
        .map(|number| number as f32)
}

fn model_fact(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    label: &'static str,
    value: impl Into<String>,
) {
    ui.vertical(|ui| {
        ui.small(translations::text(locale, label));
        ui.add(egui::Label::new(egui::RichText::new(value.into()).strong()).wrap());
    });
}

fn model_list_page<'a>(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    filter: &mut String,
    page: ModelListPage<'a>,
) -> Vec<(String, Vec<&'a Value>)> {
    let ModelListPage {
        scope_id,
        view,
        rows,
        name_key,
        group_variants,
    } = page;
    let page_id = egui::Id::unique(("model_library_page", scope_id, view));
    let mut page = ui
        .ctx()
        .data_mut(|data| data.get_temp::<usize>(page_id))
        .unwrap_or(0);
    if !rows.is_empty() {
        ui.horizontal_wrapped(|ui| {
            let label = ui.label(translations::text(locale, "Find model"));
            let response = ui
                .add(
                    egui::TextEdit::singleline(filter)
                        .hint_text(translations::text(locale, "Search models…"))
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
            if !filter.is_empty()
                && ui
                    .small_button(translations::text(locale, "Clear search"))
                    .clicked()
            {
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
                    && (needle.is_empty()
                        || [
                            name_key,
                            "purpose",
                            "device",
                            "parameter_size",
                            "quantization",
                            "backend",
                        ]
                        .iter()
                        .filter_map(|key| item[*key].as_str())
                        .any(|value| value.to_lowercase().contains(&needle)))
            })
        })
        .collect();
    filtered.sort_by(|left, right| {
        left[name_key]
            .as_str()
            .unwrap_or_default()
            .cmp(right[name_key].as_str().unwrap_or_default())
    });
    let mut groups: Vec<(String, Vec<&Value>)> = Vec::new();
    for item in filtered {
        let name = item[name_key].as_str().unwrap_or_default();
        let family = if group_variants {
            model_variant_family(name)
        } else {
            name.to_owned()
        };
        if let Some((_, variants)) = groups.iter_mut().find(|(key, _)| key.as_str() == family) {
            variants.push(item);
        } else {
            groups.push((family, vec![item]));
        }
    }
    groups.sort_by(|left, right| left.0.cmp(&right.0));
    for (_, variants) in &mut groups {
        variants.sort_by(|left, right| {
            left[name_key]
                .as_str()
                .unwrap_or_default()
                .cmp(right[name_key].as_str().unwrap_or_default())
        });
    }
    let count = groups.len();
    page = page.min(count.saturating_sub(1) / MODEL_PAGE_SIZE);
    ui.horizontal_wrapped(|ui| {
        let reported_label = if group_variants {
            "Model families · {count}"
        } else {
            "Models reported · {count}"
        };
        let reported =
            translations::text(locale, reported_label).replace("{count}", &count.to_string());
        ui.small(if needle.is_empty() {
            reported
        } else {
            let matches = translations::text(locale, "Matches · {count}")
                .replace("{count}", &count.to_string());
            format!("{matches} / {reported}")
        });
        if group_variants {
            ui.small(
                translations::text(locale, "Variants · {count}")
                    .replace("{count}", &rows.len().to_string()),
            );
        }
        if count > MODEL_PAGE_SIZE {
            if ui
                .add_enabled(
                    page > 0,
                    egui::Button::new(translations::text(locale, "Previous models")),
                )
                .clicked()
            {
                page = page.saturating_sub(1);
            }
            ui.small(format!(
                "{} {} / {}",
                translations::text(locale, "Page"),
                page + 1,
                count.div_ceil(MODEL_PAGE_SIZE)
            ));
            if ui
                .add_enabled(
                    (page + 1) * MODEL_PAGE_SIZE < count,
                    egui::Button::new(translations::text(locale, "Next models")),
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
            translations::text(locale, "No matching models"),
            translations::text(locale, "Clear the search or try another model name."),
        );
    }
    ui.ctx().data_mut(|data| data.insert_temp(page_id, page));
    groups
        .into_iter()
        .skip(page * MODEL_PAGE_SIZE)
        .take(MODEL_PAGE_SIZE)
        .collect()
}

impl Desktop {
    pub(crate) fn model_detail_actions(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        record: &Value,
    ) -> bool {
        let resident = match self.current() {
            "Model inventory" => false,
            "Resident inventory" => true,
            _ => return false,
        };
        let name_key = if resident { "name" } else { "id" };
        let Some(name) = record[name_key].as_str() else {
            return false;
        };
        if self.model_benchmark_button(ui, name).clicked() {
            self.open_model_destination(ctx, "Benchmark", Some(name));
            return true;
        }
        if resident {
            self.model_residency_facts(ui, record);
        }
        false
    }

    fn model_benchmark_button(&self, ui: &mut egui::Ui, name: &str) -> egui::Response {
        ui.add_enabled(
            self.can_navigate() && model_identifier_valid(name, 160),
            egui::Button::new(translations::text(self.locale, "Benchmark…")),
        )
        .on_hover_text(translations::text(
            self.locale,
            "Open a benchmark with this model selected. Inference starts only after review.",
        ))
        .on_disabled_hover_text(translations::text(
            self.locale,
            "This reported name cannot be used as a benchmark model identifier.",
        ))
    }

    fn model_library_group(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        group: ModelLibraryGroup<'_>,
        destination: &mut Option<(&'static str, Option<String>)>,
    ) {
        let ModelLibraryGroup {
            view,
            index,
            family,
            variants,
            resident,
            name_key,
        } = group;
        let mut weight_groups: Vec<(String, Vec<&Value>)> = Vec::new();
        for item in variants {
            let name = item[name_key].as_str().unwrap_or_default();
            let digest = item["digest"]
                .as_str()
                .filter(|value| {
                    value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit())
                })
                .map(str::to_ascii_lowercase)
                .unwrap_or_else(|| format!("name:{name}"));
            if let Some((_, aliases)) = weight_groups.iter_mut().find(|(key, _)| key == &digest) {
                aliases.push(item);
            } else {
                weight_groups.push((digest, vec![item]));
            }
        }
        let has_variants = variants.len() > 1 || weight_groups.len() > 1;
        if !resident && has_variants {
            let label = format!(
                "{family} · {} {} · {} {}",
                variants.len(),
                translations::text(self.locale, "Tags"),
                weight_groups.len(),
                translations::text(self.locale, "Weight sets"),
            );
            egui::CollapsingHeader::new(label)
                .id_salt((view, index, family))
                .show(ui, |ui| {
                    for (_, aliases) in &weight_groups {
                        self.model_library_cards(ui, ctx, aliases, resident, name_key, destination);
                    }
                });
        } else {
            for (_, aliases) in &weight_groups {
                self.model_library_cards(ui, ctx, aliases, resident, name_key, destination);
            }
        }
        ui.add_space(6.0);
    }

    fn model_library_cards(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        variants: &[&Value],
        resident: bool,
        name_key: &str,
        destination: &mut Option<(&'static str, Option<String>)>,
    ) {
        for item in variants {
            let name = item[name_key].as_str().unwrap_or_default();
            let status = if resident {
                "In memory"
            } else {
                "Reported in library"
            };
            let source = ["source", "provider", "backend"]
                .into_iter()
                .find_map(|key| item[key].as_str().filter(|value| !value.trim().is_empty()))
                .unwrap_or(translations::text(self.locale, "Not reported"));
            let model_memory = model_size_label(self.locale, &item["size_bytes"]);
            let gpu_memory = model_size_label(self.locale, &item["vram_bytes"]);
            let utilization = if resident {
                format!(
                    "{}: {model_memory}\n{}: {gpu_memory}",
                    translations::text(self.locale, "Model memory"),
                    translations::text(self.locale, "GPU memory"),
                )
            } else {
                translations::text(self.locale, "Not loaded").to_owned()
            };
            let share = if resident {
                model_memory_share(item)
            } else {
                None
            };

            ui.push_id(("model_library_row", name), |ui| {
                if ui.available_width() >= 900.0 {
                    ui.columns(5, |columns| {
                        columns[0].add(egui::Label::new(theme::title(name, 15.0)).wrap());
                        let status_accent = theme::accent(&columns[1]);
                        theme::badge(
                            &mut columns[1],
                            translations::text(self.locale, status),
                            status_accent,
                        );
                        columns[2].label(source);
                        columns[3].vertical(|ui| {
                            ui.label(egui::RichText::new(&utilization).strong());
                            if let Some(share) = share {
                                ui.add(
                                    egui::ProgressBar::new(share)
                                        .desired_width(ui.available_width())
                                        .text(format!("{:.0}%", share * 100.0)),
                                )
                                .on_hover_text(translations::text(
                                    self.locale,
                                    "Reported model memory placement, not GPU utilization.",
                                ));
                            }
                        });
                        columns[4].horizontal_wrapped(|ui| {
                            if theme::primary_button(ui, translations::text(self.locale, "Details"))
                                .clicked()
                            {
                                self.record_detail = Some((**item).clone());
                            }
                            if self.model_benchmark_button(ui, name).clicked() {
                                *destination = Some(("Benchmark", Some(name.to_owned())));
                            }
                            if ui
                                .small_button(translations::text(self.locale, "Copy name"))
                                .clicked()
                            {
                                ctx.copy_text(name.into());
                            }
                        });
                    });
                } else {
                    ui.vertical(|ui| {
                        ui.horizontal_wrapped(|ui| {
                            ui.weak(translations::text(self.locale, "Model"));
                            ui.add(egui::Label::new(theme::title(name, 15.0)).wrap());
                        });
                        ui.horizontal_wrapped(|ui| {
                            ui.weak(translations::text(self.locale, "Action"));
                            if theme::primary_button(ui, translations::text(self.locale, "Details"))
                                .clicked()
                            {
                                self.record_detail = Some((**item).clone());
                            }
                            if self.model_benchmark_button(ui, name).clicked() {
                                *destination = Some(("Benchmark", Some(name.to_owned())));
                            }
                            if ui
                                .small_button(translations::text(self.locale, "Copy name"))
                                .clicked()
                            {
                                ctx.copy_text(name.into());
                            }
                        });
                        ui.horizontal_wrapped(|ui| {
                            ui.weak(translations::text(self.locale, "State"));
                            theme::badge(
                                ui,
                                translations::text(self.locale, status),
                                theme::accent(ui),
                            );
                            ui.weak(translations::text(self.locale, "Source"));
                            ui.label(source);
                        });
                        ui.horizontal_wrapped(|ui| {
                            ui.weak(translations::text(self.locale, "Utilization"));
                            ui.label(&utilization);
                        });
                        if let Some(share) = share {
                            ui.add(
                                egui::ProgressBar::new(share)
                                    .desired_width(ui.available_width())
                                    .text(format!("{:.0}%", share * 100.0)),
                            )
                            .on_hover_text(translations::text(
                                self.locale,
                                "Reported model memory placement, not GPU utilization.",
                            ));
                        }
                    });
                }

                egui::CollapsingHeader::new(translations::text(self.locale, "More details"))
                    .id_salt(("model_library_details", name))
                    .show(ui, |ui| {
                        let reported_fact = |key: &str| {
                            item[key]
                                .as_str()
                                .filter(|value| !value.trim().is_empty())
                                .unwrap_or(translations::text(self.locale, "Not reported"))
                        };
                        let facts = [
                            ("Purpose", reported_fact("purpose")),
                            ("Device", reported_fact("device")),
                            ("Parameters", reported_fact("parameter_size")),
                            ("Quantization", reported_fact("quantization")),
                        ];
                        ui.horizontal_wrapped(|ui| {
                            for (label, value) in facts {
                                model_fact(ui, self.locale, label, value.to_owned());
                            }
                        });
                        if resident {
                            self.model_residency_facts(ui, item);
                        }
                    });
                ui.separator();
            });
        }
        if variants.len() > 1 {
            theme::badge(
                ui,
                &translations::text(self.locale, "Same weights · {count} tags")
                    .replace("{count}", &variants.len().to_string()),
                theme::muted(ui),
            );
        }
    }

    fn model_residency_facts(&self, ui: &mut egui::Ui, item: &Value) {
        let context = item["context_length"].as_u64().map_or_else(
            || translations::text(self.locale, "Not reported").into(),
            |tokens| format!("{tokens} {}", translations::text(self.locale, "tokens")),
        );
        ui.horizontal_wrapped(|ui| {
            model_fact(
                ui,
                self.locale,
                "Memory",
                model_size_label(self.locale, &item["size_bytes"]),
            );
            model_fact(
                ui,
                self.locale,
                "GPU memory",
                model_size_label(self.locale, &item["vram_bytes"]),
            );
            model_fact(ui, self.locale, "Context", context);
            if let Some(backend) = item["backend"].as_str() {
                model_fact(ui, self.locale, "Runtime", backend.to_owned());
            }
        });
        if let Some(share) = model_memory_share(item) {
            ui.add(
                egui::ProgressBar::new(share)
                    .desired_width(ui.available_width())
                    .text(format!(
                        "{:.0} {}",
                        share * 100.0,
                        translations::text(self.locale, "% of model memory on GPU")
                    )),
            )
            .on_hover_text(translations::text(
                self.locale,
                "Reported model memory placement, not GPU utilization.",
            ));
        }
    }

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
        let routes = [
            (
                if resident {
                    translations::text(self.locale, "Installed models")
                } else {
                    translations::text(self.locale, "Loaded models")
                },
                if resident {
                    "Model inventory"
                } else {
                    "Resident inventory"
                },
            ),
            (
                translations::text(self.locale, "Routing & configuration"),
                "Model configuration",
            ),
            (
                translations::text(self.locale, "Task qualification"),
                "Capabilities",
            ),
        ];
        ui.horizontal_wrapped(|ui| {
            if ui.available_width() >= 900.0 {
                if theme::primary_button(
                    ui,
                    translations::text(self.locale, "Download or remove models"),
                )
                .clicked()
                {
                    destination = Some(("Ollama management", None));
                }
                for (label, target) in routes {
                    if theme::quiet_button(ui, label).clicked() {
                        destination = Some((target, None));
                    }
                }
            } else {
                egui::ComboBox::from_id_salt(("model_library_more_views", self.scope_id))
                    .selected_text(translations::text(self.locale, "More model actions"))
                    .show_ui(ui, |ui| {
                        if ui
                            .selectable_label(
                                false,
                                translations::text(self.locale, "Download or remove models"),
                            )
                            .clicked()
                        {
                            destination = Some(("Ollama management", None));
                        }
                        for (label, target) in routes {
                            if ui.selectable_label(false, label).clicked() {
                                destination = Some((target, None));
                            }
                        }
                    });
            }
        });
        if ui.available_width() >= 900.0 {
            ui.add_space(4.0);
            ui.add(
                egui::Label::new(
                    egui::RichText::new(if resident {
                        translations::text(self.locale, "Inspect model memory use and context size from the last runtime observation.")
                    } else {
                        translations::text(self.locale, "Models reported by the Hub. Loading, routing and task quality are shown separately.")
                    })
                    .color(theme::muted(ui)),
                )
                .wrap(),
            );
        } else {
            if !resident {
                ui.weak(translations::text(
                    self.locale,
                    "Client handshake not verified",
                ));
            }
        }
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
                        translations::text(self.locale, "Model inventory needs a refresh")
                    } else {
                        translations::text(self.locale, "Model inventory unavailable")
                    },
                    translations::text(self.locale, "Refresh to check the selected runtime and retrieve a current model inventory."),
                );
            } else {
                if state == "Partial" {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "Some runtimes could not be checked. Showing confirmed loaded models.",
                        ),
                    );
                }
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
                if rows.is_empty() && state != "Partial" {
                    theme::empty_state(
                        ui,
                        if resident {
                            translations::text(self.locale, "No models in memory")
                        } else {
                            translations::text(self.locale, "No models reported")
                        },
                        if resident {
                            translations::text(self.locale, "A model will appear when the runtime loads it. Installed models remain available in your library.")
                        } else {
                            translations::text(self.locale, "Open model management to download a model, or check the configured runtime.")
                        },
                    );
                } else if !rows.is_empty() {
                    let name_key = if resident { "name" } else { "id" };
                    let page = model_list_page(
                        ui,
                        self.locale,
                        &mut self.filter,
                        ModelListPage {
                            scope_id: self.scope_id,
                            view,
                            rows: &rows,
                            name_key,
                            group_variants: !resident,
                        },
                    );
                    if ui.available_width() >= 900.0 {
                        ui.columns(5, |columns| {
                            for (column, label) in [
                                (0, "Model"),
                                (1, "State"),
                                (2, "Source"),
                                (3, "Utilization"),
                                (4, "Action"),
                            ] {
                                columns[column].strong(translations::text(self.locale, label));
                            }
                        });
                        ui.separator();
                    }
                    for (index, (family, variants)) in page.iter().enumerate() {
                        self.model_library_group(
                            ui,
                            ctx,
                            ModelLibraryGroup {
                                view,
                                index,
                                family,
                                variants,
                                resident,
                                name_key,
                            },
                            &mut destination,
                        );
                    }
                }
            }
        } else if self.current_read_is_pending() {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(self.locale, "Loading models…"));
            });
        } else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Load your model library"),
                translations::text(
                    self.locale,
                    "Use Refresh to read the models reported by the selected runtime.",
                ),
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
                (
                    translations::text(self.locale, "All models"),
                    "Model inventory",
                ),
                (
                    translations::text(self.locale, "Loaded models"),
                    "Resident inventory",
                ),
                (
                    translations::text(self.locale, "Routing & configuration"),
                    "Model configuration",
                ),
            ] {
                if theme::quiet_button(ui, label).clicked() {
                    destination = Some(target);
                }
            }
        });
        ui.add(
            egui::Label::new(
                egui::RichText::new(ollama_inventory_status_for(self.locale, inventory.as_ref()))
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        let name_input = theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section_heading(ui, translations::text(self.locale, "Download or update a model"), translations::text(self.locale, "Enter a model name, or select one from the installed models below."));
            let label = ui.label(translations::text(self.locale, "Model name"));
            let input = ui.add(egui::TextEdit::singleline(&mut self.entity).hint_text(translations::text(self.locale, "namespace/model:tag")).desired_width(f32::INFINITY)).labelled_by(label.id);
            let name = self.entity.trim().to_owned();
            let valid = model_identifier_valid(&name, 256);
            let blocker = model_delete_blocker(self.locale, inventory.as_ref(), &name);
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(valid, egui::Button::new(translations::text(self.locale, "Review download")))
                    .on_hover_text(translations::text(self.locale, "Download this exact model through the configured Ollama service. Downloads can take several minutes."))
                    .clicked() {
                    self.confirm(translations::text(self.locale, "Download Ollama model"), request("model_manage", json!({"action":"pull", "model":name, "confirmed":true})));
                }
                if ui.add_enabled(blocker.is_none(), egui::Button::new(translations::text(self.locale, "Remove model…")))
                    .on_disabled_hover_text(blocker.unwrap_or_default()).clicked() {
                    self.confirm(translations::text(self.locale, "Delete Ollama model"), request("model_manage", json!({"action":"delete", "model":name, "confirmed":true})));
                }
            });
            if !name.is_empty() && !valid {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Use a model identifier such as namespace/model:tag."));
            } else if let Some(reason) = blocker {
                ui.add(egui::Label::new(egui::RichText::new(reason).small().color(theme::muted(ui))).wrap());
            }
            input
        }).inner;
        if let Some(data) = inventory.as_ref().filter(|data| data["success"] == true) {
            if let Some(rows) = data["models"].as_array() {
                ui.add_space(8.0);
                theme::section_heading(ui, translations::text(self.locale, "Installed in Ollama"), translations::text(self.locale, "Select a model to manage its download. Removal is available only after memory status is verified."));
                let page = model_list_page(
                    ui,
                    self.locale,
                    &mut self.filter,
                    ModelListPage {
                        scope_id: self.scope_id,
                        view: "Ollama management",
                        rows,
                        name_key: "name",
                        group_variants: false,
                    },
                );
                for (index, (_, group)) in page.iter().enumerate() {
                    let Some(item) = group.first() else {
                        continue;
                    };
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
                    let state = match running {
                        Some(true) => translations::text(self.locale, "In memory"),
                        Some(false) => translations::text(self.locale, "Not loaded"),
                        None => translations::text(self.locale, "Memory status unknown"),
                    };
                                    theme::badge(
                                        ui,
                        state,
                                        if running == Some(true) {
                                            theme::accent(ui)
                                        } else {
                                            theme::muted(ui)
                                        },
                                    );
                                    ui.small(format!(
                                        "{}: {}",
                                        translations::text(self.locale, "Download size"),
                                            model_number_label(self.locale, &item["size_gb"], "GiB")
                                    ));
                                    if running == Some(true) {
                                        ui.small(format!(
                                            "{}: {}",
                                            translations::text(self.locale, "GPU memory"),
                                            model_number_label(self.locale, &item["vram_mb"], "MiB")
                                        ));
                                    }
                                });
                                ui.horizontal_wrapped(|ui| {
                                    if ui
                                        .selectable_label(
                                            selected,
                                            if selected { translations::text(self.locale, "Selected") } else { translations::text(self.locale, "Select model") },
                                        )
                                        .on_hover_text(translations::text(self.locale, "Fill the model name and return to its download and removal controls."))
                                        .clicked()
                                    {
                                        self.entity = name.into();
                                        name_input.request_focus();
                                        name_input.scroll_to_me(Some(egui::Align::Min));
                                    }
                                    if ui.button(translations::text(self.locale, "Copy name")).clicked() {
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
