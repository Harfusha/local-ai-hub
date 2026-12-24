# Local AI Hub documentation

Use this index for the maintained guides. Documentation describes the checked-in
contracts; installed tool availability also depends on configuration, hardware
profile and backend readiness. Read the connected MCP server's schema before
choosing an action.

## Start here

| Goal | Guide |
| --- | --- |
| Current plan, progress, evidence and next priorities | [Development status](DEVELOPMENT_STATUS.md) |
| Understand the project and try the supported setup | [Project README](../README.md) |
| Install or update a managed Hub | [Installation](INSTALLATION.md) |
| Recover from an interrupted installation or update | [Installer recovery](INSTALLER_RECOVERY.md) |
| Use the native Rust desktop | [Desktop](DESKTOP.md) |
| Follow a copyable desktop workflow | [Native desktop workflow examples](examples/native-desktop-workflows.md) |
| Capture evidence from a browser tab | [Current-tab capture](../browser_bridge/README.md) |
| Change global or project settings | [Configuration](CONFIGURATION.md) · [Project configuration](PROJECT_CONFIGURATION.md) |
| Connect a coding agent | [MCP and agents](MCP_AND_AGENTS.md) · [Provider matrix](PROVIDER_INTEGRATION_MATRIX.md) |
| Use OpenCode integration | [OpenCode](OPENCODE.md) |
| Diagnose a running installation | [Operations](OPERATIONS.md) · [Troubleshooting](TROUBLESHOOTING.md) |
| Give an agent a bounded installation/update task | [Install prompt](INSTALL_PROMPT.md) · [Update prompt](UPDATE_PROMPT.md) |

## Technical reference

| Area | Guide |
| --- | --- |
| Components and state ownership | [Architecture](ARCHITECTURE.md) · [Git-first ownership ADR](adr/0001-canonical-git-first-ownership.md) |
| Capabilities and their limits | [Features](../FEATURES.md) |
| HTTP and Python integration | [HTTP API](HTTP_API.md) · [Python SDK](PYTHON_SDK.md) |
| Registered actions and route evidence | [API registry](API_REGISTRY.md) · [Generated inventory](API_COVERAGE.md) |
| Durable execution and completion evidence | [Verified execution](VERIFIED_EXECUTION.md) |
| Business logic and cited cross-file evidence | [Business logic](BUSINESS_LOGIC.md) |
| Change review, staging and commit plans | [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) |
| Repository indexing | [Code index](CODE_INDEX.md) · [Storage](CODE_INDEX_STORAGE.md) · [Maintenance](CODE_INDEX_MAINTENANCE.md) |
| Model routes and installation | [Model capabilities](MODEL_CAPABILITIES.md) · [Qualified execution](EXECUTION_POLICY.md) · [Distribution](MODEL_DISTRIBUTION.md) · [Capability inventory](LOCAL_MODEL_CAPABILITY_INVENTORY.md) |
| Optional managed/external llama.cpp | [llama.cpp and Intel SYCL](LLAMA_CPP_SYCL.md) |
| Training and evaluation tooling | [Model training](MODEL_TRAINING.md) · [Agent evaluation](agent-evaluation/README.md) |
| Context size and accounting | [Token economy](TOKEN_ECONOMY.md) |
| Browser automation | [Browser/desktop automation](BROWSER_AUTOMATION.md) |
| Local access and command boundaries | [Security model](SECURITY_MODEL.md) · [Command broker](command-broker-safety.md) |

## Contribute and verify

Start with [Contributing](../CONTRIBUTING.md) and [AGENTS.md](../AGENTS.md).
Use [Testing](TESTING.md) for bounded checks, [type-safety scope](TYPE_SAFETY_ROLLOUT.md)
for the configured mypy boundary, and [performance budgets](PERFORMANCE_REGRESSION_BUDGET.md)
for benchmark scope. [Desktop parity](DESKTOP_PARITY.md) separates static coverage
from platform acceptance.

[Documentation maintenance](DOCUMENTATION.md) identifies canonical sources,
generated outputs and the checks required when contracts change.
[Worktree integration](WORKTREE_INTEGRATION.md) describes ownership and preservation
of existing work.

### Verification status

[RELEASE.json](../RELEASE.json) is the source of version/release-state metadata.
A static catalog, completed plan or older green CI run does not validate a later
revision. See [the December 1 documentation baseline](history/2026-12-01-documentation-baseline.md)
for the exact source revision and pre-existing validation blockers found during
this refresh. Runtime repair work in [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13)
must be assessed on its own resulting revision. The [December 2 canonical cleanup
residual-gap ledger](audits/2026-12-02-local-ai-hub-cleanup-residual-gaps.md) is
a dated focused snapshot, not full-suite, package, update-install, or host-runtime
acceptance. The [consolidated December 2 status crosswalk](https://github.com/Harfusha/local-ai-hub/blob/01e34e7b2fd1542b9a7d5e94b7b44c2143deeebe/docs/REMAINING_WORK_2026-12-02.md)
brings plan/spec/handoff dispositions into one overview; it does not replace the
file-backed planner. Subsequent repairs must be assessed on their own resulting
revision using its [CI checks](https://github.com/Harfusha/local-ai-hub/actions/workflows/ci.yml).

## History, proposals and evidence

| Material | How to use it |
| --- | --- |
| [Archived guide snapshots](history/) | Dated source/evidence history; follow the maintained guides above for current usage. |
| [Audits](audits/) and dated `AUDIT_*` documents | Findings at their recorded revisions; recheck before asserting that an issue is still open or fixed. |
| [Specifications](superpowers/specs/) and [implementation plans](superpowers/plans/) | Design intent and acceptance criteria. A proposed feature is not proof of runtime support. |
| [Profile-aware execution strategy](superpowers/specs/2026-12-01-profile-aware-execution-policy.md) | Design and acceptance criteria; implementation under review in draft PR #17. Model/task/host qualification and hardware results remain unverified. |
| [Reports](superpowers/reports/) and [handoffs](handoffs/) | Historical results and next actions; not current agent instructions. |
| [Completion and acceptance](FINAL_COMPLETION_PLAN.md) | Historical 11 December acceptance snapshot; does not describe the current working tree. |
| [Remaining work — historical handoffs](REMAINING_WORK.md) | Preserved checkpoints through 13 December; not the current work queue or runtime status. |
| [Tracked project plans](../.local-ai-hub/plans/) | Durable project work state, maintained through the supported planner interface. |

Do not copy a historical install command, model setting, dashboard route or
completion claim into a current guide without verifying its current source.
