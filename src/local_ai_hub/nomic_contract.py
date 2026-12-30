"""Canonical Nomic Embed Text v2 MoE contract, Matryoshka 256d helpers,
safe embedding-space migration planning, and verified per-hardware export matrix.

This module intentionally does NOT assume CUDA GGUF weights are runnable on
Intel/AMD NPU accelerators. Each hardware backend requires its own verified
export format and runtime artifact checksum.
"""
from __future__ import annotations

import hashlib
import math
import re
import stat
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

NOMIC_V2_MOE_MODEL = "nomic-ai/nomic-embed-text-v2-moe"
NOMIC_V2_MOE_BASE_DIMENSION = 768
NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM = 256
NOMIC_V2_MOE_SUPPORTED_DIMS: tuple[int, ...] = (128, 256, 384, 512, 768)
NOMIC_V2_MOE_MAX_SEQ_LENGTH = 512
NOMIC_QUERY_PREFIX = "search_query: "
NOMIC_DOCUMENT_PREFIX = "search_document: "
NOMIC_INPUT_PROTOCOL = "nomic-embed-text-v2-moe-matryoshka-prefix-v1"

_NOMIC_V2_MOE_PATTERN = re.compile(
    r"(?:^|[\\/])(?:nomic-ai/)?nomic-embed-text-v2-moe(?:[._:@/-].*)?$",
    re.IGNORECASE,
)


def is_nomic_v2_moe_model(model_name: str | None) -> bool:
    """Return True only for Nomic Embed Text v2 MoE identifiers or GGUF filenames."""
    if not isinstance(model_name, str):
        return False
    cleaned = model_name.strip()
    if not cleaned or "\x00" in cleaned:
        return False
    return _NOMIC_V2_MOE_PATTERN.search(cleaned) is not None


def nomic_task_prefix(query: bool) -> str:
    """Return the official Nomic v2 MoE retrieval task prefix."""
    return NOMIC_QUERY_PREFIX if query else NOMIC_DOCUMENT_PREFIX


def apply_nomic_prefix(text: str, *, query: bool) -> str:
    """Prepend the Nomic task prefix once without double-prefixing."""
    prefix = nomic_task_prefix(query)
    raw = str(text)
    if raw.startswith(NOMIC_QUERY_PREFIX) or raw.startswith(NOMIC_DOCUMENT_PREFIX):
        return raw
    return prefix + raw


def validate_nomic_embedding_dim(dim: int | None) -> int:
    """Validate and return a supported Matryoshka dimension for Nomic v2 MoE."""
    if dim is None:
        return NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM
    if isinstance(dim, bool) or not isinstance(dim, int) or dim not in NOMIC_V2_MOE_SUPPORTED_DIMS:
        raise ValueError(
            f"unsupported Nomic v2 MoE Matryoshka dimension {dim!r}; "
            f"expected one of {NOMIC_V2_MOE_SUPPORTED_DIMS}"
        )
    return dim


def truncate_and_normalize_vector(vector: Sequence[float], target_dim: int) -> list[float]:
    """Slice a finite vector to ``target_dim`` Matryoshka components and L2-normalize.

    Rejects non-finite values, zero-norm slices, and target dimensions larger
    than the source embedding so incompatible vectors never enter an index.
    """
    if isinstance(target_dim, bool) or not isinstance(target_dim, int) or target_dim <= 0:
        raise ValueError(f"target_dim must be a positive integer, got {target_dim!r}")
    if len(vector) < target_dim:
        raise ValueError(
            f"cannot slice vector of dimension {len(vector)} to target_dim={target_dim}"
        )
    sliced: list[float] = []
    for raw in vector[:target_dim]:
        if isinstance(raw, bool):
            raise ValueError("embedding vector contains boolean value")
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError("embedding vector contains non-finite value")
        sliced.append(value)
    norm_sq = math.fsum(value * value for value in sliced)
    if not math.isfinite(norm_sq) or norm_sq <= 1e-18:
        raise ValueError("embedding slice has zero or invalid norm")
    norm = math.sqrt(norm_sq)
    return [value / norm for value in sliced]


def nomic_input_protocol_id(dimension: int) -> str:
    """Versioned input/output space protocol identifier for caching and reindexing."""
    validated = validate_nomic_embedding_dim(dimension)
    return f"{NOMIC_INPUT_PROTOCOL}:d{validated}"


def verify_gguf_artifact(path: str | Path, *, expected_sha256: str | None = None) -> dict[str, Any]:
    """Verify a local GGUF artifact exists as a regular file and optionally matches SHA-256."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"GGUF artifact not found: {target}")
    if target.is_symlink():
        raise ValueError(f"GGUF artifact must not be a symlink: {target}")
    info = target.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"GGUF artifact is not a regular file: {target}")
    if info.st_size < 4:
        raise ValueError(f"GGUF artifact is truncated: {target}")

    digest = hashlib.sha256()
    with target.open("rb") as handle:
        magic = handle.read(4)
        if magic != b"GGUF":
            raise ValueError(f"file is not a valid GGUF binary (bad magic): {target}")
        digest.update(magic)
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    sha256 = digest.hexdigest()
    if expected_sha256 is not None:
        expected = expected_sha256.strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
            raise ValueError("expected_sha256 must be a 64-character lowercase hex digest")
        if sha256 != expected:
            raise ValueError(f"GGUF SHA-256 mismatch for {target}: expected {expected}, got {sha256}")
    return {
        "path": str(target.resolve()),
        "size_bytes": int(info.st_size),
        "sha256": sha256,
        "format": "gguf",
    }


@dataclass(frozen=True)
class HardwareExportTarget:
    """Per-hardware export recipe for one checkpoint core, not native qualification."""

    target_id: str
    hardware_profiles: tuple[str, ...]
    backend: str
    artifact_format: str
    quantization: str
    matryoshka_dim: int
    gguf_npu_supported: bool
    verification_requirements: tuple[str, ...]
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExperimentalHardwareExportTarget(HardwareExportTarget):
    """Additive recipe marker; even complete declared metadata cannot activate it."""

    candidate_only: bool = field(default=True, init=False)
    activation_allowed: bool = field(default=False, init=False)


def per_hardware_export_matrix(matryoshka_dim: int = NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM) -> tuple[HardwareExportTarget, ...]:
    """Return explicit per-hardware export targets from one checkpoint core.

    CUDA GGUF is explicitly marked unsupported for NPU targets.
    """
    dim = validate_nomic_embedding_dim(matryoshka_dim)
    return (
        HardwareExportTarget(
            target_id="checkpoint_core_pytorch",
            hardware_profiles=("training", "reference"),
            backend="sentence-transformers",
            artifact_format="safetensors",
            quantization="bf16/fp32",
            matryoshka_dim=dim,
            gguf_npu_supported=False,
            verification_requirements=("sha256_manifest", "prefix_parity", "matryoshka_slice_norm"),
            notes="Single canonical trained checkpoint source before backend-specific exports.",
        ),
        HardwareExportTarget(
            target_id="cuda_gguf_q5_k_m",
            hardware_profiles=("medium", "high", "max"),
            backend="llama_cpp",
            artifact_format="gguf",
            quantization="Q5_K_M",
            matryoshka_dim=dim,
            gguf_npu_supported=False,
            verification_requirements=("gguf_magic_and_sha256", "cosine_parity_vs_core>=0.995", "batch_single_parity>=0.999"),
            notes="Primary discrete GPU deployment format (~545-582 MiB VRAM delta, 177 docs/s @ batch 16).",
        ),
        HardwareExportTarget(
            target_id="cpu_gguf_q5_k_m",
            hardware_profiles=("cpu", "integrated", "low", "balanced"),
            backend="llama_cpp",
            artifact_format="gguf",
            quantization="Q5_K_M",
            matryoshka_dim=dim,
            gguf_npu_supported=False,
            verification_requirements=("gguf_magic_and_sha256", "cosine_parity_vs_core>=0.995", "cpu_rss_budget"),
            notes="CPU-only fallback using the exact same quantized GGUF export.",
        ),
        HardwareExportTarget(
            target_id="intel_npu_openvino_ir",
            hardware_profiles=("integrated",),
            backend="openvino",
            artifact_format="openvino_ir",
            quantization="fp16/int8_static_shapes",
            matryoshka_dim=dim,
            gguf_npu_supported=False,
            verification_requirements=("source_gguf_sha256", "derived_graph_sha256", "onnx_export_parity",
                                       "openvino_static_shape_compile", "npu_cosine_parity_vs_core>=0.99",
                                       "npu_cosine_parity_vs_q5_cpu>=0.99", "same_space_retrieval_parity"),
            notes="Unqualified NPU-only export candidate; requires static ONNX -> OpenVINO IR graph and parity from the same Q5 weights. Existing Nomic v2 Q5 GGUF is not an admitted NPU format.",
        ),
        ExperimentalHardwareExportTarget(
            target_id="intel_npu_openvino_static_q5_graph",
            hardware_profiles=("integrated",),
            backend="openvino",
            artifact_format="openvino_graph",
            quantization="Q5_K_M_source_dequantized_f32_constants",
            matryoshka_dim=dim,
            gguf_npu_supported=False,
            verification_requirements=(
                "source_gguf_sha256", "source_tensor_roster_and_dequantization_parity",
                "derived_graph_sha256", "stock_tokenizer_prefix_parity", "matryoshka_slice_norm",
                "openvino_static_shape_compile", "native_npu_device_compiler_verified",
                "no_cpu_gpu_fallback", "fresh_matched_q5_cpu_raw_and_normalized_parity",
                "same_space_retrieval_parity", "runtime_resource_terminal_receipt",
                "local_cache_identity_if_reused",
            ),
            notes="Direct static OpenVINO graph candidate from the same Q5_K_M GGUF, without an ONNX round trip. "
                  "Requires verified learned source constants, supported NPU-only placement and independent parity. "
                  "FP32 describes the graph constants, not the physical accelerator arithmetic. "
                  "Neither native execution nor a compiled graph grants retrieval/index activation.",
        ),
        HardwareExportTarget(
            target_id="onnx_directml_or_vitisai",
            hardware_profiles=("integrated", "low"),
            backend="onnx",
            artifact_format="onnx",
            quantization="fp16/int8",
            matryoshka_dim=dim,
            gguf_npu_supported=False,
            verification_requirements=("onnx_export_parity", "provider_ep_check", "cosine_parity_vs_core>=0.99"),
            notes="Other hardware only, after verified ONNX provider and parity; not the Intel NPU-only notebook fallback. Do not pass GGUF to DirectML/VitisAI.",
        ),
    )


@dataclass(frozen=True)
class ReindexMigrationPlan:
    """Safe, non-destructive plan for migrating a RAG workspace between embedding spaces."""

    workspace: str
    old_embedding_space: str | None
    new_embedding_space: str
    old_dimension: int | None
    new_dimension: int
    old_chunker_version: str | None
    new_chunker_version: str
    old_vector_count: int
    stale_vector_count: int
    requires_reindex: bool
    reasons: tuple[str, ...]
    strategy: str
    preserve_existing_until_swapped: bool
    shadow_workspace: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_embedding_space_migration_plan(
    *,
    workspace: str,
    old_embedding_space: str | None,
    new_embedding_space: str,
    old_dimension: int | None,
    new_dimension: int,
    old_chunker_version: str | None = None,
    new_chunker_version: str = "",
    old_vector_count: int = 0,
    stale_vector_count: int = 0,
) -> ReindexMigrationPlan:
    """Compute a safe shadow-workspace migration plan when embedding space changes.

    Existing index rows are preserved for lexical/old-space search until the
    shadow workspace completes indexing and passes vector-count/dimension checks.
    """
    reasons: list[str] = []
    if old_embedding_space != new_embedding_space:
        reasons.append("embedding_space_changed")
    if old_dimension is not None and old_dimension != new_dimension:
        reasons.append("embedding_dimension_changed")
    if old_chunker_version and new_chunker_version and old_chunker_version != new_chunker_version:
        reasons.append("chunker_version_changed")
    if stale_vector_count > 0:
        reasons.append("stale_vectors_present")

    requires_reindex = bool(reasons) and (old_vector_count > 0 or stale_vector_count > 0)
    suffix = hashlib.sha256(f"{workspace}:{new_embedding_space}:{new_dimension}".encode("utf-8")).hexdigest()[:12]
    shadow_workspace = f"{workspace}__reindex_{suffix}"
    return ReindexMigrationPlan(
        workspace=workspace,
        old_embedding_space=old_embedding_space,
        new_embedding_space=new_embedding_space,
        old_dimension=old_dimension,
        new_dimension=new_dimension,
        old_chunker_version=old_chunker_version,
        new_chunker_version=new_chunker_version,
        old_vector_count=max(0, int(old_vector_count)),
        stale_vector_count=max(0, int(stale_vector_count)),
        requires_reindex=requires_reindex,
        reasons=tuple(reasons),
        strategy="shadow_build_then_atomic_swap" if requires_reindex else "reuse_existing_index",
        preserve_existing_until_swapped=True,
        shadow_workspace=shadow_workspace,
    )
