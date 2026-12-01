# Agent update prompt

[Documentation index](README.md) · [Installer recovery](INSTALLER_RECOVERY.md) · [Operations](OPERATIONS.md)

Copy the prompt below to an agent that can access the installation. It updates an explicitly selected target while preserving configuration, project records and machine-local state. The current `master` is not automatically a deployable release; see the [main README](../README.md) and target-revision checks.

## Prompt

```text
Update the existing Local AI Hub installation to the verified release or exact
revision I selected, and refresh its selected coding-agent integrations.

1. Resolve the actual managed installation, active config, server.state_dir,
   installation owner, Python environments and per-user service identity. Distinguish
   the source Git checkout from the managed installation. Record the running version
   and inspect dirty source/host configuration without discarding changes.

2. Inspect the target release/commit and its matching release/CI evidence. Use the
   supported updater for a verified stable release. Use a clean exact source
   checkout and the bootstrap only for an explicitly requested source deployment.
   A known-broken master, an open PR or an old test report is not an accepted target.
   Never turn a dirty source checkout into an update target by reset or deletion.

3. Before changing runtime/state, follow the rollback guide. Stop the existing
   service and state writers for a consistent matched snapshot. Preserve code,
   configuration, complete local state (including SQLite sidecars), managed client
   configuration and canonical project records. Record service registration
   separately. Do not claim that a cache export is a complete backup.

4. Run tools/auto_update.py with system Python outside the managed .venv when using
   the managed release updater; a check without --apply is read-only. For an approved
   source update, run the matching bootstrap with the exact expected source revision.
   Preserve existing component choices, model provider, configuration and unrelated
   agent settings. Do not install another daemon to make the new version appear live.

5. Let registered offline migrations validate and convert state. Do not edit version
   markers, rewrite unknown layouts, delete failing stores or start older code against
   newer state. If migration/update activation fails, preserve reports, backups and
   retained recovery directories; follow the matched rollback procedure. An uncertain
   outcome requires inspection before a second update attempt.

6. Refresh the selected generated skills, global instructions and MCP manifests
   through the supported setup/generation path. Preserve unrelated instructions,
   report edited managed-block conflicts and reconnect the client. Read the live
   schema; do not retain removed actions or copy a stale model/tool table into a
   repository. Explicit project roots still apply regardless of adapter cwd.

7. Verify the single service registration, installed/running version, status,
   /health, /ready, doctor results and an actual bounded MCP read against the intended
   project root. Inspect existing task/plan/knowledge records through supported reads.
   Check selected local-model readiness and the matching native desktop separately.
   A successful service update does not establish desktop asset or inference success.

8. Report before/after revisions, the snapshot/recovery location, applied migrations,
   service/client/desktop results and commands actually run. Keep unresolved optional
   and required failures distinct. Do not claim production readiness, complete
   platform support or successful migration from source review alone.

Do not run --full-reinstall, delete recovery evidence, enable remote access, weaken
validation or change inference providers as an implicit workaround. Preserve the
previous working installation until the verified update has passed its checks.
```

## Choose the update path

| Situation | Supported path |
| --- | --- |
| Existing managed installation, verified stable release | [Managed automatic updates](INSTALLER_RECOVERY.md#managed-automatic-updates); system Python runs `tools/auto_update.py`, then `--apply` when the update is authorized. |
| Explicit source revision deployment | Clean source checkout plus the [bootstrap](INSTALLATION.md#choose-the-source-revision), with the selected commit supplied as expected revision. |
| Generated integration is stale but runtime is unchanged | `python tools/hubctl.py generate --install` from the active installation; inspect conflicts/manual actions. |
| Activation or migration failed | [Rollback and durable-state recovery](OPERATIONS.md#rollback-and-durable-state-recovery); preserve the matching code/config/state set and updater reports. |

<!-- BEGIN LOCAL AI HUB OPERATOR REFERENCES -->
## Agent instructions

Provider selection uses `llama_cpp.mode = "on"` for managed provisioning, `"auto"` for an existing eligible endpoint and `"off"` to disable it; Ollama remains an explicit opt-in. See [Installation](INSTALLATION.md#backend-and-model-choices).

The active MCP `tools/list` is authoritative for enabled tools, actions and input shapes. Setup generates `local-ai-orchestrator`, host policy blocks, manifests and tool schemas from the active configuration. Refresh them through the supported installer or `python tools/hubctl.py generate --install`; preserve unrelated host instructions and review any reported conflict. Do not copy a static catalog or a hardware-profile model table into project instructions.

Load the installed `local-ai-orchestrator` skill when available. If a host has no Hub tool or skill, state that limitation and use its authorized native tools for the requested installation work. Never claim that an unavailable tool ran, fabricate a task/receipt, or weaken a host permission to make setup pass.

Use these current references instead of a second embedded policy manual:

- [MCP and agents](MCP_AND_AGENTS.md): live schema, routing, lifecycle, evidence and recovery.
- [Model capabilities](MODEL_CAPABILITIES.md): hardware profiles, model roles and availability/quality limits.
- [Project configuration](PROJECT_CONFIGURATION.md): explicit repository roots and project/worktree settings.
- [Verified execution](VERIFIED_EXECUTION.md): task contracts, checkpoints and authentic verification receipts.
- [Operations](OPERATIONS.md): one shared service, activity modes, state ownership and rollback.
- [Provider integration matrix](PROVIDER_INTEGRATION_MATRIX.md): host-specific integration routes and generated artifacts.

A generated configuration is setup evidence, not proof of host connection, installed-model readiness, physical GPU execution or successful task completion. Report each check separately.
<!-- END LOCAL AI HUB OPERATOR REFERENCES -->
