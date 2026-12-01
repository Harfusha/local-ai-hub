# Historical record: OpenCode integration checkpoints

> Preserved from `docs/OPENCODE.md` at master `77fa31e55deafd3922c07dd89809b3ccff31e874`. Dates, commands, machine paths, results and unresolved items below describe their recorded snapshots. They are not current setup instructions or acceptance evidence for another revision. See [the current guide](../OPENCODE.md).

# OpenCode integration (in progress)
> Reconciled source snapshots: HEAD `cf7ca46096032b5dfeda2281bcd1d86011787c5a` and incoming `codex/opencode-max-integration-wip-2026-11-29` at `61bd8ab471e1300c001ef58a8ae8475ba3839ec7`. Dated checkpoints retain the status reported at their source revision; no runtime claim was refreshed during this merge.

## Historical status summary from the HEAD source snapshot (`cf7ca460`)

The following summary is retained verbatim from that source version. “Latest” and “current” in its subsection titles refer to that snapshot, not to the present checkout.


### Latest managed-runtime checkpoint (2026-11-30)

- Isolated OpenCode 2.2.5 ran in the managed AppContainer with the configured
  `gemma4:12b-128k` route (Q4_K_M weights). It called live `local_ai_status`
  and `local_ai_repo(git_status)` through the named-pipe MCP transport. Ollama
  reported 100% GPU placement; the monitored peak was 12,445 MiB used and
  3,551 MiB free. This does not prove coding quality or 128K capacity.
- The active model policy caps OpenCode at 65,536 context tokens. The model's
  advertised context and `OLLAMA_KV_CACHE_TYPE=q4_0` environment do not prove
  runtime 128K or Q4 KV use; Hub status still reports KV runtime verification
  false.
- Task-scoped completion fencing is covered by the focused receipt tests
  (**24 passed**) and six focused `FencingLeaseStore` tests. These are source
  tests; no real OpenCode task receipt/completion run occurred.
- Releasing the observed GPU reservation generation returned terminal HTTP
  409 (`lease is missing, active, unexpired, or changed`). The release was not
  retried; no model request followed it. Managed launcher remains fail-closed.
- Targeted launcher tests passed (**12 passed**). No full test suite ran.
  The user OpenCode profile was not changed.

### Latest continuation status (2026-11-29)

- `opencode --version` reports `v2.2.5`. The Hub was restarted with
  `python tools/service.py restart` (**exit 0**, `restarted`). A fresh
  `python tools/hubctl.py status` reports Hub v8.2.1 online, Ollama online,
  three Gemma tags installed, and no active model. No inference or GPU
  reservation change was performed.
- `local_ai_status` reports `gpu_admission_state=unknown`,
  `vram_pressure=unknown`, and `active_model=null`; the independent
  `gpu_reservation_status` reports `free`. Free reservation does not prove
  capacity for Gemma 128k, so no model request was run.
- Targeted task-context coverage passed:
  `python -m pytest tests/test_t08_http_memory_context_immutable.py -q --tb=short --show-capture=no`
  (**5 passed**). Fixtures now use canonical `.local-ai-hub/agent-os/memory`
  records; repository memory deletion through `/api/agent-state/memory` is
  expected to fail closed with HTTP 409 and direct callers to
  `/api/repo/knowledge/manage`.
- Cross-process lifecycle checks passed: the focused OpenCode goal-controller
  checkpoint-recovery Node test (**1 passed**) and
  `python -m pytest tests/test_agent_task_cas.py::test_stale_checkpoint_client_cannot_overwrite_newer_checkpoint tests/test_agent_task_cas.py::test_cross_process_session_bound_checkpoint_and_cancel_have_one_cas_winner -q --tb=short --show-capture=no`
  (**2 passed**). These are isolated/source-level checks, not a live Hub receipt.
- Focused OpenCode goal resume/controller binding tests passed (**8 passed**):
  `node --test --test-name-pattern='resume' tools/opencode_goal/controller.test.js tools/opencode_goal/transport.test.js`.
  They verify plugin-side binding and recovery only; the earlier live `task_resume`
  HTTP 500 remains unexplained and was not retried.
- OpenCode local-only routing guards passed:
  `python -m pytest tests/test_opencode_gateway.py::test_opencode_gateway_rejects_uninstalled_local_model_without_dispatch tests/test_opencode_gateway.py::test_opencode_gateway_fails_closed_when_local_model_inventory_is_unavailable -q --tb=short --show-capture=no`
  (**2 passed**). Both prove no Hub/provider dispatch occurs when the configured
  model is absent or local inventory cannot be read.
- Hub queue/model-route, bounded-context fallback, and taskless Laya advisory
  tests for OpenCode, Codex, and Antigravity passed (**12 passed**). Command:
  `python -m pytest tests/test_t04_public_api_contracts.py::test_chat_completions_uses_only_configured_installed_models_through_hub tests/test_t04_public_api_contracts.py::test_chat_completions_accepts_explicit_opencode_model_role tests/test_t04_public_api_contracts.py::test_opencode_context_policy_uses_bounded_fallback_without_vram_evidence tests/test_t04_public_api_contracts.py::test_chat_completions_rejects_remote_or_uninstalled_model_without_dispatch tests/test_t04_public_api_contracts.py::test_chat_completions_sse_is_openai_shaped_and_still_uses_hub_queue tests/test_laya_request_scope_entrypoints.py::test_repository_scoped_chat_uses_taskless_laya_model_route_for_provider tests/test_laya_request_scope_entrypoints.py::test_explicit_proxy_model_bypasses_laya_route tests/test_laya_request_scope_entrypoints.py::test_proxy_without_authorized_repository_root_bypasses_laya -q --tb=short --show-capture=no`.
- The integrated OpenCode HTTP → real `LocalAIServices.proxy_request` →
  scheduler-entrypoint test passed (**1 passed**):
  `python -m pytest tests/test_t04_public_api_contracts.py::test_opencode_gateway_routes_real_service_request_through_hub_scheduler -q --tb=short --show-capture=no`.
- Focused shared GPU fence/capacity/unknown-outcome contracts passed
  (**13 passed**, synthetic telemetry and test runtimes):
  `python -m pytest tests/test_gpu_capacity_lease.py::test_capacity_lease_aggregates_multiple_owners tests/test_external_gpu_reservation_lifecycle.py::test_scheduler_requires_fresh_gpu_telemetry_before_capacity_lease tests/test_external_gpu_reservation_lifecycle.py::test_internal_and_external_claims_share_one_atomic_fence tests/test_external_gpu_reservation_lifecycle.py::test_competing_external_reservations_have_one_winner tests/test_scheduler_status_external_reservation.py::test_scheduler_status_tracks_external_reservation_fence tests/test_scheduler_status_external_reservation.py::test_isolated_scheduler_can_share_hub_gpu_fence_with_separate_state tests/test_mixed_scheduler_integration.py::test_scheduler_admission_uses_measured_free_capacity_not_reservation_budget tests/test_mixed_scheduler_integration.py::test_scheduler_dispatch_coadmits_around_resident_capacity_lease tests/test_local_model_availability.py::test_cancelled_scheduler_worker_without_cleanup_is_outcome_unknown -q --tb=short --show-capture=no`.
- Additional focused checks passed:
  - `python -m pytest tests/test_setup.py tests/test_verify_agent_handshake.py tests/unit/test_client_adapter_opencode.py -k opencode -q --tb=short --show-capture=no` (**28 passed**).
  - `python -m pytest tests/test_opencode_local_launcher.py tests/test_mcp_live_wire_schema.py::test_opencode_mcp_schema_keeps_action_enum_but_omits_large_conditional_union -q --tb=short --show-capture=no` (**8 passed**).
  - `python -m pytest tests/test_opencode_pipe_dispatch.py -q --tb=short --show-capture=no` (**11 passed**).
  - `node --test tests/js/opencode_goal_cancel.test.mjs tests/js/opencode_pipe_client.test.mjs` (**10 passed**).
  - Task zombie reaper and MCP contract (**26 passed**): `python -m pytest tests/test_shared_runtime_security_lifecycle.py::test_task_reaper_canonical_action_is_scoped_and_retired_aliases_reject tests/test_shared_runtime_security_lifecycle.py::test_task_reaper_uses_authenticated_token_and_explicit_repository_root tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_real_store_preserves_other_tasks_and_identities tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_hides_foreign_or_missing_tasks tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_does_not_partition_tasks_by_session tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_rejects_invalid_mutation_inputs tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_preserves_fresh_task tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_does_not_overwrite_concurrent_heartbeat tests/test_shared_runtime_security_lifecycle.py::test_scoped_reaper_does_not_report_store_failure_as_empty_success tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_task_zombie_reap_forwards_recovery_flag tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_task_zombie_reap_rejects_missing_or_nonstring_identity -q --tb=short --show-capture=no`. These isolated checks do not prove live client or Hub behavior.
- Read-only resource snapshot: `ollama list` contains `gemma4:12b-128k`
  (`8.0 GB`); `ollama ps` showed no resident model. `nvidia-smi` reported
  RTX 5070 Ti, `16303 MiB` total and `13663 MiB` free. These figures do not
  establish scheduler admission, effective 128k context, Q4 KV cache, or safe
  inference capacity.
- Missing historical checkouts no longer block migration of the whole Hub.
  The installed state reached version 13; `agent_task_scope_v4_migration.json`
  reports `converted=699`, `retired=0`. A read-only SQLite check reported
  `quick_check=ok`, 830 task projections, 25,448 events, and 1,990 event
  cursors. All 830 task scopes were version 4. The source process's exit code
  was not captured, so these state markers and database checks are the evidence.
- Migration quarantines task records whose exact historical checkout is gone;
  it does not invent or remap roots. Snapshot showed 131 tasks across 68 missing
  roots, including `C:\Ostatní\WoodTycoon.worktrees\p23-on-demand-world`.
  In-flight tasks were fenced for re-review: snapshot showed 776 blocked tasks
  in total. The missing-checkout records are individually non-addressable.
- Targeted migration tests passed before live migration:
  `python -m pytest tests/test_state_migration_registry.py tests/test_agent_state_migration_records.py -q --tb=short --show-capture=no`
  (**50 passed**); the focused migration subset passed (**4 passed**).
  `AgentStateStore` and `TaskStore` initialized against an isolated v13 copy;
  its SQLite `quick_check` passed. No full test suite was run.
- After Hub restart, live `opencode mcp list --log-level error` exited 0:
  `browser-mcp` and `local-ai-hub` connected; `scan2cad` failed with `NotFound`
  because its command points into a removed pytest temp directory. This proves
  live MCP connection, not model-visible tools or a model-issued Hub action.
- Separate temporary standalone probes returned `No MCP servers configured`
  while `opencode debug config` showed `mcp.servers.local-ai-hub` and
  `scan2cad`. The standalone config/runtime discrepancy remains; the live
  profile was not changed. No OpenCode model request ran.
- OpenCode documents a client/server architecture: local clients connect to a
  server, while `opencode run --standalone` uses a private server. The isolated
  AppContainer evidence records `EACCES` for OpenCode's own local client/server
  transport under the strict network policy. Standalone mode is not evidence
  that this transport works inside the production sandbox; do not broaden
  loopback access to bypass the restriction. See the official
  [CLI architecture](https://opencode.ai/docs/cli/) and
  [CLI command reference](https://opencode.ai/docs/cli/commands/).
- Production managed-launcher acceptance remains **unverified**: live MCP
  visibility, real Gemma inference, authentic receipts, live GPU fencing, and
  race-safe workspace confinement still lack current receipts. Keep the
  launcher fail-closed. The full test suite was not run.

### Continuation status (2026-11-27)

- `opencode mcp list` reports `local-ai-hub` and `browser-mcp` connected. The
  stale `scan2cad` server still fails because its configured root is a removed
  pytest temporary directory. Connection does not prove that OpenCode exposes
  Hub tools to the model or that a model request succeeds. The current profile
  statically points the Hub MCP and goal plugin at this master checkout,
  preserves the disabled direct Ollama provider, and routes through
  `http://127.0.0.1:11435/api`.
- The configured Gemma model limit is 131,072 context tokens with 4,096 output
  tokens. This is profile configuration only; the running server's effective
  context and Q4 KV cache mode are not verified.
- The configured Hub provider remains the route for local model requests. After
  the managed Hub restart, a fresh status read reports Hub and Ollama online,
  `degraded: false`, active model `qwen3.5:9b-nvfp4`, and VRAM pressure
  `unknown`. `nvidia-smi` reports 16,303 MiB total, 9,804 MiB used and 6,192
  MiB free; the independent GPU reservation status is free. This does not
  verify the configured Gemma route, effective context, or GPU admission for
  OpenCode. No model inference was run in this continuation.
- The production AppContainer launcher smoke had an unknown/truncated result.
  Process inspection found no OpenCode run process, but one empty generated
  temporary directory remains and its cleanup was not verified. Production
  isolation and child-process cleanup therefore remain unaccepted. The
  isolated fake-Hub managed-launcher test had mixed results: two runs timed out
  before a Hub request, while two later runs passed and sent the expected POSTs.
  No source change explained the difference; treat reliability as unverified.
- `TaskStore.complete` now uses the shared `work_fencing.sqlite3` store with a
  unique owner, monotonic task attempt, exact hashed task scope and
  `commit_guard`. Focused task lifecycle and fence tests pass (35 passed, 1
  Windows symlink-privilege skip); working-checkout `release_check.py
  --allow-installed` passes. Live OpenCode inference, runtime Laya/provider
  receipts, and trusted task completion receipts remain unverified.

### Static OpenCode profile check (2026-11-27)

Read-only inspection of `%USERPROFILE%/.config/opencode/opencode.json` found the
default model `local-ai-hub/gemma4:12b-128k`. The `local-ai-hub` provider uses
`@opencode/ai/providers/openai-compatible` with `baseURL` set to
`http://127.0.0.1:11435/api`. Every configured agent model override in this
file uses the `local-ai-hub/` provider prefix. This records the configured
route; it does not prove a successful live model request.

The same file has `mcp.servers` entries named `scan2cad` and `local-ai-hub`,
matching the current OpenCode V2 MCP configuration shape. Static entries do
not prove that OpenCode connected, trusted the server, or exposed its tools to
the model. No `opencode mcp list`, UI, model inference, or profile write was
performed for this check. See the [OpenCode MCP server configuration](https://opencode.ai/docs/mcp-servers/).

The focused launcher test `python -m pytest tests/test_opencode_local_launcher.py -q`
passed (4 tests). It uses a fake session and temporary files; it does not prove
production AppContainer transport, live MCP visibility, or real-model inference.

The OpenCode MCP adapter now sets `PYTHONPATH` only to a resolved `src` folder
inside the Hub install root, or to an empty value when that folder is absent.
It no longer copies the launching process's `PYTHONPATH` into OpenCode's MCP
server environment. Regression coverage is in
`tests/unit/test_client_adapter_opencode.py` and passes with the focused
gateway suite (15 tests); this is configuration-level evidence, not live MCP
or sandbox acceptance.


## Current host snapshot (2026-11-25)

Read-only checks found OpenCode `v2.2.5`; `opencode mcp list` reports
`browser-mcp` connected and the configured `scan2cad` server failed because its
configured root is a stale pytest temporary directory. The user's
`%USERPROFILE%/.config/opencode/opencode.json` has the Hub plugin pointing at
`%USERPROFILE%/.local-ai-hub`, but no native `local-ai-hub` MCP server. This
checkout has not been installed into that profile. Hub and Ollama are online;
Hub reports no active model, nominal VRAM pressure and a free GPU reservation.
`nvidia-smi` reported 11,296 MiB free. No Gemma inference or live OpenCode-to-
Hub tool call was started in this snapshot.

The source gateway routes OpenCode inference through the Hub scheduler and its
shared GPU fence. Do not add a second external reservation around those Hub
requests: it would block the Hub scheduler that must serve them. The remaining
GPU proof is a live OpenCode request through the gateway while Hub admission is
observed, followed by safe reservation release.

An offline Windows test runs the existing MCP adapter inside AppContainer and
passes a repository search through the authenticated named-pipe bridge to a
fake Hub using a test-only restricted credential. The exact brief status URL is
also permitted by the restricted profile and tested through the fake Hub. This
is not live Hub, installed-runtime, or GPU acceptance.
The bounded MCP pipe now optionally advertises `local_ai_repo` with only
`action=search`, `query`, and `limit`; the client cannot choose a root. Its
Windows AppContainer regression invokes the real `mcp_server` repository tool
through the host callback and `HubClient(auto_start=False)`, then checks the
fixed lexical `/api/search` request against a fake HTTP server. Targeted checks
passed: `tests/test_opencode_appcontainer.py` plus selected broker cases (13
passed, 1 skipped), and
`tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler`
(1 passed). Broker tests also reject malformed OpenCode client identity and
turn oversized results into bounded JSON-RPC errors (included in the latest
10-test focused run). This proves only the isolated test callback path; a production
launcher caller, live Hub, OpenCode UI handshake, model, and GPU remain
unverified. The launcher remains fail-closed.
In a separate offline test, OpenCode 2.2.5 loaded the MCP configuration but
did not expose the server to the model; `mcp list` reported no configured
servers. A test-only plugin using `ctx.mcp.transform` also failed to expose the
server. The experimental sandbox config now uses a bounded stdio adapter plugin
instead. A real OpenCode process, fake model, staged Python MCP server and fake
Hub completed a repository search through the authenticated pipe. This uses a
test-only process-stop shim and does not establish production isolation.
The control protocol can explicitly accept whole-session cancellation after
authenticating a non-root job member and receiving a client acknowledgement.
It terminates the entire owned Job, not just that member's subtree. The client
returns code 3 for accepted cancellation; this is not a completion receipt.
Tests covered owned descendants and a foreign process. This mode is not wired
to OpenCode's `taskkill` calls or the production launcher.
In one fake-model test OpenCode called `taskkill /pid ... /T /F` on its own
server after the final model response; the observed ancestry was OpenCode
server, OpenCode CLI, then the Node bootstrap. Whole-job cancellation cannot
be substituted for that normal server cleanup without aborting the CLI.
An additional fake-model smoke now routes that observed server stop through
the authenticated LAC1 client and confirms the exact OpenCode process exited.
Its test-only shim does not implement `/T`: this proves neither descendant
termination nor a safe production replacement for OpenCode's `taskkill`.
An attempted real-model smoke against the running Hub was denied before
provider startup by an obsolete requirement for a configured 32-character Hub
API token. Provider and restricted-profile credentials now derive from the
session nonce; the launcher no longer needs a configured Hub API token. That
attempt started no provider and establishes no real-model or GPU result.
An isolated follow-up used a separate CPU-only Ollama instance with the
already installed `qwen2.5-coder:0.5b`, a disposable project and the test-only
single-process stop shim. Real OpenCode returned `OK` through the pipe;
its job cleanup and the Ollama job termination were confirmed. This bypassed
the live Hub provider and did not exercise MCP, coding, goals, or GPU use.
The smoke exited with a temporary-directory cleanup error because its Ollama
log was still open; the exact leftover is
`%LOCALAPPDATA%\Temp\opencode-cpu-smoke-yvw0qxem`. Recursive cleanup was
blocked by the host command policy; the temporary process job was already empty.
The sandbox launcher and full filesystem confinement remain incomplete.
Wheel data includes both plugin directories and the pipe/bootstrap helpers.
Future-profile staging checks those assets before provisioning; this checks
presence only and does not prove the installed launcher can use them.
`opencode_runtime_stage.stage_runtime` copies the existing interpreter, installed
MCP dependencies (including the configured JWT crypto extra), and Hub package
into a caller-owned fresh directory with size limits and per-file hash checks.
It is not yet connected to the production launcher. The AppContainer test has
completed with this runtime, but one combined test run timed out during an
OpenCode session; a later isolated run passed. Reliability remains unverified.
One earlier launch also failed at local transport startup. A controlled test
confirmed that a Windows-excluded TCP port yields `EACCES`; its relationship to
that earlier failure is not proven. Session port selection now asks the OS for
an available ephemeral port instead of sampling the range. The probe closes
before the isolated bind, so a later port collision remains possible and fails
the launch rather than implying that a session started.
`stage_session_bundle` additionally checks the pinned OpenCode executable,
verifies the installed Node.js and staged Python publisher signatures, and
copies the session plugins and bridge helpers. An isolated fake-model test
uses this bundle and the session-generated Python import paths without a test
override; interactive launch and filesystem confinement remain open.
`PrivateStage` creates a fresh staging directory, grants its AppContainer SID
access, and refuses automatic removal when cleanup is unconfirmed or a reparse
point appears. An isolated test denied writing a sibling file and preserved
its ACL. This is a staging check, not a race-free project confinement proof;
it does not change permissions on a user's project.
In a disposable external project, a test-only Windows DACL grant let the
isolated OpenCode process create a file and call MCP through the fake Hub;
the pre-existing project DACLs matched their originals after the test removed
the session SID. A separate test also created and reopened nested files. These
experiments do not provide a production project-ACL lease or prove safety for
concurrent ACL changes, reparse-point races, or arbitrary Git worktrees.
Windows tests found that `SetSecurityInfo` and `SetKernelObjectSecurity` can
change pre-existing inheritance metadata in this scenario. `SetFileSecurity`
preserved the tested fixture's DACL, but a hardlink could still be created
while the file was opened without write/delete sharing. Consequently, a
path-pinned ACL update alone is not sufficient to confine changes to one tree.

The Windows x64 CLI can be provisioned independently with:

```powershell
python tools/setup.py --install-opencode-cli-only
```

This installs the pinned OpenCode 2.2.5 executable into the current user's
`LOCALAPPDATA/Programs/OpenCode-LocalAIHub/2.2.5` directory. The release archive
and executable must match their pinned SHA-256 values. Existing files are never
replaced; an already installed matching binary is reused. `--opencode-dir` can
specify a different directory. A mismatched existing executable or download
failure stops the command with an error.

`python tools/setup.py --install-opencode-sandbox-only` provisions the pinned
Microsoft MXC 1.0.1 Windows x64 executor, verifying the npm package SHA-512 and
executor SHA-256. Existing matching files are reused; other files are not
overwritten. `--opencode-sandbox-dir` selects another destination. Provisioning
does not enable isolation or complete the OpenCode integration.

`python tools/setup.py --inspect-opencode-hardware` inspects detected dedicated
GPU capacity. `--opencode-profile auto|12gb|16gb` selects a capacity tier and
`--opencode-model NAME` adds an explicit candidate. This inspection does not
install or activate a model and never certifies VRAM admission or performance;
it reports unsupported capacity below the 12 GB tier. Context size, backend
compatibility, free memory and model fit require runtime measurements.

To stage components for a GPU that is not installed yet, run
`python tools/setup.py --stage-opencode-profile 16gb`. Add `--skip-model-pull`
to require the candidate model to already exist. This checks the pinned CLI,
the goal plugin and the local Ollama inventory, and downloads the candidate
only when permitted. It does not change the active hardware profile or select
a model. GPU admission, isolation and end-to-end acceptance remain unverified.

The normal Hub generator writes `generated/opencode-mcp.json` using the
OpenCode V2 `mcp.servers` format. Normal setup also merges a Hub-owned native
stdio server into the OpenCode `mcp.servers.local-ai-hub` key and preserves
other servers. The extension plugin leaves MCP transport to OpenCode's native
client in this mode, while retaining its context, post-edit and permission
hooks. It uses Code Mode so the full Hub catalog is not injected into every
prompt. The older isolated plugin-adapter run failed during MCP initialization;
direct JSON-RPC against that server returned its complete catalog (about
498 KB). OpenCode 2.2.5's native client then timed out on that catalog, so the
OpenCode profile now advertises compact action schemas while keeping Hub-side
argument validation authoritative. The profile catalog is about 50 KB. A
native-server run connected and OpenCode logged all seven Hub tools. The real
Qwen 3.5 9B model run did not invoke the permitted status action: it requested
an unavailable `goal_verify` tool and ended with an HTTP 400 malformed-object
error. This proves the native MCP handshake, not a successful model tool call.
The source gateway now normalizes OpenAI-compatible assistant tool-call
`arguments` strings into the object shape required by Ollama's native chat API;
`python -m pytest tests/test_opencode_gateway.py -q` passes 9 tests. This fix is
not installed in the active Hub: process 2444 runs from
`C:\Users\Adam\.local-ai-hub`, and its `/api/chat/completions` route returned
404 during a read-only probe. No real inference was started. A temporary
`OPENCODE_CONFIG` file appeared in `opencode debug config`, but OpenCode 2.2.5
`mcp list --standalone` still reported `No MCP servers configured`; its config
source and MCP runtime behavior were initially unresolved. On 2026-11-25, the
same result reproduced after OpenCode's own `mcp add --global` generated the
canonical `mcp.servers` JSON entry in an isolated profile; moving the CLI
working directory into that profile did not change the immediate result.
`debug config` listed the isolated file and server definition. A persistent
OpenCode 2.2.5 server then connected once its MCP process used the installed Hub
`.venv` and the source checkout's `PYTHONPATH`: server logs reported
`mcp connected` with seven tools, `GET /api/mcp` reported `connected`, and
`opencode mcp list --server <that-loopback-server>` reported connected. The
standalone list command returned before this startup completed. A deliberately
misconfigured system-Python probe also showed `Missing MCP dependency`; the SDK
was available in the user-site and Hub `.venv`, but not in that child's
effective environment. The user's global profile and running Hub were left
untouched.
The fresh 2026-11-25 setup check found a V2 schema mismatch: generated
`mcp.servers.local-ai-hub.timeout` was a scalar, while OpenCode expects a map
of millisecond fields. Setup now emits `{"startup":60000,"catalog":60000}`;
the regression test failed against the old output and passed after the fix. In
the isolated OpenCode 2.2.5 runtime API probe, a raw MCP server body returned
`Missing key config`; wrapping the definition in `{"config":...}` connected
it. Both `GET /api/mcp` and `opencode mcp list --server` then reported
`connected`. The isolated MCP server was disconnected through the runtime API,
its OpenCode process was stopped, and port 43873 was confirmed closed. This
probe did not start model inference; the live Hub route and managed launcher
remain unverified.
Running the same worktree MCP module directly over stdio returned a valid
`initialize` response and seven `tools/list` names. That proves the source
server transport. The isolated persistent OpenCode server now also visibly
reports those seven tools connected; the existing user-managed service (PID
10428, port 28894) still shows only its pre-existing `browser-mcp` because it
was not stopped or reconfigured.
An earlier 2026-11-25 readiness read reported Hub/Ollama online, no active
model and a free external GPU reservation. The installed
`gemma4:12b-128k` model declares `num_ctx=131072`; user-level Ollama settings
show `OLLAMA_KV_CACHE_TYPE=q4_0` and Flash Attention enabled. Those settings
and model metadata do not prove a 128K inference or Q4 cache residency. The
active Hub model config currently selects `qwen3.5:9b-nvfp4` for reasoning, so
Gemma is not yet an active Hub route.
An attempted Hub `hardware_benchmark` for `gemma4:12b-128k` at 32768 context
returned a successful but truncated tool envelope, with no usable timing or
generated output. The follow-up readiness view showed `qwen2.5-coder:3b`
active, so this attempt is not counted as a Gemma run. The exposed benchmark
schema caps context at 32768 and cannot verify the requested 128K admission.
The latest 2026-11-25 runtime snapshot reports Hub inference active on
`qwen2.5-coder:7b-instruct-q4_K_M`, with an internal GPU reservation. Ollama
reports the model at 8192 context; `nvidia-smi` reports 16,303 MiB total and
6,784 MiB free. This is a live snapshot, not proof of the Gemma route. Do not
start a second model until the reservation clears and fresh admission validates
the Gemma context and cache settings.
An earlier isolated configuration check reported the server connected and a direct
`local_ai_repo` `code_index` probe returned the requested repository symbol;
that was not a model-driven coding task.
The manifest defines `local-builder`, `local-planner`, `local-reviewer` and
`local-debugger` using V2 agent fields. The three subagents inherit the session
model and deny the OpenCode `edit` and `shell` permissions. OpenCode 2.2.5
loaded these definitions in an isolated server probe. These permissions are
not proof that every separately configured MCP tool is read-only, or that local
subagent inference is serialized; the manifest is not installed automatically.
The launcher passes a small allowlist of operating-system environment variables
to OpenCode, then adds its scoped Hub credentials and isolated configuration.
Other inherited variables, including arbitrary cloud credentials and custom
development variables, are omitted. The MCP client reads a temporary profile
containing the Hub port and boolean feature settings instead of the owner's
configuration, and cannot auto-start a replacement Hub. This does not restrict files readable by
the same user or network access by launched tools.
The launcher sets `OPENCODE_DISABLE_MODELS_FETCH=1` and
`OPENCODE_DISABLE_AUTOUPDATE=1`. A local endpoint probe with OpenCode 2.2.5
observed two model-catalog requests without the first setting and none with it.
This observation does not establish a general network isolation boundary.
An isolated feasibility probe on Windows build 26300.9818 used the signed
Microsoft MXC 1.0.1 `wxc-exec.exe` (SHA-256
`090f5d1f7bb93104ab08dcd4e8034ef954aeefcdaf6658dde5f7dff4cfc12f3a`).
With direct egress rules plus host-loopback enabled, both a requested localhost
port and an unrelated localhost port were reachable; that policy is unsuitable.
With MXC's loopback-proxy policy, an isolated Python descendant reached only the
configured local proxy port; an unrelated localhost port and `1.1.1.1:443`
were blocked. The package was verified against its npm SHA-512 and the executor's
Microsoft Authenticode signature. This is a connectivity probe, not an OpenCode
sandbox integration or proof against every route. Integration still needs the
restricted local broker wired into the launcher, constrained filesystem grants, process lifecycle and
end-to-end adversarial tests. See [MXC ProcessContainer networking](https://github.com/microsoft/mxc/blob/main/docs/backends/process-container/networking.md).
An experimental fixed-target loopback router now forwards only the restricted
Hub routes and provider chat endpoint. It is not yet used by the launcher. In
another isolated MXC probe, a Python client reached two fake local services via
the router, while direct access to another local port and `1.1.1.1:443` failed;
an absolute-form external proxy request was rejected. This does not establish
OpenCode sandbox, endpoint identity, or production local-only acceptance.
The router permits completion checks but rejects verification receipt mutations
and `project_command`: the current Hub broker executes that command on the host,
outside the sandbox. A sandboxed verification producer and authentic receipts
are still required before `goal_verify` can work through this isolation path.
The experimental MXC policy builder now emits a bounded ProcessContainer policy,
requires the pinned executor, limits access to an explicit loopback proxy and
chosen directories, and deletes its temporary policy file after a normal exit
or handled error. On Windows, the policy uses a delete-on-close file held open
through execution; a subprocess termination test confirmed its removal. A real
MXC socket probe passed using that builder. It is not wired to the launcher;
path grants, secrets, receipt production and whole-tree cleanup require further
work before production use.
An isolated OpenCode 2.2.5 `run --standalone` probe with a fake backend and the
strict proxy policy failed with `Transport: EACCES`: its local client could not
connect to its private server. A separate sandboxed `opencode serve` probe
announced a listener, but the host could not connect to it under that policy.
This prevents claiming a working isolated OpenCode session. MXC's documented
[intra-container loopback issue](https://github.com/microsoft/mxc/issues/1261)
is consistent with the observed failure; its relationship to this exact
OpenCode failure has not been independently proven. Do not loosen host loopback
to all local services to bypass this gate.
In a separate temporary ProcessContainer experiment, a Node process exchanged
five test bytes with a host named pipe while host localhost and internet TCP
were blocked. The pipe granted access to all AppContainers and was only a
feasibility probe with UI access enabled: production IPC would need per-container identity, bounded
framing, authentication and lifecycle controls. A loopback listener and client
in that same container still failed with `EACCES`, including with an explicit
127.0.0.1 egress rule and host loopback denied. Thus this IPC probe does not
resolve OpenCode's internal client/server transport.
Earlier, on Windows build 26300.9818, a separate raw AppContainer probe with no network
capabilities allowed a Node client to connect to its own local listener while
blocking a host listener and `1.1.1.1:443`. A host named pipe restricted to the
test container's SID received five test bytes; another container SID received
`EPERM`. These probes granted read/execute ACLs only on temporary test files
and removed their temporary AppContainer profiles. They did not establish
filesystem confinement to a real checkout or authenticate ordinary same-user
pipe clients. A further `Experimental_CreateProcessInSandbox` probe with explicit
temporary-directory grants blocked the internal connection, so that API is
not yet a drop-in replacement for the raw AppContainer proof.
An experimental pipe-identity helper checks the token impersonated from an
already-read pipe message and compares its AppContainer SID before dispatch.
In isolated probes it matched the intended AppContainer and rejected an
ordinary process under the same Windows account; the latter could open the
pipe because its owner had access. The experimental relay checks identity on
each message; same-user token theft and complete IPC lifecycle security remain
outside the evidence gathered here.
An experimental relay core checks identity on every nonempty read, requires a
32-byte per-session handshake before connecting, and bounds data and runtime.
Focused tests connected it to the fixed-target HTTP router and checked that
unauthorized input is not forwarded. An experimental single-instance Windows
pipe listener now uses a per-container SID ACL and authenticates each read.
Responses are length-framed and require an authenticated final acknowledgement
before disconnect. A raw AppContainer client reached a fake local HTTP service
through this path, received its full response, and could not connect directly
to a host listener or internet endpoint. A bounded client queue and host relay
service handle sequentially forwarded requests while keeping the pipe name
exclusively owned. Three concurrent requests from a raw AppContainer reached a
fake service, and the relay shut down. These components are not wired into the
launcher; production lifecycle and security acceptance remain open.
In a separate raw AppContainer, OpenCode 2.2.5 reached a fake model hosted by a
same-container Node process, printed the response, and emitted a `step_finish`
event with reason `stop`. The enclosing process did not exit within 20 seconds
and was terminated by the probe. Restricting `HOME`, `APPDATA` and related
paths to the test directory removed watcher permission errors but did not fix
termination. This is a single fake-model turn, not completed session lifecycle,
Hub/MCP integration, a GPU run, or production sandbox acceptance.
A matching unsandboxed control exited successfully; redirecting the sandbox's
home paths and stdin to the test directory and `NUL` did not resolve its hang.
Another fake-model turn requested the real OpenCode `shell` tool. In the raw
AppContainer, PowerShell executed `echo SANDBOX_TOOL_OK`, and the tool returned
exit code zero before the model emitted a final step. The outer session still
did not exit within 20 seconds. Separately, a Node parent blocked inside
`spawn()` when starting OpenCode with piped stdio in this AppContainer; an
unsandboxed control started and stopped the same server normally. This does
not prove that Node's stall causes OpenCode's termination problem.
Another raw AppContainer probe routed OpenCode's fake-model requests through
the authenticated pipe and fixed-target router. OpenCode produced the expected
text and `step_finish`, but did not exit: its child tree contained `taskkill`
commands waiting during cleanup. A test-only temporary `taskkill.cmd` used
PowerShell to stop the requested server process; the same probe then exited
with code 0, and the host terminated its kill-on-close job afterward. This is
evidence for a cleanup bottleneck, not a production-safe replacement,
tree-termination proof, real-model run, filesystem confinement proof, or
Hub/MCP integration.
The experimental `SandboxSession` composes a temporary AppContainer profile,
fixed-target router, separately authenticated relay and process-control pipes,
and an owned Windows job. A randomized container-local port and per-session
secrets are passed through the child environment; the bridge secret is removed
before OpenCode and its shell tool start. The integration test runs the pinned
OpenCode executable with a fake model, invokes its shell tool and checks the
tool result, using a test-only `taskkill` workaround. Separate Windows tests
exercise host file and loopback denial, excluded handle inheritance, service
failure and interruption cleanup. The process-control pipe stops only one
identified job member; it does not implement `taskkill /T`. The composed session
does not grant access to an existing project, provide a complete interactive
launcher, prove local-model or GPU behavior, or establish production isolation.
The Windows test also creates a junction from the sandbox directory to an
independent temporary directory. Reads fail when that target denies the
container SID, but succeed after the same SID receives read permission on the
target. AppContainer ACL checks therefore do not alone confine access to a
particular project path. A one-time scan for existing junctions would not cover
junctions created during a session; the eventual workspace mechanism must
address accessible external targets and concurrent path changes explicitly.
An additional temporary probe used a zero-capability less-privileged
AppContainer with the Windows all-application-packages opt-out. On this
machine, Node failed during `WSAStartup` with error 10107 before opening its
container-local bridge; the profile and relay were then closed. This rules out
claiming that configuration as a working replacement on this machine, not LPAC
on every Windows installation. No broader network capability or system ACL
change was applied to force the probe to work.
The generator can also build a per-launch V2 configuration with the Hub
provider, `local-builder`, MCP and the `/local-ai-goal` plugin. Its provider policy
denies other model providers and it references credentials through environment
variables. An isolated OpenCode 2.2.5 run used this config with a fake backend;
`/local-ai-goal` appeared after asynchronous plugin initialization. Setup does not yet
install or launch this configuration. Provider policy alone does not prohibit
network access through arbitrary tools or prove complete local-only isolation.
The local profile rejects model names ending in `:cloud` or `-cloud` before
download or GPU reservation. The provider accepts Ollama 0.34.0 only and adds
`:local` to every upstream model request; that release's source rejects remote
aliases under this suffix. A fake backend verifies forwarding. An isolated real
Ollama 0.34.0 rejected a renamed remote alias with `:local` on the same checked
connection, while an unsuffixed control reached a loopback-only fake remote. No GPU inference or external cloud
was used. On Windows the inference connection must match the PID and creation
identity in the Hub-supervised Ollama owner record; an absent, invalid, or
unmanaged owner fails closed before HTTP traffic. This is ownership consistency,
not cryptographic authentication: same-user modification of the owner record
and cloud access through other tools remain outside this check.

`python tools/opencode_local.py --model MODEL --project PATH` is an experimental
Windows launcher. The same launcher is available through
`python tools/hubctl.py opencode --opencode-model MODEL --root PATH`; `--config`
can select a Hub configuration. It requires a running updated Hub, the pinned
verified OpenCode executable, and an explicit model. It starts a dedicated provider session and requests shutdown of
that same session on exit. Before starting, it checks the configured loopback
Ollama inventory and refuses a missing model without downloading it. This check
uses the launcher's configuration; it does not prove that a running Hub has
reloaded that same configuration or that the model fits in GPU memory. At
inference admission, the provider checks its own Ollama inventory and refuses
the request if a different model is already resident. It repeats the
version and resident-model checks on the same TCP connection used for each
inference request; a closed connection is not replaced. These checks are snapshots:
unrelated Ollama clients are not fenced and can race the check. Its managed OpenCode data lives under the configured
Hub state directory; existing user configuration is not overwritten. It disables
project OpenCode configuration to prevent endpoint or plugin overrides and tells
the agent to read project `AGENTS.md` instructions. Normal setup prepares its
components only when requested; it does not run the launcher. The launcher does
not sandbox shell network access or establish VRAM
admission. An isolated end-to-end test used OpenCode with a fake backend only.
In this checkout, `src/local_ai_hub/opencode_launcher.py` is absent even though
older launcher notes below describe a prior candidate. `tools/opencode_local.py`
therefore fails closed with exit code 2 and names the missing production
sandbox, GPU admission and process cleanup gates; it does not launch OpenCode.
Focused Windows verification on 2026-11-08 ran
`python -m pytest -q tests/test_opencode_inference_session.py tests/test_opencode_launcher_integration.py tests/test_opencode_container_integration.py tests/test_opencode_mcp_container_integration.py tests/test_opencode_project_verification.py`;
20 tests passed. This covers the pinned CLI, provider cleanup, and authenticated
sandbox MCP bridge with a fake backend. It does not verify model-driven edits or
complete local-only isolation.
`python tools/setup.py --prepare-opencode-model MODEL` checks the running
loopback Ollama inventory, downloads that one model only when absent, and checks
the inventory again. `--skip-model-pull` makes this a presence check;
`--opencode-ollama-url` selects another explicit loopback HTTP origin. A timeout
means the download outcome is unknown and requires inspection before retrying.
Installation does not establish model fit, inference, or GPU admission.
Normal Windows setup also accepts `--with-opencode`, or `-WithOpenCode` through
`install.ps1`, with optional `--opencode-profile`, `--opencode-model`, and
`--opencode-dir` (PowerShell: `-OpenCodeProfile`, `-OpenCodeModel`, and
`-OpenCodeDir`). It checks 12 GB capacity before normal installation, installs
the pinned executable, and prepares one provisional model candidate without
pulling unrelated Hub models. `--skip-model-pull` / `-SkipModelPull` requires
the candidate to be present. The command returns an incomplete status until
runtime, local-only, goal and GPU acceptance are established; it does not
select a benchmark-verified default model. Normal installation may restart the
managed Hub and Ollama, so do not run it while they are in use.
`hubctl doctor` reports component hints for the default executable location,
detected GPU profile, goal plugin and known candidate inventory. This is not a
GPU or local-only acceptance test; a custom executable location is not checked.
The `opencode-local` MCP process hides `local_ai_task` and `local_ai_work` and
rejects direct calls to those names; isolated stdio tests verify that other
client profiles retain them. The HTTP handler also rejects unclassified routes
and actions for this profile. Synchronous Ollama and llama.cpp generation,
scheduler submissions, enqueue, prewarm and background session startup honor a
request-scoped deny. The background worker also checks before submitting work
to its threads. Text search, caller lookup, task creation and memory record/find
have focused HTTP tests. RAG search uses the existing lexical index without
embedding or reranking for this profile; it does not perform semantic retrieval.
The allowlist is incomplete and other RAG operations remain rejected.
Stale CodeIndex results do not enqueue preprocessing for `opencode-local`;
their cache entries are separated so unrestricted clients can still notify the
preprocessor. Repository reads in that profile also do not change the priority
of registered preprocessing projects. Existing independent workers are unaffected.

The experimental launcher gives its child a domain-separated restricted Hub
credential instead of forwarding the configured master token. The server forces
that credential into `opencode-local` regardless of the agent header and denies
provider lifecycle calls. The credential is bound to one running provider nonce
and is rejected after stop or replacement. Tests cover HTTP denial, expiration
and isolated launch. Manual
clients using the master token may still supply their own agent label. This is
not a complete local-only security boundary: processes running as the same user
may read the Hub configuration, request context does not automatically cross
arbitrary threads, and independently scheduled background workers are not covered.
Do not enable this experimental profile as a guarantee of GPU exclusivity or
cloud isolation. Existing running Hub processes must be restarted separately
before they use these server changes.

The experimental OpenCode bridge uses a persistent GPU reservation shared by
cooperating schedulers with the same configured state directory. Their model
preparation, dispatch, idle unload, background GPU sessions and direct Ollama
embedding requests use the same admission file when a state directory is
configured. CUDA SentenceTransformers embedding loads and synchronous encoding
also hold it; a CUDA model may remain resident after the file is released. An
incomplete embedding response retains the fence. Focused tests
cover competing scheduler instances, a separate
process, simulated process exit, failed background termination and unknown job
outcomes. Unknown outcomes retain the fence; verified recovery after a crash is
not yet implemented. Do not manually clear the state while inference could
still run. This does not fence independent Ollama clients or arbitrary backend
calls, prove physical VRAM reclamation, or establish GPU exclusivity.
An experimental session wrapper holds that reservation across requests, binds
one model, and relays OpenAI-compatible SSE only after serial admission. Its
bounded parser requires a complete `[DONE]` event and upstream EOF; incomplete
or disconnected streams retain the fence. Tests use a loopback fake backend.
An experimental loopback-only, bearer-authenticated HTTP bridge exposes the
streaming chat endpoint to a single model and forwards only to a loopback
backend. Fake-server tests cover authentication, model selection, concurrency,
truncation and backend failure. An isolated OpenCode 2.2.5 process successfully
used the bridge with a fake model backend, and the reservation was then released.
The Hub owns its lifecycle through experimental start, status and stop
endpoints. Configured API-token protection remains active; loopback operation
does not require a configured Hub API token. Only a nonce is returned, and
provider/profile credentials derive from that session nonce. GPU admission is
lazy and occurs when inference begins. Stop is asynchronous and retains the
fence on uncertainty.
Setup does not start or configure it; no actual Ollama or GPU test has run.
Gaming mode blocks new starts. A request to enter gaming or maintenance starts
provider shutdown and rejects the mode change until shutdown is confirmed.
Recovery and GPU exclusivity remain unverified.

The current HTTP handler skips adaptive context warmup after creating a task
with the `opencode-local` agent identity; other identities retain that warmup.
This closes one possible implicit model path, not all internal inference paths
or independent background workers. Existing running Hub processes must be
restarted separately before they use source changes.

This command installs only the executable. It does not modify PATH or configure
Ollama, OpenCode providers, MCP, local-only enforcement, GPU scheduling, goals,
or cloud delegation. The full integration is not yet implemented or verified;
do not treat this command as a completed local coding environment.

The Agent OS HTTP task-completion request may include `expected_criteria`: a
nonempty ordered list of distinct, canonical criterion strings. When supplied,
it must exactly match the persisted task contract before the existing receipt,
ownership, revision and mutation checks can complete the task. Criteria-bound
completion cannot adopt a task; its existing owner must perform it. This provides a
building block for a goal controller.
An optional `expected_binding` object containing exactly `goal` and `session_id`
requires `expected_criteria` and binds completion to those stored fields. The
completion content snapshot fences task changes through the final transition;
this does not replace persisted receipts or project-root and owner checks.

An experimental OpenCode V2 server plugin is in `tools/opencode_goal`. Its
controller and HTTP transport have focused tests. Setup copies the plugin with
the managed tools payload. The managed plugin route now registers both the Hub
MCP plugin and this goal plugin, passing the configured Hub port only when the
Hub bind is exactly `127.0.0.1`; it preserves unrelated plugins and is
idempotent. Focused setup tests cover that merge and reject a non-loopback bind.
This source change has not yet been applied to the live OpenCode profile. A
private OpenCode 2.2.5 server loaded its source and
registered `/local-ai-goal`. A separate isolated probe created a real session and persisted
and recovered a paused controller state using OpenCode's plugin storage; its
prompt was stubbed, so a complete real-agent workflow remains unverified.
On 2026-11-25, the current setup helper generated an isolated profile from a
preserved unrelated plugin entry. OpenCode 2.2.5 reported both
`local-ai-hub.mcp` and `local-ai-hub.goal` active and exposed the `goal` command;
the session command API executed `goal status` and returned the expected
`NO_GOAL`. This verifies plugin installation and command dispatch only. It did
not invoke a model, create an Agent OS task, prove model-visible Hub tools, or
modify the live user profile.
On 2026-11-25, this checkout added a strict OpenAI chat-completions gateway at
`/api/chat/completions`. It accepts only exact model names present in both the
Hub's foreground/background model config and Ollama inventory, translates text
and tools to Ollama format, and calls the Hub affinity proxy so model policy and
the scheduler remain in path. SSE clients receive OpenAI-shaped chunks after
the queued inference finishes; this is buffered compatibility streaming, not
token streaming. Unknown fields and cloud/unconfigured models fail closed.
Focused tests verify request translation, local-only admission, Hub dispatch,
completion conversion and SSE framing. Installer sync now merges an OpenCode V2 custom provider for
configured foreground models, adds `X-LocalAI-Agent: opencode`, and disables
OpenCode's direct Ollama provider discovery. It selects the Hub model by
default only when no model is already selected; existing user defaults remain
unchanged. Provider models advertise the configured role's
`model_execution.*.max_context_tokens` ceiling (16K when that policy is absent
or invalid) and a 2K output cap. This catalog ceiling is not a runtime memory
grant: Hub model policy and scheduler still select a lower context when live
VRAM telemetry or capacity cannot support the requested prompt.
An isolated OpenCode 2.2.5 model-list check showed the Hub model and zero direct
Ollama models. The live user profile was not changed.

An isolated OpenCode 2.2.5 `run` returned the exact prompt token through this
gateway and real `qwen3.5:9b-nvfp4`. The temporary Hub used a separate state DB
and the live Hub's authoritative GPU capacity ledger. Scheduler recorded 3
completed inference jobs, left the model on GPU at 16K context, and released
the capacity lease (`reservation=null`, `leases=[]`). An earlier run with no
shared ledger was correctly rejected as `gpu_capacity_unknown`; an
unbounded-context provider request was also admission-rejected. The installed
Hub at `127.0.0.1:11435` still runs the older package and returned 404 for the
new route. This proves isolated source-to-model routing and fencing, not live
profile installation or the complete sandboxed launcher. Do not bypass the
admission guard.
Candidate Hub instances can now keep separate `server.state_dir` data while
setting `scheduler.external_gpu_reservation_path` to the existing local Hub
`external-gpu-reservation` fence. The setting is empty by default and rejects
relative, nonlocal, symlink or junction paths. A Windows `spawn` test confirms
that a separate scheduler process reads the primary process's reservation and
capacity lease. This verifies shared ledger visibility, not a new live model
run or cross-process inference receipt.
Another isolated run invoked the goal command through OpenCode's session command
API, created a real Agent OS task and sent its continuation to a fake model.
The fake model claimed completion while an actual pytest test in that project
failed; no verification receipt was recorded and the task remained incomplete.
The persisted plugin state also was not `DONE`; in the observed run the private
server exited with zero settled goal turns, so this does not prove that the
goal controller processed the failure. A separate isolated server kept alive
until a goal turn settled queried Agent OS verification, stored `FAILED` after
the configured two-turn limit, and left its Agent OS task incomplete. Both goal
turns were observed. OpenCode also made an additional request to name the
session through the same fake provider. Both runs used a fake model and no
failed receipt.
The broker records verification
receipts only for successful commands, so no failed receipt is claimed here.
In a positive isolated test, the broker ran a passing pytest command for the
goal's exact task and owner, persisted its authentic receipt, and OpenCode
stored `DONE` after Agent OS completed the task. The model was simulated.
An isolated fake-model test also paused a goal, stopped and restarted the
OpenCode server, and resumed the same persisted task to its turn limit. This
does not establish recovery from an unknown request outcome or concurrent
process safety.
`opencode run '/local-ai-goal ...'` sends ordinary prompt text in the
tested version; use the registered command in the TUI or the session command
API instead. This does not establish actual local-model or GPU behavior.
An existing task must match the goal, ordered criteria, owner, project root and
session before prompting; its binding is checked again before completion.
An unverified binding blocks continuation and can be rechecked on resume.
With explicit acceptance criteria, the controller can create a task or bind an
existing task ID. A real HTTP test confirmed creation with the expected owner,
session and criteria. After unconfirmed task creation, `/local-ai-goal resume` checks
the existing task's exact binding before continuing; it does not repeat the
creation. Missing or mismatched task evidence leaves the goal blocked. An
isolated real Hub HTTP test simulated losing the creation response after a
confirmed commit and recovered from a separate controller process. The
controller also blocks known active goals when its event stream closes and
refuses new or resumed goals in that plugin instance. The interrupted outcome
is unknown and needs operator inspection; automatic recovery is not implemented.
Before submitting a continuation, the controller records an unknown prompt
admission, explicit message ID and delivery mode in its durable storage, and
clears them only after the returned ID, session, type and text all match. On
`/local-ai-goal resume`, a blocked admission can be reconciled to `PAUSED` only when the
task binding matches, the current context contains the exact prompt followed by
exactly one successful idle with no intervening user prompt, and the session reports a
successful idle. A second `/local-ai-goal resume` is needed to continue. Missing,
compacted or ambiguous history stays blocked; recovery does not send a prompt
or establish goal completion. Focused tests cover pause races and a real
OpenCode 2.2.5 history with a fake model; task binding in that history test was
stubbed. Cross-process controller exclusion and an actual model remain unverified.
An isolated OpenCode server with a fake provider also accepted a repeated
prompt ID without a second main model request. A separate file-backed process
exit test remains blocked when matching recovery history is unavailable.
The goal command now exposes `/local-ai-goal cancel`. It calls OpenCode's session
interrupt API, pauses only after a confirmed interruption, and records
`BLOCKED` with unknown outcome when interruption is not confirmed. Two focused
controller tests cover confirmed and unconfirmed responses. An isolated
OpenCode 2.2.5 server created a session and its interrupt endpoint returned the
documented `interrupted=false` for an idle session. Cancellation of an actively
running model turn remains unverified.
The controller also persists an unknown task-completion intent before sending
the Agent OS mutation. It clears the intent only after a matching completed
task is confirmed. On resume, a recorded completion event can be reconciled
without another mutation when the exact completed task binding and fresh
verification both match. Stale, unavailable or mismatched evidence remains
blocked. A simulated process-exit test uses file-backed test storage; a separate
isolated integration test reconciled a completed task against a real Hub and
authentic test receipt. Cross-process goal ownership remains unimplemented.
The experimental HTTP verification action `project_command` accepts a project
root, task ID, session ID and configured command alias. It requires an active
restricted provider credential and a 32-hex `X-LocalAI-Request-ID`; the durable
journal rejects or replays duplicates rather than running them twice. The task
binding and project rules must require the alias, and the broker must classify
its exact configured command as allowed replay-safe validation. The broker runs
it without cache and owns any receipt. Session-bound project commands and
receipt mutations also require the current task-scoped fencing token returned
by `claim`; missing or stale tokens fail closed. A real Hub and isolated pytest project
test covered successful and failing commands, replay, conflicting IDs, missing
journal and wrong session. The plugin exposes `goal_verify` as a direct model
tool with a single configured alias; it checks shell permission and the current
goal binding and persists the request ID before dispatch. Unknown or cancelled
operations remain pending and are not retried automatically. An isolated real
OpenCode 2.2.5 run with a fake model invoked this tool, ran a real project test,
and completed the task using the Hub's persisted receipt. This does not prove
cross-process exclusion or local-model behavior.
An isolated OpenCode 2.2.5 run with a fake model confirmed that
`session.wait` returned after that test session became idle and `session.get`
reported success. This alone does not prove exclusive ownership or reconcile an
uncertain task mutation; prompt recovery additionally requires the evidence
described above.
This safety behavior has focused tests, not a real-agent recovery test. The
plugin does not infer stagnation from `session.context()`, which need not contain
the current transcript. It can flag three unchanged ordered OpenCode step
snapshots paired with an unchanged Agent OS checkpoint as possible stagnation.
Missing or unordered evidence breaks the streak; snapshots do not capture every
kind of progress. The continuation limit also applies. An isolated OpenCode
2.2.5 run with a fake model produced ordered snapshot events that were replayed
through the controller. A real-model workflow has not yet verified this
detection. Controllers sharing one loaded plugin module serialize goal operations
for the same session. Separate module instances or processes are not fenced.
The controller is not a completed integration: cross-process concurrency,
model-driven goal execution, local-only enforcement and GPU coordination
remain unverified or unfinished.

Fresh runtime evidence on 2026-11-25: installed `gemma4:12b-128k` metadata
reports Gemma 4 11.9B, `Q4_K_M`, model context 262144 and configured `num_ctx`
131072. Hub's verifiable Ollama profile reports Flash Attention enabled and
`kv_cache_type=q4_0`. Gemma is not in the active Hub model roles; those remain
Qwen 2.5 Coder 3B/7B and Qwen 3.5 9B, so the current OpenCode gateway will not
advertise or accept Gemma as a configured route.

With the GPU reservation endpoint reporting `free`, scheduler `active_model`
null and `ollama ps` empty, a real Hub benchmark ran this Gemma model at 32768
context. It returned two tokens at 31.35 tokens/s (7.71 s time to first token),
reported `context_qualified=true`, `loaded_model_context_tokens=32768`, and a
device-wide sampled peak of 13,075,742,720 bytes. Afterward the reservation
returned to `free`; Gemma remained resident at 32768 context. This short
smoke-test rate is not a representative throughput benchmark. It was a direct
Hub benchmark, not an OpenCode request. The benchmark MCP action caps context at
32768, so 128k effective inference and actual KV quantization during Gemma
inference remain unverified. The installed user OpenCode profile remains
unchanged; the live Hub service previously returned 404 for the candidate chat
gateway route.

Source work in the OpenCode integration worktree now adds a dedicated optional
`models.opencode` route with its own scheduler policy. It is empty by default,
so it neither changes the active Qwen role assignments nor pulls a model. When
configured, OpenCode setup places that model first in its Hub provider catalog;
the chat gateway accepts only installed models from configured roles and sends
them through the Hub proxy policy. The provider catalog now follows that model
role's configured maximum context (bounded to 128K); the OpenCode execution tier
still defaults to 16K and falls back to 16K when VRAM telemetry is unknown.
The current source default remains 32K maximum. A 128K catalog ceiling requires
an explicit `max_context_tokens = 131072` policy, and actual inference still
requires runtime memory admission. These are source and focused-test results
only: this worktree has not
been installed into the running Hub, Gemma is not yet configured for the live
OpenCode route, and no OpenCode request has exercised Gemma. 128K inference
remains unqualified.

An isolated candidate supervisor was started with its own temporary state,
Ollama management disabled, and the shared external GPU ledger. Its identity
matched that state directory; `/health` returned 200 for Hub 8.1.0. Fresh
candidate telemetry saw the RTX 5070 Ti at about 9.1 GiB free and reported
`dynamic_context_tokens=32768`. Read-only Ollama inventory showed
`gemma4:12b-128k` as an 8.02 GB `Q4_K_M` model with 262144 metadata context,
but `/api/ps` showed no loaded models. No inference was started: the candidate
had no Gemma route or admission receipt, and the live dynamic limit did not
qualify 128K.

OpenCode 2.2.5 read the isolated V2 `mcp.servers.local-ai-hub` config in
`debug config`, but `mcp list --standalone` still returned `No MCP servers
configured`. The same result followed `mcp add --global` in an isolated XDG
profile. An authenticated OpenCode 2.2.5 server API read did return
`local-ai-hub: connected`, and its log showed the configured stdio
`local_ai_hub.mcp_server` process starting. This verifies transport handshake,
but the API did not expose its tools here and no tool was invoked through an
OpenCode coding session. The user's global OpenCode profile was not changed.
The candidate's exact supervisor and Hub PIDs were confirmed dead and its port
closed after stop. `service.py stop` nevertheless returned
`schtasks_stop_failed` because no `LocalAIHubSupervisor` task was registered;
shutdown was confirmed from owner identities and process/listener checks. The
temporary OpenCode API server also exited on Ctrl+C and its loopback listener
closed.

The broader focused run reported 178 passed and one failure in
`test_capacity_deferred_model_does_not_block_admitted_active_model_job`.
That unchanged test sets an active model name without a measured or configured
VRAM estimate while a shared capacity lease exists; the scheduler correctly
leaves admission unknown under that evidence. Neither the test nor that
admission branch is changed by the shared-ledger path work. Treat the test
expectation as an unresolved fixture/contract issue, not a passed check.

Follow-up on 2026-11-25 exercised the configured Gemma route with an actual
OpenCode 2.2.5 client session. The candidate MCP and plugin environment both
initially pointed `LOCAL_AI_CONFIG` at the worktree's nonexistent root config;
the isolated candidate's config lives under `%TEMP%`, so I corrected those two
candidate-only entries. OpenCode `debug config` read the V2 `mcp.servers`
entry, but `mcp list --standalone` continued to say no servers were configured.
An isolated OpenCode server on loopback, using the candidate profile, then
reported `local-ai-hub: connected` in both `GET /api/mcp` and
`opencode mcp list --server`; it spawned the configured MCP process. This
verifies a real OpenCode transport connection, while the standalone CLI
discrepancy remains unexplained.

The Gemma session did not complete the requested Hub repository lookup. The
first run used generic `execute`/`opencode.list_mcp_resources` and the
Superpowers skill, without a Hub repository call. A second run against the
connected server attempted Code Mode with the wrong namespace
`tools.local_ai_hub.local_ai_rag`; OpenCode returned an unknown-tool error and
suggested the registered namespace `tools["local-ai-hub"]`. The model then
repeated skill calls instead of invoking `local_ai_repo`, so I interrupted it.
No files were edited by either session. This is a failed real-model tool-use
acceptance, not a successful repository action.

During the Gemma attempt, the candidate reported Q4 KV (`q4_0`) and its live
dynamic context ceiling fell from 32K to 16K; a later fresh sample showed high
pressure and about 2.0 GiB free. Ollama reported `gemma4:12b-128k` resident
with runtime `context_length=16384`. This confirms that 128K is not admitted
on this machine under the observed state. Afterward, the candidate Hub was
stopped and its port had no listener; `service.py stop` still returned
`schtasks_stop_failed` despite `hub_stopped=true`, `supervisor_stopped=true`,
and no remaining candidate process. The model remains resident in the shared
Ollama service. No production OpenCode profile or live Hub config was changed.

The failed Code Mode call exposed a context-hook gap: it only added Hub guidance
when individual `local_ai_*` tools were present, although OpenCode presents a
Code Mode MCP server through `execute`. I added a bounded Code Mode-specific
instruction with the exact `tools["local-ai-hub"].local_ai_repo(...)` form and
a focused regression test. The test failed before the change and passed after
it (`node --test plugins/opencode/local-ai-hub/index.test.js`: 7/7). A later
Gemma run still returned `Unknown tool 'local-ai-hub.local_ai_repo'` while the
server API reported the MCP server connected; the CLI had reported no servers
immediately before that run. This suggests a catalog/readiness timing issue,
but does not prove its root cause. The Code Mode guidance change has not yet
passed a real tool-call acceptance, and the existing full catalog/tool-use
blocker remains open.

A further isolated run set only the candidate MCP server to `codemode=false`
and waited until both `/api/mcp` and `opencode mcp list --server` reported
`connected` before starting the session. Gemma returned `Ready for task. State
objective.` without calling any tool. The candidate's post-run sample was
fresh but `pressure=high`, `dynamic_context_tokens=16384`, about 1.9 GiB free,
and Ollama still showed the Gemma model at runtime context 16384. The candidate
OpenCode server and Hub were then stopped; both ports were closed and no
candidate-owned processes remained. `service.py stop` again reported the
missing scheduled task while confirming the supervisor had stopped. Therefore
the live client handshake is verified, but neither Code Mode nor direct MCP
tool execution succeeded with this real model. No source install or user
profile change was made.

### Isolated Code Mode probe — 2026-11-25

The next isolated OpenCode 2.2.5 server again reported `local-ai-hub: connected`.
A Gemma 4 12B Q4 session (`local-ai-hub/gemma4:12b-128k`) completed with one
Code Mode `execute` call. The recorded output contains successful Hub lexical
repository results (`request_id=req_e988cc7121ac`, 21 results, including
`README.md`, `defaults.toml`, and `docs/CODE_INDEX.md`). This is the first
observed real-model Code Mode response containing a Hub repository result.
The requested follow-up for `_external_gpu_reservation_path` is not confirmed:
the recorded search output is broad and does not establish that exact symbol
lookup or a coding task. Session usage shows 37,751 aggregate input tokens and
1,857 output tokens; that aggregate does not establish the effective runtime
context limit or 128K admission.

Focused checks passed: `python -m pytest tests/test_opencode_gateway.py
tests/test_opencode_local_launcher.py -q` (11 passed),
`node --test plugins/opencode/local-ai-hub/index.test.js` (7 passed), and
`git diff --check`. The candidate OpenCode process was stopped and ports 58247
and 58248 closed. Candidate service stop returned `schtasks_stop_failed`, with
`hub_stopped=true`, `supervisor_stopped=true`, and `managed_ollama_stopped=true`.
The shared Ollama endpoint remains online on 127.0.0.1:11434; `ollama ps` is
empty and Hub telemetry reports nominal pressure with GPU admission available.
The candidate configuration and user OpenCode profile were not installed or
changed. MCP/tool-call visibility, exact symbol lookup, task lifecycle and
receipts, 128K/Q4 cache admission, atomic GPU fencing, production sandbox, and
managed install remain unverified.

The OpenCode context hook now states that Code Mode catalog discovery uses
top-level `search(...)`, never `tools.search(...)`, and calls the Hub namespace
directly after discovery. Its regression test failed before this wording change
and passes after it. The updated hook has not yet been revalidated in a live
Gemma session.

### Second isolated Code Mode run — 2026-11-25

With a known test-only OpenCode password, `GET /api/mcp` reported
`local-ai-hub: connected`. Gemma's Code Mode `execute` metadata recorded both
catalog search and a `local-ai-hub.local_ai_repo` call for
`_external_gpu_reservation_path` as completed. The generated code read
`hubResult.request_id` and `hubResult.evidence`, then returned `No result
found`; it did not extract the MCP `structuredContent.results` response or
prove the returned path. The session then repeated `using-superpowers` skill
calls until interrupted. OpenCode recorded `idle_outcome=failed`, with
2,962,930 aggregate input tokens and 132,301 output tokens. No files were
edited by the model.

The Code Mode guidance now documents `result.structuredContent ?? result`,
`request_id`, and `results[0].path`, and forbids stringifying the full result.
Its Node regression test passes 7/7; this exact guidance still needs a live
model check. OpenCode and candidate Hub ports 58247/58248 are closed. Ollama
remains online and Gemma remains resident at context 16384; Hub telemetry is
`pressure=high`, `context_budget_factor=0.5`, with GPU reservation state `free`.
Do not run another model probe until pressure recovers and the repeated-skill
loop has a bounded mitigation. No user OpenCode configuration was changed.

The setup helper now prepares a native `local-ai-hub` primary agent with
`steps: 8`, exact Code Mode response-envelope guidance, and Hub task/receipt
instructions. It preserves unrelated agents and any explicit `default_agent`;
when no default is selected, setup chooses this managed agent. OpenCode removes
tools on the final configured step, bounding repeated tool/skill loops. Per-agent
rules ask before edits, shell commands, access outside the workspace, and web
tools; Hub MCP calls stay available. Focused setup, ownership and uninstall
checks pass (`47 passed, 1 skipped`); OpenCode plugin Node tests pass (`7/7`).
The skip is a Windows symlink privilege limitation in an existing uninstall
test. `git diff --check` is clean apart from the existing plan JSON line-ending
warning.

An isolated profile generated through this setup helper was parsed by
OpenCode 2.2.5 `debug config --standalone`: it selected
`local-ai-hub/gemma4:12b-128k`, loaded the `local-ai-hub` agent with eight steps
and the five `ask` rules, and accepted the native Code Mode MCP server. The
candidate Hub config used its own state directory, port 58247, and an explicit
Gemma OpenCode role with a 32K context ceiling. No candidate Hub or model
inference was started. A fresh readiness snapshot found nominal VRAM pressure
but `gpu_admission_state=background_lease` and an internal GPU reservation, so
the live run was withheld. The user's global OpenCode config was restored
byte-for-byte from its latest pre-existing Local AI Hub backup after the
isolated-profile probe; it remains separate from this candidate. `ollama show`
reports Gemma Q4_K_M and `num_ctx=131072`; actual 128K/Q4 KV residency remains
unverified.

First-install setup can now append the Hub plugin to an existing user `plugins`
list only after saving that key's exact preimage in the install ownership
rollback store. Uninstall restores the list and removes only Hub-created model,
provider, MCP and agent entries; empty containers created by setup are removed.
An unchanged OpenCode config file created by setup is removed on uninstall.
If a user edits an owned key/file afterward, cleanup preserves it. Focused tests
cover merge, unrelated-setting preservation, exact restoration, and new-file
removal.

### Continuation checkpoint — 2026-11-25

Latest successful Hub readiness reported `qwen2.5-coder:7b-instruct-q4_K_M`
active with `gpu_admission_state=inference_active`. The accompanying reservation
read reported a present fence in `state=unknown`,
`manual_intervention_required=true`, and
`reason_code=reservation_fence_without_owner_metadata`. A read-only process
inventory showed an OpenCode service and multiple Hub MCP workers, but did not
identify the fence owner. Do not release the reservation, stop those processes,
start a candidate Hub, or run Gemma until ownership is resolved and fresh Hub
admission reports `available` with reservation `free`.

The goal controller's `inFlight` and `locks` maps in
`tools/opencode_goal/index.js` are module-local; its source comment explicitly
leaves separate module instances and processes to an external fence. No
cross-process lifecycle fence is implemented or verified here. The managed
launcher in `tools/opencode_local.py` continues to exit with code 2 because a
production filesystem/network sandbox, GPU admission, and owned process cleanup
are not implemented and verified. OpenCode process containment probes have not
proven workspace grants, restricted egress, internal transport, or cleanup as a
single production boundary.

Continuation checks: `tests/test_scheduler_status_external_reservation.py`,
`tests/test_model_role_selection.py`, `tests/test_opencode_gateway.py`, and
`tests/test_opencode_local_launcher.py` pass (29 tests total); the goal cancel
Node tests pass (2/2). These are source-level checks, not proof of live session
receipts or cross-process fencing. The active task remains `in_progress`; its
latest blocker and safe next action are recorded through `RepoPlanWorkspace` at
plan revision `bf7a1116315da179a19b3eb92de541889612643dea60ffac409ab8162ee52845`.

### Lifecycle pause hardening — 2026-11-25

Review found that `/local-ai-goal pause` aborted only the controller's local signal and
could leave the OpenCode session running. It now requests session interruption
before persisting `PAUSED`; an unconfirmed interruption records `BLOCKED` with
unknown outcome. Already terminal or paused goals return without interrupting
the session. `tests/js/opencode_goal_cancel.test.mjs` first reproduced both
missing cases, then passes 5/5 after the fix; cancel still interrupts exactly
once. The plugin unit tests pass 7/7, and the Python routing/admission set passes
29/29.

The newest readiness sample is nominal with no active model but
`gpu_admission_state=background_lease`; reservation status is present,
`state=internal`, and does not require manual intervention. No candidate model
request was made. The real session interrupt behavior is still proven only by
the earlier isolated idle-session probe and unit fakes; active-model pause and
cross-process controller fencing remain unverified. The active task remains
`in_progress`; its current blocker and next action are recorded at plan revision
`940ee25871c5bf92e5f70830ad158a53983c43cc32b6e422e60e4f7b0e063f14`.

### Verification request recovery — 2026-11-25

`goal_verify` now reuses the original 32-character request ID after an unknown
result, and only when the persisted alias, repository root, task ID, session ID,
and goal binding still match. A resume from `BLOCKED`/`PAUSED` with an unknown
verification replays that same request through Hub's request journal; it never
creates a second command ID. A terminal result settles the verification record
and leaves the goal paused for explicit continuation. Mismatched metadata or an
unknown/in-progress journal result remains blocked. The Hub journal returns a
stored terminal response for a matching completed request, waits briefly for
the original request if it is still running, and does not redispatch an
abandoned request.

The Node lifecycle tests pass 7/7 and OpenCode plugin tests pass 7/7. Hub
recovery, Agent State end-to-end, and journal contract tests pass 42/42 after
updating the isolated test config fixture to declare the current schema
version. These validate request recovery behavior but do not prove a real
OpenCode session receipt or cross-process GPU fence.

### Windows loopback containment blocker — 2026-11-25

Microsoft documents that an AppContainer needs a loopback exemption for TCP
connections to other host processes; the documented `CheckNetIsolation` grant
is scoped by AppContainer/package identity, not by an allowed Hub port. See
[Microsoft's loopback troubleshooting](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/troubleshooting-uwp-firewall)
and [AppContainer launch guidance](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer).
Inference: that exemption alone would not restrict OpenCode to the Hub endpoint;
other local listeners, including Ollama, could become reachable and bypass Hub
admission. Microsoft documents [WFP ALE filtering by application identity](https://learn.microsoft.com/en-us/windows/win32/fwp/application-layer-enforcement--ale-)
and lists [filter conditions by layer](https://learn.microsoft.com/en-us/windows/win32/fwp/filtering-conditions-available-at-each-filtering-layer),
including package identity and remote-port conditions. This makes a scoped
policy a candidate for investigation; it does not prove that a filter can
safely replace AppContainer loopback authorization or preserve OpenCode's own
transport on this Windows build. No port-scoped AppContainer/WFP rule has been
implemented and adversarially verified with OpenCode's own transport. Existing
ProcessContainer probes deny that transport (`EACCES`),
while the raw AppContainer route now has a current-build network/pipe test:
same-container loopback succeeds, direct host Hub and external TCP are blocked,
and the authenticated pipe forwards to the fake Hub chat endpoint. The result
supports using raw AppContainer plus the fixed-target pipe relay for Hub-only
egress; it still does not prove the OpenCode process transport, workspace, or
cleanup boundary. Keep managed launch disabled until those remaining gates pass.

### OpenCode named-pipe source audit — earlier 2026-11-25

The checked-in generic [`named_pipe_ipc.py`](../../src/local_ai_hub/named_pipe_ipc.py)
uses a default pipe ACL, does not authenticate a client/container identity, and
does not cap the length declared by its message frame. It has no production
callers and is not an acceptable OpenCode broker. The checked-in
[`opencode_pipe_client.cjs`](../../tools/opencode_pipe_client.cjs) implements the
AppContainer-side TCP-to-pipe bridge. At the time of this audit the matching
host listener was absent. The later source now includes
[`opencode_pipe_broker.py`](../../src/local_ai_hub/opencode_pipe_broker.py), which
binds a session secret, checks the exact AppContainer SID, session and logon
SID, and forwards only approved Hub routes. Its Windows transport tests now
pass. The listener and client remain unwired to a production launcher, and
workspace confinement, OpenCode child-tree cleanup and real-model/receipt
acceptance are still open.

The new `opencode_pipe_broker.py` currently contains AppContainer-SID
validation, exact session-ID and 32-byte nonce checks, a restrictive SDDL
builder, bounded response-frame encoding, and a strict parser for one bounded
`POST /api/chat/completions` JSON request. It discards the caller's Host header
so a future listener must construct the fixed Hub target itself. Eleven focused
Python tests pass, including Windows SDDL parsing. The first pipe-name attempt
used the documented `\\.\pipe\LOCAL\` form. A later direct AppContainer probe
returned `ERROR_FILE_NOT_FOUND` for that host-to-container path. This broker
uses an unqualified per-session name instead; the exact package SID DACL and
token identity checks authorize the cross-trust connection. `LOCAL\\` is not
used for this host-to-AppContainer channel.

The broker now also has a fixed-target `forward_hub_chat` helper. It connects
only to `127.0.0.1` on the configured Hub port, posts only to
`/api/chat/completions`, forwards only the bounded JSON body, optionally adds
the configured Hub bearer token, accepts only JSON/SSE responses, and caps the
response at 64 MiB. The focused broker suite passes 18/18; the bridge namespace
test passes 1/1, Python compile, Node syntax, and `git diff --check` pass. This
helper is not yet called by a Windows host pipe listener; it does not establish
live pipe client identity, session nonce binding, framed streaming, or owned
cleanup. Installation, real-model execution, task receipts, GPU fencing, and
workspace/junction/network containment remain unverified. Managed launch stays
disabled.

### Windows host pipe listener prototype — 2026-11-25

`WindowsOpenCodePipeListener.serve_once()` now creates a first-instance,
unqualified per-session pipe with an explicit DACL for SYSTEM, the
creator token owner, and the target AppContainer SID. The package receives
read/write data, read-control, and synchronize rights without
`FILE_CREATE_PIPE_INSTANCE`, `WRITE_DAC`, or `WRITE_OWNER`. The listener rejects
remote clients and uses overlapped I/O with timeouts/cancellation. Windows does
not permit pipe-client impersonation until client data arrives, so it reads only
the fixed 32-byte nonce first, then impersonates and checks `TokenAppContainerSid`,
`TokenSessionId`, and logon SID before accepting the nonce or parsing the request.
It parses exactly one
bounded HTTP request, calls the fixed-loopback Hub helper, emits bounded HTTP
frames, and requires the terminal ACK. The Windows API review caught and fixed
two implementation details: `PIPE_REJECT_REMOTE_CLIENTS` belongs in `dwPipeMode`
and bounded async I/O uses overlapped mode; Microsoft documents both modes and
warns that `PIPE_NOWAIT` is for compatibility rather than asynchronous I/O
([CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew)).

On this Windows host the focused broker suite passes 25/25, including actual
creation of the restricted pipe and a desktop-client probe that sends data and
is rejected by the authenticated identity check.
The JavaScript namespace test passes 1/1; compile and diff checks pass. These
checks do not exercise a matching AppContainer client, end-to-end framed model
response, or listener-owned process shutdown. The listener is not wired to the
managed launcher, which stays disabled pending real AppContainer, workspace,
junction, network, and child-cleanup acceptance.

The live Windows E2E now creates a disposable AppContainer, confirms its package
SID, session ID and logon SID, and runs the Node pipe client against this
listener. The unqualified name completes the 32-byte session challenge, client
impersonation checks, fixed-target HTTP request to a fake Hub, framed response,
and final ACK; the fake Hub observes exactly `/api/chat/completions`. An inbox
.NET AppContainer client also opens the unqualified pipe and is rejected after
the intentionally incorrect session secret, before Hub forwarding. A
`CreateFileFromAppW` AppContainer control writes 32 bytes to a matching
unqualified host pipe. The old `LOCAL\\` path probe returns Win32 error 2
(`ERROR_FILE_NOT_FOUND`) in the AppContainer. Focused broker tests pass 25/25;
the Windows transport matrix passes 9/9.

### Current-build AppContainer network retest — 2026-11-25

The host reports Windows display version 26H2, build 26300.10075, matching the
build listed in Microsoft's [KB5132057 update page](https://support.microsoft.com/en-us/servicing/os/windows-11/2026/11/kb5132057-windows-11-25h2-26h2-update).
The Node AppContainer E2E now also checks that its own TCP loopback works,
direct TCP to the listening host fake-Hub port fails, and `1.1.1.1:443` does
not connect before it sends the authenticated pipe request. The workspace case
grants the package SID access only to a disposable staged directory and reads
an in-stage file;
a junction in that directory points to this checkout, but reading
`docs/OPENCODE.md` through the junction is denied. The test does not change the
checkout ACL. The expanded command passes 10/10 in 36.24 seconds; the broker
suite passes 25/25. This validates raw AppContainer plus fixed-target named-pipe
networking and one staged-workspace junction denial against the fake Hub. It
does not prove real OpenCode transport, full snapshot correctness, process
cleanup, or model inference.

The MXC findings are separate: [issue #1261](https://github.com/microsoft/mxc/issues/1261)
reports KB5132057 as the fix for intra-container loopback; [issue #1731](https://github.com/microsoft/mxc/issues/1731)
tracks proxy-mode local server/client traffic for a later January 2027 update.
The raw AppContainer route avoids that proxy mode. It remains a candidate for
launcher integration, not an accepted launcher until workspace and cleanup gates
also pass.

### Production AppContainer launch primitives — 2026-11-25

`src/local_ai_hub/opencode_appcontainer.py` now contains the first production
process-session manager: a uniquely named disposable profile, an ACL helper for
an existing staged directory, a strict allowlist for an explicit child
environment, and suspended no-capability AppContainer process creation. The
child is assigned to an owned kill-on-close Job Object before it can run. The
manager owns normal exit, cancellation and profile cleanup; process-tree exit is
checked through Job accounting before handles are released. Cleanup errors fail
closed.

The native Windows test uses these helpers to create a disposable stage, grant
only SYSTEM, the owner, and the package SID access, and launch PowerShell with a
minimal environment. The AppContainer can read an in-stage file but cannot read
the checkout through a junction. A second native test cancels a live 30-second
child and confirms its Job is empty. ACL setup rejects a stage root that is a
junction; the manager also detects a stage path replaced with a junction before
launch. The session now generates its own listener session ID and 256-bit
nonce, binds the listener to the exact package SID and Windows session, and
stops/joins its thread before profile cleanup. It assigns one bridge child and
one client child to the same kill-on-close Job. The session injects pipe
credentials only into the bridge environment; a Windows test confirms the
second child does not inherit the nonce.

A managed-session fake-Hub E2E copies the production Node bridge into the
profile's private stage, starts the owned listener, sends a local HTTP request
through the bridge and authenticated pipe, and observes exactly
`/api/chat/completions` at the fake Hub. The real bridge source can be read from
the profile stage; direct loading from the checkout is denied, as intended.
The same test then starts the installed OpenCode 2.2.5 binary from a disposable
stage copy. Setting `OPENCODE_DISABLE_PROJECT_CONFIG=1` let its internal
`serve --stdio` child complete location startup without the earlier
`PermissionDenied: FileSystem.access` on the package-profile parent.
`OPENCODE_DISABLE_MODELS_FETCH=1` also suppresses the external models.dev
catalog fetch in this isolated probe; this setting is documented by
[OpenCode's CLI environment reference](https://opencode.ai/docs/cli/#environment-variables).
No permission was added to the user's `AppData\Local` tree.

The real OpenCode 2.2.5 CLI sent the expected `fake-model` request, including
the test prompt, through the authenticated bridge to the fake Hub. The Hub
returned a valid OpenAI-compatible streaming response; OpenCode rendered
`managed ok` and exited successfully. The first probe had used a 4k fake model
limit, which triggered OpenCode compaction; its intentionally short fake answer
did not satisfy the generated summary template. Raising only the fake test
model's context limit to 32k avoided that unrelated compaction path. The
corrected live-provider E2E passes in 3.04 seconds and verifies the request,
response, successful CLI exit, and stage/profile cleanup. This proves the
OpenCode 2.2.5 internal transport can work inside the managed AppContainer
through the authenticated bridge with a fake model. It does not prove Hub MCP
tool visibility, real Gemma inference, or the production workspace snapshot and
path-race gates.

This does not close the race between path validation and process creation, and
there is not yet a complete snapshot copier. Native MCP config and GPU
admission remain unverified. Successful OpenCode turn completion is verified
only with the fake model. Live Gemma execution and production sandbox
acceptance remain unverified; the managed launcher stays disabled.

Current focused verification after the managed OpenCode probe:
`python -m pytest tests/test_opencode_appcontainer.py tests/test_opencode_pipe_windows_e2e.py tests/test_opencode_pipe_broker.py -q`
passes 47 tests with one platform-specific skip in 43.63 seconds. The isolated
OpenCode provider E2E completes a fake-model turn in 3.04 seconds.
`python -m compileall -q src tools tests`, `node --check tools/opencode_pipe_client.cjs`,
and `git diff --check` pass. These results prove the isolated AppContainer/pipe
probes only; they do not prove OpenCode installation, MCP visibility or model
inference.

### Live OpenCode profile and Hub readiness — 2026-11-26

A read-only `opencode mcp list` against the current default OpenCode profile
returns `No MCP servers configured`. The installed OpenCode 2.2.5 service was
left running and unchanged. This is the active installation state; earlier
isolated profile MCP connections remain historical evidence and are not an
installed current-profile connection.

Current `python tools/hubctl.py status` reports Hub 8.2.0 online, Ollama online,
19 installed models and no active model. `ollama ps` is empty,
`gpu_reservation_status` reports `free`, and `nvidia-smi` reports 11,614 MiB
free VRAM. No inference was started.

A fresh disposable-profile OpenCode `serve` probe did not make `/api/mcp`
ready within 35 seconds, so `opencode mcp list --server` was not reached and no
live MCP connection is claimed. The owned OpenCode Job reported empty after
termination, but cleanup of its temporary profile encountered a Windows
SQLite database file lock (`WinError 32`). The exact temporary directory was
retained for investigation; no running OpenCode process referenced that path
in the follow-up inventory. The cause and final cleanup remain unverified.

### Authenticated MCP retest — 2026-11-26

OpenCode V2 protects its server API with HTTP Basic auth. The username is
`opencode`; `OPENCODE_PASSWORD` sets the password and
`OPENCODE_SERVER_PASSWORD` remains supported. The earlier unauthenticated
`/api/mcp` request was therefore not a valid readiness check. A disposable
`serve` process with a fresh in-memory password returned HTTP 200 when queried
with Basic auth, but the response had an empty `data` list.

With the same temporary config, `opencode mcp list --print-logs --log-level
debug` printed `local-ai-hub connected`. A plain `opencode mcp list` in that
profile printed `No MCP servers configured`; the authenticated server API also
reported no entries. The connected line alone did not prove which profile or
runtime supplied the connection. No Hub tool was invoked through OpenCode, and
the default user profile remains unchanged.

### Runtime MCP connection and current profile — 2026-11-26

A new profile isolated OpenCode's XDG config, data, cache, state, and database
under one disposable directory. `debug config` read the V2 `mcp.servers`
definition there, but `--standalone mcp list` still reported no servers. A
non-standalone list attempt tried to start another managed server on port 28894
and failed because the user's existing service owns that port; the service was
not changed.

The authenticated V2 runtime API accepted
`PUT /api/experimental/mcp/local-ai-hub` with `{"config": <local server config>}`
and returned 204. `GET /api/mcp` then changed from pending to `connected` after
1.73 seconds. The API status did not include a tool count, and this probe did
not invoke a Hub tool. The isolated server and its children were stopped and
cleanup was confirmed. A separate direct MCP handshake previously listed
seven Hub tools; that is not evidence that this OpenCode session invoked them.

At the time of this 2026-11-26 probe, the user config had the Hub plugin and
its local server options, but its native `mcp.servers` list contained only
`scan2cad` and it had no local Hub provider entry or default model. The plugin
configuration may expose Hub tools independently of `mcp list`; this had not
been observed in that live session. That probe left the running user service
and config unchanged.

Then-current inference readiness was not a Gemma test slot: Hub reported
`qwen2.5-coder:7b-instruct-q4_K_M` active, Ollama reports it at 16,384 context
and 100% GPU, and `nvidia-smi` reports 6,501 MiB free. No Gemma request was
started. Real model/context admission and a model-driven OpenCode Hub tool call
remain open.

### Continuation checkpoint — 2026-11-26, focused OpenCode verification

Fresh focused verification in this worktree passed:
`python -m pytest tests/test_opencode_appcontainer.py tests/test_opencode_pipe_broker.py tests/test_opencode_pipe_windows_e2e.py tests/test_opencode_gateway.py tests/test_opencode_local_launcher.py tests/test_setup.py -q` — 167 passed, one platform-specific skip, 67.10 seconds. `node --test plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_goal_cancel.test.mjs` — 14 passed. This is source and test evidence; it does not upgrade the managed launcher to production-enabled or prove current-profile installation.

Live readiness was checked without inference: Hub 8.2.0 and Ollama are online, Ollama has no resident model, the external GPU reservation is free, and `nvidia-smi` reports 11,738 MiB free on the RTX 5070 Ti. Hub GPU admission reports available, but its VRAM telemetry is stale/unknown (`sample_pending`), so Gemma 128K/Q4 KV inference remains unqualified. The existing OpenCode service PID 10428 was left running. The default profile still lacks a Hub provider/model and its configured native MCP server; no profile or running service was changed.

Prior isolated evidence does include a real Gemma 4 12B Code Mode `execute` call with successful Hub repository search output (21 results; `req_e988cc7121ac`). It did not prove exact symbol lookup, task lifecycle/receipts, 128K runtime admission, atomic cross-process GPU fencing, production sandbox, or installed default-profile integration. The current task therefore retains these acceptance blockers. AppContainer, authenticated pipe, and internal OpenCode transport have passed bounded fake-Hub tests, but path-race-free snapshot creation and production-owned cleanup are not closed; `tools/opencode_local.py` remains disabled by design.

### Existing profile upgrade and OpenCode V2 runtime retest — 2026-11-26

At 2026-11-26, `C:\Users\Adam\.config\opencode\opencode.json` contained the Hub plugin and `local-builder`, but its MCP servers contained only `scan2cad`; it had no Local AI Hub provider/default model and did not register the goal lifecycle plugin. That setup probe did not change the installed config file.

Setup now refreshes exactly one existing Hub plugin entry in `opencode.json` through `sync_opencode_plugin_config`; this adds the current native MCP entry, goal plugin and Hub provider/model while preserving unrelated entries. It leaves JSONC and multiple-config cases untouched. The new regression test failed before this branch change and passed after it. `python -m pytest tests/test_setup.py -q` passes 110 tests; the preceding focused sandbox/gateway suite passes 167 tests with one platform skip, and the plugin/lifecycle Node suite passes 14/14.

A disposable profile generated by the setup helper was read by OpenCode 2.2.5. `debug config` showed the Hub MCP server, `local-ai-hub` provider, Gemma 4 12B model at context 131072, `local-builder`, Hub agent, and both plugins. Despite that parsed config, `opencode mcp list` returned `No MCP servers configured`, and authenticated `GET /api/mcp` returned an empty `data` list. This is a live config-versus-runtime discrepancy; it does not prove tool visibility or a current-session Hub call. The candidate service was stopped and its port closed. No model request ran.
The current official [OpenCode MCP configuration](https://opencode.ai/docs/mcp-servers/) uses the same `mcp.servers.<name>` shape and documents local `type`, `command`, `cwd`, `environment`, `codemode`, and `timeout` fields. Source inspection found no schema mismatch in the Hub-generated server entry, so no speculative config change was made. The isolated CLI reproduction is recorded in the 2026-11-29 checkpoint below; it does not establish the cause or predict non-standalone UI behavior. The live user profile remains untouched.

Current Hub readiness changed during this check: Ollama has `qwen2.5-coder:7b-instruct-q4_K_M` resident at 16,384 context and 100% GPU. Hub reports `inference_active`, reservation `internal`, and nominal pressure from a previous sample; telemetry is currently `sample_pending`. This is not a Gemma test window. I left the model and shared service running.

### Focused source checkpoint — 2026-11-28

Current targeted checks in the integration worktree:

- `node --test plugins/opencode/local-ai-hub/index.test.js` — 12 passed. The
  Hub auto-route now compares the parsed media type exactly with
  `application/json`, rejecting `application/jsonp` while allowing parameters.
- `node --test tests/js/opencode_goal_cancel.test.mjs tests/js/opencode_goal_transport.test.mjs`
  — 15 passed, including task/session binding, fencing, pending completion
  recovery and cancellation behavior.
- `python -m pytest tests/test_agent_task_query.py::test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_agent_state_transport.py::test_http_project_command_requires_current_task_attempt_fence tests/test_agent_tasks.py::test_checkpoint_idempotency_replay_requires_same_actor -q --tb=short --show-capture=no`
  — 4 passed. The claim test injects a bounded test memory snapshot and proves
  task creation stores the required initial `memory_audit`; this is test
  evidence, not a live memory backend receipt.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no`
  — 1 passed. It executes the real `_local_ai_status` handler through the
  AppContainer MCP pipe with `HubClient(auto_start=False)` and a test HTTP
  server; it does not contact a live Hub.
- `python -m pytest tests/test_opencode_gateway.py tests/test_setup.py::test_opencode_provider_uses_reasoning_model_when_general_role_is_implicit tests/test_setup.py::test_opencode_provider_prefers_explicit_opencode_model_without_changing_other_roles -q --tb=short --show-capture=no`
  — 12 passed; no inference was started.
- `python -m pytest tests/test_setup.py::test_opencode_plugin_route_installs_goal_lifecycle_plugin_and_preserves_others tests/test_setup.py::test_opencode_goal_plugin_refuses_non_loopback_hub_endpoint tests/test_setup.py::test_opencode_plugin_route_adopts_and_exactly_rolls_back_existing_config -q --tb=short --show-capture=no`
  — 3 passed, covering isolated setup preservation, loopback enforcement and
  exact rollback.
- `git diff --check` on the focused files — exit 0.

Managed OpenCode E2E remains unverified. The latest run of
`test_managed_session_bridge_and_opencode_profile_boundary` failed during MCP
`initialize` with `ECONNRESET` and a listener `BrokenPipeError`. A direct Node
HTTP probe through the same AppContainer bridge passed. Other attempts completed
MCP `initialize` and `tools/list` but did not produce the model's Hub tool call.
The corrected Code Mode alias has not completed an E2E run. Do not treat the
fake handler or pipe tests above as installed-profile or live-Hub acceptance.

No full suite, live OpenCode profile change, service restart, real Hub status
request, target-model inference, GPU admission test, or launcher activation was
performed. The managed launcher remains fail-closed; real-model, GPU fencing,
production sandbox, live MCP visibility, and authentic task/receipt acceptance
remain open.

### Follow-up source validation — 2026-11-28

Fresh focused checks: `node --test plugins/opencode/local-ai-hub/index.test.js
tests/js/opencode_pipe_mcp.test.mjs` — 15 passed;
`python -m pytest tests/test_opencode_pipe_broker.py -q --tb=short
--show-capture=no` — 39 passed; goal lifecycle Node tests — 15 passed; four
task/session fencing Python tests — 4 passed; `git diff --check` — exit 0.
These validate source contracts and isolated transport only.

Current source search found `ManagedAppContainerProcessSession` and
`start_pipe_listener` only in `src/local_ai_hub/opencode_appcontainer.py`; no
production setup/launcher caller exists in `src` or `tools`. The CLI entrypoint
`tools/opencode_local.py` still exits disabled with an explicit sandbox/GPU/
cleanup blocker. Keep it fail-closed until the actual launcher, filesystem and
network boundary, live OpenCode internal transport, real Hub status handler,
GPU admission, and kill-on-close cleanup are wired and verified. No live profile,
service, Hub, model, or GPU activity was used here.

### Managed OpenCode MCP follow-up — 2026-11-28

The isolated OpenCode 2.2.5 AppContainer E2E now starts `opencode serve`, waits
for `GET /api/mcp` to report `local-ai-hub` connected, then runs the CLI against
that server. Its temporary config uses native MCP with `codemode: false` and
allows only read-only `local-ai-hub_local_ai_status`. OpenCode completed the
status tool call through the authenticated named-pipe bridge and the test
callback. This avoids the standalone CLI startup race; it does not validate the
default Code Mode route.

Fresh focused receipts:

- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no`
  — 1 passed.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no`
  — 1 passed. This uses `_local_ai_status`, `HubClient(auto_start=False)`, and
  an isolated test HTTP server; it does not reach the live Hub.
- `node --test tests/js/opencode_pipe_mcp.test.mjs` — 4 passed.
- `python -m pytest tests/test_opencode_pipe_broker.py -q --tb=short --show-capture=no`
  — 40 passed.
- Focused `git diff --check` — exit 0.

No full suite, live profile, service restart, live Hub receipt, real-model
inference, or GPU admission ran. The production launcher remains fail-closed;
production caller wiring, default Code Mode, production sandbox, GPU fencing,
and authentic task/receipt acceptance remain unverified.

### Fail-closed launcher diagnostic — 2026-11-28

`tools/opencode_local.py` now names five concrete blockers instead of one
summary: no verified project filesystem grant; ProcessContainer `EACCES` for
OpenCode's local client/server transport and no verified production outbound
deny; no fresh GPU admission/capacity/shutdown-owner receipt; no production caller for
`ManagedAppContainerProcessSession` or real process-tree cleanup receipt; and
no live Hub MCP tool receipt. Source search confirms there is no production
caller in `src` or `tools` outside the class definition. The launcher still
returns exit code 2 before starting any process.

Reachability check confirms `tools/opencode_pipe_mcp.cjs` is referenced only
by pipe tests, not by setup, the OpenCode plugin, or launcher. It proves the
isolated test bridge but is not production MCP wiring; keep launcher disabled
until the managed caller and security boundary are implemented and accepted.

Focused check: `python -m pytest tests/test_opencode_local_launcher.py -q
--tb=short --show-capture=no` — 2 passed; focused `git diff --check` — exit 0.

### Managed pipe MCP wiring recheck — 2026-11-29

Source still has no production caller for `tools/opencode_pipe_mcp.cjs`: setup
registers the ordinary Hub MCP command, while `tools/opencode_local.py` exits
with code 2 before launching a process. The pipe broker always advertises
`local_ai_status` and conditionally exposes only `local_ai_repo(search)` when a
trusted host callback is provided; the client cannot select the repository
root. A Windows AppContainer test now drives that callback through the real
`mcp_server` repository handler and `HubClient(auto_start=False)` against a
fake HTTP backend. No production callback or launcher registration exists, so
this remains test-only wiring, not the full Hub tool catalog.

Focused receipts: `node --test tests/js/opencode_pipe_mcp.test.mjs` (4 passed),
the launcher fail-closed test (2 passed), and
`tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler`
(1 passed). The AppContainer test calls `_local_ai_status` and the real
`local_ai_repo(search)` MCP handler through `HubClient(auto_start=False)` against
an isolated test HTTP server. It proves the test pipe/MCP dispatch only, not
production setup, live Hub status, a real OpenCode UI session, or model/GPU
acceptance. Launcher remains fail-closed.

### Task resume source trace — 2026-11-28

The MCP `task_resume` route adds the current OpenCode `session_id` and cached
attempt fence before `HubClient.coord`; that client maps it to the task resume
API. The HTTP task handler checks task/session binding, validates and renews the
fence, and wraps `TaskStore.resume` in the fenced attempt guard. No source-level
dispatch mismatch was found. Focused receipts: the in-process MCP-to-task-API
round trip with a session fence passed (1 test), and OpenCode pending resume
reconciliation passed (1 Node test). Both are isolated source tests, not live
Hub acceptance. The previously observed live `task_resume` HTTP 500 remains
unexplained because its exact response payload is not present in this
checkpoint; no retry was made.

### Task lease renewal regression — 2026-11-29

Fenced HTTP task and verification operations now return their renewed attempt
fence to the same caller. The OpenCode MCP coordination cache adopts only a
same-identity fence with a later finite expiry and removes the fence from the
model-visible result. The goal transport applies the same identity/expiry check;
it also reads bounded error bodies so a known non-2xx response can refresh the
client lease without exposing the token. This fixes the source-level stale-client
lease race after server-side renewal.

Focused receipts: `tests/test_agent_task_query.py::test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence`
(1 passed), `tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence`
(1 passed), `tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_task_checkpoint_dispatch`
(1 passed), `tests/test_agent_state_transport.py::test_http_project_command_requires_current_task_attempt_fence`
(1 passed), `node --test tests/js/opencode_goal_transport.test.mjs` (5 passed), and
`node --test tests/js/opencode_goal_cancel.test.mjs` (11 passed). Focused
`git diff --check` exited 0. These are local source tests, not live Hub receipts.

Current Hub status is `running=false`. The previously observed live
`task_resume` HTTP 500 remains unexplained and was not retried. No full suite,
live profile, service restart, model inference, GPU admission, or sandbox
acceptance was performed. The production launcher stays fail-closed.

### Provider and Laya routing source checks — 2026-11-28

The OpenCode plugin routes only the configured `local-ai-hub` provider's
`auto` model request. It requires an explicit IPv4 loopback Hub origin, exact
chat-completions path, POST JSON, bounded body, and matching canonical project
root; it adds the root only when absent. MCP calls carry OpenCode session and
per-plugin client identity in `_meta`, outside tool arguments. This metadata is
correlation only, not authorization; Hub task ownership/fencing remains the
authority. Plugin tests pass 12/12, including origin/body/root rejection and
hook disposal. Setup passes focused plugin-registration and exact-rollback
tests (2/2); they confirm `hubURL` is wired into the isolated config while
preserving unrelated plugin data, not a live-profile install. Server dispatch
also has a focused assertion that both metadata fields reach the tool context
and are reset afterward (2 targeted tests pass, including bounded client-ID
parsing).

The shared repository pipeline consumes validated Laya advisories: `smart`
can raise the model tier, `fast` cannot downgrade a protected smart baseline,
and allowed retrieval suggestions affect active hybrid-context selection.
Focused pipeline tests pass 6/6. These prove source behavior with injected
test advisories; they do not prove a live Laya model recommendation or live
OpenCode provider request. No production source changed in this checkpoint.

Current task lifecycle regressions also pass: `node --test
tests/js/opencode_goal_cancel.test.mjs tests/js/opencode_goal_transport.test.mjs`
— 15 passed; `python -m pytest
tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence
-q --tb=short --show-capture=no` — 1 passed. These cover controller recovery,
checkpoint revision, and attempt-fence behavior in tests; the live HTTP 500,
cross-process runtime recovery, and authentic receipt acceptance remain open.

### Maximum integration acceptance snapshot — 2026-11-28

| # | Criterion | Evidence and current result |
|---|---|---|
| 1 | Managed setup, preserved config, exact rollback | Setup registers native Hub MCP, `local-ai-hub` agent, Hub plugin and `/local-ai-goal` lifecycle plugin; isolated merge/rollback tests pass and preserve unrelated config. No live managed installation was performed. |
| 2 | OpenCode 2.2.5 visibly loads Hub MCP and invokes a real Hub repository action | Current global JSON config contains the Hub MCP server, Hub provider, and plugins, but also has a `scan2cad` server pointing at a pytest temp path. This proves configuration only; live `mcp list` was not run against that profile, and isolated AppContainer tests use a fake status handler. Not accepted. |
| 3 | Gemma 4 12B Q4_K_M, explicit-model precedence, effective 128K/Q4-KV admission | Current Hub config and OpenCode global profile select `gemma4:12b-128k`; Hub `max_context_tokens=131072`; user env stores `OLLAMA_KV_CACHE_TYPE=q4_0`. Ollama inventory contains the 8 GB Gemma tag. `ollama ps` reports no loaded model; current free VRAM was about 14.9 GiB. Config and model presence verified; daemon cache mode and live 128K capacity/admission remain unverified. Not accepted. |
| 4 | Model-driven task lifecycle, authorized verification, authentic receipts | Controller, transport, and session-fence tests pass. Live `task_resume` previously returned HTTP 500; response payload is unavailable. No real task receipt chain. Not accepted. |
| 5 | Atomic GPU admission/fencing across OpenCode and Hub | Current plan records `gpu_admission_state=unknown` and `vram_pressure=unknown`; no candidate-bound inference admission. Not accepted. |
| 6 | Production filesystem/network sandbox and owned process cleanup | AppContainer/pipe tests prove isolated transactions; launcher source reports missing workspace grant, production transport boundary, caller, and cleanup evidence. Launcher stays fail-closed. Not accepted. |
| 7 | Truthful proposed/generated/configured/installed/trusted/connected/visible/runtime diagnostics | Setup report now emits a `lifecycle` object for all eight stages. Unobserved generation/install, host-controlled trust, unprobed connection/visibility, and unrun runtime remain explicit unknowns. `python -m pytest tests/test_setup.py -k provider_report -q --tb=short --show-capture=no` — 3 passed, 108 deselected. Live managed state remains unverified. |
| 8 | Focused test coverage plus separate real-model/GPU/client/sandbox acceptance | Focused source tests pass as recorded above. No full suite or final live acceptance. Partial only. |

This snapshot is an evidence ledger, not a completion claim. No live profile,
Hub service, model, GPU, or launcher mutation was performed for these checks.

Model/context targeted receipts: `python -m pytest
tests/test_model_role_selection.py::test_explicit_opencode_model_uses_its_dedicated_context_ceiling
tests/test_model_role_selection.py::test_configured_context_adapts_to_input_and_respects_ceiling_and_vram
tests/test_opencode_gateway.py::test_auto_model_route_requires_absolute_root_and_configured_model
-q --tb=short --show-capture=no` — 3 passed; `python -m pytest
tests/test_model_policy_repetition.py::test_ollama_runtime_environment_threads_and_keepalive
-q --tb=short --show-capture=no` — 1 passed. These are source/config checks,
not live runtime-capacity evidence.

HTTP gateway model-selection receipts: `python -m pytest
tests/test_t04_public_api_contracts.py::test_chat_completions_accepts_explicit_opencode_model_role
tests/test_t04_public_api_contracts.py::test_chat_completions_resolves_auto_to_setup_preferred_model_and_drops_root
-q --tb=short --show-capture=no` — 2 passed. The proxy is stubbed in these
tests; they verify selection and payload boundary, not inference.

### Focused continuation — 2026-11-29

An isolated OpenCode 2.2.5 CLI probe used only a temporary XDG profile and a
fake stdio MCP server. `debug config --standalone` displayed the configured
server, but `mcp list --standalone --print-logs --log-level debug` reported
`No MCP servers configured` and did not spawn the fake server. The result was
unchanged with the minimal documented `type` + `command` form and after creating
a Git project. This does not identify the upstream cause or establish behavior
in a non-standalone OpenCode UI session; no live profile was read or changed.

A focused AppContainer regression initially failed because its test-only
`observe_mcp_request` wrapper dropped the newly supplied `repo_search_handler`
keyword. The wrapper now forwards that callback to the real broker handler.
`python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no`
— 2 passed. `node --test plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_pipe_mcp.test.mjs tests/js/opencode_goal_transport.test.mjs tests/js/opencode_goal_cancel.test.mjs`
— 32 passed. `git diff --check` for the edited documentation and E2E test —
exit 0.

Fresh focused acceptance checks also passed: model/context routing and API
payload boundaries (6 tests), task/session fence and checkpoint idempotency
(4 tests), and the fail-closed launcher regression (2 tests). Commands:

- `python -m pytest tests/test_model_role_selection.py::test_explicit_opencode_model_uses_its_dedicated_context_ceiling tests/test_model_role_selection.py::test_configured_context_adapts_to_input_and_respects_ceiling_and_vram tests/test_opencode_gateway.py::test_auto_model_route_requires_absolute_root_and_configured_model tests/test_model_policy_repetition.py::test_ollama_runtime_environment_threads_and_keepalive tests/test_t04_public_api_contracts.py::test_chat_completions_accepts_explicit_opencode_model_role tests/test_t04_public_api_contracts.py::test_chat_completions_resolves_auto_to_setup_preferred_model_and_drops_root -q --tb=short --show-capture=no` — 6 passed.
- `python -m pytest tests/test_agent_task_query.py::test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_agent_state_transport.py::test_http_project_command_requires_current_task_attempt_fence tests/test_agent_tasks.py::test_checkpoint_idempotency_replay_requires_same_actor -q --tb=short --show-capture=no` — 4 passed.
- `python -m pytest tests/test_opencode_local_launcher.py -q --tb=short --show-capture=no` — 2 passed.

The ordinary launcher CLI now dispatches through `_run_managed`; that runner
still exits before creating or starting any process while the blockers remain.
`python -m pytest tests/test_opencode_local_launcher.py -q --tb=short --show-capture=no`
— 3 passed, including the CLI-to-runner dispatch regression.

The remaining managed-config join is now source-mapped: setup currently writes
the provider `baseURL` and plugin `hubURL` to the fixed Hub port and registers
the direct Hub MCP command. The AppContainer bridge instead publishes a
per-session loopback port; `tools/opencode_pipe_mcp.cjs` requires that port as
its command argument. No production caller stages an isolated config with both
URLs and the pipe adapter, then launches OpenCode after the bridge is ready.
The root `mcp.servers` entry and the plugin's `options.server` are separate
config fields. Keep the plugin option for the Python executable and Hub
checkout used by post-edit and permission hooks; point only the root MCP entry
at the Node pipe adapter. The AppContainer still needs a staged, trusted hook
runtime because the current option references the host install. This is the
concrete next source integration; it must not overwrite the user's shared
config or bypass launcher gates.

These remain isolated/source checks. Production pipe callback registration,
live `task_resume` HTTP 500, real-model/GPU admission, current-profile MCP
visibility, and production sandbox/cleanup are unresolved; launcher remains
fail-closed. Full suite was not run.

### Authorized runtime follow-up — 2026-11-29

The broken local model alias was repaired using the already-present Q4_K_M
weights: `gemma4:12b-it-q4_K_M` was verified with `ollama show` as an 11.9B
Q4_K_M model (7.47 GB), then copied to the configured `gemma4:12b-128k` alias.
Ollama reports model metadata context length 262144; the installed Hub config
limits the OpenCode role to 131072 tokens. No inference ran, the model is not
loaded, and runtime 128K admission remains unverified.

The installed Hub supervisor had been launching the
`verified-execution-engine` checkout (state target 20) against state marker 11
and repeatedly failed startup. Its supported `service.py stop` returned
success; the supervisor process is gone, though the status file remains stale
and reports `degraded`. A read-only state migration preflight against that
exact source reported version 11 as migratable through nine registered steps
to version 20. The active migration source is `C:\Users\Adam\.codex\worktrees\verified-execution-engine\.local-ai-hub`
at HEAD `f89bdb4`. Its `tools/state_migrations.py` step 17→18 restores a
missing task projection only for one seq-1 `task.created` event; it does not
replay general event histories. The supported migration therefore fails closed
for task `gemini-reranker-20261123`, whose backup stream has 33 events.
The current OpenCode integration worktree has a separate state migrator whose
`CURRENT_STATE_VERSION` is 11 and whose registry ends at 10→11; it cannot
replace the active version-20 migration path.
At the time of the earlier inspection, the original state marker was 11 and a
verified backup was reported at
`C:\Users\Adam\.local-ai-hub\state.backup-v11-1795942048268390300`. A fresh
read-only recheck on 2026-11-29 found that exact path absent; its current
availability and manifest therefore cannot be claimed. No task storage was
edited manually. The active source
exposes authenticated HTTP `projection_restore_preview` and restore actions;
the preview allows recovery only when the task's complete stream is one
`task.created` event scoped to the requested repository root. These actions are
not exposed through the current MCP action schema. A read-only query against
the verified backup found 33 events for `gemini-reranker-20261123`; first
events are `task.created`, then `task.claimed`. The preview rejects this
history as non-creation-only, so it cannot safely unblock migration. Hub is
offline; no restore or task-state mutation was attempted. `task_repair_session`
remains a separate sessionless-task repair. Source review found task event
payloads are deltas and no general task-state reducer in the checkout; replay
needs an explicit reducer with field-by-field validation before migration.

The external version-20 checkout remains dirty and was not modified in this
turn. Its focused regression
`python -m pytest tests/test_state_migration_registry.py::test_vee_update_migration_restores_creation_only_task_projection -q --tb=short --show-capture=no`
passed (1 test). A disposable SQLite probe recreated the two-event missing-
projection case; migration failed closed, kept marker 17, and left the
projection absent. Current installed state still reports marker 11;
`supervisor.status.json` reports `degraded` / `hub failed health check`, and
port 11435 has no listener. No service, task state, profile, model, or GPU was
changed. These checks do not restore the historical backup or establish live
Hub acceptance.

Fresh focused checks passed:

- `node --test plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_pipe_mcp.test.mjs tests/js/opencode_goal_transport.test.mjs tests/js/opencode_goal_cancel.test.mjs tests/js/opencode_pipe_client.test.mjs` — 34 passed.
- `python -m pytest tests/test_opencode_local_launcher.py tests/test_opencode_gateway.py::test_auto_model_route_requires_absolute_root_and_configured_model tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_agent_task_query.py::test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence -q --tb=short --show-capture=no` — 6 passed.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no` — 2 passed.
- `node --test plugins/opencode/local-ai-hub/index.test.js` — 12 passed.
- `python -m pytest tests/test_model_role_selection.py::test_explicit_opencode_model_uses_its_dedicated_context_ceiling tests/test_model_role_selection.py::test_configured_context_adapts_to_input_and_respects_ceiling_and_vram tests/test_model_policy_repetition.py::test_ollama_runtime_environment_threads_and_keepalive tests/test_t04_public_api_contracts.py::test_chat_completions_accepts_explicit_opencode_model_role tests/test_t04_public_api_contracts.py::test_chat_completions_resolves_auto_to_setup_preferred_model_and_drops_root -q --tb=short --show-capture=no` — 5 passed.
- `python -m pytest tests/test_setup.py::test_opencode_setup_installs_skills_in_native_global_discovery_root tests/test_setup.py::test_opencode_config_can_select_standalone_mcp_without_wizard_state tests/test_setup.py::test_opencode_plugin_setup_detects_duplicate_standalone_hub_mcp tests/test_setup.py::test_opencode_plugin_setup_detects_jsonc_mcp_without_rewriting_it tests/test_setup.py::test_opencode_plugin_route_preserves_existing_jsonc_plugin tests/test_setup.py::test_opencode_plugin_route_refreshes_existing_json_plugin tests/test_setup.py::test_opencode_goal_plugin_refuses_non_loopback_hub_endpoint -q --tb=short --show-capture=no` — 7 passed.
- `python -m pytest tests/test_gpu_capacity_lease.py::test_capacity_lease_rejects_stale_generation_and_insufficient_capacity tests/test_gpu_capacity_lease.py::test_capacity_lease_releases_only_for_matching_owner_and_generation tests/test_external_gpu_reservation_lifecycle.py::test_consent_release_keeps_active_reservation_when_process_liveness_is_unknown tests/test_external_gpu_reservation_lifecycle.py::test_internal_and_external_claims_share_one_atomic_fence tests/test_scheduler_unknown_gpu_reaps_expired_external_reservation.py::test_unknown_internal_gpu_state_still_reaps_expired_external_reservation -q --tb=short --show-capture=no` — 5 passed.
- `python -m pytest tests/test_scheduler_unknown_gpu_reaps_expired_external_reservation.py::test_unknown_internal_gpu_state_still_reaps_expired_external_reservation tests/test_external_gpu_reservation_lifecycle.py::test_legacy_digest_record_stays_fail_closed -q --tb=short --show-capture=no` — 2 passed; the expiry fixture now uses an owned lease while ownerless legacy digest remains fenced.

The live `task_resume` HTTP 500 still has no captured response body and was not
retried. Hub is offline due the projection blocker; no real model request,
live OpenCode MCP handshake, GPU admission, or managed-launch acceptance was
performed. Launcher remains fail-closed. Full suite was not run.

### OpenCode Laya routing boundary — 2026-11-29

OpenCode's documented `http.request` hook event includes a read-only
`sessionID` (see the [OpenCode plugin hook contract](https://github.com/anomalyco/opencode/blob/dev/services/site/src/docs/content/build/plugins/server.mdx)).
The current Hub plugin routes only the canonical repository root. The Hub chat
gateway validates and removes that root before forwarding to Ollama; it does
not accept session/task metadata. By contrast, Laya model-route advice in the
repository pipeline requires a real `task_id` plus fresh deterministic
`evidence_ids`, and the decision evaluator verifies the task against the
canonical root and derives its session from the persisted task. An HTTP
`sessionID` alone is caller-supplied identity, not an authenticated task
binding. Forwarding it as if it were one could associate Laya evidence or a
decision with another task/session. No safe current adapter exists, so this
turn made no source change and left automatic OpenCode chat routing on its
configured Hub role. Provider-wide Laya participation remains unverified.

The source does already contain a narrower transport: the AppContainer-local
`opencode_pipe_client.cjs` relay carries only the fixed chat/status paths over
the per-session 256-bit named-pipe secret; the host broker forwards chat to
the fixed Hub endpoint and adds the host-held Hub token. This bounds the
network bridge, but the launcher remains fail-closed and this relay does not
yet bind the OpenCode hook `sessionID` to the Agent OS task used for Laya
routing. The isolated bridge tests use a fake Hub endpoint, so they are not
live provider or model acceptance.

Focused source checks on this boundary passed:

- `node --test plugins/opencode/local-ai-hub/index.test.js` — 12 passed.
- `python -m pytest tests/test_pipeline_tool_evidence.py::test_laya_advisory_route_changes_active_pipeline_model_tier tests/test_pipeline_tool_evidence.py::test_laya_next_step_advisory_is_returned_as_non_executing_pipeline_guidance tests/test_pipeline_tool_evidence.py::test_laya_fast_advisory_cannot_downgrade_smart_baseline tests/test_services_laya_advisory_gate.py -q --tb=short --show-capture=no` — 5 passed.
- `python -m pytest tests/test_provider_plugin_bundles.py::test_provider_skill_snapshots_keep_active_laya_and_live_schema_authority tests/test_provider_plugin_bundles.py::test_orchestrator_skill_uses_live_mcp_schema_as_capability_authority -q --tb=short --show-capture=no` — 2 passed.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — 1 passed. This exercises isolated AppContainer HTTP transport with a fake Hub; it is not live model acceptance.

These are source tests only. The Hub listener was not present on port 11435;
therefore no live provider/model call, Laya recommendation, profile mutation,
GPU admission, or launcher activation was performed. Full suite remains
deferred until source work is complete.

### Task resume focused revalidation — 2026-11-29

`python -m pytest tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_task_resume_forwards_task_identity_and_reason -q --tb=short --show-capture=no`
— 2 passed. These exercise MCP dispatch and an isolated test Hub client; they
do not reproduce or explain the previously observed live HTTP 500. No live
request was retried.

### Installed Agent State migration blocker — 2026-11-29

Read-only SQLite inspection (`mode=ro`) of the installed
`C:\Users\Adam\.local-ai-hub\state\agent_state.sqlite` found 575 task event
streams without a task projection. Every stream has exactly one `task.created`
event at sequence 1; all 575 retained streams are contiguous through their
cursor `last_seq` and have `first_retained_seq=1`. The target
`gemini-reranker-20261123` has all 33 events, but no projection. Orphan streams
also contain checkpoint, transition, heartbeat, session-repair, claim,
contract-revision, and host-shadow events.

These logs are not complete state snapshots. `task.transitioned` stores only
from/to status, reason, and optional waiver; the transition also sets heartbeat
expiry and may add completion cleanup data to the checkpoint. Among orphan
histories, 58 active transition events have no later heartbeat event and 25
completed transitions have no later checkpoint event. All 3 contract-revision
events omit the full contract. Replaying them would require guessing omitted
state. The active version-20 migration intentionally restores creation-only
histories and rejects other orphan histories; keep that fail-closed boundary.

The previously reported backup path is absent. The two known partial migration
directories contain no root-level `agent_state.sqlite`. `hubctl status` reports
offline; the recorded supervisor PID is no longer present and port 11435 has no
listener. No migration, task-store write, service start, model call, or GPU
operation was performed. A verified database backup or an explicitly designed
and reviewed lossless reconstruction is required before migration and live
OpenCode acceptance can proceed.

The current service launcher redirects child stdout/stderr to `DEVNULL`, and
the status file retains only the generic `hub failed health check` message.
The step 17→18 projection guard above belongs to a separate integration
worktree and is not the installed MCP startup cause established below. The
installed MCP profile launches `C:\Users\Adam\.local-ai-hub\src`; that
installation declares `CURRENT_STATE_VERSION=13` while its state marker is 11.
`ensure_state_version` therefore rejects startup before MCP initialization.

The installed migration tool's read-only preflight accepted its registered
11→12→13 chain. A backup-protected run exited before creating a backup because
its same-volume check found 64,590,155,776 bytes free on C: and required
90,447,242,125 bytes. D: has 223,460,106,240 bytes free, but the tool currently
places both backup and atomic staging beside the state on C:. The migration
was not applied; marker 11 and the database remain unchanged. Do not bypass the
space guard or infer that the separate task-history projection migration is
repaired. A second supported migration run used an offline copy on D:; the copy
held 5,121 files (36,166,561,762 bytes), all copied SQLite databases passed
`quick_check`, and non-SQLite files matched SHA-256. The migration tool created
and retained verified backup
`D:\LocalAIHubStateMigration-20261129\state-v11-copy.backup-v11-1795950867207813300`,
then failed in 11→12 because a task scope references the missing checkout
`C:\Ostatní\WoodTycoon.worktrees\p23-on-demand-world`. Strict path resolution is
intentional; no root identity was guessed. The original C: state and marker
remain untouched. The D: source copy and verified backup are retained; no
cutover occurred.

### Current OpenCode model configuration — 2026-11-29

Read-only inspection found Hub `models.opencode=gemma4:12b-128k`, Hub
`model_execution.opencode.max_context_tokens=131072`, and OpenCode global
`model=local-ai-hub/gemma4:12b-128k`. The Ollama inventory lists
`gemma4:12b-128k` and `gemma4:12b-it-q4_K_M`, both 8.0 GB; the User environment
stores `OLLAMA_KV_CACHE_TYPE=q4_0` and `OLLAMA_FLASH_ATTENTION=1`. `ollama ps`
reported no loaded model; `nvidia-smi` showed about 14.9 GiB free. These prove
configuration and installed tag only, not the daemon's inherited cache
settings, 128K capacity, or successful inference. No model was loaded and no
GPU admission was attempted. The live OpenCode profile also contains a
`scan2cad` MCP entry pointing to a pytest temporary directory; `opencode mcp
list` was not run against that profile.

Fresh read-only check on 2026-11-29: `opencode --version` reports v2.2.5;
`ollama show --verbose gemma4:12b-128k` reports Gemma 4 11.9B, quantization
Q4_K_M, model metadata context 262144, and minimum Ollama 0.30.9. `ollama ps`
shows no resident model. This confirms installed artifact metadata only; it
does not establish effective 128K runtime context, Q4 KV cache, placement, or
GPU admission.

### Isolated OpenCode MCP runtime probe — 2026-11-29

An isolated project profile at `C:\Users\Adam\AppData\Local\Temp\lah-opencode-mcp-isolated-20261129` overrode `scan2cad` with `disabled: true`; the live user profile was not edited. An isolated OpenCode server bound to `127.0.0.1:48731`. Authenticated `GET /api/mcp` returned HTTP 200 with `browser-mcp=connected`, `scan2cad=disabled`, and `local-ai-hub=failed` (child exit code 1). The Hub MCP stderr identified the fail-closed state guard: `refusing to delete or migrate state. Complete an offline state conversion with backup and verified record preservation before startup.` The response proves the isolated OpenCode server attempted to launch Hub MCP and that the Hub process rejected startup; it does not prove a managed AppContainer launch, successful Hub MCP initialize/tools/list, a Hub tool call, or model inference.

The isolated OpenCode server was interrupted; follow-up listener checks found ports 48731 and 11435 closed. The temporary isolated project and its disabled-server overlay remain at the path above. The live Hub database/marker and OpenCode profile remain unchanged. A verified D: backup now exists, but conversion failed because 11→12 requires the missing checkout `C:\Ostatní\WoodTycoon.worktrees\p23-on-demand-world`; no cutover occurred. A read-only inventory of the verified D: copy found 131
scoped task projections across 68 missing repository roots (5 active, 93
planned, 32 failed, 1 cancelled). The exact missing P23 path accounts for 10
tasks (9 planned, 1 cancelled). `git worktree list` for
`C:\Ostatní\WoodTycoon` lists only the main master checkout; no registered
replacement P23 worktree exists. Retiring or remapping all missing-root tasks
would affect unrelated repositories, including active tasks, so migration stays
fail-closed pending an explicit recovery mapping/policy. Live Hub tool calls,
target-model inference, and GPU admission remain unverified. Launcher remains fail-closed; full test suite remains deferred.

### Managed goal MCP task route — 2026-11-29

The managed named-pipe MCP broker now advertises `local_ai_goal` only when a
host-bound absolute repository root and goal handler exist. It accepts a fixed
task/verification action allowlist, requires OpenCode session and client
instance metadata, checks repository/session binding, and sends those actions
only to fixed Hub task or verification endpoints with host-side authorization.
OpenCode's goal controller uses this route only when the managed port-file
runtime is present; direct loopback transport remains for unmanaged use. The
launcher still has no production `ManagedAppContainerProcessSession` caller and
remains fail-closed.

Focused checks on 2026-11-29:

- `node --test tests/js/opencode_goal_pipe_setup.test.mjs plugins/opencode/local-ai-hub/index.test.js` — 14 passed.
- `node --test tests/js/opencode_goal_transport.test.mjs` — 7 passed.
- `python -m pytest tests/test_opencode_pipe_broker.py -q --tb=short --show-capture=no` — 56 passed.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no` — 1 passed. It exercises a real AppContainer pipe client and the fixed goal handler against a fake local HTTP Hub; it does not prove the installed Hub, its task store, authentic receipts, or production launcher.
- `python -m pytest tests/test_opencode_local_launcher.py -q --tb=short --show-capture=no` — 3 passed; launcher remains fail-closed.

No full suite, live Hub request, model inference, GPU admission, profile edit,
or service restart was performed. The state migration blocker remains. These
source and isolated-test results do not close live installation or E2E
acceptance.

### Managed MCP and goal lifecycle boundary — 2026-11-29

Source review found a remaining transport split. `tools/opencode_goal/transport.js`
uses direct HTTP `client.request` calls to `/api/agent-state/tasks` and
`/api/agent-state/verification` for task creation, claim, checkpoint, resume,
completion, and verification. The bounded AppContainer bridge carries only
chat/status HTTP and JSON-RPC `initialize`, `ping`, `tools/list`, and
`tools/call`; host MCP dispatch currently exposes `local_ai_status` and
optional bounded repository search, not Agent OS task mutations. The configured
goal plugin therefore has no demonstrated task/receipt route through the
managed named pipe. `tools/opencode_local.py` still returns 2 and has no
production `ManagedAppContainerProcessSession` caller. Keep it disabled.

Focused source evidence on this path:

- `node --test tests/js/opencode_pipe_mcp.test.mjs tests/js/opencode_pipe_client.test.mjs` — 6 passed.
- `python -m pytest tests/test_opencode_local_launcher.py -q --tb=short --show-capture=no` — 3 passed; all verify fail-closed launcher behavior.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — 1 passed with a fake model and test Hub, not live task APIs.
- `node --test plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_goal_cancel.test.mjs tests/js/opencode_goal_transport.test.mjs` — 28 passed.
- Focused broker MCP dispatch tests — 6 passed.

These checks prove bounded source/test behavior, not a production task/session
receipt over AppContainer IPC. Closing the gap needs a task-scoped, session-bound
pipe operation with the existing Hub lease/CAS and receipt gates; no arbitrary
HTTP relay or unrestricted tool dispatch is acceptable. The current live Hub
migration blocker remains separate and unresolved.
### Concurrent test process observed — 2026-11-29

A later process-only check found `127.0.0.1:11435` listening under Python PID
31556. Its parent is supervisor PID 48136, launched with the temporary pytest
configuration
`C:\Users\Adam\AppData\Local\Temp\pytest-of-Adam\pytest-2744\test_live_mcp_catalog_uses_fea0\enabled.toml`.
That supervisor is a child of an already-running
`python -m pytest --run-all --no-cache -q` process (PID 17064, created 11:42).
This is a separate test-owned Hub instance, not evidence that the installed
user Hub is healthy. I did not start, call, or stop it; port 11435 must not be
described as currently closed. The isolated OpenCode probe port 48731 remains
closed. No further tests were run while this external full-suite process was
present.

### Goal MCP fixed-action route coverage — 2026-11-29

Extended the focused handler test to cover all ten allowed goal actions and
their fixed task or verification endpoints, including host authorization,
session propagation, claim identity, and the project-command request ID.
`python -m pytest tests/test_opencode_pipe_broker.py::test_hub_goal_handler_uses_fixed_routes_and_host_authentication -q --tb=short --show-capture=no` — 1 passed. This remains a local fake HTTP handler test, not a live Hub task mutation or receipt.

### Acceptance refresh — 2026-11-29

Focused source checks since the previous snapshot:

- Goal controller recovery/cancellation: `node --test tests/js/opencode_goal_cancel.test.mjs` — 11 passed.
- Managed goal MCP setup, plugin, goal transport, and pipe adapter/client: `node --test tests/js/opencode_goal_pipe_setup.test.mjs plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_goal_transport.test.mjs tests/js/opencode_pipe_mcp.test.mjs tests/js/opencode_pipe_client.test.mjs` — 27 passed. Resolver ignores a fake `node.exe` first in `PATH` and pins `process.execPath`; managed pipe requests run in-process, without a child environment.
- Setup preservation, model role/context selection, and auto-route guard: `python -m pytest tests/test_setup.py::test_opencode_plugin_route_installs_goal_lifecycle_plugin_and_preserves_others tests/test_setup.py::test_opencode_goal_plugin_refuses_non_loopback_hub_endpoint tests/test_setup.py::test_opencode_plugin_route_adopts_and_exactly_rolls_back_existing_config tests/test_model_role_selection.py tests/test_opencode_gateway.py::test_auto_model_route_requires_absolute_root_and_configured_model -q --tb=short --show-capture=no` — 18 passed.
- Persisted receipt completion and session-bound verification: `python -m pytest tests/test_project_verification_rules.py::test_http_task_completion_uses_persisted_project_receipts tests/test_project_verification_rules.py::test_http_task_mutations_reject_wrong_or_missing_session_binding tests/test_agent_state_transport.py::test_http_verification_route_rejects_passed_receipt_without_evidence -q --tb=short --show-capture=no` — 3 passed.
- Shared SQLite checkpoint CAS, OpenCode task claim/resume fence, and project-command fence: `python -m pytest tests/test_agent_task_cas.py::test_checkpoint_revision_cas_is_shared_by_independent_task_stores tests/test_agent_task_query.py::test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_agent_state_transport.py::test_http_project_command_requires_current_task_attempt_fence -q --tb=short --show-capture=no` — 4 passed.
- Managed AppContainer owned-process/listener cleanup: `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_session_cancel_confirms_owned_job_empty tests/test_opencode_pipe_windows_e2e.py::test_managed_session_stops_owned_pipe_listener_before_profile_cleanup -q --tb=short --show-capture=no` — 2 passed.

Read-only runtime snapshot at 12:40 UTC: OpenCode is v2.2.5; Ollama lists
`gemma4:12b-128k`, `gemma4:12b-it-q4_K_M`, and `gemma4:12b`; `ollama ps` is
empty. RTX 5070 Ti reports 13,856 MiB free and 2,140 MiB used. Port 11434
listens; Hub port 11435 has no listener. No model was loaded, no inference or
GPU admission was attempted, and no service was started. Consequently the
current source receipts still do not prove a live Hub, real-model OpenCode
task, or authentic completion chain. The launcher remains fail-closed behind
its filesystem, network, GPU-admission, process-cleanup, and live-Hub gates.

### Managed AppContainer MCP port and in-process transport — 2026-11-29

The managed session now waits for its owned bridge to publish a valid port, then
passes only that numeric loopback port to OpenCode as `LOCAL_AI_PIPE_PORT`.
`LOCAL_AI_PIPE_NAME` and `LOCAL_AI_PIPE_SECRET` remain bridge-only. The staged
goal plugin validates the port and staged adapter path; MCP calls run through
the plugin's in-process fixed-route adapter, avoiding child-process creation
from inside AppContainer.

Focused evidence:

- `node --test tests/js/opencode_goal_pipe_setup.test.mjs plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_goal_transport.test.mjs tests/js/opencode_pipe_mcp.test.mjs tests/js/opencode_pipe_client.test.mjs` — 27 passed.
- `python -m pytest tests/test_opencode_appcontainer.py::test_session_port_is_allowed_for_opencode_but_pipe_secret_is_not tests/test_opencode_appcontainer.py::test_session_injects_verified_bridge_port_without_pipe_secret -q --tb=short --show-capture=no` — 2 passed.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no` — 1 passed. It loads the staged Hub plugin in AppContainer, exercises MCP `initialize`, `tools/list`, status, bounded repository search and task `get`/`claim` through the named pipe; Hub responses are test handlers, not the installed Hub. Node test runner uses `--preserve-symlinks` because its ESM realpath walk otherwise fails at `C:\` with `EPERM`; this does not establish behavior of the production OpenCode runtime loader.

No live Hub, OpenCode model request, authentic task receipt, GPU admission,
service restart, profile change, or full suite was run. Existing Hub state
migration and live launcher acceptance blockers remain; launcher stays
fail-closed.

### Real OpenCode goal plugin over managed pipe — 2026-11-29

The isolated Windows acceptance now stages OpenCode 2.2.5, the actual goal
plugin, its sibling Hub plugin module, and the fixed pipe adapter in the same
layout as the managed install. OpenCode loads the goal plugin in AppContainer;
its `local-ai-hub-goal` MCP initialize/tools/list requests reach the host
listener. The authenticated OpenCode API reports the unique `local-ai-goal`
command and the configured `local-ai-hub` MCP server. The command is deliberately
distinct from OpenCode's built-in `goal` command. The test invokes
`local-ai-goal status` through the session command API and receives the expected
`NO_GOAL` command error. The fake-model session calls `local_ai_status` through
the MCP server and receives a test Hub response.

Source routing review confirmed that the OpenCode chat gateway chooses only an
installed, configured local model and sends inference through the Hub scheduler.
It does not invoke Laya directly. The shared Hub pipeline applies typed Laya
model-route advice only when it has a bound task, evidence IDs, and verified
distinct route options; OpenCode's current chat request carries repository root
but no verified task/evidence binding. Laya remains advisory and deterministic
fallback remains authoritative. Targeted source checks: OpenCode plugin
`node --test plugins/opencode/local-ai-hub/index.test.js` — 12 passed;
`python -m pytest tests/test_services_laya_advisory_gate.py -q --tb=short --show-capture=no`
— 2 passed; `python -m pytest tests/test_laya_active_gateway.py -q --tb=short --show-capture=no`
— 3 passed. These do not prove live Laya recommendation consumption by an
OpenCode session.

`python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — 1 passed. This verifies the actual OpenCode 2.2.5 plugin loader and profile in an isolated AppContainer with fake Hub/model handlers. It does not verify live Hub state, real-model inference, an authentic task receipt, GPU fencing, or the production launcher path.

### Runtime recovery checkpoint — 2026-11-29

- The installed Hub supervisor was confirmed live but degraded (`hub_pid=0`, state 11 vs target 13, restart count 22). Its stderr says startup refuses the state because of unexpected existing records and requires offline conversion. With explicit operator authorization, `python tools/service.py stop` exited 0 and reported `stopped`; current status reports the supervisor owner stale and no Hub listener. OpenCode on 28894 and the Ollama listener on 11434 remain.
- Read-only SQLite inventory of both live state and the existing D: migration candidate agrees: 830 task rows, 101 scoped roots, 68 unavailable roots affecting 131 tasks. Every unavailable root is still scope v2, which contains only its historical absolute path and has no stored project/worktree identity; five affected tasks are active. The 11→12 migration correctly refuses to derive identities without those exact checkouts. No scope was remapped and no state migration was run.
- A targeted read-only Git worktree check found no registered recovery entries for the missing WoodTycoon and Home paths; Shpotify and Local AI Hub registries list other active worktrees but not the missing task roots. The expected `C:\Ostatní\Klinika`, `wishflix-middleware`, and `plugin.video.wishflix` roots are absent. This does not prove no backup exists elsewhere; it proves there is no exact registered checkout in the checked parent repositories. No worktree or directory was created.
- The legacy task `context.repository_id` cannot substitute for missing scope identity: all 699 tasks with existing roots had repository IDs different from `project_scope_id(root)`; the 131 missing-root tasks have repository IDs but empty `worktree_id` and `branch`, and none matched a project identity validated from an existing root. No identity mapping was inferred from those fields.
- A narrower correlation found 19 missing roots / 50 tasks whose caller-supplied `repository_id` occurs with one existing project ID; 49 roots / 81 tasks are ambiguous or unmatched. The task-create HTTP route accepts that context field independently of `repo_root`, so even the unique correlations are not authoritative enough to rewrite durable task scope. No migration mapping was applied.
- The two preserved repository-local `.state.migration-*` directories contain only `work/models` and `work/openvino-cache`, not state databases or migration backups. The D: candidate marker remains version 11. They do not supply the missing task checkouts or a migrated state.
- The stop set `state/service.disabled`; startup remains intentionally withheld until a safe migration is possible. Current `local_ai_*` MCP tools are unavailable in this Codex schema, so no Hub task/verification receipt was recorded.
- Fresh focused checks on WIP commit `5251103f`: Node plugin/pipe suite **27 passed**; AppContainer session port/secret tests **2 passed**; managed named-pipe MCP E2E **1 passed**; actual OpenCode loader plus owned-process/listener cleanup **3 passed**; setup/model/context routing **18 passed**; task CAS/session fence/persisted receipt **7 passed**. All AppContainer E2E handlers used isolated test Hub/model responses, not the installed Hub or real inference. Full suite was not run.
- Additional targeted guards passed: launcher **3 passed** and Laya advisory/model gateway **5 passed**. Exact commands and results from this turn:
  - `node --test tests/js/opencode_goal_pipe_setup.test.mjs plugins/opencode/local-ai-hub/index.test.js tests/js/opencode_goal_transport.test.mjs tests/js/opencode_pipe_mcp.test.mjs tests/js/opencode_pipe_client.test.mjs` — 27 passed.
  - `python -m pytest tests/test_opencode_appcontainer.py::test_session_port_is_allowed_for_opencode_but_pipe_secret_is_not tests/test_opencode_appcontainer.py::test_session_injects_verified_bridge_port_without_pipe_secret -q --tb=short --show-capture=no` — 2 passed.
  - `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler -q --tb=short --show-capture=no` — 1 passed.
  - `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_session_cancel_confirms_owned_job_empty tests/test_opencode_pipe_windows_e2e.py::test_managed_session_stops_owned_pipe_listener_before_profile_cleanup -q --tb=short --show-capture=no` — 3 passed.
  - `python -m pytest tests/test_setup.py::test_opencode_plugin_route_installs_goal_lifecycle_plugin_and_preserves_others tests/test_setup.py::test_opencode_goal_plugin_refuses_non_loopback_hub_endpoint tests/test_setup.py::test_opencode_plugin_route_adopts_and_exactly_rolls_back_existing_config tests/test_model_role_selection.py tests/test_opencode_gateway.py::test_auto_model_route_requires_absolute_root_and_configured_model -q --tb=short --show-capture=no` — 18 passed.
  - `python -m pytest tests/test_agent_task_cas.py::test_checkpoint_revision_cas_is_shared_by_independent_task_stores tests/test_agent_task_query.py::test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_agent_state_transport.py::test_http_project_command_requires_current_task_attempt_fence tests/test_project_verification_rules.py::test_http_task_completion_uses_persisted_project_receipts tests/test_project_verification_rules.py::test_http_task_mutations_reject_wrong_or_missing_session_binding tests/test_agent_state_transport.py::test_http_verification_route_rejects_passed_receipt_without_evidence -q --tb=short --show-capture=no` — 7 passed.
  - `python -m pytest tests/test_opencode_local_launcher.py -q --tb=short --show-capture=no` — 3 passed.
  - `python -m pytest tests/test_services_laya_advisory_gate.py tests/test_laya_active_gateway.py -q --tb=short --show-capture=no` — 5 passed.
- Restart is deferred until the exact historical checkouts are restored or an operator-approved migration design can preserve their identity. The active AppContainer and MCP evidence remains isolated/fake-handler coverage; GPU admission, live Hub receipts and real-model OpenCode inference remain unverified. Keep the managed launcher fail-closed.

### Migration source recheck — 2026-11-29

- At recheck, `service.py status` returned a stale `degraded` snapshot (recorded PID 50796, 22 restarts); that response alone did not establish process liveness. The supported `python tools/service.py stop` command returned `stopped`; afterward PID 50796 was absent and port 11435 had no listener. `state/service.disabled` remains present. Do not restart before migration is safe.
- The exact failing checkout `C:\Ostatní\WoodTycoon.worktrees\p23-on-demand-world` remains absent. Its expected parent is empty; `C:\Ostatní\WoodTycoon` has only its master worktree and no matching local ref. Read-only `git ls-remote --heads origin` found no `p23` or `on-demand-world` ref. No remote fetch, checkout creation, or task-scope rewrite was performed.
- Read-only inspection of the retained D: backup found the same 830 task projections, 25,448 events, 1,990 cursors, and 575 task streams without projections as the source copy. Its two nested RAG recovery databases are empty. This backup therefore does not supply the missing task projections.

### Focused GPU lease verification — 2026-11-29

`python -m pytest tests/test_gpu_capacity_lease.py -q --tb=short
--show-capture=no` — 18 passed. These source tests use temporary reservation
state and mocked runner probes; they do not establish live GPU admission,
exclusive ownership, VRAM capacity, or inference.

### Live AppContainer MCP status acceptance — 2026-11-30

- `LOCAL_AI_HUB_OPENCODE_LIVE_STATUS=1; LOCAL_AI_HUB_OPENCODE_LIVE_STATUS_PORT=11435; python -m pytest tests/test_opencode_pipe_windows_e2e.py -k mcp_reads_live_hub_status_without_autostart -q --tb=short --show-capture=no` — **1 passed**. The staged OpenCode MCP plugin ran inside a managed Windows AppContainer, completed `initialize` and `tools/list`, then called the real `local_ai_status` handler over the named pipe. Its host `HubClient` used `auto_start=False`; the client status route is GET `/api/live/status?light=1&scope=process&detail=brief`. No task mutation, model inference, profile edit, or service restart occurred.
- The opt-in test requires `LOCAL_AI_HUB_OPENCODE_LIVE_STATUS=1`; the default suite cannot reach the live Hub. It proves the isolated plugin/pipe/status path only. It does not prove the installed OpenCode process, a real project task lifecycle/receipt, workspace ACL, model routing, or GPU admission.
- The live Hub supervisor was separately observed `running` (PID 96248; Hub PID 82240). `local_ai_status` reports version 8.2.1 and `vram_pressure=unknown`; no inference was attempted.
- Fresh read-only hardware snapshot: RTX 5070 Ti 16,303 MiB total, 3,271 MiB used, 12,725 MiB free, 8% utilization. The Hub still reports `vram_pressure=unknown`. GPU reservation status shows an expired idle reservation and active capacity lease `scheduler-job:65` requesting 6,096,900,060 bytes; its owner process PID 96344 remains alive, so the lease was not released. No inference ran.
- Indexed `local_ai_repo(action="review_diff")` was accepted asynchronously, then reached terminal `outcome_unknown` (job `fb1b601e05fa4546b35a9fa375106108`): configured `qwen2.5-coder:7b-instruct-q4_K_M` and `qwen3.5:9b-q4_K_M` are absent from Ollama (HTTP 404). Result was inspected once; no retry. This is a tooling/model-route failure, not a code-review pass.
- Root cause for earlier Agent OS `task_create` failures was local to this WIP worktree: `.local-ai-hub/project.json` was absent, while its shared Git project ID already matched master (`19dc1999-ce4c-40ba-aa9e-a7fd207faeba`). The supported `hubctl.py knowledge init --root <worktree> --project-id <same-id> --knowledge-mode shared --operation-id opencode-max-worktree-project-bootstrap-20261130 --apply --json` created the matching manifest. No missing historical checkout was consulted or rewritten.
- After bootstrap, Agent OS task `opencode-max-integration-20261130` was created and transitioned to `active`; its project root is this WIP checkout. It is not yet bound to an OpenCode session and has no verification receipts. The ignored local knowledge journal and generated `.local-ai-hub/agent-os/` projection remain in the checkout; do not delete them.

### Managed OpenCode live Hub status — 2026-11-30

- `$env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS='1'; $env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS_PORT='11435'; python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — **1 passed in 6.50s**. The installed OpenCode 2.2.5 executable ran in a managed AppContainer with isolated XDG/config/state directories, loaded the Hub MCP plugin, completed MCP initialization and tool listing, and called the real Hub `local_ai_status` handler over the named-pipe bridge. The test confirms the actual MCP `tools/call` response carried the same Hub version returned by `HubClient(auto_start=False)`. A fake OpenAI-compatible provider supplied the tool call; no model inference occurred.
- The isolated test session cleaned up its processes and staging directory. This does not prove production launcher invocation, production network-denial policy, project workspace grant/cleanup, task/session binding, verification receipts, Gemma placement/context/KV cache, or GPU admission. The managed launcher remains fail-closed.
- Workspace-boundary source review: `ManagedAppContainerProcessSession.create()` grants only its disposable private staging directory through `grant_staged_workspace_access()`. That helper sets a protected DACL for SYSTEM, the current owner, and the session AppContainer SID; it has no snapshot/restore path for an existing checkout tree. Reusing it on a project directory would replace that directory's ACL, so production workspace access needs a separate reversible design and cleanup proof.

### Private project workspace snapshot — 2026-11-30

- `ManagedAppContainerProcessSession.prepare_workspace()` now copies tracked files and non-ignored untracked files into a standalone Git repository under the already-protected stage. It does not change source ACLs, retain Git remotes, use alternates, or create hardlinks. Symlinks, reparse points, submodules, and unresolved conflicts fail closed. Git runs with an isolated global config, system config disabled, and an empty template directory.
- OpenCode children start in the private project directory after preparation. `session.export_workspace_patch()` refuses export while children remain live or uncertain; export also refuses if source files/path inventory no longer match the snapshot. Export produces a patch only; production launcher does not yet deliver/apply it.
- Final targeted command: `$env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS='1'; $env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS_PORT='11435'; python -m pytest tests/test_opencode_local_launcher.py tests/test_opencode_workspace_snapshot.py tests/test_opencode_appcontainer.py tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_opencode_mcp_reads_live_hub_status_without_autostart -q --tb=short --show-capture=no` — **15 passed, 2 skipped**. Skips: OS unavailable directory symlink creation and a Windows-native-only case. This target verifies the staged plugin's private cwd and real Hub status call.
- `$env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS='1'; $env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS_PORT='11435'; python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — **1 passed in 4.97s**. Installed OpenCode 2.2.5 ran inside the managed AppContainer from the private Git-backed project snapshot, loaded the Hub plugin, completed MCP initialization/tools listing, and called real Hub status over the named pipe. After stopping session children, the test exported a guarded workspace patch. A fake OpenAI-compatible provider supplied the tool call; no model inference occurred.

### Task plan sync failure mapping — 2026-11-30

- Task writes commit before projecting their checkpoint into the bound project plan. A projection failure now raises `TaskPlanCheckpointSyncError`; the HTTP task route returns `error_code=task_plan_checkpoint_sync_failed`, `mutation_applied=true`, `retryable=false`, and `reconciliation_required=true`. Callers must reconcile the plan before retrying. The historical live `task_resume` 500 body is unavailable, so its cause remains unknown.
- Focused lifecycle tests: `python -m pytest tests/test_agent_task_query.py::test_http_task_resume_reports_persisted_update_when_plan_sync_fails tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_project_verification_rules.py::test_http_task_mutations_reject_wrong_or_missing_session_binding tests/test_project_verification_rules.py::test_http_task_completion_uses_persisted_project_receipts -q --tb=short --show-capture=no` — **4 passed**. The regression injects a plan projection failure and confirms the task mutation persisted while the response forbids retry.
- After strengthening that regression to assert task identity, terminality, and reconciliation flags, `python -m pytest tests/test_agent_task_query.py::test_http_task_resume_reports_persisted_update_when_plan_sync_fails -q --tb=short --show-capture=no` — **1 passed in 8.35s**.
- Focused OpenCode lifecycle/pipe tests: `node --test tests/js/opencode_goal_cancel.test.mjs tests/js/opencode_goal_transport.test.mjs tests/js/opencode_pipe_client.test.mjs tests/js/opencode_pipe_mcp.test.mjs` — **24 passed**. Launcher/workspace/AppContainer targeted tests — **14 passed, 3 skipped** (OS symlink capability and Windows-only/live-acceptance selectors). Live managed OpenCode status E2E — **1 passed**; it proves status transport only, not task receipts or model inference.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_cannot_bypass_named_pipe_with_loopback_tcp -q --tb=short --show-capture=no` — **1 passed**. Managed AppContainer Node process could not connect to a host `127.0.0.1` listener, so direct loopback TCP cannot bypass the named pipe in this test. External egress and production launcher policy remain unverified.
- The managed AppContainer OpenCode E2E routes `local_ai_goal` `get`, `claim`, and `resume` through the real `make_hub_goal_handler`, isolated `LocalAIHTTPServer`, and temporary `LocalAIApp`/`TaskStore`. It verifies session binding, claim fencing, durable `active` state after injected plan-sync failure, and typed `mutation_applied=true` / `outcome_unknown=false` response. With live-status mode enabled, OpenCode 2.2.5 also reads the existing Hub through `HubClient(auto_start=False)`. **1 passed in 12.85s**. Production task receipts and cancel/completion/native-receipt flow remain unverified.
- The pipe broker now preserves explicit post-commit HTTP 500 mutation outcome; it defaults to unknown only when the Hub response omits a boolean `mutation_applied`. RED reproduced unsafe relabeling. Broker regression and fixed-route test: **2 passed**. Production verification receipts remain unverified.
- Current GPU reservation evidence shows one expired idle reservation and three blocking scheduler capacity leases; no candidate-bound Gemma inference ran. Launcher remains fail-closed pending task/session receipts, external egress policy, production cleanup, and GPU admission evidence.
- Launcher remains fail-closed: production network denial, task/session receipt path, patch delivery, full process cleanup, and candidate-bound GPU admission remain unverified. Current status reports `vram_pressure=unknown`; no model inference ran.

### Managed repository search and task lifecycle — 2026-11-30

- OpenCode setup/config source tests: `python -m pytest tests/test_setup.py -k opencode -q --tb=short --show-capture=no` — **20 passed, 91 deselected**. They cover isolated config merge, plugin/provider/agent setup and rollback branches; no live user profile was changed or activated.
- Expanded the managed OpenCode/AppContainer MCP E2E to expose only bounded lexical `local_ai_repo(search)` alongside status and task lifecycle. With live-status mode enabled, the host-side pipe handler called the actual Hub MCP repository action for the test's pinned Hub source checkout (not the temporary OpenCode project workspace); its result returned `success=true` and that fixed root. The same session exercised `get`, `claim`, `resume`, receipt-gated `complete` denial, and `cancel` through the isolated temporary TaskStore. Completion stayed denied because the required receipt was absent; the renewed attempt fence remained usable for cancellation.
- Exact successful command: `$env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS='1'; python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — **1 passed in 19.92s**. OpenCode 2.2.5 ran in the managed AppContainer with a fake provider; no model inference occurred. Default isolated mode also passed once (**1 passed in 11.97s**) with test status/repository handlers.
- Later live reruns intermittently failed with Node `socket hang up`/host `BrokenPipeError`. One stopped after MCP `tools/list` without reaching the host dispatcher; another reached the task completion call before the pipe closed. The latest run completed the raw probe, OpenCode 2.2.5 loaded the same three MCP tools, then `local_ai_status` failed as `Managed MCP request failed`; host received no corresponding tool call and the client timed out after 30s. The test reuses one AppContainer pipe session for raw probe followed by OpenCode, so this does not yet isolate a production-only defect. Treat repeated-session transport as NOT VERIFIED; retain failure logs and split or simplify the harness before further retries.
- A fresh attempt then switched the real OpenCode 2.2.5 fake-model request to `local_ai_repo(search)`. It exposed a source-backed compatibility defect: native OpenCode MCP metadata includes `ai.opencode/sessionID` and `progressToken`, but not the plugin-generated `clientInstanceID`, so the broker rejected the read-only search before calling Hub. The broker now requires the session ID, accepts only the known client ID/progress-token metadata keys, validates a client ID when present and bounds progress tokens; goal/task lifecycle validation is unchanged. RED proved rejection before the fix; focused broker checks now pass **3/3**.
- Current real OpenCode CLI/AppContainer/live-Hub E2E: `$env:LOCAL_AI_HUB_OPENCODE_LIVE_STATUS='1'; python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — **1 passed in 19.20s**. OpenCode invoked `local_ai_repo(search)` through the managed MCP named pipe and real `HubClient(auto_start=False)`; the response returned the test-pinned Hub source root, not the temporary project root. The E2E also completed isolated task get/claim/resume, denied completion without a receipt, cancelled the task and removed its stage. The provider was a fake test endpoint; no model inference ran. One post-fix success does not establish repeated-session reliability.
- A second post-fix run passed the same live CLI E2E in **16.51s**. Between these passes, one repeat timed out after MCP `tools/list`: OpenCode logged `Managed MCP request failed`, and no `local_ai_repo` call reached the host dispatcher. Timeout diagnostics now include bounded pipe request/read-failure state. Treat the live tool path as functionally demonstrated but transport reliability as NOT VERIFIED until isolated from the broader reused test session.
- The live E2E now skips its unrelated preflight status/socket/fake-provider bridge requests; those remain covered in default offline mode. Two fresh isolated live CLI calls passed (**24.64s**, **19.28s**). A preflight-heavy run had previously timed out after `tools/list`; the two passes do not prove general transport reliability or production egress policy.
- Final focused source checks: `python -m pytest tests/test_opencode_pipe_broker.py -q --tb=short --show-capture=no` — **62 passed**; `node --test tests/js/opencode_pipe_client.test.mjs tests/js/opencode_pipe_mcp.test.mjs` — **6 passed**; `py_compile` for the changed broker/E2E files and `git diff --check` passed. No full suite or model inference ran.
- The real repository callback is injected by this E2E fixture; `tools/opencode_local.py` still has no production launcher caller and `_run_managed` remains fail-closed. This does not prove installed launcher configuration, external egress denial, production patch delivery, command receipts, or cleanup.
- Fresh live snapshots disagree: top-level `local_ai_status` reported `gpu_admission_state=available`, while the managed MCP status response reported `unknown`; `gpu_reservation_status` also showed an expired idle reservation not reaped and three blocking scheduler leases. No inference or lease release was attempted.
- The older 2026-11-29 stopped-service note is superseded by this turn's read-only `python tools/service.py status`: supervisor and Hub report `running`/`hub_ready=true`; ports 11435 and 28894 listen; `state/service.disabled` is absent. The serving processes use `C:\Users\Adam\.local-ai-hub`; this turn did not restart them or migrate their state. Missing historical project checkouts did not prevent the current Hub process from running.

### Managed project-command receipt through the MCP pipe — 2026-11-30

- The managed AppContainer E2E now covers a second task with its own session binding: `get` → `claim` → `resume` → configured `project_command` → task completion. The disposable project defines one pytest-backed verification alias; the command checks its staged README, and the isolated Hub records the authentic task receipt before accepting completion. The same test retains the separate unknown-resume reconciliation and cancellation case.
- The first RED run found that `make_hub_goal_handler` forwarded `request_id` in the JSON body even though the HTTP route accepts it only as `X-LocalAI-Request-ID`. The bounded handler now removes the duplicate body field while preserving the header and attempt fence. A focused broker regression asserts this contract.
- `python -m pytest tests/test_opencode_pipe_broker.py::test_hub_goal_handler_uses_fixed_routes_and_host_authentication -q --tb=short --show-capture=no` — **1 passed**; full focused broker file — **62 passed**.
- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary -q --tb=short --show-capture=no` — **1 passed in 18.18s**. It runs OpenCode 2.2.5 in the managed AppContainer with a fake model provider and a temporary LocalAIApp/TaskStore. This proves the isolated named-pipe task/receipt path, not production launcher use, persistent live task receipts, or real-model inference.
- Full suite, live profile changes, model inference and service restart were not performed. Production launcher remains fail-closed pending egress, patch delivery/apply, process cleanup and fresh GPU admission evidence.

### AppContainer outbound TCP boundary — 2026-11-30

- `python -m pytest tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_cannot_bypass_named_pipe_with_direct_tcp -q --tb=short --show-capture=no` — **1 passed in 4.76s**. The host first connects to a listener on its non-loopback IPv4 address; the managed AppContainer then cannot connect to that address or a loopback listener.
- This establishes denial for the tested same-host TCP endpoints and the existing managed pipe remains the tested transport. It does not prove public DNS/HTTPS egress policy or the production launcher path.

### Resume binding correction and current blockers — 2026-11-30

- The missing `C:\Ostatní\WoodTycoon.worktrees\p23-on-demand-world` checkout is **not a gate** for this OpenCode integration or for the currently running Hub. No restore, fetch, or task-scope rewrite was needed.
- Fixed the session-bound `task_resume` MCP path in this checkout: `local_ai_coord` now accepts and forwards `expected_binding`, `expected_root`, `expected_criteria`, and `idempotency_key`; the HTTP/TaskStore path checks exact owner, goal, session, root, and criteria and rejects missing fields or stale roots. The task tool schema documents the required values.
- RED reproduced the MCP schema rejection for `expected_binding`. Final targeted command: `python -m pytest tests/test_agent_task_query.py::test_opencode_mcp_resume_round_trips_through_hub_with_session_fence tests/test_agent_task_query.py::test_http_task_resume_reports_persisted_update_when_plan_sync_fails tests/test_agent_tasks.py -k resume -q --tb=short --show-capture=no` — **5 passed, 62 deselected**. Cases cover missing binding, wrong owner, stale root, and valid resume. Full suite remains deferred.
- The existing Agent OS task had no session binding. Authorized `task_repair_session` bound task `opencode-max-integration-20261130` to this Codex chat; corrected `task_resume` then returned success. `plan_bind_task` returned terminal 400 because its eight plan criteria do not match the six Agent OS contract criteria. No plan criteria or task contract were weakened or rewritten; plan binding remains blocked on a supported contract-alignment operation.
- Current read-only readiness: OpenCode **2.2.5**; Ollama has `gemma4:12b-it-q4_K_M` and `gemma4:12b-128k` installed (8.0 GB each); Hub is online, GPU admission says `available`, reservation is `free`, `nvidia-smi` reports 9,743 MiB free, but Hub `vram_pressure=unknown`. No model was loaded or inference run. No candidate-bound 128k/Q4-KV capacity receipt exists.
- Indexed semantic `review_diff` terminated with HTTP 404 because configured Qwen review models are absent. Deterministic source/diff review and focused tests were used; no model-review pass is claimed.
- Production launcher remains fail-closed. Production AppContainer caller, public DNS/HTTPS denial, patch delivery/apply, persistent Hub task receipts, and real Gemma/GPU acceptance are still unverified.
# Checkpoint: zbývající integrace (2026-11-30)

Tento rozpracovaný checkout není produkční instalace. Autoritativní úkol je
`task_opencode_max_integration` v plánu `plan_4fc62af31642`; požadavky jsou ve
specifikaci `docs/superpowers/specs/2026-11-25-opencode-max-integration.md`.
Práce je pozastavena. Launcher ponechat fail-closed až do skutečné akceptace.

## Zbývá dokončit

1. Sladit implementaci a zachovat všechny změny v obou checkoutech. Tento
   worktree používá SHA-256 revizi checkpointu, běžící master používá číselné
   `updated_at`. OpenCode checkpoint posílá binding, root a kritéria; ověřit
   jejich atomickou kontrolu u skutečného cílového serveru. Ověřit i obnovu
   po neznámém výsledku, konkurenční procesy a nepovolený session/owner/root.
2. Dokončit podporovanou spravovanou instalaci konfigurace, MCP, pluginů,
   agentů a příkazů v izolovaném profilu včetně přesného rollbacku. Ověřit
   produkční cestu launcheru, ne pouze globální profil nebo testovací fixture.
3. Dokázat celý skutečný OpenCode průchod: repo evidence, úkol/session, claim,
   checkpoint, resume, cancel, příkaz, autentické receipts a completion přes
   kontrolu Hubu. Fixture callback a falešný model nejsou důkaz tohoto průchodu.
4. Ověřit skutečnou Gemmu 4 12B Q4_K_M a routing přes Hub, respektování ruční
   volby a nepřítomnost nechtěného fallbacku. Změřit efektivní context 128k a
   Q4 KV cache až po ověření kapacity konkrétního běhu.
5. Dokázat společnou atomickou GPU admission a fencing Hubu a OpenCode včetně
   souběhu, ukončení procesu a bezpečného uvolnění. Neznámá kapacita musí
   zůstat fail-closed; nesyntetizovat kapacitní receipts.
6. Dokončit a živě ověřit AppContainer, filesystem a ochranu proti junctionům,
   proměnné prostředí, secrets, síťové hranice, předání patchů a cleanup všech
   potomků. Ověřit reálný produkční launcher a jeho chybové stavy.
7. Provést cílené testy změn, po dokončení celé implementace širší schválenou
   sadu; připojit autentické receipts ke každému kritériu a teprve poté označit
   úkol za dokončený. Neshoda kritérií plánu a Agent OS task kontraktu vyžaduje
   podporované sjednocení, nikoli odstranění kritérií.

## Dosud zjištěno

- Izolovaný managed AppContainer/OpenCode test prošel s reálným Hub status a
  repo search přes named pipe; provider modelu byl testovací. To nedokazuje
  reálnou inferenci ani aktivaci produkčního launcheru.
- Živý checkpoint byl uložen pomocí přesné číselné revize z MCP textu
  (`req_f47ef9cd7456`). `structuredContent` na hranici klienta číselnou hodnotu
  zaokrouhlilo a dva předchozí zápisy správně selhaly s 409. Nedosazovat
  odhadovanou revizi; sjednotit typ a přenos CAS.
- Cílené testy pipe, OpenCode goal transportu a CAS prošly v pracovním checkoutu;
  neprokazují kompatibilitu s odlišným běžícím masterem. Úplná sada ani živá
  model/GPU akceptace dosud neproběhly.

## Doplňující konkrétní kroky podle implementačního plánu

- Zmapovat každou V2 integrační plochu k setupu, diagnostice, rollbacku a testu;
  ověřit konfliktní či vadný config, zachování cizích položek a odstranění jen
  vlastních položek. Stavy generated/configured/installed/trusted/connected/
  visible/runtime-verified hlásit samostatně. Pluginy automaticky nedůvěřovat.
- Ověřit aktivní model a vlastníka Ollamy, alias `gemma4:12b-128k`, přednost
  výslovné volby, odmítnutí nepodporovaného aliasu, lokální režim a deterministický
  fallback. Na stejné přijaté cestě ověřit context, typ cache, rezidentní model
  a VRAM; u živého běhu zaznamenat i rychlost tokenů a identitu procesu.
- Ověřit fence pro každý modelový požadavek při souběhu, odpojení, zkrácené
  odpovědi a neznámém výsledku. Rezervaci uvolnit až po ověření bezpečného stavu.
- Lifecycle otestovat mezi samostatnými procesy včetně opakovaných událostí,
  obnovy po neznámém výsledku a neshody task/session. Průzkum bez úkolu musí
  zůstat možný. Příkazy omezit na nakonfigurované aliasy, uložit request ID před
  spuštěním a přijímat pouze autentické receipts navázané na projekt a session.
- V reálném modelovém úkolu provést nejprve záměrně neúspěšné ověření, které
  nesmí úkol dokončit, a pak úspěšné ověření umožňující receipt-gated completion.
- U produkčního sandboxu ověřit také impersonaci named pipe, libovolné lokální
  TCP, DNS a HTTPS, přerušení procesu, Windows Job a odstranění testovacího
  workaroundu `taskkill`. Zajistit provoz vlastního interního IPC OpenCode.
- Zaznamenat zvlášť skutečnou instalaci, stav viditelnosti MCP v UI/CLI, model,
  task, GPU a sandbox s aktuálními identitami důkazů. Existující plán úkolu
  používat jako autoritativní seznam; historické části tohoto dokumentu jsou
  časové záznamy, nikoli aktuální stav služby.
- Související plánový úkol `task_endpoint_routing` má vlastní širší rozsah:
  živé handshake jednotlivých providerů a skutečnou spotřebu doporučení Laya.
  Jeho statické testy samy neprokazují živé chování; nedokončení ostatních
  providerů nelze zaměňovat za stav samotného OpenCode.

Poznámka k předchozím důkazům: dne 2026-11-26 proběhl izolovaný běh skutečné
Gemmy s Code Mode a výsledkem Hub repository search (`req_e988cc7121ac`). Tento
historický běh neprokazuje aktuální instalaci, 128k/Q4 KV, GPU fencing ani
kompletní modelový lifecycle. Od té doby finální živá akceptace neproběhla.

## Detailní předání: otevřené závislosti a důkazy

Tento seznam rozvádí všech devět akceptačních kritérií výše uvedené specifikace
a šest etap jejího implementačního plánu. Položka je otevřená, pokud k aktuální
integrované verzi chybí důkaz; existující implementaci proto nejprve porovnat
se zdrojem a testy, nikoli ji automaticky přepisovat.

1. **Sjednocení zdrojů a checkoutů.** Tento commit je na větvi
   `codex/opencode-max-integration-wip-2026-11-29`. Živá služba při posledním
   ověření běžela z `C:\Users\Adam\.local-ai-hub` na `master`, který obsahoval
   vlastní nezapsané změny. Před integrací znovu zjistit HEAD, status, diff,
   původ a souběžné vlastníky obou checkoutů. Sloučit nebo převzít jednotlivé
   změny s porozuměním jejich překryvům; zachovat tracked i untracked obsah.
   Cílový master po integraci samostatně otestovat. Snapshot v této větvi ani
   historický výsledek z jiného checkoutu neprokazuje nasazení.
2. **Konkrétní checkpoint CAS.** Běžící master při posledním ověření očekával
   číslo odvozené od `updated_at`, zatímco tento worktree používá SHA-256
   checkpointu. Implementace musí zvolit jediný přesný kontrakt pro TaskStore,
   HTTP, MCP, pipe a goal controller. Worktree controller nyní předává goal,
   session, root a kritéria; ověřit, že je pipe i server skutečně vynucují při
   samotné mutaci, včetně ownera a aktivního fence. Otestovat souběžné i stale
   zápisy, opakovaný idempotency key, heartbeat mezi čtením a zápisem, ztracenou
   odpověď a restart jiného procesu. Číselná revize se při předchozím průchodu
   přes klientské `structuredContent` zaokrouhlila; nezakládat CAS na hodnotě,
   jejíž přesnost transport nezaručuje. Pokud task zápis prošel a synchronizace
   plánu selhala, respektovat `mutation_applied` a stav nejprve reconciliovat.
3. **MCP a profil.** Ověřit generování podle živé capability schema a aktivního
   profilu, vyloučení zakázaných akcí a rozsah nástrojů s oprávněním hostitele.
   Porovnat skutečnou registraci JSON/JSONC a pluginů, nainstalovaný izolovaný
   profil, důvěru, připojení a viditelnost v reálném klientu. Ověřit preview,
   vlastníky položek, konflikt/malformed vstup, odstranění a přesný rollback.
   Předchozí globální `mcp list` ani `generated/opencode-mcp.json` samy
   nedokazují instalaci spravovaného profilu. Nepovolovat plugin automaticky.
4. **Spolehlivost pipe.** Některé dřívější opakované AppContainer E2E běhy po
   `tools/list` skončily timeoutem nebo `socket hang up`; následné izolované
   běhy prošly. Izolovat příčinu, prověřit více následných sezení, přerušení,
   limity zpráv, timeout, autentizaci klienta, impersonaci a cleanup. Prokázat
   skutečný production handler a správný projektový root; fixture callback,
   připnutý root Hubu ani jediný úspěšný běh nedokazují celkovou spolehlivost.
5. **Session a receipts.** Prokázat create/bind, pause, checkpoint, resume,
   cancel, idempotenci, fence a cross-process recovery s opravdovou session.
   Omezit příkazy na schválené aliasy, uložit request ID před spuštěním,
   zabránit dvojímu spuštění při neznámém výsledku a prokázat trvalé receipts
   v cílovém Hubu se správným projektem, revizí, task a session. Neúspěšné
   ověření nesmí povolit completion; úspěšné musí projít skutečnou Hub gate.
   Nedávat modelu ani Laya pravomoc měnit oprávnění nebo schvalovat receipts.
   Sladit osm kritérií plánu a šest kritérií Agent OS task kontraktu podporovaným
   API před `plan_bind_task`; nepřepisovat task storage ani nesnižovat kritéria.
6. **Model a GPU.** Z čerstvé inventury a konfigurace zjistit skutečný model,
   endpoint, cache a context. Prověřit všechny OpenCode modelové vstupy včetně
   agentů/subagentů proti jedné Hub admission; explicitní výběr uživatele musí
   mít přednost a skrytý cloud ani duplicitní lokální endpoint nesmí vzniknout.
   Při skutečné inferenci zaznamenat efektivní context, KV cache, tokeny/s,
   VRAM, identitu procesu a konkrétní admission receipt. Prokázat souběh,
   přerušení, neznámý výsledek, smrt vlastníka a uvolnění lease; pokud kapacita
   nebo ukončení nejsou potvrzené, ponechat blokaci. Nastavení 128k a Q4
   samo o sobě není důkaz, že je server skutečně použil nebo že se vejde.
7. **Workspace a produkční sandbox.** Dokončit použití omezeného workspace,
   autorizované čtení a zápis, detekci reparse/junction změn a bezpečný export,
   předání i aplikaci patchů při mezitím změněném zdroji. Neaplikovat ACL
   stagingu přímo na uživatelův checkout. Zapojit skutečného volajícího
   `SandboxSession`, identitu AppContaineru, omezený broker a Windows Job;
   odstranit testovací závislost na `taskkill` teprve po důkazu úklidu pouze
   vlastního stromu procesů. Prokázat blokování nepovolených souborů, inherited
   secrets, host loopback, jiných TCP, DNS a HTTPS při funkčním interním IPC.
   Zakázat automatické stahování katalogů a aktualizací ve spravovaném profilu.
8. **Soukromí a stav.** Ověřit, že se prompty, transkripty a zdroj standardně
   neukládají, secrets se neredukují jen v zobrazení a receipts nesou pouze
   nutné omezené údaje. Odlišit skutečná oprávnění hostitele od návrhů modelu.
   U všech diagnostik zachovat neznámý stav a konkrétní důvod místo tvrzení o
   úspěchu. Prověřit veřejné příkazy obnovy a zachování konfigurace uživatele.
9. **Závěrečné ověření a předání.** Spouštět cílené testy během změn; úplnou
   sadu až po dokončení implementace podle výslovného pokynu uživatele a pravidel
   repozitáře. Před aktivací získat aktuální výsledky reálné instalace, OpenCode
   UI/CLI a repo toolu, modelu, lifecycle/receipts, GPU a sandboxu samostatně.
   Uložit přesné příkazy, výsledky, identitu kandidáta a hranice důkazů. Teprve
   po splnění všech kritérií ověřit a uzavřít Agent OS task i plán. Při chybějící
   podmínce zachovat konkrétní blocker a launcher fail-closed.

## Earlier source details retained from HEAD (`cf7ca460`)

These date-bound notes appeared in the HEAD version and were replaced or omitted in the incoming snapshot. They are retained as historical observations, not current runtime evidence.

### OpenCode profile and MCP catalogue note — 2026-11-27

The generator writes a generic MCP manifest at `generated/mcp-servers.json`;
it does not write `generated/opencode-mcp.json`. OpenCode setup writes its
native stdio server directly to the profile key
`mcp.servers.local-ai-hub`, preserving other servers. The managed AppContainer
launcher uses its named-pipe bridge and does not consume that generated file;
`opencode_local.py --diagnostics` now reports the manifest as `not_required`.
A read-only profile inspection on 2026-11-27 found `local-ai-hub` in both
`opencode.json` and `opencode.jsonc`; the JSONC file also contains
`browser-mcp`, while JSON contains `scan2cad`. This duplicate cross-file entry
was left untouched. Static configuration does not prove which file OpenCode
loads or that the server is connected. The extension plugin leaves MCP
transport to OpenCode's native client in this mode, while retaining its
context, post-edit and permission hooks. It uses Code Mode so the full Hub
catalog is not injected into every prompt. The older isolated plugin-adapter run failed during MCP initialization;
direct JSON-RPC against that server returned its complete catalog (about
498 KB). OpenCode 2.2.5's native client then timed out on that catalog, so the
OpenCode profile now advertises compact action schemas while keeping Hub-side
argument validation authoritative. The profile catalog is about 50 KB. A
native-server run connected and OpenCode logged all seven Hub tools. The real
Qwen 3.5 9B model run did not invoke the permitted status action: it requested
an unavailable `goal_verify` tool and ended with an HTTP 400 malformed-object
error. This proves the native MCP handshake, not a successful model tool call.

### Gemma model metadata and KV configuration note — 2026-11-25

Fresh runtime evidence on 2026-11-25: installed `gemma4:12b-128k` metadata
reports Gemma 4 11.9B, `Q4_K_M`, model context 262144 and configured `num_ctx`
131072. The 2026-11-25 status displayed Flash Attention and
`kv_cache_type=q4_0`, but those fields reflected Hub launch configuration, not
a live Ollama environment read. Current status labels KV as
`kv_cache_type_configured=q4_0` with `kv_cache_type_runtime_verified=false`;
the active server's cache type remains unverified. Gemma was not in the active
Hub model roles at that snapshot.

### Runtime MCP connection and profile snapshot — 2026-11-26/27

### Runtime MCP connection and current profile — 2026-11-26

A new profile isolated OpenCode's XDG config, data, cache, state, and database
under one disposable directory. `debug config` read the V2 `mcp.servers`
definition there, but `--standalone mcp list` still reported no servers. A
non-standalone list attempt tried to start another managed server on port 28894
and failed because the user's existing service owns that port; the service was
not changed.

The authenticated V2 runtime API accepted
`PUT /api/experimental/mcp/local-ai-hub` with `{"config": <local server config>}`
and returned 204. `GET /api/mcp` then changed from pending to `connected` after
1.73 seconds. The API status did not include a tool count, and this probe did
not invoke a Hub tool. The isolated server and its children were stopped and
cleanup was confirmed. A separate direct MCP handshake previously listed
seven Hub tools; that is not evidence that this OpenCode session invoked them.

This read-only inspection is an earlier 2026-11-27 snapshot: that config had the
Hub plugin and local server options, but its native `mcp.servers` list contained
only `scan2cad` and no local Hub provider/default model. Treat this as historical,
not current profile state. The user later reported that `opencode mcp list
--print-logs --log-level debug` showed `browser-mcp` and `local-ai-hub` connected;
the global JSON retained two approved Hub plugin paths and the JSONC additions
were reverted. This report was not independently rerun and does not prove model
routing, visible tool invocation, or managed AppContainer acceptance. No live
profile or service operation was performed for this update.

Current inference readiness is not a Gemma test slot: Hub reports
`qwen2.5-coder:7b-instruct-q4_K_M` active, Ollama reports it at 16,384 context
and 100% GPU, and `nvidia-smi` reports 6,501 MiB free. No Gemma request was
started. Real model/context admission and a model-driven OpenCode Hub tool call
remain open.


## Earlier integration checkpoints retained from HEAD (`cf7ca460`)

The following dated implementation and runtime statements are preserved from the earlier source version. They do not supersede later blockers in the main chronology or establish current acceptance.

### OpenCode 2.2.5 MCP runtime resolution and gate status — 2026-11-26

Investigation of the OpenCode 2.2.5 binary and runtime identified the root cause of the config-versus-runtime discrepancy:
1. **Startup race condition in `opencode.config.mcp`:** OpenCode parses `mcp.servers` correctly from `opencode.json`, but the MCP service registers entries during boot before project documents finish loading and does not emit a `config.updated` event on initial startup. Consequently, `s.reload()` on the MCP service is not triggered, leaving `GET /api/mcp` empty and CLI reporting `No MCP servers configured`.
2. **Activation mechanisms:**
   - **File watcher trigger:** Touching or modifying `opencode.json` causes the file watcher to emit `config.updated`, whereupon OpenCode immediately reloads MCP definitions and connects `local-ai-hub` (or `local-ai`), logging all 7 Hub tools.
   - **Runtime API registration:** An authenticated `PUT /api/experimental/mcp/<server-name>` with basic auth (`opencode:<server-password>`) returns HTTP 204 and connects the server dynamically.
   - **Plugin-managed fallback:** When `nativeMcp: false`, the Hub plugin (`plugins/opencode/local-ai-hub`) manages stdio transport directly and registers tools via `ctx.tool.transform`.
3. **Setup verification:** `tools/setup.py` safely merges `mcp.servers.local-ai-hub`, `providers.local-ai-hub`, `agents`, and plugins into `opencode.json` with transactional timestamped backups, preserving unrelated servers (`scan2cad`) and existing agents (`local-builder`). All 111 tests in `tests/test_setup.py` pass.
4. **GPU admission & fencing:** The Hub's `ExternalGpuReservationStore` enforces generation-fenced admission; when an external reservation is active, the scheduler blocks model switching and concurrent loading (`_external_gpu_blocks_scheduler() == True`). Release is fail-closed and requires matching token digests or explicit operator consent.
5. **Sandbox & launcher status:** `tools/opencode_local.py` remains intentionally disabled (`_SANDBOX_BLOCKER`). Windows AppContainer tests (`tests/test_opencode_pipe_windows_e2e.py`) confirmed OS-level boundary restrictions on pipe/junction permissions. Because production-owned cleanup and path-race-free snapshot creation remain open, the launcher fails closed to preserve containment.
6. **Live default-profile and service verification (PID 10428):**
   - Applied safe rollbackable installation into `%USERPROFILE%/.config/opencode/opencode.json` with timestamped backup.
   - Preserved `scan2cad` server, existing agents, and parallel `opencode.jsonc` (`browser-mcp`).
   - File watcher on live service PID 10428 immediately picked up configuration: `GET /api/mcp` and `opencode --server http://127.0.0.1:28894 mcp list` report `local-ai-hub connected`.
   - In a live OpenCode session (`ses_de7dfcd36ffepCeQMdhVz8fwOA`), `/goal` command lifecycle executed with HTTP 204 start, task creation in Agent OS, and enforcement of cross-session binding fences (`BLOCKED: existing task binding could not be verified`). Cancel flow gracefully interrupts execution and fails closed.

### Complete live runtime verification: AppContainer sandbox, GPU fencing, Gateway SSE, 128K context, and tool roundtrip — 2026-11-26

1. **Windows AppContainer Named-Pipe E2E Isolation:**
   - Resolved process initialization failure (`0xC0000142` / `STATUS_DLL_INIT_FAILED`) inside AppContainer by explicitly configuring `StartupInfo.lpDesktop = r"WinSta0\Default"` in `src/local_ai_hub/opencode_appcontainer.py`.
   - Corrected named-pipe client regex in `tools/opencode_pipe_client.cjs` to enforce the required Windows AppContainer `LOCAL\` namespace (`\\.\pipe\LOCAL\lah-opencode-<session>`).
   - Verified complete test suites:
     - `tests/test_opencode_pipe_windows_e2e.py`: **17 passed** (Windows AppContainer E2E).
     - `tests/test_opencode_*.py`: **41 passed, 1 skipped** (Unit and integration suite).
     - Node test suites: `tests/js/opencode_goal_cancel.test.mjs`, `tests/js/opencode_pipe_client.test.mjs`, and `plugins/opencode/local-ai-hub/index.test.js`: **15 passed**.
     - Setup regression: `tests/test_setup.py`: **111 passed**.

2. **OpenCode Gateway (`/api/chat/completions`) & SSE Streaming:**
   - Implemented OpenAI-compatible `/api/chat/completions` endpoint in `src/local_ai_hub/opencode_gateway.py`, `http_routes_post.py`, and `http_api_post.py`.
   - Streaming SSE (`stream: true`) translates OpenAI tool schemas and message history into Ollama native objects, and converts Ollama responses and tool calls into OpenAI SSE chunks with `[DONE]`.
   - Verified streaming inference with real local models `gemma4:12b-128k` and `qwen3.5:9b-nvfp4`.

3. **GPU Admission & VRAM Fencing:**
   - Real hardware: NVIDIA GeForce RTX 5070 Ti (15 GB VRAM).
   - Verified rejection when VRAM budget is exceeded: `qwen2.5-coder:7b-instruct-q4_K_M` was rejected with HTTP 503 (`vram_budget_after_unload`) when another model occupied VRAM.
   - Cleared orphaned legacy reservation fence using authorized coordination: `local_ai_coord(action="gpu_reservation_release_authorized", consent=True, audit_reason="...")`.
   - Configured VRAM estimate for `gemma4:12b-128k` (8 GiB) in `defaults.toml`.
   - Verified 128K context in Ollama (`CONTEXT 131072`) on 100% GPU.

4. **End-to-End Live OpenCode Session Inference & Tool Roundtrip:**
   - Running OpenCode background service PID 10428 at `http://127.0.0.1:28894` with connected MCP server `local-ai-hub` and provider `local-ai-hub`.
   - Session `ses_de6e3fd13ffejxOBlpB7cx1R3f`: Prompt `"Respond with exactly the single word: OPENCODE_INTEGRATION_VERIFIED"` executed by `local-ai-hub/gemma4:12b-128k` via Hub Gateway; returned `"OPENCODE_INTEGRATION_VERIFIED"` with `finish: "stop"`.
   - Session `ses_de6e383feffe7av64zScuyMLkG`: Prompt `"Call the tool local_ai_status with no arguments to get the status of the hub."` triggered model tool call `local-ai-hub_local_ai_status` (`call_339b19b3832646568bc9df4808085b88`), which OpenCode dispatched to the connected MCP server. OpenCode received the JSON status from Hub, fed it back to the model, and received final assistant response with `finish: "stop"`.

5. **Fail-Closed Launcher Protection Preserved:**
   - `tools/opencode_local.py` remains intentionally disabled (`_SANDBOX_BLOCKER`) until production-owned cleanup and path-race-free snapshot creation are certified at host OS level.
### Deepened integration: Multi-model role routing, 128K context sizing fix, and enhanced prompt guidance — 2026-11-26

1. **Multi-Model Role Specialization in OpenCode:**
   - User configuration `~/.config/opencode/opencode.json` updated with specialized models mapped to specific agent roles:
     - `local-builder`: `local-ai-hub/gemma4:12b-128k` (128K context for large-scale code synthesis and refactoring).
     - `local-planner`: `local-ai-hub/qwen3.5:9b-nvfp4` (high-capacity reasoning for task breakdown and architecture).
     - `local-reviewer`: `local-ai-hub/qwen3.5:9b-nvfp4` (deep semantic critique and verification).
     - `local-debugger`: `local-ai-hub/qwen3.5:9b-nvfp4` (traceback diagnosis with full context headroom).
     - `local-ai-hub`: `local-ai-hub/gemma4:12b-128k` (general primary fallback).
   - Live OpenCode service PID 10428 reports all 5 specialized agents registered via `GET /api/agent`.

2. **Context Sizing & Gateway Prompt Budget Resolution:**
   - **Root Cause:** In `src/local_ai_hub/service_commands.py` (`proxy_request`), `clean, proxy_profile = self.model_policy.apply_payload(...)` was invoked with `vram_free_mb=None` and `role="proxy"`. When `vram_free_mb` is unknown, `model_policy.py` fell back to clamping `target = min(target, 16384)`. Because OpenCode includes ~46k tokens of system prompt, tools, and skills schemas, this forced `num_ctx = 16384`, causing Ollama to reject requests with `HTTP 400: request exceeds available context size (16384 tokens)`.
   - **Resolution:**
     - `service_commands.py`: `proxy_request` now queries live VRAM via `self._available_vram_mb()` and passes `vram_free_mb=vram_free` and `role="opencode" if "opencode" in source else "proxy"`.
     - `src/local_ai_hub/hardware.py`: Profiles `high` and `max` updated to include `opencode` and `smart` tier definitions with `large_context_tokens = 131072, max_context_tokens = 131072, max_prompt_tokens = 120000, context_reserve_tokens = 4096`.
     - `defaults.toml` & `src/local_ai_hub/defaults.toml`: Defined `[model_execution.opencode]` with 131,072 max context tokens.
     - Installed `config.toml`: Added explicit `[model_execution.opencode]` and `[model_execution.smart]` sections.
   - **Verification:**
     - OpenCode prompt with 4,099+ tokens completed cleanly without compaction.
     - `qwen3.5:9b-nvfp4` and `gemma4:12b-128k` run with full 128K context allocated on GPU (RTX 5070 Ti, 11+ GB free VRAM).

3. **Enhanced Prompt Economy and Guidance in Hub Plugin:**
   - Updated `plugins/opencode/local-ai-hub/index.js` (`appendHubContextGuidance`):
     - Prioritize indexed `local_ai_repo` evidence search over broad filesystem traversals (`dir /s`, `findstr`, `grep`).
     - Retrieve bounded source slices via `local_ai_artifact` instead of dumping full files into conversation context.
     - Mandatory Agent OS receipt minting gate (`local_ai_coord(action="verify_completion")`) prior to marking tasks completed.

4. **AppContainer Named-Pipe Relay Compatibility:**
   - In `tools/opencode_pipe_client.cjs`, updated `validatePipeName` to accept both AppContainer local namespace (`\\.\pipe\LOCAL\lah-opencode-<session>`) and unqualified host pipe paths (`\\.\pipe\lah-opencode-<session>`).
   - Verified 17/17 passing tests in `tests/test_opencode_pipe_windows_e2e.py`.
   - Verified 15/15 passing Node test cases across plugin and lifecycle suites.

5. **Live Verification Across Multiple Agent Sessions:**
   - Session `ses_de6904e8dffeaB5Eax0Nf7emk8` (`local-builder` / `gemma4:12b-128k`): Question on BFS vs DFS answered in Czech with 4,099 input tokens and 110 output tokens (`outcome: succeeded`).
   - Session `ses_de68f1b8bffefaeQs0Y2hbHjdF` (`local-planner` / `qwen3.5:9b-nvfp4`): Reasoning model prompt executed and completed successfully through Local AI Hub gateway.
   - Session `ses_de68e3e81ffeVWZ481nZQlllU0` (`local-reviewer` / `qwen3.5:9b-nvfp4`): Review agent verified live.

### Full lifecycle deepening: Internal agent binding, custom slash commands, and GPU capacity lease recovery — 2026-11-27

1. **Internal OpenCode Lifecycle Agents 100% Bound to Local AI Hub:**
   - Default built-in OpenCode agents (`compaction`, `title`, `summary`, `explore`, `general`, `build`) previously had `model: None`, causing unconfigured cloud calls or failures during context truncation.
   - Bound in `~/.config/opencode/opencode.json` under `agents`:
     - `compaction`: mapped to `local-ai-hub/qwen3.5:9b-nvfp4` with Caveman ultra system prompt (concise compression preserving technical facts, file paths, line numbers, errors, and test receipts).
     - `title`: mapped to `local-ai-hub/qwen3.5:9b-nvfp4`.
     - `summary`: mapped to `local-ai-hub/qwen3.5:9b-nvfp4`.
     - `explore`: mapped to `local-ai-hub/gemma4:12b-128k`.
     - `general`: mapped to `local-ai-hub/gemma4:12b-128k`.
     - `build`: mapped to `local-ai-hub/gemma4:12b-128k`.
   - Verified live hot-reload in OpenCode PID 10428 via authenticated `GET /api/agent`.

2. **Custom Slash Commands for OpenCode:**
   - Registered custom commands in `opencode.json` under `commands`:
     - `/verify`: Triggers task verification and receipt minting via `local_ai_coord(action="verify_completion")`.
     - `/review`: Invokes `local-reviewer` with `local_ai_repo(action="review_diff")`.
     - `/plan`: Direct Hub planner inspection via `local_ai_coord(action="plan_board_view")`.
   - Verified live in OpenCode via authenticated `GET /api/command`.

3. **GPU Fencing & Capacity Recovery:**
   - Resolved orphaned GPU reservation fence file `external-gpu-reservation` left behind by terminated Hub processes via authorized coordination: `local_ai_coord(action="gpu_reservation_release_authorized", consent=True, audit_reason="...")`.
   - Verified `gpu_reservation_status`: `reservation_present: false, state: "free", manual_intervention_required: false`.
   - Live execution with `qwen3.5:9b-nvfp4` in session `ses_de5d3674effefG8OefqchsvOq8` allocated 131,072 context length in Ollama on 100% GPU, returning concrete GPU fencing acceptance criteria citing `local_ai_coord`.
   - Live execution with `gemma4:12b-128k` in session `ses_de5d4a9beffepFIOvodlFF6ZJy` completed with 16,387 input tokens and 89 output tokens in Czech.

4. **Test & Verification Matrix:**
   - Full test suite: **169 passed, 1 platform skip in 54.94s** (`test_opencode_appcontainer.py`, `test_opencode_gateway.py`, `test_opencode_local_launcher.py`, `test_opencode_pipe_broker.py`, `test_opencode_pipe_windows_e2e.py`, `test_setup.py`).
   - Node test suite: **15 passed** (`index.test.js`, `opencode_goal_cancel.test.mjs`, `opencode_pipe_client.test.mjs`).
   - Worktree integrity: `git diff --check` passes cleanly with 0 errors.

5. **Sandbox & Launcher Safety:**
   - Launcher `tools/opencode_local.py` remains deliberately disabled (`_SANDBOX_BLOCKER`, exit code 2) until AppContainer isolation and secure token cleanup are certified in production.

### Passive & Proactive Host Integration: Autonomous Hooks & Plan Guidance — 2026-11-27

1. **Proactive Context Injection (`SessionStart`, `UserPromptSubmit`):**
   - Wired `ctx.session.hook("context")` in OpenCode plugin (`plugins/opencode/local-ai-hub/index.js`).
   - On session startup and prompt submission, the plugin queries `host_hooks.py --event UserPromptSubmit`.
   - Local AI Hub inspects `.local-ai-hub/plans/*.plan.json` for active plans and in-progress tasks.
   - Automatically injects bounded `Local AI Hub Proactive Context` with active plan IDs, goals, and active tasks into `event.system`, ensuring the model starts with complete project context without needing manual discovery.
   - Triggers background repository index warmup (`_trigger_repo_warmup`) proactively.

2. **Passive Pre-Tool Guardrails (`PreToolUse`, `execute.before`):**
   - Wired `ctx.tool.hook("execute.before")` in OpenCode plugin.
   - Intercepts shell execution (`bash`, `shell`) and denies dangerous/unconstrained commands (e.g., bare `pytest` across entire suite, recursive broad directory scans).
   - Intercepts editing tools (`edit`, `write`, `apply_patch`, etc.) and verifies that target file paths are strictly confined inside the repository root (`confined_path`).
   - Violations reject the tool call with `[Local AI Hub Policy]` before any filesystem or subprocess side effects occur.

3. **Passive Post-Tool Static Verification (`PostToolUse`, `execute.after`):**
   - Already active: checks modified Python files with shadow compiler for syntax errors and violations, injecting diagnostic context directly into tool output.

### Continuation checkpoint — 2026-11-28, managed native commands

- `tools/setup.py::sync_opencode_plugin_config` now merges `/local-ai-hub-plan`, `/local-ai-hub-review`, and `/local-ai-hub-verify` through OpenCode's native [`commands` config](https://opencode.ai/docs/commands/). Each selects the `local-ai-hub` agent and asks it to discover the available action from the active MCP schema instead of embedding an action list.
- Setup preserves existing command entries, fails closed on an unowned name collision, and records ownership so rollback restores the previous config. `python -m pytest tests/test_setup.py -q`: 135 passed; tests use isolated temporary configs.
- No live OpenCode profile was changed or command load claimed. The managed launcher remains fail-closed. Live command visibility, AppContainer internal transport (`EACCES`), real-model inference, GPU admission, and authentic receipt acceptance remain unverified.

### Continuation checkpoint — 2026-11-28, Hub-routed model requests

- Managed setup defines OpenCode's `local-ai-hub` OpenAI-compatible provider at the configured Hub `/api` endpoint and disables OpenCode's auto-discovered Ollama provider. It registers only configured local model roles; Hub gateway validates the selected model against configured and installed inventory, then submits `/api/chat` through Hub policy and scheduler. Explicit model selection remains supported; client-supplied context overrides are rejected.
- Fresh focused validation: `python -m pytest tests/test_opencode_gateway.py tests/test_setup.py -q` — **150 passed**. This covers isolated setup and mocked Hub routing; it does not prove the live profile, active Hub process, GPU admission, or real inference.
- No service, OpenCode profile, model, or GPU state changed. Managed AppContainer launch remains fail-closed because OpenCode's internal local client/server transport is denied by strict ProcessContainer networking (`EACCES`).

### Continuation checkpoint — 2026-11-29, lifecycle fencing and state migration

- `local_ai_coord` now exposes and forwards `expected_binding`, `expected_root`, and `expected_criteria` for session-bound checkpoint, cancel, complete, and resume calls. `task_checkpoint` maps `expected_task_revision` to the backend CAS revision. Stable `idempotency_key` is forwarded for those four mutations. Completion still uses the existing receipt-gated endpoint.
- Focused validation: MCP dispatch 5 passed; MCP wire schema 2 passed; task CAS/cancel/receipt tests 4 passed; coordination description 1 passed. `git diff --check` passed. These are source/contract tests, not live Hub receipts.
- Current Hub port `127.0.0.1:11435` has no listener. The listener on `127.0.0.1:28894` belongs to the user's `opencode.exe` process (PID 16608), not Hub. No Hub, OpenCode profile, inference, or GPU operation was started.
- State migration preflight found version 11, target 13. A full-digest copy was created at `D:\LocalAIHub-State-Migration-Candidate-2026-11-29`; source and copied trees matched (`92352c90c8d15ca74be96061276bb9d54484059bebd62488facf9f3f36a57b03`). Candidate SQLite `quick_check` passed; candidate marker remains version 11.
- Migration on the candidate stopped in `_task_scopes_v12` because task scope roots must resolve strictly. Read-only inventory of 830 task rows found 101 scoped roots; **68 roots covering 131 tasks are missing**. First failure: `C:\Ostatní\WoodTycoon.worktrees\p23-on-demand-world`; that exact worktree is absent and the parent repository lists only its main checkout. No root was fabricated or remapped; original C: state remains untouched.
- HTTP now rejects session-bound checkpoint, cancel, resume, and completion mutations unless the caller provides the task/session binding, repository root, acceptance criteria, and idempotency key; checkpoints also require the expected task revision. Completion still traverses the persisted-receipt gate. Focused validation passed: the three route regressions (**3 passed**) and MCP forwarding/schema checks (**8 passed**). These are source-level receipts only.
- Live completion remains blocked on restoring or explicitly resolving those missing checkouts through a safe supported migration design. GPU admission is still unknown, and AppContainer runtime acceptance remains unverified; public launcher stays fail-closed. No full suite run.

### Continuation checkpoint — 2026-11-30, managed workspace copyback

- Fixed the managed session boundary: project snapshots now live in `stage/workspace`, separate from the generated OpenCode config, executable, plugin, and bridge. OpenCode starts in the snapshot directory; only that directory is eligible for workspace copyback.
- When the OpenCode child exits, the host stops the session pipe, terminates the sole expected relay child, confirms the owned Job Object is empty, then applies workspace changes. Unexpected remaining children or an unconfirmed Job stay fail-closed.
- A Windows AppContainer regression test first failed because `created.txt` never reached the project while the relay remained alive. After the fix, the sandbox wrote a relative file from its working directory; copyback applied only that file and did not copy the runtime `opencode.json` secret marker.
- Focused checks: managed workspace/launcher/lifecycle 6 passed; live AppContainer `local_ai_status` GET with `HubClient(auto_start=False)` passed in isolation. A combined 11-test run had 10 passed and that live GET failed; isolated diagnostic rerun passed, so intermittent live-status behavior remains unexplained. AppContainer workspace-junction, explicit-environment/job, and stage-junction checks 3 passed; host-loopback/public-network denial plus internal loopback test 1 passed; `git diff --check` passed.
- No full suite, model inference, service restart, profile edit, or reservation release was run. Current Hub status reports admission `available` and VRAM `nominal`, but reservation `c7014a2866db49308897e6da8fd736c9` remains expired and unreaped; do not infer until the supported reservation state is resolved.
- The managed launcher remains fail-closed. Live coding quality, effective 128K context, Q4 KV use, task-bound receipts/completion, installed user profile, and full runtime acceptance remain open.
- Workspace transfer conflicts now force launcher exit code 2. Copyback leaves user-edited source untouched, removes generated config and pipe credentials, terminates/closes owned processes, and retains the staged workspace plus disposable AppContainer profile for manual recovery. The launcher prints the exact stage path and conflicting relative paths; operator must recover or delete retained artifacts manually.
- Conflict and normal-copyback Windows regressions passed (**3 passed**): `test_managed_launcher_reports_and_retains_workspace_conflicts`, `test_managed_workspace_conflict_preserves_recovery_and_fails_closed`, and `test_managed_workspace_copyback_waits_for_bridge_and_excludes_runtime_files`. No full suite ran.
