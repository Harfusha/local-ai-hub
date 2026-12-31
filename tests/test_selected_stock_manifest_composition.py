"""Typed stock model, runtime and recipe manifest composition contracts."""

from local_ai_hub import selected_stock_packs as stock


def test_versioned_stock_manifests_compose_every_existing_profile():
    expected_profiles = {
        "qwen-vision-nvfp4-b13584-cuda",
        "nomic-cuda-batch64-t2",
        "nomic-notebook-cpu-batch8-t4",
        "qwen-cuda-short-q4-dflash2-n7",
        "qwen-cuda-long-q4-dflash2-n7",
        "gemma-notebook-arc-ov-4096",
        "gemma-notebook-arc-ov-16384",
        "gemma-cpu-short-4k",
    }

    assert set(stock.RECIPE_MANIFESTS) == expected_profiles
    assert set(stock.MODEL_MANIFESTS) == {stock.NOMIC, stock.QWEN, stock.QWEN_VISION, stock.GEMMA}
    assert set(stock.RUNTIME_MANIFESTS) == {"cpu", "cuda", "openvino"}

    for profile_id, recipe in stock.RECIPE_MANIFESTS.items():
        assert recipe.schema == stock.RECIPE_MANIFEST_SCHEMA
        assert recipe.profile_id == profile_id
        assert recipe.model_id in stock.MODEL_MANIFESTS
        assert recipe.runtime_id in stock.RUNTIME_MANIFESTS
        assert recipe.builder in stock.RECIPE_BUILDERS
        assert stock.MODEL_MANIFESTS[recipe.model_id].schema == stock.MODEL_MANIFEST_SCHEMA
        assert stock.RUNTIME_MANIFESTS[recipe.runtime_id].schema == stock.RUNTIME_MANIFEST_SCHEMA
        profile = stock._profile(profile_id)
        assert profile["model"] == recipe.model_id
        assert profile["runtime"]["accelerator"] == recipe.runtime_id
        assert profile["role"] == recipe.role
        assert profile["selection_state"] == recipe.selection_state
        assert profile["historical_evidence_scope"] == recipe.historical_evidence_scope
        assert profile["historical_receipt_sha256"] == recipe.historical_receipt_sha256
        assert profile["runtime_archive_sha256"] == recipe.runtime_archive_sha256
        assert profile["production_qualified"] is False
        assert profile["activation_allowed"] is False


def test_model_and_runtime_manifests_are_composed_across_recipe_variants():
    assert stock.RECIPE_MANIFESTS["nomic-cuda-batch64-t2"].model_id == stock.RECIPE_MANIFESTS[
        "nomic-notebook-cpu-batch8-t4"].model_id
    assert stock.RECIPE_MANIFESTS["qwen-cuda-short-q4-dflash2-n7"].model_id == stock.RECIPE_MANIFESTS[
        "qwen-cuda-long-q4-dflash2-n7"].model_id
    assert stock.RECIPE_MANIFESTS["gemma-notebook-arc-ov-4096"].model_id == stock.RECIPE_MANIFESTS[
        "gemma-notebook-arc-ov-16384"].model_id == stock.RECIPE_MANIFESTS["gemma-cpu-short-4k"].model_id

    short_runtime, short_files = stock.RUNTIME_MANIFESTS["cuda"].compose()
    long_runtime, long_files = stock.RUNTIME_MANIFESTS["cuda"].compose()
    assert short_runtime == long_runtime
    assert short_files is long_files
    assert stock.RUNTIME_MANIFESTS["cuda"].runtime_id == "llama_cpp-cuda-b13584"


def test_only_verified_nomic_source_is_declared_in_model_manifest():
    nomic_artifact = stock.MODEL_MANIFESTS[stock.NOMIC].artifacts_factory()[0]
    assert nomic_artifact["repository"] == "nomic-ai/nomic-embed-text-v2-moe-GGUF"
    assert nomic_artifact["revision"] == "ffbcf4c99e5d617dda10ec8c0e9f75754b0cbb80"
    assert nomic_artifact["sha256"] == stock.NOMIC_Q5_SHA256
    assert nomic_artifact["filename"] == stock.NOMIC_Q5_FILENAME
    vision_artifacts = stock.MODEL_MANIFESTS[stock.QWEN_VISION].artifacts_factory()
    assert all(item["repository"] is None and item["revision"] is None for item in vision_artifacts)
    qwen_artifacts = stock.MODEL_MANIFESTS[stock.QWEN].artifacts_factory()
    assert qwen_artifacts[0]["repository"] == "ggml-org/Qwen3.5-4B-GGUF"
    assert qwen_artifacts[0]["revision"] == "8d43d974efc48399cb58957ad49c8b26bf5a109c"
    assert qwen_artifacts[1]["repository"] is None and qwen_artifacts[1]["revision"] is None
