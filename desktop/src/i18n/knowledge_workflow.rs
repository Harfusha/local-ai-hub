const CATALOG: &[(&str, &str)] = &[
    ("Handoffs could not be loaded. Refresh to try again.", "Předání se nepodařilo načíst. Zkuste obnovit seznam."),
    ("Handoff published. Refresh shared handoffs to see it in this checkout.", "Předání bylo zveřejněno. Obnovte sdílená předání a zobrazte je v tomto checkoutu."),
    ("Publication was not confirmed. Refresh the inventory and preview the current task before retrying.", "Zveřejnění nebylo potvrzeno. Před opakováním obnovte seznam a zobrazte náhled aktuální úlohy."),
    ("Created task checked in this repository.", "Vytvořená úloha byla v tomto repozitáři zkontrolována."),
    ("New task is ready. Its acceptance criteria must be verified in this checkout.", "Nová úloha je připravena. Její kritéria přijetí je nutné ověřit v tomto checkoutu."),
    ("The created task could not be confirmed. Its identity is retained; check again before retrying creation.", "Vytvořenou úlohu se nepodařilo potvrdit. Její identita zůstává zachována; před opakováním vytvoření ji znovu zkontrolujte."),
    ("Task creation was not confirmed. Check the created task before retrying; its identity is retained.", "Vytvoření úlohy nebylo potvrzeno. Před opakováním zkontrolujte vytvořenou úlohu; její identita zůstává zachována."),
    ("Publication outcome is unknown. Refresh shared handoffs before reviewing another attempt.", "Výsledek zveřejnění není známý. Před kontrolou dalšího pokusu obnovte sdílená předání."),
    ("The created task could not be checked. Its identity is retained; try the check again.", "Vytvořenou úlohu se nepodařilo zkontrolovat. Její identita zůstává zachována; zkuste kontrolu znovu."),
    ("Task creation outcome is unknown. Check the created task; a retry keeps the same task identity.", "Výsledek vytvoření úlohy není známý. Zkontrolujte vytvořenou úlohu; opakování zachová její identitu."),
    ("Tasks could not be loaded. Refresh to try again.", "Úlohy se nepodařilo načíst. Zkuste obnovit seznam."),
    ("Export preview is unavailable or does not match the selected task. Preview again.", "Náhled předání není dostupný nebo neodpovídá vybrané úloze. Zobrazte náhled znovu."),
    ("Resume preview is unavailable or does not match the selected handoff. Refresh and preview again.", "Náhled obnovení není dostupný nebo neodpovídá vybranému předání. Obnovte seznam a zobrazte náhled znovu."),
    ("Goal", "Cíl"),
    ("Current state", "Aktuální stav"),
    ("Not reported", "Nebylo nahlášeno"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
