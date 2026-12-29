from hashlib import sha256
from io import BytesIO

import pytest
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


@pytest.mark.parametrize("pin", [None, "", "a" * 63, "g" * 64, 123])
def test_distribution_rejects_unpinned_before_io(tmp_path, monkeypatch, pin):
    entry = {
        "kind": "ollama_gguf", "model_name": "fixture:1", "filename": "fixture.gguf",
        "expected_sha256": pin, "urls": ["https://example.invalid/model"], "size_bytes": 7,
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)

    def unexpected_io(*args, **kwargs):
        raise AssertionError("invalid registry must be rejected before I/O")

    monkeypatch.setattr(model_distribution, "is_ollama_model_present", unexpected_io)
    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", unexpected_io)
    destination = tmp_path / "not-created"
    result = model_distribution.ensure_distribution_model("fixture", models_dir=destination, allow_download=True)
    assert result["status"] == "registry_error"
    assert not destination.exists()


@pytest.mark.parametrize("payload, expected_status", [(b"fixture", "registered"), (b"corrupt", "download_failed"), (b"short", "download_failed")])
def test_distribution_verifies_download_before_registration(tmp_path, monkeypatch, payload, expected_status):
    expected = b"fixture"
    entry = {
        "kind": "ollama_gguf", "model_name": "fixture:1", "filename": "fixture.gguf",
        "expected_sha256": sha256(expected).hexdigest().upper(),
        "urls": ["https://example.invalid/model"], "size_bytes": len(expected),
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", lambda *args, **kwargs: BytesIO(payload))
    registrations = []
    monkeypatch.setattr(model_distribution, "register_gguf_in_ollama", lambda name, path: registrations.append(path.read_bytes()) or True)
    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path, allow_download=True)
    assert result["status"] == expected_status
    assert registrations == ([expected] if expected_status == "registered" else [])
    assert (tmp_path / "fixture.gguf").exists() is (expected_status == "registered")
    assert not (tmp_path / "fixture.download.tmp").exists()
