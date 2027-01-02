# Local Model Fine-Tuning

## Portable synthetic pipeline smoke

Run the synthetic capture, review, export and CLI contract checks without loading a model or reading project data:

```powershell
python -m pytest -q tests/test_preprocessing_training_acceptance.py tests/test_model_pipeline_cli.py
```

The tests use temporary stores and synthetic fixtures. They check software behavior and reproducible export metadata; they do not produce approved real labels, qualify a model, or authorize training or activation. Keep their artifacts out of real training datasets.

## Offline Decision candidate staging

After transferring a candidate package through an approved channel, stage it
on the target machine with the package digest pinned out of band:

```powershell
python -m tools.model_training.stage_decision_candidate `
  --state-dir C:\path\to\hub-state `
  --package C:\path\to\decision-candidate.json `
  --sha256 <operator-verified-package-sha256>
```

The command validates the package and qualification, writes candidate weights
to the configured model store and keeps qualification evidence under the Hub
state directory. It only stages an immutable candidate; activation still
requires the separate qualification and operator workflow. The package digest
must be checked against the sender's trusted channel before running the
command.

Reviewed Nomic jobs require the original approved pipeline manifest as well
as the run manifest and triplets. Pass its absolute path with
`enqueue-nomic --approved`. The worker reconstructs the triplets and checks
their digest against the run before loading a model. Forward-available splits
are required. Synthetic exports cannot enter the native trainer.

## Time-aware dataset splits

`build-manifest` and `train-decision` accept `--split-policy capture_time_v1`.
`build-manifest` retains the `hash` default for exploratory workflows.
`train-decision` defaults to `forward_available_v1`. Operator-reviewed Decision
qualification and Nomic/preprocessing training exports require that policy. The time policy orders
deduplicated groups by local record creation time and rejects overlapping or
tied boundaries. The manifest binds each capture timestamp and the policy.
This measures ingestion order, which may differ from source event time.
It does not prove that labels were available at the historical cutoff.
For strict forward evaluation select `--split-policy forward_available_v1`.
This additionally requires final training approvals before the first dev
capture and dev approvals before the first test capture. It rejects missing,
invalid or late approval timestamps. It uses local event timestamps, so source
event-time provenance still needs separate verification. Retrospective bulk
labeling will usually fail this policy.

## Readiness and Decision selection measurements

`python -m tools.model_training.data_readiness --database ABS_DB --check-manifests`
checks manifests using `forward_available_v1`. Its report distinguishes
late labels and overlapping capture groups from missing approvals. A buildable
manifest does not establish label quality or authorize training.

`train_selected_decision` accepts an optional `max_p95_decision_path_ms`
in its development limits JSON. Selection reports `p50_decision_path_ms` and
`p95_decision_path_ms` for feature extraction and prediction together.
`p95_predict_ms` remains prediction-only. These measurements exclude artifact
loading and Hub routing. Use the runtime benchmark for end-to-end admission
and cold-load measurements.

## Teacher language qualification

New `operator-reviewed-local` training requires
`teacher-training-policy-v2`. Supply `language_rules` for both `cs` and
`en`, with explicit `min_groups`, `min_group_accuracy`,
`min_answer_coverage`, `min_negative_groups` and
`max_false_acceptance`. Decision policies require independently assessed
negative groups in each language. Other tasks set `min_negative_groups` to
zero. Choose thresholds from the task risk and representative holdout.

Gold rows must carry independently reviewed `language` values. The evaluation
reports `by_language_groups` alongside per-language row counts. Recompute
the evaluation and obtain a new review bound to the v2 policy and evaluation
digests before training. Historical v1 evaluations remain readable. Synthetic
v1 acceptance cannot authorize real training or activation.

## Annotation group planning

Run `python -m tools.model_training.annotation_plan --policy POLICY_JSON`.
An optional `--database ABS_DB` adds read-only aggregate review counts and
manifest feasibility. The policy supplies `confidence` and a `roles` mapping.
Each role specifies positive integer `train_groups` and `dev_groups`, plus
fractional `accuracy_error` and `false_accept_limit` between zero and one.
Choose these targets for the actual task and representative population.

The planner uses conservative independent-group bounds with a family-wise
confidence adjustment. It budgets a separate negative holdout assuming zero
false accepts. Review counts alone cannot establish independence, negative
coverage, teacher accuracy or qualification. Observed errors require a
different bound. Preserve a final untouched holdout and validate the actual
grouped splits before training.


## Read-only Decision role preflight

Add `--decision-role context_budget` or repeat the option for other known
Decision categories to check each role against the actual CPU trainer contract.
The check requires forward-available time splits. The report gives
closed-label, abstention and declared-group counts per
split when trainable, or a bounded failure reason. It never includes examples
and does not qualify or activate a model.

## Capture retention preview

Run `python -m tools.model_training.pipeline_cli --state-dir ABS_STATE retention-plan --as-of UNIX_SECONDS --min-age-seconds AGE` to inspect old capture metadata. The cutoff is fixed for the preview. Creation and last update must both precede it. The bounded plan fingerprints the snapshot and reports pending teacher work and active leases. It does not delete or authorize deletion. Check each record with `record-impact` before using the separate explicit deletion command. Custom exports and trained artifacts require separate review. No automatic retention period is assumed.

## Read-only dataset preflight

Run `python -m tools.model_training.data_readiness --database ABS_DB --check-manifests`
to attempt the actual grouped, duplicate-aware split builder without writing
datasets. Optional `--targets ABS_JSON` specifies operator-selected group
targets per role and limits preflight to those roles.

The report includes split example counts and declared group counts when
buildable. Leakage checks may merge declared groups. A buildable manifest
does not establish label quality, teacher accuracy, or qualification.
Three independent groups are the minimum for nonempty train/dev/test.
Production quality targets require representative reviewed data and explicit
acceptance criteria.


## Teacher quality before reviewed training

The shared Qwen and Gemma preflight requires `training.teacher_quality` for
`operator-reviewed-local` jobs. Supply absolute local `database_path`,
`gold_path` and `policy_path`, file-byte `gold_sha256` and `policy_sha256`,
`teacher_model`, `teacher_revision`, and `evaluation_sha256`. The latter
is the SHA-256 of canonical UTF-8 JSON for the evaluation object, using sorted
keys and compact separators. The policy pins the approved manifest, canonical
gold and teacher identity and specifies minimum group, accuracy and coverage
thresholds. Use `python -m tools.model_training.evaluate_teacher_holdout
--help` for the local assessment command and `--qualification-policy`.

Preflight recomputes the assessment against the exact approved manifest.
Supply also `review_path` and `review_sha256` for the operator-attested
`teacher-training-review-v1` document. It binds the approved manifest,
teacher, gold, policy and evaluation identities, with reviewer and timezone-
aware review timestamp. This local attestation is not authenticated.
Separate resource admission still applies. No activation is granted.

The shared Decision service accepts the same quality fields in
`decision_teacher_quality`, keyed by role. For Nomic, pass them in the
`teacher_quality` job recipe through `enqueue_nomic_contrastive` with the
approved manifest path. Shared workers recheck evidence on dispatch and
completed-result reuse. Synthetic fixtures remain separate. Direct CPU Decision trainers also require this evidence for non-fixture data.
Pass `--teacher-quality` to the typed or selected Decision CLI, or
`teacher_quality` to the Python training API. The Nomic native runner accepts
the same argument. Qwen reads the evidence from the pinned run manifest.
Gemma accepts `teacher_quality` in its Python entry point and shared job recipe.
All paths require the exact approved manifest. Reviewed training receipts and
exports carry a path-free `teacher_evidence_identity` with teacher, gold,
policy, evaluation and review pins. Completed-job reuse checks it against the
reviewed job. This identity records provenance and grants no authorization.
Synthetic results remain unqualified and cannot be promoted.

## Teacher queue selection

`POST /api/model-training/teacher/run` accepts
`{"action":"schedule_next","limit":8,"offset":0,"task":"decision"}`.
Task is optional and may be decision, embedding, or preprocessing. Limit is
1–16. Selection scans at most 128 queued records from the supplied offset;
use the returned next_offset to inspect later windows. Pending local scheduler
handles are skipped. The response includes queue IDs and selection signals,
never source text. An empty window does not imply the entire queue is empty.

Selection favors observed errors, corrections, disagreement, abstention,
explicit mismatches, low confidence and long contexts. It also balances
observed language and content hints and reserves an oldest slot for batches
larger than one. Hints are not labels. Teacher enablement, pinned identity,
consent checks and scheduler admission still apply. Selection does not
approve data or start training.

After a worker crash, inspect the previous worker and scheduler first. Explicit
recovery is available through
`{"action":"schedule_expired","confirm":true,"limit":8,"offset":0}` on the same
endpoint. Optional task filtering and limits match schedule_next. Recovery
scans at most 128 running claims, skips live leases and locally pending jobs,
and uses the normal scheduler and fenced claim path. Expiry alone cannot prove
the previous inference stopped. The returned next_offset refers to the current
running queue; restart at zero after queue changes. No labels are approved by
recovery.


Opt-in training tools live in `tools/model_training/`. They do not start training by themselves. Preprocessing SFT has exact Transformers QLoRA architecture adapters for Qwen3.5 ConditionalGeneration and Gemma4 E2B ConditionalGeneration; actual fitting still needs a compatible local trainable checkpoint and approved pair data. Gemma QAT candidate export is available through the offline, pinned-tool workflow in [GEMMA_QAT_TRAINING.md](GEMMA_QAT_TRAINING.md). Real export and hardware qualification remain unverified. Nomic has a sealed, resource-admitted shared job adapter and a model-specific local trainer callback; actual fitting still needs its exact pinned local snapshot, compatible training dependencies, and verified real triplets. The trainer rechecks the internal manifest seal, dataset hash and split validation, refuses synthetic fixtures and downloads, and does not activate outputs. Synthetic adapter tests prove lifecycle mechanics only; none qualify or activate a model. Existing embedding/reranker and Laya trainer commands remain legacy task-specific tools. The typed Decision runtime accepts only qualified compact CPU artifacts and no longer consults `laya.enabled`; optional `decision_ml.enabled = false` disables the route. Without an activated qualified artifact, it preserves the deterministic server baseline. Legacy Laya checkpoints produced by its trainer are not used for those requests.

## Independent teacher review

Set `training_capture.teacher.review.enabled` explicitly to true and supply
`model` and `revision` in that section to request a distinct local reviewer.
Optional `num_predict` and `lease_seconds` default to 1024 and 300.
The reviewer gets the captured input and schema without the primary proposal
or original output. Hub schedules it separately through background admission.
Verified primary proposals are queued for review when enabled. No model is
downloaded, and agreement never grants human approval or starts training.

Use `POST /api/model-training/teacher/run` with
`{"action":"schedule_review","queue_id":"<id>"}` to schedule or resume one
review, and `{"action":"review_status","queue_id":"<id>"}` for its receipt.
Disagreements and invalid responses remain for human review. Expired claims
can be retried; deleting the captured record also deletes its review records.
The receipt identifies both proposals by hash. Distinct model names do not
prove statistical independence or qualification.

For local human adjudication, use `python -m tools.model_training.adjudicate_teacher_review`
with the existing absolute `--database`, `--queue-id`, `--model`,
`--model-revision`, and `--primary-sha256` from the review status.
`--show-proposals` prints private content to the local terminal. After
inspection, use `--decision primary|secondary|reject`,
`--confirm-human-review`, `--expected-revision`, `--reviewer`, and
`--reason` to record the decision. Stale revisions and changed proposals
are rejected. An invalid independent review cannot approve a label.
The approved event retains the exact chosen proposal and review receipt.

Versioned `file-card:<analyzer-version>` proposals use the current file-card
generation schema. The teacher must return identical JSON in `ideal_output`
and `label`, with source quotes and exact offsets for every claim. Unknown
versions, missing evidence, invalid flow references and extra host-owned
fields are rejected. Source matching proves quotation provenance; a human
still checks whether the quoted source supports the claim.

## Export reviewed Nomic retrieval observations

`python -m tools.model_training.pipeline_nomic_export` accepts
`--approved-manifest`, `--output-dir` and an exact
`--base-model-revision`. It validates the pipeline seal, repository grouping,
human-selected labels and cross-split leakage, then writes immutable
`triplets.jsonl` and `run-manifest.json`. Use these with the shared Nomic
job adapter and its separate resource admission. Export never starts training.

The current capture contract groups all documents and queries by repository.
Triplets use only reviewed positive and negative IDs. The exporter does not
claim a negative is hard without a separate hardness judgment. Synthetic
acceptance requires `--synthetic-fixture`; the real trainer rejects those rows.
At least three independent repository groups are needed for the splits.

## Fine-tuning default and selection rule

New training runs default to LoRA; use QLoRA NF4 when the selected backend supports it and paired evaluation confirms comparable quality. Embeddings and rerankers use LoRA by default. Do not start a new full fine-tune merely to compare methods. Reuse independent paired evidence when available; choose full only when it already shows a material quality gain that justifies its extra training time and storage. If the quality gap is small, choose LoRA. For supported training tasks, keep existing full checkpoints and reports as comparison artifacts; do not overwrite them when creating LoRA runs. The direct embedding/reranker runners still accept explicit `--method full` for a documented quality exception.

An earlier task-specific Laya comparison and its full-checkpoint selection are recorded in the [training guide at the documentation baseline](https://github.com/Harfusha/local-ai-hub/blob/1ceafa4b9e991dcfaea1701de7b59d32db17139e/docs/MODEL_TRAINING.md#fine-tuning-default-and-selection-rule). That result describes its pinned model and dataset; it does not establish a quality advantage for a changed checkpoint, task or split. Preserve an existing proven full checkpoint for the evaluated task without repeating training merely to reconfirm it. The LoRA default applies to new tasks without an established full-quality advantage.

Every comparison uses the same base revision, train/evaluation split, and evaluation metric. Do not compare runs whose held-out groups or source hashes overlap the training set. Prefer independent evaluation over training-time metrics.

## Pipeline

1. `list-existing-card-candidates` returns IDs and metadata only. `export-existing-cards` reads eligible card text already stored in the Hub index for embedding/retrieval inputs, limited to authorized registered roots. It skips deterministic-generated cards when provenance identifies them. It makes no model calls and generates no new cards.
2. `split` creates deterministic group-held-out data. Projects stay intact; exact duplicate source rows stay on one side, and the embedding corpus removes duplicate card text before splitting. `validate` rejects group, ID, and source-hash leakage before loading model weights.
3. `run-matrix` evaluates each untrained preprocessing base model first, trains only source-grounded `preprocessing_sft` manifests with Transformers QLoRA, then runs a paired before/after benchmark on the exact same held-out rows. It rejects `decision_model` and Laya manifests. Qwen3.5 and Gemma4 E2B use their exact ConditionalGeneration classes in training and paired benchmark. Decision candidates use human-approved manifests and the standalone classical CPU trainer; qualification, shadow evaluation, distribution and operator activation remain separate gates.
4. Review `benchmark-before.json`, `training_run.json`, `benchmark-after.json`, and every output row before considering a candidate. The report marks manual source review as required.

## Compact Decision candidate training

`ModelPipelineStore.build_manifest(task_type=...)` includes only human-approved examples and keeps each `group_id` inside one deterministic train/dev/test split. `preprocessing_sft` JSONL rows additionally require exact source text/hash, teacher grounding or human review provenance, valid structured targets, and leakage-safe group/hash/near-duplicate splits. It also unions groups that share the same exact task input, allowed options, and contract version. Text-bearing `request`, `query`, `prompt`, `source`, `text`, and `candidate_texts` fields receive bounded character 4-gram Jaccard clustering at 0.80, preventing near-duplicate leakage across splits. Scans stop at 1,000,000 shingles or 250,000 comparisons and fail closed beyond those limits. The standalone CPU trainer checks the manifest hash, exact role/option contract, provenance and final human approval event before fitting. Example invocation:

```powershell
python -m tools.model_training.train_decision_classical `
  --manifest "$approvedManifest" `
  --role context_budget `
  --output "C:\AI\models\decision_ml\candidates\context-budget.candidate.json" `
  --report-output "$stateDir\model-training\context-budget.training-report.json" `
  --seed 17
```

Keep model bytes under `C:/AI/models/`; keep training and qualification reports under the authorized state directory. Both outputs are no-overwrite artifacts; the JSON model is size-limited for CPU runtime. The report includes development tuning and a one-time untouched test evaluation, says `training_only_not_qualified`, and cannot activate a model. Baseline-paired qualification, shadow evaluation, distribution and operator activation remain separate gates. Do not run this command on synthetic data as evidence of production quality.

Candidate package staging writes `candidate.json` under `C:/AI/models/decision_ml/candidates/`. Its package and qualification record stay under the Hub state directory. Active manifests keep artifact paths relative to the model store and qualification paths relative to Hub state. Legacy state-relative active artifact entries fail closed and need explicit re-staging and operator activation before runtime use.

Decision promotion also requires paired holdout cases labeled `ABSTAIN` and explicit `abstention_recall` minimum, `false_acceptance_rate` maximum and `ece_10` maximum thresholds in the qualification input. Confidence calibration is recomputed on accepted holdout predictions and must meet the configured ECE bound. Both rates are recomputed from cases. The candidate must meet the thresholds and must not regress against the baseline. Reports lacking this evidence remain ineligible for activation; retraining or relabeling the untouched test to satisfy the gate is not permitted.

Decision capture is also opt-in: set `training_capture.enabled=true`, `training_capture.mode="personal"`, and name the exact authorized repository in `training_capture.personal_roots`. The Hub stores only typed decision features, legal options, deterministic baseline, result and task/session/evidence provenance. It never stores the `training_content` object. When `training_capture.decision_text_enabled=true`, it can store sanitized `task_input` and `context_excerpt` text as `input.text`. The teacher receives this authorized text alongside typed features, and training verifies the same canonical input against the reviewed proposal. Older proposals that omitted captured text require a fresh review. Records start at `raw` with `quality.status=unreviewed`. A baseline or model prediction is not a training label. Human approval is required before a grouped manifest can include a row. Metadata-only mode and the shipped disabled default store no example content.

`training_teacher.validate_with_repair` provides a bounded response-repair boundary for local teacher integrations. It revalidates each response against the task schema and source offsets, stops after at most three repair calls, and rejects changes to example ID, task, input, raw output, or teacher identity. A verified proposal remains unapproved; `record_human_review` and the shared store's approved transition remain required. This helper does not start a teacher or create a Decision model.

## Recover unqueued local captures

Use `teacher-backfill --task embedding --limit 16` with the pipeline CLI
and its usual `--state-dir` to preview a bounded batch of unqueued captures.
The preview contains record IDs and a plan fingerprint, without sample text.
Repeat with the same task, limit and offset plus `--confirm-plan FINGERPRINT
--confirm-local-capture` to enqueue. Changed plans are rejected. This action
never starts a teacher or approves labels. Repeating after a partial failure
requires a fresh preview. The teacher scheduler handles admission separately.

Add `--strategy diverse` to both preview and confirmation to prefer groups
with fewer already queued examples. The default `oldest` preserves the
original ordering. Diversity is based on declared groups and queue counts,
not inferred labels or a guarantee of independent training splits. Use offset
zero after enqueueing because the eligible set has changed.

## Shared pipeline operator CLI

The local operator CLI can inspect and review records in the shared pipeline store. It requires an absolute installation state directory; it does not start a teacher or infer labels. `show` reveals one exact record, so use it only for an authorized local review. Approval requires a label from that record's `allowed_options` and a reason; rejected or approved records cannot be relabeled through this CLI. Manifest export includes only approved rows and writes an immutable content-addressed file under the state directory.

`package_decision_candidate.py` packages a previously qualified candidate and its qualification record for offline transfer:

```powershell
python -m tools.model_training.package_decision_candidate --candidate <candidate.json> --qualification <qualification.json> --output <candidate-package.json>
```

The command verifies the qualification, writes the package atomically without replacing an existing file, and reports its SHA-256. It does not publish or activate the candidate. Synthetic acceptance fixtures do not qualify a production artifact.

`train-decision` runs the classical CPU trainer synchronously from the store's human-approved manifest and writes its candidate and report under `model_training/jobs/<job-id>`. The trainer rejects exact duplicate typed features, cross-split near-duplicates after normalizing categorical case/whitespace and rounding numeric values to three significant digits, and conflicting labels for exact matches. Its shared job receipt starts as `queued`, then records `running` and `complete` or `failed`. Reruns verify deterministic existing outputs; recipe and manifest digest stay immutable for that job ID. Decision training remains a synchronous CLI, not a background scheduler. `complete` and `cancelled` are terminal.

`TrainingOrchestrator` dispatches a registered role-specific adapter through this same receipt lifecycle and calls its resource-admission hook before entering `running`. Decision exposes sealed `register_classical_decision_trainer`, `enqueue_classical_decision`, and admission-gated `run_classical_decision` helpers alongside the production `train-decision` command. Approved examples stay in the worker closure; durable checkpoints retain output paths, digests, and aggregate metrics. The Nomic adapter pins the sealed training manifest and a private local dataset locator in the job recipe, verifies dataset SHA-256 and row count at enqueue and before dispatch, requires non-empty disjoint train/validation/holdout splits and an exact base revision, and dispatches only after resource admission. Its local trainer rechecks the internal manifest seal, refuses synthetic rows and model downloads, and writes an inactive receipt with baseline/candidate validation and holdout metrics. A real fit still requires the exact local Nomic snapshot, compatible training dependencies, and verified real triplets. The dataset path is not copied into model artifacts. Preprocessing fine-tuning remains retired. Synthetic CPU acceptance runs cover durable capture, teacher validation, separate human approval, split manifest generation, classical training, and fail-closed activation; they prove pipeline mechanics only, not production quality or real labels.

`train_nomic_v2_moe.py --dry-run --dataset-jsonl <approved-triplets.jsonl>` requires non-empty train, validation, and holdout splits; validates actual string fields, source SHA-256 values and hard-negative types; and blocks cross-split exact or near-duplicate text before materializing shingles. Its sealed manifest records the raw input file SHA-256, row count, seed, recipe, export targets, and canonical manifest SHA-256. `--output-manifest` creates the destination atomically, reuses identical content, and refuses to replace a different manifest. Pass `--base-model-revision <40-character-commit-sha>` to bind exact source weights; omitted revision stays explicit as `null` and cannot support an exact training claim. The command validates data and recipe; `nomic_training_runner.make_local_nomic_trainer` is the fitting adapter used by the shared orchestrator. Actual fitting still requires the pinned trainable checkpoint, installed dependencies and an admitted job; the local Q5 GGUF is an inference artifact and is not used as a training base.

`portable_reference_embedding_smoke` is a runnable, pure-Python CPU adapter for pipeline mechanics only. Run `python -m tools.model_training.portable_reference --smoke` to train and evaluate a tiny synthetic triplet fixture. Output includes exact canonical manifest and recipe digests, train/dev/test counts, pairwise retrieval results, and canonical model-output SHA-256. `--write-manifest <path>` writes that exact fixture once; `--manifest <path>` validates and replays it. The adapter enforces group, source-hash, exact-text, and 4-gram near-duplicate split isolation. Its hashed-feature bilinear ranker uses 256 dimensions but is not Nomic, is not a preprocessing model, and is never runtime eligible. Tiny synthetic metrics prove executable training and receipt wiring only; they do not qualify any model or replace real Nomic training, which still needs its pinned model/data, or qualified preprocessing adapters.

Legacy retrieval inbox import is explicit and local. `import-legacy-retrieval --confirm-local-import` reads only `state_dir/retrieval_triplets.jsonl`, validates schema and privacy bounds, preserves the source, and records accepted triplets as `raw` examples with unreviewed quality. Existing train/val/test fields appear only in aggregate import output; they do not become trusted split assignments. Exact duplicates are reported and skipped. Import does not enqueue a teacher, approve labels, build a manifest, or train.

Local operator corrections can be submitted with
`feedback RECORD_ID --task decision --correction-json correction.json --reason "Review reason" --confirm-record-id RECORD_ID`
after the usual `--state-dir` option. The JSON object must be under the state
directory. The command records a separate unapproved example and queues it for
the selected teacher; repeating the same correction reuses the record and queue.
The original result and approval remain unchanged. The teacher receives the
correction as untrusted evidence. Human approval is still separate.

An authorized HTTP client can also submit a correction with
`POST /api/model-training/teacher/queue`. Supply `action: "feedback"`,
`record_id`, matching `confirm_record_id`, `task`, a `correction` object,
`reviewer` and `reason`. Personal training capture must be enabled.
The reviewer is a client-asserted identity, recorded with the `http-client:`
prefix. The endpoint queues an unapproved variant and never runs a teacher
or approves a label. Restricted modes block this mutation.

Teacher proposals use a durable SQLite queue keyed by captured record and task. `teacher-claim` obtains a fenced lease; after worker crash, another worker can reclaim it once lease expires. `teacher-submit` validates proposal schema and binds decision options, contract and request to captured data; verified proposals move only to `candidate`. Human approval still requires the separate `approve` command. Proposal JSON must stay under `state_dir`; the CLI does not invoke a model.

```powershell
python -m tools.model_training.pipeline_cli --state-dir $stateDir import-legacy-retrieval --confirm-local-import
python -m tools.model_training.pipeline_cli --state-dir $stateDir summary
python -m tools.model_training.pipeline_cli --state-dir $stateDir list --stage raw --limit 50
python -m tools.model_training.pipeline_cli --state-dir $stateDir show RECORD_ID
python -m tools.model_training.pipeline_cli --state-dir $stateDir approve RECORD_ID --label compact --reason "Reviewed against the task outcome"
python -m tools.model_training.pipeline_cli --state-dir $stateDir reject RECORD_ID --reason "Insufficient evidence"
python -m tools.model_training.pipeline_cli --state-dir $stateDir build-manifest --task-type context_budget
python -m tools.model_training.pipeline_cli --state-dir $stateDir train-decision --task-type context_budget --job-id context-budget-seed-17 --seed 17
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-enqueue RECORD_ID --task decision
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-list --status queued
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-claim QUEUE_ID --worker-id local-teacher
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-submit QUEUE_ID --worker-id local-teacher --expected-revision 2 --proposal-json model_training\proposals\response.json
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-show QUEUE_ID
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-requeue QUEUE_ID --expected-revision 3
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-pause QUEUE_ID --worker-id local-teacher --expected-revision 2
python -m tools.model_training.pipeline_cli --state-dir $stateDir teacher-cancel QUEUE_ID --expected-revision 3
python -m tools.model_training.pipeline_cli --state-dir $stateDir delete RECORD_ID --confirm-record-id RECORD_ID
python -m tools.model_training.pipeline_cli --state-dir $stateDir activate --role context_budget --artifact candidate.json --qualification qualification.json --contract-version laya-decision-v1 --expected-revision 0 --reason "Paired qualification passed" --confirm-role context_budget
python -m tools.model_training.pipeline_cli --state-dir $stateDir rollback --role context_budget --target-revision 1 --expected-revision 2 --reason "Restore prior qualified artifact" --confirm-role context_budget
```

Activation rechecks the paired qualification report, artifact digest and role contract in the artifact registry, and requires exact operator role confirmation plus the current manifest revision. Rollback names an earlier retained revision and also creates a new revision. Both commands mutate local active artifact state; run them only with a passing report and after reviewing the target files. The CLI is a local operator control, not an authenticated remote API. Do not copy private records or manifests outside the authorized state scope. Training still requires the separate classical trainer command and its held-out evaluation; manifest creation alone is not model qualification.

## Personal retrieval review queue

Automatic capture stays off by default. Metadata-only mode collects counts, never example content. Explicit personal mode requires the exact canonical owned repository AND narrower code directories. At Hub startup, configured roots are intersected with a complete read-only project-registry snapshot; an incomplete snapshot closes personal capture. Do not select employer, third-party, imported data or media, secrets or generated content; a work notebook remains metadata-only unless its independently authorized personal directories are selected. Recognized sensitive or long/pasted queries and excerpts are discarded, not redacted into mislabeled training targets. Detection is not an exhaustive secret/third-party classifier; the selected source scope and human review still matter.

Normal RAG can stage one bounded, unlabeled normalized query with source-bound, rank-spread indexed excerpts. It requires the complete original finite, unique, ordered document-level teacher rank and independently verifies each retained current allowed code source and exact indexed chunk, without re-hashing files on the request path. Excluded, changed, uploaded or unsafe excerpts are omitted, not negative examples; at least two distinct verified excerpts are required. The stored partial/complete scope records original ranked, source-verified, reviewable and retained counts, not omitted identities or scores. Actual source verification happens at explicit review/export. The background queue stores pending examples separately in the existing local Agent State SQLite, deduplicated across restarts. Session status exposes queued/persisted/duplicate/dropped, complete-rank, whole-attempt skip and individual omission counts (not verified training samples). No new data enters the legacy `retrieval_triplets.jsonl`. Teacher ranks/scores are distinct internal observations and hidden while reviewing; the API does not silently assign relevance labels. Ordinary top-k results and existing inference routes are unchanged. Laya and DPO content remain metadata-only pending their own proven task/evidence source binding.

Use the existing installation's config with this local operator workflow (substitute an exact approved repository and candidate ID):

```powershell
python -m tools.model_training.review_retrieval_candidates --root "C:\personal\MyRepo" list
python -m tools.model_training.review_retrieval_candidates --root "C:\personal\MyRepo" show CANDIDATE_ID
python -m tools.model_training.review_retrieval_candidates --root "C:\personal\MyRepo" label CANDIDATE_ID --judgments judgments.json
python -m tools.model_training.review_retrieval_candidates --root "C:\personal\MyRepo" export-train
```

The `judgments.json` object maps every shown document ID to `relevant`, `nonrelevant`, or `unknown`. A reviewer can correct the query with `--query-override`, leave uncertain excerpts unknown, or `reject`/`delete` a candidate. Run `show` again to review existing labels. Deletion or changed labels revoke related managed export files; copies already moved outside state cannot be recalled. `--config` selects an existing installation when required. An explicit local operator review can continue after automatic capture is disabled while retained personal scope remains configured. This is a local attestation, not authentication or a second model-generated label.

Only human-reviewed documents with an actual relevant and an actual nonrelevant judgment produce a frozen train-only JSONL and manifest under `state_dir/experiments/model-training/data`. The indexed SHA-1 is verified against the actual source bytes and a SHA-256 is recorded for the train schema; every excerpt must be present in current source. Non-Git `export-train` remains checkout-local and train-only. Grouped Nomic retrieval splits require an enrolled `.local-ai-hub/project.json` UUID matching the checkout's `local-ai-hub.project-id`; the split group is a domain-separated opaque SHA-256 of that identity. Clones of one project share a group. Legacy `retrieval-reviewed-train-v1` path groups are rejected by the grouped split adapter; re-review/re-export is required before claiming independent groups. Stale source, duplicate and conflicting labels are excluded or rejected; unknown candidates never become negatives. Both embedding and reranker loaders retain independent label/source/project leakage checks; they still require independent validation and final holdout for evaluation. Supply the reviewed file explicitly as reranker `--dataset` or embeddings `--train-triplets`; no training runs automatically. The workstation-specific old `mine_polyglot_corpus` implicit filesystem miner is retired. Normal support archives scrub the candidate tables from a disposable DB snapshot, omit managed training datasets/legacy raw inboxes and show only authorized-root counts; existing operational diagnostics may still contain unrelated request data as previously documented. Nothing is transferred between machines by this workflow.

**Code label identity:** New verified personal-code exports (both JSONL rows and manifest) specify `document_identity_mode=exact_code.v1`. Exact excerpt bytes distinguish indentation, internal whitespace, case and Unicode that may alter source semantics, while identical excerpts with opposite human labels still conflict and repeated same-family pairs deduplicate. Legacy datasets without the field keep their normalized document-label contract; an unsupported mode or a contradictory overlapping legacy judgment refuses training input. Both trainer readers and reranker candidate grouping preserve the exact code distinctions, but the conservative normalized document/project/source/query leakage checks remain unchanged. Previously frozen exports are not rewritten; explicitly choose the current reviewed export, not duplicate snapshots. This fixes a false conflict in label handling, not a model's ability to distinguish the code; independent evaluation remains required.

**Installed desktop:** open **Training data** (find the view if needed), select an authorized personal project, and refresh its list. Durable pending/reviewed/rejected/export counts and candidate-list metadata are available without opening any excerpt. An explicit Open performs source verification and opens the blind local review. The next desktop source additionally displays a neutral partial-sample count and the total/per-project durable pending counts in the authorized project selector before selecting a project. Counts use one read-only metadata snapshot on project-list load/reload, not per RAG query; unavailable storage is not shown as zero. The current installed desktop remains compatible without these badges. CLI `show` includes the neutral counts. Do not equate volatile session capture counters with durable pending counts.

**Actual AdamPC qualification:** live 1f72ab29 captured the first authorized personal-code pending observation from one normal RAG request: exact normalized query matched, native CUDA BGE reranked top2 without degradation, complete original teacher rank16, five independently verified and retained excerpts (partial sample), pending1/reviewed0/exports0. Both previously proven stale source-read markers retired by normal maintenance. Only the aggregate scope and retained rank-count invariants were checked without reading the raw query, excerpts, paths or scores. This is a captured observation, not a verified training label or a quality improvement; next is explicit human review and independent evaluation preparation. See the [actual receipt in development status](DEVELOPMENT_STATUS.md). NTB remains metadata-only; no automatic Laya/DPO capture, export, or fine-tuning.

## Dataset provenance

Existing-card candidates are listed without returning any content. Embedding-corpus export uses current already-indexed card text, skips deterministic placeholder cards, confines output to `state_dir`, and does not export raw source text, generate cards, or call a model.

Historical Laya training candidates and exports retain their provenance and review rules. Current compact Decision inference does not append new candidate rows; no verified feedback-to-label capture path is connected. Existing Laya review/export interfaces do not yet promote examples into the shared model pipeline.

The generic decision-model manifest uses the Transformers LoRA pipeline and is separate from the compact CPU Decision artifact contract. Supply its real base model, task-specific JSONL, output schema, LoRA target modules, and task-specific scoring facts. No decision behavior or routing is inferred by this scaffold. The compact CPU trainer and its approved grouped dataset remain separate work; do not activate a checkpoint from this generic scaffold.

Training rows use one system/user/assistant conversation and provenance. Evaluation rows omit the assistant answer and provide `expected`, `required_facts`, or `forbidden_claims` for scoring. `group_id` must identify the project, repository, conversation, or other leakage boundary:

```json
{"id":"train-1","group_id":"project-a","messages":[{"role":"system","content":"Return JSON."},{"role":"user","content":"Input..."},{"role":"assistant","content":"{\"label\":\"yes\"}"}],"provenance":{"dataset":"decision-v1","source_sha256":"<64 hex characters>"}}
{"id":"eval-1","group_id":"project-b","messages":[{"role":"system","content":"Return JSON."},{"role":"user","content":"Held-out input..."}],"provenance":{"dataset":"decision-v1","source_sha256":"<64 hex characters>"},"expected":{"label":"yes"},"required_facts":[{"field":"label","value":"yes"}],"forbidden_claims":["unsupported claim"]}
```

## Isolated Environment

Create a separate Python environment. Install a CUDA-enabled PyTorch wheel for the host, then the training dependencies:

```powershell
python -m venv .venv-model-training
& .\.venv-model-training\Scripts\python.exe -m pip install --upgrade pip
# Install the CUDA-enabled PyTorch wheel selected for this host.
& .\.venv-model-training\Scripts\python.exe -m pip install -r tools/model_training/requirements.txt
```

The generic causal decision-model path uses 4-bit QLoRA NF4 and CUDA. The direct embedding/reranker comparison runners use BF16 LoRA and default to LoRA; QLoRA support there is not implemented. Inference uses native NVFP4 model artifacts where the selected backend provides them. Install `tools/model_training/requirements-qlora.txt` in the same environment. Missing 4-bit support fails explicitly. Laya's native trainer supports the LoRA adapter path but not quantized training in the installed API.

## Retired preprocessing fine-tuning

The former `preprocess_card` run and matrix type, teacher/synthetic card-training generators, and `card-training` dataset format have been removed. Existing preprocessing indexes and historical evaluation evidence remain independent of model training. The embedding corpus below remains available for retrieval use. Set `$stateDir` to the configured Hub `server.state_dir` before using its commands.

## Existing Cards for Embeddings

Export the Hub's existing file, module, and project cards as a card-text corpus:

```powershell
& .\.venv-model-training\Scripts\python.exe -m tools.model_training.cli export-existing-cards `
  --state-dir $stateDir `
  --all-indexed `
  --output experiments/model-training/data/preprocess-existing-embedding-corpus.jsonl `
  --format embedding-corpus `
  --benchmark-cases tests/fixtures/search_benchmark_cases.json `
  --benchmark-root .

& .\.venv-model-training\Scripts\python.exe -m tools.model_training.cli split `
  --format embedding-corpus `
  --input "$stateDir\experiments\model-training\data\preprocess-existing-embedding-corpus.jsonl" `
  --train "$stateDir\experiments\model-training\data\preprocess-embedding-train.jsonl" `
  --evaluation "$stateDir\experiments\model-training\data\preprocess-embedding-eval.jsonl"
```

The exporter reads only cards already present in the preprocessing index. It does
not generate cards, run a model, or mutate the index. It writes a sibling
`.manifest.json` with the corpus hash and counts. To bind existing manually judged
retrieval cases to the exported cards, pass `--benchmark-cases` and
`--benchmark-root`; this records source hash and path coverage and writes a
filtered case file beside the corpus. `tools/benchmark_embedding_hybrid.py --mode live`
can consume verified evaluation suites later (`tools/benchmark_rag_reranker.py` was retired with the reranker). Excluded cases and absent targets stay listed in the
manifest. It does not create embedding fine-tuning labels or run a benchmark.

```powershell
& .\.venv-model-training\Scripts\python.exe -m tools.model_training.data_manifest `
  --state-dir $stateDir --format embedding-corpus `
  --source "$stateDir\experiments\model-training\data\preprocess-existing-embedding-corpus.jsonl" `
  --train "$stateDir\experiments\model-training\data\preprocess-embedding-train.jsonl" `
  --evaluation "$stateDir\experiments\model-training\data\preprocess-embedding-eval.jsonl" `
  --output "$stateDir\experiments\model-training\data\preprocess-embedding.dataset-manifest.json"
```

The corpus contains existing card text and provenance only. The embedding split removes exact duplicate card text first, then holds out whole projects. It does not invent query/relevance labels, so it is not a supervised retrieval benchmark or a complete contrastive fine-tuning set by itself.

### Local export snapshot (2026-11-10)

The recorded export snapshot described in this section contained 19 registered projects; this is historical local evidence, not a current installation inventory. Exporting only already-indexed, non-deterministic file cards with matching stored source produced 742 rows; 19,863 deterministic placeholder cards were skipped and no source pairs were missing. Dataset SHA-256: `2d1f5c959f80fa126f546ae084376f33f6d553f94e006a1e3fb72bb32bc4d447`. The project-held-out split has 334 train rows across 10 groups and 408 evaluation rows across 5 groups, with zero ID, group, or source-hash overlap. The requested 20% evaluation fraction became 54.99% because project groups are uneven. The split manifest reports `evaluation_status="dataset_only"`; the existing cards are teacher outputs, not independent quality labels.

A retired historical three-model matrix was formerly stored at `server.state_dir/experiments/model-training/preprocess-card-matrix.json`; its data manifest is `server.state_dir/experiments/model-training/data/preprocess-existing-cards.dataset-manifest.json`. It targeted Qwen2.5-Coder 0.5B, 1.5B, and 3B with the prepared group-safe files. Validation at that historical checkpoint checked manifest shape and split leakage only. That matrix is no longer an executable preprocessing training input; retain its recorded evidence only.

The associated historical existing-card embedding export contained 20,774 rows from those 19 projects: 20,602 file cards, 153 module cards, and 19 project cards. Dataset SHA-256: `39a98be3380d7af856fb307abc32b39f647f23790cd460d3c3b0668676f6c104`. Existing fixture `agent-search-manual-2026-11-05-v2` has 22 positive manually judged retrieval cases; 18 fully resolve to cards from this repository and are written to `preprocess-existing-embedding-corpus-retrieval-cases.json`. The benchmark tool accepts the prepared subset with `--cases`; source anchors validate before any run. Two expected paths have no card: `docs/INSTALL_PROMPT.md` is absent from the index; `src/local_ai_hub/preprocess.py` is indexed as source but has no card for this repository root (same-path cards belong to other roots). The manifest records fixture hash, subset hash, and excluded cases. These are retrieval evaluation inputs only; the corpus still has no supervised embedding fine-tuning labels. The historical exports and manifests were stored under `server.state_dir/experiments/model-training/data/`; export makes no model calls and starts no preprocessing.

Laya training examples may be recorded from actual outcomes of active typed advisory/runtime decisions when capture is enabled. Ordinary context retrieval does not run Laya in the background. Candidate content stays scoped and out of general telemetry, with labels and export governed by the existing evidence/provenance checks.

## Archived Laya Decision training

Laya neural Decision fine-tuning is retired. Supported run and matrix loaders reject legacy `decision_model` manifests and the `laya` backend. Use the classical CPU Decision trainer documented above. Historical manifests remain under `tools/model_training/archive/legacy_neural_decision/`.

Laya is a typed-decision classifier, not a causal language model. Its backend calls the pinned `laya==0.4.30` training API, including Laya's calibration, and writes a native checkpoint that `laya.load()` can open. It defaults to a PEFT LoRA adapter merged into that native checkpoint; set the manifest's `lora` field to `null` only when existing independent paired evaluation shows a material full fine-tuning quality gain. It does not use the generic LoRA trainer. The dedicated training environment pins `laya==0.4.30` in `tools/model_training/requirements-laya.txt`; Hub inference uses the separate `laya-runtime` extra, pinned to `laya==0.4.31`. These pins do not prove either package is installed. The example pins `convaiinnovations/laya-multilingual` to revision `1720e3e3357cfe1e281542e223f8273b0890ca34`.

Laya capture requires authorized task/session and verified evidence provenance; candidate state remains minimal. One local operator may confirm a human label under the versioned rubric; no second annotator, adjudication, SSH reviewer key, or per-example consent receipt is required. A local model review, when available, is stored separately and never counts as a human label. Train export writes only rows with a verified human label into configured `state_dir` and includes stable `id`, opaque `group_id`, `source_sha256`, and local scope provenance. The Laya splitter keeps groups, shared hashes, and exact state/question duplicates on one side. It refuses overlap before loading a checkpoint.

Create a manifest for a verified Laya train export using the same snapshot ID. The manifest labels the dataset train-only and evaluation status unassessed; it does not replace the source database's label verification.

```powershell
& .\.venv-model-training\Scripts\python.exe -m tools.model_training.data_manifest `
  --state-dir $stateDir --format laya --snapshot-id $snapshotId `
  --train "$stateDir\experiments\model-training\data\laya-$snapshotId.train.jsonl" `
  --output "$stateDir\experiments\model-training\data\laya-$snapshotId.dataset-manifest.json"
```

```powershell
& .\.venv-model-training\Scripts\python.exe -m pip install -r tools/model_training/requirements-laya.txt

& .\.venv-model-training\Scripts\python.exe -m tools.model_training.cli split `
  --format laya `
  --input state/experiments/model-training/data/laya-reviewed.jsonl `
  --train state/experiments/model-training/data/laya-train.jsonl `
  --evaluation state/experiments/model-training/data/laya-eval.jsonl `
  --evaluation-fraction 0.2 --seed 20261110

& .\.venv-model-training\Scripts\python.exe -m tools.model_training.cli run-matrix `
  --manifest tools/model_training/archive/legacy_neural_decision/laya-decision-matrix.example.json
```

The archived invocation above is not supported. The original Laya training path required CUDA and produced a neural Decision checkpoint; Hub training and benchmark entry points now reject it. The archival manifests preserve experiment metadata, not approved training data or qualification evidence.

## GPU Behavior

- CUDA is required by default. A CUDA request never falls back silently to CPU; set `training.device` to `cpu` only when CPU training is intentional.
- CUDA precision selects BF16 when supported, otherwise FP16. Built-in SDPA and fused AdamW are used when available and recorded in the run receipt.
- Gradient checkpointing and configurable micro-batches/accumulation limit VRAM use. `training.quantization` must be `4bit` NF4 for QLoRA. Preprocessing QLoRA is separate from classical Decision training.
- The Transformers QLoRA runner selects model class from the local checkpoint's `config.architectures`. Qwen3.5 uses `Qwen3_5ForConditionalGeneration`; other architectures keep the causal-LM auto class. This class selection is CPU-testable and does not prove that the local Transformers/PEFT/bitsandbytes versions can train that checkpoint. No Qwen3.5 training or GPU allocation is part of the CPU smoke.
- Models run sequentially to avoid competing for the same GPU. The scaffold does not manage or terminate other GPU processes.

## Hugging Face Distribution

Keep first candidates private under the user's account. Supported generic models publish an adapter plus a model card and redacted provenance. Neural Decision and Laya Decision artifacts are retired and rejected by the publisher. Never upload source repositories, generated project cards, or private datasets. Before public release, check the base model's license, rights to the fine-tuning data, and evaluation results. The Hugging Face Hub supports private model repositories, and model cards carry base-model, task, license, and training details. [Repository visibility](https://huggingface.co/docs/hub/repositories-settings), [model cards](https://huggingface.co/docs/hub/model-cards).

`publish_hf.py`, the `publish` CLI command and matrix auto-publish default to private. Public visibility requires explicit `--public` plus matching `visibility: "public"` approval. A real upload additionally requires `qualification.json` with `evidence_class: "operator-reviewed-local"`; synthetic or unreviewed evidence can run local dry-run only. Publishing also requires paired evaluation with `recommendation: "shadow_candidate"`, `activation: "not_performed"`, and exact candidate artifact, training receipt, base model and revision bindings. The qualification input binds them with `candidate_artifact_dir` and `training_run` paths; its candidate report artifact digest must match a weight file or canonical artifact-bundle digest. An unbound or identity-mismatched qualification report cannot publish. Its `qualification_id` is the canonical manifest digest. `publish_approval.json` must bind that ID and exact `qualification_sha256`, `training_run_sha256`, destination `repo_id`, visibility, local `base_model` and `base_revision`, public `owner/repository` base ID, explicit SPDX `license`, and an `artifact_sha256` mapping that exactly matches allowlisted weight and model-config files. Matrix approval uses the exact derived destination ID for each run. Changing the destination, qualification, training receipt or allowlisted artifacts invalidates approval.

Upload uses a temporary allowlisted export. It omits raw training receipts, runtime objects, private paths, datasets and benchmark reports. `training_run.public.json` contains bounded scalar metadata, approved model identity, qualification ID, license and hashes; model-card metrics include numeric summary fields only. Model-card license text matches the approved SPDX value. `--dry-run` validates the export without token lookup or Hub calls. Publisher tests use stubs and do not publish.

Validate an already qualified run from the project root with `python -m tools.model_training.cli publish --run-dir <run-dir> --repo-id <owner/repository> --dry-run`. This checks the approval bindings and export allowlist locally; it does not train, activate or upload a model.
