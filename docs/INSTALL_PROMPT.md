# Agent installation prompt

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Recovery](INSTALLER_RECOVERY.md)

Copy the prompt below to an agent that can access the target machine. It is for a new or explicitly selected managed installation; it does not grant permission to erase an existing installation. The repository's current release-candidate status and runtime repairs are recorded in the [main README](../README.md). Choose a verified target revision before installing.

## Prompt

```text
Install Local AI Hub on this machine and connect the coding agents I selected.
Use the installation and recovery guides from the same source revision you install.

1. Identify the OS, available Git/Python, source checkout, existing Hub installation,
   active config and configured state directory. Inspect the existing user service
   and selected client configuration before changing them. Preserve unrelated files
   and an existing working Hub. Do not install one daemon per project or agent.

2. Resolve the requested release/tag to its exact commit and inspect its release/CI
   evidence. A clean Git tree or version string alone is not a passing release gate.
   If no accepted target is available, explain the exact blocker; do not describe a
   known-broken development commit as production-ready. Preserve local changes and
   prepare a clean isolated checkout instead of resetting somebody else's work.

3. Run the platform bootstrap from that clean checkout with the exact expected
   revision. Select the hardware profile and only the requested components/client
   integrations. Preserve installed configuration on reruns; pass --config only
   when intentionally importing/replacing it. Use non-interactive options only when
   the component and model-download choices are already known.

4. Follow the selected inference provider. Ollama is disabled by default. llama.cpp
   auto discovers an existing eligible endpoint; on opts into managed provisioning;
   off disables it. Inspect configured foreground/preprocessing models separately.
   Do not silently substitute providers, download unrequested models, or treat a
   configuration entry as proof of model availability or quality. Optional GPU/NPU
   acceleration needs its actual dependencies, drivers and model support.

5. Install the selected MCP, skills and global-instruction components through setup.
   Keep unrelated host entries. Read setup-report.json and resolve/report manual
   actions. Generated host files and the connected live schema are authoritative;
   do not paste old static instructions into every repository. Host trust or login
   steps, if required, must be completed by the user through the host's own flow.

6. Verify one shared per-user service, the installed version, effective config,
   status, /health and /ready. Use the installation's Python for hubctl and doctor.
   Reconnect the selected clients and perform a bounded read using an explicit
   absolute project root. Verify the native desktop separately: it requires a
   matching installed binary or a source build; there is no HTTP dashboard fallback.
   A missing optional component must remain visible in the result.

7. Report the exact installed revision and paths, chosen components and provider,
   actual service identity, client setup/connection results, model readiness and
   desktop result. List commands actually run and unresolved failures. Do not report
   source review, generated manifests or historical test counts as runtime success.

Do not use full reinstall, erase state, reset configuration, disable validation,
or enable remote Hub access to repair an installation failure. Keep the error
and recovery evidence and follow the matching recovery guide.
```

## Commands and evidence

The authoritative flags are in `install.ps1`, `install.sh`, and `tools/setup.py --help`; the wrappers expose different subsets/spelling. Follow the [installation guide](INSTALLATION.md#choose-the-source-revision) for exact platform syntax and [installed verification](INSTALLATION.md#verify-the-installed-instance) for checks. `--skip-service` skips service registration and startup; `--skip-desktop` is a Python setup flag for headless installation. An explicit `--profile` selects non-interactive setup unless `--interactive` is also supplied; do not use `--profile auto` alone when the agent still needs the component-selection wizard.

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
