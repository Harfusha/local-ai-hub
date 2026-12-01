# Verified Execution Engine: zbývající práce

<!-- historical-document -->

> Historical record: the findings, task states and measurements below apply to
> their recorded dates/revisions. They are not current setup instructions or
> acceptance of a later checkout. Use the [current documentation index](README.md)
> and the supported planner interface for present work.


Stav k 2026-11-30. Původní zadání je v příloze úkolu `d0deaef4-7225-4310-97dc-9ccae54a26dd/Pasted text.txt`; směrodatný pracovní plán je `plan_vee_completion`. Tento dokument je předání, nikoliv náhrada plánu nebo důkaz dokončení. Podrobné otevřené položky a předchozí výsledky jsou v `docs/VERIFIED_EXECUTION.md` (Remaining acceptance work) a `docs/DESKTOP_PARITY.md` (Remaining acceptance gates).

## Integrace

- Kandidát `feat/verified-execution-engine` obsahuje WIP snapshot `51bac3f2` a další dřívější commity. Připravit review celého rozdílu, včetně zachovaných testovacích fixture CASE098 a jednorázových migrací.
- Lokální `master` byl při předání `98bbcae7`, 59 commitů před `origin/master`, se 60 změněnými tracked soubory a dvěma untracked adresáři. Tyto nezávislé změny zachovat a před integrací koordinovat jejich vlastníky. Zkontrolovat aktuální stav znovu.
- Tracked změny masteru byly následně zachovány v lokálním WIP commitu `263198a8`. Push `master` server odmítl GH001: historie obsahuje `tools/winappcli-package/WinApp.DevTools.Native.pdb` (107,18 MB), `tools/winappcli-package/winapp.pdb` (240,46 MB) a `tools/winappcli/winappcli-v0.8.0-x64.zip` (122,06 MB), nad limitem GitHubu 100 MB. Vyřešit distribuci těchto artefaktů a historii dotčených commitů s ohledem na ostatní větve; žádný force push ani přepis historie nebyl proveden. Lokální neversionovaná data Agent OS a runtime konfigurace zůstala zachována lokálně.
- Zkušební merge `master` do kandidáta měl 76 konfliktních cest, včetně Agent OS, MCP, migrací, plánů, testů a odstranění starého dashboardu. Pokus byl zrušen `git merge --abort`; žádný konflikt nebyl vyřešen. Znovu sloučit, každý konflikt posoudit a zachovat relevantní práci obou stran. Odstranění legacy dashboardu nesmí obnovit starý runtime.
- Untracked `.codex/hooks.json` v kandidátním checkoutu obsahuje absolutní místní cesty a není součástí commitu. Pro reálné host ověření nainstalovat nebo nakonfigurovat hook pro skutečný checkout; tento soubor nepublikovat jako přenosnou konfiguraci.
- Po integraci ověřit cílené kontroly na výsledné revizi `master`, zachovat změny obou checkoutů, aktualizovat PR #12 a provést požadovaný review a merge. Současný kandidát není release-ready.

## Funkce a akceptace

- Dokončit a ověřit sémantické závislosti a širší vyhledávání vztahů: dnešní statické a lexikální kandidáty nejsou důkaz úplného grafu. Zajistit platné pokrytí i bezpečný fallback při neúplných nebo zastaralých datech.
- Dokončit reprezentativní seeded-defect hodnocení nezávislého kritika na aktuálním kódu a aktuálním kontraktu. Změřit precision, recall, chybná hlášení, čas a tokeny vůči baseline. Historický výsledek neprokazuje současnou kvalitu. Inference pouze po potvrzené bezpečné GPU admission Hubem a ověřené identitě modelu.
- Ověřit skutečnou relaci Codex s online Hubem a jednoznačně navázaným VEE taskem: Stop doručí pokračování jednou, opakovaný Stop nezacyklí a nejistý Hub umožní ukončení. Uchovat autentický výstup a identitu relace/tasku. Mock testy tento požadavek nenahrazují.
- Dokončit živé desktopové ověření Work Center včetně autorizace, vazby relace/tasku, steeringu, replay a odmítnutí zastaralé revize. Dokončit relevantní native workflow parity, formuláře, chyby, stránkování, konfiguraci, lifecycle a přístupnost podle `docs/DESKTOP_PARITY.md`; ověřit podporované platformy a balíčky.
- Dokončit celorepozitářový audit zákazu legacy, dual-read/write a aliasů. Výjimka je izolovaná jednorázová migrace při aktualizaci. Ověřit migrace, zálohu, integritu a obnovu na odpovídajícím skutečném stavu; nefalšovat historii ani receipts.
- Provést nezávislé review kompletního zadání, implementace a důkazů; zkontrolovat zbývající TODO, původní plán a každé akceptační kritérium. Položky označené done v plánu nejsou samy o sobě důkazem úplnosti zadání.
- Získat čerstvé CI výsledky pro integrovaného kandidáta na podporovaných platformách a zkontrolovat stav a pravidla PR #12. Staré běhy a výsledky jiné revize nejsou důkaz.

## Ověření a omezení

- Uživatel výslovně zakázal spouštět full suite. Kandidátní `pytest --run-all --no-cache` byl na jeho pokyn ukončen; nemá dokončený JUnit ani platný výsledek. Full suite znovu nespouštět bez změny tohoto pokynu.
- Cílený `tests/test_project_memory_audit_completion.py::test_project_completion_rejects_skipped_memory_without_not_used_reason` prošel na kandidátu s importem z kandidátního `src` (1 passed); fixture používá skutečné receipts projektových příkazů. Neoslabovat trust boundary ani nevytvářet umělé receipts.
- Dosavadní cílené sady a jejich přesné rozsahy jsou v plánu a uvedených dokumentech. Neprokazují aktuální integrovanou revizi. GPU admission byla naposledy neznámá; runtime, živý model a finální CI nejsou doložené.
- Po řešení konfliktů spustit příslušné cílené testy a zkontrolovat skutečné výsledky; nezaměňovat syntetické, mockované nebo historické výsledky za host acceptance.
