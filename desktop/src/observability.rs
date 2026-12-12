//! A focused entry point to the Hub's existing diagnostic workspaces. Every
//! number comes from reported evidence; absent, stale and disabled stay distinct.
#[path = "i18n/observability.rs"]
mod translations;

use super::{egui, inspector, theme, view_destination, Desktop, Value};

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
    area: Area,
    query: String,
    all_signals: bool,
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
        title: "Laya capture",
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
        "embeddings" | "reranker" => "Models & search",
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
        });
    }
    result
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

fn interactive_card(
    ui: &mut egui::Ui,
    id: impl std::hash::Hash + std::fmt::Debug,
    label: &str,
    enabled: bool,
    content: impl FnOnce(&mut egui::Ui),
) -> egui::Response {
    ui.add_enabled_ui(enabled, |ui| {
        let frame = theme::card(ui).inner_margin(12).show(ui, |ui| {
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
    icon: usize,
    view: &'static str,
    enabled: bool,
    locale: crate::settings::Locale,
) -> bool {
    interactive_card(
        ui,
        ("observability_quick", view),
        title,
        enabled && view_destination(view).is_some(),
        |ui| {
            ui.horizontal(|ui| {
                let (rect, _) =
                    ui.allocate_exact_size(egui::vec2(20.0, 20.0), egui::Sense::hover());
                theme::icon(ui.painter(), rect.shrink(2.0), icon, theme::accent(ui));
                ui.add(
                    egui::Label::new(theme::title(translations::text(locale, title), 14.0))
                        .truncate(),
                );
            });
            ui.add(
                egui::Label::new(
                    egui::RichText::new(translations::text(locale, detail))
                        .size(11.0)
                        .color(theme::muted(ui)),
                )
                .truncate(),
            );
        },
    )
    .on_hover_text(translations::text(locale, detail))
    .clicked()
}

fn health_ribbon(
    ui: &mut egui::Ui,
    health: &Health,
    snapshot: Option<&Value>,
    locale: crate::settings::Locale,
) {
    theme::card(ui).inner_margin(12).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 3.0;
        ui.horizontal_wrapped(|ui| {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(12.0, 12.0), egui::Sense::hover());
            ui.painter()
                .circle_filled(rect.center(), 4.0, health.color(ui));
            ui.label(theme::title(health.title(locale), 15.0));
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
        ui.add(
            egui::Label::new(
                egui::RichText::new(health.detail(locale))
                    .size(12.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        )
        .on_hover_text(health.detail(locale));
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
    ui.horizontal_wrapped(|ui| {
        ui.label(theme::title(heading, 13.0));
        theme::badge(ui, &items.len().to_string(), ui.visuals().warn_fg_color);
        if items.len() > 2
            && ui
                .small_button(if state.all_signals {
                    translations::text(locale, "Show less").into()
                } else {
                    format!("{} {}", translations::text(locale, "Show all"), items.len())
                })
                .clicked()
        {
            state.all_signals = !state.all_signals;
        }
    });
    let limit = if state.all_signals { items.len() } else { 2 };
    for (index, issue) in items.iter().take(limit).enumerate() {
        let response = ui
            .add_enabled_ui(enabled && view_destination(issue.view).is_some(), |ui| {
                let frame = egui::Frame::new()
                    .fill(
                        ui.visuals()
                            .warn_fg_color
                            .gamma_multiply(if ui.visuals().dark_mode { 0.08 } else { 0.04 }),
                    )
                    .corner_radius(8)
                    .inner_margin(egui::Margin::symmetric(10, 6))
                    .show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.spacing_mut().item_spacing.y = 2.0;
                        ui.add(egui::Label::new(theme::title(&issue.title, 12.0)).truncate());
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
        }
    }
    selected
}

fn workload(
    ui: &mut egui::Ui,
    snapshot: Option<&Value>,
    service: Option<bool>,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<&'static str> {
    let metrics = [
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
    let counts = metrics
        .iter()
        .map(|(_, path, dependency, _)| count(snapshot, service, path, dependency))
        .collect::<Vec<_>>();
    let mut selected = None;
    ui.label(theme::title(
        translations::text(locale, "Work in progress"),
        13.0,
    ));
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
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(translations::text(locale, label))
                            .size(11.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                );
                let color = if matches!(count, Count::Value(_)) {
                    ui.visuals().text_color()
                } else {
                    theme::muted(ui)
                };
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
                .on_hover_text(count.label(locale));
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(&detail)
                            .size(10.5)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                )
                .on_hover_text(detail);
            },
        );
        if response.clicked() {
            selected = Some(view);
        }
    };
    if ui.available_width() < 450.0 {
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
        let mut refresh = false;
        let mut selected = None;
        ui.scope(|ui| {
            let short = ui.clip_rect().height() < 500.0;
            ui.spacing_mut().item_spacing = egui::vec2(10.0, if short { 5.0 } else { 8.0 });
            health_ribbon(ui, &health, snapshot, self.locale);
            if matches!(
                health,
                Health::Unavailable | Health::Unverified | Health::Stale
            ) {
                refresh = ui
                    .add_enabled_ui(can_refresh, |ui| {
                        theme::primary_button(
                            ui,
                            translations::text(self.locale, "Check Hub status"),
                        )
                    })
                    .inner
                    .clicked();
            }
            selected = attention(
                ui,
                &signals,
                snapshot,
                &health,
                &mut state,
                enabled,
                self.locale,
            )
            .or(selected);
            selected = workload(ui, snapshot, self.service, enabled, self.locale).or(selected);
            if !short {
                ui.add_space(3.0);
            }
            let shortcuts = [
                ("Logs", "Live tail & retained logs", 2, "Service health"),
                (
                    "Request traces",
                    "Stages, timings & failures",
                    5,
                    "Trace index",
                ),
                (
                    "Recent errors",
                    "Structured error records",
                    0,
                    "Recent errors",
                ),
            ];
            let mut action = |ui: &mut egui::Ui, (title, detail, icon, view)| {
                let clicked = if short {
                    ui.add_enabled(
                        enabled && view_destination(view).is_some(),
                        egui::Button::new(translations::text(self.locale, title))
                            .min_size(egui::vec2(0.0, 26.0)),
                    )
                    .on_hover_text(translations::text(self.locale, detail))
                    .clicked()
                } else {
                    quick_action(ui, title, detail, icon, view, enabled, self.locale)
                };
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
            } else if ui.available_width() < 450.0 {
                for shortcut in shortcuts {
                    action(ui, shortcut);
                }
            } else {
                ui.columns(3, |columns| {
                    for (ui, shortcut) in columns.iter_mut().zip(shortcuts) {
                        action(ui, shortcut);
                    }
                });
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
        if refresh {
            self.refresh(ctx);
        } else if let Some((page, view)) = selected.and_then(view_destination) {
            self.open_destination(ctx, page, view);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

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
            assert!(workload(
                ui,
                Some(&snapshot),
                Some(true),
                true,
                crate::settings::Locale::English
            )
            .is_none());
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
        assert!(issues(
            Some(&json!({"snapshot_warming":true,"degraded":true})),
            crate::settings::Locale::English
        )
        .is_empty());
        let snapshot = json!({"dependency_status":{"scheduler":{"degraded":true,"reason":"deadline exceeded"},"telemetry.summary":{"degraded":false}},"circuit_breakers":{"model":{"open":true},"embeddings":{"open":false}},"debug_traces":{"enabled":false}});
        let signals = issues(Some(&snapshot), crate::settings::Locale::English);
        assert_eq!(signals.len(), 2);
        assert_eq!(signals[0].view, "Scheduler queue");
        assert_eq!(signals[1].view, "Recovery journal");
        assert_eq!(signals[0].detail, "deadline exceeded");
        assert!(signals
            .iter()
            .all(|signal| view_destination(signal.view).is_some()));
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
            assert!(DESTINATIONS
                .iter()
                .any(|destination| destination.view == target
                    && matches(destination, query, crate::settings::Locale::English)));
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
        app.auto_probe = false;
        app.install.root = "/nonexistent-observability-test-installation".into();
        (app.page, app.view) = view_destination("Runtime health").unwrap();
        app.snapshot_view = "Runtime health".into();
        app.snapshot = Some(snapshot);
        app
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
            egui::vec2(390.0, 820.0),
            egui::vec2(800.0, 500.0),
            egui::vec2(1200.0, 760.0),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = app(
                json!({"hub_online":true,"dependency_status":{"scheduler":{"degraded":true,"reason":"deadline exceeded"}},"scheduler":{"pending_jobs_total":6,"inflight":2},"observability":{"active_request_count":3,"enabled":true,"mode":"minimal"},"debug_traces":{"enabled":false}}),
            );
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
                    "Recent errors",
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
            for text in ["Signals need attention", "deadline exceeded"] {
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
        for key in [egui::Key::Tab, egui::Key::Enter] {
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
