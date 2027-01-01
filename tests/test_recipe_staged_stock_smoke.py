from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_staged_stock_smoke as smoke
from local_ai_hub.recipe_cpu_smoke_admission import CpuStockSmokeAdmission


@pytest.mark.parametrize("variant", [False, True])
def test_staged_smoke_binds_verified_pack_and_keeps_activation_disabled(tmp_path, monkeypatch, variant):
    current = lambda: True
    gate = CpuStockSmokeAdmission(scheduler=object(), profile_id="p", manifest_sha256="a" * 64,
        required_memory_bytes=1024, cpu_threads=1, authority_current=current)
    plan = {"plan_sha256": "b" * 64, "profile_id": "p", "manifest_sha256": "a" * 64,
            "qualified_version": "c" * 64}
    if variant:
        plan["recipe"] = {"threads": 1}
    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation", lambda *a, **k: {
        "plan": plan, "hardware_evidence": {"static_capabilities": {"architecture": "amd64"}},
        "hardware_ceiling": {}})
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
    def variant_native(stage, selected_plan, candidate, local, timeout, cpu, gpu, keys):
        assert selected_plan["recipe"] == {"threads": 1}
        return native(stage, timeout, cpu_admission=cpu)
    monkeypatch.setattr(smoke, "_run_variant_smoke", variant_native)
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
    assert body["schema"] == ("hub-staged-stock-smoke/2" if variant else "hub-staged-stock-smoke/1")
    if variant:
        with pytest.raises(ValueError, match="evidence_invalid"):
            smoke.verify_staged_stock_smoke(tmp_path, result["smoke_receipt_sha256"],
                plan={**plan, "recipe": {"threads": 2}}, role="embedding",
                stage_receipt_sha256="d" * 64, hardware=hardware)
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


def test_variant_smoke_uses_exact_qualified_recipe_and_thread_budget(tmp_path, monkeypatch):
    from local_ai_hub import recipe_nomic_publication, recipe_stock_command, recipe_candidate_store
    from local_ai_hub.selected_pack_installer import stock

    plan = {"profile_id": "p", "qualified_version": "v", "plan_sha256": "b" * 64,
            "manifest_sha256": "a" * 64, "actual_capability": {"backend": "cpu"},
            "recipe": {"threads": 2}}
    candidate = {"id": "p"}
    local = {"state_dir": tmp_path, "role": "embedding", "hardware_evidence": {}, "hardware_ceiling": {}}
    stage = SimpleNamespace(members=[SimpleNamespace(kind="runtime", sha256="a" * 64, destination="exe")])
    selected = {"id": "p", "recipe": {"threads": 2}}
    monkeypatch.setattr(recipe_nomic_publication, "owned_qualified_stock_candidates",
                        lambda *a, **k: [selected])
    monkeypatch.setattr(stock, "_profile", lambda _: {"runtime": {"executable_sha256": "a" * 64}})
    monkeypatch.setattr(recipe_candidate_store, "canonical_experiment_identity", lambda c, s: "identity")
    calls = []
    def build(exe, c, spec, identity, **kw):
        calls.append((exe, c, spec, identity, kw))
        return "runner"
    monkeypatch.setattr(recipe_stock_command, "create_recipe_stock_smoke", build)
    gate = CpuStockSmokeAdmission(scheduler=object(), profile_id="p", manifest_sha256="a" * 64,
        required_memory_bytes=1024, cpu_threads=2, authority_current=lambda: True)
    monkeypatch.setattr(gate, "run", lambda runner, stage, timeout: (runner, timeout))
    assert smoke._run_variant_smoke(stage, plan, candidate, local, 30, gate, None, ()) == ("runner", 30)
    assert calls[0][0:2] == ("exe", selected)
    assert calls[0][2]["config"] == plan["recipe"]
    assert calls[0][4]["authorized_experiment_id"] == "identity"
    gate.cpu_threads = 4
    with pytest.raises(ValueError, match="admission_invalid"):
        smoke._run_variant_smoke(stage, plan, candidate, local, 30, gate, None, ())
    gate.cpu_threads = 2
    selected["recipe"] = {"threads": 3}
    with pytest.raises(ValueError, match="candidate_invalid"):
        smoke._run_variant_smoke(stage, plan, candidate, local, 30, gate, None, ())
    assert len(calls) == 1
