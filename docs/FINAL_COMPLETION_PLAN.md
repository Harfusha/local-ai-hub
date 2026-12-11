# Dokončení Local AI Hub: aktuální stav a akceptace

Aktualizováno 11. prosince 2026. Tento rozcestník nahrazuje dlouhý souběh historických checklistů a výsledků z různých větví. **Není dalším task boardem ani prohlášením o připravenosti vydání.**

## Závazné zdroje stavu

- Práce a návaznosti: [kanonický plán `plan_e2840d6c5f47`](../.local-ai-hub/plans/plan_e2840d6c5f47.plan.json), především `task_audits`; změny se provádějí přes plan API.
- Nálezy, jejich dopad, opravy a výsledky ověření: [audit sjednoceného masteru](audits/2026-12-01-public-master-audit.md).
- Integrované změny a CI výsledné revize: [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13).
- Skutečná desktopová parita a hranice jejího ověření: [Desktop parity](DESKTOP_PARITY.md).
- Instalace a obnova: [Installation](INSTALLATION.md) a [Installer recovery](INSTALLER_RECOVERY.md).

## Dřívější kandidát: e0922ffe (11. prosince 2026)

Dokončovací změny byly sloučeny do lokálního `master` v merge commitu
`e0922ffe7d2edd2636093bfa21de2db6c5bfcd6f`. Cílené testy na tomto commitu
s `--test-result-cache` a dvěma workery skončily 119 úspěchy a třemi skipy
(symlinky nejsou dostupné). Tento výsledek nepokrývá celý projekt.

Dřívější celý Python běh skončil s 23 972 úspěchy, 173 skipy, 63 subtesty a
bez selhání; začal na `ee1389e1` a Python zdroj ani testy se během něj
nezměnily. Nejde o důkaz pro neměnné počáteční SHA. Následující celý běh
byl zastaven podle nového zadání po zobrazení jednoho selhání; jeho konkrétní
případ a příčina nejsou známy. Další testy jsou pouze cílené s cache.

Na předchozím kandidátu Rust prošel 767 testy (2 ignorované) a Clippy s
`-D warnings`. Tyto výsledky nejsou dokladem pro nový merge commit. Hosted CI,
nainstalovaný desktop, živé integrace, podepsané balíčky a release zůstávají
neověřené. Podrobnosti jsou v [handoffu](REMAINING_WORK.md).

## Pokračovací checkpoint: d32147a (11. prosince 2026)

Aktuální pracovní checkout je `master` na `d32147a44403626bfb95bf2ae577f3bfc3305a17`,
136 commitů před `origin/master`, s nezveřejněnými zdrojovými změnami a zachovaným
WIP. Změny zahrnují desktopovou přístupnost a lokalizaci, RAG/CI regrese,
fail-closed ONNX artefaktový guard a předávání cacheované VRAM. Pro tuto pracovní revizi zatím nejsou
cílené testy ani hosted CI ověřeny; statická kontrola Python AST, `rustfmt --check`
a `git diff --check` prošla. Poslední měření volné RAM bylo 0,25 GiB, proto testy
a build neběžely. Uživatel výslovně povolil jen cílené testy s cache, nikoli celé
testovací sady. Výsledek 119/3 výše patří pouze dřívějšímu kandidátu e0922ffe.
Živý runtime, instalace, signing ani release nejsou tímto checkpointem potvrzeny.

ONNX zůstává otevřené. Aktuální Python najde `sentence_transformers`, `optimum`
a `onnxruntime`, ale ne `optimum.onnxruntime`; projektový extra `local-nlp`
ONNX závislostí neinstaluje. `OnnxExportCache` zatím nemá produkční volající a
`Reranker._load_candidate` kvalifikovanou ONNX cestu záměrně odmítá, protože
neprokazuje, že runtime otevřel právě ověřený export. Další krok je zvolit
podporovaný runtime/provider, propojit přesný export s loaderem a dodat test
skutečného request payloadu; do té doby zůstává ONNX cesta fail-closed.
Nejbližší upstream dokumentace pro povolenou řadu Sentence Transformers 5.4–5.x
je [5.5.1 CrossEncoder ONNX guide](https://github.com/huggingface/sentence-transformers/blob/v5.5.1/docs/cross_encoder/usage/efficiency.rst).

Čerstvý `plan_board_view` ukazuje v kanonickém plánu 8 úloh: 1 dokončenou,
6 rozpracovaných a 1 blokovanou. Paginovaný `plan_list` vrátil 43 záznamů
(19 active, 11 completed, 5 archived, 8 draft). Úloha `task_inventory` má
starší checkpoint s 45 plány a stejnými 19 active; rozdíl dvou záznamů a
vlastníci zbývajících active plánů vyžadují reconciliaci.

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
- **Planner MCP checkpoint (2026-12-07):** Master is `cd1c7991d8169d804d132911405e982d625080f7`; `plan_list` returns active plan `plan_e2840d6c5f47` at revision `3155662420b73250adcd09c2e52014d9d13e6d8ef2c589686c678b75a0d5c110`. `plan_get` with `response_profile=standard` returns all eight task contracts; exact `plan_board_view` queries show `task_audits` and `task_ops_release` in progress. GitHub CLI is unauthenticated; read-only GitHub REST reports CI run `47842817715` pending and documentation run `47842817663` successful. Live Hub/runtime acceptance and required exact-SHA receipts remain unverified; no tests or builds were run in this pass.
- **Model/router evidence:** qualify installed model identity and exact source revisions for each claimed tier/capability, bilingual retrieval on a gold set, FP4/Q4 only under matched provenance/conditions, actual GPU admission/inference/unload/OOM recovery and paired token/latency measurement. Laya shadow data needs consent, provenance, separation of human labels from model proposals, scope deletion and split-safe export. Do not infer qualification from configuration or synthetic data.
- **Authorization and release:** preserve current consent, scope, privacy, fencing, command and data boundaries. No unapproved downloads, training, inference, external provider APIs, live browser actions, client restart, real user data migration or GPU lease release; historical consent is not new permission. Run targeted local checks; reuse valid exact-revision results and expand checks when justified by the changed scope. Required CI checks and release provenance for the exact integrated candidate remain necessary. Mark externally unavailable evidence honestly as blocked/unverified.

## Checkpoint: opravy endpointů a preprocessingu (2026-12-10)

Tento dodatek zachycuje otevřenou práci z aktuálního chatu. Stav úkolu a jeho akceptace zůstávají v aktivním [plánu `plan_3a1fdfc49ddf`](../.local-ai-hub/plans/plan_3a1fdfc49ddf.plan.json), úkol `task_endpoint_reliability_audit`; nejde o další task board.

### Ověřeno a změněno

- Běžný běh už nevyžaduje novou kvalifikaci přesného existujícího BGE pinu `Harfusha/local-ai-hub-bge-small-en-v1-5-code`, revize `7bdcdf89c776fadc557b189c42b754d89d7832d1`, SHA-256 `1498c33b81574971cbbd14fb29a6a4936db2a87729fb417744055ea33ea79851`. Kvalifikace zůstává pro nový či změněný modelový pin.
- V RAG databázi bylo 1 312 souborů s jazykem `NULL`. Přesný existující BGE pin nyní při nevyplněném jazyce použije výchozí `en`; explicitní jazyk se nemění.
- Aktuální konfigurace Hubu vrací běžnou dokumentovou embedding trasu pro tento BGE pin. Supervisor po restartu hlásil `running` a `hub_ready=true`.
- Cílené sady: **13 průchodů**. Capability/model matrix: 9; RAG/reindexace: 4. Full suite spuštěna nebyla.

### Zbývající práce

1. **Dokončit preprocessing a ověřit vektory.** Poslední odpověď `preprocess_resume` zařadila projekt do fronty (`queued`), nedoložila dokončení. Poslední detailní progress před frontou: `31.8%` celkem, RAG `371/2198` souborů (`16.9%`), 13 691 chunků a 7 nejistých čtení; existující index byl zachován. Ověřit jeden čerstvý výsledek po zpracování, vytvořené vektory, chyby a úplnost. Starší text `semantic embedding evidence is unavailable` je poslední chyba z neúspěšného pokusu; zatím není doloženo, že po opravě zmizela.
2. **Ověřit skutečnou inferenci embeddingů.** Běžná route je dostupná, ale po změně ještě nebyl doložen průchod reálným query i document embeddingem přes Hub a RAG index.
3. **Znovu projít desktopové stránky a chyby.** Dřívější kontrola zobrazila Home, Projects, Work, Knowledge, Models a Diagnostics; obrazovka Recent errors tehdy ukázala 0 záznamů. Settings nebylo ověřeno a stránky je třeba zkontrolovat po posledním restartu. Požadavek „stránky končí chybou“ není pro každou stránku reprodukován ani uzavřen.
4. **Dokončit endpoint audit.** Zdravotní kontrola Hubu byla úspěšná před poslední změnou; po ní supervisor hlásil připravený Hub. Chybí čerstvé ověření route-level chyb, telemetrie a MCP/HTTP chování pro konkrétní selhávající stránky.
5. **Prověřit prewarm a modelové role.** Po posledním startu log hlásil přesně `prewarm skipped: model route is unqualified or unavailable: qwen3.5:9b-q4_K_M`. Ověřit, zda je tento 9B model zamýšlený; porovnat s uživatelovou preferencí vlastních modelů 0.5B/1.5B/3B a FP4/Q4 a s aktuální instalací. Uživatel uvedl, že potřebné modely už stáhl opakovaně; před dalším stahováním nejprve ověřit místní instalaci.
6. **Uzavřít práci na přesné revizi.** Změny zdrojů a cílené testy jsou pouze v pracovním stromu; commit, úplné ověření ani dokončení aktivního plánu neproběhly. Pracovní strom má mnoho nesouvisejících změn a předem staged `tests/test_preprocess_draft_cascade.py`; nepoužívat hromadné stage, reset ani cleanup.

### Pokračovací postup

Navázat aktivním plánem výše. Nevyžadovat tréninkový důkaz pro běžný běh nezměněného modelu. Použít cílené testy; nechat frontu preprocessingu doběhnout a ověřit čerstvý výsledek. Potom opakovat stránkový/endpoint průchod a ponechat nevysvětlené chyby jako otevřené, dokud nebudou reprodukovány a opraveny. Zachovat všechny existující změny pracovního stromu.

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


## Steering: completion resumption (10 December 2026)

The user resumed the completion goal and explicitly authorized local implementation, commits and ordinary fast-forward pushes to `origin/master`, installation/configuration, and Hub restart when required. Work only in the existing `C:\Users\Adam\.local-ai-hub` checkout on `master`; do not create branches, worktrees, stashes, or PRs. Run only targeted tests with pytest cache; do not run local full suites. Preserve user data, unrelated WIP, and rollback paths; never bypass hooks or publish generated artifacts. Do not put test data in an operator state directory. Restart only after the candidate passes its required gates and the rollback path is ready.

Scope: resolve still-valid findings in the canonical plans, audits, documentation, and handoffs; repair current CI failures and confirmed regressions; complete the requested native desktop UI/UX and Czech and English copy improvements; and verify remaining integration and operational goals against the actual candidate. Keep legacy runtime behavior out of scope except the approved one-time update migration.

Acceptance: (1) trace each in-scope finding to an implementation or a concrete, evidence-backed external blocker and keep canonical task state synchronized through the supported planner API; (2) targeted local regressions pass with the normal cache and bounded workers; local full suites are prohibited; candidate-bound hosted CI must pass; (3) desktop behavior, accessibility, and both language variants meet the existing parity contract with candidate-matched evidence; (4) installation, live runtime, MCP clients, model functions, signing, release, and native tray gates are reported separately and never inferred from static or synthetic evidence; (5) preserve source-only repository hygiene, exact reviewable candidate identity, and a working rollback path. Do not claim completion while required evidence or external gates remain outstanding. If a hardware or external gate cannot be cleared locally, report the exact evidence and resolution condition.

## Pause handoff: current master and remaining work (11 December 2026)

User explicitly requested that existing branch/worktree work be committed and merged into master, then remaining work be recorded here before stopping. No new branch, worktree, stash, PR, push, reset, ref deletion, or unverified artifact cleanup was performed.

### Integration completed

- Local master now contains `f82bc71f169f6ae90b6c71395fcc2a73cf5a18d1` (`WIP: checkpoint tray lifecycle and desktop labels`). It commits the 12 pre-existing files: canonical plan state, tray/window lifecycle, native desktop labels and filters, tests, and `DESKTOP_PARITY.md`.
- Inventory before the commit found 28 local branches including master; all 27 other branch tips were already ancestors of master. It found 22 worktrees including root; all 21 other worktrees were clean. Five cached remote refs were also ancestors of local master. There were no outstanding branch commits to merge. Existing refs and worktrees remain preserved.
- **Correction after user review (11 December):** that inventory omitted `refs/codex/snapshots`. Sixteen snapshot commits remain outside `master` (15 distinct trees; `992a5c81` and `2939d861` share a tree). They are archive snapshots, not checked-out branches or dirty registered worktrees. They contain superseded source, generated test state, old plan/task state, personal `.codex/hooks.json`, and candidate code/tests. Do not blanket-merge or delete these refs. Review each unique source/test change against current contracts, then port only still-needed changes to `master` with focused cached tests. Rejected for integration: persistent transcript writes (conflict with in-memory-only privacy contract), dynamic knowledge directories (conflict with current store validation), unsupported LLM knowledge-answer tests without the feature, retired web-dashboard/API tests, personal hooks, generated `MagicMock`/evaluation state, plan/task JSON, generated coverage/release manifests, and `direct-loader-probe.obj`.
- **Portable source digest remains open.** A new targeted fixture with real LF bytes in the original checkout and CRLF bytes in a non-Git clone failed as expected: `python -m pytest -q -n 0 tests/test_portable_source_locator.py -k normalizes_checkout_line_endings`; result: 1 failed, 9 deselected (`stale` instead of `matching_file`). Current schema v1 stores a raw byte digest in project knowledge; snapshot code changes that digest's meaning to normalized UTF-8 without a schema bump. Do not port that change as-is: it could make existing v1 records stale or unsafe to reinterpret. Specify a versioned digest and explicit migration/consumer policy first. The temporary failing fixture was removed; repository tests were not left red. Current `master` still has the Git-index LF/CRLF fallback.
- **Archived incident-migration tests are stale against current APIs.** Import was adapted from the archived `local_ai_hub.agent_state_migration` path to current `tools.agent_state_migration`; all four archived tests still failed. They assumed private incident data could be published during capture, an obsolete pagination key (`next_after_record_id`), conflict blocking by shared signature, and removed `MemoryStore(repository_config=...)`. The current focused migration suite passed: `python -m pytest -q -n 0 tests/test_agent_state_migration_records.py`; result: 36 passed. The archived test file was removed from the working tree; snapshot ref remains intact. Do not port its old expectations without reconciling current privacy and migration contracts.
- Local master was 182 commits ahead of `origin/master` before this checkpoint. Its history remains blocked from safe publication by previously detected downloaded/generated large blobs and the installed pre-push guard. Do not push this history. The source checkpoint is not publication or release evidence.
- Root WIP was the only dirty worktree. No downloaded or generated artifact was staged. The repository pre-commit staged-hygiene hook passed. The second commit for this handoff will contain only this document.

### Current source and test evidence

- The checkpoint adds a persistent tray-unavailable warning and explicit desktop Exit action, preserves draft confirmation, keeps a tray icon usable when its status worker cannot start, refreshes tray language, relocalizes late worker snapshots, and retains bounded preprocessing source data for locale refresh. It also improves bilingual selected/menu labels and Active requests paging/follow behavior. Source claims and unverified native behavior are distinguished in [DESKTOP_PARITY.md](DESKTOP_PARITY.md).
- `rustfmt --check --edition 2021 --config skip_children=true` passed for all ten changed Rust files. `git diff --check` passed before the source commit. The pre-existing focused Python batch totaled 20 passes across deterministic FTS cleanup, idle maintenance, cascading dead-project cleanup, selected RAG publication/locking/pruning tests, and three code-index maintenance regressions.
- Thirty-eight focused Rust `tray_` tests had passed with Cargo cache and one job **before** the final late-snapshot locale and bounded-payload-retention edits. A later one-job Cargo run on the current working tree compiled the desktop test binary and passed `window::event_follow_tests::active_request_page_one_click_does_not_duplicate_due_follow` (1 passed, 797 filtered out). This does not verify the latest tray changes. Cargo emitted three deprecation warnings for `egui::Id::new`. Free RAM fell from 4.39 GiB before compilation to 1.72 GiB after; defer further Cargo runs until memory recovers.
- Commit `43c46616` fixes the accepted `medium` project model profile and adds adapter regressions for profile remapping and explicit model override precedence. Targeted cached checks passed: 1 medium-profile test and 2 explicit-override cases. ONNX export-cache and reranker artifact-binding checks passed 25 tests; 4 symlink cases skipped because Windows does not permit symlink creation in the test environment.
- Full suites were not run. Exact-candidate hosted CI has not run for `f82bc71f`.

### Remaining work, in order

1. **Compile and test committed desktop changes.** When host memory permits, run only targeted Cargo tests with the existing Cargo cache and one build job; include tray startup/worker/late-locale-snapshot tests and affected Active requests, task, model and activity accessibility tests. Fix compile or behavior failures, then rerun the narrow affected set. Do not run full suites under current user instruction.
2. **Verify native Windows behavior.** With an approved, safely built candidate, verify X hides to tray without terminating the process; tray activation restores the same PID; minimize stays distinct from close; start-in-tray works and tray startup failure reveals the window; warning and explicit Exit remain accessible/localized; Exit preserves draft confirmation; language changes update tray menu, tooltip and subsequent snapshots. Installed-window acceptance was not revalidated.
3. **Model-profile adapter regression completed on 11 December.** `medium` now maps the default general model to its medium-profile model. Configured and request-selected model overrides remain unchanged. Commit `43c46616`; targeted cached tests passed.
4. **Reconcile plans and handoffs through the supported planner API.** Earlier agent inventory reported 19 active plans, 83 task rows, and roughly 37–38 open/in-progress/blocked rows, with overlap, stale entries and a zero-task plan. These are reported counts, not a fresh deduplicated total. Current bounded `plan_list` calls returned one plan per page; `session_briefing` and `plan_board_view` responses hit the response budget. Re-query with small pages and exact task IDs; map overlapping criteria, owners, evidence, obsolete PR9 branch instructions, and true blockers into existing canonical tasks. Preserve plan history; do not edit plan JSON by hand or create duplicate plans.
5. **Resolve remaining candidate and operational gates.** Review precise historical CI failures against current source, then obtain checks bound to an exact clean, publishable candidate. Preserve the contaminated-history pre-push guard. Continue install, signing, release, model and live integration gates only with their required evidence and operator state. Root Hub readiness worked during this session; repeated agent-session `Transport closed` remains unexplained. Do not restart the live runtime or terminate processes based on that message alone.
6. **Finish snapshot triage.** Design the versioned portable digest and migration/consumer policy; check remaining unique tests against current implementations; port only demonstrated gaps. Then update this handoff and canonical plan through supported APIs. Snapshot refs stay preserved as recovery evidence.

### Resume rules

Continue on existing `master` only. Preserve all branch/worktree refs and WIP. User allows targeted tests only, with pytest cache; no full suites. Check free RAM before Rust compilation and use one worker/job while under 6 GiB. Keep runtime/native acceptance, focused source tests, hosted CI and publication as separate evidence. Update this existing canonical plan through supported plan APIs after establishing current revision and ownership. Goal remains incomplete; this checkpoint is a pause handoff, not acceptance.

## Continuation checkpoint: published master 205ab29f (11 December 2026)

- Work remained in the existing `C:\Users\Adam\.local-ai-hub` checkout on `master`; no new checkout, branch, stash or PR was created. Commit `205ab29f` was pushed to `origin/master` by a normal fast-forward from `e280db15`; `git ls-remote` confirmed both refs at `205ab29f2eb72487cd5615a5a436b270ff74be4e`. The existing pre-push history guard was not bypassed.
- `src/local_ai_hub/gpu_monitor.py` now preserves unknown battery state when a platform power probe fails or returns malformed macOS output. The three synthetic platform-failure regressions passed with the normal pytest cache: `python -m pytest -q -n 0 tests/test_resource_backpressure.py -k system_power_status_probe_failure_preserves_unknown` → 3 passed, 65 deselected. A separate malformed-macOS-stdout regression also passed (1 test); that follow-up is not yet CI-bound. The broader battery policy was already represented in current master; no stale branch snapshot was merged.
- The bounded-deadline/cold-start branch’s relevant deadline-to-timeout behavior and live-supervisor start-lock regressions are present in current master. Its remaining file differences would remove current async-job inventory authorization and plan-board pagination, change the work exploration budget, and regress newer master content; no whole-branch merge was performed. The adaptive-local-ai-hub battery snapshot is likewise superseded by current master’s policy; only the additional power-probe failure hardening was carried forward.
- Current hosted status at the time of this checkpoint: CI #1769 for `205ab29f` is pending behind serialized CI #1766; Documentation #423 is running. A follow-up test candidate may supersede #1769; earlier CI runs are not evidence for that newer SHA. See the [GitHub Actions run list for 205ab29f](https://github.com/Harfusha/local-ai-hub/actions?query=commit%3A205ab29f).
- Free physical RAM measured 2.26 GiB after the focused Python check. Do not start a Rust build/test or other heavy workload until the existing resource gate is met. Prior focused evidence remains: 37 accelerator Python tests, five tray/refresh Rust tests, `cargo fmt --check`, and `python -m pyflakes src tools` passed on earlier candidate-bound source; they do not prove this candidate’s CI or live behavior.
- Still open: exact-candidate CI; remaining unique archive/snapshot source triage; candidate-bound focused Rust UI/staging checks when RAM permits; installation/configuration and live Hub/MCP/model workflows; native Windows close-to-tray, same-process restore, minimize and explicit-exit acceptance. These remain unverified until directly evidenced. Continue in the canonical plans through the supported planner API and keep their revisions aligned with the next source checkpoint.

## Continuation checkpoint: release asset baseline anchoring (11 December 2026)

- Continued on the existing `master` checkout from parent `a545136b`; commit `a9056cfc` was pushed to `origin/master` by normal fast-forward. `git rev-parse HEAD` and `git ls-remote origin refs/heads/master` both returned `a9056cfca57fd43ebc66ba6201802ebca23b8ccf`. No branch, worktree, stash, PR, reset or ref deletion was used. The existing snapshot `fd7cc505` was reviewed selectively. Its release-asset ownership anchor was not present in current master and could not be merged as a whole because that snapshot also contains stale, conflicting source and tests.
- Verified updates now bind `.local-ai-hub-release-assets.json` to `.local-ai-hub-install-ownership.json`. The transaction verifies an existing anchor before staging, records the new anchor with the sidecar in the same rollback-capable swap, checks the ownership marker for concurrent changes, and preserves the anchor when setup rewrites the ownership manifest. Existing unanchored sidecars can transition on their first verified update; anchored mismatches fail before replacing installed payload.
- Targeted evidence on Windows/Python 3.13: `python -m pytest -q -n 0 tests/unit/test_update_transaction.py tests/test_installer_recovery.py` → 75 passed, 3 skipped because Windows symlink creation is unavailable. `python -m pyflakes tools/install_ownership.py tools/update_transaction.py tests/unit/test_update_transaction.py` and `git diff --check` passed. No full suite or Rust build was run.
- Hosted CI for parent `a545136b` was still pending (run 48871169241); its Documentation workflow passed (run 48871169355). Immediately after publishing `a9056cfc`, `gh run list --commit a9056cfc` had not yet registered any runs; candidate-bound hosted results remain pending.
- Free RAM measured 2.56 GiB. Keep Rust/native builds deferred until the existing 4 GiB gate is met. Exact-candidate CI, remaining snapshot triage, publication of this verified source change, installation/configuration, live Hub/MCP/model checks, and native Windows tray acceptance remain open and must be verified separately.
