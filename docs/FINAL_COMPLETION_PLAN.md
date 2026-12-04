# Dokončení Local AI Hub: aktuální stav a akceptace

Aktualizováno 4. prosince 2026. Tento rozcestník nahrazuje dlouhý souběh historických checklistů a výsledků z různých větví. **Není dalším task boardem ani prohlášením o připravenosti vydání.**

## Závazné zdroje stavu

- Práce a návaznosti: [kanonický plán `plan_e2840d6c5f47`](../.local-ai-hub/plans/plan_e2840d6c5f47.plan.json), především `task_audits`; změny se provádějí přes plan API.
- Nálezy, jejich dopad, opravy a výsledky ověření: [audit sjednoceného masteru](audits/2026-12-01-public-master-audit.md).
- Integrované změny a CI výsledné revize: [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13).
- Skutečná desktopová parita a hranice jejího ověření: [Desktop parity](DESKTOP_PARITY.md).
- Instalace a obnova: [Installation](INSTALLATION.md) a [Installer recovery](INSTALLER_RECOVERY.md).

**Stav planneru k 4. prosinci 2026:** `plan_e2840d6c5f47` je projektový konsolidační plán; `task_audits` a `task_canonical_cleanup` zůstávají rozpracované. Planner API uvádí 45 plánů: 20 active, 11 completed, 6 archived, 8 draft. Další aktivní plány čekají na reconciliaci jejich úkolů, vlastníků, důkazů a lifecycle; tyto počty nenahrazují kontrolu akceptace. Candidate-bound CI, audit receipts a čistý clone, wheel, live runtime i cross-platform gates nejsou pro aktuální checkout ověřené. Tento datovaný stav není druhý backlog.

Historický text tohoto dokumentu je zachovaný [v Git revizi před dokončovacím auditem](https://github.com/Harfusha/local-ai-hub/blob/3bb1321a233eb64b0c79d550a0ffce953edfce73/docs/FINAL_COMPLETION_PLAN.md). Jeho počty PASS, stará povolení, modelové benchmarky a odkazy na odstraněný dashboard se nepřenášejí na současný kandidát.

## Současná architektura

Operátorské rozhraní je nativní Rust desktop s Python bridge a jedním sdíleným Hub procesem. MCP, HTTP a Python SDK zůstávají podporovanými rozhraními pro agenty. Starý webový dashboard a jeho runtime aliasy se neobnovují.

Sdílená projektová paměť, úkoly a plány mají kanonický stav v Git. SQLite drží lokální projekce, události a provozní stav. Nové úkoly mají explicitní typovaný graf Verified Execution; přítomnost receipt ID sama neznamená splněnou povinnost. Git Change Intelligence musí ukázat neaktuální důkazy a nesmí z jejich pouhé existence vyvodit úspěch.

Staré formáty se převádějí pouze explicitní jednorázovou migrací. Runtime vyžaduje současná schémata, stabilní identitu projektu a odpovídající vazbu na checkout. Záloha upgradu je neměnný ověřený obraz původního stavu; invalidace odvozených vektorů patří do dopředné migrace, nikoli do zálohy.

## Co musí doložit výsledná revize

| Oblast | Podmínka akceptace | Kde se hledá důkaz |
|---|---|---|
| Spuštění a kontrakty | Import/start Hubu, konfigurace, autentizace, veřejné route registry a generované klientské balíčky odpovídají zdroji. | Release checks, selftest, API inventory, provider drift checks, integrační testy. |
| Trvalý stav | Git projekce zachovává kontrakty a metadata; CAS, fencing, opakování požadavků a recovery nemohou přepsat cizí či novější stav. | Skutečné dočasné Git repozitáře a SQLite, souběžné procesy, fault injection, clone/rebuild testy. |
| Změny souborů | Odmítnutý nebo opakovaný checkpoint/rollback nezanechá částečnou změnu; pád procesu má dohledatelný recovery stav. | Regrese capture/rollback, explicitní selhání publikace a restart. |
| Instalace a aktualizace | Čerstvá instalace a celý podporovaný migrační řetěz mají odpovídající schéma; rollback obnoví přesný původní obsah včetně vektorů. | Skutečný sdist→wheel→izolovaná instalace, migrační fixtures, integrita záloh. |
| Desktop | Formuláře předávají současné kontrakty, události a stránkování jsou konzistentní; lifecycle používá sdílený Hub. | Rust testy, Clippy, build, skutečný bridge/HTTP průchod a nativní okno. |
| Diagnostika a soukromí | Běžné odpovědi nezpřístupní interní obsah; chyby a nedostupné backendy zůstanou pravdivé. | Projekční/transportní testy, offline testovací prostředí a ověření prostředí podřízených procesů. |
| Vydání | Povinné CI úlohy uspějí pro přesné výsledné SHA; artefakty vycházejí ze stejného zdroje. | GitHub Actions pro přesný výsledný commit na `masteru`. |

Úspěchy cílených sad se nesčítají: překrývají se. Diagnostický běh v měnícím se pracovním stromu slouží k hledání chyb; akceptace vyžaduje stabilní výsledný zdroj a jasně určenou revizi.

## Hranice, které nelze nahradit jednotkovým testem

Fyzická GPU inference, unload, OOM recovery a výkon závisejí na skutečném hardwaru, modelech a backendu. Simulovaná čerstvá VRAM v testu ověřuje rozhodnutí scheduleru, nikoli kapacitu cílového počítače. Stejně tak lokální Linux build nepotvrzuje interaktivní desktopové chování Windows a macOS.

Nasazení na konkrétní uživatelovu instalaci a migrace jejích skutečných dat vyžadují tento konkrétní vstupní stav. Reprezentativní historická schémata a fault injection ověřují implementaci a zachování dat, ale nejsou dokladem již provedeného uživatelského upgradu.

Relevance vyhledávání, kvalita modelového kritika, úspora tokenů a latence potřebují oddělený hodnoticí korpus a skutečná párová měření. Fine-tuning potřebuje autentická vhodná data, doložený původ a skutečný trénink. [Model training](MODEL_TRAINING.md) a [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) popisují jejich vlastní kontrakty; vytvořená infrastruktura není úspěšně provedený benchmark ani vytrénovaný model.

Živý Stop handoff a handshake jednotlivých IDE klientů musí být ověřený ve skutečném hostu. Generovaný konfigurační soubor a mock odpověď takový důkaz nenahrazují.

Každá z těchto hranic zůstává v aktuálním auditu výslovně označená podle získané evidence. Neuzavírá se změnou formulace na „hotovo“ a neobnovuje se kvůli ní stará implementace.
