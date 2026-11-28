# Native desktop migration — evidence and parity register

Status (2026-11-28): **dashboard cutover is present; complete desktop parity and
cross-platform runtime verification remain open. Do not merge as a completed
replacement release.** This is the required feature/verification register;
status must track the authoritative repository plan and current receipts.
Current local evidence: Windows 20 Rust desktop tests, release build, portable
ZIP packaging, and cutover guard passed. The desktop CI bridge pytest selection
passed (227), desktop-control tests passed (40), test-environment isolation
passed (3), and the critical Python cohort passed (2,012 passed, 13 skipped,
16,941 deselected). Ubuntu 22.04 Linux tests (19), release build, and three
60-second Xvfb smoke runs passed. The Linux binary ZIP was packaged with host
Python 3.13; Jammy's Python 3.10 could not run the packager's `hashlib.file_digest`
call. These do not prove full UI parity or macOS/physical-hardware acceptance.
PR #12 remains Draft
and has no usable required-check results. No row below is accepted as fully
parity-verified solely from serialization or unit tests.

## Architecture (Rust revision)

The desktop is now compiled Rust, using eframe/egui 0.31.1 with the Glow
OpenGL renderer. No Tkinter, Qt, Electron, browser engine or local UI server.
The toolkit is MIT/Apache-2.0 licensed. The explicit 0.31.1 pin targets a
known App::update API, not a claim to be the newest release. Upgrade and
dependency license/security review remain release gates.

Build from a trusted Hub checkout with Rust stable and platform OpenGL
libraries: `cargo build --manifest-path desktop/Cargo.toml --release`.
Run `python tools/hubctl.py desktop`, or run `desktop/target/release/local-ai-hub-desktop` directly from the Hub root. Set LOCAL_AI_HUB_ROOT, LOCAL_AI_DESKTOP_PYTHON,
LOCAL_AI_CONFIG or choose the installation in the UI. Python is still
required by the existing Hub; it is not used for GUI rendering. The desktop
executes a fixed adapter script with JSON stdin/stdout and named operations.
No arbitrary route, shell or command broker is exposed. Each operation uses
a short-lived adapter process; it delegates to HubClient(auto_start=False)
or the existing lifecycle CLI. There is no resident Python GUI or bridge
while idle. No new network listener or secret storage is introduced.

One operation runs in a worker thread; the renderer is event-driven apart
from a 30-second focused-window health probe, which can be disabled. Views
load explicitly. The searchable response inspector virtualizes visible
rows, caps at 12,000 flattened fields and 8 MB adapter response, and exposes
individual detail/copy. Native schema-specific tables, record details and a Kanban with separate declared/verified progress are implemented, alongside bounded trace pages and revision-aware actions. Basic request duration chart, scoped paging and bounded SSE follow are implemented. Specialized charts, full history paging and action-specific presentations remain incomplete. The service
lifecycle and desktop lifecycle remain separate. Closing during operations
is blocked to avoid interrupting a mutation.

CI: .github/workflows/desktop.yml builds and runs Rust tests on Ubuntu 22.04, Windows and macOS, runs focused bridge/HTTP/packaging tests, and measures first window and 60 seconds of idle RSS/CPU under Linux Xvfb/software OpenGL with Hub absent. Linux baseline was pinned after a real CI artifact required GLIBC_2.43 and could not launch on the available older runtime. Native binaries
are CI artifacts, not signed installers. Cargo.lock now exists in this
checkout but is untracked. Windows dependency resolution, release build, and
portable package creation passed locally. Reproducible cross-platform
packaging, signed installers, runtime portability, GPU/driver behavior, and
resource consumption remain unmeasured.

## Page-level parity matrix

"Partial" means a real implementation exists but not all fields, actions or
error semantics are covered. No row has passed complete end-to-end parity
acceptance yet. The old page/control inventory below is retained as audit input,
not as a supported runtime or compatibility contract.

| Dashboard page / workflow | Desktop location | Current coverage | Acceptance verification still required |
|---|---|---|---|
| Overview: live workload, health, metrics, hotspots | Overview, Hardware | Partial: endpoint snapshots, recent request duration chart, health and project progress; no full workload drilldown | Compare cards, periods, health/warming/stale states and workload drilldowns |
| Requests: scheduler, active API, async jobs, work orders, history | Requests, Trace index | Partial native recent-request and trace tables, bounded trace event pages, endpoint analytics | Compare filtering/paging, cancellation, retry, trace links, job failures |
| Tasks: contracts, tasks, memory, incidents, run history, trace inspector, vision review, endpoint analytics | Tasks, Memory, Incidents | Partial scoped lists, create/get/complete/fail, repository fact record/delete, incident record, bounded trace event pages | Create/complete/fail tasks with receipt gate, memory and incident forms, trajectories, trace and vision review |
| Verified execution graph: obligations, dependencies, revisions and blockers | Work Center, Plan execution | Typed read-only summaries include a bounded preview of current verified receipt IDs with evidence type and parent obligation, plus expandable bounded details for current receipts; plan tasks retain title, description, work status and dependency edges, with bounded 64-task paging and revision identifiers. A changed or missing snapshot identity invalidates the in-flight page and asks the operator to refresh from page one. | Verify full hierarchy, receipt history, approval/invalidation states, critic findings, page navigation and changed-snapshot behavior in live UI |
| Coordination: plans, board, dependencies, locks, semaphore | Plans, Plan board, Semaphores, File leases, Worktrees | Partial native Kanban and verified progress, plan create/update and task edit/delete with expected revision, semaphore/lease/worktree actions and briefing | Scope isolation, revision conflict, board editing, semaphores, worktree release, lease owner checks |
| Projects & preprocessing | Projects | Partial status and project config reads, register/reindex/pause/resume/unregister and global controls | Register, configure, remove, pause, resume, progress and unavailable indexes |
| Commands | Commands, Worktrees | Partial shared status and scoped worktree reads/actions; no broker drilldown | Running/blocked command drilldown, approved broker actions, worktrees; never bypass policy |
| Models & search | Search workspaces, Hardware, Overview | Partial snapshots, model inventory, benchmark and telemetry report, two-route comparison | Model compare, runtime inventory, statistics, profiles, cache, agents, route/token/latency metrics, evals, benchmarks, Laya, embedding/rerank, optimization |
| Service health | Service health, Diagnostics, toolbar | Partial log tail/doctor + start/stop/restart, encrypted diagnostics export in Transfers | Counters, fingerprints, circuits, crash journal, process history, export/password, log search/copy, actual service lifecycle |
| Settings | Settings — activity mode, toolbar | Partial config read, activity mode, telemetry mode, selected feature flags and override reset | Typed full config forms, validation, redaction, persistence, reset/restart-required and partial failures |
| Managed updates | Settings → Updates | Managed release check and explicit install of a reviewed version/revision candidate | Verify current/stale candidates, check and installer failures, rollback, restart, migration backup/recovery, and managed/unmanaged eligibility |
| Transfers | Transfers | Partial bounded ZIP export/import and encrypted diagnostics export with returned password | Export/import ZIP, scope, password, integrity, failure and cancellation |
| Activity | Activity | Partial bounded event snapshot and focus-only SSE follow with cursor/deduplication | Cursor, filters, SSE, pause, stale/reconnect and detail modals |
| Global control menu | Toolbar / maintenance selector | Partial: mode, DB optimization, expired cache, stale agent cleanup, detailed telemetry toggle/purge, stats purge, global preprocessing | Detailed telemetry consent and purge, stats purge, preprocessing pause/resume, diagnostic results and failure states |
| Service unavailable | Toolbar | Explicit Start and unreachable state; no implicit autostart | Cold start, supervisor already warming, permission failure, timeout, restart failure, close during transition |
| Desktop and service independence | Window close | No stop on close; busy close blocked | Start/stop via CLI, externally stopped Hub, desktop relaunch, concurrent operations |
| Web UI cutover | HTTP server, packaging, CLI | Runtime disconnected in draft: old GET paths return JSON 404, UI mixin removed, package data excludes static assets, CLI launches desktop. HTML/TypeScript, frontend build and DOM-only tests deleted; no served fallback | Complete equivalent native regression coverage; verify clean package and API/MCP compatibility |

## CLI entrypoint inventory

The following commands were extracted from the current `tools/hubctl.py` argparse
registry. Subcommands/flags still need full contract inventory. All existing
commands are retained. The "candidate" column identifies the current desktop
surface or the required future surface, not a completed implementation.

| CLI command | Candidate desktop surface | Verification / status |
|---|---|---|
| `status` | Toolbar + Overview | Controller present; run focused tests and real CLI/API integration |
| `start` | Start Hub | Controller present; run focused tests and real CLI/API integration |
| `stop` | Stop Hub | Controller present; run focused tests and real CLI/API integration |
| `restart` | Restart Hub | Controller present; run focused tests and real CLI/API integration |
| `watch` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `desktop` | Native launcher | No HTTP URL; verify launch and missing binary error |
| `service-status` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `agent-state` | Scoped Tasks/Memory/Incidents reads only | Incomplete; classify subcommands/options and test parity or document exclusion |
| `cleanup` | Confirmed stale agent state cleanup only | Incomplete; classify subcommands/options and test parity or document exclusion |
| `clean` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `generate` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `tasks` | Scoped Tasks read only | Incomplete; classify subcommands/options and test parity or document exclusion |
| `plans` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `memory` | Scoped Memory read only | Incomplete; classify subcommands/options and test parity or document exclusion |
| `doctor` | Diagnostics | Controller present; run focused tests and real CLI/API integration |
| `logs` | Service health log tail | Controller present; run focused tests and real CLI/API integration |
| `pause` | Activity mode selector only; alias semantics not verified | Incomplete; classify subcommands/options and test parity or document exclusion |
| `resume` | Activity mode selector only; alias semantics not verified | Incomplete; classify subcommands/options and test parity or document exclusion |
| `mode` | Activity mode selector | Controller present; run focused tests and real CLI/API integration |
| `caveman-compress` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `compress-instructions` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `client` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |
| `knowledge` | Future typed operational form or documented CLI-only workflow | Incomplete; classify subcommands/options and test parity or document exclusion |

## Static dashboard control inventory

Extracted from literal button markup in `dashboard.html`. Each listed control
requires a native counterpart and a behavior/error regression test. Where the
page-level matrix lists partial coverage, only the named native operations
are present. Dynamic controls/templates and TypeScript modules must be
reconciled separately before declaring the inventory exhaustive.

| Existing control ID | Label | Verification |
|---|---|---|
| `detailedTelemetryToggle` | Detailed telemetry: Off | Reconcile native control; test handler, cancellation/confirmation and error |
| `purgeDebugTracesBtn` | Purge detailed traces | Reconcile native control; test handler, cancellation/confirmation and error |
| `optDbBtn` | Optimize databases | Reconcile native control; test handler, cancellation/confirmation and error |
| `doctorBtn` | Run diagnostics | Reconcile native control; test handler, cancellation/confirmation and error |
| `pauseEvents` | Pause live events | Reconcile native control; test handler, cancellation/confirmation and error |
| `activityModeActive` | Active | Reconcile native control; test handler, cancellation/confirmation and error |
| `activityModeGaming` | Gaming | Reconcile native control; test handler, cancellation/confirmation and error |
| `activityModeMaintenance` | Maintenance | Reconcile native control; test handler, cancellation/confirmation and error |
| `activityModePreprocessing` | Preprocessing | Reconcile native control; test handler, cancellation/confirmation and error |
| `prepToggle` | Pause preprocessing | Reconcile native control; test handler, cancellation/confirmation and error |
| `purgeCacheBtn` | Purge expired cache | Reconcile native control; test handler, cancellation/confirmation and error |
| `purgeStatsBtn` | Purge all statistics | Reconcile native control; test handler, cancellation/confirmation and error |
| `overviewHealthAction` | Open details | Reconcile native control; test handler, cancellation/confirmation and error |
| `requestHistoryReset` | Reset | Reconcile native control; test handler, cancellation/confirmation and error |
| `agentOsRefresh` | ↻ Refresh | Reconcile native control; test handler, cancellation/confirmation and error |
| `agentOsCleanup` | 🧹 Cleanup stale state | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabTasks` | Tasks &amp; Contracts | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabMemory` | Memory &amp; Facts | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabIncidents` | Incidents &amp; lessons | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabTrajectories` | Run history | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabEndpointStatsJump` | 📊 Endpoint &amp; MCP Analytics ↓ | Reconcile native control; test handler, cancellation/confirmation and error |
| `agentOsCreateTaskBtn` | + Create Task | Reconcile native control; test handler, cancellation/confirmation and error |
| `agentOsTasksMore` | Load next tasks | Reconcile native control; test handler, cancellation/confirmation and error |
| `agentOsRecordMemBtn` | + Record Memory | Reconcile native control; test handler, cancellation/confirmation and error |
| `agentOsRecordIncBtn` | + Record incident | Reconcile native control; test handler, cancellation/confirmation and error |
| `trajRefreshBtn` | ↻ Refresh Run History | Reconcile native control; test handler, cancellation/confirmation and error |
| `visionReviewOpen` | Frontend vision review | Reconcile native control; test handler, cancellation/confirmation and error |
| `traceRefresh` | Refresh | Reconcile native control; test handler, cancellation/confirmation and error |
| `epStatsRefreshBtn` | ↻ Obnovit | Reconcile native control; test handler, cancellation/confirmation and error |
| `epStatsResetBtn` | Resetovat | Reconcile native control; test handler, cancellation/confirmation and error |
| `epScopeActive` | Aktivní (0) | Reconcile native control; test handler, cancellation/confirmation and error |
| `epScopeAll` | Všechny (0) | Reconcile native control; test handler, cancellation/confirmation and error |
| `epScopeUnused` | Nepoužité (0) | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabCoordBoard` | Project Board (Kanban) | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabCoordSemaphores` | Resource Semaphores | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabCoordPlanProgress` | Plan Progress | Reconcile native control; test handler, cancellation/confirmation and error |
| `subtabCoordBriefing` | Session Briefing | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordNewPlanBtn` | + New Plan | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordEditPlanBtn` | Edit Plan | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordNewCardBtn` | + Add Task | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordRefreshBoardBtn` | ↻ Refresh Board | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordCompactBtn` | ▤ Compact (On) | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordAcquireSemBtn` | + Acquire Semaphore | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordRefreshSemBtn` | ↻ Refresh | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordRefreshPlanProgressBtn` | ↻ Refresh | Reconcile native control; test handler, cancellation/confirmation and error |
| `coordGenerateBriefingBtn` | ⚡ Generate Session Briefing | Reconcile native control; test handler, cancellation/confirmation and error |
| `prepAllToggle` | Pause all projects | Reconcile native control; test handler, cancellation/confirmation and error |
| `regProjectBtn` | + Register | Reconcile native control; test handler, cancellation/confirmation and error |
| `cleanMissingBtn` | 🧹 Clean missing | Reconcile native control; test handler, cancellation/confirmation and error |
| `refreshWorktreesBtn` | ↻ Refresh Worktrees | Reconcile native control; test handler, cancellation/confirmation and error |
| `pruneWorktreesBtn` | 🧹 Prune Stale Worktrees | Reconcile native control; test handler, cancellation/confirmation and error |
| `residentInventoryRefresh` | Refresh resident inventory | Reconcile native control; test handler, cancellation/confirmation and error |
| `diagramVisionReviewOpen` | Review raster with vision | Reconcile native control; test handler, cancellation/confirmation and error |
| `ragWorkspaceReviewBtn` | Review indexes | Reconcile native control; test handler, cancellation/confirmation and error |
| `arenaRunBtn` | Run comparison | Reconcile native control; test handler, cancellation/confirmation and error |
| `reliabilityAction` | Open request history | Reconcile native control; test handler, cancellation/confirmation and error |
| `diagnosticsExportBtn` | Download full support ZIP | Reconcile native control; test handler, cancellation/confirmation and error |
| `diagnosticsCopyPassword` | Copy password | Reconcile native control; test handler, cancellation/confirmation and error |
| `diagnosticsClosePassword` | Close | Reconcile native control; test handler, cancellation/confirmation and error |
| `loadLogs` | Refresh | Reconcile native control; test handler, cancellation/confirmation and error |
| `copyLogsBtn` | Copy | Reconcile native control; test handler, cancellation/confirmation and error |
| `cfgSave` | Save overrides (restart required) | Reconcile native control; test handler, cancellation/confirmation and error |
| `cfgReload` | Reload view | Reconcile native control; test handler, cancellation/confirmation and error |
| `cfgReset` | Reset dashboard overrides | Reconcile native control; test handler, cancellation/confirmation and error |
| `bundleImport` | Import selected ZIP | Reconcile native control; test handler, cancellation/confirmation and error |
| `modalClose` | Close | Reconcile native control; test handler, cancellation/confirmation and error |
| `visionReviewClose` | Close | Reconcile native control; test handler, cancellation/confirmation and error |
| `visionCaptureCurrentTab` | Capture current tab | Reconcile native control; test handler, cancellation/confirmation and error |
| `visionReviewSubmit` | Run vision review | Reconcile native control; test handler, cancellation/confirmation and error |
| `taskCriteriaRefresh` | Refresh status | Reconcile native control; test handler, cancellation/confirmation and error |
| `trajEventPager` | ${trajectoryPageError?'Retry page':'Load next events'} | Reconcile native control; test handler, cancellation/confirmation and error |
| `confirmDeleteProjectBtn` | Confirm Unregister / Purge | Reconcile native control; test handler, cancellation/confirmation and error |
| `confirmCleanMissingBtn` | 🧹 Prune Missing Projects | Reconcile native control; test handler, cancellation/confirmation and error |
| `confirmConfigReset` | Reset overrides | Reconcile native control; test handler, cancellation/confirmation and error |
| `confirmControlAction` | ${esc(details.title)} | Reconcile native control; test handler, cancellation/confirmation and error |
| `workReset` | Reset | Reconcile native control; test handler, cancellation/confirmation and error |
| `traceTableReset` | Reset | Reconcile native control; test handler, cancellation/confirmation and error |

Inline handler names found in HTML (including generated templates):
`$`, `checkTaskCompletionGate`, `completeTaskAction`, `confirmCleanMissing`, `confirmDeleteProject`, `copyText`, `deleteMemoryAction`, `deletePlanTask`, `deleteProjectDialog`, `editPlanTask`, `executeCleanupAction`, `exportBundle`, `openDoctorModal`, `openTaskById`, `openTrace`, `pollStatus`, `projectAction`, `quickAcquireSem`, `releaseLeaseAction`, `releaseSemaphore`, `requestFrontendVisionRepair`, `setEpTableSort`, `setPreprocessing`, `showFailTaskInput`, `submitFailTask`, `toggleCardCompact`, `transitionTaskAction`.

## Literal API references in dashboard HTML

The desktop consumes only fixed/named operations in `VIEWS`,
`MAINTENANCE`, `dispatch` and `transfer` in `tools/desktop.py`; other API routes must be inventoried
with their schemas, auth, scope, payload, responses, binary/SSE contracts and
callers. Preserve the backend routes unless proven presentation-only.
This list is lexical, not a complete route registry.

- `/api/admin/mode`
- `/api/agent-state/`
- `/api/agent-state/cleanup`
- `/api/agent-state/events`
- `/api/agent-state/incidents`
- `/api/agent-state/memory`
- `/api/agent-state/tasks`
- `/api/agent-state/verification`
- `/api/bundle/export`
- `/api/bundle/import`
- `/api/command`
- `/api/config`
- `/api/config/update`
- `/api/coord/plan_board_view`
- `/api/coord/plan_create`
- `/api/coord/plan_get`
- `/api/coord/plan_list`
- `/api/coord/plan_task_delete`
- `/api/coord/plan_task_edit`
- `/api/coord/plan_update`
- `/api/coord/semaphore_acquire`
- `/api/coord/semaphore_release`
- `/api/coord/semaphore_status`
- `/api/coord/session_briefing`
- `/api/coord/worktree_prune`
- `/api/coord/worktree_release`
- `/api/coord/worktrees`
- `/api/debug-traces`
- `/api/debug-traces/`
- `/api/debug-traces/purge`
- `/api/delegate`
- `/api/diagnostics/export`
- `/api/doctor`
- `/api/hardware/system`
- `/api/leases`
- `/api/leases/release`
- `/api/live`
- `/api/live/status`
- `/api/logs/tail`
- `/api/maintenance/optimize_db`
- `/api/maintenance/purge_cache`
- `/api/mode`
- `/api/preprocess`
- `/api/preprocess/status`
- `/api/project/config`
- `/api/rag/workspaces`
- `/api/telemetry/endpoint-stats`
- `/api/telemetry/endpoint-stats/reset`
- `/api/vision/review`

## Verification

Added `desktop/src/main.rs` unit tests for bounded rows, paths and named IPC
requests, and `tests/test_desktop_control.py`: offline reads, explicit repository
scope and encoding, start/stop/restart delegation, idempotent start,
allowlist rejection, argv/no-shell transport, API failure and maintenance
confirmation at the response boundary. On the current local revision, 19 Rust
desktop tests, `cargo build --release`, portable ZIP packaging, and
`tools/check_desktop_cutover.py` passed on Windows. The full critical Python
cohort passed (2,012 passed, 13 skipped). No current-head Linux/macOS CI
receipt or real desktop launch acceptance exists. PR #12 remains Draft; its
checks page exposes no usable results, and `gh auth status` reports no login.

Required commands, from the actual checkout, per AGENTS.md:

```sh
cargo test --manifest-path desktop/Cargo.toml
cargo build --manifest-path desktop/Cargo.toml --release
python -m pytest tests/test_desktop_control.py -q
python -m pytest tests/test_test_environment_isolation.py -q
python -m compileall -q src tools tests
python tools/release_check.py
python tools/selftest.py
```

Then run targeted lifecycle, HTTP/MCP and desktop end-to-end tests after
identifying the existing test modules. No full unbounded pytest run.

Linux Xvfb measurement: Ubuntu 22.04 userland, LinuxKit 6.12.76, x86_64,
glibc 2.35, Rust 1.100, eframe 0.31.1, Python 3.10; Hub absent, software
OpenGL, desktop process only. Three independent 60-second runs measured first
window at 0.213/0.106/0.209 s, mean RSS at 105.5/93.0/96.7 MiB, peak RSS at
105.5/103.8/96.7 MiB, and one-core CPU at 0/0.017/0%. Cache state was not
controlled; these are not controlled cold/warm results, real-display/GPU data,
or first-ready/service measurements. Windows, macOS, and Hub-running samples
remain open. Repeat those on target hardware and measure service and desktop
independently. No threshold claimed.

## Remaining acceptance gates

- Full parity against HTML, dashboard TypeScript and Python/HTTP routes and CLI
  registries, including dynamically rendered controls.
- Complete native typed screens, remaining forms, action-specific errors, paging, searches, charts,
  cancellation, config and transfer handling, packaging/launchers.
- Verify authentication and scope with real configured clients, API/MCP
  compatibility, offline/online lifecycle, accessibility, and resource usage.
- Keep the retired HTML dashboard and frontend runtime absent. Implement required user-facing capabilities in the native desktop client; the old browser UI is not a compatibility target. Preserve the supported HTTP API and MCP contracts.

## Current cutover blockers

- Legacy dashboard sources and frontend build references were physically deleted; DOM-only tests were retired and mixed tests migrated to preserve backend assertions. Native behavior coverage is not yet equivalent to the historical browser suite; this is an open feature-parity gate, not permission to restore browser behavior.
- Managed update controls now support checking and explicit installation of a reviewed version/revision candidate. Detailed vision review, complete settings/editor flows, full stream/history parity, and advanced command/agent controls remain incomplete. Windows and Linux portable ZIP checks passed locally; signed installers and macOS package acceptance remain open. Existing backend endpoints remain intact; do not weaken auth or remove backend tests to force a green suite.
- Current local worktree passed the checks listed above, but the final PR head has no current CI receipt. No full desktop/service lifecycle, API/MCP end-to-end regression, Linux/macOS runtime, or three-platform resource verification is available. Draft must not be merged as finished.

## Latest implementation evidence

- Remote refs checked 2026-11-28: current `origin/master` (`8fa0dbf`) is an ancestor of local HEAD (`74c15f7`). Local HEAD is 26 commits ahead of the PR branch ref (`653454c`); about 194 paths remain uncommitted, so no current-head CI has run.
- The runtime cutover removes browser routes and the source cutover removes HTML/TypeScript and the frontend compiler. The AST cutover check exposed thirteen additional stale test imports; these were migrated in `747a34f`. Do not interpret this source migration as a passing test run.
- Native controls now include task paging, vision PNG/JPEG review, scoped SSE, typed settings, explicit local update confirmation, revision-aware plan actions, asynchronous work status/results/cancellation, memory/task enums, portable ZIP packaging and SHA-256-verified atomic binary installation.
- Current Windows bridge pytest selection passed 227 tests; Windows desktop evidence remains 19 Rust tests, release build, portable ZIP creation, and cutover guard. Desktop-control tests passed 36; test-environment isolation passed 3; the full critical Python run passed 2,012 tests with 13 platform/host skips. Ubuntu 22.04 Linux desktop tests passed 19; release build passed; Xvfb smoke completed three 60-second samples. Current head still requires full parity review, macOS and real-host Windows acceptance, Hub-running and controlled warm/cold metrics, real-host hooks, full package acceptance, and all PR protections. No verified completion claim.
