"""Bounded native smoke runner for an already staged stock model pack.

This module verifies the exact local pack closure before starting a caller
provided runtime command. The caller must supply a command builder backed by a
runtime version whose CLI options have been qualified elsewhere. Passing this
smoke check does not qualify model quality or hardware performance.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.error import URLError
from urllib.request import urlopen

from . import selected_stock_packs as stock
from .process_utils import popen_managed, terminate_tree


class ManagedStockSmokeError(ValueError):
    """A staged pack or its bounded native smoke did not satisfy its contract."""


@dataclass(frozen=True, slots=True)
class SmokeInvocation:
    """Exact process and model binding supplied by a qualified runtime adapter."""

    argv: tuple[str, ...]
    base_url: str
    model_path: str
    model_alias: str
    environment: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class NativeSmokeReceipt:
    schema: str
    status: str
    profile_id: str
    model_id: str
    manifest_sha256: str
    closure_sha256: str
    runtime_executable_sha256: str
    health_checked: bool
    model_identity_checked: bool
    process_started: bool
    process_terminated: bool
    elapsed_ms: int
    physical_qualification: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "status": self.status,
            "profile_id": self.profile_id,
            "model_id": self.model_id,
            "manifest_sha256": self.manifest_sha256,
            "closure_sha256": self.closure_sha256,
            "runtime_executable_sha256": self.runtime_executable_sha256,
            "health_checked": self.health_checked,
            "model_identity_checked": self.model_identity_checked,
            "process_started": self.process_started,
            "process_terminated": self.process_terminated,
            "elapsed_ms": self.elapsed_ms,
            "physical_qualification": self.physical_qualification,
        }


CommandFactory = Callable[[Mapping[str, Any], Mapping[str, str], Path, int, str], SmokeInvocation]


def _sha256_file(path: Path) -> tuple[int, str]:
    if path.is_symlink() or not path.is_file():
        raise ManagedStockSmokeError("managed_stock_smoke_file_not_regular")
    try:
        resolved = path.resolve(strict=True)
        if resolved != path:
            raise ManagedStockSmokeError("managed_stock_smoke_path_not_canonical")
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(block)
                digest.update(block)
        return size, digest.hexdigest()
    except OSError as exc:
        raise ManagedStockSmokeError("managed_stock_smoke_file_unreadable") from exc


def _profile_closure(profile: Mapping[str, Any]) -> dict[str, tuple[int, str]]:
    expected: dict[str, tuple[int, str]] = {}
    for artifact in profile.get("artifacts", ()):
        if not isinstance(artifact, Mapping):
            raise ManagedStockSmokeError("managed_stock_smoke_manifest_invalid")
        filename = artifact.get("filename")
        kind = artifact.get("kind")
        size = artifact.get("size_bytes")
        digest = artifact.get("sha256")
        if (type(filename) is not str or not filename or Path(filename).name != filename
                or type(kind) is not str or not kind or type(size) is not int or size < 0
                or type(digest) is not str or len(digest) != 64):
            raise ManagedStockSmokeError("managed_stock_smoke_manifest_invalid")
        key = f"model:{filename}"
        if key in expected:
            raise ManagedStockSmokeError("managed_stock_smoke_manifest_duplicate_member")
        expected[key] = (size, digest)
    for row in profile.get("runtime_files", ()):
        if (not isinstance(row, Sequence) or isinstance(row, (str, bytes)) or len(row) != 3):
            raise ManagedStockSmokeError("managed_stock_smoke_manifest_invalid")
        filename, size, digest = row
        if (type(filename) is not str or not filename or Path(filename).name != filename
                or type(size) is not int or size < 0 or type(digest) is not str or len(digest) != 64):
            raise ManagedStockSmokeError("managed_stock_smoke_manifest_invalid")
        key = f"runtime:{filename}"
        if key in expected:
            raise ManagedStockSmokeError("managed_stock_smoke_manifest_duplicate_member")
        expected[key] = (size, digest)
    if not expected:
        raise ManagedStockSmokeError("managed_stock_smoke_manifest_empty")
    return expected


def _verify_stage(stage: Any) -> tuple[dict[str, Any], dict[str, str], str, str]:
    profile_id = getattr(stage, "profile_id", None)
    manifest_sha256 = getattr(stage, "manifest_sha256", None)
    if (type(profile_id) is not str or not profile_id or type(manifest_sha256) is not str
            or len(manifest_sha256) != 64
            or any(character not in "0123456789abcdef" for character in manifest_sha256)):
        raise ManagedStockSmokeError("managed_stock_smoke_stage_receipt_invalid")
    try:
        profile = stock._profile(profile_id)
    except Exception as exc:
        raise ManagedStockSmokeError("managed_stock_smoke_profile_unknown") from exc
    expected = _profile_closure(profile)
    members = getattr(stage, "members", None)
    if not isinstance(members, Sequence) or isinstance(members, (str, bytes)):
        raise ManagedStockSmokeError("managed_stock_smoke_stage_receipt_invalid")
    observed: dict[str, tuple[int, str]] = {}
    paths: dict[str, str] = {}
    for member in members:
        kind = getattr(member, "kind", None)
        destination_raw = getattr(member, "destination", None)
        if type(kind) is not str or kind not in {"model", "runtime"} or type(destination_raw) is not str:
            raise ManagedStockSmokeError("managed_stock_smoke_stage_receipt_invalid")
        destination = Path(destination_raw)
        key = f"{kind}:{destination.name}"
        if key in observed or destination.parent.resolve(strict=True) != destination.parent:
            raise ManagedStockSmokeError("managed_stock_smoke_stage_receipt_invalid")
        size, digest = _sha256_file(destination)
        if (getattr(member, "size_bytes", None), getattr(member, "sha256", None)) != (size, digest):
            raise ManagedStockSmokeError("managed_stock_smoke_stage_receipt_drift")
        observed[key] = (size, digest)
        paths[key] = str(destination)
    if observed != expected:
        raise ManagedStockSmokeError("managed_stock_smoke_closure_mismatch")
    closure_bytes = json.dumps(
        {key: {"size_bytes": value[0], "sha256": value[1]} for key, value in sorted(observed.items())},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    model_key = next((key for key in expected if key.startswith("model:")), None)
    if model_key is None:
        raise ManagedStockSmokeError("managed_stock_smoke_model_missing")
    model_digest = expected[model_key][1]
    model_id = f"{profile['model']}@sha256:{model_digest}"
    return profile, paths, hashlib.sha256(closure_bytes).hexdigest(), model_id


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _http_ok(url: str, timeout: float) -> bool:
    try:
        with urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (OSError, URLError, ValueError):
        return False


def _http_model_ids(url: str, timeout: float) -> set[str] | None:
    try:
        with urlopen(url, timeout=timeout) as response:
            if not 200 <= response.status < 300:
                return None
            data = json.loads(response.read(1024 * 1024))
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return None
        return {row["id"] for row in rows if isinstance(row, dict) and type(row.get("id")) is str}
    except (OSError, URLError, ValueError, TypeError):
        return None


_SUPPORTED_LLAMA_SERVER_PROFILES = frozenset({
    "nomic-cuda-batch64-t2",
    "nomic-notebook-cpu-batch8-t4",
    "gemma-cpu-short-4k",
    "gemma-notebook-arc-ov-4096",
    "gemma-notebook-arc-ov-16384",
    "gemma-notebook-npu-ov-4096",
    "qwen-cuda-short-q4-dflash2-n7",
})


def _probe_llama_server_options(executable: Path) -> frozenset[str]:
    """Read advertised options from exact pinned runner, with a short deadline."""
    try:
        result = subprocess.run(
            [str(executable), "--help"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
            timeout=3, check=False, text=True, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagedStockSmokeError("managed_stock_smoke_runner_help_failed") from exc
    output = result.stdout or ""
    if result.returncode != 0 or len(output) > 1_000_000:
        raise ManagedStockSmokeError("managed_stock_smoke_runner_help_unverified")
    options = {"--" + name for name in re.findall(r"(?<![A-Za-z0-9])--([a-z0-9]+(?:-[a-z0-9]+)*)", output)}
    if "--spec-type" in options:
        for spec_type in ("draft-dspark", "draft-mtp", "draft-dflash2"):
            if re.search(r"\b" + spec_type + r"\b", output):
                options.add("spec-type:" + spec_type)
    return frozenset(options)


def _probe_llama_server_devices(executable: Path, environment: Mapping[str, str]) -> str:
    """Read native device names without loading a model."""
    child_env = os.environ.copy()
    child_env.pop("GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY", None)
    child_env.pop("GGML_OPENVINO_ENABLE_FALLBACK", None)
    child_env.update(environment)
    try:
        result = subprocess.run(
            [str(executable), "--list-devices"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, env=child_env,
            timeout=3, check=False, text=True, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagedStockSmokeError("managed_stock_smoke_device_probe_failed") from exc
    if result.returncode != 0 or len(result.stdout or "") > 1_000_000:
        raise ManagedStockSmokeError("managed_stock_smoke_device_probe_unverified")
    return result.stdout or ""


def _openvino_integrated_device_matches(output: str, selected: str) -> bool:
    from .hardware import _device_name_key, _intel_gpu_kind

    if (type(output) is not str or len(output) > 1_000_000
            or type(selected) is not str or not re.fullmatch(r"OPENVINO[0-9]+", selected, re.I)):
        return False
    # Device identifiers and display names must come from the same line.
    # An empty name or duplicate alias leaves the inventory ambiguous.
    rows = []
    for line in output.splitlines():
        match = re.fullmatch(r"[ \t]*(OPENVINO[0-9]+):[ \t]*(.*)", line, re.I)
        if match:
            rows.append((match[1].upper(), match[2].strip()))
    if (not rows or any(not name for _, name in rows)
            or len({device for device, _ in rows}) != len(rows)):
        return False
    integrated = []
    for device, name in rows:
        key = _device_name_key(name)
        if ("intel" in key.split() and _intel_gpu_kind(key) == "integrated"
                and re.search(r"\b(?:arc|iris|uhd|igpu|gpu|graphics)\b", key)
                and not re.search(r"\b(?:cpu|npu|neural|ai boost)\b", key)):
            integrated.append(device)
    return integrated == [selected.upper()]


def _openvino_npu_selector_matches(output: str, selected: str) -> bool:
    """Require one unambiguous listed Intel NPU at the exact OpenVINO selector."""
    if (type(output) is not str or len(output) > 1_000_000 or selected != "OPENVINO2"):
        return False
    rows = []
    for line in output.splitlines():
        match = re.fullmatch(r"\s*(OPENVINO[0-9]+):\s*(.*)", line, re.I)
        if match:
            rows.append((match[1].upper(), match[2].strip()))
    if (not rows or any(not name for _, name in rows)
            or len({device for device, _ in rows}) != len(rows)):
        return False
    npus = [device for device, name in rows
            if "intel" in name.casefold() and re.search(r"\b(?:npu|neural|ai boost)\b", name, re.I)]
    return npus == ["OPENVINO2"]


def _append_flag(argv: list[str], supported: frozenset[str], flag: str, value: Any) -> None:
    if flag not in supported:
        raise ManagedStockSmokeError("managed_stock_smoke_runner_option_unavailable")
    if type(value) is bool:
        if value:
            argv.append(flag)
        else:
            negative = "--no-" + flag[2:] if flag.startswith("--") else ""
            if negative not in supported:
                raise ManagedStockSmokeError("managed_stock_smoke_runner_option_unavailable")
            argv.append(negative)
        return
    if value is None or isinstance(value, (dict, list, tuple)):
        raise ManagedStockSmokeError("managed_stock_smoke_route_value_unsupported")
    argv.extend((flag, str(value)))


class SelectedStockLlamaServerCommandFactory:
    """Build commands only for three exact stock profiles with explicit flags."""

    def __init__(self, option_probe: Callable[[Path], frozenset[str]] = _probe_llama_server_options,
                 device_probe: Callable[[Path, Mapping[str, str]], str] | None = None) -> None:
        self.option_probe = option_probe
        self.device_probe = device_probe or _probe_llama_server_devices

    def __call__(
        self,
        profile: Mapping[str, Any],
        paths: Mapping[str, str],
        executable: Path,
        port: int,
        model_id: str,
    ) -> SmokeInvocation:
        profile_id = profile.get("profile_id")
        if (profile_id not in _SUPPORTED_LLAMA_SERVER_PROFILES
                and profile_id != "qwen-vision-nvfp4-b13584-cuda"):
            raise ManagedStockSmokeError("managed_stock_smoke_profile_command_unsupported")
        route = profile.get("route_settings")
        execution = profile.get("execution")
        runtime = profile.get("runtime")
        if not isinstance(route, Mapping) or not isinstance(execution, Mapping) or not isinstance(runtime, Mapping):
            raise ManagedStockSmokeError("managed_stock_smoke_profile_invalid")
        expected_exe_sha = runtime.get("executable_sha256")
        _, executable_sha = _sha256_file(executable)
        if type(expected_exe_sha) is not str or executable_sha != expected_exe_sha:
            raise ManagedStockSmokeError("managed_stock_smoke_executable_digest_mismatch")
        model_filename = route.get("model_filename")
        model_path = paths.get(f"model:{model_filename}") if type(model_filename) is str else None
        if type(model_path) is not str:
            raise ManagedStockSmokeError("managed_stock_smoke_model_missing")
        supported = self.option_probe(executable)
        if not isinstance(supported, frozenset):
            raise ManagedStockSmokeError("managed_stock_smoke_runner_help_unverified")
        argv = [str(executable), "--model", model_path]

        route_flags = (
            ("context_length", "--ctx-size"),
            ("parallel", "--parallel"),
            ("threads", "--threads"),
            ("threads_batch", "--threads-batch"),
            ("batch_size", "--batch-size"),
            ("ubatch_size", "--ubatch-size"),
            ("cache_type_k", "--cache-type-k"),
            ("cache_type_v", "--cache-type-v"),
            ("cache_ram", "--cache-ram"),
            ("flash_attention", "--flash-attn"),
            ("pooling", "--pooling"),
            ("embd_normalize", "--embd-normalize"),
            ("fit", "--fit"),
            ("load_mode", "--load-mode"),
            ("lazy_mode", "--lazy-mode"),
        )
        gpu_flag = "--n-gpu-layers" if "--n-gpu-layers" in supported else "--gpu-layers"
        _append_flag(argv, supported, gpu_flag, route.get("gpu_layers"))
        for key, flag in route_flags:
            value = route.get(key)
            if value is not None:
                _append_flag(argv, supported, flag, value)
        if route.get("embedding") is True:
            _append_flag(argv, supported, "--embedding", True)
        if route.get("mmproj_filename") is not None:
            projector = paths.get(f"model:{route['mmproj_filename']}")
            if type(projector) is not str:
                raise ManagedStockSmokeError("managed_stock_smoke_projector_missing")
            _append_flag(argv, supported, "--mmproj", projector)

        if profile_id in {"qwen-vision-nvfp4-b13584-cuda", "nomic-cuda-batch64-t2"}:
            # Bind the native process to the only enumerated CUDA device.
            devices = self.device_probe(executable, {})
            cuda_rows = []
            if type(devices) is str and len(devices) <= 1_000_000:
                for line in devices.splitlines():
                    match = re.fullmatch(r"[ \t]*(CUDA[0-9]+):[ \t]*(.*)", line, re.I)
                    if match:
                        cuda_rows.append((match[1].upper(), match[2].strip()))
            if (runtime.get("accelerator") != "cuda" or runtime.get("device") != "cuda:0"
                    or execution.get("native_device") != "CUDA0" or route.get("gpu_layers") != 99
                    or len(cuda_rows) != 1 or cuda_rows[0][0] != "CUDA0" or not cuda_rows[0][1]):
                raise ManagedStockSmokeError("managed_stock_smoke_cuda_device_unverified")
            _append_flag(argv, supported, "--device", "CUDA0")

        if profile_id == "qwen-vision-nvfp4-b13584-cuda":
            if (route.get("reasoning") != "off" or type(route.get("image_min_tokens")) is not int
                    or route["image_min_tokens"] <= 0):
                raise ManagedStockSmokeError("managed_stock_smoke_vision_profile_invalid")
            _append_flag(argv, supported, "--image-min-tokens", route["image_min_tokens"])
            _append_flag(argv, supported, "--reasoning", "off")

        if profile_id == "gemma-cpu-short-4k":
            if (runtime.get("accelerator") != "cpu" or route.get("gpu_layers") != 0
                    or route.get("reasoning") != "off" or route.get("context_shift") is not False):
                raise ManagedStockSmokeError("managed_stock_smoke_cpu_profile_invalid")
            _append_flag(argv, supported, "--reasoning", "off")

        environment: tuple[tuple[str, str], ...] = ()
        if profile_id == "nomic-cuda-batch64-t2":
            if execution.get("process_local_env") != {"KMP_BLOCKTIME": "0"}:
                raise ManagedStockSmokeError("managed_stock_smoke_cuda_environment_invalid")
            environment = (("KMP_BLOCKTIME", "0"),)
        if profile_id in {"gemma-notebook-arc-ov-4096", "gemma-notebook-arc-ov-16384"}:
            expected_env = {
                "GGML_OPENVINO_DEVICE": "GPU",
                "GGML_OPENVINO_REDUCE_COMPILE_MEM": "1",
                "GGML_OPENVINO_COMPILE_MEM_SPILL": "0",
                "GGML_OPENVINO_GPU_CONFIG": "COMPILATION_NUM_THREADS=2",
            }
            if profile_id == "gemma-notebook-arc-ov-16384":
                expected_env["GGML_OPENVINO_ENABLE_FALLBACK"] = "0"
            if (runtime.get("accelerator") != "openvino" or execution.get("native_device") != "OPENVINO1"
                    or route.get("reasoning") != "off" or route.get("context_shift") is not False
                    or execution.get("process_local_env") != expected_env):
                raise ManagedStockSmokeError("managed_stock_smoke_openvino_profile_invalid")
            if not _openvino_integrated_device_matches(self.device_probe(executable, expected_env), "OPENVINO1"):
                raise ManagedStockSmokeError("managed_stock_smoke_openvino_device_unverified")
            _append_flag(argv, supported, "--device", "OPENVINO1")
            _append_flag(argv, supported, "--reasoning", "off")
            environment = tuple(sorted(expected_env.items()))
        if profile_id == "gemma-notebook-npu-ov-4096":
            expected_env = {"GGML_OPENVINO_DEVICE": "NPU"}
            if (runtime.get("accelerator") != "openvino-npu"
                    or runtime.get("revision") != "10bca5f4060f04e1841e6d40a8161a193834b123"
                    or execution.get("native_device") != "OPENVINO2"
                    or execution.get("process_local_env") != expected_env
                    or route.get("context_length") != 4096
                    or route.get("cache_type_k") != "f16" or route.get("cache_type_v") != "f16"
                    or route.get("context_shift") is not False
                    or execution.get("max_output_tokens") is not None
                    or execution.get("truncate") is not False
                    or execution.get("quality_status") != "accepted_unqualified"):
                raise ManagedStockSmokeError("managed_stock_smoke_openvino_npu_profile_invalid")
            if not _openvino_npu_selector_matches(self.device_probe(executable, expected_env), "OPENVINO2"):
                raise ManagedStockSmokeError("managed_stock_smoke_openvino_npu_device_unverified")
            _append_flag(argv, supported, "--device", "OPENVINO2")
            _append_flag(argv, supported, "--reasoning", "off")
            environment = tuple(sorted(expected_env.items()))

        if profile_id == "qwen-cuda-short-q4-dflash2-n7":
            from .preprocessing_speculative_presets import (
                RUNNER_CAPABILITY, RUNNER_SHA256,
                require_short_speculation_capabilities, short_speculation_options,
            )
            if executable_sha != RUNNER_SHA256:
                raise ManagedStockSmokeError("managed_stock_smoke_runner_identity_mismatch")
            route_entry = dict(route)
            options = short_speculation_options(str(profile.get("model")), route_entry)
            if options is None:
                raise ManagedStockSmokeError("managed_stock_smoke_speculation_profile_missing")
            supported = frozenset((*supported, RUNNER_CAPABILITY))
            try:
                require_short_speculation_capabilities(route_entry, options, supported)
            except ValueError as exc:
                raise ManagedStockSmokeError("managed_stock_smoke_runner_capability_missing") from exc
            _append_flag(argv, supported, "--no-models-autoload", True)
            draft_filename = route.get("spec_draft_model_filename")
            draft_path = paths.get(f"model:{draft_filename}") if type(draft_filename) is str else None
            if type(draft_path) is not str:
                raise ManagedStockSmokeError("managed_stock_smoke_draft_missing")
            _append_flag(argv, supported, "--spec-type", route["spec_type"])
            _append_flag(argv, supported, "--model-draft", draft_path)
            _append_flag(argv, supported, "--spec-draft-n-max", route["spec_draft_n_max"])
            for name, value in options.items():
                flag = "--" + name
                if flag == "--context-shift":
                    _append_flag(argv, supported, flag, value == "true")
                else:
                    _append_flag(argv, supported, flag, value)

        native_args = execution.get("native_args", ())
        if (not isinstance(native_args, Sequence) or isinstance(native_args, (str, bytes))
                or any(type(arg) is not str for arg in native_args)):
            raise ManagedStockSmokeError("managed_stock_smoke_native_args_invalid")
        for arg in native_args:
            if arg.startswith("--") and arg not in supported:
                raise ManagedStockSmokeError("managed_stock_smoke_runner_option_unavailable")
            argv.append(arg)
        _append_flag(argv, supported, "--host", "127.0.0.1")
        _append_flag(argv, supported, "--port", port)
        _append_flag(argv, supported, "--alias", model_id)
        return SmokeInvocation(tuple(argv), f"http://127.0.0.1:{port}", model_path, model_id, environment)


def create_selected_stock_pack_smoke(
    runtime_executable: str | Path,
    *,
    option_probe: Callable[[Path], frozenset[str]] = _probe_llama_server_options,
    popen_factory: Callable[..., Any] = popen_managed,
    health_probe: Callable[[str, float], bool] = _http_ok,
    identity_probe: Callable[[str, float], set[str] | None] = _http_model_ids,
) -> "NativeStockPackSmoke":
    """Return callback ready for `install_managed_stock_pack(smoke=...)`."""
    return NativeStockPackSmoke(
        runtime_executable,
        SelectedStockLlamaServerCommandFactory(option_probe),
        popen_factory=popen_factory,
        health_probe=health_probe,
        identity_probe=identity_probe,
    )


class NativeStockPackSmoke:
    """Callable adapter suitable for `install_managed_stock_pack(smoke=...)`.

    Runtime-specific command construction stays injected until a pinned runtime
    exposes a shared, qualified launch contract. The runner itself never shells
    out, never downloads files, and never claims production qualification.
    """

    def __init__(
        self,
        runtime_executable: str | Path,
        command_factory: CommandFactory,
        *,
        popen_factory: Callable[..., Any] = popen_managed,
        health_probe: Callable[[str, float], bool] = _http_ok,
        identity_probe: Callable[[str, float], set[str] | None] = _http_model_ids,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.runtime_executable = Path(runtime_executable)
        self.command_factory = command_factory
        self.authority_current: Callable[[], bool] | None = None
        self.popen_factory = popen_factory
        self.health_probe = health_probe
        self.identity_probe = identity_probe
        self.monotonic = monotonic
        self.sleep = sleep

    def __call__(self, stage: Any, timeout_seconds: int) -> Mapping[str, Any]:
        if self.authority_current is not None and self.authority_current() is not True:
            raise ManagedStockSmokeError("managed_stock_smoke_authority_lost")
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 60:
            raise ManagedStockSmokeError("managed_stock_smoke_timeout_invalid")
        started = self.monotonic()
        profile, paths, closure_digest, model_id = _verify_stage(stage)
        runtime = profile.get("runtime")
        expected_executable_sha = runtime.get("executable_sha256") if isinstance(runtime, Mapping) else None
        if type(expected_executable_sha) is not str or len(expected_executable_sha) != 64:
            raise ManagedStockSmokeError("managed_stock_smoke_executable_pin_missing")
        _, executable_digest = _sha256_file(self.runtime_executable)
        if executable_digest != expected_executable_sha:
            raise ManagedStockSmokeError("managed_stock_smoke_executable_digest_mismatch")
        staged_executable = paths.get(f"runtime:{self.runtime_executable.name}")
        if (type(staged_executable) is not str
                or Path(staged_executable).resolve() != self.runtime_executable.resolve()):
            raise ManagedStockSmokeError("managed_stock_smoke_executable_not_staged")
        model_key = next(key for key in paths if key.startswith("model:"))
        model_path = Path(paths[model_key])
        port = _free_local_port()
        invocation = self.command_factory(profile, paths, self.runtime_executable.resolve(), port, model_id)
        if not isinstance(invocation, SmokeInvocation):
            raise ManagedStockSmokeError("managed_stock_smoke_invocation_invalid")
        if (not invocation.argv or any(type(part) is not str or "\x00" in part for part in invocation.argv)):
            raise ManagedStockSmokeError("managed_stock_smoke_invocation_invalid")
        if (Path(invocation.argv[0]).resolve() != self.runtime_executable.resolve()
                or str(model_path) not in invocation.argv or invocation.model_path != str(model_path)
                or invocation.model_alias != model_id or invocation.model_alias not in invocation.argv
                or invocation.base_url.rstrip("/") != f"http://127.0.0.1:{port}"):
            raise ManagedStockSmokeError("managed_stock_smoke_invocation_invalid")

        process_env = {}
        if invocation.environment:
            expected = profile.get("execution", {}).get("process_local_env")
            if (profile.get("profile_id") not in {"gemma-notebook-arc-ov-4096", "gemma-notebook-arc-ov-16384",
                                                   "nomic-cuda-batch64-t2"}
                    or not isinstance(expected, dict) or dict(invocation.environment) != expected
                    or (profile.get("profile_id") == "nomic-cuda-batch64-t2" and expected != {"KMP_BLOCKTIME": "0"})):
                raise ManagedStockSmokeError("managed_stock_smoke_environment_invalid")
            child_env = os.environ.copy()
            child_env.pop("GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY", None)
            child_env.pop("GGML_OPENVINO_ENABLE_FALLBACK", None)
            child_env.update(expected)
            process_env["env"] = child_env

        process: Any | None = None
        process_started = False
        health_checked = False
        identity_checked = False
        process_terminated = False
        deadline = started + timeout_seconds
        try:
            if self.authority_current is not None and self.authority_current() is not True:
                raise ManagedStockSmokeError("managed_stock_smoke_authority_lost")
            process = self.popen_factory(
                list(invocation.argv),
                cwd=str(self.runtime_executable.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                close_fds=True,
                **process_env,
            )
            process_started = True
            health_url = invocation.base_url.rstrip("/") + "/health"
            model_url = invocation.base_url.rstrip("/") + "/v1/models"
            while self.monotonic() < deadline:
                if self.authority_current is not None and self.authority_current() is not True:
                    raise ManagedStockSmokeError("managed_stock_smoke_authority_lost")
                if process.poll() is not None:
                    raise ManagedStockSmokeError("managed_stock_smoke_process_exited")
                remaining = max(0.01, deadline - self.monotonic())
                if self.health_probe(health_url, min(0.25, remaining)):
                    health_checked = True
                    ids = self.identity_probe(model_url, min(0.5, max(0.01, deadline - self.monotonic())))
                    identity_checked = ids is not None and invocation.model_alias in ids
                    if not identity_checked:
                        raise ManagedStockSmokeError("managed_stock_smoke_model_identity_mismatch")
                    break
                self.sleep(min(0.05, max(0.0, deadline - self.monotonic())))
            if not health_checked:
                raise ManagedStockSmokeError("managed_stock_smoke_health_timeout")
        finally:
            if process is not None:
                try:
                    job = getattr(process, "_local_ai_job_handle", None)
                    group = getattr(process, "_local_ai_process_group", None)
                    if job:
                        from .paired_preprocessing_exclusive import _stop_job
                        process_terminated = _stop_job(process) is True
                    elif group is not None:
                        process_terminated = terminate_tree(
                            process.pid, process_handle=process, process_group=group,
                        ) is True
                    else:
                        # Injected test adapters may expose only the process API.
                        if process.poll() is None:
                            process.terminate()
                        try:
                            process.wait(timeout=2)
                        except (subprocess.TimeoutExpired, TimeoutError):
                            process.kill()
                            process.wait(timeout=2)
                        process_terminated = process.poll() is not None
                except Exception as exc:
                    raise ManagedStockSmokeError("managed_stock_smoke_process_cleanup_failed") from exc
        if not process_started or not process_terminated or not health_checked or not identity_checked:
            raise ManagedStockSmokeError("managed_stock_smoke_incomplete")
        return NativeSmokeReceipt(
            schema="hub-managed-stock-native-smoke/1",
            status="passed",
            profile_id=stage.profile_id,
            model_id=model_id,
            manifest_sha256=stage.manifest_sha256,
            closure_sha256=closure_digest,
            runtime_executable_sha256=executable_digest,
            health_checked=health_checked,
            model_identity_checked=identity_checked,
            process_started=process_started,
            process_terminated=process_terminated,
            elapsed_ms=max(0, int((self.monotonic() - started) * 1000)),
            physical_qualification=False,
        ).as_dict()
