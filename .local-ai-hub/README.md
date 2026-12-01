# Local AI Hub Project Workspace

This directory holds the repository's durable project records. The supported
planner and Agent OS interfaces maintain their schemas and revisions; do not
edit plan JSON directly to record progress or manufacture verification evidence.

| Path | Ownership |
| --- | --- |
| `project.json` | Portable project identity and manifest. |
| `plans/` | Versioned `.plan.json` files for project goals, tasks, dependencies and deliverables. |
| `decisions/` | Project decisions in the default workspace layout. |
| `knowledge/` | Reviewed project knowledge and its source relationships. |
| `agent-os/` | Portable tasks, memory, incidents, questions, handoffs and verification records published by the supported workflow. |
| `local/`, `telemetry/` | Local runtime data excluded by this directory's ignore rules. |

The default specification directory is
[`docs/superpowers/specs/`](../docs/superpowers/specs/); workspace paths can be
overridden through project configuration. Portable verification records retain
their provenance and limitations; publishing them does not prove a new checkout
has passed the corresponding checks.

Use `plan_smoke_` or `plan_ephemeral_` prefixes for validation-only plans and keep
durable work under stable project-specific IDs. The existing
[ignore file](.gitignore) also contains broader historical name patterns;
check that a new durable record is tracked rather than assuming any filename
will be included. Do not ignore the whole `plans/` directory or discard useful
project state during an update.

A source checkout does not supply an active Hub connection. When its planner
interface is unavailable, follow [the repository guide](../AGENTS.md) and
[contributor workflow](../CONTRIBUTING.md) for authorized work, preserve existing
records, and report the limitation. For storage and recovery details, see
[architecture](../docs/ARCHITECTURE.md),
[project configuration](../docs/PROJECT_CONFIGURATION.md), and
[the ownership decision](../docs/adr/0001-canonical-git-first-ownership.md).
