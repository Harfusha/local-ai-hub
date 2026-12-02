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

| Component | Responsibility and boundary |
| --- | --- |
| [Shell](../desktop/src/shell.rs), [navigation](../desktop/src/navigation.rs) and [views](../desktop/src/views.rs) | Native controls, project selection, view history, scoped drafts and explicit operation review. There is no embedded browser engine or resident Python GUI. |
| [Transport](../desktop/src/transport.rs) | One-shot child processes receive bounded JSON through stdin and return bounded JSON through stdout. Worker execution, deadlines, stderr progress and output draining keep process work outside the UI render path. No extra listener or persistent bridge service is opened. |
| [Adapter](../tools/desktop.py) and [dispatch](../tools/desktop_dispatch.py) | Named, allowlisted operations select one handler. Domain modules own activity, coordination, observability, models and state. Requests use the selected installation, configuration and repository root. |
| [Operator catalog](../tools/desktop_operator.py) | Administrative operations have declared fields, types, bounds and mutation confirmation. The desktop does not accept arbitrary shell commands, executables or HTTP routes. |
| [Task contracts](../tools/desktop_contracts.py) and [plan drafts](../desktop/src/plan_draft.rs) | Typed acceptance criteria produce the Agent OS verified execution contract. Plan binding carries the saved graph, exact task/session identity and observed revision. |
| [Launcher](../tools/hubctl.py), [installer](../tools/install_desktop.py) and [release verifier](../tools/verify_desktop_release.py) | Select a verified, versioned native installation. Hub and Python installation remain explicit. A missing binary produces an error instead of choosing an unversioned executable. |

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
| Results and history | Activity distinguishes successful, failed, unknown and unreported outcomes. Batch dismissal applies only to explicit successes. Navigation restores filters, records and drafts without replaying writes. Exact task/trace links override unrelated inventory filters. |
| Bounded work | Inventory pages, cursor reads, process output and inspector rendering are bounded. The generic inspector caps flattened fields at 12,000 and adapter responses at 8 MiB. Missing collections are distinguished from empty collections. |
| Freshness and visibility | The focused health cycle is lightweight and runs at 30-second intervals. Per-view refresh and F5 coalesce work for the active scope. Opt-in following pauses when hidden; background rendering does not create unrestricted polling. |
| Honest telemetry | Missing, unavailable, stale, estimated and measured values remain distinct. Charts retain gaps instead of substituting zero. Loaded-page counts, sampled requests and recorded outcome events are identified as such. Credentials and sensitive fields remain redacted. |
| Native usability | The expanded sidebar lists every view in its section, with a section filter and automatic selected-view reveal. Ctrl/Cmd+K searches all views; Ctrl/Cmd+L selects a project; Ctrl/Cmd+F focuses search; Back/Forward and Alt+Left/Right restore navigation. Compact windows retain the complete More views menu. Narrow/wide layouts, light/dark/system appearance, keyboard focus and text labels remain usable without relying on color alone. |

## Capability and acceptance matrix

Each row describes a current implementation contract. The automated evidence
map below identifies its tests. Implementation and headless coverage do not
replace the platform checks in **Remaining release acceptance**.

| Capability | Native surface | Required behavior and acceptance boundary |
| --- | --- | --- |
| Connection and lifecycle | Home, toolbar, Service health | Show online, offline, warming and stale states. Explicit start is idempotent; restart/stop use verified process ownership. Never kill an unrelated listener. Hub lifetime is independent of window lifetime. |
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
| Projects | Project inventory and Indexing controls | Register/reindex/pause/resume/unregister and purge use explicit targets. Global preprocessing/cleanup confirms broader scope. Show phases, progress, counts, hashes, age and errors; search/filter/sort pages of at most 100 entries. Group Git worktrees without dropping entries. |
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
| Vision input | Vision workspace | Native PNG/JPEG selection inspects decoded format, dimensions, byte size and hash. Before confirmed transmission, re-read and validate the exact bytes; changed input fails review. Bounded results link to the exact request trace. |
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
