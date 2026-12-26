const CATALOG: &[(&str, &str)] = &[
    ("Execution preview exceeds the restricted-mode budget. Switch to active mode to load the full preview.", "Náhled provádění překračuje limit omezeného režimu. Úplný náhled načtete v aktivním režimu."),
    ("Status", "Stav"),
    ("Problems", "Problémy"),
    ("Contract", "Kontrakt"),
    ("Publication", "Publikování"),
    ("Review the preview below. Reload the task to continue with publication.", "Zkontrolujte náhled níže. Pro pokračování v publikování načtěte úlohu znovu."),
    ("Finish task", "Ukončení"),
    ("Live events", "Živé události"),
    ("Choose project", "Vybrat projekt"),
    ("Choose a task", "Vybrat úlohu"),
    ("Choose a plan", "Vybrat plán"),
    ("Which task do you want to inspect?", "Kterou úlohu chcete zkontrolovat?"),
    ("Choose a task to review its progress, run history and live events.", "Po výběru úlohy uvidíte její průběh, historii běhů a živé události."),
    ("Enter task ID manually", "Zadat ID úlohy ručně"),
    ("Change task ID manually", "Změnit ID úlohy ručně"),
    ("Which plan do you want to inspect?", "Který plán chcete zkontrolovat?"),
    ("Choose a plan to see its tasks and execution status.", "Po výběru plánu uvidíte jeho úlohy a stav provádění."),
    ("Enter plan ID manually", "Zadat ID plánu ručně"),
    ("Change plan ID manually", "Změnit ID plánu ručně"),
    ("No task selected. Enter its exact ID or choose a task from this project.", "Není vybrána žádná úloha. Zadejte její přesné ID nebo úlohu vyberte z tohoto projektu."),
    ("No plan selected. Enter its exact ID or choose a plan from this project.", "Není vybrán žádný plán. Zadejte jeho přesné ID nebo jej vyberte z tohoto projektu."),
    ("Remove spaces around the repository plan ID.", "Odstraňte mezery kolem ID plánu repozitáře."),
    ("Cannot verify the selected plan. Reload its status.", "Vybraný plán nelze ověřit. Načtěte jeho stav znovu."),
    ("Loading requested task page; showing last reported rows.", "Načítá se požadovaná stránka úloh; zobrazeny jsou naposledy získané údaje."),
    ("Requested task page unavailable. Refresh to retry; showing last reported rows.", "Požadovaná stránka úloh není dostupná. Obnovte data; zobrazeny jsou naposledy získané údaje."),
    ("Task count unavailable", "Počet úloh není dostupný"),
    ("Discard draft", "Zahodit koncept"),
    ("Keep editing", "Pokračovat v úpravách"),
    ("Discard all edits", "Zahodit všechny úpravy"),
    ("Discard edits on all tabs for this task?", "Zahodit úpravy na všech záložkách této úlohy?"),
    ("Finish or discard this draft to switch tasks.", "Před změnou úlohy dokončete nebo zahoďte koncept."),
    ("Another task has a draft. Finish or discard it before switching tasks.", "U jiné úlohy máte koncept. Před změnou úlohy ho dokončete nebo zahoďte."),
    ("Remove spaces around the task ID.", "Odstraňte mezery kolem ID úlohy."),
    ("Cannot verify the selected task. Reload its status.", "Vybranou úlohu nelze ověřit. Načtěte její stav znovu."),
    ("Completion is unavailable. Check outstanding requirements on Status.", "Úlohu zatím nelze dokončit. Na záložce Stav zkontrolujte nesplněné podmínky."),
    ("Agent OS task ID", "ID úkolu Agent OS"),
    ("Load / refresh task", "Načíst / obnovit úkol"),
    ("View task history", "Zobrazit historii úkolu"),
    ("Repository plan ID", "ID plánu repozitáře"),
    ("Load / refresh plan execution", "Načíst / obnovit provádění plánu"),
    ("Previous 64 tasks", "Předchozích 64 úkolů"),
    ("Next 64 tasks", "Dalších 64 úkolů"),
    ("Tasks {first}–{} of {total}", "Úkoly {first}–{} z {total}"),
    ("Amend execution graph", "Upravit graf provádění"),
    ("Add obligations or strengthen metadata. Existing obligations, inventory, and prerequisites cannot be removed; changed proofs are invalidated by the Hub.", "Přidejte povinnosti nebo doplňte metadata. Stávající povinnosti, inventář a předpoklady nelze odebrat; Hub zneplatní důkazy, které se změnou souvisejí."),
    ("Current contract revision", "Aktuální revize kontraktu"),
    ("unavailable; refresh before editing", "není k dispozici; před úpravami obnovte data"),
    ("Graph amendment reason", "Důvod úpravy grafu"),
    ("Additive graph amendment JSON object", "Doplňující objekt JSON pro úpravu grafu"),
    ("Revise graph (Hub validates)", "Upravit graf (ověří Hub)"),
    ("Plan-bound tasks require plan reconciliation; the Hub rejects standalone amendments.", "Úkoly navázané na plán vyžadují jeho sladění; Hub samostatné úpravy odmítne."),
    ("Reconcile plan-bound task contract", "Sladit kontrakt úkolu navázaného na plán"),
    ("Stable steering ID", "Stálé ID změny plánu"),
    ("Repository-relative specification path", "Cesta ke specifikaci relativní vůči repozitáři"),
    ("Full updated specification content", "Úplný obsah aktualizované specifikace"),
    ("Acceptance criteria (one per line)", "Kritéria přijetí (jedno na řádek)"),
    ("Expected plan SHA-256 revision", "Očekávaná revize plánu SHA-256"),
    ("Expected specification SHA-256", "Očekávaný otisk specifikace SHA-256"),
    ("Change summary", "Shrnutí změny"),
    ("Optional execution patch JSON object", "Volitelný objekt JSON se změnou provádění"),
    ("Reconcile plan contract (Hub checks binding and CAS)", "Sladit kontrakt plánu (Hub ověří vazbu a CAS)"),
    ("Report blocking problem", "Nahlásit blokující problém"),
    ("Unique problem ID", "Jedinečné ID problému"),
    ("Problem title", "Název problému"),
    ("Affected criterion", "Dotčené kritérium"),
    ("Share this problem with repository knowledge", "Sdílet tento problém ve znalostech repozitáře"),
    ("Report problem", "Nahlásit problém"),
    ("Record problem disposition", "Zaznamenat rozhodnutí o problému"),
    ("Problem ID", "ID problému"),
    ("Stable decision ID", "Stálé ID rozhodnutí"),
    ("Problem disposition", "Rozhodnutí o problému"),
    ("Defer", "Odložit"),
    ("Reject", "Odmítnout"),
    ("Resume", "Obnovit"),
    ("Publish", "Zveřejnit"),
    ("Unknown disposition", "Neznámé rozhodnutí"),
    ("Reason", "Důvod"),
    ("Reviewer identity", "Totožnost kontrolující osoby"),
    ("Reviewer signature", "Podpis kontrolující osoby"),
    ("Record signed disposition", "Zaznamenat podepsané rozhodnutí"),
    ("Publish reviewed knowledge", "Zveřejnit zkontrolované znalosti"),
    ("Expected knowledge revision (empty for a new file)", "Očekávaná revize znalostí (u nového souboru ponechte prázdné)"),
    ("Preview publication", "Náhled zveřejnění"),
    ("Reviewed preview digest", "Otisk zkontrolovaného náhledu"),
    ("Operation ID (stable for replay)", "ID operace (stálé při opakování)"),
    ("Apply reviewed publication", "Použít zkontrolované zveřejnění"),
    ("Task action reason", "Důvod akce s úkolem"),
    ("Complete task", "Dokončit úkol"),
    ("Fail task", "Označit úkol jako neúspěšný"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}

pub(super) fn disposition_action_label(
    locale: crate::settings::Locale,
    action: &str,
) -> &'static str {
    let label = match action {
        "defer" => "Defer",
        "reject" => "Reject",
        "resume" => "Resume",
        "publish" => "Publish",
        _ => "Unknown disposition",
    };
    text(locale, label)
}

#[cfg(test)]
mod tests {
    use super::disposition_action_label;
    use crate::settings::Locale;

    #[test]
    fn disposition_actions_are_localized_without_changing_wire_values() {
        for (wire_value, english, czech) in [
            ("defer", "Defer", "Odložit"),
            ("reject", "Reject", "Odmítnout"),
            ("resume", "Resume", "Obnovit"),
            ("publish", "Publish", "Zveřejnit"),
        ] {
            assert_eq!(
                disposition_action_label(Locale::English, wire_value),
                english
            );
            assert_eq!(disposition_action_label(Locale::Czech, wire_value), czech);
        }
        assert_eq!(
            disposition_action_label(Locale::English, "future_action"),
            "Unknown disposition"
        );
        assert_eq!(
            disposition_action_label(Locale::Czech, "future_action"),
            "Neznámé rozhodnutí"
        );
    }
}
