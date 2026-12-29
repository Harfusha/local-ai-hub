"""Shortened graph pages retain their actual graph command and revision."""
from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.mcp_response_compact import _shorter_business_pages
from local_ai_hub.repo_knowledge import query_repository_knowledge

_KINDS = ("sql", "python", "javascript", "csharp", "rust", "go", "php")
_REVISION = "a" * 64


def _prefix(kind):
    return f"business logic {kind} " + ("graph" if kind == "sql" else "calls")


def _fixture(kind, count, statement_size=20):
    graph = {"status": "available", "revision": _REVISION, "scanned_files": 2,
             "unparsed_files": 0, "relationships": [], "evidence": []}
    calls = []
    for i in range(count):
        ref = f"E{i}"
        graph["relationships"].append({"source_entity": f"caller_{i}", "target_entity": "callee",
                                       "statement": chr(65 + i) * statement_size, "evidence_ids": [ref]})
        graph["evidence"].append({"id": ref, "source": {"path": "fixture.py", "quote": f"call_{i}"}})

    def read(root):
        calls.append(root)
        return graph

    return SimpleNamespace(**{f"project_business_logic_{kind}_graph": read}), graph, calls


def _query(root, text, provider, limit=2):
    payload = {"root": str(root), "query": text, "limit": limit}
    base = query_repository_knowledge({"security": {"allowed_roots": [str(root)]}}, payload)
    assert base["success"] is True and base["issues"] == ["source_page_only"]
    return attach_project_business_logic_draft(str(root), text, base, provider, limit=limit)


def test_graph_shortening_keeps_kind_even_if_raw_terminal_page_has_no_cursor(tmp_path):
    for kind in _KINDS:
        for count, offset in ((2, 0), (5, 2)):
            provider, graph, calls = _fixture(kind, count)
            prefix = _prefix(kind)
            query = prefix if offset == 0 else f"{prefix} page {offset} {_REVISION}"
            raw = _query(tmp_path, query, provider)["business_logic_draft"]
            assert raw["claim_page"]["count"] == 2
            if not offset:
                assert "previous_query" not in raw and "next_query" not in raw
            shorter = next(_shorter_business_pages(raw))
            assert shorter["relationships"] == graph["relationships"][offset:offset+1]
            assert shorter["evidence"] == graph["evidence"][offset:offset+1]
            assert shorter["claim_page"] == {**raw["claim_page"], "count": 1}
            assert shorter.get("previous_query") == raw.get("previous_query")
            assert business_logic_command(shorter["next_query"]) == (f"{kind}_graph", (offset+1, _REVISION))
            continued = _query(tmp_path, shorter["next_query"], provider)["business_logic_draft"]
            assert continued["relationships"] == graph["relationships"][offset+1:offset+3]
            assert len(calls) == 2


def test_tight_actual_mcp_wire_graph_uses_first_undelivered_graph_offset(tmp_path):
    from tests.test_business_logic_query_projection import _wire_business

    for kind in _KINDS:
        provider, graph, calls = _fixture(kind, 2, statement_size=4900)
        raw = _query(tmp_path, _prefix(kind), provider)
        assert raw["business_logic_draft"]["claim_page"]["count"] == 2
        delivered = _wire_business(raw, budget=2400)["business_logic_draft"]
        assert delivered["claim_page"]["count"] == 1
        assert delivered["relationships"] == graph["relationships"][:1]
        assert delivered["evidence"] == graph["evidence"][:1]
        assert business_logic_command(delivered["next_query"]) == (f"{kind}_graph", (1, _REVISION))
        continued = _query(tmp_path, delivered["next_query"], provider)["business_logic_draft"]
        assert continued["relationships"] == graph["relationships"][1:]
        assert len(calls) == 2


def test_ordinary_draft_source_claim_and_observation_continuations_are_unchanged():
    provider, graph, _ = _fixture("python", 3)
    raw = {"status": "generated_draft", "epistemic_class": "llm_draft", "generation_method": "model",
           "summary": "", "summary_evidence_ids": [], "rules": [], "processes": [], "entities": [],
           "relationships": graph["relationships"][:2], "evidence": graph["evidence"][:2],
           "claim_page": {"offset": 1, "count": 2, "total": 3, "revision": _REVISION},
           "previous_query": f"business logic draft page 0 {_REVISION}"}
    # Similar metadata on a normal model draft must not make it a graph.
    raw["python_graph"] = {"scanned_files": 2}
    shorter = next(_shorter_business_pages(raw))
    assert shorter["next_query"] == f"business logic draft page 2 {_REVISION}"
    assert shorter["previous_query"] == raw["previous_query"]
    source_page = {**raw, "claim_page": {**raw["claim_page"], "source_page": 2, "catalog_revision": "b"*64}}
    assert next(_shorter_business_pages(source_page))["next_query"] == (
        f"business logic source claims 2 2 {'b'*64} {_REVISION}"
    )
    observations = {**raw, "relationships": [], "claim_page": {**raw["claim_page"], "kind": "observations"}}
    assert next(_shorter_business_pages(observations))["next_query"] == f"business logic draft page 2 {_REVISION}"
