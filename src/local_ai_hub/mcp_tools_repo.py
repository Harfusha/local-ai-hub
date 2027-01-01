from __future__ import annotations

from typing import Any, Literal, TypeAlias

from local_ai_hub.delivery import default_http_delivery
from local_ai_hub.operation_contracts import REPO_PHASES, batch_replace_request_error, execution_budget_argument_error, operation_actions, patch_code_argument_error, review_diff_mode_argument_error


from .preprocess_project_page import validate_preprocess_projects_page as _preprocess_projects_page

RepoAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_repo", None))
RepoPhase: TypeAlias = Literal.__getitem__(REPO_PHASES)


def _bounded_affected_tests_response(result: Any) -> Any:
    if not isinstance(result, dict):
        return result
    projected = dict(result)
    for key in ("test_files", "excluded_incompatible_tests"):
        values = projected.get(key)
        if isinstance(values, list) and len(values) > 8:
            projected[key] = values[:8]
            projected[f"{key}_omitted_count"] = len(values) - 8
            projected["response_truncated"] = True
            projected["selection_complete"] = False
            projected.pop("suggested_command", None)
    return projected


GIT_STATUS_SCOPE_PROTECTED_KEYS = (
    "clean", "is_git", "status_complete", "truncated", "modified_count",
    "staged_count", "untracked_count", "conflict_count", "rename_count",
    "deleted_count", "unmerged_count", "changed_paths_count", "files_count",
)


def _scope_git_status(raw_status: dict[str, Any], path: str) -> dict[str, Any]:
    """Project one already-read Git status, including conflicts and rename endpoints."""
    from pathlib import PurePosixPath, PureWindowsPath

    # Git emits repository-relative names, including paths that no longer
    # exist. Compare components without resolving files or following links.
    root = raw_status.get("root")
    windows = isinstance(root, str) and PureWindowsPath(root).is_absolute()
    path_type = PureWindowsPath if windows else PurePosixPath
    try:
        if not isinstance(path, str) or "\0" in path:
            raise ValueError
        normalized = path.replace("\\", "/")
        scope = path_type(normalized)
        if ".." in scope.parts or (not windows and PureWindowsPath(normalized).drive):
            raise ValueError
        if scope.anchor:
            if not isinstance(root, str) or not scope.is_absolute():
                raise ValueError
            scope = scope.relative_to(path_type(root))
    except ValueError:
        return {"success": False, "error_code": "git_status_path_invalid",
                "error": "Use a repository-relative path or an absolute path inside the repository",
                "terminal": True, "retryable": False, "status_complete": False}

    def matches(item: str) -> bool:
        item_path = path_type(item.replace("\\", "/"))
        return item_path.is_relative_to(scope) or scope.is_relative_to(item_path)

    result = dict(raw_status)
    source_complete = (raw_status.get("success") is True
                       and raw_status.get("truncated") is not True
                       and raw_status.get("status_complete") is not False)
    scope_complete = source_complete
    path_fields = ("changed_paths", "modified", "untracked", "staged", "deleted",
                   "unmerged", "files", "conflicts")
    for key in path_fields:
        count_key = "conflict_count" if key == "conflicts" else f"{key}_count"
        if key in raw_status:
            original = raw_status[key]
            if not isinstance(original, list):
                result.pop(key, None)
                result.pop(count_key, None)
                scope_complete = False
                continue
            valid = [item for item in original
                     if isinstance(item, str) and item and "\0" not in item]
            if len(valid) != len(original):
                scope_complete = False
            result[key] = [item for item in valid if matches(item)]
            if count_key in raw_status:
                count = raw_status[count_key]
                if (source_complete and len(valid) == len(original)
                        and type(count) is int and count == len(original)):
                    result[count_key] = len(result[key])
                else:
                    result.pop(count_key, None)
                    scope_complete = False
        elif count_key in raw_status:
            count = raw_status[count_key]
            if type(count) is not int or count != 0:
                result.pop(count_key, None)
                scope_complete = False

    # Porcelain records a rename's old path only in this two-endpoint
    # list. A copy does not itself modify its source path.
    if "renames" in raw_status:
        original = raw_status["renames"]
        if not isinstance(original, list):
            result.pop("renames", None)
            result.pop("rename_count", None)
            scope_complete = False
        else:
            renames = []
            valid_count = 0
            for row in original:
                if (not isinstance(row, dict) or row.get("kind") not in ("rename", "copy")
                        or any(not isinstance(row.get(key), str) or not row[key] or "\0" in row[key]
                               for key in ("from", "to"))):
                    scope_complete = False
                    continue
                valid_count += 1
                if matches(row["to"]) or (row["kind"] == "rename" and matches(row["from"])):
                    renames.append({key: row[key] for key in ("from", "to", "kind")})
            result["renames"] = renames
            count = raw_status.get("rename_count", len(original))
            if source_complete and valid_count == len(original) and type(count) is int and count == len(original):
                result["rename_count"] = len(renames)
            else:
                result.pop("rename_count", None)
                scope_complete = False
    elif "rename_count" in raw_status:
        count = raw_status["rename_count"]
        if type(count) is not int or count != 0:
            result.pop("rename_count", None)
            scope_complete = False

    # The canonical complete Git response always includes these inventories;
    # if one disappears, an empty scoped prefix cannot establish a clean tree.
    if raw_status.get("is_git") is True and raw_status.get("status_complete") is True:
        if not all(key in raw_status for key in ("modified", "staged", "untracked", "conflicts", "renames")):
            scope_complete = False
    any_changes = any(result.get(key) for key in (*path_fields, "renames"))
    if raw_status.get("is_git") is False:
        # A confirmed non-repository is not a clean Git worktree.
        result.pop("clean", None)
        if any_changes:
            scope_complete = False
    elif any_changes or scope_complete:
        result["clean"] = not any_changes
    else:
        result.pop("clean", None)
    if not scope_complete:
        result["truncated"] = True
        if "status_complete" in result:
            result["status_complete"] = False
    return result

def _local_ai_repo_impl(
    action: RepoAction,
    root: str = ".",
    query: str | None = None,
    diff: str | None = None,
    task: str | None = None,
    workspace: str | None = None,
    path: str | None = None,
    base: str = "HEAD",
    staged: bool = False,
    dry_run: bool = False,
    max_tokens: int | None = None,
    evidence: list[dict[str, Any]] | None = None,
    mode: str | None = None,
    relation: str | None = None,
    language: str = "auto",
    profile: str = "",
    task_id: str | None = None,
    include_code: bool = False,
    include_tests: bool = False,
    edits: list[dict[str, Any]] | None = None,
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
    include_diagnostics: bool = False,
    clone_id: str = "",
    worktree_id: str = "",
    branch: str = "",
    repository_id: str = "",
    session_id: str = "",
    repository_revision: str = "",
    changed_paths: list[str] | None = None,
    phase: RepoPhase = "",
    focus: list[str] | None = None,
    preload_profile: str = "",
    guarded: bool = False,
    since_hash: str = "",
    approval: str | bool = "",
    override_reason: str = "",
    token_budget: int = 0,
    is_worktree: bool = False,
    parent_root: str = "",
    steps: list[dict[str, Any]] | None = None,
    path_hints: list[dict[str, str]] | None = None,
    directory_hints: list[str] | None = None,
    exclude_paths: list[str] | None = None,
    force_include_paths: list[str] | None = None,
    owner: str | None = None,
    lease_id: str | None = None,
    *,
    project_roots: list[str] | None = None,
    limit: int | None = None,
    summarize_results: bool = False,
    offset: int = 0,
    match_offset: int = 0,
    file_offset: int | None = None,
    expected_revision: str | None = None,
    current_observed_change_set_id: str | None = None,
    continuation_revision: str | None = None,
    continuation_token: str | None = None,
    search_mode: str | None = None,
    old_symbol: str | None = None,
    new_symbol: str | None = None,
    old_code: str | None = None,
    new_code: str | None = None,
    rev1: str | None = None,
    rev2: str | None = None,
    max_commits: int | None = None,
    author: str | None = None,
    since: str | None = None,
    until: str | None = None,
    days: int | None = None,
    depth: int | None = None,
    pattern: str | None = None,
    head: str | None = None,
    start_line: int = 1,
    end_line: int = 0,
    line_start: int = 1,
    line_end: int = 0,
    max_chars: int | None = None,
    source_offset: int = 0,
    expected_file_sha256: str = "",
    execution_budget: dict[str, int | float] | None = None,
    evidence_gaps: list[dict[str, Any]] | None = None,
    publish_task_products: bool | None = None,
    max_results: int | None = None,
    template_only: bool = False,
    search_snapshot: bool = False,
) -> dict[str, Any]:
    """Primary bounded repository worker for the main agent.

    Reuse fresh repository evidence; use bounded indexed/source lookup for
    exact facts and adaptive context when non-trivial work lacks sufficient
    fresh evidence. Use deterministic, code-index/search, semantic, context and
    solve for repository evidence and implementation support. When evidence
    leaves a semantic requirement, use local_ai_task within the remaining
    allowance; evaluation evidence informs output quality but does not gate
    advisory dispatch. Use local_ai_artifact for exact
    slices; use the host's native command tool for repeatable validation. Use review_diff and
    security_audit for targeted local checks. Never use this
    evidence path as independent proof of semantic correctness. Codex manages
    native Codex subagents separately. Reuse fresh evidence. Preprocess only
    when the stable absolute root is unindexed or its evidence is stale; never
    poll or force-refresh preprocessing. Respect
    in_progress, retryable and degraded states. Use when a non-trivial
    repository task needs indexed evidence or bounded Hub support; skip when
    the task is not repository-scoped and no independent Hub scope exists.
    Context focus and changed paths require an explicit guard trigger. Use
    task_id, phase, or session_id. Explicit guarded=true requires task_id."""
    from . import mcp_server as services_module
    if publish_task_products is not None and action != "solve":
        return services_module.contract_error("publish_task_products is only valid for action='solve'")
    if evidence_gaps is not None and action != "solve":
        return services_module.contract_error("evidence_gaps is only valid for action='solve'")
    if execution_budget is not None:
        budget_error = execution_budget_argument_error("local_ai_repo", action, execution_budget)
        if budget_error:
            return services_module.contract_error(budget_error)
        if action == "search" and summarize_results:
            return services_module.contract_error(
                "execution_budget cannot cover client-side search plus summary; request each server operation separately"
            )

    def _post(path: str, payload: dict[str, Any], **kwargs: Any) -> Any:
        if execution_budget is not None:
            payload = {**payload, "execution_budget": dict(execution_budget)}
        return services_module.CLIENT.post(path, payload, **kwargs)

    secret_scan_query_supplied = query is not None
    secret_scan_task_supplied = task is not None
    secret_scan_path_supplied = path is not None
    if not services_module.FEATURES.repo:
        return {**services_module.contract_error("local_ai_repo is disabled in configuration", status_code=403), "unsupported": True}
    if action not in services_module.operation_actions("local_ai_repo", services_module.FEATURES):
        return {**services_module.contract_error("repository action is disabled in configuration", status_code=403),
                "unsupported": True, "error_code": "capability_feature_disabled"}
    if template_only and action != "generate_tests":
        return services_module.contract_error("template_only is only valid for action='generate_tests'")
    if action == "review_diff":
        review_mode = "adaptive" if mode is None else mode
        error = review_diff_mode_argument_error(review_mode, task)
        if error:
            return services_module.contract_error(error)
        if review_mode != "ast" and not services_module.FEATURES.complex_text_enabled:
            return {**services_module.contract_error("Model-backed review_diff is disabled for this profile; use mode='ast' or native review", status_code=403),
                    "unsupported": True, "error_code": "capability_feature_disabled", "operation_not_started": True}
    if action == "generate_tests" and not template_only and not services_module.FEATURES.operation_enabled("local_ai_repo", action):
        return {**services_module.contract_error("Model-backed test generation is disabled; use template_only=true or native tests", status_code=403),
                "unsupported": True, "error_code": "capability_feature_disabled", "operation_not_started": True}
    from .agent_consistency import normalize_context_phase
    try:
        phase = normalize_context_phase(phase)
    except ValueError as exc:
        return services_module.contract_error(str(exc))
    scoped_error = services_module.validate_operation_arguments(
        "local_ai_repo", action,
        services_module._repo_validation_arguments(action, locals()),
    )
    if scoped_error is not None:
        return services_module.contract_error(scoped_error, status_code=400)
    retired_input_fields = {
        "hotspots": ("diff", "max_tokens"),
        **{name: ("task", "diff", "workspace") for name in (
            "investigate", "search", "semantic", "intelligence", "route", "refactor_impact",
            "generate_tests", "generate_mocks", "explain_query", "dependency_slice", "structural_search",
        )},
        "diagnose": ("diff", "task", "workspace", "path"),
        **{name: ("query", "task", "workspace", "diff") for name in (
            "migration_drift", "package_audit", "git_diff", "type_stubs",
        )},
        "split_changes": ("query", "task", "workspace", "diff", "path"),
        "mutation_test": ("query", "task", "workspace"),
        "generate_tests_for_diff": ("query", "task", "changed_paths"),
        "patch": ("query", "task"),
        "find_files": ("query",),
        "pipeline": ("edits",),
        "dependency_slice": ("relation",),
        "cross_repo_contract": ("query", "workspace", "task", "diff"),
        "circular_dependencies": ("query", "task", "workspace", "diff", "path"),
        "skeletonize": ("diff", "task"),
        "context": ("task", "diff", "path"),
        # solve accepts an optional task_id only for real Agent OS provenance;
        # ordinary request-scoped Laya decisions do not require task identity.
        "solve": ("query", "diff", "path"),
        "delegate": ("query", "diff", "path", "task_id"),
        "code_index": ("task", "diff", "workspace", "path"),
        "deterministic": ("task", "diff", "workspace", "path"),
        "resolve_imports": ("task", "diff", "workspace", "path"),
        "validate_patch": ("task", "diff", "workspace", "path"),
        "cross_project_symbols": ("task", "diff", "workspace", "path"),
        "cross_project_impact": ("task", "diff", "workspace", "path"),
        "generate_dataset": ("task", "diff", "workspace", "path"),
        "api_spec": ("task", "diff", "workspace", "path"),
        "git_history_search": ("task", "diff", "workspace", "max_tokens"),
        "generate_types": ("diff",),
    }
    query_supplied = query is not None
    task_supplied = task is not None
    path_supplied = path is not None
    input_values = {
        "query": query, "diff": diff, "task": task, "workspace": workspace,
        "path": path, "task_id": task_id, "max_tokens": max_tokens, "relation": relation,
        "changed_paths": changed_paths,
        "edits": edits,
    }
    for field in retired_input_fields.get(action, ()):
        if input_values[field] is not None:
            if action == "generate_types" and field == "diff":
                return services_module.contract_error("generate_types is read-only; diff is not allowed and not an alias")
            return services_module.contract_error(f"{action} accepts its canonical input field; {field} is not an alias")
    query = "" if query is None else query
    diff = "" if diff is None else diff
    task = "" if task is None else task
    workspace = "" if workspace is None else workspace
    path = "" if path is None else path
    task_id = "" if task_id is None else task_id
    max_tokens = 0 if max_tokens is None else max_tokens
    max_response_tokens = 0 if max_response_tokens is None else max_response_tokens
    relation = "" if relation is None else relation
    if action == "git_log" and max_commits is None and limit is not None:
        max_commits = limit
    max_commits = 50 if max_commits is None else max_commits
    author = "" if author is None else author
    since = "" if since is None else since
    until = "" if until is None else until
    days = 30 if days is None else days
    explicit_limit = limit is not None
    default_limit = 4 if action in {"knowledge_query", "preprocess_status"} else 100 if action == "reachability_dead_code" else 50 if action in {"dead_code", "api_spec"} else 20 if action == "hotspots" else 24
    limit = default_limit if limit is None else limit
    for numeric_name, numeric_value in (
        ("max_tokens", max_tokens),
        ("max_response_tokens", max_response_tokens),
        ("token_budget", token_budget),
    ):
        if isinstance(numeric_value, bool) or not isinstance(numeric_value, int):
            return services_module.contract_error(f"{numeric_name} must be an integer")
        if numeric_value < 0 or numeric_value > 100000:
            return services_module.contract_error(f"{numeric_name} must be between 0 and 100000")
    if depth is not None and (isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= 5):
        return services_module.contract_error("depth must be an integer between 1 and 5")
    context_query = ""
    if action == "context":
        if not isinstance(query, str):
            return services_module.contract_error("context query must be a string")
        context_query = query.strip()
        if not context_query:
            return services_module.contract_error("context query cannot be empty")
    if action not in services_module.FEATURES.supported_repo_actions():
        return services_module._invalid_action(
            "local_ai_repo",
            action,
            tuple(services_module.FEATURES.supported_repo_actions()),
            "Keep work bounded in Local AI Hub; use Codex-owned orchestration for peer subagents.",
        )
    if mode is None:
        mode = "summary" if action == "split_changes" else "adaptive"
    if mode == "all_projects" and action != "preprocess_status":
        return services_module.contract_error("all_projects mode requires preprocess_status")
    if mode == "vector_coverage" and action != "preprocess_status":
        return services_module.contract_error("vector_coverage mode requires preprocess_status")
    required_input_fields = {
        **{name: ("query",) for name in (
            "diagnose", "semantic", "intelligence", "resolve_imports",
            "validate_patch", "generate_mocks", "cross_project_impact",
            "generate_dataset", "explain_query", "dependency_slice", "structural_search",
        )},
        "context": ("query",), "solve": ("task",), "delegate": ("task",),
        "cross_repo_contract": ("path",), "type_stubs": ("path",),
        "refactor_impact": ("path",), "generate_mocks": ("query", "path"),
    }
    for required_field in required_input_fields.get(action, ()):
        value = input_values[required_field]
        if not isinstance(value, str) or not value.strip():
            return services_module.contract_error(f"{action} requires non-empty {required_field}")
    if action == "skeletonize" and not (isinstance(query, str) and query.strip()) and not (isinstance(path, str) and path.strip()):
        return services_module.contract_error("skeletonize requires query code or a path")
    if action == "circular_dependencies" and not isinstance(language, str):
        return services_module.contract_error("language must be a string")
    if action == "mutation_test" and not path and not diff:
        return services_module.contract_error("mutation_test requires path or diff")
    if action in {
        "ast_outline", "affected_tests", "code_invariants", "profile_digest", "schema_inspect",
        "generate_types", "complexity", "declaration", "ast_refactor",
    }:
        operation_inputs: dict[str, services_module.Any] = {"root": root}
        path_actions = {
            "ast_outline", "affected_tests", "code_invariants", "profile_digest", "schema_inspect",
            "generate_types", "complexity", "declaration", "ast_refactor",
        }
        if action in path_actions:
            operation_inputs["path"] = path
        if action == "declaration":
            operation_inputs["query"] = query
        elif query:
            operation_inputs["query"] = query
        if task:
            operation_inputs["task"] = task
        if action == "ast_refactor":
            operation_inputs.update(old_symbol=old_symbol, new_symbol=new_symbol, staged=staged)
        if action == "affected_tests":
            if changed_paths is not None:
                operation_inputs["changed_paths"] = changed_paths
            if base != "HEAD":
                operation_inputs["base"] = base
        if action in {"profile_digest", "complexity"}:
            operation_inputs["max_tokens"] = max_tokens
        if action == "complexity":
            operation_inputs["include_tests"] = include_tests
        if action == "ast_refactor" and diff:
            operation_inputs["diff"] = diff
        validation_error = services_module.validate_operation_arguments(
            "local_ai_repo", action, operation_inputs, features=services_module.FEATURES,
        )
        if validation_error is not None:
            return services_module.contract_error(validation_error)
    if action == "preprocess_status" and mode == "all_projects":
        if root not in ("", "."):
            return services_module.contract_error("all_projects does not accept a project root")
        if execution_budget is not None:
            return services_module.contract_error("all_projects does not accept an execution budget")
        from urllib.parse import urlencode

        query = {"page": 1, "offset": offset, "limit": limit}
        if expected_revision is not None:
            query["revision"] = expected_revision
        return _preprocess_projects_page(services_module.CLIENT.get(
            "/api/preprocess/projects?" + urlencode(query), requires_heavy_work=False), offset, limit, expected_revision)
    if action in {"preprocess", "preprocess_refresh", "preprocess_business_logic_refresh", "preprocess_pause", "preprocess_resume", "preprocess_cancel", "preprocess_unregister"}:
        candidate = services_module.Path(root).expanduser()
        if not candidate.is_absolute():
            return {"success": False, "error": "Preprocessing requires an explicit absolute stable project root; do not use MCP process cwd"}
    elif action == "source":
        # This action reads locally rather than through an authorized HTTP
        # handler. Bind the original root under the same policy before any read.
        from .repository_scope import RepositoryScopeError
        from .source_slice import authorize_source_root, source_scope_error
        try:
            source_root = authorize_source_root(services_module.CFG, root)
        except RepositoryScopeError as exc:
            return source_scope_error(exc)
        root = str(source_root.path)
    elif action == "api_spec":
        # Never use the generic cwd fallback when a snapshot root cannot be
        # resolved. The HTTP server remains the root authorization authority.
        explicit_root = str(root or "").strip()
        if "\x00" in explicit_root or not services_module.is_rooted_path(explicit_root):
            return services_module.contract_error("API specification requires an explicit absolute repository root")
        try:
            candidate = services_module.Path(explicit_root)
            root = (services_module.canonical_root(candidate) if candidate.is_absolute()
                    else explicit_root.replace("\\", "/"))
        except (OSError, RuntimeError, TypeError, ValueError):
            return services_module.contract_error("API specification repository root cannot be resolved")
    elif action == "review_diff" and isinstance(diff, str) and diff.strip() and root in ("", "."):
        # A supplied diff does not require the MCP process working directory.
        pass
    elif action == "skeletonize":
        if path and not query:
            if not services_module.is_rooted_path(str(root or "").strip()):
                return services_module.contract_error("indexed skeleton requires an explicit absolute project root")
            root = services_module._client_root(str(root).strip())
    else:
        explicit_root = str(root or "").strip()
        if not services_module.is_rooted_path(explicit_root):
            return {
                "success": False,
                "error": "Repository actions require an explicit absolute project root; do not use MCP process cwd",
            }
        root = services_module._client_root(explicit_root)
    if action == "profile":
        return services_module._compact(_post("/api/repo/profile", {"root": root}, timeout=services_module._timeout("quick")), "profile")
    if action == "investigate":
        return services_module._compact(_post("/api/repo/investigate", {
            "root": root, "query": query, "path": path, "include_code": include_code, "limit": 10,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "diagnose":
        return services_module._compact(_post("/api/repo/diagnose", {
            "root": root, "text": query,
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "knowledge_query":
        if not explicit_limit:
            from .repo_knowledge import is_business_logic_overview_query

            if is_business_logic_overview_query(query):
                limit = 8
        if type(limit) is not int or not 1 <= limit <= 8:
            return services_module.contract_error("knowledge_query limit must be between 1 and 8")
        return services_module._compact(_post("/api/repo/knowledge/query", {
            "root": root, "query": query, "limit": limit,
        }, timeout=services_module._timeout("quick")), "architecture",
            extra_fields=["records", "complete", "issues", "graph_issues", "answer_status", "query_mode", "match_count", "direct_match_count", "truncated", "project_id", "business_logic_draft", "business_logic_status", "business_logic_source_page", "business_logic_search", "business_logic_record_page", "graph", "record_history", "grounded_answer"])
    if action == "briefing":
        return services_module._compact(_post("/api/repo/briefing", {
            "root": root,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "batch_replace":
        if not services_module.FEATURES.batch_replacement:
            return {
                "success": False,
                "unsupported": True,
                "feature": "batch_replacement",
                "error": "batch replacement is disabled (features.batch_replacement=false)",
            }
        error = batch_replace_request_error({
            "edits": edits, "dry_run": dry_run,
            **({"owner": owner} if owner is not None else {}),
            **({"lease_id": lease_id} if lease_id is not None else {}),
            **({"staged": staged} if staged else {}),
        })
        if error:
            return services_module.contract_error(error)
        return services_module._compact(_post("/api/code/batch_replace", {
            "root": root, "edits": edits, "dry_run": dry_run,
            **({"owner": owner, "lease_id": lease_id} if owner is not None and lease_id is not None else {}),
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "search":
        if search_mode is None:
            search_mode = services_module.default_agent_search_mode(query)
        elif type(search_mode) is not str or search_mode not in {"lexical", "rag", "hybrid"}:
            return {"success": False, "error": "search_mode must be lexical, rag, or hybrid",
                    "status_code": 400, "terminal": True, "retryable": False}
        unavailable_features: list[str] = []
        enrich = bool(include_code)
        if enrich and not services_module.FEATURES.enriched_search:
            enrich = False
            unavailable_features.append("enriched_search")
        extra = list(extra_fields or [])
        if search_snapshot or expected_revision is not None:
            extra.extend(["search_revision", "continuation_unavailable", "next_offset"])
        if enrich:
            extra.extend(["text", "raw"])
        search_path_hints = ([{
            "path": path,
            "purpose": "repository_search",
            "scope": "repo_search",
        }] if path else [])
        search_path_hints.extend((path_hints or [])[:64])
        normalized_hints, hint_error = services_module._normalize_repo_search_path_hints(root, search_path_hints)
        if hint_error is not None:
            return {
                "success": False, "error": hint_error, "status_code": 400,
                "terminal": True, "retryable": False,
            }
        search_payload: dict[str, services_module.Any] = {
            "root": root,
            "query": query,
            "top_k": 12,
            "enrich": enrich,
            "limit": limit if explicit_limit else 24,
            "offset": offset,
            "search_mode": search_mode,
            **({"search_snapshot": True} if search_snapshot else {}),
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
            **({"exact_count": True} if search_mode == "lexical" else {}),
        }
        search_result = _post("/api/search", search_payload, timeout=float(min(120, services_module._timeout("quick"))), path_hints=normalized_hints or None)
        if unavailable_features and isinstance(search_result, dict) and search_result.get("success") is True:
            search_result = {**search_result, "degraded": True, "fallback_used": True}
        projected = services_module._compact(search_result, "search", extra_fields=extra if extra else None)
        if not summarize_results or not isinstance(search_result, dict) or not search_result.get("success", False):
            return projected
        matches = search_result.get("results")
        matches = matches if isinstance(matches, list) else []
        summary_input, summary_sources = services_module._bounded_search_summary_input(
            query,
            root,
            matches,
            total_matches=search_result.get("total_matches"),
            has_more=search_result.get("has_more"),
            max_chars=8192,
        )
        assist_input, assist_sources = services_module._repository_search_assist_input(
            summary_input, summary_sources, max_chars=8192,
        )
        total_matches = search_result.get("total_matches")
        omitted_results = (
            max(0, total_matches - len(assist_sources)) if type(total_matches) is int
            else max(0, len(matches) - len(assist_sources))
        )
        excerpt_truncated = any(source.get("text_truncated") is True for source in assist_sources)
        summary_partial = bool(
            omitted_results or excerpt_truncated or search_result.get("has_more") is True
        )
        projected["ai_summary_coverage"] = {
            "partial": summary_partial,
            "search_results_returned": len(matches),
            "search_total_matches": total_matches if type(total_matches) is int else None,
            "has_more": search_result.get("has_more") if type(search_result.get("has_more")) is bool else None,
            "source_results_used": len(assist_sources),
            "source_results_omitted": omitted_results,
            "source_text_truncated": excerpt_truncated,
            "sources": [{
                key: source[key] for key in ("path", "start_line", "end_line", "evidence_id")
                if key in source
            } | {"text_chars": len(source["excerpt"]), "text_truncated": source["text_truncated"]}
                for source in assist_sources
            ],
        }
        projected["ai_summary_root_fingerprint"] = services_module.hashlib.sha256(
            services_module._client_root(root).encode("utf-8", errors="replace")
        ).hexdigest()
        if not assist_sources or not assist_input:
            projected["ai_summary"] = {"success": False, "error": "summary unavailable: no source excerpts"}
            projected["ai_summary_citation_validation"] = {"status": "not_checked", "reason": "no_source_excerpts"}
            projected["ai_summary_sources"] = []
            projected["ai_summary_advisory"] = True
            return projected
        try:
            summary_result = _post("/api/assist", {
                "task_kind": "summarize", "purpose": "repository_search.v1",
                "language": "*", "text": assist_input, "max_tokens": 180,
            }, timeout=services_module._timeout("model"))
            truncated = isinstance(summary_result, dict) and (
                summary_result.get("output_truncated") is True
                or summary_result.get("truncated") is True
                or summary_result.get("stop_reason") == "length"
                or summary_result.get("done_reason") == "length"
                or (isinstance(summary_result.get("response_budget"), dict)
                    and summary_result["response_budget"].get("truncated") is True)
            )
            if truncated:
                projected["ai_summary"] = {
                    "success": False, "output_truncated": True,
                    "error": "AI summary rejected because generation was truncated",
                }
                projected["ai_summary_citation_validation"] = {
                    "status": "not_checked", "reason": "summary_truncated",
                }
                projected["ai_summary_sources"] = projected["ai_summary_coverage"]["sources"]
                projected["ai_summary_advisory"] = True
                return projected
            assist_answer = summary_result.get("result") if isinstance(summary_result, dict) else None
            raw_spans = assist_answer.get("spans") if isinstance(assist_answer, dict) else None
            spans = list(dict.fromkeys(span for span in raw_spans if type(span) is str)) if isinstance(raw_spans, list) else []
            citations: list[str] = []
            unbound_span = False
            for span in spans:
                owners = [source for source in assist_sources if span in source["excerpt"]]
                if len(owners) != 1:
                    unbound_span = True
                    break
                source = owners[0]
                citation = f"[{source['path']}:{source['start_line']}-{source['end_line']}]"
                if citation not in citations:
                    citations.append(citation)
            summary_text = assist_answer.get("summary") if isinstance(assist_answer, dict) else None
            if (isinstance(summary_result, dict) and summary_result.get("success") is True
                    and summary_result.get("complete") is True and type(summary_text) is str
                    and summary_text.strip() and spans and citations and not unbound_span):
                normalized_summary = summary_text.strip()
                if "\n" not in normalized_summary and not normalized_summary.startswith("- "):
                    normalized_summary = "- " + normalized_summary
                cited_summary = normalized_summary + " " + " ".join(citations)
                citation_validation = services_module._validate_search_summary_citations(
                    cited_summary, summary_sources, total_matches=search_result.get("total_matches"),
                )
                projected["ai_summary_citation_validation"] = citation_validation
                if citation_validation.get("status") == "source_bound":
                    projected["ai_summary"] = {
                        "success": True, "text": cited_summary, "advisory_only": True,
                        "partial": summary_partial, "model": summary_result.get("model", ""),
                        "receipt_id": summary_result.get("receipt_id", ""),
                    }
                else:
                    projected["ai_summary"] = {
                        "success": False,
                        "error": "AI summary rejected because its source citations could not be verified",
                    }
            else:
                projected["ai_summary"] = {
                    "success": False,
                    "error": (summary_result.get("error") if isinstance(summary_result, dict)
                              else "AI summary unavailable"),
                }
                projected["ai_summary_citation_validation"] = {
                    "status": "rejected" if unbound_span else "not_checked",
                    "reason": "assist_span_not_bound_to_one_source" if unbound_span else "summary_unavailable",
                }
            projected["ai_summary_sources"] = projected["ai_summary_coverage"]["sources"]
            projected["ai_summary_advisory"] = True
        except Exception as exc:
            projected["ai_summary"] = {"success": False, "error": f"summary unavailable: {type(exc).__name__}"}
            projected["ai_summary_sources"] = summary_sources
            projected["ai_summary_citation_validation"] = {"status": "not_checked", "reason": "summary_unavailable"}
            projected["ai_summary_advisory"] = True
        return projected
    if action == "map":
        return services_module._compact(_post("/api/repo/map", {"root": root, "max_symbols": 100}, timeout=services_module._timeout("quick")), "architecture")
    if action == "code_index":
        raw = _post("/api/repo/code-index", {"root": root, "query": query, "limit": limit, "offset": offset, "include_code": include_code}, timeout=services_module._timeout("quick"))
        # Validate before the pagination projector can drop or coerce fields.
        output_error = services_module.validate_operation_output("local_ai_repo", action, raw)
        if output_error is not None:
            failure = {"success": False, "status_code": 502, "terminal": True, "retryable": False,
                       "error": f"MCP output contract failed: {output_error}"}
            if isinstance(raw, dict):
                request_id = raw.get("request_id")
                if (isinstance(request_id, str) and 0 < len(request_id) <= 160
                        and all(32 <= ord(char) < 127 for char in request_id)):
                    failure["request_id"] = request_id
            return failure
        return services_module._compact(raw, "code_index", identity={"root": root, "query": query})
    if action in {"semantic", "intelligence"}:
        backend = "serena" if action == "semantic" else "auto"
        operation = relation or ("find_symbol" if backend == "serena" else "search")
        return services_module._compact(_post("/api/code-intelligence/query", {
            "root": root, "query": query, "path": path, "backend": backend, "action": operation, "limit": 24,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "deterministic":
        return services_module._compact(_post("/api/repo/deterministic", {"root": root, "query": query, "limit": 30}, timeout=services_module._timeout("quick")), "context")
    if action == "context":
        if not isinstance(mode, str) or mode not in {"fast", "adaptive"}:
            return services_module._context_input_error("context mode must be adaptive or fast")
        path_controls = {
            "path_hints": path_hints,
            "directory_hints": directory_hints,
            "exclude_paths": exclude_paths,
            "force_include_paths": force_include_paths,
        }
        supplied_path_controls = any(value is not None for value in path_controls.values())
        for name, value in path_controls.items():
            if value is None:
                continue
            if not isinstance(value, list):
                return services_module._context_input_error(f"{name} must be a list")
            if len(value) > 64:
                return services_module._context_input_error(f"{name} exceeds maximum of 64 items")
        if path_hints is not None and any(
            not isinstance(item, dict)
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in item.items())
            for item in path_hints
        ):
            return services_module._context_input_error("path_hints items must be string maps")
        for name, values in (("directory_hints", directory_hints), ("exclude_paths", exclude_paths), ("force_include_paths", force_include_paths)):
            if values is not None and any(not isinstance(item, str) for item in values):
                return services_module._context_input_error(f"{name} items must be strings")
        validation = services_module._validate_context_pack_inputs(
            task_id=task_id, session_id=session_id, phase=phase, focus=focus, preload_profile=preload_profile,
            changed_paths=changed_paths, base=base, staged=staged, guarded=guarded,
            since_hash=since_hash, approval=approval, override_reason=override_reason,
            max_tokens=max_tokens, token_budget=token_budget,
            clone_id=clone_id, worktree_id=worktree_id, branch=branch,
            repository_id=repository_id, repository_revision=repository_revision,
            include_diagnostics=include_diagnostics,
        )
        if validation is not None:
            return validation
        guarded_requested = guarded or task_id.strip() or phase.strip() or session_id.strip()
        configured_tokens = services_module.CFG.get("token_saving", {}).get("default_repo_context_tokens", 8000)
        effective_tokens = token_budget or max_tokens or configured_tokens
        payload: dict[str, services_module.Any] = {
            "root": root, "query": context_query, "workspace": workspace or None,
            "max_tokens": effective_tokens,
            "mode": mode,
        }
        if guarded_requested:
            payload.update({
                "guarded": bool(guarded),
                "task_id": task_id,
                "phase": phase,
                "focus": list(focus or []),
                "preload_profile": preload_profile,
                "changed_paths": list(changed_paths or []),
                "base": base,
                "staged": bool(staged),
                "since_hash": since_hash,
                "approval": approval,
                "override_reason": override_reason,
                "token_budget": effective_tokens,
            })
            if session_id:
                payload["session_id"] = session_id
        for name, value in (
            ("clone_id", clone_id),
            ("worktree_id", worktree_id),
            ("branch", branch),
            ("repository_id", repository_id),
            ("repository_revision", repository_revision),
        ):
            if value:
                payload[name] = value
        if include_diagnostics:
            payload["include_diagnostics"] = True
        if supplied_path_controls:
            payload.update({name: value for name, value in path_controls.items() if value is not None})
        raw = _post("/api/context/pack", payload, timeout=services_module._timeout("context"))
        return services_module._context_pack_projection(raw, extra_fields=extra_fields)
    if action == "route":
        if not path:
            return {"success": False, "error": "path is required for repo route"}
        return services_module._compact(_post("/api/route", {"root": root, "path": path, "query": query}, timeout=services_module._timeout("model")), "route")
    if action == "delegate":
        return services_module._compact(_post("/api/delegate/repo", {
            "root": root, "task": task, "workspace": workspace or None,
            "complexity": "auto", "context_tokens": max_tokens or 0, "max_tokens": max_tokens or 4096, "profile": profile,
        }, timeout=services_module._timeout("model")), "delegate")
    if action == "solve":
        return services_module._compact(_post("/api/solve/repo", {
            "root": root, "task": task, "workspace": workspace or None, "mode": mode,
            "complexity": "auto", "context_tokens": max_tokens or 0, "base": base, "staged": staged,
            **({"task_id": task_id} if task_id else {}),
            **({"session_id": session_id} if session_id else {}),
            **({"evidence_gaps": evidence_gaps} if evidence_gaps is not None else {}),
            **({"publish_task_products": publish_task_products} if publish_task_products is not None else {}),
        }, timeout=services_module._timeout("long")), "solve")
    if action == "review_diff":
        payload = {
            "root": root, "base": base, "staged": staged,
            "instructions": task or "Report actionable defects, regressions, security/concurrency issues and missing tests only.",
            "complexity": "auto", "max_tokens": max_tokens or 4096, "mode": mode,
            # Respect the endpoint's telemetry-backed delivery policy so
            # long reviews return a durable job instead of timing out inline.
            "delivery": default_http_delivery("/api/review/diff", {"mode": mode, "instructions": task}),
        }
        if payload["delivery"] == "auto":
            payload["latency_budget_ms"] = 30000
        if diff:
            payload["diff"] = diff
            if root in ("", "."):
                # A supplied diff needs no workspace authorization or local reads.
                payload.pop("root")
        if path:
            payload["path"] = path
        return services_module._compact(
            _post("/api/review/diff", payload, timeout=services_module._timeout("long")),
            "review_diff", extra_fields=["review_source_sha256"],
        )
    if action == "impact":
        return services_module._compact(_post("/api/repo/impact", {"root": root, "base": base, "staged": staged}, timeout=services_module._timeout("context")), "impact")
    if action == "refactor_impact":
        return services_module._compact(_post("/api/refactor_impact", {"root": root, "file": path, "symbol": query}, timeout=services_module._timeout("quick")), "impact")
    if action == "resolve_imports":
        syms = [s.strip() for s in query.split(",") if s.strip()]
        return services_module._compact(_post("/api/resolve_imports", {"root": root, "symbols": syms, "language": language or "auto"}, timeout=services_module._timeout("quick")), "context",
                        extra_fields=[*(extra_fields or []), "resolved_imports", "unresolved_symbols", "rejected_candidates",
                                      "rejected_candidates_truncated", "validation", "complete"])
    if action == "generate_tests":
        return services_module._compact(_post("/api/generate_tests", {"root": root, "file": path, "symbol": query,
            "template_only": template_only}, timeout=services_module._timeout("quick" if template_only else "model")), "delegate")
    if action == "validate_patch":
        return services_module._compact(_post("/api/patch/validate", {"root": root, "patch": query}, timeout=services_module._timeout("quick")), "verify")
    if action == "audit_dependencies":
        return services_module._compact(_post("/api/audit_dependencies", {"root": root}, timeout=services_module._timeout("quick")), "context")
    if action == "ast_outline":
        return services_module._compact(_post("/api/code/ast_outline", {"root": root, "path": path}, timeout=services_module._timeout("quick")), "architecture")
    if action == "affected_tests":
        if changed_paths is not None and not isinstance(changed_paths, list):
            return services_module.contract_error("changed_paths must be an array of paths")
        if changed_paths is not None and any(not isinstance(p, str) or not p.strip() or "\x00" in p for p in changed_paths):
            return services_module.contract_error("changed_paths must contain nonempty paths")
        if not isinstance(base, str) or not base.strip() or "\x00" in base:
            return services_module.contract_error("base must be a nonempty revision")
        paths_arg = list(dict.fromkeys(([path] if path else []) + (changed_paths or [])))
        if not path and changed_paths is None:
            paths_arg = None
        result = _post("/api/repo/affected_tests", {"root": root, "paths": paths_arg, "base": base}, timeout=services_module._timeout("quick"))
        if response_profile not in {"standard", "dense", "debug"}:
            result = _bounded_affected_tests_response(result)
        return services_module._compact(result, "architecture", extra_fields=[
            "selection_complete", "requires_multiple_runners", "excluded_incompatible_tests", "response_truncated",
            "test_files_omitted_count", "excluded_incompatible_tests_omitted_count",
        ])
    if action == "topology":
        return services_module._compact(_post("/api/repo/topology", {"root": root}, timeout=services_module._timeout("quick")), "topology")
    if action == "ast_refactor":
        old_name = old_symbol
        new_name = new_symbol
        if any(not isinstance(name, str) or not name.strip() or "\x00" in name or len(name) > 512
               for name in (old_name, new_name)):
            return services_module.contract_error("ast_refactor requires non-empty old_symbol and new_symbol (at most 512 characters each)")
        return services_module._compact(_post("/api/code/ast_rename", {
            "root": root, "file": path, "old_symbol": old_name.strip(), "new_symbol": new_name.strip(), "apply": staged,
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "generate_mocks":
        return services_module._compact(_post("/api/code/generate_mocks", {
            "root": root, "file": path, "symbol": query,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "split_changes":
        view = mode
        page_limit = limit if explicit_limit else 8
        return services_module._compact(_post("/api/repo/split_changes", {
            "root": root, "changed_paths": changed_paths,
            "mode": view, "limit": page_limit, "offset": offset,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
            **({"current_observed_change_set_id": current_observed_change_set_id}
               if current_observed_change_set_id is not None else {}),
            **({"continuation_revision": continuation_revision} if continuation_revision is not None else {}),
            **({"continuation_token": continuation_token} if continuation_token is not None else {}),
            **({"task_id": task_id} if task_id else {}),
            **({"base": base, "head": head or "HEAD"} if base != "HEAD" or head else {}),
        }, timeout=services_module._timeout("model" if view == "semantic" else "quick")), "architecture",
            extra_fields=["clusters", "cluster_count", "total_files", "summary", "method",
                          "verification_status", "commit_ready", "limitations", "patch_coverage_complete",
                          "unavailable_patch_scopes", "unavailable_patch_scope_count", "unavailable_patch_scopes_omitted",
                          "summary_cache_hits", "persistent_summary_cache_hits", "observed_change_set_id",
                          "projection_mode", "projection_partial", "comparison", "offset", "limit", "has_more",
                          "next_offset", "model_advice_status", "task_context", "local_ledger", "git_snapshot_metadata",
                          "inventory_scope", "inventory_file_count", "git_visible_observation_complete", "dependency_plan",
                          "selected_paths", "already_staged", "unstaged_selection", "outside_staged_count",
                          "outside_staged_paths", "outside_staged_omitted", "blockers", "selection_matches_observation",
                          "staging_preview_available", "stage_argv_preview", "index_scope_matches_selection",
                          "candidate_dependency_count", "requires_explicit_approval", "requires_post_stage_reinspection",
                          "prospective_index_tree_oid", "prospective_tree_status",
                          "draft_summary", "summary_kind", "semantic_group_proposals", "semantic_group_scope",
                          "semantic_group_proposals_authoritative", "artifact_id", "artifact_kind", "artifact_status", "artifact_bytes", "baseline_stored", "previous_observed_change_set_id", "continuation_revision", "continuation_token", "continuation_state", "continuation_sequence", "restart_required", "changed_group_count", "updated_group_count", "review_verification_changed_group_count",
                          "unchanged_content_group_count", "removed_group_count", "removed_group_keys",
                          "removed_group_keys_omitted", "indexed_impact", "watcher_context", "broker_transition_context",
                          "content_changed_group_count", "dependency_context_only_changed_group_count",
                          "historical_session_observation"])
    if action == "synthesize_rules":
        return services_module._compact(_post("/api/repo/synthesize_rules", {
            "root": root, "limit": 10,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "test_matrix":
        if changed_paths is not None and not isinstance(changed_paths, list):
            return services_module.contract_error("changed_paths must be an array of paths")
        if changed_paths is not None and (
            len(changed_paths) > 40
            or any(not isinstance(item, str) or not item.strip() or "\x00" in item for item in changed_paths)
        ):
            return services_module.contract_error("changed_paths must contain at most 40 non-empty paths")
        payload = {"root": root}
        if changed_paths is not None:
            payload["changed_paths"] = changed_paths
        return services_module._compact(_post("/api/test_matrix", payload, timeout=services_module._timeout("quick")), "architecture")
    if action == "security_audit":
        if explicit_limit and (type(limit) is not int or not 1 <= limit <= services_module.MAX_PAGE_SIZE):
            return services_module.contract_error(f"limit must be an integer from 1 through {services_module.MAX_PAGE_SIZE}")
        audit_payload = {"root": root}
        if explicit_limit:
            audit_payload["limit"] = limit
        return services_module._compact(_post("/api/security_audit", audit_payload, timeout=services_module._timeout("quick")), "security")
    if action == "git_status":
        from .git_status_page import paging_error, status_page
        problem = paging_error(file_offset, expected_revision)
        if problem:
            return services_module.contract_error(problem, status_code=400)
        raw_status = services_module.CLIENT.get(f"/api/git/status?root={services_module.quote(root)}")
        if path and isinstance(raw_status, dict):
            raw_status = _scope_git_status(raw_status, path)
        if file_offset is not None and isinstance(raw_status, dict) and raw_status.get("success") is True:
            # Wire fitting must advance only over whole emitted entries.
            return status_page(raw_status, path, file_offset, expected_revision)
        return services_module._compact(raw_status, "status")
    if action == "repo_state":
        return services_module._compact(_post("/api/repo/state", {"root": root}, timeout=services_module._timeout("quick")), "status")
    if action == "verify":
        return services_module._compact(_post("/api/evidence/verify", {"root": root, "evidence": evidence or []}), "verify")
    if action == "pipeline":
        pipeline_steps = steps or []
        if not isinstance(pipeline_steps, list) or not pipeline_steps:
            return services_module.contract_error("pipeline action requires a non-empty 'steps' list of actions")

        step_schema = services_module._repo_pipeline_step_contract()
        step_actions = set(step_schema["properties"]["action"].get("enum", []))
        # Parent parameters are response controls only. Required action
        # inputs live in each step, with the explicit parent root default
        # resolved during the same validation used for dispatch.
        parent_params: dict[str, services_module.Any] = {
            "max_response_tokens": max_response_tokens,
            "response_profile": response_profile,
            "reuse_key": reuse_key,
            "extra_fields": extra_fields,
        }

        def _exec_step(index: int, raw_step: services_module.Any) -> dict[str, services_module.Any]:
            step, validation_error = services_module.validate_repo_pipeline_step(
                raw_step, index=index, step_schema=step_schema, features=services_module.FEATURES,
                default_root=root,
            )
            raw_action = raw_step.get("action", "") if isinstance(raw_step, services_module.Mapping) else ""
            step_action = raw_action[:128] if isinstance(raw_action, str) else ""
            step_id = raw_step.get("id", "") if isinstance(raw_step, services_module.Mapping) else ""
            step_id = step_id if isinstance(step_id, str) and step_id else f"step-{index}"
            if validation_error:
                return {
                    "index": index,
                    "id": step_id[:128],
                    "action": step_action,
                    "result": services_module.contract_error(validation_error),
                }
            assert step is not None
            step_action = step["action"]
            if step_action not in step_actions:
                return {
                    "index": index,
                    "id": step_id[:128],
                    "action": step_action,
                    "result": services_module.contract_error(f"unsupported repo pipeline action '{step_action}'"),
                }
            step_params = dict(parent_params)
            step_params.update({key: value for key, value in step.items() if key not in {"id", "action"}})
            try:
                result = services_module._local_ai_repo_impl(action=step_action, **step_params)
            except Exception as exc:
                result = services_module.contract_error(f"pipeline step failed: {type(exc).__name__}", status_code=500)
            if not isinstance(result, dict):
                result = services_module.contract_error("pipeline step returned an invalid result", status_code=500)
            return {"index": index, "id": step_id[:128], "action": step_action, "result": result}

        has_mutations = any(
            isinstance(step, services_module.Mapping) and step.get("action") in services_module.REPO_PIPELINE_MUTATING_ACTIONS
            for step in pipeline_steps
        )
        if has_mutations or len(pipeline_steps) <= 1:
            step_results = [_exec_step(index, step) for index, step in enumerate(pipeline_steps)]
        else:
            with services_module.ThreadPoolExecutor(
                max_workers=min(services_module.MAX_REPO_PIPELINE_PARALLEL_STEPS, len(pipeline_steps)),
                thread_name_prefix="repo-pipeline",
            ) as pool:
                step_results = list(pool.map(lambda pair: _exec_step(*pair), enumerate(pipeline_steps)))
        results: dict[str, services_module.Any] = {}
        for record in step_results:
            key = record["action"] or f"step-{record['index']}"
            results[key] = record["result"]
        steps_failed = sum(record["result"].get("success") is False for record in step_results)
        return {
            "success": steps_failed == 0,
            "pipeline": True,
            "steps_total": len(pipeline_steps),
            "steps_attempted": len(pipeline_steps),
            "steps_completed": len(step_results),
            "steps_failed": steps_failed,
            "results": results,
            "step_results": step_results,
        }
    if action == "preprocess":
        return services_module._compact(_post("/api/preprocess", {
            "action": "start",
            "root": root,
            "is_worktree": bool(is_worktree),
            "parent_root": parent_root or "",
        }), "preprocess")
    if action == "preprocess_status":
        payload = {"action": "status", "root": root}
        if mode == "vector_coverage":
            payload["include_vector_coverage"] = True
        return services_module._compact(_post("/api/preprocess", payload), "status")
    if action == "preprocess_refresh":
        return services_module._compact(_post("/api/preprocess", {"action": "refresh", "root": root}), "preprocess")
    if action == "preprocess_business_logic_refresh":
        return services_module._compact(_post("/api/preprocess", {"action": "refresh_business_logic", "root": root}), "preprocess")
    if action == "preprocess_pause":
        return services_module._compact(_post("/api/preprocess", {"action": "pause", "root": root}), "preprocess")
    if action == "preprocess_resume":
        return services_module._compact(_post("/api/preprocess", {"action": "resume", "root": root}), "preprocess")
    if action == "preprocess_cancel":
        return services_module._compact(_post("/api/preprocess", {"action": "cancel", "root": root}), "preprocess")
    if action == "preprocess_unregister":
        return services_module._compact(_post("/api/preprocess", {"action": "unregister", "root": root}), "preprocess")
    cross_roots = [root]
    if project_roots is not None:
        if action not in {"cross_project_graph", "cross_project_symbols", "cross_project_impact"}:
            return services_module.contract_error("project_roots requires a cross-project action")
        if (not isinstance(project_roots, list) or not 1 <= len(project_roots) <= 128
                or any(not isinstance(item, str) or not services_module.is_rooted_path(item.strip()) for item in project_roots)):
            return services_module.contract_error("project_roots must contain absolute project paths")
        cross_roots = [services_module._client_root(item.strip()) for item in project_roots]
        if len(set(cross_roots)) != len(cross_roots) or root not in cross_roots:
            return services_module.contract_error("project_roots must be unique and include root")
    if action == "cross_project_graph":
        return services_module._compact(_post("/api/cross_project_graph", {"roots": cross_roots}, timeout=services_module._timeout("quick")), "architecture")
    if action == "cross_project_symbols":
        return services_module._compact(_post("/api/cross_project_symbols", {"roots": cross_roots, "query": query, "limit": 50}, timeout=services_module._timeout("quick")), "architecture")
    if action == "cross_project_impact":
        return services_module._compact(_post("/api/cross_project_impact", {"roots": cross_roots, "symbol": query}, timeout=services_module._timeout("quick")), "impact")
    if action in {"call_graph_diff", "semantic_diff"}:
        if action == "semantic_diff":
            if old_code is None or new_code is None:
                return services_module.contract_error("semantic_diff requires both old_code and new_code")
            return services_module._compact(_post("/api/repo/call_graph_diff", {
                "root": root, "old_code": old_code, "new_code": new_code,
            }, timeout=services_module._timeout("quick")), "impact", extra_fields=[
                "changes", "tree", "summary", "source_hashes", "structural_equal", "formatting_only",
                "logic_edits_detected", "behavior_equivalence_proven", "changes_total", "changes_returned",
                "artifact_id", "truncated", "tree_in_artifact", "ambiguous_rename_groups", "ambiguous_identity_groups",
            ])
        return services_module._compact(_post("/api/repo/call_graph_diff", {"root": root or ".", "diff": diff or "" if diff else None}, timeout=services_module._timeout("quick")), "impact")
    if action == "code_invariants":
        return services_module._compact(_post("/api/repo/code_invariants", {
            "root": root, "path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "generate_dataset":
        import json
        try:
            schema = json.loads(query)
        except (TypeError, ValueError):
            return services_module.contract_error("generate_dataset query must be a JSON object or array")
        if not isinstance(schema, (dict, list)):
            return services_module.contract_error("generate_dataset query must be a JSON object or array")
        return services_module._compact(_post("/api/repo/generate_dataset", {
            "root": root, "schema_or_model": schema,
            "count": max_tokens or 10,
            "format": relation or "json",
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "profile_digest":
        profile_path = path
        if profile_path and not services_module.is_rooted_path(profile_path):
            profile_path = str(services_module.Path(services_module._client_root(root)) / profile_path)
        return services_module._compact(_post("/api/repo/profile_digest", {
            "root": root, "profile_path": profile_path, "top_n": max_tokens or 15,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "callers":
        if not isinstance(query, str) or not query.strip() or task or path or isinstance(max_tokens, bool) or max_tokens != 0:
            return services_module.contract_error("callers requires query and uses limit/offset; task, path, and max_tokens are not supported aliases")
        bounds_error = services_module.pagination_bounds_error(limit, offset)
        if bounds_error:
            return services_module.contract_error(bounds_error)
        return services_module._compact(_post("/api/repo/callers", {
            "root": root, "symbol": query, "limit": limit, "offset": offset,
        }, timeout=services_module._timeout("quick")), "architecture", page_key="callers")
    if action == "callees":
        if not isinstance(query, str) or not query.strip() or task or path or isinstance(max_tokens, bool) or max_tokens != 0:
            return services_module.contract_error("callees requires query and uses limit/offset; task, path, and max_tokens are not supported aliases")
        bounds_error = services_module.pagination_bounds_error(limit, offset)
        if bounds_error:
            return services_module.contract_error(bounds_error)
        return services_module._compact(_post("/api/code/callees", {
            "root": root, "symbol": query, "limit": limit, "offset": offset,
        }, timeout=services_module._timeout("quick")), "architecture", page_key="callees")
    if action == "implementations":
        if not isinstance(query, str) or not query.strip() or task or isinstance(max_tokens, bool) or max_tokens != 0:
            return services_module.contract_error("implementations requires query and uses limit/offset; task and max_tokens are not supported aliases")
        bounds_error = services_module.pagination_bounds_error(limit, offset)
        if bounds_error:
            return services_module.contract_error(bounds_error)
        return services_module._compact(_post("/api/code/implementations", {
            "root": root, "symbol": query, "path": path or None, "limit": limit, "offset": offset,
        }, timeout=services_module._timeout("quick")), "architecture", page_key="implementations")
    if action == "declaration":
        return services_module._compact(_post("/api/code/declaration", {
            "root": root, "symbol": query, "path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "revert":
        if not path:
            return services_module.contract_error("revert requires path")
        return services_module._compact(_post("/api/repo/revert", {"root": root, "path": path}, timeout=services_module._timeout("quick")), "status")
    if action == "patch":
        if not path:
            return services_module.contract_error("patch requires path")
        error = patch_code_argument_error(old_code, new_code)
        if error:
            return services_module.contract_error(error)
        return services_module._compact(_post("/api/repo/patch", {
            "root": root, "path": path, "old_code": old_code, "new_code": new_code,
        }, timeout=services_module._timeout("quick")), "repository result")
    if action == "find_files":
        from .mcp_response_budget import FILE_PAGE_FIELDS, invalid_file_page, valid_file_page
        from .process_utils import canonical_path

        file_pat = pattern or "*"
        result = _post("/api/repo/find_files", {
            "root": root, "pattern": file_pat, "limit": limit or 100, "offset": offset or 0,
        }, timeout=services_module._timeout("quick"))
        if isinstance(result, dict) and result.get("success") is True:
            if (not valid_file_page(result) or canonical_path(result["root"]) != canonical_path(root)
                    or result["pattern"] != (file_pat.strip() or "*")
                    or result["limit"] != (limit or 100) or result["offset"] != (offset or 0)):
                return invalid_file_page()
            page = {key: result[key] for key in FILE_PAGE_FIELDS}
            if isinstance(result.get("request_id"), str):
                page["request_id"] = result["request_id"]
            # Preserve the actual backend page. The outer MCP wire fitter
            # owns the response quota and can advance only a whole-path prefix.
            return services_module._normalize_deterministic(services_module.account_projection(result, page))
        return services_module._compact(result, "repository result")
    if action == "call_graph":
        target_sym = query or ""
        if not target_sym:
            return services_module.contract_error("call_graph requires query (symbol name)")
        return services_module._compact(_post("/api/repo/call_graph", {
            "root": root, "symbol": target_sym, "path": path, "depth": depth or 1, "limit": limit or 50,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "dead_code":
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            return services_module.contract_error("dead_code limit must be an integer from 1 to 200")
        return services_module._compact(_post("/api/repo/dead_code", {
            "root": root, "limit": limit,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "secret_scan":
        if not isinstance(staged, bool):
            return services_module._context_input_error("staged must be boolean for secret_scan")
        if secret_scan_query_supplied or secret_scan_task_supplied:
            return services_module._context_input_error("secret_scan accepts path; query and task are not path aliases")
        if secret_scan_path_supplied and (not isinstance(path, str) or not path.strip()):
            return services_module._context_input_error("path must be a non-empty string for secret_scan")
        return services_module._compact(_post("/api/repo/secret_scan", {
            "root": root, "path": path if secret_scan_path_supplied else None,
            "scan_git_history": staged,
        }, timeout=services_module._timeout("quick")), "security")
    if action == "schema_inspect":
        return services_module._compact(_post("/api/repo/schema_inspect", {
            "root": root, "db_path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "explain_query":
        return services_module._compact(_post("/api/repo/explain_query", {
            "root": root, "query": query, "db_path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "env_compat":
        return services_module._compact(_post("/api/repo/env_compat", {
            "root": root,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "circular_dependencies":
        return services_module._compact(_post("/api/repo/circular_dependencies", {
            "root": root, "language": "python" if language in {"", "auto"} else language,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "generate_types":
        return services_module._compact(_post("/api/repo/generate_types", {
            "root": root, "path": path,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "complexity":
        return services_module._compact(_post("/api/repo/complexity", {
            "root": root, "path": path or None, "max_results": max_tokens or 20,
            "include_tests": bool(include_tests),
        }, timeout=services_module._timeout("quick")), "complexity")
    if action == "api_spec":
        from .api_spec_page import (api_spec_paging_error, api_spec_page_prefix,
                                    invalid_api_spec_page, valid_api_spec_page)
        from .api_spec_extraction import _api_spec_framework_name
        from .process_utils import canonical_path

        error = api_spec_paging_error(limit, offset, expected_revision)
        try:
            framework = _api_spec_framework_name(query or None)
        except ValueError as exc:
            error = str(exc)
        if error:
            return services_module.contract_error(error)
        result = _post("/api/repo/api_spec", {
            "root": root, "framework": framework, "limit": limit,
            "offset": offset, "expected_revision": expected_revision,
        }, timeout=services_module._timeout("quick"))
        if isinstance(result, dict) and result.get("success") is True:
            if (not valid_api_spec_page(result) or canonical_path(result["root"]) != canonical_path(root)
                    or result["framework"] != framework or result["offset"] != offset
                    or result["limit"] != limit or (expected_revision is not None
                        and result["inventory_revision"] != expected_revision)):
                return invalid_api_spec_page()
            # Keep complete endpoint rows and snapshot metadata. The final
            # wire owns the response quota and can advance only a fitted prefix.
            page = api_spec_page_prefix(result, len(result["endpoints"]), omit_paths=False)
            return services_module._normalize_deterministic(services_module.account_projection(result, page))
        return services_module._compact(result, "architecture")
    if action == "dependency_slice":
        return services_module._compact(_post("/api/repo/dependency_slice", {
            "root": root, "symbol": query, "path": path or None, "depth": depth if depth is not None else max(1, min(max_tokens or 2, 5)),
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "migration_drift":
        return services_module._compact(_post("/api/repo/migration_drift", {
            "root": root, "db_path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "package_audit":
        return services_module._compact(_post("/api/repo/package_audit", {
            "root": root, "lockfile_path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "structural_search":
        if file_offset is not None and offset != 0:
            return services_module.contract_error("structural_search accepts file_offset or offset, not both")
        effective_file_offset = offset if file_offset is None else file_offset
        return services_module._compact(_post("/api/repo/structural_search", {
            "root": root, "pattern": query, "path": path or None,
            "max_results": max_results or 30, "offset": effective_file_offset, "match_offset": match_offset,
            "expected_revision": expected_revision,
        }, timeout=services_module._timeout("quick")), "architecture", extra_fields=[
            "truncated", "truncation_reasons", "complete", "has_more",
            "file_limit", "file_offset", "match_offset", "next_offset", "next_match_offset", "pagination",
            "inventory_revision", "revision_scope",
        ])
    if action == "context_budget":
        files_arg = [path] if path else []
        return services_module._compact(_post("/api/repo/context_budget", {
            "root": root, "files": files_arg, "max_tokens": max_tokens or 4000,
        }, timeout=services_module._timeout("quick")), "architecture", extra_fields=[
            *(extra_fields or []), "token_count_provenance", "omitted_files", "complete", "slice_recommendations_estimated",
        ])
    if action == "file_info":
        return services_module._compact(_post("/api/repo/file_info", {"root": root, "path": path or ""}), "repository")
    if action == "source":
        from .source_slice import read_source_query_slice, read_source_slice, source_page_char_limit
        eff_start = start_line if start_line > 1 else line_start
        eff_end = end_line if end_line > 0 else line_end
        target_root = source_root
        char_limit = max_chars if max_chars is not None else (max_tokens or 4000)
        if source_offset and query and eff_start <= 1 and eff_end <= 0:
            return services_module.contract_error("source continuation requires the original line range")
        if query and eff_start <= 1 and eff_end <= 0:
            # The explicit response character bound is not a line-range
            # selector. Center using the same actual source projection cap,
            # or compaction could remove a match that the raw page contains.
            # Invalid explicit limits still reach the source validator.
            if type(char_limit) is int and 1 <= char_limit <= 50_000:
                requested, _, _, _ = services_module._response_budget(
                    "artifact", services_module._CURRENT_RESPONSE_OPTIONS.get(),
                )
                char_limit = min(char_limit, source_page_char_limit(requested, services_module.MAX_TEXT))
            slice_res = read_source_query_slice(target_root, path or "", query=query, max_chars=char_limit,
                                                expected_file_sha256=expected_file_sha256)
        else:
            slice_res = read_source_slice(target_root, path=path or "", line_start=eff_start, line_end=eff_end,
                                          max_chars=char_limit, offset=source_offset,
                                          expected_file_sha256=expected_file_sha256)
        return services_module._compact(slice_res, "artifact")
    if action == "git_diff":
        eff_rev1 = rev1 or (base if (head or (base and base != "HEAD")) else None)
        eff_rev2 = rev2 or head
        if eff_rev1 is not None or eff_rev2 is not None:
            eff_rev1 = eff_rev1 or "HEAD~1"
            eff_rev2 = eff_rev2 or "HEAD"
            if staged or any(not isinstance(value, str) or not value.strip() or len(value) > 512
                             or value.startswith("-") or "\0" in value for value in (eff_rev1, eff_rev2)):
                return services_module.contract_error("git_diff requires valid rev1 and rev2 together, without staged")
            return services_module._compact(_post("/api/git/diff", {
                "root": root, "path": path or None, "staged": False,
                "max_lines": max_tokens or 500, "rev1": eff_rev1, "rev2": eff_rev2, "base": base, "head": eff_rev2,
            }, timeout=services_module._timeout("context")), "diff", extra_fields=[
                *(extra_fields or []), "comparison", "rev1", "rev2", "resolved_rev1", "resolved_rev2",
                "stats_complete", "paths_complete", "diff_sha256",
            ])
        return services_module._compact(services_module.CLIENT.get(f"/api/git/diff?root={services_module.quote(root)}&path={services_module.quote(path or '')}&staged={'true' if staged else 'false'}&max_lines={max_tokens or 500}&base={services_module.quote(base or 'HEAD')}"), "diff",
                        extra_fields=[*(extra_fields or []), "stats_complete", "paths_complete", "diff_sha256", "comparison"])
    if action in {"git_history_search", "git_log"}:
        max_c = max_commits
        return services_module._compact(_post("/api/git/history_search", {
            "root": root, "query": query or "", "max_commits": max_c,
            "author": author or None, "since": since or None, "until": until or None,
            "path": path or None,
        }, timeout=services_module._timeout("quick")), "architecture", extra_fields=[
            *(extra_fields or []), "author", "since", "until", "path", "max_commits",
            "count", "commits", "complete", "incomplete_reasons",
        ])
    if action == "hotspots":
        if diff or max_tokens:
            return services_module.contract_error("hotspots accepts only canonical days and limit fields")
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
            return services_module.contract_error("days must be an integer from 1 to 3650 for action='hotspots'")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            return services_module.contract_error("limit must be an integer from 1 to 50 for action='hotspots'")
        return services_module._compact(_post("/api/repo/hotspots", {
            "root": root, "days": days, "limit": limit,
        }, timeout=services_module._timeout("quick")), "architecture", extra_fields=[
            *(extra_fields or []), "days", "algorithm", "recency_half_life_days",
            "recency_weighting", "complete", "incomplete_reasons", "analysis", "hotspots",
        ])
    if action == "generate_tests_for_diff":
        eff_path = path or None
        return services_module._compact(_post("/api/repo/generate_tests_for_diff", {
            "root": root, "diff": diff or None, "path": eff_path,
        }, timeout=services_module._timeout("model")), "delegate")
    if action == "cross_repo_contract":
        return services_module._compact(_post("/api/repo/cross_repo_contract", {
            "backend_root": root, "frontend_root": path,
        }, timeout=services_module._timeout("quick")), "architecture")
    if action == "reachability_dead_code":
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            return services_module.contract_error("limit must be an integer from 1 to 200 for action='reachability_dead_code'")
        return services_module._compact(_post("/api/repo/reachability_dead_code", {
            "root": root, "entrypoints": [path] if path else None, "limit": limit,
        }, timeout=services_module._timeout("context")), "architecture")
    if action == "mutation_test":
        return services_module._compact(_post("/api/repo/mutation_test", {
            "root": root, "file": path or None, "diff": diff or None,
        }, timeout=services_module._timeout("context")), "delegate")
    if action == "type_stubs":
        return services_module._compact(_post("/api/repo/type_stubs", {
            "root": root, "file": path or None,
        }, timeout=services_module._timeout("quick")), "code")
    if action == "skeletonize":
        source_code = query
        skeleton_payload: dict[str, services_module.Any] = {
            "code": source_code,
            "target_symbols": None,
        }
        if path and not source_code:
            skeleton_payload["path"] = path
        if root and services_module.is_rooted_path(str(root).strip()):
            skeleton_payload["root"] = services_module._client_root(str(root).strip())
        return services_module._compact(_post("/api/repo/skeletonize", skeleton_payload, timeout=services_module._timeout("quick")), "code")
    return services_module._invalid_action("local_ai_repo", action, tuple(services_module.FEATURES.supported_repo_actions()), "Keep work bounded in Local AI Hub; use Codex-owned orchestration for peer subagents.")



def local_ai_repo(
    action: RepoAction,
    root: str = ".",
    query: str | dict[str, Any] | list[Any] | None = None,
    diff: str | None = None,
    task: str | None = None,
    workspace: str | None = None,
    path: str | None = None,
    base: str = "HEAD",
    staged: bool = False,
    dry_run: bool = False,
    max_tokens: int | None = None,
    evidence: list[dict[str, Any]] | None = None,
    mode: str | None = None,
    relation: str | None = None,
    language: str = "auto",
    profile: str = "",
    task_id: str | None = None,
    include_code: bool = False,
    include_tests: bool = False,
    edits: list[dict[str, Any]] | None = None,
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
    include_diagnostics: bool = False,
    clone_id: str = "",
    worktree_id: str = "",
    branch: str = "",
    repository_id: str = "",
    session_id: str = "",
    repository_revision: str = "",
    changed_paths: list[str] | None = None,
    phase: RepoPhase = "",
    focus: list[str] | None = None,
    preload_profile: str = "",
    guarded: bool = False,
    since_hash: str = "",
    approval: str | bool = "",
    override_reason: str = "",
    token_budget: int = 0,
    is_worktree: bool = False,
    parent_root: str = "",
    steps: list[dict[str, Any]] | None = None,
    path_hints: list[dict[str, str]] | None = None,
    directory_hints: list[str] | None = None,
    exclude_paths: list[str] | None = None,
    force_include_paths: list[str] | None = None,
    *,
    project_roots: list[str] | None = None,
    limit: int | None = None,
    max_results: int | None = None,
    summarize_results: bool = False,
    offset: int = 0,
    match_offset: int = 0,
    file_offset: int | None = None,
    expected_revision: str | None = None,
    current_observed_change_set_id: str | None = None,
    continuation_revision: str | None = None,
    continuation_token: str | None = None,
    search_mode: str | None = None,
    old_symbol: str | None = None,
    new_symbol: str | None = None,
    old_code: str | None = None,
    new_code: str | None = None,
    rev1: str | None = None,
    rev2: str | None = None,
    max_commits: int | None = None,
    author: str | None = None,
    since: str | None = None,
    until: str | None = None,
    days: int | None = None,
    depth: int | None = None,
    pattern: str | None = None,
    head: str | None = None,
    start_line: int = 1,
    end_line: int = 0,
    line_start: int = 1,
    line_end: int = 0,
    max_chars: int | None = None,
    source_offset: int = 0,
    expected_file_sha256: str = "",
    owner: str | None = None,
    lease_id: str | None = None,
    search_snapshot: bool = False,
    execution_budget: dict[str, int | float] | None = None,
    evidence_gaps: list[dict[str, Any]] | None = None,
    publish_task_products: bool | None = None,
    template_only: bool = False,
) -> dict[str, Any]:
    """MCP public tool entrypoint. Primary bounded repository worker. For simple fact/location questions, use one concise `context` query for natural language, `search` for a known filename/term, or `code_index` for a known symbol. These lookup actions default to compact output; an explicit `response_profile` overrides that default. For `search`, `path` is an advisory ranking hint and may return other files. Use `local_ai_artifact` with `action=source` for an exact file slice. Stop when source-backed evidence answers the question; inspect only the exact candidate path if needed. Avoid generic one-word searches, repeated retrieval layers, unrelated call sites, and language-specific actions unsupported by the project."""
    from . import mcp_server as services_module
    # FastMCP decodes JSON-looking strings before validating tool arguments.
    # Restore the text contract used by the internal repository dispatcher.
    if isinstance(query, (dict, list)):
        import json

        query = json.dumps(query, ensure_ascii=False)
    forward: dict[str, services_module.Any] = {}
    context_controls = {
        "path_hints": path_hints,
        "directory_hints": directory_hints,
        "exclude_paths": exclude_paths,
        "force_include_paths": force_include_paths,
    }
    resolved_action = action
    if project_roots is not None and resolved_action not in {"cross_project_graph", "cross_project_symbols", "cross_project_impact"}:
        return services_module.contract_error("project_roots requires a cross-project action")
    if not isinstance(resolved_action, str) or resolved_action not in services_module.operation_actions("local_ai_repo", services_module.FEATURES):
        return services_module._invalid_action(
            "local_ai_repo", resolved_action, services_module.operation_actions("local_ai_repo", services_module.FEATURES),
            "Use a canonical advertised repository action.",
        )
    if resolved_action == "batch_replace" and staged:
        return services_module.contract_error("staged is retired for batch_replace; use dry_run=true to preview")
    if mode is None:
        mode = "summary" if resolved_action == "split_changes" else "adaptive"
    if publish_task_products is not None and resolved_action != "solve":
        return services_module.contract_error("publish_task_products is only valid for action='solve'")
    if evidence_gaps is not None and resolved_action != "solve":
        return services_module.contract_error("evidence_gaps is only valid for action='solve'")
    if resolved_action == "dead_code" and max_tokens is not None:
        return services_module.contract_error("dead_code max_tokens selector is retired; use limit=1..200")
    if resolved_action == "context_budget" and query:
        return services_module.contract_error("context_budget query selector is retired; use path")
    if resolved_action == "semantic_diff" and diff is not None:
        return services_module.contract_error("semantic_diff diff selector is retired; use call_graph_diff for a repository diff")
    if resolved_action == "call_graph_diff" and (old_code is not None or new_code is not None):
        return services_module.contract_error("call_graph_diff does not accept a source pair; use semantic_diff")
    if resolved_action == "cross_project_graph" and query:
        return services_module.contract_error("cross_project_graph does not accept query; use cross_project_symbols")
    scoped_validation = services_module.validate_operation_arguments(
        "local_ai_repo", resolved_action,
        services_module._repo_validation_arguments(resolved_action, locals()),
    )
    if scoped_validation is not None:
        return {"success": False, "error": scoped_validation, "status_code": 400,
                "terminal": True, "retryable": False}
    if not response_profile and resolved_action in {"context", "search", "code_index"}:
        response_profile = "compact"
    if resolved_action == "hotspots" and (diff is not None or max_tokens is not None):
        return {"success": False, "error": "hotspots accepts only canonical days and limit fields",
                "status_code": 400, "terminal": True, "retryable": False}
    if resolved_action in {"search", "code_index", "callers", "callees", "implementations"}:
        effective_limit = 24 if limit is None else limit
        pagination_error = services_module.validate_operation_arguments(
            "local_ai_repo", resolved_action,
            services_module._repo_validation_arguments(resolved_action, {**locals(), "limit": effective_limit}),
        )
        if pagination_error is not None:
            return {"success": False, "error": pagination_error, "status_code": 400,
                    "terminal": True, "retryable": False}
    if resolved_action == "hotspots":
        hotspot_error = services_module.validate_operation_arguments(
            "local_ai_repo", resolved_action,
            services_module._repo_validation_arguments(resolved_action, {
                **locals(), "days": 30 if days is None else days,
                "limit": 20 if limit is None else limit,
            }),
        )
        if hotspot_error is not None:
            return {"success": False, "error": hotspot_error, "status_code": 400,
                    "terminal": True, "retryable": False}
    if resolved_action in {"git_history_search", "git_log"}:
        if resolved_action == "git_log" and max_commits is None and limit is not None:
            max_commits = limit
        if query is None:
            query = ""
        if (
            not isinstance(query, str)
            or len(query) > 512
            or any(ord(char) < 32 or ord(char) == 127 for char in query)
        ):
            return {"success": False, "error": "query must be a bounded literal string", "status_code": 400,
                    "terminal": True, "retryable": False}
        history_arguments = {
            "root": root, "query": query,
            "max_commits": 50 if max_commits is None else max_commits,
            "author": "" if author is None else author,
            "since": "" if since is None else since,
            "until": "" if until is None else until,
        }
        if path is not None:
            history_arguments["path"] = path
        history_error = services_module.validate_operation_arguments(
            "local_ai_repo", resolved_action, history_arguments,
        )
        if history_error is not None:
            return {"success": False, "error": history_error, "status_code": 400,
                    "terminal": True, "retryable": False}
    if any(value is not None for value in context_controls.values()):
        if resolved_action == "context":
            validation_error = services_module.validate_operation_arguments(
                "local_ai_repo", resolved_action,
                services_module._repo_validation_arguments(resolved_action, {**locals(), **context_controls}),
            )
            if validation_error is not None:
                return {"success": False, "error": validation_error, "status_code": 400,
                        "terminal": True, "retryable": False}
            forward.update({name: value for name, value in context_controls.items() if value is not None})
        elif any(value is not None for name, value in context_controls.items() if name != "path_hints"):
            return {"success": False, "error": "directory/exclude/force path controls require action=context",
                    "status_code": 400, "terminal": True, "retryable": False}
        elif path_hints is not None:
            validation_error = services_module.validate_operation_arguments(
                "local_ai_repo", resolved_action,
                services_module._repo_validation_arguments(resolved_action, {**locals(), "path_hints": path_hints}),
            )
            if validation_error is not None:
                return {"success": False, "error": validation_error, "status_code": 400,
                        "terminal": True, "retryable": False}
            normalized_hints, error = services_module._normalize_repo_search_path_hints(root, path_hints)
            if error is not None:
                return {"success": False, "error": error, "status_code": 400,
                        "terminal": True, "retryable": False}
            if normalized_hints:
                forward["path_hints"] = normalized_hints
    return services_module._local_ai_repo_impl(
        action, root, query, diff, task, workspace, path, base, staged, dry_run,
        max_tokens, evidence, mode, relation, language, profile, task_id,
        include_code, include_tests, edits, extra_fields, max_response_tokens, response_profile, reuse_key,
        include_diagnostics, clone_id, worktree_id, branch, repository_id, session_id, repository_revision,
        changed_paths, phase, focus, preload_profile, guarded, since_hash, approval, override_reason,
        token_budget, is_worktree, parent_root, steps, project_roots=project_roots, limit=limit,
        summarize_results=summarize_results, offset=offset, match_offset=match_offset,
        file_offset=file_offset, expected_revision=expected_revision,
        current_observed_change_set_id=current_observed_change_set_id,
        continuation_revision=continuation_revision,
        continuation_token=continuation_token,
        execution_budget=execution_budget,
        evidence_gaps=evidence_gaps,
        publish_task_products=publish_task_products,
        template_only=template_only,
        max_results=max_results,
        search_mode=search_mode, search_snapshot=search_snapshot,
        old_symbol=old_symbol, new_symbol=new_symbol, old_code=old_code, new_code=new_code, rev1=rev1, rev2=rev2,
        max_commits=max_commits, author=author, since=since, until=until, days=days, depth=depth, pattern=pattern, head=head, start_line=start_line, end_line=end_line, line_start=line_start, line_end=line_end, max_chars=max_chars, source_offset=source_offset, expected_file_sha256=expected_file_sha256, owner=owner, lease_id=lease_id, **forward,
    )
