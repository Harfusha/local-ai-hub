"""Tests for Deterministic Hybrid Retrieval Fusion."""

from src.local_ai_hub.hybrid_fusion import (
    classify_query_intent,
    reciprocal_rank_fusion,
)


def test_classify_query_intent():
    code_q = "def handle_connection(socket: int) -> bool"
    code_intent = classify_query_intent(code_q)
    assert code_intent["ast"] > code_intent["dense"]

    concept_q = "how does authentication work across the whole architecture?"
    concept_intent = classify_query_intent(concept_q)
    assert concept_intent["dense"] > concept_intent["lexical"]


def test_reciprocal_rank_fusion():
    lex = ["file_a.py", "file_b.py", "file_c.py"]
    dense = ["file_b.py", "file_d.py", "file_a.py"]
    ast = ["file_b.py", "file_a.py", "file_e.py"]

    fused = reciprocal_rank_fusion(lex, dense, ast, k=10)
    # file_b.py is rank 2 in lex, rank 1 in dense, rank 1 in ast -> should be rank 1
    assert fused[0].doc_id == "file_b.py"
    assert "lexical" in fused[0].contributing_sources
    assert "dense" in fused[0].contributing_sources
    assert "ast" in fused[0].contributing_sources
    assert fused[0].rank == 1
