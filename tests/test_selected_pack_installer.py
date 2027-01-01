from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from local_ai_hub import selected_pack_installer as install


def _capability(*, driver_floor=580, family="blackwell", **extra):
    value = {
        "platform": "windows", "architecture": "amd64", "backend": "cuda",
        "vendor": "nvidia", "family": family, "driver_min_major": driver_floor,
        "runtime_revision": "a" * 40,
    }
    value.update(extra)
    return value


def _actual(*, driver=590, family="blackwell", **extra):
    value = {
        "platform": "Windows", "architecture": "x64", "backend": "CUDA",
        "vendor": "NVIDIA", "family": family, "driver_major": driver,
        "runtime_revision": "a" * 40,
    }
    value.update(extra)
    return value


def _fake_profile(monkeypatch=None):
    if monkeypatch is not None:
        from dataclasses import replace
        monkeypatch.setitem(install.stock.RUNTIME_MANIFESTS, "cuda",
                            replace(install.stock.RUNTIME_MANIFESTS["cuda"], revision="a" * 40))
    model = b"exact selected model bytes"
    runtime = b"exact runtime bytes"
    runtime_rows = [("llama-server.exe", len(runtime), hashlib.sha256(runtime).hexdigest())]
    return {
        "profile_id": "qwen-cuda-short-q4-dflash2-n7",
        "model": "selected-test-model", "role": "preprocessing", "scope": "file_card",
        "artifacts": [{"filename": "target.gguf", "size_bytes": len(model),
                       "sha256": hashlib.sha256(model).hexdigest()},
                      {"filename": "draft.gguf", "size_bytes": len(runtime),
                       "sha256": hashlib.sha256(runtime).hexdigest()}],
        "runtime": {"runtime_artifact_sha256": install.stock._digest(runtime_rows),
                    "executable_sha256": hashlib.sha256(runtime).hexdigest(), "version": "test-runtime",
                    "accelerator": "cuda", "revision": "a" * 40},
        "runtime_files": runtime_rows,
        "route_settings": {"context_length": 4096, "spec_type": "dflash2"},
        "execution": {"exclusive_admission_required": True},
    }, {"target.gguf": model, "draft.gguf": runtime, "llama-server.exe": runtime}


def _pack(monkeypatch):
    profile, _ = _fake_profile(monkeypatch)
    monkeypatch.setattr(install.stock, "_profile", lambda _profile_id: profile)
    return install.compose_portable_stock_pack(
        "qwen-cuda-short-q4-dflash2-n7", capability=_capability(serial="ignored", node="ignored"),
    )


def test_portable_manifest_ignores_machine_serial_and_node(monkeypatch):
    profile, _ = _fake_profile(monkeypatch)
    monkeypatch.setattr(install.stock, "_profile", lambda _profile_id: profile)
    first = install.compose_portable_stock_pack(
        "qwen-cuda-short-q4-dflash2-n7", capability=_capability(serial="one", node="pc-a"),
    )
    second = install.compose_portable_stock_pack(
        "qwen-cuda-short-q4-dflash2-n7", capability=_capability(serial="two", node="pc-b"),
    )
    assert first.manifest_bytes == second.manifest_bytes
    assert first.capability_id == second.capability_id


@pytest.mark.parametrize("actual", [
    _actual(driver=570), _actual(family="ada"), _actual(platform="linux"),
])
def test_stage_rejects_nonmatching_driver_device_or_runtime(monkeypatch, tmp_path, actual):
    pack = _pack(monkeypatch)
    with pytest.raises(install.PortablePackError, match="portable_capability_mismatch"):
        install.stage_portable_stock_pack(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
            actual_capability=actual, source_locations={}, model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"),
        )


@pytest.mark.parametrize("owner_state", ["active", "unknown"])
def test_stage_hardlinks_exact_files_and_owner_guard_controls_rollback(monkeypatch, tmp_path, owner_state):
    pack = _pack(monkeypatch)
    profile, data = _fake_profile()
    sources = {}
    for name, blob in data.items():
        source = tmp_path / "source" / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(blob)
        kind = "runtime" if name == "llama-server.exe" else "model"
        sources[f"{kind}:{name}"] = str(source)
    models, runtime = tmp_path / "central-models", tmp_path / "runtime"
    receipt = install.stage_portable_stock_pack(
        pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
        actual_capability=_actual(), source_locations=sources,
        model_root=str(models), runtime_root=str(runtime), prior_active_revision="revision-before-stage",
    )
    assert len(receipt.members) == 3
    assert all(row.created for row in receipt.members)
    assert receipt.prior_active_revision == "revision-before-stage"
    receipt_raw, receipt_sha = install.serialize_stage_receipt(receipt)
    receipt = install.parse_stage_receipt(receipt_raw, expected_sha256=receipt_sha)

    current_owner_state = owner_state

    def owner_idle():
        return current_owner_state == "idle"

    with pytest.raises(install.PortablePackError, match="portable_rollback_owner_not_idle"):
        install.rollback_portable_stage(receipt, model_root=str(models), runtime_root=str(runtime),
                                        owner_idle=owner_idle)
    assert all(Path(row.destination).exists() for row in receipt.members)
    current_owner_state = "idle"
    removed = install.rollback_portable_stage(
        receipt, model_root=str(models), runtime_root=str(runtime), owner_idle=owner_idle,
    )
    assert len(removed) == 3
    assert not any(path.is_file() for root in (models, runtime) for path in root.rglob("*"))


def test_stage_reuses_exact_destination_and_never_overwrites_collision(monkeypatch, tmp_path):
    pack = _pack(monkeypatch)
    _, data = _fake_profile()
    sources = {}
    models, runtime = tmp_path / "central-models", tmp_path / "runtime"
    models.mkdir()
    runtime.mkdir()
    model_closure = install._artifact_closure_root(
        models, [(m.name, m.size_bytes, m.sha256) for m in pack.members if m.kind == "model"],
    )
    model_closure.mkdir(parents=True)
    for name, blob in data.items():
        source = tmp_path / "source" / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(blob)
        kind = "runtime" if name == "llama-server.exe" else "model"
        sources[f"{kind}:{name}"] = str(source)
        destination_root = runtime if kind == "runtime" else model_closure
        if name == "target.gguf":
            (destination_root / name).write_bytes(blob)
    receipt = install.stage_portable_stock_pack(
        pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
        actual_capability=_actual(), source_locations=sources,
        model_root=str(models), runtime_root=str(runtime),
    )
    assert any(not row.created and row.destination.endswith("target.gguf") for row in receipt.members)
    assert len(install.rollback_portable_stage(
        receipt, model_root=str(models), runtime_root=str(runtime), owner_idle=lambda: True,
    )) == 2
    assert (model_closure / "target.gguf").read_bytes() == data["target.gguf"]

    (model_closure / "target.gguf").write_bytes(b"operator-owned different file")
    with pytest.raises(install.PortablePackError, match="portable_destination_collision"):
        install.stage_portable_stock_pack(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
            actual_capability=_actual(), source_locations=sources,
            model_root=str(models), runtime_root=str(runtime),
        )
    assert (model_closure / "target.gguf").read_bytes() == b"operator-owned different file"


def test_stage_rejects_corrupt_source_before_writing(monkeypatch, tmp_path):
    pack = _pack(monkeypatch)
    _, data = _fake_profile()
    source = tmp_path / "source" / "target.gguf"
    source.parent.mkdir(parents=True)
    source.write_bytes(data["target.gguf"] + b"corrupt")
    runtime_source = tmp_path / "source" / "llama-server.exe"
    runtime_source.write_bytes(data["llama-server.exe"])
    draft_source = tmp_path / "source" / "draft.gguf"
    draft_source.write_bytes(data["draft.gguf"])
    sources = {"model:target.gguf": str(source), "model:draft.gguf": str(draft_source),
               "runtime:llama-server.exe": str(runtime_source)}
    with pytest.raises(install.PortablePackError, match="portable_source_digest_mismatch"):
        install.stage_portable_stock_pack(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
            actual_capability=_actual(), source_locations=sources,
            model_root=str(tmp_path / "models"), runtime_root=str(tmp_path / "runtime"),
        )
    assert not (tmp_path / "models").exists()


def test_builtin_portable_targets_are_versioned_and_arc_stays_stage_only():
    for profile_id in (
        "nomic-cuda-batch64-t2", "nomic-notebook-cpu-batch8-t4",
        "qwen-cuda-short-q4-dflash2-n7", "qwen-cuda-long-q4-dflash2-n7",
        "qwen-vision-nvfp4-b13584-cuda",
        "gemma-cpu-short-4k",
    ):
        pack = install.compose_portable_stock_pack(profile_id)
        assert pack.manifest_sha256 == hashlib.sha256(pack.manifest_bytes).hexdigest()
        assert b"hub-selected-stock-portable-pack/1" in pack.manifest_bytes
        assert b'"external_distribution_allowed":false' in pack.manifest_bytes
    arc_pack = install.compose_portable_stock_pack("gemma-notebook-arc-ov-16384")
    assert b'"resource_evidence":{"activation_allowed":false,"state":"owner_qualification_required"}' in arc_pack.manifest_bytes


def test_qwen9b_vision_manifest_binds_runtime_revision_and_reads_exact_legacy():
    import json

    profile_id = "qwen-vision-nvfp4-b13584-cuda"
    pack = install.compose_portable_stock_pack(profile_id)
    value = json.loads(pack.manifest_bytes)
    assert value["runtime_revision"] == value["capability"]["runtime_revision"]
    assert install._read_manifest(pack.manifest_bytes, pack.manifest_sha256, profile_id) == pack

    value["runtime_revision"] = None
    legacy = install._canonical(value)
    digest = hashlib.sha256(legacy).hexdigest()
    restored = install._read_manifest(legacy, digest, profile_id)
    assert restored.manifest_bytes == legacy and restored.manifest_sha256 == digest
    value["execution"].pop("native_specialist_quality")
    published = install._canonical(value)
    published_digest = "3c77068d9a87d7c20bc2d5a4fb2ffb705af6d36418c63010084110791ebd9138"
    assert hashlib.sha256(published).hexdigest() == published_digest
    assert install._read_manifest(published, published_digest, profile_id).manifest_bytes == published
    value["route_settings"]["context_length"] = 1
    tampered = install._canonical(value)
    with pytest.raises(install.PortablePackError):
        install._read_manifest(tampered, hashlib.sha256(tampered).hexdigest(), profile_id)


def test_qwen9b_vision_pack_keeps_exact_pair_and_managed_route():
    pack = install.compose_portable_stock_pack("qwen-vision-nvfp4-b13584-cuda")
    manifest = pack.manifest_bytes
    assert b"Qwen3.5-9B-NVFP4.gguf" in manifest
    assert b"Qwen3.5-9B.mmproj.gguf" in manifest
    assert b"high-qwen35-nvfp4-vision" in manifest
    assert b'"role":"vision"' in manifest
    assert b'"context_length":8192' in manifest
    assert b'"cache_type_k":"q4_0"' in manifest
    assert b'"fallback_to_ollama":false' in manifest
    assert b'"allow_cpu_fallback":false' in manifest
    assert b'"runtime_closure_sha256":"231a45f2918c34a5d6b767777a300350d9b70766391a11b917200d8410b6709d"' in manifest
    assert b'"external_distribution_allowed":false' in manifest


@pytest.mark.parametrize(("backend", "vendor", "platform", "arch", "family"), [
    ("rocm", "amd", "linux", "x86_64", "gfx1100"),
    ("metal", "apple", "macos", "aarch64", "apple-m3"),
])
def test_portable_accelerator_uses_declared_inventory_without_runtime_claim(
        monkeypatch, backend, vendor, platform, arch, family):
    target = {"platform": platform, "architecture": arch, "backend": backend, "vendor": vendor,
              "family": family, "driver_min_major": None, "runtime_revision": "a" * 40}
    assert install._normalize_capability(target) == target
    monkeypatch.setattr(install, "portable_capability_for_profile", lambda _: target)
    hardware = {"platform": platform, "arch": arch,
                "gpus": [{"backend": backend, "vendor": vendor, "family": family}]}
    actual = install.normalize_host_capability("synthetic", hardware)
    assert install._capability_matches(target, actual)
    assert install._normalize_actual_capability(actual) == actual
    hardware["gpus"][0]["family"] = "different"
    with pytest.raises(install.PortablePackError, match="accelerator_capability_unavailable"):
        install.normalize_host_capability("synthetic", hardware)
    with pytest.raises(install.PortablePackError, match="accelerator_capability_invalid"):
        install._normalize_capability({**target, "vendor": "unknown"})
    with pytest.raises(install.PortablePackError, match="actual_capability_invalid"):
        install._normalize_actual_capability({**actual, "driver_major": 123})


@pytest.mark.parametrize("compute_cap", [11, 13, 99, float("nan"), float("inf"), "12", None])
def test_normalized_host_capability_never_guesses_future_cuda_family(compute_cap):
    hardware = {"platform": "win32", "arch": "AMD64", "gpus": [
        {"vendor": "nvidia", "backend": "cuda", "compute_cap": compute_cap, "driver": "591.44"},
    ]}
    with pytest.raises(install.PortablePackError, match="portable_cuda_capability_unavailable"):
        install.normalize_host_capability("qwen-cuda-short-q4-dflash2-n7", hardware)


def test_normalized_host_capability_uses_profile_runtime_and_no_machine_ids():
    hardware = {
        "platform": "win32", "arch": "AMD64", "serial": "machine-one", "node": "adam-pc",
        "gpus": [{"vendor": "nvidia", "backend": "cuda", "name": "RTX test",
                  "compute_cap": 12.0, "driver": "591.44", "vram_mb": 16303}],
    }
    current = install.normalize_host_capability("qwen-cuda-short-q4-dflash2-n7", hardware)
    assert current == {"platform": "windows", "architecture": "x86_64", "backend": "cuda",
                       "vendor": "nvidia", "family": "blackwell", "driver_major": 591}
    target = install.portable_capability_for_profile("qwen-cuda-short-q4-dflash2-n7")
    assert install._capability_matches(target, current)
    hardware["gpus"][0]["driver"] = "570.65"
    assert not install._capability_matches(
        target, install.normalize_host_capability("qwen-cuda-short-q4-dflash2-n7", hardware),
    )


def test_recipe_discovery_plan_is_machine_readable_deduplicated_and_never_activates():
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub import selected_stock_packs as stock

    candidates = install.selected_stock_recipe_candidates("preprocessing")
    expected_ids = [
        "qwen-cuda-short-q4-dflash2-n7", "qwen-cuda-long-q4-dflash2-n7",
        "gemma-notebook-arc-ov-4096", "gemma-notebook-arc-ov-16384", "gemma-cpu-short-4k",
    ]
    assert [row["id"] for row in candidates] == expected_ids
    by_id = {row["id"]: row for row in candidates}
    assert all(row["qualification_status"] == "candidate" for row in candidates)
    assert all(row["activation_authorized"] is False and row["production_qualified"] is False
               for row in candidates)
    short = by_id["qwen-cuda-short-q4-dflash2-n7"]
    long = by_id["qwen-cuda-long-q4-dflash2-n7"]
    cpu = by_id["gemma-cpu-short-4k"]
    assert short["experiment_options"]
    assert all(option["requires_approval"] is True and option["expected_gain"] == 0
               for option in short["experiment_options"])
    assert long["experiment_options"] == []
    assert cpu["experiment_options"]
    assert all(option["requires_approval"] is True and option["expected_gain"] == 0
               for option in cpu["experiment_options"])
    assert short["qualification_baseline_priority"] < long["qualification_baseline_priority"]
    assert short["model_identity"]["sha256"] == short["recipe"]["model_sha256"]
    assert short["runtime_identity"]["version"] == short["backend_id"].split(":")[1]
    assert short["runtime_identity"]["closure_sha256"] == install.stock._profile(
        short["id"],
    )["runtime"]["runtime_artifact_sha256"]
    assert all(
        row["runtime_distribution_manifest"]["schema"] == stock.RUNTIME_DISTRIBUTION_SCHEMA
        for row in candidates
    )
    assert candidates[0]["runtime_distribution_manifest"]["sources"][0]["filename"] == (
        "llama-b13584-bin-win-cuda-13.5-x64.zip"
    )
    plan = build_recipe_discovery_response({
        "candidate_catalog": "selected_stock_models", "role": "preprocessing",
        "hardware": {"capabilities": {"cuda": True}, "available_resources": {"ram_gib": 16, "vram_gib": 12}},
    })
    assert plan["baseline"] is None
    assert {row["candidate_id"] for row in plan["rejected_candidates"]} == {row["id"] for row in candidates}
    assert plan["execution"]["performed"] is False


def test_stock_candidate_identity_matches_recipe_experiment_store_identity():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity

    candidate = install.selected_stock_recipe_candidates("embedding")[1]
    suite = {
        "max_experiments": 2,
        "suite_id": "embedding-heldout-v1",
        "data_sha256": "c" * 64,
        "seed": 13,
        "methodology": {"id": "quality-latency-v1"},
    }
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {}, "available_resources": {"ram_gib": 16},
                  "static_capabilities": {"os": "windows", "architecture": "amd64"}},
        candidates=[candidate], role="embedding", benchmark_suite=suite,
    )
    expected = canonical_experiment_identity(candidate, {
        "role": "embedding",
        "workload": {"suite_id": suite["suite_id"], "data_sha256": suite["data_sha256"]},
        "seed": suite["seed"], "methodology": suite["methodology"],
        "config": candidate["recipe"],
    })

    assert plan["benchmark"]["schedule"][0]["experiment_id"] == expected
    assert plan["benchmark"]["schedule"][0]["experiment_identity_type"] == "recipe_experiment_store_v1"
    assert plan["benchmark"]["schedule"][0]["candidate_id"] == candidate["id"]


def test_recipe_discovery_exposes_vision_profile_with_partial_evidence_only():
    candidates = install.selected_stock_recipe_candidates("vision")

    assert [row["id"] for row in candidates] == ["qwen-vision-nvfp4-b13584-cuda"]
    candidate = candidates[0]
    assert candidate["model_id"].startswith("qwen3.5:9b-nvfp4-vision@sha256:")
    assert candidate["profile_selection_state"] == "candidate_partial_quality_gap"
    assert candidate["historical_evidence_scope"] == "managed_red_cold_warm_and_5_visual_cases_partial_not_qualified"
    assert candidate["production_qualified"] is False
    assert candidate["activation_authorized"] is False
    assert candidate["experiment_options"] == []
    assert candidate["model_identity"] == {
        "id": "prithivMLmods/Qwen3.5-9B-NVFP4-GGUF",
        "revision": "f8f2233aa6e1710b3823c9329d42a5b124c46ff3",
        "sha256": "11708c51bf221d834fc88dda2ff4e86332829b114e85be9dd723892bf71b67db",
    }


def test_pack_member_roster_includes_the_exact_runtime_executable_for_every_profile():
    for profile_id in install.stock.RECIPE_MANIFESTS:
        profile = install.stock._profile(profile_id)
        members = install._profile_members(profile)
        executables = [item for item in members if item.kind == "runtime" and item.name == "llama-server.exe"]
        assert len(executables) == 1
        assert executables[0].size_bytes == install.stock.RUNTIME_EXECUTABLE_SIZE_BYTES
        assert executables[0].sha256 == profile["runtime"]["executable_sha256"]


@pytest.mark.parametrize("override", [
    {"platform": "linux"},
    {"architecture": "aarch64"},
    {"backend": "cpu", "vendor": "cpu", "family": "x86_64", "driver_min_major": None},
    {"backend": "openvino", "vendor": "intel", "family": "arc", "driver_min_major": None},
    {"family": "ada"},
    {"runtime_revision": "a" * 40},
    {"driver_min_major": 579},
])
def test_portable_stock_pack_cannot_relabel_exact_cuda_closure(override):
    profile_id = "qwen-cuda-short-q4-dflash2-n7"
    target = install.portable_capability_for_profile(profile_id)
    with pytest.raises(install.PortablePackError, match="portable_profile_capability_mismatch"):
        install.compose_portable_stock_pack(profile_id, capability={**target, **override})


def test_portable_stock_pack_accepts_equal_or_stricter_driver_without_relabeling():
    profile_id = "nomic-cuda-batch64-t2"
    target = install.portable_capability_for_profile(profile_id)
    default = install.compose_portable_stock_pack(profile_id)
    same = install.compose_portable_stock_pack(profile_id, capability={**target, "serial": "ignored"})
    assert same.manifest_bytes == default.manifest_bytes
    stronger = install.compose_portable_stock_pack(
        profile_id, capability={**target, "driver_min_major": target["driver_min_major"] + 1}
    )
    assert stronger.capability_id != default.capability_id
    assert install._read_manifest(stronger.manifest_bytes, stronger.manifest_sha256, profile_id) == stronger
    actual = {key: value for key, value in target.items() if key != "driver_min_major"}
    assert not install._capability_matches(
        {**target, "driver_min_major": target["driver_min_major"] + 1},
        {**actual, "driver_major": target["driver_min_major"]},
    )


def test_explicit_capability_does_not_qualify_unqualified_arc_runtime():
    profile_id = "gemma-notebook-arc-ov-16384"
    capability = install.portable_capability_for_profile(profile_id)
    pack = install.compose_portable_stock_pack(profile_id, capability=capability)
    assert b'"resource_evidence":{"activation_allowed":false,"state":"owner_qualification_required"}' in pack.manifest_bytes


def test_portable_cpu_recipe_cannot_be_relabelled_as_cuda():
    profile_id = "nomic-notebook-cpu-batch8-t4"
    target = install.portable_capability_for_profile(profile_id)
    with pytest.raises(install.PortablePackError, match="portable_profile_capability_mismatch"):
        install.compose_portable_stock_pack(profile_id, capability={
            **target, "backend": "cuda", "vendor": "nvidia", "family": "blackwell", "driver_min_major": 580,
        })


def test_stage_rejects_old_mislabelled_capability_manifest_before_file_work(tmp_path):
    import json

    profile_id = "qwen-cuda-short-q4-dflash2-n7"
    default = install.compose_portable_stock_pack(profile_id)
    value = json.loads(default.manifest_bytes)
    value["capability"].update(platform="linux", backend="cpu", vendor="cpu",
                               family="x86_64", driver_min_major=None)
    raw = install._canonical(value)
    with pytest.raises(install.PortablePackError, match="portable_profile_capability_mismatch"):
        install.stage_portable_stock_pack(
            raw, expected_sha256=hashlib.sha256(raw).hexdigest(), profile_id=profile_id,
            actual_capability={"platform": "linux", "architecture": "x86_64", "backend": "cpu",
                               "vendor": "cpu", "family": "x86_64", "driver_major": None},
            source_locations={}, model_root=str(tmp_path / "models"), runtime_root=str(tmp_path / "runtime"),
        )
    assert not (tmp_path / "models").exists()
    assert not (tmp_path / "runtime").exists()


def test_stage_failure_after_first_link_removes_only_new_links(monkeypatch, tmp_path):
    pack = _pack(monkeypatch)
    _, data = _fake_profile()
    sources = {}
    for name, blob in data.items():
        source = tmp_path / "source" / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(blob)
        kind = "runtime" if name == "llama-server.exe" else "model"
        sources[f"{kind}:{name}"] = str(source)

    models, runtime = tmp_path / "central-models", tmp_path / "runtime"
    models.mkdir()
    runtime.mkdir()
    preexisting = models / "target.gguf"
    preexisting.write_bytes(data["target.gguf"])

    original_link = install.os.link
    attempted_destinations = []

    def fail_second_link(source, destination):
        attempted_destinations.append(Path(destination))
        if len(attempted_destinations) == 2:
            raise OSError("injected second hardlink failure")
        return original_link(source, destination)

    monkeypatch.setattr(install.os, "link", fail_second_link)
    with pytest.raises(OSError, match="injected second hardlink failure"):
        install.stage_portable_stock_pack(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
            actual_capability=_actual(), source_locations=sources,
            model_root=str(models), runtime_root=str(runtime),
        )

    assert len(attempted_destinations) == 2
    assert all(not path.exists() for path in attempted_destinations)
    assert preexisting.read_bytes() == data["target.gguf"]


def test_posix_executable_is_private_verified_and_never_overwrites(tmp_path):
    source = tmp_path / "cas"
    source.write_bytes(b"runtime")
    destination = tmp_path / "llama-server"
    digest = hashlib.sha256(b"runtime").hexdigest()
    original_mode = source.stat().st_mode
    install._stage_posix_executable(source, destination, 7, digest)
    assert destination.read_bytes() == b"runtime"
    assert not destination.samefile(source)
    assert source.stat().st_mode == original_mode
    if install.os.name == "posix":
        assert destination.stat().st_mode & 0o111
    with pytest.raises(FileExistsError):
        install._stage_posix_executable(source, destination, 7, digest)
    assert destination.read_bytes() == b"runtime"
    assert not list(tmp_path.glob(".runtime-stage-*"))


def test_posix_executable_rejects_changed_bytes_without_publishing(tmp_path):
    source = tmp_path / "cas"
    source.write_bytes(b"changed")
    destination = tmp_path / "llama-server"
    with pytest.raises(install.PortablePackError, match="digest_mismatch"):
        install._stage_posix_executable(source, destination, 7, "0" * 64)
    assert not destination.exists()
    assert not list(tmp_path.glob(".runtime-stage-*"))


def test_posix_stage_uses_pinned_executable_and_rolls_back(tmp_path, monkeypatch):
    import json
    import os
    from types import SimpleNamespace

    class PosixOps:
        name = "posix"
        executable = True

        def __getattr__(self, name):
            return getattr(os, name)

        def access(self, *_args):
            return self.executable

    ops = PosixOps()
    monkeypatch.setattr(install, "os", ops)
    source = tmp_path / "llama-server"
    source.write_bytes(b"runtime")
    digest = hashlib.sha256(b"runtime").hexdigest()
    member = install.PackMember("runtime", source.name, 7, digest)
    capability = {"platform": "linux", "architecture": "x86_64", "runtime_revision": "a" * 40}
    raw = json.dumps({"capability": capability}).encode()
    pack = install.PortableStockPack("b" * 64, "test-profile", "c" * 64, (member,), {}, raw)
    monkeypatch.setattr(install, "_read_manifest", lambda *_args: pack)
    monkeypatch.setattr(install, "_capability_matches", lambda *_args: True)
    monkeypatch.setattr(install, "portable_capability_for_profile", lambda *_args: capability)
    monkeypatch.setitem(install.stock.RECIPE_MANIFESTS, "test-profile", SimpleNamespace(runtime_id="test"))
    monkeypatch.setitem(install.stock.RUNTIME_MANIFESTS, "test", SimpleNamespace(executable_sha256=digest))
    kwargs = dict(expected_sha256="b" * 64, profile_id="test-profile", actual_capability=capability,
                  source_locations={"runtime:llama-server": str(source)},
                  model_root=str(tmp_path / "models"), runtime_root=str(tmp_path / "runtime"))
    receipt = install.stage_portable_stock_pack(raw, **kwargs)
    destination = Path(receipt.members[0].destination)
    assert destination.read_bytes() == source.read_bytes()
    assert not destination.samefile(source)
    ops.executable = False
    with pytest.raises(install.PortablePackError, match="executable_permission_missing"):
        install.stage_portable_stock_pack(raw, **kwargs)
    install.rollback_portable_stage(receipt, model_root=kwargs["model_root"],
                                    runtime_root=kwargs["runtime_root"], owner_idle=lambda: True)
    assert not destination.exists()
    assert source.read_bytes() == b"runtime"


def test_runtime_updates_stage_side_by_side_and_rollback_independently(tmp_path, monkeypatch):
    from dataclasses import replace

    profile, data = _fake_profile(monkeypatch)
    monkeypatch.setattr(install.stock, "_profile", lambda _id: profile)
    models, runtime = tmp_path / "models", tmp_path / "runtime"

    def stage(version, blobs):
        pack = install.compose_portable_stock_pack("qwen-cuda-short-q4-dflash2-n7", capability=_capability())
        sources = {}
        for name, blob in blobs.items():
            source = tmp_path / version / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(blob)
            kind = "runtime" if name == "llama-server.exe" else "model"
            sources[f"{kind}:{name}"] = str(source)
        return install.stage_portable_stock_pack(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
            actual_capability=_actual(), source_locations=sources,
            model_root=str(models), runtime_root=str(runtime),
        )

    first = stage("first", data)
    updated_bytes = b"new runtime closure"
    digest = hashlib.sha256(updated_bytes).hexdigest()
    rows = [("llama-server.exe", len(updated_bytes), digest)]
    profile["runtime_files"] = rows
    profile["runtime"]["executable_sha256"] = digest
    profile["runtime"]["runtime_artifact_sha256"] = install.stock._digest(rows)
    second = stage("second", {**data, "llama-server.exe": updated_bytes})
    first_exe = Path(next(row.destination for row in first.members if row.kind == "runtime"))
    second_exe = Path(next(row.destination for row in second.members if row.kind == "runtime"))
    assert first_exe != second_exe
    assert first_exe.read_bytes() == data["llama-server.exe"]
    assert second_exe.read_bytes() == updated_bytes
    install.rollback_portable_stage(second, model_root=str(models), runtime_root=str(runtime), owner_idle=lambda: True)
    assert first_exe.exists() and not second_exe.exists()

    # Receipts written before closure directories remain rollback-compatible.
    legacy_exe = runtime / "llama-server.exe"
    legacy_exe.write_bytes(first_exe.read_bytes())
    legacy_members = tuple(replace(row, destination=str(legacy_exe)) if row.kind == "runtime" else row
                           for row in first.members)
    legacy = replace(first, members=legacy_members)
    body = {key: value for key, value in install._stage_receipt_body(legacy).items() if key != "schema"}
    legacy = replace(legacy, stage_id=hashlib.sha256(install._canonical(body)).hexdigest())
    install.rollback_portable_stage(legacy, model_root=str(models), runtime_root=str(runtime), owner_idle=lambda: True)
    assert first_exe.exists() and not legacy_exe.exists()


def test_model_updates_preserve_previous_closure_and_reuse_runtime(tmp_path, monkeypatch):
    from dataclasses import replace

    profile, blobs = _fake_profile(monkeypatch)
    monkeypatch.setattr(install.stock, "_profile", lambda _id: profile)
    models, runtime = tmp_path / "models", tmp_path / "runtime"

    def stage(version, files):
        pack = install.compose_portable_stock_pack("qwen-cuda-short-q4-dflash2-n7", capability=_capability())
        sources = {}
        for name, blob in files.items():
            source = tmp_path / version / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(blob)
            kind = "runtime" if name == "llama-server.exe" else "model"
            sources[f"{kind}:{name}"] = str(source)
        return install.stage_portable_stock_pack(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
            actual_capability=_actual(), source_locations=sources,
            model_root=str(models), runtime_root=str(runtime),
        )

    first = stage("first", blobs)
    new_bytes = b"updated model weights"
    profile["artifacts"][0].update(size_bytes=len(new_bytes), sha256=hashlib.sha256(new_bytes).hexdigest())
    second = stage("second", {**blobs, "target.gguf": new_bytes})
    first_model = Path(next(row.destination for row in first.members if row.destination.endswith("target.gguf")))
    second_model = Path(next(row.destination for row in second.members if row.destination.endswith("target.gguf")))
    assert first_model != second_model
    assert first_model.read_bytes() == blobs["target.gguf"] and second_model.read_bytes() == new_bytes
    assert all(not row.created for row in second.members if row.kind == "runtime")
    install.rollback_portable_stage(second, model_root=str(models), runtime_root=str(runtime), owner_idle=lambda: True)
    assert first_model.exists() and not second_model.exists()

    legacy_model = models / "target.gguf"
    legacy_model.write_bytes(first_model.read_bytes())
    rows = tuple(replace(row, destination=str(legacy_model), created=True)
                 if row.destination == str(first_model) else replace(row, created=False) for row in first.members)
    legacy = replace(first, members=rows)
    body = {key: value for key, value in install._stage_receipt_body(legacy).items() if key != "schema"}
    legacy = replace(legacy, stage_id=hashlib.sha256(install._canonical(body)).hexdigest())
    install.rollback_portable_stage(legacy, model_root=str(models), runtime_root=str(runtime), owner_idle=lambda: True)
    assert first_model.exists() and not legacy_model.exists()
