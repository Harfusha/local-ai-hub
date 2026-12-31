use crate::settings::Locale;
use serde_json::{json, Value};

#[derive(Clone, Default)]
struct Inputs {
    path: String,
    sha256: String,
    confirmed: bool,
    smoke: bool,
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
            "CPU preprocessing comparison",
            "Porovnání CPU preprocessing receptů",
        ),
        |ui| {
            ui.small(if inputs.smoke {
                label(locale,
                    "Runs one native smoke check on a staged pack. No download or activation.",
                    "Spustí jeden nativní smoke test připraveného packu. Bez stahování a aktivace.")
            } else {
                label(locale,
                    "Runs a reviewed comparison on an already staged pack. No download or activation.",
                    "Spustí schválené porovnání na připraveném packu. Bez stahování a aktivace.")
            });
            let previous_smoke = inputs.smoke;
            ui.horizontal(|ui| {
                ui.radio_value(&mut inputs.smoke, false, label(locale, "Comparison", "Porovnání"));
                ui.radio_value(&mut inputs.smoke, true, label(locale, "Staged smoke", "Smoke připraveného packu"));
            });
            if previous_smoke != inputs.smoke {
                inputs.confirmed = false;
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
            }
            ui.checkbox(
                &mut inputs.confirmed,
                label(
                    locale,
                    if inputs.smoke { "I authorize this exact staged CPU smoke." } else { "I authorize this exact CPU comparison." },
                    if inputs.smoke { "Schvaluji tento přesný CPU smoke." } else { "Schvaluji toto přesné CPU porovnání." },
                ),
            );
            let ready =
                inputs.confirmed && !inputs.path.trim().is_empty() && valid_sha256(&inputs.sha256);
            if ui
                .add_enabled(
                    ready,
                    egui::Button::new(if inputs.smoke {
                        label(locale, "Run staged smoke", "Spustit smoke")
                    } else {
                        label(locale, "Run comparison", "Spustit porovnání")
                    }),
                )
                .clicked()
            {
                inputs.confirmed = false;
                request = Some(super::request(
                    "model_manage",
                    json!({
                        "action": if inputs.smoke { "smoke_staged_cpu_preprocessing" } else { "evaluate_cpu_preprocessing_recipes" },
                        "confirmed": true,
                        "request_path": inputs.path,
                        "request_sha256": inputs.sha256
                    }),
                ));
            }
        },
    );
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
