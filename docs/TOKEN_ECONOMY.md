# Token Economy & Optimization Guide

Local AI Hub is engineered around **token-first economy**: maximizing the signal-to-noise ratio in model context windows, eliminating redundant file dumps, preventing terminal pollution, and offloading microtasks to free, local Ollama models.

---

## 1. Why Token Economics Matters

Every token sent to a cloud frontier model (GPT-4o, Claude 3.5 Sonnet, Gemini 1.5 Pro) carries three distinct costs:
1. **Financial Cost**: API pricing scales linearly with prompt input tokens and output tokens.
2. **Latency**: Time-to-first-token (TTFT) and throughput degrade as context grows into tens of thousands of tokens.
3. **Attention Degradation (Lost in the Middle)**: LLMs degrade in reasoning accuracy, instruction adherence, and hallucination rate when overloaded with full-file dumps and verbose compiler output.

Local AI Hub's deterministic index and the **Token Economy Suite** can reduce the context sent to cloud agents. Actual token use and elapsed time depend on the task and must be measured against a comparable baseline. The 2026-11-09 P1-5 pair used a 306-file runtime snapshot; Hub used 23,089 more input tokens and 11,375 ms more elapsed time. Final pytest outputs reported 22 Native versus 23 Hub passes, but suites differed, so this does not prove equivalent quality. The run-bound environment fingerprint remains incomplete; this single task supports no general savings claim. See [the snapshot-bound report](agent-evaluation/p1-5-ab-snapshot-2026-11-09.md).

---

## 2. The One-Command Experience: "Install Local AI Hub"

Any user can clone or download Local AI Hub and either run a single command in terminal or simply tell their AI coding assistant:

> **"Install Local AI Hub"** *(or "Nainstaluj local ai hub")*

The automated setup runner (`install.ps1` / `install.sh` / `python tools/setup.py`):
1. **Bootstraps Python 3.11+ & Virtual Environment** (`.venv`).
2. **Installs Core & Token Economy Dependencies**:
   - `mcp`, `watchdog`
   - `tiktoken` (exact o200k/cl100k token computation)
   - `files-to-prompt` (structured XML file packing)
   - `grep-ast` (syntax-aware AST search)
3. **Deploys CLI Executables & Wrappers**:
   - `tokcount` (exact token counter)
   - `trim-run` (ANSI stripper & head/tail output truncator)
   - `repo-map` (multi-language AST codebase mapper)
4. **Probes & Auto-Installs External CLI Tools**:
   - `ripgrep` (`rg`): Fast regex search via `winget` / `brew` / `apt`.
   - `fd` / `fd-find`: Lightning-fast file indexing via `winget` / `brew` / `apt`.
   - `ast-grep` (`sg`): Structural AST pattern matcher via `npm`.
   - `repomix`: Repository context compactor via `npm`.
   - `jq`: High-speed JSON stream processor and projection filter via `winget` / `brew` / `apt`.
5. **Configures Optional Local Model Runtime & Models**:
   - Uses an already configured llama.cpp endpoint when the active Intel hardware/profile requires it; the Hub never installs or starts a runtime automatically.
   - Ollama is disabled by default and is never installed, started, or pulled unless all explicit Ollama opt-ins are enabled.
   - Uses profile-aware model tiers only when a healthy local backend is available. In role order `background_code/fast_code/heavy_code/reasoning/general/vision`, cpu/integrated/low use `3B/3B/7B/9B/7B/Qwen3-VL 4B`; balanced uses `3B/3B/7B/9B/7B/9B`; high uses `3B/3B/7B/9B/9B/9B`; max uses `3B/3B/9B/9B/9B/9B`. Preprocessing uses `qwen2.5-coder:1.5b`. Ordinary reasoning routes to `heavy_code`; heavy reasoning routes to `reasoning`. Otherwise deterministic/indexed Hub paths remain active.
- `cpu` and `low` reuse the integrated model role map while keeping profile-specific scheduler settings. Explicit model overrides and runtime fallbacks preserve the routed request's minimum tier; do not lower its quality floor for latency.
6. **Auto-Wires MCP Hosts & Skills**:
   - Configures MCP endpoints into **Codex**, **Claude Desktop**, **Gemini**, **Cursor**, **Windsurf**, and **VS Code / GitHub Copilot**.
   - Installs companion skills: `token-economizer`, `caveman`, `tool-orchestration`, `ollama-quality-routing`.
   - Injects the `LOCAL AI HUB TOOL POLICY` and `TOKEN ECONOMY POLICY` into global agent configuration files (`~/.codex/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.gemini/GEMINI.md`).
7. **Starts Local AI Hub Daemon** & executes self-testing diagnostics.

---

## 3. Tool Inventory

| Tool | Source / Install | Purpose | Token effect / evidence |
| :--- | :--- | :--- | :--- |
| **`tokcount`** | Built-in CLI | Exact token measurement for files, dirs, or stdin (`o200k_base`, `cl100k_base`) | Measures input; does not reduce it by itself |
| **`trim-run`** | Built-in CLI | Runs bundled token tools and read-only search CLIs from a safe allowlist, or truncates stdin pipelines to first/last $N$ lines | Limits emitted output; measure the selected output against its baseline |
| **`repo-map`** | Built-in CLI | AST structural outline of classes, methods, and functions across 12 languages | Bounded structural view; savings depend on the repository and selected limits |
| **`rg`** (`ripgrep`) | `winget` / `brew` / `apt` | Fast bounded regex search (`-m <N>`, `--max-columns <N>`) | Bounded matches; compare returned tokens with the task-specific baseline |
| **`fd`** (`fd-find`) | `winget` / `brew` / `apt` | Lightning-fast file/directory discovery (`-d <depth>`) | Bounded-depth inventory; output depends on the selected tree |
| **`jq`** | `winget` / `brew` / `apt` | JSON projection: extract only relevant keys from API and CLI outputs | Omits unselected fields; savings depend on the input and projection |
| **`grep-ast`** | PyPI (`grep-ast`) | Syntax-aware search: returns matching lines with enclosing function/class definitions | Focused syntax matches; compare with the same task's full-file input |
| **`ast-grep` (`sg`)** | npm (`@ast-grep/cli`) | Fast structural AST pattern searching and linting across codebases | Focused structural matches; no universal reduction is established |
| **`repomix`** | npm (`repomix`) | Packs repos with comment stripping, empty line removal, and token counts | Packing changes representation; measure each configuration against its baseline |
| **`files-to-prompt`** | PyPI (`files-to-prompt`) | Formats files into clean XML prompt structures without shell overhead | Formats input; no token reduction is guaranteed |
| **`local_ai_artifact`** | Local AI Hub MCP | Fetches exact line slices (`slice`) or evidence fragments | Bounded result size depends on requested ranges and response envelope |
| **`local_ai_task`** | Local AI Hub MCP | Profile-aware role routing; see the model map above | Local routing does not guarantee zero cloud tokens or zero cost |
| **`local_ai_coord`** | Local AI Hub MCP | Agent OS task contracts, durable memory, and verification receipts | Tracks work and reuses state; savings require task-specific measurement |

Do not treat these tool descriptions as benchmarked savings. Report a percentage only with a measured baseline, matched task and environment, and recorded token counts. The single-task Hub comparison in [the P1-5 evaluation](agent-evaluation/p1-5-ab-2026-11-08.md) measured higher input, output, and completion time with Hub; it does not support a general savings percentage.

---

## 4. Usage Examples & Recipes

### A. Measuring Token Impact Before Loading Context
```bash
# Count tokens in a file
tokcount src/main.py

# Measure git diff size before review
git diff | tokcount

# Check entire directory with quiet token count
tokcount src/ -q
```

### B. Bounded Command & Test Execution
```bash
# Pipe a test log into the stdin filter; run bounded native tests
pytest -q --tb=short | trim-run -n 40

# Truncate verbose git log or build output via pipe
git log --oneline -n 100 | trim-run -n 30
```

### C. High-Density Codebase Mapping
```bash
# Map entire codebase (default 250 lines)
repo-map .

# Map specific subdirectory with higher line limit
repo-map src/local_ai_hub --max-lines 500
```

### D. Structural AST Code Search
```bash
# Search for all async function definitions
sg scan --pattern 'async function $NAME($$$) { $$$ }'

# Search for React hooks
sg scan --pattern 'useEffect($$$)'
```

### E. Bounded Text & File Search (`rg` & `fd`)
```bash
# Search for patterns with bounded matches (avoid massive output)
rg -n -m 5 "def load_config" src/

# Find files matching pattern within 3 directory levels
fd -e py -d 3 config
```

### F. JSON Filtering with `jq`
```bash
# Extract only relevant fields from API or CLI responses
curl -s http://127.0.0.1:11435/api/live/status | jq '{version, hub_online, active_model}'

# Filter complex JSON arrays to minimal identifier tuples
cat data.json | jq '[.items[] | {id: .id, name: .name}]'
```

### G. Compact Git Hygiene
```bash
# Compact git inspection
git status -s
git diff --stat
git log -n 5 --oneline
```

---

## 5. Agent Rules of Engagement (Token Economy Policy)

When paired with an AI coding agent, the following rules are permanently active in `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`:

```markdown
<!-- BEGIN TOKEN ECONOMY POLICY -->
- Zero full-file dumping: Never read files >80 lines in their entirety. Use `repo-map` for high-level structure, `grep-ast <pattern> <file>`, targeted line slices, or `local_ai_artifact(action="slice")`.
- Fast code search: Use `rg` (`ripgrep`) with `-m 5` / bounded matches and `fd` for file finding before opening files.
- AST & structural code search: Use `ast-grep` (`sg`), Serena LSP (`find_symbol`, `find_referencing_symbols`), or `local_ai_repo(action="code_index")` before opening files.
- Context compression & token measurement: Use `repomix --compress` or `files-to-prompt -c` for repo snapshots. Use `tokcount` to measure exact tokens.
- Bounded command outputs: Run tests and builds with the agent host native command tool; use `trim-run` only with bundled `tokcount`/`repo-map`, read-only `rg`/`fd`/`grep-ast`, or stdin pipelines such as `git log | trim-run`. Use `jq` for JSON.
- Surgical edits: Prefer targeted block replacements over rewriting entire files.
- Local model delegation: Route routine microtasks, reviews, and second opinions to local models via `local_ai_task(action="review"|"second_opinion")`.
<!-- END TOKEN ECONOMY POLICY -->
```
## MCP response economy

The MCP boundary enforces an aggregate response budget, not only per-field truncation. Agents should use compact/minimal profiles, stable `reuse_key` values, `response_profile="delta"` for repeated changing queries, cached result reuse, and artifact slices for exact detail. Independent local tasks should use the existing batch action. Command responses keep status, summary, changed paths, and failures inline; full stdout/stderr remains artifact-backed.

---

## 6. Caveman Ultra & Instruction File Compaction

Local AI Hub ships with Caveman Ultra mode enabled by default on all endpoints:

1. **Endpoint Level**:
   - `[token_saving].concise_local_output = true` (default in `defaults.toml`): every local model invocation automatically receives Caveman Ultra system instructions ("answer directly, payload only, grammar stripped, no filler, preserve all technical facts").
   - `[token_saving].compress_local_input = true` (default): safe whitespace compaction for plain text inputs.

2. **Automated File Compression (`hubctl compress-instructions`)**:
   Stage project-level `AGENTS.md` and installed skills/rules for review before apply:
   ```bash
   # Stage a candidate for the current project
   python tools/hubctl.py compress-instructions --root .

   # Review the exact candidate manifest
   python tools/hubctl.py compress-instructions review-staged --root . --manifest PATH_TO_MANIFEST

   # Apply only the reviewed bytes using the returned digest
   python tools/hubctl.py compress-instructions apply-staged --root . --manifest PATH_TO_MANIFEST --manifest-sha256 REVIEWED_DIGEST
   ```
   For a profile-wide stage, add `--all-agents` to the first command. Review each emitted manifest separately with its containing repository root, then apply or restore only with the digest returned by that review.
   Safety guarantees:
   - Full byte-for-byte SHA-256 backup before any candidate is generated.
   - Deterministic verification: code fences, backticks, URLs, file paths, and version numbers must match.
   - Model semantic equivalence review: local LLM verifies no meaning, condition, or negation is weakened or missing.
   - Apply and restore use the reviewed manifest and exact digest; they do not regenerate candidate text.

The telemetry ledger separates raw response estimate, projected response estimate, saved estimate, operation category, cache outcome, and budget reason. The bounded context ledger adds recent metadata-only pressure and cache summaries. This enables before/after analysis of Hub, search, command, validation, edit, artifact, and coordination context without persisting prompts or source content.
