"""Actual native status compatibility routes, synthetic owned native metadata."""
from types import SimpleNamespace
import statistics
import time
import pytest

from local_ai_hub import basalt_identity as ident
from local_ai_hub.basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.ollama import OllamaRuntime
from test_basalt_minicpm_experimental import pinned_mini

@pytest.mark.parametrize("pinned_mini",[346],indirect=True)
def test_native_ps_observes_current_occupancy_only_once(pinned_mini,monkeypatch):
    cfg,proof,receipt=pinned_mini
    ready=SimpleNamespace(alias=cfg.alias,architecture="minicpm5",context=cfg.context,gpu_index=cfg.gpu_index,
        native_model="fixture",health={"loaded":True,"model":cfg.alias,"images":False,"service":"basalt","api_key":True,"max_context":cfg.context},
        model={"id":cfg.alias,"owned_by":"basalt","status":{"value":"loaded"},"context_length":cfg.context,
               "basalt":{"gpu_ids":[0],"kv":cfg.kv},"architecture":{"input_modalities":["text"],"output_modalities":["text"]},
               "reasoning":{"supported_efforts":["none"],"default_effort":None}},
        plan={"arch":"minicpm5","model":"fixture","spec":cfg.spec,"memory":{"context":cfg.context,"kv":cfg.kv},
              "cards":[{"smi":cfg.gpu_index,"name":"fixture GPU"}]})
    native=SimpleNamespace(ready=ready,base_url="http://127.0.0.1:1234")
    provider=BasaltProvider(BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt),runtime=native)
    provider._loaded_proof_binding=(ready,provider._proof_identity(proof))
    runtime=OllamaRuntime.__new__(OllamaRuntime)
    runtime.config={"ollama":{"enabled":False},"llama_cpp":{"mode":"off"}}
    runtime.basalt=BasaltProviderRouter([provider])
    counts={"health":0,"proof":0,"renderer":0,"receipt":0}
    def counter(key, fn):
        def measured(*a,**kw):
            counts[key]+=1;return fn(*a,**kw)
        return measured
    native.request_json=counter("health",lambda *a,**kw:ready.health)
    monkeypatch.setattr(provider,"_read_identity_proof",counter("proof",provider._read_identity_proof))
    monkeypatch.setattr(ident,"_mini_renderer_names",counter("renderer",ident._mini_renderer_names))
    monkeypatch.setattr(ident,"valid_basalt_file_receipt",counter("receipt",ident.valid_basalt_file_receipt))
    monkeypatch.setattr(ident,"verify_basalt_file",lambda *a,**kw:pytest.fail("hot hash"))
    result=runtime.request("/api/ps")
    assert result=={"models":[{"name":MINICPM_MODEL,"model":MINICPM_MODEL,"backend":"basalt-cuda",
                             "context_length":cfg.context,"size":None,"size_vram":None,
                             "details":{"quantization_level":None}}]}
    first=counts.copy()
    timings=[]
    for _ in range(9):
        start=time.perf_counter();observed=runtime.request("/api/ps");timings.append((time.perf_counter()-start)*1000)
        assert observed==result
    print("actual native ps counts",first,"median9_ms",statistics.median(timings))
    assert first=={"health":1,"proof":1,"renderer":1,"receipt":348}
    extra=cfg.executable.parent.parent/"serve"/"unexpected.py"
    extra.write_text("fixture")
    # Occupancy is still observed; exact identity becomes false. Do not equate.
    assert runtime.request("/api/ps")==result
    snapshot=runtime.basalt.inventory()
    assert snapshot["complete"] is True and snapshot["models"][0]["identity_verified"] is False
    assert runtime.request("/api/tags")["models"][0]["digest"] is None
    assert runtime.request("/api/version")=={"version":"Basalt native provider","provider":"basalt-cuda",
                                            "resident_inventory_complete":True,"model_loaded":True}
    extra.unlink()
    assert runtime.request("/api/tags")["models"][0]["digest"]==proof["pack"]["sha256"]
    health=ready.health
    ready.health={**health,"model":"foreign-fixture"}
    assert runtime.request("/api/ps")=={"error":"Basalt resident inventory unavailable"}
    assert runtime.request("/api/version")=={"version":"Basalt native provider","provider":"basalt-cuda",
                                            "resident_inventory_complete":False,"model_loaded":None}
    ready.health=health
    native.ready=None
    assert runtime.request("/api/ps")=={"models":[]}
    assert runtime.request("/api/version")["model_loaded"] is False
    cfg.pack.unlink()
    assert runtime.request("/api/version")=={"error":"No configured native runtime available"}

@pytest.mark.parametrize("winner",["online","lazy"])
def test_authoritative_llama_version_winner_never_scans_discarded_basalt_listing(winner):
    runtime=OllamaRuntime.__new__(OllamaRuntime)
    runtime.config={"ollama":{"enabled":False},"llama_cpp":{"mode":"on","lazy_load_models":True}}
    def forbidden(*args,**kwargs):pytest.fail("discarded Basalt proof")
    runtime.basalt=SimpleNamespace(listing=forbidden,inventory=forbidden)
    runtime.llama_cpp=SimpleNamespace(is_online=lambda:winner=="online")
    runtime.llama_cpp_managed=SimpleNamespace(lazy_model_listing=(
        (lambda: [{"name":"fixture-native"}]) if winner=="lazy" else forbidden))
    runtime._llama_version_label=lambda:"fixture llama version"
    expected=({"version":"fixture llama version"} if winner=="online" else
              {"version":"llama.cpp managed CUDA provider","provider":"llama.cpp-cuda","model_loaded":None})
    assert runtime.request("/api/version")==expected


def test_unsupported_native_endpoint_and_failed_llama_ps_do_not_scan_basalt_listing():
    runtime=OllamaRuntime.__new__(OllamaRuntime)
    runtime.config={"ollama":{"enabled":False},"llama_cpp":{"mode":"on"}}
    def forbidden(*args,**kwargs):pytest.fail("discarded Basalt proof")
    def failed():raise RuntimeError("unavailable")
    runtime.basalt=SimpleNamespace(listing=forbidden,inventory=forbidden)
    runtime.llama_cpp=SimpleNamespace(loaded_model_details=failed)
    assert runtime.request("/api/unsupported")=={
        "error":"Ollama is not the selected backend and this endpoint is not provided by llama.cpp"}
    assert runtime.request("/api/ps")=={"error":"llama.cpp model inventory unavailable"}
