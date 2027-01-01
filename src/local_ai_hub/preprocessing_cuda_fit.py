"""Native no-allocation sizing for one owned CUDA preprocessing sidecar."""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .preprocessing_speculative_presets import allows_target_only_sizing
from .process_utils import run_hidden

MIB = 1024**2
GPU_RESERVE = 1024**3  # Same headroom as the existing full-fit preprocessing admission.


@dataclass(frozen=True)
class CUDAFitPlacement:
    context_tokens: int
    gpu_layers: int
    gpu_required_bytes: int
    host_required_bytes: int


def parse_fitted_layers(stdout: str, *, expected_context: int) -> int | None:
    # Upstream llama-fit-params emits CLI arguments. Accept the measured
    # single-device dense placement only, never arbitrary executable flags.
    match = re.fullmatch(r"\s*-c (\d{1,8}) -ngl (\d{1,3})\s*", stdout)
    if match is None or int(match[1]) != expected_context:
        return None
    layers = int(match[2])
    return layers if 1 <= layers <= 999 else None


def parse_fit_memory(stdout: str) -> tuple[int, int] | None:
    """Native --fit-print emits device + model/context/compute MiB, truncated per component."""
    rows = {}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*(CUDA0|Host)\s+(\d{1,7})\s+(\d{1,7})\s+(\d{1,7})\s*", line)
        if match is None or match[1] in rows:
            return None
        rows[match[1]] = tuple(int(match[index]) for index in (2, 3, 4))
    if set(rows) != {"CUDA0", "Host"} or rows["CUDA0"][0] <= 0:
        return None
    # Each integer MiB column rounded down in the native tool; sum their
    # upper bounds, then add the existing GPU and CPU admission reserves.
    return (sum(rows["CUDA0"]) + 3) * MIB, (sum(rows["Host"]) + 3) * MIB


def _linked(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def plan_shared_cuda_placement(managed: Any, model: str, *, fit_budget_bytes: int,
                               device_available_bytes: int) -> CUDAFitPlacement | None:
    """Use the verified installed runner's own planner; no load, unload or inference."""
    if (type(fit_budget_bytes) is not int or type(device_available_bytes) is not int
            or not GPU_RESERVE < fit_budget_bytes <= device_available_bytes):
        return None
    try:
        from .llama_cpp_runtime import CUDA_WINDOWS_X64
        if not managed.cuda_selected or not managed._preprocessing_cuda:
            return None
        entry = managed.llama_config["models"][model]
        # Tensor overrides and expert placement are separate native contracts;
        # don't approximate these with a dense layer count.
        if (entry.get("n_cpu_moe") or entry.get("moe_cache_fit") or entry.get("moe_cache_mib")
                or not allows_target_only_sizing(entry)):
            return None
        context = entry["context_length"]
        if type(context) is not int or context < 4096:
            return None
        model_path = managed.model_dir / entry["model_filename"]
        digest = entry.get("model_sha256")
        if (not model_path.is_file() or _linked(model_path) or model_path.resolve().parent != managed.model_dir.resolve()
                or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
            return None
        binary = managed._find_server(managed.runtime_dir)
        marker = managed.runtime_dir / ".runtime-sha256"
        if (binary is None or _linked(binary) or _linked(marker)
                or marker.read_text(encoding="utf-8").strip() != ":".join(asset[1] for asset in CUDA_WINDOWS_X64)):
            return None
        planner = binary.with_name("llama-fit-params.exe")
        if (_linked(planner) or not planner.is_file()
                or not planner.resolve().is_relative_to(managed.runtime_dir.resolve())):
            return None
        if not managed._verify_model_asset_once(model_path, digest):
            return None

        available_mib = (fit_budget_bytes - GPU_RESERVE) // MIB
        margin_mib = max(1024, (device_available_bytes + MIB - 1) // MIB - available_mib)
        common = [str(planner), "-m", str(model_path), "--device", "CUDA0", "-c", str(context),
            "--parallel", "1", "--fit-ctx", str(context), "--fit-target", str(margin_mib)]
        for key, option, default in (("cache_type_k", "-ctk", "q4_0"), ("cache_type_v", "-ctv", "q4_0"),
                                      ("flash_attention", "-fa", None), ("batch_size", "-b", None),
                                      ("ubatch_size", "-ub", None), ("threads", "--threads", None),
                                      ("threads_batch", "--threads-batch", None)):
            value = entry.get(key, managed.llama_config.get(key, default))
            if value is not None:
                common.extend([option, str(value)])
        deadline = time.monotonic() + float(managed.llama_config.get("startup_timeout_seconds", 180))

        def run(args: list[str]) -> subprocess.CompletedProcess[str]:
            return run_hidden(common + args, cwd=planner.parent, capture_output=True, encoding="utf-8", errors="replace",
                timeout=max(0.1, deadline-time.monotonic()), max_output_bytes=256*1024)

        prompt_cache = managed.config.get("background_gpu", {}).get("prompt_cache_mib", 512)
        if type(prompt_cache) is not int or not 0 <= prompt_cache <= 8192:
            return None
        for attempt in range(2):
            selected = run(["-ngl", "auto", "--fit", "on"])
            layers = parse_fitted_layers(selected.stdout, expected_context=context) if selected.returncode == 0 else None
            if layers is None or time.monotonic() >= deadline:
                return None
            measured = run(["-ngl", str(layers), "--fit", "off", "--fit-print", "on"])
            memory = parse_fit_memory(measured.stdout) if measured.returncode == 0 else None
            if memory is None:
                return None
            gpu, host = memory
            required = gpu + GPU_RESERVE
            if required <= fit_budget_bytes:
                return CUDAFitPlacement(context, layers, required, host + (prompt_cache + 256)*MIB)
            if attempt or time.monotonic() >= deadline:
                return None
            # CUDA's native fit target and NVML free-memory accounting can
            # differ (especially WDDM). Tighten the target once using the
            # *measured* overrun plus MiB column rounding, never guess fit.
            margin_mib += (required - fit_budget_bytes + MIB - 1) // MIB + 3
            if margin_mib >= (device_available_bytes + MIB - 1) // MIB:
                return None
            common[common.index("--fit-target")+1] = str(margin_mib)
        return None
    except (AttributeError, OSError, TypeError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
        return None
