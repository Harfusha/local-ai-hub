const CATALOG: &[(&str, &str)] = &[
    ("Tasks across projects", "Úlohy napříč projekty"),
    ("Read-only tasks from registered, available projects. Open a project to change its tasks.", "Přehled úloh z dostupných registrovaných projektů. Pro změnu úloh otevřete konkrétní projekt."),
    ("Each project's task snapshot is read separately; refresh for updated results.", "Snímky úloh jednotlivých projektů se načítají samostatně; pro aktuální výsledky obnovte přehled."),
    ("Waiting to read the next project.", "Čeká se na načtení dalšího projektu."),
    ("Search tasks", "Hledat úlohy"), ("Status", "Stav"), ("All statuses", "Všechny stavy"),
    ("Refresh / apply filters", "Obnovit / použít filtry"), ("Load tasks", "Načíst úlohy"),
    ("Stop after current read", "Zastavit po aktuálním načtení"),
    ("Apply filters to search the entire registered scope, not only loaded rows.", "Použijte filtry pro hledání ve všech registrovaných projektech, nejen v načtených řádcích."),
    ("Hub not ready or another operation is running.", "Hub není připraven nebo probíhá jiná operace."),
    ("Loading stopped. Results below may be incomplete.", "Načítání zastaveno. Výsledky níže mohou být neúplné."),
    ("Project inventory unavailable", "Seznam projektů není dostupný"), ("Loading tasks", "Načítají se úlohy"),
    ("Projects checked", "Zkontrolované projekty"), ("Excluded", "Vynecháno"),
    ("No registered projects.", "Žádné registrované projekty."),
    ("No eligible project roots. See exclusions below.", "Žádné dostupné projekty. Důvody vynechání jsou níže."),
    ("Partial inventory: unavailable or unscanned tasks are not zero.", "Neúplný přehled: počet nedostupných nebo nenačtených úloh není nula."),
    ("Open project tasks", "Otevřít úlohy projektu"), ("Not loaded", "Nenačteno"),
    ("Read failed", "Načtení selhalo"), ("Unknown", "Neznámé"), ("Loaded tasks", "Načtené úlohy"),
    ("Reported total", "Nahlášený celkový počet"), ("Reported active", "Nahlášené aktivní"),
    ("No tasks match the applied filters.", "Žádné úlohy neodpovídají použitým filtrům."),
    ("This project's page is incomplete.", "Stránka tohoto projektu je neúplná."),
    ("Task ID", "ID úlohy"), ("Goal", "Cíl"), ("Next action", "Další krok"),
    ("Display limit reached. Open project tasks for the rest.", "Dosažen limit zobrazení. Pro zbývající úlohy otevřete projekt."),
    ("Load more", "Načíst další"), ("Load this project", "Načíst tento projekt"),
    ("Excluded project roots", "Vynechané složky projektů"), ("Missing root identity", "Chybí identita složky"),
    ("Duplicate registered root", "Duplicitní registrovaná složka"), ("Metadata only", "Pouze metadata"),
    ("Missing folder", "Chybějící složka"), ("Availability not confirmed", "Dostupnost nepotvrzena"),
    ("Batch limit; open project separately", "Limit dávky; otevřete projekt samostatně"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
