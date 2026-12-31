# Preprocessing research training

The Qwen research adapter connects approved preprocessing exports to the
CUDA QLoRA worker. Gemma uses the dedicated Q4_0-aware QAT worker through
`register_gemma_qat`. Both produce local research adapters. Deployment
quantization, DFlash2 compatibility, hardware qualification and activation
remain separate steps.

## Preparation

1. Export a sealed, approved preprocessing manifest with
   `write_preprocessing_sft_dataset` from `pipeline_export`.
2. Create a `preprocessing_sft` run manifest accepted by
   `load_run_manifest`. Set `train_file` to the exported train split and
   `evaluation_file` to dev. Keep test untouched.
3. Pin the approved manifest's file SHA-256 in `approved_manifest_sha256`.
   Set `revision` and `preprocessing_target.base_model_revision` to the same
   exact revision. Set `preprocessing_target.base_tree_sha256` using
   `base_snapshot_digest` on the local snapshot. Include the selected
   model family and deployment quantization from `TARGETS`.
4. Set `training.device=cuda`, `quantization=4bit`,
   `epoch_checkpoints=true` and an explicit integer seed. Keep base,
   adapter output and checkpoints under the canonical model store.

## Dispatch

`preprocessing_research_contract` validates the inputs without loading
weights. `register_preprocessing_research` returns the immutable recipe for
`TrainingOrchestrator.enqueue`. Supply the current resource owner's admission
callback at registration and again to `TrainingOrchestrator.run`. The worker
rechecks admission before loading the local model. No model downloads are
allowed. Use a new job ID for a resumed run.

For resume, pass `resume_from` pointing to the latest direct epoch directory
under the run's `.checkpoints` and `checkpoint_sha256` for its
`checkpoint.json`. The trainer also verifies checkpoint inventory, training
identity and runtime before restoring state.

CPU tests use synthetic files and a fake worker. They do not prove CUDA
training, deployment conversion or quality. A research receipt never grants
activation. Real runs require authorized local data and an actual resource
lease.

## Gemma QAT dispatch

Use `register_gemma_qat` with the pinned local base snapshot, approved
manifest and its file hash, explicit QAT settings, data class and current
resource admission callback. Enqueue the returned recipe with the approved
manifest hash. The dedicated worker verifies admission during training and
validation. Its receipt binds the QAT adapter files. Resume requires the
latest checkpoint and its exact metadata hash. Qwen QLoRA cannot serve as
a substitute for this QAT path.

## Paired holdout

`run_reviewed_preprocessing_holdout` in `preprocessing_holdout_adapter`
takes the sealed pipeline manifest, output schema, paired runtime identities,
and independently supplied annotations for every test record. Each annotation
contains language, phase and field-to-source-span evidence. Spans must match
the approved teacher evidence. Supply the actual resource admission and
execution callbacks. They receive prompts without expected answers. The report
binds the manifest, annotations, schema and runtime identities. Use separate
runs for cold and warm phases. Synthetic evidence cannot be marked
operator-reviewed. The report remains unqualified for activation.
