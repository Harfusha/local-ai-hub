"""Actual Basalt show metadata validation with synthetic pinned receipts; no model."""
from __future__ import annotations

import hashlib
import json
import os
import statistics
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import basalt_identity as ident
from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE, MINICPM_REVISION
from local_ai_hub.basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
from local_ai_hub.ollama import OllamaRuntime
from test_basalt_minicpm_experimental import pinned_mini


def test_native_show_validates_each_346_file_receipt_once_per_observation(pinned_mini, monkeypatch):
    cfg, old_proof, receipt = pinned_mini
    root = cfg.executable.parent.parent
    for i in range(342):
        path = root / "serve" / "fixture" / f"part-{i:03}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# fixture {i}\n", encoding="utf-8")
    monkeypatch.setattr(ident, "MINICPM_RENDERER_COUNT", 346)
    names = ident._mini_renderer_names(root)
    assert len(names) == 346
    source_digest = ident._hash({name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names})
    monkeypatch.setattr(ident, "MINICPM_RENDERER_SHA", source_digest)
    proof = ident.prepare_basalt_identity_receipt(
        cfg.pack, cfg.executable, runtime_version=MINICPM_REVISION, native_profile=MINICPM_PROFILE,
        pack_receipt=old_proof["pack"], engine_receipt=old_proof["engine"],
    )
    receipt.write_text(json.dumps(proof), encoding="utf-8")
    assert receipt.stat().st_size <= 256 * 1024
    assert len(proof["renderer"]) == 346

    runtime = SimpleNamespace(ready=None, request_json=Mock(side_effect=AssertionError("no native read")),
                              start=Mock(side_effect=AssertionError("no native load")))
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=runtime)
    router = BasaltProviderRouter([provider])
    ollama = object.__new__(OllamaRuntime)
    ollama.config = {"ollama": {"enabled": False}}
    ollama.basalt = router
    counts = {"proof": 0, "renderer": 0, "receipt": 0}
    original_read = provider._read_identity_proof
    original_names = ident._mini_renderer_names
    original_file = ident.valid_basalt_file_receipt

    def counted_read():
        counts["proof"] += 1
        return original_read()

    def counted_names(*args, **kwargs):
        counts["renderer"] += 1
        return original_names(*args, **kwargs)

    def counted_file(*args, **kwargs):
        counts["receipt"] += 1
        return original_file(*args, **kwargs)

    monkeypatch.setattr(provider, "_read_identity_proof", counted_read)
    monkeypatch.setattr(ident, "_mini_renderer_names", counted_names)
    monkeypatch.setattr(ident, "valid_basalt_file_receipt", counted_file)
    monkeypatch.setattr(ident, "verify_basalt_file", lambda *_a, **_kw: pytest.fail("hot artifact rehash"))
    monkeypatch.setattr(ident, "read_basalt_pack_metadata", lambda *_a, **_kw: pytest.fail("hot pack reread"))
    expected = {"model": MINICPM_MODEL, "capabilities": ["completion"], "capabilities_complete": True,
                "details": {"architecture": {"input_modalities": ["text"]}}, "_lah_provider": "basalt-cuda"}
    deltas, elapsed = [], []
    for _ in range(9):
        before = counts.copy()
        started = time.perf_counter()
        assert ollama.request("/api/show", {"name": MINICPM_MODEL}) == expected
        elapsed.append(time.perf_counter() - started)
        deltas.append({key: counts[key] - before[key] for key in counts})
    print("show-346 synthetic median_ms:", round(statistics.median(elapsed) * 1000, 3), "counts:", deltas)
    assert deltas == [{"proof": 1, "renderer": 1, "receipt": 348}] * 9

    # Same-size edit with restored mtime still invalidates the current receipt.
    renderer = root / "serve" / "models" / "minicpm5.py"
    stat = renderer.stat()
    renderer.write_bytes(b"changed")
    os.utime(renderer, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    invalid = ollama.request("/api/show", {"name": MINICPM_MODEL})
    assert invalid["capabilities"] == [] and invalid["capabilities_complete"] is False
    assert invalid["unavailable_reason"] == "basalt_native_identity_unverified"
    # Direct provider metadata keeps its existing narrower envelope.
    direct = provider.model_capability_metadata(MINICPM_MODEL)
    assert direct == {"model": MINICPM_MODEL, "capabilities": [], "capabilities_complete": False,
                      "_lah_provider": "basalt-cuda"}
    runtime.request_json.assert_not_called()
    runtime.start.assert_not_called()


def test_show_missing_pack_precedes_receipt_validation(pinned_mini, monkeypatch, tmp_path):
    cfg, _proof, receipt = pinned_mini
    route = BasaltRoute(MINICPM_MODEL, replace(cfg, pack=tmp_path / "missing.basalt"), identity_proof=receipt)
    provider = BasaltProvider(route, runtime=SimpleNamespace(ready=None))
    router = BasaltProviderRouter([provider])
    forbidden = Mock(side_effect=AssertionError("missing pack must not verify receipt"))
    monkeypatch.setattr(provider, "native_admission_valid", forbidden)
    assert router.model_capability_metadata(MINICPM_MODEL)["unavailable_reason"] == "basalt_model_pack_missing"
    forbidden.assert_not_called()


def test_show_native_route_swap_during_proof_is_not_certified(pinned_mini, monkeypatch):
    cfg, _proof, receipt = pinned_mini
    route = BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt)
    provider = BasaltProvider(route, runtime=SimpleNamespace(ready=None))
    router = BasaltProviderRouter([provider])
    original = provider.native_admission_valid

    def swap():
        valid = original()
        provider.route = BasaltRoute(MINICPM_MODEL, replace(cfg, alias="other"), identity_proof=receipt)
        return valid

    monkeypatch.setattr(provider, "native_admission_valid", swap)
    result = router.model_capability_metadata(MINICPM_MODEL)
    assert result["capabilities"] == [] and result["capabilities_complete"] is False
    assert result["unavailable_reason"] == "basalt_native_identity_unverified"


def test_show_image_readiness_replacement_during_single_proof_is_unknown(pinned_mini, monkeypatch):
    cfg, _proof, _receipt = pinned_mini
    route = BasaltRoute("basalt:vision-fixture", replace(cfg, native_profile="stable", vision=True),
                        allow_images=True)
    ready = SimpleNamespace(health={"images": True},
                            model={"architecture": {"input_modalities": ["text", "image"]}})
    runtime = SimpleNamespace(ready=ready)
    provider = BasaltProvider(route, runtime=runtime)
    router = BasaltProviderRouter([provider])
    calls = []

    def replace_ready():
        calls.append(True)
        runtime.ready = SimpleNamespace(**vars(ready))
        return True

    monkeypatch.setattr(provider, "native_admission_valid", replace_ready)
    result = router.model_capability_metadata(route.logical_model)
    assert result["capabilities"] == [] and result["capabilities_complete"] is False
    assert calls == [True]
    monkeypatch.setattr(provider, "native_admission_valid", lambda: True)
    assert router.model_capability_metadata(route.logical_model)["capabilities"] == ["completion", "vision"]


def test_show_router_provider_replacement_during_proof_is_not_certified(pinned_mini, monkeypatch):
    cfg, _proof, receipt = pinned_mini
    route = BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt)
    provider = BasaltProvider(route, runtime=SimpleNamespace(ready=None))
    router = BasaltProviderRouter([provider])
    replacement = BasaltProvider(route, runtime=SimpleNamespace(ready=None))
    original = provider.native_admission_valid

    def replace_provider():
        valid = original()
        router._providers[MINICPM_MODEL] = replacement
        return valid

    monkeypatch.setattr(provider, "native_admission_valid", replace_provider)
    result = router.model_capability_metadata(MINICPM_MODEL)
    assert result["capabilities"] == [] and result["capabilities_complete"] is False
    assert result["unavailable_reason"] == "basalt_native_identity_unverified"
