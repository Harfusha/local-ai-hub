# Offline Nomic Q5 conversion

The conversion adapter accepts a completed local Nomic training run and pinned
operator-provided conversion tools. It creates a new candidate under
`C:/AI/models`. It never downloads, publishes, qualifies or activates a model.
The installed converter and quantizer must actually support the checkpoint
architecture. This has not been established by the synthetic tests.

Run from the checkout only after obtaining a CPU conversion slot.

```powershell
python -m tools.model_training.convert_nomic_q5 --checkpoint <absolute-final_model-directory> --output <new-absolute-directory> --toolchain <local-json> --confirm-cpu-conversion
```

The toolchain JSON has exactly `python`, `converter`, `quantizer`,
`architecture` and `converter_source_sha256`. Each tool is an object containing its absolute `path` and
lowercase `sha256`. The converter is the pinned local
`convert_hf_to_gguf.py` and the quantizer is the pinned local
`llama-quantize`. The architecture must be `nomic-bert-moe`. Obtain the
source-tree fingerprint from the local converter checkout with

```powershell
python -m tools.model_training.convert_nomic_q5 --fingerprint-converter <absolute-convert_hf_to_gguf.py>
```

This fingerprints the entry script and the `conversion` and `gguf-py/gguf`
trees, excluding bytecode caches. Pin the Python environment and installed
dependencies separately. The fingerprint alone does not establish support
for the actual checkpoint. The adapter checks the checkpoint against its adjacent
`training_receipt.json`, checks tool hashes, and checks GGUF architecture,
768-dimensional metadata, tensor offsets and Q5_K tensor presence. The output
receipt records tool hashes without local paths.

The adapter disables CUDA visibility and requests offline operation. Its
programmatic interface requires an admission callback; the CLI confirmation
records operator intent and does not acquire a shared scheduler lease. Failed
conversions preserve their incomplete directory for inspection. Successful
conversion removes only its own intermediate F16 file. The resulting Q5
candidate still needs runtime compatibility, 256D retrieval-quality, latency
and memory qualification against the baseline before any activation.
