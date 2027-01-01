import hashlib
import json

import pytest

from tools.nomic_projection_anchors import screen_historical_triplets


def _raw(*rows):
    return b"".join(json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n" for row in rows)


def _train(raw, key="retrieval_triplets_sha256"):
    return {key: hashlib.sha256(raw).hexdigest()}


def _corpus(doc="Alpha Beta", query="Gamma Delta"):
    return {"documents": [{"document_id": "d1", "text": doc}],
            "cases": [{"case_id": "q1", "text": query}]}


@pytest.mark.parametrize("key", ["retrieval_triplets_sha256",
                                  "retrieval-explicit-audit-20261225_triplets_sha256"])
def test_triplet_screen_cross_role_and_unique_ids(key):
    raw = _raw(
        {"query": "search_document: ALPHA   BETA", "positive": "search_query: gamma delta",
         "negative": "Alpha Beta", "extra": 1},
        {"query": "Alpha Beta", "positive": "Gamma Delta", "negative": "other text"},
    )
    report = screen_historical_triplets(_corpus(), _train(raw, key), raw)
    assert report["row_count"] == 2
    assert report["distinct_normalized_texts"] == 3
    assert report["raw_exact_ids"] == ["d1", "q1"]
    assert report["normalized_exact_ids"] == ["d1", "q1"]
    assert report["char4_jaccard_ids"] == ["d1", "q1"]
    assert "Alpha Beta" not in json.dumps(report)
    assert "Gamma Delta" not in json.dumps(report)


@pytest.mark.parametrize(("historical", "near"), [
    ("abcdefgh", ["d1"]),     # Four shared shingles out of five.
    ("abcdefghi", []),        # Four out of six.
])
def test_triplet_char4_inclusive_threshold(historical, near):
    raw = _raw({"query": "search_query: " + historical, "positive": "x", "negative": "y"})
    report = screen_historical_triplets(_corpus("abcdefg", "zzz"), _train(raw), raw)
    assert report["raw_exact_ids"] == report["normalized_exact_ids"] == []
    assert report["char4_jaccard_ids"] == near


def test_short_exact_text_does_not_match_empty_shingle_sets():
    raw = _raw({"query": "abc", "positive": "x", "negative": "y"})
    report = screen_historical_triplets(_corpus("abc", "zz"), _train(raw), raw)
    assert report["raw_exact_ids"] == report["normalized_exact_ids"] == ["d1"]
    assert report["char4_jaccard_ids"] == []


def test_normalization_and_no_matches():
    raw = _raw({"query": "search_query: ＡＬＰＨＡ  beta", "positive": "unrelated",
                "negative": "unconnected"})
    report = screen_historical_triplets(_corpus(), _train(raw), raw)
    assert report["raw_exact_ids"] == []
    assert report["normalized_exact_ids"] == ["d1"]
    assert report["char4_jaccard_ids"] == ["d1"]
    raw = _raw({"query": "xxx", "positive": "yyy", "negative": "zzz"})
    report = screen_historical_triplets(_corpus(), _train(raw), raw)
    assert report["raw_exact_ids"] == report["normalized_exact_ids"] == report["char4_jaccard_ids"] == []


@pytest.mark.parametrize("pin", [{}, {"retrieval_triplets_sha256": "0" * 64},
                                 {"retrieval_triplets_sha256": True}])
def test_triplet_history_requires_bound_pin(pin):
    raw = _raw({"query": "a", "positive": "b", "negative": "c"})
    with pytest.raises(ValueError):
        screen_historical_triplets(_corpus(), pin, raw)


@pytest.mark.parametrize("raw", [
    b'{"query":"a","query":"b","positive":"c","negative":"d"}\n',
    b'{"query":"a","positive":"b"}\n',
    b'{"query":"","positive":"b","negative":"c"}\n',
    b'{"query":"a","positive":"  ","negative":"c"}\n',
    b'{"query":"a","positive":"b","negative":null}\n',
    b'{"query":7,"positive":"b","negative":"c"}\n',
    b'{"query":"a","positive":"b","negative":false}\n',
])
def test_malformed_triplets_rejected_even_with_matching_pin(raw):
    with pytest.raises(ValueError):
        screen_historical_triplets(_corpus(), _train(raw), raw)
