# Testing and release gate

Performance experiments are separate from release acceptance. The queue runner accepts
`--resource-mode live` (default) or explicit `nominal-fixture`, stores same-decision
resource metadata, synchronized burst observations and drained-state evidence. Slots
within a burst are dependent; a short smoke does not meet the 1,000-independent-pair
tail gate. Rejection latency is separate from successful enqueue/cancel latency.

`python tools/cython_experiment.py --work-dir ABS_EXTERNAL_BUILD_DIR --output ABS_EXTERNAL_RESULT_JSON`
requires the optional `performance` dependencies and a complete existing compiler/SDK.
It rejects checkout build/output paths, preserves failures with exit 1, validates native
parity and compares an allocation-inclusive adapter against current production SimHash.
Votes-only reference speedup is explicitly separate. The dedicated Windows CI workflow
retains compiler, SDK, binary provenance and three fresh-process sample records. This
does not enable a production kernel, satisfy whole-indexing adoption, or prove local
host speedup. See `docs/FINAL_COMPLETION_PLAN.md`.

Release gate order matches CI. Preserve a live working checkout; use a separate clean release checkout for packaging and run `python tools/release_check.py --strict-tree` there. Do not use `git clean` to prepare a developer checkout. In an installed development checkout, use `python tools/release_check.py --allow-installed`.

During implementation, run only explicit test files or selected markers; unconstrained pytest collection is blocked for this repository. Run `python -m compileall -q src tools tests` and the configured lint/type checks. After implementation and targeted validation, run the full suite with `python -m pytest --run-all --no-cache -q` only when full-suite validation is required, then run `python tools/selftest.py`. For post-test checks use `python tools/release_check.py --post-test` on the appropriate working checkout; `--strict-tree` cannot be combined with `--post-test` or `--allow-installed`. Install development dependencies only in the isolated release environment. Build the wheel and source distribution, install the wheel into a fresh environment, and smoke-test its version. The release check rejects local config, runtime databases, generated/cache payloads and internal workspaces. Pytest is configured to fail on resource leaks, unraisable exceptions and unhandled thread exceptions. The desktop cutover gate checks native desktop source and package inventory.

For a live developer installation that intentionally contains managed runtime state, use `python tools/release_check.py --allow-installed`. This allows only the documented installation/runtime directories and generated payloads; the clean-checkout and CI commands above remain strict.

Focused release coverage includes `tests/test_release_contract.py`, `tests/test_release_runtime.py`, `tests/test_async_coordination_reliability.py`, and `tests/test_agent_state_reliability.py`. It checks guarded context documentation and schema, deterministic evidence precedence, concise machine-readable degradation warnings, missing preload/code-intelligence/local-model fallbacks, disabled Agent OS behavior, unchanged delta reuse, and rejection of retired context modes.

For every degraded response, assert both: (1) a bounded warning object with a stable `code` and actionable `message`, when that fallback emits a warning; and (2) useful deterministic/indexed content, evidence, or continuation metadata. Deterministic fast fallback is identified by `degraded`, `context_source`, and `continuation`; guarded local-model fallback is identified by `model_degraded` and `model_degraded_reason`. A timeout or unavailable optional backend is not permission to invent facts. Run the focused gate with:

```powershell
python -m pytest -q tests/test_release_contract.py tests/test_release_runtime.py tests/test_async_coordination_reliability.py tests/test_agent_state_reliability.py
```

Regression tests cover configuration/hardware profiles, setup behavior, repository filtering, external MCP transport/session lifecycle, preprocessing controls, deterministic/security/import analysis, code-index queries, cache recovery/LRU, semantic-cache vector decoding, command policy, bundles including binary embeddings/integrity/path limits, native desktop and bridge controls, retired dashboard CLI rejection, GCI snapshot/commit flows, and a real HTTP subprocess with request authentication, body limits, security headers and binary bundle upload.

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
python -m pytest --no-cache -q tests/test_distill.py tests/test_dpo_loss.py tests/test_speculative_decoding.py tests/test_visual_diff.py tests/test_visual_diff_integrity.py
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

Use the bounded probe for representative workloads. It reports wall-clock min/mean/P50/P95/P99/max and suppresses target stdout/stderr:

```powershell
python tools/performance_probe.py --stage preprocess --iterations 3 --warmup 1 -- python -m pytest -q tests/test_performance.py -k preprocessor
python tools/performance_probe.py --stage index --iterations 3 --warmup 1 -- python -m pytest -q tests/test_performance.py -k batch_indexes
python tools/performance_probe.py --stage rag --iterations 3 --warmup 1 -- python -m pytest -q tests/test_rag_fragment_cache.py
python tools/performance_probe.py --stage mcp --iterations 3 --warmup 1 -- python -m pytest -q tests/test_mcp_server.py
python tools/performance_probe.py --stage http --iterations 3 --warmup 1 -- python -m pytest -q tests/test_http_server.py
```

All optional extras can be installed with `pip install -e ".[local-nlp,intel-accelerators,token-economy,performance,profiling,dev]"`. Add `--profiler py-spy` or `--profiler scalene` to print the exact wrapper command and availability. Do not accept an optimization based only on repository complexity; require a representative end-to-end improvement of roughly 15–20%.

The isolated Cython candidate can be measured with `python tools/cython_experiment.py`. Native SimHash acceleration is integrated in `src/local_ai_hub/native_kernels.py` and optional extra `[native]`. When available and enabled on Windows, it accelerates SimHash deduplication with 100% bitwise parity and seamless Python fallback.

T0 candidate benchmarking uses `tools/benchmark_native_candidates.py` and emits `perf_candidate.v1`. Tail acceptance requires at least 1,000 independently measured pairs, parity, a clean identified source, and p95 and p99 gates; synthetic diagnostic baselines cannot pass it. The 117-query relevance quality corpus is tested in `tests/test_relevance_quality_corpus.py`. Profiling evidence for F17/F18/F19/F22 is captured via `tools/profile_evidence_collector.py` and stored in `docs/evidence/performance_profile_evidence_f17_f18_f19_f22.json`.

CI runs CPython 3.11–3.14 on Windows, macOS and Linux. A release is packaged only after tests and self-test pass from a clean export; the final ZIP should then be extracted and tested again. Physical GPU/driver permutations cannot be executed in one CI host, so hardware detection/profile behavior is simulated in deterministic tests and platform matrix jobs.

## Frontend vision review

The offline end-to-end contract is covered by `tests/test_frontend_review_e2e.py` and the deterministic page in `tests/fixtures/frontend_review/`. Run it without a browser, Ollama, network, credentials, or GPU:

```powershell
python -m pytest -q tests/test_frontend_review_e2e.py
```

The test feeds a mocked screenshot/evidence bundle through the public frontend-review context builders, maps findings to stable DOM IDs, keeps only relevant bounded coder context, repairs a temporary copy of the fixture, then rechecks the repaired state. The fixture intentionally contains a below-fold mobile CTA, low contrast, an unlabeled icon button, one console error, and a fake authenticated marker with no credentials.

For a real local review, use the current-tab bridge only after explicit user capture. Qwen3-VL:4B is selected through the configured llama.cpp vision route; the screenshot remains useful without DOM, while DOM/a11y/styles/runtime data improves finding-to-code mapping.
