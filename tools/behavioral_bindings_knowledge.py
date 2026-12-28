"""Reviewed knowledge and RAG behavior selectors for the surface gate."""

REVIEWED = {
    "HTTP GET::/api/rag/workspaces": ("tests/test_knowledge_rag_surface_behavior.py::test_http_index_and_workspace_listing", "/api/rag/workspaces", "Lists the workspace populated by a synchronous index."),
    "HTTP GET::/api/repo/knowledge/metadata-preview": ("tests/test_knowledge_rag_surface_behavior.py::test_http_knowledge_metadata_preview", "/api/repo/knowledge/metadata-preview", "Returns scoped declaration metadata and kind inventory."),
    "HTTP POST::/api/rag/index": ("tests/test_knowledge_rag_surface_behavior.py::test_http_index_and_workspace_listing", "/api/rag/index", "Indexes the source file and exposes its workspace."),
    "HTTP POST::/api/rag/search": ("tests/test_http_route_operation_acceptance.py::test_http_rag_search_falls_back_to_lexical_when_embedding_unavailable", "/api/rag/search", "Returns lexical fallback results when embedding is unavailable."),
    "HTTP POST::/api/rag/ingest_document": ("tests/test_http_route_operation_acceptance.py::test_http_post_rag_ingest_acceptance", "/api/rag/ingest_document", "Accepts valid document ingestion and rejects invalid workspace."),
    "HTTP POST::/api/rag/ingest_diagram": ("tests/test_http_route_operation_acceptance.py::test_http_post_rag_ingest_acceptance", "/api/rag/ingest_diagram", "Rejects diagram ingestion outside the authorized root."),
    "HTTP POST::/api/rag/docset/index": ("tests/test_http_route_operation_acceptance.py::test_http_docset_index_submits_canonical_workspace", "/api/rag/docset/index", "Submits the canonical docset workspace and root."),
    "HTTP POST::/api/rag/docset/search": ("tests/test_http_route_operation_acceptance.py::test_http_docset_search_passes_deadline_and_preserves_workspace", "/api/rag/docset/search", "Returns docset results with canonical workspace and deadline."),
    "HTTP POST::/api/repo/knowledge/manage": ("tests/test_pr9_business_acceptance_http.py::test_real_http_publish_rebuild_and_read_business_state", "/api/repo/knowledge/manage", "Publishes authorized declarations and rejects unauthorized writes."),
    "HTTP POST::/api/repo/knowledge/query": ("tests/test_pr9_business_acceptance_http.py::test_real_http_publish_rebuild_and_read_business_state", "/api/repo/knowledge/query", "Returns the published business state through HTTP."),
    "MCP action local_ai_rag::index": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_index_forwards_root_and_workspace", "index", "Forwards the requested root and workspace to indexing."),
    "MCP action local_ai_rag::list": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_list_returns_available_workspace_records", "list", "Returns the available workspace records."),
    "MCP action local_ai_rag::search": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_search_clamps_top_k_and_uses_root_workspace_default", "search", "Clamps result count and selects the root workspace."),
    "MCP action local_ai_rag::ingest_document": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_ingest_document_forwards_content_and_quick_timeout", "ingest_document", "Forwards explicit document content with bounded timeout."),
    "MCP action local_ai_rag::ingest_diagram": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_ingest_diagram_forwards_image_path_and_caption", "ingest_diagram", "Forwards diagram path and caption."),
    "MCP action local_ai_rag::docset_index": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_docset_index_uses_workspace_as_name_and_returns_index_receipt", "docset_index", "Forwards the named docset and returns its index receipt."),
    "MCP action local_ai_rag::docset_search": ("tests/test_rag_work_operation_acceptance.py::test_mcp_rag_docset_search_uses_workspace_and_clamps_top_k", "docset_search", "Searches the named docset with bounded result count."),
    "MCP action local_ai_repo::knowledge_query": ("tests/test_mcp_knowledge_http_real.py::test_repository_knowledge_query_through_mcp_and_http", "knowledge_query", "Returns scoped declarations and verifies graph revisions over MCP and HTTP."),
}
