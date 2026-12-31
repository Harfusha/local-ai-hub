from dataclasses import replace
import hashlib
import json

import pytest

from local_ai_hub import recipe_preprocessing_install_evidence as binding
from local_ai_hub import recipe_stock_installation as installation
from local_ai_hub import selected_pack_installer as packs


def test_install_binding_checks_smoked_variant_and_all_files(tmp_path, monkeypatch):
    base = next(c for c in packs.selected_stock_recipe_candidates("preprocessing")
                if c["id"] == "gemma-cpu-short-4k")
    candidate = {**base, "recipe": {**base["recipe"], "threads": 2}}
    pack = packs.compose_portable_stock_pack(base["id"])
    roots = {kind: tmp_path / kind for kind in ("model", "runtime")}
    for root in roots.values():
        root.mkdir()
    members, observed = [], {}
    for member in pack.members:
        path = roots[member.kind] / member.name
        path.touch()
        observed[path] = (member.size_bytes, member.sha256)
        members.append(packs.StagedMember(member.kind, str(path), str(path),
                                          member.size_bytes, member.sha256, False))
    monkeypatch.setattr(packs, "_observe_file", lambda path: observed[path])
    stage = packs.PortableStageReceipt(packs.PORTABLE_SCHEMA, "", pack.manifest_sha256,
                                       pack.capability_id, pack.profile_id, tuple(members))
    body = {k: v for k, v in packs._stage_receipt_body(stage).items() if k != "schema"}
    stage = replace(stage, stage_id=hashlib.sha256(packs._canonical(body)).hexdigest())
    raw, stage_sha = packs.serialize_stage_receipt(stage)
    installation._record_evidence(tmp_path, "stage", raw, stage_sha)
    recipe_sha = hashlib.sha256(json.dumps(candidate["recipe"], sort_keys=True, ensure_ascii=False,
                                            separators=(",", ":")).encode()).hexdigest()
    plan = {"plan_sha256": "a" * 64, "qualified_version": "b" * 64,
            "profile_id": pack.profile_id, "manifest_sha256": pack.manifest_sha256,
            "recipe": candidate["recipe"]}
    monkeypatch.setattr(binding, "plan_qualified_stock_installation", lambda *_a, **_kw: plan)
    monkeypatch.setattr(binding, "qualified_preprocessing_candidates", lambda *_a, **_kw: [candidate])

    def store_install(version):
        receipt = packs.ManagedInstallReceipt(packs.MANAGED_INSTALL_SCHEMA, "", stage_sha,
            pack.manifest_sha256, pack.profile_id, {"model_id": "m", "runtime_id": "r", "recipe_id": "q"},
            None, "active", {"status": "passed", "qualified_version": version, "recipe_sha256": recipe_sha})
        receipt = replace(receipt, install_id=hashlib.sha256(packs._canonical(
            packs._managed_receipt_body(receipt))).hexdigest())
        raw, digest = packs.serialize_managed_install_receipt(receipt)
        installation._record_evidence(tmp_path, "install", raw, digest)
        return digest

    args = dict(hardware={}, hardware_ceiling={}, actual_capabilities=[], expected_plan_sha256="a" * 64)
    result = binding.preprocessing_install_binding(tmp_path, **args, install_receipt_sha256=store_install("b" * 64))
    assert result["recipe"]["threads"] == 2
    assert result["runtime_root"] == str(roots["runtime"])
    assert result["activation_authorized"] is False
    from local_ai_hub import recipe_preprocessing_smoke as smoke
    import base64
    hardware = {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}
    proof = {"schema": "hub-preprocessing-native-smoke/1", "plan_sha256": plan["plan_sha256"],
        "stage_receipt_sha256": stage_sha, "qualified_version": plan["qualified_version"],
        "profile_id": plan["profile_id"], "manifest_sha256": plan["manifest_sha256"],
        "recipe_sha256": recipe_sha, "hardware_sha256": smoke._digest(hardware["static_capabilities"]),
        "experiment_id": "d" * 64, "memory_limit_mib": 4096, "status": "passed",
        "cleanup_confirmed": True, "output_sha256": smoke._digest("OK")}
    signature = base64.b64encode(smoke._key(tmp_path, create=True).sign(smoke._canonical(proof))).decode("ascii")
    signed = smoke._canonical({"body": proof, "signature": signature})
    signed_sha = hashlib.sha256(signed).hexdigest()
    installation._record_evidence(tmp_path, "install", signed, signed_sha)
    signed_binding = binding.preprocessing_install_binding(tmp_path, **{**args, "hardware": hardware},
                                                             install_receipt_sha256=signed_sha)
    assert signed_binding["stage_receipt_sha256"] == stage_sha
    assert signed_binding["smoke_memory_limit_mib"] == 4096
    with pytest.raises(packs.PortablePackError, match="binding_mismatch"):
        binding.preprocessing_install_binding(tmp_path, **args, install_receipt_sha256=store_install("c" * 64))
    monkeypatch.setattr(packs, "_observe_file", lambda _path: (0, "0" * 64))
    with pytest.raises(packs.PortablePackError, match="digest_mismatch"):
        binding.preprocessing_install_binding(tmp_path, **args, install_receipt_sha256=store_install("b" * 64))
