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
    family: &'a str,
    variants: &'a [&'a Value],
    resident: bool,
    name_key: &'a str,
}

#[derive(Clone, Default)]
struct ModelLibraryFocusReturn {
    name: String,
    filter: String,
    page_names: Vec<String>,
}

fn model_library_focus_pointer_id(scope_id: u64, view: &str) -> egui::Id {
    egui::Id::unique(("model_library_return_focus", scope_id, view))
}

fn model_library_focus_return_id(scope_id: u64, view: &str, name: &str) -> egui::Id {
    egui::Id::unique(("model_library_return_focus", scope_id, view, name))
}

fn model_library_return_focus_target(
    pending: &ModelLibraryFocusReturn,
    filter: &str,
    page_names: &[String],
) -> Option<String> {
    (pending.filter == filter
        && pending.page_names == page_names
        && page_names.iter().filter(|name| *name == &pending.name).count() == 1)
        .then(|| pending.name.clone())
}

fn weight_group_summary(
    locale: crate::settings::Locale,
    variant_count: usize,
    weight_group_count: usize,
    verified_digest_count: usize,
) -> String {
    let weights = if verified_digest_count == variant_count {
        format!(
            "{} {}",
            weight_group_count,
            translations::weight_sets(locale, weight_group_count)
        )
    } else {
        translations::text(locale, "Weight set count unknown").to_owned()
    };
    format!(
        "{} {} · {weights}",
        variant_count,
        translations::tags(locale, variant_count)
    )
}

fn weight_group_badge(
    locale: crate::settings::Locale,
    group_key: &str,
    variant_count: usize,
) -> Option<String> {
    if variant_count <= 1 {
        return None;
    }
    // A name fallback keeps rows together for presentation, but does not
    // establish that different provider observations have the same weights.
    Some(if group_key.len() == 64 && group_key.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        format!(
            "{} · {} {}",
            translations::text(locale, "Same weights"),
            variant_count,
            translations::tags(locale, variant_count),
        )
    } else {
        translations::text(locale, "Weight set count unknown").to_owned()
    })
}

fn model_variant_family(name: &str) -> String {
    let Some((model, tag)) = name.rsplit_once(':') else {
        return name.to_owned();
    };
    let marker = tag
        .split(['-', '_'])
        .next()
        .unwrap_or_default()
        .to_ascii_lowercase();
    if [
        "latest", "128k", "256k", "512k", "it", "instruct", "chat", "q2", "q3", "q4",
        "q5", "q6", "q8", "bf16", "f16", "fp16", "fp32", "fp8", "nvfp4", "qat", "mtp",
        "mlx",
    ]
    .contains(&marker.as_str())
    {
        model.to_owned()
    } else {
        name.to_owned()
    }
}

fn model_inventory_totals(rows: &[Value], name_key: &str, group_variants: bool) -> (usize, usize) {
    let mut families = std::collections::HashSet::new();
    let mut variants = 0;
    for row in rows {
        let Some(name) = row[name_key]
            .as_str()
            .filter(|name| !name.trim().is_empty())
        else {
            continue;
        };
        variants += 1;
        families.insert(if group_variants {
            model_variant_family(name)
        } else {
            name.to_owned()
        });
    }
    (families.len(), variants)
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
        snapshot.filter(|data| ollama_inventory_is_current(data))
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
    // A native runner's observed inventory does not depend on Ollama reachability.
    let authoritative = snapshot["loaded_models_available"] == true
        || (snapshot["loaded_model_inventory_partial"] == true
            && snapshot["loaded_models_available"] == false);
    if (!authoritative
        && (snapshot["ollama_online"] == false
            || snapshot["online"] == false
            || snapshot["dependency_status"]["runtime.online"]["degraded"] == true))
        || (snapshot["success"] == false
            && snapshot["dependency_status"]["runtime.loaded_model_details"]["degraded"] != false)
        || snapshot["dependency_status"]["runtime.loaded_model_details"]["degraded"] == true
    {
        return "Unknown";
    }
    state
}

fn model_installation_label(item: &Value) -> &'static str {
    match item["installed"].as_bool() {
        Some(true) => "Installed",
        Some(false) => "Not installed",
        None => "Installation unverified",
    }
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
    // Both byte counters can exist without verified placement. Preserve
    // the producer's decision to withhold a GPU share in that case.
    if item["placement_observed"] == false {
        return None;
    }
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

fn group_model_rows<'a>(
    rows: &'a [Value],
    name_key: &str,
    group_variants: bool,
    needle: &str,
) -> Vec<(String, Vec<&'a Value>)> {
    // The ordered map keeps family lookup subquadratic while preserving the
    // old family order. Stable per-family sorting also preserves the original
    // row order when multiple records carry exactly the same tag.
    let mut groups = std::collections::BTreeMap::<String, Vec<&Value>>::new();
    for item in rows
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
                        .any(|value| value.to_lowercase().contains(needle)))
            })
        })
    {
        let name = item[name_key].as_str().unwrap_or_default();
        let family = if group_variants {
            model_variant_family(name)
        } else {
            name.to_owned()
        };
        groups.entry(family).or_default().push(item);
    }
    groups
        .into_iter()
        .map(|(family, mut variants)| {
            variants.sort_by(|left, right| {
                left[name_key]
                    .as_str()
                    .unwrap_or_default()
                    .cmp(right[name_key].as_str().unwrap_or_default())
            });
            (family, variants)
        })
        .collect()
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
    let (reported_count, reported_variants) =
        model_inventory_totals(rows, name_key, group_variants);
    let page_id = egui::Id::unique(("model_library_page", scope_id, view));
    let mut page = ui
        .ctx()
        .data_mut(|data| data.get_temp::<usize>(page_id))
        .unwrap_or(0);
    let groups = ui.horizontal_wrapped(|ui| {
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
        // Render the results of the filter that was just edited or cleared,
        // so the visible page and any focus-return receipt use the same query.
        let needle = filter.trim().to_lowercase();
        let groups = group_model_rows(rows, name_key, group_variants, &needle);
        let count = groups.len();
        page = page.min(count.saturating_sub(1) / MODEL_PAGE_SIZE);
        let reported_label = if group_variants {
            "Model families · {count}"
        } else {
            "Models reported · {count}"
        };
        let reported = translations::text(locale, reported_label)
            .replace("{count}", &reported_count.to_string());
        let summary = if needle.is_empty() {
            reported
        } else {
            let matches = translations::text(locale, "Matches · {count}")
                .replace("{count}", &count.to_string());
            format!("{matches} / {reported}")
        };
        theme::badge(ui, &summary, theme::series_color(ui, 2));
        if group_variants {
            let matched_variants = groups
                .iter()
                .map(|(_, variants)| variants.len())
                .sum::<usize>();
            let variants = translations::text(locale, "Variants · {count} / {total}")
                .replace("{count}", &matched_variants.to_string())
                .replace("{total}", &reported_variants.to_string());
            theme::badge(ui, &variants, theme::series_color(ui, 0));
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
            if ui
                .add_enabled(
                    (page + 1) * MODEL_PAGE_SIZE < count,
                    egui::Button::new(translations::text(locale, "Next models")),
                )
                .clicked()
            {
                page += 1;
            }
            ui.small(format!(
                "{} {} / {}",
                translations::text(locale, "Page"),
                page + 1,
                count.div_ceil(MODEL_PAGE_SIZE)
            ));
        }
        groups
    }).inner;
    if !rows.is_empty() && groups.is_empty() {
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
        if ui
            .small_button(translations::text(self.locale, "Copy name"))
            .clicked()
        {
            ctx.copy_text(name.into());
        }
        if self.model_benchmark_button(ui, name, false).clicked() {
            self.open_model_destination(ctx, "Benchmark", Some(name));
            return true;
        }
        ui.horizontal_wrapped(|ui| {
            for (label, key) in [
                ("Purpose", "purpose"),
                ("Device", "device"),
                ("Parameters", "parameter_size"),
                ("Quantization", "quantization"),
            ] {
                if let Some(value) = record[key]
                    .as_str()
                    .filter(|value| !value.trim().is_empty())
                {
                    model_fact(ui, self.locale, label, value.to_owned());
                }
            }
            if let Some(source) = ["source", "provider", "backend"]
                .into_iter()
                .find_map(|key| {
                    record[key]
                        .as_str()
                        .filter(|value| !value.trim().is_empty())
                })
            {
                model_fact(ui, self.locale, "Source", source.to_owned());
            }
        });
        if resident {
            self.model_inventory_facts(ui, record, true, true);
        }
        false
    }

    fn model_benchmark_button(
        &self,
        ui: &mut egui::Ui,
        name: &str,
        identify_tag: bool,
    ) -> egui::Response {
        let enabled = self.can_navigate() && model_identifier_valid(name, 160);
        let button = egui::Button::new(egui::RichText::new(translations::text(self.locale, "Benchmark…"))
            .color(theme::section_color(ui, 4)))
            .frame(true)
            .wrap();
        let response = if ui.available_width() < 300.0 && !identify_tag {
            let available = ui.available_rect_before_wrap();
            let width = available
                .width()
                .min((ui.clip_rect().right() - available.left() - 4.0).max(0.0));
            ui.add_enabled_ui(enabled, |ui| {
                ui.add_sized(egui::vec2(width, 0.0), button)
            })
            .inner
        } else {
            ui.add_enabled(enabled, button)
        };
        if identify_tag {
            let accessible = format!(
                "{} · {name}",
                translations::text(self.locale, "Benchmark…")
            );
            response.widget_info(|| {
                egui::WidgetInfo::labeled(egui::Role::Button, enabled, &accessible)
            });
        }
        response
            .on_hover_text(translations::text(
                self.locale,
                "Run a benchmark with this model selected to measure speed. Inference starts only after review.",
            ))
            .on_disabled_hover_text(translations::text(
                self.locale,
                "This reported name cannot be used as a benchmark model identifier.",
            ))
    }

    fn model_library_group(
        &mut self,
        ui: &mut egui::Ui,
        group: ModelLibraryGroup<'_>,
        destination: &mut Option<(&'static str, Option<String>)>,
        destination_return_focus: &mut Option<ModelLibraryFocusReturn>,
        filter: &str,
        page_names: &[String],
        focus_name: Option<&str>,
    ) {
        let ModelLibraryGroup {
            view,
            family,
            variants,
            resident,
            name_key,
        } = group;
        let mut weight_groups: Vec<(String, Vec<&Value>)> = Vec::new();
        let mut verified_digest_count = 0;
        for item in variants {
            let name = item[name_key].as_str().unwrap_or_default();
            let reported_digest = item["digest"].as_str().filter(|value| {
                value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit())
            });
            let digest = if let Some(digest) = reported_digest {
                verified_digest_count += 1;
                digest.to_ascii_lowercase()
            } else {
                format!("name:{name}")
            };
            if let Some((_, aliases)) = weight_groups.iter_mut().find(|(key, _)| key == &digest) {
                aliases.push(item);
            } else {
                weight_groups.push((digest, vec![item]));
            }
        }
        let has_variants = variants.len() > 1 || weight_groups.len() > 1;
        if !resident && has_variants {
            let label = format!(
                "{family} · {}",
                weight_group_summary(
                    self.locale,
                    variants.len(),
                    weight_groups.len(),
                    verified_digest_count,
                )
            );
            egui::CollapsingHeader::new(label)
                .id_salt((self.scope_id, view, family))
                .show(ui, |ui| {
                    for (group_key, aliases) in &weight_groups {
                        self.model_library_cards(
                            ui,
                            aliases,
                            group_key,
                            resident,
                            name_key,
                            destination,
                            destination_return_focus,
                            filter,
                            page_names,
                            focus_name,
                        );
                    }
                });
        } else {
            for (group_key, aliases) in &weight_groups {
                self.model_library_cards(
                    ui,
                    aliases,
                    group_key,
                    resident,
                    name_key,
                    destination,
                    destination_return_focus,
                    filter,
                    page_names,
                    focus_name,
                );
            }
        }
    }

    fn last_model_activity(&self) -> Option<(&[Value], Option<u64>)> {
        if self.service == Some(false) {
            return None;
        }
        let (_, _, cache) = self.view_cache.iter().rev().find(|(scope, view, _)| {
            *scope == self.scope_id && matches!(view.as_str(), "Models & search" | "Model statistics")
        })?;
        if cache.response_error.is_some()
            || !matches!(cache.snapshot_view.as_str(), "Models & search" | "Model statistics")
        {
            return None;
        }
        let telemetry = super::model_use_telemetry(cache.snapshot.as_ref())?;
        Some((
            super::model_activity_rows(telemetry, &self.metrics_period)?,
            telemetry["inference_events"].as_u64(),
        ))
    }

    fn model_library_name_button(
        &mut self,
        ui: &mut egui::Ui,
        item: &Value,
        name: &str,
        width: f32,
        filter: &str,
        page_names: &[String],
        focus_name: Option<&str>,
    ) {
        let name_button = ui
            .allocate_ui_with_layout(
                egui::vec2(width.max(0.0), ui.spacing().interact_size.y),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    ui.set_width(width.max(0.0));
                    ui.add_enabled_ui(!name.trim().is_empty(), |ui| {
                        ui.add(
                            egui::Button::new(theme::title(name, 15.0).color(theme::accent(ui)))
                                .frame(false)
                                .truncate(),
                        )
                    })
                    .inner
                },
            )
            .inner
            .on_hover_text(format!(
                "{} · {name}",
                translations::text(self.locale, "Open model details")
            ));
        name_button.widget_info(|| {
            egui::WidgetInfo::labeled(
                egui::Role::Button,
                ui.is_enabled() && !name.trim().is_empty(),
                name,
            )
        });
        if name_button.clicked() {
            let return_focus = ModelLibraryFocusReturn {
                name: name.to_owned(),
                filter: filter.to_owned(),
                page_names: page_names.to_vec(),
            };
            ui.ctx().data_mut(|data| {
                data.insert_temp(
                    model_library_focus_pointer_id(self.scope_id, self.current()),
                    name.to_owned(),
                );
                data.insert_temp(
                    model_library_focus_return_id(self.scope_id, self.current(), name),
                    return_focus,
                );
            });
            self.record_detail = Some(item.clone());
        }
        if focus_name == Some(name) {
            name_button.request_focus();
            ui.scroll_to_rect(name_button.rect, Some(egui::Align::Center));
            ui.ctx().data_mut(|data| {
                data.remove_temp::<String>(model_library_focus_pointer_id(
                    self.scope_id,
                    self.current(),
                ));
                data.remove_temp::<ModelLibraryFocusReturn>(model_library_focus_return_id(
                    self.scope_id,
                    self.current(),
                    name,
                ));
            });
        }
    }

    fn model_library_benchmark_action(
        &self,
        ui: &mut egui::Ui,
        name: &str,
        destination: &mut Option<(&'static str, Option<String>)>,
        destination_return_focus: &mut Option<ModelLibraryFocusReturn>,
        filter: &str,
        page_names: &[String],
    ) {
        if self.model_benchmark_button(ui, name, true).clicked() {
            *destination = Some(("Benchmark", Some(name.to_owned())));
            *destination_return_focus = Some(ModelLibraryFocusReturn {
                name: name.to_owned(),
                filter: filter.to_owned(),
                page_names: page_names.to_vec(),
            });
        }
    }

    fn model_library_cards(
        &mut self,
        ui: &mut egui::Ui,
        variants: &[&Value],
        group_key: &str,
        resident: bool,
        name_key: &str,
        destination: &mut Option<(&'static str, Option<String>)>,
        destination_return_focus: &mut Option<ModelLibraryFocusReturn>,
        filter: &str,
        page_names: &[String],
        focus_name: Option<&str>,
    ) {
        for item in variants {
            let name = item[name_key].as_str().unwrap_or_default();
            ui.push_id(("model_library_row", name), |ui| {
                let margin = if page_names.len() <= 3 {
                    egui::Margin::symmetric(12, 9)
                } else {
                    egui::Margin::symmetric(9, 6)
                };
                let surface = theme::card(ui).inner_margin(margin).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let available = ui.available_rect_before_wrap();
                let available_width = available.width().min(
                    (ui.clip_rect().right() - available.left() - 4.0).max(0.0),
                );
                let installation_label =
                    (!resident).then(|| translations::text(self.locale, model_installation_label(item)));
                let installation_width = installation_label.map_or(0.0, |label| {
                    ui.painter().layout_no_wrap(
                        label.to_owned(), egui::FontId::proportional(12.0), theme::muted(ui),
                    ).size().x + 22.0
                });
                if available_width < 300.0 + installation_width {
                    ui.vertical(|ui| {
                        self.model_library_name_button(
                            ui,
                            item,
                            name,
                            available_width,
                            filter,
                            page_names,
                            focus_name,
                        );
                        if let Some(label) = installation_label {
                            theme::badge(ui, label, theme::muted(ui));
                        }
                        self.model_library_benchmark_action(
                            ui,
                            name,
                            destination,
                            destination_return_focus,
                            filter,
                            page_names,
                        );
                    });
                } else {
                    let benchmark_label = translations::text(self.locale, "Benchmark…");
                    let benchmark_font =
                        ui.style().text_styles[&egui::TextStyle::Button].clone();
                    let benchmark_width = ui
                        .painter()
                        .layout_no_wrap(
                            benchmark_label.to_owned(),
                            benchmark_font,
                            ui.visuals().widgets.inactive.fg_stroke.color,
                        )
                        .size()
                        .x
                        + 2.0 * ui.spacing().button_padding.x
                        + 12.0;
                    let benchmark_width = benchmark_width
                        .max(ui.spacing().interact_size.x)
                        .min(available_width);
                    let row_gap = ui.spacing().item_spacing.x;
                    let name_width = (available_width
                        - benchmark_width
                        - installation_width
                        - if installation_label.is_some() { row_gap } else { 0.0 }
                        - 3.0 * row_gap)
                        .max(0.0);
                    let row_height = ui.spacing().interact_size.y;
                    ui.allocate_ui_with_layout(
                        egui::vec2(available_width, row_height),
                        egui::Layout::left_to_right(egui::Align::Center),
                        |ui| {
                            self.model_library_name_button(
                                ui,
                                item,
                                name,
                                name_width,
                                filter,
                                page_names,
                                focus_name,
                            );
                            if let Some(label) = installation_label {
                                ui.add_space(row_gap);
                                theme::badge(ui, label, theme::muted(ui));
                            }
                            ui.add_space(row_gap);
                            ui.allocate_ui_with_layout(
                                egui::vec2(benchmark_width, row_height),
                                egui::Layout::right_to_left(egui::Align::Center),
                                |ui| {
                                    ui.set_width(benchmark_width);
                                    self.model_library_benchmark_action(
                                        ui,
                                        name,
                                        destination,
                                        destination_return_focus,
                                        filter,
                                        page_names,
                                    );
                                },
                            );
                        },
                    );
                }
                if resident {
                    theme::badge(ui, translations::text(self.locale, "In memory"), theme::accent(ui));
                }
                self.model_inventory_facts(ui, item, resident, false);
                if !name.trim().is_empty() {
                    if let Some(row) = self.last_model_activity()
                        .and_then(|(rows, events)| super::exact_model_activity(rows, name, events))
                    {
                        ui.small(if super::attempt_count(row).is_some() {
                            super::model_attempt_line(self.locale, row)
                        } else {
                            super::model_event_line(self.locale, row)
                        });
                    }
                }
                });
                if resident {
                    let rect = surface.response.rect;
                    ui.painter().line_segment(
                        [egui::pos2(rect.left() + 2.0, rect.top() + 10.0),
                         egui::pos2(rect.left() + 2.0, rect.bottom() - 10.0)],
                        egui::Stroke::new(3.0, theme::accent(ui)),
                    );
                }
                ui.add_space(1.0);
            });
        }
        if let Some(label) = weight_group_badge(self.locale, group_key, variants.len()) {
            theme::badge(ui, &label, theme::muted(ui));
        }
    }

    fn model_inventory_facts(
        &self,
        ui: &mut egui::Ui,
        item: &Value,
        resident: bool,
        detail: bool,
    ) {
        let locale = self.locale;
        let mut facts = Vec::with_capacity(4);
        if detail || !item["size_bytes"].is_null() {
            let label = if detail { "Memory" } else if resident { "Resident size" } else { "On disk" };
            facts.push((label, model_size_label(locale, &item["size_bytes"]), 1, 2));
        }
        if resident {
            facts.push(("GPU memory", model_size_label(locale, &item["vram_bytes"]), 4, 0));
        }
        if let Some(tokens) = item["context_length"].as_u64() {
            facts.push(("Context", format!("{tokens} {}", translations::text(locale, "tokens")), 3, 1));
        } else if detail {
            facts.push(("Context", translations::text(locale, "Not reported").to_owned(), 3, 1));
        }
        if let Some(runtime) = item["backend"].as_str().filter(|v| !v.trim().is_empty()) {
            facts.push(("Runtime", runtime.to_owned(), 5, 0));
        }
        // Keep equal columns on wide screens. Never draw placeholder gauges
        // for bytes, context limits, or backends without a measured capacity.
        let columns = ((ui.available_width() / 136.0) as usize).min(facts.len()).max(1);
        for row in facts.chunks(columns) {
            ui.columns(columns, |cells| {
                for (cell, (label, value, icon, series)) in cells.iter_mut().zip(row) {
                    let color = theme::series_color(cell, *series);
                    egui::Frame::new()
                        .fill(color.gamma_multiply(0.07))
                        .corner_radius(6)
                        .inner_margin(egui::Margin::symmetric(8, 5))
                        .show(cell, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.spacing_mut().item_spacing.y = 2.0;
                            let label = translations::text(locale, label);
                            if resident && !detail {
                                ui.add(egui::Label::new(
                                    egui::RichText::new(format!("{label} {value}")).size(13.0).color(color)
                                ).wrap());
                            } else {
                                ui.horizontal(|ui| {
                                    ui.spacing_mut().item_spacing.x = 5.0;
                                    // A read-only caption does not need a full button-height row.
                                    if !detail {
                                        ui.spacing_mut().interact_size.y = 18.0;
                                    }
                                    let (rect, _) = ui.allocate_exact_size(egui::vec2(15.0, 15.0), egui::Sense::hover());
                                    theme::icon(ui.painter(), rect, *icon, color);
                                    ui.add(egui::Label::new(egui::RichText::new(label).size(12.0).color(theme::muted(ui))).wrap());
                                });
                                ui.add(egui::Label::new(theme::title(value, 16.0)).wrap());
                            }
                        });
                }
            });
        }
        if let Some(share) = resident.then(|| model_memory_share(item)).flatten() {
            let label = format!(
                "{:.0} {}",
                share * 100.0,
                translations::text(locale, "% of model memory on GPU")
            );
            theme::meter(ui, share, Some(&label), ui.available_width(), theme::accent(ui))
                .on_hover_text(translations::text(
                    locale,
                    "Reported model memory placement, not GPU utilization.",
                ));
        }
    }

    fn open_model_destination(
        &mut self,
        ctx: &egui::Context,
        target: &str,
        model: Option<&str>,
    ) -> bool {
        let Some((page, view)) = view_destination(target) else {
            return false;
        };
        if !self.navigate(page, view) {
            return false;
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
        true
    }

    pub(super) fn model_library(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let resident = self.current() == "Resident inventory";
        let view = self.current();
        let mut destination = None;
        let mut destination_return_focus = None;
        let inventory_route = if resident {
            (
                translations::text(self.locale, "Installed models"),
                "Model inventory",
            )
        } else {
            (
                translations::text(self.locale, "Loaded models"),
                "Resident inventory",
            )
        };
        ui.horizontal_wrapped(|ui| {
            let (label, target) = inventory_route;
            if theme::quiet_button(ui, label).clicked() {
                destination = Some((target, None));
            }
            ui.add_space(6.0);
            ui.separator();
            ui.add_space(6.0);
            if theme::quiet_button(
                ui,
                translations::text(self.locale, "Model management"),
            )
            .clicked()
            {
                destination = Some(("Ollama management", None));
            }
            if resident {
                ui.add_space(6.0);
                ui.separator();
                ui.add_space(6.0);
                if theme::quiet_button(
                    ui,
                    translations::text(self.locale, "Load vision model"),
                )
                .on_hover_text(translations::text(
                    self.locale,
                    "Loads the configured vision model for image requests. It may be unloaded when the Hub needs that GPU memory for another model.",
                ))
                .clicked()
                {
                    self.submit(
                        ctx,
                        translations::text(self.locale, "Load the configured vision model").into(),
                        request(
                            "model_manage",
                            json!({
                                "action":"prepare_resident_vision",
                                "role":"vision",
                                "confirmed":true
                            }),
                        ),
                    );
                }
            }
        });
        if self.last_model_activity().is_some_and(|(rows, events)| {
            super::recent_model_activity(rows, events).len() > 0
        }) {
            ui.small(format!("{} · {}",
                super::translations::text(self.locale, "Last observed"),
                super::activity_period(self.locale, &self.metrics_period)))
                .on_hover_text(super::translations::text(self.locale, "Events may include cached or shared results."));
        }
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == view);
        let resident_prepare_pending = self.operations.iter().any(|operation| {
            operation.key == "mutation:model_manage:prepare_resident_vision"
                && operation.scope_id == self.scope_id
        });
        if resident_prepare_pending {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(self.locale, "Loading vision model into GPU memory…"));
            });
        }
        if let Some(result) = self.resident_vision_prepare_result.as_ref() {
            ui.add_space(4.0);
            if result["success"] == true && result["resident"] == true {
                let model = result["model"].as_str().unwrap_or_else(|| {
                    translations::text(self.locale, "Model not reported")
                });
                let inventory_provider = snapshot
                    .and_then(|data| data["loaded_model_details"].as_array())
                    .and_then(|rows| rows.iter().find(|row| {
                        ["name", "model", "served_model"].iter().any(|key| {
                            row[*key].as_str() == Some(model)
                        })
                    }))
                    .and_then(|row| row["backend"].as_str().or_else(|| row["provider"].as_str()));
                let provider = result["provider"].as_str().or(inventory_provider).unwrap_or_else(|| {
                    translations::text(self.locale, "Provider not reported")
                });
                let resident_color = theme::status_color(ui, Some(true));
                ui.horizontal_wrapped(|ui| {
                    ui.strong(translations::text(self.locale, "Vision preparation"));
                    ui.label(format!(
                        "{}: {model}",
                        translations::text(self.locale, "Selected model"),
                    ));
                    ui.label(format!(
                        "{}: {provider}",
                        translations::text(self.locale, "Provider"),
                    ));
                    ui.colored_label(
                        resident_color,
                        translations::text(self.locale, "Resident at last check"),
                    );
                    let load_state = if result["load_performed"] == true {
                        "Loaded and verified"
                    } else {
                        "Already resident"
                    };
                    ui.label(translations::text(self.locale, load_state));
                });
            } else {
                let unknown = result["outcome_unknown"] == true;
                let title = if unknown {
                    "Load outcome unknown"
                } else {
                    "Vision model preparation failed"
                };
                let detail = result["error"]
                    .as_str()
                    .filter(|value| !value.trim().is_empty())
                    .or_else(|| result["error_code"].as_str())
                    .unwrap_or_else(|| translations::text(self.locale, "No diagnostic was returned"));
                let detail = detail.chars().take(240).collect::<String>();
                ui.colored_label(
                    ui.visuals().error_fg_color,
                    format!("{}: {detail}", translations::text(self.locale, title)),
                );
            }
        }
        if let Some(data) = snapshot {
            let state = if data["snapshot_stale"] == true || self.response_error.is_some()
                || self.service == Some(false) || data["outcome_unknown"] == true {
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
            let resident_prepare_failed =
                resident && data["role"] == "vision" && data["success"] == false;
            if resident_prepare_failed {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "Vision model could not be loaded"),
                    translations::text(
                        self.locale,
                        "The Hub could not confirm the configured vision model as resident. Review the diagnostic and model/context settings.",
                    ),
                );
                if let Some(code) = data["error_code"].as_str().filter(|value| !value.is_empty()) {
                    ui.small(format!(
                        "{}: {}",
                        translations::text(self.locale, "Diagnostic"),
                        code
                    ));
                }
                if let Some(error) = data["error"].as_str().filter(|value| !value.trim().is_empty()) {
                    ui.add(egui::Label::new(error).wrap());
                }
            } else if matches!(state, "Unknown" | "Unavailable" | "Stale") {
                theme::empty_state(
                    ui,
                    if state == "Stale" {
                        translations::text(self.locale, "Model inventory needs a refresh")
                    } else {
                        translations::text(self.locale, "Model inventory unavailable")
                    },
                    translations::text(self.locale, "Refresh to check the selected runtime and retrieve a current model inventory."),
                );
                if ui.button(super::translations::text(self.locale, "Check service health")).clicked() {
                    destination = Some(("Runtime health", None));
                }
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
                    let mut page_names = page
                        .iter()
                        .flat_map(|(_, variants)| variants.iter())
                        .filter_map(|item| item[name_key].as_str().map(str::to_owned))
                        .collect::<Vec<_>>();
                    page_names.sort();
                    let pointer_id = model_library_focus_pointer_id(self.scope_id, view);
                    let pending_name = self.record_detail.is_none()
                        .then(|| ctx.data(|data| data.get_temp::<String>(pointer_id)))
                        .flatten();
                    let pending_return = pending_name.as_ref().and_then(|name| {
                        ctx.data(|data| {
                            data.get_temp::<ModelLibraryFocusReturn>(
                                model_library_focus_return_id(self.scope_id, view, name),
                            )
                        })
                    });
                    let focus_name = pending_return.as_ref().and_then(|pending| {
                        model_library_return_focus_target(pending, &self.filter, &page_names)
                    });
                    if pending_name.is_some() && focus_name.is_none() {
                        ctx.data_mut(|data| {
                            data.remove_temp::<String>(pointer_id);
                            if let Some(name) = pending_name.as_ref() {
                                data.remove_temp::<ModelLibraryFocusReturn>(
                                    model_library_focus_return_id(self.scope_id, view, name),
                                );
                            }
                        });
                    }
                    let page_filter = self.filter.clone();
                    ui.separator();
                    ui.scope(|ui| {
                        ui.spacing_mut().item_spacing.y = 2.0;
                        // Keep bare identifiers and grouped aliases in a single dense list.
                        let compare = !resident && page.len() > 1 && ui.available_width() >= 930.0
                            && page.iter().all(|(_, group)| group.len() == 1
                                && (group[0]["size_bytes"].is_number() || group[0]["context_length"].is_number()));
                        let columns = if compare { 2 } else { 1 };
                        for row in page.chunks(columns) {
                            ui.columns(columns, |cells| {
                                for (ui, (family, variants)) in cells.iter_mut().zip(row) {
                                    self.model_library_group(
                                        ui,
                                        ModelLibraryGroup {
                                            view,
                                            family,
                                            variants,
                                            resident,
                                            name_key,
                                        },
                                        &mut destination,
                                        &mut destination_return_focus,
                                        &page_filter,
                                        &page_names,
                                        focus_name.as_deref(),
                                    );
                                }
                            });
                        }
                    });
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
            if self.open_model_destination(ctx, target, model.as_deref()) {
                if let Some(return_focus) = destination_return_focus {
                    let name = return_focus.name.clone();
                    ctx.data_mut(|data| {
                        data.insert_temp(
                            model_library_focus_pointer_id(self.scope_id, view),
                            name.clone(),
                        );
                        data.insert_temp(
                            model_library_focus_return_id(self.scope_id, view, &name),
                            return_focus,
                        );
                    });
                }
            }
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
                if theme::quiet_button(ui, translations::text(self.locale, label)).clicked() {
                    destination = Some(target);
                }
            }
        });
        let current_inventory = inventory.as_ref().is_some_and(ollama_inventory_is_current);
        if !current_inventory {
            ui.add(
                egui::Label::new(
                    egui::RichText::new(ollama_inventory_status_for(
                        self.locale,
                        inventory.as_ref(),
                    ))
                        .color(theme::muted(ui)),
                )
                .wrap(),
            );
        }
        let name_input = theme::card(ui).inner_margin(8).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(translations::text(self.locale, "Download or update"), 15.0));
            let input = ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Model name"));
                ui.add(
                    egui::TextEdit::singleline(&mut self.entity)
                        .hint_text(translations::text(self.locale, "namespace/model:tag"))
                        .desired_width((ui.available_width() - 12.0).max(120.0)),
                )
                .labelled_by(label.id)
            }).inner;
            ui.horizontal_wrapped(|ui| {
                let name = self.entity.trim().to_owned();
                let valid = model_identifier_valid(&name, 256);
                let blocker = model_delete_blocker(self.locale, inventory.as_ref(), &name);
                if ui
                    .add_enabled(
                        valid,
                        egui::Button::new(translations::text(self.locale, "Review download")),
                    )
                    .on_hover_text(translations::text(
                        self.locale,
                        "Review download of this exact model through Ollama.",
                    ))
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Download Ollama model"),
                        request(
                            "model_manage",
                            json!({"action":"pull", "model":name, "confirmed":true}),
                        ),
                    );
                }
                if ui
                    .add_enabled(
                        blocker.is_none(),
                        egui::Button::new(
                            egui::RichText::new(translations::text(self.locale, "Remove model…"))
                                .color(if blocker.is_none() { ui.visuals().error_fg_color } else { theme::muted(ui) })
                        ),
                    )
                    .on_disabled_hover_text(blocker.unwrap_or_default())
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Delete Ollama model"),
                        request(
                            "model_manage",
                            json!({"action":"delete", "model":name, "confirmed":true}),
                        ),
                    );
                }
                if name.is_empty() {
                    ui.add(egui::Label::new(egui::RichText::new(match self.locale {
                        crate::settings::Locale::English => "Enter a model name or select one below.",
                        crate::settings::Locale::Czech => "Zadejte název modelu nebo ho vyberte ze seznamu.",
                    }).small().color(theme::muted(ui))).wrap());
                }
            });
            input
        }).inner;
        let name = self.entity.trim().to_owned();
        let valid = model_identifier_valid(&name, 256);
        let blocker = model_delete_blocker(self.locale, inventory.as_ref(), &name);
        if !name.is_empty() && !valid {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Use a model identifier such as namespace/model:tag.",
                ),
            );
        } else if !name.is_empty() {
            if let Some(reason) = blocker {
                ui.add(
                    egui::Label::new(egui::RichText::new(reason).small().color(theme::muted(ui)))
                        .wrap(),
                );
            }
        }
        if let Some(data) = inventory.as_ref().filter(|data| data["success"] == true) {
            if let Some(rows) = data["models"].as_array() {
                ui.add_space(4.0);
                ui.label(theme::title(
                    translations::text(self.locale, "Installed in Ollama"),
                    16.0,
                ));
                if rows.is_empty() && current_inventory {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "No models are installed in Ollama."),
                        translations::text(self.locale, "Enter a model name above to review a download."),
                    );
                }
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
                let largest = rows.iter().filter_map(|row| row["size_gb"].as_f64())
                    .filter(|n| n.is_finite() && *n > 0.0).reduce(f64::max);
                for (_, group) in &page {
                    let Some(item) = group.first() else {
                        continue;
                    };
                    let name = item["name"].as_str().unwrap_or_default();
                    let running = (current_inventory && data["running_status_available"] == true)
                        .then_some(item["running"].as_bool())
                        .flatten();
                    ui.push_id(("ollama_model", name), |ui| {
                        let selected = self.entity.trim() == name;
                        let mut show_name = |ui: &mut egui::Ui| {
                            if ui
                                .selectable_label(selected, theme::title(name, 14.0))
                                .on_hover_text(translations::text(
                                    self.locale,
                                    "Select a model to manage its download.",
                                ))
                                .clicked()
                            {
                                self.entity = name.into();
                                name_input.request_focus();
                                name_input.scroll_to_me(Some(egui::Align::Min));
                            }
                        };
                        let show_info = |ui: &mut egui::Ui| ui.horizontal_wrapped(|ui| {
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
                            if item["size_gb"].is_number() {
                                let label = model_number_label(self.locale, &item["size_gb"], "GiB");
                                ui.small(&label).on_hover_text(translations::text(self.locale, "Download size"));
                                if let Some((size, max)) = item["size_gb"].as_f64()
                                    .filter(|size| size.is_finite() && *size >= 0.0).zip(largest)
                                {
                                    let hint = match self.locale {
                                        crate::settings::Locale::English => "Largest reported download",
                                        crate::settings::Locale::Czech => "Největší nahlášená velikost ke stažení",
                                    };
                                    let tint = theme::series_color(ui, 2);
                                    theme::progress_track(ui, (size / max) as f32, 64.0, tint)
                                        .on_hover_text(format!("{hint} · {max:.1} GiB"));
                                }
                            }
                            if running == Some(true) && item["vram_mb"].is_number() {
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(self.locale, "GPU memory"),
                                    model_number_label(self.locale, &item["vram_mb"], "MiB")
                                ));
                            }
                            if ui
                                .small_button(translations::text(self.locale, "Copy name"))
                                .clicked()
                            {
                                ctx.copy_text(name.into());
                            }
                        });
                        if ui.available_width() >= 780.0 {
                            ui.columns(2, |cols| {
                                show_name(&mut cols[0]);
                                show_info(&mut cols[1]);
                            });
                        } else {
                            ui.horizontal_wrapped(|ui| {
                                show_name(ui);
                                show_info(ui);
                            });
                        }
                        ui.separator();
                    });
                }
            }
        }
        if let Some(target) = destination {
            self.open_model_destination(ctx, target, None);
        }
    }
}

#[cfg(test)]
mod weight_group_summary_tests {
    use super::{weight_group_badge, weight_group_summary};
    use crate::settings::Locale;

    #[test]
    fn only_a_digest_group_can_claim_shared_weights() {
        let digest = "a".repeat(64);
        let same_hex_upper = "A".repeat(64);
        assert_eq!(
            weight_group_badge(Locale::English, &digest, 2).as_deref(),
            Some("Same weights · 2 tags")
        );
        assert_eq!(
            weight_group_badge(Locale::Czech, &same_hex_upper, 2).as_deref(),
            Some("Stejné váhy · 2 tagy")
        );
        let invalid = "g".repeat(64);
        let short = "a".repeat(63);
        for key in ["name:synthetic:tag", "", "sha256:abc", invalid.as_str(), short.as_str()] {
            assert_eq!(
                weight_group_badge(Locale::English, key, 2).as_deref(),
                Some("Weight set count unknown")
            );
            assert_eq!(
                weight_group_badge(Locale::Czech, key, 2).as_deref(),
                Some("Počet sad vah není znám")
            );
        }
        assert_eq!(weight_group_badge(Locale::English, &digest, 1), None);
        assert_eq!(weight_group_badge(Locale::Czech, "name:synthetic:tag", 1), None);
    }

    #[test]
    fn unknown_digests_do_not_claim_distinct_weight_sets() {
        assert_eq!(
            weight_group_summary(Locale::English, 3, 3, 0),
            "3 tags · Weight set count unknown"
        );
        assert_eq!(
            weight_group_summary(Locale::Czech, 3, 3, 0),
            "3 tagy · Počet sad vah není znám"
        );
        assert_eq!(
            weight_group_summary(Locale::English, 3, 2, 3),
            "3 tags · 2 weight sets"
        );
        assert_eq!(
            weight_group_summary(Locale::English, 3, 1, 3),
            "3 tags · 1 weight set"
        );
        assert_eq!(
            weight_group_summary(Locale::Czech, 3, 1, 3),
            "3 tagy · 1 sada vah"
        );
        assert_eq!(
            weight_group_summary(Locale::Czech, 5, 5, 5),
            "5 tagů · 5 sad vah"
        );
    }
}

#[cfg(test)]
#[path = "models_library_tests.rs"]
mod tests;
