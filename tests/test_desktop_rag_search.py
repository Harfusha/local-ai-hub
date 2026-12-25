"""Bounded native RAG search bridge contract."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from local_ai_hub.process_utils import canonical_workspace_id
from tools.desktop_dispatch import dispatch


def bridge():
    import tools.desktop as desktop

    return SimpleNamespace(
        text_field=desktop.text_field,
        explicit_root=desktop.explicit_root,
        checked_post=Mock(return_value={"success": True, "results": []}),
    )


def test_rag_search_uses_selected_root_and_canonical_workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    helpers = bridge()
    control = object()

    result = dispatch(helpers, control, {
        "op": "read",
        "args": {"view": "RAG search", "root": str(root), "query": "preview mesh"},
    })

    assert result == {"success": True, "results": []}
    helpers.checked_post.assert_called_once_with(
        control,
        "/api/rag/search",
        {
            "root": str(root.resolve()),
            "workspace": canonical_workspace_id(root),
            "query": "preview mesh",
            "top_k": 8,
            "use_reranker": False,
        },
        timeout=120.0,
        cancel_on_disconnect=True,
    )


def test_rag_search_posts_to_the_fixed_hub_route(tmp_path):
    import tools.desktop as desktop

    root = tmp_path / "project"
    root.mkdir()
    helpers = bridge()
    helpers.checked_post = desktop.checked_post
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.post.return_value = {"success": True, "results": []}

        result = dispatch(helpers, desktop.HubControl("config.toml"), {
            "op": "read",
            "args": {"view": "RAG search", "root": str(root), "query": "preview mesh"},
        })

        assert result == {"success": True, "results": []}
        client.post.assert_called_once_with(
            "/api/rag/search",
            {
                "root": str(root.resolve()),
                "workspace": canonical_workspace_id(root),
                "query": "preview mesh",
                "top_k": 8,
                "use_reranker": False,
            },
            timeout=120.0,
            cancel_on_disconnect=True,
        )
        client.close.assert_called_once()


@pytest.mark.parametrize("requested", [False, True])
def test_rag_search_explicit_model_rerank_is_one_request_with_local_receipt(tmp_path, requested):
    root = tmp_path / "project"
    root.mkdir()
    helpers = bridge()
    # The backend may not enable the requested model on this profile.
    raw = {"success": True, "results": [], "reranked": False,
           "component_status": {"reranker": "NOT_REQUESTED"}}
    helpers.checked_post.return_value = raw
    control = object()
    result = dispatch(helpers, control, {
        "op": "read", "args": {"view": "RAG search", "root": str(root), "query": "preview mesh",
                                  "use_reranker": requested},
    })
    helpers.checked_post.assert_called_once_with(control, "/api/rag/search", {
        "root": str(root.resolve()), "workspace": canonical_workspace_id(root), "query": "preview mesh",
        "top_k": 8, "use_reranker": requested,
    }, timeout=120.0, cancel_on_disconnect=True)
    assert result == {**raw, "desktop_reranker_requested": requested}
    assert "desktop_reranker_requested" not in raw


@pytest.mark.parametrize("invalid", [None, 0, 1, "true", [], {}])
def test_rag_search_rejects_non_boolean_rerank_choice_before_request(tmp_path, invalid):
    root = tmp_path / "project"
    root.mkdir()
    helpers = bridge()
    with pytest.raises(ValueError, match="use_reranker"):
        dispatch(helpers, object(), {
            "op": "read", "args": {"view": "RAG search", "root": str(root), "query": "preview mesh",
                                      "use_reranker": invalid},
        })
    helpers.checked_post.assert_not_called()


def test_rag_search_requires_selected_root_and_bounded_query(tmp_path):
    helpers = bridge()
    control = object()

    with pytest.raises(ValueError, match="explicit repository root"):
        dispatch(helpers, control, {
            "op": "read", "args": {"view": "RAG search", "query": "preview mesh"},
        })
    root = tmp_path / "project"
    root.mkdir()
    with pytest.raises(ValueError, match="query"):
        dispatch(helpers, control, {
            "op": "read",
            "args": {"view": "RAG search", "root": str(root), "query": "x" * 2001},
        })
    helpers.checked_post.assert_not_called()
