# PR #9: stav při přerušení

<!-- historical-document -->

> Historical record: the findings, task states and measurements below apply to
> their recorded dates/revisions. They are not current setup instructions or
> acceptance of a later checkout. Use the [current documentation index](README.md)
> and the supported planner interface for present work.


## Rozšířené předání podle původního V4

Zdroje: úplná specifikace `docs/superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md` (§24–26 a §28–40), její implementační plán `docs/superpowers/plans/2026-11-25-git-first-unified-project-intelligence-v4.md` a praktická specifikace `docs/superpowers/specs/2026-11-26-pr9-practical-business-acceptance.md`. Požadavek uživatele na odstranění runtime legacy má přednost před staršími návrhy postupného souběhu. Následující body jsou zbývající požadavky nebo neuzavřené důkazy; jejich uvedení samo o sobě nedokazuje nepřítomnost každé dílčí implementace.

### Funkční a architektonický rozsah

- **Ownership a úložiště (KI-001/002/009, UPS-001–009, GIT-001–009):** dokončit klasifikaci všech skutečných databází a souborů včetně vnořených polí, čtenářů, zapisovatelů, scope, oprávnění a lifecycle; ověřit ADR a že SQLite není paralelní autoritou sdílených dat. Dokončit audit tasks, memory, incidents, decisions, questions, coordination, evidence a artefaktů napříč původními API/consumer cestami; vyloučit soukromé runtime údaje. Aktuální kandidát již obsahuje `repo_project_tasks.py`, `repo_project_questions.py`, `agent_state_migration.py` a příslušné projekční cesty; jejich pouhá existence celý cutover neprokazuje.
- **Konzistence a přenos (UPS-003/006/007/009, GIT-003/004/007/008/009):** prokázat atomické publikace a recovery více záznamů, platné revision/CAS, zápisy mimo Hub, fence po změně checkoutu, watcher/invalidation, zánik smazaných záznamů a aktuální evidence/patch/attempt lineage. Otestovat konflikt i disjoint změny nezávislých klonů, re-review konkurenčních pokusů, symlinky, nevhodné cesty, poškozené soubory a nepodporované verze.
- **Migrace a legacy (UPS-007, GIT-005/006/011):** dokončit audit všech starých formátů a runtime call sites; migraci pouštět pouze při updatu. Prokázat bounded snapshot, idempotenci, přerušení, rollback, attribution starých checkoutů, chybějící a nebezpečný origin, private records a nepřepisování novějších kanonických dat. Přípravy `preview_legacy_*` v `agent_state_migration.py` samy neprokazují, že jsou vystavené za běhu; ověřit volající a dispatch.
- **Business znalosti (KI-003–008/011/012/102/105/112, UPS-010/011/013, GIT-010/014):** dokončit a ověřit evidence-grounded extrakci procesů, entit, pravidel, stavů, guardů a vazeb na kód/testy; graph/query fusion, relevantní dopad změny, freshness/invalidation a běžný task context bez povinného dalšího volání. Rozlišit deklaraci, pozorování, hypotézu a chybějící důkaz; doložit pokrytí i negativní případy. `repo_knowledge_discovery.py` obsahuje kandidáty z file cards, `repo_knowledge_graph.py` validaci toku a `repo_knowledge_quality.py` impact; plný rozsah z toho neplyne.
- **Lidský workflow (KI-007/104/106/107/111/113, UPS-010–015, GIT-013):** prověřit celý životní cyklus nálezu, editaci a provenance lidské opravy, revizi svázanou s obsahem, scoped waiver, konflikt, remediation task, reálné ověření opravy a znovuotevření. Historická evidence ve specifikaci §40.21 uvádí dílčí implementaci KI-111, nikoli dokončení všech povrchů; zkontrolovat proti aktuálnímu commitu. Dokončit chybějící bohatší historii, semantický merge/diff, process editor a skutečný browser workflow.
- **Rozhraní, modely a hodnocení (KI-101/108/109/114/209/210, UPS-015/016, GIT-016/018):** ověřit paritu CLI, HTTP, MCP, dashboardu a skutečně nainstalovaných providerů včetně oprávnění, accessibility a CZ/EN. Změřit cross-lingual kvalitu. Laya zůstává poradní; dodat typované baseline, kalibraci/abstenci a autentické per-category evaluace před zapnutím, bez úniku soukromých dat do sdílené sady.
- **Další původně plánované schopnosti (KI-201–210, UPS-018):** ověřit a případně dokončit interaktivní graph explorer, bezpečnou korelaci runtime trace, historický vývoj procesů, cross-project business graph, gaps/what-if, odvozenou dokumentaci a onboarding, licencovaný lokální import/OCR, generování scénářů s pokrytím a kurátorovanou eval sadu. Původní §40 je uvádí jako nehotové nebo částečné; u současného kandidáta nebyly tyto požadavky jednotlivě prokázány.
- **Provoz a release (KI-110, UPS-014/017, GIT-015/017):** doplnit offline headless/CI validaci, schema evolution, observabilitu a pending/recovery stavy, archive a měření no-op/churn, p95, velikosti a reviewer burden podle přesných limitů specifikace. Prověřit kompletní security/privacy matice a release na výsledném master commitu. Full suite je nyní výslovně zakázána; neoznačovat ji za splněnou.

### Povinné scénáře, které zůstávají k uzavření

Pro každý scénář uchovat výsledek pro aktuální commit a přesné prostředí; historické části nenahrazují celý scénář. V4-E01–E18: bootstrap a běžný task; nový clone; chybějící patch/shallow history; offline konflikty; source freshness; rebuild a deletion; checkout během práce; crash/disk-full; migrace; forged receipt/stale waiver; finding a oprava; CSS versus payment; privacy a škodlivý vstup; CZ/EN a workflow; offline/degradace; no-op a velký objem; trust/fork; kurátorovaná data. Kompletní kritéria jsou ve specifikaci §38.1. Historický V4-E06 má dílčí PASS v §40, nikoliv čerstvý důkaz pro současný kandidát. Stejně znovu projít všech 14 scénářů E2E-UPS v §26.1; §40.19 uvádí historický PASS pro UPS-13, ostatní úplné průchody doložit podle přesných kritérií.

Praktická specifikace navíc vyžaduje šest průchodů přes skutečné entrypointy: task a oddělení projektů; sdílená paměť bez tajemství; incident a ověřená oprava; clone a rebuild bez privátního stavu; jednorázová migrace; CLI/HTTP/MCP autorizace. Přidat opakované přesuny, linked worktrees, dva klony a různé lokální DB, stale i disjoint zápisy, souběžné offline claims a přepnutí větve během práce.

### Rozsah tohoto porovnání

Úvodní porovnání použilo celý čtyřúkolový implementační plán, praktickou specifikaci, index požadavků a existující evidence ledger ve V4 §37–40 a ověřilo přítomnost vybraných vlastníků ve zdrojích. **Nejde o úplné ruční ověření každého odstavce 2 000+ řádkové specifikace proti všem call sites a testům.** Před označením za úplný audit je nutná požadavek-po-požadavku evidence matice včetně nových změn po historickém ledgeru. Původní tabulka §40.1 je místy překonaná (např. kanonické tasky, memory a otázky), proto její historické stavy nepřebírat bez ověření.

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
