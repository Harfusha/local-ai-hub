import hashlib

import pytest

from local_ai_hub import llama_cpp_runtime as module


def test_catalog_preset_verifies_once_and_rejects_replacement(tmp_path, monkeypatch):
    payload = b"synthetic model"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(module.MANAGED_MODEL_ASSETS, "test-catalog", ("repo", "revision", "model.gguf", len(payload), digest))
    config = {"server": {"state_dir": str(tmp_path)}, "llama_cpp": {
        "mode": "on", "managed_model_logicals": ["test-catalog"], "models": {
            "test-catalog": {"model_filename": "model.gguf", "served_model": "test-alias"}}}}
    runtime = module.LlamaCppManagedRuntime(config)
    runtime.model_dir.mkdir(parents=True)
    path = runtime.model_dir / "model.gguf"
    path.write_bytes(payload)
    original = runtime._sha256
    calls = []

    def counted(file):
        calls.append(file)
        return original(file)

    monkeypatch.setattr(runtime, "_sha256", counted)
    runtime._write_preset()
    runtime._write_preset()
    assert calls == [path.resolve()]
    path.write_bytes(b"changed model")
    with pytest.raises(RuntimeError, match="wrong SHA-256"):
        runtime._write_preset()
    assert len(calls) == 2


def test_catalog_digest_conflict_and_custom_filename(monkeypatch):
    monkeypatch.setitem(module.MANAGED_MODEL_ASSETS, "test-catalog", ("repo", "rev", "model.gguf", 1, "a" * 64))
    with pytest.raises(ValueError, match="conflicts"):
        module.catalog_pinned_model_entry("test-catalog", {"model_filename": "model.gguf", "model_sha256": "b" * 64})
    custom = {"model_filename": "custom.gguf", "model_sha256": "b" * 64}
    assert module.catalog_pinned_model_entry("test-catalog", custom) == custom
