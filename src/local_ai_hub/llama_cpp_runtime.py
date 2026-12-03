"""Pinned, state-scoped llama.cpp runtime installer and process manager."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Iterator
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .process_utils import (
    find_listening_pid,
    hidden_run_kwargs,
    pid_alive,
    popen_managed,
    process_executable,
    process_identity as read_process_identity,
    terminate_tree,
)
from .inference_route import required_inference_device
from .llm_context_recovery import recovery_route


class _WindowsImmutableLock:
    """Keep a Windows file or directory from being replaced while it is served."""

    def __init__(self, path: Path, *, directory: bool = False):
        if os.name != "nt":
            raise OSError("immutable managed-model identity requires Windows share locks")
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ]
        create_file.restype = ctypes.c_void_p
        access = 0x80 if directory else 0x80000000  # FILE_READ_ATTRIBUTES / GENERIC_READ
        share = 0x1 | (0x2 if directory else 0)  # FILE_SHARE_READ, plus directory writes
        flags = (0x02000000 if directory else 0) | 0x00200000  # FILE_FLAG_BACKUP_SEMANTICS / OPEN_REPARSE_POINT
        handle = create_file(str(path), access, share, None, 3, flags, None)  # OPEN_EXISTING
        if handle in (None, ctypes.c_void_p(-1).value):
            error = ctypes.get_last_error()
            raise OSError(error, f"Could not lock managed model path: {path}")
        class FileAttributeTagInfo(ctypes.Structure):
            _fields_ = [("FileAttributes", ctypes.c_uint32), ("ReparseTag", ctypes.c_uint32)]

        get_info = kernel32.GetFileInformationByHandleEx
        get_info.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        get_info.restype = ctypes.c_int
        attributes = FileAttributeTagInfo()
        if (not get_info(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes))
                or attributes.FileAttributes & 0x400):  # FILE_ATTRIBUTE_REPARSE_POINT
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = [ctypes.c_void_p]
            close_handle.restype = ctypes.c_int
            close_handle(ctypes.c_void_p(handle))
            error = ctypes.get_last_error()
            raise OSError(error, f"Managed model path is a reparse point or could not be inspected: {path}")
        self._handle = handle
        self.path = path

    @property
    def handle(self) -> int | None:
        return self._handle

    def close(self) -> None:
        handle = getattr(self, "_handle", None)
        if handle is None:
            return
        import ctypes

        close_handle = ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle
        close_handle.argtypes = [ctypes.c_void_p]
        close_handle.restype = ctypes.c_int
        if not close_handle(ctypes.c_void_p(handle)):
            raise OSError(ctypes.get_last_error(), f"Could not release managed model path lock: {self.path}")
        self._handle = None

LLAMA_VERSION = "b10964"
MODEL_REVISION = "38f6bab61d341b23a6c00226f32c0d6148bf9f43"
MODEL_FILENAME = "qwen2.5-coder-1.5b-instruct-q4_k_m.gguf"
MODEL_SHA256 = "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046"
MODEL_URL = (
    "https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/"
    f"{MODEL_REVISION}/{MODEL_FILENAME}?download=true"
)
MAX_MODEL_BYTES = 2_000_000_000
MAX_RUNTIME_BYTES = 2_000_000_000
MAX_EXTRACTED_BYTES = 8_000_000_000
_CPU_VARIANTS_REQUIRING_AVX512_OR_AVX_VNNI = frozenset({
    "ggml-cpu-alderlake.dll",
    "ggml-cpu-cannonlake.dll",
    "ggml-cpu-cascadelake.dll",
    "ggml-cpu-cooperlake.dll",
    "ggml-cpu-icelake.dll",
    "ggml-cpu-sapphirerapids.dll",
    "ggml-cpu-skylakex.dll",
    "ggml-cpu-zen4.dll",
})


def _windows_avx512f_available() -> bool:
    """Return whether Windows enabled AVX-512 state for this process."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        is_feature_present = ctypes.windll.kernel32.IsProcessorFeaturePresent
        is_feature_present.argtypes = [ctypes.c_uint32]
        is_feature_present.restype = ctypes.c_int
        # PF_AVX512F_INSTRUCTIONS_AVAILABLE; checks OS-visible support, not CPUID alone.
        return bool(is_feature_present(41))
    except (AttributeError, OSError, ValueError):
        return False

# Digests are from the official ggml-org/llama.cpp GitHub build attestation
# for b10964 (attestation 47376843).
RUNTIME_ASSETS: dict[tuple[str, str], tuple[str, str, str]] = {
    ("win32", "amd64"): ("llama-b10964-bin-win-cpu-x64.zip", "917f39c076402c421224824607397af20f53625a60defc20e8dd22446bf4c5d7", "zip"),
    ("win32", "arm64"): ("llama-b10964-bin-win-cpu-arm64.zip", "4b6a004b076eea47c318bea35cf1db2ff2bf037738b04645646ae8d7c3159478", "zip"),
    ("darwin", "arm64"): ("llama-b10964-bin-macos-arm64.tar.gz", "033c845c1df9bf945ff37bb193238b40910b2244be3e1e637b2ceb5878f1a6f5", "tar"),
    ("darwin", "x86_64"): ("llama-b10964-bin-macos-x64.tar.gz", "03430a394d0a169a5e6d8f01c09f48cf58eb026af6fc95940a4a528e2e50cf38", "tar"),
    ("linux", "x86_64"): ("llama-b10964-bin-ubuntu-x64.tar.gz", "9abf88aea48a55d0f80edb1ee20220b186848cca0b4e919d71518cfd7ca67443", "tar"),
    ("linux", "aarch64"): ("llama-b10964-bin-ubuntu-arm64.tar.gz", "5f0e9c95d970892e43380f82ebcab960edfd20a1cd0f7abffa13b29fdb924949", "tar"),
}
SYCL_WINDOWS_X64 = (
    "llama-b10964-bin-win-sycl-x64.zip",
    "18820bc29cd38ceb664034acd426a59b3bae3704c580added5fd17dd1ddd632e",
    "zip",
)
CUDA_VERSION = "b12054"
CUDA_WINDOWS_X64 = (
    ("llama-b12054-bin-win-cuda-13.4-x64.zip", "74f8777a14924275e72d3c83d7c7f57f92aeae9e7020dd41b95449236c825ca1", "zip"),
    ("cudart-llama-bin-win-cuda-13.4-x64.zip", "738f8c251ac22b70c3ae6f83a10cf222725df0395246a2cf58f32bdb85fbe668", "zip"),
)


def llama_cpp_managed_selected(config: dict[str, Any]) -> bool:
    ollama = config.get("ollama", {})
    llama = config.get("llama_cpp", {})
    ollama = ollama if isinstance(ollama, dict) else {}
    llama = llama if isinstance(llama, dict) else {}
    return not bool(ollama.get("enabled", False)) and str(llama.get("mode", "auto")).strip().lower() == "on"


def llama_cpp_backend_selection(config: dict[str, Any]) -> str:
    """Return the configured backend policy, independent of current health."""
    ollama = config.get("ollama", {})
    llama = config.get("llama_cpp", {})
    ollama = ollama if isinstance(ollama, dict) else {}
    llama = llama if isinstance(llama, dict) else {}
    mode = str(llama.get("mode", "auto")).strip().lower()
    if bool(ollama.get("enabled", False)):
        if mode == "on" and llama.get("backend") == "cuda" and llama.get("managed_with_ollama") is True:
            return "ollama + llama.cpp (managed)"
        return "ollama"
    if mode == "on":
        return "llama.cpp (managed)"
    if mode == "auto":
        return "llama.cpp (external, auto-detect)"
    return "disabled"


def _runtime_stop_requested(should_stop: Any | None) -> bool:
    if should_stop is None:
        return False
    try:
        return bool(should_stop())
    except Exception:
        return True


class LlamaCppManagedRuntime:
    """Install and supervise the loopback llama-server selected by mode=on."""

    def __init__(self, config: dict[str, Any]):
        self.config = config
        server = config.get("server", {}) if isinstance(config.get("server", {}), dict) else {}
        llama = config.get("llama_cpp", {}) if isinstance(config.get("llama_cpp", {}), dict) else {}
        features = config.get("features", {}) if isinstance(config.get("features", {}), dict) else {}
        model_routes = config.get("models", {}) if isinstance(config.get("models", {}), dict) else {}
        vision_model = model_routes.get("vision")
        self.vision_model_logical = (
            vision_model
            if features.get("local_vision") is True
            and isinstance(vision_model, str)
            and vision_model.strip()
            else None
        )
        configured_state_dir = Path(str(server.get("state_dir", "~/.local-ai-hub/state"))).expanduser()
        self._configured_state_dir_path = Path(os.path.abspath(configured_state_dir))
        self.state_dir = configured_state_dir.resolve()
        self.llama_config = llama
        backend = llama.get("backend", "auto")
        if not isinstance(backend, str) or backend not in {"auto", "cuda"}:
            raise ValueError("llama_cpp.backend must be auto or cuda")
        self.cuda_selected = backend == "cuda"
        runtime_name = f"llama.cpp-{CUDA_VERSION}-cuda" if self.cuda_selected else f"llama.cpp-{LLAMA_VERSION}"
        self.runtime_dir = self.state_dir / "runtime" / runtime_name
        self.model_dir = self.state_dir / "models" / "llama.cpp"
        filename = str(llama.get("managed_model_filename", "hub-qwen-15.gguf")).strip()
        if not filename or Path(filename).name != filename or not filename.lower().endswith(".gguf"):
            raise RuntimeError("llama_cpp.managed_model_filename must be a .gguf filename inside the managed model directory")
        self.model_path = self.model_dir / filename
        custom_digest = llama.get("managed_model_sha256")
        if "managed_model_sha256" in llama and (
            not isinstance(custom_digest, str)
            or len(custom_digest) != 64
            or any(char not in "0123456789abcdef" for char in custom_digest)
        ):
            raise ValueError("llama_cpp.managed_model_sha256 must be a lowercase SHA-256 digest")
        self.managed_model_sha256 = custom_digest
        self.pid_path = self.state_dir / "llama.cpp.managed.pid"
        self.mode_path = self.state_dir / "llama.cpp.managed-mode"
        self.log_path = self.state_dir / "logs" / "llama.cpp-server.log"
        self._lock = threading.RLock()
        self._managed_process: subprocess.Popen[Any] | None = None
        self._managed_process_identity: dict[str, Any] | None = None
        self._managed_device: str | None = None
        self._managed_asset_locks: list[_WindowsImmutableLock] = []
        self._managed_asset_identity: dict[str, str] | None = None
        self._verified_runtime_files: dict[str, str] | None = None
        self._verified_runtime_root: Path | None = None
        self._retry_after = 0.0
        self._last_error = ""
        self._recovery_routes: dict[str, dict[str, Any]] = {}
        self._prepared_recovery_routes: dict[str, dict[str, Any]] = {}
        self._recovery_process: subprocess.Popen[Any] | None = None

    @staticmethod
    def _host_platform() -> tuple[str, str]:
        system = platform.system().lower()
        os_name = "win32" if system == "windows" else "darwin" if system == "darwin" else "linux" if system == "linux" else system
        machine = platform.machine().lower()
        arch = {"amd64": "amd64", "x86_64": "x86_64", "aarch64": "aarch64", "arm64": "arm64"}.get(machine, machine)
        return os_name, arch

    @classmethod
    def runtime_asset(cls, os_name: str | None = None, arch: str | None = None) -> tuple[str, str, str]:
        host = cls._host_platform()
        key = (os_name or host[0], arch or host[1])
        if key not in RUNTIME_ASSETS:
            raise RuntimeError(f"Managed llama.cpp is not supported on {key[0]}/{key[1]}; choose Ollama or configure an external llama.cpp endpoint.")
        if os_name is None and key[0] == "linux":
            try:
                distro = str(platform.freedesktop_os_release().get("ID", "")).lower()
            except (AttributeError, OSError):
                distro = ""
            if distro != "ubuntu":
                raise RuntimeError(f"Managed llama.cpp Linux package requires Ubuntu; found {distro or 'unknown distribution'}. Configure an external endpoint instead.")
        return RUNTIME_ASSETS[key]

    @staticmethod
    def _download(url: str, destination: Path, expected_sha256: str, max_bytes: int, timeout: int) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + ".part")
        digest = hashlib.sha256()
        total = 0
        deadline = time.monotonic() + 1800
        try:
            request = Request(url, headers={"User-Agent": "Local-AI-Hub/4"})
            with urlopen(request, timeout=timeout) as response, partial.open("wb") as output:
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Download exceeded the 1800-second limit: {urlsplit(url).hostname}")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise RuntimeError(f"Download exceeded the {max_bytes}-byte safety limit: {urlsplit(url).hostname}")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if not total or digest.hexdigest().lower() != expected_sha256.lower():
                raise RuntimeError(f"SHA-256 verification failed for {destination.name}; the file was not installed.")
            os.replace(partial, destination)
        finally:
            partial.unlink(missing_ok=True)

    @staticmethod
    def _safe_member(root: Path, name: str) -> Path:
        normalized = name.replace("\\", "/")
        member = PurePosixPath(normalized)
        if not member.parts or member.is_absolute() or any(part in {"", ".", ".."} for part in member.parts) or ":" in member.parts[0]:
            raise RuntimeError(f"Unsafe path in llama.cpp archive: {name}")
        target = root.joinpath(*member.parts).resolve()
        if not target.is_relative_to(root.resolve()):
            raise RuntimeError(f"Archive path escapes the runtime directory: {name}")
        return target

    @classmethod
    def _extract(cls, archive: Path, destination: Path, kind: str) -> None:
        destination.mkdir(parents=True, exist_ok=True)
        expanded = 0
        if kind == "zip":
            with zipfile.ZipFile(archive) as bundle:
                for item in bundle.infolist():
                    expanded += item.file_size
                    if expanded > MAX_EXTRACTED_BYTES:
                        raise RuntimeError("llama.cpp archive exceeded the extraction size limit")
                    target = cls._safe_member(destination, item.filename)
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    mode = (item.external_attr >> 16) & 0xFFFF
                    if mode & 0o170000 == 0o120000:
                        raise RuntimeError(f"Symbolic links are not allowed in llama.cpp archives: {item.filename}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(item) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
                    if mode & 0o111:
                        target.chmod(target.stat().st_mode | 0o111)
            return
        with tarfile.open(archive, "r:gz") as bundle:
            for item in bundle.getmembers():
                expanded += max(0, item.size)
                if expanded > MAX_EXTRACTED_BYTES:
                    raise RuntimeError("llama.cpp archive exceeded the extraction size limit")
                target = cls._safe_member(destination, item.name)
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not item.isfile():
                    raise RuntimeError(f"Links and special files are not allowed in llama.cpp archives: {item.name}")
                source = bundle.extractfile(item)
                if source is None:
                    raise RuntimeError(f"Could not read llama.cpp archive member: {item.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                target.chmod(item.mode & 0o777)

    @classmethod
    def _verified_archive_file_digests(
        cls, archive: Path, expected_archive_sha256: str, kind: str,
    ) -> dict[str, str]:
        """Derive installed-file pins from an independently pinned release archive."""
        if cls._sha256(archive) != expected_archive_sha256:
            raise RuntimeError(f"llama.cpp archive digest mismatch: {archive.name}")
        files: dict[str, str] = {}

        def add(name: str, source: Any) -> None:
            safe = cls._safe_member(Path("C:/lah-verified-release"), name)
            relative = safe.relative_to(Path("C:/lah-verified-release")).as_posix().casefold()
            digest = hashlib.sha256()
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
            files[relative] = digest.hexdigest()

        if kind == "zip":
            with zipfile.ZipFile(archive) as bundle:
                for item in bundle.infolist():
                    if item.is_dir():
                        continue
                    mode = (item.external_attr >> 16) & 0xFFFF
                    if mode & 0o170000 == 0o120000:
                        raise RuntimeError(f"Symbolic links are not allowed in llama.cpp archives: {item.filename}")
                    with bundle.open(item) as source:
                        add(item.filename, source)
            return files
        if kind == "tar":
            with tarfile.open(archive, "r:gz") as bundle:
                for item in bundle.getmembers():
                    if item.isdir():
                        continue
                    if not item.isfile():
                        raise RuntimeError(f"Links and special files are not allowed in llama.cpp archives: {item.name}")
                    source = bundle.extractfile(item)
                    if source is None:
                        raise RuntimeError(f"Could not read llama.cpp archive member: {item.name}")
                    with source:
                        add(item.name, source)
            return files
        raise RuntimeError(f"Unsupported verified llama.cpp archive kind: {kind}")

    @staticmethod
    def _runtime_tree_digests(root: Path) -> dict[str, str]:
        if not root.is_dir() or root.is_symlink():
            raise RuntimeError("Managed llama.cpp runtime directory is unavailable or linked")
        if any(path.is_symlink() for path in root.rglob("*")):
            raise RuntimeError("Managed llama.cpp runtime contains a symbolic link")
        return {
            path.relative_to(root).as_posix().casefold(): LlamaCppManagedRuntime._sha256(path)
            for path in root.rglob("*") if path.is_file()
        }

    @staticmethod
    def _read_deadline_limited(response: Any, deadline: float, *, max_bytes: int = 262_144) -> bytes:
        """Read small control responses against an absolute deadline and size cap."""
        chunks = bytearray()
        while len(chunks) <= max_bytes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("llama.cpp model identity probe exceeded its request deadline")
            try:
                sock = response.fp.raw._sock
                sock.settimeout(remaining)
            except (AttributeError, OSError):
                pass
            try:
                chunk = response.read(1)
            except TimeoutError as exc:
                raise TimeoutError("llama.cpp model identity probe exceeded its request deadline") from exc
            if time.monotonic() > deadline:
                raise TimeoutError("llama.cpp model identity probe exceeded its request deadline")
            if not chunk:
                return bytes(chunks)
            chunks.extend(chunk)
        raise ValueError("llama.cpp model identity response exceeded the size limit")

    @staticmethod
    def _loaded_module_paths(pid: int) -> list[Path] | None:
        """List mapped Windows images; fail closed if the module set is incomplete."""
        if os.name != "nt":
            return None
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        enum_modules = psapi.EnumProcessModulesEx
        enum_modules.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
        enum_modules.restype = wintypes.BOOL
        get_module_name = psapi.GetModuleFileNameExW
        get_module_name.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
        get_module_name.restype = wintypes.DWORD
        handle = open_process(0x0410, False, pid)  # QUERY_INFORMATION | VM_READ
        if not handle:
            return None
        try:
            capacity = 4096
            while capacity <= 65536:
                modules = (wintypes.HMODULE * capacity)()
                needed = wintypes.DWORD()
                if not enum_modules(handle, ctypes.byref(modules), ctypes.sizeof(modules),
                                    ctypes.byref(needed), 0x03):  # LIST_MODULES_ALL
                    return None
                count = needed.value // ctypes.sizeof(wintypes.HMODULE)
                if count <= capacity:
                    paths: list[Path] = []
                    for module in modules[:count]:
                        buffer = ctypes.create_unicode_buffer(32768)
                        if not get_module_name(handle, module, buffer, len(buffer)):
                            return None
                        paths.append(Path(buffer.value).resolve(strict=True))
                    return paths
                capacity *= 2
            return None
        except (OSError, ValueError, RuntimeError):
            return None
        finally:
            close_handle(handle)

    @staticmethod
    def _windows_trusted_os_module(path: Path) -> bool:
        if os.name != "nt":
            return False
        import ctypes
        from ctypes import wintypes

        get_dir = ctypes.WinDLL("kernel32", use_last_error=True).GetWindowsDirectoryW
        get_dir.argtypes = [wintypes.LPWSTR, wintypes.UINT]
        get_dir.restype = wintypes.UINT
        buffer = ctypes.create_unicode_buffer(32768)
        size = get_dir(buffer, len(buffer))
        if not size or size >= len(buffer):
            return False
        root = Path(buffer.value).resolve()
        normalized = Path(os.path.abspath(path))
        try:
            relative = normalized.relative_to(root)
        except ValueError:
            return False
        parts = {part.casefold() for part in relative.parts}
        return bool(parts & {"system32", "syswow64", "winsxs"})

    def _loaded_runtime_modules_match(self, pid: int, identity: dict[str, str]) -> bool:
        modules = self._loaded_module_paths(pid)
        root = self._verified_runtime_root
        expected = self._verified_runtime_files
        if modules is None or root is None or expected is None:
            return False
        for module in modules:
            normalized = Path(os.path.normcase(os.path.abspath(module)))
            if normalized == Path(os.path.normcase(os.path.abspath(identity["server_path"]))):
                continue
            try:
                relative = normalized.relative_to(Path(os.path.normcase(os.path.abspath(root))))
            except ValueError:
                if self._windows_trusted_os_module(normalized):
                    continue
                return False
            relative_key = relative.as_posix().casefold()
            if relative_key not in expected:
                return False
        return True

    @staticmethod
    def _runtime_dependency_closure_proven() -> bool:
        # EnumProcessModulesEx is a snapshot: it cannot prove that a DLL was
        # not loaded and unloaded during inference. Keep request attestation
        # disabled until the child can provide a complete, continuous image set.
        return False

    def provision(self) -> Path:
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        gpus = (self.config.get("_hardware", {}) or {}).get("gpus", [])
        if self.cuda_selected:
            nvidia_gpu = any("nvidia" in str(row.get("vendor", "")).lower() for row in gpus if isinstance(row, dict))
            if self._host_platform() != ("win32", "amd64") or not nvidia_gpu:
                raise RuntimeError("Managed CUDA llama.cpp requires Windows x64 and a detected NVIDIA GPU")
            assets = CUDA_WINDOWS_X64
            version = CUDA_VERSION
        else:
            asset = self.runtime_asset()
            intel_gpu = os.name == "nt" and any(
                "intel" in str(row.get("vendor", "")).lower() or "intel" in str(row.get("name", "")).lower()
                for row in gpus if isinstance(row, dict)
            )
            if intel_gpu and self._host_platform() == ("win32", "amd64"):
                asset = SYCL_WINDOWS_X64
            assets = (asset,)
            version = LLAMA_VERSION
        expected_marker = ":".join(spec[1] for spec in assets)
        binary = self._find_server(self.runtime_dir)
        marker = self.runtime_dir / ".runtime-sha256"
        verified = marker.exists() and marker.read_text(encoding="utf-8").strip() == expected_marker
        avx512_available = _windows_avx512f_available()
        incompatible_cpu_variants = (
            set(_CPU_VARIANTS_REQUIRING_AVX512_OR_AVX_VNNI)
            if self._host_platform() == ("win32", "amd64") and not avx512_available
            else set()
        )
        verified_release_files: dict[str, str] | None = None
        if self._runtime_dependency_closure_proven():
            verified_release_files = {}
            for asset_name, asset_digest, asset_kind in assets:
                archive = self.runtime_dir / asset_name
                if not archive.is_file():
                    verified_release_files = None
                    break
                try:
                    rows = self._verified_archive_file_digests(archive, asset_digest, asset_kind)
                except (OSError, RuntimeError, tarfile.TarError, zipfile.BadZipFile):
                    verified_release_files = None
                    break
                for relative, digest in rows.items():
                    if Path(relative).name in incompatible_cpu_variants:
                        continue
                    verified_release_files[relative] = digest
        if binary is not None and any((binary.parent / name).is_file() for name in incompatible_cpu_variants):
            verified = False
        if self.cuda_selected and binary is not None and not (binary.parent / "cudart64_13.dll").is_file():
            verified = False
        if binary is None or not verified:
            stage = Path(tempfile.mkdtemp(prefix="extract-", dir=self.runtime_dir))
            try:
                for asset, digest, kind in assets:
                    archive = self.runtime_dir / asset
                    if not archive.exists() or self._sha256(archive) != digest:
                        archive.unlink(missing_ok=True)
                        self._download(f"https://github.com/ggml-org/llama.cpp/releases/download/{version}/{asset}", archive, digest, MAX_RUNTIME_BYTES, timeout=60)
                    self._extract(archive, stage, kind)
                extracted = self._find_server(stage)
                if extracted is None:
                    raise RuntimeError("Verified llama.cpp archive does not contain llama-server.")
                target_dir = self.runtime_dir / "bin"
                target_dir.mkdir(parents=True, exist_ok=True)
                for item in stage.rglob("*"):
                    target = target_dir / item.relative_to(stage)
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif item.is_file():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if item.name.lower() in incompatible_cpu_variants:
                            continue
                        shutil.copy2(item, target)
                for name in incompatible_cpu_variants:
                    (target_dir / name).unlink(missing_ok=True)
                binary = self._find_server(target_dir)
                if self.cuda_selected and (binary is None or not (binary.parent / "cudart64_13.dll").is_file()):
                    raise RuntimeError("Verified CUDA archives do not contain the required runtime DLL beside llama-server")
                marker.write_text(expected_marker, encoding="utf-8")
            finally:
                shutil.rmtree(stage, ignore_errors=True)
        if binary is None:
            raise RuntimeError("llama-server was not installed from the verified archive.")
        if verified_release_files is None and self._runtime_dependency_closure_proven():
            recovered_files: dict[str, str] = {}
            try:
                for asset_name, asset_digest, asset_kind in assets:
                    rows = self._verified_archive_file_digests(
                        self.runtime_dir / asset_name, asset_digest, asset_kind,
                    )
                    for relative, digest in rows.items():
                        if Path(relative).name not in incompatible_cpu_variants:
                            recovered_files[relative] = digest
                verified_release_files = recovered_files
            except (OSError, RuntimeError, tarfile.TarError, zipfile.BadZipFile):
                verified_release_files = None
        self._verified_runtime_files = None
        self._verified_runtime_root = None
        if verified_release_files is not None:
            runtime_root = self.runtime_dir / "bin"
            try:
                if self._runtime_tree_digests(runtime_root) == verified_release_files:
                    self._verified_runtime_files = verified_release_files
                    self._verified_runtime_root = runtime_root.resolve(strict=True)
            except (OSError, RuntimeError):
                pass
        if self.managed_model_sha256 is not None:
            if self.model_path.is_symlink() or self.model_path.resolve().parent != self.model_dir.resolve():
                raise RuntimeError("The configured managed model cannot be a link outside its model directory")
            if not self.model_path.is_file() or self._sha256(self.model_path) != self.managed_model_sha256:
                raise RuntimeError("The configured managed model is missing or has the wrong SHA-256 digest")
        elif not self.model_path.exists() or self._sha256(self.model_path) != MODEL_SHA256:
            self._download(MODEL_URL, self.model_path, MODEL_SHA256, MAX_MODEL_BYTES, timeout=60)
        self._write_preset()
        return binary

    def _find_server(self, root: Path) -> Path | None:
        """Find the binary matching the selected release platform.

        The target OS must come from the same source as runtime_asset(), not
        the test runner's os.name. Reject symlinked executables to avoid
        trusting a marker beside an executable outside the managed tree.
        """
        target_os, _ = self._host_platform()
        name = "llama-server.exe" if target_os == "win32" else "llama-server"
        for candidate in root.rglob(name):
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                candidate.resolve(strict=True).relative_to(root.resolve(strict=True))
                if target_os != "win32":
                    candidate.chmod(candidate.stat().st_mode | 0o111)
                return candidate
            except (OSError, ValueError, RuntimeError):
                continue
        return None

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _open_immutable_lock(path: Path) -> _WindowsImmutableLock:
        return _WindowsImmutableLock(path)

    @staticmethod
    def _open_directory_identity_lock(path: Path) -> _WindowsImmutableLock:
        return _WindowsImmutableLock(path, directory=True)

    def _lock_directory_chain(self, path: Path, seen: set[str]) -> list[_WindowsImmutableLock]:
        absolute = Path(os.path.abspath(path))
        if not absolute.is_absolute():
            raise OSError(f"Managed model directory is not absolute: {path}")
        current = Path(absolute.anchor)
        locks: list[_WindowsImmutableLock] = []
        try:
            for component in absolute.parts[1:]:
                current /= component
                key = os.path.normcase(os.path.normpath(str(current)))
                if key in seen:
                    continue
                lock = self._open_directory_identity_lock(current)
                seen.add(key)
                locks.append(lock)
        except Exception:
            for lock in reversed(locks):
                seen.discard(os.path.normcase(os.path.normpath(str(lock.path))))
                try:
                    lock.close()
                except OSError:
                    pass
            raise
        return locks

    @contextmanager
    def _inherit_managed_asset_locks(self) -> Iterator[subprocess.STARTUPINFO | None]:
        locks = [lock for lock in self._managed_asset_locks if lock.handle is not None]
        if os.name != "nt" or not locks:
            yield None
            return
        handles = [int(lock.handle) for lock in locks if lock.handle is not None]
        changed: list[int] = []
        try:
            for handle in handles:
                os.set_handle_inheritable(handle, True)
                changed.append(handle)
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.lpAttributeList = {"handle_list": handles}
            yield startupinfo
        finally:
            for handle in reversed(changed):
                try:
                    os.set_handle_inheritable(handle, False)
                except OSError:
                    pass

    def _acquire_managed_asset_locks(
        self, preset_sha256: str, *, device: str, binary_path: Path,
    ) -> tuple[list[_WindowsImmutableLock], dict[str, str]] | None:
        logical = self.llama_config.get("managed_model_logical")
        expected = self.managed_model_sha256
        configured = self.llama_config.get("models", {})
        entry = configured.get(logical) if isinstance(configured, dict) and isinstance(logical, str) else None
        if (os.name != "nt" or not isinstance(logical, str) or not logical
                or not isinstance(expected, str) or not isinstance(entry, dict)
                or entry.get("mmproj_filename") is not None):
            return None
        filename = entry.get("model_filename", self.model_path.name)
        if not isinstance(filename, str) or not filename or Path(filename).name != filename or not filename.lower().endswith(".gguf"):
            return None
        model_path = self.model_dir / filename
        if model_path.is_symlink() or not model_path.is_file():
            return None
        model_path = model_path.resolve(strict=True)
        if model_path.parent != self.model_dir.resolve(strict=True):
            return None
        asset_digest = entry.get("model_sha256", expected)
        if (not isinstance(asset_digest, str) or len(asset_digest) != 64
                or any(char not in "0123456789abcdef" for char in asset_digest)):
            return None
        aliases = self._configured_routes()[1]
        alias = next((name for name, route in aliases if route == logical), None)
        if not alias:
            return None
        preset_path = (self.runtime_dir / "hub.models.ini").resolve(strict=True)
        binary_path = binary_path.resolve(strict=True)
        runtime_root = self.runtime_dir.resolve(strict=True)
        verified_runtime_root = self._verified_runtime_root
        expected_runtime_files = self._verified_runtime_files
        if (binary_path.is_symlink() or runtime_root not in binary_path.parents
                or verified_runtime_root is None or expected_runtime_files is None
                or verified_runtime_root not in binary_path.parents):
            return None
        locks: list[_WindowsImmutableLock] = []
        try:
            seen_dirs: set[str] = set()
            locks.extend(self._lock_directory_chain(verified_runtime_root, seen_dirs))
            runtime_dirs = [path for path in verified_runtime_root.rglob("*") if path.is_dir()]
            for directory in (self._configured_state_dir_path, self.state_dir, model_path.parent, preset_path.parent, *runtime_dirs):
                locks.extend(self._lock_directory_chain(directory, seen_dirs))
            model_lock = self._open_immutable_lock(model_path)
            preset_lock = self._open_immutable_lock(preset_path)
            locks.extend((model_lock, preset_lock))
            actual_paths = {
                path.relative_to(verified_runtime_root).as_posix().casefold(): path
                for path in verified_runtime_root.rglob("*") if path.is_file()
            }
            if set(actual_paths) != set(expected_runtime_files):
                raise RuntimeError("Installed llama.cpp files do not match the verified release archive")
            for relative, path in sorted(actual_paths.items()):
                locks.append(self._open_immutable_lock(path))
                if self._sha256(path) != expected_runtime_files[relative]:
                    raise RuntimeError(f"Installed llama.cpp file differs from its verified release archive: {relative}")
            if self._runtime_tree_digests(verified_runtime_root) != expected_runtime_files:
                raise RuntimeError("Installed llama.cpp runtime tree changed while files were being locked")
            server_sha256 = self._sha256(binary_path)
            if (self._sha256(model_path) != asset_digest or self._sha256(preset_path) != preset_sha256
                    or not server_sha256):
                raise RuntimeError("Managed model identity changed while its launch files were being locked")
            text = preset_path.read_text(encoding="utf-8")
            section = ""
            alias_maps_to_model = False
            model_paths: set[str] = set()
            for line in text.splitlines():
                value = line.strip()
                if value.startswith("[") and value.endswith("]"):
                    section = value[1:-1]
                elif value.startswith("model = "):
                    configured_path = Path(value[8:].strip().strip('"')).resolve(strict=True)
                    model_paths.add(str(configured_path))
                    if section == alias and configured_path == model_path:
                        alias_maps_to_model = True
            if not alias_maps_to_model or model_paths != {str(model_path)}:
                raise RuntimeError("Managed llama.cpp preset does not map only the selected alias to the pinned GGUF")
            runtime_files_sha256 = hashlib.sha256(json.dumps(
                expected_runtime_files, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")).hexdigest()
            runtime_fingerprint = hashlib.sha256(json.dumps({
                "provider": "llama.cpp", "model_digest": asset_digest,
                "served_model": alias, "preset_sha256": preset_sha256,
                "server_sha256": server_sha256, "runtime_files_sha256": runtime_files_sha256,
                "device": device,
            }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
            identity = {
                "model": logical,
                "provider": "llama.cpp",
                "served_model": alias,
                "model_digest": asset_digest,
                "preset_sha256": preset_sha256,
                "server_sha256": server_sha256,
                "runtime_files_sha256": runtime_files_sha256,
                "server_path": str(binary_path),
                "runtime_fingerprint": runtime_fingerprint,
                "device": device,
                "session_id": uuid.uuid4().hex,
                "model_path": str(model_path),
                "preset_path": str(preset_path),
            }
            return locks, identity
        except (OSError, RuntimeError, ValueError) as exc:
            self._managed_asset_lock_error = f"{type(exc).__name__}: {exc}"
            for lock in reversed(locks):
                try:
                    lock.close()
                except OSError:
                    pass
            return None

    def _release_managed_asset_locks(self, process: subprocess.Popen[Any] | None = None) -> bool:
        if process is not None and process.poll() is None:
            return False
        if process is not None:
            try:
                port, _url = self._port_and_url()
                if find_listening_pid(port) is not None:
                    return False
            except (OSError, ValueError, TypeError):
                return False
        self._managed_asset_identity = None
        remaining: list[_WindowsImmutableLock] = []
        for lock in reversed(self._managed_asset_locks):
            try:
                lock.close()
            except OSError:
                remaining.append(lock)
        self._managed_asset_locks = list(reversed(remaining))
        return not remaining

    def qualified_model_identity(self, model: str, *, deadline: float | None = None) -> dict[str, str] | None:
        """Return identity only for the locked GGUF loaded by this owned Windows process."""
        identity = self._managed_asset_identity
        process = self._managed_process
        if (os.name != "nt" or not llama_cpp_managed_selected(self.config)
                or not self._runtime_dependency_closure_proven()
                or not identity or not self._managed_asset_locks
                or model != identity.get("model") or process is None or process.poll() is not None):
            return None
        try:
            port, url = self._port_and_url()
            current = read_process_identity(process.pid)
            if (not isinstance(current, dict) or current != self._managed_process_identity
                    or find_listening_pid(port) != process.pid):
                return None
            if os.path.normcase(os.path.normpath(str(current.get("executable", "")))) != os.path.normcase(
                os.path.normpath(identity.get("server_path", ""))
            ):
                return None
            now = time.monotonic()
            probe_deadline = now + 0.8 if deadline is None else min(now + 0.8, deadline)
            timeout = probe_deadline - now
            if timeout <= 0:
                return None
            with urlopen(f"{url}/models", timeout=timeout) as response:
                body = json.loads(
                    self._read_deadline_limited(response, probe_deadline)
                    .decode("utf-8", errors="replace") or "{}"
                )
            if time.monotonic() > probe_deadline or not self._loaded_runtime_modules_match(process.pid, identity):
                return None
            rows = body.get("data", []) if isinstance(body, dict) else []
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict) or row.get("id") != identity["served_model"]:
                    continue
                status = row.get("status")
                if isinstance(status, dict) and status.get("failed") is not True and str(status.get("value", "")).lower() == "loaded":
                    if not self._runtime_dependency_closure_proven():
                        return None
                    return {key: identity[key] for key in (
                        "model", "provider", "served_model", "model_digest", "preset_sha256",
                        "server_sha256", "runtime_fingerprint", "device", "session_id",
                    )}
            return None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _configured_routes(self) -> tuple[int, list[tuple[str, str]]]:
        models = self.llama_config.get("models", {})
        selected = self.llama_config.get("managed_model_logical")
        if "managed_model_logical" in self.llama_config and (
            self.managed_model_sha256 is None or not isinstance(selected, str) or not selected
            or selected != selected.strip() or not isinstance(models, dict)
            or not isinstance(models.get(selected), dict) or "vl" in selected.lower()
        ):
            raise ValueError("llama_cpp.managed_model_logical must select one configured text model with a managed model digest")
        rows: list[tuple[str, str]] = []
        port = 12438
        if isinstance(models, dict):
            for logical, entry in models.items():
                if selected is not None and logical != selected:
                    continue
                if not isinstance(entry, dict):
                    continue
                if "vl" in str(logical).lower() and logical != self.vision_model_logical:
                    continue
                url = urlsplit(str(entry.get("url", "")))
                if url.hostname in {"localhost", "127.0.0.1", "::1"}:
                    port = int(url.port or (443 if url.scheme == "https" else 80))
                alias = str(entry.get("served_model", logical)).strip()
                if alias and alias not in {item[0] for item in rows}:
                    rows.append((alias, str(logical)))
        if not rows:
            rows.append(("hub-qwen-15", "qwen2.5-coder:1.5b"))
        return port, rows

    def _write_preset(self, device: str | None = None) -> str:
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        _, aliases = self._configured_routes()
        cache_types = {"q4_0", "q4_1", "iq4_nl"}
        cache_options: list[str] = []
        for key, option in (("cache_type_k", "cache-type-k"), ("cache_type_v", "cache-type-v")):
            value = self.llama_config.get(key, "q4_0")
            if not isinstance(value, str) or value not in cache_types:
                raise ValueError(f"Invalid llama.cpp {option} cache type")
            cache_options.append(f"{option} = {value}")
        configured_models = self.llama_config.get("models", {})
        if self.managed_model_sha256 is not None and self.llama_config.get("managed_model_logical") is None and isinstance(configured_models, dict):
            logical_models = [name for name, entry in configured_models.items() if isinstance(entry, dict) and "vl" not in str(name).lower()]
            if len(logical_models) > 1:
                raise ValueError("A custom managed model may serve only one logical model")

        model_dir = self.model_dir.resolve()
        managed_path = self.model_path.resolve()

        def asset_path(entry: dict[str, Any], filename_key: str, digest_key: str, *, default: Path | None = None) -> Path | None:
            filename = entry.get(filename_key)
            if filename is None:
                return default
            if not isinstance(filename, str) or not filename or Path(filename).name != filename or not filename.lower().endswith(".gguf"):
                raise ValueError(f"Invalid llama.cpp managed asset filename: {filename_key}")
            path = self.model_dir / filename
            if path.is_symlink() or path.resolve().parent != model_dir:
                raise ValueError(f"The configured {filename_key} must be a regular file inside the managed model directory")
            expected = entry.get(digest_key)
            if not isinstance(expected, str) or len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
                raise ValueError(f"Invalid llama.cpp managed asset digest: {digest_key}")
            if not path.is_file():
                raise RuntimeError(f"The configured llama.cpp asset is missing: {filename}")
            resolved = path.resolve()
            already_verified = resolved == managed_path and expected in {self.managed_model_sha256, MODEL_SHA256}
            if not already_verified and self._sha256(resolved) != expected:
                raise RuntimeError(f"The configured llama.cpp asset has the wrong SHA-256 digest: {filename}")
            return resolved

        sections = ["version = 1", "", "[*]", "n-gpu-layers = 99"]
        if device is not None:
            sections.append(f"device = {device}")
        sections.extend(cache_options)
        sections.extend(["models-max = 1", ""])
        default_alias = aliases[0][0]
        configured = self.llama_config.get("models", {})
        recoveries: dict[str, dict[str, Any]] = {}
        alias_contexts: dict[str, int] = {}
        fast_model = str((self.config.get("models", {}) or {}).get("fast_code", "qwen2.5-coder:3b"))
        if isinstance(configured, dict) and isinstance(configured.get(fast_model), dict) and any(logical == fast_model for _, logical in aliases):
            default_alias = str(configured[fast_model].get("served_model", fast_model))
        for alias, logical in aliases:
            entry = configured.get(logical, {}) if isinstance(configured, dict) else {}
            if not isinstance(entry, dict):
                entry = {}
            model_path = asset_path(entry, "model_filename", "model_sha256", default=self.model_path)
            if model_path is None:
                raise ValueError(f"No managed llama.cpp model file is configured for {logical}")
            path_value = str(model_path).replace("\\", "/")
            mmproj_path = asset_path(entry, "mmproj_filename", "mmproj_sha256")
            raw_context = entry.get("context_length", 0) if isinstance(entry, dict) else 0
            try:
                context_length = int(raw_context or 0)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Invalid llama.cpp context_length for {logical}") from exc
            if context_length < 0 or isinstance(raw_context, bool) or (isinstance(raw_context, float) and not raw_context.is_integer()):
                raise ValueError(f"Invalid llama.cpp context_length for {logical}")
            alias_contexts[alias] = context_length
            load_on_startup = alias == default_alias and self.llama_config.get("managed_with_ollama") is not True
            sections.extend([f"[{alias}]", f"model = {path_value}", f'alias = "{alias}"', f"load-on-startup = {'true' if load_on_startup else 'false'}"])
            if mmproj_path is not None:
                sections.append(f"mmproj = {str(mmproj_path).replace(chr(92), '/')}")
            gpu_layers = entry.get("gpu_layers")
            if gpu_layers is not None:
                if type(gpu_layers) is not int or not 0 <= gpu_layers <= 999:
                    raise ValueError(f"Invalid llama.cpp gpu_layers for {logical}")
                sections.append(f"n-gpu-layers = {gpu_layers}")
            if context_length:
                sections.append(f"ctx-size = {context_length}")
            sections.append("")
            fallback = None if "vl" in logical.lower() else recovery_route(logical, entry)
            if fallback is not None:
                fallback_alias = fallback["served_model"]
                sections.extend([f"[{fallback_alias}]", f"model = {path_value}", "load-on-startup = false"])
                if gpu_layers is not None:
                    sections.append(f"n-gpu-layers = {gpu_layers}")
                sections.extend([f"ctx-size = {fallback['context_length']}", ""])
                recoveries[logical] = fallback
        if isinstance(configured, dict):
            for logical, entry in configured.items():
                if self.llama_config.get("managed_model_logical") is not None and logical != self.llama_config["managed_model_logical"]:
                    continue
                if not isinstance(entry, dict) or "vl" in str(logical).lower():
                    continue
                alias = str(entry.get("served_model", logical)).strip()
                if alias not in alias_contexts:
                    continue
                try:
                    declared = int(entry.get("context_length", 0) or 0)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"Invalid llama.cpp context_length for {logical}") from exc
                raw_context = entry.get("context_length")
                if isinstance(raw_context, bool) or (isinstance(raw_context, float) and not raw_context.is_integer()) or declared != alias_contexts[alias]:
                    raise ValueError(f"Conflicting context_length for shared llama.cpp alias {alias}")
                fallback = recovery_route(str(logical), entry)
                if fallback is not None:
                    recoveries[str(logical)] = fallback
        preset = "\n".join(sections)
        (self.runtime_dir / "hub.models.ini").write_bytes(preset.encode("utf-8"))
        self._recovery_routes = recoveries
        return hashlib.sha256(preset.encode("utf-8")).hexdigest()

    def recovery_entry(self, model: str) -> dict[str, Any] | None:
        process = self._managed_process
        if process is None or process is not self._recovery_process or process.poll() is not None:
            return None
        entry = self._prepared_recovery_routes.get(model)
        if entry is not None:
            address = urlsplit(str(entry.get("url", "")))
            managed_port, _url = self._port_and_url()
            if address.scheme != "http" or address.hostname not in {"127.0.0.1", "localhost", "::1"} or (address.port or 80) != managed_port:
                return None
        return dict(entry) if entry is not None else None

    def _port_and_url(self) -> tuple[int, str]:
        port, _ = self._configured_routes()
        return port, f"http://127.0.0.1:{port}"

    def _default_alias(self) -> str:
        _port, aliases = self._configured_routes()
        configured = self.llama_config.get("models", {})
        fast_model = str((self.config.get("models", {}) or {}).get("fast_code", "qwen2.5-coder:3b"))
        if isinstance(configured, dict) and isinstance(configured.get(fast_model), dict) and any(logical == fast_model for _, logical in aliases):
            return str(configured[fast_model].get("served_model", fast_model))
        return aliases[0][0]

    def _device_attempts(self, intel_windows_gpu: bool) -> list[tuple[str, float]]:
        timeout = float(self.llama_config.get("startup_timeout_seconds", self.llama_config.get("model_load_timeout_seconds", 600)))
        if self.cuda_selected:
            if self.llama_config.get("managed_with_ollama") is True:
                return [("CUDA0", timeout)]
            return [("CUDA0", timeout), ("none", timeout)]
        # First SYCL loads can take over a minute while the backend initializes
        # and uploads a shared-memory model. Keep the GPU attempt bounded, but
        # allow the configured startup window (up to three minutes) before CPU
        # fallback so a healthy Intel GPU is not abandoned prematurely.
        return [("SYCL0", min(timeout, 180.0)), ("none", timeout)] if intel_windows_gpu else [("none", timeout)]

    def device_attempts(self) -> list[tuple[str, float]]:
        """Return the exact ordered device choices used by managed startup."""
        return self._device_attempts(self._intel_windows_gpu_available())

    def guaranteed_cpu_device(self) -> str | None:
        """Return CPU only when every managed startup/restart is CPU-only."""
        if not llama_cpp_managed_selected(self.config):
            return None
        attempts = self.device_attempts()
        if len(attempts) == 1 and attempts[0][0] == "none":
            return "none"
        return None

    def current_device(self) -> str | None:
        """Return device only when the marker belongs to this live owned listener."""
        identity = self.process_identity()
        if identity is None:
            return None
        try:
            value = self.mode_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if value not in {"none", "CUDA0", "SYCL0"} or value != self._managed_device:
            return None
        return value if self.process_identity() == identity else None

    def process_identity(self) -> tuple[int, int] | None:
        """Bind the live Popen handle, OS creation identity, PID marker and listener."""
        process = self._managed_process
        expected = self._managed_process_identity
        if process is None or not isinstance(expected, dict):
            return None
        try:
            marked_pid = int(self.pid_path.read_text(encoding="utf-8").strip() or 0)
            if marked_pid != process.pid or process.poll() is not None:
                return None
            actual = read_process_identity(marked_pid)
            if actual != expected or find_listening_pid(self._port_and_url()[0]) != marked_pid:
                return None
            created = actual.get("creation_identity")
            if isinstance(created, bool) or not isinstance(created, int):
                return None
            return marked_pid, created
        except (OSError, TypeError, ValueError):
            return None

    def verify_inference_endpoint(
        self, identity: tuple[int, int], expected_device: str, url: str,
        peer: Any,
    ) -> bool:
        """Verify the connected request target is this owned CPU managed endpoint."""
        try:
            parsed = urlsplit(url)
            port, _base_url = self._port_and_url()
            peer_ip = str(peer[0]) if isinstance(peer, tuple) and peer else ""
            if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
                    or (parsed.port or 80) != port):
                return False
            if peer_ip != "127.0.0.1":
                return False
            if not isinstance(peer, tuple) or len(peer) < 2 or int(peer[1]) != port:
                return False
        except (TypeError, ValueError):
            return False
        return (
            expected_device == "none"
            and self.current_device() == expected_device
            and self.process_identity() == identity
            and find_listening_pid(port) == identity[0]
        )

    @contextmanager
    def inference_route_guard(
        self, expected_device: str, *, deadline: float, should_stop: Any | None = None,
    ) -> Iterator[dict[str, Any] | None]:
        """Hold managed lifecycle stable and verify identity/device before and after a call."""
        acquired = False
        try:
            while not acquired:
                if _runtime_stop_requested(should_stop):
                    break
                remaining = float(deadline) - time.monotonic()
                if remaining <= 0:
                    break
                acquired = self._lock.acquire(timeout=min(0.05, remaining))
            if (not acquired or expected_device != "none"
                    or self.guaranteed_cpu_device() != expected_device
                    or self.current_device() != expected_device):
                yield None
                return
            identity = self.process_identity()
            if identity is None:
                yield None
                return
            session: dict[str, Any] = {"identity": identity, "stable": False}
            try:
                yield session
            finally:
                session["stable"] = (
                    self.process_identity() == identity
                    and self.current_device() == expected_device
                )
        finally:
            if acquired:
                self._lock.release()

    def _intel_windows_gpu_available(self) -> bool:
        if os.name != "nt":
            return False
        hardware = self.config.get("_hardware", {})
        if not isinstance(hardware, dict):
            return False
        gpu_rows: list[Any] = []
        for key in ("gpus", "openvino_gpu_devices"):
            rows = hardware.get(key, [])
            if isinstance(rows, list):
                gpu_rows.extend(rows)
        return any(
            "intel" in str(row.get("vendor", "")).lower()
            or "intel" in str(row.get("name", "")).lower()
            for row in gpu_rows if isinstance(row, dict)
        )

    def _managed_pid_alive(self) -> bool:
        try:
            pid = int(self.pid_path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return False
        name = Path(process_executable(pid) or "").name.lower()
        return bool(pid_alive(pid) and name in {"llama-server", "llama-server.exe"})

    def is_online(self) -> bool:
        mode = str(self.llama_config.get("mode", "auto")).strip().lower()
        if mode in {"off", "disabled"}:
            return False
        if mode == "on" and not self._managed_pid_alive():
            return False
        port, url = self._port_and_url()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.05):
                pass
        except OSError:
            return False
        try:
            with urlopen(f"{url}/health", timeout=0.8) as response:
                if not 200 <= int(getattr(response, "status", 200)) < 300:
                    return False
            with urlopen(f"{url}/models", timeout=0.8) as response:
                import json
                body = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
            rows = body.get("data", []) if isinstance(body, dict) else []
            aliases = {str(row.get("id", "")) for row in rows if isinstance(row, dict)} if isinstance(rows, list) else set()
            return self._default_alias() in aliases
        except Exception:
            return False

    def _ready(self, url: str, timeout: float, process: subprocess.Popen[Any], *, should_stop: Any | None = None) -> bool:
        deadline = time.monotonic() + max(1.0, timeout)
        default_alias = self._default_alias()
        while time.monotonic() < deadline:
            if should_stop is not None and should_stop():
                return False
            if process.poll() is not None:
                return False
            try:
                with urlopen(f"{url}/models", timeout=1.0) as response:
                    import json
                    body = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
                rows = body.get("data", []) if isinstance(body, dict) else []
                for row in rows if isinstance(rows, list) else []:
                    if isinstance(row, dict) and row.get("id") == default_alias:
                        status = row.get("status", {})
                        if (self.llama_config.get("managed_with_ollama") is True and isinstance(status, dict)
                                and not status.get("failed") and str(status.get("value", "")).lower() == "unloaded"):
                            return True
                        if isinstance(status, dict) and str(status.get("value", "")).lower() == "loaded":
                            return True
                        if isinstance(status, dict) and status.get("failed"):
                            return False
            except Exception:
                pass
            time.sleep(0.25)
        return False

    @staticmethod
    def _terminate_owned_process(process: subprocess.Popen[Any], grace_seconds: float) -> bool:
        tree_stopped = False
        try:
            tree_stopped = terminate_tree(
                process.pid,
                grace_seconds=grace_seconds,
                process_handle=process,
            )
        except Exception:
            pass
        try:
            process.wait(timeout=max(0.1, min(grace_seconds, 5.0)))
            return tree_stopped
        except (OSError, subprocess.TimeoutExpired):
            return False

    def ensure_running(self, *, should_stop: Any | None = None) -> bool:
        def stopped() -> bool:
            if should_stop is None:
                return False
            try:
                return bool(should_stop())
            except Exception:
                return True

        required_device = required_inference_device()
        if required_device is not None and (
            required_device != "none" or self.guaranteed_cpu_device() != required_device
        ):
            self._last_error = "required CPU route is not guaranteed by managed device policy"
            return False
        if stopped():
            return False
        if self.is_online():
            return required_device is None or self.current_device() == required_device
        with self._lock:
            if stopped():
                return False
            if self.is_online():
                return required_device is None or self.current_device() == required_device
            if self.llama_config.get("managed_with_ollama") is True:
                port: int | None = None
                try:
                    port, _ = self._port_and_url()
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                        if os.name == "nt":
                            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                        probe.bind(("127.0.0.1", port))
                except (OSError, ValueError, TypeError) as exc:
                    port_label = str(port) if port is not None else "configured"
                    self._last_error = f"llama-server port {port_label} is unavailable: {exc}"
                    return False
            if time.monotonic() < self._retry_after:
                return False
            try:
                self.provision()
            except Exception as exc:
                self._last_error = str(exc)
                self._retry_after = time.monotonic() + 60.0
                return False
            if stopped():
                return False
            try:
                stale_pid = int(self.pid_path.read_text(encoding="utf-8").strip() or 0)
            except (OSError, ValueError):
                stale_pid = 0
            if stale_pid:
                owned_process = self._managed_process
                if owned_process is not None and owned_process.pid == stale_pid:
                    if not self._terminate_owned_process(owned_process, 2.0):
                        self._last_error = "Existing llama-server could not be stopped safely."
                        self._retry_after = time.monotonic() + 60.0
                        return False
                    self._managed_process = None
                    self._release_managed_asset_locks(owned_process)
                elif pid_alive(stale_pid):
                    executable = Path(process_executable(stale_pid) or "").name.lower()
                    if executable in {"llama-server", "llama-server.exe"}:
                        self._last_error = "Cannot safely recycle an existing llama-server without its owned process handle."
                        self._retry_after = time.monotonic() + 60.0
                        return False
            self.pid_path.unlink(missing_ok=True)
            if self._managed_asset_locks and not self._release_managed_asset_locks():
                self._last_error = "Managed model identity locks could not be released safely."
                self._retry_after = time.monotonic() + 60.0
                return False
            port, url = self._port_and_url()
            binary = self._find_server(self.runtime_dir)
            if binary is None:
                self._last_error = f"llama-server binary not found in managed runtime: {self.runtime_dir}"
                return False
            attempts = self.device_attempts()
            if required_device is not None:
                required_attempts = [
                    (device, wait) for device, wait in attempts if device == required_device
                ]
                if not required_attempts:
                    self._last_error = "required CPU route is unavailable"
                    return False
                attempts = required_attempts
            failed_attempts: list[str] = []
            for device, wait_seconds in attempts:
                if stopped():
                    return False
                # Router child servers do not inherit the parent CLI's --device.
                # Put the selected backend in the wildcard preset for each attempt.
                preset_sha256 = self._write_preset(device=device)
                preset_path = (self.runtime_dir / "hub.models.ini").resolve()
                binary = binary.resolve()
                locked = (
                    self._acquire_managed_asset_locks(
                        preset_sha256, device=device, binary_path=binary,
                    )
                    if self._runtime_dependency_closure_proven() else None
                )
                self._managed_asset_locks = locked[0] if locked is not None else []
                self._managed_asset_identity = locked[1] if locked is not None else None
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                if locked is not None and (
                    locked[1].get("preset_path") != str(preset_path)
                    or locked[1].get("server_path") != str(binary)
                ):
                    self._release_managed_asset_locks()
                    locked = None
                    self._managed_asset_locks = []
                    self._managed_asset_identity = None
                args = [str(binary), "--models-preset", str(preset_path), "--models-max", "1", "--host", "127.0.0.1", "--port", str(port), "--device", device]
                kwargs = hidden_run_kwargs(new_group=True)
                if device.startswith("SYCL"):
                    # Intel Arc's Level Zero VMM pool can fail during startup on Windows.
                    # Disable VMM for this child process so SYCL uses its non-VMM allocator.
                    child_env = kwargs.get("env", os.environ.copy())
                    child_env = dict(child_env)
                    child_env["GGML_SYCL_ENABLE_VMM"] = "0"
                    kwargs["env"] = child_env
                if os.name != "nt":
                    kwargs["start_new_session"] = True
                proc: subprocess.Popen[Any] | None = None
                with self.log_path.open("ab") as log_file:
                    try:
                        with self._inherit_managed_asset_locks() as startupinfo:
                            if startupinfo is not None:
                                kwargs["startupinfo"] = startupinfo
                            proc = popen_managed(args, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT, **kwargs)
                        self.pid_path.write_text(str(proc.pid), encoding="utf-8")
                    except Exception:
                        if proc is not None:
                            if not self._terminate_owned_process(proc, 2.0):
                                self._managed_process = proc
                            else:
                                self._release_managed_asset_locks(proc)
                        else:
                            self._release_managed_asset_locks()
                        self._last_error = "Could not start llama-server. See state/logs/llama.cpp-server.log."
                        self._retry_after = time.monotonic() + 60.0
                        return False
                ready = (self._ready(url, wait_seconds, proc, should_stop=stopped) if should_stop is not None
                         else self._ready(url, wait_seconds, proc)) if proc is not None else False
                process_identity = read_process_identity(proc.pid) if proc is not None else None
                listener_is_owned = bool(
                    proc is not None and find_listening_pid(port) == proc.pid
                    and isinstance(process_identity, dict)
                    and isinstance(process_identity.get("creation_identity"), int)
                )
                # Ordinary managed startup keeps its existing health-check
                # contract. The stronger listener/process binding is required
                # only for scheduler CPU admission, which bypasses GPU telemetry.
                if (proc is not None and ready and not stopped()
                        and (required_device is None or listener_is_owned)):
                    self._managed_process = proc
                    self._managed_process_identity = process_identity
                    self._managed_device = device
                    self._recovery_process = proc
                    self._prepared_recovery_routes = dict(self._recovery_routes)
                    self.mode_path.write_text(device, encoding="utf-8")
                    self._last_error = ""
                    self._retry_after = 0.0
                    return True
                if proc is not None:
                    exit_code = proc.poll()
                    if not self._terminate_owned_process(proc, 2.0):
                        self._managed_process = proc
                        self._managed_process_identity = process_identity
                        self._managed_device = device
                        self._last_error = (
                            f"llama-server {device} could not be stopped after a failed health check. "
                            "See state/logs/llama.cpp-server.log."
                        )
                        self._retry_after = time.monotonic() + 60.0
                        return False
                    self._release_managed_asset_locks(proc)
                    if exit_code is not None:
                        failed_attempts.append(f"{device} exit code {exit_code}")
                    elif ready and required_device is not None and not listener_is_owned:
                        failed_attempts.append(f"{device} endpoint listener identity was not verified")
                    else:
                        failed_attempts.append(f"{device} did not become healthy")
                self.pid_path.unlink(missing_ok=True)
                if self._managed_asset_locks and not self._release_managed_asset_locks():
                    self._last_error = "Managed model identity locks could not be released safely."
                    self._retry_after = time.monotonic() + 60.0
                    return False
                if stopped():
                    return False
            failure_detail = "; ".join(failed_attempts) or "no backend attempt completed"
            self._last_error = (
                f"llama-server did not become healthy ({failure_detail}). "
                "See state/logs/llama.cpp-server.log."
            )
            self._retry_after = time.monotonic() + 60.0
            return False

    def stop(self) -> bool:
        if not self._lock.acquire(timeout=3.0):
            return False
        try:
            try:
                pid = int(self.pid_path.read_text(encoding="utf-8").strip() or 0)
            except (OSError, ValueError):
                return False
            process = self._managed_process
            if process is not None and process.pid == pid:
                stopped = self._terminate_owned_process(process, 3.0)
                if stopped:
                    self._managed_process = None
                    self._managed_process_identity = None
                    self._managed_device = None
                    self._release_managed_asset_locks(process)
            else:
                executable = Path(process_executable(pid) or "").name.lower()
                if not pid_alive(pid) or executable not in {"llama-server", "llama-server.exe"}:
                    self.pid_path.unlink(missing_ok=True)
                    return False
                stopped = terminate_tree(pid, grace_seconds=3.0)
            if stopped:
                self.pid_path.unlink(missing_ok=True)
            return stopped
        finally:
            self._lock.release()

    def status(self) -> dict[str, Any]:
        selected = llama_cpp_managed_selected(self.config) or self.llama_config.get("managed_with_ollama") is True
        mode = self.mode_path.read_text(encoding="utf-8").strip() if self.mode_path.exists() else ""
        _, url = self._port_and_url()
        return {"selected": selected, "online": self.is_online() if selected else False, "mode": mode, "last_error": self._last_error, "url": url, "runtime_dir": str(self.runtime_dir), "model_path": str(self.model_path)}
