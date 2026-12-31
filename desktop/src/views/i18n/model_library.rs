use crate::settings::Locale;

pub(super) fn tags(locale: crate::settings::Locale, count: usize) -> &'static str {
    use crate::settings::Locale::*;
    match (locale, count) {
        (_, 1) => "tag",
        (English, _) => "tags",
        (Czech, 2..=4) => "tagy",
        (Czech, _) => "tagů",
    }
}

pub(super) fn weight_sets(locale: crate::settings::Locale, count: usize) -> &'static str {
    use crate::settings::Locale::*;
    match (locale, count) {
        (English, 1) => "weight set",
        (English, _) => "weight sets",
        (Czech, 1) => "sada vah",
        (Czech, 2..=4) => "sady vah",
        (Czech, _) => "sad vah",
    }
}

const CATALOG: &[(&str, &str)] = &[
    ("Download or remove models", "Stáhnout nebo odebrat modely"),
    ("Refresh to check the selected runtime and retrieve a current model inventory.", "Obnovte údaje vybraného běhového prostředí a načtěte aktuální seznam modelů."),
    ("Model inventory needs a refresh", "Seznam modelů je třeba obnovit"),
    ("Model inventory unavailable", "Seznam modelů není dostupný"),
    ("Some runtimes could not be checked. Showing confirmed loaded models.", "Některá běhová prostředí se nepodařilo ověřit. Zobrazené modely jsou potvrzené v paměti."),
    ("Runtime", "Běhové prostředí"),
    ("No models in memory", "V paměti nejsou žádné modely"),
    ("No models reported", "Nebyly nahlášeny žádné modely"),
    ("Not reported", "Není nahlášeno"),
    ("A model will appear when the runtime loads it. Installed models remain available in your library.", "Model se zobrazí po načtení do běhového prostředí. Nainstalované modely zůstávají v knihovně."),
    ("Open model management to download a model, or check the configured runtime.", "Otevřete správu modelů a stáhněte model nebo zkontrolujte nastavené běhové prostředí."),
    ("Loading models…", "Načítání modelů…"),
    ("Load your model library", "Načtěte knihovnu modelů"),
    ("Use Refresh to read the models reported by the selected runtime.", "Tlačítkem Obnovit načtěte modely nahlášené vybraným běhovým prostředím."),
    ("Installed models", "Nainstalované modely"),
    ("Installed", "Nainstalováno"),
    ("Not installed", "Nenainstalováno"),
    ("Installation unverified", "Instalace neověřena"),
    ("Loaded models", "Načtené modely"),
    ("Model management", "Správa modelů"),
    ("Load vision model", "Načíst vision model"),
    ("Loading vision model into GPU memory…", "Načítání vision modelu do paměti GPU…"),
    ("Vision preparation", "Příprava vision modelu"),
    ("Selected model", "Vybraný model"),
    ("Provider", "Poskytovatel"),
    ("Provider not reported", "Poskytovatel neuveden"),
    ("Model not reported", "Model neuveden"),
    ("Resident at last check", "V paměti při poslední kontrole"),
    ("Loaded and verified", "Načtení ověřeno"),
    ("Already resident", "V paměti už byl"),
    ("Load outcome unknown", "Výsledek načítání není znám"),
    ("Vision model preparation failed", "Příprava vision modelu selhala"),
    ("No diagnostic was returned", "Diagnostika nebyla vrácena"),
    ("Vision model could not be loaded", "Vision model se nepodařilo načíst"),
    ("The Hub could not confirm the configured vision model as resident. Review the diagnostic and model/context settings.", "Hub nepotvrdil, že je nastavený vision model načtený v paměti. Zkontrolujte diagnostiku a nastavení modelu či kontextu."),
    ("Diagnostic", "Diagnostika"),
    ("Load the configured vision model", "Načíst nastavený vision model"),
    ("Loads the configured vision model for image requests. It may be unloaded when the Hub needs that GPU memory for another model.", "Načte nastavený vision model pro práci s obrázky. Hub jej může uvolnit, když paměť GPU potřebuje jiný model."),
    ("Routing & configuration", "Směrování a konfigurace"),
    ("Task qualification", "Kvalifikace úloh"),
    ("Inspect model memory use and context size from the last runtime observation.", "Prohlédněte využití paměti a velikost kontextu z posledního pozorování běhového prostředí."),
    ("Models reported by the Hub. Loading, routing and task quality are shown separately.", "Modely nahlášené Hubem. Načítání, směrování a kvalita úloh se zobrazují zvlášť."),
    ("Select an installed model to remove it.", "Vyberte nainstalovaný model k odebrání."),
    ("Use a model identifier such as namespace/model:tag.", "Použijte identifikátor modelu, například namespace/model:tag."),
    ("Refresh the Ollama inventory before removing a model.", "Před odebráním modelu obnovte seznam Ollama."),
    ("Choose an exact model name from the installed inventory.", "Vyberte přesný název modelu ze seznamu nainstalovaných modelů."),
    ("Memory status is unavailable. Refresh before removing this model.", "Stav paměti není dostupný. Před odebráním modelu obnovte údaje."),
    ("This model is in memory. Wait until it is unloaded, then refresh.", "Tento model je v paměti. Po jeho uvolnění obnovte údaje."),
    ("Find model", "Najít model"),
    ("Search models…", "Hledat modely…"),
    ("Clear search", "Vymazat hledání"),
    ("Previous models", "Předchozí modely"),
    ("Next models", "Další modely"),
    ("No matching models", "Žádné odpovídající modely"),
    ("Clear the search or try another model name.", "Vymažte hledání nebo zkuste jiný název modelu."),
    ("Download or update a model", "Stáhnout nebo aktualizovat model"),
    ("Download or update", "Stáhnout nebo aktualizovat"),
    ("Enter a model name, or select one from the installed models below.", "Zadejte název modelu nebo vyberte některý z níže nainstalovaných modelů."),
    ("Enter a model name above to review a download.", "Stažení připravíte zadáním názvu modelu výše."),
    ("Review download of this exact model through Ollama.", "Zkontrolovat stažení přesně tohoto modelu přes Ollama."),
    ("Select a model to manage its download.", "Vybrat model pro správu stažení."),
    ("Model name", "Název modelu"),
    ("namespace/model:tag", "namespace/model:tag"),
    ("Review download", "Zkontrolovat stažení"),
    ("Download this exact model through the configured Ollama service. Downloads can take several minutes.", "Stáhnout přesně tento model prostřednictvím nastavené služby Ollama. Stahování může trvat několik minut."),
    ("Remove model…", "Odebrat model…"),
    ("Installed in Ollama", "Nainstalováno v Ollama"),
    ("Select a model to manage its download. Removal is available only after memory status is verified.", "Vyberte model pro správu jeho stažení. Odebrání je možné až po ověření stavu paměti."),
    ("In memory", "V paměti"),
    ("Open model details", "Otevřít podrobnosti modelu"),
    ("Not loaded", "Nenačteno"),
    ("Memory status unknown", "Stav paměti neznámý"),
    ("Download size", "Velikost stažení"),
    ("Selected", "Vybráno"),
    ("Select model", "Vybrat model"),
    ("Fill the model name and return to its download and removal controls.", "Vyplní název modelu a vrátí se k ovládání jeho stažení a odebrání."),
    ("Copy name", "Kopírovat název"),
    ("Page", "Strana"),
    ("Models reported · {count}", "Nahlášené modely · {count}"),
    ("Model families · {count}", "Rodiny modelů · {count}"),
    ("Variants · {count}", "Varianty · {count}"),
    ("Variants · {count} / {total}", "Varianty · {count} / {total}"),
    ("Variants", "varianty"),
    ("Same weights", "Stejné váhy"),
    ("Weight set count unknown", "Počet sad vah není znám"),
    ("Matches · {count}", "Výsledky · {count}"),
    ("All models", "Všechny modely"),
    ("Model inventory has not been loaded. Refresh to check installed models.", "Seznam modelů nebyl načten. Obnovte jej a ověřte nainstalované modely."),
    ("Ollama inventory needs a refresh. The last observation is out of date.", "Seznam Ollama je třeba obnovit. Poslední pozorování je zastaralé."),
    ("Model inventory is unavailable. Check the Hub and Ollama connection, then refresh.", "Seznam modelů není dostupný. Zkontrolujte připojení k Hubu a Ollama a obnovte údaje."),
    ("No models are installed in Ollama.", "V Ollama nejsou nainstalované žádné modely."),
    ("Installed-model inventory loaded. Configured routes do not confirm availability.", "Seznam nainstalovaných modelů je načten. Nastavené trasy nepotvrzují dostupnost."),
    ("Installed-model inventory is unknown. Refresh to retrieve model data.", "Seznam nainstalovaných modelů není znám. Obnovte údaje o modelech."),
    ("Not reported", "Není nahlášeno"),
    ("Reported in library", "Nahlášeno v knihovně"),
    ("Purpose", "Účel"),
    ("Device", "Zařízení"),
    ("Parameters", "Parametry"),
    ("Quantization", "Kvantizace"),
    ("Memory", "Paměť"),
    ("On disk", "Na disku"),
    ("Resident size", "Velikost v paměti"),
    ("Context", "Kontext"),
    ("tokens", "tokenů"),
    ("% of model memory on GPU", "% paměti modelu na GPU"),
    ("Benchmark…", "Benchmark…"),
    ("Run a benchmark with this model selected to measure speed. Inference starts only after review.", "Spusťte benchmark s vybraným modelem pro změření rychlosti. Inference začne až po kontrole."),
    ("This reported name cannot be used as a benchmark model identifier.", "Tento nahlášený název nelze použít jako identifikátor modelu pro benchmark."),
    ("Reported model memory placement, not GPU utilization.", "Nahlášené rozložení paměti modelu, nikoli využití GPU."),
    ("GPU memory", "Paměť GPU"),
    ("Download Ollama model", "Stáhnout model Ollama"),
    ("Delete Ollama model", "Odstranit model Ollama"),
    ("Model", "Model"),
    ("State", "Stav"),
    ("Source", "Zdroj"),
    ("Utilization", "Využití"),
    ("Action", "Akce"),
    ("Model memory", "Paměť modelu"),
    ("Not loaded", "Nenačteno"),
    ("More details", "Další podrobnosti"),
    (
        "Client handshake not verified",
        "Spojení s klientem neověřeno",
    ),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::text;
    use crate::settings::Locale;

    #[test]
    fn czech_model_library_text_is_translated() {
        assert_eq!(text(Locale::Czech, "Not reported"), "Není nahlášeno");
        assert_eq!(text(Locale::Czech, "On disk"), "Na disku");
        assert_eq!(
            text(
                Locale::Czech,
                "Run a benchmark with this model selected to measure speed. Inference starts only after review."
            ),
            "Spusťte benchmark s vybraným modelem pro změření rychlosti. Inference začne až po kontrole."
        );
    }

    #[test]
    fn czech_model_table_labels_are_translated() {
        for (english, czech) in [
            ("Model", "Model"),
            ("State", "Stav"),
            ("Source", "Zdroj"),
            ("Utilization", "Využití"),
            ("Action", "Akce"),
            ("Model memory", "Paměť modelu"),
            ("Not loaded", "Nenačteno"),
            ("More details", "Další podrobnosti"),
            ("Model management", "Správa modelů"),
            ("Download or update", "Stáhnout nebo aktualizovat"),
            ("Enter a model name above to review a download.", "Stažení připravíte zadáním názvu modelu výše."),
            ("Review download of this exact model through Ollama.", "Zkontrolovat stažení přesně tohoto modelu přes Ollama."),
            ("Select a model to manage its download.", "Vybrat model pro správu stažení."),
            (
                "Client handshake not verified",
                "Spojení s klientem neověřeno",
            ),
        ] {
            assert_eq!(text(Locale::Czech, english), czech);
        }
    }
}
