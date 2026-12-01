# Installation

[Documentation index](README.md) · [Configuration](CONFIGURATION.md) · [Recovery and updates](INSTALLER_RECOVERY.md)

These instructions describe the checked-in installer. The current `master` is a release candidate with consolidation repairs tracked in [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13); it is not an accepted production upgrade. Select a release or exact commit with the required passing checks before changing a working installation.

## Requirements

- Windows, macOS or Linux; Python 3.11 or newer with `venv`.
- **Git is required by the bootstrap** to verify the source revision and clean working tree.
- Network access for selected packages, optional tools and permitted model downloads.
- A GPU is optional for the core service. Individual inference/accelerator routes have their own drivers, packages and model requirements.
- A native desktop binary, or Rust plus platform graphics libraries to build one; see [Desktop](DESKTOP.md#build-and-launch).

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
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Profile auto -ExpectedRevision "<verified-commit-sha>"
```

macOS/Linux:

```sh
sh ./install.sh --profile auto --expected-revision '<verified-commit-sha>'
```

Replace the placeholder with the verified revision. Without that argument, the bootstrap uses the current clean checkout's commit. A terminal run opens the installer wizard; `-NonInteractive` on PowerShell or `--non-interactive` on the shell bootstrap uses explicit flags, saved choices and defaults.

## What setup creates

By default, setup writes a managed installation at `~/.local-ai-hub` with its own `.venv`, configuration, generated integrations and `setup-report.json`. `server.state_dir` defaults to `~/.local-ai-hub/state`; `setup.install_dir` can change the installation directory. The source checkout and the managed installation have different roles.

The wizard selects the hardware profile, optional Python packages, Serena, Token Economy, agent integrations, companion skills and model provisioning. Each selected agent has separate MCP, skills and global-instruction choices. Setup preserves unrelated host configuration and reports manual actions when a managed change cannot be completed safely.

Selected companion skills include the generated `local-ai-orchestrator`, Token Economy helpers and static companion skills. Installing a skill does not establish host trust, load it into an existing session or install third-party lifecycle hooks. Reopen the configured client and verify the actual MCP connection.

Setup creates **one per-user supervisor/service** shared by all clients, repositories and worktrees. Each MCP session runs a lightweight stdio adapter forwarding calls to that service. Multiple adapters are expected; multiple daemons for the same installation are not.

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
| `--skip-service` | Skip persistent service registration; setup can still restart the Hub as a user process. |
| `--skip-desktop` | Keep the installation headless and persist `.desktop-disabled`. |
| `--generate-only` | Regenerate/install selected host artifacts without reinstalling runtime dependencies or the service. |

Explicit skip flags apply to that run; saved wizard preferences are retained. `--skip-service` does **not** mean “never start a Hub process”. Avoid full reinstall for routine updates; it deletes managed state and requires the dedicated confirmation described in [Recovery](INSTALLER_RECOVERY.md#full-reinstall-and-data-deletion).

The native desktop is installed from a verified asset for the exact version/revision when available. A failed desktop asset lookup can leave an otherwise installed service usable headlessly; read that result separately. An unreleased development commit may have no matching asset. For source builds and manually verified binary installation, see [Desktop](DESKTOP.md).

## Agent instructions

Setup writes MCP manifests and instructions from the active configuration. Use the [provider integration matrix](PROVIDER_INTEGRATION_MATRIX.md) for host locations and [MCP and agents](MCP_AND_AGENTS.md) for the current workflow. Do not paste an old static tool catalog into every project.

After changing relevant feature/model settings, regenerate from the active installation:

```sh
python tools/hubctl.py generate --install
```

Generated entries define the adapter command, environment and working directory. Regardless of `cwd`, repository-scoped calls must pass the caller's explicit absolute `root`; the installation directory is not the project root. A global host manifest and a project-local manifest need not use the same `cwd`. Check the installed manifest rather than inferring scope from process location.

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

CodeGraphContext is not a Hub dependency or analysis backend. Hub does not install, configure, preprocess, invoke, or report it. Local AI Hub does not install, configure, invoke, monitor or fall back to it. If independently wanted, use its [official installation guide](https://codegraphcontext.github.io/getting-started/installation/). Configure it directly with the agent that should use it; it is not part of the Hub's `local-ai` MCP entry.

For programmatic use of the Hub, see the [Python SDK](PYTHON_SDK.md).
