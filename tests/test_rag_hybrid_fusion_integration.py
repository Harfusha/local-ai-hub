"""Production retrieval fusion regressions for independently ranked sources."""

from src.local_ai_hub.rag_retrieval import _fuse_retrieval_rankings


def _candidate(path: str, chunk_no: int, *, fts_score: float = 0.0) -> dict:
    return {
        "path": path,
        "chunk_no": chunk_no,
        "content_hash": f"{path}:{chunk_no}",
        "text": f"candidate {path} {chunk_no}",
        "embedding_score": 0.75,
        "fts_score": fts_score,
    }


def test_fuses_independent_dense_and_lexical_rankings_with_metadata():
    dense = [_candidate("a.py", 0), _candidate("b.py", 1)]
    lexical = [_candidate("b.py", 1, fts_score=9.0), _candidate("c.py", 2, fts_score=8.0)]

    fused = _fuse_retrieval_rankings(
        dense,
        lexical,
        weights={"dense": 1.0, "lexical": 2.0, "ast": 0.0},
        limit=10,
    )

    assert [(item["path"], item["chunk_no"]) for item in fused] == [
        ("b.py", 1),
        ("c.py", 2),
        ("a.py", 0),
    ]
    assert fused[0]["sources"] == ["dense", "lexical"]
    assert fused[0]["dense_rank"] == 2
    assert fused[0]["lexical_rank"] == 1
    assert fused[0]["fts_score"] == 9.0
    assert fused[1]["sources"] == ["lexical"]
    assert fused[1]["embedding_score"] == 0.0


def test_fusion_falls_back_to_available_single_ranking_and_keeps_stable_ties():
    tied = _fuse_retrieval_rankings(
        [_candidate("z.py", 0), _candidate("a.py", 0)],
        [_candidate("a.py", 0), _candidate("z.py", 0)],
        weights={"dense": 1.0, "lexical": 1.0, "ast": 0.0},
        limit=10,
    )
    assert [item["path"] for item in tied] == ["a.py", "z.py"]

    dense_only = _fuse_retrieval_rankings(
        [_candidate("z.py", 0), _candidate("a.py", 0)],
        [],
        weights={"dense": 1.0, "lexical": 1.0, "ast": 0.0},
        limit=10,
    )
    assert [item["path"] for item in dense_only] == ["z.py", "a.py"]
    assert all(item["sources"] == ["dense"] for item in dense_only)

    lexical_only = _fuse_retrieval_rankings(
        [],
        [_candidate("lex.py", 3, fts_score=4.0)],
        weights={"dense": 1.0, "lexical": 1.0, "ast": 0.0},
        limit=10,
    )
    assert len(lexical_only) == 1
    assert lexical_only[0]["path"] == "lex.py"
    assert lexical_only[0]["sources"] == ["lexical"]
    assert lexical_only[0]["embedding_score"] == 0.0
