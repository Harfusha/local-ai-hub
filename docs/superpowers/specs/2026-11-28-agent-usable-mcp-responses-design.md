# Agent-usable MCP responses

## Intent

Stop ordinary agent requests from failing because a response projection, pagination hint, or common argument spelling is slightly wrong. Keep exact task identity and security boundaries for explicitly guarded operations.

## Requirements

- Treat response-token and page-character targets as soft output budgets. Automatically compact or shorten oversized output and return a successful partial result with truthful truncation and continuation metadata whenever the response can still be useful.
- Keep canonical artifacts, logs, and task state unchanged when only the response is shortened. Never report a partial result as complete.
<<<<<<< HEAD
<<<<<<< HEAD
- Require task creation through the canonical nested `contract.goal` schema, with supported contract fields nested under `contract`; reject flat `objective`, `goal`, and acceptance-criteria fields with an actionable pointer to the canonical schema. Normalize supported phase aliases such as `testing` to `test`.
- Allow ordinary request-scoped context without a fabricated Agent OS task ID. Explicitly guarded context remains bound to a real task.
- Let checkpoints persist useful progress when the optional memory audit is missing; report the audit as pending. Completion still requires a truthful memory audit.
- If a canonical project task ID collides with an unowned live runtime task, preserve the live row, skip only the conflicting project record, and keep unrelated scoped task lookups available with an explicit partial-projection warning.
- If a plan edit is applied but its detailed projection exceeds the response budget, return a bounded partial success with `mutation_applied=true` and the new `file_revision`; never report that mutation did not occur.
=======
- Accept common task-creation aliases (`objective`/`goal` and top-level acceptance criteria) and normalize obvious phase aliases such as `testing` to `test`.
- Allow ordinary request-scoped context without a fabricated Agent OS task ID. Explicitly guarded context remains bound to a real task.
- Let checkpoints persist useful progress when the optional memory audit is missing; report the audit as pending. Completion still requires a truthful memory audit.
>>>>>>> origin/feat/native-desktop-hub
=======
- Accept common task-creation aliases (`objective`/`goal` and top-level acceptance criteria) and normalize obvious phase aliases such as `testing` to `test`.
- Allow ordinary request-scoped context without a fabricated Agent OS task ID. Explicitly guarded context remains bound to a real task.
- Let checkpoints persist useful progress when the optional memory audit is missing; report the audit as pending. Completion still requires a truthful memory audit.
>>>>>>> codex/pr9-v4-completion
- Keep security validation, data-loss protection, and runaway-work ceilings hard. Soft budgets never authorize larger input bodies, unsafe paths, mutations, or unbounded loops.

## Scope

MCP response projection and wire serialization, artifact/source pagination, plan/event collections, task creation/checkpoints, and repository-context input validation. Tests and callers affected by these shared contracts remain covered by the existing project implementation.
