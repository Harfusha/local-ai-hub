# Testing and release verification

Use checks that exercise the changed contract. A source review, valid plan,
generated inventory and passing runtime test are different kinds of evidence.
Report the command, revision, scope and actual result; record skips or blocked
checks explicitly. See [the documentation baseline](history/2026-12-01-documentation-baseline.md)
for known failures on the revision used for this documentation refresh.

## Prepare an isolated development environment

Follow [Contributing](../CONTRIBUTING.md) and install `.[dev]`.
The supported Python floor is defined in [pyproject.toml](../pyproject.toml).
The [CI workflow](../.github/workflows/ci.yml) owns the exact dependency constraints
and platform/interpreter matrix.

Do not run tests or setup against a user's live state directory. Keep existing
configuration, models, canonical Git records and runtime data intact.

## Select a bounded test cohort

[tests/conftest.py](../tests/conftest.py) rejects an unselected full-suite run.
Use explicit files, node IDs, `-k`, or registered markers.

The `[dev]` extra installs `pytest-xdist`; every pytest command uses the project
default of four workers (`-n 4`), grouped by test file (`--dist=loadfile`), from
`pyproject.toml`. Keep that default; do not override it with serial execution.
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

Run with the configured four workers. Keep pytest's normal cache and
invalidation enabled; do not pass `--no-cache`. The separate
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

## Release validation

Use a separate clean release checkout. Do not use `git clean -fdX` to turn a live
developer installation into one.

| Context | Release-check command |
| --- | --- |
| Source checkout before testing | `python tools/release_check.py` |
| Live development installation with managed state | `python tools/release_check.py --allow-installed` |
| Strict clean release tree | `python tools/release_check.py --strict-tree` |
| Checkout after tests generated allowed caches | `python tools/release_check.py --post-test` |

`--strict-tree` cannot be combined with `--post-test` or `--allow-installed`.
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
