<!-- historical-document -->

# Dokončení Local AI Hub: historické checkpointy a akceptace

Historický snapshot z 11. prosince 2026. Zachovává tehdejší revize, testy a
otevřené hranice; novější změny a stav integrace nepopisuje. **Není aktuálním
stavovým přehledem, task boardem ani prohlášením o připravenosti vydání.**

## Závazné zdroje stavu

- Práce a návaznosti: [kanonický plán `plan_e2840d6c5f47`](../.local-ai-hub/plans/plan_e2840d6c5f47.plan.json), především `task_audits`; změny se provádějí přes plan API.
- Aktuální nálezy a hranice ověření jsou v [repo-wide E2E auditu](REPO_WIDE_END_TO_END_AUDIT_2026-12-16.md). Vazby na zdrojové úkoly obsahuje [reconciliace plánů](PLAN_TASK_RECONCILIATION_2026-12-16.md). Datované výsledky níže platí pro uvedené revize.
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

ONNX reranker zdrojově používá `OnnxExportCache`: exportuje jen z již
nainstalovaného lokálního snapshotu, z cache načítá konkrétní `model.onnx` přes
`file_name` a po načtení ověří, že soubor zůstal shodný. Cache identity zahrnuje
provider, runtime a verzi Optimum; stahování modelů se tím nezapíná. Syntetické
testy cache a loaderu prošly, skutečný CrossEncoder export ani scoring request
na lokálních vahách ale nebyl proveden. Projektový extra `local-nlp` sám ONNX
runtime nezajišťuje; provider se použije pouze tehdy, když ho prostředí
skutečně nabízí. Hranici ověřuje [CrossEncoder ONNX guide 5.5.1](https://github.com/huggingface/sentence-transformers/blob/v5.5.1/docs/cross_encoder/usage/efficiency.rst).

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

The user resumed the completion goal and explicitly authorized local implementation, commits and ordinary fast-forward pushes to `origin/master`, installation/configuration, and Hub restart when required. Work only in the existing repository checkout on `master`; do not create branches, worktrees, stashes, or PRs. Run only targeted tests with pytest cache; do not run local full suites. Preserve user data, unrelated WIP, and rollback paths; never bypass hooks or publish generated artifacts. Do not put test data in an operator state directory. Restart only after the candidate passes its required gates and the rollback path is ready.

Scope: resolve still-valid findings in the canonical plans, audits, documentation, and handoffs; repair current CI failures and confirmed regressions; complete the requested native desktop UI/UX and Czech and English copy improvements; and verify remaining integration and operational goals against the actual candidate. Keep legacy runtime behavior out of scope except the approved one-time update migration.

Acceptance: (1) trace each in-scope finding to an implementation or a concrete, evidence-backed external blocker and keep canonical task state synchronized through the supported planner API; (2) targeted local regressions pass with the normal cache and bounded workers; local full suites are prohibited; record focused local evidence for the candidate. Hosted CI may add evidence when available, but private GitHub Actions quota is not a blocker; (3) desktop behavior, accessibility, and both language variants meet the existing parity contract with candidate-matched evidence; (4) installation, live runtime, MCP clients, model functions, signing, release, and native tray gates are reported separately and never inferred from static or synthetic evidence; (5) preserve source-only repository hygiene, exact reviewable candidate identity, and a working rollback path. Do not claim completion while required evidence or external gates remain outstanding. If a hardware or external gate cannot be cleared locally, report the exact evidence and resolution condition.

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

- Work remained in the existing repository checkout on `master`; no new checkout, branch, stash or PR was created. Commit `205ab29f` was pushed to `origin/master` by a normal fast-forward from `e280db15`; `git ls-remote` confirmed both refs at `205ab29f2eb72487cd5615a5a436b270ff74be4e`. The existing pre-push history guard was not bypassed.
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

## Opravy instalovaného masteru, 16. 12. 2026

- Supervisor nastavuje PYTHONPATH na instalovaný master. Opravy byly proto provedeny přímo v jeho zdrojích při zachování ostatních změn. Služba byla restartována po pozastavení plánování a ověření volné GPU rezervace. Plánování bylo obnoveno.
- Cílené testy asistence a review prošly 59/59, následné testy review 44/44. Další cílený běh 39/39 pokryl transport, rozpočet a diagnostiku embeddingu.
- Živá klasifikace `req_96f535b85672`, sumarizace `req_01d1cd278f81` a extrakce `req_8c2d2fd7f471` provedly každá jeden fyzický hovor. Extrakce vrátila hodnotu 503 se zdrojovým úryvkem. Sumarizace obsahovala chybný text `un503`, její věcná kvalita není ověřena.
- Review `req_0bed08a44645` provedlo jeden fyzický hovor a prošlo strukturální kontrolou citace. Model nesprávně označil aritmetickou chybu za syntaktickou. Strukturální přijetí nepotvrzuje správnost nálezu.
- Po obnovení plánování ukázala read-only kontrola preprocess databáze 65 existujících kořenů, 27 complete, 29 waiting, 8 queued a 1 running, žádný error. Dokončení všech indexů zůstává neověřené.
- Instalace desktopového balíčku neproběhla. Instalátor vyžaduje čistý commit a pracovní checkout obsahuje cizí rozpracované změny. Windows dříve odmítl ovládání desktopu chybou 0x80070005. Zálohy ani kopie nebyly vytvořeny.

- Po restartu s podporou explicitního konfigurovaného reasoning modelu v assist prošel cílený test 17/17. Živá sumarizace `req_2ae299c56f63` s `mimo-v2.6:9b-q4_K_M` správně shrnula oba zdrojové úryvky jedním fyzickým hovorem. Předchozí výsledek menšího modelu obsahoval chybu.
- Read-only `quick_check(1)` databází preprocess, rag a recovery vrátil `ok`. HKCU autostart supervisoru zůstal registrován. Instalace desktopového balíčku stále neproběhla.

- Desktop `bin/desktop/8.2.1/local-ai-hub-desktop.exe` má otevřené okno. Přístupnost zobrazila Overview, Hub online, profil high a diagnostiku `accelerators: probe_timeout`. Kliknutí i Raise selhaly na Windows `GetCursorPos` / `0x80070005`. Navigace a další desktopové operace zůstávají neověřené. Spuštění druhé instance skončilo při již běžící instanci.

- RAG dotaz na instalovaný master `req_2c7d82dfa9e2` skončil na deadline při opětovném ověření trasy. Index byl stale kvůli verzi chunkeru. Žádné výsledky nevrátil.
- RAG dotaz na malý dokončený plugin `req_99da9fa2d942` nebyl odeslán kvůli chybě recovery journalu. Přidána zdrojová diagnostika typu výjimky a SQLite kódu bez payloadu. Zatím nenačtena do služby.
- Před plánovaným restartem byla zjištěna aktivní rezervace embeddingu a blokující kapacitní lease. Restart byl vynechán a plánování ihned obnoveno. Rezervace nebyla uvolněna.

- Recovery journal inventory uspělo a hlásilo 210539 záznamů. Cílené testy recovery kontraktu a schématu prošly 26/26. Příčina předchozí chyby claimu zatím neznámá.
- Expirovaná GPU rezervace `98628715316b4ceeadc94b94b590cd55` má chybějící PID 59744, ale existuje jeho osiřelý proces 21808. Blokující kapacitní lease `b60ce97172a3476eba55b828a3f64bc3` zůstává. Uvolnění vyžaduje souhlas a ověření vlastníků. Žádné uvolnění ani restart neproběhly.

- Po restartu a obnovení plánování uspěl RAG dotaz `req_95be8761d5c4` při dočasně pozastaveném preprocessingu. `fully_indexed=true`, `reranked=true`, `reranker=OK`, bez fallbacku. Plánování bylo poté obnoveno. Při souběhu s indexací vracel stejný mechanismus `gpu_reserved` a použil heuristiku.
- Diagnostika recovery journalu byla načtena při restartu. Cílené recovery testy prošly 27/27 a reranker testy 20/20.

- Desktopové Python kontrakty prošly 476/476. Rust `views::home` odhalil příliš vysoký řádek metrik při 390 px v češtině. Opraveno měření šířky a kompaktní zobrazení hodnot. Následný Rust běh prošel 101/101. Jde o zdrojový test, instalovaný executable tuto opravu zatím neobsahuje.

- Nový release desktop byl skutečně přeložen příkazem `cargo rustc --release --locked --offline --manifest-path desktop/Cargo.toml -j 1 --bin local-ai-hub-desktop -- -C opt-level=2` (4 min 07 s). Běžný build chybně považoval starý výstup za aktuální. Spuštěný kandidát z `desktop/target/release` zobrazil Hub online, 65 projektů a zapnutou indexaci, inventář 18 modelových rodin a obnovovací žurnál s 50 záznamy. Po přechodném výpadku služby se žurnál po obnovení načetl. Kandidát dosud není nainstalovaný v `bin/desktop`.
- Po dalším restartu služby odmítla klasifikace `req_81e8886f36eb` fyzický hovor s `gpu_capacity_unknown`. Pozůstalá interní rezervace uváděla již neběžícího správce PID 42580, generace `1c8ef04ffcc64e71b5893633ff62362e`. Rezervace nebyla ručně odstraněna. Uvolnění vyžaduje souhlas a ověření vlastníka a související práce. Read-only stav indexace v tomto okamžiku uváděl 35 complete, 8 queued, 1 running a 22 waiting z 66 projektů.

### Instalovaný desktop a ověření, 16. 12. 2026

- Core kontrakty: 149/149 cílených testů prošlo. Doplněna volba instalátoru `--consume-built-binary` pro přesun ověřeného místního sestavení na existující cestu desktopu. Volba nezasahuje do nastavení, launcheru ani autostartu. Testy instalátoru 34/34 prošly.
- Sestavení bylo přesunuto bez kopie do `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. SHA-256 zdroje před přesunem a cíle po přesunu souhlasil. Původní binární soubor byl nahrazen bez zálohy podle pokynu uživatele. Instalovaný desktop byl spuštěn přes `hubctl.py desktop`.
- Instalovaný desktop zobrazil Hub online, zapnutou indexaci 66 projektů a 50 položek obnovovacího žurnálu. Filtr tras přijal `req_c86854440726` a načetl jeden záznam. Živá extrakce použila jeden fyzický hovor `qwen2.5-coder:3b` a vrátila hodnotu 503 se zdrojovým úryvkem. Jde o MCP vyvolání a následné zobrazení stopy v desktopu.
- Rezervace generace `1c8ef04ffcc64e71b5893633ff62362e` mezitím zmizela. Audit obsahuje její uvolnění jiným aktérem bez kapacitních leases. Tento běh ji neuvolňoval. HKCU autostart supervisoru zůstal registrován a služba byla online.
- Indexace při poslední kontrole pokračovala, 38 z 66 projektů bylo complete. Dvanáct čekalo na GPU rezervaci. Úplná indexace a skutečná obnova obsahu uživatelských dat zatím ověřeny nebyly.

### Oddělení základní indexace a obohacení

- Základní fáze files nyní ukládá deterministické karty. Existující fronta file_card_enrichment nadále obohacuje dokončené projekty pomocí modelu. Nastavení modelů a limity zůstaly zachovány. Cílené testy 7/7 prošly. Služba byla řízeně restartována a hlásí online.
- Po restartu se počet chybějících karet u vybraných běžících projektů snížil. Čtyři projekty s chybou zrušeného RAG běhu byly přes podporované preprocess volání zařazeny do fronty. Poslední inventura uvádí 45/65 complete, 3 queued, 6 running a 11 waiting, bez status error. Úplná indexace zůstává neověřená.
- Cílený test recovery při selhání stat prošel 24/24. Health readiness při OSError nyní vrací false.

### Stav 18. 12. 2026

- Modelový worker nyní při spuštění omezuje OpenBLAS/OMP/MKL/NumExpr na nejvýše čtyři vlákna, aby souběžné procesy nepřekračovaly paměť. Cílené testy modelového workeru, projektových karet a indexace prošly 49/49.
- Před změnou selhalo pět RAG projektů s chybou alokace OpenBLAS. Dva zbývající projekty byly vráceny do fronty. Jeden nový test klasifikace skončil neznámým výsledkem GPU požadavku. Rezervace zůstala zachována podle pravidel recovery.
- Registrace nových worktree zvýšily inventář na 91 projektů. V posledním čtení databáze bylo 49 complete, 8 queued, 1 running a 33 waiting; žádný status error. Dvacet pět čekalo na inventory. Úplná indexace zatím neověřena.
- Služba online. Autostart HKCU míří na supervisor instalace. Instalovaný desktop je na očekávané cestě a proces jej spouští.

### Stav pokračování, 18. 12. 2026

- Aktuální read-only inventory databáze ukazuje 49/91 complete, 7 queued, 2 running, 33 waiting a žádný projekt error. Dvacet pět nově objevených Scan2Cad worktree čeká na parent root `C:\Ostatní\Scan2Cad`, který má být před jejich seedováním hotový. Podporovaný preprocess přehled parentu uvádí queued, code_index, 5 %, aktualizováno před méně než sekundou. Indexace tedy pokračuje.
- GPU fence generace `91c5df2252b44862a4696f8919940bff` zůstává expired, ale blokuje ji kapacitní lease scheduler-job:9 o velikosti 4 GiB. Nic neuvolněno. Nový klasifikační požadavek `req_515376706ed8` skončil GPU outcome unknown; nebyl opakován. Služba zůstává online.

- Pokračování 18. 12.: read-only stav zůstává 49/91 complete, 7 queued, 1 running, 34 waiting, bez error. Parent C:\Ostatní\Scan2Cad je nyní waiting/code_index. Instalovaný desktopový proces PID 94948 běží z bin/desktop/8.2.1, Responding=True. CUA launch/read odmítl Windows GetCursorPos Access denied (0x80070005), proto aktuální UI interakce není ověřena.


### Aktuální pokračování, 18. 12. 2026

- Read-only SQLite snapshot: 91 registrovaných preprocess rootů; 49 complete, 5 queued, 4 running, 33 waiting, 0 error. Z 33 čekajících je 25 Scan2Cad worktree ve fázi inventory. Stav je průběžný, nejde o dokončení celé fronty.
- `local_ai_rag(action="list")`: 29 pracovních prostorů, 26 registrovaných a 3 neregistrované validační/docset záznamy. Existující chunky potvrzují uložený obsah, ne jeho aktuálnost.
- `preprocess_status` pro master root uvádí 3434/3448 RAG souborů (99,6 % fáze), 3177 RAG-indexovaných souborů, `code_index_files=0` a celkový postup 64,8 %. Root zůstává ve fázi RAG.
- Živý Hub: 8.2.1 online, Ollama online, profil `high`, modelová trasa `qwen2.5-coder:3b`; `gpu_admission_state=outcome_unknown`. GPU generace `91c5df2252b44862a4696f8919940bff` je expired, kapacitní lease `scheduler-job:9` stále blokuje 4 GiB. Nic neuvolněno a neznámý modelový požadavek nebyl opakován.
- Běžící instalovaný desktop je z `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. Accessibility tree skutečně načetl Overview a `Hub online`; UI hlásilo 0 aktivních požadavků, 0 běžících/čekajících úloh, žádný načtený model a žádnou telemetrii současné relace. Kliknutí i klávesová navigace selhaly na `GetCursorPos failed: Access is denied. (0x80070005)`. Aktuální desktopové ovládání tedy není end-to-end ověřeno.
- Historická živá extrakce a stopa jsou doloženy výše. Nový AI požadavek nyní nebyl bezpečně ověřen kvůli nevyřešenému GPU fence. Úplná indexace, obnovení dat v aplikaci a aktuální reálná AI trasa zůstávají otevřené.

- Další aktuální kontrola: preprocess databáze stále obsahuje 91 projektů: 49 complete, 7 queued, 2 running, 33 waiting; bez error. `C:\Ostatní\Scan2Cad` běží ve fázi `code_index`. Instalovaný desktop PID 94948 běží z očekávané binární cesty; HKCU `LocalAIHubSupervisor` ukazuje na existující `tools/service_entry.py`. `python tools/service.py status`: Hub i Ollama online, supervisor běží, žádné restarty.
- Zdrojové manifesty nyní rozlišují kvalitu modelu od proveditelnosti hostitele a funkčního zapnutí. Aktuální live capabilities hlásí `available=true`, `operational_state=available`, `state=grey`; UI část ale při posledním otevření nehlásila načtený model ani telemetrii současné relace. Kvalitativní indikátor proto nelze zaměnit za důkaz konkrétní inference.
- Koordinační plán `plan_3a1fdfc49ddf` / `task_endpoint_reliability_audit` zůstává `in_progress`; blokace explicitně vyžaduje vyřešit GPU fence u vlastníka před opakováním Vision/inference. Čeká se na rozhodnutí operátora o lease `4d4dd2b531d64bb599f03ddc425bf98d`; dokud není ověřen běžící vlastník/úloha a souhlas, fence zůstává nedotčen.

- Ověřený 30s průběh živých indexačních procesů: `C:\Ostatní\WoodTycoon` dokončil běžící fázi `code_index` a přešel do `queued`; master root obnovil RAG práci. Snapshot se změnil z 49 complete / 7 queued / 2 running / 33 waiting na 49 / 8 / 1 / 33; všechny změny bez status error. Procesy Hub workeru a instalovaného desktopu zůstaly živé. Jde o skutečný posun, ne úplné dokončení fronty.

- Nový read-only snapshot po dalším 30s pozorování: master root zůstává aktivní ve fázi RAG (`updated_at` se změnil), WoodTycoon aktivní v `code_index`; procesy workeru i desktopu jsou živé. Počty 49 complete / 7 queued / 2 running / 33 waiting se mezi dvěma kontrolami změnily a vrátily, bez status error. RAG `project_file_owners` obsahuje 3177 souborů pro master workspace; `rag_documents` je tabulka jiné funkce (ingest), proto není zdrojem počtu RAG souborů.

- GPU fence follow-up: read-only `async_jobs.sqlite3` shows 222 jobs in `outcome_unknown`, no `running`/`queued` job, and no row whose job ID, trace ID, or task ID equals `9`. Thus lease owner `scheduler-job:9` cannot be linked to a known async job; absence of a match does not prove scheduler owner has stopped. Reservation remains untouched pending explicit operator decision and authoritative owner proof.

- Nový fyzický test inference `req_7a38dfeac7f4`: Hub přijal lokální route `assist/classify`, model `qwen2.5-coder:3b`, 1 fyzický modelový call, 0 retry, 17 výstupních tokenů. Výsledek byl odmítnut validátorem `assist_unverified_output`, důvod `invalid_source_spans`; nejde o passing trasu. Ověření pak našlo novou aktivní GPU rezervaci rerankeru generace `50f67f90df424461a128211ecf20f4bc`, bez capacity lease. Další inference se nespouštěla, aby se nesoutěžilo s aktivním rerankerem.

- Opravený živý test klasifikace `req_1f37df38a054` prošel: vstup `ERROR: disk full.`, štítky `ERROR/INFO`, model `qwen2.5-coder:3b`; výstup `label=ERROR`, zdrojový úryvek `ERROR`. Hub hlásil `complete=true`, `success=true`, jeden fyzický call, 0 retry; lokální telemetry zaznamenala úspěšný inference event (3,66 s). První neúspěšný pokus byl chybný testovací vstup bez citovatelného úryvku, ne potvrzená vada validátoru. Po ověřené trase GPU fence opět `free`, bez blokujících leases. Preprocess zůstává aktivní; master root stále 3434/3448 RAG souborů a 0 code-index souborů v tomto stavu.

### Pokračování, 23. 12. 2026

- Ověření jedné nové extrakční trasy odloženo, protože v okamžiku kontroly byla GPU rezervace aktivní pro `hub-scheduler:98784`; inference si nekonkurovala s indexací.
- Živá klasifikace s výstupem již ověřena výše (`ERROR`, citace `ERROR`). Následný detailní profil zpřístupnil validační výstup `req_1f37df38a054`, model `qwen2.5-coder:3b`, `complete=true`, jeden fyzický call, 0 retry; lokální telemetry zaznamenala úspěch a 3,66 s.
- Indexační fronta v aktuálním snapshotu: 48 complete, 6 queued, 3 running, 34 waiting. Master root aktivně zpracovává RAG a metadata se obnovují; jeho pokrytí je 3434/3448 RAG souborů (99,6 %) a `code_index_files=0`. Přesný stav kódu tedy stále nesplňuje úplnou indexaci.
- Recovery API `/api/recovery-journal` podporuje pouze `action=inventory`; nevykonává replay/restore. Čtení recovery inventory dokládá dostupnost journalu, ne obnovu uživatelských dat. Skutečná obnova dat v desktopu zůstává neprokázaná.
- Časově omezený RAG search pro hledání validačního zdroje skončil terminal `deadline_exceeded` u rerankeru. Nebyl opakován. Cílené hledání kódu přes lokální zdroje po tomto Hub selhání potvrdilo existující kontrakt citovatelných source spans; opravený vstup splnil validaci bez změny zdrojového kódu.

- Další reálná trasa `req_cbeea59cdb02` prošla: extrakce `status` z „The API returned HTTP 503.“ vrátila celočíselné `503` a přesný zdrojový span `503`. Použila `qwen2.5-coder:3b`, jeden fyzický call, 0 retry, 23 výstupních tokenů; `success=true`, `complete=true`. Po trase GPU fence byl opět volný.
- Souběžný preprocess snapshot: 48 complete, 4 queued, 4 running, 35 waiting, bez status error; master root stále zpracovává RAG: 3434/3448 souborů (99,6 %), code index 0. Zpracování běží, úplná indexace stále neprokázána.

- Test živé sumarizace `req_940fcff72f99` použil qwen2.5-coder:3b a jeden fyzický call, ale vrátil `abstained=true`, `complete=false`, `reason=insufficient_evidence`; nepočítá se jako dokončená AI trasa. Neopakováno.
- RAG source search `req_760f6bd096aa` skončil terminalním `deadline_exceeded` v rerankeru. Read-only RAG DB stále uvádí 216857 chunks a 3177 `project_file_owners` pro master workspace; aktuální Hub stav uvádí 3434 RAG-synced souborů z 3448. RAG `rag_documents` neobsahuje tento druh indexových řádků. Root zůstává aktivní ve fázi RAG.

- Detail master-root gap: `file_refs` contains 3448 files, 3434 have `rag_hash`, 14 do not. All 14 current files remain readable, but disk size/mtime differs from stored file reference; 13 also have `needs_hash=1`. This is a real stale-hash/reindex workload, not evidence that the final files are absent or unreadable. No source was changed by this inspection. The root is active in RAG; continue to observe the scheduler's reconciliation rather than force-refreshing.

- Preprocess phase diagnosis: `tests/test_desktop_pending_hash_phase.py` passes 3/3, covering RAG's transition to hash when pending `needs_hash=1` rows remain. Live root still has 14 null RAG hashes/13 pending hashes after another observed interval; scheduler remains in RAG while its bounded sync audit drains pages. No restart/refresh submitted.
- `state/logs/hub.log` shows recurring `Code-index batch update failed (TimeoutError)` and `Code-index demand selection unavailable (TimeoutError)`. Current implementation splits code-index update batches after timeout, then moves transient failure to waiting with a 60s retry; this is a measured progress bottleneck, not evidence that the project should be skipped. Current global snapshot remains 48 complete, 7 queued, 2 running, 34 waiting; no projects status=error.

- Nový gate 28. 12.: `.local-ai-hub` přešel z `running/rag` do `waiting/rag` s důvodem `Waiting for preprocessing slot (max 9)`. DB má 2 running + 7 queued = 9 obsazených processing slots; 34 dalších waiting. To vysvětluje, proč živý root neřešil 14 stale RAG hashů během předchozího okna. Žádné resource limity nezvýšeny; aktivní embedding rezervace zůstala zachována.

- Nový běh workeru potvrzen: Hub PID 63296 a supervisor PID 81024 jsou online; jejich start identity je nová oproti předchozí kontrole. Oba zůstávají živé. Po 30s pozorování má master root nové `updated_at` a stále běží RAG, ale počty zůstaly 14 `rag_hash=NULL` / 13 `needs_hash=1`; global 48 complete, 6 queued, 2 running, 35 waiting, bez status error. RAG audit tedy aktivně plánuje, zatím však nepřenesl pending hash do databáze.

- Nový live snapshot: Hub 8.2.1 i supervisor PID 81024 online, HKCU autostart stále na `tools/service_entry.py`. GPU admission free. Root `.local-ai-hub` znovu `running/rag`, bez `last_error`; fronta 48 complete, 5 queued, 4 running, 34 waiting. Z 3448 file refs má 3434 `rag_hash`; 13 čeká na hash a 1 další zůstává bez RAG hash (`needs_hash=0`). Ten samostatný soubor je `src/local_ai_hub/http_admin_modes.py`; status rootu se obnovuje, ale pomalý koncový rozdíl trvá.

- Root-cause refinement for the 1 file with `needs_hash=0` and `rag_hash=NULL`: `src/local_ai_hub/http_admin_modes.py` exists and current SHA-256 equals preprocess `content_hash`; its size/mtime differs from stored metadata. RAG `files` and `chunks` tables have no row for this path. Root `.local-ai.toml` does not exclude it (`exclude_paths` covers state, logs, caches and explicit sensitive config files only). It therefore remains a genuine missing eligible-file indexing gap, not a policy exclusion. No manual index mutation performed.

- Nový end-to-end RAG search `req_276ff2e8b4ae` nad dokončeným Immich workspace uspěl (`fully_indexed=true`, FTS5 našel 3 úryvky, lexical retrieval). Výsledek degradoval na lexical fallback, protože embedding backend dostal `gpu_reserved` od nově aktivní `hub-scheduler:42728`; neproběhlo sémantické rerankování. Master root zůstal `running/rag`, 13 pending hashů beze změny. To odděluje funkční indexované vyhledávání od blokované embedding trasy.

## Evidence addendum — 2026-12-18

- Aktuální checkout: `master`, HEAD `8649e5b7`, 904 sledovaných změněných cest; všechny zůstaly nedotčené kromě tohoto evidence addenda. Desktop 8.2.1 (`bin/desktop/8.2.1/local-ai-hub-desktop.exe`, 19,286,016 B) má stále HKCU autostart `--tray`; jediný pozorovaný proces běží jako PID 83284. Build provenance vůči aktuálnímu dirty checkoutu nebyla ověřena.
- Live Hub status: 8.2.1 online, Ollama online, hardware profile `high`, active model `mimo-v2.6:9b-q4_K_M`, VRAM nominal. Asistované trasy vrátily: classify `req_8f93b9313d1f` abstained `insufficient_evidence`; summarize `req_0db53234a26c` vrátil přesné source spans, ale vágní shrnutí bez časů; extract `req_3bad8a546cc1` uspěl s `build=42`, span `42`. Odpovědi vybraly `qwen2.5-coder:3b`; tool responses neobsahovaly počet fyzických inference callů, proto jej netvrdíme.
- Cílené testy: `tests/test_generation_execution_policy.py::test_configured_generation_does_not_require_a_task_qualification_route` a `::test_configured_fallback_does_not_depend_on_model_name_qualification` — 3 passed; `::test_configured_model_runs_without_evaluation_receipt` — 2 passed; `tests/test_bounded_assist.py::test_purpose_is_a_label_not_a_qualification_key` — 1 passed; `tests/test_recovery_journal_contract.py` — 24 passed. Tyto testy dokládají lokální kontrakty, nikoli úplný desktop E2E ani živou obnovu dat.
- Computer Use a `node_repl` selhaly při inicializaci (`failed to write kernel assets: The system cannot find the path specified`); vizuální UI ani skutečný desktop recovery flow proto nebyly ověřeny. Úplná indexace všech registrovaných projektů nebyla v tomto běhu znovu potvrzena; předchozí snapshoty v tomto dokumentu stále ukazují nevyřešené hash/code-index mezery. Zálohy ani kopie nebyly vytvořeny.

## Index continuation — 2026-12-19

- Live preprocess status for the explicit master root (`req_06c93dd48ed0`): scheduler enabled, unpaused, actively running `lexical`; 3,469/3,625 lexical files (95.7%), 3,610 hashed files, 3,185 RAG-indexed/chunked files, 2 uncertain RAG reads, `code_index_files=0`, 2,813 pending file cards/stub cards, `overall_progress_pct=24.8`. Serena reports `ready`. No restart, refresh, or manual index mutation was submitted.
- Live RAG inventory pages (`req_7323faeb7a28`, `req_2404fb68cec3`): 29 workspaces total, 26 marked registered and 3 unregistered. This is RAG workspace inventory, not proof that every registered preprocessing root is complete. Global preprocess status without an explicit absolute root was rejected; all-roots completion remains unverified.
- Native UI automation blocker: current `config.toml` enables automation but its configured `winapp.exe` path does not exist. Its existing application allowlist is scoped to another application; `allow_physical_input=true` does not authorize Local AI Hub. No binary was downloaded, no config or allowlist was changed, and no UI permission was broadened.

## Runtime continuation — 2026-12-19

- Installed Microsoft WinAppCLI 0.8.0 at the already configured executable path. The executable reports version `0.8.0`, Authenticode status `Valid`, signer Microsoft Corporation, SHA-256 `2f39de49b8ae37017d1c7b168883834f7a7eb607facc8c1de62ab114454892e7`. The downloaded archive stayed in memory; no backup or copy was created. `.gitignore` excludes `/tools/winappcli-package/`. Automation config and application allowlist were not changed, so they still do not authorize Local AI Hub.
- Desktop retry integration now submits only `{action:"retry",job_id,root}` and skips the confirmation-only modal. Focused Rust test `safe_async_job_retry_uses_backend_contract_without_confirmation` passed 1/1. This verifies the desktop payload contract, not an installed UI retry.
- Current source verification rerun: configured model routes without task/model-name qualification and without evaluation receipt, plus the bounded-assist purpose label, passed 5/5. Recovery-journal contract tests passed 24/24. These remain source tests, not installed-app recovery proof.
- Current Hub readiness call: 8.2.1 online, Ollama online, hardware profile `high`, VRAM nominal, and `active_model=null` at that check. A local release candidate was built from the current dirty master and installed with `--consume-built-binary`: SHA-256 `022555177a43bdebe30e52c6b7dcad6a9b3965ffc8f52c2e1d2e4ddeaef935f5`, 18,868,736 bytes. The build path was consumed via replace; no backup or copy was made. HKCU autostart remains `bin/desktop/8.2.1/local-ai-hub-desktop.exe --tray`. Existing PID 8068 was not restarted, so it is unproven that the running process has loaded the replacement image. The build included a checkout with 906 modified and 305 untracked paths.
- `hubctl.py desktop` restored the existing tray app's window without restarting the process or service. Accessibility readback showed `Hub online`, 2 active requests, 1 running job, 0 queued, loaded model `mimo-v2.6:9b-q4_K_M`, `delegate:reasoning`, service time 15.3 s, wait 0.1 s, and 3 reported records; it showed no current-session telemetry samples. This is an observed live in-app reasoning route, but its request identity/result is not tied to this task. Screenshot capture returned black pixels. UI clicks and keyboard input fail with `GetCursorPos failed: Access is denied. (0x80070005)`; trace navigation, installed-app recovery and candidate execution remain unverified. No config, permissions, model limits or resource limits were changed.
- Fresh all-root read-only SQLite audit: 91 registered projects: 46 `complete`, 7 `queued`, 2 `running`, 35 `waiting`, 1 `error`. The error row is `D:\\local-ai-hub-validation-20261217\\live-fixture`, phase `complete`, `last_error=NULL`; its root directory is absent. Registration was preserved; no unregister/index mutation was submitted.
- Fresh explicit-root Hub status for `.local-ai-hub`: queued for worker execution, phase `code_index`; 64/3,625 code-index files (1.8%), 3,609 lexical files, 3,185 RAG-indexed files, 2,844 file cards, 2,813 pending stub/enrichment cards, overall progress 5.2%. The root reports 815 changed files / 256 changed paths; scheduler remains enabled and unpaused. No refresh or restart submitted.
- `ollama list` confirms installed models, including `qwen2.5-coder:3b` (1.9 GB), `mimo-v2.6:9b-q4_K_M` (6.6 GB), and `qwen3.5:9b-q4_K_M` (6.6 GB). Hub readiness returned `active_model=null` before the UI showed Mimo loaded on a running reasoning job. The observed route lacks task identity and result, so no task-bound physical inference result is verified.
- Assist schema probes were rejected before dispatch: `fields must be object`, `language must be a language code, auto or an explicit wildcard`, `max_tokens must be between 64 and 512`, and `extract requires 1-8 typed fields`. Source contract requires field values `string|integer|number|boolean`. No task-specific inference result came from these requests; no further request was issued.

## Post-install continuation — 2026-12-19

- Revalidated installed binary: `bin/desktop/8.2.1/local-ai-hub-desktop.exe`, 18,868,736 bytes, SHA-256 `022555177a43bdebe30e52c6b7dcad6a9b3965ffc8f52c2e1d2e4ddeaef935f5`; release build path no longer exists, confirming it was consumed. HKCU autostart remains the same `--tray` path. PID 8068 remains running; no restart or forced termination occurred, so the new image has not yet been proven live in a process.
- Current Hub status: 8.2.1 online, Ollama online, active model `mimo-v2.6:9b-q4_K_M`, hardware `high`, GPU admission available, VRAM nominal.
- Current explicit-root preprocess status: `.local-ai-hub` actively running RAG, 2,844/3,625 synced files (78.5%), 320 code-indexed files, 3,622 hashed and lexical files, 2 uncertain RAG reads, 2,813 pending stub/enrichment cards, overall progress 56.4%. No refresh, restart or resource-limit change.
- Fresh read-only SQLite aggregate: 91 registered projects: 46 `complete`, 7 `running`, 2 `queued`, 35 `waiting`, 1 `error`. The error row remains the absent `D:\\local-ai-hub-validation-20261217\\live-fixture` with phase `complete` and no `last_error`; it was not removed or mutated.
- CUA manual-control request is pending. Until the existing desktop exits through its tray menu, the newly installed image cannot be launched for candidate-bound desktop E2E. Master worktree remains dirty with 907 modified paths and 305 untracked paths; no paths were staged.

## Index continuation — 2026-12-19 (latest)

- Latest explicit-root preprocess status: scheduler enabled and actively running RAG; `.local-ai-hub` has 3,099/3,625 synced files (85.5%), 3,210 RAG-indexed/chunked files, 320 code-indexed files, 3,619 hashed/lexical files, 2 uncertain RAG reads, 2,813 pending stub/enrichment cards, overall progress 59.2%. No restart, refresh or manual index mutation.
- Latest read-only registry aggregate: 91 projects: 46 `complete`, 6 `running`, 3 `queued`, 35 `waiting`, 1 `error`. Root status moved while scheduler ran; the missing validation fixture remains registered and unresolved.
- Latest readiness check: Hub and Ollama online, profile `high`, GPU admission available, VRAM nominal, `active_model=null` at that check. The installed binary hash and autostart still match the post-install record above; PID 8068 still runs `--tray`, so candidate-bound execution remains unproven.

- Scheduler source confirms the deterministic phase runs manifest refresh, test-map generation, hotspot/centrality computation and dead-code precomputation before switching to lexical. This makes the observed finalizing interval plausible, but status lacks a live substep or current error; it does not prove that work is progressing or complete.

## Runtime continuation — 2026-12-19 (current session)

- Fresh explicit-root status no longer reports the earlier RAG phase. The master root now reports `deterministic` at 3,625/3,625, 3,613 lexical files, 3,363 RAG files, 320 code-index files, 2,844 file cards, and 2,813 pending stub/enrichment cards. It remains `running`, 20.0% overall, `major_change=true` (815 changed files / 256 paths / 22.48%), with `progress_age_seconds=249.6` and `waiting_reason=Processing phase: deterministic`. This is evidence of a phase transition but not completion; the current snapshot did not prove forward progress during those 250 seconds or explain the scheduler's major-change decision. No refresh/restart was submitted.
- Paginated RAG workspace inventory reports 29 workspaces total: 26 registered project roots and 3 unregistered validation/docset rows. This API view is not the 91-row preprocessing registry and does not prove all registered projects are indexed.
- Real local inference succeeded through `local_ai_task(action=explore)`: exact output `ROUTE_OK`, model `mimo-v2.6:9b-q4_K_M`, 493 prompt-eval tokens, 42 eval tokens, zero retries and no fallback. The response was `advisory_only=true` and `admission_state=degraded`; this proves a physical model call, not normal admission or a quality-qualified route. A separate `reason` request was rejected before dispatch because it incorrectly supplied `task`; source contract requires `problem`. No valid `reason` route was run.
- Desktop retry source was rechecked after the backend removed its extra confirmation bit. `can_retry_async_job` permits only failed review/review_diff jobs with `error_code=scheduler_queue_full`, `safe_to_retry=true`, and no `outcome_unknown`; the view applies this predicate and sends `{"action":"retry","job_id":...,"root":...}` with no retry-only `confirmed` field or modal. Focused test `safe_async_job_retry_uses_backend_contract_without_confirmation` passed earlier in this session's validation.
- The installed binary still has PID 8068 running from the target path with `--tray`, and HKCU autostart still points to the same target. The mapped process predates the atomic file replacement; the new installed image is not yet proven running. No forced process termination or alternate UI control was used.
- A no-root `preprocess_status` request was rejected because repository actions require an explicit absolute root. A bounded lexical search returned incomplete unrelated results; its path-hint retry was rejected for missing `purpose`, after which bounded native search of the exact desktop paths confirmed the retry UI contract above. Neither request was used as evidence for global index state.

## Runtime continuation — 2026-12-19 (desktop restart follow-up)

- Current process inspection confirms PID 8068 was created at 00:12+01:00 and still runs the installed `--tray` path. The file at that path was replaced at 00:51+01:00; HKCU autostart still names the same path. This proves that the mapped running process predates the new installed image. `tools/install_desktop.py` exposes no restart/stop option; manual tray exit is required for clean candidate launch. No process termination was attempted.
- Current Hub readiness: 8.2.1 online, Ollama online, profile `high`; GPU admission `available`, but `active_model=null` and VRAM telemetry `sample_pending`/stale (`vram_pressure=unknown`). No inference was started under unknown VRAM telemetry.
- Focused model-qualification regression set passed 10 tests: `pytest -q -o addopts= tests/test_features.py::test_stale_model_qualification_does_not_disable_laya_or_semantic_actions tests/test_features.py::test_bounded_work_submit_action_needs_no_model_qualification tests/test_mcp_agent_routing.py::test_low_profile_can_submit_bounded_local_work_without_model_qualification tests/test_mcp_agent_routing.py::test_local_work_submit_does_not_require_model_qualification`. The initial invocation failed before collection because configured `-n --dist=loadfile` options require unavailable `pytest-xdist`; clearing only command-line `addopts` ran the focused tests without changing repository configuration.
