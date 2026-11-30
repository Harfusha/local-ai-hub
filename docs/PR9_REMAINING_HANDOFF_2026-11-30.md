# PR #9: stav při přerušení

Práce je rozpracovaná. Autoritativní projektový plán je `plan_764751f56a60`, úkol `task_pr9_complete`; tento dokument zaznamenává zjištění pro pokračování, nenahrazuje plán. Uživatel zakázal spuštění full suite. Pokračovat pouze cílenými testy.

## Zbývá ověřit a dokončit

- Prověřit všech sedm kritérií úkolu v plánu: identitu napříč přesunutými checkouty a worktrees, přepínání větví a stale writer fencing, souběh agentů a CAS, offline claims a soukromé leases/receipts, bezpečnou opakovatelnou jednorázovou migraci, odstranění runtime legacy cest a reálné Git scénáře. U každého uchovat aktuální důkaz; předchozí průchody automaticky neplatí pro další změny.
- Dokončit rozpracované HTTP/MCP testy `tests/test_audit_live_session_isolation.py` a `tests/test_audit_context_transport_contract.py`. Test izolace dvou HTTP chatů prošel po úpravě fixture. Test obnovení velkého kontextu byl při zastavení přerušen; výsledek není znám. Fixture teď používá skutečný Git, commit a bootstrap projektu. Prověřit ostatní testy, které sdílejí fixture.
- Prověřit opravu chybových odpovědí task-create v `src/local_ai_hub/http_post_tasks.py` a všechny související testy včetně konfliktu a handoffu. Změny zůstávají rozpracované; nemají kompletní ověření.
- Prověřit MCP stránkování posledního artefaktu a malé response budgety, zejména zachování `next_action` při 128 tokenech. Dřívější běh na jiném checkoutu ukázal ztrátu tohoto pole; stav současného kandidáta není prokázán.
- Prověřit všech 28 rozpracovaných souborů kandidáta: projektovou paměť, incidenty, scope a mutace tasků, CAS, ochranu soukromí, kontext, MCP a jejich testy. Následně spustit přiměřené cílené regresní a praktické Git/HTTP/MCP scénáře.
- Ověřit aktuální master a skutečný stav integrace. Tento kandidát vznikl na větvi `codex/pr9-v4-final-publish-20261130`, základ před posledním checkpointem `bc5e09c2`. Hlavní checkout může mít samostatné rozpracované změny; zachovat je. Integraci neoznačovat za dokončenou bez ověření.
- Plán uvádí chybějící session binding pro receipt-gated completion. Ověřit aktuální stav přes podporované Hub operace a doložit autentické receipts; nevyrábět je ani neoznačovat úkol za hotový bez nich.
- Prověřit nainstalovaný runtime a požadované integrace proti výslednému commitu; provést potřebné instalace a restarty pouze pro vlastněné služby. Předchozí doctor hlásil chybějící nakonfigurované Qwen modely, externě spravovanou Ollama a karanténní databáze; model pull je opt-in.

## Důkazy a omezení

- Na dřívějším kandidátu proběhla rozsáhlá cílená PR #9 sada (508 passed) a pozdější podmnožina (74 passed). Nejde o potvrzení aktuálního necommitnutého diffu.
- Před zákazem full suite poslední úplný běh na jiném checkoutu skončil 18 550 passed, 569 failed, 62 errors, 149 skipped a 58 subtests passed. Není výsledkem tohoto kandidáta. Full suite nyní nespouštět.
- Cílený test validace task kontraktu prošel; test dvou HTTP chatů prošel. Dvoumodulový běh byl přerušen po jednom úspěchu a jednom selhání; selhání souviselo s příliš širokou kontrolou názvu vlastního kanonického souboru a kontrola byla následně opravena.
- Všechny výsledky a změny před publikací vyžadují revizi. Stav není prohlášen za hotový ani release-ready.
