const CATALOG: &[(&str, &str)] = &[
    ("Use a title of 1–160 characters.", "Zadejte název o délce 1–160 znaků."),
    ("Use a statement of 1–2,000 characters.", "Zadejte tvrzení o délce 1–2 000 znaků."),
    ("Choose the declaration's evidence layer.", "Vyberte důkazní vrstvu deklarace."),
    ("Declarations with source assertions or verification targets must retain the intended layer.", "Deklarace s tvrzeními o zdrojích nebo cíli ověření musí zachovat vrstvu zamýšleného chování."),
    ("This record exceeds the knowledge record size limit.", "Tento záznam překračuje limit velikosti záznamu znalostní báze."),
    ("Resolve the reviewed save before switching declarations. The exact draft and recovery input are still here.", "Před přepnutím deklarace vyřešte zkontrolované uložení. Přesný koncept i vstup pro obnovu zůstávají zachovány."),
    ("Wait for the current preview before switching declarations.", "Před přepnutím deklarace počkejte na dokončení aktuálního náhledu."),
    ("The requested declaration changed or is no longer in this catalog. Your current edits are still here; choose the declaration again.", "Požadovaná deklarace se změnila nebo už v katalogu není. Vaše úpravy zůstaly zachovány; vyberte deklaraci znovu."),
    ("Choose Keep editing or Discard and continue before reviewing another change.", "Před kontrolou další změny zvolte Pokračovat v úpravách nebo Zahodit a pokračovat."),
    ("Resolve the reviewed save before starting a new preview.", "Před vytvořením nového náhledu vyřešte zkontrolované uložení."),
    ("Choose a record or create a declaration first.", "Nejprve vyberte záznam nebo vytvořte deklaraci."),
    ("The knowledge catalog is unavailable. Initialize knowledge under Advanced operations if this is a new repository.", "Katalog znalostní báze není dostupný. Pokud jde o nový repozitář, inicializujte znalostní bázi v části Pokročilé operace."),
    ("The refreshed catalog confirms the exact reviewed record is present.", "Obnovený katalog potvrzuje přítomnost přesně zkontrolovaného záznamu."),
    ("The preview did not match this draft and revision. Refresh the catalog and review again.", "Náhled neodpovídá tomuto konceptu a revizi. Obnovte katalog a proveďte kontrolu znovu."),
    ("Record saved. Refresh the catalog before editing its next revision.", "Záznam byl uložen. Před úpravou další revize obnovte katalog."),
    ("The save was not confirmed. Keep this reviewed draft and recover the same operation before starting another edit.", "Uložení nebylo potvrzeno. Ponechte si tento zkontrolovaný koncept a obnovte stejnou operaci, než začnete další úpravu."),
    ("Save outcome is unknown. The exact reviewed input is retained for recovery; do not start a different save.", "Výsledek uložení není známý. Přesný zkontrolovaný vstup zůstává uchován pro obnovu; nespouštějte jiné uložení."),
    ("Requirement", "Požadavek"),
    ("Process", "Proces"),
    ("Entity", "Entita"),
    ("Feature", "Funkce"),
    ("Business rule", "Obchodní pravidlo"),
    ("Observation", "Pozorování"),
    ("Integration", "Integrace"),
    ("Glossary term", "Pojem slovníku"),
    ("Runbook", "Provozní příručka"),
    ("New declaration", "Nová deklarace"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
