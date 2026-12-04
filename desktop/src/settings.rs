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

const PROFILES: &[&str] = &[
    "auto",
    "cpu",
    "integrated",
    "low",
    "balanced",
    "medium",
    "high",
    "max",
];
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
    original: Map<String, Value>,
    edited: Map<String, Value>,
    provenance: Vec<(String, String, String, String)>,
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
        Ok(value) if value["success"] == true => WriteDisposition::Applied,
        Ok(value) if value["error_code"] == "revision_conflict" || value["retryable"] == true => {
            WriteDisposition::NeedsReload
        }
        Ok(_) => WriteDisposition::Rejected,
    }
}

impl Draft {
    pub fn from_response(response: &Value) -> Self {
        let mut original = Map::new();
        if response["success"] != true {
            return Self::default();
        }
        let config = &response["config"];
        if let Some(profile) = config
            .pointer("/hardware/profile")
            .and_then(Value::as_str)
            .filter(|p| PROFILES.contains(p))
        {
            original.insert("hardware.profile".into(), Value::String(profile.into()));
        }
        for (key, _) in FLAGS {
            let pointer = format!("/{}", key.replace('.', "/"));
            if let Some(value) = config.pointer(&pointer).and_then(Value::as_bool) {
                original.insert((*key).into(), Value::Bool(value));
            }
        }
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
                        value
                            .as_str()
                            .filter(|profile| PROFILES.contains(profile))
                            .map(str::to_owned)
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
                allowed_sources
                    .contains(&source)
                    .then(|| (key.to_owned(), default, effective, source.to_owned()))
            })
            .collect();
        let revision = response["settings_provenance"]["revision"]
            .as_str()
            .filter(|value| {
                value.len() == 64
                    && value
                        .bytes()
                        .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
            })
            .unwrap_or_default()
            .to_owned();
        Self {
            edited: original.clone(),
            original,
            provenance,
            revision,
        }
    }

    pub fn revision(&self) -> &str {
        &self.revision
    }

    pub(super) fn invalidate(&mut self) {
        self.revision.clear();
    }

    pub(super) fn merge_observed(mut current: Self, observed: Self) -> Self {
        if current.patch().is_empty() {
            return observed;
        }
        // A fresh observation may renew authority only if the draft's exact
        // baseline is unchanged. Otherwise keep the user's edits for review.
        if current.original == observed.original {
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
        if self.original.is_empty() {
            ui.label(translations::text(
                locale,
                "Load configuration first. Unknown values cannot be edited.",
            ));
            return false;
        }
        ui.small(translations::text(
            locale,
            "Edit loaded settings. Saving writes only changed overrides; server validates the batch. Telemetry changes use separate live controls.",
        ));
        let pane_id = ui.scope_id().with("settings_draft_pane");
        let mut show_sources = ui
            .data(|data| data.get_temp::<bool>(pane_id))
            .unwrap_or(false);
        ui.horizontal_wrapped(|ui| {
            ui.selectable_value(
                &mut show_sources,
                false,
                translations::text(locale, "Feature switches"),
            );
            ui.selectable_value(
                &mut show_sources,
                true,
                translations::text(locale, "Defaults and active sources"),
            );
        });
        ui.data_mut(|data| data.insert_temp(pane_id, show_sources));
        ui.add_space(8.0);
        if self.revision.is_empty() {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    locale,
                    "This draft has no current save revision. Refresh to recheck; if the source changed, review your edits, discard them, and refresh again.",
                ),
            );
        }
        if show_sources {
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
        } else {
            if let Some(Value::String(profile)) = self.edited.get_mut("hardware.profile") {
                ui.horizontal_wrapped(|ui| {
                    ui.label(translations::text(locale, "Hardware profile"));
                    egui::ComboBox::from_label(translations::text(locale, "Draft profile"))
                        .selected_text(profile.as_str())
                        .show_ui(ui, |ui| {
                            for candidate in PROFILES {
                                ui.selectable_value(profile, (*candidate).into(), *candidate);
                            }
                        });
                });
            } else {
                ui.label(translations::text(locale, "Hardware profile: unavailable"));
            }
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
                        if let Some(Value::Bool(value)) = self.edited.get_mut(*key) {
                            ui.add_sized(
                                egui::vec2(240.0_f32.min(ui.available_width()), 32.0),
                                egui::Checkbox::new(value, translations::text(locale, label)),
                            );
                        } else {
                            ui.add_sized(
                                egui::vec2(240.0_f32.min(ui.available_width()), 32.0),
                                egui::Label::new(
                                    egui::RichText::new(format!(
                                        "{}: {}",
                                        translations::text(locale, label),
                                        translations::text(locale, "unavailable")
                                    ))
                                    .small(),
                                ),
                            );
                        }
                    }
                });
            }
        }
        ui.add_space(10.0);
        ui.separator();
        let count = self.patch().len();
        let mut save = false;
        ui.horizontal_wrapped(|ui| {
            ui.label(format!(
                "{}: {count}",
                translations::text(locale, "Changed fields")
            ));
            if ui
                .add_enabled(
                    count > 0,
                    egui::Button::new(translations::text(locale, "Discard edits")),
                )
                .clicked()
            {
                self.edited = self.original.clone();
            }
            save = ui
                .add_enabled(
                    count > 0 && !self.revision.is_empty(),
                    egui::Button::new(translations::text(locale, "Review and save overrides")),
                )
                .clicked();
        });
        save
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn locale_defaults_to_english_and_round_trips_supported_values() {
        assert_eq!(Locale::from_storage(None), Locale::English);
        assert_eq!(Locale::from_storage(Some("unknown")), Locale::English);
        for locale in [Locale::English, Locale::Czech] {
            assert_eq!(Locale::from_storage(Some(locale.storage_value())), locale);
        }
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
}

#[cfg(test)]
mod write_outcome_tests {
    use super::{write_disposition, WriteDisposition};
    use serde_json::json;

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
