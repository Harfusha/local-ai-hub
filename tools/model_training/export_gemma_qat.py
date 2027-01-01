"""Offline export of a bound Gemma Q4_0-aware adapter. Never activates."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .artifact_identity import sha256_file
from .gguf_inspect import verify_gguf_quantization
from .epoch_checkpoint import base_snapshot_digest
from .export_nomic_q5 import MODEL_STORE, _pinned, _within, converter_source_digest
from .export_qwen_preprocessing import _check_gguf


def _merge_gemma(base: Path, adapter: Path, destination: Path) -> None:
    import torch
    import transformers
    from .gemma_qat import GemmaQATSession
    from .train import _model_class_for_architectures

    config = transformers.AutoConfig.from_pretrained(str(base), local_files_only=True, trust_remote_code=False)
    cls = _model_class_for_architectures(transformers, config.architectures, task_type="preprocessing_sft")
    if cls is not getattr(transformers, "Gemma4ForConditionalGeneration", None):
        raise ValueError("base is not Gemma 4")
    qat_config = json.loads((adapter / "qat_config.json").read_text(encoding="utf-8"))
    model = cls.from_pretrained(str(base), local_files_only=True, trust_remote_code=False, dtype=torch.bfloat16,
                                device_map={"": "cpu"}, use_safetensors=True)
    session = GemmaQATSession(model, rank=qat_config["rank"], alpha=qat_config["alpha"])
    session.load_adapter(adapter)
    session.merge_for_export()
    model.save_pretrained(destination, safe_serialization=True)
    processor = transformers.AutoProcessor.from_pretrained(str(base), local_files_only=True, trust_remote_code=False)
    processor.save_pretrained(destination)


def export_gemma_qat(*, base: Path, adapter: Path, receipt: Path, receipt_sha256: str,
                     converter: Path, converter_sha256: str, converter_source_sha256: str, quantizer: Path, quantizer_sha256: str,
                     sidecars: Path, sidecar_hashes: dict[str, str], output: Path,
                     execute: bool = False, model_store: Path = MODEL_STORE) -> dict:
    base, adapter, receipt, sidecars, output = (_within(p, model_store) for p in (base, adapter, receipt, sidecars, output))
    protected = (base, adapter, sidecars) + ((receipt.parent,) if receipt.parent != model_store.resolve() else ())
    if output.exists() or any(output.is_relative_to(p) for p in protected):
        raise ValueError("output must be new and separate from source artifacts")
    _pinned(receipt, receipt_sha256)
    record = json.loads(receipt.read_text(encoding="utf-8"))
    if (not isinstance(record, dict) or not isinstance(record.get("identity"), dict)
            or record.get("schema") != "gemma_q4_0_qat_training.v1"
            or record.get("qualified") is not False or record.get("activated") is not False
            or record.get("identity", {}).get("base_model") != "google/gemma-4-E2B-it"):
        raise ValueError("receipt is not an inactive Gemma QAT run")
    identity = record["identity"]
    from .teacher_evidence_identity import validate_teacher_evidence_identity

    evidence = validate_teacher_evidence_identity(identity.get("teacher_evidence_identity"), identity.get("data_class"))
    if base_snapshot_digest(base) != identity.get("base_sha256"):
        raise ValueError("base snapshot differs from training receipt")
    _pinned(adapter / "qat_adapter.safetensors", record.get("adapter_sha256", ""))
    _pinned(adapter / "qat_config.json", record.get("adapter_config_sha256", ""))
    if not isinstance(sidecar_hashes, dict) or not sidecar_hashes:
        raise ValueError("exact sidecar identities are required")
    for name, digest in sidecar_hashes.items():
        if not isinstance(name, str) or not name or Path(name).name != name or "\\" in name:
            raise ValueError("invalid sidecar name")
        if (sidecars / name).resolve() != sidecars / name:
            raise ValueError("linked sidecar is not allowed")
        _pinned(sidecars / name, digest)
    _pinned(converter, converter_sha256)
    _pinned(quantizer, quantizer_sha256)
    if converter_source_digest(converter) != converter_source_sha256:
        raise ValueError("converter source identity changed")
    manifest = {"schema": "gemma_qat_q4_export.v1", "training_receipt_sha256": receipt_sha256,
                "base_revision": identity.get("base_revision"), "base_sha256": identity["base_sha256"],
                "data_class": identity.get("data_class"), "teacher_evidence_identity": evidence,
                "adapter_sha256": record["adapter_sha256"], "adapter_config_sha256": record["adapter_config_sha256"],
                "converter_sha256": converter_sha256, "converter_source_sha256": converter_source_sha256,
                "quantizer_sha256": quantizer_sha256,
                "sidecars": sidecar_hashes, "requested_quantization": "Q4_0", "quantization_verified": False,
                "qualified": False, "activated": False}
    if not execute:
        return {**manifest, "status": "planned"}
    output.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "CUDA_VISIBLE_DEVICES": ""}
    with tempfile.TemporaryDirectory(prefix="gemma-export-", dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        merged, intermediate, payload = work / "merged", work / "model-bf16.gguf", work / "payload"
        env.update(PYTHONNOUSERSITE="1", PYTHONPATH=str(converter.parent / "gguf-py"),
                   PYTHONPYCACHEPREFIX=str(work / "pycache"))
        payload.mkdir()
        _merge_gemma(base, adapter, merged)
        subprocess.run([sys.executable, str(converter.resolve()), str(merged), "--outfile", str(intermediate),
                        "--outtype", "bf16"], check=True, env=env)
        _check_gguf(intermediate)
        model = payload / "model-Q4_0.gguf"
        subprocess.run([str(quantizer.resolve()), str(intermediate), str(model), "Q4_0"], check=True, env=env)
        _check_gguf(model)
        _pinned(converter, converter_sha256)
        _pinned(quantizer, quantizer_sha256)
        if converter_source_digest(converter) != converter_source_sha256:
            raise ValueError("converter source identity changed during export")
        inspection = verify_gguf_quantization(model, "Q4_0")
        (payload / "sidecars").mkdir()
        for name, digest in sidecar_hashes.items():
            shutil.copyfile(sidecars / name, payload / "sidecars" / name)
            _pinned(payload / "sidecars" / name, digest)
        manifest.update(status="exported_unqualified", gguf_sha256=sha256_file(model), gguf_bytes=model.stat().st_size,
                        tensor_inspection=inspection)
        (payload / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if output.exists():
            raise FileExistsError(output)
        payload.rename(output)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "adapter", "receipt", "converter", "quantizer", "sidecars", "output", "sidecar-hashes"):
        parser.add_argument("--" + key, required=True, type=Path)
    for key in ("receipt-sha256", "converter-sha256", "converter-source-sha256", "quantizer-sha256"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--execute", action="store_true")
    args = vars(parser.parse_args())
    args["sidecar_hashes"] = json.loads(args["sidecar_hashes"].read_text(encoding="utf-8"))
    print(json.dumps(export_gemma_qat(**args), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
