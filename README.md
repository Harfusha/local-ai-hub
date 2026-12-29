# Local AI Hub

[![Support Local AI Hub on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/harfusha)

**Release status:** release candidate **8.2.1**, as recorded in [`RELEASE.json`](RELEASE.json). `master` is the development branch; a version number or an older test report does not establish that the current revision is ready to deploy.

Local AI Hub **8.2.1** is a local service for coding agents. It indexes repositories, retrieves source evidence, supplies optional local inference, and tracks plans, task progress and verification. A native Rust desktop and the CLI provide operator controls; agents connect through MCP or the Python/HTTP API.

> **Current checkout:** assess the exact revision using its [CI checks](https://github.com/Harfusha/local-ai-hub/actions/workflows/ci.yml). The guides describe the checked-in interfaces, not a successful deployment of this candidate. Choose a revision with passing release and installed-runtime checks before upgrading a working installation.

## What you can use it for

| Workflow | Hub capability | Guide |
| --- | --- | --- |
| Understand a repository | Deterministic facts, text search, AST/symbol relationships, optional Serena and semantic retrieval | [Code index](docs/CODE_INDEX.md) |
| Build useful agent context | Bounded, revision-aware context packs and exact source/artifact slices | [MCP and agents](docs/MCP_AND_AGENTS.md) |
| Keep work resumable | Repository-backed plans, Agent OS tasks, checkpoints, memory and evidence-backed completion | [Desktop task and plan walkthrough](docs/DESKTOP.md#understand-a-task) · [verified execution](docs/VERIFIED_EXECUTION.md) |
| Review and organize changes | Git snapshots, logical groups, staging previews and verified commit sequences | [Git Change Intelligence](docs/GIT_CHANGE_INTELLIGENCE.md) |
| Run local models | Hardware-profile routing, configured inference backends, and Nomic v2 MoE hybrid retrieval | [Model capabilities](docs/MODEL_CAPABILITIES.md) |
| Inspect the service | Select registered projects by name with Ctrl/Cmd+L, inspect index metadata or search knowledge records, view loaded models or trace a request into service logs | [Project selector](docs/DESKTOP.md#find-your-work) · [models and benchmarks](docs/DESKTOP.md#models-and-benchmarks) · [request walkthrough](docs/DESKTOP.md#follow-a-request) · [dashboard feature parity](docs/DESKTOP_PARITY.md) |
| Maintain the installation | Review an update, transfer a project index or export encrypted diagnostics from the desktop | [Updates and transfers](docs/DESKTOP.md#updates-and-transfers) |
| Review a browser tab | Local current-tab capture with privacy-redacted, screenshot-only and explicit full-capture modes | [Capture extension](browser_bridge/README.md) |
| Reduce repeated context | Indexed reuse, bounded output and token accounting against measured baselines | [Token economy](docs/TOKEN_ECONOMY.md) |

Capabilities depend on enabled features, the hardware profile, installed models and the selected backend. A configured route is not proof that a model is installed, that inference succeeded, or that its output meets a quality target. See [FEATURES.md](FEATURES.md) for scope and limitations.

## Install

**Windows x64:** The latest public stable release, [v5.1.4](https://github.com/Harfusha/local-ai-hub/releases/tag/v5.1.4), provides GitHub-generated source archives only; it has no uploaded `LocalAIHub-Setup.exe`. Install the service from a clean verified source checkout using the [Windows instructions](docs/INSTALLATION.md#choose-the-source-revision), with `-SkipDesktop` for a headless install. Build the optional [native desktop](docs/DESKTOP.md#build-and-launch) from source. A signed graphical installer is a future release deliverable and will be linked here when published.

Use Windows, macOS or Linux with Git and Python 3.11 or newer. The bootstrap can attempt Python installation through the platform package manager. A GPU is optional for the core service. Native desktop builds additionally require Rust and platform graphics libraries.

Start from a **clean checkout of the release or commit you have verified**:

```sh
git clone https://github.com/Harfusha/local-ai-hub.git
cd local-ai-hub
# Select the verified release/tag or commit before running setup.
```

Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Interactive -Profile auto
```

macOS/Linux:

```sh
sh ./install.sh --interactive --profile auto
```

These commands explicitly open the wizard to select runtime components, model provisioning and agent integrations. Supplying a profile without `--interactive` / `-Interactive` instead uses saved choices and defaults. Setup normally installs into `~/.local-ai-hub`, preserving an existing configuration on reruns. With service installation selected, it creates one per-user service shared by all clients. Standard MCP entries use lightweight stdio adapters; standalone Codex can use the explicitly enabled local HTTP MCP transport. Model downloads and optional components follow the selected choices and configuration.

Read [Installation](docs/INSTALLATION.md) for prerequisites, exact revision selection, headless setup, backend choices and verification. [Installer recovery](docs/INSTALLER_RECOVERY.md) covers updates, migrations and rollback. Ready-to-use agent prompts: [install](docs/INSTALL_PROMPT.md) and [update](docs/UPDATE_PROMPT.md).

## Start and inspect

From the active installation directory with its `.venv` activated:

```sh
python tools/hubctl.py status --json
python tools/hubctl.py service-status
python tools/doctor.py --json
python tools/hubctl.py desktop
```

The default HTTP endpoint is `http://127.0.0.1:11435`. `/health` reports liveness and `/ready` reports startup readiness. The operator UI is the native desktop, not an HTTP dashboard. Closing the desktop leaves the shared service running.

The desktop command requires a matching installed binary or a source release build:

```sh
python tools/desktop_cargo.py
```

Run this from the source checkout. It builds only: it neither installs nor launches the desktop. An installed binary may still take precedence.

See [Desktop build and launch](docs/DESKTOP.md#build-and-launch) for installation paths, platform dependencies and current acceptance limits.

To search repository knowledge in the desktop, select a registered project in the toolbar and open **Project knowledge**. **Index inventory** shows per-project index metadata; **Search project knowledge** opens Knowledge for the selected project and stays disabled on aggregate scope. See the [project and Knowledge walkthrough](docs/DESKTOP.md#find-your-work) and [Knowledge details](docs/DESKTOP.md#knowledge).

Query `business logic` in Knowledge to read a project's current draft and
citations. The [business logic guide](docs/BUSINESS_LOGIC.md) also explains
how to export a consolidated Markdown report and interpret its coverage.

For copyable Projects→Knowledge, Request→Trace/log and model-inspection walkthroughs, see the [native desktop workflow examples](docs/examples/native-desktop-workflows.md). Each example marks which steps were visually exercised and which still need candidate acceptance.

## Configuration and local models

The complete defaults live in [`src/local_ai_hub/defaults.toml`](src/local_ai_hub/defaults.toml). The active `config.toml` overrides hardware-profile defaults; `config.runtime.toml` beside it contains operator overrides. Existing configuration files require their version header:

```toml
[local_ai_hub]
config_schema_version = 1

[hardware]
profile = "auto"

[ollama]
enabled = false

[llama_cpp]
mode = "auto"
```

`auto` chooses among `cpu`, `integrated`, `low`, `balanced`, `medium`, `high` and `max` hardware profiles. Ollama is disabled by default. With Ollama disabled, llama.cpp `auto` discovers an existing eligible endpoint, `on` opts into a managed pinned runtime/model, and `off` disables that backend. Neural reranking has been retired. Retrieval combines deterministic hybrid fusion with embeddings; `nomic-ai/nomic-embed-text-v2-moe` (Matryoshka 256d) is supported and prepared as the unified target family, while `defaults.toml` temporarily retains `Harfusha/local-ai-hub-bge-small-en-v1-5-code` for compatibility with existing 384d indexes until non-destructive reindex and verified NPU/ONNX exports complete.

The configured preprocessing model is separate from foreground role routing. Check the current [model matrix](docs/MODEL_CAPABILITIES.md), [configuration guide](docs/CONFIGURATION.md) and installed inventory before changing either. No fixed performance or accuracy claim follows from a profile name.

## Connect coding agents

The public interface has **up to seven MCP tools**. Feature and profile gates determine which tools and actions appear in the live schema:

| Tool | Purpose |
| --- | --- |
| `local_ai_status` | Compact service and model readiness |
| `local_ai_repo` | Repository evidence, source relationships, context and scoped operations |
| `local_ai_task` | Enabled local semantic, evaluation and async actions |
| `local_ai_rag` | Repository-bound retrieval and document ingestion |
| `local_ai_coord` | Plans, execution tasks, leases, memory and verification |
| `local_ai_work` | Bounded work submission when enabled, plus work-order lifecycle |
| `local_ai_artifact` | Stored evidence and bounded exact slices |

Setup generates host integration for supported clients, including Codex, Claude Code, Gemini/Antigravity, Cursor, Windsurf, VS Code/Copilot, Devin Local and OpenCode. The [provider matrix](docs/PROVIDER_INTEGRATION_MATRIX.md) describes the supported routes. Do not infer live host connection or trust from a generated manifest alone.

Read the connected server's `tools/list` before choosing an action. Pass an explicit absolute repository `root` for repository-scoped requests. Model advice does not replace source evidence, command results or final review. Contributor instructions are in [AGENTS.md](AGENTS.md); integration and agent workflows are in [MCP and agents](docs/MCP_AND_AGENTS.md).

## Data and local access

One installation serves one local owner. HTTP binds to `127.0.0.1` and needs no Hub API token. There is no remote Hub control mode. Explicit repository identity, path validation, host/origin checks, action contracts and mutation checks still apply; see [Security model](docs/SECURITY_MODEL.md).

Repository plans and canonical project records live under each project's `.local-ai-hub/`. Machine-local state under `server.state_dir` includes indexes, projections, operational data and logs. Back up both repository records and installation state; a derived index alone is not a task backup. [Operations](docs/OPERATIONS.md) describes the storage and recovery boundaries.

Captured request/response bodies, local model thinking and support archives can contain private project content. Their availability depends on recording settings and retention. The desktop displays captured data; it cannot reconstruct content that was never recorded.

## Laya advisory decisions

Laya is an optional local advisory runtime. Its configured, hash-pinned checkpoint and dependencies must be available before an eligible request can use it. It loads lazily and unloads after the configured idle period. Deterministic validation and permissions remain authoritative; model quality requires independent evaluation.

A typed MCP request uses `local_ai_coord` arguments such as:

```json
{
  "action": "laya_decision",
  "root": "C:/path/to/repository",
  "laya_operation": {
    "action": "evaluate_decision",
    "decision": {
      "category": "context_budget",
      "evidence_ids": ["<authorized-evidence-id>"],
      "options": ["compact", "standard", "expanded"],
      "state": {"current_tokens": "1200"},
      "training_content": {
        "task_input": "<useful task text>",
        "model_response": "<bounded answer text, when useful>",
        "tool_output_excerpt": "<bounded tool result, when useful>"
      }
    }
  }
}
```

Replace the root and evidence IDs with actual authorized values. Request advice can be taskless; supervised candidate capture and lifecycle decisions require their real task/session scope. The [HTTP API](docs/HTTP_API.md), [configuration guide](docs/CONFIGURATION.md) and [evaluation protocol](docs/agent-evaluation/laya-annotation-protocol.md) describe the distinct request, capture and evaluation contracts.

## Documentation and development

Start with the [documentation index](docs/README.md). It distinguishes current usage guides from design proposals, historical audits and revision-bound evidence.

For development, use a separate virtual environment and the [contributor guide](CONTRIBUTING.md). Run checks relevant to the changed scope; the full test suite is opt-in. Documentation, generated instructions and examples must stay aligned with their source contracts; see [documentation maintenance](docs/DOCUMENTATION.md).

## License

[MIT](LICENSE). Dependency and bundled-asset notices are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
