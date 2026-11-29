pub(super) const PAGES: &[(&str, &[&str])] = &[
    ("Overview", &["Overview", "Hardware", "GPU"]),
    (
        "Requests",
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
        ],
    ),
    (
        "Tasks",
        &[
            "Tasks",
            "Memory",
            "Incidents",
            "Vision review",
            "Run history",
        ],
    ),
    (
        "Coordination",
        &[
            "Plans",
            "Plan board",
            "Semaphores",
            "File leases",
            "Worktrees",
            "Session briefing",
        ],
    ),
    ("Projects", &["Projects", "Project config"]),
    ("Commands", &["Commands", "Approved actions", "Worktrees"]),
    (
        "Models & search",
        &[
            "Models & search",
            "Search workspaces",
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
        "Service health",
        &[
            "Runtime health",
            "Service health",
            "Process sessions",
            "Recent errors",
            "Recovery journal",
            "Diagnostics",
            "Audit",
            "Agent storage",
            "Maintenance",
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
    ("Activity", &["Activity", "Agent event stream"]),
    ("Transfers", &["Project and diagnostics archives"]),
    ("Knowledge", &["Knowledge"]),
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
