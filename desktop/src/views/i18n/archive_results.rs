const CATALOG: &[(&str, &str)] = &[
    ("Recent background transfers", "Přenosy dokončené na pozadí"),
    ("Transfer", "Přenos"),
    ("Result", "Výsledek"),
    ("Waiting for transfer details.", "Čekám na údaje o přenosu."),
    ("Transfer in progress.", "Přenos probíhá."),
    ("This transfer cannot be stopped from this window. Wait for its result.", "Tento přenos nelze v tomto okně zastavit. Počkejte na jeho výsledek."),
    ("Transfer finished. Waiting for confirmation.", "Bajty přeneseny. Čekám na potvrzení výsledku."),
    ("Transfer byte counts do not match. Waiting for the result.", "Počty bajtů nesouhlasí. Čekám na výsledek."),
    ("Uploading archive", "Odesílání archivu"),
    ("Downloading archive", "Stahování archivu"),
    ("Project export", "Export projektu"),
    ("Project import", "Import projektu"),
    ("Encrypted support archive", "Šifrovaný archiv podpory"),
    ("Not reported", "Nezadáno"),
    ("Restored counts were not reported.", "Počty obnovených položek nebyly uvedeny."),
    ("File references restored", "Obnovené odkazy na soubory"),
    ("Content cards restored", "Obnovené karty obsahu"),
    ("Search chunks restored", "Obnovené části indexu hledání"),
    ("Agent records restored", "Obnovené záznamy agentů"),
    ("Records restored", "Obnovené záznamy"),
    ("Import incomplete. Hub will attempt recovery from the staged archive on startup; this receipt does not confirm success. Check the project before another import.", "Import není dokončen. Hub se při spuštění pokusí obnovit data z připraveného archivu; toto potvrzení nedokládá úspěch. Před dalším importem zkontrolujte projekt."),
    ("The Hub reported an incomplete transfer. Check the recorded result before starting another transfer.", "Hub oznámil nedokončený přenos. Před dalším přenosem zkontrolujte zaznamenaný výsledek."),
    ("Completion could not be established from this receipt. Check the destination and current Hub state before trying again.", "Z tohoto potvrzení nelze ověřit dokončení. Před opakováním zkontrolujte cíl a aktuální stav Hubu."),
    ("Temporary import files still await cleanup. The import result and restored counts are shown separately below.", "Dočasné soubory importu čekají na odstranění. Výsledek importu a počty obnovených položek jsou uvedeny níže zvlášť."),
    ("The Hub marked this result as degraded.", "Hub označil tento výsledek jako omezený."),
    ("The reported destination differs from the reviewed project. Inspect both paths before using the restored data.", "Uvedený cíl se liší od zkontrolovaného projektu. Před použitím obnovených dat ověřte obě cesty."),
    ("Showing the first 8 of {} reported warnings. All fields remain in the technical result.", "Zobrazeno prvních 8 z {} upozornění. Všechna pole zůstávají v technickém výsledku."),
    ("Import completed", "Import dokončen"),
    ("Only included index data was restored. Indexing is queued; keep source files in the target and check Projects before symbol search.", "Obnovena byla jen obsažená indexovaná data. Indexování čeká; ponechte zdrojové soubory v cíli a před hledáním symbolů zkontrolujte Projekty."),
    ("Only included index data was restored. Indexing is not configured; check Projects for available data.", "Obnovena byla jen obsažená indexovaná data. Indexování není nastaveno; dostupná data ověřte v Projektech."),
    ("Only included index data was restored. Hub reports indexing complete; check Projects for the data you need.", "Obnovena byla jen obsažená indexovaná data. Hub hlásí dokončené indexování; potřebná data ověřte v Projektech."),
    ("Only included index data was restored. Indexing status is unknown; check Projects before relying on search.", "Obnovena byla jen obsažená indexovaná data. Stav indexování není znám; před spoléháním na hledání zkontrolujte Projekty."),
    ("Only included index data was restored. Reindexing is required; check Projects for its status.", "Obnovena byla jen obsažená indexovaná data. Je nutné znovu indexovat; stav ověřte v Projektech."),
    ("Only included index data was restored. Reindexing was not reported as required; check Projects for its status.", "Obnovena byla jen obsažená indexovaná data. Nutnost reindexace nebyla uvedena; stav ověřte v Projektech."),
    ("Verify indexing in Projects", "Ověřit indexování v Projektech"),
    ("Archive saved", "Archiv uložen"),
    ("Incomplete", "Nedokončeno"),
    ("Hub-reported cancellation", "Hub hlásí zrušení"),
    ("The Hub reported a cancelled transfer. Check the source and destination, including any partial result, before trying again.", "Hub oznámil zrušený přenos. Před opakováním zkontrolujte zdroj, cíl i případný částečný výsledek."),
    ("Failed", "Selhalo"),
    ("Not started", "Nebylo spuštěno"),
    ("Outcome unknown", "Výsledek neznámý"),
    ("Back to archive actions", "Zpět na akce archivu"),
    ("Cleanup pending", "Čeká na odstranění"),
    ("Source ZIP", "Zdrojový ZIP"),
    ("Saved ZIP", "Uložený ZIP"),
    ("Requested ZIP destination", "Požadované umístění ZIP"),
    ("Copy ZIP path", "Kopírovat cestu k ZIP"),
    ("Uploaded", "Nahráno"),
    ("Written", "Zapsáno"),
    ("Reported destination project", "Uvedený cílový projekt"),
    ("Copy destination path", "Kopírovat cestu k cíli"),
    ("Reviewed project", "Zkontrolovaný projekt"),
    ("Copy reviewed path", "Kopírovat zkontrolovanou cestu"),
    ("Exported project", "Exportovaný projekt"),
    ("Copy project path", "Kopírovat cestu k projektu"),
    ("This encrypted archive may contain sensitive traces, paths, tasks, and memories. Store it privately and share it only with trusted recipients.", "Tento šifrovaný archiv může obsahovat citlivé stopy, cesty, úkoly a vzpomínky. Uchovávejte ho v soukromí a sdílejte jen s důvěryhodnými příjemci."),
    ("Save the password separately. Closing its display discards it.", "Heslo si uložte odděleně. Zavřením zobrazení se heslo odstraní."),
    ("Reveal archive password", "Zobrazit heslo archivu"),
    ("Hide and discard archive password", "Skrýt a odstranit heslo archivu"),
    ("Copy archive password", "Kopírovat heslo archivu"),
    ("Archive password unavailable. A saved copy is required to recover the archive.", "Heslo archivu není k dispozici. K obnově archivu je potřeba uložená kopie hesla."),
    ("Receipt details", "Podrobnosti potvrzení"),
    ("Import ID", "ID importu"),
    ("Workspace", "Pracovní prostor"),
    ("Hub version", "Verze Hubu"),
    ("Reported status", "Uvedený stav"),
    ("Error code", "Kód chyby"),
    ("Details unavailable", "Podrobnosti nejsou k dispozici"),
    ("HTTP status", "Stav HTTP"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::text;
    use crate::settings::Locale;

    #[test]
    fn archive_copy_uses_czech_catalog_and_keeps_english_default() {
        assert_eq!(text(Locale::Czech, "Project export"), "Export projektu");
        assert_eq!(text(Locale::English, "Project export"), "Project export");
        assert_eq!(
            text(Locale::Czech, "This encrypted archive may contain sensitive traces, paths, tasks, and memories. Store it privately and share it only with trusted recipients."),
            "Tento šifrovaný archiv může obsahovat citlivé stopy, cesty, úkoly a vzpomínky. Uchovávejte ho v soukromí a sdílejte jen s důvěryhodnými příjemci."
        );
    }
}
