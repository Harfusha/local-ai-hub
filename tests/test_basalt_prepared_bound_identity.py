"""Actual native provider/prepare receipt tests; synthetic tiny artifacts only."""
import json
from types import SimpleNamespace
import pytest
from local_ai_hub.basalt_provider import BasaltRoute, BasaltProvider, BasaltProviderRouter
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.ollama_models import OllamaModelsMixin, ModelPreparationAdmissionRejected
from test_basalt_minicpm_experimental import pinned_mini


@pytest.mark.parametrize("case", ["warm", "missing_binding", "warm_other_unbound",
    "after_eviction", "late_binding_loss", "route_drift", "cold", "cold_unbound"])
def test_selected_pinned_minicpm_prepare_requires_a_bound_final_receipt(pinned_mini, case):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, architecture='minicpm5', context=cfg.context, gpu_index=cfg.gpu_index,
        native_model='fixture', health={'loaded':True,'model':cfg.alias,'images':False,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv},'architecture':{'input_modalities':['text'],'output_modalities':['text']},
               'reasoning':{'supported_efforts':['none'],'default_effort':None}},
        plan={'arch':'minicpm5','model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})
    cold = case.startswith("cold")
    native = SimpleNamespace(ready=None if cold else ready,base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=native)
    if not cold and case not in {"missing_binding", "warm_other_unbound"}:
        provider._loaded_proof_binding=(ready,provider._proof_identity(proof))
    events=[]
    def health(*args,**kwargs):
        return ready.health
    def start(**kwargs):
        assert cold and native.ready is None
        events.append("physical_load")
        native.ready=ready
        if case=="cold_unbound":
            receipt.write_text(json.dumps({**proof, "fixture_changed_during_load": True}))
    native.request_json=health
    native.start=start
    router=BasaltProviderRouter([provider])
    class Runtime(OllamaModelsMixin):
        config={"ollama":{"enabled":True},"llama_cpp":{"mode":"off"}}
        base_url="http://127.0.0.1:11434"
        basalt=router
        other=case in {"warm_other_unbound","after_eviction"}
        mixed_reads=0
        def request(self,endpoint,**kwargs):
            assert endpoint=="/api/ps"
            return {"models":[{"name":"other","digest":"f"*64}]} if self.other else {"models":[]}
        def unload_inventory_model(self,row,**kwargs):
            assert self.other and row["backend"]=="ollama" and row["name"]=="other"
            events.append("unload_other")
            self.other=False
            if case=="after_eviction":
                provider._loaded_proof_binding=None
            return True
        def loaded_model_inventory(self,**kwargs):
            self.mixed_reads += 1
            if self.mixed_reads==2:
                if case=="late_binding_loss":
                    provider._loaded_proof_binding=None
                if case=="route_drift":
                    provider.route=BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt)
            return super().loaded_model_inventory(**kwargs)
        def _invalidate_loaded_cache(self):
            pass
    r=Runtime()
    def admit():
        assert cold
        events.append("admitted")
        return {"state":"admitted"}
    if case in {"warm","cold"}:
        assert r._prepare_model_with_basalt(MINICPM_MODEL,unload_others=True,post_unload_admission=admit,
            should_stop=None,deadline=None,cpu_only=False)==[]
    else:
        with pytest.raises(ModelPreparationAdmissionRejected,match="basalt_residency_unverified") as error:
            r._prepare_model_with_basalt(MINICPM_MODEL,unload_others=True,post_unload_admission=admit,
                should_stop=None,deadline=None,cpu_only=False)
        assert error.value.operation_not_started is (case not in {"after_eviction","cold_unbound"})
        assert error.value.evicted_models == (["other"] if case=="after_eviction" else [])
    expected={"warm":[],"missing_binding":[],"warm_other_unbound":[],"after_eviction":["unload_other"],
              "late_binding_loss":[],"route_drift":[],"cold":["admitted","physical_load"],
              "cold_unbound":["admitted","physical_load"]}
    assert events==expected[case]
    if case=="warm_other_unbound":
        assert r.other is True


@pytest.mark.parametrize("role, state, expected", [
    ("stq3", "bound", True), ("stq3", "wrong_digest", False), ("stq3", "unbound", False),
    ("explicit", "bound", True), ("explicit", "unbound", False),
    ("optional", "unbound", True), ("optional", "bound", True),
])
def test_mandatory_receipt_scope_preserves_optional_unpinned_route(tmp_path, monkeypatch, role, state, expected):
    from local_ai_hub.basalt_distribution import STQ3_REFERENCE
    from local_ai_hub.basalt_runtime import BasaltConfig
    for name in ("fixture.basalt", "engine", "python"):
        (tmp_path/name).write_bytes(b"fixture")
    model = STQ3_REFERENCE["logical_model"] if role=="stq3" else "basalt:fixture"
    cfg = BasaltConfig(executable=tmp_path/"engine", python=tmp_path/"python", pack=tmp_path/"fixture.basalt",
                       alias="fixture", context=65536, kv="int8")
    route = BasaltRoute(model,cfg,identity_proof=tmp_path/"proof.json" if role=="explicit" else None)
    ready = SimpleNamespace(alias=cfg.alias, context=cfg.context,plan={})
    native = SimpleNamespace(ready=ready,base_url="http://127.0.0.1:1234",
                             request_json=lambda *a,**k:{"loaded":True,"model":cfg.alias,"service":"basalt","api_key":True,"max_context":cfg.context})
    provider = BasaltProvider(route,runtime=native)
    # Only the native artifact proof seam is synthetic; the real provider
    # supplies the row and worker-binding checks. The STQ3 exact pinned digest
    # must still agree with the route, not merely be a valid hex string.
    digest=STQ3_REFERENCE["sha256"] if role=="stq3" and state!="wrong_digest" else "a"*64
    proof={"pack":{"sha256":digest}}
    provider._read_identity_proof=lambda:proof
    monkeypatch.setattr(provider,"native_admission_valid",lambda:True)
    monkeypatch.setattr("local_ai_hub.basalt_provider.observe_basalt_identity",
                        lambda *_a,**_k:{"model_digest":digest})
    if state!="unbound":
        provider._loaded_proof_binding=(ready,provider._proof_identity(proof))
    router=BasaltProviderRouter([provider])
    class Runtime(OllamaModelsMixin):
        config={"ollama":{"enabled":False},"llama_cpp":{"mode":"off"}}
        basalt=router
    r=Runtime()
    kwargs=dict(unload_others=True,post_unload_admission=lambda:pytest.fail("must not load"),
                should_stop=None,deadline=None,cpu_only=False)
    if expected:
        assert r._prepare_model_with_basalt(model,**kwargs)==[]
    else:
        with pytest.raises(ModelPreparationAdmissionRejected,match="basalt_residency_unverified") as error:
            r._prepare_model_with_basalt(model,**kwargs)
        assert error.value.operation_not_started and error.value.evicted_models==[]
