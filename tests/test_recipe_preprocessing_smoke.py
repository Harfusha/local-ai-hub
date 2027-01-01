import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_preprocessing_smoke as smoke
from local_ai_hub.recipe_preprocessing_smoke_http import handle_staged_preprocessing_smoke


@pytest.fixture
def setup_smoke(tmp_path, monkeypatch):
    plan = {"plan_sha256": "a" * 64, "qualified_version": "b" * 64,
            "profile_id": "gemma-cpu-short-4k", "manifest_sha256": "c" * 64,
            "recipe": {"context_length": 4096, "threads": 2}}
    hardware = {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}
    stage_raw = b"fixture-stage"
    stage_sha = hashlib.sha256(stage_raw).hexdigest()
    smoke._record_evidence(tmp_path, "stage", stage_raw, stage_sha)
    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation",
                        lambda *_a, **_kw: {"plan": plan, "hardware_evidence": hardware})
    monkeypatch.setattr(smoke, "_candidate", lambda *_a: {"recipe": plan["recipe"],
        "model_identity": {"sha256": "e" * 64}, "runtime_identity": {"closure_sha256": "f" * 64}})
    monkeypatch.setattr(smoke, "compose_portable_stock_pack", lambda _: SimpleNamespace(manifest_bytes=b"pack"))
    monkeypatch.setattr(smoke, "verify_recipe_pack", lambda *_a, **_kw: {"verified_members": 2})
    monkeypatch.setattr(smoke, "parse_stage_receipt", lambda *_a, **_kw: "stage")
    monkeypatch.setattr(smoke, "canonical_experiment_identity", lambda *_a: "d" * 64)
    events = []

    class Owner:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
        def admit(self, *_args):
            events.append("admit")
            return True
        def execute(self, *_args):
            events.append("execute")
            return {"complete": True, "text": "OK", "identity": {
                "artifact_sha256": "e" * 64, "runtime_sha256": "f" * 64,
                "generation_sha256": smoke._digest(plan["recipe"]),
                "hardware_sha256": self.kwargs["hardware_sha256"]}}
        def close(self):
            events.append("close")
            return True

    monkeypatch.setattr(smoke, "CpuPreprocessingOwner", Owner)
    args = dict(expected_plan_sha256=plan["plan_sha256"], stage_receipt_sha256=stage_sha,
                model_root=tmp_path / "models", runtime_root=tmp_path / "runtime",
                memory_limit_mib=4096, scheduler=object(), authority_current=lambda: True)
    return plan, hardware, events, args


def test_smoke_replans_with_selection_policy_before_native_admission(tmp_path, monkeypatch):
    policy = {"priority": ["speed"], "quality_floor": 0.9}
    seen = {}

    def select(*_args, **kwargs):
        seen.update(kwargs)
        return {"plan": {"plan_sha256": "a" * 64},
                "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}}

    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation", select)
    with pytest.raises(ValueError, match="plan_or_memory_invalid"):
        smoke.run_staged_preprocessing_smoke(
            tmp_path, expected_plan_sha256="b" * 64, stage_receipt_sha256="c" * 64,
            model_root=tmp_path, runtime_root=tmp_path, memory_limit_mib=1024, scheduler=object(),
            authority_current=lambda: True, smoke_authorized=True, selection_policy=policy,
        )
    assert seen["selection_policy"] == policy


def test_smoke_signs_only_after_cleanup_and_binds_plan(tmp_path, setup_smoke):
    plan, hardware, events, args = setup_smoke
    with pytest.raises(ValueError, match="authorization_required"):
        smoke.run_staged_preprocessing_smoke(tmp_path, **args, smoke_authorized=False)
    assert not events
    result = smoke.run_staged_preprocessing_smoke(tmp_path, **args, smoke_authorized=True)
    assert events == ["admit", "execute", "close"]
    assert not result["activation_authorized"]
    raw = smoke._read_evidence(tmp_path, "install", result["install_receipt_sha256"])
    proof = smoke.verify_preprocessing_smoke(tmp_path, raw, plan=plan, hardware=hardware)
    assert proof["memory_limit_mib"] == 4096 and proof["cleanup_confirmed"]
    with pytest.raises(ValueError, match="evidence_invalid"):
        smoke.verify_preprocessing_smoke(tmp_path, raw, plan={**plan, "plan_sha256": "e" * 64}, hardware=hardware)
    envelope = json.loads(raw)
    envelope["body"]["memory_limit_mib"] = 8192
    with pytest.raises(ValueError, match="evidence_invalid"):
        smoke.verify_preprocessing_smoke(tmp_path, smoke._canonical(envelope), plan=plan, hardware=hardware)


def test_http_rejects_nonlocal_or_unjournaled_requests():
    handler = SimpleNamespace(headers={"Origin": "https://example.org"}, _authorization_actor="local",
                              _loopback_client=lambda: True)
    assert handle_staged_preprocessing_smoke(handler, {})["status_code"] == 403
    handler.headers = {"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1"}
    assert handle_staged_preprocessing_smoke(handler, {})["status_code"] == 400
    payload = {"action": "smoke_staged_cpu_preprocessing", "confirm": True, "run_id": "a" * 32,
               "valid_until": "unused", "expected_plan_sha256": "b" * 64,
               "stage_receipt_sha256": "c" * 64, "memory_limit_mib": 4096}
    assert handle_staged_preprocessing_smoke(handler, payload)["error_code"] == "recipe_cpu_durable_request_required"
