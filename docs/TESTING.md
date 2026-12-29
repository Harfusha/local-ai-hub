# Testing and release verification

Checks are optional for personal local development. Run them when requested or
when they help diagnose a concrete issue. Release, external publication, and
shared production use may have separate checks; they do not block ordinary
source edits. See [the documentation baseline](history/2026-12-01-documentation-baseline.md)
for known failures on the revision used for this documentation refresh.

## Scoped focused checks

The candidate checker can bind a focused check to explicit Git-visible files.
For example, the following binds the named source file, selected test files and
the two checker files.

```powershell
python tools/candidate_check.py --check home_activity_freshness --scope-path src/local_ai_hub/app_status.py
```

Repeat `--scope-path` for every additional dependency that must be bound.
The checker includes selected test files, checker and bootstrap files,
`tests/conftest.py` and `pyproject.toml` automatically.
Other imported modules, configuration, environment and external services are
outside this scope unless represented by an explicitly named Git-visible file.
The current Git HEAD is also bound. Changes outside the named files can affect
the tests and are not detected by scoped identity.

A scoped receipt uses schema 3. Verify it with `--verify-receipt` and the same
`--scope-path` arguments. Full candidate receipts use schema 2 and remain
required for whole-tree verification. Neither receipt authenticates its author.

## Prepare an isolated development environment

Follow [Contributing](../CONTRIBUTING.md) and install `.[dev]`.
The supported Python floor is defined in [pyproject.toml](../pyproject.toml).
The [CI workflow](../.github/workflows/ci.yml) owns the exact dependency constraints
and platform/interpreter matrix.

For local development, tests are optional. Run tests and setup only with a
disposable state directory. Do not use real user state or data. Routine local
work does not require a backup, but test fixtures must stay isolated.

## Installed desktop verification

The installed executable supports `--verify-installed <new-absolute-report>`
for a live Hub probe and Projects read through the desktop transport. Supply
an archive and a target as the second and third arguments to check import.
Import targets must be unregistered paths under the installation's
`artifacts/build/verification` directory. An existing fixture directory must
contain a regular `.local-ai-hub-verification-target` file with the exact
UTF-8 content `synthetic desktop verification` followed by a newline.
Prepare source files separately when testing restored indexes. The archive
contains derived project state and does not recreate source files.

The command creates a new report and marks the fixture as used before import.
Inspect the report and target after an interrupted import. The command does
not verify interactive window navigation.

## Local candidate receipts

For a focused check, an optional receipt can be saved outside the checkout.
Choose a new absolute path in an existing directory.

```powershell
$receipt = Join-Path $env:TEMP ("hub-check-" + [guid]::NewGuid().ToString("N") + ".json")
python -B -m tools.candidate_check --check knowledge --receipt $receipt
python -B -m tools.candidate_check --verify-receipt $receipt --require-check knowledge
```

The receipt is created only when the checks pass and the Git-visible
candidate stays unchanged. Verification compares the current candidate identity
with the recorded one. Any subsequent tracked or Git-visible change invalidates
it. This local file is unauthenticated and does not prove hosted CI, installed
behavior or the identity of its author.

## If you choose to run tests

Run `python tools/knowledge_wheel_check.py` to check business logic delivery
from a locally built wheel. Use a development interpreter with the build,
runtime and test dependencies already installed. The check runs offline,
stages Git-visible package inputs in a temporary directory, installs the wheel
there and exercises the HTTP, MCP and desktop bridge tests. The bridge comes
from the checkout. The check rejects Hub imports outside the temporary install
and changes to the Git-visible candidate during the run. It does not update
the running service or launch the native desktop.

Add `--desktop` to run the Rust editor against the staged bridge and wheel.
Cargo needs the locked desktop dependencies cached locally. This headless
test previews a Czech observation, confirms the save in a temporary project,
reloads the catalog and compares the entire record including its citation.
The check fails if Cargo selects zero matching tests.

Add `--migration` to include task scope migration and independent-clone
knowledge synchronization tests against the same disposable installation.
The tests use temporary Git repositories and separate state databases.

Add `--diagnostics` to test encrypted archive download through the desktop
transport and offline import against the disposable wheel. The HTTP server
and support data in this test are local fixtures.

Run `python -m tools.candidate_snapshot_check` for strict static checks of a
disposable Git-visible source copy. The tool binds copied files to the checkout
fingerprint and checks the checkout again after validation. Internal directory
links are materialized and reported. File links are rejected. This check cannot
prove link behavior, installed services or hosted CI. A release candidate
still fails the strict production-ready gate. The output separates
`source_checks` and `release_checks` and records whether the disposable copy
changed during validation.

For business-test observations, run an authorized local Hub command with
`python -m pytest -p local_ai_hub.pytest_observer` and your selected tests.
The Hub package must be importable in that Python environment. The plugin
records bounded per-test outcomes for the command broker, including local xdist
workers. Use an explicit task and criterion with verification recording enabled
to bind a successful run to the existing verification receipt. Open the mapped
rule in Knowledge and inspect the receipt using its task and command IDs.
Failed runs can return a diagnostic artifact ID. This artifact cannot satisfy
a passing verification gate. A test result does not prove which assertions ran.
The observer limits source files to 256 KiB and reports truncation when needed.

[tests/conftest.py](../tests/conftest.py) rejects an unselected full-suite run.
Use explicit files, node IDs, `-k`, or registered markers.

The `[dev]` extra installs `pytest-xdist`; ordinary local cohorts use the project
default of four workers (`-n 4`), grouped by test file (`--dist=loadfile`), from
`pyproject.toml`. Use serial execution (`-n 0`) when tests share a heavy build,
resource, service slot, or an active repository instruction requires it. CI
continues to use its configured four-worker lane.
Keep test-result caching (`--test-result-cache`) disabled so every selected test
runs on each invocation. Leave pytest's normal cache and invalidation enabled;
do not use `--no-cache` or disable `cacheprovider`.
CI collects branch coverage from all four workers with `pytest-cov` and
exports their combined data through `tools/ci_diagnostics.py`. Coverage runs
pass `--cov-config=pyproject.toml` so subprocesses use the same branch coverage
settings when a test changes their working directory.

```bash
python -m pytest -q tests/test_git_change_intelligence.py tests/test_change_commit_preflight.py
python -m pytest -q tests/test_generator.py
python -m pytest -q -m "mcp and fast"
```

Markers and their categorization live in `pyproject.toml` and `tests/conftest.py`.
The categories include domain markers such as `mcp`, `http`, `repo`, `agent`,
`rag`, `preprocess`, `models` and `storage`, plus `fast`, `slow`, `critical`,
`unit`, `integration` and `acceptance`. Marker labels do not prove that a test uses
a real model, network service or physical device.

Use four workers by default; serialize tests that need an exclusive shared
resource. Keep pytest's normal cache and invalidation enabled; do not pass
`--no-cache`. The separate
`--test-result-cache` optimization is opt-in and disabled under CI, coverage and
full-suite mode.
## Optional numerical and image tests

The core development extra deliberately excludes PyTorch. Collection of the
distillation, DPO loss, and speculative decoding test modules reports an explicit
skip when PyTorch is absent; the remaining suite still runs. These standalone
numerical helpers do not prove integration into HTTP or MCP workflows.

Pillow is a core dependency for desktop vision and visual comparison. The
`ml-tests` extra pins compatible PyTorch and Pillow versions for the additional
test cohort. To reproduce the Linux CPU CI lane, install its CPU wheel first and then the
extra:

```bash
TORCH_REQUIREMENT=$(python -c 'import tomllib; print(next(item for item in tomllib.load(open("pyproject.toml", "rb"))["project"]["optional-dependencies"]["ml-tests"] if item.startswith("torch==")))')
python -m pip install "$TORCH_REQUIREMENT" --index-url https://download.pytorch.org/whl/cpu
python -m pip install -e ".[dev,ml-tests]"
python -m pytest -q tests/test_distill.py tests/test_dpo_loss.py tests/test_speculative_decoding.py tests/test_visual_diff.py tests/test_visual_diff_integrity.py
```

The required `optional-ml` CI job runs this cohort on Python 3.11 and 3.13 with
model downloads disabled, verifies both dependencies import successfully, and
retains JUnit results. Packaging depends on this job, so missing optional
dependencies cannot silently turn the release check into an all-skipped success.
Tests use small tensors, synthetic models, and generated in-memory images; no
weights or GPU are needed.

The strict CI selector collection check runs in this same dependency-complete
job. Run `python tools/validate_ci_selectors.py` after installing the extra;
`--no-collect` checks paths without importing optional test modules. Missing
node IDs and empty `-k` filters remain errors in strict mode.

## Offline provider and distribution checks

`python tools/check_provider_assets.py` checks all seven portable provider
bundles, their release versions, and the managed install/update prompt blocks
against the source generators. It performs no installation or host configuration.
Regenerate intentional changes with:

```bash
python tools/setup.py --config config.toml.example --generate-only --skip-agent-config --skip-companion-skills
python tools/check_provider_assets.py
```

After building the wheel and source archive, run
`python tools/check_package_artifacts.py dist`. It verifies their actual runtime,
provider and desktop input bytes, including embedded fonts and their licenses,
and rejects retired frontend payloads. CI and release publication both require
this check before the installed-wheel MCP smoke. That smoke disables model,
preprocessing and external code-intelligence startup explicitly.

## Performance probes

## Static and documentation checks

From the repository root:

```bash
python -m compileall -q src tools tests
python -m pyflakes src tools
python -m ruff check src tools tests
python -m mypy
```

Mypy covers its explicit configured module list, not the entire application.
See [type-safety scope](TYPE_SAFETY_ROLLOUT.md).

For prose and generated instruction changes:

```bash
python tools/check_docs.py
python tools/sync_provider_docs.py --check
python tools/sync_prompt_policies.py --check
python tools/surface_inventory.py --check
python -m unittest discover -s tests -p test_documentation_checks.py
python -m pytest -q tests/test_provider_documentation_sync.py tests/test_technical_documentation.py tests/unit/test_live_search_benchmark.py
python -m pytest -q \
  tests/test_setup.py::test_setup_generation_refreshes_managed_policy_blocks_in_install_prompts \
  tests/test_setup.py::test_setup_generation_rejects_invalid_operator_prompt_blocks \
  tests/test_setup.py::test_instruction_policy_blocks_match_generated_policy_sources \
  tests/test_setup.py::test_global_policy_has_explicit_read_only_and_fallback_contract
```

[Documentation maintenance](DOCUMENTATION.md) explains regeneration and the
separate reviewed response-policy ledger. Use existing example/contract tests
when changing a documented schema or generator. The lightweight docs checks do
not start the Hub or require model downloads.

For changes to CI selectors, `python tools/validate_ci_selectors.py --no-collect`
checks referenced files only. Omit `--no-collect` to also validate collection and
selected test nodes; that stronger check requires the applicable test imports
and can expose existing application errors.

## Native desktop

The supported UI is the Rust desktop. The Python bridge and HTTP/API service
remain part of its integration. Use:

```bash
python tools/check_desktop_cutover.py
cargo fmt --manifest-path desktop/Cargo.toml --check
cargo test --manifest-path desktop/Cargo.toml --locked
```

The Cargo checks require the platform dependencies in [Desktop](DESKTOP.md).
Choose the relevant Python bridge/operator tests for a change; for example
`tests/test_desktop_cli_contract.py` and `tests/test_desktop_operator_catalog.py`.
[Desktop CI](../.github/workflows/desktop.yml) owns its platform jobs and packaging.
A successful build or mocked bridge test does not replace interactive native
window, installed-binary and platform acceptance in [Desktop parity](DESKTOP_PARITY.md).

To exercise the project logic refresh on Windows, point `HF_HOME` at a local
cache containing the configured embedding model before pytest isolates the
home directory. The test runs offline, edits a temporary project and waits for
the worker to persist a newer card. It then verifies the updated rule through
the desktop Knowledge query.

```powershell
$env:HF_HOME = "$HOME/.cache/huggingface"
$env:HUB_DESKTOP_LOGIC_E2E = "1"
python -m pytest -n 0 -q tests/test_desktop_isolated_actions.py -k refresh_business_logic
```

## Release validation

Use a separate clean release checkout. Do not use `git clean -fdX` to turn a live
developer installation into one.

| Context | Release-check command |
| --- | --- |
| Source checkout before testing | `python tools/release_check.py` |
| Live development installation with managed state | `python tools/release_check.py --allow-installed` |
| Strict clean release tree | `python tools/release_check.py --strict-tree` |
| Strict temporary source snapshot | `python -B -m tools.release_source_check` |
| Checkout after tests generated allowed caches | `python tools/release_check.py --post-test` |

The temporary source snapshot copies only Git-visible files, verifies their
captured hashes and checks that the checkout stays unchanged. It runs the
strict release checks without removing local state or build outputs. The
snapshot has no Git metadata, so run the checkout's tracked-file checks as
well. A passing snapshot does not establish installed or hosted acceptance.

`--strict-tree` cannot be combined with `--post-test` or `--allow-installed`.

For checkout-bound results, add `--bind-candidate --json` to the release check.
The report records HEAD and a SHA-256 of Git-visible staged, unstaged and
untracked content. The check fails if that identity changes during execution.
Ignored files, installed runtime, environment and external services are outside
this identity and require separate evidence. Submodules are currently rejected.
A hygiene check does not establish runtime readiness.

When a full-suite release/integration run is requested, use the explicit opt-in:

```bash
python -m pytest --run-all -q
python tools/selftest.py
```

Follow the current CI jobs for the complete release sequence: static and focused
contract checks, platform tests and self-test, clean packaging, installation into
a fresh environment, installed version/dependency checks, and real MCP wheel
smoke. A failed or interrupted command does not produce a passing receipt.

The source packaging commands used by CI are:

```bash
python -m pip wheel . --no-deps --no-build-isolation -w dist
python -c "import setuptools.build_meta as b; print(b.build_sdist('dist'))"
```

Run them in the prepared release environment with its build dependencies.
The workflow also records provenance for the actual wheel bytes and tested
commit. Results for a previous commit, a source import, or a different artifact
do not validate that wheel.

## Performance, models and hardware

[Performance budgets](PERFORMANCE_REGRESSION_BUDGET.md) distinguishes executable
microbenchmark gates from historical measurements. The bounded probe can wrap a
representative workload:

```bash
python tools/performance_probe.py --stage index --iterations 3 --warmup 1 -- python -m pytest -q tests/test_performance.py -k batch_indexes
```

Report repository/fixture size, cache state, host, model/backend, repetitions,
quality and latency together. Synthetic, nominal-resource and mocked workloads
must retain those labels. Short repeated samples do not satisfy a gate requiring
1,000 independent pairs.

`tools/cython_experiment.py` is an isolated optional compiler experiment; it
requires the `performance` extra and a compiler/SDK, with output outside the
checkout. Installing `.[native]` supplies Cython, not proof of a compiled kernel.
[src/local_ai_hub/native_kernels.py](../src/local_ai_hub/native_kernels.py) chooses
an available extension or the Python implementation; validate parity and
end-to-end benefit on the actual platform before making acceleration claims.

Hardware-profile tests can simulate detected devices. They do not prove GPU
allocation, unload, model quality, Windows automation or another platform's
driver behavior. Those need explicit live evidence.

## Browser evidence review

`python -m pytest -q tests/test_frontend_review_e2e.py` exercises an
offline synthetic page/evidence workflow. It uses a mocked screenshot bundle;
it does not prove the native Hub UI, current-tab extension or live vision model.

For a real capture, use the explicit capture modes and local-origin setup in
[browser automation](BROWSER_AUTOMATION.md). Record whether the selected vision
backend actually ran and keep that result separate from deterministic fixture
validation.

## Tool-choice evaluation

`python tools/evaluate_tool_choice.py --tasks` prints the 24 public CZ/EN task
prompts, task fingerprint, and `tool-choice-trace-v4` format. Expected tool
actions and arguments stay hidden. Collect one trace per task for each run;
include `first_action_source` (`hub`, `native`, or `none`), the observed first
action, `native_actions` (the full ordered list of native action categories for
the task), an `arguments_match` boolean, completion and correctness judgments,
unnecessary call count, elapsed time, and token counts. Hub actions use a
`family.action` identifier. Native actions use only a bounded category such as
`native.shell`, `native.git`, or `native.file`; no command or arguments are
stored. The list is capped at 128 entries per task. If the first action is
native, its category must match the first list entry; `none` means no client
action occurred and requires an empty list and `unnecessary_calls == 0`. The observer compares actual Hub
arguments locally and stores only the boolean; it must be `false` when the Hub
action was wrong or a native action occurred first. The evaluator rejects raw
argument fields and unknown trace fields; do not store raw replies, prompts,
source, personal data, or credentials in traces.

Trace values and run identity are supplied attestations. The evaluator checks
their format, equality and internal consistency, but it does not authenticate
the observer, capture the client event, prove that the claimed model/profile/
repository were actually used, or verify that a revision object exists. Treat
the observer and comparison-file producer as trusted local components.

For a before/after comparison, provide `baseline` and `candidate` objects, each
with `model_id`, `profile`, `repository_id`, `source_revision`, the exported
`suite_fingerprint`, and a `traces` array. The evaluator rejects mismatched
model, profile, repository identity, suite fingerprint, duplicate/missing task,
or invalid measurements. Model, profile and repository metadata must use safe
identifier forms. Source revisions may differ; task inputs may not. Each
`source_revision` must have the full 40-character SHA-1 or 64-character SHA-256
Git object ID syntax; this checks format, not whether the object exists.
`python tools/evaluate_tool_choice.py --compare comparison.json` reports each
run, Hub/native/none first-action counts, total native action count, number of
tasks with native actions, bounded native-action categories, their full-run
category count deltas, and candidate-minus-baseline metrics,
including no-tool accuracy separately from tool-task accuracy. A negative
delta in unnecessary calls is favorable.

Synthetic evaluator tests verify the contract only. They are not client traces
or evidence of live model performance. The privacy-safe trace format is
`tool-choice-trace-v4`; older traces and traces without an explicit first-action
source or bounded native-action list are rejected.

## Focused candidate checks

Run the named checks to bind local test results to an unchanged Git-visible
candidate. Checks can be combined in one invocation.

```powershell
python -m tools.candidate_check --check knowledge --check migration
python -m tools.candidate_check --check execution --check laya --check qualification
```

The execution check includes the verified-execution and Git change suites and
can take several minutes. Results cover the named local tests only. A changed
candidate fails the binding check. Hosted, installed and hardware acceptance
require their own evidence.
