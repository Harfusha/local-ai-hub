---
name: plan-led-work
description: "Track substantial multi-step work in an available Local AI Hub project plan, keeping specifications, progress, blockers and verification aligned."
---

# Plan-led work

Use this workflow when substantial work needs durable tracking, cross-session coordination or formal acceptance. Routine solo edits need no plan, task, checkpoint, receipt or model review. Run focused checks when requested or useful for a concrete issue.

Use the installed Hub's supported project-plan interface. Inspect the active
schema first; a repository checkout alone does not provide MCP tools. If a
required plan action is unavailable, report the missing capability, preserve
existing state and stop mutations that depend on it. Do not edit plan JSON or
invent successful synchronization. Follow the repository's contributor workflow
for authorized work outside a connected Hub.

## Quick start

- Trigger: Track substantial multi-step work that needs durable progress, handoffs or formal acceptance.
- Skip: Routine solo edits.
- Example: `local_ai_coord(action="plan_list", root="/repo")`
- Expected: Existing plan IDs and task summaries, or an explicit empty result.
- On failure: Preserve current state; report unavailable plan capability and do not edit plan storage.

## Start and resume

- Resolve the absolute repository root and inspect `plan_list`, or
  `plan_board_view` with a known `plan_id`, before starting Hub-managed work.
- Reuse the relevant plan and task. Use `session_briefing`, `plan_get` and task
  lookup to recover progress; do not create another board for the same work.
- Recheck completed items only when changed code, requirements or evidence
  makes the earlier verification stale. A historical report is not current
  acceptance evidence.

## Requirements and specification links

- Keep durable task state in `.local-ai-hub/plans/<plan-id>.plan.json` through
  supported interfaces. Specifications and design documents explain that state;
  they are not competing task boards.
- Preserve user constraints, priorities and acceptance criteria. Record new
  requirements or scope changes in the active plan when tracking is in use.
- Use `spec_refs` to link the relevant specification and implementation design.
  Existing Superpowers documents live in `docs/superpowers/specs/` and
  `docs/superpowers/plans/`; do not assume the Superpowers skill is installed.
- Use repository-relative Markdown links in checked-in documentation and the
  current host's supported file links in chat. Do not assume `file:///` works.

## Status and steering

- Update plan tasks with `plan_task_edit` and the current `expected_revision`.
  Set `work_status="in_progress"` when starting. Record a concrete `blocker`
  and `next_action` when blocked.
- Reconcile changed requirements with `plan_reconcile_steering`, using a stable
  `steering_id`, current plan/spec revisions, summary and acceptance criteria.
  Use only fields accepted by the installed schema.
- Bind Agent OS work with `plan_bind_task`. Checkpoint milestones with
  `task_checkpoint`, passing the explicit `root`, `task_id` and a `checkpoint`
  object containing `phase`, `next_action`, `affected_paths`, `evidence_ids`,
  `blockers` and `state_data`. Keep those fields inside `checkpoint`.
- If checkpoint storage succeeded but plan synchronization failed, resolve the
  conflict, reread the plan revision and rebind the same task/session. Only
  `checkpoint_sync="reconciled"` confirms pending progress was applied;
  `not_pending` does not prove agreement. Never repeat a persisted mutation.

## Verification and completion

For formal Agent OS acceptance, new tasks require `slo_profile.verified_execution` with `version: 1`
and an explicit supported `evidence_type` for every acceptance criterion.
Use independent criteria and dependencies; declared resource/check matrices can
cover larger inventories. Partition oversized scopes instead of omitting work.

For formal acceptance, run relevant checks and attach their authentic receipts. `plan_validate`
checks plan structure, not implementation correctness. `verify_completion`
checks the task's required evidence and remaining obligations before
`task_complete`; source reading, model prose and self-reported progress do not
substitute for receipts. Preserve blockers and next actions when interrupted.
Only record `work_status="completed"` after the task's applicable acceptance
requirements are satisfied. See the repository's `docs/VERIFIED_EXECUTION.md`.
