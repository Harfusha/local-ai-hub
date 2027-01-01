"""Snapshot and retained file checks for the Nomic vocab preflight.

No inference library imports or model execution. File identity alone does
not verify the ABI, runtime placement or permission to run the carrier.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, BinaryIO, Never

from tools.nomic_vocab_preflight import CORE, CUDA_MANIFEST_SHA, ENGINE_SHA, MODEL_SHA


@dataclass(frozen=True)
class Pins:
    model_name: str
    model_bytes: int
    model_sha256: str
    manifest_sha256: str
    engine_sha256: str
    core: dict[str, list[object]]
    runtime_files: int
    runtime_bytes: int


PRODUCTION_PINS = Pins(
    "nomic-embed-text-v2-moe.Q5_K_M.gguf", 370828256, MODEL_SHA,
    CUDA_MANIFEST_SHA, ENGINE_SHA, CORE, 27, 835303248,
)


def _require(ok: object, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


# The carrier links these functions directly. A forwarded name would move
# execution to an image outside the pinned llama.dll.
REQUIRED_EXPORTS = frozenset({
    b"llama_model_default_params", b"llama_model_load_from_file", b"llama_model_free",
    b"llama_model_get_vocab", b"llama_model_meta_val_str", b"llama_vocab_type",
    b"llama_vocab_n_tokens", b"llama_vocab_bos", b"llama_vocab_eos", b"llama_vocab_pad",
    b"llama_vocab_get_add_bos", b"llama_vocab_get_add_eos", b"llama_tokenize", b"llama_log_set",
})


def verify_core_exports(image: bytes) -> None:
    """Inspect authenticated PE bytes without executing or mapping the DLL."""
    limit = CORE["llama.dll"][0]
    _require(type(limit) is int and type(image) is bytes and 0 < len(image) <= limit, "invalid DLL size")
    try:
        import pefile  # type: ignore[import-untyped]  # Optional PE reader has no type metadata.
    except ImportError as exc:
        raise ValueError("PE inspection unavailable") from exc

    try:
        pe = pefile.PE(data=image, fast_load=True)
        try:
            _require(pe.FILE_HEADER.Machine == 0x8664 and pe.OPTIONAL_HEADER.Magic == 0x20B
                     and pe.FILE_HEADER.Characteristics & 0x2002 == 0x2002, "expected AMD64 DLL")
            pe.parse_data_directories(directories=[0])  # IMAGE_DIRECTORY_ENTRY_EXPORT
            seen = set()
            for symbol in pe.DIRECTORY_ENTRY_EXPORT.symbols:
                if symbol.name not in REQUIRED_EXPORTS:
                    continue
                _require(symbol.name not in seen and symbol.forwarder is None
                         and type(symbol.address) is int and symbol.address > 0, "invalid direct export")
                section = pe.get_section_by_rva(symbol.address)
                _require(section is not None and section.Characteristics & 0x20000000,
                         "nonexecutable export")
                seen.add(symbol.name)
            _require(seen == REQUIRED_EXPORTS, "missing carrier exports")
        finally:
            pe.close()
    except (pefile.PEFormatError, AttributeError, IndexError, TypeError, OverflowError) as exc:
        raise ValueError("invalid carrier PE exports") from exc


# Exact static imports of the four b13584 core images. This cannot attest
# system DLL resolution or dynamic loads in a future carrier process.
_COMMON = {"kernel32.dll", "msvcp140.dll", "vcruntime140.dll"}
_CRT = {"environment", "heap", "runtime", "string"}


def _crt_imports(*extra: str) -> set[str]:
    return {f"api-ms-win-crt-{part}-l1-1-0.dll" for part in _CRT.union(extra)}


_IMPORTS = {
    "llama.dll": _COMMON | {"ggml.dll", "ggml-base.dll", "vcruntime140_1.dll"}
                 | _crt_imports("convert", "filesystem", "locale", "math", "stdio"),
    "ggml.dll": _COMMON | {"ggml-base.dll"} | _crt_imports("locale"),
    "ggml-base.dll": _COMMON | {"libomp.dll"}
                     | _crt_imports("convert", "math", "stdio", "time", "utility"),
    "libomp.dll": {"kernel32.dll", "psapi.dll"},
}


def verify_core_imports(name: str, image: bytes) -> None:
    from tools.nomic_vocab_pe_identity import inspect_pe

    _require(name in _IMPORTS, "unknown core image")
    expected = _IMPORTS[name]
    observed = inspect_pe(image, allowed_imports=expected, require_dll=True)
    _require(set(observed["imports"]) == expected, "incomplete core imports")


def _stamp(st: os.stat_result) -> tuple[int, int, int, int]:
    # Windows path and handle stat may expose different ctime semantics.
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _ordinary(path: Path, directory: bool = False) -> os.stat_result:
    st = path.lstat()
    _require(not stat.S_ISLNK(st.st_mode)
             and not (getattr(st, "st_file_attributes", 0) & 0x400)
             and (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)),
             "nonordinary path")
    _require(path.resolve(strict=True) == path, "redirected path")
    return st


def _absolute(path: Path | str) -> Path:
    path = Path(path)
    _require(path.is_absolute() and ".." not in path.parts, "absolute ordinary path required")
    for parent in path.parents:
        _ordinary(parent, directory=True)
    return path


@contextmanager
def _retained_reader(path: Path) -> Iterator[BinaryIO]:
    """Keep the exact file hashed open for shared reads only on Windows."""
    import _winapi
    import msvcrt

    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT.
    handle = _winapi.CreateFile(str(path), 0x80000000, 1, 0, 3, 0x00200000, 0)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise
    try:
        with os.fdopen(fd, "rb", closefd=False) as stream:
            stamp = _stamp(os.fstat(fd))
            yield stream
            _require(_stamp(os.fstat(fd)) == stamp == _stamp(_ordinary(path)),
                     "retained file identity changed")
    finally:
        os.close(fd)


def _file(path: Path, size: int, sha: str, *, capture: bool = False,
          retained: ExitStack | None = None) -> bytes | None:
    path = _absolute(path)
    before = _ordinary(path)
    _require(before.st_size == size, "file size mismatch")
    h = hashlib.sha256()
    data = bytearray() if capture else None
    reader = (path.open("rb") if retained is None
              else nullcontext(retained.enter_context(_retained_reader(path))))
    with reader as stream:
        _require(_stamp(os.fstat(stream.fileno())) == _stamp(before), "file changed on open")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
            if data is not None:
                data.extend(chunk)
        _require(_stamp(os.fstat(stream.fileno())) == _stamp(before), "file changed during read")
    _require(_stamp(_ordinary(path)) == _stamp(before), "file changed after read")
    _require(h.hexdigest() == sha, "file digest mismatch")
    return bytes(data) if data is not None else None


def _strict_json(raw: bytes) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in items:
            _require(key not in result, "duplicate manifest key")
            result[key] = value
        return result

    def invalid(_: str) -> Never:
        raise ValueError("nonfinite manifest value")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def verify_runtime_identity(*, model_path: Path | str, manifest_path: Path | str,
                            runtime_root: Path | str, pins: Pins = PRODUCTION_PINS) -> dict[str, Any]:
    """Hash explicit ordinary paths against pinned manifest and core identities.

    Inject pins only for isolated tests. No DLL imports, model loading or writes.
    Files may change after return. Use retain_runtime_identity during use.
    """
    return _verify(model_path, manifest_path, runtime_root, pins, retained=None)


@contextmanager
def retain_runtime_identity(*, model_path: Path | str, manifest_path: Path | str,
                            runtime_root: Path | str, pins: Pins = PRODUCTION_PINS) -> Iterator[dict[str, Any]]:
    """Deny ordinary writes and deletion on each verified input during use.

    Only trust a successful scope exit. Recheck the directory on exit because
    open file handles cannot prevent additions. This is not a directory lock
    or a substitute for isolated DLL resolution or resource admission.
    """
    _require(os.name == "nt", "Windows file sharing required")
    with ExitStack() as retained:
        yield _verify(model_path, manifest_path, runtime_root, pins, retained)


def _verify(model_path: Path | str, manifest_path: Path | str, runtime_root: Path | str,
            pins: Pins, retained: ExitStack | None) -> dict[str, Any]:
    model = _absolute(model_path)
    manifest = _absolute(manifest_path)
    root = _absolute(runtime_root)
    _ordinary(root, directory=True)
    _require(model.name == pins.model_name, "model name mismatch")
    mst = _ordinary(manifest)
    _require(0 < mst.st_size <= 1024 * 1024, "manifest size out of bounds")
    raw = _file(manifest, mst.st_size, pins.manifest_sha256, capture=True, retained=retained)
    if raw is None:
        raise ValueError("manifest bytes unavailable")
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

    def check_roster() -> None:
        _ordinary(root, directory=True)
        _require({p.name for p in root.iterdir()} == {r["name"] for r in rows.values()},
                 "runtime roster mismatch")
        for row in rows.values():
            _require(_ordinary(root / row["name"]).st_size == row["bytes"],
                     "runtime file size mismatch")

    check_roster()
    # Inspect exactly the bytes authenticated by _file. Never reopen the
    # pathname for the parser. Synthetic test pins may describe non-PE data.
    export_count = import_images = 0
    for name, row in rows.items():
        inspect = name in pins.core and pins.manifest_sha256 == CUDA_MANIFEST_SHA
        image = _file(root / row["name"], row["bytes"], row["sha256"],
                      capture=inspect, retained=retained)
        if inspect:
            if image is None:
                raise ValueError("core bytes unavailable")
            verify_core_imports(name, image)
            import_images += 1
            if name == "llama.dll":
                verify_core_exports(image)
                export_count = len(REQUIRED_EXPORTS)
    _file(model, pins.model_bytes, pins.model_sha256, retained=retained)
    check_roster()
    if retained is not None:
        retained.callback(check_roster)
    return {
        "model_sha256": pins.model_sha256,
        "manifest_sha256": pins.manifest_sha256,
        "engine_sha256": pins.engine_sha256,
        "runtime_files_verified": len(rows),
        "core_files_verified": len(pins.core),
        "direct_exports_verified": export_count,
        "static_import_images_verified": import_images,
        "snapshot_only": retained is None,
        **({"files_retained": len(rows) + 2} if retained is not None else {}),
    }
