"""Actual source selected-route readiness cost using synthetic native receipts."""
import os
from types import SimpleNamespace
import pytest
from local_ai_hub import basalt_identity as ident
from local_ai_hub.basalt_provider import BasaltRoute, BasaltProvider, BasaltProviderRouter
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.ollama_models import OllamaModelsMixin, ModelPreparationAdmissionRejected
from test_basalt_minicpm_experimental import pinned_mini


@pytest.mark.parametrize("pinned_mini", [346], indirect=True)
@pytest.mark.parametrize("case", ["warm", "transient", "other_model", "owner_drift", "proof_drift"])
def test_selected_readiness_only_skips_one_artifact_observation(pinned_mini, monkeypatch, case):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, architecture='minicpm5', context=cfg.context, gpu_index=cfg.gpu_index,
        native_model='fixture', health={'loaded':True,'model':cfg.alias,'images':False,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv},'architecture':{'input_modalities':['text'],'output_modalities':['text']},
               'reasoning':{'supported_efforts':['none'],'default_effort':None}},
        plan={'arch':'minicpm5','model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})
    native = SimpleNamespace(ready=ready,base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=native)
    provider._loaded_proof_binding=(ready,provider._proof_identity(proof))
    router=BasaltProviderRouter([provider])
    counts=dict(health=0,proof_read=0,renderer_scan=0,file_receipts=0)
    original_names, original_receipt, original_read = ident._mini_renderer_names, ident.valid_basalt_file_receipt, provider._read_identity_proof
    def names(root):
        counts["renderer_scan"]+=1
        return original_names(root)
    def verified(*a,**k):
        counts["file_receipts"]+=1
        return original_receipt(*a,**k)
    def read():
        counts["proof_read"]+=1
        return original_read()
    def health(*a,**k):
        counts["health"]+=1
        if counts["health"]==1:
            if case=="transient":
                return {"loaded":False}
            if case=="owner_drift":
                provider.runtime=SimpleNamespace(ready=ready,base_url=native.base_url)
            if case=="proof_drift":
                path=cfg.executable.parent.parent/"serve/models/minicpm5.py"
                before=path.stat()
                path.write_bytes(b"changed")
                os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
        return ready.health
    monkeypatch.setattr(ident,"_mini_renderer_names",names)
    monkeypatch.setattr(ident,"valid_basalt_file_receipt",verified)
    monkeypatch.setattr(provider,"_read_identity_proof",read)
    monkeypatch.setattr(ident,"verify_basalt_file",lambda *a,**k:pytest.fail("hot artifact SHA"))
    native.request_json=health
    class R(OllamaModelsMixin):
        config={"ollama":{"enabled":False},"llama_cpp":{"mode":"off"}}
        basalt=router
        def unload_inventory_model(self,*a,**k):
            pytest.fail("readiness cannot unload")
        def _prepare_model_impl(self,*a,**k):
            pytest.fail("unexpected ordinary prepare")
    r=R()
    kwargs=dict(unload_others=case!="other_model",post_unload_admission=lambda:pytest.fail("must not load"),
                should_stop=None,deadline=None,cpu_only=False)
    if case in {"warm","transient"}:
        assert r._prepare_model_with_basalt(MINICPM_MODEL,**kwargs)==[]
        assert counts==dict(health=3+(case=="transient"),proof_read=3,renderer_scan=3,file_receipts=1044)
    elif case=="other_model":
        with pytest.raises(ModelPreparationAdmissionRejected,match="basalt_other_model_loaded"):
            r._prepare_model_with_basalt("ordinary",**kwargs)
        assert counts==dict(health=1,proof_read=1,renderer_scan=1,file_receipts=348)
    else:
        with pytest.raises(ModelPreparationAdmissionRejected,match="basalt_inventory_incomplete" if case=="owner_drift" else "basalt_residency_unverified") as error:
            r._prepare_model_with_basalt(MINICPM_MODEL,**kwargs)
        assert error.value.operation_not_started and error.value.evicted_models==[]
        assert counts["health"]==(1 if case=="owner_drift" else 2)
        assert counts["proof_read"]==(1 if case=="owner_drift" else 2)
    print(case, counts)
