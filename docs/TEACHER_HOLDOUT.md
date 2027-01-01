# Teacher holdout evaluation

Retained `legacy-retrieval-triplet-v2` records can be prepared for teacher
review using content-hash candidate IDs in deterministic order. The original
positive/negative assignment is not supplied as gold. The source file digest
and schema version are required. This conversion does not enqueue records or
approve labels. Legacy records lack the repository-bound provenance required
by the Nomic production exporter and remain ineligible for that export.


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

Group evaluation reports distinct declared groups, groups with every record
correct, negative groups, fully assessed negative groups, and groups with any
false acceptance. Pending or unverified records prevent an all-correct group.
Negative groups with missing assessments must not be counted as successful
negative trials. Declared groups still require independent sampling.

Reports include accuracy over all cases, answer coverage, accuracy on answered
cases, per-language counts, confidence bins, expected calibration error (ECE) for
verified proposals, and embedding positive-label counts. ECE uses only verified
proposals with confidence values; its sample count is returned separately.
Pending queue items do not count as predictions. Queue abstentions remain visible
in counts. A verified decision abstention can match an independently reviewed
abstention. ECE is a diagnostic and does not qualify or activate models. Reports
contain no raw prompts or labels.

Teacher routes may be pinned per task. If `by_task` exists, each queued task must
have an exact route; missing or malformed routes fail before scheduler enqueue.
When `by_task` is absent, the legacy global `model` and `revision` remain active.
For runtime teacher and independent review, `revision` must be the installed
artifact SHA-256 (64 hexadecimal digits, optionally prefixed with `sha256:`).
The runtime identity is checked before and after each generation. Missing or
changed identity rejects the response. A mutable tag or arbitrary version name
cannot establish the model identity.

```toml
[training_capture.teacher]
enabled = false
num_predict = 1024

[training_capture.teacher.by_task.decision]
model = "PINNED-LOCAL-MODEL-ID"
revision = "sha256:<64-hex-digits>"

[training_capture.teacher.by_task.embedding]
model = "PINNED-LOCAL-MODEL-ID"
revision = "sha256:<64-hex-digits>"

[training_capture.teacher.by_task.preprocessing]
model = "PINNED-LOCAL-MODEL-ID"
revision = "sha256:<64-hex-digits>"
```

Set `enabled = true` only after a pinned global route or at least one pinned
per-task route is configured. A configured route does not start inference by
itself. The worker still requires resource admission. Metadata capture records
aggregate observations without personal content. Personal content capture
requires the explicit personal mode and configured roots. A teacher route does
not grant consent to capture personal data.
