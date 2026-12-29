# Core00 integrace

Praktické výsledky a omezení jsou v [ověření funkcí](docs/PRACTICAL_FUNCTION_VERIFICATION.md).

- Výběr testů nyní vyřazuje Python pomocné moduly bez statických testů. SQLite údržba má oddělený interval úklidu chybějících projektů. Cílené ověření prošlo 80 testy.
- Testovací fixture pro vyřazování indexu již nespouští souběžné pracovní smyčky. Živé indexy nebyly měněny.
- Bounded-work požadavek byl přijat, plánovač selhal. Opraven duplicitní prefix chyby v aktuálním zdroji. Cílené testy plánování a oprávnění prošly 56/56. Úspěšný živý edit zůstává neověřený.
- Mistral95 IQ2: offline plán ověřil 27 případů. GPU inference, scheduler a kvalita zůstávají neověřené. Qwen3.5 4B Q4 není v instalovaném katalogu.
- MCP stránkování nyní zachovává souhrny při zkracování detailů. Projektové a MCP kontrakty prošly 59 testy v podporovaném prostředí.
- Magnitude má zdrojové napojení opt-in provideru na scheduler a izolované testy listeneru. Cílené sady prošly 51 a 147 testy. Skutečná GPU inference a ověření nasazeného runtime zůstávají otevřené. Aktuální volná VRAM nestačila původnímu benchmarkovému limitu. Bez restartu služeb, instalace nebo stažení modelů.

## Ověření z 29. prosince 2026

Pracovní strom vychází z `3fe7a82b`. Obsahuje i souběžné úpravy. Výsledky níže platí pro jednotlivé běhy.

- Počty v `session_briefing` vycházejí z celého výběru. Původně se počítala jen první stránka a zrušená práce se označovala jako plánovaná. Kontrola s 52 úkoly reprodukovala výsledek 50. Po opravě prošlo 37 testů, jeden byl přeskočen. Počty na skutečném pracovním stromu odpovídaly tehdejším 184 záznamům. Archivace historických plánů následně mění velikost výběru.
- Skutečný Windows AppContainer přes pojmenovanou rouru načetl stav místního Hubu a dočasného repozitáře. Dva samostatné scénáře se skutečným OpenCode 2.2.5 a řízenými odpověďmi prošly po opravě předávání parametru `wait_for_client` v testu. Živý model nebyl použit.
- `/api/show` u Gemmy vracelo 502, protože se vždy vyžádala podrobná metadata o velikosti 12 MB. Zdrojová oprava respektuje `verbose`. Tři aliasy přes lokální Ollamu vrátily 200. Běžící Hub se nerestartoval.
- Čtvrté a páté kolo auditu má po ověření schvalování, normalizace JSON a souběžného zápisu do deníku uzavřeno po 14 úkolech. V šestém kole prošlo 164 testů generování a regresí. Syntetická kontrola rezervací ani kontrola dat o umístění modelu nenahrazuje měření fyzického GPU.
- Izolovaný prohlížeč Chrome prošel pěti scénáři včetně výběru stránky a přerušení operace. Celá cílená skupina automatizace prošla 90/90. Uživatelský profil a oprávnění instalovaného rozšíření zůstaly nedotčené.

- V `mcp_tools_coord.py` se dříve po stránkování zahazovaly dokončené karty nad osmou pozici. Velikost stránky se nyní omezuje před seskupením. Prošlo 9 testů a zdrojové MCP rozhraní přes místní `RepoPlanWorkspace` přečetlo 184 jedinečných záznamů na 17 stránkách. Tři překrývající se plány jsou archivované. Požadavky převzaly `plan_7022c137eeae` a `plan_git_first_project_intelligence_v4`.
- Po dočasném selhání inventáře následuje jeden další pokus po 30 sekundách. Novější požadavek má přednost před výsledkem starého skenu. Prošlo 28 testů. `rag_workspaces.py` a `preprocess_rag_routes.py` čtou dávky konzistentně v rámci jedné databáze. Regrese se 401 pracovními prostory prošla. Živé indexy vyžadují samostatnou kontrolu.
- `tools/embedding_reset.py` připraví kopie před výměnou. Při pádu procesu zopakujte obnovu s odstavenými databázemi a stejnou zálohou. Obnova zkontroluje identitu souborů a vrátí nedokončené změny. Při rozporu zachovejte zálohu i adresář obnovy. Prošlo 16 testů včetně ukončení podprocesu po první výměně. Výpadek napájení nebyl simulován.
- `trained_models.py` kontroluje váhy i poškozené části neúplné mezipaměti. `laya_candidates.py` vrací aktuální počty i při opětovném použití snímku. Společný běh měl 256 úspěchů a jedno přeskočení kvůli oprávnění Windows. Syntetické příklady nedokládají kvalitu modelu ani jeho běh na GPU.
- Izolované testy ověřily checkpointy OpenCode přes HTTP, pasivní Stop v Codexu, obnovu publikačního deníku Gitu a návrat po chybě migrace aktualizace. Živé relace agentů, instalace a publikace zůstávají otevřené.
- Snímky vyhledávání přes MCP a HTTP zachovávají pořadí výsledků a vážou pokračování na dotaz a rozpočet. Cílený běh 20/20 prošel před posledním zpřesněním účtování podúloh. Samostatný běh managed hledání, Gitu a preprocessingu měl 98 úspěchů a 2 přeskočení pro Windows.
- Vnořené rozpočty účtují podúlohy společně s rodičem a hlídají místní limity včetně rezervací a deadline. Lokální kandidátní kontrola ověřila 381 testů rozpočtů, 35 vyhledávání a 39 obnovy RAG. Deklarovaný rozsah měl SHA-256 `55430f631e2e1a10c45fcb5eca04988e3e4f09256319bc46c8d162520524f253` a během běhu se nezměnil. Doklad je `%USERPROFILE%\AppData\Local\Temp\hub-luna-final-54e601e7-c206-4c9a-9e23-0d91b628d559.json`. Jde o omezený rozsah zdrojů. Nativní UI, instalace a živý provoz zůstávají neověřené.
