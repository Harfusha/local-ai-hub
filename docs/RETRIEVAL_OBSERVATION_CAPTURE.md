# Retrieval observation capture

Repository RAG search can record current source chunks for the shared embedding
teacher queue. Capture requires `training_capture.enabled=true`, mode
`personal`, an explicitly listed personal repository root and an explicitly
listed code subdirectory. Default configuration captures no content.

The search path verifies source ownership and current indexed chunks, excludes
unsafe text, and retains at most 16 distinct chunks. Degraded or incomplete
searches do not capture. Search order is an observation, never a relevance
label. The bounded background writer stores a raw example and queues a teacher
job. It does not run a model or approve labels. Teacher execution and human
approval remain separate, admission-gated operations.

The status field `shared_embedding_capture` reports queued, persisted,
duplicate and dropped observations. A failed write does not affect the search
response. An authorized operator can delete an exact shared record through
`ModelPipelineStore.delete_record`; linked teacher jobs and events are removed
with it. Existing exported datasets require separate retention handling.

To revoke all shared RAG observations for one repository, first disable capture
for that root and drain the collector. Preview with
`python -m tools.model_training.revoke_retrieval_capture --database ABS_DB --root ABS_ROOT`.
Review the count and running-job count, then repeat with
`--confirm-plan PLAN_SHA256` to delete the exact previewed set atomically.
A changed set, active teacher job, or open training job rejects the operation. This deletes shared
records and their queue events. Review exported datasets, training outputs and
backups separately. The command does not erase those copies.

To reset shared captured examples and teacher queues, preview the exact database
state first:

    python -m tools.model_training.pipeline_cli --state-dir ABS_STATE_DIR reset-capture

Review the counts and fingerprint, then confirm that exact snapshot:

    python -m tools.model_training.pipeline_cli --state-dir ABS_STATE_DIR reset-capture --confirm-plan PLAN_FINGERPRINT

Reset rejects changed state, unexpired teacher jobs, and queued, running, or
paused training jobs. It clears examples, review events and teacher queues in
one SQLite transaction. It also deletes previewed digest-named manifests
under the managed `model_training/datasets` directory after rechecking their
hashes. Custom-path
exports, trained outputs and backups remain separate and require separate
retention or deletion.
