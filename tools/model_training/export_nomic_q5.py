"""Offline, unqualified Nomic checkpoint export. Never downloads or activates models."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from tools.model_training.nomic_training_runner import _tree_fingerprint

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
    if not _SHA.fullmatch(expected) or not path.is_file() or _sha(path) != expected:
        raise ValueError(f"missing or mismatched pinned file: {path.name}")


def _within(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()) or resolved == root.resolve():
        raise ValueError("model path must be inside the canonical model store")
    return resolved


def export_nomic_q5(*, checkpoint: Path, receipt: Path, receipt_sha256: str,
                    converter: Path, converter_sha256: str, quantizer: Path,
                    quantizer_sha256: str, output: Path, execute: bool = False,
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
    tree_hash, count = _tree_fingerprint(checkpoint)
    if tree_hash != record.get("model_tree_sha256") or count != record.get("model_file_count"):
        raise ValueError("checkpoint differs from training receipt")
    _pinned(converter, converter_sha256)
    _pinned(quantizer, quantizer_sha256)
    manifest = {
        "schema": "nomic_q5_export.v1", "base_model": record["base_model"],
        "base_model_revision": record["base_model_revision"], "deploy_dimension": 256,
        "dimension_verified": False,
        "checkpoint_tree_sha256": tree_hash, "training_receipt_sha256": receipt_sha256,
        "converter_sha256": converter_sha256, "quantizer_sha256": quantizer_sha256,
        "quantization": "Q5_K_M", "qualified": False, "activated": False,
    }
    if not execute:
        return {**manifest, "status": "planned"}
    output.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1"}
    import sys
    with tempfile.TemporaryDirectory(prefix="nomic-export-", dir=output.parent) as temporary:
        work = Path(temporary)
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
        manifest.update(status="exported_unqualified", gguf_sha256=_sha(target), gguf_bytes=target.stat().st_size)
        (payload / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if output.exists():
            raise FileExistsError(output)
        payload.rename(output)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkpoint", "receipt", "converter", "quantizer", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("receipt", "converter", "quantizer"):
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--execute", action="store_true", help="Run local conversion after verification")
    print(json.dumps(export_nomic_q5(**vars(parser.parse_args())), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
