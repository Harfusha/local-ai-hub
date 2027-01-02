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

def _real_candidate_store(candidate, tmp_path):
    import json
    from copy import deepcopy

    _, _, services = candidate
    identity = deepcopy(services.identity)
    state_dir = tmp_path / "state"
    device_dir = "cpu" if identity["device"] == "cpu" else "cuda0"
    stage = state_dir / "rag-nomic-shadow" / device_dir / ".staging" / ("a" * 32 + ".sqlite3")
    stage.parent.mkdir(parents=True)
    stage.touch()
    config = {
        "server": {"state_dir": str(state_dir)},
        "models": {},
        "rag": {},
        "nomic_candidate_shadow": {
            "identity": identity,
            "staging_db_path": str(stage),
            "candidate_only": True,
            "production_authorized": False,
        },
    }
    store = nomic_shadow_producer._CandidateRAGStore(config, services)
    assert store._nomic_candidate_shadow_identity_snapshot == json.dumps(
        identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return store


def test_real_candidate_store_requires_detached_identity_and_reserved_path(candidate, tmp_path):
    store = _real_candidate_store(candidate, tmp_path)
    store._require_nomic_document_namespace()

    store.config["nomic_candidate_shadow"]["identity"]["identity_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="private candidate namespace mismatch"):
        store._require_nomic_document_namespace()

    store = _real_candidate_store(candidate, tmp_path / "path")
    store.config["nomic_candidate_shadow"]["staging_db_path"] = str(
        store._reserved_stage.with_name("b" * 32 + ".sqlite3"))
    with pytest.raises(ValueError, match="private candidate namespace mismatch"):
        store._require_nomic_document_namespace()


def test_ordinary_store_rejects_candidate_marker_before_sqlite_open(candidate, tmp_path, monkeypatch):
    from local_ai_hub import rag_storage

    store = _real_candidate_store(candidate, tmp_path)

    def unexpected_connect(*args, **kwargs):
        pytest.fail("ordinary RAGStore reached SQLite with a candidate namespace")

    monkeypatch.setattr(rag_storage, "connect_sqlite", unexpected_connect)
    with pytest.raises(RuntimeError, match="restricted to the candidate store"):
        nomic_shadow_producer.RAGStore(store.config, services=store.services)


def test_real_candidate_store_rejects_removed_marker_and_changed_owner(candidate, tmp_path):
    store = _real_candidate_store(candidate, tmp_path)
    store.config.pop("nomic_candidate_shadow")
    with pytest.raises(ValueError, match="private candidate namespace mismatch"):
        store._require_nomic_document_namespace()

    store = _real_candidate_store(candidate, tmp_path / "owner")
    store.services.owner._receipt = {**store.services.owner._receipt, "mutated": True}
    with pytest.raises(ValueError, match="private candidate owner identity mismatch"):
        store._require_nomic_document_namespace()
