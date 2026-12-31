"""Offline, operator-admitted Nomic checkpoint conversion. Never activates output."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess

from tools.model_training.nomic_training_runner import _tree_fingerprint
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, verify_gguf_artifact

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i",
            6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


def _regular_path(path: Path, root: Path | None = None) -> Path:
    if not path.is_absolute():
        raise ValueError("absolute paths required")
    if root is not None:
        path.relative_to(root)
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("conversion paths cannot traverse links")
    resolved = path.resolve(strict=False)
    if root is not None:
        resolved.relative_to(root.resolve(strict=True))
    return resolved


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _pinned_tool(value: dict) -> Path:
    if not isinstance(value, dict) or set(value) != {"path", "sha256"} or not _SHA.fullmatch(str(value["sha256"])):
        raise ValueError("each conversion tool needs an exact path and SHA-256")
    path = _regular_path(Path(value["path"]))
    if not path.is_file() or _sha(path) != value["sha256"]:
        raise ValueError("conversion tool identity changed")
    return path


def _converter_source_digest(entry: Path) -> str:
    """Fingerprint the local llama.cpp Python converter source trees."""
    entry = _regular_path(entry)
    if entry.name != "convert_hf_to_gguf.py" or not entry.is_file():
        raise ValueError("expected local convert_hf_to_gguf.py")
    root = entry.parent
    files = [entry]
    for directory, required in ((root / "conversion", "bert.py"),
                                (root / "gguf-py" / "gguf", "__init__.py")):
        _regular_path(directory, root)
        if not (directory / required).is_file():
            raise ValueError("converter source tree missing")
        for parent, dirs, names in os.walk(directory, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in dirs:
                _regular_path(Path(parent) / name, root)
            for name in sorted(names):
                if name.endswith((".pyc", ".pyo")):
                    continue
                path = _regular_path(Path(parent) / name, root)
                if not path.is_file():
                    raise ValueError("invalid converter source file")
                files.append(path)
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(struct.pack("<Q", len(name)) + name + bytes.fromhex(_sha(path)))
    return digest.hexdigest()


def _gguf_metadata(path: Path, architecture: str, file_type: int) -> None:
    """Read bounded GGUF v2/v3 metadata; tensor validity still needs runtime qualification."""
    wanted = {"general.architecture", "general.file_type", "general.alignment",
              architecture + ".embedding_length"}
    values = {}
    with path.open("rb") as stream:
        def read(n):
            if n < 0 or stream.tell() + n > 64 * 1024 * 1024:
                raise ValueError("GGUF metadata exceeds inspection limit")
            data = stream.read(n)
            if len(data) != n:
                raise ValueError("truncated GGUF metadata")
            return data

        def number(fmt):
            return struct.unpack("<" + fmt, read(struct.calcsize("<" + fmt)))[0]

        def string():
            size = number("Q")
            if size > 16 * 1024 * 1024:
                raise ValueError("oversized GGUF string")
            return read(size).decode("utf-8")

        def value(kind, depth=0):
            if kind in _SCALARS:
                return number(_SCALARS[kind])
            if kind == 8:
                return string()
            if kind == 9 and depth == 0:
                subtype, count = number("I"), number("Q")
                if count > 2_000_000 or subtype == 9:
                    raise ValueError("invalid GGUF array")
                for _ in range(count):
                    value(subtype, depth + 1)
                return None
            raise ValueError("unsupported GGUF metadata type")

        if read(4) != b"GGUF" or number("I") not in (2, 3):
            raise ValueError("unsupported GGUF header")
        tensors, count = number("Q"), number("Q")
        if not tensors or count > 100_000:
            raise ValueError("invalid GGUF counts")
        seen = set()
        for _ in range(count):
            key = string()
            if key in seen:
                raise ValueError("duplicate GGUF metadata key")
            seen.add(key)
            item = value(number("I"))
            if key in wanted:
                values[key] = item
        if (values.get("general.architecture") != architecture or values.get("general.file_type") != file_type
                or values.get(architecture + ".embedding_length") != 768):
            raise ValueError("GGUF architecture, quantization or embedding length mismatch")
        alignment = values.get("general.alignment", 32)
        if type(alignment) is not int or not 1 <= alignment <= 4096 or alignment & (alignment - 1):
            raise ValueError("invalid GGUF alignment")
        if tensors > 1_000_000:
            raise ValueError("invalid GGUF tensor count")
        offsets, tensor_types = set(), set()
        for _ in range(tensors):
            name, dimensions = string(), number("I")
            if not name or not 1 <= dimensions <= 4:
                raise ValueError("invalid GGUF tensor descriptor")
            if any(number("Q") == 0 for _ in range(dimensions)):
                raise ValueError("invalid GGUF tensor dimensions")
            tensor_types.add(number("I"))
            offset = number("Q")
            if offset % alignment or offset in offsets:
                raise ValueError("invalid GGUF tensor offset")
            offsets.add(offset)
        data_start = (stream.tell() + alignment - 1) // alignment * alignment
        if path.stat().st_size <= data_start + max(offsets):
            raise ValueError("truncated GGUF tensor data")
        if file_type == 17 and 13 not in tensor_types:  # GGML_TYPE_Q5_K
            raise ValueError("GGUF contains no Q5_K tensors")


def convert_nomic_q5(*, model_store: Path, checkpoint: Path, output: Path, tools: dict,
                     admit, run=subprocess.run) -> dict:
    """Convert one completed local training run with pinned, operator-supplied tools."""
    if not callable(admit) or not admit():
        raise PermissionError("explicit CPU conversion admission required")
    root = _regular_path(model_store)
    checkpoint = _regular_path(checkpoint, root)
    output = _regular_path(output, root)
    if output.exists() or output == checkpoint or checkpoint in output.parents:
        raise ValueError("conversion output must be a new separate directory")
    if set(tools) != {"python", "converter", "quantizer", "architecture", "converter_source_sha256"}:
        raise ValueError("exact conversion toolchain required")
    architecture = tools["architecture"]
    if architecture != "nomic-bert-moe":
        raise ValueError("Nomic MoE GGUF architecture required")
    if not _SHA.fullmatch(str(tools["converter_source_sha256"])):
        raise ValueError("converter source SHA-256 required")
    python, converter, quantizer = (_pinned_tool(tools[key]) for key in ("python", "converter", "quantizer"))
    if len({python, converter, quantizer}) != 3:
        raise ValueError("conversion tools must be distinct")
    if _converter_source_digest(converter) != tools["converter_source_sha256"]:
        raise ValueError("converter source identity changed")
    receipt_path = _regular_path(checkpoint.parent / "training_receipt.json", root)
    if receipt_path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("training receipt exceeds size limit")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    for item in checkpoint.rglob("*"):
        _regular_path(item, root)
    digest, count = _tree_fingerprint(checkpoint)
    if (checkpoint.name != "final_model" or receipt.get("task_type") != "embedding_nomic_contrastive"
            or receipt.get("base_model") != NOMIC_V2_MOE_MODEL
            or not re.fullmatch(r"[0-9a-f]{40}", str(receipt.get("base_model_revision")))
            or any(not _SHA.fullmatch(str(receipt.get(key))) for key in
                   ("run_manifest_sha256", "dataset_sha256", "base_snapshot_tree_sha256"))
            or receipt.get("activated") is not False or receipt.get("model_tree_sha256") != digest
            or receipt.get("model_file_count") != count or receipt.get("deploy_dimension") != 256):
        raise ValueError("checkpoint does not match the completed Nomic training receipt")
    partial = output.with_name("." + output.name + ".conversion-incomplete")
    _regular_path(partial, root)
    partial.mkdir(parents=True, exist_ok=False)
    f16, q5 = partial / "model-f16.gguf", partial / "model-Q5_K_M.gguf"
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="",
               PYTHONNOUSERSITE="1", PYTHONPYCACHEPREFIX=str(partial / ".unused-pycache"),
               PYTHONPATH=str(converter.parent / "gguf-py"))
    for command in ([str(python), str(converter), str(checkpoint), "--outfile", str(f16), "--outtype", "f16"],
                    [str(quantizer), str(f16), str(q5), "Q5_K_M"]):
        if not admit():
            raise PermissionError("CPU conversion admission was withdrawn")
        for key in ("python", "converter", "quantizer"):
            _pinned_tool(tools[key])
        if _converter_source_digest(converter) != tools["converter_source_sha256"]:
            raise ValueError("converter source identity changed")
        run(command, check=True, timeout=3600, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        target = f16 if command[0] == str(python) else q5
        _regular_path(target, root)
        _gguf_metadata(target, architecture, 1 if target == f16 else 17)
    if _converter_source_digest(converter) != tools["converter_source_sha256"]:
        raise ValueError("converter source identity changed")
    artifact = verify_gguf_artifact(q5)
    if _tree_fingerprint(checkpoint)[0] != digest:
        raise ValueError("checkpoint changed during conversion")
    result = {"schema": "nomic-q5-conversion-v1", "checkpoint_tree_sha256": digest,
              "training_receipt_sha256": _sha(receipt_path),
              "toolchain": {**{key: tools[key]["sha256"] for key in ("python", "converter", "quantizer")},
                            "architecture": architecture, "converter_source_sha256": tools["converter_source_sha256"]},
              "artifact_sha256": artifact["sha256"], "quantization": "Q5_K_M",
              "embedding_dimension": 768, "deployment_dimension": 256,
              "qualification": "not_assessed", "activated": False}
    (partial / "conversion-receipt.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    f16.unlink()  # Only this conversion's verified intermediate.
    output.parent.mkdir(parents=True, exist_ok=True)
    partial.rename(output)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fingerprint-converter", type=Path)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--toolchain", type=Path)
    parser.add_argument("--confirm-cpu-conversion", action="store_true")
    args = parser.parse_args(argv)
    if args.fingerprint_converter:
        if any((args.checkpoint, args.output, args.toolchain, args.confirm_cpu_conversion)):
            parser.error("fingerprinting cannot be combined with conversion")
        print(_converter_source_digest(args.fingerprint_converter))
        return
    if not all((args.checkpoint, args.output, args.toolchain)):
        parser.error("checkpoint, output and toolchain required")
    if not args.confirm_cpu_conversion:
        parser.error("explicit CPU conversion confirmation required")
    tools = json.loads(args.toolchain.read_text(encoding="utf-8"))
    result = convert_nomic_q5(model_store=Path("C:/AI/models"), checkpoint=args.checkpoint,
                              output=args.output, tools=tools, admit=lambda: args.confirm_cpu_conversion)
    print(json.dumps({key: result[key] for key in ("artifact_sha256", "qualification", "activated")}))


if __name__ == "__main__":
    main()
