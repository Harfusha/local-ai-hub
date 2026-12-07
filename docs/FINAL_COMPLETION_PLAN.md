# Dokončení Local AI Hub: aktuální stav a akceptace

Aktualizováno 7. prosince 2026. Tento rozcestník nahrazuje dlouhý souběh historických checklistů a výsledků z různých větví. **Není dalším task boardem ani prohlášením o připravenosti vydání.**

## Závazné zdroje stavu

- Práce a návaznosti: [kanonický plán `plan_e2840d6c5f47`](../.local-ai-hub/plans/plan_e2840d6c5f47.plan.json), především `task_audits`; změny se provádějí přes plan API.
- Nálezy, jejich dopad, opravy a výsledky ověření: [audit sjednoceného masteru](audits/2026-12-01-public-master-audit.md).
- Integrované změny a CI výsledné revize: [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13).
- Skutečná desktopová parita a hranice jejího ověření: [Desktop parity](DESKTOP_PARITY.md).
- Instalace a obnova: [Installation](INSTALLATION.md) a [Installer recovery](INSTALLER_RECOVERY.md).

**Stav planneru k 4. prosinci 2026:** `plan_e2840d6c5f47` je projektový konsolidační plán; `task_audits` a `task_canonical_cleanup` zůstávají rozpracované. Planner API uvádí 45 plánů: 20 active, 11 completed, 6 archived, 8 draft. Další aktivní plány čekají na reconciliaci jejich úkolů, vlastníků, důkazů a lifecycle; tyto počty nenahrazují kontrolu akceptace. Candidate-bound CI, audit receipts, čistý clone, izolovaná instalace z wheelu, live runtime i cross-platform gates nejsou pro aktuální checkout ověřené. Tento datovaný stav není druhý backlog.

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
| Instalace a aktualizace | Čerstvá instalace a celý podporovaný migrační řetěz mají odpovídající schéma; rollback obnoví přesný původní obsah včetně vektorů. | sdist/wheel postavené, instalované a smoke ověřené na `9211bd9`; izolovaný runtime vrátil `/health` 200 a `/`, `/favicon.ico` 404. Migrační fixtures, integrita záloh a instalace se závislostmi zůstávají neověřené. |
| Desktop | Formuláře předávají současné kontrakty, události a stránkování jsou konzistentní; lifecycle používá sdílený Hub. | Rust testy, Clippy, build, skutečný bridge/HTTP průchod a nativní okno. |
| Diagnostika a soukromí | Běžné odpovědi nezpřístupní interní obsah; chyby a nedostupné backendy zůstanou pravdivé. | Projekční/transportní testy, offline testovací prostředí a ověření prostředí podřízených procesů. |
| Vydání | Povinné CI úlohy uspějí pro přesné výsledné SHA; artefakty vycházejí ze stejného zdroje. | GitHub Actions pro přesný výsledný commit na `masteru`. |

Úspěchy cílených sad se nesčítají: překrývají se. Diagnostický běh v měnícím se pracovním stromu slouží k hledání chyb; akceptace vyžaduje stabilní výsledný zdroj a jasně určenou revizi.

**Historické balíčkování k 7. prosinci 2026:** Kandidát `369deef11a3e81da6aa13173a7e31b713c718bf8` měl úspěšný sdist/wheel a izolovaný `/health` smoke; tento checkpoint je nahrazen přesnější revizí níže. Původní inventář zůstává v [desktop parity checkpointu](DESKTOP_PARITY.md#package-archive-inspection-2026-12-07).

**Balíčky a izolovaný runtime k 7. prosinci 2026:** Novější přesný zdroj `b9cbe042bfcbb99f4c68c5e5293357e7a0fd387a` je zaznamenán v [obnoveném package checkpointu](DESKTOP_PARITY.md#refreshed-package-and-runtime-checkpoint-2026-12-07). Sdist a wheel se nainstalovaly do izolovaných prostředí; wheel smoke pokryl HTTP a MCP stdio a skutečný dočasný supervisor vrátil `/health` 200, `/` a `/favicon.ico` 404. Testovací suites, závislostmi vybavená instalace sdistu, migrace, rollback, GUI, GPU, model a Laya zůstávají neověřené. Detailní starší inventář z `9211bd9` zůstává historickou evidencí.

**Git integrace k 7. prosinci 2026:** GitHub PR search pro otevřené pull requesty vrátil prázdný seznam. Předchozí `master` `2726ee4c` sloučil `codex/response-budget-profile-tests` merge commitem `92fbe08b`; tři připojené testové commity mají stejné soubory jako strom masteru, takže merge nezměnil obsah. Po ověření ancestry a absence aktivního worktree byly odstraněny remote refy `codex/response-budget-profile-tests` a `codex/desktop-native-navigation-guidance`. Zbývající remote heads `codex/adaptive-local-ai-hub`, `codex/local-master-polish-integration`, `codex/pr9-v4-snapshot` a `codex/response-budget-output` jsou předky masteru, ale jejich lokální worktrees jsou stále vycheckoutované; refs proto zůstávají zachované.

## Hranice, které nelze nahradit jednotkovým testem

Fyzická GPU inference, unload, OOM recovery a výkon závisejí na skutečném hardwaru, modelech a backendu. Simulovaná čerstvá VRAM v testu ověřuje rozhodnutí scheduleru, nikoli kapacitu cílového počítače. Stejně tak lokální Linux build nepotvrzuje interaktivní desktopové chování Windows a macOS.

Nasazení na konkrétní uživatelovu instalaci a migrace jejích skutečných dat vyžadují tento konkrétní vstupní stav. Reprezentativní historická schémata a fault injection ověřují implementaci a zachování dat, ale nejsou dokladem již provedeného uživatelského upgradu.

Relevance vyhledávání, kvalita modelového kritika, úspora tokenů a latence potřebují oddělený hodnoticí korpus a skutečná párová měření. Fine-tuning potřebuje autentická vhodná data, doložený původ a skutečný trénink. [Model training](MODEL_TRAINING.md) a [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) popisují jejich vlastní kontrakty; vytvořená infrastruktura není úspěšně provedený benchmark ani vytrénovaný model.

Živý Stop handoff a handshake jednotlivých IDE klientů musí být ověřený ve skutečném hostu. Generovaný konfigurační soubor a mock odpověď takový důkaz nenahrazují.

Každá z těchto hranic zůstává v aktuálním auditu výslovně označená podle získané evidence. Neuzavírá se změnou formulace na „hotovo“ a neobnovuje se kvůli ní stará implementace.


## Open acceptance boundaries consolidated from dated handoffs

These are acceptance gaps or externally limited checks, not an independent task board or proof that a source defect survives. Assign and close concrete current failures only through the supported planner. Do not create duplicate tasks, revive retired web UI, or repeat obsolete merge instructions.

- **Project intelligence and VEE:** verify semantic dependency coverage, bilingual business knowledge (grounded process/entity/rule/state/guard evidence and code/test relationships), freshness, impact and task context; validate human correction provenance, revision-bound waivers, conflict/remediation/reopen, and native workflow parity. Evaluate seeded-defect critic precision/recall, false positives, time and tokens against a matched baseline. Live Work Center authorization, bound session/task, steering, replay, stale-revision rejection and one-shot Stop handoff need real host evidence. PR #9 acceptance remains grounded in the [V4 specification](superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md) and [practical acceptance scenarios](superpowers/specs/2026-11-26-pr9-practical-business-acceptance.md), including separate clients/clones/worktrees, relocation, branch switches, stale/disjoint CAS, offline claims, privacy and recovery. Interactive process/graph history, semantic diff, cross-project relationships, documentation/onboarding, gap/what-if, licensed local import/OCR and curated multilingual evaluation are not assumed complete merely because their components exist.
- **Transport and operations:** verify current endpoint reliability from observed latency/errors; validate MCP/HTTP/SDK success/error/authentication parity, response budgets (including preservation of useful next actions), pagination and context/session isolation. Resolve actual planner/board discrepancies via supported API, never direct JSON edits. Diagnostic ZIP acceptance includes bounded size, encryption, redaction, offline import/analysis and one-time password display.
- **Installer and UI:** exercise clean package install, upgrade/recovery/rollback using disposable data and real supported hosts; verify accessibility, EN/CZ, narrow/wide layouts, empty/loading/error/stale states and current cold/warm latency through native UI/bridge/backend. Autostart and client handshake evidence must distinguish a generated config or mock from a real logon/runtime. Community onboarding must keep source/headless/native-build instructions distinct from the future signed Windows installer: public v5.1.4 has no uploaded `LocalAIHub-Setup.exe`. Close this release item only after the release owner confirms the required signing prerequisites and the exact signed artifact is attached to a verified stable release. The tag workflow requires `WINDOWS_SIGNING_CERTIFICATE_PFX` and `WINDOWS_SIGNING_CERTIFICATE_PASSWORD`; secret presence was not checked and remains a release-owner check.
- **Codex MCP process lifecycle:** commit `d4f27fa5` lets setup switch the managed plugin to loopback HTTP only after a successful supervisor handshake and verified plugin generation. Existing client conversion and process-count reduction remain unverified; the live configuration and clients were left untouched.
- **Planner MCP checkpoint:** source commit `1e03c208` added complete `plan_get` projection when it fits the requested envelope. On 2026-12-07, live `plan_list` found active plan `plan_e2840d6c5f47` at revision `8d9a0e60187d7e6e8d37b572ad8aea7178b425585d6bce349a14064166a854f`; exact `plan_board_view` query `task_audits` returned one in-progress item. `plan_get` with `response_profile=standard` returned all eight task contracts at revision `5e5032218b36b8d82f37a1fc4cad1a88a0b9b9b48a3ee96f766a2150a4ad7895`; `minimal` used a 4096-token envelope and correctly returned an incomplete-plan error. A supported `plan_update` refreshed this document's hash and the bounded source confirms it was applied, but its wrapper returned `success=false`, `mutation_applied=true`, `max_response_tokens too small`. Treat the plan mutation as applied; do not replay it. This response-contract inconsistency remains open. Current master WIP in `src/local_ai_hub/mcp_tools_coord.py` is uncommitted and not installed; recheck after source integration. These planner calls do not establish installed-runtime acceptance.
- **Model/router evidence:** qualify installed model identity and exact source revisions for each claimed tier/capability, bilingual retrieval on a gold set, FP4/Q4 only under matched provenance/conditions, actual GPU admission/inference/unload/OOM recovery and paired token/latency measurement. Laya shadow data needs consent, provenance, separation of human labels from model proposals, scope deletion and split-safe export. Do not infer qualification from configuration or synthetic data.
- **Authorization and release:** preserve current consent, scope, privacy, fencing, command and data boundaries. No unapproved downloads, training, inference, external provider APIs, live browser actions, client restart, real user data migration or GPU lease release; historical consent is not new permission. Run targeted local checks; reuse valid exact-revision results and expand checks when justified by the changed scope. Required CI checks and release provenance for the exact integrated candidate remain necessary. Mark externally unavailable evidence honestly as blocked/unverified.

### Signing prerequisite snapshot (2026-12-07)

The tagged Windows signing workflows reference GitHub secrets
`WINDOWS_SIGNING_CERTIFICATE_PFX` and
`WINDOWS_SIGNING_CERTIFICATE_PASSWORD`; macOS signing and notarization
reference `APPLE_SIGNING_CERTIFICATE_P12`,
`APPLE_SIGNING_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`,
`APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`. Workflow source also
requires Windows SDK `signtool.exe` and Apple signing/notarization tools.
Only secret names and workflow requirements were inspected; secret values and
availability were not inspected and remain **NOT VERIFIED**. Owner confirmation
and candidate-bound signing/notarization receipts remain required before any
signed release claim. `gh secret list` could not run because GitHub CLI has no
authenticated session; no secret values were accessed.

The obsolete November branch/worktree directives and December status inventory remain available at the exact revision where they were consolidated:
- [DASHBOARD_NEXT_DECISION.md](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/DASHBOARD_NEXT_DECISION.md)
- [VEE_REMAINING_WORK.md](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/VEE_REMAINING_WORK.md)
- [PR9_REMAINING_HANDOFF_2026-11-30.md](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/PR9_REMAINING_HANDOFF_2026-11-30.md)
- [2026-11-15-fifth-audit-agent-remaining.md](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/handoffs/2026-11-15-fifth-audit-agent-remaining.md)
- [REMAINING_WORK_2026-12-02.md](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/REMAINING_WORK_2026-12-02.md)
