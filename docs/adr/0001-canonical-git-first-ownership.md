# ADR 0001: Canonical Git-First Ownership for Agent OS State

## Status

Accepted storage boundary. This decision specifies ownership and recovery
requirements; it is not a release-acceptance report. Follow
[architecture](../ARCHITECTURE.md) and [verified execution](../VERIFIED_EXECUTION.md)
for the current operational contracts. Implementation anchors are
[canonical record storage](../../src/local_ai_hub/repo_knowledge.py),
[plan storage](../../src/local_ai_hub/repo_plan/storage.py), and
[Agent OS reconciliation](../../src/local_ai_hub/repo_agent_state.py).

## Context
Previously, Agent OS state was maintained in a local SQLite database (`agent_state.sqlite`) per checkout/node.
This caused synchronization drift across independent clones and linked worktrees, dual-authority conflicts,
accidental leaking of local execution leases, private session tokens, and transient credentials into shared contexts,
and prevented deterministic collaboration across distributed developer nodes.

Furthermore, a clean repository clone without the local SQLite database had no way to restore project intent,
active goal contracts, checkpoints, historical verified fixes, or durable project memory.

## Decision
We establish **Git-first single-source-of-truth ownership** for all shared project intelligence under `.local-ai-hub/`:

1. **Canonical Durable Owner (Git-backed)**:
   - Git repository storage under `.local-ai-hub/` is the single authoritative owner of approved, portable, durable records:
     - `.local-ai-hub/project.json` — Project identity, version, schema and mode.
     - `.local-ai-hub/plans/*.plan.json` — Authoritative project plans and goals.
     - `.local-ai-hub/knowledge/{type}/{id}.json` — Requirements, processes, entities, rules, findings, reviews.
     - `.local-ai-hub/agent-os/tasks/{task_id}.json` — Reviewed task goal contracts, portable checkpoints, and lineage.
     - `.local-ai-hub/agent-os/memory/{record_id}.json` — Scoped, durable project memory (excluding session/credential data).
     - `.local-ai-hub/agent-os/incidents/{incident_id}.json` — Resolved operational incidents, signatures, and verified fixes.
     - `.local-ai-hub/agent-os/questions/{question_id}.json` — Portable project questions and decisions.
     - `.local-ai-hub/agent-os/handoffs/{handoff_id}.json` — Reviewed task handoffs for cross-checkout transfers.
     - `.local-ai-hub/agent-os/verification/{record_id}.json` — Portable verification records with their original provenance and scope.
   - Writes to canonical state MUST pass schema validation, secret scanning, compare-and-swap (CAS) revision checks, and atomic journal commits.

2. **Derived Rebuildable Projections (SQLite)**:
   - Shared project records are authoritative in Git; their SQLite query projections are derived and rebuildable. This does not make every table or database in the local state directory disposable: execution journals, local sessions and unpublished state have separate retention requirements.
   - A clean checkout or new clone MUST be able to reconstruct the portable project query projections from canonical Git records via `rebuild_agent_state_projection`. Rebuilding a projection does not recreate active execution leases, raw local artifacts, or current-revision test evidence.

3. **Strict Local Isolation for Private & Transient State**:
   - The following data classes remain strictly private to the local node / checkout and MUST NOT be published into Git:
     - Active execution leases, lock tokens, heartbeat timestamps (`leases`, `lease_waits`).
     - Ephemeral session credentials, bearer tokens, API keys, and environment overrides.
     - Raw event streams (`agent_events`, `agent_snapshots`, `agent_event_cursors`).
     - Unverified, in-flight execution attempts, raw stdout/stderr blobs, and local command IDs.
     - Full-text and vector index state (`agent_memory_fts`, `agent_memory_embeddings`).

4. **Stale Writer Fencing & Cutover Protection**:
   - During cutover and for published record types, writes directly mutating SQLite projection tables without a canonical Git journal transaction are blocked (fenced).
   - Migration from legacy SQLite state into Git-first records is bounded, paginated, and requires immutable snapshot verification and SHA-256 database integrity checks.

5. **Rollback & Disaster Recovery**:
   - Reverting a reviewed Git commit restores its canonical record changes; review the resulting records and dependencies before resuming execution.
   - `ensure_agent_state_projection_current` checks the checkout identity and canonical record inventory, then rebuilds a stale projection. Invalid records, incomplete inventories, lookup errors or a checkout changing during rebuild return failures that must be resolved before relying on the projection. This is a reconciliation mechanism, not a guarantee that storage can never become inconsistent.

## Consequences
- **Positive**: Clean clones can recover published durable project context; worktrees share reviewed records; local sessions and leases stay outside those records; project changes remain reviewable with standard Git tooling.
- **Negative / Trade-offs**: Publishing canonical records incurs structured serialization and validation overhead; SQLite queries require periodic or watcher-driven projection synchronization.
