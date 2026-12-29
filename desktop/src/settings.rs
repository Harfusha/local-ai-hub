//! Typed operator settings draft. Only observed server fields are editable;
//! missing values never silently acquire defaults or overwrite configuration.
use eframe::egui;
use serde_json::{Map, Value};

#[path = "i18n/settings_draft.rs"]
mod translations;

const LOCALE_STORAGE_KEY: &str = "local-ai-hub.desktop.locale";

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Locale {
    #[default]
    English,
    Czech,
}

impl Locale {
    pub fn from_storage(value: Option<&str>) -> Self {
        match value {
            Some("cs") => Self::Czech,
            _ => Self::English,
        }
    }

    pub fn storage_value(self) -> &'static str {
        match self {
            Self::English => "en",
            Self::Czech => "cs",
        }
    }

    pub fn load(storage: Option<&dyn eframe::Storage>) -> Self {
        Self::from_storage(
            storage
                .and_then(|store| store.get_string(LOCALE_STORAGE_KEY))
                .as_deref(),
        )
    }

    pub fn save(self, storage: &mut dyn eframe::Storage) {
        storage.set_string(LOCALE_STORAGE_KEY, self.storage_value().to_owned());
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Appearance {
    Light,
    Dark,
    #[default]
    System,
}

impl Appearance {
    pub fn from_preference(preference: egui::ThemePreference) -> Self {
        match preference {
            egui::ThemePreference::Light => Self::Light,
            egui::ThemePreference::Dark => Self::Dark,
            egui::ThemePreference::System => Self::System,
        }
    }

    pub fn preference(self) -> egui::ThemePreference {
        match self {
            Self::Light => egui::ThemePreference::Light,
            Self::Dark => egui::ThemePreference::Dark,
            Self::System => egui::ThemePreference::System,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Light => "Light",
            Self::Dark => "Dark",
            Self::System => "System",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HubEntryStatus {
    Online,
    Offline,
    Checking,
    Error,
    Unknown,
}

impl HubEntryStatus {
    pub fn from_signals(online: Option<bool>, checking: bool, error: bool) -> Self {
        if checking {
            Self::Checking
        } else if error && online.is_none() {
            Self::Error
        } else {
            match online {
                Some(true) => Self::Online,
                Some(false) => Self::Offline,
                None => Self::Unknown,
            }
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Online => "Online",
            Self::Offline => "Offline",
            Self::Checking => "Checking",
            Self::Error => "Check failed",
            Self::Unknown => "Not checked",
        }
    }
}

const PROFILES: &[(&str, &str, &str)] = &[
    ("auto", "Automatic", "Automatický"),
    ("cpu", "CPU only", "Pouze CPU"),
    ("integrated", "Integrated", "Integrovaný"),
    ("low", "Low", "Nízký"),
    ("balanced", "Balanced", "Vyvážený"),
    ("medium", "Medium", "Střední"),
    ("high", "High", "Vysoký"),
    ("max", "Maximum", "Maximální"),
];

fn profile_key(value: &Value) -> Option<&str> {
    value
        .as_str()
        .filter(|key| PROFILES.iter().any(|(profile, _, _)| profile == key))
}

fn profile_label(locale: Locale, key: &str) -> &str {
    PROFILES
        .iter()
        .find(|(profile, _, _)| *profile == key)
        .map_or(key, |(_, english, czech)| match locale {
            Locale::English => english,
            Locale::Czech => czech,
        })
}

fn setting_value_label(locale: Locale, value: Option<&Value>) -> &str {
    match value {
        Some(Value::Bool(true)) => translations::text(locale, "On"),
        Some(Value::Bool(false)) => translations::text(locale, "Off"),
        Some(Value::String(profile)) => profile_label(locale, profile),
        _ => translations::text(locale, "unavailable"),
    }
}

fn setting_effect_label(locale: Locale, key: &str) -> &'static str {
    let effect = if key == "hardware.profile" {
        "Changes resource use for model requests"
    } else if key.starts_with("preprocessing.")
        || matches!(key, "features.rag" | "features.preprocessing")
    {
        "Changes repository indexing and retrieval"
    } else if key.starts_with("code_intelligence.") || key == "features.code_intelligence" {
        "Changes code search and context"
    } else if matches!(
        key,
        "features.tasks"
            | "features.coord"
            | "features.subagents"
            | "features.agent_os"
            | "features.work_orchestrator"
    ) {
        "Changes agent workflows"
    } else {
        "Changes available Hub tools"
    };
    translations::text(locale, effect)
}

const FLAGS: &[(&str, &str)] = &[
    ("preprocessing.enabled", "Preprocessing enabled"),
    ("code_intelligence.enabled", "Code intelligence enabled"),
    ("code_intelligence.serena_enabled", "Serena integration"),
    ("features.status", "Status tools"),
    ("features.repo", "Repository tools"),
    ("features.tasks", "Task tools"),
    ("features.rag", "RAG"),
    ("features.commands", "Command broker"),
    ("features.coord", "Coordination"),
    ("features.artifacts", "Artifacts"),
    ("features.code_intelligence", "Code intelligence feature"),
    ("features.preprocessing", "Preprocessing feature"),
    ("features.subagents", "Subagents"),
    ("features.agent_os", "Agent OS"),
    ("features.work_orchestrator", "Work orchestrator"),
];

#[derive(Clone, Default)]
pub struct Draft {
    active: Map<String, Value>,
    detected_profile: Option<String>,
    original: Map<String, Value>,
    edited: Map<String, Value>,
    provenance: Vec<(String, String, String, String)>,
    saved_telemetry: Option<String>,
    last_pending_agent_assets_revision: Option<String>,
    revision: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum WriteDisposition {
    Applied,
    Rejected,
    NeedsReload,
}

pub(super) fn write_disposition(result: &Result<Value, String>) -> WriteDisposition {
    match result {
        Err(_) => WriteDisposition::NeedsReload,
        Ok(value) if value["outcome_unknown"] == true => WriteDisposition::NeedsReload,
        Ok(value) if value["success"] == true => WriteDisposition::Applied,
        Ok(value) if value["error_code"] == "revision_conflict" || value["retryable"] == true => {
            WriteDisposition::NeedsReload
        }
        Ok(_) => WriteDisposition::Rejected,
    }
}

fn settings_revision(value: &Value) -> Option<&str> {
    value.as_str().filter(|value| {
        value.len() == 64
            && value
                .bytes()
                .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
    })
}

pub(super) fn save_notice(response: &Value) -> Option<&'static str> {
    if response["action"] == "reset"
        && response["success"] == false
        && response["status_code"] == 400
        && response["error_code"] == "config_update_rejected"
        && response["failure_stage"] == "reload"
        && response["terminal"] == true
        && response["retryable"] == false
        && response["outcome_unknown"] != true
    {
        return Some("Reset failed. Check the base configuration. Your overrides were kept.");
    }
    if response["success"] != true
        || response["outcome_unknown"] == true
        || settings_revision(&response["revision"]).is_none()
        || (!response["settings"].is_object() && response["reset"] != true)
    {
        return None;
    }
    let assets = &response["agent_assets_refresh"];
    let refresh_failed = assets["success"] == false
        || assets["skills"]["success"] == false
        || assets["skills"]["error"].as_str().is_some_and(|error| !error.is_empty())
        || (assets["policy"]["skipped"] != true
            && (assets["policy"]["success"] == false || assets["policy"]["complete"] == false
                || assets["policy"]["error"].as_str().is_some_and(|error| !error.is_empty())));
    if refresh_failed {
        return Some(if response["restart_required"] == true {
            "Overrides saved. Restart the Hub to load them. Agent instruction refresh incomplete; review agent setup."
        } else if response["applied_live"] == true {
            "Settings applied live. Agent instruction refresh incomplete; review agent setup."
        } else {
            "Settings saved. Reload configuration to check application status. Agent instruction refresh incomplete; review agent setup."
        });
    }
    if response["restart_required"] == true {
        Some("Overrides saved. Restart the Hub to load them.")
    } else if response["applied_live"] == true {
        Some("Server reports settings applied live.")
    } else {
        Some("Application status not reported; reload configuration.")
    }
}

// A write receipt can establish that a specific saved revision needs refresh.
// It cannot establish that the generated files are current after a restart.
fn pending_agent_assets_revision(response: &Value) -> Option<&str> {
    let revision = settings_revision(&response["revision"])?;
    let assets = &response["agent_assets"];
    (response["success"] == true
        && response.get("outcome_unknown").is_none_or(|value| value == false)
        && response["restart_required"] == true
        && response.get("applied_live").is_none_or(|value| value == false)
        && assets["status"] == "pending_restart_and_refresh"
        && settings_revision(&assets["settings_revision"]) == Some(revision)
        && assets["published"] == false)
        .then_some(revision)
}

impl Draft {
    pub fn from_response(response: &Value) -> Self {
        let mut original = Map::new();
        if response["success"] != true {
            return Self::default();
        }
        let config = &response["config"];
        if let Some(profile) = profile_key(&config["hardware"]["profile"]) {
            original.insert("hardware.profile".into(), Value::String(profile.into()));
        }
        let hardware = &config["_hardware"];
        let detected_profile = profile_key(&hardware["profile"])
            .filter(|profile| {
                *profile != "auto"
                    && hardware["inventory_deferred"] != true
                    && hardware["detection_error"].is_null()
            })
            .map(str::to_owned);
        for (key, _) in FLAGS {
            let pointer = format!("/{}", key.replace('.', "/"));
            if let Some(value) = config.pointer(&pointer).and_then(Value::as_bool) {
                original.insert((*key).into(), Value::Bool(value));
            }
        }
        let active = original.clone();
        let mut saved_telemetry = None;
        let allowed_sources = [
            "defaults",
            "runtime overrides",
            "user config",
            "hardware profile",
            "active runtime",
            "file changed since Hub load",
        ];
        let provenance = response["settings_provenance"]["entries"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|entry| {
                let key = entry["key"].as_str()?;
                if key != "hardware.profile"
                    && key != "telemetry.mode"
                    && !FLAGS.iter().any(|(allowed, _)| *allowed == key)
                {
                    return None;
                }
                let display = |value: &Value| {
                    if key == "hardware.profile" {
                        profile_key(value).map(str::to_owned)
                    } else if key == "telemetry.mode" {
                        value
                            .as_str()
                            .filter(|mode| ["off", "minimal", "full"].contains(mode))
                            .map(str::to_owned)
                    } else {
                        value.as_bool().map(|enabled| enabled.to_string())
                    }
                };
                let default = display(&entry["default"])?;
                let effective = display(&entry["effective"])?;
                let source = entry["source"].as_str()?;
                if !allowed_sources.contains(&source) {
                    return None;
                }
                if let Some(value) = entry
                    .get("saved_override")
                    .filter(|value| display(value).is_some())
                {
                    if key == "telemetry.mode" {
                        saved_telemetry = display(value);
                    }
                    if let Some(original) = original.get_mut(key) {
                        *original = value.clone();
                    }
                }
                Some((key.to_owned(), default, effective, source.to_owned()))
            })
            .collect();
        let revision = settings_revision(&response["settings_provenance"]["revision"])
            .unwrap_or_default()
            .to_owned();
        Self {
            active,
            detected_profile,
            edited: original.clone(),
            original,
            provenance,
            saved_telemetry,
            last_pending_agent_assets_revision: None,
            revision,
        }
    }

    pub fn revision(&self) -> &str {
        &self.revision
    }

    pub fn effective_telemetry_mode(&self) -> Option<&str> {
        self.provenance
            .iter()
            .find(|row| row.0 == "telemetry.mode")
            .map(|row| row.2.as_str())
    }

    pub fn pending_telemetry_mode(&self) -> Option<&str> {
        self.saved_telemetry.as_deref().filter(|mode| Some(*mode) != self.effective_telemetry_mode())
    }

    pub(super) fn invalidate(&mut self) {
        self.revision.clear();
    }

    fn remember_pending_agent_assets(&mut self, response: &Value) {
        if let Some(revision) = pending_agent_assets_revision(response) {
            self.last_pending_agent_assets_revision = Some(revision.to_owned());
        }
    }

    pub(super) fn observe_reset_agent_assets(&mut self, response: &Value) {
        if response["reset"] == true && response.get("settings").is_none() {
            self.remember_pending_agent_assets(response);
        }
    }

    pub(super) fn agent_assets_notice(&self) -> &'static str {
        if self.last_pending_agent_assets_revision.is_some() {
            "A confirmed settings change required a Hub restart and agent-file refresh. Current generated files are not verified."
        } else {
            "Current generated agent files are not verified."
        }
    }

    pub(super) fn acknowledge_save(
        &mut self,
        patch: &Map<String, Value>,
        submitted_revision: &str,
        response: &Value,
    ) {
        if submitted_revision.is_empty() || self.revision != submitted_revision {
            return;
        }
        let saved_revision = settings_revision(&response["revision"]).filter(|_| {
            response["success"] == true
                && response["outcome_unknown"] != true
                && response["settings"].as_object() == Some(patch)
                && patch.keys().all(|key| self.original.contains_key(key))
        });
        if let Some(revision) = saved_revision {
            self.original.extend(patch.clone());
            // Text or switches edited while saving stay in the working draft.
            self.revision = revision.to_owned();
            self.remember_pending_agent_assets(response);
        } else {
            self.invalidate();
        }
    }

    pub(super) fn merge_observed(mut current: Self, mut observed: Self) -> Self {
        if current.patch().is_empty() {
            // A generic settings read carries no generation/publication proof.
            observed.last_pending_agent_assets_revision = current.last_pending_agent_assets_revision;
            return observed;
        }
        current.detected_profile = observed.detected_profile;
        current.saved_telemetry = observed.saved_telemetry;
        // A fresh observation may renew authority only if the draft's exact
        // baseline is unchanged. Otherwise keep the user's edits for review.
        if current.original == observed.original {
            current.active = observed.active;
            current.revision = observed.revision;
            current.provenance = observed.provenance;
        } else {
            current.invalidate();
        }
        current
    }

    pub fn patch(&self) -> Map<String, Value> {
        self.edited
            .iter()
            .filter(|(key, value)| self.original.get(*key) != Some(*value))
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect()
    }

    pub fn render(&mut self, ui: &mut egui::Ui, locale: Locale) -> bool {
        let notice = translations::text(locale, self.agent_assets_notice());
        if self.last_pending_agent_assets_revision.is_some() {
            ui.colored_label(ui.visuals().warn_fg_color, notice);
        } else {
            ui.small(notice);
        }
        if self.original.is_empty() {
            ui.label(translations::text(
                locale,
                "Load configuration first. Unknown values cannot be edited.",
            ));
            return false;
        }
        if self.original != self.active {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(locale, "Saved overrides differ from active values."),
            );
        }
        if self.provenance.iter().any(|(key, _, _, source)| {
            source == "file changed since Hub load"
                && self.original.contains_key(key)
                && self.original.get(key) == self.active.get(key)
        }) {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(locale, "Configuration files differ from loaded settings. Next active values are not verified."),
            );
        }
        ui.horizontal_wrapped(|ui| {
            if let Some(Value::String(profile)) = self.edited.get_mut("hardware.profile") {
                let label = ui.label(translations::text(locale, "Hardware profile"));
                egui::ComboBox::from_id_salt("hardware_profile_draft")
                    .selected_text(profile_label(locale, profile))
                    .show_ui(ui, |ui| {
                        for &(key, _, _) in PROFILES {
                            ui.selectable_value(profile, key.into(), profile_label(locale, key));
                        }
                    })
                    .response
                    .labelled_by(label.id);
            } else {
                ui.label(translations::text(locale, "Hardware profile: unavailable"));
            }
            let active = self.detected_profile.as_deref().map_or_else(
                || translations::text(locale, "unavailable"),
                |key| profile_label(locale, key),
            );
            let summary = format!("{} {active}", translations::text(locale, "Active profile:"));
            ui.small(&summary).widget_info(|| {
                egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), &summary)
            });
        });

        if self.revision.is_empty() {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    locale,
                    "This draft has no current save revision. Refresh to recheck; if the source changed, review your edits, discard them, and refresh again.",
                ),
            );
        }
        let changes = self.patch();
        if !changes.is_empty() {
            ui.add_space(8.0);
            crate::theme::section(ui, translations::text(locale, "Pending changes"));
            ui.small(translations::text(
                locale,
                "Review these changes before saving. The Hub may need to restart.",
            ));
            let current = translations::text(locale, "Current setting");
            let proposed = translations::text(locale, "Proposed");
            let rows = changes
                .iter()
                .filter_map(|(key, value)| {
                    let name = if key == "hardware.profile" {
                        "Hardware profile"
                    } else {
                        FLAGS.iter().find(|(flag, _)| *flag == key.as_str())?.1
                    };
                    Some((
                        key.as_str(),
                        translations::text(locale, name),
                        setting_value_label(locale, self.active.get(key)),
                        setting_value_label(locale, Some(value)),
                        setting_effect_label(locale, key),
                    ))
                })
                .collect::<Vec<_>>();
            if ui.available_width() >= 560.0 {
                egui::Grid::new("settings_proposed_changes")
                    .striped(true)
                    .show(ui, |ui| {
                        ui.strong(translations::text(locale, "Setting"));
                        ui.strong(current);
                        ui.strong(proposed);
                        ui.strong(translations::text(locale, "Effect"));
                        ui.end_row();
                        for (_, name, previous, next, effect) in &rows {
                            ui.label(*name);
                            ui.label(*previous);
                            ui.label(*next);
                            ui.label(*effect);
                            ui.end_row();
                        }
                    });
            } else {
                for (_, name, previous, next, effect) in &rows {
                    ui.strong(*name);
                    ui.label(format!("{current}: {previous}"));
                    ui.label(format!("{proposed}: {next}"));
                    ui.label(format!(
                        "{}: {effect}",
                        translations::text(locale, "Effect")
                    ));
                }
            }
            for (key, name, _, _, _) in rows {
                egui::CollapsingHeader::new(format!(
                    "{} {name}",
                    translations::text(locale, "More about")
                ))
                .id_salt(("settings_change_details", key))
                .show(ui, |ui| {
                    ui.small(format!(
                        "{}: {key}",
                        translations::text(locale, "Setting key")
                    ));
                    if let Some((_, default, effective, source)) = self
                        .provenance
                        .iter()
                        .find(|(source_key, _, _, _)| source_key == key)
                    {
                        ui.horizontal_wrapped(|ui| {
                            ui.label(format!(
                                "{}: {default}",
                                translations::text(locale, "Default")
                            ));
                            ui.label(format!(
                                "{}: {effective}",
                                translations::text(locale, "Effective")
                            ));
                            ui.label(format!(
                                "{}: {source}",
                                translations::text(locale, "Source")
                            ));
                        });
                    } else {
                        ui.small(translations::text(locale, "No source details"));
                    }
                });
            }
        }
        let has_changes = !changes.is_empty();
        let save = ui
            .horizontal_wrapped(|ui| {
                let save = ui
                    .add_enabled(
                        has_changes && !self.revision.is_empty(),
                        egui::Button::new(translations::text(locale, "Review and save changes")),
                    )
                    .clicked();
                if has_changes
                    && ui
                        .small_button(translations::text(locale, "Discard edits"))
                        .clicked()
                {
                    self.edited = self.original.clone();
                }
                save
            })
            .inner;
        egui::CollapsingHeader::new(translations::text(locale, "Advanced features"))
            .id_salt("settings_features")
            .show(ui, |ui| {
                for (title, group) in [
                    ("Indexing & retrieval", 0),
                    ("Tools & integrations", 1),
                    ("Agent workflows", 2),
                ] {
                    ui.add_space(10.0);
                    crate::theme::section(ui, translations::text(locale, title));
                    ui.horizontal_wrapped(|ui| {
                        for (key, label) in FLAGS.iter().filter(|(key, _)| {
                            let category = if key.starts_with("preprocessing.")
                                || key.starts_with("code_intelligence.")
                                || matches!(
                                    *key,
                                    "features.rag"
                                        | "features.preprocessing"
                                        | "features.code_intelligence"
                                ) {
                                0
                            } else if matches!(
                                *key,
                                "features.tasks"
                                    | "features.coord"
                                    | "features.subagents"
                                    | "features.agent_os"
                                    | "features.work_orchestrator"
                            ) {
                                2
                            } else {
                                1
                            };
                            category == group
                        }) {
                            ui.allocate_ui_with_layout(
                                egui::vec2(240.0_f32.min(ui.available_width()), 32.0),
                                egui::Layout::left_to_right(egui::Align::Center),
                                |ui| {
                                    ui.set_min_width(240.0_f32.min(ui.available_width()));
                                    if let Some(Value::Bool(value)) = self.edited.get_mut(*key) {
                                        ui.checkbox(value, translations::text(locale, label));
                                    } else {
                                        ui.small(format!(
                                            "{}: {}",
                                            translations::text(locale, label),
                                            translations::text(locale, "unavailable")
                                        ));
                                    }
                                },
                            );
                        }
                    });
                }
            });
        egui::CollapsingHeader::new(translations::text(locale, "Defaults and active sources"))
            .id_salt("settings_sources")
            .show(ui, |ui| {
                if self.provenance.is_empty() {
                    crate::theme::empty_state(
                        ui,
                        translations::text(locale, "No source details"),
                        translations::text(locale, "Setting source details are unavailable."),
                    );
                } else {
                    for (key, default, effective, source) in &self.provenance {
                        crate::theme::card(ui).show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            ui.add(egui::Label::new(egui::RichText::new(key).strong()).wrap());
                            ui.horizontal_wrapped(|ui| {
                                ui.small(format!(
                                    "{}: {default}",
                                    translations::text(locale, "Default")
                                ));
                                ui.strong(format!(
                                    "{}: {effective}",
                                    translations::text(locale, "Effective")
                                ));
                                if self.active.get(key) != self.original.get(key) {
                                    let saved = self.original[key].as_str().map_or_else(
                                        || self.original[key].to_string(),
                                        str::to_owned,
                                    );
                                    ui.label(format!(
                                        "{} {saved}",
                                        translations::text(locale, "Saved override:")
                                    ));
                                }
                            });
                            ui.add(
                                egui::Label::new(
                                    egui::RichText::new(format!(
                                        "{}: {source}",
                                        translations::text(locale, "Source")
                                    ))
                                    .small(),
                                )
                                .wrap(),
                            );
                        });
                    }
                }
            });
        save
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn changed_setting_effects_are_localized_by_behavior() {
        for (locale, expected) in [
            (
                Locale::English,
                [
                    "Changes resource use for model requests",
                    "Changes repository indexing and retrieval",
                    "Changes code search and context",
                    "Changes agent workflows",
                    "Changes available Hub tools",
                ],
            ),
            (
                Locale::Czech,
                [
                    "Mění využití prostředků při požadavcích na model",
                    "Mění indexování a vyhledávání v repozitářích",
                    "Mění hledání kódu a kontext",
                    "Mění pracovní postupy agentů",
                    "Mění dostupné nástroje Hubu",
                ],
            ),
        ] {
            let keys = [
                "hardware.profile",
                "preprocessing.enabled",
                "code_intelligence.enabled",
                "features.agent_os",
                "features.repo",
            ];
            for (key, label) in keys.into_iter().zip(expected) {
                assert_eq!(setting_effect_label(locale, key), label);
            }
        }
    }

    #[test]
    fn locale_defaults_to_english_and_round_trips_supported_values() {
        assert_eq!(Locale::from_storage(None), Locale::English);
        assert_eq!(Locale::from_storage(Some("unknown")), Locale::English);
        for locale in [Locale::English, Locale::Czech] {
            assert_eq!(Locale::from_storage(Some(locale.storage_value())), locale);
        }
    }

    #[test]
    fn dirty_settings_refresh_updates_saved_telemetry_without_losing_edits() {
        let response = |saved: &str| {
            json!({"success":true,"config":{"preprocessing":{"enabled":true}},
                "settings_provenance":{"revision":"a".repeat(64),"entries":[
                    {"key":"telemetry.mode","default":"minimal","effective":"minimal",
                     "source":"runtime overrides","saved_override":saved}]}})
        };
        let mut draft = Draft::from_response(&response("full"));
        draft.edited.insert("preprocessing.enabled".into(), json!(false));
        let refreshed = Draft::merge_observed(draft, Draft::from_response(&response("off")));
        assert_eq!(refreshed.pending_telemetry_mode(), Some("off"));
        assert_eq!(refreshed.patch()["preprocessing.enabled"], false);
    }

    #[test]
    fn failed_or_changed_reload_preserves_edits_without_stale_save_authority() {
        let response = |enabled| {
            json!({"success":true,"config":{"preprocessing":{"enabled":enabled}},
            "settings_provenance":{"revision":"a".repeat(64),"entries":[]}})
        };
        let mut draft = Draft::from_response(&response(true));
        draft
            .edited
            .insert("preprocessing.enabled".into(), json!(false));
        draft.invalidate();
        assert!(!draft.patch().is_empty() && draft.revision().is_empty());
        let renewed = Draft::merge_observed(draft.clone(), Draft::from_response(&response(true)));
        assert!(!renewed.revision().is_empty());
        assert_eq!(renewed.patch()["preprocessing.enabled"], false);
        let conflicting = Draft::merge_observed(draft, Draft::from_response(&response(false)));
        assert!(conflicting.revision().is_empty());
        assert_eq!(conflicting.patch()["preprocessing.enabled"], false);
    }

    #[test]
    fn detected_profile_and_saved_selection_use_localized_labels() {
        for (locale, active_label, selected_label) in [
            (Locale::English, "Active profile: High", "Integrated"),
            (Locale::Czech, "Aktivní profil: Vysoký", "Integrovaný"),
        ] {
            let mut draft = Draft::from_response(&json!({
                "success": true,
                "config": {"hardware": {"profile": "auto"}, "_hardware": {"profile": "high"}},
                "settings_provenance": {"entries": [{
                    "key": "hardware.profile", "default": "auto", "effective": "auto",
                    "source": "file changed since Hub load", "saved_override": "integrated"
                }]}
            }));
            let context = egui::Context::default();
            context.enable_accesskit();
            let output = crate::run_ui_frame(&context, egui::RawInput::default(), |ui| {
                draft.render(ui, locale);
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for label in [active_label, selected_label] {
                assert!(
                    nodes.iter().any(|(_, node)| {
                        node.label() == Some(label) || node.value() == Some(label)
                    }),
                    "Missing hardware profile label: {label}"
                );
            }
            assert_eq!(draft.original["hardware.profile"], "integrated");
            assert_eq!(draft.edited["hardware.profile"], "integrated");
            assert!(draft.patch().is_empty());
        }
    }

    #[test]
    fn active_profile_requires_a_reported_detection() {
        for hardware in [
            Value::Null,
            json!({"profile": "auto"}),
            json!({"profile": "high", "inventory_deferred": true}),
            json!({"profile": "high", "detection_error": "RuntimeError"}),
            json!({"profile": "unknown"}),
        ] {
            let draft = Draft::from_response(&json!({
                "success": true,
                "config": {"hardware": {"profile": "high"}, "_hardware": hardware}
            }));
            assert!(draft.detected_profile.is_none());
            assert_eq!(draft.edited["hardware.profile"], "high");
        }
    }

    #[test]
    fn settings_preview_exposes_values_without_internal_keys() {
        for (locale, current, proposed, field, on, off) in [
            (
                Locale::English,
                "Current setting",
                "Proposed",
                "Repository tools",
                "On",
                "Off",
            ),
            (
                Locale::Czech,
                "Aktuální nastavení",
                "Navrhovaná hodnota",
                "Nástroje pro repozitáře",
                "Zapnuto",
                "Vypnuto",
            ),
        ] {
            for width in [390.0, 980.0] {
                let mut draft = Draft::from_response(&json!({
                    "success": true, "config": {"features": {"repo": true}},
                    "settings_provenance": {"revision": "a".repeat(64), "entries": []}
                }));
                draft.edited.insert("features.repo".into(), json!(false));
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 1000.0),
                        )),
                        ..Default::default()
                    },
                    |ui| assert!(!draft.render(ui, locale)),
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                let labels: Vec<_> = nodes
                    .iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect();
                for expected in [current, proposed, field, on, off] {
                    assert!(
                        labels.iter().any(|label| label.contains(expected)),
                        "missing {expected} at {width}: {labels:?}"
                    );
                }
                assert!(labels.iter().all(|label| !label.contains("features.repo")));
                assert_eq!(draft.patch()["features.repo"], false);
            }
        }
    }

    fn asset_pending_receipt(revision: &str) -> Value {
        json!({
            "success": true, "restart_required": true, "revision": revision,
            "agent_assets": {
                "status": "pending_restart_and_refresh", "settings_revision": revision,
                "published": false
            }
        })
    }

    #[test]
    fn pending_agent_assets_requires_an_exact_typed_write_receipt() {
        let revision = "a".repeat(64);
        let receipt = asset_pending_receipt(&revision);
        assert_eq!(pending_agent_assets_revision(&receipt), Some(revision.as_str()));
        for (key, malformed) in [
            ("success", json!(false)),
            ("success", json!(1)),
            ("restart_required", json!(false)),
            ("restart_required", json!("true")),
            ("revision", json!("A".repeat(64))),
            ("revision", json!("a")),
            ("outcome_unknown", json!(true)),
            ("outcome_unknown", json!(null)),
            ("outcome_unknown", json!("false")),
            ("applied_live", json!(true)),
            ("applied_live", json!(null)),
        ] {
            let mut bad = receipt.clone();
            bad[key] = malformed;
            assert_eq!(pending_agent_assets_revision(&bad), None, "{key}");
        }
        for (key, malformed) in [
            ("status", json!("not_required_for_this_update")),
            ("status", json!("published")),
            ("status", Value::Null),
            ("settings_revision", json!("b".repeat(64))),
            ("settings_revision", Value::Null),
            ("published", json!(true)),
            ("published", json!("false")),
            ("published", Value::Null),
        ] {
            let mut bad = receipt.clone();
            bad["agent_assets"][key] = malformed;
            assert_eq!(pending_agent_assets_revision(&bad), None, "{key}");
        }
        let mut missing = receipt.clone();
        missing["agent_assets"].as_object_mut().unwrap().remove("published");
        assert_eq!(pending_agent_assets_revision(&missing), None);
        missing.as_object_mut().unwrap().remove("agent_assets");
        assert_eq!(pending_agent_assets_revision(&missing), None);
        let live_false = json!({
            "success":true, "restart_required":true, "revision":revision,
            "applied_live":false, "outcome_unknown":false,
            "agent_assets":receipt["agent_assets"]
        });
        assert_eq!(pending_agent_assets_revision(&live_false), Some(revision.as_str()));
    }

    #[test]
    fn last_pending_agent_assets_survives_generic_reads_without_claiming_publication() {
        let old_rev = "a".repeat(64);
        let new_rev = "b".repeat(64);
        let response = |revision: &str, profile: &str| json!({
            "success":true,"config":{"hardware":{"profile":profile},"features":{"repo":true}},
            "settings_provenance":{"revision":revision,"entries":[]}
        });
        let mut draft = Draft::from_response(&response(&old_rev, "high"));
        assert!(draft.last_pending_agent_assets_revision.is_none());
        draft.edited.insert("hardware.profile".into(), json!("cpu"));
        let patch = draft.patch();
        let mut receipt = asset_pending_receipt(&new_rev);
        receipt["settings"] = Value::Object(patch.clone());

        let mut wrong = receipt.clone();
        wrong["settings"]["hardware.profile"] = json!("low");
        let mut refused = draft.clone();
        refused.acknowledge_save(&patch, &old_rev, &wrong);
        assert!(refused.last_pending_agent_assets_revision.is_none());

        draft.acknowledge_save(&patch, &old_rev, &receipt);
        assert_eq!(draft.last_pending_agent_assets_revision.as_deref(), Some(new_rev.as_str()));
        assert_eq!(draft.active["hardware.profile"], "high");
        assert_eq!(draft.original["hardware.profile"], "cpu");
        assert!(draft.patch().is_empty());

        // Reconnecting and observing the newly loaded profile is NOT evidence
        // that any generated agent files were refreshed or published.
        let observed = Draft::from_response(&response(&new_rev, "cpu"));
        let mut draft = Draft::merge_observed(draft, observed);
        assert_eq!(draft.active["hardware.profile"], "cpu");
        assert_eq!(draft.last_pending_agent_assets_revision.as_deref(), Some(new_rev.as_str()));
        assert!(draft.agent_assets_notice().contains("not verified"));

        draft.edited.insert("features.repo".into(), json!(false));
        let other_rev = "c".repeat(64);
        let observed = Draft::from_response(&response(&other_rev, "high"));
        let mut draft = Draft::merge_observed(draft, observed);
        assert!(draft.revision().is_empty());
        assert_eq!(draft.patch()["features.repo"], false);
        assert_eq!(draft.last_pending_agent_assets_revision.as_deref(), Some(new_rev.as_str()));

        // Reset receipts are separate from save patches and retain exact
        // revision authority without changing the displayed active fields.
        let mut reset = asset_pending_receipt(&other_rev);
        draft.observe_reset_agent_assets(&reset);
        assert_eq!(draft.last_pending_agent_assets_revision.as_deref(), Some(new_rev.as_str()));
        reset["reset"] = json!(true);
        draft.observe_reset_agent_assets(&reset);
        assert_eq!(draft.last_pending_agent_assets_revision.as_deref(), Some(other_rev.as_str()));
        assert_eq!(draft.active["hardware.profile"], "cpu");
        reset["agent_assets"]["published"] = json!(true);
        draft.observe_reset_agent_assets(&reset);
        assert_eq!(draft.last_pending_agent_assets_revision.as_deref(), Some(other_rev.as_str()));
    }

    #[test]
    fn agent_asset_notice_and_unknown_saved_values_are_accessible_in_both_languages() {
        for locale in [Locale::English, Locale::Czech] {
            for known in [false, true] {
                let revision = "a".repeat(64);
                let mut draft = Draft::from_response(&json!({
                    "success":true,"config":{"hardware":{"profile":"high"}},
                    "settings_provenance":{"revision":revision,"entries":[
                        {"key":"hardware.profile","default":"auto","effective":"high",
                         "source":"file changed since Hub load"}
                    ]}
                }));
                if known {
                    let mut reset = asset_pending_receipt(&revision);
                    reset["reset"] = json!(true);
                    draft.observe_reset_agent_assets(&reset);
                }
                let notice = translations::text(locale, draft.agent_assets_notice());
                let unknown_setting = translations::text(locale,
                    "Configuration files differ from loaded settings. Next active values are not verified.");
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(980.0, 1000.0),
                        )),
                        ..Default::default()
                    },
                    |ui| assert!(!draft.render(ui, locale)),
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                for label in [notice, unknown_setting] {
                    assert!(nodes.iter().any(|(_, node)| {
                        node.label() == Some(label) || node.value() == Some(label)
                    }), "Missing status label: {label}");
                }
                assert!(draft.patch().is_empty());
            }
        }
    }

    #[test]
    fn save_notice_preserves_restart_and_reports_agent_refresh_failure() {
        let saved = json!({"success":true,"revision":"c".repeat(64),
            "settings":{},"restart_required":true});
        assert_eq!(save_notice(&saved), Some("Overrides saved. Restart the Hub to load them."));
        for refresh in [
            json!({"success":false,"error":"PermissionError"}),
            json!({"skills":{"skipped":false,"error":"PermissionError"}}),
            json!({"policy":{"skipped":false,"success":false}}),
            json!({"policy":{"skipped":false,"success":true,"complete":false}}),
        ] {
            let mut receipt = saved.clone();
            receipt["agent_assets_refresh"] = refresh;
            let notice = save_notice(&receipt).unwrap();
            assert!(notice.contains("Restart the Hub") && notice.contains("refresh incomplete"));
        }
        let mut skipped = saved;
        skipped["agent_assets_refresh"] = json!({"policy":{"skipped":true}});
        assert_eq!(save_notice(&skipped), Some("Overrides saved. Restart the Hub to load them."));
    }

    #[test]
    fn acknowledged_overrides_remain_editable_and_separate_from_active_settings() {
        let response = |saved| {
            json!({"success":true,"config":{
                "hardware":{"profile":"auto"},"features":{"repo":true}
            },"settings_provenance":{"revision":"c".repeat(64),"entries":[
                {"key":"hardware.profile","effective":"auto","default":"auto",
                    "source":"file changed since Hub load","saved_override":saved},
                {"key":"features.repo","effective":true,"default":true,
                    "source":"defaults","saved_override":0}
            ]}})
        };
        let mut draft = Draft::from_response(&response(Value::Null));
        draft.edited.insert("hardware.profile".into(), json!("cpu"));
        let submitted = draft.patch();
        let revision = draft.revision().to_owned();
        draft.edited.insert("features.repo".into(), json!(false));
        let receipt = json!({
            "success":true,"revision":"d".repeat(64),"settings":submitted,"restart_required":true
        });
        draft.acknowledge_save(&submitted, &revision, &receipt);
        assert_eq!(draft.original["hardware.profile"], "cpu");
        assert_eq!(draft.active["hardware.profile"], "auto");
        assert_eq!(draft.original["features.repo"], true);
        assert_eq!(draft.revision(), "d".repeat(64));
        assert_eq!(
            draft.patch(),
            json!({"features.repo":false}).as_object().unwrap().clone()
        );
        assert_eq!(
            save_notice(&receipt),
            Some("Overrides saved. Restart the Hub to load them.")
        );

        let refreshed = Draft::from_response(&response(json!("cpu")));
        assert_eq!(refreshed.original, draft.original);
        assert!(refreshed.patch().is_empty());
        let mut retained = Draft::merge_observed(draft, refreshed);
        retained
            .edited
            .insert("hardware.profile".into(), json!("auto"));
        assert_eq!(retained.patch()["hardware.profile"], "auto");
        assert_eq!(retained.patch()["features.repo"], false);
        let revision = retained.revision().to_owned();
        retained.acknowledge_save(&retained.patch(), &revision, &receipt);
        assert!(
            retained.revision().is_empty(),
            "A receipt for different values cannot enable another save"
        );
        assert_eq!(retained.patch()["hardware.profile"], "auto");
        assert_eq!(retained.original["hardware.profile"], "cpu");
    }

    #[test]
    fn appearance_round_trips_eframe_theme_preferences() {
        for appearance in [Appearance::Light, Appearance::Dark, Appearance::System] {
            assert_eq!(
                Appearance::from_preference(appearance.preference()),
                appearance
            );
        }
        let ctx = egui::Context::default();
        ctx.set_theme(Appearance::Dark.preference());
        let memory = ctx.memory(|memory| memory.clone());
        let restored = egui::Context::default();
        restored.memory_mut(|restored| *restored = memory);
        assert_eq!(
            Appearance::from_preference(restored.options(|options| options.theme_preference)),
            Appearance::Dark
        );
    }

    #[test]
    fn home_status_keeps_unknown_offline_error_and_checking_distinct() {
        assert_eq!(
            HubEntryStatus::from_signals(Some(true), false, false),
            HubEntryStatus::Online
        );
        assert_eq!(
            HubEntryStatus::from_signals(Some(false), false, false),
            HubEntryStatus::Offline
        );
        assert_eq!(
            HubEntryStatus::from_signals(None, true, false),
            HubEntryStatus::Checking
        );
        assert_eq!(
            HubEntryStatus::from_signals(None, false, true),
            HubEntryStatus::Error
        );
        assert_eq!(
            HubEntryStatus::from_signals(None, false, false),
            HubEntryStatus::Unknown
        );
    }

    #[test]
    fn only_changed_observed_fields_are_written() {
        let mut draft = Draft::from_response(
            &json!({"success":true,"config":{"features":{"tasks":true,"dashboard":true},"hardware":{"profile":"cpu"}}}),
        );
        assert!(draft.patch().is_empty());
        assert!(!draft.edited.contains_key("features.rag"));
        assert!(!draft.edited.contains_key("features.dashboard"));
        draft.edited.insert("features.tasks".into(), json!(false));
        assert_eq!(
            draft.patch(),
            json!({"features.tasks":false}).as_object().unwrap().clone()
        );
    }

    #[test]
    fn settings_source_metadata_is_displayed_as_typed_safe_rows() {
        let draft = Draft::from_response(&json!({
            "success":true,
            "config":{"features":{"tasks":false},"hardware":{"profile":"high"}},
            "settings_provenance":{"available":true,"revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","entries":[
                {"key":"features.tasks","default":true,"effective":false,"source":"user config"},
                {"key":"features.secret","default":"x","effective":"x","source":"user config"},
                {"key":"features.rag","default":true,"effective":false,"source":"untrusted path"}
            ]}
        }));
        assert_eq!(draft.revision(), "a".repeat(64));
        assert_eq!(
            draft.provenance,
            vec![(
                "features.tasks".into(),
                "true".into(),
                "false".into(),
                "user config".into()
            )]
        );
        assert!(draft.patch().is_empty());
    }

    #[test]
    fn canonical_non_secret_settings_and_telemetry_provenance_are_exposed() {
        let draft = Draft::from_response(&json!({
            "success":true,
            "config":{
                "hardware":{"profile":"balanced"},
                "preprocessing":{"enabled":true},
                "code_intelligence":{"enabled":true,"serena_enabled":false},
                "features":{"status":true,"repo":true,"tasks":true,"rag":true,
                    "commands":true,"coord":true,"artifacts":true,"code_intelligence":true,
                    "preprocessing":true,"subagents":true,"agent_os":true,"work_orchestrator":true}
            },
            "settings_provenance":{"revision":"a".repeat(64),"entries":[
                {"key":"telemetry.mode","default":"minimal","effective":"off","source":"user config"},
                {"key":"laya.api_key","default":"secret","effective":"secret","source":"user config"}
            ]}
        }));

        assert_eq!(draft.original.len(), FLAGS.len() + 1);
        assert_eq!(draft.original["hardware.profile"], "balanced");
        assert_eq!(
            draft
                .provenance
                .iter()
                .map(|row| row.0.as_str())
                .collect::<Vec<_>>(),
            ["telemetry.mode"]
        );
        assert_eq!(draft.patch().len(), 0);
    }

    #[test]
    fn telemetry_effective_mode_is_available_for_current_choice_feedback() {
        let draft = Draft::from_response(&json!({
            "success":true,
            "config":{},
            "settings_provenance":{"revision":"a".repeat(64),"entries":[
                {"key":"telemetry.mode","default":"minimal","effective":"off","source":"user config"}
            ]}
        }));

        assert_eq!(draft.effective_telemetry_mode(), Some("off"));

        let unknown = Draft::from_response(&json!({
            "success":true,
            "config":{},
            "settings_provenance":{"revision":"a".repeat(64),"entries":[
                {"key":"telemetry.mode","default":"minimal","effective":"secret","source":"user config"}
            ]}
        }));
        assert_eq!(unknown.effective_telemetry_mode(), None);
    }
}

#[cfg(test)]
mod write_outcome_tests {
    use super::{write_disposition, WriteDisposition};
    use serde_json::json;

    #[test]
    fn reset_rejection_before_persistence_preserves_draft_authority() {
        let mut rejection = json!({
            "action":"reset", "success":false, "status_code":400,
            "error_code":"config_update_rejected", "failure_stage":"reload",
            "terminal":true, "retryable":false
        });
        assert_eq!(write_disposition(&Ok(rejection.clone())), WriteDisposition::Rejected);
        assert_eq!(super::save_notice(&rejection), Some("Reset failed. Check the base configuration. Your overrides were kept."));
        rejection["outcome_unknown"] = json!(true);
        assert_eq!(super::save_notice(&rejection), None);
        assert_eq!(write_disposition(&Ok(rejection)), WriteDisposition::NeedsReload);
    }

    #[test]
    fn settings_write_outcomes_preserve_retryable_drafts_and_fence_stale_revisions() {
        assert_eq!(
            write_disposition(&Ok(
                json!({"success":false,"error_code":"validation_error","retryable":false})
            )),
            WriteDisposition::Rejected
        );
        assert_eq!(
            write_disposition(&Ok(
                json!({"success":false,"error_code":"revision_conflict","retryable":true})
            )),
            WriteDisposition::NeedsReload
        );
        assert_eq!(
            write_disposition(&Err("transport outcome unknown".into())),
            WriteDisposition::NeedsReload
        );
        assert_eq!(
            write_disposition(&Ok(json!({"success":true,"restart_required":true}))),
            WriteDisposition::Applied
        );
    }
}
