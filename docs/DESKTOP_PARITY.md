# Native desktop architecture and acceptance

[Documentation index](README.md) · [Test selection](TESTING.md) · [Historical desktop report](history/2026-12-01-desktop-parity.md)

This document defines current desktop boundaries, capability coverage and
release acceptance requirements. The [operator guide](DESKTOP.md) explains the
interface. The [current repository audit](audits/2026-12-01-public-master-audit.md)
records findings, repairs and verification evidence for PR #13. Historical
implementation notes and earlier test counts remain in Git history; they are
not evidence that the current candidate has passed a release gate.

## Architecture and ownership

The operator application is compiled Rust using eframe/egui 0.37, the Glow
renderer and AccessKit, with Rust 1.95 as its minimum toolchain. Its seven
primary sections are Home, Projects, Work, Knowledge, Models, Diagnostics and
Settings. [Cargo.toml](../desktop/Cargo.toml) and
[Cargo.lock](../desktop/Cargo.lock) define the dependency versions.

The native application owns presentation and in-window drafts. The Python Hub
owns service state, authorization, storage, task verification, scheduling and
model execution. Closing the window leaves the Hub running. Reads do not start
the Hub; Start, Stop and Restart are explicit lifecycle operations.

Desktop copy defaults to English, independent of the host language. The Czech
option is persisted with the local desktop preferences. Screen-scoped catalogs
hold translations while canonical destinations, operation keys, provider/model
identifiers, backend values, paths and user-authored content remain unchanged.
Missing catalog entries fall back to English.

| Component | Responsibility and boundary |
| --- | --- |
| [Shell](../desktop/src/shell.rs), [navigation](../desktop/src/navigation.rs) and [views](../desktop/src/views.rs) | Native controls, project selection, view history, scoped drafts and explicit operation review. There is no embedded browser engine or resident Python GUI. |
| [Transport](../desktop/src/transport.rs) | One-shot child processes receive bounded JSON through stdin and return bounded JSON through stdout. Worker execution, deadlines, stderr progress and output draining keep process work outside the UI render path. No extra listener or persistent bridge service is opened. |
| [Adapter](../tools/desktop.py) and [dispatch](../tools/desktop_dispatch.py) | Named, allowlisted operations select one handler. Domain modules own activity, coordination, observability, models and state. Requests use the selected installation, configuration and repository root. |
| [Operator catalog](../tools/desktop_operator.py) | Administrative operations have declared fields, types, bounds and mutation confirmation. The desktop does not accept arbitrary shell commands, executables or HTTP routes. |
| [Task contracts](../tools/desktop_contracts.py) and [plan drafts](../desktop/src/plan_draft.rs) | Typed acceptance criteria produce the Agent OS verified execution contract. Plan binding carries the saved graph, exact task/session identity and observed revision. |
| [Launcher](../tools/hubctl.py), [installer](../tools/install_desktop.py) and [release verifier](../tools/verify_desktop_release.py) | Select a verified, versioned native installation. Hub and Python installation remain explicit. A missing binary produces an error instead of choosing an unversioned executable. |

## Tray and login startup

The eframe process owns one native tray icon. Closing the window hides it while
the explicit tray Exit action follows the normal draft-preservation prompt. A
per-user instance lock prevents a second desktop process; a duplicate launch
signals the existing process to show and focus its window. Windows uses a named
per-session event and Unix uses the per-user lock file. Settings can register
the current executable for login on Windows, macOS or Linux; uninstall removes
only a startup record that points into the owned installation.

The tray polls Hub status and `/api/desktop/resources` every 30 seconds while
work is active and every 60 seconds when the Hub and preprocessing are idle.
CPU and RAM describe the Hub process tree; memory reports PSS, falls back to USS,
and stays unavailable when neither is available. GPU utilization and dedicated
VRAM are system-wide readings and may include shared or external backends;
integrated GPU VRAM and unavailable or stale telemetry stay `N/A`. Failed polls
mark the last metrics stale with their age. Mode, stop and preprocessing actions
are disabled when Hub status is unavailable or degraded. Restart is disabled
immediately while a confirmed restart runs. CPU stays warming when the sampled
process-tree membership changes; a stable follow-up sample restores the aggregate.
Linux does not support the selected tray crate's native tooltip, so the complete
localized status stays in the menu. Focused test sources cover these behaviors,
but were not run for the current checkpoint. Physical tray interaction and
per-platform login acceptance are still required before release.

After a successful install or update, an existing per-user login entry is
refreshed only when it can be verified as belonging to that installation. An
unrecognized or unsafe entry is left untouched.

Login entries now pass `--tray` on Windows, macOS and Linux, so automatic
startup keeps the main window hidden while the native tray runtime remains
available. If tray initialization fails, the app reveals and focuses its window
so startup remains usable. Settings and install refresh accept only the exact
prior Hub-owned command when upgrading an existing entry. Regression sources
were added in `eba7b519`; they were not run for this checkpoint. Per-platform
login and tray interaction remain unverified.

The normal entry point is `python tools/hubctl.py desktop`. Development and
installation selection use `LOCAL_AI_HUB_ROOT`, `LOCAL_AI_DESKTOP_PYTHON` and
`LOCAL_AI_CONFIG`, or the installation chooser. The adapter runs trusted code
from that selected checkout. The Hub retains its HTTP and MCP APIs; removed web
UI routes do not provide another operator interface.

## Shared interaction and data contracts

These requirements apply to every capability in the matrix below.

| Contract | Required behavior |
| --- | --- |
| Scope and ordering | Requests retain installation, project, selected record and revision context. Late responses cannot replace a newer scope or grant authority to an edited draft. Task operations require an explicit repository root and reject global aliases. |
| Draft preservation | Navigation, refresh and failed writes preserve changed forms. Success clears only the exact submitted draft; edits made after submission stay unsaved. Project/installation changes and close offer review, keep-working and explicit discard. Drafts live in the current window and do not promise crash recovery. |
| Mutation review | Confirmations show the target and relevant inputs/revisions. Escape cancels. Revision conflicts require a fresh observation. Unknown outcomes require inspection, not automatic replay. Busy lifecycle/transfer mutations cannot be silently abandoned by closing the window. |
| Results and history | Activity distinguishes successful, failed, unknown and unreported outcomes. Selecting a record opens full-page details instead of covering the list; Back returns to the same view. Task input/output appear as separate sections when retained. If either is missing, Activity exposes direct input/output read actions for a linked trace; each asks for confirmation and fetches only that field. Full trace remains available. Batch dismissal applies only to explicit successes. Navigation restores filters, records and drafts without replaying writes. Exact task/trace links override unrelated inventory filters. |
| Bounded work | Inventory pages, cursor reads, process output and inspector rendering are bounded. The generic inspector caps flattened fields at 12,000 and adapter responses at 8 MiB. Missing collections are distinguished from empty collections. |
| Freshness and visibility | The focused health cycle is lightweight and runs at 30-second intervals. Per-view refresh and F5 coalesce work for the active scope. Opt-in following pauses when hidden; background rendering does not create unrestricted polling. |
| Honest telemetry | Missing, unavailable, stale, estimated and measured values remain distinct. Charts retain gaps instead of substituting zero. Loaded-page counts, sampled requests and recorded outcome events are identified as such. Credentials and sensitive fields remain redacted. |
| Native usability | Seven primary sections and focused quick tabs keep common navigation visible; searchable “More views” exposes every advanced destination without repeating the full directory beside the workspace. Its filter clears when navigation would hide the current destination. Ctrl/Cmd+K searches all views; Ctrl/Cmd+L selects a project; Ctrl/Cmd+F focuses search; Back/Forward and Alt+Left/Right restore navigation. Narrow/wide layouts, light/dark/system appearance, keyboard focus and text labels remain usable without relying on color alone. |

## Capability and acceptance matrix

Each row describes a current implementation contract. The automated evidence
map below identifies its tests. Implementation and headless coverage do not
replace the platform checks in **Remaining release acceptance**.

| Capability | Native surface | Required behavior and acceptance boundary |
| --- | --- | --- |
| Connection and lifecycle | Home, toolbar, Service health | Show online, offline, warming and stale states. Explicit start is idempotent; restart/stop use verified process ownership. Never kill an unrelated listener. Hub lifetime is independent of window lifetime. |
| Project overview | Home | Group only roots with explicit Git/canonical identity; retain exact per-root status and open actions. Show a loading skeleton only while an initial snapshot is expected, and preserve unknown/degraded inventory as unknown rather than inventing empty results. |
| Workload overview | Home → Performance & health | Distinguish sampled active requests from total counts. Show queued/running scheduler, async job and work-order observations, failures, rates, latency and queue wait when reported. Duration ranges and drilldowns retain scope. |
| Host resources | Hardware and Accelerators | Show reported CPU/GPU/NPU and RAM values with measurement/estimate basis. Global GPU reservations show owner, generation, expiry and unknown/reaped states; inspection provides no operator release shortcut. |
| Request history | Requests and Active requests | Server-side action/status/time filters, search, sorting and before/after paging remain independent. Active rows retain the complete correlation ID and measured age. HTTP status, operation outcome and unreported result are separate. Trace navigation uses the exact selected request and clears conflicting saved filters. |
| Request traces | Request traces and Activity | Index filters apply before paging. Local recorded input, thinking and output remain distinct and are displayed as captured; index metadata and exports are redacted. The live preview returns bounded latest output/thinking with explicit offsets. An in-place retained-content reader shows 8,192-character windows from one bounded server page and preserves trace selection on failed or stale reads. Reviewed numeric content reads use the same reader. Cursor streaming handles deduplication, gaps and reset. Scrolling away pauses live following; Jump to latest resumes it. Export uses bounded redacted data. Missing retention is not an empty trace. |
| Endpoint measurements | Endpoint analytics and Telemetry history | Preserve process/window and optional project scope, filters, traffic/latency charts and bidirectional pages. Reset/purge confirms the exact project or explicit global target. Scoped reset leaves other projects intact. |
| Async jobs | Async jobs | Bounded metadata inventory supports action/state/time filters, sorting, attempts, progress, errors and exact task links. Inspect result or cancel by exact ID. Retry is limited to known-safe reviewed cases; unknown outcomes require inspection. Inventory excludes request/result payloads. |
| Work orders and recovery | Work orders and Recovery journal | Root-scoped state inventory, task links, exact status, cancellation and confirmed continuation answers. Recovery pages expose bounded metadata/outcome, exclude their own read event and do not leak request/response payloads. |
| Task contracts | Tasks and Work Center | Create/edit canonical goal, description, criteria, non-goals, constraints, risk, SLO, root and session with ownership/revision checks. Criteria require `source_review:`, `test:` or `benchmark:` evidence. Completion requires current Agent OS receipts; declared status is not verification. |
| Plan execution binding | Plans → Create execution task | Carry saved criteria and the full verified execution graph into the task draft, preserving dependencies and metadata. Bind only the exact created task/session to the observed plan revision. Dirty drafts cannot authorize binding; backend contract equality is authoritative. |
| Verified execution | Work Center, Plan execution and Knowledge | Page obligations and newest-first receipts separately; retain stale/failed/superseded evidence and retention gaps. Independent critic identity and task binding gate completion. Steering and problem defer/reject/resume/publish retain spec/plan revisions. See [Verified execution](VERIFIED_EXECUTION.md). |
| Plans and board | Plans and Plan board | Search/filter tasks, compact Kanban, declared versus verified progress, create/edit/archive, task create/edit/delete/move, dependencies and specification references. Revision checks preserve omitted graph/JSON metadata. Editing a title cannot imply completion. |
| Agent coordination | Session briefing, Semaphores, Leases and Worktrees | Show partial-data/plan warnings. Semaphores retain exact owner/name/capacity/TTL; release uses observed ownership. Worktree inspection/release/prune is scoped and reviewed. No implicit destructive cleanup or force release. |
| Projects | Project inventory and Indexing controls | Register/reindex/pause/resume/unregister and purge use explicit targets. Global preprocessing/cleanup confirms broader scope. Compact rows keep measured progress labels readable. Search/filter/sort pages of at most 100 repository groups; keep a group together and move unavailable roots into a distinct missing-folder section without dropping exact-root actions. |
| Project configuration | Projects → Settings | Edit typed scope/model/context/file handling, including entry points and pinned context. Relative paths reject traversal and invalid absolute/glob input where forbidden. Raw-file SHA revisions protect saves and preserve unrelated TOML fields/comments. |
| Memory and incidents | Memory, Incidents and Knowledge | Agent OS memory uses permitted explicit identities/scopes with list/find/get/record/delete and confirmed compaction. Repository facts and negative knowledge use versioned Knowledge preview/save. Incidents use root-scoped query/status; retired direct repository writes are rejected. |
| Repository knowledge | Knowledge workspace | Catalog, query, diff, impact, schema validation, reviewed preview/save, batches and remediation retain exact revision/digest authority. Published problem decisions and portable handoffs preserve ancestry and immutable receipts. Changed inputs invalidate publication; duplicate labels retain scope context. |
| Git changes and commits | Changes & commits | Bounded summary/details/delta preserve observation and continuation revisions. Exact-hunk staging, verification manifests, reviewed sequences and publication retain preview digests, exact trees and receipts. Recovery cannot invent successful publication. Release/PR drafts are read-only. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md). |
| Approved commands | Commands and Approved actions | Show observed running/recent status and block reasons. The fixed catalog provides typed fields and native path pickers. Supervisor state comes from the live catalog. No free-form shell or arbitrary command passthrough. |
| Models and routing | Models overview, Installed models, Loaded models and Ollama | Searchable 50-record card pages distinguish configured, installed, resident, routed and available models. Report actual memory/context metrics only when present. Exact-model benchmark and detail actions preserve selection. Pull is opt-in; deletion requires a fresh nonresident observation. Routing & configuration inspects the redacted model-role/provider configuration; it is not a role editor. |
| Retrieval runtimes and adaptive optimization | Embeddings & reranker and Adaptive optimization | Show actual versus configured backend/device, load errors, cache reuse, batching, memory policy, tuning observations, retained learning and evidence reuse. Missing, stale, warming, disabled and failed dependencies remain explicit. Read-only inspection does not start models. |
| Retrieval indexes | RAG index review | Bounded 100-record pages distinguish available, missing, unverified and unknown indexes. Stale offsets are recoverable and search describes the loaded page. Inspection does not imply destructive cleanup. |
| Benchmarks and evaluation | Benchmarks, Evaluation and drift reports | Hardware benchmark, suite/prompt evaluation, reports and same-prompt auto/high comparison review exact inputs and inference/telemetry effects. Dedicated result views preserve token-count basis, context/memory evidence, per-case output and failures, prompt expansion and reported drift denominators. Comparison preserves both independent responses, partial failure, timing and explicit unknown outcomes without replay. Cached output is not fresh generation speed. Matched Hub on/off reports retain actual server windows, evaluated sample counts and gate verdicts. Stored results are distinct from live values. Synthetic tests do not certify real model quality, capacity or performance. |
| Laya collection | Laya capture | Show collector enablement, queued/persisted samples and observed training/retrieval counters before the existing capture reasons and stages. Collector availability, scope and stale data remain explicit; counts do not prove model training or quality. |
| Vision input | Vision workspace | Native PNG, JPEG and still WebP selection inspects decoded format, dimensions, byte size and hash. Confirmed transmission revalidates the exact bytes. Saved Browser Bridge captures have a separate paged chooser and require explicit server readiness before review. Bounded results link to the exact request trace. |
| Operational logs | Diagnostics → Service logs | Fixed sources expose Hub, stderr, supervisor, llama.cpp and configured agent JSONL. Authenticated reads use source IDs, never arbitrary paths. Pages are at most 512 KiB with 100/250/500 physical lines; cursor identity detects rotation/truncation. Copy preserves original text/multiline context. |
| Agent and process inspection | Task blackboard, Managed processes and Agent swarms | Exact task links retain owner/version context. Managed output is bounded to the latest 30 lines/8 KiB. Process/swarm lists have 100-record pages, bounded offsets and explicit roots. Returning to inventory restores filters/page. |
| Diagnostic interpretation | Observability, Workflow usage, Repair priorities and Hub capabilities | Link state, circuit breakers, errors, recording availability, audit and recovery. Seven-day workflow values count outcomes, not unique tasks. Repair evidence includes confidence/source coverage. Configured capabilities differ from runtime health; Laya displays reported runtime/capture state. |
| Operator settings | Settings | Canonical allowlisted hardware, preprocessing and feature settings show default/effective/source. Save changed fields with the observed revision; reset is confirmed. Credentials, arbitrary paths and internal tuning are excluded. Telemetry off/minimal/full has separate review and retention disclosure. |
| Activity mode | Settings → Activity mode | Display observed mode separately from the proposal. Applying active, gaming, maintenance or preprocessing requires review. Maintenance gates agent work before Agent OS database access; operator health/mode/app controls remain available. |
| Instructions and client setup | Instruction compression and Client integrations | Stage the configured model or override for one root or explicit all-agent scope. Reuse staging directory across review/apply/restore; manifest review binds exact bytes/SHA. Client status/detect/preview/inject/remove/config and agent generate/deploy use the typed catalog. |
| Transfers and maintenance | Export & restore and Maintenance | Primary archive actions remain above indexing details. Project export shows the exact selected root's indexing state, observed content counts and measured progress before review. Partial data remains explicitly exportable; missing/stale state cannot establish readiness. Bounded ZIP transfer uses exact roots, native pickers and progress. Dedicated receipts preserve exact file/project identity, restored counts, incomplete imports, cleanup/recovery and unknown outcomes. Encrypted diagnostic export keeps its password out of generic results, requires reveal/copy and clears on navigation. Named DB optimization, expired-data purge, agent cleanup, trace purge, stats reset and build-cache cleanup review exact effects. |
| Updates and installation | Settings → Updates | Check the current candidate; install only an eligible observed version/revision after confirmation. Desktop-local identity controls updates. Versioned installation, checksums, atomic receipts, rollback and one-time migration remain transactional. Native launchers and explicit headless opt-out survive upgrade. |

### Observability source limits

Logs expose retained sources available to the configured Hub. The catalog caps
numbered Hub archives at 64 and stderr/supervisor archives at three each; larger
configured/observed retention is reported explicitly. Archives are separate
sources, not a fabricated continuous stream. Follow refreshes the latest bounded
page every five seconds while focused, and pauses on older pages, navigation or
read failure.

Agent telemetry reads the Hub-configured recorder path. Off/minimal mode may
still have retained events; minimal counters belong to the producing process.
Other MCP/hook processes may have another recorder. The app does not search
unrelated directories. Audit reads separate SQLite events. OS service logs,
unrelated provider installations and independently managed Ollama logs are
outside this catalog. Unrecorded/expired events cannot be reconstructed from
current counters.

## Historical web operator workflows

The final retained web dashboard sources at `027ea609` include 91 static
buttons, 23 selectors and 37 inputs, alongside dynamically rendered actions.
The inventory below uses those sources and their authenticated Hub operations
as the comparison point for the native workflows. See the [historical HTML](https://github.com/Harfusha/local-ai-hub/blob/027ea609b0ef3eef52d643f429503371c6aafa2e/src/local_ai_hub/ui_static/dashboard.html).
The current master crosswalk names all **141 unique static control IDs** and all
**59 literal interactive IDs** found in the 20 deleted TypeScript modules; the
60th generated control, the event pager, is created dynamically and is mapped
separately. This proves ID-to-surface mapping only, not complete behavior or
installed interaction parity.

| Web section | Native workflow | Current evidence |
| --- | --- | --- |
| Overview | Home, Performance & health, Hardware and Models | Native cards map reported counts, health, pricing-profile estimates, timing and cache evidence. Recent request rows and the Performance project list show the final project path component; exact roots remain in Technical details or on hover. The Windows window displayed aggregate project scope against an isolated live Hub. |
| Requests | Request history, Active requests, Request traces and Endpoint analytics | Native filters, cursor reads, exact request identities and structured event redaction have focused tests. Request lifecycle and recorded outcomes stay separate. |
| Tasks | Tasks, Run history, Work Center, Incidents, Memory and verification | Task forms and retained runs use exact project scope. The Windows window accepted keyboard input and marked the task draft unsaved. Trace payload reads retain their selected-field confirmation. |
| Coordination | Plans, Plan board, Semaphores, File leases, Session briefing and Worktrees | Native list navigation uses the observed Hub continuation cursor. Tests cover its passage through the desktop adapter, scope preservation and plan drafts. Mutating controls retain their explicit review. |
| Projects | Projects, Search indexes, Project settings and Knowledge | Native cards identify exact roots. The Windows window displayed four synthetic registrations, distinguished a missing folder, paged the Home inventory and opened the selected project. |
| Commands | Commands and Approved actions | Native actions use a typed catalog. Tests cover catalog states, explicit recovery and the unchanged operation confirmation. |
| Models & search | Models, Accelerators, Installed and Loaded models, Retrieval runtimes, Benchmarks, Evaluation and Vision Review | The native views distinguish reported settings, measured availability, estimates and model execution. Vision Review accepts a local image or a previously committed Browser Bridge capture. |
| Service health | Service logs, Runtime health, Recovery journal, Diagnostics and Repair priorities | Native views keep log source, pagination, reliability and diagnostic authority. Operational errors and missing evidence have distinct states. |
| Settings | Settings, Activity mode, Updates, Agent setup and Client integrations | Native scope and revision checks protect settings changes. Telemetry and activity changes use the explicit confirmation flows. |
| Transfers | Export & restore and Maintenance | Native dialogs and exact-root receipts cover archive selection, partial results and recovery. Windows archive behavior has targeted export and restore tests. |
| Activity | Activity, Agent events and full-page records | Native history and event views keep exact request links and distinguish retained evidence, failed operations and unknown outcomes. |

### Current source crosswalk: Projects and Knowledge

The following legacy controls are mapped against the current local master. “Present” is source and headless-test evidence; live registered data and OS-level interaction remain separate acceptance checks.

| Historical controls | Current native behavior | Evidence and status |
| --- | --- | --- |
| `projectSearch`, `projectFilter`, `projectSort`, `projectGroupWorktrees` | Projects searches, filters, sorts and groups by repository identity while preserving each checkout's actions. | [Projects controls and rendering](../desktop/src/views/projects.rs#L147), [grouping and page tests](../desktop/src/views/projects.rs#L1514). **Present** in source and regression tests; actual installed inventory remains **unverified**. |
| `prepAllToggle`, `regProjectBtn`, `cleanMissingBtn`, `regProjRoot`, `regProjForce`, `delOpt1`, `delOpt2` | Projects exposes global pause/resume, registration, missing-project cleanup and reviewed per-root registration/removal choices. | [Project actions](../desktop/src/views/projects.rs#L223), [exact-root operations](../desktop/src/views/projects.rs#L691). **Present** in source and bridge contracts; live confirmation/result journeys remain **unverified**. |
| `knowledgeRefreshBtn`, `knowledgeSyncBtn`, `knowledgeQueryBtn`, `knowledgeImpactBtn`, `knowledgeReviewPreviewBtn`, `knowledgeReviewApplyBtn`, `knowledgeRemediationBtn`, `knowledgeRemediationCreateBtn`, `knowledgeRecordPreviewBtn`, `knowledgeRecordPublishBtn` | The Knowledge workspace refreshes its catalog, syncs status, searches and inspects impact, and gates remediation or record writes behind preview/review. | [Knowledge workspace](../desktop/src/views/knowledge.rs#L329), [knowledge workflow contracts](../desktop/src/knowledge_workflow.rs#L288). **Present** in source; current-user data and installed click paths remain **unverified**. |
| `requestHistorySearch`, `requestHistoryAction`, `requestHistoryStatus`, `requestHistoryPeriod`, `requestHistoryReset` | Requests filters the loaded history by exact request text, endpoint, status and period; Reset restores the default newest-first view and reloads. | [Requests history controls](../desktop/src/views/requests.rs#L1082), [exact trace drilldown and filter reset tests](../desktop/src/views/requests_search_tests.rs#L190). **Present** in source and headless interactions; installed live-history behavior remains **unverified**. |
| `workSearch`, `workState`, `requestHistorySort` | Work orders and async jobs retain typed search, state and sort controls; exact task links open the selected record without inheriting list filters. | [Work-order controls](../desktop/src/views/requests.rs#L856), [exact task-link regression](../desktop/src/views/requests.rs#L1619). **Present** in source; live scheduler records remain **unverified**. |
| `traceHistorySearch`, `traceHistoryState`, `traceKind`, `traceTableSearch`, `traceTableState`, `traceTableSort`, `traceTechnicalDetails`, `traceRefresh` | Trace index filters and sorts before paging; the selected trace opens its bounded retained-content workspace, with technical details disclosed separately. | [Trace controls](../desktop/src/views/requests.rs#L1357), [trace workspace](../desktop/src/trace_workspace.rs#L1350). **Present** in source and trace regressions; installed retained-history behavior remains **unverified**. |
| `subtabTasks`, `subtabMemory`, `subtabIncidents`, `subtabTrajectories`, `agentOsCreateTaskBtn`, `agentOsTasksMore`, `agentOsRecordMemBtn`, `trajEventPager`, `visionReviewOpen` | The old Agent OS subtabs are native Tasks, Memory, Incidents, Run history and Vision Review destinations. Task and memory writes keep their typed scope and confirmation; run events page by the returned cursor. | [Tasks and memory views](../desktop/src/views/tasks.rs#L2356), [Vision review destination](../desktop/src/window.rs#L211), [task search and paging tests](../desktop/src/views/tasks.rs#L4161). **Present** in source and headless tests; installed task/memory data and native picker journeys remain **unverified**. |
| `subtabCoordBoard`, `subtabCoordSemaphores`, `subtabCoordPlanProgress`, `subtabCoordBriefing`, `coordNewPlanBtn`, `coordEditPlanBtn`, `coordNewCardBtn`, `coordAcquireSemBtn`, `coordGenerateBriefingBtn` | The former Coordination subtabs map to Plan board, Semaphores, Plan progress and Session briefing. Plan/task edits retain revision fences; semaphore acquire/release and worktree maintenance require reviewed exact identities. | [Coordination views](../desktop/src/views/coordination.rs#L1), [plan request contract tests](../desktop/src/views/coordination.rs#L1229). **Present** in source and request regressions; installed coordination state and keyboard journeys remain **unverified**. |
| `refreshWorktreesBtn`, `pruneWorktreesBtn`, `worktreeRoot` | Worktrees loads the repository-scoped list into the native result panel, which shows path, branch, HEAD and status. Selection is keyed by exact path; prune is confirmed at repository scope and release requires the selected exact path. | [Worktree record fields](../desktop/src/records.rs#L382), [worktree selection identity](../desktop/src/records.rs#L633), [reviewed actions](../desktop/src/views.rs#L91). **Present** in source and bridge contracts; installed repository inventory and prune/release result remain **unverified**. |
| `detailedTelemetryToggle`, `activityModeActive`, `activityModeGaming`, `activityModeMaintenance`, `activityModePreprocessing`, `pauseEvents`, `prepToggle`, `purgeDebugTracesBtn`, `purgeCacheBtn`, `purgeStatsBtn`, `optDbBtn`, `doctorBtn` | Global telemetry/activity controls are in Settings and the toolbar; preprocessing controls are in Projects; purge, database and diagnostic actions are in Maintenance/Service health with exact reviewed scope. | [Toolbar state and operation routing](../desktop/src/window.rs#L180), [Settings](../desktop/src/views/settings.rs#L1), [Projects](../desktop/src/views/projects.rs#L223). **Present** in source and bridge contracts; actual confirmation/result flow remains **unverified**. |
| `overviewHealthAction`, `pricingProfileSelect`, `sloScope`, `residentInventoryRefresh`, `diagramVisionReviewOpen`, `ragWorkspaceReviewBtn`, `arenaRunBtn` | Overview and Performance controls map to Runtime health, recorded token efficiency, period selection, Resident inventory, Vision review, read-only index review and confirmed route comparison. | [Aggregate Home](../desktop/src/views/home_global.rs#L1), [Models and benchmark views](../desktop/src/views/models.rs#L1), [Vision review](../desktop/src/window.rs#L211). **Present** in source/render regressions; actual hardware/model measurements remain **unverified**. |
| `diagnosticsExportBtn`, `diagnosticsCopyPassword`, `loadLogs`, `copyLogsBtn` | Service health provides readable diagnostics/log pages; encrypted support export uses Transfers and reveals/copies the password only from its exact receipt. | [Observability](../desktop/src/observability.rs#L1), [log workspace](../desktop/src/log_workspace.rs#L1), [Transfers](../desktop/src/views/transfers.rs#L1). **Present** in source and focused receipt/redaction tests; live log and archive journeys remain **unverified**. |
| `cfgSave`, `cfgReload`, `cfgReset`, `bundleImport`, `bundleFile`, `bundleTargetRoot` | Settings edits the allowlisted observed config through review; reset has a separate confirmation. Transfers uses native archive pickers, exact project scope and an explicit import review. | [Settings drafts](../desktop/src/views/settings.rs#L1), [Transfer workflows](../desktop/src/views/transfers.rs#L1). **Present** in source and contract tests; installed persistence, picker cancellation and recovery remain **unverified**. |
| `eventSeverity`, `eventSource` | Activity restores severity and source filters on retained events and preserves request/trace identity. | [Activity view](../desktop/src/views/activity.rs#L1), [event filtering](../desktop/src/activity_center.rs#L1). **Present** in source and filter regressions; current recorder data remains **unverified**. |
| `agentOsRefresh`, `agentOsCleanup`, `agentOsRepoSelect`, `agentOsRoot`, `agentOsSearch`, `agentOsTaskStatus`, `agentOsMemSearch`, `agentOsMemScope`, `agentOsMemKind`, `agentOsIncSearch`, `agentOsIncFilter`, `subtabEndpointStatsJump`, `trajRefreshBtn`, `trajSearch` | Task, Memory, Incident and Run history views keep repository scope, typed status/query filters and refresh/paging; cleanup is a reviewed Maintenance action; endpoint analytics has its own Requests destination. | [Tasks and memory controls](../desktop/src/views/tasks.rs#L2356), [Requests/analytics controls](../desktop/src/views/requests.rs#L1217), [Maintenance actions](../desktop/src/views.rs#L91). **Present** in source and focused contracts; native live records and full keyboard journeys remain **unverified**. |
| `coordBoardPlan`, `coordBoardRoot`, `coordBoardSearch`, `coordCompactBtn`, `coordRefreshBoardBtn`, `coordRefreshPlanProgressBtn`, `coordRefreshSemBtn` | The desktop bridge collects all bounded plan-board pages and rejects mismatched scope or incomplete cards; the board keeps repository/plan scope, task search, compact-card preference and refresh actions. Plan progress and Semaphores reload their scoped snapshots. | [Coordination UI](../desktop/src/views/coordination.rs#L1), [plan board rendering](../desktop/src/work_board.rs#L1), [bridge pagination tests](../tests/test_desktop_control.py#L338). **Present** in source and headless tests; installed filter combinations remain **unverified**. |
| `knowledgeDecision`, `knowledgeFinding`, `knowledgeImpactPath`, `knowledgeQuery`, `knowledgeRecordJson`, `knowledgeReviewNote`, `knowledgeRoot` | Knowledge keeps scoped query/impact fields and review inputs; record import/save and finding decisions bind to the observed revision and require preview/review. | [Knowledge workflows](../desktop/src/views/knowledge.rs#L1204), [revision-bound writes](../desktop/src/knowledge_workflow.rs#L288). **Present** in source and contract tests; installed data/write results remain **unverified**. |
| `epScopeActive`, `epScopeAll`, `epScopeUnused`, `epStatsProjectSelect`, `epStatsRefreshBtn`, `epStatsResetBtn`, `epStatsSortSelect`, `epStatsTypeSelect` | Endpoint analytics retains active/all/unused scope, repository scope, type and sort filters; reset requires confirmation and exact scope. | [Endpoint analytics](../desktop/src/views/requests.rs#L1217), [request reset and scope regressions](../desktop/src/views/requests_search_tests.rs#L190). **Present** in source and targeted tests; live counters and reset result remain **unverified**. |
| `cfgProfile`, `cfgFeatStatus`, `cfgFeatRepo`, `cfgFeatTasks`, `cfgFeatRag`, `cfgFeatCommands`, `cfgFeatCoord`, `cfgFeatArtifacts`, `cfgFeatAgentOs`, `cfgFeatSubagents`, `cfgIntel`, `cfgPreprocess`, `cfgSerena` | Settings exposes observed profile and supported feature controls as typed, revision-bound drafts; only reviewed allowlisted changes are submitted. | [Settings view](../desktop/src/views/settings.rs#L1). **Present** in source and contract tests; persistence in the user's installation remains **unverified**. |
| `arenaPromptInput`, `ragWorkspaceSearch`, `ragWorkspaceStateFilter` | Benchmark binds both compared routes to one reviewed prompt; Search workspaces filters only observed inventory and distinguishes available, missing, unverified and unknown. | [Benchmark and search workspaces](../desktop/src/views/models.rs#L1), [availability classifier](../desktop/src/records.rs#L610). **Present** in source and regressions; real inference and current index inventory remain **unverified**. |
| `diagnosticsExportPassword`, `diagnosticsClosePassword`, `logFilterInput`, `logLinesSelect`, `reliabilityAction` | Encrypted-export passwords stay inside the explicit receipt controls; Logs filters a bounded page and selects its line count; the reliability shortcut opens failed Requests with the corresponding filter. | [Transfers](../desktop/src/views/transfers.rs#L327), [log workspace](../desktop/src/log_workspace.rs#L1), [Home drilldown](../desktop/src/views/home.rs#L1). **Present** in source and secret/filter tests; installed log and archive results remain **unverified**. |
| `visionScreenshot`, `visionPrompt`, `visionReviewSubmit`, `visionReviewClose` | Vision Review selects and locally inspects an image, then confirms the exact prompt and inspected bytes before transmission; leaving the page clears its review state. | [Vision Review controls](../desktop/src/window.rs#L211), [image inspection and submission](../desktop/src/views/models.rs#L1). **Present** in source and integrity tests; OS picker and live inference remain **unverified**. |
| `cfgFeatDashboard`, `visionFindingId`, `visionCaptureCurrentTab`, `coordBriefingAgentId` | These old controls are intentionally retired: the dashboard feature key is removed by migration; a frontend finding ID is not a trusted identity; browser-tab capture belongs to the browser extension; arbitrary briefing agent labels are replaced by the canonical session. | [Cutover and migration guards](../tools/check_desktop_cutover.py), [Vision identity contract](../desktop/src/views/models.rs#L1), [Session briefing](../desktop/src/views/coordination.rs#L1). **Intentionally retired**; native code does not add compatibility shims. |
| `modalClose` | Native operation confirmations and record-detail surfaces use the window close control; closing a confirmation cancels without dispatching its mutation. | [Confirmation and record detail window](../desktop/src/window.rs#L211). **Present** in source; OS-level close/cancel remains **unverified**. |

The deleted dashboard also generated controls from TypeScript templates. These
IDs were independently parsed from the 20 modules at the deletion commit's
parent; the pager ID is created dynamically and does not appear as a literal
static HTML control.

| Generated historical controls | Current native behavior | Evidence and status |
| --- | --- | --- |
| `newPlanId`, `newPlanTitle`, `newPlanDescription`, `editPlanTitle`, `editPlanDescription`, `newCardTitle`, `newCardDescription`, `newCardStatus`, `newCardOwner`, `newCardNextAction`, `newCardAcceptance`, `editTaskStatus`, `editTaskTitle`, `editTaskDescription`, `editTaskOwner`, `editTaskNextAction`, `editTaskBlocker`, `editTaskAcceptance` | Plans and Plan board use typed create/edit drafts bound to exact root, plan and observed revision; validation preserves graph metadata. | [Coordination forms](../desktop/src/views/coordination.rs#L1), [Plan board](../desktop/src/work_board.rs#L1). **Present** in source and request regressions; installed editing remains **unverified**. |
| `newSemName`, `newSemOwner`, `newSemCapacity`, `newSemTtl`, `newSemTimeout` | Semaphores validates the name/owner and bounded capacity, TTL and wait timeout before a confirmed acquire. | [Semaphore controls](../desktop/src/views/coordination.rs#L1). **Present** in source and bridge tests; live acquisition/release remains **unverified**. |
| `regProjRoot`, `regProjForce`, `delOpt1`, `delOpt2`, `confirmDeleteProjectBtn`, `confirmCleanMissingBtn` | Project registration, force and unregister/purge choices are explicit and root-scoped; missing-project cleanup uses its canonical action. | [Project registration and actions](../desktop/src/views/projects.rs#L223), [exact-root confirmation](../desktop/src/views/projects.rs#L691). **Present** in source and bridge regressions; live path and confirmation outcomes remain **unverified**. |
| `newTaskRoot`, `newTaskGoal`, `newTaskCriteria`, `newTaskScope`, `newTaskRisk`, `taskTransStatus`, `failTaskReason`, `taskCriteriaRefresh` | Tasks creates canonical scoped contracts, validates criteria, reviews status transitions and failure reasons, and reloads the exact completion gate. | [Task forms and transitions](../desktop/src/views/tasks.rs#L2863), [task contract tests](../desktop/src/views/tasks.rs#L4161). **Present** in source and payload tests; live completion evidence remains **unverified**. |
| `newMemKey`, `newMemVal`, `newMemScope`, `newMemKind`, `newMemTaskId` | Memory records preserve exact scope and task binding; repository knowledge writes use the revision-bound Knowledge preview/save path. | [Memory form](../desktop/src/views/tasks.rs#L2499), [Knowledge write workflow](../desktop/src/views/knowledge.rs#L1513). **Present** in source and contract tests; installed record results remain **unverified**. |
| `newIncClass`, `newIncMsg`, `newIncCause`, `newIncFix` | Incidents capture classification, description, cause and verified fix through Knowledge preview/save; direct legacy incident writes are rejected. | [Knowledge incident editor](../desktop/src/views/knowledge.rs#L1417). **Present** in source and bridge tests; installed review/save remains **unverified**. |
| `traceTableReset`, `workReset`, `trajEventPager` | Trace and Work orders resets clear their own filters/cursors; Run history retries the current event page or advances only to the server's `next_seq`. | [Requests controls](../desktop/src/views/requests.rs#L1357), [trace/event paging](../desktop/src/trace_workspace.rs#L2164). **Present** in source and cursor regressions; live retained-event gaps remain **unverified**. |
| `confirmConfigReset`, `confirmControlAction` | Configuration reset and other mutations show the exact reviewed request; cancel or close does not dispatch. | [Confirmation window](../desktop/src/window.rs#L211). **Present** in source and confirmation tests; installed result journeys remain **unverified**. |

The browser extension owns permission and capture for the exact tab. The
native Vision workspace lists committed captures with their reported readiness
and privacy mode. Selecting a ready capture opens a confirmation that identifies
the bundle and prompt. An isolated HTTP regression covers browser capture,
native catalog selection and submission to the current vision route with an
inference stub.

The desktop test suite renders every native destination at both 800 × 500 and
1200 × 760 with accessibility enabled and the Hub offline. These checks cover
layout entry and the absence of unexpected adapter operations or confirmation
dialogs. The live Windows observations above used isolated synthetic data.

## CLI entrypoint inventory

Supported actions are checked against the current `tools/hubctl.py` parser by
[CLI contract tests](../tests/test_desktop_cli_contract.py). Dedicated pages
cover common workflows; the bounded typed catalog covers administrative
operations. Acceptance requirements apply to both. Retired aliases have no
compatibility path.

| CLI command | Native surface | Contract |
| --- | --- | --- |
| `status` | Home, toolbar and Service health | Report connection and observed state. |
| `start` | Start Hub | Explicit, owned, idempotent lifecycle request. |
| `stop` | Stop Hub | Confirmed stop of the selected owned installation. |
| `restart` | Restart Hub | Confirmed owned stop/start with bounded outcome. |
| `watch` | Activity and focused health updates | Structured status/events, optional focused following and manual replay; JSON-lines is a CLI display format. |
| `desktop` | Native launcher | Launch a verified versioned binary; report missing installation. |
| `service-status` | Service health | Read-only selected service/supervisor state. |
| `agent-state` | Tasks, Memory, Incidents and storage inventory | Scoped canonical records and administrative inventory. |
| `cleanup` | Maintenance | Named agent cleanup, port inspection and offline DB optimization. |
| `clean` | Maintenance | Reviewed build/cache cleanup. |
| `generate` | Settings → Agent setup | Review generated configuration before optional deployment. |
| `tasks` | Tasks | Scoped paged inventory and canonical mutation/verification rules. |
| `plans` | Plans and Plan board | Revision-aware operations; explicit config selects installation. |
| `memory` | Memory and Knowledge | Permitted Agent OS scopes and compaction; repository records use Knowledge preview/save. |
| `doctor` | Diagnostics | Named diagnostic operation with readable retained checks, failure/warning priority, distinct disabled/unknown states and exact component inspection links. Report delivery does not certify component health. |
| `logs` | Service logs | Bounded sources, history and focused follow. |
| `pause` | Activity mode | Reviewed mode transition. |
| `resume` | Activity mode | Reviewed mode transition. |
| `mode` | Activity mode | Separate observed and proposed mode. |
| `compress-instructions` | Instruction compression | Stage, review, digest-bound apply/restore with one staging root. |
| `caveman-compress` | Retired alias | Parser rejection is tested; no compatibility path. |
| `client` | Client integrations | Status/detect/preview and reviewed inject/remove/config. |
| `knowledge` | Knowledge | Typed queries, reviewed changes, batches, remediation and handoffs. |
| `changes` | Changes & commits | Snapshot cursors, exact trees, verification receipts and reviewed publication. |
| `execution` | Work Center and Plan execution | Obligations, receipts, critic review and problem disposition. |

## CLI option contract crosswalk

This table covers every current argparse option. CLI display formats become
native structured results. The desktop does not expose unrestricted CLI input.

| CLI options | Native counterpart | Contract |
| --- | --- | --- |
| positional `action`, `sub_arg` | Dedicated pages and fixed catalog | Only named operations and declared fields. |
| `--root`, `--config` | Project/installation selection | Bind requests, drafts and revisions to scope. |
| `--client`, `--dry-run`, `--apply` | Client integrations and Knowledge | Separate preview from reviewed write. |
| `--install` | Agent setup deployment choice | Explicit boolean after generation/review. |
| `--all-agents`, `--model`, `--staging-dir` | Instruction compression | Review broader scope; preserve model/staging choice through lifecycle. |
| `--manifest`, `--manifest-sha256` | Native manifest picker/review | Bind apply/restore to exact reviewed bytes. |
| `--task-id`, `--status`, `--complete`, `--fail`, `--reason` | Tasks and Work Center | Exact scoped identity, canonical transitions and receipt-gated completion. |
| `--critic-review`, `--problem-id` | Work Center and Knowledge | Preserve critic/task and selected problem identity. |
| `--verification-file`, `--rerun-checks`, `--hunk-id`, `--allow-mixed-staged`, `--expected-tree` | Changes & commits | Review checks, exact hunks, mixed staging choice and tree identity. |
| `--change-limit`, `--change-offset`, `--continuation-revision`, `--current-observation-revision`, `--continuation-token` | Git snapshot pages | Preserve cursor/revision pairs; edits invalidate old authority. |
| `--scope`, `--key`, `--compact` | Memory and Approved actions | Explicit identity and bounded reviewed compaction. |
| `--query`, `--record-file`, `--expected-revision`, `--operation-id`, `--project-id`, `--knowledge-mode`, `--preview-digest`, `--include-historical-verification`, `--handoff-id`, `--base`, `--head`, `--changed-path`, `--finding-id`, `--subject-digest`, `--decision` | Knowledge and typed operations | Preserve schema, revisions, independent mutation IDs, handoff ancestry and reviewed decisions. |
| `--limit` | Bounded page sizes | Honor server bounds and disclose loaded-page limits. |
| `--vacuum`, `--ports` | Maintenance | Reviewed offline optimization and read-only listener inspection. |
| `-f`, `--follow` | Logs and event following | Opt-in, bounded and paused while hidden. |
| `--json` | Typed records and inspector | Preserve fields within transport/render limits. |
| `--no-auto-start` | Desktop read policy | No implicit start; explicit lifecycle controls. |

## Automated evidence map

Use current-candidate CI and the canonical audit for pass/fail results. This map
identifies what each layer establishes without copying run logs into this file.

| Layer | Source | What it proves |
| --- | --- | --- |
| Native unit/headless interaction | [Rust tests](../desktop/src/tests.rs) and modules alongside views; `cargo test --locked` | Request construction, scope/revision fences, drafts, navigation, bounded data, validation and simulated interaction. Does not exercise every OS dialog or assistive technology. |
| Rust quality/dependencies | [Desktop workflow](../.github/workflows/desktop.yml): formatting, Clippy with denied warnings, build and RustSec audit | Reproducible compilation and configured static/dependency checks. Build success does not prove a rendered workflow. |
| Bridge/operator contracts | [Control](../tests/test_desktop_control.py), [CLI](../tests/test_desktop_cli_contract.py), [catalog](../tests/test_desktop_operator_catalog.py), [updates](../tests/test_desktop_updates.py) | Named dispatch, exact payloads, revisions, confirmations, identity and argument bounds. |
| Real loopback acceptance | [HTTP acceptance](../tests/test_desktop_http_acceptance.py) | Actual JSON bridge subprocess against an isolated Hub HTTP server, typed plan/task binding, scoped reset and offline behavior. Model startup is disabled. |
| Observability/logs | [Observability](../tests/test_desktop_observability.py) and [operational logs](../tests/test_operational_logs.py) | Source allowlist, authentication, redaction, bounded pages/cursors, missing data and presentation contracts. |
| Managed lifecycle | Opt-in lifecycle case in [HTTP acceptance](../tests/test_desktop_http_acceptance.py) | Real detached supervisor start, idempotence, restart, stop, ownership and closed-port outcome; separate from graphical smoke. |
| Native process/window | [Smoke runner](../tools/desktop_smoke.py) and [smoke tests](../tests/test_desktop_smoke.py) | Real window/process readiness, focus/refresh, service independence and resource samples where the runner supports them. Inspect receipts for incomplete phases. |
| Install/update/distribution | [Install](../tests/test_desktop_install.py), [release](../tests/test_desktop_release.py), [source distribution](../tests/test_desktop_source_distribution.py) and [cutover guard](../tools/check_desktop_cutover.py) | Asset selection, launchers, transaction recovery, package contents and removal of retired UI assets. Real installed journeys remain separate. |
| Backend contracts | [Main CI](../.github/workflows/ci.yml), [Verified execution](VERIFIED_EXECUTION.md), [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) | The client does not bypass storage, scheduler, task completion, publication or authorization invariants. |

Desktop CI has Linux (`ubuntu-22.04`), Windows (`windows-latest`), macOS ARM
(`macos-latest`) and macOS Intel (`macos-15-intel`) jobs. Its release path packages
verified assets, binds platform SBOM/checksum evidence and requires Windows
signing and macOS signing/notarization for version tags. Workflow definitions
specify required checks; completed current-candidate runs establish outcomes.

## Current gap register — 2026-12-02

**Snapshot:** `master` at `5d7dc81fbae36f811036c8e9cf467a316f2f2978`; worktree was clean before this report. This register separates source-confirmed gaps from user reports that still need a fresh desktop run. It is not a claim that the native replacement or release is complete.

“Open” includes four different cases: a source-level UX defect, a reported issue
not reproduced on this revision, a plan/documentation mismatch, or a feature
whose platform/runtime acceptance is still missing. The closure column says
what evidence resolves each case; source presence alone is not a runtime pass.

The authoritative PR #10 plan remains active. Its `task_pr10_ux_inventory`,
`task_pr10_ux_foundation`, `task_pr10_ux_journeys` and `task_pr10_ux_acceptance`
are still in progress. It explicitly leaves broader historical parity,
cross-platform UI/accessibility, installed-service and performance evidence open.
See [the active plan](../.local-ai-hub/plans/plan_pr10_native_desktop.plan.json)
and the acceptance requirements below.

### Open, user-visible product gaps

| Priority | Gap | Current evidence and exact limitation | Closure evidence |
| --- | --- | --- | --- |
| P1 | **All-project Home is implemented; real-data acceptance remains.** With an online Hub and no draft, empty-scope Home now offers **View all requests**, registered-root counts, bounded project and retained HTTP previews, and exact drilldowns. It uses the existing global snapshot without additional rendering-triggered reads. | [Aggregate Home](../desktop/src/views/home_global.rs), [interaction and geometry tests](../desktop/src/views/home_global_tests.rs), and [native previews](DESKTOP.md#interface-previews). Headless checks cover filter reset, draft fencing, duplicate names, degraded sources and 800×500 controls. They do not establish the user's actual registrations or folder availability. | Cold launch with real registered projects and no selection. Reconcile displayed roots and recent requests against retained Hub data. Selecting a project must narrow relevant pages; returning to All projects must restore aggregate scope. Verify offline and stale recovery on an installed build. |
| P1 | **Registered-project workflow still needs installed-host acceptance.** The toolbar, Ctrl/Cmd+L and Home now open the registered Projects inventory through normal navigation. The custom-folder chooser remains a separate path; it is not the default toolbar destination. | [Project navigation](../desktop/src/shell.rs), [Home](../desktop/src/views/home.rs), and the `project_switcher_opens_registered_projects_instead_of_recent_paths` regression. Source and headless checks establish the destination and draft fencing, not the user's actual registrations or folder state. | Exercise the installed inventory with registered, missing and duplicate-name roots; verify indexing state, keyboard navigation and deliberate custom-folder selection. Scope changes must preserve drafts. |
| P1 | **Bounded inner readers still need broader native scrolling acceptance.** Requests retain a real 180 px result reader. The Projects 280 px region is the secondary More → Indexing details menu; the previously cited 180 px task-output example was a test harness, not a production workspace. The retained trace reader now has bounded Unicode windows and compact text-space checks. | [Request results](../desktop/src/views/requests.rs), [indexing detail menu](../desktop/src/views/projects.rs), [retained reader](../desktop/src/trace_workspace.rs), [full-window content tests](../desktop/src/trace_content_tests.rs). Normal and simultaneous-error fixtures retain usable captured text at 800×600. | Review remaining nested regions by their actual purpose on supported native platforms. Exercise wheel/trackpad and keyboard use, narrow/wide layouts and long retained records; keep bounded inner scrolling where it helps continuous output or secondary details. |
| P1 | **Task payload visibility depends on what telemetry retained.** Activity now has separate “Read task input” and “Read task output” actions when payload is absent and a trace is linked; they request a selected field and retain explicit confirmation. This fixes the navigation affordance, but it cannot recover content that was never captured. Detailed telemetry is opt-in and its setting affects future captures; old records may therefore remain without input/output. | [Activity actions](../desktop/src/window.rs#L211), [trace policy](#capability-and-acceptance-matrix). | In the running Hub, inspect records with retained input/output, output-only, input-only and no recorded payload. Prove each action requests only its field, displays missing/disabled retention honestly, preserves redaction and confirmation, and never substitutes another request's trace. Confirm users can reach the setting without losing selected record context. |
| P1 | **Run history has a live benchmark.** The guide documents staged prefetch, invalidation after desktop writes, two-second local-file change checks and a 30-second recheck when reopening an unchanged cached view. | Windows desktop frame test on `d83cb606` against an isolated live Hub with six task rows measured 785 ms on first display and 16 ms on cached reopen. The user reported 8.7 seconds with a different workload. [Cache and prefetch contract](DESKTOP.md#build-and-launch). | Compare the installed build and current master on the same history. Measure first open, cached reopen, reload, external task changes, file replacement, offline recovery and large pages. Record request counts and p50/p95 under comparable conditions. |
| P1 | **The data-preserving update migration is still an acceptance item.** Update documentation describes atomic cleanup of the retired unversioned executable. That is different from proving migration of dashboard-era configuration, project associations, task/history pointers or other persisted Hub data. The active UX-foundation task still asks to verify offline state migration with data preservation. | [Update guide](DESKTOP.md#portable-build), [active plan task](../.local-ai-hub/plans/plan_pr10_native_desktop.plan.json), [binding migration rule](superpowers/specs/2026-11-27-pr10-native-desktop-design.md#binding-compatibility-decision). | Use a disposable copy of a real old-format installation. Compare preserved project/config/history records before and after update. Cover success, no-network, interrupted migration, rerun/recovery and already-migrated state. Prove migration runs once, is idempotent and recoverable, and does not restore an old dashboard route or binary fallback. Keep real user data untouched. |
| P1 | **Historical behavior acceptance is incomplete.** All static dashboard control IDs and literal generated interaction IDs now map to current native surfaces with evidence states. A current PR #11/#12 file/symbol comparison is recorded in the refreshed consolidation checkpoint; their exact heads are ancestors of local master. The remaining crosswalk work is to verify each action's data source, result/empty/error/loading behavior and keyboard path against native, CLI, HTTP and MCP contracts. The dated history is revision-bound; its old test counts are not current receipts. | [Current control-level crosswalk](#current-source-crosswalk-projects-and-knowledge), [capability matrix](#capability-and-acceptance-matrix), [historical report](history/2026-12-01-desktop-parity.md), plan `task_pr10_ux_inventory`. | Exercise and trace each mapped flow against current source and candidate-bound tests/runtime receipts; mark behavior `present`, `partial`, `missing`, `intentionally retired` or `unverified`. Remove duplicate or obsolete code only after proving it is unused. |
| P1 | **Old-dashboard removal still needs clean-package guard and broader route proof.** The GET handler serves health/readiness and API routes, rejects `/` and non-API paths with 404, and has no legacy dashboard handler. The Python package-data allowlist includes no static dashboard assets; cutover/package guards forbid retired modules and assets. On a local sdist/wheel from `369deef`, the sdist installed into an isolated target without dependencies, `/health` returned 200, and `/` plus `/favicon.ico` returned 404. Neither archive nor install lists `ui_static` or `dashboard`; the installed tree includes `local_ai_hub/http_api_get.py`. | [GET route gate](../src/local_ai_hub/http_api_get.py#L183), [package-data allowlist](../pyproject.toml#L60), [cutover guard](../tools/check_desktop_cutover.py), [package guard](../tools/check_package_artifacts.py), [archive inspection](#package-archive-inspection-2026-12-07). | Run current cutover and clean-package checks on the exact candidate and check other retired routes on the isolated installed runtime. Keep guard strings/tests; remove only actual runtime remnants. |
| P1 | **Home/project data and missing-folder states need real-data proof.** The user reported that registered projects were not visible despite existing data. The current source has a project inventory and distinguishes an empty registration list, but this report has no current screenshot/runtime receipt proving the user's registered roots, deleted/moved folders and indexes are represented accurately. | [Project empty state](../desktop/src/views/projects.rs#L139); indexed project and missing-index behavior is specified in the capability matrix. | With the user's registered project inventory, reconcile counts and roots against Hub records without fabricating folders. Show each missing/unavailable path distinctly, preserve its stored project identity, and make index availability/status separate from folder availability. Check no-project, many-project and duplicate-name cases. |
| P2 | **Copy, hierarchy and page density still lack a complete UX pass.** Earlier screenshot showed clipped table columns behind a detail overlay, dense controls and a detail panel that obscured Activity. Source now uses a full-page inspector and direct task payload actions, but no current Windows screenshot verifies the new layout or establishes that every page uses consistent headings, primary actions, spacing and terminology. | [Current detail implementation](../desktop/src/window.rs#L180); user-provided Activity screenshot from 2026-12-01. | Capture current Home, Projects, Work/Tasks, Knowledge, Models, Diagnostics and Settings at standard/compact sizes. Review the first useful action, primary/secondary hierarchy, repeated labels, long values, table overflow, error/loading/empty copy, keyboard focus and back navigation on each. Keep evidence for any retained dense expert view. |

The native workflow completion adds aggregate Home, exact request-to-trace actions in the full-page inspector, retained input/output/event readers, dedicated benchmark and archive results, readable diagnostic checks, and compact reader/measurement geometry. These are covered by source, native interaction and simulated-render evidence in the [operator guide](DESKTOP.md#interface-previews). They narrow the implementation gaps above; they do not close the real-installation, physical-model, cross-platform or user-data acceptance requirements. The dated [remaining-work snapshot](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/REMAINING_WORK_2026-12-02.md) retains its original revision and evidence boundaries.

### Platform, acceptance and release gaps

The [operator guide](DESKTOP.md) describes checked-in contracts and separates
historical defects from current acceptance. Use the exact candidate's build,
bridge and installed-runtime receipts; an older audit or another revision's
passing tests does not establish release readiness.

| Priority | Gap | Required closure |
| --- | --- | --- |
| P1 | **Full operator journeys are not accepted on every supported platform.** | Current exact-revision CI plus Windows, Linux and macOS journeys for project/installation choice, plans/tasks, edits/conflicts, Knowledge preview/apply, logs/traces, model management, transfers, service lifecycle, update recovery, offline/error/unknown outcomes and dirty drafts. Linux Xvfb debug-window evidence is not a substitute for release graphics or Windows/macOS UI behavior. |
| P1 | **Accessibility and responsive layout lack native acceptance.** | Keyboard-only flow, real screen-reader/AccessKit use, native file/folder dialogs, narrow/wide windows, light/dark/system appearance, DPI/font scaling, long paths and localization-length text. Headless widget trees cover only a subset. |
| P1 | **Cold-start, first-ready, large-list and long-run performance lack current receipts.** | On release builds for every platform, at least three offline and three online cold/warm starts, first-ready time, and at least 60 seconds of active/idle/minimized CPU/RSS. Include large project/task/history inventories and renderer, hardware, Hub and bridge-child details. Missing phases stay unverified. |
| P1 | **Physical model/runtime behavior is unverified.** | Verify supported GPU/CPU model availability, load/unload, fresh VRAM admission, cancellation during gaming/maintenance and driver recovery on real hardware. Synthetic fixtures do not establish model quality, capacity or memory behavior. |
| P1 | **Installed delivery and release gates remain open.** | Clean install, upgrade, interrupted/failed-update recovery, headless opt-out, launchers, ownership-safe uninstall, delivered binary/checksum/SBOM, Windows signing and macOS signing/notarization. Inspect current candidate CI; keep PR #10 draft until all required checks pass. |

### Stale plan items and features that are not absent

The active `task_pr10_ux_foundation.next_action` still says to restore Tasks,
Run history and Updates. Current source and [the operator guide](DESKTOP.md)
already expose those views, so this is stale plan wording that must be reconciled
against current source; do not rebuild them blindly. That next action also says
to link live search indexes and mark missing project folders. The capability
matrix documents an RAG index review with honest availability states and the
Projects view exposes project status; reconcile both plan bullets against the
actual chooser and live-project journey before treating either as absent. The
same guide documents inventory prefetch and cache invalidation, and current
Activity source includes direct task input/output actions. These facts do not
close performance, retention or visual-runtime acceptance above.

Current source labels the empty project scope “All projects” and the Home heading
“Workspace overview”. Aggregate Home now presents observed registered-project
and scheduler counts, recent retained HTTP records and exact project/request
links. Its primary history action clears prior request filters. Source, native
interaction tests and simulated renders establish this behavior; reconcile it
with real registered roots and retained history before closing installed-host
acceptance.

Home's four navigation shortcuts now expose localized AccessKit button names.
Task analytics and task-search labels, placeholder and helper text use the
selected locale while routing retains its canonical view identity. Regression
tests cover the rendered shortcut/search labels and route behavior; native
screen-reader and keyboard journeys remain open.

The December 4 local desktop checkpoint reduces duplicate section navigation,
keeps every advanced destination searchable, groups Home and Projects only by
explicit repository identity, keeps related roots on one Projects page, and
separates unavailable folders. Home shows skeleton loading only when a first
snapshot is expected. Projects also has an interaction regression proving the
bulk “Cleanup missing” control is accessible, produces the exact reviewed
action, and does not dispatch before confirmation. The candidate passed 643
desktop Rust tests (1 ignored), formatting and Clippy locally. These results establish source and headless UI
coverage only; native Windows interaction with real Hub data, screen readers,
GPU/model/Laya workflows, and other supported platforms remain unverified.
On the same local master candidate, all 48 changed Python test files from PRs
#24 and #26 passed: 1,064 passed, 4 platform/environment skips, with one
Starlette/httpx deprecation warning. The selected fixtures and wire tests did
not use the shared live Hub; this does not replace full CI or runtime acceptance.

No dashboard implementation filename was found by the scoped source/tools scan.
Names in cutover guards, package exclusion rules and revision-bound history are
intentional audit evidence, not proof of a surviving legacy UI. Conversely,
their absence from a filename search is not proof that all runtime routes or
release artifacts are clean; use the explicit closure evidence above.

### User-reported issues not freshly reproduced on this snapshot

- The 2026-12-01 screenshot showed a cramped Activity record overlay and did not
  show task input/output. Current source contains full-page record detail and
  direct trace-backed input/output actions. A fresh Windows screenshot and a
  record with actually retained content are still needed to verify the fix.
- The user reported that registered projects and their data were not visible.
  Current code has an All projects scope and project inventory; exact live data
  completeness and missing-folder signaling remain to be checked with the real
  registered-root set.
- The user measured history at 8.7 seconds. The isolated benchmark below uses
  six seeded tasks. Reproduce the user's workload and exercise external task
  changes before comparing latency or declaring cache invalidation verified.

#### Synthetic desktop-frame measurement

On candidate `b55efcad`, the ignored
`measure_synthetic_run_history_in_desktop_frames` benchmark rendered 100
fabricated task rows at a 1200×760 viewport. Five samples had a first-frame
median of 109,054 µs (107,437; 108,013; 109,054; 113,127; 124,216) and a
warm-frame median of 4,228 µs (3,276; 3,896; 4,228; 4,242; 4,666). This
isolates desktop rendering and its in-memory cache; it does not measure Hub/API
latency, persisted history, an installed build, or the user's 8.7-second
workload. It does not show that the reported delay is resolved.

A follow-up source change limits each task card's redaction pass to the fields
the card displays, instead of recursively sanitizing the complete task record
on every frame. The task-page endpoint also obtains its two global count values
with one aggregate query. Desktop task-page requests now skip repository and
global count queries because the UI does not display those values; other API
callers keep counts by default. Background inventory now schedules Run history
before Projects when a repository is selected; it falls through to Projects
when no repository is selected. This only changes warm-up order and has no
post-change frame or live history measurement, so these optimizations do not
establish that the user's 8.7-second delay is resolved.

Run history opens with 25 rows per page to bound its initial response and card
rendering work. The existing page-size control still offers 50, 100 and 250
rows. This does not establish that the reported 8.7-second delay is resolved.

Repository-scoped task pages now have an expression index on the checkpoint's
project identity, ordered by update time and task ID. Existing state databases
build it during schema initialization. Its first-build cost, storage/write
overhead, and effect on the reported history latency remain unmeasured.

#### Live run history benchmark

From the repository root, point `LOCAL_AI_HUB_ROOT` to a trusted install or
source checkout with `tools/desktop.py` and its configured Python environment.
Point `LOCAL_AI_DESKTOP_MEASURE_ROOT` to the checkout whose history you want to
measure. It can be a different checkout with non-empty run history.

```powershell
$env:LOCAL_AI_HUB_ROOT = 'C:\path\to\local-ai-hub-install-or-source-checkout'
$env:LOCAL_AI_DESKTOP_MEASURE_ROOT = 'C:\path\to\repository-with-run-history'
cargo test --manifest-path desktop/Cargo.toml measure_live_run_history_in_desktop_frames -- --ignored --nocapture
```

The test needs a configured live Hub and non-empty run history. It starts at
Projects with idle prefetch enabled, waits for Run history prefetch to start,
then navigates while that request is in flight. Its output gives the in-flight
prefetch-to-first-display time (from request launch), first display time from
navigation, cached display time (reopening in the same process without another
navigation request), background inventory request count and number of history
rows. It also reports the maximum rendered egui frame duration while waiting
for prefetch and first display, the test process's user-plus-kernel CPU-time
delta, and current/peak sampled RSS for that process over the same wait. CPU
and RSS are process-level sampled evidence: they do not represent system-wide
usage and are not already measured live values. Check that the row count is
non-zero and comparable across measurements; different history sizes can
change timing. Run
it several times under comparable host, Hub, repository and history conditions
before comparing timings. The 8.7-second figure is a historical user-reported
baseline. A separate live attempt on 2026-12-03 did not complete prefetch within
30 seconds. Commit `5396c871` now emits partial diagnostics when prefetch fails
or history rows are missing; these diagnostics are not a successful timing
measurement. An earlier attempt returned `internal server error` from
`/api/agent-state/tasks`. An older live frame run on `d83cb606` completed with
six rows at 785 ms on first display and 16 ms on cached reopen, but it did not
measure the revised in-flight prefetch path. The current prefetch timing and the
cause of the failed attempt remain **NOT VERIFIED**.

The inventory watcher compares modification time, size and file identity for
database and canonical task files. Unix uses device/inode; Windows uses the
volume serial number and file index read from an open file handle. If file
identity is unavailable, the watcher invalidates cached inventories rather
than trusting matching timestamps and sizes.

#### Synthetic desktop-frame measurement

On candidate `b55efcad`, the ignored `measure_synthetic_run_history_in_desktop_frames`
benchmark rendered 100 fabricated task rows. Five recorded samples had a
first-frame median of 109,054 µs (107,437; 108,013; 109,054; 113,127; 124,216)
and a warm-frame median of 4,228 µs (3,276; 3,896; 4,228; 4,242; 4,666).
This isolates desktop rendering and its in-memory cache; it does not measure
Hub/API latency, persisted history, an installed build, or the user's 8.7-second
workload. It is not evidence that the reported delay is resolved.

### Recommended order

1. Reconcile stale plan bullets against current code; finish the five-state
   dashboard/CLI/HTTP/MCP inventory and exact PR #11/#12 comparison.
2. Verify aggregate Home and registered-project selection with real Hub data;
   make missing folders/indexes obvious.
3. Remove unnecessary nested scrolling and complete compact/standard visual
   reviews across every section.
4. Verify retained task input/output and missing-capture messaging in Activity
   and Run history while preserving opt-in capture, redaction and confirmation.
5. Measure first/warm history reads and external-change invalidation; fix only
   measured stale/slow paths.
6. Prove one-time data-preserving offline migration, current dashboard removal,
   cross-platform accessibility/runtime and installed release acceptance.

## Remaining release acceptance

The current audit includes a real Linux debug-build window review under Xvfb:
visibility/focus, bridge readiness, F5 producing an HTTP status request and the
Hub remaining alive after the window exits. That run used software rendering.
Its minimize phase was blocked by unavailable window-manager/Xfconf/DBus
integration. It does not establish release performance, hardware rendering,
full graphical acceptance or current Windows/macOS results.

Before treating a candidate as a desktop production release, retain evidence
for these distinct requirements:

| Requirement | Acceptance evidence |
| --- | --- |
| Current candidate CI | Required main/desktop workflows pass for the exact revision. Earlier branch/PR runs and local totals do not substitute. |
| Native operator journeys | Each supported platform: project/installation selection, task/plan creation and binding, editing conflicts, Knowledge preview/apply, logs/traces, model management, transfers, lifecycle and update recovery. Include offline/error/unknown outcomes and dirty drafts. |
| Accessibility/layout | Keyboard-only use, real AccessKit screen readers, native file/folder dialogs, narrow/wide windows, light/dark/system appearance, DPI/font scaling, long paths and localization-length text. Headless accessibility trees supply only part of this evidence. |
| Runtime resources | Release binaries, at least three offline and three online cold/warm starts per platform, first-ready time and at least 60-second active/idle/minimized CPU/RSS samples. Record renderer, hardware, Hub state and bridge-child usage separately; missing phases remain unverified. |
| Real model behavior | Physical supported GPU/CPU execution, model load/unload/availability, fresh VRAM admission, gaming/maintenance cancellation and driver recovery. Synthetic capacity fixtures do not measure quality or actual memory usage. |
| Installed delivery | Clean install, supported upgrade, failed-update rollback, headless opt-out, native launchers and ownership-safe uninstall. Verify delivered binary, checksum, SBOM and required signing/notarization receipts. |
| Operational limits | Retention, disabled recording, unavailable dependencies and permission failures remain visible and bounded. Long-running follow and large paged inventories preserve scope/responsiveness without invented data. |

Unverified platform requirements stay explicit in the canonical audit. Neither
this matrix nor the presence of a button is a completion receipt.

## Local master consolidation checkpoint (2026-12-04)

Code checkpoint: checkout `desktop-master-polish` was clean on `master` at `3e3d83776ce472039702424d7ebfe6844eb8307c`, 80 commits ahead of its recorded `origin/master`. This is a local integration only; no remote refs, PRs, release or live Hub were changed.

- PR #9 (`72323812`), PR #20 (`d700a391`) and PR #23 (`db41cb69`) are merged upstream and are ancestors of local `master`.
- PR #10 (`feat/native-desktop-hub`) is closed without merge. Its archived snapshots remain divergent; the current master has newer native implementations of the touched views and observability modules. The historical workflow crosswalk below remains open, so this is not a claim that every old control has been reconciled individually.
- Current heads for open draft PR #24 (`395ecb21`), #25 (`8c2d6a20`) and #26 (`b2668fac`) are ancestors of local `master`. Their GitHub PRs remain open; local ancestry does not close or merge them remotely.
- On exact current PR heads, #24 CI remains in progress with three full integration jobs active; Native desktop and Documentation passed. #25 CI failed in its full integration suite on the PR merge ref, while Documentation and Native desktop passed. Its targeted `test_task_canonical_inputs.py` failure is fixed on local `master` (86 passed), but the full matrix has not been rerun on this candidate. #26 CI failed in three full integration jobs; Documentation, Native desktop, critical coverage and the other completed checks passed. The exact current master has not rerun those full Python suites.
- Of 84 local branches, only three old archived snapshots are not ancestors of `master`: `archived/codex/pr10-preserve-history-fde90376` (`fde90376`), `archived/codex/pr9-v4-completion` (`7cdbcf46`) and `archived/codex/preserve-original-history-20261201` (`7a12f2e9`). Their desktop changes were reviewed as superseded; merging those divergent snapshots wholesale would remove current desktop files. No `origin/*` ref is outside local `master`.

Candidate-local verification after the current merge: desktop Rust suite **646 passed, 1 ignored**; merge-specific Python cohort **455 passed, 3 skipped**; canonical task-input tests **86 passed**; Rust format, Clippy (`-D warnings`) and `git diff --check` passed. The ignored/live-Hub and opt-in benchmark cases were not run.

Follow-up on local master `3917f2f8`: **43 targeted Python tests passed** across representative failures from the older PR #26 full-integration run, including Whisper cleanup/limits, RAG centroid and routing behavior, semantic-only retrieval, SQLite degraded fallback and canonical task inputs. This bounded rerun does not replace the three failed full CI suites on PR #26's exact head or prove the complete Python matrix on current master.

Projects follow-up: the missing-folder summary now uses the same predicate as the project filter and missing-project section, so an explicit `status: missing` remains countable when `root_available` is omitted. Its accessible summary regression failed before the one-line fix; the full desktop suite passes **646 tests, 1 ignored** afterward.

Commit `c5b82298` removes repeated section destinations from the top quick-navigation row, keeps every route in the searchable `More views` menu, and lets clicking the active sidebar section return to its primary view. Regression checks cover duplicate destinations, the default-route click and all shell navigation tests. A real Windows GUI journey, live Hub/model/GPU/Laya behavior and the full Python integration suite on this candidate remain **NOT VERIFIED**.

### Projects phase labels follow-up (2026-12-04)

Commit `b932f512` localizes all 14 exact preprocessing phase IDs from `Preprocessor.PHASES` in English and Czech. Unknown future values remain visible, with underscores rendered as spaces. The regression test fails against the old raw label, then passes for every known phase in both locales and for the unknown-value fallback. The full desktop Rust suite on this code commit passes **646 tests, 1 ignored**; format, Clippy (`-D warnings`) and `git diff --check` pass. This remains headless/source verification, not a live inventory or Windows visual receipt.

Commit `1d7107f5` distinguishes explicit `queued` from missing or future status values. Unknown project state no longer appears as an invented queue entry; Projects renders the existing localized unknown-state badge. Regression test covers both unrecognized and absent status. Full Rust suite passes **646 tests, 1 ignored**.

At the 2026-12-04 source checkpoint, `python tools/check_desktop_cutover.py` had passed and the source-distribution guard and retired HTTP route regressions had passed **4 tests**. Package artifact inspection had not been run at that checkpoint.

### Package archive inspection (2026-12-07)

At source revision `369deef11a3e81da6aa13173a7e31b713c718bf8`, the configured setuptools backend (84.2.1) produced these local artifacts. The `build` frontend was absent, so its configured `build_sdist` and `build_wheel` backend methods were invoked directly:

| Artifact | Size | SHA-256 | Archive entries |
| --- | ---: | --- | ---: |
| `dist/local_ai_hub-8.2.1.tar.gz` | 8,885,627 bytes | `A70D2C90255B2DF94F037ACBC189BD46F11317EC657BDDC83B97241D7037F510` | 3,113 |
| `dist/local_ai_hub-8.2.1-py3-none-any.whl` | 3,135,469 bytes | `9EDE08FABF7C1FBA382EA4F05646698397D6CCA76703C4E0019F57E382C232C5` | 604 |

Both archives include `local_ai_hub/http_api_get.py`; neither archive entry list contains a path with `ui_static` or `dashboard`. This checks names only, not file contents. The sdist was installed successfully to a fresh temporary target with `pip 26.2.2`, Python 3.13, `--no-deps`, and `--no-build-isolation`: 1,197 installed files, metadata and console entry points present, and no `ui_static`/`dashboard` path. A supervised isolated runtime from that install returned `/health` 200, `/` 404, and `/favicon.ico` 404; its owner-verified process was stopped, and the port had no listener afterward. Startup used normal hardware detection, but no model inference, Laya, Ollama or shared Hub/MCP. The artifacts and install target are local and ignored. The package guard and other retired-route requests were not run; dependency resolution, migration and rollback acceptance remain open.

### Refreshed package and runtime checkpoint (2026-12-07)

At source revision `b9cbe042bfcbb99f4c68c5e5293357e7a0fd387a`, `setuptools.build_meta` 84.2.1 produced a 3,113-entry sdist (8,864,171 bytes, SHA-256 `287B8E812BD30427C5D50A8EBA3A6FEB7653EBE91712F2DABD9C12D6CAA6D430`) and a 604-entry wheel (3,136,590 bytes, SHA-256 `57A7A7CA9D16DA70213FEB5899CD7434DA2B470865C3EDD926ACE200F4B8B22F`). The build frontend was absent; the configured backend methods were invoked directly. Neither archive contains paths matching `ui_static`, `dashboard`, or `legacy_web`. The wheel was installed in an isolated Python 3.13 environment with runtime dependencies; `tools/wheel_smoke.py` passed its isolated HTTP and MCP stdio checks (five tools). The sdist was installed in a separate clean environment without dependency installation; metadata, version `8.2.1`, and console entry points were present. An isolated supervisor launched from the installed wheel returned `/health` 200 with `hub_online=true`; `/` and `/favicon.ico` returned 404. Ctrl+C ended the supervisor; the owned listener exited and port 56790 had no listener afterward. The follow-up test-only commit `dcf5a422` changes no Python source, package configuration, or packaging tools. Integration suites, dependency installation for the sdist, migrations, rollback, GUI, GPU, model inference, Laya, and shared Hub/MCP remain unverified.

### Refreshed local integration checkpoint (2026-12-04)

At the start of this refresh, the integration checkout was clean on `master` at `2b203e5c` (`docs(desktop): crosswalk legacy dashboard controls`). Commit `0c0b906b` (English/Czech localization) and PR #20 head `8abe0dc6` are ancestors of this master. The current GitHub default-master revision `01e34e7b` is also an ancestor. The local `origin/master` tracking ref is older (`5d6fc74c`), so the checkout reports **89 commits ahead** of that recorded ref; no fetch, push, or remote mutation was performed for this checkpoint.

All **84** local branches were checked against this master. Only three archived snapshots are divergent: `archived/codex/pr10-preserve-history-fde90376`, `archived/codex/pr9-v4-completion`, and `archived/codex/preserve-original-history-20261201`. Every local remote-tracking ref is an ancestor. PR #10 remains closed without upstream merge; its old native-dashboard snapshots are superseded by current views and are not merged wholesale.

The upstream PR disposition checked on 2026-12-04 is: #1, #4–9, and #11–23 are merged; #2, #3, and #10 are closed without merge; #24–26 remain open drafts. The current relevant PR disposition is:

| PR | Upstream state | Local master disposition | Current checks on exact PR head |
| --- | --- | --- | --- |
| #9, #20, #23 | Merged | Their relevant heads are present in local history; #20 head `8abe0dc6` is an ancestor. | Historical checks are not a current-master receipt. |
| #24 | Open draft | Head `395ecb21` is an ancestor of local master. | CI in progress; Native desktop and Documentation passed. |
| #25 | Open draft | Head `8c2d6a20` is an ancestor of local master. | CI failed; Native desktop and Documentation passed. |
| #26 | Open draft | Head `b2668fac` is an ancestor of local master. | CI failed; Native desktop and Documentation passed. |
| #10 | Closed, not merged | Legacy UI behavior was selectively superseded; divergent archive snapshots remain preserved. | Not applicable. |

Thus the open PR changes are integrated **locally**, but the PRs remain open upstream. The failed full integration suites for #25 and #26 have not been rerun as complete suites on the current local master; passing focused checks do not replace them. The 141 static dashboard IDs and 59 literal generated interaction IDs are mapped in the crosswalk, while exact behavior/data/result parity, live GUI journeys, physical GPU/model/Laya behavior, package contents, and cross-platform acceptance remain separately unverified.

On source revision `2b203e5c` (while only this documentation ledger was modified), the native desktop suite passed **646 tests, 1 ignored**. `cargo build`, `cargo fmt --check`, Clippy with `-D warnings`, `python tools/check_docs.py` (**123 maintained Markdown files, 0 errors**) and `git diff --check` all passed. The build used the existing `desktop/target` and produced `desktop/target/debug/local-ai-hub-desktop.exe`, isolated from the installed Hub. It was not launched because the shared live Hub remains explicitly fenced.

Follow-up commit `332111d6` reduces Home → Recent requests project identity to the final path component; the full observed root appears only after expanding Technical details. Duplicate basenames are allowed and the exact request identity remains in its existing trace action. Regression coverage includes Windows/POSIX separators, repeated names, absent roots and English/Czech copy. On this source revision, the desktop suite passed **648 tests, 1 ignored**, the focused Home tests passed **4**, Clippy (`-D warnings`), formatting and the native debug build passed. The current cutover source guard and distribution regressions also passed (**11 tests**); live Hub and GUI interaction remain unverified.

PR #11 (`566d697c`) and PR #12 (`33196c93`) are merged upstream and both exact heads are ancestors of local master. Their added source areas map to the current native views (`changes.rs`, `execution.rs`, `records.rs`, `summary.rs` and trace workspace), with focused tests for reviewed Git staging/preview invalidation and execution snapshot identity, stale task results, publication previews and receipt paging. This verifies current source destinations and regression presence, not the live operator journeys or every historical edge case.

New active branch follow-up: `codex/fix-capability-fixture-receipts` is at
`eb24563c`, parent `395ecb21`, in the separate `pr21-budget-lineage` worktree.
That clean commit changes five Python source/test files. Its owner asked that it
not be cherry-picked while exact-head PR #24 checks are running. Current CI run
`47339667268` is still in progress: Ubuntu 3.14 integration failed; Windows
3.11 and 3.14 integration remain in progress. The branch is therefore not yet
integrated into local master; preserve it and wait for its owner to publish the
next exact PR head and obtain fresh checks. No remote action was taken here.

Current-master Python regression cohort: all 69 Python test modules changed
between PR #24 base `5d6fc74c` and head `395ecb21` were run on local master
`c677aaa1` (the only intervening commit to Python source was none; the later
`1c2fad97` change is Rust UI-only). Result: **1,525 passed, 7 skipped, 4
failed**. The failures are the two minimal/compact cases in
`test_agent_response_noise.py`, the explicit-profile case in
`test_mcp_response_budget.py`, and `local_ai_status` in
`test_operation_contracts.py`; all fail with `max_response_tokens too small`.
They are within the scope of the pending capability-fixture branch. Do not
count the branch's reported focused result as a current-master pass; wait for
the exact PR head and fresh CI before integration.

Commit `1c2fad97` applies the same path-label rule to the Performance project
list: show the final path component and retain the full root in its hover
details. The targeted path-label test passed, then the full desktop suite passed
**649 tests, 1 ignored** on current master. `cargo fmt --check`, Clippy
(`-D warnings`) and the native debug build passed. This remains headless/render
verification; actual Windows hover behavior has not been exercised.

### Latest local branch and PR inventory (2026-12-04)

Snapshot: local `master` at `7438f3e8e1b2fa5fba68e12839f217286794f267`,
clean and **114 commits ahead** of the stale `origin/master`
`5d6fc74c044249b65537ae0afb37096899252b67`. No fetch, push, release, or
remote PR mutation was performed.

Of **57** local branches, **53** are ancestors of this master. The four
divergent refs are:

| Branch | Local disposition |
| --- | --- |
| `codex/fix-capability-fixture-receipts` | PR #24 head `484bf545`; three unique commits remain unintegrated: `eb24563c`, `98892ee5`, `484bf545`. The preprocessing project-label change from `da658116` is already present in `1c2fad97`; the personal-path fixture change from `08fa2c11` is covered by `7438f3e8`. Exact-head CI is still running. |
| `archived/codex/pr10-preserve-history-fde90376` | Preserved historical snapshot; desktop changes are superseded. |
| `archived/codex/pr9-v4-completion` | Preserved historical snapshot; not a current integration candidate. |
| `archived/codex/preserve-original-history-20261201` | Preserved original-history snapshot; not a current integration candidate. |

Seven of eight local remote-tracking refs are ancestors of `master`; the only
divergent remote ref is `origin/codex/adaptive-local-ai-hub`, the same PR #24
head. All other local branches and remote-tracking refs are represented in
master history.

| PR | Current upstream state | Exact head | Local master | Exact-head checks observed |
| --- | --- | --- | --- | --- |
| #20 | Merged | `8abe0dc6` | Integrated | Historical checks only. |
| #23 | Merged | `db41cb69` | Integrated | Historical checks only. |
| #24 | Open draft | `484bf545` | Not an ancestor. Its desktop label behavior is already present locally; three unique commits listed above remain. | CI `47426628146`: **29/30 jobs succeeded**, Windows/Python 3.14 full integration is active. Native desktop `47426627981` and Documentation `47426628077` passed. |
| #25 | Open draft | `8c2d6a20` | Integrated; its head is an ancestor. | CI `47244456776` failed in Windows/Python 3.11 and 3.14 full integration. Native desktop and Documentation passed. |
| #26 | Open draft | `b2668fac` | Integrated; its head is an ancestor. | CI `47319231683` failed in Windows/Python 3.11 and 3.14 and Ubuntu/Python 3.14 full integration. Native desktop and Documentation passed. |

The focused `project_display_name_uses_last_path_component` test passes on
`7438f3e8` (**1 passed**); Rust formatting and `git diff --check` pass. The
full desktop suite passed **662 tests, 1 ignored** on `a32502f9`, before the
fixture-only commit. PR #25 and #26 exact-head failures remain unverified on
the combined local master as full Python suites.

The shared Hub remains frozen. Installed Windows journeys, real project data,
physical GPU/model/Laya behavior and cross-platform native interaction remain
unverified; source and headless tests do not close those acceptance items.

### Capability task label localization follow-up (2026-12-04)

Commit `4d595486` adds English and Czech labels for all 17 known
execution-capability task IDs. Unknown future IDs use a localized generic
label; the exact source ID remains available in the hover detail. Follow-up
`f29fc085` applies the mapping to the second capability-card renderer. The
render regression failed on the old `Classify` label, then passed after the
change. The full desktop Rust suite passed **662 tests, 1 ignored**; Clippy
(`-D warnings`), formatting and `git diff --check` passed. Native GUI,
screen-reader and live manifest behavior were not exercised.

### Local master desktop checkpoint (2026-12-05)

Exact local candidate: `master` at `4c11104cc5f8eb7e967ba4af60eb18546996dc69`.
The working tree was clean. `master` was 87 commits ahead and 6 behind
`origin/master`; this checkpoint did not sync or integrate remote changes.

- `cargo test --manifest-path desktop/Cargo.toml --locked --offline -- --test-threads=2` — **666 passed, 1 ignored**.
- `cargo fmt --manifest-path desktop/Cargo.toml -- --check` — passed.
- `python tools/check_desktop_cutover.py` — passed.
- `cargo clippy --manifest-path desktop/Cargo.toml --locked --offline --all-targets -- -D warnings` — passed.
- `cargo build --manifest-path desktop/Cargo.toml --locked --offline` — passed.
- Local debug binary: `desktop/target/debug/local-ai-hub-desktop.exe`, 43,583,488 bytes, SHA-256 `D62D41CF879E2350DD83D18E4479063478B84CBBF1AA9F908F55082EBCACA9E0`.

The open-PR rows above are prior recorded CI observations, not a refreshed
upstream inventory for this candidate. No live Hub, user data, GPU/model/Laya,
installed-binary, native GUI or screen-reader journey was verified here. The
local desktop binary was built but not launched; isolated GUI launch awaits
action-time user confirmation.

## Current upstream and branch checkpoint (2026-12-06)

The source checkpoint inspected for this update is
`0ff5edf4c1827a54f5bf45f76d3738d39eb0bcc6`; local and remote `master` were
clean and matched there. GitHub had no open PRs. The desktop tray/install
checkpoint `436d8068` is in master. Commit `0b41211d` preserves native path
separators in Home previews and corrects the Czech entry-count label. Commit
`24c2163d` makes Linux autostart cleanup fail closed when `XDG_CONFIG_HOME` is
relative; `0ff5edf4` skips malformed macOS login items with non-string command
paths instead of raising during update or uninstall. `71b90a85` adds an
unrun regression for preserving such malformed plist entries.

Current remote refs `codex/adaptive-local-ai-hub`,
`codex/desktop-native-navigation-guidance`,
`codex/local-master-polish-integration`, `codex/pr9-v4-snapshot`, and
`codex/response-budget-output` have no commits ahead of master.
`codex/response-budget-profile-tests` is three commits ahead by ancestry, but its
three changed test files are byte-identical to master:
`tests/test_daemon_lifecycle_hardening.py`,
`tests/test_mcp_response_budget.py`, and
`tests/test_t12_llama_model_inventory.py`.

The local-only `codex/desktop-history-fed5-bench` branch has three commits; its
synthetic benchmark and recorded measurements are already in master. The
response-budget and dispatcher fixture branches also have no distinct touched
file content. `codex/master-bounded-deadline-coldstart` has source and test
content already present except for one test-only platform change: it patches
`popen_managed` unconditionally while the current client uses that launcher on
Windows and `subprocess.Popen` elsewhere. That hunk was not copied. Archived
snapshot branches remain preserved and are not merge candidates because their
trees discard substantial current implementation.

The response-budget projection fix is in commits `72ecef0c` and `5da637ee`:
normal profiles, explicit token caps and `extra_fields` no longer expose the
top-level accounting object; only an explicitly selected debug profile with
diagnostics enabled can expose it. Retry fields remain available for actual
truncation or rejection, and nested user data is left intact. Its regression
behavior remains unverified because tests were skipped as requested.
The Codex MCP process-count fix is source-backed in commits `032830a5`,
`aad2d80a`, and `05d97f4a`: setup selects the shared loopback Streamable HTTP
route only after a successful handshake; failed setup probes retain stdio.
If the listener later fails to bind, the supervisor logs the failure and keeps
running; it does not rewrite an already configured HTTP client to stdio.
Existing stdio-configured clients remain unaffected. The repo and packaged
config defaults are synchronized. Focused local tests passed: 69
supervisor/Windows setup tests
and 3 HTTP lifecycle/config tests; `05d97f4a` only mirrors the default config
file. The local release check still reports forbidden `.serena/` and `state/`
directories in this checkout, while those default files compare byte-for-byte.
No live Hub, install, or Codex session was touched, so process-count reduction
remains **NOT VERIFIED**.

An earlier 14-worktree inventory found four protected dirty worktrees outside
master: the adaptive checkout (plan JSON, `preprocess_cards.py`, and task
record), `completion-ci-fix` (`.pytest-tmp/`), `pr21-budget-lineage` (task
record), and `runtime-pr18-integration` (`.tmp-test-profile/`, `.tmp-test/`).
That inventory left them untouched; the latest status is recorded below.
No tests, builds, formatters or hosted CI were run for commits `0b41211d`,
`0ff5edf4` or `71b90a85` at the user's request. The Linux uninstall and
malformed macOS plist paths have not been exercised. Live Hub and runtime
acceptance, the
reported 8.7-second history workload, installed desktop, GPU/model/Laya,
packaging, signing, cross-platform tests, and exact-candidate CI remain
unverified.

## Latest continuation checkpoint (2026-12-06)

Immediately before this documentation update, clean local `master` and
`origin/master` both pointed to `581519eb60609d72b0c0492af27f0a2c56092888`;
`git ls-remote` confirmed that source baseline. GitHub PR search returned no
open PRs. Remote heads at that checkpoint
are `codex/adaptive-local-ai-hub` (`484bf545`),
`codex/desktop-native-navigation-guidance` (`8c2d6a20`),
`codex/local-master-polish-integration` (`26e02a07`),
`codex/pr9-v4-snapshot` (`07c626fa`), `codex/response-budget-output`
(`b2668fac`), `codex/response-budget-profile-tests` (`2fcf4568`), and
`master`.

Commit `581519eb` updates Codex plugin setup: when a fresh HTTP probe is
unavailable, setup preserves the exact existing setup-owned loopback HTTP
route only when its ownership marker and URL validate. Otherwise setup keeps
an invalid or unowned manifest untouched and returns failure; it does not
silently replace that manifest. Regression source was added; tests were not
run for this checkpoint.

Four non-master worktrees remain dirty and untouched: the adaptive checkout
has a plan edit, `src/local_ai_hub/preprocess_cards.py`, and an untracked task
record; `completion-ci-fix` has `.pytest-tmp/`; `pr21-budget-lineage` has an
untracked task record; `runtime-pr18-integration` has `.tmp-test-profile/`
and `.tmp-test/`. The synthetic history benchmark and its documented timing
remain in master, but neither establishes the live 8.7-second workload.
The release-source privacy scan's previous failure had personal path literals
in this report and the Home path-preview fixture. Both now use a non-personal
label/path; the check itself was not run.
Shared Hub/runtime, installed desktop, GPU/model/Laya, and platform acceptance
remain unverified. No tests, builds, formatter, or hosted CI ran for this
checkpoint, as requested.

## Master integration audit (2026-12-06)

Exact reviewed source: `f73cce872f1df8fd76a7248d22f09066590a82f7`. Local
`master`, `origin/master`, and remote `master` matched; worktree was clean.
GitHub had no open PRs. PRs #16–26 and #28 are merged, including PR #20
(`Restore dashboard coverage and polish native desktop workflows`). PR #27 is
closed without a merge; its three test-only files are byte-identical to
master, so it has no outstanding content to cherry-pick.

Remote `codex/*` branches have no unique content except
`codex/response-budget-profile-tests`, whose three-commit ancestry is ahead but
whose changed test files are byte-identical to master. The local repository
has 44 `codex/*` refs; 39 have no commits ahead. The five ancestry-ahead refs
were reviewed. Four contain only content already represented in master:
history benchmark code and measurements, response-budget coverage, and recovery
fixtures. The remaining `codex/master-bounded-deadline-coldstart` is a stale
tree 180 commits behind master; its only distinct relevant hunk unconditionally mocks
`popen_managed`, which is incorrect on POSIX. Master retains the platform-aware
mock; its Windows timeout test passed locally.

Local checks after the preceding source commits: the setup-route regression
passed **1 test** at `581519eb`; the new HTTP-disabled route regression from
`b431ec7` was not run. The release-source privacy guard passed **1 test** and
the Windows timeout ownership regression passed **1 test** on the current
source, as reported by the integration owner. Desktop `cargo fmt --check` and
`cargo check --tests --locked` passed at `581519eb`; test binaries were not
linked because `link.exe` is unavailable. Exact-head Documentation workflow
`47708527233` passed. CI workflow `47708527390` was cancelled with no jobs.

This checkpoint does not verify interactive native GUI journeys, live Hub/MCP,
the 8.7-second history workload, GPU/model/Laya behavior, or installed-product
acceptance; the shared runtime remains frozen.

## Master integration audit follow-up (2026-12-07)

At audit start, local `master` was `a1d503ce31b5f26607356a512bcdf5150341b5b9`, matching `origin/master` and the live remote. Since `af7ca3d`, master contains `9211bd9` (API coverage docs), `2726ee4` (candidate package smoke docs), `92fbe08` (history-only response-budget fixture merge), and `a1d503c` (consolidated branch checkpoint). The `92fbe08` tree exactly matches its first parent; its second parent is `2fcf4568`. The pre-existing working-tree API coverage files exactly matched `9211bd9` and are clean.

GitHub has no open PRs. PRs #16–26 and #28 are merged; #27 is closed without merge. Current remote `codex/*` branches, relative to master by ancestry (`ahead/behind`): `codex/adaptive-local-ai-hub` `484bf545` (0/206), `codex/local-master-polish-integration` `26e02a07` (0/61), `codex/pr9-v4-snapshot` `07c626fa` (0/1718), and `codex/response-budget-output` `b2668fac` (0/230). Remote refs `desktop-native-navigation-guidance` and `response-budget-profile-tests` were deleted; both former heads `8c2d6a20` and `2fcf4568` are ancestors of master. The `92fbe08` merge retains PR27's fixture history without changing the tree.

Local refs still ahead of master (head; ahead/behind): `archived/codex/pr10-preserve-history-fde90376` `fde90376` (48/1452), `archived/codex/pr9-v4-completion` `7cdbcf46` (27/1680), `archived/codex/preserve-original-history-20261201` `7a12f2e9` (75/921), `codex/desktop-history-fed5-bench` `bb2744e6` (3/563), and `codex/master-bounded-deadline-coldstart` `c430e5d0` (2/205). The `fix-capability-fixture-receipts`, `fix-pr27-dispatcher-thread`, and `response-budget-profile-tests` local refs now have no commits ahead; the relevant response-budget head is an ancestor through `92fbe08`. The history-benchmark branch's synthetic frame test and measurement are present in current source/docs. PR #10 is closed without merge, but its head `973d501e` is an ancestor of master; PR #12 and PR #20 are merged, and PR #20's head `8abe0dc` is also an ancestor. Separate archived commit `14d5e12` is not an ancestor of those heads. Path-level comparison found all 13 desktop files it changed still present; only three of its 217 paths are absent: retired `dashboard_updates.py` and its two tests. The replacement `desktop_updates.py` and its test are present in master. WIP snapshot `ae16ad0` changed 88 paths; it has no desktop-path omissions and only an absent obsolete `test_opencode_workspace.py`. These archived refs are hundreds to thousands of commits behind; do not merge them wholesale. This path-level audit does not claim per-hunk equivalence. All other local branch refs have zero commits ahead by ancestry.

At this checkpoint, `cargo fmt --manifest-path desktop/Cargo.toml -- --check`, `cargo check --tests --locked --manifest-path desktop/Cargo.toml`, and `git diff --check` pass. Local commit `48c7afabdb5cd19bc299d21793289665f156b4fb` adds Settings EN/CZ labels and scheduler-reservation status to the tray; the tray identifies reservation as scheduler state, not GPU usage. `tests/test_desktop_control.py` passes **431 tests**. The full isolated `tests/test_desktop_smoke.py` suite passes **34 tests**, covering startup failures, actual Projects adapter refresh observation, F5-triggered refresh receipts, minimizing, and foreground verification without the user's Hub or data. Rust test targets type-check, but the focused Settings test cannot link because Windows `link.exe` is absent. The package smoke recorded by `2726ee4` used source revision `9211bd9`, so it excludes these desktop changes. At audit time, the local commit remained unpublished while remote master `a1d503c` had CI run `47721506753` pending. A later read-only check observed remote master at `48c7afab`, the same source commit; its Documentation run `47723056705` passed and CI `47723056851` is pending. This turn performed no remote write; subsequent local documentation and Worktrees localization commits remain unpushed. Commit `63d18693` translates the Worktrees action buttons and confirmation title, preserving their operation keys. Targeted `rustfmt --check` and `cargo check --tests --locked` pass; the new assertion type-checks, but the Rust test binary remains unrun because Windows `link.exe` is absent. Interactive native GUI, shared Hub/MCP, GPU/model/Laya, and installed-product acceptance remain unverified.

## Live consolidation refresh (2026-12-07)

An earlier recheck found local and remote `master` at `c8deabc45c6a8a62b28112d1be34a407a7715fbe`; its CI `47724384340` was cancelled without jobs. A later external update advanced remote `master` to `178f4af6cb7d32e371668251dccccef26357dcd0`; local `master` is now `d000175778b811da7588a5c74379e3e69bc78569`, one documentation commit ahead. This turn performed no remote write. On exact remote HEAD, Documentation `47725783042` passed and CI `47725783044` is pending. GitHub reports no open PRs. Live `ls-remote` lists four `codex/*` refs beyond master: `codex/adaptive-local-ai-hub` (`484bf545`), `codex/local-master-polish-integration` (`26e02a07`), `codex/pr9-v4-snapshot` (`07c626fa`), and `codex/response-budget-output` (`b2668fac`); each head is an ancestor of current master. The two ancestry-unmerged commits on `codex/master-bounded-deadline-coldstart` are patch-equivalent to current master (`309e0964` and `c430e5d0`). On `codex/desktop-history-fed5-bench`, the synthetic history-frame test is text-identical in current source and its recorded timing values are present in this document, although its commits are not ancestry-merged. Archived preservation refs still contain unique, divergent snapshot patches; whole-commit reverse checks fail on removed binaries and changed later source. No whole-branch merge is justified by path presence alone; any remaining relevant hunks require targeted reconciliation.
The archived native-parity snapshot `14d5e12` changed 13 desktop paths and observability snapshot `607f7403` changed 11; all those paths exist in current master and each has subsequent master commits. This demonstrates later evolution, not per-hunk semantic equivalence. Snapshot `ae16ad0` changes no desktop paths. A read-only `python tools/surface_inventory.py --check` on this working tree reports 680 rows and matching coverage markdown, but `artifact_matches=false` for `docs/API_COVERAGE.json`; the current source tree has unrelated dirty files, so I left the generated artifact untouched pending owner reconciliation.

## Current checkpoint — 2026-12-07

The earlier WIP measurement below used local `master` at `c52b2650fee0636a0fe2c5fddaad08d48bc815f0` and had uncommitted work; that status is historical. The live rerun below used source and registered project at current `master` `b4d6ea50d2edd0d9efbfb661197e6ded6f19bb5a`. PR and CI state were not refreshed for this checkpoint.

On 2026-12-07, the ignored `measure_live_run_history_in_desktop_frames` probe ran on Windows against the live Local AI Hub 8.2.1 and the registered master project: 11 rows, 1,315 ms launch-to-prefetch, 1,238 ms first display, 3 ms cached display, 70.3247 ms maximum render frame while waiting, 296.875 ms test-process CPU time, 21,233,664-byte sampled peak RSS, one background inventory request, and zero first-navigation or warm-navigation requests. This used a working tree at master `c52b2650` with `desktop/src/inventory_prefetch.rs` blob `45427ffb732ae7d6ad9243e2491c42c9da2f78f0`; the tracked file at HEAD is `e79fd00ad70ab23a5be1e90f514d97c3882a414f`. Treat the result as WIP evidence, not a commit-bound receipt. It does not reproduce the reported 8.7-second workload or establish a controlled speedup.

## Live history benchmark rerun (2026-12-07)

Reran the ignored `measure_live_run_history_in_desktop_frames` probe three times on Windows against Local AI Hub 8.2.1 and the registered master project. Source and registered project were both at master `b4d6ea50d2edd0d9efbfb661197e6ded6f19bb5a`; each run returned 12 rows and issued one background inventory request with zero first-navigation or warm-navigation requests. Launch-to-prefetch times were 891, 838 and 3,542 ms; first-display times were 786, 738 and 3,447 ms; cached-display times were 5, 6 and 5 ms. Median launch-to-prefetch was 891 ms and median first display was 786 ms. Sampled peak RSS was 20,877,312–21,049,344 bytes, process CPU during prefetch/first display was 203.125–812.5 ms, and maximum render-frame duration was 87.9808–102.4412 ms.

These runs do not reproduce the user-reported 8.7-second workload. The third sample was materially slower than the first two, so this does not establish a controlled speedup or that the reported delay is resolved. The probe exercises egui frames and the live Hub through a test binary; it does not verify the installed desktop application or a real GUI navigation session.
