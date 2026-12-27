"""Explicit Basalt reference provisioning; never loads a model or changes Hub routing.

This worker is separate from the installer review until its prerequisites and
failure semantics are integrated. It accepts only the pinned registry candidate.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Any
import zipfile

from .basalt_distribution import registered_basalt_install_candidate
from .basalt_identity import prepare_basalt_identity_receipt, valid_basalt_file_receipt, verify_basalt_file
from .llama_cpp_runtime import LlamaCppManagedRuntime, MAX_EXTRACTED_BYTES
from .process_utils import atomic_write_file, managed_process_lock, run_hidden


_DISK_RESERVE_BYTES = 10 * 1024**3  # Native doctor's recommended free space after provisioning.
_PROCESS_OUTPUT_BYTES = 1_000_000
_RUNTIME_MARKER = ".hub-basalt-release.json"


def _absolute_local(path: Path, *, exists: bool = False, directory: bool = False) -> Path:
    if not path.is_absolute():
        raise ValueError("Basalt provisioning requires explicit absolute local paths")
    path = Path(os.path.abspath(path))
    # Never follow a user-supplied junction/link to an unexpected write target.
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Basalt provisioning paths must not contain links or junctions")
    if exists and not (path.is_dir() if directory else path.is_file()):
        raise ValueError("A required local Basalt provisioning prerequisite is missing")
    return path


def _space(path: Path, additional: int, reserve: int) -> None:
    if shutil.disk_usage(path).free < additional + reserve:
        raise RuntimeError("Insufficient disk space for Basalt provisioning and reserve")


def _read_receipt(path: Path) -> dict[str, Any]:
    try:
        _absolute_local(path)
        if not path.is_file() or path.stat().st_size > 256 * 1024:
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _verified_artifact(path: Path, asset: dict[str, Any], receipt: Any, *, allow_download: bool, reserve: int) -> dict[str, Any]:
    path = _absolute_local(path)
    if path.exists():
        if not path.is_file() or path.stat().st_size != asset["size_bytes"]:
            raise ValueError("Existing Basalt artifact has unexpected size; left unchanged")
    else:
        if not allow_download:
            raise FileNotFoundError("Exact Basalt artifact missing; downloads are disabled")
        path.parent.mkdir(parents=True, exist_ok=True)
        _space(path.parent, asset["size_bytes"], reserve)
        # The existing helper verifies the streaming transfer. Use a uniquely
        # owned directory so interrupted cleanup cannot delete another .part.
        with tempfile.TemporaryDirectory(prefix=".basalt-download-", dir=path.parent) as temp:
            downloaded = Path(temp) / path.name
            LlamaCppManagedRuntime._download(asset["url"], downloaded, asset["sha256"], asset["size_bytes"], timeout=60)
            if downloaded.stat().st_size != asset["size_bytes"]:
                raise ValueError("Downloaded Basalt artifact has unexpected size")
            # Atomically publish without overwriting an existing file.
            try:
                os.link(downloaded, path)
            except OSError:
                if os.name != "nt":
                    raise
                # Windows rename also fails rather than replacing an existing target.
                downloaded.rename(path)
    if valid_basalt_file_receipt(path, receipt) and receipt["sha256"] == asset["sha256"]:
        return receipt
    return verify_basalt_file(path, expected_sha256=asset["sha256"])


def _archive_members(archive: Path, prefix: str) -> tuple[list[tuple[str, int]], int]:
    entries: list[tuple[str, int]] = []
    seen: set[str] = set()
    expanded = 0
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            normalized = item.filename.replace("\\", "/")
            parts = PurePosixPath(normalized).parts
            raw_parts = normalized.rstrip("/").split("/")
            if (not parts or parts[0] != prefix or parts != tuple(raw_parts)
                    or any(part in ("", ".", "..") or part.endswith((".", " "))
                           or re.search(r'[<>:"|?*\x00-\x1f]', part)
                           or part.split(".", 1)[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}
                           for part in raw_parts)):
                raise ValueError("Unsafe Basalt archive member path")
            folded = "/".join(parts).casefold()
            if folded in seen:
                raise ValueError("Duplicate Windows Basalt archive member")
            seen.add(folded)
            mode = (item.external_attr >> 16) & 0o170000
            if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValueError("Special files are not allowed in Basalt archives")
            expanded += item.file_size
            if expanded > MAX_EXTRACTED_BYTES:
                raise ValueError("Basalt archive exceeds safe extraction size")
            if not item.is_dir():
                if len(parts) < 2 or parts[1] == ".venv":
                    raise ValueError("Unexpected archive root or bundled environment")
                entries.append((item.filename, item.file_size))
    return entries, expanded


def _digest(handle: Any) -> str:
    value = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        value.update(chunk)
    return value.hexdigest()


def _runtime_tree(archive: Path, root: Path, runtime: dict[str, Any], reserve: int) -> Path:
    prefix = runtime["archive"].removesuffix(".zip")
    entries, expanded = _archive_members(archive, prefix)
    marker = root / _RUNTIME_MARKER
    if root.exists():
        if _read_receipt(marker) != {"schema": "hub-basalt-release/1", "archive_sha256": runtime["sha256"]}:
            raise ValueError("Existing Basalt runtime has no exact owned release marker; left unchanged")
        # Explicit provisioning/repair only: verify release sources including
        # uv.lock and templates against the immutable verified archive. Do not
        # execute a previously modified release or extra sibling DLL/module.
        expected = {PurePosixPath(name.replace("\\", "/")).parts[1:] for name, _ in entries}
        expected.add((_RUNTIME_MARKER,))
        for parent, directories, files in os.walk(root, followlinks=False):
            base = Path(parent)
            relative = base.relative_to(root).parts
            for directory in directories:
                _absolute_local(base / directory)
            # uv owns the private environment; Python owns its bytecode cache.
            directories[:] = [name for name in directories if name != "__pycache__" and not (not relative and name == ".venv")]
            for name in files:
                _absolute_local(base / name, exists=True)
                if (*relative, name) not in expected:
                    raise ValueError("Existing Basalt release contains unexpected files; left unchanged")
        with zipfile.ZipFile(archive) as bundle:
            for name, size in entries:
                relative = PurePosixPath(name.replace("\\", "/")).parts[1:]
                member = _absolute_local(root.joinpath(*relative), exists=True)
                if member.stat().st_size != size:
                    raise ValueError("Existing Basalt release file differs from archive")
                with member.open("rb") as current, bundle.open(name) as original:
                    if _digest(current) != _digest(original):
                        raise ValueError("Existing Basalt release file differs from archive")
    else:
        _space(root.parent, expanded, reserve)
        with tempfile.TemporaryDirectory(prefix=".basalt-extract-", dir=root.parent) as temp:
            LlamaCppManagedRuntime._extract(archive, Path(temp), "zip")
            stage = Path(temp) / prefix
            verify_basalt_file(stage / runtime["engine_filename"], expected_sha256=runtime["engine_sha256"])
            for required in (stage / "pyproject.toml", stage / "uv.lock"):
                _absolute_local(required, exists=True)
            atomic_write_file(stage / _RUNTIME_MARKER, json.dumps({"schema": "hub-basalt-release/1", "archive_sha256": runtime["sha256"]}))
            if root.exists():
                raise FileExistsError("Basalt runtime destination appeared during staging")
            stage.rename(root)
    return _absolute_local(root / runtime["engine_filename"], exists=True)


def _environment(cuda: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("UV_", "PYTHON", "PIP_", "VIRTUAL_ENV", "CONDA_", "HF_"))
           and not re.search(r"TOKEN|API_KEY", key, re.I)}
    env.update(PATH=str(cuda) + os.pathsep + env.get("PATH", ""),
               CUDA_VISIBLE_DEVICES="0", UV_PYTHON_DOWNLOADS="never", HF_HUB_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", PYTHONNOUSERSITE="1")
    return env


def _run(command: list[str], *, cwd: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess:
    return run_hidden(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                      text=True, timeout=timeout, check=False, max_output_bytes=_PROCESS_OUTPUT_BYTES,
                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _prepare_environment(root: Path, engine: Path, model_dir: Path, *, uv: Path, python: Path,
                         cuda: Path, allow_download: bool, reserve: int) -> tuple[Path, dict[str, Any]]:
    env = _environment(cuda)
    version = _run([str(python), "-I", "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"], cwd=root, env=env, timeout=15)
    if version.returncode or version.stdout.strip() not in {"3.12", "3.13", "3.14"}:
        raise ValueError("Basalt requires an existing Python 3.12–3.14 interpreter")
    _space(root, 0, reserve)
    private = root / ".venv"
    _absolute_local(private)
    sync = [str(uv), "sync", "--frozen", "--no-python-downloads", "--python", str(python)]
    if not allow_download:
        sync.append("--offline")
    # The release's lock file and the exact stable .venv path are preserved.
    if _run(sync, cwd=root, env={**env, "UV_PROJECT_ENVIRONMENT": str(private)}, timeout=900).returncode:
        raise RuntimeError("Basalt frozen private environment provisioning failed")
    interpreter = _absolute_local(private / "Scripts" / "python.exe", exists=True)
    _space(root, 0, reserve)
    result = _run([str(engine), "doctor", "--json", "--models-dir", str(model_dir), "--python", str(interpreter)], cwd=root, env=env, timeout=90)
    try:
        doctor = json.loads(result.stdout)
        checks = doctor["checks"]
        successful = {item["id"] for item in checks if item["status"] == "ok"}
        devices = doctor["gpus"]
        if (result.returncode or doctor.get("schema") != 1 or doctor.get("ok") is not True
                or not {"driver", "gpu", "cublas", "python"} <= successful
                or any(item["status"] == "fail" for item in checks)
                or len(devices) != 1 or devices[0]["arch"] != "12.0"
                or Path(doctor["python"]["executable"]).resolve() != interpreter.resolve()):
            raise ValueError("Native doctor did not confirm the exact Basalt prerequisites")
    except (TypeError, KeyError, ValueError, OSError) as exc:
        raise RuntimeError("Basalt native doctor did not confirm prerequisites; no model loaded") from exc
    return interpreter, {"schema": 1, "ok": True, "checks": {item["id"]: item["status"] for item in checks}}


def validate_basalt_local_prerequisites(*, uv_executable: Path, python_executable: Path,
                                        cuda_dll_dir: Path) -> tuple[Path, Path, Path]:
    """Filesystem-only preflight shared with setup; no interpreter or engine execution."""
    uv = _absolute_local(uv_executable, exists=True)
    python = _absolute_local(python_executable, exists=True)
    cuda = _absolute_local(cuda_dll_dir, exists=True, directory=True)
    for name in ("cublas64_13.dll", "cublasLt64_13.dll"):
        _absolute_local(cuda / name, exists=True)
    return uv, python, cuda


def provision_basalt_reference(hardware: dict[str, Any], *, requested: bool, allow_download: bool,
                               requested_profile: str, models_root: Path, runtime_root: Path,
                               uv_executable: Path, python_executable: Path, cuda_dll_dir: Path,
                               existing_pack: Path | None = None, existing_archive: Path | None = None,
                               disk_reserve_bytes: int = _DISK_RESERVE_BYTES) -> dict[str, Any]:
    """Explicit installation worker; success means provisioned, never qualified.

    ``models_root`` is the chosen centralized models root (e.g. C:/AI/models).
    An explicitly identified existing pack can be reused in place, never copied.
    No broad discovery, driver updates, inference, or configuration writes.
    """
    if requested is not True or type(allow_download) is not bool:
        raise ValueError("Explicit Basalt provisioning opt-in required")
    candidate = registered_basalt_install_candidate(hardware, requested_profile=requested_profile)
    if not candidate:
        raise ValueError("No exact compatible registered Basalt provisioning candidate")
    if type(disk_reserve_bytes) is not int or disk_reserve_bytes < 0:
        raise ValueError("Invalid disk reserve")
    runtime, pack = candidate["runtime"], candidate["pack"]
    uv, python, cuda = validate_basalt_local_prerequisites(uv_executable=uv_executable,
        python_executable=python_executable, cuda_dll_dir=cuda_dll_dir)
    root = _absolute_local(runtime_root) / "basalt-v0.11.0-windows-x64"
    archive = _absolute_local(existing_archive) if existing_archive is not None else root.parent / runtime["archive"]
    if archive.name != runtime["archive"] or (existing_archive is not None and not archive.is_file()):
        raise ValueError("Explicit existing Basalt archive must match the pinned filename")
    model_dir = _absolute_local(models_root) / "basalt"
    model = _absolute_local(existing_pack) if existing_pack is not None else model_dir / pack["filename"]
    if model.name != pack["filename"] or (existing_pack is not None and not model.is_file()):
        raise ValueError("Explicit existing Basalt pack must match the pinned filename")
    if not allow_download and (not archive.is_file() or not model.is_file()):
        raise FileNotFoundError("Exact Basalt artifacts missing; downloads are disabled")
    # Check all concrete destinations before writing anything.
    for path in (root, archive, model, model_dir, root.parent / ".basalt-provision.lock"):
        _absolute_local(path)
    root.parent.mkdir(parents=True, exist_ok=True)
    model.parent.mkdir(parents=True, exist_ok=True)
    model_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = root.parent / "basalt-stq3-provision.json"
    identity_path = root.parent / "basalt-stq3-identity.json"
    for path in (receipt_path, identity_path, model_dir / ".basalt-provision.lock"):
        _absolute_local(path)
    with managed_process_lock(model_dir / ".basalt-provision.lock") as model_locked, managed_process_lock(root.parent / ".basalt-provision.lock") as runtime_locked:
        if not model_locked or not runtime_locked:
            raise RuntimeError("Another Basalt provisioning operation owns this location")
        prior = _read_receipt(receipt_path)
        prior_identity = _read_receipt(identity_path)
        if ((receipt_path.exists() and prior.get("schema") != "hub-basalt-provision/1")
                or (identity_path.exists() and prior_identity.get("schema") != "basalt-execution-proof/1")):
            raise ValueError("Existing Basalt receipt is not owned by this provisioning format; left unchanged")
        archive_receipt = _verified_artifact(archive, runtime, prior.get("archive"), allow_download=allow_download, reserve=disk_reserve_bytes)
        engine = _runtime_tree(archive, root, runtime, disk_reserve_bytes)
        if not valid_basalt_file_receipt(archive, archive_receipt):
            raise ValueError("Basalt archive identity changed during extraction")
        engine_receipt = prior_identity.get("engine")
        if not valid_basalt_file_receipt(engine, engine_receipt) or engine_receipt["sha256"] != runtime["engine_sha256"]:
            engine_receipt = verify_basalt_file(engine, expected_sha256=runtime["engine_sha256"])
        interpreter, doctor = _prepare_environment(root, engine, model.parent, uv=uv, python=python, cuda=cuda,
                                                    allow_download=allow_download, reserve=disk_reserve_bytes)
        # Follow official install order: successful prerequisites before large
        # pack download. An existing exact pack is verified/reused in place.
        pack_receipt = _verified_artifact(model, pack, prior_identity.get("pack"), allow_download=allow_download, reserve=disk_reserve_bytes)
        proof = prepare_basalt_identity_receipt(model, engine, runtime_version=runtime["version"],
            pack_receipt=pack_receipt, engine_receipt=engine_receipt,
            renderer_receipts=prior_identity.get("renderer"), expected_pack_sha256=pack["sha256"])
        atomic_write_file(identity_path, json.dumps(proof, indent=2))
        report = {"schema": "hub-basalt-provision/1", "status": "provisioned_not_qualified", "provisioned": True,
                  "physically_qualified": False, "auto_activate": False, "archive": archive_receipt,
                  "logical_model": pack["logical_model"], "doctor": doctor,
                  "identity_proof": str(identity_path), "pack": str(model), "executable": str(engine),
                  "python": str(interpreter), "cuda_dll_dir": str(cuda), "reference_settings": candidate["reference_settings"]}
        atomic_write_file(receipt_path, json.dumps(report, indent=2))
        return report
