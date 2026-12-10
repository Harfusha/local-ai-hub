const CATALOG: &[(&str, &str)] = &[
    ("Source", "Zdroj"),
    ("Page size", "Velikost stránky"),
    ("Hub", "Hub"),
    (" · not recorded", " · nezaznamenává se"),
    (" · unavailable", " · nedostupné"),
    ("Retained archive", "Uchovaný archiv"),
    ("Current log", "Aktuální protokol"),
    ("Source family", "Skupina zdroje"),
    ("Size at source refresh", "Velikost při obnovení zdrojů"),
    ("Modified", "Změněno"),
    ("timestamp recorded", "zaznamenané časové razítko"),
    ("Recording mode", "Režim záznamu"),
    ("Disk recording", "Záznam na disk"),
    ("on", "zapnuto"),
    ("off", "vypnuto"),
    ("Debug", "Ladění"),
    ("Info", "Informace"),
    ("not recorded", "nezaznamenává se"),
    ("unavailable", "nedostupné"),
    ("Follow", "Sledovat"),
    (
        "Refresh the latest bounded snapshot every 5 seconds while this view is focused. This is not a continuous stream.",
        "Při aktivním zobrazení obnovovat omezený snímek každých 5 sekund. Nejde o nepřetržitý proud.",
    ),
    ("Latest", "Nejnovější"),
    (
        "Read a fresh tail and leave older-page history.",
        "Načíst aktuální konec a opustit historii starších stránek.",
    ),
    ("Newer", "Novější"),
    ("Older", "Starší"),
    (
        "Read the previous page within the same file snapshot.",
        "Načíst předchozí stránku stejného snímku souboru.",
    ),
    ("Refresh sources", "Obnovit zdroje"),
    (
        "Discover available current logs and retained archives.",
        "Vyhledat dostupné aktuální protokoly a uchované archivy.",
    ),
    ("Search", "Hledat"),
    ("Search this page…", "Hledat na této stránce…"),
    ("Clear", "Vymazat"),
    ("Wrap", "Zalamovat"),
    ("All", "Vše"),
    ("Warnings", "Varování"),
    ("Errors", "Chyby"),
    ("Unclassified", "Neroztříděné"),
    (
        "Filter recognized entries in this loaded page. Continuation lines stay with their entry.",
        "Filtrovat rozpoznané záznamy na načtené stránce. Pokračovací řádky zůstávají u svého záznamu.",
    ),
    (
        "Detailed telemetry is off",
        "Podrobná telemetrie je vypnutá",
    ),
    (
        "Enable Detailed telemetry to read these logs. It can retain request content.",
        "Pro čtení těchto protokolů zapněte podrobnou telemetrii. Může uchovávat obsah požadavků.",
    ),
    ("Open telemetry settings", "Otevřít nastavení telemetrie"),
    (
        "Log changed on disk · load Latest to continue",
        "Protokol se na disku změnil · pokračujte načtením nejnovějších záznamů",
    ),
    (
        "Log read failed · the last successful page is preserved",
        "Čtení protokolu selhalo · poslední úspěšná stránka zůstala zachována",
    ),
    ("Could not read the selected log", "Vybraný protokol se nepodařilo načíst"),
    ("Reading the selected log…", "Načítá se vybraný protokol…"),
    ("No log page loaded", "Není načtena žádná stránka protokolu"),
    (
        "Choose a source and select Latest. Use Older to browse retained entries.",
        "Vyberte zdroj a zvolte Nejnovější. Starší záznamy zobrazíte volbou Starší.",
    ),
    ("entries", "záznamů"),
    ("lines", "řádků"),
    ("of", "z"),
    (
        "Filters apply to this page. Follow refreshes a bounded snapshot every 5 seconds and can skip bursts between reads.",
        "Filtry platí pro tuto stránku. Sledování obnovuje omezený snímek každých 5 sekund; mezi načteními mohou některé události chybět.",
    ),
    ("Following · 5s", "Sleduje · 5 s"),
    ("Older snapshot", "Starší snímek"),
    ("Latest snapshot", "Nejnovější snímek"),
    ("Last successful snapshot", "Poslední úspěšný snímek"),
    ("Reading…", "Načítání…"),
    (
        "The previous successful page remains visible while reading.",
        "Předchozí úspěšná stránka zůstává během načítání viditelná.",
    ),
    ("Copy visible", "Kopírovat viditelné"),
    (
        "Copy complete original lines for every visible entry, including multiline continuations.",
        "Kopírovat celé původní řádky všech viditelných záznamů včetně víceřádkových pokračování.",
    ),
    ("Copy entry", "Kopírovat záznam"),
    ("Disk recording on", "Záznam na disk zapnut"),
    (
        "Retained events · disk recording off",
        "Uchované události · záznam na disk vypnut",
    ),
    ("Disk recording off", "Záznam na disk vypnut"),
    ("Recording mode: {mode}", "Režim záznamu: {mode}"),
    ("Recording mode", "Režim záznamu"),
    (
        "A line was clipped at the server byte limit. This page does not contain its complete text.",
        "Řádek byl zkrácen kvůli limitu bajtů serveru. Tato stránka neobsahuje celý text.",
    ),
    (
        "The server byte limit was reached before the selected line count. Use Older for earlier content.",
        "Bylo dosaženo limitu bajtů serveru před načtením zvoleného počtu řádků. Starší obsah načtete volbou Starší.",
    ),
    (
        "No agent event log is available",
        "Protokol událostí agenta není dostupný",
    ),
    (
        "The configured recorder has no readable event file. Its reported recording mode is shown above when available.",
        "Nastavený záznamník nemá čitelný soubor událostí. Pokud je režim záznamu znám, je uveden výše.",
    ),
    (
        "This source has not recorded a log yet",
        "Tento zdroj zatím nezaznamenal žádný protokol",
    ),
    (
        "The source is known to the Hub. Its file will appear when the related service produces output. Refresh Latest after that service runs.",
        "Hub tento zdroj zná. Soubor se zobrazí, až související služba vytvoří výstup. Po jejím spuštění obnovte nejnovější záznamy.",
    ),
    (
        "This log source is unavailable",
        "Tento zdroj protokolu není dostupný",
    ),
    (
        "The Hub did not return readable content for this source. Refresh sources to check its current availability.",
        "Hub pro tento zdroj nevrátil čitelný obsah. Dostupnost ověříte obnovením zdrojů.",
    ),
    ("The log is empty", "Protokol je prázdný"),
    (
        "The file is available but this snapshot contains no lines. Follow can check for new output every 5 seconds.",
        "Soubor je dostupný, ale tento snímek neobsahuje žádné řádky. Sledování může každých 5 sekund kontrolovat nový výstup.",
    ),
    (
        "No matching entries in this page",
        "Na této stránce nejsou odpovídající záznamy",
    ),
    (
        "Clear Search or choose All. Search and severity filters apply to the loaded page; use Older to inspect earlier content.",
        "Vymažte hledání nebo zvolte Vše. Hledání a filtry závažnosti platí pro načtenou stránku; starší obsah zobrazíte volbou Starší.",
    ),
    (
        "Select this entry for Copy entry. Numbers are local to this page.",
        "Vybrat tento záznam ke kopírování. Číslování platí pouze pro tuto stránku.",
    ),
    (
        "No recognized timestamp",
        "Časové razítko nebylo rozpoznáno",
    ),
    (
        "The log request could not be completed.",
        "Požadavek na načtení protokolu se nepodařilo dokončit.",
    ),
    (
        "The source list did not contain log sources.",
        "Seznam zdrojů neobsahoval žádné protokoly.",
    ),
    (
        "The source list reached its server limit. Some older archives are omitted.",
        "Seznam zdrojů dosáhl limitu serveru. Některé starší archivy nejsou zahrnuty.",
    ),
    (
        "The response did not identify its log source. Refresh to load matching data.",
        "Odpověď neurčila zdroj protokolu. Obnovením načtete odpovídající data.",
    ),
    (
        "The response did not match the selected source and page. Refresh to load matching data.",
        "Odpověď neodpovídala vybranému zdroji a stránce. Obnovením načtete odpovídající data.",
    ),
    (
        "The response did not contain a readable log page.",
        "Odpověď neobsahovala čitelnou stránku protokolu.",
    ),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
