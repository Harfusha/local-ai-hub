//! Native schema-aware presentation of operational records. Missing data stays unknown.
use serde_json::{json, Value};

pub struct Records<'a> {
    pub columns: &'static [&'static str],
    pub values: Vec<&'a Value>,
    pub present: bool,
}

pub const AGENT_EVENT_STREAM_COMPACT_COLUMNS: &[&str] =
    &["seq", "kind", "created_at", "success"];

pub fn agent_event_stream_compact_column_width(field: &str) -> Option<f32> {
    Some(match field {
        "seq" => 100.0,
        "kind" => 132.0,
        "created_at" => 118.0,
        "success" => 85.0,
        _ => return None,
    })
}

/// A concise outcome for telemetry history rows. Inference attempt rows use
/// only the model-attempt status; transport success is a separate signal.
pub(crate) fn telemetry_outcome(
    locale: crate::settings::Locale,
    row: &Value,
) -> String {
    use crate::settings::Locale;

    let inference_attempt = row["event_type"] == "stage"
        && row["stage"].as_str() == Some("inference_attempt");
    let key = if inference_attempt {
        match row["attempt_status"].as_str().map(str::trim).map(str::to_ascii_lowercase).as_deref() {
            Some("success") => "Model succeeded",
            Some("failure") => "Model failed",
            _ => "Model result unknown",
        }
    } else {
        match row["success"].as_bool() {
            Some(true) => "Succeeded",
            Some(false) => "Failed",
            None => "Outcome unknown",
        }
    };
    match (locale, key) {
        (Locale::Czech, "Model succeeded") => "Model uspěl".to_owned(),
        (Locale::Czech, "Model failed") => "Model selhal".to_owned(),
        (Locale::Czech, "Model result unknown") => "Výsledek modelu neznámý".to_owned(),
        (Locale::Czech, "Succeeded") => "Uspělo".to_owned(),
        (Locale::Czech, "Failed") => "Selhalo".to_owned(),
        (Locale::Czech, "Outcome unknown") => "Výsledek neznámý".to_owned(),
        _ => key.to_owned(),
    }
}

/// Labels and widths describe the returned data, without changing the exact
/// identifiers used when selecting a record or issuing a scoped request.
pub fn column_label(field: &str) -> String {
    let explicit = match field {
        "status_code" => Some("HTTP status"),
        "duration_ms" => Some("Duration (ms)"),
        "duration_seconds" => Some("Duration (s)"),
        "wait_ms" => Some("Wait (ms)"),
        "service_ms" => Some("Service time (ms)"),
        "age_ms" => Some("Age (ms)"),
        "timeout_seconds" => Some("Timeout (s)"),
        "avg_ms" => Some("Average (ms)"),
        "avg_load_ms" => Some("Average load (ms)"),
        "p50_ms" => Some("Median (ms)"),
        "p95_ms" => Some("95th percentile (ms)"),
        "p99_ms" => Some("99th percentile (ms)"),
        "cwd" => Some("Working directory"),
        "root" => Some("Root"),
        "safe_message" | "redacted_message" => Some("Message"),
        "wait_reason" | "waiting_reason" => Some("Waiting for"),
        "next_action" => Some("Next step"),
        "active_count" => Some("Active slots"),
        "queue_length" => Some("Waiting"),
        "overall_progress_pct" => Some("Overall progress (%)"),
        "phase_progress_pct" => Some("Phase progress (%)"),
        "progress_age_seconds" => Some("Progress age (s)"),
        "speed_str" => Some("Processing speed"),
        "eta_str" => Some("Time remaining"),
        "last_error_short" => Some("Latest error"),
        "root_availability" | "root_available" => Some("Root availability"),
        "size_gb" => Some("Size (GB)"),
        "vram_mb" => Some("VRAM (MB)"),
        "vram_bytes" => Some("VRAM (bytes)"),
        "size_bytes" => Some("Size (bytes)"),
        "configured_context_tokens" => Some("Configured default"),
        "configured_large_context_tokens" => Some("Configured large"),
        "configured_max_context_tokens" => Some("Configured max"),
        "configured_runtime_context_limit_tokens" => Some("Configured runtime cap"),
        "num_ctx" => Some("Conservative context"),
        "max_ctx" => Some("Conservative max"),
        "think" => Some("Thinking"),
        "seq" => Some("Sequence"),
        _ => None,
    };
    if let Some(label) = explicit {
        return label.into();
    }
    let label = field
        .split('_')
        .map(|word| match word {
            "id" => "ID",
            "pid" => "PID",
            "rag" => "RAG",
            "cpu" => "CPU",
            "gpu" => "GPU",
            "vram" => "VRAM",
            other => other,
        })
        .collect::<Vec<_>>()
        .join(" ");
    let mut chars = label.chars();
    chars.next().map_or_else(String::new, |first| {
        first.to_uppercase().collect::<String>() + chars.as_str()
    })
}

fn czech_column_label(field: &str) -> Option<&'static str> {
    Some(match field {
        "action" => "Akce",
        "active_count" => "Aktivní sloty",
        "active_detail" => "Podrobnosti aktivního úkolu",
        "age_ms" => "Stáří (ms)",
        "agent" => "Agent",
        "attempts" => "Pokusy",
        "avg_load_ms" => "Průměrná doba načtení (ms)",
        "avg_ms" => "Průměr (ms)",
        "branch" => "Větev",
        "cache_hit_rate" => "Míra zásahů do mezipaměti",
        "calls" => "Volání",
        "canonical_root" => "Kanonická kořenová složka",
        "capacity" => "Kapacita",
        "chunks" => "Úseky",
        "class" => "Třída",
        "code_index_files" => "Soubory indexu kódu",
        "command" => "Příkaz",
        "complexity" => "Složitost",
        "component" => "Komponenta",
        "confidence" => "Míra jistoty",
        "context_length" => "Délka kontextu",
        "context_tokens_avoided_est" => "Odhad ušetřených tokenů kontextu",
        "count" => "Počet",
        "cpu_offload_fraction" => "Podíl přesunutý na CPU",
        "created_at" => "Vytvořeno",
        "cwd" => "Pracovní adresář",
        "detail" => "Podrobnosti",
        "documents" => "Dokumenty",
        "duration_ms" => "Doba trvání (ms)",
        "duration_seconds" => "Doba trvání (s)",
        "embedding_model" => "Model pro embeddingy",
        "error" => "Chyba",
        "error_class" => "Třída chyby",
        "error_type" => "Typ chyby",
        "eta_str" => "Zbývající čas",
        "event_type" => "Typ události",
        "events" => "Události",
        "expires_at" => "Vyprší",
        "failures" => "Selhání",
        "file_cards" => "Karty souborů",
        "file_revision" => "Revize souboru",
        "files" => "Soubory",
        "fingerprint" => "Otisk",
        "git_common_dir" => "Sdílený adresář Git",
        "goal" => "Cíl",
        "gpu_fraction" => "Podíl využití GPU",
        "hashed_files" => "Soubory s kontrolním součtem",
        "head" => "HEAD",
        "id" => "ID",
        "incident_id" => "ID incidentu",
        "is_worktree" => "Jde o worktree",
        "job_id" => "ID úlohy",
        "key" => "Klíč",
        "kind" => "Druh",
        "last_error_short" => "Poslední chyba",
        "last_seen" => "Naposledy zaznamenáno",
        "last_verified_at" => "Naposledy ověřeno",
        "layer" => "Vrstva",
        "lease_id" => "ID rezervace",
        "lifecycle" => "Životní cyklus",
        "local_inference_calls" => "Volání lokální inference",
        "configured_context_tokens" => "Nastavený kontext",
        "configured_large_context_tokens" => "Nastavený velký kontext",
        "configured_max_context_tokens" => "Nastavené maximum",
        "configured_runtime_context_limit_tokens" => "Nastavený limit runneru",
        "max_ctx" => "Konzervativní maximum",
        "model" => "Model",
        "modified_at" => "Upraveno",
        "name" => "Název",
        "num_ctx" => "Konzervativní kontext",
        "object" => "Objekt",
        "operation" => "Operace",
        "operation_class" => "Třída operace",
        "outcome" => "Výsledek",
        "overall_progress_pct" => "Celkový postup (%)",
        "owned_by" | "owner" => "Vlastník",
        "p50_ms" => "Medián (ms)",
        "p95_ms" => "95. percentil (ms)",
        "p99_ms" => "99. percentil (ms)",
        "parallel_limit" => "Limit souběžných úloh",
        "parameter_size" => "Velikost parametrů",
        "path" => "Cesta",
        "paused" => "Pozastaveno",
        "pending_file_card_enrichment" => "Čeká na doplnění karet souborů",
        "phase" => "Fáze",
        "phase_progress_measured" => "Naměřený postup fáze",
        "phase_progress_pct" => "Postup fáze (%)",
        "pid" => "PID",
        "progress_age_seconds" => "Stáří průběhu (s)",
        "project" => "Projekt",
        "prompt_budget_tokens" => "Rozpočet promptu (tokeny)",
        "provenance" => "Původ údajů",
        "purpose" => "Účel",
        "quantization" => "Kvantizace",
        "queue_length" => "Ve frontě",
        "rag_chunked_files" => "Soubory rozdělené pro RAG",
        "rag_chunks" => "Úseky RAG",
        "rag_files" => "Soubory RAG",
        "rag_indexed_files" => "Indexované soubory RAG",
        "reason" => "Důvod",
        "record_id" => "ID záznamu",
        "recovered_count" => "Počet obnovených",
        "redacted_message" | "safe_message" => "Zpráva",
        "registration_status" => "Stav registrace",
        "repository_root" => "Kořenová složka repozitáře",
        "request_id" => "ID požadavku",
        "requests" => "Požadavky",
        "resolved" => "Vyřešeno",
        "retryable_count" => "Počet opakovatelných pokusů",
        "root" => "Kořenová složka",
        "root_availability" | "root_available" => "Dostupnost kořenové složky",
        "route" => "Trasa",
        "running" => "Běží",
        "scope" => "Rozsah",
        "seq" => "Pořadí",
        "session_id" => "ID relace",
        "service_ms" => "Doba služby (ms)",
        "size_bytes" => "Velikost (bajty)",
        "size_gb" => "Velikost (GB)",
        "source" => "Zdroj",
        "speed_str" => "Rychlost zpracování",
        "stage" => "Krok",
        "started_at" => "Zahájeno",
        "state" | "status" => "Stav",
        "status_code" => "HTTP stav",
        "success" => "Úspěch",
        "success_rate" => "Míra úspěšnosti",
        "task_id" => "ID úlohy",
        "task_type" => "Typ úlohy",
        "think" => "Uvažování",
        "tier" => "Úroveň",
        "timeout_seconds" => "Časový limit (s)",
        "timestamp" => "Časové razítko",
        "title" => "Název",
        "tokens_used" => "Použité tokeny",
        "trace_id" => "ID trasování",
        "type" => "Typ",
        "updated_at" => "Aktualizováno",
        "version" => "Verze",
        "vram_bytes" => "VRAM (bajty)",
        "vram_mb" => "VRAM (MB)",
        "wait_ms" => "Čekání (ms)",
        "wait_reason" | "waiting_reason" => "Důvod čekání",
        "waiting" => "Čeká",
        "work_id" => "ID práce",
        "workspace" => "Pracovní prostor",
        _ => return None,
    })
}

pub fn localized_column_label(locale: crate::settings::Locale, field: &str) -> String {
    if locale == crate::settings::Locale::Czech {
        czech_column_label(field).map_or_else(|| column_label(field), str::to_owned)
    } else {
        column_label(field)
    }
}

pub fn column_width(field: &str) -> f32 {
    match field {
        "goal" | "title" | "description" | "safe_message" | "redacted_message" | "wait_reason"
        | "waiting_reason" | "detail" | "active_detail" | "last_error_short" | "command"
        | "next_action" => 280.0,
        "root" | "repository_root" | "canonical_root" | "git_common_dir" | "path" | "cwd"
        | "workspace" | "model" | "embedding_model" | "name" | "key" => 220.0,
        "created_at" | "updated_at" | "started_at" | "expires_at" | "last_seen" | "timestamp"
        | "last_verified_at" | "modified_at" => 160.0,
        "status" | "state" | "lifecycle" | "outcome" | "phase" | "root_availability" => 130.0,
        "agent" | "owner" | "action" | "error_type" | "operation_class" | "error_class"
        | "component" | "source" | "provenance" | "route" => 165.0,
        field if field == "id" || field.ends_with("_id") => 180.0,
        _ => 130.0,
    }
}

pub const REQUEST_PERIODS: [(&str, &str); 5] = [
    ("", "All loaded"),
    ("3600", "Last hour"),
    ("86400", "Last 24 hours"),
    ("604800", "Last 7 days"),
    ("2592000", "Last 30 days"),
];

pub fn request_period_label(period: &str) -> &'static str {
    REQUEST_PERIODS
        .iter()
        .find_map(|(value, label)| (*value == period).then_some(*label))
        .unwrap_or("Unknown period")
}

pub fn records<'a>(view: &str, response: &'a Value) -> Option<Records<'a>> {
    // Activity owns a filtered, linked event presentation; a second generic table duplicates its rows and empty state.
    if view == "Activity" {
        return None;
    }
    if view == "Semaphores" {
        let Some(semaphores) = response.get("semaphores").and_then(Value::as_object) else {
            return Some(Records {
                columns: &[
                    "name",
                    "capacity",
                    "active_count",
                    "queue_length",
                    "updated_at",
                ],
                values: Vec::new(),
                present: false,
            });
        };
        return Some(Records {
            columns: &[
                "name",
                "capacity",
                "active_count",
                "queue_length",
                "updated_at",
            ],
            values: semaphores.values().take(12_000).collect(),
            present: true,
        });
    }
    let (paths, columns): (&[&str], &[&str]) = match view {
        "Requests" => (
            &["/timeline"],
            &[
                "request_id",
                "project",
                "agent",
                "action",
                "outcome",
                "status_code",
                "duration_ms",
                "error_type",
            ],
        ),
        "Telemetry history" => (
            &["/timeline"],
            &[
                "id",
                "timestamp",
                "event_type",
                "agent",
                "action",
                "duration_ms",
                "success",
                "route",
                "stage",
                "error_type",
            ],
        ),
        "Diagnostics" => (&["/checks"], &["component", "status", "detail"]),
        "Active requests" => (
            &["/observability/active_requests"],
            &["request_id", "agent", "action", "age_ms"],
        ),
        "Scheduler queue" => (
            &["/scheduler/pending_jobs"],
            &[
                "job_id",
                "state",
                "model",
                "source",
                "agent",
                "wait_ms",
                "wait_reason",
            ],
        ),
        "Scheduler running" => (
            &["/scheduler/inflight_jobs"],
            &[
                "job_id",
                "state",
                "model",
                "source",
                "agent",
                "wait_ms",
                "service_ms",
            ],
        ),
        "Recovery journal" => (
            &["/requests"],
            &[
                "request_id",
                "action",
                "state",
                "created_at",
                "updated_at",
                "status_code",
                "detail",
            ],
        ),
        "Async jobs" => (
            &[
                "/async_jobs/recent",
                "/async_jobs/jobs",
                "/async_jobs/items",
            ],
            &[
                "job_id",
                "action",
                "state",
                "created_at",
                "updated_at",
                "error",
            ],
        ),
        "Work orders" => (
            &[
                "/work_orchestrator/recent",
                "/work_orchestrator/orders",
                "/work_orchestrator/items",
            ],
            &["work_id", "goal", "state", "updated_at", "error"],
        ),
        "Trace index" => (
            &["/items"],
            &[
                "trace_id",
                "request_id",
                "action",
                "agent",
                "kind",
                "status",
                "duration_ms",
                "updated_at",
            ],
        ),
        "Commands" => (
            &["/runtime_stats/commands/active"],
            &["name", "class", "cwd", "age_ms", "timeout_seconds", "execution_id"],
        ),
        "Process sessions" => (
            &["/metrics/sessions"],
            &[
                "session_id",
                "pid",
                "status",
                "started_at",
                "duration_seconds",
                "events",
                "cache_hit_rate",
                "version",
            ],
        ),
        "Recent errors" => (
            &["/observability/recent_errors"],
            &[
                "fingerprint",
                "error_type",
                "component",
                "operation",
                "safe_message",
                "count",
                "retryable_count",
                "recovered_count",
                "last_seen",
            ],
        ),
        "Run history" => (
            &["/tasks", "/items"],
            &[
                "goal",
                "status",
                "owner",
                "tokens_used",
                "updated_at",
                "task_id",
            ],
        ),
        "Tasks" => (
            &["/tasks", "/items"],
            &["goal", "status", "owner", "updated_at", "task_id", "root"],
        ),
        "Memory" => (
            &["/records", "/memory", "/items"],
            &[
                "record_id",
                "key",
                "scope",
                "kind",
                "status",
                "confidence",
                "provenance",
                "created_at",
                "updated_at",
            ],
        ),
        "Search workspaces" => (
            &["/workspaces"],
            &[
                "project",
                "root",
                "registration_status",
                "repository_root",
                "path",
                "workspace",
                "root_availability",
                "last_verified_at",
                "root_available",
                "status",
                "state",
                "files",
                "documents",
                "chunks",
                "embedding_model",
                "model",
            ],
        ),
        "Endpoint analytics" => (
            &["/items"],
            &[
                "name",
                "type",
                "calls",
                "success_rate",
                "p50_ms",
                "p95_ms",
                "p99_ms",
                "status",
            ],
        ),
        "Incidents" => (
            &["/incidents", "/items"],
            &[
                "incident_id",
                "status",
                "error_class",
                "redacted_message",
                "operation_class",
                "attempts",
                "confidence",
                "updated_at",
                "created_at",
            ],
        ),
        "Projects" => (
            &["/projects", "/preprocessing/projects"],
            &[
                "root",
                "project",
                "git_common_dir",
                "canonical_root",
                "is_worktree",
                "status",
                "phase",
                "overall_progress_pct",
                "phase_progress_pct",
                "phase_progress_measured",
                "speed_str",
                "eta_str",
                "progress_age_seconds",
                "paused",
                "waiting",
                "active_detail",
                "waiting_reason",
                "last_error_short",
                "files",
                "hashed_files",
                "file_cards",
                "pending_file_card_enrichment",
                "code_index_files",
                "rag_files",
                "rag_indexed_files",
                "rag_chunked_files",
                "rag_chunks",
            ],
        ),
        "Plans" => (
            &["/plans", "/items"],
            &["id", "title", "lifecycle", "file_revision"],
        ),
        "Worktrees" => (
            &["/worktrees", "/items"],
            &["worktree", "branch", "head"],
        ),
        "File leases" => (
            &["/leases"],
            &["lease_id", "owner", "root", "path", "purpose", "expires_at"],
        ),
        "Session briefing" => (&["/active_tasks"], &["task_id", "goal", "status", "phase"]),
        "Model inventory" => (&["/data"], &["id", "owned_by", "object"]),
        "Ollama management" => (
            &["/models"],
            &["name", "size_gb", "modified_at", "running", "vram_mb"],
        ),
        "Resident inventory" => (
            &["/loaded_model_details"],
            &[
                "name",
                "backend",
                "context_length",
                "parameter_size",
                "quantization",
                "vram_bytes",
                "size_bytes",
                "gpu_fraction",
                "cpu_offload_fraction",
                "expires_at",
            ],
        ),
        "Execution profiles" => (
            &[
                "/runtime_profile/execution/models",
                "/model_execution/models",
            ],
            &[
                "model",
                "tier",
                "roles",
                "configured_context_tokens",
                "configured_large_context_tokens",
                "configured_max_context_tokens",
                "configured_runtime_context_limit_tokens",
                "num_ctx",
                "max_ctx",
                "parallel_limit",
                "think",
                "reasoning_effort",
                "prompt_budget_tokens",
            ],
        ),
        "Model statistics" => (
            &["/observability/by_model"],
            &["model", "calls", "avg_ms", "avg_load_ms", "failures"],
        ),
        "Cache layers" => (
            &["/observability/cache_layers"],
            &["layer", "calls", "avg_ms", "context_tokens_avoided_est"],
        ),
        "Agent statistics" => (
            &["/observability/by_agent"],
            &[
                "agent",
                "requests",
                "local_inference_calls",
                "avg_ms",
                "failures",
            ],
        ),
        "Execution routes" => (
            &["/observability/execution_routes"],
            &[
                "route",
                "task_type",
                "complexity",
                "calls",
                "avg_ms",
                "failures",
            ],
        ),
        "Laya capture" => (
            &[
                "/observability/laya_capture_reasons",
                "/observability/laya_capture_stages",
            ],
            &["stage", "reason", "error_type", "calls", "failures"],
        ),
        "Activity" | "Agent event stream" => (
            &["/events", "/items"],
            &["seq", "kind", "agent", "action", "success", "duration_ms"],
        ),
        _ => return None,
    };
    if view == "Resident inventory"
        && !matches!(
            crate::summary::resident_inventory(response),
            "Loaded" | "Partial"
        )
    {
        return None;
    }
    let values = paths
        .iter()
        .find_map(|p| response.pointer(p).and_then(Value::as_array));
    let Some(values) = values else {
        return Some(Records {
            columns,
            values: Vec::new(),
            present: false,
        });
    };
    let values = if view == "Laya capture" && values.is_empty() {
        response
            .pointer("/observability/laya_capture_stages")
            .and_then(Value::as_array)
            .unwrap_or(values)
    } else {
        values
    };
    Some(Records {
        columns,
        values: values.iter().take(12_000).collect(),
        present: true,
    })
}

pub fn model_configuration_entries(response: &Value) -> Vec<(String, String)> {
    const MODEL_FIELDS: &[(&str, &str)] = &[
        ("models", "allow_hf_downloads"),
        ("models", "background_code"),
        ("models", "draft_code"),
        ("models", "fast_code"),
        ("models", "heavy_code"),
        ("models", "reasoning"),
        ("models", "general"),
        ("models", "opencode"),
        ("models", "vision"),
        ("models", "context_relevance_model"),
        ("models", "compression_fallback"),
        ("models", "embedding"),
        ("models", "embedding_backend"),
        ("models", "embedding_device"),
        ("models", "reranker"),
        ("models", "reranker_backend"),
        ("models", "reranker_device"),
        ("ollama", "enabled"),
        ("smart_ollama", "enabled"),
        ("llama_cpp", "mode"),
        ("llama_cpp", "fallback_to_ollama"),
        ("vision", "cloud_fallback_enabled"),
        ("vision", "cloud_provider"),
        ("openvino", "enabled"),
        ("openvino", "device_priority"),
        ("token_saving", "compress_local_input"),
        ("token_saving", "concise_local_output"),
    ];
    const EXECUTION_FIELDS: &[&str] = &[
        "context_tokens",
        "large_context_tokens",
        "max_context_tokens",
        "background_context_tokens",
        "parallel",
        "max_prompt_tokens",
        "context_reserve_tokens",
        "thinking",
        "reasoning_effort",
    ];

    fn push_scalar(entries: &mut Vec<(String, String)>, key: String, value: &Value) {
        let rendered = match value {
            Value::String(value) => value.clone(),
            Value::Bool(_) | Value::Number(_) => value.to_string(),
            Value::Array(_) => value.to_string(),
            Value::Null | Value::Object(_) => return,
        };
        entries.push((
            key,
            if rendered.is_empty() {
                "not configured".into()
            } else {
                rendered
            },
        ));
    }

    // Display-only logical ID check, not a filesystem-identity guarantee:
    // an ordinary relative namespace can also resemble a relative path.
    // Reject obvious path/URI/query data and non-identifier characters.
    fn push_primary_model(entries: &mut Vec<(String, String)>, value: &Value) {
        let Some(model) = value.as_str() else { return; };
        let obvious_uri_scheme = model.split_once(':').is_some_and(|(scheme, _)| {
            matches!(scheme.to_ascii_lowercase().as_str(), "http" | "https" | "file" | "ftp" | "sftp" | "smb" | "ssh" | "data" | "mailto")
        });
        if !model.is_empty()
            && (!model.chars().all(|c| c.is_alphanumeric() || matches!(c, '_' | '-' | '.' | ':' | '/' | '+'))
                || obvious_uri_scheme
                || model.split(['/', ':']).any(|part| !part.chars().any(|c| c.is_alphanumeric())))
        {
            return;
        }
        push_scalar(entries, "models.primary".into(), value);
    }

    // Mirror config.py's exact optional MiniCPM identity (basalt_profiles.MINICPM_MODEL)
    // for display admission only. This does not imply the candidate is qualified.
    const OPTIONAL_FAST_PLAIN_MODEL: &str = "basalt:minicpm5-15b-nvfp4-dspark-pr3129";

    fn new_execution_value_allowed(field: &str, value: &Value) -> bool {
        match field {
            "thinking" => value.is_boolean(),
            // model_policy.py accepts these configured tier effort values.
            // xhigh is a request override, not a configured tier effort.
            "reasoning_effort" => value.as_str().is_some_and(|effort| {
                matches!(effort.to_ascii_lowercase().as_str(), "none" | "low" | "medium" | "high" | "max")
            }),
            _ => value.as_u64().is_some(),
        }
    }

    let Some(config) = response.get("config").and_then(Value::as_object) else {
        return Vec::new();
    };
    let mut entries = Vec::new();
    if let Some(value) = config.get("models").and_then(|value| value.get("primary")) {
        push_primary_model(&mut entries, value);
    }
    if let Some(routing) = config.get("routing").and_then(Value::as_object) {
        if let Some(value) = routing.get("fast_plain_text_model") {
            if value.as_str().is_some_and(|model| model.is_empty() || model == OPTIONAL_FAST_PLAIN_MODEL) {
                push_scalar(&mut entries, "routing.fast_plain_text_model".into(), value);
            }
        } else if response["success"] == true {
            // This opt-in key is absent in defaults; absence in a returned
            // routing table is the ordinary not-configured state.
            push_scalar(&mut entries, "routing.fast_plain_text_model".into(), &Value::String(String::new()));
        }
    }
    for (section, field) in MODEL_FIELDS {
        if let Some(value) = config.get(*section).and_then(|value| value.get(*field)) {
            push_scalar(&mut entries, format!("{section}.{field}"), value);
        }
    }
    for profile in ["background", "fast", "smart", "generic", "opencode", "vision"] {
        for field in EXECUTION_FIELDS {
            if let Some(value) = config
                .get("model_execution")
                .and_then(|value| value.get(profile))
                .and_then(|value| value.get(*field))
            {
                if matches!(profile, "generic" | "vision") && !new_execution_value_allowed(field, value) {
                    continue;
                }
                push_scalar(
                    &mut entries,
                    format!("model_execution.{profile}.{field}"),
                    value,
                );
            }
        }
    }
    if let Some(models) = config
        .get("llama_cpp")
        .and_then(|value| value.get("models"))
        .and_then(Value::as_object)
    {
        for (model, route) in models.iter().take(128) {
            if let Some(value) = route.get("served_model") {
                push_scalar(
                    &mut entries,
                    format!("llama_cpp.models.{model}.served_model"),
                    value,
                );
            }
            if let Some(value) = route.get("context_length") {
                push_scalar(
                    &mut entries,
                    format!("llama_cpp.models.{model}.context_length"),
                    value,
                );
            }
        }
    }
    entries
}

pub fn workspace_review(response: &Value) -> Option<Value> {
    let workspaces = response.get("workspaces")?.as_array()?;
    Some(json!({
        "_desktop_modal": "rag_workspace_review",
        "review_scope": "Read-only inventory. Unknown status is not proof of a missing workspace. No cleanup is proposed or performed.",
        "workspaces": workspaces,
    }))
}

pub fn workspace_availability(item: &Value) -> &'static str {
    match item["root_available"].as_bool() {
        Some(true) => "available",
        Some(false) => "missing",
        None if item["root"].as_str().is_some_and(|root| !root.is_empty()) => "unverified",
        None => "unknown",
    }
}

pub fn workspace_matches_availability(item: &Value, filter: &str) -> bool {
    filter.is_empty() || workspace_availability(item) == filter
}

pub fn selection_id<'a>(view: &str, item: &'a Value) -> Option<&'a str> {
    let key = match view {
        "Requests" | "Active requests" => "request_id",
        "Recovery journal" => "request_id",
        "Trace index" => "trace_id",
        "Tasks" | "Run history" => "task_id",
        "Async jobs" | "Scheduler queue" | "Scheduler running" => "job_id",
        "Work orders" => "work_id",
        "Plans" => "id",
        "Ollama management" => "name",
        "File leases" => "lease_id",
        "Worktrees" => "worktree",
        _ => return None,
    };
    item.get(key)?.as_str().filter(|id| !id.trim().is_empty())
}

pub fn recovery_request_id(item: &Value) -> Option<&str> {
    let id = item["request_id"].as_str()?;
    if item.get("request_id_exact").and_then(Value::as_bool) == Some(false) {
        return None;
    }
    let visible_ascii = (1..=128).contains(&id.len())
        && id
            .bytes()
            .all(|byte| (0x21..=0x7e).contains(&byte));
    if !visible_ascii {
        return None;
    }
    let lower = id.to_ascii_lowercase();
    let is_mask = matches!(
        lower.as_str(),
        "redacted" | "<redacted>" | "[redacted]" | "<path>" | "[path]" | "<request_id>" | "<id>" | "..."
    ) || lower.contains("<redacted>")
        || lower.contains("[redacted]");
    (!is_mask).then_some(id)
}

pub fn can_retry_async_job(item: &Value) -> bool {
    matches!(item["action"].as_str(), Some("review" | "review_diff"))
        && item["state"] == "failed"
        && item["error_code"] == "scheduler_queue_full"
        && item["safe_to_retry"] == true
        && item["outcome_unknown"] != true
}

pub fn event_matches(event: &Value, kind_filter: &str) -> bool {
    kind_filter.is_empty() || event.get("kind").and_then(Value::as_str) == Some(kind_filter)
}

pub fn event_matches_filters(
    event: &Value,
    kind_filter: &str,
    severity_filter: &str,
    source_filter: &str,
) -> bool {
    if !event_matches(event, kind_filter) {
        return false;
    }
    let severity_text = ["kind", "event_type", "status"]
        .into_iter()
        .filter_map(|key| event[key].as_str())
        .collect::<Vec<_>>()
        .join(" ")
        .to_ascii_lowercase();
    let status_failure = event["status_code"]
        .as_f64()
        .is_some_and(|status| status >= 400.0);
    let severity = if event["success"] == false
        || status_failure
        || ["fail", "error", "crash", "reject"]
            .iter()
            .any(|needle| severity_text.contains(needle))
    {
        "failure"
    } else if ["warn", "retry", "degrad", "stale"]
        .iter()
        .any(|needle| severity_text.contains(needle))
    {
        "warning"
    } else if event["success"] == true {
        "success"
    } else {
        "info"
    };
    if !severity_filter.is_empty() && severity != severity_filter {
        return false;
    }
    let source = ["agent", "kind", "event_type", "action", "stage", "model"]
        .into_iter()
        .filter_map(|key| event[key].as_str())
        .collect::<Vec<_>>()
        .join(" ")
        .to_ascii_lowercase();
    source_filter.is_empty() || source.contains(&source_filter.trim().to_ascii_lowercase())
}

pub fn preprocessing_status_stale(snapshot: &Value) -> bool {
    let status = &snapshot["dependency_status"]["preprocessing.status"];
    snapshot["snapshot_stale"] == true || status["stale"] == true || status["degraded"] == true
}

pub fn project_state(project: &Value) -> &'static str {
    let status = project["status"].as_str().unwrap_or_default();
    if project["root_available"] == false || status == "missing" {
        "missing"
    } else if project["paused"] == true || status == "paused" {
        "paused"
    } else if project["waiting"] == true || status == "waiting" {
        "waiting"
    } else if matches!(status, "running" | "indexing") {
        "running"
    } else if matches!(status, "queued" | "pending") {
        "queued"
    } else if status == "degraded" {
        "degraded"
    } else if status == "unavailable" {
        "unavailable"
    } else if status == "stale" {
        "stale"
    } else if matches!(status, "error" | "failed") {
        "error"
    } else if (status.is_empty() && project["phase"] == "complete")
        || matches!(status, "complete" | "completed" | "ready")
    {
        "ready"
    } else if status.is_empty()
        && project["last_error"]
            .as_str()
            .is_some_and(|error| !error.is_empty())
    {
        "error"
    } else {
        "unknown"
    }
}

pub fn project_current_detail(project: &Value) -> Option<(&'static str, &str)> {
    let nonempty = |key| {
        project[key]
            .as_str()
            .filter(|value| !value.trim().is_empty())
    };
    let active_error_code = || {
        ["error_code", "error_class"].into_iter().filter_map(nonempty).find(|code| {
            code.len() <= 64 && code.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
        })
    };
    match project_state(project) {
        "paused" if matches!(project["status"].as_str(), Some("error" | "failed")) => {
            active_error_code().map(|detail| ("Last indexing error", detail))
        }
        "error" => active_error_code().or_else(|| nonempty("last_error_short"))
            .or_else(|| nonempty("active_detail"))
            .or_else(|| nonempty("last_error"))
            .map(|detail| ("Last indexing error", detail)),
        "waiting" => nonempty("waiting_reason")
            .or_else(|| nonempty("active_detail"))
            .map(|detail| ("Waiting", detail)),
        "running" | "degraded" | "unavailable" | "stale" => {
            nonempty("active_detail").map(|detail| ("", detail))
        }
        _ => None,
    }
}

pub fn project_group_identity(project: &Value) -> Option<String> {
    ["git_common_dir", "canonical_root", "root"]
        .iter()
        .filter_map(|key| project[*key].as_str())
        .find(|value| !value.trim().is_empty())
        .map(|identity| identity.replace('\\', "/").trim_end_matches('/').to_owned())
}

pub fn group_project_rows(projects: Vec<Value>, grouped: bool) -> Vec<Vec<Value>> {
    if !grouped {
        return projects.into_iter().map(|project| vec![project]).collect();
    }
    let mut groups = std::collections::BTreeMap::<String, Vec<Value>>::new();
    for (index, project) in projects.into_iter().enumerate() {
        groups
            .entry(
                project_group_identity(&project).unwrap_or_else(|| format!("unidentified-{index}")),
            )
            .or_default()
            .push(project);
    }
    let mut groups: Vec<_> = groups.into_values().collect();
    for group in &mut groups {
        group.sort_by(|a, b| {
            project_priority(a)
                .cmp(&project_priority(b))
                .then_with(|| compare_project_rows(a, b, "name"))
        });
    }
    groups
}

pub fn project_page_range(total: usize, page: usize, page_size: usize) -> std::ops::Range<usize> {
    let page_size = page_size.max(1);
    let last_page = total.saturating_sub(1) / page_size;
    let start = page.min(last_page) * page_size;
    start..start.saturating_add(page_size).min(total)
}

pub fn sort_project_groups(groups: &mut [Vec<Value>], sort: &str) {
    groups.sort_by(|a, b| match (a.first(), b.first()) {
        (Some(a), Some(b)) => compare_project_rows(a, b, sort),
        (Some(_), None) => std::cmp::Ordering::Less,
        (None, Some(_)) => std::cmp::Ordering::Greater,
        (None, None) => std::cmp::Ordering::Equal,
    });
}

fn compare_project_rows(a: &Value, b: &Value, sort: &str) -> std::cmp::Ordering {
    let order = match sort {
        "name" => std::cmp::Ordering::Equal,
        "progress" => compare_optional_desc(
            a["overall_progress_pct"].as_f64(),
            b["overall_progress_pct"].as_f64(),
        ),
        "recent" => compare_optional_desc(
            a.get("updated_at")
                .and_then(Value::as_f64)
                .or_else(|| a["last_complete_at"].as_f64()),
            b.get("updated_at")
                .and_then(Value::as_f64)
                .or_else(|| b["last_complete_at"].as_f64()),
        ),
        _ => project_priority(a).cmp(&project_priority(b)),
    };
    order.then_with(|| {
        a["project"]
            .as_str()
            .unwrap_or_default()
            .cmp(b["project"].as_str().unwrap_or_default())
    })
}

fn project_priority(project: &Value) -> u8 {
    match project_state(project) {
        "missing" => 0,
        "error" => 1,
        "degraded" | "unavailable" => 2,
        "running" => 3,
        "waiting" => 4,
        "queued" => 5,
        "paused" => 6,
        "ready" => 7,
        _ => 8,
    }
}

fn compare_optional_desc(a: Option<f64>, b: Option<f64>) -> std::cmp::Ordering {
    match (
        a.filter(|value| value.is_finite()),
        b.filter(|value| value.is_finite()),
    ) {
        (Some(a), Some(b)) => b.partial_cmp(&a).unwrap_or(std::cmp::Ordering::Equal),
        (Some(_), None) => std::cmp::Ordering::Less,
        (None, Some(_)) => std::cmp::Ordering::Greater,
        (None, None) => std::cmp::Ordering::Equal,
    }
}

pub fn field<'a>(item: &'a Value, name: &str) -> &'a Value {
    item.get(name)
        .filter(|v| !v.is_null())
        .or_else(|| match name {
            "goal" => item.pointer("/contract/goal"),
            "tokens_used" => item.pointer("/checkpoint/state_data/tokens_used"),
            "status" => item.get("state"),
            _ => None,
        })
        .unwrap_or(&Value::Null)
}

pub fn request_matches(item: &Value, status: &str, action: &str) -> bool {
    if !action.is_empty() && item["action"].as_str() != Some(action) {
        return false;
    }
    let outcome_unknown = item["error_type"] == "outcome_unknown";
    let code = item["status_code"].as_u64();
    match status {
        "failed" => {
            !outcome_unknown
                && (item["success"].as_bool() == Some(false) || code.is_some_and(|n| n >= 400))
        }
        "outcome_unknown" => outcome_unknown,
        "2xx" => code.is_some_and(|n| (200..300).contains(&n)),
        "4xx" => code.is_some_and(|n| (400..500).contains(&n)),
        "5xx" => code.is_some_and(|n| (500..600).contains(&n)),
        _ => true,
    }
}

pub fn request_outcome_label(item: &Value) -> &'static str {
    let code = item["status_code"].as_u64();
    let success = item["success"].as_bool();
    let outcome_unknown = item["error_type"] == "outcome_unknown";
    let failed =
        !outcome_unknown && (success == Some(false) || code.is_some_and(|status| status >= 400));
    if outcome_unknown {
        "Outcome unknown"
    } else if failed {
        "Failed"
    } else if success == Some(true) {
        "Succeeded"
    } else {
        "Result unreported"
    }
}

pub fn request_outcome(item: &Value) -> String {
    let label = request_outcome_label(item);
    match item["status_code"].as_u64() {
        Some(status) => format!("{label} · HTTP {status}"),
        None if item["success"].is_boolean() => format!("{label} · HTTP status unknown"),
        None => label.to_owned(),
    }
}

#[derive(Default)]
pub(crate) struct RequestFields {
    pub model: String,
    pub project: String,
    pub agent: String,
    pub route: String,
}

impl RequestFields {
    pub fn active_count(&self) -> usize {
        [&self.model, &self.project, &self.agent, &self.route]
            .into_iter()
            .filter(|value| !value.trim().is_empty())
            .count()
    }

    // Prepare the search terms once per loaded page, outside the row loop.
    pub fn predicate(&self) -> impl Fn(&Value) -> bool {
        let [model, project, agent, route] = [&self.model, &self.project, &self.agent, &self.route]
            .map(|value| value.trim().to_lowercase());
        move |row| {
            let contains = |key: &str, term: &str| {
                term.is_empty() || row[key].as_str().is_some_and(|s| s.to_lowercase().contains(term))
            };
            contains("model", &model)
                && (contains("project", &project) || contains("root", &project))
                && contains("agent", &agent)
                && (contains("route", &route) || contains("action", &route))
        }
    }
}

pub fn request_period_matches(item: &Value, period: &str, now_epoch_seconds: f64) -> bool {
    let window_seconds = match period {
        "" => return true,
        "3600" => 3600.0,
        "86400" => 86_400.0,
        "604800" => 604_800.0,
        "2592000" => 2_592_000.0,
        _ => return false,
    };
    item.get("created_at")
        .and_then(Value::as_f64)
        .or_else(|| {
            item.get("created_at")
                .and_then(Value::as_i64)
                .map(|value| value as f64)
        })
        .is_some_and(|created_at| created_at >= now_epoch_seconds - window_seconds)
}

pub fn endpoint_value(key: &str, value: &Value) -> String {
    let missing = || "—".to_owned();
    match key {
        "type" => match value.as_str() {
            Some("endpoint") => "HTTP".into(),
            Some("mcp") => "MCP".into(),
            _ => missing(),
        },
        "success_rate" => value.as_f64()
            .filter(|rate| (0.0..=100.0).contains(rate))
            .map_or_else(missing, |rate| format!("{rate:.1}%")),
        "p50_ms" | "p95_ms" | "p99_ms" => value.as_f64()
            .filter(|ms| ms.is_finite() && *ms >= 0.0)
            .map_or_else(missing, |ms| format!("{ms:.1}")),
        "calls" | "fail_calls" => value.as_u64().map_or_else(missing, |n| n.to_string()),
        _ if value.is_null() => missing(),
        _ => display(value),
    }
}

fn valid_unknown_outcome_count(calls: Option<u64>, unknown_calls: Option<u64>) -> Option<u64> {
    calls.zip(unknown_calls).and_then(|(total, unknown)| (unknown > 0 && unknown <= total).then_some(unknown))
}

/// The backend's success percentage intentionally excludes unknown outcomes.
pub fn endpoint_unknown_outcomes(item: &Value) -> Option<u64> {
    valid_unknown_outcome_count(item["calls"].as_u64(), item["unknown_calls"].as_u64())
}

fn endpoint_has_observed_calls(calls: Option<u64>) -> bool {
    calls.is_some_and(|count| count > 0)
}

pub fn endpoint_latency_value(key: &str, item: &Value) -> Option<String> {
    if !endpoint_has_observed_calls(item["calls"].as_u64()) {
        return None;
    }
    let ms = field(item, key).as_f64().filter(|ms| ms.is_finite() && *ms >= 0.0)?;
    let lower_bound = item["latency_lower_bounds"]
        .as_array()
        .is_some_and(|keys| keys.iter().any(|entry| entry.as_str() == Some(key)));
    let symbol = if lower_bound { "≥" } else { "≈" };
    Some(format!("{symbol}{ms:.1}"))
}

pub fn endpoint_row_value(key: &str, item: &Value) -> String {
    if matches!(key, "p50_ms" | "p95_ms" | "p99_ms") {
        endpoint_latency_value(key, item).unwrap_or_else(|| "—".into())
    } else {
        endpoint_value(key, field(item, key))
    }
}

pub fn endpoint_matches(item: &Value, scope: &str) -> bool {
    match scope {
        "active" => endpoint_has_observed_calls(item["calls"].as_u64()),
        "unused" => item["calls"].as_u64() == Some(0),
        "slow" | "failing" => item["issues"].as_array().is_some_and(|issues| {
            issues
                .iter()
                .any(|issue| issue.as_str() == Some(scope))
        }),
        _ => true,
    }
}

pub fn endpoint_type_matches(item: &Value, kind: &str) -> bool {
    kind == "all" || item["type"].as_str() == Some(kind)
}

fn endpoint_benchmark_rows<'a>(response: &'a Value, kind: &str, scope: &str, filter: &str) -> Vec<&'a Value> {
    let scope = match scope {
        "all" | "active" | "slow" | "failing" => scope,
        "unused" => return Vec::new(),
        _ => "active",
    };
    let Some(mut rows) = records("Endpoint analytics", response).map(|records| records.values)
    else {
        return Vec::new();
    };
    let needle = filter.to_lowercase();
    // Catalog rows without a call carry zero percentile placeholders. They
    // belong in the unused inventory, not either measured ranking.
    rows.retain(|item| endpoint_matches(item, "active") && endpoint_matches(item, scope)
        && endpoint_type_matches(item, kind)
        && (needle.is_empty() || item.to_string().to_lowercase().contains(&needle)));
    rows
}

pub fn endpoint_latency_rows<'a>(response: &'a Value, kind: &str, scope: &str, filter: &str) -> Vec<&'a Value> {
    let mut rows = endpoint_benchmark_rows(response, kind, scope, filter);
    rows.retain(|item| {
        item["p95_ms"]
            .as_f64()
            .is_some_and(|value| value.is_finite() && value >= 0.0)
    });
    sort_records(&mut rows, "p95_ms", true);
    rows.truncate(5);
    rows
}

pub fn endpoint_traffic_rows<'a>(response: &'a Value, kind: &str, scope: &str, filter: &str) -> Vec<&'a Value> {
    let mut rows = endpoint_benchmark_rows(response, kind, scope, filter);
    sort_records(&mut rows, "calls", true);
    rows.truncate(5);
    rows
}

pub fn sort_records(values: &mut [&Value], key: &str, descending: bool) {
    use std::cmp::Ordering;
    values.sort_by(|a, b| {
        let a = field(a, key);
        let b = field(b, key);
        match (a.is_null(), b.is_null()) {
            (true, true) => Ordering::Equal,
            (true, false) => Ordering::Greater,
            (false, true) => Ordering::Less,
            _ => {
                let order = match (a.as_f64(), b.as_f64()) {
                    (Some(a), Some(b)) => a.total_cmp(&b),
                    _ => display(a).to_lowercase().cmp(&display(b).to_lowercase()),
                };
                if descending {
                    order.reverse()
                } else {
                    order
                }
            }
        }
    });
}

pub fn trace_matches(item: &Value, query: &str) -> bool {
    let query = query.trim().to_lowercase();
    query.is_empty()
        || [
            "trace_id",
            "request_id",
            "action",
            "source",
            "kind",
            "project",
            "agent",
            "model",
            "error_type",
            "error",
        ]
        .iter()
        .filter_map(|field| item.get(field))
        .filter(|value| !value.is_null())
        .any(|value| display(value).to_lowercase().contains(&query))
}

pub fn sort_trace_records(values: &mut [&Value], mode: &str) {
    let time = |item: &Value| {
        item["updated_at"]
            .as_f64()
            .or_else(|| item["created_at"].as_f64())
            .unwrap_or(0.0)
    };
    values.sort_by(|a, b| {
        let latest = || time(b).total_cmp(&time(a));
        match mode {
            "oldest" => time(a).total_cmp(&time(b)),
            "action" => display(&a["action"])
                .to_lowercase()
                .cmp(&display(&b["action"]).to_lowercase())
                .then_with(latest),
            "duration" => {
                // The trace API uses the finished timestamp for completed calls.
                // A later metadata update is not additional execution time.
                let duration = |item: &Value| {
                    item["duration_ms"].as_f64().filter(|n| n.is_finite() && *n >= 0.0)
                };
                match (duration(a), duration(b)) {
                    (Some(left), Some(right)) => right.total_cmp(&left).then_with(latest),
                    (Some(_), None) => std::cmp::Ordering::Less,
                    (None, Some(_)) => std::cmp::Ordering::Greater,
                    (None, None) => latest(),
                }
            }
            "state" => {
                let state = |item: &Value| {
                    item["state"].as_str().filter(|s| !s.trim().is_empty())
                        .or_else(|| item["status"].as_str().filter(|s| !s.trim().is_empty()))
                        .map(str::to_lowercase)
                };
                match (state(a), state(b)) {
                    (Some(left), Some(right)) => left.cmp(&right).then_with(latest),
                    (Some(_), None) => std::cmp::Ordering::Less,
                    (None, Some(_)) => std::cmp::Ordering::Greater,
                    (None, None) => latest(),
                }
            }
            _ => latest(),
        }
    });
}

/// Numeric timestamps in the canonical inventories are Unix seconds. Keep the
/// exact value in hover/technical data; present a readable relative time in rows.
pub fn relative_time(field: &str, value: &Value, now: Option<f64>) -> Option<String> {
    localized_relative_time(crate::settings::Locale::English, field, value, now)
}

pub fn localized_relative_time(
    locale: crate::settings::Locale,
    field: &str,
    value: &Value,
    now: Option<f64>,
) -> Option<String> {
    if !matches!(
        field,
        "created_at"
            | "updated_at"
            | "started_at"
            | "expires_at"
            | "last_seen"
            | "last_used_at"
            | "timestamp"
            | "last_verified_at"
            | "modified_at"
    ) {
        return None;
    }
    let observed = value.as_f64()?;
    let delta = now? - observed;
    if !delta.is_finite() || delta.abs() > u64::MAX as f64 {
        return None;
    }
    let seconds = delta.abs() as u64;
    if seconds < 1 {
        return Some(match locale {
            crate::settings::Locale::Czech => "Právě teď",
            crate::settings::Locale::English => "Just now",
        }.into());
    }
    let (amount, unit) = match seconds {
        0..60 => (seconds, "sec"),
        60..3600 => (seconds / 60, "min"),
        3600..86400 => (seconds / 3600, "hr"),
        _ => (seconds / 86400, "days"),
    };
    if locale == crate::settings::Locale::Czech {
        let unit = match unit {
            "sec" => "s",
            "min" => "min",
            "hr" => "h",
            _ if delta >= 0.0 && amount == 1 => "dnem",
            _ if delta >= 0.0 => "dny",
            _ if amount == 1 => "den",
            _ if amount <= 4 => "dny",
            _ => "dní",
        };
        let prefix = if delta < 0.0 { "Za" } else { "Před" };
        return Some(format!("{prefix} {amount} {unit}"));
    }
    let unit = if amount == 1 && unit == "days" {
        "day"
    } else {
        unit
    };
    Some(if delta < 0.0 {
        format!("In {amount} {unit}")
    } else {
        format!("{amount} {unit} ago")
    })
}

pub fn display(value: &Value) -> String {
    match value {
        Value::Null => "Unavailable".into(),
        Value::String(s) => s.clone(),
        _ => value.to_string(),
    }
}

pub fn board_columns(response: &Value) -> Option<Vec<(&str, &[Value])>> {
    let columns = response.get("columns")?.as_object()?;
    let mut result = Vec::new();
    for state in [
        "planned",
        "ready",
        "in_progress",
        "blocked",
        "source_ready",
        "done",
    ] {
        if let Some(items) = columns.get(state) {
            result.push((state, items.as_array()?.as_slice()));
        }
    }
    if result.len() != columns.len() {
        for (state, items) in columns {
            if !result.iter().any(|(key, _)| *key == state.as_str()) {
                result.push((state.as_str(), items.as_array()?.as_slice()));
            }
        }
    }
    Some(result)
}

pub fn progress(response: &Value) -> Option<(usize, usize, usize)> {
    let columns = board_columns(response)?;
    let total = columns.iter().map(|(_, cards)| cards.len()).sum();
    let declared = columns
        .iter()
        .filter(|(state, _)| *state == "done")
        .map(|(_, cards)| cards.len())
        .sum();
    let verified = columns
        .iter()
        .filter(|(state, _)| *state == "done")
        .flat_map(|(_, cards)| cards.iter())
        .filter(|card| card["verified"].as_bool() == Some(true))
        .count();
    Some((total, declared, verified))
}

pub fn live_event_gap(
    requested_after: i64,
    oldest: i64,
    first_returned: Option<i64>,
) -> Option<(i64, i64)> {
    let first_available = first_returned.filter(|seq| *seq > 0).unwrap_or(oldest);
    let missing_start = requested_after.saturating_add(1);
    let missing_end = first_available.saturating_sub(1);
    (missing_end >= missing_start && missing_end > 0).then_some((missing_start, missing_end))
}

// merge_events retains unique sequence numbers in ascending order. Only
// dismiss a reported gap after all missing rows survived the local limits.
pub fn remaining_activity_gap(gap: Option<(i64, i64)>, retained: &[Value]) -> Option<(i64, i64)> {
    let (mut first, mut last) = gap?;
    for seq in retained.iter().filter_map(|row| row["seq"].as_i64()) {
        if seq == first {
            if first == last {
                return None;
            }
            first += 1;
        }
    }
    for seq in retained.iter().rev().filter_map(|row| row["seq"].as_i64()) {
        if seq == last {
            if first == last {
                return None;
            }
            last -= 1;
        }
    }
    Some((first, last))
}

pub fn merge_events(buffer: &mut Vec<Value>, incoming: &[Value], limit: usize) {
    use std::collections::BTreeSet;
    let mut ids: BTreeSet<i64> = buffer.iter().filter_map(|v| v["seq"].as_i64()).collect();
    for event in incoming {
        if let Some(id) = event["seq"].as_i64() {
            if ids.insert(id) {
                buffer.push(event.clone());
            }
        }
    }
    buffer.sort_by_key(|v| v["seq"].as_i64().unwrap_or_default());
    if buffer.len() > limit {
        buffer.drain(..buffer.len() - limit);
    }
    let mut bytes = 0usize;
    let retained = buffer
        .iter()
        .rev()
        .take_while(|event| {
            bytes = bytes.saturating_add(event.to_string().len());
            bytes <= 8_000_000
        })
        .count();
    if retained < buffer.len() {
        buffer.drain(..buffer.len() - retained);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn telemetry_outcome_uses_model_attempt_status_without_inferencing_from_transport() {
        use crate::settings::Locale;

        for (locale, expected) in [
            (Locale::English, ["Model succeeded", "Model failed", "Model result unknown", "Succeeded", "Failed", "Outcome unknown"]),
            (Locale::Czech, ["Model uspěl", "Model selhal", "Výsledek modelu neznámý", "Uspělo", "Selhalo", "Výsledek neznámý"]),
        ] {
            let attempt = |attempt_status: &str, success: bool, transport: bool| json!({
                "event_type":"stage",
                "stage":"inference_attempt",
                "attempt_status":attempt_status,
                "success":success,
                "attempt_transport_success":transport,
            });
            assert_eq!(telemetry_outcome(locale, &attempt("success", false, false)), expected[0]);
            assert_eq!(telemetry_outcome(locale, &attempt("failure", true, true)), expected[1]);
            assert_eq!(telemetry_outcome(locale, &attempt("unknown", false, false)), expected[2]);
            assert_eq!(telemetry_outcome(locale, &attempt("unrecognized", true, false)), expected[2]);
            assert_eq!(telemetry_outcome(locale, &json!({"success":true})), expected[3]);
            assert_eq!(telemetry_outcome(locale, &json!({"success":false})), expected[4]);
            assert_eq!(telemetry_outcome(locale, &json!({})), expected[5]);
        }
    }

    #[test]
    fn column_labels_follow_locale_and_keep_unknown_field_fallback() {
        assert_eq!(
            localized_column_label(crate::settings::Locale::Czech, "duration_ms"),
            "Doba trvání (ms)"
        );
        assert_eq!(
            localized_column_label(crate::settings::Locale::English, "duration_ms"),
            "Duration (ms)"
        );
        assert_eq!(
            localized_column_label(crate::settings::Locale::Czech, "future_metric_id"),
            "Future metric ID"
        );

        const STATIC_TABLE_FIELDS: &str = concat!(
            "action active_count active_detail age_ms agent attempts avg_load_ms avg_ms branch ",
            "cache_hit_rate calls canonical_root capacity chunks class code_index_files command ",
            "complexity component confidence configured_context_tokens configured_max_context_tokens context_length context_tokens_avoided_est count ",
            "cpu_offload_fraction created_at cwd detail documents duration_ms duration_seconds ",
            "embedding_model error error_class error_type eta_str event_type events expires_at ",
            "failures file_cards file_revision files fingerprint git_common_dir goal gpu_fraction ",
            "hashed_files head id incident_id is_worktree job_id key kind last_error_short ",
            "last_seen last_verified_at layer lease_id lifecycle local_inference_calls max_ctx ",
            "model modified_at name num_ctx object operation operation_class outcome ",
            "overall_progress_pct owned_by owner p50_ms p95_ms p99_ms parallel_limit ",
            "parameter_size path paused pending_file_card_enrichment phase ",
            "phase_progress_measured phase_progress_pct pid progress_age_seconds project ",
            "prompt_budget_tokens provenance purpose quantization queue_length rag_chunked_files ",
            "rag_chunks rag_files rag_indexed_files reason record_id recovered_count ",
            "redacted_message registration_status repository_root request_id requests resolved ",
            "retryable_count root root_availability root_available route running safe_message scope ",
            "seq service_ms session_id size_bytes size_gb source speed_str stage started_at state ",
            "status status_code success success_rate task_id task_type think tier timeout_seconds ",
            "timestamp title tokens_used trace_id type updated_at version vram_bytes vram_mb ",
            "wait_ms wait_reason waiting waiting_reason work_id workspace"
        );
        let fields = STATIC_TABLE_FIELDS.split_whitespace().collect::<Vec<_>>();
        assert_eq!(fields.len(), 149);
        for field in fields {
            assert!(
                czech_column_label(field).is_some(),
                "missing Czech label: {field}"
            );
        }
    }

    #[test]
    fn agent_event_stream_compact_columns_fit_500_points_in_both_locales_and_keep_row_detail() {
        use crate::settings::Locale;

        let response = json!({
            "events": [{
                "seq": 41,
                "kind": "task.checkpoint",
                "created_at": 1_701_234_000.0,
                "success": false,
                "agent": "Primary Agent with a long display name",
                "action": "local_ai_task with a long action description",
                "duration_ms": 142,
            }]
        });
        let table = records("Agent event stream", &response).unwrap();
        assert_eq!(
            table.columns,
            &["seq", "kind", "agent", "action", "success", "duration_ms"]
        );
        assert_eq!(table.values[0]["agent"], "Primary Agent with a long display name");
        assert_eq!(table.values[0]["action"], "local_ai_task with a long action description");
        assert_eq!(table.values[0]["duration_ms"], 142);
        assert_eq!(
            telemetry_outcome(Locale::English, table.values[0]),
            "Failed"
        );
        assert_eq!(
            telemetry_outcome(Locale::Czech, table.values[0]),
            "Selhalo"
        );

        let compact_width = AGENT_EVENT_STREAM_COMPACT_COLUMNS
            .iter()
            .map(|column| agent_event_stream_compact_column_width(column).unwrap())
            .sum::<f32>()
            + 6.0 * (AGENT_EVENT_STREAM_COMPACT_COLUMNS.len() - 1) as f32;
        assert!(compact_width <= 500.0, "compact width was {compact_width}");
        for (locale, expected) in [
            (
                Locale::English,
                ["Sequence", "Kind", "Created at", "Success"],
            ),
            (
                Locale::Czech,
                ["Pořadí", "Druh", "Vytvořeno", "Úspěch"],
            ),
        ] {
            let labels = AGENT_EVENT_STREAM_COMPACT_COLUMNS
                .iter()
                .map(|column| localized_column_label(locale, column))
                .collect::<Vec<_>>();
            assert_eq!(labels, expected.into_iter().map(str::to_owned).collect::<Vec<_>>());
        }
    }

    #[test]
    fn execution_profile_distinguishes_declared_context_and_conservative_preview() {
        use crate::settings::Locale;
        let response = json!({"model_execution":{"models":[{"model":"basalt:fixture",
            "configured_context_tokens":65536,"configured_large_context_tokens":131072,
            "configured_max_context_tokens":262144,"configured_runtime_context_limit_tokens":262144,
            "num_ctx":16384,"max_ctx":65536,"admitted_context_tokens":null}]},
            "loaded_model_details":[{"name":"basalt:fixture","context_length":131072}]});
        let profile = records("Execution profiles", &response).unwrap();
        assert_eq!(profile.values.len(), 1);
        assert_eq!(&profile.columns[3..9], &[
            "configured_context_tokens", "configured_large_context_tokens",
            "configured_max_context_tokens", "configured_runtime_context_limit_tokens",
            "num_ctx", "max_ctx",
        ]);
        let row = profile.values[0];
        assert_eq!(row["configured_context_tokens"], 65536);
        assert_eq!(row["configured_large_context_tokens"], 131072);
        assert_eq!(row["configured_max_context_tokens"], 262144);
        assert_eq!(row["configured_runtime_context_limit_tokens"], 262144);
        assert_eq!(row["num_ctx"], 16384);
        assert_eq!(row["max_ctx"], 65536);
        assert!(row["admitted_context_tokens"].is_null());
        assert_eq!(records("Resident inventory", &response).unwrap().values[0]["context_length"], 131072);
        assert_eq!(localized_column_label(Locale::English, "configured_context_tokens"), "Configured default");
        assert_eq!(localized_column_label(Locale::English, "configured_large_context_tokens"), "Configured large");
        assert_eq!(localized_column_label(Locale::Czech, "configured_large_context_tokens"), "Nastavený velký kontext");
        assert_eq!(localized_column_label(Locale::Czech, "configured_max_context_tokens"), "Nastavené maximum");
        assert_eq!(localized_column_label(Locale::English, "configured_runtime_context_limit_tokens"), "Configured runtime cap");
        assert_eq!(localized_column_label(Locale::Czech, "configured_runtime_context_limit_tokens"), "Nastavený limit runneru");
        assert_eq!(localized_column_label(Locale::English, "num_ctx"), "Conservative context");
        assert_eq!(localized_column_label(Locale::Czech, "max_ctx"), "Konzervativní maximum");
        // Missing fields in older/unavailable snapshots remain missing.
        let prior = json!({"model_execution":{"models":[{"num_ctx":16384,"max_ctx":65536}]}});
        let old = records("Execution profiles", &prior).unwrap();
        assert!(old.values[0].get("configured_context_tokens").is_none());
        assert!(old.values[0].get("configured_large_context_tokens").is_none());
        assert!(old.values[0].get("configured_runtime_context_limit_tokens").is_none());
        let no_limit = json!({"model_execution":{"models":[{"configured_context_tokens":65536,
            "configured_large_context_tokens":131072,"configured_max_context_tokens":262144,
            "configured_runtime_context_limit_tokens":null,"num_ctx":16384,"max_ctx":65536,
            "admitted_context_tokens":null}]}});
        let row = records("Execution profiles", &no_limit).unwrap().values[0];
        assert!(row["configured_runtime_context_limit_tokens"].is_null());
        assert!(row["admitted_context_tokens"].is_null());
        assert_eq!(row["configured_large_context_tokens"], 131072);
    }

    #[test]
    fn selection_uses_view_specific_identity() {
        let item = json!({"trace_id":"trace_a","request_id":"request_a","task_id":"task_a","job_id":"job_a","lease_id":"lease_a"});
        assert_eq!(selection_id("Tasks", &item), Some("task_a"));
        assert_eq!(selection_id("Trace index", &item), Some("trace_a"));
        assert_eq!(selection_id("Requests", &item), Some("request_a"));
        assert_eq!(selection_id("Async jobs", &item), Some("job_a"));
        assert_eq!(selection_id("File leases", &item), Some("lease_a"));
        assert_eq!(selection_id("Work orders", &item), None);
        assert_eq!(selection_id("Memory", &item), None);
    }
    #[test]
    fn worktree_row_selects_the_git_inventory_path_only() {
        let response = json!({"worktrees":[{"worktree":"C:/Project/demo","branch":"master","path":"wrong"}]});
        let table = records("Worktrees", &response).unwrap();
        assert_eq!(table.columns[0], "worktree");
        assert_eq!(selection_id("Worktrees", table.values[0]), Some("C:/Project/demo"));
        assert_eq!(selection_id("Worktrees", &json!({"branch":"master"})), None);
    }

    #[test]
    fn semaphore_and_lease_tables_use_canonical_shapes() {
        let response = json!({"semaphores":{"gpu":{"name":"gpu","capacity":1}}});
        assert_eq!(records("Semaphores", &response).unwrap().values.len(), 1);
        assert!(!records("Semaphores", &json!({})).unwrap().present);
        let leases = json!({"leases":[{"lease_id":"lease_a","owner":"writer"}]});
        assert_eq!(
            records("File leases", &leases).unwrap().values[0]["owner"],
            "writer"
        );
    }
    #[test]
    fn missing_is_not_empty() {
        assert!(!records("Requests", &json!({})).unwrap().present);
        assert!(
            !records("Requests", &json!({"observability":{"recent_http":[]}}))
                .unwrap()
                .present
        );
        assert!(records("Requests", &json!({"timeline":[]}))
            .unwrap()
            .values
            .is_empty());
    }

    #[test]
    fn requests_read_the_paged_http_timeline() {
        let response = json!({"timeline":[{"request_id":"request-1"}],"observability":{"recent_http":[{"request_id":"legacy"}]}});
        let table = records("Requests", &response).unwrap();
        assert_eq!(table.values.len(), 1);
        assert_eq!(table.values[0]["request_id"], "request-1");
    }

    #[test]
    fn process_sessions_read_from_metrics() {
        let response = json!({"metrics":{"sessions":[{"session_id":7,"pid":42}]}});
        let table = records("Process sessions", &response).unwrap();
        assert_eq!(table.values[0]["session_id"], 7);
        assert_eq!(table.values[0]["pid"], 42);
    }

    #[test]
    fn recent_errors_show_the_server_fingerprint() {
        let response = json!({"observability":{"recent_errors":[{"fingerprint":"fp-1","error_type":"Timeout","count":2}]}});
        let table = records("Recent errors", &response).unwrap();
        assert_eq!(table.values[0]["fingerprint"], "fp-1");
        assert_eq!(table.values[0]["error_type"], "Timeout");
        assert_eq!(table.values[0]["count"], 2);
    }

    #[test]
    fn activity_reports_missing_live_sequence_ranges() {
        assert_eq!(live_event_gap(10, 11, Some(11)), None);
        assert_eq!(live_event_gap(10, 15, Some(15)), Some((11, 14)));
        assert_eq!(live_event_gap(0, 0, None), None);
    }

    #[test]
    fn recovery_journal_reads_metadata_inventory() {
        let response = json!({"requests":[{"request_id":"request-1","state":"failed"}]});
        let table = records("Recovery journal", &response).unwrap();
        assert_eq!(table.values[0]["request_id"], "request-1");
        assert_eq!(
            selection_id("Recovery journal", table.values[0]),
            Some("request-1")
        );
    }
    #[test]
    fn recovery_trace_link_matches_hub_request_id_contract_and_exactness() {
        assert_eq!(
            recovery_request_id(&json!({"request_id":"request-1"})),
            Some("request-1")
        );
        assert_eq!(recovery_request_id(&json!({"request_id":""})), None);
        assert_eq!(recovery_request_id(&json!({"request_id":"request 1"})), None);
        assert_eq!(
            recovery_request_id(&json!({"request_id":"job-unredacted-37"})),
            Some("job-unredacted-37")
        );
        assert_eq!(recovery_request_id(&json!({"request_id":" request-1"})), None);
        assert_eq!(recovery_request_id(&json!({"request_id":"request-1\n"})), None);
        for mask in ["<redacted>", "[REDACTED]", "<path>", "<request_id>", "..."] {
            assert_eq!(recovery_request_id(&json!({"request_id":mask})), None, "{mask}");
        }
        assert_eq!(
            recovery_request_id(&json!({"request_id":"x".repeat(129)})),
            None
        );
        assert_eq!(recovery_request_id(&json!({"request_id":"réquest"})), None);
        let max_id = "x".repeat(128);
        let max_item = json!({"request_id":max_id.clone()});
        assert_eq!(recovery_request_id(&max_item), Some(max_id.as_str()));
        assert_eq!(
            recovery_request_id(&json!({"request_id":"request-1", "request_id_exact":false})),
            None
        );
        assert_eq!(
            recovery_request_id(&json!({"request_id":"request-1", "request_id_exact":true})),
            Some("request-1")
        );
    }
    #[test]
    fn async_job_retry_button_requires_known_safe_review_admission_failure() {
        assert!(can_retry_async_job(
            &json!({"action":"review","state":"failed","error_code":"scheduler_queue_full","safe_to_retry":true})
        ));
        assert!(can_retry_async_job(
            &json!({"action":"review_diff","state":"failed","error_code":"scheduler_queue_full","safe_to_retry":true})
        ));
        assert!(!can_retry_async_job(
            &json!({"action":"reason","state":"failed","error_code":"scheduler_queue_full","safe_to_retry":true})
        ));
        assert!(!can_retry_async_job(
            &json!({"action":"review","state":"outcome_unknown","error_code":"scheduler_queue_full","safe_to_retry":true})
        ));
        assert!(!can_retry_async_job(
            &json!({"action":"review","state":"failed","error_code":"scheduler_queue_full","safe_to_retry":true,"outcome_unknown":true})
        ));
        assert!(!can_retry_async_job(
            &json!({"action":"review","state":"failed","error_code":"scheduler_queue_full"})
        ));
        assert!(!can_retry_async_job(
            &json!({"action":"review","state":"failed","error_code":"other","safe_to_retry":true})
        ));
    }
    #[test]
    fn verified_completion_is_not_declared_completion() {
        let board =
            json!({"columns":{"done":[{"verified":true},{"verified":false},{}],"blocked":[{}]}});
        assert_eq!(progress(&board), Some((4, 3, 1)));
    }
    #[test]
    fn live_event_buffer_deduplicates_and_caps() {
        let mut buffer = vec![json!({"seq": 1}), json!({"seq": 2})];
        merge_events(
            &mut buffer,
            &[json!({"seq": 2}), json!({"seq": 3}), json!({"seq": 4})],
            3,
        );
        assert_eq!(
            buffer,
            vec![json!({"seq": 2}), json!({"seq": 3}), json!({"seq": 4})]
        );
    }
    #[test]
    fn event_kind_filter_matches_exact_kind_and_keeps_all_when_unset() {
        let event = json!({"seq": 1, "kind": "task.created"});
        assert!(event_matches(&event, ""));
        assert!(event_matches(&event, "task.created"));
        assert!(!event_matches(&event, "task.updated"));
        assert!(!event_matches(&json!({"seq": 2}), "task.created"));
    }
    #[test]
    fn activity_filters_match_historical_severity_and_source_rules() {
        let failed = json!({
            "success": false, "status_code": 500, "agent": "Primary Agent",
            "kind": "task.failed", "action": "run", "model": "qwen"
        });
        assert!(event_matches_filters(
            &failed,
            "task.failed",
            "failure",
            "PRIMARY agent"
        ));
        assert!(event_matches_filters(&failed, "", "", "QWEN"));
        assert!(!event_matches_filters(&failed, "", "success", ""));

        assert!(event_matches_filters(
            &json!({"kind":"job.retrying", "stage":"retry"}),
            "",
            "warning",
            "retry"
        ));
        assert!(event_matches_filters(
            &json!({"success":true}),
            "",
            "success",
            ""
        ));
        assert!(event_matches_filters(
            &json!({"kind":"result"}),
            "",
            "info",
            ""
        ));
        assert!(event_matches_filters(
            &json!({"kind":"admin.authorization"}),
            "",
            "info",
            ""
        ));
        assert!(event_matches_filters(
            &json!({"success":true,"status_code":503}),
            "",
            "failure",
            ""
        ));
        assert!(event_matches_filters(
            &json!({"success":false}),
            "",
            "failure",
            ""
        ));
        assert!(!event_matches_filters(
            &json!({"kind":"result"}),
            "",
            "failure",
            ""
        ));
    }
    #[test]
    fn memory_provenance_is_not_discarded() {
        let response = json!({"records":[{"key":"fact","provenance":{"root":"/project","repository":"repo"},"created_at":123}]});
        let table = records("Memory", &response).unwrap();
        assert!(table.columns.contains(&"provenance"));
        assert_eq!(table.values[0]["provenance"]["root"], "/project");
    }
    #[test]
    fn workspace_inventory_is_read_only_and_missing_is_unknown() {
        assert!(!records("Search workspaces", &json!({})).unwrap().present);
        let response = json!({"workspaces":[{"root":"/project","root_available":false,"last_verified_at":1700000000.0,"status":"unknown"}]});
        let table = records("Search workspaces", &response).unwrap();
        assert_eq!(table.values[0]["status"], "unknown");
        assert!(table.columns.contains(&"root_availability"));
        assert!(table.columns.contains(&"last_verified_at"));
        assert_eq!(workspace_availability(table.values[0]), "missing");
        assert!(workspace_matches_availability(table.values[0], "missing"));
        assert!(!workspace_matches_availability(
            table.values[0],
            "available"
        ));
        assert!(workspace_matches_availability(table.values[0], ""));
    }

    #[test]
    fn workspace_availability_never_infers_missing_from_an_unverified_root() {
        assert_eq!(
            workspace_availability(&json!({"root":"/project"})),
            "unverified"
        );
        assert_eq!(workspace_availability(&json!({})), "unknown");
        assert_eq!(
            workspace_availability(&json!({"repository_root":"/retired"})),
            "unknown"
        );
        assert_eq!(
            workspace_availability(&json!({"root_available":true})),
            "available"
        );
    }
    #[test]
    fn workspace_review_preserves_reported_rows_and_never_proposes_cleanup() {
        let response =
            json!({"workspaces":[{"workspace":"opaque-id","status":"unknown","chunks":3}]});
        let review = workspace_review(&response).unwrap();
        assert_eq!(review["_desktop_modal"], "rag_workspace_review");
        assert_eq!(review["workspaces"], response["workspaces"]);
        assert_eq!(review["workspaces"][0]["status"], "unknown");
        assert!(review["review_scope"]
            .as_str()
            .unwrap()
            .contains("No cleanup"));
    }
    #[test]
    fn project_inventory_surfaces_progress_and_index_health_metrics() {
        let response = json!({"projects":[{"root":"/project","git_common_dir":"/project/.git","is_worktree":false,"status":"running","phase":"rag","overall_progress_pct":72.0,"phase_progress_pct":40.0,"phase_progress_measured":true,"speed_str":"20 files/min","eta_str":"2m","progress_age_seconds":3.0,"paused":false,"waiting":true,"waiting_reason":"Waiting for scheduler background capacity","last_error_short":"","files":120,"hashed_files":115,"file_cards":110,"code_index_files":100,"rag_files":90,"rag_indexed_files":80,"rag_chunked_files":75,"rag_chunks":240,"pending_file_card_enrichment":13}]});
        let table = records("Projects", &response).unwrap();
        for column in [
            "git_common_dir",
            "canonical_root",
            "is_worktree",
            "status",
            "overall_progress_pct",
            "phase_progress_pct",
            "phase_progress_measured",
            "speed_str",
            "eta_str",
            "progress_age_seconds",
            "paused",
            "waiting",
            "waiting_reason",
            "last_error_short",
            "files",
            "hashed_files",
            "file_cards",
            "code_index_files",
            "rag_files",
            "rag_indexed_files",
            "rag_chunked_files",
            "rag_chunks",
            "pending_file_card_enrichment",
        ] {
            assert!(
                table.columns.contains(&column),
                "missing project column {column}"
            );
        }
        assert_eq!(table.values[0]["rag_chunks"], 240);
        assert_eq!(table.values[0]["pending_file_card_enrichment"], 13);
        assert_eq!(table.values[0]["git_common_dir"], "/project/.git");
    }

    #[test]
    fn project_state_preserves_preprocessing_status_priority() {
        assert_eq!(project_current_detail(&json!({"status":"error","paused":true,"error_code":"rag_outcome_unknown"})),
                   Some(("Last indexing error", "rag_outcome_unknown")));
        assert_eq!(project_current_detail(&json!({"status":"error","paused":true,"error_class":"OSError"})),
                   Some(("Last indexing error", "OSError")));
        assert_eq!(project_current_detail(&json!({"status":"paused","error_code":"old_error"})), None);
        assert_eq!(project_current_detail(&json!({"status":"error","error_code":"unsafe/path","last_error_short":"Index failed"})),
                   Some(("Last indexing error", "Index failed")));
        assert_eq!(project_state(&json!({"status":"stale","phase":"inventory","overall_progress_pct":0})), "stale");
        assert_eq!(project_current_detail(&json!({"status":"stale","active_detail":"Checkout unavailable"})), Some(("", "Checkout unavailable")));
        assert_eq!(project_state(&json!({"status":"running"})), "running");
        assert_eq!(project_state(&json!({"status":"degraded"})), "degraded");
        assert_eq!(
            project_state(&json!({"status":"unavailable"})),
            "unavailable"
        );
        assert_eq!(
            project_state(&json!({"status":"degraded","paused":true})),
            "paused"
        );
        assert_eq!(
            project_state(&json!({"status":"unavailable","waiting":true})),
            "waiting"
        );
        assert_eq!(project_priority(&json!({"status":"degraded"})), 2);
        assert_eq!(project_priority(&json!({"status":"unavailable"})), 2);
        assert!(
            project_priority(&json!({"status":"degraded"}))
                < project_priority(&json!({"status":"running"}))
        );
        assert_eq!(project_state(&json!({"status":"waiting"})), "waiting");
        assert_eq!(
            project_state(&json!({"status":"waiting","last_error":"old error"})),
            "waiting"
        );
        assert_eq!(
            project_state(&json!({"status":"complete","root_available":false})),
            "missing"
        );
        assert_eq!(project_state(&json!({"last_error":"failed"})), "error");
        assert_eq!(
            project_state(&json!({"paused":true,"status":"running"})),
            "paused"
        );
        assert_eq!(project_state(&json!({"phase":"complete"})), "ready");
        assert_eq!(
            project_current_detail(&json!({
                "status":"ready",
                "phase":"complete",
                "last_error_short":"old preprocessing failure",
                "last_error":"old preprocessing failure details"
            })),
            None,
            "a recovered project must not show its retained historical error"
        );
        assert_eq!(project_state(&json!({"status":"queued"})), "queued");
        assert_eq!(
            project_state(&json!({"status":"future_backend_state"})),
            "unknown"
        );
        assert_eq!(
            project_state(&json!({"status":"future_backend_state","phase":"complete"})),
            "unknown"
        );
        assert_eq!(project_state(&json!({})), "unknown");
    }

    #[test]
    fn project_sort_keeps_unknown_progress_after_measured_values() {
        let mut groups = group_project_rows(
            vec![
                json!({"project":"Unknown"}),
                json!({"project":"Low","overall_progress_pct":20.0}),
                json!({"project":"High","overall_progress_pct":80.0}),
            ],
            false,
        );
        sort_project_groups(&mut groups, "progress");
        assert_eq!(
            groups
                .iter()
                .map(|group| group[0]["project"].as_str().unwrap())
                .collect::<Vec<_>>(),
            vec!["High", "Low", "Unknown"]
        );
    }

    #[test]
    fn project_page_range_bounds_and_clamps_large_inventories() {
        assert_eq!(project_page_range(0, 4, 100), 0..0);
        assert_eq!(project_page_range(250, 1, 100), 100..200);
        assert_eq!(project_page_range(250, 9, 100), 200..250);
        assert_eq!(project_page_range(3, 2, 0), 2..3);
    }

    #[test]
    fn projects_group_by_git_common_directory_and_keep_highest_priority_first() {
        let rows = vec![
            json!({"root":"C:/repo/.worktrees/a", "git_common_dir":"C:/repo/.git", "status":"running"}),
            json!({"root":"C:/repo", "git_common_dir":"C:/repo/.git", "status":"error"}),
            json!({"root":"C:/other", "git_common_dir":"C:/other/.git", "status":"ready"}),
        ];
        let groups = group_project_rows(rows.clone(), true);
        assert_eq!(groups.len(), 2);
        let repo_group = groups
            .iter()
            .find(|group| project_group_identity(&group[0]).as_deref() == Some("C:/repo/.git"))
            .unwrap();
        assert_eq!(repo_group.len(), 2);
        assert_eq!(project_state(&repo_group[0]), "error");
        assert_eq!(group_project_rows(rows, false).len(), 3);
    }

    #[test]
    fn project_groups_require_repository_identity_and_do_not_merge_same_names() {
        let groups = group_project_rows(
            vec![
                json!({"project":"Shared", "root":"C:/repo/one"}),
                json!({"project":"Shared", "root":"C:/repo/two"}),
                json!({"project":"Hub", "root":"C:/worktrees/a", "git_common_dir":"C:/hub/.git"}),
                json!({"project":"Hub copy", "root":"C:/hub", "git_common_dir":"C:/hub/.git"}),
                json!({"project":"Unknown"}),
                json!({"project":"Unknown"}),
            ],
            true,
        );
        let mut group_sizes = groups.iter().map(Vec::len).collect::<Vec<_>>();
        group_sizes.sort_unstable();
        assert_eq!(group_sizes, [1, 1, 1, 1, 2]);
    }

    #[test]
    fn unavailable_fields_are_not_zero() {
        assert_eq!(display(&Value::Null), "Unavailable");
        assert_eq!(display(&json!(false)), "false");
    }
}

#[cfg(test)]
mod endpoint_filter_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn endpoint_percentiles_distinguish_estimates_from_open_bucket_bounds() {
        let row = json!({
            "calls": 20,
            "p95_ms": 60000,
            "p99_ms": 60000,
            "latency_lower_bounds": ["p99_ms"]
        });
        assert_eq!(endpoint_row_value("p95_ms", &row), "≈60000.0");
        assert_eq!(endpoint_row_value("p99_ms", &row), "≥60000.0");
        assert_eq!(endpoint_row_value("p50_ms", &row), "—");
        assert_eq!(endpoint_row_value("p95_ms", &json!({"calls": 0, "p95_ms": 0})), "—");
    }

    #[test]
    fn unknown_counts_are_neither_active_nor_unused() {
        assert!(!endpoint_matches(&json!({}), "active"));
        assert!(!endpoint_matches(&json!({}), "unused"));
        assert!(endpoint_matches(&json!({"calls": 0}), "unused"));
    }

    #[test]
    fn slow_scope_checks_issue_list_instead_of_primary_status() {
        assert!(endpoint_matches(
            &json!({"status": "failing", "issues": ["failing", "slow"]}),
            "slow"
        ));
        assert!(!endpoint_matches(
            &json!({"status": "slow", "issues": []}),
            "slow"
        ));
        assert!(!endpoint_matches(&json!({"status": "slow"}), "slow"));
        assert!(!endpoint_matches(&json!({"issues": "slow"}), "slow"));
    }

    #[test]
    fn failing_scope_uses_issue_list_not_any_historical_failure() {
        assert!(endpoint_matches(
            &json!({"fail_calls": 0, "issues": ["failing"]}),
            "failing"
        ));
        assert!(!endpoint_matches(
            &json!({"fail_calls": 1, "issues": []}),
            "failing"
        ));
        assert!(!endpoint_matches(&json!({"fail_calls": 1}), "failing"));
    }

    #[test]
    fn endpoint_unknown_outcome_count_requires_a_consistent_reported_total() {
        assert_eq!(endpoint_unknown_outcomes(&json!({"calls":10,"unknown_calls":9})), Some(9));
        assert_eq!(endpoint_unknown_outcomes(&json!({"calls":10,"unknown_calls":10})), Some(10));
        for row in [json!({"calls":10,"unknown_calls":0}), json!({"calls":10}),
                    json!({"unknown_calls":9}), json!({"calls":1,"unknown_calls":2}),
                    json!({"calls":1,"unknown_calls":false})] {
            assert_eq!(endpoint_unknown_outcomes(&row), None);
        }
    }

    #[test]
    fn endpoint_type_filter_keeps_only_the_selected_kind() {
        let http = json!({"type": "endpoint"});
        let mcp = json!({"type": "mcp"});
        let unknown = json!({});
        assert!(endpoint_type_matches(&http, "all"));
        assert!(endpoint_type_matches(&http, "endpoint"));
        assert!(!endpoint_type_matches(&mcp, "endpoint"));
        assert!(!endpoint_type_matches(&unknown, "mcp"));
    }

    #[test]
    fn endpoint_benchmarks_show_top_five_active_rows_without_fabricating_latency() {
        let response = json!({"items":[
            {"name":"http-slowest","type":"endpoint","calls":5,"p95_ms":900},
            {"name":"mcp-2","type":"mcp","calls":10,"p95_ms":800},
            {"name":"http-3","type":"endpoint","calls":15,"p95_ms":700},
            {"name":"mcp-4","type":"mcp","calls":20,"p95_ms":600},
            {"name":"http-5","type":"endpoint","calls":25,"p95_ms":500},
            {"name":"mcp-6","type":"mcp","calls":30,"p95_ms":400},
            {"name":"http-7","type":"endpoint","calls":35,"p95_ms":300},
            {"name":"no-latency","type":"mcp","calls":100},
            {"name":"unused","type":"endpoint","calls":0,"p95_ms":10000}
        ]});

        let names = |rows: Vec<&Value>| {
            rows.iter()
                .map(|row| row["name"].as_str().unwrap().to_owned())
                .collect::<Vec<_>>()
        };
        assert_eq!(
            names(endpoint_latency_rows(&response, "all", "all", "")),
            ["http-slowest", "mcp-2", "http-3", "mcp-4", "http-5"]
        );
        assert_eq!(
            names(endpoint_latency_rows(&response, "all", "active", "")),
            ["http-slowest", "mcp-2", "http-3", "mcp-4", "http-5"]
        );
        assert_eq!(
            names(endpoint_traffic_rows(&response, "endpoint", "active", "")),
            ["http-7", "http-5", "http-3", "http-slowest"]
        );
    }

    #[test]
    fn endpoint_rankings_never_fill_missing_slots_with_unused_or_unmeasured_routes() {
        let response = json!({"items": [
            {"name":"zero-latency","type":"endpoint","calls":1,"p95_ms":0.0,"issues":["failing"]},
            {"name":"unused-placeholder","type":"endpoint","calls":0,"p95_ms":0.0},
            {"name":"unknown-count","type":"mcp","p95_ms":99999.0,"issues":["slow"]},
            {"name":"active-no-latency","type":"mcp","calls":3,"issues":[]}
        ]});
        let names = |rows: Vec<&Value>| rows.iter().map(|row| row["name"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
        assert_eq!(names(endpoint_latency_rows(&response,"all","all","")), ["zero-latency"]);
        assert_eq!(names(endpoint_traffic_rows(&response,"all","all","")), ["active-no-latency","zero-latency"]);
        assert_eq!(names(endpoint_latency_rows(&response,"all","failing","")), ["zero-latency"]);
        assert!(endpoint_latency_rows(&response,"all","slow","").is_empty());
        assert!(endpoint_matches(&response["items"][1],"unused"));
        assert!(!endpoint_matches(&response["items"][2],"unused"));
        assert!(endpoint_latency_value("p95_ms",&response["items"][0]).is_some());
        assert!(endpoint_latency_value("p95_ms",&response["items"][1]).is_none());
        assert!(endpoint_latency_value("p95_ms",&response["items"][2]).is_none());
        let only_unused = json!({"items":[{"name":"never-called","type":"endpoint","calls":0,"p95_ms":0.0}]});
        assert!(endpoint_traffic_rows(&only_unused,"all","all","").is_empty());
        assert!(endpoint_latency_rows(&only_unused,"all","all","").is_empty());
    }

    #[test]
    fn endpoint_benchmark_scope_filters_before_top_five_ranking() {
        let response = json!({"items": [
            {"name":"busy-1","type":"endpoint","calls":1000,"p95_ms":900,"issues":[]},
            {"name":"busy-2","type":"endpoint","calls":900,"p95_ms":800,"issues":[]},
            {"name":"busy-3","type":"endpoint","calls":800,"p95_ms":700,"issues":[]},
            {"name":"busy-4","type":"endpoint","calls":700,"p95_ms":600,"issues":[]},
            {"name":"busy-5","type":"endpoint","calls":600,"p95_ms":500,"issues":[]},
            {"name":"rare-failing","type":"endpoint","calls":1,"p95_ms":1,"issues":["failing"]}
        ]});
        let names = |rows: Vec<&Value>| {
            rows.iter()
                .map(|row| row["name"].as_str().unwrap().to_owned())
                .collect::<Vec<_>>()
        };

        assert_eq!(
            names(endpoint_latency_rows(&response, "all", "failing", "")),
            ["rare-failing"]
        );
        assert_eq!(
            names(endpoint_traffic_rows(&response, "all", "failing", "")),
            ["rare-failing"]
        );
        assert!(endpoint_latency_rows(&response, "all", "unused", "").is_empty());
        assert!(endpoint_traffic_rows(&response, "all", "unused", "").is_empty());
    }

    #[test]
    fn missing_metric_sorts_after_measured_zero_in_both_directions() {
        let a = json!({"calls": 0});
        let b = json!({});
        let c = json!({"calls": 2});
        let mut rows = vec![&b, &a, &c];
        sort_records(&mut rows, "calls", true);
        assert_eq!(rows, vec![&c, &a, &b]);
        sort_records(&mut rows, "calls", false);
        assert_eq!(rows, vec![&a, &c, &b]);
    }
}

#[cfg(test)]
mod request_filter_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn request_period_filter_uses_epoch_window_and_keeps_all_loaded() {
        let item = json!({"created_at": 9_900});
        assert!(request_period_matches(&item, "3600", 13_500.0));
        assert!(!request_period_matches(&item, "3600", 13_500.1));
        assert!(request_period_matches(&json!({}), "", 13_500.0));
        assert!(!request_period_matches(&json!({}), "3600", 13_500.0));
        assert!(!request_period_matches(&item, "invalid", 13_500.0));
    }

    #[test]
    fn request_filters_preserve_unknown_status_and_exact_action() {
        assert!(!request_matches(&json!({"action":"read"}), "2xx", ""));
        assert!(request_matches(
            &json!({"action":"read","status_code":503}),
            "failed",
            "read"
        ));
        assert!(!request_matches(
            &json!({"action":"read","status_code":503}),
            "failed",
            "re"
        ));
        assert!(request_matches(&json!({"success":false}), "failed", ""));
    }

    #[test]
    fn activity_gap_only_closes_when_backfill_is_retained() {
        let mut rows = vec![json!({"seq":6}), json!({"seq":7})];
        let gap = live_event_gap(0, 1, Some(6));
        let older: Vec<_> = (1..=5).map(|seq| json!({"seq":seq})).collect();
        merge_events(&mut rows, &older, 4);
        assert_eq!(remaining_activity_gap(gap, &rows), Some((1, 3)));
        merge_events(&mut rows, &[older[0].clone(), older[2].clone()], 7);
        assert_eq!(remaining_activity_gap(gap, &rows), Some((2, 2)));
        merge_events(&mut rows, &older, 7);
        assert_eq!(remaining_activity_gap(gap, &rows), None);
    }

    #[test]
    fn request_outcome_separates_http_and_operation_results() {
        assert_eq!(
            request_outcome(&json!({"success":false,"status_code":200})),
            "Failed · HTTP 200"
        );
        assert_eq!(
            request_outcome(&json!({"success":true,"status_code":503})),
            "Failed · HTTP 503"
        );
        assert_eq!(
            request_outcome(&json!({"success":true,"status_code":200})),
            "Succeeded · HTTP 200"
        );
        assert_eq!(
            request_outcome(&json!({"status_code":200})),
            "Result unreported · HTTP 200"
        );
        assert_eq!(request_outcome(&json!({})), "Result unreported");
    }
}

#[cfg(test)]
mod trace_sort_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn trace_sort_matches_table_modes_and_uses_latest_as_tie_breaker() {
        let older = json!({"action":"zeta","state":"failed","created_at":10,"updated_at":20,"duration_ms":10});
        let longer = json!({"action":"alpha","state":"running","created_at":10,"updated_at":40,"duration_ms":30});
        let newest = json!({"action":"alpha","state":"failed","created_at":30,"updated_at":50,"duration_ms":20});
        let mut rows = vec![&older, &newest, &longer];

        sort_trace_records(&mut rows, "newest");
        assert_eq!(rows, vec![&newest, &longer, &older]);
        sort_trace_records(&mut rows, "oldest");
        assert_eq!(rows, vec![&older, &longer, &newest]);
        sort_trace_records(&mut rows, "action");
        assert_eq!(rows, vec![&newest, &longer, &older]);
        sort_trace_records(&mut rows, "duration");
        assert_eq!(rows, vec![&longer, &newest, &older]);
        sort_trace_records(&mut rows, "state");
        assert_eq!(rows, vec![&newest, &older, &longer]);
    }

    #[test]
    fn trace_sort_uses_api_duration_and_state_without_inventing_missing_measurements() {
        let short = json!({"trace_id":"a","state":"succeeded","created_at":10,"updated_at":100,"finished_at":11,"duration_ms":1000});
        let longer = json!({"trace_id":"b","state":"failed","created_at":20,"updated_at":23,"finished_at":23,"duration_ms":3000});
        let legacy = json!({"trace_id":"c","status":"running","updated_at":200});
        let zero = json!({"trace_id":"zero","state":"succeeded","updated_at":101,"duration_ms":0});
        let unknown = json!({"trace_id":"unknown","updated_at":300,"duration_ms":-1});
        let mut rows = vec![&short, &longer, &legacy, &zero, &unknown];
        sort_trace_records(&mut rows, "state");
        assert_eq!(rows, vec![&longer, &legacy, &zero, &short, &unknown]);
        sort_trace_records(&mut rows, "duration");
        assert_eq!(rows, vec![&longer, &short, &zero, &unknown, &legacy]);
    }

    #[test]
    fn trace_search_checks_dashboard_metadata_fields_case_insensitively() {
        let item = json!({"trace_id":"trace-1","request_id":"req-2","action":"MCP Call","project":"alpha","error":"timeout"});
        assert!(trace_matches(&item, "REQ-2"));
        assert!(trace_matches(&item, "timeout"));
        assert!(trace_matches(&item, ""));
        assert!(!trace_matches(&item, "missing"));
        assert!(!trace_matches(&item, "unavailable"));
    }
}

#[cfg(test)]
mod model_configuration_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn model_configuration_entries_show_allowlisted_routes_and_omit_secrets() {
        let response = json!({
            "config": {
                "models": {
                    "general": "local-7b",
                    "embedding": "local-embed",
                    "embedding_sha256": "must-not-display",
                    "embedding_backend": "auto",
                    "reranker_device": "cpu"
                },
                "ollama": {"enabled": true, "api_key": "must-not-display"},
                "llama_cpp": {"mode": "auto", "fallback_to_ollama": true},
                "vision": {"cloud_fallback_enabled": false, "cloud_provider": ""},
                "model_execution": {"fast": {"reasoning_effort":"medium"}, "smart": {"context_tokens": 32768, "parallel": 2, "reasoning_effort":"high", "secret": "must-not-display"}, "opencode": {"reasoning_effort":"max"}}, "token_saving": {"compress_local_input":true, "concise_local_output":false, "secret":"must-not-display"}
            }
        });

        let entries = model_configuration_entries(&response);

        assert!(entries
            .iter()
            .any(|(key, value)| key == "models.general" && value == "local-7b"));
        assert!(entries
            .iter()
            .any(|(key, value)| key == "ollama.enabled" && value == "true"));
        assert!(entries
            .iter()
            .any(|(key, value)| key == "llama_cpp.fallback_to_ollama" && value == "true"));
        assert!(entries
            .iter()
            .any(|(key, value)| key == "model_execution.smart.context_tokens" && value == "32768"));
        assert!(entries
            .iter()
            .any(|(key, value)| key == "vision.cloud_provider" && value == "not configured"));
        for (key, value) in [
            ("model_execution.fast.reasoning_effort", "medium"),
            ("model_execution.smart.reasoning_effort", "high"),
            ("model_execution.opencode.reasoning_effort", "max"),
            ("token_saving.compress_local_input", "true"),
            ("token_saving.concise_local_output", "false"),
        ] {
            assert!(entries.iter().any(|entry| entry.0 == key && entry.1 == value), "missing {key}");
        }
        assert!(entries.iter().all(|(key, value)| !key.contains("sha256")
            && !key.contains("secret")
            && value != "must-not-display"));
    }

    #[test]
    fn model_configuration_entries_include_declared_generic_vision_and_optional_routes() {
        let response = json!({"success": true, "config": {
            "models": {"primary": "Provider/Model:Tag", "general": "role-specific"},
            "routing": {"fast_plain_text_model":"basalt:minicpm5-15b-nvfp4-dspark-pr3129", "secret":"never-display"},
            "model_execution": {
                "generic": {"context_tokens":65536, "large_context_tokens":131072, "max_context_tokens":262144,
                    "thinking":true, "reasoning_effort":"high", "pack":"never-display"},
                "vision": {"context_tokens":8192, "large_context_tokens":8192, "max_context_tokens":8192,
                    "parallel":1, "reasoning_effort":"medium", "runner_path":"never-display"},
                "unknown": {"context_tokens":999}
            },
            "basalt": {"executable":"never-display", "models":{"private-model":{"pack":"never-display"}}}
        }});
        let entries = model_configuration_entries(&response);
        for (key, value) in [
            ("models.primary", "Provider/Model:Tag"),
            ("models.general", "role-specific"),
            ("routing.fast_plain_text_model", "basalt:minicpm5-15b-nvfp4-dspark-pr3129"),
            ("model_execution.generic.context_tokens", "65536"),
            ("model_execution.generic.large_context_tokens", "131072"),
            ("model_execution.generic.max_context_tokens", "262144"),
            ("model_execution.generic.thinking", "true"),
            ("model_execution.generic.reasoning_effort", "high"),
            ("model_execution.vision.context_tokens", "8192"),
            ("model_execution.vision.large_context_tokens", "8192"),
            ("model_execution.vision.max_context_tokens", "8192"),
            ("model_execution.vision.parallel", "1"),
            ("model_execution.vision.reasoning_effort", "medium"),
        ] {
            assert!(entries.iter().any(|entry| entry.0 == key && entry.1 == value), "missing {key}");
        }
        assert_eq!(entries.len(), 13);
        assert!(entries.iter().all(|(_, value)| value != "never-display"));
    }

    #[test]
    fn model_configuration_optional_routes_distinguish_unset_and_unreported() {
        for routing in [json!({}), json!({"fast_plain_text_model":""})] {
            let entries = model_configuration_entries(&json!({"success":true,"config":{
                "models":{"primary":""}, "routing":routing
            }}));
            assert_eq!(entries, vec![
                ("models.primary".to_owned(), "not configured".to_owned()),
                ("routing.fast_plain_text_model".to_owned(), "not configured".to_owned()),
            ]);
        }
        for snapshot in [
            json!({"success":true,"config":{"models":{} }}),
            json!({"success":true,"config":{"models":{"primary":null},"routing":{"fast_plain_text_model":null}}}),
            json!({"success":true,"config":{"models":{"primary":{"pack":"never-display"}},"routing":{"fast_plain_text_model":["never-display"]}}}),
            json!({"success":true,"config":{"models":{"primary":"/private/model"},"routing":{"fast_plain_text_model":"C:\\private\\pack"}}}),
            json!({"success":true,"config":{"models":{"primary":"https://private/model"},"routing":{"fast_plain_text_model":"../private"}}}),
            json!({"success":true,"config":{"models":{"primary":"team/model?token=private"},"routing":{"fast_plain_text_model":"basalt:unrecognized"}}}),
            json!({"success":true,"config":{"models":{"primary":"team/model#private"},"routing":{"fast_plain_text_model":"true"}}}),
            json!({"success":true,"config":{"models":{"primary":"file:private/model"},"routing":{"fast_plain_text_model":"BASALT:MINICPM5-15B-NVFP4-DSPARK-PR3129"}}}),
            json!({"success":true,"config":{"models":{"primary":"team::model"},"routing":{"fast_plain_text_model":"basalt:minicpm5-15b-nvfp4-dspark-pr3129 "}}}),
            json!({"success":true,"config":{"models":{"primary":"team/model\nsecret"},"routing":{"fast_plain_text_model":"basalt:mini"}}}),
            json!({"success":false,"config":{"routing":{}}}),
        ] {
            assert!(model_configuration_entries(&snapshot).is_empty(), "{snapshot}");
        }
        for primary in ["hf:Harfusha/Model-v1", "registry.ollama.ai/library/Qwen:Tag", "basalt:qwen:35b", "Provider/模型-v1"] {
            let entries = model_configuration_entries(&json!({"success":true,"config":{
                "models":{"primary":primary}, "routing":{"fast_plain_text_model":"basalt:unrecognized"}
            }}));
            assert_eq!(entries, vec![("models.primary".to_owned(), primary.to_owned())]);
        }
    }

    #[test]
    fn model_configuration_new_profiles_require_typed_policy_values() {
        let invalid = json!({
            "context_tokens":"/private/model.gguf", "large_context_tokens":-1, "max_context_tokens":1.5,
            "background_context_tokens":true, "parallel":"1", "max_prompt_tokens":null,
            "context_reserve_tokens":{"pack":"never-display"}, "thinking":["/private/path"],
            "reasoning_effort":"/private/path"
        });
        let response = json!({"success":true,"config":{"model_execution":{
            "generic":invalid.clone(), "vision":invalid
        }}});
        assert!(model_configuration_entries(&response).is_empty());

        for profile in ["generic", "vision"] {
            for effort in ["none", "low", "medium", "high", "max", "HIGH"] {
                let mut response = json!({"success":true,"config":{"model_execution":{}}});
                response["config"]["model_execution"][profile] = json!({
                    "context_tokens":0, "large_context_tokens":131072, "max_context_tokens":262144,
                    "background_context_tokens":32768, "parallel":1, "max_prompt_tokens":0,
                    "context_reserve_tokens":0, "thinking":false, "reasoning_effort":effort
                });
                let entries = model_configuration_entries(&response);
                assert_eq!(entries.len(), 9);
                for (field, value) in [
                    ("context_tokens","0"), ("large_context_tokens","131072"), ("max_context_tokens","262144"),
                    ("background_context_tokens","32768"), ("parallel","1"), ("max_prompt_tokens","0"),
                    ("context_reserve_tokens","0"), ("thinking","false"), ("reasoning_effort",effort)
                ] {
                    assert!(entries.iter().any(|entry| entry.0 == format!("model_execution.{profile}.{field}") && entry.1 == value));
                }
            }
        }
        let invalid_effort = json!({"config":{"model_execution":{
            "generic":{"reasoning_effort":"xhigh"}, "vision":{"reasoning_effort":"invalid"}
        }}});
        assert!(model_configuration_entries(&invalid_effort).is_empty());
        // The four historical profile projections keep their exact previous behavior.
        let old = json!({"config":{"model_execution":{"smart":{"context_tokens":"legacy-value","thinking":true}}}});
        assert_eq!(model_configuration_entries(&old), vec![
            ("model_execution.smart.context_tokens".to_owned(), "legacy-value".to_owned()),
            ("model_execution.smart.thinking".to_owned(), "true".to_owned()),
        ]);
    }

    #[test]
    fn model_configuration_entries_fail_closed_on_missing_config() {
        assert!(model_configuration_entries(&json!({"success": true})).is_empty());
        assert!(model_configuration_entries(&json!({"config": null})).is_empty());
    }
}
