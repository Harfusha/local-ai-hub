from __future__ import annotations

import sys
import tomllib
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.config import ConfigError, load_config
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.reranker import Reranker


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
@pytest.mark.parametrize("opt_in", [None, False, True, "true"])
@pytest.mark.parametrize("cache_present", [False, True])
def test_cache_loading_requires_explicit_network_opt_in(tmp_path, monkeypatch, kind, opt_in, cache_present):
    calls = []
    model = SimpleNamespace(config=SimpleNamespace(_commit_hash="a" * 40))

    def constructor(name, **kwargs):
        calls.append((name, kwargs.get("local_files_only", False)))
        if kwargs.get("local_files_only") and not cache_present:
            raise OSError("model absent from local cache")
        return model

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(
        SentenceTransformer=constructor, CrossEncoder=constructor))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(get_num_threads=lambda: 1))
    settings = {kind: "BAAI/bge-small-en-v1.5" if kind == "embedding" else "cached-reranker",
                f"{kind}_backend": "sentence-transformers" if kind == "embedding" else "torch",
                f"{kind}_device": "cpu"}
    if opt_in is not None:
        settings["allow_hf_downloads"] = opt_in
    instance = (EmbeddingModel if kind == "embedding" else Reranker)(
        {"server": {"state_dir": str(tmp_path)}, "models": settings})
    try:
        assert instance._load_candidate(0) is (cache_present or opt_in is True)
        expected = [True, False] if not cache_present and opt_in is True else [True]
        assert [local for _, local in calls] == expected
    finally:
        if instance._model is not None:
            assert instance.release()


@pytest.mark.parametrize("literal", ['"true"', "1", "[]"])
def test_download_opt_in_rejects_non_boolean_config(tmp_path, literal):
    config = tmp_path / "config.toml"
    config.write_text(
        f"[local_ai_hub]\nconfig_schema_version=1\n\n[models]\nallow_hf_downloads={literal}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="models.allow_hf_downloads must be boolean"):
        load_config(config, probe_hardware=False)


def test_default_download_policy_and_trained_model_pins_are_consistent(tmp_path):
    from local_ai_hub.model_distribution import DISTRIBUTION_REGISTRY
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
    from local_ai_hub.trained_models import TRAINED_MODEL_FILES

    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version=1\n", encoding="utf-8")
    assert load_config(config, probe_hardware=False)["models"]["allow_hf_downloads"] is False
    root = Path(__file__).resolve().parents[1]
    for path in (root / "defaults.toml", root / "src/local_ai_hub/defaults.toml"):
        with path.open("rb") as source:
            defaults = tomllib.load(source)
        assert defaults["models"]["allow_hf_downloads"] is False
        for kind in ("embedding", "reranker"):
            assert defaults["models"][kind] in TRAINED_MODEL_FILES
            assert re.fullmatch(r"[0-9a-f]{40}", defaults["models"][f"{kind}_revision"])
            assert re.fullmatch(r"[0-9a-f]{64}", defaults["models"][f"{kind}_sha256"])
        laya = defaults["laya"]["runtime"]
        assert laya["hf_repo_id"] in TRAINED_MODEL_FILES
        assert re.fullmatch(r"[0-9a-f]{40}", laya["hf_revision"])
        assert all(re.fullmatch(r"[0-9a-f]{64}", digest)
                   for digest in laya["hf_sha256"].values())
        preprocessing = defaults["preprocessing"]
        assert preprocessing["model"] == "qwen3.5:4b-q4_K_M"
        assert preprocessing["model"] in MANAGED_MODEL_ASSETS
        assert preprocessing["draft_model"] == preprocessing["refiner_model"] == ""
        assert preprocessing["cascade_enabled"] is False
    assert not DISTRIBUTION_REGISTRY
    assert set(TRAINED_MODEL_FILES) == {
        "Harfusha/local-ai-hub-laya-run-expanded",
        "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
        "Harfusha/local-ai-hub-bge-reranker-v2-m3-code",
    }


@pytest.mark.parametrize("allow_download", [False, True])
def test_trained_model_uses_local_cache_unless_download_is_opted_in(tmp_path, monkeypatch, allow_download):
    from local_ai_hub.trained_models import download_trained_model

    payload = b"pinned test model"
    model_file = tmp_path / "model.safetensors"
    model_file.write_bytes(payload)
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    result = download_trained_model(
        "Harfusha/local-ai-hub-laya-run-expanded",
        "a" * 40,
        {"model.safetensors": hashlib.sha256(payload).hexdigest()},
        allow_download=allow_download,
    )

    assert result == tmp_path
    assert calls[0]["local_files_only"] is (not allow_download)


@pytest.mark.parametrize("allow_download", [False, True])
def test_laya_checkpoint_resolution_obeys_laya_download_opt_in(tmp_path, monkeypatch, allow_download):
    from local_ai_hub import trained_models

    requested = []
    expected = {"model.safetensors": "a" * 64, "tokenizer/tokenizer.json": "c" * 64}

    def resolve(repo_id, revision, digests, *, allow_download):
        requested.append((repo_id, revision, digests, allow_download))
        return tmp_path

    monkeypatch.setattr(trained_models, "download_trained_model", resolve)
    runtime = {
        "checkpoint_path": "",
        "hf_repo_id": "Harfusha/local-ai-hub-laya-run-expanded",
        "hf_revision": "b" * 40,
        "hf_sha256": expected,
    }

    path, revision, hashes = trained_models.resolve_laya_checkpoint(
        runtime, {"allow_laya_downloads": allow_download}
    )

    assert path == str(tmp_path)
    assert revision == "b" * 40
    assert hashes == expected
    assert requested == [(runtime["hf_repo_id"], runtime["hf_revision"], expected, allow_download)]


@pytest.mark.parametrize("allow_download", [False, True])
def test_explicit_distribution_obeys_download_opt_in(tmp_path, monkeypatch, allow_download):
    from local_ai_hub import model_distribution
    data = b"synthetic model fixture"
    entry = {
        "kind": "ollama_gguf", "model_name": "fixture:1", "filename": "fixture.gguf",
        "expected_sha256": hashlib.sha256(data).hexdigest(), "urls": ["https://example.invalid/model"],
        "size_bytes": len(data),
    }
    calls = []
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    monkeypatch.setattr(model_distribution, "register_gguf_in_ollama", lambda *_: True)
    def open_fixture(url, **kwargs):
        calls.append(url)
        return BytesIO(data)
    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", open_fixture)
    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path, allow_download=allow_download)
    assert result["status"] == ("registered" if allow_download else "missing")
    assert calls == (entry["urls"] if allow_download else [])


@pytest.mark.parametrize("payload", [b"too short", b"pinned model is too long"])
def test_distribution_download_caps_stream_to_pinned_artifact_size(tmp_path, monkeypatch, payload):
    from local_ai_hub import model_distribution

    url = "https://example.test/trained.gguf"
    expected_size = len(b"pinned model")
    entry = {
        "kind": "ollama_gguf",
        "model_name": "fixture:1",
        "filename": "trained.gguf",
        "urls": [url],
        "expected_sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": expected_size,
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", lambda *_args, **_kwargs: BytesIO(payload))
    monkeypatch.setattr(
        model_distribution, "register_gguf_in_ollama",
        lambda *_args: pytest.fail("a size-mismatched artifact must not be registered"),
    )

    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path, allow_download=True)

    assert result["status"] == "download_failed"
    assert "size" in result["error"].casefold()
    assert not (tmp_path / "trained.gguf").exists()
    assert not (tmp_path / "trained.download.tmp").exists()


def test_distribution_slow_trickle_hits_one_total_deadline(tmp_path, monkeypatch):
    from local_ai_hub import model_distribution

    payload = b"slow GGUF"
    clock = [0.0]
    read_count = []

    class SlowResponse(BytesIO):
        def read1(self, _size=-1):
            clock[0] += 1.0
            read_count.append(clock[0])
            return super().read(1)

    entry = {
        "kind": "ollama_gguf", "model_name": "fixture:1", "filename": "slow.gguf",
        "urls": ["https://example.test/slow.gguf", "https://example.test/second.gguf"],
        "expected_sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload),
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    monkeypatch.setattr(model_distribution, "register_gguf_in_ollama", lambda *_: pytest.fail("expired download must not register"))
    monkeypatch.setattr(model_distribution, "_DISTRIBUTION_STARTUP_GRACE_SECONDS", 0.0)
    monkeypatch.setattr(model_distribution, "_DISTRIBUTION_MINIMUM_BYTES_PER_SECOND", 1)
    monkeypatch.setattr(model_distribution, "_DISTRIBUTION_MAX_PHASE_SECONDS", 3)
    monkeypatch.setattr(model_distribution.time, "monotonic", lambda: clock[0])
    downloads = []

    def open_slow(url, *, timeout):
        downloads.append((url, timeout))
        return SlowResponse(payload)

    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", open_slow)
    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path, allow_download=True)

    assert result["status"] == "download_failed"
    assert "deadline" in result["error"]
    assert len(downloads) == 1, "expired total budget must not start another mirror"
    assert len(read_count) == 3
    assert not (tmp_path / "slow.gguf").exists()
    assert not (tmp_path / "slow.download.tmp").exists()


def test_distribution_sha256_obeys_phase_deadline(tmp_path):
    from local_ai_hub import model_distribution

    target = tmp_path / "hash.gguf"
    target.write_bytes(b"bounded hash fixture")
    with pytest.raises(TimeoutError, match="SHA-256 phase deadline"):
        model_distribution.compute_file_sha256(target, deadline=0.0)


def test_distribution_local_hash_deadline_returns_structured_timeout(tmp_path, monkeypatch):
    from local_ai_hub import model_distribution

    payload = b"local GGUF fixture"
    entry = {
        "kind": "ollama_gguf", "model_name": "fixture:1", "filename": "local.gguf",
        "urls": ["https://example.test/local.gguf"],
        "expected_sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload),
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    monkeypatch.setattr(model_distribution, "_distribution_deadline", lambda _size: 0.0)
    target = tmp_path / "local.gguf"
    target.write_bytes(payload)

    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path, allow_download=False)

    assert result["status"] == "verification_timeout"
    assert "SHA-256 phase deadline" in result["error"]


def test_distribution_local_size_mismatch_is_rejected_before_hashing(tmp_path, monkeypatch):
    from local_ai_hub import model_distribution

    entry = {
        "kind": "ollama_gguf",
        "model_name": "fixture:1",
        "filename": "trained.gguf",
        "urls": ["https://example.test/trained.gguf"],
        "expected_sha256": hashlib.sha256(b"pinned model").hexdigest(),
        "size_bytes": len(b"pinned model"),
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, "fixture", entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    monkeypatch.setattr(
        model_distribution, "compute_file_sha256",
        lambda *_args: pytest.fail("a size-mismatched file must not be read for hashing"),
    )
    target = tmp_path / "trained.gguf"
    target.write_bytes(b"not the pinned file")

    result = model_distribution.ensure_distribution_model("fixture", models_dir=tmp_path, allow_download=False)

    assert result["status"] == "size_mismatch"
    assert result["file"] == str(target)


@pytest.mark.parametrize("has_model_blob", [False, True])
def test_distribution_requires_readable_model_weights_even_for_a_listed_tag(monkeypatch, has_model_blob):
    from local_ai_hub import model_distribution

    tag = "fixture-text:final"

    def open_url(request, *, timeout):
        if request.full_url.endswith("/api/tags"):
            return BytesIO(json.dumps({"models": [{"name": tag}]}).encode())
        assert request.full_url.endswith("/api/show")
        assert request.get_method() == "POST"
        assert json.loads(request.data)["model"] == tag
        if not has_model_blob:
            raise OSError("Ollama cannot open the model GGUF")
        return BytesIO(b'{"model_info":{"general.architecture":"qwen2"}}')

    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", open_url)
    assert model_distribution.is_ollama_model_present(tag) is has_model_blob


@pytest.mark.parametrize("hash_matches", [False, True])
@pytest.mark.parametrize("model_name", [
    "fixture-text:final",
    "fixture-preprocess:refiner",
    "fixture-preprocess:draft",
])
def test_distribution_download_verifies_gguf_before_registration_and_reuses_cache(
    tmp_path, monkeypatch, model_name, hash_matches,
):
    from local_ai_hub import model_distribution

    url = "https://example.test/trained.gguf"
    payload = b"pinned trained gguf"
    expected_hash = hashlib.sha256(payload).hexdigest() if hash_matches else "0" * 64
    entry = {
        "kind": "ollama_gguf",
        "model_name": model_name,
        "filename": "trained.gguf",
        "urls": [url],
        "expected_sha256": expected_hash,
        "size_bytes": len(payload),
    }
    monkeypatch.setitem(model_distribution.DISTRIBUTION_REGISTRY, model_name, entry)
    monkeypatch.setattr(model_distribution, "is_ollama_model_present", lambda _: False)
    downloads = []
    registrations = []

    def open_url(requested_url, *, timeout):
        downloads.append((requested_url, timeout))
        return BytesIO(payload)

    def register(name, path):
        registrations.append((name, path.read_bytes()))
        return True

    monkeypatch.setattr(model_distribution.urllib.request, "urlopen", open_url)
    monkeypatch.setattr(model_distribution, "register_gguf_in_ollama", register)
    models_dir = tmp_path / "models"

    first = model_distribution.ensure_distribution_model(
        model_name, allow_download=True, models_dir=models_dir,
    )
    assert len(downloads) == 1 and downloads[0][0] == url
    assert 0 < downloads[0][1] <= 120

    if not hash_matches:
        assert first["status"] == "download_failed"
        assert "SHA256 mismatch" in first["error"]
        assert not (models_dir / "trained.gguf").exists()
        assert registrations == []
        return

    second = model_distribution.ensure_distribution_model(
        model_name, allow_download=True, models_dir=models_dir,
    )

    assert first["status"] == second["status"] == "registered"
    assert first["source"] == "downloaded_gguf"
    assert second["source"] == "local_gguf"
    assert len(downloads) == 1 and downloads[0][0] == url
    assert 0 < downloads[0][1] <= 120
    assert registrations == [(model_name, payload), (model_name, payload)]
