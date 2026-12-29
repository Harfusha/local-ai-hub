const CATALOG: &[(&str, &str)] = &[
    ("Plans", "Plány"),
    ("Plan board", "Přehled plánů"),
    ("Trace content", "Obsah stopy"),
    ("Read cached business progress", "Načíst uložený průběh logiky projektu"),
    ("Trace detail", "Detail stopy"),
    ("Vision captures", "Záznamy Vision"),
    ("Vision review", "Kontrola Vision"),
    ("Export project", "Export projektu"),
    ("Import project", "Import projektu"),
    ("Export encrypted diagnostics", "Export šifrované diagnostiky"),
    ("operation", "operace"),
    ("operations", "operací"),
    ("response could not be matched; outcome unknown.", "odpověď nelze přiřadit; výsledek není znám."),
    ("has unknown outcome", "má neznámý výsledek"),
    ("completed successfully", "byla úspěšně dokončena"),
    ("returned a failure", "vrátila chybu"),
    ("returned a response", "vrátila odpověď"),
    ("failed", "selhala"),
    ("for a previous repository scope; result retained.", "v předchozím rozsahu repozitáře; výsledek zůstal uložen."),
    ("for a previous view; result retained.", "v předchozím zobrazení; výsledek zůstal uložen."),
    ("Save or discard a draft before leaving this view; retained drafts have reached the session memory limit.", "Před opuštěním zobrazení koncept uložte nebo zahoďte; uložené koncepty dosáhly limitu paměti relace."),
    ("The saved response for {target} was evicted to stay within the local cache limit. Refresh to load it again.", "Uložená odpověď pro {target} byla kvůli limitu místní mezipaměti odstraněna. Načtěte ji znovu obnovením."),
    ("Refresh queued after the current read.", "Obnovení se spustí po dokončení aktuálního čtení."),
    ("already running in this view.", "už v tomto zobrazení běží."),
    ("conflicts with an operation already running in this view.", "je v konfliktu s operací, která už v tomto zobrazení běží."),
    ("Operator operation unavailable:", "Operace správce není dostupná:"),
    ("Select a repository root before running this operation.", "Před spuštěním operace vyberte kořenovou složku repozitáře."),
    ("Retained trace content loaded. Live trace selection is unchanged.", "Uložený obsah stopy byl načten. Výběr živé stopy zůstává beze změny."),
    ("Retained content could not be loaded. The selected trace and last readable page are kept.", "Uložený obsah se nepodařilo načíst. Vybraná stopa a poslední čitelná stránka zůstaly zachovány."),
    ("Retained content response kept in history because its trace or page changed.", "Odpověď uloženého obsahu zůstala v historii, protože se změnila stopa nebo stránka."),
    ("Log sources loaded.", "Zdroje protokolů načteny."),
    ("Log response retained because its source or page changed.", "Odpověď protokolu zůstala zachována, protože se změnil zdroj nebo stránka."),
    ("Log request failed.", "Požadavek na protokol selhal."),
    ("The response did not identify the selected trace. Refresh it to load matching data.", "Odpověď neoznačila vybranou stopu. Obnovte ji a načtěte odpovídající data."),
    ("Trace response retained because the selected trace changed or its identity could not be matched.", "Odpověď stopy zůstala zachována, protože se vybraná stopa změnila nebo její totožnost nelze ověřit."),
    ("Trace refresh failed. Live updates are paused; the last recorded content is still available.", "Obnovení stopy selhalo. Živé aktualizace jsou pozastavené; poslední zaznamenaný obsah je stále dostupný."),
    ("Hub connection checked.", "Připojení k Hubu ověřeno."),
    ("Startup preference updated.", "Předvolba spuštění byla aktualizována."),
    ("Status check: ", "Kontrola stavu: "),
    ("Plan detail", "Podrobnosti plánu"),
    ("Plan details loaded. Select Edit details to change the reviewed fields.", "Podrobnosti plánu načteny. Ověřená pole změníte volbou Upravit podrobnosti."),
    ("Plan changed while paging. Refresh to restart at the first page.", "Plán se během stránkování změnil. Obnovením začnete znovu od první stránky."),
    ("Work changed while paging. Refresh to restart at the first page.", "Práce se během stránkování změnila. Obnovením začnete znovu od první stránky."),
    ("degraded Hub state received — review the reported dependencies", "přijat zhoršený stav Hubu — zkontrolujte uvedené závislosti"),
    ("operation failed — inspect details", "operace selhala — prohlédněte si podrobnosti"),
    ("response received", "odpověď přijata"),
    ("operation completed", "operace dokončena"),
    ("Knowledge query", "Hledání v deklaracích"),
    ("Private chat list", "Výpis soukromých konverzací"),
    ("Private chat get", "Načtení soukromé konverzace"),
    ("Private chat ask", "Soukromý dotaz"),
    ("Private chat delete", "Smazání soukromé konverzace"),
    ("Refresh project business logic", "Obnovit business logiku projektu"),
    ("Browse business logic sources", "Procházet zdroje business logiky"),
    ("Open matching source", "Otevřít odpovídající zdroj"),
    ("Next business search results", "Další výsledky hledání business logiky"),
    ("No current matches on this page. Continue to search.", "Na této stránce nejsou aktuální shody. Pokračujte v hledání."),
    ("Restart business search", "Znovu spustit hledání business logiky"),
    ("Search results changed or could not be checked. Restart the search.", "Výsledky hledání se změnily nebo je nelze ověřit. Spusťte hledání znovu."),
    ("Search continuation is unavailable. Browse business logic sources to continue.", "Pokračování hledání není dostupné. Pokračujte procházením zdrojů business logiky."),
    ("Source links are unavailable for this search. Browse sources to continue.", "Odkazy na zdroje nejsou pro toto hledání dostupné. Pokračujte procházením zdrojů."),
    ("Previous source file", "Předchozí zdrojový soubor"),
    ("Next source file", "Další zdrojový soubor"),
    ("Next business logic claims", "Další tvrzení business logiky"),
    ("Previous business logic claims", "Předchozí tvrzení business logiky"),
    ("Restart business logic claims", "Znovu načíst tvrzení business logiky"),
    ("The business logic draft changed. Restart browsing to load the current claims.", "Návrh business logiky se změnil. Znovu načtěte aktuální tvrzení."),
    ("Business logic claims {shown}–{end} of {total}", "Tvrzení business logiky {shown}–{end} z {total}"),
    ("A claim and its citations exceed the safe page size; it is hidden rather than shown without sources.", "Tvrzení a jeho citace překračují bezpečnou velikost stránky; je skryto místo zobrazení bez zdrojů."),
    ("Static scenario step matches. Test execution is unverified.", "Statické shody kroků scénáře. Spuštění testu není ověřeno."),
    ("Some step definitions could not be checked.", "Některé definice kroků nebylo možné ověřit."),
    ("Next step definitions", "Další definice kroků"),
    ("This source file has no current business logic evidence.", "Soubor nemá aktuální důkazy business logiky."),
    ("This file's business logic is an AI draft requiring domain review.", "Business logika souboru je návrh AI vyžadující odbornou kontrolu."),
    ("Source files processed: {count}; generated drafts: {generated}; failed: {failed}", "Zpracované soubory: {count}; návrhy: {generated}; selhání: {failed}"),
    ("Source synthesis is still running.", "Syntéza zdrojů stále běží."),
    ("Source synthesis was incomplete. Refresh to retry.", "Syntéza zdroje nebyla dokončena. Obnovou ji zkusíte znovu."),
    ("Source synthesis is disabled in preprocessing settings.", "Syntéza zdrojů je vypnutá v nastavení předzpracování."),
    ("Source synthesis is incomplete.", "Syntéza zdrojů je neúplná."),
    ("Some files exceeded the source evidence limit.", "Některé soubory překročily limit zdrojových důkazů."),
    ("Some source evidence was not cited by generated drafts.", "Některé zdrojové důkazy návrhy necitují."),
    ("Search generated business logic", "Hledat v generované business logice"),
    ("Cross-file SQL relationships", "SQL vazby mezi soubory"),
    ("SQL files checked: {count}", "Zkontrolované SQL soubory: {count}"),
    ("No uniquely resolved cross-file SQL relationships.", "Žádné jednoznačné SQL vazby mezi soubory."),
    ("The SQL graph exceeded its scan limit. Export the project report for broader coverage.", "SQL graf překročil limit kontroly. Pro širší pokrytí exportujte projektový report."),
    ("The SQL graph could not verify all indexed SQL sources. Check preprocessing and refresh.", "SQL graf neověřil všechny indexované SQL zdroje. Zkontrolujte předzpracování a obnovte je."),
    ("Generated business logic search results", "Výsledky hledání v business logice"),
    ("No matching current business logic drafts were found.", "Žádné aktuální návrhy business logiky neodpovídají dotazu."),
    ("Business logic search is unavailable or the query is invalid.", "Hledání není dostupné nebo je dotaz neplatný."),
    ("Search coverage is incomplete. Some source drafts may be missing or stale.", "Pokrytí hledání je neúplné. Některé návrhy mohou chybět nebo být zastaralé."),
    ("Some source synthesis pages failed. Refresh to retry.", "Některé syntézy selhaly. Obnovou je zkusíte znovu."),
    ("Knowledge catalog", "Katalog deklarací"),
    ("Knowledge draft preview", "Náhled změn"),
    ("Save reviewed knowledge record", "Uložení deklarace"),
    ("Recover reviewed knowledge record", "Obnova uložení deklarace"),
    ("Incidents", "Incidenty"),
    ("Incident preview", "Náhled incidentu"),
    ("Incident verification", "Kontrola uloženého incidentu"),
    (" (display capped)", " (zobrazení je omezené)"),
    ("Task contract loaded at revision", "Kontrakt úkolu načten, revize"),
    ("Task details received. Your unsaved draft was kept; save or discard it before loading another revision.", "Podrobnosti úkolu přijaty. Neuložený koncept zůstal zachován; před načtením jiné revize jej uložte nebo zahoďte."),
    ("Refresh failed. Showing previously loaded data.", "Obnovení selhalo. Zobrazují se dříve načtená data."),
    ("Save or restore a plan draft before opening another; the draft memory limit has been reached.", "Před otevřením jiného plánu koncept uložte nebo obnovte; byl dosažen limit paměti konceptů."),
    ("Hub installation not found. Choose a trusted Hub folder and retry.", "Instalace Hubu nebyla nalezena. Vyberte důvěryhodnou složku Hubu a zkuste to znovu."),
    ("Desktop ready. Check the Hub installation and service.", "Desktop je připraven. Ověřte instalaci a službu Hubu."),
    ("Enter a task stream to load its events.", "Zadejte proud úkolu pro načtení událostí."),
    ("Select a repository to inspect its diagnostic data.", "Vyberte repozitář a prohlédněte si diagnostická data."),
    ("Select a registered task to inspect its data.", "Vyberte registrovaný úkol a prohlédněte si jeho data."),
    ("Select a repository root to list its async jobs.", "Vyberte kořenovou složku repozitáře a zobrazte asynchronní úlohy."),
    ("Select a repository root to list its work orders.", "Vyberte kořenovou složku repozitáře a zobrazte zadání práce."),
    ("Select an Agent OS task ID before loading the Work Center.", "Před načtením Pracovního centra vyberte ID úkolu Agent OS."),
    ("Select a repository plan ID before loading execution.", "Před načtením provádění vyberte ID plánu repozitáře."),
    ("Choose a project to inspect its export contents, or export diagnostics below.", "Vyberte projekt a prohlédněte si obsah exportu, nebo níže exportujte diagnostiku."),
    ("Select a staged manifest first.", "Nejprve vyberte připravený manifest."),
    ("may interrupt active work", "může přerušit probíhající práci"),
    ("Tray unavailable:", "Systémová lišta není dostupná:"),
    ("Restart Hub", "Restartovat Hub"),
    ("Stop Hub", "Zastavit Hub"),
    ("Start Hub", "Spustit Hub"),
    ("This can load the configured vision model and use GPU memory. The Hub may unload another model to make room. It does not send an image or run inference.", "Tímto se může načíst nastavený vision model a využít paměť GPU. Hub může kvůli místu uvolnit jiný model. Obrázek se neodesílá a inference neběží."),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::text;
    use crate::settings::Locale;

    #[test]
    fn main_catalog_keeps_english_default_and_translates_status_copy() {
        assert_eq!(
            text(Locale::English, "Hub connection checked."),
            "Hub connection checked."
        );
        assert_eq!(
            text(Locale::Czech, "Hub connection checked."),
            "Připojení k Hubu ověřeno."
        );
        assert_eq!(
            text(Locale::Czech, "Startup preference updated."),
            "Předvolba spuštění byla aktualizována."
        );
        assert_eq!(
            text(Locale::English, "Tray unavailable:"),
            "Tray unavailable:"
        );
        assert_eq!(
            text(Locale::Czech, "Tray unavailable:"),
            "Systémová lišta není dostupná:"
        );
        assert_eq!(text(Locale::Czech, "Restart Hub"), "Restartovat Hub");
        assert_eq!(text(Locale::Czech, "Stop Hub"), "Zastavit Hub");
        assert_eq!(text(Locale::Czech, "Start Hub"), "Spustit Hub");
    }
}
