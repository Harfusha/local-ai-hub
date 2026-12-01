# Installation

[Documentation index](README.md) · [Configuration](CONFIGURATION.md) · [Recovery and updates](INSTALLER_RECOVERY.md)

These instructions describe the checked-in installer. The current `master` is a release candidate with consolidation repairs tracked in [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13); it is not an accepted production upgrade. Select a release or exact commit with the required passing checks before changing a working installation.

On Windows x64, see the [graphical setup executable](#windows-setup-executable).
The following requirements and commands cover source installations.

## Requirements

- Windows, macOS or Linux; Python 3.11 or newer with `venv`.
- **Git is required by the bootstrap** to verify the source revision and clean working tree.
- Network access for selected packages, optional tools and permitted model downloads.
- A GPU is optional for the core service. Individual inference/accelerator routes have their own drivers, packages and model requirements.
- For the optional desktop: a native binary, or Rust plus platform graphics libraries to build one; see [Desktop](DESKTOP.md#build-and-launch). The service and agent integration also support headless installation.

The bootstrap probes Python 3.14 through 3.11 and may attempt installation with the platform package manager. Package-manager operations can require administrator privileges. The Hub service itself is installed per user.

## Choose the source revision

Clone or update a separate source checkout, preserve any existing changes, and select the reviewed release/tag or commit. Do not use a dirty working tree as an installer source. Both bootstrap scripts check `git status` and the exact source commit before invoking setup; a clean commit is an identity check, not evidence that its tests passed.

```sh
git clone https://github.com/Harfusha/local-ai-hub.git
cd local-ai-hub
git status --short
git rev-parse HEAD
```

When the expected commit is already known, pass its full 40-character SHA. Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Interactive -Profile auto -ExpectedRevision "<verified-commit-sha>"
```

macOS/Linux:

```sh
sh ./install.sh --interactive --profile auto --expected-revision '<verified-commit-sha>'
```

Replace the placeholder with the verified revision. `--expected-revision` / `-ExpectedRevision` checks the current checkout; it does not switch branches or fetch a commit. Without that argument, the bootstrap uses the current clean checkout's commit.

The examples explicitly open the wizard. With no explicit profile or component flags, an interactive terminal also opens it automatically. Supplying `--profile` / `-Profile` or a component skip flag suppresses that automatic choice unless `--interactive` / `-Interactive` is present. For scripted setup, use `--non-interactive` / `-NonInteractive` with the intended flags; saved choices and defaults supply the rest. Confirm the selected components in the setup report.

## What setup creates

By default, setup writes a managed installation at `~/.local-ai-hub` with its own `.venv`, configuration, generated integrations and `setup-report.json`. `server.state_dir` defaults to `~/.local-ai-hub/state`; `setup.install_dir` can change the installation directory. The source checkout and the managed installation have different roles.

The wizard selects the hardware profile, optional Python packages, Serena, Token Economy, agent integrations, companion skills and model provisioning. Each selected agent has separate MCP, skills and global-instruction choices. Setup preserves unrelated host configuration and reports manual actions when a managed change cannot be completed safely.

Selected companion skills include the generated `local-ai-orchestrator`, Token Economy helpers and static companion skills. Installing a skill does not establish host trust, load it into an existing session or install third-party lifecycle hooks. Reopen the configured client and verify the actual MCP connection.

When service installation is selected, setup creates **one per-user supervisor/service** shared by all clients, repositories and worktrees. The default MCP transport runs a lightweight stdio adapter per client session, forwarding calls to that service. With `mcp_http.enabled = true`, standalone Codex instead gets a loopback HTTP MCP URL after setup verifies its handshake. The MCP endpoint defaults to port 11436 and is separate from the REST API on port 11435. Multiple stdio adapters are expected; multiple Hub daemons for the same installation are not.

The usual platform service identities are Windows `LocalAIHubSupervisor`, macOS `com.localai.hub`, and Linux `local-ai-hub.service`. [Operations](OPERATIONS.md) explains how to inspect the actual registration and distinguish a persistent service from a session-only process.

## Backend and model choices

| Configuration | Installer/runtime behavior |
| --- | --- |
| `ollama.enabled = false` | Default; the Hub does not install/start Ollama or pull its models. |
| Ollama explicitly selected | Ollama provisioning also depends on startup/fallback settings and selected model-download choices; inspect the report. |
| Ollama disabled, `llama_cpp.mode = "auto"` | Detect an existing eligible local endpoint; do not provision a runtime. |
| Ollama disabled, `llama_cpp.mode = "on"` | Opt into a managed pinned llama.cpp runtime and model under the state directory. |
| `llama_cpp.mode = "off"` | Disable llama.cpp. |
| Embedding/reranker `auto` | Choose among installed compatible providers/devices; optional dependencies and cached/downloadable weights still matter. |
| Laya selected | Install optional isolated runtime packages and verify the configured pinned checkpoint; selection does not prove successful inference. |

The ordinary provider choices above are separate. An explicitly configured experimental managed CUDA/Ollama mixed route is described in [the advanced runtime guide](LLAMA_CPP_SYCL.md); it has additional model, residency and admission requirements. Setup does not silently switch providers to hide a failure. The default retrieval models, revisions and hashes are declared in [`defaults.toml`](../src/local_ai_hub/defaults.toml). Preprocessing uses its own configured model. Foreground roles depend on [hardware profiles](MODEL_CAPABILITIES.md), so a fixed model list in an installation guide would be misleading.

OpenVINO installation is conditional on configuration/hardware and install flags. CUDA, ROCm, DirectML and vendor drivers need compatible external runtimes; automatic device routing does not install them. See [Configuration](CONFIGURATION.md) and [Intel llama.cpp SYCL](LLAMA_CPP_SYCL.md).

## Useful setup options

Run `python tools/setup.py --help` in the source checkout for the authoritative argument list. Python setup accepts the full set; the shell and PowerShell wrappers expose a smaller subset and use different flag spelling.

| Python setup option | Effect |
| --- | --- |
| `--profile auto|cpu|integrated|low|balanced|medium|high|max` | Select profile detection or an explicit profile. |
| `--config PATH` | Explicitly import/replace configuration; ordinary reruns preserve the installed configuration. |
| `--skip-model-pull` | Skip selected model-pull work for this run. Check separate NLP preload/download choices too. |
| `--skip-local-nlp-preload` | Skip local NLP model preloading. |
| `--skip-tools` | Skip Serena installation. |
| `--skip-token-economy` | Skip Token Economy packages and external CLI helper probes. |
| `--skip-agent-config` | Skip host integration for this run. |
| `--skip-companion-skills` | Skip companion skills and associated pinned Superpowers deployment. |
| `--skip-service` | Skip service registration and setup's Hub restart. An existing runtime can still be stopped for the payload update. |
| `--skip-desktop` | Keep the installation headless and persist `.desktop-disabled`. |
| `--generate-only` | Regenerate/install selected host artifacts without reinstalling runtime dependencies or the service. |

Wizard component skip flags override that run without replacing saved wizard preferences. `--skip-desktop` is a persistent exception: it writes `.desktop-disabled` for later setup/update runs. `--skip-service` does not unregister an existing service or prevent a later explicit start; it leaves startup to the operator. Avoid full reinstall for routine updates; it deletes managed state and requires the dedicated confirmation described in [Recovery](INSTALLER_RECOVERY.md#full-reinstall-and-data-deletion).

For a headless source installation, Python setup exposes the persistent desktop opt-out directly:

```sh
python tools/setup.py --expected-revision '<verified-commit-sha>' --non-interactive --skip-desktop
```

Run this from the clean verified checkout with Python 3.11 or newer. The command still uses the selected service, agent and model choices; headless means no desktop, not no service or model downloads. Neither bootstrap wrapper currently forwards `--skip-desktop`.

With an expected revision supplied and no headless marker, setup attempts a verified desktop asset for the exact version/revision. The desktop result appears in the final installer output and in `setup-report.json`. An unreleased development commit may have no matching asset even if the service installation succeeds. For source builds and manually verified binary installation, see [Desktop](DESKTOP.md).

## Agent instructions

Setup writes MCP manifests and instructions from the active configuration. Use the [provider integration matrix](PROVIDER_INTEGRATION_MATRIX.md) for host locations and [MCP and agents](MCP_AND_AGENTS.md) for the current workflow. Do not paste an old static tool catalog into every project.

After changing relevant feature/model settings, regenerate from the active installation:

```sh
python tools/hubctl.py generate --install
```

Generated stdio entries define the adapter command, environment and working directory; a selected HTTP MCP entry contains a URL instead. Regardless of transport or `cwd`, repository-scoped calls must pass the caller's explicit absolute `root`; the installation directory is not the project root. A global host manifest and a project-local manifest need not use the same `cwd`. Check the installed manifest rather than inferring scope from process location.

## Verify the installed instance

Change to the managed installation and use its Python environment. With the default location, Windows PowerShell:

```powershell
Set-Location "$HOME\.local-ai-hub"
& .\.venv\Scripts\python.exe tools/hubctl.py service-status
& .\.venv\Scripts\python.exe tools/hubctl.py status --json
& .\.venv\Scripts\python.exe tools/doctor.py --json
Invoke-RestMethod 'http://127.0.0.1:11435/health'
```

macOS/Linux:

```sh
cd "$HOME/.local-ai-hub"
.venv/bin/python tools/hubctl.py service-status
.venv/bin/python tools/hubctl.py status --json
.venv/bin/python tools/doctor.py --json
curl --fail http://127.0.0.1:11435/health
```

Use the configured port when it differs. Confirm the reported version, selected backend, effective configuration, single service identity and any failed/partial setup components. `/health` is liveness; `/ready` is readiness; neither proves model output quality or complete desktop functionality. Open the desktop and reconnect a client, then make a bounded read against the intended project root. Only claim checks actually performed.

HTTP binds only to `127.0.0.1`; no Hub API token is needed. Host/origin and root/operation validation still apply. See [Security model](SECURITY_MODEL.md).

## Python package and development

`python -m pip install .` installs the Python package and its console entrypoints. It does not reproduce the managed installer, service registration, native binary or host integration. `local-ai-hub --config /absolute/path/config.toml` runs the service entrypoint.

For development, install `.[dev]` in a separate environment. Optional extras are declared in [`pyproject.toml`](../pyproject.toml): `ast-index`, `local-nlp`, `intel-accelerators`, `laya-runtime`, `token-economy`, `performance`, `native`, and `profiling`. Laya's managed installer uses a separate `tool-envs/laya` environment. The `native` extra supplies Cython; it does not build the experimental extension automatically.

Follow [CONTRIBUTING.md](../CONTRIBUTING.md) and [Testing](TESTING.md) for source checks. Source tests and installed-instance verification are separate forms of evidence.

## Optional standalone tool: CodeGraphContext

CodeGraphContext is a separate tool with no Hub backend or installer integration. If independently wanted, use its [official installation guide](https://codegraphcontext.github.io/getting-started/installation/) and configure it directly with the agent that should use it; it is not part of the Hub's `local-ai` MCP entry.

For optional tests that use PyTorch or Pillow, install the `ml-tests` extra in a separate environment. See [Testing](TESTING.md) for the selection.

For programmatic use of the Hub, see the [Python SDK](PYTHON_SDK.md).
## Windows setup executable

For a tagged stable release on Windows x64, download the Authenticode-signed
`LocalAIHub-Setup.exe` from that release's assets. The wizard can install missing
Git and Python through Windows App Installer and fetches the exact commit
embedded in the executable. It uses the managed installer for both clean
installation and repair.

The first screen reads the Windows processor, memory and graphics inventory
before downloading anything. Leave the hardware profile on Automatic or select
it manually. During preparation, the Hub checks the available accelerators and
builds the recommended selection for that profile.

Recommended setup installs the Hub and desktop, offers to connect detected
coding agents, and preselects local inference and semantic search on fresh
default installations. Downloads start when you confirm the review. The
optional components follow their prerequisites, hardware profile and detected
coding agents. For example, OpenVINO follows the configured Intel route and
Laya is selected on every hardware profile when enabled and configured.
Setup can download its pinned weights separately from the search models and
verifies a CPU route. Profiling and the optional style policy
remain user choices. Custom setup adds paths, ports, service, hardware and
backends, individual Ollama downloads, model IDs by role, optional tooling,
per-agent integrations and Hub feature switches. Standalone Codex HTTP,
local diagnostics, image understanding and audio transcription have dedicated
controls. Import a TOML file for additional settings such as model devices,
indexing rules and execution limits.

On the Coding agents page, pick the profile directory the client actually
reads. Claude's user MCP JSON and Devin's global instructions can be selected
separately. For portable VS Code, a specific VS Code profile, or another MCP
client, add the exact configuration file on the **Other MCP files** tab and
select its JSON format. Review the resolved paths before installing. Setup
merges Hub entries and keeps unrelated settings. Some native plugins still
require activation from the selected client after setup.
The extra-file merge requires standard JSON. Review flags configurations with
comments or invalid structure before setup touches them.

The audio option configures the Hub's transcription feature. The wizard reports
a missing Whisper CLI as a prerequisite.

The review shows the hardware profile, backend rationale, selected and skipped
components, planned models and free space. Sizes appear where the Hub catalog
provides them. Setup displays the current phase separately from the detailed log.

Review the changes before installing. The final screen shows the setup log,
the outcome of the service readiness probe when selected, and any manual steps.
Rerun the same wizard to repair or retry. Resume reloads the choices from the
last attempted installation for that release so you can review them again.
Existing data directories stay in place.
Use [Installer recovery](INSTALLER_RECOVERY.md) for rollback or a confirmed
full reinstall.

Developers can build the installer with the .NET 10 SDK. Use a clean, published
release commit containing both the wizard and its Python setup adapter for a
real install. An unsigned local build is suitable for the CI-style render check.
The wizard does not perform an installation during that check.

Release CI also runs setup on a disposable Windows runner. It installs the
core with the CPU profile and model downloads disabled, verifies readiness
through a generated portable MCP configuration, and runs repair to check that
state and the client's existing MCP entries survive. The release includes the
acceptance receipt for its exact commit. Installing the desktop from a
published release and activating individual clients are separate checks.

```powershell
dotnet publish windows-installer/LocalAiHub.Setup.csproj -c Release "-p:HubRevision=$(git rev-parse HEAD)" --artifacts-path "$env:TEMP/local-ai-hub-setup-build" -o "$env:TEMP/local-ai-hub-setup"
```
