# Installation

[Documentation index](README.md) · [Configuration](CONFIGURATION.md) · [Recovery and updates](INSTALLER_RECOVERY.md)

These instructions describe the current source bootstrap and the checked-in Windows wizard. The latest public stable release, [v5.1.4](https://github.com/Harfusha/local-ai-hub/releases/tag/v5.1.4), has GitHub-generated source archives but no uploaded `LocalAIHub-Setup.exe`. Until a signed wizard is published under a verified stable release, use the source-based steps below. The checked-in `master` is a release candidate; select a verified release or exact commit before changing a working installation.

On Windows x64, no signed graphical installer is currently published; follow
[Choose the source revision](#choose-the-source-revision) for installation and
see [Windows setup executable](#windows-setup-executable) for its status.

## Codex MCP transport

Fresh installs and upgrades default to one standalone Codex MCP server
using `http://127.0.0.1:11436/mcp` (or the configured `mcp_http.port`).
Setup verifies the HTTP handshake first. If it fails, setup stops before
changing Codex configuration. Profiles without the optional plugin or with
it disabled use the standalone route alone. For an enabled plugin, setup
keeps skills and hooks enabled and disables only the bundled Hub MCP server.
The resulting settings for that profile look like this:

```toml
[plugins."local-ai-hub@local-ai-hub"]
enabled = true

[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]
enabled = false

[mcp_servers.local-ai]
url = "http://127.0.0.1:11436/mcp"
enabled = true
```

Setup preserves explicit plugin MCP overrides, unrelated servers such as
Serena, and existing approval settings. If a user-owned route conflicts with
the selected endpoint, setup reports a manual action and preserves the
configuration. Avoid adding duplicate TOML tables. A stale plugin cache does not
prevent a fresh Codex session from using the standalone route, but its skills
and hooks may remain stale. Reconnect affected Codex sessions to use the new
route; refresh a verified plugin cache when safe for updated skills and hooks.
Do not terminate active clients to force migration.

With `mcp_http.enabled = false`, setup retains the intentional stdio route when
no explicit split has been configured. An explicit plugin MCP disable is
preserved and a route mismatch may require manual resolution. Existing custom
or modified manifests and configurations remain subject to ownership checks.
`python tools/verify_agent_handshake.py` reports the exact configured route,
plugin cache freshness and legacy launcher processes independently. A passing
configuration row does not prove that a running Codex session has activated the
route or refreshed skills/hooks.

Run `python tools/verify_agent_handshake.py --probe-hub --probe-mcp-http`
from the Hub Python environment to check both listeners. Without an install
manifest, `--probe-hub` checks listener readiness only. A legacy response
may omit `success`, but an explicit value must be `true`. With a manifest,
the probe also requires a matching installation, version and runtime source
fingerprint. The HTTP probe opens its own MCP session, compares the tool
catalog with the configured source and closes the session.

## Requirements

- Windows, macOS or Linux; Python 3.11 or newer with `venv` and `ensurepip`.
- **Git is required by the bootstrap** to verify the source revision and clean working tree.
- Network access for selected packages, optional tools and permitted model downloads.
- A GPU is optional for the core service. Individual inference/accelerator routes have their own drivers, packages and model requirements.
- For the optional desktop: a native binary, or Rust plus platform graphics libraries to build one; see [Desktop](DESKTOP.md#build-and-launch). The service and agent integration also support headless installation.

The bootstrap probes Python 3.14 through 3.11 and may attempt installation with the platform package manager. Package-manager operations can require administrator privileges. The Hub service itself is installed per user.

Run setup with system Python or a separate source development environment. An
update must not run from the managed installation's own `.venv`, which setup
may need to replace or restore.

A source update reuses a valid environment with the same recorded Python
major/minor version. If that version differs from the selected external Python,
or the environment metadata or interpreter is missing or unusable, setup keeps
the old environment for recovery and creates a fresh one. Setup reapplies the
selected optional components after rebuilding the environment. This does not require
full reinstall or deletion of Hub state and models; normal link/junction checks
still apply.

## Choose the source revision

For personal local use, install from the checkout you already use. No manually supplied hash or separate release review is required. The bootstrap uses the current clean checkout by default; `--expected-revision` is optional and useful only when you need to verify one known revision. Both bootstrap scripts reject a dirty installer source so they do not install a different tree than the one identified by Git.

```sh
git clone https://github.com/Harfusha/local-ai-hub.git
cd local-ai-hub
git status --short
git rev-parse HEAD
```

If you choose to pin a known commit, pass its full 40-character SHA. Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Interactive -Profile auto -ExpectedRevision "<verified-commit-sha>"
```

macOS/Linux:

```sh
sh ./install.sh --interactive --profile auto --expected-revision '<verified-commit-sha>'
```

Replace the placeholder with the verified revision. `--expected-revision` / `-ExpectedRevision` checks the current checkout; it does not switch branches or fetch a commit. Without that argument, the bootstrap uses the current clean checkout's commit.

The examples explicitly open the wizard. With no explicit profile or component flags, an interactive terminal also opens it automatically. Supplying `--profile` / `-Profile` or a component skip flag suppresses that automatic choice unless `--interactive` / `-Interactive` is present. For scripted setup, use `--non-interactive` / `-NonInteractive` with the intended flags; saved choices and defaults supply the rest. Confirm the selected components in the setup report.

Both wrappers validate their options before installing prerequisites. Conflicting
interactive or desktop modes, missing configuration/choice files and malformed
revision values fail immediately. Quote paths containing spaces; each path is
forwarded as one argument.

## Development install from a dirty working tree

Use `install-dev.ps1` when you intentionally need to install current development
files before committing them. It checks the exact base `HEAD` revision, then
passes an explicit dev-only dirty-source opt-in to `tools/setup.py`. The normal
`install.ps1` and `install.sh` remain clean-source only.

```powershell
.\install-dev.ps1 -Profile auto -WithDesktop -DryRun
.\install-dev.ps1 -Profile auto -WithDesktop
```

Use `-SkipAgentConfig` to preserve existing agent configurations and generated
provider files during a development update. It forwards `--skip-agent-config`
to setup. Existing ownership conflicts still require separate reconciliation
before those provider files can be updated.

The dev wrapper uses the configured install directory and normal update
transaction, preserving the existing config and state unless you explicitly
provide `-Config`. It never requests a full reinstall. Model pulls and local NLP
preloads are skipped by default; `-AllowModelDownloads` opts into them. The
installer still verifies that `HEAD` matches `-ExpectedRevision` when supplied.
Dirty source changes are intentionally installed, so review the printed dirty
entry count and use this only for a development installation. To stage a
reviewable candidate from selected dirty files, pass each repository-relative
path with `-CandidatePaths`. The wrapper creates a temporary local clone pinned
to the current `HEAD`, overlays only those dirty regular files, checks that the
candidate contains exactly those paths, then runs the same update transaction
from that candidate. It prints each candidate file's SHA-256; deleted files are
listed as deleted:

```powershell
.\install-dev.ps1 -CandidatePaths path/to/dirty-source.py,path/to/dirty-test.py -Profile auto -DryRun
```

Replace example paths with files that are dirty in current checkout.
Candidate mode accepts modified, untracked, or deleted files. It rejects clean
paths, duplicate paths, directories, links, renames, and paths outside the
checkout. Dry run creates and verifies the candidate, prints exact paths and
command, then removes the temporary clone without invoking setup. Omit
`-CandidatePaths` to keep existing full dirty checkout behavior.

## What setup creates

By default, setup writes a managed installation at `~/.local-ai-hub` with its own `.venv`, configuration, generated integrations and `setup-report.json`. `server.state_dir` defaults to `~/.local-ai-hub/state`; `setup.install_dir` can change the installation directory. The source checkout and the managed installation have different roles.

Setup does not create extra copies of existing agent configuration or state by
default. Set `setup.backup_existing_configs = true` when you want those copies.

The managed payload also includes the shipped `browser_bridge/` capture
extension and `docs/` guides. They are updated and restored in the same
transaction as the runtime files, so the installed browser assets and local
recovery instructions match the installed source revision.

To move an existing installation to a fresh managed directory, use
`-MigrateFrom` with the old installation root, `-InstallDir` with a new
absolute target, and `-Config` with the old installed `config.toml`. Include
`-PreserveCurrentState` to retain the same state directory and transfer its
verified owner marker transactionally. Migration requires the old persistent
service registration and refuses an occupied target, changed state path,
unverified owner, or failed service replacement. It stops only the verified old
Hub, leaves managed Ollama running, then replaces the single persistent startup
entry with the new root. On activation failure, setup restores the old state
owner, service registration and runtime before reporting rollback complete.
The old installation directory remains in place for recovery; remove it only
after separately reviewing its remaining files.

```powershell
.\install.ps1 -ExpectedRevision "<verified-commit-sha>" `
  -Config "$env:USERPROFILE\.local-ai-hub\config.toml" `
  -MigrateFrom "$env:USERPROFILE\.local-ai-hub" `
  -InstallDir "$env:LOCALAPPDATA\LocalAIHub" `
  -NonInteractive -PreserveCurrentState -LeaveManagedOllamaRunning `
  -SkipModelPull -SkipOllamaInstall -SkipLocalNlpPreload -SkipLayaRuntime
```

Use `-ArchiveIncompleteRecovery` only when the previous-update guard reports the
exact sibling recovery path and inspection confirms it contains one incomplete
`.venv` only. Setup first verifies the old Hub is ready under its recorded install
identity, reports no active model or queued/in-flight work, and confirms the
existing state owner. A complete recovery environment, unknown files, links,
changed ownership, or failed idle check still stops migration. After that
preflight, setup atomically moves the recovery directory to a digest-named
sibling archive and verifies every entry and file hash. It never deletes or
rewrites the archived bytes; if verification fails, setup attempts to restore
the original path and reports both paths if restoration fails.

Setup checks the installation and data paths before replacing files. Neither may
overlap the source checkout or replace the user's home directory. The data
directory can live under the installation as `state/` or on a separate drive;
it cannot overlap managed code, `.venv`, `tool-envs` or other files replaced by
setup. Files, symlinks and Windows junctions in those directory paths produce a
specific error before installation starts.

The wizard detects devices and proposes capability-based backend and model choices before provisioning. You can edit recommendations or skip optional model downloads. It also offers optional Python packages, Serena, Token Economy, agent integrations and companion skills. Each selected agent has separate MCP, skills and global-instruction choices. Setup preserves unrelated host configuration and reports manual actions when a managed change cannot be completed safely.

Selected companion skills include the generated `local-ai-orchestrator`, Token Economy helpers and static companion skills. Installing a skill does not establish host trust, load it into an existing session or install third-party lifecycle hooks. Reopen the configured client and verify the actual MCP connection.

When service installation is selected, setup creates **one per-user supervisor/service** shared by all clients, repositories and worktrees. By default, setup-managed Codex sessions share a standalone loopback HTTP MCP route after setup verifies its handshake, with the enabled native plugin retained for skills and hooks. See [Codex MCP transport](#codex-mcp-transport) for the plugin-scoped disable and intentional stdio configuration. Other stdio clients keep a lightweight adapter per session. The MCP endpoint defaults to port 11436 and is separate from the REST API on port 11435. Multiple stdio adapters are expected when HTTP is disabled or unavailable; multiple Hub daemons for the same installation are not.

The usual platform service identities are Windows `LocalAIHubSupervisor`, macOS `com.localai.hub`, and Linux `local-ai-hub.service`. [Operations](OPERATIONS.md) explains how to inspect the actual registration and distinguish a persistent service from a session-only process.
The HTTP server tracks the supervisor identity verified at startup. If two
consecutive checks confirm that supervisor has exited, the server shuts down
and releases its port. An inconclusive process lookup leaves the server running.
This check remains active when the disabled marker is ignored.

On Windows, the default configuration owns the logon registration. If Task Scheduler registration is denied, the per-user Run-key fallback is used only when its complete command fits the legacy 260 UTF-16-unit limit; otherwise setup keeps a detached or already-running supervisor and does not claim that logon startup was registered. An alternate configuration runs with a detached supervisor.

When setup installs the managed native desktop, it registers a per-user login
item that opens the desktop in the tray. Later desktop updates refresh the
owned item's executable path. If you turn off desktop startup, updates respect
that choice. Setup preserves unrelated login items.

The desktop login item is independent of the optional Hub service. Without
service registration, a stdio MCP adapter can start the shared Hub on its
first request. The tray reads the same configured backend and can show Offline
until that backend is available. Hiding or exiting the desktop leaves the Hub
available to MCP clients. A second launch restores the existing desktop window.

## Backend and model choices

| Configuration | Installer/runtime behavior |
| --- | --- |
| `ollama.enabled = false` | Default; the Hub does not install/start Ollama or pull its models. |
| Ollama explicitly selected | Ollama provisioning also depends on startup/fallback settings and selected model-download choices; inspect the report. |
| Ollama disabled, `llama_cpp.mode = "auto"` | Detect an existing eligible local endpoint; do not provision a runtime. |
| Ollama disabled, `llama_cpp.mode = "on"` | Opt into a managed pinned llama.cpp runtime and model under the state directory. |
| `llama_cpp.mode = "off"` | Disable llama.cpp. |
| Embedding `auto` | Choose among installed compatible providers/devices for Nomic Embed Text v2 MoE (256d); optional dependencies and cached/downloadable weights still matter. |
| Decision engine | Uses the configured classical lightweight CPU route; setup does not provision a neural Laya checkpoint or a separate GPU runtime for decisions. |

The ordinary provider choices above are separate. An explicitly configured experimental managed CUDA/Ollama mixed route is described in [the advanced runtime guide](LLAMA_CPP_SYCL.md); it has additional model, residency and admission requirements. Setup does not silently switch providers to hide a failure. The default retrieval models, revisions and hashes are declared in [`defaults.toml`](../src/local_ai_hub/defaults.toml). Preprocessing uses its own configured model. Foreground roles use observed device capabilities and resource limits; setup presents recommendations as estimates and preserves configured selections.

OpenVINO installation is conditional on configuration, hardware and install flags. Other GPU runtimes and vendor drivers are external prerequisites. See [Configuration](CONFIGURATION.md) and [Intel llama.cpp SYCL](LLAMA_CPP_SYCL.md).

The decision engine runs on CPU. GPU model recommendations for foreground inference, vision and preprocessing are separate routes with their own exact backend and resource checks; selecting them does not install a neural decision model.

## Useful setup options

Run `python tools/setup.py --help` in the source checkout for the authoritative argument list. The shell bootstrap accepts the common install flags below with the same spelling; PowerShell uses the names in the middle column. Generation-only and targeted host-maintenance commands use Python directly.

| Python / shell option | PowerShell bootstrap | Effect |
| --- | --- | --- |
| `--profile auto\|cpu\|integrated\|low\|balanced\|medium\|high\|max` | `-Profile` | Select profile detection or an explicit profile. `auto` remains automatic after hardware detection. |
| `--config PATH` | `-Config PATH` | Import/replace configuration, including custom installation/data paths; ordinary reruns preserve the installed configuration. |
| `--setup-choices PATH` | `-SetupChoices PATH` | Supply explicit component choices as a JSON object; requires non-interactive mode. |
| `--ollama-model ID` | `-OllamaModel` | Limit provisioning to configured Ollama models. Repeat the shell/Python flag for multiple IDs; PowerShell accepts a string array. |
| `--skip-model-pull` | `-SkipModelPull` | Skip model-pull work for this run. Check separate NLP preload/download choices too. |
| `--skip-local-nlp-preload` | `-SkipLocalNlpPreload` | Skip local NLP model preloading. |
| `--skip-tools` | `-SkipTools` | Skip Serena installation. |
| `--skip-token-economy` | `-SkipTokenEconomy` | Skip Token Economy packages and external CLI helper probes. |
| `--skip-agent-config` | `-SkipAgentConfig` | Skip host integration for this run. |
| `--skip-companion-skills` | `-SkipCompanionSkills` | Skip companion skills and associated pinned Superpowers deployment. |
| `--skip-service` | `-SkipService` | Skip service registration and setup's Hub restart. An existing runtime can still be stopped for the payload update. |
| `--leave-managed-ollama-running` | `-LeaveManagedOllamaRunning` | For this update only, stop Hub and supervisor without asking the service to stop Ollama. Ollama process state is not verified by this option; Hub owner and listener checks still block an unconfirmed stop. |
| `--skip-desktop` | `-SkipDesktop` | Keep the installation headless and persist `.desktop-disabled`. |
| `--with-desktop` | `-WithDesktop` | Install a matching verified desktop and clear the headless marker after success. |
| `--generate-only` | Use Python directly | Regenerate/install selected host artifacts without reinstalling runtime dependencies or the service. |

Component skip flags override that run without replacing saved wizard preferences
or disabling the corresponding persistent configuration. Explicit wizard or JSON
choices are saved for subsequent setup. Partial JSON choices change only the
specified persistent settings and preserve unrelated installed policies.
Existing configuration takes precedence
over stale saved preferences for settings it owns; package-only choices remain
available from preferences. `--skip-desktop` is a persistent exception: it writes
`.desktop-disabled` for later setup/update runs. `--skip-service` does not
unregister an existing service or prevent a later explicit start; it leaves
startup to the operator. Avoid full reinstall for routine updates; it deletes
managed state and requires the dedicated confirmation described in
[Recovery](INSTALLER_RECOVERY.md#full-reinstall-and-data-deletion).

Managed setup checks that the source tree's `defaults.toml` and
`src/local_ai_hub/defaults.toml` match byte for byte before replacing a
runtime. A mismatch can change the running package fingerprint during
agent generation. After the swap, managed setup checks the installed
copies against the original bytes again before generating agent files.
If they changed, generation stops without overwriting them. Use a
consistent release or clean source revision.
Keep local settings in `config.toml`.

The Windows wizard reports a failed final service check in `readiness_reason`
and in the setup log. `installation_mismatch` means a different installation
answered. `runtime_source_mismatch` means the running package differs from
the installed files. A null reason can also mean the check was skipped.
Only `ready: true` confirms that the final check passed.
When service setup was selected, a missing, invalid or failed check keeps
the wizard draft and offers **Review and retry**. Skipping service setup
requires an explicit null readiness result.

For a headless source installation, use the platform bootstrap:

```sh
sh ./install.sh --expected-revision '<verified-commit-sha>' --non-interactive --skip-desktop
```

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -ExpectedRevision "<verified-commit-sha>" -NonInteractive -SkipDesktop
```

Run this from the clean verified checkout. The command still uses the selected
service, agent and model choices; headless means no desktop, not no service or
model downloads. Supply `--config '/absolute/path with spaces/hub.toml'` or
`-Config 'C:\path with spaces\hub.toml'` to import your own TOML. Use
`--with-desktop` / `-WithDesktop` on a later run to add the desktop.

With an expected revision supplied and no headless marker, setup attempts a verified desktop asset for the exact version/revision. The desktop result appears in the final installer output and in `setup-report.json`. An unreleased development commit may have no matching asset even if the service installation succeeds. For source builds and manually verified binary installation, see [Desktop](DESKTOP.md).

## Agent instructions

Setup writes MCP manifests and instructions from the active configuration. Use the [provider integration matrix](PROVIDER_INTEGRATION_MATRIX.md) for host locations and [MCP and agents](MCP_AND_AGENTS.md) for the current workflow. Do not paste an old static tool catalog into every project.

After changing relevant feature/model settings, regenerate from the active installation:

```sh
python tools/hubctl.py generate --install
```

To refresh only already-installed, Hub-owned global instruction blocks, without
changing MCP routes, hooks, plugin caches, skills or the running service:

```sh
python tools/hubctl.py refresh-policy --all-agents
python tools/hubctl.py refresh-policy --client codex --apply
python tools/hubctl.py refresh-policy --all-agents --apply
```

The first command is read-only. The explicit apply command checks current
ownership and refuses edited, linked, ambiguous or unowned blocks; it preserves
all unmarked user content and respects configured backups. It targets the
current account (including explicit configured provider paths) for Codex,
Claude, Gemini/Antigravity and OpenCode. The result reports missing or
unconfirmed targets individually; it does not install missing integrations.
A running client may still need to reload its instructions. A separate
reviewed provider refresh is required for installed skill/plugin changes.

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

`python -m pip install .` installs the Python package and its console entrypoints. It does not reproduce the managed installer, service registration, native binary or host integration. `local-ai-hub --config /absolute/path/config.toml` runs the service entrypoint. To generate agent artifacts, use `local-ai-hub --config /absolute/path/config.toml --generate --output-dir /absolute/path/output`. The `--output-dir` option requires `--generate`; without it, the CLI exits with a usage error before starting the service.

For development, install `.[dev]` in a separate environment. Optional extras are declared in [`pyproject.toml`](../pyproject.toml): `ast-index`, `local-nlp`, `local-nlp-onnx`, `intel-accelerators`, `laya-runtime`, `token-economy`, `performance`, `native`, and `profiling`. Ordinary local NLP setup uses `requirements-local-nlp.txt`. Laya's managed installer uses a separate `tool-envs/laya` environment. The `native` extra supplies Cython; it does not build the experimental extension automatically.

Follow [CONTRIBUTING.md](../CONTRIBUTING.md) and [Testing](TESTING.md) for source checks. Source tests and installed-instance verification are separate forms of evidence.

## Optional standalone tool: CodeGraphContext

CodeGraphContext is a separate tool with no Hub backend or installer integration. If independently wanted, use its [official installation guide](https://codegraphcontext.github.io/getting-started/installation/) and configure it directly with the agent that should use it; it is not part of the Hub's `local-ai` MCP entry.

For optional tests that use PyTorch or Pillow, install the `ml-tests` extra in a separate environment. See [Testing](TESTING.md) for the selection.

For programmatic use of the Hub, see the [Python SDK](PYTHON_SDK.md).
## Windows setup executable

The latest public stable release, v5.1.4, has no uploaded
`LocalAIHub-Setup.exe`; a signed graphical installer is not currently available
to download. Use the source-based Windows instructions above and keep
`-SkipDesktop` for a headless service installation. Build the optional native
desktop from source as described in [Desktop](DESKTOP.md#build-and-launch).

When a signed wizard is published with a verified stable release, its download
will be linked here. The wizard source below describes that future release
artifact; an unsigned local build is only suitable for the render check noted
below, not as a production installer.

The first screen reads the Windows processor, memory and graphics inventory
before downloading anything. Leave the hardware profile on Automatic or select
it manually. During preparation, the Hub checks the available accelerators and
builds the recommended selection for that profile.

Recommended setup installs the Hub and desktop, offers to connect detected
coding agents, and offers separate opt-in selections for foreground model
provisioning and semantic search downloads. Both are unchecked on fresh default
installations; foreground provisioning is disabled when no automatic route is
qualified for the hardware. Selected downloads start when you confirm the
review. The optional components follow their prerequisites, hardware profile and detected
coding agents. For example, OpenVINO follows the configured Intel route and
Laya is selected on every hardware profile when enabled and configured.
Setup can download its pinned weights separately from the search models. On
eligible Windows Blackwell systems, setup probes the GPU device. CPU fallback
requires `allow_cpu=true`. The recommended page has a separate checkbox for
Laya, so it can be selected independently from foreground inference and search.
Profiling and the optional style policy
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
The review binds the resolved component choices and desktop preference as well
as configuration and model selection. A change to these inputs requires another
review. Repairs and imported configurations retain their effective download
permissions; initial discovery of a fresh default installation does not grant
download permission by itself.

A selected service must report readiness at the version being installed. A
failed readiness probe makes the result incomplete. Failed optional components
show **Review and retry**; manual plugin activation alone can finish without
reinstalling. Retry refreshes the review against the current installation. A
successfully installed desktop can be opened from the finish screen even when
automatic service startup was not selected.

The complete log is saved under `%LOCALAPPDATA%\Local AI Hub\Setup logs`, with
the temporary directory as a fallback if that location is unavailable. The log
path, **Open full setup log** and **Save setup log** are available on the result
screen. The visible log retains a bounded recent tail; the saved file contains
the complete captured output and survives closing the wizard.

Resume reloads choices from the last incomplete installation for that release
so you can review them again. Existing data directories stay in place. Older
recognized configuration formats are migrated on temporary review copies;
installation publishes the migrated files through the managed update path.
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
