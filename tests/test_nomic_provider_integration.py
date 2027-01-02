"""Nomic provider wiring and vector-space isolation without a native runtime."""
from __future__ import annotations

from types import SimpleNamespace
import pytest

from local_ai_hub import nomic_candidate_execution as candidate
from local_ai_hub import nomic_managed_retrieval
from local_ai_hub.nomic_retrieval_config import (
    NOMIC_CPU_OPERATOR_UNQUALIFIED, nomic_cpu_operator_unqualified,
    nomic_cpu_retrieval_declared, nomic_cpu_retrieval_space_id,
)
from local_ai_hub.model_capability_matrix import current_embedding_retrieval_route
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_owner import NOMIC_CUDA_BUILD, NOMIC_CUDA_ENGINE_SHA256
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
from local_ai_hub.rag_index import RAGIndexMixin
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.service_repository import ServiceRepositoryMixin


def test_cpu_managed_route_binds_portable_capabilities_before_qualification(monkeypatch):
    from local_ai_hub import model_capability_matrix

    portable_digest = "a" * 64
    calls = []
    monkeypatch.setattr(nomic_managed_retrieval, "nomic_cpu_retrieval_declared", lambda _config: True)
    monkeypatch.setattr("local_ai_hub.nomic_retrieval_config.nomic_cpu_owner_config", lambda _config: {})
    monkeypatch.setattr(model_capability_matrix, "load_capability_evidence", lambda _config: {})

    def cell(_config, _qualifications, _hosts, *, portable_cpu_capabilities_sha256):
        calls.append(portable_cpu_capabilities_sha256)
        return {"state": "green" if portable_cpu_capabilities_sha256 == portable_digest else "pending"}

    monkeypatch.setattr(model_capability_matrix, "_embedding_retrieval_cell", cell)
    config = {"nomic_cpu_retrieval": {"cpu_capabilities_sha256": portable_digest}}
    assert nomic_managed_retrieval.qualified_nomic_cpu_retrieval_route(
        config, operation="query", language="en"
    ) is None
    assert calls == [portable_digest]

    config["nomic_cpu_retrieval"]["cpu_capabilities_sha256"] = "b" * 64
    assert nomic_managed_retrieval.qualified_nomic_cpu_retrieval_route(
        config, operation="query", language="en"
    ) is None
    assert calls == [portable_digest, "b" * 64]


def _config() -> dict:
    entry = {
        "embedding": True,
        "model_filename": NOMIC_Q5_FILENAME,
        "model_sha256": NOMIC_Q5_SHA256,
        "served_model": "nomic-test",
        "url": "http://127.0.0.1:18776",
        "context_length": 512,
        "batch_size": 512,
        "ubatch_size": 512,
        "parallel": 1,
        "cache_type_k": "f16",
        "cache_type_v": "f16",
        "fit": "off",
    }
    return {
        "features": {"rag": True, "local_models": True},
        "models": {
            "embedding": NOMIC_V2_MOE_MODEL,
            "embedding_backend": "llama_cpp",
            "embedding_device": "cuda:0",
            "embedding_url": entry["url"],
            "embedding_digest": NOMIC_Q5_SHA256,
            "embedding_dimension": 256,
            "embedding_normalized": True,
            "embedding_input_protocol": nomic_input_protocol_id(256),
        },
        "llama_cpp": {
            "mode": "on",
            "backend": "cuda",
            "managed_model_logicals": [NOMIC_V2_MOE_MODEL],
            "models": {NOMIC_V2_MOE_MODEL: entry},
            "lazy_load_models": True,
            "managed_with_ollama": False,
            "fallback_to_ollama": False,
            "allow_cpu_fallback": False,
        },
        "cpu_retrieval": {"embedding_max_seq_length": 512, "embedding_batch_size": 64},
    }


def _receipt(vectors: list[list[float]]) -> dict:
    return {
        "success": True,
        "model_digest": NOMIC_Q5_SHA256,
        "engine_sha256": NOMIC_CUDA_ENGINE_SHA256,
        "build_info": NOMIC_CUDA_BUILD,
        "embedding_backend": "llama_cpp",
        "embedding_device": "cuda:0",
        "cleanup_confirmed": True,
        "embeddings": vectors,
    }


def _route() -> dict:
    return {
        "operation": "document",
        "language": "cs",
        "model": NOMIC_V2_MOE_MODEL,
        "backend": "llama_cpp",
        "device": "cuda:0",
        "model_digest": NOMIC_Q5_SHA256,
        "runtime_fingerprint": "a" * 64,
        "embedding_space_id": "b" * 64,
        "qualification_id": "c" * 64,
        "paired_qualification_id": "d" * 64,
        "host_fingerprint": "e" * 64,
    }


def _production(vectors: list[list[float]], route: dict | None = None) -> dict:
    route = route or _route()
    return {
        "success": True,
        "model": NOMIC_V2_MOE_MODEL,
        "backend": "llama_cpp",
        "device": "cuda:0",
        "model_digest": NOMIC_Q5_SHA256,
        "embedding_input_protocol": nomic_input_protocol_id(256),
        "embedding_dimension": 256,
        "normalized": True,
        "degraded": False,
        "runtime_fingerprint": route["runtime_fingerprint"],
        "embedding_space_id": route["embedding_space_id"],
        "qualification_id": route["qualification_id"],
        "paired_qualification_id": route["paired_qualification_id"],
        "host_fingerprint": route["host_fingerprint"],
        "cleanup_confirmed": True,
        "embeddings": vectors,
    }


def test_provider_adapter_issues_nomic_space_only_after_exact_owner_result(monkeypatch):
    calls = []

    def run(embedder, texts, **kwargs):
        calls.append((embedder, texts, kwargs))
        return _production([[1.0] + [0.0] * 255 for _ in texts], kwargs["retrieval_route"])

    route = _route()
    monkeypatch.setattr(nomic_managed_retrieval, "qualified_nomic_retrieval_route", lambda *a, **k: route)
    monkeypatch.setattr(candidate, "_run_owned_nomic", run)
    embedder = SimpleNamespace(config=_config(), model_name=NOMIC_V2_MOE_MODEL,
                               backend="llama_cpp", device="cuda:0")
    result = candidate.run_nomic_embedding_provider(
        embedder, ["document text"], query=False, priority=3,
        wait_timeout_seconds=45.0, language="cs",
    )

    assert result["success"] is True
    assert result["candidate_only"] is False
    assert result["production_authorized"] is True
    assert result["embedding_space_id"]
    assert result["embedding_dimension"] == 256
    assert result["embedding_normalized"] is True
    assert result["embedding_input_protocol"] == nomic_input_protocol_id(256)
    assert result["fallback"] is False
    assert calls[0][2]["expected_model_digest"] == NOMIC_Q5_SHA256
    assert calls[0][2]["expected_backend"] == "llama_cpp"
    assert calls[0][2]["expected_device"] == "cuda:0"
    assert calls[0][2]["retrieval_route"] == route
    assert calls[0][2]["wait_timeout_seconds"] == 30.0


def test_provider_adapter_rejects_wrong_runtime_receipt_without_vectors(monkeypatch):
    invalid = _receipt([[0.0] * 256])
    invalid["model_digest"] = "0" * 64
    monkeypatch.setattr(nomic_managed_retrieval, "qualified_nomic_retrieval_route", lambda *a, **k: _route())
    monkeypatch.setattr(candidate, "_run_owned_nomic", lambda *a, **k: invalid)
    embedder = SimpleNamespace(config=_config(), model_name=NOMIC_V2_MOE_MODEL,
                               backend="llama_cpp", device="cuda:0")

    result = candidate.run_nomic_embedding_provider(
        embedder, ["document text"], query=False,
    )

    assert result["success"] is False
    assert result["error_code"] == "nomic_provider_receipt_mismatch"
    assert result["fallback"] is False
    assert "embeddings" not in result


def test_service_embedding_path_dispatches_exact_nomic_provider(monkeypatch):
    calls = []

    def run(embedder, texts, **kwargs):
        calls.append((texts, kwargs))
        return _production([[1.0] + [0.0] * 255 for _ in texts], kwargs["retrieval_route"])

    monkeypatch.setattr(nomic_managed_retrieval, "qualified_nomic_retrieval_route", lambda *a, **k: _route())
    monkeypatch.setattr(candidate, "_run_owned_nomic", run)
    embedder = object.__new__(EmbeddingModel)
    embedder.config = _config()
    embedder.model_name = NOMIC_V2_MOE_MODEL
    embedder.backend = "llama_cpp"
    embedder.device = "cuda:0"
    service = object.__new__(ServiceRepositoryMixin)
    service.config = embedder.config
    service.embeddings = embedder

    result = service._embed_with_owner(["document text"], query=False, language="cs")

    assert result["success"] is True
    assert result["embedding_space_id"]
    assert calls and calls[0][1]["expected_device"] == "cuda:0"


def test_provider_refuses_missing_paired_qualification_before_native_work(monkeypatch):
    calls = []
    monkeypatch.setattr(nomic_managed_retrieval, "qualified_nomic_retrieval_route", lambda *a, **k: None)
    monkeypatch.setattr(candidate, "_run_owned_nomic", lambda *a, **k: calls.append((a, k)))
    embedder = SimpleNamespace(config=_config(), model_name=NOMIC_V2_MOE_MODEL,
                               backend="llama_cpp", device="cuda:0")

    result = candidate.run_nomic_embedding_provider(embedder, ["document text"], query=False)

    assert result["success"] is False
    assert result["production_authorized"] is False
    assert result["fallback"] is False
    assert result["request_not_sent"] is True
    assert calls == []


def test_cpu_qualified_route_never_borrows_cuda_owner_or_reservation(monkeypatch):
    cpu_route = {**_route(), "device": "cpu", "embedding_space_id": "f" * 64}
    calls = []
    config = _config()
    config["models"]["embedding_device"] = "cpu"
    monkeypatch.setattr(nomic_managed_retrieval, "qualified_nomic_retrieval_route",
                        lambda *a, **k: cpu_route)
    monkeypatch.setattr(candidate, "_run_owned_nomic", lambda *a, **k: calls.append((a, k)))
    embedder = SimpleNamespace(config=config, model_name=NOMIC_V2_MOE_MODEL,
                               backend="llama_cpp", device="cpu")
    result = nomic_managed_retrieval.run_nomic_managed_retrieval(
        embedder, ["document text"], query=False, priority=3,
        wait_timeout_seconds=20.0, cancel_event=None, language="cs")
    assert result["error_code"] == "nomic_runtime_result_unavailable"
    assert result["operation_not_started"] is True
    assert result["production_authorized"] is False
    assert len(calls) == 1 and calls[0][1]["expected_device"] == "cpu"


def test_nomic_grouping_preserves_interleaved_languages_across_batches():
    store = object.__new__(RAGIndexMixin)
    seeds = [(f"row {index}", {**_route(), "language": "en" if index % 2 else "cs"})
             for index in range(130)]
    batches, fits, returned = [], [], []

    def fits_once(part):
        fits.append(part)
        return True

    def prepare(texts, splitter, language, **kwargs):
        batches.append((language, len(texts)))
        groups = [splitter([text], fits_once, require_fit=True) for text in texts]
        returned.extend(groups)
        return {**_route(), "language": language, "success": True, "cleanup_confirmed": True, "chunks": groups}

    store.services = SimpleNamespace(prepare_nomic_document_chunks=prepare)
    result = store._prepare_nomic_chunk_groups(seeds)
    assert batches == [("cs", 64), ("cs", 1), ("en", 64), ("en", 1)]
    assert len(fits) == 130
    returned[0].clear()
    assert result == {"success": True, "chunks": [[text] for text, _ in seeds]}


def test_cpu_document_splitter_preserves_exact_round_trip_and_token_gate():
    from local_ai_hub.nomic_candidate_execution import _certified_nomic_document_chunks
    from local_ai_hub.nomic_managed_owner import NomicOwnerError
    counts = []
    class Owner:
        def document_token_count(self, part, *, route):
            assert route["device"] == "cpu"
            count = len(part)
            counts.append(count)
            return count
    def splitter(texts, fits, *, require_fit):
        assert require_fit is True
        result = []
        for text in texts:
            for start in range(0, len(text), 4):
                part = text[start:start + 4]
                assert fits(part)
                result.append(part)
        return result
    result = _certified_nomic_document_chunks(
        Owner(), ["alpha beta"], splitter, {"device": "cpu"}, lambda: False)
    assert result == [["alph", "a be", "ta"]]
    assert "".join(result[0]) == "alpha beta"
    assert counts and max(counts) <= 512

    def oversized_splitter(texts, fits, *, require_fit):
        part = "x" * 513
        assert not fits(part)
        return [part]
    with pytest.raises(NomicOwnerError):
        _certified_nomic_document_chunks(
            Owner(), ["x" * 513], oversized_splitter, {"device": "cpu"}, lambda: False)


def test_provider_rejects_all_zero_vectors_even_with_qualification(monkeypatch):
    route = _route()
    monkeypatch.setattr(nomic_managed_retrieval, "qualified_nomic_retrieval_route", lambda *a, **k: route)
    monkeypatch.setattr(candidate, "_run_owned_nomic", lambda *a, **k: _production([[0.0] * 256], route))
    embedder = SimpleNamespace(config=_config(), model_name=NOMIC_V2_MOE_MODEL,
                               backend="llama_cpp", device="cuda:0")

    result = candidate.run_nomic_embedding_provider(embedder, ["document text"], query=False)

    assert result["success"] is False
    assert result["production_authorized"] is False
    assert result["error_code"] == "nomic_provider_receipt_mismatch"


@pytest.mark.parametrize("damage", ["swapped", "wrong_seed", "missing", "extra", "modified", "unchecked"])
def test_nomic_grouping_binds_parts_to_exact_split_calls(damage):
    route = _route()
    route["language"] = "en"
    store = object.__new__(RAGIndexMixin)

    def prepare(texts, splitter, **kwargs):
        if damage == "wrong_seed":
            texts.reverse()
        groups = [splitter([text], lambda _: True, require_fit=damage != "unchecked") for text in texts]
        if damage == "swapped":
            groups.reverse()
        elif damage == "missing":
            groups.pop()
        elif damage == "extra":
            splitter(["extra"], lambda _: True, require_fit=True)
        elif damage == "modified":
            groups[0][0] = "replacement"
        return {**route, "success": True, "cleanup_confirmed": True, "chunks": groups}

    store.services = SimpleNamespace(prepare_nomic_document_chunks=prepare)
    result = store._prepare_nomic_chunk_groups([("left", route), ("right", route)])
    assert result["success"] is False
    assert result["error_code"] == "embedding_chunk_contract_unconfirmed"
    assert "chunks" not in result


def test_nomic_index_grouping_does_not_cold_prepare_sentence_transformer(tmp_path):
    from contextlib import closing
    from local_ai_hub.rag import RAGStore

    root = tmp_path / "repo"
    root.mkdir()
    (root / "example.py").write_text("alpha beta", encoding="utf-8")
    route = _route()
    route["language"] = "und"
    prepare_calls = []
    fit_calls = []
    embed_calls = []

    class Services:
        # Keep the fake service's configured space identical to its qualified
        # response space, as the real Nomic retrieval owner does.
        space_id = route["embedding_space_id"]

        def __init__(self):
            self.embeddings = SimpleNamespace(
                backend="sentence-transformers", model_name="example/model", _model=None,
                prepare_document_chunking=lambda: prepare_calls.append("cold") or {
                    "success": True, "loaded": True, "model": "example/model", "max_seq_length": 512,
                },
            )

        def prepare_nomic_document_chunks(self, texts, **_kwargs):
            fit_calls.append(list(texts))
            assert texts in (["alpha beta"], ["alpha gamma"])
            return {
                "success": True, "cleanup_confirmed": True,
                "chunks": [_kwargs["splitter"]([text], lambda part: len(part) <= 6, require_fit=True)
                           for text in texts],
                **{key: route[key] for key in ("runtime_fingerprint", "embedding_space_id", "qualification_id",
                                                "paired_qualification_id", "host_fingerprint")},
            }

        def embed(self, texts, *, query=False, **_kwargs):
            embed_calls.append(list(texts))
            return {
                "success": True, "embeddings": [[1.0] + [0.0] * 255 for _ in texts],
                "model": route["model"], "backend": route["backend"], "device": route["device"],
                "model_digest": route["model_digest"], "runtime_fingerprint": route["runtime_fingerprint"],
                "embedding_space_id": route["embedding_space_id"],
                "qualification_id": route["qualification_id"],
                "paired_qualification_id": route["paired_qualification_id"],
                "host_fingerprint": route["host_fingerprint"], "normalized": True, "degraded": False,
            }

    config = _config()
    config["server"] = {"state_dir": str(tmp_path / "state")}
    config["models"]["allow_hf_downloads"] = False
    config["models"]["embedding_url"] = "http://127.0.0.1:19991"
    config["nomic_retrieval"] = {"enabled": True, "model_dir": r"C:\AI\models\nomic",
                                 "url": "http://127.0.0.1:19991"}
    config["rag"] = {"extensions": [".py"]}
    store = RAGStore(config, Services())
    store._embedding_retrieval_route = lambda operation, *, language=None: {**route, "operation": operation,
                                                                            "language": language}

    result = store.index(str(root), workspace="nomic-cold-prepare")

    assert result["success"] is True, result
    assert result["chunks"] == 2
    assert result["embedded_chunks"] == 2
    assert prepare_calls == []
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT chunk_no, text FROM chunks WHERE workspace=? ORDER BY chunk_no",
            ("nomic-cold-prepare",),
        ).fetchall()
    assert rows == [(0, "alpha "), (1, "beta")]
    assert embed_calls == [["alpha ", "beta"]]

    # The source seed changes, but fitting still exposes the same first
    # child at the same final ordinal in the same qualified vector space.
    (root / "example.py").write_text("alpha gamma", encoding="utf-8")
    updated = store.index(str(root), workspace="nomic-cold-prepare")
    assert updated["success"] is True, updated
    assert updated["chunks"] == 2
    assert updated["embedded_chunks"] == 1
    assert updated["reused_chunks"] == 1
    assert prepare_calls == []
    assert fit_calls == [["alpha beta"], ["alpha gamma"]]
    assert embed_calls == [["alpha ", "beta"], ["gamma"]]
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT chunk_no, text FROM chunks WHERE workspace=? ORDER BY chunk_no",
            ("nomic-cold-prepare",),
        ).fetchall()
    assert rows == [(0, "alpha "), (1, "gamma")]


def test_service_embedding_path_fails_closed_for_nomic_auto_backend():
    embedder = object.__new__(EmbeddingModel)
    embedder.config = _config()
    embedder.config["models"]["embedding_backend"] = "auto"
    embedder.backend = "auto"
    embedder.device = "cuda:0"
    embedder.model_name = NOMIC_V2_MOE_MODEL
    service = object.__new__(ServiceRepositoryMixin)
    service.config = embedder.config
    service.embeddings = embedder

    result = service._embed_with_owner(["document text"], query=False)

    assert result["success"] is False
    assert result["error_code"] == "nomic_provider_route_unavailable"
    assert result["fallback"] is False


def test_unqualified_nomic_and_bge_never_select_a_generic_vector_route():
    config = _config()
    query = current_embedding_retrieval_route(config, operation="query", language="en")
    document = current_embedding_retrieval_route(config, operation="document", language="cs")
    assert query is None and document is None

    bge_config = {
        "features": {"rag": True, "local_models": True},
        "models": {"embedding": "BAAI/bge-small-en-v1.5",
                   "embedding_backend": "sentence-transformers", "embedding_device": "cpu"},
    }
    bge = current_embedding_retrieval_route(bge_config, operation="document")
    assert bge is None
    route = _route()
    actual = {**route, "success": True, "model": NOMIC_V2_MOE_MODEL,
              "backend": "llama_cpp", "device": "cuda:0", "model_digest": NOMIC_Q5_SHA256,
              "embedding_space_id": route["embedding_space_id"]}
    assert RAGIndexMixin._document_route_id(route) != RAGIndexMixin._document_route_id(
        {**route, "model": "BAAI/bge-small-en-v1.5", "model_digest": "b" * 64})
    assert RAGIndexMixin._document_vector_identity(route) != RAGIndexMixin._document_vector_identity(
        {**route, "model": "BAAI/bge-small-en-v1.5", "model_digest": "b" * 64})
    assert RAGIndexMixin._embedding_route_matches(route, actual)
    actual["embedding_space_id"] = "f" * 64
    assert not RAGIndexMixin._embedding_route_matches(route, actual)


def test_operator_selected_cpu_policy_is_explicit_separate_and_unqualified(monkeypatch):
    from local_ai_hub import nomic_managed_owner, nomic_retrieval_config

    config = {
        "nomic_cpu_retrieval": {
            "enabled": True,
            "model_dir": "C:\\AI\\models\\local-ai-hub\\embedding",
            "url": "http://127.0.0.1:12440",
            "runtime_fingerprint": "a" * 64,
            "cpu_capabilities_sha256": "b" * 64,
            "quality_policy": NOMIC_CPU_OPERATOR_UNQUALIFIED,
        },
    }
    assert nomic_cpu_retrieval_declared(config)
    assert nomic_cpu_operator_unqualified(config)
    monkeypatch.setattr(nomic_retrieval_config, "nomic_cpu_owner_config", lambda value: value)
    unqualified_space = nomic_cpu_retrieval_space_id(config)
    qualified_config = {"nomic_cpu_retrieval": dict(config["nomic_cpu_retrieval"])}
    qualified_config["nomic_cpu_retrieval"].pop("quality_policy")
    assert unqualified_space != nomic_cpu_retrieval_space_id(qualified_config)

    runtime = {
        "runtime_fingerprint": "a" * 64,
        "cpu_capabilities_sha256": "b" * 64,
        "receipt_id": "runtime-receipt",
        "owner_pid": 1234,
        "process_generation": "generation-1",
        "launch_receipt_id": "launch-1",
        "runtime_manifest_sha256": "c" * 64,
    }
    monkeypatch.setattr(nomic_managed_retrieval, "declared_nomic_device", lambda _config: "cpu")
    monkeypatch.setattr(nomic_managed_retrieval, "nomic_cpu_owner_config", lambda value: value)
    monkeypatch.setattr(nomic_retrieval_config, "nomic_cpu_owner_config", lambda value: value)
    monkeypatch.setattr(nomic_managed_owner, "observe_nomic_cpu_runtime", lambda _config: runtime)

    route = nomic_managed_retrieval.active_nomic_retrieval_route(
        config, operation="query", language="en")

    assert route is not None
    assert route["device"] == "cpu"
    assert route["embedding_space_id"] == unqualified_space
    assert route["quality_state"] == "unqualified"
    assert route["operator_selected"] is True
    assert route["automatic_promotion"] is False
    assert route["held_out_confirmed"] is False
    assert "qualification_id" not in route
    assert "paired_qualification_id" not in route

    config["nomic_cpu_retrieval"]["quality_policy"] = "qualified_by_operator"
    with pytest.raises(ValueError, match="quality policy"):
        nomic_cpu_retrieval_declared(config)


def test_operator_selected_cpu_embedding_projection_keeps_unqualified_and_validates_vectors(monkeypatch):
    from types import SimpleNamespace

    runtime = SimpleNamespace(
        runtime_fingerprint="a" * 64,
        cpu_capabilities_sha256="b" * 64,
        receipt_id="runtime-receipt",
    )
    monkeypatch.setattr(nomic_managed_retrieval, "parse_nomic_cpu_runtime_receipt",
                        lambda _raw: runtime)
    route = {
        "backend": "llama_cpp",
        "device": "cpu",
        "quality_state": "unqualified",
        "operator_selected": True,
        "automatic_promotion": False,
        "held_out_confirmed": False,
        "runtime_fingerprint": "a" * 64,
        "cpu_capabilities_sha256": "b" * 64,
        "model_digest": "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471",
        "embedding_space_id": "unqualified-space",
    }
    vectors = [[1.0] + [0.0] * 255]

    result = nomic_managed_retrieval.production_embedding_result(
        route, {"nomic_cpu_runtime_receipt": {"synthetic": True}}, vectors)

    assert result["success"] is True
    assert result["device"] == "cpu"
    assert result["embedding_dimension"] == 256
    assert result["normalized"] is True
    assert result["quality_state"] == "unqualified"
    assert result["operator_selected"] is True
    assert result["automatic_promotion"] is False
    assert result["held_out_confirmed"] is False
    assert result["embedding_space_id"] == "unqualified-space"
    for invalid in ([[1.0] + [0.0] * 254], [[2.0] + [0.0] * 255]):
        with pytest.raises(ValueError, match="operator-selected vector identity"):
            nomic_managed_retrieval.production_embedding_result(
                route, {"nomic_cpu_runtime_receipt": {"synthetic": True}}, invalid)
