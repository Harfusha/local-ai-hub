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


def test_source_queries_preserve_small_but_semantic_source_differences():
    from src.local_ai_hub.hybrid_fusion import deduplicate_candidates
    from src.local_ai_hub.rag_chunking import _fragment_hash, _simhash

    base = (
        "def calculate_limit(value, config):\n"
        "    normalized = config.normalize(value)\n"
        "    if normalized > 17:\n"
        "        raise ValueError('outside bounds')\n"
        "    return normalized\n"
        + "".join(f"    # structured context line {i}: preserve an ordinary source fact\n"
                  for i in range(10))
    )
    variants = [
        base,
        base.replace("> 17", ">= 17"),
        base.replace("17:", "19:"),
        base.replace("ValueError", "TypeError"),
        base.replace("        raise ValueError", "    raise ValueError"),
        base.replace("normalized >", "normalized <"),
    ]
    rows = [{"path": f"src/module{i}.py", "text": text,
             "content_hash": _fragment_hash(text), "chunk_no": 0}
            for i, text in enumerate(variants)]
    assert len({row["content_hash"] for row in rows}) == len(rows)
    assert all((_simhash(base) ^ _simhash(text)).bit_count() <= 3 for text in variants)
    duplicate = {**rows[0], "path": "src/copy.py"}
    candidates = [rows[0], duplicate, *rows[1:]]
    for query in ("Trace implementation of limit in src/rules.py", "najdi funkci a oprav chybu"):
        assert deduplicate_candidates(candidates, 10, query=query) == rows
        assert deduplicate_candidates(candidates, 3, query=query) == rows[:3]
    assert deduplicate_candidates(candidates, 10) == rows[:1]
    assert deduplicate_candidates(candidates, 10, query="summarize README documentation") == rows[:1]
