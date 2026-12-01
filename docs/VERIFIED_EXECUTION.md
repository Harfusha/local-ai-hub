# Verified execution

Verified execution is the evidence graph used by Agent OS tasks. **New tasks
require it**: a nonempty acceptance-criteria list and an explicit evidence type
for every obligation. It is not a separate task store and is no longer an
optional task-creation mode. Independent critic review, knowledge consistency
checks and host continuation remain optional additions.

Source contracts: [task creation](../src/local_ai_hub/agent_task_core.py),
[graph validation](../src/local_ai_hub/verified_execution.py),
[completion lifecycle](../src/local_ai_hub/agent_task_lifecycle.py),
[plan aggregation](../src/local_ai_hub/plan_execution.py).
This guide describes those contracts, not current-branch runtime acceptance.
Earlier implementation/test receipts are preserved in the
[historical snapshot](history/2026-12-01-verified-execution.md).

## Create a task with typed obligations

Use an authorized absolute repository root and an initialized project identity.
Reuse an existing plan/task when it already represents the work. Task creation
must not be used to fabricate project initialization, ownership or verification.
Call the advertised `local_ai_coord(action="task_create", root=..., contract=...)`
with a contract such as:

```json
{
  "goal": "Review a change and verify affected consumers",
  "acceptance_criteria": [
    "review API contract",
    "consumer integration test",
    "review documentation"
  ],
  "slo_profile": {
    "verified_execution": {
      "version": 1,
      "profile": "change_review",
      "required_dimensions": ["contract", "integration", "documentation"],
      "units": {
        "review API contract": {
          "dimension": "contract",
          "evidence_type": "source_review",
          "priority": 80
        },
        "consumer integration test": {
          "dimension": "integration",
          "evidence_type": "test",
          "depends_on": ["review API contract"],
          "priority": 90
        },
        "review documentation": {
          "dimension": "documentation",
          "evidence_type": "source_review"
        }
      }
    }
  }
}
```

`version` must be integer `1`. Every exact criterion must appear in `units`
with `evidence_type` equal to `source_review`, `test` or `benchmark`. The graph
accepts 1–512 unique, canonical criteria. Missing unit metadata or evidence types
are rejected; criterion wording is never used to infer proof requirements.
Dependencies reference exact criteria, cannot repeat or form cycles, and are
bounded to 64 per unit. Required dimensions must exist in the graph.

Optional unit metadata includes `dimension`, `priority` (0–100), `risk` and
`verification_cost` (1–100), `parent` and bounded symbol targets. These are
planning declarations, not measured performance or verified progress. Parent
obligations aggregate their children; a parent receipt cannot hide unfinished
children.

## Resource/check inventories

For a finite collection, declare resources and checks; the compiler creates one
obligation for each pair. Check dependencies expand separately per resource.
This complete example creates four obligations:

```json
{
  "goal": "Review both modules for correctness and consistency",
  "slo_profile": {
    "verified_execution": {
      "version": 1,
      "profile": "audit",
      "inventory": {
        "resources": ["module-a", "module-b"],
        "checks": [
          {
            "name": "review correctness",
            "dimension": "correctness",
            "evidence_type": "source_review",
            "priority": 80
          },
          {
            "name": "review consistency",
            "dimension": "consistency",
            "evidence_type": "source_review",
            "depends_on": ["review correctness"]
          }
        ]
      },
      "required_dimensions": ["correctness", "consistency"]
    }
  }
}
```

Every check needs an explicit evidence type. Additional explicit criteria remain
mandatory and need their own typed units. A declared resource list does not
prove complete repository coverage. [Example check profiles](examples/verified-execution-profiles.json)
provide reusable matrices, not another runtime policy store.

### Server-checked scope

HTTP/MCP creation can request inventory `scope="repository"` or
`scope="changes"` without supplying resources. The service resolves the authorized
scope before constructing the canonical graph. Repository scope uses confined
inventory, default ignore policy, a five-second deadline and an 8,000-file bound;
the resulting task still has at most 512 obligations. Incomplete, unsafe or
oversized inventories are refused, not silently counted as complete.

Changes scope enumerates Git-visible staged, unstaged, deleted and untracked
paths. An optional `base_revision` must be a full commit ID and adds committed
changes since that base. It is a path inventory, not complete semantic impact.
Ignored paths and submodule contents are not expanded. Add affected consumers
explicitly or use the documented impact-policy inputs and inspect their coverage.

For large repository scopes, `partition={"index":0,"size":100}` partitions a
stable sorted manifest. Size multiplied by check count must stay within 512.
Every partition rechecks the whole manifest. Create and verify all partitions;
one completed partition never establishes repository-wide completion.

Completion rechecks the recorded scope and policy. Added/deleted resources,
changed manifests or stale impact evidence can block completion. Static import,
code-index and test-mapping candidates retain their completeness/freshness
limits; an uncertain dependency relation cannot justify skipping consumers.

### Reviewed exclusions

Inventory exclusions use exact `{path, reason}` entries. They must match signed
`verified_execution_exclusions` in tracked, unchanged root `.local-ai.toml`.
Each policy entry includes `approved_by` and an Ed25519 `signature` from a distinct
configured reviewer. The server binds repository identity, exact path, reason,
reviewer and policy digest. Globs, policy-file exclusions, unsigned entries or
exclusions removing the whole inventory reject. Completion covers included
resources only. See [project configuration](PROJECT_CONFIGURATION.md).

## Receipts and completion

Checkpoints record progress, blockers and next action. They do not create proof.
Use authentic command/source evidence and the supported receipt operation;
`test` and `benchmark` receipts need actual command evidence. A passed subprocess
without a validated receipt, a model opinion or an opened file is insufficient.
Never invent evidence IDs, command IDs, reviewer identity or success values.

`local_ai_coord(action="verify_completion", root=..., task_id=...)` evaluates
persisted receipts, their evidence type, scope, owner/revision/mutation freshness,
project rules, graph dependencies and blockers. A newer prerequisite receipt can
supersede older dependent proof; reverify the affected chain in dependency order.
The result provides coverage, per-dimension counts, remaining obligations and a
bounded next-action preview. Preview does not mutate task status or authorize
completion. The lifecycle gate rechecks before `task_complete`.

Ordinary graph steering is additive. Existing mandatory obligations cannot
silently disappear. Changed dependencies/evidence types retire affected receipts
and their dependents; priority-only metadata changes do not manufacture or remove
proof. Standalone tasks use revision-checked graph amendments; plan-bound tasks
use `plan_reconcile_steering` with current plan/spec revisions and a stable
steering identity. Reload after a revision conflict; never overwrite a concurrent
edit or directly patch canonical plan storage.

Canonical Git task records and reviewed handoffs preserve typed graphs and declared inventories. A clean rebuild starts without local receipts. Server-checked repository and change inventories must be compiled again in the destination checkout. A historical handoff without a graph remains readable and must be converted before it can create a task.

An explicit operator receipt waiver records unverified completion only where
that action's contract permits it. It cannot bypass unresolved checkpoint
blockers, scope drift, blocking problems, required critic or knowledge checks.

## Ownership and resumption

Use returned task/session context and current revisions. For session-bound tasks,
claim the existing session with a stable client-instance identity and retain the
returned attempt fence. Read `task_get` before checkpointing and supply its
current checkpoint revision plus the latest fence required by that action. Use the returned `binding_revision` as `expected_binding_revision` and preserve the request’s stable idempotency key when the action requires these fields.
Do not reuse expired fences, invent bindings or treat a rejected mutation as a
successful checkpoint. The [agent integration guide](MCP_AND_AGENTS.md) gives the
provider workflow.

Context compilation can include the goal, constraints, checkpoint, receipts,
blockers, relevant memory, scope drift and next obligation. Source previews are
bounded, root/policy checked and untrusted as evidence until reviewed. Missing,
stale or partial context does not prove the remaining scope is empty. Restore
state from the canonical task/plan instead of creating another Markdown task
board.

## Problems, review and knowledge

A nonterminal owned task can report a problem through
`checkpoint.state_data.execution_problem_report`. Reports include a stable ID,
title, exact criterion, blocking flag and evidence leads. Blocking reports remain
open until fresh accepted proof resolves them; old receipts do not hide newly
reported issues. A separate `resolution_criterion` can require confirmation with
a distinct receipt/artifact and, when configured, distinct receipt owner.

Reviewer dispositions (`defer`, `reject`, `resume`, `publish`) require configured
Ed25519 signatures over the exact decision. They retain audit history and do not
remove graph obligations. A deferred blocker remains blocking; rejection without
required proof does not close it. Distinct Hub owner labels are workflow
separation inside one trusted installation, not cryptographic proof of distinct
humans or models. See [security model](SECURITY_MODEL.md).

Optional `require_independent_critic=true` requires a current server-verified
reviewer model digest and task session. Configure `models.semantic_critic_model`;
there is no silent fallback to a different reasoning/general role. Grounded
findings mapped to exact criteria can block critic-required completion. Unmapped
findings remain advisory; missing or failed critic evidence remains unavailable.

Optional `knowledge_guard=true` checks declared repository knowledge for
contradictions, stale/unknown claims and missing verification targets. It is a
bounded deterministic consistency check of the modeled knowledge, not semantic
proof of the entire repository. Incomplete catalogs or changed snapshots cannot
satisfy it.

Problem sharing is explicit. `share_repository=true` permits bounded historical
leads; publishing an observation to `.local-ai-hub/knowledge/observations/`
requires the separate reviewed preview/apply flow. Historical leads are marked
unverified, cannot satisfy a receipt and cannot suppress a live blocker. Review
redacted candidates; automated privacy checks are not an exhaustive guarantee.

## CLI, desktop and plan view

```bash
python tools/hubctl.py execution --root /absolute/repository --task-id TASK_ID --json
```

The execution preview exits 0 when ready, 2 when incomplete and 1 on request or
contract failure. It does not replace `task_complete`. Add `--critic-review` only
when intentionally running the configured independent critic.

The native Work Center uses the same verification projection and bounded
obligation pages. Plan execution uses
`local_ai_coord(action="plan_validate", root=..., plan_id=..., include=["execution"])`.
Compare snapshot identities when continuing pages. Missing bindings, stale
revisions, cycles, incomplete scans or missing/duplicate partitions prevent an
all-complete claim. Current aggregation bounds are 4,096 cross-plan task
references, 4,096 pending dependency edges and 15 seconds; detail pages contain
at most 128 tasks. Truncation is explicit. Plan validation is not execution proof.

## Host continuation and progress signals

`host_continuation=true` opts in to one bounded follow-up at supported Codex or
Claude Stop events when managed hooks are installed/trusted and an exact active
task has actionable work. Hooks use the local Hub; there is no generic Hub API
authentication token. They do not start an unavailable Hub, override user
interrupts or guarantee that another host continues indefinitely.

Evidence age, repeated failed verification/completion attempts and repeated
checkpoint patterns are advisory progress signals. They do not prove inactivity,
waive evidence or force retries of blocked/unknown operations. Long-running
commands and explicit waits remain valid states.

## Validation and history

The graph benchmark can be run in a prepared development environment:

```bash
python tools/benchmark_verified_execution.py --seed 17 --trials 32 --obligations 128
```

This measures synthetic graph projection against a reference oracle. It does
not measure semantic defect detection, provider token savings, installed-runtime
reliability or cross-platform acceptance. Use the current candidate's focused
checks and [testing guidance](TESTING.md); old pass counts and worktree receipts
remain [historical evidence](history/2026-12-01-verified-execution.md).
