# Offline Nomic Q5 export

Run from the repository root with an already trained Nomic v2 MoE checkpoint,
its training receipt and locally installed llama.cpp tools. Keep checkpoints and
exports under `C:/AI/models`. No model or tool downloads are performed.

Fingerprint the installed converter source tree first. Retain the returned
hash with the tool revision and independently record the executable hashes.

```powershell
python -m tools.model_training.export_nomic_q5 --fingerprint-converter <convert_hf_to_gguf.py>
python -m tools.model_training.export_nomic_q5 --checkpoint <final_model> --receipt <training_receipt.json> --receipt-sha256 <sha256> --converter <convert_hf_to_gguf.py> --converter-sha256 <sha256> --converter-source-sha256 <source_tree_sha256> --quantizer <llama-quantize.exe> --quantizer-sha256 <sha256> --output <new_export_directory>
```

The default verifies inputs and prints a plan. Add `--execute` only for an
authorized conversion. The converter must support the saved Nomic architecture
and local sidecars. Its dependencies and compatible llama.cpp revision must be
installed and checked separately. Offline environment flags are set for the
child processes. Failed conversion leaves no published export directory.

Verify a completed export against independently retained hashes before passing
it to qualification.

```powershell
python -m tools.model_training.export_nomic_q5 --verify-export <export_directory> --manifest-sha256 <sha256> --checkpoint-tree-sha256 <sha256>
```

The manifest declares the intended 256D slice. GGUF magic and checksums do not
prove quantization, runtime support, prefix parity, embedding quality or CPU/CUDA
performance. Measure these with the actual runtime on each supported profile
before activation. No export command activates or publishes a model.
