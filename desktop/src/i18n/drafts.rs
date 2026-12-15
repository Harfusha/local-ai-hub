use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    ("Keep your unsaved work?", "Zachovat neuloženou práci?"),
    ("Opening {} will discard these drafts.", "Otevřením {} se tyto koncepty zahodí."),
    ("Changing the Hub installation will discard these drafts.", "Změnou instalace Hubu se tyto koncepty zahodí."),
    ("These changes have not been saved. Closing this window will discard them.", "Tyto změny nejsou uložené. Zavřením okna se zahodí."),
    ("Discard and switch", "Zahodit a přepnout"),
    ("Discard and change", "Zahodit a změnit"),
    ("Discard and close", "Zahodit a zavřít"),
    ("You can return to each editor to review and save. Nothing is saved automatically.", "Ke každému editoru se můžete vrátit, změny zkontrolovat a uložit. Nic se neukládá automaticky."),
    ("Keep working", "Pokračovat v práci"),
    ("Review drafts", "Zkontrolovat koncepty"),
    ("Unsaved work", "Neuložená práce"),
    ("Drafts are kept in this window until you save them.", "Koncepty zůstanou v tomto okně, dokud je neuložíte."),
    ("You're up to date. No unsaved changes in this project.", "Vše je aktuální. V tomto projektu nejsou žádné neuložené změny."),
    ("Resume editing", "Pokračovat v úpravách"),
    ("Save or discard your task draft before choosing another task.", "Před výběrem jiné úlohy koncept uložte nebo zahoďte."),
    ("Plan details", "Podrobnosti plánu"),
    ("Task in ", "Úloha v plánu: "),
    ("Hub settings", "Nastavení Hubu"),
    ("Changed configuration overrides", "Změněná přepsání konfigurace"),
    ("Task contract", "Smlouva úlohy"),
    ("Project settings", "Nastavení projektu"),
    ("Repository configuration", "Konfigurace repozitáře"),
    ("Save outcome needs review", "Výsledek uložení je třeba zkontrolovat"),
    ("Knowledge record changes", "Změny záznamu znalostí"),
    ("Memory record", "Záznam paměti"),
    ("Memory record changes", "Změny záznamu paměti"),
    ("New plan", "Nový plán"),
    ("Untitled plan item", "Nepojmenovaná položka plánu"),
    ("New task", "Nová úloha"),
    ("Knowledge record", "Záznam znalostí"),
    ("New task in a plan", "Nová úloha v plánu"),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
