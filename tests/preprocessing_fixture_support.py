"""Use the same synthetic target in the managed catalog and its paired preset."""
from hashlib import sha256

from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
from local_ai_hub.preprocessing_speculative_presets import _EXPERIMENTS


def register_test_asset(monkeypatch, logical, filename, data):
    digest = sha256(data).hexdigest()
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, logical, ("fixture", "revision", filename, len(data), digest))
    if logical in _EXPERIMENTS:
        monkeypatch.setitem(_EXPERIMENTS, logical, {
            **_EXPERIMENTS[logical], "model_filename": filename, "model_sha256": digest,
        })
