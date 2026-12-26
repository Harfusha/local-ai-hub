use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    (
        "Model preparation stopped because Windows had too little available commit memory. Check memory usage before starting another model.",
        "Příprava modelu skončila kvůli nedostatku dostupné potvrzené paměti Windows. Před spuštěním dalšího modelu zkontrolujte využití paměti.",
    ),
    ("The current task list timed out. Run history shows recorded attempts and may be out of date.", "Načtení úloh překročilo časový limit. Historie běhů obsahuje zaznamenané pokusy a nemusí být aktuální."),
    ("The Hub did not respond in time. Check the queue and running jobs.", "Hub neodpověděl včas. Zkontrolujte frontu a běžící úlohy."),
    (
        "The Hub encountered an internal error. Open Service logs in Diagnostics and check the latest errors for this request.",
        "V Hubu došlo k vnitřní chybě. V Diagnostice otevřete Protokoly služby a zkontrolujte poslední chyby tohoto požadavku.",
    ),
    ("Outcome needs checking", "Je třeba ověřit výsledek"),
    ("Request failed", "Požadavek selhal"),
    ("Plan changed", "Plán se změnil"),
    (
        "This plan changed. Read the latest version, reapply your edits, then save again.",
        "Plán se změnil. Načtěte aktuální verzi, znovu proveďte úpravy a uložte je.",
    ),
    ("ZIP download incomplete", "Stažení souboru ZIP je neúplné"),
    (
        "Check the selected target, then confirm Export project again.",
        "Zkontrolujte cílové umístění a znovu potvrďte Exportovat projekt.",
    ),
    ("Access denied", "Přístup odepřen"),
    ("The Hub denied this request. Check the selected project and your permissions before trying again.", "Hub požadavek odmítl. Zkontrolujte vybraný projekt a svoje oprávnění."),
    ("Telemetry disabled", "Telemetrie je vypnutá"),
    (
        "Detailed telemetry is off. Select Telemetry > Detailed telemetry in Settings to enable this view. Detailed telemetry may retain sensitive request content.",
        "Toto zobrazení zapnete v Nastavení výběrem Telemetrie > Podrobná telemetrie. Podrobná telemetrie může uchovávat citlivý obsah požadavků.",
    ),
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
        "Review Knowledge for this project, then return to the incident draft. This error does not mean initialization is always required.",
        "Zkontrolujte Knowledge tohoto projektu a vraťte se ke konceptu incidentu. Tato chyba neznamená, že je vždy nutná inicializace.",
    ),
    (
        "Open this project's Knowledge",
        "Otevřít Knowledge tohoto projektu",
    ),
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
