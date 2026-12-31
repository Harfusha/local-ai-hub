# Teacher holdout evaluation

The local evaluator reads stored proposals without invoking a model:

```text
python -m tools.model_training.evaluate_teacher_holdout --database ABS_DB --manifest ABS_MANIFEST --gold ABS_GOLD --teacher-model MODEL --teacher-revision REV --confirm-local-evaluation
```

Use the sealed pipeline manifest for the intended task. Its test split must
remain independent of training and tuning. The evaluator checks the manifest
checksum, group separation, current input identity and exact teacher revision.
The gold file is a JSON array covering every test record. Each entry contains
`record_id`, `group_id`, `input_sha256` (canonical JSON SHA-256 of the captured
input), `label`, `reviewer`, timezone-aware `reviewed_at`, and
`independent_of_teacher:true`. Optional `language` is cs, en, other or unknown.
The reviewer must establish gold independently of the teacher proposal.
The tool records this attestation and cannot authenticate the reviewer.

Reports include accuracy over all cases, answer coverage, accuracy on answered
cases, per-language counts, confidence bins and embedding positive-label counts.
Pending and rejected teacher proposals cannot earn credit. A verified decision
abstention is counted as an abstention and can match an independently reviewed
abstention. Confidence bins describe observed reliability and do not establish
calibration. Reports contain no raw prompts or labels and never activate models.
