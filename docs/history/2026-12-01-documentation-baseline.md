# Documentation refresh baseline — December 1, 2026

> Historical snapshot. These observations refer to `master` commit
> `77fa31e55deafd3922c07dd89809b3ccff31e874`, the base of the documentation PR.
> They are not a claim about a later merge or an installed Hub.
> [Current documentation](../README.md).

The refresh compares the maintained guides, examples and generated instructions
with this source revision. Runtime repair work is tracked separately in
[PR #13](https://github.com/Harfusha/local-ai-hub/pull/13).

## Material documentation drift

- README called 8.2.1 stable while `RELEASE.json` recorded `release-candidate`.
- Contributor instructions used a different clone URL, the 4.0 product contract,
  eight MCP tools, remote API tokens and an unselected full-suite command.
- Current guides mixed retired web dashboard instructions with native desktop
  operation, and described durable Agent OS state as SQLite-only.
- Provider snapshots and examples diverged from the generator and current action
  contracts, including a task-creation example without typed execution evidence.
- Several user guides interleaved current instructions with thousands of lines of
  dated receipts, handoffs and implementation claims.
- The root final implementation report duplicated the November 25 report and
  presented its historical completion verdict without enough current context.

## Pre-existing validation blockers

`python3 -m compileall -q src tools tests` exited 1 on the base revision:

| File | Compiler error |
| --- | --- |
| `src/local_ai_hub/agent_task_mutation.py` | Repeated `expected_binding` keyword. |
| `src/local_ai_hub/http_post_tasks.py` | Repeated `expected_binding` keyword. |
| `src/local_ai_hub/mcp_tools_coord.py` | Duplicate `expected_binding` function argument. |
| `tests/test_crash_maintenance_diagnostics.py` | Repeated `_handle_telemetry_post` keyword. |

The initial `surface_inventory.py --check` matched the JSON artifact but reported
drift in its rendered Markdown catalog (686 source inventory rows). The
documentation refresh regenerates that catalog from source.

The initial `audit_agent_surface.py` reported changed response contracts, retired
route/action entries and two unclassified GET routes
(`/api/agent-state/daemons`, `/api/logs/sources`). Its ledger already described
itself as `historical_merge_requires_review`. Correcting prose or regenerating an
inventory does not supply the missing response-policy review.

Passing documentation checks establish agreement of the covered documents,
examples and generated files. They do not repair these runtime defects or prove
release readiness. Re-run the relevant runtime and platform checks on the
integrated repair revision.
