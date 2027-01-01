"""Typed stock model, runtime and recipe manifest composition contracts."""

import pytest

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


def test_discovery_projects_new_recipe_manifests_without_a_second_roster(monkeypatch):
    from dataclasses import replace
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates, PortablePackError

    original = stock.RECIPE_MANIFESTS["gemma-cpu-short-4k"]
    added = replace(original, profile_id="gemma-cpu-test-profile")
    monkeypatch.setitem(stock.RECIPE_MANIFESTS, added.profile_id, added)
    rows = selected_stock_recipe_candidates(added.role)
    assert rows[-1]["id"] == rows[-1]["source_profile_id"] == added.profile_id
    assert rows[-1]["recipe"] == stock._profile(added.profile_id)["route_settings"]
    assert rows[-1]["qualification_status"] == "candidate"
    assert rows[-1]["activation_authorized"] is False
    assert added.profile_id not in {row["id"] for row in selected_stock_recipe_candidates("embedding")}
    with pytest.raises(PortablePackError, match="recipe_discovery_role_invalid"):
        selected_stock_recipe_candidates("unknown")


def test_runtime_target_and_revision_are_composed_from_manifest(monkeypatch):
    from dataclasses import replace
    from local_ai_hub import selected_pack_installer as install

    base = stock.RUNTIME_MANIFESTS["cpu"]
    target = {"platform": "macos", "architecture": "aarch64", "backend": "cpu",
              "vendor": "cpu", "family": "aarch64", "driver_min_major": None}
    runtime = replace(base, runtime_id="fixture-cpu-arm", platform="macos-arm64",
                      revision="a" * 40, executable_sha256="b" * 64, portable_target=target)
    recipe_id = "gemma-cpu-short-4k"
    monkeypatch.setitem(stock.RUNTIME_MANIFESTS, "fixture-cpu-arm", runtime)
    monkeypatch.setitem(stock.RECIPE_MANIFESTS, recipe_id,
                        replace(stock.RECIPE_MANIFESTS[recipe_id], runtime_id="fixture-cpu-arm"))
    assert runtime.compose()[0]["revision"] == "a" * 40
    assert runtime.distribution_manifest()["platform"] == "macos-arm64"
    actual_target = install.portable_capability_for_profile(recipe_id)
    assert actual_target == {**target, "runtime_revision": "a" * 40}
    actual = install.normalize_host_capability(recipe_id, {"platform": "Darwin", "arch": "arm64"})
    assert install._capability_matches(actual_target, actual)
    assert not install._capability_matches(actual_target, {**actual, "architecture": "x86_64"})
    monkeypatch.setitem(stock.RUNTIME_MANIFESTS, "fixture-cpu-arm",
                        replace(runtime, platform="linux-arm64"))
    with pytest.raises(install.PortablePackError, match="platform_mismatch"):
        install.portable_capability_for_profile(recipe_id)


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
    assert [item["repository"] for item in vision_artifacts] == [
        "prithivMLmods/Qwen3.5-9B-NVFP4-GGUF", "prithivMLmods/Qwen3.5-9B-NVFP4-GGUF",
    ]
    assert [item["revision"] for item in vision_artifacts] == [
        "f8f2233aa6e1710b3823c9329d42a5b124c46ff3", "f8f2233aa6e1710b3823c9329d42a5b124c46ff3",
    ]
    assert [(item["size_bytes"], item["sha256"]) for item in vision_artifacts] == [
        (8462014912, "11708c51bf221d834fc88dda2ff4e86332829b114e85be9dd723892bf71b67db"),
        (921705024, "1da0e186a2b9fc9bb27915d49cbe9c2a347ce597062db3951880eaec95174e3d"),
    ]
    qwen_artifacts = stock.MODEL_MANIFESTS[stock.QWEN].artifacts_factory()
    assert qwen_artifacts[0]["repository"] == "ggml-org/Qwen3.5-4B-GGUF"
    assert qwen_artifacts[0]["revision"] == "8d43d974efc48399cb58957ad49c8b26bf5a109c"
    assert qwen_artifacts[1]["repository"] == "oneiron-dev/Qwen3.5-4B-DFlash2-GGUF"
    assert qwen_artifacts[1]["revision"] == "5253639948c42e6aeae90ed58914635125b26ff4"
    assert qwen_artifacts[1]["size_bytes"] == 464893600
    assert qwen_artifacts[1]["sha256"] == "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636"


def test_windows_runtime_sources_are_release_attested_and_content_pinned():
    expected = {
        "cuda": {
            "llama-b13584-bin-win-cuda-13.5-x64.zip": "3517d60026fdd97df5e972770d32ac14096fe00934a475dadf09d3ad52d573cd",
            "cudart-llama-bin-win-cuda-13.5-x64.zip": "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
        },
        "cpu": {
            "llama-b13584-bin-win-sycl-x64.zip": "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915",
        },
        "openvino": {
            "llama-b13584-bin-win-openvino-2026.5.1-x64.zip": "5d952b023b9f03030643062541679775d8dcc770d2e147106dc75f9590489ccb",
        },
    }
    for runtime_id, expected_sources in expected.items():
        runtime_manifest = stock.RUNTIME_MANIFESTS[runtime_id]
        runtime, _files = runtime_manifest.compose()
        distribution = runtime_manifest.distribution_manifest()
        sources = distribution["sources"]
        assert distribution["schema"] == stock.RUNTIME_DISTRIBUTION_SCHEMA
        assert distribution["runtime_id"] == runtime_manifest.runtime_id
        assert distribution["platform"] == "windows-amd64"
        assert "distribution_sources" not in runtime
        assert {item["filename"]: item["sha256"] for item in sources} == expected_sources
        for item in sources:
            assert item["size_bytes"] > 0
            assert item["source_revision"] == stock.RUNTIME_REVISION
            assert item["source_url"].startswith(
                "https://github.com/ggml-org/llama.cpp/releases/download/b13584/"
            )
            assert item["attestation_url"] == "https://github.com/ggml-org/llama.cpp/attestations/84819664"
