from types import SimpleNamespace
import json
import subprocess
import sys

import pytest

from local_ai_hub import recipe_stock_staging as staging
from local_ai_hub.selected_pack_installer import PortablePackError


def test_staging_revalidates_exact_selection_policy_before_writes(tmp_path, monkeypatch):
    policy = {"priority": ["speed"], "quality_floor": 0.9}
    seen = {}

    def select(state, role, **kwargs):
        seen.update(kwargs)
        return {"plan": {"plan_sha256": "a" * 64, "install_eligibility_status": "eligible",
                          "runtime_qualification_status": "not_established", "runtime_ready": False},
                "hardware_evidence": {}}

    monkeypatch.setattr(staging, "plan_local_qualified_stock_installation", select)
    monkeypatch.setattr(staging, "compose_portable_stock_pack",
                        lambda *_: pytest.fail("staging must not start for a changed plan"))
    with pytest.raises(PortablePackError, match="plan_changed"):
        staging.stage_local_qualified_stock_recipe(
            tmp_path, "embedding", expected_plan_sha256="b" * 64,
            artifact_store_root=tmp_path / "store", model_root=tmp_path / "models",
            runtime_root=tmp_path / "runtime", staging_authorized=True, selection_policy=policy,
        )
    assert seen["selection_policy"] == policy


def test_cli_staging_forwards_selection_policy(tmp_path, monkeypatch, capsys):
    from tools import recipe_discovery

    seen = {}
    monkeypatch.setattr(staging, "stage_local_qualified_stock_recipe",
                        lambda *a, **kw: seen.update(kw) or {"status": "staged_pending_smoke"})
    policy = {"priority": ["speed"], "quality_floor": 0.9}
    request = {"role": "embedding", "expected_plan_sha256": "b" * 64, "selection_policy": policy,
               "artifact_store_root": str(tmp_path / "store"), "model_root": str(tmp_path / "models"),
               "runtime_root": str(tmp_path / "runtime")}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    assert recipe_discovery.main(["--stage-qualified-install", str(path), "--state-dir", str(tmp_path)]) == 0
    assert seen["selection_policy"] == policy and seen["staging_authorized"] is False
    assert json.loads(capsys.readouterr().out)["status"] == "staged_pending_smoke"


def test_staging_rechecks_plan_and_records_only_pending_evidence(tmp_path, monkeypatch):
    plan = {"profile_id": "fixture", "manifest_sha256": "a" * 64,
            "plan_sha256": "b" * 64, "qualified_version": "c" * 64,
            "install_eligibility_status": "eligible",
            "runtime_qualification_status": "not_established", "runtime_ready": False,
            "actual_capability": {"backend": "cpu"}}
    hardware = {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}
    monkeypatch.setattr(staging, "plan_local_qualified_stock_installation",
                        lambda *_a, **_kw: {"plan": plan, "hardware_evidence": hardware,
                                            "hardware_ceiling": {"ram_mib": 8192, "vram_mib": 16384, "vram_gib": 16}})
    monkeypatch.setattr(staging, "compose_portable_stock_pack", lambda _: SimpleNamespace(
        profile_id="fixture", manifest_sha256="a" * 64, manifest_bytes=b"manifest"))
    monkeypatch.setattr(staging, "ManagedArtifactStore", lambda path: path)
    calls = []
    monkeypatch.setattr(staging, "ensure_qualified_recipe_local", lambda *a, **kw: None)

    def install(raw, **kwargs):
        calls.append(kwargs)
        assert kwargs["qualification_hardware"]["available_resources"] == {"ram_mib": 8192, "vram_mib": 16384, "vram_gib": 16}
        assert raw == b"manifest" and kwargs["stage_only"] is True
        assert kwargs.get("activation_authorized", False) is False
        assert kwargs["register"] is None and kwargs["activate"] is None
        return "stage"

    monkeypatch.setattr(staging, "install_managed_stock_pack_from_store", install)
    monkeypatch.setattr(staging, "serialize_stage_receipt", lambda _: (b"stage", "d" * 64))
    records = []
    monkeypatch.setattr(staging, "_record_evidence", lambda *args: records.append(args))
    args = dict(expected_plan_sha256="b" * 64, artifact_store_root=tmp_path / "store",
                model_root=tmp_path / "models", runtime_root=tmp_path / "runtime")
    with pytest.raises(PortablePackError, match="authorization_required"):
        staging.stage_local_qualified_stock_recipe(tmp_path, "preprocessing", **args, staging_authorized=False)
    with pytest.raises(PortablePackError, match="plan_changed"):
        staging.stage_local_qualified_stock_recipe(tmp_path, "preprocessing",
            **{**args, "expected_plan_sha256": "e" * 64}, staging_authorized=True)
    assert not calls and not records
    result = staging.stage_local_qualified_stock_recipe(tmp_path, "preprocessing", **args, staging_authorized=True)
    assert result["status"] == "staged_pending_smoke" and not result["runtime_active"]
    assert result["install_eligibility_status"] == "eligible"
    assert result["runtime_qualification_status"] == "not_established"
    assert result["runtime_ready"] is False
    assert not result["smoke_performed"] and not result["activation_authorized"]
    assert records == [(tmp_path, "stage", b"stage", "d" * 64)]


def test_staging_materializes_trusted_bundle_before_install(tmp_path, monkeypatch):
    from local_ai_hub import recipe_qualification_signatures as signatures

    source, state = tmp_path / "source", tmp_path / "state"
    source.mkdir()
    state.mkdir()
    canonical = lambda obj: json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    review = {"schema": "hub-nomic-recipe-review/1", "status": "eligible_for_review",
              "activation_authorized": False, "observation_sha256": ["a" * 64]}
    import hashlib
    review["review_sha256"] = hashlib.sha256(canonical(review)).hexdigest()
    body = {"schema_version": 1, "candidate_id": "fixture", "qualification_status": "qualified",
            "qualification_review": review, "benchmark_evidence": [{"receipt_sha256": "a" * 64}]}
    version = hashlib.sha256(canonical(body)).hexdigest()
    record = {**body, "version": version}
    signatures.sign_recipe_record(source, record)
    signature = json.loads((source / "recipe-signing" / "receipts" / (version + ".json")).read_text())
    bundle = {"schema": "hub-signed-recipe-bundle/1", "record": record, "signature": signature}
    key = signature["public_key"]
    monkeypatch.setattr(signatures, "bundled_signed_recipes", lambda **_kw: [bundle])
    plan = {"profile_id": "fixture", "manifest_sha256": "a" * 64, "plan_sha256": "b" * 64,
            "qualified_version": version, "actual_capability": {},
            "install_eligibility_status": "eligible",
            "runtime_qualification_status": "not_established", "runtime_ready": False}
    monkeypatch.setattr(staging, "plan_local_qualified_stock_installation", lambda *_a, **_kw: {
        "plan": plan, "hardware_evidence": {}, "hardware_ceiling": {}})
    monkeypatch.setattr(staging, "compose_portable_stock_pack", lambda _: SimpleNamespace(
        profile_id="fixture", manifest_sha256="a" * 64, manifest_bytes=b"fixture"))
    monkeypatch.setattr(staging, "ManagedArtifactStore", lambda path: path)
    calls = []

    def install(_raw, **_kwargs):
        assert signatures.verify_recipe_record(state, record, trusted_public_keys=(key,))
        calls.append(True)
        return "stage"

    monkeypatch.setattr(staging, "install_managed_stock_pack_from_store", install)
    monkeypatch.setattr(staging, "serialize_stage_receipt", lambda _: (b"stage", "c" * 64))
    monkeypatch.setattr(staging, "_record_evidence", lambda *_a: None)
    args = dict(expected_plan_sha256="b" * 64, artifact_store_root=tmp_path / "store",
                model_root=tmp_path / "models", runtime_root=tmp_path / "runtime", staging_authorized=True)
    with pytest.raises(ValueError, match="untrusted"):
        staging.stage_local_qualified_stock_recipe(state, "embedding", **args, trusted_public_keys=("wrong",))
    assert not calls
    assert staging.stage_local_qualified_stock_recipe(state, "embedding", **args,
                                                      trusted_public_keys=(key,))["status"] == "staged_pending_smoke"
    assert calls == [True]


def test_cli_requires_explicit_staging_authorization(tmp_path):
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"role": "preprocessing", "expected_plan_sha256": "a" * 64,
        "artifact_store_root": str(tmp_path / "store"), "model_root": str(tmp_path / "models"),
        "runtime_root": str(tmp_path / "runtime")}), encoding="utf-8")
    result = subprocess.run([sys.executable, "tools/recipe_discovery.py", "--stage-qualified-install",
        str(request), "--state-dir", str(tmp_path / "state")], capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and "qualified_staging_authorization_required" in result.stderr
    assert not (tmp_path / "store").exists() and not (tmp_path / "models").exists()


def test_staging_receipt_failure_preserves_stage_for_recovery(tmp_path, monkeypatch):
    plan = {"profile_id": "fixture", "manifest_sha256": "a" * 64,
            "plan_sha256": "b" * 64, "qualified_version": "c" * 64, "actual_capability": {},
            "install_eligibility_status": "eligible",
            "runtime_qualification_status": "not_established", "runtime_ready": False}
    monkeypatch.setattr(staging, "plan_local_qualified_stock_installation", lambda *_a, **_kw: {
        "plan": plan, "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 1024**3}},
        "hardware_ceiling": {"ram_mib": 1024}})
    monkeypatch.setattr(staging, "compose_portable_stock_pack", lambda _: SimpleNamespace(
        profile_id="fixture", manifest_sha256="a" * 64, manifest_bytes=b"manifest"))
    monkeypatch.setattr(staging, "ManagedArtifactStore", lambda path: path)
    monkeypatch.setattr(staging, "ensure_qualified_recipe_local", lambda *a, **kw: None)
    monkeypatch.setattr(staging, "install_managed_stock_pack_from_store", lambda *_a, **_kw: "stage")
    monkeypatch.setattr(staging, "serialize_stage_receipt", lambda _: (b"stage", "d" * 64))
    def fail(*_args):
        raise OSError("disk")
    monkeypatch.setattr(staging, "_record_evidence", fail)
    with pytest.raises(staging.QualifiedStageReceiptUnconfirmed) as error:
        staging.stage_local_qualified_stock_recipe(tmp_path, "preprocessing", expected_plan_sha256="b" * 64,
            artifact_store_root=tmp_path / "store", model_root=tmp_path / "models",
            runtime_root=tmp_path / "runtime", staging_authorized=True)
    assert error.value.receipt == "stage"
