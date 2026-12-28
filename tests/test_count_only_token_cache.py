"""Exact count consumers avoid token sequence retention and copying."""
import array
from types import SimpleNamespace
import pytest
from local_ai_hub import code_tokens
from local_ai_hub.fast_tokenizer_cache import FastTokenizerCache


def test_production_count_path_keeps_receipts_without_retained_ids(monkeypatch):
    calls = []
    def encode(text, *, disallowed_special):
        calls.append((text, disallowed_special))
        return list(range(1000, 1000 + len(text)))
    monkeypatch.setattr(code_tokens, "_GLOBAL_FAST_TOKENIZER_CACHE", None)
    monkeypatch.setattr(code_tokens, "offline_encoding", lambda _: SimpleNamespace(encode=encode))
    text = "const čtyři = '🚀';\r\n"
    for name in ("cl100k_base", "o200k_base"):
        expected = {"tokens": len(text), "encoding": name, "exact": True,
                    "method": "offline_verified_bpe",
                    "reference_sha256": code_tokens._ENCODINGS[name][0]}
        assert code_tokens.count_code_tokens(text, encoding=name) == expected
        expected["method"] = "fast_tokenizer_cache_hit"
        assert code_tokens.count_code_tokens(text, encoding=name) == expected
    assert calls == [(text, ()), (text, ())]
    cache = code_tokens._GLOBAL_FAST_TOKENIZER_CACHE
    assert cache.stats() == {"cached_segments": 2, "total_tokens_cached": 2 * len(text),
                             "hits": 2, "misses": 2, "hit_rate": 0.5}
    assert all(entry.token_array is None for entry in cache._entries.values())


def test_count_path_never_constructs_cache_array_or_returns_sequence(monkeypatch):
    cache = FastTokenizerCache(max_cached_tokens=12)
    monkeypatch.setattr(code_tokens, "_GLOBAL_FAST_TOKENIZER_CACHE", cache)
    monkeypatch.setattr(code_tokens, "offline_encoding", lambda _: SimpleNamespace(encode=lambda *a, **k: [1000, 1001, 1002]))
    def forbid(*args, **kwargs):
        pytest.fail("count-only caller must not store/copy token arrays")
    monkeypatch.setattr(array, "array", forbid)
    monkeypatch.setattr(cache, "get_tokens", forbid)
    assert code_tokens.count_code_tokens("same source")["tokens"] == 3
    assert code_tokens.count_code_tokens("same source")["method"] == "fast_tokenizer_cache_hit"


def test_count_only_entries_not_falsely_returned_as_token_ids():
    cache = FastTokenizerCache(max_cached_tokens=10)
    assert cache.store_token_count("source", 3) == 3
    assert cache.get_token_count("source") == 3
    assert cache.get_tokens("source") is None
    assert cache.get_tokens_view("source") is None
    assert cache.store_tokens("source", [21, 22, 23]) == 3
    assert cache.get_tokens("source") == [21, 22, 23]
    assert list(cache.get_tokens_view("source")) == [21, 22, 23]
    assert cache.get_token_count("source") == 3
    assert cache.stats()["total_tokens_cached"] == 3
    assert cache.stats()["cached_segments"] == 1
    assert cache.store_token_count("source", 8) == 8
    assert cache.get_token_count("source") == 3
    assert cache.get_tokens("source") == [21, 22, 23]


def test_generic_oversize_neither_evicts_nor_materializes_sequence(monkeypatch):
    cache = FastTokenizerCache(max_cached_tokens=4)
    cache.store_tokens("working", [1, 2, 3])
    class Huge:
        def __len__(self): return 100
        def __iter__(self): pytest.fail("oversized sequence must never be copied")
    assert cache.store_tokens("oversized", Huge()) == 100
    assert cache.get_tokens("working") == [1, 2, 3]
    assert cache.get_tokens("oversized") is None
    assert cache.stats()["total_tokens_cached"] == 3


def test_count_oversize_does_not_evict_or_cache():
    cache = FastTokenizerCache(max_cached_tokens=4)
    assert cache.store_token_count("working", 3) == 3
    assert cache.store_token_count("oversized", 100) == 100
    assert cache.get_token_count("working") == 3
    assert cache.get_token_count("oversized") is None
    assert cache.stats()["cached_segments"] == 1
    assert cache.stats()["total_tokens_cached"] == 3


def test_empty_sequence_entries_still_retrievable_but_bounded():
    cache = FastTokenizerCache(max_cached_tokens=3)
    for i in range(10):
        assert cache.store_tokens(str(i), []) == 0
    assert cache.stats()["cached_segments"] == 3
    assert cache.stats()["total_tokens_cached"] == 0
    assert cache.get_tokens("0") is None
    assert cache.get_tokens("9") == []
    assert cache.get_token_count("9") == 0


def test_zero_count_entries_have_same_bounded_budget_and_truthful_stats():
    cache = FastTokenizerCache(max_cached_tokens=3)
    for i in range(10):
        assert cache.store_token_count(str(i), 0) == 0
    assert cache.stats()["cached_segments"] == 3
    assert cache.stats()["total_tokens_cached"] == 0
    assert cache.get_token_count("0") is None
    assert cache.get_token_count("9") == 0
    assert cache.get_tokens("9") is None
    assert cache.store_token_count("two", 2) == 2
    assert cache.stats()["cached_segments"] == 2
    assert cache.stats()["total_tokens_cached"] == 2
    assert cache.get_token_count("9") == 0


def test_zero_capacity_records_no_entry():
    cache = FastTokenizerCache(max_cached_tokens=0)
    assert cache.store_tokens("zero", []) == 0
    assert cache.store_token_count("empty", 0) == 0
    assert cache.stats()["cached_segments"] == 0


def test_count_only_hit_updates_existing_lru_policy(monkeypatch):
    import local_ai_hub.fast_tokenizer_cache as module
    tick = iter(range(30))
    monkeypatch.setattr(module.time, "time", lambda: next(tick))
    cache = FastTokenizerCache(max_cached_tokens=4)
    cache.store_token_count("first", 2)
    cache.store_tokens("second", [1, 2])
    assert cache.get_token_count("first") == 2
    cache.store_token_count("third", 2)
    assert cache.get_tokens("second") is None
    assert cache.get_token_count("first") == 2
    assert cache.get_token_count("third") == 2


@pytest.mark.parametrize("count", [-1, True, 1.5])
def test_invalid_explicit_count_not_cached(count):
    cache = FastTokenizerCache(max_cached_tokens=4)
    with pytest.raises(ValueError):
        cache.store_token_count("invalid", count)
    assert cache.stats()["cached_segments"] == 0


def test_count_path_nonexistent_tokenizer_does_not_reuse_prior_exact_count(monkeypatch):
    monkeypatch.setattr(code_tokens, "_GLOBAL_FAST_TOKENIZER_CACHE", None)
    monkeypatch.setattr(code_tokens, "offline_encoding", lambda _: SimpleNamespace(encode=lambda *a, **kw: [1000]))
    assert code_tokens.count_code_tokens("source")["exact"] is True
    monkeypatch.setattr(code_tokens, "offline_encoding", lambda _: None)
    r = code_tokens.count_code_tokens("source")
    assert r["exact"] is False
    assert r["method"] == "code_subword_estimate_v1"


def test_real_oversized_sequence_cannot_evict_ordinary_existing_hit():
    cache = FastTokenizerCache(max_cached_tokens=4)
    assert cache.store_tokens("ordinary", [101, 102]) == 2
    assert cache.store_tokens("oversized", [11, 12, 13, 14, 15]) == 5
    assert cache.get_tokens("ordinary") == [101, 102]
    assert cache.get_tokens("oversized") is None
    assert cache.stats()["total_tokens_cached"] == 2


def test_production_oversize_stays_exact_but_does_not_destroy_warm_hit(monkeypatch):
    cache = FastTokenizerCache(max_cached_tokens=4)
    monkeypatch.setattr(code_tokens, "_GLOBAL_FAST_TOKENIZER_CACHE", cache)
    calls = []
    def encode(text, **kwargs):
        calls.append(text)
        return [1000] * (2 if text == "ordinary" else 5)
    monkeypatch.setattr(code_tokens, "offline_encoding", lambda _: SimpleNamespace(encode=encode))
    assert code_tokens.count_code_tokens("ordinary")["tokens"] == 2
    for _ in range(2):
        result = code_tokens.count_code_tokens("oversized")
        assert result["tokens"] == 5 and result["exact"] is True
        assert result["method"] == "offline_verified_bpe"
    assert code_tokens.count_code_tokens("ordinary")["method"] == "fast_tokenizer_cache_hit"
    assert calls == ["ordinary", "oversized", "oversized"]
    assert cache.stats()["total_tokens_cached"] == 2


def test_two_encoding_token_economy_response_parity(monkeypatch):
    from local_ai_hub.token_economy import count_tokens_with_provenance
    monkeypatch.setattr(code_tokens, "_GLOBAL_FAST_TOKENIZER_CACHE", None)
    calls = []
    def encode(name, text, **kwargs):
        calls.append((name, text))
        return list(range(1000, 1000 + (9 if name == "o200k_base" else 7)))
    monkeypatch.setattr(code_tokens, "offline_encoding",
        lambda name: SimpleNamespace(encode=lambda text, **kw: encode(name, text, **kw)))
    text = "const čtyři = 4;\n"
    cold, first = count_tokens_with_provenance(text)
    warm, second = count_tokens_with_provenance(text)
    assert cold == warm == (2, 4, len(text), 9, 7)
    assert first["exact"] is second["exact"] is True
    assert first["method"] == second["method"] == "offline_verified_bpe"
    assert first["accuracy_bound_verified"] is second["accuracy_bound_verified"] is True
    assert first["by_encoding"]["o200k_base"]["method"] == "offline_verified_bpe"
    assert second["by_encoding"]["o200k_base"]["method"] == "fast_tokenizer_cache_hit"
    assert first["by_encoding"]["cl100k_base"]["method"] == "offline_verified_bpe"
    assert second["by_encoding"]["cl100k_base"]["method"] == "fast_tokenizer_cache_hit"
    assert calls == [("o200k_base", text), ("cl100k_base", text)]
