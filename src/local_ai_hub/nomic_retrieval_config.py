"""Opt-in ADC Nomic Q5 CUDA declaration and isolated retrieval identities.

Pure configuration projection, not a launch, qualification, index readiness,
or authority receipt. The existing managed native owner still owns all actual
artifact, endpoint, process, lease, token-count and cleanup checks.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import PureWindowsPath
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import (
    NOMIC_CPU_HTTP_BATCH_SIZE,
    NOMIC_Q5_FILENAME,
    NOMIC_Q5_SHA256,
    managed_nomic_preset,
    validate_managed_nomic_space,
)


# Exact measured b13584 CUDA owner profile. The native caller must verify its
# actual launch receipt against these pins; a configured fingerprint alone
# never admits a request or permits a vector to enter the published index.
_ENGINE = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"
_BUILD = "30b3543c"
_PROTOCOL = "llama-cpp-managed-nomic-q5-direct-v1"
_CONFIG_KEYS = frozenset({"enabled", "model_dir", "url"})
_CPU_CONFIG_KEYS = frozenset({"enabled", "model_dir", "url", "runtime_fingerprint",
                              "cpu_capabilities_sha256", "host_fingerprint", "quality_policy"})
_CPU_REQUIRED_CONFIG_KEYS = _CPU_CONFIG_KEYS - {"host_fingerprint", "quality_policy"}
NOMIC_CPU_QUALITY_REQUIRE_HELD_OUT = "require_held_out"
NOMIC_CPU_OPERATOR_UNQUALIFIED = "operator_selected_unqualified"
_ENDPOINT_KEYS = frozenset({"url", "ollama_url", "cpu_ollama_url", "base_url", "endpoint"})
NOMIC_CPU_RECEIPT_SCHEMA = "hub-nomic-cpu-runtime-receipt/1"
NOMIC_CPU_RUNTIME_ROSTER_SHA = "15c4a82d3a06d061d77de3d47bceaf0c038cfc7c090cfb83635122431be18cc6"
NOMIC_CPU_PROFILE = {
    "backend": "llama_cpp", "device": "cpu", "context": 512, "parallel": 1,
    "batch": 512, "ubatch": 512, "threads": 4, "threads_batch": 4,
    "http_batch": 8, "pooling": "mean", "normalize": 2,
}


@dataclass(frozen=True, slots=True)
class NomicCpuRuntimeReceipt:
    receipt_id: str
    model_digest: str
    engine_sha256: str
    build: str
    loaded_modules: tuple[tuple[str, str], ...]
    runtime_closure_sha256: str
    runtime_manifest_sha256: str
    runtime_roster_sha256: str
    runtime_fingerprint: str
    host_fingerprint: str
    cpu_capabilities_sha256: str
    owner_pid: int
    process_generation: str
    launch_receipt_id: str
    capacity_lease_receipt_id: str
    cleanup_receipt_id: str


def nomic_cpu_runtime_fingerprint(engine_sha256: str, build: str,
                                  runtime_closure_sha256: str,
                                  runtime_manifest_sha256: str) -> str:
    """Stable CPU identity; caller still needs matching trusted live receipts."""
    if (type(engine_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", engine_sha256) is None
            or type(build) is not str or re.fullmatch(r"[0-9a-f]{8,40}", build) is None
            or type(runtime_closure_sha256) is not str
            or re.fullmatch(r"[0-9a-f]{64}", runtime_closure_sha256) is None
            or type(runtime_manifest_sha256) is not str
            or re.fullmatch(r"[0-9a-f]{64}", runtime_manifest_sha256) is None):
        raise ValueError("Nomic CPU runtime identity is incomplete")
    return _digest({"model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
                    "engine_sha256": engine_sha256, "build": build,
                    "runtime_closure_sha256": runtime_closure_sha256,
                    "runtime_manifest_sha256": runtime_manifest_sha256,
                    "profile": NOMIC_CPU_PROFILE, "dimension": 256, "normalized": True,
                    "input_protocol": nomic_input_protocol_id(256)})


def parse_nomic_cpu_runtime_receipt(raw: Any, *, expected_host_fingerprint: str | None = None
                                    ) -> NomicCpuRuntimeReceipt:
    """Parse strict live CPU owner evidence; candidate metrics are not receipts."""
    keys = {"schema", "receipt_id", "model_digest", "engine_sha256", "build", "loaded_modules",
            "runtime_closure_sha256", "runtime_manifest_sha256", "runtime_roster_sha256",
            "runtime_fingerprint", "host_fingerprint",
            "cpu_capabilities_sha256",
            "owner_pid", "process_generation", "launch_receipt_id",
            "capacity_lease_receipt_id", "cleanup_receipt_id", "backend", "device", "profile",
            "dimension", "normalized", "input_protocol", "owner_started", "cleanup_confirmed"}
    if type(raw) is not dict or set(raw) != keys:
        raise ValueError("Nomic CPU runtime receipt schema mismatch")
    def text(key: str, pattern: str) -> str:
        value = raw[key]
        if type(value) is not str or re.fullmatch(pattern, value) is None:
            raise ValueError("Nomic CPU runtime receipt identity invalid")
        return value
    if (raw["schema"] != NOMIC_CPU_RECEIPT_SCHEMA or raw["model_digest"] != NOMIC_Q5_SHA256
            or raw["backend"] != "llama_cpp" or raw["device"] != "cpu"
            or raw["profile"] != NOMIC_CPU_PROFILE or raw["dimension"] != 256
            or raw["normalized"] is not True or raw["input_protocol"] != nomic_input_protocol_id(256)
            or raw["owner_started"] is not True or raw["cleanup_confirmed"] is not True):
        raise ValueError("Nomic CPU runtime receipt is not a completed exact-profile run")
    receipt_id = text("receipt_id", r"[A-Za-z0-9._:-]{1,128}")
    engine = text("engine_sha256", r"[0-9a-f]{64}")
    build = text("build", r"[0-9a-f]{8,40}")
    closure = text("runtime_closure_sha256", r"[0-9a-f]{64}")
    manifest = text("runtime_manifest_sha256", r"[0-9a-f]{64}")
    roster = text("runtime_roster_sha256", r"[0-9a-f]{64}")
    if roster != NOMIC_CPU_RUNTIME_ROSTER_SHA:
        raise ValueError("Nomic CPU runtime roster does not match the pinned profile")
    fingerprint = text("runtime_fingerprint", r"[0-9a-f]{64}")
    host = text("host_fingerprint", r"[0-9a-f]{64}")
    capabilities = text("cpu_capabilities_sha256", r"[0-9a-f]{64}")
    owner_pid = raw["owner_pid"]
    if type(owner_pid) is not int or owner_pid < 1:
        raise ValueError("Nomic CPU owner process identity invalid")
    generation = text("process_generation", r"[a-f0-9]{32}")
    launch_receipt = text("launch_receipt_id", r"[A-Za-z0-9._:-]{1,128}")
    lease_receipt = text("capacity_lease_receipt_id", r"[A-Za-z0-9._:-]{1,128}")
    cleanup_receipt = text("cleanup_receipt_id", r"[A-Za-z0-9._:-]{1,128}")
    modules = raw["loaded_modules"]
    if type(modules) is not list or not 1 <= len(modules) <= 128:
        raise ValueError("Nomic CPU runtime module closure is unavailable")
    normalized_modules = []
    previous = ""
    for row in modules:
        if (type(row) is not dict or set(row) != {"filename", "sha256"}
                or type(row["filename"]) is not str
                or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", row["filename"]) is None
                or row["filename"].casefold() <= previous
                or type(row["sha256"]) is not str or re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) is None):
            raise ValueError("Nomic CPU runtime module closure is invalid")
        previous = row["filename"].casefold()
        normalized_modules.append((row["filename"], row["sha256"]))
    closure_value = _digest([{"filename": name, "sha256": sha} for name, sha in normalized_modules])
    if closure_value != closure or nomic_cpu_runtime_fingerprint(engine, build, closure, manifest) != fingerprint:
        raise ValueError("Nomic CPU runtime fingerprint mismatch")
    if expected_host_fingerprint is not None and host != expected_host_fingerprint:
        raise ValueError("Nomic CPU runtime host mismatch")
    return NomicCpuRuntimeReceipt(receipt_id, NOMIC_Q5_SHA256, engine, build,
                                  tuple(normalized_modules), closure, manifest, roster, fingerprint,
                                  host, capabilities, owner_pid, generation, launch_receipt,
                                  lease_receipt, cleanup_receipt)


def nomic_cuda_retrieval_declared(config: dict[str, Any]) -> bool:
    """An absent/explicitly false declaration preserves legacy behavior."""
    if "nomic_retrieval" not in config:
        return False
    section = config["nomic_retrieval"]
    if (type(section) is not dict or set(section) - _CONFIG_KEYS
            or type(section.get("enabled")) is not bool):
        raise ValueError("Invalid [nomic_retrieval] declaration")
    if section["enabled"] and section.keys() != _CONFIG_KEYS:
        raise ValueError("Nomic CUDA retrieval declaration is incomplete")
    return section["enabled"]


def declared_nomic_device(config: dict[str, Any]) -> str | None:
    """Select one explicit namespace, independently of runtime availability."""
    cuda = nomic_cuda_retrieval_declared(config)
    cpu = nomic_cpu_retrieval_declared(config)
    if cuda and cpu:
        raise ValueError("Nomic CPU and CUDA retrieval cannot both be enabled")
    return "cpu" if cpu else "cuda:0" if cuda else None


def nomic_cpu_retrieval_declared(config: dict[str, Any]) -> bool:
    """Explicit, separate CPU declaration; never a CUDA fallback selector."""
    if "nomic_cpu_retrieval" not in config:
        return False
    section = config["nomic_cpu_retrieval"]
    if type(section) is not dict or set(section) - _CPU_CONFIG_KEYS or type(section.get("enabled")) is not bool:
        raise ValueError("Invalid [nomic_cpu_retrieval] declaration")
    if ("quality_policy" in section
            and section["quality_policy"] not in {
                NOMIC_CPU_QUALITY_REQUIRE_HELD_OUT, NOMIC_CPU_OPERATOR_UNQUALIFIED}):
        raise ValueError("Invalid Nomic CPU quality policy")
    if section["enabled"] and not _CPU_REQUIRED_CONFIG_KEYS.issubset(section):
        raise ValueError("Nomic CPU retrieval declaration is incomplete")
    if section["enabled"] and (type(section.get("runtime_fingerprint")) is not str
                                or re.fullmatch(r"[0-9a-f]{64}", section["runtime_fingerprint"]) is None
                                or type(section.get("cpu_capabilities_sha256")) is not str
                                or re.fullmatch(r"[0-9a-f]{64}", section["cpu_capabilities_sha256"]) is None
                                or ("host_fingerprint" in section
                                    and (type(section["host_fingerprint"]) is not str
                                         or re.fullmatch(r"[0-9a-f]{64}", section["host_fingerprint"]) is None))):
        raise ValueError("Nomic CPU capability or runtime fingerprint is invalid")
    return section["enabled"]


def nomic_cpu_operator_unqualified(config: dict[str, Any]) -> bool:
    """Explicitly selected local route with quality still unvalidated."""
    return (nomic_cpu_retrieval_declared(config)
            and config["nomic_cpu_retrieval"].get("quality_policy") == NOMIC_CPU_OPERATOR_UNQUALIFIED)


def _model_directory(value: Any) -> str:
    if type(value) is not str or not value or len(value) > 1024:
        raise ValueError("Nomic CUDA model_dir must be an ordinary absolute Windows directory")
    path = PureWindowsPath(value)
    if (not path.is_absolute() or re.fullmatch(r"[A-Za-z]:", path.drive) is None
            or str(path) != value or len(path.parts) < 2
            or any(part in (".", "..") or part.endswith((".", " "))
                   or any(ord(char) < 32 or char in '<>:"|?*' for char in part)
                   for part in path.parts[1:])):
        raise ValueError("Nomic CUDA model_dir must be an ordinary absolute Windows directory")
    # Pure lexical check only. The owned runtime independently proves the
    # actual ordinary directory and same-file GGUF identity before launch.
    return value


def _local_port(value: Any) -> int | None:
    if type(value) is not str:
        return None
    try:
        p = urlsplit(value)
        if p.hostname in {"127.0.0.1", "localhost", "::1", "0.0.0.0", "::"}:
            return p.port or (443 if p.scheme == "https" else 80 if p.scheme == "http" else None)
    except ValueError:
        pass
    return None


def _declared_ports(config: dict[str, Any]) -> set[int]:
    """Known existing owner endpoints; actual socket absence is checked later."""
    ports = set()
    for name in ("server", "mcp_http"):
        section = config.get(name, {})
        if type(section) is dict:
            port = section.get("port")
            if type(port) is int and 1 <= port <= 65535:
                ports.add(port)
    def walk(section: Any) -> None:
        if type(section) is not dict:
            return
        for key, value in section.items():
            if key in _ENDPOINT_KEYS:
                port = _local_port(value)
                if port is not None:
                    ports.add(port)
            if type(value) is dict:
                walk(value)
    for name in ("server", "llama_cpp", "ollama", "model_execution", "preprocessing",
                 "_preprocessing_cuda", "_preprocessing_igpu", "_preprocessing_cpu"):
        walk(config.get(name))
    return ports


def nomic_cuda_owner_config(config: dict[str, Any]) -> dict[str, Any]:
    """Build the existing owner's dedicated sole-model config, never mutate Hub config."""
    if not nomic_cuda_retrieval_declared(config):
        raise ValueError("Nomic CUDA retrieval is not declared")
    section = config["nomic_retrieval"]
    model_dir = _model_directory(section["model_dir"])
    url = section["url"]
    port = _local_port(url)
    if type(port) is not int or not 1 <= port <= 65535 or url != f"http://127.0.0.1:{port}":
        raise ValueError("Nomic CUDA retrieval URL must be a canonical IPv4 loopback endpoint")
    if port in _declared_ports(config):
        raise ValueError("Nomic CUDA retrieval URL conflicts with another configured owner")
    server = config.get("server")
    if (type(server) is not dict or type(server.get("state_dir")) is not str
            or not server["state_dir"].strip() or "\x00" in server["state_dir"]):
        raise ValueError("Nomic CUDA retrieval requires the existing explicit Hub state directory")
    models = config.get("models")
    if (type(models) is not dict or models.get("embedding_device") != "cuda:0"
            or models.get("allow_hf_downloads") is not False
            or models.get("embedding_precision_contract") not in (None, "")):
        raise ValueError("Nomic CUDA retrieval requires exact local CUDA0 selection")
    entry = {
        "embedding": True, "model_filename": NOMIC_Q5_FILENAME,
        "model_sha256": NOMIC_Q5_SHA256, "model_dir": model_dir,
        "served_model": NOMIC_V2_MOE_MODEL, "url": url,
        "context_length": 512, "parallel": 1, "batch_size": 512, "ubatch_size": 512,
        "fit": "off", "cache_type_k": "f16", "cache_type_v": "f16", "cache_ram": 0,
        "pooling": "mean", "embd_normalize": 2, "flash_attention": "on",
        "threads": 2, "threads_batch": 2, "gpu_layers": 99, "spec_type": "none",
    }
    settings = {
        "mode": "on", "backend": "cuda", "lazy_load_models": True,
        "managed_with_ollama": False, "fallback_to_ollama": False,
        "allow_cpu_fallback": False, "managed_model_logicals": [NOMIC_V2_MOE_MODEL],
        "managed_model_filename": NOMIC_Q5_FILENAME,
        "managed_model_sha256": NOMIC_Q5_SHA256,
        "model_dir": model_dir, "models": {NOMIC_V2_MOE_MODEL: entry},
    }
    # Keep the canonical state dir, hardware evidence and all policy inputs.
    # Only the dedicated owner receives this new map. Its parent Hub's
    # foreground/preprocessing catalogs and their marker namespaces are not changed.
    projected = dict(config)
    projected["models"] = dict(models)
    projected["llama_cpp"] = settings
    for name in ("_preprocessing_igpu", "_preprocessing_cuda", "_preprocessing_cpu"):
        projected.pop(name, None)
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
    if preset is None:
        raise ValueError("Nomic CUDA managed preset unavailable")
    validate_managed_nomic_space(projected, preset)
    return projected


def nomic_cpu_owner_config(config: dict[str, Any]) -> dict[str, Any]:
    """Project exact CPU model settings; this is not a receipt or admission."""
    if not nomic_cpu_retrieval_declared(config):
        raise ValueError("Nomic CPU retrieval is not declared")
    section = config["nomic_cpu_retrieval"]
    model_dir, url = _model_directory(section["model_dir"]), section["url"]
    port = _local_port(url)
    if type(port) is not int or url != f"http://127.0.0.1:{port}" or port in _declared_ports(config):
        raise ValueError("Nomic CPU retrieval URL conflicts with another configured owner")
    server, models = config.get("server"), config.get("models")
    if (type(server) is not dict or type(server.get("state_dir")) is not str or not server["state_dir"].strip()
            or type(models) is not dict or models.get("embedding") != NOMIC_V2_MOE_MODEL
            or models.get("embedding_backend") != "llama_cpp" or models.get("embedding_device") != "cpu"
            or models.get("embedding_digest") != NOMIC_Q5_SHA256
            or models.get("embedding_dimension") != 256 or models.get("embedding_normalized") is not True
            or models.get("embedding_input_protocol") != nomic_input_protocol_id(256)
            or models.get("allow_hf_downloads") is not False
            or models.get("embedding_sha256") not in (None, NOMIC_Q5_SHA256)
            or models.get("embedding_revision") not in (None, "")):
        raise ValueError("Nomic CPU retrieval requires exact local Nomic CPU selection")
    entry = {"embedding": True, "model_filename": NOMIC_Q5_FILENAME, "model_sha256": NOMIC_Q5_SHA256,
             "model_dir": model_dir, "served_model": NOMIC_V2_MOE_MODEL, "url": url,
             "context_length": 512, "parallel": 1, "batch_size": 512, "ubatch_size": 512,
             "fit": "off", "cache_type_k": "f16", "cache_type_v": "f16", "cache_ram": 0,
             "pooling": "mean", "embd_normalize": 2,
             "threads": 4, "threads_batch": 4, "gpu_layers": 0, "spec_type": "none"}
    settings = {"mode": "on", "backend": "cpu", "lazy_load_models": True,
                "managed_with_ollama": False, "fallback_to_ollama": False,
                "allow_cpu_fallback": False, "managed_model_logicals": [NOMIC_V2_MOE_MODEL],
                "managed_model_filename": NOMIC_Q5_FILENAME, "managed_model_sha256": NOMIC_Q5_SHA256,
                "model_dir": model_dir, "models": {NOMIC_V2_MOE_MODEL: entry}}
    projected = dict(config)
    projected["models"] = dict(models, embedding_url=url)
    projected["cpu_retrieval"] = dict(config.get("cpu_retrieval", {}), embedding_batch_size=NOMIC_CPU_HTTP_BATCH_SIZE)
    projected["llama_cpp"] = settings
    for name in ("_preprocessing_igpu", "_preprocessing_cuda", "_preprocessing_cpu"):
        projected.pop(name, None)
    return projected


def _private_nomic_config(config: dict[str, Any], device: str, url: str) -> dict[str, Any]:
    preview = dict(config)
    models = dict(config.get("models", {}))
    for key in ("embedding_sha256", "embedding_revision", "embedding_precision_contract"):
        models.pop(key, None)
    models.update(embedding=NOMIC_V2_MOE_MODEL, embedding_backend="llama_cpp",
                  embedding_device=device, embedding_url=url, embedding_digest=NOMIC_Q5_SHA256,
                  embedding_normalized=True, embedding_dimension=256,
                  embedding_input_protocol=nomic_input_protocol_id(256), allow_hf_downloads=False)
    preview["models"] = models
    cpu = dict(config.get("cpu_retrieval", {}))
    cpu.update(embedding_max_seq_length=512, embedding_batch_size=(
        NOMIC_CPU_HTTP_BATCH_SIZE if device == "cpu" else 64), embedding_dimension=256)
    preview["cpu_retrieval"] = cpu
    return preview


def nomic_cuda_measurement_owner_config(config: dict[str, Any], *, model_dir: str, url: str) -> dict[str, Any]:
    """Private measured-candidate declaration, never an active retrieval switch."""
    preview = _private_nomic_config(config, "cuda:0", url)
    preview["nomic_retrieval"] = {"enabled": True, "model_dir": model_dir, "url": url}
    return nomic_cuda_owner_config(preview)


def valid_nomic_shadow_workspace(value: Any) -> bool:
    """Check the selector syntax. The service separately checks registry and root."""
    if type(value) is not str or not 1 <= len(value) <= 256:
        return False
    if value.startswith("."):
        # RAGStore preserves the basename of a hidden checkout before the
        # canonical root digest. A bare hidden name or path is not a selector.
        return re.fullmatch(r"\.[A-Za-z0-9][A-Za-z0-9._ -]*-[0-9a-f]{12}", value) is not None
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]*", value) is not None


NOMIC_CPU_HELDOUT_ONLY = "cpu_heldout_only"


def nomic_cpu_pending_intent(config: dict[str, Any]) -> bool:
    """An explicit 256D local Nomic CPU intent, without production declaration."""
    models = config.get("models")
    features = config.get("features", {})
    return (declared_nomic_device(config) is None and type(models) is dict
            and type(features) is dict and features.get("rag", True) is True
            and features.get("local_models", True) is True
            and models.get("embedding") == NOMIC_V2_MOE_MODEL
            and models.get("embedding_backend") == "llama_cpp"
            and models.get("embedding_device") == "cpu"
            and models.get("embedding_digest") == NOMIC_Q5_SHA256
            and type(models.get("embedding_dimension")) is int
            and models["embedding_dimension"] == 256
            and models.get("embedding_normalized") is True
            and models.get("embedding_input_protocol") == nomic_input_protocol_id(256)
            and models.get("allow_hf_downloads") is False
            and models.get("embedding_sha256") in (None, NOMIC_Q5_SHA256)
            and models.get("embedding_revision") in (None, ""))


def nomic_cpu_heldout_only(config: dict[str, Any]) -> bool:
    section = config.get("nomic_shadow")
    return type(section) is dict and section.get("purpose") == NOMIC_CPU_HELDOUT_ONLY


def nomic_shadow_owner_config(config: dict[str, Any], *, allow_heldout_only: bool = False) -> dict[str, Any] | None:
    """Resolve the opt-in staging target without changing the retained retrieval namespace."""
    if "nomic_shadow" not in config:
        return None
    section = config["nomic_shadow"]
    keys = _CPU_REQUIRED_CONFIG_KEYS | {"device"}
    heldout_only = nomic_cpu_heldout_only(config)
    candidate_keys = {"purpose", "runtime_manifest_sha256"}
    if (type(section) is not dict or type(section.get("enabled")) is not bool
            or set(section) - (keys | candidate_keys)):
        raise ValueError("Invalid [nomic_shadow] declaration")
    if not section["enabled"]:
        return None
    device = section.get("device")
    models = config.get("models")
    if heldout_only:
        if (allow_heldout_only is not True or device != "cpu"
                or section.keys() != keys | candidate_keys
                or type(section.get("runtime_manifest_sha256")) is not str
                or re.fullmatch(r"[0-9a-f]{64}", section["runtime_manifest_sha256"]) is None
                or not nomic_cpu_pending_intent(config)):
            raise ValueError("Nomic CPU held-out-only staging requires explicit pending Nomic intent")
    else:
        required = keys if device == "cpu" else keys - {"cpu_capabilities_sha256"}
        if device not in ("cpu", "cuda:0") or section.keys() != required:
            raise ValueError("Nomic staging requires one complete CPU or CUDA0 profile")
        if (declared_nomic_device(config) is not None or type(models) is not dict
                or models.get("embedding") != "Harfusha/local-ai-hub-bge-small-en-v1-5-code"):
            raise ValueError("Nomic staging requires the retained BGE retrieval configuration")
    url = section["url"]
    if _local_port(url) == _local_port(models.get("embedding_url")):
        raise ValueError("Nomic staging requires a separate loopback endpoint")
    preview = _private_nomic_config(config, device, url)
    preview.pop("nomic_shadow")
    if device == "cpu":
        preview["nomic_cpu_retrieval"] = {key: section[key] for key in _CPU_REQUIRED_CONFIG_KEYS}
        return nomic_cpu_owner_config(preview)
    if section["runtime_fingerprint"] != nomic_cuda_runtime_fingerprint():
        raise ValueError("Nomic staging requires the pinned CUDA0 runtime")
    preview["nomic_retrieval"] = {key: section[key] for key in _CONFIG_KEYS}
    return nomic_cuda_owner_config(preview)


def _digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def nomic_cuda_runtime_fingerprint() -> str:
    """Configured exact runtime contract, not evidence that it is installed or running."""
    return _digest({
        "engine_sha256": _ENGINE, "build": _BUILD, "device": "CUDA0",
        "protocol": _PROTOCOL, "gpu_layers": 99, "context": 512, "parallel": 1,
        "batch": 512, "ubatch": 512, "http_batch": 64, "threads": 2,
        "threads_batch": 2, "cache_k": "f16", "cache_v": "f16", "cache_ram": 0,
        "fit": "off", "flash_attention": "on", "pooling": "mean",
        "embd_normalize": 2, "encoding_format": "float", "spec_type": "none",
    })


def nomic_cuda_retrieval_space_id(config: dict[str, Any]) -> str:
    """Exact intended vector-space identity; actual qualification remains separate."""
    if nomic_cpu_retrieval_declared(config):
        return nomic_cpu_retrieval_space_id(config)
    nomic_cuda_owner_config(config)
    return _digest({
        "model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
        "backend": "llama_cpp", "device": "cuda:0", "dimension": 256,
        "normalized": True, "input_protocol": nomic_input_protocol_id(256),
        "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
    })


def nomic_cpu_retrieval_space_id(config: dict[str, Any]) -> str:
    """Separate Nomic CPU vector space, bound to portable capabilities and runtime."""
    nomic_cpu_owner_config(config)
    section = config["nomic_cpu_retrieval"]
    identity = {"model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
                "backend": "llama_cpp", "device": "cpu", "dimension": 256,
                "normalized": True, "input_protocol": nomic_input_protocol_id(256),
                "runtime_fingerprint": section["runtime_fingerprint"],
                "cpu_capabilities_sha256": section["cpu_capabilities_sha256"],
                "profile": NOMIC_CPU_PROFILE}
    if section.get("quality_policy") == NOMIC_CPU_OPERATOR_UNQUALIFIED:
        identity["quality_policy"] = NOMIC_CPU_OPERATOR_UNQUALIFIED
    return _digest(identity)


def nomic_cuda_index_filename(full_fingerprint: str) -> str:
    """A distinct physical database name, not a migrated/qualified index receipt."""
    if type(full_fingerprint) is not str or re.fullmatch(r"[a-f0-9]{64}", full_fingerprint) is None:
        raise ValueError("Nomic CUDA RAG fingerprint must be an exact SHA-256")
    return f"rag-nomic-q5-d256-{full_fingerprint}.sqlite3"


def nomic_cpu_index_filename(full_fingerprint: str) -> str:
    """Keep host/runtime-bound CPU vectors physically separate from CUDA and BGE."""
    if type(full_fingerprint) is not str or re.fullmatch(r"[a-f0-9]{64}", full_fingerprint) is None:
        raise ValueError("Nomic CPU RAG fingerprint must be an exact SHA-256")
    return f"rag-nomic-q5-d256-cpu-{full_fingerprint}.sqlite3"


def nomic_shadow_candidate_identity(owner_receipt: Any, terminal_receipt: Any) -> dict[str, Any]:
    """Bind candidate vectors to one exact closed owner session, without qualification."""
    if type(owner_receipt) is not dict or type(terminal_receipt) is not dict:
        raise ValueError("Nomic shadow owner receipts are required")
    startup_device = owner_receipt.get("device")
    expected_device = {"cpu": "cpu", "CUDA0": "cuda:0"}.get(startup_device)
    device = terminal_receipt.get("device")
    runtime = terminal_receipt.get("runtime_fingerprint")
    owner_process = owner_receipt.get("native_process_identity")
    terminal_process = terminal_receipt.get("native_process_identity")
    valid_process = lambda value: (type(value) in (tuple, list) and len(value) == 2
                                   and all(type(part) is int and part > 0 for part in value))
    startup_sha = terminal_receipt.get("startup_receipt_sha256")
    if (terminal_receipt.get("schema") != "hub-nomic-shadow-terminal-owner-receipt/1"
            or expected_device is None or device != expected_device
            or terminal_receipt.get("model_digest") != NOMIC_Q5_SHA256
            or owner_receipt.get("model") != NOMIC_V2_MOE_MODEL
            or owner_receipt.get("model_digest") != NOMIC_Q5_SHA256
            or owner_receipt.get("runtime_fingerprint") != runtime
            or type(runtime) is not str or re.fullmatch(r"[a-f0-9]{64}", runtime) is None
            or not valid_process(owner_process) or not valid_process(terminal_process)
            or tuple(owner_process) != tuple(terminal_process)
            or terminal_receipt.get("cleanup_confirmed") is not True
            or type(terminal_receipt.get("terminal_ns")) is not int or terminal_receipt["terminal_ns"] < 1
            or type(owner_receipt.get("candidate_shadow_session_id")) is not str
            or re.fullmatch(r"[a-f0-9]{32}", owner_receipt["candidate_shadow_session_id"]) is None
            or type(terminal_receipt.get("session_id")) is not str
            or terminal_receipt["session_id"] != owner_receipt["candidate_shadow_session_id"]
            or type(startup_sha) is not str or re.fullmatch(r"[a-f0-9]{64}", startup_sha) is None
            or startup_sha != _digest(owner_receipt)):
        raise ValueError("Nomic shadow owner identity is inconsistent")
    return {"schema": "hub-nomic-candidate-shadow-identity/1",
            "model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
            "backend": "llama_cpp", "device": device, "runtime_fingerprint": runtime,
            "dimension": 256, "normalized": True,
            "input_protocol": nomic_input_protocol_id(256),
            "owner_session_id": terminal_receipt["session_id"],
            "owner_startup_receipt_sha256": startup_sha,
            "native_process_identity": list(owner_process),
            "embedding_space_id": nomic_shadow_candidate_space_id(device, runtime),
            "identity_sha256": nomic_shadow_candidate_space_id(device, runtime),
            "candidate_only": True, "production_authorized": False}


def nomic_shadow_candidate_space_id(device: str, runtime_fingerprint: str) -> str:
    """Stable candidate-only vector space, separate from production qualification."""
    if (device not in ("cpu", "cuda:0") or type(runtime_fingerprint) is not str
            or re.fullmatch(r"[a-f0-9]{64}", runtime_fingerprint) is None):
        raise ValueError("Nomic shadow runtime identity is invalid")
    return _digest({"model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
                    "backend": "llama_cpp", "device": device,
                    "runtime_fingerprint": runtime_fingerprint, "dimension": 256,
                    "normalized": True, "input_protocol": nomic_input_protocol_id(256)})
