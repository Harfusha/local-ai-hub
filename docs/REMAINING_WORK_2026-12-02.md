# Local AI Hub: detailní soupis zbývající práce

**Datum snapshotu:** 2. prosince 2026 (Europe/Prague)

**Repozitář:** místní checkout `Harfusha/local-ai-hub` v domovském adresáři uživatele (lokální kořen repozitáře).

**Větev a auditní základ při dokončení tohoto soupisu:** `master`, `eff61a80802c53d2da099d9d885f2cb46c992931`

**Remote:** ověřený integrační merge `ba1551efee09f75ac27b64eded36f643c9ba9c6b` je na `origin/master`; `master` následně obsahuje tento merge a dva lokální dokumentační commity.

**Účel:** podrobný, na zdrojích založený přehled nedokončené práce a chybějících důkazů. Nejde o nový plán, autoritativní task board, release approval ani tvrzení, že každý historický nález stále existuje.

**Sjednocený přehled:** Oddíl 10 je křížový registr statusu všech verzovaných file-backed plánů, specifikací, textových implementačních plánů a dokumentačních handoffů. Zdroje zůstávají zachované jako datované důkazy; pro nové řízení práce platí pouze file-backed plán a jeho podporované planner rozhraní.

## 1. Rozsah a pravidla čtení

Tento soupis navazuje na [plán dokončení](FINAL_COMPLETION_PLAN.md), [audit sjednoceného masteru](audits/2026-12-01-public-master-audit.md), [akceptaci desktop parity](DESKTOP_PARITY.md), aktivní file-backed plány v `.local-ai-hub/plans/` a jejich specifikace. Tyto zdroje mají různé revize a různý účel. Otevřený plán potvrzuje, že jeho akceptace ještě nebyla zaznamenána; sám o sobě nedokazuje aktuální chybu. Historický nález naopak nelze označit za opravený jen proto, že v novější revizi už nebyl reprodukován.

Stav označuji takto:

- **Implementace nedokončena:** plán nebo aktuální zdroj popisuje chybějící funkční část.
- **Ověření chybí:** zdrojová změna nebo cílený test existuje, ale chybí požadovaný čerstvý důkaz pro konkrétní revizi či skutečný host.
- **Blokováno:** potřebný model, prostředí, výslovné potvrzení nebo jiný externí předpoklad není k dispozici; blocker se nesmí obejít syntetickým výsledkem.
- **Nutná reconciliace:** stav v dokumentaci, plánu, indexu nebo boardu si odporuje; před implementací je třeba určit autoritativní položku.
- **Historické / k revalidaci:** nález vznikl na starší revizi a musí se znovu vztáhnout k aktuálnímu zdroji.

Otevřené body se mají zavírat proti konkrétnímu finálnímu SHA čerstvým důkazem. Dílčí testy se nesčítají, pokud se jejich rozsahy překrývají. Test fixture, mock, statická analýza, source review, instalovaný model ani konfigurace modelové trasy nejsou důkaz skutečné runtime, hostitelské nebo hardwarové akceptace.

## 2. Stav checkoutu při pořízení

- Při prvním odečtu ukazoval `master` na `0c4b6fc5f0c4ea93b62e1bdbdb2907912aad1795`, rodič byl `ba1551efee09f75ac27b64eded36f643c9ba9c6b`. Před dokončením reportu přibyly na stejné hlavní větvi dva dokumentační commity: `5d7dc81fbae36f811036c8e9cf467a316f2f2978` (canonical cleanup audit) a `eff61a80802c53d2da099d9d885f2cb46c992931` (desktop UX gaps). Proto je výsledný snapshot ukotven k `eff61a8`, zatímco cílené výsledky níže zůstávají výslovně historické.
- `origin/master` ukazoval na rodičovskou revizi; tento snapshot neprovádí push.
- Starší pracovní checkpoint, který byl předán při navazující koordinaci, odkazoval na `ba1551ef` a 58 dirty paths. Tento checkpoint není stavem aktuálního masteru; jeho počty ani task binding nebyly znovu ověřeny a nesmějí se vydávat za současný backlog.
- Mezi novými commity je samostatný audit `docs/audits/2026-12-02-local-ai-hub-cleanup-residual-gaps.md` a navazující úprava `docs/DESKTOP_PARITY.md`/indexu. Tento soupis je třetí, samostatný projektový přehled; první dva dokumenty nepřepisuje a jejich změny do svého commitu nezahrnuje.
- Report popisuje stav k výše uvedenému základu. Pozdější commity, změny pracovního stromu, CI běhy nebo nové runtime důkazy mohou jednotlivé body změnit.

## 3. Závažný nesoulad v evidenci práce

Dokumentace k 1. prosinci označuje `plan_e2840d6c5f47` a jeho úlohu `task_audits` za kanonický zdroj auditu. Na snapshotu 2. prosince však:

1. `local_ai_coord(plan_board_view, root=...)` vrátil prázdný board: nula položek, přestože `plan_list` v tomtéž kořeni vracel aktivní plány.
2. `plan_board_view` filtrován na `plan_e2840d6c5f47` rovněž vrátil nula úloh.
3. Stránky `plan_list` vrátily aktivní plány, které dokumentace kánonického plánu neuvádí, mimo jiné plány pro HUB-001–030, HUB-031–048, Laya, GCI, PR #9 a endpoint reliability. Výpis byl stránkovaný a neúplný.
4. `plan_get` pro velký HUB-001–030 plán a několik dalších plánů skončil terminální chybou „Plan response incomplete“; přes jejich menší rozhraní se nepodařilo získat úplné task kontrakty.

**Dopad:** nelze poctivě uvést aktuální úplný počet otevřených úkolů ani tvrdit, že board odpovídá souborovým plánům. Není bezpečné zakládat duplicitní plán, upravovat JSON přímo ani uzavírat plán podle historického souhrnu. Je třeba použít podporované plan API, obnovit vazbu správného plánu/úkolu a relace, zachovat očekávanou revizi a znovu porovnat board se soubory. Do reconciliace je tento rozpor sám o sobě otevřenou provozní závadou evidence.

## 4. Pracovní proudy viditelné v částečném seznamu plánů

Následující názvy a lifecycle pocházejí z částečných odpovědí `plan_list`; vybrané task kontrakty byly dostupné přes `plan_get`. Stránkování nebylo vyčerpáno, board view vrací nulu a task-level status, bindingy i receipts nebyly u všech položek ověřeny. **Úplný aktuální Hub/task status těchto dalších pracovních proudů proto není tímto host rozhraním ověřen.** Tento seznam není kompletní backlog ani příkaz k duplicitní implementaci. Před převzetím kterékoliv položky je nutné ověřit její aktuální plánový soubor, revizi, task binding, zdrojový stav a případný překryv.

| Plán | Potvrzený stav / otevřená práce | Konkrétní hranice |
|---|---|---|
| `plan_8a8d211b8ccc` — HUB-001–030 roadmap | Aktivní, 28 evidovaných tasků. Celý kontrakt se nevešel do `plan_get`; task-by-task otevřené stavy proto nejsou tímto snapshotem doloženy. | Obnovit čitelný board/task view po reconciliaci; každý stále platný nález uzavřít čerstvým SHA důkazem nebo výslovně ponechat `blocked` / `unverified`. Nepřebírat historické souhrny jako aktuální closure. |
| `plan_951fb1e76b30` — druhý audit HUB-031–048 | Aktivní, 4 tasky. `task_browser` a `task_embeddings` jsou explicitně `blocked`; installer task je v plánu `done`, ale cross-platform potvrzení zbývá. | Browser: chybí akční potvrzení pro live Chrome, Playwright MCP CLI a Linux browser engine; dokud se prostředí nezmění, neotevírat live Chrome a nevydávat přísnou egress garanci. Embeddings: audit z 18. 11. uvádí chybějící schválený bilingvní model; nic nestahovat bez autorizace a kvalifikovat až při dostupném modelu. Installer: doložit podporované platformy. |
| `plan_5edb272644b5` — Laya decision service | Aktivní, 6 tasků. Plán vyžaduje bezpečné typed shadow rozhodnutí, přirozeně vznikající příklady, provenance, redakci, lidské štítky, scope deletion, group-safe splits a ověřený export. | Konfigurovaná trasa sama nedokazuje dostupnost či kvalitu modelu ani live chování. Neprovádět training, benchmark, syntetickou inferenci, stažení modelu nebo rollout bez oddělené autorizace. Lidské štítky musí zůstat oddělené od modelových výstupů. |
| `plan_7022c137eeae` — Git Change Intelligence a PR #11 | Aktivní; `task_gci_audit_and_architecture` je `in_progress`, PR #11 zůstává Draft. Plán uvádí update-only migraci journalu 15→16, 31 testů registru migrací, 4 cílené journal/tree-check testy a 5 dalších migračních případů jako již provedené dílčí výsledky. | Dopsat update-path ověření, požadavky §9–15, §19 a §21 specifikace, přístupnost, cross-platform kontroly a finální validaci. §20 měření externího provideru zůstává `NOT VERIFIED`; plán výslovně zakazuje externí API integraci. Čísla testů nejsou čerstvý CI receipt výsledného SHA. |
| `plan_764751f56a60` — PR #9 acceptance a integrace | Integrace branch/worktree headů je hotová: integrační merge `ba1551ef` je na `origin/master` a evidované worktree heady jsou jeho ancestry. Starší task `next_action` je zastaralý a nesmí se vykonat znovu. | Otevřené jsou čerstvá kompletní inventura otevřených PR, reconciliace plánu a realistická PR #9 project-projection/runtime acceptance. Znovu ověřit aktuální remote před případnou publikací. |
| `plan_3a1fdfc49ddf` — endpoint reliability | Aktivní plán; úplný task kontrakt se nepodařilo přes `plan_get` získat. | Zkontrolovat operational logs/telemetry, potvrdit konkrétní pomalé nebo chybující endpointy a ověřit jejich response/request kontrakty. Bez aktuální telemetrie nevyvozovat, že problém trvá nebo je opraven. |
| `plan_4fc62af31642` — endpointy jako výchozí cesta Codex/Antigravity | Aktivní plán s dvěma tasky; celý kontrakt se nepodařilo přes `plan_get` získat. | Udržet deterministický baseline, použít typed Laya pouze na přípustných dopadových cestách, nevyžadovat ani nevymýšlet task identity u běžného requestu a oddělit request scope od task scope. Runtime/parita providerů zůstává samostatnou ověřovací oblastí. |
| `plan_382d8377f040` — FP4 capability catalog | Aktivní; 1 task. | Dokončit all-tier inventář a přesné immutable model revisions. Dřívější evidence uvádí, že 14B Q4/NVFP4 porovnání nemá potvrzenou stejnou upstream revizi; naměřené rychlosti 79,43 vs. 72,54 tok/s jsou jen provizorní. 14B ModelOpt export selhal na Windows; MiniCPM-V čeká na podmínku sdílení; 32B varianta překračuje 16GB VRAM a ověřena nebyla jako NVFP4. Z těchto výsledků neměnit default routing. |
| `plan_a169449339bc` — šifrovaný diagnostický export | Aktivní; 1 task. | Ověřit celý omezený support ZIP, šifrování, redakci, offline import/analýzu a jednorázové zobrazení hesla podle specifikace; zachovat hranice osobních dat a maximální velikosti. |
| `plan_ad8164af4995` — cross-vendor retrieval acceleration | V `plan_list` označen jako aktivní, ale `task_count=0`. | Prázdný aktivní plán není důkaz dokončení ani otevřeného tasku. Reconciliovat lifecycle a specifikaci bez vytvoření duplicitního backlogu. |

Další potvrzené historické/sekundární položky v plánech (například auditní kola a installer) se mají vztáhnout k současnému masteru a překrývajícím se taskům předtím, než se na nich začne pracovat. Aktivní lifecycle s nulou tasků ani archivovaný plán se automaticky nepovažuje za release blocker.

## 5. Auditní nálezy: co vyžaduje čerstvé uzavření

Audit z 1. prosince vycházel z `77fa31e55deafd3922c07dd89809b3ccff31e874` a jeho pokračování z `3bb1321a233eb64b0c79d550a0ffce953edfce73`; nejde o stejný commit jako dnešní `master`. Audit rozdělil problémové oblasti následovně. Implementované opravy se nyní musí ověřit proti aktuálnímu zdroji; neuzavřený runtime důkaz se nesmí zaměnit za zdrojovou opravu.

### A. Spuštění a integrace

Historický audit označil `INT-01`–`INT-08`: syntaktické konflikty v Agent OS/MCP/HTTP, nesoulad konstruktoru VEE context compileru, chyby Rust desktopu a Python bridge, chybějící bridge importy, obnovený retired webový dashboard a duplicitní starý Git commit dispatch. Audit uvádí opravy, kompilaci, testy, bridge/HTTP průchod a spuštěné nativní okno na tehdejší opravné revizi. **Zbývá:** na dnešním finálním SHA zopakovat import/startup, registry/contract drift, balíčkování a platformní build/runtime důkazy. Žádné dřívější číslo testů samo neprokazuje start instalované verze.

### B. Git-first stav, úkoly, paměť a práce se soubory

Audit eviduje `DATA-01`–`DATA-21`, včetně úplnosti canonical inventáře a SQLite projekce, project/root/worktree identity, stale cache/epoch, VEE grafu a důkazů, task limitů, capture/rollback CAS a journalu, memory scope/promotion, strict kind a integrity command receipts. U těchto bodů je v auditu popsána implementační náprava a konkrétní regresní soubory. **Zbývá:** spustit související integrované testy proti přesnému kandidátu, ověřit Git clone/rebuild a fault-injection/souběžné procesy, a potvrdit, že odmítnuté, opakované či přerušené operace nezanechají částečný diskový, canonical ani SQLite stav. Existující reference na receipt není nový receipt a stale důkaz není splnění.

### C. Veřejná rozhraní, MCP, limity a provoz

Auditní skupina `API-01` a navazující API/operations nálezy se týká předání session/client bindingu a attempt fence mezi MCP a HTTP, minimal-response profilů, validace veřejných kontraktů a provozních cest. **Zbývá:** current-head API registry/inventory a generated-client drift, MCP/HTTP/SDK stejné chování na success/error/authorization, přesné response budgety, scope fencing a redakce. Požadavek či výsledek na jiné transportní vrstvě není automaticky důkazem parity.

### D. Desktop, diagnostika a skutečné uživatelské workflow

Odstranění webového dashboard runtime se vztahuje pouze na retired webové UI; HTTP/MCP/CLI rozhraní zůstávají podporovaná. Nativní desktop parity musí být potvrzena přes Rust UI, Python bridge a backend. **Zbývá:** zkontrolovat všechny hlavní obrazovky a tok práce, stránkování, prázdné/chybové/stale stavy, přístupnost, redakci a diagnostický export; skutečná cold/warm rychlost a historie se musí měřit v běžícím Hubu. Zdrojová cache strategie ani screenshot jiné revize neuzavírá hlášené pomalé načítání.

V baseline `eff61a8` je v `docs/DESKTOP_PARITY.md` evidovaný UX backlog: projekty a přepínání scope, vnořené scroll oblasti, retained task payload, 8,7s history load, update migration, historická parity, retired-dashboard package proof, registrované projekty a kompaktní layout. Jde o zdokumentované acceptance gaps, nikoli potvrzené aktuální runtime vady; každý bod potřebuje odpovídající repro nebo ověřovací důkaz.

### E. Instalace, upgrade, migrace a vydání

**Zbývá:** čistý clone kandidáta; úplná integrovaná Python sada; čerstvé CI a audit receipt svázané s přesným výsledným SHA; source distribution → wheel → izolovaná instalace; obsah embedded assetů a licencí; čerstvá instalace; celý podporovaný migrační řetěz; ověřená neměnná záloha; přerušení/obnova a rollback přesných původních dat; package/cutover guard; aktualizace na podporovaných platformách. Reprezentativní fixture nedokazuje migraci konkrétních uživatelských dat. Uživatelská data se pro testování nepřepisují; použije se disposable kopie a explicitní porovnání před/po.

### F. Modely, GPU, retrieval a výkon

Modelové route/configuration neprokazují instalovanou dostupnost, kvalitu ani výkon. **Zbývá:** případné all-tier/FP4 rozhodnutí svázat s přesnými zdrojovými revizemi a stejnými podmínkami; inference, unload, OOM recovery a admission ověřit na skutečném backendu/hardwaru; retrieval kvalifikovat na bilingual gold setu s přesnou identitou dostupného modelu; úsporu tokenů, relevance a latenci měřit párově na určeném korpusu. Při chybějícím modelu zůstat `blocked`/`NOT VERIFIED`; model nestahovat pouze kvůli důkazu. GPU fixture prokazuje jen rozhodovací logiku scheduleru, ne fyzickou kapacitu.

### G. Hostitelské integrace a nezávislé hodnocení

Chybějící handshake či živé chování Codex, OpenCode, Antigravity, skutečný Stop handoff a přístup ke skutečnému desktopu nelze zavřít konfiguračním souborem, mockem ani syntetickou odpovědí. Podle předchozího stavu `task_host` jsou live dashboard a samostatné klientské handshake kontroly blokované výslovným omezením; restart klientů není povolen. **Zbývá:** ponechat tyto body explicitně `blocked`/`NOT VERIFIED`, dokud není hostitelský test znovu výslovně možný. Stejně tak je třeba zachovat zákaz externích provider API, pokud platí uvedené omezení.

## 6. Aktuálně známé ověřovací výsledky a jejich limity

Následující výsledky jsou převzaty z předchozího pracovního záznamu pro obsah, který byl následně commitnut jako `0c4b6fc5`; v tomto kroku nebyly znovu spuštěny ani nezávisle znovu svázány s receipt pro commit. Jsou tedy **diagnostickým historickým kontextem, ne fresh acceptance pro výsledné SHA**:

- `tests/test_operation_contracts.py`: 107 prošlo.
- `tests/test_mcp_task_memory_adoption_wire.py`: 42 prošlo po úpravách testovacího harnessu; timeouty fixture nebyly produkční memory deadline.
- `python tools/surface_inventory.py --check`: 678 řádků, bez driftu artifactu.
- Cílené Ruff kontroly a `git diff --check`: podle předchozího běhu bez chyb.
- Bezpečnostní audit zkontroloval 1 138 položek, 436 přeskočil, včetně příliš velkého `docs/API_COVERAGE.json`; `scan_complete=false`, pět středních test-only upozornění a žádný vysoký finding v tomto neúplném běhu. To není čistý kompletní security receipt.
- Semantická `review_diff` úloha `bd46d4afb17e4e258cf9ad0906a86cbc` zůstala v předchozí relaci `in_progress`; její výsledek se znovu nepolluje ani nevydává za review.

Audit z 1. prosince zaznamenal v době svého běhu různé dílčí kompilace, type checky, 438 Rust testů, vybrané Python subsety a jiné bounded sady. Tyto výstupy se týkají jeho tehdejší revize a nejsou aditivní. Integrovaná plná Python sada čekala na neměnný kandidát. **Přesné aktuální CI, kompletní finální suite, wheel/sdist smoke a všechny release checky pro výsledný snapshot `eff61a8` zde nejsou doloženy.**

## 7. Doporučené pořadí uzavírání

1. **Opravit evidenci plánu.** Přes plan API najít nebo bezpečně obnovit správný plán a task, svázat současnou relaci, zkontrolovat revize a dosáhnout shody `plan_list` / `plan_board_view` / souborových plánů. Nezakládat souběžný Markdown task board ani ručně neupravovat JSON.
2. **Zmrazit kandidáta a rozsah.** Po rozhodnutí o zbývajících autorizovaných změnách určit jediný commit SHA, explicitní zahrnuté/nepřevzaté změny a odpovědné vlastníky. Cizí dirty změny zachovat.
3. **Uzavřít P0/P1 kontrakty a integritu.** Na kandidátu ověřit startup, veřejná rozhraní, Git projekci, VEE, CAS/fencing/recovery, atomicitu file changes, auth/privacy a package guards. U konkrétního selhání nejdřív určit reprodukci, pak opravit na nejnižší společné vrstvě.
4. **Ověřit instalaci a nativní desktop.** S disposable daty projít instalaci/update/migraci/rollback a skutečný Python bridge/Rust desktop; chybějící platformní prostředí uvést jako samostatný blocker.
5. **Provést finální validační matrix.** Po dokončení implementace spustit požadované úplné/CI sady proti přesnému SHA, package smoke, security audit s úplným scannable scope a desktop buildy. Uchovat autentické receipts; nepřebírat výsledky měnícího se stromu.
6. **Nezávisle uzavírat podmíněné oblasti.** Modelové quality/performance, fyzické GPU, host klienti, live handoff a migrace skutečných dat provádět pouze v autorizovaném prostředí a podle jejich samostatných vstupních podmínek.
7. **Uzavřít pouze doložené úkoly.** Ke každému kritériu přiřadit výsledek PASS, FAIL, BLOCKED nebo NOT VERIFIED s přesným kandidátem, příkazem/prostředím a receipt identity. Neuzavřené externí podmínky nepřepisovat na PASS.

## 8. Akceptační checklist pro výslednou revizi

- [ ] Board, aktivní plány, task binding a dokumentace ukazují stejný kanonický backlog.
- [ ] Import, startup, konfigurace, API registry, generované kontrakty a provider drift projdou na kandidátu.
- [ ] Git-first task/memory/incident projekce zachová identity, grafy, metadata a publication epoch; clone/rebuild i konflikty jsou ověřeny.
- [ ] CAS/fencing, retries, capture, rollback, recovery journal a file atomicity odolají race, opakování a fault injection bez částečné změny.
- [ ] MCP/HTTP/SDK odpovídají v autorizaci, validaci, errors, stránkování a response budgetech; redakce je ověřena na transportních hranicích.
- [ ] Čerstvá instalace, sdist/wheel, jednorázová migrace, záloha a rollback prošly na podporovaných platformách s disposable historickými daty.
- [ ] Nativní desktop/bridge/HTTP lifecycle a hlavní uživatelské cesty mají skutečné platformní důkazy, přístupnost i loading/error/empty states.
- [ ] Diagnostický export dodržuje šifrování, omezení, redakci, oprávnění a lifecycle hesla.
- [ ] Modelové, retrieval, latency/token, GPU a hardware claims mají přesné identity, matched evaluation a čerstvá data; co nelze spustit zůstává označené.
- [ ] Kompletní povinné CI a security kontroly jsou zelené pro přesné výsledné SHA; vyrobené artefakty pocházejí ze stejného zdroje.
- [ ] Každý externí/hostitelský blocker je explicitní; žádný mock, starý screenshot, historické CI ani obecný PASS jej nenahrazuje.

## 9. Co tento snapshot neuzavírá

Původní auditní snapshot v oddílech 1–9 neměnil plánovací stav, neprováděl testy ani security scan a popisoval jen tehdejší revizi. Tento dodatek aktualizuje přehled dokumentů a uložených plánových stavů k výše uvedenému kontrolnímu SHA; neuzavírá živý planner ani runtime akceptaci.

## 10. Sjednocený status dokumentů, plánů a handoffů

**Kontrolní revize:** `a5a99ec9101690b962b4f95f395d0aa2c5bbcdd9` (`master`, před touto dokumentační změnou); `origin/master` byl `ba1551efee09f75ac27b64eded36f643c9ba9c6b`. Přehled zachycuje metadata verzovaných souborů při této revizi. Live Local AI Hub planner akce v hostu nebyly dostupné, takže nejde o potvrzení aktuálního boardu, bindingů ani receipts. Plánová JSON data zůstávají autoritativním uloženým plánem a nebyla upravena.

**Pravidlo:** „Dokončeno“ znamená `lifecycle=completed` a všechny tasky `done` nebo `completed`. Vše ostatní je „Částečně / neověřeno“ (včetně blokovaných, draft, archived s otevřenými tasky a plánů bez tasků). Specifikace dědí stav všech odkazujících plánů; bez odkazu nebo bez plně dokončeného plánu zůstává částečná. Textové implementační plány jsou dokončené jen tam, kde to podporuje uzavřený odpovídající file-backed plán. Stav textu sám o sobě nedokazuje runtime akceptaci.

### File-backed plány (43; 11 dokončeno, 32 částečně / neověřeno)

| Stav | Plán | Uložený task status |
|---|---|---|
| Dokončeno | [Deterministic Local AI Hub installer](../.local-ai-hub/plans/plan_39c6482fb93b.plan.json) | completed |
| Dokončeno | [Preprocessing correctness and cache reuse audit](../.local-ai-hub/plans/plan_4eaec0889497.plan.json) | done |
| Dokončeno | [Exclusive preprocessing mode](../.local-ai-hub/plans/plan_537b2483a0ca.plan.json) | done |
| Dokončeno | [Antigravity automatic setup](../.local-ai-hub/plans/plan_antigravity_auto_setup.plan.json) | done |
| Dokončeno | [Caveman instruction compression](../.local-ai-hub/plans/plan_caveman_instructions.plan.json) | done |
| Dokončeno | [Local AI Hub: Fourth delta audit and implementation plan (HUB-076-112)](../.local-ai-hub/plans/plan_fourth_audit_20261114.plan.json) | done |
| Dokončeno | [Local AI Hub: fix completion, installation and release](../.local-ai-hub/plans/plan_lah_5_1_0_release_finalization.plan.json) | done |
| Dokončeno | [Local AI Hub 8.1.0 Completion & Verification](../.local-ai-hub/plans/plan_lah_8_1_0_completion.plan.json) | completed |
| Dokončeno | [Plan-led work skill and Hub installation](../.local-ai-hub/plans/plan_plan_led_work_skill.plan.json) | done |
| Dokončeno | [Agent prompt stress suite: complete audit and second iteration](../.local-ai-hub/plans/plan_prompt_stress_coverage_followup_20261107.plan.json) | completed |
| Dokončeno | [Prevent telemetry summary timeout from degrading Hub status](../.local-ai-hub/plans/plan_telemetry_summary_health.plan.json) | done |
| Částečně / neověřeno | [Pre-checked FP4 capability catalog](../.local-ai-hub/plans/plan_382d8377f040.plan.json) | in_progress |
| Částečně / neověřeno | [Local AI Hub endpoint reliability audit](../.local-ai-hub/plans/plan_3a1fdfc49ddf.plan.json) | in_progress |
| Částečně / neověřeno | [Make applicable Local AI Hub endpoints default in Codex and Antigravity](../.local-ai-hub/plans/plan_4fc62af31642.plan.json) | blocked |
| Částečně / neověřeno | [Laya decision service: safe staged integration](../.local-ai-hub/plans/plan_5edb272644b5.plan.json) | in_progress |
| Částečně / neověřeno | [Complete GCI requirements and PR #11 acceptance](../.local-ai-hub/plans/plan_7022c137eeae.plan.json) | in_progress |
| Částečně / neověřeno | [PR #9 integration, repair, verification and publication](../.local-ai-hub/plans/plan_764751f56a60.plan.json) | in_progress |
| Částečně / neověřeno | [Local AI Hub HUB-001–030 Audit Roadmap Implementation](../.local-ai-hub/plans/plan_8a8d211b8ccc.plan.json) | blocked, done, in_progress |
| Částečně / neověřeno | [Implement 2026-11-12 second audit HUB-031–048](../.local-ai-hub/plans/plan_951fb1e76b30.plan.json) | blocked, done |
| Částečně / neověřeno | [Encrypted Local AI Hub diagnostic export](../.local-ai-hub/plans/plan_a169449339bc.plan.json) | in_progress |
| Částečně / neověřeno | [Implement 2026-11-12 audit roadmap](../.local-ai-hub/plans/plan_a543955bee5d.plan.json) | in_progress, planned |
| Částečně / neověřeno | [Cross-vendor retrieval acceleration](../.local-ai-hub/plans/plan_ad8164af4995.plan.json) | no task rows |
| Částečně / neověřeno | [Audit Round 3: findings and remediation plan (commit 2176b0e)](../.local-ai-hub/plans/plan_audit_round3_fixes_20261108.plan.json) | no task rows |
| Částečně / neověřeno | [Audit Round 4: fixes (commit 2176b0e)](../.local-ai-hub/plans/plan_audit_round4_fixes_20261108.plan.json) | blocked, done |
| Částečně / neověřeno | [Audit Round 5: fixes and regression tests (commit 2176b0e)](../.local-ai-hub/plans/plan_audit_round5_fixes_20261108.plan.json) | blocked, done |
| Částečně / neověřeno | [Audit Round 6: fixes and regression tests (commit 2176b0e)](../.local-ai-hub/plans/plan_audit_round6_fixes_20261108.plan.json) | done, in_progress |
| Částečně / neověřeno | [Local AI Hub canonical cleanup](../.local-ai-hub/plans/plan_canonical_cleanup_20261124.plan.json) | in_progress, planned |
| Částečně / neověřeno | [Unified Local AI Hub completion plan](../.local-ai-hub/plans/plan_e2840d6c5f47.plan.json) | blocked, done, in_progress |
| Částečně / neověřeno | [Preprocessing file-card fine-tuning pilot](../.local-ai-hub/plans/plan_eed2783af553.plan.json) | done |
| Částečně / neověřeno | [Close missing evaluation prompt scenarios](../.local-ai-hub/plans/plan_eval_prompt_gaps_20261108.plan.json) | in_progress |
| Částečně / neověřeno | [Installer FP4 model audit and routing](../.local-ai-hub/plans/plan_f0c6b798eaa8.plan.json) | no task rows |
| Částečně / neověřeno | [Preprocessing progress overview](../.local-ai-hub/plans/plan_f0cdfd4d6330.plan.json) | blocked, in_progress |
| Částečně / neověřeno | [Git Change Intelligence & Commit Orchestration](../.local-ai-hub/plans/plan_git_change_intelligence.plan.json) | in_progress |
| Částečně / neověřeno | [Git Change Intelligence end-to-end](../.local-ai-hub/plans/plan_git_change_intelligence_completion.plan.json) | in_progress |
| Částečně / neověřeno | [Git-first unified project intelligence V4](../.local-ai-hub/plans/plan_git_first_project_intelligence_v4.plan.json) | in_progress |
| Částečně / neověřeno | [Publish selected models and auto-provision on demand](../.local-ai-hub/plans/plan_hf_model_provision_20261123.plan.json) | in_progress |
| Částečně / neověřeno | [Bound stale RAG cleanup and restore MCP responsiveness](../.local-ai-hub/plans/plan_hub_mcp_responsiveness.plan.json) | in_progress |
| Částečně / neověřeno | [Local AI Hub automatic releases and updates](../.local-ai-hub/plans/plan_managed_autoupdates.plan.json) | completed, in_progress |
| Částečně / neověřeno | [PR #10 — Native desktop replacement](../.local-ai-hub/plans/plan_pr10_native_desktop.plan.json) | completed, in_progress |
| Částečně / neověřeno | [Smart, Fast and Polyglot Preprocessing Pipeline](../.local-ai-hub/plans/plan_smart_polyglot_preprocessing.plan.json) | no task rows |
| Částečně / neověřeno | [SQLite factory and performance optimization](../.local-ai-hub/plans/plan_sqlite_unify_and_performance_20261108.plan.json) | completed, in_progress |
| Částečně / neověřeno | [Technical audit v6.0.0 and prioritized fix plan (commit 2176b0e)](../.local-ai-hub/plans/plan_technical_audit_v6_20261108.plan.json) | cancelled, completed, done, in_progress |
| Částečně / neověřeno | [Verified Execution Engine completion](../.local-ai-hub/plans/plan_vee_completion.plan.json) | blocked, completed, in_progress |

### Specifikace (37; 3 dokončeno podle plánů, 34 částečně / neověřeno)

| Stav | Specifikace |
|---|---|
| Dokončeno podle uzavřeného plánu | [2026-11-09-exclusive-preprocessing-mode.md](../docs/superpowers/specs/2026-11-09-exclusive-preprocessing-mode.md) |
| Dokončeno podle uzavřeného plánu | [2026-11-12-deterministic-installer-design.md](../docs/superpowers/specs/2026-11-12-deterministic-installer-design.md) |
| Dokončeno podle uzavřeného plánu | [2026-11-24-lah-8-1-0-completion-design.md](../docs/superpowers/specs/2026-11-24-lah-8-1-0-completion-design.md) |
| Částečně / neověřeno | [2026-11-07-next-gen-preprocessing-improvements-design.md](../docs/superpowers/specs/2026-11-07-next-gen-preprocessing-improvements-design.md) |
| Částečně / neověřeno | [2026-11-07-smart-polyglot-preprocessing-design.md](../docs/superpowers/specs/2026-11-07-smart-polyglot-preprocessing-design.md) |
| Částečně / neověřeno | [2026-11-08-remove-hub-api-token-design.md](../docs/superpowers/specs/2026-11-08-remove-hub-api-token-design.md) |
| Částečně / neověřeno | [2026-11-09-cross-vendor-embedding-acceleration-design.md](../docs/superpowers/specs/2026-11-09-cross-vendor-embedding-acceleration-design.md) |
| Částečně / neověřeno | [2026-11-09-encrypted-diagnostic-export-design.md](../docs/superpowers/specs/2026-11-09-encrypted-diagnostic-export-design.md) |
| Částečně / neověřeno | [2026-11-09-laya-decision-service.md](../docs/superpowers/specs/2026-11-09-laya-decision-service.md) |
| Částečně / neověřeno | [2026-11-09-trace-inspector-history-and-output.md](../docs/superpowers/specs/2026-11-09-trace-inspector-history-and-output.md) |
| Částečně / neověřeno | [2026-11-10-existing-hub-cards-data-export.md](../docs/superpowers/specs/2026-11-10-existing-hub-cards-data-export.md) |
| Částečně / neověřeno | [2026-11-10-laya-active-decision-service-training-capture.md](../docs/superpowers/specs/2026-11-10-laya-active-decision-service-training-capture.md) |
| Částečně / neověřeno | [2026-11-10-local-model-finetuning-scaffold.md](../docs/superpowers/specs/2026-11-10-local-model-finetuning-scaffold.md) |
| Částečně / neověřeno | [2026-11-10-preprocessing-card-model-evaluation.md](../docs/superpowers/specs/2026-11-10-preprocessing-card-model-evaluation.md) |
| Částečně / neověřeno | [2026-11-11-c10-negative-knowledge-fts-ranking.md](../docs/superpowers/specs/2026-11-11-c10-negative-knowledge-fts-ranking.md) |
| Částečně / neověřeno | [2026-11-11-gpu-capacity-coadmission.md](../docs/superpowers/specs/2026-11-11-gpu-capacity-coadmission.md) |
| Částečně / neověřeno | [2026-11-19-managed-autoupdates-design.md](../docs/superpowers/specs/2026-11-19-managed-autoupdates-design.md) |
| Částečně / neověřeno | [2026-11-21-complete-modular-decomposition-design.md](../docs/superpowers/specs/2026-11-21-complete-modular-decomposition-design.md) |
| Částečně / neověřeno | [2026-11-23-high-max-model-routing-design.md](../docs/superpowers/specs/2026-11-23-high-max-model-routing-design.md) |
| Částečně / neověřeno | [2026-11-23-huggingface-model-auto-provisioning-design.md](../docs/superpowers/specs/2026-11-23-huggingface-model-auto-provisioning-design.md) |
| Částečně / neověřeno | [2026-11-23-installer-fp4-model-audit.md](../docs/superpowers/specs/2026-11-23-installer-fp4-model-audit.md) |
| Částečně / neověřeno | [2026-11-23-laya-full-provider-integration.md](../docs/superpowers/specs/2026-11-23-laya-full-provider-integration.md) |
| Částečně / neověřeno | [2026-11-23-preprocessor-stale-rag-cleanup.md](../docs/superpowers/specs/2026-11-23-preprocessor-stale-rag-cleanup.md) |
| Částečně / neověřeno | [2026-11-23-v8-embedding-reset.md](../docs/superpowers/specs/2026-11-23-v8-embedding-reset.md) |
| Částečně / neověřeno | [2026-11-24-local-ai-hub-canonical-cleanup-design.md](../docs/superpowers/specs/2026-11-24-local-ai-hub-canonical-cleanup-design.md) |
| Částečně / neověřeno | [2026-11-24-preprocess-qwen3b-default.md](../docs/superpowers/specs/2026-11-24-preprocess-qwen3b-default.md) |
| Částečně / neověřeno | [2026-11-25-git-first-unified-project-intelligence-v4.md](../docs/superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md) |
| Částečně / neověřeno | [2026-11-25-opencode-max-integration.md](../docs/superpowers/specs/2026-11-25-opencode-max-integration.md) |
| Částečně / neověřeno | [2026-11-26-agent-facing-response-signal-cleanup-design.md](../docs/superpowers/specs/2026-11-26-agent-facing-response-signal-cleanup-design.md) |
| Částečně / neověřeno | [2026-11-26-pr9-practical-business-acceptance.md](../docs/superpowers/specs/2026-11-26-pr9-practical-business-acceptance.md) |
| Částečně / neověřeno | [2026-11-27-gci-large-snapshot-sessions-design.md](../docs/superpowers/specs/2026-11-27-gci-large-snapshot-sessions-design.md) |
| Částečně / neověřeno | [2026-11-27-git-change-intelligence-commit-orchestration.md](../docs/superpowers/specs/2026-11-27-git-change-intelligence-commit-orchestration.md) |
| Částečně / neověřeno | [2026-11-27-pr10-native-desktop-design.md](../docs/superpowers/specs/2026-11-27-pr10-native-desktop-design.md) |
| Částečně / neověřeno | [2026-11-27-verified-execution-engine-design.md](../docs/superpowers/specs/2026-11-27-verified-execution-engine-design.md) |
| Částečně / neověřeno | [2026-11-28-agent-usable-mcp-responses-design.md](../docs/superpowers/specs/2026-11-28-agent-usable-mcp-responses-design.md) |
| Částečně / neověřeno | [2026-11-30-integrate-all-branches-and-prs.md](../docs/superpowers/specs/2026-11-30-integrate-all-branches-and-prs.md) |
| Částečně / neověřeno | [2026-12-01-windows-setup-wizard-design.md](../docs/superpowers/specs/2026-12-01-windows-setup-wizard-design.md) |

### Textové implementační plány (27; 2 dokončeno podle plánu, 25 částečně / neověřeno)

| Stav | Plán |
|---|---|
| Částečně / neověřeno | [2026-11-07-next-gen-preprocessing-improvements.md](../docs/superpowers/plans/2026-11-07-next-gen-preprocessing-improvements.md) |
| Částečně / neověřeno | [2026-11-07-smart-polyglot-preprocessing.md](../docs/superpowers/plans/2026-11-07-smart-polyglot-preprocessing.md) |
| Částečně / neověřeno | [2026-11-07-v6-clean-slate-release.md](../docs/superpowers/plans/2026-11-07-v6-clean-slate-release.md) |
| Částečně / neověřeno | [2026-11-09-cross-vendor-embedding-acceleration.md](../docs/superpowers/plans/2026-11-09-cross-vendor-embedding-acceleration.md) |
| Dokončeno podle plánu | [2026-11-09-exclusive-preprocessing-mode.md](../docs/superpowers/plans/2026-11-09-exclusive-preprocessing-mode.md) |
| Částečně / neověřeno | [2026-11-10-local-model-finetuning-scaffold.md](../docs/superpowers/plans/2026-11-10-local-model-finetuning-scaffold.md) |
| Částečně / neověřeno | [2026-11-13-second-audit-hub031-048.md](../docs/superpowers/plans/2026-11-13-second-audit-hub031-048.md) |
| Částečně / neověřeno | [2026-11-15-laya-extended-integration.md](../docs/superpowers/plans/2026-11-15-laya-extended-integration.md) |
| Částečně / neověřeno | [2026-11-18-antigravity-policy-size.md](../docs/superpowers/plans/2026-11-18-antigravity-policy-size.md) |
| Částečně / neověřeno | [2026-11-19-managed-autoupdates.md](../docs/superpowers/plans/2026-11-19-managed-autoupdates.md) |
| Částečně / neověřeno | [2026-11-21-complete-modular-decomposition.md](../docs/superpowers/plans/2026-11-21-complete-modular-decomposition.md) |
| Částečně / neověřeno | [2026-11-23-fp4-q4-model-evaluation.md](../docs/superpowers/plans/2026-11-23-fp4-q4-model-evaluation.md) |
| Částečně / neověřeno | [2026-11-23-hf-model-auto-provisioning.md](../docs/superpowers/plans/2026-11-23-hf-model-auto-provisioning.md) |
| Částečně / neověřeno | [2026-11-23-high-max-model-routing.md](../docs/superpowers/plans/2026-11-23-high-max-model-routing.md) |
| Částečně / neověřeno | [2026-11-23-laya-full-provider-integration.md](../docs/superpowers/plans/2026-11-23-laya-full-provider-integration.md) |
| Částečně / neověřeno | [2026-11-23-preprocessor-stale-rag-cleanup.md](../docs/superpowers/plans/2026-11-23-preprocessor-stale-rag-cleanup.md) |
| Částečně / neověřeno | [2026-11-23-v8-embedding-reset.md](../docs/superpowers/plans/2026-11-23-v8-embedding-reset.md) |
| Dokončeno podle plánu | [2026-11-24-lah-8-1-0-completion.md](../docs/superpowers/plans/2026-11-24-lah-8-1-0-completion.md) |
| Částečně / neověřeno | [2026-11-24-local-ai-hub-canonical-cleanup.md](../docs/superpowers/plans/2026-11-24-local-ai-hub-canonical-cleanup.md) |
| Částečně / neověřeno | [2026-11-24-preprocess-qwen3b-default.md](../docs/superpowers/plans/2026-11-24-preprocess-qwen3b-default.md) |
| Částečně / neověřeno | [2026-11-25-git-first-unified-project-intelligence-v4.md](../docs/superpowers/plans/2026-11-25-git-first-unified-project-intelligence-v4.md) |
| Částečně / neověřeno | [2026-11-25-opencode-max-integration.md](../docs/superpowers/plans/2026-11-25-opencode-max-integration.md) |
| Částečně / neověřeno | [2026-11-27-git-change-intelligence-completion.md](../docs/superpowers/plans/2026-11-27-git-change-intelligence-completion.md) |
| Částečně / neověřeno | [2026-11-27-pr10-native-desktop.md](../docs/superpowers/plans/2026-11-27-pr10-native-desktop.md) |
| Částečně / neověřeno | [2026-11-28-agent-usable-mcp-responses.md](../docs/superpowers/plans/2026-11-28-agent-usable-mcp-responses.md) |
| Částečně / neověřeno | [2026-11-28-gci-bounded-graph-finalization.md](../docs/superpowers/plans/2026-11-28-gci-bounded-graph-finalization.md) |
| Částečně / neověřeno | [2026-12-01-windows-setup-wizard.md](../docs/superpowers/plans/2026-12-01-windows-setup-wizard.md) |

### Dokumentační handoffy (4; 0 dokončeno, 4 historické / částečné)

| Stav | Handoff |
|---|---|
| Částečně / vyžaduje revalidaci | [PR9_REMAINING_HANDOFF_2026-11-30.md](../docs/PR9_REMAINING_HANDOFF_2026-11-30.md) |
| Částečně / vyžaduje revalidaci | [PREPROCESSING_REPAIR_HANDOFF_2026-11-17.md](../docs/PREPROCESSING_REPAIR_HANDOFF_2026-11-17.md) |
| Částečně / vyžaduje revalidaci | [2026-11-15-fifth-audit-agent-remaining.md](../docs/handoffs/2026-11-15-fifth-audit-agent-remaining.md) |
| Částečně / vyžaduje revalidaci | [2026-11-15-fifth-audit-followup.md](../docs/handoffs/2026-11-15-fifth-audit-followup.md) |

### Ostatní dokumentace

- Udržované návody a reference z `docs/README.md` zůstávají pracovní dokumentací; jejich přítomnost ani kontrola odkazů neznamená uzavření všech projektových požadavků.
- Dated audity, reports, history snapshots a completion reports zůstávají dokončenými historickými záznamy, ale jejich nálezy a validační výsledky jsou platné jen pro uvedenou revizi. Relevantní neuzavřené oblasti jsou shrnuté v oddílech 5–8 tohoto soupisu.
- Názvy `handoff` ve zdrojovém kódu a testech nejsou dokumentační handoffy a do počtu výše nevstupují.
- Tato křížová tabulka sjednocuje status a navigaci; zachovává specifikace a historické důkazy. Nevytváří druhý task board a nenahrazuje živý planner.
