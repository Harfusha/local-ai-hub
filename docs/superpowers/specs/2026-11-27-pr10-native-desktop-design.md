# PR #10 Native Desktop Cutover — Design Specification

**Status:** Active user-approved scope, 2026-11-27
**Source:** User-provided “GOAL: Complete Local AI Hub PR #10, native Rust desktop application and full dashboard replacement”, sections 1–35.
**Repository:** https://github.com/Harfusha/local-ai-hub
**Pull request:** https://github.com/Harfusha/local-ai-hub/pull/10
**Target:** the existing `master` checkout. PR #10 is a historical reference.

## Goal

Finish the production-ready native Rust desktop application and complete replacement for the old web dashboard. Work includes all supported operator workflows, security and reliability, measured performance, supported platforms, installer/updater, documentation, validation, independent audit, publication and verification of the deployed candidate. The original document supplies the feature scope.

## Binding compatibility decision

The user's latest instruction overrides any conflicting text in the original goal or existing code/docs:

- No backward compatibility and no legacy runtime behavior.
- Only allowed exception: one-time migration executed as part of updating an existing installation.
- The updater may detect and migrate old dashboard-era configuration/state exactly once, safely and idempotently. After success, remove obsolete state where safe and record a durable completion marker. A failed/incomplete migration must be recoverable without enabling an old runtime path.
- Do not retain a dashboard CLI alias, old UI HTTP routes, compatibility shims, fallback web UI, duplicate frontend, legacy setting semantics, or runtime branches solely for old callers/data. Remove obsolete routes and entrypoints.
- Keep currently supported canonical Hub HTTP, MCP, and CLI operations where required by the product. This is active functionality, not a legacy alias or compatibility layer. Update callers and documentation to canonical interfaces.
- Do not delete data or introduce a migration beyond the single authorized upgrade migration.

## Architecture and product scope

1. **Architecture:** Standalone native Rust UI using egui/eframe or justified native alternative. No Electron, Chromium, WebView, local web frontend, parallel Python GUI, unnecessary resident helper, or mandatory cloud service. Existing Python Hub owns business logic and canonical data. Desktop uses bounded, typed, allowlisted IPC and shares contracts with CLI/HTTP/MCP. Preserve independent desktop/Hub lifecycles and one source of truth.
2. **Dashboard parity:** Reconstruct relevant historical HTML/TypeScript controls, dynamic workflows, dialogs, tables, charts, filters, keyboard actions, polling/events, loading/error behavior and behavioral tests. Map each to verified native equivalent or justified obsolete removal. No relevant capability may be lost.
3. **CLI parity:** Inventory current subcommands, arguments and errors, including newer commands on master. Provide fit-for-purpose native controls, not a shell console or generic form. Respect canonical authorization.
4. **Operational overview:** Real service/workload, scheduler, jobs, endpoint health, request counts/latency/errors, token/model use, cache/preprocessing/projects, CPU/GPU/VRAM/RAM, bottlenecks, time ranges and drilldowns. Distinguish zero, unavailable, stale, unknown and measurement error.
5. **Requests and execution:** History/active requests, queues, running jobs, recovery journal, work orders and traces; correct filters, sort, paging and links; safe cancellation/continuation/retry; distinguish failed from unknown outcomes and prevent unsafe duplicate mutation.
6. **Agent OS:** Scoped task contracts, lifecycle, criteria, checkpoints, attempts/history/trajectory, receipts, completion gate, blockers, related plan/work orders; completion requires authentic evidence.
7. **Plans and coordination:** Plan lifecycle/editor, task graph/order/dependencies, criteria, blockers, verified/declarative progress, Kanban/briefings, revision fencing, cycle prevention, semaphores, leases and worktrees; respect scope and owner checks, avoid lost updates/upserts.
8. **Memory, incidents, knowledge:** Supported scopes, search/detail/provenance/confidence/quarantine/removal, incidents/root cause/lessons, knowledge audit/migrations/batches/handoffs; Git-first and canonical Hub data only.
9. **Projects/preprocessing:** Registration/config/removal/purge, scoped reindex/pause/resume, progress/backlog/index/embedding/RAG freshness and errors; clear stale UI state on scope changes.
10. **Commands/resources:** Running/blocked command history and reasons, worktrees, file leases, semaphores and supported resource/GPU leases; no privileged generic executor; confirm exact destructive target.
11. **Models/inference/RAG:** Configured/installed/resident models, provider/backend/profile/routing/fallback, statistics/cache/agents/routes/tokens/latency, benchmarks/evals/embeddings/rerank/RAG/Laya/hardware and supported model controls. Separate installed from resident/unknown; expensive operations require explicit user action.
12. **Telemetry/activity:** Trace inspector, content pages, timelines/metrics/links, paging/search, redacted export, explicit sensitive reveal, endpoint/MCP/process/error/circuit/crash analytics; correct event cursor/replay/dedup/reconnect/gap/pause semantics. No sensitive leakage into generic search/log/export.
13. **Vision:** Validate inspected image bytes, size/dimensions/integrity and exact-byte consent; prevent TOCTOU replacement; show route/model/result/history/trace; no implicit upload.
14. **Configuration:** Typed, documented and validated forms for supported groups; effective/default/source values, changed-field saves, reset, restart requirements, concurrency fencing and secret protection; shared canonical configuration.
15. **Lifecycle:** Desktop and Hub start/stop/restart independently; safe repeat/reconnect/shutdown, owner/PID verification, permissions, port/config errors, supervisor/service managers, multiple installs/instances; closing desktop never shuts down Hub implicitly.
16. **Transfers/diagnostics:** Canonical import/export and encrypted diagnostic flows with integrity, bounded streaming, progress/cancel, password reveal, overwrite and archive/path/symlink safety.
17. **Client integrations:** Installed-client detection/status, preview and managed artifacts/instructions; staged review/apply/restore applies exact reviewed bytes with revision/hash fencing and never reruns inference.
18. **UX/accessibility:** Coherent native navigation, specialized views, keyboard and screen-reader support as toolkit/OS allow, file dialogs, confirmations, errors/empty/loading states, HiDPI and window-size behavior, large-list responsiveness and safe context retention. Generic JSON is supplementary.
19. **Performance:** Measure startup/first window/readiness, idle/peak CPU/RAM/GPU, IPC, data volume, rendering, large lists, polling and long-run behavior across offline/online/idle/minimized/active states. Source targets: first window under 500 ms, usable under 1 s with Hub, idle CPU under 1% of one core, idle RSS about 120 MiB; report platform/method and explain material misses.
20. **Security/reliability:** Audit Rust, bridge, HTTP, MCP, CLI, installer/updater and packaging: allowlists, validation, injection/path/TOCTOU/scope/auth/secrets/redaction/resource limits/timeouts/deadlocks/process ownership/concurrency/receipts/cancellation/unknown outcomes/shutdown/update integrity/supply chain. Add regressions for confirmed defects.
21. **Web removal:** Remove old dashboard HTML/CSS/TS/JS/build/dependencies/assets/routes/lifecycle/config/helpers/docs/fixtures/workarounds when not shared canonical backend. No blind keyword deletion. No web fallback.
22. **Platforms:** Verify Windows x64, Linux x64, macOS Intel and Apple Silicon. Investigate ARM64 extras without claiming support absent runtime proof. Verify native window, rendering, input, files, config, IPC/auth, lifecycle, install/update/uninstall on real platform runners.
23. **Installer/distribution:** First install, one-time old-install migration, desktop/Hub independent updates, platform/architecture, versioned install, compatibility/integrity/checksums, atomic update/rollback/recovery, running-app/headless behavior, uninstall/OS integration. License inventory/notices/Cargo.lock/SBOM and dependency review. Real signing/notarization automation and gates; never fabricate credentials or receipts.
24. **Maintainability:** Review/split oversized Rust and Python bridge files by responsibility; typed contracts, consistent errors/mutations/confirmations, testable view models, remove dead code and needless dependencies without speculative abstractions.
25. **Validation:** Rust format/Clippy/locked build and targeted tests, native UI/runtime, bridge/IPC/HTTP/MCP/CLI/security/E2E, installer/migration/rollback, performance/long-run/scope, required hosted Python CI shards, coverage/contract/source-goldset/entrypoint/release/security/selftest. Local validation uses targeted tests with normal caches. Require completed passing results for the current candidate. Isolate tests from live user data.
26. **Docs/parity:** Update README, desktop/parity, install/update/platform/architecture/config/CLI/troubleshooting/security/contributing/testing/release docs. Parity register links each original relevant workflow to implementation and actual verification; no unsupported completion claims.
27. **Final audit/delivery:** Audit the full diff against the contracts, parity requirements, security, performance, UX, supported platforms, tests, CI, installer and docs. Commit locally on `master`, publish by verified fast-forward and respect branch protection. Verify the exact remote SHA and its CI, then verify the installed candidate. Update the plan with authentic evidence. Report actual results, commits, published SHA, platform measurements, checks and external blockers.

## Acceptance

- Every source section 1–35 and every relevant historic dashboard/CLI workflow is represented in the authoritative Hub plan/parity register with current status and evidence.
- No backward-compatible/legacy runtime path remains; only the explicitly authorized one-time updater migration remains.
- Native desktop is the only dashboard UI and uses canonical Hub behavior/data.
- Required feature, security, performance, platform, installer, test, CI, documentation and release criteria pass or have exact, genuinely external blockers; no implementation gap is hidden as obsolete.
- The candidate is published on `master` and its exact revision is verified in CI and on the installed host.

Any reduction or exception requires direct user instruction. External credentials/platform availability may block only corresponding signing/runtime evidence; finish independent work without inventing evidence.

## Additional UX redesign scope (2026-11-29)

This additive user request preserves every original requirement and the binding no-legacy rule above. Before changing screens, build a workflow inventory from current source and supported CLI/HTTP/MCP contracts. Classify every relevant historic and current workflow as: implemented and verified; implemented but unverified; technically available but UX-incomplete; missing; or not applicable/cancelled. Check PR #11/#12 contributions against canonical current code and integrate verified work rather than duplicating it.

Use a compact information architecture around Home, Projects, Work, Knowledge, Models, Diagnostics, and Settings, changing it only when source evidence warrants. Connect project identity (root, branch, worktree) through plan, task, run, verification, result/error, and trace. Common work must not require CLI, raw JSON, or internal IDs; backend contracts remain authoritative. Extend the backend project-settings allowlist when needed; Rust must not directly write config or databases.

First complete and visually inspect representative Home, project-detail, and task/run-detail flows; then carry their shared components and interaction patterns across all supported workflows. Provide consistent light/dark/system themes, adaptable panels, readable tables and long values, keyboard and screen-reader access, and explicit empty/loading/error/offline/stale states. Include first-run setup and reliable resume state.

Persist view state across ordinary navigation while isolating data when scope changes. Replace the global busy lock with per-operation state: permit navigation during nonconflicting operations; fence late results by request and scope; report cancellation only when the underlying operation actually stopped. Closing the window must not stop the Hub.

Measure idle, active, minimized, large-list, and long-run behavior with platform, method, and concrete results. Targets: first window under 500 ms, usable under 1 s, idle CPU below 1% of one core, RSS near 120 MiB. Record actual UI screenshots and a scenario table. No performance or visual claim without current evidence. Run targeted tests while implementing; defer complete suites until all implementation is done.

## Visual overhaul steering — 2026-11-30

The user rejects the current text-heavy presentation and requests a complete modern UI/UX overhaul on PR #10. Keep every existing supported feature. Main information must use clear visual hierarchy, cards, readable tables, truthful charts and visible primary actions instead of nested collapsing text blocks. Apply this across the workspace shell, overview, requests and traces, tasks and plan board, projects, knowledge, models, diagnostics, transfers and settings. Preserve scoped navigation, unsaved drafts, exact operation targets, live output, unknown states and keyboard access. Verify rendered native layouts at compact and standard window sizes. The canonical implementation task remains `task_pr10_ux_foundation` in `plan_pr10_native_desktop`; journeys and acceptance remain the existing tasks.

## Product polish steering — 2026-11-30

The user rejects the first visual overhaul as insufficiently attractive, clear and intuitive. Refine the existing implementation in PR #10 into a coherent everyday desktop product: reduce navigation chrome, use clear typography and one primary action per working area, provide a guided Home with useful next steps, and make plan/task cards convey meaning rather than look like nested boxes. Keep every supported destination and operation reachable, preserve keyboard navigation, project scope and unsaved drafts, and retain honest recorded metrics. The current task remains `task_pr10_ux_foundation`; verify real native layouts at standard and compact sizes and preserve before/after screenshot evidence.

## Everyday workflow refinement — 2026-11-30

The user requests further improvement and polish of the published product-polish candidate. Remove remaining duplicated headings, fields and oversized control surfaces; make Home, project discovery, task inventories and Knowledge work consistent and immediately understandable. Prioritize readable content, clear next actions, useful empty states, keyboard navigation and compact layouts. Retain all supported operations, exact scoped identities, drafts, reviewed writes, original request/output data and unknown-versus-zero semantics. Keep changes in PR #10, update the existing foundation/journey tasks, and validate actual native interaction and screenshots after implementation.

## Complete in-app observability and professional presentation — 2026-11-30

The user asks whether every observable Hub subsystem, log and diagnostic can be inspected from the desktop without using another application, and requests a more polished, professional presentation. Audit current backend read contracts against reachable desktop destinations and state the actual coverage and limits. Close concrete observability gaps in PR #10, including discoverability, operational log sources and retained history, health/dependency state, requests/traces, scheduler and jobs, telemetry, audit/recovery, model/hardware/runtime state and support diagnostics. Provide a coherent observability entry point and useful dedicated readers rather than requiring users to navigate raw technical payloads for routine diagnosis. Preserve existing actions and exact scoped identities, reviewed writes and drafts; do not broaden authentication, sensitive-data projections or model-content recording automatically. Missing, disabled, unavailable, stale and truncated observations must remain explicit. Verify meaningful real input and compact/standard layouts, and distinguish implemented source coverage from physical-platform and release acceptance.

## Human-first desktop direction — 2026-12-12

Design each everyday screen around the user's current project, what is happening, and the next action. Use short Czech and English labels that describe actions and outcomes. Keep timestamps, raw identifiers and payloads available in details. Place recovery guidance beside the affected action. Use the same interaction pattern for empty, loading, stale, offline and failed states throughout the app.

Use readable tables when users need to compare projects, tasks, models, requests or changed files. Put the most useful columns first and keep row actions and sorting accessible by keyboard. Use compact charts for trends with real samples. Label the period, units, and available values, and show missing samples as missing. Preserve exact identities, keyboard focus, scoped data, drafts, reviewed writes and safety confirmations.

Review the Windows journeys at approximately 390 px and at standard desktop width in both languages. Capture representative before and after states for Home, project discovery, the work queue, request trends, and Changes. Start with the existing master checkout. The integrator owns shared layout, integration, and the serial build slot. The existing UX foundation and acceptance tasks track implementation and evidence.
