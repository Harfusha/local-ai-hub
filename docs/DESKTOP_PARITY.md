# Native desktop architecture and acceptance

[Documentation index](README.md) · [Test selection](TESTING.md) · [Historical desktop report](history/2026-12-01-desktop-parity.md)

This document defines current desktop boundaries, capability coverage and
release acceptance requirements. The [operator guide](DESKTOP.md) explains the
interface. The [current repository audit](audits/2026-12-01-public-master-audit.md)
records findings, repairs and verification evidence for PR #13. Historical
implementation notes and earlier test counts remain in Git history; they are
not evidence that the current candidate has passed a release gate.

**Source checkpoint, 27 December 2026 (not a desktop release).** The runtime
now exposes bounded in-memory preprocessing counters and scope-specific live
status (`e12c6b00`, 93 portable checks); repeated native model-list reads are
removed (`d4815a8f`, 443 combined portable checks). MCP catalog generation and
its accounting are aligned (`322530de`, `e569b108`). The cumulative runtime
package through `d4815a8f` was independently checked with 500 package tests
and two source-derived HTTP lifecycle tests. Desktop installation, visible
preprocessing progress, all-projects navigation, model admission/residency
and actual accelerator placement still require the installed Windows client
and hardware witnesses; no new native acceptance is claimed here.

### Native acceptance checkpoint — 27 December 2026, 23:01 UTC

These nine desktop source cohorts are published through `cf864f74`, but
are not installed and have not yet been compiled or run as an integrated
native candidate. The following checks are pending. The portable counts
are independent synthetic or source-derived controls, not Rust/egui or
visual acceptance.

| Source cohort | Portable evidence | Pending native witness |
| --- | ---: | --- |
| `8674eb75` preprocessing progress | 22/22 | All-projects Home and a nonselected project row show the current phase/step, reported counts, measured speed and phase ETA without opening details. Unknown values stay unknown; cached/offline receipts never become live progress. |
| `9cf8bbb0` registry coverage | 11/11 | Rootless catalogs distinguish confirmed empty, invalid-only, partial and unavailable/stale inventories; existing authorized rows remain visible. |
| `99d01873` architecture selection | 10/10 | A fresh confirmed roster of 2–12 eligible roots defaults to all; unknown or over-cap rosters require a deliberate subset. Manual selection survives refresh; no graph read before Analyze. |
| `042e519e` resident model overview | 9/9 | Models & search reads resident inventory only when the light receipt lacks it; a verified partial inventory shows its confirmed rows and incomplete status, not false zero. |
| `c24d252d` global Operations refresh | 7/7 | For Async jobs, Work orders and Agent swarms, change the fixture registry between partition reads; Refresh/First projects resets both page and registry scope. Previous/Next still use the valid selected partition. |
| `d28a2ca7` runtime freshness | 8/8 | Disconnect/reconnect during a retained runtime report. Embedding/reranker active device, backend and context are historical while the Hub is offline; configured values stay distinct. A fresh bounded-cache sample and a current conservative fallback policy remain correctly identified. |
| `c7b5b5a7` Requests history debounce | 9/9 | Hold the original A and B reads, return to A, retire old receipts and verify exactly one latest A result. Explicit Refresh consumes the pending draft; navigation discards old intent; terminal failure does not retry. |
| `f0ca5638` Recovery journal action filter | 9/9 | Type and paste an exact action without requests or losing the existing page; Enter/Apply submits once; Clear returns to all actions. The synthetic 20-character case reduced 20 inventory reads/40 SQL SELECTs to 1/2 with an identical final receipt. Invalid text and in-flight conflicts cannot apply; state/time/paging retain their applied-query semantics. |
| `cf864f74` Requests history cursor ownership | 8/8 | Retain the old rows while editing, but disable Older until the exact current search receipt arrives. A synthetic old cursor from alpha skipped all 100 beta rows; the corrected first and older beta pages return 50 each. Check cached navigation, ABA, failed refresh and safe existing Newer/Newest. |

**Run once in the next coordinated native slot:**

1. Confirm the current main checkout, exact desktop tree and dependency
   lockfile, available RAM/commit/disk, and absence of conflicting native
   owners. Build the actual current candidate once with the existing
   toolchain/cache; record the source and executable identities. Do not
   treat an earlier built binary as this candidate.
2. Run the existing locked native focused fixtures using a single compiled
   test binary: `live_preprocessing_projection_respects_visible_fields_and_receipt_freshness`,
   `nonselected_project_progress_is_visible_without_opening_preprocessing_details`,
   `global_project_row_exposes_fresh_preprocessing_and_marks_cached_progress`,
   `global_registry_coverage_distinguishes_empty_invalid_unknown_and_retained`,
   `architecture_defaults_to_all_only_for_confirmed_complete_eligible_roster_within_cap`,
   `architecture_select_all_and_clear_are_visible_local_only_controls_in_both_languages`,
   `invalidated_global_operation_partition_refresh_recovers_from_first_project_in_both_languages`,
   `overview_partial_main_inventory_keeps_only_confirmed_resident_rows`,
   `offline_retained_runtime_cards_never_present_old_devices_or_policy_as_current`,
   `request_search_aba_waits_for_exact_old_read_and_dispatches_latest_once`,
   `explicit_history_refresh_consumes_pending_search_and_failure_does_not_retry`,
   `request_history_search_intent_cannot_cross_view_roundtrip`,
   `recovery_journal_typing_keeps_applied_results_and_enter_reads_once`,
   `recovery_journal_applies_and_clears_exact_action_only_when_read_is_idle`,
   `request_history_page_authority_requires_exact_http_query_arguments`,
   `request_history_older_cursor_never_crosses_pending_search_or_cached_roundtrip`,
   `request_history_aba_does_not_reauthorize_old_cursor_and_failed_read_does_not_unlock_it`
   and `timeline_history_pagers_require_cursor_metadata_and_preserve_filters`.
   Record actual pass/fail and separate compile/link blockers from test failures.
3. Exercise the table above in the disposable fixture Hub, starting with
   All projects (no preselection). Check both English and Czech, light and
   dark, a narrow and wide viewport, keyboard/tab focus and visible
   freshness/unknown labels. Capture representative screenshots and exact
   request counts from the fixture only. Do not create real jobs, read
   private tracing content, change project configuration or load real models
   for this UI acceptance.
4. Keep isolated startup, foreground, F5 refresh and minimize proof separate
   from installed-product acceptance. Actual accelerator placement and
   model qualification are separate hardware/runtime gates. Installation
   and production changes require their own coordinated step; neither is
   authorized by this checklist.

## Plán zjednodušení nativního desktopu (13. 12. 2026)

[Přehled a požadavky](#přehled-a-požadavky) ·
[Průchody 01–11](#pořadí-práce-a-průchody-k-ověření) ·
[Návrh obrazovek](#návrh-obrazovek) ·
[Mapa 72 cílů a dialogů](#mapa-všech-cílů-a-dialogů) ·
[Společná pravidla a výjimky](#společná-pravidla-a-výjimky) ·
[Kontrola a předání](#kontrola-a-předání-každého-kroku) ·
[Srovnání s webem](#historical-web-operator-workflows) ·
[Mapa ověření](#automated-evidence-map) ·
[Zbývající ověření](#remaining-release-acceptance)

**Stav 15. 12. 2026.** Druhá iterace po `0c49497a` zahrnuje kroky 01–11.
Výsledky konkrétních průchodů jsou níže. Ve všech 72 cílech proběhl
render ve dvou jazycích, obou motivech a třech velikostech (640 × 480,
800 × 500 a 1200 × 760 logických bodů). Z 864 kombinací se nejmenší
ověřily i s Tab a dosažitelností obnovy v okně bez odeslání požadavku.
Další krok pro vydání je ověřit čerstvý import v instalované sestavě
se standardním plánováním na pozadí a bez změn nastavení. Na stejném stroji
ověřit i přechod z událostí úlohy do živého sledování s aktivním oknem.
Mapa pokrývá všech 72 položek sedmi sekcí `PAGES`. Kontrola HTML parserem
na `02e052d6` našla ve srovnání níže všech 124 ID tlačítek, voleb a vstupů
i samostatné víceřádkové pole `visionPrompt`.
**Ověřený master `b6998274` (15. 12. 2026).** V novém archivu Git prošel
offline build pro Windows a 1 229 testů Rustu. Z 29 desktopových sad
Pythonu prošlo 992 testů a z osmi souvisejících sad Core 108. Žádné
selhání. Vynechána dvě měření Rustu a test správce služeb určený pro Linux.

**Kontrola z archivu Git.** Na masteru je v `48246b40` podpora pro
`HubClient.get(desktop_monitor=True)`, vyloučení monitoru ze začátku
i konce telemetrie a pole `gpu_reservation` v odpovědi GET na
`/api/desktop/resources`. Commity `b253d534` a `56f613c1` přidaly `reindex_required`,
`indexing_status`, zařazení do fronty `code_index` a vazbu cílové složky
na pracovní prostor RAG. V archivu `03863711` prošlo 1 229 testů Rustu
a 992 desktopových testů Pythonu. Dvě měření a samostatný linuxový
scénář byly přeskočeny. V okně Windows se načetl Přehled a F5 vyvolalo
další čtení před periodickou kontrolou. Pět testů trasování exportu
selhalo i v `ced165bd`. Po doplnění obsluhy binárního výstupu v `021d36c2`
prošlo všech pět včetně přerušení a opakovaného stažení.

Při vydání zbývá kliknutí na ikonu v systémové liště a umístění okna na
druhém monitoru. Starší měření a otevřené body v denících níže platí pro
tehdejší sestavy. Aktuální výsledky mají přednost.

**Druhá iterace do `0f69f283`.** Offline debug build uspěl. Stejná sada
Rust níže má 1 228 úspěchů, dvě vynechaná měření a žádné selhání.
Sedm sad Pythonu prošlo se 727 úspěchy včetně kontroly vyhledávání před
opakovanou indexací i po ní (`c7c2cc36`).

**Kontroly před druhou iterací.** `cargo test --manifest-path desktop/Cargo.toml --locked --offline -j 2 -- --test-threads=3`
prošel včetně české větve Details a světlé fixture. 1200 úspěchů, dvě
vynechaná měření. Offline debug build uspěl. Python měl 723 úspěchů při
`python -m pytest -q tests/test_desktop_control.py tests/test_desktop_observability.py tests/test_desktop_archive_roundtrip.py tests/test_desktop_rag_search.py tests/test_desktop_smoke_activity.py tests/test_desktop_smoke_inventory.py tests/test_desktop_smoke_refresh.py --tb=short`.

**Kontrola šířky a navigace.** Z vyhledávače pohledů ve verzi `ed71b0b6`
bylo v okně 1200 × 760 otevřeno všech 72 položek. Kontrola zachytila
počáteční stav jednotlivých stránek včetně prázdných dat a chyb.
Projekt beta/Shared neměl Git ani inicializovaný katalog pro paměť.
Diagnostiku bylo třeba znovu otevřít po překrytí vyhledávačem.
Po opravách se opakovaly dotčené cesty. Nešlo o provedení každé akce.
Zvětšení aplikace na 125 % při systémovém DPI 125 % se ověřilo
samostatným souborem RON včetně historie, endpointů, instalovaných modelů,
benchmarku, předvoleb a klientů. V 800 × 600 zůstalo pět celých řádků
knihovny. Při dalším průchodu mělo okno 96 DPI a aplikace zvětšení
125 %. V 800 × 600 se v EN i CZ vešlo řazení, směr i sloupec p95 (ms).
Ve světlém českém okně ukázala obnova „Analýza endpointů: odpověď přijata“
a po změně jazyka zůstala zpráva o předvolbách česky. Při zvětšení okna
na 1784 × 931 byly vedle sebe medián, 95. a 99. percentil. Vyšší systémové
DPI než 125 % ani druhý fyzický monitor se nezkoušely.

**Kontrola ve Windows 15. 12.** Vývojové sestavy od rozpracovaného
`5d887e8f` po desktop `0f69f283`. Použitý byl `tools.desktop_smoke.isolated_hub`
s volbami health, requests, projects, inventory_fixture a activity_fixture,
samostatným portem, stavem a soubory RON. Měření vychází z klientské
plochy v logických bodech při 125 %, pokud není výše uvedeno jiné měřítko.
Pro každý úkon se kontroloval proces
a handle vlastního okna. Průchody využily UI Automation, zprávy klávesnice
a pro výběr modelu také myš. Nejde o uživatelský test ani instalaci.

| Cesta | Co ukázalo okno a kontrola výsledku |
| --- | --- |
| 01 · Přehled | All projects ukázalo bez posunu jeden živý požadavek smoke-beta, stáří a načtený model alpha bez doložené inference. Aktivní řádek z Hubu neobsahoval model ani důvod čekání. Find trace otevřelo správný filtr podle ID jediným krokem. Pro tento syntetický požadavek nebyly události, okno ukázalo prázdný výsledek. Back vrátil Přehled. V projektu beta/Shared jsou zkratky pod jménem a provozní údaje přes celou šířku. Z původního úzkého sloupce se všechny tři grafy dostaly do společné řady. |
| 02 · Nečinnost | Zavření okno skrylo na 65 sekund. Během této doby se počet obsloužených čtení rezidentních modelů zvýšil ze dvou na čtyři. Počty volání endpointů se nezměnily. Před i po bylo nula aktivních požadavků. Událost levého tlačítka na tray_icon_app téhož PID obnovila stejné okno. |
| 01, 08 · Modely | Stejných 13 syntetických tagů, EN, tmavý motiv. Při 800 × 600 vzrostl počet celých řádků ze 6 na 8 a při 1200 × 760 z 9 na 11. Trvalá nápověda při prvním pokusu ubrala řádek, proto je název odkazem a vysvětlení se ukáže při najetí. Ze statistik s filtrem sekce „Model statistics“ a focusem na této položce vedly čtyři Tab a Enter do knihovny. Starších 15 Tab nemá shodnou výchozí pozici. Myš otevřela druhý tag, Escape vrátil seznam. Benchmark připravil přesné `smoke/beta:latest` bez spuštění. |
| 02–03 · Historie a stopa | Filtr Failures ukázal 1 ze 16. Druhý syntetický požadavek na /api/command měl HTTP 422 a 318 ms. Přes jeho ID se našla jediná odpovídající stopa, tři události, konkrétní chyba validace, vstup i výstup. Návrat obnovil stejný řádek a filtr. V Aktivitě Older events načetlo 54–103 před 104–153, Follow latest pokračovalo 154–161, Pause updates sledování zastavilo. | |
| 03 · Události úlohy | V okně 800 × 600 otevřela volba Choose a task seznam beta/Shared. Back vrátilo původní pohled. Po restartu vedly tři kroky z Událostí do proudu bez zadávání ID. Choose a task → řádek podle cíle → Live events. Zobrazené ID `task:<id>` odpovídalo novému čtení úlohy. Řádek 1 otevřel Task.created. Čtení historie nespustilo průběžný odběr. |
| 02 · Klávesnice | Na poslední sestavě v obou velikostech okna výběr Command request po Failures ponechal jeden z devíti záznamů. Tři Tab přes stav a období zvýraznily Reset filters. Enter vrátil všech devět. Před opravou se focus přesunul do navigace. |
| 01–03 · Endpointy | Pomalé i chybující měly po jedné shodě, společný /api/command měl 3 volání, úspěšnost 66,7 % a p95 2275 ms. Shoda seznamu a žebříčku pro uložené období od resetu. Počty zahrnují ruční čtení a historická měření před změnou monitoru. | Druhá iterace při 96 DPI, 125 % a 800 × 600 zpřístupnila v EN i CZ tři odkazy na řádky. V CZ měly podle UI Automation výšku 42 px a končily na souřadnicích obrazovky 499, 547 a 594 uvnitř okna. Pomalé omezily výběr na /api/command. Jediné Obnovit filtry vrátilo všechny tři. Při šířce 1200 se řazení přesunulo zpět nad tabulku. Další okno za stejných rozměrů potvrdilo dva celé řádky a třetí na spodní hraně. V nabídce jsou najednou vidět druh, řazení, směr i správa statistik.
| 01–03 · Monitor | V izolaci nejprve tři obnovy traye přidaly tři POST dotazy na rezervaci GPU. Po jejich odstranění zůstávalo po každém čtení prostředků jedno aktivní ID. Po opravě Core vykázaly tři dokončené `desktop_dispatch.dispatch` s `tray_snapshot` nulovou změnu počtů i nula aktivních požadavků po každém volání. Tři ruční čtení každého z Resident inventory a Tray resources přidala přesně tři na každé cestě. Stav free přišel z `resources.gpu_reservation` bez POST. |
| 04–05 · Výběr | V projektu beta/Shared otevřelo Choose a task seznam Tasks a Choose a plan seznam Plans. Back vrátil správný formulář pro přesné ID v obou případech. |
| 05 · Vytvoření úlohy | V okně 800 × 600 přiřadila volba Source review typ běžnému textu. Potvrzení zobrazilo cíl, riziko a typ důkazu. Projekt bez identity zápis odmítl. Z chyby vedl odkaz na správný formulář Znalostí. Po potvrzení vznikl manifest, Back obnovilo cíl 1234 i kritérium 5678. Před novým pokusem vrátil dotaz nula úloh, po potvrzení právě jednu se shodným obsahem. |
| 05 · Události úlohy | Live events otevřelo správný projekt a stream podle ID nové úlohy bez opisování. První řádek byl `task.created`. Po změně na Active v dočasném Hubu se přes Refresh načetl `task.transitioned` s pořadím 2 a otevřel se jeho detail. V šířce 800 bodů se vešly pořadí, druh, čas i výsledek. V novém pokusu byla 1,3 s po zapnutí streamu přes adaptér vyvolána a následně přijata změna Active → Waiting s pořadím 3. Okno po Refresh ukázalo také 3. Automatické sledování se mimo aktivní okno pozastavuje. Přepnutí při změně fokusu ověřil render test. |
| 06 · Identita projektu | Formulář načetl katalog a po potvrzení použil `operator_run` → `knowledge init --apply`. Oddělená kontrola HTTP na `/api/repo/knowledge/manage` vrátila 403 při hlavičce Origin a 409 při pokusu o nahrazení existujícího UUID přes `checked_desktop_post`. Bajty manifestu se nezměnily. Zobrazení těchto HTTP chyb v GUI se tím neověřilo. |
| 08 · Inventář | Při prvním průchodu nebyl GET /api/models/manage pokryt syntetickým adaptérem. Okno načetlo 18 názvů z místní Ollamy. Žádné operace s modely neproběhly. Po opravě v `ae0d897d` zobrazila správa 13 syntetických modelů a smoke/alpha:latest v paměti. Návrat z Loaded models do Models overview označil zdroj jako poslední známý stav. |
| 10 · Klienti | Výběr OpenCode zavřel nabídku a ponechal náhled konfigurace bez zápisu do VS Code. Po výběru VS Code se jeho akce zobrazila. Obsluha události levého tlačítka na vlastním skrytém okně traye obnovila původní okno. Ovládání cizích klientů ani fyzický výběr systémové ikony se nezkoušely. |
| 04–06 · Projekt a zápisy | Výběr beta/Shared vedle alpha/Shared, inicializace katalogu, vytvoření Test Beta 42, vyhledání, úprava přes náhled, potvrzení a nové čtení. Dvě okna nad stejným dočasným Hubem prokázala odmítnutí zastaralého zápisu. V prvním zůstal návrh 44, druhé znovu načetlo změnu 45. Úloha si přes Plans a Back uchovala cíl 1234 i kritérium 5678. Reload this incident vrátil shodné ID z náhledu, třídu SyntheticFailure42 i popis ve správné kopii. |
| 07 · Příkazy | V GUI uspělo Supervisor status přes Approved actions a View result. Do izolovaného brokeru byl samostatně zadán git --version a neregistrovaná testovací akce. Commands zobrazily úspěch s kódem 0, stáří, dobu, limit 5 s i pracovní složku. Blocked správně vysvětlilo jedno odmítnutí zásadami. GUI nepřijímá libovolný příkaz. |
| 09–10 · Diagnostika a nastavení | V Error groups byly tři skupiny. Při obnově zdroj dočasně zmizel, log byl otevřen přes Service logs. Hub stderr a exportovaný JSON obsahovaly tutéž pětiřádkovou chybu včetně posledního řádku. Čeština i světlý motiv přežily ukončení a nový proces. Zavření skrylo okno, druhé spuštění se stejným úložištěm obnovilo původní proces. Kliknutí přímo na ikonu traye zůstává neověřené. Změnu Active na Maintenance ověřilo okno i /api/mode s revizí 1, potom byl obnoven Active. |
| 11 · Přenosy | Zrušení výběru zachovalo cestu. ZIP s 911 bajty obnovil dvě reference v jiné dočasné složce. Cesty i obsahové otisky souhlasily, zdrojové soubory se nezměnily. Pokus použít stejný ZIP jako výstup skončil odmítnutím bez přepsání. Při řízeném selhání připojení deterministického indexu po první fázi importu byly dvě reference již zapsané, GUI ukázalo Incomplete a čekající obnovu. Nový kandidát po změně projektu zachoval Restore a odstranil cestu předchozího projektu. |
| 11 · Obsah a vyhledávání | Po importu 1 520 bajtů do Restored souhlasily čtyři reference, čtyři řádky deterministického indexu a tři fakta. Lexikální dotaz FORESTBUNDLE572 našel správný úryvek dokumentu RAG. Na původním Core chyběl symbol forest_growth. Opravený Core zařadil cíl jako `bundle-import` do `queued/code_index`. Při zastaveném workeru jsem provedl jeden `_step_code_index(row)`. Fáze přešla na `deterministic`, místo nuly byla jedna shoda, čtyři soubory zůstaly stejné. Samostatná zkouška níže ověřuje práci fronty. |
| 11 · Fronta po obnově | Po přenosu přes desktopový adaptér spustila izolovaná zkouška CPU worker s povoleným během při aktivitě na popředí. Symboly alpha i beta se automaticky obnovily. První průchod pak skončil ve fázi RAG kvůli chybějící vazbě na cílovou složku. Lexikální hledání stále vrátilo dva výsledky. Po opravě Core další čistý import po 16 s dosáhl `complete/complete`, 22 kroků, nula chyb, dva lexikální výsledky, oba symboly a nezměněné soubory v cíli. Test spustil skutečný `_cpu_loop` bez ručního řízení fází, se zkrácenou prodlevou a bez modelové inference. Zdrojové soubory byly v cíli předem, ZIP přenáší index. |
| 11 · Kontrola obsahu po indexaci | V archivu `03863711` bylo v GUI potvrzeno zrušení bez zápisu, import a otevření cíle Restored. Zařazení do fronty i dokončení se potvrdilo nezávislým čtením. Oba symboly se našly. Samostatný vložený dokument FORESTBUNDLE572 se po indexaci ztratil, ačkoliv před ní byl dohledatelný. Při samostatném importu do složky „Obnovený projekt 03“ server chybně odmítl vlastní název s mezerami. Test `test_desktop_archive_roundtrip.py` kontroluje cílovou složku, text ze souboru i samostatný dokument před opakovanou indexací a po ní. V reprodukci s CPU workerem odhalil záznam SQL, že synchronizace pravidel projektu považovala samostatný dokument za chybějící soubor. |
| 11 · Ověření opravy `b6998274` | Adaptér exportoval ZIP o 1 512 bajtech. V izolovaném okně Windows přes UI Automation proběhlo zrušení bez zápisu, potvrzení importu do „Obnovený projekt 03“ a přechod do Projektů. Před spuštěním fronty byl stav `queued/code_index`. Po odpozastavení dočasného CPU workeru s povoleným během na popředí proběhlo 156 kroků napříč 11 projekty bez chyb. Cíl hlásil `complete/complete` a GUI 100 %. Oba symboly `forest_growth` a `river_flow` měly po jedné shodě, dokument FORESTBUNDLE572 zůstal dohledatelný. Všechny čtyři soubory odpovídaly zdroji po bajtech a cílové otisky SHA-256 souhlasily se soubory. U dvou souborů Pythonu původní rychlý index počítal otisk s LF, nový úplný index z fyzických bajtů CRLF. |
| 11 · Přerušení a návrat | Při výpadku po 65 536 ze 196 608 bajtů se ukázala chyba. Cílový ZIP ani dočasný soubor nezůstaly. Při obnově Change project otevřelo výběr cíle, Cancel zachovalo vybraný ZIP a nulový počet referencí. Po potvrzení se výsledek zobrazil přímo včetně informace o frontě. Verify indexing in Projects vybralo Restored mezi jedenácti položkami. |

**Dřívější průchody před tímto srovnáním.**
Ověřeno rozložení karty Právě teď a opakované F5 v Souhrnu projektů.
V izolaci ověřen přechod z Přehledu na pomalé a chybující endpointy,
návrat do seznamu a shoda s žebříčky. Ve dvojici stejně pojmenovaných
projektů ověřen výběr, úprava deklarace, uložení, nové čtení i odmítnutí
zastaralé revize. V Práci ověřen návrat k rozepsané úloze a samostatně
uložení incidentu s následným načtením ve správném projektu. Při souběžné
úpravě plánu server odmítl starou revizi a lokální text zůstal v editoru.
Celkové ověření kroků 01–11 zůstává otevřené.

### Přehled a požadavky

**První oprava obnovy.** Přehled projektů
podrží poslední úplnou inventuru během obnovy stejného rozsahu, takže
nepřepne z hotových počtů na přechodné „Loading project inventory…“.
Dřívější souhrnný běh `cargo test --locked --offline --manifest-path
desktop/Cargo.toml -j 1 views::` zkompiloval kandidáta a spustil 479 testů:
**478 prošlo, 1 selhal** v české větvi testu posledních požadavků. Test
hledal anglický název ovladače Details místo přeloženého názvu; zdrojový
ovladač je lokalizovaný. Očekávání bylo opraveno podle aktivního katalogu,
pozdější úplný běh v úvodu tuto opravu potvrdil. Ostatní tehdejší kontroly i
nové kompaktní render testy prošly. Čerstvý izolovaný debug kandidát se
otevřel vedle nainstalované 8.2.1, s vlastním `--window`, dočasným Hubem,
odděleným `LOCAL_AI_DESKTOP_STORAGE_PATH` a deseti syntetickými projekty.
V prvním vykreslení obou čerstvých kandidátních oken AccessKit hlásil
degradovaný přehled; Home → Projects proto ukázalo nedostupnou inventuru,
ne nulu. Po ručním Refresh druhý kandidát zobrazil **10 skupin, 10 kořenů,
0 worktrees**, stránku 1/2, osm známých čekání a osm celých řádků při
1200 × 785. Samostatná stránka Projects nad stejným Hubem také zobrazila
10 projektů. `light=1` odpověď izolovaného Hubu obsahovala všech 10 projektů
a `preprocessing.status.degraded=false`; ta samostatná kontrola vysvětluje
kontrakt, ale nedokazuje příčinu prvního nativního degraded odečtu. Úspěšnému
Refresh nyní předchází přímo zachycený první GET: HTTP 200, `success=true`,
`degraded=true`, `snapshot_warming=true`,
`dependency_status.snapshot.status=warming`, `retry_after_ms=100` a bez
`preprocessing.projects`. Následující čtení vrátilo `degraded=false` a všech
10 projektů. Jde o výslovný přechodný warming celého snapshotu, ne chybu
inventáře projektů. Zdroj Home dříve při zachování poslední inventury
vyhodnotil obecné `degraded=true` dříve než konkrétní `snapshot_warming`.
Oprava nyní dává explicitnímu warming přednost, ponechá poslední známé řádky
a při prvním načtení bez cache ukáže čekání. `success=false` dál zahodí staré
řádky a zobrazí nedostupný stav. Backendově tvarovaná regrese je přidaná.
Souhrnný `views::home::global::tests` prošel **65/65** a následný offline
debug build uspěl. Nativní okno s tímto novým kandidátem ještě vizuálně
ověřeno není: Computer Use runtime selhal při inicializaci chybou
`failed to write kernel assets: The system cannot find the path specified`
a žádné okno nebylo ovládáno. Samotné původní počty
48/50/2 ani blikání při opakovaném Refresh jsme v izolaci nereprodukovali.
Opakovaný Refresh během letu, 800 × 600 a čeština zůstávají neověřené.
Kandidátní procesy i dočasné stavy byly ukončeny/odstraněny; instalovaná
8.2.1 zůstala beze změny.

**Rozložení Přehledu.** Stav obnovy má vyhrazené místo u záložek.
Seskupení složek probíhá až na kartě Projekty. Grafy používají podle
šířky přeložených názvů a hodnot jeden až tři sloupce. Společný běh
`views::home::` a `trace_workspace::content_tests::` po opravách **108/108**.
V renderu egui při 535 bodech v češtině zůstala poloha prvního projektu
stejná přes obnovu, přechodnou odpověď s posledními daty a návrat.
Při 535 bodech sdílejí řádek aspoň dva grafy, při 659 všechny tři
v EN i CZ s testovacími hodnotami.
**Nativní kontrola 15. 12.** Offline debug build uspěl. Izolované okno
s dočasným syntetickým adaptérem na záložce Right now přes přístupnost
ukázalo 1 aktivní požadavek, 2 běžící úlohy, 0 ve frontě, 276 použitých
a 123 chybujících položek. Snímek překryla jiná aplikace. Nejde o vizuální
ověření ani o průchod skutečným backendem. Všechny tři řádky měly prázdný
model, čekání a důvod čekání. Následná úprava zdroje ve široké tabulce
skrývá tyto sloupce pouze při absenci hodnot v celém náhledu. Zachovává
nuly, společné zarovnání a uvádí chybějící údaje pod tabulkou jednou.
Odkaz na stopu používá `records::recovery_request_id`. Při
`request_id_exact=false`, zástupném nebo prázdném ID vede na seznam
aktivních požadavků. Přesné ID dál otevírá
hledání stop. Obě izolovaná okna byla zavřena a dočasné adaptéry odstraněny.
Tyto následné změny nejsou součástí výše uvedeného buildu ani běhu 108/108.

**Zarovnání seznamů v Přehledu.** Na stránce projektů měřit šířku stavu
společně pro viditelné samostatné složky a zvlášť uvnitř každé rozbalené
skupiny. Cesta, stav i otevření mají začínat ve shodném sloupci při různých
stavech a pracovních kopiích. Když se nevejdou, přesunout stav a akci pod
identitu celé skupiny řádků. U posledních požadavků vyhradit šířku pro
Stopu pouze při použitelném ID alespoň jednoho zobrazeného řádku.
V Aktivitě vyžadovat navíc výslovné potvrzení přesnosti ID. Při prázdném
sloupci stopy vrátit prostor datům. Ověřit smíšený a zcela prázdný sloupec.

**Vizuální kontrola rozložení 15. 12.** Náhled z dočasné kopie zdroje
volal `render_ui` v nativním okně Glow s připravenou kartou, rozbalenou
skupinou Atlas a syntetickými údaji. Na snímcích CZ 800 × 600 při 125 %
byly vidět oba kořeny včetně pracovního stromu, vodorovné stavy a stejně
zarovnané akce. Tři požadavky včetně HTTP 503 měly po jednom řádku.
Záhlaví však opakovalo Přehled a Přehled Hubu a známý důvod GPU busy
zůstal anglicky. V režimu s názvem v navigaci vynechat druhý globální
nadpis, ponechat jméno vybraného projektu i obě zkratky. Známý důvod
přeložit u stavu. Patička o nenalezené instalaci pocházela z prázdné
cesty náhledu. Tento průchod neověřuje přenos dat ani ovládání kliknutím.

Po úpravách prošlo **114/114** kontrol Přehledu a Aktivity. Na nových
snímcích CZ 800 × 600 ve tmě už není druhý nadpis ani druhý řádek
čekání GPU. Dvě složky mají zarovnané otevření, všechny tři požadavky
mají na svém řádku stav, čas, Stopu a Podrobnosti. EN 1200 × 760 ve světlém
režimu ponechává jediný velký nadpis a stejné zarovnání požadavků.
Vlevo ale zůstává další hledání a vysoký prázdný rámeček pro pouhé tři
cíle Domů. Další úprava v `shell.rs`: u krátkého seznamu zobrazit položky
přímo pod sekcemi bez vnitřního hledání a zbytečné skupiny. Zachovat
globální hledání, dlouhé seznamy i dostupnost všech tří cílů klávesnicí.

**Úzké okno 390 × 600, CZ, 125 %.** Náhled Právě teď ukázal roztažená
písmena v dlaždicích a zalomenou zkratku Procházet projekty. Pod 460 body
obsahu použít místo pěti různě vysokých dlaždic kompaktní klikatelné řádky
s popiskem vlevo a hodnotou vpravo. Plné jméno modelu zachovat v nápovědě
a přístupném názvu. Obě zkratky zkrátit podle skutečně dostupné šířky.
Při 800 × 600 zůstává mezi navigací a kartami celý řádek volných odkazů.
Kde je místo, připojit obě akce přímo za ovládání stránky. Zachovat
jediný výskyt každé akce, dostupnost z klávesnice a samostatný offline stav.

**Kontrola rozložení 15. 12.** V izolovaném nativním vykreslení se
syntetickými daty při 125 % se v českém okně 800 × 600 vešly odkazy
na požadavky a projekty vedle Obnovit a Data. Pod kartami byly současně
vidět požadavek API, běžící úloha, čekající úloha včetně důvodu a počet
záznamů. V Projektech měly dvě složky Atlas čitelné stavy a zarovnané
akce Otevřít projekt. V anglickém světlém okně 1200 × 760 ukázala
sekce Home tři přímé cíle bez lokálního vyhledávače. Náhled předvolil
kartu a rozbalení skupiny. Nedokládá kliknutí, živou obnovu ani instalaci.

**Provedený zdrojový řez.** Pod 460 body obsahu se pět metrik Aktuální práce
zobrazuje jako kompaktní odkazy s popiskem vlevo a zarovnanou hodnotou vpravo.
Dlouhý popisek modelů používá kratší vizuální název; přístupný název i nápověda
zachovávají celé označení a hodnotu. Neznámá hodnota zůstává pomlčkou a v
přístupném názvu je „Bez údajů“, nula se zobrazuje jako nula. Regrese pro CZ
390 bodů ověřuje stejné okraje řádků a zarovnání hodnot. Izolovaný nativní
náhled 390 × 600 při 125 % ukázal všech pět řádků i první aktivní požadavek.
Všechny požadavky a Všechny projekty se vešly vedle sebe. Dlouhá hodnota
využití modelu se zkracuje výpustkou. V prvním běhu Home a shell prošlo
145 ze 147 testů. Dvě očekávání hledání předpokládala filtr i v krátkých
sekcích a po zrušení filtru viditelnou položku ve sbalené skupině.
Po úpravě prošlo 27/27 cílených kontrol včetně obou scénářů, krátké
navigace a konečného rozložení metrik. Celá sada se znovu nespouštěla.

**Historie požadavků · plán po vizuální kontrole.** Při 390 × 600 v češtině
zůstává Data na vlastním řádku, neaktivní reset zabírá další řádek s počtem
a stav Selhalo se láme před kódem 503. Zkrátit viditelný nadpis při nedostatku
místa, zachovat přístupný název. Spojit rozsah a počet do jedné informace,
reset nabídnout při aktivním filtru. Nechat běžné filtry vedle sebe.
V úzkém výsledku rezervovat prostor pro výsledek, dát čas k ostatním údajům
a zachovat samostatný vstup do detailu a stopy. Porovnat český první výřez
při 390 a 800 bodech se stejnou trojicí záznamů, ověřit i anglickou verzi.
Ve webovém `dashboard.html` na `02e052d6` byl vedle akce i projekt.
V široké historii zobrazit krátký název projektu, když jej řádky obsahují
a je místo. Zdroj musí být v daném záznamu. Neodvozovat ho z výběru
v horní liště. Zachovat přesné ID, stav a akci Stopa.

**Historie požadavků · provedení.** `main.rs` žádá `timeline_page` s typem
`http`, limitem a kurzorem bez kořene. Proto i při vybraném projektu platí
„Ve všech projektech“. `views/requests.rs` ponechává akci, stav, čas a hledání
přímo v ovládání. Lokální reset na první stránce využívá načtené řádky,
návrat ze starší stránky vyžaduje nové čtení. `window.rs` spojuje počty
s rozsahem, od 900 bodů obsahu ukáže doložené projekty, pod 500 body
rezervuje první řádek pro akci a výsledek. Přesné ID dál určuje cíl stopy.
Při úzkém záhlaví `shell.rs` zobrazuje Požadavky s úplným přístupným názvem.

**Ověření historie 15. 12.** Izolované nativní okno eframe s trojicí
syntetických HTTP záznamů, vstupy přes `raw_input_hook`, snímky rendereru
při 125 %. V CZ 390 × 600 a EN 800 × 600 Tab, Enter, dvakrát dolů a Enter
vybraly `local_ai_repo` se dvěma výsledky ze tří. Reset myší ponechal Atlas
a vynuloval filtr bez nové operace. V CZ 390 × 600 se proti výchozímu
jednomu celému a druhému částečnému záznamu vešly všechny tři včetně Stopy.
Klik na akci otevřel chybu 503 s časem 920 ms, Escape obnovil zaměření na
stejném řádku. V EN 1200 × 700 se v tabulce rozlišily atlas a atlas-worktree.
Z devíti cílených regresí prošlo osm společně, poslední pro chybějící,
prázdnou a částečnou kolekci po opravě očekávání kombinovaného souhrnu
samostatně. Nešlo o živý backend, příjem fyzických kláves ani instalaci.

**Navazuje detail požadavku.** V českém okně 390 × 600 zabírají dvě dlouhá
tlačítka tři řádky textu nad příčinou. Zkrátit na Stopa a Protokoly
s úplným účelem v nápovědě i přístupném názvu. Příčinu `service_unavailable`
zobrazit česky. Společně ukázat stav operace, HTTP a trvání, aniž se
zamění úspěšný přenos za úspěšnou operaci. Zachovat přesný cíl a návrat.
Stejnou příčinu služby, timeoutu a nedostupného deníku pojmenovat shodně
v detailu požadavku i v navazující stopě. Ve stopě zachovat podrobnější
vysvětlení zkráceného výstupu a redakci neznámých chyb.

**Návazná kontrola 390 × 600.** V simulovaném snímku aktivního požadavku
odsunulo vysvětlení stáří samotnou hodnotu pod čtyři řádky textu. Umístit
stáří vedle stavu, zachovat informaci o sledování a přesunout vysvětlení
do nápovědy. V izolované stopě se zpětně zobrazil samotný objekt
`{"http_status_code":503}` jako Výstup. Opravit výběr výstupu v `trace.rs`,
zachovat skutečné strukturované odpovědi a události a nechat technická
metadata v detailu. Kód HTTP nesmí zůstat na jiném řádku než jeho popisek.
V malém okně se zalamuje také poslední nabídka Data v liště stopy.
Zmenšit vodorovné mezery a vnitřní okraje pěti tlačítek, výšku ponechat.
Při dalším zúžení musí zůstat dostupné přirozeným zalomením.

**Druhá úprava podle snímků.** Na šířce 390 zabírají tři krátké údaje
požadavku přes 130 obrazových bodů při měřítku 125 %. Srovnat popisky
do jednoho sloupce a hodnoty do druhého, ubrat výšku prázdných mezer
jen u textu. Zachovat zalomení dlouhé příčiny a celou cestu. Ve stopě
seskupit dobu a HTTP před údajem o modelu, pokud model chybí.
Zkrátit mezery mezi řádky metadat bez zmenšení ovládacích prvků.
V krátkém úzkém okně nahradit nesrozumitelný název nabídky „trac…view“
popiskem „Podrobnosti stopy“. Celé ID ponechat v nápovědě, přístupném
názvu a otevřených podrobnostech.

**Výsledek v izolovaném nativním okně (15. 12.).** Vývojářský průchod
s připravenými daty a simulovanými vstupy. V češtině při 390 × 600 se
výsledek, HTTP a doba vejdou na jeden řádek. Příčina, agent a čas mají
zarovnané hodnoty, rozestup krátkých řádků je 26 bodů. Esc vrátil fokus
na otevřený řádek historie. Pět akcí stopy se vešlo vedle sebe. Při HTTP
503 bez obsahu je výstup označen „Nezachyceno“. Ověřeno i selhání operace
při HTTP 200 s dobou 0 ms a anglický detail zkráceného výstupu při HTTP 422.
Cílená sada inspector, trace, trace_workspace, request_detail_ a
live_views_pause_follow prošla 64/64.

V Přehledu → Projekty při 800 × 600 CZ zachoval simulovaný přechod na
warming 48 skupin, 50 složek a 2 pracovní stromy. Při měřítku 125 %
byl jediný rozdíl dvou ustálených snímků v oblasti x 828–940, y 153–164
(„Poslední hlášení“). První načítání bez dat a chyba zobrazily různá
vysvětlení bez falešné nuly. Rozbalená skupina se dvěma cestami zůstala
čitelná při obnově v 800 × 600 CZ i 1200 × 760 EN.

**Právě teď · návrh podle naplněného okna.** Při 800 × 600 stav,
zdroj a čas začínají v každém řádku jinde. Akce uprostřed věty ztěžují
porovnání. Od 540 bodů obsahu držet vlevo stav, uprostřed zdroj a pod
ním jen dostupné údaje, vpravo akci. Krátký čas patří ke zdroji, dlouhý
důvod čekání se zalomí v textové části. Pod 540 ponechat čitelné karty.
Od 900 zachovat společné sloupce a ztišit záhlaví. V obou šířkách
ponechat přesné ID, návrat fokusu, odlišit dobu zpracování od čekání.
Počty a modely v šířce mezi telefonem a velkým oknem ukázat ve dvou
nízkých řadách, bez změny cíle, období nebo významu chybějících dat.
V záložkách jednoznačně odlišit poslední požadavky a souhrn projektů
od odkazů na úplné seznamy. Nevytlačit stav obnovy na nový řádek.

**Nález z F5 v izolaci.** Při čtení Přehledu vrací `from_signals`
stav Checking i s platným snímkem. V 800 × 600 se tím oba odkazy
přesunuly z lišty do těla a posunuly seznam o řádek. Ve velkém okně se
mezi nadpis a odkazy vložil druhý ukazatel průběhu. Zachovat umístění
odkazů při známém připojení a stejném snímku. Průběh nechat v záložkách
a v operační liště. Zachovat samostatný první start a skutečnou chybu.

**Výsledek po opravě.** Izolované nativní okno s aktuálním vykreslením,
automatickým dotazováním vypnutým a syntetickým vstupem F5 četlo přes
`tools/desktop.py` skutečné odpovědi `desktop_smoke.isolated_hub`.
Po prvním načtení 11 složek následovaly tři obnovy v každém okně.
Při 125 % bylo vidět šest celých řádků v CZ 800 × 600 a osm v EN
1200 × 760. Oblast souhrnu, stránkování a řádků byla na všech snímcích
od prvního výsledku přes probíhající i dokončená čtení pixelově stejná.
Snímky se pořizovaly s odstupem před dalším F5, aby vykreslení dokončeného
čtení nepřekryla nová obnova. Žádná z těchto odpovědí neměla
`snapshot_warming=true`. Pro tento příznak platí výše uvedená simulace.
Na kartě Právě teď byly zdroj, čas, čekání a rozdílné modely ověřeny
na připravených datech v tmavém i světlém okně. Kontrola nepokrývá
skutečnou inferenci, nainstalovaný Hub ani nezávislý uživatelský test.

V sadě `views::home::` prošlo 92 z 96 případů napoprvé. Po úpravě
kontroly rozložení podle prostoru za boční lištou, čtení popisku
neznámého modelu a výběru prvního viditelného tlačítka podle souřadnic
prošly tři ze čtyř opakovaných případů. Poslední odhalil přesah pravé
hrany akce o 0,94 bodu. Po rozšíření sloupce stavu a přidání pravého
odsazení prošla i tato přesná kontrola bez zaokrouhlení. Následný
český snímek 800 × 600 ukázal všechny tři akce ve stejném sloupci.

**Statistiky endpointů.** Před úpravou se při 390 × 600 první řádek
schoval pod okraj okna, dvě záhlaví byla zkrácená, řazení zabíralo
samostatný řádek i v žebříčku. Při 800 × 600 bylo vidět čtyři výsledky,
v detailu chybujícího endpointu dominoval odznak „Použité“.

1. Zachovat rozsah projektu, období, skupiny s počty a přepínač
   seznamu a žebříčků. V úzkém okně přesunout řazení a typ do jedné
   nabídky. Skrýt řazení seznamu v žebříčcích. Správu statistik oddělit
   od filtrů, ponechat potvrzení vázané na rozsah.
2. Na šířce pod 500 bodů obsahu ukázat název, počet a úspěšnost bez
   useknutých popisků. Kompletní měření zůstanou v detailu. Nad touto
   šířkou srovnat názvy vlevo, zmenšit vysoké řádky, zachovat p95 a typ.
3. V detailu dát hned pod název rozhraní a obě případné potíže, vedle
   sebe celková a neúspěšná volání, úspěšnost a pak časy. Zachovat nulu,
   chybějící údaje a technický detail. Esc vrací výběr a filtr.
4. Z Přehledu porovnat počty pomalých i chybujících s odpovídajícím
   seznamem a oběma žebříčky. Jedna položka může být v obou skupinách.

**Rozložení po úpravě.** V českém nativním okně se vzorkem 15 položek
bylo bez posunu při 390 × 600 vidět pět úplných řádků a při 800 × 600
všech šest shod. Úzká lišta má kratší název Endpointy, výběr typu
a řazení pod Filtry a správu statistik za oddělovačem. V širší liště
popisky předcházejí výběrům. Detail odděluje pomalé a chybující položky
od nepoužitých. Při návratu se vyžaduje stejný projekt a jediná shoda
typu a názvu, aby stejně pojmenovaný nástroj MCP nepřevzal fokus HTTP.

**Průchod v izolaci 15. 12.** Vývojářské okno eframe s řízeným vstupem,
dočasným profilem, desktopovým adaptérem a lokálním testovacím Hubem.
Z Přehledu po F5 otevřeno Pomalé (CZ 800 × 600) a v odděleném běhu
Failing (EN 1200 × 760). V každém běhu zvolená skupina uváděla jednu
shodu ze 441 načtených položek od vynulování statistik. V seznamu
i obou žebříčcích bylo pouze HTTP `/api/command`. Detail ukázal
3 volání, 1 selhání, úspěšnost 66,7 % a p95 2 275 ms. Esc vrátil
fokus, Enter znovu otevřel stejný detail. Po dalším Esc šlo přepnout
na žebříčky bez změny skupiny. Nepoužita skutečná data ani reset.
Následné úpravy zkrátily výšku řádků úzkého detailu a vrátily plný
název řazení od 850 bodů obsahu.
Cílené testy statistik endpointů po těchto úpravách prošly 27/27.
Nativní průchod předcházel posledním dvěma úpravám rozložení.

Model Overview má nyní v těle jedinou dominantní akci **Installed models**;
opakované odkazy na čtyři skupiny a nabídka More tools zmizely. Všech 18
registrovaných cílů zůstává v levé navigaci rozdělené do čtyř pracovních
skupin a v globálním hledání. Render regrese ověřuje EN/CZ při 420 a 920 px
a zachování registrace a hledání všech cílů; nový testovací běh ji zahrnul.

Poslední požadavky nyní používají známý lidský název akce; pokud ten chybí,
známou trasu použijí jen po allowlist mapování. Neznámá či chybějící hodnota
zůstává `Hub request`; bezpečná trasa se ukáže až v rozbalených technických
podrobnostech. Agent přidal EN/CZ render pokrytí; AccessKit ověřuje fallback
na řádku podle přesného trace ID, protože jeden viditelný text může mít více
uzlů. V nejnovějším běhu se tento fallback ověřil; česká větev skončila až
na zastaralém očekávání anglického názvu Details, které je opravené, ale
zatím neověřené.

**Průchod work12c · vývojové okno s dočasným Hubem.** Vstup jen uvnitř
aplikace, bez zaměření okna v OS. Enter na dvou shodách nic nezměnil.
Po Tabu na snímku 11 chybí viditelné zvýraznění, potvrdit v aktivním
okně. Po výběru alpha/Shared souhlasila přesná cesta s dočasným projektem.
Chyba náhledu → Znalosti → Procházet vše → inicializace (27–38) zachovaly
cíl. Snímek 40 ukazuje běžící operaci, nikoli hotové potvrzení. Po návratu
zůstaly všechny tři hodnoty konceptu. Náhled (44), uložení (50) i nové
čtení (51) ukázaly stejné ID inc-84b8452510ef3496. V 800 × 600 na 125 %
je v řádku vidět zpráva i stav (55). Detail (57) má stejný stav a hned
ukazuje zprávu a příčinu. Potvrzení (46) mělo příčinu pod okrajem a
syrové false. V dalším sestavení ověřit zhuštěné dvojice popisek a hodnota.

Historie (62–67) při 125 % zobrazila 97 událostí. Filtr inference_attempt
našel jednu. Syntetická událost zapsaná do dočasné telemetrie přes
record_stage ukázala neznámý výsledek modelu a selhání přenosu zvlášť.
Neběžela inference. Stránkování Older/Newer/Latest už prošlo v work12k;
nový full-window test teď doplňuje pokrytí obou pohledů a chybějícího
kurzoru. Prošel 1/1.

**Aktualizace work12i · izolovaný nativní Hub.** Klik na řádek při
800 × 600 a 125 % otevřel detail přesné události (snímky 6–8). Název
události je vlevo, výsledek a čas mají samostatné sloupce a řádek má
viditelný podklad i zvýraznění. Při obnovení záložky Projects & requests
(snímky 15–19) zobrazil žlutý indikátor, ponechal souhrn 10 skupin,
10 kořenů, 0 worktrees, stránku 1/2 a osm známých čekání i řádky projektů.
Po dokončení indikátor zmizel, hodnoty zůstaly. Cesta reprodukovala
warming obrazovky v syntetickém datasetu; původní 48/50/2 z uživatelových
snímků nebyla v izolovaném backendu reprodukována. Čtení nainstalované
8.2.1 ukázalo starší `Workspace overview` a stejné počty 48/50/2; v tom
okamžiku byl seznam načtený a přechod do `Loading project inventory…`
znovu zachycen nebyl. Cílená sada projela
14/14. Nový test klikání předtím selhával kvůli časovému kroku jedné
sekundy ve fixture, ne kvůli živé interakci; krok odpovídá 1/60 s jako
u ostatních pointer testů. Okno ukončeno s kódem 0.

**Current WIP follow-up · Project overview refresh.** Dvě uživatelovy
snímky odpovídají běžícímu `bin/desktop/8.2.1/local-ai-hub-desktop.exe`
(proces 19180); tento binární soubor nebyl nahrazen zdrojovou změnou.
V aktuálním WIP se při dostupném aktuálním či posledním kompletním seznamu
skryje druhý falešný stav „Refreshing project inventory…“. Při prvním
načtení, prázdném warming inventáři či chybě zůstane stav nezměněn.
`cargo test --locked --offline --manifest-path desktop/Cargo.toml -j 1
views::` prošel 478/478; navazující debug build prošel. Čerstvý kandidát
v izolovaném Hubu zobrazil deset syntetických projektů. Při ručním Refresh
zůstaly počty, stránkování i osm čekajících stavů; viditelný byl jeden
souhrnný indikátor obnovy, ne druhý indikátor inventáře. Po dokončení se
stejný inventář zachoval. Výsledný screenshot po pokusu změnit rozměr okna
byl 628 × 790, zobrazil sedm celých řádků; přesné 800 × 600 ověření
zůstává otevřené. Izolovaný proces i stav byly odstraněny. Nainstalovaná
8.2.1 zůstává spuštěná a beze změny.

Work12f zachytil předchozí stav ve 156% přiblížení a před opravou
zarovnání/klikání. Neber jej jako důkaz aktuálního vzhledu.

**Stránkování work12k · Telemetry history.** Do dočasného Hubu bylo
zapsáno 120 syntetických událostí bez inference. Při limitu 50 zobrazil
poslední stránku se záznamy 108–112 (snímek 9), **Older** zobrazil starší
záznamy 58–62 (11), **Newer** otevřel novější stránku (13) a **Latest**
ukázal aktuální konec seznamu se záznamy 123–127 (15); po návratu byl
Newer vypnutý a Older dostupný. Identifikátory se v průběhu průchodu
posunuly, protože izolovaný desktop dál zapisoval vlastní testovací
události. Ověřen je pohyb mezi stránkami, ne stabilita řádků při souběžném
přítoku. Okno ukončeno s kódem 0.

**Klávesnice work12l · Telemetry history.** Cílený AccessKit/egui test
`telemetry_history_row_supports_enter_space_and_escape_focus_return`
prošel 1/1. Enter i Space otevřely přesnou událost 702. Escape se vrátil
k řádku 702 a obnovil jeho zaměření. V reálném vývojovém okně se simulované
Taby bez zaměření okna v OS pouze přidaly do vstupu bez viditelné změny.
To nedokazuje selhání ovládání při skutečném zaměření okna; ruční OS
zaměření v tomto průchodu ověřeno nebylo. Klikání řádku bylo v work12i
ověřeno v okně. Běh ukončen kódem 0.

**work12m · kompaktní navigace a Search workspaces.** V hlavičce zůstává
aktuální pohled, jediný výběr pohledů a oddělené akce Refresh/Data;
přímé souběžné navigační tlačítka se přesunula do výběru. Registrovaný
index zobrazuje jen nahlášený kořen jako krátký koncový úsek, celý řetězec
zůstává v přístupnosti a nápovědě. Index-only záznam nevyrábí projekt ani
cestu. Tři cílené Rust testy prošly 3/3. Izolovaný kandidát se sestavil a
jeho AccessKit strom načetl Home i tři trasy. Windows snímek se ale
nesprávně navázal na cizí okno; zahodil jsem ho a neberu jej jako vizuální
důkaz. Kandidátní proces jsem ukončil. Instalaci jsem neměnil. Live API
readback dodaný agentem hlásí 26 indexů: 25 registrovaných s dostupným
root, jeden unregistered bez root; žádný čas ověření. Při limitu 1 vrací
server jednu položku a celkové `total=26`, bez `has_more`; nativní pager
má proto vycházet z total a skutečného počtu vrácených položek.

**work12n · blikání Přehledu projektů.** Dva dodané snímky odpovídají
historickému `home_projects_summary` z revize `2a10fc706f610a510e5366789cd075e86725dbd5`:
při dostupné přednačtené stránce Projects zobrazoval pět souhrnných počtů;
když tato stránka chyběla, přepnul na tři počty ze snapshotu Overview a
nezávislý `home_projects_pending()` pod ně vložil `Loading project
inventory…`. Příčinou bylo střídání dvou datových zdrojů a jejich odlišných
stavů načtení, ne blikání samotného vykreslování. Aktuální zdroj už tento
starý souhrnný renderer nepoužívá; přesný text načítání zůstal jen v
nevyužitém překladovém slovníku. Zdrojový fix při warming nebo čekající
obnově podrží poslední úplnou inventuru stejného projektu/scope a skryje
průběžný text `Refreshing project inventory…`, dokud jsou její řádky
k dispozici. Skeleton zůstává jen pro první načtení bez známých řádků;
dokončená chyba zobrazí nedostupný stav bez vydávání cache za aktuální data.
Regrese `overview_keeps_last_complete_project_inventory_visible_without_false_loading`
ověřuje zachování řádků bez falešného loadingu. Nejnovější širší běh
`views::` měl 474 úspěchů a 4 neaktuální očekávání, která předpokládala
zobrazení ID v běžném řádku požadavku. Po úpravě těchto očekávání prošlo
`views::home::global::tests` **63/63** a běžný offline desktop build uspěl.
Souhrnné stavy uzavřené
skupiny nyní používají samostatné štítky s nezalamovaným textem; render
regrese ověřuje EN/CZ i extrémně úzký vnitřní prostor 20 px, který
reprodukuje skládání písmen z druhého snímku. Kandidát
`desktop/target/debug/local-ai-hub-desktop.exe` byl sestaven 14. 12. v
19:08:57 UTC a spuštěn s dočasnou konfigurací, syntetickými projekty a
odděleným úložištěm. Nativně se otevřel Projects a ukázal „11 projects
loaded“; dodaný snímek však odpovídá kartě „Project overview“ uvnitř Home,
kterou tento průchod neotevřel. Nejde proto o přímé potvrzení, že blikání v
této kartě uživatel neuvidí. Instalovaná aplikace ani její data nebyly
měněny. Texty dodaných snímků odpovídají odstraněnému rendereru, přesný
proces použitý pro snímky však potvrzen není.

**Následné nativní ověření a oddělení Home, 14. 12. 2026.** Dva čerstvé
offline buildy uspěly. První běh `views::` měl 475/478; tři selhání byla
zastaralá očekávání po přejmenování záložky nebo chybná identita ve fixture.
Po opravě těchto očekávání prošel `cargo test --locked --offline
--manifest-path desktop/Cargo.toml -j 1 views::home`: **85/85**.
Nový debug kandidát v izolovaném okně ukázal Home → **Requests** se třemi
jednořádkovými záznamy a bez projektových řádků; Home → **Projects** ukázal
10 skupin, 10 registrovaných kořenů, 0 worktrees, stránku 1/2, osm čekajících
stavů a osm řádků bez nedávných požadavků. Oba snímky i AccessKit potvrzují,
že se seznamy už nemíchají. Obrazovky zůstávají kompaktní při 1200 × 785;
šířky 535, 636 při 125 %, 696, 800 a 1200 bodů pokrývá render regrese.
Přechodný warming stav není v nativním okně zachycen; zachování poslední
inventury během warming/pending a následnou chybu pokrývá
`overview_keeps_last_complete_project_inventory_visible_during_refresh`.
Nainstalovaná 8.2.1, její proces a uživatelská data zůstaly nedotčené.

**work12o · stránkování Requests a Telemetry history.** Pager už existuje
v `views/requests.rs`; nové ovládání jsem nepřidal. `Older` vyžaduje
`has_more=true` a kladný celočíselný monotónní `next_cursor`, `Newer`
vrací uložený kurzor a obě akce zachovávají místní filtry. `main.rs` ukládá
celou odpověď timeline včetně metadat do snapshotu. Full-window test pro
obě obrazovky, návrat kurzoru a chybějící metadata prošel 1/1.
Izolovaný nativní průchod Telemetry history z work12k už stránkování ukázal;
Requests v nativním okně tímto prokázané nejsou.

**work12p · kompaktní pracovní řádky.** Recent requests měří stav, stáří,
identitu a akce společně; při dostatečné šířce se vejdou na jeden řádek.
Fixture pro šířku 636 pt při 125 % používá čerstvé časy, aby dlouhé
„N days ago“ z nereálného Unix času 100 nezpůsobilo falešný wrap.
Projektové řádky měří šířku přeloženého odznaku a akce; na úzkém okně
skládají identitu a ovládání záměrně. Karta Transfers už měla popisky
všech tří počtů; doplněna EN/CZ render kontrola.

První souhrnný běh `cargo test --manifest-path desktop/Cargo.toml --locked
--offline -j 1 --bin local-ai-hub-desktop views::` zkompiloval kandidáta a
spustil 476 testů: 470 prošlo, 6 selhalo. Tři Home selhání odhalila přesah
tlačítka do 0,75 pt za okraj; zdroj rezervuje 2 pt. Knowledge očekávání
starého popisku bylo upraveno podle nového kompaktního „Režim“. Dvě Projects
kontroly nyní ověřují jediný command-palette alias `Index inventory`, jeho
cíl `Search workspaces` a zachování přesného kořene `/repo/current`.

Následný úplný běh `cargo test --locked --offline --manifest-path
desktop/Cargo.toml -j 1 views::` prošel **478/478**. Předchozí pokus
odhalil chybnou Home fixture a zastaralá očekávání duplicitního projektu
a nepřeložené tlačítko Restore; opravy zachovaly kontroly čitelnosti,
přesného cíle a lokalizované akce. Po tomto běhu Recent requests dostal
ještě pouze 4 pt odstup místo opakovaných oddělovačů. Tento kosmetický
hunk nebyl samostatně znovu testován.


Nativní kandidát zůstává zastaralý; vizuální přijetí řádků Recent requests,
Home a Restore vyžaduje nový izolovaný build a okno. Instalovaný Hub zůstává
nedotčený.

**work12p · zhuštění přehledu indexů.** Search workspaces teď drží ovladač
`Details` přímo vedle názvu workspace; kořen i údaje zůstávají dostupné.
Úzký přehled Exportu zobrazuje tři lokalizované počty v zalamovacím řádku,
ne jako tři svislé dvojice, a dlouhý kořen zkracuje jen vizuálně. Plný kořen
zůstává v tooltipu i AccessKit. Po změnách prošel úplný `views::` běh
477/478; jediný fail byl nově přidaný test, který vybral jiné tlačítko
`Details` podle pořadí uzlů. Po párování ovladače s názvem stejného řádku
prošel cílený test `workspace_rows_show_reported_root_and_hide_missing_root_at_all_widths`
1/1. Úplná sada se po opravě neopakovala. Současný izolovaný kandidát byl
sestaven a vizuálně otevřen proti syntetickému Hubu s deseti registrovanými
projekty a jedenácti indexy. Search workspaces správně ukázal `11/11`
shod; při 1200 × 760 se ale vešlo jen šest řádků, protože krátká cesta
stále zabírala druhý řádek a u duplicitních `Shared` opakovala kontext už
obsažený v názvu. Následující úprava proto zkouší jednořádkové široké
identity s úplným kořenem v tooltipu, detailech a AccessKit.

Export & restore ukázal deset registrovaných projektů, viditelných osm
řádků při 1200 × 760. Tři pojmenované počty zůstaly v tabulce čitelné a
dlouhé cesty byly zkrácené pouze vizuálně. Jde o syntetickou vizuální
kontrolu, ne o živou instalaci. Nainstalovaný Hub 8.2.1 zůstal spuštěný a
nedotčený; nový kandidát jej nenahrazuje.



**Po snímcích 46, 57, 62 a 67 · zdroj a vykreslení v testu.**
Potvrzení řadí zprávu a stav před míru jistoty, popisky a hodnoty jsou
vedle sebe. Nadpis incidentu používá třídu chyby. Historie nemá rámeček
Actions, čas a výsledek mají vlastní sloupce. Události bez známé akce
rozlišuje krátké číslo a dostupná kategorie. Detail vynechává prázdný
projekt a agenta, u pokusu doplňuje časový limit k výsledku přenosu.
První skupina prošla 49/53. Po změnách prošlo 7/7 cílených kontrol
včetně všech čtyř původních selhání (výběr složky, potvrzení, uspořádání
detailu incidentu a šířka historie). Celá sada se neopakovala.
Zbývá stránkování bez nového přítoku, aby šlo potvrdit návrat ke stejným
řádkům. Klávesnicové chování je ověřeno cíleným render testem, ale v
aktivním nativním okně zůstává nevizuálně potvrzené. Snímky work12c
zachycují stav před těmito úpravami.

**Výchozí stav · Historie telemetrie (work12b, snímek 88).**
V okně 800 × 600 jsou vidět tři čísla řádků a tři časy, ale žádná
akce ani výsledek. Z deseti sloupců v records.rs zůstávají čtyři.

1. Ve views/requests.rs zkrátit ovládání historie na velikost stránky,
   nejnovější, novější a starší. Ponechat informaci o celé instalaci
   a filtru načtené stránky. Zachovat historii kurzorů a jediný filtr.
2. Ve window.rs dát přednost akci, výsledku a času. Jeden řádek na
   událost bez vodorovného posunu, ve větší šířce také trvání a agent.
   ID ponechat pro výběr a detail. Dva stejné názvy musí otevřít
   správný záznam. Zkrácený text musí být dostupný po otevření.
3. V inspector.rs ukázat u pokusu o inferenci výsledek přenosu a
   výsledek modelu zvlášť podle kontraktu v části 03. Timeout s neznámým
   výsledkem modelu nesmí vypadat jako zamítnutí modelem. Žádné
   spojování událostí. Zkontrolovat chybějící údaje a obě lokalizace.
4. V izolovaném okně s daty zkontrolovat první a starší stránku, návrat,
   hledání a otevření konkrétního řádku při 100 a 125 %. Zvlášť uvést,
   které druhy událostí byly jen v syntetickém testu.

**Výchozí stav · Práce a Znalosti (work12b).** V izolovaném okně bez
zaměření otevřel Ctrl+L seznam. Enter se dvěma shodami ponechal původní
výběr, Tab a Enter otevřely beta (11–13). Klik na alpha (16–19) nemusel
otevřít druhou nabídku. Incidenty v 800 × 600 při 125 % zobrazily
stav, limit, výpis a znalosti v jednom řádku, prázdný výsledek bez posunu.
Chyba náhledu před inicializací (32) vedla k ruční návštěvě Znalostí.
Inicializace po potvrzení (38–46) a návrat (52) zachovaly rozepsané
hodnoty Import42, Missing sample input 12 a Example data not supplied.
Po kontrole náhledu a potvrzení odpovídalo ID inc-84b8452510ef3496
v náhledu, výsledku i nezávislém čtení v okně (54–60). Lokální filtr
ukázal 0 z 1, vymazání vrátilo stejný řádek (74, 76). Po změně projektu
na beta zůstalo v seznamu 0 (97). Okno bylo ukončeno s kódem 0.

**Další krok · stejný incident od náhledu po detail.**

1. Na 64 a 71 se ve výchozím seznamu ztrácí zpráva za okrajem.
   Ve window.rs pro Incidenty využít dostupnou šířku, v jednom řádku
   ponechat stručné otevření podle třídy chyby, stav a zprávu. Přidat ID
   jen při dostatku místa. Celé ID musí zůstat cílem výběru i návratu.
   Delší text zkrátit s nápovědou. Všechny položky patří do detailu.
2. Na 66 v inspector.rs hlásí detail neznámý stav a místo původu zobrazí
   objekt. Použít stejnou interpretaci jako views/tasks.rs::incident_cell.
   V záhlaví třída chyby a stav, poté popis, příčina a ověřená oprava.
   Zdroj manual pojmenovat, v běžném textu nevykreslovat JSON. ID a
   původní technické hodnoty ponechat dostupné, nic nedopočítávat.
3. Na 32 vede selhání náhledu pouze k obnovení. U konkrétní chyby
   nedostupného úložiště nabídnout otevření Znalostí pro stejnou složku.
   Žádný zápis, zachovat koncept i návrat, ostatní chyby beze změny.
4. Na 40–46 musí člověk hádat význam dvou prázdných ID. V inicializaci
   Znalostí ponechat režim a přesný cíl, volitelné identifikátory až po
   rozbalení. Zrušit opakovaný titulek a dvojí název režimu. Při úspěchu
   ukázat výsledek přímo u formuláře, zachovat původní potvrzení.

5. Potvrzení inicializace a uložení incidentu (44, 56). Ve window.rs
   popsat přesnou operaci a cílovou složku. Ukázat přeložený režim,
   volitelná ID při vyplnění, u incidentu popsat třídu chyby a zprávu.
   Prázdné klíče a opakovaný název operace nepatří do hlavního souhrnu.
   Zachovat technické parametry, případné neznámé hodnoty, bezpečné
   potvrzení i Escape. Neměnit payload ani rozhodování o provedení.

**Předchozí návrh · Práce a Znalosti (work12).** Přehled
a Historie prošly izolovaným průchodem transfer11c. Další krok je zkrátit
cestu od prázdného seznamu k prvnímu záznamu. Vývojové okno 800 × 600
ukázalo následující problémy. Cílem je viditelný výsledek při 125 %,
stejná cesta klávesnicí a myší, bez automatického zápisu.

1. Incidenty (17, 38, 42). Ve views/tasks.rs spojit stav, limit a načtení.
   Zkrátit popisky u výběrů, zachovat přístupné názvy. Ve starém webu
   (`dashboard.html` 632–640) bylo hledání, stav a založení pohromadě.
   Desktop navíc potřebuje rozlišit lokální filtr textu, stav v načtené
   dávce a samostatné hledání dřívějších chyb. `desktop_dispatch_state.py`
   aplikuje stav až na vrácenou dávku. Založení incidentu
   musí zůstat viditelné a otevírat samostatný formulář. Hledání dřívějších
   chyb a odkaz na znalosti patří vedle sebe. Při zúžení zalomit celé
   ovladače. Zachovat přesný projekt, náhled, revizi i potvrzení.
2. Prázdné Incidenty a rezervace souborů (17, 33). Ve window.rs nahradit
   obecný panel s neúčinným Review actions & filters stručným stavem podle
   zdroje. Rozlišit načtenou nulu, serverový filtr, místní filtr a chybu.
   Vymazání místního filtru nesmí změnit dotaz serveru. Neměnit jiné seznamy.
3. Tabule plánu (25). Ve work_board.rs odstranit 0/0 a pokyn k vytvoření
   úlohy bez dostupné akce. Když nejsou úlohy, uvést skutečný další krok
   přes správu plánů. Když jen neodpovídá filtr, nabídnout jeho zrušení.
   Zachovat filtry při běžném návratu, rozlišit neúplná data.
4. Znalosti (29, 48, 50). Ve views/knowledge.rs spojit volbu zdroje
   s volbami hledání a procházením. Pod ní ponechat dotaz a spuštění.
   Cílit na dva řádky ovladačů pod kartami při dostatku místa. Neopakovat
   vysvětlení vyhledávání. Pokud chybí katalog, musí zůstat viditelná
   cesta k inicializaci a přesný důvod. Výběr zdroje zachová dotaz,
   nikdy sám nespustí hledání ani zápis.

5. Výběr projektu (work12/13, transfer11c/14). Po zadání Shared je ještě
   nutné otevřít druhý výběr. Hlavní modré tlačítko vede z práce pryč.
   V shell.rs v režimu registrovaných složek zobrazit pod hledáním rovnou
   nízké řádky s názvem a rozlišující cestou. Výšku seznamu omezit podle
   okna, povolit jeho vlastní posun v dialogu. Vybraný projekt označit.
   Enter z dotazu jen při jedné shodě, jinak Tab a Enter na konkrétní
   složce. Dvě shody nikdy nevybírat automaticky. Ponechat dostupný
   přesný kořen, Escape, ochranu změn a možnost spravovat registr.
   V režimu výběru cesty ponechat prostor textovému poli a procházení.

**Historický podklad pro transfer11c · seznam projektů (transfer05/13 a 39).**
Na Přehledu sloučit samostatný součet čekajících se souhrnem skupin, pokud
je seznam na jedné stránce. Zachovat důvody a oddělit neúplné počty.
Při stránkování se čekání stále vztahuje jen k viditelné stránce.
V Projektech se pro pozastavený projekt ukazuje poslední naměřený postup
na samostatném řádku, ačkoliv se procento vejde ke stavu. Na běžné šířce
ukázat stav a procento spolu, podrobnosti zpřístupnit i čtečce. Zachovat
rozlišení aktivního a pozastaveného měření, důvody čekání, pravé akce
i přesnou cestu. Bez naměřené hodnoty žádné vymyšlené procento.

**Navigace po kontrole models08f/10.** Vedle sebe jsou Pohledy a Zobrazení.
První nabídka mění stránku v sekci, druhá nabízí technická data a případně
výsledek. Zachovat Pohledy, druhou nabídku pojmenovat Data (EN i CZ).
Sjednotit výpočet šířky a popisek. Na 800 × 600 ověřit, že se položky
vejdou a po otevření nabídky je jasné, jak zobrazit technická data.

**Další úpravy podle českého okna accept06.** V okně 800 × 600 při 125 %
Enter ze statistik otevřel nainstalované modely přímo. Zachovat tento fokus.

1. Na snímku 33 zůstalo Zobrazení na samostatném řádku. Započítat šířku
   aktivního názvu i obou nástrojů, přesunout méně důležité cíle pod Pohledy.
   Neztratit název stránky ani akce. Vyzkoušet návrat k širšímu oknu.
2. Na snímku 31 spojit období a filtr podle dostupné šířky. Místo surového
   process zobrazit lokalizované období, při shodě nepsat totéž dvakrát.
   Rozdíl požadovaného a skutečného období musí zůstat vidět.
3. U přijaté odpovědi v patičce překládat název pohledu, zachovat cizí
   názvy i všechny skutečné chyby. Zkrátit duplicitní pokyn v hledání režimu.
4. V tabulce exportu (21, šířka 1200) ponechat mezeru mezi posuvníkem
   a výběrem projektu. Zkrátit opakovanou akci, zachovat celý přístupný
   popis a přesný cíl. Snížit výšku řádku bez zmenšení písma a tlačítka.
5. Diagnostika (40) má nad první chybou šest řádků popisu a stavů.
   Spojit počty a stáří do řádku, nechat akce u nich, vysvětlení řazení
   skrýt do detailu. Zachovat příčinu chyby, původní zprávu a cestu do logu.
   U protokolů (42) spojit hledání s resetem. Při zúžení zalomit celé
   skupiny, ponechat rozsah exportu a ovládání sledování.
6. V hledání (38) jednou uvést shodnou sekci a pohled, např. Diagnostika.
   U ostatních názvů zachovat rozlišení sekce i dosažitelnost klávesnicí.
7. Opravit nefunkční tlačítko Otevřít export diagnostiky. Vyhledání cíle
   očekává interní název Project and diagnostics archives, dosud dostává
   zobrazovaný text Export & restore. Přejít na Export i z dřívější Obnovy,
   nezahájit zápis, zachovat ochranu rozpracovaného formuláře. Prověřit
   stejnou chybu u ostatních přímých odkazů a vyzkoušet návrat do zprávy.
8. V izolovaném procesu vyvolat běžné zavření okna a po prodlevě poslat
   Open přes jeho vlastní kanál tray. Přes identitu okna a PID odečíst
   skutečnou viditelnost před, během a po skrytí. Porovnat pohled a filtr.
   Bez globálních kláves, manipulace s cizím oknem nebo systémovou lištou.
   Tento průchod neověřuje fyzický klik na ikonu v oznamovací oblasti.

**Přehled bez zbytečných řádků.** Snímek accept05/3 ještě ukazuje kartu
v kartě a stejné hodnoty grafu v nadpisu i pod grafem. Při další úpravě
zachovat čitelné písmo, klávesnici a plné hodnoty včetně chybějících dat.

1. Nahoře spojit tři počty a dvě informace o modelech do jednoho pásu
   bez druhé vrstvy rámečků. Při menší šířce dvě celé skupiny pod sebou.
   Nenechat dlouhý název modelu vytlačit sousední údaj. Při obou známých
   nulových zdrojích stačí krátký stav vedle nadpisu.
2. Grafy mají hodnotu i jednotku přímo u názvu. Historické vzorky zpřístupnit
   na vyžádání i klávesnicí. Zobrazit společné období a stáří jen jednou.
3. V samostatných záložkách Requests a Projects ověřit tři poslední záznamy
   i dvojici stejně pojmenovaných projektů. Stav nesmí tvořit svislý sloupec
   písmen. Název akce, výsledek, čas a vstup do detailu držet v řádku, pokud
   se vejdou. Dlouhé názvy a plná ID zpřístupnit po rozbalení.
   Na snímcích transfer03/3, 5 a 9 tři stejné názvy skrývají mimo jiné
   seznam indexů a rezervaci GPU. Zdroj mapuje přesně `/api/rag/workspaces`
   a `/api/gpu-reservation` na lokalizované názvy; redigované `<path>`
   zůstává obecným Hub request. Počty skupin, složek a pracovních stromů dát
   k jedinému nadpisu skupin, zachovat stav nedostupných dat.
4. Porovnat snímky 1200 a 800, české i anglické popisky a zvětšení 125 %.
   Společný test až po dokončení celé úpravy včetně filtrů a stavu služby.

**Přenosy z téhož okna.** transfer03/16 a 34 hlásí nedostupný seznam
i po návštěvě Projektů se dvěma složkami (18). Při otevření nabídnout
obě konkrétní složky z jedné společné odpovědi. Výběr musí znovu načíst
obsah konkrétního cíle. Připravenost v 23 zkrátit na stav, pojmenované
počty, průběh a akce bez opakovaných rad. Výsledek přenosu uvést u akce
jen pokud je jednoznačně spojen se správnou operací a cílem.

V potvrzení (transfer03/27 a 45) je okno u levého horního rohu, pole
„root“ a „file“ nevysvětlují směr operace. Umístit dialog na střed,
překládat názvy podle směru a uvést konkrétní účinek. Obě celé cesty
musí zůstat čitelné. Zachovat Escape, pořadí fokusu a samostatné potvrzení.
V Projektech (18) srovnat stav, složku a akce do stejných sloupců
i při přítomnosti důvodu čekání. Postup indexace využije vyhrazené
místo v řádku, pokud se vejde. Celou cestu a důvod ponechat dostupné.

**Následná kontrola transfer04.** V okně 1200 × 760 jsou na 4 a 6
projekty i požadavky po jednom řádku včetně 85 % a důvodu čekání.
Výběr z čerstvého seznamu fungoval (11 → 13). Po vypršení platnosti
se tlačítkem v 20 nepodařilo seznam obnovit (22 a 24). Zkontrolovat
skutečný návrat a kontext čtení, povolit jedno čtení při otevření
a případnou chybu uvést u výběru. Na 11 zabírá složka 129 bodů.
Převést na kompaktní sloupce se společnými názvy počtů. Na 13 odstranit
tvrzení, že pozastavená indexace pokračuje. Potvrzení 17 je uprostřed
s oběma cestami. Escape zrušil export, soubor nevznikl.

**Blokující zalomení v češtině.** V transfer04/42 má vybraný projekt
v 800 × 600 odznak „Aktuální“ široký jen 21 bodů. Výběr označit přímo
u názvu, oddělit jeho plný přístupný popis od viditelného zvýraznění.
Nesázet další odznak za poslední sloupec. V 33 při zvětšení na 125 %
přesunout reset k počtu načtených položek, pokud se do řádku filtrů
nevejde. V 38 odstranit duplicitní popisy za filtry a zajistit pravý
okraj Stopy. Zachovat přístupné názvy, překládat jen známé druhy akcí.

**Šířka obsahu 535 bodů.** Snímky transfer04/49, 51 a 53. V Přehledu
ponechat název stránky v navigaci a zkrátit čtyři místní záložky tak,
aby na této šířce stačil jeden řádek. Plné názvy zachovat pro čtečku.
U posledních požadavků vynechat prázdný sloupec projektu, je-li
u všech řádků neznámý, a zachovat informaci v detailu. U projektů
vyhradit skutečnou šířku českému tlačítku, krátkému názvu složky
a stavu. Na 535 bodech použít jeden řádek s rozlišením rodiče vždy,
když se celé akce a stavy vejdou. Když se nevejdou, přesunout celý
ovladač. Na 696 bodech nesmí tlačítko přesahovat kraj panelu.
V `recent_requests` jsou šířky akcí měřené podle popisků a šířky stavu,
stáří i akcí společné mezi řádky; při chybějících všech kořenech se na
535 bodech zkouší jednořádkové rozložení bez projektového sloupce.

**Nativní průchod transfer05, 14. 12. 2026.** Oddělený Hub a syntetické
projekty, vstup i snímky uvnitř procesu. Snímky jsou v místním adresáři
`desktop/target/journey-native/transfer05`. Srovnáváme stejné rozměry
a jazyk. Počty HTTP záznamů se během obsluhy mění.

| Kontrola | Výsledek |
|---|---|
| Přehled, 800 × 600, české světlé okno, měřítko aplikace 125 % | Před úpravou transfer04/51 jeden celý záznam. Nyní 32 tři celé záznamy, v 36 po posunutí i obě složky se stavem a akcí. V běžném měřítku 39 vše najednou bez posunu. |
| Výběr projektu a aktivita | V 13 zmizel svislý nápis z transfer04/42, aktuální složku označuje pruh u názvu. Při šířce 800 je postup indexování na druhém řádku. V 17 šest čitelných událostí a celý okraj tlačítka Stopa. |
| Historie požadavků | V 22 je reset u počtu místo zvláštního řádku. Na tomto snímku zůstal anglický popisek. Jeho český překlad byl doplněn až po snímku. |
| Přenosy | V 6 přímý vstup z Přehledu bez návštěvy Projektů, dva řádky se společnou hlavičkou, 58 bodů na projekt místo 129. V 45 česká volba alpha/Shared, v 47 odpovídající částečný index, v 51 potvrzení přesné cesty. Escape nevytvořil soubor. Po opětovném otevření jsou v 55 obě složky a správně označený aktuální projekt. |

Okno skončilo s kódem 0. Pomocný proces při úklidu narazil na zámek
prázdného dočasného adresáře. Po uvolnění byl ověřen a odstraněn.

V navazujícím cíleném běhu prošlo 14 kontrol včetně pěti předchozích
selhání kolem zarovnání, výběru a nadpisu. Místní výstup je
`desktop/target/overview-preview/final-directory.log`. Výsledek neplatí
pro celý desktop. Na snímku 55 byly dva české stavy ještě oříznuté.
Pro širokou tabulku se od té doby používají „Čeká“ a „Pozastaveno“,
celý název je v nápovědě. Tuto poslední změnu zbývá vidět v okně.

**Společné záhlaví a předvolby.** Na transfer05/22 se do druhé řady
oddělí Obnovit a Zobrazení, v 43 samotné Zobrazení. V kompaktním režimu
rezervovat místo pro aktuální pohled, nabídku ostatních pohledů a nástroje.
Zkratky jiných pohledů zobrazit jen ve zbývající šířce. Každý skrytý cíl
musí zůstat v nabídce a hledání. Přímé akce aktuálního pohledu zachovat.
V 28 z transfer04 začínají volby motivu a jazyka na různých souřadnicích.
Zarovnat jejich první volby i přepínač spuštění. V izolaci otevřít stejný
profil dvakrát, změnit češtinu a světlý motiv a ověřit, že přetrvaly.
Spuštění po přihlášení ani skutečný profil neměnit.

**Ověřeno v settings01.** První proces s tmavým motivem a angličtinou
(3) přepnut na světlou češtinu (6). Ve snímku 11 zabírá záhlaví
historie při 125 % jediný řádek a reset je česky. Po řádném ukončení
stejnou cestou jako Ukončit desktop se spustil nový proces se stejným
dočasným app.ron. Bez změny předvoleb byl Přehled v češtině a světlý
(settings01b/1). V 9–16 zvolen návrh Hraní, v potvrzení Escape,
po obnovení zůstal skutečný režim Aktivní. Oba procesy skončily kódem 0.
Fyzický návrat z oznamovací oblasti a změna systémového spuštění neověřeny.

Zjištěné nedostatky v tomto průchodu. Nápověda pro výběr v hledání
v 4 a 7 obsahuje čtverečky místo šipek. Použít slova Nahoru a Dolů,
umožnit hledání „režim činnosti“ i „režim aktivity“. V potvrzení 13
neodkazovat na repozitář, režim se týká celého Hubu. Uvést účinek
vybraného režimu a český název místo interního klíče. Zachovat explicitní
potvrzení. Po zrušení odlišit návrh od skutečného režimu.

**Ověřeno v accept06.** V okně 800 × 600 začínají volby motivu, jazyka
a spuštění na stejném místě (3). Ctrl+K a „režim činnosti“ najdou správný
cíl s čitelnou nápovědou (8). Aktivní a navrhované Hraní jsou odlišeny
(11), potvrzení popisuje pozastavení práce i uvolnění modelů (13).
Zrušeno přes Escape bez provedení změny. Výběr exportu ukazuje Čeká
bez ořezu (21). Historie při 125 % má záhlaví na řádku (27).
Statistiky modelů → Enter vede do inventáře (31–33), bez načítání modelu.
Z Diagnostiky s nedostupným poskytovatelem vedlo tlačítko do protokolů
služby (40–42). Filtr desktop_smoke zúžil čtyři řádky na dva (45).
Oba jsou syntetické, nedokládají příčinu nedostupnosti poskytovatele.
V cílené dávce prošlo 59 ze 60 kontrol. Po opravě očekávání aktivního
názvu jako textu prošla i dotčená kontrola samostatně.

**Nativní průchod accept07.** Po integraci prošlo 90 cílených kontrol.
V češtině při 800 × 600 a 125 % mají statistiky období a filtr na jedné
řádce (9). Enter vede na inventář se všemi nástroji záhlaví v řadě (12).
Při 1200 × 760 je vidět devět řádků výběru projektu po 46 bodech (19).
Počty a stáří diagnostiky sdílejí řádek (26). Návrat z archivů do zprávy
a přechod do protokolů fungují (30 a 34). Po Ctrl+F a desktop_smoke
se zobrazené řádky 3 a 4 uložily do JSON (36). Izolovaný proces dostal
pevnou cestu místo systémového dialogu. Kontrola obsahu potvrdila pouze
dvě očekávané zprávy. Opakování (38) odmítlo přepsání souboru, délka
554 bajtů, obsah a čas zápisu zůstaly shodné.

Windows potvrdil viditelné → skryté → viditelné u stejného okna
a stejného procesu (visibility-evidence.json). Po běžném požadavku zavřít
poslal pomocný kód do kanálu tohoto procesu příkaz Open. Filtr i oba
řádky zůstaly zachované (40). Kliknutí na systémovou ikonu ani umístění
v popředí se tím neověřily. Proces skončil kódem 0.

**Zbývající opravy po accept07.** Z odkazu zprávy (26) se otevřela stránka
archivů, ale zůstala vybraná Obnova z 21 (28). Vyžádat výslovně Export
a zavřít výběr indexu při zachování obsahu obou cest. Lokalizovat hlášení
před sestavením věty, v 9 a 12 je anglický název pohledu. V protokolech
při 125 % (43) vyhradit místo pro Obnovit zdroje u voliče. Pokud není
vybraný záznam, nedržet zakázané Kopírovat záznam na vlastní řádce.
U statistik (9) dát popisek období před hodnotu a oddělit jej od filtru.
Ve výsledcích hledání (24) už se shodný název neopakuje. Zarovnat řádky
vlevo s polem, aktivní výsledek odlišit pozadím i při ovládání šipkami,
zachovat celou plochu kliknutí. Zmenšit mezery mezi výsledky, aby okno
800 × 600 ponechalo místo pro popis cíle i při 125 %. Zkontrolovat
posun výsledků a návrat klávesou Escape.

**Průchod models08.** Ponechat poskytovatele vypnutého. V oddělené
vývojové kopii vrátit na čtení inventáře dvě syntetické varianty stejné
rodiny, v paměti pouze menší. Ověřit volbu větší varianty, přechod do
benchmarku a návrat bez spuštění. Údaj o použití se nesmí odvodit
z inventáře. V témže sestavení projít hledání, potvrdit opravený cíl
diagnostiky z Obnovy a zkontrolovat přístup ke katalogu povolených akcí.
Simulovaná data nedokládají reálné načtení ani výkon.

**Závady v models08 před úpravou.** Při 800 × 600 a zvětšení 125 %
má každý model název uprostřed prázdné plochy a tlačítko pod ním
(22, 30, 40). V seznamu instalovaných i načtených použít vlevo jméno
a vpravo Benchmark ve stejném řádku, hodnoty paměti až pod ním.
Zachovat přesný tag, návrat fokusu, dlouhé názvy a stav chybějících dat.
V přípravě benchmarku (32) nenechat varování o inferenci zalomit uvnitř
štítku, upravit šířku výběru operace. Nikdy automaticky nespouštět.
Po sedmi šipkách dolů v hledání Diagnostika (15) je vidět popis cíle,
ale výběr zmizel pod seznamem. Uložit informaci o změně výběru před
spotřebováním události a posunout aktivní položku do výřezu.
V protokolech (69) přesunout přepínače stránek jako celek. Pro krátký
zdroj Hub zmenšit minimální šířku, aby Starší nezůstalo samostatně.
Ve Schválených akcích (60, 62) srovnat popisek a výběr do řádku,
české uživatelské názvy známých operací vyhledávat i původním názvem.
Nepřekládat identitu operace odesílanou serveru. Zachovat potvrzení
a kontrolu povinných parametrů. Neznámé položky zobrazit beze změny.

**Výsledek models08 před zhuštěním seznamu modelů.** Dávka 52 kontrol
prošla. V českém tmavém okně statistiky zobrazily společný řádek období
a filtru, včetně české odpovědi v patičce (20). Pokusy o inferenci
nebyly hlášené. Knihovna zobrazila dva syntetické tagy (22), zdroj
načtených jen fixture-alpha:7b (40). Klik na Benchmark u fixture-alpha:14b
otevřel přesný tag (32). Po zadání Test 42, návratu a návštěvě načtených
modelů zůstal tag i vstup zachovaný (44). Měření se nespouštělo.
Testovací odpovědi se týkaly pouze GET /api/models a /api/models/resident.
Jmenovka rodiny zde rozlišuje i velikosti modelu. Po otevření Obnovy
(51) vedla akce z diagnostiky správně na Export (56). Katalog se načetl
a rozbalil (60, 62), bez spuštění operace. Okno se ukončilo s kódem 0.
Pomocný skript při úklidu hlásil WinError 32. Po ověření prázdného
dočasného adresáře byl odstraněn pouze ten.

**Průchod models08b.** 72 vybraných kontrol prošlo. Sedm šipek dolů
v hledání Diagnostika posunulo seznam na zvýrazněné Priority oprav (14).
Escape vrátil nastavení. Na 800 × 600 při 125 % se do řádku vešlo varování
o inferenci (21) i stránkování protokolů (25). Proces i úklid skončily
kódem 0. Dvě vady byly vidět až v okně. Benchmark v řádcích knihovny
měl výpustku na další řádce (19, 46). Výběr akcí po kliknutí do hledání
zmizel (31–34 a 52–54). Pro opravu rezervovat celou šířku buňky jména
i prostor pro celé tlačítko. Nabídku zavírat při výběru, Escape nebo
kliknutí mimo. Ověřit české i původní hledání bez spuštění operace.

**Průchod models08c.** Popisek a výběr Schválených akcí sdílejí řádek
(18). Po otevření a napsání supervisor je vidět Stav správce příkazů
(21). Klik na pole, Ctrl+A, klienta → Stav klienta (25). Po výběru (27)
chybějící projekt zablokoval spuštění. Anglické pole Agent client přeložit
jen jako známý popisek, pro požadavek na projekt použít název ovladače
Vybrat projekt. Řádky modelů (9 a 12) se již nezalamují, pravý okraj
ale roste o jednu mezeru na položku. Odečíst rezervu uvnitř řádku.

**Návrat na Přehled v models08d.** Obě šířky knihovny mají shodnou osu
tlačítek (8 a 23). Přesný tag přešel do přípravy (10). Katalog ukázal
lokalizované pole i výzvu k výběru projektu (17). Při návratu z katalogu
Přehled zůstal bez počtů a zobrazil načítání současně s nedostupností
(26–39). F5 načetlo tři požadavky a deset projektů (41), stav načteného
modelu a chybějící inference je oddělený (43). Proces i úklid skončily 0.
Při explicitním návratu k neúplnému snímku vyžádat jedno běžné čtení.
Žádné dotazování ve vykreslovací smyčce. Neztratit výběr panelu, nepřepsat
novější čtení, neodvozovat dostupnost ze samotné přítomnosti hodnoty.
Bez čekající operace nesmí chybějící data vypadat jako trvající načítání.
Česká hlášení i počty složek musí zůstat české při nedostupnosti.

**Průchod models08e.** Z 136 kontrol prošlo 134, dvě byly vynechané.
Při návratu z katalogu se bez F5 zobrazily tři požadavky a deset projektů
(10). Již první snímek (2) měl načtená data. Obnovu během startu tedy
ověřil cílený test, nikoli tento nativní průchod. Po něm ještě upraveno
rozlišení chybějících projektů a probíhajícího čtení. Přechod z 422
získal jednu stopu (17). Detail (19, 22) ukázal shodnou akci, skutečnou
chybu a obě zaznamenané zprávy. Okno i úklid skončily kódem 0.

**Úpravy stopy podle 17, 19, 22.** V okně 800 × 600 při 125 % zobrazit
na řádku přednostně ID stopy, akci, výsledek a dobu. Nepotřebné sloupce
ponechat v detailu, zachovat dosah klávesnicí a celý původní široký výběr.
V detailu dát akci a chybu před dlouhé identifikátory. Nenechat Surová
data jako osamocené tlačítko na druhém řádku. Zachovat přepínání, načítání
obsahu na vyžádání i sledování živé stopy. Přeložit Output a Trace detail.
Při přepnutí jazyka zohlednit i starý text odpovědi v patičce (10).
Neměnit uloženou zprávu poskytovatele ani identifikátory.
V první dávce stopy 52 z 53 kontrol prošlo. Z pohledu stop musí zůstat
dostupná kontrola obrázku ve stejném projektu. Ověřit skutečnou navigaci
včetně volby v nabídce, nikoli přímým nastavením cílového pohledu.

**Průchod models08f.** Test nyní v indexu stiskne Ctrl+K, napíše
Vision review, potvrdí Enter a porovná původní cestu projektu. Při
samostatném běhu prošel. V nativním okně návrat z katalogu po změně
jazyka zachoval data a českou patičku (10). Klik na Stopa u 422 vybral
jediný řádek (13). V 800 × 600 při 125 % jsou vidět celé názvy čtyř sloupců,
akce /api/command, Selhalo a 107 ms. Detail (15) ukazuje důvod a všech sedm
záložek v řadě. Ve 1200 × 760 jsou vidět oba české popisky a zaznamenaný
vstup i chybová odpověď 422 (18). Syntetická chyba není chybou instalace.
Okno i úklid skončily 0. Zbývá doladit samostatně zalomené stránkování
událostí v úzkém detailu a zarovnání posledních dvou sloupců indexu.

**11b · Přerušené stažení.** V novém izolovaném běhu nasimulovat jedinou
neúplnou HTTP odpověď na první potvrzený export projektu. Poslat pouze
část skutečného ZIP a spojení zavřít. Neměnit kód zápisu ani výsledkovou
obrazovku. Před opakováním zkontrolovat existenci cíle, případné dočasné
soubory a hlášení v okně. Druhý pokus pouze výslovným potvrzením. Ověřit
ZIP a oba zdrojové soubory v dočasných projektech. Nesimulovat úspěch
ani selhání serverového zápisu. Nedotýkat se jiné instalace.

**transfer09 · Dopad na ovládání.** Při přerušení po 48 z 1 402 bajtů
nezůstal cílový soubor ani rozpracovaný ZIP. Snímek 15 hlásí jen
Incomplete archive a nabízí obnovení stránky. Nahradit tuto obecnou radu
u nedokončeného stahování výzvou ke kontrole cíle a novému potvrzení
exportu. Nevztahovat na import ani na nejistý výsledek zápisu.
Projekt a cíl zůstaly ve formuláři. Po novém potvrzení vznikl na stejné
cestě ZIP s platným CRC. Na snímku 19 však úspěch není hned patrný.
Po dokončení otevřít existující výsledek (21) přímo, jen pro odpovídající
aktuální operaci. Zachovat návrat do formuláře a respektovat mezitím
provedenou navigaci. Nezobrazovat úspěch na základě HTTP kódu samotného.

**transfer09 · Stopy.** Snímek 27 označil dokončenou operaci jako
Unknown state · done. Detail téže stopy (29) správně uvádí Done a čtyři
události bez zbytečného stránkování. Sjednotit známé stavy a popisek Data
v indexu a detailu. Zachovat neznámou hodnotu i její vysvětlení. Vystředit
odznak ve vyhrazeném sloupci a omezit dlouhý text na jeho šířku, celý
stav zpřístupnit po najetí a čtečce. Ověřit více různých stavů pod sebou.

**Přehled · Čekání v seznamu projektů.** Na models08f/10 je údaj Čekání · 8
na samostatném řádku, hned pod Strana 1 ze 2 a celkovým počtem 10.
Jde o známé důvody na zobrazené stránce. Spojit se stránkováním tam,
kde je místo. U jediné stránky připojit ke krátkému souhrnu, pokud se
vejde. Uvést rozsah, zachovat důvody v češtině i angličtině a původní
členění více kořenů. Žádné obnovování vertikálních štítků ze snímku.

**Společná kontrola po transfer09.** V první sadě prošlo 192 ze 194 kontrol.
Jediná stránka projektů přišla o souhrn, který nyní opět zobrazuje
nad položkami. Na více stránkách je souhrn u čísla stránky a počítá se
až po případné změně stránky. U jediné stránky událostí stopy test čekal
odstraněná tlačítka. Teď kontroluje čitelný souhrn, viditelnost obou
náhledů vstupu a nabídku další stránky po změně has_more. Po opravě prošly
obě původní chyby i kontrola změny stránky (3/3). Celá sada se neopakovala.

**transfer09b · Nativní okno s izolovanými daty.** Na snímku 13 po 48
z 1 404 bajtů zůstaly projekt a cesta, nikoli soubor. Dvě samostatná
potvrzení (11 a 15), žádný automatický pokus. Uložený ZIP, jeho velikost
a správný zdroj jsou hned vidět (17). CRC prošlo, bundle.json má dva
file_refs a dvě content_cards. Návrat na formulář po zúžení na 800 bodů
udržel výběr i cestu (20). Oba projekty beze změn, úklid skončil kódem 0.
Při 125 % jsou čas a stav ve správných sloupcích (25), Data otevírá
technický pohled (29). Stopy obou exportů nadále uvádějí Queued i po
obnovení (33), ačkoli druhý ZIP je na disku. Oddělit hlášený stav stopy
od výsledku stahování. Neodvozovat konečný stav serveru ze souboru.

**Dokončení rozložení podle 13, 25 a 33.** Odstranit zbytečnou prázdnou
lištu a výzvu k obnovení v patičce u přerušeného exportu. Ve stopách
zarovnat odznak i svisle na střed řádku, nechat čtyři sloupce i při
šířce obsahu 696 bodů, využít přebytek pro název akce. Zachovat
identifikátory a metadata v detailu a plnou tabulku v širokém okně.

Ve zdroji je po kontrole 33 společná hranice 850 bodů dostupné šířky.
Zbytek šířky dostává akce. Kontrola identifikátorů používá široké okno.
U přerušeného ZIP zmizel prázdný řádek a obecná rada v patičce.
Tyto poslední změny dosud nejsou na snímcích. Při další větší kontrole
porovnat 535, 696 a 932 bodů obsahu, umístění odznaku a úzkou variantu
s dlouhou akcí.

**15. 12. · Výsledek zápisu exportu.** Core upravil `/api/bundle/export`:
stopa se dokončí až po zápisu těla na serveru a nese
`response.server_write_status` (`completed`, `partial`, `interrupted`,
`failed`, `not_attempted` nebo `unknown`) a
`response.client_delivery: unconfirmed`. HTTP 200 zůstává oddělené od stavu
streamu; serverem dokončený zápis nepotvrzuje uložení ZIPu klientem. Core
hlásí pět průchodů cílenou akceptací včetně přerušeného zápisu a následujícího
úspěšného požadavku. Souhrn desktopové stopy nyní doplňuje lokalizovaný stav
zápisu na serveru a doručení klientovi, nepřítomné či neznámé hodnoty skryje
a ponechá HTTP status oddělený. Při kontrole 18/20 se ukázalo, že ani
výběr Overview nezpřístupní údaje ve sbaleném technickém detailu.
Proto jsou teď v `render_trace_summary` před záložkami. Druhý neúspěšný
test předpokládal v událostech stopy pole z Historie měření. Po kontrole
obou zdrojů byla tato chybná projekce i její umělá data odstraněna.
V následné skupině 108/108 prošel render EN/CZ pro HTTP 200 s přerušeným
zápisem a nepotvrzeným doručením i případ bez polí. Nativní okno zbývá.

**Čtení stopy na malé obrazovce (transfer09b/27).** Reprodukce předána
Core. Současně na 800 × 600 při 125 % zabírají ovládací prvky téměř
celou výšku. V desktop/src/trace_workspace.rs a i18n/trace_workspace.rs
upravit běžný detail, zachovat samostatnou čtečku dlouhého obsahu.

1. Zpět, obnovení, odkaz na logy a pozastavení mají přednost. Zkrátit
   popisky v úzkém okně, zachovat plné názvy pro čtečku a při najetí.
   Návrat k nejnovějším nabídnout při zastaveném sledování, ručním
   čtení nebo prohlížení historie. Nezastírat čekání na fokus okna
   stejným slovem jako ruční pozastavení. Nesahat na pravidla čtení.
2. Přesunout sbalené technické údaje ze samostatného řádku do nabídky
   u identity, zachovat RAG metadata, záložky a úplné ID. Nechat jednu
   informaci o počtu při shodě stránky s celkem načtených událostí.
   Přístupný popis zachová oba počty a kurzor. Počet není součet na serveru.
3. V izolaci otevřít aktivní stopu s dlouhým výstupem. Zkontrolovat,
   že první obsah je vidět bez posunu. Přerušit sledování posunem, přidat
   další výstup, ověřit stabilní pozici, vrátit se k nejnovějším a ověřit
   totožnou stopu i obsah. Při ztrátě fokusu doložit skutečný stav okna.
4. V indexu i detailu použít pro známé akce stejný název jako v přehledu
   požadavků. Například místo /api/bundle/export zobrazit Export projektu.
   Do views/i18n/requests.rs přidat obě přesné cesty exportu a importu
   projektů. Využít views::known_request_action_label. Původní akci
   zachovat v detailu, přístupném popisu a při najetí. Nezměnit filtr,
   řazení, výběr ani identitu stopy. Neznámé akce nezaměňovat za známé.
5. Index bez filtru konkrétního požadavku má nyní dva pevné řádky
   (transfer09b/25). Ve views/requests.rs seskupit tři stavy a Filtry,
   Nástroje stopy a Nastavení telemetrie do jedné zalamovací lišty.
   Zalamovat po celých ovladačích. Filtr ID s možností zrušení držet
   viditelný výhradně při nastaveném ID. Zachovat akce, klávesnici,
   reset offsetu, vybraný stav a načtení právě jednou. Při 800 × 600
   a 125 % mají zůstat viditelné alespoň tři celé řádky bez posunu.

**trace10 · Nativní průchod.** V okně 800 × 600 při 125 % jsou vidět tři
celé řádky indexu a nabídky v jedné řadě (6). Filtr Běží vybral přesnou
stopu f2349077…c10856bd (8). V detailu (10, 13) je vidět nadpis Výstup,
ale žádný text. Při 1200 × 760 ruční posun vypnul sledování na řádcích
101–115 (19). Po přidání 80 syntetických řádků přes úložiště Hubu zůstala
pozice stejná (20). Nejnovější ukázalo 206–220 a třetí událost na stejné
stopě (22). Návrat zachoval filtr a přesné ID v obou šířkách (24, 26).
Okno nedostalo fokus ani po požadavku na aktivaci. Ruční načtení je
ověřené, automatický interval aktivního okna nikoli. Neběžel model.

**Úpravy po 10 a 13.** U krátkého okna s vybranou stopou spojit Data
s akcemi detailu a vynechat samostatný obecný titulek Stopy požadavků.
V indexu, surových datech, rozšířených nástrojích nebo při chybě nesmí
zmizet jediná dostupná akce. Místo současného ID a dalšího řádku pro
Podrobnosti použít jedno menu se zkráceným ID, celým ID v přístupném
popisu a všemi technickými údaji. U krátkého okna připojit údaj
8 192 / 10 779 znaků k tlačítku Kopírovat v záhlaví výstupu. Popis
zdroje dřívějšího textu ponechat v nápovědě a přístupném popisu.
Ověřit, že krátké okno ukáže alespoň dva řádky textu bez posunu
a ruční posun nezmění viditelný výřez při příchodu události.
U dlouhého živého výstupu musí být v malém okně vidět i poslední řádek.
Omezit výšku vnitřní čtečky podle stabilní výšky okna, aby konec
nevyžadoval posun druhého posuvníku. Výška nesmí záviset na pohybu
vnějšího posuvu. Krátké hodnoty a čtečka uloženého obsahu beze změny.

**trace10b · Výsledek a opravy.** 54 cílených kontrol prošlo. Při 125 %
je vidět řádek 140 (9), menu ID má celou identitu i původní trasu (11).
Po návratu k nejnovějším je vidět 220 (21), ale poslední zalomené slovo
je pod okrajem. Zkrácení ID má pracovat s ui.available_width() po odečtu
navigace. Použitá šířka okna 640 bodů místo dostupných 535 způsobila
zalomení nabídky a skok při pozastavení. Zajistit stabilní polohu.
Ve snímcích 14 a 16 se Escape ztrácí v globálním zpracování window.rs.
Otevřené místní menu dostane Escape dřív než okno pod ním. Ověřit i Data
a zachovat zrušení potvrzení a návrat do seznamu. Nápovědu při posunu
sjednotit s viditelným názvem tlačítka Latest, odstranit dvojici Tools
pro ovládání stopy a pro záznamy volání nástrojů.

**Návrat z nastavení.** V trace10b byly snímky 18 a 19 po přidání
události pixelově shodné. Po změně jazyka na češtinu a návratu přes
Ctrl+K do Stop požadavků zůstal v patičce anglický text Detailu stopy
(31). V main.rs při obnově použít původní označení známé odpovědi
Detail stopy v indexu, zachovat doslovné cizí chyby. Po návratu se
zobrazila jen poslední událost ze tří, neboť uložená odpověď byla
přírůstková. Neoznačovat ji za úplnou historii. Umožnit otevření první
strany i po návratu k takovému záznamu. V české liště indexu (35)
zůstaly Nástroje stopy samostatně. V úzkém okně zobrazit Telemetrie
a Možnosti s plnými přístupnými názvy. Zkontrolovat ovládání myší
i klávesnicí a pravdivost počtu událostí.

**trace10c · Nativní ověření.** 800 × 600 při 125 %, tmavý motiv, angličtina.
Na 8 vidět celý konec 140. Menu ID ukázalo celou identitu (10), Escape
ho zavřel a vrátil fokus tlačítku (12). Po přidání 80 řádků, ručním
načtení a návratu přes české světlé nastavení je vidět celá 220, česká
patička a Načteno 1 · uchováno 3 (23). První stránka načetla 3 události
(25). Návrat zachoval Běží a česká lišta je v jedné řadě (27).
Automatická dávka 56/57, neprošel příklad prázdné poslední stránky,
který předem obsahoval jednu událost. Při opravě příkladu začít bez
předchozí paměti stopy a respektovat skutečný kurzor 3.

**Historie požadavků po trace10c.** Ctrl+F, třikrát Shift+Tab, Enter
otevřelo nabídku (38 a 57). Tab a Enter vybraly rezervaci GPU (2 z 11,
47) a příkaz (3 ze 14, 62). Po resetu zůstal globální rozsah. Ověřit
ještě neprázdný projekt. V úzkém výpisu (31) jsou jen dvě celé položky.

1. V desktop/src/window.rs u narrow_request_history při 500–639 bodech
   obsahu použít jeden řádek s názvem akce, výsledkem včetně HTTP,
   stářím, trváním a přímou Stopou. Rezervovat místo pro ovladače,
   zarovnat sloupce a zkrátit jen název s plným popisem. Přesné ID
   zachovat v přístupných názvech, nápovědě a detailu. Zdroj, model
   a projekt zpřístupnit v detailu a v nápovědě akce. Rozlišit totožné
   akce přes ID v nápovědě a přesnou navigaci. Pod 500 zachovat stávající
   dva řádky, při 640 a výše neměnit tabulku. Ověřit tři viditelné
   záznamy, přesnou druhou stopu a návrat do filtrovaného seznamu.
2. Ve views/requests.rs při potvrzení volby akce klávesnicí zavřít
   nabídku hned. Dnes zůstává přes výsledky až do Escape (45). Neměnit
   ostatní filtry, znovu nenačítat data kvůli místnímu výběru. Zachovat
   rozsah stránky a dosažitelnost všech voleb. V i18n/requests.rs
   rozpoznat přesně /api/desktop/resources jako Vytížení Hubu místo
   opakovaného Jiná akce. Funkce resource_snapshot měří procesy Hubu.
   U modelů zkrátit Požadavek na modely v paměti na Modely v paměti.
   Nezobrazovat libovolné interní cesty.

**requests11 · Kontrola.** V dávce 49/51 prošla i opravená obnova
prázdné stránky. Po úpravě mezer a vrácení zdroje do přístupného popisu
prošly obě zbývající kontroly. V českém okně 800 × 600, 125 % je vidět
trojice příkazů (19). Enter zavřel výběr. Stopa prostředního odpovídá
celému ID syntetické chyby 422 (21, 23). Zpět zachovalo 3 z 9 (25).
Na 19 se ale aktivní filtry roztrhly mezi řádky, šířka názvu roste
od prvního řádku a pravý okraj poslední akce se ořezává. Ve window.rs
počítat šířku jen jednou před smyčkou, s rezervou pro skutečnou šířku
odznaku a české akce. Vyžadovat stejné vodorovné hranice i ve třetím
řádku. Počet aktivních filtrů přesunout v úzkém okně k resetu.
Ve views/requests.rs při aktivním ID vykreslit rozsah, krátké ID a jeho
zrušení na jednom samostatném řádku pod ovladači, aby ID nekolidovalo
s podtržením záložek (21). Vždy zachovat dostupné úplné ID.

**transfer11c · Ověření oprav.** Převzetí už připravené odpovědi do
výběru projektu bylo součástí načítání na pozadí jen pro aktivní okno.
Otevřený dialog nyní přebírá čerstvý seznam i bez zaměření okna.
Automatické čtení na pozadí zůstalo omezené. Prošlo 18 cílených kontrol
výběru, historie a formátu trvání včetně 16281,8 ms. Vykreslení dlouhé
hodnoty v sekundách v posledním nativním okně nemělo odpovídající vzorek.

V izolovaném českém okně 800 × 600 při 125 % se z Historie bez předchozí
návštěvy Projektů otevřel výběr (11, 14). Po volbě alpha/Shared zůstal
otevřený seznam požadavků (16). Výběr příkazu klávesnicí ukázal 3 z 11,
rozsah všech projektů a jeden aktivní filtr (26). Reset vrátil 11 řádků
a zachoval alpha/Shared a scope 1 (28). Projekty při 100 % (31) drží
pozastavených 85 % i akce na jednom řádku. Přehled na 800 × 600 a po
změně na 1200 × 760 (37, 39) ukázal všechny tři požadavky a obě složky
bez posouvání. Na 125 % se čítač čekání přesunul vcelku pod souhrn
a oba projekty byly dostupné hlavním posunem (43). Proces skončil s 0.
Šlo o vývojářský průchod s událostmi uvnitř okna a izolovanými daty.

**requests11b · Výsledek společné kontroly.** V první dávce prošlo 202
kontrol, tři selhaly a dvě byly přeskočeny. Po opravě stavu chybějící
složky a porovnání středů tlačítek s textem prošly všechny tři zbývající.
Ve vývojovém okně 800 × 600, 125 % (19) drží tři řádky stejnou pravou
hranu, počet filtrů se netrhá. Stopa prostředního příkazu přenesla
celé ID chyby 422 (21), návrat ponechal 3 z 8. Při prvním otevření
výběru se nenačetl registr (24, 31), ačkoliv Projekty (36) načetly deset
složek. Prověřit přijetí výsledku v neaktivním okně. Po načtení
registru (44, 50, 55) jde přímo z Historie změnit alpha/Shared na
beta/Shared. Selhání ukáže 1 z 22 (58), reset ponechá beta/Shared,
scope 2 (60). V novém průchodu ověřit i měřený stav ze vzorku transfer.

**První výběr mimo Projekty.** Ověřit přenos hotových dat do dialogu i bez
zaměření okna. Hlídání změn a automatické načítání na pozadí ponechat
vázané na aktivní okno. Snímky 41 a 52 navíc ukazují opakovaný dvouřádkový
popisek registrovaného projektu vedle výběru. Stačí jeho přístupný název.

**Další úpravy podle 9 a 58.** Delší časy se nevejdou do sloupce a zmizí
jednotka. Zobrazit krátkou hodnotu se sekundami, zachovat přesné ms.
V Historii nesmí zvolený pracovní projekt vyvolávat dojem filtru všech
událostí. Ověřit dotaz a skutečné filtrování, označit rozsah vedle počtu.
Nezvětšit počet řádků ani neschovat aktivní projekt.

**Stejnojmenné složky v horní liště.** Po výběru z Historie je snapshot
požadavků bez seznamu projektů. Pro rozlišení alpha/Shared a beta/Shared
využít již načtenou registraci z výběru před změnou kontextu. Názvem
nikdy neurčovat skutečný cíl. Změnu popisku provést až při přijetí změny.

**Výběr projektu z Historie (requests11/28).** Při studeném otevření
Vybrat projekt nabízí dialog jen další navigaci do Projektů. Uživatel
musel opustit historii, najít Shared, zvolit alpha a znovu otevřít historii.
Výběr klávesnicí a reset pak zachovaly přesnou alpha/Shared i scope 1
(47, 49). Zkrátit cestu v shell.rs pomocí request_projects_inventory,
které už běží mimo vykreslování. Při otevření výběru registrovaného
projektu bez použitelného seznamu vyžádat jeden přehled, pokud je Hub
online. Zobrazit načítání. Nenutit uživatele přejít do jiné sekce.
Nevytvářet požadavek při každém snímku, při otevření výběru složky
ani při čerstvé mezipaměti. Chybnou odpověď nezaměňovat za prázdný
seznam. Při nedostupnosti zachovat přístup k Projektům. Žádné automatické
přepnutí, otevření nebo přidání složky. Ověřit zúžení na Shared a dvě
odlišené cesty, Escape bez ztráty filtru a výslovný výběr přesné kopie.

**Plochu nad tabulkou využít pro výsledky.** Po zhuštění
řádků zbývají čtyři samostatné lišty u Aktivity a oddělené vyhledávání
v Historii (accept04/11 a 18). Zachovat stejné zdroje, rozsah i návrat
k výběru. Na šířce 1200 a 800 porovnat polohu první položky, změnu
filtru a reset, čitelnost poslední akce a klávesový fokus.

| Pohled | Široké okno | Úzké okno a stav po rozbalení |
|---|---|---|
| Aktivita | Sledování, stav a přepínač stavu služby na jednom řádku. Závažnost, období, zdroj a typ, reset na druhém. | Přepínače se zalomí celé, podrobnosti služby a doplňující filtry se otevřou pod příslušnou lištou. Upozornění na mezeru zachovat. |
| Historie | První řádek obsahuje stav, akci, čas a reset. Na druhém hledání, další filtry a řazení. Počet a rozsah stránky patří k výsledkům. | Zkrátit názvy vedlejších voleb, zachovat přístupné popisky. Na malém prostoru zalomit celé ovladače. Hledání má jedno pole, neztrácí fokus ani shody po návratu. |
| Stopy | Krátké lokalizované stavy, trvání a čas. Celá identita v detailu. | Ve výsledcích se nemá objevit anglické „failed“ ani dvojitá výpustka uvnitř zkráceného ID. Neznámé stavy nezaměňovat za úspěch. |

**Průchod accept05, 14. 12. 2026.** Nativní okno s izolovaným Hubem,
vstupy a snímky uvnitř procesu. Snímky jsou v místním adresáři
`desktop/target/journey-native/accept05`. Služba dostává další požadavky
z okna, proto srovnáváme výšku řádků a rozsah každého právě otevřeného výběru.

| Postup | Výsledek |
|---|---|
| Přehled → Pomalé → Žebříčky, poté zpět a totéž pro chybující | Všechny projekty od vynulování. Z 442 položek dvě pomalé, obě v seznamu a obou žebříčcích. Chybující jen /api/command, ve všech třech výstupech 3 volání a 66,7 % úspěšnost (3–13). |
| Aktivita | Snímek 17 v 1200 × 760 má hlavičku tabulky na y=300 místo 380. Stav služby a filtry šly otevřít i zavřít. |
| Historie → Ctrl+F → /api/command → druhá Stopa → detail → Alt+← | 3 z 18, druhý požadavek s HTTP 422 a původním vstupem, výstupem a důvodem chyby. Po návratu zůstal dotaz i stejné tři položky při zvětšení egui na 125 % (29–36). Jde o změnu měřítka aplikace, nikoli změnu DPI ve Windows. |
| Čeština, světlý motiv, 800 × 600 | Návrat z nastavení uchoval filtr. Na snímku 46 je „Selhalo“ a zkrácené ID bez zdvojených výpustek. Chybí jednotka trvání. Reset jedním kliknutím vrátil 27 záznamů, pět celých řádků v okně (49). |

**Nálezy v accept05.** Na snímku 17 se místo obou šipek zobrazil
prázdný čtvereček. Použít označený přepínač se stavem výběru bez
závislosti na dostupnosti znaku. Na snímku 20 je pod stavem služby
celý seznam 11 projektů, technické logické hodnoty a zdvojená procenta.
Ponechat krátkou odpověď o běhu a frontě. Statistiky a seznam projektů
rozbalovat samostatně, každou hodnotu průběhu zobrazit jednou.
Na snímcích 7 a 13 jsou žebříčky uprostřed dvou sloupců bez zarovnání.
Využít šířku řádku pro název a číselné údaje. V úzkém okně skupiny
pod sebou. Zachovat hodnoty p50, p95, p99, počty volání a úspěšnost.

**Menší šířky.** Při 696 bodech obsahu (accept05/55) má Aktivita
stále dvouřádkové karty po 78 bodech. Od 650 bodů dát přednost
zarovnaným sloupcům, zkrátit texty s plnou hodnotou v detailu a zachovat
čitelný výsledek, čas a Stopu. Pod 650 body nechat dvě řádky s menší
mezerou. Při zvětšení na 125 % v okně 800 × 600 (accept05/51) skončilo
„Období“ na konci předchozího řádku. Zde odstranit opakované popisy
u rozevíracích polí, ponechat přístupné názvy a krátké vybrané hodnoty.
Udržet stav i čas vedle příslušného filtru a omezit mezery mezi záznamy.

**Znalosti, první spuštění.** U dvou kořenů Shared otevřít beta, zkusit načíst
katalog před inicializací a nabídnout přímý přechod do existujícího formuláře.
Chybu souboru schovat do detailu, nezaměnit selhání spojení za prázdný katalog.
Po úspěšném založení odstranit starou chybu pouze pro stejný kořen. Zachovat
kontrolu identity, náhled a potvrzení zápisu. Ověřit vytvoření, hledání,
úpravu a opětovné načtení téhož záznamu.

**Kdy ověřovat.** Adam chce testy až po velkých úpravách. Při práci
na dílčích změnách nespouštět průběžné buildy, testy ani okna. Autoři
předají své části společně. Po dokončení většího celku provede hlavní
agent jednu společnou kontrolu dotčených cest. Drobné opravy zahrnout do
dalšího většího celku. Při neúspěchu zapsat, kam se průchod dostal,
a neopakovat kvůli němu už doložené, nezměněné scénáře.

### Kompaktní pracovní seznamy

Na snímku 1200 × 760 zůstalo
pro každý seznam asi 460 bodů. Hranice pro jednořádkové ovládání je 520,
takže širší okno přidalo řádky. Následující změny posuzovat podle výšky
skutečného záznamu, zarovnání a počtu viditelných výsledků.

| Pohled | Změna | Viditelné bez rozbalení |
|---|---|---|
| Requests (Home) | Vlastní záložka oddělená od projektového seznamu; nejvýše tři nejnovější záznamy. **View all requests** vede do plné historie. | Lidský název akce, výsledek, stáří a **Trace** v jednom řádku; **Details** odhalí projektovou cestu a zaznamenanou akci. |
| Projects (Home) | Vlastní záložka oddělená od požadavků; skupinové počty, stav a stránkovaný seznam registrovaných kořenů. **Browse projects** vede do plné inventury. | Název, odlišující cesta, stav a **Open project** v jednom řádku. |
| Příkazy | Přesunout Podrobnosti do stejné řádky. Na menší šířce nechat složku a limit v detailu. | Název, stav, kód, čas a detail. |
| Úlohy na pozadí | Sloučit lišty filtrů a stránkování. Seskupit metadata, malé měřítko průběhu a akce. | Stav, činnost, průběh, aktualizace a otevření. |
| Pracovní stromy | Cesta a větev v jednom řádku se stavem. | Rozlišující cesta, větev, stav, zámek, dostupný commit. |
| Projekt | Zrušit vysoké karty se třemi variantami stejného sdělení a opakované odkazy. | Jednoznačné přímé cíle, stav a hodnoty. |
| Historie požadavků | Při 1200 × 760 začíná první záznam na y = 419. Sjednotit krátké běžné filtry do první řady a hledání s přepínači podrobnějších filtrů a řazení do druhé. Přesný čas v detailu, dobu v seznamu zaokrouhlit. | Výsledek, akce, doba, čas, rozlišující identita a stopa. |
| Vyhledání stopy | Po volbě Stopa je 1 shoda a 0 viditelných výsledků. Odstranit nesouvisející Vision review, redundantní lokální filtr a zdvojené popisky. Volitelné nástroje mimo běžnou cestu. | Rozsah, zvolený požadavek a nalezená stopa nad ohybem okna. |
| Projekty | V běžném okně má řádek 91 bodů, známý stav čekání se opakuje. Sjednotit stav s důvodem, uvést odlišující část cesty vedle jména. | Jméno, kopie, stav, otevření projektu, znalosti a další možnosti. |
| Aktivita | Při šířce obsahu 932 bodů se vykresluje mobilní řádek o výšce 78 bodů. Vrátit tabulku, krátké hlavičky, sloučit filtry. | Čas, původce, činnost, výsledek, doba, stopa. Rozlišit zapnuté sledování pozastavené na pozadí od ručního vypnutí. |

Cíl je 32–40 bodů na běžný záznam. Druhý řádek použít při nedostatku
místa nebo skutečném varování. Texty dokládající chybu, neznámou hodnotu
a nevratnou akci neskrývat. Zachovat přístupné ovládání, klávesnici,
odlišení shodných názvů, češtinu a angličtinu. Ověřit po celé úpravě
na stejných datech při 800 × 600 a 1200 × 760.

**Výchozí měření před zhuštěním, 14. 12.** Pracovní strom 5d887e8f,
izolovaný Hub a nativní okno eframe 1200 × 760, měřítko 1. Syntetické vstupy
posílá testovací kopie oknu zevnitř. Snímky vlastního okna v lokálním
`desktop/target/journey-native/accept01` nejsou součástí vydání.

| Průchod | Výsledek před úpravou |
|---|---|
| Adresář (7), historie (9–19) | Požadavek 108 bodů, projekt 131. Ze 12 požadavků zůstala po volbě chyb jedna 422. Výsledek ve stopách až po posunu. Detail se třemi událostmi a návrat ke stejnému filtru fungovaly. |
| Aktivita (24–28) | Čtyři viditelné události. Rozsah 165–214, starší 115–164 a po obnovení sledování 215–222. |
| Projekty a znalosti (31–93) | Pět viditelných projektů. Filtr Shared našel dva. Otevřen beta/Shared, potvrzena inicializace. Stará chyba zmizela až po obnově. Založení Beta overview, vyhledání, úprava se zobrazením minulého textu, potvrzení a nový dotaz vrátily tentýž záznam s doplněným textem. |

Ověřeno proti dočasnému backendu. Fyzickou klávesnici, fokus operačního
systému ani chování nainstalované verze tento průchod nepokrývá.

**První průchod po změně, accept02.** V témže režimu měl řádek požadavku
v anglickém přehledu 46 bodů, v českém při 800 × 600 stále 82. V samostatném
seznamu projektů bylo v okně 1200 × 760 vidět devět položek místo pěti.
Při zúžení na 800 se obě cesty Shared zkrátily stejně. Stopa se zobrazila
hned, ale zmizelo ovládání filtrů. Aktivita využila jen 517 z 932 bodů.
Tyto varianty neprošly vizuální kontrolou. V češtině šlo z chybějícího
katalogu přímo otevřít inicializaci beta/Shared bez zápisu (38–44).
Společná kontrola 429/435. Při opravách ověřit kromě šesti selhání
také otevření filtrů a rozlišení kořenů v českém okně.

**Po opravách, 14. 12., accept03 a accept04.** Stejná izolace, čerstvé
syntetické projekty a požadavky v každém běhu. Počty provozních záznamů
se mění s tím, co si okno mezitím načte.

| Obrazovka | Pozorování v běžícím okně |
|---|---|
| Projekty | accept03/14 má 10 celých řádků místo 5. Při 800 × 600 je u Shared vidět alpha i beta v angličtině i češtině (18, 22). |
| Projekty a požadavky | accept04/3 při 1200 × 760 zobrazuje tři požadavky a šest celých projektů. Rozteč obou seznamů 42 bodů oproti 108 a 131, tedy o dva body nad návrhem. V češtině 800 × 600 zůstaly Stopa i Podrobnosti na stejném řádku (16). |
| Aktivita | accept04/11 využívá šířku tabulky. Sedm čitelných událostí, poslední v dolním přechodu, rozteč 43 bodů. Nad tabulkou je ještě prostor pro zjednodušení filtrů. |
| Historie a stopy | accept04/5 a 7 zobrazují odpovídající stopu i filtry. Při 800 × 600 v češtině viditelný stav 200 i 422, agent, krátké ID a Stopa. Selhání vybralo 1 z 15. Po sbalení dříve otevřených filtrů šlo otevřít detail s důvodem chyby a třemi událostmi. Alt+← obnovil stejný výběr (18–28). |

Po první sadě oprav prošlo 59 z 66 kontrol, po další 13 ze 14.
Poslední výběr pro Přehled, Aktivitu, historii a stopy prošel 13/13.
Všechny původní neúspěchy mají následnou úspěšnou kontrolu. Celá sada
435 kontrol se znovu nespouštěla. Změna popisku na „Zrušit filtr ID“
následovala po snímcích a zatím má pouze kontrolu zdroje. Přetrvávají
zkrácené dlouhé názvy a některé anglické technické hodnoty v českém
seznamu stop. Nezávislé uživatelské ověření a ověření vydání zůstávají otevřené.

**Předchozí stav · 14. 12. 2026.** Společný běh osmi oblastí na pracovním
masteru `5d887e8f` skončil 283/286. Alt+← ze stopy na druhý požadavek
Přehledu prošlo po vyřešení dialogu chybějící instalace v testovacích
datech. Zrušení přechodu na jiný registrovaný projekt zachovalo koncept,
kořen i cíl ZIP. Následný běh po úpravě navigace, odezvy p95 a čtení
statického textu stavu příkazu prošel 83/83 včetně všech tří selhání.
Další krok je projít skutečné okno s izolovanou službou a ověřit návrat
klávesnicí, volbu druhé složky se stejným názvem a obnovení uložených dat.

**Vizuální kontrola.** Izolované náhledy se syntetickými daty včetně
navigace a stavové lišty ukázaly šest pohledů v češtině při 800 × 600
a angličtině při 1200 × 760. Přehled v úzkém okně zobrazí dva řádky
požadavků před posunem, ve větším všechny tři. Stavy složek už se nelámou
po písmenech. Na 800 × 600 je vidět celý cíl ZIP i tlačítko vytvoření
úlohy. První výsledek úloh na pozadí se posunul z y = 368 na y = 328
a pod ním je vidět stav a akce dalšího záznamu. Pracovní stromy odlišují
obě složky se stejným názvem. V široké tabulce příkazů začínají stavy
v jednom sloupci i při různých délkách názvů. Navigace při těchto snímcích
měla 248 bodů. Jde o vývojové náhledy jednotlivých pohledů s lištami,
bez připojení ke službě, uživatelských dat nebo vstupů do jiných oken.

**Přehled vybraného projektu.** Po rozšíření navigace skončila hodnota
p95 pod prvním oknem. Nová šířka lišty je 220 bodů. Pro jediné měření
se zobrazí tři popsané hodnoty, stáří a období. U série zůstaly průběhy
i mezery měření. Při 1200 × 760 prošla kontrola viditelnosti nástrojů
projektu a aktuální odezvy podle hranic okna. Snímek však odhalil ořez
už na y = 693. Po odebrání podnadpisu, druhé akce otevření úloh a pěti
prázdných polí při chybějícím snímku je na novém náhledu 17 ms čitelných
na y = 382. Částečné odpovědi zůstávají ve společném přehledu práce.
Čas v syntetickém příkladu je jedna sekunda od začátku epochy. Nová
kontrola ořezu textu je připravena pro příští společný běh.

**Průchod s dočasnou službou.** Když host odmítne popředí, předat události
jen vlastnímu oknu prostřednictvím vstupu eframe v ignorované testovací
kopii. Použít celé produkční vykreslení, skutečný adaptér a dočasný profil.
Po prvním čtení otevřít projekty, odlišit obě shodně pojmenované složky,
ověřit přesný výběr. V požadavcích projít filtr a reset, v aktivitě starší
stránku. Uložit snímky přímo z okna. Oddělit tento průchod od fyzických
kláves, chování popředí, traye a nezávislého uživatelského hodnocení.

| Krok | Co je obtížně čitelné | Cílové uspořádání a kontrola |
|---|---|---|
| 03 | Úlohy na pozadí mají několik řádků časů a příznaků | Akce a stav, společný řádek časů, skutečný průběh a dostupné akce. Rozlišit čekání na zrušení od zrušené úlohy. |
| 05 | Editor třikrát uvádí volitelný krok a nutí opisovat technické předpony | Jedno rozbalení s rozsahem a rizikem. Nové kritérium nabídnout podle typu, zachovat ruční vstup po řádcích i pravidla revizí. Po přechodu mezi projekty zkontrolovat rozepsaný text i stav rozbalení. |
| 05 | Dlouhé cesty vytlačují vlastníka a stav | Oddělit cestu od stavu a výběru. U dvou kopií ověřit přesnou cestu, větev a zámek. |
| 07 | Úzký řádek příkazu míchá název, stav, kód a čas | Název a výsledek mají přednost. Zachovat návratový kód 0, neznámou hodnotu a dostupný detail. |
| 11 | Výběr zdroje exportu směšuje cestu, stav, počty a tlačítko | Oddělit identitu složky, popsané počty a výběr. Výběr musí zachovat cíl ZIP a načíst údaje přesné složky. |

### Dřívější ověření před posledními úpravami

Všech 11 částí má návrh. Dne 14. 12. 2026 před změnami v úvodu prošlo
1 086 testů desktopu, 2 se přeskočily. Debug build a kontrola 130 souborů
Markdown uspěly. Běh pokryl návrat ze stopy, konflikt revize, katalog
schválených akcí a přepnutí ze Znalostí do souborů indexu. Pozdější
sbalení obnovy výchozích nastavení čeká na společný běh.

V novějším izolovaném okně šlo přečíst ovládací prvky přes UI Automation.
Host odmítl předat popředí (`SetForegroundWindow=False`), CUA nemělo
přístup ke kurzoru a `PrintWindow` vrátil černou plochu. Proces je ukončený.
**Nové okno 15. 12.** Ve verzi `7aaad983` bylo po výběru endpointu
možné ztratit focus. Další Tab začal v navigaci a tři Tab a Enter
v úzkém okně vyvolaly Zpět. Oprava vrací focus výběru akce, HTTP stavu
i období po potvrzení volby. Postup v EN při 125 % v obou velikostech
800 × 600 a 1200 × 760 začíná na Failures. Tab a Enter otevřou seznam,
dvakrát Tab a Enter vyberou Command request. Z devíti záznamů zůstane
jeden s HTTP 422 a 318 ms. Další tři Tab vedou přes stav a období na
Reset filters. Enter obnoví všech devět záznamů bez posunu nebo návratu
na jinou stránku.

**Souhrnná kontrola po větším bloku (14. 12. 2026).** Po předání
souběžných změn pro navigaci, Přehled, Requests, Knowledge, Diagnostiku,
Modely, Projekty, Nastavení, Úkoly, logy a přenosy prošlo všech
**584/584 cílených testů**. Oprava respektuje egui 0.37: první snímek
nového modálního Area je pouze měřicí a dialog se ověřuje v následujícím
viditelném snímku. Při navigaci z detailu požadavku do trace nebo logů se
v cache ponechá seznam požadavků bez starého detailu, takže návrat může
zaměřit přesný řádek místo okamžitého návratu do detailu. Kompaktní health,
Knowledge, model library, Home, Requests kliky i návrat fokusu teď
procházejí. Build `cargo build --manifest-path desktop/Cargo.toml --offline
--locked --quiet` uspěl. Izolovaný nativní smoke potvrdil viditelné okno,
odpověď odděleného Hubu, první čtení Přehledu, jeden obnovený požadavek F5
i to, že Hub zůstane dostupný po ukončení desktop procesu. První okno se
otevřelo za 0,49 s a adaptér byl připraven za 0,78 s.

Vázaný Windows driver pořídil snímky Přehledu a Projects v logických
rozměrech 800 × 600 a 1200 × 760; 125% DPI je změnilo na fyzických
1000 × 750 a 1500 × 950. Viditelné jsou zalomené sekce navigace a hlavní
scroll na kompaktním Přehledu, přehledné vyhledávání a samostatné řádky
projektů. Akce Browse projects otevřela izolovaný seznam projektů.
Ostatní karty a sekce zatím nejsou vizuálně ověřené: CUA v této relaci
neposkytlo nativní API (`getApp`/`listApps` nejsou dostupné) a host odmítl
převzít popředí cílového okna. Kliknutí přes fallback bez popředí stav
nepřepnulo; další klávesový vstup ani převzetí cizího okna jsem neprováděl.
Ostatní sekce proto zůstávají otevřeným krokem vizuálního přijetí.
Instalace a skutečná uživatelská data zůstaly nedotčené.

**Předání 06c.** Paměť agentů má režimy Hledat, Přidat a Spravovat.
Koncepty chrání přechod projektu i zavření. Rozsah repozitáře vrací
v `scope_id` ID projektu z manifestu, které se nemusí rovnat cestě.
Předání a převzetí úkolu i porovnání a dopad změn mají oddělené formuláře.
Následné společné sestavení po 06c prošlo. Cílené testovací sestavení
zastavily tři chyby. Opravené jsou neplatná cesta testu Requests,
chybějící pole ve fixture navigace a životnost AccessKit výstupu draftu.
Testovací binárka se zkompilovala. Z 580 cílených testů prošlo 533,
47 selhalo v obrazovkách Home, navigace, Knowledge, modelů, projektů,
Requests, Settings, logů, stop, aktivity a konceptů. Tři chyby před
spuštěním testů i dva chybná assertions v konceptu jsou opravené.
Další opravy seskupuji před novým testovacím během.

Nativní okno se otevřelo a snímky Přehledu na 1200×760 a 800×600
ukazují nové rozložení. Hledání v postranním panelu už má kratší
viditelný popisek. Druhý výběr projektu z Přehledu odstraněn, čeká na
ověření. Starší průchod neprokázal přepnutí karet ani obsah většiny
obrazovek. Další GUI průchod proto ověří viditelný cíl po každém vstupu
a použije pohledy, které data skutečně obsahují.

**Jak poznat správný návrat.** Po změně pořadí musí být vidět původní
řádek. U projektů se musí shodovat kořen i původní akce. U požadavků
rozhoduje ID požadavku, u znalostí druh, ID a revize. Při chybějící nebo
nejednoznačné shodě ponechat výběr na uživateli. Při načítání počkat na
data. Pokud už uživatel píše do filtru, ponechat mu kurzor v poli.

**Navigace a návraty.** Při společném sestavení po změně sedmi sekcí,
Přehledu a návratu do výsledků kompilátor ohlásil E0599 ve
`window.rs`. Čtení jednorázového příznaku nyní používá `remove_temp`.
Oprava zatím bez ověření. Testy a okno se v tomto běhu nespustily.

### 06c – Jeden účel na obrazovku ve Znalostech

| Cíl | Výchozí obsah a pořadí | Další krok |
| --- | --- | --- |
| Paměť agentů | Rozsah, případně jeho přesná identita, dotaz, Hledat, výsledky. Přesný klíč, stav a limit ve filtrech s počtem aktivních voleb. | Přidat záznam otevře druh, klíč, obsah a potvrzovaný zápis. Pro repozitář nabídnout cestu do Znalostí. |
| Správa záznamu | Explicitní volba správy ukáže rozsah a vybrané ID s možností načtení. Žádné automatické volání. | Karanténa vyžaduje důvod, mazání samostatné potvrzení. Změna rozsahu zneplatní staré ID i důvod. Zakázané akce mají vysvětlení. |
| Předání úkolu | Vedle sebe volby Předat a Převzít. Vždy vykreslit jen zvolený postup. Předat začíná hledáním úkolu, Převzít seznamem předání. | Náhled před zápisem, přesné ID a revize. Posouzení připravenosti na vyžádání, stránkované nebo postupně rozbalované. |
| Kontrola změn | Samostatná volba pro porovnání revizí, dopad souborů a ostatní dostupné operace. | Zachovat každý existující vstup a výsledek příslušné operace. Nezobrazovat výsledek jiného režimu jako aktuální. |

Široké okno má jeden řádek voleb, následuje aktivní formulář a výsledek.
Při 800 × 600 zalomit volby a skládat pole nad sebe. Zachovat jeden
hlavní posuv. Přepnutí režimu nesmí pustit operaci, zahodit rozepsaný
obsah ani přenést oprávnění mezi projekty. Před opuštěním rozsahu
chránit neuložený text. Chybějící údaje nesmějí zapnout zápis.
Při změně projektu nebo zavření okna zařadit i rozepsanou paměť do
seznamu konceptů, bez obsahu a klíčů. Obnovení otevře správný formulář.
Po úspěšném zápisu vyčistit pouze odpovídající verzi konceptu. Po změně
projektu začíná paměť v rozsahu repozitáře, globální rozsah volí uživatel.

Při společném průchodu ověřit v obou jazycích výchozí hledání bez
zápisových polí, přepnutí s rozepsaným textem, zrušení potvrzení a
návrat. Na předání se stejnými názvy zkontrolovat přesnou identitu,
neplatný náhled po změně vstupů a viditelnost výsledku bez posouvání
přes druhý formulář. Zahrnout dosud neověřené návraty po změně navigace.

<details>
<summary>Dřívější průběžná ověření a opravy před úpravou historie požadavků</summary>

**První izolované okno po propojení historie a protokolů.** Vývojový
build pro Windows prošel. V tmavém anglickém rozhraní při 125 % byla
pro obě volby Slow a Failing hodnota 1. Oba výpisy od posledního
resetu ukázaly jedinou položku `/api/command`, 3 volání, 66,7 %
úspěšných, p95 2 275 ms. Stejná položka může být v obou skupinách.
Aktivace Rankings nezměnila zobrazený seznam. Po aktivaci Projects
byl na snímku dál Přehled. Proto z něj neodvozovat počet projektů.
Ani další průchody přes sekce nelze potvrdit. Spuštěná aplikace byla
ukončena, instalace beze změny. Testovací cíl se nepřeložil kvůli
duplicitě případu v Aktivitě, dvěma neviditelným odkazům na překlad
požadavku a životnosti dvou stromů přístupnosti v Přehledu a Přenosech.

**Návraty napříč kroky 01–07.** V novém zdroji jsou oddělené posuny
podle projektu, pohledu a vybraných záložek. Přehled, tabulky záznamů,
úkoly a vyhledané znalosti mají cíle pro jednorázový návrat. Pro Znalosti
rozhodují ID, typ a revize. U Aktivity se kromě sekvence rozlišuje i čas
vzniku. Otevření události dříve vypnulo volbu sledování. Nyní má čtení
detailu pouze pozastavit přítok. Sedm známých HTTP tras dostalo vlastní
české a anglické názvy.

Při společné kontrole izolovaný Hub přijal 110 syntetických událostí.
Přímé čtení `/api/live` vrátilo 50 záznamů, požadavek s `before`
dalších 50 s nulovým překryvem. Čtení s původním `after` vrátilo
čtyři novější záznamy. Šlo o ověření stránkování na serveru. Počet
novějších záznamů není očekávaný počet uživatelských operací.

Offline build přešel přes předchozí chyby knihovny a přenosů. Zastavil
se na návratové hodnotě volby Procházet vše ve Znalostech a volání
`scroll_to_rect` na nesprávném typu v okně. Opravy ve zdroji vracejí
výsledek tlačítka a předávají obdélník vnějšímu svislému panelu.
Po těchto opravách se build neopakoval. Vykreslení nové sestavy,
průchod v okně a testovací cíl Rustu zůstávají neověřené.

**Společná kontrola po přepracování kroků 08–11.** Ve zdroji je přímý
výběr tagu, rozlišení instalovaných a načtených modelů, kompaktní indexy,
skupiny chyb, přepracované Nastavení a přesnější cíl obnovy. Prošly čtyři
nové případy v `tests/test_desktop_smoke_inventory.py`. Pokrývají pouze
syntetické odpovědi použité pro inventáře. Deset projektů, dvě složky
Shared a starší snímky pocházejí z předchozího izolovaného okna.

Jeden offline build nové aplikace skončil před otevřením okna. Dvě
použití návratového stavu fokusu vyžadovala `Default` a ve jménu
cílové složky chyběl převod na `String`. Obojí je opravené ve zdroji,
stejně jako zastaralé vytváření ID. Kompilace po těchto drobných
opravách nebyla opakována. Nové okno ani testy Rustu se nespustily.
Pozdější úplný běh v úvodu ověřil i kompilaci testovacího cíle.

</details>

[Mapa 72 cílů](#mapa-všech-cílů-a-dialogů) ·
[Pořadí práce](#pořadí-práce-a-průchody-k-ověření) ·
[Ověření](#kontrola-a-předání-každého-kroku) ·
[Historický web](#historical-web-operator-workflows) ·
[Pokrytí funkcí](#capability-and-acceptance-matrix)

### Navigace a viditelnost podle nativního okna při 125 % DPI

**Pozorování.** V okně 800 × 600 se na liště šířky 76 bodů zalomilo
Knowledge na Knowledg / e a Diagnostics na Diagnosti / cs. V 1200 × 760
zabírá aktivní skupina Práce většinu lišty a odsunuje hlavní sekce dolů.
Přístupnost ohlásila aktivaci Projects section a Rankings, ale na snímku
zůstal Přehled a seznam. Tlačítka Slow a Failing vedla na správný výpis.
Rozlišit chování automatizace od chyby skutečného kliknutí myší.

1. V oddělené liště ponechat vždy dosažitelné hlavní sekce. Při dostatku
   místa zobrazit názvy vedle ikon, v kompaktní šířce pod ikonami.
   Odvodit potřebnou šířku z delšího názvu v aktivním jazyce včetně
   vybraného řezu písma. Nezmenšovat písmo. Pokud by lišta znepřístupnila
   obsah, použít ikony s tooltipem a plným názvem pro čtečku. U dlouhé
   aktivní sekce nabídnout výběr pohledu s vlastním hledáním bez odsunutí
   hlavních sekcí pod spodní okraj.
2. Sjednotit ovládání navigace a záložek. Zachovat viditelný výběr
   a obrys fokusu. Aktivace tlačítka musí fungovat přes klik, klávesnici
   i zpřístupněnou akci. Aktivní stav nepoužít jako náhradu kliknutí.
   Ověřit přesnou změnu obsahu, zejména u výběru žebříčků a Nastavení.
3. Na analytice začínal první výsledek na y = 498 fyzických pixelů
   (398 bodů). Skrýt opakované vysvětlení, sloučit souhrn s volbou
   rozsahu a nahradit duplicitní Group. Řazení a typ nechat u výsledků.
   Seznam a žebříčky musí počítat ze stejné filtrované množiny.
   Zobrazit počet shod, zvolenou skupinu a období i na úzkém okně.
4. Na širokém nízkém okně Přehled v jediném řádku slepil pět údajů,
   nad nimi vysvětlil zahřívání a pod nimi opakoval dvakrát stejný
   chybějící stav. Oddělit počty od modelů. Využít dva související bloky
   na šířku, na úzko skládat pod sebou. Vlevo Požadavky, Běží a Čeká
   s výraznou hodnotou a přímým otevřením. Vpravo V paměti a Poslední
   použití podle skutečné dostupnosti dat. Zachovat význam celého období
   u souhrnu. Jedna věta pro načítání. Načítání bez hlášené chyby nemá
   stejnou barvu jako závada. U údajů o API a MCP odlišit číslo
   od názvu, při plné šířce nenechat polovinu panelu prázdnou.
5. Průchod při další společné kontrole. Vyžadovat skutečně vybraný cíl
   a odpovídající obsah před odečtením řádků. Proti původnímu oknu
   porovnávat pouze správný pohled. Při selhání nepřiřadit snímku
   výchozí obrazovky vlastnosti zamýšleného cíle.

### Jeden průchod od chyby k důkazu v krocích 02, 03 a 09

**Co člověk potřebuje zjistit.** Které volání selhalo, co přesně
selhalo a co o tom říká jeho stopa nebo log. Dnes musí před seznamem
přeskočit stav, akci, období, dva přepínače, stránkování, samostatné
hledání a další záhlaví. Stopa přidává další řadu akcí ještě před
výsledkem. Čtečka před prvním řádkem protokolu nabízí mj. velikost
stránky, obnovu zdrojů, hledání, zalamování, závažnosti a export.

1. Historie požadavků. Nechat jednu krátkou řadu nejčastějších voleb.
   Přímo přepnout Vše / Selhání. Ostatní HTTP skupiny a nejistý výsledek
   mají konkrétní nabídku stavu. Viditelný aktivní stav a období, jedna
   akce zruší všechny filtry. Podrobnější hledání podle modelu, agenta,
   projektu a akce a řazení držet mimo základní řadu. Ukázat počet
   skrytých aktivních filtrů. Vynechat nefunkční navigaci první a jediné
   stránky. Zachovat přesný kurzor a cestu ke konkrétnímu ID.
2. Výsledky. Jeden nadpis pro historii. Na šířku řádek
   Akce | Výsledek | Kdy | Doba | Agent | Stopa podle dostupnosti.
   Zajistit rozpoznatelnost při dvou stejných akcích. Na úzko nejvýše
   dvě či tři řádky včetně přímé akce a času. Žádné generické Records
   a Select to open details nad již viditelným seznamem. Počet shod
   a celkem na stránce zachovat. Nulový výsledek hledání nezaměňovat
   s vypnutou telemetrií. Dlouhé ID ponechat pro detail a přístupnost.
3. Detail požadavku. Je-li známé konkrétní ID stopy, nabídnout přímé
   otevření jako hlavní krok. Vyhledání dalších událostí podle požadavku
   a cílený přechod do logu odlišit. Bez ID stopy nabídnout hledání,
   jen pokud máme spolehlivé ID požadavku. Záznam 422 má zůstat selháním
   i při úspěšném načtení detailu. Tokeny, chyba a časy jen z dat.
   V aktuálním `get_timeline_page` je doložené ID požadavku, nikoli
   přímé ID stopy. Přechod tedy filtruje stopy přes ID požadavku,
   uživatel vybere přesnou shodu. Rozšíření o doloženou vazbu a údaje
   modelu či cache bylo předáno Core. Nehledat podle zástupného textu
   typu `redacted`, výslovně neúplného ID nebo řetězce s mezerami.
   Historické ID bez příznaku přesnosti lze stále hledat. Samotná shoda
   není důkazem, že stopa zaznamenala právě tuto operaci.
4. Stopa. Návrat a stav jsou vidět i při čtení dlouhého obsahu.
   U ukončeného běhu ubrat neaktivní ovládání sledování. Selhání
   vysvětlit u výsledku, dlouhé chybové sdělení rozbalit. Vstup, výstup
   a události jsou přímé cíle. Zachovat původní rozsah obsahu,
   potvrzení chráněných čtení i chování při ručním posunu.
5. Logy. Výběr zdroje, hledání, aktivní závažnost a výsledek nad prvním
   řádkem. Zobrazit návrat k chybám a přesný kontext, pokud existuje.
   Volbu počtu řádků a zalamování přesunout pod volby zobrazení.
   Přístup ke starší stránce, pokračování, exportu viditelných záznamů
   a odstranění filtru ponechat přímo dostupný. Nepouštět export
   bez volby souboru, nevydávat zvolený log za prokázaný zdroj chyby.
6. Společný průchod. Ze tří volání příkazu s různým výsledkem vybrat
   jediné selhání, otevřít stopu, přečíst příčinu, vrátit se k filtru
   a jednou jej zrušit. Odděleně projít skupinu chyb, výběr protokolu
   a hledání. Ověřit naplněnou sestavu v běžném i úzkém okně,
   se stejnou sadou projektů a izolovanou konfigurací jako minule.

### Návrat ze záznamu do práce napříč kroky 01–07

Výchozí problém ve zdroji. Všechny detaily v `window.rs` sdílejí
`record_detail_page`, seznamy mají klíč jen podle stránky a pohledu.
Po čtení konce dlouhé stopy se může otevřít další záznam uprostřed.
Historie uchovává cíle pohledů, nikoliv důkaz identity řádku.
Záložky Přehledu sdílejí posun. Opětovné vykreslení není důvod
vracet fokus, zvlášť když člověk píše do hledání.

1. Oddělit svislý posun seznamu, otevřeného detailu a formuláře podle
   rozsahu projektu a pohledu. Každé nové otevření detailu začne nahoře.
   Při návratu z detailu požadavku, plánu nebo incidentu označit
   přesně původní řádek a jednou na něj vrátit fokus, jen pokud stále
   odpovídá filtru a jednoznačnému ID. Při změně pořadí vyhledat ID
   v aktuálních datech, u virtualizace zajistit jeho vykreslení.
   Pokud zmizel, nevybírat souseda. Neotvírat automaticky žádnou akci.
2. Úkoly. Oddělit seznam a detail i u přepínání smlouvy, historie
   a ověření. Po návratu zvýraznit přesný úkol, i když má stejný název
   jako první. Zachovat rozepsaný úkol, filtr a oprávnění. Opakované
   načtení stránky nepřesouvá fokus. Hledaný úkol může mezitím zmizet.
3. Přehled. Přepnutí z dlouhého seznamu nástrojů na živý stav nesmí
   ponechat posun u paty obrazovky. Každá záložka má vlastní posun.
   Po otevření konkrétního požadavku z Přehledu a návratu obnovit
   jednoznačný odkaz, dokud jej snapshot obsahuje. Zmizelá položka
   ani změna projektu nesmějí vést k jiné stopě.
4. Znalosti. Při otevření výsledku a návratu do vyhledávání zachovat
   dotaz a vrátit fokus na původní objekt. U změněné revize ponechat
   aktuální data a chráněný návrh. Bez nalezeného objektu se vrátit
   k vyhledávání. V úzkém okně zobrazit návrat před dlouhým obsahem.
5. Detail živé události. Automatické čtení v okně běží až každou sekundu.
   Příjem výsledku v `main.rs` přitom bezpodmínečně zavírá detail.
   Během čtení detailu pozastavit automatický přítok a vysvětlit,
   že jde o zachycený okamžik. Dobíhající stejná úspěšná odpověď smí
   doplnit seznam na pozadí, nesmí zavřít ani přepsat otevřenou událost.
   Po návratu pokračovat jen při původně zapnutém sledování.
   Neobnovovat starý obsah při změně oprávnění, resetu proudu, změně
   projektu nebo chybě. Toto pravidlo nepoužít pro zápisy či potvrzení.
6. Rozpoznání požadavku před otevřením. Současný překlad umí jen sedm
   názvů MCP. V izolovaných datech je trojice `/api/command` a jednou
   `/api/status`, takže každý řádek by říkal Jiná akce. Rozšířit sdílený
   slovník Přehledu, Aktivity a Historie o známé konkrétní trasy.
   Název vystihuje požadovanou operaci, výsledek je samostatný.
   Nevyvozovat úspěšné provedení příkazu z pouhé existence požadavku.
   Novým shodným popiskem nesloučit dvě odlišné volby ve filtru.
   Neznámé trasy a cesty neodhalovat v běžném řádku.
7. Ověřit až společně. Dvě shodná jména s různým ID, třetí položka
   po seřazení první, smazaný záznam, opožděné načtení a změna projektu.
   Otevřít dlouhý detail, posunout dolů, zpět, otevřít druhý.
   Druhý má viditelný začátek. Psaní do filtru ani pohyb Tab nesmí
   vyvolat další návrat fokusu. Při změně jazyka zůstává identita stejná.

**Reprodukce v izolaci.** V `tools.desktop_smoke.isolated_hub` použít
nový dočasný kořen a sběr `evidence`. Volby `health=True`,
`requests=True` a `projects=True` připravují oddělené prostředí.
`inventory_fixture=True` přidává předem definované odpovědi tří
inventářů modelů a indexů. Úspěch tohoto průchodu nedokládá dostupnost
žádného skutečného modelu. `activity_fixture=True` plní živou paměť
dočasného Hubu přes `record_live`. Nevytváří skutečné výpočty.
Pro historii HTTP použít žádosti uložené v `evidence["requests"]`,
pro živý seznam použít `evidence["activity"]`. Dvojice v těchto zdrojích
jsou záměrně různé. Zajímá nás skutečné `before` při načtení historie,
zachování kurzoru `after` a konkrétní záznam po návratu. Samotné
zobrazení tlačítka nic z toho nedokládá.

### Druhý průchod modely, indexy a diagnostikou v krocích 08–09

1. Knihovna. Řádek začíná přesným názvem varianty. Název sám otevře
   detail klávesnicí i myší. Vedle něj ponechat přípravu benchmarku
   a údaj o posledním použití, pokud je doložené. V úzkém okně akce
   přirozeně zalomit. Odstranit ruční posun o 248 bodů. Stejné váhy
   tvrdit výhradně pro ověřené shodné otisky. Při změně řazení nechat
   otevřenou stejnou rodinu. V detailu ponechat plný název a kopírování.
2. Modely v paměti. Uvést celkovou velikost, obsazení GPU a zbývající
   dostupné údaje bez opakovaných karet. Při neznámé velikosti nebo
   podílu nepoužívat nulový ukazatel. Benchmark pouze připravit.
3. Indexy. Při chybějícím času ověření celé stránky nahradit stejné
   upozornění v každém řádku jedním vysvětlením nad tabulkou. Je-li čas
   k dispozici alespoň jednou, ukázat sloupec i neznámé hodnoty ostatních.
   Rozlišit stejnojmenné složky a osamocené indexy. Úplná cesta a model
   musí být dostupné po rozbalení řádku bez automatického výběru projektu.
   Respektovat lokální filtr, počet, stránkování a české hlavičky.
4. Zdraví. Vstupní Stav má ukázat stav spojení a nejdůležitější problém
   s přímým řešením. Ostatní problémy zpřístupnit podle počtu, bez ztráty
   výstrah. Zmenšit tři velké odkazy pod zátěží na klidné akce. Rozlišit
   kartu s agregovanými chybami od přechodu na jednotlivé záznamy.
5. Hlavní stránka Modely. Místo šesti velkých karet s odkazy
   zobrazit přímé cesty k instalovaným a načteným modelům, aktivitě,
   směrování a přípravě benchmarku. Seskupit ostatní dostupné cíle
   do jedné nabídky podle jejich účelu. Uvést nejvýše tři skutečně
   pozorované modely a samostatně načtené modely, jestliže je zdroj
   hlásí. Není-li zdroj dostupný, nevyvozovat, že v paměti nic není.
   Odkaz na paměť ponechat dostupný. Vyhnout se opakování stavu spojení.
6. Ověřit společně se startem a návraty. Zahrnout dlouhé podobné tagy,
   neznámé otisky, stejnojmenné indexy, částečná data, chyby s více
   výskyty, přechod k protokolu a návrat. Zkontrolovat stejné velikosti
   oken jako při prvním spuštění. Testy spustit až po společné integraci.

### Druhý průchod nastavením a přenosy v krocích 10–11

1. Na kartě Desktop seřadit Vzhled, Jazyk a spuštění po přihlášení
   do řádků. Na širokém okně vlevo název, vpravo volba. Na úzkém
   pod sebou. Nepřidávat druhou sadu voleb ani tlačítko Uložit.
   Pro okamžité změny odlišit účinek v okně od potvrzeného trvalého
   uložení. U spuštění ukázat probíhající změnu jen během požadavku,
   vrátit potvrzenou hodnotu při chybě. Systémové spuštění v průchodu
   na AdamPC neměnit. Oddělit chování při zavření okna a ukončení
   desktopu podle skutečně dostupné ikony v oznamovací oblasti.
2. Telemetrie ukáže aktuální úroveň, nabídne změnu a uvede dopad na
   soukromí před potvrzením. Odlišit neznámou úroveň od vypnutí.
   V nastavení Hubu ponechat rozepsané hodnoty, výzvu k uložení
   a upozornění na nutný restart i po přechodu mezi záložkami.
3. Přenosy. U projektu Shared ukázat rodičovskou složku a celou cestu
   k cíli obnovy přímo před volbou ZIP. Nepodmiňovat rozlišení kopií
   najetím myši. Záložka určuje směr, nad polem je název jeho účelu.
   Na širokém okně pole a výběr souboru vedle sebe, v úzkém pod sebou.
   Zrušení výběru zachová hodnotu. Neopakovat stejnou instrukci třikrát.
   Ukázat důvod nedostupnosti u akce včetně chybějícího projektu,
   připustit šifrovanou diagnostiku bez projektu. Před obnovou upozornit
   na omezení obsahu archivu. Ponechat plné potvrzení a kontrolu cíle.
4. Pro přenos připravit dva prázdné oddělené syntetické projekty pod
   dočasným stavem. Do zdroje uložit malý skutečný index bez modelů,
   do cíle stejné zdrojové soubory. V okně zkontrolovat rozsah exportu,
   zrušit první potvrzení a ověřit, že soubor nevznikl. Po potvrzeném
   exportu ověřit obsah ZIP. Obnovit jen do druhé složky, porovnat
   obnovitelné záznamy a nedotčené zdroje. Případné odmítnutí kvůli
   identitě uchovat jako výsledek, neobcházet kontrolu. Zrušení potvrzení
   a zrušení právě prováděného přenosu evidovat zvlášť.
5. Společný průchod po dokončení větší změny. Český a anglický pohled
   s dlouhou cestou, záložky s různými hodnotami, zrušení bez zápisu.
   Ověřit, že neznámá telemetrie nevybrala vypnutí, změna motivu je
   vidět a po řádném ukončení se načetla z téhož dočasného úložiště.
   Vynucené ukončení procesu se jako ověření uložení nepočítá.

**Přenos projektu ověřen v izolovaném okně 14. 12. (transfer03).**
V místním `desktop/target/journey-native/transfer03` snímek 23 ukazuje
částečný index alpha/Shared, dvě reference, dvě karty, žádné bloky.
Po Escape v potvrzení 27 ZIP neexistoval. Po novém potvrzení 30
prošla kontrola ZIP včetně obou počtů v bundle.json. Cíl beta/Shared
byl vidět před obnovou i v potvrzení 41 a 45. Výsledek 48 a nezávislé
čtení databáze při ukončení v transfer-proof.json se shodují. V cíli
přibyly dvě reference a dvě karty z původní nuly. Soubory obou projektů
zůstaly po bajtech stejné. Výběr proběhl přes Projekty, cesta k ZIP
byla vyplněna v poli. Výběr uvnitř Přenosů neukázal dostupné složky.
Později ověřeno zrušení systémového dialogu. Zrušení už běžící operace
a obnova úplného indexu zůstávají neověřené.

### První spuštění a orientace podle skutečného okna

Předchozí vývojová sestava z 13. 12. v 19:11, Windows, EN, tmavý
režim, 120 DPI. S deseti novými dočasnými projekty otevřela rovnou
Projekty a ukázala Hub not checked. V 1200 × 760 byl první řádek
na 264 bodech, čitelné byly čtyři celé záznamy. V 800 × 600 začínaly
na 234 bodech a vešly se tři. V širokém okně se název Projects objevil
na dvou sousedních ovladačích vlevo a v záhlaví. Napravo byl odkaz na
technický výsledek hned vedle obnovy. Tyto údaje popisují pouze starší
binární soubor. Nový build zastavily dvě přebytečné závorky v testech
plánů, jejich oprava zatím nebyla přeložena.

1. Otevřít přehled všech projektů s reálným stavem Hubu. Při výpadku
   ponechat plnou cestu k lokálním projektům. Zachovat start do tray,
   samostatné nastavení vzhledu, načítání registru projektů na vyžádání
   a detekci připojení. Bez automatického startu služby nebo modelu.
2. V plné navigaci vynechat podřízený odkaz, pokud je shodný s názvem
   sekce a vede na stejnou výchozí stránku. Při otevření jiného cíle
   ponechat zřetelné, který je aktuální. Ostatní položky a klávesové
   vyhledávání zachovat. V úzkém okně neodebrat jedinou dostupnou cestu.
3. V Projektech sloučit krátké provozní informace a vstupní akce,
   je-li dost místa. Filtrovat podle jména či cesty přímo nad seznamem.
   Odlišit běžné čekání od chyby, zachovat důvod, zbytečně neopakovat
   tutéž výstrahu u každé položky. Projekt s neaktuálními údaji musí
   zůstat odlišený.
4. Výsledky posledního čtení v běžném pracovním pohledu patří pod
   Zobrazení. Nový výsledek operace má dál viditelnou přímou akci.
   V otevřeném výsledku ponechat přímý návrat k formuláři. Hlavní řada
   musí být použitelná na malé ploše bez vodorovného posunu.
5. Ověřit společně skutečné první spuštění, výběr beta/Shared,
   návrat, předchozí počet řádků a stav při odpojení. Pro měření nepoužít
   samotnou přítomnost skrytých prvků ve stromu přístupnosti.

### Druhý průchod projektovou prací v krocích 04–06

- Projekty. V širokém okně seřadit jméno s rozlišující cestou, stav
  s měřeným průběhem a časté akce do přehledných sloupců. Oddělit
  projekty jemnou čarou. Úzký řádek zalomit do přirozených skupin.
  Otevření a Znalosti musí být dostupné bez další nabídky. Zachovat
  všechny správcovské akce a bezpečné chování při ztrátě složky.
- Úkoly. Sjednotit řádky s Projekty. Jméno a stav jsou první, případná
  překážka má přednost před dalším krokem, autor a čas jsou vedlejší.
  Stejný název rozlišit viditelně. Dlouhé surové ID patří do detailu,
  ale při shodě musí jít jednoznačně poznat zvolený řádek.
- Plány. U vybraného plánu spojit stav, hlášený postup, překážky a
  pokračování. Údržbu oddělit od čtení. Součty odvozovat výhradně z údajů
  se známým rozsahem. Při výběru jiného plánu nezobrazit starý výsledek.
- Znalosti. Při konfliktu zobrazit nejdřív krátké vysvětlení, zachovaný
  koncept a bezpečný další krok. Porovnat skutečné změněné údaje vedle
  sebe, při malé šířce pod sebou. Nabídnout celé dlouhé hodnoty.
  Neprovádět automatické přepsání, sloučení ani nový zápis.
- Nový návrh po konfliktu. Rozlišit potvrzené odmítnutí kvůli revizi od
  neznámého výsledku, i když se mezitím obsah změnil. Pouze po potvrzeném
  konfliktu a čerstvém úplném čtení stejného zapisovatelného projektu
  povolit výběr polí z návrhu. Výchozí volbou u každého pole je nynější
  hodnota katalogu. Přenést jen výslovně vybraná pole do nového místního
  návrhu nad přesnou aktuální revizí. Všechny ostatní údaje zachovat
  z katalogu. Starý náhled nesmí posloužit k zápisu. Uživatel znovu
  zkontroluje nový náhled a zvlášť potvrdí uložení. U nejasného výsledku
  ponechat možnost ověřit původní operaci, nikdy netvrdit, že se neuložila.
- Nástěnka plánu. Když se vejde jediný sloupec, umožnit přejít přímo
  na konkrétní stav podle názvu s počtem. V širším zobrazení zachovat
  přehled více sloupců. Při pěti sloupcích a dvou vedle sebe musí
  předchozí strana z poslední vrátit přesně sloupce 3 a 4. Nepřidávat
  prázdné sloupce za nalezené shody, zachovat aktivní filtr a hledání.
- Návrat. Na všech seznamech zachovat přesnou identitu i při shodných
  názvech. Ověřit následně změnu pořadí, poslední řádek, dva stejnojmenné
  projekty, rozpracovaný úkol při otevření plánu a konflikt druhé deklarace.



Cíl pro celý desktop je zmenšit počet rozhodnutí, která musí člověk udělat najednou.
Každá stránka má odpovědět na jednu hlavní otázku. První pohled ukáže výsledek,
jeho platnost a nejbližší akci. Další podrobnosti patří ke konkrétnímu řádku.
Tento oddíl určuje pořadí dalších úprav. Stávající srovnání funkcí níže slouží
jako kontrola pokrytí včetně 124 ovládacích prvků a dynamických akcí webu
z revize `02e052d6`. Položky plánu samy nedokládají dokončení.

### Kdy spouštět testy a kontroly

Testování řídí hlavní agent až po dokončení velké, ucelené změny.
Před spuštěním musí být propojený celý uživatelský postup včetně
navigace, obsahu, výsledku akce, návratu a českých i anglických textů.
Implementující agenti předají změny bez spouštění testů, buildů a GUI.
Hlavní agent spojí relevantní kontroly do jedné dávky. Dílčí oprava,
úprava testu ani odstranění chyby kompilace nejsou další milník.
Nevykonané scénáře ponechat otevřené pro příští velký celek nebo
závěrečné ověření dokončené aplikace. Úspěšné scénáře opakovat jen
při změně, která může ovlivnit jejich výsledek.

### Druhý průchod od Přehledu k příčině chyby

1. Na globálním Přehledu zkrátit horní část na stav spojení a jednu
   hlavní akci. Když už vybírám projekt, nedávat hned vedle další
   tlačítko do seznamu projektů. Přístup k celé historii ponechat
   u seznamu požadavků. Při výpadku má přednost obnova spojení.
2. V části Právě teď spojit trojici čísel s hlavičkou aktuální práce.
   Každý počet je přímý odkaz na správný výpis. Text a hodnotu vykreslit
   jednou. Fronta bere pending_jobs_total, potom queued. Explicitní nula
   platí i při nesouhlasném vzorku řádků. Načtený a použitý model odlišit
   v kompaktní dvojici. V krátkém okně dát běžící řádky před grafy.
3. Po kliknutí na Pomalé nebo Chybující nabídnout nad daty přepínač
   seznamu a žebříčku. Otevřít seznam. Změna prezentace nesmí změnit
   období, typ, výběr skupiny ani pořadí seznamu. Obě podoby mají použít
   stejné záznamy. U nepoužitých položek žebříček nenabízet.
4. V detailu stopy ukázat nejdřív výsledek, hlavní příčinu, model a čas.
   Dlouhé identifikátory a technická metadata ponechat dostupné na vyžádání.
   Zachovat přesný návrat, dostupné vstupy, výstupy a ruční čtení proudu.
5. V Aktivitě postavit počet a načtení starších vedle sebe. Při dosažení
   500 řádků objasnit místní limit, pokud server nepotvrdil konec.
   Dlouhý název agenta nesmí vytlačit odkaz na stopu. Při nedostatku
   místa použít dvouřádkový záznam. Po návratu zaměřit původní událost.
6. Celek hodnotit společně od otevření Přehledu přes filtr a druhý podobný
   požadavek až po návrat na původní řádek. Změřit místo pro skutečná data
   v obou velikostech a zkontrolovat ovládání klávesnicí.

### Společné prvky po rozdělení velkých pohledů

Prázdný seznam potřebuje název a další krok. Odstranit dvojité
svislé odsazení a vnořený rám prázdného stavu. Ponechat stejnou levou
hranu jako nadpis seznamu a přirozeně zalomit dlouhý český text.
U metrik zrušit dekorativní proužek zabírající místo názvu. Zachovat
sémantickou barvu v malém indikátoru, údaj i jednotky musí být čitelné
bez myši. Pokud se částka nebo počet nevejde, povolit nový řádek.
Dlouhé příkazy a názvy tlačítek smějí zvětšit výšku, nemají vytlačit
sousední ovládání. Hlavní tlačítko musí při ovládání klávesnicí ukázat
focus i přes vlastní výplň. Změny ověřit společně na Přehledu, v historii
a u seznamů bez výsledků.

Původní záložka v `desktop/src/theme.rs` měla pevnou výšku 34 bodů.
Nová implementace přesune krátkou volbu na další řádek, pokud se do
zbytku aktuálního řádku nevejde. Delší název se zalomí uvnitř záložky
a určí její výšku. V okně ještě ověřit zvětšené písmo a úplný název
v rozhraní pro čtečku.
Oddělit vybraný stav, zaměření klávesnicí, najetí a nedostupnost.

U levé navigace v úzkém režimu nesmí dlouhý český název překročit
šířku svého tlačítka. Zachovat ikonu a rozpoznatelný název. U názvu,
který se nevejde, zobrazit úplné znění i při klávesovém zaměření.
Ověřit hranice běžného a dlouhého popisku, dostupný název a aktivaci
klávesou Enter v češtině i angličtině. Vizuálně porovnat Settings,
Přenosy, Přehled a výběr vyhledávacího zařízení ve stejném okně.

### Revize rozložení po kontrole v českém okně

Tato pravidla mají přednost před staršími náčrty. Ve snímku Znalostí při
800 × 600 začínal první výsledek až na 305. bodu. Vedle stejně výrazných
tlačítek pro dva různé druhy hledání bylo obtížné poznat, kde se hledá.
V širokém okně oddělovaly položku Znalosti od jejích podstránek další
tři oblasti. Cílem je dostat první použitelný výsledek do horní poloviny
okna a zobrazit dvě krátké položky včetně jejich stavu.

1. **Orientace.** Vlevo otevři cíle hned pod vybranou oblastí. Krátký
   seznam zobraz přímo, bez druhého hledání a nadpisu skupiny. Dlouhé
   seznamy seskup a ponech filtr. V úzkém okně dej vedle rychlých cílů
   nabídku pouze tehdy, když skutečně zpřístupní další cíle. Globální
   hledání a historie zůstávají. Neopakuj popis stránky pod každým
   titulkem. Nápovědu dej k názvu, prázdnému stavu nebo konkrétní akci.
2. **Pracovní plocha.** Nad daty ponech název a dostupné obnovení.
   Technická odpověď patří do nabídky Zobrazení. Při zapnutých technických
   datech ukaž přímou cestu zpět. Zachovej dostupný výsledek a návrat
   k rozpracovanému formuláři. Hlavní akci zvýrazni jen uvnitř obsahu.
3. **Znalosti.** Odděl Hledat v deklaracích a Hledat v indexu přepínačem
   zdroje společného dotazu. Enter patří aktivnímu zdroji. Pod dotazem
   vykresli jen odpovídající výsledky. Přepnutí nesmaže dotaz ani koncept.
   Procházet vše, limit i údržba indexu patří k deklaracím. Výsledky tvoří
   jeden seznam s jemnými předěly. Titulek a akce mají společnou osu,
   pod nimi je tvrzení a stav. Zdroje a vztahy se otevírají u konkrétní
   položky. Dlouhé tvrzení se rozbalí beze změny výběru.

| Šířka | Levý okraj | Obsah shora dolů |
|---|---|---|
| 1200 | Znalosti → Znalosti o repozitáři, Paměť agentů | Název a Zobrazení → způsob práce → zdroj, dotaz, Hledat → seznam |
| 800 | Úzký pruh oblastí | Paměť / Znalosti a Zobrazení → způsob práce → zdroj, dotaz, Hledat → seznam |
| 390 | Úzký pruh oblastí | Ovladače zalomit po celých položkách, dlouhý text nesmí vytlačit akci z okna |

Po ucelené změně ověř oba zdroje včetně Enter, nepřítomnost výsledků
druhého zdroje, návrat k rozepsané úpravě, dlouhé názvy, prázdný dotaz,
nevybraný projekt a přechod do Paměti. Zkontroluj také navigaci v nejdelší
oblasti, aby rozbalení nevytlačilo ostatní cíle mimo dosah.

**Přehled bez vybraného projektu.** Snímek při 1200 × 760 ukázal dvojí
informaci o připojení, tři neznámé ukazatele cen a dvě věty o nedostupné
telemetrii před prvním grafem. Nahraď dlouhou stránku čtyřmi pohledy
nad jedním snímkem. Neodesílej další požadavky při přepnutí.

| Pohled | První odpověď | Pokračování |
|---|---|---|
| Právě teď | Tři počty, načtený a použitý model, aktuální řádky | API a MCP, živé grafy a odkaz na výkon |
| Spotřeba a odhady | Cenový profil, období, oba odhady a měřené zásahy cache | Rozpis vstupu, výstupu, režie a modelované cache |
| Requests | Nedávné HTTP požadavky | Vlastní záložka s přesnou ID stopou, stavem, stářím a rozbalitelnými technickými detaily. Plná historie zůstává přes **View all requests**. |
| Projects | Registrované složky a jejich stav | Vlastní záložka s počty, stránkováním a přímým otevřením; **Browse projects** otevře plnou inventuru. |
| Diagnostické nástroje | Zkratky k živému provozu, trasám a protokolům | Přímý přechod k vybranému nástroji |

V každém pohledu zobraz neaktuálnost nebo výpadek zdroje před daty.
Má-li okno dost místa, spoj název s akcemi do jednoho řádku.
Při šířce 390 dej akce pod název. Odděl prázdný stav od neúplných
čísel. Přesné vysvětlení nech u příslušného údaje. Přepnutí mezi
pohledy nesmí změnit filtr požadavků, cenu ani rozpracovanou práci.

**Další kontrola po změnách.** 06b nyní pokrývá porovnání konfliktu revizí
v angličtině i češtině při kompaktní a široké šířce. 07c z Příkazů otevírá
Schválené akce a rozlišuje načítání katalogu od prázdného výsledku. 02b má
novou českou světlou fixture pro naplněný Přehled v 800 × 600 a 1200 × 760,
včetně přesného ID ve stopě. Pozdější společný běh a výsledky kontroly
skutečných oken jsou v úvodu.

Poslední společný pokus skončil při kompilaci nové světlé fixture, ještě
před spuštěním testů: `egui::Context` v 0.37 nemá `style()`. Ověření fixture
jsem přepsal na `style_of(egui::Theme::Light)`. Oprava nemá běh; nespouštět
dílčí test. Zahrnout ji do následující společné kontroly po dalším větším kroku.

### Výchozí problémy a společné řešení

- V okně Windows s 120 DPI zabrala v knihovně horní část stránky s popisem,
  záložkami a odkazy přibližně polovinu výšky. Z 18 variant ve 13 rodinách
  byla vidět jedna sbalená rodina a jeden běžný řádek. Pět stejně širokých
  sloupců nutilo tři akce pod sebe. Instalace sama nedokládá stav paměti.
- V projektech se současně zobrazují dvě procenta s odlišným významem.
  Hlavní řádek ukáže fázi a celkový průběh. Počty souborů budou u dané fáze
  v detailu. U historie požadavků zabírají první obrazovku filtry a upozornění.
- Navigace (`navigation.rs`, `shell.rs`, `main.rs`) ponechá výběr projektu,
  zpět/vpřed, hledání a dostupnost Hubu v horní liště. Vlevo sekce a jejich
  cíle. Na úzké šířce kompaktní sekce a výběr pohledu. Název aktuálního
  pohledu vždy viditelný. Odstranit opakované odkazy, prázdné místo nad
  titulkem a stálé popisy, které pouze opakují název. Zachovat klávesové zkratky.
- Obsah (`theme.rs`, `records.rs`, `feedback.rs`) má jeden svislý posuv.
  Nad seznamem krátké hledání, počet shod, aktivní filtry a reset. Ostatní
  volby ve skupině Filtry. Zarovnat čísla a akce, dát více místa názvu.
  Úzké okno skládá řádek do několika řádků. Dlouhé názvy musí být dostupné
  celé. Samostatný posuv jen pro log, editor nebo velký výsledek.
- Jedna zvýrazněná hlavní akce. Vedlejší akce u položky. Diagnostika,
  identifikátory a surová data na vyžádání. Výsledky otevřít u příslušné
  operace, ne v dalším trvale otevřeném panelu. Zavření obnoví focus,
  výběr, filtr a pozici. Zachovat rozpracovaný formulář a přesný kořen.
- Výchozí EN, rovnocenná CZ. Stav vždy slovně a s jednotkou, obdobím
  a dostupnou čerstvostí. Při prvním načtení ukázat čekání, při obnově
  zachovat označená starší data. Rozlišit prázdný zdroj, nulové shody,
  chybějící oprávnění, vypnutou funkci a chybu. Nabídnout odpovídající
  další krok. Nejistý výsledek zápisu se před opakováním ověřuje.

### Pořadí práce a průchody k ověření

Každý krok začíná porovnáním konkrétního scénáře s webem a nynějším
desktopem. Zachovat přesné odkazy a ochrany nativní aplikace. U rozdílů
zapsat rozhodnutí a počet kroků do příslušného stávajícího řádku níže.

| Krok a místo změny | První pohled | Detail a ověření celého postupu |
| --- | --- | --- |
| 1. Knihovna jako vzor seznamu, `model_library.rs` | Název, počet rodin a variant, hledání, přepnutí instalovaných a načtených. Běžné položky v jedné linii při dostatku místa. | Rozbalit rodinu, vybrat přesný tag, otevřít detail a předvyplnit benchmark bez spuštění. Ověřit shodné, různé i chybějící digesty, české počty a skutečnou paměť jen z pozorování runtime. Porovnat počet viditelných řádků se stavem výše. **Ověření.** V okně 800 × 600 osm celých řádků, vybrán přesný tag a předán do benchmarku bez spuštění. Digests a chybějící údaje mají testy nad syntetickými daty. |
| 2. Společný rámec a Domů, `shell.rs`, `home.rs`, `home_global.rs`, `summary.rs` | Stav Hubu, načtený a naposledy použitý model, krátká tabulka běžící a čekající práce. Pod ní trend odezvy, objemu a čekání, využití API/MCP a stručná bilance. | Otevřít přesnou stopu nebo příslušnou frontu. Odlišit inference, cache a deterministické vyřízení. Ověřit chybějící zdroj, jediný vzorek, zkrácený seznam a překryv pomalých a chybujících položek. Oba scénáře úspor pod stejným profilem zachovají znaménka vstupu, výstupu, režie a oddělené cache. Bez cen zůstanou tokeny. **Ověření.** V okně odkaz z živého požadavku nastavil filtr stopy. V druhé iteraci přibylo ovládání období s přiřazeným popisem pro čtečku. Náklady a úspory v této kontrole nebyly měřeny. |
| 3. Historie, aktivita a stopy, `requests.rs`, `activity.rs`, `trace_workspace.rs` | Výsledek, operace, model a čas v řádku. Aktivní požadavky, fronta, historie a proud událostí mají vlastní pohledy. | Filtrovat podle výsledku, projektu, agenta, času a modelu či endpointu. Ověřit stránkování, reset, návrat z přesné stopy, HTTP 200 s chybou operace, odmítnutí, cache a dostupné vstupy, výstupy a kroky. U živé stopy zastavit sledování posuvem, načíst starší události a obnovit sledování. **Ověření.** V okně otevřena chyba 422 se třemi událostmi a zachován filtr. Dále ověřeno pozastavení, starší dávka, návrat k novým událostem a reset endpointů v EN i CZ. |
| 4. Projekty a indexy, `projects.rs`, `models.rs` | Jméno, rozlišení kopií, stav, fáze, průběh, otevření a znalosti. | Vybrat ze dvou stejných názvů, pokračovat v práci, při chybějící složce zvolit jinou. Oddělit dostupný kořen od samotného indexu. Ověřit počet lokálních shod a obnovu pouze vybraného indexu. **Ověření.** V okně odlišeny obě kopie Shared. Po importu odkaz do projektů vybral Restored. Živý registr ponechán beze změny. |
| 5. Úlohy a koordinace, `tasks.rs`, `coordination.rs`, `work_board.rs` | Přehled úloh a incidentů napříč projekty podle možností služby. U plánu postup, blokátor a další akce. | Zvolit konkrétní projekt, vytvořit a dohledat incident, vrátit se k rozpracované úloze. Ověřit konflikt revizí. Leases, semafory, pracovní kopie, briefing, agenti a sdílené poznámky mají pojmenované cíle mimo hlavní seznam. **Ověření.** V okně potvrzen návrat z Plánů k oběma rozepsaným polím, čtení incidentu podle ID a vytvoření úlohy po inicializaci. Odkaz na spuštění konkrétního plánu má render test. |
| 6. Znalosti a paměť, `knowledge.rs`, `knowledge_workflow.rs` | Projekt, dotaz, výsledky a otevření náhledu. | Vyhledat, otevřít, upravit, zkontrolovat změnu, uložit a znovu načíst. Při zastaralé revizi uchovat text. Odlišit deklarace od výsledků RAG ve stopě, včetně náhradního hledání podle slov. **Ověření.** Ve dvou oknech odmítnut starý zápis a zachován text. Po obnově ověřen lexikální výsledek proti databázi, bez spuštění embedding modelu. |
| 7. Příkazy a běhy, `commands.rs`, `execution.rs`, `changes.rs` | Příkaz, složka, stáří, limit a výsledek. Katalog povolených akcí dostupný přímo. | Zkontrolovat zamítnutí i dokončený běh, výstup a vazbu na úlohu. Procesy, asynchronní práce, obnova, kontrola obrázků a změny mají vlastní detaily. Zachovat oprávnění, náhledy a potvrzení zápisů. **Ověření.** V okně spuštěn povolený dotaz na stav, zkontrolován výsledek a zamítnutí zaznamenané izolovaným brokerem. Bez publikace změn. |
| 8. Modely a hledání, `models.rs`, `model_runtimes.rs`, `benchmark_results.rs` | Skutečné použití a čas, čekání nebo důvod přeskočení, backend a zařízení. | Porovnat s načtenými modely, otevřít uložený benchmark a zkontrolovat shodné jednotky. Správa, směrování, profily, GPU, cache, Laya, optimalizace a statistiky mají samostatné cíle. Běžný text bez nové ruční kvalifikace. **Ověření.** V okně rozlišeno načtení modelu od chybějícího záznamu inference. Směrování a štítky modelů ověřeny v render testech. Bez stahování a měření fyzických modelů. |
| 9. Diagnostika, `observability.rs`, `log_workspace.rs` | Stav služby, trend a seskupené potíže s dalším krokem. | Z problému do správného zdroje logu, filtrovat, exportovat a vrátit se. Ověřit výpadek a obnovu. Audit, úložiště, údržba, procesní relace, schopnosti a prioritizace oprav odděleně. **Ověření.** Zkontrolována shoda pětiřádkové chyby s exportem. Přechod do logu při výpadku skupiny vyžadoval ruční výběr. Seskupení stejných důvodů u schopností pokrývají testy v EN i CZ. |
| 10. Nastavení a tray, `settings.rs`, `window.rs` | Běžné volby, jejich účinek, uložení a nutnost restartu. | Přepnout jazyk a vzhled, ověřit po otevření, vyzkoušet režim činnosti a návrat z traye. Klienti, integrace, aktualizace a komprese instrukcí v pojmenovaných sekcích. **Ověření.** Po novém spuštění zachován jazyk a téma. Režim se změnil na Maintenance a zpět. Obnovení z lišty ověřeno zprávou vlastnímu procesu, fyzické kliknutí na ikonu chybí. |
| 11. Přenosy, `transfers.rs` | Oddělit export a stažení od obnovy a údržby. Zobrazit vybraný soubor a cíl. | Pouze na syntetických datech projít nativní výběr, podporované zrušení, skutečný průběh, výslednou cestu, částečný výsledek a selhání. Ověřit obsah výsledku bez zásahu do instalace. **Ověření.** V okně potvrzeno zrušení před odesláním, výpadek stahování, obnovení dat indexu a zařazení do fronty. Přes adaptér ověřeno automatické dokončení indexace a hledání obou symbolů. Podrobná kontrola je v řádku 11 v úvodu. |

### Kontrola a předání každého kroku

Po každém řezu porovnat stejná data před změnou a po ní. Zaznamenat,
co je vidět bez posuvu, kolik akcí vede k cíli a zda je dosažitelný poslední
řádek. U běžných seznamů usilovat o více viditelných výsledků při menším
počtu současně nabízených voleb. Ověřit 800 × 600 a 1200 × 760, zvětšené
písmo či 125% DPI, dlouhé názvy, obě témata, EN/CZ, Tab, Enter, Escape
a návrat focusu. Ověřit i obnovu během práce a chybu bez ztráty výběru.

Nejdřív cílená kontrola změněné funkce, potom průchod izolovaným oknem
Windows s dočasným stavem. Při nedostupném okně zaznamenat přesně rozsah
render testu a ponechat fyzický průchod otevřený. Oddělovat pozorování
staršího backendu, aktuálního sestavení a instalace. Uzavřít až po kontrole
všech scénářů ve stávající tabulce, včetně záměrně vyřazených ploch.

### Návrh obrazovek

Tento oddíl popisuje cílový vzhled. Při rozporu s dřívějším náčrtem
má přednost zde popsaná druhá iterace. Funkce musí být nadále dosažitelné.
Příklady v hranatých závorkách jsou ovladače. Údaje v lomených
závorkách doplňuje aplikace z pozorování.

#### Jak rozdělit prostor

| Část | Patří sem | Přesunout jinam |
| --- | --- | --- |
| Horní lišta | Projekt, historie navigace, hledání cíle s klávesovou zkratkou, stav spojení | Parametry aktuálního dotazu a dlouhé zprávy |
| Levá navigace | Sedm stálých sekcí a cíle právě vybrané sekce | Přepínače režimu dat, export a údržba |
| Záhlaví stránky | Jeden název, jedna důležitá akce, obnova podle potřeby | Instrukce opakující název a druhá kopie navigace |
| Pracovní oblast | Skutečná odpověď, výběr období nebo hledání, řádky výsledků | Obecný výpis odpovědi a technický protokol |
| Detail položky | Identita, důvod, související akce a technické údaje na vyžádání | Nesouvisející formuláře a druhý seznam všech záznamů |
| Stav operací | Aktivní přenos, čekající potvrzení nebo poslední důležitý výsledek | Trvalé hlášení o každém úspěšném obnovení |

Rozhodnutí pro každý ovladač dělej v tomto pořadí.

1. Pokud bez něj nelze poznat stav nebo dokončit nejběžnější akci,
   nech ho viditelný. Příklady jsou Zrušit filtry a Otevřít projekt.
2. Jestliže mění jedinou položku, umísti ho k položce nebo do jejího
   detailu. Název cíle musí zůstat viditelný i při potvrzení.
3. Pokud přepíná samostatnou práci s vlastními daty, otevři samostatný
   pohled. Příklad je přechod z knihovny na benchmark konkrétního tagu.
4. Jestliže je údaj užitečný hlavně při chybě, ukaž ho při problému.
   Příklad je důvod nedostupnosti backendu. Cestu k diagnostice zachovej.
5. Když stejný cíl existuje dvakrát vedle sebe, ponech přímější ovladač.
   Před odstraněním druhého vyzkoušej náhradní cestu myší i klávesnicí.

#### Společná pravidla a výjimky

Mapa níže určuje jeden cíl na řádek. Písmeno vybírá náčrt, sloupce
určují pořadí a poslední sloupec určuje výsledek i kontrolu návratu.
V každé sekci je první položka výchozí. Výjimkou je explicitní odkaz
nebo návrat v historii. Pro každodenní práci stačí výběr sekce a cíle.
V širokém okně je vybírá boční navigace, v kompaktním její nabídka.
V záhlaví neopakovat aktivní cíl jako tlačítko. Hledání zůstává globální.
Skupiny za lomítkem jsou členění navigace, nepřidávají další stránku.
Pohled D otevřít i přímo ze související položky, F až po volbě cíle editace.
Výchozí otevření formuláře nikdy nepotvrzuje operaci.

V `shell.rs::shell_page_heading` počítej šířku po navigaci a okrajích.
Při méně než 720 bodech skládej název a řádek akcí pod sebe, pokud
se nevejdou. Od 720 používej společnou řádku, jen když se vejdou
změřené texty v aktuálním jazyce. Od 1080 nabídni vedle seznamu detail,
pokud po odečtení mezer zbude 640 na seznam a 400 na detail.
Jinak detail nahradí seznam. Při změně šířky přenášej identitu řádku,
pozici čtení i rozepsaný text. Chybějící řádek po obnově nesmí předat
své akce sousedovi. Pět řádků ve 1200 × 760 a tři v 800 × 600 měř
po usazení rozvržení včetně spodního okraje posledního ovladače.

V `views/home.rs::home_with_heading` dej stav a aktuální práci před
historii. `home_live_charts` musí při vynechaném prostředním vzorku
přerušit čáru. V knihovně použij `views/model_library.rs::model_list_page`
a `model_detail_actions`. Místo opakování akcí u každé varianty otevři
tag jedním výběrem a nabídni benchmark v detailu. Ověř deset tagů,
stejnou rodinu se dvěma různými velikostmi, návrat na druhý tag a nulový
počet spuštění. Pro oba pohledy uprav odpovídající katalog ve `views/i18n`.

#### Vizuální pravidla pro všechny sekce

- Světlé a tmavé téma v uvedeném pořadí používají pozadí #F5F7FB
  a #11141B, text #1F2737 a #EBEFF7, akcent #315BD6 a #8BADFF.
  Minimální kontrast běžného textu 4,5 ku 1, aktivního obrysu 3 ku 1.
  Ovladač nejméně 32 bodů vysoký, vnitřní mezery 10 × 6, rohy 7,
  nabídka 8, dialog 12. Hover mění výplň, výběr přidá textový stav,
  focus samostatný obrys bez změny rozměru. Nedostupnost vysvětli
  vedle akce i při ovládání klávesnicí. Bez animace při obnově.

- Vycházej z `theme.rs::install`. Používej stávající Open Sans, nadpis
  26, běžný text 14, ovladače 13 a doplňující text 12 logických bodů.
  Procenta a důležité stavy nesnižuj na velikost poznámky. V jednom
  řádku stačí jeden tučný údaj. Monospace vyhraď cestám, kódu a ID v detailu.
- Použij stejnou levou hranu pro nadpis, hledání a první sloupec.
  Vycházej ze stávajícího okraje 20 bodů. Mezi souvisejícími ovladači
  začni na 8–10 bodech, mezi odlišnými skupinami na 16–20. Do řádku
  s oddělovačem nepřidávej další prázdnou řadu. Úpravu nejprve omez
  na daný seznam. Globální změna stylu ovlivní i formuláře a dialogy.
- Tmavá i světlá varianta používají stejné významy barev v tématu.
  Pozadí stránky zůstane klidné. Zvýšený kontrast plochy používej pro
  vybraný řádek, dialog nebo samostatnou skupinu. Nevkládej kartu do karty
  pro prázdný stav. Běžný stav piš textem, varování doplň akcí.
- Odliš trvalý výběr od přejetí myší a od rámečku klávesového focusu.
  Při otevření nabídky musí být zřejmé, ke kterému řádku patří.
  U ikon zajisti název pro čtečku a nápovědu. Důležité úkony ponech
  i s textem. Při změně tématu nesmí zmizet obrys aktivního prvku.
- Šířku řádku stanov pro celý seznam, ne podle délky každého názvu.
  Na jedné svislici musí končit časy, počty i poslední tlačítka. Přidej
  do zkoušky krátký a dlouhý název vedle sebe. Deset stejných délek
  samo neodhalí poskakující sloupce.

#### Knihovna jako první referenční obrazovka

**Široké okno po odstranění duplicit**

```text
Modely   | Instalované modely                      [Načtené modely] [Správa modelů]
         | [Hledat název, zařízení nebo účel…              ]    <rodiny> · <varianty>
         | ─────────────────────────────────────────────────────────────────────────
         | ▸ <rodina>                   <počet tagů> · <sady vah>
         |   <přesný název A>                                   [Detail] [Benchmark…]
         |   <delší přesný název B>                             [Detail] [Benchmark…]
         |   <přesný název C>                                   [Detail] [Benchmark…]
```

**Úzké okno s aktivním hledáním**

```text
[Modely]  Instalované modely                 [Načtené] [Správa modelů]
          [<dotaz>                      ] [Vymazat]   <shody> z <počtu>
          <dlouhý název včetně tagu,
           další řádek podle potřeby>             [Detail] [Benchmark…]
          <krátký název>                          [Detail] [Benchmark…]
```

- Pokud se vedle nadpisu nevejdou oba cíle, přesuň je na jednu společnou
  řadu. Nezobrazuj navíc další nadpis Workspace. Přístup k výsledku
  zachovej u konkrétní operace. Když uživatel přepne na technická data,
  musí mít jasnou cestu zpět ke stejnému modelu a filtru.
- Rozbalení rodiny ukáže přesné tagy. Akci Benchmark přiřaď konkrétnímu
  tagu, nikoli nejednoznačné rodině. Při hledání podle zařízení nebo
  účelu ukaž odpovídající údaj u výsledku, aby bylo jasné, proč se našel.
- Detail začíná úplným názvem a akcí Kopírovat název. Dále ukaž dostupný
  účel, zdroj, parametry, kvantizaci a zařízení. Chybí-li všechna tato
  pole, použij jednu větu o nedostupných parametrech místo pěti prázdných
  hodnot. Paměť zobraz pouze při doložené vazbě na načtený model.
- V detailu ponech předvyplnění benchmarku. Zavření přes Escape vrátí
  focus na původní Detail. Při odstranění položky během obnovy zobraz,
  že už není v seznamu, a vrať focus na nejbližší existující název.

#### Přehled jako provozní obrazovka

```text
Přehled                                      [<období>] [Obnovit]
<stav spojení> · <čas pozorování>             <běží> · <čeká>
Načteno <model>                              Poslední inference <model a čas>

Aktuální práce                                             [Všechny záznamy]
<operace>    <zdroj>    <model>    <čekání>    <běh>    <důvod>      [Stopa]

Odezva <jednotka>           Objem <jednotka>           Čekání <jednotka>
<časová řada>               <časová řada>              <časová řada>

Využití API a MCP                                 Bilance [<cenový profil>]
[Použité] [Nepoužité] [Pomalé] [Chybující]         <rozpětí odhadu>
                                                  <vstup> <výstup> <cache>
```

Na malé šířce zachovej pořadí čtení shora dolů. Nejprve stav a práce.
U grafů využij dostupnou šířku, dokud jsou popisky os čitelné. Další
graf přesuň pod předchozí. Nepoužívej střídající se automatický obsah.
Bez práce stačí jedna řádka o stavu zdrojů. Nerezervuj prázdnou plochu
pro tabulku. Při výpadku upřednostni stručný důvod a kontrolu služby.

#### Výchozí pohled a návrat pro ostatní části

| Kam člověk přijde | První viditelný obsah | Co otevře výběr | Co zachovat po návratu |
| --- | --- | --- | --- |
| Historie požadavků | Hledání, výsledek, aktivní omezení, nejnovější řádky | Průběh konkrétní operace, stopu, důvod nebo výstup | Období, kurzor stránky, pořadí a vybraný požadavek |
| Aktivita | Poslední události a stav živého sledování | Zdroj události, související požadavek nebo úlohu | Poslední čtenou událost, stav sledování a filtr |
| Projekty | Otevření složky, hledání, řádky s fází a postupem | Projekt, jeho znalosti nebo ovládání jeho indexu | Rozbalenou skupinu kopií, konkrétní kořen a pozici |
| Úlohy a incidenty | Rozsah projektu, blokované položky a další krok | Vlastníka, popis, historii a editaci vybrané položky | Výběr, text formuláře, příslušnou revizi |
| Plán | Název, postup, blokátor a nejbližší dostupnou akci | Kartu úlohy, běh nebo související zdroj blokace | Filtr desky, zvolený plán a stav rozbalení |
| Znalosti | Projekt, dotaz, stručné shody | Náhled s původem, revizí a samostatnou úpravou | Dotaz, otevřený výsledek a rozepsanou změnu |
| Příkazy | Spuštěné a dokončené příkazy, otevření katalogu | Výsledek, pracovní složku, výstup a související úlohu | Rozsah seznamu a pozici v dlouhém výstupu |
| Modely | Skutečné použití, načtení, poslední doložený výsledek | Knihovnu, detail runtime nebo uložené porovnání | Období a přesný model včetně tagu |
| Diagnostika | Dostupnost, dopad potíží, nejčastější chyby | Výskyt, související log a export výběru | Zdroj, časový interval a hledaný text |
| Nastavení | Běžné volby a stav uložení | Jednu skupinu voleb, důsledky změny, případný restart | Aktivní skupinu a všechny neuložené hodnoty |
| Přenosy | Druh operace, rozsah, soubor a cíl | Průběh, výsledek a otevření cílové složky | Rozpracovaný přenos bez opakovaného spuštění |

**Historie a aktivita.** Nespojuj oba proudy do jedné tabulky. Historie
odpovídá na otázku, jak požadavek dopadl. Aktivita ukazuje právě přicházející
události. V historii po výběru otevři nejdřív krátký výsledek a časovou osu.
Při chybě ukaž vysvětlení před technickými poli. Při čtení starší aktivity
nabídni návrat na konec pouze při zastaveném sledování.

**Projekty a úlohy.** V obou pohledech začni rozlišením položky a další
akcí. Pokud je vidět pouze jméno dvou stejných projektů, návrh selhal.
V projektu s indexací drž průběh na stejném místě jako u ostatních řádků.
V úloze s blokací má důvod přednost před doplňujícími počty. Formulář
založení otevírej cíleně. Nenechávej nad seznamem trvale prázdná pole.

**Znalosti, diagnostika a výstupy.** Když se vedle seznamu vejde čitelný
náhled, ponech vybraný řádek zvýrazněný a náhled zobraz vedle. Pokud
náhled stlačí výsledek na nečitelnou šířku, použij samostatný detail
s návratem. Nedávej dlouhý obsah do malého pole na konci stránky.
Při zúžení během editace přenes stávající výběr a koncept do stejného
detailu. Změna šířky nikdy nesmí sama potvrdit, zavřít ani odeslat změnu.

**Nastavení a přenosy.** Na jednom místě se rozhoduje o jedné operaci.
Uživatel má před potvrzením znát cíl, dopad a možnost návratu. Zobraz
stav u konkrétní volby nebo souboru. Po úspěchu nezakrývej výsledek
dalším dialogem. Cesta k výsledku musí zůstat dostupná i po zmizení
krátké zprávy. Obnova nebo odstranění vyžadují jasné pojmenování cíle.

#### Jak ověřit srozumitelnost bez nápovědy

Nejdřív projdi úkoly v izolovaném okně. Pokud je k dispozici člověk,
který rozhraní ještě nepoužil, dej mu jen text prvního sloupce.
Nesděluj mu názvy tlačítek ani správnou trasu. Záznam od vývojáře
neoznačuj za uživatelský test. Následující tabulka je scénář pro budoucí
ověření, nikoliv naměřené výsledky.

| Zadání | Podle čeho poznat úspěch | Signál pro úpravu |
| --- | --- | --- |
| Zjisti, jestli Hub pracuje a na co čeká. | Člověk z Přehledu určí stav nebo správně pojmenuje chybějící zdroj. | Musí otevřít technická data nebo si plete historii s frontou. |
| Zjisti, proč druhý ze dvou podobných požadavků selhal. | Otevře přesnou stopu a přečte důvod neúspěchu. | Vybere první shodu podle názvu nebo považuje HTTP 200 za úspěch operace. |
| Najdi správnou kopii projektu a otevři její znalosti. | V cíli souhlasí konkrétní kořen. | Cestu pozná až po otevření nesprávné kopie. |
| Rozepiš změnu úkolu, zkontroluj plán a vrať se. | Text i úloha zůstaly zachované bez odeslání. | Musí kopírovat text bokem nebo znovu hledat úlohu. |
| Zjisti, který model byl použit naposledy, a připrav srovnání jiného. | Odliší použití od načtení a vidí připravený přesný tag bez spuštění. | Nedokáže rozlišit dvě akce detailu nebo omylem spustí výpočet. |
| Najdi chybu služby a ulož odpovídající výpis. | V dočasném cíli je čitelný soubor ze správného zdroje a období. | Uloží obecný export jiné sekce nebo neví, kde soubor skončil. |
| Změň jazyk a zjisti, zda zůstane po zavření aplikace. | Stav je poznat u volby a znovuotevření jej potvrdí. | Jediným důkazem je krátká zpráva, která již zmizela. |

U každého průchodu zaznamenej první zvolenou akci, počet návratů,
nezbytný posuv a poslední ověřený výsledek. Pokud člověk opakovaně
volí jiný cíl, nejdřív uprav název nebo umístění akce. Pokud správný
cíl nalezne, ale nepozná výsledek, uprav zpětnou vazbu. Pokud se ztratí
po návratu, oprav zachování kontextu. Po změně zopakuj stejný úkol
na jiné položce. Další vysvětlující odstavec přidej jen tehdy, když
je pro rozhodnutí potřeba nový údaj.

### Mapa všech cílů a dialogů

Klíče vlevo jsou současné hodnoty z `desktop/src/navigation.rs::PAGES`.
První část cíle je dnešní sekce, za lomítkem je navržené seskupení.
Názvy jsou návrhy českých popisků. Anglické popisky a český katalog
upravuj společně. Ponech sedm sekcí, aby zůstalo stabilní pořadí,
zkratky i přechody mezi nimi. V Práci a Modelech ukazuj jen rozbalenou
aktivní skupinu a názvy ostatních skupin. Výběr výsledku v hledání ji
automaticky odhalí. Při prvním otevření bez uloženého cíle použij Přehled.
V dalších sekcích ponech hlavní seznam či přehled jako výchozí. V Práci
dej vedle sebe dostupné vstupy Úlohy a Požadavky. Aktivní kontext
z hlubokého odkazu má přednost před výchozím cílem.

**Jak číst náčrty.** Do vzoru dosaď název, pole a akci příslušného
řádku níže. Hranaté závorky označují ovladače. Každý nový řádek
úzké varianty přidávej podle skutečné délky obsahu. Počty a časy
zarovnat doprava. Na velkém monitoru použij místo navíc pro náhled
výběru nebo širší časovou osu, formuláře neroztahuj přes celý monitor.

```text
P  Přehled
   1200  [projekt] [Zpět] [Vpřed] [Najít zobrazení]       [Obnovit] [Data] stav
         název projektu                                       [Otevřít úkoly]
         [plán] [znalosti] [aktivita] [modely] [projekty] [plány] [nastavení]
         zdraví a období / počty práce / model v paměti a použití / řádky práce
         počet HTTP událostí | odezva p95 v ms | čekání ve frontě
    800  Název / zalomené odkazy / stav a období / práce / model / trendy
         Bez projektu nahraď odkazy kartami Teď, Spotřeba, Požadavky,
         Projekty a Nástroje. Přehled využití API a MCP dej před trendy.

S  Seznam
   1200  Název [hlavní akce] / [hledání] [filtry] [reset] počet
         název          původ             stav      čas  [detail]
    800  Název [akce] / [hledání] [filtry] počet
         název                                  [detail]
         původ · stav · čas

Ž  Živý seznam
   1200  Název [zdroj] [sledování] / čas   událost   původ   [otevřít]
    800  Název [sledování] / [zdroj] / událost [otevřít] / čas · původ
         [starší] dole, [nejnovější] pouze při zastaveném sledování

D  Detail
   1200  [Zpět] Název · stav [akce] / položky vlevo | vybrané údaje vpravo
    800  [Zpět] Název / stav [akce] / vybrané údaje / [technická data]

F  Formulář
   1200  Název a cíl / pole pod sebou | dopad a náhled / [Zrušit] [Potvrdit]
    800  Název / cíl / pole / dopad a náhled / [Zrušit] [Potvrdit]
         U ihned ukládané volby nahraď potvrzení stavem u této volby.
```

| Původní klíč | Cílové místo | Název | Vzor | Pořadí údajů | Průchod k ověření |
| --- | --- | --- | --- | --- | --- |
| `Overview` | Domů | Přehled | P | Stav, práce, model a období | Otevřít stopu konkrétní práce, zpět na období |
| `Activity` | Domů | Aktivita | Ž | Čas, událost, původ | Zastavit sledování a pokračovat od čtené události |
| `Agent event stream` | Domů / Aktivita | Události agentů | Ž | Agent, typ, čas | Omezit na agenta a vrátit se k původnímu proudu |
| `Projects` | Projekty | Projekty | S | Jméno, kopie, fáze, postup | Otevřít druhou kopii, zpět na stejnou skupinu |
| `Search workspaces` | Projekty / Indexace | Indexy | S | Projekt, dostupnost, rozsah indexu | Filtrovat chybějící kořeny bez změny registrace |
| `Project config` | Projekty / Vybraný projekt | Nastavení projektu | F | Kořen, účinné volby | Ověřit cíl, zrušit změnu bez přepnutí kořene |
| `Requests` | Práce / Požadavky | Historie požadavků | S | Operace, výsledek, model, čas | Najít druhý ze shodných názvů, zpět na stránku |
| `Active requests` | Práce / Požadavky | Aktivní požadavky | Ž | Zdroj, stáří, operace | Otevřít přesnou stopu, ošetřit mezitím dokončený požadavek |
| `Scheduler queue` | Práce / Požadavky | Fronta | Ž | Model, čekání, známý důvod | Vybrat čekající položku, ověřit přesun do běhu |
| `Scheduler running` | Práce / Požadavky | Běžící výpočty | Ž | Model, zdroj, doba práce | Odlišit běh od čekání stejného požadavku |
| `Async jobs` | Práce / Běhy | Asynchronní úlohy | S | Akce, stav, pokusy, čas | Vybrat výsledek podle ID bez opakovaného spuštění |
| `Work orders` | Práce / Běhy | Pracovní příkazy | S | Cíl, stav, poslední změna | Ověřit konkrétní vazbu na úlohu a návrat |
| `Trace index` | Práce / Požadavky | Stopy | D | Požadavek, výsledek, časová osa | Otevřít krok a vrátit se na stejnou stopu |
| `Endpoint analytics` | Práce / Měření | Využití API a MCP | S | Období, rozsah, shody, pořadí | Porovnat chybující položky s Přehledem |
| `Telemetry history` | Práce / Měření | Historie měření | S | Metrika, období, zdroj | Změnit období a zkontrolovat rozsah po návratu |
| `Tasks` | Práce / Úlohy | Úlohy | S | Projekt, úloha, stav, další krok | Upravit konkrétní úlohu bez ztráty konceptu |
| `Work Center` | Práce / Úlohy | Pracovní přehled | P | Rozpracované úlohy a překážky | Přejít na úlohu a zachovat rozsah |
| `Plan execution` | Práce / Plánování | Provádění plánu | D | Plán, aktuální krok, překážka | Zkontrolovat následující krok bez automatického spuštění |
| `Run history` | Práce / Běhy | Historie běhů | S | Úloha, čas, stav, délka | Dohledat správný pokus stejné úlohy |
| `Incidents` | Práce / Úlohy | Incidenty | S | Stav, projekt, dopad | Vytvořit v izolaci a ověřit ID novým čtením |
| `Vision review` | Práce / Kontroly | Kontrola obrázku | F | Výběr souboru, náhled, zadání | Zrušit před odesláním, zachovat text |
| `Plans` | Práce / Plánování | Plány | S | Projekt, plán, postup | Otevřít správnou desku a vrátit se na plán |
| `Plan board` | Práce / Plánování | Plánovací deska | P | Postup, překážka, karty | Otevřít kartu a zachovat filtr desky |
| `Semaphores` | Práce / Koordinace | Semafory | S | Zdroj, držitel, stav | Zkontrolovat obsazení bez změny držitele |
| `File leases` | Práce / Koordinace | Zámky souborů | S | Cesta, držitel, platnost | Rozlišit dvě stejně pojmenované cesty |
| `Worktrees` | Práce / Koordinace | Pracovní kopie | S | Kořen, kopie, stav | Zobrazit cíl uvolnění a zrušit před provedením |
| `Session briefing` | Práce / Koordinace | Předání relace | D | Projekt, poslední stav, další krok | Zkontrolovat, že nepochází z jiného projektu |
| `Agent swarms` | Práce / Koordinace | Skupiny agentů | S | Skupina, členové, stav | Zobrazit skupinu, nezakládat další |
| `Task blackboard` | Práce / Koordinace | Poznámky k úloze | D | Úloha, autor, obsah | Ověřit rozsah při přepnutí úlohy |
| `Managed processes` | Práce / Běhy | Spravované procesy | S | Proces, původ, stav | Rozlišit proces a jeho relaci bez zastavení |
| `Commands` | Práce / Příkazy | Příkazy | S | Složka, příkaz, limit, výsledek | Otevřít výstup a vrátit se ke stejnému běhu |
| `Approved actions` | Práce / Příkazy | Povolené akce | S | Akce, rozsah a dostupnost | Ukázat důvod zamítnutí bez spuštění |
| `Changes & commits` | Práce / Kontroly | Změny a commity | D | Repozitář, změny, výběr | Zavřít náhled bez zápisu do Git |
| `Knowledge` | Znalosti | Znalosti projektu | S | Projekt, dotaz, shody | Uložit po náhledu, ošetřit zastaralou revizi |
| `Memory` | Znalosti | Paměť | S | Rozsah, záznam, původ | Dohledat záznam a zachovat dotaz |
| `Models & search` | Modely | Přehled modelů | P | Načtení, skutečné použití, čas | Otevřít zaznamenané použití daného modelu |
| `Hardware` | Modely / Zařízení | Hardware | P | Zařízení, kapacita, původ měření | Rozlišit měření od odhadu |
| `GPU` | Modely / Zařízení | GPU | P | Paměť, zatížení, rezervace | Ukázat neznámou zátěž i při rezervaci |
| `Model configuration` | Modely / Provoz | Nastavení tras | D | Profil, přiřazení a rozsah | Rozlišit konfiguraci od provedené trasy |
| `Model inventory` | Modely / Knihovna | Instalované modely | S | Název, tagy, hledání | Připravit přesný tag pro benchmark |
| `Resident inventory` | Modely / Knihovna | Načtené modely | S | Název, backend, paměť, kontext | Zachovat řádek při chybějící kapacitě |
| `Ollama management` | Modely / Knihovna | Správa modelů | F | Backend, konkrétní model, akce | Zrušit kontrolu odstranění bez změny inventáře |
| `Benchmark` | Modely / Porovnání | Benchmark | F | Model, úloha, rozsah, poslední výsledek | Přepnout model a zachovat rozepsaný prompt |
| `Telemetry report` | Modely / Měření | Spotřeba a odhady | P | Období, profil, kanály | Změnit profil a ověřit neúplné ceny |
| `Model statistics` | Modely / Měření | Statistiky modelů | S | Model, volání, doba, čerstvost | Vrátit se do knihovny bez ztráty období |
| `Execution profiles` | Modely / Provoz | Profily spouštění | S | Profil, určení, dostupnost | Porovnat nastavení s aktuálním použitím |
| `Cache layers` | Modely / Provoz | Mezipaměti | P | Vrstva, využití, období | Odlišit nulový provoz od chybějících dat |
| `Agent statistics` | Modely / Měření | Statistiky agentů | S | Agent, období, počty | Přepnout agenta, omezit jen jeho řádky |
| `Execution routes` | Modely / Provoz | Použité trasy | S | Operace, model, důvod volby | Rozlišit přeskočení a skutečný pokus |
| `Laya` | Modely / Provoz | Laya | P | Dostupnost, zařízení, poslední pozorování | Zobrazit stav bez vyvolání výpočtu |
| `Laya capture` | Modely / Provoz | Sběr dat Laya | F | Účel, stav, rozsah | Ověřit, že otevření nezapíná sběr |
| `Search runtimes` | Modely / Hledání | Vyhledávací služby | S | Backend, zařízení, stav | Rozlišit blokované načtení a vypnutou volbu |
| `Optimization` | Modely / Hledání | Optimalizace | D | Doporučení, podklad, účinek | Otevřít vysvětlení bez automatické aplikace |
| `Runtime health` | Diagnostika | Stav prostředí | P | Závislost, stav, čas | Z degradované závislosti do konkrétního vysvětlení |
| `Service health` | Diagnostika | Stav služby | P | Dostupnost, trend, problémy | Vybrat chybu a související log |
| `Capabilities` | Diagnostika / Funkce | Dostupné funkce | S | Funkce, dostupnost, důvod | Odlišit nedostupnost od chybějících práv |
| `Workflow usage` | Diagnostika / Funkce | Použití postupů | S | Postup, období, počet | Změnit rozsah, ověřit původ měření |
| `Repair priorities` | Diagnostika / Problémy | Priority oprav | S | Potíž, dopad, další krok | Otevřít podklad bez automatické opravy |
| `Process sessions` | Diagnostika / Procesy | Relace procesů | S | Relace, začátek, stav | Dohledat správnou relaci stejného procesu |
| `Recent errors` | Diagnostika / Problémy | Poslední chyby | S | Čas, zdroj, dopad | Vybrat výskyt a zkontrolovat zdroj logu |
| `Recovery journal` | Diagnostika / Problémy | Deník obnovy | S | Operace, stav, čas | Ověřit výsledek bez druhého odeslání |
| `Diagnostics` | Diagnostika / Problémy | Diagnostické údaje | D | Zdroj a poslední výsledek | Vybrat konkrétní zdroj a ověřit návrat |
| `Audit` | Diagnostika / Správa | Audit | S | Čas, aktér, operace, výsledek | Dohledat záznam bez zobrazení tajných hodnot |
| `Agent storage` | Diagnostika / Správa | Úložiště agentů | P | Rozsah a obsazení | Odlišit nedostupný zdroj od prázdného |
| `Maintenance` | Diagnostika / Správa | Údržba | F | Cíl a dopad operace | Zrušit před potvrzením, žádný vedlejší účinek |
| `Project and diagnostics archives` | Diagnostika / Přenosy | Archivy a přenosy | F | Export nebo obnova, soubor a cíl | Ověřit obsah v oddělené dočasné složce |
| `Settings` | Nastavení | Předvolby | F | Jazyk, vzhled, stav uložení | Otevřít znovu a porovnat uloženou volbu |
| `Settings — activity mode` | Nastavení / Provoz | Režim činnosti | F | Aktuální režim a dopad | Zkontrolovat režim po návratu z traye |
| `Updates` | Nastavení / Provoz | Aktualizace | D | Verze, dostupnost a další krok | Ověřit výpadek bez spuštění instalace |
| `Agent setup` | Nastavení / Propojení | Nastavení agentů | F | Agent, cíl, náhled | Zrušit bez změny skutečného profilu |
| `Client integrations` | Nastavení / Propojení | Integrace klientů | S | Klient, zjištěný stav, cíl | Ověřit změnu v dočasné konfiguraci |
| `Instruction compression` | Nastavení / Propojení | Komprese instrukcí | F | Rozsah, volba, náhled | Porovnat náhled a zavřít bez zápisu |

**Jak dohledat implementaci.** Použij přesný klíč v `views.rs::operations`,
následně příslušnou metodu a katalog pod `views/i18n`. Výjimky jsou
důležité. Search workspaces používá `models`, Memory používá `tasks`
a Recovery journal používá `requests`. Cíle bez větve v tomto přepínači
dohledávej v `main.rs`, `summary.rs` a ve vykreslení výsledků podle
klíče. Prázdná větev sama nedokládá nefunkčnost. Vstupy ověř přes
`contracts.rs`, `transport.rs` a skutečný dispatcher. Když údaj není
k dispozici, použij pravidla pro neúplný zdroj. Nepřidávej odhadovaná
pole do odpovědi. Mapa je zadání pro návrh a kontrolu, ne důkaz průchodu.

#### Dialogy, zkratky a zavření okna

| Vstup | Široká varianta | Úzká varianta | Přijetí, zrušení a ověření |
| --- | --- | --- | --- |
| Ctrl+K nebo Najít pohled | Dotaz a výsledky se sekcí | Stejný seznam v šířce okna, zalomit sekci | Šipky vyberou, Enter otevře přesný cíl, Escape obnoví focus spouštěče. Ověř i nulové shody. |
| Ctrl+L nebo výběr projektu | Hledání, jméno a rozlišující cesta | Cesta pod jménem | Výběr zneplatní data jiného kořene, zrušení zachová původní projekt. |
| Koncepty | Název, projekt a poslední změna vedle sebe | Projekt pod názvem | Otevření obnoví přesný koncept. Zavření ani přepnutí velikosti nemaže text. |
| Operace a výsledky | Stav a čas vlevo, výsledek vpravo | Seznam a samostatný návrat z detailu | Výběr dokončené operace ji neopakuje. Nová zpráva nepřebírá focus. |
| Detail záznamu | Vzor D vedle seznamu při dostatku místa | Vzor D na celé ploše | Escape vrátí správný řádek i po řazení. Přechod do benchmarku neponechá překrytý formulář. |
| Nabídka řádku | Ukotvit u tlačítka konkrétního řádku | Otevřít směrem do dostupné plochy | Enter provede jednu volbu. Escape zavře jen nejvyšší nabídku. Ověř první a poslední řádek. |
| Potvrzení změny | Cíl a dopad nad pojmenovanými tlačítky | Zalomený úplný cíl, tlačítka pod sebou dle místa | Při změně cíle či revize vyžádat nový náhled. Escape zruší. Neopakovat zápis po nejistém výsledku. |
| Výběr souboru nebo složky | Nativní dialog nad vyvolávajícím oknem | Stejný systémový dialog | Zrušení zachová cestu. Výběr teprve připraví vstup. Zkontrolovat návrat do správného formuláře. |
| Tray a zavření | Režim, otevření okna a oddělené ukončení | Stejné pořadí při libovolném DPI | Testovat na vlastním procesu. Zavření okna může ponechat proces v trayi. Ověřit skutečný stav a nezaměňovat ho s ukončením Hubu. |

Zkratky 1–6, 8, 9 a 0 ověř proti `shell_shortcuts` včetně psaní
v editoru. Při Alt+vlevo/vpravo ověř aktivní projekt a filtr.
F5 obnovuje příslušné čtení. Dialogy a potvrzení nesmějí propustit
klávesu do pohledu pod nimi. U pohledů s dlouhou cestou přes Tab
vyzkoušej přímý přechod do obsahu z klávesnice a viditelnou nápovědu
ke zkratce. Porovnej se zaznamenanými 15 stisky ve scénáři 01e.

### Pracovní návod pro model, který přebírá úpravy

Začni zde. Čísla 01–11 odpovídají tabulce výše. Zpracuj vždy jednu
podúlohu, například 02b. Před přechodem dál dokonči její průchod nebo
zapiš konkrétní překážku. Následující rozměry jsou návrhové cíle pro
běžné písmo, ne pevná výška widgetů. Při zvětšení písma musí mít obsah
přednost. Všechny příklady s čísly jsou testovací vstupy, nikdy výchozí
obsah aplikace.

#### Jak začít bez znalosti repozitáře

1. Ověř kořen Harfusha/local-ai-hub a aktuální master. Přečti AGENTS.md.
   Použij dostupné Hub nástroje podle aktuálního schématu. Zjisti HEAD,
   změněné cesty a rozdíl konkrétního souboru proti HEAD. Změny dalších
   autorů zachovej i uvnitř stejného souboru. Při souběhu na stejném
   bloku předej konkrétní nález vlastníkovi a pokračuj nezávislým bodem.
   Integrátor spravuje sdílený index, publikaci a instalaci.
2. V `desktop/src/navigation.rs` najdi klíč v `PAGES`. Popisek na
   obrazovce je překlad. Například Installed models používá klíč
   `Model inventory`. Klíč nepřejmenovávej kvůli textu. Dohledávej
   podle něj navigaci, načtení, vykreslení a testy. Cesty níže jsou
   relativní k `desktop/src`, pokud nezačínají `tools/`, `docs/` nebo `src/`.
3. Najdi existující větev zobrazení a příslušný zdroj dat. Sleduj jeden
   konkrétní údaj od odpovědi přes `tools/desktop.py` a příslušný
   `tools/desktop_dispatch*.py` po stav v `main.rs` a widget. Ověř, ke
   kterému projektu, pohledu a období odpověď patří. Pokud chybí pouze
   popisek, není důvod upravovat přenos ani backend. Pokud údaj chybí
   v odpovědi, neodvozuj ho z podobně pojmenovaného pole.
4. Najdi odpovídající řádek původního přehledu v tomto dokumentu.
   Porovnej konkrétní ovládání přes Git v revizi
   `02e052d6aca917e2a85ffcb6a1074d3f43aea1d4` v
   `src/local_ai_hub/ui_static/dashboard.html`, `dashboard.ts`,
   připojeném modulu a stylu. Ověř účel v tehdejším `docs/DASHBOARD.md`.
   U dynamických akcí sleduj handler a cílový záznam. Neobnovuj web,
   webview, SQL, obecnou konzoli, samostatný SSE panel ani preview.
5. Před úpravou načrtni obě šířky dle vzorů níže. Změř počet plně
   čitelných výsledků a kroky od otevření po výsledek. Každé kliknutí,
   otevření nabídky a potvrzení počítej samostatně. Psaní dotazu počítej
   jako jednu akci. Zvlášť poznamenej nutný posuv. Srovnávej stejné
   vstupy, jazyk a rozměr. Bez webového měření označ počet jako odhad
   ze zdroje, nepřisuzuj mu změřenou rychlost.
6. Změň jen cílovou část. Text přidej do odpovídajícího katalogu
   `i18n` vedle pohledu. Pro oba jazyky použij jedinou logiku. Při
   rozhodování porovnávej stav nebo klíč, nikdy přeloženou větu.
   Po úpravě ověř dopad na ostatní volající a proveď níže popsanou kontrolu.
7. Když už chování existuje, nejdřív ho vyzkoušej. Při úspěchu doplň
   důkaz do příslušného řádku, nepiš druhou implementaci. Při problému
   uveď vstup, očekávání a pozorovaný rozdíl. Další model tak nemusí
   znovu procházet všechny předchozí zprávy.

#### Společné vzory pro implementaci

**Seznam v širokém okně, přibližně 1200 × 760 logických bodů**

```text
[projekt]  [zpět] [vpřed]  [najít pohled]                  [stav Hubu]
sekce   | Název pohledu                              [obnovit] [volby]
        | [hledání                    ] [filtry 2] [zrušit]   8 z 32
        | Název a původ                 stav        čas        akce
        | Krátký lidský název           dokončeno   1,2 s      [detail]
        | Další položka                 čeká         12 s       [detail]
        | …                                                     …
        | [novější]          rozsah stránky                     [starší]
```

**Stejný seznam v 800 × 600**

```text
[projekt] [zpět] [najít pohled]                      [stav]
[sekce]  Název pohledu                           [obnovit]
         [hledání               ] [filtry 2] [zrušit] 8 z 32
         Krátký lidský název                      [detail]
         dokončeno · 1,2 s · agent
         Další položka                            [detail]
         čeká · 12 s · důvod čekání
```

- Před přidáním nové lišty zkontroluj, zda už stejný příkaz neposkytuje
  rámec. Lokální tlačítko ponech jen tehdy, když má odlišný rozsah nebo
  je nezbytné k dokončení hlavního průchodu. U obnovy uveď rozsah.
- Rozhoduj podle skutečně dostupné šířky obsahu po odečtení navigace,
  okrajů a posuvníku. Na široké obrazovce sdílej šířky hlavičky a řádků.
  Nejdřív rezervuj nejdelší přeloženou akci, krátký stav a číselné údaje.
  Zbytek patří názvu. Při nedostatku místa nejdřív přesuň doplňující
  text pod název, pak akce na další řádek. Nesnižuj velikost písma.
- Cílit na 40–52 bodů pro jednoduchý řádek a 64–88 pro dvouřádkový.
  Neomezuj výšku při zalomení. Na 1200 × 760 má být u deseti krátkých
  položek vidět alespoň pět celých výsledků, na 800 × 600 alespoň tři.
  Upozornění na nebezpečí nebo ztrátu dat má přednost. Pokud se cíl
  nesplní, změř, kolik výšky bere hlavička, filtry a akce, a oprav příčinu.
- Jednu akcentní barvu používej pro hlavní akci a výběr. Další akce
  mají nižší důraz. Běžné buňky bez rámečků, řádky oddělené jemnou
  linkou. Rezervuj výraznou výstrahu pro stav vyžadující zásah.
  Zkontroluj kontrast pomocného textu i ve světlém tématu.
- Jeden detail vybraného záznamu. Nahoře jméno, výsledek a návrat.
  Poté vysvětlení, naměřené údaje a související akce. Technický obsah
  poslední, sbalený. Detail nepřipojuj pod konec dlouhé stránky.
  Při zavření vrať focus na spouštěč nebo nejbližší existující řádek.
  U tlačítek stejného názvu použij stabilní ID podle pohledu a identity
  záznamu. Po seřazení nesmí rozbalení přeskočit na jinou položku.

| Stav dat | Co přesně zobrazit | Co zkusit |
| --- | --- | --- |
| První načtení | Jedna krátká zpráva s názvem zdroje, případně spinner. | Zpozdit první odpověď. Nesmí se na okamžik ukázat nula. |
| Platný prázdný výsledek | Co chybí a první možná akce. | Vrátit úspěšné prázdné pole. Nesmí se objevit staré řádky. |
| Filtr bez shod | Počet shod a zrušení filtru. | Vyhledat neexistující text, resetovat, ověřit návrat řádků. |
| Obnova | Původní řádky téže identity, čas a stav obnovy. | Během čekání změnit pohled. Opožděná odpověď nesmí nahradit nový výsledek. |
| Částečný zdroj | Potvrzené hodnoty a jméno nedostupné části. | Odebrat jediný zdroj, ostatní musí být použitelné. |
| Zastaralá data | Poslední známý stav, čas pokud existuje, obnovení. | Ověřit, že se nepovolí zápis vyžadující aktuální stav. |
| Chyba čtení | Krátký důvod, doporučená akce, technický detail volitelně. | Simulovat odpojení, obnovit stejný kontext bez ztráty rozepsaného textu. |
| Nejistý zápis | Vysvětlení a možnost ověřit výsledek. | Přerušit syntetickou odpověď po odeslání. Žádné automatické druhé odeslání. |

### Podrobné kroky 01–03

#### 01. Instalované a načtené modely

**01a. Oprav rozpracovaný řádek.** V `views/model_library.rs` sleduj
`model_library`, `model_list_page`, `model_library_group`,
`model_library_cards` a `model_residency_facts`. Zachovej filtr,
stránkování a přesný název pro akce. Rozlišuj `id` instalovaného
modelu a `name` z paměti. Nenahrazuj je názvem rodiny.

1. Vykresli celý název samostatným zalamovaným popiskem. Nepřidávej
   k názvu znak šipky, protože čtečka i test potřebují původní jméno.
   Pro rozbalení parametrů použij zvláštní pojmenovaný ovladač.
2. V základním řádku nech detail a benchmark. Kopírování použije celý
   původní název. Pro detail modelu používej existující `record_detail`.
   Rozliš otevření detailu od zobrazení několika parametrů. Pokud obě
   akce vypisují stejné údaje, sjednoť je až po ověření všech polí.
3. Instalovaný model bez dat o paměti nedostane stav „Nenačteno“.
   V pohledu načtených zachovej „V paměti“, backend, velikost, GPU
   a kontext. Podíl paměti na GPU neměř jako vytížení GPU.
   Při neúplném výpisu ponech potvrzené modely a vysvětlení mezery.
4. Odstraň prázdné sloupce a opakovaný vysvětlující odstavec.
   Přepnutí seznamu musí být viditelné. Správa, směrování a kvalifikace
   musejí zůstat dosažitelné ve všech šířkách. Ověř otevření nabídky,
   výběr i Escape a návrat focusu.
5. V `views/models_library_tests.rs` sleduj zejména přesné jméno,
   kliknutí na detail, dostupnost parametrů, kapacity a ořez dlouhého
   názvu. Při změně tabulky na řádky nahraď kontrolu starých hlaviček
   kontrolou skutečně viditelných hodnot a tlačítek ve stejném viewportu.
   Neodstraňuj kontrolu dostupnosti funkcí kvůli zelenému výsledku.

**01b. Vstupy pro kontrolu.** Tři tagy se stejným platným 64znakovým
hexadecimálním digestem v jedné rodině mají dát „3 tags · 1 weight set“
a „3 tagy · 1 sada vah“. Dva různé digesty znamenají dvě skupiny.
Jediný chybějící digest znamená neznámý celkový počet. Ověř také české
tvary pro 2, 4 a 5. Samostatně vyzkoušej 121 pojmenovaných řádků,
druhou stránku a hledání podle zařízení z poslední stránky.
Vstup 8 GiB, 6 GiB na GPU, kontext 32768 a podíl 0,75 musí ukázat
75 % umístění paměti. Samotné jméno bez měření nesmí vytvořit 0 MiB.
Kliknutí Benchmark předvyplní jméno, zachová dotaz a nic nespustí.

**01c. Výchozí důkaz.** Před změnou byl ve Windows vidět přechod
z načítání na 13 rodin a 18 variant s chybným „1 Weight sets“.
Šlo o vývojové okno připojené k dřívějšímu běžícímu Hubu.
Další průchody prováděj pouze s izolovanými daty. První změna řádků
měla 12/17 úspěšných kontrol. Pět selhání se týkalo přesného jména,
částečného inventáře, stránkování, ovladače parametrů a původních
sloupců. Aktuální výsledek zapisuj odděleně na konec tohoto oddílu.

**01d. Stav po opravě 13. 12. 2026.** Cílené `cargo test` s filtrem
`model_library` prošlo 17/17. Název je samostatný zalamovaný text,
parametry mají vlastní přístupný ovladač a paměť se zobrazuje v seznamu
načtených modelů. Testy nyní kontrolují hodnoty a akce místo odstraněných
hlaviček a otevírají nabídku na obou šířkách. Další krok je změřit
skutečný počet viditelných výsledků v izolovaném okně s deseti krátkými
názvy, zkontrolovat ovládání klávesnicí a porovnat s cíli 5 a 3.
Měření po této změně je uvedeno v 01e.

**01e. Druhá iterace podle skutečného okna.** Windows 125 %, deset
syntetických položek, výchozí angličtina. V 800 × 600 byly vidět tři
celé řádky, v 1200 × 760 čtyři. Vstup z Model statistics přes Tab a Enter
fungoval, ale k odkazu bylo potřeba 15 stisků Tab. Rozložení zabírá
šest pásů nad seznamem a opakuje Details i More details u každého názvu.

1. Odstraň rezervovanou výšku prázdné navigace v širokém okně. Ověř,
   že nástroje Overview a zkratka Vision review zůstaly dostupné.
2. Vedle jména ponech jen detail a srovnání výkonu. Zarovnej akce
   napříč řádky, u dlouhého jména zalom text. Kopírování a parametry
   přesuň do jediného detailu. U načtených zachovej viditelnou paměť.
3. Použij stejných deset položek a stejný pohled bez posuvu. Zkontroluj
   obě velikosti, počet celých řádků, umístění tlačítek a přístup
   k údajům o zařízení z výsledku hledání. U prázdného dotazu nesmí
   záhlaví zabrat většinu dostupné výšky.
4. Pro ostatní pohledy zopakuj kontrolu duplicit. Každá viditelná akce
   musí mít odlišný účel. Stejná akce v seznamu a detailu má smysl
   jen pokud je běžná v obou kontextech. Ukaž jeden reprezentativní
   průchod v každé šířce, kontroluj také změnu velikosti za chodu.

**01f. Druhá iterace, výsledek.** V širokém okně se již nevykresluje
prázdná navigační řada. Detail modelu převzal kopírování a parametry.
Po první úpravě bylo ze stejných deseti krátkých tagů vidět 3 a 5
celých řádků. Po zarovnání akcí a úpravě mezer byl v izolovaném
Windows okně při 125 % DPI vidět 4. celý řádek v 800 × 600 a 6. celý
řádek v 1200 × 760. Druhý vzorek měl pět krátkých a pět delších názvů,
po seřazení byl delší název vidět až v širokém okně. Ověřeno v EN
v tmavém režimu, přechod ze statistik přes Tab a Enter. Cílené testy
shell 36/36 a model_library 17/17. Přístup k parametrům po hledání
a předvyplnění benchmarku prokázány v egui testu. Novější kontrola
detailu, návratu a klávesové cesty je v úvodu.

#### 02. Rámec, přehled a provozní údaje

**Projekty a požadavky · oprava podle snímků uživatele.** Rozbalená skupina
zabrala šířku řádku a zatlačila stavy do pruhů širokých jedno písmeno.
Souhrn patří pod zavřenou skupinu, otevřená ukáže stavy u jednotlivých cest.
V obou seznamech zarovnat identitu a cestu vlevo, stav uprostřed, akce
vpravo. Pod 520 body obsahu přesunout akce pod údaje. Ve druhém seznamu
seskupit čas s výsledkem, zkrátit odkaz na stopu, technické údaje rozbalit
na celou šířku až na vyžádání. Ověřit dvě kopie se stavy čeká a pozastaveno,
HTTP 503 vedle 200, návrat na konkrétní požadavek a dlouhé české názvy.

Stav 14. 12. 2026 na pracovním masteru. Rozložení je ve zdroji
`home_global.rs` v `directory_row`. Pod 310 body se skládají i údaje.
Společný běh Přehledu a dvou kontrol editoru úloh prošel 56/56.
AccessKit při šířkách 800, 1063 a 1200 ověřil výšku obou stavů pod
55 bodů a absenci duplicitního souhrnu po rozbalení. Testy pokryly také
rozbalení detailu požadavku a přesnou volbu složky.

Vizuálně zkontrolováno v izolovaném okně Windows s eframe/Glow přes
`request_screenshot`. Dočasný program v ignorované složce sestavení volal
`Desktop::home` nad syntetickými daty se zvolenou kartou a otevřenou
skupinou. EN tmavý 1200 × 760 zobrazuje obě cesty Atlas, dva vodorovné
stavy a tři úplné požadavky (503, 200, 200). CZ světlý 800 × 600 řadí
seznamy pod sebe a zobrazuje „Před 45 s“. Při prvním průchodu byly vidět
dva celé požadavky a část třetího. Po odebrání obou podtitulků v úzkém
rozložení a úpravě mezer na 4 body jsou na stejných datech vidět oba
projekty, tři úplné požadavky včetně akcí a souhrn bez posuvu. Široké
rozložení si ponechalo oba podtitulky a souhrn již nemá vlastní kartu.
Zdrojový důvod čekání „GPU busy“ byl součástí syntetických dat.
Tento průchod nezahrnoval navigaci celé aplikace, interakce se službou,
125% DPI ani návrat ze stopy.

**02a. Odstraň souběžné navigace.** Začni v `shell.rs` u
`quick_label`, `shell_shortcuts` a `shell_dialogs`. Najdi větev
vykreslující `short`, `compact` a `narrow_heading`. Pro každou zkus
pohled v rychlých odkazech i mimo ně. V širokém okně používej seznam
sekce vlevo. V úzkém okně nech název a výběr pohledu. Neopakuj název
ve třech navigacích. Vyzkoušej hledání přes Ctrl+K, šipky, Enter,
Escape, Alt+vlevo/vpravo, přepnutí jazyka a numerickou zkratku při
editaci textu. Číslice v editoru nesmí přepnout pohled. Zkontroluj
také krátké široké okno 1200 × 600, kde dříve mizel název pohledu.

**02a – výsledek.** Přepínač pracovního pohledu a výsledku je v záhlaví.
Výběr období zůstává u příkazů, asynchronních úloh, pracovních příkazů
a přehledu modelů. Před finálním zvětšením mezery a odebráním podtitulků
inventářů prošlo 88 cílených testů. Po úpravách sestavení prošlo.
Ve Windows s deseti syntetickými tagy z 01f, EN a tmavým tématem při
125 % DPI se do 800 × 600 vešlo pět celých řádků a do 1200 × 760 osm.
Na širokém snímku překryla nápověda navigace část šestého názvu.
Přechod z Model statistics přes 15 stisků Tab a Enter je stále dlouhý.
Zbývá ověřit návrat k výsledkům klávesnicí přímo v okně i v češtině.

**02b – revize 13. 12. 2026.** Nový globální Přehled přepíná mezi
čtyřmi pohledy popsanými v úvodu. V izolovaném tmavém okně Windows
při 125 % v angličtině jsem přešel z Právě teď přes Spotřebu a odhady,
Projekty a požadavky a Diagnostické nástroje zpět. V 800 × 600 zůstaly
čitelné oba stavy modelů a důvod chybějícího počtu aktivních požadavků.
V 1200 × 760 jsou obnovení a zobrazení v horní liště. Následně jsem
sloučil prázdné grafy a čtyři nedostupné počty API do jednoho hlášení
pro každou skupinu. Sada 248 cílených kontrol pokrývá také přechody
bez nového načítání, oddělené ceny, nulový počet inferencí bez seznamu
modelů a zachování přesných cílů. Naplněné okno nové revize v češtině
a ve světlém režimu zbývá zkontrolovat.

**02b – před rozdělením na čtyři pohledy.** V globálním online Přehledu
jsou rozsah a stav u nadpisu, pod nimi výběr projektu, adresář a historie
požadavků. Aktuální práce je před odhady, grafy a adresářem. Hodnoty
modelů a odhadů mají společné sloupce bez pěti vnořených rámečků.
V izolovaném nativním okně Windows, EN, tmavý motiv, 125 %, 800 × 600
se po zkrácení záhlaví posunul nadpis aktuální práce z y ≈ 568 na 473
fyzických pixelů. Bez posunu je čitelné celé upozornění na chybějící
údaj API při dvou nulách plánovače. Ověřeno po návratu z 1200 × 760.
Prošlo 71 cílených testů (`overview_`, `home::`) a offline debug build.
Další kontrola ve stejném okně s jedním požadavkem API a jednou
čekající úlohou, EN a CZ. U počítadel je bez posunu vidět načtený
`resident-qwen`, použitý `used-llama`, sedm volání a období od restartu.
Při 800 × 600 je po zarovnání hodnot a zkrácení vysvětlivky čitelný
celý první záznam včetně stáří. Fronta je pod hranou okna. Jde o
syntetická data, nikoli o běh modelu.

V češtině s jedním požadavkem a osmi čekajícími úlohami při 1200 × 760
bylo původně záhlaví posunuté doprava a šest hodnot sloučených do první
buňky. Po opravě sdílejí záhlaví a řádky šířky sloupců bez vodorovného
posuvu. Ověřeny tři celé záznamy, včetně zalomeného důvodu a tlačítek.
Všech 72 cílených testů prošlo, včetně porovnání levé hrany záhlaví
a hodnot ve všech šesti sloupcích s tolerancí jednoho bodu.
Čas čekání ukázal pomlčku. Při syntetickém vstupu `wait_ms=320` před
serializací vrátil GET u `scheduler.pending_jobs[0]` pouze `agent`,
`model` a `wait_reason`. Předáno Core 00. Ověřit přechod do fronty.
V úzkém okně CZ se po odstranění prázdných polí z prvního záznamu
vejde i začátek následující úlohy. Zdroj plánovače používá při chybějícím
zdroji hlášeného agenta. Windows UI Automation v izolovaném okně
800 × 600 vyvolala tlačítko Zobrazit seznam. Cíl Aktivní požadavky
zobrazil jediný očekávaný řádek se stářím 1200 ms. Jde o přechod do
seznamu bez ID, přesná stopa zůstává samostatnou kontrolou.

**02b → Core 00, otevřeno.** V izolovaném `tools.desktop_smoke.isolated_hub`
vložit před původní `Handler._send` do `/api/live/status` tři řádky
`observability.active_requests` s `request_id`, `trace_id`, `agent`,
`action`, `model` a `age_ms`. Při GET chyběla obě ID ve všech třech
řádcích, zbývající čtyři klíče dorazily. Kliknutí v okně otevřelo
seznam aktivních požadavků. Neodvozovat ID z názvu, času ani pořadí.
Pokud Core zpřístupní povolené ID, znovu ověřit kliknutí na druhý ze
dvou podobných řádků a filtr přesného požadavku v běžícím okně.

**02b. Uspořádej Overview.** V `views/home.rs` zjisti, které bloky
vkládá `views/home_global.rs`. Nejdřív jeden krátký stavový řádek
s dostupností, počtem běžících a čekajících záznamů, potom načtený
model a poslední doložená inference. Při degradaci zobraz konkrétní
problém a akci kontroly zdraví i v češtině. Pod řádkem následuje
aktuální práce, poté grafy a provozní bilance. Nevkládej záložku,
kterou by uživatel musel otevřít pro základní odpověď.

- V `current_work` rozliš požadavky API a běžící i čekající scheduler.
  Ukaž zdroj, čitelnou akci, model, čekání, dobu práce a známý důvod.
  Pro známé akce použij existující `known_request_action_label`.
  Stáří požadavku nesmí být prezentováno jako čas výpočtu.
- Vyzkoušej dvojice API/scheduler 0/0, 0/chybí, chybí/0, 2/chybí
  a 0/7 při jediném vráceném řádku. Jen úplné nuly opravňují hlášení
  o prázdném stavu. V `summary.rs` porovnej `inflight`, `queued`
  a dostupné explicitní celky s náhledem. Nula je platná hodnota.
  Počet zobrazených řádků vždy označ zvlášť. Propojené API a scheduler
  záznamy nesčítej jako unikátní úlohy.
- Vyber druhý ze dvou současných požadavků se stejným názvem.
  Ověř stejný `request_id` ve stopě. Bez ID otevři správný seznam.
  Zpět musí obnovit původní kontext včetně období a posuvu.

**02c. Grafy a analýza rozhraní.** U každého grafu napiš metriku,
jednotku, časové okno a čas posledního pozorování. Prázdná řada
vysvětlí nedostupnost, jeden bod ukáže hodnotu bez trendu. Pro rychlost
použij doložené intervaly. Restart čítače nesmí vytvořit záporný provoz.
Při výpadku vzorků nech mezeru. U historie přiznej starší období.

V `views/requests.rs` a `records.rs` vytvoř testovací seznam s jedním
nepoužitým záznamem, jedním rychlým, jedním pomalým a jedním pomalým
s příznakem selhání. Očekávej 3 aktivní, 1 nepoužitý, 2 pomalé,
1 chybující. Přidej historickou chybu rychlému bez příznaku
`issues:failing`. Počet chybujících musí zůstat 1. Klikni na každý
souhrn a porovnej období, projekt, typ API/MCP, řádky a žebříčky.
Filtr použij před výběrem prvních pěti. Monitorování nesmí navyšovat
práci agenta. Neresetuj živá počítadla.

**02c – přechod z Přehledu.** Použité, Nepoužité, Pomalé a Chybující
otevřou příslušnou skupinu se zrušeným starým hledáním a typem. Obecný
odkaz vrátí všechny položky. Počty platí od vynulování statistik, volba
období grafů je nemění. Dříve Přehled četl globální součty i při výběru
projektu. Adaptér nyní pro oba pohledy sestaví tutéž adresu a nedostupný
kořen nesmí rozšířit na všechny projekty. 17 testů adaptéru zahrnuje
projekt s mezerami, diakritikou a znakem & pro obě období grafu.

Test kliknutí v egui pokrývá čtyři uvedené položky a všech pět odkazů,
historickou chybu bez aktuálního příznaku i omezení žebříčku typem a
textem. V samostatném českém okně s pěti syntetickými řádky při 125 %
původně nebyl při 800 × 600 vidět žádný výsledek. Po úpravě byly vidět
oba chybující řádky gamma-broken a delta-both. Oba byly také v žebříčku
odezvy i provozu. Odkaz Pomalé z Přehledu otevřel beta-slow a delta-both
v pořadí podle p95 (6300 a 5900 ms). Jde o vývojářský průchod bez
projektu, s odpovědí vloženou do izolovaného serveru. Jeho skutečná
odpověď před vložením obsahovala chybu. Žádné statistiky se nemazaly.

V posledním sestavení prošlo 142 cílených testů desktopu. V českém
okně 1200 × 760 jsem u delta-both otevřel detail s oběma příznaky,
10 voláními, 5 selháními, 50 % úspěšností a p95 5900 ms. Escape
zachoval skupinu Pomalé a sestupné řazení p95. Po rozbalení obou
žebříčků a zadání „delta“ zůstala v každém jediná položka delta-both
a součet ukázal 1 z 5. Skutečné počty za konkrétní projekt zbývá
ověřit na izolovaném serveru s dostupnou telemetrií.

**02d. Úspory.** Najdi stávající výpočet a zvolený cenový profil.
Pro každý scénář ukaž podepsaný vstup, výstup a čistý součet. Převzatou
režii neodečítej podruhé. Příklad −30 a +65 dává +35 tokenů. Příklad
−100 a +40 dává −60. Peněžní výsledek může mít jiné znaménko kvůli
odlišným sazbám. Cache uváděj odděleně. Při `incomplete` zachovej
tokeny, skryj nedoložené částky včetně cache a vysvětli chybějící ceny.
Přepni profil a ověř oba scénáře. Nemíchej do nich globální částku.

#### 03. Požadavky, aktivita a detail stopy

**Historie telemetrie · 15. 12.** Historie požadavků čte pouze HTTP.
Pro výsledek pokusu modelu otevřít Historii měření. Na časové ose
`telemetry_queries.py` pro `stage/inference_attempt` poskytuje
`attempt_status`, `attempt_transport_success` a případně `attempt_error_type`.
`records.rs::telemetry_outcome` čte výsledek modelu, `inspector.rs` odděluje
přenos. Timeout může znamenat selhání přenosu a neznámý výsledek modelu.
Události v detailu stopy mají vlastní formát (`debug_traces.py`, seq, čas,
typ a payload). Nepřidávat do nich pole časové osy podle shodného ID.
V izolovaném okně zbývá ověřit čtení stejného pokusu v řádku i detailu.

**03a – kontrola vstupu z Přehledu, 13. 12. 2026.** V okně CZ položka
Zobrazit všechny požadavky otevřela Historii požadavků. Izolovaný Hub
vrátil z `/api/telemetry/timeline` chybu vypnuté telemetrie. Pod varováním
zůstaly prázdné filtry bez přímé cesty do nastavení. Oprava rozlišuje
tuto chybu a úspěšnou odpověď s `enabled=false`. Při chybě zachovává
popis, varování a ruční obnovení. Přidává přechod do nastavení a vynechá
prázdný pracovní prostor. Při vypnutém záznamu s dostupnou historií
ponechává její ovládání. Test celé plochy egui po stisku tlačítka ověřil
načtení Nastavení se zaměřením na telemetrii. Záznam se sám nezapíná.
Po sestavení znovu ověřeno v nativním okně CZ 800 × 600 při 125 %.
Odpověď `detailed_diagnostics_disabled` zobrazuje varování a tlačítko
Otevřít nastavení telemetrie na první ploše. Prázdné filtry zmizely.

Stav, akce, období a reset zůstávají na ploše. Řazení, počet řádků,
přesná akce a ruční zadání ID jsou rozbalovací. Ovládání stránek je
viditelné při existenci dalšího kurzoru nebo cesty zpět. Prošlo 134
cílených testů včetně výchozího a rozbaleného stavu, řádků bez ID,
selhání s HTTP 200, posunu dlouhé historie a českého času. Offline
sestavení prošlo.

V izolovaném českém okně se stejnou sadou deseti syntetických HTTP
výsledků bez přeneseného ID se po odstranění duplicitního panelu
Období metrik vešlo při 1200 × 760 pět celých řádků místo tří,
při 800 × 600 jeden místo žádného. V obou velikostech otevírá detail
název akce. Je vidět rozdíl mezi dokončenou a neúspěšnou operací při
stejném HTTP 200. Model a čas jsou čitelné přímo v řádku. Chybějící ID
nevyplňovat a nenabízet nefunkční stopu. Zbývá průchod do druhé stopy
s povoleným ID v nativním okně a hustší úzké rozložení.

**03a – filtrování a návrat.** Ve skupině Model, projekt, agent a trasa
lze zadat části názvů bez ohledu na velikost
písmen. Projekt se hledá v názvu nebo kořeni, trasa v poli route nebo
action. Všechny vyplněné podmínky musí sedět na stejný řádek. Číslo
u skupiny udává počet aktivních polí. Reset zruší i tyto podmínky
a vrátí nejnovější stránku. Zkratka chybujících požadavků z Přehledu
také zahazuje předchozí omezení.

Render test se dvěma podobnými řádky uspořádá tlačítka podle svislé
polohy. Ověří, že druhé leží v řádku Selhalo při HTTP 200, klikne na
něj, zkontroluje přesné ID ve stopách, vrátí se a zkontroluje hledání,
agenta, akci, limit 50, kurzor 700 a historii stránek 0 a 800. Vpřed
obnoví ID druhého požadavku. Izolovaný GET timeline stále vracel řádky
bez ID, proto toto není důkaz průchodu přes celý nativní klient.

Při změně projektu nebo instalace se filtry a stránkování vynulují.
Úspěchy na pozadí mají sbalený souhrn. Chyba nebo nejasný výsledek
ponechává výpis rozbalený. Prošlo 135 cílených testů a offline sestavení.
V izolovaném českém okně při 125 % byla pole po rozbalení nestejně
vysoko. Po opravě jsou všechna čtyři viditelná ve dvou zarovnaných
řadách při 800 × 600 a v jedné při 1200 × 760. Samotné vyvolání
Expand nestačilo, po zaměření záhlaví fungoval mezerník.

Ruční hledání ID, řazení a velikost stránky nyní tvoří druhou skupinu.
Otevření jedné sbalí druhou a zachová vyplněné hodnoty. V izolovaném
českém okně Windows při 1200 × 760 a 125 % jsem zadal do pole Model
„FAIL“. Z deseti syntetických požadavků zůstal jeden s modelem
`failed-model`, dobou 131 ms a výsledkem Selhalo. Po sbalení skupiny
jsem otevřel detail, Escape vrátil jedinou shodu i počet aktivních
filtrů. Obnovit filtry vrátilo všech deset záznamů. Tento průchod
ověřil detail řádku, přechod na stopu nadále vyžaduje dostupné ID.

Po opravě detailu prošlo 150 cílených testů a offline sestavení.
Při opakování přes Přehled v českém okně se syntetickou historií byl
vidět název Nástroje repozitáře, červené Selhalo, zvlášť Stav HTTP 200,
model, 131 ms, agent, Před 1 dnem a Nalezeno v mezipaměti – Ne.
Chybějící nebo neplatný příznak mezipaměti se vynechá. Trasa a důvod
přeskočení byly ověřeny v testu projekce, v okně pro ně nebyla data.
Server měl podrobnou diagnostiku vypnutou, testovací proces poskytl
syntetickou odpověď před standardním zpracováním HTTP. Skutečné načtení
historie s diagnostikou a přechod na správnou stopu zbývá ověřit.

**03a. Historie.** V `views/requests.rs` odděl běžný řádek od správy
historie. Vpředu lid­ský název, výsledek, čas a model, na konci akce
Stopy. Celé ID, přesnou trasu, projekt a data volání nech v detailu.
Viditelné hledání a výsledek doplň skupinou pro model, projekt, agenta,
endpoint a období. U filtru nad jednou stránkou výslovně uveď rozsah.
Při resetu se vrať na nejnovější stránku. Zadej dvě stejné operace
s různými ID. Jedna vrátí HTTP 200 s neúspěchem operace, druhá úspěch
z cache. Výsledky i cílové stopy musí zůstat různé.
Při vypnuté telemetrii místo nefunkčních filtrů přednostně nabídni
přechod k nastavení a upozornění na citlivý obsah. Funkci sám nezapínej.

**03a · endpoint vedle hlavních filtrů, 14. 12. 2026.** Historický HTTP
dashboard měl vyhledávání, endpoint, stav, období a reset v jedné zalamovací
liště. Desktopový výběr `Actions on this page` byl skrytý v rozbalených
filtrech. Stávající ovladač je nyní vedle All/Failures, stavu a období; na
úzké šířce se zalamuje. Model, projekt, agent a route zůstaly v rozbalených
filtrech. Počet u `All actions` dál označuje pouze řádky načtené na aktuální
stránce, ne globální součet. EN/CZ render test při 390 a 1200 px ověřuje
dostupnost, absenci duplikátu, počet řádků a reset bez změny projektu.
Test přidán; společný build/test čeká na větší celek. Nativní okno nebylo
po této změně vizuálně ověřeno.

**03b. Detail.** V `trace_workspace.rs` seřaď výsledek, čas, skutečnou
trasu, důvod vyřízení, kroky, dostupné vstupy/výstupy a technická data.
U neúspěšného 422 s 619 vstupními a 638 výstupními tokeny zachovej
oba kanály i při existenci celku 1257. Nevykazuj spotřebu jako úsporu.
U RAG zobraz pořadí, úryvek, skóre a umístění podle dostupnosti.
Odliš textové hledání, nedostupnou tvorbu embeddingu a starou verzi
indexu. Obnovu nabídni jen pro jednoznačný projekt přes existující
ovládání projektu. Samotné vyhledání nic nepřeindexuje.

**03c. Živý proud.** V `views/activity.rs` a `main.rs` ověř dva nezávislé
kurzory. Nejdřív odhal další již načtené řádky. Starší stránka používá
`before`, nové události `after`. Po příchodu nového záznamu během čtení
historie nesmí odskočit posuv. Ověř filtr, ruční zastavení sledování
a skok na nejnovější. Vyzkoušej serverový limit 5 při požadavku na 50,
prázdné pole, chybějící pole, překryv stránek a reset číslování.
Při sekvencích 101 a 102 a dodání 100 po 3 MB může místní limit 8 MB
vyřadit 100. Vysvětli místní limit a zabraň opakování téhož dotazu.
Neoznačuj to za konec historie serveru. Po resetu zruš starý příznak
vyčerpání. Interní či nepředané události nesmí vypadat jako výstup.

**03c – průběžná kontrola.** V českém izolovaném okně 800 × 600 při
125 % původně nebyla bez posunu vidět žádná z pěti zkušebních událostí.
Stav služby je nyní rozbalovací, zdroj a typ události mají společné
rozbalení a druhá obnova i rám Akce zmizely. Nad posuvem zůstává
Sledovat nejnovější nebo Pozastavit. Posun a otevření starší stránky
zastaví sledování. V úzkém okně má záznam dva řádky, v širokém tabulku.
Název otevírá samostatný detail vybrané události. Surová pole zůstávají
v technickém detailu.

První nativní průchod se syntetickými daty vrátil 6–10, potom 1–5
přes `before=6` a nové přes `after=10`. Po doplnění zůstalo nesprávné
varování o mezeře. Oprava používá skutečně uchované sekvence po omezení
velikosti. Test pokrývá vyřazené řádky, díru uprostřed i úplné doplnění.
Další render test ověřil kolečko, zachování filtru selhání, pozastavení
a polohu tlačítka pro návrat nahoře.

Opakování po opravě v izolovaném českém okně Windows při 125 %
potvrdilo `after=0`, `before=6`, poté `after=10`, `11` a `12`.
Při 800 × 600 po doplnění bylo zobrazeno 10 z 10, dva celé řádky
a začátek třetího. Varování zmizelo. Po obnovení sledování a ručním
pozastavení bylo 13 z 13. Otevření prvního řádku vedlo na Nástroje
repozitáře, 93 ms, agent demo. Escape vrátil pozastavený seznam se
stejným prvním řádkem. Výběr druhého
ze dvou podobných selhání po odfiltrování úspěchu ověřil render test
při šířkách 650 a 1100. Po návratu ověřil také focus na původním odkazu
podle jeho polohy. Test příjmu odpovědi vrátil sekvenci 11 po zastavení
na 10. Seznam i kurzor zůstaly na 10, další čtení přijalo 11 právě
jednou. Po těchto změnách prošlo 55 cílených testů a offline sestavení.
Návrat focusu i doběhnutí rozpracovaného požadavku jsou zatím ověřeny
jen testem. Nativní průchod používal izolovaná data, ne instalaci.

**03c · hranice místní historie, stav 14. 12. 2026.** Aktuální zdroj
rozlišuje vyčerpanou serverovou historii, opakovanou stránku a stránku,
kterou po stažení vyřadil místní limit 8 MB. Poslední stav ukáže vysvětlení
„server vrátil starší události, ale místní limit je neuchoval“ a skryje
opakované načtení stejného kurzoru; reset číslování i nová odpověď příznak
vynulují. `activity_paging_reports_when_local_byte_limit_discards_older_page`
ověřuje konkrétní sekvence 101–102 a vrácenou 100 o velikosti 3 MB.
Test prošel v posledním společném běhu 1 086/1 086 povinných testů.
Skutečný vzhled tohoto upozornění v běžícím okně zůstává neověřený.

### Podrobné kroky 04–07

#### 04. Projekty a indexy

**04a. Seznam.** V `views/projects.rs` sleduj vznik řádku od registrovaného
kořene. Vytvoř v dočasném prostředí dva různé kořeny se stejným posledním
jménem, třetí nedostupný a čtvrtý ve fázi indexace. Započítej zvlášť
index bez registrovaného projektu. Očekávej čtyři registrované položky,
pokud je zdroj vrací všechny, a žádnou vytvořenou cestu pro samotný index.

**Průchod do znalostí, 15. 12.** Ve vývojovém Hubu s pozastavenou
indexací použít dvojici alpha/Shared a beta/Shared. Vyhledat Shared,
porovnat odlišující cesty a otevřít Znalosti přímo u beta. Ověřit,
že cíl rozpozná uživatel už před úpravou. Náhled musí uvést celý
kořen a samostatně identitu záznamu. Dlouhá cesta se nesmí zalamovat
po písmenech v úzkém zbytku řádku. Při návratu ověřit dotaz i fokus.
U dvou výsledků se stejným názvem ponechat rozlišující identitu
viditelnou i bez myši. Oddělit prokázaný výběr od ověření zápisu
a konfliktu revizí. Všechny zápisy omezit na dočasný projekt.

**Ověřený výběr a zápis.** Nativní okno eframe s řízeným vstupem,
CZ 1000 × 700, dočasný profil a lokální Hub s deseti registracemi.
Přednastavený filtr Shared ponechal dvě složky. Tlačítko Znalosti
u beta otevřelo správnou cestu. Zpět vrátilo Shared a fokus řádku.
V samostatném průchodu dotaz Shipping a Enter vrátily dvě deklarace
se stejným názvem. U obou bylo vidět ID. V editoru druhé položky
se po doplnění „2026“ ukázala původní i nová hodnota vedle přesné
cesty a ID. Po úpravě rozložení se celé porovnání a uložení vešlo
bez posunu. Po potvrzení nové hledání ukázalo změnu pouze u policy-west.
Čtení čtyř záznamů z úložiště potvrdilo nezměněný policy-east a obě
položky projektu alpha. Cílená sada před závěrečnou úpravou lokalizace
a zpřesněním rozpoznání potvrzované operace prošla 14/14.

**Konflikt.** Po náhledu změnil druhý zapisovatel tutéž deklaraci
v dočasném projektu beta. Desktop po potvrzení odmítl starou revizi,
zachoval návrh a po obnovení katalogu ukázal obě hodnoty vedle sebe.
Kontrola úložiště našla změnu druhého zapisovatele a tři nezměněné
kontrolní záznamy. V tomto průchodu byla na obrazovce dvě tlačítka
Obnovit katalog. I po úspěšném čtení zůstávala výzva k obnovení.
Po opravě nový průchod v okně potvrdil jedinou akci Obnovit katalog,
zachovaný návrh před obnovou a pokyny pro výběr polí po načtení.
Obě verze i akce se vešly bez posunu. Původní odpověď zůstala
v podrobnostech. Cílené testy konfliktu prošly 2/2. Nový zápis
po ručním výběru polí a obnova při neznámém výsledku zápisu
nebyly součástí tohoto průchodu.

1. Nahoře nech hledání, počet shod, otevření složky a pojmenované
   ovládání indexace. Nastavení konkrétního projektu patří do jeho detailu.
2. V řádku zobraz jméno, nejkratší rozlišující část cesty, stav, fázi
   a jeden průběh. Pro dlouhé cesty zpřístupni celý text i klávesnicí.
   Pracovní kopie seskup jen při doložené společné identitě.
3. Při celkovém průběhu 65 % a 5694 z 5695 souborů v jedné fázi
   nezobrazuj vedle sebe 65 % a zaokrouhlených 100 %. Ponech 65 %
   a počet souborů popiš s názvem fáze v detailu. Když celkové procento
   chybí, zobraz fázi a známý počet bez odhadovaného dokončení.
4. Otevři druhý stejnojmenný projekt, přejdi přímo do znalostí a ověř
   přesnou cestu v cíli. Vrať se k původnímu filtru. U ztracené cesty
   zobraz možnost zvolit jinou složku. Zamez automatickému opakování
   stejného dotazu a zápisům do jiného projektu.

**04a · Průběžná kontrola 13. 12. 2026.** V izolovaném českém okně Windows
při 125 % měly obě kopie Shared původně stejný konec cesty. V okně
800 × 600 byly vidět dvě celé karty. Po úpravě se vešly tři a cesty
obsahovaly rozlišující složku alpha nebo beta i při hledání. Čtyři
syntetické registrace zahrnovaly nedostupnou složku a indexaci na 65 %
s 5694/5695 soubory ve fázi indexu kódu. Na kartě bylo jediné procento.

V okně 1200 × 760 zadej beta, otevři Znalosti přímo z řádku Shared
a porovnej celou cestu v přístupném názvu přepínače projektu. Ověřeno
pro beta, v záhlaví bylo vidět rozlišení kopie. Zpět vrátilo jeden
výsledek, dotaz beta a označení aktuálního projektu. Test
`project_knowledge_back_restores_only_global_query_in_new_scope` ověřuje
i odstranění staré odpovědi a historie předchozího projektu. Po následné
úpravě šířky pruhu a filtru zastaralých chyb prošlo 100 cílených testů.
V novém sestavení při 800 × 600 zůstaly viditelné tři celé řádky
i skupina chybějících složek. U ztracené složky Lost byly otevření
a Znalosti nedostupné. Akce Vybrat jiný projekt otevřela výběr
registrovaného projektu s kurzorem v hledání. Escape výběr zavřel.
V okně 1200 × 760 Enter na zkrácené cestě beta rozbalil její celý
kořen přímo v řádku, zatímco cesta alpha zůstala zkrácená.
Přeregistrace složky ani změna dat se neprováděla.

**04b. Search workspaces.** Ve `views/models.rs` najdi ovládání
odpovídající webovým `ragWorkspaceSearch` a `ragWorkspaceStateFilter`.
Dej název, dostupnost kořene, stav indexu a počty souborů do společného
řádku. Zpracuj pole dostupnosti jako ano, ne a nezjištěno. Bez času
ověření neodvozuj datum z času požadavku ani poslední indexace.
Vyzkoušej tři stránky 10 + 10 + 5 a filtr se dvěma shodami na druhé.
Ukaž dvě shody na načtené stránce odděleně od rozsahu 11–20 z 25.
Ověř návrat na předchozí stránku a reset filtru. Obsluhu indexů
nepřesouvej na druhé místo v aplikaci.

**04b · Kontrola na syntetických datech.** Ve webové verzi
`02e052d6` spojoval `dashboard_rag.ts` (řádky 23–35) vyhledávání,
stav a tabulku s odděleným ověřením kořene. V českém desktopu při
800 × 600 a 125 % byl vidět jediný celý řádek a slovo Soubory se
lámalo uprostřed. Po úpravě se vešly tři celé řádky. Ověřeno včetně
neregistrovaného indexu s 869 soubory a 3236 částmi, bez fiktivní
cesty nebo času ověření. Počty souborů a částí mají vlastní sloupce.

Původní posun o 100 přeskakoval obsah při menší vrácené stránce.
Další nyní pokračuje za posledním vráceným řádkem, Předchozí používá
limit odpovědi. V izolaci vracel Hub na požadavek s limitem 100
stránky po deseti. Ověřené posuny byly 0, 10, 20, 10. Filtr demo
na druhé stránce našel Demo12 a Demo15, celkový rozsah zůstal
11–20 z 25. Zrušit filtry obnovilo stránku bez změny pozice.
Na poslední stránce se zobrazilo 21–25 z 25 a Další bylo nedostupné.
Prošlo 142 cílených testů včetně rozlišení rozsahu a počtu shod.
Po posledním rozšíření pole filtru proběhl znovu průchod v okně.
Ověření proběhlo s upravenou odpovědí dočasného serveru, bez zásahu
do nainstalovaného Hubu nebo skutečných indexů.

Zdroj nyní uvádí počet shod jen v načtené stránce a odděluje jej od rozsahu
stránky. `Last verification` zobrazí pouze čas vrácený u workspace; živá
odpověď 26 řádků žádný čas neobsahovala. Regrese počtu shod i neznámého času
byly součástí posledního běhu `views::`. V tomto průchodu nebyla načtena
živá inventura ani otevřeno nativní okno Search workspaces.

#### 05. Úkoly, plán a koordinace

**05a. Čtení a výběr.** V `views/tasks.rs` a `work_board.rs` zachovej
čtení konkrétního projektu. Bez kořene nabídni výběr registrované složky.
Globální přehled úloh a incidentů vyžaduje nový kontrakt pro čtení.
Nevytvářej jej jednotlivými dotazy do všech projektů. Výběr se nesmí
změnit podle shody názvů. Ověření rozsahu je níže.

- Výchozí seznam obsahuje název úlohy, projekt, stav, překážku a další
  akci. Detail obsahuje popis, kritéria, vlastníka, důkazy a běhy.
  Rozliš deklarované dokončení od doloženého ověření. Ve formuláři
  zobraz jen pole pro aktuální operaci. Zachovej existující pravidla
  kritérií a revizí. Při neplatnosti přesuň focus na první chybné pole.
- Ze seznamu vybraného projektu otevři úlohu B, ulož rozepsaný text do stavu
  formuláře, přejdi na plán a vrať se. Ověř ID B, kořen, rozepsaný
  text a původní filtr. Pokud se serverová revize změnila, nabídni
  načtení aktuálního stavu a ponech místní text k porovnání.
- V přehledu plánu zobraz název, číselný postup a první blokátor.
  Po kliknutí otevři správnou kartu. U částečné odpovědi nesmí
  neúplný počet znamenat úplný plán. Filtr desky nesmí měnit jmenovatel
  celkového postupu. Ověř přepnutí kompaktního režimu a návrat z běhu.

**05a · Ověření rozsahu.** Na izolovaném serveru vrátily GET
`/api/agent-state/tasks` a `/api/agent-state/incidents` bez kořene
400 s chybou `root_required`. Také POST pro výpis incidentů vyžaduje
kořen. S cestou do dočasné složky vrátily stejné operace úspěšně
prázdné seznamy. Zobrazení výběru projektu proto zůstává. Založení
úlohy vyžaduje navíc stabilní identitu a sdílené projektové úložiště.
Pouhé čtení prázdné složky neprokazuje připravenost zápisů.

Webový `dashboard_tasks_memory.ts` (řádky 36–37) zpřístupnil ID
v detailu. V českém desktopu při 800 × 600 měly dvě karty s názvem
Opravit import výkresu původně i shodný přístupný název. Nově je u
takových dvojic vidět ID přímo v seznamu a obsahuje ho i název pro
čtečku. Stav se vejde vedle názvu. Při blokaci se zobrazila překážka
i odlišný další krok. Syntetický seznam bez uložených úloh skončil
při načtení detailu 404, proto ho lze použít jen pro kontrolu vzhledu.

**05a · Návrat do editoru.** V samostatném dočasném projektu beta
se sdíleným úložištěm vznikly přes API dvě úlohy se stejným cílem
a různými kritérii. Výběr B podle vráceného ID načetl detail B.
Původně se po přechodu do Plánů a Zpět ukázal uložený detail a koncept
zůstal skrytý. Po opravě v českém okně 1200 × 760 zůstala otevřená
úprava B, viditelný text doplněný o `draft`, popis Testovací úkol B
i označení Neuložený koncept. Bez odeslání úpravy. Prošlo 147 cílených
testů včetně návratu s filtrem a ponechání zavřeného editoru zavřeným.
Po posunu začátku formuláře proběhla nová kontrola v okně.
**05a. Plány a návrat ke konceptu.** V českém nativním okně při 125 %
před úpravou nebyl v 800 × 600 bez posunu vidět ani první plán.
Bez výběru teď zůstávají filtry a vytvoření plánu. Stránkování se objeví
jen při možnosti návratu nebo hlášeném pokračování. Neúplný výsledek
musí zůstat označený. Vyhledávání na serveru a lokální filtr Ctrl+F
lze zrušit společně, bez změny velikosti stránky.

Ověřeno na dočasném projektu B v izolovaném Hubu. Prázdný seznam v 1200 × 760
ukázal jednu zprávu a možnost založení. Po založení plánu přes API,
přidání dvou úkolů a obnovení byl v 800 × 600 vidět řádek „Import výkresů“,
stav Aktivní a počet 2. Seznam neobsahuje stavy úkolů. Teprve detail
z plan_get ukázal v 1200 × 760 označeno jako hotové 0 ze 2, jednu překážku,
úkol „Kontrola vstupu“, „Chybí vzorový výkres“ a „Doplnit testovací data“.
Překážku a další krok vždy vybírej ze stejného úkolu. Označení v plánu
nedokládá ověřené dokončení práce.

Z editoru druhého stejnojmenného úkolu přejdi na Plány, otevři uvedený
plán, stiskni Esc a Zpět. Ověřeno v okně, že se vrátil editor úkolu B
s neuloženým koncem cíle „draft42“ včetně číslic z numerické klávesnice.
V dalším průchodu v 800 × 600 byly současně vidět oba plány „Import
výkresů“ s rozlišením plan_alt (0) a plan_import (2). Volba druhého
načetla přesně plan_import. I v malém okně byly bez posunu vidět
překážka a další krok.

V izolovaném českém okně 1200 × 760 dotaz „zzzero“ změnil počet plánů
ze dvou na nulu. Jedno kliknutí na Zrušit filtry plánů obnovilo oba
řádky od pozice 0 s limitem 100. Po otevření druhého plánu a zavření
detailu změnil druhý klient přes API s očekávanou revizí pouze úkol
task_scan. Načíst podrobnosti výběru vrátilo stejný plán v nové revizi.
V okně se společně změnily texty na „Nový výkres není čitelný“ a
„Připravit nový soubor“. Tento průchod ověřuje opětovné čtení.
Konflikt při ukládání rozepsaného plánu vyžaduje samostatnou zkoušku.

**15. 12. · Návrh při změně revize.** Při zamítnutí zápisu ponechat
rozepsaná pole viditelná a nabídnout načtení aktuální verze bez ztráty
návrhu. Při chybě čtení nesmí zmizet rozpracovaný text. U úspěšného
čtení ověřit přesný plán, případnou úlohu a revizi. Teprve pak nabídnout
výslovné nahrazení návrhu načtenou verzí. Nepřenášet změny automaticky
do jiné revize. V izolaci změnit tentýž plán po otevření a před
potvrzením editoru, porovnat s novým čtením. Při neznámém výsledku
netvrdit, že nic nebylo uloženo.

**15. 12. · Úklid Plánů podle nativních snímků.** Seznam má před
prvním plánem tři řádky ovladačů, dva popisky až za volbou. Sjednotit
směr čtení, vytvoření přesunout k hledání, zachovat stránkování i filtry.
U potvrzení změny plánu ukázat název a upravená pole v jazyce aplikace,
celou cestu a přesný cíl. Prázdné ID úlohy neukazovat u změny plánu,
revizi zpřístupnit pod technickými údaji. U skutečného konfliktu skrýt
dlouhé otisky pod detailem, v editoru ponechat jednu jasnou cestu k obnově.
U prázdného plánu stačí jediný stav a zpráva o chybějících úkolech.
Vynechat druhou kartu Aktivní a samostatný blok 0 / 0. U plánu s úkoly
ponechat postup, blokace a přístup ke všem úkolům.

**15. 12. · Nativní konflikt plánu, CZ, 1000 × 700 při 125 %.**
V izolovaném projektu alpha byl v seznamu otevřen Import CAD. Detail
ukázal jediné Aktivní a zprávu o prázdném plánu bez 0 / 0. Po rozepsání
názvu Import CAD 42 uložil druhý klient popis Another editor. Potvrzení
v okně ukázalo složku, ID plánu, nový název a sbalené technické údaje.
Server starou revizi zamítl. Načtení aktuálních podrobností zobrazilo
uložený název a popis nad stále rozepsanými poli Import CAD 42 a Test input.
Až výslovná volba zahodit koncept převzala Import CAD a Another editor.
Samostatné čtení potvrdilo nezměněnou revizi druhého klienta. Toto ověřuje
konflikt názvu a popisu plánu. Samostatnou úlohu a nedostupný server
ještě v tomto okně neprověřuje.

**Cílená kontrola této změny.** Ve společném běhu pro incidenty,
konflikty a detail plánu prošlo 24 z 25 kontrol. Test prázdného plánu
čekal interní `active` místo zobrazovaného `Active`. Po opravě očekávání
prošlo všech 20 kontrol navigace plánu a 1 kontrola detailu včetně
prázdného stavu. Následně zkráceno upozornění před načtením revize
a upraven výpočet místa pro zalomení filtrů. Celá sada nebyla spuštěna.

Editor úkolu má nad posuvným obsahem jedinou volbu Zavřít editor
a indikaci neuloženého konceptu. V dočasném projektu B při 800 × 600
a 125 % vloženo „draft42“ do cíle druhého úkolu. Zavřít editor vrátilo
smlouvu s volbou Obnovit koncept úlohy. Po obnovení, Esc a druhém
obnovení zůstal text na stejném místě v cíli úkolu B. Tím není
ověřena obnova po restartu. Následně byl z detailu úkolu odstraněn
vstup do filtrů seznamu „Rozbalit pracovní prostor“. Filtry jsou
dostupné přes Zpět na seznam úloh.

**05b. Skutečné založení incidentu v izolaci.** Ve `views/tasks.rs`
a `tools/desktop_dispatch_state.py` vyhledej čtení a vytvoření incidentu.
Použij pouze dočasný projekt A a druhý projekt B. Zapiš výchozí počet
a vyber A. Otevři založení, vyzkoušej prázdné povinné pole a ověř,
že nedošlo k odeslání. Vyplň rozpoznatelný syntetický název, důvod
a další skutečně povinná pole. Před odesláním zkontroluj kořen A.
Odešli jednou, zachyť vrácené ID a načti seznam znovu. Detail musí
odpovídat vrácenému ID. V B nesmí být nový incident. Jestliže zápis
nelze spustit v izolaci, označ otevření formuláře a zápis zvlášť.
Nikdy nezapisuj zkušební incident do skutečného projektu.

**15. 12. · Čitelnost incidentů.** Po náhledu nesmí tlačítko Uložit
vyžadovat hledání pod dlouhými technickými údaji. Cíl a ID zůstanou
čitelné. Po potvrzení zvýraznit ověření zápisu. V načteném detailu
seskupit stav a ID, popisky a hodnoty srovnat i u dlouhých údajů.
Zachovat přesnou shodu, neúplná data a oddělení potvrzení od čtení.

**15. 12. · Nativní průchod v izolaci, CZ, 800 × 600 při 125 %.**
Oba projekty Shared byly prázdné. Náhled v projektu alpha zobrazil
ID vedle uložení. Jediné potvrzení vedlo k výsledku s výraznou akcí
Načíst uložený incident. Nové čtení zobrazilo stejné ID, stav Nevyřešeno,
třídu MissingInput42, popis a příčinu. Samostatné čtení seznamů našlo
jeden odpovídající záznam v alpha a žádný v beta. Na snímku detailu
ještě odsazení hodnot záviselo na délce popisku.

**05b · Dřívější průchod na Windows, CZ, 125 %.** V Práci otevři Požadavky
a provádění → Incidenty → Zaznamenat incident repozitáře. V původním
okně 1200 × 760 zůstávalo místo vpravo prázdné a náhled byl pod oknem.
Po úpravě se do 800 × 600 vešla povinná pole, příčina, oprava i vypnutý
náhled s vysvětlením. Větší okno zobrazilo i ID a uložení bez posuvu.
Třída chyby už není předvyplněná. Numerická klávesnice zadala 42 do
pole třídy chyby. To neověřuje samostatně psaní číslic v editoru úloh.
Při novém anglickém průchodu work12/42 na 800 × 600 a 125 % byl náhled
až po posunutí (44). Dlouhá cesta zabrala další řádek. Původní výsledek
proto nelze zobecnit na každé jméno dočasné složky a obě jazykové verze.

V nových dočasných projektech alpha a beta se shodným názvem Shared
bylo na začátku 0 a 0 incidentů. Izolovaný Hub vracel připravené
projekty v registru, operace s incidenty používaly skutečné úložiště.
Náhled `import42` pro alpha vrátil `inc-47e01fe58a8b421f`. Identita
projektu souhlasila s manifestem alpha, až do potvrzení byl seznam
prázdný. Po jediném potvrzení v tomto průchodu server ohlásil
`saved=true`, `no_op=false`. Samostatné čtení vrátilo 1 a 0.
Volba Načíst uložený incident v nativním okně získala stejný záznam
s popisem `missing input`, příčinou `test data` a stavem Nevyřešeno.
Čtení porovnává přesné ID v nejvýše 100 položkách daného projektu.
Pokud ID v odpovědi chybí, je duplicitní nebo je odpověď zastaralá,
uživatel nedostane potvrzení shody. Po návratu do seznamu se formulář
sbalil. I při 800 × 600 byly v řádku vidět ID, stav Nevyřešeno, třída
chyby a zpráva. Stav odpovídá detailu i tehdy, když server poskytl
pouze `resolved=false` a žádný textový stav. Prošlo 190 cílených testů.
Bez nasazení nebo změn živých dat.

**05c. Vedlejší nástroje.** Uspořádej leases, semafory, pracovní kopie,
briefing, skupiny agentů a společné poznámky jako pojmenované pohledy
Koordinace. Z hlavního plánu otevři konkrétní zdroj související
s blokátorem a vrať se. Zobrazení zámku samo nesmí zámek uvolnit.
U chybějících práv zobraz důvod a zachovej čtení tam, kde je povoleno.

V detailu plánu je nyní volba Koordinace. Zpřístupní šest pohledů
přímo pod názvem plánu. Po přechodu se nabídka složí. Připojení ke
konkrétnímu prostředku vybírá člověk podle záznamu, text překážky
sám nepovoluje zápis. V pohledech Semafory a Zámky souborů začni
seznamem. Změny otevři zvlášť přes Spravovat rezervace nebo Spravovat
zámky souborů. Při chybějícím počtu zobraz pomlčku. Nezaměňuj
počet vrácených vlastníků za počet obsazených míst.

Ověřeno v českém vývojovém okně 800 × 600 při 125 %. V izolovaném
Hubu byl vytvořen plán s překážkou odkazující na jméno prostředku.
Tři volby z detailu (Koordinace → Semafory → import-demo-97d049)
otevřely konkrétní záznam. Bez posunu bylo vidět 1 obsazené místo ze 2,
0 čekajících a držitele tester-b. Detail ukázal ID sem_3a6f8f290cee
a zbývající čas. Esc a Zpět vrátily stejný plán, překážku a další krok.
Samostatné čtení semaphore_status potvrdilo nezměněné ID a počet 1.
Po průchodu odstraněn nadbytečný štítek nedostupného obecného stavu
a doplněn překlad názvu operace.

Stejná cesta přes Zámky souborů otevřela import.rs v dočasném projektu
Demo. V seznamu byly cesta, držitel, čas do vypršení, ID a účel. Detail
ukázal kořen Demo a vlastníka tester-b. Po Esc a Zpět se vrátil plán
Import výkresů s překážkou import.rs. Nezávislé čtení úložiště vrátilo
jediný původní zámek lease_8274ba20e79f404ab62a se stejným vlastníkem.
Popisek v seznamu následně zpřesněn na Držitel zámku. Aktivní rezervace
sama nedokládá probíhající zápis. Test egui pro oba druhy rezervací
ověřil, že prázdný vlastník neotevře potvrzení a úplná identita
otevře jen potvrzení bez odeslání. Skutečné uvolnění se neprovádělo.

**05c. Další čtyři cíle z plánu.** V českém okně 800 × 600 při 125 %
byl pro každý z následujících pohledů výchozím bodem detail plánu
Import výkresů s blokovanou kontrolou vstupu v dočasném projektu Demo.
Po Koordinace → vybraný pohled → Zpět se obsah detailu ve všech čtyřech
případech shodoval s výchozím vykreslením. ID souborového zámku
i vlastník zůstali při závěrečném čtení stejní.

- Pracovní stromy. Původní tabulka očekávala pole `path`. Skutečná
  odpověď `/api/coord/worktrees` poskytla `worktree`. Před opravou
  byla v okně místo cesty hodnota Unavailable a první řádek začínal
  až pod formulářem pro odstranění. Po opravě je ve stejném okně
  přímo vidět cesta, větev master a „Zatím bez commitu“. Výběr otevřel
  detail stejného kořene, Esc vrátilo seznam. Správa je rozbalovací.
  Nevytvářej ani neuvolňuj pracovní strom při kontrole rozložení.
- Přehled relace. Oddělit stavy plánu od náhledu aktivních úloh.
  V odpovědi byl jeden blokovaný úkol plánu, ale žádná aktivní
  prováděcí úloha. Filtr se týká pouze druhého seznamu.
- Skupiny agentů. Server potvrdil prázdný seznam. Filtr má české názvy
  a při výběru stavu samostatné zrušení. Žádné skupiny se kvůli
  ověření nespouštěly.
- Sdílená nástěnka úkolu. Při vstupu z plánu se neotevírá předchozí
  úloha. Výchozí volbou je Vybrat z úloh. Přímé zadání ID zůstává.
  V okně ověřen vstup bez výběru, nikoli načtení existujících poznámek.

V posledním průchodu přehled relace zobrazil Celkem 1, Blokováno 1
a samostatný prázdný náhled aktivních úloh v jedné obrazovce. Nulové
stavy jsou pod Stavy bez úkolů. Skupiny agentů nejprve dostaly
simulovanou odpověď HTTP 403 `forbidden` v izolovaném serveru.
Zobrazeno Přístup odepřen, česká rada ke kontrole projektu a oprávnění
a rozbalovací detail. Po odstranění simulované chyby jedno Obnovit
aktuální zobrazení provedlo čtení HTTP 200 s nulou skupin. Žádné
oprávnění instalace se neměnilo. Jde o kontrolu klientské reakce,
nikoli pravidel přístupu serveru. Při jednom předchozím automatizovaném
průchodu po změně velikosti se Koordinace nerozbalila, po ustálení
okna prošly obě otevření. Příčina prvního výpadku není potvrzená.
Cílený běh 352 testů prošel.

#### 06. Znalosti a paměť

**06a. Vyhledání.** Ve `views/knowledge.rs` ponech vybraný projekt, pole
dotazu a hledání nahoře. Pod nimi stručné výsledky s názvem, původem
a dostupným označením stáří. Pro každou položku musí být zřejmé, jak
otevřít náhled. Při výběru jiného projektu zruš původní výsledky
a zablokuj uložení starého náhledu do nového kořene. Nepřepisuj koncept.

**06b. Náhled a zápis.** V `knowledge_workflow.rs` najdi vazbu operace
na kořen, identitu záznamu a revizi. Vyhledej dva podobné výsledky,
otevři druhý a změň jednu větu. Náhled musí uvést skutečný cíl a změnu.
Zruš náhled a ověř zachování textu. Otevři znovu, potvrď a načti záznam
novým čtením. První výsledek musí zůstat beze změny. Zopakuj se změnou
revize mezi náhledem a uložením. Starý náhled nesmí přepsat nový obsah.
Samostatně ověř import, rozhodnutí o nálezu a přístup k paměti, pokud
jsou povolené. Odmítnutí oprávnění nesmí vést k obcházení přes soubor.

**Průběh 06a–b, 13. 12. 2026.** V izolovaném českém okně Windows při
125 % a 800 × 600 jsou po zkrácení řádků vidět názvy a akce obou
výsledků hledání `import`. Dříve se vešel jediný výsledek. Zdroje
a vztahy se rozbalují přímo u záznamu. Náhled nahradí formulář a návrat
k úpravám drží změněnou větu. V okně 1200 × 760 jsem vybral
`beta/Shared`, otevřel druhý výsledek, zrušil náhled a ověřil oba
dočasné katalogy beze změny. Po druhém náhledu a potvrzení se v novém
čtení i v Procházet změnil jen `beta/Shared → import-b`. Záznam A i oba
záznamy v `alpha/Shared` zůstaly původní. Registrace projektů byla
simulovaná, čtení a zápis proběhly přes skutečné lokální úložiště.

Po úpravě společného rámce následoval nový běh ve stejných velikostech.
V okně 800 × 600 jsou vidět obě věty včetně stavu zdrojů. Přepnutí
na Soubory v indexu a zpět zachovalo výběr výsledků. Po druhém náhledu
jiný autor změnil větu B v beta. Nativní potvrzení přes UI Automation
vrátilo konflikt. Po obnovení katalogu zůstala věta druhého autora
i všechny tři ostatní záznamy beze změny. Dialog ukazoval pouze
`RepoPlanConflictError`. Nové vysvětlení a srovnání revizí ještě čekají
na vizuální kontrolu. Samostatně zbývá import, nález a paměť.

#### 07. Příkazy, běhy a změny

**07a. Příkazy.** Ve `views/commands.rs` odděl katalog od historie.
Výchozí pohled ukáže název příkazu, stav, pracovní složku, stáří,
limit a výsledek. Použij stejnou jednotku pro stejné druhy údajů.
Nulový návratový kód, nenulový kód a chybějící kód jsou tři různé stavy.
V detailu uveď úplnou složku, čas, dostupný výstup a označení zkrácení.
Dlouhý výstup smí mít samostatný posuv. Do seznamu nevkládej celý log.

V `command_output.py::stats` má běžící řádek název, limit a čas zahájení.
Historie uvádí ID běhu, název, třídu, složku, výsledek, trvání, stáří
a dostupný limit, kód a příznak zkrácení. V desktopu spoj obě skupiny
pod jedním záhlavím. Nabídni Všechny běhy / Probíhá / Nedávná spuštění /
Blokováno a odkaz na Schválené akce. V úzkém okně zobraz název,
stav a čas nad složkou. Detail otevři u konkrétního ID. Argumenty
nezobrazuj. Odmítnutí jsou souhrny důvodů, nikoli jednotlivé běhy.
Zobrazených nejvýše 12 důvodů nemusí pokrýt všechna odmítnutí.
Core doplnil `name`, `timeout_seconds`, `exit_code` a `output_truncated`.
Odkaz na výstup nemá autorizovanou cestu svázanou s ID běhu.
Neodvozuj kód 0 ze stavu succeeded. Nespojuj výstupy podle pořadí.

**07b. Průchod.** Vyber bezpečný již povolený příkaz v dočasném projektu.
Ověř cíl a limit, spusť jednou a dohledávej výsledek podle jeho identity.
Pro zamítnutí, timeout a zkrácený výstup použij připravené odpovědi.
U zamítnutí ověř, že se žádný proces nespustil. Bez podporovaného
zrušení nezobrazuj aktivní tlačítko Stop. Nezaváděj volný příkazový řádek.

**Stav 07a–b, 13. 12. 2026.** Společný běh 174 kontrol včetně
postranního panelu u Modelů prošel před opravou cesty dat. Při průchodu
v izolovaném Windows Hubu vrátil `git status --short` v dočasném projektu
kód 0 a v historii správce byl tentýž běh podle `execution_id`.
Neznámá testovací akce vrátila `policy_blocked` a `request_not_sent`,
audit Pythonu nezaznamenal spuštěný podproces. V okně 800 × 600 po
výběru Práce → Příkazy → Blokováno i Nedávná spuštění chyběla data.
Původní testy předávaly čítače přímo v kořeni. Opravená obrazovka
i její vstupy v testech čtou `runtime_stats.commands` podle plné odpovědi
`/api/live/status`. Při vypnuté diagnostice endpoint vrací stručnou
odpověď bez těchto dat. V dalším běhu již bylo v okně vidět vysvětlení
vypnuté diagnostiky. Přechod do Schválených akcí odhalil chybu čtení
obecného pohledu. V `main.rs` nyní míří na `operator_catalog`.

V novém izolovaném běhu po změně Core jsem přes Nastavení v testovacím
okně potvrdil podrobnou telemetrii. Konfigurace i přepis ležely
v dočasné složce. V 1200 × 760 odpovídal detail záznamu `git`
přesně ID `f20507b9355d49a2b8401107ef29a7b8` ze správce i HTTP.
Stav úspěch, kód 0, doba 125 ms, limit 10 s a úplná pracovní složka
odpovídaly. V 800 × 600 zobrazilo Blokováno jeden zákaz pravidly.
Audit podprocesů zůstal při odmítnutí prázdný. Příkaz spustil správce
v testovacím scénáři. Otevření katalogu v tomto sestavení ještě selhalo.
Zkrácení a timeout mají zatím test převodu dat, zbývá zkontrolovat jejich
zobrazení. Přepnutí diagnostiky neproběhlo v uživatelské instalaci.

**07c. Další akce.** Ve `views/execution.rs` zachovej přesný odkaz mezi
během, úlohou a procesem. U asynchronní práce, obnovy a opakování
zobraz důvod dostupnosti akce. Ve `views/changes.rs` zkontroluj,
že otevření náhledu nezapisuje do Git. U kontroly obrázku ověř výběr
lokálního syntetického obrázku, náhled a zrušení bez odeslání.
Tyto postupy patří do samostatných pohledů, ne pod každý řádek historie.

Centrum práce otevři z potvrzeného detailu úlohy nebo běhu. Přenes přesné
ID v aktuálním projektu. Při prázdném výběru nabídni seznam úloh, při
chybějícím projektu jeho výběr. Výchozí Stav ukáže průběh a odkazy
na uloženou historii a živé události. Odděl Problémy, Smlouvu, Publikování
a Ukončení do samostatných záložek. Přepnutí záložky nesmí smazat text
ani přenášet důvod změny smlouvy do ukončení. Při přechodu z úlohy A
na B s konceptem A zachovej A a vysvětli, jak koncept zahodit. Bez shody
ID odpovědi a výběru nepovol zápis. Při ověření použij dvě různá ID,
návrat z historie, nesouhlas odpovědi a neznámý počet úloh plánu.

**07c · ověřená část 13. 12. 2026.** Windows, izolovaný vývojový build,
EN, tmavý vzhled, 800 × 600 při 125 %, syntetické odpovědi ověření
a událostí. Po zadání `taska` bylo v okně vidět pět záložek. Z Ukončení
přes Kontrakt zpět a následně jedním kliknutím do historie a jedním zpět
zůstal celý důvod `test`. Původně se psaní zastavilo na prvním znaku.
Zachycený dotaz nesl `stream_id=task:taska`, `history=true` a
`after_seq=0`. Viditelná událost Fixture milestone, nejistá úplnost
přiznaná. Stav nyní ukáže akci nezávislé kontroly bez posouvání.
Samostatně ověřena neshoda ID a otevření katalogu Schválené akce bez
spuštění příkazu. Výběr 350 testů prošel. Inventář úloh dočasného
projektu hlásil 409, průchod začal přímým ID. Skutečné založení úlohy,
zápisy, přechod ke konkrétnímu procesu a české vykreslení zbývají.
V historii upravit jednotné číslo, dvojité Event a zbytečné stránkování
jediné stránky. Při chybějícím názvu usnadnit rozlišení vybrané úlohy.

**07c · historie a výstup procesů.** V záhlaví bez názvu zobrazit
vybranou úlohu s bezpečně zobrazeným ID. V historii ponechat počet,
mezery a nejistou úplnost. Vynechat prázdné odkazy a ovládání další
strany bez platného pokračování. Z historie otevřít procesy úlohy
jedním kliknutím. Pokud událost nedokládá vazbu na konkrétní proces,
vybírá ho uživatel ze seznamu. Ověřit dvě stejně pojmenované položky
s odlišnými PID. Otevření druhé musí přenést její přesné ID v rámci
projektu a úlohy. Zobrazit stav a výstup před technickými údaji.
Odlišit nedodaný a prázdný výstup. Návrat má zachovat stránku.

Při zkoušce s uloženým kontraktem otevřela postranní navigace prázdné
Pracovní centrum, zatímco stejnojmenná akce v detailu přenesla úlohu.
Sjednotit vstupy při potvrzeném ID. Totéž pro přechod do historie z
kontraktu a z centra. Nevybírat ID ze seznamu, neúspěšné nebo cizí
odpovědi. Návrat v historii navigace zachová původní pohled a koncept.

**07c · ověření procesů.** V témže rozměru 800 × 600, EN a 125 %
končila karta jedné události původně na y ≈ 670 px, po změně na
y ≈ 494 px ze 750 fyzických pixelů okna. Varování o neznámé úplnosti
zůstalo viditelné. V izolovaném okně se syntetickými odpověďmi vedly
dva kroky z historie přes seznam procesů k výstupu druhého Workeru.
Zachycený dotaz obsahoval přesný dočasný projekt, úlohu taska a proc2.
V okně PID 2102, návratový kód 0 a Worker 2 ready bez posunu. Návrat
obnovil oba procesy. Nešlo o spuštění spravovaného procesu. Prázdný
a nedodaný výstup i neshoda úlohy jsou pokryty vykreslovacím testem.
Chybu 409 dřívějšího zkušebního seznamu šlo odstranit inicializací
identity dočasného projektu. Samotný první commit na to nestačil.

Při skutečném načtení stavu z izolovaného Hubu vrací completion 200,
ale následná historie dokladů 400 kvůli chybějícímu kořenu. Adaptér
musí posílat tutéž absolutní cestu a ID i pro druhou stránku historie
a po nezávislé kontrole. Ověřit přesný požadavek a nativní přechod.

**Další postup podle Adama.** Testy, sestavení i průchody oknem seskupit
až po velkých úpravách. Při dílčích opravách pokračovat ve vývoji.
Do příští společné kontroly po dokončení zbývajících pohledů 07c zařadit
i návrat z historie. Stav před ní je 378 cílených testů Rust a 57 testů
adaptéru. V okně byl doložen výběr skutečně uložené dočasné úlohy
a přenos ID z navigace do centra. Po opravě kořene v adaptéru celý
průchod dosud není ověřen. Poslední pokus byl zastaven.

**07c · Změny a commity.** Dnes se pro každý projekt za seznamem
souborů řadí příprava indexu, možnosti, přiřazení částí, posloupnost
commitů a obnova. Oddělit do záložek Soubory, Příprava, Commity
a Obnova. V Souborech ponechat porovnání a možnosti nad řádky.
Při úzkém okně zobrazit otevřený rozdíl samostatně s návratem k seznamu.
Příprava ukáže počet, přesné cesty, části a náhled. Při změně výběru
ihned zneplatnit náhled i schválení, i když příprava není otevřená.
Samotné přepínání ani otevření souboru nespouští změnu indexu.
V Commitech zachovat rozdělení, pořadí a ověření. Obnova zůstane
dostupná i bez aktuálního výběru. Ověřit později v dočasném repozitáři
s částečně připraveným souborem, porovnat index před a po náhledu.

**07c · Kontrola obrázku.** Rozdělit uložené snímky a místní soubor.
Místo pouhého otisku zobrazit skutečný malý náhled z ověřených bajtů,
rozměry a velikost. Náhled zůstane v paměti místní aplikace mimo
obecnou historii odpovědí. Při změně souboru zahodit staré oprávnění
i náhled. Oddělit kontrolu od odeslání, ponechat potvrzení a opětovné
ověření otisku před odesláním. Nabídnout odebrání výběru bez odeslání.
Změna zdroje zachová rozepsanou otázku. Ověřit i záměnu souboru a
pozdní odpověď po zrušení. Žádné skutečné soukromé obrázky.

**Rozpracováno ve zdroji.** Čtyři záložky Gitu, samostatný úzký rozdíl,
oddělené snímky z prohlížeče a místní výběr, náhled do 256 × 160 px
a odebrání obrázku jsou implementované. Testy doplněné, dosud nespuštěné.
Při společném průchodu ověřit zachování pozice seznamu po návratu,
stejnou cestu s jinými bajty po kontrole, nepřítomnost pixelů v historii,
zrušené potvrzení bez síťového volání a čitelnost na 800 × 600 v češtině.

**07c · asynchronní úlohy a pracovní příkazy.** Dosavadní výběr řádku
měnil ID v nepřehledném formuláři až pod celým seznamem a přenášel
rozepsanou odpověď do jiného příkazu. Oddělit seznam a detail. V detailu
ukázat zvolený cíl, návrat, stav a výsledek, oddělit rušení a pokračování
s potvrzením. Nikdy nepřikládat odpověď k jiným operacím. Rozpracovanou
odpověď před změnou ID zachovat nebo výslovně zahodit. Zachovat přímé
otevření úlohy, přesnou bezpečnou podmínku opakování a ruční zadání ID.
Při řazení podle stavu používat předchozí a další stránku. Chybějící
inventář nesmí vypadat jako potvrzený prázdný seznam.

Změny jsou připravené ve zdroji. Do společného ověření zahrnout výběr
posledního řádku, návrat na stejnou pozici, čtení stavu při rozepsané
odpovědi, zrušení potvrzení a nedostupný seznam. Ověřit texty v obou
jazycích, při změně řazení a v úzkém okně. Dosud bez spuštění.

### Podrobné kroky 08–11

#### 08. Modely, zařízení a hledání

**08a. Přehled.** V `views/models.rs` a `summary.rs` odděl čtyři
otázky. Co je dostupné v knihovně, co je právě v paměti, co zpracovalo
poslední požadavek a co je pouze konfigurováno. Pro každou použij její
vlastní zdroj. U posledního použití zobraz období, počet volání, čas
a dostupný výsledek. Neúspěšná inference je pokus. U výsledku z cache
nedoplňuj nové spuštění. Bez historie ukaž chybějící pozorování.

Zkus čtyři odlišné testovací názvy A v knihovně, B v paměti, C v poslední
inferenci a D v konfiguraci. Přepni období, ve kterém není žádná inference.
B musí zůstat v paměti a C nesmí být prezentováno jako nové volání.
Při výpadku backendu označ poslední pozorování a nabídni kontrolu služby.

**08a · rozhodnutí nad aktuálním zdrojem.** V přehledu je knihovna
nad statistikou, ale paměť a nastavení až mezi kartami pod ní. Přesunout
čtyři přímé cíle do jednoho řádku, na úzkém okně zalomit. Ostatní
správu nechat v tematických skupinách. V knihovně a paměti nabídnout
přímý přechod ke statistice. Pro shodný celý název zobrazit údaj z
posledního načteného přehledu nebo statistiky v témže rozsahu a období.
Nepřičítat aliasy, nevyvolávat další dotaz pro každý řádek a neodvozovat
nepoužití z chybějící skupiny. V přehledu uvést období, počet záznamů,
chyby a čas. Při nulovém počtu nesmí zůstat starý čas.

`telemetry_aggregates.py` seskupuje v `by_model` všechny události
inference včetně cache. `get_timeline_page` neposkytuje model.
Core nyní doplnil samostatný zdroj `stage='inference_attempt'`.
V `by_model` mají skutečné pokusy vlastní `inference_attempts`,
`inference_attempts_status`, `last_attempt_at` a `last_attempt_success`.
Záznam s `observed` a kladným počtem je důkazem pokusu i při nulovém
`calls`. Výsledek `false` je neúspěšný pokus. Chybějící výsledek nemá
barvu úspěchu ani selhání. `last_used_at` zůstává časem události.
V přehledu řadit podle času pokusu. V knihovně a paměti vyžadovat
shodný tag, rozsah i období. Na stránce statistik použít jeden graf
s volbou mezi pokusy a událostmi a odpovídající jednotkou.

Příklad pro kontrolu. A má jen včerejší pokus s chybou a dnešní zásah
cache. B má dnešní úspěšný pokus. C je pouze v knihovně. D je pouze
v konfiguraci. Přehled označí B jako poslední pokus, u A zůstává
včerejší selhání. C a D nedostanou čas ani odhad spuštění. Bez měření
zůstane graf pokusů prázdný, graf událostí je dostupný samostatně.

**08b. Zařízení a hledání.** Ve `views/model_runtimes.rs` otevři konkrétní
runtime, ukaž dostupný backend, skutečně pozorované zařízení a důvod
čekání. Rozliš zapnutou volbu, pokus blokovaný před načtením, úspěšné
načtení a chybu načítání. Pokud není doložen důvod, nehádej. Ověř
přechod z časové osy požadavku na metadata vyhledávání a zpět.
Rezervace GPU sama nedokládá vytížení. Chybějící měření nemá hodnotu 0 %.

**08c. Benchmark.** V `views/benchmark_results.rs` a formuláři benchmarku
otevři z knihovny konkrétní tag. Zkontroluj předvyplnění a zachování
promptu. Před spuštěním musí být zřejmý model, rozsah a vstup.
Pro srovnání použij uložené výsledky se stejnou úlohou, kontextem,
jednotkou a obdobným nastavením. Nesrovnatelné výsledky odděl a uveď
rozdíl. Ověř chybějící výsledek, částečnou sadu a neúspěšný běh.
Pouhé otevření pohledu nesmí stahovat model ani spouštět inferenci.
Profily, trasy, cache, statistiky agentů, Laya a optimalizaci ponech
v samostatných pojmenovaných cílech. Do běžného dotazu nepřidávej QA krok.

**08 · změny ve zdroji před společnou kontrolou.** Přehled nabízí čtyři
přímé cíle a zobrazuje čas události podle období. Knihovna používá
pouze přesnou shodu názvu. Vyhledávání má čtyři samostatné záložky
a optimalizace dvě. Každá má svůj posuv. Ověřit i přepnutí z dlouhého
detailu do krátkého. Zapnuto bez načtení stále nedokládá blokaci.

V benchmarku oddělené rozepsané texty pro rychlost, šablonu a dvojici
tras. Zkus v každém jinou větu a z knihovny přepni na druhý tag.
Zkontroluj, že ve formuláři rychlosti zůstala jen první věta.
Při požadavku 8192 a pozorování 4096 musí být rozdíl vidět u výsledku.
Porovnání podle názvu sady nedokládá stejná nastavení. V opravovaném
výpočtu se pro změnu 1,0 → 0,5 musí vykreslit −50 procentních bodů.
Původní test dříve kontroloval jinou funkci než zobrazení výsledku.
Chybí-li předchozí podíl, samotný rozdíl nepoužívat.

**Společná kontrola 07c a 08.** Vybrané testy adaptéru 96/96.
Rust 529/532. U spravovaných profilů test zůstal na úvodní záložce
a u GPU patří „Actually active“ ke spekulativní inferenci. Opraveny
cíle obou kontrol. Okno 800 × 600 nenašlo vazbu vyhledávacího pole
na popisek. Na úzké ploše vypuštěn druhý nadpis s popisem a šířka
pole se přizpůsobí. Kontrola hledá konkrétní vazbu od pole k popisku.
Tyto změny čekají na další velkou dávku. Nativní okno nebylo spuštěno.

#### 09. Zdraví služby a diagnostika

**09a. Výchozí režim.** V `observability.rs`, `observability_details.rs`
a `log_workspace.rs` spoj dostupnost služby s trendem a přehledem
opakujících se problémů. Nejprve pojmenuj dopad a možnost nápravy.
V detailu skupiny ukaž zdroj, počet výskytů a poslední známý čas.
Odtud nabídni odpovídající log. Při chybějící vazbě nabídni výběr
zdroje. Nevydávej automaticky první soubor za správný log.

**09a · současný zdroj.** `observability.rs::observability_overview`
už rozděluje diagnostiku do záložek `Status`, `Error groups`, `Trends`
a `Tools`. Stav nese dopad a přímé kroky; skupiny chyb mají vlastní
pohled; trend a statistiky jsou oddělené od nástrojů a katalogu logů.
Render testy v `observability.rs` pokrývají stav, chyby, oddělené metriky,
neznámé hodnoty i lokalizaci. Původní návrh záložek se považuje za
implementovaný ve zdroji, ne za důkaz dokončeného GUI průchodu.

Skupiny obsahují komponentu a operaci, bez spolehlivého ID protokolu.
Z konkrétní skupiny otevřít výběr zdroje, načíst jen katalog.
Zobrazit označení vybrané chyby, dostupné soubory a návrat.
Po výběru načíst nejnovější stránku pouze vybraného zdroje. Neaplikovat
starý textový filtr. Když přístup vyžaduje podrobnou telemetrii,
ponechat vysvětlení i cestu do nastavení. Běžné otevření logů a hledání
podle ID požadavku zachovat. Po návratu zobrazit původní záložku.

**09b. Průchod.** Připrav dvě chyby stejného typu a třetí z jiného
zdroje. Ověř počet ve skupině, otevři druhý zdroj, filtruj text,
změň počet řádků a exportuj do dočasného cíle. Zkontroluj zvolený
rozsah, redakci a cestu. Vyprázdni filtr a vrať se k původní skupině.
Při odpojení má být jasné, zda je zobrazen starší log nebo nic.
Po obnovení služby zkontroluj nový čas. U řízení služby ověř vlastnictví
na izolovaném procesu. Nikdy nezastavuj cizí listener ani instalovaný Hub.

**09b · export z prohlížeče protokolů, implementováno ve zdroji.**
`log_workspace.rs::export_log_page` ukládá právě viditelné záznamy z
aktuální stránky do JSON, zachová původní čísla řádků a celé víceřádkové
záznamy, použije redakci technického detailu a otevře nativní dialog.
`create_new` chrání existující cíl; UI oznamuje zrušení, uloženou cestu
i možný neúplný zápis. Test
`error_picker_waits_for_selection_and_exports_only_visible_entries`
kontroluje rozsah stránky, redakci, víceřádkový obsah i odmítnutí
přepsání. Samostatný běh tohoto testu a nativní Windows průchod zatím
nejsou doloženy; ověřit po dalším větším celku. Nezaměnit tento JSON
export se šifrovaným archivem podpory.

**09c. Pokročilé pohledy.** Pro každou položku Diagnostics v `PAGES`
ověř, že má dosažitelný vstup a návrat. U auditu, úložiště, údržby,
procesních relací, schopností a priorit oprav stačí v přehledu odkaz
z konkrétního problému. Stav jedné vadné závislosti nesmí změnit
nesouvisející metriky na nuly. Údržba se nespouští otevřením pohledu.

#### 10. Nastavení, klienti a tray

**10a. Rozložení.** Ve `views/settings.rs` rozděl běžné volby zařízení,
jazyk, vzhled a telemetrii od klientů a aktualizací. U volby napiš
co mění, kde platí a kdy se projeví. Použij název ovladače a nejvýše
jednu stručnou větu u běžné volby. Podrobnosti nech u výjimek. Změny
s okamžitým účinkem neoznačuj jako čekající na uložení. Potřebný
restart uváděj pouze ze skutečného výsledku dané operace.

**10a · rozhodnutí po první implementaci.** Samotné nové nadpisy
„Vzhled a jazyk“ a „Spouštění“ nechaly na obrazovce i celou telemetrii
a formulář Hubu. Při 800 × 600 nemá člověk hledat vzdálený formulář pod
několika kartami. Zobrazit vedle sebe tři záložky Desktop, Telemetrie,
Nastavení Hubu, pod nimi jen vybraný obsah. Při nedostatku místa zalomit
řádek záložek. Každá záložka má vlastní polohu hlavního posuvu.
Tlačítko z logů při vypnutém záznamu musí otevřít rovnou Telemetrii,
včetně případu, kdy se ještě načítá revize. Přepnutí nesmaže rozepsané
nastavení Hubu. Volba vzhledu nemá předstírat uložení změn serveru.

**10b. Průchod.** S novým dočasným úložištěm ověř výchozí EN, přepni CZ
a otevři Historii požadavků. Zkontroluj název, upozornění, spodní stav,
dialog i návrat. Zavři a znovu otevři stejnou dočasnou konfiguraci.
Zkontroluj uložený jazyk, vzhled a nedotčené okolní hodnoty.
Vyvolej chybu uložení na syntetickém úložišti. UI nesmí hlásit úspěch,
ztratit volbu ani bez vysvětlení vrátit přepínač. U telemetrie ponech
informaci o citlivých datech před zapnutím.

**10c. Tray a integrace.** Ve `window.rs` rozliš minimalizaci, skrytí
do traye, znovuotevření a ukončení okna. Ověř každý krok na vlastním
procesu, návrat na předchozí pohled a dostupnost izolovaného Hubu po
ukončení desktopu. V klientských integracích použij dočasnou konfiguraci.
Ověř zjištěný stav, náhled změny, zrušení a nové načtení. Pokud by zápis
zasáhl skutečný profil, ověř pouze izolovaný adaptér a uveď limit.
U aktualizace, spuštění po přihlášení a komprese instrukcí neupravuj
skutečný systém kvůli vizuálnímu testu.

#### 11. Přenosy a archivy

**11a · Pořadí výběru zdroje a cíle.** Náhled se čtyřmi projekty má ukázat
dvě složky Shared, odlišit chybějící složku a oddělit nulové počty od
neznámých. Ve zdroji je seznam před cílem ZIP, ale rada pod ním odkazuje
na seznam níže. Nepoužívat směrovou nápovědu. Při větším seznamu zajistit,
že přístup k exportu diagnostiky bez projektu nevyžaduje průchod všemi
projekty. Po výběru zdroje uvolnit místo pro cíl ZIP. Zachovat potvrzení,
volbu jiné složky, přesnou cestu i zákaz přepsání.

**11a. Oddělení operací.** V `views/transfers.rs` otevři export jako
samostatný postup. Druhý postup bude obnova. Třetí je údržba. Nikdy
nezobrazuj potvrzení obnovy vedle běžného stažení bez jasného cíle.
Výběr souboru zobrazí cestu a rozsah. Zrušení systémového dialogu
zachová předchozí platnou volbu. Citlivé hodnoty nesmí skončit v logu,
historii operací, technickém detailu ani použitém snímku obrazovky.

**11a · rozhodnutí po první implementaci.** Tři skupiny pod jedinou
cestou k ZIP stále umožňovaly vybrat soubor pro jiný účel a zahlcovaly
pracovní plochu. Použít záložky Export, Obnova a Údržba. Každý postup
má samostatný cíl. V Exportu uživatel vytváří nový soubor, v Obnově
vybírá existující archiv. Každá cesta se vrací jen ve vlastním režimu
a projektu. V Údržbě zobrazit přechod k jejím nástrojům bez zásahu
do vybraného projektu. Připravenost indexu má smysl u exportu projektu.

**11b. Průchod se syntetickými daty.**

1. Připrav prázdný dočasný cíl a dva malé rozlišitelné soubory.
   Zajisti, že zdroj i cíl patří izolované konfiguraci. Zvol export,
   projdi nativní dialog a ověř cestu před spuštěním.
2. Vyzkoušej známý i neznámý celkový rozsah. Procenta pouze při
   doloženém čitateli i jmenovateli. U neznámého rozsahu ukaž aktuální
   fázi. Neodvozuj procenta od uplynulého času.
3. Je-li podporované zrušení, vyžádej ho jednou, rozliš čekání na
   potvrzení a skutečné zrušení. Ověř, co zůstalo v cíli. Nikdy
   nehlásit automaticky odstranění částečného výsledku.
4. Dokonči další přenos a ověř skutečnou existenci, čitelnost a obsah.
   Zkus odmítnutou cestu, chybu jednoho souboru a neplatný archiv.
   Zobraz výsledek po částech, dostupnou cestu a konkrétní důvod.
5. Obnov pouze do samostatného dočasného projektu bez dosavadního
   indexu. Archiv projektu přenáší index a karty. Předem vlož oba
   zdrojové soubory do druhého projektu a zaznamenej jejich bajty.
   Před potvrzením zkontroluj rozsah a vyzkoušej zrušení. Po úspěchu
   porovnej obě cesty a otisky v obnoveném indexu s obsahem ZIP.
   Oba zdrojové soubory musí zůstat beze změny. Tím se dokládá obnova
   indexu. Při nejasném cíli nepokračuj v zápisu.

**09–11 · první společný běh, 13. 12. 2026.** Z vybraných testů
v `test_desktop_control.py` a `test_desktop_archive_roundtrip.py` prošlo
52, dalších 390 nebylo vybráno. Nový průchod přes skutečný izolovaný Hub
použil dva soubory v každé ze dvou samostatných dočasných složek.
Porovnal cesty a otisky indexovaných souborů v ZIP a po importu,
zachování zdrojových bajtů, průběh v obou směrech a nedotčený již
existující cílový soubor. Příprava nastavila v dočasné aplikaci
`preprocessor.enabled` pro ruční registraci. Jde o výsledek adaptéru,
bez systémového dialogu nebo uživatelského okna.

Rust se zastavil při kompilaci. Volání `labelled_by` bylo na ComboBox
místo na jeho odpovědi. Další čtyři hlášení se týkají výrazů v nových
testech Znalostí a Nastavení. Žádný Rust test v tomto běhu neproběhl.
Do následující společné dávky ponechat i tři případy z 08. Kontrola
bílých znaků vybraných zdrojových souborů prošla.

**08a · navázání na aktualizovaný kontrakt Core.** Knihovna a načtené
modely ukazují při shodě celého tagu údaje z posledního platného
souhrnu stejného období. Statistiky mají jeden graf s volbou Pokusy
o inferenci nebo Události. Graf zobrazí nejvýše osm modelů. Při
kontrole celku byly opraveny záměna času u pokusu bez vlastního času
a popisek počtu zobrazených modelů. Testovací sestavení narazilo
na chybějící importy šesti funkcí v testech přehledu. Doplněny bez
samostatného opakování. Rust testy stále čekají na další celek.

**09–11 · nativní pokus.** Vývojové sestavení po změnách prošlo.
Izolovaný Hub vznikl s `isolated_hub(temp, health=True)`. Okno se
spustilo pod očekávaným PID a cestou. Při prvním přechodu na Diagnostiku
okno nebylo v popředí. Nebyl odeslán globální vstup. PrintWindow vrátil
černý snímek a čtení prvků UI Automation narazilo na chybějící proměnnou
v dočasném ovladači. Tento pokus nedokládá vzhled ani funkčnost
rozhraní. Pro návrat použít pouze vlastní HWND, viditelné prvky
a ověření výsledků přechodu. Bez obrazu uvádět zvlášť důkaz ovládání
a chybějící vizuální důkaz.

### Společná kontrola dokončených celků

**Souhrnné běhy 14. 12. 2026 po úpravách navigace a hlaviček.** Příkaz
`cargo test --manifest-path desktop/Cargo.toml --offline --locked -- --test-threads=2`
zkompiloval kandidáta v obou bězích. První spustil 1 082 testů: **1 073
passed, 7 failed, 2 ignored**. Po opravách druhý spustil stejný počet:
**1 079 passed, 1 failed, 2 ignored**. Šest předchozích selhání se už
neobjevilo. Jediný zbývající případ je `observability_details::tests::
capability_workspace_exposes_qualified_scope_and_generation`. Jeho locator
je následně rozšířen tak, aby rozpoznal obě interaktivní role (Button i
DisclosureTriangle) a přístupný název či hodnotu. Výsledek této poslední
opravy zatím není známý. Nejde zatím o zelený testovací běh.

Příčiny šesti opravených selhání:

- Kompaktní command palette četla AccessKit během prvního neviditelného
  sizing průchodu egui. Test teď čte strom až v následujícím snímku.
- Test kompaktní pracovní plochy očekával **Technical data** přímo na stránce,
  ačkoli je ovládání v nabídce **Display**. Test teď kontroluje viditelnou
  nabídku.
- Test průběhu archivace očekával zastaralou spojenou větu. Odpověď nyní
  samostatně hlásí **Transfer in progress.** a ukazuje počty bajtů.
- Překlad Worktree testoval starý text. Test nyní používá zdrojový klíč
  **Worktree path to release** a jeho současný český překlad.
- Test kvalifikačního reportu hledal rozbalovací hlavičku jako Button.
  Kontrola nyní vyžaduje správnou přístupnou roli DisclosureTriangle.
- Work Board test pro zalamování používal šířku sloupce 1 000 px. Fixture
  nyní měří skutečně úzký sloupec; stránkovací kontrola řadí karty podle jejich
  viditelné vodorovné pozice místo pořadí uzlů AccessKit.

**Organizace práce podle posledního zadání.** Implementace probíhá
paralelně přes GPT‑6 Luna na stejném masteru. Jeden vlastník pro každou
sadu souborů. Hlavní agent provádí kontrolu, integraci a ověření po
dokončení celých logických celků. Dílčí editace, dokončení jednotlivého
souboru ani předání od jednoho agenta nespouštějí další kontrolu.
Dřívější postupy popisují obsah kontrol, nikoli pokyn ke spuštění po
každém kroku. Po opravách sesbírat otevřené případy do další dávky.

| Celek | Soubory a odpovědnost | Podmínka pro společnou kontrolu |
| --- | --- | --- |
| 09 | Stav a protokoly, pokročilé pohledy, izolovaná příprava dat ve třech oddělených rozsazích | Skupina chyby → výběr druhého zdroje → filtr → export a návrat. Prověřit i odpojení, rozsah citlivých dat a dostupnost nástrojů. |
| 10 | Formuláře nastavení a chování okna mají dva různé vlastníky | Přepnutí jazyka, vzhledu a režimu, opětovné otevření stejného úložiště, tray, bezpečný návrat a chyba ukládání. |
| 11 | Samostatný vlastník formulářů přenosu | Výběr, zrušení, výsledek, částečná chyba a obnova do jiného dočasného cíle. |

Po předání celků zkontrolovat změny společně, včetně společných
překladů, přechodů a potvrzení operací. Připojit tři otevřené případy
z kroku 08. Sloučit relevantní filtry do jednoho běhu. Jediný vlastník
sestavení a nativního okna. Žádné souběžné spuštění více GUI.

Následující příkazy jsou příklady filtrů pro výběr odpovídající změně.
Filtr Rust testů vybírá podřetězec jména.
Nula spuštěných testů není úspěšné ověření. Při přejmenování testu
najdi aktuální název v příslušném modulu a oprav filtr.

```powershell
cargo test --manifest-path desktop/Cargo.toml --offline --locked model_library
cargo test --manifest-path desktop/Cargo.toml --offline --locked shell::tests::
cargo test --manifest-path desktop/Cargo.toml --offline --locked overview_
cargo test --manifest-path desktop/Cargo.toml --offline --locked endpoint
cargo test --manifest-path desktop/Cargo.toml --offline --locked activity_
cargo test --manifest-path desktop/Cargo.toml --offline --locked rendered_native_views_name_every_interactive_control
cargo build --manifest-path desktop/Cargo.toml --offline --locked
```

- Pro ostatní oblasti nejdřív najdi konkrétní test podle funkce a ověř,
  co přesně kontroluje. U vizuální chyby nestačí hledat podřetězec.
  Kontroluj hranice textu a ořez, dostupný název, kliknutí i cílový stav.
  V egui použij zavedené `run_ui_frame` a příslušný testovací kontext.
  Po změně rozměrů nech proběhnout další snímek pro ustálení rozložení.
- Pro Windows použij `tools/desktop_smoke.py` a `isolated_hub` s dočasným
  stavem, náhodným lokálním portem a samostatným
  `LOCAL_AI_DESKTOP_STORAGE_PATH`. Ověř, že `LOCAL_AI_CONFIG` míří na
  vrácenou dočasnou konfiguraci. Výchozí izolace vypíná Ollama a detailní
  pozorování. Prázdné okno proto neprokazuje naplněný seznam. Použij
  jen oddělené syntetické vstupy pro odpovídající testovací scénář.
  Do produktového kódu nevkládej náhradní ukázková data.
- Před ovládáním ověř PID, cestu a identitu okna. Při ztrátě popředí
  nevysílej globální vstup. Nepořizuj snímek cizí aplikace. Černý
  nebo zakrytý snímek nepočítej. Ukonči pouze vlastní proces. Rozlišuj
  logické rozměry klientské plochy od fyzických pixelů včetně rámu.
- Při selhání nejdřív zapiš první skutečný rozdíl. Odděl chybu dat,
  renderu, vstupu a testovacího prostředí. Oprav příčinu, zopakuj
  konkrétní případ a zkontroluj sousední pohled používající stejný
  widget. Neschovávej selhání rozšířením viewportu, vypnutím přístupnosti
  nebo smazáním očekávání bez ekvivalentní kontroly.
- Před předáním zkontroluj rozdíl a rozsah cest. Nepřidávej sestavení,
  logy, dočasné konfigurace ani snímky do Git. Nevytvářej druhý audit.
  Ověř, že žádná historická akce neztratila cestu, včetně ovládání
  vytvořeného za běhu. Kde se cesta záměrně liší, uveď důvod.

**Šablona zápisu do existujícího řádku pro další model**

```text
Krok a scénář:
Původní web / současný desktop / rozhodnutí a důvod:
Výchozí stav a konkrétní vstup:
Změněné soubory, funkce a viditelný rozdíl:
Kroky před a po, počet celých řádků, nutný posuv:
Cílená kontrola, počet spuštěných, výsledek:
Windows GUI, sestavení, izolace, jazyk, téma, velikost, DPI:
Co bylo skutečně vidět po poslední akci:
Co chybí a první další konkrétní krok:
```

Nerozšiřuj závěr jednoho testu na celou sekci. Pokud je důkaz pouze
z renderu, napiš „ověřeno v render testu, okno neověřeno“. Pokud vidíš
pouze formulář, napiš „otevření ověřeno, zápis neověřen“. Instalace,
publikace a živý provoz jsou samostatné skutečnosti.

## Candidate evidence (2026-12-11)

Candidate code is in `9e44624a` on the unpushed branch
`codex/hub-completion-1210-final`, with tree
`4069ad0f5edd7e1bed0e46052d0f39af421cc0ad`. Rust formatting drift was fixed
in 10 files. On this tree, Rust tests passed 767 (2 ignored), Clippy passed
with `-D warnings`, `cargo fmt --check` passed, and the desktop cutover
source/import guard passed. Release check, documentation (125 Markdown files,
0 errors), and surface inventory (681 rows, no drift) passed. The full Python
suite completed with 23,972 passed, 173 skipped, 63 subtests, 4 warnings, and
0 failures. That run began at `ee1389e1`; only documentation, the plan record,
and Rust formatting changed while it ran. Python source and test files stayed
identical. Earlier focused evidence includes desktop smoke 34/34,
desktop-control 437/437, install/release/source distribution 48/48, and
loopback HTTP/IPC 5 passed + 1 Linux-only skip. The installed desktop,
screen-reader interaction, tray behavior, and host integrations remain
unverified. See [current remaining work](REMAINING_WORK.md) for the remaining
release gates.

## Hosted CI evidence (2026-12-11)

Latest locally checked code candidate is `9e44624a`. GitHub PR #29 still
points to remote head
`dbe2620dde3eb7f43b79715f27e0464b47ceff89`, which is older than this local
candidate. Documentation run [48655173423](https://github.com/Harfusha/local-ai-hub/actions/runs/48655173423)
failed `surface_inventory.py --check` because coverage artifact and docs
differed (681 rows). CI run [48655173420](https://github.com/Harfusha/local-ai-hub/actions/runs/48655173420)
reported 23 Ubuntu and 24 Windows Python 3.14 full-suite failures; macOS
integration jobs were cancelled. On source candidate `f1c19922`, selected
regressions for batch FTS cleanup, three RAG cases, unavailable roots, the
maintenance lock, and compact JSON passed 7/7. On candidate tree
`4069ad0f`, `release_check.py`, `check_docs.py` (125 files, 0 errors), and
`surface_inventory.py --check` (681 rows, no drift) passed. GitHub reports no
workflow run for commit `9e44624a`; the branch remains unpushed, and no live or
release gate is closed.

## Project switcher and recovery feedback

The toolbar project switcher announces the active project, its full root and
the Ctrl/Cmd+L shortcut to assistive technology. The shortcut leaves focused
text entry alone. At compact widths, View Search moves to a separate toolbar
row so both controls stay available to pointer and keyboard users.

Settings marks the last effective telemetry mode reported by the Hub. The
visual state and AccessKit toggle state agree. An unknown mode leaves all
choices unselected. English and Czech recovery messages identify the next
available action for incomplete search results and stale or missing inventory.

## Architecture and ownership

The operator application is compiled Rust using eframe/egui 0.37, the Glow
renderer and AccessKit, with Rust 1.95 as its minimum toolchain. Its seven
primary sections are Home, Projects, Work, Knowledge, Models, Diagnostics and
Settings. [Cargo.toml](../desktop/Cargo.toml) and
[Cargo.lock](../desktop/Cargo.lock) define the dependency versions.

Models destinations are shown in four contiguous expandable workflows:
Model lifecycle, Hardware & benchmarking, Telemetry & routing, and Laya &
search. Keep each workflow's destinations together so its heading appears once;
this visual order does not change canonical destination labels.

The native application owns presentation and in-window drafts. The Python Hub
owns service state, authorization, storage, task verification, scheduling and
model execution. Closing the window leaves the Hub running. Reads do not start
the Hub; Start, Stop and Restart are explicit lifecycle operations.

Desktop copy defaults to English, independent of the host language. The Czech
option is persisted with the local desktop preferences. Screen-scoped catalogs
hold translations while canonical destinations, operation keys, provider/model
identifiers, backend values, paths and user-authored content remain unchanged.
Missing catalog entries fall back to English.

| Component | Responsibility and boundary |
| --- | --- |
| [Shell](../desktop/src/shell.rs), [navigation](../desktop/src/navigation.rs) and [views](../desktop/src/views.rs) | Native controls, project selection, view history, scoped drafts and explicit operation review. There is no embedded browser engine or resident Python GUI. |
| [Transport](../desktop/src/transport.rs) | One-shot child processes receive bounded JSON through stdin and return bounded JSON through stdout. Worker execution, deadlines, stderr progress and output draining keep process work outside the UI render path. No extra listener or persistent bridge service is opened. |
| [Adapter](../tools/desktop.py) and [dispatch](../tools/desktop_dispatch.py) | Named, allowlisted operations select one handler. Domain modules own activity, coordination, observability, models and state. Requests use the selected installation, configuration and repository root. |
| [Operator catalog](../tools/desktop_operator.py) | Administrative operations have declared fields, types, bounds and mutation confirmation. The desktop does not accept arbitrary shell commands, executables or HTTP routes. |
| [Task contracts](../tools/desktop_contracts.py) and [plan drafts](../desktop/src/plan_draft.rs) | Typed acceptance criteria produce the Agent OS verified execution contract. Plan binding carries the saved graph, exact task/session identity and observed revision. |
| [Launcher](../tools/hubctl.py), [installer](../tools/install_desktop.py) and [release verifier](../tools/verify_desktop_release.py) | Select a verified, versioned native installation. Hub and Python installation remain explicit. A missing binary produces an error instead of choosing an unversioned executable. |

## Tray and login startup

The eframe process owns one native tray icon. When the tray runtime is available,
closing the window hides it and the explicit tray Exit action follows the normal
draft-preservation prompt. If tray startup fails, the window stays visible,
shows a persistent localized warning with a separate Exit desktop action, and
ordinary close cannot silently stop the process. Explicit exit still follows
the draft-preservation prompt. A per-user instance lock prevents a second
desktop process; a duplicate launch signals the existing process to show and
focus its window. Windows uses a named per-session event and Unix uses the
per-user lock file. Settings can register
the current executable for login on Windows, macOS or Linux; uninstall removes
only a startup record that points into the owned installation.

The tray polls Hub status and `/api/desktop/resources` every 30 seconds while
work is active and every 60 seconds when the Hub and preprocessing are idle.
CPU and RAM describe the Hub process tree; memory reports PSS, falls back to USS,
and stays unavailable when neither is available. GPU utilization and dedicated
VRAM are system-wide readings and may include shared or external backends;
integrated GPU VRAM and unavailable or stale telemetry stay `N/A`. Failed polls
mark the last metrics stale with their age. Mode, stop and preprocessing actions
are disabled when Hub status is unavailable or degraded. Restart is disabled
immediately while a confirmed restart runs. CPU stays warming when the sampled
process-tree membership changes; a stable follow-up sample restores the aggregate.
Linux does not support the selected tray crate's native tooltip, so the complete
localized status stays in the menu. The current desktop suite includes the
tray state and action tests. A Windows fixture started with `--tray` and
registered one icon with the Windows notification area. The main window stayed
hidden while the Hub returned HTTP 200 for `/api/desktop/resources`. A second
launch exited and revealed the original process's window with the same icon.
Opening the taskbar menu and testing login on each platform remain separate
acceptance checks.

After a successful install or update, an existing per-user login entry is
refreshed only when it can be verified as belonging to that installation. An
unrecognized or unsafe entry is left untouched.

Login entries now pass `--tray` on Windows, macOS and Linux, so automatic
startup keeps the main window hidden while the native tray runtime remains
available. If tray initialization fails during start-in-tray, the app reveals
and focuses its window and reports the failure persistently. Focused source
regressions cover close-to-tray, explicit exit with draft protection, startup
warning, and English/Czech banner and exit actions. The installed Windows tray
failure and
minimize/restore flow have not been revalidated. Settings and install refresh
accept only the exact prior Hub-owned command when upgrading an existing entry.
The focused Python test for refreshing an owned login entry passed.

Changing the desktop language updates tray labels and subsequent tray status
without restarting the application. If spawning the tray status worker fails,
the icon and its available actions remain usable, metrics show `N/A`, and the
failure is surfaced as a diagnostic; this source behavior does not establish
installed-runtime acceptance.

The normal entry point is `python tools/hubctl.py desktop`. Development and
installation selection use `LOCAL_AI_HUB_ROOT`, `LOCAL_AI_DESKTOP_PYTHON` and
`LOCAL_AI_CONFIG`, or the installation chooser. The adapter runs trusted code
from that selected checkout. The Hub retains its HTTP and MCP APIs; removed web
UI routes do not provide another operator interface.

## Shared interaction and data contracts

These requirements apply to every capability in the matrix below.

| Contract | Required behavior |
| --- | --- |
| Scope and ordering | Requests retain installation, project, selected record and revision context. Late responses cannot replace a newer scope or grant authority to an edited draft. Task operations require an explicit repository root and reject global aliases. |
| Draft preservation | Navigation, refresh and failed writes preserve changed forms. Success clears only the exact submitted draft; edits made after submission stay unsaved. Project/installation changes and close offer review, keep-working and explicit discard. Drafts live in the current window and do not promise crash recovery. |
| Mutation review | Confirmations show the target and relevant inputs/revisions. Escape cancels. Revision conflicts require a fresh observation. Unknown outcomes require inspection, not automatic replay. Busy lifecycle/transfer mutations cannot be silently abandoned by closing the window. |
| Results and history | Activity distinguishes successful, failed, unknown and unreported outcomes. Selecting a record opens full-page details. Request pages keep up to eight recent background result summaries in the main scroll and direct the operator to Operations for more. Back returns to the same view. Task input and output appear as separate sections when present. A verified request ID searches for its stored trace even when the live trace identity was obscured. A unique match offers separate reviewed reads of the stored input and output. Batch dismissal applies only to explicit successes. Navigation restores filters, records and drafts without replaying writes. Exact task and trace links override unrelated inventory filters. |
| Bounded work | Inventory pages, cursor reads, process output and inspector rendering are bounded. The generic inspector caps flattened fields at 12,000 and adapter responses at 8 MiB. Missing collections are distinguished from empty collections. |
| Freshness and visibility | The focused health cycle is lightweight and runs at 30-second intervals. Per-view refresh and F5 coalesce work for the active scope. Opt-in following pauses when hidden; background rendering does not create unrestricted polling. |
| Honest telemetry | Missing, unavailable, stale, estimated and measured values remain distinct. Charts retain gaps instead of substituting zero. Loaded-page counts, sampled requests and recorded outcome events are identified as such. Credentials and sensitive fields remain redacted. |
| Native usability | Seven primary sections and focused quick tabs keep common navigation visible; searchable “More views” exposes every advanced destination without repeating the full directory beside the workspace. Its filter clears when navigation would hide the current destination. Ctrl/Cmd+K searches all views; Ctrl/Cmd+L selects a project; Ctrl/Cmd+F focuses search; Back/Forward and Alt+Left/Right restore navigation. Narrow/wide layouts, light/dark/system appearance, keyboard focus and text labels remain usable without relying on color alone. |

## Capability and acceptance matrix

Each row describes a current implementation contract. The automated evidence
map below identifies its tests. Implementation and headless coverage do not
replace the platform checks in **Remaining release acceptance**.

| Capability | Native surface | Required behavior and acceptance boundary |
| --- | --- | --- |
| Connection and lifecycle | Home, toolbar, Service health | Show online, offline, warming and stale states. Explicit start is idempotent; restart/stop use verified process ownership. Never kill an unrelated listener. Hub lifetime is independent of window lifetime. |
| Project overview | Home | Group only registered roots with explicit Git/canonical identity; exclude explicit unregistered RAG-only index workspaces from project/root totals, while retaining unknown registration as unknown and exact per-root status/open actions. Show a loading skeleton only while an initial snapshot is expected, and preserve unknown/degraded inventory as unknown rather than inventing empty results. |
| Workload overview | Home → Performance & health | Distinguish sampled active requests from total counts. Show queued/running scheduler, async job and work-order observations, failures, rates, latency and queue wait when reported. Duration ranges and drilldowns retain scope. The Home current-work preview keeps active API requests separate from scheduler running/queued jobs, labels API `age_ms` as request age and scheduler `service_ms` as service time, shows known source/model/wait/reason data and links each row to its matching inventory; a fully empty state requires both enabled, non-degraded sources to explicitly report zero, while missing, disabled or incomplete sources and missing row details stay visible instead of implying no work. When counts are known but usable rows are missing, it keeps API requests, scheduler running jobs and queued jobs separate, and adds a direct link for each positive count to its matching active-request, running-job or queue inventory. Footer calls the combined total reported records because a scheduler job can reference the same API trace; it does not claim unique work or deduplicate. The overview displays backend-reported generation cache hit rate only when inference events are present and the rate is valid; zero-event periods are labeled as having no recorded inference rather than a fabricated 0% rate. Explicitly failed or degraded resident-model inventories stay “Not reported”; stale inventories show the last known model with a “Last reported” label. Under the selected pricing profile, it shows conservative and realistic net input/output channels plus modeled cache-read tokens and cost when backend breakdown fields exist; missing details stay explicitly unknown. Currency estimates are shown only when `estimated_savings_pricing_mode=input_output`; `incomplete` preserves token counts, hides total and cache-read prices, and states “Estimated cost unavailable: incomplete data.” **Source:** the three “At a glance” count tiles now read their own enabled, non-degraded observability/scheduler components. Failed, degraded, warming and unknown sources display `—`; a healthy explicit zero remains `0`. Targeted test `overview_latency_preserves_missing_observations_and_real_zero` covers failed/degraded sources and a healthy zero. The Czech degraded-health AccessKit interaction test verifies the localized Inspect health action is visible and opens Runtime health. **GUI:** this exact preview has not been inspected at 800/1200 px in an isolated running window; treat layout and interaction as unverified. |
| Host resources | Hardware and Accelerators | Show reported CPU/GPU/NPU and RAM values with measurement/estimate basis. Global GPU reservations show owner, generation, expiry and unknown/reaped states; inspection provides no operator release shortcut. |
| Request history | Requests and Active requests | Requests loads cursor pages of up to 250 rows. The accessible text search names request ID, route, model, project, agent and error; the text search is sent to the retained-history endpoint before cursor paging, while action/status/time filters and sorting still apply immediately to the loaded page. A shown-versus-loaded count makes the remaining page-local filter scope clear. Telemetry history has no server-search parameter and explicitly labels search and filters as loaded-page only. **Reset filters** clears them and returns to the newest page; **Newest**, **Newer** and **Older** navigate retained pages. A per-row **Trace** action searches the exact request ID from either the wide table or compact card, while clicking the ID still opens request detail. Active requests shows the current-process total and pages of up to 24, with its text filter limited to the loaded page. Active rows retain verified correlation IDs and measured age. HTTP status, operation outcome and unreported result are separate. Trace search clears conflicting saved filters. A trace with a recorded exact request ID links to Service logs with that ID as the filter on the latest Hub log page. Historical matches by stored ID carry unverified correlation. A successful response with a missing or malformed collection, or a failed response with no known rows says **Records unavailable**, hides the zero-loaded count and detail hint; any returned rows stay visible. A successful present empty collection stays **No records returned**. [Focused regression test](../desktop/src/window.rs#L3400) covers missing, null and non-list, empty, and failed responses with and without known rows; AccessKit render covers 800/1200 px in English and Czech. The isolated Windows debug window's live AccessKit tree showed **Records unavailable** and the missing-collection warning without a zero-loaded count or detail hint; screen pixels were not inspected. Installed GUI remains unverified. |
| Request traces | Request traces and Activity | Index filters apply before paging. Local recorded input, thinking and output remain distinct and are displayed as captured; index metadata and exports are redacted. The live preview returns bounded latest output/thinking with explicit offsets. An in-place retained-content reader shows 8,192-character windows from one bounded server page and preserves trace selection on failed or stale reads. Reviewed numeric content reads use the same reader. Cursor streaming handles deduplication, gaps and reset. The global Activity list shows up to 500 locally held events and offers 50-row older pages through `/api/live?before=…`; this cursor is separate from the live `after` cursor, and older events retain the active filters in the same main scroll. The server may clamp the requested page size, so history exhaustion uses the reported `oldest` retention boundary against the minimum sequence in the page, not a short-page length heuristic; a page without backward cursor progress stops with a warning. A server page can move backward while the desktop 500-row/8 MB retention limits drop its older rows; when the oldest retained sequence does not move after merge, Activity reports this local history limit separately and stops requesting pages rather than claiming server history is exhausted. This extends Activity with a desktop workflow: the historical page exposed older/newer paging for per-trace events (`dashboard_trace_presentations.ts::loadTraceEventPage`), not global Activity. Scrolling away pauses live following; Jump to latest resumes it. An empty Activity feed reports “No recent activity yet” without showing the generic response inspector as an event; the raw response remains opt-in through Technical data. Export uses bounded redacted data. Missing retention is not an empty trace. |
| Endpoint measurements | Endpoint analytics and Telemetry history | Preserve process/window and optional project scope, filters, traffic/latency charts and bidirectional pages. Reset/purge confirms the exact project or explicit global target. Scoped reset leaves other projects intact. |
| Async jobs | Async jobs | Bounded metadata inventory supports action/state/time filters, sorting, attempts, progress, errors and exact task links. Inspect result or cancel by exact ID. Retry is limited to known-safe reviewed cases; unknown outcomes require inspection. Inventory excludes request/result payloads. |
| Work orders and recovery | Work orders and Recovery journal | Root-scoped state inventory, task links, exact status, cancellation and confirmed continuation answers. Recovery pages expose bounded metadata/outcome, exclude their own read event and do not leak request/response payloads. |
| Task contracts | Tasks and Work Center | Create/edit canonical goal, description, criteria, non-goals, constraints, risk, SLO, root and session with ownership/revision checks. Criteria require `source_review:`, `test:` or `benchmark:` evidence. Completion requires current Agent OS receipts; declared status is not verification. |
| Plan execution binding | Plans → Create execution task | Carry saved criteria and the full verified execution graph into the task draft, preserving dependencies and metadata. Bind only the exact created task/session to the observed plan revision. Dirty drafts cannot authorize binding; backend contract equality is authoritative. |
| Verified execution | Work Center, Plan execution and Knowledge | Page obligations and newest-first receipts separately; retain stale/failed/superseded evidence and retention gaps. Independent critic identity and task binding gate completion. Steering and problem defer/reject/resume/publish retain spec/plan revisions. See [Verified execution](VERIFIED_EXECUTION.md). |
| Plans and board | Plans and Plan board | Search/filter tasks, compact Kanban, declared versus verified progress, create/edit/archive, task create/edit/delete/move, dependencies and specification references. Revision checks preserve omitted graph/JSON metadata. Editing a title cannot imply completion. |
| Agent coordination | Session briefing, Semaphores, Leases and Worktrees | Show partial-data/plan warnings. Semaphores retain exact owner/name/capacity/TTL; release uses observed ownership. Worktree inspection/release/prune is scoped and reviewed. No implicit destructive cleanup or force release. |
| Projects | Project inventory and Indexing controls | Register/reindex/pause/resume/unregister and purge use explicit targets. Global preprocessing/cleanup confirms broader scope. Search/filter/sort pages of at most 100 repository groups; keep a group together and move unavailable roots into a distinct missing-folder section without dropping exact-root actions. The old web table exposed status and sort beside search; the 1500 px Czech desktop capture still puts both behind one menu. In the same capture the project card repeated 5% overall next to the phase name while the phase detail showed 61/3635 files (1.7%). The corrected wide source separates current phase from the ring’s Overall progress label. The updated desktop also brings status, sort, and worktree grouping beside search when the content area is wide, and retains the single filters menu when narrow. All 38 targeted Projects checks passed, including the Czech and English 1200 px and compact frames. A subsequent synthetic native capture displayed the Czech controls on one line at 1500x950; the 1046x825 capture retained the filters menu. The installed version was not changed. |
| Project configuration | Projects → Settings | Edit typed scope/model/context/file handling, including entry points and pinned context. Relative paths reject traversal and invalid absolute/glob input where forbidden. Raw-file SHA revisions protect saves and preserve unrelated TOML fields/comments. |
| Memory and incidents | Memory, Incidents and Knowledge | Agent OS memory uses permitted explicit identities/scopes with list/find/get/record/delete and confirmed compaction. Repository facts and negative knowledge use versioned Knowledge preview/save. Incidents use root-scoped query/status; recording uses the selected exact project, a read-only preview bound to its digest and observed revision, and a final confirmation before save. The synthetic GUI scenario `incident_creation_reviews_exact_project_preview_before_confirming_save` verifies the pending write payload without contacting a live Hub. Retired direct repository writes are rejected. |
| Repository knowledge | Knowledge workspace | Catalog, query, diff, impact, schema validation, reviewed preview/save, batches and remediation retain exact revision/digest authority. Published problem decisions and portable handoffs preserve ancestry and immutable receipts. Changed inputs invalidate publication; duplicate labels retain scope context. |
| Git changes and commits | Changes & commits | Bounded summary/details/delta preserve observation and continuation revisions. Exact-hunk staging, verification manifests, reviewed sequences and publication retain preview digests, exact trees and receipts. Recovery cannot invent successful publication. Release/PR drafts are read-only. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md). |
| Approved commands | Commands and Approved actions | Show observed running/recent status, exact working directory, age, timeout and block reasons. Command text and arguments stay redacted. Wide layouts use a compact table; narrow layouts wrap rows. The fixed catalog provides typed fields and native path pickers. Supervisor state comes from the live catalog. No free-form shell or arbitrary command passthrough. |
| Models and routing | Models overview, Installed models, Loaded models and Ollama | Searchable 50-record card pages distinguish configured, installed, resident, routed and available models. Loaded models show the reported runtime and measured memory or context when available. An unavailable or stale residency probe remains **Unknown**; only a fresh empty inventory means **None loaded**. Partial observations retain confirmed rows and mark the coverage gap. Exact-model benchmark and detail actions preserve selection. Ordinary Laya advisory execution selects an available compatible device and makes one requested inference without a hidden quality-pass preflight while preserving installed checkpoint SHA-256 verification; quality/execution evidence remains **NOT_EVALUATED**/**NOT_VERIFIED** unless independently recorded. Search runtime cards show Enabled and Loaded separately; enabled but not loaded does not mean load failed. Embedding remote code stays disabled for pinned hashes alone; only explicit `trusted_remote_code_operator_override` enables it, and the focused trust-remote-code tests pass 4/4. Pull is opt-in. Deletion requires a fresh nonresident observation. The read-only routing view lists configured model roles, embedding/reranker backend and device, provider/fallback flags, cloud-vision settings and execution limits. Model/provider settings edits use the canonical operator allowlist in Settings. See [resident-state regression](../desktop/src/views/models_library_tests.rs#L164), [Laya single-advisory regression](../tests/test_laya_runtime.py#L379), [embedding trust gate](../tests/test_embedding_cache.py#L650), [allowlisted model values](../desktop/src/records.rs#L651) and [Settings](../desktop/src/views/settings.rs#L1). |
| Retrieval runtimes and adaptive optimization | Embeddings & reranker and Adaptive optimization | Show actual versus configured backend/device, load errors, cache reuse, batching, memory policy, tuning observations, retained learning and evidence reuse. Missing, stale, warming, disabled and failed dependencies remain explicit. Read-only inspection does not start models. |
| Retrieval indexes | RAG index review | Bounded 100-record pages distinguish available, missing, unverified and unknown indexes. Stale offsets are recoverable and search describes the loaded page. Inspection does not imply destructive cleanup. |
| Benchmarks and evaluation | Benchmarks, Evaluation and drift reports | Hardware benchmark, suite/prompt evaluation, reports and same-prompt auto/high comparison review exact inputs and inference/telemetry effects. Dedicated result views preserve token-count basis, context/memory evidence, per-case output and failures, prompt expansion and reported drift denominators. Comparison preserves both independent responses, partial failure, timing and explicit unknown outcomes without replay. Cached output is not fresh generation speed. Matched Hub on/off reports retain actual server windows, evaluated sample counts and gate verdicts. Stored results are distinct from live values. Synthetic tests do not certify real model quality, capacity or performance. |
| Laya collection | Laya capture | Show collector enablement, queued/persisted samples and observed training/retrieval counters before the existing capture reasons and stages. Collector availability, scope and stale data remain explicit; counts do not prove model training or quality. |
| Vision input | Vision workspace | Native PNG, JPEG and still WebP selection inspects decoded format, dimensions, byte size and hash. Confirmed transmission revalidates the exact bytes. Saved Browser Bridge captures have a separate paged chooser and require explicit server readiness before review. Bounded results link to the exact request trace. |
| Operational logs | Diagnostics → Service logs | Fixed sources expose Hub, stderr, supervisor, llama.cpp and configured agent JSONL. Authenticated reads use source IDs, never arbitrary paths. Pages are at most 512 KiB with 100/250/500 physical lines; cursor identity detects rotation/truncation. Copy preserves original text/multiline context. |
| Agent and process inspection | Task blackboard, Managed processes and Agent swarms | Exact task links retain owner/version context. Managed output is bounded to the latest 30 lines/8 KiB. Process/swarm lists have 100-record pages, bounded offsets and explicit roots. Returning to inventory restores filters/page. |
| Diagnostic interpretation | Observability, Workflow usage, Repair priorities and Hub capabilities | Link state, circuit breakers, errors, recording availability, audit and recovery. Seven-day workflow values count outcomes, not unique tasks. Repair evidence includes confidence/source coverage. Configured capabilities differ from runtime health; Laya displays reported runtime/capture state. When task access is configured, Hub capabilities exposes **Open Tasks** beside the configuration explanation instead of burying the common route in a feature card. Its compact 800×500 and standard 1200×760 render regression passes. |
| Operator settings | Settings | Canonical allowlisted hardware, preprocessing and feature settings show default/effective/source. Save changed fields with the observed revision; reset is confirmed. Credentials, arbitrary paths and internal tuning are excluded. Telemetry off/minimal/full has separate review and retention disclosure. |
| Activity mode | Settings → Activity mode | Display observed mode separately from the proposal. Applying active, gaming, maintenance or preprocessing requires review. Maintenance gates agent work before Agent OS database access; operator health/mode/app controls remain available. |
| Instructions and client setup | Instruction compression and Client integrations | Stage the configured model or override for one root or explicit all-agent scope. Reuse staging directory across review/apply/restore; manifest review binds exact bytes/SHA. Client status/detect/preview/inject/remove/config and agent generate/deploy use the typed catalog. |
| Transfers and maintenance | Export & restore and Maintenance | Primary archive actions remain above indexing details. Project export shows the selected root's indexing state, observed content counts (File references, Processed search files, File cards) and measured progress before review; absent counts display “Not reported”, never zero. A Windows development build completed an isolated ZIP export and kept the recent scoped index status visible beside the result link. Partial data remains explicitly exportable. Bounded ZIP transfer uses exact roots, native pickers and progress. Dedicated receipts preserve exact file/project identity, restored counts, incomplete imports, cleanup/recovery and unknown outcomes. Encrypted diagnostic export keeps its password out of generic results, requires reveal/copy and clears on navigation. Named DB optimization, expired-data purge, agent cleanup, trace purge, stats reset and build-cache cleanup review exact effects. |
| Updates and installation | Settings → Updates | Check the current candidate; install only an eligible observed version/revision after confirmation. Desktop-local identity controls updates. Versioned installation, checksums, atomic receipts, rollback and one-time migration remain transactional. Native launchers and explicit headless opt-out survive upgrade. |

### Observability source limits

Logs expose retained sources available to the configured Hub. The catalog caps
numbered Hub archives at 64 and stderr/supervisor archives at three each; larger
configured/observed retention is reported explicitly. Archives are separate
sources, not a fabricated continuous stream. Follow refreshes the latest bounded
page every five seconds while focused, and pauses on older pages, navigation or
read failure.

Agent telemetry reads the Hub-configured recorder path. Off/minimal mode may
still have retained events; minimal counters belong to the producing process.
Other MCP/hook processes may have another recorder. The app does not search
unrelated directories. Audit reads separate SQLite events. OS service logs,
unrelated provider installations and independently managed Ollama logs are
outside this catalog. Unrecorded/expired events cannot be reconstructed from
current counters.

## Overview comparison: behavior to preserve

| Workflow | HTTP dashboard | Native decision |
| --- | --- | --- |
| Cloud savings | Strict and modeled dollar amounts under a selected profile; input and output are priced separately. | Keep one range and selector on Overview. Show signed input/output subtotals and mark incomplete pricing unknown instead of guessing. Preserve the native drilldown. |
| Where the hub is busy | Overall workload, health, trends and slow/failing endpoint hotspots together. | Home now puts loaded residency and recorded per-model inference counts beside the same-profile savings range and endpoint counts, then shows HTTP event volume, p95 latency, average queue wait and current API/scheduler work. Residency is not model use; HTTP events are not labeled as a rate. |
| Recent requests | Status and timing in a compact operational list. | Keep native exact trace links and accessible details; name known Hub actions with their human labels and use a generic fallback for unknown actions. Keep raw action keys and full roots inside expanded technical details. Small-window and stale-data behavior remain separate checks. |

The December 12 Overview change adds three real, scope-bound charts and a
five-row live-work preview to both all-project Home and project Home. Each chart
keeps unavailable samples as gaps, names its units, shows sample count and last
observation time, and explicitly avoids a trend claim from one sample. The
model line uses recorded inference events by model and period; it does not
guess the last model from the resident inventory. The current-work preview
keeps active HTTP requests separate from scheduler-running
and queued jobs; it shows source/model/wait/run/reason only when reported, marks
stale observations, identifies truncation and links each row to its matching
inventory. HTTP rows do not claim a model or queue time because the active
request endpoint does not expose either. Missing scheduler wait samples are not
plotted as zero. On compact widths rows wrap into cards;
wide layouts use a table with horizontal scrolling only.
The empty state says no current work only when both API and scheduler report
explicit zero counts; a missing or incomplete source is named without claiming
that work is absent. Known active rows remain visible when the other source is
missing. When counts are known but usable rows are absent, API requests,
scheduler-running jobs and queued jobs remain separate. The footer describes
their combined count as reported records: a scheduler job can reference the same
API trace, so the count is not a count of unique user work and is not deduplicated.

Current source verification (2026-12-12): the debug desktop binary builds and
`git diff --check` passes. Targeted Rust filters pass for Overview/Home (15/15
each plus the dedicated first-screen check), Requests (69), Activity (30),
Tasks (70), Projects (81), Knowledge (55), Models (52), Search (43),
Diagnostics (15), Settings (7) and archive transfers (16); filters overlap and
are not a full-suite count. `cargo fmt --check` still reports formatting diffs
across the shared dirty worktree, so no mass reformat was applied. Earlier
Windows renderer and IPC walkthroughs remain useful for their tested paths but
predate these working-tree changes. Current chart placement, sample summaries
and compact project navigation have headless interaction/geometry evidence,
plus fresh CUA screenshots from the exact debug executable at 1200×687. Home
showed zero registered roots, scheduler zero counts and an unknown API request
state; its current-work message correctly says the overview cannot confirm no
running requests. Observability showed an Ollama-offline signal before active
work, then Logs/Traces/Errors shortcuts before error groups and the runtime
trend. This confirms standard-window visual ordering and the partial-data copy.
Current-source 800×500 remains headless-only; chart details below the initial
viewport and installed-product acceptance remain open. The earlier monitor
capture failed at `IGraphicsCaptureItemInterop.CreateForMonitor`
(`0x80070057`); it was not used as current evidence.

The focused current-work regression adds one case for each partial-source
direction and preserves a known active API row. The current Home/global native
render cohort passes 31/31 tests; compact workspace and Service health layout
regressions pass. The rebuilt candidate's isolated Windows smoke passed
foreground focus, repeated F5 Projects inventories, minimize and Hub-after-exit
checks. A separate 30-second interactive screenshot run navigated away from
Projects; its Projects-only F5 assertion then failed by design, so that run
provides screenshots, not lifecycle acceptance.

An additional isolated Windows pass used the same debug candidate, a temporary
app settings file and an empty loopback Hub. Home showed no registered roots,
scheduler totals of zero, unknown active-request count and no telemetry
samples. Activity showed no recent events and explicitly reported the model
runtime offline. Request history showed telemetry disabled and reload guidance;
Active requests exposed the missing record collection instead of claiming an
empty live list. The isolated config had `observability.enabled=false`, so this
proves unavailable-source handling, not the enabled empty-list response.
Settings switched from English to Czech and back. Activity
mode remained `Not reported` with Apply disabled until refreshed; telemetry
controls remained disabled until a current configuration revision was loaded.
Accessibility navigation confirmed these states. CUA monitor capture failed
with `IGraphicsCaptureItemInterop.CreateForMonitor` (`0x80070057`), so this pass
does not add pixel-layout evidence. No installed Hub or user data was used.

Current dirty-WIP source at HEAD `f6b42161` built successfully with
`cargo build --manifest-path desktop/Cargo.toml --locked --target-dir desktop/target/goal-smoke`.
The isolated online smoke run using that binary exited 0: a visible Win32 window
appeared in 0.46 s, adapter readiness arrived in 0.69 s, two F5 refreshes
returned Projects inventory, minimize succeeded, and Hub stayed ready after
desktop exit. Live AccessKit navigation showed Projects' zero-project state,
Home's unknown API count separate from scheduler zero counts, and project-bound
empty states in Tasks and Knowledge. Models showed model use as unreported.
View Finder narrowed to Endpoint analytics and opened its disabled-stats error
with a reload action. The 25 s interactive run ended with
`Native F5 refresh did not reach the isolated Hub with a successful Projects inventory`
after view navigation; it is not counted as a passing lifecycle run. GUI pixels,
installed behavior, DPI scaling and the real-data endpoint counts remain
unverified.

On 2026-12-13, a fresh dirty-WIP candidate was built with
`cargo build --manifest-path desktop/Cargo.toml --locked --target-dir desktop/target/goal-smoke`
(exit 0). The isolated online smoke command
`python tools/desktop_smoke.py desktop/target/goal-smoke/debug/local-ai-hub-desktop.exe --online-hub-root <HUB_ROOT> --sample-seconds 2`
exited 0: the Win32 window appeared in 0.46 s, adapter readiness arrived in
0.69 s, both F5 refreshes returned the isolated Projects inventory, minimize
was verified, and Hub remained ready after desktop exit. AccessKit showed the
Projects empty state with Open folder and Load projects; Home kept scheduler
zeros separate from the unknown API request count and said no empty state was
confirmed; Tasks and Knowledge requested an exact project; Models left usage
unreported instead of inferring it from installed or loaded models. The longer
25 s smoke was interrupted by navigating away from Projects, so its expected
Projects-only F5 assertion failed. These checks cover isolated empty/offline
flows only; installed GUI, rendered pixels and real retained telemetry remain
unverified.

After adding the separate local-history-limit state, the Activity filter passed
35/35, including the three-event 3 MB fixture that proves sequence 100 is
dropped by the 8 MB merge cap while the UI reports the local limit, plus an accessible Czech explanation. The full native-view accessibility test passed across all views at 800×500 and 1200×760 in both themes and locales after the Model inventory ComboBox label fix; focused `model` and `search` filters passed 67 and 53 tests. The current
candidate rebuilt successfully with the isolated target. A fresh online Win32
smoke exited 0: first window 0.47 s, adapter readiness 0.75 s, two F5 refreshes
returned Projects inventory, minimize succeeded, and Hub stayed ready after
desktop exit. This empty telemetry fixture does not exercise Activity older
pages or populated model use; pixel capture remains unavailable.

After the RAG query-route and runtime loaded-state wording changes, the current
dirty source at `f6b42161` rebuilt successfully with the isolated target.
`views::model_runtimes::tests` passed 10/10 and `rag_search_trace_` passed
3/3. The next fresh isolated online smoke against the same candidate exited 0:
the owned Win32 window appeared in 0.48 s, adapter readiness arrived in 0.74 s,
one F5 refresh reached the isolated Projects inventory, minimize was verified,
and Hub remained ready after desktop exit. Resource samples recorded about
106 MB idle RSS, 107 MB active RSS and 101 MB minimized RSS; the active interval
was one second, so CPU values are a short smoke sample, not a performance
benchmark. This verifies one real empty/offline native-window journey, not
populated layout, installed behavior, DPI scaling, or current retained telemetry.

The rebuilt candidate was then opened with a unique temporary app-state path
and a Hub root containing no installation. Windows AccessKit showed the Hub
installation recovery prompt, its trusted-root selector, and an unavailable
Projects view. `Ctrl+K` then Enter reached Overview by keyboard. Overview
reported unmeasured API/scheduler counts, absent telemetry samples, and
unavailable project inventory explicitly; it did not infer zero work. This is
current-candidate accessibility evidence for offline recovery, not populated
workflow acceptance. Win32 monitor capture failed with
`IGraphicsCaptureItemInterop.CreateForMonitor ... 0x80070057`, so pixels,
layout, DPI, and color contrast were not verified. Alt+F4 hid the window while
the process remained resident; the isolated test process was then stopped.

## Historical web operator workflows

Use the [last pre-cutover revision](https://github.com/Harfusha/local-ai-hub/blob/02e052d6aca917e2a85ffcb6a1074d3f43aea1d4/src/local_ai_hub/ui_static/dashboard.html)
as the user-facing baseline; merge `232a4e23b0554d7e96fd51f4a891d9309cfb18b4`
is the migration boundary. The baseline HTML contains 82 buttons, 21 selects
and 34 inputs, with 124 unique IDs across those controls. The additional
textarea `visionPrompt` brings the total to 125. An exact-source
comparison confirms all 125 baseline IDs are represented in this crosswalk.
The baseline-only `agentOsRecordIncBtn` is mapped to the native reviewed
incident-creation flow even though it is absent from the later snapshot.

The separate final retained snapshot at `027ea609` contains 91 buttons, 23
selects, 37 inputs and three textareas, with 141 unique static control IDs.
Those later-only controls, including Knowledge-specific controls, are
supplementary and are not baseline requirements. The crosswalk also maps 59
literal interactive IDs from the 20 baseline TypeScript modules and the
dynamically generated event pager. These ID inventories are coverage checks,
not evidence of working behavior. Compare each meaningful workflow by the
user's question, the data and actions shown, desktop location and steps,
the keep/borrow/combine/omit decision, and source versus GUI evidence.

| Web section | Native workflow | Current evidence |
| --- | --- | --- |
| Overview | Home, Performance & health, Hardware and Models | Native cards map reported counts, health, pricing-profile estimates, timing and cache evidence. The compact graphs expose their latest three sample ages and values as readable text, with missing measurements kept as `—` and event units localized. Charts appear before detailed health metrics; a headless viewport check keeps project tools and live health together on the first screen. Current work keeps API and scheduler counts separate, shows a full empty state only when both report zero, and names the missing source otherwise; the current-source regression for both partial-zero directions passes 1/1. Model activity distinguishes installed/resident models from recorded inference and now renders the latest model use. Fifteen focused Overview tests pass, covering the chart values, data gaps, current-work destinations, partial failures and model-use projection; fifteen Home tests and the first-screen check also pass. Recent request rows use human action labels with generic fallback for unknown actions; the English/Czech render tests pass 2/2. Incomplete pricing hides cache price while retaining token values and names incomplete data; the English/Czech 800/1200 px test passes 1/1. Recent request rows and the Performance project list show the final project path component; exact roots remain in Technical details or on hover. The Windows window displayed aggregate project scope against an isolated live Hub. |
| Requests | Request history, Active requests, Request traces and Endpoint analytics | A focused Rust run passed 72 request-filtered tests. Coverage includes outcome versus HTTP status, current-page action counts, time filters, exact identity-to-trace navigation, redacted errors and unknown outcomes. The 12,000-row list test opens an exact request detail, returns to history with its identity and filter intact, scrolls from the focused filter to the last row, then opens that exact detail. The separate Trace action opens an exact-ID trace search; its headless interaction and compact/800/1200 px bounds are covered. Endpoint `Failing` scope uses `issues:failing` and applies the same scope before ranking; its focused filter/ranking tests pass 2/2. Recorded `/api/rag/search` traces now show query, mode/provider, ranked results, snippets, scores and source paths with available line or chunk locations; fallback and stale-index state stay explicit; query-route qualification is described as blocked before backend loading; stale-index fields independently control reindex guidance. Declarative Knowledge query remains separate and reindex uses the existing selected-project controls. The 3 new RAG render tests pass at 800/1200 px; the RAG trace native GUI remains unverified. An isolated Windows window at 800/1200 logical px and 120 DPI displayed Request history with an amber “Telemetry disabled” state, Settings path, Reload action and sensitive-content note; the card wrapped without clipping and pagination controls flowed onto additional rows at 800 px. Populated rows, trace navigation and older-page interaction remain unverified in a GUI. Request lifecycle and recorded outcomes stay separate. The focused `action_endpoint_filter_is_primary_wrapped_and_counts_loaded_rows` test passed 1/1; one offline debug build from the current checkout succeeded. A fresh candidate ran with isolated desktop storage and config, but the Requests GUI journey remains unverified: CUA exposed the native accessibility tree but denied all input (`GetCursorPos failed: Access is denied`) and monitor capture; the installed app was left untouched. |
| Tasks | Tasks, Run history, Work Center, Incidents, Memory and verification | Task forms and retained runs use exact project scope. The current task editor keeps outcome and acceptance criteria together; description, scope, risk and other optional settings live in Task settings, which shows the current scope and risk even when closed. Opening it preserves every field and the current task identity. The current AccessKit regression covers initial compact view, expansion and 520/1000 px reflow; narrow and wide visual acceptance remains pending. Earlier evidence: the Windows window accepted keyboard input and marked the task draft unsaved; trace payload reads retained selected-field confirmation. The baseline-only `agentOsRecordIncBtn` maps to the native incident composer: a headless interaction previews the exact synthetic project, checks matching digest/revision and reaches the final confirmation without dispatching a save. Earlier focused evidence includes eight incident desktop-dispatch tests, a temporary-root backend preview/save integration test, the AccessKit incident-layout render at 390 and 1100 logical px, and a 70-test task-filtered run. These checks predate the current editor-field move and collapse; no production write was performed. |
| Coordination | Plans, Plan board, Semaphores, File leases, Session briefing and Worktrees | Native list navigation uses the observed Hub continuation cursor. Selected plan-task context now shows recorded work status, nonempty next action and blocker without opening the editor. Moving a task requires an explicit valid status and resets that choice when the selected task changes. The 800×500 AccessKit test and all 10 plan-navigation tests pass; 44 plan-filtered Rust tests pass for cursor continuation, exact selection, revision-bound drafts, reload conflicts, dependency retention, next-step progress, execution binding and explicit review. Mutating controls retain their explicit review. Populated native GUI remains unverified. |
| Projects | Projects, Index inventory, Project settings and Knowledge | Native cards identify exact roots. At 390 px, the narrow project page heading now keeps its view chooser to one row while exposing the full scope to accessibility; primary project actions remain in the viewport. The focused project suite passes 81 tests. Knowledge browse/search/review coverage passes 55 tests, including loading/failure states that keep stale hits hidden and technical errors behind disclosure. The Windows window displayed four synthetic registrations, distinguished a missing folder, paged the Home inventory and opened the selected project. Missing-root state now offers a direct registered-project picker plus reload; 4/4 selected-root and 4/4 missing-project tests pass. Prior GUI evidence predates this control, so installed recovery remains unverified. |
| Commands | Commands and Approved actions | Native actions use a typed catalog. Tests cover catalog states, explicit recovery and the unchanged operation confirmation. |
| Models & search | Models, Accelerators, Installed and Loaded models, Retrieval runtimes, Benchmarks, Evaluation and Vision Review | The native views distinguish reported settings, measured availability, estimates and model execution. Search runtime cards show Enabled and Loaded independently; enabled but not loaded stays distinct from a load failure. Ten focused Rust tests pass, including 800/1200 px rendering and Czech labels. An isolated Windows window at 800/1200 logical px and 120 DPI displayed Model statistics with empty/offline snapshots; it showed unavailable aggregate scope and no invented rows. The narrow-width warning now wraps when needed. Populated inventory, installed-model grouping and live backend remain unverified. Vision Review accepts a local image or a previously committed Browser Bridge capture. The focused Rust `model` and `search` filters pass 67 and 53 tests, respectively. |
| Service health | Service logs, Runtime health, Recovery journal, Diagnostics and Repair priorities | Runtime health now includes current telemetry error groups with count, component, operation and last seen, plus queued/running job trend points from periodic runtime snapshots. Unavailable or stale telemetry is not charted. Service logs now reset text and severity filters together in one contextual action; an AccessKit click test confirms both filters clear. On the current isolated target, the log-workspace filter passed 15/15 and the `observability` filter passed 40/40, including compact-window health signals, telemetry error groups, stale-row suppression and direct destinations. Log source, pagination, reliability and diagnostic authority remain in their native views. Historical dependency-health state is not emitted by the current snapshot API. |
| Settings | Settings, Activity mode, Updates, Agent setup and Client integrations | Native scope and revision checks protect settings changes. Telemetry and activity changes use the explicit confirmation flows. Seven settings-filtered Rust tests pass. |
| Transfers | Export & restore and Maintenance | The native picker routes import and export into explicit review. Exact-root receipts preserve file, project, byte count and partial recovery. Focused runs passed 16 archive-filtered Rust tests for partial/failed/unknown results, receipt paths, progress history, secret redaction and input gates, plus 8 export-readiness tests for exact roots, honest progress and partial/stale state. |
| Activity | Activity, Agent events and full-page records | Native history and event views keep exact request links and distinguish retained evidence, failed operations and unknown outcomes. One filtered event list shows time, source, event, action, outcome and duration; inference rows show the recorded model beneath Action without adding a column. The existing Event source filter already matches `event.model`; 1-hour/24-hour filters, reset and matched count stay visible. Activity exposes up to its 500 locally held events in the main scroll; **Older events** fetches 50-row `before` pages separately from live `after` updates and preserves active filters (see Request traces). Missing timestamps remain in Any time and are counted when bounded windows omit them. Exact verified request IDs open trace search. Activity no longer duplicates the same data in a generic Records table. Earlier Win32 evidence showed the no-events state; current read-only `GET /api/live?limit=200` returned 200 rows and zero inference rows. Source evidence: `http_admin.py::_handle_get_live` forwards `APP.telemetry.live`; `telemetry_events.py::_clean_event` retains sanitized `model`; `service_generation.py` records the selected candidate as `result.model` and keeps `requested_model` separate. `records.rs::event_matches_filters` already searches model. Added `activity_shows_recorded_model_only_on_inference_rows_in_both_layouts` plus a model-search assertion; both focused Rust tests passed independently, covering model visibility at 390/800 px in English and Czech and the existing model-search filter. Native GUI remains unverified: CUA input was denied and monitor capture failed in the prior acceptance attempt; this change did not retry it. The targeted Python before-cursor bridge checks pass 7/7. |

### What to take from each implementation

The desktop stays the app. A page is not better just because its controls exist
somewhere else. These are source-based decisions; the changed paths still need
their own visual checks in an actual window.

| Workflow | Keep from the HTTP dashboard | Keep from the desktop / resulting design |
| --- | --- | --- |
| Overview | Put throughput, latency, current work with model/wait time, and hotspots on one screen. Keep the two savings scenarios and price picker. | Keep current model residency and direct exact drilldowns. Use a short top row of metrics, two thin trend charts, and one workload table; scrolled detail does not replace the first-screen answer. |
| Requests | A compact table with useful columns, visible filters and one reset. Keep running, queued and history recognizably distinct. | Keep exact trace navigation, live state, and bounded fetching. Wide history rows show ID, time, project/root, agent, action, outcome and duration; narrow rows switch to grouped cards. Keep work and history as named sections. |
| Tasks | The historical dashboard attempted an unscoped Agent OS list when no project was selected. The current canonical task and incident GET routes require an exact root and reject rootless listing, so that old request is not a supported global-read contract. | Keep project-scoped reading and edits tied to the selected exact root. A cross-project overview needs an explicit root-aware read API; do not infer a write target from a display name. Focused API checks passed 4/4 for root-required task listing and 1/1 for canonical project-scoped incident listing. |
| Coordination | Put the plan, progress, blockers and next action together. | Keep the native plan board and explicit project/lease scope. Show the selected task's recorded status, next action and blocker in its context summary; require a deliberate status target before moving it. Put leases and semaphores in a named secondary section instead of splitting the normal planning path. |
| Projects | Make per-project progress and phase scannable together, with registration and resume visible. | Keep exact roots, duplicate-name distinction, project chooser and missing-root recovery. Project name, status, phase and measured progress share a compact wrapping summary row; paths and actions remain directly below it. Progress appears only when measured. Prioritize active/main projects and keep paths available without occupying every row. All 21 focused Projects render/behavior tests pass, including 390 px, 800 px and 1200 px layouts. A fresh missing-root rerun also passed 4/4 `selected_project_missing` and 4/4 `missing_project` tests for exact-root explanation, picker and reload recovery; the installed GUI remains unverified. |
| Commands | Show running command, working directory, age and timeout together, with direct recent outcomes. | The typed catalog remains; active and recent command rows now show the exact working directory, age and reported timeout/duration. Command text and arguments remain redacted. Twelve focused Commands tests pass, including running-command metadata, recent outcomes, working-directory display, redaction and fixed-catalog gating. Populated GUI rendering remains unverified. No unrestricted console is restored. |
| Models & Search | Put resident/installed models, route use and benchmark summary together; compare like metrics in tables. | The overview now shows recorded calls per model and the newest observed inference time next to active/queued/running work. Loaded inventory stays separate; missing or stale telemetry remains unavailable. Open model activity directly for the full recorded comparison. Detailed runtimes and benchmarks stay in their own workflows. The unlabeled Model inventory **More model actions** ComboBox now keeps its unique ID salt and has an accessible label via `ComboBox::new(id, label)`. For `/api/models`, optional Ollama grouping digests come from the same `/api/tags` inventory snapshot; installed-policy listing never probes execution identity, and llama.cpp inventory never inherits an Ollama digest. Missing digest keeps weight-set count explicitly unknown. `tests/test_http_models_get_t18.py` passes (7/7), including one-tags-snapshot, unavailable digest and provider separation. This is source/test evidence; live request-count improvement and populated installed rendering remain unverified. `rendered_native_views_name_every_interactive_control` passes across every native view at 800×500 and 1200×760, both themes and locales. Live model use remains unverified. |
| Service health | Put current health, trend, recent error groups and log filters in one flow. | Runtime health embeds recent telemetry error groups, charts queued/running counts from a bounded API projection of periodic runtime samples, and links directly to logs and full recent errors. The API does not retain dependency-health history, so this is labeled as runtime work trend; request and latency trends remain in Home/analytics. Short windows now prioritize health issues, active/queued/running counts and direct Logs/Traces/Errors actions; metric cards shrink to labeled inline values while details remain accessible on hover. The compact health render passes at 390×820, 800×500 and 1200×760. An isolated Windows GUI displayed the unavailable state with telemetry off; with full synthetic telemetry, its accessibility tree showed **4 samples** and both series labels. Pixel capture failed with `IGraphicsCaptureItemInterop.CreateForMonitor` (`0x80070057`), so pixel layout remains unverified. Focused Python projection test and desktop build passed; 15 diagnostic-filtered Rust tests now pass. Exact log source, paging, redacted support export, and current-versus-retained distinction stay intact. |
| Settings | Keep grouped settings and make restart-required state visible beside the changed setting. | Keep local drafts, known vs unavailable capabilities, and direct client integration help. The confirmed save/live/restart notice now sits inside the Hub settings card beside its draft controls. A headless AccessKit test passes at 800 and 1200 px with 1.25× text and confirms the restart notice appears between the Hub settings heading and Hardware profile control. The current isolated Rust target passed 8 settings tests covering telemetry effective-choice buttons, activity-mode staging, EN-to-CZ switching, localized client operation labels and restart notice visibility. In the current Windows candidate, `Ctrl+K` opened Preferences: local theme, language and startup controls were available; telemetry and Hub settings stayed disabled until a current configuration could load. No setting changed. Win32 pixel capture still fails with `IGraphicsCaptureItemInterop.CreateForMonitor` (`0x80070057`), so actual layout, client operations and tray behavior remain unverified. Don't use a generic options menu for everyday controls. |
| Transfers | Offer a short import/export journey with live progress and a result that names the file. | Keep the native file chooser and recovery for partial results. Export and restore now have separate accessible headings; the import/export controls remain in one compact wrapping row so they stay visible at 800 px. The current isolated Rust target passed 10 transfer-readiness tests and 16 archive tests, including visibility at 800 and 1280 px. `tests/test_desktop_archive_receipts.py` passed 16/16 with temporary ZIP files and mocked HTTP, covering exact receipts, byte counts, interrupted-download cleanup and unknown outcomes; this is synthetic bridge coverage, not a live transfer. The current Windows candidate opened Export & restore with an explicit project picker and ZIP path; import/export remained disabled until those inputs were selected. The native picker and full transfer were not exercised; Win32 pixel capture fails with `IGraphicsCaptureItemInterop.CreateForMonitor` (`0x80070057`). No in-flight cancellation action is exposed by the transfer view or bridge, so the UI does not imply cancellation. Don't mix downloads, restore and dangerous maintenance actions in one unlabeled menu. |
| Activity | Keep source/time/outcome filters and shared columns visible; use a table on a wide window. | Keep cursor paging and honest live/retained state. One list shares severity/source filters with agent events, adds local time filtering, reset and matched count, renders every event already held in the 500-event desktop buffer and offers a localized Older events control. It reveals retained rows first, then requests up to 50 older events with a separate `before` cursor while preserving live `after` and filters. Server-clamped page sizes do not imply end of history; pagination ends at the reported retention boundary, stops with a warning if a page makes no backward progress, and separately reports when the desktop 500-row/8 MB limit drops a page that moved backward on the server. It links only verified request IDs. Content widths below 720 px use cards; wider content uses a timestamp/source/event/action/result/duration/trace table. Both layouts place a small, hover-expandable model label under Action only for inference events with a nonempty `model`; other event types never display a model, even if a stray field exists. The existing Event source search includes `model`, so model filtering remains available without another control or reset path. The duplicate generic list is suppressed. The targeted Activity test filter passed 35/35, including a server-clamped five-row page, the reported retention boundary, a repeated cursor, a 3 MB-per-event fixture that triggers the 8 MB merge cap without falsely ending server history, and an accessible Czech explanation. The populated-row AccessKit render test passes for 800 px and 1200 px with 1.25× text, and asserts that the exact trace action remains inside the window bounds. The fresh isolated Windows smoke also passed; its empty telemetry fixture did not exercise older-page fetching. Live populated-row runtime and pixel-level GUI acceptance remain open. |

Independent read-only runtime evidence reported for installed Hub 8.2.1: exact
Scan2CAD query `preview mesh` returned three lexical results with
`embedding_qualification_unavailable` under both `language=en` and
`language=cs`; `computed_runtime` stayed 0. Language choice alone did not
qualify semantic search. Treat this as a route/runtime state distinct from
index consistency; no reindex or installation change was performed. This is a
peer-reported live observation, not a rerun against the current source build.

Current source follow-up: ordinary RAG queries now use the configured local
embedding path when no retrieval quality receipt exists. Before semantic
retrieval, the actual query result must report a model, backend, device and
SHA-256 digest; only stored document rows with the same vector identity are
eligible. Missing identity falls back without reading vectors; a mismatched
identity reports `document_embedding_identity_mismatch` and requests a
project-scoped reindex without scheduling one automatically. This change only
removes the receipt prerequisite for ordinary query inference; document
indexing/reindex qualification and existing controls remain unchanged. The new
receipt-free and identity-mismatch regressions pass in
`tests/unit/test_rag_semantic_only.py` (12/12); RAG language and capability
evidence checks pass 52/52 with one Windows symlink test skipped, and the HTTP
fallback contract passes 3/3. These are synthetic/source checks: no local model
was loaded and no installed runtime, index or user data was changed.

### Current source crosswalk: Projects and Knowledge

The native Knowledge Browse check covers pending search and catalog reads, a transport error, an empty successful result and catalog recovery. Transport details remain available under a collapsed technical-details disclosure so the human-readable failure stays primary. The focused Windows Rust run passed 44 Knowledge tests, including compact-window controls and opening the exact revision of a search hit before loading the catalog. In a temporary repository, the desktop operator CLI also exercised search, catalog reload, read-only preview, confirmed save and rejection of an outdated revision. The isolated Windows renderer displayed the exact search hit and its editable form. See [Windows native rendering](#windows-native-rendering).

**Index inventory** is labeled as an inventory of workspace metadata and links to **Search project knowledge**. On aggregate scope, the link is disabled until a registered project is selected. AccessKit regressions verify disabled state without a selected root and exact-root preservation after opening Knowledge.

The following legacy controls are mapped against the current local master. “Present” is source and headless-test evidence; live registered data and OS-level interaction remain separate acceptance checks.

| Historical controls | Current native behavior | Evidence and status |
| --- | --- | --- |
| `projectSearch`, `projectFilter`, `projectSort`, `projectGroupWorktrees` | Projects searches, filters, sorts and groups by repository identity while preserving each checkout's actions. | [Projects controls and rendering](../desktop/src/views/projects.rs#L147), [grouping and page tests](../desktop/src/views/projects.rs#L1514). **Present** in source and regression tests; actual installed inventory remains **unverified**. |
| `prepAllToggle`, `regProjectBtn`, `cleanMissingBtn`, `regProjRoot`, `regProjForce`, `delOpt1`, `delOpt2` | Projects exposes global pause/resume, registration, missing-project cleanup and reviewed per-root registration/removal choices. | [Project actions](../desktop/src/views/projects.rs#L223), [exact-root operations](../desktop/src/views/projects.rs#L691). **Present** in source and bridge contracts; live confirmation/result journeys remain **unverified**. |
| `knowledgeRefreshBtn`, `knowledgeSyncBtn`, `knowledgeQueryBtn`, `knowledgeImpactBtn`, `knowledgeReviewPreviewBtn`, `knowledgeReviewApplyBtn`, `knowledgeRemediationBtn`, `knowledgeRemediationCreateBtn`, `knowledgeRecordPreviewBtn`, `knowledgeRecordPublishBtn` | The Knowledge workspace refreshes its catalog, syncs status, searches and inspects impact, and gates remediation or record writes behind preview/review. | [Knowledge workspace](../desktop/src/views/knowledge.rs#L329), [knowledge workflow contracts](../desktop/src/knowledge_workflow.rs#L288). **Present** in source; current-user data and installed click paths remain **unverified**. |
| `requestHistorySearch`, `requestHistoryAction`, `requestHistoryStatus`, `requestHistoryPeriod`, `requestHistoryReset` | Requests searches available loaded fields including request ID, route, model, project, agent and error, then filters by endpoint, status and period; Reset restores newest-first order and reloads. The native table exposes identity and available project/root/agent metadata on wide content, then uses grouped cards below 720 px. Clicking the exact ID opens request details; the adjacent Trace action searches by that exact ID. | [Requests history controls](../desktop/src/views/requests.rs#L1265), [responsive record renderer](../desktop/src/window.rs#L994), [exact trace action and filter tests](../desktop/src/window.rs#L3270). The request-filtered run passes 72/72, including compact, 800 and 1200 px headless bounds and the trace-action click. Current installed GUI with real retained telemetry remains unverified. |
| `workSearch`, `workState`, `requestHistorySort` | Work orders and async jobs retain typed search, state and sort controls; exact task links open the selected record without inheriting list filters. | [Work-order controls](../desktop/src/views/requests.rs#L856), [exact task-link regression](../desktop/src/views/requests.rs#L1619). **Present** in source; live scheduler records remain **unverified**. |
| `traceHistorySearch`, `traceHistoryState`, `traceKind`, `traceTableSearch`, `traceTableState`, `traceTableSort`, `traceTechnicalDetails`, `traceRefresh` | Trace index filters and sorts before paging; the selected trace opens its bounded retained-content workspace, with technical details disclosed separately. | [Trace controls](../desktop/src/views/requests.rs#L1357), [trace workspace](../desktop/src/trace_workspace.rs#L1350). **Present** in source and trace regressions; installed retained-history behavior remains **unverified**. |
| `subtabTasks`, `subtabMemory`, `subtabIncidents`, `subtabTrajectories`, `agentOsCreateTaskBtn`, `agentOsTasksMore`, `agentOsRecordMemBtn`, `trajEventPager`, `visionReviewOpen` | The old Agent OS subtabs are native Tasks, Memory, Incidents, Run history and Vision Review destinations. Task and memory writes keep their typed scope and confirmation; run events page by the returned cursor. | [Tasks and memory views](../desktop/src/views/tasks.rs#L2356), [Vision review destination](../desktop/src/window.rs#L211), [task search and paging tests](../desktop/src/views/tasks.rs#L4161). **Present** in source and headless tests; installed task/memory data and native picker journeys remain **unverified**. |
| `subtabCoordBoard`, `subtabCoordSemaphores`, `subtabCoordPlanProgress`, `subtabCoordBriefing`, `coordNewPlanBtn`, `coordEditPlanBtn`, `coordNewCardBtn`, `coordAcquireSemBtn`, `coordGenerateBriefingBtn` | The former Coordination subtabs map to Plan board, Semaphores, Plan progress and Session briefing. Plan/task edits retain revision fences; semaphore acquire/release and worktree maintenance require reviewed exact identities. | [Coordination views](../desktop/src/views/coordination.rs#L1), [plan request contract tests](../desktop/src/views/coordination.rs#L1229). **Present** in source and request regressions; installed coordination state and keyboard journeys remain **unverified**. |
| `refreshWorktreesBtn`, `pruneWorktreesBtn`, `worktreeRoot` | Worktrees loads the repository-scoped list into the native result panel, which shows path, branch, HEAD and status. Selection is keyed by exact path; prune is confirmed at repository scope and release requires the selected exact path. | [Worktree record fields](../desktop/src/records.rs#L382), [worktree selection identity](../desktop/src/records.rs#L633), [reviewed actions](../desktop/src/views.rs#L91). **Present** in source and bridge contracts; installed repository inventory and prune/release result remain **unverified**. |
| `detailedTelemetryToggle`, `activityModeActive`, `activityModeGaming`, `activityModeMaintenance`, `activityModePreprocessing`, `pauseEvents`, `prepToggle`, `purgeDebugTracesBtn`, `purgeCacheBtn`, `purgeStatsBtn`, `optDbBtn`, `doctorBtn` | Global telemetry/activity controls are in Settings and the toolbar; preprocessing controls are in Projects; purge, database and diagnostic actions are in Maintenance/Service health with exact reviewed scope. | [Toolbar state and operation routing](../desktop/src/window.rs#L180), [Settings](../desktop/src/views/settings.rs#L1), [Projects](../desktop/src/views/projects.rs#L223). **Present** in source and bridge contracts; actual confirmation/result flow remains **unverified**. |
| `overviewHealthAction`, `pricingProfileSelect`, `sloScope`, `residentInventoryRefresh`, `diagramVisionReviewOpen`, `ragWorkspaceReviewBtn`, `arenaRunBtn` | Overview and Performance controls map to Runtime health, recorded token efficiency, period selection, Resident inventory, Vision review, read-only index review and confirmed route comparison. | [Aggregate Home](../desktop/src/views/home_global.rs#L1), [Models and benchmark views](../desktop/src/views/models.rs#L1), [Vision review](../desktop/src/window.rs#L211). **Present** in source/render regressions; actual hardware/model measurements remain **unverified**. |
| `diagnosticsExportBtn`, `diagnosticsCopyPassword`, `loadLogs`, `copyLogsBtn` | Diagnostic report links directly to the encrypted support export in Transfers; the export reveals/copies the password only from its exact receipt. Service logs provides source selection, refresh, history, search and copy. | [Diagnostic report](../desktop/src/views/diagnostic_results.rs#L130), [log workspace](../desktop/src/log_workspace.rs#L1), [native fixture walkthrough](#windows-native-rendering), [Transfers](../desktop/src/views/transfers.rs#L1). **Present** in source, focused receipt/redaction checks and the isolated Windows log walkthrough. The walkthrough exercised the live log route; the OS clipboard and installed support archive flow remain **unverified**. |
| `cfgSave`, `cfgReload`, `cfgReset` | Settings reviews changed overrides against an observed revision. The form retains unsaved edits after a failed reload and shows the saved and active values separately. Reset has its own confirmation and requires a fresh read before another write. | [Settings drafts](../desktop/src/views/settings.rs#L1). Save, reload and reset exercised in the [isolated Windows installation](#windows-native-rendering). |
| `bundleImport`, `bundleFile`, `bundleTargetRoot` | Transfers uses native archive pickers or the ZIP path field, exact project scope and an explicit import review. Byte progress appears when the HTTP response streams the archive; receipts show the final path and distinguish incomplete, failed and unknown outcomes. The current archive routes expose no cancel action, so cancellation is not offered. | [Transfer workflows](../desktop/src/views/transfers.rs#L1), [progress and result renderer](../desktop/src/views/archive_results.rs#L305), [outcome tests](../desktop/src/views/archive_results_tests.rs#L96). The Windows walkthrough exported an indexed project and restored it into a second registered project using the path field. Native picker selection, picker cancellation and installed archive output remain unverified. |
| `eventSeverity`, `eventSource` | Activity restores severity and source filters on retained events and preserves request/trace identity. | [Activity view](../desktop/src/views/activity.rs#L1), [event filtering](../desktop/src/activity_center.rs#L1). **Present** in source and filter regressions; current recorder data remains **unverified**. |
| `agentOsRefresh`, `agentOsCleanup`, `agentOsRepoSelect`, `agentOsRoot`, `agentOsSearch`, `agentOsTaskStatus`, `agentOsMemSearch`, `agentOsMemScope`, `agentOsMemKind`, `agentOsIncSearch`, `agentOsIncFilter`, `subtabEndpointStatsJump`, `trajRefreshBtn`, `trajSearch` | Task, Memory, Incident and Run history views keep repository scope, typed status/query filters and refresh/paging; cleanup is a reviewed Maintenance action; endpoint analytics has its own Requests destination. | [Tasks and memory controls](../desktop/src/views/tasks.rs#L2356), [Requests/analytics controls](../desktop/src/views/requests.rs#L1217), [Maintenance actions](../desktop/src/views.rs#L91). **Present** in source and focused contracts; native live records and full keyboard journeys remain **unverified**. |
| `coordBoardPlan`, `coordBoardRoot`, `coordBoardSearch`, `coordCompactBtn`, `coordRefreshBoardBtn`, `coordRefreshPlanProgressBtn`, `coordRefreshSemBtn` | The desktop bridge collects all bounded plan-board pages and rejects mismatched scope or incomplete cards; the board keeps repository/plan scope, task search, compact-card preference and refresh actions. Plan progress and Semaphores reload their scoped snapshots. | [Coordination UI](../desktop/src/views/coordination.rs#L1), [plan board rendering](../desktop/src/work_board.rs#L1), [bridge pagination tests](../tests/test_desktop_control.py#L338). **Present** in source and headless tests; installed filter combinations remain **unverified**. |
| `knowledgeDecision`, `knowledgeFinding`, `knowledgeImpactPath`, `knowledgeQuery`, `knowledgeRecordJson`, `knowledgeReviewNote`, `knowledgeRoot` | Knowledge keeps scoped query/impact fields and review inputs; record import/save and finding decisions bind to the observed revision and require preview/review. | [Knowledge workflows](../desktop/src/views/knowledge.rs#L1204), [revision-bound writes](../desktop/src/knowledge_workflow.rs#L288). **Present** in source and contract tests; installed data/write results remain **unverified**. |
| `epScopeActive`, `epScopeAll`, `epScopeUnused`, `epStatsProjectSelect`, `epStatsRefreshBtn`, `epStatsResetBtn`, `epStatsSortSelect`, `epStatsTypeSelect` | Endpoint analytics retains active/all/unused scope, repository scope, type and sort filters; reset requires confirmation and exact scope. The Home “Slow” and “Failing” cards select their matching `issues` scopes before sorting; slow and failing endpoints can overlap, and `fail_calls > 0` alone does not classify an endpoint as currently failing. Latency and traffic rankings now apply selected scope before top-five ranking; “All” includes all rows and “Unused” hides rankings. | [Endpoint analytics](../desktop/src/views/requests.rs#L1217), [slow endpoint classification](../desktop/src/records.rs#L1103), [request reset and scope regressions](../desktop/src/views/requests_search_tests.rs#L190). **Present** in source; the focused `cargo test ... endpoint` run passed 18/18, including the failing scope, ranking and localized dropdown option. The installed 123-item count has not been reproduced against this candidate; live counters and reset result remain **unverified**. |
| `cfgProfile`, `cfgFeatStatus`, `cfgFeatRepo`, `cfgFeatTasks`, `cfgFeatRag`, `cfgFeatCommands`, `cfgFeatCoord`, `cfgFeatArtifacts`, `cfgFeatAgentOs`, `cfgFeatSubagents`, `cfgIntel`, `cfgPreprocess`, `cfgSerena` | Settings exposes the hardware profile and feature switches as typed, revision-bound drafts. It submits reviewed allowlisted changes and displays the profile that the running Hub reports. | [Settings view](../desktop/src/views/settings.rs#L1). The hardware profile was saved and reloaded in the isolated Windows installation. The feature write contract has targeted test coverage. |
| `arenaPromptInput`, `ragWorkspaceSearch`, `ragWorkspaceStateFilter` | Benchmark binds both compared routes to one reviewed prompt; Search workspaces filters only observed inventory and distinguishes available, missing, unverified and unknown. | [Benchmark and search workspaces](../desktop/src/views/models.rs#L1), [availability classifier](../desktop/src/records.rs#L610). **Present** in source and regressions; real inference and current index inventory remain **unverified**. |
| `diagnosticsExportPassword`, `diagnosticsClosePassword`, `logFilterInput`, `logLinesSelect`, `reliabilityAction` | Encrypted-export passwords stay inside the explicit receipt controls; Logs filters a bounded page and selects its line count; the reliability shortcut opens failed Requests with the corresponding filter. | [Transfers](../desktop/src/views/transfers.rs#L327), [log workspace](../desktop/src/log_workspace.rs#L1), [Home drilldown](../desktop/src/views/home.rs#L1). **Present** in source and secret/filter tests; installed log and archive results remain **unverified**. |
| `visionScreenshot`, `visionPrompt`, `visionReviewSubmit`, `visionReviewClose` | Vision Review selects and locally inspects an image, then confirms the exact prompt and inspected bytes before transmission; leaving the page clears its review state. | [Vision Review controls](../desktop/src/window.rs#L211), [image inspection and submission](../desktop/src/views/models.rs#L1). **Present** in source and integrity tests; OS picker and live inference remain **unverified**. |
| `cfgFeatDashboard`, `visionFindingId`, `visionCaptureCurrentTab`, `coordBriefingAgentId` | These old controls are intentionally retired: the dashboard feature key is removed by migration; a frontend finding ID is not a trusted identity; browser-tab capture belongs to the browser extension; arbitrary briefing agent labels are replaced by the canonical session. | [Cutover and migration guards](../tools/check_desktop_cutover.py), [Vision identity contract](../desktop/src/views/models.rs#L1), [Session briefing](../desktop/src/views/coordination.rs#L1). **Intentionally retired**; native code does not add compatibility shims. |
| `modalClose` | Native operation confirmations and record-detail surfaces use the window close control; closing a confirmation cancels without dispatching its mutation. | [Confirmation and record detail window](../desktop/src/window.rs#L211). **Present** in source; OS-level close/cancel remains **unverified**. |

The deleted dashboard also generated controls from TypeScript templates. These
IDs were independently parsed from the 20 modules at the deletion commit's
parent; the pager ID is created dynamically and does not appear as a literal
static HTML control.

| Generated historical controls | Current native behavior | Evidence and status |
| --- | --- | --- |
| `newPlanId`, `newPlanTitle`, `newPlanDescription`, `editPlanTitle`, `editPlanDescription`, `newCardTitle`, `newCardDescription`, `newCardStatus`, `newCardOwner`, `newCardNextAction`, `newCardAcceptance`, `editTaskStatus`, `editTaskTitle`, `editTaskDescription`, `editTaskOwner`, `editTaskNextAction`, `editTaskBlocker`, `editTaskAcceptance` | Plans and Plan board use typed create/edit drafts bound to exact root, plan and observed revision; validation preserves graph metadata. | [Coordination forms](../desktop/src/views/coordination.rs#L1), [Plan board](../desktop/src/work_board.rs#L1). **Present** in source and request regressions; installed editing remains **unverified**. |
| `newSemName`, `newSemOwner`, `newSemCapacity`, `newSemTtl`, `newSemTimeout` | Semaphores validates the name/owner and bounded capacity, TTL and wait timeout before a confirmed acquire. | [Semaphore controls](../desktop/src/views/coordination.rs#L1). **Present** in source and bridge tests; live acquisition/release remains **unverified**. |
| `regProjRoot`, `regProjForce`, `delOpt1`, `delOpt2`, `confirmDeleteProjectBtn`, `confirmCleanMissingBtn` | Project registration, force and unregister/purge choices are explicit and root-scoped; missing-project cleanup uses its canonical action. | [Project registration and actions](../desktop/src/views/projects.rs#L223), [exact-root confirmation](../desktop/src/views/projects.rs#L691). **Present** in source and bridge regressions; live path and confirmation outcomes remain **unverified**. |
| `newTaskRoot`, `newTaskGoal`, `newTaskCriteria`, `newTaskScope`, `newTaskRisk`, `taskTransStatus`, `failTaskReason`, `taskCriteriaRefresh` | Tasks creates canonical scoped contracts, validates criteria, reviews status transitions and failure reasons, and reloads the exact completion gate. | [Task forms and transitions](../desktop/src/views/tasks.rs#L2863), [task contract tests](../desktop/src/views/tasks.rs#L4161). **Present** in source and payload tests; live completion evidence remains **unverified**. |
| `newMemKey`, `newMemVal`, `newMemScope`, `newMemKind`, `newMemTaskId` | Memory records preserve exact scope and task binding; repository knowledge writes use the revision-bound Knowledge preview/save path. | [Memory form](../desktop/src/views/tasks.rs#L2499), [Knowledge write workflow](../desktop/src/views/knowledge.rs#L1513). **Present** in source and contract tests; installed record results remain **unverified**. |
| `agentOsRecordIncBtn`, `newIncClass`, `newIncMsg`, `newIncCause`, `newIncFix` | Incidents capture operation, error class, redacted description, root cause and verified fix in the root-scoped Incidents workspace. A read-only preview binds the save to its digest and expected revision; final save requires confirmation. | [Incidents composer](../desktop/src/views/tasks.rs#L2769), [synthetic preview-to-confirmation interaction](../desktop/src/views/tasks.rs#L5492). **Present** in source and headless GUI interaction; 8/8 incident desktop-dispatch tests and 1/1 temporary-root preview/save integration test passed. No installed or production Hub save was performed. |
| `traceTableReset`, `workReset`, `trajEventPager` | Trace and Work orders resets clear their own filters/cursors; Run history retries the current event page or advances only to the server's `next_seq`. | [Requests controls](../desktop/src/views/requests.rs#L1357), [trace/event paging](../desktop/src/trace_workspace.rs#L2164). **Present** in source and cursor regressions; live retained-event gaps remain **unverified**. |
| `confirmConfigReset`, `confirmControlAction` | Configuration reset and other mutations show the exact reviewed request; cancel or close does not dispatch. | [Confirmation window](../desktop/src/window.rs#L211). **Present** in source and confirmation tests; installed result journeys remain **unverified**. |

The browser extension owns permission and capture for the exact tab. The
native Vision workspace lists committed captures with their reported readiness
and privacy mode. Selecting a ready capture opens a confirmation that identifies
the bundle and prompt. An isolated HTTP regression covers browser capture,
native catalog selection and submission to the current vision route with an
inference stub.

The desktop test suite renders every native destination at both 800 × 500 and
1200 × 760 with accessibility enabled and the Hub offline. These checks cover
layout entry and the absence of unexpected adapter operations or confirmation
dialogs. The live Windows observations above used isolated synthetic data.

## CLI entrypoint inventory

Supported actions are checked against the current `tools/hubctl.py` parser by
[CLI contract tests](../tests/test_desktop_cli_contract.py). Dedicated pages
cover common workflows; the bounded typed catalog covers administrative
operations. Acceptance requirements apply to both. Retired aliases have no
compatibility path.

| CLI command | Native surface | Contract |
| --- | --- | --- |
| `status` | Home, toolbar and Service health | Report connection and observed state. |
| `start` | Start Hub | Explicit, owned, idempotent lifecycle request. |
| `stop` | Stop Hub | Confirmed stop of the selected owned installation. |
| `restart` | Restart Hub | Confirmed owned stop/start with bounded outcome. |
| `watch` | Activity and focused health updates | Structured status/events, optional focused following and manual replay; JSON-lines is a CLI display format. |
| `desktop` | Native launcher | Launch a verified versioned binary; report missing installation. |
| `service-status` | Service health | Read-only selected service/supervisor state. |
| `agent-state` | Tasks, Memory, Incidents and storage inventory | Scoped canonical records and administrative inventory. |
| `cleanup` | Maintenance | Named agent cleanup, port inspection and offline DB optimization. |
| `clean` | Maintenance | Reviewed build/cache cleanup. |
| `generate` | Settings → Agent setup | Review generated configuration before optional deployment. |
| `tasks` | Tasks | Scoped paged inventory and canonical mutation/verification rules. |
| `plans` | Plans and Plan board | Revision-aware operations; explicit config selects installation. |
| `memory` | Memory and Knowledge | Permitted Agent OS scopes and compaction; repository records use Knowledge preview/save. |
| `doctor` | Diagnostics | Named diagnostic operation with readable retained checks, failure/warning priority, distinct disabled/unknown states and exact component inspection links. Report delivery does not certify component health. |
| `logs` | Service logs | Bounded sources, history and focused follow. |
| `pause` | Activity mode | Reviewed mode transition. |
| `resume` | Activity mode | Reviewed mode transition. |
| `mode` | Activity mode | Separate observed and proposed mode. |
| `compress-instructions` | Instruction compression | Stage, review, digest-bound apply/restore with one staging root. |
| `caveman-compress` | Retired alias | Parser rejection is tested; no compatibility path. |
| `client` | Client integrations | Status/detect/preview and reviewed inject/remove/config. |
| `knowledge` | Knowledge | Typed queries, reviewed changes, batches, remediation and handoffs. |
| `changes` | Changes & commits | Snapshot cursors, exact trees, verification receipts and reviewed publication. |
| `execution` | Work Center and Plan execution | Obligations, receipts, critic review and problem disposition. |

## CLI option contract crosswalk

This table covers every current argparse option. CLI display formats become
native structured results. The desktop does not expose unrestricted CLI input.

| CLI options | Native counterpart | Contract |
| --- | --- | --- |
| positional `action`, `sub_arg` | Dedicated pages and fixed catalog | Only named operations and declared fields. |
| `--root`, `--config` | Project/installation selection | Bind requests, drafts and revisions to scope. |
| `--client`, `--dry-run`, `--apply` | Client integrations and Knowledge | Separate preview from reviewed write. |
| `--install` | Agent setup deployment choice | Explicit boolean after generation/review. |
| `--all-agents`, `--model`, `--staging-dir` | Instruction compression | Review broader scope; preserve model/staging choice through lifecycle. |
| `--manifest`, `--manifest-sha256` | Native manifest picker/review | Bind apply/restore to exact reviewed bytes. |
| `--task-id`, `--status`, `--complete`, `--fail`, `--reason` | Tasks and Work Center | Exact scoped identity, canonical transitions and receipt-gated completion. |
| `--critic-review`, `--problem-id` | Work Center and Knowledge | Preserve critic/task and selected problem identity. |
| `--verification-file`, `--rerun-checks`, `--hunk-id`, `--allow-mixed-staged`, `--expected-tree` | Changes & commits | Review checks, exact hunks, mixed staging choice and tree identity. |
| `--change-limit`, `--change-offset`, `--continuation-revision`, `--current-observation-revision`, `--continuation-token` | Git snapshot pages | Preserve cursor/revision pairs; edits invalidate old authority. |
| `--scope`, `--key`, `--compact` | Memory and Approved actions | Explicit identity and bounded reviewed compaction. |
| `--query`, `--record-file`, `--expected-revision`, `--operation-id`, `--project-id`, `--knowledge-mode`, `--preview-digest`, `--include-historical-verification`, `--handoff-id`, `--base`, `--head`, `--changed-path`, `--finding-id`, `--subject-digest`, `--decision` | Knowledge and typed operations | Preserve schema, revisions, independent mutation IDs, handoff ancestry and reviewed decisions. |
| `--limit` | Bounded page sizes | Honor server bounds and disclose loaded-page limits. |
| `--vacuum`, `--ports` | Maintenance | Reviewed offline optimization and read-only listener inspection. |
| `-f`, `--follow` | Logs and event following | Opt-in, bounded and paused while hidden. |
| `--json` | Typed records and inspector | Preserve fields within transport/render limits. |
| `--no-auto-start` | Desktop read policy | No implicit start; explicit lifecycle controls. |

## Automated evidence map

Use current-candidate CI and the canonical audit for pass/fail results. This map
identifies what each layer establishes without copying run logs into this file.

| Layer | Source | What it proves |
| --- | --- | --- |
| Native unit/headless interaction | [Rust tests](../desktop/src/tests.rs) and modules alongside views; `cargo test --locked` | Request construction, scope/revision fences, drafts, navigation, bounded data, validation and simulated interaction. Does not exercise every OS dialog or assistive technology. |
| Rust quality/dependencies | [Desktop workflow](../.github/workflows/desktop.yml): formatting, Clippy with denied warnings, build and RustSec audit | Reproducible compilation and configured static/dependency checks. Build success does not prove a rendered workflow. |
| Bridge/operator contracts | [Control](../tests/test_desktop_control.py), [CLI](../tests/test_desktop_cli_contract.py), [catalog](../tests/test_desktop_operator_catalog.py), [updates](../tests/test_desktop_updates.py) | Named dispatch, exact payloads, revisions, confirmations, identity and argument bounds. |
| Real loopback acceptance | [HTTP acceptance](../tests/test_desktop_http_acceptance.py) | Actual JSON bridge subprocess against an isolated Hub HTTP server, typed plan/task binding, scoped reset and offline behavior. Model startup is disabled. |
| Observability/logs | [Observability](../tests/test_desktop_observability.py) and [operational logs](../tests/test_operational_logs.py) | Source allowlist, authentication, redaction, bounded pages/cursors, missing data and presentation contracts. |
| Managed lifecycle | Opt-in lifecycle case in [HTTP acceptance](../tests/test_desktop_http_acceptance.py) | Real detached supervisor start, idempotence, restart, stop, ownership and closed-port outcome; separate from graphical smoke. |
| Native process/window | [Smoke runner](../tools/desktop_smoke.py) and [smoke tests](../tests/test_desktop_smoke.py) | Real window/process readiness, focus/refresh, service independence and resource samples where the runner supports them. Inspect receipts for incomplete phases. |
| Install/update/distribution | [Install](../tests/test_desktop_install.py), [release](../tests/test_desktop_release.py), [source distribution](../tests/test_desktop_source_distribution.py) and [cutover guard](../tools/check_desktop_cutover.py) | Asset selection, launchers, transaction recovery, package contents and removal of retired UI assets. Real installed journeys remain separate. |
| Backend contracts | [Main CI](../.github/workflows/ci.yml), [Verified execution](VERIFIED_EXECUTION.md), [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) | The client does not bypass storage, scheduler, task completion, publication or authorization invariants. |

Desktop CI has Linux (`ubuntu-22.04`), Windows (`windows-latest`), macOS ARM
(`macos-latest`) and macOS Intel (`macos-15-intel`) jobs. Its release path packages
verified assets, binds platform SBOM/checksum evidence and requires Windows
signing and macOS signing/notarization for version tags. Workflow definitions
specify required checks; completed current-candidate runs establish outcomes.

## Current gap register — 2026-12-02

**Snapshot:** `master` at `5d7dc81fbae36f811036c8e9cf467a316f2f2978`; worktree was clean before this report. This register separates source-confirmed gaps from user reports that still need a fresh desktop run. It is not a claim that the native replacement or release is complete.

“Open” includes four different cases: a source-level UX defect, a reported issue
not reproduced on this revision, a plan/documentation mismatch, or a feature
whose platform/runtime acceptance is still missing. The closure column says
what evidence resolves each case; source presence alone is not a runtime pass.

The historical PR #10 tracking record lists `task_pr10_ux_inventory`,
`task_pr10_ux_foundation`, `task_pr10_ux_journeys` and `task_pr10_ux_acceptance`
as in progress. This document tracks current desktop work. Release checks for historical parity,
cross-platform accessibility, installed-service behavior and performance remain open.
See [the historical tracking record](../.local-ai-hub/plans/plan_pr10_native_desktop.plan.json)
and the acceptance requirements below.

### Open, user-visible product gaps

Project indexing status now uses one projection across Projects, Home and archive readiness. Current active, waiting and paused states take precedence over retained errors; an explicit error or failed status takes precedence over a completed phase. An unrecognized explicit status remains unknown even when an older phase is complete. A healthy completed state hides retained errors. Home and Projects suppress old error details when the preprocessing component is stale or degraded, and label the status stale until refresh.

**Export & restore** uses a registered project list for export and an explicit destination folder for restore. The export list reuses one aggregate Projects inventory. Selecting a source preserves the ZIP destination and refreshes the exact project. Missing counts remain unknown. In a Windows development build, the picker listed ten temporary roots, including two folders named Shared. The restore action opened a folder chooser, switched to Restored and retained the selected ZIP after cancelling review. The unconfirmed attempt wrote no file references. See step 11 above for the confirmed import and the scope of the index check.

`records::tests::project_state_preserves_preprocessing_status_priority` now explicitly asserts that `project_current_detail` returns no error detail for a recovered `ready` project even when the response retains an older `last_error`.

| Priority | Gap | Current evidence and exact limitation | Closure evidence |
| --- | --- | --- | --- |
| P1 | **Laya checkpoint identity is not currently bound to loaded bytes in the shared WIP.** The current resolver accepts an unpinned HF revision (including converting a 40-character revision to `main`), downloads without checking declared SHA-256 values, and returns an empty digest map; the adapter clears `expected_sha256`, passes no digest into Router, and records no model/tokenizer digest in auxiliary identity. This is separate from the removed qualitative preflight: normal advisory inference should remain a single call, while the selected model bytes still need a trusted identity. | [Revision/download resolver](../src/local_ai_hub/trained_models.py#L29), [checkpoint resolution](../src/local_ai_hub/trained_models.py#L86), [adapter digest handling](../src/local_ai_hub/laya_runtime.py#L485), [auxiliary identity](../src/local_ai_hub/laya_runtime.py#L809). Current code is uncommitted WIP and has not been validated against a replacement receipt. | Bind the selected local model and tokenizer bytes to a trusted pinned version/SHA or verified model receipt before inference. Tests must reject missing or mismatched identity before loading, and separately prove a valid identity reaches exactly one advisory inference without a quality probe. |
| P1 | **All-project Home is implemented; real-data acceptance remains.** With an online Hub and no draft, empty-scope Home now offers **View all requests**, registered-root counts, bounded project and retained HTTP previews, and exact drilldowns. It uses the existing global snapshot without additional rendering-triggered reads. | [Aggregate Home](../desktop/src/views/home_global.rs), [interaction and geometry tests](../desktop/src/views/home_global_tests.rs), and [native previews](DESKTOP.md#interface-previews). Headless checks cover filter reset, draft fencing, duplicate names, degraded sources and 800×500 controls. They do not establish the user's actual registrations or folder availability. | Cold launch with real registered projects and no selection. Reconcile displayed roots and recent requests against retained Hub data. Selecting a project must narrow relevant pages; returning to All projects must restore aggregate scope. Verify offline and stale recovery on an installed build. |
| P1 | **Registered-project workflow still needs installed-host acceptance.** Ctrl/Cmd+L and the toolbar open a registered-only list with a project-name filter. Folder entry and recent paths remain in explicit folder-open workflows; they are not choices in the registered-project selector. Missing roots remain visible in Projects. Windows development builds selected a same-name worktree from the live registry by keyboard and switched projects by mouse. In an isolated cold start with the Hub unavailable, the open selector populated its registry after reconnection, focused the filter and selected the exact same-name project by keyboard. A separate Hub confirmed that registration refreshes Projects automatically. | [Project chooser](../desktop/src/shell.rs), [project inventory](../desktop/src/views/projects.rs), [operator example](DESKTOP.md#find-your-work). | Repeat on the installed build after cold launch, with lost connectivity and when a draft blocks a scope change. Verify removal and registry refresh end to end. |
| P1 | **Historical Overview token/cost visibility recovered in native source.** The HTTP Overview at `02e052d6` colocated current loaded model, workload, request/latency charts, recorded token delta and estimated savings. Native current-work/model cards, charts and four endpoint counters were already present; the main regression was the separate Usage panel hiding cost and token accounting on the default Home. The Right now panel now shows signed USD, total, input and output ranges, period and pricing profile, with a direct Usage detail link. Values use the same accounting projection as the detailed report, never imply billed savings, and do not invent missing channels. | [Home savings preview and existing detailed projection](../desktop/src/views/home_global.rs), [shared token accounting](../desktop/src/summary.rs), [CZ/EN native fixtures](../desktop/src/views/home_global_tests.rs). Rust syntax parsed, standalone range formatting passed 3 tests; the source compiled into the `09442acb`/`e97dbfa4` native release candidate in 233.66 s. Both exact headless native widget/AccessKit savings tests passed on `249ac0c8` / unchanged `e97dbfa4`: signed ranges at two widths and both locales, direct Usage navigation without a new read, plus missing/stale data. Exact candidate `8a13480260d5` installed and running on AdamPC; live OS accessibility tree confirmed savings card and direct action on the default panel. Current backend snapshot was stale, so unavailable values were shown; real nonempty numerical data and visual acceptance remain unverified. | Validate actual installed Home at narrow/wide sizes, signed overhead, incomplete/stale telemetry, selected price profile and period, and actual Usage navigation. Recent-pattern visibility was restored in the next source slice (see row below). Do not duplicate backend polling or re-create charts/counters already implemented. |
| P1 | **Historical Overview recent patterns recovered in native source.** The old Overview `hotspots` list shared the workload page. Native only exposed it behind Performance & health and printed internal keys/raw fractions. One responsive renderer now serves both Home scopes and Performance & health directly: model request failures and cache hit as percentages, average queue wait in milliseconds, model fallbacks, inference retries (the legacy key is not Ollama-specific), dropped telemetry records as current writer status. Hub-wide scope is explicit; missing/disabled/degraded/warming sources are unavailable, stale or offline observations are last reported, and no known value is fabricated as zero. | [Existing six backend triggers](../src/local_ai_hub/telemetry_aggregates.py), [shared native projection](../desktop/src/summary.rs), [CZ/EN Home fixtures](../desktop/src/views/home_global_tests.rs). Three isolated Rust map/format tests passed, including all six producer keys, invalid/missing channels and genuine zero; 11 source contracts plus syntax checks passed. The same candidate compiled successfully. All three exact recent-pattern Rust/AccessKit fixtures passed on `249ac0c8` / unchanged desktop tree, covering both Home scopes and locales, correct units, invalid/missing values, disabled/degraded/stale data and no extra read. Exact candidate installed; live OS accessibility tree shows Recent patterns and Hub-wide telemetry on default Home, explicitly unavailable for the stale/degraded snapshot. Fresh live warnings, other scoped views and visual layout remain unverified. | Validate installed global/project Home and Performance & health at narrow/wide size with identical selected period, a genuine warning, absent/degraded history, offline/stale empty and nonempty states. Reconcile units once with actual report data; no duplicate backend request should be needed. |
| P1 | **Native scrolling and all-results acceptance.** Requests uses page scrolling for up to eight retained results, problems first. With overflow, the source now exposes a direct **Open all results (N)** button even when successful previews are collapsed. It opens the existing Operations window with old search/scope/outcome filters cleared; opening from the status bar still preserves those filters. The 280 px Projects scroll is limited to the secondary indexing-details menu. The incident summary uses page scrolling; long trace text uses bounded Unicode windows. | [Request results and EN/CZ fixture](../desktop/src/views/requests.rs), [Operations state and filter fixture](../desktop/src/activity_center.rs), [ordinary status bar entry](../desktop/src/window.rs), [indexing menu](../desktop/src/views/projects.rs). Source/locale/syntax checked and included in the successfully compiled `09442acb`/`e97dbfa4` candidate; all three exact headless Rust/AccessKit fixtures passed: ninth-result pointer click, CZ collapsed-results action, page scrolling and stale Operations filter reset. Exact candidate installed on AdamPC; installed retained-results interaction walkthrough remains unverified. | Verify reaching a ninth result in CZ and EN on narrow/wide installed windows with mouse and keyboard. Exercise wheel/trackpad and keyboard use in the secondary menu and long trace. Do not reimplement the already removed Requests scroll. |
| P1 | **Task payload visibility depends on recording and access.** Activity searches by the verified request ID. A single exact stored match offers one confirmation per field. Detailed telemetry enables access to retained content and records future requests. | A Windows development window opened the exact trace from Activity, displayed retained input after confirmation, preserved the filtered index on cancellation, reported an empty output and returned to the original Activity record. An isolated Hub verified all four capture combinations and rejected detail reads while capture was disabled. An optimized Windows candidate displayed the disabled telemetry state. The updated development window opened Activity's telemetry link with the loaded controls visible without scrolling. [Activity and trace walkthrough](DESKTOP.md#understand-a-task). | Repeat the workflow on the installed build. |
| P1 | **Run history joins prefetch and reuses the loaded page.** | The Windows frame benchmark with an isolated live Hub recorded first-display medians of 782–965 ms and cached-reopen medians of 9–12 ms across three fixture cohorts. The server observed one history page per sample. [Live benchmark](#live-run-history-benchmark) | Compare the installed build and development build on the same real history. Measure reload, external task changes, file replacement, offline recovery and larger pages. Record request counts and latency percentiles with more samples. |
| P1 | **Verify the dashboard-era update through the Windows service manager and signed distribution.** An isolated v8.2.0 installation with its original skills and plugins passed rollback and retry against a revision-pinned candidate. Exact LF and CRLF release files passed payload transaction checks. A same-path edit was refused before stopping the service. | [Interrupted Windows update and retry](#interrupted-windows-update-and-retry), [Update guide](DESKTOP.md#updates-and-transfers), [active plan](../.local-ai-hub/plans/plan_pr10_native_desktop.plan.json). | Verify the actual service-manager lifecycle and signed delivery. |
| P1 | **Historical behavior acceptance is incomplete.** All static dashboard control IDs and literal generated interaction IDs now map to current native surfaces with evidence states. A current PR #11/#12 file/symbol comparison is recorded in the refreshed consolidation checkpoint; their exact heads are ancestors of local master. The remaining crosswalk work is to verify each action's data source, result/empty/error/loading behavior and keyboard path against native, CLI, HTTP and MCP contracts. The dated history is revision-bound; its old test counts are not current receipts. | [Current control-level crosswalk](#current-source-crosswalk-projects-and-knowledge), [capability matrix](#capability-and-acceptance-matrix), [historical report](history/2026-12-01-desktop-parity.md), plan `task_pr10_ux_inventory`. | Exercise and trace each mapped flow against current source and candidate-bound tests/runtime receipts; mark behavior `present`, `partial`, `missing`, `intentionally retired` or `unverified`. Remove duplicate or obsolete code only after proving it is unused. |
| P1 | **Home/project data and missing-folder states need reconciliation.** A Windows development build displayed 71 registered projects against the live Hub and distinguished reported missing folders. Candidate `ae675681777c` showed a current error in Projects, then removed it automatically when the fixture reported Ready while retaining the old detail in the Hub response. Home and export readiness omitted the old detail. Confirmed project export produced a valid ZIP whose manifest contained only the selected fixture root. | [Project empty state](../desktop/src/views/projects.rs#L139), [operator guide](DESKTOP.md#find-your-work). | Reconcile the installed Home and Projects counts against current Hub records. Verify deleted or moved folders, indexed records and offline recovery without changing live registrations. |
| P2 | **Copy, hierarchy and page density still need a complete UX pass.** The current Windows renders cover the full-page model and plan inspectors, selected trace and task content, the project picker and the compact execution chooser. The first dedicated CS/EN text pass simplifies execution progress/recovery, Global Tasks search and incomplete states, and Home savings/telemetry status messages. The exact backend recommendations, shared project-exclusion keys and distinction between missing, stale, and real zeros remain intact. Remove repetitive guidance from normal views; keep essential recovery steps and detailed evidence accessible. | [Native Windows walkthroughs](#windows-native-rendering), [project status rendering](../desktop/src/views/projects.rs#L680), [shared status projection](../desktop/src/records.rs#L891), [execution copy](../desktop/src/execution.rs), [global task copy](../desktop/src/global_tasks.rs), [Home copy](../desktop/src/views/home_global.rs). 9 isolated Rust checks passed, including the real translation catalogs; native acceptance of the changed copy is pending. | Continue reviewing Projects, Work/Tasks, Knowledge, Models, Diagnostics and Settings at standard and compact sizes for primary actions, long values, table overflow, loading/error/empty states, keyboard focus and back navigation. Confirm current indexing errors and cleared historical errors across Projects, Home and archive readiness. |

The native workflow completion adds aggregate Home, exact request-to-trace actions in the full-page inspector, retained input/output/event readers, dedicated benchmark and archive results, readable diagnostic checks, and compact reader/measurement geometry. These are covered by source, native interaction and simulated-render evidence in the [operator guide](DESKTOP.md#interface-previews). They narrow the implementation gaps above; they do not close the real-installation, physical-model, cross-platform or user-data acceptance requirements. The dated [remaining-work snapshot](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/REMAINING_WORK_2026-12-02.md) retains its original revision and evidence boundaries.

### Platform, acceptance and release gaps

The [operator guide](DESKTOP.md) describes checked-in contracts and separates
historical defects from current acceptance. Use the exact candidate's build,
bridge and installed-runtime receipts; an older audit or another revision's
passing tests does not establish release readiness.

| Priority | Gap | Required closure |
| --- | --- | --- |
| P1 | **Full operator journeys are not accepted on every supported platform.** | Current exact-revision CI plus Windows, Linux and macOS journeys for project/installation choice, plans/tasks, edits/conflicts, Knowledge preview/apply, logs/traces, model management, transfers, service lifecycle, update recovery, offline/error/unknown outcomes and dirty drafts. Linux Xvfb debug-window evidence is not a substitute for release graphics or Windows/macOS UI behavior. |
| P1 | **Accessibility and responsive layout lack native acceptance.** | Keyboard-only flow, real screen-reader/AccessKit use, native file/folder dialogs, narrow/wide windows, light/dark/system appearance, DPI/font scaling, long paths and localization-length text. Headless widget trees cover only a subset. |
| P1 | **Cold-start, first-ready, large-list and long-run performance lack current receipts.** | On release builds for every platform, at least three offline and three online cold/warm starts, first-ready time, and at least 60 seconds of active/idle/minimized CPU/RSS. Include large project/task/history inventories and renderer, hardware, Hub and bridge-child details. Missing phases stay unverified. |
| P1 | **Physical model/runtime behavior is unverified.** | Verify supported GPU/CPU model availability, load/unload, fresh VRAM admission, cancellation during gaming/maintenance and driver recovery on real hardware. Synthetic fixtures do not establish model quality, capacity or memory behavior. |
| P1 | **Installed delivery and release gates remain open.** | Clean install, upgrade, interrupted/failed-update recovery, headless opt-out, launchers, ownership-safe uninstall, delivered binary/checksum/SBOM, Windows signing and macOS signing/notarization. Inspect current candidate CI; keep PR #10 draft until all required checks pass. |

### Stale plan items and features that are not absent

The active `task_pr10_ux_foundation.next_action` still says to restore Tasks,
Run history and Updates. Current source and [the operator guide](DESKTOP.md)
already expose those views, so this is stale plan wording that must be reconciled
against current source; do not rebuild them blindly. That next action also says
to link live search indexes and mark missing project folders. The capability
matrix documents an RAG index review with honest availability states and the
Projects view exposes project status; reconcile both plan bullets against the
actual chooser and live-project journey before treating either as absent. The
same guide documents inventory prefetch and cache invalidation, and current
Activity source includes direct task input/output actions. These facts do not
close performance, retention or visual-runtime acceptance above.

Current source labels the empty project scope “All projects” and the Home heading
“Workspace overview”. Aggregate Home now presents observed registered-project
and scheduler counts, recent retained HTTP records and exact project/request
links. Its primary history action clears prior request filters. Source, native
interaction tests and simulated renders establish this behavior; reconcile it
with real registered roots and retained history before closing installed-host
acceptance.

Home's four navigation shortcuts now expose localized AccessKit button names.
Task analytics and task-search labels, placeholder and helper text use the
selected locale while routing retains its canonical view identity. Regression
tests cover the rendered shortcut/search labels and route behavior; native
screen-reader and keyboard journeys remain open.

The December 4 local desktop checkpoint reduces duplicate section navigation,
keeps every advanced destination searchable, groups Home and Projects only by
explicit repository identity, keeps related roots on one Projects page, and
separates unavailable folders. Home shows skeleton loading only when a first
snapshot is expected. Projects also has an interaction regression proving the
bulk “Cleanup missing” control is accessible, produces the exact reviewed
action, and does not dispatch before confirmation. The candidate passed 643
desktop Rust tests (1 ignored), formatting and Clippy locally. These results establish source and headless UI
coverage only; native Windows interaction with real Hub data, screen readers,
GPU/model/Laya workflows, and other supported platforms remain unverified.
On the same local master candidate, all 48 changed Python test files from PRs
#24 and #26 passed: 1,064 passed, 4 platform/environment skips, with one
Starlette/httpx deprecation warning. The selected fixtures and wire tests did
not use the shared live Hub; this does not replace full CI or runtime acceptance.

No dashboard implementation filename was found by the scoped source/tools scan.
Names in cutover guards, package exclusion rules and revision-bound history are
intentional audit evidence, not proof of a surviving legacy UI. Conversely,
their absence from a filename search is not proof that all runtime routes or
release artifacts are clean; use the explicit closure evidence above.

### User-reported issues not freshly reproduced on this snapshot

- The 2026-12-01 screenshot showed a cramped Activity record overlay and did not
  show task input/output. Current source contains full-page record detail and
  direct trace-backed input/output actions. A fresh Windows screenshot and a
  record with actually retained content are still needed to verify the fix.
- The user reported that registered projects and their data were not visible.
  Current code has an All projects scope and project inventory; exact live data
  completeness and missing-folder signaling remain to be checked with the real
  registered-root set.
- The user measured history at 8.7 seconds. The isolated benchmark below uses
  six seeded tasks. Reproduce the user's workload and exercise external task
  changes before comparing latency or declaring cache invalidation verified.

#### Synthetic desktop-frame measurement

On candidate `b55efcad`, the ignored
`measure_synthetic_run_history_in_desktop_frames` benchmark rendered 100
fabricated task rows at a 1200×760 viewport. Five samples had a first-frame
median of 109,054 µs (107,437; 108,013; 109,054; 113,127; 124,216) and a
warm-frame median of 4,228 µs (3,276; 3,896; 4,228; 4,242; 4,666). This
isolates desktop rendering and its in-memory cache; it does not measure Hub/API
latency, persisted history, an installed build, or the user's 8.7-second
workload. It does not show that the reported delay is resolved.

A follow-up source change limits each task card's redaction pass to the fields
the card displays, instead of recursively sanitizing the complete task record
on every frame. The task-page endpoint also obtains its two global count values
with one aggregate query. Desktop task-page requests now skip repository and
global count queries because the UI does not display those values; other API
callers keep counts by default. Background inventory now schedules Run history
before Projects when a repository is selected; it falls through to Projects
when no repository is selected. This only changes warm-up order and has no
post-change frame or live history measurement, so these optimizations do not
establish that the user's 8.7-second delay is resolved.

Run history opens with 25 rows per page to bound its initial response and card
rendering work. The existing page-size control still offers 50, 100 and 250
rows. This does not establish that the reported 8.7-second delay is resolved.

Repository-scoped task pages now have an expression index on the checkpoint's
project identity, ordered by update time and task ID. Existing state databases
build it during schema initialization. Its first-build cost, storage/write
overhead, and effect on the reported history latency remain unmeasured.

#### Live run history benchmark

From the repository root, point `LOCAL_AI_HUB_ROOT` to a trusted install or
source checkout with `tools/desktop.py` and its configured Python environment.
Point `LOCAL_AI_DESKTOP_MEASURE_ROOT` to the checkout whose history you want to
measure. It can be a different checkout with non-empty run history.

```powershell
$env:LOCAL_AI_HUB_ROOT = 'C:\path\to\local-ai-hub-install-or-source-checkout'
$env:LOCAL_AI_DESKTOP_MEASURE_ROOT = 'C:\path\to\repository-with-run-history'
cargo test --manifest-path desktop/Cargo.toml measure_live_run_history_in_desktop_frames -- --ignored --nocapture
```

The test needs a configured live Hub and non-empty run history. It starts at
Projects with idle prefetch enabled, waits for Run history prefetch to start,
then navigates while that request is in flight. Its output gives the in-flight
prefetch-to-first-display time (from request launch), first display time from
navigation, cached display time (reopening in the same process without another
navigation request), background inventory request count and number of history
rows. It also reports the maximum rendered egui frame duration while waiting
for prefetch and first display, the test process's user-plus-kernel CPU-time
delta, and current/peak sampled RSS for that process over the same wait. CPU
and RSS are process-level sampled evidence: they do not represent system-wide
usage and are not already measured live values. Check that the row count is
non-zero and comparable across measurements; different history sizes can
change timing. Run
it several times under comparable host, Hub, repository and history conditions
before comparing timings. The 8.7-second figure is a historical user-reported
baseline. A separate live attempt on 2026-12-03 did not complete prefetch within
30 seconds. Commit `5396c871` now emits partial diagnostics when prefetch fails
or history rows are missing; these diagnostics are not a successful timing
measurement. An earlier attempt returned `internal server error` from
`/api/agent-state/tasks`. An older live frame run on `d83cb606` completed with
six rows at 785 ms on first display and 16 ms on cached reopen, but it did not
measure the revised in-flight prefetch path. The cause of the failed attempt
remains undetermined.

On 2026-12-10, the Windows x64 test executable with SHA-256
`8a5e8d0e942a3ec1ecc9bebc4532c41b0b0bdba3935ee623c8dbdaf88a6176c2`
ran five fresh test processes per fixture against an isolated live Hub.
The history endpoints used the current source checkout and temporary
projects populated through normal task creation. Each test navigated while
the initial page fetch was in flight. All measurements below are in ms.

| Stored tasks | Rows in first page | First display median (range) | Cached reopen median (range) |
| --- | ---: | ---: | ---: |
| 6, Git checkout | 6 | 782 (661–1,056) | 9 (8–28) |
| 6, directory with project identity | 6 | 814 (736–865) | 9 (7–13) |
| 100, directory with project identity | 25 | 965 (800–1,145) | 12 (8–19) |

Each sample requested one history page and neither navigation issued another
history request. A direct desktop bridge call to the history page performed
one readiness check. The full frame test also prefetched Projects, which
accounted for the second readiness check in the Git cohort. An offline
history read returned `Hub is not reachable.` and left the isolated port
closed. The tests measure egui frames, the desktop bridge and an isolated Hub.
Installed rendering latency and the original 8.7-second workload await
comparable measurements.

The inventory watcher compares modification time, size and file identity for
database and canonical task files. Unix uses device/inode; Windows uses the
volume serial number and file index read from an open file handle. If file
identity is unavailable, the watcher invalidates cached inventories rather
than trusting matching timestamps and sizes.

### Recommended order

1. Reconcile stale plan bullets against current code; finish the five-state
   dashboard/CLI/HTTP/MCP inventory and exact PR #11/#12 comparison.
2. Verify aggregate Home and registered-project selection with real Hub data;
   make missing folders/indexes obvious.
3. Remove unnecessary nested scrolling and complete compact/standard visual
   reviews across every section.
4. Source now keeps Activity's explicit missing-record guidance and adds one
   localized Run history note when an event has neither trace nor request link.
   It states only that this page cannot open retained input/output; it does not
   infer why a link or capture is absent. Next, verify retained input/output
   and this message with real records while preserving opt-in capture,
   redaction and confirmation.
5. Measure first/warm history reads and external-change invalidation; fix only
   measured stale/slow paths.
6. Prove one-time data-preserving offline migration, current dashboard removal,
   cross-platform accessibility/runtime and installed release acceptance.

## Remaining release acceptance

The current audit includes a real Linux debug-build window review under Xvfb:
visibility/focus, bridge readiness, F5 producing an HTTP status request and the
Hub remaining alive after the window exits. That run used software rendering.
Its minimize phase was blocked by unavailable window-manager/Xfconf/DBus
integration. It does not establish release performance, hardware rendering,
full graphical acceptance or current Windows/macOS results.

### Windows staged installation

On 2026-12-10, the Windows x64 optimized candidate with source digest
`a49c71dab0c7a7f7118317391709321d2aae9055a5f91219eb0ba0ea341e61c0`
and binary SHA-256 `e9e2db2a24bf1cc7ee6060cf1e1089b2410a2921cc7efe7b40fb40f986a5d6cf`
was installed into an isolated versioned `bin/desktop/8.2.1` path and launched
through `hubctl desktop`. The installer verified the binary checksum. The
Python service in that fixture used the working-tree source, including the
then-untracked `preprocess_contract.py` module required at startup.

The installed window selected the intended registered root through the
keyboard filter, showed Ready while the backend still held an older indexing
error, and opened active telemetry controls from a metadata-only Activity
record. Export saved a valid ZIP containing only the selected project's
record and kept its index status visible. The staged HTTP service returned
404 for `/`, `/dashboard` and `/favicon.ico`. This covers those workflows on
a staged Windows install. Signed delivery and the rest of the matrix remain
open.

### Windows native rendering

On 2026-12-10, a temporary development build with a screenshot callback ran
against an isolated Windows Hub. The desktop input manifest SHA-256 was
`f076b690904d06a3f34a2b9b2b9eb9b83f8ae9fb760c0bfe3e93ee53e0a6d573`.
The development fixture executable SHA-256 was
`98dcd0987a48ae781c0de60a962304af538c0f1a323bbeb3b87593290c896bf7`.
The versioned installer and `hubctl desktop` launched the fixture, whose
screenshot callback captured the native renderer after each tested view
completed. The captures use 1200×760 and 800×600 logical window sizes at
125% Windows scaling.

The Projects view showed two same-name registrations. Its focused selector
showed the registered-project filter and optional folder entry. A project
with a retained older error appeared as Ready. The scoped Knowledge query
returned the exact project's declaration, and the editor showed that
revision without loading the catalog first. At compact size, the trace
Input view showed both captured previews side by side, with a Copy and a
Read full action in each heading. Event paging remained available on
Events. The refreshed Windows Rust run passed 59 trace, 44 Knowledge,
3 project-picker and 7 preprocessing tests. The fixture used scripted
navigation to capture rendered frames. Installed mouse and keyboard
acceptance on the final delivery remains a separate check.

On 2026-12-12, an isolated debug run initially failed Win32 focus
(`SetForegroundWindow=False`). A later run of the rebuilt candidate passed
focus, F5 refresh against the isolated Projects inventory, minimize and Hub
availability after desktop exit. During a separate longer screenshot run, the
Overview and Observability screens were viewed at 1200×687. Manually navigating
away from Projects invalidated that runner's Projects-only F5 assertion; this
does not invalidate the separate successful lifecycle run.

A follow-up renderer build (SHA-256
`51a720d6a38b6d384d74853c322fd7f7d3f5aaee873cd80552121859dda1369d`)
showed a single **Refresh trace** action in the open trace at both window
sizes. Vision review remains available from the trace list in the same project.
The targeted tests covered the shortcut from the list and confirmed that
**F5** on an open trace reads its exact ID and cursor while preserving the
paused state. The trace and shell groups passed 60 and 27 tests, respectively.

A model workspace renderer build with executable SHA-256
`723016b78424a4ac94b30c117e2700347b44ef0e8cc4e47fcb2739896d8af86a`
and desktop source manifest SHA-256
`62a51ca89318846c355dc63c3c43d5285bea9011176c3b967fdf2f8eb2a195aa`
showed two installed models and one confirmed loaded model while a second
runtime's complete inventory was unavailable. The 800×600 logical window
showed the partial-observation warning, **Details** and **Benchmark…**
before scrolling. Model details showed the backend and reported memory.
The benchmark form carried the selected fixture model and exposed its
prompt and limits. Scripted navigation exercised these displays.

The Windows test run passed 52 model tests and 17 benchmark tests. A
real HTTP and desktop IPC test with fixture runtimes verified partial and
unavailable observations, omission of endpoint addresses and the existing
restriction on removal when residency is unavailable. GPU placement and
benchmark performance on physical models remain separate measurements.

A subsequent isolated Windows renderer build used executable SHA-256
`5612e9ec46260c37c4b4698cf3b92d8d92fa879a3def50e6d01aa70ce9478040`
and desktop source manifest SHA-256
`e1f5289ab8d8ea7f58e094f0d872959d3949810e55d1a3e9a0b721ee4bf81133`.
In the 800×600 logical window, model detail showed the exact name and
residency above **Benchmark…** and model measurements. A seeded plan task
showed its title and verification state above **Edit details in workspace**,
with its next step and acceptance criterion visible. Rust UI tests exercised
both controls and verified that they preserve the exact selected record.
The renderer used scripted navigation in a temporary installation.
The uninstrumented Windows target built successfully. Its Rust test target
passed 741 tests, with two manual run-history measurements ignored. The suite
also covered the accessible Activity cursor and the Czech Overview text for
the total and paginated list of active requests.

The focused Python run passed nine plan and desktop bridge tests. Its
isolated HTTP and desktop IPC round trip edited a plan card, bound it to
an execution task and rejected stale revisions and cross-project binding
between two same-named repositories.

A native Windows walkthrough used disposable repositories both named
`Shared`, with the same plan and card IDs in each repository. The board
loaded Alpha's card through the desktop bridge. Editing and confirming
the card changed its title in Alpha's plan, and a fresh Beta read kept its
original title. Selecting Alpha's saved execution contract and confirming
the exact binding displayed a successful result from the isolated Hub.
The walkthrough injected pointer and keyboard events into the test
application and used its actual renderer, HTTP service and desktop IPC.

The first walkthrough found that the compact picker truncated the path
before the distinguishing folder. The execution picker also clipped the
task list below its controls and displayed a saved contract as untitled.
The corrected Windows renderer showed both `Shared` options with their
distinct path suffixes at 800×600 logical pixels. It accepted a selection
from the dropdown, scrolled to the execution card with its recorded goal,
and completed the edit and link at that size. The Hub returned HTTP 200
for the exact plan, task, execution session and reviewed revision.
The renderer executable SHA-256 was
`3965f47cb2ba2502b2931919a51111677997423e3b9e356388fb3f4151596d90`.
The matching desktop source manifest SHA-256 was
`1acc49fba9ac400770903589f6fb25e7c03c5af60d22444298b05e6e6036842a`.
Its Rust test target passed 743 tests with two manual measurements ignored.

The next 800×600 walkthrough saved a card and opened the execution chooser
from the same editor. The Hub returned the saved card and a new file
revision. The link confirmation used that revision, and the Hub accepted
the binding without a plan detail read between the save and the bind.
A fresh read confirmed the edit in Alpha and the original title in Beta.
The renderer executable SHA-256 was
`3329e701ae58fc99e791c217f36ee503d786829a373e317e063be5d13c6375c0`
and its desktop source manifest SHA-256 was
`4dea968c8a69def3b0082795987463c28df29def96794a1c2c9d8d7935f70219`.
The focused Rust tests covered the persisted revision, a changed selection,
an incomplete or uncertain response, and text edited during a save.
The full Rust suite passed 744 tests with two manual measurements ignored.

The Service logs walkthrough used the actual HTTP and desktop IPC readers
with a test log file. The 800×600 window opened at the newest entries and
kept a matching two-line record visible after a simulated HTTP read failure.
An initial failure showed no entry count. The walkthrough also exercised
both paging directions, a stale cursor after truncating the fixture file,
recovery with **Latest**, an empty file and a source without a recorded file.
At 1200×760, **Follow** displayed a newly appended entry. A real diagnostics
run listed the failed inference check above the three passing checks.
The log renderer executable SHA-256 was
`3c318f1d2490cfa23ea5303a9aa274f0b897a35837fbff0262ad73fbec579211`
and its desktop source manifest SHA-256 was
`b77b8f172d117052052ab9047746b03fba6d353b087eb247be58c80aeaa9b9f1`.
That snapshot passed 745 Rust tests with two manual measurements ignored.
The targeted Python run passed 73 log and desktop bridge tests. The
POSIX FIFO test was skipped on Windows.
The first diagnostics run now shows **Running checks…** in the report
area until a result arrives. The final Rust test target covered both the
first run and a rerun with a previous report present. It passed 745 tests
with two manual measurements ignored. Its desktop source manifest SHA-256
was `bd35d3b062b1ee500293abc89f11bf0b6070b38e7768893e132d02d4906cc7f6`.

The Settings walkthrough used simulated egui input in an isolated
versioned Windows installation at 800×600 and 1200×760, through the actual
local HTTP server and desktop IPC. A failed configuration reload (HTTP 503)
kept the `cpu` draft and disabled the save button. A successful reload
restored the save action and the confirmation showed a single
`hardware.profile` change. The write returned HTTP 200 and a restart
requirement. The form and controls remained visible with saved `cpu`
and active `auto`. A separate read confirmed both values in the source
details. The Czech reset confirmation returned HTTP 200. It disabled
further writes until a refresh, which confirmed the override was removed.
The installed operator Hub continued running during the walkthrough.

The instrumented Settings renderer SHA-256 was
`40e91e81e700cf1774aec378debf088c2c8d36d0b16f752f3fd9ee7d1aab92a9`
and its source manifest SHA-256 was
`9f0621b8e39c629cd19dca4b7d85f9380037d4a495f1b36fc2ff5dbb64634e00`.
The separately built test target included formatting changes in the draft
modules. Its desktop source manifest SHA-256 was
`544869291817733ffa4595fb670b6ab89a10176577469e40a48e741a39b99375`.
It passed 746 Rust tests with two manual measurements ignored. The targeted
settings and bridge suite passed 182 Python tests.

The Updates walkthrough used the same Windows fixture input hooks. A
deterministic release-check fixture offered version `8.2.2` and the UI
showed the exact revision in its confirmation. A newer unconfirmed
installation report arrived during the review. The real update endpoint
rejected that submission with HTTP 409 before launching the installer.
After refresh, the workspace showed the last installation as unverified
and exposed the reported attempt directory and current check failure.
A separate temporary Git checkout used the actual Git status command.
The desktop showed `origin/main` with one commit ahead and two behind.

The Transfers walkthrough used the ZIP path field with a deterministically
indexed source file. The 819-byte archive contained both the file reference
and the deterministic index entry for `example.py`. The desktop import
receipt reported one restored file reference for a second registered root.
Read-only checks confirmed the file reference and deterministic entry under
both roots. The encrypted support export showed its password reveal control
in the receipt and required a password to read its encrypted entries.

The shared Updates and Transfers desktop source manifest SHA-256 was
`2214a2f2f368af818b9aa75aa6393960d15dc1a6eff8114c1408ba9977053b47`.
The instrumented renderer SHA-256 was
`2dbd1290ac83745458dd79f6c3eca94d52495f5abf272ef3a1f8fdce4bd4d5d0`.
The exact desktop test target passed 746 tests with two manual measurements
ignored. The targeted Python update and transfer suite passed 41 tests.
The release registry and prior installation report were fixtures. No release
was applied to the live installation.

The compact Home walkthrough showed one project summary and a separate
request and scheduler card at 800×500. **Browse projects** opened the registry
for the same Hub and showed its two registered projects. Knowledge showed
loading while the local operation catalog was pending. An injected catalog
failure showed the reload action. The retry opened **Browse** for the same
project at 1200×760. The instrumented renderer SHA-256 was
`f0626daf4ebcd707d233de30ff98a2254dda324d90d504a34c6338bfe4bf1f6a`.
The shared desktop source manifest SHA-256 was
`a7c88b249a763ca79b44ab295ec4552a09a75b903bc2c356fd3717f0d7f95866`.
The exact Rust target passed 748 tests with two manual measurements ignored.

### Offline migration from the dashboard era

The Windows fixture used the published `v8.2.1` source at
`43fa2b600ebc99769f2e0a1d0632b73157115481` to register a test project,
index a file and write an Agent OS history event using state version 11.
The fixture added the retired dashboard configuration keys to exercise
both the base configuration and runtime override. With the old app
stopped, the current offline migration removed those keys, preserved the
CPU profile and verified both original configuration backups.

The state migration advanced from v11 to v23. The file reference,
deterministic index entry and history event matched the original evidence.
The verified state backup retained version 11 and the original index rows.
A second invocation returned `current` for both migrations and retained
the checked configuration and database bytes. Starting the installed
current wheel with the migrated state returned HTTP 200 on `/ready`
and `/api/preprocess/projects` with the original project root, and HTTP
404 on `/dashboard`. The targeted config, state and update transaction
suite passed 60 tests. Three Windows symlink cases were skipped because
the required privilege was unavailable.

### Interrupted Windows update and retry

The managed updater previously refused the published `v8.2.0`
configuration because it migrated the operator TOML and then validated
against the adjacent defaults that still contained the dashboard keys.
The updater now migrates a private copy of those defaults before copying
the operator files. The regression test verifies that it can read a state
location inherited from old defaults with the install's three TOML files
unchanged. The focused installer and configuration suite passed 86 tests.

The Windows walkthrough used state and payload files from `v8.2.0` at
`e1c357231244e7984b24d5f722fa024361fa1306`. The current updater initially
refused a skill-file conflict without a recorded previous-release baseline.
The fixture then archived the original 12 skill files and 99 plugin files
before rerunning the transaction. Their bytes matched the source archive.
Eight skill files and 84 plugin files had changed at the same path in the
incoming snapshot.

The walkthrough used the production payload transaction, wheel install,
state migration and rollback with lifecycle hooks limited to the owned
fixture processes. It reused the pinned dependencies for offline
installation. The new Hub reported ready with state v23 before the
injected interruption. Rollback restored the original configuration
bytes, wheel and state v11. The previous Hub returned ready with the
original project and history event. The retry installed v8.2.1, retained
the index records and returned HTTP 404 on `/dashboard`. The versioned
desktop loaded the registry and opened the migrated project with a
keyboard selection in the instrumented window.

The candidate wheel SHA-256 was
`11a78527387a63d953adc6839cce216a8ab1d4d5833c64e9890a629b21a258c6`.
The matching source archive SHA-256 was
`9ec765e0e94ca97143ca02849955d4c2aeb64d7d52180558db237c1f874f3bc8`.
The walkthrough covered an interrupt handled by the updater. Forced
termination, Windows service-manager integration and signed release
delivery remain separate checks.

A follow-up started from a fresh `v8.2.0` installation with all 111 original
skill and plugin files still in place. The updater compared them against
[the bundled release hashes](../tools/legacy_release_assets.json) for the
exact release commit `a9680ee5eb13eb0c525d7281b146e3c6032b815e`. The migration
also carries the archived release hashes for 8.0.0, 8.1.0 and 8.2.1. It uses
those hashes only for verified source updates and installs with no recorded
asset baseline. All four original sets match `git -c core.autocrlf=true archive`
for the corresponding release commit. The companion LF sets use
`core.autocrlf=false` and `core.eol=lf` for the same commits. Both forms of each
release passed an isolated payload transaction with its 111 original files.
For the LF v8.2.0 fixture, an edited asset stopped the transaction before the
stop callback and an injected failure restored its original LF bytes. These
checks exercise the payload transaction directly.

A local same-path edit was refused before stopping v8.2.0. After the test
restored the original file, the candidate reached ready at state v23.
An injected interruption restored v8.2.0 at state v11, the original skill
bytes and the project and history. The retry preserved a custom skill at a
separate path and recorded 119 shipped asset hashes. The instrumented
installed desktop opened the migrated project via `Ctrl+L` and showed its
current project card. The focused Python suite passed 110 tests and skipped
three cases that require Windows symlink privileges.

The follow-up candidate used source manifest SHA-256
`28a32a25b36e5b5edb2b0d3f3fbb12d56840d276b68fa5482383747bc9c263e1`,
wheel SHA-256 `bea10b4815c0b933ede236978388b11b4a5c6d17a0a4096dae7916a7dbe528fb`,
and source archive SHA-256
`3526e737414282e1d62386866fff8abe4bd6b69b52dcc2cf8a88d6e38a0f786d`.

A subsequent desktop build opened the same migrated project from the
registered-project dropdown in an 800 × 600 logical window. The project card
showed `Files: 1` and the current waiting reason. The single **Index inventory**
navigation control opened the inventory and preserved the selected root. The
Hub returned HTTP 200 for both project and workspace inventory reads. The
accessible navigation regression checks that there is exactly one inventory
control. The full desktop suite passed 748 tests with two ignored. The
instrumented renderer used source manifest SHA-256
`8deba24beb952c68797098bf9662cc6161c1867bc96780ec36752135bc8001b8` and
binary SHA-256 `7149beb9dd31e7fcefacf10f1a787e83ab6bee1432f4bddc42a2caa7695ccbf6`.

In the next build, an empty index inventory rendered one empty-state message
and no filters or pagination at 800 × 600. **Search project knowledge** loaded
Knowledge for the exact same migrated root. An accessibility test covers the
empty controls and the page captions in English and Czech. The full desktop
suite passed 749 tests with two ignored. The inventory and notification-area
walkthroughs used the instrumented build with source manifest SHA-256
`d702591c3873734cef3a1e326958676712154d1e34485871e3f5bdbd276b6daf` and binary
SHA-256 `aa82e45fcf6886e7311ae10aeb8af1f06016f14f09bb495ac7b5fd05ecd5b2f3`.

### Windows package verification

The working-tree snapshot based on `d97a454f` used source manifest SHA-256
`2e8939f667d53dcdbeebb13fe4952734ca28cb5adcdf1e2c7054e87d90aaa3e7`.
The source archive SHA-256 was
`964e159109d99161ec22f9bf725956d2c37e4d3e7cea8fc9468579fcac3aec6a`.
The wheel built from that archive had SHA-256
`3290f4923dd40923e39fbbf10cb3ec2b1cfd5c84b6df1e13f706f4c4e210f509`.
The source cutover and package artifact guards passed. A fresh virtual
environment reused the pinned dependency files from the previous isolated
environment and installed the new wheel. `pip check` and the real MCP
status and planner-schema smoke passed from the installed wheel. The
distribution, installer, release and cutover checks passed 53 Python tests.

The optimized Windows desktop built from the same archive had SHA-256
`6e2567436daa2093c4f2c5003a335c2e962e26ce2d22f6c13bd2e1daeb6581d9`.
The versioned installer copied that exact executable. `hubctl desktop`
launched it and the wheel-backed HTTP server observed the project registry
and desktop-resource requests. `/health`, `/ready`, `/api/status`,
`/api/config` and `/api/preprocess/projects` returned HTTP 200.
`/`, `/dashboard`, `/dashboard/`, `/favicon.ico`,
`/ui_static/dashboard.html`, `/static/dashboard.js` and
`/assets/dashboard.js` returned JSON HTTP 404 responses.

In a separate instrumented render with the same 117 desktop sources and
installed wheel, the compact selector opened the first registered project
by mouse and the second by keyboard after filtering. **Project knowledge**
opened for the second root. **All projects** returned to an aggregate Home
showing the two registered test roots and zero worktrees. This verifies
Windows package startup and these project interactions. Signed release and
native OS dialog acceptance remain separate.

On 2026-12-10, the working-tree source snapshot
`cd12a465f924ad6e6ee2b0d22dc797fa4e808ece5e08a64d9b1763032bf7d583`
produced a source archive and a wheel built from that archive. The package
guard matched runtime, provider and desktop files to the copied source and
found no retired frontend payloads. The wheel SHA-256 was
`9e0b7d5d8ba85ed5ce360a8eedd44025705c9817b91c34a5e74a2dbf22504d42`.
It passed `pip check` and the real MCP health and planner-schema smoke in a
fresh environment using the release dependency constraints. The installed
module path confirmed that `preprocess_contract.py` came from the wheel.

The optimized Windows desktop candidate with source digest
`e154b61b57cd3de3fc71bc6dfeb1831c02303e6712ce13d967770c3b7b7b8b37`
used the same 117 desktop inputs as the source archive. A separate versioned
installation launched that binary through `hubctl desktop` and used the
wheel-backed Hub and source-archive launch tools. The native window showed
the connection online and both registered fixture projects. The wheel-backed
trace API returned the exact captured request, effective input and output.
The matching trace-details click in that installed window remains open.
Focused accessibility tests on the follow-up desktop source passed for
distinct original and effective inputs, missing originals, event previews,
and the exact field selected by each retained-content reader.

The current native trace toolbar also exposes **Service logs** when the
selected successful trace contains a usable exact request ID. Its focused
AccessKit regression verifies the ID filter, Hub log source, preserved
project scope and Back navigation to the same trace; redacted, clipped,
missing and explicitly non-exact IDs do not expose the shortcut. This is
widget-level regression evidence only. A visual native-window acceptance of
this new link and a live request-to-log read remain unverified.

Before treating a candidate as a desktop production release, retain evidence
for these distinct requirements:

| Requirement | Acceptance evidence |
| --- | --- |
| Current candidate CI | Required main/desktop workflows pass for the exact revision. Earlier branch/PR runs and local totals do not substitute. |
| Native operator journeys | Each supported platform: project/installation selection, task/plan creation and binding, editing conflicts, Knowledge preview/apply, logs/traces, model management, transfers, lifecycle and update recovery. Include offline/error/unknown outcomes and dirty drafts. |
| Accessibility/layout | Keyboard-only use, real AccessKit screen readers, native file/folder dialogs, narrow/wide windows, light/dark/system appearance, DPI/font scaling, long paths and localization-length text. Headless accessibility trees supply only part of this evidence. |
| Runtime resources | Release binaries, at least three offline and three online cold/warm starts per platform, first-ready time and at least 60-second active/idle/minimized CPU/RSS samples. Record renderer, hardware, Hub state and bridge-child usage separately; missing phases remain unverified. |
| Real model behavior | Physical supported GPU/CPU execution, model load/unload/availability, fresh VRAM admission, gaming/maintenance cancellation and driver recovery. Synthetic capacity fixtures do not measure quality or actual memory usage. |
| Installed delivery | Clean install, supported upgrade, failed-update rollback, headless opt-out, native launchers and ownership-safe uninstall. Verify delivered binary, checksum, SBOM and required signing/notarization receipts. |
| Operational limits | Retention, disabled recording, unavailable dependencies and permission failures remain visible and bounded. Long-running follow and large paged inventories preserve scope/responsiveness without invented data. |

Unverified platform requirements stay explicit in the canonical audit. Neither
this matrix nor the presence of a button is a completion receipt.

## Local master consolidation checkpoint (2026-12-04)

Code checkpoint: checkout `desktop-master-polish` was clean on `master` at `3e3d83776ce472039702424d7ebfe6844eb8307c`, 80 commits ahead of its recorded `origin/master`. This is a local integration only; no remote refs, PRs, release or live Hub were changed.

- PR #9 (`72323812`), PR #20 (`d700a391`) and PR #23 (`db41cb69`) are merged upstream and are ancestors of local `master`.
- PR #10 (`feat/native-desktop-hub`) is closed without merge. Its archived snapshots remain divergent; the current master has newer native implementations of the touched views and observability modules. The historical workflow crosswalk below remains open, so this is not a claim that every old control has been reconciled individually.
- Current heads for open draft PR #24 (`395ecb21`), #25 (`8c2d6a20`) and #26 (`b2668fac`) are ancestors of local `master`. Their GitHub PRs remain open; local ancestry does not close or merge them remotely.
- On exact current PR heads, #24 CI remains in progress with three full integration jobs active; Native desktop and Documentation passed. #25 CI failed in its full integration suite on the PR merge ref, while Documentation and Native desktop passed. Its targeted `test_task_canonical_inputs.py` failure is fixed on local `master` (86 passed), but the full matrix has not been rerun on this candidate. #26 CI failed in three full integration jobs; Documentation, Native desktop, critical coverage and the other completed checks passed. The exact current master has not rerun those full Python suites.
- Of 84 local branches, only three old archived snapshots are not ancestors of `master`: `archived/codex/pr10-preserve-history-fde90376` (`fde90376`), `archived/codex/pr9-v4-completion` (`7cdbcf46`) and `archived/codex/preserve-original-history-20261201` (`7a12f2e9`). Their desktop changes were reviewed as superseded; merging those divergent snapshots wholesale would remove current desktop files. No `origin/*` ref is outside local `master`.

Candidate-local verification after the current merge: desktop Rust suite **646 passed, 1 ignored**; merge-specific Python cohort **455 passed, 3 skipped**; canonical task-input tests **86 passed**; Rust format, Clippy (`-D warnings`) and `git diff --check` passed. The ignored/live-Hub and opt-in benchmark cases were not run.

Follow-up on local master `3917f2f8`: **43 targeted Python tests passed** across representative failures from the older PR #26 full-integration run, including Whisper cleanup/limits, RAG centroid and routing behavior, semantic-only retrieval, SQLite degraded fallback and canonical task inputs. This bounded rerun does not replace the three failed full CI suites on PR #26's exact head or prove the complete Python matrix on current master.

Projects follow-up: the missing-folder summary now uses the same predicate as the project filter and missing-project section, so an explicit `status: missing` remains countable when `root_available` is omitted. Its accessible summary regression failed before the one-line fix; the full desktop suite passes **646 tests, 1 ignored** afterward.

Commit `c5b82298` removes repeated section destinations from the top quick-navigation row, keeps every route in the searchable `More views` menu, and lets clicking the active sidebar section return to its primary view. Regression checks cover duplicate destinations, the default-route click and all shell navigation tests. A real Windows GUI journey, live Hub/model/GPU/Laya behavior and the full Python integration suite on this candidate remain **NOT VERIFIED**.

### Projects phase labels follow-up (2026-12-04)

Commit `b932f512` localizes all 14 exact preprocessing phase IDs from `Preprocessor.PHASES` in English and Czech. Unknown future values remain visible, with underscores rendered as spaces. The regression test fails against the old raw label, then passes for every known phase in both locales and for the unknown-value fallback. The full desktop Rust suite on this code commit passes **646 tests, 1 ignored**; format, Clippy (`-D warnings`) and `git diff --check` pass. This remains headless/source verification, not a live inventory or Windows visual receipt.

Commit `1d7107f5` distinguishes explicit `queued` from missing or future status values. Unknown project state no longer appears as an invented queue entry; Projects renders the existing localized unknown-state badge. Regression test covers both unrecognized and absent status. Full Rust suite passes **646 tests, 1 ignored**.

At the 2026-12-04 source checkpoint, `python tools/check_desktop_cutover.py` had passed and the source-distribution guard and retired HTTP route regressions had passed **4 tests**. Package artifact inspection had not been run at that checkpoint.

### Package archive inspection (2026-12-07)

At source revision `369deef11a3e81da6aa13173a7e31b713c718bf8`, the configured setuptools backend (84.2.1) produced these local artifacts. The `build` frontend was absent, so its configured `build_sdist` and `build_wheel` backend methods were invoked directly:

| Artifact | Size | SHA-256 | Archive entries |
| --- | ---: | --- | ---: |
| `dist/local_ai_hub-8.2.1.tar.gz` | 8,885,627 bytes | `A70D2C90255B2DF94F037ACBC189BD46F11317EC657BDDC83B97241D7037F510` | 3,113 |
| `dist/local_ai_hub-8.2.1-py3-none-any.whl` | 3,135,469 bytes | `9EDE08FABF7C1FBA382EA4F05646698397D6CCA76703C4E0019F57E382C232C5` | 604 |

Both archives include `local_ai_hub/http_api_get.py`; neither archive entry list contains a path with `ui_static` or `dashboard`. This checks names only, not file contents. The sdist was installed successfully to a fresh temporary target with `pip 26.2.2`, Python 3.13, `--no-deps`, and `--no-build-isolation`: 1,197 installed files, metadata and console entry points present, and no `ui_static`/`dashboard` path. A supervised isolated runtime from that install returned `/health` 200, `/` 404, and `/favicon.ico` 404; its owner-verified process was stopped, and the port had no listener afterward. Startup used normal hardware detection, but no model inference, Laya, Ollama or shared Hub/MCP. The artifacts and install target are local and ignored. The package guard and other retired-route requests were not run; dependency resolution, migration and rollback acceptance remain open.

### Refreshed package and runtime checkpoint (2026-12-07)

At source revision `b9cbe042bfcbb99f4c68c5e5293357e7a0fd387a`, `setuptools.build_meta` 84.2.1 produced a 3,113-entry sdist (8,864,171 bytes, SHA-256 `287B8E812BD30427C5D50A8EBA3A6FEB7653EBE91712F2DABD9C12D6CAA6D430`) and a 604-entry wheel (3,136,590 bytes, SHA-256 `57A7A7CA9D16DA70213FEB5899CD7434DA2B470865C3EDD926ACE200F4B8B22F`). The build frontend was absent; the configured backend methods were invoked directly. Neither archive contains paths matching `ui_static`, `dashboard`, or `legacy_web`. The wheel was installed in an isolated Python 3.13 environment with runtime dependencies; `tools/wheel_smoke.py` passed its isolated HTTP and MCP stdio checks (five tools). The sdist was installed in a separate clean environment without dependency installation; metadata, version `8.2.1`, and console entry points were present. An isolated supervisor launched from the installed wheel returned `/health` 200 with `hub_online=true`; `/` and `/favicon.ico` returned 404. Ctrl+C ended the supervisor; the owned listener exited and port 56790 had no listener afterward. The follow-up test-only commit `dcf5a422` changes no Python source, package configuration, or packaging tools. Integration suites, dependency installation for the sdist, migrations, rollback, GUI, GPU, model inference, Laya, and shared Hub/MCP remain unverified.

### Refreshed local integration checkpoint (2026-12-04)

At the start of this refresh, the integration checkout was clean on `master` at `2b203e5c` (`docs(desktop): crosswalk legacy dashboard controls`). Commit `0c0b906b` (English/Czech localization) and PR #20 head `8abe0dc6` are ancestors of this master. The current GitHub default-master revision `01e34e7b` is also an ancestor. The local `origin/master` tracking ref is older (`5d6fc74c`), so the checkout reports **89 commits ahead** of that recorded ref; no fetch, push, or remote mutation was performed for this checkpoint.

All **84** local branches were checked against this master. Only three archived snapshots are divergent: `archived/codex/pr10-preserve-history-fde90376`, `archived/codex/pr9-v4-completion`, and `archived/codex/preserve-original-history-20261201`. Every local remote-tracking ref is an ancestor. PR #10 remains closed without upstream merge; its old native-dashboard snapshots are superseded by current views and are not merged wholesale.

The upstream PR disposition checked on 2026-12-04 is: #1, #4–9, and #11–23 are merged; #2, #3, and #10 are closed without merge; #24–26 remain open drafts. The current relevant PR disposition is:

| PR | Upstream state | Local master disposition | Current checks on exact PR head |
| --- | --- | --- | --- |
| #9, #20, #23 | Merged | Their relevant heads are present in local history; #20 head `8abe0dc6` is an ancestor. | Historical checks are not a current-master receipt. |
| #24 | Open draft | Head `395ecb21` is an ancestor of local master. | CI in progress; Native desktop and Documentation passed. |
| #25 | Open draft | Head `8c2d6a20` is an ancestor of local master. | CI failed; Native desktop and Documentation passed. |
| #26 | Open draft | Head `b2668fac` is an ancestor of local master. | CI failed; Native desktop and Documentation passed. |
| #10 | Closed, not merged | Legacy UI behavior was selectively superseded; divergent archive snapshots remain preserved. | Not applicable. |

Thus the open PR changes are integrated **locally**, but the PRs remain open upstream. The failed full integration suites for #25 and #26 have not been rerun as complete suites on the current local master; passing focused checks do not replace them. The 141 static dashboard IDs and 59 literal generated interaction IDs are mapped in the crosswalk, while exact behavior/data/result parity, live GUI journeys, physical GPU/model/Laya behavior, package contents, and cross-platform acceptance remain separately unverified.

On source revision `2b203e5c` (while only this documentation ledger was modified), the native desktop suite passed **646 tests, 1 ignored**. `cargo build`, `cargo fmt --check`, Clippy with `-D warnings`, `python tools/check_docs.py` (**123 maintained Markdown files, 0 errors**) and `git diff --check` all passed. The build used the existing `desktop/target` and produced `desktop/target/debug/local-ai-hub-desktop.exe`, isolated from the installed Hub. It was not launched because the shared live Hub remains explicitly fenced.

Follow-up commit `332111d6` reduces Home → Recent requests project identity to the final path component; the full observed root appears only after expanding Technical details. Duplicate basenames are allowed and the exact request identity remains in its existing trace action. Regression coverage includes Windows/POSIX separators, repeated names, absent roots and English/Czech copy. On this source revision, the desktop suite passed **648 tests, 1 ignored**, the focused Home tests passed **4**, Clippy (`-D warnings`), formatting and the native debug build passed. The current cutover source guard and distribution regressions also passed (**11 tests**); live Hub and GUI interaction remain unverified.

PR #11 (`566d697c`) and PR #12 (`33196c93`) are merged upstream and both exact heads are ancestors of local master. Their added source areas map to the current native views (`changes.rs`, `execution.rs`, `records.rs`, `summary.rs` and trace workspace), with focused tests for reviewed Git staging/preview invalidation and execution snapshot identity, stale task results, publication previews and receipt paging. This verifies current source destinations and regression presence, not the live operator journeys or every historical edge case.

New active branch follow-up: `codex/fix-capability-fixture-receipts` is at
`eb24563c`, parent `395ecb21`, in the separate `pr21-budget-lineage` worktree.
That clean commit changes five Python source/test files. Its owner asked that it
not be cherry-picked while exact-head PR #24 checks are running. Current CI run
`47339667268` is still in progress: Ubuntu 3.14 integration failed; Windows
3.11 and 3.14 integration remain in progress. The branch is therefore not yet
integrated into local master; preserve it and wait for its owner to publish the
next exact PR head and obtain fresh checks. No remote action was taken here.

Current-master Python regression cohort: all 69 Python test modules changed
between PR #24 base `5d6fc74c` and head `395ecb21` were run on local master
`c677aaa1` (the only intervening commit to Python source was none; the later
`1c2fad97` change is Rust UI-only). Result: **1,525 passed, 7 skipped, 4
failed**. The failures are the two minimal/compact cases in
`test_agent_response_noise.py`, the explicit-profile case in
`test_mcp_response_budget.py`, and `local_ai_status` in
`test_operation_contracts.py`; all fail with `max_response_tokens too small`.
They are within the scope of the pending capability-fixture branch. Do not
count the branch's reported focused result as a current-master pass; wait for
the exact PR head and fresh CI before integration.

Commit `1c2fad97` applies the same path-label rule to the Performance project
list: show the final path component and retain the full root in its hover
details. The targeted path-label test passed, then the full desktop suite passed
**649 tests, 1 ignored** on current master. `cargo fmt --check`, Clippy
(`-D warnings`) and the native debug build passed. This remains headless/render
verification; actual Windows hover behavior has not been exercised.

### Latest local branch and PR inventory (2026-12-04)

Snapshot: local `master` at `7438f3e8e1b2fa5fba68e12839f217286794f267`,
clean and **114 commits ahead** of the stale `origin/master`
`5d6fc74c044249b65537ae0afb37096899252b67`. No fetch, push, release, or
remote PR mutation was performed.

Of **57** local branches, **53** are ancestors of this master. The four
divergent refs are:

| Branch | Local disposition |
| --- | --- |
| `codex/fix-capability-fixture-receipts` | PR #24 head `484bf545`; three unique commits remain unintegrated: `eb24563c`, `98892ee5`, `484bf545`. The preprocessing project-label change from `da658116` is already present in `1c2fad97`; the personal-path fixture change from `08fa2c11` is covered by `7438f3e8`. Exact-head CI is still running. |
| `archived/codex/pr10-preserve-history-fde90376` | Preserved historical snapshot; desktop changes are superseded. |
| `archived/codex/pr9-v4-completion` | Preserved historical snapshot; not a current integration candidate. |
| `archived/codex/preserve-original-history-20261201` | Preserved original-history snapshot; not a current integration candidate. |

Seven of eight local remote-tracking refs are ancestors of `master`; the only
divergent remote ref is `origin/codex/adaptive-local-ai-hub`, the same PR #24
head. All other local branches and remote-tracking refs are represented in
master history.

| PR | Current upstream state | Exact head | Local master | Exact-head checks observed |
| --- | --- | --- | --- | --- |
| #20 | Merged | `8abe0dc6` | Integrated | Historical checks only. |
| #23 | Merged | `db41cb69` | Integrated | Historical checks only. |
| #24 | Open draft | `484bf545` | Not an ancestor. Its desktop label behavior is already present locally; three unique commits listed above remain. | CI `47426628146`: **29/30 jobs succeeded**, Windows/Python 3.14 full integration is active. Native desktop `47426627981` and Documentation `47426628077` passed. |
| #25 | Open draft | `8c2d6a20` | Integrated; its head is an ancestor. | CI `47244456776` failed in Windows/Python 3.11 and 3.14 full integration. Native desktop and Documentation passed. |
| #26 | Open draft | `b2668fac` | Integrated; its head is an ancestor. | CI `47319231683` failed in Windows/Python 3.11 and 3.14 and Ubuntu/Python 3.14 full integration. Native desktop and Documentation passed. |

The focused `project_display_name_uses_last_path_component` test passes on
`7438f3e8` (**1 passed**); Rust formatting and `git diff --check` pass. The
full desktop suite passed **662 tests, 1 ignored** on `a32502f9`, before the
fixture-only commit. PR #25 and #26 exact-head failures remain unverified on
the combined local master as full Python suites.

The shared Hub remains frozen. Installed Windows journeys, real project data,
physical GPU/model/Laya behavior and cross-platform native interaction remain
unverified; source and headless tests do not close those acceptance items.

### Capability task label localization follow-up (2026-12-04)

Commit `4d595486` adds English and Czech labels for all 17 known
execution-capability task IDs. Unknown future IDs use a localized generic
label; the exact source ID remains available in the hover detail. Follow-up
`f29fc085` applies the mapping to the second capability-card renderer. The
render regression failed on the old `Classify` label, then passed after the
change. The full desktop Rust suite passed **662 tests, 1 ignored**; Clippy
(`-D warnings`), formatting and `git diff --check` passed. Native GUI,
screen-reader and live manifest behavior were not exercised.

### Local master desktop checkpoint (2026-12-05)

Exact local candidate: `master` at `4c11104cc5f8eb7e967ba4af60eb18546996dc69`.
The working tree was clean. `master` was 87 commits ahead and 6 behind
`origin/master`; this checkpoint did not sync or integrate remote changes.

- `cargo test --manifest-path desktop/Cargo.toml --locked --offline -- --test-threads=2` — **666 passed, 1 ignored**.
- `cargo fmt --manifest-path desktop/Cargo.toml -- --check` — passed.
- `python tools/check_desktop_cutover.py` — passed.
- `cargo clippy --manifest-path desktop/Cargo.toml --locked --offline --all-targets -- -D warnings` — passed.
- `cargo build --manifest-path desktop/Cargo.toml --locked --offline` — passed.
- Local debug binary: `desktop/target/debug/local-ai-hub-desktop.exe`, 43,583,488 bytes, SHA-256 `D62D41CF879E2350DD83D18E4479063478B84CBBF1AA9F908F55082EBCACA9E0`.

The open-PR rows above are prior recorded CI observations, not a refreshed
upstream inventory for this candidate. No live Hub, user data, GPU/model/Laya,
installed-binary, native GUI or screen-reader journey was verified here. The
local desktop binary was built but not launched; isolated GUI launch awaits
action-time user confirmation.

## Current upstream and branch checkpoint (2026-12-06)

The source checkpoint inspected for this update is
`0ff5edf4c1827a54f5bf45f76d3738d39eb0bcc6`; local and remote `master` were
clean and matched there. GitHub had no open PRs. The desktop tray/install
checkpoint `436d8068` is in master. Commit `0b41211d` preserves native path
separators in Home previews and corrects the Czech entry-count label. Commit
`24c2163d` makes Linux autostart cleanup fail closed when `XDG_CONFIG_HOME` is
relative; `0ff5edf4` skips malformed macOS login items with non-string command
paths instead of raising during update or uninstall. `71b90a85` adds an
unrun regression for preserving such malformed plist entries.

Current remote refs `codex/adaptive-local-ai-hub`,
`codex/desktop-native-navigation-guidance`,
`codex/local-master-polish-integration`, `codex/pr9-v4-snapshot`, and
`codex/response-budget-output` have no commits ahead of master.
`codex/response-budget-profile-tests` is three commits ahead by ancestry, but its
three changed test files are byte-identical to master:
`tests/test_daemon_lifecycle_hardening.py`,
`tests/test_mcp_response_budget.py`, and
`tests/test_t12_llama_model_inventory.py`.

The local-only `codex/desktop-history-fed5-bench` branch has three commits; its
synthetic benchmark and recorded measurements are already in master. The
response-budget and dispatcher fixture branches also have no distinct touched
file content. `codex/master-bounded-deadline-coldstart` has source and test
content already present except for one test-only platform change: it patches
`popen_managed` unconditionally while the current client uses that launcher on
Windows and `subprocess.Popen` elsewhere. That hunk was not copied. Archived
snapshot branches remain preserved and are not merge candidates because their
trees discard substantial current implementation.

The response-budget projection fix is in commits `72ecef0c` and `5da637ee`:
normal profiles, explicit token caps and `extra_fields` no longer expose the
top-level accounting object; only an explicitly selected debug profile with
diagnostics enabled can expose it. Retry fields remain available for actual
truncation or rejection, and nested user data is left intact. Its regression
behavior remains unverified because tests were skipped as requested.
The Codex MCP process-count fix is source-backed in commits `032830a5`,
`aad2d80a`, and `05d97f4a`: setup selects the shared loopback Streamable HTTP
route only after a successful handshake; failed setup probes retain stdio.
If the listener later fails to bind, the supervisor logs the failure and keeps
running; it does not rewrite an already configured HTTP client to stdio.
Existing stdio-configured clients remain unaffected. The repo and packaged
config defaults are synchronized. Focused local tests passed: 69
supervisor/Windows setup tests
and 3 HTTP lifecycle/config tests; `05d97f4a` only mirrors the default config
file. The local release check still reports forbidden `.serena/` and `state/`
directories in this checkout, while those default files compare byte-for-byte.
No live Hub, install, or Codex session was touched, so process-count reduction
remains **NOT VERIFIED**.

An earlier 14-worktree inventory found four protected dirty worktrees outside
master: the adaptive checkout (plan JSON, `preprocess_cards.py`, and task
record), `completion-ci-fix` (`.pytest-tmp/`), `pr21-budget-lineage` (task
record), and `runtime-pr18-integration` (`.tmp-test-profile/`, `.tmp-test/`).
That inventory left them untouched; the latest status is recorded below.
No tests, builds, formatters or hosted CI were run for commits `0b41211d`,
`0ff5edf4` or `71b90a85` at the user's request. The Linux uninstall and
malformed macOS plist paths have not been exercised. Live Hub and runtime
acceptance, the
reported 8.7-second history workload, installed desktop, GPU/model/Laya,
packaging, signing, cross-platform tests, and exact-candidate CI remain
unverified.

## Latest continuation checkpoint (2026-12-06)

Immediately before this documentation update, clean local `master` and
`origin/master` both pointed to `581519eb60609d72b0c0492af27f0a2c56092888`;
`git ls-remote` confirmed that source baseline. GitHub PR search returned no
open PRs. Remote heads at that checkpoint
are `codex/adaptive-local-ai-hub` (`484bf545`),
`codex/desktop-native-navigation-guidance` (`8c2d6a20`),
`codex/local-master-polish-integration` (`26e02a07`),
`codex/pr9-v4-snapshot` (`07c626fa`), `codex/response-budget-output`
(`b2668fac`), `codex/response-budget-profile-tests` (`2fcf4568`), and
`master`.

Commit `581519eb` updates Codex plugin setup: when a fresh HTTP probe is
unavailable, setup preserves the exact existing setup-owned loopback HTTP
route only when its ownership marker and URL validate. Otherwise setup keeps
an invalid or unowned manifest untouched and returns failure; it does not
silently replace that manifest. Regression source was added; tests were not
run for this checkpoint.

Four non-master worktrees remain dirty and untouched: the adaptive checkout
has a plan edit, `src/local_ai_hub/preprocess_cards.py`, and an untracked task
record; `completion-ci-fix` has `.pytest-tmp/`; `pr21-budget-lineage` has an
untracked task record; `runtime-pr18-integration` has `.tmp-test-profile/`
and `.tmp-test/`. The synthetic history benchmark and its documented timing
remain in master, but neither establishes the live 8.7-second workload.
The release-source privacy scan's previous failure had personal path literals
in this report and the Home path-preview fixture. Both now use a non-personal
label/path; the check itself was not run.
Shared Hub/runtime, installed desktop, GPU/model/Laya, and platform acceptance
remain unverified. No tests, builds, formatter, or hosted CI ran for this
checkpoint, as requested.

## Master integration audit (2026-12-06)

Exact reviewed source: `f73cce872f1df8fd76a7248d22f09066590a82f7`. Local
`master`, `origin/master`, and remote `master` matched; worktree was clean.
GitHub had no open PRs. PRs #16–26 and #28 are merged, including PR #20
(`Restore dashboard coverage and polish native desktop workflows`). PR #27 is
closed without a merge; its three test-only files are byte-identical to
master, so it has no outstanding content to cherry-pick.

Remote `codex/*` branches have no unique content except
`codex/response-budget-profile-tests`, whose three-commit ancestry is ahead but
whose changed test files are byte-identical to master. The local repository
has 44 `codex/*` refs; 39 have no commits ahead. The five ancestry-ahead refs
were reviewed. Four contain only content already represented in master:
history benchmark code and measurements, response-budget coverage, and recovery
fixtures. The remaining `codex/master-bounded-deadline-coldstart` is a stale
tree 180 commits behind master; its only distinct relevant hunk unconditionally mocks
`popen_managed`, which is incorrect on POSIX. Master retains the platform-aware
mock; its Windows timeout test passed locally.

Local checks after the preceding source commits: the setup-route regression
passed **1 test** at `581519eb`; the new HTTP-disabled route regression from
`b431ec7` was not run. The release-source privacy guard passed **1 test** and
the Windows timeout ownership regression passed **1 test** on the current
source, as reported by the integration owner. Desktop `cargo fmt --check` and
`cargo check --tests --locked` passed at `581519eb`; test binaries were not
linked because `link.exe` is unavailable. Exact-head Documentation workflow
`47708527233` passed. CI workflow `47708527390` was cancelled with no jobs.

This checkpoint does not verify interactive native GUI journeys, live Hub/MCP,
the 8.7-second history workload, GPU/model/Laya behavior, or installed-product
acceptance; the shared runtime remains frozen.

## Master integration audit follow-up (2026-12-07)

At audit start, local `master` was `a1d503ce31b5f26607356a512bcdf5150341b5b9`, matching `origin/master` and the live remote. Since `af7ca3d`, master contains `9211bd9` (API coverage docs), `2726ee4` (candidate package smoke docs), `92fbe08` (history-only response-budget fixture merge), and `a1d503c` (consolidated branch checkpoint). The `92fbe08` tree exactly matches its first parent; its second parent is `2fcf4568`. The pre-existing working-tree API coverage files exactly matched `9211bd9` and are clean.

GitHub has no open PRs. PRs #16–26 and #28 are merged; #27 is closed without merge. Current remote `codex/*` branches, relative to master by ancestry (`ahead/behind`): `codex/adaptive-local-ai-hub` `484bf545` (0/206), `codex/local-master-polish-integration` `26e02a07` (0/61), `codex/pr9-v4-snapshot` `07c626fa` (0/1718), and `codex/response-budget-output` `b2668fac` (0/230). Remote refs `desktop-native-navigation-guidance` and `response-budget-profile-tests` were deleted; both former heads `8c2d6a20` and `2fcf4568` are ancestors of master. The `92fbe08` merge retains PR27's fixture history without changing the tree.

Local refs still ahead of master (head; ahead/behind): `archived/codex/pr10-preserve-history-fde90376` `fde90376` (48/1452), `archived/codex/pr9-v4-completion` `7cdbcf46` (27/1680), `archived/codex/preserve-original-history-20261201` `7a12f2e9` (75/921), `codex/desktop-history-fed5-bench` `bb2744e6` (3/563), and `codex/master-bounded-deadline-coldstart` `c430e5d0` (2/205). The `fix-capability-fixture-receipts`, `fix-pr27-dispatcher-thread`, and `response-budget-profile-tests` local refs now have no commits ahead; the relevant response-budget head is an ancestor through `92fbe08`. The history-benchmark branch's synthetic frame test and measurement are present in current source/docs. PR #10 is closed without merge, but its head `973d501e` is an ancestor of master; PR #12 and PR #20 are merged, and PR #20's head `8abe0dc` is also an ancestor. Separate archived commit `14d5e12` is not an ancestor of those heads. Path-level comparison found all 13 desktop files it changed still present; only three of its 217 paths are absent: retired `dashboard_updates.py` and its two tests. The replacement `desktop_updates.py` and its test are present in master. WIP snapshot `ae16ad0` changed 88 paths; it has no desktop-path omissions and only an absent obsolete `test_opencode_workspace.py`. These archived refs are hundreds to thousands of commits behind; do not merge them wholesale. This path-level audit does not claim per-hunk equivalence. All other local branch refs have zero commits ahead by ancestry.

At this checkpoint, `cargo fmt --manifest-path desktop/Cargo.toml -- --check`, `cargo check --tests --locked --manifest-path desktop/Cargo.toml`, and `git diff --check` pass. Local commit `48c7afabdb5cd19bc299d21793289665f156b4fb` adds Settings EN/CZ labels and scheduler-reservation status to the tray; the tray identifies reservation as scheduler state, not GPU usage. `tests/test_desktop_control.py` passes **431 tests**. The full isolated `tests/test_desktop_smoke.py` suite passes **34 tests**, covering startup failures, actual Projects adapter refresh observation, F5-triggered refresh receipts, minimizing, and foreground verification without the user's Hub or data. Rust test targets type-check, but the focused Settings test cannot link because Windows `link.exe` is absent. The package smoke recorded by `2726ee4` used source revision `9211bd9`, so it excludes these desktop changes. At audit time, the local commit remained unpublished while remote master `a1d503c` had CI run `47721506753` pending. A later read-only check observed remote master at `48c7afab`, the same source commit; its Documentation run `47723056705` passed and CI `47723056851` is pending. This turn performed no remote write; subsequent local documentation and Worktrees localization commits remain unpushed. Commit `63d18693` translates the Worktrees action buttons and confirmation title, preserving their operation keys. Targeted `rustfmt --check` and `cargo check --tests --locked` pass; the new assertion type-checks, but the Rust test binary remains unrun because Windows `link.exe` is absent. Interactive native GUI, shared Hub/MCP, GPU/model/Laya, and installed-product acceptance remain unverified.

## Live consolidation refresh (2026-12-07)

An earlier recheck found local and remote `master` at `c8deabc45c6a8a62b28112d1be34a407a7715fbe`; its CI `47724384340` was cancelled without jobs. A later external update advanced remote `master` to `178f4af6cb7d32e371668251dccccef26357dcd0`; local `master` is now `d000175778b811da7588a5c74379e3e69bc78569`, one documentation commit ahead. This turn performed no remote write. On exact remote HEAD, Documentation `47725783042` passed and CI `47725783044` is pending. GitHub reports no open PRs. Live `ls-remote` lists four `codex/*` refs beyond master: `codex/adaptive-local-ai-hub` (`484bf545`), `codex/local-master-polish-integration` (`26e02a07`), `codex/pr9-v4-snapshot` (`07c626fa`), and `codex/response-budget-output` (`b2668fac`); each head is an ancestor of current master. The two ancestry-unmerged commits on `codex/master-bounded-deadline-coldstart` are patch-equivalent to current master (`309e0964` and `c430e5d0`). On `codex/desktop-history-fed5-bench`, the synthetic history-frame test is text-identical in current source and its recorded timing values are present in this document, although its commits are not ancestry-merged. Archived preservation refs still contain unique, divergent snapshot patches; whole-commit reverse checks fail on removed binaries and changed later source. No whole-branch merge is justified by path presence alone; any remaining relevant hunks require targeted reconciliation.
The archived native-parity snapshot `14d5e12` changed 13 desktop paths and observability snapshot `607f7403` changed 11; all those paths exist in current master and each has subsequent master commits. This demonstrates later evolution, not per-hunk semantic equivalence. Snapshot `ae16ad0` changes no desktop paths. A read-only `python tools/surface_inventory.py --check` on this working tree reports 680 rows and matching coverage markdown, but `artifact_matches=false` for `docs/API_COVERAGE.json`; the current source tree has unrelated dirty files, so I left the generated artifact untouched pending owner reconciliation.

## Current checkpoint — 2026-12-07

The earlier WIP measurement below used local `master` at `c52b2650fee0636a0fe2c5fddaad08d48bc815f0` and had uncommitted work; that status is historical. The live rerun below used source and registered project at current `master` `b4d6ea50d2edd0d9efbfb661197e6ded6f19bb5a`. PR and CI state were not refreshed for this checkpoint.

On 2026-12-07, the ignored `measure_live_run_history_in_desktop_frames` probe ran on Windows against the live Local AI Hub 8.2.1 and the registered master project: 11 rows, 1,315 ms launch-to-prefetch, 1,238 ms first display, 3 ms cached display, 70.3247 ms maximum render frame while waiting, 296.875 ms test-process CPU time, 21,233,664-byte sampled peak RSS, one background inventory request, and zero first-navigation or warm-navigation requests. This used a working tree at master `c52b2650` with `desktop/src/inventory_prefetch.rs` blob `45427ffb732ae7d6ad9243e2491c42c9da2f78f0`; the tracked file at HEAD is `e79fd00ad70ab23a5be1e90f514d97c3882a414f`. Treat the result as WIP evidence, not a commit-bound receipt. It does not reproduce the reported 8.7-second workload or establish a controlled speedup.

## Live history benchmark rerun (2026-12-07)

Reran the ignored `measure_live_run_history_in_desktop_frames` probe three times on Windows against Local AI Hub 8.2.1 and the registered master project. Source and registered project were both at master `b4d6ea50d2edd0d9efbfb661197e6ded6f19bb5a`; each run returned 12 rows and issued one background inventory request with zero first-navigation or warm-navigation requests. Launch-to-prefetch times were 891, 838 and 3,542 ms; first-display times were 786, 738 and 3,447 ms; cached-display times were 5, 6 and 5 ms. Median launch-to-prefetch was 891 ms and median first display was 786 ms. Sampled peak RSS was 20,877,312–21,049,344 bytes, process CPU during prefetch/first display was 203.125–812.5 ms, and maximum render-frame duration was 87.9808–102.4412 ms.

These runs do not reproduce the user-reported 8.7-second workload. The third sample was materially slower than the first two, so this does not establish a controlled speedup or that the reported delay is resolved. The probe exercises egui frames and the live Hub through a test binary; it does not verify the installed desktop application or a real GUI navigation session.

## RAG search trace follow-up (2026-12-13)

The Knowledge search trace now distinguishes an unavailable query-vector identity from a document-vector identity mismatch. Missing identity explains that semantic lookup was skipped; a mismatch explains that the selected project's index must be reindexed. Both messages are localized in English and Czech and avoid exposing internal fallback enum values. The RAG search remains a trace detail; Knowledge query still serves declaration search, and reindex remains under the selected project's Indexing controls.

The focused Rust render test `rag_search_trace_separates_query_embedding_qualification_from_index_state` passed (1/1) for narrow and wide layouts and both locales. The targeted Python RAG cohort passed (85, 1 skipped because Windows symlink creation was unavailable). The debug candidate built successfully. Two isolated Windows smoke attempts launched it but could not verify foreground focus (`SetForegroundWindow=False` with another foreground HWND each time), so the current candidate's UI was not visually inspected. The reported Scan2CAD runtime results (three lexical results in both `en` and `cs`, with `embedding_qualification_unavailable` and no computed embedding runtime) were supplied by an independent live check; this change does not claim that live inference was exercised against that installation. No live index was changed or reindexed.

## Overview source completeness follow-up (2026-12-13)

The current-work preview shows its empty state only when both enabled sources report complete zero counts. With one source missing, disabled, degraded or incomplete, it names that source and avoids claiming that there is no work; known positive counts remain visible even when rows are absent. The focused render test `overview_requires_both_sources_to_report_zero_before_showing_empty_work` passed (1/1), covering API-zero/scheduler-missing, scheduler-zero/API-missing, positive API-only and scheduler-only states, plus Czech labels at 800 px. This is headless render evidence, not visual inspection of the populated desktop window.

## Requests and Activity follow-up (2026-12-13)

Endpoint analytics applies the selected scope before ranking latency and traffic rows. The `failing` scope uses the current `issues` list, so unrelated high-traffic endpoints do not appear in the failing ranking. The focused UI render test `endpoint_benchmarks_apply_failing_scope_before_ranking` passed (1/1) with five unrelated busy rows and a currently failing row.

Activity keeps its `before` cursor separate from the live `after` cursor. A server page is considered exhausted only when it is empty or its reported oldest sequence reaches the page minimum; repeated pages and no backward progress are reported separately. If the local byte cap discards a valid older page, the UI reports that local limit rather than claiming server history ended. The focused 3 MB fixture test `activity_paging_reports_when_local_byte_limit_discards_older_page` passed (1/1). These checks validate state and rendered messaging; neither proves visual interaction in the current desktop window.

## Request history toolbar consolidation (current source change)

Request history places page search before **More filters** and **Sort & page**. Raw view keeps its generic filter. In the Czech 800 × 600 layout the first row moved from y=351 to y=311 (accept04/18 and accept05/49). Ctrl+F and restored search were exercised in accept05/29–36.

## Reasoning inference truncation follow-up (2026-12-13)

`/api/reason` uses the ordinary `delegate:reasoning` route with a default 4096-token output budget. When a provider cleanly completes but reports `done_reason=length`, generation now tries the next already-eligible fallback candidate. Explicit model override, sharing, capability and task-scope gates still choose candidates; the retry is refused for unknown outcomes, uncertain cleanup, in-progress, cancellation, preemption, or partial responses. If no eligible candidate remains, truncation remains a 422 failure and is never promoted to success. The focused recovery tests passed (5/5), covering successful candidate fallback, an `outcome_unknown` stop, fallback exhaustion and explicit-override preservation. This is synthetic unit evidence; the supplied live `/api/reason` 422 (`model_output_truncated`) request was not replayed, and installed-runtime behavior remains unverified.

## Inference caller-route attribution follow-up (2026-12-13)

Provider token usage now joins inference events to exactly one same-request HTTP event only for canonical request IDs and allowlisted, already-sanitized routes. Unknown, redacted and ambiguous routes remain distinct; request IDs and raw paths are not returned. The desktop Provider token usage row displays the caller route or a localized explanation when unavailable; redacted `<path>` actions are humanized. Python telemetry tests passed (2/2); the focused egui render test `telemetry_breakdowns_expose_metrics_and_unavailable_states` passed (1/1) in English and Czech. Tests use synthetic IDs/routes; the supplied live request was not replayed. The installed UI and runtime remain unverified.

## Desktop overview freshness, maintenance results and Czech action catalog (2026-12-24)

- Overview (`71eabeef`): cached or stale empty-work counts describe the last observation, not current idleness; the cached age is the age at retrieval. Fresh zero and missing counts remain distinct.
- Activity (`08ff1ce3`): database maintenance now exposes the per-database success/unknown/failure, before/after and verified freed bytes, with a bounded table or narrow stacked rows. The command response and individual maintenance results remain distinct.
- Commands (`77f7b71f`, test fixture import `f6757fdc`): all 48 action labels, 37 input labels and 14 non-brand choices are available in Czech. Search matches the user-facing Czech label as well as the unchanged canonical ID; command and input dispatch values remain unchanged.

The optimized release targeted run on 2026-12-24 passed **6/6 tests**, covering both Overview freshness cases, all three database maintenance result fixtures and the Czech action-catalog fixture. The command used the existing target with `--release --locked --offline -j 1`. Test compilation and execution took 414.79 s (actual test execution 0.01 s); the subsequent release binary build completed in 246.34 s, exit 0, with one preexisting unused-function warning for `reprice_savings`. The exact desktop tree `c2acaf3a0e425b4eb362bd307391d4a012b7bd37` remained unchanged from source `f6757fdc` through successor `3745f2e9`. The built `desktop/target/release/local-ai-hub-desktop.exe` is 19,670,016 bytes, SHA-256 `9a036835948199c843165a24e6299a2c4d3fe030341f60f436d3e601050591cc`. This is a local release candidate and focused automated test evidence, not installed or visual acceptance. No maintenance operation was dispatched, no database was modified, and the candidate was not launched or installed in this proof.

## All-project task inventory follow-up (2026-12-24)

Historical `02e052d6` listed Agent OS tasks across projects. Current task APIs require explicit authorized repository roots; neither rootless task queries nor mutations should be restored. Source commit `b65b6169` adds a read-only Tasks view when All projects is selected, using the existing Projects inventory and serial bounded `task_page` requests for each available registered root. Search/status filters are applied by the server, each root retains its own cursor and exact task IDs, and the UI has progress, stop-after-current-read, per-project pagination/retry and a scoped Tasks destination. Excluded/missing/metadata-only roots, incomplete pages, read failures and unreported counts remain distinct. The batch displays at most 64 available roots and retains at most 250 tasks per root, with explicit notices and a direct project view for the remainder.

Two extracted pure-state Rust fixtures passed with synthetic inventory/pages (including same ID across two roots, foreign/duplicate identity, incomplete/failed pages, unknown counts, continuation, filters, cancellation and old-scope rejection); the new module also type-checked against the cached egui and serde_json libraries using a synthetic Desktop host, and all four edited files parsed. This is source-level evidence only, not a Cargo acceptance run or an installed/visual result. Next acceptance: build in the dedicated native slot; open Tasks with All projects and two registered disposable fixtures, verify progress, cancellation and per-root continuation in English and Czech at narrow/wide sizes, then open the exact scoped project. Do not exercise mutations or rootless task queries.

The optimized integrated `cargo check --release --tests --locked --offline -j 1` completed exit 0 in 82.43 s. A separate single `cargo build --release --locked --offline -j 1` completed exit 0 in 189.21 s using the same dependency cache (one existing unused-function warning). Desktop tree `7a4358852bf040dc7eb35de2884df5ed8bd4f84a` remained unchanged; the resulting `desktop/target/release/local-ai-hub-desktop.exe` is 19,787,264 bytes, SHA-256 `b0e00ce4472c8935780386e2699225c2e12a6158c1aa725f68ad40acd4842972`. Integrated tests were type-checked, not rerun as an optimized test binary. The actual release candidate is built, but this build proof did not launch or install it.

Separate isolated acceptance on Windows subsequently passed the real Global Tasks bridge fixture: two disposable registered roots named Shared, 26 and 1 planned tasks, three explicit-root reads only (alpha offset 0: 25 rows and next offset 25; alpha offset 25: one distinct remaining row; beta offset 0: one row and no continuation). Root and task identities were verified, with reported totals 26/1; both the disposable Hub and fixture process were stopped. The same release EXE also passed the existing isolated online native smoke (exit 0): the owned window appeared in 0.245 s, adapter readiness in 0.593 s, foreground focus and F5-to-Overview refresh were confirmed, Win32 minimization was verified, and the isolated Hub stayed ready after the owned desktop exited. These are distinct real bridge and native startup/refresh/minimize proofs, not a joined visual Global Tasks interaction test. No production task data was modified; no screenshot or installation was performed in this acceptance. Pending: native All-project Tasks visible load, status/query filters, cancellation, continuation, narrow Czech/English and exact scoped navigation.

## Architecture connection evidence contract (2026-12-24)

Backend source `fc50ed8f` now reports the bounded observations from `/api/cross_project_graph` using a single SQLite read transaction across explicit authorized roots. Each root reports its observed index metadata, exact returned count and truncation separately for up to 500 dependency names, 200 route literals and 20 entrypoint values, and safe read-error stages. The additive coverage receipt distinguishes read completeness from prior index metadata and leaves `source_current` unknown. Existing nodes and shared name/literal edges remain compatible; a real stored path exemplar per positive shared label and root is supplied, without fabricated line, version or directional dependency claims. Four scoped synthetic graph checks passed, including a WAL writer between root reads whose change was visible only in the next snapshot. No live graph, restart, source deployment or desktop graph view was exercised.

Next desktop slice: select explicit available registered project roots, one allowlisted background graph request, undirected connection map plus a searchable shared-name/route-literal evidence table and per-root coverage. Do not treat coincident names as a verified dependency or absence of returned evidence as absence of connections; the graph reads existing indexed observations, not a source scan.

Native source follow-up adds Projects → Architecture connections in English and Czech. It reads registered roots first and requires an explicit 2–12-root selection, rejects unavailable/metadata-only roots with a visible reason, and sends one background bounded read through the existing authenticated adapter. The returned root set, optional coverage roots and edge/evidence scope must match the request. The view shows an undirected positive-observation diagram, numbered project identities, index metadata, read state, returned counts/caps/errors, and expandable filterable shared name/literal path examples. Legacy results without coverage remain unknown; no graph is inferred from absent data. Navigation discards stale results, and no new public API or mutation is introduced. Two focused Python adapter tests passed; the Rust source parsed with rustfmt. The existing native release remains untouched; integrated Rust check, build and actual visible workflow remain pending in the next approved native resource slot.

Actual parser regression found that the historical graph query grouped route `value` (HTTP method) rather than `name` (literal route path); two different GET paths incorrectly appeared connected. Corrected within the same bounded read snapshot: modern names are literal paths, only clean slash-prefixed blank-name legacy values may supply a path, dropped invalid rows and retained legacy-path labels are reported, and a deterministic real path exemplar optionally includes its actual method. Shared literal paths are not certified identical HTTP operations. Older backends without the explicit `literal_path_only` receipt leave route counts unknown and route links hidden in the native UI. Also corrected index update age from the actual numeric epoch, with unknown for missing/invalid values. Eight focused Python checks passed, including actual parser/index distinct GET paths (no link), shared literal GET/POST (positive link with exact per-root exemplar methods), a duplicate route in another file, and invalid legacy rows. Rust source parses; revised integrated Rust check, build, isolated bridge and visible page acceptance still pending.

Real isolated ordinary-wire acceptance caught one remaining boundary issue: the generic diagnostics projector intentionally strips `index_state` when diagnostics are disabled. The graph now also emits the explicit public `recorded_index_state` coverage status; the older direct/full key and default projection policy remain untouched. Native reads the public key first, with the older direct/full key as compatibility fallback. The focused eight checks passed, including twice-projected ordinary response preservation. The actual disposable same-name two-root parser → authenticated HTTP → desktop adapter fixture then passed: one shared package, one shared route path (GET versus POST), four exact stored path/method examples, both public index states recorded, full recorded snapshot read/observation coverage and source-current unknown. Exactly one explicit two-root GET; isolated Hub stopped. No real project data or native app launch. Revised integrated Rust check/release smoke still pending.
