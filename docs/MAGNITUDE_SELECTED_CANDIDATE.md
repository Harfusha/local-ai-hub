# Selected Magnitude candidate profile

Status: prepared for qualification; not active. Keep `[magnitude].enabled = false`
until the exact existing artifact passes the frozen quality completion and the
runtime admission/settle gate. This profile is for the single selected highest
tier only; do not add another quantization or a standalone draft model.

## Pinned candidate

| Field | Value |
| --- | --- |
| Logical model | `magnitude:nemochonk-nano-95b-a7b-iq2-xxs` |
| Artifact | `C:/AI/models/drd-os-text/NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf` |
| Size | `29,718,532,096` bytes |
| SHA-256 | `94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988` |
| Model revision | `b99721efdfe499cb2bd82ef70085ea26277194a2` |
| Context under qualification | `131072` tokens |
| Provider | Magnitude native, isolated runtime version under qualification |

The host-specific runtime, installation manifest, executable, cache directory,
port and reserve values must come from the verified isolated runtime receipt.
Do not guess them or point at an unverified installation. Keep model storage in
`C:/AI/models/`; keep runtime/cache and benchmark evidence in
`C:/AI/benchmarks/`.

## Required acceptance before activation

1. Confirm exact model bytes, revision and SHA-256 against the existing artifact.
2. Keep context at 128K and current memory guard unchanged. Require the exact
   owner assessment to be available, every assessment entry settled, and two
   stable fresh owned-memory/commit and physical-memory samples with no foreign
   worker before dispatch.
3. Finish the exact frozen27 quality remainder; preserve the existing 14/16
   receipt and do not recompute it under another harness.
4. Compare embedded MTP enabled (`DrafterChoice::Reference` to the embedded
   drafter) against MTP disabled (`DrafterChoice::None`) with all other runtime,
   model, context, prompt and output settings fixed. Record draft token counts
   and accepted tokens separately from target decode speed.
5. Record SSD tier reads/bytes, cache hits, context, quality, latency, owned
   memory, physical memory and VRAM placement for every arm.
6. Activate only after quality passes and Adam selects the resulting measured
   profile. Otherwise leave it disabled and report HOLD.

No production activation is authorized by this prepared profile.
