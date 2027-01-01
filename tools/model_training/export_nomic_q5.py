"""Offline, unqualified Nomic checkpoint export. Never downloads or activates models."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import struct
import sys
import tempfile

from tools.model_training.nomic_training_runner import _tree_fingerprint
from tools.model_training.gguf_inspect import verify_gguf_quantization
from tools.model_training.teacher_evidence_identity import validate_teacher_evidence_identity

MODEL_STORE = Path("C:/AI/models")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_REVISION = re.compile(r"[0-9a-f]{40}\Z")


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pinned(path: Path, expected: str) -> None:
    if not isinstance(expected, str) or not _SHA.fullmatch(expected) or not path.is_file() or _sha(path) != expected:
        raise ValueError(f"missing or mismatched pinned file: {path.name}")


def converter_source_digest(entry: Path) -> str:
    """Fingerprint the local llama.cpp converter and its Python source trees."""
    if not entry.is_absolute() or entry.name != "convert_hf_to_gguf.py" or not entry.is_file():
        raise ValueError("absolute local converter entry required")
    root = entry.parent
    files = [entry]
    for directory, required in ((root / "conversion", "bert.py"),
                                (root / "gguf-py" / "gguf", "__init__.py")):
        if not (directory / required).is_file() or directory.resolve() != directory:
            raise ValueError("converter source tree missing or linked")
        for parent, dirs, names in os.walk(directory, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in dirs + names:
                path = Path(parent) / name
                if path.resolve() != path or path.is_symlink():
                    raise ValueError("linked converter source")
            files.extend(Path(parent) / name for name in names if not name.endswith((".pyc", ".pyo")))
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(struct.pack("<Q", len(name)) + name + bytes.fromhex(_sha(path)))
    return digest.hexdigest()


def _within(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()) or resolved == root.resolve():
        raise ValueError("model path must be inside the canonical model store")
    return resolved


def verify_nomic_q5_export(*, directory: Path, manifest_sha256: str,
                           checkpoint_tree_sha256: str, model_store: Path = MODEL_STORE) -> dict:
    """Verify a pinned export before handing it to a separate qualification runner."""
    directory = _within(directory, model_store)
    manifest_path = directory / "manifest.json"
    model_path = directory / "model-Q5_K_M.gguf"
    if any(path.is_symlink() or path.resolve() != path for path in (manifest_path, model_path)):
        raise ValueError("linked export files are not allowed")
    _pinned(manifest_path, manifest_sha256)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or manifest.get("schema") != "nomic_q5_export.v1"
            or manifest.get("status") != "exported_unqualified"
            or manifest.get("base_model") != "nomic-ai/nomic-embed-text-v2-moe"
            or manifest.get("quantization") != "Q5_K_M" or manifest.get("deploy_dimension") != 256
            or manifest.get("qualified") is not False or manifest.get("activated") is not False
            or manifest.get("dimension_verified") is not False
            or not isinstance(manifest.get("converter_source_sha256"), str)
            or not _SHA.fullmatch(manifest["converter_source_sha256"])
            or not _SHA.fullmatch(checkpoint_tree_sha256)
            or manifest.get("checkpoint_tree_sha256") != checkpoint_tree_sha256):
        raise ValueError("export manifest does not match the requested checkpoint contract")
    if "teacher_evidence_identity" not in manifest:
        raise ValueError("export lacks teacher evidence identity")
    validate_teacher_evidence_identity(manifest["teacher_evidence_identity"], manifest.get("data_class"))
    _pinned(model_path, manifest.get("gguf_sha256", ""))
    if model_path.stat().st_size != manifest.get("gguf_bytes"):
        raise ValueError("GGUF size differs from manifest")
    with model_path.open("rb") as stream:
        if stream.read(4) != b"GGUF":
            raise ValueError("export is not GGUF")
    inspection = verify_gguf_quantization(model_path, "Q5_K_M")
    if (inspection["metadata"].get("general.architecture") != "nomic-bert-moe"
            or inspection["metadata"].get("nomic-bert-moe.embedding_length") != 768
            or inspection != manifest.get("tensor_inspection")):
        raise ValueError("GGUF tensor inspection differs from Nomic manifest")
    return manifest


def export_nomic_q5(*, checkpoint: Path, receipt: Path, receipt_sha256: str,
                    converter: Path, converter_sha256: str, quantizer: Path,
                    quantizer_sha256: str, converter_source_sha256: str, output: Path, execute: bool = False,
                    model_store: Path = MODEL_STORE) -> dict:
    checkpoint = _within(checkpoint, model_store)
    receipt = _within(receipt, model_store)
    output = _within(output, model_store)
    if output.exists() or output.is_relative_to(checkpoint) or output.is_relative_to(receipt.parent):
        raise ValueError("output must be new and separate from the training run")
    if not checkpoint.is_dir() or any(p.is_symlink() or p.resolve() != p for p in checkpoint.rglob("*")):
        raise ValueError("checkpoint must be a local directory without linked entries")
    _pinned(receipt, receipt_sha256)
    record = json.loads(receipt.read_text(encoding="utf-8"))
    if (not isinstance(record, dict) or record.get("task_type") != "embedding_nomic_contrastive"
            or record.get("base_model") != "nomic-ai/nomic-embed-text-v2-moe"
            or not isinstance(record.get("base_model_revision"), str)
            or not _REVISION.fullmatch(record["base_model_revision"])
            or record.get("deploy_dimension") != 256 or record.get("activated") is not False):
        raise ValueError("receipt is not an inactive 256D Nomic training run")
    if "teacher_evidence_identity" not in record:
        raise ValueError("training receipt lacks teacher evidence identity")
    evidence_identity = validate_teacher_evidence_identity(record["teacher_evidence_identity"], record.get("data_class"))
    tree_hash, count = _tree_fingerprint(checkpoint)
    if tree_hash != record.get("model_tree_sha256") or count != record.get("model_file_count"):
        raise ValueError("checkpoint differs from training receipt")
    _pinned(converter, converter_sha256)
    _pinned(quantizer, quantizer_sha256)
    if not isinstance(converter_source_sha256, str) or not _SHA.fullmatch(converter_source_sha256):
        raise ValueError("converter source SHA-256 required")
    if converter_source_digest(converter) != converter_source_sha256:
        raise ValueError("converter source identity changed")
    manifest = {
        "schema": "nomic_q5_export.v1", "base_model": record["base_model"],
        "data_class": record["data_class"], "teacher_evidence_identity": evidence_identity,
        "base_model_revision": record["base_model_revision"], "deploy_dimension": 256,
        "dimension_verified": False,
        "checkpoint_tree_sha256": tree_hash, "training_receipt_sha256": receipt_sha256,
        "converter_sha256": converter_sha256, "quantizer_sha256": quantizer_sha256,
        "converter_source_sha256": converter_source_sha256,
        "quantization": "Q5_K_M", "qualified": False, "activated": False,
    }
    if not execute:
        return {**manifest, "status": "planned"}
    output.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
           "CUDA_VISIBLE_DEVICES": "", "PYTHONNOUSERSITE": "1", "PYTHONPATH": str(converter.parent / "gguf-py")}
    with tempfile.TemporaryDirectory(prefix="nomic-export-", dir=output.parent) as temporary:
        work = Path(temporary)
        env["PYTHONPYCACHEPREFIX"] = str(work / "pycache")
        payload = work / "payload"
        payload.mkdir()
        intermediate = work / "model-bf16.gguf"
        target = payload / "model-Q5_K_M.gguf"
        subprocess.run([sys.executable, str(converter.resolve()), str(checkpoint), "--outfile",
                        str(intermediate), "--outtype", "bf16"], check=True, env=env)
        for file in (intermediate,):
            with file.open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    raise ValueError("converter did not produce GGUF")
        subprocess.run([str(quantizer.resolve()), str(intermediate), str(target), "Q5_K_M"],
                       check=True, env=env)
        with target.open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise ValueError("quantizer did not produce GGUF")
        if converter_source_digest(converter) != converter_source_sha256 or _tree_fingerprint(checkpoint) != (tree_hash, count):
            raise ValueError("converter or checkpoint identity changed")
        inspection = verify_gguf_quantization(target, "Q5_K_M")
        if (inspection["metadata"].get("general.architecture") != "nomic-bert-moe"
                or inspection["metadata"].get("nomic-bert-moe.embedding_length") != 768):
            raise ValueError("export is not a 768D Nomic MoE GGUF");
        manifest.update(status="exported_unqualified", gguf_sha256=_sha(target), gguf_bytes=target.stat().st_size,
                        tensor_inspection=inspection)
        (payload / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if output.exists():
            raise FileExistsError(output)
        payload.rename(output)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkpoint", "receipt", "converter", "quantizer", "output"):
        parser.add_argument("--" + name, type=Path)
    for name in ("receipt", "converter", "quantizer"):
        parser.add_argument("--" + name + "-sha256")
    parser.add_argument("--converter-source-sha256")
    parser.add_argument("--fingerprint-converter", type=Path)
    parser.add_argument("--verify-export", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--checkpoint-tree-sha256")
    parser.add_argument("--execute", action="store_true", help="Run local conversion after verification")
    args = vars(parser.parse_args())
    fingerprint = args.pop("fingerprint_converter")
    if fingerprint is not None:
        if any(args.values()):
            parser.error("fingerprinting cannot be combined with export or verification")
        print(converter_source_digest(fingerprint))
        return
    directory = args.pop("verify_export")
    manifest_hash = args.pop("manifest_sha256")
    checkpoint_hash = args.pop("checkpoint_tree_sha256")
    if directory is not None:
        if not manifest_hash or not checkpoint_hash or any(args.values()):
            parser.error("verification requires only --verify-export and both identity hashes")
        result = verify_nomic_q5_export(directory=directory, manifest_sha256=manifest_hash,
                                        checkpoint_tree_sha256=checkpoint_hash)
    else:
        if manifest_hash or checkpoint_hash or any(value is None for key, value in args.items() if key != "execute"):
            parser.error("export requires checkpoint, receipt, converter, quantizer, output and file hashes")
        result = export_nomic_q5(**args)
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
