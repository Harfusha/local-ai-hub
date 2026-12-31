# Preprocessing epoch checkpoints

For `preprocessing_sft`, set `training.epoch_checkpoints` to `true` in the
run manifest. Use an authorized local base snapshot and an output directory
under `C:/AI/models`. Obtain the GPU owner's admission before running training.
The trainer saves an immutable checkpoint after each completed epoch under
`<output_dir>/.checkpoints/epoch-000001`. Checkpoints include the LoRA adapter,
optimizer, scaler, CPU/CUDA RNG state, metrics and a file inventory.

Resume explicitly with the same manifest and the latest complete checkpoint.
The output directory must contain only `.checkpoints` when resuming.

```powershell
python -m tools.model_training.cli train --manifest <run.json> --resume-from <checkpoint_directory>
```

The trainer checks manifest, dataset, base snapshot, runtime and checkpoint
identities. It refuses altered files and never overwrites an existing epoch.
The base snapshot is hashed on each run, which can take time. A crash during
final adapter export may leave files outside `.checkpoints`; inspect and preserve
them before choosing a recovery location. Epoch resume does not guarantee
bitwise reproducibility across different GPU kernels or library versions.
Deployment export and model qualification remain separate gates.
