use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    ("Agent storage", "Úložiště agentů"),
    ("Inspect the persisted state used by agents and their active work.", "Prohlédněte uložený stav agentů a jejich aktivní práci."),
    ("Load the storage inspector", "Načíst inspektor úložiště"),
    ("Agent storage inspection is unavailable until its action is present in the loaded catalog.", "Kontrola úložiště agentů bude dostupná, až se její akce objeví v načteném katalogu."),
    ("Load agent storage actions", "Načíst akce úložiště agentů"),
    ("Inspect agent storage", "Prohlédnout úložiště agentů"),
    ("Maintenance", "Údržba"),
    ("Keep the Hub's stored state and running services in order.", "Udržujte uložený stav Hubu a běžící služby v pořádku."),
    ("Maintenance catalog needed", "Je potřeba katalog údržby"),
    ("One or more maintenance actions are missing from the catalog. Reload it before continuing.", "V katalogu chybí jedna či více akcí údržby. Než budete pokračovat, načtěte jej znovu."),
    ("Load maintenance actions", "Načíst akce údržby"),
    ("Available", "Dostupné"),
    ("Maintenance actions", "Akce údržby"),
    ("Service maintenance", "Údržba služeb"),
    ("Choose an operation to review its target.", "Vyberte operaci a zkontrolujte její cíl."),
    ("Review and remove stored data that is no longer needed.", "Zkontrolujte uložená data, která již nejsou potřeba, a odstraňte je."),
    ("Restart the selected Hub service.", "Restartovat vybranou službu Hubu."),
    ("Read the current state before deciding what to change.", "Než se rozhodnete, co změnit, načtěte aktuální stav."),
    ("Run the Hub's recovery workflow and review its result.", "Spustit obnovu Hubu a zkontrolovat její výsledek."),
    ("Run this registered maintenance workflow and review the result in Activity.", "Spustit tuto registrovanou údržbu a zkontrolovat výsledek v Aktivitě."),
    ("Optimize databases", "Optimalizovat databáze"),
    ("Purge expired cache (7 days)", "Vymazat prošlou mezipaměť (7 dní)"),
    ("Cleanup stale agent state", "Vyčistit zastaralý stav agentů"),
    ("Purge detailed traces", "Vymazat podrobné trasování"),
    ("Reset all statistics", "Vynulovat všechny statistiky"),
    ("Clean build/cache files", "Vyčistit soubory sestavení a mezipaměti"),
    ("Cleanup agent state and inspect ports", "Vyčistit stav agentů a zkontrolovat porty"),
    ("Optimize offline databases", "Optimalizovat offline databáze"),
    ("Remove build outputs and cache files. The next build may take longer.", "Odstraní výstupy sestavení a mezipaměť. Další sestavení může trvat déle."),
    ("Check port usage and clean up stale agent state.", "Zkontroluje využití portů a vyčistí zastaralé záznamy agentů."),
    ("Optimize offline databases and check the result in Activity.", "Provede optimalizaci offline databází. Výsledek najdete v Aktivitě."),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
