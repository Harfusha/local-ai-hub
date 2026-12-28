"""Actual provider prepare boundary with synthetic tiny pinned files only."""
from dataclasses import replace
import json
import os
import time
from types import SimpleNamespace
import pytest
from local_ai_hub import basalt_identity as ident
from local_ai_hub.basalt_provider import BasaltRoute, BasaltProvider, BasaltProviderRouter
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.ollama_models import OllamaModelsMixin, ModelPreparationAdmissionRejected
from test_basalt_minicpm_experimental import pinned_mini


def _ready(cfg):
    return SimpleNamespace(alias=cfg.alias,architecture="minicpm5",context=cfg.context,gpu_index=cfg.gpu_index,
        native_model="fixture",health={"loaded":True,"model":cfg.alias,"images":False,"service":"basalt","api_key":True,"max_context":cfg.context},
        model={"id":cfg.alias,"owned_by":"basalt","status":{"value":"loaded"},"context_length":cfg.context,
               "basalt":{"gpu_ids":[0],"kv":cfg.kv},"architecture":{"input_modalities":["text"],"output_modalities":["text"]},
               "reasoning":{"supported_efforts":["none"],"default_effort":None}},
        plan={"arch":"minicpm5","model":"fixture","spec":cfg.spec,"memory":{"context":cfg.context,"kv":cfg.kv},
              "cards":[{"smi":cfg.gpu_index,"name":"fixture GPU"}]})


@pytest.mark.parametrize("case", ["unchanged","proof_reformatted","renderer_changed","pack_changed","proof_missing","proof_changed",
    "route_drift","runtime_drift","config_drift","binding_drift","process_drift","ready_drift","port_drift",
    "cancelled","deadline","cancelled_during_receipt","deadline_during_receipt"])
def test_post_admission_drift_never_reaches_native_start(pinned_mini,monkeypatch,case):
    from local_ai_hub import basalt_provider as provider_module
    cfg,proof,receipt=pinned_mini
    ready=_ready(cfg)
    runtime=SimpleNamespace(config=cfg,ready=None,base_url="http://127.0.0.1:1234",
                            request_json=lambda *a,**k:ready.health)
    route=BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt)
    provider=BasaltProvider(route,runtime=runtime)
    calls=[];reads=0;checks=0;cancelled=False;clock=[100.0]
    original_read=provider._read_identity_proof
    original_valid=provider_module.valid_basalt_artifact_proof
    def read():
        nonlocal reads
        reads+=1
        return original_read()
    def valid(*a,**k):
        nonlocal checks,cancelled
        checks+=1
        result=original_valid(*a,**k)
        if checks==2:
            if case=="cancelled_during_receipt":
                cancelled=True
            if case=="deadline_during_receipt":
                clock[0]=102.0
        return result
    monkeypatch.setattr(provider,"_read_identity_proof",read)
    monkeypatch.setattr(provider_module,"valid_basalt_artifact_proof",valid)
    monkeypatch.setattr(provider_module,"time",SimpleNamespace(monotonic=lambda:clock[0]))
    monkeypatch.setattr(ident,"verify_basalt_file",lambda *a,**k:pytest.fail("hot artifact SHA"))
    def start(**kwargs):
        calls.append("physical_start_boundary")
        assert 0<kwargs["timeout"]<=1
        runtime.ready=ready
    runtime.start=start
    def admit():
        nonlocal cancelled
        calls.append("scheduler_admission")
        if case=="renderer_changed":
            p=cfg.executable.parent.parent/"serve/models/minicpm5.py"
            before=p.stat();p.write_bytes(b"changed")
            os.utime(p,ns=(before.st_atime_ns,before.st_mtime_ns))
        elif case=="pack_changed":
            p=cfg.pack;before=p.stat()
            with p.open("r+b") as f:
                f.seek(-1,os.SEEK_END);b=f.read(1);f.seek(-1,os.SEEK_END);f.write(bytes([b[0]^1]))
            os.utime(p,ns=(before.st_atime_ns,before.st_mtime_ns))
        elif case=="proof_missing":
            receipt.unlink()
        elif case=="proof_changed":
            receipt.write_text(json.dumps({**proof,"fixture_extra":"changed"}))
        elif case=="proof_reformatted":
            receipt.write_text(json.dumps(proof,indent=2,sort_keys=True))
        elif case=="route_drift":
            provider.route=replace(route)
        elif case=="runtime_drift":
            provider.runtime=SimpleNamespace(config=cfg,ready=None,start=lambda **k: calls.append("foreign_start"))
        elif case=="config_drift":
            runtime.config=replace(cfg,alias="foreign")
        elif case=="binding_drift":
            provider._loaded_proof_binding=(ready,"foreign")
        elif case=="process_drift":
            runtime._process=object()
        elif case=="ready_drift":
            runtime.ready=ready
        elif case=="port_drift":
            runtime._port=4321
        elif case=="cancelled":
            cancelled=True
        elif case=="deadline":
            clock[0]=102.0
        return {"state":"admitted"}
    if case in {"unchanged","proof_reformatted"}:
        provider.prepare(MINICPM_MODEL,deadline=101,should_stop=lambda:cancelled,admit=admit)
        assert calls==["scheduler_admission","physical_start_boundary"]
        assert reads==3 and checks==2
        assert provider.inventory()["models"][0]["identity_verified"] is True
    else:
        reason=("basalt_preparation_cancelled" if case.startswith("cancelled") else
                "basalt_preparation_deadline_expired" if case.startswith("deadline") else "basalt_native_identity_unverified")
        with pytest.raises(RuntimeError,match=reason) as error:
            provider.prepare(MINICPM_MODEL,deadline=101,should_stop=lambda:cancelled,admit=admit)
        assert type(error.value).__name__=="BasaltPreStartRefusal"
        assert error.value.operation_not_started is True
        assert calls==["scheduler_admission"]
        assert reads<=2 and checks<=2
        if case=="binding_drift":
            assert provider._loaded_proof_binding==(ready,"foreign")


@pytest.mark.parametrize("evict_other",[False,True])
def test_pre_start_refusal_preserves_mixed_eviction_receipt(pinned_mini,evict_other):
    cfg,proof,receipt=pinned_mini
    native=SimpleNamespace(config=cfg,ready=None,base_url="http://127.0.0.1:1234",
                           start=lambda **k:pytest.fail("invalid proof cannot start"))
    provider=BasaltProvider(BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt),runtime=native)
    router=BasaltProviderRouter([provider])
    events=[]
    class Runtime(OllamaModelsMixin):
        config={"ollama":{"enabled":True},"llama_cpp":{"mode":"off"}}
        base_url="http://127.0.0.1:11434"
        basalt=router
        other=evict_other
        def request(self,endpoint,**kwargs):
            assert endpoint=="/api/ps"
            return {"models":[{"name":"old","digest":"f"*64}]} if self.other else {"models":[]}
        def unload_inventory_model(self,row,**kwargs):
            assert self.other and row["backend"]=="ollama" and row["name"]=="old"
            self.other=False
            events.append("unloaded")
            return True
    r=Runtime()
    def admit():
        events.append("admitted")
        receipt.unlink()
        return {"state":"admitted"}
    with pytest.raises(ModelPreparationAdmissionRejected,match="basalt_native_identity_unverified") as error:
        r._prepare_model_with_basalt(MINICPM_MODEL,unload_others=True,post_unload_admission=admit,
            should_stop=None,deadline=time.monotonic()+3,cpu_only=False)
    assert error.value.admission["operation_not_started"] is (not evict_other)
    assert error.value.evicted_models==(["old"] if evict_other else [])
    assert events==(["unloaded","admitted"] if evict_other else ["admitted"])


def test_native_start_generation_drift_never_stamps_replacement_binding(pinned_mini):
    cfg,proof,receipt=pinned_mini
    ready=_ready(cfg)
    runtime=SimpleNamespace(config=cfg,ready=None)
    provider=BasaltProvider(BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt),runtime=runtime)
    replacement=SimpleNamespace(ready=ready,config=cfg)
    foreign=(ready,"foreign")
    def start(**kwargs):
        runtime.ready=ready
        provider.runtime=replacement
        provider._loaded_proof_binding=foreign
    runtime.start=start
    with pytest.raises(RuntimeError,match="identity changed during preparation") as error:
        provider.prepare(MINICPM_MODEL,deadline=time.monotonic()+3,should_stop=None,admit=lambda:{"state":"admitted"})
    assert not getattr(error.value,"operation_not_started",False)
    assert provider.runtime is replacement and provider._loaded_proof_binding is foreign
