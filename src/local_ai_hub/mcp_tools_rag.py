from __future__ import annotations

from typing import Any, Literal, TypeAlias
from urllib.parse import urlencode

from local_ai_hub.operation_contracts import operation_actions
from local_ai_hub.rag_constants import RAG_WORKSPACE_DEFAULT_LIMIT

RagAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_rag"))

def local_ai_rag(
    action: RagAction,
    root: str = ".",
    workspace: str = "",
    query: str = "",
    top_k: int = 6,
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
    content: str = "",
    title: str = "",
    metadata: dict[str, Any] | None = None,
    document_languages: dict[str, str | None] | None = None,
    language: str | None = None,
    image_path: str = "",
    caption: str = "",
    limit: int = RAG_WORKSPACE_DEFAULT_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """MCP public tool entrypoint. Fallback semantic retrieval after deterministic and indexed repository evidence. Search defaults workspace to the explicit repository root. RAG index submits through the durable job queue on cold start or when measured latency exceeds its 30-second budget; use local_ai_task status/wait/result with its returned job_id. Reranking follows its local configuration and runtime availability; evaluation receipts do not gate it. If reranking is disabled, unavailable, or rejected by resource admission, retrieval keeps its baseline ranking. CUDA is preferred on NVIDIA, with CPU fallback subject to actual request and resource limits. Document ingestion requires non-empty content; title and metadata are optional. Diagram ingestion requires image_path; caption and metadata are optional. Raster diagrams are indexed as metadata-only; SVG text nodes are indexed with their extraction provenance. Use when: cheaper indexed paths are insufficient. Skip when: deterministic or indexed evidence already answers the question."""
    from . import mcp_server as services_module
    if not services_module.FEATURES.rag:
        return {"success": False, "status_code": 403, "unsupported": True, "terminal": True, "retryable": False, "error": "RAG backend is disabled (features.rag=false in config.toml)"}
    valid_actions = tuple(services_module.RagAction.__args__)
    if not isinstance(action, str) or action not in valid_actions:
        action_label = action if isinstance(action, str) else f"<{type(action).__name__}>"
        return services_module._invalid_action("local_ai_rag", action_label, valid_actions, "Use RAG only when cheaper Local AI Hub evidence is insufficient.")
    if action == "list":
        from .mcp_response_budget import invalid_workspace_page, workspace_page_prefix, workspace_page_receipt

        page = urlencode({"limit": limit, "offset": offset})
        result = services_module.CLIENT.get(f"/api/rag/workspaces?{page}")
        if isinstance(result, dict) and result.get("success") is True:
            receipt = workspace_page_receipt(result, limit=limit, offset=offset)
            if receipt is None:
                return invalid_workspace_page()
            # Keep full verified rows until the exact mirrored wire is fitted.
            return services_module.account_projection(result, workspace_page_prefix(receipt, len(receipt["workspaces"])))
        return services_module._compact(result)
    if action == "docset_index" and (not isinstance(workspace, str) or not workspace.strip()):
        return {"success": False, "status_code": 400, "error": "workspace is required for action='docset_index'", "terminal": True, "retryable": False}
    if action == "docset_search" and (
        not isinstance(workspace, str) or not workspace.strip()
        or not isinstance(query, str) or not query.strip()
    ):
        field = "workspace" if not isinstance(workspace, str) or not workspace.strip() else "query"
        return {"success": False, "status_code": 400, "error": f"{field} is required for action='docset_search'", "terminal": True, "retryable": False}
    if action == "search" and (not isinstance(query, str) or not query.strip()):
        return {"success": False, "status_code": 400, "error": "query is required for action='search'", "terminal": True, "retryable": False}
    if action in {"index", "search", "docset_index", "ingest_document", "ingest_diagram"}:
        explicit_root = str(root or "").strip()
        if not services_module.is_rooted_path(explicit_root):
            return {
                "success": False,
                "status_code": 400,
                "terminal": True,
                "retryable": False,
                "error": "RAG repository actions require an explicit absolute project root; do not use MCP process cwd",
            }
        root = services_module._client_root(explicit_root)
    else:
        root = services_module._client_root(root)
    effective_workspace = workspace.strip() or root
    if action in {"index", "search", "ingest_document", "ingest_diagram"} and (
        not workspace.strip() or services_module.is_rooted_path(workspace.strip())
    ):
        effective_workspace = services_module.canonical_workspace_id(root)
    if action == "index":
        request = {
            "root": root,
            "workspace": effective_workspace,
            "delivery": "auto",
            "latency_budget_ms": 30_000,
        }
        if document_languages is not None:
            request["document_languages"] = document_languages
        return services_module._compact(services_module.CLIENT.post(
            "/api/rag/index", request, timeout=services_module._timeout("long"),
        ))
    if action == "search":
        # Reranking is an optional local stage; its runtime owns load, resource,
        # timeout and output validation. Evaluation receipts are informational.
        use_reranker = getattr(services_module.FEATURES, "reranking_enabled", False) is True
        return services_module._compact(services_module.CLIENT.post("/api/rag/search", {
            "root": root, "query": query, "workspace": effective_workspace,
            "top_k": max(1, min(top_k, 12)), "use_reranker": use_reranker,
            **({"language": language} if language is not None else {}),
        }), extra_fields=["reindex_requested", "reindex_scheduled", "reindex_required", "retrieval_execution"])
    if action == "docset_index":
        request = {"name": workspace, "root": root}
        if document_languages is not None:
            request["document_languages"] = document_languages
        return services_module._compact(services_module.CLIENT.post(
            "/api/rag/docset/index", request, timeout=services_module._timeout("long"),
        ))
    if action == "docset_search":
        return services_module._compact(services_module.CLIENT.post("/api/rag/docset/search", {
            "name": workspace, "query": query, "top_k": max(1, min(top_k, 12)),
            **({"language": language} if language is not None else {}),
        }), extra_fields=["retrieval_execution"])
    if action == "ingest_document":
        if not isinstance(content, str) or not content.strip():
            return services_module._compact({
                "success": False,
                "status_code": 400,
                "terminal": True,
                "retryable": False,
                "error": "content is required for ingest_document",
            }, "status")
        return services_module._compact(services_module.CLIENT.post("/api/rag/ingest_document", {
            "root": root, "workspace": effective_workspace,
            "content": content,
            "title": title,
            "metadata": metadata if isinstance(metadata, dict) else None,
        }, timeout=services_module._timeout("quick")), "status")
    if action == "ingest_diagram":
        if not isinstance(image_path, str) or not image_path.strip():
            return services_module._compact({
                "success": False,
                "status_code": 400,
                "terminal": True,
                "retryable": False,
                "error": "image_path is required for ingest_diagram",
            }, "status")
        return services_module._compact(services_module.CLIENT.post("/api/rag/ingest_diagram", {
            "root": root, "workspace": effective_workspace,
            "image_path": image_path,
            "caption": caption,
            "metadata": metadata if isinstance(metadata, dict) else None,
        }, timeout=services_module._timeout("quick")), "status")
    return services_module._invalid_action("local_ai_rag", action, tuple(services_module.RagAction.__args__), "Use RAG only when cheaper Local AI Hub evidence is insufficient.")
