# Feature map

Local AI Hub provides repository tools, local inference and durable project
coordination through MCP, a loopback HTTP API, the CLI and a native Rust desktop.
This map describes source capabilities. Availability depends on configuration,
hardware profile and backend readiness; a listed capability is not a passing
release or model-quality result. Start with the [README](README.md) and
[documentation index](docs/README.md).

| Area | Current contract | Reference |
| --- | --- | --- |
| Agent interface | Seven MCP tool families; enabled actions are projected from the active profile and feature flags. Use the connected server's schema. | [MCP and agents](docs/MCP_AND_AGENTS.md) |
| Repository evidence | Bounded search, source slices, deterministic facts, AST symbols, imports and impact candidates. Coverage and freshness remain explicit. | [Code index](docs/CODE_INDEX.md) |
| Context | Reusable repository/task context with evidence IDs, budgets, revision checks and explicit incomplete results. Exact evidence remains authoritative. | [HTTP API](docs/HTTP_API.md) |
| Semantic navigation | Managed Serena sessions supplement the built-in index. CodeGraphContext/KuzuDB are not Hub backends. | [Architecture](docs/ARCHITECTURE.md) |
| Preprocessing | Checkpointed inventory, indexing, retrieval and card preparation; selected model enrichment requires an available backend. Completed preprocessing does not imply complete code-index coverage. | [Configuration](docs/CONFIGURATION.md) |
| Retrieval | Deterministic hybrid retrieval (Nomic Embed Text v2 MoE 256d + BM25/FTS5, identifiers/symbols, AST-aware code & heading-aware text chunking, intent-weighted RRF, bounded deterministic boosts, SimHash dedup) with persistent derived caches and configured CPU/CUDA/OpenVINO placement. Neural reranking has been retired. | [Model capabilities](docs/MODEL_CAPABILITIES.md) |
| Local inference | Configured llama.cpp or explicitly enabled Ollama routes; profile and role gates are separate from installed weights and measured quality. | [Model distribution](docs/MODEL_DISTRIBUTION.md) |
| Agent OS and plans | Git-backed project records, file-backed plans and local execution projections; checkpoints, scoped memory, questions and incident records. | [Architecture](docs/ARCHITECTURE.md) |
| Verified execution | New tasks require explicit typed obligations. Receipts, dependency freshness and blockers control completion; model output and self-reported progress are not evidence. | [Verified execution](docs/VERIFIED_EXECUTION.md) |
| Git changes | Bounded observed snapshots, candidate grouping, staging previews and exact-tree commit sequences. Incomplete observations or missing receipts block publication. | [Git Change Intelligence](docs/GIT_CHANGE_INTELLIGENCE.md) |
| Bounded local work | Profile-gated local work submission with explicit scope, permissions and quality requirements. Job recovery remains available when submission is unavailable. | [Capability inventory](docs/LOCAL_MODEL_CAPABILITY_INVENTORY.md) |
| Validation | Host-native test/lint/build execution and authentic verification receipts. Internal command policy is not a public general-shell API. | [Testing](docs/TESTING.md) |
| Operations | Native desktop, CLI and HTTP diagnostics, mode controls, logs and bounded trace history. The retired web dashboard is not a supported UI. | [Desktop](docs/DESKTOP.md), [operations](docs/OPERATIONS.md) |
| Token accounting | Named-tokenizer counts or explicitly identified estimates; gross avoidance, protocol cost and local-compute reuse remain separate. | [Token economy](docs/TOKEN_ECONOMY.md) |
| Trust boundary | One local owner; loopback-only service without Hub API tokens or tenant partitions. Root policy and operation-specific confirmations/fences still apply. | [Security model](docs/SECURITY_MODEL.md) |

Hardware profiles are routing and capacity defaults, not hardware allow-lists or
quality certifications. Explicit user configuration overrides automatic tuning.
