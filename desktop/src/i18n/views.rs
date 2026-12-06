const CATALOG: &[(&str, &str)] = &[(
    "Worktree path (release); repository root above",
    "Cesta k worktree (vydání); kořen repozitáře je výše",
)];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
