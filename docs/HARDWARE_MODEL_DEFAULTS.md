# Local model defaults by hardware

Updated 2026-12-24. This document states the desired hardware profile policy and current measured reference; the [development status](DEVELOPMENT_STATUS.md) tracks work in progress. Operator choices override automatic defaults. CPU-only / integrated defaults are auxiliary + deterministic, not autonomous coding. Underloaded devices may run additional explicitly configured models, but unavailable capabilities must not be advertised.

## Foreground model selection

Use compatible Basalt first when a pack, local engine, owned process and scheduler placement are actually qualified. Basalt's native GPU requirements are NVIDIA Blackwell (x64 SM 12.0 with R580+ and compatible CUDA 13 runtime; ARM SM 12.1 requires its own platform proof). Never select it for RTX 40, AMD, Intel, Apple, CPU, or an unknown device. Use the best applicable native CUDA/ROCm/Metal/SYCL/CPU route otherwise; do not silently substitute Vulkan on a known unreliable route. The table is a **target matrix**, not a claim that the listed model has already been measured or enabled on every device.

| Profile | GPU / memory class | Foreground target (native alternative) | Basalt compatible candidate |
| --- | --- | --- | --- |
| CPU | No dedicated GPU | No general LLM or OpenCode by default; deterministic + auxiliary | None |
| Integrated | Shared memory, e.g. Intel iGPU/NPU | No general LLM or OpenCode by default; deterministic + auxiliary | None |
| Low | <6 GiB dedicated VRAM | <4 GiB deterministic/aux by default; at 4–5 GiB small Qwen2B Q4 or 4B Q4 only with actual bounded fit. No complex work or OpenCode. | None |
| Balanced | 6–<10 GiB dedicated | Qwen3.5 4B Q4, 9B Q4 at sufficient memory; only bounded task capabilities | Qwen4 STQ2 at 6 GiB, STQ2.5 at 8 GiB; theoretical, host memory/native plan required |
| Medium | 10–<15 GiB | Native MiniCPM5 15B-A2.5B IQ3 at <12 GiB; Q4 when capacity permits; Gemma4 12B or Qwen9 Q4 for specific qualified roles | STQ2.5 at 10 GiB, STQ2.75 at 12 GiB; theoretical |
| High | 15–<20 GiB | MiniCPM5 Q4 economical Fast; Qwen3.8 27B IQ3 strongest measured reference, role-appropriate vision model separately | 16 GiB Qwen4 STQ3 measured 302.85 tok/s, 20/27 at 32k context, 2 GiB reserved. AdamPC live general/fast/heavy/OpenCode use STQ3; native Qwen27 Max retained until Basalt improves quality at ≥50 tok/s. |
| Max | ≥20 GiB | Higher-quality Qwen27 Q4 or successor only if actual memory/quality justify it | 20–<24 GiB STQ3; ≥24 GiB STQ4 candidate; actual planner and testing required |

Apple unified memory uses its own Metal profile capacity mapping (16/24/32/64 GiB class); no Basalt. AMD/Intel require a proven native backend; no cross-device throughput promises. Context is per physical resident/preset with actual current RAM/VRAM admission and KV cache, not a single UI number. Preserve Windows and concurrent application headroom.

Quality selection targets on the reference High machine: maximize task success at ≥50 tok/s for Max; maximize quality/latency at ≥100 tok/s for Fast/Smart. Include total preparation→execution latency, measured reasoning tokens, cold load, and physical memory. Short easy operations may omit preparation; no blind critic. Avoid switching when the resident model satisfies the role and speed. A size/quantization label is not a quality result.

Generated instructions, skills and MCP descriptions follow the same allowed action list for bounded work. CPU through Medium (and High/Max with new work disabled or no configured text route) retain existing work-order status, wait, get and cancellation, but do not instruct an agent to start or continue a work order.

## Auxiliary selection (all profiles)

On ROCm hosts, a recognized Radeon APU (e.g. 780M) alone defaults to Integrated with at least 16 GiB system RAM, otherwise CPU. Its reported memory aperture is not dedicated VRAM. With an APU and an RX card, only the RX card's dedicated VRAM determines the automatic foreground tier. Detection does not qualify a model or backend by itself.

| Role | Desired default | Device preference |
| --- | --- | --- |
| Preprocessing | Stock Qwen3.5 4B Q4 direct compact grounded cards is the GPU reference. CPU/iGPU need a separate efficient winner; Gemma4 E2B is provisional CPU winner: 36.09 tok/s, equal grounded score to Qwen4B CPU and much lower RSS; H-Tiny raw faster but less accurate, Ministral3/LFM2.6B worse; concise H-Tiny 52.8 s but only 25/35 grounded, so E2B is selected CPU/iGPU candidate; source rollout 47ef715c published; actual iGPU and installed profile proof pending; dedicated GPU may select a higher-quality fast model (MiniCPM5 MoE / larger Qwen or Gemma candidate). No Qwen cascade or training. | Use the best measured eligible accelerator per hardware; dedicated GPU when it improves end-to-end quality/latency, iGPU for independent background work, CPU fallback. |
| Embeddings | Existing trained identity retained until new independently grouped comparisons; base showed marginally higher quality in the current small benchmark. | Qualified NPU → compatible iGPU → other device/CPU. |
| Reranker | Stock BAAI BGE v2 M3 is the replacement winner in current paired code retrieval; GTE multilingual 306M, mMiniLM 118M, Jina multilingual 278M pending. | Qualified NPU → compatible iGPU → other device/CPU. |
| Laya | Existing trained typed model, use only meaningful current-evidence advisory decisions. No generic generation or pseudo-label training. | Compatible iGPU → CPU, with actual device identity. |
| Vision, speech, assets | Separate role/model selection where needed. Actual task support and output quality, not generic model marketing. | Device and model specific; unavailable features stay absent from generated integration surfaces. |

Embedding/reranking/fine-tuning evaluation must use source-anchored independent data, exact ranking, Czech/English and realistic latency. Do not copy model weights or datasets into source control. No role is marked active simply because the hardware is theoretically capable.

Opted-in retrieval capture can retain teacher-ranked observations from complete candidate scores already computed by the reranker, even when the response requests a smaller top-k. Equal-score extremes and incomplete rankings are not preference pairs. The external top-k is unchanged; observations remain `teacher_ranked` / `independent_ground_truth=false` and do not qualify as independently judged training examples. Embeddings share this retrieval observation input. Laya taskless decisions remain telemetry-only; supervised candidates require the typed, server-bound outcome capture and subsequent independent verification.

AdamPC live activation (2026-12-24 02:55 CET): Basalt STQ3 general, fast, heavy, and OpenCode default confirmed on actual Hub HTTP200 tool roundtrip; native Qwen27 remains explicit Max, MiMo9 vision, GPU Qwen4B preprocessing, specialized retrieval/Laya routes preserved. Model identity is stat-bound to a one-time verified local artifact; continuous process/GPU guard remains active. All other profiles continue native compatible routes, no indiscriminate provider switch.
