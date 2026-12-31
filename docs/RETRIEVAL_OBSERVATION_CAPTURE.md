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
