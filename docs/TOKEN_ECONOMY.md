# Token economy and bounded context

Use the smallest source and output slices that answer the current question,
then measure whether this reduced the cost of the complete task. Indexes,
local models, compact replies and cached context have overhead; none implies a
general token, latency or monetary saving.

Installation belongs in [installation](INSTALLATION.md), model selection in
[model capabilities](MODEL_CAPABILITIES.md), and host integration policy in
[MCP and agents](MCP_AND_AGENTS.md). This guide covers the token tools and their
measurement limits rather than duplicating generated agent instructions.

## Bundled tools

The entry points are declared in [pyproject.toml](../pyproject.toml) and implemented
in [token_economy.py](../src/local_ai_hub/token_economy.py).

| Tool | Purpose | Limitation |
|---|---|---|
| `tokcount` | Counts lines, words, characters and tokens for named `o200k_base` / `cl100k_base` encodings. Accepts paths or stdin. | Exact only when the verified tokenizer data is available locally. JSON output reports per-encoding provenance; otherwise counts are estimates. It does not count a provider's entire serialized request or bill. |
| `trim-run` | Strips ANSI codes and emits bounded head/tail output. Can filter stdin or run a restricted read-only command allowlist. | Truncation removes output. It is not a general shell, test runner or execution sandbox. |
| `repo-map` | Produces a bounded source outline, using available syntax support and fallback scanners. | An outline is not complete semantic coverage or a substitute for the relevant source body. Default output limit is 250 lines. |
| `local_ai_artifact` | Fetches bounded source/artifact slices through MCP when connected. | The requested slice and response envelope still consume tokens. |
| `local_ai_repo` | Returns indexed repository evidence and bounded context. | Read coverage, freshness, truncation and continuation fields before relying on a result. |

Optional tools such as `rg`, `fd`, `jq`, `grep-ast`, `ast-grep`, `repomix` and
`files-to-prompt` can help with targeted discovery or formatting. Availability
depends on the installation; they are not all bundled Python entry points.
Packing a repository does not by itself make the resulting context smaller.

## Measure with provenance

```bash
# Inspect counts and tokenizer provenance for a specific source file.
tokcount --json src/local_ai_hub/config.py

# Measure the current diff; the JSON provenance still matters.
git diff -- src/local_ai_hub/config.py | tokcount --json
```

Token counting does not implicitly download tokenizer files. Read
`token_count_provenance.exact` and `by_encoding` in JSON output before reporting
an exact count. `tokcount -q` emits a number without that provenance; retain the
JSON output for comparisons. A sum of separately tokenized files is not
necessarily identical to tokenizing one concatenated prompt with separators.

## Bound discovery and command output

```bash
# Find relevant definitions without opening every source file.
rg -n -m 5 'def load_config' src/local_ai_hub/config.py

# Obtain a bounded structural overview before choosing exact source slices.
repo-map src/local_ai_hub --max-lines 120

# Filter existing output; trim-run does not launch this git command.
git log --oneline -n 30 | trim-run -n 12
```

`rg -m` limits matches per file, not the total output across a tree. Narrow the
path or symbol first and use the agent host's output budget. Structural
`ast-grep` searches use `sg run --pattern ...`, for example on a JavaScript
project with that CLI installed:

```bash
sg run --lang javascript --pattern 'useEffect($$$)' src/
```

Run bounded tests with the native command tool and preserve the test exit code.
For Bash, `pipefail` prevents an output filter from hiding pytest failure:

```bash
set -o pipefail
python -m pytest -q tests/test_test_environment_isolation.py --tb=short 2>&1 | trim-run -n 40
```

This is an example of an explicit test selection, not the right validation for
every change. Keep the full output in a command artifact when a reviewer or
receipt needs it. A truncated display is not proof of a successful test.

## MCP response budgets and reuse

The configured MCP default aggregate response budget is 8192 tokens, with
per-tool limits in [defaults.toml](../src/local_ai_hub/defaults.toml), including
2000 for status and 6000 for RAG. An action can impose a minimum response budget
or reject an undersized request; inspect its live schema rather than assuming
all tools accept the same controls.

Use compact profiles, valid reuse keys and delta responses where exposed. Reuse
unchanged evidence; request artifact details only for unresolved questions.
Follow returned continuation cursors for incomplete results. A response within
a token budget does not imply that it covers the full repository or task.

The context and telemetry ledgers distinguish raw and projected estimates,
operation categories, cache outcomes and budget reasons. Those estimates help
compare runs, but do not replace a matched end-to-end measurement of input,
output, local inference, elapsed time and result quality.

## Concise model output and instruction compaction

`token_saving.concise_local_output` and `token_saving.compress_local_input` both
default to `true`. They request concise local output and apply supported input
compaction; a configured flag does not prove that every backend or payload took
that path. Preserve constraints, code, citations and evidence when reviewing any
compressed result.

Instruction compression stages candidates for review before applying them:

```bash
python tools/hubctl.py compress-instructions --root .
python tools/hubctl.py compress-instructions review-staged --root . --manifest PATH_TO_MANIFEST
python tools/hubctl.py compress-instructions apply-staged --root . --manifest PATH_TO_MANIFEST --manifest-sha256 REVIEWED_DIGEST
```

Replace the manifest path and reviewed digest with the values from that run.
For profile-wide staging, `--all-agents` selects the supported installed agent
files; review each manifest with its containing repository root. Apply and
restore use reviewed bytes and the manifest digest rather than generating a new
candidate. Backups and deterministic protected-token checks help detect changes;
a model's semantic-equivalence verdict is advisory and cannot guarantee that no
condition, negation or meaning was lost. Review the actual diff.

## Interpreting earlier measurements

The [2026-11-09 snapshot-bound comparison](agent-evaluation/p1-5-ab-snapshot-2026-11-09.md)
reported higher input tokens and elapsed time with Hub for that task; its test
suites differed and its environment fingerprint was incomplete. It establishes
no general savings or equivalent-quality result. Record a matched task, source
revision, environment, tokenizer provenance and quality check before publishing
a new percentage.
