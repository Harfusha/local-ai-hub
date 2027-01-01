use crate::settings::Locale;
use serde_json::{json, Value};

#[derive(Clone, Default)]
struct Inputs {
    path: String,
    sha256: String,
    confirmed: bool,
    campaign_confirmed: bool,
    mode: u8,
}

fn label(locale: Locale, english: &'static str, czech: &'static str) -> &'static str {
    match locale {
        Locale::English => english,
        Locale::Czech => czech,
    }
}

fn valid_sha256(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

/// Render a local operator action. Editing never submits or starts a model.
pub(super) fn controls(
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    locale: Locale,
    id: egui::Id,
) -> Option<Value> {
    let mut inputs = ctx
        .data(|data| data.get_temp::<Inputs>(id))
        .unwrap_or_default();
    let mut request = None;
    ui.collapsing(
        label(
            locale,
            "Recipe qualification and settings",
            "Kvalifikace a nastavení receptů",
        ),
        |ui| {
            ui.small(match inputs.mode {
                1 => label(locale,
                    "Runs one native smoke check on a staged pack. No download or activation.",
                    "Spustí jeden nativní smoke test připraveného packu. Bez stahování a aktivace."),
                2 => label(locale, "Preview the reviewed settings request. No settings are written.",
                    "Náhled schváleného požadavku. Nastavení se nezapisuje."),
                3 => label(locale, "Write the reviewed settings projection. Runtime reload is separate.",
                    "Zapíše schválenou projekci nastavení. Načtení runtime je samostatné."),
                6 => label(locale, "Compares staged Qwen CUDA recipes with an explicit GPU budget. No activation.",
                    "Porovná připravené Qwen CUDA recepty s výslovným limitem GPU. Bez aktivace."),
                7 => label(locale, "Runs one device-bound CUDA smoke on a staged pack. No activation.",
                    "Spustí jeden CUDA smoke připraveného packu na ověřeném zařízení. Bez aktivace."),
                8 => label(locale, "Preview the reviewed CUDA settings. No settings are written.",
                    "Náhled schváleného CUDA nastavení. Bez zápisu."),
                9 => label(locale, "Write the reviewed CUDA settings. Worker reload is separate.",
                    "Zapíše schválené CUDA nastavení. Načtení workeru je samostatné."),
                10 => label(locale, "Restore the prior settings revision from the reviewed receipt.",
                    "Obnoví předchozí revizi nastavení ze schváleného dokladu."),
                5 => label(locale, "Compares pinned Nomic CPU embeddings on the reviewed holdout. No activation.",
                    "Porovná připnuté Nomic CPU embeddingy na schválené sadě. Bez aktivace."),
                4 => label(locale, "Restore the prior settings revision from the reviewed receipt.",
                    "Obnoví předchozí revizi nastavení ze schváleného dokladu."),
                _ => label(locale,
                    "Runs a reviewed comparison on an already staged pack. No download or activation.",
                    "Spustí schválené porovnání na připraveném packu. Bez stahování a aktivace."),
            });
            let previous_mode = inputs.mode;
            ui.horizontal(|ui| {
                ui.radio_value(&mut inputs.mode, 0, label(locale, "Preprocessing", "Preprocessing"));
                ui.radio_value(&mut inputs.mode, 5, label(locale, "Embedding", "Embedding"));
                ui.radio_value(&mut inputs.mode, 1, label(locale, "Staged smoke", "Smoke připraveného packu"));
                ui.radio_value(&mut inputs.mode, 2, label(locale, "Preview", "Náhled"));
                ui.radio_value(&mut inputs.mode, 3, label(locale, "Apply", "Zapsat"));
                ui.radio_value(&mut inputs.mode, 4, label(locale, "Rollback", "Vrátit"));
            });
            ui.horizontal_wrapped(|ui| {
                ui.radio_value(&mut inputs.mode, 6, label(locale, "CUDA comparison", "CUDA porovnání"));
                ui.radio_value(&mut inputs.mode, 7, label(locale, "CUDA smoke", "CUDA smoke"));
                ui.radio_value(&mut inputs.mode, 8, label(locale, "CUDA preview", "CUDA náhled"));
                ui.radio_value(&mut inputs.mode, 9, label(locale, "CUDA apply", "CUDA zápis"));
                ui.radio_value(&mut inputs.mode, 10, label(locale, "CUDA rollback", "CUDA vrátit"));
            });
            if previous_mode != inputs.mode {
                inputs.confirmed = false;
                inputs.campaign_confirmed = false;
            }
            ui.label(label(
                locale,
                "Reviewed request file under C:/AI/benchmarks",
                "Zkontrolovaný požadavek v C:/AI/benchmarks",
            ));
            let changed_path = ui.text_edit_singleline(&mut inputs.path).changed();
            ui.label(label(locale, "Request SHA-256", "SHA-256 požadavku"));
            let changed_hash = ui.text_edit_singleline(&mut inputs.sha256).changed();
            if changed_path || changed_hash {
                inputs.confirmed = false;
                inputs.campaign_confirmed = false;
            }
            if matches!(inputs.mode, 0 | 5 | 6) {
                ui.checkbox(&mut inputs.campaign_confirmed, label(locale,
                    "Authorize all repetitions if this request contains a campaign.",
                    "Schvaluji všechna opakování, pokud požadavek obsahuje kampaň."));
            }
            ui.checkbox(
                &mut inputs.confirmed,
                label(
                    locale,
                    match inputs.mode {
                        1 => "I authorize this exact staged CPU smoke.",
                        2 => "I authorize this settings preview.",
                        3 => "I authorize writing this settings projection.",
                        4 => "I authorize restoring this settings revision.",
                        6 => "I authorize this exact CUDA comparison and GPU budget.",
                        7 => "I authorize this exact staged CUDA smoke and GPU budget.",
                        8 => "I authorize this CUDA settings preview.",
                        9 => "I authorize writing this CUDA settings projection.",
                        10 => "I authorize restoring this settings revision.",
                        5 => "I authorize this exact CPU embedding comparison.",
                        _ => "I authorize this exact CPU comparison.",
                    },
                    match inputs.mode {
                        1 => "Schvaluji tento přesný CPU smoke.",
                        2 => "Schvaluji tento náhled nastavení.",
                        3 => "Schvaluji zápis této projekce nastavení.",
                        4 => "Schvaluji obnovu této revize nastavení.",
                        6 => "Schvaluji toto přesné CUDA porovnání a limit GPU.",
                        7 => "Schvaluji tento přesný CUDA smoke a limit GPU.",
                        8 => "Schvaluji tento náhled CUDA nastavení.",
                        9 => "Schvaluji zápis této projekce CUDA nastavení.",
                        10 => "Schvaluji obnovu této revize nastavení.",
                        5 => "Schvaluji toto přesné CPU embedding porovnání.",
                        _ => "Schvaluji toto přesné CPU porovnání.",
                    },
                ),
            );
            let ready =
                inputs.confirmed && !inputs.path.trim().is_empty() && valid_sha256(&inputs.sha256);
            if ui
                .add_enabled(
                    ready,
                    egui::Button::new(match inputs.mode {
                        1 => label(locale, "Run staged smoke", "Spustit smoke"),
                        2 => label(locale, "Preview settings", "Náhled nastavení"),
                        3 => label(locale, "Apply settings", "Zapsat nastavení"),
                        4 => label(locale, "Roll back settings", "Vrátit nastavení"),
                        6 => label(locale, "Run CUDA comparison", "Spustit CUDA porovnání"),
                        7 => label(locale, "Run CUDA smoke", "Spustit CUDA smoke"),
                        8 => label(locale, "Preview CUDA settings", "Náhled CUDA nastavení"),
                        9 => label(locale, "Apply CUDA settings", "Zapsat CUDA nastavení"),
                        10 => label(locale, "Roll back CUDA settings", "Vrátit CUDA nastavení"),
                        5 => label(locale, "Run embedding comparison", "Spustit porovnání embeddingů"),
                        _ => label(locale, "Run comparison", "Spustit porovnání"),
                    }),
                )
                .clicked()
            {
                inputs.confirmed = false;
                let mut args = json!({
                    "action": match inputs.mode {
                        1 => "smoke_staged_cpu_preprocessing",
                        2 => "preview_qualified_cpu_preprocessing_settings",
                        3 => "apply_qualified_cpu_preprocessing_settings",
                        4 => "rollback_qualified_cpu_preprocessing_settings",
                        6 => "evaluate_cuda_preprocessing_recipes",
                        7 => "smoke_staged_cuda_preprocessing",
                        8 => "preview_qualified_cuda_preprocessing_settings",
                        9 => "apply_qualified_cuda_preprocessing_settings",
                        10 => "rollback_qualified_cuda_preprocessing_settings",
                        _ => "evaluate_cpu_preprocessing_recipes",
                    },
                    "confirmed": true,
                    "request_path": inputs.path,
                    "request_sha256": inputs.sha256
                });
                if inputs.mode == 5 {
                    args["comparison_kind"] = json!("embedding");
                }
                if inputs.campaign_confirmed && matches!(inputs.mode, 0 | 5 | 6) {
                    args["campaign_confirmed"] = json!(true);
                }
                inputs.campaign_confirmed = false;
                request = Some(super::request("model_manage", args));
            }
        },
    );
    ctx.data_mut(|data| data.insert_temp(id, inputs));
    stock_controls(ui, ctx, locale, id.with("stock_preparation")).or(request)
}

#[derive(Clone, Default)]
struct StockInputs {
    path: String,
    sha256: String,
    memory: String,
    vram: String,
    revision: String,
    confirmed: bool,
    smoke: bool,
    downloads: bool,
    settings: bool,
}

fn stock_controls(
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    locale: Locale,
    id: egui::Id,
) -> Option<Value> {
    let mut inputs = ctx
        .data(|data| data.get_temp::<StockInputs>(id))
        .unwrap_or_default();
    let mut request = None;
    ui.collapsing(label(locale, "Prepare qualified stock recipe", "Připravit kvalifikovaný stock recept"), |ui| {
        ui.small(label(locale, "Uses reviewed request. Native smoke needs a separate consent and resource budget.",
            "Použije zkontrolovaný požadavek. Nativní smoke vyžaduje samostatný souhlas a limit zdrojů."));
        let mut changed = false;
        for (caption, value) in [
            (label(locale, "Request file under C:/AI/benchmarks", "Požadavek v C:/AI/benchmarks"), &mut inputs.path),
            (label(locale, "Request SHA-256", "SHA-256 požadavku"), &mut inputs.sha256),
            (label(locale, "RAM limit MiB", "Limit RAM MiB"), &mut inputs.memory),
            (label(locale, "VRAM limit MiB (CUDA only)", "Limit VRAM MiB (jen CUDA)"), &mut inputs.vram),
            (label(locale, "Config revision (preprocessing settings only)", "Revize konfigurace (jen preprocessing)"), &mut inputs.revision),
        ] {
            ui.label(caption);
            changed |= ui.text_edit_singleline(value).changed();
        }
        changed |= ui.checkbox(&mut inputs.downloads, label(locale, "Allow missing artifact downloads", "Povolit stažení chybějících artefaktů")).changed();
        changed |= ui.checkbox(&mut inputs.settings, label(locale, "Write pending preprocessing settings", "Zapsat čekající preprocessing nastavení")).changed();
        if changed {
            inputs.confirmed = false;
            inputs.smoke = false;
        }
        ui.checkbox(&mut inputs.smoke, label(locale, "I authorize bounded native smoke", "Schvaluji omezený nativní smoke"));
        ui.checkbox(&mut inputs.confirmed, label(locale, "I confirm this exact staging request and selected writes", "Potvrzuji tento přesný požadavek a zvolené zápisy"));
        let memory = inputs.memory.parse::<u32>().ok().filter(|n| (512..=32768).contains(n));
        let vram = inputs.vram.parse::<u32>().ok().filter(|n| (512..=131072).contains(n));
        let ready = inputs.confirmed && inputs.smoke && !inputs.path.trim().is_empty()
            && valid_sha256(&inputs.sha256) && memory.is_some()
            && (inputs.vram.is_empty() || vram.is_some())
            && (!inputs.settings || valid_sha256(&inputs.revision));
        if ui.add_enabled(ready, egui::Button::new(label(locale, "Stage and smoke", "Připravit a ověřit"))).clicked() {
            let mut args = json!({"action": "prepare_qualified_stock_recipe", "confirmed": true,
                "downloads_confirmed": inputs.downloads, "smoke_confirmed": true,
                "memory_limit_mib": memory, "request_path": inputs.path, "request_sha256": inputs.sha256});
            if let Some(value) = vram { args["vram_budget_mib"] = json!(value); }
            if inputs.settings {
                args["settings_confirmed"] = json!(true);
                args["expected_config_revision"] = json!(inputs.revision);
            }
            inputs.confirmed = false;
            inputs.smoke = false;
            request = Some(super::request("model_manage", args));
        }
    });
    ctx.data_mut(|data| data.insert_temp(id, inputs));
    request
}

#[cfg(test)]
mod tests {
    use super::valid_sha256;

    #[test]
    fn requires_lowercase_sha256() {
        assert!(valid_sha256(&"a".repeat(64)));
        assert!(!valid_sha256(&"A".repeat(64)));
        assert!(!valid_sha256(&"a".repeat(63)));
    }
}
