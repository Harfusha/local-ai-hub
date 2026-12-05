//! Shared lookup for the screen-scoped English/Czech UI catalogs.

use crate::settings::Locale;

pub(crate) fn text(
    locale: Locale,
    english: &'static str,
    catalog: &[(&'static str, &'static str)],
) -> &'static str {
    if locale == Locale::Czech {
        catalog
            .iter()
            .find_map(|(source, translated)| (*source == english).then_some(*translated))
            .unwrap_or(english)
    } else {
        english
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SETTINGS: &[(&str, &str)] = &[("Language", "Jazyk")];

    #[test]
    fn catalog_lookup_keeps_english_default_and_falls_back_for_missing_keys() {
        assert_eq!(text(Locale::English, "Language", SETTINGS), "Language");
        assert_eq!(text(Locale::Czech, "Language", SETTINGS), "Jazyk");
        assert_eq!(
            text(Locale::Czech, "Untranslated", SETTINGS),
            "Untranslated"
        );
    }
}
