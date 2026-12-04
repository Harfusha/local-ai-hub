#[path = "i18n/navigation.rs"]
mod translations;

pub(super) const PAGES: &[(&str, &[&str])] = &[
    ("Home", &["Overview", "Activity", "Agent event stream"]),
    (
        "Projects",
        &["Projects", "Search workspaces", "Project config"],
    ),
    (
        "Work",
        &[
            "Requests",
            "Active requests",
            "Scheduler queue",
            "Scheduler running",
            "Async jobs",
            "Work orders",
            "Trace index",
            "Endpoint analytics",
            "Telemetry history",
            "Tasks",
            "Work Center",
            "Plan execution",
            "Run history",
            "Incidents",
            "Vision review",
            "Plans",
            "Plan board",
            "Semaphores",
            "File leases",
            "Worktrees",
            "Session briefing",
            "Agent swarms",
            "Task blackboard",
            "Managed processes",
            "Commands",
            "Approved actions",
            "Changes & commits",
        ],
    ),
    ("Knowledge", &["Knowledge", "Memory"]),
    (
        "Models",
        &[
            "Models & search",
            "Hardware",
            "GPU",
            "Model configuration",
            "Model inventory",
            "Resident inventory",
            "Ollama management",
            "Benchmark",
            "Telemetry report",
            "Model statistics",
            "Execution profiles",
            "Cache layers",
            "Agent statistics",
            "Execution routes",
            "Laya",
            "Laya capture",
            "Search runtimes",
            "Optimization",
        ],
    ),
    (
        "Diagnostics",
        &[
            "Runtime health",
            "Service health",
            "Capabilities",
            "Workflow usage",
            "Repair priorities",
            "Process sessions",
            "Recent errors",
            "Recovery journal",
            "Diagnostics",
            "Audit",
            "Agent storage",
            "Maintenance",
            "Project and diagnostics archives",
        ],
    ),
    (
        "Settings",
        &[
            "Settings",
            "Settings — activity mode",
            "Updates",
            "Agent setup",
            "Client integrations",
            "Instruction compression",
        ],
    ),
];

pub(super) fn knowledge_operation_id_is_unique(operation_id: &str, known_ids: &[&str]) -> bool {
    let operation_id = operation_id.trim();
    operation_id.is_empty()
        || known_ids
            .iter()
            .filter(|candidate| candidate.trim() == operation_id)
            .count()
            == 1
}

pub(super) const OVERVIEW_DRILLDOWNS: &[(&str, &str)] = &[
    ("Active API requests", "Active requests"),
    ("Queued work", "Scheduler queue"),
    ("Running work", "Scheduler running"),
    ("Async jobs", "Async jobs"),
    ("Work orders", "Work orders"),
    ("Health and dependencies", "Runtime health"),
    ("Endpoint analytics", "Endpoint analytics"),
    ("Model and route utilization", "Model statistics"),
    ("Cache layers", "Cache layers"),
    ("Token efficiency", "Telemetry report"),
    ("Hardware and accelerators", "Hardware"),
    ("Preprocessing projects", "Projects"),
];

pub(super) fn view_destination(target: &str) -> Option<(usize, usize)> {
    PAGES.iter().enumerate().find_map(|(page, (_, views))| {
        views
            .iter()
            .position(|candidate| *candidate == target)
            .map(|view| (page, view))
    })
}

pub(super) fn board_density(compact: bool) -> (f32, usize, f32) {
    if compact {
        (130.0, 48, 2.0)
    } else {
        (190.0, 80, 8.0)
    }
}

// Stable protocol names remain in PAGES; the shell uses task-oriented labels.
pub(super) fn view_label(view: &'static str) -> &'static str {
    match view {
        "Requests" => "Request history",
        "Trace index" => "Request traces",
        "Project config" => "Project settings",
        "Search workspaces" => "Search indexes",
        "Telemetry report" => "Token usage",
        "Runtime health" => "Observability",
        "Service health" => "Service logs",
        "Capabilities" => "Hub capabilities",
        "Agent event stream" => "Agent events",
        "Models & search" => "Models overview",
        "Model configuration" => "Routing & configuration",
        "Model inventory" => "Installed models",
        "Resident inventory" => "Loaded models",
        "Ollama management" => "Ollama",
        "Search runtimes" => "Embeddings & reranker",
        "Optimization" => "Adaptive optimization",
        "Settings" => "Preferences",
        "Settings — activity mode" => "Activity mode",
        "Project and diagnostics archives" => "Export & restore",
        "Knowledge" => "Repository knowledge",
        "Memory" => "Agent memory",
        "GPU" => "Accelerators",
        _ => view,
    }
}

pub(super) fn localized_page_label(
    locale: crate::settings::Locale,
    page: &'static str,
) -> &'static str {
    translations::text(locale, page)
}

pub(super) fn localized_view_label(
    locale: crate::settings::Locale,
    view: &'static str,
) -> &'static str {
    translations::text(locale, view_label(view))
}

pub(super) fn localized_view_group(locale: crate::settings::Locale, view: &str) -> &'static str {
    translations::text(locale, view_group(view))
}

pub(super) fn localized_view_description(
    locale: crate::settings::Locale,
    view: &str,
) -> &'static str {
    translations::text(locale, view_description(view))
}

pub(super) fn view_group(view: &str) -> &'static str {
    match view {
        "Tasks" | "Work Center" | "Plan execution" | "Plans" | "Plan board" | "Vision review" => {
            "PLAN & EXECUTE"
        }
        "Run history" | "Incidents" => "RUNS & INCIDENTS",
        "Changes & commits" => "REVIEW & COMMIT",
        "Active requests" | "Scheduler queue" | "Scheduler running" | "Async jobs"
        | "Work orders" => "LIVE WORKLOAD",
        "Requests" | "Trace index" | "Endpoint analytics" | "Telemetry history" => {
            "REQUEST HISTORY & INSIGHT"
        }
        "Semaphores" | "File leases" | "Worktrees" | "Session briefing" | "Commands"
        | "Approved actions" | "Agent swarms" | "Task blackboard" | "Managed processes" => {
            "COORDINATION"
        }
        "Models & search"
        | "Model configuration"
        | "Model inventory"
        | "Resident inventory"
        | "Ollama management"
        | "Search runtimes" => "MODELS & SEARCH",
        "Hardware" | "GPU" | "Benchmark" | "Laya" | "Laya capture" => "HARDWARE & EVALUATION",
        "Telemetry report" | "Model statistics" | "Execution profiles" | "Cache layers"
        | "Agent statistics" | "Execution routes" | "Optimization" => "UTILIZATION",
        "Runtime health" | "Service health" | "Process sessions" | "Recent errors"
        | "Capabilities" => "HEALTH",
        "Workflow usage" | "Repair priorities" => "INSIGHT",
        "Recovery journal"
        | "Diagnostics"
        | "Audit"
        | "Agent storage"
        | "Maintenance"
        | "Project and diagnostics archives" => "MAINTENANCE",
        "Settings" | "Settings — activity mode" | "Updates" => "APPLICATION",
        "Agent setup" | "Client integrations" | "Instruction compression" => "INTEGRATIONS",
        _ => "WORKSPACE",
    }
}

pub(super) fn view_description(view: &str) -> &'static str {
    match view {
        "Search runtimes" => {
            "Inspect embedding and reranker readiness, active devices, fallbacks and reuse."
        }
        "Optimization" => {
            "Follow memory budgets, runtime tuning, semantic learning and retained evidence."
        }
        "Capabilities" => "See which Hub features are configured and where to inspect them.",
        "Workflow usage" => {
            "Compare recorded workflow outcomes and routing decisions over seven days."
        }
        "Repair priorities" => "See which recorded failures need investigation first.",
        "Agent swarms" => "Follow groups of agents, their assignments and verification results.",
        "Task blackboard" => "Read the shared notes and their revisions for a selected task.",
        "Managed processes" => {
            "Inspect a task's managed processes and their latest captured output."
        }
        "Overview" => "Check Hub health and return to your projects or drafts.",
        "Projects" => "Open a repository and check its indexing progress.",
        "Project config" => "Configure search and processing for this repository.",
        "Tasks" => "Create tasks, set acceptance criteria and check progress.",
        "Work Center" => "See what a task needs next, review its evidence and manage changes.",
        "Plan execution" => "Inspect the verified task and dependency state of a repository plan.",
        "Changes & commits" => "Review repository changes and publish explicitly verified commits.",
        "Plans" => "Turn project goals into tasks with clear scope and acceptance criteria.",
        "Plan board" => "See open, blocked and completed work across project plans.",
        "Run history" => "Inspect task attempts, evidence, and the events behind each result.",
        "Incidents" => "Track failures, record their cause, and verify the fix.",
        "Knowledge" => "Search project records, write declarations and hand off tasks.",
        "Memory" => "Find and manage context saved by your agents.",
        "Requests" => "Find past requests by operation, date or outcome.",
        "Trace index" => "Follow a request through tool calls, timings and recorded output.",
        "Activity" => "Review recent Hub activity and service events.",
        "Agent event stream" => "Follow recorded events from an agent or task.",
        "Models & search" => "Find model inventories, routing, retrieval and benchmarks.",
        "Model inventory" => "See which models are installed and available to use.",
        "Resident inventory" => "See which models are loaded into memory now.",
        "Model configuration" => "Inspect configured model roles and providers.",
        "Runtime health" => {
            "Understand Hub health and find every diagnostic workspace in one place."
        }
        "Service health" => {
            "Read service output, retained history, and the context behind failures."
        }
        "Settings" => "Set appearance, status checks and the Hub installation.",
        "Updates" => "Review and install a verified desktop release.",
        "Vision review" => "Choose an image and ask a local model to review it.",
        "Hardware" => "Check reported CPU, memory and accelerator capacity.",
        "GPU" => "Accelerator memory, utilization and current reservations.",
        "Model statistics" => "See which models handle requests and how they perform.",
        "Telemetry report" => "Compare recorded token usage and local processing savings.",
        "Active requests" => "Requests being handled by the Hub right now.",
        "Scheduler queue" => "Work waiting for an available execution slot.",
        "Scheduler running" => "Work currently assigned to execution slots.",
        "Async jobs" => "Follow background jobs and open their results.",
        "Work orders" => "Review delegated work, progress and returned results.",
        "Benchmark" => "Measure model performance with an explicit evaluation run.",
        "Endpoint analytics" => "Compare request volume, latency and errors by endpoint.",
        "Telemetry history" => "Review retained measurements over time.",
        "Semaphores" => "Inspect shared capacity and the owners of acquired slots.",
        "File leases" => "See which agents are coordinating edits to project files.",
        "Worktrees" => "See checkouts, branches and active worktree leases.",
        "Session briefing" => "Resume work with the latest project plans and task context.",
        "Commands" => "Follow Hub-managed commands and their outcomes.",
        "Approved actions" => "Review and run actions allowed by the local Hub.",
        "Search workspaces" => "See which projects are indexed and how much content is searchable.",
        "Ollama management" => "Inspect and manage models through the configured Ollama service.",
        "Execution profiles" => "Review recorded time and resource use by execution profile.",
        "Cache layers" => "See cache hits, misses and available savings measurements.",
        "Agent statistics" => "Compare the recorded workload and outcomes of connected agents.",
        "Execution routes" => {
            "See which routes handled recorded operations and how they performed."
        }
        "Laya" => "Review Laya readiness, routing decisions and evaluation evidence.",
        "Laya capture" => "Inspect recorded examples and capture status for Laya.",
        "Process sessions" => "Review processes observed by the Hub and their latest state.",
        "Recent errors" => "Find recorded failures and open the available request details.",
        "Recovery journal" => "Review recovery attempts and their recorded outcomes.",
        "Diagnostics" => "Run checks for Hub dependencies and configuration.",
        "Audit" => "Review recorded audit events and their outcomes.",
        "Agent storage" => "Inspect persisted agent records and storage usage.",
        "Maintenance" => "Review and run supported maintenance operations.",
        "Settings — activity mode" => {
            "Check the current activity mode and review a change before applying it."
        }
        "Instruction compression" => {
            "Prepare, review, apply or restore compressed agent instructions."
        }
        "Project and diagnostics archives" => {
            "Export a portable archive or review an archive before restoring it."
        }
        "Client integrations" => "Check whether your coding tools are connected to the Hub.",
        "Agent setup" => "Prepare connection instructions for a coding tool.",
        _ => "",
    }
}

pub(super) fn needs_repository(view: &str) -> bool {
    matches!(
        view,
        "Project config"
            | "Agent event stream"
            | "Tasks"
            | "Work Center"
            | "Plan execution"
            | "Changes & commits"
            | "Run history"
            | "Plans"
            | "Plan board"
            | "Incidents"
            | "Knowledge"
            | "Async jobs"
            | "Work orders"
            | "Session briefing"
            | "File leases"
            | "Worktrees"
            | "Agent swarms"
            | "Task blackboard"
            | "Managed processes"
    )
}

pub(super) fn default_view(page: usize) -> usize {
    let target = match PAGES[page].0 {
        "Work" => "Tasks",
        _ => PAGES[page].1[0],
    };
    PAGES[page]
        .1
        .iter()
        .position(|name| *name == target)
        .unwrap_or(0)
}

#[cfg(test)]
pub(super) fn search_views(query: &str) -> Vec<(usize, usize)> {
    search_views_for_locale(query, crate::settings::Locale::English)
}

pub(super) fn search_views_for_locale(
    query: &str,
    locale: crate::settings::Locale,
) -> Vec<(usize, usize)> {
    let query = query
        .to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let tokens: Vec<_> = query.split_whitespace().collect();
    let mut matches = Vec::new();
    for (page, (section, views)) in PAGES.iter().enumerate() {
        for view in ordered_view_indices(page) {
            let name = views[view];
            let label = view_label(name);
            let localized_label = localized_view_label(locale, name);
            let keywords = format!(
                "{section} {label} {name} {} {} {} {}",
                view_group(name),
                localized_page_label(locale, section),
                localized_label,
                localized_view_group(locale, name),
            )
            .to_lowercase();
            let rank = if query.is_empty()
                || label.eq_ignore_ascii_case(&query)
                || name.eq_ignore_ascii_case(&query)
                || localized_label.eq_ignore_ascii_case(&query)
            {
                0
            } else if tokens.iter().all(|token| keywords.contains(token)) {
                1
            } else {
                let description = format!(
                    "{} {}",
                    view_description(name),
                    localized_view_description(locale, name)
                )
                .to_lowercase();
                if !tokens
                    .iter()
                    .all(|token| keywords.contains(token) || description.contains(token))
                {
                    continue;
                }
                2
            };
            matches.push((rank, page, view));
        }
    }
    matches.sort_by_key(|&(rank, _, _)| rank);
    matches
        .into_iter()
        .map(|(_, page, view)| (page, view))
        .collect()
}

pub(super) fn ordered_view_indices(page: usize) -> Vec<usize> {
    let views = PAGES[page].1;
    let groups = [
        "PLAN & EXECUTE",
        "RUNS & INCIDENTS",
        "REVIEW & COMMIT",
        "LIVE WORKLOAD",
        "REQUEST HISTORY & INSIGHT",
        "COORDINATION",
        "MODELS & SEARCH",
        "HARDWARE & EVALUATION",
        "UTILIZATION",
        "HEALTH",
        "INSIGHT",
        "MAINTENANCE",
        "APPLICATION",
        "INTEGRATIONS",
        "WORKSPACE",
    ];
    let priority = [
        "Tasks",
        "Work Center",
        "Plan execution",
        "Plans",
        "Plan board",
        "Changes & commits",
    ];
    let mut indices: Vec<_> = (0..views.len()).collect();
    indices.sort_by_key(|&index| {
        (
            groups
                .iter()
                .position(|group| *group == view_group(views[index]))
                .unwrap_or(groups.len()),
            priority
                .iter()
                .position(|name| *name == views[index])
                .unwrap_or(priority.len()),
            index,
        )
    });
    indices
}

#[cfg(test)]
mod catalog_tests {
    use super::*;

    #[test]
    fn every_view_has_one_destination_and_a_searchable_purpose() {
        for (page, (_, views)) in PAGES.iter().enumerate() {
            for (index, view) in views.iter().enumerate() {
                assert_eq!(view_destination(view), Some((page, index)), "{view}");
                assert!(!view_description(view).is_empty(), "{view}");
                assert!(
                    search_views(view_label(view)).contains(&(page, index)),
                    "{view}"
                );
            }
        }
    }
}
