"""Managed Nomic ownership is not generic model residency."""
from types import SimpleNamespace

from local_ai_hub.embeddings import EmbeddingModel


def _owner(backend="llama_cpp", model=None):
    return SimpleNamespace(
        enabled=True, model_name="nomic", backend=backend,
        active_backend=None, device="cuda:0", active_device=None,
        _model=model, _load_error=None, _fallback_reason=None,
        cache_enabled=True, cache=SimpleNamespace(stats=lambda: {"hits": 0}),
        _memory_hits=0, _computed=0, _batch_deduplicated=0,
        batch_size=64, max_seq_length=512,
        _cpu_gate=SimpleNamespace(status=lambda: {"active": 0}),
        _nomic_candidate_active=False, _nomic_candidate_owner=None,
        _nomic_candidate_hold=False,
    )


def test_registered_nomic_owner_does_not_report_unloaded_or_verified_loaded():
    owner = _owner()
    idle = EmbeddingModel.status(owner)
    assert idle["loaded"] is False
    assert "status_available" not in idle
    assert "reason" not in idle

    owner._nomic_candidate_active = True
    registered = EmbeddingModel.status(owner)
    assert registered["loaded"] is None
    assert registered["status_available"] is False
    assert registered["reason"] == "nomic_owned_session_registered"
    assert registered["active_backend"] is None
    assert registered["active_device"] is None
    assert "outcome_unknown" not in registered

    owner._nomic_candidate_owner = object()
    owner._nomic_candidate_active = False
    assert EmbeddingModel.status(owner) == registered

    owner._nomic_candidate_hold = True
    uncertain = EmbeddingModel.status(owner)
    assert uncertain["loaded"] is None
    assert uncertain["reason"] == "nomic_owner_cleanup_unconfirmed"
    assert uncertain["status_available"] is False
    assert uncertain["outcome_unknown"] is True

    owner._nomic_candidate_hold = False
    owner._nomic_candidate_owner = None
    assert EmbeddingModel.status(owner) == idle


def test_nomic_ownership_transition_during_status_is_never_an_idle_claim():
    owner = _owner()

    def register():
        owner._nomic_candidate_active = True
        return {"hits": 0}

    owner.cache.stats = register
    result = EmbeddingModel.status(owner)
    assert result["loaded"] is None
    assert result["reason"] == "nomic_owned_session_registered"

    def finish_uncertain():
        owner._nomic_candidate_hold = True
        owner._nomic_candidate_active = False
        return {"hits": 0}

    owner.cache.stats = finish_uncertain
    result = EmbeddingModel.status(owner)
    assert result["reason"] == "nomic_owner_cleanup_unconfirmed"
    assert result["outcome_unknown"] is True

    def finish_confirmed():
        owner._nomic_candidate_active = False
        return {"hits": 0}

    owner._nomic_candidate_hold = False
    owner._nomic_candidate_active = True
    owner.cache.stats = finish_confirmed
    result = EmbeddingModel.status(owner)
    assert result["loaded"] is None
    assert result["reason"] == "nomic_owned_session_registered"
    assert EmbeddingModel.status(owner)["loaded"] is False


def test_ordinary_model_residency_and_legacy_owners_remain_unchanged():
    for backend, model, expected in [
        ("llama_cpp", None, False),
        ("sentence-transformers", SimpleNamespace(max_seq_length=512), True),
        ("ollama", None, True),
    ]:
        owner = _owner(backend, model)
        status = EmbeddingModel.status(owner)
        assert status["loaded"] is expected
        assert "reason" not in status and "status_available" not in status
        for attribute in ("_nomic_candidate_active", "_nomic_candidate_owner", "_nomic_candidate_hold"):
            delattr(owner, attribute)
        assert EmbeddingModel.status(owner) == status
