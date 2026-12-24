# Embedding retraining: independent source qrels (v2)

The runtime triplet inbox is collected from a model's own ranking and must not
be used as independent evaluation labels. The previous row-random split could
place the same query or document in train and evaluation; it also treated each
triplet's positive record as a separate document ID even if identical content
already appeared elsewhere. Preserve these rows as distillation candidates, not
authoritative labels. Preprocessing fine-tuning remains retired.

## Explicit training inputs

`run_embeddings_train.py` accepts a local 384-dimensional model, a distinct
curated train JSONL and two independent qrels JSON datasets. It validates the
three partitions before allocating CUDA or creating an output directory.

- Train rows: `triplet_id`, `split: "train"`, `query`, `positive`, `negative`,
  stable project `group_id` and `negative_group_id`, paraphrase `query_group_id`,
  `positive_source_sha256`, `negative_source_sha256`, `label_source` and
  `label_reference`. Accept source-anchored, human-reviewed or public qrels
  labels. A judged hard negative must actually be nonrelevant for the query;
  unreviewed top/bottom model ranking is not sufficient. Conflicting labels,
  identical normalized content and duplicate triplet IDs are rejected.
- Validation/final holdout each use `embedding_retrieval_dataset.v1` document
  qrels with explicit `dataset_role` (`validation`/`holdout`), matching `held_out`,
  provenance `label_source` and `label_reference`. Each document has a unique
  `document_id`, `text`, `language`, project `group_id`, source `source_sha256`.
  Each query has a unique `case_id`, `text`, `language`, `group_id`,
  `query_group_id`, all `relevant_document_ids`, and optional explicit
  `candidate_document_ids` (otherwise the full corpus). Each query has at
  least three candidates and at least one labelled distractor. Duplicate
  document text must be deduplicated and all relevance labels merged first.
- Project groups, query groups, normalized query text, source hashes and
  normalized document hashes must be pairwise disjoint across the three
  partitions. Supplied label provenance is attested, not automatically
  authenticated by the schema; independently check the source evidence.

The deployed BGE-small code contract is unprefixed query/document input,
CLS pooling, normalized 384-dimensional cosine vectors and at most 512 tokens
(the configured upper bound is clamped by the actual model position limit).
The training objective therefore uses the full 384 vector with explicitly
judged negatives, not unconsumed truncations or implicit in-batch false
negatives. BAAI's optional retrieval instruction is a separate candidate
experiment, not silently injected into this contract or an existing index.

The runner selects a checkpoint on validation, saves/reloads the **merged**
candidate and reports actual ranked qrels (Hit@1/3, Recall@5/10, MRR, nDCG@10),
including per language and paired cases. Final holdout never selects an epoch;
results are research evidence, not an instruction to replace a live model.

Example invocation (only after the user authorizes training and the resource
slot is available):

```powershell
python -m tools.model_training.run_embeddings_train `
  --base-model <existing-local-base-snapshot> `
  --train-triplets <curated-train.jsonl> --validation <validation.json> `
  --holdout <independent-holdout.json> --output-dir <new-research-run-directory>
```

A machine-verifiable structural corpus (definition/import/constant/direct-call/
raise/test facts) is useful clean supervision. It is not a human semantic
retrieval benchmark; exact symbol/path clues may strongly favor lexical search.
Use an independent harder semantic test and report its results separately,
including any regression, before considering a changed embedding space/index.
