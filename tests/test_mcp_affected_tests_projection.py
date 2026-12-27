from local_ai_hub.mcp_tools_repo import _bounded_affected_tests_response


def test_affected_tests_projection_marks_omitted_candidates_incomplete():
    original = {"success": True, "selection_complete": True,
                "test_files": [f"tests/test_{i}.py" for i in range(12)],
                "suggested_command": "pytest all"}
    result = _bounded_affected_tests_response(original)
    assert len(result["test_files"]) == 8
    assert result["test_files_omitted_count"] == 4
    assert result["response_truncated"] is True
    assert result["selection_complete"] is False
    assert "suggested_command" not in result
    assert len(original["test_files"]) == 12


def test_affected_tests_projection_preserves_complete_small_result():
    original = {"success": True, "selection_complete": True, "test_files": ["test_a.py"],
                "suggested_command": "pytest test_a.py"}
    assert _bounded_affected_tests_response(original) == original


def test_affected_tests_mcp_preserves_bounded_selection(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    response = {"success": True, "selection_complete": True,
                "test_files": [f"tests/test_{i}.py" for i in range(12)],
                "suggested_command": "pytest all"}
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: response)
    result = local_ai_repo(action="affected_tests", root=str(tmp_path), path="src/a.py")
    assert len(result["test_files"]) == 8
    assert result["test_files_omitted_count"] == 4
    assert result["selection_complete"] is False
    assert "suggested_command" not in result
    full = local_ai_repo(action="affected_tests", root=str(tmp_path), path="src/a.py",
                         response_profile="standard")
    assert full["test_files"] == response["test_files"]
    assert full["selection_complete"] is True
