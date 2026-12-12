const CATALOG: &[(&str, &str)] = &[
    ("Requests & logs", "Požadavky a protokoly"),
    ("Work & agents", "Práce a agenti"),
    ("Models & resources", "Modely a prostředky"),
    ("Health & recovery", "Stav a obnova"),
    ("Hub unavailable", "Hub není dostupný"),
    ("Preparing status", "Připravuje se stav"),
    ("Status needs a refresh", "Stav je třeba aktualizovat"),
    (
        "Signals need attention",
        "Některé signály vyžadují pozornost",
    ),
    ("Hub responding", "Hub odpovídá"),
    ("Status not verified", "Stav není ověřen"),
    (
        "The latest service check could not reach the Hub.",
        "Poslední kontrola služby se k Hubu nepřipojila.",
    ),
    (
        "The Hub is preparing its first status snapshot.",
        "Hub připravuje první snímek stavu.",
    ),
    (
        "Last reported values are retained; current health is unknown.",
        "Poslední nahlášené hodnoty zůstávají; aktuální stav není znám.",
    ),
    (
        "Review the reported signals below to choose the next step.",
        "Další postup zvolte podle níže uvedených signálů.",
    ),
    (
        "Process liveness is reported. Each source has its own availability.",
        "Je hlášena dostupnost procesu. Každý zdroj má vlastní stav dostupnosti.",
    ),
    (
        "Refresh to request current health and workload evidence.",
        "Obnovením načtete aktuální stav a informace o zátěži.",
    ),
    ("Stale", "Zastaralé"),
    ("Unavailable", "Nedostupné"),
    ("Disabled", "Vypnuto"),
    ("Warming", "Spouští se"),
    ("Unverified", "Neověřeno"),
    ("Cached snapshot", "Uložený snímek"),
    ("Latest snapshot", "Nejnovější snímek"),
    ("Reported total", "Nahlášený součet"),
    ("Last reported:", "Poslední hlášení:"),
    ("No current count", "Aktuální počet není k dispozici"),
    ("No reported count", "Počet nebyl nahlášen"),
    ("Recording is off", "Záznam je vypnutý"),
    ("Snapshot in progress", "Načítá se snímek"),
    ("Telemetry unknown", "Telemetrie není známa"),
    ("Trace capture unknown", "Záznam tras není znám"),
    ("Telemetry disabled", "Telemetrie je vypnutá"),
    ("Minimal telemetry", "Omezená telemetrie"),
    ("Full telemetry", "Úplná telemetrie"),
    ("Telemetry enabled", "Telemetrie je zapnutá"),
    ("Trace capture on", "Záznam tras je zapnutý"),
    ("Trace capture off", "Záznam tras je vypnutý"),
    (
        "No degraded dependencies reported",
        "Nejsou hlášeny žádné zhoršené závislosti",
    ),
    (
        "Dependency checks are warming up",
        "Kontroly závislostí se spouštějí",
    ),
    (
        "Dependency health has not been verified",
        "Stav závislostí nebyl ověřen",
    ),
    ("Last reported signals", "Poslední nahlášené signály"),
    ("Needs attention", "Vyžaduje pozornost"),
    ("Show less", "Zobrazit méně"),
    ("Show all", "Zobrazit vše"),
    (
        "Reported sample · up to 24",
        "Nahlášený vzorek · nejvýše 24",
    ),
    ("Last sample:", "Poslední vzorek:"),
    ("Explore diagnostics", "Procházet diagnostiku"),
    (
        "Search logs, queues, tokens, recovery…",
        "Hledat v protokolech, frontách, tokenech, obnově…",
    ),
    ("Search diagnostics", "Hledat v diagnostice"),
    (
        "matching destinations · all areas",
        "odpovídajících cílů · všechny oblasti",
    ),
    ("Clear search", "Vymazat hledání"),
    (
        "No matching destination. Try logs, requests, models or recovery.",
        "Žádný cíl neodpovídá. Zkuste protokoly, požadavky, modely nebo obnovu.",
    ),
    ("Logs", "Protokoly"),
    (
        "Live tail & retained logs",
        "Živý výpis a uložené protokoly",
    ),
    ("Request traces", "Stopy požadavků"),
    ("Stages, timings & failures", "Fáze, časy a chyby"),
    ("Recent errors", "Nedávné chyby"),
    ("Structured error records", "Strukturované záznamy chyb"),
    ("Active requests", "Aktivní požadavky"),
    ("Queued jobs", "Úlohy ve frontě"),
    ("Work in progress", "Právě probíhá"),
    ("Check Hub status", "Ověřit stav Hubu"),
    ("Running jobs", "Běžící úlohy"),
    ("Scheduler queue", "Fronta plánovače"),
    ("Explore diagnostics", "Procházet diagnostiku"),
    ("Activity mode", "Režim aktivity"),
    ("Recording:", "Záznam:"),
    ("Service health", "Stav služby"),
    ("Recent errors", "Nedávné chyby"),
    ("Active requests", "Aktivní požadavky"),
    ("Request history", "Historie požadavků"),
    (
        "Completed requests and their outcomes",
        "Dokončené požadavky a jejich výsledky",
    ),
    (
        "Traffic, errors and response times",
        "Provoz, chyby a doby odezvy",
    ),
    ("Endpoint analytics", "Analytika endpointů"),
    ("Telemetry history", "Historie telemetrie"),
    (
        "Recorded events and measurements",
        "Zaznamenané události a měření",
    ),
    ("Agent events", "Události agentů"),
    (
        "Follow the current agent event stream",
        "Sledujte aktuální proud událostí agentů",
    ),
    ("Activity", "Aktivita"),
    (
        "Live activity and task progress",
        "Aktuální aktivita a průběh úloh",
    ),
    (
        "Requests currently in flight",
        "Právě zpracovávané požadavky",
    ),
    (
        "Waiting jobs and scheduling context",
        "Čekající úlohy a kontext plánování",
    ),
    (
        "Work currently using the scheduler",
        "Práce právě využívající plánovač",
    ),
    ("Async jobs", "Asynchronní úlohy"),
    (
        "Background jobs, results and state",
        "Úlohy na pozadí, výsledky a stav",
    ),
    ("Work orders", "Pracovní příkazy"),
    (
        "Orchestrated work and execution state",
        "Orchestrace práce a stav provádění",
    ),
    ("Run history", "Historie běhů"),
    (
        "Task runs and verification evidence",
        "Běhy úloh a důkazy ověření",
    ),
    ("Agent swarms", "Skupiny agentů"),
    (
        "Coordinated agents and swarm state",
        "Koordinovaní agenti a stav skupiny",
    ),
    ("Task blackboard", "Nástěnka úlohy"),
    (
        "Shared task coordination state",
        "Sdílený stav koordinace úlohy",
    ),
    ("Semaphores", "Semafory"),
    (
        "Capacity, active slots and waiters",
        "Kapacita, aktivní sloty a čekající",
    ),
    ("File leases", "Zámky souborů"),
    (
        "File ownership and active leases",
        "Vlastnictví souborů a aktivní zámky",
    ),
    ("Process sessions", "Relace procesů"),
    (
        "Process lifecycle and session history",
        "Životní cyklus procesu a historie relací",
    ),
    ("Managed processes", "Spravované procesy"),
    (
        "Project processes and their lifecycle",
        "Procesy projektu a jejich životní cyklus",
    ),
    ("Command runs", "Spuštění příkazů"),
    (
        "Command execution, results and state",
        "Provedení příkazů, výsledky a stav",
    ),
    ("Worktrees", "Pracovní stromy"),
    (
        "Workspace state and worktree coordination",
        "Stav pracovního prostoru a koordinace pracovních stromů",
    ),
    ("Models overview", "Přehled modelů"),
    (
        "Model services and runtime availability",
        "Modelové služby a dostupnost běhového prostředí",
    ),
    ("Installed models", "Nainstalované modely"),
    (
        "Local model inventory and metadata",
        "Přehled místních modelů a metadata",
    ),
    ("Embeddings & reranker", "Vektorové reprezentace a řazení"),
    (
        "Active search models, devices, cache reuse and fallback",
        "Aktivní vyhledávací modely, zařízení, opětovné využití mezipaměti a náhradní řešení",
    ),
    ("Adaptive optimization", "Adaptivní optimalizace"),
    (
        "Runtime tuning, memory budgets, learning and evidence reuse",
        "Ladění běhu, limity paměti, učení a opětovné využití důkazů",
    ),
    ("Loaded models", "Načtené modely"),
    (
        "Models currently held in memory",
        "Modely právě uložené v paměti",
    ),
    (
        "Machine resources and hardware profile",
        "Prostředky počítače a hardwarový profil",
    ),
    ("Accelerators", "Akcelerátory"),
    (
        "GPU resources and reservations",
        "Prostředky GPU a rezervace",
    ),
    ("Model statistics", "Statistiky modelů"),
    (
        "Model usage, performance and routing",
        "Využití modelů, výkon a směrování",
    ),
    ("Token usage", "Využití tokenů"),
    (
        "Token measurements and efficiency",
        "Měření tokenů a efektivita",
    ),
    ("Cache layers", "Vrstvy mezipaměti"),
    (
        "Cache utilization across the Hub",
        "Využití mezipaměti v celém Hubu",
    ),
    ("Agent statistics", "Statistiky agentů"),
    (
        "Agent activity and resource use",
        "Aktivita agentů a využití prostředků",
    ),
    ("Execution routes", "Trasy provádění"),
    (
        "Runtime routes and execution policy",
        "Trasy běhu a zásady provádění",
    ),
    ("Execution profiles", "Profily provádění"),
    (
        "Reported runtime execution profiles",
        "Nahlášené profily provádění",
    ),
    ("Laya runtime", "Běhové prostředí Laya"),
    (
        "Local runtime readiness and lifecycle",
        "Připravenost a životní cyklus místního běhu",
    ),
    ("Laya capture", "Záznam Laya"),
    (
        "Capture state and recorded training data",
        "Stav záznamu a zaznamenaná trénovací data",
    ),
    ("Benchmarks", "Testy výkonu"),
    (
        "Model benchmark runs and results",
        "Běhy testů modelů a výsledky",
    ),
    ("Workflow usage", "Využití pracovních postupů"),
    (
        "Recorded workflow adoption and usage",
        "Zaznamenané přijetí a využití pracovních postupů",
    ),
    ("Project indexing", "Indexování projektů"),
    (
        "Indexing progress, pauses and errors",
        "Průběh indexování, pozastavení a chyby",
    ),
    ("Doctor", "Diagnostika"),
    (
        "Run the built-in diagnostic check",
        "Spustit vestavěnou diagnostickou kontrolu",
    ),
    ("Hub capabilities", "Možnosti Hubu"),
    (
        "Reported features and availability",
        "Nahlášené funkce a dostupnost",
    ),
    ("Recovery journal", "Protokol obnovy"),
    (
        "Recovery state and journal events",
        "Stav obnovy a události protokolu",
    ),
    ("Repair priorities", "Priority oprav"),
    (
        "Reported repair needs and priorities",
        "Nahlášené potřeby a priority oprav",
    ),
    ("Incidents", "Incidenty"),
    (
        "Recorded problems and verified fixes",
        "Zaznamenané problémy a ověřené opravy",
    ),
    ("Audit trail", "Záznam auditu"),
    (
        "Recorded operator and system actions",
        "Zaznamenané akce obsluhy a systému",
    ),
    ("Agent storage", "Úložiště agentů"),
    (
        "Agent state storage and diagnostics",
        "Úložiště stavu agentů a diagnostika",
    ),
    ("Maintenance", "Údržba"),
    (
        "Review maintenance and repair controls",
        "Kontrola údržby a oprav",
    ),
    ("Support exports", "Exporty podpory"),
    (
        "Diagnostics bundles, export and restore",
        "Balíčky diagnostiky, export a obnovení",
    ),
    ("Activity mode", "Režim aktivity"),
    (
        "Review what the Hub records",
        "Prohlédnout, co Hub zaznamenává",
    ),
    ("Hardware", "Hardware"),
    (
        "Live tail and retained service logs",
        "Živý výpis a uchované protokoly služby",
    ),
    (
        "Structured failures and error context",
        "Strukturované chyby a jejich kontext",
    ),
    (
        "Request stages, timings and failures",
        "Fáze požadavků, časy a chyby",
    ),
    (
        "Model runtime unavailable",
        "Běhové prostředí modelů není dostupné",
    ),
    (
        "The status snapshot reports that Ollama is offline.",
        "Snímek stavu hlásí, že Ollama je offline.",
    ),
    (
        "Recovery journal unavailable",
        "Protokol obnovy není dostupný",
    ),
    (
        "The request journal could not be read.",
        "Protokol požadavků se nepodařilo přečíst.",
    ),
    (
        "Trace storage needs attention",
        "Úložiště tras vyžaduje pozornost",
    ),
    (
        "Runtime reports degraded health",
        "Běhové prostředí hlásí zhoršený stav",
    ),
    (
        "Open Doctor to inspect the available diagnostic checks.",
        "Otevřete Diagnostiku a prohlédněte dostupné kontroly.",
    ),
    (
        "The latest dependency check reported degraded availability.",
        "Poslední kontrola závislosti nahlásila omezenou dostupnost.",
    ),
    (
        "An open protection circuit was reported by the Hub.",
        "Hub nahlásil otevřený ochranný okruh.",
    ),
    ("needs attention", "vyžaduje pozornost"),
    ("circuit is open", "okruh je otevřený"),
];

pub(super) fn text(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    crate::i18n::text(locale, english, CATALOG)
}
