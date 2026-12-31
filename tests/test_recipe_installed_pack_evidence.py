import hashlib
from pathlib import Path

import pytest

from local_ai_hub import recipe_installed_pack_evidence as evidence
from local_ai_hub import selected_pack_installer as packs


@pytest.fixture
def staged(tmp_path, monkeypatch):
    model_root, runtime_root = tmp_path / "model", tmp_path / "runtime"
    model_root.mkdir()
    runtime_root.mkdir()
    model, runtime = model_root / "model.gguf", runtime_root / "server.exe"
    model.write_bytes(b"model")
    runtime.write_bytes(b"runtime")
    members = tuple(
        packs.PackMember(kind, path.name, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        for kind, path in (("model", model), ("runtime", runtime))
    )
    manifest_hash = "a" * 64
    pack = packs.PortableStockPack(manifest_hash, "profile", "capability", members, {}, b"manifest")
    candidate = {
        "id": "profile", "roles": ["embedding"], "source_profile_id": "profile",
        "model_identity": {"id": "model", "revision": "rev", "sha256": members[0].sha256},
        "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
        "recipe": {"threads": 4}, "capability_predicates": {"requires": []},
    }
    monkeypatch.setattr(packs, "_read_manifest", lambda raw, digest, profile: pack)
    monkeypatch.setattr(packs, "selected_stock_recipe_candidates", lambda role: [candidate])
    rows = tuple(packs.StagedMember(m.kind, str(path), str(path), m.size_bytes, m.sha256, False)
                 for m, path in zip(members, (model, runtime)))
    receipt = packs.PortableStageReceipt(packs.PORTABLE_SCHEMA, "", manifest_hash, "capability", "profile", rows)
    body = packs._stage_receipt_body(receipt)
    stage_id = hashlib.sha256(packs._canonical({k: v for k, v in body.items() if k != "schema"})).hexdigest()
    receipt = packs.PortableStageReceipt(packs.PORTABLE_SCHEMA, stage_id, manifest_hash, "capability", "profile", rows)
    raw, digest = packs.serialize_stage_receipt(receipt)
    args = dict(receipt_sha256=digest, manifest_bytes=b"manifest",
                model_root=str(model_root), runtime_root=str(runtime_root))
    return candidate, raw, args, model


@pytest.mark.parametrize("role", ["embedding", "preprocessing"])
def test_real_catalog_manifest_binds_candidate_and_entire_roster(tmp_path, monkeypatch, role):
    candidates = packs.selected_stock_recipe_candidates(role)
    candidate = (next(c for c in candidates if c["id"] == "gemma-cpu-short-4k")
                 if role == "preprocessing" else candidates[0])
    pack = packs.compose_portable_stock_pack(candidate["source_profile_id"])
    roots = {kind: tmp_path / kind for kind in ("model", "runtime")}
    for root in roots.values():
        root.mkdir()
    rows = []
    observed = {}
    for member in pack.members:
        path = roots[member.kind] / member.name
        path.touch()
        observed[path] = (member.size_bytes, member.sha256)
        rows.append(packs.StagedMember(member.kind, str(path), str(path),
                                       member.size_bytes, member.sha256, False))
    monkeypatch.setattr(packs, "_observe_file", lambda path: observed[path])
    receipt = packs.PortableStageReceipt(packs.PORTABLE_SCHEMA, "", pack.manifest_sha256,
                                         pack.capability_id, pack.profile_id, tuple(rows))
    body = packs._stage_receipt_body(receipt)
    stage_id = hashlib.sha256(packs._canonical({k: v for k, v in body.items() if k != "schema"})).hexdigest()
    receipt = packs.PortableStageReceipt(packs.PORTABLE_SCHEMA, stage_id, pack.manifest_sha256,
                                         pack.capability_id, pack.profile_id, tuple(rows))
    raw, digest = packs.serialize_stage_receipt(receipt)
    result = evidence.verify_recipe_pack(candidate, raw, receipt_sha256=digest, manifest_bytes=pack.manifest_bytes,
                                         model_root=str(roots["model"]), runtime_root=str(roots["runtime"]))
    assert result["verified_members"] == len(pack.members)
    assert result["runtime_identity"] == candidate["runtime_identity"]
    if role == "preprocessing":
        variant = next(o["parameters"] for o in candidate["experiment_options"]
                       if set(o["parameters"]) == {"threads"})
        projected = {**candidate, "recipe": {**candidate["recipe"], **variant}}
        result = evidence.verify_recipe_pack(projected, raw, receipt_sha256=digest,
            manifest_bytes=pack.manifest_bytes, model_root=str(roots["model"]), runtime_root=str(roots["runtime"]))
        assert result["recipe_variant"] == variant
        assert result["activation_verified"] is False
        with pytest.raises(packs.PortablePackError, match="candidate_mismatch"):
            evidence.verify_recipe_pack({**projected, "recipe": {**projected["recipe"], "threads": 999}}, raw,
                receipt_sha256=digest, manifest_bytes=pack.manifest_bytes,
                model_root=str(roots["model"]), runtime_root=str(roots["runtime"]))


def test_staged_files_are_verified_without_runtime_admission(staged):
    candidate, raw, args, _ = staged
    result = evidence.verify_recipe_pack(candidate, raw, **args)
    assert result["verified_members"] == 2
    assert result["runtime_admitted"] is False
    assert result["activation_verified"] is False


def test_corrupt_file_and_changed_candidate_are_rejected(staged):
    candidate, raw, args, model = staged
    with pytest.raises(packs.PortablePackError, match="candidate_mismatch"):
        evidence.verify_recipe_pack({**candidate, "recipe": {"threads": 8}}, raw, **args)
    model.write_bytes(b"wrong")
    with pytest.raises(packs.PortablePackError, match="digest_mismatch"):
        evidence.verify_recipe_pack(candidate, raw, **args)


def test_receipt_and_roots_are_checked(staged, tmp_path):
    candidate, raw, args, _ = staged
    with pytest.raises(packs.PortablePackError, match="receipt_invalid"):
        evidence.verify_recipe_pack(candidate, raw, **{**args, "receipt_sha256": "0" * 64})
    with pytest.raises(packs.PortablePackError, match="roster_mismatch"):
        evidence.verify_recipe_pack(candidate, raw, **{**args, "model_root": str(tmp_path)})
