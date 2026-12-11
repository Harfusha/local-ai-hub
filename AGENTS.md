# Local AI Hub — contributor and agent guide

## Start with the checked-out source

This file governs work **on this repository**. Instructions generated for a
running Hub govern use of that installation. A clone does not imply that
`local_ai_*` tools, Superpowers, or `local-ai-orchestrator` are loaded in the
current agent host.

1. Read the user's task, inspect the current branch and worktree, and preserve
   unrelated edits. Work only on the existing default branch (`master`).
   Do not create branches, worktrees, stashes or pull requests. Safely integrate
   existing unique work after ownership, ancestry, diff and test checks.
   Never bypass branch protections. A source checkpoint is not a release or
   deployment.
2. Follow [the integration workflow](docs/WORKTREE_INTEGRATION.md) and
   [contributor setup](CONTRIBUTING.md). The primary agent owns the scope,
   review, validation and final integration. Parallel implementation should
   have bounded, disjoint write scopes.
3. Read [the documentation index](docs/README.md) for current guides. Dated
   plans, audits and completion reports describe their recorded revisions;
   they do not establish the current checkout's acceptance status.
   Update the existing canonical plan and affected technical documentation/links
   in the same source change. Remove verified completed actions from the live
   view; preserve authentic receipts and plan history. Avoid duplicate plans,
   audits and handoffs.

## Repository hygiene

- Keep source, necessary configuration and lockfiles, and essential small
  fixtures in Git. Keep build/install/release outputs, compiled binaries,
  downloaded dependencies, model weights, caches, logs, coverage, generated
  reports, backups and dataset dumps outside Git. Preserve intentionally
  versioned source assets and generated frontend files required by the build
  contract. Add output locations to `.gitignore`.
- Put release artifacts in immutable official release/artifact storage. Fetch
  them lazily, pin the version and SHA-256, and verify integrity before use;
  preserve rollback paths and licenses.
- Before every commit, inspect staged paths and sizes. Reject generated outputs;
  investigate any new file over 5 MiB or cumulative binary/generated data over
  10 MiB. Keep large source assets or fixtures only with documented necessity;
  unusually large additions need explicit operator approval. Preserve existing
  work; never rewrite history, force-push, or delete an unverified branch,
  worktree or sole copy of an artifact.

## When a Hub is connected

Load the installed `local-ai-orchestrator` skill when available for complete
Hub ownership, scope, MCP contract, lifecycle, memory, budget, GPU, and receipt
rules. The active MCP `tools/list` schema is authoritative; bundled action lists
are snapshots and vary with hardware profile and feature configuration.

- Prefer indexed `local_ai_repo` evidence and exact `local_ai_artifact` source
  or artifact slices. Reuse fresh evidence; do not repeat broad discovery.
- Use exposed `local_ai_coord` actions for the current plan, task state,
  checkpoints, leases and authentic verification receipts. Read the existing
  plan before creating another task. Keep task and plan revisions current.
- `local_ai_work` submission depends on the active profile, feature gates,
  qualified model, explicit bounded delegation and operation permissions.
  A visible tool name does not imply that `submit` is available.
- Use native commands for bounded tests, lint and builds. A plan validation,
  source review or model response is not a test receipt.
- For a Hub-managed Git sequence, follow the Changes preview, exact-tree
  verification and approved-publication workflow in
  [Git Change Intelligence](docs/GIT_CHANGE_INTELLIGENCE.md). Native repository
  work still follows its actual authorization and project publication gates.

If the live schema has no action for an operation, use the authorized native
tool directly. If a called Hub action fails, preserve its actual result:
native fallback requires explicit `terminal=true` and `retryable=false`.
Do not reinterpret a denial, timeout, `outcome_unknown`, or `in_progress` as
permission to repeat or bypass an operation. A missing Hub integration does
not authorize inventing plan updates, receipts, claims, or model results.

Local model policy: Model routing follows the active hardware profile and user overrides; consult `docs/MODEL_CAPABILITIES.md` for foreground role targets. Routing targets do not prove installed-model availability; check the effective backend and installed models before inference.

GPU recovery retains its action-specific consent, generation, lease identity,
owner-absence and audit requirements. Use the live schema; do not release a
reservation merely because a workload appears idle.

## Validation and documentation changes

Use [TESTING.md](docs/TESTING.md) for the current commands and test selection.
Prefer the smallest relevant test files or markers. Use the project default
of four `pytest-xdist` workers grouped by test file (`--dist=loadfile`).
Keep pytest's normal cache and invalidation enabled. Leave
`--test-result-cache` off so each selected test runs again. Cached results
cannot serve as fresh release, coverage, regression or packaging evidence.
For explicitly authorized full-suite runs, use `python -m pytest --run-all -q`.

For changes to this guide, provider instructions, generated skills or API
examples, follow [documentation maintenance](docs/DOCUMENTATION.md). Edit
canonical instruction templates in `src/local_ai_hub/generator.py` or
`src/local_ai_hub/repo_plan/host_adapters.py`, then regenerate snapshots. Do not
hand-edit every provider copy or copy an installed machine's generated output
into the repository. Record the actual focused validation result and any
remaining blocker once, in the commit or existing task; no separate report is
required.

<!-- BEGIN LOCAL AI HUB PLANNER -->
## LOCAL AI HUB FILE-BACKED PROJECT PLANNER & AGENT WORKFLOW
- **Authoritative Plans**: Hub-managed project goals, tasks, dependencies, and deliverables are stored in `.local-ai-hub/plans/<plan-id>.plan.json`.
- **Single Source of Truth**: Use the supported file-backed planner via `local_ai_coord(action="plan_*")`; do not maintain a competing Markdown task board. Specifications and dated evidence reports may explain a plan, but do not replace its current task state.
- **Same-change maintenance**: Update the canonical plan and affected technical docs/links in the same source change. Remove completed actions from the live view only after verifying current acceptance; preserve plan history and authentic receipts.
- **Availability**: Inspect the host's actual MCP schema before calling a plan action. A source checkout does not connect a Hub. If the required plan interface is unavailable, report that limitation, preserve existing state, and do not edit plan JSON or invent successful synchronization. Follow the contributor workflow for authorized work outside an installed Hub.
- **Pre-execution Resolution**: Resolve the repository root, then inspect `plan_list` or `plan_board_view` through the available plan interface. Adopt or reuse an existing plan and task rather than duplicating goals. Update an existing task with `plan_task_edit` and the current `expected_revision` when the live schema exposes it.
- **Contract & Clarifications**: Create or update the specification through the available specification workflow (Superpowers when installed). For changed requirements, record the clarification on the task and call `plan_reconcile_steering` with a stable steering ID, current plan revision, current spec revision, spec path/content, summary, and acceptance criteria before dependent edits when exposed by the active MCP schema. If unavailable, use the Hub's supported project-plan interface or report the precise blocker; never edit plan storage directly.
- **Agent OS Checkpoint Sync**: Checkpoint progress through `local_ai_coord(action="task_checkpoint")`. Bound tasks automatically synchronize progress, phase, next action, and blockers to the plan file.
- **Checkpoint Recovery**: If a checkpoint persisted but plan sync failed, resolve the error, reread the plan revision, and call `plan_bind_task` again with the same task and session. `checkpoint_sync="reconciled"` confirms the pending projection was applied; `not_pending` does not prove the task and plan agree. Do not overwrite conflicting plan edits or repeat the persisted task mutation.
- **Kanban & Briefings**: `plan_board_view(root=<absolute repository path>)` and `session_briefing(root=<absolute repository path>)` read the authoritative plan files.
- **Authentic Verification**: Use `plan_validate` for plan validity; it does not replace authentic per-criterion command receipts. Complete bound tasks through the receipt-gated Agent OS workflow.
- **Commit Planning**: Before committing, use `local_ai_repo(action="split_changes", root=<absolute repository path>)` when exposed. Read compact groups first, request a specific path or details only for unresolved changes, and use semantic mode for advisory local grouping and commit messages. For a reviewed explicit selection use preflight with the complete observed change-set ID; inspect blockers and recheck the actual staged scope. Review unowned or uncovered changes and validate required checks for the actual commit scope. A summary or cache hit is not a receipt or authorization to stage or commit. Never blanket-stage an unrelated dirty worktree.
- **Interruption & Resumption**: On interruption, preserve explicit blockers and next actions in the checkpoint rather than restarting with a blank plan.
<!-- END LOCAL AI HUB PLANNER -->
