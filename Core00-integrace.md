# Core00 integrace

Praktické výsledky a omezení jsou v [ověření funkcí](docs/PRACTICAL_FUNCTION_VERIFICATION.md).

- Výběr testů nyní vyřazuje Python pomocné moduly bez statických testů. SQLite údržba má oddělený interval úklidu chybějících projektů. Cílené ověření prošlo 80 testy.
- Testovací fixture pro vyřazování indexu již nespouští souběžné pracovní smyčky. Živé indexy nebyly měněny.
- Bounded-work požadavek byl přijat, plánovač selhal. Opraven duplicitní prefix chyby v aktuálním zdroji. Cílené testy plánování a oprávnění prošly 56/56. Úspěšný živý edit zůstává neověřený.
- Mistral95 IQ2: offline plán ověřil 27 případů. GPU inference, scheduler a kvalita zůstávají neověřené. Qwen3.5 4B Q4 není v instalovaném katalogu.
- MCP stránkování nyní zachovává souhrny při zkracování detailů. Projektové a MCP kontrakty prošly 59 testy v podporovaném prostředí.
- Magnitude má zdrojové napojení opt-in provideru na scheduler a izolované testy listeneru. Cílené sady prošly 51 a 147 testy. Skutečná GPU inference a ověření nasazeného runtime zůstávají otevřené. Aktuální volná VRAM nestačila původnímu benchmarkovému limitu. Bez restartu služeb, instalace nebo stažení modelů.
