from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import reranker as reranker_module
from local_ai_hub.reranker import Reranker
from local_ai_hub.cache import stable_hash
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker


def _direct(monkeypatch):
    instance = Reranker.__new__(Reranker)
    instance.model_name = "fixture"
    instance.active_backend = instance.backend = "torch"
    instance.active_device = instance.device = "cpu"
    instance.max_length = 512
    instance._model = SimpleNamespace(config=SimpleNamespace(_commit_hash="a" * 40))
    instance._fallback_reason = None
    monkeypatch.setattr(instance, "_ensure_model", lambda **_kwargs: True)
    calls = []
    keys = []

    def score(query, docs, **kwargs):
        calls.append((query, docs, kwargs))
        return {"success": True, "results": [{"index": 0, "score": .75, "text": docs[0]}]}

    def observe(value):
        if isinstance(value, dict) and "documents" in value:
            keys.append(value)
        return stable_hash(value)

    monkeypatch.setattr(instance, "_rerank_uncached", score)
    monkeypatch.setattr(reranker_module, "stable_hash", observe)
    return instance, calls, keys


@pytest.mark.parametrize("bounded", ["deadline", "cancel", "both"])
@pytest.mark.parametrize("unicode_text", [False, True])
def test_bounded_valid_input_never_serializes_unused_inner_flight_key(monkeypatch, bounded, unicode_text):
    reranker, calls, keys = _direct(monkeypatch)
    text = 'příliš žluťoučký kůň 🐎\n"\\' if unicode_text else 'quoted "\\ content\n'
    docs = [text + "\x00", None, "", "second"]
    kwargs = {}
    if bounded in {"deadline", "both"}:
        kwargs["deadline"] = time.perf_counter() + 10
    if bounded in {"cancel", "both"}:
        kwargs["cancel_event"] = threading.Event()
    reranker.flight_group = SimpleNamespace(
        do=lambda *_args, **_kwargs: pytest.fail("bounded request must not enter the inner flight")
    )
    result = reranker._rerank_without_admission(" \x00query " + text, docs, top_k=1, **kwargs)
    assert result == {
        "success": True, "results": [{"index": 0, "score": .75, "text": text}],
        "reranker_backend": "torch", "reranker_device": "cpu",
    }
    assert len(calls) == 1
    assert calls[0][0] == ("query " + text).strip()
    assert calls[0][1] == [text, "", "second"]
    assert calls[0][2]["deadline"] is kwargs.get("deadline")
    assert calls[0][2]["cancel_event"] is kwargs.get("cancel_event")
    assert not keys


@pytest.mark.parametrize("bad_field", ["query", "document"])
@pytest.mark.parametrize("bad_text", ["\ud800", "\udfff", "a\ud83d\ude00z"])
def test_bounded_invalid_utf8_retains_exact_previous_serialization_error(monkeypatch, bad_field, bad_text):
    reranker, calls, keys = _direct(monkeypatch)
    raw_query = " query\x00 " + (bad_text if bad_field == "query" else "valid")
    raw_docs = ["first", "\x00" + (bad_text if bad_field == "document" else "second")]
    cleaned_query = raw_query.replace("\x00", "").strip()
    cleaned_docs = [text.replace("\x00", "") for text in raw_docs]
    expected_payload = {
        "execution": reranker._execution_identity(), "query": cleaned_query,
        "documents": cleaned_docs, "top_k": 1, "allow_cpu_fallback": True,
    }
    with pytest.raises(UnicodeEncodeError) as expected:
        stable_hash(expected_payload)
    with pytest.raises(UnicodeEncodeError) as actual:
        reranker._rerank_without_admission(raw_query, raw_docs, top_k=1, deadline=time.perf_counter() + 10)
    attrs = ("encoding", "object", "start", "end", "reason")
    assert tuple(getattr(actual.value, attr) for attr in attrs) == tuple(getattr(expected.value, attr) for attr in attrs)
    assert not calls and keys == [expected_payload]


def test_unbounded_flight_key_payload_and_result_are_unchanged(monkeypatch):
    reranker, calls, keys = _direct(monkeypatch)
    flights = []

    def do(key, compute, **kwargs):
        flights.append((key, kwargs))
        return compute(), False

    reranker.flight_group = SimpleNamespace(do=do)
    result = reranker._rerank_without_admission("  query\x00  ", ["a\x00", "č", None], top_k=2,
                                                allow_cpu_fallback=False)
    assert result["success"] and result["results"][0]["text"] == "a"
    assert len(calls) == 1 and len(flights) == 1
    expected = {
        "execution": reranker._execution_identity(), "query": "query", "documents": ["a", "č"],
        "top_k": 2, "allow_cpu_fallback": False,
    }
    assert keys == [expected]
    assert flights[0][0] == stable_hash(expected)


def test_cancel_before_or_after_dispatch_preserves_existing_receipt(monkeypatch):
    reranker, calls, keys = _direct(monkeypatch)
    cancelled = threading.Event()
    cancelled.set()
    before = reranker._rerank_without_admission("q", ["doc"], cancel_event=cancelled)
    assert before["cancelled"] and before["terminal"] and not before["results"]
    assert not calls and not keys

    cancelled.clear()

    def cancel_during_score(query, docs, **kwargs):
        calls.append((query, docs, kwargs))
        cancelled.set()
        return {"success": True, "results": [{"index": 0, "score": .5}]}

    monkeypatch.setattr(reranker, "_rerank_uncached", cancel_during_score)
    after = reranker._rerank_without_admission("q", ["doc"], cancel_event=cancelled)
    assert after == before and len(calls) == 1 and not keys


def test_expired_deadline_does_not_dispatch_or_prepare_flight_key(monkeypatch):
    reranker, calls, keys = _direct(monkeypatch)
    result = reranker._rerank_without_admission("q", ["doc"], deadline=time.perf_counter() - 1)
    assert result["success"] is False and result["timed_out"] and not result["results"]
    assert not calls and not keys


@pytest.mark.usefixtures("synthetic_torch_distribution")
def test_loaded_cpu_bounded_cache_still_scores_once_and_reuses_exact_pairs(tmp_path, monkeypatch):
    # Local-only fake encoder: actual loaded-model route, ranking, cache and
    # deadline code run, but no model bytes, device or network are used.
    model = SimpleNamespace(model=SimpleNamespace(config=SimpleNamespace(_commit_hash="a" * 40)))
    physical = []

    def predict(pairs, **_kwargs):
        physical.append(list(pairs))
        return [.8 if text == "č" else .3 for _, text in pairs]

    model.predict = predict
    reranker = OfflineEvaluationReranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "fixture", "reranker_backend": "torch", "reranker_device": "cpu"},
        "features": {"reranker": True}, "cache": {"reranker": True},
    })
    reranker._model = model
    reranker.active_backend, reranker.active_device = "torch", "cpu"
    reranker._snapshot_digest_value = "d" * 64
    reranker._runtime_fingerprint_value = "e" * 64
    keys = []

    def observe(value):
        if isinstance(value, dict) and "documents" in value:
            keys.append(value)
        return stable_hash(value)

    monkeypatch.setattr(reranker_module, "stable_hash", observe)
    first = reranker.rerank("q\x00", ["a", "č"], deadline=time.perf_counter() + 5)
    second = reranker.rerank("q\x00", ["a", "č"], deadline=time.perf_counter() + 5)
    assert first["success"] and second["success"]
    assert first["results"] == second["results"]
    assert [(row["text"], row["score"]) for row in first["results"]] == [("č", .8), ("a", .3)]
    assert first["computed"] == 2 and second["cache_hits"] == 2
    assert physical == [[("q", "a"), ("q", "č")]]
    assert not keys
