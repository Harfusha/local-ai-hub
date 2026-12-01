# Local AI Hub: audit sjednoceného masteru a integrační opravy

**Datum:** 1. prosince 2026, Europe/Prague.
**Auditovaný základ:** [`77fa31e55deafd3922c07dd89809b3ccff31e874`](https://github.com/Harfusha/local-ai-hub/commit/77fa31e55deafd3922c07dd89809b3ccff31e874).
**Navazující výchozí revize PR #13:** `3bb1321a233eb64b0c79d550a0ffce953edfce73`.
**Stav práce:** probíhá dokončování oprav a ověření integrovaného kandidáta. Tento dokument není prohlášení o production readiness ani druhý task board. Stav práce je v existujícím plánu `plan_e2840d6c5f47`, úkol `task_audits`.

## 1. Závěr auditu výchozího stavu

Sjednocený master obsahuje požadovaný Rust desktop, Git Change Intelligence a Verified Execution Engine. V této revizi však není spustitelný: Python má několik syntaktických chyb po merge, konstruktor kontextového kompilátoru neodpovídá jeho volání a Rust desktop má chyby překladu. I po jejich odstranění by skutečný desktopový proces selhal na chybném předání argumentu do Python bridge.

Závažnější část nálezů se týká zachování významu dat. Serializace Git tasku ztrácí ověřovací graf a jeho typy důkazů. Handoff odmítá právě ty kontrakty, které nový runtime vyžaduje. Invalidace verifikace maže ručně zadané blokery. Migrační řetěz skládá vzájemně neslučitelné požadavky na různé verze stejné databáze. Jsou to funkční chyby hlavních pracovních cest, nikoliv kosmetika.

Merge rovněž obnovil odstraněný webový dashboard, duplicitní dispatch větve a staré testové kontrakty. V několika místech zůstalo volání nové funkce, ale její implementaci nahradila starší větev. Příkladem je VEE context: registrace očekává nový kompilátor, zatímco z jeho těla zmizely next obligation, filtrování ověřených důkazů a související zdrojový kontext.

### Původ zdrojů a důkazů

Na začátku práce byl vzdáleně dostupný pouze starší master `660bd4b4`. Během auditu byl zveřejněn skutečně sjednocený `77fa31e5`. Opravná větev byla přenesena na tento nový základ; relevantní opravy byly sloučeny po jednotlivých konfliktech, již opravené části nebyly znovu nahrazovány. Dřívější nedostupnost zdroje je vyřešená a není aktuálním blockerem.

Starší CI běh [46509202113](https://github.com/Harfusha/local-ai-hub/actions/runs/46509202113) ani testy samostatných feature větví nejsou důkazem výsledné revize. Níže uvedené současné výsledky jsou oddělené od historických reprodukcí.

## 2. Klasifikace

- **P0:** aplikaci nelze spustit nebo sestavit; hlavní cesta selže při každém použití.
- **P1:** ztráta významu či integrity dat, nesprávná verifikace, nedokončitelný workflow, nefunkční instalace nebo upgrade.
- **P2:** omezenější funkční chyba, chybné pořadí/stránkování, nekonzistentní návod nebo ověřovací kontrakt.

„Opraveno“ znamená implementovanou změnu s uvedenou regresí. Úspěšný dílčí test sám o sobě neuzavírá akceptaci celé aplikace.

## 3. Spuštění a integrace

| ID | Priorita | Nález a dopad | Náprava a důkaz |
|---|---|---|---|
| INT-01 | P0 | `agent_task_mutation.resume` obsahuje duplicitní keyword argumenty. Import Agent OS končí `SyntaxError`. | Odstraněné duplicitní argumenty, zachovaný původní scope/revision fence. Ověřeno kompilací. |
| INT-02 | P0 | Stejné duplicity jsou v MCP podpisu a HTTP task transition. Server se nedostane k obsluze požadavku. | Sjednocené podpisy a forwarding v `mcp_tools_coord.py`, `http_post_tasks.py`. |
| INT-03 | P0 | `app_runtime` předává `repository_tools` a `code_index` do starého `ContextCompiler`. Inicializace aplikace končí `TypeError`. | Obnoven celý VEE context kontrakt, nikoliv pouze odstraněné argumenty; zachována nová GCI integrace a předána skutečná konfigurace. |
| INT-04 | P0 | Desktop má neuzavřený blok v `trace.rs`, chybějící `Clone`, nesprávný návrat při stránkování a odkaz na odstraněný snapshot view. | Opravené integrační body; 426 Rust testů prošlo po první opravě aktuálního merged základu. |
| INT-05 | P0 | Skutečné `tools/desktop.py --bridge` volá `dispatch(..., progress=...)`, který argument nepřijímá. Přímé unit testy to neodhalí. | Opravená skutečná procesová cesta; subprocess bridge, HTTP lifecycle i spuštěné nativní okno byly ověřené. Přesný platformní rozsah uvádí část o akceptaci. |
| INT-06 | P1 | Bridge postrádá importy `closing`, `base64`, `quote`; aktualizace navíc odkazují na zastíněný `http.client`. | Doplněné přesné závislosti a regresní průchod event/vision/trace/update cest. |
| INT-07 | P1 | Merge obnovil část starého webového frontend runtime, přestože jeho závislé moduly už neexistují. | Odstraněny čtyři runtime/assets soubory a čistě browserové testy; HTTP incident a configuration coverage zachovaná. `check_desktop_cutover.py` prochází. |
| INT-08 | P2 | Nedosažitelná stará Git commit handler větev zůstává vedle nového řízeného commit workflow. | Odstraněný dispatch pro retired `synthesize_commit`; nedoplňuje se runtime alias. |

## 4. Integrita Git-first stavu

### Úplnost projekce

Obnova odvozené SQLite musí vycházet z úplného, ověřeného canonical vstupu. Uživatelský listing, který vynechá poškozený soubor, nelze použít jako důkaz, že záznam přestal existovat. Opravná cesta ověřuje soubory, jejich project identity a publication epoch před změnou řádků. JSON conflict marker ani poškozená data nesmějí být interpretovány jako smazání.

| ID | Priorita | Nález a dopad | Náprava |
|---|---|---|---|
| DATA-01 | P1 | Neúplné čtení canonical inventáře mohlo odstranit předchozí projekci chybějícího záznamu. | Validovaný bounded inventář tasků, memory, incidentů a otázek před transakcí; chyba uvádí konkrétní cestu. |
| DATA-02 | P1 | Foreign `project_id` mohl vstoupit do projekce; zpracování memory měnilo vnější projektovou proměnnou. | Shoda s manifestem u každého záznamu a jedna stabilní projektová identita. |
| DATA-03 | P1 | Cache hlásila aktuální data i po zmizení databáze, tabulek nebo vlastněných řádků. | Ověření protějšku cache, obnova chybějícího stavu a vytvoření prvního state adresáře. |
| DATA-04 | P1 | Nové canonical tasky nebyly vyhledatelné přes již otevřený TaskStore. | Task search index se aktualizuje v jedné transakci s projekcí. |
| DATA-05 | P2 | Přesun checkoutu zachovával starý `context.worktree_id`. | Context se obnovuje společně se scope checkpointem. |
| DATA-06 | P1 | Neúspěšná obnova mohla ponechat značku starého úspěchu a následující čtení vrátilo cache. | Při zahájení rebuild se zneplatní success marker; vlastní předchozí datové řádky zůstávají při rollbacku zachované. |
| DATA-07 | P1 | Cached čtení nerespektovalo rozpracovanou publikaci. | Kontrola publication epoch platí i na rychlé cache cestě. |
| DATA-08 | P1 | Git task serializer zahazoval `slo_profile.verified_execution`; po klonu mizely závislosti, evidence types a další povinnosti. | Přenos pouze portable VEE profilu, validace grafu, zachování úplného kontraktu při rebuild. |
| DATA-09 | P1 | Canonical task měl limit 32 kritérií a čtečku 10 KB/200 řádků, VEE připouští 512 kritérií. Větší task nebylo možné publikovat/obnovit. | Task-specific limit 1 MiB, úplné bounded čtení, kontrola race/revision a stejný limit offline migrace. Ostatní knowledge zůstává omezené původním limitem. |

Zdrojové části: `repo_agent_state.py`, `repo_project_tasks.py`, `repo_knowledge.py`, `agent_state_migration.py`. Nové regrese: `test_agent_state_projection_integrity.py`, `test_git_first_verified_execution.py`.

### Životnost a vztahy paměti

Ztráta `expires_at` mění dočasnou informaci na zdánlivě trvalou. Ztráta `contradicts_record_id` nebo `supersedes_record_id` mění vztahy mezi závěry. Časová metadata proto nejsou nepodstatná účetní pole.

| ID | Priorita | Nález | Náprava |
|---|---|---|---|
| MEM-01 | P1 | Builder a offline migrace nepřenášely všechny časy, expiraci a vazby. | Zachované `created_at`, `updated_at`, `expires_at`, contradiction a supersession přes builder, migraci i projekci. |
| MEM-02 | P2 | JSON string mohl být znovu zakódován včetně doslovných uvozovek. | Hodnota se dekóduje jednotně, ne podle prvního znaku. |
| MEM-03 | P2 | Bool, nekonečno, NaN a nesprávné typy metadat mohly projít nebo vyvolat nesprávnou chybu. | Konečná nezáporná čísla, rozlišení nuly od nepřítomnosti, kontrola canonical relationship ID. |
| MEM-04 | P2 | Aktualizace existující projekce zachovávala lokální datum vložení místo canonical `created_at`. | Shodná metadata po aktualizaci i po čistém rebuild. |

Jednorázová migrace se neopakuje skrytě a zdrojová offline databáze se nepřepisuje. Pokud již stará dokončená migrace údaje ztratila, nelze je odvodit z výsledného souboru; je potřeba uchovaný původní stav. Oprava nefalšuje chybějící historii.

## 5. Verified Execution a kontext

| ID | Priorita | Nález a dopad | Náprava / probíhající práce |
|---|---|---|---|
| VEE-01 | P1 | Merge odstranil implementaci next obligation, bounded execution summary, source/related context a portable historical leads. | Obnoveno z příslušné feature implementace při zachování nových GCI a memory cest. Cílená sada ověřuje 100 povinností bez opakování celého seznamu. |
| VEE-02 | P1 | Context prezentoval neověřené receipt řádky jako prokázanou verifikaci. | Strukturovaný task čerpá stav z execution evaluatoru; prostá přítomnost receipt není důkaz úspěchu. |
| VEE-03 | P1 | `VerificationStore.record_change` sestavil nový checkpoint bez lidských blockerů. | Aktualizují se pouze affected paths a odvozený state; ostatní checkpoint pole zůstávají zachovaná. |
| VEE-04 | P1 | Současná operátorská editace checkpointu mohla být přepsána invalidací důkazů. | Aktualizace používá očekávaný snapshot timestamp; konflikt zastaví změnu před publikací change intent. |
| VEE-05 | P1 | Handoff zakazuje každý neprázdný SLO profil, ale nový TaskStore bez explicitního VEE profilu task nevytvoří. | Handoff přenáší a validuje pouze portable VEE graf. Regrese ověřují 512 kritérií a vyloučení čerstvých lokálních důkazů; omezení repository/changes scope zůstává explicitní. |
| VEE-06 | P2 | Dokumentace tvrdí „opt-in“ a příklady vynechávají povinný version/evidence type. | Aktivní příklady, provider generátor i desktop vytvářejí explicitní version/evidence type; návrat legacy tolerance není součástí opravy. |

Samostatný úspěch `plan_validate` není authentic command receipt. Publikované historické poznatky nejsou nové důkazy. Žádná oprava nemění tento rozdíl ani nevyrábí verifikaci za uživatele.

## 6. Desktop a observabilita

| ID | Priorita | Nález | Oprava |
|---|---|---|---|
| UI-01 | P1 | Čtecí operace se klasifikovaly jako mutace; různé stránky/detaily se potlačily jako duplicita. | Identita čtení zahrnuje přesné argumenty; skutečné mutace zůstávají chráněné před opakováním. |
| UI-02 | P1 | Starší pomalá odpověď nebo chyba přepsala novější filtr či detail. | Fencing odpovědí podle view a posledního požadavku. |
| UI-03 | P2 | Na limitu trace bufferu se ihned zahodila právě vyžádaná starší stránka. | Směr retence respektuje směr stránkování. |
| UI-04 | P2 | Reset trace kurzoru zachoval stará gap upozornění. | Reset odstraní i odvozená upozornění a počitadla. |
| UI-05 | P1 | VEE UI nabízí disposition `resolve`, který backend nepřijímá. | UI používá skutečné podporované akce. |
| UI-06 | P1 | Nový Rust task form a extrahovaný Python handler používají jiný tvar kontraktu; novější handler byl zastíněný. | Rust formulář i Python bridge používají společný typovaný kontrakt; přenos metadat, závislostí a plan bindingu ověřují skutečné bridge/HTTP scénáře. |
| UI-07 | P2 | Některým novým ovládacím prvkům chybí přístupné názvy. | Doplněny významové labely v nových execution/change views. |

Odstranění starého dashboardu není odstranění veřejného HTTP/MCP/CLI rozhraní. Čistě HTML/JavaScript testy jsou odstraněné s retired implementací; testy stále platného HTTP chování jsou zachované. Funkční paritu nástupce je potřeba ověřovat přes skutečný Rust/bridge/backend kontrakt a provozní acceptance, nikoliv přes přítomnost názvu view v seznamu.

## 7. Instalace, upgrade a vydání

| ID | Priorita | Nález | Náprava / stav |
|---|---|---|---|
| REL-01 | P1 | Sdist neobsahoval dvě embedded OpenSans TTF ani licenci. Desktop sestavený z distribuovaného zdroje nemá své compile-time vstupy. | `MANIFEST.in` zahrnuje fonty i licenci; test kontroluje skutečný vytvořený sdist. Normální portable checkout již licenci zahrnoval. |
| REL-02 | P1 | `requirements-core.txt` neobsahuje Pillow, instalátor poté registruje package přes `--no-deps`. | Installer dependency parity s `pyproject.toml`; kompatibilní Pillow 12. |
| REL-03 | P1 | Release kontrola mohla při selhání/timeoutu `git ls-files` použít neúplný inventář. | Selhání inventury blokuje úspěch, NUL formát chrání neobvyklé názvy cest. |
| REL-04 | P2 | Desktop CI spouštělo Clippy před instalací systémových knihoven a opakovalo build/test po podpisu. | Správné pořadí závislostí, odstraněné duplicitní kroky a stale dashboard selector. |
| REL-05 | P1 | Složená migrace VEE kontroluje starý snapshot layout v2 i nový v3 současně. Žádný stav nemůže projít oběma. | Oddělené invarianty konkrétního kroku a celého složeného řetězce; historická schémata procházejí migracemi v pořadí. |
| REL-06 | P1 | Dvě filename migrace kolidují: jedna zachovává ověřený původní soubor, druhá jej považuje za konflikt. | Jednorázový převod archivuje starý soubor pod `archives/agent-state-filename-v1`; běžící aplikace čte výhradně `agent_state.sqlite`. Celý převod je součástí původní zálohované transakce. |
| REL-07 | P1 | Čerstvá inicializace deklaruje novou state verzi bez požadované Git snapshot databáze. | Čerstvá inicializace vytváří všechny povinné databáze a integrity checks kontrolují jejich současné schéma. |
| REL-08 | P2 | Příprava release neaktualizuje product version v issue šabloně a podporovanou major verzi SECURITY. | Úzce cílené změny metadat a jejich zahrnutí do release commitu. |
| REL-09 | P1 | Source snapshot byl označený jako stable/production přestože základní start/build selhávají. | Stav `release-candidate`; readiness se odvozuje od aktuálního gate, nikoliv od starého textu. |

## 8. MCP, vizuální porovnání a testovací kontrakty

MCP odmítnutí při 128 tokenech zahodilo `next_action=request_larger_response_budget`. Agent pak věděl, že požadavek selhal, ale neznal proveditelnou obnovu. Nová kompakce prioritizuje akční odpověď před volitelnými účetními údaji a stále měří celý skutečný MCP envelope. Regrese ověřuje oba context nástroje a compact/minimal profily; identita artefaktu je zachovaná v odpovídajícím větším budgetu. Chyba původního zdroje se nemění na anonymní budget error.

Vizuální porovnání označilo za pixelově totožné neprůhledný a průhledný objekt stejné barvy i bílý obrázek po změně rozměrů. Oprava porovnává premultiplied RGB a alpha po kanálech, kontroluje rozměry a toleranci. Zcela neviditelná RGB metadata nesmějí vytvořit falešný rozdíl. Docstring už netvrdí, že funkce volá vision model.

PyTorch zůstává volitelná numerická závislost. Povinná CPU CI úloha jej skutečně importuje a provádí numerické testy; packaging na ní závisí. Pillow je nyní povinná runtime závislost desktop vision, nikoliv pouze optional extra. Konfigurace minimal/core a ML prostředí se nesmí vzájemně vylučovat.

Testy odhalily také skutečný merge balast: duplicitní keyword arguments, duplicitní route keys, helper vložený doprostřed testu s nedosažitelnými assertions, chybějící fixtures/importy a zbytky retired runtime kontraktů. Jejich oprava zachovává smysl scénáře a používá současný typed contract. Nejde o povolení legacy formátu v produkci.

## 9. Low-quality místa a balast

1. **Rozpad rozhraní při merge.** Deklarace, konstruktory, runtime dispatch a formuláře nebyly ověřené společně. Přímé unit testy nevystihují cestu spuštěného bridge. Opravy přidávají procesové a round-trip regrese právě na těchto hranicích.
2. **Duplicitní dispatch.** Dvě větve stejné operace vypadají jako dvě implementované funkce, ale jedna je nedosažitelná a zastíní novější kontrakt. Zjištěné duplicity jsou odstraněné.
3. **Znovu zavedený retired frontend.** Přes 14 tisíc řádků zdrojů a výhradně browserových testů se vrátilo po merge. Byly odstraněné s kontrolou, že HTTP coverage zůstává.
4. **Historické PASS vydávané za aktuální stav.** Dokumenty obsahují opakované výsledky jiných větví a hashů. Tyto výsledky jsou historická evidence, nikoliv aktuální release gate. Aktivní vstup musí uvádět přesnou revizi a zbývající hranice ověření.
5. **Kontrakty bez společných regresí.** VEE limit, canonical limit a reader limit byly jiné. Nové clone/rebuild/handoff testy ověřují význam celého kontraktu napříč vrstvami.
6. **Statický skill snapshot odkazuje na odstraněnou akci.** Provider balíčky znovu nabízely `plan_adopt_legacy_board`; odstraněno. Jednorázová updater migrace tím nezaniká.
7. **Dynamické sdílení MCP server modulu.** Zdánlivě nepoužitý import může být používán přes module attributes. Export skutečného helperu je zachovaný v `__all__`; mechanické mazání podle lintu by rozbilo runtime.
8. **Fixture drift nesmí být maskován runtime kompatibilitou.** Test bez project identity nebo explicitního evidence type není platný nový task. Opravuje se fixture a reálně se znovu ověří původní behaviorální vlastnost.

## 10. Nálezy navazující kontroly PR #13

První oprava rozchodila základ, ale další kontrola na revizi `3bb1321a` odhalila chyby v cestách přes více vrstev. CI této revize mělo mimo jiné 936 selhání a 112 setup/teardown chyb v plné linuxové sadě. Toto číslo není počet nezávislých produktových vad: část selhání způsobila jediná chyba sdíleného modulového proxy, část neplatné fixtures a část skutečné vady runtime. Každý z těchto případů se posuzuje samostatně.

### Trvalý stav, úkoly a soubory

| ID | Priorita | Reprodukovaný problém | Změna a požadovaná vlastnost |
|---|---|---|---|
| DATA-10 | P1 | Po změně zdrojů Git analýza nezobrazila úkol s již neaktuálními důkazy; stale evidence vypadala jako neexistující task. | Čtecí vyhledání úkolu může přeskočit pouze shodu snapshotu, vždy zachová project/root/worktree identitu. Mutující cesty nadále vyžadují aktuální snapshot. |
| DATA-11 | P1 | Capture checkpointu četl relativní `affected_paths` vůči cwd, zatímco rollback očekával absolutní cesty. Mohlo se zachytit jiné místo nebo vzniknout nepoužitelný checkpoint. | Capture je vázaný na skutečný task root; snapshoty mají absolutní klíče, přesné UTF-8 bytes, kontrolu běžného souboru a identity, limit 128 souborů a 4 MiB souhrnně. Odmítnutý capture nevytvoří událost. |
| DATA-12 | P1 | Rollback obnovil soubory a potom selhal na starém server-managed scope. Zápis textu navíc na Windows mohl změnit CRLF na CRCRLF. | Nový rollback ověřuje scope, CAS, aktivní fence a odpovědní budget před první změnou. Pod společnými zámky uloží privátní trvalý journal, obnovuje přesné bajty a při nepotvrzeném commitu kompenzuje soubory i canonical task. Potvrzený commit se nevrací ani neopakuje. Recovery kontroluje aktuální obsah i identitu journalu znovu pod zámkem; soubory, metadata a POSIX nadřazené adresáře mají fsync. |
| DATA-13 | P1 | Obnovení Git projekce vymazalo lokální `checkpoint.evidence_ids`, přestože skutečný source evidence artefakt stále existoval. | Lokální reference se zachovají jen pro tentýž task, projekt, fyzický root a worktree při nezměněném portable checkpointu/kontraktu. Nový klon je nepřebírá. Změněné zdroje učiní důkaz neaktuálním, nikoli neviditelným. |
| DATA-14 | P1 | Kompakce paměti zacházela s Git-owned projektovou pamětí jako s lokálním SQLite obsahem; běžný update mohl nepřímo změnit scope. | Git-owned paměť se z lokální kompakce vylučuje a zachovává canonical task/branch scope. Převod lokální paměti má samostatnou explicitní promotion operaci. |
| DATA-15 | P1 | Steering a editace plánu nezachovaly typovaný VEE graf; změna kritérií mohla projít bez odpovídajících obligations. | Graf se přenáší a validuje společně s kritérii. Nový či odstraněný graf nemůže obcházet mark-done pravidla. |
| DATA-16 | P1 | Vlastní povolený patch změnil zdrojový snapshot a následně zablokoval dokončení/recovery stejného fenced pokusu. | Refresh po vlastním zápisu je omezený na server-owned pending bariéru a aktivní commit guard, se stabilní identitou a CAS. Cizí změna tím nezíská oprávnění. |
| DATA-17 | P2 | Nový prázdný Git repozitář byl zaměněný za poškozený HEAD. | Neexistující commit se uzná jako `unborn` jen při prokázaném platném symbolic ref; poškozený ref není fallback. První commit zneplatní starý fence. |
| DATA-18 | P1 | Správně publikovaná Git paměť nebyla dostupná přes některé přímé get/find cesty. Identita projektu se porovnávala s prázdným payload scope ID; vypnutá SQLite ukončila čtení před Git lookupem. | Git čtení rozlišuje manifest project ID, task/branch ID a fyzický root. Funguje i bez SQLite a má přednost před zastaralým lokálním záznamem stejného ID. Cizí projekt, task, root a nesouvisející session/clone/worktree selektory se nepropouštějí. |
| DATA-19 | P1 | Promotion změnila scope, ale ponechala původní scope ID a provenance; záznam po úspěchu nebylo možné najít v cílové relaci. | Změna pojmenovaného rozsahu vyžaduje `target_scope_id`, oddělený od autorizované identity zdroje. Uložené ID i provenance se aktualizují; původ zůstává v `promoted_from`. Potvrzení stejného scope nesmí přejmenovat jeho identitu. Interní globální promotion vyžaduje uživatelského schvalovatele a vyprázdní zdrojový scope ID; HTTP ji bez autentizace člověka odmítá. |
| DATA-20 | P1 | Neznámý nebo chybně typovaný memory kind se tiše převáděl na FACT; skutečné HTTP vracelo200 a zapsalo jiný význam. | `MemoryRecord.create` i HTTP přijímají pouze enum nebo přesnou canonical string hodnotu. Chybějící HTTP kind má deklarovaný default; neplatná přítomná hodnota vrací400 bez zápisu. Není použita lowercase ani stringification tolerance. |
| DATA-21 | P1 | Právě úspěšný příkaz měl neplatný receipt: jeho fingerprint mohl pocházet z TTL cache, nebo jej následná změna samotného průběhu úlohy zneplatnila. | Vytváření důkazu vynucuje čerstvý fingerprint. Git snapshot a tracker shodně vylučují canonical agent-os/plans, explicitní untracked výpis odstraní změny reprezentace po stagingu. Manifest, konfigurace, HEAD a skutečné tracked/untracked zdroje zůstávají součástí identity. Bez Gitu se navíc vylučuje jen privátní runtime podstrom, ne celý `.local-ai-hub`. Skutečná pozdější editace zdroje dál zneplatní receipt. |

Regrese jsou zejména v [task file capture](../../tests/test_task_file_capture.py), [stale task scope](../../tests/test_change_task_scope_snapshot.py), [SDK routes](../../tests/test_client_sdk_routes.py), [projection integrity](../../tests/test_agent_state_projection_integrity.py), [unborn Git](../../tests/test_repo_plan_unborn.py), [memory compaction](../../tests/test_memory_compaction.py) a [work recovery](../../tests/test_bounded_work_recovery_phase.py). Zachovaná reference na důkaz není nově vytvořený receipt ani oprávnění považovat stale důkaz za úspěch.

### Veřejná rozhraní a řízení provozu

| ID | Priorita | Reprodukovaný problém | Oprava |
|---|---|---|---|
| API-01 | P1 | Generic MCP neumělo předat session/client binding a attempt fence, které HTTP vyžaduje pro úkol se session. Minimal response profil navíc zahazoval vrácené credentials. | Explicitní claim a mutace přenášejí kanonická pole; schema, compact/delta/minimal/debug projekce i skutečný HTTP průchod jsou sladěné. OpenCode private metadata zůstávají oddělená a konfliktní metadata se odmítají před dispatch. |
| API-02 | P1 | Claim s malým response budgetem mohl vytvořit lease, ale nedoručit klientovi potřebný fence. | Povinný minimální envelope se měří před přidělením attemptu i publikací úkolu, včetně maximálních identifikátorů. Odmítnutí nemění vlastníka ani Git task. |
| API-03 | P1 | MCP automaticky opakovalo libovolný nástroj po timeoutu nebo slově „busy“ v chybě; mutace už mohla být provedená. | Žádné automatické opakování opaque invokace. Nejasný výsledek mutace nese `outcome_unknown`, `do_not_retry` a akční pokyn ke kontrole stavu. Read-only timeout zůstává retryable pro volajícího. |
| API-04 | P1 | MCP přepisovalo názvy akcí, domýšlelo cwd root, doplňovalo scope, odstraňovalo neplatná pole a ořezávalo whitespace zdrojového textu. | Validuje a předává přesný požadavek. Retired aliasy se odmítají; nové root/scope oprávnění nevzniká z ambientního procesu. Source text prochází beze změny. |
| API-05 | P1 | Kontextové budgety přijímaly boolean/neshodné hodnoty a explicitní malé rozpočty se zaokrouhlovaly nahoru. | Přesná validace před preflight; explicitní nenulové limity musí souhlasit. Nedostupná memory revision je chyba, nikoli úspěšný prázdný kontext. |
| API-06 | P1 | Nízký MCP budget skryl `next_action` a no-write metadata odmítnuté mutace. | Kompaktní chybový envelope zachovává obnovovací instrukci a označení, že operace nezačala. Textový companion zůstává platný JSON. |
| API-07 | P1 | Obsluha memory/incidents odkazovala na `RepoPlanValidationError` importovaný pouze v jiné větvi; výsledkem byl `UnboundLocalError` a HTTP500. | Výjimka je dostupná pro všechny příslušné větve. První i následné čtení task projekce má bounded503 s no-write příznaky, bez soukromého exception textu. |
| API-08 | P1 | Desktop update tlačítko nemělo registrovaný POST endpoint. | Obnovená kanonická `POST /api/updates` cesta v registry i dispatch, s loopback/desktop marker kontrolou a odmítnutím browser Origin. |
| API-09 | P1 | Maintenance režim mohl při submitu asynchronní práce otevřít či měnit SQLite ještě před odmítnutím. | Gate je pod přechodovým lockem před DB, replay a coalescing. Regrese nahrazují připojení k DB funkcí, která test okamžitě ukončí při chybném přístupu. |
| API-10 | P2 | SDK pubsub používalo neaktuální veřejný název argumentu; HTTP producer má odlišný wire název. | Veřejné SDK používá `publisher`, transport ho vědomě mapuje na HTTP `sender`. Retired SDK argument se nepřijímá. |
| API-11 | P2 | Zombie reaper prováděl lookup/fence před validací identifikátoru; prázdný ID mohl skončit bez odpovědi. | Kanonická validace ID a boolean `auto_recover` běží před prvním čtením tasku i v implementaci. |
| API-12 | P2 | Doporučený remediation task neobsahoval graf, který jeho vytvoření vyžaduje. | Návrh má explicitní evidence type pro každé kritérium; nevytváří žádný proof. |
| API-13 | P1 | Privátní task readback nevracel celý kontrakt, ale bezpečná mutace jeho binding vyžadovala. Checkpoint digest sám změnu kontraktu nezachytí. | Samostatný `binding_revision` váže celý normalizovaný kontrakt, context, vlastníka a fyzickou identitu. Klient předává `expected_binding_revision`; server porovnává binding i na persistence/CAS hranici. `checkpoint_revision` samostatně chrání postup. Test zahrnuje skutečné claim→get→checkpoint→resume→command receipt→complete i změnu kontraktu mezi validací a zápisem. |
| API-14 | P1 | `task_checkpoint` po HTTP413 automaticky zopakoval mutaci s větším rozpočtem, než zadal klient. Neplatných 127 tokenů se na jiné cestě změnilo na default. | Jediný backend požadavek zachovává původní kvótu. Explicitní podlimitní budget vrací omezené odmítnutí před dispatch. Klient sám rozhodne o novém požadavku; jednokanálová odpověď má minimální podporovaný envelope. |
| API-15 | P1 | MCP nabízelo paměť scope=task/branch, ale action allowlist nepřijímal odpovídající task_id/branch; validní operace končila400. | MCP signature, SDK preflight, per-action schema a HTTP forwarding přijímají přesnou pojmenovanou identitu daného scope. Chybějící nebo křížené selektory se odmítají před přenosem. Reálný loopback ověřuje create/find/get/promote/delete a izolaci cizí relace. |
| API-16 | P2 | Guide ztrácel podmíněná required pravidla a obsahoval neplatné příklady; context retrieval hints se bez explicitního guarded režimu chybně považovaly za task mutaci. | Per-action schema zahrnuje odpovídající podmínky a vyloučí cizí akce. Jen explicitní `guarded=true` vyžaduje task_id; focus, changed_paths a další retrieval hints se skutečně předají. Příklady se ověřují proti aktuálnímu schématu. |
| API-17 | P1 | SDK blackboard používalo truthy fallback pro content a ztrácelo taskovou identitu; false/0/prázdné JSON hodnoty se mohly změnit. | Předává přesné validované argumenty, zachová task authorization binding a odvodí jeho vlastní board. Skutečný HTTP readback ověřuje šest JSON hodnot včetně typu a prázdný cizí default board. |
| API-18 | P2 | `wait_for_event` překládalo canonical `filter_payload` na retired SDK argument `filter`; skutečné čekání selhalo. | Jeden canonical název od schématu přes SDK po HTTP, se skutečným loopback publish/wait průchodem. |
| API-19 | P2 | MCP status zahazoval HTTP statistiky: producent ukládá typ `endpoint`, projekce povolovala jen `http/mcp`. | Výslovné mapování interního `endpoint` na veřejný `http`; regrese používá skutečný EndpointStatsStore, nikoli synteticky přizpůsobený vstup. |
| API-20 | P1 | Vypnutý telemetry sink vracel úspěch bez přijetí záznamu. Vedle současné admin autorizace zůstala mrtvá druhá implementace a stará větev „úspěch s audit warning“. | Sink pravdivě vrací False. Výslovné vypnutí auditu neblokuje provoz ani nepředstírá uložený záznam. Selhání aktivního auditu před akcí vrátí503 bez provedení; selhání po akci označí nejasný výsledek a zakáže automatický retry. Duplicitní guard i mrtvé příznaky jsou odstraněné. |
| API-21 | P1 | `record_verification=false` přeskočilo počáteční verification guard, ale provedení příkazu přesto vytvořilo receipt. | Stejný explicitní příznak řídí i závěrečné vytvoření důkazu. Skutečný command broker ověřuje, že při opt-out žádný nový receipt nevznikne. |

[Strict MCP dispatch](../../tests/test_mcp_strict_dispatch.py) ověřuje skutečný FastMCP exception wrapper, jedinou invokaci, zachování textu i odmítnutí aliasů. [Explicit task fencing](../../tests/test_mcp_explicit_task_fencing.py) prochází až do skutečného HTTP serveru. [Maintenance](../../tests/test_async_operational_mode.py) kontroluje hranici před DB, nikoli jen výsledný chybový řetězec.

### Zálohy, migrace a soukromí

| ID | Priorita | Reprodukovaný problém | Oprava / skutečná hranice |
|---|---|---|---|
| REL-10 | P1 | Instalátor vyčistil embedding payload uvnitř již zahashované zálohy. Záloha přestala odpovídat manifestu a přesný rollback nebyl možný. | Záloha zůstává neměnná včetně vektorů; dopředná invalidace běží v cílovém stavu. Restore ověřuje úplný inventář a SHA-256 každého souboru. |
| REL-11 | P1 | Filename/Git export migrace měnily originál ještě před hlavní zálohovanou transakcí. | Převody jsou součástí stagingu pod původní zálohou. Selhání vrací původní kód, konfiguraci a stav. |
| REL-12 | P1 | Změna zdroje během kopírování mohla vytvořit nekonzistentní backup; cleanup mohl smazat staging neznámého vlastníka. | Ověřuje se počáteční i finální inventář/digest. Neprokázané vlastnictví a živost procesu zachovává staging. Přechod stále předpokládá offline vlastnictví stavu; neprohlašuje se za online migraci s libovolnými souběžnými writery. |
| PRIV-01 | P1 | Serena child při startu odesílal vendor usage ping a ponechával vlastní dashboard server. Vypnutí otevření prohlížeče nevypínalo server. | Všechny spravované child cesty vynucují `SERENA_USAGE_REPORTING=false`; dashboard server i automatické otevření jsou vypnuté. Ověřené je skutečné prostředí podřízeného procesu a argumenty. |
| PRIV-02 | P2 | Běžný test mohl spustit akvizici volitelných backendů nebo externí požadavek. | Testovací výchozí konfigurace vypíná nepovinné akvizice; Python audit hook blokuje externí síť a zachová skutečný loopback/Unix IPC. Podřízené procesy dědí offline flags. Nejde o tvrzení o OS síťovém sandboxu libovolného externího binárního procesu. |

Vendor ping byl zjištěný při automaticky odmítnutém pokusu o externí spojení. Původní zablokovaný testovací běh není započítaný jako úspěšná akceptace. Zkontrolovaná funkce odesílala metadata systému/verze/kontextu/backendu; z jejího těla nevyplývá odesílání zdrojového kódu. Oprava přesto tuto nepoptanou komunikaci vypíná.

### Kvalita kódu, testů a dokumentace

- Modulový proxy skrýval skutečný `__dict__` a nepředával delete. Nový pytest proto chybně obnovoval monkeypatch hodnoty a testy po sobě nechávaly sdílený APP/client. Opravená namespace a delete delegace řeší příčinu kaskádového selhávání, nikoli jednotlivé assertions.
- `EmbeddingModel` ošetřil `models=None`, ale hned potom znovu četl neošetřenou konfiguraci. Používá jednu validovanou hodnotu.
- Generovaný návod zaměňoval source slice a artifact slice; source používá `source(root,path,line_start,line_end)`, uložený artefakt vrácené ID, offset a max_chars. Všech sedm provider balíčků vychází ze stejného generátoru a kontroluje se jejich drift.
- Dvě nepoužívané kopie nastavení, včetně embedded HTML/JS starého dashboardu, jsou odstraněné. Tři téměř shodné testové moduly jsou sloučené po porovnání funkcí a parametrizace. Zachovaná je kanonická implementace, unikátní scénáře a historické coverage prahy přes přesnou relocation; prahy se nesnižují.
- Čtyři testy retired `synthesize_commit` byly odstraněné spolu s požadavkem na neexistující runtime. Současné GCI commit workflow a explicitní rejection starých tras mají vlastní regrese.
- API audit vynechával GET endpointy obsluhované delegovaným admin handlerem. Inventář nyní zahrnuje skutečné config/logs/models/preprocess/doctor rozhraní i405 maintenance hranice; staré konfliktní kopie klasifikací zůstávají v Git historii.
- Pinned benchmark fixture změnil lint komentář, čímž přestal souhlasit SHA-256 a source evidence. Obnovené jsou původní adjudikované bytes; úzká lint výjimka platí jen pro záměrně neúplnou syntetickou fixture, ne pro produkční kód.
- Historický `FINAL_COMPLETION_PLAN.md` měl 2 278 řádků překrývajících se stavů. Aktivní dokument je teď rozcestník na kanonický plán, audit a skutečné akceptační hranice. Staré tvrzení PASS jiné revize se nestává novým důkazem.
- Stdio handshake posílal initialize i tools/list jedním `subprocess.run(input=...)`, který zavřel stdin dřív, než asynchronní server odpověděl na tools/list. Používá skutečnou sekvenční MCP session, jeden celkový deadline a deterministickou EOF regresi.
- Publikace nové process card byla odmítnutá kvůli počtu nesouvisejících knowledge záznamů. Zápis používá cílené čtení požadované identity a zachovává CAS/source validaci.
- Miner testovacích/tréninkových dat ztrácel komentář, pokud ho parser zahrnul do vlastního source spanu. Extrakce nyní zohledňuje tento span i předchozí dokumentaci. Resume hotové training matrix nenačítá Torch jen kvůli cleanupu.
- Explicitní režimy `template_only` a deterministické test skeletons zůstávají označené `complete=false` a `requires_review=true`; jejich nedokončená assertions nejsou testovací úspěch. Skutečné generování používá modelovou cestu a nedostupný backend neprodukuje falešný proof.

Testové fixtures používají explicitní současné schéma konfigurace, skutečný bootstrap project identity a typovaný VEE kontrakt. Scénáře odmítnutí starých či chybných vstupů tyto helpery záměrně nepoužívají. Simulovaná GPU kapacita se označuje jako fixture a produkční admission odmítající chybějící telemetrii zůstává zachovaná.

Kritická Windows/Python 3.13 coverage sada zahrnuje i nové regrese canonical paměti, validace kind, scope bindingu, checkpoint evidence, capture/rollback, obecných MCP fences, strict dispatch a unborn Git. Historické per-module a per-function prahy zůstávají beze snížení. Opakovaný převod lokální paměti do dříve použitého cíle má samostatnou událost podle revize zdrojového záznamu; čtyřkrokový cyklus nesmí aplikovat čtyři změny se dvěma auditními událostmi.

## 11. Dosavadní čerstvé ověření

Výsledky níže jsou průběžné a nesčítají se, protože se sady překrývají. Prostředí: Linux, Python 3.12.14, izolované závislosti; Rust 1.95.0. Testy používají dočasné repozitáře/databáze, žádná uživatelova provozní data ani modelové váhy.

| Kontrola | Dosavadní výsledek | Co prokazuje |
|---|---|---|
| `compileall src tools tests` | Prošlo po opravách merge syntaxe | Syntaktická importovatelnost; ne kompletní runtime |
| Configured Mypy, `--no-incremental` | 24 souborů bez chyby | Pouze deklarovaný strict typing cohort |
| Desktop cutover guard | Prošlo | Retired source/importy nejsou znovu zavedené |
| Rust desktop | 438 testů, Clippy bez varování, debug build | Bounded unit/state kontrakty; skutečné Linux okno odděleně, další platformy vyžadují CI/runtime důkaz |
| Git-first VEE graf + engine/inventory/problem/stop subset | 257 prošlo | Přenos grafu, limity, strict schema a vybrané engine kontrakty |
| Checkpoint invalidace a VEE subset | 164 prošlo | Zachování blockerů a odmítnutí souběžné editace |
| Packaging/install/release/config subset | 68 prošlo, 1 Windows-only skip | Skutečný sdist a cílené instalační kontrakty |
| Paměť, kanonické čtení a explicitní promotion | 111 prošlo | Git čtení bez SQLite, izolace, uchování JSON hodnot, cílová identita a existující memory kontrakty |
| SDK a skutečné HTTP cíle | 110 prošlo | Blackboard readback, tasková identita a existující transportní kontrakty |
| Kompletní integrovaná Python sada | Čeká na neměnný kandidát | Průběžné diagnostické běhy nad měnícím se stromem se nepovažují za finální výsledek |

Širší cílené sady stále odhalují další integrační nesoulady. Dokud nejsou opravené a znovu ověřené, nelze tuto větev označit za production-ready.

## 12. Hranice finální akceptace

Je nutné získat čerstvé CI pro výsledné SHA, installed-wheel a source-distribution smoke, platformní desktop buildy a skutečné startup/stop/update/rollback ověření. Bez přístupu k uživatelově původní runtime databázi nelze potvrdit migraci jeho konkrétních dat; implementace se ověřuje na reprezentativních historických schématech a nedestruktivních fixtures.

Skutečný Codex Stop handoff s běžícím Hubem, živý nezávislý modelový kritik a Windows/macOS desktop acceptance nejsou nahrazené mock testy. Lokální modely se nestahují ani nespouštějí pouze proto, aby se vytvořilo zdání hotového důkazu. Jejich nepřítomnost musí mít pravdivý provozní stav a funkční recovery.

Audit pokračuje v opravujícím PR. Zjištěné vady, skutečné výsledky a omezení se aktualizují pro výslednou revizi; původní main se automaticky nemerguje.
