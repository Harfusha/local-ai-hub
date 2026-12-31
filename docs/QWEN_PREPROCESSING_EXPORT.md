# Qwen preprocessing export

`python -m tools.model_training.export_qwen_preprocessing --help` lists the
required local paths and hashes. The default verifies the inputs and prints a
plan. `--execute` performs a CPU BF16 LoRA merge, local llama.cpp conversion and
Q4_K_M quantization. Obtain operator authorization and sufficient RAM/disk first.
All model inputs and outputs must live under `C:/AI/models`.

The training receipt must bind the adapter hashes and exact run manifest. Supply
the pinned base snapshot digest and the complete `artifact_sha256_map` JSON for
the adapter. The run manifest identifies the required sidecar names and hashes.
The converter and quantizer must already be installed and support this Qwen
architecture. Offline loading is enforced for the merge. No downloads are made.

Export copies the declared sidecars and records checksums. GGUF magic does not
prove runtime compatibility. DFlash2 acceptance and output quality must be
measured again against the merged weights before qualification. The export never
activates a candidate. Gemma QAT requires a separate QAT-compatible recipe and
exporter; this Q4 conversion cannot produce QAT weights.
