use crate::settings::Locale;
use serde_json::{json, Value};

#[derive(Clone, Default)]
struct Inputs {
    path: String,
    sha256: String,
    confirmed: bool,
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
            ui.small(label(
                locale,
                "Runs a reviewed comparison on an already staged pack. No download or activation.",
                "Spustí schválené porovnání na připraveném packu. Bez stahování a aktivace.",
            ));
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
                    "I authorize this exact CPU comparison.",
                    "Schvaluji toto přesné CPU porovnání.",
                ),
            );
            let ready =
                inputs.confirmed && !inputs.path.trim().is_empty() && valid_sha256(&inputs.sha256);
            if ui
                .add_enabled(
                    ready,
                    egui::Button::new(label(locale, "Run comparison", "Spustit porovnání")),
                )
                .clicked()
            {
                inputs.confirmed = false;
                request = Some(super::request(
                    "model_manage",
                    json!({
                        "action": "evaluate_cpu_preprocessing_recipes",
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
