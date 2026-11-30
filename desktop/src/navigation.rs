pub(super) const PAGES: &[(&str, &[&str])] = &[
    ("Home", &["Overview", "Activity", "Agent event stream"]),
    ("Projects", &["Projects", "Project config"]),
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
            "Search workspaces",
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
pub(super) fn view_label(view: &str) -> &str {
    match view {
        "Requests" => "Request history",
        "Trace index" => "Request traces",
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
        "Settings" => "Preferences",
        "Settings — activity mode" => "Activity mode",
        "Project and diagnostics archives" => "Export & restore",
        "Knowledge" => "Repository knowledge",
        "Memory" => "Agent memory",
        "GPU" => "Accelerators",
        _ => view,
    }
}

pub(super) fn view_group(view: &str) -> &'static str {
    match view {
        "Tasks" | "Work Center" | "Plan execution" | "Plans" | "Plan board" | "Run history"
        | "Incidents" | "Vision review" => "PLAN & EXECUTE",
        "Changes & commits" => "REVIEW & COMMIT",
        "Requests" | "Active requests" | "Scheduler queue" | "Scheduler running" | "Async jobs"
        | "Work orders" => "LIVE WORKLOAD",
        "Trace index" | "Endpoint analytics" | "Telemetry history" => "HISTORY & INSIGHT",
        "Semaphores" | "File leases" | "Worktrees" | "Session briefing" | "Commands"
        | "Approved actions" | "Agent swarms" | "Task blackboard" | "Managed processes" => {
            "COORDINATION"
        }
        "Models & search"
        | "Search workspaces"
        | "Model configuration"
        | "Model inventory"
        | "Resident inventory"
        | "Ollama management" => "MODELS & SEARCH",
        "Hardware" | "GPU" | "Benchmark" | "Laya" | "Laya capture" => "HARDWARE & EVALUATION",
        "Telemetry report" | "Model statistics" | "Execution profiles" | "Cache layers"
        | "Agent statistics" | "Execution routes" => "UTILIZATION",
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
        "Capabilities" => "See which Hub features are configured and where to inspect them.",
        "Workflow usage" => {
            "Review seven days of recorded workflow outcomes and routing decisions."
        }
        "Repair priorities" => {
            "Follow evidence-based repair recommendations and their coverage limits."
        }
        "Agent swarms" => {
            "Inspect coordinated agent work, its state, history and verification receipts."
        }
        "Task blackboard" => {
            "Read the shared notes and versioned sections belonging to a selected task."
        }
        "Managed processes" => {
            "Inspect a task's managed processes and their latest captured output."
        }
        "Overview" => "Your local AI workspace, at a glance.",
        "Projects" => "Choose a repository and manage its indexing and preprocessing.",
        "Project config" => "Configure search and processing for this repository.",
        "Tasks" => "Define goals, scope, and acceptance criteria for an Agent OS task.",
        "Work Center" => "Review verified task obligations and control task-bound changes.",
        "Plan execution" => "Inspect the verified task and dependency state of a repository plan.",
        "Changes & commits" => "Review repository changes and publish explicitly verified commits.",
        "Plans" => "Turn project goals into tasks with clear scope and acceptance criteria.",
        "Plan board" => "See what is next, what is blocked, and what is verified complete.",
        "Run history" => "Inspect task attempts, evidence, and the events behind each result.",
        "Incidents" => "Track failures, record their cause, and verify the fix.",
        "Knowledge" => "Review shared knowledge and continue work across checkouts.",
        "Memory" => "Find and manage the context retained by your agents.",
        "Requests" | "Trace index" => {
            "Follow a request from input through execution to its outcome."
        }
        "Activity" | "Agent event stream" => "Follow recent activity without losing your place.",
        "Models & search" | "Model inventory" | "Resident inventory" => {
            "Inspect available models and their current runtime state."
        }
        "Model configuration" => "Choose models and routes for the work your Hub performs.",
        "Runtime health" => {
            "Understand Hub health and find every diagnostic workspace in one place."
        }
        "Service health" => {
            "Read service output, retained history, and the context behind failures."
        }
        "Settings" => "Make this workspace comfortable and configure the Hub.",
        "Updates" => "Review and install a verified desktop release.",
        "Vision review" => "Choose an image and ask a local model to review it.",
        "Hardware" => "Your machine's capacity and available accelerator telemetry.",
        "GPU" => "Accelerator memory, utilization and current reservations.",
        "Model statistics" => "See which models handle requests and how they perform.",
        "Telemetry report" => "Compare recorded token usage and local processing savings.",
        "Active requests" => "Requests being handled by the Hub right now.",
        "Scheduler queue" => "Work waiting for an available execution slot.",
        "Scheduler running" => "Work currently assigned to execution slots.",
        "Async jobs" => "Follow background jobs and open their results.",
        "Work orders" => "Review delegated work, progress and returned results.",
        "Benchmark" => "Measure model performance with an explicit evaluation run.",
        "Project and diagnostics archives" => {
            "Export a portable archive or review an archive before restoring it."
        }
        "Client integrations" | "Agent setup" => "Connect your coding tools to the same local Hub.",
        _ => "Inspect the current state and take a scoped action.",
    }
}

pub(super) fn needs_repository(view: &str) -> bool {
    matches!(
        view,
        "Project config"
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

pub(super) fn search_views(query: &str) -> Vec<(usize, usize)> {
    let tokens: Vec<_> = query.split_whitespace().map(str::to_lowercase).collect();
    PAGES
        .iter()
        .enumerate()
        .flat_map(|(page, (section, views))| {
            views
                .iter()
                .enumerate()
                .filter_map(|(view, name)| {
                    let searchable =
                        format!("{section} {name} {} {}", view_label(name), view_group(name))
                            .to_lowercase();
                    tokens
                        .iter()
                        .all(|token| searchable.contains(token))
                        .then_some((page, view))
                })
                .collect::<Vec<_>>()
        })
        .collect()
}

pub(super) fn ordered_view_indices(page: usize) -> Vec<usize> {
    let views = PAGES[page].1;
    let groups = [
        "PLAN & EXECUTE",
        "REVIEW & COMMIT",
        "LIVE WORKLOAD",
        "HISTORY & INSIGHT",
        "COORDINATION",
        "MODELS & SEARCH",
        "HARDWARE & EVALUATION",
        "UTILIZATION",
        "HEALTH",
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
