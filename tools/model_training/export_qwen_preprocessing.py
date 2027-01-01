"""Offline Qwen preprocessing LoRA merge and Q4_K_M export. Never activates."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from .artifact_identity import artifact_sha256_map, read_pinned_json, sha256_file
from .gguf_inspect import verify_gguf_quantization
from .epoch_checkpoint import base_snapshot_digest
from .export_nomic_q5 import MODEL_STORE, _pinned, _within, converter_source_digest


def _merge_qwen(base: Path, adapter: Path, destination: Path) -> None:
    import torch
    import transformers
    from peft import PeftModel
    from .train import _model_class_for_architectures

    config = transformers.AutoConfig.from_pretrained(str(base), local_files_only=True, trust_remote_code=False)
    model_class = _model_class_for_architectures(transformers, config.architectures, task_type="preprocessing_sft")
    if model_class is not getattr(transformers, "Qwen3_5ForConditionalGeneration", None):
        raise ValueError("base is not the selected Qwen architecture")
    model = model_class.from_pretrained(str(base), local_files_only=True, trust_remote_code=False,
                                        dtype=torch.bfloat16, device_map={"": "cpu"}, use_safetensors=True)
    model = PeftModel.from_pretrained(model, str(adapter), local_files_only=True)
    merged = model.merge_and_unload(safe_merge=True)
    merged.save_pretrained(destination, safe_serialization=True)
    tokenizer = transformers.AutoTokenizer.from_pretrained(str(adapter), local_files_only=True, trust_remote_code=False)
    tokenizer.save_pretrained(destination)


def export_qwen_preprocessing(*, base: Path, adapter: Path, receipt: Path, receipt_sha256: str,
                              run_manifest: Path, base_tree_sha256: str, adapter_sha256: dict[str, str],
                              sidecars: Path, converter: Path, converter_sha256: str, converter_source_sha256: str, quantizer: Path,
                              quantizer_sha256: str, output: Path, execute: bool = False,
                              model_store: Path = MODEL_STORE) -> dict:
    base, adapter, receipt, sidecars, output = (
        _within(p, model_store) for p in (base, adapter, receipt, sidecars, output)
    )
    if output.exists() or any(output.is_relative_to(p) for p in (base, adapter, sidecars, receipt.parent)):
        raise ValueError("export must use a new directory separate from source artifacts")
    record = read_pinned_json(receipt, receipt_sha256)
    if (not isinstance(record, dict) or record.get("task_type") != "preprocessing_sft"
            or Path(record.get("base_model", "")).resolve() != base
            or Path(record.get("adapter_path", "")).resolve() != adapter
            or not re.fullmatch(r"[0-9a-f]{40}", str(record.get("base_revision", "")))
            or record.get("resolved_model_revision") not in (None, record.get("base_revision"))):
        raise ValueError("receipt does not identify this local preprocessing run")
    run = read_pinned_json(run_manifest, record.get("run_manifest_sha256", ""))
    target = run.get("preprocessing_target", {}) if isinstance(run, dict) else {}
    training = run.get("training") or {} if isinstance(run, dict) else {}
    if not isinstance(training, dict):
        raise ValueError("invalid Qwen training settings")
    data_class = training.get("data_class", run.get("data_class"))
    if data_class not in ("synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("run manifest does not identify the selected Qwen Q4 target")
    from .teacher_evidence_identity import teacher_evidence_identity, validate_teacher_evidence_identity

    evidence = validate_teacher_evidence_identity(record.get("teacher_evidence_identity"), data_class)
    if evidence != teacher_evidence_identity(training.get("teacher_quality"), data_class):
        raise ValueError("Qwen teacher evidence differs from run manifest")
    if (not isinstance(run, dict) or not isinstance(target, dict)
            or run.get("task_type") != "preprocessing_sft" or target.get("model_family") != "qwen3.5-4b"
            or target.get("deployment_quantization") != "Q4_K_M"
            or target.get("base_model_revision") != record["base_revision"]
            or Path(run.get("base_model", "")).resolve() != base
            or data_class not in ("synthetic-fixture", "operator-reviewed-local")
            or ("data_class" in run and run["data_class"] != data_class)):
        raise ValueError("run manifest does not identify the selected Qwen Q4 target")
    declared_trees = [target[key] for key in ("base_snapshot_sha256", "base_tree_sha256") if key in target]
    if not declared_trees or any(tree != base_tree_sha256 for tree in declared_trees):
        raise ValueError("run manifest does not pin the requested base snapshot")
    if base_snapshot_digest(base) != base_tree_sha256:
        raise ValueError("base snapshot differs from pinned identity")
    actual_adapter = artifact_sha256_map(adapter)
    if (actual_adapter != adapter_sha256 or record.get("adapter_sha256") != actual_adapter
            or not {"adapter_model.safetensors", "adapter_config.json"} <= set(actual_adapter)):
        raise ValueError("adapter differs from pinned identity")
    declared = target.get("sidecars")
    if not isinstance(declared, list) or not declared:
        raise ValueError("sidecar identities are required")
    sidecar_hashes = {}
    for item in declared:
        if not isinstance(item, dict) or set(item) != {"name", "sha256"}:
            raise ValueError("invalid sidecar identity")
        name, digest = item["name"], item["sha256"]
        if not isinstance(name, str) or not name or Path(name).name != name or "\\" in name or name in sidecar_hashes:
            raise ValueError("invalid sidecar name")
        path = sidecars / name
        if path.resolve() != path:
            raise ValueError("linked sidecar is not allowed")
        _pinned(path, digest)
        sidecar_hashes[name] = digest
    _pinned(converter, converter_sha256)
    _pinned(quantizer, quantizer_sha256)
    if converter_source_digest(converter) != converter_source_sha256:
        raise ValueError("converter source identity changed")
    manifest = {"schema": "qwen_preprocessing_q4_export.v1", "data_class": data_class,
                "teacher_evidence_identity": evidence,
                "base_model_revision": record["base_revision"],
                "base_tree_sha256": base_tree_sha256, "adapter_sha256": actual_adapter,
                "training_receipt_sha256": receipt_sha256, "run_manifest_sha256": record["run_manifest_sha256"],
                "converter_sha256": converter_sha256, "converter_source_sha256": converter_source_sha256,
                "quantizer_sha256": quantizer_sha256,
                "sidecars": sidecar_hashes, "quantization": "Q4_K_M", "draft_compatibility": "unverified",
                "qualified": False, "activated": False}
    if not execute:
        return {**manifest, "status": "planned"}
    output.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "CUDA_VISIBLE_DEVICES": ""}
    with tempfile.TemporaryDirectory(prefix="qwen-export-", dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        merged, intermediate, payload = work / "merged", work / "model-bf16.gguf", work / "payload"
        env.update(PYTHONNOUSERSITE="1", PYTHONPATH=str(converter.parent / "gguf-py"),
                   PYTHONPYCACHEPREFIX=str(work / "pycache"))
        payload.mkdir()
        _merge_qwen(base, adapter, merged)
        subprocess.run([sys.executable, str(converter.resolve()), str(merged), "--outfile", str(intermediate),
                        "--outtype", "bf16"], check=True, env=env)
        _check_gguf(intermediate)
        target_file = payload / "model-Q4_K_M.gguf"
        subprocess.run([str(quantizer.resolve()), str(intermediate), str(target_file), "Q4_K_M"], check=True, env=env)
        _check_gguf(target_file)
        _pinned(converter, converter_sha256)
        _pinned(quantizer, quantizer_sha256)
        if converter_source_digest(converter) != converter_source_sha256:
            raise ValueError("converter source identity changed during export")
        inspection = verify_gguf_quantization(target_file, "Q4_K_M")
        (payload / "sidecars").mkdir()
        for name in sidecar_hashes:
            shutil.copyfile(sidecars / name, payload / "sidecars" / name)
            _pinned(payload / "sidecars" / name, sidecar_hashes[name])
        manifest.update(status="exported_unqualified", gguf_sha256=sha256_file(target_file),
                        gguf_bytes=target_file.stat().st_size, tensor_inspection=inspection)
        (payload / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if output.exists():
            raise FileExistsError(output)
        payload.rename(output)
    return manifest


def _check_gguf(path: Path) -> None:
    with path.open("rb") as stream:
        if stream.read(4) != b"GGUF":
            raise ValueError("export tool did not produce GGUF")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "adapter", "receipt", "run-manifest", "sidecars", "converter", "quantizer", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    for key in ("receipt-sha256", "base-tree-sha256", "converter-sha256", "converter-source-sha256", "quantizer-sha256"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--adapter-hashes", required=True, type=Path, help="Pinned artifact_sha256_map JSON")
    parser.add_argument("--execute", action="store_true")
    args = vars(parser.parse_args())
    args["adapter_sha256"] = json.loads(args.pop("adapter_hashes").read_text(encoding="utf-8"))
    print(json.dumps(export_qwen_preprocessing(**args), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
