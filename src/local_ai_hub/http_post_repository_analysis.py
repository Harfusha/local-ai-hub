"""Candidate extracted POST handlers for repository-analysis routes.

Behavior is copied from Handler.do_POST. Keep request gates, parsing, recovery,
tracing, and exception translation in do_POST; this helper owns route bodies.
"""
from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Iterable

from .git_history_search import _git_history_timestamp


def _service_http_status(result: Any) -> int:
    status = result.get("status_code") if isinstance(result, dict) else None
    return status if isinstance(status, int) and not isinstance(status, bool) and 400 <= status <= 599 else 200


def split_change_paths_from_payload(payload: Any) -> list[str] | None:
    if not isinstance(payload, dict):
        raise ValueError("split_changes request must be an object")
    retired_fields = sorted({"paths", "changed_files"}.intersection(payload))
    if retired_fields:
        raise ValueError(f"Unsupported split_changes field(s): {', '.join(retired_fields)}; use changed_paths")
    changed_paths = payload.get("changed_paths")
    if changed_paths is not None and (
        not isinstance(changed_paths, list)
        or any(not isinstance(path, str) or not path.strip() for path in changed_paths)
    ):
        raise ValueError("changed_paths must be a list of non-empty strings")
    return changed_paths


def handle_post_plan(handler: Any, payload: dict[str, Any], path: str, app: Any) -> bool:
    """Dispatch canonical repository planner requests without scalar coercion."""
    if not path.startswith("/api/coord/plan_"):
        return False
    from .operation_contracts import operation_contract, validate_operation_arguments
    from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanError, RepoPlanNotFoundError, RepoPlanValidationError

    action = path.removeprefix("/api/coord/")
    # Repository path hints are transport metadata, not planner arguments.
    payload = {key: value for key, value in payload.items() if key != "changed_paths"}
    actions = operation_contract("local_ai_coord")["actions"]
    if action not in actions:
        handler._send(404, {"success": False, "error": "unknown plan operation",
                            "terminal": True, "retryable": False})
        return True
    error = validate_operation_arguments("local_ai_coord", action, payload)
    if error:
        handler._send(400, {"success": False, "error": error, "terminal": True, "retryable": False})
        return True
    arguments = {name: value for name, value in payload.items() if name in actions[action]["allowed"]}
    try:
        result = getattr(app.services, action)(**arguments)
    except TimeoutError as exc:
        if str(exc) != "file update lock timed out":
            raise
        handler._send(503, {
            "success": False,
            "error": "file update lock timed out",
            "terminal": True,
            "retryable": True,
            "outcome_unknown": False,
            "mutation_applied": False,
        })
    except RepoPlanConflictError as exc:
        handler._send(409, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
    except RepoPlanNotFoundError as exc:
        handler._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
    except RepoPlanError as exc:
        message = str(exc)
        if "capacity reached; explicit archival required" in message:
            handler._send(507, {
                "success": False,
                "status_code": 507,
                "error": message,
                "terminal": True,
                "retryable": False,
                "operation_not_started": True,
                "mutation_applied": False,
            })
        elif isinstance(exc, RepoPlanValidationError):
            handler._send(400, {"success": False, "error": message, "terminal": True, "retryable": False})
        else:
            raise
    except (ValueError, RepoPlanValidationError) as exc:
        handler._send(getattr(exc, "status_code", 400), {
            "success": False, "error": str(exc), "terminal": True, "retryable": False})
    else:
        handler._send(200, result)
    return True


_ROUTE_PRIORITY = (
    "post_git_status_1",
    "post_repo_state_1",
    "post_git_diff_1",
    "post_git_history_search_1",
    "post_hotspots_1",
    "post_test_matrix_1",
    "post_repo_profile_1",
    "post_repo_map_1",
    "post_repo_code_index_1",
    "post_repo_investigate_1",
    "post_repo_diagnose_1",
    "post_repo_briefing_1",
    "post_repo_deterministic_1",
    "post_repo_impact_1",
    "post_repo_split_changes_1",
)


def handle_post_repository_analysis(
    handler: Any,
    payload: dict[str, Any],
    route_ids: Iterable[str],
    app: Any,
    *,
    invoke_cancellable_request: Any = None,
    active_delegates: Any = None,
) -> bool:
    """Handle one extracted route; return False when route family does not match.

    ``route_ids`` comes from ``select_http_routes``. Branch priority follows the
    existing route order. Conversion and service exceptions intentionally
    escape so do_POST retains its central error and telemetry behavior.
    """
    matched = set(route_ids)
    route_id = next((candidate for candidate in _ROUTE_PRIORITY if candidate in matched), None)
    if route_id is None:
        return False

    if route_id == "post_repo_split_changes_1":
        try:
            paths = split_change_paths_from_payload(payload)
        except ValueError as exc:
            handler._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
            return True
        root = str(payload.get("root", "."))

        def observe_changes(_payload: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            cancel_options = {"cancel_event": cancel_event} if cancel_event is not None else {}
            return app.services.split_changes(
                root, paths, mode=payload.get("mode", "summary"),
                limit=payload.get("limit", 8), offset=payload.get("offset", 0),
                base=payload.get("base"), head=payload.get("head", "HEAD"),
                task_id=payload.get("task_id", ""), expected_revision=payload.get("expected_revision"),
                current_observed_change_set_id=payload.get("current_observed_change_set_id"),
                continuation_revision=payload.get("continuation_revision"),
                continuation_token=payload.get("continuation_token"), **cancel_options,
            )

        cancel_on_disconnect = getattr(handler, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1"
        connection = getattr(handler, "connection", None) if cancel_on_disconnect else None
        if cancel_on_disconnect and (
            connection is None or invoke_cancellable_request is None or active_delegates is None
        ):
            handler._send(503, {
                "success": False,
                "error": "disconnect cancellation is unavailable",
                "error_code": "disconnect_cancellation_unavailable",
                "terminal": True,
                "retryable": False,
            })
            return True
        if cancel_on_disconnect:
            result = invoke_cancellable_request(active_delegates, observe_changes, payload, connection=connection)
        else:
            result = observe_changes(payload)
        if (isinstance(result, dict) and result.get("success") is False
                and result.get("restart_required") is True and result.get("stale_reason")
                and "status_code" not in result):
            result = {**result, "status_code": 409}
        handler._send(_service_http_status(result), result)
        return True

    root = str(payload.get("root", "."))
    if route_id == "post_git_status_1":
        if app.deterministic is not None:
            result = app.deterministic.git_status(root)
            handler._send(_service_http_status(result), result)
        else:
            handler._send(200, {"success": False, "error": "deterministic engine disabled"})
        return True

    if route_id == "post_repo_state_1":
        tracker = getattr(app, "repo_state", None) or (
            getattr(app.services, "repo_state", None) if getattr(app, "services", None) else None
        )
        if tracker is not None:
            try:
                handler._send(200, tracker.fingerprint(root))
            except Exception:
                handler._send(200, {
                    "success": False,
                    "error": "repo state unavailable",
                    "error_code": "repo_state_unavailable",
                })
        else:
            handler._send(200, {"success": False, "error": "repo_state tracker unavailable"})
        return True

    if route_id == "post_git_diff_1":
        path = payload.get("path")
        staged = payload.get("staged", False)
        if not isinstance(staged, bool):
            handler._send(400, {
                "success": False,
                "error": "staged must be a boolean",
                "terminal": True,
                "retryable": False,
            })
            return True
        max_lines = payload.get("max_lines", 1000)
        if isinstance(max_lines, bool):
            handler._send(400, {
                "success": False,
                "error": "max_lines must be an integer from 1 to 10000",
                "terminal": True,
                "retryable": False,
            })
            return True
        if isinstance(max_lines, str):
            try:
                max_lines = int(max_lines)
            except ValueError as exc:
                if "invalid-integer" in str(exc):
                    handler._send(400, {
                        "success": False,
                        "error": str(exc),
                        "status_code": 400,
                        "terminal": True,
                        "retryable": False,
                    })
                    return True
                handler._send(400, {
                    "success": False,
                    "error": "max_lines must be an integer from 1 to 10000",
                    "terminal": True,
                    "retryable": False,
                })
                return True
        if not isinstance(max_lines, int) or not 1 <= max_lines <= 10000:
            handler._send(400, {
                "success": False,
                "error": "max_lines must be an integer from 1 to 10000",
                "terminal": True,
                "retryable": False,
            })
            return True
        if app.deterministic is not None:
            revisions = {key: payload[key] for key in ("rev1", "rev2") if key in payload}
            base = payload.get("base")
            head = payload.get("head")
            if revisions and (base not in (None, "", "HEAD", revisions.get("rev1")) or head not in (None, "", revisions.get("rev2"))):
                handler._send(400, {"success": False, "error": "conflicting git diff revisions"})
                return True
            if not revisions and ((base and base != "HEAD") or head):
                revisions = {"rev1": base or "HEAD", "rev2": head or "HEAD"}
            result = app.services.git_diff(root, path=path, staged=staged, max_lines=max_lines, **revisions)
            handler._send(_service_http_status(result), result)

        else:
            handler._send(200, {"success": False, "error": "deterministic engine disabled"})
        return True

    if route_id == "post_git_history_search_1":
        query = payload.get("query", "")
        max_commits = payload.get("max_commits", 20)
        filters = {name: payload.get(name) for name in ("author", "since", "until", "path")}
        if (
            not isinstance(query, str)
            or (query != "" and not query.strip())
            or len(query) > 512
            or any(ord(char) < 32 or ord(char) == 127 for char in query)
        ):
            handler._send(400, {"success": False, "error": "query must be a bounded literal string", "terminal": True, "retryable": False})
            return True
        if isinstance(max_commits, bool) or not isinstance(max_commits, int) or not 1 <= max_commits <= 100:
            handler._send(400, {"success": False, "error": "max_commits must be an integer from 1 to 100", "terminal": True, "retryable": False})
            return True
        for name, value in filters.items():
            maximum = 256 if name == "author" else 64 if name in {"since", "until"} else 4096
            if value is not None and (
                not isinstance(value, str)
                or len(value) > maximum
                or any(ord(char) < 32 or ord(char) == 127 for char in value)
            ):
                handler._send(400, {"success": False, "error": f"{name} must be a bounded string", "terminal": True, "retryable": False})
                return True
        try:
            since_epoch, _since = _git_history_timestamp(filters["since"], "since", upper_bound=False)
            until_epoch, _until = _git_history_timestamp(filters["until"], "until", upper_bound=True)
        except (TypeError, ValueError, OverflowError):
            handler._send(400, {"success": False, "error": "since and until must be ISO dates or RFC3339 timestamps", "terminal": True, "retryable": False})
            return True
        if since_epoch is not None and until_epoch is not None and since_epoch > until_epoch:
            handler._send(400, {"success": False, "error": "since must be earlier than or equal to until", "terminal": True, "retryable": False})
            return True
        raw_path = filters["path"]
        if raw_path:
            normalized_path = raw_path.replace("\\", "/")
            path_parts = PurePosixPath(normalized_path).parts
            if (
                normalized_path.startswith("/")
                or PureWindowsPath(raw_path).drive
                or PureWindowsPath(raw_path).is_absolute()
                or any(part in {"..", ""} for part in path_parts)
                or any(ord(char) < 32 or ord(char) == 127 for char in normalized_path)
            ):
                handler._send(400, {"success": False, "error": "path must be a repository-relative literal path", "terminal": True, "retryable": False})
                return True
        if app.deterministic is not None:
            result = app.services.git_history_search(
                root,
                query,
                max_commits=max_commits,
                author=filters["author"],
                since=filters["since"],
                until=filters["until"],
                path=filters["path"],
            )
            handler._send(_service_http_status(result), result)
        else:
            handler._send(200, {"success": False, "error": "deterministic engine disabled"})
        return True

    if route_id == "post_hotspots_1":
        days = payload.get("days", 30)
        limit = payload.get("limit", 20)
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
            handler._send(400, {"success": False, "error": "days must be an integer from 1 to 3650", "terminal": True, "retryable": False})
            return True
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            handler._send(400, {"success": False, "error": "limit must be an integer from 1 to 50", "terminal": True, "retryable": False})
            return True
        if app.deterministic is not None:
            result = app.services.find_hotspots(root, days=days, limit=limit)
            status = 200
            if isinstance(result, dict) and result.get("success") is False:
                result = dict(result)
                result_status = result.get("status_code")
                if isinstance(result_status, int) and not isinstance(result_status, bool) and 400 <= result_status <= 599:
                    status = result_status
                elif "analysis_deadline" in result.get("incomplete_reasons", []):
                    status = 504
                else:
                    status = 500
                result.setdefault("status_code", status)
                result.setdefault("retryable", status == 504)
                result.setdefault("terminal", status != 504)
            handler._send(status, result)
        else:
            handler._send(200, {"success": False, "error": "deterministic engine disabled"})
        return True

    if route_id == "post_test_matrix_1":
        if app.deterministic is not None:
            changed_paths = payload.get("changed_paths")
            if changed_paths is not None and (
                not isinstance(changed_paths, list)
                or len(changed_paths) > 40
                or any(not isinstance(item, str) or not item.strip() or "\x00" in item for item in changed_paths)
            ):
                handler._send(400, {
                    "success": False,
                    "error": "changed_paths must contain at most 40 non-empty paths",
                    "terminal": True,
                    "retryable": False,
                })
                return True
            if changed_paths is None:
                result = app.services.test_matrix(root)
            else:
                result = app.services.test_matrix(root, changed_paths=changed_paths)
            handler._send(200, result)
        else:
            handler._send(200, {"success": False, "error": "deterministic engine disabled"})
        return True

    if route_id == "post_repo_profile_1":
        handler._send(200, app.services.repo_profile(str(payload.get("root", "."))))
        return True

    if route_id == "post_repo_map_1":
        handler._send(200, app.services.repo_map(
            str(payload.get("root", ".")), int(payload.get("max_symbols", 120)),
        ))
        return True

    if route_id == "post_repo_code_index_1":
        result = app.services.code_query(
            payload.get("root", "."), payload.get("query", ""),
            payload.get("limit", 24), payload.get("include_code", False),
            payload.get("offset", 0),
        )
        status = int(result.pop("status_code", 200))
        handler._send(status, result)
        return True

    if route_id == "post_repo_investigate_1":
        handler._send(200, app.services.repo_investigate(
            str(payload.get("root", ".")), str(payload.get("query", "")),
            str(payload.get("path", "")), bool(payload.get("include_code", True)),
            int(payload.get("limit", 10)),
        ))
        return True

    if route_id == "post_repo_diagnose_1":
        handler._send(200, app.services.repo_diagnose(
            str(payload.get("root", ".")), str(payload.get("text", payload.get("query", ""))),
        ))
        return True

    if route_id == "post_repo_briefing_1":
        handler._send(200, app.services.repo_briefing(str(payload.get("root", "."))))
        return True

    if route_id == "post_repo_deterministic_1":
        handler._send(200, app.services.deterministic_query(
            str(payload.get("root", ".")), str(payload.get("query", "")),
            int(payload.get("limit", 24)),
        ))
        return True

    if route_id == "post_repo_impact_1":
        handler._send(200, app.services.repo_impact(
            str(payload.get("root", ".")), str(payload.get("base", "HEAD")),
            bool(payload.get("staged", False)),
            int(payload.get("max_symbols", app.config.get("workflow", {}).get("impact_max_symbols", 48))),
            int(payload.get("max_dependents", app.config.get("workflow", {}).get("impact_max_dependents", 30))),
        ))
        return True

    return False
