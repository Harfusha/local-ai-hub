"""Installed-style desktop embedding routing without model inference."""

import hashlib
from contextlib import closing

import pytest

from local_ai_hub.auxiliary_execution import (
    AuxiliaryAdmissionError,
    admit_auxiliary,
    auxiliary_call,
    auxiliary_identity,
    auxiliary_preflight,
)
from local_ai_hub import http_server
from local_ai_hub.request_budget import BudgetExceededError, ExecutionBudget, execution_budget_scope
from tools import desktop_smoke


def _admission_config():
    return {
        "models": {
            "embedding": "configured-embedding-fixture",
            "embedding_backend": "sentence-transformers",
            "embedding_device": "cpu",
            "reranker": "configured-reranker-fixture",
            "reranker_backend": "torch",
            "reranker_device": "cpu",
        },
        "features": {"rag": True, "local_models": True, "reranker": True},
    }


def _actual_execution(payload, *, provider, contract):
    return auxiliary_identity(
        model_digest="a" * 40,
        provider=provider,
        device="cpu",
        runtime_version="fixture-runtime-1",
        payload=payload,
        contract=contract,
    )


def test_auxiliary_admission_uses_configured_embedding_and_reranker_without_manifest():
    config = _admission_config()
    embedding_payload = {"input": ["synthetic query"]}
    auxiliary_preflight(
        config, kind="embedding", model=config["models"]["embedding"], purpose="query",
    )
    embedding_decision = admit_auxiliary(
        config,
        kind="embedding",
        model=config["models"]["embedding"],
        purpose="query",
        payload=embedding_payload,
        execution=_actual_execution(
            embedding_payload, provider="sentence-transformers", contract="embedding-v1",
        ),
        input_tokens=3,
        resource_counts={"items": 1},
    )
    assert embedding_decision == {"success": True, "qualification": {}}

    reranker_payload = {"input": [["synthetic query", "synthetic candidate"]]}
    auxiliary_preflight(
        config, kind="reranking", model=config["models"]["reranker"], purpose="relevance",
    )
    reranker_decision = admit_auxiliary(
        config,
        kind="reranking",
        model=config["models"]["reranker"],
        purpose="relevance",
        payload=reranker_payload,
        execution=_actual_execution(
            reranker_payload, provider="torch", contract="reranking-v1",
        ),
        input_tokens=5,
        resource_counts={"candidates": 1},
    )
    assert reranker_decision == {"success": True, "qualification": {}}


def test_auxiliary_admission_rejects_unknown_tasks_and_mismatched_counts():
    config = _admission_config()
    payload = {"input": ["synthetic query"]}
    execution = _actual_execution(
        payload, provider="sentence-transformers", contract="embedding-v1",
    )
    with pytest.raises(AuxiliaryAdmissionError):
        admit_auxiliary(
            config,
            kind="unknown",
            model="configured-embedding-fixture",
            purpose="query",
            payload=payload,
            execution=execution,
            input_tokens=3,
            resource_counts={"items": 1},
        )
    with pytest.raises(AuxiliaryAdmissionError):
        admit_auxiliary(
            config,
            kind="embedding",
            model="configured-embedding-fixture",
            purpose="query",
            payload=payload,
            execution=execution,
            input_tokens=3,
            resource_counts={"items": 2},
        )
    malformed_payload = {"input": "not a text batch"}
    with pytest.raises(AuxiliaryAdmissionError):
        admit_auxiliary(
            config,
            kind="embedding",
            model="configured-embedding-fixture",
            purpose="query",
            payload=malformed_payload,
            execution=_actual_execution(
                malformed_payload, provider="sentence-transformers", contract="embedding-v1",
            ),
            input_tokens=3,
            resource_counts={"items": 1},
        )


def test_auxiliary_and_whisper_calls_respect_request_budget_without_manifest():
    config = _admission_config()
    budget = ExecutionBudget.from_request(
        config, {"execution_budget": {"max_auxiliary_calls": 0, "max_model_calls": 1}},
    )
    with execution_budget_scope(budget):
        with pytest.raises(BudgetExceededError):
            with auxiliary_call(model="fixture", kind="embedding", input_tokens=3):
                pytest.fail("exhausted embedding budget allowed inference")
        # Audio uses the generation budget. Consume its single call.
        with auxiliary_call(model="whisper:fixture", kind="audio", input_tokens=4):
            pass
    with execution_budget_scope(budget), pytest.raises(BudgetExceededError):
        with auxiliary_call(model="whisper:fixture", kind="audio", input_tokens=4):
            pytest.fail("exhausted audio budget allowed auxiliary inference")


def test_isolated_desktop_embedding_routes_keep_configured_identity_and_respect_disabled_rag(tmp_path):
    hub_temp = tmp_path / "hub"
    hub_temp.mkdir()
    with desktop_smoke.isolated_hub(hub_temp) as (_config_path, _ready, _url, _observed):
        app = http_server.APP
        assert app is not None

        models = app.rag.config.setdefault("models", {})
        expected = {
            "model": "configured-embedding-fixture",
            "backend": "sentence-transformers",
            "device": "cpu",
            "language": "en",
            "model_digest": "a" * 64,
            "model_revision": "fixture-revision-17",
        }
        models.update({
            "embedding": expected["model"],
            "embedding_backend": expected["backend"],
            "embedding_device": expected["device"],
            "embedding_sha256": expected["model_digest"],
            "embedding_revision": expected["model_revision"],
        })
        features = app.rag.config.setdefault("features", {})
        features["rag"] = True
        features["local_models"] = True

        document_language, document_route = app.rag.legacy_store._embedding_document_route("en")
        query_route = app.rag.legacy_store._embedding_retrieval_route("query", language="en")

        assert document_language == expected["language"]
        for operation, route in (("document", document_route), ("query", query_route)):
            assert route is not None
            assert route["operation"] == operation
            for key, value in expected.items():
                assert isinstance(route[key], str)
                assert route[key] == value

        features["rag"] = False
        assert app.rag.legacy_store._embedding_document_route("en") == ("en", None)
        assert app.rag.legacy_store._embedding_retrieval_route("query", language="en") is None


def test_desktop_rag_ingest_persists_auto_route_vectors_without_runtime_digest(tmp_path, monkeypatch):
    hub_temp = tmp_path / "hub"
    hub_temp.mkdir()
    repository = tmp_path / "repository"
    repository.mkdir()
    model_name = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    configured_digest = hashlib.sha256(b"configured model snapshot").hexdigest()
    revision = "7bdcdf89c776fadc557b189c42b754d89d7832d1"

    with desktop_smoke.isolated_hub(hub_temp):
        app = http_server.APP
        assert app is not None and app.rag.legacy_store.services is not None
        models = app.rag.config.setdefault("models", {})
        models.update({
            "embedding": model_name,
            "embedding_backend": "auto",
            "embedding_device": "cpu",
            "embedding_sha256": configured_digest,
            "embedding_revision": revision,
        })
        features = app.rag.config.setdefault("features", {})
        features["rag"] = True
        features["local_models"] = True

        embedder = app.rag.legacy_store.services.embeddings
        observed_revisions = [revision]
        calls = []

        def backend_encode(texts, *, query=False, **_kwargs):
            calls.append((list(texts), query))
            return {
                "success": True,
                "model": model_name,
                "backend": "sentence-transformers",
                "device": "cpu",
                "model_digest": None,
                "model_revision": observed_revisions[0],
                "embedding_dimension": 2,
                "normalized": True,
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

        monkeypatch.setattr(embedder, "encode", backend_encode)
        workspace = app.rag.workspace_id(str(repository.resolve()))

        for title, metadata in (
            ("Explicit English", {"language": "en"}),
            ("Default language", None),
        ):
            result = app.rag.ingest_document(
                root=str(repository.resolve()),
                workspace=workspace,
                content=f"A searchable document for {title}.",
                title=title,
                metadata=metadata,
            )
            assert result.get("success") is True, result
            assert result.get("embedded") is True, result
            document_path = f"doc:{title}"
            with closing(app.rag.legacy_store._connect()) as connection:
                document = connection.execute(
                    "SELECT language, route_id FROM rag_documents WHERE workspace=? AND path=?",
                    (workspace, document_path),
                ).fetchone()
                chunks = connection.execute(
                    "SELECT embedding, embedding_space FROM chunks WHERE workspace=? AND path=?",
                    (workspace, document_path),
                ).fetchall()
            assert document is not None
            assert document[0] == ("en" if metadata else "und")
            persisted_route = app.rag.legacy_store._embedding_retrieval_route(
                "document", language=document[0],
            )
            assert document[1] == app.rag.legacy_store._document_route_id(persisted_route)
            assert chunks and all(row[0] and row[1] for row in chunks)

        with closing(app.rag.legacy_store._connect()) as connection:
            stored_space = app.rag.legacy_store._stored_workspace_embedding_space(connection, workspace)
            document_spaces = {
                row[0] for row in connection.execute(
                    "SELECT DISTINCT embedding_space FROM chunks WHERE workspace=? AND path LIKE 'doc:%'",
                    (workspace,),
                ).fetchall()
            }
        assert stored_space
        assert document_spaces == {stored_space}

        source_file = repository / "first.py"
        source_file.write_text("def indexed_after_document_ingest():\n    return 'searchable'\n", encoding="utf-8")
        incremental = app.rag.index_paths_step(
            str(repository.resolve()), workspace=workspace, paths=["first.py"],
        )
        assert incremental.get("success") is True, incremental
        assert incremental.get("error_code") != "embedding_space_rebuild_required"
        with closing(app.rag.legacy_store._connect()) as connection:
            assert app.rag.legacy_store._stored_workspace_embedding_space(connection, workspace) == stored_space

        observed_revisions[0] = revision + "-conflict"
        conflicting = app.rag.ingest_document(
            root=str(repository.resolve()),
            workspace=workspace,
            content="This document has a conflicting runtime revision.",
            title="Conflicting revision",
            metadata={"language": "en"},
        )
        assert conflicting.get("success") is True, conflicting
        assert conflicting.get("degraded") is True, conflicting
        assert conflicting.get("embedded") is False, conflicting
        assert conflicting.get("fallback") == "embedding_route_identity_changed", conflicting
        with closing(app.rag.legacy_store._connect()) as connection:
            stored_conflict = connection.execute(
                "SELECT language,route_id FROM rag_documents WHERE workspace=? AND path=?",
                (workspace, "doc:Conflicting revision"),
            ).fetchone()
            conflict_chunks = connection.execute(
                "SELECT embedding,embedding_space FROM chunks WHERE workspace=? AND path=?",
                (workspace, "doc:Conflicting revision"),
            ).fetchall()
            assert app.rag.legacy_store._stored_workspace_embedding_space(connection, workspace) == stored_space
        assert stored_conflict is not None
        assert stored_conflict[0] == "en"
        assert stored_conflict[1] == app.rag.legacy_store._document_route_id(
            app.rag.legacy_store._embedding_retrieval_route("document", language="en"),
        )
        assert conflict_chunks and all(not row[0] and not row[1] for row in conflict_chunks)
        assert len(calls) == 4 and all(query is False for _texts, query in calls)
        assert any("indexed_after_document_ingest" in text for text in calls[2][0])
