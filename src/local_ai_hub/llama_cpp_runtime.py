"""Pinned, state-scoped llama.cpp runtime installer and process manager."""

from __future__ import annotations

from .managed_routes import managed_model_names, managed_cuda_admission, valid_managed_alias, require_non_vulkan_model_backend

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, NoReturn
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .process_utils import (
    atomic_write_file,
    find_listening_pid,
    hidden_run_kwargs,
    pid_alive,
    popen_managed,
    process_executable,
    process_identity as read_process_identity,
    process_is_alive,
    process_owner_state,
    process_parent_pid,
    run_hidden,
    terminate_tree,
    windows_console_attached,
)
from .inference_route import required_inference_device
from .llm_context_recovery import recovery_route

LLAMA_VERSION = "b10964"
DEFAULT_MANAGED_MODEL_FILENAME = "hub-managed.gguf"
MAX_MODEL_BYTES = 2_000_000_000
# Known downloadable managed artifacts. Exact identities are intentionally
# selected by both logical route and filename; custom files remain local-only.
MANAGED_MODEL_ASSETS = {
    "gemma4:e2b-it-qat-q4_0": (
        "google/gemma-4-E2B-it-qat-q4_0-gguf", "675cff42a74c774d6cb76f76d8eacb49b48c9b93",
        "gemma-4-E2B_q4_0-it.gguf", 3_349_516_256,
        "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634",
    ),
    "qwen3.5:4b-q4_K_M": (
        "ggml-org/Qwen3.5-4B-GGUF", "8d43d974efc48399cb58957ad49c8b26bf5a109c",
        "Qwen3.5-4B-Q4_K_M.gguf", 3_032_091_584,
        "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
    ),
    "minicpm5:15b-a2.5b-q4-k-m": (
        "openbmb/MiniCPM5-15B-A2.5B-GGUF", "b88a7997e986940c7c55bb6f584ff73d2322ae66",
        "MiniCPM5-15B-A2.5B-Q4_K_M.gguf", 9_115_883_936,
        "658e7b698a9ad0a7bd061b9a676a48c5c6acc0cf8bb98e327d6b3c8b306cf523",
    ),
    "minicpm5:15b-a2.5b-iq3-m": (
        "mradermacher/MiniCPM5-15B-A2.5B-i1-GGUF", "00d8b761f5d7408a6e45c521991d06b5e863d688",
        "MiniCPM5-15B-A2.5B.i1-IQ3_M.gguf", 6_668_244_672,
        "b32411b530c30fefa8869fc891d6c6c8ec7e53b8262017fafbb0c00eee913a62",
    ),
    "qwen3.8:27b-iq3-s": (
        "unsloth/Qwen3.8-27B-GGUF", "4af51b3542f775b0a8e4b310bfb3f17e01c306c9",
        "Qwen3.8-27B-UD-IQ3_S.gguf", 12_040_883_104,
        "d847e2c1e4aa276e4b7b8e9ad7628050e61e165d49ab995407bc36677a6f3864",
    ),
    "qwen3.8:27b-ud-q4-k-m": (
        "unsloth/Qwen3.8-27B-GGUF", "4af51b3542f775b0a8e4b310bfb3f17e01c306c9",
        "Qwen3.8-27B-UD-Q4_K_M.gguf", 16_564_259_744,
        "1bce504dfecd84153666928a41d8a66706f0158d3a317bc5196b72819d7dc529",
    ),
}

_PAIRED_CUDA_REQUIRED_MODULES = frozenset({
    "llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll",
    "ggml.dll", "ggml-base.dll", "ggml-cuda.dll", "cudart64_13.dll",
    "cublas64_13.dll", "cublaslt64_13.dll",
})


def _windows_loaded_module_paths(process: Any) -> tuple[str, ...] | None:
    """List loaded module paths from this retained Windows Popen handle."""
    if os.name != "nt" or process is None or getattr(process, "_handle", None) is None:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
        enum = psapi.EnumProcessModulesEx
        enum.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD,
                         ctypes.POINTER(wintypes.DWORD), wintypes.DWORD)
        enum.restype = wintypes.BOOL
        namefn = psapi.GetModuleFileNameExW
        namefn.argtypes = (wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
        namefn.restype = wintypes.DWORD
        handle = wintypes.HANDLE(int(process._handle))
        modules, needed = (wintypes.HMODULE * 1024)(), wintypes.DWORD()
        if (not enum(handle, modules, ctypes.sizeof(modules), ctypes.byref(needed), 3)
                or not 0 < needed.value <= ctypes.sizeof(modules)
                or needed.value % ctypes.sizeof(wintypes.HMODULE) != 0):
            return None
        paths = []
        for module in modules[:needed.value // ctypes.sizeof(wintypes.HMODULE)]:
            buffer = ctypes.create_unicode_buffer(32768)
            count = namefn(handle, module, buffer, len(buffer))
            if not 0 < count < len(buffer):
                return None
            paths.append(buffer.value)
        return tuple(sorted(set(paths), key=lambda value: os.path.normcase(value)))
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return None


def _verify_paired_loaded_modules(
    paths: tuple[str, ...], runtime_bin: Path, manifest_rows: tuple[tuple[str, int, str], ...],
) -> dict[str, Any] | None:
    """Verify loaded llama/CUDA modules against the stock manifest roster."""
    import stat

    try:
        root = runtime_bin.resolve(strict=True)
        expected = {name.casefold(): (name, size, digest) for name, size, digest in manifest_rows}
        if len(expected) != len(manifest_rows) or not root.is_dir() or root.is_symlink():
            return None
        loaded: dict[str, str] = {}
        for raw in paths:
            if type(raw) is not str or not Path(raw).is_absolute():
                return None
            path = Path(raw)
            name = path.name.casefold()
            if name not in expected:
                if name.startswith(("llama-", "llama.", "ggml-", "ggml.", "cublas", "cudart")) and name.endswith((".dll", ".exe")):
                    return None
                continue
            filename, size, expected_sha = expected[name]
            member = root / filename
            if (path.is_symlink() or member.is_symlink()
                    or os.path.normcase(str(path.resolve(strict=True))) != os.path.normcase(str(member.resolve(strict=True)))):
                return None
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_size != size:
                return None
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
                        before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns):
                    return None
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                after_open = os.fstat(stream.fileno())
            after = path.stat()
            if (digest != expected_sha or (after_open.st_dev, after_open.st_ino, after_open.st_size,
                    after_open.st_mtime_ns) != (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                    or (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
                        before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)):
                return None
            loaded[name] = digest
        if not _PAIRED_CUDA_REQUIRED_MODULES.issubset(loaded):
            return None
        payload = {"schema": "hub-paired-loaded-runtime-closure/1",
                   "runtime_revision": "30b3543c9438d7a05f3e085a2e232e2b071ad974",
                   "loaded_modules": dict(sorted(loaded.items()))}
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {**payload, "loaded_modules_sha256": hashlib.sha256(canonical).hexdigest()}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return None


def catalog_pinned_model_entry(logical: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Bind exact catalog files to their digest when the route omits it."""
    asset = MANAGED_MODEL_ASSETS.get(logical)
    if asset and entry.get("model_filename") == asset[2]:
        expected = entry.get("model_sha256")
        if expected is not None and expected != asset[4]:
            raise ValueError(f"Configured model digest conflicts with the pinned catalog: {logical}")
        if expected is None:
            return {**entry, "model_sha256": asset[4]}
    return entry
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
    if sys.platform != "win32":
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
# Separate, verified SYCL archive for the isolated iGPU preprocessing worker.
# Foreground SYCL and CPU retain their existing b10964 pin.
SYCL_PREPROCESSING_VERSION = "b13584"
SYCL_PREPROCESSING_WINDOWS_X64 = (
    "llama-b13584-bin-win-sycl-x64.zip",
    "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915",
    "zip",
)
# Exact b13871 stock OpenVINO 2026.5.1 archive. This is a package pin,
# not evidence that a running process or model was placed on physical NPU.
OPENVINO_NPU_PREPROCESSING_VERSION = "b13871"
OPENVINO_NPU_PREPROCESSING_DEVICE = "OPENVINO2"
OPENVINO_NPU_PREPROCESSING_ENV = ("GGML_OPENVINO_DEVICE", "NPU")
OPENVINO_NPU_PREPROCESSING_WINDOWS_X64 = (
    "llama-b13871-bin-win-openvino-2026.5.1-x64.zip",
    "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6",
    "zip",
)
CUDA_VERSION = "b13584"
CUDA_WINDOWS_X64 = (
    ("llama-b13584-bin-win-cuda-13.5-x64.zip", "3517d60026fdd97df5e972770d32ac14096fe00934a475dadf09d3ad52d573cd", "zip"),
    ("cudart-llama-bin-win-cuda-13.5-x64.zip", "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba", "zip"),
)


def llama_cpp_managed_selected(config: dict[str, Any]) -> bool:
    ollama = config.get("ollama", {})
    llama = config.get("llama_cpp", {})
    ollama = ollama if isinstance(ollama, dict) else {}
    llama = llama if isinstance(llama, dict) else {}
    separate_lazy_routes = (
        llama.get("lazy_load_models") is True
        and llama.get("managed_with_ollama") is not True
        and llama.get("fallback_to_ollama") is False
        and llama.get("allow_cpu_fallback") is False
        and bool(managed_model_names(llama))
    )
    return (str(llama.get("mode", "auto")).strip().lower() == "on"
            and (not bool(ollama.get("enabled", False)) or separate_lazy_routes))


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
        if llama_cpp_managed_selected(config):
            return "ollama + llama.cpp (resident CUDA routes)"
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


def qualified_sycl_device(output: str, expected_name: str) -> str | None:
    """Never infer integrated placement from a SYCL ordinal alone."""
    def normalized(name: str) -> str:
        return " ".join(re.sub(r"\((?:r|tm)\)", "", name, flags=re.I).casefold().split())

    expected = normalized(expected_name)
    matches = []
    for line in output.splitlines():
        match = re.match(r"^\s*(SYCL\d+):\s*(.*?)\s*$", line, re.I)
        if match:
            name = re.sub(r"\s*\(\d+\s*(?:MiB|GiB|MB|GB).*\)$", "", match[2], flags=re.I)
            if expected and normalized(name) == expected:
                matches.append(match[1].upper())
    return matches[0] if len(matches) == 1 else None


class LlamaCppManagedRuntime:
    """Install and supervise the loopback llama-server selected by mode=on."""

    _supports_dedicated_cpu = False

    def __init__(self, config: dict[str, Any]):
        require_non_vulkan_model_backend(config)
        self.config = config
        server = config.get("server", {}) if isinstance(config.get("server", {}), dict) else {}
        llama = config.get("llama_cpp", {}) if isinstance(config.get("llama_cpp", {}), dict) else {}
        features = config.get("features", {}) if isinstance(config.get("features", {}), dict) else {}
        model_routes = config.get("models", {}) if isinstance(config.get("models", {}), dict) else {}
        vision_model = model_routes.get("vision")
        self.vision_model_logical = (
            vision_model
            if features.get("vision", True) is not False
            and isinstance(vision_model, str)
            and vision_model.strip()
            else None
        )
        self.state_dir = Path(str(server.get("state_dir", "~/.local-ai-hub/state"))).expanduser().resolve()
        self.llama_config = llama
        self._preprocessing_igpu = config.get("_preprocessing_igpu")
        self._preprocessing_igpu = self._preprocessing_igpu if isinstance(self._preprocessing_igpu, dict) else None
        self._preprocessing_cuda = config.get("_preprocessing_cuda")
        self._preprocessing_cuda = self._preprocessing_cuda if isinstance(self._preprocessing_cuda, dict) else None
        self._preprocessing_cpu = config.get("_preprocessing_cpu")
        self._preprocessing_cpu = self._preprocessing_cpu if isinstance(self._preprocessing_cpu, dict) else None
        raw_preprocessing_npu = config.get("_preprocessing_npu")
        if "_preprocessing_npu" in config and not isinstance(raw_preprocessing_npu, dict):
            raise ValueError("Pinned NPU preprocessing marker must be an object")
        self._preprocessing_npu = raw_preprocessing_npu if isinstance(raw_preprocessing_npu, dict) else None
        if self._preprocessing_npu is not None:
            if (self._preprocessing_npu.get("device") != OPENVINO_NPU_PREPROCESSING_DEVICE
                    or any(route is not None for route in (
                        self._preprocessing_igpu, self._preprocessing_cuda, self._preprocessing_cpu
                    ))):
                raise ValueError("Pinned NPU preprocessing requires the exclusive OPENVINO2 route marker")
        backend = llama.get("backend", "auto")
        if not isinstance(backend, str) or (
                backend not in {"auto", "cuda"} and not (self._supports_dedicated_cpu and backend == "cpu")):
            raise ValueError("llama_cpp.backend must be auto or cuda")
        self.cuda_selected = backend == "cuda"
        if self._preprocessing_npu is not None and self.cuda_selected:
            raise ValueError("Pinned NPU preprocessing refuses a competing CUDA backend")
        runtime_name = f"llama.cpp-{CUDA_VERSION}-cuda" if self.cuda_selected else f"llama.cpp-{LLAMA_VERSION}"
        self.runtime_dir = self.state_dir / "runtime" / runtime_name
        configured_model_dir = llama.get("model_dir")
        self.model_dir = (
            Path(configured_model_dir).expanduser().resolve()
            if isinstance(configured_model_dir, str) and configured_model_dir.strip()
            else self.state_dir / "models" / "llama.cpp"
        )
        if self._preprocessing_npu is not None:
            self.runtime_dir = self.runtime_dir.with_name(
                f"llama.cpp-{OPENVINO_NPU_PREPROCESSING_VERSION}-openvino-npu-preprocessing"
            )
            self.model_dir = Path(self._preprocessing_npu["model_dir"]).resolve()
        if self._preprocessing_igpu is not None:
            self.runtime_dir = self.runtime_dir.with_name(f"llama.cpp-{SYCL_PREPROCESSING_VERSION}-preprocessing")
            self.model_dir = Path(self._preprocessing_igpu["model_dir"]).resolve()
        if self._preprocessing_cuda is not None:
            self.runtime_dir = self.runtime_dir.with_name(runtime_name + "-preprocessing")
            self.model_dir = Path(self._preprocessing_cuda["model_dir"]).resolve()
        if self._preprocessing_cpu is not None:
            self.runtime_dir = self.runtime_dir.with_name(runtime_name + "-preprocessing-cpu")
            self.model_dir = Path(self._preprocessing_cpu["model_dir"]).resolve()
        filename = str(llama.get("managed_model_filename", DEFAULT_MANAGED_MODEL_FILENAME)).strip()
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
        if self._preprocessing_npu is not None:
            self.pid_path = self.state_dir / "llama.cpp.preprocessing-npu.pid"
            self.mode_path = self.state_dir / "llama.cpp.preprocessing-npu-mode"
            self.log_path = self.state_dir / "logs" / "llama.cpp-preprocessing-npu.log"
        if self._preprocessing_igpu is not None:
            self.pid_path = self.state_dir / "llama.cpp.preprocessing.pid"
            self.mode_path = self.state_dir / "llama.cpp.preprocessing-mode"
            self.log_path = self.state_dir / "logs" / "llama.cpp-preprocessing.log"
        if self._preprocessing_cuda is not None:
            self.pid_path = self.state_dir / "llama.cpp.preprocessing-cuda.pid"
            self.mode_path = self.state_dir / "llama.cpp.preprocessing-cuda-mode"
            self.log_path = self.state_dir / "logs" / "llama.cpp-preprocessing-cuda.log"
        if self._preprocessing_cpu is not None:
            self.pid_path = self.state_dir / "llama.cpp.preprocessing-cpu.pid"
            self.mode_path = self.state_dir / "llama.cpp.preprocessing-cpu-mode"
            self.log_path = self.state_dir / "logs" / "llama.cpp-preprocessing-cpu.log"
        self._lock = threading.RLock()
        self._managed_process: subprocess.Popen[Any] | None = None
        self._managed_process_identity: dict[str, Any] | None = None
        self._managed_device: str | None = None
        self._managed_child_environment: dict[str, str] = {}
        self._vision_preset_proof: dict[str, Any] | None = None
        self._verified_preset_drafts: dict[str, dict[str, Any]] = {}
        self._retry_after = 0.0
        self._last_error = ""
        self._moe_ram_cache_plan: dict[str, Any] | None = None
        self._moe_ram_cache_cap_mib: int | None = None
        self._startup_failure_reason: str | None = None
        self._startup_attempted = False
        self._startup_cleanup_confirmed = False
        self._owned_startup_generation: tuple[str, int, int] | None = None
        self._recovery_routes: dict[str, dict[str, Any]] = {}
        self._prepared_recovery_routes: dict[str, dict[str, Any]] = {}
        self._recovery_process: subprocess.Popen[Any] | None = None
        self._runner_option_cache: dict[tuple[str, tuple[int, ...]], frozenset[str]] = {}

    @staticmethod
    def _host_platform() -> tuple[str, str]:
        system = platform.system().lower()
        os_name = "win32" if system == "windows" else "darwin" if system == "darwin" else "linux" if system == "linux" else system
        machine = platform.machine().lower()
        arch = {"amd64": "amd64", "x86_64": "x86_64", "aarch64": "aarch64", "arm64": "arm64"}.get(machine, machine)
        return os_name, arch

    def _runner_options(self, binary: Path) -> frozenset[str]:
        """Return CLI options advertised by this exact runner, with pinned fallback."""
        from .model_file_identity import model_file_stat_identity

        cache_key: tuple[str, tuple[int, ...]] | None = None

        def observe() -> tuple[str, tuple[int, ...]]:
            resolved = binary.resolve(strict=True)
            info = resolved.stat()
            identity = model_file_stat_identity(resolved)
            if (not stat.S_ISREG(info.st_mode) or info.st_size <= 0
                    or len(identity) != 6 or any(type(value) is not int for value in identity)
                    or identity[0] <= 0 or identity[1] <= 0 or identity[-1] <= 0
                    or identity[:5] != (info.st_dev, info.st_ino, info.st_size,
                                         info.st_mtime_ns, info.st_ctime_ns)
                    or binary.resolve(strict=True) != resolved):
                raise ValueError("managed runner identity unavailable or changed")
            return str(resolved), identity

        try:
            cache_key = observe()
            cached = self._runner_option_cache.get(cache_key)
            if cached is not None:
                if observe() != cache_key:
                    raise ValueError("managed runner identity changed")
                return cached
            result = run_hidden(
                [cache_key[0], "--help"], capture_output=True, timeout=3.0,
                check=False, text=True, errors="replace", max_output_bytes=1_000_000,
                **hidden_run_kwargs(),
            )
            help_text = (result.stdout or "") + "\n" + (result.stderr or "")
            if (result.returncode == 0 and not getattr(result, "stdout_truncated", False) and not getattr(result, "stderr_truncated", False)
                    and len(help_text) <= 1_000_000):
                option_set = {"--" + name for name in re.findall(r"(?<![A-Za-z0-9])--([a-z0-9]+(?:-[a-z0-9]+)*)", help_text)}
                if re.search(r"\bLLAMA_MOE_RAM_CACHE_MIB\b", help_text):
                    option_set.add("env:LLAMA_MOE_RAM_CACHE_MIB")
                if "--spec-type" in option_set:
                    for spec_type in ("draft-dspark", "draft-mtp", "draft-dflash2"):
                        if re.search(r"\b" + spec_type + r"\b", help_text):
                            option_set.add("spec-type:" + spec_type)
                from .preprocessing_speculative_presets import (
                    RUNNER_CAPABILITY, RUNNER_SHA256, short_speculation_requested,
                )
                configured = getattr(self, "llama_config", {}).get("models", {})
                if (getattr(self, "_preprocessing_cuda", None) is not None and isinstance(configured, dict)
                        and any(isinstance(entry, dict) and short_speculation_requested(entry)
                                for entry in configured.values())
                        and self._sha256(Path(cache_key[0])) == RUNNER_SHA256):
                    option_set.add(RUNNER_CAPABILITY)
                options = frozenset(option_set)
            else:
                options = frozenset()
            if observe() != cache_key:
                raise ValueError("managed runner changed during option probe")
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
            options = frozenset()
            # Unknown or changed artifacts cannot inherit optional flags.
            cache_key = None
        if not options:
            # The packaged builds have a known minimum surface. Optional newer
            # flags are never inferred from version labels or user config.
            options = frozenset({
                "--load-mode", "--lazy-mode", "--no-repack", "--no-host", "--fit", "--cache-type-k", "--cache-type-v", "--flash-attn",
                "--batch-size", "--ubatch-size", "--spec-type", "--spec-draft-n-max", "--model-draft",
                "--n-cpu-moe",
            })
            if self.cuda_selected:
                options |= frozenset({"--moe-cache-mib"})
        self._runner_option_cache = {cache_key: options} if cache_key is not None else {}
        return options

    def adaptive_moe_fit_for_model(self, model: str, *, task_strategy: str | None = None) -> bool:
        """Whether the pinned managed CUDA route will let the runner fit this model."""
        models = self.llama_config.get("models", {})
        entry = models.get(str(model or "").strip()) if isinstance(models, dict) else None
        return bool(
            self.cuda_selected and CUDA_VERSION == "b13584"
            and isinstance(entry, dict) and entry.get("moe_cache_fit") is True
            and (entry.get("n_cpu_moe") is None or entry.get("moe_cache_mib") is None)
        )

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
        # Large weights need a realistic transfer window, unlike small runtime archives.
        time_limit = max(1800, max_bytes // (1024 * 1024) + 600)
        deadline = time.monotonic() + time_limit
        try:
            request = Request(url, headers={"User-Agent": "Local-AI-Hub/4"})
            with urlopen(request, timeout=timeout) as response, partial.open("wb") as output:
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Download exceeded the {time_limit}-second limit: {urlsplit(url).hostname}")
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
        with tarfile.open(archive, "r:gz") as tar_bundle:
            for member in tar_bundle.getmembers():
                expanded += max(0, member.size)
                if expanded > MAX_EXTRACTED_BYTES:
                    raise RuntimeError("llama.cpp archive exceeded the extraction size limit")
                target = cls._safe_member(destination, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise RuntimeError(f"Links and special files are not allowed in llama.cpp archives: {member.name}")
                tar_source = tar_bundle.extractfile(member)
                if tar_source is None:
                    raise RuntimeError(f"Could not read llama.cpp archive member: {member.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar_source, target.open("wb") as output:
                    shutil.copyfileobj(tar_source, output, length=1024 * 1024)
                target.chmod(member.mode & 0o777)

    def _reuse_verified_runtime_archive(self, archive: Path, digest: str) -> bool:
        """Reuse the exact foreground archive for an isolated worker, without sharing presets."""
        worker_name = self.runtime_dir.name
        suffix = next((value for value in ("-preprocessing-cpu", "-preprocessing")
                       if worker_name.endswith(value)), None)
        if suffix is None:
            return False
        sibling = self.runtime_dir.with_name(worker_name[:-len(suffix)])
        source = sibling / archive.name
        if sibling.is_symlink() or source.is_symlink() or not source.is_file():
            return False
        if self._sha256(source) != digest:
            return False
        try:
            os.link(source, archive)
        except OSError:
            # Mounted cross-device locations may not support hard links.
            shutil.copy2(source, archive)
        return True

    def provision(self, *, allow_download: bool = True, allow_model_download: bool = False) -> Path:
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        gpus = (self.config.get("_hardware", {}) or {}).get("gpus", [])
        assets: tuple[tuple[str, str, str], ...]
        if self._preprocessing_npu is not None:
            if (self._host_platform() != ("win32", "amd64")
                    or self._preprocessing_npu.get("device") != OPENVINO_NPU_PREPROCESSING_DEVICE
                    or any(route is not None for route in (
                        self._preprocessing_igpu, self._preprocessing_cuda, self._preprocessing_cpu
                    ))):
                raise RuntimeError("Pinned OpenVINO NPU preprocessing requires Windows x64 and exclusive OPENVINO2")
            assets = (OPENVINO_NPU_PREPROCESSING_WINDOWS_X64,)
            version = OPENVINO_NPU_PREPROCESSING_VERSION
        elif self._preprocessing_igpu is not None:
            intel_gpu = any("intel" in str(row.get("vendor", "")).lower()
                            or "intel" in str(row.get("name", "")).lower()
                            for row in gpus if isinstance(row, dict))
            if (self._host_platform() != ("win32", "amd64") or not intel_gpu
                    or self.cuda_selected):
                raise RuntimeError("Isolated SYCL preprocessing requires Windows x64 and a detected Intel GPU")
            assets = (SYCL_PREPROCESSING_WINDOWS_X64,)
            version = SYCL_PREPROCESSING_VERSION
        elif self.cuda_selected:
            nvidia_gpu = any("nvidia" in str(row.get("vendor", "")).lower() for row in gpus if isinstance(row, dict))
            if self._host_platform() != ("win32", "amd64") or not nvidia_gpu:
                raise RuntimeError("Managed CUDA llama.cpp requires Windows x64 and a detected NVIDIA GPU")
            assets = CUDA_WINDOWS_X64
            version = CUDA_VERSION
        else:
            selected_asset = self.runtime_asset()
            intel_gpu = os.name == "nt" and any(
                "intel" in str(row.get("vendor", "")).lower() or "intel" in str(row.get("name", "")).lower()
                for row in gpus if isinstance(row, dict)
            )
            if intel_gpu and self._preprocessing_cpu is None and self._host_platform() == ("win32", "amd64"):
                selected_asset = SYCL_WINDOWS_X64
            assets = (selected_asset,)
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
                        if not allow_download:
                            raise RuntimeError(f"Managed runtime archive is not provisioned: {asset}")
                        archive.unlink(missing_ok=True)
                        if not self._reuse_verified_runtime_archive(archive, digest):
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
        if self._uses_global_model_file():
            if self.model_path.is_symlink() or self.model_path.resolve().parent != self.model_dir.resolve():
                raise RuntimeError("The configured managed model cannot be a link outside its model directory")
            if self.managed_model_sha256 is not None:
                if not self.model_path.is_file() or not self._verify_model_asset_once(self.model_path, self.managed_model_sha256):
                    raise RuntimeError("The configured managed model is missing or has the wrong SHA-256 digest")
            elif self.model_path.name == DEFAULT_MANAGED_MODEL_FILENAME:
                raise RuntimeError("Default managed model is not provisioned; configure a model route and SHA-256")
            elif not self.model_path.is_file():
                raise RuntimeError(f"The configured local managed model is missing: {self.model_path.name}")
        if allow_download and allow_model_download:
            self._provision_catalog_models()
        if self._configured_routes()[1]:
            self._write_preset()
        return binary

    def _provision_catalog_models(self) -> None:
        features = self.config.get("features", {})
        models = self.llama_config.get("models", {})
        if not isinstance(features, dict) or features.get("pull_models_during_setup") is not True:
            return
        if not isinstance(models, dict):
            return
        for logical in managed_model_names(self.llama_config):
            entry = models.get(logical)
            asset = MANAGED_MODEL_ASSETS.get(logical)
            if not isinstance(entry, dict) or asset is None:
                continue
            repo, revision, filename, size, digest = asset
            if entry.get("model_filename") != filename:
                continue
            if entry.get("model_sha256") not in (None, digest):
                continue  # explicit custom digest, not a catalog artifact
            target = self.model_dir / filename
            if target.is_symlink() or target.resolve().parent != self.model_dir.resolve():
                raise RuntimeError(f"Managed model path is not a regular local asset: {filename}")
            if target.is_file():
                if target.stat().st_size != size:
                    raise RuntimeError(f"Existing managed model has an unexpected size: {filename}")
                continue
            if target.exists() or shutil.disk_usage(self.model_dir).free < size + 1024**3:
                raise RuntimeError(f"Insufficient disk space or invalid model path: {filename}")
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{filename}?download=true"
            self._download(url, target, digest, size, timeout=60)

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
        before = path.stat()
        if not stat.S_ISREG(before.st_mode) or before.st_size < 0:
            raise OSError("Model artifact is not a regular file")

        def identity(info: os.stat_result, *, cross_source: bool = False) -> tuple[int, ...]:
            change = info.st_ctime_ns
            # Windows path stat and descriptor fstat may report different
            # change times. Compare the stable birth time across sources,
            # retaining each source's own change time before/after reading.
            if cross_source and os.name == "nt":
                birth = getattr(info, "st_birthtime_ns", None)
                if sys.version_info >= (3, 12) and type(birth) is not int:
                    raise OSError("Stable Windows artifact birth time is unavailable")
                if birth is not None:
                    change = birth
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, change)

        # Unbuffered reads prevent a shrinking/growing file from making even
        # raw prefetch extend beyond the observed size and one EOF witness.
        with path.open("rb", buffering=0) as source:
            opened = os.fstat(source.fileno())
            if not stat.S_ISREG(opened.st_mode) or identity(opened, cross_source=True) != identity(before, cross_source=True):
                raise OSError("Model artifact changed before hashing")
            if sys.platform == "win32" and before.st_size >= 8 * 1024 * 1024:
                from .windows_model_digest import sha256_stream
                result: str = sha256_stream(source, expected_size=before.st_size)
            else:
                digest = hashlib.sha256()
                remaining = before.st_size
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk or len(chunk) > remaining:
                        raise OSError("Incomplete model artifact read")
                    remaining -= len(chunk)
                    digest.update(chunk)
                if source.read(1):
                    raise OSError("Model artifact grew while hashing")
                result = digest.hexdigest()
            if identity(os.fstat(source.fileno())) != identity(opened) or identity(path.stat()) != identity(before):
                raise OSError("Model artifact changed while hashing")
        return result

    def _verify_model_asset_once(self, path: Path, expected: str, *, model_dir: Path | None = None) -> bool:
        """Verify installed GGUF bytes once per process and exact artifact identity."""
        from .model_file_identity import (
            MODEL_VERIFICATION_CACHE, ModelFileChangeTimeUnavailable, model_file_stat_identity,
        )

        try:
            resolved = path.resolve(strict=True)
            model_dir = (model_dir if model_dir is not None else self.model_dir).resolve(strict=True)
            hardlink_identity: tuple[int, ...] | None = None

            def observe() -> tuple[int, ...]:
                if (path.is_symlink() or path.resolve(strict=True) != resolved
                        or resolved.parent != model_dir or not path.is_file()):
                    raise ValueError("unsafe managed model asset")
                identity: tuple[int, ...] = model_file_stat_identity(resolved)
                if hardlink_identity is not None and identity != hardlink_identity:
                    raise ValueError("managed hardlink identity changed")
                return identity

            key: tuple[Any, ...] = ("managed-gguf", str(resolved), expected)
            info = resolved.stat()
            # A second configured pathname may name the very same physical
            # GGUF (not merely equal bytes). Share its process-local SHA
            # verification only for a positively observed ordinary hardlink.
            # Every caller still observes its own configured contained path.
            if (stat.S_ISREG(info.st_mode) and info.st_nlink > 1
                    and type(info.st_dev) is int and info.st_dev > 0
                    and type(info.st_ino) is int and info.st_ino > 0):
                try:
                    identity = observe()
                except ModelFileChangeTimeUnavailable:
                    # Preserve explicit uncached verification when the native
                    # change-time evidence is unavailable; never share it.
                    pass
                else:
                    if identity[:5] != (info.st_dev, info.st_ino, info.st_size,
                                         info.st_mtime_ns, info.st_ctime_ns):
                        raise ValueError("managed hardlink identity changed")
                    if len(identity) == 6 and type(identity[-1]) is int and identity[-1] > 0:
                        hardlink_identity = identity
                        key = ("managed-gguf-hardlink", info.st_dev, info.st_ino, expected)

            def verify() -> bool:
                if self._sha256(resolved) != expected:
                    raise ValueError("managed model SHA-256 mismatch")
                return True

            if hardlink_identity is not None:
                # A cross-path digest must never fall back to an uncached
                # result if its strong file observation is lost mid-call.
                result, _ = MODEL_VERIFICATION_CACHE.verify_with_observation(
                    key, observe=observe, verify=verify, require_reliable_observation=True,
                )
                return result is True
            return MODEL_VERIFICATION_CACHE.verify(key, observe=observe, verify=verify) is True
        except (OSError, ValueError, RuntimeError):
            return False

    @staticmethod
    def _lazy_asset_stat(path: Path) -> list[int]:
        st = path.stat()
        return [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_dev]

    def lazy_model_listing(self) -> list[dict[str, Any]]:
        """List exactly verified local assets without starting or hashing a model."""
        if self.llama_config.get("lazy_load_models") is not True:
            return []
        try:
            receipt = json.loads((self.runtime_dir / ".lazy-assets.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(receipt, dict):
            return []
        rows = []
        configured = self.llama_config.get("models", {})
        for name in managed_model_names(self.llama_config):
            entry = configured.get(name, {})
            record = receipt.get(name)
            if not isinstance(record, dict) or not isinstance(entry, dict):
                continue
            try:
                entry = catalog_pinned_model_entry(name, entry)
            except ValueError:
                continue
            filename, digest = entry.get("model_filename"), entry.get("model_sha256")
            if not filename or not digest or record.get("filename") != filename or record.get("sha256") != digest:
                continue
            try:
                directory = self._route_model_dir(entry)
                path = directory / filename
                if path.is_symlink() or path.resolve().parent != directory or not path.is_file():
                    continue
                identity = self._lazy_asset_stat(path)
                if identity != record.get("stat"):
                    continue
            except (OSError, ValueError, TypeError):
                continue
            rows.append({"name": name, "backend": "llama.cpp-cuda", "installed": True,
                         "size": identity[0], "digest": digest, "context_length": entry.get("context_length")})
        return rows

    def _route_model_dir(self, entry: dict[str, Any]) -> Path:
        """Resolve an explicitly selected directory for this route's model file."""
        configured = entry.get("model_dir")
        if configured is None:
            return self.model_dir.resolve()
        if not isinstance(configured, str) or not configured.strip() or not Path(configured).is_absolute():
            raise ValueError("Managed route model_dir must be an absolute directory")
        directory = Path(configured).resolve(strict=True)
        if (any(profile is not None for profile in
                (self._preprocessing_igpu, self._preprocessing_cuda, self._preprocessing_cpu))
                and directory != self.model_dir.resolve()):
            raise ValueError("Preprocessing model_dir must remain inside its isolated profile")
        if not directory.is_dir():
            raise ValueError("Managed route model_dir must be a directory")
        return directory

    def verified_preset_model_digest(self, model: str) -> str | None:
        """Return a startup-verified asset digest while its preset and file remain unchanged."""
        proof = getattr(self, "_verified_preset_models", {}).get(model)
        if not isinstance(proof, dict):
            return None
        try:
            from .model_file_identity import model_file_stat_identity
            entry = self.llama_config.get("models", {}).get(model, {})
            if not isinstance(entry, dict):
                return None
            entry = catalog_pinned_model_entry(model, entry)
            path = proof["path"]
            if (not isinstance(entry, dict) or entry.get("model_filename") != path.name
                    or entry.get("model_sha256") != proof["digest"]
                    or path.is_symlink() or path.resolve().parent != self._route_model_dir(entry)
                    or model_file_stat_identity(path) != proof["stat"]
                    or model_file_stat_identity(self.runtime_dir / "hub.models.ini") != proof["preset_stat"]):
                return None
            return str(proof["digest"])
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def launched_model_digest(self, model: str) -> str | None:
        """Return the artifact verified before this owned process was launched."""
        identity = self.process_identity()
        snapshot = getattr(self, "_launched_model_digests", None)
        if identity is None or not isinstance(snapshot, tuple) or snapshot[0] != identity:
            return None
        digest = snapshot[1].get(model)
        return digest if digest and self.verified_preset_model_digest(model) == digest else None

    def verified_preset_draft_digest(self, model: str) -> str | None:
        """Return the exact draft artifact verified with this unchanged preset."""
        proof = getattr(self, "_verified_preset_drafts", {}).get(model)
        identity = self.process_identity()
        launched = getattr(self, "_launched_draft_digests", None)
        if not isinstance(proof, dict):
            return None
        if identity is not None and (not isinstance(launched, tuple) or launched[0] != identity
                or not isinstance(launched[1], dict) or launched[1].get(model) != proof.get("digest")):
            return None
        try:
            from .model_file_identity import model_file_stat_identity
            entry = self.llama_config.get("models", {}).get(model, {})
            if not isinstance(entry, dict):
                return None
            entry = catalog_pinned_model_entry(model, entry)
            path = proof["path"]
            preset = self.runtime_dir / "hub.models.ini"
            if (not isinstance(entry, dict) or entry.get("spec_draft_model_filename") != path.name
                    or entry.get("spec_draft_model_sha256") != proof["digest"]
                    or path.is_symlink() or path.resolve().parent != self._route_model_dir(entry)
                    or model_file_stat_identity(path) != proof["stat"]
                    or model_file_stat_identity(preset) != proof["preset_stat"]):
                return None
            return str(proof["digest"])
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def _configured_routes(self) -> tuple[int, list[tuple[str, str]]]:
        models = self.llama_config.get("models", {})
        selected = managed_model_names(self.llama_config)
        if ("managed_model_logical" in self.llama_config or "managed_model_logicals" in self.llama_config) and (
            not selected or not isinstance(models, dict)
            or any(not isinstance(models.get(name), dict) or "vl" in name.lower() for name in selected)
        ):
            raise ValueError("llama_cpp.managed_model_logical or managed_model_logicals must identify unique configured text models")
        rows: list[tuple[str, str]] = []
        port = 12438
        if isinstance(models, dict):
            for logical, entry in models.items():
                if selected and logical not in selected:
                    continue
                if not isinstance(entry, dict):
                    continue
                if "vl" in str(logical).lower() and logical != self.vision_model_logical:
                    continue
                url = urlsplit(str(entry.get("url", "")))
                if url.hostname in {"localhost", "127.0.0.1", "::1"}:
                    port = int(url.port or (443 if url.scheme == "https" else 80))
                alias = entry.get("served_model", logical)
                if not isinstance(alias, str) or not valid_managed_alias(alias):
                    raise ValueError(f"Invalid managed llama.cpp served alias for {logical}")
                if alias in {item[0] for item in rows}:
                    raise ValueError(f"Duplicate managed llama.cpp served alias: {alias}")
                rows.append((alias, str(logical)))
        return port, rows

    def _uses_global_model_file(self) -> bool:
        models = self.llama_config.get("models")
        selected = managed_model_names(self.llama_config)
        if not isinstance(models, dict) or not models:
            return True
        entries = [models.get(name) for name in selected] if selected else list(models.values())
        if not entries:
            return True
        for entry in entries:
            if not isinstance(entry, dict):
                return True
            filename = entry.get("model_filename")
            if filename is None or filename == self.model_path.name:
                return True
        return False

    def _write_preset(
        self, device: str | None = None, *, supported_options: frozenset[str] | None = None,
        require_capabilities: bool = False,
    ) -> None:
        self._adaptive_direct_io_selected = False
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        _, aliases = self._configured_routes()
        if not aliases:
            raise RuntimeError("No managed llama.cpp model route is configured")
        cache_types = {"f16", "q4_0", "q4_1", "iq4_nl"}
        cache_options: list[str] = []
        for key, option in (("cache_type_k", "cache-type-k"), ("cache_type_v", "cache-type-v")):
            value = self.llama_config.get(key, "q4_0")
            if not isinstance(value, str) or value not in cache_types:
                raise ValueError(f"Invalid llama.cpp {option} cache type")
            cache_options.append(f"{option} = {value}")
        configured_models = self.llama_config.get("models", {})
        if self.managed_model_sha256 is not None and len(managed_model_names(self.llama_config)) != 1 and isinstance(configured_models, dict):
            logical_models = [name for name, entry in configured_models.items() if isinstance(entry, dict) and "vl" not in str(name).lower()]
            if len(logical_models) > 1:
                raise ValueError("A custom managed model may serve only one logical model")

        model_dir = self.model_dir.resolve()
        lazy_assets: dict[str, dict[str, Any]] = {}
        verified_models: dict[str, dict[str, Any]] = {}
        verified_drafts: dict[str, dict[str, Any]] = {}
        verified_asset_stats: dict[Path, tuple[int, ...]] = {}
        vision_assets: dict[str, dict[str, Any]] = {}
        self._vision_preset_proof = None
        lazy_policy = self.llama_config.get("lazy_load_models") is True

        def asset_path(entry: dict[str, Any], filename_key: str, digest_key: str, *, default: Path | None = None, vision: bool = False) -> Path | None:
            filename = entry.get(filename_key)
            if filename is None:
                return default
            if not isinstance(filename, str) or not filename or Path(filename).name != filename or not filename.lower().endswith(".gguf"):
                raise ValueError(f"Invalid llama.cpp managed asset filename: {filename_key}")
            directory = self._route_model_dir(entry) if filename_key == "model_filename" else model_dir
            path = directory / filename
            if path.is_symlink() or path.resolve().parent != directory:
                raise ValueError(f"The configured {filename_key} must be a regular file inside the managed model directory")
            expected = entry.get(digest_key)
            if expected is not None and (
                not isinstance(expected, str) or len(expected) != 64
                or any(char not in "0123456789abcdef" for char in expected)
            ):
                raise ValueError(f"Invalid llama.cpp managed asset digest: {digest_key}")
            if not path.is_file():
                raise RuntimeError(f"The configured llama.cpp asset is missing: {filename}")
            resolved = path.resolve()
            lazy = lazy_policy and filename_key == "model_filename"
            strong_before = None
            if filename_key == "model_filename" and expected is not None:
                from .model_file_identity import model_file_stat_identity
                try:
                    strong_before = model_file_stat_identity(resolved)
                except OSError:
                    pass
            before = self._lazy_asset_stat(resolved) if lazy or (filename_key == "model_filename" and expected is not None) or vision else None
            if expected is not None and not (
                    self._verify_model_asset_once(path, expected) if directory == model_dir
                    else self._verify_model_asset_once(path, expected, model_dir=directory)):
                raise RuntimeError(f"The configured llama.cpp asset has the wrong SHA-256 digest: {filename}")
            if before is not None:
                if before != self._lazy_asset_stat(resolved):
                    raise RuntimeError(f"Managed model changed during verification: {filename}")
                record = {"filename": filename, "sha256": expected, "stat": before}
                if strong_before is not None:
                    from .model_file_identity import model_file_stat_identity
                    if model_file_stat_identity(resolved) != strong_before:
                        raise RuntimeError(f"Managed model changed during verification: {filename}")
                    verified_asset_stats[resolved] = strong_before
                if lazy:
                    lazy_assets[filename] = record
                if vision:
                    vision_assets[filename_key] = record
            return resolved

        available_options = supported_options or frozenset({
            "--load-mode", "--lazy-mode", "--no-repack", "--no-host", "--fit", "--cache-type-k", "--cache-type-v", "--flash-attn",
            "--batch-size", "--ubatch-size", "--spec-type", "--spec-draft-n-max", "--model-draft",
            "--n-cpu-moe",
            *(set() if not self.cuda_selected else {"--moe-cache-mib"}),
        })

        def require_option(config_key: str, option: str, logical: str, value: Any) -> bool:
            if option in available_options:
                return True
            if option == "--moe-cache-mib" and not self.cuda_selected and not require_capabilities:
                raise ValueError(
                    f"llama.cpp {LLAMA_VERSION} runner does not support moe-cache-mib; "
                    f"the managed CUDA {CUDA_VERSION} runner does"
                )
            if require_capabilities:
                raise ValueError(f"llama.cpp runner does not advertise {option} required by {logical}.{config_key}")
            if option in {"--moe-cache-fit", "--moe-cache-cpu-share"}:
                return False
            raise ValueError(f"llama.cpp runner does not support {option} required by {logical}.{config_key}")

        sections = ["version = 1", "", "[*]", f"n-gpu-layers = {0 if device == 'none' else 99}"]
        if device is not None:
            sections.append(f"device = {device}")
        for key, option in (("threads", "threads"), ("threads_batch", "threads-batch")):
            value = self.llama_config.get(key, 1 if device == "none" else None)
            if value is not None:
                if type(value) is not int or not 1 <= value <= 256:
                    raise ValueError(f"Invalid llama.cpp {key}: expected 1 through 256 threads")
                sections.append(f"{option} = {value}")
        parallel = self.llama_config.get("parallel", 1 if device == "none" else None)
        if parallel is not None:
            if type(parallel) is not int or not 1 <= parallel <= 64:
                raise ValueError("Invalid llama.cpp parallel: expected 1 through 64 slots")
            sections.append(f"parallel = {parallel}")
        sections.extend(cache_options)
        if self._preprocessing_cuda is not None or self._preprocessing_igpu is not None:
            # Distinct project-file requests do not need the native 8 GiB host prompt cache.
            cache_ram = self.config.get("background_gpu", {}).get("prompt_cache_mib", 512)
            if type(cache_ram) is not int or not 0 <= cache_ram <= 8192:
                raise ValueError("Invalid background_gpu.prompt_cache_mib: expected 0 through 8192 MiB")
            if require_capabilities and "--cache-ram" not in (supported_options or ()):
                raise ValueError("llama.cpp preprocessing runner does not advertise --cache-ram")
            sections.append(f"cache-ram = {cache_ram}")
        sections.extend(["models-max = 1", ""])
        default_alias = self._default_alias_for_routes(aliases)
        configured = self.llama_config.get("models", {})
        # Context recovery is text-only. A shared vision alias must never be
        # replaced by a smaller preset without its multimodal projector.
        vision_aliases = {
            str(entry.get("served_model", logical)).strip()
            for logical, entry in configured.items()
            if isinstance(entry, dict) and (logical == self.vision_model_logical
                or "vl" in str(logical).lower() or entry.get("mmproj_filename"))
        } if isinstance(configured, dict) else set()
        recoveries: dict[str, dict[str, Any]] = {}
        alias_contexts: dict[str, int] = {}
        reserved_aliases = {alias for alias, _logical in aliases}
        for alias, logical in aliases:
            entry = configured.get(logical, {}) if isinstance(configured, dict) else {}
            if not isinstance(entry, dict):
                entry = {}
            from .preprocessing_speculative_presets import (
                require_short_speculation_capabilities, short_speculation_options,
            )
            # Validate explicit target/draft identities before resolving local
            # asset paths. This candidate is not an ordinary foreground route.
            short_speculation = short_speculation_options(logical, entry)
            if short_speculation is not None:
                if (self._preprocessing_cuda is None or not self.cuda_selected
                        or type(self.llama_config.get("parallel", 1)) is not int
                        or self.llama_config.get("parallel", 1) != 1
                        or device not in (None, "CUDA0")
                        or (require_capabilities and device != "CUDA0")
                        or any(other != logical and isinstance(other_entry, dict)
                               and str(other_entry.get("served_model", other)).strip() == alias
                               for other, other_entry in configured.items())):
                    raise ValueError("Pinned short preprocessing speculation requires an isolated, unshared CUDA0 route")
                if (logical == "qwen3.5:4b-q4_K_M"
                        and entry.get("preprocessing_speculative_profile") in ("short-q4", "long-q4")
                        and cache_ram != 0):
                    raise ValueError("Pinned Qwen Q4 preprocessing profiles require background_gpu.prompt_cache_mib=0")
                if require_capabilities:
                    require_short_speculation_capabilities(entry, short_speculation, supported_options)
            entry = catalog_pinned_model_entry(logical, entry)
            vision = device == "CUDA0" and logical == self.vision_model_logical and bool(entry.get("mmproj_filename"))
            model_path = asset_path(entry, "model_filename", "model_sha256", default=self.model_path, vision=vision)
            if model_path is None:
                raise ValueError(f"No managed llama.cpp model file is configured for {logical}")
            if model_path in verified_asset_stats:
                verified_models[logical] = {
                    "path": model_path, "digest": entry["model_sha256"],
                    "stat": verified_asset_stats[model_path],
                }
            path_value = str(model_path).replace("\\", "/")
            resolved_model_options: dict[str, str] = {}
            draft_model_path = asset_path(entry, "spec_draft_model_filename", "spec_draft_model_sha256")
            if draft_model_path is not None and draft_model_path in verified_asset_stats:
                verified_drafts[logical] = {
                    "path": draft_model_path, "digest": entry["spec_draft_model_sha256"],
                    "stat": verified_asset_stats[draft_model_path],
                }
            mmproj_path = asset_path(entry, "mmproj_filename", "mmproj_sha256", vision=vision)
            raw_context = entry.get("context_length", 0) if isinstance(entry, dict) else 0
            try:
                context_length = int(raw_context or 0)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Invalid llama.cpp context_length for {logical}") from exc
            if context_length < 0 or isinstance(raw_context, bool) or (isinstance(raw_context, float) and not raw_context.is_integer()):
                raise ValueError(f"Invalid llama.cpp context_length for {logical}")
            alias_contexts[alias] = context_length
            # Isolated workers load only after their own fresh device capacity admission.
            isolated = any(value is not None for value in (self._preprocessing_cuda, self._preprocessing_igpu, self._preprocessing_cpu, self._preprocessing_npu))
            load_on_startup = alias == default_alias and not managed_cuda_admission(self.llama_config) and not isolated
            sections.extend([f"[{alias}]", f"model = {path_value}", f'alias = "{alias}"', f"load-on-startup = {'true' if load_on_startup else 'false'}"])
            if mmproj_path is not None:
                sections.append(f"mmproj = {str(mmproj_path).replace(chr(92), '/')}")
            image_min_tokens = entry.get("image_min_tokens")
            if image_min_tokens is not None:
                if (type(image_min_tokens) is not int or type(raw_context) is not int
                        or not 1 <= image_min_tokens < context_length):
                    raise ValueError(f"Invalid llama.cpp image_min_tokens for {logical}: expected a positive integer below context_length")
                # provision() writes a device-unspecified, non-launch preset first;
                # ensure_running() then writes the actual CUDA0 preset and proof.
                declared_vision = (logical == self.vision_model_logical and self.cuda_selected
                    and self.llama_config.get("mode") == "on" and logical in managed_model_names(self.llama_config)
                    and all(entry.get(key) for key in ("model_filename", "model_sha256", "mmproj_filename", "mmproj_sha256")))
                provision_preview = device is None and not require_capabilities
                if not declared_vision or (not provision_preview and (
                        not vision or set(vision_assets) != {"model_filename", "mmproj_filename"})):
                    raise ValueError(f"llama.cpp image_min_tokens for {logical} requires the selected pinned managed CUDA vision route")
                if require_capabilities and "--image-min-tokens" not in (supported_options or ()):
                    raise ValueError(f"llama.cpp runner does not advertise --image-min-tokens required by {logical}.image_min_tokens")
                sections.append(f"image-min-tokens = {image_min_tokens}")
            reasoning = entry.get("reasoning")
            if reasoning is not None:
                if reasoning != "off" or image_min_tokens is None or not declared_vision:
                    raise ValueError(f"llama.cpp reasoning override requires the selected pinned vision route for {logical}")
                if require_capabilities and "--reasoning" not in (supported_options or ()):
                    raise ValueError(f"llama.cpp runner does not advertise --reasoning required by {logical}.reasoning")
                sections.append("reasoning = off")
                resolved_model_options["reasoning"] = "off"
            if entry.get("spec_type") == "draft-dspark" and require_capabilities:
                require_option("spec_type", "spec-type:draft-dspark", logical, "draft-dspark")
            if draft_model_path is not None:
                if (entry.get("spec_type") not in {"draft-simple", "draft-eagle3", "draft-dflash", "draft-dflash2", "draft-dspark"}
                        and short_speculation is None):
                    raise ValueError(f"Invalid llama.cpp spec_draft_model_filename for {logical}")
                if not require_option("spec_draft_model_filename", "--model-draft", logical, draft_model_path):
                    draft_model_path = None
                else:
                    draft_value = str(draft_model_path).replace("\\", "/")
                    resolved_model_options["model-draft"] = draft_value
                    sections.append(f"model-draft = {draft_value}")
            gpu_layers = entry.get("gpu_layers")
            if gpu_layers is not None:
                if type(gpu_layers) is not int or not 0 <= gpu_layers <= 999:
                    raise ValueError(f"Invalid llama.cpp gpu_layers for {logical}")
                sections.append(f"n-gpu-layers = {gpu_layers}")
            moe_options: list[tuple[str, str, int]] = [
                ("n_cpu_moe", "n-cpu-moe", 999),
                ("moe_cache_mib", "moe-cache-mib", 262_144),
            ]
            for config_key, preset_key, maximum in moe_options:
                value = entry.get(config_key)
                if value is None:
                    continue
                if type(value) is not int or not 0 <= value <= maximum:
                    raise ValueError(f"Invalid llama.cpp {config_key} for {logical}")
                option = "--" + preset_key
                if not require_option(config_key, option, logical, value):
                    continue
                resolved_model_options[preset_key] = str(value)
                sections.append(f"{preset_key} = {value}")
            flash_attention = entry.get("flash_attention")
            if flash_attention is not None and (not isinstance(flash_attention, str) or flash_attention not in {"auto", "on", "off"}):
                raise ValueError(f"Invalid llama.cpp flash_attention for {logical}")
            if flash_attention == "off" and entry.get("cache_type_v", self.llama_config.get("cache_type_v", "q4_0")) != "f16":
                raise ValueError(f"llama.cpp flash_attention=off requires f16 cache_type_v for {logical}")
            for config_key, preset_key in (
                ("load_mode", "load-mode"),
                ("lazy_mode", "lazy-mode"),
                ("cache_type_k", "cache-type-k"),
                ("cache_type_v", "cache-type-v"),
                ("flash_attention", "flash-attn"),
                ("batch_size", "batch-size"),
                ("ubatch_size", "ubatch-size"),
                ("spec_type", "spec-type"),
                ("spec_draft_n_max", "spec-draft-n-max"),
            ):
                value = entry.get(config_key)
                if (config_key == "load_mode" and device is not None and device.startswith("CUDA")
                        and len(aliases) > 1 and entry.get("moe_cache_fit") is True
                        and value in (None, "auto") and "--load-mode" in available_options
                        and "--moe-cache-fit" in available_options
                        and self._model_prefers_direct_io(model_path)):
                    # A shared router can host different models. Select the
                    # load mode in the exact model's preset.
                    value = "dio"
                    self._adaptive_direct_io_selected = True
                if value is not None:
                    if not require_option(config_key, "--" + preset_key, logical, value):
                        continue
                    if config_key == "load_mode" and (
                        not isinstance(value, str)
                        or value not in {"auto", "none", "mmap", "mlock", "mmap+mlock", "dio"}
                    ):
                        raise ValueError(f"Invalid llama.cpp load_mode for {logical}")
                    if config_key in {"cache_type_k", "cache_type_v"} and (
                        not isinstance(value, str) or value not in {"f16", "q4_0", "q4_1", "iq4_nl"}
                    ):
                        raise ValueError(f"Invalid llama.cpp {config_key} for {logical}")
                    if config_key == "lazy_mode" and (
                        not isinstance(value, str) or value not in {"auto", "on", "off"}
                    ):
                        raise ValueError(f"Invalid llama.cpp lazy_mode for {logical}")
                    if config_key == "spec_type" and (
                        not isinstance(value, str) or value not in {
                            "none", "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash",
                            "draft-dflash2", "draft-dspark",
                            "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache",
                        }
                    ):
                        raise ValueError(f"Invalid llama.cpp spec_type for {logical}")
                    if config_key == "spec_draft_n_max" and (
                        type(value) is not int or not 1 <= value <= 256
                        or entry.get("spec_type") not in {
                            "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash", "draft-dflash2", "draft-dspark",
                        }
                    ):
                        raise ValueError(f"Invalid llama.cpp spec_draft_n_max for {logical}")
                    if config_key in {"batch_size", "ubatch_size"} and (
                        type(value) is not int or not 1 <= value <= 131_072
                    ):
                        raise ValueError(f"Invalid llama.cpp {config_key} for {logical}")
                    resolved_model_options[preset_key] = str(value)
                    sections.append(f"{preset_key} = {value}")
            if short_speculation is not None:
                for preset_key, value in short_speculation.items():
                    sections.append(f"{preset_key} = {value}")
            for config_key, preset_key, option, value in (
                ("moe_cache_fit", "moe-cache-fit", "--moe-cache-fit", entry.get("moe_cache_fit")),
                ("moe_cache_cpu_share", "moe-cache-cpu-share", "--moe-cache-cpu-share", entry.get("moe_cache_cpu_share")),
            ):
                if value is None or value is False:
                    continue
                if config_key == "moe_cache_cpu_share" and device in {None, "none"}:
                    # The CPU-share knob distributes GPU cache misses; a CPU
                    # fallback has no GPU expert cache to share misses with.
                    continue
                if config_key == "moe_cache_cpu_share" and (
                    type(value) not in {int, float} or not 0 <= value <= 1
                ):
                    raise ValueError(f"Invalid llama.cpp {config_key} for {logical}")
                if not require_option(config_key, option, logical, value):
                    continue
                rendered = "true" if value is True else str(value)
                resolved_model_options[preset_key] = rendered
                sections.append(f"{preset_key} = {rendered}")
            if (entry.get("moe_cache_fit") is True and (device is None or device.startswith("CUDA"))
                    and entry.get("fit") != "off" and context_length > 0):
                # Native fit samples free device memory at model load. Keep
                # the declared context as its floor and leave desktop headroom.
                fit_options = {"--fit-target", "--fit-ctx"}
                if fit_options.issubset(available_options):
                    reserve = entry.get("moe_vram_reserve_mib", 2048)
                    if type(reserve) is not int or not 1 <= reserve <= 262144:
                        raise ValueError(f"Invalid llama.cpp moe_vram_reserve_mib for {logical}")
                    for key, value in (("fit-target", reserve), ("fit-ctx", context_length)):
                        resolved_model_options[key] = str(value)
                        sections.append(f"{key} = {value}")
                elif entry.get("moe_vram_reserve_mib") is not None and require_capabilities:
                    raise ValueError(f"llama.cpp runner requires --fit-target and --fit-ctx for {logical}")
            batch_size, ubatch_size = entry.get("batch_size"), entry.get("ubatch_size")
            if (type(batch_size) is int and type(ubatch_size) is int
                    and ubatch_size > batch_size):
                raise ValueError(f"Invalid llama.cpp ubatch_size for {logical}: it must not exceed batch_size")
            no_repack = entry.get("no_repack")
            if no_repack is not None:
                if type(no_repack) is not bool:
                    raise ValueError(f"Invalid llama.cpp no_repack for {logical}")
                if no_repack:
                    require_option("no_repack", "--no-repack", logical, no_repack)
                    resolved_model_options["no-repack"] = "true"
                    sections.append("no-repack = true")
            if entry.get("no_host") is True and require_option("no_host", "--no-host", logical, True):
                resolved_model_options["no-host"] = "true"
                sections.append("no-host = true")
            fit = entry.get("fit")
            if fit is not None:
                if fit not in ("on", "off"):
                    raise ValueError(f"Invalid llama.cpp fit for {logical}")
                if require_option("fit", "--fit", logical, fit):
                    resolved_model_options["fit"] = fit
                    sections.append(f"fit = {fit}")
            for key, option in (("threads", "threads"), ("threads_batch", "threads-batch")):
                value = entry.get(key)
                if value is not None:
                    if type(value) is not int or not 1 <= value <= 256:
                        raise ValueError(f"Invalid llama.cpp {key} for {logical}: expected 1 through 256 threads")
                    sections.append(f"{option} = {value}")
            if "parallel" in entry:
                parallel = entry["parallel"]
                if type(parallel) is not int or not 1 <= parallel <= 64:
                    raise ValueError(f"Invalid llama.cpp parallel for {logical}: expected 1 through 64 slots")
                sections.append(f"parallel = {parallel}")
            if context_length:
                sections.append(f"ctx-size = {context_length}")
            sections.append("")
            fallback = None if alias in vision_aliases or short_speculation is not None else recovery_route(logical, entry)
            if fallback is not None:
                fallback_alias = fallback["served_model"]
                if fallback_alias in reserved_aliases:
                    raise ValueError(f"Managed llama.cpp recovery alias conflicts with a configured route: {fallback_alias}")
                reserved_aliases.add(fallback_alias)
                sections.extend([f"[{fallback_alias}]", f"model = {path_value}", "load-on-startup = false"])
                if gpu_layers is not None:
                    sections.append(f"n-gpu-layers = {gpu_layers}")
                for preset_key, value in resolved_model_options.items():
                    if preset_key == "fit-ctx":
                        value = str(fallback["context_length"])
                    sections.append(f"{preset_key} = {value}")
                sections.extend([f"ctx-size = {fallback['context_length']}", ""])
                recoveries[logical] = fallback
        if isinstance(configured, dict):
            for logical, entry in configured.items():
                selected = managed_model_names(self.llama_config)
                if selected and logical not in selected:
                    continue
                if not isinstance(entry, dict):
                    continue
                alias = str(entry.get("served_model", logical)).strip()
                if alias in vision_aliases or alias not in alias_contexts:
                    continue
                try:
                    declared = int(entry.get("context_length", 0) or 0)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"Invalid llama.cpp context_length for {logical}") from exc
                raw_context = entry.get("context_length")
                if isinstance(raw_context, bool) or (isinstance(raw_context, float) and not raw_context.is_integer()) or declared != alias_contexts[alias]:
                    raise ValueError(f"Conflicting context_length for shared llama.cpp alias {alias}")
                if short_speculation_options(str(logical), entry) is not None:
                    continue
                fallback = recovery_route(str(logical), entry)
                if fallback is not None:
                    recoveries[str(logical)] = fallback
        preset = self.runtime_dir / "hub.models.ini"
        preset.write_text("\n".join(sections), encoding="utf-8")
        from .model_file_identity import model_file_stat_identity
        try:
            preset_stat = model_file_stat_identity(preset)
        except OSError:
            preset_stat = None
        self._verified_preset_models = (
            {logical: {**proof, "preset_stat": preset_stat} for logical, proof in verified_models.items()}
            if preset_stat is not None else {}
        )
        self._verified_preset_drafts = (
            {logical: {**proof, "preset_stat": preset_stat} for logical, proof in verified_drafts.items()}
            if preset_stat is not None else {}
        )
        if set(vision_assets) == {"model_filename", "mmproj_filename"}:
            from .model_file_identity import model_file_stat_identity
            vision_preset_stat = list(model_file_stat_identity(preset))
            preset_digest = self._sha256(preset)
            if list(model_file_stat_identity(preset)) != vision_preset_stat:
                raise RuntimeError("Vision preset changed during verification")
            self._vision_preset_proof = {"route": self._vision_route_digest(), "preset_sha256": preset_digest,
                                         "preset_stat": vision_preset_stat, "assets": vision_assets}
        if lazy_policy:
            verified = {logical: lazy_assets[configured[logical]["model_filename"]]
                        for logical in managed_model_names(self.llama_config)}
            # Write only after the actual digest checks above; offline listing
            # compares exact stat identity to this provision-time proof.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.runtime_dir, delete=False) as receipt:
                temporary = Path(receipt.name)
                json.dump(verified, receipt, sort_keys=True)
            try:
                os.replace(temporary, self.runtime_dir / ".lazy-assets.json")
            finally:
                temporary.unlink(missing_ok=True)
        self._recovery_routes = recoveries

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

    def lazy_inventory_endpoint(self, url: str, configured_names: tuple[str, ...]) -> bool:
        """Only the fully selected local lazy CUDA endpoint can attest dormancy."""
        try:
            llama = self.llama_config
            names = managed_model_names(llama)
            if (llama.get("lazy_load_models") is not True or llama.get("mode") != "on"
                    or llama.get("backend") != "cuda" or llama.get("managed_with_ollama") is True
                    or llama.get("fallback_to_ollama") is not False
                    or llama.get("allow_cpu_fallback") is not False
                    or not llama_cpp_managed_selected(self.config)
                    or not names or len(configured_names) != len(names)
                    or set(configured_names) != set(names)
                    or any(value is not None for value in (self._preprocessing_igpu,
                                                            self._preprocessing_cuda,
                                                            self._preprocessing_cpu))):
                return False
            port, pairs = self._configured_routes()
            if (type(port) is not int or not 1 <= port <= 65535
                    or url != f"http://127.0.0.1:{port}" or set(name for _, name in pairs) != set(names)):
                return False
            return all(isinstance(entry := llama["models"].get(name), dict)
                       and isinstance(entry.get("url"), str) and entry["url"].rstrip("/") == url
                       and isinstance(filename := entry.get("model_filename"), str)
                       and bool(filename) and Path(filename).name == filename
                       and filename.lower().endswith(".gguf")
                       and isinstance(digest := entry.get("model_sha256"), str)
                       and re.fullmatch(r"[a-f0-9]{64}", digest) is not None
                       for name in names)
        except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError):
            return False

    def dormant_inventory_observed_at(
        self, url: str, configured_names: tuple[str, ...], *,
        deadline: float | None = None, should_stop: Any | None = None,
    ) -> float | None:
        return self._dormant_endpoint_observed_at(
            url, configured_names, deadline=deadline, should_stop=should_stop,
            allow_terminal_receipts=True,
        )

    def _terminal_stop_receipt(self, path: Path, url: str) -> tuple[Any, ...] | None:
        """Observe a historical read-only receipt without granting process control.

        For dormant inventory or stop, require the exact recorded provider and
        supervisor both positively terminal. An inaccessible or reused live PID
        is not absence. Never delete, repair or adopt a receipt.
        """
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

        def regular(info: os.stat_result) -> bool:
            return (stat.S_ISREG(info.st_mode) and info.st_ino > 0
                    and not getattr(info, "st_file_attributes", 0) & reparse)

        def identity(info: os.stat_result) -> tuple[int, int, int, int]:
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

        def same_surface(info: os.stat_result) -> tuple[int, int, int, int, int, int, int]:
            return (*identity(info), info.st_mode, info.st_ctime_ns,
                    getattr(info, "st_file_attributes", 0))

        def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("duplicate receipt key")
                obj[key] = value
            return obj

        def invalid_constant(_: str) -> NoReturn:
            raise ValueError("nonfinite receipt value")

        def digest(value: object) -> bool:
            return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None

        def observed_stat(value: object, lengths: tuple[int, ...]) -> bool:
            # Current strong identity is (dev, ino, size, mtime, ctime, change);
            # the existing lazy asset receipt uses (size, mtime, ctime, ino, dev).
            return (type(value) is list and len(value) in lengths
                    and all(type(item) is int and item >= 0 for item in value)
                    and value[0 if len(value) == 5 else 2] > 0)

        def asset(value: object) -> bool:
            return (type(value) is dict and set(value) == {"filename", "sha256", "stat"}
                    and type(value["filename"]) is str and Path(value["filename"]).name == value["filename"]
                    and value["filename"].lower().endswith(".gguf") and digest(value["sha256"])
                    and observed_stat(value["stat"], (5,)))

        def preset_proof(value: object) -> bool:
            return (type(value) is dict and set(value) == {"route", "preset_sha256", "preset_stat", "assets"}
                    and digest(value["route"]) and digest(value["preset_sha256"])
                    and observed_stat(value["preset_stat"], (6,))
                    and type(value["assets"]) is dict and set(value["assets"]) == {"model_filename", "mmproj_filename"}
                    and all(asset(item) for item in value["assets"].values()))

        def artifact_proof(value: object) -> bool:
            return (type(value) is dict and set(value) == {"route", "preset_sha256", "executable_stat"}
                    and digest(value["route"]) and digest(value["preset_sha256"])
                    and observed_stat(value["executable_stat"], (5,)))

        def model_proof(value: object) -> bool:
            return (type(value) is dict and set(value) == {"alias", "digest", "stat"}
                    and valid_managed_alias(value["alias"]) and digest(value["digest"])
                    and observed_stat(value["stat"], (6,)))

        try:
            before = path.lstat()
            if not regular(before) or not 0 < before.st_size <= 65536:
                return None
            flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0)
                     | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(os.open(path, flags), "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not regular(opened) or identity(opened) != identity(before):
                    return None
                raw = stream.read(before.st_size + 1)
                closed_observation = os.fstat(stream.fileno())
            after = path.lstat()
            if (len(raw) != before.st_size or not regular(after)
                    or same_surface(opened) != same_surface(closed_observation)
                    or same_surface(before) != same_surface(after)):
                return None
            receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant)
            if type(receipt) is not dict or receipt.get("url") != url:
                return None
            common = {"supervisor", "native", "url", "device"}
            if path.name == "llama.cpp.vision-owner.json":
                if (set(receipt) not in (common | {"preset"}, common | {"preset", "explicit_model_loads"})
                        or receipt["device"] != "CUDA0" or not preset_proof(receipt.get("preset"))
                        or ("explicit_model_loads" in receipt and receipt["explicit_model_loads"] is not True)):
                    return None
            else:
                expected = common | {"schema_version", "artifacts"}
                if path.name == "llama.cpp.residency.json":
                    expected |= {"models"}
                    if (receipt.get("device") != "CUDA0" or type(receipt.get("models")) is not dict
                            or not receipt["models"] or not all(type(name) is str and bool(name)
                                and model_proof(item) for name, item in receipt["models"].items())):
                        return None
                elif path.name != "llama.cpp.inventory-owner.json":
                    return None
                if (set(receipt) != expected or type(receipt.get("schema_version")) is not int
                        or receipt["schema_version"] != 1
                        or receipt.get("device") not in {"none", "SYCL0", "CUDA0", "Vulkan0"}
                        or not artifact_proof(receipt.get("artifacts"))):
                    return None
            supervisor, native = receipt["supervisor"], receipt["native"]
            process_fields = {"pid", "executable", "creation_identity", "creation_identity_type"}

            def exact_owner(record: object, required: set[str]) -> bool:
                return (type(record) is dict and set(record) in (required, required | {"command"})
                        and ("command" not in record or
                             (type(record["command"]) is str and bool(record["command"]))))

            if (not exact_owner(supervisor, process_fields | {"state_dir", "role"})
                    or not exact_owner(native, process_fields)):
                return None
            expected_type = {"win32": "windows_creation_filetime_100ns",
                             "linux": "linux_proc_starttime_ticks",
                             "darwin": "darwin_proc_bsdinfo_start_time_usec"}.get(sys.platform)
            if expected_type is None or any(
                type(record) is not dict
                or type(record.get("pid")) is not int or not 0 < record["pid"] <= 0xFFFFFFFF
                or type(record.get("creation_identity")) is not int or record["creation_identity"] <= 0
                or record.get("creation_identity_type") != expected_type
                or type(record.get("executable")) is not str or not Path(record["executable"]).is_absolute()
                for record in (supervisor, native)
            ):
                return None
            if (supervisor.get("role") != "supervisor"
                    or type(supervisor.get("state_dir")) is not str
                    or Path(supervisor["state_dir"]) != self.state_dir
                    or re.fullmatch(r"pythonw?(?:\d+(?:\.\d+)?)?(?:\.exe)?",
                                    Path(supervisor["executable"]).name.lower()) is None
                    or native["pid"] == supervisor["pid"]
                    or native["creation_identity"] < supervisor["creation_identity"]):
                return None
            executable = Path(native["executable"])
            if (executable.name.lower() not in {"llama-server", "llama-server.exe"}
                    or ".." in executable.parts
                    or not executable.is_relative_to(self.runtime_dir)):
                return None
            if (process_is_alive(supervisor["pid"]) is not False
                    or process_is_alive(native["pid"]) is not False):
                return None
            # Return the exact stable observation to the caller's before/after
            # endpoint fence. Historical model hashes are not requalified.
            return same_surface(after), raw
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return None

    def _dormant_endpoint_observed_at(
        self, url: str, configured_names: tuple[str, ...], *,
        deadline: float | None = None, should_stop: Any | None = None,
        allow_terminal_receipts: bool = False,
    ) -> float | None:
        """Positively observe this local route not running, without connecting or launching.

        A negative PID/listener lookup is ambiguous on every platform. Instead
        require no current ownership state and a successful exclusive bind of
        the exact configured IPv4 listener while holding the lifecycle lock.
        The socket is never listened on, and closes before returning the
        request-scoped observation.
        """
        def active() -> bool:
            return not _runtime_stop_requested(should_stop) and (
                deadline is None or time.monotonic() < deadline)

        if not active() or not self.lazy_inventory_endpoint(url, configured_names):
            return None
        if not self._lock.acquire(blocking=False):
            return None
        try:
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

            def state_identity() -> tuple[Any, ...] | None:
                if (self._managed_process is not None or self._managed_process_identity is not None
                        or self._managed_device is not None or self._recovery_process is not None
                        or self._owned_startup_generation is not None
                        or (self._startup_attempted and not self._startup_cleanup_confirmed)):
                    return None
                info = self.state_dir.lstat()
                if (not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & reparse
                        or self.state_dir.resolve(strict=True) != self.state_dir):
                    return None
                # managed-mode is informational and survives confirmed shutdown.
                # A PID marker always blocks this observation. Historical owner
                # receipts require positive terminal proof; malformed or linked
                # markers still prohibit a dormant attestation.
                terminal_receipts = []
                for path in (self.pid_path, self.state_dir / "llama.cpp.inventory-owner.json",
                             self.state_dir / "llama.cpp.residency.json",
                             self.state_dir / "llama.cpp.vision-owner.json"):
                    try:
                        path.lstat()
                    except FileNotFoundError:
                        continue
                    if not allow_terminal_receipts or path == self.pid_path:
                        return None
                    observed = self._terminal_stop_receipt(path, url)
                    if observed is None:
                        return None
                    terminal_receipts.append((path.name, observed))
                return info.st_dev, info.st_ino, tuple(terminal_receipts)

            identity = state_identity()
            if identity is None or not active():
                return None
            port, _ = self._port_and_url()
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                if sys.platform == "win32":
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                # No SO_REUSEADDR/SO_REUSEPORT: a busy or unverified port
                # fails closed, even when listener PID enumeration failed.
                probe.bind(("127.0.0.1", port))
                if (not active() or not self.lazy_inventory_endpoint(url, configured_names)
                        or state_identity() != identity):
                    return None
                observed = time.monotonic()
            # Closing the witness does not promise future port exclusivity.
            # Recheck local generation/marker state before releasing the
            # lifecycle lock; the timestamp is the bound-socket observation.
            if not active() or not self.lazy_inventory_endpoint(url, configured_names) or state_identity() != identity:
                return None
            return observed
        except (AttributeError, OSError, TypeError, ValueError, RuntimeError):
            return None
        finally:
            self._lock.release()

    def _default_alias_for_routes(self, aliases: list[tuple[str, str]]) -> str:
        if not aliases:
            raise RuntimeError("No managed llama.cpp model route is configured")
        # Startup identity follows the foreground selection, not a task tier.
        # Match the actual route so custom served aliases remain intact.
        from .router import ModelRouter
        router = ModelRouter(self.config)
        models = self.config.get("models", {})
        general = models.get("general") if isinstance(models, dict) else None
        for logical_model in (router.model_for_role("primary"), general):
            for alias, logical in aliases:
                if logical == logical_model:
                    return alias
        return aliases[0][0]

    def _default_alias(self) -> str:
        _port, aliases = self._configured_routes()
        return self._default_alias_for_routes(aliases)

    def _device_attempts(self, intel_windows_gpu: bool) -> list[tuple[str, float]]:
        timeout = float(self.llama_config.get("startup_timeout_seconds", self.llama_config.get("model_load_timeout_seconds", 600)))
        if self.cuda_selected:
            if managed_cuda_admission(self.llama_config) or self.llama_config.get("allow_cpu_fallback") is False:
                return [("CUDA0", timeout)]
            return [("CUDA0", timeout), ("none", timeout)]
        # First SYCL loads can take over a minute while the backend initializes
        # and uploads a shared-memory model. Keep the GPU attempt bounded, but
        # allow the configured startup window (up to three minutes) before CPU
        # fallback so a healthy Intel GPU is not abandoned prematurely.
        return [("SYCL0", min(timeout, 180.0)), ("none", timeout)] if intel_windows_gpu else [("none", timeout)]

    def device_attempts(self) -> list[tuple[str, float]]:
        """Return the exact ordered device choices used by managed startup."""
        if self._preprocessing_npu is not None:
            binary = self._find_server(self.runtime_dir)
            if binary is None:
                return []
            timeout = float(self.llama_config.get("startup_timeout_seconds", 180))
            try:
                fingerprint = (str(binary.resolve(strict=True)),
                               OPENVINO_NPU_PREPROCESSING_WINDOWS_X64[1])
                with self._lock:
                    identity = self.process_identity()
                    generation = self.owned_startup_generation()
                    probe_key = (identity, generation, fingerprint)
                    if (identity is not None and isinstance(generation, tuple)
                            and len(generation) == 3
                            and getattr(self, "_npu_device_probe_cache", None) == probe_key):
                        return [(OPENVINO_NPU_PREPROCESSING_DEVICE, timeout)]
                result = run_hidden([str(binary), "--list-devices"], capture_output=True,
                                    text=True, timeout=15, max_output_bytes=128_000,
                                    **hidden_run_kwargs())
                from .managed_stock_smoke import _openvino_npu_selector_matches
                output = str(result.stdout or "") + "\n" + str(result.stderr or "")
                if (result.returncode != 0 or getattr(result, "stdout_truncated", False)
                        or getattr(result, "stderr_truncated", False)
                        or not _openvino_npu_selector_matches(output, OPENVINO_NPU_PREPROCESSING_DEVICE)):
                    return []
                expected_name = str(self._preprocessing_npu.get("name", "")).strip()
                if expected_name and expected_name.casefold() not in output.casefold():
                    return []
                with self._lock:
                    if (identity is not None and isinstance(generation, tuple) and len(generation) == 3
                            and self.process_identity() == identity
                            and self.owned_startup_generation() == generation):
                        self._npu_device_probe_cache = probe_key
                return [(OPENVINO_NPU_PREPROCESSING_DEVICE, timeout)]
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                return []
        if self._preprocessing_cuda is not None:
            return [("CUDA0", float(self.llama_config.get("startup_timeout_seconds", 180)))] if self.cuda_selected else []
        if self._preprocessing_cpu is not None:
            return [("none", float(self.llama_config.get("startup_timeout_seconds", 180)))]
        if self._preprocessing_igpu is not None:
            binary = self._find_server(self.runtime_dir)
            if binary is None:
                return []
            try:
                result = run_hidden([str(binary), "--list-devices"], capture_output=True,
                                    text=True, timeout=15, max_output_bytes=128_000,
                                    **hidden_run_kwargs())
            except (OSError, subprocess.SubprocessError):
                return []
            if result.returncode != 0 or getattr(result, "stdout_truncated", False) or getattr(result, "stderr_truncated", False):
                return []
            device = qualified_sycl_device(result.stdout + "\n" + result.stderr,
                                           self._preprocessing_igpu["name"])
            return [(device, 180.0)] if device else []
        return self._device_attempts(self._intel_windows_gpu_available())

    def _adaptive_moe_auto_load_mode_selected(self) -> bool:
        models = self.llama_config.get("models", {})
        if not isinstance(models, dict):
            return False
        names = managed_model_names(self.llama_config)
        logical = names[0] if len(names) == 1 else None
        if isinstance(logical, str):
            entry = models.get(logical)
        elif len(models) == 1:
            entry = next(iter(models.values()))
        else:
            return False
        if not isinstance(entry, dict) or entry.get("moe_cache_fit") is not True:
            return False
        load_mode = entry.get("load_mode")
        return load_mode is None or load_mode == "auto"

    def _adaptive_moe_prefers_direct_io(self) -> bool:
        """Choose direct I/O when Windows commit or physical memory cannot hold the model plus reserve."""
        if os.name != "nt" or not self._adaptive_moe_auto_load_mode_selected():
            return False
        models = self.llama_config.get("models", {})
        names = managed_model_names(self.llama_config)
        logical = names[0] if len(names) == 1 else None
        entry = models.get(logical) if isinstance(logical, str) else next(iter(models.values()), None)
        if not isinstance(entry, dict):
            return False
        filename = entry.get("model_filename")
        if filename is not None and (not isinstance(filename, str) or Path(filename).name != filename):
            return False
        model_path = self.model_dir / filename if isinstance(filename, str) else self.model_path
        return self._model_prefers_direct_io(model_path)

    def _model_prefers_direct_io(self, model_path: Path) -> bool:
        """Use current host headroom for this exact managed model's I/O plan."""
        if os.name != "nt":
            return False
        try:
            if model_path.is_symlink() or model_path.resolve().parent != self.model_dir.resolve():
                return False
            model_bytes = model_path.stat().st_size
            if type(model_bytes) is not int or model_bytes <= 0:
                return False
            from .hardware import _windows_commit_available_bytes, available_memory_mb
        except Exception:
            return False
        try:
            commit_available = _windows_commit_available_bytes()
        except Exception:
            commit_available = None
        if type(commit_available) is not int or commit_available < 0:
            # Auto-pinning mapped experts can consume Windows commit even when
            # physical pages look plentiful. Unknown commit must choose the
            # supported direct-I/O route instead of guessing from RAM alone.
            return True
        if self._memory_budget_requires_direct_io(model_bytes, commit_available):
            return True
        try:
            physical_available_mb = available_memory_mb()
        except Exception:
            return False
        # Commit headroom alone cannot prevent mapped-expert working-set pressure.
        physical_available = (physical_available_mb * 1024**2
                              if type(physical_available_mb) is int and physical_available_mb >= 0 else None)
        return self._memory_budget_requires_direct_io(model_bytes, physical_available)

    @staticmethod
    def _memory_budget_requires_direct_io(model_bytes: Any, commit_available: Any) -> bool:
        if (type(model_bytes) is not int or model_bytes <= 0
                or type(commit_available) is not int or commit_available < 0):
            return False
        # b13584's auto pin budget retains 4 GiB before pinning mapped experts.
        return commit_available < model_bytes + 4 * 1024**3

    def _runner_memory_reporting_needed(self) -> bool:
        """Enable allocation telemetry wherever placement admission consumes it."""
        if getattr(self, "_preprocessing_igpu", None) is not None:
            return True
        if getattr(self, "_preprocessing_cuda", None) is not None and self.cuda_selected:
            return True
        models = self.llama_config.get("models", {})
        if not isinstance(models, dict):
            return False
        features = self.config.get("features", {})
        if (self.cuda_selected and self.llama_config.get("mode") == "on"
                and managed_cuda_admission(self.llama_config)
                and self.llama_config.get("fallback_to_ollama") is not True
                and isinstance(features, dict) and features.get("vision", True) is not False):
            for name in managed_model_names(self.llama_config):
                entry = models.get(name)
                if isinstance(entry, dict):
                    try:
                        entry = catalog_pinned_model_entry(name, entry)
                    except ValueError:
                        continue
                if isinstance(entry, dict) and all(
                    isinstance(entry.get(filename_key), str)
                    and Path(entry[filename_key]).name == entry[filename_key]
                    and entry[filename_key].lower().endswith(".gguf")
                    and isinstance(entry.get(digest_key), str)
                    and re.fullmatch(r"[0-9a-f]{64}", entry[digest_key]) is not None
                    for filename_key, digest_key in (("model_filename", "model_sha256"), ("mmproj_filename", "mmproj_sha256"))
                ):
                    # Ask the native runner for measured memory/context; do not infer placement from this declaration.
                    return True
        return any(
            isinstance(entry, dict) and (
                entry.get("moe_cache_fit") is True
                or type(entry.get("n_cpu_moe")) is int and entry["n_cpu_moe"] > 0
                or type(entry.get("moe_cache_mib")) is int and entry["moe_cache_mib"] > 0
                or type(entry.get("moe_ram_cache_mib")) is int and entry["moe_ram_cache_mib"] > 0
            )
            for entry in models.values()
        )

    def _configured_moe_ram_cache_mib(self) -> int | None:
        models = self.llama_config.get("models", {})
        if not isinstance(models, dict):
            return None
        names = managed_model_names(self.llama_config)
        if names:
            # Only routes actually served by this process share its environment.
            models = {name: models.get(name) for name in names}
        logical = names[0] if len(names) == 1 else None
        if isinstance(logical, str):
            entry = models.get(logical)
        elif len(models) == 1:
            entry = next(iter(models.values()))
        else:
            configured_values = [
                value.get("moe_ram_cache_mib") if isinstance(value, dict) else None
                for value in models.values()
            ]
            if not any(value is not None for value in configured_values):
                return None
            if (all(type(value) is int and value >= 0 for value in configured_values)
                    and len(set(configured_values)) == 1):
                return configured_values[0]
            raise ValueError(
                "moe_ram_cache_mib requires one selected route or the same explicit value "
                "for every managed model route"
            )
        if not isinstance(entry, dict):
            return None
        value = entry.get("moe_ram_cache_mib")
        return value if type(value) is int and value >= 0 else None

    def _child_environment(
        self, device: str, supported_options: frozenset[str] | None = None,
    ) -> dict[str, str] | None:
        """Apply narrowly scoped backend environment requirements to the child."""
        self._moe_ram_cache_plan = None
        child_env: dict[str, str] | None = None
        if self._preprocessing_npu is not None:
            if (self._preprocessing_npu.get("device") != OPENVINO_NPU_PREPROCESSING_DEVICE
                    or device != OPENVINO_NPU_PREPROCESSING_DEVICE
                    or any(route is not None for route in (
                        self._preprocessing_igpu, self._preprocessing_cuda, self._preprocessing_cpu
                    ))):
                raise ValueError("Pinned NPU preprocessing refuses device fallback or competing route")
            child_env = os.environ.copy()
            env_name, env_value = OPENVINO_NPU_PREPROCESSING_ENV
            child_env[env_name] = env_value
            archive_sha = OPENVINO_NPU_PREPROCESSING_WINDOWS_X64[1]
            cache_dir = (
                self.state_dir / "cache" / "openvino-compiled"
                / f"llama.cpp-{OPENVINO_NPU_PREPROCESSING_VERSION}-{archive_sha}" / "NPU"
            )
            cache_dir.mkdir(parents=True, exist_ok=True)
            resolved_state = self.state_dir.resolve(strict=True)
            resolved_cache = cache_dir.resolve(strict=True)
            if not resolved_cache.is_relative_to(resolved_state):
                raise ValueError("OpenVINO NPU compiled cache escapes managed state")
            child_env["GGML_OPENVINO_COMPILED_MODEL_CACHE_DIR"] = str(resolved_cache)
            # NPU supports the disk cache, but not cache-only admission: a missing
            # graph must compile normally instead of making the route unavailable.
            child_env["GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY"] = "0"
            child_env["GGML_OPENVINO_SELF_CONTAINED_MMAP"] = "0"
        if device.startswith("SYCL"):
            child_env = os.environ.copy()
            # Intel Arc's Level Zero VMM pool can fail during startup on Windows.
            child_env["GGML_SYCL_ENABLE_VMM"] = "0"
        if device.startswith("CUDA") and self._adaptive_moe_auto_load_mode_selected():
            if (
                supported_options is not None
                and {"--moe-cache-fit", "--load-mode"}.issubset(supported_options)
                and self._adaptive_moe_prefers_direct_io()
            ):
                if child_env is None:
                    child_env = os.environ.copy()
                child_env["LLAMA_MOE_CACHE_DIRECT_IO"] = "1"
            else:
                direct_io = os.environ.get("LLAMA_MOE_CACHE_DIRECT_IO", "").strip().casefold()
                if direct_io in {"0", "false", "off", "no"}:
                    if child_env is None:
                        child_env = os.environ.copy()
                    child_env.pop("LLAMA_MOE_CACHE_DIRECT_IO", None)
        if (device.startswith("CUDA") and getattr(self, "_adaptive_direct_io_selected", False)
                and os.environ.get("LLAMA_MOE_CACHE_DIRECT_IO", "").strip().casefold() in {"0", "false", "off", "no"}):
            if child_env is None:
                child_env = os.environ.copy()
            # Do not let an inherited disable override the selected auto route.
            child_env.pop("LLAMA_MOE_CACHE_DIRECT_IO", None)
        ram_cache_mib = self._configured_moe_ram_cache_mib()
        if ram_cache_mib is not None and ram_cache_mib > 0:
            if not device.startswith("CUDA"):
                self._moe_ram_cache_plan = {
                    "requested_mib": ram_cache_mib, "effective_mib": 0,
                    "capability_status": "unsupported", "reason": "device_not_cuda",
                }
            elif supported_options is None:
                self._moe_ram_cache_plan = {
                    "requested_mib": ram_cache_mib, "effective_mib": 0,
                    "capability_status": "unknown", "reason": "runner_capabilities_unavailable",
                }
            elif "env:LLAMA_MOE_RAM_CACHE_MIB" not in supported_options:
                self._moe_ram_cache_plan = {
                    "requested_mib": ram_cache_mib, "effective_mib": 0,
                    "capability_status": "unsupported", "reason": "runner_capability_unavailable",
                }
            else:
                plan = self._plan_moe_ram_cache(ram_cache_mib)
                cap = getattr(self, "_moe_ram_cache_cap_mib", None)
                if type(cap) is int and cap >= 0 and plan["effective_mib"] > cap:
                    plan["effective_mib"] = cap
                    plan["reason"] = "request_boundary_host_pressure"
                plan["capability_status"] = "supported"
                self._moe_ram_cache_plan = plan
                if child_env is None:
                    child_env = os.environ.copy()
                child_env["LLAMA_MOE_RAM_CACHE_MIB"] = str(plan["effective_mib"])
            if self._moe_ram_cache_plan.get("capability_status") != "supported":
                if child_env is None:
                    child_env = os.environ.copy()
                child_env["LLAMA_MOE_RAM_CACHE_MIB"] = "0"
        elif ram_cache_mib == 0 or "LLAMA_MOE_RAM_CACHE_MIB" in os.environ:
            if child_env is None:
                child_env = os.environ.copy()
            child_env["LLAMA_MOE_RAM_CACHE_MIB"] = "0"
        return child_env

    @staticmethod
    def _plan_moe_ram_cache(requested_mib: int) -> dict[str, Any]:
        """Bound the optional cache by both physical and commit headroom at startup."""
        from .hardware import _windows_commit_available_bytes, available_memory_mb, linux_cgroup_headroom_bytes

        try:
            physical = available_memory_mb()
        except Exception:
            physical = None
        try:
            commit = _windows_commit_available_bytes()
        except Exception:
            commit = None
        reserve_mib = 4096  # Same headroom retained by the native MoE auto-pin policy.
        commit_required = os.name == "nt"
        cgroup_known, cgroup_headroom = (linux_cgroup_headroom_bytes() if sys.platform.startswith("linux")
                                         else (True, None))
        if (type(physical) is not int or physical < 0
                or not cgroup_known or (commit_required and (type(commit) is not int or commit < 0))):
            effective, reason = 0, "memory_headroom_unknown"
        else:
            available = physical
            if commit_required:
                if type(commit) is not int:
                    raise ValueError("commit headroom unavailable")
                available = min(available, commit // (1024 ** 2))
            if cgroup_headroom is not None:
                available = min(available, cgroup_headroom // (1024 ** 2))
            headroom = max(0, available - reserve_mib)
            effective = min(requested_mib, headroom)
            reason = "memory_headroom" if effective < requested_mib else "requested"
        return {"requested_mib": requested_mib, "effective_mib": effective,
                "physical_available_mib": physical, "commit_available_bytes": commit,
                "commit_required": commit_required,
                "cgroup_headroom_bytes": cgroup_headroom, "cgroup_observed": cgroup_known,
                "reserve_mib": reserve_mib, "reason": reason, "phase": "startup"}

    def _explicit_vision_loads_selected(self) -> bool:
        llama = getattr(self, "llama_config", {})
        if llama.get("explicit_model_loads") is not True:
            return False
        model = getattr(self, "vision_model_logical", None)
        models = llama.get("models", {})
        entry = models.get(model) if isinstance(models, dict) and isinstance(model, str) else None
        if isinstance(model, str) and isinstance(entry, dict):
            try:
                entry = catalog_pinned_model_entry(model, entry)
            except ValueError:
                return False
        return bool(llama.get("mode") == "on" and llama.get("backend") == "cuda"
                    and llama.get("fallback_to_ollama") is False and llama.get("allow_cpu_fallback") is False
                    and all(getattr(self, key, None) is None for key in ("_preprocessing_igpu", "_preprocessing_cuda", "_preprocessing_cpu"))
                    and model in managed_model_names(llama) and isinstance(entry, dict)
                    and all(isinstance(entry.get(key), str) and entry.get(key)
                            for key in ("model_filename", "mmproj_filename")))

    @staticmethod
    def _exact_no_autoload_argv(argv: Any) -> bool:
        return (isinstance(argv, (list, tuple)) and argv.count("--no-models-autoload") == 1
                and "--models-autoload" not in argv)

    def explicit_vision_load_identity(self, model: str) -> tuple[Any, ...] | None:
        """An exact owned generation, not merely a requested no-autoload setting."""
        try:
            if model != self.vision_model_logical or not self._explicit_vision_loads_selected():
                return None
            identity = self.process_identity()
            if identity is not None:
                argv = getattr(self._managed_process, "args", None)
                if (self.current_device() == "CUDA0" and self._exact_no_autoload_argv(argv)
                        and self._vision_preset_matches(self._vision_preset_proof) and self.process_identity() == identity):
                    return identity
                return None
            return self.supervisor_vision_identity(model, require_explicit_load=True)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return None

    def _router_start_args(
        self, binary: Path, port: int, device: str, supported_options: frozenset[str],
    ) -> list[str]:
        if getattr(self, "_preprocessing_npu", None) is not None and (
                device != OPENVINO_NPU_PREPROCESSING_DEVICE
                or self._preprocessing_npu.get("device") != OPENVINO_NPU_PREPROCESSING_DEVICE):
            raise ValueError("Pinned NPU preprocessing refuses device fallback; expected OPENVINO2")
        args = [
            str(binary), "--models-preset", str(self.runtime_dir / "hub.models.ini"),
            "--models-max", "1", "--host", "127.0.0.1", "--port", str(port),
            "--device", device,
        ]
        from .preprocessing_speculative_presets import short_speculation_requested
        settings = getattr(self, "llama_config", {})
        configured = settings.get("models", {})
        if isinstance(configured, dict) and any(
                isinstance(configured.get(logical), dict) and short_speculation_requested(configured[logical])
                for logical in managed_model_names(settings)):
            if (device != "CUDA0" or getattr(self, "_preprocessing_cuda", None) is None
                    or "--no-models-autoload" not in supported_options):
                raise ValueError("Pinned short preprocessing speculation requires explicit CUDA0 no-autoload")
        if (device == "CUDA0" and (getattr(self, "_preprocessing_cuda", None) is not None or self._explicit_vision_loads_selected())
                and "--no-models-autoload" in supported_options):
            args.append("--no-models-autoload")
        if ((device.startswith("CUDA") or
             (getattr(self, "_preprocessing_igpu", None) is not None and device.startswith("SYCL")))
                and self._runner_memory_reporting_needed()
                and "--models-memory-margin" in supported_options):
            # b13584 exposes memory.effective only when router memory reporting
            # is enabled. One MiB is the smallest positive device margin; MoE
            # placement remains runner-configured and models-max stays one.
            args.extend(["--models-memory-margin", "1"])
        return args

    def guaranteed_cpu_device(self) -> str | None:
        """Return CPU only when every managed startup/restart is CPU-only."""
        if not llama_cpp_managed_selected(self.config):
            return None
        # The dedicated iGPU branch has no CPU fallback: device_attempts()
        # can only qualify a SYCL device or return no attempt. CPU capability
        # checks must not spawn --list-devices. Startup still qualifies it.
        if (self._preprocessing_igpu is not None
                and self._preprocessing_cuda is None and self._preprocessing_cpu is None):
            return None
        attempts = self.device_attempts()
        if len(attempts) == 1 and attempts[0][0] == "none":
            return "none"
        return None

    def cpu_memory_estimate(
        self, model: str, context_tokens: int, *, deadline: float | None = None,
    ) -> dict[str, int] | None:
        """Return a bounded RAM estimate for this exact managed CPU model route."""
        configured = self.llama_config.get("models", {})
        entry = configured.get(model) if isinstance(configured, dict) else None
        if not isinstance(entry, dict):
            return None
        filename = entry.get("model_filename", self.llama_config.get("managed_model_filename", self.model_path.name))
        if not isinstance(filename, str) or not filename or Path(filename).name != filename or not filename.lower().endswith(".gguf"):
            return None
        path = self.model_dir / filename
        try:
            if path.is_symlink() or path.resolve(strict=True).parent != self.model_dir.resolve(strict=True):
                return None
        except OSError:
            return None
        declared_context = entry.get("context_length", 0)
        if isinstance(declared_context, bool) or not isinstance(declared_context, int) or declared_context < 0:
            return None
        parallel = entry.get("parallel", self.llama_config.get("parallel", 1))
        if type(parallel) is not int or not 1 <= parallel <= 64:
            return None
        threads = entry.get("threads", self.llama_config.get("threads", 1))
        if type(threads) is not int or not 1 <= threads <= 256:
            return None
        effective_context = max(context_tokens, declared_context)
        from .backend_execution_identity import inspect_gguf_cpu_memory
        estimate = inspect_gguf_cpu_memory(path, effective_context, slots=parallel, deadline=deadline)
        if estimate is None:
            return None
        return {**estimate, "cpu_threads": threads}

    def preprocessing_explicit_load_selected(self) -> bool:
        args = getattr(self._managed_process, "args", None)
        return (self._preprocessing_cuda is not None and isinstance(args, (list, tuple))
                and args.count("--no-models-autoload") == 1 and "--models-autoload" not in args)

    def preprocessing_explicit_load(self) -> bool:
        """One owned fixed CUDA router generation has disabled implicit loads."""
        return self.preprocessing_explicit_load_selected() and self.current_device() == "CUDA0"

    def current_device(self) -> str | None:
        """Return device only when the marker belongs to this live owned listener."""
        identity = self.process_identity()
        if identity is None:
            return None
        try:
            value = self.mode_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        known = value in {"none", "CUDA0", "SYCL0", "Vulkan0"} or (
            self._preprocessing_npu is not None and value == OPENVINO_NPU_PREPROCESSING_DEVICE) or (
            self._preprocessing_igpu is not None and re.fullmatch(r"SYCL\d+", value) is not None)
        if not known or value != self._managed_device:
            return None
        return value if self.process_identity() == identity else None

    def npu_placement_receipt(self) -> dict[str, Any] | None:
        """Bind NPU placement to this live owned listener, exact selector and child env.

        This proves the running model server was started on the unique listed
        OpenVINO NPU route. It does not claim an independently queried plugin
        architecture ID; that remains a separate hardware fact.
        """
        if self._preprocessing_npu is None:
            return None
        try:
            with self._lock:
                identity = self.process_identity()
                generation = self.owned_startup_generation()
                process = self._managed_process
                argv = getattr(process, "args", None)
                if (identity is None or not isinstance(generation, tuple) or len(generation) != 3
                        or generation[1:] != identity or process is None or process.poll() is not None
                        or self.current_device() != OPENVINO_NPU_PREPROCESSING_DEVICE
                        or self._managed_device != OPENVINO_NPU_PREPROCESSING_DEVICE
                        or not isinstance(argv, (list, tuple)) or not argv
                        or argv.count("--device") != 1):
                    return None
                index = argv.index("--device")
                if index + 1 >= len(argv) or argv[index + 1] != OPENVINO_NPU_PREPROCESSING_DEVICE:
                    return None
                if self._managed_child_environment.get("GGML_OPENVINO_DEVICE") != "NPU":
                    return None
                attempts = self.device_attempts()
                if len(attempts) != 1 or attempts[0][0] != OPENVINO_NPU_PREPROCESSING_DEVICE:
                    return None
                if self.process_identity() != identity or self.owned_startup_generation() != generation:
                    return None
                return {
                    "schema": "llama-cpp-owned-openvino-npu-route/1",
                    "process_identity": identity,
                    "process_generation": generation,
                    "device": OPENVINO_NPU_PREPROCESSING_DEVICE,
                    "device_probe_unique": True,
                    "child_environment": {"GGML_OPENVINO_DEVICE": "NPU"},
                    "runtime_version": OPENVINO_NPU_PREPROCESSING_VERSION,
                    "runtime_archive_sha256": OPENVINO_NPU_PREPROCESSING_WINDOWS_X64[1],
                    "physical_device_architecture": None,
                }
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError):
            return None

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

    def paired_preprocessing_runtime_closure(self) -> dict[str, Any] | None:
        """Observe exact loaded CUDA module closure of this owned Qwen server."""
        if self._preprocessing_cuda is None:
            return None
        try:
            from .process_utils import windows_job_contains_process
            from .selected_stock_packs import _runtime

            with self._lock:
                process = self._managed_process
                identity = self.process_identity()
                generation = self.owned_startup_generation()
                if (process is None or process.poll() is not None or identity is None
                        or not isinstance(generation, tuple) or len(generation) != 3
                        or generation[1:] != identity or not self.preprocessing_explicit_load()
                        or self.current_device() != "CUDA0"):
                    return None
                job = getattr(process, "_local_ai_job_handle", None)
                if (job is None or windows_job_contains_process(job, process.pid,
                        self._managed_process_identity) is not True):
                    return None
                args = getattr(process, "args", None)
                if not isinstance(args, (list, tuple)) or not args or type(args[0]) is not str:
                    return None
                binary_path = Path(args[0])
                if binary_path.is_symlink():
                    return None
                binary = binary_path.resolve(strict=True)
                runtime_root = self.runtime_dir.resolve(strict=True)
                try:
                    binary.relative_to(runtime_root)
                except ValueError:
                    return None
                descriptor, rows = _runtime("cuda")
                first_paths = _windows_loaded_module_paths(process)
                if first_paths is None:
                    return None
                closure = _verify_paired_loaded_modules(first_paths, binary.parent, rows)
                if closure is None:
                    return None
                second_paths = _windows_loaded_module_paths(process)
                if (second_paths != first_paths or process.poll() is not None
                        or self.process_identity() != identity
                        or self.owned_startup_generation() != generation
                        or windows_job_contains_process(job, process.pid,
                            self._managed_process_identity) is not True):
                    return None
                return {"process_generation": generation,
                        "process_identity": identity,
                        "runtime_manifest_sha256": descriptor["runtime_artifact_sha256"],
                        **closure}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return None

    def _vision_route_digest(self) -> str:
        from .cache import stable_hash
        route_digest: str = stable_hash({
            "llama_cpp": self.llama_config, "vision": self.vision_model_logical,
            "default_alias": self._default_alias(), "model_dir": str(self.model_dir.resolve()),
            "runtime_dir": str(self.runtime_dir.resolve()),
        })
        return route_digest

    @staticmethod
    def _read_vision_owner(path: Path) -> dict[str, Any] | None:
        try:
            if path.is_symlink() or path.stat().st_size > 65536:
                return None
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else None
        except (OSError, ValueError, TypeError):
            return None

    def _verified_supervisor_owner(self) -> dict[str, Any] | None:
        owner = self._read_vision_owner(self.state_dir / "supervisor.owner.json")
        if (owner is None or owner != self._read_vision_owner(self.state_dir / "supervisor.lock")
                or process_owner_state(owner, self.state_dir, "supervisor") != "owned"
                or int((self.state_dir / "supervisor.pid").read_text(encoding="utf-8").strip()) != owner.get("pid")):
            return None
        return owner

    def _vision_preset_matches(self, proof: Any) -> bool:
        from .model_file_identity import model_file_stat_identity
        if not isinstance(proof, dict) or proof.get("route") != self._vision_route_digest():
            return False
        preset = self.runtime_dir / "hub.models.ini"
        if (preset.is_symlink() or preset.stat().st_size > 1024 * 1024
                or list(model_file_stat_identity(preset)) != proof.get("preset_stat")):
            return False
        route = self.llama_config.get("models", {}).get(self.vision_model_logical, {})
        if not isinstance(self.vision_model_logical, str) or not isinstance(route, dict):
            return False
        try:
            route = catalog_pinned_model_entry(self.vision_model_logical, route)
        except ValueError:
            return False
        assets = proof.get("assets")
        if not isinstance(assets, dict) or set(assets) != {"model_filename", "mmproj_filename"}:
            return False
        try:
            model_directory = self._route_model_dir(route)
            projector_directory = self.model_dir.resolve()
        except (OSError, ValueError, RuntimeError):
            return False
        for filename_key, digest_key in (("model_filename", "model_sha256"), ("mmproj_filename", "mmproj_sha256")):
            item = assets[filename_key]
            name, digest = route.get(filename_key), route.get(digest_key)
            if (not isinstance(item, dict) or not isinstance(name, str) or Path(name).name != name
                    or item.get("filename") != name):
                return False
            if digest is not None and (
                    not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                    or item.get("sha256") != digest):
                return False
            if digest is None and item.get("sha256") is not None:
                return False
            directory = model_directory if filename_key == "model_filename" else projector_directory
            path = directory / name
            if path.is_symlink() or path.resolve().parent != directory or not path.is_file() or self._lazy_asset_stat(path) != item.get("stat"):
                return False
        return True

    def _native_supervisor_owner_matches(self, native: Any, supervisor: dict[str, Any], device: str) -> bool:
        if (not isinstance(native, dict) or type(native.get("pid")) is not int
                or type(native.get("creation_identity")) is not int or type(supervisor.get("creation_identity")) is not int
                or native.get("creation_identity_type") != supervisor.get("creation_identity_type")
                or native["creation_identity"] < supervisor["creation_identity"]):
            return False
        pid = native["pid"]
        exe = Path(str(native.get("executable", "")))
        if (not exe.is_absolute() or exe.name.lower() not in {"llama-server", "llama-server.exe"}
                or not exe.is_file() or exe.is_symlink()):
            return False
        exe.resolve(strict=True).relative_to(self.runtime_dir.resolve(strict=True))
        return (int(self.pid_path.read_text(encoding="utf-8").strip()) == pid
                and self.mode_path.read_text(encoding="utf-8").strip() == device
                and process_parent_pid(pid) == supervisor.get("pid")
                and find_listening_pid(self._port_and_url()[0]) == pid
                and read_process_identity(pid) == native)

    def _native_vision_owner_matches(self, native: Any, supervisor: dict[str, Any]) -> bool:
        return self._native_supervisor_owner_matches(native, supervisor, "CUDA0")

    def _verified_hub_sibling(self, supervisor: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
        hub = self._read_vision_owner(self.state_dir / "hub.owner.json")
        if (hub is None or process_owner_state(hub, self.state_dir, "hub") != "owned"
                or int((self.state_dir / "hub.pid").read_text(encoding="utf-8").strip()) != hub.get("pid")
                or type(hub.get("creation_identity")) is not int or type(supervisor.get("creation_identity")) is not int
                or hub.get("creation_identity_type") != supervisor.get("creation_identity_type")
                or hub["creation_identity"] < supervisor["creation_identity"]
                or process_parent_pid(hub["pid"]) != supervisor["pid"]):
            return None
        own = read_process_identity(os.getpid())
        if not isinstance(own, dict) or type(own.get("creation_identity")) is not int:
            return None
        if hub["pid"] != os.getpid():
            # Windows venv launcher may own the actual HTTP interpreter.
            executable = Path(str(hub.get("executable", ""))).name.casefold()
            if (os.name != "nt" or executable not in {"python.exe", "pythonw.exe"}
                    or Path(str(own.get("executable", ""))).name.casefold() != executable
                    or own.get("creation_identity_type") != hub.get("creation_identity_type")
                    or own["creation_identity"] < hub["creation_identity"]
                    or process_parent_pid(os.getpid()) != hub["pid"]):
                return None
        return hub, own

    def _supervisor_inventory_enabled(self) -> bool:
        return (llama_cpp_managed_selected(self.config)
                and self.llama_config.get("managed_with_ollama") is not True
                and all(marker is None for marker in (self._preprocessing_igpu, self._preprocessing_cuda,
                                                       self._preprocessing_cpu)))

    def _inventory_artifact_proof(self, native: dict[str, Any]) -> dict[str, Any] | None:
        preset = self.runtime_dir / "hub.models.ini"
        executable = Path(str(native.get("executable", "")))
        for path in (preset, executable):
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_size <= 0
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                return None
        if preset.stat().st_size > 1024 * 1024:
            return None
        executable.resolve(strict=True).relative_to(self.runtime_dir.resolve(strict=True))
        before = self._lazy_asset_stat(preset)
        executable_stat = self._lazy_asset_stat(executable)
        from .model_file_identity import MODEL_VERIFICATION_CACHE, model_file_stat_identity
        sha = MODEL_VERIFICATION_CACHE.verify(
            ("managed-preset", str(preset.resolve())),
            observe=lambda: model_file_stat_identity(preset),
            verify=lambda: self._sha256(preset),
        )
        if self._lazy_asset_stat(preset) != before or self._lazy_asset_stat(executable) != executable_stat:
            return None
        return {"route": self._vision_route_digest(), "preset_sha256": sha, "executable_stat": executable_stat}

    def publish_supervisor_inventory_owner(self) -> bool:
        """Publish read-only alias inventory authority from the launching supervisor."""
        return self._supervisor_inventory_enabled() and self._publish_inventory_receipt(residency=False)

    def mixed_cuda_route(self, model: str) -> bool:
        return (self.llama_config.get("managed_with_ollama") is True
                and self.llama_config.get("mode") == "on"
                and self.llama_config.get("backend") == "cuda"
                and model in managed_model_names(self.llama_config)
                and model != self.vision_model_logical
                and all(marker is None for marker in (self._preprocessing_igpu, self._preprocessing_cuda,
                                                       self._preprocessing_cpu)))

    def publish_supervisor_residency(self) -> bool:
        """Publish launch proofs separately from exclusive inventory authority."""
        return (any(self.mixed_cuda_route(name) for name in managed_model_names(self.llama_config))
                and self._publish_inventory_receipt(residency=True))

    def _publish_inventory_receipt(self, *, residency: bool) -> bool:
        try:
            supervisor = self._verified_supervisor_owner()
            identity = self.process_identity()
            native = self._managed_process_identity
            device = self.current_device()
            port, url = self._port_and_url()
            argv = getattr(self._managed_process, "args", None)
            if (supervisor is None or supervisor.get("pid") != os.getpid() or identity is None
                    or device not in {"none", "SYCL0", "CUDA0", "Vulkan0"} or not isinstance(native, dict)
                    or not isinstance(argv, (list, tuple)) or not argv
                    or Path(str(argv[0])).resolve(strict=True) != Path(str(native.get("executable", ""))).resolve(strict=True)):
                return False
            def argument(flag: str) -> str | None:
                index = argv.index(flag) if argv.count(flag) == 1 else -1
                return str(argv[index + 1]) if 0 <= index < len(argv) - 1 else None
            preset_arg = argument("--models-preset")
            if (preset_arg is None or Path(preset_arg).resolve(strict=True) != (self.runtime_dir / "hub.models.ini").resolve(strict=True)
                    or argument("--host") != "127.0.0.1" or argument("--port") != str(port)
                    or argument("--device") != device):
                return False
            proof = self._inventory_artifact_proof(native)
            if (proof is None or not self._native_supervisor_owner_matches(native, supervisor, device)
                    or self.process_identity() != identity or self._verified_supervisor_owner() != supervisor):
                return False
            receipt = {"schema_version": 1, "supervisor": supervisor, "native": native,
                       "artifacts": proof, "url": url, "device": device}
            filename = "llama.cpp.inventory-owner.json"
            if residency:
                if device != "CUDA0":
                    return False
                filename = "llama.cpp.residency.json"
                models = {}
                for alias, name in self._configured_routes()[1]:
                    digest = self.launched_model_digest(name)
                    if digest and self.mixed_cuda_route(name):
                        models[name] = {"alias": alias, "digest": digest,
                                        "stat": list(self._verified_preset_models[name]["stat"])}
                if not models or self.process_identity() != identity:
                    return False
                receipt["models"] = models
            atomic_write_file(self.state_dir / filename, json.dumps(receipt, sort_keys=True))
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return False

    def supervisor_inventory_identity(self, url: str) -> tuple[int, int] | None:
        """Attest an owned sibling listener for inventory only, never process control."""
        if not self._supervisor_inventory_enabled():
            return None
        return self._inventory_identity(url)

    def mixed_residency(self, model: str) -> tuple[tuple[int, int], str, str, str] | None:
        """Bind the exact deployed text asset to a live supervisor-owned CUDA listener."""
        try:
            if not self.mixed_cuda_route(model):
                return None
            from .model_file_identity import model_file_stat_identity
            entry = catalog_pinned_model_entry(model, self.llama_config["models"][model])
            url = self._port_and_url()[1]
            alias = entry.get("served_model", model)
            if entry.get("url") != url or (alias, model) not in self._configured_routes()[1]:
                return None
            receipt = self._read_vision_owner(self.state_dir / "llama.cpp.residency.json")
            if not receipt or receipt.get("device") != "CUDA0":
                return None
            record = receipt["models"][model]
            path = self.model_dir / entry["model_filename"]
            digest = entry["model_sha256"]
            if (not re.fullmatch(r"[a-f0-9]{64}", digest) or path.is_symlink()
                    or path.resolve().parent != self.model_dir.resolve() or not path.is_file()
                    or record != {"alias": alias, "digest": digest, "stat": list(model_file_stat_identity(path))}):
                return None
            identity = self._inventory_identity(url, expected=receipt)
            return (identity, url, alias, digest) if identity else None
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return None

    def _inventory_identity(self, url: str, *, expected: dict[str, Any] | None = None) -> tuple[int, int] | None:
        try:
            if url != self._port_and_url()[1]:
                return None
            receipt_path = self.state_dir / ("llama.cpp.residency.json" if expected is not None
                                             else "llama.cpp.inventory-owner.json")
            receipt = self._read_vision_owner(receipt_path)
            if expected is not None and receipt != expected:
                return None
            supervisor = self._verified_supervisor_owner()
            if (receipt is None or type(receipt.get("schema_version")) is not int
                    or receipt.get("schema_version") != 1 or supervisor is None
                    or receipt.get("supervisor") != supervisor or receipt.get("url") != url
                    or receipt.get("device") not in {"none", "SYCL0", "CUDA0", "Vulkan0"}):
                return None
            sibling = self._verified_hub_sibling(supervisor)
            if sibling is None:
                return None
            hub, own = sibling
            native = receipt.get("native")
            device = receipt["device"]
            if not isinstance(native, dict) or not self._native_supervisor_owner_matches(native, supervisor, device):
                return None
            proof = self._inventory_artifact_proof(native)
            if (proof is None or proof != receipt.get("artifacts")
                    or self._verified_supervisor_owner() != supervisor
                    or self._verified_hub_sibling(supervisor) != (hub, own)
                    or self._read_vision_owner(receipt_path) != receipt
                    or not self._native_supervisor_owner_matches(native, supervisor, device)):
                return None
            return native["pid"], native["creation_identity"]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return None

    def publish_supervisor_vision_owner(self) -> bool:
        """Publish only a launching supervisor's strictly verified Popen/preset proof."""
        try:
            supervisor = self._verified_supervisor_owner()
            identity = self.process_identity()
            native = self._managed_process_identity
            preset = self._vision_preset_proof
            argv = getattr(self._managed_process, "args", None)
            if (not isinstance(argv, (list, tuple)) or not argv or not isinstance(native, dict)
                    or Path(str(argv[0])).resolve(strict=True) != Path(str(native.get("executable", ""))).resolve(strict=True)):
                return False
            if (supervisor is None or supervisor.get("pid") != os.getpid() or identity is None
                    or self.current_device() != "CUDA0" or not self._vision_preset_matches(preset)
                    or not self._native_vision_owner_matches(native, supervisor)
                    or self.process_identity() != identity or self._verified_supervisor_owner() != supervisor):
                return False
            receipt: dict[str, Any] = {"supervisor": supervisor, "native": native, "preset": preset,
                       "url": self._port_and_url()[1], "device": "CUDA0"}
            if self._explicit_vision_loads_selected() and self._exact_no_autoload_argv(argv):
                receipt["explicit_model_loads"] = True
            atomic_write_file(self.state_dir / "llama.cpp.vision-owner.json", json.dumps(receipt, sort_keys=True))
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return False

    def supervisor_vision_identity(self, model: str, *, require_explicit_load: bool = False) -> tuple[int, int, str] | None:
        """Read-only proof for the exact selected vision role, never lifecycle authority."""
        if model != self.vision_model_logical or (require_explicit_load and not self._explicit_vision_loads_selected()):
            return None
        try:
            from .cache import stable_hash
            receipt_path = self.state_dir / "llama.cpp.vision-owner.json"
            receipt = self._read_vision_owner(receipt_path)
            supervisor = self._verified_supervisor_owner()
            if (receipt is None or supervisor is None or receipt.get("supervisor") != supervisor
                    or receipt.get("device") != "CUDA0" or receipt.get("url") != self._port_and_url()[1]
                    or (require_explicit_load and receipt.get("explicit_model_loads") is not True)
                    or not self._vision_preset_matches(receipt.get("preset"))):
                return None
            sibling = self._verified_hub_sibling(supervisor)
            if sibling is None:
                return None
            hub, own = sibling
            native = receipt.get("native")
            if (not isinstance(native, dict) or not self._native_vision_owner_matches(native, supervisor)
                    or self._verified_supervisor_owner() != supervisor
                    or process_owner_state(hub, self.state_dir, "hub") != "owned"
                    or read_process_identity(os.getpid()) != own
                    or self._read_vision_owner(receipt_path) != receipt
                    or not self._native_vision_owner_matches(native, supervisor)):
                return None
            return native["pid"], native["creation_identity"], stable_hash(receipt)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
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
        deadline = time.monotonic() + max(0.0, timeout)
        default_alias = self._default_alias()
        while time.monotonic() < deadline:
            if should_stop is not None and should_stop():
                return False
            if process.poll() is not None:
                return False
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                with urlopen(f"{url}/models", timeout=min(1.0, remaining)) as response:
                    import json
                    body = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
                if time.monotonic() >= deadline or (should_stop is not None and should_stop()):
                    return False
                rows = body.get("data", []) if isinstance(body, dict) else []
                for row in rows if isinstance(rows, list) else []:
                    if isinstance(row, dict) and row.get("id") == default_alias:
                        status = row.get("status", {})
                        isolated = any(value is not None for value in (self._preprocessing_cuda, self._preprocessing_igpu, self._preprocessing_cpu, self._preprocessing_npu))
                        if ((managed_cuda_admission(self.llama_config) or isolated) and isinstance(status, dict)
                                and not status.get("failed") and str(status.get("value", "")).lower() == "unloaded"):
                            return True
                        if isinstance(status, dict) and str(status.get("value", "")).lower() == "loaded":
                            return True
                        if isinstance(status, dict) and status.get("failed"):
                            return False
            except Exception:
                pass
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(0.25, remaining))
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

    def _startup_listener_identity(self, process: subprocess.Popen[Any], port: int, *,
                                   should_stop: Any) -> tuple[dict[str, Any] | None, str | None]:
        """After native readiness, retry one missing observation, never a foreign PID/birth."""
        previous: dict[str, Any] | None = None
        for attempt in range(2):
            if should_stop():
                return None, "startup_cancelled"
            if process.poll() is not None:
                return None, "process_exited"
            try:
                identity = read_process_identity(process.pid)
                listener_pid = find_listening_pid(port)
            except (OSError, ValueError, TypeError):
                identity = None
                listener_pid = None
            if listener_pid not in (None, 0, process.pid):
                return None, "listener_foreign"
            valid = isinstance(identity, dict) and type(identity.get("creation_identity")) is int
            if valid and previous is not None and identity != previous:
                return None, "process_identity_changed"
            if valid and listener_pid == process.pid and process.poll() is None and not should_stop():
                return identity, None
            if valid:
                previous = identity
            if attempt == 0:
                time.sleep(0.1)
        return None, "listener_identity_unverified"

    def startup_failure_status(self) -> dict[str, Any]:
        """Return the last startup attempt's typed outcome without another endpoint probe."""
        reason = self._startup_failure_reason
        return {"reason": reason, "detail": self._last_error, "attempted": self._startup_attempted,
                "cleanup_confirmed": self._startup_cleanup_confirmed,
                "retryable": reason in {"listener_identity_unverified", "listener_foreign", "startup_cooldown",
                                        "route_identity_unverified", "port_unavailable", "startup_cancelled"},
                "retry_after_seconds": max(0.0, self._retry_after - time.monotonic())}

    def owned_startup_generation(self) -> tuple[str, int, int] | None:
        """The newly ready listener's verified PID/birth, not a fresh probe per request."""
        return self._owned_startup_generation

    def ensure_running(self, *, should_stop: Any | None = None) -> bool:
        self._owned_startup_generation = None
        self._startup_failure_reason = "backend_start_failed"
        self._startup_attempted = False
        self._startup_cleanup_confirmed = (self._managed_process is None and not self.pid_path.exists()
                                           and not self.pid_path.is_symlink())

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

        def existing_route_ready() -> bool:
            if self._preprocessing_npu is not None:
                ready = self.current_device() == OPENVINO_NPU_PREPROCESSING_DEVICE
            elif self._preprocessing_cuda is not None:
                ready = self.current_device() == "CUDA0"
            elif self._preprocessing_cpu is not None:
                ready = self.current_device() == "none"
            elif self._preprocessing_igpu is not None:
                ready = self.current_device() is not None
            else:
                ready = required_device is None or self.current_device() == required_device
            self._startup_failure_reason = None if ready else "route_identity_unverified"
            if not ready:
                self._last_error = "Existing llama-server route identity is not verified."
            return ready

        if stopped():
            self._startup_failure_reason = "startup_cancelled"
            return False
        if self.is_online():
            return existing_route_ready()
        with self._lock:
            if stopped():
                self._startup_failure_reason = "startup_cancelled"
                return False
            if self.is_online():
                return existing_route_ready()
            if (managed_cuda_admission(self.llama_config) or self._preprocessing_igpu is not None
                    or self._preprocessing_cpu is not None or self._preprocessing_cuda is not None
                    or self._preprocessing_npu is not None):
                port: int | None = None
                try:
                    port, _ = self._port_and_url()
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                        if sys.platform == "win32":
                            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                        probe.bind(("127.0.0.1", port))
                except (OSError, ValueError, TypeError) as exc:
                    port_label = str(port) if port is not None else "configured"
                    self._last_error = f"llama-server port {port_label} is unavailable: {exc}"
                    self._startup_failure_reason = "port_unavailable"
                    return False
            if time.monotonic() < self._retry_after:
                self._startup_failure_reason = "startup_cooldown"
                return False
            self._startup_attempted = True
            try:
                # Request-time startup may reuse installed artifacts only.
                # Downloading a runtime belongs to explicit setup provisioning.
                self.provision(allow_download=False)
            except Exception as exc:
                self._last_error = str(exc)
                self._retry_after = time.monotonic() + 60.0
                return False
            if stopped():
                self._startup_failure_reason = "startup_cancelled"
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
                elif pid_alive(stale_pid):
                    executable = Path(process_executable(stale_pid) or "").name.lower()
                    if executable in {"llama-server", "llama-server.exe"}:
                        self._last_error = "Cannot safely recycle an existing llama-server without its owned process handle."
                        self._retry_after = time.monotonic() + 60.0
                        return False
            self.pid_path.unlink(missing_ok=True)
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
            try:
                ram_cache_mib = self._configured_moe_ram_cache_mib()
            except ValueError as exc:
                self._last_error = str(exc)
                return False
            if ram_cache_mib is not None and ram_cache_mib > 0 and not any(device.startswith("CUDA") for device, _ in attempts):
                self._last_error = "moe_ram_cache_mib requires an available CUDA startup route"
                return False
            failed_attempts: list[str] = []
            failure_reasons: list[str] = []
            for device, wait_seconds in attempts:
                if stopped():
                    self._startup_failure_reason = "startup_cancelled"
                    return False
                if ram_cache_mib is not None and ram_cache_mib > 0 and not device.startswith("CUDA"):
                    continue
                # Router child servers do not inherit the parent CLI's --device.
                # Put the selected backend in the wildcard preset for each attempt.
                supported_options = self._runner_options(binary)
                if (ram_cache_mib is not None and ram_cache_mib > 0
                        and "env:LLAMA_MOE_RAM_CACHE_MIB" not in supported_options):
                    self._last_error = (
                        "moe_ram_cache_mib requires a managed llama-server binary whose --help "
                        "advertises LLAMA_MOE_RAM_CACHE_MIB"
                    )
                    return False
                self._write_preset(device=device, supported_options=supported_options, require_capabilities=True)
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                args = self._router_start_args(binary, port, device, supported_options)
                share_console = windows_console_attached()
                kwargs = hidden_run_kwargs(new_group=True, share_console=share_console)
                child_env = self._child_environment(device, supported_options)
                if child_env is not None:
                    kwargs["env"] = child_env
                if os.name != "nt":
                    kwargs["start_new_session"] = True
                proc: subprocess.Popen[Any] | None = None
                launch_digests = {
                    name: digest for name in getattr(self, "_verified_preset_models", {})
                    if (digest := self.verified_preset_model_digest(name)) is not None
                }
                launch_draft_digests = {
                    name: digest for name in getattr(self, "_verified_preset_drafts", {})
                    if (digest := self.verified_preset_draft_digest(name)) is not None
                }
                self._startup_cleanup_confirmed = False
                with self.log_path.open("ab") as log_file:
                    try:
                        proc = popen_managed(
                            args, stdin=subprocess.DEVNULL, stdout=log_file,
                            stderr=subprocess.STDOUT, share_console=share_console, **kwargs,
                        )
                        self.pid_path.write_text(str(proc.pid), encoding="utf-8")
                    except Exception:
                        if proc is not None:
                            if not self._terminate_owned_process(proc, 2.0):
                                self._managed_process = proc
                        self._last_error = "Could not start llama-server. See state/logs/llama.cpp-server.log."
                        self._retry_after = time.monotonic() + 60.0
                        return False
                ready = (self._ready(url, wait_seconds, proc, should_stop=stopped) if should_stop is not None
                         else self._ready(url, wait_seconds, proc)) if proc is not None else False
                # Every isolated route must bind the native-ready listener to
                # the same Popen handle and OS creation identity. A transient
                # missing observation permits one recheck of this process only.
                require_owned = (required_device is not None or any(value is not None for value in (
                    self._preprocessing_igpu, self._preprocessing_cpu, self._preprocessing_cuda,
                    self._preprocessing_npu)))
                process_identity = None
                identity_failure = None
                listener_owned = False
                if proc is not None and ready:
                    if require_owned:
                        process_identity, identity_failure = self._startup_listener_identity(proc, port, should_stop=stopped)
                        listener_owned = process_identity is not None
                    else:
                        process_identity = read_process_identity(proc.pid)
                        listener_owned = (isinstance(process_identity, dict)
                            and type(process_identity.get("creation_identity")) is int
                            and find_listening_pid(port) == proc.pid)
                elif proc is not None:
                    process_identity = read_process_identity(proc.pid)
                if (proc is not None and ready and not stopped()
                        and (not require_owned or process_identity is not None)):
                    self._managed_process = proc
                    self._managed_process_identity = process_identity
                    self._managed_device = device
                    self._managed_child_environment = ({
                        "GGML_OPENVINO_DEVICE": child_env.get("GGML_OPENVINO_DEVICE", "")
                    } if self._preprocessing_npu is not None and isinstance(child_env, dict) else {})
                    if listener_owned and process_identity is not None:
                        self._launched_model_digests = (
                            (proc.pid, process_identity["creation_identity"]), launch_digests
                        )
                        self._launched_draft_digests = (
                            (proc.pid, process_identity["creation_identity"]), launch_draft_digests
                        )
                    if listener_owned and process_identity is not None:
                        self._owned_startup_generation = (url, proc.pid, process_identity["creation_identity"])
                    self._recovery_process = proc
                    self._prepared_recovery_routes = dict(self._recovery_routes)
                    self.mode_path.write_text(device, encoding="utf-8")
                    self._last_error = ""
                    self._startup_failure_reason = None
                    self._retry_after = 0.0
                    return True
                if proc is not None:
                    exit_code = proc.poll()
                    if not self._terminate_owned_process(proc, 2.0):
                        self._managed_process = proc
                        self._managed_process_identity = process_identity
                        self._managed_device = device
                        self._managed_child_environment = ({
                            "GGML_OPENVINO_DEVICE": child_env.get("GGML_OPENVINO_DEVICE", "")
                        } if self._preprocessing_npu is not None and isinstance(child_env, dict) else {})
                        self._last_error = (
                            f"llama-server {device} could not be stopped after a failed health check. "
                            "See state/logs/llama.cpp-server.log."
                        )
                        self._retry_after = time.monotonic() + 60.0
                        return False
                    if exit_code is not None:
                        failed_attempts.append(f"{device} exit code {exit_code}")
                    elif ready and identity_failure is not None:
                        failed_attempts.append(f"{device} endpoint listener identity was not verified ({identity_failure})")
                        failure_reasons.append(identity_failure)
                    else:
                        failed_attempts.append(f"{device} did not become healthy")
                        failure_reasons.append("backend_start_failed")
                self.pid_path.unlink(missing_ok=True)
                self._startup_cleanup_confirmed = self._managed_process is None
                if stopped():
                    self._startup_failure_reason = "startup_cancelled"
                    return False
            failure_detail = "; ".join(failed_attempts) or "no backend attempt completed"
            self._last_error = (
                f"llama-server did not become healthy ({failure_detail}). "
                "See state/logs/llama.cpp-server.log."
            )
            if len(failure_reasons) == len(failed_attempts) and failure_reasons and len(set(failure_reasons)) == 1:
                self._startup_failure_reason = failure_reasons[0]
            self._retry_after = time.monotonic() + 60.0
            return False

    def stop(self) -> bool:
        if not self._lock.acquire(timeout=3.0):
            return False
        try:
            try:
                pid = int(self.pid_path.read_text(encoding="utf-8").strip() or 0)
            except FileNotFoundError:
                if (self._startup_attempted and self._startup_cleanup_confirmed
                        and self._managed_process is None and not self.pid_path.is_symlink()):
                    return True
                # A genuinely dormant, selected lazy route has no owned child
                # to stop. Require the same exclusive endpoint witness and
                # positive terminal proof of any old receipts as inventory.
                try:
                    _, url = self._port_and_url()
                    names = tuple(managed_model_names(self.llama_config))
                    return self._dormant_endpoint_observed_at(
                        url, names, allow_terminal_receipts=True,
                    ) is not None
                except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
                    return False
            except (OSError, ValueError):
                return False
            process = self._managed_process
            if process is not None:
                # The Popen handle is the ownership proof. A PID file may be
                # stale or replaced; never turn that mismatch into authority
                # to terminate another llama-server by its numeric PID.
                if process.pid != pid:
                    return False
                stopped = self._terminate_owned_process(process, 3.0)
                if stopped:
                    self._managed_process = None
                    self._managed_process_identity = None
                    self._managed_device = None
                    self._managed_child_environment = {}
            else:
                # Without the original process handle this instance has no
                # proof that a live PID belongs to it. Only remove a stale
                # marker after the recorded process is confirmed gone.
                if pid_alive(pid):
                    return False
                else:
                    self.pid_path.unlink(missing_ok=True)
                    return False
            if stopped:
                self.pid_path.unlink(missing_ok=True)
            return stopped
        finally:
            self._lock.release()

    def status(self) -> dict[str, Any]:
        selected = llama_cpp_managed_selected(self.config) or self.llama_config.get("managed_with_ollama") is True
        mode = self.mode_path.read_text(encoding="utf-8").strip() if self.mode_path.exists() else ""
        _, url = self._port_and_url()
        return {"selected": selected, "online": self.is_online() if selected else False, "mode": mode, "last_error": self._last_error, "url": url, "runtime_dir": str(self.runtime_dir), "model_path": str(self.model_path), "moe_ram_cache_plan": self._moe_ram_cache_plan}
