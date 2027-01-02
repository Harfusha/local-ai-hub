"""Validate pinned llmfit CLI recommendations as advisory estimates only."""
from __future__ import annotations

import json
import math
import re
import subprocess
import threading
from typing import Any, Mapping


LLMFIT_CLI_VERSION = "1.1.28"
RECOMMEND_ARGS = ("recommend", "--json", "--codes")
_BACKENDS = {"CUDA", "Metal", "ROCm", "Vulkan", "SYCL", "CPU (ARM)", "CPU (x86)", "NPU (Ascend)"}
_FIT_LEVELS = {"perfect", "good", "marginal", "too_tight"}
_RUN_MODES = {"gpu", "tensor_parallel", "moe_offload", "cpu_offload", "cpu_only"}
_RUNTIMES = {"llamacpp", "mlx", "vllm", "bitnetcpp", "unsupported"}
_FORMATS = {"gguf", "awq", "gptq", "autoround", "mlx", "safetensors", "onnx"}
_CONFIDENCE = {"measured_local", "measured_community", "calibrated", "estimated", "unsupported"}
_CATEGORIES = {"General", "Coding", "Reasoning", "Chat", "Multimodal", "Embedding"}
_CAPABILITY_IDS = {"vision", "tool_use", "audio", "tts"}
_ESTIMATE_METHODS = {"gpu_bandwidth_roofline", "gpu_ddr_offload_roofline", "backend_constant",
                     "cpu_constant", "unsupported"}


class LlmfitAdapterError(ValueError):
    """The executable version or JSON document does not match the pinned contract."""


def _object(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise LlmfitAdapterError(f"{path}: expected object")
    return value


def _str(value: Any, path: str, *, nullable: bool = False) -> str | None:
    if nullable and value is None:
        return None
    if not isinstance(value, str):
        raise LlmfitAdapterError(f"{path}: expected string")
    return value


def _bool(value: Any, path: str) -> bool:
    if type(value) is not bool:
        raise LlmfitAdapterError(f"{path}: expected boolean")
    return value


def _number(value: Any, path: str, *, nullable: bool = False) -> int | float | None:
    if nullable and value is None:
        return None
    if (type(value) not in (int, float) or value < 0
            or (type(value) is float and not math.isfinite(value))):
        raise LlmfitAdapterError(f"{path}: expected finite non-negative number")
    return value


def _integer(value: Any, path: str, *, nullable: bool = False) -> int | None:
    if nullable and value is None:
        return None
    if type(value) is not int or value < 0:
        raise LlmfitAdapterError(f"{path}: expected non-negative integer")
    return value


def _strings(value: Any, path: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise LlmfitAdapterError(f"{path}: expected string array")
    return value


def _validate_system(value: Any) -> None:
    system = _object(value, "system")
    for key in ("total_ram_gb", "available_ram_gb", "gpu_vram_gb", "gpu_available_gb"):
        _number(system.get(key), f"system.{key}", nullable=key.startswith("gpu_"))
    _integer(system.get("cpu_cores"), "system.cpu_cores")
    _integer(system.get("gpu_count"), "system.gpu_count")
    _str(system.get("cpu_name"), "system.cpu_name")
    _str(system.get("gpu_name"), "system.gpu_name", nullable=True)
    _bool(system.get("has_gpu"), "system.has_gpu")
    _bool(system.get("unified_memory"), "system.unified_memory")
    if system.get("backend") not in _BACKENDS:
        raise LlmfitAdapterError("system.backend: unsupported documented label")
    gpus = system.get("gpus")
    if not isinstance(gpus, list):
        raise LlmfitAdapterError("system.gpus: expected array")
    for index, value in enumerate(gpus):
        path = f"system.gpus[{index}]"
        gpu = _object(value, path)
        _str(gpu.get("name"), f"{path}.name")
        _number(gpu.get("vram_gb"), f"{path}.vram_gb", nullable=True)
        if gpu.get("backend") not in _BACKENDS:
            raise LlmfitAdapterError(f"{path}.backend: unsupported documented label")
        _integer(gpu.get("count"), f"{path}.count")
        _bool(gpu.get("unified_memory"), f"{path}.unified_memory")
        _number(gpu.get("free_vram_gb"), f"{path}.free_vram_gb", nullable=True)
        _number(gpu.get("memory_bandwidth_gbps"), f"{path}.memory_bandwidth_gbps", nullable=True)
        links = gpu.get("pcie_links")
        if not isinstance(links, list):
            raise LlmfitAdapterError(f"{path}.pcie_links: expected array")
        for link_index, link_value in enumerate(links):
            link = _object(link_value, f"{path}.pcie_links[{link_index}]")
            for key in ("index", "generation", "width", "max_generation", "max_width"):
                _integer(link.get(key), f"{path}.pcie_links[{link_index}].{key}", nullable=True)


def _validate_model(value: Any, index: int) -> dict[str, Any]:
    path = f"models[{index}]"
    model = _object(value, path)
    for key in ("name", "provider", "parameter_count", "use_case", "category", "fit_level",
                "fit_label", "run_mode", "run_mode_label", "runtime", "runtime_label",
                "quantization", "format", "estimate_confidence", "estimate_confidence_label"):
        _str(model.get(key), f"{path}.{key}")
    for key in ("release_date", "best_quant", "license", "ollama_name", "verify_command"):
        _str(model.get(key), f"{path}.{key}", nullable=True)
    for key in ("params_b", "score", "estimated_tps", "memory_required_gb", "memory_available_gb",
                "total_memory_gb", "utilization_pct", "disk_size_gb"):
        _number(model.get(key), f"{path}.{key}")
    if model["score"] > 100:
        raise LlmfitAdapterError(f"{path}.score: expected value in 0..100")
    for key in ("context_length", "usable_context", "effective_context_length"):
        _integer(model.get(key), f"{path}.{key}")
    for key in ("moe_offloaded_gb", "prefill_tps", "ttft_ms"):
        _number(model.get(key), f"{path}.{key}", nullable=True)
    for key in ("is_moe", "installed", "runnable"):
        _bool(model.get(key), f"{path}.{key}")
    if model["fit_level"] not in _FIT_LEVELS or model["run_mode"] not in _RUN_MODES:
        raise LlmfitAdapterError(f"{path}: invalid machine-coded fit_level or run_mode")
    if model["category"] not in _CATEGORIES:
        raise LlmfitAdapterError(f"{path}.category: invalid documented category")
    if model["runtime"] not in _RUNTIMES or model["format"] not in _FORMATS:
        raise LlmfitAdapterError(f"{path}: invalid documented runtime or format")
    if model["estimate_confidence"] not in _CONFIDENCE:
        raise LlmfitAdapterError(f"{path}.estimate_confidence: invalid code")
    score = _object(model.get("score_components"), f"{path}.score_components")
    for key in ("quality", "speed", "fit", "context"):
        if _number(score.get(key), f"{path}.score_components.{key}") > 100:
            raise LlmfitAdapterError(f"{path}.score_components.{key}: expected value in 0..100")
    for key in ("notes", "capabilities", "capability_ids"):
        values = _strings(model.get(key), f"{path}.{key}")
        if key == "capability_ids" and any(item not in _CAPABILITY_IDS for item in values):
            raise LlmfitAdapterError(f"{path}.capability_ids: invalid documented code")
    tp_values = model.get("supports_tp")
    if not isinstance(tp_values, list):
        raise LlmfitAdapterError(f"{path}.supports_tp: expected array")
    for tp in tp_values:
        if type(tp) is not int or not 1 <= tp <= 8:
            raise LlmfitAdapterError(f"{path}.supports_tp: expected integer in 1..8")
    sources = model.get("gguf_sources")
    if not isinstance(sources, list):
        raise LlmfitAdapterError(f"{path}.gguf_sources: expected array")
    for source_index, source_value in enumerate(sources):
        source = _object(source_value, f"{path}.gguf_sources[{source_index}]")
        _str(source.get("repo"), f"{path}.gguf_sources[{source_index}].repo")
        _str(source.get("provider"), f"{path}.gguf_sources[{source_index}].provider")
    _integer(model.get("tp_size"), f"{path}.tp_size", nullable=True)
    for key in ("measured_tps", "layout_refusal"):
        nested = model.get(key)
        if nested is not None:
            _object(nested, f"{path}.{key}")
    if model["measured_tps"] is not None:
        measured = model["measured_tps"]
        _number(measured.get("tok_s"), f"{path}.measured_tps.tok_s")
        _integer(measured.get("sample_count"), f"{path}.measured_tps.sample_count")
        _str(measured.get("hardware_label"), f"{path}.measured_tps.hardware_label")
        if _str(measured.get("source"), f"{path}.measured_tps.source") not in {
            "local_bench", "community_llmfit", "community"
        }:
            raise LlmfitAdapterError(f"{path}.measured_tps.source: invalid documented source")
        if "match_grade" in measured:
            if _str(measured["match_grade"], f"{path}.measured_tps.match_grade") not in {"exact_pcie", "legacy"}:
                raise LlmfitAdapterError(f"{path}.measured_tps.match_grade: invalid documented grade")
    if model["layout_refusal"] is not None:
        refusal = model["layout_refusal"]
        if _str(refusal.get("reason"), f"{path}.layout_refusal.reason") not in {
            "attention_heads_not_divisible", "kv_heads_not_divisible"
        }:
            raise LlmfitAdapterError(f"{path}.layout_refusal.reason: invalid documented reason")
        if _str(refusal.get("requires"), f"{path}.layout_refusal.requires") != "pipeline_parallel":
            raise LlmfitAdapterError(f"{path}.layout_refusal.requires: invalid documented requirement")
        _str(refusal.get("message"), f"{path}.layout_refusal.message")
        _integer(refusal.get("tp_size"), f"{path}.layout_refusal.tp_size")
    basis = _object(model.get("estimate_basis"), f"{path}.estimate_basis")
    method = _str(basis.get("method"), f"{path}.estimate_basis.method")
    if method not in _ESTIMATE_METHODS:
        raise LlmfitAdapterError(f"{path}.estimate_basis.method: invalid documented method")
    _number(basis.get("gpu_bandwidth_gbps"), f"{path}.estimate_basis.gpu_bandwidth_gbps", nullable=True)
    _number(basis.get("ddr_bandwidth_gbps"), f"{path}.estimate_basis.ddr_bandwidth_gbps", nullable=True)
    _number(basis.get("efficiency"), f"{path}.estimate_basis.efficiency")
    _integer(basis.get("assumed_context"), f"{path}.estimate_basis.assumed_context")
    _number(basis.get("local_calibration"), f"{path}.estimate_basis.local_calibration", nullable=True)
    return {
        "name": model["name"],
        "provider": model["provider"],
        "parameter_count": model["parameter_count"],
        "context_length": model["context_length"],
        "usable_context": model["usable_context"],
        "effective_context_length": model["effective_context_length"],
        "quantization": model["quantization"],
        "best_quant": model["best_quant"],
        "format": model["format"],
        "estimated_memory_gb": model["memory_required_gb"],
        "scored_memory_pool_gb": model["memory_available_gb"],
        "disk_size_gb": model["disk_size_gb"],
        "estimated_tps": model["estimated_tps"],
        "estimate_confidence": model["estimate_confidence"],
        "estimated_fit_level": model["fit_level"],
        "estimated_run_mode": model["run_mode"],
        "estimated_runtime": model["runtime"],
        "runnable_advisory": model["runnable"],
    }


def parse_recommendations(stdout: str, version_output: str) -> dict[str, Any]:
    """Parse v1.1.28 `recommend --json --codes`; never grants route authority."""
    if not isinstance(version_output, str) or not re.fullmatch(
        r"\s*llmfit\s+v?1\.1\.28\s*", version_output, flags=re.IGNORECASE
    ):
        raise LlmfitAdapterError(f"unsupported llmfit CLI version; expected {LLMFIT_CLI_VERSION}")
    try:
        document = json.loads(stdout, parse_constant=lambda value: (_ for _ in ()).throw(
            LlmfitAdapterError(f"invalid JSON numeric constant: {value}")))
    except (TypeError, json.JSONDecodeError) as exc:
        raise LlmfitAdapterError("recommend output is not one JSON document") from exc
    envelope = _object(document, "document")
    _validate_system(envelope.get("system"))
    rows = envelope.get("models")
    if not isinstance(rows, list):
        raise LlmfitAdapterError("models: expected array")
    return {
        "source": "llmfit",
        "cli_version": LLMFIT_CLI_VERSION,
        "advisory_only": True,
        "models": [_validate_model(model, index) for index, model in enumerate(rows)],
    }


_PLAN_ARGS = ("plan", "--json", "--codes")
_CONCURRENCY_ARGS = ("concurrency", "--json", "--codes")
_CONCURRENCY_INSTANCES_ARGS = ("concurrency", "--instances", "--json")
_STORAGE_ARGS = ("storage", "--json", "--codes")
_POOL_KINDS = {"gpu_cards", "unified_memory", "system_ram"}
_POOL_BASES = {"free", "capacity"}
_STORAGE_SELECTIONS = {"score", "largest"}


def _document(stdout: str, version_output: str, command: str) -> Mapping[str, Any]:
    if not isinstance(version_output, str) or not re.fullmatch(
        r"\s*llmfit\s+v?1\.1\.28\s*", version_output, flags=re.IGNORECASE
    ):
        raise LlmfitAdapterError(f"unsupported llmfit CLI version; expected {LLMFIT_CLI_VERSION}")
    try:
        value = json.loads(stdout, parse_constant=lambda item: (_ for _ in ()).throw(
            LlmfitAdapterError(f"invalid JSON numeric constant: {item}")))
    except (TypeError, json.JSONDecodeError) as exc:
        raise LlmfitAdapterError(f"{command} output is not one JSON document") from exc
    return _object(value, "document")


def _code(value: Any, allowed: set[str], path: str, *, nullable: bool = False) -> str | None:
    if nullable and value is None:
        return None
    if not isinstance(value, str) or value not in allowed:
        raise LlmfitAdapterError(f"{path}: unsupported machine code")
    return value


def _common(command: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {"source": "llmfit", "cli_version": LLMFIT_CLI_VERSION,
            "command": command, "advisory_only": True, **payload}


def parse_plan(stdout: str, version_output: str) -> dict[str, Any]:
    """Parse plan estimates; hardware requirements remain advisory sizing only."""
    doc = _document(stdout, version_output, "plan")
    current = _object(doc.get("current"), "current")
    fit = _code(current.get("fit_level"), _FIT_LEVELS, "current.fit_level")
    mode = _code(current.get("run_mode"), _RUN_MODES, "current.run_mode")
    paths = doc.get("run_paths")
    deltas = doc.get("upgrade_deltas")
    if not isinstance(paths, list) or not isinstance(deltas, list):
        raise LlmfitAdapterError("plan.run_paths and plan.upgrade_deltas: expected arrays")
    checked_paths = []
    for i, item in enumerate(paths):
        row = _object(item, f"run_paths[{i}]")
        _code(row.get("fit_level"), _FIT_LEVELS, f"run_paths[{i}].fit_level", nullable=True)
        checked_paths.append({key: row[key] for key in ("path", "fit_level", "fit_label") if key in row})
    checked_deltas = []
    for i, item in enumerate(deltas):
        row = _object(item, f"upgrade_deltas[{i}]")
        _code(row.get("target_fit"), _FIT_LEVELS, f"upgrade_deltas[{i}].target_fit", nullable=True)
        checked_deltas.append({key: row[key] for key in ("target", "target_fit", "target_fit_label") if key in row})
    request = _object(doc.get("request"), "request")
    for key in ("context", "target_tps"):
        if key in request:
            _number(request[key], f"request.{key}")
    if "quantization" in request:
        _str(request["quantization"], "request.quantization")
    return _common("plan", {"request": dict(request),
        "current": {"fit_level": fit, "run_mode": mode},
        "run_paths": checked_paths, "upgrade_deltas": checked_deltas,
        "estimates": {"disk_size_gb": doc["disk_size_gb"]} if "disk_size_gb" in doc else {}})


def parse_concurrency(stdout: str, version_output: str, *, instances: bool = False) -> dict[str, Any]:
    """Parse memory ceilings, never throughput. Instance pools remain separate."""
    doc = _document(stdout, version_output, "concurrency")
    model = _str(doc.get("model"), "model")
    if instances:
        if doc.get("mode") != "instances":
            raise LlmfitAdapterError("mode: expected instances")
        value = _object(doc.get("instances"), "instances")
        for key in ("requested_context", "effective_context", "native_context"):
            _integer(value.get(key), f"instances.{key}")
        _bool(value.get("clamped"), "instances.clamped")
        _str(value.get("kv_quant"), "instances.kv_quant")
        if value.get("pool_kind") not in _POOL_KINDS or value.get("pool_basis") not in _POOL_BASES:
            raise LlmfitAdapterError("instances: invalid pool kind or basis")
        pools = value.get("pools_gb")
        rows = value.get("rows")
        if not isinstance(pools, list) or not isinstance(rows, list):
            raise LlmfitAdapterError("instances.pools_gb and rows: expected arrays")
        for i, pool in enumerate(pools):
            _number(pool, f"instances.pools_gb[{i}]")
        _bool(value.get("pooled_fallback"), "instances.pooled_fallback")
        checked_rows = []
        for i, item in enumerate(rows):
            row = _object(item, f"instances.rows[{i}]")
            _str(row.get("quant"), f"instances.rows[{i}].quant")
            _number(row.get("per_instance_gb"), f"instances.rows[{i}].per_instance_gb")
            _integer(row.get("instances"), f"instances.rows[{i}].instances")
            _bool(row.get("pooled"), f"instances.rows[{i}].pooled")
            _number(row.get("left_over_gb"), f"instances.rows[{i}].left_over_gb")
            per_pool = row.get("per_pool")
            if not isinstance(per_pool, list):
                raise LlmfitAdapterError(f"instances.rows[{i}].per_pool: expected array")
            for j, count in enumerate(per_pool):
                _integer(count, f"instances.rows[{i}].per_pool[{j}]")
            if not row["pooled"] and per_pool and len(per_pool) != len(pools):
                raise LlmfitAdapterError(f"instances.rows[{i}].per_pool: must align with pools")
            checked_rows.append(dict(row))
        return _common("concurrency", {"model": model, "mode": "instances",
            "memory_ceiling_advisory": {**dict(value), "rows": checked_rows}})
    fit = _code(doc.get("fit_level"), _FIT_LEVELS, "fit_level")
    mode = _code(doc.get("run_mode"), _RUN_MODES, "run_mode")
    # Keep only memory/concurrency fields; the CLI's estimate is not throughput.
    estimate = {key: doc[key] for key in ("max_sessions", "max_concurrent", "sessions", "memory_required_gb",
                "memory_available_gb", "context", "kv_quant", "notes") if key in doc}
    for key, value in estimate.items():
        if key.endswith("_gb"):
            _number(value, key)
        elif key in {"max_sessions", "max_concurrent", "sessions", "context"}:
            _integer(value, key)
        elif key == "kv_quant":
            _str(value, key)
        elif key == "notes":
            _strings(value, key)
    return _common("concurrency", {"model": model, "estimated_fit_level": fit,
        "estimated_run_mode": mode, "memory_ceiling_advisory": estimate})


def parse_storage(stdout: str, version_output: str) -> dict[str, Any]:
    """Parse configured storage allowances, never free space or installed artifacts."""
    doc = _document(stdout, version_output, "storage")
    storage = _object(doc.get("storage"), "storage")
    if storage.get("selection") not in _STORAGE_SELECTIONS:
        raise LlmfitAdapterError("storage.selection: unsupported code")
    models = storage.get("models")
    if not isinstance(models, list):
        raise LlmfitAdapterError("storage.models: expected array")
    checked = []
    for i, item in enumerate(models):
        row = _object(item, f"storage.models[{i}]")
        for key in ("name", "best_quant"):
            _str(row.get(key), f"storage.models[{i}].{key}")
        _code(row.get("fit_level"), _FIT_LEVELS, f"storage.models[{i}].fit_level")
        _code(row.get("runtime"), _RUNTIMES, f"storage.models[{i}].runtime")
        for key in ("score", "disk_size_gb"):
            _number(row.get(key), f"storage.models[{i}].{key}")
        _integer(row.get("effective_context_length"), f"storage.models[{i}].effective_context_length")
        checked.append({key: row[key] for key in ("name", "best_quant", "fit_level", "fit_label",
            "runtime", "runtime_label", "score", "disk_size_gb", "effective_context_length") if key in row})
    for key in ("keep_requested", "selected_count", "eligible_count"):
        _integer(storage.get(key), f"storage.{key}")
    for key in ("os_reserve_gb", "library_gb", "download_scratch_gb", "need_gb", "target_capacity_gb", "headroom_percent"):
        if key in storage:
            _number(storage[key], f"storage.{key}")
    for key in ("minimum_ssd_gb", "suggested_ssd_gb"):
        _number(storage.get(key), f"storage.{key}", nullable=True)
    _bool(storage.get("perfect"), "storage.perfect")
    scratch = _object(storage.get("scratch_policy"), "storage.scratch_policy")
    if scratch.get("mode") not in {"auto", "fixed"}:
        raise LlmfitAdapterError("storage.scratch_policy.mode: unsupported value")
    if scratch["mode"] == "fixed":
        _number(scratch.get("size_gb"), "storage.scratch_policy.size_gb")
    _strings(storage.get("warnings"), "storage.warnings")
    payload = {key: storage[key] for key in (
        "selection", "keep_requested", "selected_count", "eligible_count", "os_reserve_gb",
        "library_gb", "download_scratch_gb", "need_gb", "target_capacity_gb", "headroom_percent",
        "minimum_ssd_gb", "suggested_ssd_gb", "perfect", "estimate_notice", "warnings", "scratch_policy") if key in storage}
    payload["models"] = checked
    return _common("storage", {"configured_allowance_advisory": payload})


_RUN_TIMEOUT_SECONDS = 8.0
_MAX_STDOUT_BYTES = 1_000_000


def _read_bounded(pipe: Any, limit: int, output: bytearray, overflow: list[bool]) -> None:
    while True:
        chunk = pipe.read(8192)
        if not chunk:
            return
        remaining = max(0, limit - len(output))
        if remaining:
            output.extend(chunk[:remaining])
        if len(chunk) > remaining:
            overflow[0] = True


def _run_local(argv: list[str], *, timeout_seconds: float, max_stdout_bytes: int) -> str:
    """Run one local CLI invocation without a shell and cap retained stdout."""
    try:
        process = subprocess.Popen(argv, shell=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, ValueError) as exc:
        raise LlmfitAdapterError("llmfit executable could not be started") from exc
    if process.stdout is None:
        process.kill()
        raise LlmfitAdapterError("llmfit stdout pipe unavailable")
    captured = bytearray()
    overflow = [False]
    reader = threading.Thread(target=_read_bounded,
        args=(process.stdout, max_stdout_bytes, captured, overflow), daemon=True)
    reader.start()
    try:
        return_code = process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        process.kill()
        process.wait()
        reader.join(timeout=1.0)
        raise LlmfitAdapterError("llmfit command timed out") from exc
    reader.join(timeout=1.0)
    if reader.is_alive():
        process.kill()
        raise LlmfitAdapterError("llmfit stdout did not close")
    if overflow[0]:
        raise LlmfitAdapterError("llmfit stdout exceeded the configured limit")
    if return_code != 0:
        raise LlmfitAdapterError("llmfit command failed")
    try:
        return captured.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LlmfitAdapterError("llmfit stdout was not UTF-8") from exc


def _model_arg(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 256 or value.startswith("-") or any(
        ord(char) < 32 or ord(char) == 127 for char in value
    ):
        raise LlmfitAdapterError("model must be a non-empty plain model identifier")
    return value


def run_llmfit(command: str, *, model: str | None = None, context: int | None = None,
               quantization: str | None = None, target_tps: float | None = None,
               runtime: str | None = None, format: str | None = None,
               instances: bool = False, keep: int = 3, selection: str = "score",
               executable: str = "llmfit", timeout_seconds: float = _RUN_TIMEOUT_SECONDS,
               max_stdout_bytes: int = _MAX_STDOUT_BYTES) -> dict[str, Any]:
    """Run only safe local sizing commands and return their advisory parse.

    No arbitrary CLI arguments or executable overrides are accepted. Failures
    raise :class:`LlmfitAdapterError`, so callers cannot mistake them for a fit.
    """
    if executable != "llmfit":
        raise LlmfitAdapterError("only the llmfit executable name is allowed")
    if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 30:
        raise LlmfitAdapterError("timeout_seconds must be in (0, 30]")
    if type(max_stdout_bytes) is not int or not 256 <= max_stdout_bytes <= 4_000_000:
        raise LlmfitAdapterError("max_stdout_bytes must be in 256..4000000")
    if type(instances) is not bool:
        raise LlmfitAdapterError("instances must be a boolean")
    if command == "recommend":
        if any(value is not None for value in (target_tps,)) or instances:
            raise LlmfitAdapterError("recommend accepts only an exact model, context, quantization, runtime, and format")
        model = _model_arg(model)
        if "," in model:
            raise LlmfitAdapterError("recommend accepts exactly one model identifier")
        if runtime not in _RUNTIMES - {"unsupported"} or format not in _FORMATS:
            raise LlmfitAdapterError("recommend requires exact supported runtime and format metadata")
        if context is not None and (type(context) is not int or not 1 <= context <= 10_000_000):
            raise LlmfitAdapterError("context must be an integer in 1..10000000")
        if quantization is not None:
            quantization = _model_arg(quantization)
        argv = [executable, "recommend", "--json", "--codes", "--models", model]
        if context is not None:
            argv.extend(("--max-context", str(context)))
        parser = parse_recommendations
    elif command == "plan":
        if model is None or runtime is not None or format is not None:
            raise LlmfitAdapterError("plan requires a model")
        argv = [executable, "plan", _model_arg(model)]
        if context is not None:
            if type(context) is not int or not 1 <= context <= 10_000_000:
                raise LlmfitAdapterError("context must be an integer in 1..10000000")
            argv.extend(("--context", str(context)))
        if quantization is not None:
            quantization = _model_arg(quantization)
            argv.extend(("--quant", quantization))
        if target_tps is not None:
            if type(target_tps) not in (int, float) or not math.isfinite(target_tps) or target_tps <= 0:
                raise LlmfitAdapterError("target_tps must be finite and positive")
            argv.extend(("--target-tps", str(target_tps)))
        argv.extend(("--json", "--codes"))
        parser = parse_plan
    elif command == "concurrency":
        if model is None or any(value is not None for value in (context, quantization, target_tps, runtime, format)):
            raise LlmfitAdapterError("concurrency requires only a model and optional instances mode")
        argv = [executable, "concurrency", _model_arg(model)]
        if instances:
            argv.extend(("--instances", "--json"))
        else:
            argv.extend(("--json", "--codes"))
        parser = lambda output, version: parse_concurrency(output, version, instances=instances)
    elif command == "storage":
        if (model is not None or context is not None or quantization is not None or target_tps is not None
                or runtime is not None or format is not None or instances):
            raise LlmfitAdapterError("storage accepts only keep and selection options")
        if type(keep) is not int or not 1 <= keep <= 100:
            raise LlmfitAdapterError("keep must be an integer in 1..100")
        if not isinstance(selection, str) or selection not in _STORAGE_SELECTIONS:
            raise LlmfitAdapterError("selection must be score or largest")
        argv = [executable, "storage", "--keep", str(keep), "--selection", selection, "--json", "--codes"]
        parser = parse_storage
    else:
        raise LlmfitAdapterError("only recommend, plan, concurrency, and storage commands are allowed")
    version_output = _run_local([executable, "--version"], timeout_seconds=timeout_seconds,
                                max_stdout_bytes=4096)
    # The version helper returns exactly one bounded version line.
    if not re.fullmatch(r"\s*llmfit\s+v?1\.1\.28\s*", version_output, flags=re.IGNORECASE):
        raise LlmfitAdapterError(f"unsupported llmfit CLI version; expected {LLMFIT_CLI_VERSION}")
    stdout = _run_local(argv, timeout_seconds=timeout_seconds, max_stdout_bytes=max_stdout_bytes)
    result = parser(stdout, version_output)
    if command == "recommend":
        rows = result.get("models")
        if not isinstance(rows, list) or len(rows) != 1:
            raise LlmfitAdapterError("recommend must return exactly the selected model")
        row = rows[0]
        if row.get("name") != model:
            raise LlmfitAdapterError("recommend model identity mismatch")
        if row.get("estimated_runtime") != runtime or row.get("format") != format:
            raise LlmfitAdapterError("recommend runtime or format mismatch")
        if quantization is not None and row.get("quantization") != quantization:
            raise LlmfitAdapterError("recommend quantization mismatch")
        if context is not None and row.get("effective_context_length") != context:
            raise LlmfitAdapterError("recommend context mismatch")
        result["request"] = {
            "model": model, "runtime": runtime, "format": format,
            "context": context, "quantization": quantization,
        }
        result["model"] = row
        del result["models"]
    return result
