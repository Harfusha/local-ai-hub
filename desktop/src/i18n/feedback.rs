use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    ("Outcome needs checking", "Je třeba ověřit výsledek"),
    ("Request failed", "Požadavek selhal"),
    ("Selected project unavailable", "Vybraný projekt není dostupný"),
    (
        "Choose another project, or restore this folder and reload.",
        "Vyberte jiný projekt nebo obnovte složku a potom zobrazení načtěte znovu.",
    ),
    ("Select another project", "Vybrat jiný projekt"),
    ("Resolve the current prompt first.", "Nejprve vyřešte aktuální potvrzení."),
    (
        "The selected project folder isn't available. Choose another project or restore the folder.",
        "Vybraný projekt není dostupný. Vyberte jiný projekt nebo obnovte složku.",
    ),
    (
        "The requested project path could not be found.",
        "Požadovanou cestu k projektu se nepodařilo najít.",
    ),
    ("Local AI Hub isn't responding.", "Local AI Hub neodpovídá."),
    (
        "Couldn't verify the selected project's current state.",
        "Aktuální stav vybraného projektu se nepodařilo ověřit.",
    ),
    ("Reload current view", "Obnovit aktuální zobrazení"),
    (
        "Read current state. This does not repeat the failed operation.",
        "Načte aktuální stav. Selhanou operaci znovu nespustí.",
    ),
    (
        "Check what happened before repeating this operation.",
        "Než operaci zopakujete, ověřte, co se stalo.",
    ),
    ("Error details", "Podrobnosti chyby"),
    (
        "reload to obtain fresh state",
        "obnovte zobrazení a načtěte aktuální stav",
    ),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
