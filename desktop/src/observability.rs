//! A focused entry point to the Hub's existing diagnostic workspaces. Every
//! number comes from reported evidence; absent, stale and disabled stay distinct.
#[path = "i18n/observability.rs"]
mod translations;

use super::{Desktop, Value, egui, inspector, theme, view_destination};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum Area {
    #[default]
    Investigate,
    Work,
    Resources,
    Recovery,
}

impl Area {
    const ALL: [Self; 4] = [
        Self::Investigate,
        Self::Work,
        Self::Resources,
        Self::Recovery,
    ];

    fn label(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Investigate => translations::text(locale, "Requests & logs"),
            Self::Work => translations::text(locale, "Work & agents"),
            Self::Resources => translations::text(locale, "Models & resources"),
            Self::Recovery => translations::text(locale, "Health & recovery"),
        }
    }
}

#[derive(Clone, Default)]
struct State {
    tab: usize,
    inspected: Option<[String; 4]>,
    area: Area,
    query: String,
    all_signals: bool,
}

fn compact_health_viewport(ui: &egui::Ui) -> bool {
    ui.ctx().input(|input| {
        let size = input.content_rect().size();
        size.y < 800.0 || size.x < 960.0
    })
}

#[derive(Clone, Copy)]
struct Destination {
    view: &'static str,
    title: &'static str,
    description: &'static str,
    area: Area,
    keywords: &'static str,
}

// Protocol names remain separate from presentation labels. Navigation always
// resolves through the same catalogue and draft guard as the rest of the shell.
const DESTINATIONS: &[Destination] = &[
    Destination {
        view: "Service health",
        title: "Logs",
        description: "Live tail and retained service logs",
        area: Area::Investigate,
        keywords: "stdout stderr server supervisor headless history",
    },
    Destination {
        view: "Recent errors",
        title: "Recent errors",
        description: "Structured failures and error context",
        area: Area::Investigate,
        keywords: "exceptions failures",
    },
    Destination {
        view: "Trace index",
        title: "Request traces",
        description: "Request stages, timings and failures",
        area: Area::Investigate,
        keywords: "debug tracing latency payload",
    },
    Destination {
        view: "Requests",
        title: "Request history",
        description: "Completed requests and their outcomes",
        area: Area::Investigate,
        keywords: "http endpoints failures latency",
    },
    Destination {
        view: "Endpoint analytics",
        title: "Endpoint analytics",
        description: "Traffic, errors and response times",
        area: Area::Investigate,
        keywords: "metrics percentiles p95 p99 latency",
    },
    Destination {
        view: "Telemetry history",
        title: "Telemetry history",
        description: "Recorded events and measurements",
        area: Area::Investigate,
        keywords: "observability tokens history",
    },
    Destination {
        view: "Agent event stream",
        title: "Agent events",
        description: "Follow the current agent event stream",
        area: Area::Investigate,
        keywords: "live events logs",
    },
    Destination {
        view: "Activity",
        title: "Activity",
        description: "Live activity and task progress",
        area: Area::Investigate,
        keywords: "operations background results",
    },
    Destination {
        view: "Active requests",
        title: "Active requests",
        description: "Requests currently in flight",
        area: Area::Work,
        keywords: "running http workload",
    },
    Destination {
        view: "Scheduler queue",
        title: "Scheduler queue",
        description: "Waiting jobs and scheduling context",
        area: Area::Work,
        keywords: "pending queued waiting",
    },
    Destination {
        view: "Scheduler running",
        title: "Running jobs",
        description: "Work currently using the scheduler",
        area: Area::Work,
        keywords: "inflight execution",
    },
    Destination {
        view: "Async jobs",
        title: "Async jobs",
        description: "Background jobs, results and state",
        area: Area::Work,
        keywords: "asynchronous queued running",
    },
    Destination {
        view: "Work orders",
        title: "Work orders",
        description: "Orchestrated work and execution state",
        area: Area::Work,
        keywords: "orchestrator",
    },
    Destination {
        view: "Run history",
        title: "Run history",
        description: "Task runs and verification evidence",
        area: Area::Work,
        keywords: "tasks verification receipts",
    },
    Destination {
        view: "Agent swarms",
        title: "Agent swarms",
        description: "Coordinated agents and swarm state",
        area: Area::Work,
        keywords: "agents coordination",
    },
    Destination {
        view: "Task blackboard",
        title: "Task blackboard",
        description: "Shared task coordination state",
        area: Area::Work,
        keywords: "agents board coordination",
    },
    Destination {
        view: "Semaphores",
        title: "Semaphores",
        description: "Capacity, active slots and waiters",
        area: Area::Work,
        keywords: "coordination locks contention",
    },
    Destination {
        view: "File leases",
        title: "File leases",
        description: "File ownership and active leases",
        area: Area::Work,
        keywords: "locks coordination contention",
    },
    Destination {
        view: "Process sessions",
        title: "Process sessions",
        description: "Process lifecycle and session history",
        area: Area::Work,
        keywords: "restart daemon supervisor pid",
    },
    Destination {
        view: "Managed processes",
        title: "Managed processes",
        description: "Project processes and their lifecycle",
        area: Area::Work,
        keywords: "daemon subprocess pid stdout stderr",
    },
    Destination {
        view: "Commands",
        title: "Command runs",
        description: "Command execution, results and state",
        area: Area::Work,
        keywords: "process command execution history",
    },
    Destination {
        view: "Worktrees",
        title: "Worktrees",
        description: "Workspace state and worktree coordination",
        area: Area::Work,
        keywords: "projects workspaces git ownership",
    },
    Destination {
        view: "Models & search",
        title: "Models overview",
        description: "Model services and runtime availability",
        area: Area::Resources,
        keywords: "ollama embedding reranker",
    },
    Destination {
        view: "Model inventory",
        title: "Installed models",
        description: "Local model inventory and metadata",
        area: Area::Resources,
        keywords: "downloads disk",
    },
    Destination {
        view: "Search runtimes",
        title: "Embeddings & reranker",
        description: "Active search models, devices, cache reuse and fallback",
        area: Area::Resources,
        keywords: "embedding reranking npu cpu batch memory",
    },
    Destination {
        view: "Optimization",
        title: "Adaptive optimization",
        description: "Runtime tuning, memory budgets, learning and evidence reuse",
        area: Area::Resources,
        keywords: "autotune latency throughput samples semantic lossless",
    },
    Destination {
        view: "Resident inventory",
        title: "Loaded models",
        description: "Models currently held in memory",
        area: Area::Resources,
        keywords: "resident ram vram",
    },
    Destination {
        view: "Hardware",
        title: "Hardware",
        description: "Machine resources and hardware profile",
        area: Area::Resources,
        keywords: "cpu ram memory system",
    },
    Destination {
        view: "GPU",
        title: "Accelerators",
        description: "GPU resources and reservations",
        area: Area::Resources,
        keywords: "vram gpu graphics hardware",
    },
    Destination {
        view: "Model statistics",
        title: "Model statistics",
        description: "Model usage, performance and routing",
        area: Area::Resources,
        keywords: "metrics utilization tokens",
    },
    Destination {
        view: "Telemetry report",
        title: "Token usage",
        description: "Token measurements and efficiency",
        area: Area::Resources,
        keywords: "cost savings spending telemetry",
    },
    Destination {
        view: "Cache layers",
        title: "Cache layers",
        description: "Cache utilization across the Hub",
        area: Area::Resources,
        keywords: "hits miss semantic generation",
    },
    Destination {
        view: "Agent statistics",
        title: "Agent statistics",
        description: "Agent activity and resource use",
        area: Area::Resources,
        keywords: "metrics usage",
    },
    Destination {
        view: "Execution routes",
        title: "Execution routes",
        description: "Runtime routes and execution policy",
        area: Area::Resources,
        keywords: "model routing fallback",
    },
    Destination {
        view: "Execution profiles",
        title: "Execution profiles",
        description: "Reported runtime execution profiles",
        area: Area::Resources,
        keywords: "model routing policy metrics",
    },
    Destination {
        view: "Laya",
        title: "Laya runtime",
        description: "Local runtime readiness and lifecycle",
        area: Area::Resources,
        keywords: "model inference runtime",
    },
    Destination {
        view: "Laya capture",
        title: "Training data",
        description: "Capture state and recorded training data",
        area: Area::Resources,
        keywords: "training capture recording",
    },
    Destination {
        view: "Benchmark",
        title: "Benchmarks",
        description: "Model benchmark runs and results",
        area: Area::Resources,
        keywords: "performance timing evaluation",
    },
    Destination {
        view: "Workflow usage",
        title: "Workflow usage",
        description: "Recorded workflow adoption and usage",
        area: Area::Resources,
        keywords: "adoption metrics",
    },
    Destination {
        view: "Projects",
        title: "Project indexing",
        description: "Indexing progress, pauses and errors",
        area: Area::Resources,
        keywords: "preprocessing knowledge rag",
    },
    Destination {
        view: "Diagnostics",
        title: "Doctor",
        description: "Run the built-in diagnostic check",
        area: Area::Recovery,
        keywords: "diagnostics dependencies health check",
    },
    Destination {
        view: "Capabilities",
        title: "Hub capabilities",
        description: "Reported features and availability",
        area: Area::Recovery,
        keywords: "feature enabled configuration",
    },
    Destination {
        view: "Recovery journal",
        title: "Recovery journal",
        description: "Recovery state and journal events",
        area: Area::Recovery,
        keywords: "retry restore interrupted circuit breaker",
    },
    Destination {
        view: "Repair priorities",
        title: "Repair priorities",
        description: "Reported repair needs and priorities",
        area: Area::Recovery,
        keywords: "repair failure remediation",
    },
    Destination {
        view: "Incidents",
        title: "Incidents",
        description: "Recorded problems and verified fixes",
        area: Area::Recovery,
        keywords: "errors root cause resolution",
    },
    Destination {
        view: "Audit",
        title: "Audit trail",
        description: "Recorded operator and system actions",
        area: Area::Recovery,
        keywords: "audit events security",
    },
    Destination {
        view: "Agent storage",
        title: "Agent storage",
        description: "Agent state storage and diagnostics",
        area: Area::Recovery,
        keywords: "database state health",
    },
    Destination {
        view: "Maintenance",
        title: "Maintenance",
        description: "Review maintenance and repair controls",
        area: Area::Recovery,
        keywords: "cleanup repair retention",
    },
    Destination {
        view: "Project and diagnostics archives",
        title: "Support exports",
        description: "Diagnostics bundles, export and restore",
        area: Area::Recovery,
        keywords: "archive support download backup",
    },
    Destination {
        view: "Settings — activity mode",
        title: "Activity mode",
        description: "Review what the Hub records",
        area: Area::Recovery,
        keywords: "telemetry logging traces enabled disabled capture retention",
    },
];

fn matches(destination: &Destination, query: &str, locale: crate::settings::Locale) -> bool {
    let text = format!(
        "{} {} {} {} {}",
        destination.view,
        translations::text(locale, destination.title),
        translations::text(locale, destination.description),
        destination.area.label(locale),
        destination.keywords
    )
    .to_lowercase();
    query
        .to_lowercase()
        .split_whitespace()
        .all(|word| text.contains(word))
}

fn safe_text(text: &str, limit: usize) -> String {
    let sanitized = inspector::sanitized_record(&Value::String(text.to_owned()));
    let text = sanitized
        .as_str()
        .unwrap_or("Unavailable")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let mut chars = text.chars();
    let mut result: String = chars.by_ref().take(limit).collect();
    if chars.next().is_some() {
        result.push('…');
    }
    result
}

fn stale(snapshot: &Value) -> bool {
    snapshot["snapshot_stale"] == true
        || snapshot.pointer("/headless/heartbeat_stale") == Some(&Value::Bool(true))
}

#[derive(Debug, PartialEq, Eq)]
enum Health {
    Unavailable,
    Warming,
    Stale,
    Attention,
    Responding,
    Unverified,
}

impl Health {
    fn from_snapshot(snapshot: Option<&Value>, service: Option<bool>, issues: &[Issue]) -> Self {
        if service == Some(false) || snapshot.is_some_and(|s| s["hub_online"] == false) {
            return Self::Unavailable;
        }
        let Some(snapshot) = snapshot else {
            return Self::Unverified;
        };
        if snapshot["snapshot_warming"] == true {
            return Self::Warming;
        }
        if stale(snapshot) {
            return Self::Stale;
        }
        if !issues.is_empty() || snapshot["degraded"] == true {
            return Self::Attention;
        }
        if snapshot["hub_online"] == true {
            Self::Responding
        } else {
            Self::Unverified
        }
    }

    fn title(&self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Unavailable => translations::text(locale, "Hub unavailable"),
            Self::Warming => translations::text(locale, "Preparing status"),
            Self::Stale => translations::text(locale, "Status needs a refresh"),
            Self::Attention => translations::text(locale, "Signals need attention"),
            Self::Responding => translations::text(locale, "Hub responding"),
            Self::Unverified => translations::text(locale, "Status not verified"),
        }
    }

    fn detail(&self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Unavailable => {
                translations::text(locale, "The latest service check could not reach the Hub.")
            }
            Self::Warming => {
                translations::text(locale, "The Hub is preparing its first status snapshot.")
            }
            Self::Stale => translations::text(
                locale,
                "Last reported values are retained; current health is unknown.",
            ),
            Self::Attention => translations::text(
                locale,
                "Review the reported signals below to choose the next step.",
            ),
            Self::Responding => translations::text(
                locale,
                "Process liveness is reported. Each source has its own availability.",
            ),
            Self::Unverified => translations::text(
                locale,
                "Refresh to request current health and workload evidence.",
            ),
        }
    }

    fn color(&self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Responding => theme::status_color(ui, Some(true)),
            Self::Attention | Self::Stale | Self::Unavailable => ui.visuals().warn_fg_color,
            Self::Warming | Self::Unverified => theme::muted(ui),
        }
    }
}

#[derive(Debug)]
struct Issue {
    title: String,
    detail: String,
    view: &'static str,
    runtime_tab: Option<usize>,
    critical: bool,
}

fn search_runtime_tab(name: &str) -> Option<usize> {
    match name {
        "embeddings" => Some(0),
        "reranker" => Some(1),
        _ => None,
    }
}

fn dependency_destination(name: &str) -> &'static str {
    match name {
        "scheduler" => "Scheduler queue",
        "telemetry.summary" => "Telemetry history",
        "debug_traces" => "Trace index",
        "headless" => "Process sessions",
        "accelerators" | "background_gpu" | "vram_balancer" => "GPU",
        "model_execution" => "Execution routes",
        "async_jobs" => "Async jobs",
        "work_orchestrator" => "Work orders",
        "recovery" => "Recovery journal",
        "agent_state" => "Agent storage",
        "embeddings" | "reranker" => "Search runtimes",
        name if name.starts_with("preprocessing.") => "Projects",
        name if name.starts_with("ollama") => "Ollama management",
        _ => "Diagnostics",
    }
}

fn issues(snapshot: Option<&Value>, locale: crate::settings::Locale) -> Vec<Issue> {
    let Some(snapshot) = snapshot else {
        return Vec::new();
    };
    // Warming is already explained in the health ribbon, not a component failure.
    if snapshot["snapshot_warming"] == true {
        return Vec::new();
    }
    let mut result = Vec::new();
    if let Some(dependencies) = snapshot["dependency_status"].as_object() {
        for (name, state) in dependencies {
            if state["degraded"] != true {
                continue;
            }
            let title = format!(
                "{} {}",
                super::records::localized_column_label(locale, name),
                translations::text(locale, "needs attention")
            );
            let detail = state["reason"]
                .as_str()
                .filter(|s| !s.trim().is_empty())
                .unwrap_or(translations::text(
                    locale,
                    "The latest dependency check reported degraded availability.",
                ));
            result.push(Issue {
                title: safe_text(&title, 110),
                detail: safe_text(detail, 220),
                view: dependency_destination(name),
                runtime_tab: search_runtime_tab(name),
                critical: state["critical"] == true
                    || state["severity"] == "critical"
                    || matches!(name.as_str(), "scheduler" | "recovery" | "model_execution"),
            });
        }
    }
    if snapshot["ollama_online"] == false
        && !result.iter().any(|issue| issue.view == "Ollama management")
    {
        result.push(Issue {
            title: translations::text(locale, "Model runtime unavailable").into(),
            detail: translations::text(
                locale,
                "The status snapshot reports that Ollama is offline.",
            )
            .into(),
            view: "Ollama management",
            runtime_tab: None,
            critical: true,
        });
    }
    if snapshot.pointer("/recovery/journal_available") == Some(&Value::Bool(false))
        && !result.iter().any(|issue| issue.view == "Recovery journal")
    {
        result.push(Issue {
            title: translations::text(locale, "Recovery journal unavailable").into(),
            detail: safe_text(
                snapshot
                    .pointer("/recovery/journal_unavailable_reason")
                    .and_then(Value::as_str)
                    .unwrap_or(translations::text(
                        locale,
                        "The request journal could not be read.",
                    )),
                220,
            ),
            view: "Recovery journal",
            runtime_tab: None,
            critical: true,
        });
    }
    if let Some(error) = snapshot
        .pointer("/debug_traces/error")
        .and_then(Value::as_str)
    {
        if !error.is_empty() && !result.iter().any(|issue| issue.view == "Trace index") {
            result.push(Issue {
                title: translations::text(locale, "Trace storage needs attention").into(),
                detail: safe_text(error, 220),
                view: "Trace index",
                runtime_tab: None,
                critical: false,
            });
        }
    }
    if let Some(breakers) = snapshot["circuit_breakers"].as_object() {
        for (name, breaker) in breakers {
            if breaker["open"] == true {
                result.push(Issue {
                    title: format!(
                        "{} {}",
                        safe_text(name, 70),
                        translations::text(locale, "circuit is open")
                    ),
                    detail: translations::text(
                        locale,
                        "An open protection circuit was reported by the Hub.",
                    )
                    .into(),
                    view: "Recovery journal",
                    runtime_tab: None,
                    critical: true,
                });
            }
        }
    }
    if result.is_empty() && snapshot["degraded"] == true {
        result.push(Issue {
            title: translations::text(locale, "Runtime reports degraded health").into(),
            detail: translations::text(
                locale,
                "Open Doctor to inspect the available diagnostic checks.",
            )
            .into(),
            view: "Diagnostics",
            runtime_tab: None,
            critical: false,
        });
    }
    result.sort_by(|left, right| right.critical.cmp(&left.critical));
    result
}

fn visible_issue_indices(items: &[Issue], show_all: bool) -> Vec<usize> {
    if show_all {
        return (0..items.len()).collect();
    }
    let mut visible: Vec<_> = items
        .iter()
        .enumerate()
        .filter_map(|(index, issue)| issue.critical.then_some(index))
        .collect();
    if visible.is_empty() && !items.is_empty() {
        visible.push(0);
    }
    visible
}

#[derive(Debug, PartialEq, Eq)]
enum Count {
    Value(u64),
    Stale(Option<u64>),
    Unavailable,
    Disabled,
    Warming,
}

impl Count {
    fn label(&self, locale: crate::settings::Locale) -> String {
        match self {
            Self::Value(value) => value.to_string(),
            Self::Stale(_) => translations::text(locale, "Stale").into(),
            Self::Unavailable => translations::text(locale, "Unavailable").into(),
            Self::Disabled => translations::text(locale, "Disabled").into(),
            Self::Warming => translations::text(locale, "Warming").into(),
        }
    }

    fn detail(&self, locale: crate::settings::Locale) -> String {
        match self {
            Self::Value(_) => translations::text(locale, "Reported total").into(),
            Self::Stale(Some(value)) => {
                format!("{} {value}", translations::text(locale, "Last reported:"))
            }
            Self::Stale(None) => translations::text(locale, "No current count").into(),
            Self::Unavailable => translations::text(locale, "No reported count").into(),
            Self::Disabled => translations::text(locale, "Recording is off").into(),
            Self::Warming => translations::text(locale, "Snapshot in progress").into(),
        }
    }
}

fn count(snapshot: Option<&Value>, service: Option<bool>, path: &str, dependency: &str) -> Count {
    let Some(snapshot) = snapshot else {
        return Count::Unavailable;
    };
    let value = snapshot.pointer(path).and_then(Value::as_u64);
    if snapshot["snapshot_warming"] == true {
        return Count::Warming;
    }
    let state = &snapshot["dependency_status"][dependency];
    let telemetry = dependency == "telemetry.summary";
    if service == Some(false)
        || snapshot["hub_online"] == false
        || stale(snapshot)
        || state["stale"] == true
        || (telemetry
            && (snapshot["summary_cache_stale"] == true
                || snapshot["observability"]["stale"] == true
                || snapshot["observability"]["summary_cache_stale"] == true))
    {
        return Count::Stale(value);
    }
    if state["degraded"] == true {
        return Count::Unavailable;
    }
    if telemetry && snapshot["observability"]["enabled"] == false {
        return Count::Disabled;
    }
    value.map(Count::Value).unwrap_or(Count::Unavailable)
}

fn recording_labels(
    snapshot: Option<&Value>,
    locale: crate::settings::Locale,
) -> (&'static str, &'static str) {
    let Some(snapshot) = snapshot else {
        return (
            translations::text(locale, "Telemetry unknown"),
            translations::text(locale, "Trace capture unknown"),
        );
    };
    if snapshot["snapshot_warming"] == true {
        return (
            translations::text(locale, "Telemetry unknown"),
            translations::text(locale, "Trace capture unknown"),
        );
    }
    let unavailable = |name: &str| {
        let state = &snapshot["dependency_status"][name];
        state["degraded"] == true && state["stale"] != true
    };
    let telemetry = &snapshot["observability"];
    let telemetry_label = if unavailable("telemetry.summary") {
        translations::text(locale, "Telemetry unknown")
    } else if telemetry["enabled"] == false {
        translations::text(locale, "Telemetry disabled")
    } else {
        match telemetry["mode"].as_str() {
            Some("minimal") => translations::text(locale, "Minimal telemetry"),
            Some("full") => translations::text(locale, "Full telemetry"),
            _ if telemetry["enabled"] == true => translations::text(locale, "Telemetry enabled"),
            _ => translations::text(locale, "Telemetry unknown"),
        }
    };
    let traces = match (!unavailable("debug_traces"))
        .then(|| {
            snapshot
                .pointer("/debug_traces/enabled")
                .and_then(Value::as_bool)
        })
        .flatten()
    {
        Some(true) => translations::text(locale, "Trace capture on"),
        Some(false) => translations::text(locale, "Trace capture off"),
        None => translations::text(locale, "Trace capture unknown"),
    };
    (telemetry_label, traces)
}

fn highlight_value(
    locale: crate::settings::Locale,
    value: &Value,
    available: bool,
    stale: bool,
    usd: bool,
) -> String {
    let number = value.as_f64().filter(|value| value.is_finite());
    let Some(number) = number.filter(|_| available || stale) else {
        return translations::text(locale, "Unknown").into();
    };
    let value = if usd {
        format!("${number:.4}")
    } else {
        format!("{number:.0}")
    };
    if stale {
        format!("{} {value}", translations::text(locale, "Last reported:"))
    } else {
        value
    }
}

fn resident_model_label(
    snapshot: &Value,
    locale: crate::settings::Locale,
    last_reported: bool,
) -> String {
    let dependency = &snapshot["dependency_status"]["runtime.loaded_model_details"];
    if dependency["degraded"] == true
        || (snapshot["success"] == false && dependency["degraded"] != false)
    {
        return translations::text(locale, "Unknown").into();
    }
    let last_reported = last_reported || dependency["stale"] == true;
    let state = crate::summary::resident_inventory(snapshot);
    let state_label = translations::text(locale, state);
    if state == "None loaded" && last_reported {
        return format!("{} {state_label}", translations::text(locale, "Last reported:"));
    }
    if state != "Loaded" && state != "Partial" {
        return state_label.into();
    }
    let names = snapshot["loaded_model_details"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|model| model["name"].as_str())
        .chain(
            snapshot["loaded_models"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str),
        )
        .map(|name| safe_text(name, 70))
        .collect::<std::collections::BTreeSet<_>>();
    let value = if names.is_empty() {
        state_label.into()
    } else {
        let names = names.into_iter().collect::<Vec<_>>().join(", ");
        if state == "Partial" {
            format!("{state_label}: {names}")
        } else {
            names
        }
    };
    if last_reported && state != "Unknown" && state != "Stale" {
        format!("{} {value}", translations::text(locale, "Last reported:"))
    } else {
        value
    }
}

fn diagnostic_scope_label(locale: crate::settings::Locale, scope: &str) -> &'static str {
    let key = match scope {
        "window" => "Rolling time window",
        "process" => "Current Hub run",
        _ => "Unknown",
    };
    translations::text(locale, key)
}

fn diagnostic_window_label(
    locale: crate::settings::Locale,
    scope: Option<&str>,
    window_days: Option<u64>,
) -> String {
    match scope {
        Some("process") => translations::text(locale, "Since this Hub started").into(),
        Some("window") => window_days
            .map(|days| format!("{days} {}", translations::text(locale, "days")))
            .unwrap_or_else(|| translations::text(locale, "Unknown").into()),
        _ => translations::text(locale, "Unknown").into(),
    }
}

fn diagnostic_scope_detail(locale: crate::settings::Locale, scope: &str) -> String {
    format!(
        "{}: {}",
        translations::text(locale, "Scope"),
        safe_text(scope, 100)
    )
}

fn diagnostic_highlights(
    ui: &mut egui::Ui,
    snapshot: Option<&Value>,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<&'static str> {
    let mut selected = None;
    ui.add_space(4.0);
    ui.label(theme::title(
        translations::text(locale, "At a glance"),
        15.0,
    ));
    let Some(snapshot) = snapshot else {
        ui.small(translations::text(
            locale,
            "Metrics are unknown until a status snapshot is available.",
        ));
        return None;
    };
    let obs = &snapshot["observability"];
    let obs_stale = stale(snapshot)
        || snapshot["snapshot_cached"] == true
        || snapshot["hub_online"] == false
        || snapshot["summary_cache_stale"] == true
        || obs["stale"] == true
        || obs["summary_cache_stale"] == true
        || snapshot["dependency_status"]["telemetry.summary"]["stale"] == true;
    let available = obs["data_available"] == true && !obs_stale;
    let freshness = if obs_stale {
        translations::text(locale, "Last reported")
    } else if available {
        translations::text(locale, "Current snapshot")
    } else {
        translations::text(locale, "Unknown")
    };
    let raw_scope = obs["scope"].as_str();
    let scope = raw_scope
        .map(|value| diagnostic_scope_label(locale, value))
        .unwrap_or_else(|| translations::text(locale, "Unknown"));
    let window = diagnostic_window_label(locale, raw_scope, obs["window_days"].as_u64());
    ui.horizontal_wrapped(|ui| {
        theme::badge(ui, freshness, theme::muted(ui));
        ui.small(format!(
            "{}: {scope} · {}: {window}",
            translations::text(locale, "Scope"),
            translations::text(locale, "Window")
        ));
    });
    if let Some(raw_scope) = raw_scope {
        ui.collapsing(translations::text(locale, "Technical details"), |ui| {
            ui.monospace(diagnostic_scope_detail(locale, raw_scope));
        });
    }
    let scenario = obs
        .get("cloud_usage_scenario")
        .filter(|value| value["interpretation"] == "modeled_not_measured");
    let profile = scenario
        .and_then(|value| value["pricing"]["profile"].as_str())
        .map(|name| safe_text(name, 70))
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    ui.small(format!(
        "{}: {profile} · {}",
        translations::text(locale, "Pricing profile"),
        translations::text(locale, "USD estimates are not billing data")
    ));
    let scenario_cost = scenario
        .and_then(|value| value["estimated_cost_delta_usd"]["total"].as_f64())
        .filter(|value| value.is_finite())
        .map(|value| format!("{value:+.4} USD"))
        .map(|value| {
            if obs_stale {
                format!("{} {value}", translations::text(locale, "Last reported:"))
            } else {
                value
            }
        })
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    let metrics = [
        ("Modeled scenario USD impact", scenario_cost),
        (
            "Estimated net cloud-token delta",
            highlight_value(
                locale,
                &obs["net_cloud_token_delta_est"],
                available,
                obs_stale,
                false,
            ),
        ),
    ];
    let columns = if ui.available_width() >= 280.0 { 2 } else { 1 };
    for row in metrics.chunks(columns) {
        ui.columns(row.len(), |columns| {
            for (ui, (title, value)) in columns.iter_mut().zip(row) {
                let series = if *title == "Modeled scenario USD impact" { 2 } else { 0 };
                theme::series_card(ui, series).inner_margin(8).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.add(egui::Label::new(egui::RichText::new(translations::text(locale, title))
                        .small().color(theme::muted(ui))).wrap());
                    ui.add(egui::Label::new(theme::title(value, 18.0).color(
                        if obs_stale || value == translations::text(locale, "Unknown") {
                            theme::muted(ui)
                        } else {
                            theme::series_color(ui, series)
                        },
                    )).wrap());
                });
            }
        });
    }
    let tokens = scenario.map(|value| &value["estimated_tokens"]).filter(|value| !value.is_null());
    let components = match locale {
        crate::settings::Locale::English => ["Agent output", "Cache reads", "Repository input", "Modeled net change"],
        crate::settings::Locale::Czech => ["Výstup agenta", "Čtení z cache", "Vstup z repozitáře", "Modelovaná čistá změna"],
    };
    ui.horizontal_wrapped(|ui| {
        ui.strong(translations::text(locale, "Modeled scenario token components"));
        if obs_stale {
            ui.small(translations::text(locale, "Last reported"));
        }
    });
    if let Some(tokens) = tokens.and_then(Value::as_object) {
        // Net delta has a separate accounting boundary. Never count it as a component.
        let keys = ["agent_output", "cache_read", "repository_slice"];
        let counts = keys.map(|key| tokens.get(key).and_then(Value::as_u64));
        if let [Some(a), Some(b), Some(c)] = counts {
            let parts = [a, b, c].into_iter().enumerate()
                .map(|(i, count)| (components[i], count, theme::series_color(ui, i)))
                .collect::<Vec<_>>();
            theme::distribution_track(ui, &parts);
        }
        ui.horizontal_wrapped(|ui| {
            for (i, key) in keys.into_iter().chain(["net_cloud_delta"]).enumerate() {
                let number = tokens.get(key).filter(|n| n.is_number()).map(crate::records::display)
                    .unwrap_or_else(|| translations::text(locale, "Unknown").into());
                let color = if i == 3 || obs_stale { theme::muted(ui) } else { theme::series_color(ui, i) };
                ui.colored_label(color, format!("{} · {number}", components[i])).on_hover_text(key);
            }
        });
    } else {
        ui.label(translations::text(locale, "Unknown"));
    }
    if let Some(scenario) = scenario {
        ui.collapsing(translations::text(locale, "Scenario assumptions"), |ui| {
            if let Some(items) = scenario["assumptions"].as_object() {
                for (key, value) in items {
                    ui.add(egui::Label::new(format!("{key} · {}", crate::records::display(value))).wrap());
                }
            } else if !scenario["assumptions"].is_null() {
                ui.label(crate::records::display(&scenario["assumptions"]));
            }
            if let Some(tokens) = tokens {
                ui.monospace(crate::records::display(tokens));
            }
        });
    }
    if scenario.is_some_and(|value| value["delta_convention"] == "positive_is_modeled_savings") {
        ui.small(translations::text(
            locale,
            "Positive values mean modeled savings; values are heuristic.",
        ));
    }
    if scenario.is_some_and(|value| value["status"] == "incomplete") {
        ui.small(translations::text(
            locale,
            "Scenario accounting boundary is incomplete; totals may omit records.",
        ));
    }
    ui.horizontal_wrapped(|ui| {
        ui.label(format!(
            "{}: {}",
            translations::text(locale, "Resident model"),
            resident_model_label(
                snapshot,
                locale,
                obs_stale || snapshot["loaded_model_inventory_stale"] == true,
            )
        ));
        ui.small(translations::text(
            locale,
            "Resident inventory does not prove which model handled a request.",
        ));
    });
    ui.horizontal_wrapped(|ui| {
        for (title, view) in [
            ("Telemetry report", "Telemetry report"),
            ("Resident inventory", "Resident inventory"),
            ("Endpoint analytics", "Endpoint analytics"),
        ] {
            if ui
                .add_enabled(
                    enabled && view_destination(view).is_some(),
                    egui::Button::new(translations::text(locale, title)).small(),
                )
                .clicked()
            {
                selected = Some(view);
            }
        }
    });
    selected
}

fn error_guidance(error_type: &str) -> &'static str {
    match error_type {
        "model_timeout" | "timeout" | "deadline_exceeded" =>
            "The time limit expired. Check the trace for queue and execution times before retrying.",
        "model_output_truncated" =>
            "The response was cut short. Inspect the output limit in the request trace.",
        "request_journal_unavailable" =>
            "The Hub could not access its journal. Check recovery status before repeating a write.",
        "permission_denied" | "access_denied" =>
            "Access was denied. Check the operation and its permissions.",
        _ => "Check the source and time of the error against the log.",
    }
}

fn error_group_key(group: &Value) -> Option<[String; 4]> {
    let fingerprint = group["fingerprint"].as_str().filter(|s| !s.is_empty())?;
    Some([
        fingerprint.to_owned(),
        group["error_type"].as_str()?.to_owned(),
        group["component"].as_str()?.to_owned(),
        group["operation"].as_str()?.to_owned(),
    ])
}

fn unavailable_error_groups(ui: &mut egui::Ui, locale: crate::settings::Locale) {
    ui.small(translations::text(locale, "Error groups are unavailable from this snapshot."));
    ui.small(translations::text(locale, "Refresh status. If error recording is off, enable Detailed telemetry in Tools."));
}

fn recent_error_groups(
    ui: &mut egui::Ui,
    snapshot: Option<&Value>,
    enabled: bool,
    locale: crate::settings::Locale,
    inspected: &mut Option<[String; 4]>,
    log_context: &mut Option<String>,
) -> Option<&'static str> {
    let mut selected = None;
    ui.label(theme::title(
        translations::text(locale, "Recent error groups"),
        14.0,
    ));
    ui.small(translations::text(
        locale,
        "Groups combine component and operation; Recent errors opens individual records.",
    ));
    let Some(snapshot) = snapshot else {
        unavailable_error_groups(ui, locale);
        return None;
    };
    let observability = &snapshot["observability"];
    if observability["enabled"] == false {
        ui.small(translations::text(locale, "Error recording is off. Enable Detailed telemetry in Tools to collect future errors."));
    } else if observability["data_available"] != true
        || stale(snapshot)
        || snapshot["snapshot_cached"] == true
        || snapshot["outcome_unknown"] == true
        || snapshot["snapshot_warming"] == true
        || snapshot["hub_online"] == false
        || observability["stale"] == true
        || observability["summary_cache_stale"] == true
        || snapshot["dependency_status"]["telemetry.summary"]["stale"] == true
        || snapshot["dependency_status"]["telemetry.summary"]["degraded"] == true
    {
        unavailable_error_groups(ui, locale);
    } else {
        match observability["recent_errors"].as_array() {
            Some(groups) if groups.is_empty() => {
                ui.small(translations::text(
                    locale,
                    "No error groups reported for this period.",
                ));
            }
            Some(groups) => {
                let mut ordered: Vec<_> = groups.iter().collect();
                ordered.sort_by(|left, right| {
                    right["last_seen"]
                        .as_f64()
                        .unwrap_or_default()
                        .total_cmp(&left["last_seen"].as_f64().unwrap_or_default())
                        .then_with(|| right["count"].as_u64().cmp(&left["count"].as_u64()))
                        .then_with(|| {
                            left["error_type"]
                                .as_str()
                                .cmp(&right["error_type"].as_str())
                        })
                });
                for group in ordered {
                    let error_type = group["error_type"]
                        .as_str()
                        .filter(|value| !value.is_empty())
                        .unwrap_or(translations::text(locale, "Unknown"));
                    let component = group["component"]
                        .as_str()
                        .filter(|value| !value.is_empty())
                        .unwrap_or(translations::text(locale, "Unknown"));
                    let operation = group["operation"]
                        .as_str()
                        .filter(|value| !value.is_empty())
                        .unwrap_or(translations::text(locale, "Unknown"));
                    ui.horizontal_wrapped(|ui| {
                        if inspected.is_some() && error_group_key(group).as_ref() == inspected.as_ref() {
                            theme::badge(ui, translations::text(locale, "Last inspected"), theme::muted(ui));
                        }
                        ui.strong(safe_text(error_type, 70));
                        let count = group["count"].as_u64().map_or_else(
                            || translations::text(locale, "Unknown").into(),
                            |count| count.to_string(),
                        );
                        theme::badge(ui, &count, ui.visuals().warn_fg_color);
                        ui.small(format!(
                            "{} · {}",
                            safe_text(component, 60),
                            safe_text(operation, 60)
                        ));
                        if let Some(last_seen) = group["last_seen"].as_f64() {
                            let now = std::time::SystemTime::now()
                                .duration_since(std::time::UNIX_EPOCH)
                                .ok()
                                .map(|duration| duration.as_secs_f64());
                            if let Some(relative) = super::records::localized_relative_time(
                                locale,
                                "last_seen",
                                &Value::from(last_seen),
                                now,
                            ) {
                                ui.small(format!(
                                    "{}: {relative}",
                                    translations::text(locale, "Last seen")
                                ));
                            }
                        } else {
                            ui.small(format!(
                                "{}: {}",
                                translations::text(locale, "Last seen"),
                                translations::text(locale, "Unknown")
                            ));
                        }
                    });
                    if let Some(message) = group["safe_message"]
                        .as_str()
                        .filter(|value| !value.is_empty())
                    {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(safe_text(message, 180))
                                    .size(13.0)
                                    .color(theme::muted(ui)),
                            )
                            .wrap(),
                        );
                    }
                    ui.label(translations::text(locale, error_guidance(error_type)));
                    if let (Some(count), Some(recovered)) =
                        (group["count"].as_u64(), group["recovered_count"].as_u64())
                    {
                        if recovered <= count && count > 0 {
                            ui.small(format!("{} {recovered} / {count}",
                                translations::text(locale, "Recovered")));
                        }
                    }
                    if ui.add_enabled(
                        enabled,
                        egui::Button::new(translations::text(locale, "Choose log source")),
                    ).clicked() {
                        *inspected = error_group_key(group);
                        *log_context = Some(format!("{} · {} · {}",
                            safe_text(error_type, 70), safe_text(component, 60), safe_text(operation, 60)));
                    }
                    ui.separator();
                }
            }
            None => {
                unavailable_error_groups(ui, locale);
            }
        }
    }
    if ui
        .add_enabled(
            enabled && view_destination("Recent errors").is_some(),
            egui::Button::new(translations::text(locale, "Open recent errors")),
        )
        .clicked()
    {
        selected = Some("Recent errors");
    }
    selected
}

#[derive(Clone, Copy)]
struct RuntimeTrendPoint {
    observed_at: f64,
    queued: Option<f64>,
    running: Option<f64>,
}

fn runtime_trend_points(snapshot: Option<&Value>) -> Vec<RuntimeTrendPoint> {
    let Some(rows) = snapshot
        .and_then(|snapshot| snapshot["observability"]["runtime_work_snapshots"].as_array())
    else {
        return Vec::new();
    };
    let mut points = rows
        .iter()
        .filter_map(|row| {
            let observed_at = row["created_at"].as_f64()?;
            observed_at.is_finite().then_some(RuntimeTrendPoint {
                observed_at,
                queued: row["queued"].as_u64().map(|value| value as f64),
                running: row["inflight"].as_u64().map(|value| value as f64),
            })
        })
        .collect::<Vec<_>>();
    points.sort_by(|left, right| left.observed_at.total_cmp(&right.observed_at));
    points
}

fn draw_runtime_series(
    ui: &egui::Ui,
    plot: egui::Rect,
    values: &[Option<f64>],
    maximum: f64,
    color: egui::Color32,
) {
    let denominator = values.len().saturating_sub(1).max(1) as f32;
    let points = values
        .iter()
        .enumerate()
        .map(|(index, value)| {
            value
                .filter(|value| value.is_finite() && *value >= 0.0)
                .map(|value| {
                    egui::pos2(
                        plot.left() + plot.width() * index as f32 / denominator,
                        plot.bottom() - (value / maximum) as f32 * plot.height(),
                    )
                })
        })
        .collect::<Vec<_>>();
    for pair in points.windows(2) {
        if let [Some(from), Some(to)] = pair {
            ui.painter()
                .line_segment([*from, *to], egui::Stroke::new(1.8, color));
        }
    }
    for point in points.iter().flatten() {
        ui.painter().circle_filled(*point, 2.5, color);
    }
}

fn runtime_work_trend(
    ui: &mut egui::Ui,
    snapshot: Option<&Value>,
    locale: crate::settings::Locale,
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_width(ui.available_width());
        theme::section_heading(
            ui,
            translations::text(locale, "Runtime work trend"),
            translations::text(
                locale,
                "Queued and running work from periodic Hub snapshots; values are job counts.",
            ),
        );
        let Some(snapshot) = snapshot else {
            ui.small(translations::text(
                locale,
                "Runtime trend unavailable from this snapshot.",
            ));
            return;
        };
        let observability = &snapshot["observability"];
        if observability["enabled"] == false
            || observability["data_available"] != true
            || stale(snapshot)
            || snapshot["snapshot_cached"] == true
            || snapshot["outcome_unknown"] == true
            || snapshot["snapshot_warming"] == true
            || snapshot["hub_online"] == false
            || observability["stale"] == true
            || observability["summary_cache_stale"] == true
            || snapshot["dependency_status"]["telemetry.summary"]["stale"] == true
            || snapshot["dependency_status"]["telemetry.summary"]["degraded"] == true
        {
            ui.small(translations::text(
                locale,
                "Runtime trend unavailable from this snapshot.",
            ));
            return;
        }
        let points = runtime_trend_points(Some(snapshot));
        let Some(latest) = points.last() else {
            ui.small(translations::text(
                locale,
                "No runtime samples have been recorded.",
            ));
            return;
        };
        ui.horizontal_wrapped(|ui| {
            for (label, value) in [
                ("Queued jobs", latest.queued),
                ("Running jobs", latest.running),
            ] {
                let value = value.map_or_else(
                    || translations::text(locale, "Not reported").to_owned(),
                    |value| format!("{value:.0}"),
                );
                ui.small(format!("{}: {value}", translations::text(locale, label)));
            }
        });
        let queued = points.iter().map(|point| point.queued).collect::<Vec<_>>();
        let running = points.iter().map(|point| point.running).collect::<Vec<_>>();
        let has_trend = [queued.as_slice(), running.as_slice()]
            .iter()
            .any(|series| series.iter().filter(|value| value.is_some()).count() >= 2);
        if points.len() < 2 {
            ui.small(translations::text(
                locale,
                "One sample · trend needs another observation.",
            ));
        } else if !has_trend {
            ui.small(translations::text(
                locale,
                "Not enough reported values to draw a trend.",
            ));
        } else {
            ui.horizontal_wrapped(|ui| {
                theme::badge(
                    ui,
                    translations::text(locale, "Queued jobs"),
                    theme::accent(ui),
                );
                theme::badge(
                    ui,
                    translations::text(locale, "Running jobs"),
                    theme::status_color(ui, Some(true)),
                );
                ui.small(translations::text(locale, "Job counts"));
            });
            let (rect, _) = ui.allocate_exact_size(
                egui::vec2(ui.available_width().max(1.0), 72.0),
                egui::Sense::hover(),
            );
            ui.painter()
                .rect_filled(rect, 5.0, ui.visuals().faint_bg_color);
            let plot = rect.shrink2(egui::vec2(8.0, 6.0));
            let grid = egui::Stroke::new(1.0, ui.visuals().window_stroke.color.gamma_multiply(0.6));
            for fraction in [0.0, 0.5, 1.0] {
                let y = plot.bottom() - plot.height() * fraction;
                ui.painter().line_segment(
                    [egui::pos2(plot.left(), y), egui::pos2(plot.right(), y)],
                    grid,
                );
            }
            let maximum = queued
                .iter()
                .chain(&running)
                .flatten()
                .copied()
                .filter(|value| value.is_finite() && *value >= 0.0)
                .fold(1.0, f64::max);
            draw_runtime_series(ui, plot, &queued, maximum, theme::accent(ui));
            draw_runtime_series(
                ui,
                plot,
                &running,
                maximum,
                theme::status_color(ui, Some(true)),
            );
        }
        let incomplete = points
            .iter()
            .filter(|point| point.queued.is_none() || point.running.is_none())
            .count();
        if incomplete > 0 {
            ui.small(
                translations::text(
                    locale,
                    "{incomplete} of {total} samples lack queued or running counts; gaps are not connected.",
                )
                .replace("{incomplete}", &incomplete.to_string())
                .replace("{total}", &points.len().to_string()),
            );
        }
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .ok()
            .map(|duration| duration.as_secs_f64());
        let from =
            super::records::relative_time("created_at", &Value::from(points[0].observed_at), now)
                .unwrap_or_else(|| translations::text(locale, "Time unavailable").into());
        let to = super::records::relative_time("created_at", &Value::from(latest.observed_at), now)
            .unwrap_or_else(|| translations::text(locale, "Time unavailable").into());
        ui.small(format!(
            "{} {} · {from} → {to}",
            points.len(),
            translations::text(locale, "samples")
        ));
    });
}

fn interactive_card(
    ui: &mut egui::Ui,
    id: impl std::hash::Hash + std::fmt::Debug,
    label: &str,
    enabled: bool,
    content: impl FnOnce(&mut egui::Ui),
) -> egui::Response {
    let compact = compact_health_viewport(ui);
    ui.add_enabled_ui(enabled, |ui| {
        let frame = theme::card(ui)
            .inner_margin(if compact { 8 } else { 12 })
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = 4.0;
                content(ui);
            });
        let response = ui
            .interact(
                frame.response.rect,
                ui.make_persistent_id(id),
                egui::Sense::click(),
            )
            .on_hover_cursor(egui::CursorIcon::PointingHand);
        response
            .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), label));
        if response.hovered() || response.has_focus() {
            ui.painter().rect_stroke(
                frame.response.rect,
                12.0,
                egui::Stroke::new(1.5, theme::accent(ui)),
                egui::StrokeKind::Inside,
            );
        }
        response
    })
    .inner
}

fn quick_action(
    ui: &mut egui::Ui,
    title: &'static str,
    detail: &'static str,
    view: &'static str,
    enabled: bool,
    locale: crate::settings::Locale,
) -> bool {
    let active = enabled && view_destination(view).is_some();
    let name = translations::text(locale, title);
    let hint = translations::text(locale, detail);
    if compact_health_viewport(ui) {
        return ui.add_enabled(active, egui::Button::new(name).small())
            .on_hover_text(hint)
            .clicked();
    }
    interactive_card(ui, ("health_shortcut", view), name, active, |ui| {
        ui.add(egui::Label::new(theme::title(name, 15.0).color(theme::accent(ui))).wrap());
        ui.add(egui::Label::new(egui::RichText::new(hint).small().color(theme::muted(ui))).wrap());
    }).clicked()
}

fn health_ribbon(
    ui: &mut egui::Ui,
    health: &Health,
    snapshot: Option<&Value>,
    locale: crate::settings::Locale,
) {
    let compact = compact_health_viewport(ui);
    theme::card(ui)
        .inner_margin(if compact { 4 } else { 12 })
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.spacing_mut().item_spacing.y = 3.0;
            ui.horizontal_wrapped(|ui| {
                let (rect, _) =
                    ui.allocate_exact_size(egui::vec2(12.0, 12.0), egui::Sense::hover());
                ui.painter()
                    .circle_filled(rect.center(), 4.0, health.color(ui));
                ui.label(theme::title(health.title(locale), if compact { 14.0 } else { 15.0 }))
                    .on_hover_text(health.detail(locale));
                {
                    let label = match health {
                        Health::Stale => translations::text(locale, "Stale"),
                        Health::Warming => translations::text(locale, "Warming"),
                        Health::Unavailable => translations::text(locale, "Unavailable"),
                        Health::Unverified => translations::text(locale, "Unverified"),
                        _ if snapshot.is_some_and(|s| s["snapshot_cached"] == true) => {
                            translations::text(locale, "Cached snapshot")
                        }
                        _ => translations::text(locale, "Latest snapshot"),
                    };
                    theme::badge(ui, label, health.color(ui));
                }
            });
            if !compact {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(health.detail(locale))
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                )
                .on_hover_text(health.detail(locale));
            }
        });
}

fn attention(
    ui: &mut egui::Ui,
    items: &[Issue],
    snapshot: Option<&Value>,
    health: &Health,
    state: &mut State,
    enabled: bool,
    locale: crate::settings::Locale,
    runtime_tab: &mut Option<usize>,
) -> Option<&'static str> {
    let mut selected = None;
    if items.is_empty() {
        let message = if matches!(health, Health::Responding)
            && snapshot
                .and_then(|s| s["dependency_status"].as_object())
                .is_some_and(|items| !items.is_empty())
        {
            translations::text(locale, "No degraded dependencies reported")
        } else if matches!(health, Health::Warming) {
            translations::text(locale, "Dependency checks are warming up")
        } else {
            translations::text(locale, "Dependency health has not been verified")
        };
        ui.add(
            egui::Label::new(
                egui::RichText::new(message)
                    .size(12.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        return selected;
    }
    let heading = if matches!(health, Health::Stale | Health::Unavailable) {
        translations::text(locale, "Last reported signals")
    } else {
        translations::text(locale, "Needs attention")
    };
    let heading = format!("{heading} · {}", items.len());
    let compact = compact_health_viewport(ui);
    ui.horizontal_wrapped(|ui| {
        ui.label(theme::title(heading, 13.0));
        let visible = visible_issue_indices(items, state.all_signals).len();
        let hidden = items.len().saturating_sub(visible);
        if hidden > 0 {
            if ui
                .small_button(
                    translations::text(locale, "Show more issues · {count}")
                        .replace("{count}", &hidden.to_string()),
                )
                .clicked()
            {
                state.all_signals = true;
            }
        } else if state.all_signals
            && ui
                .small_button(translations::text(locale, "Show less"))
                .clicked()
        {
            state.all_signals = false;
        }
    });
    let visible_issues = visible_issue_indices(items, state.all_signals);
    for index in visible_issues {
        let issue = &items[index];
        let response = ui
            .add_enabled_ui(enabled && view_destination(issue.view).is_some(), |ui| {
                let frame = egui::Frame::new()
                    .fill(
                        ui.visuals()
                            .warn_fg_color
                            .gamma_multiply(if ui.visuals().dark_mode { 0.08 } else { 0.04 }),
                    )
                    .corner_radius(8)
                    .inner_margin(egui::Margin::symmetric(
                        if compact { 8 } else { 10 },
                        if compact { 3 } else { 6 },
                    ))
                    .show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.spacing_mut().item_spacing.y = 2.0;
                        ui.horizontal_wrapped(|ui| {
                            if issue.critical {
                                theme::badge(
                                    ui,
                                    translations::text(locale, "Critical"),
                                    ui.visuals().error_fg_color,
                                );
                            }
                            ui.add(
                                egui::Label::new(theme::title(&issue.title, 12.0)).truncate(),
                            );
                        });
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(&issue.detail)
                                    .size(11.0)
                                    .color(theme::muted(ui)),
                            )
                            .truncate(),
                        );
                    });
                let response = ui
                    .interact(
                        frame.response.rect,
                        ui.make_persistent_id(("health_issue", index, &issue.title)),
                        egui::Sense::click(),
                    )
                    .on_hover_cursor(egui::CursorIcon::PointingHand);
                response.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), &issue.title)
                });
                if response.hovered() || response.has_focus() {
                    ui.painter().rect_stroke(
                        response.rect,
                        8.0,
                        egui::Stroke::new(1.0, theme::accent(ui)),
                        egui::StrokeKind::Inside,
                    );
                }
                response
            })
            .inner
            .on_hover_text(format!(
                "{}\n{}\nOpen {}",
                issue.title,
                issue.detail,
                translations::text(locale, super::view_label(issue.view))
            ));
        if response.clicked() {
            selected = Some(issue.view);
            *runtime_tab = issue.runtime_tab;
        }
    }
    selected
}

const WORK_METRICS: [(&str, &str, &str, &str); 3] = [
    (
        "Active requests",
        "/observability/active_request_count",
        "telemetry.summary",
        "Active requests",
    ),
    (
        "Queued jobs",
        "/scheduler/pending_jobs_total",
        "scheduler",
        "Scheduler queue",
    ),
    (
        "Running jobs",
        "/scheduler/inflight",
        "scheduler",
        "Scheduler running",
    ),
];

fn stale_workload(snapshot: Option<&Value>, service: Option<bool>) -> bool {
    WORK_METRICS.iter().any(|(_, path, dependency, _)| {
        matches!(count(snapshot, service, path, dependency), Count::Stale(_))
    })
}

fn workload(
    ui: &mut egui::Ui,
    snapshot: Option<&Value>,
    service: Option<bool>,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<&'static str> {
    let metrics = WORK_METRICS;
    let counts = metrics
        .iter()
        .map(|(_, path, dependency, _)| count(snapshot, service, path, dependency))
        .collect::<Vec<_>>();
    let mut selected = None;
    let compact = compact_health_viewport(ui);
    if !compact {
        ui.label(theme::title(
            translations::text(locale, "Work in progress"),
            13.0,
        ));
    }
    let mut row = |ui: &mut egui::Ui, label, view, count: &Count| {
        let detail = count.detail(locale);
        let response = interactive_card(
            ui,
            ("observability_metric", view),
            &format!(
                "{}: {}. {}",
                translations::text(locale, label),
                count.label(locale),
                detail
            ),
            enabled && view_destination(view).is_some(),
            |ui| {
                let color = if matches!(count, Count::Value(_)) {
                    theme::series_color(ui, match view {
                        "Scheduler running" => 0,
                        "Scheduler queue" => 1,
                        _ => 2,
                    })
                } else {
                    theme::muted(ui)
                };
                if compact {
                    ui.horizontal_wrapped(|ui| {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(translations::text(locale, label))
                                    .size(11.0)
                                    .color(theme::muted(ui)),
                            )
                            .truncate(),
                        );
                        ui.label(theme::title(count.label(locale), 17.0).color(color))
                            .on_hover_text(&detail);
                    });
                } else {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(translations::text(locale, label))
                                .size(11.0)
                                .color(theme::muted(ui)),
                        )
                        .wrap(),
                    );
                    ui.add(
                        egui::Label::new(
                            theme::title(
                                count.label(locale),
                                if matches!(count, Count::Value(_)) {
                                    24.0
                                } else {
                                    17.0
                                },
                            )
                            .color(color),
                        )
                        .wrap(),
                    )
                    .on_hover_text(&detail);
                    if !matches!(count, Count::Value(_)) {
                        ui.add(egui::Label::new(
                            egui::RichText::new(&detail).size(11.5).color(theme::muted(ui)),
                        ).wrap());
                    }
                }
            },
        );
        if response.clicked() {
            selected = Some(view);
        }
    };
    if compact {
        ui.columns(3, |columns| {
            for ((ui, (label, _, _, view)), count) in columns.iter_mut().zip(metrics).zip(&counts) {
                row(ui, label, view, count);
            }
        });
    } else if ui.available_width() < 450.0 {
        for ((label, _, _, view), count) in metrics.into_iter().zip(&counts) {
            row(ui, label, view, count);
        }
    } else {
        ui.columns(3, |columns| {
            for ((ui, (label, _, _, view)), count) in columns.iter_mut().zip(metrics).zip(&counts) {
                row(ui, label, view, count);
            }
        });
    }
    if let [_, Count::Value(queued), Count::Value(running)] = counts.as_slice() {
        theme::scheduler_chart(ui, locale, *running, *queued);
    }
    selected
}

fn directory(
    ui: &mut egui::Ui,
    state: &mut State,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<&'static str> {
    let mut selected = None;
    ui.add_space(5.0);
    let search_label = ui.label(theme::title(
        translations::text(locale, "Explore diagnostics"),
        16.0,
    ));
    let input = ui
        .add(
            egui::TextEdit::singleline(&mut state.query)
                .hint_text(translations::text(
                    locale,
                    "Search logs, queues, tokens, recovery…",
                ))
                .desired_width(f32::INFINITY),
        )
        .labelled_by(search_label.id);
    input.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::TextInput,
            ui.is_enabled(),
            translations::text(locale, "Search diagnostics"),
        )
    });
    ui.horizontal_wrapped(|ui| {
        for area in Area::ALL {
            if theme::tab(
                ui,
                area.label(locale),
                state.area == area && state.query.trim().is_empty(),
            )
            .clicked()
            {
                state.area = area;
                state.query.clear();
            }
        }
    });
    let searching = !state.query.trim().is_empty();
    let rows = DESTINATIONS
        .iter()
        .filter(|destination| {
            (searching || destination.area == state.area)
                && matches(destination, &state.query, locale)
        })
        .collect::<Vec<_>>();
    if searching {
        ui.horizontal(|ui| {
            ui.small(format!(
                "{} {}",
                rows.len(),
                translations::text(locale, "matching destinations · all areas")
            ));
            if ui
                .small_button(translations::text(locale, "Clear search"))
                .clicked()
            {
                state.query.clear();
            }
        });
    }
    if rows.is_empty() {
        ui.label(translations::text(
            locale,
            "No matching destination. Try logs, requests, models or recovery.",
        ));
    }
    let columns = if ui.available_width() >= 620.0 { 2 } else { 1 };
    for row in rows.chunks(columns) {
        ui.columns(columns, |columns| {
            for (ui, destination) in columns.iter_mut().zip(row) {
                let response = interactive_card(
                    ui,
                    ("diagnostics_destination", destination.view),
                    translations::text(locale, destination.title),
                    enabled && view_destination(destination.view).is_some(),
                    |ui| {
                        ui.horizontal(|ui| {
                            ui.add(
                                egui::Label::new(theme::title(
                                    translations::text(locale, destination.title),
                                    13.0,
                                ))
                                .truncate(),
                            );
                            ui.with_layout(
                                egui::Layout::right_to_left(egui::Align::Center),
                                |ui| {
                                    ui.label(egui::RichText::new("›").color(theme::accent(ui)));
                                },
                            );
                        });
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(translations::text(
                                    locale,
                                    destination.description,
                                ))
                                .size(11.0)
                                .color(theme::muted(ui)),
                            )
                            .truncate(),
                        );
                    },
                )
                .on_hover_text(translations::text(locale, destination.description));
                if response.clicked() {
                    selected = Some(destination.view);
                }
            }
        });
    }
    selected
}

impl Desktop {
    pub(super) fn health_tab(&self, ctx: &egui::Context) -> usize {
        let id = egui::Id::unique(("observability_overview", self.scope_id));
        ctx.data_mut(|data| data.get_temp::<State>(id).map_or(0, |state| state.tab))
    }

    pub(super) fn observability_overview(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let state_id = egui::Id::unique(("observability_overview", self.scope_id));
        let mut state = ctx.data_mut(|data| data.get_temp::<State>(state_id).unwrap_or_default());
        let snapshot = (self.snapshot_view == "Runtime health")
            .then_some(self.snapshot.as_ref())
            .flatten();
        let signals = issues(snapshot, self.locale);
        let health = Health::from_snapshot(snapshot, self.service, &signals);
        let enabled = self.can_navigate();
        let can_refresh = self.can_edit_context() && !self.current_read_is_pending();
        let mut log_context = None;
        let mut refresh = false;
        let mut selected = None;
        let mut selected_runtime_tab = None;
        ui.scope(|ui| {
            let short = compact_health_viewport(ui);
            ui.spacing_mut().item_spacing = egui::vec2(10.0, if short { 2.0 } else { 8.0 });
            ui.horizontal_wrapped(|ui| {
                for (index, label) in ["Status", "Error groups", "Trends", "Tools"].iter().enumerate() {
                    if theme::tab(ui, translations::text(self.locale, label), state.tab == index).clicked() {
                        state.tab = index;
                    }
                }
            });
            if state.tab == 1 {
                selected = recent_error_groups(
                    ui, snapshot, enabled, self.locale, &mut state.inspected, &mut log_context,
                );
                return;
            }
            if state.tab == 2 {
                runtime_work_trend(ui, snapshot, self.locale);
                selected = diagnostic_highlights(ui, snapshot, enabled, self.locale);
                return;
            }
            if state.tab == 0 {
                health_ribbon(ui, &health, snapshot, self.locale);
                let refresh_label = translations::text(self.locale, "Check Hub status");
                if matches!(health, Health::Unavailable | Health::Unverified | Health::Stale) {
                    refresh = ui.add_enabled_ui(can_refresh, |ui| {
                        theme::primary_button(ui, refresh_label)
                    }).inner.clicked();
                } else if matches!(health, Health::Responding) && stale_workload(snapshot, self.service) {
                    ui.horizontal_wrapped(|ui| {
                        let warning = if self.locale == crate::settings::Locale::Czech {
                            "Hub odpovídá, ale některé počty nejsou aktuální."
                        } else {
                            "The Hub is online, but some workload counts are out of date."
                        };
                        ui.colored_label(ui.visuals().warn_fg_color, warning);
                        refresh = ui.add_enabled(can_refresh, egui::Button::new(refresh_label)).clicked();
                    });
                }
                selected = attention(
                    ui,
                    &signals,
                    snapshot,
                    &health,
                    &mut state,
                    enabled,
                    self.locale,
                    &mut selected_runtime_tab,
                )
                .or(selected);
                selected = workload(ui, snapshot, self.service, enabled, self.locale).or(selected);
                if !short {
                    ui.add_space(3.0);
                }
                let shortcuts = [
                    ("Logs", "Live tail & retained logs", "Service health"),
                    ("Request traces", "Stages, timings & failures", "Trace index"),
                    ("Error records", "Open individual error records", "Recent errors"),
                ];
                let mut action = |ui: &mut egui::Ui, (title, detail, view)| {
                    let clicked =
                        quick_action(ui, title, detail, view, enabled, self.locale);
                    if clicked {
                        selected = Some(view);
                    }
                };
                if short {
                    ui.horizontal_wrapped(|ui| {
                        for shortcut in shortcuts {
                            action(ui, shortcut);
                        }
                    });
                } else {
                    ui.columns(3, |cells| {
                        for (cell, shortcut) in cells.iter_mut().zip(shortcuts) {
                            action(cell, shortcut);
                        }
                    });
                }
                return;
            }
            let (telemetry, traces) = recording_labels(snapshot, self.locale);
            ui.horizontal_wrapped(|ui| {
                let recording_stale = snapshot.is_some_and(|snapshot| {
                    ["telemetry.summary", "debug_traces"]
                        .iter()
                        .any(|name| snapshot["dependency_status"][name]["stale"] == true)
                });
                let reported =
                    if matches!(health, Health::Stale | Health::Unavailable) || recording_stale {
                        translations::text(self.locale, "Last reported:")
                    } else {
                        translations::text(self.locale, "Recording:")
                    };
                ui.label(
                    egui::RichText::new(reported)
                        .size(11.0)
                        .color(theme::muted(ui)),
                );
                theme::badge(ui, telemetry, theme::muted(ui));
                theme::badge(ui, traces, theme::muted(ui));
                if ui
                    .add_enabled(
                        enabled,
                        egui::Button::new(translations::text(self.locale, "Activity mode")).small(),
                    )
                    .clicked()
                {
                    selected = Some("Settings — activity mode");
                }
            });
            selected = directory(ui, &mut state, enabled, self.locale).or(selected);
        });
        ctx.data_mut(|data| data.insert_temp(state_id, state));
        if let Some(context) = log_context {
            self.open_error_logs(ctx, context);
        } else if refresh {
            self.refresh(ctx);
        } else if let Some((page, view)) = selected.and_then(view_destination) {
            if selected == Some("Search runtimes") {
                if let Some(index) = selected_runtime_tab {
                    let id = egui::Id::unique(("runtime_tab", self.scope_id, "Search runtimes"));
                    ctx.data_mut(|data| data.insert_temp(id, index));
                }
            }
            self.open_destination(ctx, page, view);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn diagnostic_residency_labels_preserve_partial_and_failure_authority() {
        use crate::settings::Locale::{Czech, English};
        let complete = json!({"success":true,"loaded_models_available":true,
            "loaded_model_details":[{"name":"basalt:35b"}],"loaded_models":["basalt:35b"]});
        let mut partial = complete.clone();
        partial["loaded_models_available"] = json!(false);
        partial["loaded_model_inventory_partial"] = json!(true);
        for (locale, partial_label, last_reported, empty, unknown) in [
            (English, "Partial: basalt:35b", "Last reported:", "None loaded", "Unknown"),
            (Czech, "Částečně: basalt:35b", "Poslední hlášení:", "Nic není načteno", "Neznámé"),
        ] {
            assert_eq!(resident_model_label(&complete, locale, false), "basalt:35b");
            assert_eq!(resident_model_label(&partial, locale, false), partial_label);
            assert_eq!(resident_model_label(&partial, locale, true), format!("{last_reported} {partial_label}"));
            let good_empty = json!({"success":true,"loaded_models_available":true,"loaded_model_details":[]});
            assert_eq!(resident_model_label(&good_empty, locale, false), empty);
            assert_eq!(resident_model_label(&good_empty, locale, true), format!("{last_reported} {empty}"));
            assert_eq!(resident_model_label(&json!({"success":false,"loaded_model_details":[]}), locale, false), unknown);
            let mut stale_partial = partial.clone();
            stale_partial["dependency_status"]["runtime.loaded_model_details"]["stale"] = json!(true);
            assert_eq!(resident_model_label(&stale_partial, locale, false), format!("{last_reported} {partial_label}"));
            let mut failed = partial.clone();
            failed["dependency_status"]["runtime.loaded_model_details"]["degraded"] = json!(true);
            assert_eq!(resident_model_label(&failed, locale, false), unknown);
            let mut unrelated_failure = complete.clone();
            unrelated_failure["success"] = json!(false);
            unrelated_failure["dependency_status"]["runtime.loaded_model_details"]["degraded"] = json!(false);
            assert_eq!(resident_model_label(&unrelated_failure, locale, false), "basalt:35b");
            let mut empty_partial = partial.clone();
            empty_partial["loaded_model_details"] = json!([]);
            empty_partial["loaded_models"] = json!([]);
            assert_eq!(resident_model_label(&empty_partial, locale, false), translations::text(locale, "Partial"));
        }
    }

    #[test]
    fn every_destination_resolves_to_the_native_navigation_catalogue() {
        let mut targets = std::collections::BTreeSet::new();
        for destination in DESTINATIONS {
            assert!(
                view_destination(destination.view).is_some(),
                "Unreachable diagnostics destination: {}",
                destination.view
            );
            assert!(
                targets.insert(destination.view),
                "Duplicate destination: {}",
                destination.view
            );
        }
        for target in [
            "Service health",
            "Recent errors",
            "Trace index",
            "Active requests",
            "Scheduler queue",
            "Scheduler running",
            "Async jobs",
            "Telemetry history",
            "Hardware",
            "GPU",
            "Process sessions",
            "Managed processes",
            "Audit",
            "Recovery journal",
            "Diagnostics",
            "Project and diagnostics archives",
            "Capabilities",
            "Workflow usage",
            "Repair priorities",
            "Agent swarms",
            "Task blackboard",
        ] {
            assert!(
                targets.contains(target),
                "Missing diagnostic area: {target}"
            );
        }
    }

    #[test]
    fn status_preserves_missing_stale_warming_offline_and_degraded_evidence() {
        assert_eq!(
            Health::from_snapshot(None, Some(true), &[]),
            Health::Unverified
        );
        assert_eq!(
            Health::from_snapshot(Some(&json!({"success":true})), None, &[]),
            Health::Unverified
        );
        assert_eq!(
            Health::from_snapshot(Some(&json!({"hub_online":true})), Some(false), &[]),
            Health::Unavailable
        );
        assert_eq!(
            Health::from_snapshot(
                Some(&json!({"hub_online":true,"snapshot_stale":true})),
                None,
                &[]
            ),
            Health::Stale
        );
        assert_eq!(
            Health::from_snapshot(
                Some(&json!({"hub_online":true,"snapshot_warming":true})),
                None,
                &[]
            ),
            Health::Warming
        );
        let degraded = json!({"success":false,"hub_online":true,"degraded":true,"dependency_status":{"scheduler":{"degraded":true,"reason":"deadline exceeded"}}});
        assert_eq!(
            Health::from_snapshot(
                Some(&degraded),
                None,
                &issues(Some(&degraded), crate::settings::Locale::English)
            ),
            Health::Attention
        );
        assert_eq!(
            Health::from_snapshot(Some(&json!({"hub_online":true})), None, &[]),
            Health::Responding
        );
    }

    #[test]
    fn counts_require_observed_totals_and_preserve_unavailable_recording() {
        let active = "/observability/active_request_count";
        let telemetry = "telemetry.summary";
        assert_eq!(count(None, None, active, telemetry), Count::Unavailable);
        assert_eq!(
            count(
                Some(&json!({"observability":{"active_requests":[]}})),
                None,
                active,
                telemetry
            ),
            Count::Unavailable
        );
        assert_eq!(
            count(
                Some(&json!({"observability":{"active_request_count":0}})),
                None,
                active,
                telemetry
            ),
            Count::Value(0)
        );
        assert_eq!(
            count(
                Some(&json!({"observability":{"active_request_count":-1}})),
                None,
                active,
                telemetry
            ),
            Count::Unavailable
        );
        assert_eq!(
            count(
                Some(&json!({"observability":{"enabled":false,"active_request_count":0}})),
                None,
                active,
                telemetry
            ),
            Count::Disabled
        );
        assert_eq!(
            count(
                Some(
                    &json!({"observability":{"active_request_count":4,"summary_cache_stale":true}})
                ),
                None,
                active,
                telemetry
            ),
            Count::Stale(Some(4))
        );
        assert_eq!(
            count(
                Some(
                    &json!({"observability":{"active_request_count":4},"dependency_status":{"telemetry.summary":{"degraded":true}}})
                ),
                None,
                active,
                telemetry
            ),
            Count::Unavailable
        );
        assert_eq!(
            count(
                Some(&json!({"scheduler":{"pending_jobs_total":9}})),
                Some(false),
                "/scheduler/pending_jobs_total",
                "scheduler"
            ),
            Count::Stale(Some(9))
        );
        assert_eq!(
            count(
                Some(&json!({"snapshot_warming":true,"scheduler":{"pending_jobs_total":0}})),
                None,
                "/scheduler/pending_jobs_total",
                "scheduler"
            ),
            Count::Warming
        );
    }

    #[test]
    fn stale_workload_detects_partial_staleness_without_inventing_missing_counts() {
        let mut observed = json!({"hub_online":true, "scheduler":{"inflight":0}});
        assert!(!stale_workload(Some(&observed), Some(true)));
        observed["dependency_status"] = json!({"telemetry.summary":{"stale":true}});
        assert!(stale_workload(Some(&observed), Some(true)));
        assert_eq!(count(Some(&observed), Some(true), "/scheduler/inflight", "scheduler"), Count::Value(0));
        assert!(!stale_workload(None, Some(true)));
    }

    #[test]
    fn workload_renders_scheduler_totals_from_the_producer_keys() {
        let snapshot = json!({
            "hub_online":true,
            "scheduler":{"inflight":7,"inflight_jobs":[{},{},{},{},{},{},{}],
                "queued":11,"pending_jobs_total":11,"pending_jobs":[{}],"pending_jobs_truncated":true}
        });
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            assert!(
                workload(
                    ui,
                    Some(&snapshot),
                    Some(true),
                    true,
                    crate::settings::Locale::English
                )
                .is_none()
            );
        });
        let update = output.platform_output.accesskit_update.unwrap();
        for label in [
            "Running jobs: 7. Reported total",
            "Queued jobs: 11. Reported total",
        ] {
            assert!(
                update
                    .nodes
                    .iter()
                    .any(|(_, node)| node.label() == Some(label)),
                "Expected observed scheduler total {label}"
            );
        }
        assert_eq!(
            count(
                Some(&json!({"scheduler":{"inflight_jobs":[]}})),
                Some(true),
                "/scheduler/inflight",
                "scheduler"
            ),
            Count::Unavailable,
            "Job rows must not become a server total when the numeric field is absent"
        );
    }

    #[test]
    fn attention_only_uses_reported_failures_and_exact_destinations() {
        assert!(issues(Some(&json!({})), crate::settings::Locale::English).is_empty());
        assert!(
            issues(
                Some(&json!({"snapshot_warming":true,"degraded":true})),
                crate::settings::Locale::English
            )
            .is_empty()
        );
        let snapshot = json!({"dependency_status":{"scheduler":{"degraded":true,"reason":"deadline exceeded"},"telemetry.summary":{"degraded":false}},"circuit_breakers":{"model":{"open":true},"embeddings":{"open":false}},"debug_traces":{"enabled":false}});
        let signals = issues(Some(&snapshot), crate::settings::Locale::English);
        assert_eq!(signals.len(), 2);
        assert_eq!(signals[0].view, "Scheduler queue");
        assert_eq!(signals[1].view, "Recovery journal");
        assert_eq!(signals[0].detail, "deadline exceeded");
        assert!(
            signals
                .iter()
                .all(|signal| view_destination(signal.view).is_some())
        );
    }

    #[test]
    fn search_runtime_failures_select_the_matching_runtime_tab() {
        let snapshot = json!({"dependency_status": {
            "embeddings": {"degraded": true},
            "reranker": {"degraded": true}
        }});
        let signals = issues(Some(&snapshot), crate::settings::Locale::English);
        let embeddings = signals.iter().find(|signal| signal.runtime_tab == Some(0)).unwrap();
        let reranker = signals.iter().find(|signal| signal.runtime_tab == Some(1)).unwrap();
        assert_eq!(embeddings.view, "Search runtimes");
        assert_eq!(embeddings.runtime_tab, Some(0));
        assert_eq!(reranker.view, "Search runtimes");
        assert_eq!(reranker.runtime_tab, Some(1));
        assert_eq!(search_runtime_tab("other"), None);
    }

    #[test]
    fn critical_issues_stay_visible_and_hidden_issues_are_counted() {
        let issues = vec![
            Issue {
                title: "Secondary issue".into(),
                detail: "details".into(),
                view: "Diagnostics",
                runtime_tab: None,
                critical: false,
            },
            Issue {
                title: "Critical issue".into(),
                detail: "details".into(),
                view: "Recovery journal",
                runtime_tab: None,
                critical: true,
            },
        ];

        assert_eq!(visible_issue_indices(&issues, false), vec![1]);
        assert_eq!(issues.len() - visible_issue_indices(&issues, false).len(), 1);
        assert_eq!(visible_issue_indices(&issues, true), vec![0, 1]);
    }

    #[test]
    fn health_names_error_groups_and_individual_records_distinctly_in_both_locales() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let groups = translations::text(locale, "Error groups");
            let records = translations::text(locale, "Error records");
            assert_ne!(groups, records);
        }
    }

    #[test]
    fn recording_and_directory_search_are_explicit_and_search_all_areas() {
        assert_eq!(
            recording_labels(None, crate::settings::Locale::English),
            ("Telemetry unknown", "Trace capture unknown")
        );
        assert_eq!(
            recording_labels(
                Some(
                    &json!({"observability":{"enabled":false,"mode":"full"},"debug_traces":{"enabled":false}})
                ),
                crate::settings::Locale::English
            ),
            ("Telemetry disabled", "Trace capture off")
        );
        assert_eq!(
            recording_labels(
                Some(&json!({"observability":{"enabled":true,"mode":"minimal"}})),
                crate::settings::Locale::English
            ),
            ("Minimal telemetry", "Trace capture unknown")
        );
        for (query, target) in [
            ("  retained LOGS ", "Service health"),
            ("p95", "Endpoint analytics"),
            ("capture disabled", "Settings — activity mode"),
            ("support", "Project and diagnostics archives"),
            ("swarm", "Agent swarms"),
        ] {
            assert!(
                DESTINATIONS
                    .iter()
                    .any(|destination| destination.view == target
                        && matches(destination, query, crate::settings::Locale::English))
            );
        }
    }

    #[test]
    fn diagnostic_highlights_keep_live_estimates_and_resident_inventory_distinct() {
        for (locale, expected) in [
            (
                crate::settings::Locale::English,
                [
                    "At a glance",
                    "Current snapshot",
                    "Scope: Rolling time window",
                    "Window: 7 days",
                    "Pricing profile: Local staging profile",
                    "USD estimates are not billing data",
                    "Estimated net cloud-token delta",
                    "987",
                    "Modeled scenario token components",
                    "Agent output · 200",
                    "Modeled scenario USD impact",
                    "+0.1200 USD",
                    "Scenario accounting boundary is incomplete; totals may omit records.",
                    "Resident model",
                    "qwen3.5:9b-q4_K_M",
                    "Resident inventory does not prove which model handled a request.",
                ],
            ),
            (
                crate::settings::Locale::Czech,
                [
                    "Stručný přehled",
                    "Aktuální snímek",
                    "Rozsah: Posuvné časové okno",
                    "Období: 7 dní",
                    "Cenový profil: Local staging profile",
                    "Odhady v USD nejsou fakturační údaje.",
                    "Odhadovaný čistý rozdíl cloudových tokenů",
                    "987",
                    "Tokenové složky modelovaného scénáře",
                    "Výstup agenta · 200",
                    "Dopad modelovaného scénáře v USD",
                    "+0.1200 USD",
                    "Hranice účtování scénáře není úplná; v součtech mohou chybět záznamy.",
                    "Model v paměti",
                    "qwen3.5:9b-q4_K_M",
                    "Inventář načtených modelů nepotvrzuje, který model zpracoval požadavek.",
                ],
            ),
        ] {
            let snapshot = json!({
                "hub_online": true,
                "loaded_models_available": true,
                "model_inventory_available": true,
                "loaded_model_details": [{"name": "qwen3.5:9b-q4_K_M"}],
                "observability": {
                    "data_available": true,
                    "scope": "window",
                    "window_days": 7,
                    "active_pricing_profile": "staging",
                    "pricing_profiles": {
                        "staging": {"name": "Local staging profile"}
                    },
                    "net_cloud_token_delta_est": 987,
                    "cloud_usage_scenario": {
                        "kind": "discovery_heuristic_v1",
                        "interpretation": "modeled_not_measured",
                        "status": "incomplete",
                        "estimated_tokens": {"agent_output": 200, "cache_read": 400, "repository_slice": 600, "net_cloud_delta": 1234},
                        "estimated_cost_delta_usd": {"total": 0.12},
                        "delta_convention": "positive_is_modeled_savings",
                        "assumptions": {"agent_output_tokens_per_event": 250},
                        "pricing": {"profile": "Local staging profile"}
                    }
                }
            });
            for width in [320.0, 900.0] {
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    input(egui::vec2(width, 620.0), vec![]),
                    |ui| {
                        assert!(diagnostic_highlights(ui, Some(&snapshot), true, locale).is_none());
                    },
                );
                let labels = output
                    .platform_output
                    .accesskit_update
                    .unwrap()
                    .nodes
                    .into_iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                    .collect::<Vec<_>>();
                for value in expected {
                    assert!(
                        labels.iter().any(|label| label.contains(value)),
                        "Missing diagnostic highlight {value:?} for {locale:?} at {width}px: {labels:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn diagnostic_highlight_values_localize_unknown_and_last_reported_in_both_locales() {
        fn rendered_text(snapshot: &Value, locale: crate::settings::Locale) -> Vec<String> {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(390.0, 620.0), vec![]), |ui| {
                diagnostic_highlights(ui, Some(snapshot), true, locale);
            });
            output
                .shapes
                .iter()
                .filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) => Some(text.galley.text().to_owned()),
                    _ => None,
                })
                .collect()
        }

        for (locale, unknown, last_reported) in [
            (
                crate::settings::Locale::English,
                "Unknown",
                "Last reported:",
            ),
            (
                crate::settings::Locale::Czech,
                "Neznámé",
                "Poslední hlášení:",
            ),
        ] {
            let unknown_snapshot = json!({
                "observability": {
                    "data_available": false,
                    "scope": "window",
                    "window_days": 7
                }
            });
            let unknown_text = rendered_text(&unknown_snapshot, locale);
            assert!(
                unknown_text
                    .iter()
                    .filter(|text| text.as_str() == unknown)
                    .count()
                    >= 3,
                "Expected three localized unknown metric values for {locale:?}: {unknown_text:?}"
            );

            let stale_snapshot = json!({
                "hub_online": true,
                "snapshot_cached": true,
                "observability": {
                    "data_available": true,
                    "stale": true,
                    "scope": "window",
                    "window_days": 7,
                    "net_cloud_token_delta_est": 987,
                    "cloud_usage_scenario": {
                        "kind": "discovery_heuristic_v1",
                        "interpretation": "modeled_not_measured",
                        "estimated_tokens": {"agent_output": 200, "cache_read": 400, "repository_slice": 600, "net_cloud_delta": 1234},
                        "estimated_cost_delta_usd": {"total": 0.12},
                        "delta_convention": "positive_is_modeled_savings"
                    }
                }
            });
            let stale_text = rendered_text(&stale_snapshot, locale);
            for value in [
                format!("{last_reported} 987"),
                translations::text(locale, "Last reported").to_owned(),
                match locale {
                    crate::settings::Locale::English => "Agent output · 200",
                    crate::settings::Locale::Czech => "Výstup agenta · 200",
                }.to_owned(),
                match locale {
                    crate::settings::Locale::English => "Cache reads · 400",
                    crate::settings::Locale::Czech => "Čtení z cache · 400",
                }.to_owned(),
                match locale {
                    crate::settings::Locale::English => "Repository input · 600",
                    crate::settings::Locale::Czech => "Vstup z repozitáře · 600",
                }.to_owned(),
                match locale {
                    crate::settings::Locale::English => "Modeled net change · 1234",
                    crate::settings::Locale::Czech => "Modelovaná čistá změna · 1234",
                }.to_owned(),
                format!("{last_reported} +0.1200 USD"),
            ] {
                assert!(
                    stale_text.iter().any(|text| text == &value),
                    "Missing stale metric value {value:?} for {locale:?}: {stale_text:?}"
                );
            }
        }
    }

    #[test]
    fn diagnostic_scope_is_localized_and_unknown_values_stay_in_technical_details() {
        for (locale, expected_scope, expected_process_window, expected_detail) in [
            (
                crate::settings::Locale::English,
                "Rolling time window",
                "Since this Hub started",
                "Scope: future_scope_v2",
            ),
            (
                crate::settings::Locale::Czech,
                "Posuvné časové okno",
                "Od spuštění Hubu",
                "Rozsah: future_scope_v2",
            ),
        ] {
            assert_eq!(diagnostic_scope_label(locale, "window"), expected_scope);
            assert_eq!(
                diagnostic_window_label(locale, Some("process"), Some(7)),
                expected_process_window
            );
            assert_eq!(
                diagnostic_scope_label(locale, "future_scope_v2"),
                translations::text(locale, "Unknown")
            );
            assert_eq!(
                diagnostic_scope_detail(locale, "future_scope_v2"),
                expected_detail
            );

            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let snapshot = json!({
                "observability": {
                    "data_available": true,
                    "scope": "future_scope_v2",
                    "window_days": 7,
                    "active_pricing_profile": "staging",
                    "pricing_profiles": {"staging": {"name": "Staging"}},
                    "net_cloud_token_delta_est": 0
                }
            });
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(390.0, 620.0), vec![]), |ui| {
                diagnostic_highlights(ui, Some(&snapshot), true, locale);
            });
            let labels = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();
            assert!(labels.iter().any(|label| {
                label.contains(&format!(
                    "{}: {}",
                    translations::text(locale, "Scope"),
                    translations::text(locale, "Unknown")
                ))
            }));
            assert!(
                labels.iter().any(|label| {
                    label.contains(translations::text(locale, "Technical details"))
                })
            );
            assert!(!labels.iter().any(|label| label.contains("future_scope_v2")));
        }
    }

    #[test]
    fn czech_directory_renders_localized_navigation_and_search_labels() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(900.0, 700.0), vec![]), |ui| {
            directory(
                ui,
                &mut State::default(),
                true,
                crate::settings::Locale::Czech,
            );
        });
        let rendered = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text()),
                _ => None,
            })
            .collect::<Vec<_>>()
            .join(" ");
        assert!(rendered.contains("Procházet diagnostiku"));
        assert!(rendered.contains("Požadavky a protokoly"));
        assert!(rendered.contains("Protokoly"));
    }

    fn app(snapshot: Value) -> Desktop {
        let mut app = Desktop::new();
        app.installation_open = false;
        app.auto_probe = false;
        app.install.root = "/nonexistent-observability-test-installation".into();
        (app.page, app.view) = view_destination("Runtime health").unwrap();
        app.snapshot_view = "Runtime health".into();
        app.snapshot = Some(snapshot);
        app
    }

    #[test]
    fn runtime_trend_missing_sample_messages_are_localized() {
        use crate::settings::Locale;

        assert_eq!(
            translations::text(Locale::Czech, "Not enough reported values to draw a trend."),
            "Není hlášeno dost hodnot pro zobrazení trendu."
        );
        assert_eq!(
            translations::text(
                Locale::Czech,
                "{incomplete} of {total} samples lack queued or running counts; gaps are not connected.",
            ),
            "U {incomplete} z {total} vzorků chybí počet čekajících nebo běžících úloh; mezery se nespojují."
        );
    }

    #[test]
    fn inspected_group_requires_all_identity_fields_and_survives_count_changes() {
        let mut group = json!({"fingerprint":"f1","error_type":"timeout","component":"worker",
            "operation":"refresh","count":2});
        let key = error_group_key(&group).unwrap();
        group["count"] = json!(3);
        assert_eq!(error_group_key(&group).as_ref(), Some(&key));
        for field in ["fingerprint", "error_type", "component", "operation"] {
            let mut other = group.clone();
            other[field] = json!("other");
            assert_ne!(error_group_key(&other).as_ref(), Some(&key));
            other[field] = Value::Null;
            assert!(error_group_key(&other).is_none());
        }
    }

    #[test]
    fn error_groups_show_unknown_last_seen_in_both_locales() {
        for (locale, expected) in [
            (
                crate::settings::Locale::English,
                "Last seen: Unknown",
            ),
            (
                crate::settings::Locale::Czech,
                "Naposledy zaznamenáno: Neznámé",
            ),
        ] {
            let snapshot = json!({
                "hub_online": true,
                "observability": {
                    "enabled": true,
                    "data_available": true,
                    "recent_errors": [{
                        "error_type": "timeout",
                        "component": "worker",
                        "operation": "refresh",
                        "count": 1
                    }]
                },
                "dependency_status": {"telemetry.summary": {"stale": false, "degraded": false}}
            });
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(
                &ctx,
                input(egui::vec2(390.0, 620.0), vec![]),
                |ui| {
                    recent_error_groups(
                        ui,
                        Some(&snapshot),
                        true,
                        locale,
                        &mut None,
                        &mut None,
                    );
                },
            );
            let rendered = output
                .shapes
                .iter()
                .filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) => Some(text.galley.text()),
                    _ => None,
                })
                .collect::<Vec<_>>()
                .join("\n");
            assert!(rendered.contains(expected), "Missing {expected}: {rendered}");
        }
    }

    #[test]
    fn runtime_health_shows_telemetry_error_groups_and_hides_stale_rows() {
        let error = json!({
            "error_type":"model_timeout",
            "component":"model_runtime",
            "operation":"inference",
            "count":3,
            "last_seen":1_800_000_000.0,
            "safe_message":"Model request timed out"
        });
        let older_error = json!({
            "error_type":"older_error",
            "component":"background",
            "operation":"refresh",
            "count":10,
            "last_seen":1_700_000_000.0,
            "safe_message":"Older error group"
        });
        let runtime_samples = json!([
            {"created_at":1_800_000_000.0,"queued":0,"inflight":3},
            {"created_at":1_700_000_000.0,"queued":1,"inflight":2}
        ]);
        let points = runtime_trend_points(Some(&json!({
            "observability":{"runtime_work_snapshots":runtime_samples.clone()}
        })));
        assert_eq!(points.len(), 2);
        assert_eq!(points[0].observed_at, 1_700_000_000.0);
        assert_eq!(points[1].observed_at, 1_800_000_000.0);
        for (snapshot, expected) in vec![
            (
                json!({
                    "success":true,
                    "hub_online":true,
                    "observability":{"enabled":true,"data_available":true,"recent_errors":[older_error,error.clone()],"runtime_work_snapshots":runtime_samples.clone()},
                    "dependency_status":{"telemetry.summary":{"degraded":false,"stale":false}}
                }),
                vec![
                    "Recent error groups",
                    "model_timeout",
                    "model_runtime",
                    "3",
                    "Model request timed out",
                    "older_error",
                    "Older error group",
                    "Runtime work trend",
                    "2 samples",
                ],
            ),
            (
                json!({
                    "success":true,
                    "hub_online":true,
                    "snapshot_stale":true,
                    "observability":{"enabled":true,"data_available":true,"recent_errors":[error.clone()],"runtime_work_snapshots":runtime_samples.clone()},
                    "dependency_status":{"telemetry.summary":{"degraded":false,"stale":false}}
                }),
                vec![
                    "Recent error groups",
                    "Error groups are unavailable from this snapshot.",
                    "Runtime trend unavailable from this snapshot.",
                ],
            ),
            (
                json!({
                    "success":true,
                    "hub_online":true,
                    "observability":{"enabled":true,"data_available":true,"runtime_work_snapshots":[
                        {"created_at":1_800_000_000.0,"queued":0,"inflight":0}
                    ]},
                    "dependency_status":{"telemetry.summary":{"degraded":false,"stale":false}}
                }),
                vec![
                    "Runtime work trend",
                    "Queued jobs: 0",
                    "Running jobs: 0",
                    "One sample · trend needs another observation.",
                ],
            ),
            (
                json!({
                    "success":true,
                    "hub_online":true,
                    "observability":{"enabled":true,"data_available":true,"runtime_work_snapshots":[
                        {"created_at":1_700_000_000.0,"queued":0},
                        {"created_at":1_750_000_000.0,"inflight":2},
                        {"created_at":1_800_000_000.0,"queued":3,"inflight":1}
                    ]},
                    "dependency_status":{"telemetry.summary":{"degraded":false,"stale":false}}
                }),
                vec![
                    "Runtime work trend",
                    "2 of 3 samples lack queued or running counts; gaps are not connected.",
                    "3 samples",
                ],
            ),
            (
                json!({
                    "success":true,
                    "hub_online":true,
                    "observability":{"enabled":true,"data_available":true,"runtime_work_snapshots":[
                        {"created_at":1_700_000_000.0,"queued":0},
                        {"created_at":1_800_000_000.0,"inflight":2}
                    ]},
                    "dependency_status":{"telemetry.summary":{"degraded":false,"stale":false}}
                }),
                vec![
                    "Runtime work trend",
                    "Not enough reported values to draw a trend.",
                    "2 of 2 samples lack queued or running counts; gaps are not connected.",
                ],
            ),
        ] {
            let mut app = app(snapshot);
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let id = egui::Id::unique(("observability_overview", app.scope_id));
            let mut rendered = String::new();
            for tab in 0..=2 {
                ctx.data_mut(|d| d.insert_temp(id, State { tab, ..Default::default() }));
                let output =
                    crate::run_ui_frame(&ctx, input(egui::vec2(1200.0, 900.0), vec![]), |ui| {
                        app.observability_overview(ui, &ctx)
                    });
                let text = output.shapes.iter().filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) => Some(text.galley.text()),
                    _ => None,
                }).collect::<Vec<_>>().join("\n");
                if tab != 1 {
                    assert!(!text.contains("Recent error groups"));
                }
                if tab != 2 {
                    assert!(!text.contains("Runtime work trend"));
                }
                rendered.push_str(&text);
            }
            for &label in &expected {
                assert!(rendered.contains(label), "Missing {label}: {rendered}");
            }
            if expected.contains(&"Not enough reported values to draw a trend.") {
                assert!(
                    !rendered.contains("One sample · trend needs another observation."),
                    "multiple partial observations must not be called one sample: {rendered}"
                );
            }
            if rendered.contains("Error groups are unavailable from this snapshot.") {
                assert!(!rendered.contains("Model request timed out"));
            } else {
                assert!(
                    rendered.find("model_timeout").unwrap() < rendered.find("older_error").unwrap()
                );
            }
        }
    }

    fn input(size: egui::Vec2, events: Vec<egui::Event>) -> egui::RawInput {
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
            events,
            ..Default::default()
        }
    }

    fn button_bounds(output: &egui::FullOutput, title: &str) -> egui::Rect {
        let bounds = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(title)
            })
            .filter_map(|(_, node)| node.bounds())
            .min_by(|a, b| a.y0.total_cmp(&b.y0))
            .unwrap_or_else(|| panic!("Missing button: {title}"));
        egui::Rect::from_min_max(
            egui::pos2(bounds.x0 as f32, bounds.y0 as f32),
            egui::pos2(bounds.x1 as f32, bounds.y1 as f32),
        )
    }

    #[test]
    fn first_health_signal_and_primary_actions_are_painted_inside_compact_window() {
        for size in [
            egui::vec2(390.0, 900.0),
            egui::vec2(800.0, 500.0),
            egui::vec2(1200.0, 760.0),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let snapshot = json!({"hub_online":true,"dependency_status":{"scheduler":{"degraded":true,"reason":"deadline exceeded"},"telemetry.summary":{"degraded":false}},"scheduler":{"pending_jobs_total":6,"inflight":2},"observability":{"active_request_count":3,"enabled":true,"mode":"minimal"},"debug_traces":{"enabled":false,"error":"trace storage unavailable"}});
            let reported_issues = issues(Some(&snapshot), crate::settings::Locale::English);
            assert_eq!(
                reported_issues
                    .iter()
                    .map(|issue| (issue.view, issue.title.as_str(), issue.critical))
                    .collect::<Vec<_>>(),
                [
                    ("Scheduler queue", "Scheduler needs attention", true),
                    ("Trace index", "Trace storage needs attention", false),
                ],
                "the fixture reports one critical scheduler issue and one trace-storage issue"
            );
            let mut app = app(snapshot);
            let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
            let priority = button_bounds(&output, "Scheduler needs attention");
            let workload = button_bounds(&output, "Active requests: 3. Reported total");
            assert!(
                priority.bottom() <= workload.top(),
                "review the problem before the workload at {size:?}"
            );
            let actions: &[&str] = if size.x < 450.0 {
                &[
                    "Active requests: 3. Reported total",
                    "Scheduler needs attention",
                ]
            } else {
                &[
                    "Logs",
                    "Request traces",
                    "Error records",
                    "Show more issues · 1",
                    "Scheduler needs attention",
                ]
            };
            for title in actions {
                let bounds = button_bounds(&output, title);
                assert!(
                    bounds.right() <= size.x && bounds.bottom() <= size.y - 35.0,
                    "{title} must fit in the initial viewport: {bounds:?}"
                );
            }
            assert!(output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.role() == egui::Role::Label
                        && [node.label(), node.value()]
                            .into_iter()
                            .flatten()
                            .any(|text| text == "Critical")
                }),
                "critical badge must be exposed as a label or value on an accessible label node"
            );
            let nodes = &output.platform_output.accesskit_update.as_ref().unwrap().nodes;
            let accessible_nodes = nodes
                .iter()
                .flat_map(|(_, node)| {
                    [node.label(), node.value()]
                        .into_iter()
                        .flatten()
                        .map(move |text| format!("{:?}: {text}", node.role()))
                })
                .collect::<Vec<_>>();
            let label_bounds = |label: &str| {
                nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (matches!(
                            node.role(),
                            egui::accesskit::Role::Label | egui::accesskit::Role::Heading
                        ) && [node.label(), node.value()]
                            .into_iter()
                            .flatten()
                            .any(|text| text == label))
                        .then(|| node.bounds())
                        .flatten()
                    })
            };
            let _attention_bounds = label_bounds("Needs attention · 2").unwrap_or_else(|| {
                panic!("Missing accessible combined heading; nodes: {accessible_nodes:?}")
            });
            assert!(
                label_bounds("Needs attention").is_none(),
                "the bare heading must not be duplicated; nodes: {accessible_nodes:?}"
            );
            for text in [
                "Signals need attention",
                "Needs attention · 2",
                "deadline exceeded",
            ] {
                assert!(
                    output.shapes.iter().any(|clipped| match &clipped.shape {
                        egui::Shape::Text(shape) =>
                            shape.galley.text() == text
                                && clipped.clip_rect.contains_rect(egui::Rect::from_min_size(
                                    shape.pos,
                                    shape.galley.size()
                                )),
                        _ => false,
                    }),
                    "{text} must actually be painted without clipping at {size:?}"
                );
            }
        }
    }

    #[test]
    fn whole_quick_card_opens_the_exact_workspace_and_respects_navigation_guard() {
        for guarded in [false, true] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = app(json!({"hub_online":true}));
            app.installation_open = guarded;
            let size = egui::vec2(800.0, 500.0);
            let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| {
                app.observability_overview(ui, &ctx)
            });
            let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| {
                app.observability_overview(ui, &ctx)
            });
            let bounds = button_bounds(&output, "Logs");
            let position = bounds.right_bottom() - egui::vec2(5.0, 5.0);
            for pressed in [true, false] {
                let _ = crate::run_ui_frame(
                    &ctx,
                    input(
                        size,
                        vec![
                            egui::Event::PointerMoved(position),
                            egui::Event::PointerButton {
                                pos: position,
                                button: egui::PointerButton::Primary,
                                pressed,
                                modifiers: egui::Modifiers::NONE,
                            },
                        ],
                    ),
                    |ui| app.observability_overview(ui, &ctx),
                );
            }
            assert_eq!(
                app.current(),
                if guarded {
                    "Runtime health"
                } else {
                    "Service health"
                }
            );
            if guarded {
                assert!(app.operations.is_empty());
            }
        }
    }

    #[test]
    fn quick_actions_accept_keyboard_activation() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = app(
            json!({"hub_online":true,"observability":{"enabled":true,"active_request_count":2}}),
        );
        let size = egui::vec2(800.0, 500.0);
        let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| {
            app.observability_overview(ui, &ctx)
        });
        // Four section tabs precede the first workload action.
        for key in [egui::Key::Tab; 5].into_iter().chain([egui::Key::Enter]) {
            let _ = crate::run_ui_frame(
                &ctx,
                input(
                    size,
                    vec![egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    }],
                ),
                |ui| app.observability_overview(ui, &ctx),
            );
        }
        assert_eq!(
            app.current(),
            "Active requests",
            "The first workload action must be usable without a pointer"
        );
    }

    #[test]
    fn unrelated_snapshot_cannot_supply_health_or_workload() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut app = app(
            json!({"hub_online":true,"scheduler":{"pending_jobs_total":8741},"observability":{"enabled":true,"active_request_count":9021}}),
        );
        app.snapshot_view = "Model statistics".into();
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 700.0), vec![]), |ui| {
            app.observability_overview(ui, &ctx)
        });
        let text = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text()),
                _ => None,
            })
            .collect::<Vec<_>>()
            .join("\n");
        assert!(text.contains("Status not verified"));
        assert!(text.contains("Unavailable"));
        assert!(
            !text.contains("8741") && !text.contains("9021") && !text.contains("Hub responding")
        );
    }
}
