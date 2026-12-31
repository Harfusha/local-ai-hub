# OpenCode integration

OpenCode has two separate integration paths in this repository: provider setup
for an existing OpenCode installation, and an experimental Hub-managed Windows
launcher. **The managed launcher and its acceptance-smoke command are disabled
in the current source.** Do not treat old Windows session logs as evidence that
those public entrypoints are enabled.

## Choose the relevant path

| Path | What the source provides | Current boundary |
|---|---|---|
| Existing OpenCode client | Setup-managed native plugin or standalone stdio MCP configuration, shared skills, provider identity and goal/task integration | Configuration must be checked separately from client connection and actual tool execution. |
| Hub-backed model requests | Local OpenAI-compatible gateway using Hub scheduling and configured installed model routes | A configured model name/context limit is not evidence of installed weights, runtime capacity or quality. |
| Managed Windows launcher | AppContainer/named-pipe implementation and diagnostics in `tools/opencode_local.py` | Public launch and `--acceptance-smoke` return exit 2 while runtime acceptance is incomplete. |

See [MCP and agents](MCP_AND_AGENTS.md) for tool contracts and
[the provider matrix](PROVIDER_INTEGRATION_MATRIX.md) for other clients.

## Configure an existing client

Run the [installer](INSTALLATION.md) with the OpenCode integration selected.
`[agents].opencode = true` enables setup of that provider;
`opencode_plugin_route = true` selects the bundled native plugin route.
Set the latter to `false` only when choosing standalone MCP instead. Keep one
Hub route active; preserve unrelated provider and MCP entries.

Setup resolves the user configuration directory in this order:

1. `$XDG_CONFIG_HOME/opencode`, when `XDG_CONFIG_HOME` is nonempty.
2. `$OPENCODE_HOME`, when explicitly configured and XDG is absent.
3. `~/.config/opencode`.

The repository's setup code writes `opencode.json`/JSONC-compatible configuration
through its supported merge helpers. Standalone MCP entries use
`mcp.servers.<name>`; plugin setup records the local Hub JavaScript plugin and
its MCP options. Do not copy a historical `%APPDATA%` or temporary fixture path
into the live profile. Project configuration remains project-scoped.

When the plugin sets `server.nativeMcp = true`, OpenCode supplies the
transport through `mcp.servers.local-ai-hub`. The verifier treats this
pair as one route and compares the command, working directory and
environment. A goal plugin alone supplies no MCP transport. Resolve
competing registrations in JSON and JSONC before relying on the result.
The verifier leaves both files unchanged.

During a managed update, the Hub refreshes an existing standalone
`mcp.servers.local-ai` entry only when setup recorded the plugin as unselected,
the current plugin route is disabled, and the entry still matches its ownership
record. An additional JSONC profile, plugin registration, competing
`local-ai-hub` alias or user edit leaves the route pending for review.
A verified file still requires client reload and a connection check.

The installed generated instructions and live MCP schema determine available
actions. Six core families and optional work lifecycle support depend on that
schema; hardware/profile gates still apply to individual actions. The plugin
must not widen host permissions or manufacture task verification receipts.

## Start a verified goal

Use `/goal` when durable goal tracking and formal verification help; routine
solo work does not need it. When the goal plugin is enabled in the OpenCode
profile, `/goal` can bind an existing Agent OS task by `taskId` or create a
formally verified task. For that formal task, declare an explicit evidence type
for each acceptance criterion. The evidence types are `source_review`, `test`,
and `benchmark`.

```text
/goal {"goal":"Verify the API contract","criteria":["api-contract"],"verified_execution":{"version":1,"units":{"api-contract":{"evidence_type":"test"}}}}
```

Use `/goal status` or `/local-ai-goal status` to see the current session's
state, turn count and reason in a terminal notification. The command leaves
the conversation unchanged and does not request another model turn. Headless
clients can subscribe to the `status` event on the `local-ai-hub.goal` RPC
channel and filter events by session ID.

Use the same name for a project command alias and its acceptance criterion.
For the example above, configure a test command named `api-contract` and run
`goal_verify` with that alias. A successful command under a different name
does not satisfy this criterion.
Completion requires fresh receipts for the bound task. If a pause checkpoint has
an unknown outcome, the goal stays blocked until Agent OS confirms that pause.

## Inspect configuration and runtime separately

From the Hub source/installation directory, using its Python environment:

```bash
python tools/verify_agent_handshake.py
python tools/opencode_local.py --diagnostics
```

The first command inspects configured routes and manifests; its default result
is not a live MCP handshake. `--probe-hub` is an explicit optional readiness
probe. The second command prints the managed launcher's current state without
launching OpenCode. On non-Windows systems it reports `unsupported_platform`.

After setup, inspect the selected OpenCode client's actual MCP connection and
visible tools. On OpenCode 2.2.5 a cold `mcp list` can return an empty list
before the server finishes connecting. Check the same running server after
the MCP connection event. A fresh `--standalone` process starts another server. A successful config parse or `connected` indicator alone does
not prove that a model can invoke a tool. For runtime validation, make a bounded
read using `local_ai_status` or a repository action with an explicit absolute
`root`; preserve the real result and any failure. Do not issue model requests,
release GPU reservations or alter a live profile merely to turn an unknown
check into a success claim.

### Isolated OpenCode host check

With OpenCode 2.2.5 on PATH, set `HUB_TEST_OPENCODE_HOST=1` for
`python -m pytest -q tests/test_opencode_host_repo_tool.py`. The test uses a
temporary profile, repository and loopback provider. It asks the actual
client to read a newly changed README through the plugin, native MCP and
native Code Mode. Both native routes run on a warmed private server and on
a cold standalone client. The test checks tool dispatch and the returned
diff. The user's loaded profile and model inference require separate evidence.

For native MCP with the Hub plugin loaded, the first prompt waits up to five
seconds for OpenCode to list `local-ai-hub_local_ai_repo` in its tool catalog.
The connection event can arrive before that tool appears. Concurrent prompts
share the wait. A failed connection or timeout lets the turn continue with
the tools OpenCode actually provides. The plugin opens no extra MCP client.

## Model and task boundaries

While an OpenCode process is running, the Hub gives it priority. Large Hub
language-model requests and prewarming pause. OpenCode's Hub inference proxy
remains available. Deterministic operations continue. Laya, embeddings and
reranking may share the GPU when fresh telemetry, model size estimates and
capacity leases permit. The Hub keeps at least 20% of VRAM and 2 GiB free
by default, using the larger reserve. Configure these limits with
`scheduler.opencode_gpu_headroom_fraction` and `scheduler.opencode_gpu_headroom_bytes`.
Laya can fall back to NPU or CPU and yields a previously unshared GPU session.
Unavailable capacity or estimates cause GPU admission to fail. Normal routing
resumes after OpenCode exits. An idle OpenCode process also holds priority because
process presence cannot establish whether inference is active. Already-running
work is allowed to finish. Shared model servers may retain previously loaded
models until their normal unload policy runs. The Hub does not evict models
that OpenCode could be using.

The Hub's model gateway selects local installed routes and applies scheduling,
context limits and availability checks. Explicit routes remain subject to these
checks. See [model capabilities](MODEL_CAPABILITIES.md) and
[HTTP API](HTTP_API.md) for the source contracts. Keep requested context, the
model's advertised limit, measured free capacity and verified running context
separate. A model tag or historical 128K claim proves none of the others.

The goal plugin tracks its session/task relationship and binds formal `/goal`
work to Agent OS. Tasks created for this workflow use typed
[verified-execution contracts](VERIFIED_EXECUTION.md); routine local work does
not require a task, acceptance criteria, or receipts.
Checkpoints, command receipts, completion, cancellation and recovery use the
existing Hub lifecycle. If checkpoint persistence succeeds but plan projection
fails, reconcile the binding instead of replaying the stored mutation. Host
hooks can add bounded context and deny a disallowed operation; they cannot grant
permission or replace authentic command evidence.

Laya is a Hub-owned advisory layer. An eligible typed decision may inform
routing/retrieval behind deterministic gates; it does not launch agents, bypass
explicit model choices, approve commands or mark work complete.

## Managed launcher status

[`tools/opencode_local.py`](../tools/opencode_local.py) exposes `--diagnostics`
and accepts model/project/context options, but `_run_managed` intentionally
returns exit 2 with an acceptance-blocked message. `--acceptance-smoke` is also
disabled. The private implementation is not a user-facing fallback. Do not call
it directly, remove the gate or broaden the sandbox to bypass an error.

The private integration stages a Git worktree in the AppContainer and exports
successful edits as a patch against a host-owned baseline. If the source changed
or patch export fails, cleanup removes the relay and session descriptors and
keeps the staged files for recovery. The source checkout remains under the
operator's control.

Both managed OpenCode plugins use the authenticated named-pipe `/mcp` route.
It exposes brief Hub status, `git_status` for the fixed repository, and the
session-bound goal lifecycle through `local_ai_goal_task`.

The source diagnostics list the missing acceptance areas: live named-pipe/MCP
round trips, visible Hub tool invocation, model/context and GPU behavior,
production network boundaries, cleanup and task/session receipts. Reopening the
launcher requires actual acceptance for the resulting revision; a documentation
change cannot supply that evidence.

## Troubleshooting

- **Duplicate Hub tools:** inspect plugin and standalone entries; keep the
  selected route and preserve other MCP servers.
- **Config exists but connection fails:** inspect the recorded executable,
  installation/config paths and subprocess error. Check Hub readiness separately.
- **Missing action:** inspect the live schema and feature/profile configuration;
  do not substitute an undocumented alias.
- **State conversion refuses startup:** follow [installer recovery](INSTALLER_RECOVERY.md).
  Do not erase state, change project roots or start another in-process runtime.
- **Managed launcher reports blocked:** this is the current public behavior,
  not an installation workaround request.

## Source and historical evidence

Current source: [`tools/setup.py`](../tools/setup.py),
[`OpenCode adapter`](../src/local_ai_hub/client_adapters/adapters/opencode.py),
[`native plugin`](../plugins/opencode/local-ai-hub),
[`goal plugin`](../tools/opencode_goal),
[`managed launcher`](../tools/opencode_local.py), and
[`handshake inspection`](../tools/verify_agent_handshake.py).

The merged 2026-11-27–30 development logs and machine-specific test results are
preserved in [historical OpenCode checkpoints](history/opencode-checkpoints-2026-11-30.md).
They retain their original outcomes and limitations and are not the current
installation procedure or a completion checklist.
