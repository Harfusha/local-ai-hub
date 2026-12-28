from local_ai_hub.mcp_instrumentation import _project_minimal_agent_response
from local_ai_hub.projection import AgentProjector


def test_minimal_search_preserves_incomplete_unverified_ranges():
    result = {"success": True, "results": [{
        "path": "source.py", "start_line": 3, "end_line": 5,
        "text": "one\ntwo\nthree", "partial": True,
    }]}
    minimal = _project_minimal_agent_response(result, "local_ai_repo", "search")
    hit = minimal["results"][0]
    assert hit["returned_end_line"] == 2
    assert hit["projection_incomplete_ranges"] == [{"start_line": 3, "end_line": 5}]
    assert "projection_recovery" not in hit


def test_public_agent_projection_marks_truncated_verified_text():
    source = {"path": "source.py", "start_line": 1, "end_line": 3,
              "snapshot_verified": True, "content_hash": "a" * 64,
              "text": "first\n" + "x" * 2000 + "\nthird"}
    hit = AgentProjector().project({"evidence": [source]}, agent="codex")["evidence"][0]
    assert hit["returned_end_line"] == 1
    assert hit["projection_incomplete_ranges"] == [{"start_line": 2, "end_line": 3}]
    assert hit["projection_recovery"]["content_hash"] == "a" * 64
