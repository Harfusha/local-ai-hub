from types import SimpleNamespace

import pytest

from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
from local_ai_hub.reranker import Reranker
from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, WindowPlanError, plan_windows, windowed_rerank


class _CharacterTokenizer:
    def encode(self, query, text_pair=None, add_special_tokens=True, truncation=False):
        assert truncation is False
        return list(range(len(query) + len(text_pair or "") + (4 if add_special_tokens else 0)))

    def __call__(self, text, **kwargs):
        return {"offset_mapping": [(i, i + 1) for i in range(len(text))]}


class _Reranker:
    max_length = 128
    def __init__(self):
        self.calls = []
        self.identity = True
        self.partial = False

    def rag_window_tokenizer(self):
        return _CharacterTokenizer()

    def rag_window_identity_matches(self):
        return self.identity

    def rerank(self, query, windows, *, top_k, **options):
        assert top_k is None
        self.calls.append((query, windows, options))
        assert all(len(query) + len(text) + 4 <= self.max_length for text in windows)
        rows = [{"index": i, "score": 1.0 if "answer" in text else 0.1} for i, text in enumerate(windows)]
        return {"success": True, "results": rows[:-1] if self.partial else rows}


def test_exact_pair_windows_cover_tail_and_preserve_original_candidate_identity():
    docs = ["x" * 180 + " answer", "short"]
    query = "where?"
    rr = _Reranker()
    plan = plan_windows(_CharacterTokenizer(), query, docs, 128)
    spans = [(start, end) for index, start, end in plan if index == 0]
    assert spans[0][0] == 0 and spans[-1][1] == len(docs[0])
    assert all(a[1] >= b[0] for a, b in zip(spans, spans[1:]))
    result = windowed_rerank(rr, query, docs, top_k=2, priority=3)
    assert result["success"] and len(rr.calls) == 1
    assert [row["index"] for row in result["results"]] == [0, 1]
    winner = result["results"][0]["rerank_window"]
    assert winner["coordinate_space"] == "stored_candidate_text"
    assert "answer" in docs[0][winner["start_char"]:winner["end_char"]]
    assert winner["window_count"] >= 2


@pytest.mark.parametrize("mode", ["too_long", "query_too_long", "partial", "identity", "total"])
def test_window_failures_never_claim_complete_ranking(mode):
    rr = _Reranker()
    query, docs = "q", ["x" * 180 + "answer"]
    if mode == "too_long": docs = ["x" * 1000]
    if mode == "query_too_long": query = "q" * 128
    if mode == "partial": rr.partial = True
    if mode == "identity": rr.identity = False
    if mode == "total": docs = ["short"] * 65
    result = windowed_rerank(rr, query, docs, top_k=1)
    assert result["success"] is False and result["results"] == []
    assert len(rr.calls) == (1 if mode in {"partial", "identity"} else 0)


def test_owned_known_reranker_exact_host_tokens_and_unknown_fails_closed(monkeypatch):
    rr = Reranker.__new__(Reranker)
    rr.model_name = BGE_RERANKER
    rr.max_length = 128
    rr.config = {"models": {"reranker_revision": BGE_REVISION}}
    rr._model = SimpleNamespace(owned_process=True, config=SimpleNamespace(_commit_hash=BGE_REVISION))
    # UTF8 bytes >128, but verified tokenizer counts characters here.
    monkeypatch.setattr("local_ai_hub.reranker_contracts.local_bge_reranker_tokenizer", lambda: _CharacterTokenizer())
    assert rr._reranking_input_tokens({"input": [("q", "ě" * 80)]}) == 85
    with pytest.raises(AuxiliaryAdmissionError):
        rr._reranking_input_tokens({"input": [("q", "ě" * 140)]})
    rr._model.config._commit_hash = "a" * 40
    with pytest.raises(AuxiliaryAdmissionError):
        rr._reranking_input_tokens({"input": [("q", "ě" * 80)]})

def test_window_direct_fit_uses_one_exact_pair_encode_per_candidate():
    class Counting(_CharacterTokenizer):
        def __init__(self):
            self.calls = []
        def encode(self, query, text_pair=None, add_special_tokens=True, truncation=False):
            self.calls.append((query, text_pair, add_special_tokens, truncation))
            return super().encode(query, text_pair, add_special_tokens, truncation)
    tokenizer = Counting()
    docs = [f"short document {i}" for i in range(16)]
    assert plan_windows(tokenizer, "q", docs, 128) == [(i, 0, len(doc)) for i, doc in enumerate(docs)]
    assert tokenizer.calls == [("q", "", True, False)] + [("q", doc, True, False) for doc in docs]


def test_window_direct_fit_checks_deadline_and_cancellation_before_commit(monkeypatch):
    from threading import Event
    import local_ai_hub.reranker_contracts as contracts
    tick = [0.0]
    cancel = Event()
    monkeypatch.setattr(contracts.time, "perf_counter", lambda: tick[0])
    class Expiring(_CharacterTokenizer):
        def __init__(self, mode):
            self.mode = mode
        def encode(self, query, text_pair=None, add_special_tokens=True, truncation=False):
            if text_pair:
                if self.mode == "deadline":
                    tick[0] = 2.0
                else:
                    cancel.set()
            return super().encode(query, text_pair, add_special_tokens, truncation)
    for mode in ("deadline", "cancel"):
        tick[0] = 0.0
        cancel.clear()
        with pytest.raises(WindowPlanError, match="deadline or cancellation"):
            plan_windows(Expiring(mode), "q", ["short"], 128, deadline=1.0, cancel_event=cancel)


def test_window_long_nonmonotonic_slices_still_independently_verified():
    class NonMonotonic(_CharacterTokenizer):
        def __init__(self):
            self.calls = []
        def encode(self, query, text_pair=None, add_special_tokens=True, truncation=False):
            self.calls.append(text_pair)
            tokens = super().encode(query, text_pair, add_special_tokens, truncation)
            # Deliberately non-monotonic near the binary-search boundary.
            return tokens + [0] * 64 if 100 <= len(text_pair or "") <= 108 else tokens
    tokenizer = NonMonotonic()
    text = "a" * 75 + " " + "b" * 103
    spans = plan_windows(tokenizer, "q", [text], 128)
    assert spans[0][1] == 0 and spans[-1][2] == len(text)
    assert all(a[2] >= b[1] for a, b in zip(spans, spans[1:]))
    first = text[spans[0][1]:spans[0][2]]
    assert tokenizer.calls.count(first) >= 2
    for _, start, end in spans:
        assert len(tokenizer.encode("q", text_pair=text[start:end])) <= 128
