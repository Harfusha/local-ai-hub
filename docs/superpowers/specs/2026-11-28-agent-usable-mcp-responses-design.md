# Agent-usable MCP responses

## Intent

Stop ordinary agent requests from failing because a response projection, pagination hint, or common argument spelling is slightly wrong. Keep exact task identity and security boundaries for explicitly guarded operations.

## Requirements

- Treat response-token and page-character targets as soft output budgets. Automatically compact or shorten oversized output and return a successful partial result with truthful truncation and continuation metadata whenever the response can still be useful.
- Keep canonical artifacts, logs, and task state unchanged when only the response is shortened. Never report a partial result as complete.
- Accept common task-creation aliases (`objective`/`goal` and top-level acceptance criteria) and normalize obvious phase aliases such as `testing` to `test`.
- Allow ordinary request-scoped context without a fabricated Agent OS task ID. Explicitly guarded context remains bound to a real task.
- Let checkpoints persist useful progress when the optional memory audit is missing; report the audit as pending. Completion still requires a truthful memory audit.
- Keep security validation, data-loss protection, and runaway-work ceilings hard. Soft budgets never authorize larger input bodies, unsafe paths, mutations, or unbounded loops.

## Scope

MCP response projection and wire serialization, artifact/source pagination, plan/event collections, task creation/checkpoints, and repository-context input validation. Tests and callers affected by these shared contracts remain covered by the existing project implementation.
