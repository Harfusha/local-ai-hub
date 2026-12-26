# Local AI Hub — contributor and agent guide

## Start with the checked-out source

This file governs work **on this repository**. Instructions generated for a
running Hub govern use of that installation. A clone does not imply that
`local_ai_*` tools, Superpowers, or `local-ai-orchestrator` are loaded in the
current agent host.

1. Read the user's task, inspect the worktree and preserve unrelated edits.
   Work only on the existing default branch (`master`); no new branches,
   worktrees, stashes or pull requests. A commit is not a deployment.
2. Keep the workflow proportional. Review the diff and run only a focused
   check that answers a real question. Routine personal development does not
   require a plan, receipt, manual hash pin, backup, approval, or full test run.
   This rule takes precedence over optional planner and Git workflows below.
3. For substantial work, reuse an existing plan if it helps. Update user-facing
   documentation when behavior changes; do not make duplicate reports.

## Repository hygiene

- Keep source, necessary configuration and lockfiles, and essential small
  fixtures in Git. Keep build/install/release outputs, compiled binaries,
  downloaded dependencies, model weights, caches, logs, coverage, generated
  reports, backups and dataset dumps outside Git. Preserve intentionally
  versioned source assets and generated frontend files required by the build
  contract. Add output locations to `.gitignore`.
- Keep public release assets outside Git in official release storage. Routine
  local builds need no manually pinned hash or rollback artifact.
- Check staged paths so unrelated work and generated files stay out. Preserve
  the existing size limits (5 MiB/file and 10 MiB generated aggregate).
  Do not force-push or rewrite shared history.

## When a Hub is connected

Load the installed `local-ai-orchestrator` skill when available for complete
Hub ownership, scope, MCP contract, lifecycle, memory, budget, GPU, and receipt
rules. The active MCP `tools/list` schema is authoritative; bundled action lists
are snapshots and vary with hardware profile and feature configuration.

- Use the matching advertised, enabled, available and authorized Hub action first.
  Prefer bounded indexed/source evidence; reuse fresh results without unrelated calls.
  Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes.
- Use plans, tasks and receipts when substantial work needs durable tracking,
  formal acceptance or coordination across owners and sessions; no routine solo rituals.
- `local_ai_work` submission requires enabled work orchestration, explicit
  bounded scope and operation permissions. Model evaluation is advisory.
  A visible tool name does not imply that `submit` is available.
- Tests, lint and builds are optional for ordinary local changes. Run them
  when requested or useful to diagnose a concrete issue.
- For a Hub-managed Git sequence, follow the Changes preview, exact-tree
  verification and approved-publication workflow in
  [Git Change Intelligence](docs/GIT_CHANGE_INTELLIGENCE.md). Native repository
  work still follows its actual authorization and project publication gates.

Use the authorized native tool directly for inherently native operations or if no
matching Hub route is exposed, enabled or available before dispatch. After a
called Hub action, native fallback requires explicit `terminal=true` and
`retryable=false`, except a bounded authorized native read after a positively
read-only transport failure. Never bypass a denial or repeat a mutation with an
unresolved outcome; `outcome_unknown` and `in_progress` are not completion. A missing Hub integration does
not authorize inventing plan updates, receipts, claims, or model results.

Local model policy: Model routing follows the active hardware profile and user overrides; consult `docs/MODEL_CAPABILITIES.md` for foreground role targets. Routing targets do not prove installed-model availability; check the effective backend and installed models before inference.

GPU recovery retains its action-specific consent, generation, lease identity,
owner-absence and audit requirements. Use the live schema; do not release a
reservation merely because a workload appears idle.

## Validation and documentation changes

[TESTING.md](docs/TESTING.md) lists commands if a targeted check is useful.
Do not start a full suite or multiple heavy builds by default.

For changes to this guide, provider instructions, generated skills or API
examples, follow [documentation maintenance](docs/DOCUMENTATION.md). Edit
canonical instruction templates in `src/local_ai_hub/generator.py` or
`src/local_ai_hub/repo_plan/host_adapters.py`, then regenerate snapshots. Do not
hand-edit every provider copy or copy an installed machine's generated output
into the repository. Test results are optional; record only checks that were
requested or run to diagnose a concrete issue.

<!-- BEGIN LOCAL AI HUB PLANNER -->
## Optional Local AI Hub Planner
- Use a file-backed plan when the user asks for tracking, or when work spans sessions or owners.
- Routine solo changes need no plan, task record, checkpoint, receipt, or plan validation.
- When a plan is useful, reuse an existing plan and task. Never hand-edit plan storage.
- Use `plan_list` to find the current plan and task; update tasks with `plan_task_edit` and its current `expected_revision`.
- Run tests or formal acceptance checks only when requested or useful for a concrete issue.
<!-- END LOCAL AI HUB PLANNER -->
