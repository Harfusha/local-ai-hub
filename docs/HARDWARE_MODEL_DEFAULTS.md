# Local model defaults by hardware

The hardware profile selects a memory-appropriate model, not an additional task hierarchy. Operator model/provider choices override automatic defaults. CPU-only and GPU profiles other than the reference High machine are capacity projections, not measured throughput claims.

| Hardware profile | Ordinary text and code | Most complex / OpenCode | Context |
| --- | --- | --- | --- |
| CPU | Qwen3.5 2B Q4 below 16 GiB RAM; 4B Q4 otherwise | Same model | 8–16k |
| Low | Qwen3.5 2B Q4 below 5 GiB dedicated VRAM, otherwise 4B Q4 | Same model | 8–16k |
| Balanced | Qwen3.5 4B Q4 from 5 GiB; 9B Q4 from 8 GiB | Same model | 8–16k / 16–32k |
| Medium (Windows x64 NVIDIA, Ollama selected) | MiniCPM5 15B-A2.5B IQ3_M below 12 GiB; Q4_K_M otherwise | Gemma4 12B Q4 | Native 16k/32k |
| High, Max (Windows x64 NVIDIA, at least 15 GiB VRAM and 24 GiB RAM, Ollama selected) | MiniCPM5 15B-A2.5B Q4_K_M | Qwen3.8 27B IQ3_S | 128k / 64k Q4 KV |

Integrated Intel GPU: compact MiniCPM5 IQ3_M on Vulkan is under qualification with 16k Q4 KV; a short 4k reference run reached 23.2 tok/s warm at 6.5 GiB incremental physical RAM. It is not yet a production default. On High, the actual sequential Hub/OpenCode gateway test correctly switched MiniCPM → Qwen → MiniCPM at 230–248 / 55 / 248 tok/s. Max reuses the measured model until a higher quantization or larger model is demonstrated to improve quality within the budget.

The native catalog installs only selected exact model artifacts with automatic integrity verification when model downloads are enabled. Mixed CUDA mode preserves the existing Ollama vision and fine-tuned preprocessing routes, and only one generation model should be resident. Embeddings, reranking and preprocessing remain independently selected. MiniCPM uses concise internal output, Qwen3.8 does not. Audio and creative user-facing text require their own stylistic settings. Do not equate asset-generation models or hardware profiles with language task tiers.
