from __future__ import annotations

from typing import Any, Literal, TypeAlias

from .operation_contracts import operation_actions

ArtifactAction: TypeAlias = Literal[*operation_actions("local_ai_artifact")]


def local_ai_artifact(action: ArtifactAction = "get", artifact_id: str = "", offset: int = 0, max_chars: int = 4000, section: str = "", extra_fields: list[str] | None = None, max_response_tokens: int | None = None, response_profile: str = "", reuse_key: str = "", binary: bool = False, slices: list[dict[str, int]] | None = None, path: str = "", line_start: int = 1, line_end: int = 0, root: str = "", expected_file_sha256: str = "") -> dict[str, Any]:
    """MCP public tool entrypoint. Fetch an artifact operation defined by the shared contract. Evidence IDs start with E."""
    from . import mcp_server as services_module

    if not services_module.operation_enabled(services_module.FEATURES, "local_ai_artifact"):
        return {"success": False, "status_code": 403, "unsupported": True, "terminal": True, "retryable": False, "error": "local_ai_artifact is disabled in configuration"}
    if action == "source":
        from .repository_scope import RepositoryScopeError
        from .source_slice import authorize_source_root, read_source_slice, source_scope_error
        arguments = {"path": path, "line_start": line_start, "line_end": line_end, "max_chars": max_chars,
                     "offset": offset, "expected_file_sha256": expected_file_sha256, "root": root}
        if slices is not None:
            arguments["slices"] = slices
        error = services_module.validate_operation_arguments("local_ai_artifact", "source", arguments)
        if error is not None:
            return {"success": False, "status_code": 400, "error": error, "terminal": True, "retryable": False}
        arguments.pop("root")
        try:
            target_workspace = authorize_source_root(services_module.CFG, root)
        except RepositoryScopeError as exc:
            return source_scope_error(exc)
        return services_module._compact(read_source_slice(target_workspace, **arguments), "artifact")
    if slices is not None:
        if action not in {"get", "slice"}:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "slices are only valid for get or slice actions"}
        if not isinstance(slices, list) or not slices or len(slices) > 16:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "slices must contain 1 to 16 ranges"}
        aggregate_max_chars = min(services_module.MAX_TEXT, 50_000)
        total_requested = 0
        for item in slices:
            if not isinstance(item, dict) or set(item) != {"offset", "max_chars"}:
                return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "each slice must contain only offset and max_chars"}
            item_offset, item_max_chars = item["offset"], item["max_chars"]
            if isinstance(item_offset, bool) or not isinstance(item_offset, int) or item_offset < 0:
                return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "slice offset must be a non-negative integer"}
            if isinstance(item_max_chars, bool) or not isinstance(item_max_chars, int) or not 1 <= item_max_chars <= 50_000:
                return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "slice max_chars must be between 1 and 50000"}
            total_requested += item_max_chars
            if total_requested > aggregate_max_chars:
                return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": f"combined slice max_chars cannot exceed {aggregate_max_chars}"}
    validation_arguments: dict[str, Any] = {}
    if path != "":
        validation_arguments["path"] = path
    if root != "":
        validation_arguments["root"] = root
    if line_start != 1:
        validation_arguments["line_start"] = line_start
    if line_end != 0:
        validation_arguments["line_end"] = line_end
    if expected_file_sha256 != "":
        validation_arguments["expected_file_sha256"] = expected_file_sha256
    if action in {"get", "slice"}:
        validation_arguments.update({
            "artifact_id": artifact_id,
            "offset": offset,
            "max_chars": max_chars,
            "section": section,
            "binary": binary,
        })
        if slices is not None:
            validation_arguments["slices"] = slices
    if extra_fields is not None:
        validation_arguments["extra_fields"] = extra_fields
    validation_error = services_module.validate_operation_arguments("local_ai_artifact", action, validation_arguments)
    if validation_error is not None:
        return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": validation_error}
    requested_max_chars = max_chars
    if action in {"get", "slice"}:
        if not isinstance(binary, bool):
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "binary must be a boolean"}
        if slices is None and not binary:
            text_limit = min(services_module.MAX_TEXT, 50_000)
            if text_limit < 1:
                return {"success": False, "status_code": 500, "error": "MCP text limit is invalid", "terminal": True, "retryable": False}
            # max_chars is a caller maximum, not a requirement to return that
            # many characters. Keep the existing transport cap and let the
            # backend observe the real range and continuation.
            max_chars = min(max_chars, text_limit)

    def bounded_scalar_receipt(result: dict[str, Any]) -> dict[str, Any]:
        if max_chars == requested_max_chars or result.get("success") is not True:
            return result
        result = {**result, "requested_max_chars": requested_max_chars, "effective_max_chars": max_chars}
        if result.get("next_offset") is not None:
            result["budget_limited"] = True
        return result
    if slices is not None:
        if section or binary or offset != 0 or max_chars != 4000:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "multi-slice retrieval cannot be combined with section, binary, offset, or max_chars"}
    if action == "list":
        return services_module._compact(services_module.CLIENT.post("/api/artifact/list", {"limit": 20}), "artifact")
    if artifact_id.startswith("E"):
        if section or binary:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": "evidence supports text slices only"}
        from .evidence_paging import matches_verified_evidence_page

        page_request = {"slices": slices} if slices is not None else {"offset": offset, "max_chars": max_chars}
        result = services_module.CLIENT.post("/api/evidence/get", {
            "evidence_id": artifact_id, "verify": True, **page_request,
        })
        if not isinstance(result, dict) or result.get("success") is not True:
            return services_module._compact(result, "artifact")
        if (not matches_verified_evidence_page(result, artifact_id, page_request)
                or services_module.validate_operation_output("local_ai_artifact", action, result) is not None):
            return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
                    "error": "Evidence server did not return the requested bounded page. Update or repair Hub runtime.",
                    "evidence_id": artifact_id}
        return services_module._compact(bounded_scalar_receipt(result), "artifact")
    if slices is not None:
        return services_module._compact(services_module.CLIENT.post("/api/artifact/get", {
            "artifact_id": artifact_id,
            "slices": slices,
            "binary": False,
        }), "artifact")
    request_payload = {
        "artifact_id": artifact_id,
        "offset": offset,
        "max_chars": max_chars,
        "section": section,
        "binary": binary,
    }
    if binary:
        request_payload["metadata_only"] = True
    result = services_module.CLIENT.post("/api/artifact/get", request_payload)
    if binary and isinstance(result, dict) and result.get("success") is True:
        from .mcp_response_budget import binary_artifact_metadata_receipt, invalid_binary_artifact_metadata

        receipt = binary_artifact_metadata_receipt(result, artifact_id)
        if receipt is None:
            return invalid_binary_artifact_metadata()
        # Do not project or account unrecognized backend fields. Only the
        # returned stored metadata and our constant retrieval pointer are public.
        return services_module.account_projection(
            {key: item for key, item in receipt.items() if key != "binary_payload"}, receipt)
    elif isinstance(result, dict) and result.get("success") is True and max_chars != requested_max_chars:
        total = result.get("total_chars")
        text = result.get("text")
        if (result.get("artifact_id") != artifact_id or type(result.get("offset")) is not int
                or result["offset"] != offset or type(total) is not int or total < 0
                or not isinstance(text, str) or len(text) != max(0, min(max_chars, total - offset))
                or "next_offset" not in result
                or (result["next_offset"] is not None and type(result["next_offset"]) is not int)
                or result["next_offset"] != (offset + len(text) if offset + len(text) < total else None)
                or result.get("section", "") != section):
            return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
                    "error": "Artifact server did not return the requested bounded page. Update or repair Hub runtime.",
                    "artifact_id": artifact_id}
        result = bounded_scalar_receipt(result)
    return services_module._compact(result, "artifact")
