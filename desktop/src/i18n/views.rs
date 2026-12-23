const CATALOG: &[(&str, &str)] = &[
    ("Worktree ID from the lease receipt", "ID pracovního stromu z potvrzení rezervace"),
    (
        "Worktree path to release",
        "Cesta k pracovnímu stromu pro uvolnění",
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
                "Worktree path to release"
            ),
            "Worktree path to release"
        );
        assert_eq!(
            text(
                Locale::Czech,
                "Worktree path to release"
            ),
            "Cesta k pracovnímu stromu pro uvolnění"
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
