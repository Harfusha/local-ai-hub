# Agent-usable MCP responses — implementation plan

## Design

See `docs/superpowers/specs/2026-11-28-agent-usable-mcp-responses-design.md`.

## Work

1. Make shared MCP projection and wire budgeting return bounded partial pages instead of 413 errors; preserve identifiers, status, provenance, and accurate continuation offsets.
<<<<<<< HEAD
<<<<<<< HEAD
2. Make request/task inputs actionable at the public boundary: require canonical nested `contract.goal` for task creation, normalize supported phase names, and keep guarded context tied to verified tasks while allowing request scope without an ID.
3. Separate checkpoint progress from completion audit enforcement; retain pending-audit warnings and strict completion checks.
4. Inspect available runtime log evidence, review all affected 413/argument-gate branches, canonical task projection collisions, and post-mutation response acknowledgements, then run only authorized bounded validation.
=======
2. Make request/task inputs tolerant at the public boundary: normalize task-create aliases and phase names; keep guarded context tied to verified tasks while allowing request scope without an ID.
3. Separate checkpoint progress from completion audit enforcement; retain pending-audit warnings and strict completion checks.
4. Inspect available runtime log evidence, review all affected 413/argument-gate branches, then run only authorized bounded validation.
>>>>>>> origin/feat/native-desktop-hub
=======
2. Make request/task inputs tolerant at the public boundary: normalize task-create aliases and phase names; keep guarded context tied to verified tasks while allowing request scope without an ID.
3. Separate checkpoint progress from completion audit enforcement; retain pending-audit warnings and strict completion checks.
4. Inspect available runtime log evidence, review all affected 413/argument-gate branches, then run only authorized bounded validation.
>>>>>>> codex/pr9-v4-completion
