"""Fresh native health proof must agree with exact owned initialization receipt."""
import json
import time
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub.basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
from local_ai_hub.basalt_runtime import BasaltConfig
from local_ai_hub.basalt_identity import prepare_basalt_identity_receipt
from test_basalt_identity import pack, ready


@pytest.fixture
def owner(tmp_path):
    p=pack(tmp_path/"synthetic.basalt");exe=tmp_path/"bin"/"basalt.exe";exe.parent.mkdir();exe.write_bytes(b"synthetic engine")
    proof=prepare_basalt_identity_receipt(p,exe,runtime_version="0.11.0")
    receipt=tmp_path/"proof.json";receipt.write_text(json.dumps(proof),encoding="utf-8")
    cfg=BasaltConfig(exe,Path("not-an-actual-runtime"),p,"fixture",context=65536)
    observed=ready(cfg,"gemma4");observed.health.update(service="basalt",api_key=True,max_context=65536)
    health=dict(observed.health);calls=[]
    runtime=SimpleNamespace(ready=observed,base_url="http://127.0.0.1:1234",request_json=lambda *a,**kw:calls.append(a) or dict(health))
    provider=BasaltProvider(BasaltRoute("fixture",cfg,identity_proof=receipt),runtime=runtime)
    provider._loaded_proof_binding=(observed,provider._proof_identity(proof))
    return provider,BasaltProviderRouter([provider]),health,calls,proof


def test_exact_fresh_contract_inventory_execution_identity_occupancy(owner):
    provider,router,health,calls,proof=owner
    response=provider.inventory();row=response["models"][0]
    assert response["complete"] is True and row["identity_verified"] is True
    assert row["context_length"]==65536 and row["digest"]==proof["pack"]["sha256"]
    identity=provider.execution_identity("fixture")
    assert identity["max_context_tokens"]==65536 and identity["model_digest"]==row["digest"]
    occupancy=router.selected_readiness_inventory("fixture")
    assert occupancy["complete"] is True and occupancy["models"][0]["context_length"]==65536
    assert occupancy["models"][0]["identity_verified"] is False
    assert calls==[("/health",)]*3


@pytest.mark.parametrize("field,value",[("max_context",131072),("max_context","65536"),("max_context",None),
    ("api_key",False),("api_key",1),("api_key",None),("service","unknown"),("service",None),
    ("model","other"),("model",None),("loaded",False),("loaded",None)])
def test_contradictory_or_missing_health_never_scans_or_advertises_ready(owner,monkeypatch,field,value):
    provider,router,health,calls,_proof=owner
    if value is None:del health[field]
    else:health[field]=value
    def forbidden(*a,**kw):pytest.fail("contradictory owned health must reject before artifact proof read")
    monkeypatch.setattr(provider,"_read_identity_proof",forbidden)
    inventory=provider.inventory()
    assert inventory["complete"] is False and inventory["models"]==[]
    assert provider.execution_identity("fixture") is None
    occupancy=router.selected_readiness_inventory("fixture")
    assert occupancy["complete"] is False and occupancy["models"]==[]
    monkeypatch.setattr(provider.runtime,"open_stream",forbidden,raising=False)
    refused=router.request_stream("/api/generate",{"model":"fixture","prompt":"synthetic"},deadline=time.monotonic()+1)
    assert refused["request_not_sent"] and refused["operation_not_started"] and refused["outcome_unknown"] is False
    assert calls==[("/health",)]*4


@pytest.mark.parametrize("field,value",[("context",131072),("alias","foreign")])
def test_fresh_health_must_also_match_current_route_even_without_proof(owner,monkeypatch,field,value):
    provider,router,health,calls,_proof=owner
    setattr(provider.runtime.ready,field,value)
    health["max_context" if field=="context" else "model"]=value
    def forbidden(*a,**kw):pytest.fail("inconsistent owner/route before proof")
    monkeypatch.setattr(provider,"_read_identity_proof",forbidden)
    assert not provider.inventory()["complete"]
    assert not router.selected_readiness_inventory("fixture")["complete"]
    assert calls==[("/health",)]*2


def test_unpinned_route_keeps_optional_proof_semantics_with_known_health():
    cfg=BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.pack"),"fixture")
    current=SimpleNamespace(alias=cfg.alias,context=cfg.context,plan={})
    calls=[];health={"service":"basalt","api_key":True,"loaded":True,"model":cfg.alias,"max_context":cfg.context}
    runtime=SimpleNamespace(ready=current,base_url="local",request_json=lambda *a,**kw:calls.append(a) or dict(health))
    provider=BasaltProvider(BasaltRoute("ordinary",cfg),runtime=runtime)
    inventory=provider.inventory()
    assert inventory["complete"] and inventory["models"][0]["identity_verified"] is False
    assert inventory["models"][0]["context_length"]==cfg.context and calls==[("/health",)]


def test_prepare_never_admits_or_starts_on_contradictory_current_health(owner,monkeypatch):
    provider,router,health,calls,_proof=owner
    health["max_context"]*=2
    def forbidden(*a,**kw):pytest.fail("unknown existing residency may not admit or dispatch")
    monkeypatch.setattr(provider,"_read_identity_proof",forbidden)
    monkeypatch.setattr(provider.runtime,"start",forbidden,raising=False)
    with pytest.raises(RuntimeError,match="exclusive residency unverified"):
        router.prepare("fixture",deadline=time.monotonic()+1,should_stop=None,admit=forbidden)
    assert calls==[("/health",)]
