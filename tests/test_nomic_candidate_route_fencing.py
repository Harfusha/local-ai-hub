from types import SimpleNamespace

import pytest

from local_ai_hub import nomic_candidate_execution, nomic_shadow_producer
from local_ai_hub.rag_index import RAGIndexMixin
from tests.test_nomic_shadow_producer import Owner


@pytest.fixture(params=["cpu", "cuda:0"])
def candidate(monkeypatch, request):
    owner = Owner(request.param)
    identity = nomic_shadow_producer._shadow_identity_from_startup(owner._receipt)
    service = nomic_shadow_producer._CandidateServices(owner, identity, None, owner._receipt)
    route = nomic_shadow_producer._route(identity, "en")

    def certified(_owner, texts, splitter, _route, _stop):
        return [splitter([text], lambda _part: True, require_fit=True) for text in texts]

    monkeypatch.setattr(nomic_candidate_execution, "_certified_nomic_document_chunks", certified)
    with owner.candidate_shadow_session(123.0, None):
        embedded = service.embed(["synthetic text"])
        yield route, embedded, service


def _chunks(route, prepare):
    index = object.__new__(RAGIndexMixin)
    index.services = SimpleNamespace(prepare_nomic_document_chunks=prepare)
    return index._prepare_nomic_chunk_groups([("synthetic text", route)])


@pytest.mark.parametrize("bad", [None, "", "a" * 63, "A" * 64, 1])
def test_candidate_route_requires_identity_on_both_sides(candidate, bad):
    route, result, _ = candidate
    assert RAGIndexMixin._embedding_route_matches(route, result)
    route = {**route, "candidate_identity_sha256": bad}
    result = {**result, "candidate_identity_sha256": bad}
    assert not RAGIndexMixin._embedding_route_matches(route, result)
    if bad is None:
        route.pop("candidate_identity_sha256")
        result.pop("candidate_identity_sha256")
        assert not RAGIndexMixin._embedding_route_matches(route, result)


def test_candidate_chunking_is_bound_to_a_real_identity(candidate):
    route, _, service = candidate
    assert _chunks(route, service.prepare_nomic_document_chunks)["success"] is True
    route = {key: value for key, value in route.items() if key != "candidate_identity_sha256"}

    def must_not_dispatch(*args, **kwargs):
        pytest.fail("invalid candidate route sent to the tokenizer")

    assert _chunks(route, must_not_dispatch)["error_code"] == "embedding_route_identity_changed"


def test_candidate_chunking_rejects_missing_response_identity(candidate):
    route, _, service = candidate

    def missing_identity(*args, **kwargs):
        result = service.prepare_nomic_document_chunks(*args, **kwargs)
        result.pop("candidate_identity_sha256")
        return result

    assert _chunks(route, missing_identity)["error_code"] == "embedding_chunk_contract_unconfirmed"


def test_chunking_cannot_cross_candidate_and_production_routes(candidate):
    route, _, service = candidate
    production = {key: value for key, value in route.items()
                  if key not in {"candidate_only", "production_authorized", "candidate_identity_sha256"}}
    production["qualification_id"] = "e" * 64

    def production_chunks(texts, *, splitter, **kwargs):
        return {"success": True, "chunks": [splitter([text], lambda _: True, require_fit=True)
                                             for text in texts],
                "runtime_fingerprint": production["runtime_fingerprint"],
                "embedding_space_id": production["embedding_space_id"],
                "qualification_id": production["qualification_id"], "cleanup_confirmed": True}

    assert _chunks(production, production_chunks)["success"] is True
    assert _chunks(route, production_chunks)["success"] is False
    assert _chunks(production, service.prepare_nomic_document_chunks)["success"] is False

    def mixed_chunks(*args, **kwargs):
        return {**production_chunks(*args, **kwargs), "candidate_only": True, "production_authorized": False}

    assert _chunks(production, mixed_chunks)["success"] is False


@pytest.mark.parametrize("drift", [
    {"runtime_fingerprint": "1" * 64}, {"embedding_space_id": "2" * 64},
    {"qualification_id": None}, {"paired_qualification_id": "3" * 64},
    {"production_authorized": True}, {"activation_allowed": True},
])
def test_candidate_rejects_mismatched_runtime_space_or_authority(candidate, drift):
    route, result, service = candidate
    assert not RAGIndexMixin._embedding_route_matches(route, {**result, **drift})

    def drifted(*args, **kwargs):
        return {**service.prepare_nomic_document_chunks(*args, **kwargs), **drift}

    assert not _chunks(route, drifted)["success"]


def test_candidate_cannot_relabel_runtime_on_both_sides(candidate):
    route, result, _ = candidate
    changed = {"runtime_fingerprint": "1" * 64}
    assert not RAGIndexMixin._embedding_route_matches({**route, **changed}, {**result, **changed})


def test_candidate_id_cannot_be_carried_into_ordinary_result(candidate):
    route, result, _ = candidate
    ordinary = {k: v for k, v in route.items()
                if k not in {"candidate_only", "production_authorized", "candidate_identity_sha256"}}
    mixed = {**result, "candidate_only": False, "production_authorized": True}
    assert not RAGIndexMixin._embedding_route_matches(ordinary, mixed)
