import hashlib
from types import SimpleNamespace

from local_ai_hub.features import FeatureSet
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
