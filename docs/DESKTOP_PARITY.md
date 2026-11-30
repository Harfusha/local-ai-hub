# Native desktop acceptance register

Status (2026-11-28): **native desktop implementation is present; complete
workflow parity and cross-platform runtime verification remain open. Do not
merge as a completed release.** This is the required feature/verification register;
status must track the authoritative repository plan and current receipts.
Previously recorded baseline evidence: Windows 20 Rust desktop tests, release build, portable
ZIP packaging, and cutover guard passed. The desktop CI bridge pytest selection
passed (227), desktop-control tests passed (40), test-environment isolation
passed (3), and the critical Python cohort passed (2,012 passed, 13 skipped,
16,941 deselected). Ubuntu 22.04 Linux tests (19), release build, and three
60-second Xvfb smoke runs passed. The Linux binary ZIP was packaged with host
Python 3.13; Jammy's Python 3.10 could not run the packager's `hashlib.file_digest`
call. These do not prove full UI parity or macOS/physical-hardware acceptance.
These baseline results are not current-candidate receipts. PR #12 was last
observed as Draft without usable required-check results. No row below is accepted as fully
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
are CI artifacts, not signed installers. `desktop/Cargo.lock` is tracked in
this branch; Windows dependency resolution, release build, and
portable package creation passed locally. Reproducible cross-platform
packaging, signed installers, runtime portability, GPU/driver behavior, and
resource consumption remain unmeasured.

## Page-level parity matrix

"Partial" means a real implementation exists but not all fields, actions or
error semantics are covered. No row has passed complete end-to-end parity
acceptance yet.

| Capability / workflow | Desktop location | Current coverage | Acceptance verification still required |
|---|---|---|---|
| Overview: live workload, health, metrics, hotspots | Overview, Hardware | Partial: endpoint snapshots, recent request duration chart, health and project progress; no full workload drilldown | Compare cards, periods, health/warming/stale states and workload drilldowns |
| Requests: scheduler, active API, async jobs, work orders, history | Requests, Trace index | Partial native recent-request and trace tables, bounded trace event pages, endpoint analytics | Compare filtering/paging, cancellation, retry, trace links, job failures |
| Tasks: contracts, tasks, memory, incidents, run history, trace inspector, vision review, endpoint analytics | Tasks, Memory, Incidents | Partial scoped lists, create/get/complete/fail, repository fact record/delete, incident record, bounded trace event pages | Create/complete/fail tasks with receipt gate, memory and incident forms, trajectories, trace and vision review |
| Verified execution graph: obligations, dependencies, revisions and blockers | Work Center, Plan execution | Work Center pages hierarchy and receipt history with snapshot identities, exposes contract revision, submits confirmed standalone amendments through checkpoint CAS and plan-bound steering through the canonical plan/spec revision and persisted-binding checks, reports blocking problems with opt-in historical sharing, submits signed dispositions for Hub verification, previews/applies approved Git knowledge candidates using Hub digest and file-revision CAS, and renders bounded structured critic status, identity, revision, reasons, exact criterion mappings and cited findings when the server supplies them. Missing critic data is labeled unrecorded. | Live UI acceptance for operator authorization, privacy and signature rejection; task/session binding rejection, steering replay, critic invalidation and required-review completion gate; page navigation and changed-snapshot behavior |
| Coordination: plans, board, dependencies, locks, semaphore | Plans, Plan board, Semaphores, File leases, Worktrees | Partial native Kanban and verified progress, plan create/update and task edit/delete with expected revision, semaphore/lease/worktree actions and briefing | Scope isolation, revision conflict, board editing, semaphores, worktree release, lease owner checks |
| Projects & preprocessing | Projects | Partial status and project config reads, register/reindex/pause/resume/unregister and global controls | Register, configure, remove, pause, resume, progress and unavailable indexes |
| Commands | Commands, Worktrees | Read-only broker counters, bounded active execution metadata and blocked reasons; scoped worktree reads/actions; raw command text stays hidden | Approved broker actions and live UI acceptance; never bypass policy |
| Models & search | Search workspaces, Hardware, Overview | Partial snapshots, model inventory, benchmark, two-route comparison, and telemetry report with a selectable 1–365 day window | Model compare, runtime inventory, statistics, profiles, cache, agents, route/token/latency metrics, evals, benchmarks, Laya, embedding/rerank, optimization |
| Service health | Service health, Diagnostics, toolbar | Partial log tail/doctor + start/stop/restart, encrypted diagnostics export in Transfers | Counters, fingerprints, circuits, crash journal, process history, export/password, log search/copy, actual service lifecycle |
| Settings | Settings — activity mode, toolbar | Partial config read, activity mode, telemetry mode, selected feature flags and override reset | Typed full config forms, validation, redaction, persistence, reset/restart-required and partial failures |
| Managed updates | Settings → Updates | Managed release check and explicit install of a reviewed version/revision candidate | Verify current/stale candidates, check and installer failures, rollback, restart, migration backup/recovery, and managed/unmanaged eligibility |
| Transfers | Transfers | Partial bounded ZIP export/import and encrypted diagnostics export with returned password | Export/import ZIP, scope, password, integrity, failure and cancellation |
| Activity | Activity | Partial bounded event snapshot and focus-only SSE follow with cursor/deduplication | Cursor, filters, SSE, pause, stale/reconnect and detail modals |
| Global control menu | Toolbar / maintenance selector | Partial: mode, DB optimization, expired cache, stale agent cleanup, detailed telemetry toggle/purge, stats purge, global preprocessing | Detailed telemetry consent and purge, stats purge, preprocessing pause/resume, diagnostic results and failure states |
| Service unavailable | Toolbar | Explicit Start and unreachable state; no implicit autostart | Cold start, supervisor already warming, permission failure, timeout, restart failure, close during transition |
| Desktop and service independence | Window close | No stop on close; busy close blocked | Start/stop via CLI, externally stopped Hub, desktop relaunch, concurrent operations |
| HTTP and MCP contracts | Service, desktop adapter | Existing supported contracts remain available through the authenticated Hub routes; browser rendering is not part of the runtime | Verify authenticated API/MCP integration, scope enforcement and clean packages |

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

- Complete workflow parity across native screens, supported HTTP/MCP routes and
  CLI registries.
- Complete native typed screens, remaining forms, action-specific errors, paging, searches, charts,
  cancellation, config and transfer handling, packaging/launchers.
- Verify authentication and scope with real configured clients, current API/MCP
  contract conformance, offline/online lifecycle, accessibility, and resource usage.
- Keep the native desktop client as the only shipped UI. Preserve the supported
  HTTP API and MCP contracts.

## Current cutover blockers

- Native behavior coverage is not yet complete; this is an open feature-parity
  gate.
- Managed update controls now support checking and explicit installation of a reviewed version/revision candidate. Detailed vision review, complete settings/editor flows, full stream/history parity, and advanced command/agent controls remain incomplete. Windows and Linux portable ZIP checks passed locally; signed installers and macOS package acceptance remain open. Existing backend endpoints remain intact; do not weaken auth or remove backend tests to force a green suite.
- That recorded worktree passed the listed checks, but it did not prove full desktop/service lifecycle, API/MCP end-to-end regression, or three-platform runtime/resource acceptance.

## Historical implementation evidence

- Remote refs checked 2026-11-28: current `origin/master` (`8fa0dbf`) is an ancestor of local HEAD (`74c15f7`). Local HEAD is 26 commits ahead of the PR branch ref (`653454c`); about 194 paths remain uncommitted, so no current-head CI has run.
- The desktop cutover guard verifies that the native client and supported service
  routes are wired without a browser UI runtime.
- Native controls now include task paging, vision PNG/JPEG review, scoped SSE, typed settings, explicit local update confirmation, revision-aware plan actions, asynchronous work status/results/cancellation, memory/task enums, portable ZIP packaging and SHA-256-verified atomic binary installation.
- Status views now send the canonical `scope=process`; the HTTP route rejects
  unknown or repeated scope values instead of silently treating them as process
  scope. Targeted HTTP and desktop-control tests: 114 passed. This does not close
  the broader desktop parity or live-UI acceptance gates.
- Telemetry report exposes a validated 1–365 day reporting window in the native
  desktop. Bridge tests: 102 passed; the Rust request test passed. Model/runtime
  inventory parity and live UI acceptance remain open.

## Latest implementation evidence

- Current candidate focused VEE desktop checks: 22 Rust execution projection
  tests and 102 desktop-control bridge tests passed. Live UI, configured Hub,
  and platform runtime acceptance remain open.
- On 2026-11-28 the active worktree is at `f89bdb4c` on `feat/verified-execution-engine`; fetched `master` is `8fa0dbf3` and is an ancestor (`231 0` from `git rev-list --left-right --count HEAD...FETCH_HEAD`). The branch is 34 commits ahead of its fetched feature remote and has extensive uncommitted changes. Do not merge or publish this dirty candidate.
- This continuation added plan-bound steering to the native Work Center through the canonical `plan_reconcile_steering` route. Targeted evidence: desktop bridge tests 79 passed; the new Rust request test 1 passed; plan reconciliation persistence/replay/stale-revision tests 3 passed; desktop cutover guard passed; `git diff --check` passed with existing line-ending warnings.
- Fresh targeted verification on the current dirty candidate (2026-11-29): `cargo test execution::` from `desktop/` passed 16 Rust execution UI tests; `python -m pytest tests/test_desktop_control.py -q` passed 79 bridge tests. These do not close live UI, authorization/session-binding, cross-platform, or current-head CI gates.
- Full test suite remains intentionally deferred until implementation is complete. Live desktop authorization, actual task/session binding, cross-platform runtime, current-head CI, semantic review, and PR protection status remain unverified. `gh auth status` reports no authenticated GitHub host; no merge was attempted.
