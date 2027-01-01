from dataclasses import replace

import pytest

from local_ai_hub import recipe_stock_activation as activation
from local_ai_hub import selected_pack_installer as packs
from local_ai_hub.nomic_candidate_measurements import nomic_cpu_capability_fingerprint
from local_ai_hub.nomic_contract import nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.nomic_retrieval_config import (
    NOMIC_CPU_PROFILE, NOMIC_CPU_RECEIPT_SCHEMA, NOMIC_CPU_RUNTIME_ROSTER_SHA, nomic_cpu_runtime_fingerprint,
)


def test_settings_write_and_exact_rollback_are_revision_fenced(tmp_path, monkeypatch):
    from local_ai_hub import config

    path = tmp_path / "config.toml"
    path.write_text("# fixture base\n", encoding="utf-8")
    target = config.runtime_override_path(path)
    original = b'# preserved formatting\n[local_ai_hub]\nconfig_schema_version = 1\n[models]\nembedding_sha256 = "old"\n'
    target.write_bytes(original)

    def load(_path, *, include_runtime_overrides=True, **_kwargs):
        base = {"models": {"embedding": "base"}}
        if include_runtime_overrides:
            overrides, _ = config.runtime_override_snapshot(path)
            return config.deep_merge(base, overrides)
        return base

    def project(*, config_revision, config, **_kwargs):
        return {"projection_sha256": "a" * 64, "remove_model_keys": ["embedding_sha256"],
                "desired_sections": {"models": {"embedding": "qualified"},
                                     "nomic_cpu_retrieval": {"enabled": True}}}

    monkeypatch.setattr(config, "load_config", load)
    monkeypatch.setattr(activation, "project_qualified_nomic_cpu_config", project)
    monkeypatch.setattr(activation, "nomic_cpu_owner_config", lambda _config: {})
    with pytest.raises(ValueError, match="authorization_required"):
        activation.apply_qualified_nomic_cpu_config(
            path, expected_projection_sha256="a" * 64, settings_write_authorized=False,
        )
    receipt = activation.apply_qualified_nomic_cpu_config(
        path, expected_projection_sha256="a" * 64, settings_write_authorized=True,
    )
    assert receipt["runtime_active"] is False
    assert b"embedding_sha256" not in target.read_bytes()
    assert activation.rollback_qualified_nomic_cpu_config(
        path, receipt, expected_receipt_sha256=receipt["receipt_sha256"], rollback_authorized=True,
    ) == receipt["previous_revision"]
    assert target.read_bytes() == original
    config.save_runtime_overrides(path, {"other": {"changed": True}})
    with pytest.raises(config.RuntimeOverrideConflict):
        activation.rollback_qualified_nomic_cpu_config(
            path, receipt, expected_receipt_sha256=receipt["receipt_sha256"], rollback_authorized=True,
        )


@pytest.fixture
def inputs(monkeypatch, tmp_path):
    profile = activation.stock._profile(activation._PROFILE)
    pack = packs.compose_portable_stock_pack(activation._PROFILE)
    stage = packs.PortableStageReceipt(
        packs.PORTABLE_SCHEMA, "", pack.manifest_sha256, pack.capability_id, pack.profile_id,
        tuple(packs.StagedMember(m.kind, "source", str(
            activation.PureWindowsPath("C:/AI/models/nomic" if m.kind == "model" else "C:/AI/runtime") / m.name
        ), m.size_bytes, m.sha256, False) for m in pack.members),
    )
    body = packs._stage_receipt_body(stage)
    stage = replace(stage, stage_id=activation._digest({k: v for k, v in body.items() if k != "schema"}))
    _, stage_sha = packs.serialize_stage_receipt(stage)
    install = packs.ManagedInstallReceipt(
        packs.MANAGED_INSTALL_SCHEMA, "", stage_sha, pack.manifest_sha256, pack.profile_id,
        {"model_id": "m", "runtime_id": "r", "recipe_id": "p"}, None, "revision",
        {"status": "passed"},
    )
    install = replace(install, install_id=activation._digest(packs._managed_receipt_body(install)))
    modules = sorted(
        [{"filename": activation.PureWindowsPath(m.destination).name, "sha256": m.sha256}
         for m in stage.members if m.kind == "runtime"], key=lambda m: m["filename"].casefold(),
    )
    closure = activation._digest(modules)
    manifest = "b" * 64
    runtime = profile["runtime"]
    build = runtime["revision"][:8]
    fingerprint = nomic_cpu_runtime_fingerprint(runtime["executable_sha256"], build, closure, manifest)
    caps = {"arch": "amd64", "isa_features": ["avx2"], "logical_cores": 4,
            "physical_ram_bytes": 32 * 1024 ** 3,
            "runtime_manifest_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA, "model_sha256": NOMIC_Q5_SHA256}
    receipt = {"schema": NOMIC_CPU_RECEIPT_SCHEMA, "receipt_id": "receipt",
               "model_digest": NOMIC_Q5_SHA256, "engine_sha256": runtime["executable_sha256"],
               "build": build, "loaded_modules": modules, "runtime_closure_sha256": closure,
               "runtime_manifest_sha256": manifest, "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
               "runtime_fingerprint": fingerprint, "host_fingerprint": "c" * 64,
               "cpu_capabilities_sha256": nomic_cpu_capability_fingerprint(caps),
               "owner_pid": 123, "process_generation": "d" * 32, "launch_receipt_id": "launch",
               "capacity_lease_receipt_id": "lease", "cleanup_receipt_id": "cleanup",
               "backend": "llama_cpp", "device": "cpu", "profile": dict(NOMIC_CPU_PROFILE),
               "dimension": 256, "normalized": True, "input_protocol": nomic_input_protocol_id(256),
               "owner_started": True, "cleanup_confirmed": True}
    plan = {"plan_sha256": "a" * 64, "profile_id": pack.profile_id,
            "manifest_sha256": pack.manifest_sha256,
            "actual_capability": {"platform": "windows", "architecture": "x86_64", "backend": "cpu"}}
    monkeypatch.setattr(activation, "plan_qualified_stock_installation", lambda *a, **kw: plan)
    return dict(config={"server": {"state_dir": "C:/state"}, "models": {}, "llama_cpp": {"port": 1234}},
                config_revision="e" * 64, state_dir=tmp_path, hardware={}, hardware_ceiling={},
                actual_capabilities=[], trusted_public_keys=(), expected_plan_sha256="a" * 64,
                stage_receipt=stage, install_receipt=install, cpu_runtime_receipt=receipt,
                cpu_capabilities=caps, expected_host_fingerprint="c" * 64,
                expected_runtime_manifest_sha256=manifest, url="http://127.0.0.1:19091")


def test_projection_is_pending_and_does_not_mutate(inputs):
    result = activation.project_qualified_nomic_cpu_config(**inputs)
    assert result["status"] == "pending_activation"
    assert result["runtime_active"] is False
    assert result["activation_authorized"] is False
    assert result["expected_config_revision"] == inputs["config_revision"]
    assert result["desired_sections"]["nomic_cpu_retrieval"]["host_fingerprint"] == "c" * 64
    assert inputs["config"]["models"] == {}
    assert activation.project_qualified_nomic_cpu_config(**inputs) == result


def test_projection_rejects_unapplied_qualified_variant(inputs, monkeypatch):
    original = activation.plan_qualified_stock_installation
    def variant(*args, **kwargs):
        plan = original(*args, **kwargs)
        recipe = dict(activation.stock._profile(activation._PROFILE)["route_settings"])
        return {**plan, "recipe": {**recipe, "threads": 2}}
    monkeypatch.setattr(activation, "plan_qualified_stock_installation", variant)
    with pytest.raises(ValueError, match="recipe_variant_unsupported"):
        activation.project_qualified_nomic_cpu_config(**inputs)


@pytest.mark.parametrize("change", ["host", "manifest", "plan", "capabilities", "stage", "cuda", "url"])
def test_mismatched_evidence_fails_closed(inputs, change):
    if change == "host":
        inputs["expected_host_fingerprint"] = "f" * 64
    elif change == "manifest":
        inputs["expected_runtime_manifest_sha256"] = "f" * 64
    elif change == "plan":
        inputs["expected_plan_sha256"] = "f" * 64
    elif change == "capabilities":
        inputs["cpu_capabilities"]["isa_features"].append("fma")
    elif change == "stage":
        inputs["stage_receipt"] = replace(inputs["stage_receipt"], stage_id="f" * 64)
    elif change == "cuda":
        inputs["config"]["nomic_retrieval"] = {"enabled": True, "model_dir": "C:/m", "url": "http://127.0.0.1:19092"}
    else:
        inputs["url"] = "http://localhost:19091"
    with pytest.raises(ValueError):
        activation.project_qualified_nomic_cpu_config(**inputs)
