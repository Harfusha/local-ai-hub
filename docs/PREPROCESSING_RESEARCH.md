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
runs for cold and warm phases. The holdout identity binds prompts, expected
answers, evidence and schema across both phases. Qualification rejects
reports with different holdout identities. Synthetic evidence cannot be marked
operator-reviewed. The report remains unqualified for activation.

## Candidate qualification

Run `python -m tools.model_training.qualify_preprocessing_candidate request.json`
on a local JSON object containing the keyword arguments of
`qualify_preprocessing_candidate`. Supply the export manifest, paired cold/warm
reports, exact runtime identities, pipeline and schema identities, explicit
limits, and their SHA-256 pins. Include `holdout` with the approved
`manifest`, `annotations`, and `output_schema` used for measurement. The
gate rebuilds the holdout and checks each reported prompt and case identity.
Without this content check it retains the baseline. Operator-reviewed reports also
require explicit integer limits `min_long_source_bytes` and
`min_long_cases_per_language_phase`. The gate measures source length in UTF-8
bytes from the verified holdout, and checks coverage and exact/fact quality
separately for Czech and English, cold and warm. Long-group metrics include
p95 latency, TTFT, prefill, throughput and peak memory, with the same resource
limits as the full set. This is a byte-length proxy,
not a tokenizer context-window measurement. Missing coverage prevents a shadow
recommendation. Keep the request and its
private holdout local. For Qwen also supply the measured DFlash2
receipt, its pin and the original `draft_report`. Supply an independently pinned
`draft_identity` with target, draft, runtime, hardware and generation SHA-256
values. The gate checks it against the measured identities. Speedup is the
ratio of total target-only wall time to total draft wall time over matched
cases. Output token counts cannot inflate this ratio. Use
`run_owned_reviewed_qwen_speculation` to measure the same approved holdout
through a resource owner. The owner must admit and verify both modes, provide
the owned loopback endpoint and memory sampler, and confirm cleanup. The
transport never starts a server. A missing owner or unconfirmed cleanup
prevents a usable result. The adapter derives the
receipt from native counters, quality and memory observations. Qualification
recomputes it and checks speculative quality by language. Missing VRAM,
changed runtime, mismatched holdout or altered receipt prevents qualification.
Pins for this command use SHA-256 of UTF-8 canonical JSON
(sorted keys, compact separators, Unicode preserved), not the file bytes.
Training input and worker receipts retain their own file-byte pins.

For operator-reviewed qualification, supply `--export-directory`,
`--export-file-sha256` and `--training-receipt-sha256`. The file pin covers
the exact manifest bytes. The verifier checks the actual GGUF, tensor types,
sidecar inventory and hashes inside the canonical model store. The owned
Qwen measurement runner also requires this verification before admission.
`python -m tools.model_training.verify_preprocessing_export --help` lists
standalone verification arguments. Verification does not qualify or activate.

The command recomputes paired quality, language/phase coverage, latency and
memory checks. Qwen additionally checks draft acceptance, speed and memory
against the exact exported candidate. Synthetic evidence can exercise the
checks but cannot recommend a shadow candidate. Operator-reviewed evidence
can recommend shadow evaluation only. Content hashes do not authenticate the
operator or measurements. No command here installs or activates a model.

Qwen run manifests must carry the explicit `data_class` from the approved
research contract. The exporter propagates it to the unqualified manifest.
A real qualification still requires authorized reviewed holdouts and actual
hardware measurements.
