const CATALOG: &[(&str, &str)] = &[
    (
        "Start Local AI Hub at login",
        "Spouštět Local AI Hub při přihlášení",
    ),
    (
        "Register or remove this desktop app from the current user's startup items.",
        "Přidá nebo odebere desktopovou aplikaci ze spouštění při přihlášení aktuálního uživatele.",
    ),
    (
        "Generate current agent integration files. Deployment is an explicit, confirmed choice.",
        "Vygeneruje aktuální soubory integrace agentů. Nasazení vyžaduje výslovné potvrzení.",
    ),
    ("Load agent setup actions", "Načíst akce nastavení agentů"),
    (
        "Deploy generated files to configured agents",
        "Nasadit vygenerované soubory nakonfigurovaným agentům",
    ),
    ("Generate agent files", "Vygenerovat soubory agentů"),
    (
        "Inspect and manage agent-client integration through named, scoped workflows.",
        "Prohlížejte a spravujte integraci klientů agentů pomocí pojmenovaných, vymezených postupů.",
    ),
    (
        "Load client integration actions",
        "Načíst akce integrace klientů",
    ),
    ("Client status", "Stav klienta"),
    (
        "This action is not available in the loaded operator catalog.",
        "Tato akce není dostupná v načteném katalogu operací.",
    ),
    ("Not in the loaded Hub catalog", "Není v načteném katalogu Hubu"),
    ("Detect clients", "Vyhledat klienty"),
    ("Preview instruction install", "Náhled instalace pokynů"),
    ("Install client instructions", "Nainstalovat pokyny klienta"),
    ("Preview instruction removal", "Náhled odebrání pokynů"),
    ("Remove client instructions", "Odebrat pokyny klienta"),
    ("Preview client configuration", "Náhled konfigurace klienta"),
    (
        "Apply VS Code configuration",
        "Použít konfiguraci VS Code",
    ),
    (
        "Client integration choices are unavailable. Reload the catalog.",
        "Možnosti integrace klienta nejsou dostupné. Znovu načtěte jejich seznam.",
    ),
    (
        "Reload client integration actions",
        "Znovu načíst akce integrace klientů",
    ),
    ("Agent client", "Klient agenta"),
    ("Auto-detect", "Rozpoznat automaticky"),
    (
        "Select a repository root in the toolbar first.",
        "Nejprve vyberte kořen repozitáře na panelu nástrojů.",
    ),
    ("Status and discovery", "Stav a vyhledání"),
    (
        "Detect clients and review their reported capabilities.",
        "Vyhledejte klienty a prohlédněte jejich hlášené schopnosti.",
    ),
    ("Instructions", "Pokyny"),
    (
        "Generate and manage the instructions used by your agents.",
        "Vytvářejte a spravujte pokyny používané agenty.",
    ),
    ("Configuration", "Konfigurace"),
    (
        "Apply the integration settings for the selected client.",
        "Použijte nastavení integrace pro vybraného klienta.",
    ),
    ("Activity mode", "Režim aktivity"),
    (
        "Choose how the Hub uses this machine. The change applies to the whole Hub.",
        "Zvolte, jak má Hub využívat tento počítač. Změna se projeví v celém Hubu.",
    ),
    ("Current observed mode", "Aktuálně zjištěný režim"),
    ("Not reported", "Nenahlášeno"),
    (
        "Refresh to read the current mode. Choosing a mode below does not change the Hub until you confirm.",
        "Obnovte údaje a zjistěte aktuální režim. Výběr níže nezmění Hub, dokud jej nepotvrdíte.",
    ),
    (
        "The Hub reports invalid mode state. Review the result before choosing a recovery mode.",
        "Hub hlásí neplatný stav režimu. Než zvolíte režim obnovení, zkontrolujte výsledek.",
    ),
    ("Preprocessing is ready.", "Předzpracování je připraveno."),
    (
        "Preprocessing is not ready yet.",
        "Předzpracování zatím není připraveno.",
    ),
    (
        "Preprocessing readiness has not been reported.",
        "Připravenost předzpracování nebyla nahlášena.",
    ),
    ("Active", "Aktivní"),
    (
        "Use the Hub for regular agent work and model requests.",
        "Používejte Hub pro běžnou práci agentů a požadavky na modely.",
    ),
    ("Gaming", "Hraní"),
    (
        "Pause background work and request model unloading to free resources.",
        "Pozastavte úlohy na pozadí a požádejte o uvolnění modelů pro zpřístupnění prostředků.",
    ),
    ("Maintenance", "Údržba"),
    (
        "Perform maintenance while normal agent execution is paused.",
        "Provádějte údržbu, zatímco je běžné spouštění agentů pozastaveno.",
    ),
    ("Preprocessing", "Předzpracování"),
    (
        "Prepare repository indexes before returning to regular work.",
        "Připravte indexy repozitáře před návratem k běžné práci.",
    ),
    ("Apply activity mode", "Použít režim aktivity"),
    (
        "Set Hub activity mode to",
        "Nastavit režim aktivity Hubu na",
    ),
    ("Refresh current mode", "Obnovit aktuální režim"),
    ("1. Prepare instructions", "1. Příprava pokynů"),
    (
        "Create a candidate before applying any changes.",
        "Před použitím změn nejprve vytvořte návrh.",
    ),
    (
        "Stage generates a local candidate and semantic review without replacing source files. Inspect the exact manifest before apply or restore; the reviewed digest must match.",
        "Příprava vytvoří místní návrh a sémantickou kontrolu, aniž by nahradila zdrojové soubory. Před použitím nebo obnovením zkontrolujte přesný manifest; kontrolovaný otisk se musí shodovat.",
    ),
    ("Model override (optional)", "Přepsání modelu (volitelné)"),
    (
        "Staging directory override (optional)",
        "Přepsání přípravného adresáře (volitelné)",
    ),
    ("Choose folder…", "Vybrat složku…"),
    (
        "Scan configured agent directories across detected user homes",
        "Prohledat nakonfigurované adresáře agentů v nalezených domovských složkách uživatelů",
    ),
    (
        "Uses .gemini, .codex, .claude, .agents, .cursor and .copilot directories; repository selection is not used.",
        "Používají se adresáře .gemini, .codex, .claude, .agents, .cursor a .copilot; výběr repozitáře se nepoužije.",
    ),
    (
        "Stage compressed instructions across detected user homes",
        "Připravit komprimované pokyny v nalezených domovských složkách uživatelů",
    ),
    (
        "Stage compressed instructions",
        "Připravit komprimované pokyny",
    ),
    ("2. Review the candidate", "2. Kontrola návrhu"),
    (
        "Select the generated manifest and inspect its exact contents.",
        "Vyberte vygenerovaný manifest a zkontrolujte jeho přesný obsah.",
    ),
    ("Choose staged manifest…", "Vybrat připravený manifest…"),
    ("Instruction manifest", "Manifest pokynů"),
    (
        "Select manifest.json from an instruction staging folder.",
        "Vyberte manifest.json z přípravné složky pokynů.",
    ),
    (
        "No staged manifest selected.",
        "Není vybrán žádný připravený manifest.",
    ),
    ("Review staged bytes", "Zkontrolovat připravený obsah"),
    ("3. Apply or restore", "3. Použití nebo obnovení"),
    (
        "Use the reviewed candidate, or restore its original files.",
        "Použijte zkontrolovaný návrh nebo obnovte původní soubory.",
    ),
    ("Apply reviewed instructions", "Použít zkontrolované pokyny"),
    ("Restore original instructions", "Obnovit původní pokyny"),
    ("This device", "Toto zařízení"),
    (
        "Set the theme, language and startup for this device.",
        "Nastavte vzhled, jazyk a spouštění na tomto zařízení.",
    ),
    ("Theme", "Motiv"),
    ("System", "Systém"),
    ("Light", "Světlý"),
    ("Dark", "Tmavý"),
    ("Language", "Jazyk"),
    (
        "Choose the language used by the desktop interface.",
        "Zvolte jazyk rozhraní desktopové aplikace.",
    ),
    ("Hub settings", "Nastavení Hubu"),
    (
        "Review changes before saving.",
        "Před uložením zkontrolujte změny.",
    ),
    ("Save settings", "Uložit nastavení"),
    ("Telemetry", "Telemetrie"),
    (
        "Choose how much detail is recorded for requests and runtime activity.",
        "Zvolte, kolik podrobností se bude zaznamenávat o požadavcích a běhu aplikace.",
    ),
    (
        "Detailed telemetry may retain sensitive request content.",
        "Podrobná telemetrie může uchovávat citlivý obsah požadavků.",
    ),
    (
        "Refresh settings to load a current revision before changing telemetry.",
        "Před změnou telemetrie obnovte nastavení a načtěte jeho aktuální revizi.",
    ),
    ("Telemetry off", "Telemetrie vypnutá"),
    ("Minimal telemetry", "Minimální telemetrie"),
    ("Detailed telemetry", "Podrobná telemetrie"),
    (
        "may retain sensitive request content",
        "může uchovávat citlivý obsah požadavků",
    ),
    ("Restore defaults", "Obnovit výchozí nastavení"),
    (
        "Remove configuration overrides and return to the Hub's default settings.",
        "Odebere přepsaná nastavení a obnoví výchozí nastavení Hubu.",
    ),
    ("Reset configuration overrides", "Zrušit přepsaná nastavení"),
    (
        "Change activity mode from the top toolbar.",
        "Režim aktivity změňte na horním panelu nástrojů.",
    ),
    ("Update in progress", "Probíhá aktualizace"),
    ("Loading update status…", "Načítá se stav aktualizací…"),
    ("Last installation completed", "Poslední instalace byla dokončena"),
    ("Last installation could not be verified", "Poslední instalaci se nepodařilo ověřit"),
    ("Last installation failed", "Poslední instalace selhala"),
    ("Update details", "Podrobnosti aktualizace"),
    ("Update attempt directory", "Složka pokusu o aktualizaci"),
    ("Recovery directory", "Složka pro obnovení"),
    (
        "Use Refresh to check the latest progress.",
        "Kliknutím na Obnovit zjistíte aktuální průběh.",
    ),
    ("Version", "Verze"),
    ("is available", "je k dispozici"),
    (
        "Installing this release restarts the Hub.",
        "Instalací této verze se Hub restartuje.",
    ),
    ("Review installation", "Zkontrolovat instalaci"),
    ("Install", "Nainstalovat"),
    ("and restart the Hub", "a restartovat Hub"),
    ("Git checkout", "Git checkout"),
    (
        "Compares this checkout with its last fetched upstream. Use Git to apply repository updates.",
        "Porovná toto pracovní umístění s naposledy načteným vzdáleným repozitářem. Aktualizace repozitáře použijte pomocí Gitu.",
    ),
    ("Checking Git status…", "Kontroluje se stav Gitu…"),
    (
        "Git status could not be read.",
        "Stav Gitu se nepodařilo načíst.",
    ),
    ("ahead", "napřed"),
    ("behind", "pozadu"),
    (
        "This checkout has no tracked upstream.",
        "Toto pracovní umístění nemá sledovaný vzdálený repozitář.",
    ),
    (
        "Git has no comparison for this checkout.",
        "Pro toto pracovní umístění není k dispozici porovnání Gitu.",
    ),
    (
        "Check the current Git status.",
        "Zkontrolujte aktuální stav Gitu.",
    ),
    ("Checking for updates", "Kontrolují se aktualizace"),
    (
        "Use Refresh to see the result.",
        "Výsledek zobrazíte kliknutím na Obnovit.",
    ),
    ("Updates unavailable", "Aktualizace nejsou dostupné"),
    (
        "This installation is managed outside the Hub.",
        "Tato instalace se spravuje mimo Hub.",
    ),
    ("Update check failed", "Kontrola aktualizací selhala"),
    (
        "Check the connection and try again.",
        "Zkontrolujte připojení a zkuste to znovu.",
    ),
    ("You are up to date", "Používáte aktuální verzi"),
    (
        "The update check found no newer release.",
        "Kontrola aktualizací nenašla novější verzi.",
    ),
    ("Hub updates", "Aktualizace Hubu"),
    (
        "Check for a newer release for this installation.",
        "Zkontrolujte, zda je pro tuto instalaci dostupná novější verze.",
    ),
    ("Check Git status", "Zkontrolovat stav Gitu"),
    ("Check for updates", "Zkontrolovat aktualizace"),
    ("Updates", "Aktualizace"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::text;
    use crate::settings::Locale;

    #[test]
    fn settings_recovery_copy_avoids_internal_catalog_jargon() {
        assert_eq!(
            text(
                Locale::Czech,
                "Client integration choices are unavailable. Reload the catalog."
            ),
            "Možnosti integrace klienta nejsou dostupné. Znovu načtěte jejich seznam."
        );
        assert_eq!(
            text(Locale::Czech, "Check the connection and try again."),
            "Zkontrolujte připojení a zkuste to znovu."
        );
    }
}
