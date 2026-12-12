//! An aggregate Home from the already loaded, global light status snapshot.
use super::*;
use crate::settings;

#[path = "i18n/home_global.rs"]
mod translations;

const PROJECT_PAGE_SIZE: usize = 8;
const REQUEST_PREVIEW: usize = 3;

pub(crate) fn component<'a>(
    snapshot: Option<&'a Value>,
    field: &str,
    dependency: &str,
) -> Option<&'a Value> {
    let snapshot = snapshot?;
    let source = &snapshot["dependency_status"][dependency];
    if snapshot["outcome_unknown"] == true
        || snapshot["snapshot_warming"] == true
        || source["degraded"] == true
        || (snapshot["success"] == false && source["degraded"] != false)
    {
        return None;
    }
    snapshot
        .get(field)
        .filter(|value| value.is_object() && value["success"] != false)
}

fn count(component: Option<&Value>, field: &str) -> String {
    component
        .filter(|value| value["enabled"] != false)
        .and_then(|value| value[field].as_u64())
        .map(|value| value.to_string())
        .unwrap_or_else(|| "—".into())
}

fn runtime_metrics(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    snapshot: Option<&Value>,
    observability: Option<&Value>,
    selected_pricing_profile: &mut String,
) -> Option<Action> {
    let t = |label| translations::text(locale, label);
    let unknown = t("Not reported");
    let loaded = snapshot.and_then(|sample| {
        if sample["dependency_status"]["runtime.loaded_model_details"]["degraded"] == true
            || sample["dependency_status"]["runtime.loaded_model_details"]["stale"] == true
        {
            return None;
        }
        let inventory = sample.get("overview_resident_models").unwrap_or(sample);
        match summary::resident_inventory(inventory) {
            "None loaded" => Some(t("None loaded").to_owned()),
            "Loaded" => {
                let names = inventory["loaded_models"].as_array();
                let details = inventory["loaded_model_details"].as_array();
                let mut models = names
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str)
                    .peekable();
                let (first, rest) = if let Some(first) = models.next() {
                    (first, models.count())
                } else {
                    let mut models = details
                        .into_iter()
                        .flatten()
                        .filter_map(|row| row["name"].as_str());
                    (models.next()?, models.count())
                };
                Some(if rest == 0 {
                    first.to_owned()
                } else {
                    format!("{first} +{rest}")
                })
            }
            _ => None,
        }
    });
    let measured = observability.filter(|source| {
        source["enabled"] != false
            && source["summary_cache_stale"] != true
            && source["stale"] != true
    });
    let signed = |value: i64| {
        if value == 0 {
            "0".into()
        } else {
            format!("{value:+}")
        }
    };
    let money = |value: f64| {
        if value == 0.0 {
            "$0".into()
        } else {
            format!("{}${:.4}", if value < 0.0 { "-" } else { "+" }, value.abs())
        }
    };
    let token_balance = measured.and_then(|value| {
        let low = value["net_cloud_token_delta_est"].as_i64()?;
        Some(
            match value["realistic_net_cloud_token_delta_est"].as_i64() {
                Some(high) => format!("{} / {}", signed(low), signed(high)),
                None => signed(low),
            },
        )
    });
    let profiles = measured.and_then(|value| value["pricing_profiles"].as_object());
    let active = measured
        .and_then(|value| value["active_pricing_profile"].as_str())
        .unwrap_or_default();
    let mut profile = if profiles
        .is_some_and(|profiles| profiles.contains_key(selected_pricing_profile.as_str()))
    {
        selected_pricing_profile.clone()
    } else {
        active.to_owned()
    };
    let display_profile = |id: &str| {
        profiles
            .and_then(|p| p.get(id))
            .and_then(|row| row["name"].as_str())
            .unwrap_or(unknown)
    };
    let channels = measured.map(|value| {
        let net = |gross: &str, overhead: &str| {
            value[gross]
                .as_i64()
                .zip(value[overhead].as_i64())
                .and_then(|(gross, overhead)| gross.checked_sub(overhead))
                .map(signed)
                .unwrap_or_else(|| unknown.to_owned())
        };
        [
            (
                "Input tokens",
                net(
                    "gross_input_cloud_tokens_avoided_est",
                    "agent_tool_response_tokens_est",
                ),
            ),
            (
                "Output tokens",
                net(
                    "gross_output_cloud_tokens_avoided_est",
                    "agent_tool_request_tokens_est",
                ),
            ),
        ]
    });
    let period = measured.and_then(|value| match value["scope"].as_str() {
        Some("process") => Some(t("Since Hub restart").to_owned()),
        _ => value["window_days"]
            .as_u64()
            .map(|days| t("Last {} days").replace("{}", &days.to_string())),
    });
    let mut action = None;
    ui.add_space(8.0);
    theme::card(ui).inner_margin(10).show(ui, |ui| {
        let before = profile.clone();
        if let Some(profiles) = profiles.filter(|profiles| !profiles.is_empty()) {
            ui.horizontal_wrapped(|ui| {
                ui.label(t("Pricing profile"));
                egui::ComboBox::from_id_salt("overview_pricing_profile")
                    .selected_text(display_profile(&profile))
                    .show_ui(ui, |ui| {
                        for id in profiles.keys() {
                            ui.selectable_value(&mut profile, id.clone(), display_profile(id));
                        }
                    });
            });
        }
        if profile != before {
            *selected_pricing_profile = profile.clone();
        }
        // Both scenarios use the same profile. The topline estimated_savings_usd
        // uses separate configured rates and must not be mixed with this range.
        let estimate = measured
            .filter(|value| value["estimated_savings_pricing_mode"] != "incomplete")
            .and_then(|value| value["estimated_savings_by_pricing_profile"].get(&profile))
            .and_then(|range| {
                let low = range["strict_min_usd"].as_f64().filter(|v| v.is_finite())?;
                let high = range["realistic_usd"].as_f64().filter(|v| v.is_finite())?;
                Some(format!("{} / {}", money(low), money(high)))
            });
        ui.horizontal_wrapped(|ui| {
            for (label, metric, destination) in [
                (
                    "Loaded model",
                    loaded.as_deref().unwrap_or(unknown),
                    "Models & search",
                ),
                (
                    "Cloud token balance (est.)",
                    token_balance.as_deref().unwrap_or(unknown),
                    "Telemetry report",
                ),
                (
                    "Cloud cost balance (est.)",
                    estimate.as_deref().unwrap_or(unknown),
                    "Telemetry report",
                ),
            ] {
                ui.group(|ui| {
                    ui.spacing_mut().item_spacing.y = 3.0;
                    ui.small(t(label));
                    if theme::quiet_button(ui, metric)
                        .on_hover_text(t(label))
                        .clicked()
                    {
                        action = Some(Action::View(destination));
                    }
                });
            }
        });
        ui.small(t("Conservative / optimistic estimate"));
        if let Some(channels) = channels.as_ref() {
            ui.horizontal_wrapped(|ui| {
                ui.small(t("Conservative net tokens:"));
                for (label, value) in channels {
                    ui.small(format!("{}: {value}", t(label)));
                }
            });
        }
        if let Some(period) = &period {
            ui.small(period);
        }
        ui.small(t(
            "A loaded model is not proof of use. Negative estimates mean overhead, not savings.",
        ));
    });
    action
}

fn endpoint_metrics(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    snapshot: Option<&Value>,
) -> Option<Action> {
    let t = |label| translations::text(locale, label);
    let summary = snapshot.and_then(|sample| sample.get("overview_endpoint_stats"));
    let total = summary.and_then(|value| value["total_items"].as_u64());
    let unused = summary.and_then(|value| value["unused_count"].as_u64());
    let used = total
        .zip(unused)
        .and_then(|(total, unused)| total.checked_sub(unused));
    let slow = summary.and_then(|value| value["slow_count"].as_u64());
    let failing = summary.and_then(|value| value["failing_count"].as_u64());
    let mut action = None;
    ui.add_space(8.0);
    theme::card(ui).inner_margin(10).show(ui, |ui| {
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("API and MCP usage"), 15.0));
            if theme::quiet_button(ui, t("Open endpoint analytics")).clicked() {
                action = Some(Action::View("Endpoint analytics"));
            }
        });
        ui.horizontal_wrapped(|ui| {
            for (label, count) in [
                ("Used", used),
                ("Unused", unused),
                ("Slow", slow),
                ("Failing", failing),
            ] {
                ui.group(|ui| {
                    ui.label(t(label));
                    ui.label(
                        count
                            .map(|count| count.to_string())
                            .unwrap_or_else(|| t("Not reported").into()),
                    );
                });
            }
        });
        if summary.is_some_and(|sample| sample["window"] == "stored_since_reset") {
            ui.small(t(
                "Since statistics were reset. Slow and failing can overlap.",
            ));
        }
    });
    action
}

struct ProjectInventory<'a> {
    total: Option<usize>,
    project_groups: Option<usize>,
    worktrees: Option<usize>,
    groups: Vec<ProjectGroup<'a>>,
}

struct ProjectGroup<'a> {
    projects: Vec<&'a Value>,
}

fn canonical_project_identity(project: &Value) -> Option<String> {
    ["git_common_dir", "canonical_root"]
        .iter()
        .filter_map(|key| project[*key].as_str())
        .find(|value| !value.trim().is_empty())
        .map(|value| value.replace('\\', "/").trim_end_matches('/').to_owned())
        .filter(|value| !value.is_empty())
}

fn project_inventory(preprocessing: Option<&Value>) -> ProjectInventory<'_> {
    let Some(rows) = preprocessing.and_then(|value| value["projects"].as_array()) else {
        return ProjectInventory {
            total: None,
            project_groups: None,
            worktrees: None,
            groups: vec![],
        };
    };
    let mut roots = std::collections::HashSet::new();
    let mut group_indices = std::collections::HashMap::<String, usize>::new();
    let mut complete = true;
    let mut identities_complete = true;
    let mut worktree_metadata_complete = true;
    let mut worktrees = 0;
    let mut groups = Vec::<ProjectGroup<'_>>::new();
    for row in rows {
        let Some(root) = row["root"].as_str().filter(|root| !root.trim().is_empty()) else {
            complete = false;
            identities_complete = false;
            worktree_metadata_complete = false;
            continue;
        };
        if !roots.insert(root) {
            complete = false;
            identities_complete = false;
            worktree_metadata_complete = false;
            continue;
        }
        match row["is_worktree"].as_bool() {
            Some(true) => worktrees += 1,
            Some(false) => (),
            None => worktree_metadata_complete = false,
        }
        if let Some(identity) = canonical_project_identity(row) {
            if let Some(index) = group_indices.get(&identity).copied() {
                groups[index].projects.push(row);
            } else {
                group_indices.insert(identity, groups.len());
                groups.push(ProjectGroup {
                    projects: vec![row],
                });
            }
        } else {
            identities_complete = false;
            groups.push(ProjectGroup {
                projects: vec![row],
            });
        }
    }
    for group in &mut groups {
        group
            .projects
            .sort_by_key(|project| project_priority(project));
    }
    groups.sort_by_key(|group| {
        group
            .projects
            .first()
            .map(|project| project_priority(project))
            .unwrap_or((true, 2))
    });
    ProjectInventory {
        total: complete.then_some(roots.len()),
        project_groups: (complete && identities_complete).then_some(groups.len()),
        worktrees: (complete && worktree_metadata_complete).then_some(worktrees),
        groups,
    }
}

pub(super) fn project_overview_totals(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    snapshot: Option<&Value>,
) -> bool {
    let preprocessing = component(snapshot, "preprocessing", "preprocessing.status");
    if preprocessing
        .and_then(|value| value["projects"].as_array())
        .is_none()
    {
        return false;
    }
    let projects = project_inventory(preprocessing);
    let display =
        |value: Option<usize>| value.map_or_else(|| "—".into(), |count| count.to_string());
    ui.horizontal_wrapped(|ui| {
        ui.label(translations::text(locale, "Project groups"));
        ui.strong(display(projects.project_groups));
        ui.separator();
        ui.small(format!(
            "{} · {}",
            translations::text(locale, "Registered roots: {}")
                .replace("{}", &display(projects.total)),
            translations::text(locale, "Worktrees: {}").replace("{}", &display(projects.worktrees)),
        ));
    });
    true
}

fn project_path_preview(root: &str) -> String {
    let mut parts = root.rsplit(['/', '\\']).filter(|part| !part.is_empty());
    let separator = root
        .rfind(['/', '\\'])
        .map(|index| &root[index..index + 1])
        .unwrap_or("\\");
    match (parts.next(), parts.next()) {
        (Some(name), Some(parent)) if !parent.ends_with(':') => {
            format!("…{separator}{parent}{separator}{name}")
        }
        _ => root.to_owned(),
    }
}

fn project_inventory_loading(snapshot: Option<&Value>, connection_checking: bool) -> bool {
    (snapshot.is_none() && connection_checking)
        || snapshot.is_some_and(|value| value["snapshot_warming"] == true)
}

fn project_priority(project: &Value) -> (bool, u8) {
    let active = matches!(project["status"].as_str(), Some("running" | "indexing"));
    let worktree = match project["is_worktree"].as_bool() {
        Some(false) => 0,
        Some(true) => 1,
        None => 2,
    };
    (!active, worktree)
}

fn project_status(project: &Value, stale: bool) -> (&'static str, &'static str) {
    let state = crate::records::project_state(project);
    if stale {
        return if state == "missing" {
            ("Folder last reported missing", "warning")
        } else {
            ("Indexing status stale", "warning")
        };
    }
    match state {
        "missing" => ("Folder unavailable", "error"),
        "error" => ("Indexing needs attention", "error"),
        "paused" => ("Indexing paused", "warning"),
        "waiting" => ("Indexing waiting", "warning"),
        "degraded" => ("Indexing degraded", "warning"),
        "unavailable" => ("Indexing unavailable", "warning"),
        "running" => ("Indexing", "running"),
        "ready" => ("Indexed", "ready"),
        "queued" => ("Indexing queued", "queued"),
        _ if project["status"] == "idle" => ("Indexing idle", "unknown"),
        _ => ("Indexing state unreported", "unknown"),
    }
}

fn localized_request_outcome(locale: settings::Locale, outcome: &str) -> String {
    ["Failed", "Succeeded", "Outcome unknown"]
        .into_iter()
        .find_map(|prefix| {
            outcome
                .strip_prefix(prefix)
                .map(|detail| format!("{}{}", translations::text(locale, prefix), detail))
        })
        .unwrap_or_else(|| outcome.to_owned())
}

enum Action {
    View(&'static str),
    Project(String),
    Trace(String),
}

fn project_row(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    project: &Value,
    can_navigate: bool,
    status_stale: bool,
) -> Option<Action> {
    let root = project["root"].as_str().expect("validated project root");
    let name = project["project"]
        .as_str()
        .filter(|name| !name.trim().is_empty())
        .unwrap_or_else(|| shell::repository_name(root));
    let mut action = None;
    ui.push_id(("global_project", root), |ui| {
        ui.horizontal_wrapped(|ui| {
            ui.add(egui::Label::new(theme::title(name, 14.0)).truncate())
                .on_hover_text(name);
            ui.add(
                egui::Label::new(
                    egui::RichText::new(project_path_preview(root))
                        .size(11.0)
                        .color(theme::muted(ui)),
                )
                .truncate(),
            )
            .on_hover_text(root);
            let (label, state) = project_status(project, status_stale);
            theme::badge(
                ui,
                translations::text(locale, label),
                theme::state_color(ui, state),
            );
            if project["is_worktree"] == true {
                ui.small(translations::text(locale, "Worktree"));
            }
            let missing = crate::records::project_state(project) == "missing";
            let enabled = can_navigate && !missing;
            let disabled_reason = translations::text(
                locale,
                if missing && status_stale {
                    "Folder was last reported missing. Refresh projects to check again."
                } else if missing {
                    "This registered folder is missing."
                } else {
                    "Resolve the open prompt before switching projects."
                },
            );
            let response = ui
                .add_enabled(
                    enabled,
                    egui::Button::new(translations::text(locale, "Open project")),
                )
                .on_hover_text(root)
                .on_disabled_hover_text(disabled_reason);
            response.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    enabled,
                    if enabled {
                        format!("{} · {root}", translations::text(locale, "Open project"))
                    } else {
                        format!(
                            "{} · {root} · {disabled_reason}",
                            translations::text(locale, "Open project")
                        )
                    },
                )
            });
            if response.clicked() {
                action = Some(Action::Project(root.to_owned()));
            }
        });
        if !status_stale {
            if let Some((label @ ("Last indexing error" | "Waiting"), detail)) =
                crate::records::project_current_detail(project)
            {
                let text = format!("{}: {detail}", translations::text(locale, label));
                ui.add(
                    egui::Label::new(egui::RichText::new(&text).color(ui.visuals().warn_fg_color))
                        .truncate(),
                )
                .on_hover_text(text);
            }
        }
    });
    action
}

fn project_inventory_skeleton(ui: &mut egui::Ui, locale: settings::Locale) {
    ui.horizontal(|ui| {
        ui.spinner();
        ui.label(translations::text(
            locale,
            "Loading registered project roots…",
        ));
    });
    ui.horizontal(|ui| {
        let fill = ui.visuals().widgets.inactive.bg_fill;
        for width in [104.0, 72.0, 136.0] {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 12.0), egui::Sense::hover());
            ui.painter().rect_filled(rect, 3.0, fill);
        }
    });
}

#[allow(clippy::too_many_arguments)]
fn project_cards(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    inventory: &ProjectInventory<'_>,
    page_id: egui::Id,
    indexing_disabled: bool,
    loading: bool,
    can_navigate: bool,
    status_stale: bool,
) -> Option<Action> {
    let mut action = None;
    theme::section_heading(
        ui,
        translations::text(locale, "Project groups"),
        translations::text(locale, "Open an exact project to narrow the workspace."),
    );
    if indexing_disabled {
        ui.small(translations::text(locale, "Indexing disabled"));
    }
    if loading {
        project_inventory_skeleton(ui, locale);
    } else if inventory.groups.is_empty() {
        match inventory.total {
            Some(0) => theme::empty_state(ui, translations::text(locale, "No registered projects yet"), translations::text(locale, "Browse projects to add a folder. Hub activity is available without selecting a project.")),
            _ => theme::empty_state(ui, translations::text(locale, "Project inventory not reported"), translations::text(locale, "Refresh the overview or open Projects. An unavailable inventory is not an empty registration list.")),
        }
    }
    let count = inventory.groups.len();
    let last_page = count.saturating_sub(1) / PROJECT_PAGE_SIZE;
    let mut page = ui
        .ctx()
        .data(|data| data.get_temp::<usize>(page_id))
        .unwrap_or_default()
        .min(last_page);
    if last_page > 0 {
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    page > 0,
                    egui::Button::new(translations::text(locale, "Previous projects")),
                )
                .clicked()
            {
                page -= 1;
            }
            if ui
                .add_enabled(
                    page < last_page,
                    egui::Button::new(translations::text(locale, "Next projects")),
                )
                .clicked()
            {
                page += 1;
            }
            let page_label = translations::text(locale, "Page {} of {}")
                .replacen("{}", &(page + 1).to_string(), 1)
                .replacen("{}", &(last_page + 1).to_string(), 1);
            ui.small(page_label);
        });
        ui.add_space(6.0);
    }
    ui.data_mut(|data| data.insert_temp(page_id, page));
    let start = page * PROJECT_PAGE_SIZE;
    let visible = &inventory.groups[start..count.min(start + PROJECT_PAGE_SIZE)];
    for group in visible {
        if group.projects.len() == 1 {
            action =
                project_row(ui, locale, group.projects[0], can_navigate, status_stale).or(action);
        } else {
            let first = group.projects[0];
            let root = first["root"].as_str().expect("validated project root");
            let name = first["project"]
                .as_str()
                .filter(|name| !name.trim().is_empty())
                .unwrap_or_else(|| shell::repository_name(root));
            let title = translations::text(locale, "Registered roots: {}").replacen(
                "{}",
                &group.projects.len().to_string(),
                1,
            );
            let label = format!("{name} · {title}");
            let mut status_counts = std::collections::BTreeMap::<(&str, &str), usize>::new();
            for project in &group.projects {
                let status = project_status(project, status_stale);
                *status_counts.entry(status).or_default() += 1;
            }
            ui.push_id(("global_project_group", root), |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.collapsing(label, |ui| {
                        for project in &group.projects {
                            if let Some(project_action) =
                                project_row(ui, locale, project, can_navigate, status_stale)
                            {
                                action = Some(project_action);
                            }
                            ui.separator();
                        }
                    });
                    for ((status, state), count) in &status_counts {
                        theme::badge(
                            ui,
                            &translations::status_count(locale, status, *count),
                            theme::state_color(ui, state),
                        );
                    }
                });
            });
        }
        ui.separator();
    }
    if (inventory.total.is_none()
        || inventory.project_groups.is_none()
        || inventory.worktrees.is_none())
        && !inventory.groups.is_empty()
    {
        ui.small(translations::text(locale, "Partial inventory · Some records are incomplete or duplicated; affected totals are shown as —."));
    }
    if visible
        .iter()
        .flat_map(|group| group.projects.iter())
        .any(|project| project["root_available"].as_bool().is_none())
    {
        ui.small(translations::text(locale, "Indexing status does not confirm that a folder is available. Check folder availability in Projects."));
    }
    action
}

fn recent_requests(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    observability: Option<&Value>,
    can_navigate: bool,
) -> Option<Action> {
    let mut action = None;
    theme::section_heading(
        ui,
        translations::text(locale, "Recent requests"),
        translations::text(
            locale,
            "Latest retained HTTP records across projects and Hub sessions.",
        ),
    );
    let records = observability
        .filter(|value| value["enabled"] != false && value["mode"] != "minimal")
        .and_then(|value| value["recent_http"].as_array());
    let Some(records) = records else {
        let (title, detail) = if observability.is_some_and(|value| value["enabled"] == false) {
            ("Request telemetry disabled", "No recent request history was reported. Telemetry settings apply to future captures.")
        } else if observability.is_some_and(|value| value["mode"] == "minimal") {
            (
                "Detailed request history unavailable",
                "Minimal telemetry reports counters without retained request records.",
            )
        } else {
            (
                "Request history not reported",
                "Refresh the overview or open request history to inspect its availability.",
            )
        };
        theme::empty_state(
            ui,
            translations::text(locale, title),
            translations::text(locale, detail),
        );
        return None;
    };
    if records.is_empty() {
        theme::empty_state(
            ui,
            translations::text(locale, "No recent records in this snapshot"),
            translations::text(
                locale,
                "This does not establish that no tasks or model executions occurred.",
            ),
        );
    }
    if observability
        .is_some_and(|value| value["stale"] == true || value["summary_cache_stale"] == true)
    {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(locale, "Last reported · Request history is stale."),
        );
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    for (index, record) in records
        .iter()
        .filter(|record| record.is_object())
        .take(REQUEST_PREVIEW)
        .enumerate()
    {
        let safe = inspector::sanitized_record(record);
        let root = safe["root"]
            .as_str()
            .filter(|root| !root.is_empty())
            .unwrap_or(translations::text(locale, "Project not recorded"));
        ui.push_id(("global_request", index), |ui| {
            ui.horizontal_wrapped(|ui| {
                ui.strong(translations::text(locale, "Hub request"));
                let raw_outcome = records::request_outcome(record);
                let state = if raw_outcome.starts_with("Failed") {
                    "error"
                } else if raw_outcome.starts_with("Succeeded") {
                    "success"
                } else if raw_outcome.starts_with("Outcome unknown") {
                    "warning"
                } else {
                    "unknown"
                };
                let outcome = localized_request_outcome(locale, &raw_outcome);
                ui.horizontal_wrapped(|ui| {
                    theme::badge(ui, &outcome, theme::state_color(ui, state));
                    ui.small(
                        records::relative_time("created_at", &record["created_at"], now)
                            .unwrap_or_else(|| {
                                translations::text(locale, "Time not reported").into()
                            }),
                    );
                });
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(project_request_label(root))
                            .size(11.0)
                            .color(theme::muted(ui)),
                    )
                    .truncate(),
                );
                if let Some(id) = record["request_id"]
                    .as_str()
                    .filter(|id| !id.trim().is_empty())
                {
                    let response = ui
                        .add_enabled(
                            can_navigate,
                            egui::Button::new(translations::text(locale, "Find request trace")),
                        )
                        .on_hover_text(id);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Button,
                            can_navigate,
                            format!(
                                "{} · {id}",
                                translations::text(locale, "Find request trace")
                            ),
                        )
                    });
                    if response.clicked() {
                        action = Some(Action::Trace(id.to_owned()));
                    }
                }
            });
            ui.collapsing(translations::text(locale, "Technical details"), |ui| {
                ui.label(format!(
                    "{}: {root}",
                    translations::text(locale, "Project root")
                ));
                let action = safe["action"].as_str().filter(|name| !name.is_empty());
                ui.label(format!(
                    "{}: {}",
                    translations::text(locale, "Action"),
                    action.unwrap_or(translations::text(locale, "Request action unreported"))
                ));
            });
        });
        ui.separator();
    }
    let records_label = translations::text(
        locale,
        "Showing up to {} of {} received records · not task or model execution totals.",
    )
    .replacen("{}", &REQUEST_PREVIEW.to_string(), 1)
    .replacen("{}", &records.len().to_string(), 1);
    ui.small(records_label);
    action
}

fn project_request_label(root: &str) -> &str {
    root.rsplit(['/', '\\'])
        .find(|part| !part.is_empty())
        .unwrap_or(root)
}

impl Desktop {
    pub(super) fn open_home_request_history(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Requests").expect("Requests view");
        if !self.can_navigate() || !self.navigate(page, view) {
            return;
        }
        self.reset_request_filters();
        self.clear_response();
        self.refresh(ctx);
    }

    pub(super) fn home_global_overview(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        connection: HomeConnection,
        insight_id: egui::Id,
    ) {
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let preprocessing = component(snapshot, "preprocessing", "preprocessing.status");
        if let Some(projects) = preprocessing
            .filter(|_| {
                self.can_seed_registry_from_overview()
                    && snapshot.is_some_and(|value| !records::preprocessing_status_stale(value))
            })
            .and_then(|value| value["projects"].as_array())
        {
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique("registered_project_inventory"),
                    projects.clone(),
                );
            });
        }
        let preprocessing_status_stale = snapshot.is_some_and(records::preprocessing_status_stale);
        let observability = component(snapshot, "observability", "telemetry.summary");
        let scheduler = component(snapshot, "scheduler", "scheduler");
        let projects = project_inventory(preprocessing);
        let inventory_loading = project_inventory_loading(snapshot, connection.checking);
        let project_page_id = egui::Id::unique(("home_project_page", self.scope_id));
        let indexing_disabled = preprocessing.is_some_and(|value| value["enabled"] == false);
        let mut action = None;
        let can_navigate = self.can_navigate();
        let values = [
            (
                translations::text(self.locale, "Active requests"),
                count(observability, "active_request_count"),
                translations::text(self.locale, "Active now"),
                "Active requests",
            ),
            (
                translations::text(self.locale, "Running jobs"),
                count(scheduler, "inflight"),
                translations::text(self.locale, "Running Hub jobs"),
                "Scheduler running",
            ),
            (
                translations::text(self.locale, "Queued jobs"),
                count(scheduler, "pending_jobs_total"),
                translations::text(self.locale, "Queued Hub jobs"),
                "Scheduler queue",
            ),
        ];
        ui.add_space(8.0);
        theme::card(ui).inner_margin(10).show(ui, |ui| {
            let columns = if ui.available_width() >= 480.0 { 3 } else { 2 };
            ui.columns(columns, |uis| {
                for (index, (label, value, link, view)) in values.iter().enumerate() {
                    if home_metric_link(&mut uis[index % columns], self.locale, label, value, translations::text(self.locale, link)) { action = Some(Action::View(view)); }
                }
            });
            ui.small(translations::text(self.locale, "Active requests counts all requests currently running in this process. Open it to page through the list. Running and queued jobs are scheduler totals. — means not reported."));
        });
        action = runtime_metrics(
            ui,
            self.locale,
            snapshot,
            observability,
            &mut self.selected_pricing_profile,
        )
        .or(action);
        action = endpoint_metrics(ui, self.locale, snapshot).or(action);
        ui.horizontal_wrapped(|ui| {
            if theme::quiet_button(ui, translations::text(self.locale, "Performance & health"))
                .clicked()
            {
                ctx.data_mut(|data| data.insert_temp(insight_id, true));
            }
            if theme::quiet_button(ui, translations::text(self.locale, "Explore models")).clicked()
            {
                action = Some(Action::View("Models & search"));
            }
        });
        let note = match snapshot {
            None => "Overview not loaded · Refresh to load registered projects and Hub activity.",
            Some(_) if connection.online != Some(true) => "Last reported · Showing cached observations. Refresh after the Hub reconnects.",
            Some(value) if value["snapshot_warming"] == true => "Overview warming · Counts have not been reported yet.",
            Some(value) if value["snapshot_stale"] == true || value["dependency_status"].as_object().is_some_and(|sources| sources.values().any(|source| source["stale"] == true)) => "Last reported · Some observations are stale. Refresh before acting on them.",
            Some(value) if value["degraded"] == true || value["success"] == false => "Partial snapshot · Unavailable sources are shown as —.",
            Some(_) => "Latest loaded observations · All registered roots; worktrees are counted separately.",
        };
        let note = translations::text(self.locale, note);
        ui.add(egui::Label::new(egui::RichText::new(note).color(theme::muted(ui))).wrap());
        ui.add_space(14.0);
        if ui.available_width() >= 800.0 {
            ui.columns(2, |uis| {
                action = project_cards(
                    &mut uis[0],
                    self.locale,
                    &projects,
                    project_page_id,
                    indexing_disabled,
                    inventory_loading,
                    can_navigate,
                    preprocessing_status_stale,
                )
                .or(action.take());
                action = recent_requests(&mut uis[1], self.locale, observability, can_navigate)
                    .or(action.take());
            });
        } else {
            action = project_cards(
                ui,
                self.locale,
                &projects,
                project_page_id,
                indexing_disabled,
                inventory_loading,
                can_navigate,
                preprocessing_status_stale,
            )
            .or(action);
            ui.add_space(10.0);
            action = recent_requests(ui, self.locale, observability, can_navigate).or(action);
        }
        ui.add_space(12.0);
        if let Some(view) = self.home_monitoring_shortcuts(ui) {
            action = Some(Action::View(view));
        }
        match action {
            Some(Action::View(view)) => {
                let (page, view) = view_destination(view).expect("Home destination");
                self.open_destination(ctx, page, view);
            }
            Some(Action::Project(root)) => self.open_project_view(ctx, root, "Overview"),
            Some(Action::Trace(request_id)) => {
                self.open_request_trace_search(ctx, request_id);
            }
            None => {}
        }
    }
}

#[cfg(test)]
#[path = "home_global_tests.rs"]
mod tests;
