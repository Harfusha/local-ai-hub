# Native desktop parity and acceptance

[Documentation index](README.md) · [Desktop usage](DESKTOP.md) · [Testing](TESTING.md)

This guide maps the checked-in desktop and CLI contracts and identifies the
evidence needed to accept them. Source presence, a passing unit test and an
installed user journey are different levels of evidence. The current release
candidate has consolidation defects under repair in
[PR #13](https://github.com/Harfusha/local-ai-hub/pull/13).

The November migration reports, screenshots, test counts and branch snapshots
are preserved in [the dated parity archive](history/2026-12-01-desktop-parity.md).
They retain their own revisions and limitations. They are not current receipts,
and adding their overlapping test counts would give a misleading total.

## Source contracts

| Surface | Source of truth | What its presence establishes |
| --- | --- | --- |
| Native navigation and forms | [navigation.rs](../desktop/src/navigation.rs), [views](../desktop/src/views/) | Implemented destinations, fields and interaction logic. |
| Native transport | [transport.rs](../desktop/src/transport.rs) | JSON request/result limits, process deadlines and failure handling. |
| Local bridge | [desktop.py](../tools/desktop.py), [desktop_dispatch.py](../tools/desktop_dispatch.py) and its domain dispatch modules | Named operations and server calls; reads use `HubClient(auto_start=False)`. |
| Approved CLI operations | [desktop_operator.py](../tools/desktop_operator.py) | Fixed operation names, typed fields, required repository roots and mutation confirmations. |
| CLI entrypoints and flags | [hubctl.py](../tools/hubctl.py) | Parser/dispatch contract; the inventory below does not certify every path as working. |
| Runtime settings | [operator_settings_contracts.py](../src/local_ai_hub/operator_settings_contracts.py) | Editable setting allowlist and typed provenance; other configuration remains outside the Preferences form. |
| Build and distribution | [Cargo.toml](../desktop/Cargo.toml), [desktop CI](../.github/workflows/desktop.yml), [installer](../tools/install_desktop.py) | Declared toolchain, platform jobs and installation checks; actual results belong to a tested revision/artifact. |

The renderer is Rust/egui. A short-lived Python bridge performs named operations
against the existing service or fixed local CLI catalog. Closing the native
window leaves the Hub running. Lifecycle changes use explicit controls;
project selection does not start a service or change a repository implicitly.

## Workflow coverage

Use [Desktop](DESKTOP.md) for the actual navigation and form behavior. This
matrix groups the journeys that must be checked together; it does not label
them verified merely because the components exist.

| Workflow | Native surface | Acceptance focus |
| --- | --- | --- |
| Connect and choose a project | Home, project chooser, Projects | Offline/online startup, correct installation/root, long paths, reconnect and error recovery. |
| Plan, run and verify work | Plans, plan board, Tasks, Work Center, runs | Exact plan/task/session identity, typed criteria, steering, stale revisions, completion gates and real evidence. |
| Continue unfinished work | Draft cards, per-view workspace state, Activity | Preserve drafts across navigation, scope-change/close decisions, late results and unknown write outcomes. |
| Manage knowledge | Search, declarations, handoffs and approved operations | Current source/freshness, review before mutation, revision conflicts and portable handoff provenance. |
| Inspect activity | Requests, traces, logs, observability and task inspection | Recording/retention limits, missing versus empty data, paging, follow/pause, scope fencing and original captured content. |
| Review local changes | Changes & commits | Complete observation, exact selected paths/hunks, staged trees, preview digests, fresh verification and recovery. |
| Operate models and configuration | Models, hardware, Preferences and activity mode | Configured versus installed/loaded models, explicit costly actions, typed settings and restart requirements. |
| Maintain an installation | Diagnostics, Updates and client integrations | Independent service/desktop results, ownership, update/rollback, headless preference and platform launchers. |

## CLI entrypoint inventory

The parser and bridge remain authoritative. Native counterparts below identify
the intended operation, not permission to dispatch arbitrary CLI arguments.
Commands with several subcommands require their own end-to-end checks.

| CLI action | Native counterpart | Contract boundary |
| --- | --- | --- |
| `status` | Home, Runtime health and Observability | Read reported availability; unavailable measurements remain unknown. |
| `start` | Start Hub | Explicit lifecycle operation for the selected installation. |
| `stop` | Stop Hub | Service lifecycle is independent of closing the window. |
| `restart` | Restart Hub | Preserve errors from stop/start rather than assuming success. |
| `watch` | Focused refresh and optional live follow | Native cadence replaces the terminal presentation loop. |
| `desktop` | Native executable or platform launcher | Requires an installed versioned binary or release build under the Hub root. |
| `service-status` | Service status / Supervisor status | Read the selected installation's reported supervisor state. |
| `agent-state` | Approved action: Agent storage inventory | Bounded storage inventory; not a complete backup. |
| `cleanup` | Maintenance / approved cleanup actions | Confirmation for cleanup; offline requirements for database optimization. |
| `clean` | Approved action: Clean build/cache files | Named cleanup scope; not arbitrary file deletion. |
| `generate` | Generate agent artifacts | Deployment to configured clients is a separate selected field. |
| `tasks` | Tasks and task detail | Preserve root, task, revision, state-transition and completion evidence checks. |
| `plans` | Plans and plan board | Use canonical plan interfaces and observed revisions. |
| `memory` | Memory and approved compaction | Agent OS memory and repository knowledge have different contracts. |
| `doctor` | Diagnostics | Installation/dependency checks do not establish full runtime acceptance. |
| `logs` | Service logs | Follow, source/cursor identity and retention remain explicit. |
| `pause` | Activity mode | Explicit mode change with operation-specific effects. |
| `resume` | Activity mode | Return to the selected active mode explicitly. |
| `mode` | Activity mode selector | Report entry/drain errors separately from the selected mode. |
| `compress-instructions` | Instruction compression | Stage, review, digest-bound apply and restore; no direct apply during inference. |
| `caveman-compress` | Unsupported parser remnant | Still accepted by this consolidated parser. Use `compress-instructions`; removal is an unresolved consolidation defect, not a supported compatibility path. |
| `client` | Client integrations and approved actions | Detect/preview and confirmed inject/remove/config operations. |
| `knowledge` | Knowledge and approved operations | Typed records, batch review, remediation and task handoffs. |
| `changes` | Changes & commits | Bounded summaries, staging, ordered sequence verification/publication and recovery; no remote push. |
| `execution` | Work Center and plan execution | Canonical task/plan verification projections and critic checks. |

## CLI option contract crosswalk

This crosswalk accounts for the current parser options without promising that
every CLI flag is an editable native field. Where the desktop deliberately
uses a narrower typed contract, the distinction is part of its coverage.

| CLI options | Native representation or limit |
| --- | --- |
| `--root`, `--config` | Selected repository and installation/configuration; preserve their scope on every operation. |
| `--client`, `--dry-run`, `--apply` | Client detection, preview and confirmed named mutations; no free-form CLI input. |
| `--install` | Selected deployment for generated agent artifacts. |
| `--all-agents`, `--model`, `--staging-dir` | Instruction compression scope, model and staging-directory controls. |
| `--manifest`, `--manifest-sha256` | Reviewed instruction manifest and exact digest for apply/restore. |
| `--task-id`, `--status`, `--complete`, `--fail`, `--reason` | Task selection/filtering and explicit transitions with the backend completion gate. |
| `--critic-review` | Independent critic action in Work Center; a model response alone is not verification. |
| `--scope`, `--key`, `--compact` | Memory selection and bounded approved compaction. |
| `--query`, `--limit` | Surface-specific server searches and page limits; loaded-page filtering is separate. |
| `--record-file`, `--operation-id`, `--project-id`, `--knowledge-mode` | Typed Knowledge forms and fixed catalog operations with exact identities. |
| `--expected-revision`, `--preview-digest` | Observed revision and reviewed preview; re-observe after relevant changes. |
| `--include-historical-verification`, `--handoff-id` | Scoped handoff preview/publication/resumption; historical evidence does not complete a new task. |
| `--base`, `--head`, `--changed-path` | Knowledge/Changes comparisons and path impact; explicit selected revisions and paths. |
| `--finding-id`, `--subject-digest`, `--decision` | Knowledge finding review/remediation with the current subject. |
| `--problem-id` | Execution CLI problem selection; consult the execution surface for its supported scoped projections rather than assuming a generic problem editor exists. |
| `--verification-file` | Native structured verification manifest. The desktop runs only configured `git_commit` policy commands; CLI supports operator-defined checks. |
| `--rerun-checks` | CLI option for fresh verification. The desktop's typed request does not expose a matching force-rerun field. |
| `--hunk-id`, `--allow-mixed-staged`, `--expected-tree` | Exact hunk/path selection, explicit mixed-staged choice and observed Git tree. |
| `--change-limit`, `--change-offset`, `--continuation-revision`, `--current-observation-revision`, `--continuation-token` | Bounded Changes pages tied to the observed snapshot; preserve returned continuation values. |
| `--vacuum`, `--ports` | Approved database optimization and listener inspection; port inspection does not signal a process. |
| `-f`, `--follow` | Explicit focused log/event following with pause and cursor limits. |
| `--json` | Typed native results and an explicit raw inspector; not terminal output embedded in the UI. |
| `--no-auto-start` | Desktop bridge reads use `auto_start=False`; approved CLI operations append this option. Lifecycle buttons remain explicit. |

## Verification

Run the relevant bounded checks from [Testing](TESTING.md#native-desktop).
Source/CLI inventory checks, Rust interaction tests, real HTTP/bridge tests,
native window smoke and installed acceptance answer different questions.
Record the exact revision, platform, command, result and any skipped cases.

The [native workflow](../.github/workflows/desktop.yml) defines Linux, Windows,
macOS Intel and macOS Apple Silicon builds and bridge jobs. Its window tests
record repeated offline/online idle, active and minimized samples. Linux CI
uses a virtual display/software rendering; Windows smoke also uses a separate
pinned software-rendering runtime. Neither establishes physical GPU behavior.
Old green jobs and build-only results do not validate later source changes.

## Remaining acceptance gates

| Gate | Required evidence |
| --- | --- |
| Source and contract consistency | Current CLI inventory, cutover guard, bridge contracts and relevant Python/Rust checks pass together. |
| Native workflows | Actual navigation, keyboard use, compact/large layouts, drafts, pagination, errors and confirmation journeys on supported platforms. |
| Accessibility | Real platform screen-reader and focus behavior; widget labels or AccessKit tests alone are insufficient. |
| Installed lifecycle | Clean install, service start/stop/restart, update, recovery, disabled service and headless behavior for the tested payload. |
| Models and resources | Real selected backend/model/hardware evidence plus measured latency, memory and CPU; keep desktop and service measurements separate. |
| Distribution | Exact tested binary/archive, checksums, launchers, required Windows signing and macOS signing/notarization, and fresh release CI. |

## Current cutover blockers

At the documentation baseline, consolidation reintroduced retired UI sources,
and Python compilation/collection has known errors. The CLI also retains the
unsupported `caveman-compress` remnant noted above, while its retirement test
requires rejection. Preserve these checks and repair their implementation;
do not rewrite a historical result into a current pass.

See [the baseline record](history/2026-12-01-documentation-baseline.md) and
[PR #13](https://github.com/Harfusha/local-ai-hub/pull/13). Reassess the gates on
the integrated repair revision. This guide is neither a live task board nor
authority to merge a PR or publish a release.
