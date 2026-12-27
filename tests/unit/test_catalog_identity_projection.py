import hashlib
from types import SimpleNamespace

from local_ai_hub.features import FeatureSet
from local_ai_hub.http_ollama_compat import tags_response
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS
from local_ai_hub.ollama import OllamaRuntime


def test_catalog_digest_is_shared_by_runtime_listing_and_vision(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"model").hexdigest()
    projector_digest = hashlib.sha256(b"projector").hexdigest()
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, "candidate", ("fixture", "revision", "model.gguf", 5, digest))
    route = {"url": "http://127.0.0.1:12438", "model_filename": "model.gguf",
             "mmproj_filename": "proj.gguf", "mmproj_sha256": projector_digest, "context_length": 8192}
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "ollama": {"enabled": False},
           "models": {"vision": "candidate"}, "llama_cpp": {"mode": "on", "backend": "cuda",
           "lazy_load_models": True, "explicit_model_loads": True, "allow_cpu_fallback": False, "fallback_to_ollama": False,
           "managed_model_logicals": ["candidate"], "models": {"candidate": route}}}
    runtime = LlamaCppManagedRuntime(cfg)
    runtime.model_dir.mkdir(parents=True, exist_ok=True)
    (runtime.model_dir / "model.gguf").write_bytes(b"model")
    (runtime.model_dir / "proj.gguf").write_bytes(b"projector")
    runtime._write_preset(device="CUDA0")
    assert runtime.verified_preset_model_digest("candidate") == digest
    assert runtime.lazy_model_listing()[0]["digest"] == digest
    assert runtime._explicit_vision_loads_selected()
    assert runtime._vision_preset_matches(runtime._vision_preset_proof)
    assert FeatureSet(cfg).vision
    owner = SimpleNamespace(model_dir=runtime.model_dir, _port_and_url=lambda: (12438, route["url"]))
    client = SimpleNamespace(config=cfg, llama_cpp_managed=owner, basalt=None,
                             llama_cpp=SimpleNamespace(managed_runtime=owner))
    assert OllamaRuntime.managed_vision_candidate(client, "candidate")["model_sha256"] == digest
    route["model_sha256"] = "0" * 64
    assert runtime.verified_preset_model_digest("candidate") is None
    assert runtime.lazy_model_listing() == []
    assert not runtime._explicit_vision_loads_selected()
    assert not runtime._vision_preset_matches(runtime._vision_preset_proof)
    assert not FeatureSet(cfg).vision
    assert OllamaRuntime.managed_vision_candidate(client, "candidate")["success"] is False


def test_managed_ollama_listing_uses_verified_runner_digest_not_same_name_ollama_digest(tmp_path, monkeypatch):
    verified = hashlib.sha256(b"managed runner model").hexdigest()
    stale_ollama = hashlib.sha256(b"different Ollama model").hexdigest()
    model = "candidate"
    cfg = {
        "server": {"state_dir": str(tmp_path / "state"), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": True},
        "models": {"primary": model},
        "llama_cpp": {
            "mode": "on", "backend": "cuda", "managed_with_ollama": True,
            "fallback_to_ollama": False, "managed_model_logicals": [model],
            "models": {model: {"url": "http://127.0.0.1:12438", "served_model": "candidate-worker",
                               "context_length": 8192}},
        },
    }
    runtime = OllamaRuntime(cfg)
    monkeypatch.setattr(runtime, "request", lambda *_args, **_kwargs: {
        "complete": True,
        "models": [{"name": model, "digest": stale_ollama, "size": 100}],
    })
    monkeypatch.setattr(runtime, "_online_llama_cpp_models", lambda **_kwargs: [model])
    monkeypatch.setattr(runtime.llama_cpp, "model_digest", lambda name: verified if name == model else None)

    inventory = runtime.model_listing_inventory()

    assert inventory["complete"] is True
    assert inventory["models"] == [{
        "name": model, "installed": True, "backend": "llama.cpp", "size_bytes": None,
        "context_length": 8192, "digest": verified,
    }]
    tags = tags_response(runtime)
    assert tags["complete"] is True and tags["identity_complete"] is True
    assert tags["models"][0]["digest"] == verified

    monkeypatch.setattr(runtime.llama_cpp, "model_digest", lambda _name: None)
    runtime._meta_cache_at["installed"] = 0
    unknown = runtime.model_listing_inventory()
    assert unknown["complete"] is True
    assert unknown["models"][0]["digest"] is None
    tags_unknown = tags_response(runtime)
    assert tags_unknown["complete"] is True and tags_unknown["identity_complete"] is False
    assert tags_unknown["models"][0]["digest"] is None
