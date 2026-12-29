from __future__ import annotations

import sys
import os
import re
import types
from pathlib import Path

import pytest

from local_ai_hub import accelerators
from local_ai_hub import hardware
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.hardware import _is_integrated_gpu, choose_profile, profile_overrides
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.reranker import Reranker


def _synthetic_reranker_route(reranker: Reranker, backend: str, device: str) -> dict[str, object]:
    """Synthetic route identity for focused cache/dispatch tests; not evidence."""
    qualification = {
        "generation_id": "synthetic-test-generation",
        "model": reranker.model_name,
        "model_digest": "a" * 64,
        "receipt_id": "synthetic-test-receipt",
        "host_fingerprint": "synthetic-test-host",
        "runtime_fingerprint": reranker._runtime_fingerprint(backend, device),
        "backend": backend,
        "device": device,
        "max_candidates": 8,
        "max_length": reranker.max_length,
    }
    reranker._configured_qualification = lambda: qualification
    return qualification


@pytest.mark.skipif(os.name != 'nt', reason='Windows Job Object API')
def test_sandbox_job_enforces_memory_limit():
    import win32job
    from local_ai_hub.process_utils import create_sandboxed_job_object, close_job_object
    job = create_sandboxed_job_object(memory_limit_mb=512)
    assert job
    try:
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        assert info['JobMemoryLimit'] == 512 * 1024 * 1024
        assert info['BasicLimitInformation']['LimitFlags'] & win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    finally:
        close_job_object(job)


def _integrated_hw() -> dict:
    return {
        "profile": "integrated",
        "ram": {"total_gb": 32.0},
        "gpus": [{
            "vendor": "intel",
            "name": "Intel(R) Arc(TM) Graphics",
            "vram_mb": 128,
            "integrated": True,
            "shared_memory": True,
        }],
        "npus": [{"vendor": "intel", "name": "Intel(R) AI Boost", "device": "NPU"}],
    }


def test_intel_arc_shared_memory_is_not_treated_as_dedicated_vram() -> None:
    assert _is_integrated_gpu("intel", "Intel(R) Arc(TM) Graphics", 128) is True
    assert _is_integrated_gpu("intel", "Intel(R) Arc(TM) Graphics", 2047) is True
    assert _is_integrated_gpu("intel", "Intel Arc A370M Graphics", 4096) is False
    assert _is_integrated_gpu("intel", "Intel(R) Arc(TM) A370M Graphics", 128) is False
    assert choose_profile(_integrated_hw()["gpus"], 32.0) == "integrated"
    assert choose_profile(_integrated_hw()["gpus"], 8.0) == "cpu"


@pytest.mark.parametrize("name", [
    "Intel(R) Arc(TM) 140V GPU", "Intel Arc 130V GPU", "Intel\u00ae Arc\u2122 140T GPU",
    "Intel Arc 130T GPU", "Intel Arc B370 GPU", "Intel Arc B390 GPU",
    "Intel(R) Arc(TM) Pro B390 GPU", "Intel Arc Pro B370 GPU",
])
def test_builtin_arc_uses_shared_memory_profile_and_auxiliary_gpu_route(name):
    # An 8 GiB reported shared allocation is not physical discrete VRAM.
    integrated = _is_integrated_gpu("intel", name, 8192)
    row = {"vendor": "intel", "name": name, "vram_mb": 8192, "integrated": integrated}
    profile = choose_profile([row], 32)
    assert profile == "integrated"
    cfg = profile_overrides(profile, {"ram": {"total_gb": 32}, "gpus": [row]})
    assert cfg["models"]["fast_code"] == ""
    assert cfg["features"]["reranker"] is True
    assert accelerators._gpu_kind("intel", name, []) == "integrated"


@pytest.mark.parametrize("name", ["Intel Arc B580 Graphics", "Intel\u00ae Arc\u2122 A370M Graphics", "Intel Arc Pro B60"])
def test_discrete_arc_remains_discrete_even_with_small_or_missing_memory(name):
    assert not _is_integrated_gpu("intel", name, 128)
    assert accelerators._gpu_kind("intel", name, []) == "discrete"
    assert accelerators._gpu_kind("intel", "GPU.0", []) == "unknown"


def test_windows_npu_probe_does_not_match_usb_input_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hardware.os, "name", "nt")
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "powershell.exe" if name == "powershell" else None)

    def fake_run(cmd: list[str], **_kwargs):
        pattern = cmd[-1].split("-match '", 1)[1].split("'", 1)[0]
        assert re.search(pattern, "Intel(R) AI Boost")
        assert re.search(pattern, "AMD Ryzen AI")
        assert re.search(pattern, "Some IPU")
        assert not re.search(pattern, "USB Input Device")
        return types.SimpleNamespace(
            returncode=0,
            stdout='[{"Name":"Intel(R) AI Boost","Manufacturer":"Intel","Status":"OK"}]',
        )

    monkeypatch.setattr(
        hardware,
        "_run",
        fake_run,
    )

    npus = hardware._windows_npus()
    assert [item["name"] for item in npus] == ["Intel(R) AI Boost"]


@pytest.mark.parametrize('name', ['AMD Radeon (TM) Graphics', 'AMD Radeon(TM) Graphics', 'AMD Radeon Graphics', 'AMD Radeon 740M'])
def test_amd_shared_memory_names_use_integrated_profile(name):
    integrated = _is_integrated_gpu('amd', name, 2048)
    assert integrated
    assert choose_profile([{'vendor': 'amd', 'integrated': integrated, 'vram_mb': 2048}], 32) == 'integrated'


@pytest.mark.parametrize('name', ['AMD Radeon RX 7600', 'AMD Radeon Pro W7800', 'AMD Radeon R9 390'])
def test_amd_discrete_names_remain_discrete(name):
    assert not _is_integrated_gpu('amd', name, 8192)


def test_integrated_profile_is_conservative_and_accelerates_retrieval() -> None:
    cfg = profile_overrides("integrated", _integrated_hw())
    assert cfg["models"]["background_code"] == cfg["models"]["fast_code"] == ""
    assert cfg["models"]["heavy_code"] == ""
    assert cfg["models"]["reasoning"] == cfg["models"]["vision"] == cfg["models"]["opencode"] == ""
    assert cfg["scheduler"]["max_parallel"] == 1
    assert cfg["scheduler"]["max_loaded_models"] == 1
    assert cfg["background_gpu"]["enabled"] is False
    assert cfg["background_gpu"]["cpu_fallback_enabled"] is True
    assert cfg["preprocessing"]["model"] == "gemma4:e2b-it-qat-q4_0"
    assert cfg["preprocessing"]["cpu_workers"] == 2
    assert cfg["model_execution"]["fast"]["context_tokens"] == 32768
    assert cfg["model_execution"]["smart"]["max_context_tokens"] == 32768
    base_cfg = profile_overrides("integrated")
    assert base_cfg["model_execution"]["fast"]["context_tokens"] == 8192
    assert base_cfg["model_execution"]["smart"]["max_context_tokens"] == 12288
    assert "embedding" not in cfg["models"]
    assert cfg["models"]["embedding_backend"] == "auto"
    assert cfg["models"]["embedding_device"] == "auto"
    assert "reranker" not in cfg["models"]
    assert cfg["models"]["reranker_backend"] == "auto"
    assert cfg["models"]["reranker_device"] == "auto"
    assert cfg["ollama"]["allow_integrated_gpu"] is False
    assert cfg["ollama"]["enable_vulkan"] is False
    assert cfg["ollama"]["gpu_overhead_bytes"] == 1024 * 1024 * 1024


def test_high_nvidia_profile_keeps_embedding_and_reranker_on_auto_routes() -> None:
    detected = {
        "gpus": [{"vendor": "nvidia", "name": "RTX", "vram_mb": 16_384, "integrated": False}],
        "npus": [],
    }
    cfg = profile_overrides("high", detected)
    models = cfg.get("models", {})
    assert models.get("embedding_device", "auto") == "auto"
    assert models.get("reranker_device", "auto") == "auto"


def test_balanced_profile_uses_one_bounded_4b_model() -> None:
    cfg = profile_overrides("balanced")
    for role in ("background_code", "fast_code", "general", "heavy_code", "reasoning", "draft_code", "opencode"):
        assert cfg["models"][role] == "qwen3.5:4b-q4_K_M", role
    assert cfg["models"]["vision"] == ""
    assert cfg["features"]["vision"] is False
    assert cfg["scheduler"]["max_loaded_models"] == 1


def test_openvino_auto_candidates_prioritize_npu_then_gpu_then_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        accelerators,
        "openvino_runtime",
        lambda: {"installed": True, "available": True, "devices": ["CPU", "GPU.0", "NPU"]},
    )
    cfg = {"openvino": {"enabled": True, "device_priority": ["NPU", "GPU", "CPU"]}}
    assert accelerators.openvino_device_candidates(cfg, "auto") == ["NPU", "GPU.0", "CPU"]
    assert accelerators.openvino_device_candidates(cfg, "GPU") == ["GPU.0"]


def test_openvino_explicit_unavailable_device_does_not_route_to_another_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        accelerators,
        "openvino_runtime",
        lambda: {"installed": True, "available": True, "devices": ["CPU", "NPU"]},
    )
    cfg = {"openvino": {"enabled": True, "device_priority": ["NPU", "GPU", "CPU"]}}
    assert accelerators.openvino_device_candidates(cfg, "GPU") == []
    assert accelerators.openvino_device_candidates(cfg, "GPU.0") == []


def test_explicit_openvino_device_requires_opt_in_for_cpu_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        accelerators,
        "openvino_runtime",
        lambda: {"installed": True, "available": True, "devices": ["CPU", "NPU"]},
    )
    cfg = {
        "models": {
            "embedding_backend": "openvino", "embedding_device": "GPU",
            "reranker_backend": "openvino", "reranker_device": "GPU",
        },
        "openvino": {"enabled": True, "device_priority": ["NPU", "GPU", "CPU"]},
    }
    assert EmbeddingModel(cfg)._candidate_specs() == []
    assert Reranker(cfg)._candidate_specs() == []

    cfg["openvino"]["cpu_fallback"] = True
    assert EmbeddingModel(cfg)._candidate_specs() == [("sentence-transformers", "cpu")]
    assert Reranker(cfg)._candidate_specs() == [("torch", "cpu")]


def test_managed_ollama_enables_igpu_only_when_profile_requests_it(tmp_path: Path) -> None:
    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "scheduler": {"max_parallel": 1, "max_loaded_models": 1},
        "ollama": {"num_parallel": 1, "allow_integrated_gpu": True},
    })
    assert runtime._configured_environment()["OLLAMA_IGPU_ENABLE"] == "1"

    runtime2 = OllamaRuntime({
        "server": {"state_dir": str(tmp_path / "other"), "ollama_url": "http://127.0.0.1:11434"},
        "scheduler": {"max_parallel": 1, "max_loaded_models": 1},
        "ollama": {"num_parallel": 1, "allow_integrated_gpu": False},
    })
    # A user-set process environment is deliberately preserved, but the hub does
    # not inject admission when the active profile does not request it.
    env = runtime2._configured_environment()
    if "OLLAMA_IGPU_ENABLE" not in __import__("os").environ:
        assert "OLLAMA_IGPU_ENABLE" not in env


def test_embedding_openvino_falls_from_npu_to_gpu(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    attempts: list[tuple[str, str, str]] = []

    class FakeSentenceTransformer:
        prompts: dict[str, str] = {}
        max_seq_length = 512
        digest = "a" * 64

        def __init__(self, _model: str, **kwargs):
            self.device = kwargs.get("device")
            self.backend = kwargs.get("backend", "torch")
            self.ov_device = str(kwargs.get("model_kwargs", {}).get("device", self.device))
            attempts.append((self.backend, str(self.device), self.ov_device))

        def encode(self, texts, **_kwargs):
            if self.ov_device == "npu":
                raise RuntimeError("shape not supported on NPU")
            return [[1.0, float(i + 1)] for i, _ in enumerate(texts)]

    fake = types.ModuleType("sentence_transformers")
    fake.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)
    monkeypatch.setattr("local_ai_hub.embeddings.embedding_runtime_identity",
                        lambda backend, device: {"backend": backend, "device": device, "test": True})
    import importlib.metadata
    installed_version = importlib.metadata.version
    monkeypatch.setattr(importlib.metadata, "version",
                        lambda name: "test-version" if name == "openvino" else installed_version(name))
    monkeypatch.setattr("local_ai_hub.embeddings.openvino_device_candidates", lambda *_args, **_kwargs: ["NPU", "GPU.0", "CPU"])
    monkeypatch.setattr("local_ai_hub.embeddings.openvino_cache_dir", lambda _cfg: None)

    model = EmbeddingModel({
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "test", "embedding_backend": "openvino", "embedding_device": "auto"},
        "openvino": {"enabled": True, "cpu_fallback": True},
        "cache": {"embeddings": False},
        "features": {"rag": True},
    })
    result = model.encode(["a", "b"])
    assert result["success"] is True, result
    assert result["backend"] == "openvino"
    assert result["device"] == "GPU.0"
    # The SentenceTransformers wrapper stays on CPU; Optimum/OpenVINO receives
    # the actual accelerator. This avoids requiring a torch-native NPU backend.
    assert attempts[:2] == [("openvino", "cpu", "npu"), ("openvino", "cpu", "gpu.0")]


def test_reranker_openvino_npu_failure_attempts_configured_gpu(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Reranker, "_admit_pairs", lambda _self, _pairs, **_kwargs: {})
    from contextlib import nullcontext
    monkeypatch.setattr("local_ai_hub.reranker.auxiliary_call", lambda **_kwargs: nullcontext())
    attempts: list[str] = []
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "test", "reranker_backend": "openvino", "reranker_device": "auto"},
        "openvino": {"enabled": True, "cpu_fallback": True},
        "features": {"reranker": True},
        "cache": {"reranker": False},
    })
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: [("openvino", "NPU"), ("openvino", "GPU.0")])
    qualification = _synthetic_reranker_route(reranker, "openvino", "NPU")

    class NpuModel:
        def predict(self, _pairs, **_kwargs):
            attempts.append("NPU")
            raise RuntimeError("dynamic pair shape rejected")

    reranker._model = NpuModel()
    reranker.active_backend, reranker.active_device = "openvino", "NPU"
    reranker._snapshot_digest_value = qualification["model_digest"]
    reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]
    loads: list[str] = []
    reranker._load_candidate = lambda index, **_kwargs: loads.append(("NPU", "GPU.0")[index]) and False

    result = reranker.rerank("q", ["a", "longer"], qualification=qualification)
    assert result["success"] is False
    assert attempts == ["NPU"]
    assert loads == ["NPU", "GPU.0"]


@pytest.mark.parametrize("allow_downloads", [False, True])
def test_openvino_load_failures_advance_and_then_cool_down(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, allow_downloads: bool) -> None:
    attempts: list[str] = []

    class BrokenSentenceTransformer:
        def __init__(self, _model: str, **kwargs):
            attempts.append(str(kwargs.get("model_kwargs", {}).get("device", kwargs.get("device"))))
            raise RuntimeError("unavailable")

    fake = types.ModuleType("sentence_transformers")
    fake.SentenceTransformer = BrokenSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)
    monkeypatch.setattr("local_ai_hub.embeddings.openvino_device_candidates", lambda *_args, **_kwargs: ["NPU", "GPU.0"])
    monkeypatch.setattr("local_ai_hub.embeddings.openvino_cache_dir", lambda _cfg: None)

    model = EmbeddingModel({
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "test", "embedding_backend": "openvino", "embedding_device": "auto",
                   "allow_hf_downloads": allow_downloads},
        "openvino": {"enabled": True, "cpu_fallback": False},
        "cache": {"embeddings": False},
        "features": {"rag": True},
    })
    assert model._ensure_model() is False
    # Both model IDs remain eligible; online retries require explicit opt-in.
    expected = 4 if allow_downloads else 2
    assert attempts == ["npu"] * expected + ["gpu.0"] * expected
    before = list(attempts)
    assert model._ensure_model() is False
    assert attempts == before


def test_reranker_uses_only_current_device_qualified_cache_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "cache-test", "reranker_backend": "torch", "reranker_device": "cpu"},
        "features": {"reranker": True},
        "cache": {"reranker": True},
    })

    class Model:
        config = type("Config", (), {"_commit_hash": "c" * 40})()

        def predict(self, pairs, **_kwargs):
            return [0.42 for _ in pairs]

    reranker._model = Model()
    qualification = _synthetic_reranker_route(reranker, "torch", "cpu")
    reranker.active_backend = "torch"
    reranker.active_device = "cpu"
    reranker._snapshot_digest_value = qualification["model_digest"]
    reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]
    unrelated_key = __import__("local_ai_hub.cache", fromlist=["stable_hash"]).stable_hash({"q": "q", "d": "doc"})
    reranker.cache.set(unrelated_key, 0.75)

    result = reranker.rerank("q", ["doc"], qualification=qualification)

    assert result["success"] is True
    assert result["cache_hits"] == 0
    assert result["computed"] == 1
    assert result["results"][0]["score"] == pytest.approx(0.42)
    current_key = __import__("local_ai_hub.cache", fromlist=["stable_hash"]).stable_hash(
        {"identity": reranker._cache_identity(), "q": "q", "d": "doc"}
    )
    assert reranker.cache.get(current_key) == pytest.approx(0.42)

def test_embedding_openvino_npu_uses_static_model_shapes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    class FakeOpenVINOModel:
        config = types.SimpleNamespace(max_position_embeddings=512)

        def reshape(self, batch_size: int, sequence_length: int) -> None:
            calls["shape"] = (batch_size, sequence_length)

        def compile(self) -> None:
            calls["compiled"] = True

    class FakeSentenceTransformer:
        prompts: dict[str, str] = {}
        max_seq_length = 512

        def __init__(self, _model: str, **kwargs: object) -> None:
            calls["kwargs"] = kwargs
            self.auto_model = FakeOpenVINOModel()

        def __getitem__(self, _index: int) -> types.SimpleNamespace:
            return types.SimpleNamespace(auto_model=self.auto_model)

    sentence_transformers = types.ModuleType("sentence_transformers")
    sentence_transformers.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", sentence_transformers)
    monkeypatch.setattr("local_ai_hub.embeddings.openvino_device_candidates", lambda *_args: ["NPU"])

    embeddings = EmbeddingModel(
        {
            "models": {
                "embedding": "BAAI/bge-small-en-v1.5",
                "embedding_backend": "openvino",
                "embedding_device": "auto",
            },
            "openvino": {"device_priority": ["NPU"], "cpu_fallback": False},
            "cpu_retrieval": {},
        }
    )

    assert embeddings._load_candidate(0) is True
    assert calls["kwargs"]["model_kwargs"]["compile"] is False  # type: ignore[index]
    assert calls["shape"] == (1, 512)
    assert calls["compiled"] is True
    assert embeddings.active_device == "NPU"


def test_embedding_openvino_npu_pads_tokens_to_static_shape() -> None:
    torch = pytest.importorskip("torch")

    class FakeSentenceTransformer:
        max_seq_length = 8
        prompts: dict[str, str] = {}

        def __init__(self) -> None:
            self.seen_features: dict[str, object] = {}

        def __getitem__(self, _index: int) -> types.SimpleNamespace:
            return types.SimpleNamespace(tokenizer=types.SimpleNamespace(pad_token_id=0))

        def preprocess(self, _texts: list[str], prompt: str | None = None) -> dict[str, object]:
            return {
                "input_ids": torch.tensor([[101, 102, 103]], dtype=torch.long),
                "attention_mask": torch.tensor([[1, 1, 1]], dtype=torch.long),
            }

        def __call__(self, features: dict[str, object]) -> dict[str, object]:
            self.seen_features = features
            return {"sentence_embedding": torch.tensor([[3.0, 4.0]])}

    model = FakeSentenceTransformer()
    encoded = EmbeddingModel._encode_static_npu_batch(model, ["short text"], prompts={}, query=False)

    assert tuple(model.seen_features["input_ids"].shape) == (1, 8)  # type: ignore[union-attr]
    assert tuple(model.seen_features["attention_mask"].shape) == (1, 8)  # type: ignore[union-attr]
    assert model.seen_features["input_ids"][0, -1].item() == 0  # type: ignore[index]
    assert model.seen_features["attention_mask"][0, -1].item() == 0  # type: ignore[index]


def test_embedding_openvino_npu_accepts_mapping_preprocess_features() -> None:
    torch = pytest.importorskip("torch")
    from collections import UserDict

    class FakeSentenceTransformer:
        max_seq_length = 8

        def preprocess(self, texts: list[str]) -> UserDict[str, object]:
            return UserDict(
                {
                    "input_ids": torch.tensor([[1, 2, 3]]),
                    "attention_mask": torch.tensor([[1, 1, 1]]),
                    "modality": "text",
                }
            )

        def tokenize(self, texts: list[str]) -> dict[str, object]:
            raise AssertionError("preprocess mapping should be used directly")

        def __getitem__(self, index: int) -> object:
            return types.SimpleNamespace(tokenizer=types.SimpleNamespace(pad_token_id=0))

        def __call__(self, features: dict[str, object]) -> dict[str, object]:
            return {"sentence_embedding": torch.tensor([[3.0, 4.0]])}

    encoded = EmbeddingModel._encode_static_npu_batch(
        FakeSentenceTransformer(), ["short text"], prompts={}, query=False
    )

    assert encoded.shape == (1, 2)
    assert torch.allclose(torch.from_numpy(encoded), torch.tensor([[0.6, 0.8]]))
    assert torch.allclose(torch.linalg.vector_norm(torch.from_numpy(encoded), dim=1), torch.ones(1))


def test_reranker_device_switch_caches_only_actual_route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Reranker, "_admit_pairs", lambda _self, _pairs, **_kwargs: {})
    from contextlib import nullcontext
    monkeypatch.setattr("local_ai_hub.reranker.auxiliary_call", lambda **_kwargs: nullcontext())
    class SwitchingModel:
        config = type("Config", (), {"_commit_hash": "d" * 40})()

        def __init__(self, device: str):
            self.device = device

        def predict(self, pairs, **_kwargs):
            if self.device == "NPU":
                raise RuntimeError("NPU shape unsupported")
            return [2.0 for _ in pairs]

    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "switch-test", "reranker_backend": "openvino", "reranker_device": "auto"},
        "openvino": {"enabled": True, "cpu_fallback": False},
        "features": {"reranker": True},
        "cache": {"reranker": True},
    })
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: [("openvino", "NPU"), ("openvino", "GPU.0")])
    qualification = _synthetic_reranker_route(reranker, "openvino", "NPU")

    loads: list[str] = []

    def load_candidate(index: int, **_kwargs) -> bool:
        device = ["NPU", "GPU.0"][index]
        loads.append(device)
        if loads.count("NPU") > 1:
            return False
        reranker._candidates = [("openvino", "NPU"), ("openvino", "GPU.0")]
        reranker._candidate_index = index
        reranker._model = SwitchingModel(device)
        reranker.active_backend = "openvino"
        reranker.active_device = device
        return True

    reranker._model = SwitchingModel("NPU")
    reranker.active_backend = "openvino"
    reranker.active_device = "NPU"
    reranker._snapshot_digest_value = qualification["model_digest"]
    reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]
    monkeypatch.setattr(reranker, "_load_candidate", load_candidate)

    result = reranker.rerank("q", ["doc"], qualification=qualification)

    monkeypatch.setattr(reranker, "active_device", "NPU")
    npu_key = __import__("local_ai_hub.cache", fromlist=["stable_hash"]).stable_hash(
        {"identity": reranker._cache_identity(allow_cpu_fallback=False), "q": "q", "d": "doc"}
    )
    monkeypatch.setattr(reranker, "active_device", "GPU.0")
    gpu_key = __import__("local_ai_hub.cache", fromlist=["stable_hash"]).stable_hash(
        {"identity": reranker._cache_identity(allow_cpu_fallback=False), "q": "q", "d": "doc"}
    )
    assert reranker.cache.get(npu_key) is None
    assert reranker.cache.get(gpu_key) == 2.0
    assert result["success"] is True
    assert loads == ["NPU", "GPU.0"]


def test_automatic_embedding_candidates_order_mixed_hardware_and_gate_directml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        hardware,
        "detect_hardware",
        lambda _profile: {
            "npus": [{"vendor": "intel", "name": "Intel AI Boost"}],
            "gpus": [
                {"vendor": "intel", "name": "Intel Arc A770", "integrated": False},
                {"vendor": "intel", "name": "Intel Arc Graphics", "integrated": True},
            ],
        },
    )
    # Deliberately repeat devices to exercise automatic-candidate de-duplication.
    monkeypatch.setattr(
        accelerators,
        "openvino_device_candidates",
        lambda _config, _requested: ["NPU", "GPU.0", "GPU.0", "GPU.1"],
    )
    monkeypatch.setattr(
        accelerators,
        "openvino_runtime",
        lambda: {
            "device_names": {
                "GPU.0": "Intel Arc A770",
                "GPU.1": "Intel(R) Arc(TM) Graphics",
            }
        },
    )
    monkeypatch.setattr(accelerators, "_torch_gpu_route_for_hardware", lambda _gpus: None)

    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: set())
    without_directml = accelerators.automatic_embedding_candidates({})
    assert without_directml == [
        ("openvino", "NPU"),
        ("openvino", "GPU.1"),
        ("openvino", "GPU.0"),
    ]

    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: {"DmlExecutionProvider"})
    monkeypatch.setattr(accelerators, "_dxgi_adapters", lambda: [])
    assert accelerators.automatic_embedding_candidates({}) == [
        ("openvino", "NPU"),
        ("openvino", "GPU.1"),
        ("openvino", "GPU.0"),
        ("onnx-directml", "DmlExecutionProvider"),
    ]


def test_auto_acceleration_pins_actual_integrated_adapter_before_cuda(monkeypatch: pytest.MonkeyPatch):
    snapshot = {
        "npus": [{"vendor": "amd"}],
        "gpus": [
            {"vendor": "nvidia", "name": "NVIDIA GeForce RTX 5070 Ti", "integrated": False},
            {"vendor": "amd", "name": "AMD Radeon(TM) Graphics", "integrated": True},
        ],
    }
    monkeypatch.setattr(hardware, "detect_hardware", lambda _: snapshot)
    monkeypatch.setattr(accelerators, "openvino_device_candidates", lambda *_: [])
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {})
    monkeypatch.setattr(accelerators, "_torch_gpu_route_for_hardware",
                        lambda _: ("sentence-transformers", "cuda"))
    torch = types.SimpleNamespace(cuda=types.SimpleNamespace(
        get_device_name=lambda _: "NVIDIA GeForce RTX 5070 Ti", device_count=lambda: 1),
        version=types.SimpleNamespace(hip=None))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(accelerators, "_onnx_providers",
                        lambda: {"DmlExecutionProvider", "VitisAIExecutionProvider"})
    monkeypatch.setattr(accelerators, "_dxgi_adapters", lambda: [
        {"device_id": 0, "vendor": "nvidia", "name": "NVIDIA GeForce RTX 5070 Ti"},
        {"device_id": 1, "vendor": "amd", "name": "AMD Radeon(TM) Graphics"},
    ])

    expected = [
        ("onnx-vitisai", "VitisAIExecutionProvider"),
        ("onnx-directml", "DmlExecutionProvider:1"),
        ("sentence-transformers", "cuda"),
        ("onnx-directml", "DmlExecutionProvider:0"),
    ]
    assert accelerators.automatic_embedding_candidates({}) == expected
    config = {"models": {"embedding_backend": "auto", "embedding_device": "auto",
                         "reranker_backend": "auto", "reranker_device": "auto"}}
    assert EmbeddingModel(config)._candidate_specs() == expected + [("sentence-transformers", "cpu")]
    assert Reranker(config)._candidate_specs() == [
        ("torch" if backend == "sentence-transformers" else backend, device)
        for backend, device in expected
    ] + [("torch", "cpu")]


def test_openvino_device_type_beats_ambiguous_names(monkeypatch):
    monkeypatch.setattr(hardware, "detect_hardware", lambda _: {"gpus": []})
    monkeypatch.setattr(accelerators, "openvino_device_candidates", lambda *_: ["GPU.0", "GPU.1"])
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {
        "device_names": {"GPU.0": "Intel Graphics", "GPU.1": "Intel Graphics"},
        "device_types": {"GPU.0": "Type.DISCRETE", "GPU.1": "Type.INTEGRATED"},
    })
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: set())
    assert accelerators.automatic_embedding_candidates({}) == [
        ("openvino", "GPU.1"), ("openvino", "GPU.0"),
    ]

def test_pinned_directml_options_and_fail_closed_readback(monkeypatch):
    class SessionOptions:
        pass

    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(
        SessionOptions=SessionOptions,
        ExecutionMode=types.SimpleNamespace(ORT_SEQUENTIAL="sequential"),
    ))
    options = accelerators.onnx_model_kwargs("DmlExecutionProvider:1")
    assert options["provider"] == "DmlExecutionProvider"
    assert options["provider_options"] == {"device_id": "1"}
    assert options["session_options"].enable_mem_pattern is False
    assert options["session_options"].execution_mode == "sequential"
    assert options["use_io_binding"] is False
    assert accelerators.onnx_model_kwargs("DmlExecutionProvider") == {"provider": "DmlExecutionProvider"}

    session = types.SimpleNamespace(
        get_providers=lambda: ["DmlExecutionProvider", "CPUExecutionProvider"],
        get_provider_options=lambda: {"DmlExecutionProvider": {"device_id": "1"}},
    )
    transformer = types.SimpleNamespace(session=session)
    accelerators.verify_pinned_onnx_device(transformer, "DmlExecutionProvider:1")
    with pytest.raises(RuntimeError, match="different physical adapter"):
        accelerators.verify_pinned_onnx_device(transformer, "DmlExecutionProvider:0")
    session.get_providers = lambda: ["CPUExecutionProvider"]
    with pytest.raises(RuntimeError, match="could not be activated"):
        accelerators.verify_pinned_onnx_device(transformer, "DmlExecutionProvider:1")


def test_vendor_ort_observed_version_supports_vitis_admission(monkeypatch):
    from local_ai_hub.auxiliary_execution import auxiliary_identity
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(__version__="1.23.1"))
    execution = auxiliary_identity(model_digest="a" * 64, provider="onnx-vitisai",
                                   device="VitisAIExecutionProvider", payload={"input": ["hello"]},
                                   contract="embedding-v1")
    assert execution["runtime_version"] == "1.23.1"


def test_openvino_probe_preserves_driver_device_type(monkeypatch):
    from local_ai_hub import _openvino_probe
    core = types.SimpleNamespace(
        available_devices=["GPU.0", "GPU.1", "NPU"],
        get_property=lambda device, key: (
            "Intel Graphics" if key == "FULL_DEVICE_NAME" else
            "Type.DISCRETE" if device == "GPU.0" else "Type.INTEGRATED"
        ),
    )
    monkeypatch.setitem(sys.modules, "openvino", types.SimpleNamespace(Core=lambda: core, __version__="2026.1"))
    inventory = _openvino_probe.inventory()
    assert inventory["device_types"] == {"GPU.0": "Type.DISCRETE", "GPU.1": "Type.INTEGRATED"}

@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_auto_npu_compile_rejection_loads_same_model_on_integrated_gpu(kind, monkeypatch, tmp_path):
    routes = [("openvino", "NPU"), ("openvino", "GPU.0"),
              ("sentence-transformers", "cuda")]
    calls = []

    class FakeModel:
        prompts = {}
        max_seq_length = 512

        def __init__(self, model_name, **kwargs):
            device = kwargs["model_kwargs"]["device"]
            calls.append((model_name, device))
            self.transformers_model = types.SimpleNamespace(
                reshape=lambda *_: None, compile=self._compile_npu,
                config=types.SimpleNamespace(max_position_embeddings=512),
            )
            self.auto_model = self.transformers_model

        def _compile_npu(self):
            raise RuntimeError("NPU shape is unsupported")

        def __getitem__(self, _index):
            return self

    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(
        SentenceTransformer=FakeModel, CrossEncoder=FakeModel))
    monkeypatch.setattr("local_ai_hub.embeddings.automatic_embedding_candidates", lambda _: routes.copy())
    monkeypatch.setattr("local_ai_hub.reranker.automatic_embedding_candidates", lambda _: routes.copy())
    cfg = {"server": {"state_dir": str(tmp_path)}, "models": {
        "embedding": "BAAI/bge-small-en-v1.5", "embedding_backend": "auto", "embedding_device": "auto",
        "reranker": "BAAI/bge-reranker-base", "reranker_backend": "auto", "reranker_device": "auto",
    }}
    instance = EmbeddingModel(cfg) if kind == "embedding" else Reranker(cfg)
    assert (instance._ensure_st_model() if kind == "embedding" else instance._ensure_model())
    assert instance.active_device == "GPU.0"
    assert calls == [(instance.model_name, "npu"), (instance.model_name, "gpu.0")]


def test_embedding_passes_pinned_directml_adapter_options(monkeypatch, tmp_path):
    calls = []

    class FakeModel:
        prompts = {}
        max_seq_length = 512
        auto_model = types.SimpleNamespace(
            config=types.SimpleNamespace(max_position_embeddings=512),
            session=types.SimpleNamespace(
                get_providers=lambda: ["DmlExecutionProvider", "CPUExecutionProvider"],
                get_provider_options=lambda: {"DmlExecutionProvider": {"device_id": "1"}},
            ),
        )

        def __init__(self, model_name, **kwargs):
            calls.append((model_name, kwargs))

        def __getitem__(self, _index):
            return self

    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=FakeModel))
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(
        SessionOptions=type("SessionOptions", (), {}),
        ExecutionMode=types.SimpleNamespace(ORT_SEQUENTIAL="sequential"),
    ))
    cfg = {"server": {"state_dir": str(tmp_path)}, "models": {
        "embedding": "BAAI/bge-small-en-v1.5", "embedding_backend": "auto",
        "embedding_device": "DmlExecutionProvider:1",
    }}
    embedding = EmbeddingModel(cfg)
    assert embedding._load_candidate(0), embedding._load_error
    assert embedding.active_device == "DmlExecutionProvider:1"
    assert calls[0][0] == embedding.model_name
    assert calls[0][1]["model_kwargs"]["provider_options"] == {"device_id": "1"}
