const CATALOG: &[(&str, &str)] = &[
    (
        "Worktree path (release); repository root above",
        "Cesta k pracovnímu stromu (vydání); kořen repozitáře je výše",
    ),
    (
        "Prune stale worktrees",
        "Odstranit zastaralé pracovní stromy",
    ),
    ("Release worktree", "Uvolnit pracovní strom"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn worktree_actions_keep_english_and_translate_to_czech() {
        use crate::settings::Locale;

        assert_eq!(
            text(
                Locale::English,
                "Worktree path (release); repository root above"
            ),
            "Worktree path (release); repository root above"
        );
        assert_eq!(
            text(
                Locale::Czech,
                "Worktree path (release); repository root above"
            ),
            "Cesta k pracovnímu stromu (vydání); kořen repozitáře je výše"
        );
        assert_eq!(
            text(Locale::English, "Prune stale worktrees"),
            "Prune stale worktrees"
        );
        assert_eq!(
            text(Locale::Czech, "Prune stale worktrees"),
            "Odstranit zastaralé pracovní stromy"
        );
        assert_eq!(
            text(Locale::English, "Release worktree"),
            "Release worktree"
        );
        assert_eq!(
            text(Locale::Czech, "Release worktree"),
            "Uvolnit pracovní strom"
        );
    }
}
