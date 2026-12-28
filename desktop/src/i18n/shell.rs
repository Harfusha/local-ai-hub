const CATALOG: &[(&str, &str)] = &[
    ("Data", "Data"),
    ("Details", "Podrobnosti"),
    ("Close technical data", "Zavřít technická data"),
    ("All projects", "Všechny projekty"),
    ("Select project…", "Vybrat projekt…"),
    ("Select registered project · Ctrl/Cmd+L", "Vybrat registrovaný projekt · Ctrl/Cmd+L"),
    ("Back", "Zpět"),
    ("Forward", "Vpřed"),
    ("No back history in this project", "V tomto projektu není předchozí stránka"),
    ("No forward history in this project", "V tomto projektu není následující stránka"),
    ("Hub online", "Hub je online"),
    ("Hub offline", "Hub je offline"),
    ("Hub not checked", "Stav Hubu není ověřen"),
    ("Hub: unknown", "Hub neověřen"),
    ("Navigation history", "Historie zobrazení"),
    ("Hub service", "Služba Hubu"),
    ("Hub connection checked.", "Připojení k Hubu ověřeno."),
    ("response received", "odpověď přijata"),
    ("operation failed — inspect details", "operace selhala — prohlédněte si podrobnosti"),
    ("degraded Hub state received — review the reported dependencies", "přijat zhoršený stav Hubu — zkontrolujte uvedené závislosti"),
    (" (display capped)", " (zobrazení je omezené)"),
    ("Exit desktop", "Ukončit desktop"),
    ("Activity mode", "Režim aktivity"),
    ("Start Hub", "Spustit Hub"),
    ("Stop Hub", "Zastavit Hub"),
    ("Restart Hub", "Restartovat Hub"),
    ("Check connection", "Zkontrolovat připojení"),
    ("Activity mode…", "Režim aktivity…"),
    ("Hub installation…", "Instalace Hubu…"),
    ("Check service", "Zkontrolovat službu"),
    ("Check health while focused", "Kontrolovat stav při aktivním okně"),
    ("Find a view  Cmd+K", "Najít zobrazení  Cmd+K"),
    ("Find a view  Ctrl+K", "Najít zobrazení  Ctrl+K"),
    ("Find a view", "Najít zobrazení"),
    ("Find", "Najít"),
    ("Views", "Pohledy"),
    ("Requests", "Požadavky"),
    ("Endpoints", "Endpointy"),
    ("Section views", "Pohledy sekce"),
    ("Quick access", "Rychlý přístup"),
    ("Related view", "Související"),
    ("Models", "Modely"),
    ("Hardware", "Hardware"),
    ("Laya / search", "Laya / hledání"),
    ("Telemetry", "Telemetrie"),
    ("Expand or collapse navigation", "Rozbalit nebo sbalit navigaci"),
    ("views", "zobrazení"),
    ("Find in this section", "Hledat v této sekci"),
    ("Name or purpose…", "Název nebo účel…"),
    ("Clear section filter", "Vymazat filtr sekce"),
    ("No matching views. Try another word or use Find a view to search all sections.", "V této sekci nic neodpovídá. Zkuste kratší výraz nebo použijte Najít zobrazení."),
    ("Find a view in {}", "Najít obrazovku: {}"),
    ("Refresh", "Obnovit"),
    ("Reload data for this view · F5", "Načíst data tohoto zobrazení znovu · F5"),
    ("Technical data", "Technická data"),
    ("Inspect the bounded response fields", "Prohlédnout omezená pole odpovědi"),
    ("Refresh this view · F5", "Obnovit toto zobrazení · F5"),
    ("Workspace", "Pracovní prostor"),
    ("View result", "Zobrazit výsledek"),
    ("Results", "Výsledky"),
    ("View error", "Zobrazit chybu"),
    ("A new operation result is ready. Open its recorded response.", "Výsledek nové operace je připraven. Otevřete zaznamenanou odpověď."),
    ("Inspect the latest response. Your workspace and edits are kept.", "Prohlédněte si poslední odpověď. Pracovní prostor i úpravy zůstanou zachovány."),
    ("Return to the workspace and your preserved edits.", "Vraťte se do pracovního prostoru k zachovaným úpravám."),
    ("Expand workspace", "Rozbalit pracovní prostor"),
    ("Open all task controls. Your result and edits are kept.", "Otevřít všechny ovládací prvky úkolu. Výsledek i úpravy zůstanou zachovány."),
    ("Go to a view", "Přejít na zobrazení"),
    ("Where do you want to go?", "Kam chcete přejít?"),
    ("View, action or symptom, e.g. slow responses", "Pohled, akce nebo problém, třeba pomalé odpovědi"),
    ("Arrow Up/Down: select · Enter: open · Esc: close", "Šipky nahoru/dolů: vybrat · Enter: otevřít · Esc: zavřít"),
    ("No matching views. Try a shorter search.", "Žádná zobrazení neodpovídají. Zkuste kratší hledání."),
    ("Open a local folder", "Otevřít místní složku"),
    ("Select a project", "Vybrat projekt"),
    ("Select a registered project", "Vybrat registrovaný projekt"),
    ("Open or select a project", "Otevřít nebo vybrat projekt"),
    ("Registered project", "Registrovaný projekt"),
    ("Filter registered projects", "Filtrovat registrované projekty"),
    ("Project name or path…", "Název projektu nebo cesta…"),
    ("No registered projects match the filter.", "Filtru neodpovídá žádný registrovaný projekt."),
    ("Select a registered project…", "Vyberte registrovaný projekt…"),
    ("Loading registered projects…", "Načítají se registrované projekty…"),
    ("Registered project list is unavailable.", "Seznam registrovaných projektů není dostupný."),
    ("Connect to the Hub to load registered projects.", "Připojte se k Hubu a načtěte registrované projekty."),
    ("Showing the last loaded project list. Refresh Projects for current data.", "Zobrazuje se poslední načtený seznam. Aktuální údaje načtete obnovením stránky Projekty."),
    ("No registered projects are available in this view.", "V tomto zobrazení nejsou dostupné žádné registrované projekty."),
    ("Choose a folder", "Vybrat složku"),
    ("Open a local folder or select from recent projects. Registered projects are listed in Projects.", "Otevřete místní složku nebo vyberte nedávný projekt. Registrované projekty jsou na stránce Projekty."),
    ("Folder path", "Cesta ke složce"),
    ("Open folder", "Otevřít složku"),
    ("Paste a folder path", "Vložte cestu ke složce"),
    ("Browse…", "Procházet…"),
    ("Select repository", "Vybrat repozitář"),
    ("Open project", "Otevřít projekt"),
    ("Browse registered projects", "Procházet registrované projekty"),
    ("RECENT PROJECTS", "NEDÁVNÉ PROJEKTY"),
    ("Current", "Aktuální"),
    ("Open", "Otevřít"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::text;
    use crate::settings::Locale;

    #[test]
    fn project_discovery_copy_names_connection_and_refresh_actions() {
        assert_eq!(
            text(
                Locale::Czech,
                "Connect to the Hub to load registered projects."
            ),
            "Připojte se k Hubu a načtěte registrované projekty."
        );
        assert_eq!(
            text(Locale::Czech, "Showing the last loaded project list. Refresh Projects for current data."),
            "Zobrazuje se poslední načtený seznam. Aktuální údaje načtete obnovením stránky Projekty."
        );
    }

    #[test]
    fn section_views_navigation_label_is_available_in_both_locales() {
        assert_eq!(text(Locale::English, "Section views"), "Section views");
        assert_eq!(text(Locale::Czech, "Section views"), "Pohledy sekce");
    }
}
