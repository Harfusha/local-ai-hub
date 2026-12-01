# Native desktop migration — evidence and parity register

Status: **draft cutover; runtime web UI disconnected, legacy frontend sources and build removed; full desktop parity and verification incomplete. Do not merge as a replacement release.** This is the
requested feature/verification matrix, not a second project plan. The authoritative
work plan is `.local-ai-hub/plans/plan_pr10_native_desktop.plan.json` and is
maintained through the Local AI Hub planner API. This report snapshot comes from `607f7403a7f0df933952caf67674884e5ac69d11` (`origin/feat/native-desktop-hub`); per-section code revisions and dates bound each recorded result. It is not a fresh runtime receipt.

## In-app observability completion — 2026-11-30

This iteration audits actual Hub data producers and read contracts, then closes
the native gaps. It does not equate an attractive dashboard with complete
observability, and does not change the broader draft-cutover status above.

**Observability** is the operational entry point: reported health and degraded
dependencies, recording availability, current workload, direct Logs / Request
traces / Recent errors cards, and 48 searchable destinations grouped into four
areas. The focused 30-second status cycle refreshes this view. Reported missing,
disabled, offline, stale and warming-up states remain distinct. The active
request summary explicitly identifies its source's 24-record sample; scheduler
pending/running counters retain their reported-total meaning.

### Source coverage and native journeys

| Source or workflow | Before this iteration | Current native access |
| --- | --- | --- |
| Degraded runtime health | Valid degraded evidence could be rejected by the bridge | Observability accepts identifiable degraded health without rewriting `success: false` |
| Hub, Hub stderr, supervisor and llama.cpp files | A generic tail of only the main Hub log | Service logs with fixed sources, retained archives, bounded cursor history, severity/search filters and original-text copy |
| MCP/hook agent telemetry JSONL | Separate recorder file, not the SQLite Audit feed | Fixed Agent telemetry log source for the Hub process's configured recorder destination; structured event rows retain their original JSON |
| Configuration capabilities | Existing backend read was absent from normal navigation | Hub capabilities with reported enabled / disabled / unknown states |
| Workflow adoption | No dedicated readable workspace | Workflow usage: seven-day recorded outcome chart, counts, action breakdown and measured distributions |
| Repair recommendations | Source data lacked a dedicated workflow | Repair priorities with confidence, evidence, next action, source coverage and paged error evidence |
| Swarm coordination | No native list/detail journey | Repository-scoped Agent swarms, reported state filter, bounded pages, details and history |
| Task shared state | No direct task inspection journey | Task detail → Inspect → Shared blackboard, retaining the selected repository/task identity |
| Task-owned command daemons | No native task-bound status/output reader | Task detail → Inspect → Managed processes & output, bounded list pages and retained process output |
| Laya runtime decisions and capture observations | Existing native readers | Laya runtime and Laya capture read live-status runtime/telemetry aggregates; the unused `LayaOutcomeRewardTracker` library class is not a currently generated runtime log |
| Requests, traces, endpoint/session telemetry, scheduler, models, hardware, recovery and support | Existing workspaces were scattered | Searchable directory links to their existing native views without replacing their contracts |

Service-log sources never accept a client-supplied path. Reads keep the existing
`logs.read` authorization and detailed-diagnostics gate. Pages are capped at
512 KiB; the desktop offers 100 / 250 / 500 physical lines. A cursor binds its
source, file identity, snapshot and byte anchors. Appends remain readable;
rotation, truncation or replacement asks for a fresh latest page. Archives are
separate retained files, not a purported continuous stream. The catalog bounds
numbered history to 64 Hub, three Hub stderr and three supervisor archives.
Follow is focused-only, pauses on older history, failure or leaving the view,
and a revisit performs a new read rather than hydrating an expired file cursor.

Swarm and process inventory pages contain at most 100 records. Both expose
reported totals and explicit continuation metadata, including the 100000 offset
safety limit. These live inventories can change between requests. Process
inspection is restricted to the registered task in the selected repository;
the captured output source retains only its last 30 lines / 8 KiB. Read paths
do not start a process, model or service. New bridge operations validate echoed
repository/task/source/cursor/page identity before the UI accepts the result.

The interface uses compact controls, quieter cards, readable timestamps and
prioritized evidence. Complete first swarm/process pages omit disabled pagination controls.
Repair coverage displays **Unavailable** when its source is disabled and
**Unknown** when availability is absent; a real measured zero remains zero.
Workflow chart gaps remain gaps, and outcome events are not presented as unique
task counts. Source-specific forms and filters survive guarded navigation while
stale or differently scoped responses cannot replace the active selection.

### Explicit coverage limits

The log catalog covers the Hub's managed logs and the recorder destination
configured for the Hub process. A separate MCP/hook process with a different
working directory or environment can write another agent-telemetry file; the
desktop does not scan unrelated directories. Agent telemetry in `off` mode
records nothing; `minimal` keeps process-local counters without a JSONL file.
The Audit workspace reads the separate Hub SQLite telemetry event store.

Operating-system event logs, independent Ollama/service-manager logs and
external-provider dashboards are not imported. Disabled recording, expired
retention or data never captured cannot be reconstructed. This source audit
covers operational inspection, not every development command or a replacement
for an editor. The broader physical-platform, full integration, inference/GPU,
screen-reader and signed-release acceptance gates remain open.

### Observability verification

| Check | Confirmed result |
| --- | --- |
| Complete Rust desktop suite | **394 passed** |
| Formatting and all-target Clippy with `-D warnings` | Passed |
| Locked offline debug and release builds | Both passed |
| Python bridge, log/HTTP/policy, swarm/daemon pagination and packaging checks | **760 passed**, two existing third-party warnings |
| Working-checkout release check, canonical plan validation and whitespace checks | Passed |

The Python receipt includes `test_desktop_control`, `test_desktop_observability`,
`test_desktop_release`, `test_operational_logs`, `test_http_task_daemons`,
`test_swarm_pagination`, `test_swarm_orchestrator`, `test_agent_diagnostic_surface`,
and the focused route/telemetry/path-nondisclosure acceptance cases. This is a
bounded relevant set, not a claim that the complete Python integration suite ran.
The native bridge CI matrix now includes the new source, route, bridge and
pagination suites.

Regressions exercise fixed-source/cursor/file identity, bounded Unicode and
oversized-line fragments, authorization and diagnostics gates, malformed and
forged bridge results, exact repository/task/process ownership, honest paging,
missing-versus-zero chart and repair data, independent JSONL rows, timestamp
safety, exact raw copying, named accessible controls and actual full-window
content clips at 800 × 500 and 1200 × 760.

### Observability Linux native review

The release was exercised against an isolated real HTTP Hub with a registered
sample repository, actual task/blackboard/swarm records, seven days of recorded
adoption outcomes and clearly labelled log/agent-event fixtures. Model startup
and background indexing remained disabled. This establishes the stated UI and
source-contract behavior; it does not establish model inference or GPU capacity.

Native review confirmed whole-card navigation; combined severity/text filters;
Older/Newer log history; retained archive, missing-file and structured agent
source selection; and Follow stopping after leaving and returning to logs.
It also confirmed project selection by Enter, capability inspection, swarm
detail and its list return, task Inspect → Shared blackboard / Managed processes,
and Back to the same task. The source-disabled repair view reports Unavailable
coverage and partial evidence. Light/dark and standard/compact layouts were
inspected, including the complete first log entries and task content.

| Screenshot | Observed evidence |
| --- | --- |
| [Observability light](images/native-observability/observability-light.png) / [dark](images/native-observability/observability-dark.png) / [compact](images/native-observability/observability-compact.png) | Reported health, model-runtime warning, recording availability and direct destinations |
| [Service logs light](images/native-observability/service-logs-light.png) / [dark](images/native-observability/service-logs-dark.png) / [compact](images/native-observability/service-logs-compact.png) | Dense bounded reader with full controls and original log messages |
| [Filtered history](images/native-observability/log-history-filtered.png) | Older page with retained combined severity and text filters |
| [Agent telemetry](images/native-observability/agent-telemetry-dark.png) | Actual recorder events, reported outcomes and visible recording mode |
| [Workflow usage](images/native-observability/workflow-usage-light.png) | Seven-day recorded outcome chart and measured counts |
| [Repair priorities](images/native-observability/repair-priorities-compact.png) | Partial evidence with unavailable source counters, not false zeros |
| [Capabilities](images/native-observability/capabilities-compact.png) / [Agent swarms](images/native-observability/agent-swarms-compact.png) | Reported configuration and repository-specific coordination |
| [Task blackboard](images/native-observability/task-blackboard-compact.png) / [Task processes](images/native-observability/task-processes-empty.png) | Exact selected-task state and an honest successful empty process inventory |
| [Diagnostic search](images/native-observability/diagnostic-search-compact.png) | Search across grouped diagnostic destinations in a small window |

## In-app observability completion — 2026-11-30

This iteration audits actual Hub data producers and read contracts, then closes
the native gaps. It does not equate an attractive dashboard with complete
observability, and does not change the broader draft-cutover status above.

**Observability** is the operational entry point: reported health and degraded
dependencies, recording availability, current workload, direct Logs / Request
traces / Recent errors cards, and 48 searchable destinations grouped into four
areas. The focused 30-second status cycle refreshes this view. Reported missing,
disabled, offline, stale and warming-up states remain distinct. The active
request summary explicitly identifies its source's 24-record sample; scheduler
pending/running counters retain their reported-total meaning.

### Source coverage and native journeys

| Source or workflow | Before this iteration | Current native access |
| --- | --- | --- |
| Degraded runtime health | Valid degraded evidence could be rejected by the bridge | Observability accepts identifiable degraded health without rewriting `success: false` |
| Hub, Hub stderr, supervisor and llama.cpp files | A generic tail of only the main Hub log | Service logs with fixed sources, retained archives, bounded cursor history, severity/search filters and original-text copy |
| MCP/hook agent telemetry JSONL | Separate recorder file, not the SQLite Audit feed | Fixed Agent telemetry log source for the Hub process's configured recorder destination; structured event rows retain their original JSON |
| Configuration capabilities | Existing backend read was absent from normal navigation | Hub capabilities with reported enabled / disabled / unknown states |
| Workflow adoption | No dedicated readable workspace | Workflow usage: seven-day recorded outcome chart, counts, action breakdown and measured distributions |
| Repair recommendations | Source data lacked a dedicated workflow | Repair priorities with confidence, evidence, next action, source coverage and paged error evidence |
| Swarm coordination | No native list/detail journey | Repository-scoped Agent swarms, reported state filter, bounded pages, details and history |
| Task shared state | No direct task inspection journey | Task detail → Inspect → Shared blackboard, retaining the selected repository/task identity |
| Task-owned command daemons | No native task-bound status/output reader | Task detail → Inspect → Managed processes & output, bounded list pages and retained process output |
| Laya runtime decisions and capture observations | Existing native readers | Laya runtime and Laya capture read live-status runtime/telemetry aggregates; the unused `LayaOutcomeRewardTracker` library class is not a currently generated runtime log |
| Requests, traces, endpoint/session telemetry, scheduler, models, hardware, recovery and support | Existing workspaces were scattered | Searchable directory links to their existing native views without replacing their contracts |

Service-log sources never accept a client-supplied path. Reads keep the existing
`logs.read` authorization and detailed-diagnostics gate. Pages are capped at
512 KiB; the desktop offers 100 / 250 / 500 physical lines. A cursor binds its
source, file identity, snapshot and byte anchors. Appends remain readable;
rotation, truncation or replacement asks for a fresh latest page. Archives are
separate retained files, not a purported continuous stream. The catalog bounds
numbered history to 64 Hub, three Hub stderr and three supervisor archives.
Follow is focused-only, pauses on older history, failure or leaving the view,
and a revisit performs a new read rather than hydrating an expired file cursor.

Swarm and process inventory pages contain at most 100 records. Both expose
reported totals and explicit continuation metadata, including the 100000 offset
safety limit. These live inventories can change between requests. Process
inspection is restricted to the registered task in the selected repository;
the captured output source retains only its last 30 lines / 8 KiB. Read paths
do not start a process, model or service. New bridge operations validate echoed
repository/task/source/cursor/page identity before the UI accepts the result.

The interface uses compact controls, quieter cards, readable timestamps and
prioritized evidence. Complete first swarm/process pages omit disabled pagination controls.
Repair coverage displays **Unavailable** when its source is disabled and
**Unknown** when availability is absent; a real measured zero remains zero.
Workflow chart gaps remain gaps, and outcome events are not presented as unique
task counts. Source-specific forms and filters survive guarded navigation while
stale or differently scoped responses cannot replace the active selection.

### Explicit coverage limits

The log catalog covers the Hub's managed logs and the recorder destination
configured for the Hub process. A separate MCP/hook process with a different
working directory or environment can write another agent-telemetry file; the
desktop does not scan unrelated directories. Agent telemetry in `off` mode
records nothing; `minimal` keeps process-local counters without a JSONL file.
The Audit workspace reads the separate Hub SQLite telemetry event store.

Operating-system event logs, independent Ollama/service-manager logs and
external-provider dashboards are not imported. Disabled recording, expired
retention or data never captured cannot be reconstructed. This source audit
covers operational inspection, not every development command or a replacement
for an editor. The broader physical-platform, full integration, inference/GPU,
screen-reader and signed-release acceptance gates remain open.

### Observability verification

| Check | Confirmed result |
| --- | --- |
| Complete Rust desktop suite | **394 passed** |
| Formatting and all-target Clippy with `-D warnings` | Passed |
| Locked offline debug and release builds | Both passed |
| Python bridge, log/HTTP/policy, swarm/daemon pagination and packaging checks | **760 passed**, two existing third-party warnings |
| Working-checkout release check, canonical plan validation and whitespace checks | Passed |

The Python receipt includes `test_desktop_control`, `test_desktop_observability`,
`test_desktop_release`, `test_operational_logs`, `test_http_task_daemons`,
`test_swarm_pagination`, `test_swarm_orchestrator`, `test_agent_diagnostic_surface`,
and the focused route/telemetry/path-nondisclosure acceptance cases. This is a
bounded relevant set, not a claim that the complete Python integration suite ran.
The native bridge CI matrix now includes the new source, route, bridge and
pagination suites.

Regressions exercise fixed-source/cursor/file identity, bounded Unicode and
oversized-line fragments, authorization and diagnostics gates, malformed and
forged bridge results, exact repository/task/process ownership, honest paging,
missing-versus-zero chart and repair data, independent JSONL rows, timestamp
safety, exact raw copying, named accessible controls and actual full-window
content clips at 800 × 500 and 1200 × 760.

### Observability Linux native review

The release was exercised against an isolated real HTTP Hub with a registered
sample repository, actual task/blackboard/swarm records, seven days of recorded
adoption outcomes and clearly labelled log/agent-event fixtures. Model startup
and background indexing remained disabled. This establishes the stated UI and
source-contract behavior; it does not establish model inference or GPU capacity.

Native review confirmed whole-card navigation; combined severity/text filters;
Older/Newer log history; retained archive, missing-file and structured agent
source selection; and Follow stopping after leaving and returning to logs.
It also confirmed project selection by Enter, capability inspection, swarm
detail and its list return, task Inspect → Shared blackboard / Managed processes,
and Back to the same task. The source-disabled repair view reports Unavailable
coverage and partial evidence. Light/dark and standard/compact layouts were
inspected, including the complete first log entries and task content.

| Screenshot | Observed evidence |
| --- | --- |
| [Observability light](images/native-observability/observability-light.png) / [dark](images/native-observability/observability-dark.png) / [compact](images/native-observability/observability-compact.png) | Reported health, model-runtime warning, recording availability and direct destinations |
| [Service logs light](images/native-observability/service-logs-light.png) / [dark](images/native-observability/service-logs-dark.png) / [compact](images/native-observability/service-logs-compact.png) | Dense bounded reader with full controls and original log messages |
| [Filtered history](images/native-observability/log-history-filtered.png) | Older page with retained combined severity and text filters |
| [Agent telemetry](images/native-observability/agent-telemetry-dark.png) | Actual recorder events, reported outcomes and visible recording mode |
| [Workflow usage](images/native-observability/workflow-usage-light.png) | Seven-day recorded outcome chart and measured counts |
| [Repair priorities](images/native-observability/repair-priorities-compact.png) | Partial evidence with unavailable source counters, not false zeros |
| [Capabilities](images/native-observability/capabilities-compact.png) / [Agent swarms](images/native-observability/agent-swarms-compact.png) | Reported configuration and repository-specific coordination |
| [Task blackboard](images/native-observability/task-blackboard-compact.png) / [Task processes](images/native-observability/task-processes-empty.png) | Exact selected-task state and an honest successful empty process inventory |
| [Diagnostic search](images/native-observability/diagnostic-search-compact.png) | Search across grouped diagnostic destinations in a small window |

## Everyday workflow refinement — 2026-11-30

This iteration makes the daily project, task and knowledge workflows more
compact and easier to operate. Home tools and workload metrics respond across
their full cards and expose keyboard focus. The centered project chooser
focuses and selects its path, accepts Enter, and keeps exact recent roots and
the existing unsaved-work guard.

Tasks use responsive cards with the goal, reported state, owner, update time
and next step or blocker. A flat toolbar replaces the nested action panel;
Ctrl/Cmd+F focuses server search and Enter submits it. Loaded-page filtering
is explicitly separate. A conflicting task-page request temporarily locks
server query, state, page size and paging, including an already-focused text
field, so an older response cannot appear beneath a newly selected filter.
Local filtering remains available during that read.

Projects use a compact library toolbar and project-specific destinations.
Indexing maintenance and detailed metadata remain accessible in menus, and
configuration keeps its exact-root, revision-checked save/review contract.
Native review found that the old global inventory request used a now
repository-scoped endpoint. The bridge now extracts the explicit preprocessing
section from the existing global live-status read, retaining all projects and
the server's permitted detail level. Missing or degraded inventory is an error,
not an empty successful list.

Knowledge uses Browse, Declarations, Task handoffs and Advanced tabs. Search
accepts Enter, result statements are visible sooner, and declaration editing
shows Write → Review → Save. Revision comparison and impact remain under
Advanced → Repository changes. Projects, project configuration and Knowledge
place Results/View result beside Refresh; Workspace returns to the preserved
form without an extra row of mode tabs. Source freshness has an explicit label.

### Refinement verification

| Check | Confirmed result |
| --- | --- |
| Complete Rust desktop suite | **358 passed** |
| Rust formatting and all-target Clippy with `-D warnings` | Passed |
| Locked offline debug and release builds | Both passed |
| `tests/test_desktop_control.py` and `tests/test_desktop_release.py` | **345 passed** |
| Working-checkout release check | Passed |
| Canonical plan validation and whitespace checks | Passed |

New real egui input/layout regressions cover whole-card pointer and keyboard
activation, duplicate-title identity, project chooser focus and guarded Enter,
task search/cursor/draft retention, an in-flight task-page response, and complete
first project/task/knowledge content inside the actual 800 × 500 clip. The
Knowledge check caught and corrected a statement below its clip. The in-flight
test also caught disabled-but-focused text input remaining editable; the
query now explicitly disables text interaction while that read is pending.

### Refinement Linux native review

The release was exercised with an isolated real HTTP Hub, registered sample
project, two execution tasks and two reviewed declaration records. Model
startup and background indexing remained disabled. The native review confirmed
project opening by Enter, the global project list, Home/card-padding navigation,
Ctrl+F/Enter task search, selection of its exact result, New task → Back → Resume,
and preserved text through a guarded project change. Knowledge Browse all,
Enter search, declaration selection and Results → Workspace were also exercised.

| Screenshot | Observed evidence |
| --- | --- |
| [Home](images/native-workflow-refinement/home.png) | Full-card tools and concise health at 1200 × 760 |
| [Projects](images/native-workflow-refinement/projects.png) | Real global inventory, measured metadata and project actions at 1200 × 760 |
| [Compact tasks](images/native-workflow-refinement/tasks-compact.png) | Goal, reported state and full next step at 800 × 500 |
| [Retained task draft](images/native-workflow-refinement/task-draft-compact.png) | Exact text restored by Resume at 800 × 500 |
| [Project chooser](images/native-workflow-refinement/project-chooser.png) | Centered, focused chooser with the exact recent project at 800 × 500 |
| [Compact knowledge](images/native-workflow-refinement/knowledge-compact.png) | Search and a complete first declaration at 800 × 500 |

Native automation disconnected before this iteration's additional light-theme
pass; that pass is not claimed here. Earlier light-theme captures below remain
historical evidence. This review establishes the stated Linux interactions,
not OS screen-reader acceptance, model inference or GPU/platform performance.
The broader cutover remains a draft with the acceptance gates below open.

## Product polish follow-up — 2026-11-30

The follow-up replaces the two navigation rails with one 204 px sidebar
(76 px compact), primary-view tabs and a grouped **More views** menu. Explicit
expansion works in narrow windows. Embedded Open Sans regular and semibold,
neutral headings, blue action accents and quieter cards provide a consistent
hierarchy. Home presents a contextual primary action, project tools beside
**At a glance**, and detailed summaries through **Performance & health**.

The Plan board uses flat lanes, whole-card selection and explicit paging through
one, two or three visible columns. Task editing separates outcome, acceptance
criteria and optional context. Record inspectors prioritize next steps and
criteria before metadata. Hardware leads with detected capacity and devices in
one dedicated summary; complete bounded descriptions remain available through
reported details and technical data. Charts retain unknown, stale, signed and
missing-sample semantics, and route groups retain their full identities.

### Follow-up verification

| Check | Confirmed result |
| --- | --- |
| Complete Rust desktop suite | **347 passed** |
| Rust format check | Passed |
| All-target Clippy with `-D warnings` | Passed |
| Desktop debug and release builds | Both passed |
| `tests/test_desktop_release.py` | **15 passed** |
| Working-checkout release check | Passed |
| Packaged dependency notices | Full Open Sans attribution included |

### Follow-up Linux native review

The native release was exercised with an isolated Hub and sample repository at
1200 × 760 and 800 × 500; the Home capture also uses 1200 × 800. Exact project selection, Ctrl+K navigation, whole-card
selection and the centered inspector were observed. New task → Back to results
→ Resume retained the exact goal text. Explicit sidebar expansion worked at
800 px, light appearance was applied, and closing with a draft exposed the
protection dialog before the disposable fixture was closed.

The review caught and corrected the summary-only period selector disappearing,
the Home period label wrapping in a narrow header, duplicate Models headings,
and compact board chrome leaving too little room for next steps. The new
summary-view regression verifies a labelled period selector with and without
loaded data. The compact board regression renders the whole 800 × 500 window
with the installed fonts and verifies that the first next step is actually
painted inside its clip, in addition to accessible controls and bounds.

The final release pass rechecked Home, the compact Models header, all compact
board columns and the visible Token usage period selector without an inventory
filter. At 800 × 500, the first two task titles and next steps were fully visible
without scrolling; paging exposed the blocked card and the empty completed lane.

| Screenshot | Observed evidence |
| --- | --- |
| [Home](images/native-ui-polish/home.png) | Contextual project action, four tools and compact health at 1200 × 800 |
| [Plan board](images/native-ui-polish/plan-board.png) | Three flat lanes with next steps and an explicit blocker |
| [Compact board](images/native-ui-polish/compact-plan-board.png) | Full first-row cards and next steps at 800 × 500 |
| [Task detail](images/native-ui-polish/task-detail.png) | Centered detail with next action and acceptance criteria |
| [Compact task draft](images/native-ui-polish/compact-task-draft.png) | Exact draft retained through Back and Resume at 800 × 500 |
| [Hardware](images/native-ui-polish/hardware.png) | Detected capacity, devices and distinct unavailable live measurements |
| [Light hardware](images/native-ui-polish/hardware-light.png) | Same hardware hierarchy in light appearance |
| [Models](images/native-ui-polish/models.png) | Compact primary action/status and visible navigation groups |

The fixture disables model startup. This review establishes the recorded native
UI interactions, not model inference, GPU execution or platform performance.
The earlier UI-overhaul receipts and screenshots below remain historical
evidence for their stated candidate.

The PR remains a draft. Complete current integration, cross-platform runtime,
physical screen-reader acceptance, installed-service/GPU/performance evidence
and signed/notarized release installation retain their existing gates.

## Modern native UI overhaul — 2026-11-30

This earlier PR #10 candidate on `feat/native-desktop-hub` uses a shared visual
system with grouped navigation, vector icons, semantic status badges, responsive
cards and explicit workspace/results areas. Primary analytics, record details
and Knowledge workflows are visible without opening nested disclosure sections.
Secondary identifiers, raw response content and reviewed receipts retain their
dedicated inspection controls.

Home and operational summaries expose recorded workload counts and native
charts. The charts preserve measured zero, missing observations and signed
token deltas, label bounded/current-session scope, and provide exact values on
hover. Route comparisons retain the backend's route, task type and complexity
groups. Stale aggregates, including cached-summary staleness, are explicitly
labelled and excluded from current charts. Hardware capacity and detected RAM
use remain distinct from live utilization.

Record inspection separates status, verification, next steps, contextual facts
and supporting evidence. Its resizable window starts centered at 760 × 620 when
space permits, remains within the available viewport, and closes after successful
trace navigation. Knowledge search results use declaration cards with
readable statement previews and access to their full text. Editing, reviewed
publication and task handoffs retain their exact record/revision contracts.
Three Advanced panels keep remediation, setup/import/review and
batch/projection actions reachable while preserving inputs. The existing
operator actions, scoped navigation, draft protection and backend contracts
remain the basis of these workflows.

### Earlier overhaul candidate verification

| Check | Confirmed result |
| --- | --- |
| All desktop Python test modules plus `tests/test_http_debug_trace_toggle.py` | **399 passed, 2 skipped** |
| `python tools/release_check.py --allow-installed` | Passed |
| `cargo test --manifest-path desktop/Cargo.toml --locked --offline` | **332 passed** |
| `cargo fmt --manifest-path desktop/Cargo.toml --check` | Passed |
| `cargo clippy --manifest-path desktop/Cargo.toml --locked --offline --all-targets -- -D warnings` | Passed |
| Locked/offline desktop debug and release builds | Both passed |
| Actual Linux native release application at 1200 × 760 and 800 × 500 | Interaction and screenshot evidence recorded below |

The Python skips are the opt-in detached-supervisor Linux scenario and the
Windows Start Menu case. The complete Rust result includes the focused route
grouping, stale aggregates, compact layouts, inspector bounds and protected
navigation regressions.

### Earlier overhaul Linux native acceptance

The final release binary was exercised in the actual native window at both
sizes. Models → Hardware navigation exposed the hardware view; the project
chooser selected the exact sample repository path; Ctrl+K opened the Plan board
with its responsive three-column layout. The record inspector opened centered
at 760 × 620 in the larger window. New task → Back → Resume preserved the exact
draft in the compact layout. Light appearance and Activity mode **Active** were
observed. A prior native debug pass with the same source also opened the Gaming
confirmation and cancelled it, retaining Active; no Gaming mode change is
claimed.

The final release trace flow opened a linked trace and automatically closed the
inspector. Events advanced live; Pause held the count at **70 events**. Input
showed the original request separately from the effective payload. Thinking
displayed Unicode and literal content. Resume reached a completed receipt with
**77 events and 30 chunks**, with no reported error.

That trace scenario used an isolated **DebugTraceStore recorder fixture with
model startup disabled**. It verifies native trace recording/consumption,
incremental rendering, pause/resume and content presentation; it is not evidence
of model inference or installed GPU execution.

| Screenshot | Observed evidence |
| --- | --- |
| [Hardware in dark appearance](images/native-ui-overhaul/hardware-dark.png) | Final release Models → Hardware view and its capacity/telemetry presentation |
| [Plan board in dark appearance](images/native-ui-overhaul/plan-board-dark.png) | Selected project and visible three-column Plan board |
| [Compact task draft](images/native-ui-overhaul/task-draft-compact.png) | Task creation workspace at 800 × 500; the Back/Resume interaction retained the draft |
| [Compact Activity mode in light appearance](images/native-ui-overhaul/activity-mode-light-compact.png) | Light appearance and observed Active mode |
| [Trace Thinking in light appearance](images/native-ui-overhaul/trace-thinking-light.png) | Native trace workspace with Unicode and literal Thinking content |
| [Trace output in light appearance](images/native-ui-overhaul/trace-output-light.png) | Completed recorder-fixture trace and its output/receipt |

Historical receipts below apply to their stated candidates. Complete current
integration, remaining behavioral parity, physical Windows/macOS and OS
screen-reader acceptance, installed-service/GPU/performance evidence, and
signed/notarized release installation retain their existing gates. The PR
remains a draft; this UI overhaul does not establish replacement-release
readiness.

## Historical workspace baseline at eb06aae

The workspace redesign and its first CI corrections are published in PR #10
through `eb06aaee0d78a86acde6ea8cbf709e6b1b9f5154`. This revision adds the
subsequent handoff, refresh and bounded-response corrections described below.
The detailed [workspace evidence](#workspace-ux-and-local-acceptance--2026-11-29)
records 370 passing focused Python tests with one existing opt-in skip, the
additional bounded regression cohorts, and actual Linux native-window
interaction. The latest local Rust suite passes 226 tests, including real egui
input/render regressions for deferred refresh, simultaneous handoff panels and
unambiguous selection of identically named records.

Actual Linux native-window acceptance now also covers selecting a task,
reviewing and publishing a handoff, loading it from the shared inventory,
reviewing and creating a new local task, and reading that task back through the
Hub. The final result visibly reports the goal and current task state. Both
handoff panels render together without duplicate widget identifiers. These
checks supplement the earlier plan edit/save/refresh and scoped draft checks.

At candidate `eb06aae`, [native CI](https://github.com/Harfusha/local-ai-hub/actions/runs/46325832564)
passed all four bridge jobs, the Rust dependency audit, and the complete Windows
and macOS ARM native-window jobs. Each of those two platform jobs verified six
visible, focused and minimized windows plus three online F5 refreshes and Hub
survival after desktop exit. Windows uses the explicitly documented software
renderer; this is not physical GPU evidence. The Intel macOS job was still
running at the first collection and subsequently failed on repeated F5 during
its final online sample. Its five completed samples had verified actual
Command+M minimization; two had also verified online refresh and Hub survival.

The Linux and Intel macOS online active phases exposed a dropped refresh while
the identical read was still running; the current revision retains one
scope-bound follow-up and does not change the smoke assertion. Its [main CI](https://github.com/Harfusha/local-ai-hub/actions/runs/46325832685)
passed lint, typing, platform smoke and fast contracts, then exposed three
critical-cohort regressions. The bounded context/accounting/isolation follow-up
passes 57 tests locally. Handoff ancestry through two actual HTTP/CLI cycles and
its adjacent regression cohort pass 40 tests. Complete current-head integration
and Linux/Intel macOS native
receipts remain required. The latest PR check list identifies subsequent
candidates. Earlier snapshots below are historical evidence, not current status.

## Historical local implementation snapshot — 2026-11-29 (code at `ef9c4b8b`)

- Local `HEAD` is `ef9c4b8b8fed3ebb45c9037cddb6f4af72c2c033`, contains
  `origin/master` at `8fa0dbf3c411618bb1b01ea86f007ea400e52fbc`, and is
  82 commits ahead of the fetched PR branch. No new code has been pushed; exact-head
  CI and cross-platform receipts are therefore not available for this snapshot.
- Targeted receipts on this worktree: desktop release/CI contracts 15 passed;
  CLI/operator/smoke 16 passed; update/uninstall 77 passed, 1 skipped because
  Windows symlink privilege is unavailable; config migration 19 passed; desktop
  installer 28 passed; focused Rust busy-state regression 1 passed. Rust format,
  Clippy, cutover guard, workflow YAML parse and diff checks passed in this work.
- Full suites are deliberately deferred until implementation is complete. The
  local Windows smoke launched the release binary, but `SetForegroundWindow`
  returned false with no foreground window; the smoke stopped before F5 and
  resource sampling. CUA also failed with `GetCursorPos failed: Access is denied.
  (0x80070005)`. Interactive UI, runtime resource measurements, cross-platform
  runtime, and signed release receipts remain open.
- Latest workflow changes make CLI/dispatch, updater/transaction, uninstall,
  packaging asset, and endpoint-statistics source/test changes trigger and run
  in the desktop bridge job. Its focused workflow regression passed 1/1. The PR
  remains unpushed pending completion of implementation and final validation.

## Earlier CI and runtime snapshot at code commit 50b0752f

- Snapshot: 2026-11-27. Local `HEAD` and `origin/feat/native-desktop-hub` are `50b0752f429ecd7f1b4df74ac9c68d0294057c8f`; current `origin/master` at `8fa0dbf3c411618bb1b01ea86f007ea400e52fbc` is an ancestor.
- Native desktop run [46067339504](https://github.com/Harfusha/local-ai-hub/actions/runs/46067339504) and main CI run [46067339499](https://github.com/Harfusha/local-ai-hub/actions/runs/46067339499) are pending for exact head `50b0752f`. Neither is a completed CI receipt.
- This snapshot predates the vision decoder hardening recorded below; these workflow runs do not cover that change. Local bridge verification passed 187/187 tests, but the updated source still needs exact-head CI.
- A prior Windows CI runtime failed before first window with `Wgpu(NoSuitableAdapterFound)`. The renderer now uses Glow only, removing adapter selection and the CI-only WGPU fallback. Current local Windows smoke results are recorded below; platform CI still needs a fresh exact-head run.
- Local checks for `50b0752f`: all 44 locked Rust tests, Clippy with warnings denied, `cargo fmt --check`, `git diff --check`, and locked desktop build passed. Focused Python task-create contract tests passed 3/3. These do not replace CI or interactive acceptance.
- Overview shows queued/running workload counts when reported, labels server totals versus returned rows, and preserves unavailable values. Agent OS task creation serializes the canonical nested contract, line-based arrays, optional session context, and validated SLO object; invalid SLO JSON is rejected before confirmation. The mutation confirmation lists the exact nested contract and session scope. Full UI/CLI parity, platform/runtime and lifecycle acceptance, accessibility, security/performance audit, signed installer and release acceptance remain open. Keep the PR draft; no merge-readiness claim is made.

## Historical local working snapshot — 2026-11-29 (base `4c6080c3`)

- Local branch is `feat/native-desktop-hub`, `HEAD=4c6080c337b65623361888df662096056283e5cb`; local HEAD contains `origin/master` at `8fa0dbf3c411618bb1b01ea86f007ea400e52fbc`. Local branch is 87 commits ahead of the remote feature branch. Remote PR #10 head remains `3d1a450c0858ae767ea4e2b02ed13de1ad80ca6c`; PR is still open and draft. No push or merge has occurred.
- The working tree contains the UX redesign in native navigation, view screens, local appearance, per-view state, keyed async operations, request-result inspection, tests, the plan and this parity register. The candidate builds; focused Rust tests and formatting/diff checks are recorded in the UX evidence section below. Full suites remain deferred until implementation is complete, per user instruction.
- Latest focused UX additions: retained operation details show only allowlisted numeric success counts or generic safe failure states (no transport text, serialized JSON, or internal request IDs); Knowledge actions explain disabled reasons; Models separates unknown inventory from unavailable and configured routing from observed availability. New focused tests passed: retained results 5/5, Knowledge 1/1, Models 1/1. `cargo fmt --manifest-path desktop/Cargo.toml --check` and `git diff --check` pass.
- Windows native-window observation is blocked: the exact debug executable launch through `@oai/sky` returned `GetCursorPos failed: Access is denied. (0x80070005)` and the refreshed app inventory contained no PR #10 window. No screenshot or visual acceptance is claimed; the exact UI scenarios remain a release gate.

## Earlier local audit snapshot — 2026-11-27, before commit 6a2351f1

- `feat/native-desktop-hub` contains `origin/master` at `8fa0dbf3` via merge
  commit `eda8fca1`. Fetched `origin/feat/native-desktop-hub` at
  `5659dd0cfe2f67f30bcde6db4e249aa689ce9acb`; the remote and local commit
  match. Current uncommitted fixes are not pushed.
- Removed the obsolete `hubctl dashboard` alias and the launcher fallback to an
  unversioned `bin/local-ai-hub-desktop` binary. New installations use the
  versioned path; development builds use `desktop/target/release`.
- Versioned installation requires an explicit version. If the retired
  unversioned executable exists, update migration uses atomic pending/completed
  markers and can resume after interruption; fresh install writes no marker.
- Focused desktop CLI/controller/installer checks: 192 passed. HTTP/IPC and
  service-update checks: 12 passed, 1 skipped (detached-supervisor acceptance
  runs only in its explicit Linux CI job). Rust formatting passed; 39 locked
  Rust unit tests and Clippy with warnings denied passed on Windows x64. The
  desktop cutover source guard and `git diff --check` passed at this revision.
- Current Windows x64 checks: `cargo fmt --check`, 39 locked Rust tests,
  Clippy with warnings denied, and locked release build passed. Focused
  transport/context/mutation tests passed 112; desktop install/controller tests
  passed 190; Caveman CLI tests passed 20.
- `tests/test_surface_benchmarks.py` passed 94/94 after correcting two benchmark
  cache verifiers to match their production cache keys. `release_check.py
  --allow-installed`, `compileall` for `src/tools/tests`, `selftest.py`, and the
  test-environment isolation module (3/3) passed.
- Fresh critical suite: 2,050 passed, 13 skipped, 1 failed. The failure was an
  obsolete assertion that `/dashboard` serves HTML. The test now checks the
  retired dashboard's HTTP 404 JSON and passes focused (1/1); the critical suite
  was not rerun after that test-only correction. The combined changed-module
  suite passed 417/417 after updating stale config fixtures and source-location
  assertions.
- The recorded full Python suite (17,839 passed, 975 failed, 63 errors, 148
  skipped) predates current fixes and is not a current full-suite receipt.
- The PR remains a draft. Full dashboard/CLI parity, complete CI, cross-platform
  interactive runtime, installer/update migration, security/performance review,
  and release acceptance remain open. No merge-readiness claim is made.

## Architecture (Rust revision)

The desktop is compiled Rust, using eframe/egui 0.37.0 with the Glow
renderer and AccessKit. No Tkinter, Qt, Electron, browser engine or local UI server.
The toolkit is MIT/Apache-2.0 licensed. Rust 1.95 is the declared minimum for
the pinned framework.

Build from a trusted Hub checkout with Rust stable and the platform graphics
runtime: `cargo build --manifest-path desktop/Cargo.toml --release`.
Run `python tools/hubctl.py desktop`, or run `desktop/target/release/local-ai-hub-desktop` directly from the Hub root. Set LOCAL_AI_HUB_ROOT, LOCAL_AI_DESKTOP_PYTHON,
LOCAL_AI_CONFIG or choose the installation in the UI. Python is still
required by the existing Hub; it is not used for GUI rendering. The desktop
executes a fixed adapter script with JSON stdin/stdout and named operations.
No arbitrary route, shell, executable, or caller-provided command is exposed;
native UI actions come from the fixed, typed local operator catalog. Each operation uses
a short-lived adapter process; it delegates to HubClient(auto_start=False)
or the existing lifecycle CLI. There is no resident Python GUI or bridge
while idle. Rust subprocess deadlines, bounded pipe draining and transfer
progress parsing live in `desktop/src/transport.rs`; `main.rs` owns app state
and views remain split by surface. No new network listener or secret storage
is introduced.

One operation runs in a worker thread; the renderer is event-driven apart
from a 30-second focused-window cycle, which can be disabled. It runs a
light Overview refresh for live telemetry samples or a health probe on other
views. Views
load explicitly. The searchable response inspector virtualizes visible
rows, caps at 12,000 flattened fields and 8 MB adapter response, and exposes
individual detail/copy. Native schema-specific tables, record details and a Kanban with separate declared/verified progress are implemented, alongside bounded trace pages and revision-aware actions. The historical dashboard's three canvases now have native equivalents: request throughput, p95 latency and queue-wait session samples, plus a request-duration chart; endpoint latency/traffic benchmark charts and bounded SSE follow are implemented. Core Linux interaction is verified in the latest workspace evidence; complete action-specific and cross-platform acceptance remains open. The service
lifecycle and desktop lifecycle remain separate. Closing during operations
is blocked to avoid interrupting a mutation.

CI: .github/workflows/desktop.yml builds and runs Rust tests on Ubuntu 22.04, Windows and macOS, runs focused bridge/HTTP/packaging tests, and records three offline plus three online first-window and 60-second idle RSS/CPU samples per platform. Linux runs under Xvfb/software OpenGL; online samples use the local Hub checkout. The exact-head platform jobs are the required runtime/performance receipts; no new measurements are claimed until they complete. Linux baseline was pinned after a real CI artifact required GLIBC_2.43 and could not launch on the available older runtime. Native binaries
are unsigned portable builds. Cargo.lock is committed from a successful CI resolution; CI uses --locked. Stable release publication requires native verification and validated four-platform ZIP receipts. Versioned binary installation is integrated into setup/update, with persistent headless opt-out. Full runtime portability, GPU/driver behavior and resource consumption remain unverified.

## UX workflow inventory — 2026-11-29

This is a UX/useability overlay on the historical dashboard and CLI inventories below, checked against `desktop/src/navigation.rs`, `desktop/src/views.rs`, the screen modules under `desktop/src/views/`, and desktop dispatch/contracts. A capability existing in the backend or a Rust screen does not by itself verify a user journey. The five states below are mutually exclusive at workflow level; reclassify after screenshots and scenario runs.

| Workflow | Current native evidence | UX state | Gap to close |
|---|---|---|---|
| Home / status overview | Welcome/resume panel with repository/service/operation state and links; Home activity view | Implemented but unverified | Capture actual first-run/offline/online layouts and verify next-step clarity |
| Projects / project config | `desktop/src/views/projects.rs` distinguishes missing/empty/no-match data, shows available repo identity and links to Plans/Tasks/Results | Implemented but unverified | Verify root/branch/worktree context and long paths at real window sizes |
| Work / requests / tasks / plans / commands | Task/plan scope guidance, action gating, request filters, ID-free command summaries, retained-results panel | Technically available but UX-incomplete | Verify complete project→plan→task→run→verification→result/error→trace path; common journeys still need real UI review |
| Knowledge / memory / incidents | Knowledge catalog/forms and memory/incident pages remain available; long forms wrap, fields have labels, disabled actions explain why | Technically available but UX-incomplete | Verify search/source/freshness comprehension and review-to-applied result path |
| Models / search / benchmark | Model inventory, management, benchmark, routing, search and statistics pages remain available; inventory unknown/unavailable/empty/loaded and configured-route-versus-availability states are explicit | Technically available but UX-incomplete | Verify inventory and costly-action results in the actual UI |
| Diagnostics / traces / telemetry | Trace, endpoint analytics, telemetry and service health pages remain available | Technically available but UX-incomplete | Verify problem→request/run/model/trace path, pagination and scope-aware state |
| Settings / first run / resume | Local Light/Dark/System preference; Home entry panel; existing backend configuration/settings actions | Implemented but unverified | Verify preference persists and startup/resume states explain the next safe action |
| Independent operations and scope isolation | Keyed in-flight operations, request/scope/view fencing, per-view cache and truthful unknown outcomes | Implemented but unverified | Verify real overlapping operations and scope changes; generic backend cancellation is unavailable |
| Keyboard/screen-reader, adaptable layout, long lists/long runs | Labels, wrapped long values, seven-section navigation, reduced cross-view resets | Implemented but unverified | Capture keyboard/accessibility and narrow/large/long-run scenarios; measure resources |
| Old dashboard web UI and runtime routes | Web UI build/runtime removed by cutover; see architecture and CLI inventory | Not applicable/cancelled | Keep removed; no legacy path or compatibility behavior |

No workflow is marked “implemented and verified” from source presence alone. The migration CI's smoke checks verify application launch/resource sampling only; they do not verify navigation usability, keyboard/screen-reader operation or the cross-screen journeys above. The later workspace evidence records the verified Linux subset, including Home, project selection, task editing and Knowledge navigation. Broader workflow and platform acceptance remains required before promoting the complete rows above.

### Native Settings configuration contract

The current canonical `/api/config` provenance and `/api/config/update` mutation contract supports these non-secret operator settings: `hardware.profile`; `preprocessing.enabled`; `code_intelligence.enabled` and `code_intelligence.serena_enabled`; and the twelve `features.*` switches (`status`, `repo`, `tasks`, `rag`, `commands`, `coord`, `artifacts`, `code_intelligence`, `preprocessing`, `subagents`, `agent_os`, `work_orchestrator`). The native Settings draft renders only observed values as typed controls, shows validated default/effective/source rows, and submits changed fields with the exact observed revision. The bridge allowlists and validates the batch, requires confirmation, and forwards it to the canonical API; a successful API response is retained as the operation result and invalidates the old save revision.

`telemetry.mode` (`off`, `minimal`, `full`) is the only additional non-secret setting accepted by the canonical mutation API. Native Settings keeps it as separately confirmed actions because detailed telemetry may retain sensitive request content; its default/effective/source appears in the same provenance table. Reset is a separately confirmed canonical reset action. No other configuration field is editable here: backend validation intentionally leaves most config feature-specific and extensible, so exposing arbitrary fields would exceed the canonical operator allowlist. Secrets, hardware/resource tuning, server limits, model/provider internals, paths and credentials remain unsupported by this Settings form. The source contract is covered by a focused Rust regression; actual Settings interaction and platform accessibility remain unverified.

### PR #11/#12 canonicality check

GitHub API snapshot on 2026-11-29: PR #11 is open, draft, unmerged, based on `master` at `8fa0dbf3`; its head is `d5624685a296f4ae7aec656385c8d4f2878ba941`. PR #12 is open, draft, unmerged, based on the same `master` SHA; its head is `8944f52ce0d2782c0258ebb6f2db9fa0a584a2cb`. Neither is canonical code at this snapshot, so neither branch was merged or copied into PR #10. PR #12's description claims native Work Center and dashboard retirement, but that claim is not evidence that its branch is present in current master or PR #10. Recheck current merge/head ancestry before any later integration.

## UX scenario evidence — 2026-11-29

The candidate builds successfully and targeted native tests cover appearance persistence, Hub status distinctions, per-view state restoration/eviction, request+scope fencing, navigation during work, close behavior, and retained results. These checks do not replace actual UI observation.

| Scenario | Status | Evidence |
|---|---|---|
| First launch with no selected repository; online/offline/unknown Hub | Online Linux entry screen visually verified; offline/unknown logic tested | Actual release window showed project onboarding and unavailable metrics without invented zeroes; complete offline first-run interaction remains open |
| Home → Projects → Work; preserve per-view filters and selections | Core Linux navigation and task-draft return verified | Native project picker and command search were used; a changed plan-task title survived navigation to Plans and back, saved through the real bridge, and remained after F5; complete filter/selection matrix remains open |
| Knowledge → task handoff → reviewed publication → resume → read back task | Core Linux native journey verified | Real Hub publication and task creation returned confirmed outcomes; checking the created task showed its goal and current state. Both panels render without duplicate widget IDs. The latest window verified distinct labels for same-title tasks and a resumed task's preview updating its original handoff at the reviewed revision. Two complete HTTP/CLI cycles separately verified saved ancestry and revision continuity |
| F5 while the same view read is still running | Native repeated refresh completed; scheduling regression tested | Real F5 input returned a fresh Overview response. Focused egui-event tests prove one coalesced follow-up after the matching read, no parallel duplicate, and cancellation on context change, mutation, failure or unknown result. Full subsequent Linux and Intel macOS CI smoke remains required |
| Change repository while a request is active; no old-scope data displayed | Logic tested; UI NOT VERIFIED | `root_scope_change_discards_cached_view_payloads_and_fences_late_results`; no screenshot |
| Distinct operations overlap; late result remains inspectable without IDs/raw JSON | Targeted tests passed; UI NOT VERIFIED | `ui_async_*` and `retained_result_tests`; no screenshot |
| Light/Dark/System selection survives restart and follows system preference | Light/Dark visually verified; preference conversion tested | Both appearances inspected in a real Linux window; full restart/system-preference matrix remains open |
| Keyboard/screen-reader path, resize, large lists, long run and minimized state | Linux keyboard navigation and resize verified; remaining paths open | Ctrl/Cmd+K view search, project picker, 800×500 and 1200×760 layouts inspected; OS screen readers, large-inventory and candidate-bound long/minimized measurements remain separate gates |

The earlier Windows Computer Use attempt returned `GetCursorPos failed: Access is denied. (0x80070005)` and did not expose the target window. That remains a limitation of that Windows attempt. Later Linux native input was available and verified the subset recorded above; it does not replace physical Windows/macOS or OS screen-reader acceptance.

## Page-level parity matrix

"Partial" means a real implementation exists but not all fields, actions or
error semantics of the historical browser UI are covered. No row yet has full
parity and native runtime acceptance across its listed workflows.

| Dashboard page / workflow | Desktop location | Current coverage | Acceptance verification still required |
|---|---|---|---|
| Overview: live workload, health, metrics, hotspots | Overview, Hardware, GPU | Partial: endpoint snapshot, health, active API, scheduler queue/running, async job and work-order counts, request failure/rate/latency/queue-wait telemetry, duration plot, and dedicated hardware views. Overview reads the status snapshot; Hardware/GPU read canonical system/GPU telemetry and show CPU/GPU/NPU utilization where reported plus estimated RAM use. GPU also reads canonical owner-global reservation status and displays state, owner, generation, expiry, reaped/unknown reason; the desktop exposes no release control. Memory basis, freshness and unavailable/unknown values are explicit. Focused egui/AccessKit click regression confirms workload navigation stays locked during an in-progress operation. | Verify interaction in desktop runtime; compare cards, periods, health/warming/stale states and complete workload/hotspot drilldowns; GPU/CPU sensor availability varies by platform/provider |
| Requests: scheduler, active API, async jobs, work orders, history | Requests, Trace index | Partial native recent-request and trace tables with text search, status/action/time filters, sorting and reset; before/after event paging, metrics, opt-in stored content paging and redacted trace export, endpoint analytics; selected request ID opens Trace index filtered by exact request ID. Trace primary text also recursively redacts credential fields when the value itself contains serialized JSON. Async jobs now have explicit-root metadata inventory with state/action/time filters, stable sorting and paging; rows show ID, action, state, attempts, progress, timestamps, cancellation and error presence, plus linked task ID, without payload/result. Status/result/cancel remain available by exact ID. Work orders expose root-scoped metadata inventory with state filter, bounded paging, created/updated/state sorting, related task navigation, then status/get/cancel and confirmed continuation with answer. Recovery journal now has metadata-only state/action/age filters, stable paging and native page navigation; table includes timestamps, HTTP status and bounded detail, never request payload or response JSON. The journal read route excludes itself to avoid returning its in-progress row. Recovery row IDs survive the diagnostics projection only for this route. Focused journal/schema tests pass 11/11, route/mode/bridge/projection cases 22/22, recovery Rust cases 2/2, all-view render 1/1, and real desktop IPC→HTTP inventory acceptance passes 1/1 with the PR worktree `src` explicitly selected. Retry trace rows show the recorded attempt count; focused Rust regression passes 1/1. Trace redaction tests: 7 passed. The focused work-orchestrator module passes 89/89, including inventory, rollback, continuation, unknown-outcome and receipt gates; bridge and mode-policy checks pass. | Verify search, time presets, reset, paging, cancellation, continuation and job failures in desktop runtime. Manual retry is exposed only for known safe scheduler-queue-full review failures; automatic retries remain backend-owned and trace-visible. |
| Tasks: contracts, tasks, memory, incidents, run history, trace inspector, vision review, endpoint analytics | Tasks, Memory, Incidents, Knowledge | Partial scoped lists: task and incident GET require an explicit repository root; global `all`/`__all__` task aliases and rootless global inventory are rejected. Full canonical task-contract create/edit (goal, description, criteria, non-goals, constraints, risk, SLO, contract scope and session scope); create fields now link visible labels through AccessKit, including contract scope and risk profile. Inspect preloads only the exact selected task and revision. Edits require that inspected revision, owner-bound CAS and invalidate prior receipt mappings. Confirmation shows exact revision and contract. Also get/complete/fail/transition, verification completion gate, run history with retention gaps, task/session memory record and canonical incident `inventory`/`find`; inventory is root-scoped, while `find` still requires a non-empty query. The retired incident `list` and `record` actions remain rejected; incident GET requires a root and no longer maps `all`/`__all__` to global scope. Repository incident writes use versioned Knowledge preview/save. Focused incident/API regressions pass 21/21; broader incident contract/selector checks pass 75/75. Focused contract/security/bridge tests pass 47/47; focused task mutation preflight tests pass 101/101 and desktop contract check 1/1; the live multi-root HTTP/IPC roundtrip passes 1/1 (142.19 s). | Exercise task creation, contract revision and completion through native UI and receipt gate; verify memory, Knowledge incident preview/save, trajectories, trace and vision review |
| Coordination: plans, board, dependencies, locks, semaphore | Plans, Plan board, Semaphores, File leases, Worktrees | Partial native Kanban and verified progress, plan create/update and task edit/delete with expected revision, semaphore/lease/worktree actions and briefing | Scope isolation, revision conflict, board editing, semaphores, worktree release, lease owner checks |
| Projects & preprocessing | Projects | Partial searchable and sortable project inventory shows enabled/paused state, phase, measured progress, file/card/hash/RAG counts, progress age, waiting/error reason, and external-index status; opens exact project config and links the project root to plans, tasks, memory, incidents, worktrees, and endpoint analytics; register/reindex/pause/resume/unregister with explicit purge and global controls remain available. The desktop edits `exclude_paths`, `force_include_paths`, `model_profile`, typed `skip_phases` (`rag`, `call_graph`, `modules`), text/binary extensions, and optional maximum file size through the authenticated canonical endpoint after explicit confirmation and raw-file SHA-256 revision check; comments and unrelated TOML stay intact. Inventory renders at most 100 project entries per page, including when entries share a worktree group. Targeted project-config tests: 11 Python passed and 3 Rust passed; typed patch, dirty-refresh and AccessKit checks are included. Interactive navigation remains unverified. | Verify project navigation, missing roots, progress freshness, embedding/RAG availability, invalidation, and global controls |
| Commands | Commands, Approved actions, Worktrees | Partial running/recent command metadata, counters, blocked reasons, scoped worktree actions, and typed form backed by fixed approved-operation catalog; file/directory fields open native pickers; no free-form shell or executable input. Commands exposes a supervisor-status shortcut only when that named operation is present in the Hub's live fixed catalog. | Focused picker-kind and catalog-gated shortcut tests pass; verify file/folder selection, approved-action fields, broker outcomes and worktree actions in desktop runtime |
| Models & search | Search workspaces, Model configuration, Hardware, Overview, Ollama management, Benchmark | Partial: a redacted allowlisted configuration view lists model-role defaults, embedding/reranker preferences, provider enablement/fallback, cloud-vision preference and execution-profile values from `/api/config`; installed and resident inventory remain distinct. Ollama pull/delete use the configured backend; delete requires fresh exact non-resident status. Benchmark exposes hardware benchmark, built-in evaluation suite, prompt evaluation, drift evaluation, evaluation report/record and existing automatic/high route comparison. Runs are button-triggered; inference and telemetry writes require confirmation with exact input shown. Latest stored metrics stay separate from live model inventory. Focused benchmark/evaluation, install and release checks: 20 Python and 1 Rust pass. | Verify live configuration, inference routes, model residency, statistics, profile/cache/agent/route/token/latency metrics, eval history, benchmarks, Laya, embedding/rerank, RAG and optimization in native runtime |
| Search workspaces / index review | Search workspaces | Read-only inventory now requests server pages of 100 rows, shows the returned range and total, and labels search/review as current-page scoped; the unparameterized HTTP response keeps its existing canonical shape. Unknown availability stays unknown; review proposes no cleanup. | Focused paging API tests: 11 Python passed; RAG UI tests: 4 Rust passed. Interactive navigation/modal and large-database query latency remain unverified |
| Service health | Service health, Runtime health, Process sessions, Recent errors, Recovery journal, Maintenance, Diagnostics, toolbar | Partial bounded log tail with filtering/copy; Runtime health counters and circuit breakers; process-session table from the selected-scope metrics endpoint; recent errors expose server fingerprint and type; recovery journal; encrypted diagnostics export in Transfers; named maintenance operations | Interactive runtime smoke and actual service lifecycle across supported platforms |
| Updates | Updates | Explicit release check; install is shown only for an eligible `update_available` result from the current view, and confirmation includes the exact version and revision before the canonical update endpoint is called | Focused Rust request/candidate tests pass 3/3; payload transaction/install/update checks pass 31 with 1 Windows symlink-privilege skip. Rollback unit-tested; actual managed update launch, service restoration and interactive UI acceptance remain unverified |
| Settings | Settings — activity mode, Instruction compression, toolbar | Partial typed draft for the complete operator-override allowlist (hardware profile and supported boolean flags), path-free default/effective/source metadata, changed-key batch save, revision-fenced native save/reset/telemetry, activity mode, separate live telemetry mode, override reset; instruction stage, native manifest picker, side-by-side exact-byte review, digest-bound apply/restore | Verify roundtrip, server validation, redaction, persistence, reset/restart-required and partial failures; verify instruction workflow in native runtime |
| Transfers | Transfers | Partial bounded ZIP export/import and encrypted diagnostics export with returned password; byte progress reports through stderr IPC to the native status bar without changing the JSON response | Exercise file dialogs, progress and malformed/partial archive failures across platforms; cancellation is disabled after dispatch because server mutation outcome could become unknown |
| Activity | Activity | Partial bounded event snapshot and cursor-based replay/follow; sequence deduplication, reset/gap warnings and a process-local buffer; event-kind and text filters; record detail modal | Verify filtering, cursor resets, retention gaps, reconnect and detail interaction in desktop runtime |
| Global control menu | Toolbar + Service health | Partial: activity mode and telemetry controls in toolbar, five named confirmation-gated service-health maintenance actions, global preprocessing. Focused control contracts pass: telemetry mode, all named maintenance actions including stats purge, and global preprocessing pause/resume. | Verify consent/purge effects, diagnostic results and failure states in native runtime |
| Service unavailable | Toolbar | Explicit Start and unreachable state; no implicit autostart | Cold start, supervisor already warming, permission failure, timeout, restart failure, close during transition |
| Desktop and service independence | Window close | No stop on close; busy close blocked | Start/stop via CLI, externally stopped Hub, desktop relaunch, concurrent operations |
| Web UI cutover | HTTP server, packaging, CLI | Runtime disconnected in draft: old GET paths return JSON 404, UI mixin removed, package data excludes static assets, CLI launches desktop. HTML/TypeScript, frontend build and DOM-only tests deleted; no served fallback. Focused CLI launch/missing-binary and retired-route checks: 5 passed. | Complete equivalent native regression coverage; verify clean package and API/MCP compatibility |

## CLI entrypoint inventory

The following commands and options were extracted from the current
`tools/hubctl.py` argparse registry. Their native mappings are inventoried below;
runtime acceptance still appears as an open gate in the page matrix. Every
supported user or operator capability must map to a native page or bounded typed
operation catalog. Retired aliases have no compatibility path.

| CLI command | Candidate desktop surface | Verification / status |
|---|---|---|
| `status` | Toolbar + Overview | Controller present; run focused tests and real CLI/API integration |
| `start` | Start Hub | Controller present; run focused tests and real CLI/API integration |
| `stop` | Stop Hub | Controller present; run focused tests and real CLI/API integration |
| `restart` | Restart Hub | Controller present; run focused tests and real CLI/API integration |
| `watch` | Activity combines lightweight live service status with cursor-based events; optional one-second follow pauses while unfocused; manual replay is available | UI AccessKit and bridge tests cover reported values, unknown metrics and status endpoint failure; physical runtime and long-duration performance remain open. JSON-lines remains a CLI output format; native events are structured records |
| `desktop` | Native launcher | Current entry point; `dashboard` alias removed; verify launch and missing binary error |
| `service-status` | Service health | Implemented surface (not all flags); real integration and acceptance pending |
| `agent-state` | Tasks/Memory/Incidents plus storage inventory | Implemented surface (not all flags); real integration and acceptance pending |
| `cleanup` | Maintenance: cleanup agent state, inspect ports, optimize offline databases | Implemented surface (not all flags); real integration and acceptance pending |
| `clean` | Maintenance: clean build/cache files | Implemented surface (not all flags); real integration and acceptance pending |
| `generate` | Settings → Agent setup | Implemented surface (not all flags); real integration and acceptance pending |
| `tasks` | Scoped paged Tasks with mutations | Implemented surface (not all flags); real integration and acceptance pending |
| `plans` | Plans / Plan board with revision-aware actions | Explicit `--config` now overrides `LOCAL_AI_CONFIG` consistently; focused regression: 1 passed. Real live API integration and acceptance pending |
| `memory` | Scoped Memory list/record/delete; repository facts via Knowledge preview/save; confirmed bounded compaction via Approved actions | Task/session and other permitted Agent OS scopes use Memory; repository records use the versioned Knowledge workflow and cannot be written through Agent OS Memory. Compaction maps `--scope` and `--limit` through the fixed operator catalog; focused argv/confirmation test added |
| `doctor` | Diagnostics | Controller present; run focused tests and real CLI/API integration |
| `logs` | Service health log tail | Controller present; run focused tests and real CLI/API integration |
| `pause` | Activity mode selector; explicit confirmation | Implemented surface (not all flags); real integration and acceptance pending |
| `resume` | Activity mode selector; explicit confirmation | Implemented surface (not all flags); real integration and acceptance pending |
| `mode` | Activity mode selector | Controller present; run focused tests and real CLI/API integration |
| `caveman-compress` | Retired alias; its capability is provided by the staged instruction workflow below | Not in the current parser; focused CLI contract now asserts rejection. No compatibility alias is retained. |
| `compress-instructions` | Settings → Instruction compression: stage with configured-model default or model override, single selected root or explicit all-agent scan, optional `--staging-dir`; review, digest-bound apply and restore exact staged manifest | The same staging root now flows through stage/review/apply/restore and appears in confirmation. Targeted CLI/bridge/Rust checks recorded below; native runtime acceptance pending |
| `client` | Settings → Client integrations: status/detect/preview/inject/remove/config | Implemented surface (not all flags); real integration and acceptance pending |
| `knowledge` | Knowledge: typed catalog, query, audit, validation, mutations, batches, migration and handoff | Implemented surface (not all flags); real integration and acceptance pending |
| `changes` | Git Intelligence: snapshot summary/details/delta, exact hunk staging preview, verification manifest, sequence preview and publication | Native request builders preserve revisions, tree identity, exact preview digest and verification receipts; headless Rust and bridge contracts cover stale previews and argument edits. Physical cross-platform acceptance remains open. |
| `execution` | Tasks → Work Center and Plan execution: verified obligations, receipt history, independent critic review and published problem disposition | Native and bridge tests cover paged snapshots, explicit evidence types, scoped task/plan identity and defer/reject/resume/publish decisions. Physical cross-platform acceptance remains open. |

## CLI option contract crosswalk

This crosswalk covers every current argparse option. CLI presentation-only behavior is represented by native structured results; the desktop does not launch the terminal CLI for unrestricted input.

| CLI options | Native counterpart | Evidence and remaining acceptance |
|---|---|---|
| positional `action`, `sub_arg` | Dedicated pages for common operations; fixed typed operation catalog for administrative subcommands (`client`, `knowledge`, instruction manifests, storage inventory) | `tools/desktop_operator.py` allowlists operations and fields; verify each operation in native runtime |
| `--root`, `--config` | Selected installation/configuration and repository root in the toolbar; scope-bound requests carry the chosen root | Root-scoped bridge and configuration tests exist; installation/config switch and multi-root UI acceptance remain open |
| `--client`, `--dry-run`, `--apply` | Client integrations offers detected clients, read-only previews and confirmed writes; Knowledge writes are separate typed, revision-aware actions | Fixed client catalog and knowledge tests exist; operation-by-operation interactive acceptance remains open |
| `--install` | Agent setup checkbox controls deployment after generated artifacts are reviewed | Catalog exposes only the named deploy boolean; verify client destinations in runtime |
| `--all-agents`, `--model`, `--staging-dir` | Instruction Compression selects one repository or explicit all-agent scope, optional model and staging directory; the path is reused for manifest review/apply/restore | All-agent confirmation and staging-directory argv/bridge tests pass; folder selection and full lifecycle interaction remain open |
| `--manifest`, `--manifest-sha256` | Native manifest picker, exact-byte review, digest-bound apply/restore confirmation | Focused manifest bridge tests pass; interactive selection and conflict recovery remain open |
| `--task-id`, `--status`, `--complete`, `--fail`, `--reason` | Scoped Tasks list, exact task inspection, canonical transitions and verification gate | Task contract/preflight and completion tests exist; native end-to-end task acceptance remains open |
| `--critic-review`, `--problem-id` | Work Center independent critic review; Knowledge published problem selection and disposition | Scoped request builders and bridge contracts preserve the selected task/problem; completion remains receipt-gated. |
| `--verification-file`, `--rerun-checks`, `--hunk-id`, `--allow-mixed-staged`, `--expected-tree` | Git Intelligence editable verification manifest, explicit rerun choice, exact hunk selection and reviewed staged-tree binding | Verification argument editing is covered by a headless click regression; staging/publication uses backend preview digests and exact-tree receipts. |
| `--change-limit`, `--change-offset`, `--continuation-revision`, `--current-observation-revision`, `--continuation-token` | Git Intelligence bounded summary/details/delta page controls and retained snapshot cursors | Request builders retain cursor/revision pairs; scope and edited preview inputs invalidate old authority. |
| `--scope`, `--key`, `--compact` | Memory view filters exact permitted Agent OS scopes/keys; confirmed bounded compaction is a typed approved action | Memory filter/delete and compaction contracts have focused tests; live compaction remains unverified |
| `--query`, `--record-file`, `--expected-revision`, `--operation-id`, `--project-id`, `--knowledge-mode`, `--preview-digest`, `--include-historical-verification`, `--handoff-id`, `--base`, `--head`, repeatable `--changed-path`, `--finding-id`, `--subject-digest`, `--decision` | Knowledge view and typed operations cover catalog/query/diff/impact, validated save/review/batch workflows, remediation and portable handoffs | Fixed catalog rejects unknown fields; targeted contract tests exist; interactive operation-by-operation and live authorization acceptance remain open |
| `--limit` | Bounded page-size controls on native lists and reports | UI-specific bounds preserve server maximums; verify large-result rendering and paging on supported platforms |
| `--vacuum`, `--ports` | Confirmed offline database optimization; read-only listener inspection through Maintenance | Named operations are in the fixed catalog; live permission/error acceptance remains open |
| `-f` / `--follow` | Service Health has opt-in log following while focused; event follow is separately opt-in and pauses when hidden | Focus behavior has Rust regression coverage; real-time runtime behavior remains open |
| `--json` | Structured adapter responses feed typed tables and the inspector; raw fields remain available for diagnostics | Adapter output limits and parsing are covered; complete per-command presentation parity remains open |
| `--no-auto-start` | Fixed desktop policy never implicitly starts the Hub; lifecycle controls are explicit | Bridge commands append `--no-auto-start`; cold-start and supervisor runtime acceptance remain open |
| `watch` terminal loop | Focused native health polling and opt-in event stream | Equivalent status visibility exists; terminal refresh cadence and shutdown behavior are not copied as CLI presentation |
| `caveman-compress` | Historical alias retired; staged instruction workflow is `compress-instructions` | Current parser rejection is tested; no compatibility alias remains |

## Static dashboard control inventory

Extracted from the literal controls in the historical `dashboard.html`. A fresh
parse of `dacc0525^:src/local_ai_hub/ui_static/dashboard.html` found 129 unique
IDs across buttons, inputs, selects, text areas, disclosure controls and
dialogs; all 129 appear in this table. This closes the static-ID inventory gap.
It does not prove behavior parity: each row still needs its stated native
behavior/error evidence. The historical TypeScript templates now have a separate
60-ID inventory below; native interaction parity remains unverified.

| Existing control ID | Label | Verification |
|---|---|---|
| `detailedTelemetryToggle` | Detailed telemetry: Off | Settings offers Telemetry off/minimal/detailed through confirmed `/api/config/update`; focused bridge tests cover all three modes and confirmation. Interactive selection and resulting retention display remain unverified. |
| `purgeDebugTracesBtn` | Purge detailed traces | Maintenance uses the fixed `/api/debug-traces/purge` action with confirmation; named maintenance route mapping is covered by the focused bridge test. Interactive confirmation/result remains unverified. |
| `optDbBtn` | Optimize databases | Maintenance uses the fixed offline-database operation; bridge mapping and success/error handling are covered. Interactive confirmation/result remains unverified. |
| `doctorBtn` | Run diagnostics | Diagnostics posts `/api/doctor` and preserves failed checks; focused bridge test passes. Interactive result rendering remains unverified. |
| `pauseEvents` | Pause live events | Native toolbar checkbox “Follow live SSE while focused”; focused Rust test verifies opt-in and unfocused pause, interactive click still needs runtime acceptance |
| `activityModeActive` | Active | Top toolbar mode selector; fixed `mode active` dispatch is confirmation-gated and tested with the other accepted modes. Interactive transition remains unverified. |
| `activityModeGaming` | Gaming | Top toolbar mode selector; fixed `mode gaming` dispatch is confirmation-gated and tested with the other accepted modes. Interactive transition remains unverified. |
| `activityModeMaintenance` | Maintenance | Top toolbar mode selector; fixed `mode maintenance` dispatch is confirmation-gated and tested with the other accepted modes. Interactive transition remains unverified. |
| `activityModePreprocessing` | Preprocessing | Top toolbar mode selector; fixed `mode preprocessing` dispatch is confirmation-gated and tested with the other accepted modes. Interactive transition remains unverified. |
| `prepToggle` | Pause preprocessing | Projects provides per-project and global pause/resume; bridge sends only fixed `/api/preprocess` actions and requires confirmation. Focused pause/resume tests pass; interactive state refresh remains unverified. |
| `purgeCacheBtn` | Purge expired cache | Maintenance sends fixed `/api/maintenance/purge_cache` with the seven-day window; bridge mapping and failure handling are covered. Interactive confirmation/result remains unverified. |
| `purgeStatsBtn` | Purge all statistics | Endpoint analytics reset requires explicit repository or global scope; focused tests verify both exact payloads and confirmation. Interactive result remains unverified. |
| `overviewHealthAction` | Open details | Overview's **Health and dependencies** drilldown opens native Runtime health; destination coverage is in `overview_workload_drilldowns_resolve_to_existing_native_views`. Actual click remains unverified. |
| `pricingProfileSelect` | Cloud pricing profile | Native **Recorded token efficiency** uses the Hub-reported pricing catalog and server-calculated strict-minimum/realistic estimates. Selection persists as a desktop preference and never changes Hub configuration; incomplete accounting stays unknown. Focused telemetry and Rust persistence tests cover calculations and saved choice; interactive selection remains unverified. |
| `sloScope` | Metrics period | Native toolbar selects **Since restart** or **Last 30 days** and reloads the corresponding process/window snapshot; period labels preserve the server scope. Interactive selection remains unverified. |
| `eventSeverity`, `eventSource` | Activity severity and source filters | Agent event stream restores the historical failure/warning/success/info classification and case-insensitive agent/kind/type/action/stage/model search. Targeted Rust filter test passes; interactive filtering remains unverified. |
| `projectSearch` | Project search | Projects search name, root, activity and phase. |
| `projectFilter` | Project status | Projects filters running, waiting, error, paused and ready states using the historical priority rules; focused state test passes. |
| `projectSort` | Project sort | Projects supports operational priority, name, measured progress and recent activity; unmeasured progress sorts after measured values. Focused sort test passes. |
| `projectGroupWorktrees` | Group worktrees | Native Projects groups entries by server-reported Git common directory, prioritizes the operationally highest state, and keeps every checkout's controls available. The toggle can show separate entries. `group_project_rows` has focused Rust coverage; interactive grouping remains unverified. |
| `bundleFile`, `bundleTargetRoot` | Bundle import file and target root | Transfers uses the native ZIP picker; toolbar supplies repository scope. Interactive picker/result remains unverified. |
| `cfgFeatDashboard` | Retired dashboard feature toggle | No native toggle or runtime compatibility path. Updater removes the retired key once; current config rejects it. Migration and rejection tests cover the cutover. |
| `requestHistoryReset` | Reset | Requests → Reset filters clears search/status/action/time, restores created-at descending order, resets the before-cursor, and refreshes. Focused Rust state test passes 1/1; interactive click remains unverified. |
| `agentOsRefresh` | ↻ Refresh | Native **Load / refresh** button and F5 reload the selected view. Exact screen data contracts have focused tests; keyboard/button interaction itself remains unverified. |
| `agentOsCleanup` | 🧹 Cleanup stale state | Maintenance maps this name to the fixed `/api/agent-state/cleanup` action; focused bridge coverage verifies route and failed-result handling. Interactive result remains unverified. |
| `subtabTasks` | Tasks &amp; Contracts | Native left-navigation **Tasks** page and Tasks view selector; task destination is covered by the Rust native-view map. Interactive selection remains unverified. |
| `subtabMemory` | Memory &amp; Facts | Native left-navigation **Tasks** page and Memory view selector; scope-aware Memory view replaces the old subtab. Interactive selection remains unverified. |
| `subtabIncidents` | Incidents &amp; lessons | Native left-navigation **Tasks** page and Incidents view selector; repository writes go through Knowledge preview/save, with legacy direct-record action rejected. Interactive selection remains unverified. |
| `subtabTrajectories` | Run history | Native **Run history** view; repository-scoped event inspection, cursor paging and next-page control replace the old trajectory subtab. Interactive selection remains unverified. |
| `subtabEndpointStatsJump` | 📊 Endpoint &amp; MCP Analytics ↓ | Native **Requests → Endpoint analytics** view selector; the old cross-page jump is not retained. View exists in the native destination map; interactive navigation remains unverified. |
| `agentOsCreateTaskBtn` | + Create Task | Native Tasks **Create task contract** form; canonical nested payload, field validation and explicit confirmation are implemented. Rust payload test: `task_creation_sends_canonical_nested_contract`; actual click remains unverified. |
| `agentOsTasksMore` | Load next tasks | Native Tasks **Next page / Previous page** use server `has_more` and advancing `next_offset`; filter and root changes reset paging. Interactive paging remains unverified. |
| `agentOsRecordMemBtn` | + Record Memory | Native Memory form writes only supported explicit scopes; repository facts use Knowledge preview/save. Desktop guards and live HTTP/IPC memory roundtrip are covered; interactive result remains unverified. |
| `agentOsRecordIncBtn` | + Record incident | Removed as direct legacy write. Native Incidents view routes repository writes through Knowledge preview/save; the desktop rejects the retired `incident` operation, and HTTP rejects unversioned `record`. Focused desktop and incident API regressions are green; interactive Knowledge save remains open. |
| `trajRefreshBtn` | ↻ Refresh Run History | Native **Load / refresh** and F5 reload the selected Run history view; event cursor controls remain scoped to selected task/root. Interactive refresh remains unverified. |
| `visionReviewOpen` | Frontend vision review | Native Tasks navigation opens **Vision review**, with PNG/JPEG path entry and OS file picker. Submission stays opt-in; inspected digest is bound to the exact path and bytes. Focused inspection checks pass 5/5; interactive picker remains unverified. |
| `traceRefresh` | Refresh | Native **Load / refresh** and F5 reload the selected Trace index; bounded trace filters and paging remain available. Interactive refresh remains unverified. |
| `epStatsRefreshBtn` | ↻ Obnovit | Native **Load / refresh** and F5 reload Endpoint analytics snapshot. Interactive refresh remains unverified. |
| `epStatsTypeSelect` | Type filter | Native Endpoint analytics **All types / HTTP endpoints / MCP tools** selector; `endpoint_type_matches` has focused Rust coverage. Interactive filtering remains unverified. |
| `epStatsResetBtn` | Resetovat | Native **Reset selected statistics** requires explicit confirmation and exact repository/global scope; focused bridge and loopback tests cover payload and isolation. Interactive confirmation remains unverified. |
| `epScopeActive` | Aktivní (0) | Native Endpoint analytics scope selector includes `active`; route rendering and telemetry scope need interactive acceptance. |
| `epScopeAll` | Všechny (0) | Native Endpoint analytics scope selector includes `all`; route rendering and telemetry scope need interactive acceptance. |
| `epScopeUnused` | Nepoužité (0) | Native Endpoint analytics scope selector includes `unused`; route rendering and telemetry scope need interactive acceptance. |
| `subtabCoordBoard` | Project Board (Kanban) | Native Work → **Plan board** shows bounded status columns, readable task cards and verified-completion progress. Actual Linux navigation, card selection, semantic details and edit entry were verified; both 800×500 and 1200×760 layouts were inspected. |
| `subtabCoordSemaphores` | Resource Semaphores | Native Coordination → **Semaphores** provides exact name/owner/capacity fields and confirmed acquire/release; interactive navigation remains unverified. |
| `subtabCoordPlanProgress` | Plan Progress | Native **Plan board** shows total, declared-done and verified-done counts with progress bar; no separate duplicate screen. Interactive acceptance remains unverified. |
| `subtabCoordBriefing` | Session Briefing | Native Coordination → **Session briefing** loads repository-scoped board/plans/active-task summary and marks partial responses. Interactive navigation remains unverified. |
| `coordNewPlanBtn` | + New Plan | Native Plans → **Create new plan or task** sends the exact repository root and asks confirmation before create. Real two-root create/read acceptance exists; interactive form remains unverified. |
| `coordEditPlanBtn` | Edit Plan | Native Plans loads the exact plan/task revision before editing; save requires that revision and confirmation. Actual Linux task-title editing, draft retention across navigation, confirmed save and persisted title after refresh passed. Interactive conflict presentation remains unverified. |
| `coordNewCardBtn` | + Add Task | Native Plans → **Add plan task** generates the internal task identity and uses the observed plan revision. Typed title, criteria, constraints, dependencies and specification references are reviewed before submission. Backend and two-root HTTP/IPC acceptance cover operation; complete interactive creation acceptance remains open. |
| `coordRefreshBoardBtn` | ↻ Refresh Board | Native **Refresh** and F5 reload the selected root-scoped board with current plan filter. Actual Linux refresh retained the saved task title; the full filter combination matrix remains open. |
| `coordCompactBtn` | ▤ Compact (On) | Native Plan board **Compact cards** defaults on; toggle narrows columns/cards, shortens titles and reduces vertical spacing. Focused Rust density test passes 1/1; clicking remains unverified. |
| `coordAcquireSemBtn` | + Acquire Semaphore | Native Semaphores **Acquire** requires exact owner/name/capacity and explicit confirmation; bridge validates acquired lease. Focused bridge coverage exists; interactive outcome remains unverified. |
| `coordRefreshSemBtn` | ↻ Refresh | Native **Load / refresh** and F5 reload semaphore inventory; interactive refresh remains unverified. |
| `coordRefreshPlanProgressBtn` | ↻ Refresh | Native **Load / refresh** reloads Plan board counts and verified progress from the same scoped response. Interactive refresh remains unverified. |
| `coordGenerateBriefingBtn` | ⚡ Generate Session Briefing | Native **Load / refresh** calls root-scoped `session_briefing` and renders board summary, plan preview, warnings and partial state. Focused bridge and live multi-root acceptance exist; interactive result remains unverified. |
| `prepAllToggle` | Pause all projects | Projects exposes confirmation-gated **Pause all** / **Resume all** actions through the canonical global preprocessing endpoint. `test_global_preprocess_pause_and_resume_use_canonical_actions` covers both payloads; interactive state refresh remains unverified. |
| `regProjectBtn` | + Register | Projects exposes confirmation-gated **Register** for the selected explicit repository root; bridge sends the canonical `/api/preprocess` `register` action. `test_project_register_requires_confirmation_and_uses_explicit_root` covers the payload. Interactive completion and error states remain unverified. |
| `cleanMissingBtn` | 🧹 Clean missing | Projects → **Cleanup missing** runs confirmed `cleanup_deleted`; focused bridge test verifies the exact `/api/preprocess` action and rejects missing confirmation/unknown actions. Native dialog interaction remains unverified. |
| `refreshWorktreesBtn` | ↻ Refresh Worktrees | Native Commands/Coordination → **Worktrees** uses Load / refresh and F5 for the selected repository root; bridge inventory regression passes. Interactive navigation remains unverified. |
| `pruneWorktreesBtn` | 🧹 Prune Stale Worktrees | Native Worktrees → **Prune stale worktrees** asks for confirmation and sends only the selected repository root; focused confirmation/payload regression passes. |
| `residentInventoryRefresh` | Refresh resident inventory | Native Models & search → **Resident inventory** loads root-independent process status and loaded-model details; it labels stale snapshots and unavailable inventory as **Stale**/**Unknown** rather than inventing an empty result. Focused Rust test covers stale/unknown/empty states. |
| `diagramVisionReviewOpen` | Review raster with vision | Native **Vision review** accepts selected PNG/JPEG files and checks decoded format, dimensions, size and content hash before showing the explicit transmission confirmation. |
| `ragWorkspaceReviewBtn` | Review indexes | Native read-only modal shows the exact reported workspace rows; unknown stays unknown and no cleanup is proposed or performed; focused Rust regression passes |
| `ragWorkspaceSearch` | Search RAG workspaces | Native **Search response** filters the bounded workspace inventory, including identity, root, state and model fields; interactive filtering remains unverified. |
| `ragWorkspaceStateFilter` | Workspace root availability | Native **Search workspaces** filters server-reported `available`/`missing`, derived `unverified`, or `unknown`; focused workspace Rust tests pass 3/3 and missing is never inferred from no verification. |
| `ragWorkspaceReview` | Index review disclosure | Native **Review indexes** opens a read-only detail modal over the same response; no cleanup is proposed. Focused Rust inventory/review checks pass; interaction remains unverified. |
| `agentOsRepoSelect`, `agentOsRoot` | Agent OS repository scope | Native repository-root field scopes Agent OS views; Projects can select a registered root through **Inspect configuration**. Interactive root selection remains unverified. |
| `agentOsSearch` | Agent OS search | Native **Search response** filters the currently loaded bounded page; Memory and Incidents also have server-side query fields. Interactive search remains unverified. |
| `agentOsTaskStatus` | Agent OS task status | Native Tasks and Run history expose server-side status filters; focused task-page request tests cover filters, interactive selection remains unverified. |
| `agentOsMemSearch`, `agentOsMemScope`, `agentOsMemKind` | Memory search and filters | Native Memory exposes server query, exact scope identity, key, status, scope and kind controls. Bridge and memory tests cover request scoping; interactive filtering remains unverified. |
| `agentOsIncSearch`, `agentOsIncFilter` | Incident search and status | Native Incidents exposes negative-knowledge search and status filtering; focused bridge tests cover canonical scoped search, interactive filtering remains unverified. |
| `arenaPromptInput` | Arena comparison prompt | Native Benchmark uses the same bounded prompt for explicit `auto` and `high` route comparison; confirmation binds the prompt and selected limits. Focused confirmation test passes; live inference remains unverified. |
| `cfgProfile`, `cfgFeatStatus`, `cfgFeatRepo`, `cfgFeatTasks`, `cfgFeatRag`, `cfgFeatCommands`, `cfgFeatCoord`, `cfgFeatArtifacts`, `cfgFeatAgentOs`, `cfgFeatSubagents`, `cfgIntel`, `cfgPreprocess`, `cfgSerena` | Runtime configuration controls | Native Settings uses typed profile/feature fields, provenance, revision fencing and explicit review/save. `cfgFeatDashboard` is retired with the web UI. Focused settings contract tests pass; interactive save remains unverified. |
| `controlMenu` | Dashboard control menu | Native navigation and top-level activity-mode controls replace the web popover; no HTML menu or WebView route remains. Interactive navigation remains unverified. |
| `coordBoardRoot`, `coordBoardPlan`, `coordBoardSearch` | Project board scope and filters | Native Plan board uses the selected repository root, plan filter and server-side task search; focused plan/board HTTP acceptance covers scope and response. Interactive filtering remains unverified. |
| `coordBriefingAgentId` | Briefing agent label | Native Session briefing is bound to the selected repository and canonical server session. The old free-form ID only labeled the generated heading; that arbitrary presentation field is retired. |
| `detailedTelemetryConfirm` | Detailed telemetry risk confirmation | Native Settings requires an explicit confirmation before enabling full telemetry and names the sensitive retention risk. Focused settings bridge tests pass; interactive dialog remains unverified. |
| `diagnosticsExportDialog`, `diagnosticsExportPassword` | Encrypted archive password disclosure | Native export receipt keeps the password out of generic searchable rows; explicit reveal/copy controls expose it and navigation clears the receipt. Focused Rust secret-isolation test passes; interactive disclosure remains unverified. |
| `epStatsProjectSelect`, `epStatsSortSelect` | Endpoint analytics scope and sort | Native Endpoint analytics uses selected repository scope and explicit name/type/call/success/latency sort controls. Type filter has focused Rust coverage; interactive scope/sort remains unverified. |
| `logFilterInput`, `logLinesSelect` | Log search and page size | Native Service health filters the bounded tail with case-insensitive search and selects 100/250/500 lines; copy is explicit. Focused log-filter tests pass; live log tail remains unverified. |
| `requestHistorySearch`, `requestHistoryAction`, `requestHistoryStatus`, `requestHistoryPeriod` | Request history search and filters | Native Requests has loaded-page search, exact action, status and time-window filters with paging/reset. Focused predicate and paging tests pass; live retained telemetry remains unverified. |
| `traceKind` | Trace kind filter | Native Trace index filters API request or async-job traces and preserves the selected repository/request scope; interactive filtering remains unverified. |
| `trajSearch` | Task run search | Native Run history sends the server-side task query with status and repository scope. Interactive search remains unverified. |
| `visionScreenshot`, `visionPrompt`, `visionFindingId` | Vision review input and identity | Native Vision review uses a native image picker, prompt, and exact inspected-file SHA-256 receipt; the hidden frontend finding ID is not a trusted identity and is retired. Focused integrity tests pass; interactive review remains unverified. |
| `worktreeRoot` | Worktree repository root | Native Worktrees uses the selected repository-root field and reports exact scoped inventory; focused bridge inventory regression passes, interactive root selection remains unverified. |
| `arenaRunBtn` | Run comparison | Models & search → **Benchmark** asks confirmation, then runs the same prompt through named `auto` and `high` routes and displays both responses and elapsed time. Focused test verifies confirmation and exact two requests; wider benchmark/evaluation parity remains open. |
| `reliabilityAction` | Open failed request history | Native Overview link clears prior request filters, selects `failed`, resets paging and opens Requests; focused Rust regression passes |
| `diagnosticsExportBtn` | Download full support ZIP | Transfers → **Export encrypted diagnostics** uses the selected export destination, requires confirmation, and calls the canonical encrypted support export. Bridge tests cover valid ZIP and reject invalid archives; transfer progress now reaches the native status bar, while cancellation remains disabled after dispatch because the server result can be unknown. |
| `diagnosticsCopyPassword` | Copy password | Export receipt exposes the password only after explicit **Reveal archive password**; **Copy archive password** copies it directly. Rust regression confirms the secret is excluded from generic search rows. |
| `diagnosticsClosePassword` | Close | Uncheck **Reveal archive password** to hide the export password; navigating away invalidates the receipt. |
| `loadLogs` | Refresh | Service health → **Load / refresh** reloads diagnostics; focused window refresh remains available. Interactive refresh remains unverified. |
| `copyLogsBtn` | Copy | Service health filters the loaded log page and offers **Copy filtered logs** only when matches exist; Rust filter test covers case-insensitive matching and unavailable data. |
| `cfgSave` | Save overrides (restart required) | Native Settings edits only observed, allowlisted fields and submits changed values after confirmation; server validates the batch. Focused bridge and allowlist tests cover the contract; interactive persistence remains unverified. |
| `cfgReload` | Reload view | Native **Load / refresh** and F5 reload the current Settings snapshot and rebuild the typed draft. |
| `cfgReset` | Reset dashboard overrides | Settings → **Reset configuration overrides** asks confirmation and calls the canonical config reset operation; it does not expose arbitrary dashboard settings. |
| `bundleImport` | Import selected ZIP | Transfers → **Choose ZIP to import…** uses the OS file picker; import still requires the selected repository root and explicit confirmation. Archive validation is covered by focused bridge tests; interaction/cancellation remain unverified. |
| `modalClose` | Close | Native confirmation and record-detail windows use the window close control; mutation confirmation remains explicit and can be dismissed without submitting. |
| `visionReviewClose` | Close | Native navigation switches away from the Vision review page; no modal is opened. |
| `visionCaptureCurrentTab` | Capture current tab | Browser-tab capture is not part of the native desktop workflow; use the native local-image picker. This retires the dashboard-only capture control and avoids an implicit browser dependency. |
| `visionReviewSubmit` | Run vision review | Native **Inspect image locally** produces a SHA-256 receipt without sending bytes; **Run vision review** requires a prompt and explicit confirmation, re-reads and revalidates the file, rejects changed bytes, then sends the exact inspected image. A successful response exposes **Open related request trace**, filtered by the exact bounded server request ID. Focused bridge and Rust request-ID tests cover integrity, confirmation and link validation. |
| `taskCriteriaRefresh` | Refresh status | Tasks → **Check completion receipts** reloads the selected task’s server-side completion gate; **Inspect task contract** reloads the exact current revision. |
| `trajEventPager` | ${trajectoryPageError?'Retry page':'Load next events'} | Run history → **Inspect run events** retries the current cursor; **Next event page** advances only to the returned `next_seq` and keeps the selected repository/task stream. |
| `confirmDeleteProjectBtn` | Confirm Unregister / Purge | Projects → **Unregister and purge project data** opens the shared exact-payload confirmation before the canonical project action. Focused bridge tests cover purge flag and confirmation. |
| `confirmCleanMissingBtn` | 🧹 Prune Missing Projects | The native confirmation submits only `cleanup_deleted`; focused bridge regression passes. Interactive error presentation remains unverified. |
| `confirmConfigReset` | Reset overrides | Confirmation window submits only the already reviewed native configuration reset request; closing the window cancels it. |
| `confirmControlAction` | ${esc(details.title)} | All native mutations use **Confirm operation**, which shows the exact target/settings/approved parameters; Cancel or Escape closes without submitting. |
| `workReset` | Reset | Work orders → **Reset filters** clears status/cursor and restores default page size and sort. Focused Rust reset-state test passes. |
| `traceTableReset` | Reset | Trace index → **Reset** clears query, kind/state/action/request filters, duration and sort, resets cursor, then reloads. |

## TypeScript-generated control inventory

A fresh scan of the 20 historical TypeScript modules found 188 literal
interactive markup occurrences and 60 unique control IDs. Eight IDs already
have rows above; the remaining 52 are crosswalked here. This is source inventory
evidence, not proof of native click/keyboard parity. The static HTML ID count
above excludes controls created from these TypeScript templates.

| Historical generated control IDs | Native surface | Current coverage and open verification |
|---|---|---|
| `newPlanTitle`, `newPlanId`, `newPlanDescription`, `editPlanTitle`, `editPlanDescription` | Plans / Plan board | Native typed create/edit fields in `desktop/src/views/coordination.rs`; exact plan ID and revision fences are enforced by the bridge. Contract and live HTTP test modules exist; interactive editing remains open. |
| `newCardTitle`, `newCardDescription`, `newCardStatus`, `newCardOwner`, `newCardNextAction`, `newCardAcceptance`, `editTaskStatus`, `editTaskTitle`, `editTaskDescription`, `editTaskOwner`, `editTaskNextAction`, `editTaskBlocker`, `editTaskAcceptance` | Plan task create/edit | Native draft editor and create/edit actions use the current observed plan revision. Contract and HTTP acceptance tests exist; interactive editing remains open. |
| `newSemName`, `newSemOwner`, `newSemCapacity`, `newSemTtl`, `newSemTimeout` | Semaphores | Native form now preserves capacity, TTL 1–3600 seconds, and wait timeout 0–600 seconds. Targeted bridge tests passed 10/10; Rust request-shape test passed 1/1. Interactive acquisition remains open. |
| `regProjRoot`, `regProjForce`, `delOpt1`, `delOpt2` | Projects | Native registration, explicit force, unregister and purge choices are scoped to the selected project operation. Bridge tests exist; interactive file/path acceptance remains open. |
| `taskTransStatus`, `failTaskReason`, `newTaskRoot`, `newTaskGoal`, `newTaskCriteria`, `newTaskScope`, `newTaskRisk` | Agent OS Tasks | Native task contract form exposes scope, goal, criteria, risk and scoped transitions/failure. Payload and mutation tests exist; interactive form acceptance remains open. |
| `newMemKey`, `newMemVal`, `newMemScope`, `newMemKind`, `newMemTaskId` | Memory / Knowledge | Native memory form is scope-bound; repository knowledge writes use the versioned Knowledge workflow. Worktree writes remain fail-closed without verified scope. Contract tests exist; interactive form acceptance remains open. |
| `newIncClass`, `newIncMsg`, `newIncCause`, `newIncFix` | Incidents / Knowledge | Added a dedicated repository incident form with operation/error class, redacted description, root cause, verified fix, resolution and confidence. Preview/save go through the existing local-owner authorization and exact Knowledge revision/digest contract. Targeted incident bridge/helper cases passed 9/9; Knowledge preview/save passed 1/1. Interactive acceptance remains open. |
| `traceHistorySearch`, `traceHistoryState`, `requestHistorySort`, `workSearch`, `workState`, `traceTableSearch`, `traceTableState`, `traceTableSort`, `traceTechnicalDetails` | Requests, Work orders, Trace | Native typed filters, sort, and technical-detail disclosure are present in the corresponding views. State regressions exist; interactive filter behavior remains open. |

The eight generated IDs already represented in the static table are
`confirmCleanMissingBtn`, `confirmConfigReset`, `confirmControlAction`,
`confirmDeleteProjectBtn`, `taskCriteriaRefresh`, `traceTableReset`,
`trajEventPager`, and `workReset`.

Inline handler names found in HTML (including generated templates):
`$`, `checkTaskCompletionGate`, `completeTaskAction`, `confirmCleanMissing`, `confirmDeleteProject`, `copyText`, `deleteMemoryAction`, `deletePlanTask`, `deleteProjectDialog`, `editPlanTask`, `executeCleanupAction`, `exportBundle`, `openDoctorModal`, `openTaskById`, `openTrace`, `pollStatus`, `projectAction`, `quickAcquireSem`, `releaseLeaseAction`, `releaseSemaphore`, `requestFrontendVisionRepair`, `setEpTableSort`, `setPreprocessing`, `showFailTaskInput`, `submitFailTask`, `toggleCardCompact`, `transitionTaskAction`.

## Literal API references in dashboard HTML

The desktop consumes only fixed/named operations in `VIEWS` and `MAINTENANCE`
from `tools/desktop.py`, with operation routing isolated in
`tools/desktop_dispatch.py`. Activity/trace, coordination, Agent OS/Knowledge,
and model/evaluation operations live in focused `desktop_dispatch_*` modules;
checked HTTP and transfer helpers remain in the bridge module. Other API routes
must be inventoried with their schemas, auth, scope, payload, responses,
binary/SSE contracts and callers. Preserve backend routes unless proven
presentation-only.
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
confirmation at the response boundary. Earlier Rust/bridge CI succeeded on revisions 15ddb42 and a2c30d2; current revision after cutover and native table changes is not verified. Local direct Git checkout still fails DNS; no local Cargo. Linux artifact from a2c30d2 was downloaded and checked with ldd: GLIBC_2.43 required and unavailable locally. New pinned Linux build/smoke test is pending.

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

Performance measurement: not yet available. The first actual Linux artifact failed loader compatibility before window creation; the pinned CI baseline and Xvfb smoke script address this failure and collect real measurements. The environment has no repository
checkout (DNS failure to GitHub) or interactive target desktop/service.
On Windows and Linux, measure cold/warm first-window and first-ready latency
using monotonic timestamps, and record desktop process RSS/private memory and
CPU delta over a 60-second idle sample with Hub stopped and running. Measure
service and desktop independently; repeat at least three times and report
actual results plus hardware/OS/Rust/eframe/Python versions. No threshold claimed.

## Remaining acceptance gates

- Full parity against HTML, dashboard TypeScript and Python/HTTP routes and CLI
  registries, including dynamically rendered controls.
- Complete native typed screens, remaining forms, action-specific errors, paging, searches, charts,
  cancellation, config and transfer handling, packaging/launchers.
- Verify authentication and scope with real configured clients, API/MCP
  compatibility, offline/online lifecycle, accessibility, and resource usage.
- Complete physical removal of legacy HTML/TypeScript/build/test references only after equivalent native behavior tests exist. Draft HTTP cutover already disables the routes and excludes assets from packaging; keep PR draft until full parity and verification. Preserve HTTP API/MCP.

## Current cutover blockers

- Legacy dashboard sources and frontend build references were physically deleted; DOM-only tests were retired and mixed tests migrated to preserve backend assertions. Native behavior coverage is not yet equivalent to the historical browser suite. The old implementation and tests remain available in Git history.
- Native flows now exist for update checking/install confirmation, vision review, typed settings, live events, trace/history linking and approved command/agent operations; operation-by-operation interactive acceptance remains open. Managed update execution/rollback, complete packaging and service lifecycle still require verification. Existing backend endpoints remain intact; do not weaken auth or remove backend tests to force a green suite.
- Current head has not passed the full targeted CI after these changes; no full service lifecycle, API/MCP regression, or actual cross-platform runtime verification is available. Draft must not be merged as finished.

## Latest implementation evidence

- The branch was synchronized with master at `f8e8524` (merge `7dfa7fc`).
- The runtime cutover removes browser routes and the source cutover removes HTML/TypeScript and the frontend compiler. The AST cutover check exposed thirteen additional stale test imports; these were migrated in `747a34f`. Do not interpret this source migration as a passing test run.
- Native controls now include task paging, vision PNG/JPEG review, scoped SSE, typed settings, explicit local update confirmation, revision-aware plan actions, asynchronous work status/results/cancellation, memory/task enums, portable ZIP packaging and SHA-256-verified atomic binary installation.
- Previous native workflows succeeded at `15ddb42` and `a2c30d2` before the latest changes. Current head requires fresh full CI, Linux startup/idle metrics, Windows/macOS runtime acceptance, parity review and Cargo.lock. No verified completion claim.


## Implementation evidence, 2026-11-27

- CI-generated lockfile committed (`f016c71`); macOS build and bridge checks passed on `f74beef`. Earlier revision `9f186ee` passed Rust tests and builds on Windows/macOS and the Linux build, but the Linux runtime smoke failed. Xvfb diagnostics and dependencies were corrected; latest runtime and resource evidence remains pending.
- Operator catalog (`d205aa6`), release integration (`f93b19a`), trace/command/session UI (`b956d57`), and confirmation/headless hardening (`30ab53c`) are implementation evidence, not acceptance receipts.
- `master` was merged through `7c42227`. Existing master CI failures were confirmed independently; the invalid linter config, optional serializer typing, and selected stale fixtures were corrected without disabling the tests. Full CI and parity remain required before merge.


## Follow-up implementation and evidence (2026-11-27)

- Added scoped task run history, nonterminal task transitions and server completion receipts, explicit endpoint resets, project purge confirmation, observed-value settings drafts and changed-field batch saves.
- Added request filtering, scheduler queued/running records, recovery journal, trace server-side filters and bounded paging, token efficiency and circuit breaker summaries. Trace-index and run-event search use sanitized data.

Recovery journal now has a metadata-only inventory API with stable paging and native older/newer navigation. Request payloads and retained response bodies are excluded; the table includes creation/update time, HTTP status, and bounded detail.
- Desktop filters cover state, exact action and age. Focused checks: request-journal and closed HTTP payload tests 11/11; route, operational-mode and bridge cases 21/21; Rust journal cases 2/2; all-view offline render 1/1; targeted Clippy, Python compilation, cutover guard, formatting and diff checks passed. Full suites remain deferred until implementation completion.
- Recovery inventory is classified as an existing-job read: gaming mode permits it and maintenance mode blocks it. Request bodies and retained response bodies never enter inventory results.
- On 96a66b3, 264 focused Python tests passed. The new real HTTP/subprocess acceptance test subsequently failed on an incorrect positional assumption about unused endpoint rows; assertions now identify the exact recorded endpoint and check both roots before and after reset. Re-run required.
- A syntax error in the analytics column list was corrected in 9fbd6ed. Linux X11 runtime dependency correction is present; latest native matrix and resource measurements remain unverified.
- Parallel branch updates were preserved with expected-head leases. Full behavioral parity, lifecycle and installer acceptance, and release readiness remain gates; the PR stays draft.


## Latest native verification and follow-up

At `48c5722`, the [Native desktop workflow](https://github.com/Harfusha/local-ai-hub/actions/runs/45952403859) completed successfully across Windows, Linux, macOS ARM64 and macOS Intel. The bridge job passed 265 Python tests; Linux passed 21 Rust tests and the actual first-window/60-second idle runtime smoke under Xvfb with Hub absent. Reported first window: 0.310441 s; mean and peak RSS: 110,366,720 bytes (105.3 MiB); measured idle CPU: 0.0% of one core. This is one CI environment, not a hardware-independent performance guarantee or proof of online-service idle behavior. The main [CI workflow](https://github.com/Harfusha/local-ai-hub/actions/runs/45952403867) failed; scheduled integration runs on Windows 3.11/3.14 and Ubuntu 3.14 failed at collection because torch/Pillow were missing, while the platform cohort and critical coverage have other unresolved failures. Integration matrix entries marked successful but not scheduled are not passing full-suite evidence.

- `061ad1a`: repository/installation changes invalidate scoped selections, pending confirmations, continuation cursors and retained responses; navigation and repository edits are disabled during confirmation or installation selection.
- `4f5bd44`: explicit trace links from operational record details navigate to the existing bounded trace inspector. No request-ID-to-trace-ID guessing.
- `139b122`, `ca5c77e`, `46b223a`: dedicated native log-tail UI with 100/250/500-line selection, case-insensitive search, explicit clipboard copy, and a validated named bridge request. Python contract tests cover invalid limits, malformed responses, disabled diagnostics and no autostart. This restores the old log controls without serving HTML.
- These changes add targeted tests, not yet verified at the new head. Actual Windows/macOS window and lifecycle behavior, online idle resource measurements, comprehensive control parity, accessibility, main CI, and release acceptance remain incomplete. The local editing environment has no Cargo and cannot resolve github.com for a checkout; updates were made directly in this PR, not master or PR #11. Keep draft until evidence supports completion.


## Plan editing and main CI remediation

- [Native desktop at ec58849](https://github.com/Harfusha/local-ai-hub/actions/runs/45975426034) passed all four platform jobs and the bridge (277 Python tests). Linux ran 24 Rust tests and the Xvfb first-window/60-second idle smoke: 0.409865 s, mean RSS 110,592,000 bytes (105.47 MiB), 0.0% of one CPU core, Hub absent. This validates the previous scope/trace/log changes, not later edits.
- Main CI at ec58849 failed seven platform tests, two critical tests and three scheduled integration collections. The latter lacked Torch and Pillow. Unscheduled matrix rows are not full-suite receipts.
- Main CI changes: scheduler monitoring snapshots external state and cache metrics before locking its queue; real admission paths remain unchanged. Install CPU Torch/Pillow for scheduled integration suites rather than skipping their tests. Generated orchestrator test uses the actual generator; Antigravity current/legacy exact-hook recognition no longer aliases the same mutable configuration. Native-platform Devin paths and installed defaults are reflected in uninstall fixtures. MCP output contract failure retains a valid bounded correlation ID for diagnostic mode; budget/contract regressions exercise both configured diagnostic policies without changing the default projection.
- Plan and task editing now loads the complete canonical plan via the scoped `plan_get` operation. Drafts bind the exact plan ID, task ID and file revision and submit only changed fields, including criteria, next action, accountable role and blocker. Omitted and non-round-trippable criteria are preserved. Board cards are not full edit documents. Add-task uses a read preflight and the existing CAS revision, refuses existing IDs; no blind upsert resets a card. New bridge and Rust unit tests plus real HTTP/IPC plan isolation, stale revision and duplicate-ID acceptance scenarios cover these paths.
- New commits have not passed a final CI matrix; intermediate runs may be cancelled by newer pushes. The local environment still lacks Cargo and DNS resolution for a Git checkout. The active Hub planner is not available through this connection; no plan storage was edited. Full native parity, interactive Windows/macOS runtime and service lifecycle, online resource measurements, accessibility and signed installer/release acceptance remain incomplete. Do not treat this document or test additions as verification receipts. PR stays draft.


## Scoped operator workflows and follow-up verification

- At `06043c3`, [native CI](https://github.com/Harfusha/local-ai-hub/actions/runs/45979174741) passed the four Rust target jobs, including 26 Linux Rust tests and Linux Xvfb runtime smoke (first window 0.414 s, mean RSS 105.15 MiB, idle CPU 0.0% of one core, Hub absent). The bridge job passed 281 tests and failed one live plan fixture because its Git repositories had no HEAD. The [main workflow](https://github.com/Harfusha/local-ai-hub/actions/runs/45979174768) was superseded; its Linux Python 3.11 platform cohort recorded 584 passed, 13 skipped, two failed. These are not full green matrix receipts.
- Corrected real Git baseline setup, diagnostic correlation retention at the inner MCP contract boundary, and the standalone Antigravity uninstall fixture's explicit installation mode.
- Added bounded native telemetry timeline paging with cursor validation, correct POST doctor transport, typed diagnostic and timeline tables, and explicit project-to-configuration navigation. The historical project configuration view was read-only; no unsupported write endpoint was invented.
- Session briefing now uses the explicit repository root and allowed section names. The UI distinguishes bounded active-task previews and partial briefings. Memory search, creation and deletion use the selected scope and its exact identity; delete uses record ID instead of key. Unused memory text is not transmitted over IPC. Worktree memory deletion remains blocked by the server's verified-scope policy.
- File lease inventory is repository scoped. Release requires an exact observed owner and lease ID and checks positive released-row count; semaphore release requires the owner and actual release acknowledgment. Typed tables and selection use per-view identities rather than incidental trace/request IDs. Added regression tests for these transport and ownership contracts.
- These new commits require fresh CI. Actual online idle measurements, interactive Windows/macOS runtime and service lifecycle, accessibility, comprehensive historical control and CLI parity, and installer/release acceptance remain open. The PR remains draft. No local Cargo, GitHub checkout DNS or active Hub planner was available; no direct plan-store edits and no merge to master.


## Plan lifecycle, telemetry parity and online native smoke

- [Native CI at 44a76c3](https://github.com/Harfusha/local-ai-hub/actions/runs/45981310058) passed all four platform jobs, including 311 Python bridge tests and 28 Linux Rust tests. Linux first window: 0.104021 s; mean idle RSS 112,889,856 bytes (107.66 MiB); idle CPU 0.016667% of one core. Hub was absent.
- Main [CI at 44a76c3](https://github.com/Harfusha/local-ai-hub/actions/runs/45981310134): Linux 3.11 platform smoke 586 passed / 13 skipped; lint, typing and reported platform jobs passed. Critical regression cohort: 1120 passed / 6 skipped / one failed, the minimum context budget rejection lost its next-action guidance with diagnostics disabled. Scheduled full integration jobs were cancelled by newer pushes, not successful full-suite receipts.
- At the final MCP wire boundary, the specific context budget rejection now retains its actionable larger-budget instruction while fitting the actual response envelope, independently of diagnostic metadata. Exact artifact pointers take precedence; existing live MCP tests exercise both diagnostic modes. Fresh CI required.
- The desktop exposes canonical plan validation and revision-fenced archive, repository-wide board loading without a preselected card, and bounded server-side plan search and lifecycle filtering (including paused). Task create/edit/move/delete preflight checks exact revision and ID existence/absence, preventing accidental upserts. Expanded real two-root HTTP/IPC acceptance tests cover board loading, search, validation, stale archive, successful archive and isolation.
- Native runtime tables added for resident details, execution profiles, model/cache/agent/route statistics, and Laya capture. Laya summaries show reported advisory runtime, coverage, latency, category and baseline counts without manufacturing zero values. Metric scope and uncertain freshness are indicated; model comparison requires confirmation at both UI and IPC boundary.
- Long forms scroll independently of the response area; confirmation cannot replace an in-flight operation. Scope changes clear root-bound inputs. Failed operations invalidate stale snapshots and plan revisions.
- Linux smoke now supports an actual isolated online Hub, using the real LocalAIApp, ephemeral loopback port, temporary configuration/state, no inference or preprocessing, and a normal focused native window. It records first observed adapter readiness request, desktop-only CPU/RSS, sampled lower bounds for short-lived adapter children, and Hub readiness after desktop exit. CI runs both modes and uploads reports; no new measurement is claimed yet. Interactive Windows/macOS, full service supervisor start/stop/restart, accessibility, complete historical control/CLI parity and signed installer/release verification remain open.
- Direct checkout still fails DNS and Cargo is unavailable in the local editing environment. Active repository planner unavailable; no direct plan-store edits. Keep PR draft until new evidence supports acceptance.


## Native interaction hardening and transfer acceptance

- [Native CI at ed51d8a](https://github.com/Harfusha/local-ai-hub/actions/runs/45984018861): the bridge passed 325 tests; Windows and ARM64 macOS jobs succeeded. Intel macOS and main CI were superseded by subsequent pushes. Linux compiled and reached the X11 smoke, but the named window was observed before it was mapped and X_SetInputFocus returned BadMatch. The test now requires a viewable mapped window and retries focus within a bounded deadline; it still fails if focus cannot be established. No fresh online measurement is claimed.
- Navigation now discards selection, cursor, scope-dependent mutation input and configuration drafts rather than transferring them between views. Headless egui tests render all native views at minimum window size without an adapter, exercise navigation guards and worker failures, and verify archive password separation. These are native render/state tests, not interactive physical-device acceptance.
- The Tasks and Run history lists expose all canonical task statuses and 25/50/100/250-row pages. They use the reported next offset and a bounded back stack, invalidate old pages when filters change, reject malformed page metadata, and indicate incomplete bounded searches rather than guessing completeness.
- New live two-root HTTP/IPC cases exercise repository-scoped memory record, find, unauthorized cross-root delete, explicit confirmation, successful deletion and briefing. Timeline SQLite failure now reaches the existing retryable HTTP error boundary rather than masquerading as an empty terminal page. The unused unpaged timeline helper is removed; native history uses the canonical cursor-paged endpoint.
- ZIP import streams at most 64 KiB per read and announces a bounded Content-Length; short reads fail and growth cannot exceed the announced byte count. Validate ZIP signatures/central-directory markers without extracting content. Export requires a complete ZIP and removes invalid partial output. The encrypted support receipt does not put its password into generic search fields; reveal and copy are explicit. Server-side archive validation remains authoritative.
- Import and download byte counts now flow as bounded progress frames on adapter stderr; JSON response framing stays intact. Targeted transfer tests verify monotonic final counts and separate framing. No cancellation is offered after dispatch because an interrupted import/export can leave the server outcome unknown.
- Optional focused log following refreshes the bounded tail every five seconds and stops on navigation or error. It is not a gap-free stream. Ordinary successful reads no longer force an additional health-probe process; lifecycle operations still schedule a fresh probe.
- New tests and code require a completed CI run. Intermediate runs have been superseded by subsequent commits. Main critical regression, latest native matrix including real online smoke, real supervisor lifecycle, physical Windows/macOS interaction, accessibility, exhaustive CLI/historical UI equivalence and installer/release acceptance are not verified. The PR remains draft. Local Cargo, direct Git checkout DNS and active Hub planner are unavailable; no direct plan-store edits or merge.


## Memory and incident operations; real online Linux receipt

- [Native desktop at e217fe8](https://github.com/Harfusha/local-ai-hub/actions/runs/45985566845): all four platform builds/tests and the bridge passed (33 Rust tests per target, 339 Python tests). Linux mapped-window Xvfb smoke completed both offline and online. Offline first window 0.210276 s, desktop mean RSS 113,164,288 bytes, CPU 0.416666% of one core over 60 s. Online first window 0.107139 s, first adapter readiness request 0.568661 s, mean desktop RSS 111,034,368 bytes, CPU 4.466658% of one core over 60 s. Sampled bridge child CPU lower bound 0.83 s, sampled peak child RSS lower bound 45,084,672 bytes. Hub remained ready after desktop exit. These are single isolated software-rendered CI measurements, not physical-device or supervisor lifecycle acceptance.
- [Main CI at e217fe8](https://github.com/Harfusha/local-ai-hub/actions/runs/45985566755): Linux 3.11 platform cohort 586 passed / 13 skipped; lint and type checks passed. Critical cohort and full scheduled integrations were superseded. Windows 3.11 acceptance log revealed one failure in uninstall instruction cleanup due to missing canonical defaults in the temporary install fixture; corrected fixture without disabling the test.
- Native memory now supports exact scoped record retrieval, bounded key/text/status search and quarantine with a mandatory reason and positive identity/status receipt. Global promotion, worktree mutation and compaction are not exposed as unauthorized HTTP actions. The existing two-root HTTP/IPC acceptance test now checks cross-root rejection of get/quarantine and scoped quarantine search. Regression tests cover exact payload and malformed acknowledgements.
- Incident inventory supports server status filters and bounded results, separate negative-knowledge search and explicit recording of root cause and verified fix. A literal 'resolved' is not accepted as evidence of a fix. The bridge requires an actual incident receipt. Native tables keep provenance, record identity, confidence and reported resolution details visible.
- Removed the animated spinner from periodic health probes to avoid continuous GUI repaint while waiting. The next online measurement must verify the effect; no new CPU figure claimed.
- Latest commits need fresh verification. Complete historical UI/CLI parity, remaining critical/integration CI, real supervisor lifecycle, physical Windows/macOS interaction and accessibility, signed installer/release acceptance remain open. Local checkout/Cargo and the active planner are not available. PR remains draft; no direct plan-store writes or master merge.


## Task contracts, bounded IPC and owned supervisor lifecycle

- [Native desktop at 519150c](https://github.com/Harfusha/local-ai-hub/actions/runs/45986772510) passed all five jobs, including 358 Python bridge tests and 33 Rust tests on Linux. Linux isolated smoke: offline first window 1.978633 s, mean RSS 110,379,008 bytes, CPU 0.483332% of one core; online first window 0.211610 s, first readiness request 0.617146 s, mean RSS 109,264,896 bytes, CPU 0.516666% of one core, Hub ready after desktop exit. Compared with the preceding single online measurement (4.466658% CPU), the nonanimated probe is promising; the measurements are not a controlled hardware benchmark.
- [Main CI at 519150c](https://github.com/Harfusha/local-ai-hub/actions/runs/45986772228): all platform smoke jobs, lint, types and fast-contract passed. Critical regression tests: 1121 passed / 6 skipped; the coverage ratchet failed due to moved command broker and authorization implementations and shutdown coverage 8/12 versus 10/12. Scheduled full integrations were superseded. No claim of complete CI success.
- Coverage thresholds and historical baseline provenance remain unchanged. Explicit mappings bind the old command broker module threshold to the aggregate measured implementation modules and function thresholds to the actual authorization/run mixin methods, with required presence and fail-closed regression checks. New regression cases exercise missing/weak relocated measurements and shutdown timeout, retry, incomplete receipt and reentrant behavior. Fresh CI must verify the thresholds; no measured counts were invented.
- Desktop task contract creation now uses canonical AgentScope values, includes description, non-goals, constraints, critical risk and optional SLO JSON. Exact task IDs and expected state are required for successful mutations; transition cannot bypass completion receipts. Added real two-root HTTP/IPC task creation, filtered 25-row continuation, unauthorized task lookup, rejected completion without receipts, and canonical incident list/search isolation. Incident writes use the versioned Knowledge workflow. The additional task rows are seeded in the real store, not simulated responses.
- The incident view uses the explicit root-scoped `inventory` action; non-empty `find` remains strict and the retired `list` action remains rejected. Payload, handler, replay-safety and desktop bridge checks pass 47/47; the live two-root HTTP/IPC acceptance passes 1/1 on this contract.
- Adapter stdout retention is bounded during streaming reads, with overflow rejection before JSON decoding and unused stderr discarded. This avoids allocating arbitrary stdout/stderr buffers; it is not a subprocess execution deadline. Native input guards reject submissions while a confirmation or installation dialog is active; failed workers clear stale settings/update revisions. Archive export uses exclusive creation with owner-only requested POSIX mode; this is not a Windows ACL guarantee.
- CLI stop no longer terminates a raw PID obtained from status HTTP. It requires the existing service controller's owned-shutdown acknowledgment and a non-autostart readiness check. A detached Linux/macOS supervisor without an installed user service is accepted only when the explicit missing-registration reason and all stopped-role/port receipts agree; failures remain failures. Added isolated Linux detached supervisor acceptance exercising IPC start, repeat start, confirmation rejection, restart, stop, repeat stop, exact process-owner records, readiness and port release. CI runs it separately, using a temporary home, state and ephemeral port with inference, preprocessing and MCP HTTP disabled. Registered OS service manager interaction and configuration binding across multiple real installations are not covered by this fixture.
- Latest changes need fresh CI. Full historical UI/CLI parity, platform-specific interactive accessibility and release/installer signing and acceptance remain incomplete. Local Cargo and direct checkout DNS were unavailable; the active Hub planner was unavailable; no direct plan-store writes or merge.


## Exact MCP source receipts, plan dependencies and cross-platform bridge gate

- [Native desktop at a98256c](https://github.com/Harfusha/local-ai-hub/actions/runs/45991184799) passed the four platform jobs and the Linux bridge, with 35 Rust tests on Linux, 369 Python tests passed / one opt-in test skipped, then the actual isolated supervisor lifecycle test passed separately. Linux online first window 0.212163 s, first adapter readiness request 0.624926 s, mean desktop RSS 108,986,368 bytes (103.94 MiB), mean desktop CPU 0.516666% of one core, service remained ready after desktop exit. Offline first window 0.318852 s, mean RSS 110,764,032 bytes, CPU 0.533332% of one core. These are single Linux/Xvfb measurements, not hardware portability claims.
- [Main CI at a98256c](https://github.com/Harfusha/local-ai-hub/actions/runs/45991184827): all reported platform smoke jobs, lint, typing and fast-contract passed. Critical regression tests 1138 passed / 6 skipped, coverage ratchet passed. The separate fresh source-symbol/citation goldset failed. Scheduled full integrations were superseded by new pushes, not successful receipts.
- The MCP extraction moved the seven actual public callable definitions out of mcp_server.py, while the goldset still expected exact AST definitions there. v3 follows all seven real callable source modules and retains all seven architecture targets, original query, k=7, exact AST/role/precision/recall requirements and historical v1 targets. Old v2 snapshots cannot be paired with the changed contract. Restored real callable docstrings, including three previously misplaced string literals, and added explicit per-case output and a CI artifact even on goldset failure. New checks verify actual source AST definitions. A fresh passing goldset result is not claimed.
- Plan metadata and task draft editing now support lifecycle (ordinary states only, archive separately), default Git target, accountable role, task kind, work phase, order and typed dependencies. Only explicit changed fields are sent, with exact canonical revision and bounded validation; server graph validation remains authoritative. Task creation preserves chosen dependency/kind values. Live two-root HTTP/IPC tests cover metadata edits, dependency cycle rejection, stale revision and isolation. Existing optional role cannot be cleared via an invalid null; omit unchanged fields.
- The task creation form can set an optional canonical session ID. A plan card can bind an existing real Agent OS task through the canonical endpoint only after reading the task's persisted session and requiring the observed plan revision. Exact root, task, plan and session receipts are required; the server enforces matching criteria. The live fixture tests confirmation, stale and foreign-root rejection and actual persisted binding.
- Bridge, packaging/installation contract and HTTP/IPC acceptance now run on Ubuntu, Windows, macOS ARM and Intel. Only the detached-supervisor fixture is Linux-only. This is not a claim that platform-specific interactive UI or registered-service tests passed.
- Rust bridge exchanges now have an absolute deadline (15 s probe, bounded reads, conservative mutation/long-operation limits), bounded stdout and independent pipe workers. A stuck bridge is reaped without killing the Hub or detached supervisor; unknown outcomes must be reconciled before retrying. A real nonresponsive subprocess regression exercises blocked input without a shell or Python dependency. Pipe-handle inheritance by other processes can delay pipe worker cleanup, but cannot block the UI worker indefinitely.
- Latest changes require fresh CI. No local Cargo or GitHub checkout DNS; active Hub planner unavailable. Remaining release gates: full latest main/native CI, complete historical UI/CLI equivalence, physical Windows/macOS interactions and accessibility, registered OS service lifecycle, signed installer/release acceptance. Keep the PR draft; no master merge or direct plan-store edits.


## Model administration, native input, exact instruction apply and distribution evidence

- [Native desktop at da04f26](https://github.com/Harfusha/local-ai-hub/actions/runs/45994031916) passed all eight jobs: 38 Rust tests, 377 Python bridge tests passed / one opt-in skip on each of Linux, Windows, macOS Intel and macOS ARM64, plus the Linux isolated supervisor lifecycle passed separately. Linux Xvfb with the Hub running: first window 0.210130 s, mean desktop RSS 108,961,792 bytes, CPU 0.499998% of one core, Hub ready after desktop exit. Offline first window 1.555538 s, mean RSS 110,966,921 bytes, CPU 0.483332%. These are individual measurements, not hardware-wide performance claims.
- [Main CI at da04f26](https://github.com/Harfusha/local-ai-hub/actions/runs/45994031976): 1140 critical regression tests passed / 6 skipped, coverage ratchet passed, v3 exact-source goldset passed, and six source-intent/entrypoint regressions passed. Lint, typing, fast-contract and platform smoke succeeded; full integration matrix not confirmed complete at inspection. No threshold was reduced.
- Added a distinct Ollama administration view (not a replacement for the provider-neutral and resident inventories). Pull/delete are explicitly confirmed, use the canonical authenticated admin endpoint, require enabled backend and exact receipt. Delete performs fresh exact-name non-resident inventory preflight; missing /ps is unknown, never unloaded, and no VRAM value is manufactured. This preflight is not an atomic reservation against another process loading a model between requests. A real HTTP/IPC test uses a bounded local Ollama protocol fixture with no external download or inference.
- Keyboard shortcuts F5, Command/Ctrl+F and Command/Ctrl+L, Escape cancellation, selected AccessKit label relationships, and bounded scrollable mutation confirmation now include exact model, execution, manifest and plan metadata. A focused egui render-event test verifies Escape cancels pending confirmation without dispatch (1 passed). The confirmation excludes arbitrary image/secret payloads. This is not a complete screen-reader accessibility audit.
- Native smoke now has Win32 owned visible window detection and macOS CoreGraphics window ownership, foreground focus via the OS, actual isolated Hub readiness, and separate idle CPU/RSS samples. CI exercises offline and online modes for all four targets; no silent skip on missing interactive session. Linux also sends real F5 keyboard input and waits for the actual live-status HTTP route. These new checks have not yet passed at the current revision; runner display/activation support is a remaining gate.
- Instruction compression stages candidates, prints durable manifest paths, and offers exact review, apply and restore through both the CLI and native desktop. Source eligibility, explicit repository and configured or selected staging folder, exact manifest digest, backup/candidate/source hashes, deterministic preservation and clean advisory semantic review are checked. Apply/restore do not invoke inference or regenerate text. Native side-by-side full text review is virtualized; no write without explicit consent. Source reads are bounded. Existing atomic file replacement does not provide an OS-wide lock against unrelated concurrent editors; reload on conflicts. CLI counts backup failures as failures. The old direct `--apply` path is removed; current CLI operations are `review-staged`, `apply-staged`, and `restore-staged`, bound to the manifest SHA-256. `--staging-dir` is an optional shared override; no `--apply-caveman` argument exists.
- Portable archive format 2 includes project LICENSE, Cargo.lock and collected upstream dependency license/notice texts and expressions from actual locked Cargo metadata. Binary and evidence digests and exact SHA256SUMS are verified; the installer requires format 2 and rejects format 1. Missing upstream license texts are explicitly marked for review; this is not a legal compatibility verdict or code signature. No signing keys/certificates were available and no signed release is claimed.
- New contract and fixture tests need completed CI at the new head. No local Cargo or direct GitHub checkout DNS; active repository planner unavailable. Remaining acceptance gates include full latest main/native CI, exact remaining historical UI/CLI parity (including policy-constrained operations), physical OS/screen-reader and registered service manager acceptance, real signed release/installer and dependency legal/security review. PR remains draft; no direct plan-store edits, merge or release publication.


## Vision upload integrity

- The native vision form first inspects the selected file locally and exposes a bounded MIME/dimensions/size/SHA-256 receipt; it does not call the Hub or send image bytes. The explicit send confirmation includes the digest. The bridge uses format-restricted Pillow decoding for PNG/JPEG, rejects files over 8 MiB, dimensions over 8,192 pixels per side, or more than 16 million pixels before pixel loading, verifies file integrity, then fully decodes. It hashes the exact bytes it submits and rejects missing or changed receipts before contacting the configured vision route. A descriptor-level regular-file check and bounded reads protect the inspection boundary. `Pillow>=12,<13` is a required runtime dependency for this validation (MIT-CMU license); image validation does not guarantee configured route privacy. Regressions cover valid PNG/JPEG, invalid magic-only data, truncated/corrupt data, oversized dimensions/files, missing consent/digest, changed bytes and exact payload. Fresh targeted run: `python -m pytest tests/test_desktop_control.py -q -k vision_inspection` — 5 passed, 270 deselected. Fresh native and Python CI are required; other outstanding parity and release gates remain open.

## Current working-tree verification — 2026-11-28 (not pushed)

- Working tree is beyond PR commit `3d1a450`; these results are local focused checks, not exact-head CI receipts.
- Retired `/`, `/dashboard`, `/dashboard/` and `/favicon.ico` paths now return JSON 404 even before the Hub application is ready. The desktop workflow targets the current updater test file and the current retired-route test name.
- Current targeted results: desktop bridge subset 393 passed / 1 Linux-only skip; Rust desktop 53 passed; the annotated Python CI failure cohort 142 passed; config migration 19 passed; updater/install/transaction 48 passed / 1 Windows symlink-privilege skip; desktop cutover guard passed. A locked Windows release build succeeded.
- The current native Win32 smoke found the visible owned window, but could not verify focus. A separate local probe showed `GetForegroundWindow()` returning null in this session; this does not establish the hosted runner's cause. The inspected Windows job log at old PR head `3d1a450c` failed before its first window because WGPU found no suitable adapter. The current source uses Glow, so that specific renderer failure predates the fix; exact-head CI must still verify it.
- Public PR #10 remains draft at `3d1a450c0858ae767ea4e2b02ed13de1ad80ca6c`. The inspected Windows job failed at native window acceptance, and the integration jobs failed on Ubuntu 3.14 and Windows 3.11/3.14. The Windows native failure was `Wgpu(NoSuitableAdapterFound)`; the Python integration log reports failures across stale fixtures/contracts, including config-schema fixtures, MCP response metadata and preprocessing schema assumptions. Targeted current-tree cohorts are recorded separately above; these old-head failures are not exact-head evidence. Artifact download was denied (401). Exact-head CI remains required.
- Full tests remain deferred until implementation is complete, per the user's instruction. Exact-head CI, complete historical UI/CLI parity, interactive platform and accessibility acceptance, release signing/notarization and PR integration remain open.
- Tagged release automation now signs the Windows executable with Authenticode and creates, signs, notarizes, staples and verifies macOS app bundles. The release verifier requires receipts bound to the portable binaries and stages those signed assets; absent credentials or any failed native verification blocks publication. No real signing or notarization receipt has been produced in this checkout.
- macOS bundle version now comes from the release verifier's stable/QA tag parser before reaching PlistBuddy. It accepts the same `vMAJOR.MINOR.PATCH` and `vMAJOR.MINOR.PATCH-qa.N` forms as `.github/workflows/release.yml`, strips only the QA suffix, and rejects other tag bytes. Focused release tests: 14 passed; the exact parser invocation from the desktop working directory returned `1.2.3` for `v1.2.3-qa.4`.
- Focused release/install verification: `python -m pytest tests/test_desktop_release.py tests/test_desktop_install.py -q` — 10 passed; `py_compile`, workflow YAML parsing and `git diff --check` passed. This checks receipt and package bindings only; it does not run signing tools or contact Apple's notarization service. Full test suites remain deferred until implementation is complete.
- Request-to-trace linking now filters by the exact request ID through the native selection, desktop bridge, authenticated HTTP route and parameterized trace-store query. The two targeted Python modules passed 264/264, the native selection test passed 1/1, and `cargo fmt --check` passed. These checks do not verify the interactive click; the Win32 foreground gate remains unavailable in this session.
## Commands view — targeted parity update (2026-11-28)

- The native Commands view reports `executed`, `blocked`, and running counts only when the Hub snapshot supplies numeric values. It shows bounded active metadata and block reasons, without command text or working directories. Missing values remain unavailable, not zero.
- The Hub stats snapshot now includes a process-local ring of the latest 24 actual executions; it clears when the Hub restarts. Each record contains class, outcome, duration, age and a shortened execution ID; command text, cwd and output are excluded. Blocked/preflight requests remain in the separate blocked counters/reasons. Durable command history is not added.
- Focused results: `python -m pytest tests/test_command_suppression.py -q` (6 passed); `cargo test --locked --manifest-path desktop/Cargo.toml command_` (3 passed, 55 filtered); `cargo fmt --manifest-path desktop/Cargo.toml --check` passed. These do not prove all outcome paths or interactive rendering.
- Commands now exposes **Approved actions**, backed only by the fixed local operator catalog. Typed fields are restricted to each selected catalog entry; operations that need repository scope require the selected root, and mutating actions use the existing explicit confirmation. The explicit all-agent instruction-stage action confirms its global scope without presenting a repository root. The CLI remains the final validator. Arbitrary commands, executable paths, and shell input are unavailable. Worktree release/prune remain separate root-scoped actions.
- Focused Rust checks: approved field/scope 2 passed; Commands view 4 passed. Focused operator-catalog Python tests and interactive operation-by-operation/cross-platform runtime acceptance remain open. Full tests stay deferred until implementation is complete.

## Instruction compression — targeted parity update (2026-11-28)

- Settings exposes the configured-model default, optional model override and explicit all-agent scan. Only the named stage operation omits repository root when all-agent scope is selected; its confirmation names the wider scope. Focused checks: 16 Python tests, 1 Rust scope test, `cargo fmt --check` and scoped `git diff --check` passed.
- Interactive UI acceptance remains open. Full tests stay deferred until implementation is complete.

## Trace index — targeted parity update (2026-11-28)

- Restored the original trace table's metadata search, newest/oldest/action/duration/state ordering, and Reset behavior in the Rust desktop. Existing server-side kind/state/action/request/minimum-duration filters remain in place; reset clears those filters and returns to the first page.
- Focused Rust trace search/sort tests: 2 passed; `cargo fmt --check` and scoped `git diff --check` passed. Interactive UI acceptance remains open; full tests stay deferred until implementation is complete.

## Overview workload — targeted parity update (2026-11-29)

- Overview now presents active async-job and work-order counts from canonical status statistics, plus measured request failures, failure rate, p95 latency and queue wait. Minimal telemetry shows process request/error totals; disabled, unavailable, unknown and stale telemetry remain distinct, and invalid percentages or negative durations stay Unknown.
- Focused Rust summary tests: 7 passed; headless all-view render: 1 passed; `cargo fmt --check` and scoped diff check passed. Interactive workload drilldowns remain unverified; full tests stay deferred until implementation is complete.

## Overview host capacity — targeted parity update (2026-11-29)

- Overview and dedicated Hardware/GPU tabs now use their canonical endpoint shapes: detected CPU/RAM/GPU/NPU inventory in the status snapshot and system/GPU telemetry on dedicated tabs. CPU/GPU/NPU utilization is shown only when reported; RAM use is identified as an estimate from the sampled available-memory figure. Memory basis, current/stale state and measured/derived policy pressure are explicit. Missing fields and detector zero sentinels remain Unknown.
- Focused Rust hardware-summary test: 1 passed; `cargo fmt --check` passed. Interactive UI and live hardware acceptance remain open; full tests stay deferred until implementation is complete.

## Requests history — targeted parity update (2026-11-29)

- Requests now pages retained HTTP events through the telemetry timeline with HTTP-only filtering, request context, request time, and 50/100/250 page sizes. Disabled telemetry is explicit; the retired `recent_http` fallback is removed.
- Targeted telemetry/API/desktop bridge tests: 4 passed; Rust records tests: 17 passed. `cargo fmt --check` and scoped `git diff --check` passed. Interactive UI acceptance remains open; full tests stay deferred until implementation is complete.

## Windows renderer and runtime — targeted update (2026-11-29)

- Replaced WGPU with the native Glow renderer; removed adapter fallback logic and CI-only renderer override. A locked release build passed. Focused renderer test passed.
- Fresh Windows debug and locked release builds from the current dirty worktree pass. A fresh release-binary offline smoke started but failed at the environment focus gate (`SetForegroundWindow=False`, foreground `0x0`); it does not establish OS-level rendering, focus or idle performance for this candidate. Do not repeat until an interactive desktop is available.
- Online smoke now sends F5 through Win32 `SendInput`, macOS `CGEventPostToPid`, or Linux `xdotool` and requires the isolated Hub to observe the resulting status read. Six focused smoke helper tests pass, covering Win32 input layout/submission, macOS target routing, and foreground failure details; actual Win32/macOS key delivery still needs an interactive platform run.
- Exact local Windows offline smoke on the current source: first window 0.313 s; foreground focus verified; 60-second mean RSS 76,301,377 bytes, peak 79,732,736 bytes; idle CPU 0.208% of one core. Online 60-second smoke could not establish foreground because `GetForegroundWindow()` returned null; a prior short online run reached the isolated Hub, measured 75,935,744 bytes RSS and confirmed Hub survived desktop exit. Exact-head platform CI and online interactive acceptance remain open.
- The unpaged telemetry timeline method was removed after caller audit found test-only uses; callers now exercise cursor paging. Full tests remain deferred until implementation is complete.
- Five focused desktop bridge tests now cover required root/stream validation, SSE duplicate suppression, retention-gap metadata, cursor reset, disconnect cursor preservation, and stream closure. Actual long-lived reconnect behavior remains a platform acceptance gate.

## Upgrade migration and legacy cutover check (2026-11-28)

- Reviewed all `run_config_migrations` callers: updater runs it before strict runtime config loading; setup invokes it only when it identifies an existing installation. Migration keeps a verified backup, rewrites atomically, and a subsequent run reports `current` without another rewrite. The native runtime rejects retired dashboard settings; retired dashboard HTTP paths return JSON 404. No runtime compatibility route or fallback was found in this scope.
- Targeted migration and cutover tests: `python -m pytest tests/test_config_migrations.py tests/test_dashboard_operational_surfaces.py -q` — 21 passed. Full suite remains deferred until implementation is complete.

## Native updater controls (2026-11-28)

- The Updates view now exposes an explicit release check and an install action only for an eligible `update_available` candidate in the current view. The confirmation binds the exact target version and revision; the existing Hub endpoint independently requires restart confirmation, a current matching candidate and an unexpired check before it queues installation.
- Focused Rust tests: `cargo test --locked --manifest-path desktop/Cargo.toml update_` — 3 passed; `cargo fmt --manifest-path desktop/Cargo.toml --check` and scoped `git diff --check` passed. No update was downloaded or installed. Managed updater migration, rollback, and interactive cross-platform acceptance remain open; full tests stay deferred.

## RAG index review parity (2026-11-28)

- Search workspaces now exposes **Review indexes** as a read-only modal over the exact inventory response. It marks that no cleanup is proposed or performed and preserves unknown status; no root availability or ownership is inferred from an opaque workspace ID.
- Focused Rust tests: `cargo test --locked --manifest-path desktop/Cargo.toml workspace_` — 2 passed; format and scoped diff checks passed. Full tests remain deferred. Modal interaction and large-inventory performance are not yet verified.

## Failed request history shortcut (2026-11-28)

- Overview now opens Requests with only the `failed` status filter, clears prior search/action/time filters, restores newest ordering and resets the paging cursor.
- Focused Rust test: `cargo test --locked --manifest-path desktop/Cargo.toml failed_request_history` — 1 passed; formatting and scoped diff checks passed. Interactive navigation remains unverified; full tests stay deferred.

## Benchmark, evaluation and stale metric handling (2026-11-29)

- Benchmark now offers explicit hardware benchmark, built-in eval suite, prompt template evaluation, drift run, evaluation report/record and existing automatic/high route comparison. UI never launches these on load. Bridge requires confirmation for inference and telemetry writes; canonical endpoints, bounded prompt/model/token/variables and finite JSON values. Confirmation displays the reviewed inference/record fields.
- Latest stored benchmark metrics render separately. Old non-streaming rows no longer reinterpret `ttft_ms` as `call_latency_ms`; unknown latency stays unknown.
- Targeted checks: 9 desktop bridge cases, 1 benchmark summary regression, 10 installer/release cases and 1 Rust confirmation test pass. `cargo fmt --check`, scoped Python compilation and `git diff --check` pass. Interactive inference, provider routing, persisted drift and benchmark history rendering remain unverified. Full suites stay deferred.

## Latest remote CI and current local follow-up (2026-11-29)

- Refreshed refs: `origin/master` is `8fa0dbf3c411618bb1b01ea86f007ea400e52fbc` and an ancestor of this worktree; `origin/feat/native-desktop-hub` is `3d1a450c0858ae767ea4e2b02ed13de1ad80ca6c`. Local `HEAD` is `20a1e738590576e55108e26c841f8671b90cc2e9`, 51 commits ahead, with uncommitted edits; these local checks do not apply to the remote PR head.
- [Native desktop run 46088194965](https://github.com/Harfusha/local-ai-hub/actions/runs/46088194965) failed Windows window acceptance with Wgpu `NoSuitableAdapterFound`. Local `HEAD` already uses Glow; focused renderer test and `cargo check` passed. Fresh CI/runtime proof for that candidate is still required.
- [CI run 46088195302](https://github.com/Harfusha/local-ai-hub/actions/runs/46088195302) failed Windows 3.11 integration: 478 failed, 18,375 passed, 153 skipped, 22 errors. Five specific failures were checked locally; three passed unchanged. Two stale test assumptions were corrected: call the lexical hint proxy through an instance and use an explicitly ownerless semaphore lease when testing ownerless release. Those regressions plus owner-validation checks now pass 4/4.
- Settings show typed default/effective/source metadata and native writes use revision fencing. Focused current-worktree checks: 185 Python cases, 1 Rust test, plus separate feature-toggle and telemetry checks passed. Full suites remain deferred until implementation is complete. PR stays draft; remote CI does not verify the local edits.

## CLI memory compaction — targeted parity update (2026-11-29)

- The fixed native operator catalog now exposes `hubctl memory --compact` with explicit confirmation, selected repository root, optional Agent OS scope, and bounded `--limit` (1–1000). Unknown scopes and unconfirmed mutations fail closed.
- `python -m pytest tests/test_desktop_operator_catalog.py tests/test_desktop_control.py::test_operator_catalog_is_available_without_hub -q` — 4 passed; scoped `git diff --check` passed. This verifies catalog exposure and argv contract, not an interactive compaction or live Agent OS result. Full suites remain deferred until implementation is complete.

## One-time desktop update migration — targeted parity update (2026-11-29)

- A clean install creates no legacy migration marker. When an old unversioned binary exists, update migration atomically records `pending` before removal and `complete` after; a pending state resumes after interruption, including failure to write the completion marker. Launch has no fallback to the retired path.
- `python -m pytest tests/test_desktop_install.py -q` — 13 passed, including clean install, first migration, no repeat, invalid-marker rejection, retry after interrupted removal/completion recording, and local CLI failure reporting. Incomplete migration now raises through the installer CLI/setup/updater instead of being reported as desktop success; this is installer-level evidence, not an actual managed update on Windows. Full suites remain deferred until implementation is complete.

## Instruction compression staging-directory parity — targeted update (2026-11-29)

- Settings can select an optional staging directory. The exact directory now flows through stage, inspect, apply, and restore; stage accepts a new path beneath an existing non-link parent, while manifest operations require an existing non-link directory. The configured state directory remains the default.
- Focused Python operator-catalog tests passed 4/4 and manifest bridge tests passed 7/7; native confirmation test passed 1/1. Full desktop suites remain deferred; interactive folder-picker acceptance is still open.

## Settings contract rename and Windows smoke follow-up — targeted update (2026-11-29)

- Renamed the shared settings contract module from `dashboard_contracts.py` to `operator_settings_contracts.py`; updated callers, tests, type-check config and coverage-baseline relocation. No import shim or runtime compatibility behavior remains. The historical coverage baseline key is retained only as measurement provenance.
- `python -m pytest tests/test_audit_critical_coverage_contract.py -q` — 19 passed, including the historical-threshold/no-old-module regression. `python tools/check_desktop_cutover.py` passed. The selected settings contract/control tests passed 172/172.
- `cargo build --locked --manifest-path desktop/Cargo.toml --release` succeeded without warnings after removing an unused project-row sorter; its focused Rust regression passed 1/1.
- `cargo fmt --manifest-path desktop/Cargo.toml --check` and `cargo clippy --locked --manifest-path desktop/Cargo.toml --all-targets -- -D warnings` passed.
- Historical invocation used `--idle-seconds 60` (renamed to `--sample-seconds`; no alias retained). It found the owned native window but exited before idle measurement: `SetForegroundWindow=False`, foreground handle `0x0`. The process was cleaned up; startup timing, idle CPU/RSS and foreground interaction remain unverified in this agent session. Do not repeat without a foreground-capable interactive session.
- Full suites remain deferred until implementation is complete, per user instruction. Cross-platform runtime, fresh CI and release acceptance remain open.

## Desktop dispatch module split — targeted verification (2026-11-29)

- The Python bridge keeps HubClient setup, checked HTTP helpers and bounded transfers in `tools/desktop.py`; fixed named operation routing is split across `desktop_dispatch.py` plus focused activity/trace, coordination, Agent OS/Knowledge and model/evaluation modules. Dispatch receives the loaded bridge module, preserving test/runtime helper overrides without an import cycle.
- `python -m py_compile tools/desktop.py tools/desktop_dispatch.py` passed. `python -m pytest tests/test_desktop_control.py tests/test_desktop_operator_catalog.py -q` passed 269/269, including retired setting rejection before revision lookup. Full suites and interactive bridge behavior remain open.
- After the domain splits, `python -m pytest tests/test_desktop_http_acceptance.py::test_desktop_bridge_roundtrip_and_scoped_reset -q --tb=short` passed 1/1 in 130.66 seconds with an isolated local Hub and two temporary repository roots.
- `python -m pytest tests/test_packaging_assets.py -q --tb=short` passed 5/5; `MANIFEST.in` recursively includes the new Python bridge modules.
- Fixture-backed `python -m pytest tests/test_desktop_http_acceptance.py::test_desktop_ollama_management_through_real_http_and_ipc -q --tb=short` passed 1/1 without downloads or inference. Detached supervisor lifecycle acceptance is Linux-only and skipped on this Windows host.

## Async job inventory — targeted parity update (2026-11-29)

- `/api/async-jobs` now supports explicit-root, bounded inventory with allowlisted state/action/time filters, stable sorting and pagination. Results contain operational metadata, progress and task linkage only; request payload and result body stay private. The desktop filter set and page cursor use the selected repository root.
- Targeted receipts: manager root/isolation/paging/privacy and filter validation 2/2; HTTP action contract 1/1; desktop bridge route contract 1/1; Rust request/root-guard tests 2/2; offline rendering of all native views 1/1; Python compilation, desktop cutover guard, `cargo fmt --check`, targeted Clippy with warnings denied and scoped diff check pass. Full tests remain deferred until all implementation is complete; interactive runtime remains open.

## Recovery journal trace navigation — targeted parity update (2026-11-29)

- Recovery journal rows use request IDs for stable selection. Record details offer a trace search only for bounded ASCII request IDs and respect the existing navigation permission gate.
- Targeted receipts: `cargo test recovery_journal --bin local-ai-hub-desktop` passed 2/2; bounded ASCII request-ID validation passed 1/1; offline rendering of all native views passed 1/1; `cargo fmt --check` and desktop-bin Clippy with warnings denied passed. Full suites remain deferred until implementation is complete; interactive navigation remains open.

## CLI contract inventory — targeted verification (2026-11-29)

- `python -m pytest tests/test_desktop_cli_contract.py -q` passed 6/6 against the PR worktree. This covers catalog/CLI contract tests only; full command-by-command parity and interactive acceptance remain open. Full suites remain deferred until implementation is complete.
- `python -m pytest tests/test_desktop_control.py -q` passed 275/275. This verifies the bounded JSON bridge/controller behavior across the current supported operation catalog; it does not replace native rendered interaction or real cross-platform lifecycle acceptance.

## Safe async-job retry — targeted parity update (2026-11-29)

- The native Async jobs view offers retry only for known failed `review`/`review_diff` work exposed as `safe_to_retry` after scheduler queue-full exhaustion. The authenticated endpoint rechecks stored result, exact repository root and original stored payload; it uses a stable retry request ID so repeated activation returns the same job. Other actions, unknown outcomes, expired jobs and cross-root requests fail closed.
- Targeted receipts: manager retry/idempotency/scope tests 3 passed; HTTP action/confirmation and operational-mode cases, bridge contract and existing-job policy together 20 passed; native retry eligibility 1 passed; offline all-view render 1 passed; `py_compile`, `cargo fmt --check`, desktop-bin Clippy with warnings denied and scoped diff check passed. Full suites remain deferred until implementation is complete.

## Installer transaction — targeted verification (2026-11-29)

- `tests/unit/test_update_transaction.py`, `tests/test_desktop_install.py` and `tests/test_desktop_release.py`: 20 passed, 1 skipped because Windows denied directory symlink creation. `tests/test_auto_update.py -k "desktop or installer"`: 11 passed, 10 deselected.
- These cover staged payload rollback, versioned installation, one-time legacy-binary migration and installer-attempt recovery contracts. No release was downloaded or installed; managed service restart and cross-platform runtime acceptance remain unverified. Full suites stay deferred until implementation completion.

## Dashboard cutover and package contents — targeted verification (2026-11-29)

- `python tools/check_desktop_cutover.py` passed its source/import guard; `tests/test_packaging_assets.py` passed 5/5 against the PR worktree. This verifies the guarded retired dashboard references and package asset contract, not complete historical behavior parity or a built release. Full suites remain deferred.

## Scoped telemetry and stale CI contract follow-up (2026-11-29)

- Process sessions now read `/api/metrics` with the selected `process` or `window` scope; the light live-status payload intentionally omits stored session rows. Recent errors now render the server fingerprint, error type and retryable count. Targeted receipts: process-session desktop scope 2/2, Rust session mapping 1/1, telemetry lifecycle 2/2, fingerprint table 1/1, and `cargo fmt --check` passed.
- The latest remote PR head (`3d1a450c0858ae767ea4e2b02ed13de1ad80ca6c`) still has failed integration and Windows desktop jobs and does not contain this worktree's edits. Its annotated failures exposed an obsolete one-token budget expectation, direct repository-memory writes, and a rollback fixture missing required task criteria. Updated the local regressions to use the supported 128-token minimum, assert retired memory writes return 409, and supply the required criterion. The selected current-worktree CI regressions pass 9/9; the app rollback parameter matrix passes 4/4 after correction; persistent diagnostic-toggle passes 1/1; exact artifact paging tests pass 8/8.
- This is targeted regression evidence only. PR-head workflow run `46088195302` for `3d1a450c` reports 478 failed tests, 18,375 passed, 153 skipped and 22 errors on Windows integration; failure IDs are not individually audited against the current worktree. Full suites remain deferred until implementation is complete; no local edits have been pushed.

## Activity cursor and replay — targeted parity update (2026-11-29)

- Activity reads now carry the requested sequence cursor through the desktop bridge to `/api/live`; the native view supports explicit replay and opt-in focus-only follow. The bounded local feed deduplicates sequences and reports resets/gaps. UI text states that this buffer is process-local and non-durable, and that omitted sequences may be skipped or unavailable through the bounded feed.
- Targeted receipts: Activity Python controller/IPC tests 5/5; Rust request, gap-range and focus-follow tests 3/3; `cargo fmt --check` passed. Full suites remain deferred until implementation completion; interactive desktop acceptance remains unverified.

## Missing versus empty record collections — targeted parity update (2026-11-29)

- Recognized inventory views now keep a missing or malformed collection distinct from an explicitly empty array/object. Successful responses with a missing collection show a warning; an empty collection reports zero matching records. Failed responses do not claim the collection is missing.
- Targeted receipts: native Requests AccessKit state test 1/1; record projection tests 24/24; `cargo fmt --check` passes. Full tests remain deferred until implementation is complete; runtime UI behavior remains unverified.

## Global controls — targeted parity update (2026-11-29)

- The toolbar exposes revision-fenced telemetry mode changes; Maintenance exposes confirmed named actions including a purge of endpoint statistics and telemetry; Projects exposes confirmed global preprocessing pause/resume.
- Targeted receipts: `python -m pytest tests/test_desktop_control.py -k "maintenance or telemetry_mode or global_preprocess_pause" -q --tb=short` passed 15/15; `cargo test --locked --manifest-path desktop/Cargo.toml maintenance_cli_operations_have_named_native_destinations` passed 1/1. These validate dispatch/UI destinations, not rendered click interaction or actual purge effects. Full suites remain deferred until implementation completion.

## Project inventory pagination — targeted update (2026-11-29)

- The Projects view now pages the flattened, filtered inventory in bounded 100-entry slices before grouping rows, so large worktree groups cannot bypass the render limit.
- `cargo test --locked --manifest-path desktop/Cargo.toml project_page_range_bounds_and_clamps_large_inventories` and `project_inventory_paging_responds_to_next_and_previous_clicks` passed 1/1 each; the latter drives egui pointer down/up events against the rendered AccessKit button bounds and confirms page advances and returns. Offline all-view rendering passed 1/1; `cargo fmt --check`, desktop Clippy with warnings denied, and `git diff --check` passed. OS-level interactive smoke remains unverified; full suites remain deferred.

## Native control accessibility — targeted update (2026-11-29)

- Every rendered button, checkbox, text input and combo box across native views now exposes an AccessKit name; task contract fields have a dedicated regression check.
- `cargo test --locked --manifest-path desktop/Cargo.toml rendered_native_views_name_every_interactive_control` and `task_contract_inputs_expose_accesskit_names` passed 1/1 each using generated AccessKit trees. This verifies egui label relations for rendered controls, not operating-system screen-reader behavior; full suites remain deferred.

## Legacy cutover and install controls — targeted update (2026-11-29)

- Current desktop cutover source/import guard passed. Targeted `tests/test_desktop_cli_contract.py`, `tests/test_desktop_install.py` and `tests/test_config_migrations.py` passed 38/38. CLI contract now proves every current `hubctl` action is listed in the parity inventory; the sole extra `caveman-compress` row is explicitly marked retired with no compatibility path. Install tests cover clean install, interrupted one-time migration, invalid-marker rejection, and failure reporting; config tests cover migration contracts.
- `python -m pytest tests/test_update_install.py -q` passed 14/14, including updater orchestration: exact release version/revision are forwarded after a successful Hub update, headless preference skips the download, Hub failure skips desktop install, and desktop download failure preserves Hub update success in the report.
- These source and unit checks do not prove a real installed update, interruption recovery, rollback, or runtime screen-reader behavior. Full suites remain deferred until implementation is complete.

## Desktop close during service operation — targeted update (2026-11-29)

- `cargo test --locked --manifest-path desktop/Cargo.toml close_is_cancelled_only_while_operation_is_busy` and `stop_and_restart_require_explicit_lifecycle_confirmation` passed 1/1 each. A close request emits `CancelClose` while an operation is busy, but remains allowed when idle; Stop/Restart queue a confirmation carrying the exact lifecycle action and confirmed payload, with no dispatch before consent. These egui state tests do not replace native OS lifecycle acceptance.

## PR #10 remote CI triage — targeted update (2026-11-29)

- Current remote PR head `3d1a450c0858ae767ea4e2b02ed13de1ad80ca6c` is stale relative to this checkout and has failed Windows native smoke (`Wgpu(NoSuitableAdapterFound)`) plus Python 3.11/3.14 integration jobs. Local source switched the desktop renderer to Glow in `14d5e12`; Windows runtime acceptance still needs a fresh candidate-bound CI run.
- The remote integration failures included stale test patches aimed at `process_utils.prepare_git_worktree`, while production owns preparation and cleanup functions in `git_worktrees`. Updated only those test seams; no compatibility symbol was restored. Current Python 3.13 targeted regressions pass: cleanup 2/2, physical-root preflight 1/1, loopback MCP wait 1/1, checkpoint projection 5/5, benchmark contract 2/2, and four other reported cases 4/4.
- Python 3.11 local recheck is incomplete because that interpreter lacks `jsonschema`; two unrelated cases passed there. No dependency was installed. Full suites remain deferred until implementation is complete.

## Request outcome semantics — targeted update (2026-11-29)

- Native Requests now shows a semantic outcome alongside HTTP status. `success=false` remains failed under HTTP 200; HTTP 4xx/5xx remain failed even if the operation flag claims success; absent outcome data stays explicitly unreported.
- `request_outcome_separates_http_and_operation_results` and AccessKit UI test `request_table_shows_operation_failure_with_http_success` passed 1/1 each. The UI test confirms the rendered native table exposes `Failed · HTTP 200`, replacing the deleted dashboard helper contract. OS-level runtime interaction remains unverified; full suites remain deferred.
- Ported remaining deleted event-severity edges into `activity_filters_match_historical_severity_and_source_rules`: `admin.authorization` without a result stays informational, `success=true` with HTTP 503 fails, and `success=false` without HTTP status fails. Targeted Rust test passed 1/1.

## Overview duration ranges and drilldown — targeted update (2026-11-29)

- Overview duration samples now share the Requests page's five time windows. Bounded ranges require a numeric `created_at`; missing timestamps stay out of scoped results. The chart filters only the current capped server response, labels that limit, and exposes an accessible button to open Requests with the selected period preserved.
- Targeted Rust tests passed: chart data and selected-window filtering 2/2, AccessKit period/drilldown controls 1/1, and the shared epoch-period contract 1/1. Desktop Clippy with warnings denied and `cargo fmt --check` passed. Full history coverage and OS-level interaction remain open; full suites remain deferred.

## Update migration CI coverage — targeted update (2026-11-29)

- The desktop workflow triggers for canonical configuration and one-time migration source/tests; it also tracks auto-update, update-install, update-transaction, uninstall, desktop dispatch, CLI/operator contracts and their focused bridge tests. Duplicate workflow path entries were removed.
- Targeted `tests/test_config_migrations.py` passed 19/19; updater/uninstall modules passed 77 with one Windows symlink-privilege skip; CLI/operator/smoke modules passed 16/16; desktop release workflow contract module passed 15/15. Workflow YAML parsed. Full suites remain deferred until implementation completion.

## RustSec dependency audit and accessibility stack — targeted update (2026-11-29)

- Updated pinned eframe/egui from 0.31.1 to 0.37.0, retaining Glow and AccessKit. This replaces the Linux accessibility dependency chain that included vulnerable quick-xml 0.30.0. The desktop now uses eframe's `App::ui` and child-`Ui` panel API; declared minimum Rust is 1.95.
- RustSec `cargo-audit 0.22.2` scanned all 402 locked desktop dependencies: no known vulnerabilities remain. Three upstream crates remain flagged as unmaintained (`zbus_names 4.3.5`, `zvariant 5.15.1`, `zvariant_derive 5.15.1`) through the supported Linux accessibility stack; no advisory ignore was added. A Linux CI job now runs this pinned audit against `desktop/Cargo.lock`.
- Targeted checks: native interactive-control naming 1/1; project paging clicks 1/1; missing-versus-empty Requests state 1/1; Overview time-window drilldown 1/1; release package tests 2/2; Cargo check and Clippy with warnings denied pass. Full suites remain deferred; real OS window smoke remains blocked by unavailable foreground focus.

## Rust desktop SBOM — targeted update (2026-11-29)

- Desktop CI now generates a target-specific CycloneDX 1.5 binary SBOM with pinned `cargo-cyclonedx 0.5.10`. The sidecar binds repository revision, Rust target, `Cargo.lock` SHA-256, and exact release-binary SHA-256; release verification requires one matching SBOM per platform, stages them beside the four portable packages, and the release SHA-256 manifest covers the JSON artifacts.
- A real Windows-target SBOM was generated locally and verified against the current lockfile and release binary (157 CycloneDX components). The focused release checks pass 6/6, covering exact identity binding, duplicate-key rejection and staging of the verified platform sidecar. Candidate matrix generation and release staging remain unverified until the next CI run.

## Desktop scoped task HTTP response — targeted fix (2026-11-29)

- Closing the first test's `LocalAIApp` was not sufficient: the scoped desktop bridge case still intermittently exhausted bounded retries. The captured handler stack located the stall in repeated Git checkout identity subprocesses for repo-scoped task counts. The task-list response now computes total and active counts from the same repository snapshot and SQLite transaction as the page, removing duplicate identity lookup while preserving count scope. Removed the `TypeError` retry and global-scan fallback; repo-scoped requests require the canonical scoped API. Task-count coverage passed 1/1; helper, route and operational-mode checks passed 6/6 after final fallback removal. The real scoped bridge roundtrip passed 1/1 (151.97s) before the unused unscoped branch was deleted. A final ordered rerun passed work-order inventory, then failed in `plan_create` with `Git project identity could not be read` before task paging; concurrent unrelated pytest/benchmark and Git processes were active, so environmental cause is plausible but unconfirmed. Repeat the ordered case when the host is quieter. Full suites remain deferred until implementation is complete.

## Rust desktop structure — targeted refactor (2026-11-29)

- Reduced `desktop/src/main.rs` from 3,371 to 1,536 lines by moving typed request/payload builders to `contracts.rs`, the plan editor view model to `plan_draft.rs`, navigation metadata to `navigation.rs`, the bounded response flattener to `inspector.rs`, and the existing unit tests unchanged in name to `tests.rs`. The UI modules continue to share the same `Desktop` state and transport boundary.
- Targeted Rust checks passed for task contracts (3), project config patch (1), exact confirmation redaction (1), update candidate flow (3), plan drafts (3), navigation destinations/drilldowns (3), bounded inspector rows (1), and adapter deadlines (1). `cargo fmt --check` and Clippy with warnings denied passed. `tools/desktop.py` remains a 567-line entrypoint whose bridge operations already delegate to `desktop_dispatch*.py`; no additional layer was justified by this review. Full suites remain deferred until implementation is complete.
- The release check found that root defaults lagged packaged defaults, including a `/dashboard` telemetry exclusion for the removed route. The canonical root file now includes `security.knowledge_auto_publish_roots` and matches the package defaults exactly. `python tools/release_check.py --allow-installed` passed and `tests/test_packaging_assets.py` passed 5/5.
- The update-only config migration regression module passed 19/19 against the reconciled defaults.
- The current Windows release binary built with `cargo build --locked --manifest-path desktop/Cargo.toml --release` and the native smoke found its visible window. The smoke could not verify foreground focus (`SetForegroundWindow=False, foreground=0x0`) and stopped before measuring idle resources or online refresh. The exact PR-worktree binary process was absent after cleanup; a separate same-named process in `verified-execution-engine` was left untouched.

## Request history filters — targeted UI verification (2026-11-29)

- The AccessKit render test `request_filters_apply_to_loaded_timeline_rows_before_render` passed 1/1. It verifies status, exact-action and time-period filters exclude nonmatching rows from the loaded timeline page. Full suites remain deferred until implementation completion; OS-level interaction and end-to-end history acceptance remain unverified.

## Desktop install and OS launcher integration — targeted update (2026-11-29)

- Versioned install now creates an owned Windows Start Menu shortcut, Linux desktop entry, or macOS per-user app bundle. The macOS bundle is replaced atomically and its ownership record stays outside the signed app contents; the app resolves its Hub root from this record when launched directly without a terminal. Official macOS release install downloads the exact platform `.app.zip`, verifies its release asset digest and notarization/binary receipt before migration, extracts with native `ditto`, then runs `codesign`, `stapler`, and Gatekeeper verification before replacing the installed app. Verification and extraction failures preserve the current app. Uninstall removes only launchers whose target or ownership record matches the Hub installation.
- Targeted checks: `tests/test_desktop_install.py` passed 28/28, `tests/test_desktop_release.py` passed 6/6, `tests/test_update_install.py` passed 14/14, `tests/acceptance/test_uninstall_ownership_roundtrip.py` passed 3/3, and `tests/unit/test_uninstall_safety.py` passed 39 with 1 Windows symlink-privilege skip. The two focused Rust macOS bundle-discovery tests passed; `cargo fmt --check` and Clippy with warnings denied passed. Python compile and scoped `git diff --check` passed. The Windows COM shortcut test ran on this host; Linux/macOS OS registration, real signed/notarized release installation, and native app launch remain unverified. Full suites remain deferred until implementation completion.
- Installer fixtures now redirect the per-user home to pytest's temporary directory, so macOS CI cannot write app bundles into the runner's real home or collide across cases; the installer module passed 25/25 after this isolation change.
- Linux desktop launchers encode `Exec` arguments separately from `Path` string values, preserving the Hub working directory for paths with spaces. The focused install module passes 27/27 with Windows shortcut cleanup targeting a deleted binary.
- macOS uninstall now matches the install-root ownership record after the Hub tree is removed; its focused regression is included in the current 28/28 installer module pass.
- The focused `python tools/check_desktop_cutover.py` source/import guard also passed at the current working tree; it does not replace full parity or runtime acceptance.

## Bidirectional telemetry history paging — targeted update (2026-11-29)

- Requests and Telemetry history now retain a server-cursor stack, with Older, Newer and Newest navigation. View/scope changes, request-filter reset and page-size changes clear the cursor state.
- The targeted Rust cursor-state test and offline all-view render pass; live multi-page UI interaction and complete retained-history coverage remain unverified. Full suites remain deferred until implementation completion.

## Endpoint latency and traffic charts — targeted update (2026-11-29)

- Endpoint analytics now shows the five active HTTP/MCP entries with highest measured p95 latency and highest call volume, matching the retired dashboard's two benchmark charts. Missing or invalid latency stays `unknown`; missing success rate is gray and shown as `unknown`.
- Top-five data/filter test and AccessKit rendered-view test pass; targeted desktop Clippy and formatting pass. Live runtime interaction remains unverified.

## Focused live telemetry samples — targeted update (2026-11-29)

- While Overview is focused, its existing 30-second automatic cycle performs a lightweight Overview refresh instead of a separate health probe. Other views keep the health probe. Three session-only charts record HTTP event totals, p95 latency and average queue wait; the buffer caps at 30, resets on stale/unavailable data or scope change, and never claims server-history completeness.
- Targeted Rust buffer and AccessKit output tests pass; runtime sampling cadence and measured idle/active resource cost remain unverified on platform runners.

## Active and minimized resource samples — targeted update (2026-11-29)

- `tools/desktop_smoke.py` now records CPU/RSS in idle, active and minimized states offline and online. Active phase sends focused F5 input at most once per second; online each input must be followed by an isolated Hub status request, while offline records successful input injection without a Hub receipt. Bridge-child CPU/RSS remain separate lower-bound measurements. Minimize state is verified through Win32 `IsIconic`, macOS on-screen window inventory, or X11 unmapped state; Linux CI starts Openbox.
- `tests/test_desktop_smoke.py` passes 12/12; `py_compile`, workflow YAML parse and diff checks pass. Platform measurements remain unverified until candidate CI runs. GPU-use sampling remains open; local Windows foreground input is unavailable.

## Workspace UX and local acceptance — 2026-11-29

This iteration starts from the pushed checkpoint `32f668cd9cbefd8b41397b22ba32c4353fa398b6`. The implementation through `8a6594a4e58fea74832ee9d24e2213eeafa380f2` includes the following changes. The published source tree exactly matches the locally verified tree. The evidence below supersedes older local-toolchain and Linux foreground limitations in this register; the remaining release gates are still explicit.

### User-facing changes

- Seven primary sections retain all 61 existing protocol views. Secondary navigation is grouped by purpose, Work opens Tasks, and Ctrl/Cmd+K searches every view. The explicit project picker, recent projects, compact rail and view selector work without resetting scope while a path is being typed.
- Home provides project entry points and observed workload/health information. Missing data stays unavailable. Both appearances share typography, spacing, readable surfaces and status colors. Compact windows preserve space for task content; forms receive more space when they are the main workflow.
- Record details show goals, descriptions, state, criteria, blockers, dependencies and available verification evidence. Technical fields and identifiers are secondary. Generic tables display a sanitized projection while retaining exact source identities for actions.
- Plans and tasks have generated creation identities, named dependency choices, typed lists and revision-bound edits. Switching views or selected plans preserves bounded in-memory drafts. Rejected writes retain edits and invalidate permission to submit against an unrefreshed revision. A successful detail read enriches the board instead of replacing it.
- Knowledge is organized into search/sources, task handoffs, records/reviews and advanced operations. Supported declarations have typed title, statement, kind and evidence-layer controls. The editor preserves provenance and unsupported payload fields, reviews exact staged bytes, and retains recovery inputs when application has an unknown outcome. Handoffs use scoped task choices, exact reviewed revisions/digests and canonical result envelopes.
- Background results remain reviewable after navigation, including their original scope and success/failure/unknown outcome. Runtime ownership, explicit confirmations and server-authoritative completion gates remain intact.

### Real native interaction

A Linux release window was driven through native desktop input against the actual Python Hub and a disposable Git repository. Observed scenarios included project selection, keyboard view search, Home, the plan board, readable card detail, and the knowledge section tabs. A task title was edited, retained across navigation to Plans and back, confirmed, saved through the actual bridge, and observed again after F5. The corrected detail-to-editor action opens and scrolls to the selected form. Layout and navigation were inspected at 1200×760 and 800×500 in dark and light appearances; the compact board keeps its two planned fixture cards visible and separate from other state columns.

An earlier release build in this iteration measured 0.264% of one CPU core on average and 85.73 MiB peak native-process RSS across 50 five-second idle samples with the isolated Hub online. Its first observed adapter readiness request arrived after 0.647 seconds. These measurements exclude the Python Hub/bridge, precede the final compact-layout adjustments, and are neither first-visible-window measurements nor cross-platform guarantees. Candidate-bound platform smoke remains the performance gate.

### Verification completed locally

| Scope | Actual result |
| --- | --- |
| `cargo test --locked --manifest-path desktop/Cargo.toml` | 216 passed, including all-view accessible control naming, scope/draft fencing, knowledge workflows and card geometry at both window sizes |
| Cargo formatting, Clippy with `-D warnings`, locked release build | Passed |
| Desktop control, CLI contract, operator catalog, real HTTP/IPC acceptance, native smoke unit tests, HTTP route acceptance and repository knowledge management — seven-file cohort | 370 passed, 1 existing opt-in detached-supervisor skip |
| Agent ergonomics, scoped event paging and event cursor — three-file cohort | 94 passed |
| Bounded pubsub/wire precision and projection regressions | 20 passed |
| Remaining scope, receipt, atomic recovery and memory-audit regression nodes | 5 passed |
| Command policy and extraction regressions | 38 passed |
| Agent crash recovery | 25 passed |
| Ruff for changed Python files, Python compileall, desktop cutover source/import guard, `release_check.py --allow-installed`, whitespace checks | Passed |

The backend corrections include request-local task scope capture with a final live authority check, a missing handoff preflight implementation, direct event-cursor constant ownership, artifact EOF/continuation preservation, rejection of unsupported flat task fields, canonical command-policy constants, and exact MCP numeric/type preservation. Assertions and authorization boundaries were preserved; stale fixtures now use the canonical contracts.

### Test isolation and remaining gates

Automatic approval review interrupted the broad Python run after an unexpected request to `oraios-software.de`; no complete full-suite pass is claimed. Read-only investigation located matching usage and news GET calls in the separately installed managed Serena environment. The rejection does not establish which call triggered review or whether it completed. Fresh bounded verification used an offline Python socket guard, removed proxy forwarding, disabled Serena usage reporting, and isolated unrelated optional-tool/model startup in the relevant fixtures. The tracked native smoke and HTTP fixtures now disable code intelligence, optional installation, prewarm and model downloads and use a temporary installation root. The final 370-test cohort recorded no Python network denials. The guard is not a kernel sandbox for native programs.

All 16 failures observed before interruption were resolved and passed their bounded regression cohorts. Full Python integration, the fresh Windows/macOS/Linux candidate matrix, OS screen-reader acceptance, installed-service lifecycle, GPU resource evidence, and signed/notarized release installation remain separate gates. The PR stays draft pending those results; the local evidence does not establish complete historical behavioral parity or release readiness.

## Candidate CI follow-up — 2026-11-30

At candidate `30fdd5e2`, all four native targets passed 216 Rust tests, release
compilation, portable packaging and SBOM generation. The Windows bridge passed
620 tests with one expected skip; Linux and both macOS bridge jobs each passed
619 tests with two expected skips. The separate Linux supervisor lifecycle test
also passed. These are real job results in native run `46323938185`.

The same run exposed two distinct native-window issues. Windows provided an
insufficient OpenGL implementation before its first window. Both macOS variants
opened and focused their window, completed idle/active phases, then failed the
minimized-window assertion. The pinned winit default menu has no Minimize item;
the application now handles exact Command+M on focused macOS windows before
text editors and sends the actual platform minimize command. Plain M, Ctrl+M,
other modifier combinations, unfocused windows and other platforms remain
unconsumed. The smoke assertion is unchanged.

Windows CI now uses the pinned third-party `mmozeiko/build-mesa` LLVMpipe 26.3.1
runtime, with its published archive digest checked before extraction. Only a
copy of the unchanged release executable and app-local OpenGL DLL enter a fresh
temporary runtime directory. Portable packages and release SBOMs remain separate.
The job uploads explicit software-renderer provenance and does not present its
measurements as physical GPU evidence.

The main-CI follow-up restores required dynamic exports, removes undefined stale
exports, imports the broker annotation type, reviews nine changed and six new
HTTP audit rows, and updates exact registry/timeline fixtures. A misplaced stale
job-error fixture now belongs to the metadata-only inventory regression where
its assertions are meaningful. No audit gate, test exclusion or equality check
was weakened.

Local follow-up checks: 218 Rust tests, Clippy with warnings denied, formatting
and the locked release build passed; the audit/registry files passed 153 tests;
the two affected async-job cases and two existing workflow-contract cases
passed. Full-repository Pyflakes (`src tools`) and Ruff (`src tools tests`), YAML
parsing and whitespace checks passed. New platform runtime and full integration
results must come from the subsequent candidate's checks; previous failures or
cancelled runs are not counted as passing evidence.

## Final workflow and CI corrections — 2026-11-30

Actual Linux interaction exposed duplicate egui IDs when export and resume
results appeared together. Record, export and resume receipt/response panels
now have separate stable identities; expansion stays independent across
render order changes. Checking a newly created task explicitly reports its
current goal and state. Same-title, same-status choices show a stable unique
identity suffix in both the menu and selected field, with the full identity
available on hover. Distinct titles remain uncluttered.

A repeated export/resume cycle exposed a separate transport defect. The Hub's
normal response projection removed the server-managed portable ancestry, so
the CLI could not recognize an existing shared handoff. The projection now
retains that exact ancestry alongside task scope while continuing to remove
unrelated private state. Two complete resume/export/apply cycles through a real
isolated HTTP server and actual hubctl subprocesses preserve one handoff file,
its original identity, exact parent revisions and attempt lineage, user
constraints and description. Resumed tasks stay planned with empty verification
receipts. The fixed revalidation policy occurs once; repeated user constraints
retain their order. A final native read-only preview showed the same original
handoff and reviewed revision for the selected resumed task.

Linux and Intel macOS CI exposed a refresh arriving before an identical read's
worker had retired. One canonical read intent is now coalesced and dispatched
after that matching read succeeds. Context changes, mutations, confirmation,
failed or unknown outcomes cancel it. The exact scope, view, operation and
payload are checked; writes are never queued or replayed by this mechanism.
The existing native smoke and its 20-second F5 verification bound are unchanged.

The main CI critical cohort at `eb06aae` reported 3 failures, 1,154 passes and
6 skips. Corrections preserve the exact context recovery decision at a tiny
MCP response budget, assert canonical request correlation with diagnostics
disabled, and distinguish snapshot command timeouts from the subsequent Git
identity probe. Negative scope errors retain their own terminal outcome.
Actual envelope size, exact artifact/request identities, contiguous page
offsets and complete recovered content are covered by the bounded regressions.

| Final local gate | Result |
| --- | --- |
| Complete Rust desktop suite | 226 passed |
| Rust formatting, all-target Clippy with warnings denied, locked offline release build | Passed |
| Critical context, correlation, session isolation and rollback cohort | 57 passed |
| Handoff, diagnostic projection and actual HTTP/CLI acceptance cohort | 40 passed |
| Complete response-surface audit and HTTP route registry files | 153 passed |
| Full-repository Ruff (`src tools tests`), Pyflakes (`src tools`), whitespace checks | Passed |

The completed native run at `eb06aae` is retained as platform evidence: Windows
and macOS ARM passed all six samples each; Intel macOS passed five before the
last online F5 failure; Linux passed its offline sample before the online F5
failure. All four bridge jobs and the Rust dependency audit passed. These
results establish the Windows renderer and macOS minimize corrections, but
do not substitute for fresh native or full integration checks on this revision.

## Work continuation and final interaction polish — 2026-11-30

The next product iteration adds an inventory of actual unsaved plan/task forms,
Hub/project settings and Knowledge declarations. Home exposes the first three
with direct Resume actions; a complete inventory remains accessible in the
status bar. Project, installation and native-window close transitions ask users
to keep working, review drafts or explicitly discard. No draft is automatically
saved or persisted across application exits.

Dirty cache entries are protected from eviction. Same-project task/trace links
use normal navigation and preserve both scope and selection. Task contracts
retain exact multiline criterion groups. Project configuration refreshes keep
edited values and invalidate authority when the observed baseline changes.
Confirmed writes clear only the exact submitted form, including responses that
arrive after navigating away; subsequent edits remain unsaved. New plan/task
creation receipts are handled outside the renderer, so a collapsed editor does
not prevent acknowledgement. Search is stored per view and starts empty in an
unvisited view.

Knowledge record switching stages the exact destination and revision while
retaining the current text and preview. Keep editing preserves both; explicit
discard revalidates the target. Reordered catalogs cannot retarget a selection,
and changed/missing records or unknown save outcomes preserve recoverable work.

The plan board filters All/Open/Blocked/Completed using reported work status,
separates cancelled work, searches human-readable fields before applying its
display cap, and reports loaded/matching/displayed counts. Empty inventories
and empty filter results are distinct. Declared completion and verification
remain separate. Home's project/status header and metric cards were corrected
for long titles and compact layouts.

### Observed Linux native scenarios

The release binary was exercised against the production bridge and an isolated
real Hub with a disposable Git project, with model/optional-tool startup off.

| Scenario | Observed result |
| --- | --- |
| Plan edit → Home → Resume | Original task and edited title restored in the editor |
| Change project with a draft | Guard offered Keep working, Review drafts and explicit discard; review retained the original project and text |
| Native Alt+F4 with a draft | Close cancelled; Keep working returned to the same editor |
| Confirm save, immediately navigate Home | Pending draft stayed visible until the successful receipt, then disappeared; completed result remained accessible |
| Refresh and search at 800 × 500 | Persisted title displayed, multiword search showed 1 of 3 loaded tasks, full navigation labels remained accessible |
| Blocked / Completed / Clear filters | 1 of 3, then 0 of 3 with a useful empty state, then all 3 loaded cards |
| New Knowledge declaration while dirty | Explicit decision appeared; Keep editing retained the exact title; Home listed the actual Knowledge draft |
| Discard and close a disposable draft | Native window closed after the explicit choice |

The actual interaction used 1200 × 760 and 800 × 500 Linux windows. The final
per-view search correction was separately covered by its navigation regression.
This is native interaction evidence; AccessKit pointer/render tests are listed
separately and do not substitute for OS screen-reader acceptance.

### Validation and current CI boundary

The final Rust suite passes **255 tests**, including real egui input for Home
Resume, draft dialogs, linked task navigation, Knowledge switching and board
filter clearing. Formatting, all-target Clippy with warnings denied and the
locked offline release build pass.

The previous candidate's [native run 46330378243](https://github.com/Harfusha/local-ai-hub/actions/runs/46330378243)
completed successfully: all four native jobs, all four bridge jobs and the Rust
dependency audit passed. This closes the earlier Linux/Intel repeated-F5
failure for that candidate; this new source still requires its own fresh matrix.

The same candidate's [Linux full integration job](https://github.com/Harfusha/local-ai-hub/actions/runs/46330378248/job/141558755970)
finished on Python 3.14.10 at PR merge checkout `8a278edfff75675c2d405bf1948aaf47e2937a7c`
with **18,927 passed, 228 failed, 264 skipped and four teardown errors**. It was
not a timeout. The critical cohort passed **1,165 tests with six skips**, but its
separate branch-coverage comparison failed for the extracted settings contract.

This iteration corrects typed settings provenance (`false` is not numeric zero)
and covers **26/26 branches** of the canonical contract using the existing
CI-selected audit file; the historical threshold is unchanged. Its bounded
audit/settings/gate cohort passed 214 tests. Four additional proven causes from
full integration were corrected: CLI config environment leaking between tests,
stale SSE cursor parser/encoder imports, exposure of the absolute defaults path,
and a smoke-test clock mock affecting unrelated threads. Their bounded cohort
passed 57 tests, including numeric, prefixed and escaped SSE resume identities.
The combined final source passes all **271** tests from those two bounded
cohorts in one fresh offline-guarded run. Full-repository Ruff and Pyflakes,
Python compilation and the working-checkout release check also pass.

Those four causes explain at least 80 failed reports in the old full job.
The remaining 148 failed reports and four teardown errors have not been closed
by these bounded fixes; they are not claimed to be 148 independent causes.
Full integration, historical behavioral parity, physical platform/screen-reader
acceptance, installed-service/GPU evidence and signed/notarized installation
remain open. The PR remains a draft.

## Task workspace, navigation and result review — 2026-11-30

This follow-up moves selected task results into the main workspace. Task and run
inventories begin with the goal rather than an identifier, and numeric Unix
timestamps have readable relative labels with their exact values on hover.
Contract, Run history and Verification share an exact selected-task context.
The contract prioritizes the next step, blockers and acceptance criteria; run
events retain cursor/retention limits and recorded trace links; verification
separates reported status from completion evidence and keeps missing counts
unknown. Compact headers leave useful content visible at 800 × 500.

Back/Forward and Alt+Left/Alt+Right use bounded navigation history within the
current project/installation scope. Ordinary view preservation remains the only
navigation path: confirmations or a full dirty cache cannot consume history.
Tasks and Run history each retain their own server query, status and page cursor.
Changing a selected task advances the response fence, including for a late empty
event page. Expanded forms use the main workspace; returning to results keeps
the loaded result and edited text.

The Activity window provides search, outcome filters, scope labels and readable
cards for running operations and retained results. Batch dismissal rechecks and
removes only visible explicit successes. Failed, unknown and unreported results
remain distinct; neither dismissal nor navigation repeats a write. Current-view
failures appear in a scoped card, including on Home. Its Reload action uses the
ordinary current-view read and is disabled during confirmation.

Two linked journeys are now explicit. Jobs and work orders open their exact task
contract even when the saved Tasks inventory has an unrelated status filter.
The plan-task chooser carries its clean plan/task/revision selection into Tasks;
the selected task exposes Link to plan task with the existing exact confirmation.
Dirty task/plan forms and changed project references cannot be overwritten, and
invalidated plan revisions require reloading the plan.

### Production bridge correction

Actual native interaction found that `task/get` incorrectly required mutation
confirmation. The dispatcher now exempts only this read, after checking its
explicit action allowlist. Revise, complete, fail and transition still require
the boolean `true`; their root, identity, reason, revision and completion-gate
checks remain in place. The actual HTTP/IPC acceptance path verifies read-only
contract/history/verification, rejects a foreign root or missing task, rejects
each unconfirmed mutation without changing the stored task, and keeps premature
completion blocked. The client does not fabricate a confirmation for reads.

### Native interaction evidence

These checks used compiled native Linux windows against the real one-shot bridge
and an isolated loopback Hub with a disposable Git project. Local model and
optional-tool startup were disabled. The task/draft/activity checks used the
debug build; the final plan-link and error-recovery checks used the final locked
release build.

| Scenario | Observed result |
| --- | --- |
| Task inventory → Contract at 800 × 500 | Goal and next step remain visible beneath the compact section controls |
| Contract → Run history → Verification | Actual scoped reads succeed; recorded events and missing evidence are readable |
| Edit goal → Home → Back → Edit → Alt+Right → Resume | Exact edited goal survives, and Home resumes the original editor |
| Read finishes after leaving the view → Activity | Retained result appears under the current workspace; search, Needs attention and Clear filters work |
| Invalid project path → read failure → correct project | Visible request failure is replaced by the valid project's board |
| Clean plan task → execution chooser → selected contract | Link to plan task remains visible at 1200 × 760 and 800 × 500 |
| Link to plan task → confirmation → Escape | Exact root, plan task, execution task and revision are displayed; Escape cancels before dispatch |

The last scenario establishes the corrected native navigation and confirmation;
it does not claim a new backend binding receipt. Existing backend binding guards
remain authoritative. AccessKit/pointer regressions separately cover both linked
job/order buttons, dirty drafts, invalidated plan revisions, previous scopes,
late responses and compact geometry. They do not establish OS screen-reader
acceptance.

### Final local validation for this follow-up

| Check | Result |
| --- | --- |
| Complete Rust desktop suite | **293 passed** |
| Rust formatting, all-target Clippy with warnings denied, locked offline release build | Passed |
| Combined seven-file Python cohort, including complete desktop controller and HTTP acceptance files | **518 passed, 6 skipped** |
| Full-repository Ruff (`src tools tests`), Pyflakes (`src tools`), Python compilation | Passed |
| Working-checkout release check (`--allow-installed`) | Passed |

The six skips are five Windows-only cases and the existing opt-in detached
supervisor smoke. The plain release check identified the editable installation's
`src/local_ai_hub.egg-info`; the prescribed `--allow-installed` working-checkout
mode passed without removing files or relaxing release-tree rules.

The Python cohort also repairs five test files whose fixtures no longer matched
the extracted module owners and canonical scope contracts. The corrections patch
the real HTTP app owner, preserve proxy assignment/restore coverage, capture
current project/worktree/snapshot identity, assert root-scoped incident lookup,
and inject pipe/wait failures only into their owning modules. New negative scope
cases reject access before reading events; stdout and stderr fault tests retain
partial output and verify cleanup and uncached retries. At least 12 failed
reports and four teardown errors were reproduced locally before these bounded
fixes. No production authorization or completion guard was weakened.

### Latest completed CI boundary

The preceding candidate [c9f4b79](https://github.com/Harfusha/local-ai-hub/commit/c9f4b796c7dfee97f4686b824c2f28c20eb68b77)
has a successful [native workflow](https://github.com/Harfusha/local-ai-hub/actions/runs/46336491660):
all four native jobs, four bridge jobs and the dependency audit passed. Its
[main CI](https://github.com/Harfusha/local-ai-hub/actions/runs/46336491865)
also passed the previously failing critical coverage gate, but full integration
remains unsuccessful:

| Full integration job at c9f4b79 | Passed | Failed | Skipped | Errors |
| --- | ---: | ---: | ---: | ---: |
| [Ubuntu / Python 3.14](https://github.com/Harfusha/local-ai-hub/actions/runs/46336491865/job/141578089576) | 19,035 | 143 | 264 | 4 |
| [Windows / Python 3.14](https://github.com/Harfusha/local-ai-hub/actions/runs/46336491865/job/141578089528) | 19,151 | 139 | 152 | 5 |
| [Windows / Python 3.11](https://github.com/Harfusha/local-ai-hub/actions/runs/46336491865/job/141578089548) | 19,146 | 144 | 152 | 5 |

Only those three selected matrix cells ran the complete integration suite; the
other integration cells skipped that step. Their successful job status is not
evidence of nine additional full-suite passes. The current bounded corrections
do not establish full integration success; fresh CI must assess the published
follow-up. Historical behavioral parity, physical Windows/macOS and screen-reader
acceptance, installed-service/GPU/performance evidence and signed/notarized
release installation remain open. The PR remains a draft.

## Focused parity repairs — 2026-11-30

- Project configuration now exposes validated `entry_points` and `pinned_context` through the canonical read API and typed desktop editor. Writes keep the existing revision confirmation, preserve TOML comments, and reject absolute, traversal and glob paths.
- Approved command fields carry integer bounds in the canonical catalog; the bridge and desktop form enforce required fields and catalog bounds. Request history distinguishes unknown outcomes from failed responses. Knowledge choices with duplicate labels no longer expose internal IDs. RAG workspace paging reports a stale offset safely when the inventory shrinks.
- Trace search now filters the retained metadata set before count and paging, while preserving request and other filters. It searches metadata/project labels, not stored request bodies. Settings validation rejection keeps the draft and its revision for correction; revision conflict or unknown transport outcome keeps edits but fences the stale revision; success follows existing cleanup.
- Focused verification on this working candidate: 335 Python tests across five explicitly selected modules passed; seven targeted Rust regressions passed. Scoped full-suite verification remains deferred until implementation closes. Interactive Settings, global trace-search performance, OS screen-reader, physical Windows/macOS, and installed/signed release acceptance remain unverified.
- Workflows `46437159861` (CI) and `46437159687` (Native desktop) are for the earlier pushed commit `f8ef494b`, not these working-tree changes. They were in progress at the latest check; fresh exact-candidate CI is required after publishing this batch.

## Historical branch snapshots retained during reconciliation

The following records preserve older branch evidence and requirements. Their
source document revisions are named explicitly; none of these records is a
fresh verification of the present checkout or release candidate.

### Git Change Intelligence snapshot — `566d697cb89eca6a4a2db75de31001232ec92352` (`origin/feat/git-change-intelligence`)

At that documented snapshot, **Changes & commits** covered repository selection,
bounded summary/detail pages, review declarations, staging preview/apply,
ordered commit-sequence preview and exact-tree verification, publication,
recovery inspection, and read-only PR/release drafts. Hunk choices were tied to
observed atom identities; operations required current observation and preview
revisions; incomplete snapshots and missing receipts blocked publication. The
record referred to [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) for its
API contracts, limits, and evidence.

The snapshot recorded typed status and staging controls, exact-tree receipts,
sequence controls, recent commit inspection, and publication reconciliation.
Its traceability record reported 19 focused server/process tests, 4
desktop/client bridge tests, and 8 Rust sequence tests. A local Windows binary
remained alive with a native window handle for five seconds; that showed launch
only. Published-head CI was stale relative to that candidate. Interactive and
assistive-technology workflows, candidate CI on Linux/Windows/macOS, package
install/update/recovery, responsiveness/resource use, and end-to-end operator
review remained open. These are historical snapshot statements, not current
receipts.

### Verified Execution Engine snapshot — `33196c93f7412c4369812ef9176ed7f558659730` (`origin/feat/verified-execution-engine`)

The source report recorded a 2026-11-28 baseline: eframe/egui 0.31.1; 20
Windows Rust desktop tests, release build, portable ZIP packaging, and cutover
guard passed; desktop CI bridge selection 227, desktop-control 40,
environment-isolation 3, and critical Python cohort 2,012 passed / 13 skipped /
16,941 deselected; Ubuntu 22.04 Rust tests 19, release build, and three
60-second Xvfb smoke runs passed. It explicitly said those baseline results
were not receipts for the then-current candidate and did not prove full UI,
macOS, or physical-hardware acceptance. PR #12 was reported Draft without usable
required-check results.

That report identified the 2026-11-28 working candidate as `f89bdb4c` and
recorded plan-bound steering through `plan_reconcile_steering`, with targeted
evidence of 79 desktop bridge tests, one Rust request test, three plan
reconciliation persistence/replay/stale-revision tests, and the desktop cutover
guard. Its 2026-11-29 follow-up reported 16 `execution::` Rust UI tests and 79
bridge tests on that dirty candidate. These dated results do not establish
current-head CI, live UI acceptance, authorization/session binding, or
cross-platform runtime acceptance.
