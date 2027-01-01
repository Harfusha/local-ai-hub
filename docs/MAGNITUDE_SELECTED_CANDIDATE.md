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

## Runtime dependency closure

Candidate inspection may report model and executable identity without proving a
complete runtime. The installation manifest must contain a non-empty `files`
array. Each entry has exactly a relative `path`, lowercase `sha256`, and integer
`sizeBytes`; paths stay inside the installation and include the selected
executable. Hub hashes every member and computes a portable closure digest from
relative paths, sizes and content hashes. Missing or invalid closure keeps the
candidate unverified and blocks Magnitude service launch. The pre-launch service
rechecks every member. This proves local byte closure only; runtime qualification
and activation still require their separate receipts.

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

## Magnitude 0.3.60 staged comparison evidence

Two isolated adapters now prepare the exact frozen27 remainder against the
same existing IQ2_XXS artifact and 128K context. Both generated offline plans
only; neither plan is native quality evidence.

| Arm | Adapter SHA-256 | Offline plan SHA-256 | Plan state |
| --- | --- | --- | --- |
| Plain (`--plain`, embedded MTP disabled) | `1aca53ac81786429682f4101e1d118056acb3c023007735e2085dfc6dc618935` | `3e3391b95fab91e59e1819b91a810c35e21033b12961205cac6e35544bc927a3` | Exit 0; exact 11 remaining cases; no inference. |
| Embedded MTP requested (`Reference`) | `791453f8e96255eb7a57445c41350c470475374af7ba909753f779b90770cbeb` | `c65f8d5f8fde2ddb0f9e9e2f964417d76dfe71a7cbe1bd62127379ed6e950171` | Exit 0; exact same 11 cases; `actual_inference=false`; no quality promotion. |

Verified artifact paths:

- Plain adapter and plan: `C:/AI/benchmarks/magnitude-0360-plain-settle-adapter-20261231-1aca53ac8178/`
- Embedded-MTP adapter and plan: `C:/AI/benchmarks/magnitude-0360-embedded-mtp-adapter-20261231-791453f8e962/`

The pair must hold model, runtime, context, prompt, output limits and memory
guard fixed. Compare `DrafterChoice::None` with `Reference`, and retain
`timings.draft_n` and `timings.draft_n_accepted`. A cross-thread QA message
reports a completed 0.3.60 plain 22-phase receipt with zero draft tokens, but
the receipt path and hash are not present in the local adapter directories;
do not treat that arm as audited until its receipt is attached. The embedded
adapter currently has only the verified offline plan. Neither arm may start
without safe physical-memory admission and explicit GPU-slot handoff.
