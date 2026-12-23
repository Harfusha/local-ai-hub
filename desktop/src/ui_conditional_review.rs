use super::*;
use egui::accesskit::Role;

// Route, optional disclosure and accessible control name.
const CASES: [(&str, &str, &str); 68] = [
    ("Overview", "", "Zpět"),
    ("Overview", "", "Vpřed"),
    (
        "Agent event stream",
        "Pokročilé možnosti toku",
        "Poslouchat živé události (5 sekund)",
    ),
    (
        "Agent event stream",
        "Pokročilé možnosti toku",
        "Načíst historii událostí",
    ),
    (
        "Requests",
        "Řazení, velikost stránky a ID",
        "Najít propojené stopy",
    ),
    ("Async jobs", "", "Předchozí stránka"),
    ("Async jobs", "", "Další stránka"),
    ("Work orders", "", "Předchozí stránka"),
    ("Work orders", "", "Další stránka"),
    ("Trace index", "", "Předchozí stránka stop"),
    ("Trace index", "", "Další stránka stop"),
    (
        "Trace index",
        "Nástroje stopy",
        "Exportovat stránku stopy s odstraněnými údaji",
    ),
    ("Trace index", "Nástroje stopy", "Otevřít stopu"),
    ("Trace index", "Nástroje stopy", "Metriky stopy"),
    (
        "Trace index",
        "Nástroje stopy",
        "Načíst stránku uloženého obsahu",
    ),
    ("Trace index", "Nástroje stopy", "Načíst události stopy"),
    ("Telemetry history", "", "Starší"),
    ("Telemetry history", "", "Novější"),
    ("Tasks", "Nový úkol", "Vytvořit úkol"),
    ("Run history", "", "Prohlédnout události spuštění"),
    (
        "Incidents",
        "Hledat předchozí selhání a poučení",
        "Hledat dřívější chyby a řešení",
    ),
    (
        "Incidents",
        "Zaznamenat incident repozitáře",
        "Náhled záznamu incidentu",
    ),
    ("Plans", "Nový plán", "Vytvořit plán"),
    ("Semaphores", "Spravovat rezervace", "Rezervovat"),
    ("Semaphores", "Spravovat rezervace", "Uvolnit"),
    (
        "File leases",
        "Spravovat zámky souborů",
        "Uvolnit rezervaci",
    ),
    (
        "Worktrees",
        "Spravovat pracovní stromy",
        "Uvolnit pracovní strom",
    ),
    (
        "Task blackboard",
        "Zadat ID úlohy ručně",
        "Načíst data úlohy",
    ),
    (
        "Managed processes",
        "Zadat ID úlohy ručně",
        "Načíst data úlohy",
    ),
    ("Changes & commits", "Obnova", "Sladit publikovanou operaci"),
    ("Knowledge", "", "Logika projektu"),
    ("Knowledge", "", "Procházet vše"),
    ("Knowledge", "", "Spustit hledání"),
    ("Knowledge", "Možnosti hledání", "Ověřit index"),
    ("Knowledge", "Možnosti hledání", "Auditovat index"),
    (
        "Knowledge",
        "Možnosti hledání",
        "Aktualizovat logiku projektu",
    ),
    ("Knowledge", "Možnosti hledání", "Stav synchronizace"),
    ("Memory", "Přidat", "Zaznamenat do paměti"),
    ("Memory", "Spravovat", "Umístit záznam do karantény"),
    ("Memory", "Spravovat", "Odstranit záznam paměti"),
    ("Memory", "Spravovat", "Načíst přesný záznam paměti"),
    ("Ollama management", "", "Odebrat model…"),
    ("Ollama management", "", "Zkontrolovat stažení"),
    ("Benchmark", "", "Spustit hardwarový benchmark"),
    ("Service health", "", "Novější"),
    ("Service health", "", "Zrušit filtry"),
    ("Service health", "", "Starší"),
    ("Recovery journal", "", "Novější požadavky"),
    ("Recovery journal", "", "Starší požadavky"),
    ("Project and diagnostics archives", "", "Exportovat projekt"),
    (
        "Project and diagnostics archives",
        "",
        "Exportovat šifrovanou diagnostiku",
    ),
    (
        "Project and diagnostics archives",
        "Obnova",
        "Importovat projekt",
    ),
    ("Settings", "Telemetrie", "Podrobná telemetrie"),
    ("Settings", "Telemetrie", "Telemetrie vypnutá"),
    ("Settings", "Telemetrie", "Minimální telemetrie"),
    ("Settings — activity mode", "", "Použít režim aktivity"),
    ("Updates", "", "Zkontrolovat aktualizace"),
    ("Updates", "", "Obnovit"),
    ("Updates", "", "Související  ›  Dohled nad systémem"),
    ("Instruction compression", "", "Obnovit původní pokyny"),
    ("Instruction compression", "", "Použít zkontrolované pokyny"),
    (
        "Instruction compression",
        "",
        "Zkontrolovat připravený obsah",
    ),
    ("Instruction compression", "", "Pokročilé volby"),
    ("Instruction compression", "", "Obnovit"),
    (
        "Instruction compression",
        "",
        "Související  ›  Nastavení agenta",
    ),
    ("Instruction compression", "", "Vybrat připravený manifest…"),
    (
        "Instruction compression",
        "",
        "Prohledat nastavené složky agentů ve všech nalezených profilech",
    ),
    (
        "Instruction compression",
        "",
        "Připravit komprimované pokyny",
    ),
];

struct ExpectedAction {
    route: &'static str,
    label: &'static str,
    op: &'static str,
    args: &'static str,
    confirmation: bool,
    exact_args: bool,
}

impl ExpectedAction {
    const fn new(
        route: &'static str,
        label: &'static str,
        op: &'static str,
        args: &'static str,
        confirmation: bool,
        exact_args: bool,
    ) -> Self {
        Self {
            route,
            label,
            op,
            args,
            confirmation,
            exact_args,
        }
    }
}

const EXPECTED_ACTIONS: &[ExpectedAction] = &[
    ExpectedAction::new(
        "Overview",
        "Zpět",
        "read",
        r#"{"id":"","period":"process","root":"","view":"Projects"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Agent event stream",
        "Poslouchat živé události (5 sekund)",
        "event_stream",
        r#"{"after":0,"root":"/projects/atlas","stream":"task:demo"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Agent event stream",
        "Načíst historii událostí",
        "event_page",
        r#"{"after":0,"root":"/projects/atlas","stream":"task:demo"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Requests",
        "Najít propojené stopy",
        "trace_page",
        r#"{"action":"","kind":"","min_duration_ms":0,"offset":0,"query":"","request_id":"request-123","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Async jobs",
        "Předchozí stránka",
        "async_job",
        r#"{"action":"inventory","descending":true,"job_action":"","limit":50,"offset":0,"root":"/projects/atlas","since_seconds":0,"sort":"created_at","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Async jobs",
        "Další stránka",
        "async_job",
        r#"{"action":"inventory","descending":true,"job_action":"","limit":50,"offset":50,"root":"/projects/atlas","since_seconds":0,"sort":"created_at","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Work orders",
        "Předchozí stránka",
        "work_order",
        r#"{"action":"inventory","descending":true,"limit":50,"offset":0,"root":"/projects/atlas","sort":"created_at","status":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Work orders",
        "Další stránka",
        "work_order",
        r#"{"action":"inventory","descending":true,"limit":50,"offset":50,"root":"/projects/atlas","sort":"created_at","status":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Předchozí stránka stop",
        "trace_page",
        r#"{"action":"","kind":"","min_duration_ms":0,"offset":0,"query":"","request_id":"","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Další stránka stop",
        "trace_page",
        r#"{"action":"","kind":"","min_duration_ms":0,"offset":200,"query":"","request_id":"","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Exportovat stránku stopy s odstraněnými údaji",
        "trace_export",
        r#"{"after":0,"confirmed":true,"file":"trace.json","id":"trace-id"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Otevřít stopu",
        "trace_detail",
        r#"{"after":0,"before":0,"id":"trace-id"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Metriky stopy",
        "trace_metrics",
        r#"{"id":"trace-id"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Načíst stránku uloženého obsahu",
        "trace_content",
        r#"{"confirmed":true,"field":"request","id":"trace-id","offset":0}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Trace index",
        "Načíst události stopy",
        "trace_detail",
        r#"{"after":0,"before":0,"id":"trace-id"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Telemetry history",
        "Starší",
        "timeline_page",
        r#"{"before":50,"limit":100}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Telemetry history",
        "Novější",
        "timeline_page",
        r#"{"before":0,"limit":100}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Tasks",
        "Vytvořit úkol",
        "task_create",
        r#"{"confirmed":true,"context":{},"contract":{"acceptance_criteria":["opens fixture"],"constraints":[],"description":"","goal":"Test goal","non_goals":[],"risk_profile":"normal","scope":"task","slo_profile":{"verified_execution":{"units":{"opens fixture":{"evidence_type":"test"}},"version":1}}},"root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Run history",
        "Prohlédnout události spuštění",
        "event_page",
        r#"{"after":0,"history":true,"root":"/projects/atlas","stream":"task:request-123"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Incidents",
        "Hledat dřívější chyby a řešení",
        "incident_find",
        r#"{"limit":100,"query":"fixture","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Incidents",
        "Náhled záznamu incidentu",
        "incident_record_preview",
        r#"{"incident":{"confidence":1.0,"error_class":"timeout","operation_class":"command","redacted_message":"Timeout during test","resolved":false,"root_cause":"","verified_fix":"Verified test"},"root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Plans",
        "Vytvořit plán",
        "plan_create",
        r#"{"confirmed":true,"description":"","root":"/projects/atlas","title":"Test"}"#,
        true,
        false,
    ),
    ExpectedAction::new(
        "Semaphores",
        "Rezervovat",
        "semaphore_acquire",
        r#"{"capacity":1,"confirmed":true,"id":"session-a","name":"test","timeout":0,"ttl_seconds":300}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Semaphores",
        "Uvolnit",
        "semaphore_release",
        r#"{"confirmed":true,"id":"/projects/worktree","name":"test","owner":"session-a"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "File leases",
        "Uvolnit rezervaci",
        "lease_release",
        r#"{"confirmed":true,"id":"/projects/worktree","owner":"session-a","root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Worktrees",
        "Uvolnit pracovní strom",
        "worktree_release",
        r#"{"confirmed":true,"id":"/projects/worktree","root":"/projects/atlas","worktree_id":"worktree_fixture"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Task blackboard",
        "Načíst data úlohy",
        "task_blackboard",
        r#"{"board_id":"","root":"/projects/atlas","section":"","task_id":"task-123"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Managed processes",
        "Načíst data úlohy",
        "daemon_status",
        r#"{"id":"","limit":100,"offset":0,"root":"/projects/atlas","task_id":"task-123"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Changes & commits",
        "Prohlédnout operaci (bez opakování)",
        "change_transaction",
        r#"{"action":"commit-inspect","operation_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Changes & commits",
        "Sladit publikovanou operaci",
        "change_transaction",
        r#"{"action":"commit-reconcile","confirmed":true,"operation_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Logika projektu",
        "operator_run",
        r#"{"confirmed":false,"fields":{"limit":"8","query":"business logic"},"name":"Knowledge query","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Procházet vše",
        "operator_run",
        r#"{"confirmed":false,"fields":{},"name":"Knowledge catalog","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Spustit hledání",
        "operator_run",
        r#"{"confirmed":false,"fields":{"limit":"8","query":"fixture"},"name":"Knowledge query","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Ověřit index",
        "operator_run",
        r#"{"confirmed":false,"fields":{},"name":"Knowledge validate","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Auditovat index",
        "operator_run",
        r#"{"confirmed":false,"fields":{},"name":"Knowledge audit","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Aktualizovat logiku projektu",
        "operator_run",
        r#"{"confirmed":true,"fields":{},"name":"Refresh project business logic","root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Knowledge",
        "Stav synchronizace",
        "operator_run",
        r#"{"confirmed":false,"fields":{},"name":"Knowledge sync status","root":"/projects/atlas"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Memory",
        "Zaznamenat do paměti",
        "memory_record",
        r#"{"confirmed":true,"key":"test","kind":"fact","root":"/projects/atlas","scope":"session","session_id":"session-a","value":"example"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Memory",
        "Umístit záznam do karantény",
        "memory_quarantine",
        r#"{"confirmed":true,"reason":"test","record_id":"memory-1","root":"/projects/atlas","scope":"session","session_id":"session-a"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Memory",
        "Odstranit záznam paměti",
        "memory_delete",
        r#"{"confirmed":true,"record_id":"memory-1","root":"/projects/atlas","scope":"session","session_id":"session-a"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Memory",
        "Načíst přesný záznam paměti",
        "memory_get",
        r#"{"record_id":"memory-1","root":"/projects/atlas","scope":"session","session_id":"session-a"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Ollama management",
        "Odebrat model…",
        "model_manage",
        r#"{"action":"delete","confirmed":true,"model":"namespace/model:7b"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Ollama management",
        "Zkontrolovat stažení",
        "model_manage",
        r#"{"action":"pull","confirmed":true,"model":"namespace/model:7b"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Benchmark",
        "Spustit hardwarový benchmark",
        "benchmark_run",
        r#"{"confirmed":true,"context_tokens":8192,"model":"","num_tokens":40,"prompt":"Test"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Service health",
        "Novější",
        "log_tail",
        r#"{"lines":250,"source":"hub"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Service health",
        "Starší",
        "log_tail",
        r#"{"before":"opaque-before-1","lines":250,"source":"hub"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Recovery journal",
        "Novější požadavky",
        "recovery_journal_inventory",
        r#"{"descending":true,"journal_action":"","limit":50,"offset":0,"since_seconds":0,"sort":"updated_at","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Recovery journal",
        "Starší požadavky",
        "recovery_journal_inventory",
        r#"{"descending":true,"journal_action":"","limit":50,"offset":50,"since_seconds":0,"sort":"updated_at","state":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Project and diagnostics archives",
        "Exportovat projekt",
        "bundle_export",
        r#"{"confirmed":true,"file":"/fixture/test.zip","root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Project and diagnostics archives",
        "Exportovat šifrovanou diagnostiku",
        "diagnostics_export",
        r#"{"confirmed":true,"file":"/fixture/test.zip","root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Project and diagnostics archives",
        "Importovat projekt",
        "bundle_import",
        r#"{"confirmed":true,"file":"/fixture/test.zip","root":"/projects/atlas"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Settings",
        "Podrobná telemetrie",
        "telemetry",
        r#"{"confirmed":true,"expected_revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","mode":"full"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Settings",
        "Telemetrie vypnutá",
        "telemetry",
        r#"{"confirmed":true,"expected_revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","mode":"off"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Settings",
        "Minimální telemetrie",
        "telemetry",
        r#"{"confirmed":true,"expected_revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","mode":"minimal"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Settings — activity mode",
        "Použít režim aktivity",
        "mode",
        r#"{"confirmed":true,"mode":"active"}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Updates",
        "Zkontrolovat aktualizace",
        "update_check",
        r#"{"confirmed":true}"#,
        true,
        true,
    ),
    ExpectedAction::new("Updates", "Obnovit", "update_status", r#"{}"#, false, true),
    ExpectedAction::new(
        "Updates",
        "Související  ›  Dohled nad systémem",
        "read",
        r#"{"id":"","period":"process","root":"/projects/atlas","view":"Runtime health"}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Instruction compression",
        "Obnovit původní pokyny",
        "instruction_manifest",
        r#"{"action":"restore","confirmed":true,"manifest":"/fixture/manifest.json","manifest_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","root":"/projects/atlas","staging_dir":""}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Instruction compression",
        "Použít zkontrolované pokyny",
        "instruction_manifest",
        r#"{"action":"apply","confirmed":true,"manifest":"/fixture/manifest.json","manifest_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","root":"/projects/atlas","staging_dir":""}"#,
        true,
        true,
    ),
    ExpectedAction::new(
        "Instruction compression",
        "Zkontrolovat připravený obsah",
        "instruction_manifest",
        r#"{"action":"inspect","manifest":"/fixture/manifest.json","root":"/projects/atlas","staging_dir":""}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Instruction compression",
        "Související  ›  Nastavení agenta",
        "operator_catalog",
        r#"{}"#,
        false,
        true,
    ),
    ExpectedAction::new(
        "Instruction compression",
        "Připravit komprimované pokyny",
        "operator_run",
        r#"{"confirmed":true,"fields":{"all-agents":false,"model":""},"name":"Stage compressed instructions","root":"/projects/atlas"}"#,
        true,
        true,
    ),
];

const EXPECTED_UI_CASES: &[(&str, &str)] = &[
    ("Overview", "Vpřed"),
    ("Service health", "Zrušit filtry"),
    ("Instruction compression", "Pokročilé volby"),
    ("Instruction compression", "Obnovit"),
    (
        "Instruction compression",
        "Prohledat nastavené složky agentů ve všech nalezených profilech",
    ),
    ("Instruction compression", "Vybrat připravený manifest…"),
];

fn expected_action(route: &str, label: &str) -> Option<&'static ExpectedAction> {
    EXPECTED_ACTIONS
        .iter()
        .find(|expected| expected.route == route && expected.label == label)
}

fn is_expected_ui_case(route: &str, label: &str) -> bool {
    EXPECTED_UI_CASES
        .iter()
        .any(|expected| *expected == (route, label))
}

fn assert_expected_action(route: &str, label: &str, confirmation: bool, payload: &Value) {
    let expected = expected_action(route, label)
        .unwrap_or_else(|| panic!("No independent request expectation for {route}/{label}"));
    assert_eq!(
        expected.confirmation, confirmation,
        "Confirmation mode for {route}/{label}"
    );
    assert_eq!(payload["op"], expected.op, "Operation for {route}/{label}");
    let expected_args: Value = serde_json::from_str(expected.args)
        .unwrap_or_else(|error| panic!("Invalid expectation for {route}/{label}: {error}"));
    if expected.exact_args {
        assert_eq!(
            payload["args"], expected_args,
            "Arguments for {route}/{label}"
        );
    } else {
        for (key, value) in expected_args.as_object().unwrap() {
            assert_eq!(
                payload["args"][key], *value,
                "Argument {key} for {route}/{label}"
            );
        }
    }
}

fn prepare(app: &mut Desktop, ctx: &egui::Context, route: &str, label: &str) {
    match route {
        "Agent event stream" => app.stream_id = "task:demo".into(),
        "Requests" | "Run history" => app.entity = "request-123".into(),
        "Async jobs" | "Work orders" | "Recovery journal" => {
            app.async_job_offset = 25;
            app.work_order_offset = 25;
            app.recovery_journal_offset = 25;
            app.snapshot = Some(
                json!({"success":true,"next_offset":50,"has_more":true,"async_jobs":[],"work_orders":[], "requests":[]}),
            );
        }
        "Trace index" => {
            app.trace_offset = 100;
            app.snapshot = Some(json!({"success":true,"total":340,"items":[]}));
            app.entity = "trace-id".into();
            app.archive_path = "trace.json".into();
        }
        "Telemetry history" => {
            app.telemetry_before = 100;
            app.telemetry_page_back.push(0);
            app.snapshot =
                Some(json!({"success":true,"next_cursor":50,"has_more":true,"timeline":[]}));
        }
        "Tasks" => {
            app.goal = "Test goal".into();
            app.criteria = "test: opens fixture".into();
        }
        "Incidents" => {
            app.incident_query = "fixture".into();
            app.incident_error_class = "timeout".into();
            app.incident_message = "Timeout during test".into();
            app.incident_verified_fix = "Verified test".into();
        }
        "Plans" => app.drafts.new_plan.title = "Test".into(),
        "Semaphores" | "File leases" | "Worktrees" => {
            app.semaphore = "test".into();
            app.entity = "/projects/worktree".into();
            app.lease_owner = "session-a".into();
            app.release_worktree_id = "worktree_fixture".into();
        }
        "Changes & commits" => {
            app.snapshot = Some(
                json!({"success":true,"id":"b".repeat(32),"state":"prepared","recovery_status":"candidate_is_branch_tip"}),
            )
        }
        "Knowledge" => {
            app.operator_catalog = KNOWLEDGE_OPERATIONS
                .iter()
                .map(|name| json!({"name":name,"requires_confirmation":*name=="Refresh project business logic"}))
                .collect();
            app.knowledge_query = "fixture".into();
            ctx.data_mut(|d| {
                d.insert_temp(
                    egui::Id::unique(("knowledge_search_query", app.scope_id, false)),
                    app.knowledge_query.clone(),
                )
            });
        }
        "Memory" => {
            app.memory_scope = "session".into();
            app.memory_scope_id = "session-a".into();
            app.memory_key = "test".into();
            app.memory_value = "example".into();
            app.memory_record_id = "memory-1".into();
            app.reason = "test".into();
        }
        "Ollama management" => {
            app.entity = "namespace/model:7b".into();
            app.snapshot = Some(
                json!({"success":true,"running_status_available":true,"models":[{"name":"namespace/model:7b","running":false,"size_gb":4.2}]}),
            );
        }
        "Benchmark" => app.benchmark_prompt = "Test".into(),
        "Service health" => {
            app.filter = "demo".into();
            app.logs
                .record_request(1, app.scope_id, &app.logs.tail_request(250));
            let read = app.logs.take_request(1).unwrap();
            app.logs.observe(&read,app.scope_id,&Ok(json!({"success":true,"source":"hub","before":null,"lines":["demo"],"available":true,"has_more":true,"next_cursor":"opaque-before-1","range_start":0,"range_end":600,"snapshot_end":600})));
        }
        "Project and diagnostics archives" => {
            for key in ["transfers_export_path", "transfers_restore_path"] {
                ctx.data_mut(|d| {
                    d.insert_temp(
                        egui::Id::unique((key, app.scope_id)),
                        "/fixture/test.zip".to_owned(),
                    )
                });
            }
        }
        "Settings" => {
            app.settings_draft = settings::Draft::from_response(
                &json!({"success":true,"config":{"hardware":{"profile":"balanced"},"telemetry":{"mode":if label=="Minimální telemetrie"{"off"}else{"minimal"}}},"settings_provenance":{"revision":"a".repeat(64),"entries":[{"key":"telemetry.mode","default":"minimal","effective":if label=="Minimální telemetrie"{"off"}else{"minimal"},"source":"user config"}]}}),
            )
        }
        "Settings — activity mode" => {
            app.snapshot = Some(json!({"success":true,"mode":"active"}))
        }
        "Instruction compression"
            if label.starts_with("Obnovit původní")
                || label.starts_with("Použít")
                || label.starts_with("Zkontrolovat") =>
        {
            app.entity = "/fixture/manifest.json".into();
            app.revision = "a".repeat(64);
            app.snapshot_view = "Instruction review".into();
            app.snapshot = Some(
                json!({"manifest_sha256":app.revision,"manifest":app.entity,"status":if label.starts_with("Obnovit původní"){"applied"}else{"staged"}}),
            );
        }
        _ => {}
    }
}

fn exercise(route: &str, parent: &str, label: &str) -> Result<String, String> {
    assert!(
        expected_action(route, label).is_some() || is_expected_ui_case(route, label),
        "Missing independent expectation for {route}/{label}"
    );
    let index = PAGES
        .iter()
        .flat_map(|(_, views)| views.iter())
        .position(|v| *v == route)
        .unwrap();
    let mut app = review_route(index);
    app.test_transport = Some(Default::default());
    app.auto_live = false;
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    theme::install(&ctx);
    for theme in [egui::Theme::Light, egui::Theme::Dark] {
        ctx.style_mut_of(theme, |s| s.animation_time = 0.0);
    }
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1440., 1000.),
                )),
                events,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
        .platform_output
    };
    let click = |app: &mut Desktop, name: &str| -> Result<(), String> {
        for _ in 0..3 {
            frame(app, vec![]);
        }
        let tree = frame(app, vec![]).accesskit_update.unwrap();
        let (_, node) = tree
            .nodes
            .iter()
            .filter(|(_, n)| {
                if name.is_empty() {
                    n.role() == Role::TextInput && n.bounds().is_some_and(|b| b.x0 > 220.)
                } else {
                    n.label().or_else(|| n.value()) == Some(name) && n.role() != Role::Label
                }
            })
            .next_back()
            .ok_or_else(|| format!("missing {name}"))?;
        if node.is_disabled() {
            return Err(format!("disabled {name}"));
        }
        let b = node.bounds().unwrap();
        let pos = egui::pos2(((b.x0 + b.x1) * 0.5) as f32, ((b.y0 + b.y1) * 0.5) as f32);
        frame(app, vec![egui::Event::PointerMoved(pos)]);
        let mut hit = false;
        for pressed in [true, false] {
            let out = frame(
                app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
            hit |= !out.events.is_empty();
        }
        if !hit && !name.is_empty() {
            return Err(format!("missed {name} at {pos:?}"));
        }
        Ok(())
    };
    if route == "Overview" {
        for target in ["Projects", "Overview"] {
            let (p, v) = view_destination(target).unwrap();
            assert!(app.navigate(p, v));
        }
        if label == "Vpřed" {
            click(&mut app, "Zpět")?;
        }
    }
    if !parent.is_empty() {
        click(&mut app, parent)?;
    }
    if matches!(
        route,
        "Task blackboard" | "Managed processes" | "Changes & commits"
    ) {
        click(&mut app, "")?;
        frame(
            &mut app,
            vec![egui::Event::Text(
                if route == "Changes & commits" {
                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
                } else {
                    "task-123"
                }
                .into(),
            )],
        );
    }
    prepare(&mut app, &ctx, route, label);
    if route == "Service health" && label == "Novější" {
        click(&mut app, "Starší")?;
        let request = app.operations.pop().unwrap();
        let read = app.logs.take_request(request.request_id).unwrap();
        app.logs.observe(&read,app.scope_id,&Ok(json!({"success":true,"source":"hub","before":"opaque-before-1","lines":["earlier demo"],"available":true,"has_more":false,"range_start":0,"range_end":200,"snapshot_end":600})));
        app.busy = None;
    }
    let before = app.operations.last().map(|op| op.request_id);
    start_capture();
    click(&mut app, label)?;
    frame(&mut app, vec![]);
    if let Some(p) = app.pending.as_ref() {
        let expected = p.payload.clone();
        click(&mut app, "Potvrdit")?;
        assert!(app.pending.is_none());
        let payloads = finish_capture(route, label, true);
        assert_eq!(
            payloads.len(),
            1,
            "Expected one confirmed payload for {route}/{label}"
        );
        assert_eq!(
            payloads[0], expected,
            "Confirmed transport payload for {route}/{label}"
        );
        assert_expected_action(route, label, true, &payloads[0]);
        return Ok(format!("confirm {}", expected["op"]));
    }
    if route == "Overview" {
        assert_eq!(
            app.current(),
            if label == "Zpět" {
                "Projects"
            } else {
                "Overview"
            }
        );
        let payloads = finish_capture(route, label, true);
        if label == "Zpět" {
            assert_eq!(
                payloads.len(),
                1,
                "Expected one navigation read for {route}/{label}"
            );
            assert_expected_action(route, label, false, &payloads[0]);
        } else {
            assert!(
                payloads.is_empty(),
                "Warm forward navigation must not dispatch for {route}/{label}"
            );
        }
        return Ok(format!("ui {}", app.current()));
    }
    if let Some(op) = app
        .operations
        .last()
        .filter(|op| Some(op.request_id) != before)
    {
        let payloads = finish_capture(route, label, true);
        assert_eq!(
            payloads.len(),
            1,
            "Expected one dispatched payload for {route}/{label}"
        );
        assert_expected_action(route, label, false, &payloads[0]);
        return Ok(format!("dispatch {}", op.label));
    }
    if route == "Service health" && label == "Zrušit filtry" {
        assert!(app.filter.is_empty());
    } else if route == "Instruction compression" {
        match label {
            "Pokročilé volby" => {
                let tree = frame(&mut app, vec![]).accesskit_update.unwrap();
                for expected in [
                    "Přepsání modelu (volitelné)",
                    "Přepsání přípravného adresáře (volitelné)",
                ] {
                    assert!(
                        tree.nodes.iter().any(|(_, node)| {
                            node.label().or_else(|| node.value()) == Some(expected)
                        }),
                        "Advanced option missing after expanding: {expected}"
                    );
                }
            }
            "Obnovit" => assert_eq!(
                app.status,
                translations::text(app.locale, "Select a staged manifest first.")
            ),
            "Prohledat nastavené složky agentů ve všech nalezených profilech" => {
                assert!(
                    app.compression_all_agents,
                    "Agent-home scan option did not turn on"
                );
            }
            "Vybrat připravený manifest…" => {}
            _ => return Err(format!("unclassified local action {label}")),
        }
    } else {
        return Err("no action".into());
    }
    assert_eq!(
        app.operations.last().map(|operation| operation.request_id),
        before,
        "Local UI action unexpectedly dispatched for {route}/{label}"
    );
    let payloads = finish_capture(route, label, true);
    assert!(
        payloads.is_empty(),
        "Local UI action captured transport payload for {route}/{label}"
    );
    Ok(format!("ui {}", app.current()))
}

fn check_controls(native: bool) {
    let mut failures = vec![];
    let mut checked = 0;
    for (route, parent, label) in CASES {
        if label.starts_with("Vybrat připravený manifest") != native {
            continue;
        }
        checked += 1;
        match exercise(route, parent, label) {
            Ok(result) => eprintln!("ACTIVE\t{route}\t{label}\t{result}"),
            Err(e) => {
                eprintln!("MISS\t{route}\t{label}\t{e}");
                failures.push(label);
            }
        }
    }
    assert_eq!(
        checked,
        if native { 1 } else { 67 },
        "Unexpected simulated/native case count"
    );
    assert!(failures.is_empty(), "{failures:?}");
}

#[test]
fn inspect_git_operation_with_valid_id() {
    let response = exercise(
        "Changes & commits",
        "Obnova",
        "Prohlédnout operaci (bez opakování)",
    )
    .unwrap();
    assert!(response.starts_with("dispatch "));
}
#[test]
#[ignore = "render every conditional action with isolated transport"]
fn conditional_controls() {
    check_controls(false)
}
#[test]
#[ignore = "requires operator to cancel Windows file chooser"]
fn native_manifest() {
    check_controls(true)
}
