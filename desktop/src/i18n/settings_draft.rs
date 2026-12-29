use super::Locale;

const CATALOG: &[(&str, &str)] = &[
    (
        "Load configuration first. Unknown values cannot be edited.",
        "Nejprve načtěte konfiguraci. Neznámé hodnoty nelze upravovat.",
    ),
    ("Advanced features", "Pokročilé funkce"),
    ("Defaults and active sources", "Výchozí hodnoty a aktivní zdroje"),
    (
        "This draft has no current save revision. Refresh to recheck; if the source changed, review your edits, discard them, and refresh again.",
        "Tento návrh nemá aktuální revizi pro uložení. Obnovte data a znovu je ověřte; pokud se zdroj změnil, zkontrolujte úpravy, zahoďte je a obnovte data znovu.",
    ),
    ("No source details", "Žádné podrobnosti o zdrojích"),
    (
        "Setting source details are unavailable.",
        "Podrobnosti o zdrojích nastavení nejsou dostupné.",
    ),
    ("Default", "Výchozí"),
    ("Effective", "Efektivní"),
    ("Source", "Zdroj"),
    ("Hardware profile", "Hardwarový profil"),
    ("Active profile:", "Aktivní profil:"),
    ("Saved override:", "Uložená hodnota:"),
    ("Saved overrides differ from active values.", "Uložené hodnoty se liší od aktivních."),
    (
        "A confirmed settings change required a Hub restart and agent-file refresh. Current generated files are not verified.",
        "Potvrzená změna nastavení vyžadovala restart Hubu a aktualizaci souborů agentů. Aktuální vygenerované soubory nejsou ověřeny.",
    ),
    (
        "Current generated agent files are not verified.",
        "Aktuální vygenerované soubory agentů nejsou ověřeny.",
    ),
    (
        "Configuration files differ from loaded settings. Next active values are not verified.",
        "Konfigurační soubory se liší od načteného nastavení. Příští aktivní hodnoty nejsou ověřeny.",
    ),
    ("Hardware profile: unavailable", "Hardwarový profil: není dostupný"),
    ("Indexing & retrieval", "Indexování a vyhledávání"),
    ("Tools & integrations", "Nástroje a integrace"),
    ("Agent workflows", "Pracovní postupy agentů"),
    ("unavailable", "není dostupné"),
    ("Discard edits", "Zahodit úpravy"),
    ("Review and save changes", "Zkontrolovat a uložit změny"),
    ("Pending changes", "Neuložené změny"),
    ("Setting", "Nastavení"),
    ("Current setting", "Aktuální nastavení"),
    ("Proposed", "Navrhovaná hodnota"),
    ("Effect", "Dopad"),
    ("More about", "Více o nastavení"),
    ("Setting key", "Klíč nastavení"),
    (
        "Changes resource use for model requests",
        "Mění využití prostředků při požadavcích na model",
    ),
    (
        "Changes repository indexing and retrieval",
        "Mění indexování a vyhledávání v repozitářích",
    ),
    (
        "Changes code search and context",
        "Mění hledání kódu a kontext",
    ),
    ("Changes agent workflows", "Mění pracovní postupy agentů"),
    ("Changes available Hub tools", "Mění dostupné nástroje Hubu"),
    ("On", "Zapnuto"),
    ("Off", "Vypnuto"),
    (
        "Review these changes before saving. The Hub may need to restart.",
        "Před uložením zkontrolujte změny. Hub může potřebovat restart.",
    ),
    ("Preprocessing enabled", "Předzpracování zapnuto"),
    ("Code intelligence enabled", "Inteligence pro práci s kódem zapnuta"),
    ("Serena integration", "Integrace Serena"),
    ("Status tools", "Nástroje pro stav"),
    ("Repository tools", "Nástroje pro repozitáře"),
    ("Task tools", "Nástroje pro úlohy"),
    ("RAG", "RAG"),
    ("Command broker", "Zprostředkovatel příkazů"),
    ("Coordination", "Koordinace"),
    ("Artifacts", "Artefakty"),
    ("Code intelligence feature", "Funkce inteligence pro práci s kódem"),
    ("Preprocessing feature", "Funkce předzpracování"),
    ("Subagents", "Podřízení agenti"),
    ("Agent OS", "Agent OS"),
    ("Work orchestrator", "Orchestrátor práce"),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
