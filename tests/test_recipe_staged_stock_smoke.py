from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_staged_stock_smoke as smoke
from local_ai_hub.recipe_cpu_smoke_admission import CpuStockSmokeAdmission


def test_staged_smoke_binds_verified_pack_and_keeps_activation_disabled(tmp_path, monkeypatch):
    current = lambda: True
    gate = CpuStockSmokeAdmission(scheduler=object(), profile_id="p", manifest_sha256="a" * 64,
        required_memory_bytes=1024, cpu_threads=1, authority_current=current)
    plan = {"plan_sha256": "b" * 64, "profile_id": "p", "manifest_sha256": "a" * 64,
            "qualified_version": "c" * 64}
    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation", lambda *a, **k: {
        "plan": plan, "hardware_evidence": {"static_capabilities": {"architecture": "amd64"}}})
    monkeypatch.setattr(smoke, "selected_stock_recipe_candidates", lambda role: [
        {"id": "p", "source_profile_id": "p"}])
    monkeypatch.setattr(smoke, "compose_portable_stock_pack", lambda _: SimpleNamespace(
        manifest_sha256="a" * 64, manifest_bytes=b"manifest"))
    monkeypatch.setattr(smoke, "_read_evidence", lambda *a: b"stage")
    monkeypatch.setattr(smoke, "verify_recipe_pack", lambda *a, **k: {
        "verified_members": 2, "profile_id": "p", "manifest_sha256": "a" * 64,
        "stage_receipt_sha256": "d" * 64})
    monkeypatch.setattr(smoke, "parse_stage_receipt", lambda *a, **k: "stage")
    calls = []
    def native(stage, timeout, **kwargs):
        calls.append((stage, timeout, kwargs))
        return {"status": "passed", "profile_id": "p", "manifest_sha256": "a" * 64,
                "health_checked": True, "model_identity_checked": True, "process_started": True,
                "process_terminated": True, "physical_qualification": False,
                "closure_sha256": "1" * 64, "runtime_executable_sha256": "2" * 64}
    monkeypatch.setattr(smoke, "smoke_staged_qualified_stock_pack", native)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(smoke, "_key", lambda *a, **k: key)
    evidence = []
    monkeypatch.setattr(smoke, "_record_evidence", lambda *a: evidence.append(a))
    args = dict(expected_plan_sha256="b" * 64, stage_receipt_sha256="d" * 64,
                model_root=tmp_path, runtime_root=tmp_path, authority_current=current,
                smoke_authorized=True, cpu_admission=gate)
    result = smoke.run_staged_stock_smoke(tmp_path, "embedding", **args)
    assert result["status"] == "native_smoke_passed"
    assert not result["physical_qualification"] and not result["activation_authorized"]
    assert calls[0][0] == "stage" and calls[0][2]["cpu_admission"] is gate
    assert evidence[0][1] == "smoke" and b'"verified_members":2' in evidence[0][2]
    import hashlib
    raw = evidence[0][2]
    assert hashlib.sha256(raw).hexdigest() == result["smoke_receipt_sha256"]
    monkeypatch.setattr(smoke, "_read_evidence", lambda *a: raw)
    hardware = {"static_capabilities": {"architecture": "amd64"}}
    body = smoke.verify_staged_stock_smoke(tmp_path, result["smoke_receipt_sha256"], plan=plan,
        role="embedding", stage_receipt_sha256="d" * 64, hardware=hardware)
    assert body["native_smoke"]["status"] == "passed"
    for overrides in ({"role": "vision"}, {"stage_receipt_sha256": "e" * 64},
                      {"hardware": {"static_capabilities": {"architecture": "arm64"}}}):
        with pytest.raises(ValueError, match="evidence_invalid"):
            smoke.verify_staged_stock_smoke(tmp_path, result["smoke_receipt_sha256"],
                **{**dict(plan=plan, role="embedding", stage_receipt_sha256="d" * 64,
                          hardware=hardware), **overrides})
    monkeypatch.setattr(smoke, "_read_evidence", lambda *a: raw.replace(b'"embedding"', b'"vision"'))
    with pytest.raises(ValueError, match="evidence_invalid"):
        smoke.verify_staged_stock_smoke(tmp_path, result["smoke_receipt_sha256"], plan=plan,
            role="vision", stage_receipt_sha256="d" * 64, hardware=hardware)
    with pytest.raises(ValueError, match="plan_changed"):
        smoke.run_staged_stock_smoke(tmp_path, "embedding", **{**args, "expected_plan_sha256": "e" * 64})
    assert len(calls) == 1


def test_smoke_requires_matching_live_host_authority_before_planning(tmp_path, monkeypatch):
    current = lambda: True
    gate = CpuStockSmokeAdmission(scheduler=object(), profile_id="p", manifest_sha256="a" * 64,
        required_memory_bytes=1024, cpu_threads=1, authority_current=current)
    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation",
                        lambda *a, **k: pytest.fail("must reject before planning"))
    args = dict(expected_plan_sha256="b" * 64, stage_receipt_sha256="d" * 64,
                model_root=tmp_path, runtime_root=tmp_path, authority_current=current,
                smoke_authorized=True, cpu_admission=gate)
    for override in ({"smoke_authorized": False}, {"authority_current": lambda: False},
                     {"authority_current": lambda: True}, {"timeout_seconds": 121},
                     {"cpu_admission": None}):
        with pytest.raises(ValueError):
            smoke.run_staged_stock_smoke(tmp_path, "vision", **{**args, **override})


@pytest.mark.parametrize("bad", [{"process_terminated": False}, {"manifest_sha256": "e" * 64},
                                  {"physical_qualification": True}, {"status": "failed"}])
def test_unconfirmed_native_result_is_never_recorded(tmp_path, monkeypatch, bad):
    current = lambda: True
    gate = CpuStockSmokeAdmission(scheduler=object(), profile_id="p", manifest_sha256="a" * 64,
        required_memory_bytes=1024, cpu_threads=1, authority_current=current)
    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation", lambda *a, **k: {"plan": {
        "plan_sha256": "b" * 64, "profile_id": "p", "manifest_sha256": "a" * 64}})
    monkeypatch.setattr(smoke, "selected_stock_recipe_candidates", lambda _: [{"source_profile_id": "p"}])
    monkeypatch.setattr(smoke, "compose_portable_stock_pack", lambda _: SimpleNamespace(
        manifest_sha256="a" * 64, manifest_bytes=b"manifest"))
    monkeypatch.setattr(smoke, "_read_evidence", lambda *a: b"stage")
    monkeypatch.setattr(smoke, "verify_recipe_pack", lambda *a, **k: {})
    monkeypatch.setattr(smoke, "parse_stage_receipt", lambda *a, **k: "stage")
    result = {"status": "passed", "profile_id": "p", "manifest_sha256": "a" * 64,
              "health_checked": True, "model_identity_checked": True, "process_started": True,
              "process_terminated": True, "physical_qualification": False, **bad}
    monkeypatch.setattr(smoke, "smoke_staged_qualified_stock_pack", lambda *a, **k: result)
    monkeypatch.setattr(smoke, "_record_evidence", lambda *a: pytest.fail("must not record"))
    with pytest.raises(ValueError, match="result_invalid"):
        smoke.run_staged_stock_smoke(tmp_path, "vision", expected_plan_sha256="b" * 64,
            stage_receipt_sha256="d" * 64, model_root=tmp_path, runtime_root=tmp_path,
            authority_current=current, smoke_authorized=True, cpu_admission=gate)
