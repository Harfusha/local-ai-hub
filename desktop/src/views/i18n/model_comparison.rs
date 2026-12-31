use crate::settings::Locale;

const CATALOG: &[(&str, &str)] = &[
    ("Response returned", "Odpověď vrácena"),
    ("Failed", "Selhalo"),
    ("Not sent", "Neodesláno"),
    ("Output incomplete", "Výstup není úplný"),
    ("Outcome unknown", "Výsledek neznámý"),
    (
        "An outcome is unknown · retained responses are shown below",
        "Výsledek není známý · zachované odpovědi jsou níže",
    ),
    ("Both responses are ready", "Obě odpovědi jsou připravené"),
    (
        "Some output is incomplete · retained responses are shown below",
        "Některé výstupy nejsou úplné · zachované odpovědi jsou níže",
    ),
    (
        "The complete output is unavailable; only the retained text is shown below.",
        "Úplný výstup není dostupný; níže je jen zachovaný text.",
    ),
    (
        "One response is ready · the other route did not complete",
        "Jedna odpověď je připravená · druhá cesta nebyla dokončena",
    ),
    (
        "Neither route completed successfully",
        "Žádná cesta nebyla úspěšně dokončena",
    ),
    ("Not reported", "Neuvedeno"),
    (
        "The preview is shortened. Copy keeps the complete captured text.",
        "Náhled je zkrácený. Kopírování zachová celý zachycený text.",
    ),
    ("Model not reported", "Model není uveden"),
    ("Requested model", "Požadovaný model"),
    ("Cached response", "Odpověď z mezipaměti"),
    (
        "Inspect the recorded request before deciding whether another run is needed.",
        "Před dalším spuštěním zkontrolujte zaznamenaný požadavek.",
    ),
    ("Elapsed request time", "Doba požadavku"),
    ("Reported output tokens", "Uvedené výstupní tokeny"),
    ("Measured generation", "Naměřené generování"),
    (
        "Cached output; this request does not measure a fresh generation rate.",
        "Výstup z mezipaměti; tento požadavek neměří aktuální rychlost generování.",
    ),
    ("Inspect request trace", "Prohlédnout trasu požadavku"),
    (
        "The captured output is empty.",
        "Zachycený výstup je prázdný.",
    ),
    ("Captured output", "Zachycený výstup"),
    ("Copy output", "Kopírovat výstup"),
    (
        "No output text was reported for this route.",
        "Pro tuto cestu nebyl uveden text výstupu.",
    ),
    ("Recorded thinking", "Zaznamenané uvažování"),
    ("Thinking", "Uvažování"),
    ("Copy thinking", "Kopírovat uvažování"),
    ("Route comparison", "Porovnání cest"),
    (
        "The same prompt, run through two routes in sequence",
        "Stejný prompt spuštěný postupně dvěma cestami",
    ),
    ("Both responses report model", "Obě odpovědi uvádějí model"),
    (
        "Compare the reported cache and timing details alongside the outputs.",
        "Porovnejte výstupy a uvedené údaje o mezipaměti a časech.",
    ),
    ("Comparison prompt", "Porovnávací prompt"),
    ("Prompt", "Prompt"),
    ("Copy prompt", "Kopírovat prompt"),
    ("Automatic route", "Automatická cesta"),
    ("High-complexity route", "Cesta pro složité úlohy"),
];

pub(super) fn text(locale: Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
