use super::Locale;

const CATALOG: &[(&str, &str)] = &[
    (
        "Load configuration first. Unknown values cannot be edited.",
        "Nejprve načtěte konfiguraci. Neznámé hodnoty nelze upravovat.",
    ),
    (
        "Edit loaded settings. Saving writes only changed overrides; server validates the batch. Telemetry changes use separate live controls.",
        "Upravte načtené nastavení. Uložení zapíše pouze změněné přepisy; dávku ověří server. Telemetrii lze měnit samostatnými živými ovládacími prvky.",
    ),
    ("Feature switches", "Přepínače funkcí"),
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
    ("Draft profile", "Návrh profilu"),
    ("Hardware profile: unavailable", "Hardwarový profil: není dostupný"),
    ("Indexing & retrieval", "Indexování a vyhledávání"),
    ("Tools & integrations", "Nástroje a integrace"),
    ("Agent workflows", "Pracovní postupy agentů"),
    ("unavailable", "není dostupné"),
    ("Changed fields", "Změněné položky"),
    ("Discard edits", "Zahodit úpravy"),
    ("Review and save overrides", "Zkontrolovat a uložit přepisy"),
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
