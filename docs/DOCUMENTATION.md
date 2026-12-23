# Maintaining documentation and agent instructions

Each current guide should explain a supported workflow, name its source of truth
and link to related guides. Keep implementation history in dated evidence
documents. [The documentation index](README.md) is the entry point.

## Sources of truth

| Contract | Canonical source | Update alongside it |
| --- | --- | --- |
| Version and release state | [RELEASE.json](../RELEASE.json), [pyproject.toml](../pyproject.toml), [package version](../src/local_ai_hub/__init__.py) | README release line and release notes; never infer stability from a version number. |
| Global defaults and hardware overrides | [defaults.toml](../defaults.toml), [packaged defaults](../src/local_ai_hub/defaults.toml), [hardware profiles](../src/local_ai_hub/hardware.py) | Configuration, model guides, installation prompts. |
| Project settings and canonical state | [project configuration](../src/local_ai_hub/project_config.py), [repository plans](../src/local_ai_hub/repo_plan/), [ownership ADR](adr/0001-canonical-git-first-ownership.md) | Project configuration, architecture and recovery guidance. |
| MCP fields, actions and feature gates | [operation contracts](../src/local_ai_hub/operation_contracts.py), [feature resolution](../src/local_ai_hub/features.py), [MCP dispatch](../src/local_ai_hub/mcp_server.py) | Agent guides, examples, generated provider snapshots and API inventory. |
| HTTP routes and SDK | [route registry](../src/local_ai_hub/http_route_registry.py), route handlers, [client](../src/local_ai_hub/client.py) | HTTP API, Python SDK and API inventory. |
| CLI flags and setup behavior | [hubctl](../tools/hubctl.py), [setup](../tools/setup.py), [update](../tools/update_install.py), [desktop bridge](../tools/desktop.py) | Installation, operations, desktop and copyable prompts. |
| Provider rules and skills | [generator](../src/local_ai_hub/generator.py), [planner/host instructions](../src/local_ai_hub/repo_plan/host_adapters.py) | Generated provider bundles, the root managed planner block, and the concise prompt reference block from `generate_operator_prompt_guidance()`. |
| Test selection and release checks | [pytest configuration](../pyproject.toml), [test hooks](../tests/conftest.py), [CI](../.github/workflows/ci.yml), [desktop CI](../.github/workflows/desktop.yml) | Contributing, testing, parity and acceptance guidance. |

Follow code and current configuration when documenting implemented behavior.
A specification can describe a stronger target: label the gap explicitly rather
than presenting the target as complete. Installed MCP schemas may expose fewer
actions than the source registry because of profile or feature gates.

## Generated documentation

Provider bundles under `plugins/` are reproducible snapshots from the shipped
defaults. An actual installation regenerates its instructions for its effective
configuration. Do not hand-edit a copied skill or action list and leave its
generator unchanged.

Use `tools/sync_provider_docs.py` and `tools/check_provider_assets.py` for the
portable repository snapshots. The runtime generator loads effective hardware
and capability evidence, so CI smoke runs write to a temporary output directory
instead of the checkout; this keeps host-specific generation separate from the
versioned portable bundles.

Every canonical skill starts with a short `Quick start` containing `Trigger`,
`Skip`, `Example`, `Expected`, and `On failure`. Keep examples valid for the
available action contract. `tools/check_skill_consistency.py` checks these
fields in source skills and provider copies.

From the repository root:

```bash
python tools/sync_provider_docs.py --write
python tools/sync_prompt_policies.py --write
python tools/surface_inventory.py --write-report
```

The prompt synchronizer updates only its shared reference block and preserves
the installation/update workflow around it. It rejects embedded full runtime
policy dumps so regeneration cannot restore the removed duplication.

These commands update repository documentation/generated assets. Review the diff
before committing it. They do not establish runtime correctness or mint
verification receipts.

Check without writing:

`python tools/surface_inventory.py --check-source` checks source inventory drift
without reading ignored local reports. `--check` also verifies any existing
local coverage reports. Use `--write-report` to regenerate those reports when
you intend to replace them.

```bash
python tools/check_docs.py
python tools/sync_provider_docs.py --check
python tools/sync_prompt_policies.py --check
python tools/surface_inventory.py --check
```

The lightweight documentation CI job checks maintained links/anchors, release
wording, generated instruction drift, the source-derived API catalog, typed task
examples, SDK helper names and the installer's prompt synchronization path. It
installs only pytest and exercises contract validators and temporary prompt files
without starting the Hub or loading models. API registration and source evidence
are not behavioral acceptance.

It also validates the source anchors in the search benchmark fixture. When a
guide heading or example changes, review the affected labels in
[`tests/fixtures/search_benchmark_cases.json`](../tests/fixtures/search_benchmark_cases.json).
Keep the original query intent and meaningful relevant targets, update its
`case_set` identity when labels change, and rerun the source-anchor tests.
An older benchmark result must retain its original case set; valid anchors do
not establish search quality for the new corpus.

Maintained link checks include root guides, top-level `docs/` guides, storage
ADRs, provider bundles, repository skills, GitHub Markdown instructions/templates,
the browser extension README and `.local-ai-hub/README.md`. Keep the contributor
PR template aligned with scoped validation; it must not ask every prose change
to claim an unselected full-suite run.

[agent-surface-audit.json](agent-surface-audit.json) is a reviewed response-policy
ledger, not an output to blindly regenerate. `python tools/audit_agent_surface.py`
reports stale or unreviewed contracts. Review a changed handler's actual policy
before updating its disposition; do not replace every source snapshot simply to
make this gate green.

## Write examples that can be followed

- Use repository-relative links and commands from the current parser or schema.
  Put placeholders in code spans and explain which returned values must be reused.
- Separate a source checkout, managed installation and installed running service.
  Commands that modify user client files or download models must say so.
- Name prerequisites: bootstrapped root, active task/session, feature gate,
  installed model or explicit operator authorization when required by that path.
- Describe configured routes, supported behavior and observed runtime results
  separately. Model names in config do not prove installed weights or quality.
- Show failures and remaining checks honestly. Static source inspection,
  synthetic tests, local integration, platform CI and live hardware acceptance
  answer different questions.

For a documentation change, run the relevant static checks and any existing
tests that validate changed examples. Do not start the full runtime test suite,
install a desktop, or download a model just to validate prose.

## Keep historical evidence identifiable

Dated audits, handoffs, benchmark results and archived guide snapshots retain
their original observations. Put an explicit historical banner at the top.
Root-level historical documents in `docs/` use
`<!-- historical-document -->` so the maintained-guide checker can distinguish
them from current operator guidance. Files in `docs/history/`,
`docs/audits/`, `docs/handoffs/` and `docs/superpowers/` are separate evidence or
design collections; they are not the source of current install instructions.
Archived guide snapshots in `docs/history/` are excluded from source distributions,
alongside the existing audit and Superpowers collections.

When moving a document, repair relative links or link the preserved source at its
recorded revision. Keep meaningful dates, revision IDs and limitations. Do not
edit historical pass counts into new claims, erase unresolved acceptance work,
or use an archive marker to hide errors in a current guide.

The root `FINAL_IMPLEMENTATION_REPORT.md` links to its single historical copy.
New PRs should describe their actual changed scope and verification instead of
adding another global “everything is complete” report.
