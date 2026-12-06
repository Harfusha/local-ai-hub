use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    ("Running", "Probíhá"),
    ("Completed", "Dokončeno"),
    ("Failed", "Selhalo"),
    ("Outcome unknown", "Výsledek není známý"),
    ("Outcome not reported", "Výsledek nebyl uveden"),
    ("All", "Vše"),
    ("Needs attention", "Vyžaduje pozornost"),
    ("Background operation", "Operace na pozadí"),
    ("Current workspace", "Aktuální pracovní prostor"),
    ("Previous workspace", "Předchozí pracovní prostor"),
    ("Review work that continues while you move around the Hub.", "Sledujte práci, která pokračuje při přechodu mezi částmi Hubu."),
    ("This session keeps up to 32 background results. Dismissing a result only removes it from this list.", "Tato relace uchovává až 32 výsledků na pozadí. Skrytím se výsledek pouze odebere z tohoto seznamu."),
    ("Search activity", "Hledat v aktivitě"),
    ("Operation, outcome or message…", "Operace, výsledek nebo zpráva…"),
    ("Current workspace only", "Pouze aktuální pracovní prostor"),
    ("Remove only these successful results from this session list.", "Odebrat z tohoto seznamu relace pouze tyto úspěšné výsledky."),
    ("Clear filters", "Zrušit filtry"),
    ("No background activity yet", "Zatím žádná aktivita na pozadí"),
    ("You can leave a view while an operation runs. Its result will be kept here.", "Během běhu operace můžete přejít jinam. Její výsledek se zde uchová."),
    ("No activity matches these filters", "Žádná aktivita neodpovídá filtrům"),
    ("Change the outcome filter or search, or include previous workspaces.", "Změňte filtr výsledku nebo hledání, případně zahrňte předchozí pracovní prostory."),
    ("Show all activity", "Zobrazit veškerou aktivitu"),
    ("IN PROGRESS", "PROBÍHÁ"),
    ("RETAINED RESULTS", "UCHOVANÉ VÝSLEDKY"),
    ("Waiting for this operation to return. You can keep working in another view.", "Čeká se na výsledek této operace. Mezitím můžete pracovat v jiné části."),
    ("Check the current state before repeating this operation; its effect is not confirmed.", "Před opakováním operace ověřte aktuální stav; její výsledek není potvrzen."),
    ("A response arrived without an explicit success or failure outcome.", "Odpověď neobsahuje výslovný výsledek úspěchu ani selhání."),
    ("The operation reported success.", "Operace oznámila úspěch."),
    ("The operation reported a failure. Inspect its details for the reason.", "Operace oznámila selhání. Důvod zjistíte v podrobnostech."),
    ("Result details", "Podrobnosti výsledku"),
    ("Dismiss result", "Skrýt výsledek"),
    ("Remove this retained result from the session list.", "Odebrat tento uchovaný výsledek ze seznamu relace."),
    ("Operations", "Operace"),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
