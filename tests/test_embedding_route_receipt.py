"""Synthetic selected embedding routes, no model files or hardware calls."""
from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from local_ai_hub import accelerators, embeddings, gpu_sharing


class FakeEmbedding:
    prompts = {}
    max_seq_length = 512

    def __init__(self, vector_calls, pair):
        self.vector_calls = vector_calls
        self.pair = pair

    def encode(self, texts, **_kwargs):
        self.vector_calls.append((self.pair, tuple(texts)))
        return [[0.6, 0.8] for _ in texts]


def _runtime(tmp_path, monkeypatch, backend, device, candidates, *, failed=(), cpu_fallback=False):
    loads, vectors, probes = [], [], []
    config = {"server": {"state_dir": str(tmp_path)},
              "models": {"embedding": "synthetic/fixture", "embedding_backend": backend,
                         "embedding_device": device, "embedding_dimension": 2},
              "cache": {"embeddings": True}, "openvino": {"cpu_fallback": cpu_fallback}}
    runtime = embeddings.EmbeddingModel(config)

    def automatic(_config):
        probes.append("auto")
        return list(candidates)

    def ov_runtime():
        probes.append("openvino")
        return {"devices": [d for b, d in candidates if b == "openvino"]}

    def load(owner, **_kwargs):
        pair = owner._st_candidates[owner._st_candidate_index]
        loads.append(pair)
        if pair in failed:
            raise RuntimeError("synthetic accelerator rejected load")
        return FakeEmbedding(vectors, pair)

    monkeypatch.setattr(embeddings, "automatic_embedding_candidates", automatic)
    monkeypatch.setattr(accelerators, "openvino_runtime", ov_runtime)
    monkeypatch.setattr(embeddings, "load_model", load)
    monkeypatch.setattr(embeddings, "release_model", lambda *_a, **_k: None)
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *_a: None)
    monkeypatch.setattr(gpu_sharing, "ordinary_cuda_route_allowed", lambda *_a: True)
    monkeypatch.setattr(embeddings, "run_auxiliary_inference_attempt", lambda _telemetry, **kw: kw["operation"]())
    monkeypatch.setattr(embeddings, "auxiliary_call", lambda **_kw: nullcontext())
    monkeypatch.setattr(runtime, "_admit_embedding_batch", lambda *_a, **_k: {})
    monkeypatch.setattr(runtime, "_embedding_input_tokens", lambda *_a, **_k: 2)
    monkeypatch.setattr(runtime, "_claim_embedding_gpu", lambda: None)
    monkeypatch.setattr(runtime, "_encode_static_npu_batch", lambda model, texts, **_kw: model.encode(texts))
    return runtime, loads, vectors, probes


ST_CPU = ("sentence-transformers", "cpu")
NPU = ("openvino", "NPU.0")
GPU = ("openvino", "GPU.0")


@pytest.mark.parametrize("backend,device,candidates,failed,cpu_fallback,expected,degraded", [
    ("auto", "cpu", [], (), False, ST_CPU, False),
    ("auto", "auto", [], (), False, ST_CPU, False),
    ("auto", "auto", [NPU, GPU], (), False, NPU, False),
    ("auto", "auto", [NPU, GPU], (NPU,), False, GPU, True),
    ("auto", "auto", [NPU, GPU], (NPU, GPU), False, ST_CPU, True),
    ("openvino", "auto", [NPU, GPU], (), False, NPU, False),
    ("openvino", "NPU", [NPU, GPU], (), False, NPU, False),
    ("openvino", "NPU.0", [NPU, GPU], (), False, NPU, False),
    ("openvino", "auto", [NPU, GPU], (NPU,), False, GPU, True),
    ("openvino", "auto", [], (), True, ST_CPU, True),
])
def test_exact_route_cold_warm_cache(tmp_path, monkeypatch, backend, device, candidates, failed,
                                     cpu_fallback, expected, degraded):
    runtime, loads, vectors, probes = _runtime(tmp_path, monkeypatch, backend, device, candidates,
                                              failed=failed, cpu_fallback=cpu_fallback)
    # Real candidate planning, loading receipt, encoding wrapper and SQLite cache;
    # only physical provider setup/inference and accelerator observations are fake.
    first = runtime.encode(["synthetic one"])
    assert first["success"] is True, first
    assert (first["backend"], first["device"]) == expected
    assert first["degraded"] is degraded
    assert first["fallback"] == (expected[0] if degraded else None)
    assert loads[-1] == expected and len(vectors) == 1
    warm = runtime.encode(["synthetic two"])
    assert warm["success"] is True, warm
    assert (warm["backend"], warm["device"], warm["degraded"], warm["fallback"]) == (
        *expected, degraded, expected[0] if degraded else None)
    before_cache = (len(loads), len(vectors))
    cached = runtime.encode(["synthetic one"])
    assert cached["success"] is True, cached
    assert (cached["backend"], cached["device"], cached["degraded"], cached["fallback"]) == (
        *expected, degraded, expected[0] if degraded else None)
    assert cached["computed"] == 0 and cached["cache_hits"] == 1
    assert (len(loads), len(vectors)) == before_cache
    assert first["embedding_space_id"] == warm["embedding_space_id"] == cached["embedding_space_id"]


def test_exact_dotted_device_mismatch_never_dispatches(tmp_path, monkeypatch):
    runtime, loads, vectors, _ = _runtime(tmp_path, monkeypatch, "openvino", "NPU.1", [NPU])
    result = runtime.encode(["synthetic wrong device"])
    assert result["success"] is False
    assert not loads and not vectors


def test_invalid_candidate_or_model_receipt_stays_conservative(tmp_path, monkeypatch):
    runtime, _, vectors, _ = _runtime(tmp_path, monkeypatch, "openvino", "auto", [NPU, GPU])
    assert runtime.encode(["one"])["success"] is True
    runtime._st_candidate_index = 1  # Index belongs to GPU, but owner remains NPU.
    runtime._execution_local.snapshot = None
    cached = runtime.encode(["one"])
    assert cached["success"] and cached["degraded"] and cached["computed"] == 0
    fresh = runtime.encode(["two"])
    assert fresh["success"] and fresh["degraded"]
    runtime._st_candidate_index = 0
    runtime._loaded_model_name = "synthetic/other-checkpoint"
    fresh = runtime.encode(["different source model"])
    assert fresh["success"] and fresh["degraded"]
    assert len(vectors) == 3


def test_physical_receipt_not_reinterpreted_as_later_first_candidate(tmp_path, monkeypatch):
    runtime, _, _, _ = _runtime(tmp_path, monkeypatch, "auto", "auto", [NPU, GPU], failed=(NPU,))
    assert runtime.encode(["first"])["success"]
    original_encode = runtime._model.encode

    def encode_and_disturb_candidate_bookkeeping(texts, **kwargs):
        output = original_encode(texts, **kwargs)
        # Synthetic post-dispatch mutation: the successful call's captured
        # selected-candidate receipt must not be reinterpreted at response time.
        runtime._st_candidates = [GPU]
        runtime._st_candidate_index = 0
        return output

    monkeypatch.setattr(runtime._model, "encode", encode_and_disturb_candidate_bookkeeping)
    result = runtime.encode(["second"])
    assert result["success"] and result["degraded"] and result["fallback"] == "openvino"
    assert result["device"] == GPU[1]


def test_explicit_qualification_keeps_existing_reporting(tmp_path, monkeypatch):
    runtime, loads, vectors, _ = _runtime(tmp_path, monkeypatch, "auto", "auto", [NPU, GPU])
    runtime._execution_local.qualified_candidate = GPU
    result = runtime.encode(["explicit qualification"])
    assert result["success"] and not result["degraded"] and result["fallback"] is None
    assert loads == [GPU] and len(vectors) == 1


def test_auto_tag_local_candidate_remains_fallback(tmp_path, monkeypatch):
    runtime, loads, vectors, _ = _runtime(tmp_path, monkeypatch, "auto", "auto", [GPU])
    runtime.model_name = runtime._ollama_model_name = runtime._loaded_model_name = "synthetic-tag"
    runtime.config["models"]["embedding"] = runtime.model_name
    runtime._auxiliary_ollama_runtime = SimpleNamespace(model_digest=lambda *_a, **_kw: "a" * 64)
    ollama_calls = []
    monkeypatch.setattr(runtime, "_encode_ollama", lambda batch, **_kw: ollama_calls.append(batch))
    result = runtime.encode(["tag selection"])
    assert result["success"] and result["degraded"] and result["fallback"] == "openvino"
    assert loads == [GPU] and len(vectors) == 1 and len(ollama_calls) == 1


def test_old_candidate_receipt_cannot_authorize_new_model_generation(tmp_path, monkeypatch):
    runtime, _, _, _ = _runtime(tmp_path, monkeypatch, "openvino", "auto", [NPU, GPU])
    first = runtime.encode(["original generation"])
    assert first["success"]
    identity = runtime._active_cache_identity
    generation = runtime._embedding_load_generation(identity)
    runtime._record_model_provenance(identity, model=runtime._model)
    assert runtime._embedding_load_generation(identity) != generation
    result = runtime.encode(["different generation"])
    assert result["success"] and result["degraded"] and result["fallback"] == "openvino"
