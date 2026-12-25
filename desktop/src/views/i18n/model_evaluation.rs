use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    (
        "Matched Hub on/off evaluation",
        "Porovnání Hub zapnuto/vypnuto",
    ),
    (
        "The latest recorded outcome for each task present in both cohorts",
        "Poslední zaznamenaný výsledek úloh přítomných v obou skupinách",
    ),
    ("Evaluation unavailable", "Vyhodnocení není dostupné"),
    (
        "No task has a result in both cohorts within this window.",
        "V tomto období nemá žádná úloha výsledek v obou skupinách.",
    ),
    ("Data collection", "Sběr dat"),
    ("Saved candidates", "Uložené příklady"),
    ("Duplicate observations", "Duplicitní pozorování"),
    ("Dropped observations", "Neuložená pozorování"),
    ("Waiting to be written", "Čekají na zápis"),
    (
        "This Hub process · separate from telemetry period",
        "Tento proces Hubu · odděleně od období telemetrie",
    ),
    ("Not reported", "Neuvedeno"),
    ("Server window: last", "Období serveru: posledních"),
    ("days", "dnů"),
    (
        "Server window: current Hub process",
        "Období serveru: aktuální proces Hubu",
    ),
    (
        "Server window length not reported",
        "Délka období serveru není uvedena",
    ),
    ("Server window not reported", "Období serveru není uvedeno"),
    ("No matched tasks", "Žádné spárované úlohy"),
    (
        "Measured sample count not reported",
        "Počet naměřených vzorků není uveden",
    ),
    ("Invalid sample count", "Neplatný počet vzorků"),
    ("Not evaluated", "Nevyhodnoceno"),
    (
        "More tasks need results in both cohorts.",
        "Více úloh potřebuje výsledky v obou skupinách.",
    ),
    (
        "Some matched tasks still need quality or test results.",
        "Některé spárované úlohy stále potřebují výsledek kvality nebo testů.",
    ),
    (
        "Quality or test outcomes regressed with Hub on.",
        "Při zapnutém Hubu se zhoršil výsledek kvality nebo testů.",
    ),
    (
        "Matched tasks were faster with no measured quality or test regression.",
        "Spárované úlohy byly rychlejší bez naměřeného zhoršení kvality nebo testů.",
    ),
    (
        "The matched tasks did not show a duration improvement.",
        "Spárované úlohy nevykázaly zkrácení doby.",
    ),
    ("Gate reason not reported.", "Důvod podmínky není uveden."),
    ("Matched task outcomes", "Výsledky spárovaných úloh"),
    ("Records", "Záznamy"),
    ("Mean duration", "Průměrná doba"),
    ("Quality pass rate", "Úspěšnost kvality"),
    ("Test pass rate", "Úspěšnost testů"),
    ("Report generated", "Zpráva vytvořena"),
    (
        "Telemetry is disabled. Matched evaluation evidence is unavailable.",
        "Telemetrie je vypnutá. Důkazy párového vyhodnocení nejsou dostupné.",
    ),
    (
        "Minimal telemetry does not include matched evaluation evidence.",
        "Minimální telemetrie neobsahuje důkazy párového vyhodnocení.",
    ),
    (
        "The Hub did not return matched evaluation evidence.",
        "Hub nevrátil důkazy párového vyhodnocení.",
    ),
    (
        "Hub offline · showing the last loaded report.",
        "Hub je offline · zobrazuje se naposledy načtená zpráva.",
    ),
    (
        "The report includes a retained summary. Refresh before assessing the current gate.",
        "Zpráva obsahuje zachovaný souhrn. Před posouzením aktuální podmínky obnovte data.",
    ),
    (
        "The server marked this report's coverage incomplete.",
        "Server označil pokrytí této zprávy jako neúplné.",
    ),
    ("matched task pairs", "spárovaných dvojic úloh"),
    ("Server gate", "Podmínka serveru"),
    (
        "Minimum matched tasks required by the server gate",
        "Minimum spárovaných úloh požadované podmínkou serveru",
    ),
    ("Hub on", "Hub zapnutý"),
    ("Hub off", "Hub vypnutý"),
    ("Collector status unavailable", "Stav sběrače není dostupný"),
    (
        "The Hub has not reported its training collector state.",
        "Hub nenahlásil stav sběrače trénovacích dat.",
    ),
    ("Collector enabled", "Sběrač zapnutý"),
    ("Metadata only", "Pouze metadata"),
    ("Personal code only", "Pouze osobní kód"),
    ("Only selected code retrieval is saved. Laya and verification content are not stored.", "Ukládá se jen vyhledávání ve vybraném kódu. Obsah Laya a ověření se neukládá."),
    ("Only counts are kept. No training content is saved.", "Ukládají se jen počty. Trénovací obsah se neukládá."),
    ("Laya observations", "Pozorování Laya"),
    ("Verification observations", "Pozorování ověření"),
    ("Retrieval observations", "Pozorování vyhledávání"),
    ("Observed this session", "Pozorování v této relaci"),
    ("Collector disabled", "Sběrač vypnutý"),
    ("Collector status unknown", "Stav sběrače neznámý"),
    ("Retained observation", "Zachované pozorování"),
    (
        "Refresh when the Hub is available to check current collection and queue state.",
        "Až bude Hub dostupný, obnovte data a ověřte aktuální stav sběru a fronty.",
    ),
    ("Total samples", "Celkem vzorků"),
    ("Collected this session", "Nasbíráno v této relaci"),
    ("Queued", "Ve frontě"),
    (
        "Pending at this observation",
        "Čekající při tomto pozorování",
    ),
    ("Laya samples", "Vzorky Laya"),
    ("Typed decisions", "Typovaná rozhodnutí"),
    ("Preference pairs", "Páry preferencí"),
    ("DPO examples", "Příklady DPO"),
    ("Retrieval triplets", "Retrieval trojice"),
    (
        "Training examples",
        "Trénovací příklady",
    ),
    ("Capture destinations", "Cílová umístění sběru"),
    ("of", "z"),
    ("matched tasks evaluated", "spárovaných úloh vyhodnoceno"),
    ("measured tasks", "naměřených úloh"),
    (
        "cohort total not reported",
        "celkový počet ve skupině není uveden",
    ),
    (
        "Pass rates use only tasks with a recorded quality or test outcome. Unevaluated tasks are excluded from that rate, and the measured counts are shown for each cohort.",
        "Míra úspěšnosti vychází jen z úloh se zaznamenaným výsledkem kvality nebo testu. Nevyhodnocené úlohy se do ní nezapočítávají; počet úloh s výsledkem je uveden u každé skupiny.",
    ),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pass_rate_explanation_is_translated() {
        assert_eq!(
            text(
                Locale::Czech,
                "Pass rates use only tasks with a recorded quality or test outcome. Unevaluated tasks are excluded from that rate, and the measured counts are shown for each cohort."
            ),
            "Míra úspěšnosti vychází jen z úloh se zaznamenaným výsledkem kvality nebo testu. Nevyhodnocené úlohy se do ní nezapočítávají; počet úloh s výsledkem je uveden u každé skupiny."
        );
    }
}
