# Provider integration matrix

This matrix describes the **configuration surfaces implemented by this
repository**, not installed or verified state on a particular computer. The
canonical setup code is [`tools/setup.py`](../tools/setup.py); adapter capability
reports come from [`client_adapters`](../src/local_ai_hub/client_adapters).
Provider settings live under `[agents]` in [`defaults.toml`](../defaults.toml).
All named providers are enabled for discovery by default; that does not install
an absent host or prove a connection.

## Provider routes

| Provider | Repository setup surfaces | Important boundary |
|---|---|---|
| Codex | [Bundled stdio plugin](../plugins/codex/local-ai-hub/README.md); standalone stdio or explicitly enabled MCP HTTP in `~/.codex/config.toml`; skills and managed `AGENTS.md` | An enabled native plugin takes precedence over the standalone Hub entry. Setup checks an opted-in HTTP endpoint before replacing that entry. Hook trust and approvals remain host-controlled. |
| Antigravity | `plugins/antigravity/local-ai-hub`; `.gemini/config/mcp_config.json` and hooks; shared Gemini skills/instructions | Plugin and setup-managed routes must not duplicate MCP/hooks. Use the host's actual lazy-tool alias. |
| Gemini CLI | `plugins/gemini/local-ai-hub` extension; standalone `~/.gemini/settings.json`; skills and `GEMINI.md` | Extension presence, enablement, trust and live connection are separate observations. Antigravity has separate MCP/hook files. |
| Claude Code | `plugins/claude/local-ai-hub`; standalone `~/.claude.json`; skills, `~/.claude/CLAUDE.md` and managed settings hooks | Setup detects an enabled plugin route; unrelated host configuration is preserved. |
| Cursor | `plugins/cursor/local-ai-hub`; standalone `~/.cursor/mcp.json`, skills, rules and hooks | Native manifest presence does not prove activation or permission to run hooks. |
| Windsurf Cascade | `~/.codeium/windsurf/mcp_config.json`, skills, `memories/global_rules.md` and hooks | Uses setup-managed integration; do not infer support for the other providers' plugin formats. |
| Devin Local | User MCP/config/skills and `~/.devin/global_rules.md`; optional `plugins/devin/local-ai-hub` | `devin_plugin_route` defaults to `false`. An explicit plugin route requires host installation/trust. |
| GitHub Copilot / VS Code | Copilot user locations under `~/.copilot` or `COPILOT_HOME`; CLI `mcp-config.json`; project `.vscode/mcp.json`; `plugins/copilot/local-ai-hub` | CLI `mcpServers` and VS Code `servers` shapes differ. A bundled plugin is not automatically installed/trusted by the host. |
| OpenCode | Native plugin or standalone MCP in the resolved OpenCode user config; skills and instructions | `opencode_plugin_route` defaults to `true`. XDG resolution precedes `OPENCODE_HOME`; see [OpenCode](OPENCODE.md). Managed Windows launch is separately disabled pending acceptance. |
| Other MCP clients | Explicit `extra_mcp_json_paths` or `extra_vscode_mcp_paths` | These wire only the selected configuration format; no host hooks or runtime support are inferred. |

Use [installation](INSTALLATION.md) for setup selection and
[MCP and agents](MCP_AND_AGENTS.md) for explicit roots and tool contracts. Global
stdio MCP `cwd` is the installation directory; repository requests still require
the real project root. The setup-managed Codex HTTP entry has a URL instead
of `cwd`; its separate MCP port is described in [MCP and agents](MCP_AND_AGENTS.md#shared-codex-http-transport).
`LOCAL_AI_AGENT`, `LOCAL_AI_AGENT_PROFILE` and
`X-LocalAI-Agent` are routing/attribution metadata, not credentials or permission
principals. Hub access remains loopback-only and single-owner.

## Instructions and shared generated bundles

The seven portable provider bundles contain the same orchestrator, planner and
token-economy skill snapshots. Their authoritative sources are:

- [`generator.py`](../src/local_ai_hub/generator.py): orchestrator text, tool
  references, global policy and the token-economy skill.
- [`plan-led-work`](../skills/plan-led-work/SKILL.md): the shared planner skill.
- [`host_adapters.py`](../src/local_ai_hub/repo_plan/host_adapters.py): the managed
  planner instruction block.
- [`sync_provider_docs.py`](../tools/sync_provider_docs.py): portable bundle
  regeneration from repository defaults without probing the editing machine.

Check with `python tools/sync_provider_docs.py --check`; after intentional source
changes run `--write`. Installed setup generates instructions from **effective**
configuration, including hardware/profile overrides. Bundled action/model lists
are examples of a configuration, and the live MCP schema always wins. Do not
copy a developer machine's generated skill into the portable bundles.

## What verification establishes

`setup-report.json.provider_integration` records configuration/component results
separately from host installation, enablement, trust, connection, visible tools
and runtime verification. Preserve explicit unknown or not-probed states.

[`tools/verify_agent_handshake.py`](../tools/verify_agent_handshake.py) inspects
configuration by default. `HUB_ROUTE_CONFIGURED`, `PLUGIN_ENABLED_CONFIGURED`
and `PLUGIN_MANIFEST_PRESENT` identify their respective configuration evidence;
they are not successful handshakes. The optional `--probe-hub` checks
`/ready` on loopback using the port from `LOCAL_AI_CONFIG` or the checkout's
`config.toml` (default 11435). It requires HTTP 200 and JSON `ready: true`.
When the verifier runs inside a managed installation, it also requires
`success: true`, the same version, installation ID and runtime source
fingerprint. A source tree without an ownership manifest reports only
listener readiness. A matching version alone cannot confirm a deployment.
The separate `--probe-mcp` initializes the bundled stdio server and checks its
tool catalog. If either requested check fails, the command exits with code 1.
Only a real host session can establish actual tool visibility and a successful
bounded call.

Provider hooks provide bounded guidance or deterministic denials. They cannot
approve a host permission, turn a denied command into an allowed one, or mint
completion evidence from prose. Native plugin trust/review remains with the
host. A hook inventory describes implemented events, not a claim that every
possible lifecycle event is handled.

## Laya across providers

Eligible requests use one Hub-owned Laya runtime and typed deterministic
baselines. Decisions can advise routing, context budgets and retrieval choices;
they do not execute tools, grant permissions, publish repository state or approve
completion. Active configuration alone does not prove a loaded checkpoint or
acceptable model quality. Request-only telemetry and task-bound verification
must remain distinct. See [architecture](ARCHITECTURE.md) and
[model capabilities](MODEL_CAPABILITIES.md).

The earlier host observations and offline test counts are retained in
[the dated provider evidence](history/provider-evidence-2026-11-24.md). They are
historical evidence, not verification of the current checkout or another host.
