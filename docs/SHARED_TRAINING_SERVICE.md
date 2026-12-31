# Shared training service

`SharedTrainingService` composes the Decision, Nomic, Qwen and Gemma workers
around the durable `TrainingOrchestrator`. Construct it with the local job
database path and the operator's resource-admission callback. Registration
does not load models or launch training. Nomic defaults to CPU.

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

