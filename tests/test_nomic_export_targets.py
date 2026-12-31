"""Nomic direct OpenVINO export recipe metadata, with no model or device."""
from dataclasses import FrozenInstanceError

import pytest

from local_ai_hub.nomic_contract import ExperimentalHardwareExportTarget, per_hardware_export_matrix
from tools.model_training.train_nomic_v2_moe import build_training_manifest


def test_direct_openvino_graph_is_distinct_candidate_and_not_gguf_npu_route():
    targets = {target.target_id: target for target in per_hardware_export_matrix()}
    assert set(targets) == {"checkpoint_core_pytorch", "cuda_gguf_q5_k_m",
        "cpu_gguf_q5_k_m", "intel_npu_openvino_ir", "intel_npu_openvino_static_q5_graph",
        "onnx_directml_or_vitisai"}
    graph = targets["intel_npu_openvino_static_q5_graph"]
    assert isinstance(graph, ExperimentalHardwareExportTarget)
    assert graph.hardware_profiles == ("integrated",)
    assert graph.backend == "openvino" and graph.artifact_format == "openvino_graph"
    assert graph.matryoshka_dim == 256 and graph.gguf_npu_supported is False
    assert graph.candidate_only is True and graph.activation_allowed is False
    assert {"source_gguf_sha256", "source_tensor_roster_and_dequantization_parity",
        "derived_graph_sha256", "stock_tokenizer_prefix_parity", "matryoshka_slice_norm",
        "openvino_static_shape_compile", "native_npu_device_compiler_verified", "no_cpu_gpu_fallback",
        "fresh_matched_q5_cpu_raw_and_normalized_parity", "same_space_retrieval_parity",
        "runtime_resource_terminal_receipt", "local_cache_identity_if_reused"} == set(graph.verification_requirements)
    assert "onnx_export_parity" not in graph.verification_requirements
    assert "onnx_export_parity" in targets["intel_npu_openvino_ir"].verification_requirements
    assert targets["cpu_gguf_q5_k_m"].artifact_format == targets["cuda_gguf_q5_k_m"].artifact_format == "gguf"
    assert targets["cpu_gguf_q5_k_m"].hardware_profiles == ("cpu", "integrated", "low", "balanced")
    assert all(target.gguf_npu_supported is False for target in targets.values())
    assert all("vulkan" not in target.backend.casefold() for target in targets.values())
    with pytest.raises(FrozenInstanceError):
        graph.activation_allowed = True


def test_training_manifest_preserves_existing_recipe_shape_and_marks_graph_experiment():
    for dim in (128, 256, 768):
        manifest = build_training_manifest(deploy_dim=dim, matryoshka_dims=(128, 256, 768))
        targets = {row["target_id"]: row for row in manifest["export_targets"]}
        new = targets.pop("intel_npu_openvino_static_q5_graph")
        assert new["candidate_only"] is True and new["activation_allowed"] is False
        assert new["matryoshka_dim"] == dim
        # The existing five serialized recipes keep their historic schema.
        assert len(targets) == 5
        assert all("candidate_only" not in row and "activation_allowed" not in row
                   for row in targets.values())
        assert all(row["matryoshka_dim"] == dim for row in targets.values())
        assert manifest["base_dimension"] == 768 and manifest["deploy_dimension"] == dim
        assert manifest["task_prefixes"] == {"query": "search_query: ", "document": "search_document: "}


def test_training_manifest_binds_exact_optional_base_revision():
    revision = "a" * 40
    manifest = build_training_manifest(base_model_revision=revision)

    assert manifest["base_model_revision"] == revision
    assert manifest["manifest_sha256"]
    assert build_training_manifest()["base_model_revision"] is None
    with pytest.raises(ValueError, match="exact 40-character lowercase commit SHA"):
        build_training_manifest(base_model_revision="mutable-main")
