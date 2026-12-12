# Native desktop architecture and acceptance

[Documentation index](README.md) · [Test selection](TESTING.md) · [Historical desktop report](history/2026-12-01-desktop-parity.md)

This document defines current desktop boundaries, capability coverage and
release acceptance requirements. The [operator guide](DESKTOP.md) explains the
interface. The [current repository audit](audits/2026-12-01-public-master-audit.md)
records findings, repairs and verification evidence for PR #13. Historical
implementation notes and earlier test counts remain in Git history; they are
not evidence that the current candidate has passed a release gate.

## Candidate evidence (2026-12-11)

Candidate code is in `9e44624a` on the unpushed branch
`codex/hub-completion-1210-final`, with tree
`4069ad0f5edd7e1bed0e46052d0f39af421cc0ad`. Rust formatting drift was fixed
in 10 files. On this tree, Rust tests passed 767 (2 ignored), Clippy passed
with `-D warnings`, `cargo fmt --check` passed, and the desktop cutover
source/import guard passed. Release check, documentation (125 Markdown files,
0 errors), and surface inventory (681 rows, no drift) passed. The full Python
suite completed with 23,972 passed, 173 skipped, 63 subtests, 4 warnings, and
0 failures. That run began at `ee1389e1`; only documentation, the plan record,
and Rust formatting changed while it ran. Python source and test files stayed
identical. Earlier focused evidence includes desktop smoke 34/34,
desktop-control 437/437, install/release/source distribution 48/48, and
loopback HTTP/IPC 5 passed + 1 Linux-only skip. The installed desktop,
screen-reader interaction, tray behavior, and host integrations remain
unverified. See [current remaining work](REMAINING_WORK.md) for the remaining
release gates.

## Hosted CI evidence (2026-12-11)

Latest locally checked code candidate is `9e44624a`. GitHub PR #29 still
points to remote head
`dbe2620dde3eb7f43b79715f27e0464b47ceff89`, which is older than this local
candidate. Documentation run [48655173423](https://github.com/Harfusha/local-ai-hub/actions/runs/48655173423)
failed `surface_inventory.py --check` because coverage artifact and docs
differed (681 rows). CI run [48655173420](https://github.com/Harfusha/local-ai-hub/actions/runs/48655173420)
reported 23 Ubuntu and 24 Windows Python 3.14 full-suite failures; macOS
integration jobs were cancelled. On source candidate `f1c19922`, selected
regressions for batch FTS cleanup, three RAG cases, unavailable roots, the
maintenance lock, and compact JSON passed 7/7. On candidate tree
`4069ad0f`, `release_check.py`, `check_docs.py` (125 files, 0 errors), and
`surface_inventory.py --check` (681 rows, no drift) passed. GitHub reports no
workflow run for commit `9e44624a`; the branch remains unpushed, and no live or
release gate is closed.

## Project switcher and recovery feedback

The toolbar project switcher announces the active project, its full root and
the Ctrl/Cmd+L shortcut to assistive technology. The shortcut leaves focused
text entry alone. At compact widths, View Search moves to a separate toolbar
row so both controls stay available to pointer and keyboard users.

Settings marks the last effective telemetry mode reported by the Hub. The
visual state and AccessKit toggle state agree. An unknown mode leaves all
choices unselected. English and Czech recovery messages identify the next
available action for incomplete search results and stale or missing inventory.

## Architecture and ownership

The operator application is compiled Rust using eframe/egui 0.37, the Glow
renderer and AccessKit, with Rust 1.95 as its minimum toolchain. Its seven
primary sections are Home, Projects, Work, Knowledge, Models, Diagnostics and
Settings. [Cargo.toml](../desktop/Cargo.toml) and
[Cargo.lock](../desktop/Cargo.lock) define the dependency versions.

Models destinations are shown in four contiguous expandable workflows:
Model lifecycle, Hardware & benchmarking, Telemetry & routing, and Laya &
search. Keep each workflow's destinations together so its heading appears once;
this visual order does not change canonical destination labels.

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

The eframe process owns one native tray icon. When the tray runtime is available,
closing the window hides it and the explicit tray Exit action follows the normal
draft-preservation prompt. If tray startup fails, the window stays visible,
shows a persistent localized warning with a separate Exit desktop action, and
ordinary close cannot silently stop the process. Explicit exit still follows
the draft-preservation prompt. A per-user instance lock prevents a second
desktop process; a duplicate launch signals the existing process to show and
focus its window. Windows uses a named per-session event and Unix uses the
per-user lock file. Settings can register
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
localized status stays in the menu. The current desktop suite includes the
tray state and action tests. A Windows fixture started with `--tray` and
registered one icon with the Windows notification area. The main window stayed
hidden while the Hub returned HTTP 200 for `/api/desktop/resources`. A second
launch exited and revealed the original process's window with the same icon.
Opening the taskbar menu and testing login on each platform remain separate
acceptance checks.

After a successful install or update, an existing per-user login entry is
refreshed only when it can be verified as belonging to that installation. An
unrecognized or unsafe entry is left untouched.

Login entries now pass `--tray` on Windows, macOS and Linux, so automatic
startup keeps the main window hidden while the native tray runtime remains
available. If tray initialization fails during start-in-tray, the app reveals
and focuses its window and reports the failure persistently. Focused source
regressions cover close-to-tray, explicit exit with draft protection, startup
warning, and English/Czech banner and exit actions. The installed Windows tray
failure and
minimize/restore flow have not been revalidated. Settings and install refresh
accept only the exact prior Hub-owned command when upgrading an existing entry.
The focused Python test for refreshing an owned login entry passed.

Changing the desktop language updates tray labels and subsequent tray status
without restarting the application. If spawning the tray status worker fails,
the icon and its available actions remain usable, metrics show `N/A`, and the
failure is surfaced as a diagnostic; this source behavior does not establish
installed-runtime acceptance.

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
| Results and history | Activity distinguishes successful, failed, unknown and unreported outcomes. Selecting a record opens full-page details. Back returns to the same view. Task input and output appear as separate sections when present. A verified request ID searches for its stored trace even when the live trace identity was obscured. A unique match offers separate reviewed reads of the stored input and output. Batch dismissal applies only to explicit successes. Navigation restores filters, records and drafts without replaying writes. Exact task and trace links override unrelated inventory filters. |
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
| Request history | Requests and Active requests | Requests loads cursor pages of up to 250 rows. Search, action/status/time filters and sorting apply immediately to the loaded page; changing filters does not claim a server-wide search. **Reset filters** clears them and returns to the newest page; **Newest**, **Newer** and **Older** navigate retained pages. Active requests shows the current-process total and pages of up to 24, with its text filter limited to the loaded page. Active rows retain verified correlation IDs and measured age. HTTP status, operation outcome and unreported result are separate. Trace navigation uses the selected request and clears conflicting saved filters. A trace with a recorded exact request ID links to Service logs with that ID as the filter on the latest Hub log page. Historical matches by stored ID carry unverified correlation. |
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
| Models and routing | Models overview, Installed models, Loaded models and Ollama | Searchable 50-record card pages distinguish configured, installed, resident, routed and available models. Loaded models show the reported runtime and measured memory or context when available. An unavailable or stale residency probe remains **Unknown**; only a fresh empty inventory means **None loaded**. Partial observations retain confirmed rows and mark the coverage gap. Exact-model benchmark and detail actions preserve selection. Pull is opt-in. Deletion requires a fresh nonresident observation. The read-only routing view lists configured model roles, embedding/reranker backend and device, provider/fallback flags, cloud-vision settings and execution limits. Model/provider settings edits use the canonical operator allowlist in Settings. See [resident-state regression](../desktop/src/views/models_library_tests.rs#L164), [allowlisted model values](../desktop/src/records.rs#L651) and [Settings](../desktop/src/views/settings.rs#L1). |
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
| Transfers and maintenance | Export & restore and Maintenance | Primary archive actions remain above indexing details. Project export shows the selected root's indexing state, observed content counts and measured progress before review. A Windows development build completed an isolated ZIP export and kept the recent scoped index status visible beside the result link. Partial data remains explicitly exportable. Bounded ZIP transfer uses exact roots, native pickers and progress. Dedicated receipts preserve exact file/project identity, restored counts, incomplete imports, cleanup/recovery and unknown outcomes. Encrypted diagnostic export keeps its password out of generic results, requires reveal/copy and clears on navigation. Named DB optimization, expired-data purge, agent cleanup, trace purge, stats reset and build-cache cleanup review exact effects. |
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

## Overview comparison: behavior to preserve

| Workflow | HTTP dashboard | Native decision |
| --- | --- | --- |
| Cloud savings | Strict and modeled dollar amounts under a selected profile; input and output are priced separately. | Keep one range and selector on Overview. Show signed input/output subtotals and mark incomplete pricing unknown instead of guessing. Preserve the native drilldown. |
| Where the hub is busy | Overall workload, health, trends and slow/failing endpoint hotspots together. | Keep model, cloud balance and endpoint counts at the top. Do not equate residency, polling and actual model calls. Bring useful charts back into the same flow; the current shortcuts are not equivalent to charts. |
| Recent requests | Status and timing in a compact operational list. | Keep native exact trace links and accessible details, but use a compact table wherever rows share the same fields. Small-window and stale-data behavior remain separate checks. |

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

For the user-facing comparison, use [the last pre-cutover revision](https://github.com/Harfusha/local-ai-hub/blob/02e052d6aca917e2a85ffcb6a1074d3f43aea1d4/src/local_ai_hub/ui_static/dashboard.html)
as the baseline. Its HTML contains 82 buttons, 21 selects and 34 inputs; 124
of these controls have unique IDs. The inventory below also retains useful
older Knowledge mappings; their presence here does not mean they remained in
the last web version. Compare each workflow by the information it surfaces,
the actions required, and its behavior with real, missing and stale data.
Keep effective native solutions, restore useful web affordances, and record
source-only versus observed behavior separately.

| Web section | Native workflow | Current evidence |
| --- | --- | --- |
| Overview | Home, Performance & health, Hardware and Models | Native cards map reported counts, health, pricing-profile estimates, timing and cache evidence. Recent request rows and the Performance project list show the final project path component; exact roots remain in Technical details or on hover. The Windows window displayed aggregate project scope against an isolated live Hub. |
| Requests | Request history, Active requests, Request traces and Endpoint analytics | Native filters, cursor reads, exact request identities and structured event redaction have focused tests. Request lifecycle and recorded outcomes stay separate. |
| Tasks | Tasks, Run history, Work Center, Incidents, Memory and verification | Task forms and retained runs use exact project scope. The Windows window accepted keyboard input and marked the task draft unsaved. Trace payload reads retain their selected-field confirmation. |
| Coordination | Plans, Plan board, Semaphores, File leases, Session briefing and Worktrees | Native list navigation uses the observed Hub continuation cursor. Tests cover its passage through the desktop adapter, scope preservation and plan drafts. Mutating controls retain their explicit review. |
| Projects | Projects, Index inventory, Project settings and Knowledge | Native cards identify exact roots. The Windows window displayed four synthetic registrations, distinguished a missing folder, paged the Home inventory and opened the selected project. |
| Commands | Commands and Approved actions | Native actions use a typed catalog. Tests cover catalog states, explicit recovery and the unchanged operation confirmation. |
| Models & search | Models, Accelerators, Installed and Loaded models, Retrieval runtimes, Benchmarks, Evaluation and Vision Review | The native views distinguish reported settings, measured availability, estimates and model execution. Vision Review accepts a local image or a previously committed Browser Bridge capture. |
| Service health | Service logs, Runtime health, Recovery journal, Diagnostics and Repair priorities | Native views keep log source, pagination, reliability and diagnostic authority. Operational errors and missing evidence have distinct states. |
| Settings | Settings, Activity mode, Updates, Agent setup and Client integrations | Native scope and revision checks protect settings changes. Telemetry and activity changes use the explicit confirmation flows. |
| Transfers | Export & restore and Maintenance | Native dialogs and exact-root receipts cover archive selection, partial results and recovery. Windows archive behavior has targeted export and restore tests. |
| Activity | Activity, Agent events and full-page records | Native history and event views keep exact request links and distinguish retained evidence, failed operations and unknown outcomes. |

### What to take from each implementation

The desktop stays the app. A page is not better just because its controls exist
somewhere else. These are source-based decisions; the changed paths still need
their own visual checks in an actual window.

| Workflow | Keep from the HTTP dashboard | Keep from the desktop / resulting design |
| --- | --- | --- |
| Overview | Put throughput, latency, current work with model/wait time, and hotspots on one screen. Keep the two savings scenarios and price picker. | Keep current model residency and direct exact drilldowns. Use a short top row of metrics, two thin trend charts, and one workload table; scrolled detail does not replace the first-screen answer. |
| Requests | A compact table with useful columns, visible filters and one reset. Keep running, queued and history recognizably distinct. | Keep exact trace navigation, live state, and bounded fetching. Show work and history as named sections, not unrelated menu destinations. |
| Tasks | Use the global Agent OS list for scanning tasks when no project is selected. Keep the actions relevant to the row visible. | Keep exact project scope for edits, resumable drafts, and exact run linkage. Restore a read-only global overview; don't infer a write target from a display name. |
| Coordination | Put the plan, progress, blockers and next action together. | Keep the native plan board and explicit project/lease scope. Put leases and semaphores in a named secondary section instead of splitting the normal planning path. |
| Projects | Make per-project progress and phase scannable together, with registration and resume visible. | Keep exact roots, duplicate-name distinction, project chooser and missing-root recovery. Prioritize active/main projects and keep paths available without occupying every row. |
| Commands | Show running command, working directory, age and timeout together, with direct recent outcomes. | Keep the typed command catalog and honest unknown states. Don't resurrect an unrestricted console that was already removed before cutover. |
| Models & Search | Put resident/installed models, route use and benchmark summary together; compare like metrics in tables. | Keep separate backend/device evidence and exact model identity. Lead with the loaded models and last actual use; detailed runtimes and benchmarks drill down from there. |
| Service health | Put current health, trend, recent error groups and log filters in one flow. | Keep exact log source, paging, redacted support export, and distinction between current health and retained history. Don't make the user navigate away just to tell these apart. |
| Settings | Keep grouped settings and make restart-required state visible beside the changed setting. | Keep local drafts, known vs unavailable capabilities, and direct client integration help. Don't use a generic options menu for everyday controls. |
| Transfers | Offer a short import/export journey with live progress and a result that names the file. | Keep the native file chooser and recovery for partial results. Don't mix downloads, restore and dangerous maintenance actions in one unlabeled menu. |
| Activity | Keep source/time/outcome filters and shared columns visible; use a table on a wide window. | Keep cursor paging, exact request links and honest live/retained state. Stack rows on compact widths and reserve separate scrolling for truly long logs. |

### Current source crosswalk: Projects and Knowledge

The native Knowledge Browse check covers pending search and catalog reads, a transport error, an empty successful result and catalog recovery. The focused Windows Rust run passed 44 Knowledge tests, including compact-window controls and opening the exact revision of a search hit before loading the catalog. In a temporary repository, the desktop operator CLI also exercised search, catalog reload, read-only preview, confirmed save and rejection of an outdated revision. The isolated Windows renderer displayed the exact search hit and its editable form. See [Windows native rendering](#windows-native-rendering).

**Index inventory** is labeled as an inventory of workspace metadata and links to **Search project knowledge**. On aggregate scope, the link is disabled until a registered project is selected. AccessKit regressions verify disabled state without a selected root and exact-root preservation after opening Knowledge.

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
| `diagnosticsExportBtn`, `diagnosticsCopyPassword`, `loadLogs`, `copyLogsBtn` | Diagnostic report links directly to the encrypted support export in Transfers; the export reveals/copies the password only from its exact receipt. Service logs provides source selection, refresh, history, search and copy. | [Diagnostic report](../desktop/src/views/diagnostic_results.rs#L130), [log workspace](../desktop/src/log_workspace.rs#L1), [native fixture walkthrough](#windows-native-rendering), [Transfers](../desktop/src/views/transfers.rs#L1). **Present** in source, focused receipt/redaction checks and the isolated Windows log walkthrough. The walkthrough exercised the live log route; the OS clipboard and installed support archive flow remain **unverified**. |
| `cfgSave`, `cfgReload`, `cfgReset` | Settings reviews changed overrides against an observed revision. The form retains unsaved edits after a failed reload and shows the saved and active values separately. Reset has its own confirmation and requires a fresh read before another write. | [Settings drafts](../desktop/src/views/settings.rs#L1). Save, reload and reset exercised in the [isolated Windows installation](#windows-native-rendering). |
| `bundleImport`, `bundleFile`, `bundleTargetRoot` | Transfers uses native archive pickers or the ZIP path field, exact project scope and an explicit import review. | [Transfer workflows](../desktop/src/views/transfers.rs#L1). [Windows walkthrough](#windows-native-rendering) exported an indexed project and restored it into a second registered project using the path field. Native picker selection and cancellation still need installed verification. |
| `eventSeverity`, `eventSource` | Activity restores severity and source filters on retained events and preserves request/trace identity. | [Activity view](../desktop/src/views/activity.rs#L1), [event filtering](../desktop/src/activity_center.rs#L1). **Present** in source and filter regressions; current recorder data remains **unverified**. |
| `agentOsRefresh`, `agentOsCleanup`, `agentOsRepoSelect`, `agentOsRoot`, `agentOsSearch`, `agentOsTaskStatus`, `agentOsMemSearch`, `agentOsMemScope`, `agentOsMemKind`, `agentOsIncSearch`, `agentOsIncFilter`, `subtabEndpointStatsJump`, `trajRefreshBtn`, `trajSearch` | Task, Memory, Incident and Run history views keep repository scope, typed status/query filters and refresh/paging; cleanup is a reviewed Maintenance action; endpoint analytics has its own Requests destination. | [Tasks and memory controls](../desktop/src/views/tasks.rs#L2356), [Requests/analytics controls](../desktop/src/views/requests.rs#L1217), [Maintenance actions](../desktop/src/views.rs#L91). **Present** in source and focused contracts; native live records and full keyboard journeys remain **unverified**. |
| `coordBoardPlan`, `coordBoardRoot`, `coordBoardSearch`, `coordCompactBtn`, `coordRefreshBoardBtn`, `coordRefreshPlanProgressBtn`, `coordRefreshSemBtn` | The desktop bridge collects all bounded plan-board pages and rejects mismatched scope or incomplete cards; the board keeps repository/plan scope, task search, compact-card preference and refresh actions. Plan progress and Semaphores reload their scoped snapshots. | [Coordination UI](../desktop/src/views/coordination.rs#L1), [plan board rendering](../desktop/src/work_board.rs#L1), [bridge pagination tests](../tests/test_desktop_control.py#L338). **Present** in source and headless tests; installed filter combinations remain **unverified**. |
| `knowledgeDecision`, `knowledgeFinding`, `knowledgeImpactPath`, `knowledgeQuery`, `knowledgeRecordJson`, `knowledgeReviewNote`, `knowledgeRoot` | Knowledge keeps scoped query/impact fields and review inputs; record import/save and finding decisions bind to the observed revision and require preview/review. | [Knowledge workflows](../desktop/src/views/knowledge.rs#L1204), [revision-bound writes](../desktop/src/knowledge_workflow.rs#L288). **Present** in source and contract tests; installed data/write results remain **unverified**. |
| `epScopeActive`, `epScopeAll`, `epScopeUnused`, `epStatsProjectSelect`, `epStatsRefreshBtn`, `epStatsResetBtn`, `epStatsSortSelect`, `epStatsTypeSelect` | Endpoint analytics retains active/all/unused scope, repository scope, type and sort filters; reset requires confirmation and exact scope. | [Endpoint analytics](../desktop/src/views/requests.rs#L1217), [request reset and scope regressions](../desktop/src/views/requests_search_tests.rs#L190). **Present** in source and targeted tests; live counters and reset result remain **unverified**. |
| `cfgProfile`, `cfgFeatStatus`, `cfgFeatRepo`, `cfgFeatTasks`, `cfgFeatRag`, `cfgFeatCommands`, `cfgFeatCoord`, `cfgFeatArtifacts`, `cfgFeatAgentOs`, `cfgFeatSubagents`, `cfgIntel`, `cfgPreprocess`, `cfgSerena` | Settings exposes the hardware profile and feature switches as typed, revision-bound drafts. It submits reviewed allowlisted changes and displays the profile that the running Hub reports. | [Settings view](../desktop/src/views/settings.rs#L1). The hardware profile was saved and reloaded in the isolated Windows installation. The feature write contract has targeted test coverage. |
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
| `agentOsRecordIncBtn`, `newIncClass`, `newIncMsg`, `newIncCause`, `newIncFix` | Incidents capture classification, description, cause and verified fix through Knowledge preview/save; direct legacy incident writes are rejected. | [Knowledge incident editor](../desktop/src/views/knowledge.rs#L1417). **Present** in source and bridge tests; installed review/save remains **unverified**. |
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

Project indexing status now uses one projection across Projects, Home and archive readiness. Current active, waiting and paused states take precedence over retained errors; an explicit error or failed status takes precedence over a completed phase. An unrecognized explicit status remains unknown even when an older phase is complete. A healthy completed state hides retained errors. Home and Projects suppress old error details when the preprocessing component is stale or degraded, and label the status stale until refresh.

`records::tests::project_state_preserves_preprocessing_status_priority` now explicitly asserts that `project_current_detail` returns no error detail for a recovered `ready` project even when the response retains an older `last_error`.

| Priority | Gap | Current evidence and exact limitation | Closure evidence |
| --- | --- | --- | --- |
| P1 | **All-project Home is implemented; real-data acceptance remains.** With an online Hub and no draft, empty-scope Home now offers **View all requests**, registered-root counts, bounded project and retained HTTP previews, and exact drilldowns. It uses the existing global snapshot without additional rendering-triggered reads. | [Aggregate Home](../desktop/src/views/home_global.rs), [interaction and geometry tests](../desktop/src/views/home_global_tests.rs), and [native previews](DESKTOP.md#interface-previews). Headless checks cover filter reset, draft fencing, duplicate names, degraded sources and 800×500 controls. They do not establish the user's actual registrations or folder availability. | Cold launch with real registered projects and no selection. Reconcile displayed roots and recent requests against retained Hub data. Selecting a project must narrow relevant pages; returning to All projects must restore aggregate scope. Verify offline and stale recovery on an installed build. |
| P1 | **Registered-project workflow still needs installed-host acceptance.** Ctrl/Cmd+L and the toolbar open a registered-only list with a project-name filter. Folder entry and recent paths remain in explicit folder-open workflows; they are not choices in the registered-project selector. Missing roots remain visible in Projects. Windows development builds selected a same-name worktree from the live registry by keyboard and switched projects by mouse. In an isolated cold start with the Hub unavailable, the open selector populated its registry after reconnection, focused the filter and selected the exact same-name project by keyboard. A separate Hub confirmed that registration refreshes Projects automatically. | [Project chooser](../desktop/src/shell.rs), [project inventory](../desktop/src/views/projects.rs), [operator example](DESKTOP.md#find-your-work). | Repeat on the installed build after cold launch, with lost connectivity and when a draft blocks a scope change. Verify removal and registry refresh end to end. |
| P1 | **Bounded inner readers still need broader native scrolling acceptance.** Requests retain a real 180 px result reader. The Projects 280 px region is the secondary More → Indexing details menu; the previously cited 180 px task-output example was a test harness, not a production workspace. The retained trace reader now has bounded Unicode windows and compact text-space checks. | [Request results](../desktop/src/views/requests.rs), [indexing detail menu](../desktop/src/views/projects.rs), [retained reader](../desktop/src/trace_workspace.rs), [full-window content tests](../desktop/src/trace_content_tests.rs). Normal and simultaneous-error fixtures retain usable captured text at 800×600. | Review remaining nested regions by their actual purpose on supported native platforms. Exercise wheel/trackpad and keyboard use, narrow/wide layouts and long retained records; keep bounded inner scrolling where it helps continuous output or secondary details. |
| P1 | **Task payload visibility depends on recording and access.** Activity searches by the verified request ID. A single exact stored match offers one confirmation per field. Detailed telemetry enables access to retained content and records future requests. | A Windows development window opened the exact trace from Activity, displayed retained input after confirmation, preserved the filtered index on cancellation, reported an empty output and returned to the original Activity record. An isolated Hub verified all four capture combinations and rejected detail reads while capture was disabled. An optimized Windows candidate displayed the disabled telemetry state. The updated development window opened Activity's telemetry link with the loaded controls visible without scrolling. [Activity and trace walkthrough](DESKTOP.md#understand-a-task). | Repeat the workflow on the installed build. |
| P1 | **Run history joins prefetch and reuses the loaded page.** | The Windows frame benchmark with an isolated live Hub recorded first-display medians of 782–965 ms and cached-reopen medians of 9–12 ms across three fixture cohorts. The server observed one history page per sample. [Live benchmark](#live-run-history-benchmark) | Compare the installed build and development build on the same real history. Measure reload, external task changes, file replacement, offline recovery and larger pages. Record request counts and latency percentiles with more samples. |
| P1 | **Verify the dashboard-era update through the Windows service manager and signed distribution.** An isolated v8.2.0 installation with its original skills and plugins passed rollback and retry against a revision-pinned candidate. Exact LF and CRLF release files passed payload transaction checks. A same-path edit was refused before stopping the service. | [Interrupted Windows update and retry](#interrupted-windows-update-and-retry), [Update guide](DESKTOP.md#updates-and-transfers), [active plan](../.local-ai-hub/plans/plan_pr10_native_desktop.plan.json). | Verify the actual service-manager lifecycle and signed delivery. |
| P1 | **Historical behavior acceptance is incomplete.** All static dashboard control IDs and literal generated interaction IDs now map to current native surfaces with evidence states. A current PR #11/#12 file/symbol comparison is recorded in the refreshed consolidation checkpoint; their exact heads are ancestors of local master. The remaining crosswalk work is to verify each action's data source, result/empty/error/loading behavior and keyboard path against native, CLI, HTTP and MCP contracts. The dated history is revision-bound; its old test counts are not current receipts. | [Current control-level crosswalk](#current-source-crosswalk-projects-and-knowledge), [capability matrix](#capability-and-acceptance-matrix), [historical report](history/2026-12-01-desktop-parity.md), plan `task_pr10_ux_inventory`. | Exercise and trace each mapped flow against current source and candidate-bound tests/runtime receipts; mark behavior `present`, `partial`, `missing`, `intentionally retired` or `unverified`. Remove duplicate or obsolete code only after proving it is unused. |
| P1 | **Home/project data and missing-folder states need reconciliation.** A Windows development build displayed 71 registered projects against the live Hub and distinguished reported missing folders. Candidate `ae675681777c` showed a current error in Projects, then removed it automatically when the fixture reported Ready while retaining the old detail in the Hub response. Home and export readiness omitted the old detail. Confirmed project export produced a valid ZIP whose manifest contained only the selected fixture root. | [Project empty state](../desktop/src/views/projects.rs#L139), [operator guide](DESKTOP.md#find-your-work). | Reconcile the installed Home and Projects counts against current Hub records. Verify deleted or moved folders, indexed records and offline recovery without changing live registrations. |
| P2 | **Copy, hierarchy and page density still need a complete UX pass.** The current Windows renders cover the full-page model and plan inspectors, selected trace and task content, the project picker and the compact execution chooser. Verify the remaining navigation, layout and copy on the release candidate. | [Native Windows walkthroughs](#windows-native-rendering), [project status rendering](../desktop/src/views/projects.rs#L680), [shared status projection](../desktop/src/records.rs#L891). | Review Home, Projects, Work/Tasks, Knowledge, Models, Diagnostics and Settings at standard and compact sizes for primary actions, long values, table overflow, loading/error/empty states, keyboard focus and back navigation. Confirm current indexing errors and cleared historical errors across Projects, Home and archive readiness. |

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
measure the revised in-flight prefetch path. The cause of the failed attempt
remains undetermined.

On 2026-12-10, the Windows x64 test executable with SHA-256
`8a5e8d0e942a3ec1ecc9bebc4532c41b0b0bdba3935ee623c8dbdaf88a6176c2`
ran five fresh test processes per fixture against an isolated live Hub.
The history endpoints used the current source checkout and temporary
projects populated through normal task creation. Each test navigated while
the initial page fetch was in flight. All measurements below are in ms.

| Stored tasks | Rows in first page | First display median (range) | Cached reopen median (range) |
| --- | ---: | ---: | ---: |
| 6, Git checkout | 6 | 782 (661–1,056) | 9 (8–28) |
| 6, directory with project identity | 6 | 814 (736–865) | 9 (7–13) |
| 100, directory with project identity | 25 | 965 (800–1,145) | 12 (8–19) |

Each sample requested one history page and neither navigation issued another
history request. A direct desktop bridge call to the history page performed
one readiness check. The full frame test also prefetched Projects, which
accounted for the second readiness check in the Git cohort. An offline
history read returned `Hub is not reachable.` and left the isolated port
closed. The tests measure egui frames, the desktop bridge and an isolated Hub.
Installed rendering latency and the original 8.7-second workload await
comparable measurements.

The inventory watcher compares modification time, size and file identity for
database and canonical task files. Unix uses device/inode; Windows uses the
volume serial number and file index read from an open file handle. If file
identity is unavailable, the watcher invalidates cached inventories rather
than trusting matching timestamps and sizes.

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

### Windows staged installation

On 2026-12-10, the Windows x64 optimized candidate with source digest
`a49c71dab0c7a7f7118317391709321d2aae9055a5f91219eb0ba0ea341e61c0`
and binary SHA-256 `e9e2db2a24bf1cc7ee6060cf1e1089b2410a2921cc7efe7b40fb40f986a5d6cf`
was installed into an isolated versioned `bin/desktop/8.2.1` path and launched
through `hubctl desktop`. The installer verified the binary checksum. The
Python service in that fixture used the working-tree source, including the
then-untracked `preprocess_contract.py` module required at startup.

The installed window selected the intended registered root through the
keyboard filter, showed Ready while the backend still held an older indexing
error, and opened active telemetry controls from a metadata-only Activity
record. Export saved a valid ZIP containing only the selected project's
record and kept its index status visible. The staged HTTP service returned
404 for `/`, `/dashboard` and `/favicon.ico`. This covers those workflows on
a staged Windows install. Signed delivery and the rest of the matrix remain
open.

### Windows native rendering

On 2026-12-10, a temporary development build with a screenshot callback ran
against an isolated Windows Hub. The desktop input manifest SHA-256 was
`f076b690904d06a3f34a2b9b2b9eb9b83f8ae9fb760c0bfe3e93ee53e0a6d573`.
The development fixture executable SHA-256 was
`98dcd0987a48ae781c0de60a962304af538c0f1a323bbeb3b87593290c896bf7`.
The versioned installer and `hubctl desktop` launched the fixture, whose
screenshot callback captured the native renderer after each tested view
completed. The captures use 1200×760 and 800×600 logical window sizes at
125% Windows scaling.

The Projects view showed two same-name registrations. Its focused selector
showed the registered-project filter and optional folder entry. A project
with a retained older error appeared as Ready. The scoped Knowledge query
returned the exact project's declaration, and the editor showed that
revision without loading the catalog first. At compact size, the trace
Input view showed both captured previews side by side, with a Copy and a
Read full action in each heading. Event paging remained available on
Events. The refreshed Windows Rust run passed 59 trace, 44 Knowledge,
3 project-picker and 7 preprocessing tests. The fixture used scripted
navigation to capture rendered frames. Installed mouse and keyboard
acceptance on the final delivery remains a separate check.

A follow-up renderer build (SHA-256
`51a720d6a38b6d384d74853c322fd7f7d3f5aaee873cd80552121859dda1369d`)
showed a single **Refresh trace** action in the open trace at both window
sizes. Vision review remains available from the trace list in the same project.
The targeted tests covered the shortcut from the list and confirmed that
**F5** on an open trace reads its exact ID and cursor while preserving the
paused state. The trace and shell groups passed 60 and 27 tests, respectively.

A model workspace renderer build with executable SHA-256
`723016b78424a4ac94b30c117e2700347b44ef0e8cc4e47fcb2739896d8af86a`
and desktop source manifest SHA-256
`62a51ca89318846c355dc63c3c43d5285bea9011176c3b967fdf2f8eb2a195aa`
showed two installed models and one confirmed loaded model while a second
runtime's complete inventory was unavailable. The 800×600 logical window
showed the partial-observation warning, **Details** and **Benchmark…**
before scrolling. Model details showed the backend and reported memory.
The benchmark form carried the selected fixture model and exposed its
prompt and limits. Scripted navigation exercised these displays.

The Windows test run passed 52 model tests and 17 benchmark tests. A
real HTTP and desktop IPC test with fixture runtimes verified partial and
unavailable observations, omission of endpoint addresses and the existing
restriction on removal when residency is unavailable. GPU placement and
benchmark performance on physical models remain separate measurements.

A subsequent isolated Windows renderer build used executable SHA-256
`5612e9ec46260c37c4b4698cf3b92d8d92fa879a3def50e6d01aa70ce9478040`
and desktop source manifest SHA-256
`e1f5289ab8d8ea7f58e094f0d872959d3949810e55d1a3e9a0b721ee4bf81133`.
In the 800×600 logical window, model detail showed the exact name and
residency above **Benchmark…** and model measurements. A seeded plan task
showed its title and verification state above **Edit details in workspace**,
with its next step and acceptance criterion visible. Rust UI tests exercised
both controls and verified that they preserve the exact selected record.
The renderer used scripted navigation in a temporary installation.
The uninstrumented Windows target built successfully. Its Rust test target
passed 741 tests, with two manual run-history measurements ignored. The suite
also covered the accessible Activity cursor and the Czech Overview text for
the total and paginated list of active requests.

The focused Python run passed nine plan and desktop bridge tests. Its
isolated HTTP and desktop IPC round trip edited a plan card, bound it to
an execution task and rejected stale revisions and cross-project binding
between two same-named repositories.

A native Windows walkthrough used disposable repositories both named
`Shared`, with the same plan and card IDs in each repository. The board
loaded Alpha's card through the desktop bridge. Editing and confirming
the card changed its title in Alpha's plan, and a fresh Beta read kept its
original title. Selecting Alpha's saved execution contract and confirming
the exact binding displayed a successful result from the isolated Hub.
The walkthrough injected pointer and keyboard events into the test
application and used its actual renderer, HTTP service and desktop IPC.

The first walkthrough found that the compact picker truncated the path
before the distinguishing folder. The execution picker also clipped the
task list below its controls and displayed a saved contract as untitled.
The corrected Windows renderer showed both `Shared` options with their
distinct path suffixes at 800×600 logical pixels. It accepted a selection
from the dropdown, scrolled to the execution card with its recorded goal,
and completed the edit and link at that size. The Hub returned HTTP 200
for the exact plan, task, execution session and reviewed revision.
The renderer executable SHA-256 was
`3965f47cb2ba2502b2931919a51111677997423e3b9e356388fb3f4151596d90`.
The matching desktop source manifest SHA-256 was
`1acc49fba9ac400770903589f6fb25e7c03c5af60d22444298b05e6e6036842a`.
Its Rust test target passed 743 tests with two manual measurements ignored.

The next 800×600 walkthrough saved a card and opened the execution chooser
from the same editor. The Hub returned the saved card and a new file
revision. The link confirmation used that revision, and the Hub accepted
the binding without a plan detail read between the save and the bind.
A fresh read confirmed the edit in Alpha and the original title in Beta.
The renderer executable SHA-256 was
`3329e701ae58fc99e791c217f36ee503d786829a373e317e063be5d13c6375c0`
and its desktop source manifest SHA-256 was
`4dea968c8a69def3b0082795987463c28df29def96794a1c2c9d8d7935f70219`.
The focused Rust tests covered the persisted revision, a changed selection,
an incomplete or uncertain response, and text edited during a save.
The full Rust suite passed 744 tests with two manual measurements ignored.

The Service logs walkthrough used the actual HTTP and desktop IPC readers
with a test log file. The 800×600 window opened at the newest entries and
kept a matching two-line record visible after a simulated HTTP read failure.
An initial failure showed no entry count. The walkthrough also exercised
both paging directions, a stale cursor after truncating the fixture file,
recovery with **Latest**, an empty file and a source without a recorded file.
At 1200×760, **Follow** displayed a newly appended entry. A real diagnostics
run listed the failed inference check above the three passing checks.
The log renderer executable SHA-256 was
`3c318f1d2490cfa23ea5303a9aa274f0b897a35837fbff0262ad73fbec579211`
and its desktop source manifest SHA-256 was
`b77b8f172d117052052ab9047746b03fba6d353b087eb247be58c80aeaa9b9f1`.
That snapshot passed 745 Rust tests with two manual measurements ignored.
The targeted Python run passed 73 log and desktop bridge tests. The
POSIX FIFO test was skipped on Windows.
The first diagnostics run now shows **Running checks…** in the report
area until a result arrives. The final Rust test target covered both the
first run and a rerun with a previous report present. It passed 745 tests
with two manual measurements ignored. Its desktop source manifest SHA-256
was `bd35d3b062b1ee500293abc89f11bf0b6070b38e7768893e132d02d4906cc7f6`.

The Settings walkthrough used simulated egui input in an isolated
versioned Windows installation at 800×600 and 1200×760, through the actual
local HTTP server and desktop IPC. A failed configuration reload (HTTP 503)
kept the `cpu` draft and disabled the save button. A successful reload
restored the save action and the confirmation showed a single
`hardware.profile` change. The write returned HTTP 200 and a restart
requirement. The form and controls remained visible with saved `cpu`
and active `auto`. A separate read confirmed both values in the source
details. The Czech reset confirmation returned HTTP 200. It disabled
further writes until a refresh, which confirmed the override was removed.
The installed operator Hub continued running during the walkthrough.

The instrumented Settings renderer SHA-256 was
`40e91e81e700cf1774aec378debf088c2c8d36d0b16f752f3fd9ee7d1aab92a9`
and its source manifest SHA-256 was
`9f0621b8e39c629cd19dca4b7d85f9380037d4a495f1b36fc2ff5dbb64634e00`.
The separately built test target included formatting changes in the draft
modules. Its desktop source manifest SHA-256 was
`544869291817733ffa4595fb670b6ab89a10176577469e40a48e741a39b99375`.
It passed 746 Rust tests with two manual measurements ignored. The targeted
settings and bridge suite passed 182 Python tests.

The Updates walkthrough used the same Windows fixture input hooks. A
deterministic release-check fixture offered version `8.2.2` and the UI
showed the exact revision in its confirmation. A newer unconfirmed
installation report arrived during the review. The real update endpoint
rejected that submission with HTTP 409 before launching the installer.
After refresh, the workspace showed the last installation as unverified
and exposed the reported attempt directory and current check failure.
A separate temporary Git checkout used the actual Git status command.
The desktop showed `origin/main` with one commit ahead and two behind.

The Transfers walkthrough used the ZIP path field with a deterministically
indexed source file. The 819-byte archive contained both the file reference
and the deterministic index entry for `example.py`. The desktop import
receipt reported one restored file reference for a second registered root.
Read-only checks confirmed the file reference and deterministic entry under
both roots. The encrypted support export showed its password reveal control
in the receipt and required a password to read its encrypted entries.

The shared Updates and Transfers desktop source manifest SHA-256 was
`2214a2f2f368af818b9aa75aa6393960d15dc1a6eff8114c1408ba9977053b47`.
The instrumented renderer SHA-256 was
`2dbd1290ac83745458dd79f6c3eca94d52495f5abf272ef3a1f8fdce4bd4d5d0`.
The exact desktop test target passed 746 tests with two manual measurements
ignored. The targeted Python update and transfer suite passed 41 tests.
The release registry and prior installation report were fixtures. No release
was applied to the live installation.

The compact Home walkthrough showed one project summary and a separate
request and scheduler card at 800×500. **Browse projects** opened the registry
for the same Hub and showed its two registered projects. Knowledge showed
loading while the local operation catalog was pending. An injected catalog
failure showed the reload action. The retry opened **Browse** for the same
project at 1200×760. The instrumented renderer SHA-256 was
`f0626daf4ebcd707d233de30ff98a2254dda324d90d504a34c6338bfe4bf1f6a`.
The shared desktop source manifest SHA-256 was
`a7c88b249a763ca79b44ab295ec4552a09a75b903bc2c356fd3717f0d7f95866`.
The exact Rust target passed 748 tests with two manual measurements ignored.

### Offline migration from the dashboard era

The Windows fixture used the published `v8.2.1` source at
`43fa2b600ebc99769f2e0a1d0632b73157115481` to register a test project,
index a file and write an Agent OS history event using state version 11.
The fixture added the retired dashboard configuration keys to exercise
both the base configuration and runtime override. With the old app
stopped, the current offline migration removed those keys, preserved the
CPU profile and verified both original configuration backups.

The state migration advanced from v11 to v23. The file reference,
deterministic index entry and history event matched the original evidence.
The verified state backup retained version 11 and the original index rows.
A second invocation returned `current` for both migrations and retained
the checked configuration and database bytes. Starting the installed
current wheel with the migrated state returned HTTP 200 on `/ready`
and `/api/preprocess/projects` with the original project root, and HTTP
404 on `/dashboard`. The targeted config, state and update transaction
suite passed 60 tests. Three Windows symlink cases were skipped because
the required privilege was unavailable.

### Interrupted Windows update and retry

The managed updater previously refused the published `v8.2.0`
configuration because it migrated the operator TOML and then validated
against the adjacent defaults that still contained the dashboard keys.
The updater now migrates a private copy of those defaults before copying
the operator files. The regression test verifies that it can read a state
location inherited from old defaults with the install's three TOML files
unchanged. The focused installer and configuration suite passed 86 tests.

The Windows walkthrough used state and payload files from `v8.2.0` at
`e1c357231244e7984b24d5f722fa024361fa1306`. The current updater initially
refused a skill-file conflict without a recorded previous-release baseline.
The fixture then archived the original 12 skill files and 99 plugin files
before rerunning the transaction. Their bytes matched the source archive.
Eight skill files and 84 plugin files had changed at the same path in the
incoming snapshot.

The walkthrough used the production payload transaction, wheel install,
state migration and rollback with lifecycle hooks limited to the owned
fixture processes. It reused the pinned dependencies for offline
installation. The new Hub reported ready with state v23 before the
injected interruption. Rollback restored the original configuration
bytes, wheel and state v11. The previous Hub returned ready with the
original project and history event. The retry installed v8.2.1, retained
the index records and returned HTTP 404 on `/dashboard`. The versioned
desktop loaded the registry and opened the migrated project with a
keyboard selection in the instrumented window.

The candidate wheel SHA-256 was
`11a78527387a63d953adc6839cce216a8ab1d4d5833c64e9890a629b21a258c6`.
The matching source archive SHA-256 was
`9ec765e0e94ca97143ca02849955d4c2aeb64d7d52180558db237c1f874f3bc8`.
The walkthrough covered an interrupt handled by the updater. Forced
termination, Windows service-manager integration and signed release
delivery remain separate checks.

A follow-up started from a fresh `v8.2.0` installation with all 111 original
skill and plugin files still in place. The updater compared them against
[the bundled release hashes](../tools/legacy_release_assets.json) for the
exact release commit `a9680ee5eb13eb0c525d7281b146e3c6032b815e`. The migration
also carries the archived release hashes for 8.0.0, 8.1.0 and 8.2.1. It uses
those hashes only for verified source updates and installs with no recorded
asset baseline. All four original sets match `git -c core.autocrlf=true archive`
for the corresponding release commit. The companion LF sets use
`core.autocrlf=false` and `core.eol=lf` for the same commits. Both forms of each
release passed an isolated payload transaction with its 111 original files.
For the LF v8.2.0 fixture, an edited asset stopped the transaction before the
stop callback and an injected failure restored its original LF bytes. These
checks exercise the payload transaction directly.

A local same-path edit was refused before stopping v8.2.0. After the test
restored the original file, the candidate reached ready at state v23.
An injected interruption restored v8.2.0 at state v11, the original skill
bytes and the project and history. The retry preserved a custom skill at a
separate path and recorded 119 shipped asset hashes. The instrumented
installed desktop opened the migrated project via `Ctrl+L` and showed its
current project card. The focused Python suite passed 110 tests and skipped
three cases that require Windows symlink privileges.

The follow-up candidate used source manifest SHA-256
`28a32a25b36e5b5edb2b0d3f3fbb12d56840d276b68fa5482383747bc9c263e1`,
wheel SHA-256 `bea10b4815c0b933ede236978388b11b4a5c6d17a0a4096dae7916a7dbe528fb`,
and source archive SHA-256
`3526e737414282e1d62386866fff8abe4bd6b69b52dcc2cf8a88d6e38a0f786d`.

A subsequent desktop build opened the same migrated project from the
registered-project dropdown in an 800 × 600 logical window. The project card
showed `Files: 1` and the current waiting reason. The single **Index inventory**
navigation control opened the inventory and preserved the selected root. The
Hub returned HTTP 200 for both project and workspace inventory reads. The
accessible navigation regression checks that there is exactly one inventory
control. The full desktop suite passed 748 tests with two ignored. The
instrumented renderer used source manifest SHA-256
`8deba24beb952c68797098bf9662cc6161c1867bc96780ec36752135bc8001b8` and
binary SHA-256 `7149beb9dd31e7fcefacf10f1a787e83ab6bee1432f4bddc42a2caa7695ccbf6`.

In the next build, an empty index inventory rendered one empty-state message
and no filters or pagination at 800 × 600. **Search project knowledge** loaded
Knowledge for the exact same migrated root. An accessibility test covers the
empty controls and the page captions in English and Czech. The full desktop
suite passed 749 tests with two ignored. The inventory and notification-area
walkthroughs used the instrumented build with source manifest SHA-256
`d702591c3873734cef3a1e326958676712154d1e34485871e3f5bdbd276b6daf` and binary
SHA-256 `aa82e45fcf6886e7311ae10aeb8af1f06016f14f09bb495ac7b5fd05ecd5b2f3`.

### Windows package verification

The working-tree snapshot based on `d97a454f` used source manifest SHA-256
`2e8939f667d53dcdbeebb13fe4952734ca28cb5adcdf1e2c7054e87d90aaa3e7`.
The source archive SHA-256 was
`964e159109d99161ec22f9bf725956d2c37e4d3e7cea8fc9468579fcac3aec6a`.
The wheel built from that archive had SHA-256
`3290f4923dd40923e39fbbf10cb3ec2b1cfd5c84b6df1e13f706f4c4e210f509`.
The source cutover and package artifact guards passed. A fresh virtual
environment reused the pinned dependency files from the previous isolated
environment and installed the new wheel. `pip check` and the real MCP
status and planner-schema smoke passed from the installed wheel. The
distribution, installer, release and cutover checks passed 53 Python tests.

The optimized Windows desktop built from the same archive had SHA-256
`6e2567436daa2093c4f2c5003a335c2e962e26ce2d22f6c13bd2e1daeb6581d9`.
The versioned installer copied that exact executable. `hubctl desktop`
launched it and the wheel-backed HTTP server observed the project registry
and desktop-resource requests. `/health`, `/ready`, `/api/status`,
`/api/config` and `/api/preprocess/projects` returned HTTP 200.
`/`, `/dashboard`, `/dashboard/`, `/favicon.ico`,
`/ui_static/dashboard.html`, `/static/dashboard.js` and
`/assets/dashboard.js` returned JSON HTTP 404 responses.

In a separate instrumented render with the same 117 desktop sources and
installed wheel, the compact selector opened the first registered project
by mouse and the second by keyboard after filtering. **Project knowledge**
opened for the second root. **All projects** returned to an aggregate Home
showing the two registered test roots and zero worktrees. This verifies
Windows package startup and these project interactions. Signed release and
native OS dialog acceptance remain separate.

On 2026-12-10, the working-tree source snapshot
`cd12a465f924ad6e6ee2b0d22dc797fa4e808ece5e08a64d9b1763032bf7d583`
produced a source archive and a wheel built from that archive. The package
guard matched runtime, provider and desktop files to the copied source and
found no retired frontend payloads. The wheel SHA-256 was
`9e0b7d5d8ba85ed5ce360a8eedd44025705c9817b91c34a5e74a2dbf22504d42`.
It passed `pip check` and the real MCP health and planner-schema smoke in a
fresh environment using the release dependency constraints. The installed
module path confirmed that `preprocess_contract.py` came from the wheel.

The optimized Windows desktop candidate with source digest
`e154b61b57cd3de3fc71bc6dfeb1831c02303e6712ce13d967770c3b7b7b8b37`
used the same 117 desktop inputs as the source archive. A separate versioned
installation launched that binary through `hubctl desktop` and used the
wheel-backed Hub and source-archive launch tools. The native window showed
the connection online and both registered fixture projects. The wheel-backed
trace API returned the exact captured request, effective input and output.
The matching trace-details click in that installed window remains open.
Focused accessibility tests on the follow-up desktop source passed for
distinct original and effective inputs, missing originals, event previews,
and the exact field selected by each retained-content reader.

The current native trace toolbar also exposes **Service logs** when the
selected successful trace contains a usable exact request ID. Its focused
AccessKit regression verifies the ID filter, Hub log source, preserved
project scope and Back navigation to the same trace; redacted, clipped,
missing and explicitly non-exact IDs do not expose the shortcut. This is
widget-level regression evidence only. A visual native-window acceptance of
this new link and a live request-to-log read remain unverified.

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
