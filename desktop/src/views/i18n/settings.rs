const CATALOG: &[(&str, &str)] = &[
    ("Overrides saved. Restart the Hub to load them. Agent instruction refresh incomplete; review agent setup.", "Přepisy uloženy. Pro načtení restartujte Hub. Aktualizace pokynů agentů není úplná, zkontrolujte nastavení agentů."),
    ("Settings applied live. Agent instruction refresh incomplete; review agent setup.", "Nastavení použito za běhu. Aktualizace pokynů agentů není úplná, zkontrolujte nastavení agentů."),
    ("Settings saved. Reload configuration to check application status. Agent instruction refresh incomplete; review agent setup.", "Nastavení uloženo. Načtěte konfiguraci a ověřte stav použití. Aktualizace pokynů agentů není úplná, zkontrolujte nastavení agentů."),
    (
        "Start Local AI Hub at login",
        "Spouštět Local AI Hub při přihlášení",
    ),
    (
        "Register or remove this desktop app from the current user's startup items.",
        "Přidá nebo odebere desktopovou aplikaci ze spouštění při přihlášení aktuálního uživatele.",
    ),
    (
        "Could not locate desktop executable",
        "Nelze najít spustitelný soubor desktopové aplikace",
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
        "Load client integration actions",
        "Načíst akce integrace klientů",
    ),
    ("Client status", "Stav klienta"),
    ("Client status check is running.", "Kontrola klienta právě probíhá."),
    ("Client status check completed.", "Kontrola klienta byla dokončena."),
    ("Client status check failed.", "Kontrola klienta selhala."),
    ("Client status outcome needs checking.", "Výsledek kontroly klienta je třeba ověřit."),
    ("Repository Hub instructions found.", "Pokyny Hubu v repozitáři nalezeny."),
    ("Repository Hub instructions not found.", "Pokyny Hubu v repozitáři nenalezeny."),
    ("Host session unverified.", "Relace klienta není ověřena."),
    (
        "Hub returned no concise client status fields.",
        "Hub nevrátil stručné údaje o stavu klienta.",
    ),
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
        "Preview configuration for the selected client.",
        "Zobrazte náhled konfigurace vybraného klienta.",
    ),
    (
        "To apply VS Code configuration, select VS Code above.",
        "Konfiguraci VS Code použijete výběrem VS Code výše.",
    ),
    ("Activity mode", "Režim aktivity"),
    ("Applies to the whole Hub.", "Platí pro celý Hub."),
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
        "Keeps background work and model requests available for regular agent work.",
        "Aktivní režim ponechává úlohy na pozadí a požadavky na modely dostupné pro běžnou práci agentů.",
    ),
    ("Gaming", "Hraní"),
    (
        "Pauses background work and requests model unloading to free resources.",
        "Pozastaví práci na pozadí a požádá o uvolnění modelů.",
    ),
    ("Maintenance", "Údržba"),
    (
        "Allows maintenance while normal agent execution is paused.",
        "Režim Údržba umožní servisní práce při pozastaveném běžném spouštění agentů.",
    ),
    ("Preprocessing", "Předzpracování"),
    (
        "Prepares repository indexes before returning to regular work.",
        "Režim Předzpracování připravuje indexy repozitářů před návratem k běžné práci.",
    ),
    ("Proposed change", "Navrhovaná změna"),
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
    ("Advanced options", "Pokročilé volby"),
    ("Model override (optional)", "Přepsání modelu (volitelné)"),
    (
        "Staging directory override (optional)",
        "Přepsání přípravného adresáře (volitelné)",
    ),
    ("Choose folder…", "Vybrat složku…"),
    (
        "Scan configured agent directories across detected user homes",
        "Prohledat nastavené složky agentů ve všech nalezených profilech",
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
    ("Apply reviewed instructions", "Použít zkontrolované pokyny"),
    ("Restore original instructions", "Obnovit původní pokyny"),
    ("This device", "Toto zařízení"),
    ("Desktop", "Plocha"),
    (
        "Appearance and language",
        "Vzhled a jazyk",
    ),
    (
        "Theme and language take effect immediately in this window. Startup changes only after confirmation.",
        "Motiv a jazyk se projeví ihned v tomto okně. Spuštění se změní až po potvrzení.",
    ),
    (
        "Theme and language take effect immediately and persist when you exit the desktop. Start at login changes after the operating system confirms the change.",
        "Motiv a jazyk se projeví ihned a uloží se při ukončení desktopové aplikace. Spuštění při přihlášení se změní až po potvrzení změny operačním systémem.",
    ),
    ("Startup", "Spouštění"),
    ("Tray", "Systémová lišta"),
    ("Start at login", "Spuštění při přihlášení"),
    (
        "Updating startup preference…",
        "Aktualizuje se nastavení spouštění…",
    ),
    (
        "The startup choice updates after the desktop confirms it.",
        "Změna spouštění se uplatní po potvrzení desktopovou aplikací.",
    ),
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
    ("Telemetry level", "Úroveň telemetrie"),
    ("Current level", "Aktuální úroveň"),
    ("After Hub restart", "Po restartu Hubu"),
    ("Restart the Hub to fully apply the new level.", "Nová úroveň se plně projeví po restartu Hubu."),
    (
        "Unknown; level not reported.",
        "Neznámá; úroveň nebyla nahlášena.",
    ),
    (
        "Choose how much detail is recorded for requests and runtime activity.",
        "Zvolte, kolik podrobností se bude zaznamenávat o požadavcích a běhu aplikace.",
    ),
    (
        "The choice takes effect after you confirm it.",
        "Volba se projeví až po potvrzení.",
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
    ("Exit desktop", "Ukončit desktop"),
    (
        "Available. Close hides this window; Open in the tray returns here.",
        "Dostupná. Zavření okno skryje; volba Otevřít na liště se vrátí sem.",
    ),
    (
        "Unavailable. Close keeps this window open; use Exit desktop to quit.",
        "Nedostupná. Zavření ponechá okno otevřené; desktop ukončíte volbou Ukončit desktop.",
    ),
    (
        "The Hub service will keep running.",
        "Služba Hubu poběží dál.",
    ),
    (
        "may retain sensitive request content",
        "může uchovávat citlivý obsah požadavků",
    ),
    ("Restore defaults", "Obnovit výchozí nastavení"),
    (
        "Remove configuration overrides and return to the Hub's default settings.",
        "Odebere přepsaná nastavení a obnoví výchozí nastavení Hubu.",
    ),
    (
        "Reset failed. Check the base configuration. Your overrides were kept.",
        "Obnovení selhalo. Zkontrolujte základní konfiguraci. Přepsaná nastavení zůstala zachována.",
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
    (
        "Hub updated with incomplete components",
        "Hub je aktualizovaný, některé součásti ještě nejsou připravené",
    ),
    ("Restore error", "Chyba při obnovení"),
    ("Desktop update error", "Chyba aktualizace desktopové aplikace"),
    ("Provider update error", "Chyba aktualizace integrací"),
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
