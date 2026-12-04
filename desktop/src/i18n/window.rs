const CATALOG: &[(&str, &str)] = &[
    ("Hub installation not found", "Instalaci Hubu se nepodařilo najít"),
    ("Choose folder", "Vybrat složku"),
    (
        "Choose a trusted Hub checkout folder, then retry the connection.",
        "Vyberte důvěryhodnou složku s checkoutem Hubu a zkuste se připojit znovu.",
    ),
    ("Technical details", "Technické podrobnosti"),
    (
        "Trusted Hub checkout (contains tools/hubctl.py)",
        "Důvěryhodný checkout Hubu (obsahuje tools/hubctl.py)",
    ),
    ("Choose Hub folder…", "Vybrat složku Hubu…"),
    (
        "Python interpreter used by that Hub installation",
        "Interpret Pythonu pro tuto instalaci Hubu",
    ),
    ("Config path (optional)", "Cesta ke konfiguraci (volitelné)"),
    (
        "Only select installations and interpreters you trust. No credentials are saved by this GUI.",
        "Vybírejte pouze důvěryhodné instalace a interpretry. Toto rozhraní neukládá přihlašovací údaje.",
    ),
    ("Retry connection", "Zkusit připojení znovu"),
    ("Apply for this session", "Použít pro tuto relaci"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
