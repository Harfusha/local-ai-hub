from hashlib import sha256
from local_ai_hub import model_distribution


def test_distribution_does_not_download_without_opt_in(tmp_path, monkeypatch):
    entry = {
        "kind": "ollama_gguf", "model_name": "fixture:1", "filename": "fixture.gguf",
        "expected_sha256": sha256(b"fixture").hexdigest(), "urls": ["https://example.invalid/model"],
        "size_bytes": len(b"fixture"),
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    def unexpected_download(*args, **kwargs):
        raise AssertionError("download requires explicit opt-in")
    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", unexpected_download)
    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path)
    assert result["status"] == "missing"
