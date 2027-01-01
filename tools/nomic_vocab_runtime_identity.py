"""Read-only, source-level identity checks for the Nomic vocab preflight.

No native imports or model execution. A successful snapshot is not a retained
file lease, ABI check, or permission to load the model.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from tools.nomic_vocab_preflight import CORE, CUDA_MANIFEST_SHA, ENGINE_SHA, MODEL_SHA


@dataclass(frozen=True)
class Pins:
    model_name: str
    model_bytes: int
    model_sha256: str
    manifest_sha256: str
    engine_sha256: str
    core: dict[str, list]
    runtime_files: int
    runtime_bytes: int


PRODUCTION_PINS = Pins(
    "nomic-embed-text-v2-moe.Q5_K_M.gguf", 370828256, MODEL_SHA,
    CUDA_MANIFEST_SHA, ENGINE_SHA, CORE, 27, 835303248,
)


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _stamp(st):
    # Windows path and handle stat may expose different ctime semantics.
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _ordinary(path: Path, directory=False):
    st = path.lstat()
    _require(not stat.S_ISLNK(st.st_mode)
             and not (getattr(st, "st_file_attributes", 0) & 0x400)
             and (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)),
             "nonordinary path")
    _require(path.resolve(strict=True) == path, "redirected path")
    return st


def _absolute(path):
    path = Path(path)
    _require(path.is_absolute() and ".." not in path.parts, "absolute ordinary path required")
    for parent in path.parents:
        _ordinary(parent, directory=True)
    return path


def _file(path, size, sha, *, capture=False):
    path = _absolute(path)
    before = _ordinary(path)
    _require(before.st_size == size, "file size mismatch")
    h = hashlib.sha256()
    data = bytearray() if capture else None
    with path.open("rb") as stream:
        _require(_stamp(os.fstat(stream.fileno())) == _stamp(before), "file changed on open")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
            if data is not None:
                data.extend(chunk)
        _require(_stamp(os.fstat(stream.fileno())) == _stamp(before), "file changed during read")
    _require(_stamp(_ordinary(path)) == _stamp(before), "file changed after read")
    _require(h.hexdigest() == sha, "file digest mismatch")
    return bytes(data) if data is not None else None


def _strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            _require(key not in result, "duplicate manifest key")
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("nonfinite manifest value")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def verify_runtime_identity(*, model_path, manifest_path, runtime_root, pins=PRODUCTION_PINS):
    """Hash explicit ordinary paths against pinned manifest and core identities.

    Inject pins only for isolated tests. No DLL imports, model loading or writes.
    Files may change after return; a future loader needs its own retained fence.
    """
    model = _absolute(model_path)
    manifest = _absolute(manifest_path)
    root = _absolute(runtime_root)
    _ordinary(root, directory=True)
    _require(model.name == pins.model_name, "model name mismatch")
    mst = _ordinary(manifest)
    _require(0 < mst.st_size <= 1024 * 1024, "manifest size out of bounds")
    raw = _file(manifest, mst.st_size, pins.manifest_sha256, capture=True)
    data = _strict_json(raw)
    _require(type(data) is dict and type(data.get("root")) is str
             and Path(data["root"]) == root and type(data.get("files")) is list
             and len(data["files"]) == pins.runtime_files, "manifest root or roster mismatch")
    rows = {}
    for row in data["files"]:
        _require(type(row) is dict and set(row) == {"name", "bytes", "sha256", "stable"},
                 "manifest row shape")
        name, size, sha = row["name"], row["bytes"], row["sha256"]
        _require(type(name) is str and re.fullmatch(r"[a-zA-Z0-9._-]+", name)
                 and name not in (".", "..") and name.casefold() not in rows
                 and type(size) is int and size > 0 and row["stable"] is True
                 and type(sha) is str and re.fullmatch(r"[0-9a-f]{64}", sha),
                 "manifest row invalid")
        rows[name.casefold()] = row
    _require(sum(row["bytes"] for row in rows.values()) == pins.runtime_bytes,
             "runtime size mismatch")
    _require("llama-server.exe" in rows
             and rows["llama-server.exe"]["sha256"] == pins.engine_sha256, "engine mismatch")
    for name, (size, sha) in pins.core.items():
        row = rows.get(name.casefold())
        _require(row is not None and (row["bytes"], row["sha256"]) == (size, sha),
                 "core pin mismatch")

    def check_roster():
        _ordinary(root, directory=True)
        _require({p.name for p in root.iterdir()} == {r["name"] for r in rows.values()},
                 "runtime roster mismatch")
        for row in rows.values():
            _require(_ordinary(root / row["name"]).st_size == row["bytes"],
                     "runtime file size mismatch")

    check_roster()
    for row in rows.values():
        _file(root / row["name"], row["bytes"], row["sha256"])
    _file(model, pins.model_bytes, pins.model_sha256)
    check_roster()
    return {
        "model_sha256": pins.model_sha256,
        "manifest_sha256": pins.manifest_sha256,
        "engine_sha256": pins.engine_sha256,
        "runtime_files_verified": len(rows),
        "core_files_verified": len(pins.core),
        "snapshot_only": True,
    }
