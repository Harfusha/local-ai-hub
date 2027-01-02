# Shared training service

## Input preflight

Use `python -m tools.model_training.training_preflight --help` for options.
The command checks existing inputs without opening the job database or starting
a trainer. Supply the
absolute manifest path and its independently recorded file SHA-256. Decision
also requires `--role`. Nomic requires `--approved` and `--dataset`.
Qwen and Gemma require `--approved` and check the local base snapshot.
For example, use `training_preflight decision --manifest PATH --manifest-sha256
SHA256 --role context_budget` after the Python module prefix above.

The JSON result contains aggregate split counts and identities only. Exit code
2 means the inputs were rejected. Snapshot hashing and dataset validation can
read substantial local files. A successful preflight grants no resource
admission, training, qualification or activation authority.

## Synthetic Decision comparison

`python -m tools.model_training.run_synthetic_decision_shadow --seed 17`
trains typed and TF-IDF candidates sequentially for every registered role.
Use `--roles context_budget model_route` to limit the run. The runner writes
synthetic manifests and reports under `C:/AI/benchmarks/local-ai-hub` and
unqualified artifacts under `C:/AI/models/local-ai-hub/experimental`.
The saved manifests and artifact hashes identify the exact inputs and outputs.
The generated fixture is deliberately easy and does not establish production
quality. The runner predicts on dev only and never activates artifacts.

## Decision shadow benchmark

`python -m tools.model_training.benchmark_decision_shadow --help` compares two
pinned local CPU artifacts on the same development rows. Supply the manifest,
baseline and candidate paths with their file SHA-256 values and the role.
The report includes quality, cold load and prediction time, warm latency,
process CPU time and process-wide memory observations. Feature extraction is
included in prediction time. The test split is never predicted, and no active
artifact or qualification record is changed. Process memory is not model-exclusive.

Preprocessing Qwen training requires the sealed approved pipeline manifest.
The shared service supplies it automatically. For the direct CLI, pass
`train --manifest RUN_JSON --approved-manifest APPROVED_JSON`.
The run must pin the approved file's SHA-256. Training and dev files must
match the exact grounded exports from that manifest. Re-pinning modified
files alone cannot authorize them. No training starts when validation fails.

`SharedTrainingService` composes the Decision, Nomic, Qwen and Gemma workers
around the durable `TrainingOrchestrator`. Construct it with the local job
database path and the operator's resource-admission callback. Registration
does not load models or launch training.

For CPU Decision candidate selection, use
`python -m tools.model_training.train_selected_decision --help`.
Supply the approved manifest, role, explicit development limits and a new output
directory. `--include-tfidf` also trains the text candidate and requires
authorized text bound into each reviewed example. `--include-stumps` adds a
bounded, class-weighted gradient-boosted stump candidate over typed features.
If no useful split exists, the candidate is reported unavailable.
`--include-mlp` adds a compact one-hidden-layer CPU MLP trained on typed
features. `--include-hybrid` combines typed features with authorized TF-IDF
text. The command compares
candidates on dev, evaluates only the selected candidate on test, and writes
an inactive, unqualified artifact and report. If no candidate meets the dev
limits, it writes no artifact. Independent qualification remains required.

For durable jobs, pass `decision_selection_specs` to `SharedTrainingService`.
Each spec contains `manifest`, `role`, `output_root`, `output_dir`, `limits`
and optional `seed` and `include_tfidf`. Queue the same spec with
`enqueue_selected_decision` from `selected_decision_adapter`. The output
directory is published after training completes. Reuse checks the artifact
and report against the bound policy and manifest. Resource admission remains
the service owner's responsibility.

The same job can be queued with `enqueue-decision` and run with
`run-decision-cpu --allow-cpu-training` through the shared CLI. Both commands
require the same absolute manifest, limits, output root and output directory,
role, seed and optional `--include-tfidf`, `--include-stumps`, `--include-mlp` and `--include-hybrid` settings. The output root must be
inside `C:/AI/models`. For operator-reviewed local data, pass the same absolute
`--teacher-quality` evidence JSON file to both commands (the existing pinned
teacher-quality contract applies). The queued policy and output identity are checked again
at execution. A successful CPU job remains unqualified and inactive. Nomic defaults to CPU.

Use the existing Decision and Nomic enqueue helpers for those roles. For
preprocessing, use `enqueue_shared_preprocessing` with the exact run manifest,
approved pipeline manifest and target `qwen` or `gemma`. Qwen train/dev files
must match the canonical shared export byte for byte. All three splits are
checked for identity leakage. A resume is a new job with an explicit latest
checkpoint path and the unchanged run manifest.

`service.run(job_id)` checks dispatch admission. GPU workers also check the
owner's admission during training. The callback receives `phase` and the
recipe or identity appropriate to that phase. Supply an actual owner-backed
check. Do not use a constant approval callback for real jobs.

Synthetic and operator-reviewed datasets retain distinct `data_class` values.
Completed training jobs remain unqualified and inactive. Export, runtime
measurement and activation are separate operations.

The local queue interface is available through
`python -m tools.model_training.shared_training_cli --help`. Supply an absolute
`--state-dir` to enqueue Nomic or preprocessing jobs and inspect a job's
redacted status. `run-nomic-cpu JOB --allow-cpu-training` explicitly permits a
CPU Nomic run on the local machine. This command never grants GPU admission.
GPU jobs must be run through a host-owned service with resource admission.
Use `cancel JOB --expected-revision REV` for queued, paused or failed jobs.
Running jobs cannot be cancelled by this CLI. Their worker must stop safely
before the host records a paused or failed state.

