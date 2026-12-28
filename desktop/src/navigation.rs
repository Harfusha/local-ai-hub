#[path = "i18n/navigation.rs"]
mod translations;

pub(super) const PAGES: &[(&str, &[&str])] = &[
    ("Home", &["Overview", "Activity", "Agent event stream"]),
    (
        "Projects",
        &["Projects", "Search workspaces", "Project config", "Architecture connections"],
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
        "Search workspaces" => "Index inventory",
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
        "Laya capture" => "Training data",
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
            "PLANS & TASKS"
        }
        "Run history" | "Incidents" => "REQUESTS & EXECUTION",
        "Changes & commits" => "COORDINATION",
        "Active requests" | "Scheduler queue" | "Scheduler running" | "Async jobs"
        | "Work orders" => "REQUESTS & EXECUTION",
        "Requests" | "Trace index" | "Endpoint analytics" | "Telemetry history" => {
            "REQUESTS & EXECUTION"
        }
        "Semaphores" | "File leases" | "Worktrees" | "Session briefing" | "Commands"
        | "Approved actions" | "Agent swarms" | "Task blackboard" | "Managed processes" => {
            "COORDINATION"
        }
        "Models & search"
        | "Model configuration"
        | "Model inventory"
        | "Resident inventory"
        | "Ollama management" => "MODEL LIFECYCLE",
        "Hardware" | "GPU" | "Benchmark" => "HARDWARE & BENCHMARKING",
        "Laya" | "Laya capture" | "Search runtimes" => "LAYA & SEARCH",
        "Telemetry report" | "Model statistics" | "Execution profiles" | "Cache layers"
        | "Agent statistics" | "Execution routes" | "Optimization" => "TELEMETRY & ROUTING",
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
        "Architecture connections" => "Compare recorded packages and routes across registered projects.",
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
        "Laya capture" => "Review personal retrieval examples and training data collection.",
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

fn view_search_aliases(view: &str) -> &'static [&'static str] {
    match view {
        "Project config" => &["project configuration", "konfigurace projektu"],
        "Projects" => &["indexing", "indexace", "indexování", "předzpracování", "preprocessing"],
        "Model inventory" => &["installed", "nainstalované", "seznam modelů"],
        "Resident inventory" => &["loaded", "v paměti", "načtené"],
        "GPU" => &["vram", "grafická karta", "gpu memory"],
        "Runtime health" => &[
            "hub offline", "hub is offline", "hub neodpovídá", "hub je offline",
            "hub nereaguje", "hub not responding", "stav služby", "health check",
        ],
        "Service health" => &["logs", "logy", "logy služby", "service log", "protokol služby"],
        "Endpoint analytics" => &[
            "slow", "slow responses", "pomalé odpovědi", "pomalé požadavky",
            "pomalý hub", "latence", "latency", "p95",
        ],
        "Diagnostics" => &["connection test", "test spojení", "ověřit připojení", "kontrola závislostí"],
        "Repair priorities" => &["what to fix", "co opravit", "co opravit nejdřív", "troubleshoot"],
        "Scheduler queue" => &["stuck queue", "zaseknutá fronta", "čekající požadavky", "waiting requests"],
        "Trace index" => &["request id", "trace id", "id požadavku", "najít stopu"],
        "Changes & commits" => &["git", "commit", "commity", "změny souborů"],
        "Project and diagnostics archives" => &["backup", "záloha", "zálohy", "restore", "obnova"],
        "Settings" => &["jazyk", "language", "theme", "vzhled", "dark mode", "tmavý režim"],
        "Updates" => &["update", "aktualizovat hub"],
        "Active requests" => &["live requests", "živé požadavky"],
        "Telemetry report" => &["tokens", "tokeny", "spotřeba tokenů"],
        "Plan board" => &["kanban", "nástěnka plánu"],
        "Settings — activity mode" => &[
            "gaming",
            "gaming mode",
            "game mode",
            "hern\u{00ed} re\u{017e}im",
            "hr\u{00e1}n\u{00ed}",
            "re\u{017e}im \u{010d}innosti",
        ],
        "Recent errors" => &[
            "errors", "chyby", "poslední chyba", "timeout", "vypršel čas", "selhání",
            "transport closed",
            "transport disconnected",
            "spojen\u{00ed} ukon\u{010d}eno",
        ],
        _ => &[],
    }
}

fn normalized_search_text(value: &str) -> String {
    let folded: String = value
        .to_lowercase()
        .chars()
        .filter(|character| !matches!(character, '\u{0301}' | '\u{030a}' | '\u{030c}'))
        .map(|character| match character {
            '\u{00e1}' => 'a',
            '\u{010d}' => 'c',
            '\u{010f}' => 'd',
            '\u{00e9}' | '\u{011b}' => 'e',
            '\u{00ed}' => 'i',
            '\u{0148}' => 'n',
            '\u{00f3}' => 'o',
            '\u{0159}' => 'r',
            '\u{0161}' => 's',
            '\u{0165}' => 't',
            '\u{00fa}' | '\u{016f}' => 'u',
            '\u{00fd}' => 'y',
            '\u{017e}' => 'z',
            other => other,
        })
        .collect();
    folded
        .split(|character: char| !character.is_alphanumeric())
        .filter(|word| !word.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

struct SearchEntry {
    destination: (usize, usize),
    labels: [String; 2],
    exact: Vec<String>,
    keywords: String,
    description: String,
}

fn search_catalog(locale: crate::settings::Locale) -> &'static [SearchEntry] {
    use std::sync::OnceLock;
    static CZECH: OnceLock<Vec<SearchEntry>> = OnceLock::new();
    static ENGLISH: OnceLock<Vec<SearchEntry>> = OnceLock::new();
    let catalog = match locale {
        crate::settings::Locale::Czech => &CZECH,
        crate::settings::Locale::English => &ENGLISH,
    };
    catalog.get_or_init(|| {
        let mut entries = Vec::new();
        for (page, &(section, views)) in PAGES.iter().enumerate() {
            let group = localized_page_label(locale, section);
            for view in ordered_view_indices(page) {
                let name = views[view];
                let label = view_label(name);
                let local = localized_view_label(locale, name);
                let aliases = view_search_aliases(name);
                let mut exact = vec![
                    normalized_search_text(name),
                    normalized_search_text(&format!("{group} {local}")),
                ];
                exact.extend(aliases.iter().map(|alias| normalized_search_text(alias)));
                entries.push(SearchEntry {
                    destination: (page, view),
                    labels: [normalized_search_text(label), normalized_search_text(local)],
                    exact,
                    keywords: normalized_search_text(&format!(
                        "{section} {label} {name} {group} {local} {} {} {}",
                        view_group(name), localized_view_group(locale, name), aliases.join(" "),
                    )),
                    description: normalized_search_text(&format!(
                        "{} {}", view_description(name), localized_view_description(locale, name)
                    )),
                });
            }
        }
        entries
    })
}

pub(super) fn search_views_for_locale(
    query: &str,
    locale: crate::settings::Locale,
) -> Vec<(usize, usize)> {
    let catalog = search_catalog(locale);
    if query.trim().is_empty() {
        return catalog.iter().map(|entry| entry.destination).collect();
    }
    let query = normalized_search_text(query);
    if query.is_empty() {
        return Vec::new();
    }
    let tokens: Vec<_> = query.split_whitespace().collect();
    let mut matches = Vec::new();
    for entry in catalog {
        let rank = if entry.labels.contains(&query) || entry.exact.contains(&query) {
            0
        } else if entry.labels.iter().any(|label| label.starts_with(&query)) {
            1
        } else if tokens.iter().all(|token| entry.keywords.contains(token)) {
            2
        } else if tokens.iter().all(|token| {
            entry.keywords.contains(token) || entry.description.contains(token)
        }) {
            3
        } else {
            continue;
        };
        let (page, view) = entry.destination;
        matches.push((rank, page, view));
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
        "REQUESTS & EXECUTION",
        "PLANS & TASKS",
        "COORDINATION",
        "MODEL LIFECYCLE",
        "HARDWARE & BENCHMARKING",
        "TELEMETRY & ROUTING",
        "LAYA & SEARCH",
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

    #[test]
    fn czech_global_search_matches_with_or_without_diacritics() {
        let locale = crate::settings::Locale::Czech;
        let active = view_destination("Active requests").unwrap();
        for query in [
            "Aktivn\u{00ed} po\u{017e}adavky",
            "aktivni pozadavky",
            "aktivni\u{0301} poz\u{030c}adavky",
        ] {
            assert_eq!(
                search_views_for_locale(query, locale).first(),
                Some(&active)
            );
        }
        assert_eq!(
            normalized_search_text("Nastaven\u{00ed} / U\u{0301}koly"),
            "nastaveni ukoly"
        );
    }

    #[test]
    fn symptoms_resolve_without_diacritics_in_either_locale() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            for (query, target) in [
                ("hub neodpovida", "Runtime health"),
                ("pomalé odpovědi", "Endpoint analytics"),
                ("stuck queue", "Scheduler queue"),
                ("co opravit", "Repair priorities"),
                ("trace id", "Trace index"),
                ("test spojeni", "Diagnostics"),
                ("timeout", "Recent errors"),
            ] {
                assert_eq!(search_views_for_locale(query, locale).first().copied(),
                    view_destination(target), "{query}");
            }
        }
    }

    #[test]
    fn search_opens_operator_destinations_for_common_terms() {
        let mode = view_destination("Settings — activity mode").unwrap();
        let errors = view_destination("Recent errors").unwrap();
        for (locale, query, expected) in [
            (crate::settings::Locale::English, "Gaming", mode),
            (crate::settings::Locale::English, "gaming mode", mode),
            (crate::settings::Locale::English, "game mode", mode),
            (crate::settings::Locale::Czech, "hr\u{00e1}n\u{00ed}", mode),
            (
                crate::settings::Locale::English,
                "transport disconnected",
                errors,
            ),
            (
                crate::settings::Locale::Czech,
                "hern\u{00ed} re\u{017e}im",
                mode,
            ),
            (crate::settings::Locale::Czech, "herni rezim", mode),
            (crate::settings::Locale::Czech, "re\u{017e}im \u{010d}innosti", mode),
            (crate::settings::Locale::Czech, "rezim cinnosti", mode),
            (crate::settings::Locale::Czech, "Re\u{017e}im aktivity", mode),
            (crate::settings::Locale::English, "Transport closed", errors),
            (crate::settings::Locale::Czech, "Transport closed", errors),
            (
                crate::settings::Locale::Czech,
                "spojen\u{00ed} ukon\u{010d}eno",
                errors,
            ),
        ] {
            assert_eq!(
                search_views_for_locale(query, locale).first(),
                Some(&expected),
                "{query}"
            );
        }
    }

    #[test]
    fn operator_terms_and_breadcrumbs_open_the_intended_view() {
        use crate::settings::Locale::{Czech, English};
        for (query, target) in [
            ("logy", "Service health"), ("git", "Changes & commits"), ("vram", "GPU"),
            ("zalohy", "Project and diagnostics archives"), ("jazyk", "Settings"),
            ("kanban", "Plan board"), ("spotreba tokenu", "Telemetry report"),
        ] {
            assert_eq!(search_views_for_locale(query, Czech).first().copied(), view_destination(target));
        }
        for locale in [English, Czech] {
            for &(page, views) in PAGES {
                for &name in views {
                    let path = format!("{} / {}", localized_page_label(locale, page), localized_view_label(locale, name));
                    assert_eq!(search_views_for_locale(&path, locale).first().copied(), view_destination(name), "{path}");
                }
            }
        }
    }

    #[test]
    fn global_search_matches_compound_slash_labels() {
        let home_overview = view_destination("Overview").unwrap();

        assert_eq!(
            search_views("Home / Overview").first(),
            Some(&home_overview),
        );
        assert!(search_views("/").is_empty());
    }

    #[test]
    fn work_and_model_destinations_use_workflow_groups() {
        let groups = |page: &str| {
            let views = PAGES.iter().find(|(name, _)| *name == page).unwrap().1;
            views
                .iter()
                .map(|view| view_group(view))
                .collect::<std::collections::BTreeSet<_>>()
        };

        assert_eq!(
            groups("Work"),
            ["COORDINATION", "PLANS & TASKS", "REQUESTS & EXECUTION"]
                .into_iter()
                .collect(),
        );
        assert_eq!(
            groups("Models"),
            [
                "HARDWARE & BENCHMARKING",
                "LAYA & SEARCH",
                "MODEL LIFECYCLE",
                "TELEMETRY & ROUTING",
            ]
            .into_iter()
            .collect(),
        );

        let model_page = PAGES
            .iter()
            .position(|(name, _)| *name == "Models")
            .unwrap();
        let model_views = PAGES[model_page].1;
        let model_group_order = ordered_view_indices(model_page)
            .into_iter()
            .map(|index| view_group(model_views[index]))
            .fold(Vec::new(), |mut groups, group| {
                if groups.last() != Some(&group) {
                    groups.push(group);
                }
                groups
            });
        assert_eq!(
            model_group_order,
            [
                "MODEL LIFECYCLE",
                "HARDWARE & BENCHMARKING",
                "TELEMETRY & ROUTING",
                "LAYA & SEARCH",
            ]
        );
    }
}
