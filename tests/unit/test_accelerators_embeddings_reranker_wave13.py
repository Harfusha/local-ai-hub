from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

import local_ai_hub.accelerators as accelerators
from local_ai_hub.accelerators import (
    accelerator_status,
    openvino_cache_dir,
    openvino_device_candidates,
)
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.reranker import Reranker


def _synthetic_reranker_route(reranker: Reranker, backend: str, device: str) -> dict[str, object]:
    """Install explicit synthetic evidence for an isolated dispatch fixture."""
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
    reranker._snapshot_digest_value = qualification["model_digest"]
    reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]
    reranker.active_backend = backend
    reranker.active_device = device
    return qualification


def test_accelerator_status_malformed_config() -> None:
    # Malformed config sections must not crash accelerator_status
    status = accelerator_status({"models": None, "openvino": None})
    assert isinstance(status, dict)
    assert "embedding" in status
    assert "reranker" in status
    assert status["embedding"]["backend"] == "auto"
    assert status["embedding"]["candidates"] == [("sentence-transformers", "cpu")]

    # Embedded null byte in cache_dir
    assert openvino_cache_dir({"openvino": {"cache_dir": "bad\0cache"}}) is None
    assert openvino_cache_dir({"openvino": None}) is None


def test_intel_only_accelerator_status_does_not_import_torch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {"available": True, "devices": ["NPU"]})
    monkeypatch.setattr(accelerators, "openvino_device_candidates", lambda *_args: ["NPU"])
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: set())
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda *_args, **_kwargs: {
        "gpus": [{"vendor": "intel", "integrated": True}], "npus": []
    })
    monkeypatch.setattr(accelerators, "_torch_gpu_route", lambda: pytest.fail("Torch probe should be skipped"))

    status = accelerator_status({"models": {"embedding_backend": "auto", "embedding_device": "auto"}})

    assert status["embedding"]["torch_gpu_available"] is False
    assert status["embedding"]["candidates"] == [
        ("openvino", "NPU"), ("sentence-transformers", "cpu"),
    ]


def test_embedding_model_init_malformed_config() -> None:
    # All sub-tables None should not raise AttributeError
    emb = EmbeddingModel({"models": None, "server": None, "features": None, "cpu_retrieval": None, "cache": None})
    assert emb.model_name == "qwen3-embedding:0.6b"
    assert emb.device == "cpu"
    assert emb.max_seq_length >= 128
    assert emb.batch_size >= 1

    # Invalid string / bool in numeric config fields
    emb2 = EmbeddingModel({"cpu_retrieval": {"embedding_max_seq_length": "invalid", "embedding_batch_size": True}})
    assert emb2.max_seq_length == 8192
    assert emb2.batch_size == 32

    # Invalid model identifiers are rejected without changing their identity.
    emb3 = EmbeddingModel({"models": {"embedding": "test\0model\0name"}})
    assert "\0" not in emb3.model_name
    assert emb3.model_name == ""


def test_reranker_init_and_candidate_specs_malformed_config() -> None:
    # Candidate specs with None openvino config
    rr = Reranker({"openvino": None, "models": None})
    specs = rr._candidate_specs()
    assert isinstance(specs, list)
    assert len(specs) >= 1
    assert specs[0][0] == "torch"

    # Invalid model identifiers are rejected.
    rr2 = Reranker({"models": {"reranker": "bge\0reranker\0test"}})
    assert "\0" not in rr2.model_name
    assert rr2.model_name == ""


def test_openvino_npu_reranker_uses_static_shape_before_compile() -> None:
    rr = Reranker({
        "models": {"reranker": "test-reranker", "reranker_backend": "openvino", "reranker_device": "NPU"},
        "cpu_retrieval": {"reranker_batch_size": 8, "reranker_max_length": 384},
    })
    rr._candidate_specs = lambda: [("openvino", "NPU")]
    ov_model = MagicMock()
    cross_encoder = MagicMock(transformers_model=ov_model)
    cross_encoder_factory = MagicMock(return_value=cross_encoder)
    sentence_transformers = MagicMock(CrossEncoder=cross_encoder_factory)

    with patch.dict("sys.modules", {"sentence_transformers": sentence_transformers}):
        with patch(
            "local_ai_hub.reranker.load_model",
            side_effect=lambda _owner, *, uses_cuda, factory: factory(),
        ):
            assert rr._load_candidate(0)

    model_kwargs = cross_encoder_factory.call_args.kwargs["model_kwargs"]
    assert model_kwargs == {"device": "npu", "compile": False}
    ov_model.reshape.assert_called_once_with(8, 384)
    ov_model.compile.assert_called_once_with()


def test_openvino_npu_reranker_predict_pads_partial_static_batch() -> None:
    rr = Reranker({
        "models": {"reranker_backend": "openvino", "reranker_device": "NPU"},
        "cpu_retrieval": {"reranker_max_length": 384, "reranker_batch_size": 8},
    })
    rr.active_backend = "openvino"
    rr.active_device = "NPU"
    rr._model = MagicMock()
    qualification = _synthetic_reranker_route(rr, "openvino", "NPU")
    rr._ensure_model = MagicMock(return_value=True)
    rr._model.predict.return_value = list(range(8))
    pairs = [("query", "document one"), ("query", "document two")]

    with patch("local_ai_hub.auxiliary_execution.importlib.metadata.version", return_value="synthetic"):
        assert rr._predict(pairs, priority=1, qualification=qualification) == [0, 1]

    rr._model.predict.assert_called_once_with(
        pairs + [pairs[-1]] * 6,
        batch_size=8,
        show_progress_bar=False,
        processing_kwargs={
            "text": {"padding": "max_length", "max_length": 384, "truncation": True}
        },
    )


def test_qualified_openvino_npu_reranker_does_not_load_unqualified_cpu_fallback() -> None:
    rr = Reranker({
        "models": {"reranker": "test-reranker", "reranker_backend": "openvino", "reranker_device": "NPU"},
        "openvino": {"cpu_fallback": True},
    })
    rr._candidate_specs = lambda: [("openvino", "NPU"), ("torch", "cpu")]
    qualification = _synthetic_reranker_route(rr, "openvino", "NPU")
    loads: list[int] = []
    rr._load_candidate = lambda index, **_kwargs: loads.append(index) and False

    assert rr._ensure_model(qualification=qualification) is False
    assert loads == [0]


def test_embedding_encode_discovers_accelerator_candidates_once_per_request() -> None:
    embedding = EmbeddingModel({
        "models": {"embedding_backend": "auto", "embedding_device": "auto"},
        "cache": {"embeddings": False},
    })
    candidates = [("sentence-transformers", "cuda:0"), ("sentence-transformers", "cpu")]
    embedding._candidate_specs = MagicMock(return_value=candidates)
    embedding._claim_embedding_gpu = MagicMock(return_value=None)
    embedding._encode_uncached = MagicMock(return_value={
        "success": True, "embeddings": [[1.0]], "computed": 1,
    })
    embedding.flight_group.do = lambda _key, work: (work(), False)

    def uses_cuda(_backend, device):
        return str(device).lower().startswith("cuda")

    with patch("local_ai_hub.embeddings.uses_torch_cuda", side_effect=uses_cuda):
        result = embedding.encode(["candidate probe test"])

    assert result["success"] is True
    assert embedding._candidate_specs.call_count == 1


def test_explicit_cuda_embedding_does_not_add_cpu_fallback() -> None:
    embedding = EmbeddingModel({
        "models": {"embedding_backend": "sentence-transformers", "embedding_device": "cuda"},
    })

    assert embedding._candidate_specs() == [("sentence-transformers", "cuda")]


def test_automatic_embedding_route_keeps_cpu_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    embedding = EmbeddingModel({"models": {"embedding_backend": "auto", "embedding_device": "auto"}})
    monkeypatch.setattr(
        "local_ai_hub.embeddings.automatic_embedding_candidates",
        lambda _config: [("sentence-transformers", "cuda:0")],
    )

    assert embedding._candidate_specs() == [
        ("sentence-transformers", "cuda:0"),
        ("sentence-transformers", "cpu"),
    ]


def test_explicit_openvino_embedding_cpu_fallback_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("local_ai_hub.embeddings.openvino_device_candidates", lambda *_args: ["NPU"])
    strict = EmbeddingModel({"models": {"embedding_backend": "openvino", "embedding_device": "NPU"}})
    fallback = EmbeddingModel({
        "models": {"embedding_backend": "openvino", "embedding_device": "NPU"},
        "openvino": {"cpu_fallback": True},
    })

    assert strict._candidate_specs() == [("openvino", "NPU")]
    assert fallback._candidate_specs() == [("openvino", "NPU"), ("sentence-transformers", "cpu")]


def test_explicit_openvino_reranker_cpu_fallback_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("local_ai_hub.reranker.openvino_device_candidates", lambda *_args: ["NPU"])
    strict = Reranker({"models": {"reranker_backend": "openvino", "reranker_device": "NPU"}})
    fallback = Reranker({
        "models": {"reranker_backend": "openvino", "reranker_device": "NPU"},
        "openvino": {"cpu_fallback": True},
    })

    assert strict._candidate_specs() == [("openvino", "NPU")]
    assert fallback._candidate_specs() == [("openvino", "NPU"), ("torch", "cpu")]


def test_embedding_status_exposes_fallback_reason(tmp_path: Path) -> None:
    embedding = EmbeddingModel({"server": {"state_dir": str(tmp_path)}})
    embedding._fallback_reason = "OpenVINO/NPU model load failed"

    assert embedding.status()["fallback_reason"] == "OpenVINO/NPU model load failed"


def test_reranker_status_exposes_fallback_reason(tmp_path: Path) -> None:
    reranker = Reranker({"server": {"state_dir": str(tmp_path)}})
    reranker._fallback_reason = "OpenVINO/NPU model load failed"

    assert reranker.status()["fallback_reason"] == "OpenVINO/NPU model load failed"


def test_accelerator_status_reports_explicit_backend_and_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {"available": False, "devices": []})
    monkeypatch.setattr(accelerators, "openvino_device_candidates", lambda *_args: ["NPU"])
    monkeypatch.setattr(accelerators, "automatic_embedding_candidates", lambda _config: [("openvino", "NPU")])
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: set())
    monkeypatch.setattr(accelerators, "_torch_gpu_route", lambda: None)

    status = accelerator_status({
        "models": {
            "embedding_backend": "sentence-transformers", "embedding_device": "cuda",
            "reranker_backend": "torch", "reranker_device": "cpu",
        },
    })

    assert status["embedding"]["candidates"] == [("sentence-transformers", "cuda")]
    assert status["reranker"]["candidates"] == [("torch", "cpu")]


def test_accelerator_status_respects_auto_device_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {"available": False, "devices": []})
    monkeypatch.setattr(accelerators, "openvino_device_candidates", lambda *_args: ["NPU"])
    monkeypatch.setattr(accelerators, "automatic_embedding_candidates", lambda _config: [("openvino", "NPU")])
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: set())
    monkeypatch.setattr(accelerators, "_torch_gpu_route", lambda: None)

    status = accelerator_status({
        "models": {
            "embedding_backend": "auto", "embedding_device": "cpu",
            "reranker_backend": "auto", "reranker_device": "cpu",
        },
    })

    assert status["embedding"]["candidates"] == [("sentence-transformers", "cpu")]
    assert status["reranker"]["candidates"] == [("torch", "cpu")]


@pytest.mark.parametrize(
    ("backend", "device", "openvino_config", "expected_fallback"),
    [
        ("torch", "cuda", None, False),
        ("auto", "auto", None, True),
        ("torch", "cpu", None, True),
        ("openvino", "NPU", None, False),
        ("openvino", "NPU", {"cpu_fallback": True}, True),
    ],
)
def test_reranker_default_cpu_fallback_matches_route_policy(
    tmp_path: Path, backend: str, device: str,
    openvino_config: dict[str, bool] | None, expected_fallback: bool,
) -> None:
    config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker_backend": backend, "reranker_device": device},
    }
    if openvino_config is not None:
        config["openvino"] = openvino_config
    reranker = Reranker(config)
    captured: dict[str, object] = {}
    route_backend = "torch" if backend == "auto" else backend
    route_device = "cpu" if device == "auto" else device
    qualification = _synthetic_reranker_route(reranker, route_backend, str(route_device))
    reranker._model = object()
    reranker._needs_gpu_admission = lambda: False
    reranker._rerank_without_admission = lambda *_args, **kwargs: (
        captured.update(kwargs) or {"success": True, "results": []}
    )

    assert reranker.rerank("query", ["document"], qualification=qualification)["success"] is True
    assert captured["allow_cpu_fallback"] is expected_fallback


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_onnx_candidate_does_not_retry_remote_when_downloads_allowed(kind, monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    factory = MagicMock(side_effect=OSError("not cached"))
    module = MagicMock(SentenceTransformer=factory, CrossEncoder=factory)
    cfg = {"models": {kind: "uncached-model", "allow_hf_downloads": True}}
    model = EmbeddingModel(cfg) if kind == "embedding" else Reranker(cfg)
    model._candidate_specs = MagicMock(return_value=[("onnx-directml", "DmlExecutionProvider")])
    with patch.dict("sys.modules", {"sentence_transformers": module}), patch(
        "local_ai_hub.reranker.load_model", side_effect=lambda _owner, *, uses_cuda, factory: factory()
    ):
        assert model._load_candidate(0) is False
    if kind == "reranker":
        # ONNX requires a verified local snapshot before invoking CrossEncoder.
        assert factory.call_count == 0
        return
    assert factory.call_count >= 1
    assert all(call.kwargs.get("local_files_only") is True for call in factory.call_args_list)


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_onnx_trained_model_resolution_does_not_download(kind):
    names = {"embedding": "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
             "reranker": "BAAI/bge-reranker-v2-m3"}
    model = (EmbeddingModel if kind == "embedding" else Reranker)(
        {"models": {kind: names[kind], "allow_hf_downloads": True,
                    f"{kind}_revision": "a" * 40, f"{kind}_sha256": "b" * 64}}
    )
    model._candidate_specs = MagicMock(return_value=[("onnx-directml", "DmlExecutionProvider")])
    with patch("local_ai_hub.trained_models.download_trained_model", side_effect=OSError("not cached")) as download:
        assert model._load_candidate(0) is False
    assert download.call_args.kwargs["allow_download"] is False


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_non_onnx_trained_model_respects_download_setting(kind):
    names = {"embedding": "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
             "reranker": "BAAI/bge-reranker-v2-m3"}
    model = (EmbeddingModel if kind == "embedding" else Reranker)(
        {"models": {kind: names[kind], "allow_hf_downloads": True,
                    f"{kind}_revision": "a" * 40, f"{kind}_sha256": "b" * 64}}
    )
    backend = "sentence-transformers" if kind == "embedding" else "torch"
    model._candidate_specs = MagicMock(return_value=[(backend, "cpu")])
    with patch("huggingface_hub.snapshot_download", side_effect=[FileNotFoundError("not cached"), OSError("download failed")]) as download:
        assert model._load_candidate(0) is False
    assert [call.kwargs["local_files_only"] for call in download.call_args_list] == [True, False]


def test_onnx_reranker_cached_snapshot_stays_local(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    repo = tmp_path / "hub" / "models--example--reranker"
    snapshot = repo / "snapshots" / ("a" * 40)
    snapshot.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("a" * 40, encoding="ascii")
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"fixture")
    export = tmp_path / "export"
    export.mkdir()
    (export / "model.onnx").write_bytes(b"synthetic onnx")
    factory = MagicMock(return_value=MagicMock())
    reranker = Reranker({"models": {"reranker": "example/reranker", "allow_hf_downloads": True}})
    reranker._candidate_specs = MagicMock(return_value=[("onnx-directml", "DmlExecutionProvider")])
    with patch.dict("sys.modules", {"sentence_transformers": MagicMock(CrossEncoder=factory),
                                    "optimum": MagicMock(), "optimum.onnxruntime": MagicMock()}), patch(
        "local_ai_hub.onnx_export_cache.OnnxExportCache.export", return_value=MagicMock(path=export)
    ), patch(
        "local_ai_hub.reranker.load_model", side_effect=lambda _owner, *, uses_cuda, factory: factory()
    ):
        assert reranker._load_candidate(0) is True, reranker._load_error
    assert factory.call_count == 1
    assert Path(factory.call_args.args[0]) == export
    assert all(call.kwargs.get("local_files_only") is True for call in factory.call_args_list)


def test_onnx_reranker_reuses_local_source_and_artifact_verification_across_loads(monkeypatch, tmp_path):
    import local_ai_hub.reranker as module
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"fixture")
    export = tmp_path / "export"
    export.mkdir()
    artifact = export / "model.onnx"
    artifact.write_bytes(b"synthetic onnx")
    factory = MagicMock(return_value=MagicMock())
    reranker = Reranker({"server": {"state_dir":str(tmp_path / "state")}, "models": {"reranker":"example/reranker"}})
    reranker._candidate_specs = MagicMock(return_value=[("onnx-directml", "DmlExecutionProvider")])
    monkeypatch.setattr(reranker, "_local_snapshot_for_model", lambda: snapshot)
    source_raw, artifact_raw = module._snapshot_digest, module._onnx_file_digest
    source_hashes, artifact_hashes = [], []
    monkeypatch.setattr(module, "_snapshot_digest", lambda path: source_hashes.append(path) or source_raw(path))
    monkeypatch.setattr(module, "_onnx_file_digest", lambda path: artifact_hashes.append(path) or artifact_raw(path))
    with patch.dict("sys.modules", {"sentence_transformers": MagicMock(CrossEncoder=factory),
                                    "optimum": MagicMock(), "optimum.onnxruntime": MagicMock()}), patch(
        "local_ai_hub.onnx_export_cache.OnnxExportCache.export", return_value=MagicMock(path=export)
    ), patch("local_ai_hub.reranker.load_model", side_effect=lambda _owner, *, uses_cuda, factory: factory()):
        assert reranker._load_candidate(0) is True, reranker._load_error
        assert reranker._load_candidate(0) is True, reranker._load_error
        assert source_hashes == [snapshot] and artifact_hashes == [artifact]
        # Mutation during load is still detected even though mtime is restored.
        def change_during_load(*args, **kwargs):
            info = artifact.stat()
            artifact.write_bytes(b"corrupted onnx")
            os.utime(artifact, ns=(info.st_atime_ns, info.st_mtime_ns))
            return MagicMock()
        factory.side_effect = change_during_load
        assert reranker._load_candidate(0) is False
        assert "changed while CrossEncoder loaded" in reranker._load_error
        assert len(source_hashes) == 1 and len(artifact_hashes) == 2


def test_onnx_embedding_missing_model_does_not_substitute_different_model():
    factory = MagicMock(side_effect=[OSError("model not cached"), MagicMock()])
    model = EmbeddingModel({"models": {"embedding": "missing-model"}})
    model._candidate_specs = MagicMock(return_value=[("onnx-directml", "DmlExecutionProvider")])
    with patch.dict("sys.modules", {"sentence_transformers": MagicMock(SentenceTransformer=factory)}):
        assert model._load_candidate(0) is False
    assert factory.call_count == 1
