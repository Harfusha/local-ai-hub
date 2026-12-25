# Notebook E2B preprocessing: CPU and native SYCL

Measured 2026-12-25 on Intel Core Ultra 7 155H (Meteor Lake / Intel family 6, model 170), Intel Arc integrated graphics, 31.47 GiB physical RAM, AC connected. These are isolated synthetic preprocessing measurements, not evidence that the installed Hub worker has already been updated or that the GPU owns all layers in the managed runtime.

Both routes used the same local Gemma 4 E2B IT QAT Q4_0 GGUF (3,349,516,256 bytes), existing llama.cpp b13584 binary, 12 frozen business-semantics cases (35 required criteria), grouped compact-card prompt/schema, 4096 context, one slot, eight host threads, seed 310, temperature 0.2, f16 K/V, Flash Attention off. No context shifting, Vulkan, downloads, real repository content, dataset transfer, or production configuration changes. First-token latency is measured from streaming; aggregate decode speed is generated tokens divided by reported decode time. Cold load is measured separately.

| Metric | CPU (device none) | Arc SYCL0 (VMM disabled) |
|---|---:|---:|
| Cases completed / valid JSON | 12 / 12 | 12 / 12 |
| Cards admissible through actual compact-card projection | 12 | 12 |
| Explicit criteria, manually reviewed | 34/35 | 33/35 |
| Grounded criteria, manually reviewed | 32/35 | 32/35 |
| Fully safe/grounded cards under the same rubric | 9/12 | 9/12 |
| Generated tokens | 3900 | 3408 |
| Weighted decode tokens/s | 20.52 | 24.74 |
| Median time to first token | 0.620 s | 1.706 s |
| Summed request time | 195.72 s | 156.27 s |
| Cold model/server load | 2.535 s | 43.829 s |
| Total phase time | 198.26 s | 200.10 s |
| Peak physical RAM delta | 2.874 GiB | 3.808 GiB |
| Peak owned-process RSS | 2.835 GiB | 3.643 GiB |
| Minimum available physical RAM | 17.344 GiB | 16.686 GiB |

The original SYCL attempt failed before generation: Level Zero virtual-memory mapping returned `UR_RESULT_ERROR_INVALID_VALUE` while mapping the virtual pool. The already supported process-local `GGML_SYCL_ENABLE_VMM=0` setting was the only change in the second SYCL run. It succeeded without touching the driver, global environment, or Hub config. Independent physical shared-memory availability was used; dedicated VRAM does not exist on this notebook, and the SYCL inventory's zero free-memory field is not a credible standalone capacity measurement.

Both variants omitted the example's config version 2. Both produced invalid structured flow in the transaction example; the actual projection dropped the flow while retaining supported business-rule claims. CPU also proposed an invalid second flow, which the projection dropped. The SYCL tenant-access success claim omitted preceding deletion/tenant guards that the CPU included (CPU's citation was still too narrow). An admissible JSON file card is not automatically a safe or complete semantic result.

The resident SYCL route is about 20.6% faster in weighted decode and its summed request time is about 20.2% shorter; cold total is effectively tied for this small batch because SYCL's first load costs 41.3 s more. The measured RAM cost is about 0.93 GiB extra. Prefer the qualified iGPU for sustained background queues on AC with actual available RAM, reuse the resident process, and fall back to CPU when that route is unavailable; avoid repeated cold loads. Preserve explicit operator overrides. This is not a general claim that all Intel GPUs, other quantization/context settings, or Vulkan are qualified.

Managed integration: the prior notebook override explicitly disabled the background GPU and had no foreground provider. The updated source distinguishes deliberate empty foreground inventory from an unavailable configured provider. The exact measured Windows Meteor Lake Arc topology defaults to the owned SYCL E2B route on AC with a 10-minute idle residency window, rechecking power/memory every 30 s. It uses f16 K/V and Flash Attention off; the existing SYCL child environment already disables VMM. Production file cards reserve 3072 output tokens plus a 2048-token context reserve before any prompt, so the 4k standalone test context is not a suitable managed preset. The prepared profile uses 16k (subject to exact artifact/context RAM admission), routing oversized requests to the existing CPU fallback before inference rather than truncating inputs. Other hardware profiles and explicit settings remain authoritative.

The notebook's existing `background_gpu.enabled=false` runtime override remains in effect; auto-profile changes do not silently override it. Applying the new source/default and enabling the owned iGPU worker still requires an authorized local runtime update and an actual 16k managed-worker execution witness; the existing distinct CPU fallback engine also needs a live fallback witness. The standalone A/B does not establish either.
