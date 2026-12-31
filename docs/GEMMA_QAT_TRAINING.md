# Gemma E2B QAT preprocessing

`register_gemma_qat_trainer` registers `preprocessing_gemma_qat` with the shared
training orchestrator. Supply the GPU owner's admission callback. Queue an
immutable run manifest and approved pipeline manifest using their exact hashes.
The run identifies the local base snapshot, its revision and tree digest,
`gemma4-e2b`, `QAT-Q4_0`, and the explicit training settings. `data_class` must
distinguish `synthetic-fixture` from `operator-reviewed-local`.

The trainer freezes the base and learns low-rank updates in the text decoder.
Its forward pass simulates GGML Q4_0 block rounding on the merged weight. It
keeps train/dev/test groups separate and uses only train and dev during fitting.
Epoch checkpoints contain adapter, optimizer and RNG state. An explicit resume
must use the latest checkpoint and the same run identity. Final results are
written under `result/adapter` and `result/training_receipt.json`.

`python -m tools.model_training.export_gemma_qat --help` describes offline
export. It defaults to a plan. `--execute` merges the adapter on CPU and invokes
locally pinned llama.cpp tools. Supply the required sidecar hashes. Keep model
files under `C:/AI/models`. Supply `--converter-source-sha256` in addition
to the converter entry and quantizer hashes. Obtain the source fingerprint with
`python -m tools.model_training.export_nomic_q5 --fingerprint-converter <absolute-convert_hf_to_gguf.py>`.
The export verifier rejects manifests without this source identity.

Google's [QAT guide](https://github.com/google-gemma/docs/blob/main/docs/tuning/scaling.md)
describes a TorchAO recipe with a different packed representation. This path
uses the [GGML Q4_0 convention](https://github.com/ggml-org/llama.cpp/blob/master/gguf-py/gguf/quants.py)
for simulation. Verify actual exported tensor types, numerical parity, quality,
memory and supported hardware before qualification. The CPU fixture tests do
not establish Gemma runtime compatibility or production quality. No automatic
activation or downloads occur.
