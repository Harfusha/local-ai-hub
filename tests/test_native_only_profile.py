from unittest.mock import patch

import pytest
from local_ai_hub.hardware import native_only_cuda_text_plan as native_only_text_profile
from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS


def inventory(profile, vram, ram=32, vendor="nvidia", platform="win32"):
    return {"profile":profile,"platform":platform,"arch":"AMD64","ram":{"total_gb":ram},
            "gpus":[{"vendor":vendor,"vram_mb":vram,"integrated":profile=="integrated"}]}


@pytest.mark.parametrize("profile,vram,ram,vendor,platform", [
    ("cpu",0,32,"nvidia","win32"),("integrated",0,32,"intel","win32"),
    ("low",3072,32,"nvidia","win32"),("low",5120,32,"nvidia","win32"),
    ("balanced",8192,8,"nvidia","win32"),("balanced",8192,32,"amd","win32"),
    ("high",16384,32,"nvidia","linux"),("high",5120,32,"nvidia","win32"),
])
def test_unsupported_profile_does_not_invent_managed_candidate(profile,vram,ram,vendor,platform):
    assert native_only_text_profile(inventory(profile,vram,ram,vendor,platform)) == {}


@pytest.mark.parametrize("profile,vram,expected_fast,expected_reason", [
    ("balanced",6144,"qwen3.5:4b-q4_K_M","qwen3.5:4b-q4_K_M"),
    ("balanced",9216,"qwen3.5:4b-q4_K_M","qwen3.5:4b-q4_K_M"),
    ("medium",10240,"minicpm5:15b-a2.5b-iq3-m","minicpm5:15b-a2.5b-iq3-m"),
    ("medium",12288,"minicpm5:15b-a2.5b-q4-k-m","minicpm5:15b-a2.5b-q4-k-m"),
    ("high",16384,"minicpm5:15b-a2.5b-q4-k-m","minicpm5:15b-a2.5b-q4-k-m"),
    ("max",24576,"minicpm5:15b-a2.5b-q4-k-m","minicpm5:15b-a2.5b-q4-k-m"),
])
def test_native_plan_contains_only_exact_registered_candidates(profile,vram,expected_fast,expected_reason):
    plan=native_only_text_profile(inventory(profile,vram))
    assert plan["candidate_only"] and not plan["physically_qualified"]
    assert plan["policy"]["provision_without_start"] and not plan["policy"]["allow_cpu_fallback"]
    cfg=plan["configuration"]
    assert cfg["models"]["fast_code"] == expected_fast
    assert cfg["models"]["reasoning"] == expected_reason
    assert cfg["models"]["heavy_code"] == cfg["models"]["fast_code"] == expected_reason
    assert not cfg["models"]["vision"] and not cfg["features"]["vision"]
    assert cfg["scheduler"]["max_loaded_models"] == 1
    assert cfg["models"]["opencode"] == expected_fast
    names=set(cfg["llama_cpp"]["managed_model_logicals"])
    assert names == set(cfg["llama_cpp"]["models"]) == set(plan["assets"])
    assert set(value for value in cfg["models"].values() if value) <= names
    for name in names:
        repo,revision,filename,size,digest=MANAGED_MODEL_ASSETS[name]
        assert plan["assets"][name] == {"repo":repo,"revision":revision,"filename":filename,"size_bytes":size,"sha256":digest}
        assert cfg["llama_cpp"]["models"][name]["model_sha256"] == digest
        assert size+2*1024**3 < vram*1024**2


def test_legacy_profile_label_does_not_change_capability_plan():
    balanced_label = inventory("balanced", 12 * 1024)
    max_label = inventory("max", 12 * 1024)

    assert native_only_text_profile(balanced_label) == native_only_text_profile(max_label)


def test_unregistered_asset_returns_no_candidate():
    with patch.dict(MANAGED_MODEL_ASSETS, {}, clear=True):
        assert native_only_text_profile(inventory("balanced",8192)) == {}


def test_lazy_native_candidate_uses_exact_installed_asset_without_start_or_hash_on_listing(tmp_path, monkeypatch):
    import hashlib
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
    from local_ai_hub.llama_cpp import LlamaCppRouter
    from local_ai_hub.config import validate_config
    plan = native_only_text_profile(inventory("balanced",8192))["configuration"]
    cfg = {**plan,"server":{"state_dir":str(tmp_path)},"ollama":{"enabled":False},
           "_hardware":inventory("balanced",8192),"local_ai_hub":{"config_schema_version":1}}
    name=plan["models"]["fast_code"]
    entry=plan["llama_cpp"]["models"][name]
    content=b"synthetic model artifact"
    entry["model_filename"]="synthetic.gguf"
    entry["model_sha256"]=hashlib.sha256(content).hexdigest()
    runtime=LlamaCppManagedRuntime(cfg)
    runtime.model_dir.mkdir(parents=True,exist_ok=True)
    model=runtime.model_dir/entry["model_filename"]
    assert runtime.lazy_model_listing()==[]
    model.write_bytes(content)
    runtime._write_preset()
    assert "load-on-startup = true" not in (runtime.runtime_dir/"hub.models.ini").read_text()
    assert [device for device,_ in runtime.device_attempts()] == ["CUDA0"]
    monkeypatch.setattr(runtime,"_sha256",lambda *_: (_ for _ in ()).throw(AssertionError("listing must not hash")))
    assert runtime.lazy_model_listing()==[{"name":name,"backend":"llama.cpp-cuda","installed":True,
        "size":len(content),"digest":entry["model_sha256"],"context_length":entry["context_length"]}]
    cfg["llama_cpp"]["models"]["stale"]={"url":"http://127.0.0.1:12438"}
    router=LlamaCppRouter(cfg)
    assert router.supports_model(name) and not router.supports_model("stale")
    model.write_bytes(b"changed")
    assert runtime.lazy_model_listing()==[]


def test_lazy_native_config_rejects_unsafe_fallback():
    from local_ai_hub.config import validate_config, ConfigError
    plan=native_only_text_profile(inventory("balanced",8192))["configuration"]
    cfg={**plan,"local_ai_hub":{"config_schema_version":1},"ollama":{"enabled":False}}
    validate_config(cfg)
    cfg["llama_cpp"]["allow_cpu_fallback"]=True
    with pytest.raises(ConfigError,match="no CPU/Ollama fallback"):
        validate_config(cfg)


def test_lazy_native_preparation_and_transport_require_exact_admitted_cuda(tmp_path, monkeypatch):
    from local_ai_hub.ollama import OllamaRuntime, ModelPreparationAdmissionRejected
    from types import SimpleNamespace
    plan=native_only_text_profile(inventory("balanced",8192))["configuration"]
    cfg={**plan,"server":{"state_dir":str(tmp_path),"ollama_url":"http://127.0.0.1:11434"},
         "ollama":{"enabled":False},"_hardware":inventory("balanced",8192)}
    runtime=OllamaRuntime(cfg)
    name=plan["models"]["fast_code"]
    assert runtime.requires_post_unload_admission(name) and runtime.supports_post_unload_admission(name)
    events=[]
    monkeypatch.setattr(runtime.llama_cpp_managed,"status",lambda:{"online":False})
    monkeypatch.setattr(runtime.llama_cpp_managed,"ensure_running",lambda **_:events.append("router") or True)
    resident={"name":name,"backend":"llama.cpp-cuda","endpoint_url":"http://127.0.0.1:12438","status":"loaded"}
    snapshots=iter([{"complete":True,"models":[]},{"complete":True,"models":[resident]}])
    monkeypatch.setattr(runtime,"loaded_model_inventory",lambda **_:next(snapshots))
    monkeypatch.setattr(runtime.llama_cpp,"ensure_model",lambda *_a,**_k:events.append("load") or True)
    with pytest.raises(ModelPreparationAdmissionRejected):
        runtime.prepare_model(name)
    assert events==[]
    assert runtime.prepare_model(name,post_unload_admission=lambda:events.append("admit") or {"state":"admitted"})==[]
    assert events==["router","admit","load"]
    runtime.llama_cpp=SimpleNamespace(request_stream=lambda *_a,**_k: events.append("dispatch") or {"done":True})
    monkeypatch.setattr(runtime,"loaded_model_inventory",lambda **_:{"complete":True,"models":[]})
    result=runtime.request_stream("/api/chat",{"model":name,"messages":[]},None,timeout=10)
    assert result["operation_not_started"] and "dispatch" not in events
    monkeypatch.setattr(runtime,"loaded_model_inventory",lambda **_:{"complete":True,"models":[resident]})
    result=runtime.request_stream("/api/chat",{"model":name,"messages":[]},None,timeout=10)
    assert result.get("done") and events[-1]=="dispatch"


def test_lazy_runtime_never_downloads_a_missing_asset_on_request(tmp_path, monkeypatch):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, CUDA_WINDOWS_X64
    cfg={**native_only_text_profile(inventory("balanced",8192))["configuration"],
         "server":{"state_dir":str(tmp_path)},"ollama":{"enabled":False},"_hardware":inventory("balanced",8192),
         "features":{"pull_models_during_setup":True}}
    runtime=LlamaCppManagedRuntime(cfg)
    monkeypatch.setattr(runtime,"_host_platform",lambda:("win32","amd64"))
    binary=runtime.runtime_dir/"bin"/"llama-server.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"not an executable; never launched")
    (binary.parent/"cudart64_13.dll").write_bytes(b"test-only")
    (runtime.runtime_dir/".runtime-sha256").write_text(":".join(asset[1] for asset in CUDA_WINDOWS_X64))
    monkeypatch.setattr(runtime,"_download",lambda *_a,**_k: (_ for _ in ()).throw(AssertionError("unexpected download")))
    with pytest.raises(RuntimeError,match="asset is missing"):
        runtime.provision(allow_download=False)
    assert runtime.lazy_model_listing()==[]


def test_native_preprocessing_setup_reuses_exact_local_asset_without_download(tmp_path, monkeypatch):
    import hashlib
    from tools.setup import provision_native_preprocessing_models

    model = "fixture-qwen4-preprocessing"
    payload = b"synthetic preprocessing model bytes"
    digest = hashlib.sha256(payload).hexdigest()
    models_dir = tmp_path / "canonical-models"
    models_dir.mkdir()
    model_path = models_dir / "fixture-qwen4.gguf"
    model_path.write_bytes(payload)
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model,
                        ("fixture", "revision", model_path.name, len(payload), digest))
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"model": model, "models_dir": str(models_dir), "cascade_enabled": False},
        "features": {"repo": True, "preprocessing": True, "pull_models_during_setup": False},
        "background_gpu": {"enabled": True, "cpu_fallback_enabled": True},
        "ollama": {"enabled": False},
    }

    result = provision_native_preprocessing_models(config, skip_download=True)

    assert result == {"status": "ready", "ready": [model], "skipped": [], "unavailable": []}
    assert model_path.read_bytes() == payload
    assert not (tmp_path / "state" / "models").exists()
