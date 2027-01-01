# Selected stock model packs: install and rollback runbook

This runbook describes local stock-pack profiles and qualification gaps. The
prepared files in `%LOCALAPPDATA%/Temp/hub-stock-pack-3ea2fa96-20261230-cache-v2-a1`
contain three manifests. A manifest is a content and recipe record; it is not
an installer, permission to distribute, route activation, or proof of a working
runtime.

## Pack status

The selected source profiles cover the three approved models. The prepared files contain only the
three manifests listed here:

| Profile ID | Model and runtime recipe | Source status |
| --- | --- | --- |
| `nomic-cuda-batch64-t2` | Nomic Embed Text v2 MoE Q5_K_M, 256 output dimensions, CUDA0, context 512, batch/ubatch 512, Flash Attention, 64-request HTTP batch | Local candidate; CUDA reference evidence exists. Activation remains false. |
| `qwen-cuda-short-q4-dflash2-n7` | Qwen3.5 4B Q4_K_M + DFlash2, n7, Q4_0 K/V, 4,096 context, batch 256, ubatch 128 | Local candidate; must use the exact paired target and draft under one owned model directory. |
| `qwen-cuda-long-q4-dflash2-n7` | Same pair and cache types, 65,536 context, batch/ubatch 512 | Local candidate; same paired-directory and exclusive owner requirements. |

Other selected-model source profiles are `nomic-notebook-cpu-batch8-t4`,
`gemma-notebook-arc-ov-4096`, `gemma-notebook-arc-ov-16384`, and
`gemma-cpu-short-4k`. The Gemma CPU manifest recipe has no native receipt.
Source-level definitions do not mean that profiles are installed or qualified.

All selected-model source profiles set `production_qualified=false` and
`activation_allowed=false`. The manifests set
`external_distribution_allowed=false`. The current verifier always returns
`execution_ready=false` and `promotion_allowed=false`. Do not publish these
files as downloadable release packs or treat passing manifest checks as
activation.

## Existing artifacts and pinned runtime

Use the central model store and reuse existing bytes. Do not copy model files
into this repository or make another physical copy on the same machine.

| Artifact | Canonical or existing location | Size | SHA-256 |
| --- | --- | ---: | --- |
| Nomic Q5_K_M | `C:\AI\models\research\moe-20261222\nomic-embed-text-v2-moe.Q5_K_M.gguf` | 370,828,256 B | `a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471` |
| Qwen3.5 4B target | `C:\AI\models\local-ai-hub\preprocessing\Qwen3.5-4B-Q4_K_M.gguf` | 3,032,091,584 B | `217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14` |
| DFlash2 draft | `C:\AI\models\local-ai-hub\preprocessing\qwen3.5-4b-dflash2-Q4_K_M.gguf` | 464,893,600 B | `1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636` |
| Qwen9B Vision NVFP4 | `C:\AI\models\local-ai-hub\trained\preprocessing\llama.cpp\Qwen3.5-9B-NVFP4.gguf` | 8,462,014,912 B | `11708c51bf221d834fc88dda2ff4e86332829b114e85be9dd723892bf71b67db` |
| Qwen9B Vision projector | `C:\AI\models\local-ai-hub\trained\preprocessing\llama.cpp\Qwen3.5-9B.mmproj.gguf` | 921,705,024 B | `1da0e186a2b9fc9bb27915d49cbe9c2a347ce597062db3951880eaec95174e3d` |

The draft is an NTFS hardlink to the existing research artifact. Keep its
source link intact. Both 4B Qwen paths must remain in the same model directory
for the registered paired route. The Qwen9B profile reuses its existing model
and projector bytes; do not copy them. Its exact source recipe is
`qwen-vision-nvfp4-b13584-cuda`: CUDA0, 99 GPU layers, context 8,192,
parallel 1, batch 128, ubatch 32, Q4_0 K/V, Flash Attention on, mmap, and
1,024 minimum image tokens. Managed requests use alias
`high-qwen35-nvfp4-vision` at `http://127.0.0.1:12438`; CPU and Ollama fallback
are disabled. The existing direct native receipt `qwen9b-vision-structured-20261231/result.json`
(SHA-256 `49ae88eb686838bfb8b7c8412dcb847677068811bf542868a147cba2bc8b618a`)
passes 6/6 specialist cases and 24/24 fields, including `plate-top`, with exact
warm repeats. Managed acceptance is still `not_performed`; the pack remains
unqualified until the resident-only Hub route proves exact model/projector
identity and the consumer review path passes.

The native receipt also shows why RAM and VRAM are separate admission signals:
server private bytes reached 10,114,121,728 B, while free physical RAM changed
from 14,596 MiB to 8,017 MiB and free VRAM from 14,713 MiB to 6,930 MiB. Those
are measurements for that run, not a universal model RAM requirement. For the
selected direct 8,192-context runner, the physical free-RAM floor is now
9,328 MiB (the measured 7,280 MiB drop plus a 2,048 MiB reserve). The available
commit floor remains 14,336 MiB; VRAM must be at least 12,000 MiB and idle
utilization at most 5%. These are isolated-run admission floors and do not
replace owner/lease admission or managed acceptance.

The prepared CUDA closure is the exact b13584 runtime revision
`30b3543c9438d7a05f3e085a2e232e2b071ad974`, under
`%USERPROFILE%\.local-ai-hub\state\runtime\llama.cpp-b13584-cuda\bin`.
Its 27 manifest members total 835,303,248 B and have closure digest
`231a45f2918c34a5d6b767777a300350d9b70766391a11b917200d8410b6709d`.
Runtime files belong in the existing runtime store, not under `C:\AI\models`.

The current Gemma source profile names OpenVINO 2026.5.1 but still pins the
same `30b3543...` llama.cpp revision as the b13584 packs. It is not the
requested b13840 runtime package. Dot's b13840 notebook acceptance must supply
the exact b13840 closure identity before a Gemma pack can be called
reproducible. Never copy OpenVINO compiled caches between hosts; the Gemma
profile explicitly ships no compiled cache.

## Verify an existing local manifest

Run the read-only verifier against the committed source implementation and
the exact host fingerprint obtained independently from the current host. Do
not trust a fingerprint copied from the manifest itself. For the prepared
files, use the matching profile ID from the table above. The `locations` map
must map each artifact SHA-256 to its exact absolute file path; `runtime_root`
must be the exact runtime directory. The call checks files and returns a
`VerifiedLocalStockPack`; it never installs, copies, links, downloads, starts,
or activates anything.

```python
from hashlib import sha256
from pathlib import Path
import json
import tempfile

from local_ai_hub.selected_stock_packs import inspect_local_stock_pack

manifest_path = (Path(tempfile.gettempdir()) / "hub-stock-pack-3ea2fa96-20261230-cache-v2-a1"
                 / "qwen-cuda-long-q4-dflash2-n7.json")
raw = manifest_path.read_bytes()
manifest = json.loads(raw)
profile_id = manifest["profile"]["profile_id"]
# Replace with the fingerprint from the trusted current-host inventory.
actual_host_fingerprint = "replace-with-current-host-fingerprint"
model_root = Path(r"C:\AI\models\local-ai-hub\preprocessing")
artifact_locations = {
    row["sha256"]: str(model_root / row["filename"])
    for row in manifest["profile"]["artifacts"]
}
result = inspect_local_stock_pack(
    raw,
    expected_sha256=sha256(raw).hexdigest(),
    profile_id=profile_id,
    hardware_fingerprint=actual_host_fingerprint,
    locations=artifact_locations,
    runtime_root=str(Path.home() / ".local-ai-hub" / "state" / "runtime" / "llama.cpp-b13584-cuda" / "bin"),
)
print(result)
assert result.execution_ready is False
```

Replace the example Qwen manifest and paths with the selected profile's exact
existing files. Do not copy a split pair into a new directory to satisfy the
check; first use the already verified canonical hardlink layout. The manifest
SHA in this example is recomputed from the bytes and is not a publisher
signature. Pack/source verification is only one part of runtime qualification.

## Runtime and Hub gates

### Machine-readable recipe discovery

The existing read-only `/api/recipe-discovery` operation accepts
`candidate_catalog: "selected_stock_models"` with role `embedding`,
`preprocessing`, or `vision`. It builds candidates only from the selected Nomic, Qwen3.5
4B+DFlash2, and Gemma E2B recipes, then uses the existing bounded planner for
compatibility gaps, nearest candidates, baseline-first paired experiment IDs,
quality/speed/energy ranking, and Pareto evidence. Candidates remain
unqualified until owner/runtime receipts pass; every proposed experiment has
`execution_authorized=false`. No model download, experiment, route activation,
or new weight is triggered by discovery.

Example request shape:

```json
{
  "candidate_catalog": "selected_stock_models",
  "role": "preprocessing",
  "hardware": {
    "capabilities": {"cuda": true},
    "available_resources": {"ram_mib": 16384, "vram_mib": 12288}
  }
}
```

Omit `hardware` to detect the local machine. Set `probe_openvino: true`
to request OpenVINO device enumeration. This option cannot be combined with
a supplied hardware snapshot. The same request works with the CLI
(`python tools/recipe_discovery.py --input -`) and MCP
`local_ai_recipe_candidates` action `plan`. Enumeration does not prove
model placement, supported operations, or native qualification. Set
`storage_path` to an absolute existing local directory on the intended
installation volume to sample its free space in MiB. This also requires local
hardware detection. Without
enumeration a physical NPU is only an OpenVINO backend hint. Storage media
evidence describes the requested path or working directory and may be
unknown when the OS cannot report it.

### Nomic

- Nomic is the only embedding identity. There is no model fallback. A missing
  or failed Nomic route must fail closed instead of returning vectors from a
  different embedding space.
- The CUDA profile is pinned to `llama_cpp/cuda:0`. The notebook CPU profile
  is a different backend and explicitly sets
  `cross_device_same_space=false`. It needs its own CPU runtime identity and
  paired current query/document receipts, and it must use a separate index
  namespace. The source now has a scheduler-fenced CPU owner lifecycle,
  runtime-closure verifier, and the same 512-token certified document
  chunking contract as CUDA. AdamPC/NTB do not yet have a deployed matching
  CPU runtime manifest plus paired managed receipts, so this is not active.
  Never merge its vectors into the CUDA index or an older model's index.
- The Nomic CUDA reference measurements and notebook CPU measurements are
  candidate evidence, not proof that a managed route or an index cutover is
  active. Promotion requires the owned launch, query/document, vector-space,
  and index receipts for that backend.

### Qwen3.5 + DFlash2

- The short and long profiles are distinct fixed recipes. Do not shorten the
  long profile, change quantization, or fall back to another model when its
  resource gate denies admission.
- The CUDA route builder now binds the exact Q4 DFlash pair: `long-q4` for
  `high`/`max` profiles and `short-q4` for `medium`/`balanced`. It rejects
  target-only Qwen routes and cascades that would add a second model. The
  derived private route still refuses to acquire a worker session until the
  owner-bound paired receipt verifier exists.
- Preserve the shared target/draft model directory, exact pinned runtime
  modules, and one exclusive owner/lease. A two-slot native smoke test is not
  permission to change the registered profile, which pins one slot.
- Native b13584 CUDA concurrency smoke (2026-12-31) ran the exact target and
  DFlash2 pair with n7, Q4_0 KV, flash attention, context 8,192, two slots at
  4,096 each, batch 256/ubatch 128. `/health` reported both slots ready. Two
  simultaneous synthetic requests returned HTTP 200 and expected `bronze` /
  `tree` answers; pair wall time was 438.9 ms and individual times were
  435.2/435.8 ms. Draft acceptance was 1/7 and 0/7. This is one native
  concurrency smoke, not p50/p95, representative quality, managed Hub routing,
  or production activation. Receipt: `C:\AI\benchmarks\qwen-parallel-native-20261231-015136\receipt.json`.
- The source now records target/draft identity in one process generation,
  exact loaded llama/CUDA modules against the stock manifest, effective preset,
  startup/prefill, optional draft counters, shared lease bounds, and positive
  stop/lease-release evidence. This producer records owner observations; it
  does not grant admission. The public `_acquire_session` gate remains before
  these hooks, so no managed qualification receipt can be produced through the
  current route. Keep admission closed until a coordinated authorized window
  can run the exact profile and the existing owner verifier accepts its proof.

### Gemma E2B QAT

- The source-defined Arc/OpenVINO 4k profile is a managed-owner hold. The
  16k profile is explicitly `16384_not_native_qualified`; it must not be
  promoted from the older 4k run.
- Do not promote the Arc profile until its exact Gemma artifact,
  b13840/OpenVINO closure, 16k quality/context, resource and stability receipts
  pass. The CPU profile below is a separate unqualified candidate. NPU remains
  disabled: the existing NPU runs have semantic failures.
- `gemma-cpu-short-4k` is a reproducible CPU runtime candidate with no native
  acceptance receipt. Do not select it as an active fallback until its CPU
  quality, latency, context, memory and owner receipts pass.
- OpenVINO cache is host-local. Keep the existing compiled cache on the host
  where it was built; do not put it in a pack or copy it to another machine.

## Install and rollback rules

There is no installer in `selected_stock_packs.py`. It only composes a
hardware-bound local manifest and verifies references to existing files. Do
not improvise installation by copying weights, downloading unpinned files,
changing a route to force-load the model, or bypassing Gaming/owner/lease
admission. `selected_pack_installer.py` has a separate local portable staging
primitive, but it does not fetch files, register a Hub route, or activate a
model. Every member must already exist and match its digest.

### CAS staging does not install selected stock packs

The model-management POST API now accepts `stage_model_release_bundle`; the
`recipe_discovery` CLI also exposes `--stage-model-release-bundle` with explicit
`--authorize-staging`. Both accept an exact local manifest and member paths,
require them beneath `C:/AI/models`, and import verified bytes into the shared
CAS. They do not download, qualify, register, load, or activate a model. Their
receipt keeps `qualification_verified=false` and `activation_allowed=false`.

- [`select_bundle_members`](../src/local_ai_hub/model_release_bundle.py#L227)
  selects already-declared members for a matching host fingerprint; it does
  not stage or install them.
- [`inspect_role_assets`](../src/local_ai_hub/model_release_role_assets.py#L174)
  verifies paths supplied by the caller, explicitly never copies, and returns
  a candidate whose `execution_ready` and `promotion_allowed` are false. Its
  role-asset manifest also requires model and projector members, so it is not
  the model-only Nomic or text-only Qwen/Gemma installer.
- [`inspect_managed_gguf_bundle`](../src/local_ai_hub/model_release_bundle.py#L319)
  is a readback qualification check on an already configured and loaded
  managed runtime. The current native qualification path requires a
  `llama.cpp-cpu` identity, no draft, and `spec_type=none`; it cannot qualify
  Nomic CUDA, paired speculative Qwen CUDA, or Gemma OpenVINO.
- [`rollback_revision`](../src/local_ai_hub/model_release_bundle.py#L435)
  validates a failed owned activation and returns the previous revision. Its
  docstring explicitly says it performs no config rollback or write; the
  caller must retain the exact prior config and use the existing serialized
  config writer.
- [`inspect_local_stock_pack`](../src/local_ai_hub/selected_stock_packs.py#L431)
  verifies exact existing files and runtime members, but cannot stage, install,
  load, or activate them. Its result hard-codes both readiness and promotion
  to false.

`stage_qualified_stock_recipe` already connects a signed local plan to the
selected-pack staging primitive. `prepare_qualified_stock_recipe` adds
resource-gated native smoke; the preprocessing path can separately apply
settings under explicit authorization. These routes consume the selected
stock recipe and do not consume `ModelReleaseBundle` CAS receipts.

A source adapter binds an already parsed bundle preset for an explicitly
mapped `preprocessing`, `embedding`, or `vision` role to an exact qualified
stock plan, portable manifest, model-member roster, runtime revision, and
current route digest. The preset hardware fingerprint records
the producing inventory. When target inventory fingerprint differs, binding
requires the locally recomputed qualified plan to carry signed portable
requirements and static hardware evidence that satisfy those requirements.
The matching model hash, runtime revision, route digest, and stock manifest
must still agree. The desktop-local, journaled
`stage_bundle_qualified_stock_recipe` HTTP action passes the plan to the
existing stock staging owner, which recomputes and checks it before staging.
For operator-authorized preparation, `prepare_bundle_qualified_stock_recipe`
recomputes the same local binding and passes the checked plan to the existing
preparation owner. It requires separate smoke consent; configuration writes
still require their own authorization. Model members can come from shared CAS
or exact local artifact paths, which the stock owner verifies against the
pinned manifest. Fine-tuned releases also carry training_kind=fine_tuned and
the SHA-256 of their exact training manifest; bundle schema v2 rejects missing
or malformed training identity. Legacy v1 bundles without these fields remain
readable with provenance marked as unspecified.
The bundle adapter does not download or register. Role mapping uses
`preprocessing.model` for preprocessing and `models.embedding` or `models.vision`
for the other mapped roles. Each role still needs an exact qualified stock
plan and matching manifest; candidate or partial-quality profiles do not gain
qualification through a bundle binding.
The CLI route is
`tools/recipe_discovery.py --stage-bundle-qualified-stock-recipe REQUEST
--state-dir STATE --config-path CONFIG --authorize-staging`. Its bounded JSON
request supplies the manifest path and digest, bundle preset ID and role,
exact plan digest, artifact-store/model/runtime roots, and optional exact artifact
paths or selection policy. Missing artifact downloads require the separate
`--authorize-artifact-downloads` flag. The runtime closure stays in its
separately pinned portable manifest. Keep package staging, qualification,
smoke, and activation receipts distinct; do not add a second model manager.

Current Nomic local metadata lacks publisher/conversion provenance, and Qwen's
draft has no source revision in the local pack; neither
is approved for public release until provenance is resolved.

This local manifest cannot be reused as a portable capability manifest:
`compose_local_stock_pack` embeds an exact `hardware_fingerprint`, and
`_read_local` recomposes and byte-compares against that exact host fingerprint.
Equivalent hardware with a different serial fingerprint is rejected. A
separate portable schema could be added cleanly beside this local verifier,
but it must independently pin normalized accelerator capability, driver and
runtime version/closure, model/draft hashes, route recipe, and platform
requirements. It must not turn a portable manifest into activation authority:
the destination host still needs local file verification, current owner/lease
admission, and native runtime qualification. The existing managed bundle
reader also binds each preset to an exact fingerprint, so it cannot consume a
portable manifest without a deliberate new verifier and owner adapter.

`selected_pack_installer.py` supplies that separate versioned schema and
same-volume hardlink staging primitive. Portable targets omit machine name,
serial, UUID and host fingerprint. CUDA target uses Windows x64, NVIDIA
Blackwell, and driver major 580 or later; the pinned closure contains CUDA 13
runtime libraries, whose compatibility guide sets the 13.x minor-version
floor at R580. This static match permits staging only. Runtime module identity,
current free RAM/VRAM, quality, owner/lease and Gaming checks remain live gates.
The installer binds each portable manifest to the profile's canonical platform,
architecture, backend, vendor, device family and runtime revision. A caller may
raise the profile's minimum driver, but cannot relabel the pinned closure; a
mismatch is rejected before staging any model or runtime files. This is a
package-integrity check, not runtime qualification or activation.
CPU and CUDA profiles can stage only from explicit existing files; no download
or public package is produced. Gemma Arc remains held because source profile
lacks requested b13840 closure. [`CUDA 13.0 release notes`](https://docs.nvidia.com/cuda/archive/13.0.0/cuda-toolkit-release-notes/)
are driver-floor reference.

### AdamPC local stage evidence (2026-12-31)

Three supplied local manifests exactly matched their current source composer:
Nomic CUDA batch64/t2 and Qwen3.5 4B+DFlash2 n7 short/long. All retain
`activation_allowed=false` and `production_qualified=false`. A portable local
stage was then created at
`C:\AI\benchmarks\hub-selected-stock-stage-20261231-0326` for the same three
profiles. Windows reported RTX 5070 Ti, compute capability 12.0, driver
621.47; portable CUDA class match passed. Receipt parsing and `samefile` checks
passed for all members: 28 Nomic links, 2 Qwen model/draft links per profile,
and the same 27 CUDA runtime links reused by both Qwen profiles. No model or
runtime bytes were copied. This is local staging evidence only; Hub config,
owner, lease, and route were not changed.

Source contains read-only `POST /api/recipe-discovery`, but the running Hub on
port 11435 returned HTTP 404 for that path. Thus source tests do not establish
that the installed service runs this release. No model inference was issued
through the Hub and no production route was activated.

For rollback after a future authorized activation:

1. Stop new work through the existing Hub owner and wait for its active lease
   to drain. Do not kill the game, another agent, or an unrelated server.
2. Restore the prior route/config reference using the same owner path. For
   Nomic, restore the previous index pointer only after verifying that index;
   retain the Nomic namespace separately.
3. Unload only the process owned by that activation. Keep model files,
   manifests, receipts, and caches until the active owner and references are
   verified. Remove only an unneeded canonical hardlink after verifying its
   research source still exists; never delete the source artifact.
4. Re-run the local manifest verifier and a supported Hub endpoint smoke test.
   Record source verification, native runtime proof, and Hub activation as
   separate results.

## Source references

- [`selected_stock_packs.py`](../src/local_ai_hub/selected_stock_packs.py#L29) defines the manifest schema/runtime revision; profile recipes are in
  [`_profile`](../src/local_ai_hub/selected_stock_packs.py#L235), the local
  verifier is [`inspect_local_stock_pack`](../src/local_ai_hub/selected_stock_packs.py#L409),
  and the V2 composition boundary is
  [`compose_stock_release_candidate`](../src/local_ai_hub/selected_stock_packs.py#L425).
- [`preprocessing_speculative_presets.py`](../src/local_ai_hub/preprocessing_speculative_presets.py#L54)
  pins Qwen and Gemma short/long recipes.
- [`background_gpu.py`](../src/local_ai_hub/background_gpu.py#L153) registers
  the Qwen paired CUDA profile and preserves the missing-owner-receipt hold.
- [`test_selected_stock_packs.py`](../tests/test_selected_stock_packs.py)
  covers the seven source profiles, exact runtime closures, host-bound manifest
  behavior, and the fact that source candidates do not qualify or activate.
- [`nomic_managed_owner.py`](../src/local_ai_hub/nomic_managed_owner.py#L318)
  shows the current CUDA0-owned launch boundary for Nomic.
