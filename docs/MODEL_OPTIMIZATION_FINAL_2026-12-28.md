# AdamPC local model optimization — final role matrix (2026-12-28)

Verified on **AdamPC** (Windows 11, AMD 16-thread CPU, 31.66 GiB RAM, **NVIDIA GeForce RTX 5070 Ti 16,303 MiB**, Driver 621.47, CUDA UMD 13.5).
All new GPU runs used the coordinated `ExternalGpuReservationStore` fence (`http://127.0.0.1:11435/api/gpu-reservation`) plus `/api/preprocess` admission hold where appropriate; no foreign processes were stopped, no unverified model weights were deleted, and no MCP generators or qualification databases were modified.

## 1. New immutable benchmarks executed in this session

### A. Reranker 4-model paired suite — 168 cases / 2,084 pairs

Output directory: `C:\AI\benchmarks\reranker-gte-ab-20261228\` (separate immutable JSON per model & length).
Fixtures (verified SHA-256):
- `synthetic_code_exploratory` (40 queries, 20 docs, non-held-out): `08e19d8e4c15a5b55bc3ec54418718dff2af2f7c9dd138b32d57cb11e0969f67`
- `public_mteb_wikipedia` (64 queries, 32 cs + 32 en): `17f4e7d66624b3530e3517e437429a58271d1c93c0f9b56e361da7cbb4bbfc2f`
- `hard_semantic_source_holdout` (64 queries, 32 cs + 32 en, held-out): `7357bb7b81b5f8536d093968a5e516617d5095f928e5f115ffa0ebfd6654f289`

| Model & config | Weight (MB) | Device / Precision | Cold load | Latency p50 / p95 | Pairs/s | VRAM alloc / res (MiB) | Overlen | ALL Top1 / Top3 / MRR | Hard Sem Top1 / MRR (cs / en) | MTEB Top1 / MRR (cs / en) | Synth Code Top1 / MRR (cs / en) |
|---|---:|---|---:|---:|---:|---:|---:|---|---|---|---|
| `BAAI/bge-reranker-v2-m3` @ 1024 (live) | 2,271 | CUDA FP32 | 3.27 s | 109.6 / 296.1 ms | 89.3 | 2,316 / 2,498 | 0 | 0.798 / 0.911 / 0.860 | 0.719 / 0.798 (0.656 / 0.781) | 0.875 / 0.924 (0.781 / 0.969) | **0.800 / 0.858** (**0.800** / 0.800) |
| `BAAI/bge-reranker-v2-m3` @ 512 | 2,271 | CUDA FP32 | 5.51 s | 112.7 / 275.6 ms | 90.4 | 2,264 / 2,390 | 72 | 0.798 / 0.917 / 0.861 | 0.719 / 0.800 (0.656 / 0.781) | 0.875 / 0.924 (0.781 / 0.969) | **0.800 / 0.858** (**0.800** / 0.800) |
| `Alibaba-NLP/gte-multilingual-reranker-base` @ 1024 | **612** | CUDA FP32 | **1.98 s** | **58.8 / 137.9 ms** | **176.5** | **1,331 / 1,576** | 0 | **0.810 / 0.946 / 0.881** | **0.812 / 0.878** (**0.812 / 0.812**) | **0.922 / 0.948** (0.875 / 0.969) | 0.625 / 0.777 (0.450 / 0.800) |
| `Alibaba-NLP/gte-multilingual-reranker-base` @ 512 | **612** | CUDA FP32 | 2.59 s | 68.5 / 133.6 ms | 164.4 | 1,274 / 1,456 | 72 | **0.810** / 0.940 / 0.880 | **0.812** / 0.877 (**0.812 / 0.812**) | **0.922 / 0.948** (0.875 / 0.969) | 0.625 / 0.777 (0.450 / 0.800) |
| `jinaai/jina-reranker-v2-base-multilingual` INT8 ONNX @ 512 | **280** | CPU INT8 | **0.37 s** | 474.9 / 1,904.1 ms | 16.9 | **0 / 0** | 72 | 0.798 / 0.935 / 0.874 | 0.797 / 0.872 (0.750 / **0.844**) | 0.875 / 0.921 (**0.906** / 0.844) | 0.675 / 0.801 (0.600 / 0.750) |
| `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` @ 512 | 471 | CUDA FP32 | 1.84 s | 40.9 / 66.6 ms | 279.4 | 492 / 546 | 72 | 0.679 / 0.863 / 0.785 | 0.547 / 0.684 (0.438 / 0.656) | 0.859 / 0.916 (0.781 / 0.938) | 0.600 / 0.737 (0.500 / 0.700) |

Per-query Top1 wins/losses @ 1024 (`GTE` vs `BGE`, keyed by `(domain, language, query_id)`):
- `hard_semantic_source_holdout` (64, held-out): **GTE 52 vs BGE 46** (GTE wins 10, BGE wins 4)
- `public_mteb_wikipedia` (64): **GTE 59 vs BGE 56** (GTE wins 4, BGE wins 1)
- `synthetic_code_exploratory` (40, non-held-out): **GTE 25 vs BGE 32** (GTE wins 1, BGE wins 8; 7 of 8 losses are Czech code queries)

Runtime compatibility check (`src/local_ai_hub/reranker.py`):
- `gte-multilingual-reranker-base` has `auto_map=False` and loads via `CrossEncoder(..., trust_remote_code=False)` (`GteForSequenceClassification`), natively supported. However, `reranker.py` lines 487/558/825 hardcode pinned revision/hash checks only for `BAAI/bge-reranker-v2-m3`.
- Decision: **Keep `BAAI/bge-reranker-v2-m3` live for now** because switching would regress Czech synthetic code Top1 (0.800 → 0.450) without an independent held-out Czech code-retrieval benchmark. Record `gte-multilingual-reranker-base` as top GPU replacement candidate (-1.66 GB disk, -922 MiB VRAM, 1.98× faster, +9.4 pp hard semantic) and `jina-v2-int8-onnx` as top CPU/Low/Integrated candidate (267 MiB disk, 0 MiB VRAM, Recall@10 = 1.000, requires optional `onnxruntime` + `tokenizers`). Reject `mmarco-mMiniLMv2` for quality loss (-11.9 pp overall, -17.2 pp hard semantic).

---

### B. MiniCPM5-15B-A2.5B Basalt PR3129 — FP16 vs INT8 KV @ 65,536 context

Output directory: `C:\AI\benchmarks\minicpm-kv-pair-20261228\` (all 5 attempts retained immutably: `attempt1-badcli`, `attempt2-nocublas`, `attempt3-ramguard` [128 rows strict / 674 rows hit RAM guard], complete `lowvram-8673mib` `fp16` run [2,673/4,320 GPU experts], and complete `minicpm-65536-int8` run [4,320/4,320 GPU experts]).
Exact identical settings: `ctx=65536`, `spec=8`, `suffix-draft=0`, `prompt-cache=0`, `temperature=0.0`, `seed=310`, `enable_thinking=true`, `ram-reserve-mib=4096`, `vram-reserve-mib=2048`, `cuda-13.5.0-portable\bin\x64`.

**1. Native dry-plan KV VRAM matrix (no GPU load, 8,518 MiB free VRAM):**
- 32K FP16: KV 1,056.0 MiB, 1,998/4,320 GPU experts | 32K INT8: KV **544.5 MiB (-511.5 MiB)**, **2,295/4,320 (+297 experts)**
- 64K FP16: KV 2,112.0 MiB, 1,377/4,320 GPU experts | 64K INT8: KV **1,089.0 MiB (-1,023.0 MiB)**, **1,971/4,320 (+594 experts)**
- 128K FP16: KV 4,224.0 MiB (`verdict=no` at 8.6 GiB free, max 106,496) | 128K INT8: KV **2,178.0 MiB (-2,046.0 MiB)**, `verdict=ram` (783 GPU experts at 8.6 GiB free)
- 256K FP16: KV 8,448.0 MiB (`no`, max 106,496) | 256K INT8: KV 4,356.0 MiB (`no`, max 204,800)

**2. Live measured runs (`ctx=65536`, grounded maintenance-ledger retrieval, 7 exact JSON fields + arithmetic):**

| Run (immutable file) | Baseline VRAM free | GPU experts (spill) | Task (prompt tok) | Strict | Wall / TTFT_vis | Prefill tok/s | Decode tok/s (draft acc) | VRAM delta / peak (MiB) | Peak RSS (MiB) | Error |
|---|---:|---:|---|:---:|---:|---:|---:|---:|---:|---|
| `fp16` (`lowvram-8673mib`) | 8,673 MiB | 2,673/4,320 (648 SSD) | 128 rows (9,245) | **true** | 31.23 / 30.89 s | 423.7 | 133.3 (85.1%) | 8,242 / 15,565 | 5,025 | none |
| `fp16` (`lowvram-8673mib`) | 8,673 MiB | 2,673/4,320 (648 SSD) | 674 rows (50,106) | **true** | 151.20 / 150.65 s | 383.8 | 78.5 (75.7%) | 8,242 / 15,565 | 5,025 | none |
| `fp16` (`attempt3-ramguard`) | 12,212 MiB | **4,320/4,320** (0 spill) | 128 rows (9,245) | **true** | 14.80 / 14.67 s | 1,853.4 (read) | **298.4** (82.4%) | 11,360 / 15,144 | 1,502 | none |
| `fp16` (`attempt3-ramguard`) | 12,212 MiB | **4,320/4,320** (0 spill) | 674 rows (50,106) | false | 15.41 s | — | — | 11,360 / 15,144 | 1,502 | RAM low guard (2,646 < 4,096 MiB) |
| `int8` (`minicpm-65536-int8`) | 11,614 MiB | **4,320/4,320** (0 spill) | 128 rows (9,245) | **true** | **9.78 / 9.65 s** | 1,758.2 | **293.2** (78.9%) | **10,817** / 15,199 | 1,504 | none |
| `int8` (`minicpm-65536-int8`) | 11,614 MiB | **4,320/4,320** (0 spill) | 674 rows (50,106) | **true** | **55.36 / 55.08 s** | 1,080.6 | **154.9** (67.2%) | **10,817** / 15,199 | 1,504 | none |

Prior reference (`2026-12-24`, `fp16` 64K full GPU, 50,196 tok): `strict=true`, wall 51.90 s, TTFT_vis 51.73 s, prefill 1,492.3 tok/s, decode 198.8 tok/s (draft acc 70.4%), peak RSS 2,107 MiB.
Prior `2026-12-24`, `fp16` 128K (100,632 tok): `strict=true`, wall 150.28 s, decode 122.9 tok/s, peak RSS 4,212 MiB.
Prior `2026-12-24`, `int8` 256K (201,525 tok): `strict=false` (`alpha_hours=91` vs `23`), wall 512.63 s, decode 75.1 tok/s — **256K INT8 remains NOT qualified**.

Runtime compatibility note: `src/local_ai_hub/basalt_profiles.py` line 41 intentionally allows only `kv == "fp16"` for `minicpm5-pr3129`, and `basalt_runtime.py` lines 475/495 correctly append `/x64` to `cuda_dll_dir` (`config.runtime.toml` line 127 is valid).
Decision: **Keep `fp16` default for `basalt:minicpm5-15b-nvfp4-dspark-pr3129` for now** until `int8` passes the multi-case `common27` suite and a clean matched `fp16` 674-row rerun completes without external RAM pressure. `int8` is verified exact on this 64K retrieval fixture and saves **-543 MiB measured VRAM delta (-1,023 MiB KV allocation)** with only -1.7% decode at 128 rows (293.2 vs 298.4 tok/s) — strong candidate for VRAM-constrained 64K/128K opt-in.

---

## 2. Complete final role matrix (all roles on AdamPC)

| Role | Current / Final Model & Exact Quant | Disk Size | Runtime / Backend | Key Quality Result | Speed / TTFT | VRAM / RAM | Decision | Notes / Verified Savings |
|---|---|---:|---|---|---|---|---|---|
| Heavy code / Reasoning / General / OpenCode | `basalt:qwen4-35b-a3b-stq3` (`Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt`, `nvfp4` KV, 262K cfg) | 26.55 GiB | Basalt v0.11.0 CUDA | full27@128K: **20/27 exact** (26/27 done); 128K/256K long `qualified`; live 256K proof `strict_pass=true` | 353 tok/s done (575 all); 1,480–1,643 prefill | 13.0 GiB VRAM peak, 7.5–9.2 GiB RSS | **Keep** | STQ4 rejected & removed (slower 160 vs 250–261 tok/s, +1 GiB RSS, **-3.75 GiB disk**). Dry-plan @ 262K: `nvfp4` KV **1,895 MiB** vs `int8` 3,095 MiB (**-1.17 GiB**) vs `fp16` 5,575 MiB (**-3.59 GiB**). Stat proof valid. |
| Fast plain-text | `basalt:minicpm5-15b-nvfp4-dspark-pr3129` (`MiniCPM5-15B-A2.5B-NVFP4-DSpark.basalt`, `fp16` KV, 64K cfg) | 10.39 GiB | Basalt PR3129 (`9fc9f56`) | common27: 11/27 strict; 64K/128K long `strict=true`; 256K INT8 `strict=false` | 210–298 tok/s (full GPU), TTFT 0.20 s short | 10.8–11.4 GiB delta, 1.5–2.9 GiB RSS | **Keep FP16** (INT8 opt-in pending `common27`) | 64K INT8 saves **-1,023 MiB KV VRAM (-543 MiB delta)**; keeps 4,320/4,320 GPU experts at 11.6 GiB free. Tools/JSON/images unsupported. Stat proof valid. |
| Fast structured / Background / Draft / Fallback | `minicpm5:15b-a2.5b-q4-k-m` (`MiniCPM5-15B-A2.5B-Q4_K_M.gguf`, `q4_0` KV) | 8.49 GiB | llama.cpp b13584 CUDA | 64K/128K long `strict=true`; concise 0/16 vs DSpark 1/17 | 234–236 tok/s @ 32K, 87 @ 64K, 53 @ 128K; TTFT 0.24 s | 9.0–9.9 GiB delta, 1.15 GiB RSS | **Keep** | Supports tools/JSON/structured fallback for DSpark. |
| Complex native fallback | `qwen3.8:27b-iq3-s` (`Qwen3.8-27B-UD-IQ3_S.gguf`, `q4_0` KV) | 11.21 GiB | llama.cpp b13584 CUDA | Historical prep-high: 22/27 (5/6 complex) | 53.55 tok/s | ~12.5 GiB est | **Keep** (fallback only) | Qwen3.8 Q4 rejected & removed earlier (significantly slower on AdamPC). |
| 95B Role / Research | `magnitude:nemochonk-nano-95b-a7b-iq2-xxs` (`NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf`, 128K cfg) | 27.68 GiB | Magnitude (`20261224`) | **14/16 completed exact** (easy 8/8, med 4/5, hard 2/3); **11 cases unrun** (`drd-branch` + 4 hard + 6 ultra) | 53.87 tok/s agg | 12.6 GiB VRAM, **16.0 GiB RSS peak** | **Keep (research/opt-in, NOT default)** | **Blocked on safe preflight:** needs ≥16 GiB RAM free + ≥10 GiB VRAM free; live RAM fluctuated 0.5–10.5 GiB under concurrent foreign processes. Remaining 11 cases NOT run. |
| Preprocessing (GPU) | `qwen3.5:4b-q4_K_M` (`Qwen3.5-4B-Q4_K_M.gguf`, 64K `q4_0` KV, `think=false`) | 2.82 GiB | llama.cpp b13584 CUDA | 4K: **32/35 grounded, 9/12 safe**; 64K: 31/35, 8/12 | 180–181 tok/s, **TTFT 75 ms**, 15.1 s / 12 cards | 3.4–4.1 GiB VRAM delta, 4.9 GiB RSS | **Keep** | IQ3_M (31/35, 8/12; think-512 2.82× slower at 42.7 s) & IQ2_M (**25/35, 4/12 safe — severe regression**) already rejected & removed (**-4.13 GiB disk**). |
| Preprocessing (CPU/iGPU) | `gemma4:e2b-it-qat-q4_0` (`gemma-4-E2B_q4_0-it.gguf`) | 3.12 GiB | llama.cpp CPU / SYCL | 32/35 grounded, 9/12 safe (equal to Qwen4B CPU) | 36.09 tok/s (AdamPC CPU) | ~2.9 GiB RAM delta | **Keep** | Primary CPU/iGPU route. |
| Vision | `qwen3.5:9b-nvfp4-vision` (`Qwen3.5-9B-NVFP4.gguf` + `mmproj`, 8K `q4_0` KV, `image_min_tokens=1024`) | 7.88 + 0.86 GiB | llama.cpp b13584 CUDA (live loaded) | Sole verified native vision route | — (resident live) | 7.42 GiB observed (5.52 GiB VRAM + 1.89 GiB CPU offload under load) | **Keep** | Basalt Qwen4/MiniCPM advertise `images=false`; keep separate llama.cpp vision route. |
| Embeddings | `Harfusha/local-ai-hub-bge-small-en-v1-5-code` (rev `7bdcdf89`) | 0.12 GiB | SentenceTransformers CUDA (live loaded) | Trained: code MRR 0.666, MTEB 0.778 vs **Stock `bge-small-en-v1.5`**: code **0.687**, MTEB **0.819** | 11.7–13.6 ms p50 (CPU) | ~1.1 GiB RSS | **Keep pending reindex migration** | Live cache holds 100,022 entries; do NOT silently swap without full reindex. `multilingual-e5-small` fusion hit 12/12, MRR@8 0.892 on 12-case suite. |
| Reranker | `BAAI/bge-reranker-v2-m3` (`max_length=1024`) | 2.12 GiB | PyTorch CUDA FP32 (live loaded) | 168 cases: 0.798 / 0.860 (hard sem 0.719, code **0.800**). **GTE-multilingual** (0.57 GiB): **0.810 / 0.881** (hard sem **0.812**, code 0.625) | BGE 109.6 ms / 89 pps; GTE **58.8 ms / 176 pps** | BGE 2,498 MiB; GTE **1,576 MiB** | **Keep BGE live** (GTE candidate, Jina INT8 for CPU) | Degraded trained copy already removed (**-2.13 GiB disk**). Hold GTE switch pending held-out Czech code check. `mmarco-mMiniLM` rejected (hard sem 0.547). |
| Laya typed advice | `Harfusha/local-ai-hub-laya-run-expanded` (`e3926485`) | 0.63 GiB | PyTorch **CPU-only** (live policy) | CPU vs CUDA parity 3/3 (prob delta ≤6.6e-7, both 2/3) | 50.1 ms CPU vs 12.9 ms CUDA | **0 MiB VRAM** vs 1,306 MiB CUDA | **Keep `cpu_only=true`** | Verified live `device_policy=cpu_only`; saves **~1.31 GiB VRAM** at identical quality. |
| Transcription (ASR) | `whisper base.pt` | 0.14 GiB | `whisper-bounded-v2` CPU | Verified SHA-256 local checkpoint | CPU bounded chunks (≤30 s) | 0 MiB VRAM | **Keep** | Offline only; never auto-downloads. |
| TTS — English | `Kokoro-82M` Q4 ONNX + `voices.q4.npz` | 290.6 + 0.11 MiB | ONNX Runtime CPU | Paired FP32 vs Q4 voices: bundle **2.00 → 0.11 MiB (-94.7%)**; unaligned PCM diff noted, human listening pending | 1.03–1.11 s per phrase (~0.35 RTF) | 0 MiB VRAM | **Keep Q4 ONNX; keep FP32 voices until listening** | `voices.q4.npz` saves 1.89 MiB (-94.7%) but `quality_claim=null` without human listening. |
| TTS — Czech (CPU) | `PocketTTS-Czech` Q4 ONNX (`model_q4.onnx`, 135 Q4 matmuls) | 87.4 MiB | ONNX Runtime CPU | Prior FP32: 52.5% WER / 8.2% CER (cs 98% det on long smoke); Q4 CPU live | 0.19–0.20 RTF (1.47–1.90 s / 3 sent); 48–312 ms first frame | 0 MiB VRAM, 1.4 GiB RSS | **Keep** (fastest lightweight CS) | Source `vvolhejn/pocket-tts-czech` (CC BY 4.0). |
| TTS — Czech (GPU, role/acting) | `OmniVoice` FP16 CUDA (16 steps) | 3.04 GiB | PyTorch CUDA | **Best CS ASR**: direct 35% WER / 6.56% CER; ref 40% / **5.46% CER** | 0.10–0.29 RTF; 0.89–3.93 s first PCM | 2,584 MiB delta (3,814 MiB peak), 2.7 GiB RAM | **Keep** (best CS quality) | Outperforms XTTS-v2 (67.5% WER / 19.7% CER), Fish-S2-Pro Q8 (45–62.5% WER, 10.7 GiB VRAM), FireRedTTS3 (90% WER, 13.5 GiB VRAM). |
| Image generation | `FLUX.2 Klein 4B` (NVFP4 target / base BF16 tested) + Qwen3 4B Q4 + Q4 VAE | 7.22 GiB (base) | ComfyUI / `sd-cli.exe` | DRD-OS 3/3 + WoodTycoon 3/3 succeeded (target NVFP4 pack not in `C:\AI\models` yet) | 14.5–46.0 s | 10.2–11.5 GiB peak VRAM | **Keep Klein 4B**; keep `SDXL-Base F16` fallback | `FLUX.2 Dev NVFP4` (21.2 GiB) slower (109.8 s, 12.0 GiB VRAM). `Nucleus-Image Q5_1` (16.7 GiB) smoke only, not production. |
| Audio / SFX / Music | `Stable Audio 3 Medium` (packed Q4 target) | 9.73 GiB | `C:\AI\envs\stable-audio-3` | No paired quality benchmark on disk yet | Unmeasured | Unmeasured | **Keep (unverified)** | `Stable Audio Open 1.0` (14.6 GiB) contains both `model.ckpt` (4.52 GiB) and `model.safetensors` (4.52 GiB) with distinct inodes — candidate **4.52 GiB cleanup** after verifying runtime consumers. |
| PBR / Textures | `PBRFusion4.safetensors` (+ FLUX albedo pass) | 4.02 GiB | ComfyUI | Used for depth/normal pairs in WoodTycoon (`planar-pbr`) | Unmeasured standalone | Unmeasured standalone | **Keep** | Contains 244.6 MiB incomplete download artifact under `pbrfusion4\comfyui\.cache\`. |

## 3. Verified savings & safe cleanup candidates (NO unverified deletion performed)

**Already realized & verified savings on AdamPC:**
- **Qwen4 STQ4 rejected/removed**: ~3.75 GiB disk (vs STQ3 28.51 GB vs 32.54 GB), faster decode (250–261 vs 160 tok/s).
- **Qwen3.5-4B IQ3_M & IQ2_M removed**: **4.132 GiB** disk (4,437,084,096 B).
- **Degraded trained `bge-reranker-v2-m3-code` removed**: **2.13 GiB** disk (2,288,185,712 B).
- **Laya `cpu_only=true` live**: **~1.31 GiB VRAM** saved at identical parity (3/3).
- **Qwen4 STQ3 `nvfp4` KV @ 262K** (vs `fp16` / `int8`): **-3.59 GiB / -1.17 GiB VRAM** (dry plan).
- **MiniCPM5 Basalt 64K `int8` KV** (vs `fp16`, measured opt-in candidate): **-1,023 MiB theoretical KV / -543 MiB measured VRAM delta**, +594 GPU experts under shared VRAM.

**Pending / operator-approval candidates (NOT deleted here):**
1. `Stable Audio Open 1.0` duplicate `model.ckpt` (4.52 GiB, distinct inode from `model.safetensors`) — verify no loader uses `.ckpt` before deleting.
2. `PBRFusion4` stale `.cache\huggingface\download\...incomplete` (244.6 MiB).
3. Unused TTS research candidates after human listening confirms `OmniVoice` + `PocketTTS-Czech` + `Kokoro`: `FireRedTTS3` (11.45 GiB, 90% WER, 13.5 GiB VRAM), `Fish-S2-Pro-GGUF` (5.90 GiB, 45–62.5% WER, 10.7 GiB VRAM), `XTTS-v2` (1.94 GiB, 67.5% WER, non-commercial license) → **up to 19.29 GiB disk**.
4. Reranker `BAAI/bge-reranker-v2-m3` → `Alibaba-NLP/gte-multilingual-reranker-base` (**-1.66 GiB disk, -922 MiB VRAM, 1.98× faster**) — **only after** held-out Czech code-retrieval validation resolves the `synthetic_code/cs` drop (0.800 → 0.450).
5. `Mistral 95B IQ2` remaining 11 frozen cases — run only when host free RAM ≥16 GiB (and free VRAM ≥10 GiB) with no heavy concurrent build/WSL pressure.

## 4. Real runtime compatibility checks

- **Hub live `/api/status` (v8.2.1, `degraded=false`)**:
  - `loaded_models`: `["qwen3.5:9b-nvfp4-vision"]` (measured 5.52 GiB VRAM + 1.89 GiB CPU offload under concurrent load)
  - `native_backend`: both `basalt:qwen4-35b-a3b-stq3` and `basalt:minicpm5-15b-nvfp4-dspark-pr3129` report `installed=true, artifact_identity_verified=true` (stat-bound proofs verified valid in `basalt_identity.valid_basalt_file_receipt`).
  - `laya_runtime`: `device_policy="cpu_only"` (active).
  - `reranker`: `BAAI/bge-reranker-v2-m3`, `torch`/`cuda`, `loaded=true`, `max_length=1024`.
  - `embeddings`: `Harfusha/local-ai-hub-bge-small-en-v1-5-code`, `sentence-transformers`/`cuda`, `loaded=true`, `effective_max_seq_length=512`.
  - `basalt_runtime.py` lines 475/495 properly append `/x64` to `cuda_dll_dir` (`config.runtime.toml` line 127 matches).
- **No blind switches applied**: `config.toml`, `config.runtime.toml`, `defaults.toml`, MCP generators, and qualification DB were left unmodified so no unverified quantization replaces a live role.
