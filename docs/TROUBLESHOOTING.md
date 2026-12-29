# Troubleshooting

[Documentation index](README.md) · [Operations](OPERATIONS.md) · [Installer recovery](INSTALLER_RECOVERY.md)

Start with the actual installation, configured Python and current revision. Run from the installation with its `.venv` activated:

```sh
python tools/hubctl.py service-status
python tools/hubctl.py status --json
python tools/doctor.py --json
```

Keep the exact error and distinguish a source defect, configuration error, unavailable dependency and offline service. The [main README](../README.md) records current development-checkout limitations.

## Hub will not start

Check the service status, stderr/log output, active configuration path and selected loopback port. A syntax/import error is a source/dependency failure; it is not fixed by deleting state or launching more daemons. Use an accepted matching revision or the identified repair. Invalid TOML reports the affected file/key; existing configuration requires `local_ai_hub.config_schema_version = 1` and supported migrations.

There should be one per-user Hub daemon. Stop/restart its existing service through `hubctl`; do not start a manual daemon alongside a warming managed supervisor. `/health` can be alive while `/ready` or a dependency reports unavailable.

If installation used `--skip-service`, setup deliberately skipped registration and restart. It may have stopped the previous runtime while replacing files. Inspect the existing service registration, then start the intended installation explicitly; rerunning setup with the same skip flag will not start it.

## MCP cannot reach the service

For a stdio entry, inspect its generated command, interpreter, `LOCAL_AI_CONFIG` and adapter stderr. For an explicitly enabled Codex HTTP MCP entry, inspect its `/mcp` URL, the supervisor's MCP listener and the setup handshake result; REST `/health` on port 11435 does not prove MCP is listening on port 11436. After changing the integration, reconnect the client so it reloads the manifest and schema. Multiple stdio adapter processes are normal and do not establish duplicate daemons; on Windows, launcher termination also closes its owned MCP child through a Job Object.

If offline, recover the single service rather than adding a service for the client. `request_not_sent` and `outcome_unknown` are different transport states: an unknown outcome must be inspected before replaying a mutation. See [MCP and agents](MCP_AND_AGENTS.md) for the bounded retry/fallback contract.

## Wrong project or rejected root

Pass the caller's explicit absolute project `root`. An adapter working directory can be the Hub installation; it does not identify the project. Root must exist and avoid redirecting symlink/junction components. Preserve task/session context when resuming work.

In the current source, omitted `security.allowed_roots` uses the local-owner policy, explicit `[]` denies all roots, and a nonempty list restricts roots. Check the effective setting before changing it. A stale/deleted temporary repository must be replaced with the intended stable root, not treated as an empty successful search.

## Desktop does not open

`python tools/hubctl.py desktop` requires a version-matched installed binary or a release build under that same Hub root. A Python package install alone does not create it. Inspect the final source-setup console output or the managed updater's separate desktop result; the source setup report is written before desktop installation. An unreleased commit may have no official asset. A persistent `.desktop-disabled` marker also suppresses automatic desktop downloads.

For source builds, follow [Desktop build and launch](DESKTOP.md#build-and-launch). On Linux, check the documented X11/Wayland, XKB and OpenGL/EGL runtime dependencies. Do not restore the retired HTTP dashboard as a fallback.

## Empty request traces, thinking or logs

Inspect the source, current filter/page, recording mode and retention. Detailed content exists only if captured when the request ran. A backend may not emit a thinking field. An empty or unavailable source is different from a measured zero; enabling recording cannot recreate past events.

The desktop reads Hub-managed log sources and the configured agent recorder, not arbitrary OS/provider logs. Cursor history can become invalid after rotation or truncation; reload Latest. After a failed live read, inspect the error and refresh explicitly. See [Desktop observability](DESKTOP.md#inspect-the-hub-from-one-place).

## Local model unavailable

Inspect the effective hardware profile, provider settings and installed/loaded model inventory. Ollama is disabled by default. With Ollama disabled, `llama_cpp.mode = "auto"` discovers an existing eligible endpoint, `"on"` opts into managed provisioning and `"off"` disables it. No default Ollama installation or implicit provider substitution should be inferred.

Embeddings (Nomic v2 MoE 256d), preprocessing, foreground generation and Laya have separate models and dependencies. A configured target or HTTP success is not a quality measurement. Use a short known-answer check for the selected route; preserve a useful deterministic result when an optional inference route is unavailable. [Configuration](CONFIGURATION.md) and [Model capabilities](MODEL_CAPABILITIES.md) describe the supported choices.

## Serena or indexing is degraded

Inspect code-intelligence status and its isolated tool environment. Reinstall/rediscover the selected tool only when the reported error calls for it. Built-in code-index/text paths can still provide evidence while Serena is unavailable. Use a stable registered project root, inspect bounded preprocessing status, and avoid repeated forced refreshes or reindexing unchanged repositories.

## Commands, task completion or commits are blocked

Read the exact gate. Host-native validation runs under the host's permissions. Hub work/mutation operations additionally require their declared paths, current revision, owner/session/fence and real evidence. A plan-validity check, semantic review or checkpoint is not a test receipt.

For Git publication use the current staging/ordered-sequence flow; stale trees and missing receipts require fresh observation or verification. Do not bypass the gate with a removed single-commit action. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) and [Verified execution](VERIFIED_EXECUTION.md).

## An update or migration failed

Preserve `setup-report.json`, updater reports, retained attempt/recovery directories and the verified backups. Do not edit state-version markers, erase databases or run older code against newer state. Follow [Installer recovery](INSTALLER_RECOVERY.md) and [matched rollback](OPERATIONS.md#rollback-and-durable-state-recovery).

## Browser or frontend review fails

Browser automation and current-tab capture are separate explicitly enabled capabilities. Inspect the selected target, origin, bridge permission and exact returned error; do not navigate or perform login as an implicit retry. See [Browser automation](BROWSER_AUTOMATION.md). An offline fixture check can validate a wire contract without proving live browser/model behavior.
