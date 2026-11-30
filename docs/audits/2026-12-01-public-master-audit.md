# Local AI Hub: audit sjednoceného masteru a integrační opravy

**Datum:** 1. prosince 2026, Europe/Prague.
**Auditovaný základ:** [`77fa31e55deafd3922c07dd89809b3ccff31e874`](https://github.com/Harfusha/local-ai-hub/commit/77fa31e55deafd3922c07dd89809b3ccff31e874).
**Stav práce:** probíhá oprava a ověřování integrovaného kandidáta. Tento dokument není prohlášení o production readiness ani druhý task board. Stav práce je v existujícím plánu `plan_e2840d6c5f47`, úkol `task_audits`.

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
| INT-05 | P0 | Skutečné `tools/desktop.py --bridge` volá `dispatch(..., progress=...)`, který argument nepřijímá. Přímé unit testy to neodhalí. | Oprava skutečné procesové cesty a regresní subprocess test; probíhá integrace následných bridge oprav. |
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
| VEE-05 | P1 | Handoff zakazuje každý neprázdný SLO profil, ale nový TaskStore bez explicitního VEE profilu task nevytvoří. | Probíhá přenos a validace portable VEE grafu při exportu/clone/resume; zvláštní repository/changes scope má zůstat výslovně omezený. |
| VEE-06 | P2 | Dokumentace tvrdí „opt-in“ a příklady vynechávají povinný version/evidence type. | Probíhá srovnání aktivních příkladů s runtime validací; nevrací se tolerování starého tvaru za běhu. |

Samostatný úspěch `plan_validate` není authentic command receipt. Publikované historické poznatky nejsou nové důkazy. Žádná oprava nemění tento rozdíl ani nevyrábí verifikaci za uživatele.

## 6. Desktop a observabilita

| ID | Priorita | Nález | Oprava |
|---|---|---|---|
| UI-01 | P1 | Čtecí operace se klasifikovaly jako mutace; různé stránky/detaily se potlačily jako duplicita. | Identita čtení zahrnuje přesné argumenty; skutečné mutace zůstávají chráněné před opakováním. |
| UI-02 | P1 | Starší pomalá odpověď nebo chyba přepsala novější filtr či detail. | Fencing odpovědí podle view a posledního požadavku. |
| UI-03 | P2 | Na limitu trace bufferu se ihned zahodila právě vyžádaná starší stránka. | Směr retence respektuje směr stránkování. |
| UI-04 | P2 | Reset trace kurzoru zachoval stará gap upozornění. | Reset odstraní i odvozená upozornění a počitadla. |
| UI-05 | P1 | VEE UI nabízí disposition `resolve`, který backend nepřijímá. | UI používá skutečné podporované akce. |
| UI-06 | P1 | Nový Rust task form a extrahovaný Python handler používají jiný tvar kontraktu; novější handler byl zastíněný. | Probíhá sjednocení skutečného formulářového payloadu, typů důkazů a dispatch pořadí. |
| UI-07 | P2 | Některým novým ovládacím prvkům chybí přístupné názvy. | Doplněny významové labely v nových execution/change views. |

Odstranění starého dashboardu není odstranění veřejného HTTP/MCP/CLI rozhraní. Čistě HTML/JavaScript testy jsou odstraněné s retired implementací; testy stále platného HTTP chování jsou zachované. Funkční paritu nástupce je potřeba ověřovat přes skutečný Rust/bridge/backend kontrakt a provozní acceptance, nikoliv přes přítomnost názvu view v seznamu.

## 7. Instalace, upgrade a vydání

| ID | Priorita | Nález | Náprava / stav |
|---|---|---|---|
| REL-01 | P1 | Sdist neobsahoval dvě embedded OpenSans TTF ani licenci. Desktop sestavený z distribuovaného zdroje nemá své compile-time vstupy. | `MANIFEST.in` zahrnuje fonty i licenci; test kontroluje skutečný vytvořený sdist. Normální portable checkout již licenci zahrnoval. |
| REL-02 | P1 | `requirements-core.txt` neobsahuje Pillow, instalátor poté registruje package přes `--no-deps`. | Installer dependency parity s `pyproject.toml`; kompatibilní Pillow 12. |
| REL-03 | P1 | Release kontrola mohla při selhání/timeoutu `git ls-files` použít neúplný inventář. | Selhání inventury blokuje úspěch, NUL formát chrání neobvyklé názvy cest. |
| REL-04 | P2 | Desktop CI spouštělo Clippy před instalací systémových knihoven a opakovalo build/test po podpisu. | Správné pořadí závislostí, odstraněné duplicitní kroky a stale dashboard selector. |
| REL-05 | P1 | Složená migrace VEE kontroluje starý snapshot layout v2 i nový v3 současně. Žádný stav nemůže projít oběma. | Probíhá oddělení invariantů funkce od přesné databázové verze jednotlivého kroku. |
| REL-06 | P1 | Dvě filename migrace kolidují: jedna zachovává ověřený původní soubor, druhá jej považuje za konflikt. | Probíhá sjednocení na jednorázovou migraci s ověřenou provenance a zachovanou zálohou; runtime čte jediný canonical soubor. |
| REL-07 | P1 | Čerstvá inicializace deklaruje novou state verzi bez požadované Git snapshot databáze. | Probíhá oprava fresh provisioning a kontrola výsledné integrity. |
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

## 10. Dosavadní čerstvé ověření

Výsledky níže jsou průběžné a nesčítají se, protože se sady překrývají. Prostředí: Linux, Python 3.12.14, izolované závislosti; Rust 1.95.0. Testy používají dočasné repozitáře/databáze, žádná uživatelova provozní data ani modelové váhy.

| Kontrola | Dosavadní výsledek | Co prokazuje |
|---|---|---|
| `compileall src tools tests` | Prošlo po opravách merge syntaxe | Syntaktická importovatelnost; ne kompletní runtime |
| Configured Mypy, `--no-incremental` | 24 souborů bez chyby | Pouze deklarovaný strict typing cohort |
| Desktop cutover guard | Prošlo | Retired source/importy nejsou znovu zavedené |
| Rust desktop | 426 testů prošlo po první integraci | Bounded unit/state kontrakty; živé UI a další platformy odděleně |
| Git-first VEE graf + engine/inventory/problem/stop subset | 257 prošlo | Přenos grafu, limity, strict schema a vybrané engine kontrakty |
| Checkpoint invalidace a VEE subset | 164 prošlo | Zachování blockerů a odmítnutí souběžné editace |
| Packaging/install/release/config subset | 68 prošlo, 1 Windows-only skip | Skutečný sdist a cílené instalační kontrakty |
| Context/provider/route subset po opravách | 159 prošlo, 4 otevřené | Zbylé fixture/scope a duplicate route dispatch se dále řeší |

Širší cílené sady stále odhalují další integrační nesoulady. Dokud nejsou opravené a znovu ověřené, nelze tuto větev označit za production-ready.

## 11. Hranice finální akceptace

Je nutné získat čerstvé CI pro výsledné SHA, installed-wheel a source-distribution smoke, platformní desktop buildy a skutečné startup/stop/update/rollback ověření. Bez přístupu k uživatelově původní runtime databázi nelze potvrdit migraci jeho konkrétních dat; implementace se ověřuje na reprezentativních historických schématech a nedestruktivních fixtures.

Skutečný Codex Stop handoff s běžícím Hubem, živý nezávislý modelový kritik a Windows/macOS desktop acceptance nejsou nahrazené mock testy. Lokální modely se nestahují ani nespouštějí pouze proto, aby se vytvořilo zdání hotového důkazu. Jejich nepřítomnost musí mít pravdivý provozní stav a funkční recovery.

Audit pokračuje v opravujícím PR. Zjištěné vady, skutečné výsledky a omezení se aktualizují pro výslednou revizi; původní main se automaticky nemerguje.
