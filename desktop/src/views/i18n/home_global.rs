const CATALOG: &[(&str, &str)] = &[
    ("Pricing profile", "Cenový profil"),
    ("Conservative / optimistic estimate", "Pesimistický / optimistický odhad"),
    ("Conservative net tokens:", "Pesimistická čistá bilance tokenů:"),
    ("Input tokens", "Vstupní tokeny"),
    ("Output tokens", "Výstupní tokeny"),

    ("API and MCP usage", "Využití API a MCP"),
    ("Open endpoint analytics", "Otevřít statistiky endpointů"),
    ("Used", "Použité"),
    ("Unused", "Nepoužité"),
    ("Slow", "Pomalé"),
    ("Failing", "Chybující"),
    ("Since statistics were reset. Slow and failing can overlap.", "Od vynulování statistik. Pomalé a chybující položky se mohou překrývat."),

    ("Loaded model", "Načtený model"),
    ("None loaded", "Žádný načtený"),
    ("Not reported", "Bez údajů"),
    ("Cloud token balance (est.)", "Bilance cloudových tokenů (odhad)"),
    ("Cloud cost balance (est.)", "Bilance nákladů na cloud (odhad)"),
    ("Since Hub restart", "Od restartu Hubu"),
    ("Last {} days", "Za posledních {} dní"),
    ("A loaded model is not proof of use. Negative estimates mean overhead, not savings.", "Načtení modelu neznamená, že pracoval. Záporný odhad značí režii, ne úsporu."),

    ("Last indexing error", "Poslední chyba indexování"),
    ("Waiting", "Čekání"),
    ("Folder unavailable", "Složka není dostupná"),
    ("Folder last reported missing", "Složka naposledy hlášena jako chybějící"),
    ("This registered folder is missing.", "Registrovaná složka chybí."),
    ("Folder was last reported missing. Refresh projects to check again.", "Složka byla naposledy hlášena jako chybějící. Obnovte seznam projektů pro nové ověření."),
    ("Resolve the open prompt before switching projects.", "Před přepnutím projektu nejprve vyřešte otevřený dialog."),
    ("Indexing needs attention", "Indexování vyžaduje pozornost"),
    ("Indexing status stale", "Stav indexování je zastaralý"),
    ("Indexing paused", "Indexování pozastaveno"),
    ("Indexing waiting", "Indexování čeká"),
    ("Indexing degraded", "Indexování je omezené"),
    ("Indexing unavailable", "Indexování není dostupné"),
    ("Indexing", "Indexuje se"),
    ("Indexed", "Zaindexováno"),
    ("Indexing queued", "Indexování zařazeno do fronty"),
    ("Indexing idle", "Indexování nečinné"),
    ("Indexing state unreported", "Stav indexování nebyl oznámen"),
    ("Project groups", "Skupiny projektů"),
    ("Registered roots: {}", "Registrované kořenové složky: {}"),
    ("Worktrees: {}", "Pracovní stromy: {}"),
    ("Loading registered project roots…", "Načítají se registrované kořenové složky…"),
    ("Open an exact project to narrow the workspace.", "Otevřete konkrétní projekt a zúžte pracovní prostor."),
    ("Indexing disabled", "Indexování je vypnuté"),
    ("No registered projects yet", "Zatím nejsou registrované žádné projekty"),
    ("Browse projects to add a folder. Hub activity is available without selecting a project.", "Pro přidání složky otevřete Projekty. Aktivita Hubu je dostupná i bez výběru projektu."),
    ("Project inventory not reported", "Seznam projektů nebyl oznámen"),
    ("Refresh the overview or open Projects. An unavailable inventory is not an empty registration list.", "Obnovte přehled nebo otevřete Projekty. Nedostupný seznam neznamená, že nejsou registrovány žádné projekty."),
    ("Previous projects", "Předchozí projekty"),
    ("Next projects", "Další projekty"),
    ("Page {} of {}", "Strana {} z {}"),
    ("Worktree", "Pracovní strom"),
    ("Open project", "Otevřít projekt"),
    ("Partial inventory · Some records are incomplete or duplicated; affected totals are shown as —.", "Částečný seznam · Některé záznamy jsou neúplné nebo duplicitní; dotčené počty jsou označeny —."),
    ("Indexing status does not confirm that a folder is available. Check folder availability in Projects.", "Stav indexování nepotvrzuje dostupnost složky. Dostupnost složky ověřte v Projektech."),
    ("Recent requests", "Nedávné požadavky"),
    ("Latest retained HTTP records across projects and Hub sessions.", "Nejnovější uchované záznamy HTTP napříč projekty a relacemi Hubu."),
    ("Request telemetry disabled", "Telemetrie požadavků je vypnutá"),
    ("No recent request history was reported. Telemetry settings apply to future captures.", "Nedávná historie požadavků nebyla oznámena. Nastavení telemetrie platí pro budoucí záznamy."),
    ("Detailed request history unavailable", "Podrobná historie požadavků není dostupná"),
    ("Minimal telemetry reports counters without retained request records.", "Minimální telemetrie hlásí počty, ale neuchovává záznamy požadavků."),
    ("Request history not reported", "Historie požadavků nebyla oznámena"),
    ("Refresh the overview or open request history to inspect its availability.", "Obnovte přehled nebo otevřete historii požadavků a ověřte její dostupnost."),
    ("No recent records in this snapshot", "V tomto snímku nejsou žádné nedávné záznamy"),
    ("This does not establish that no tasks or model executions occurred.", "To neznamená, že neproběhly žádné úkoly ani spuštění modelu."),
    ("Last reported · Request history is stale.", "Poslední hlášení · Historie požadavků je zastaralá."),
    ("Request action unreported", "Akce požadavku nebyla oznámena"),
    ("Failed", "Selhalo"),
    ("Succeeded", "Uspělo"),
    ("Outcome unknown", "Výsledek není znám"),
    ("Time not reported", "Čas nebyl oznámen"),
    ("Project not recorded", "Projekt nebyl zaznamenán"),
    ("Project root", "Kořenová složka projektu"),
    ("Find request trace", "Najít stopu požadavku"),
    ("Hub request", "Požadavek Hubu"),
    ("Technical details", "Technické podrobnosti"),
    ("Action", "Akce"),
    ("Open", "Otevřít"),
    ("Showing up to {} of {} received records · not task or model execution totals.", "Zobrazeno až {} z {} přijatých záznamů · nejde o celkový počet úkolů ani spuštění modelů."),
    ("Performance & health", "Výkon a stav"),
    ("Explore models", "Prozkoumat modely"),
    ("Overview not loaded · Refresh to load registered projects and Hub activity.", "Přehled není načten · Obnovte jej a načtěte registrované projekty a aktivitu Hubu."),
    ("Last reported · Showing cached observations. Refresh after the Hub reconnects.", "Poslední hlášení · Zobrazená pozorování jsou z mezipaměti. Po opětovném připojení Hubu přehled obnovte."),
    ("Overview warming · Counts have not been reported yet.", "Přehled se načítá · Počty zatím nebyly oznámeny."),
    ("Last reported · Some observations are stale. Refresh before acting on them.", "Poslední hlášení · Některá pozorování jsou zastaralá. Před další akcí přehled obnovte."),
    ("Partial snapshot · Unavailable sources are shown as —.", "Částečný snímek · Nedostupné zdroje jsou označeny —."),
    ("Latest loaded observations · All registered roots; worktrees are counted separately.", "Poslední načtená pozorování · Všechny registrované kořenové složky; pracovní stromy se počítají zvlášť."),
    ("All registered projects", "Všechny registrované projekty"),
    ("Active requests", "Aktivní požadavky"),
    ("Active now", "Právě aktivní"),
    ("Active API requests", "Aktivní požadavky API"),
    ("Queued work", "Práce ve frontě"),
    ("Running work", "Spuštěná práce"),
    ("Running jobs", "Spuštěné úlohy"),
    ("Running Hub jobs", "Spuštěné úlohy Hubu"),
    ("Queued jobs", "Úlohy ve frontě"),
    ("Queued Hub jobs", "Úlohy Hubu ve frontě"),
    ("Active requests counts all requests currently running in this process. Open it to page through the list. Running and queued jobs are scheduler totals. — means not reported.", "Aktivní požadavky zahrnují všechny požadavky právě běžící v tomto procesu. Po otevření můžete seznam procházet po stránkách. Počty spuštěných úloh a úloh ve frontě hlásí plánovač. Pomlčka označuje nedostupný údaj."),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

pub(super) fn status_count(
    locale: crate::settings::Locale,
    status: &'static str,
    count: usize,
) -> String {
    format!("{}: {count}", text(locale, status))
}

#[cfg(test)]
mod tests {
    use super::status_count;
    use crate::settings::Locale;

    #[test]
    fn grouped_status_count_keeps_count_after_status_in_both_locales() {
        assert_eq!(
            status_count(Locale::English, "Folder unavailable", 2),
            "Folder unavailable: 2"
        );
        assert_eq!(
            status_count(Locale::Czech, "Folder unavailable", 2),
            "Složka není dostupná: 2"
        );
    }
}
