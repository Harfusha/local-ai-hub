# GGUF tensor inspection

Exporters inspect the GGUF header and tensor table before publishing a local
candidate directory. They reject unsupported layouts, truncated data and
unexpected types in named decoder projections. The inspection is recorded in
the export manifest.

```powershell
python -m tools.model_training.gguf_inspect <model.gguf> --target Q5_K_M
```

Supported targets are `Q4_0`, `Q4_K_M` and `Q5_K_M`. The `*_K_M` checks allow
the corresponding K quantization and Q6_K in named projections. They do not
prove the exact quantizer recipe or that every tensor uses that type. Inspect
the complete type counts and retain the quantizer identity. Unknown GGUF types
and split files require a separate verifier.

This structural check does not establish model identity, numerical parity,
QAT effectiveness, runtime compatibility or quality. Those require pinned
artifact provenance and actual runtime qualification.
