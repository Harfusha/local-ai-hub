"""Verify an unqualified local preprocessing export. Never install or activate."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import stat

from .artifact_identity import sha256_file
from .export_nomic_q5 import MODEL_STORE
from .gguf_inspect import verify_gguf_quantization

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_REVISION = re.compile(r"[0-9a-f]{40}\Z")
_TARGETS = {
    "qwen35_4b_q4_dflash2": ("qwen_preprocessing_q4_export.v1", "Q4_K_M", "base_model_revision"),
    "gemma4_e2b_qat_q4": ("gemma_qat_q4_export.v1", "Q4_0", "base_revision"),
}


def _ordinary(path: Path, *, directory: bool = False):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & 0x400 or path.is_symlink()
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise ValueError("linked or non-ordinary export member")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _pin(path: Path, digest: str):
    if type(digest) is not str or not _SHA.fullmatch(digest):
        raise ValueError("exact file digest required")
    before = _ordinary(path)
    if sha256_file(path) != digest or _ordinary(path) != before:
        raise ValueError("export member digest or identity mismatch")
    return before


def verify_preprocessing_export(*, directory: Path, target: str, manifest_sha256: str,
                                training_receipt_sha256: str, model_store: Path = MODEL_STORE) -> dict:
    """Recheck the pinned manifest, GGUF, tensor types and complete sidecar set.

    The runtime owner must still verify identity at launch and hold admission.
    """
    if target not in _TARGETS or type(training_receipt_sha256) is not str or not _SHA.fullmatch(training_receipt_sha256):
        raise ValueError("exact target and training receipt digest required")
    directory, model_store = Path(directory).absolute(), Path(model_store).absolute()
    if (directory.resolve(strict=True) != directory or model_store.resolve(strict=True) != model_store
            or directory == model_store or not directory.is_relative_to(model_store)):
        raise ValueError("export must be inside the model store")
    for path in (directory, *directory.parents):
        _ordinary(path, directory=True)
        if path == model_store:
            break
    schema, quant, revision_key = _TARGETS[target]
    manifest_path = directory / "manifest.json"
    if _ordinary(manifest_path)[2] > 1024 * 1024:
        raise ValueError("export manifest too large")
    manifest_identity = _pin(manifest_path, manifest_sha256)

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate export manifest key")
            result[key] = value
        return result

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"), object_pairs_hook=unique_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    if (type(manifest) is not dict or manifest.get("schema") != schema
            or manifest.get("status") != "exported_unqualified"
            or manifest.get("qualified") is not False or manifest.get("activated") is not False
            or manifest.get("data_class") not in ("synthetic-fixture", "operator-reviewed-local")
            or manifest.get("training_receipt_sha256") != training_receipt_sha256
            or type(manifest.get(revision_key)) is not str or not _REVISION.fullmatch(manifest[revision_key])):
        raise ValueError("export manifest does not match the requested training contract")
    from .teacher_evidence_identity import validate_teacher_evidence_identity

    validate_teacher_evidence_identity(manifest.get("teacher_evidence_identity"), manifest["data_class"])
    base_key = "base_tree_sha256" if target == "qwen35_4b_q4_dflash2" else "base_sha256"
    if any(type(manifest.get(key)) is not str or not _SHA.fullmatch(manifest[key])
           for key in (base_key, "converter_sha256", "converter_source_sha256", "quantizer_sha256")):
        raise ValueError("export provenance identities required")
    if target == "qwen35_4b_q4_dflash2":
        if manifest.get("quantization") != quant or manifest.get("draft_compatibility") != "unverified":
            raise ValueError("invalid Qwen export contract")
    elif manifest.get("requested_quantization") != quant:
        raise ValueError("invalid Gemma export contract")
    model = directory / f"model-{quant}.gguf"
    model_identity = _pin(model, manifest.get("gguf_sha256"))
    if type(manifest.get("gguf_bytes")) is not int or model_identity[2] != manifest["gguf_bytes"]:
        raise ValueError("GGUF size differs from manifest")
    if verify_gguf_quantization(model, quant) != manifest.get("tensor_inspection"):
        raise ValueError("GGUF tensor inspection differs from manifest")
    sidecars = manifest.get("sidecars")
    if type(sidecars) is not dict or not sidecars:
        raise ValueError("sidecar identities required")
    sidecar_dir = directory / "sidecars"
    _ordinary(sidecar_dir, directory=True)
    if {p.name for p in directory.iterdir()} != {"manifest.json", model.name, "sidecars"}:
        raise ValueError("unexpected export members")
    if {p.name for p in sidecar_dir.iterdir()} != set(sidecars):
        raise ValueError("sidecar inventory differs from manifest")
    for name, digest in sidecars.items():
        if (type(name) is not str or not name or Path(name).name != name
                or any(char in name for char in ("/", "\\", ":")) or name in (".", "..")):
            raise ValueError("invalid sidecar name")
        _pin(sidecar_dir / name, digest)
    if _ordinary(model) != model_identity or _ordinary(manifest_path) != manifest_identity:
        raise ValueError("export changed during verification")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--target", choices=_TARGETS, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--training-receipt-sha256", required=True)
    args = parser.parse_args()
    try:
        manifest = verify_preprocessing_export(**vars(args))
        print(json.dumps({"verified": True, "schema": manifest["schema"],
                          "gguf_sha256": manifest["gguf_sha256"], "qualified": False,
                          "activated": False}, sort_keys=True))
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"export verification failed: {exc}\n")


if __name__ == "__main__":
    main()
