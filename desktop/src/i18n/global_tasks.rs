const CATALOG: &[(&str, &str)] = &[
    ("Search all projects", "Hledat ve všech projektech"),
    ("The current request finishes.", "Aktuální požadavek se dokončí."),
    ("Tasks across projects", "Úlohy napříč projekty"),
    ("Open a project to edit its tasks.", "Pro úpravu úloh otevřete projekt."),
    ("Waiting for next project", "Čeká se na další projekt"),
    ("Search tasks", "Hledat úlohy"), ("Status", "Stav"), ("All statuses", "Všechny stavy"),
    ("Refresh", "Obnovit"), ("Load tasks", "Načíst úlohy"),
    ("Stop loading", "Zastavit načítání"),
    ("Filters not applied.", "Filtry nejsou použity."),
    ("Hub unavailable or busy.", "Hub není dostupný nebo právě pracuje."),
    ("Loading stopped. Results may be incomplete.", "Načítání zastaveno. Výsledky mohou být neúplné."),
    ("Project inventory unavailable", "Seznam projektů není dostupný"), ("Loading tasks", "Načítají se úlohy"),
    ("Projects checked", "Zkontrolované projekty"), ("Excluded", "Vynecháno"),
    ("No registered projects.", "Žádné registrované projekty."),
    ("No available projects. See exclusions below.", "Žádné dostupné projekty. Důvody jsou níže."),
    ("Results are incomplete.", "Výsledky nejsou úplné."),
    ("Open project tasks", "Otevřít úlohy projektu"), ("Not loaded", "Nenačteno"),
    ("Read failed", "Načtení selhalo"), ("Unknown", "Neznámé"), ("Loaded tasks", "Načtené úlohy"),
    ("Total tasks", "Úloh celkem"), ("Active tasks", "Aktivní úlohy"),
    ("No tasks match the applied filters.", "Žádné úlohy neodpovídají použitým filtrům."),
    ("Project results incomplete.", "Výsledky projektu nejsou úplné."),
    ("Task ID", "ID úlohy"), ("Goal", "Cíl"), ("Next action", "Další krok"),
    ("Preview limit reached. Open project tasks.", "Limit náhledu dosažen. Otevřete úlohy projektu."),
    ("Load more", "Načíst další"), ("Load this project", "Načíst tento projekt"),
    ("Excluded projects", "Vynechané projekty"), ("Project path missing", "Chybí cesta projektu"),
    ("Duplicate project path", "Duplicitní cesta projektu"), ("Metadata only", "Pouze metadata"),
    ("Missing folder", "Chybějící složka"), ("Availability not confirmed", "Dostupnost nepotvrzena"),
    ("Batch limit. Open project separately.", "Limit načítání. Otevřete projekt samostatně."),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
