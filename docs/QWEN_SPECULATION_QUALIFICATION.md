# Paired Qwen speculative measurement

`tools.model_training.qualify_qwen_speculation.run_paired_speculation` compares
the same prompts against the same target with and without the draft. The caller
supplies the managed native owner's admission and execution callbacks. The
helper never launches a server or reserves a GPU.

The identity contains SHA-256 values for the target, draft, runtime, hardware
profile and decoding settings. The execution callback receives only the case ID, language and messages.
It returns the observed identity, SHA-256 of canonical JSON messages, native
non-streaming completion response and measured `elapsed_ms`. Optional `ttft_ms`,
`peak_ram_bytes` and `peak_vram_bytes` remain unknown when unavailable. The
target-only identity has a null draft hash. The draft run must report native
`draft_n` and `draft_n_accepted` counters.

Use the same decoding settings and held-out judgments for both modes. The
report includes schema and grounded-answer scores, latency percentiles,
throughput and draft acceptance, with language breakdowns. It remains
unqualified and cannot activate a model. Review the runtime owner's actual
launch, admission and resource receipts before using results for qualification.
The trained target also needs comparison with the current production baseline.

The owned reviewed runner requires `owner.prepare_phase(identity, mode, phase,
case_id)` to confirm cold or warm state before each request. The runtime owner
controls preparation under its admission rules. Reports bind the preparation
sequence and latency/throughput summaries by phase. Production qualification
requires Czech and English coverage in both phases. Missing TTFT remains unknown
for non-streaming requests.
