from __future__ import annotations

from unittest.mock import patch

from local_ai_hub.mcp_server import local_ai_repo
from local_ai_hub.operation_contracts import validate_operation_arguments


def test_structural_search_exposes_max_results_without_overloading_max_tokens(tmp_path):
    from local_ai_hub.structural_search import search_structurally

    with patch("local_ai_hub.mcp_server.CLIENT") as client:
        client.post.return_value = search_structurally(
            str(tmp_path), "fn:target", max_results=75,
            is_symlink_or_reparse_point=lambda p: p.is_symlink(),
        )

        response = local_ai_repo(
            action="structural_search",
            root=str(tmp_path),
            query="fn:target",
            max_results=75,
        )

        assert response["success"] is True
        request = next(
            call for call in client.post.call_args_list
            if "/api/repo/structural_search" in str(call)
        )
        assert request.args[1]["max_results"] == 75


def test_structural_search_contract_separates_result_count_from_model_tokens(tmp_path):
    request = {"root": str(tmp_path), "query": "fn:target"}
    assert validate_operation_arguments(
        "local_ai_repo", "structural_search", {**request, "max_results": 75},
    ) is None
    error = validate_operation_arguments(
        "local_ai_repo", "structural_search", {**request, "max_tokens": 1800},
    )
    assert error is not None
    reason, _, allowed = error.partition(" (omit max_tokens; allowed for action='structural_search': ")
    assert reason == "max_tokens is not valid for action='structural_search'"
    arguments = allowed.removesuffix(")").split(", ")
    assert "max_results" in arguments and "max_tokens" not in arguments
