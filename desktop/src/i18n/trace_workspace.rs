const CATALOG: &[(&str, &str)] = &[
    ("Overview", "Přehled"),
    ("Output", "Výstup"),
    ("Thinking", "Uvažování"),
    ("Tools", "Nástroje"),
    ("Input", "Vstup"),
    ("Events", "Události"),
    ("Raw", "Surová data"),
    ("Service logs", "Protokoly služby"),
    ("Filter the latest Hub log by this request ID", "Filtrovat nejnovější protokol Hubu podle ID tohoto požadavku"),
    ("Copy", "Kopírovat"),
    ("Copy event", "Kopírovat událost"),
    ("Copy this page", "Kopírovat tuto stránku"),
    ("Produced", "Vytvořeno"),
    ("Empty", "Prázdné"),
    ("Redacted", "Redigováno"),
    ("Not captured", "Nezachyceno"),
    ("first", "prvních"),
    ("latest", "nejnovějších"),
    ("retained payload", "uchovaný obsah"),
    ("Retained content", "Uchovaný obsah"),
    ("Retry", "Opakování"),
    ("No captured text", "Není zachycen žádný text"),
    ("Recorded error", "Zaznamenaná chyba"),
    ("No error was captured.", "Nebyla zachycena žádná chyba."),
    ("Copy {title}", "Kopírovat: {title}"),
    (
        "This is a captured preview. Open the retained content to read all available pages.",
        "Toto je náhled zachyceného obsahu. Otevřete uchovaný obsah a přečtěte všechny dostupné stránky.",
    ),
    (
        "Showing the {shown} {max} characters. Copy {title} includes all {bytes} loaded bytes.",
        "Zobrazuje se {shown} z {max} znaků. Kopie {title} zahrnuje všech {bytes} načtených bajtů.",
    ),
    (
        "Latest {shown} of {total} captured characters · {previous}",
        "Nejnovějších {shown} z {total} zachycených znaků · {previous}",
    ),
    ("Updated {seconds}s ago", "Aktualizováno před {seconds} s"),
    ("Updated {minutes}m ago", "Aktualizováno před {minutes} min"),
    (
        "earlier text is in the thinking events below",
        "starší text je níže v událostech uvažování",
    ),
    (
        "earlier output is available in the retained reader",
        "starší výstup je dostupný v uchovaném obsahu",
    ),
    ("Paused", "Pozastaveno"),
    ("Updating…", "Aktualizace…"),
    (
        "Waiting for current operation",
        "Čeká se na dokončení aktuální operace",
    ),
    ("Live · 1 s", "Živě · 1 s"),
    ("Updated just now", "Aktualizováno právě teď"),
    ("Updated {seconds}s ago", "Aktualizováno před {seconds} s"),
    ("Updated {}m ago", "Aktualizováno před {} min"),
    ("Model", "Model"),
    ("Not reported", "Neuvedeno"),
    ("Recorded duration", "Zaznamenaná doba"),
    ("Tokens", "Tokeny"),
    ("Retained events", "Uchované události"),
    (
        "No tool calls in the loaded events",
        "V načtených událostech nejsou žádná volání nástrojů",
    ),
    (
        "No events loaded yet",
        "Zatím nebyly načteny žádné události",
    ),
    (
        "Load another event page or follow this trace while it is running.",
        "Načtěte další stránku událostí nebo sledujte průběh stopy.",
    ),
    ("Event", "Událost"),
    ("Request received", "Požadavek přijat"),
    ("Request body captured", "Zachyceno tělo požadavku"),
    ("Model request", "Požadavek modelu"),
    ("Output update", "Aktualizace výstupu"),
    ("Tool call", "Volání nástroje"),
    ("Tool result", "Výsledek nástroje"),
    ("Scheduled", "Naplánováno"),
    ("Async job submitted", "Asynchronní úloha odeslána"),
    ("Handler started", "Obsluha spuštěna"),
    ("Prewarm attempt failed", "Předehřátí se nezdařilo"),
    ("Progress", "Průběh"),
    ("Queued", "Ve frontě"),
    ("Running", "Probíhá"),
    ("Recovered", "Obnoveno"),
    ("Done", "Hotovo"),
    ("Failed", "Selhalo"),
    ("Cancelled", "Zrušeno"),
    ("Expired", "Vypršelo"),
    ("Outcome unknown", "Výsledek neznámý"),
    ("State update", "Aktualizace stavu"),
    ("Event type: {}", "Typ události: {}"),
    ("Trace", "Stopa"),
    ("Retained trace", "Uchovaná stopa"),
    ("State unavailable", "Stav není dostupný"),
    (
        "{loaded} events loaded · {latest} on latest page · cursor {cursor}",
        "Načteno událostí: {loaded} · na nejnovější stránce: {latest} · kurzor {cursor}",
    ),
    ("Read full event", "Načíst celou událost"),
    (
        "Read this exact event's retained payload, including text beyond the preview",
        "Načíst uchovaný obsah této události včetně textu mimo náhled",
    ),
    (
        "Event preview shortened. Copy event contains the complete loaded payload.",
        "Náhled události je zkrácený. Kopie události obsahuje celý načtený obsah.",
    ),
    ("Retained output", "Uchovaný výstup"),
    ("Captured input", "Zachycený vstup"),
    ("Effective model input", "Vstup předaný modelu"),
    ("Captured response", "Zachycená odpověď"),
    ("Event {} · retained payload", "Událost {} · uchovaný obsah"),
    ("Earlier output", "Starší výstup"),
    ("Read output from beginning", "Načíst výstup od začátku"),
    ("Read captured response", "Načíst zachycenou odpověď"),
    (
        "No captured characters in this field.",
        "V tomto poli nejsou zachycené žádné znaky.",
    ),
    (
        "Characters {}–{} of {} at this read",
        "Znaky {}–{} z {} při tomto načtení",
    ),
    (
        "JSON is shown as recorded. A long value may continue on the next page.",
        "JSON se zobrazuje v zaznamenané podobě. Dlouhá hodnota může pokračovat na další stránce.",
    ),
    ("Reading retained content", "Načítá se uchovaný obsah"),
    (
        "The service reports incomplete stored content.",
        "Služba hlásí neúplný uložený obsah.",
    ),
    ("Earlier", "Starší"),
    ("Newer", "Novější"),
    ("Beginning", "Začátek"),
    ("Latest output", "Nejnovější výstup"),
    ("Back to trace", "Zpět na stopu"),
    ("Loading retained content…", "Načítá se uchovaný obsah…"),
    ("Content read failed", "Načtení obsahu selhalo"),
    ("Retry content read", "Zkusit obsah načíst znovu"),
    ("Content error", "Chyba obsahu"),
    ("Back to traces", "Zpět na stopy"),
    ("Refresh trace", "Obnovit stopu"),
    ("Trace tools", "Nástroje stopy"),
    (
        "Event cursors, stored content pages, metrics and redacted export",
        "Kurzor událostí, stránky uloženého obsahu, metriky a export s odstraněnými tajnými údaji",
    ),
    ("Pause live updates", "Pozastavit živé aktualizace"),
    ("Resume live updates", "Pokračovat v živých aktualizacích"),
    ("Jump to latest", "Přejít na nejnovější"),
    (
        "Return to the newest output and resume live updates",
        "Přejít na nejnovější výstup a obnovit živé aktualizace",
    ),
    ("Updates paused", "Aktualizace pozastaveny"),
    (
        "Retained content is still available.",
        "Uchovaný obsah je stále dostupný.",
    ),
    ("Refresh error", "Chyba aktualizace"),
    (
        "The last captured content is kept. Refresh the trace to try again.",
        "Poslední zachycený obsah zůstává zachován. Obnovte stopu a zkuste to znovu.",
    ),
    ("Loading trace", "Načítá se stopa"),
    (
        "Recorded input, output and events will appear here.",
        "Zde se zobrazí zaznamenaný vstup, výstup a události.",
    ),
    ("Trace details", "Podrobnosti stopy"),
    ("First event page", "První stránka událostí"),
    ("Older event page", "Starší stránka událostí"),
    ("Next event page", "Další stránka událostí"),
    ("Follow output", "Sledovat výstup"),
    (
        "Keep output and thinking at their newest text. Scrolling up holds your reading position; Jump to latest resumes updates.",
        "Udržovat výstup a uvažování na nejnovějším textu. Posunutím nahoru pozastavíte sledování; volba Přejít na nejnovější obnoví aktualizace.",
    ),
    (
        "Reading position held · Jump to latest resumes updates",
        "Pozice čtení zachována · Přejít na nejnovější obnoví aktualizace",
    ),
    (
        "{dropped} loaded events are outside the desktop buffer. Use First event page to read them again.",
        "{dropped} načtených událostí je mimo vyrovnávací paměť aplikace. Znovu je načtěte přes První stránka událostí.",
    ),
    (
        "Retention gap · events {from}–{to} are unavailable.",
        "Mezera v uchování · události {from}–{to} nejsou dostupné.",
    ),
    (
        "This event page reached its response limit. Load the next event page to continue.",
        "Tato stránka událostí dosáhla limitu odpovědi. Pokračujte načtením další stránky.",
    ),
    (
        "Some captured fields are previews or incomplete. Open their retained content below to read available pages.",
        "Některá zachycená pole jsou pouze náhledy nebo nejsou úplná. Dostupné stránky otevřete níže v uchovaném obsahu.",
    ),
    (
        "The server reset the event cursor to retained history.",
        "Server nastavil kurzor událostí zpět na uchovanou historii.",
    ),
    (
        "No output has been captured yet. It will appear as the model produces it when detailed telemetry is enabled.",
        "Zatím nebyl zachycen žádný výstup. Při zapnuté podrobné telemetrii se bude zobrazovat během generování modelem.",
    ),
    (
        "No thinking content was captured. This model or request may not provide a separate thinking stream.",
        "Nebylo zachyceno žádné uvažování. Tento model nebo požadavek nemusí poskytovat samostatný proud uvažování.",
    ),
    (
        "Input was not captured for this request.",
        "Vstup tohoto požadavku nebyl zachycen.",
    ),
    ("Original request", "Původní požadavek"),
    ("The original request was not captured.", "Původní požadavek nebyl zachycen."),
    ("Recorded input preview", "Náhled zaznamenaného vstupu"),
    ("Read full input", "Načíst celý vstup"),
    ("Read full", "Načíst celé"),
    ("Read thinking events", "Načíst události uvažování"),
    ("Recorded error", "Zaznamenaná chyba"),
    ("No error was captured.", "Nebyla zachycena žádná chyba."),
    ("Recent tools", "Nedávné nástroje"),
    (
        "Recorded calls and results from the loaded event pages.",
        "Zaznamenaná volání a výsledky z načtených stránek událostí.",
    ),
    ("Recorded thinking events", "Zaznamenané události uvažování"),
    (
        "Open an event to read its full retained payload. Use the event page controls above for earlier history.",
        "Otevřete událost a načtěte celý její uchovaný obsah. Starší historii zobrazíte ovládáním stránek událostí výše.",
    ),
    (
        "The effective input preview matches the original request preview.",
        "Náhled vstupu modelu odpovídá náhledu původního požadavku.",
    ),
    (
        "The effective model payload was not captured.",
        "Efektivní obsah předaný modelu nebyl zachycen.",
    ),
    ("Read full effective input", "Načíst celý efektivní vstup"),
    ("Recorded response", "Zaznamenaná odpověď"),
    (
        "No response was recorded.",
        "Nebyla zaznamenána žádná odpověď.",
    ),
    (
        "This is the latest recorded response page. The Events tab also contains earlier pages retained in this window.",
        "Toto je nejnovější stránka zaznamenané odpovědi. Karta Události obsahuje i starší stránky uchované v tomto okně.",
    ),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::text;
    use crate::settings::Locale;

    #[test]
    fn trace_workspace_catalog_translates_retained_content() {
        assert_eq!(text(Locale::Czech, "Retained content"), "Uchovaný obsah");
    }
}
