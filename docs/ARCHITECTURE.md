# Architecture

Local AI Hub is a local service between coding agents and repository/model
tooling. MCP, HTTP, the Python client, CLI and native desktop share the same
service contracts. The desktop is written in Rust; the service and adapters
remain Python. See the [documentation index](README.md) for task-oriented guides.

## Runtime layers

| Layer | Responsibility | Source |
| --- | --- | --- |
| MCP adapter | Seven tool families, profile-aware action discovery, argument validation and bounded response projection. Codex shares the supervisor's loopback Streamable HTTP listener by default; stdio remains available. | [mcp_server.py](../src/local_ai_hub/mcp_server.py), [mcp_http.py](../src/local_ai_hub/mcp_http.py), [operation_contracts.py](../src/local_ai_hub/operation_contracts.py) |
| HTTP daemon | Same-machine transport, root binding, Host/Origin validation, request limits, operation journals and diagnostics. | [http_server.py](../src/local_ai_hub/http_server.py), [http_route_registry.py](../src/local_ai_hub/http_route_registry.py) |
| Native operator UI | Rust desktop views call the Python bridge and loopback service; no browser frontend is required. | [desktop/src](../desktop/src), [tools/desktop.py](../tools/desktop.py), [desktop guide](DESKTOP.md) |
| Repository tools | Confined inventory/search, deterministic facts, AST and code relationships, exact evidence and artifacts. | [code-index guide](CODE_INDEX.md), [project configuration](PROJECT_CONFIGURATION.md) |
| Optional analysis and retrieval | Serena adds semantic navigation; Nomic Embed Text v2 MoE (256d) embeddings fused with BM25/FTS5, identifier/symbol boosts, and SimHash deduplication supplement lexical evidence without neural reranking. Backend failure and incomplete coverage remain visible. | [features.py](../src/local_ai_hub/features.py), [nomic_contract.py](../src/local_ai_hub/nomic_contract.py) |
| Model execution | Configured llama.cpp and Ollama routes share scheduling, admission, timeout and quality controls. | [defaults.toml](../src/local_ai_hub/defaults.toml), [model capabilities](MODEL_CAPABILITIES.md) |
| Background preprocessing | Checkpointed indexing and card preparation under the selected operating mode, path policy and resource budget. | [preprocess.py](../src/local_ai_hub/preprocess.py), [operations](OPERATIONS.md) |

The shipped backend policy is `llama_cpp.mode="auto"` and
`ollama.enabled=false`. Auto mode can discover configured existing loopback
llama.cpp endpoints; explicit managed mode and setup have separate provisioning
behavior. A configured route does not prove that a server is running or a model
is installed. Hardware profiles and user overrides choose effective routes.

## Durable and local state

| Data | Authority and location |
| --- | --- |
| Project identity | `.local-ai-hub/project.json`, initialized through the supported project/knowledge interface. |
| Project plans | `.local-ai-hub/plans/<plan-id>.plan.json`; mutate through revision-checked plan operations. Markdown specifications explain requirements, not a competing task board. |
| Shared knowledge | Git-managed `.local-ai-hub/knowledge/` records with provenance and review/publication controls. |
| Portable Agent OS records | `.local-ai-hub/agent-os/` tasks, memory, incidents, questions, handoffs and verification records. |
| Local projections and execution data | SQLite projections, sessions, leases, journals, caches, indexes, logs and traces under configured `server.state_dir`. Not every local database is disposable: preserve execution journals, unexported state and migration backups. |
| Host configuration | Installation/user `config.toml` plus runtime override file; project policy remains in `.local-ai.toml` and its documented worktree layers. |

[repo_agent_state.py](../src/local_ai_hub/repo_agent_state.py) reconciles canonical
Git records into local projections. [The ownership ADR](adr/0001-canonical-git-first-ownership.md)
defines the boundary. Git-backed records and an in-memory/SQLite projection must
not be presented as independent sources of project truth. Rebuilding projections
does not itself establish receipt freshness or successful current-revision
execution.

## Task, context and verification

Task creation requires a nonempty goal. Acceptance criteria and a
`slo_profile.verified_execution` graph are optional for ordinary tracking. When
formal receipt-backed completion is requested, the graph maps each criterion
to an explicit evidence type and completion checks its receipts. Plan progress,
checkpoints, semantic advice and completed subprocesses do not replace those
receipts for graph-backed tasks. The [verified execution guide](VERIFIED_EXECUTION.md)
explains that optional contract, graph validation, inventory bounds, proof and
resumption.

`POST /api/agent-state/context` compiles task/checkpoint, memory, incident,
lease and repository evidence. Repository context is revision-bound; stale,
partial or missing input cannot prove completion. Generic SDK helpers must still
supply the root and task/session fields required by the endpoint.

Local-model results are advisory. Quality metadata reports weak or malformed
semantic output; deterministic evidence, operation permissions and verification
gates retain authority. Typed decision requests can use a qualified compact CPU
artifact and otherwise retain the server's deterministic baseline. They cannot
grant permission or fabricate evidence. Legacy Laya checkpoint setup remains
for compatibility but is not on the typed decision inference path. See
[model distribution](MODEL_DISTRIBUTION.md).

## Local control boundary

The REST service binds to `127.0.0.1` (default port `11435`). CLI, SDK, desktop and
the stdio MCP adapter use that same-machine service. Codex uses a separate
loopback HTTP MCP listener by default, with its own `/mcp` endpoint (port `11436`).
It is not a REST route.
See [transport configuration](CONFIGURATION.md#shared-codex-http-mcp-transport).
There is no supported remote
Hub mode, Hub API token or tenant partition. Host/Origin and repository-root
checks are separate from operation-specific confirmations, leases and task
fences. Browser Bridge has its own exact extension-origin/capability flow;
it does not enable remote Hub access. See [security](SECURITY_MODEL.md).

## Failure and acceptance

Derived caches/indexes can be rebuilt through supported maintenance workflows;
canonical Git records and execution journals must be preserved. Optional backend
failure should be reported at the affected layer. Timeouts, incomplete inventories
and unknown mutation outcomes remain explicit, and uncertain mutations need
state reconciliation before retry.

These are source-level contracts, not an assertion that the consolidated branch
passes runtime, packaging or cross-platform acceptance. Check the current
[release status](../README.md), [testing guide](TESTING.md) and actual candidate
checks. Historical test logs do not validate a newer commit.
