# Local AI Hub

[![Support Local AI Hub on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/harfusha)

**Release status:** stable release **8.2.1**. See [`RELEASE.json`](RELEASE.json) and the release workflow for verification gates.

Local AI Hub **8.2.1** is a local, deterministic-first tool and inference layer for coding agents such as Codex, Claude Code, Gemini CLI, Cursor, Windsurf, VS Code/Copilot and other MCP clients. Its purpose is to keep repetitive repository discovery, code-relationship analysis, validation, retrieval and bounded local reasoning off the cloud agent's context while sharing the resulting work across agents.

The public interface is intentionally small: **7 MCP tools** (`local_ai_status`, `local_ai_task`, `local_ai_repo`, `local_ai_rag`, `local_ai_coord`, `local_ai_work`, `local_ai_artifact`). Serena is managed behind that surface by default, so agents gain language-aware symbols without paying for additional MCP schemas on every turn.

<<<<<<< HEAD
<<<<<<< HEAD
Local AI Hub 8.2.1 uses one current runtime contract across packaging, HTTP, MCP, telemetry, caches and native desktop state. Token efficiency is accounted end-to-end at the MCP boundary: gross repository/context/output avoidance is measured separately from tool-call and tool-response protocol cost, producing a signed net cloud-token delta. Deterministic/indexed retrieval, context/diff/outline compaction and artifact-backed projection contribute to cloud savings only when an explicit measured baseline exists; diagnostic candidate sizes are not proof that a cloud agent would have read the same payload. Local cache/single-flight reuse is reported separately as local-compute avoidance, and tool-catalog schema exposure is shown as a separate conservative scenario.
=======
Local AI Hub 8.2.1 uses one current runtime contract across packaging, HTTP, MCP, telemetry, caches and operator state. Token efficiency is accounted end-to-end at the MCP boundary: gross repository/context/output avoidance is measured separately from tool-call and tool-response protocol cost, producing a signed net cloud-token delta. Deterministic/indexed retrieval, context/diff/outline compaction and artifact-backed projection contribute to cloud savings only when an explicit measured baseline exists; diagnostic candidate sizes are not proof that a cloud agent would have read the same payload. Local cache/single-flight reuse is reported separately as local-compute avoidance, and tool-catalog schema exposure is shown as a separate conservative scenario.
>>>>>>> origin/feat/git-change-intelligence
=======
Local AI Hub 8.2.1 uses one current runtime contract across packaging, HTTP, MCP, telemetry, caches and desktop state. Token efficiency is accounted end-to-end at the MCP boundary: gross repository/context/output avoidance is measured separately from tool-call and tool-response protocol cost, producing a signed net cloud-token delta. Deterministic/indexed retrieval, context/diff/outline compaction and artifact-backed projection contribute to cloud savings only when an explicit measured baseline exists; diagnostic candidate sizes are not proof that a cloud agent would have read the same payload. Local cache/single-flight reuse is reported separately as local-compute avoidance, and tool-catalog schema exposure is shown as a separate conservative scenario.
>>>>>>> origin/feat/verified-execution-engine

## What it does

- deterministic repository facts, symbols, references, manifests, routes, tests and risk signals;
- default adaptive repository context packs before non-trivial planning, edit, review or test, with reuse-first candidates, evidence IDs, guarded override reasons and bounded deterministic/local-model composition;
- managed **Serena** semantic-symbol indexing/querying;
- checkpointed background preprocessing that warms built-in indexes, Serena, RAG and compact project cards;
- read-only local-model explorer/worker/critic tools that can use the same Serena/index/RAG layers;
- durable whole-task orchestration with dependency planning, transactional edits, validation, whole-task verification and compact/lazy handoff;
- Git Change Intelligence for Git-visible worktree snapshots with explicit incomplete states, bounded server-side continuation, uncertainty-aware change/dependency context and exact-tree commit planning; incomplete observations and missing verification receipts keep publication blocked. Operator flow and CLI: [docs/GIT_CHANGE_INTELLIGENCE.md](docs/GIT_CHANGE_INTELLIGENCE.md).
- local semantic retrieval and reranking with persistent caches plus optional Intel NPU/iGPU OpenVINO acceleration;
- host-native command execution for bounded tests/lint/builds with Agent OS receipt minting;
- exact evidence IDs and artifact-backed large responses;
- model-affinity scheduling, bounded fallbacks and optional local backends (Ollama is disabled by default);
- automatic hardware profile selection across Windows, macOS and Linux, including NVIDIA, AMD, Intel and Apple graphics detection;
- metadata-only telemetry, realtime monitoring and a native desktop control surface;
- **Agent Operating System**: durable execution state, scoped key-value memory, exact token-bounded context compilation, verification receipts, and negative knowledge incident avoidance;
- opt-in [verified execution work graphs](docs/VERIFIED_EXECUTION.md): mandatory evidence-backed obligations, declared resource/check matrices, dependencies, coverage and next-action previews;
- **Token Economy Suite**: CLI tools (`tokcount`, `trim-run`, `repo-map`), AST structural search, ANSI-stripped output truncation, and automated context budgeting. See [docs/TOKEN_ECONOMY.md](docs/TOKEN_ECONOMY.md).

## Supported Languages & Frameworks

Laya is available through the existing root-scoped `local_ai_coord` MCP/API
curation surface. `laya_operation.action="evaluate_snapshot"` produces an
aggregate-only comparison of persisted Laya decisions and deterministic
baselines on verified, human-labeled test rows. Laya stays shadow-only until
category-specific quality evidence and a later explicit approval support a
behavior change; see the [annotation and evaluation protocol](docs/agent-evaluation/laya-annotation-protocol.md).

Local AI Hub features deep static intelligence, deterministic AST extraction, code indexing, test mapping, import resolution, and dependency security audits across modern technology stacks with zero LLM inference:

| Language / Stack | Support Level | Frameworks & Ecosystem | Intelligence & Features |
|---|---|---|---|
| **PHP** | **Tier 1 (First-class)** | Laravel, CakePHP (2.x–5.x), Symfony, WordPress | Namespaces, FQN classes/traits/interfaces/enums, Eloquent ORM (table, fillable, relationships), migrations & columns, Artisan signatures, FormRequests, CakePHP Table/Entity ORM, CakePHP routes & resources, WordPress hooks/filters, `composer.json` (PSR-4 autoload, scripts), `composer.lock` offline CVE audit, PSR import resolution (`use App\Services\Foo;`). |
| **TypeScript / JavaScript** | **Tier 1 (First-class)** | React, Next.js, NestJS, Vue, Svelte, Express, Fastify | Classes, interfaces, type aliases, enums, arrow functions, React components & hooks, Next.js App Router HTTP handlers (`GET`, `POST`), NestJS decorators & routes (`@Controller`, `@Get`), test suites (`describe`, `it`, `test`), `package.json` scripts/dependencies, `package-lock.json` CVE audit, import resolution. |
| **HTML & Templates** | **Tier 1 (First-class)** | HTML5, Blade, CakePHP CTP, Web Components | Form endpoints & HTTP methods (`<form action="..." method="...">`), `<script>` assets, stylesheet links, element IDs, custom web components (`<x-widget>`), Blade directives (`@extends`, `@include`, `@section`, `@livewire`, `@component`). |
| **CSS & Preprocessors** | **Tier 1 (First-class)** | CSS3, SCSS, SASS, LESS | CSS custom properties / variables (`--primary-color`), `@keyframes` animations, `@media` responsive queries, class selectors (`.class-name`). |
| **Python** | **Tier 1 (First-class)** | FastAPI, Flask, Django, Pytest | AST function/class visitor, decorators, dataclasses, async defs, route decorators, test-to-production mapping, circular dependency checker, `pyproject.toml` / `requirements.txt` / `poetry.lock` / `uv.lock` security audit, import resolution. |
| **C# / .NET** | **Tier 1 (First-class)** | Unity Engine, ASP.NET, NUnit | Namespaces, classes, records, interfaces, properties, methods, Unity MonoBehaviour lifecycles (`Awake`, `Start`, `Update`), `[SerializeField]`, `ScriptableObject`, Minimal APIs, `using` import resolution. |
| **Go, Rust, Java, C/C++** | **Tier 2 (Structural)** | Standard idioms & libraries | Generic AST outline, struct/interface/method extraction, `go.mod`, `Cargo.lock` CVE audit. |
| **Infra & DevOps** | **Tier 1 (First-class)** | Docker, Compose, K8s, CI/CD, Terraform | Dockerfile base images & exposed ports, Compose services & healthchecks, GitHub Actions, GitLab CI, Azure Pipelines, K8s manifests, Terraform resources, OpenAPI/Swagger 3.0 route parser. |

## Key Features & Cloud Agent Impact

Local AI Hub is engineered to maximize **Quality**, **Speed**, and **Token Economics** for cloud coding agents by executing heavy, repetitive, and deterministic work locally:

| Capability / Feature | Core Mechanism | Quality Impact | Speed & Latency Impact | Cloud Context & Cost Savings |
|---|---|---|---|---|
| **Deterministic Code Intelligence** (`local_ai_repo`) | AST parsing, FQN symbol indexing, route & ORM extraction across PHP, JS/TS, Python, C#, HTML, CSS | **Scoped to parser coverage**: Import, symbol, route, and DB relationship findings are derived from indexed source. Unsupported syntax, stale candidates, and incomplete coverage are surfaced where detected; this is not a whole-repository accuracy guarantee. | **Local indexed retrieval**: No cloud file-read round trip; latency depends on repository size and cache state. | **Targeted context**: Injects symbol cards and fact summaries to focus input on the relevant source. |
| **Adaptive Context Guard** (`local_ai_repo(action="context")`) | Phase/focus/preload-aware bounded pack with reuse candidates, evidence IDs, revision/delta metadata and guarded approvals | Deterministic/indexed evidence stays authoritative; local models rank/compress structured evidence only | Compact default packs before planning, edit, review and test; raw model/debug fields stay opt-in | Avoids duplicate discovery and unsupported repository claims with one canonical adaptive retrieval path |
| **Token Economy Suite** (`tokcount`, `trim-run`, `repo-map`, `rg`, `fd`, `ast-grep`, `jq`) | Dedicated CLI tools & wrappers installed into PATH; ANSI stripping, head/tail log truncation, AST outline search | Bounds noisy output and supplies compact source outlines; this does not guarantee a model-quality improvement. | Smaller inputs can reduce context processing; end-to-end latency depends on the command, cache, client, and model. | Avoided cloud tokens are reported only against an explicit measured baseline; no general percentage is implied. |
| **Unified 7-Tool MCP Surface** (Managed Serena) | Serena (LSP) runs under `local_ai_repo` without separate schemas; built-in AST indexes provide code relationships | Provides symbols and cross-file links where the selected backend and language coverage support them. | Managed processes can reuse warm state; cold-start and query latency depend on the host and index state. | The seven-tool interface limits catalog size; token impact varies by client and is not a fixed per-turn saving. |
| **Agent Operating System** (`local_ai_coord`) | Durable execution state, scoped KV memory, negative knowledge incidents, verification receipts, path leases | Surfaces prior decisions and verification receipts; callers still decide how to use them. | Restores persisted task and memory state when available, reducing repeated conversation discovery. | Context compilation applies the requested token budget; savings depend on selected state and a measured baseline. |
| **Host-Native Validation & Receipts** (`local_ai_coord`) | Bounded host-native test and lint execution paired with Agent OS verification receipts and completion gates | Auto-mints verification receipts on passing test/lint commands; callers retain deterministic verification proof. | Bounded commands run natively with ANSI stripping and failure compression via Token Economy CLI tools (`trim-run`). | Prevents repeat command failure tokens and ensures verifiable completion criteria. |
| **Optional Local Inference** (`local_ai_task`) | Configured profile routes and installed local models; see [model capabilities](docs/MODEL_CAPABILITIES.md). The 3B tier handles preprocessing and fast tasks. | Local output is advisory; exact repository evidence and final decisions remain with the primary agent. | Local generation can overlap independent cloud planning, subject to admission and available hardware. | Local inference avoids a cloud generation call; tool requests, schemas and returned context still consume cloud tokens. Savings require a measured baseline. |
| **Whole-Task Delegation** (`local_ai_work`) | Explicitly requested bounded work with transactional staging, journals and verification receipts | Mutation and recovery depend on ownership, write-set and fence validation; unknown cleanup is reported explicitly. | Iteration is bounded by the configured work budget and available backend. | A compact handoff can reduce repeated context; no fixed percentage or price saving is guaranteed. |
| **Hardware-Aware Scheduling & NPU Acceleration** | Configured hardware profiles, admission controls and supported optional device backends | Resource limits and bounded recovery reduce allocation risk; OOM and backend failures remain possible and must be reported. | CPU, GPU and NPU performance depends on installed backends, models and measured workload. | Semantic processing can stay local where the selected backend is available; latency and avoided cloud tokens need cohort-specific evidence. |

## Laya Typed Decisions (MCP/API)

Laya request advice is available through `local_ai_coord(action="laya_decision")` and the root-authorized `POST /api/laya/decision`; it does not require Agent OS or a task ID. Use `curate_dataset` only for candidate capture and lifecycle operations:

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

For MCP, pass this object as `local_ai_coord` arguments. For HTTP, send it to `POST /api/laya/decision`. `evaluate_context_source` is the other typed request advice operation. It does not fetch a source or change host permissions. Ordinary request outcomes go to operational telemetry, not supervised candidates. Candidate capture remains task-bound. Decision `training_content` accepts `task_input`, `context_excerpt`, `model_response`, and `tool_output_excerpt`; include raw text only when it improves later learning. Each field is capped at 8 KiB and recognized secret patterns are redacted before persistence and export. `runtime_status` is read-only and does not load the model.

`evaluate_decision` returns `decision.suggestion` as Laya's advisory and `baseline` as the server-derived deterministic suggestion with its method and evidence ID. Routing changes apply only when the suggestion passes existing low-risk validation. Laya quality remains uncalibrated until an independent labeled evaluation supports a quality claim.

For request advice, `task_id` is optional; if supplied it must resolve to a real task under the authorized repository and the server derives its session identity. Task lifecycle, completion, watchdog decisions and supervised candidate capture remain task-bound.

Candidate review uses the same `curate_dataset` transport. First list and inspect candidates without Laya's answer or prior reviews; then either confirm a target locally or request a separately attributed local-model review:

```json
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"list","status":"pending","limit":100}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"list","status":"pending","limit":100,"after_candidate_id":"<next-candidate-id>"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"get","candidate_id":"<candidate-id>"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"label","candidate_id":"<candidate-id>","target":"<allowed-option>"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"model_review","candidate_id":"<candidate-id>"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"model_review_history","candidate_id":"<candidate-id>"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"runtime_output_history","candidate_id":"<candidate-id>"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"runtime_output_history","candidate_id":"<candidate-id>","after_event_id":"<next-event-id>","limit":10}}
```

Candidate pages are stable and bounded (1–1000 rows). Continue with `next_candidate_id` while `has_more` is true. Listing returns metadata only; it never reveals task text, model output, or labels.

`runtime_output_history` is a separate root-authorized read for persisted Laya outputs and deterministic baselines. It verifies candidate task/session scope, returns at most 10 events per page, and exposes `next_event_id` as the next `after_event_id`. Candidate `get` stays blind to Laya outputs and prior labels/reviews.

`label` records `local_operator_confirmation`. `model_review` uses the configured local reasoning route and records model/runtime provenance; it cannot confirm a human label or enable training export. Prepare group-safe splits only after authentic examples have local operator labels, then export the returned snapshot's train split:

```json
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"prepare_splits"}}
{"action":"curate_dataset","root":"C:/path/to/repository","laya_operation":{"action":"export","snapshot_id":"<snapshot-id>"}}
```

Send each object as MCP `local_ai_coord` arguments or as the JSON body to `POST /api/agent-state/tasks`. Export remains unavailable until real verified candidates and a valid train snapshot exist.

The Hub service stays available while the Hub runs. Source lifecycle lazily opens a configured, pinned local checkpoint on first inference, keeps active work resident, then unloads after 600 seconds idle from the latest completed request. Missing checkpoint or provider leaves ordinary Hub behavior unchanged. Live provider availability, load, device admission and residency still need runtime verification. Laya output remains shadow-only; deterministic Hub decisions stay authoritative. Eligible natural requests can add local, scoped training candidates with provenance and redaction. No per-example consent receipt is required; labels remain separate from model reviews.

## Installation & One-Command Setup

Tell your AI coding assistant:
> **"Install Local AI Hub"** *(or "Nainstaluj local ai hub")*

Or run the bootstrap installer directly:

### Windows

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\install.ps1
```

### macOS / Linux

```bash
chmod +x install.sh
./install.sh
```

The bootstrapper finds or installs a suitable Python 3.11+ runtime where the platform package manager permits it, then runs `tools/setup.py`. Setup automatically configures:

- the Local AI Hub virtual environment, core dependencies, and Token Economy Suite (`tokcount`, `trim-run`, `repo-map`);
- external CLI tools (`ripgrep` / `rg`, `fd`, `ast-grep`, `repomix`, `jq`);
- The configured local inference backend and the Qwen capability tiers (`qwen2.5-coder:0.5b`, `qwen2.5-coder:1.5b`, `qwen2.5-coder:3b`, `qwen2.5-coder:7b`, plus balanced-profile `qwen3.5:9b`), plus the default embedding model (`BAAI/bge-small-en-v1.5`);
- Serena in an isolated tool environment;
- local SentenceTransformers/reranker dependencies and model cache;
- optional OpenVINO dependencies/models when OpenVINO is configured, NPU hardware is detected, or an Intel GPU is detected with the `integrated` profile, subject to the OpenVINO and feature install flags;
- MCP server registration into Codex, Claude Desktop, Gemini, Cursor, Windsurf, and VS Code/Copilot;
- companion agent skills (`local-ai-orchestrator`, `token-economizer`, `caveman`, `tool-orchestration`, `ollama-quality-routing`) and policies (`LOCAL AI HUB TOOL POLICY`, `TOKEN ECONOMY POLICY`);
- a per-user headless service/supervisor.

Nothing requires administrator/root privileges unless the host package manager itself requires them.

Useful setup overrides:

```bash
python tools/setup.py --profile cpu
python tools/setup.py --profile integrated
python tools/setup.py --profile balanced --skip-model-pull
python tools/setup.py --skip-tools
python tools/setup.py --skip-agent-config --skip-service
python tools/setup.py --generate-only
```

Run `python tools/setup.py --help` for the complete list. Normal setup reruns preserve the configuration already installed in `~/.local-ai-hub`; pass `--config <path>` explicitly when you intend to import/replace it.
Run `python tools/hubctl.py generate` (or `python tools/setup.py --generate-only`) at any time to regenerate dynamic agent skills, instructions, and MCP tool schemas matching your active `config.toml` feature toggles and models.

## Hardware profiles

`[hardware].profile = "auto"` is the default. Detection considers OS, CPU architecture, RAM and available NVIDIA/AMD/Intel/Apple graphics. The selected profile overlays conservative scheduler, context, background-work and batch defaults **before** `config.toml` is merged, so explicit user configuration always wins.

Profiles: `cpu`, `integrated`, `low`, `balanced`, `medium`, `high`, `max`.

The **Preprocessing** activity mode gives registered projects priority over ordinary Hub requests. Select it in the desktop or run `python tools/hubctl.py mode preprocessing` while the Hub is online; return to Active with `python tools/hubctl.py mode active`. It resumes registered projects and incrementally rechecks completed inventories while retaining existing caches. By default it also enriches eligible unparsed-file stubs with the configured preprocessing model, keeping the original card until a schema-valid replacement is available; set `[preprocessing.exclusive] enrich_stub_cards = false` to retain the ordinary speed shortcut. Project exclusions, phase skips, file-size limits and diagnostic opt-in still apply. The selected profile supplies `[preprocessing.exclusive]` limits for `max_projects`, `cpu_workers`, and `model_parallel`; set those keys in `config.toml` to override them. CPU workers are capped by logical CPUs. Pending jobs are cancelled, tracked inference must drain before entry, and the mode remains selected until changed. `GET /api/mode` reports `preprocessing_ready`; if false, resolve the reported failure and select Preprocessing again. Resource limits are targets, not measured guarantees of throughput or factual quality.

Preprocessing resource limits are doubled in both activity modes. Values are `projects / CPU workers / background model parallelism`; `background_gpu` remains disabled for `cpu` and `integrated`.

| Profile | Active | Preprocessing |
|---|---:|---:|
| CPU | 6 / 2 / 2 (off) | 4 / 4 / 2 (off) |
| Integrated | 2 / 2 / 2 (off) | 4 / 8 / 2 (off) |
| Low | 6 / 8 / 2 | 4 / 8 / 4 |
| Balanced | 6 / 8 / 4 | 6 / 16 / 8 |
| Medium | 6 / 8 / 8 | 8 / 24 / 8 |
| High | 6 / 8 / 8 | 12 / 32 / 12 |
| Max | 6 / 8 / 12 | 16 / 48 / 16 |

Profile limits are defaults; explicit `config.toml` values still override them. CPU-worker limits are capped by the machine's logical CPU count. `model_parallel` controls GPU-backed model concurrency; CPU fallback serializes model batches to one at a time, while `cpu_workers` still controls parallel file processing. In the table, `(off)` means the background GPU worker is disabled, not that CPU fallback is necessarily disabled.

`integrated` is selected for shared-memory iGPUs (for example Intel Arc Graphics on Core Ultra notebooks) instead of sizing the machine from the tiny `AdapterRAM` aperture value reported by Windows. It keeps one LLM/model resident at a time, uses `qwen2.5-coder:1.5b` for preprocessing, 3b for background and quick requests, 7b for heavy/general code tasks, 9b for hard reasoning, and `qwen3-vl:4b` for vision. The balanced profile uses 1.5b preprocessing, 3b fast, 7b heavy/general and 9b reasoning/vision. High uses 3b preprocessing, 3b background, 7b fast/heavy and 9b general/reasoning/vision. Max uses 7b preprocessing, 7b background/fast and 32b heavy code.

On Intel integrated systems, embeddings/reranking can use OpenVINO in `NPU -> GPU -> CPU` order. This is optional and failure-safe: missing drivers, unsupported model shapes, export failures or an unavailable OpenVINO runtime fall through to the next device and finally CPU. LLM generation is separate; the integrated profile may use an already-running llama.cpp SYCL endpoint, but does not install Ollama or llama.cpp and does not silently fall back to either.

## Configuration

Keep `config.toml` small. `defaults.toml` is the complete reference.

```toml
[hardware]
profile = "auto"
auto_tune = true

[models]
background_code = "qwen2.5-coder:3b" # bounded background advisory tasks
fast_code = "qwen2.5-coder:3b" # quick requests
heavy_code = "qwen2.5-coder:7b" # involved code tasks
reasoning = "qwen3.5:9b" # hardest reasoning, subject to installed inventory
general = "qwen2.5-coder:7b" # ordinary requests

[code_intelligence]
enabled = true
serena_enabled = true
```

To expose Serena as an independent MCP server as well as through the hub, set `code_intelligence.direct_agent_mcp = true`. The default is `false` to minimize agent schema tokens.

## Agent behavior

The main agent owns task boundaries, permissions, unresolved decisions and the final user answer. Use `local_ai_work(action="submit")` only when the user explicitly requests closed delegation and the task/model qualification gates pass; the Hub may own planning, transactional edits, validation and integration inside that declared task until it returns a verified handoff. Use `response_profile="compact"` by default, request only the fields needed for the next decision, and fetch detailed artifacts lazily. Use `local_ai_task(action="delegate"|"explore"|"reason"|"review"|"second_opinion"|"compress")` for bounded semantic generation, exploration, reasoning, review, independent second opinions and compression; use deterministic/indexed tools for exact facts, symbols, diff and tests. Native Codex subagents are for explicit Codex-only work. Never duplicate the same scope across agents.

Setup installs the `local-ai-orchestrator` skill/policy where the host supports it and MCP entries for Codex, Claude, Gemini, Cursor, Windsurf and VS Code/Copilot. Portable manifests are also emitted under `generated/`. The intended order is:

1. on first non-trivial use of a stable absolute root, fire-and-forget `local_ai_repo(action="preprocess", root=...)` once; never poll/wait for it;
2. `deterministic` for exact facts, then `code_index`/`search` for symbols/text;
3. built-in AST/code-index actions for callers and callees; Serena `semantic` for language-aware symbols;
4. `context`/`solve` for mixed evidence, with RAG/local-model synthesis only after cheaper indexed paths are insufficient;
5. host-native command tool for bounded tests, builds, and validation (with `local_ai_coord` verification receipts);
6. exact `E…` evidence/artifact slices only when source text is required;
7. `local_ai_coord` leases/memos for overlapping multi-agent work;
8. only when the user explicitly requests closed delegation and qualification gates pass, `local_ai_work(action="submit")` can replace the manual sequence above and return a compact verified handoff.

Installed policies and MCP descriptions enforce the same cheapest-first gate and prohibit preprocessing/status polling. If the live schema has no Hub action for an operation, skip Hub and use the authorized native tool directly. The `terminal=true` and `retryable=false` fallback gate applies only after calling an advertised Hub action; a transport failure without those fields does not authorize fallback.

## Whole-task delegation and compact handoff

Example:

```text
local_ai_work(
  action="submit",
  root="<absolute-repository-root>",
  task="Fix preprocessing cache invalidation and add regression tests",
  acceptance_criteria=["unchanged files stay cache hits", "relevant tests pass"],
  response_profile="compact",
  return_fields=["status", "summary", "changed_files", "validation", "risks"],
  max_output_tokens=350,
)
```

Large plans, step logs, diffs and verifier details stay in local artifacts and are fetched only when requested. Work orders are durable, cancellable and resumable; edits use repository-relative patch validation, path leases and an external rollback journal rather than manipulating Git history. Default permissions allow bounded workspace edits/tests/builds but do not grant network access, Git commit or push.

## Serena preprocessing & built-in AST call graph

Serena is managed in an isolated environment for language-aware symbol discovery. Tree-sitter builds native call edges for supported languages; `code_index` serves caller/callee lookups from SQLite without an external graph database.

`inventory → hash → code_index → deterministic → serena → lexical → rag → files → modules → project → hot_queries → diagnostics → complete`

Serena indexes are revision-tracked. If Serena is missing, fails, or exceeds its soft timeout, queries fall back to the built-in code index while the persistent Serena process stays available for later requests. The hub never waits indefinitely for an external tool; hard process failures remain bounded and isolated.

## Local-model tools

The optional local-model tool agent can query:

- built-in deterministic facts, AST call graph and code index;
- preprocessed cards/context;
- Serena semantic symbols/references;
- lexical/RAG candidates;
- exact evidence slices and bounded file reads.

Relationship-heavy tasks use the built-in AST call graph first; symbol/reference-heavy tasks use Serena before local generation, reducing model rediscovery.

Named advisory profiles are available through the existing compact MCP surface: `qwen-explorer` for repository reconnaissance, `qwen-drafter` for solution guidance, and `qwen-critic` for independent review. With an absolute repository root, profiles use Local AI Hub read-only tooling directly and never write files or run commands. Example: `local_ai_task(action="delegate", profile="qwen-explorer", root="C:\\project", task="Find the relevant entry points")`.

Portable generated MCP manifests intentionally include only `local-ai` by default. Direct Serena MCP is opt-in.

## Reliability

The hub is designed to degrade instead of wedge:

- finite scheduler, command, model, repository-fingerprint single-flight and external-tool deadlines;
- circuit breakers and bounded model/backend fallback;
- stale/deleted temporary repository roots return structured degraded results instead of crashing request handlers;
- child process trees are terminated on timeout;
- client disconnects are treated as normal socket cancellation and do not destabilize the service;
- derived SQLite/cache/index state is disposable and self-rebuildable;
- supervisor recycles a genuinely unhealthy hub with bounded backoff;
- Windows service setup uses a persistent logon task instead of launching a new supervisor every minute;
- `/health` is lightweight and independent of model availability.

No software can guarantee survival of OS, driver, power or hardware failures, but failure modes are bounded and recoverable.

## Token-efficiency accounting

Local AI Hub accounts for cloud-context savings together with the protocol cost required to obtain them. For every public MCP call the Hub estimates the compact tool name/arguments emitted by the agent and the exact projected response the agent must read. The default headline is therefore:

`net cloud token delta = gross cloud context/output avoided - tool-call tokens - tool-response tokens`

The signed delta can be negative when a tool costs more context than it saves. `gross_*` counters remain available for diagnosis, while `cloud_token_overhead_est` exposes negative cases instead of clamping them away. Enabled-tool schema exposure is reported separately as `tool_schema_tokens_exposure_est` / `net_after_schema_token_delta_est` because different MCP hosts inject and cache schemas differently; it is an upper-bound scenario, not silently charged on every call.

USD savings use separate configurable rates: saved cloud input tokens are priced with `token_saving.cloud_input_token_cost_usd_per_million`, and saved cloud output tokens with `token_saving.cloud_output_token_cost_usd_per_million`. Tool responses are treated as cloud input cost and tool calls as cloud output cost. The same additive-safe baseline selection applies here, so overlapping input/output counters are not charged twice. The blended rate remains available for telemetry rows that predate channel-specific counters.

Savings sources are intentionally deduplicated: overlapping input-side transformations (for example raw source → deterministic outline → packed context) compete for the strongest measured counterfactual source baseline rather than being summed. The packed/projected tool response is then charged exactly once as actual agent-read cost. Response compaction is reported separately and is used as the headline baseline only when no stronger upstream source baseline exists, preventing raw → packed → projected double counting. Cache/single-flight reuse is tracked as `local_compute_tokens_avoided_est` and is not added to cloud-context savings. Telemetry stores only bounded numeric/category metadata; tool arguments, source, prompts and tool output are never persisted by the accounting path.

## Native desktop and diagnostics

<<<<<<< HEAD
<<<<<<< HEAD
The desktop is a native Rust/egui application. From a trusted Hub checkout, build it with `cargo build --manifest-path desktop/Cargo.toml --release --locked`, then run `python tools/hubctl.py desktop`. The HTTP and MCP APIs remain available. See [desktop installation and operation](docs/DESKTOP.md) and the [parity register](docs/DESKTOP_PARITY.md) for verification and migration status.
=======
The desktop is a native Rust/egui application. From a trusted Hub checkout, build it with `cargo build --manifest-path desktop/Cargo.toml --release`, then run `python tools/hubctl.py desktop`. The HTTP and MCP APIs remain available. See [desktop installation and operation](docs/DESKTOP.md) and the [acceptance register](docs/DESKTOP_PARITY.md) for current evidence and open gates.
>>>>>>> origin/feat/git-change-intelligence
=======
The desktop is a native Rust/egui application. From a trusted Hub checkout, build it with `cargo build --manifest-path desktop/Cargo.toml --release`, then run `python tools/hubctl.py desktop`. The HTTP and MCP APIs remain available. See [desktop installation and operation](docs/DESKTOP.md).
>>>>>>> origin/feat/verified-execution-engine

```bash
python tools/doctor.py
python tools/hubctl.py status
python tools/hubctl.py tasks
python tools/hubctl.py memory
python tools/hubctl.py doctor
python tools/hubctl.py logs --limit 50
python tools/hubctl.py watch
python tools/telemetry_report.py --days 30
```

## Evidence-gated rollout controls

In the default configuration, `features.enriched_search`, `features.batch_replacement`, and `features.diagnostic_artifacts` are enabled, while `features.local_diagnostic_dispatch` is disabled by default. Each retains an independent rollback switch. Set a flag to literal TOML `true` or `false` to configure. Other values, including strings such as `"true"`, remain disabled.

Capture a 14-day read-only baseline first. Compare the pilot with `/api/adoption` for token reduction, latency, first-pass validation, terminal Hub failures, and native fallback rate. Promote a flag only when quality does not regress and the measured benefit persists. Roll back immediately by setting that flag to `false`, restarting the Hub, and regenerating agent instructions with `python tools/hubctl.py generate`. Disabled features return a structured unavailable result before search enrichment, replacement writes, artifact persistence, or local diagnostic dispatch can begin. A `local_diagnostic_dispatch` pilot alone stores only its bounded failure preview as context; it never stores raw command output and does not require `diagnostic_artifacts=true`.

## Security and privacy

The server binds to `127.0.0.1` only; there is no remote-access override. Scheduler fairness and global queue/model concurrency are installation-wide.

Observability is metadata-only: prompts, source code and model output are not stored in the telemetry database. Runtime indexes/RAG necessarily contain local repository-derived state and remain under the configured local state directory.

See `SECURITY.md` for reporting and deployment guidance.

## Documentation

- `docs/ARCHITECTURE.md` — system layers and failure model
- `docs/INSTALLATION.md` — platform installation and verification
- `docs/CONFIGURATION.md` — configuration/hardware/code-intelligence settings
- `docs/MCP_AND_AGENTS.md` — tool-first agent routing
- `docs/HTTP_API.md` — HTTP contracts
<<<<<<< HEAD
- `docs/DESKTOP_PARITY.md` — native desktop acceptance evidence and open gates
=======
>>>>>>> origin/feat/verified-execution-engine
- `docs/OPERATIONS.md` — service operations and recovery
- `docs/SECURITY_MODEL.md` — trust boundaries
- `docs/TESTING.md` — test/release gate
- `docs/TROUBLESHOOTING.md` — common failures

## Development

```bash
python -m venv .venv
# activate it, then:
pip install -r requirements-core.txt
pip install -e ".[dev]"
python -m pytest -q
python tools/selftest.py
```

See `AGENTS.md` and `CONTRIBUTING.md` for contributor rules.

## License

See `LICENSE`. Third-party tools/models keep their upstream licenses; see `THIRD_PARTY.md`.
