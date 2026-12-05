const CATALOG: &[(&str, &str)] = &[
    ("Expand navigation", "Rozbalit navigaci"),
    ("Collapse navigation", "Sbalit navigaci"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
