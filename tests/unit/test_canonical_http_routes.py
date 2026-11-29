from __future__ import annotations

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_route_registry import POST_ROUTE_REGISTRY, select_http_routes


_CANONICAL_ROUTES_WITH_ALIASES = (
    ("post_leases_claim_1", "/api/leases/claim_batch", ("/api/leases/claim",)),
    ("post_repo_state_1", "/api/repo/state", ("/api/repo_state",)),
    ("post_hotspots_1", "/api/repo/hotspots", ("/api/hotspots",)),
    ("post_generate_tests_for_diff_1", "/api/repo/generate_tests_for_diff", ("/api/generate_tests_for_diff",)),
    ("post_cross_repo_contract_1", "/api/repo/cross_repo_contract", ("/api/cross_repo_contract",)),
    ("post_affected_tests_1", "/api/repo/affected_tests", ("/api/affected_tests",)),
    ("post_repo_topology_1", "/api/repo/topology", ("/api/topology",)),
    ("post_ast_rename_1", "/api/code/ast_rename", ("/api/ast_rename",)),
    ("post_code_generate_mocks_1", "/api/code/generate_mocks", ("/api/generate_mocks",)),
    ("post_code_batch_replace_1", "/api/code/batch_replace", ("/api/repo/batch_replace",)),
    ("post_dead_code_1", "/api/repo/dead_code", ("/api/dead_code",)),
    ("post_speculative_draft_1", "/api/task/speculative_draft", ("/api/speculative_draft",)),
    ("post_scaffold_1", "/api/task/scaffold", ("/api/scaffold",)),
    ("post_reachability_dead_code_1", "/api/repo/reachability_dead_code", ("/api/reachability_dead_code",)),
    ("post_mutation_test_1", "/api/repo/mutation_test", ("/api/mutation_test",)),
    ("post_repo_type_stubs_1", "/api/repo/type_stubs", ("/api/type_stubs",)),
    ("post_repo_skeletonize_1", "/api/repo/skeletonize", ("/api/skeletonize",)),
    ("post_repo_split_changes_1", "/api/repo/split_changes", ("/api/split_changes",)),
    ("post_repo_synthesize_rules_1", "/api/repo/synthesize_rules", ("/api/synthesize_rules",)),
    ("post_rag_docset_index_1", "/api/rag/docset/index", ("/api/rag/docset_index",)),
    ("post_rag_docset_search_1", "/api/rag/docset/search", ("/api/rag/docset_search",)),
    ("post_task_transcribe_1", "/api/task/transcribe", ("/api/transcribe",)),
    ("post_code_invariants_1", "/api/repo/code_invariants", ("/api/code_invariants",)),
    ("post_generate_dataset_1", "/api/repo/generate_dataset", ("/api/generate_dataset",)),
    ("post_profile_digest_1", "/api/repo/profile_digest", ("/api/profile_digest",)),
    ("post_coord_worktree_lease_1", "/api/coord/worktree_lease", ("/api/worktree_lease",)),
    ("post_coord_worktree_release_1", "/api/coord/worktree_release", ("/api/worktree_release",)),
    ("post_coord_worktrees_1", "/api/coord/worktrees", ("/api/worktrees",)),
    ("post_coord_worktree_prune_1", "/api/coord/worktree_prune", ("/api/worktree_prune",)),
    ("post_callers_1", "/api/repo/callers", ("/api/callers",)),
    ("post_callees_1", "/api/code/callees", ("/api/repo/callees", "/api/callees")),
    ("post_implementations_1", "/api/code/implementations", ("/api/repo/implementations", "/api/implementations")),
    ("post_declaration_1", "/api/code/declaration", ("/api/code/find_declaration", "/api/repo/declaration", "/api/declaration")),
    ("post_repo_secret_scan_1", "/api/repo/secret_scan", ("/api/secret_scan",)),
    ("post_repo_schema_inspect_1", "/api/repo/schema_inspect", ("/api/schema_inspect",)),
    ("post_explain_query_1", "/api/repo/explain_query", ("/api/explain_query",)),
    ("post_env_compat_1", "/api/repo/env_compat", ("/api/env_compat",)),
    ("post_coord_pubsub_publish_1", "/api/coord/pubsub_publish", ("/api/pubsub_publish",)),
    ("post_coord_pubsub_poll_1", "/api/coord/pubsub_poll", ("/api/pubsub_poll",)),
    ("post_coord_simulate_merge_1", "/api/coord/simulate_merge", ("/api/simulate_merge",)),
    ("post_eval_suite_1", "/api/task/eval_suite", ("/api/eval_suite",)),
    ("post_prompt_eval_1", "/api/task/prompt_eval", ("/api/prompt_eval",)),
    ("post_eval_drift_1", "/api/task/eval_drift", ("/api/eval_drift",)),
    ("post_circular_dependencies_1", "/api/repo/circular_dependencies", ("/api/circular_dependencies",)),
    ("post_generate_types_1", "/api/repo/generate_types", ("/api/generate_types",)),
    ("post_complexity_1", "/api/repo/complexity", ("/api/complexity",)),
    ("post_api_spec_1", "/api/repo/api_spec", ("/api/api_spec",)),
    ("post_dependency_slice_1", "/api/repo/dependency_slice", ("/api/dependency_slice",)),
    ("post_migration_drift_1", "/api/repo/migration_drift", ("/api/migration_drift",)),
    ("post_package_audit_1", "/api/repo/package_audit", ("/api/package_audit",)),
    ("post_repo_structural_search_1", "/api/repo/structural_search", ("/api/structural_search",)),
    ("post_context_budget_1", "/api/repo/context_budget", ("/api/context_budget",)),
    ("post_context_pack_1", "/api/context/pack", ()),
    ("post_ingest_document_1", "/api/rag/ingest_document", ("/api/ingest_document",)),
    ("post_ingest_diagram_1", "/api/rag/ingest_diagram", ("/api/ingest_diagram",)),
)


@pytest.mark.parametrize("route_id,canonical,aliases", _CANONICAL_ROUTES_WITH_ALIASES)
def test_only_canonical_endpoint_is_registered(
    route_id: str, canonical: str, aliases: tuple[str, ...]
) -> None:
    assert select_http_routes("POST", canonical) == (route_id,)
    for alias in aliases:
        assert select_http_routes("POST", alias) == ()


@pytest.mark.parametrize(
    "path",
    tuple(sorted({path for rule in POST_ROUTE_REGISTRY for path in rule.paths})),
)
def test_every_registered_post_route_authorizes_before_body_or_dispatch(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    events: list[str] = []
    monkeypatch.setattr(http_server, "APP", object())
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler._require_authorized = lambda: events.append("authorization") or False
    handler._read_json = lambda: pytest.fail("unauthorized route must not read its request body")
    handler._begin_trace = lambda *_args, **_kwargs: pytest.fail("unauthorized route must not start a trace")

    handler.do_POST()

    assert events == ["authorization"]


@pytest.mark.parametrize(
    "path",
    tuple(alias for _route_id, _canonical, aliases in _CANONICAL_ROUTES_WITH_ALIASES for alias in aliases),
)
def test_retired_post_alias_returns_404_before_auth_or_service(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    from types import SimpleNamespace

    events: list[str] = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(services=SimpleNamespace()))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler._require_authorized = lambda: events.append("authorization")
    handler._read_json = lambda: pytest.fail("retired alias must not read its request body")
    handler._begin_trace = lambda *_args, **_kwargs: pytest.fail("retired alias must not start a trace")
    handler._send = lambda status, payload: events.append(f"response:{status}")

    handler.do_POST()

    assert select_http_routes("POST", path) == ()
    assert events == ["response:404"]


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/repo/call_graph", {"query": "old"}),
        ("/api/code/find_symbol", {"name_path_pattern": "old"}),
        ("/api/code/find_symbol", {"pattern": "new", "relative_path": "old.py"}),
        ("/api/code/find_implementations", {"name": "Old"}),
        ("/api/code/find_referencing_symbols", {"name": "Old"}),
        ("/api/code/ast_outline", {"file": "old.py"}),
        ("/api/code/symbols_overview", {"file": "old.py"}),
        ("/api/code/diagnostics", {"file": "old.py"}),
        ("/api/code/batch_replace", {"replacements": [{"path": "x", "old": "a", "new": "b"}]}),
        ("/api/code-intelligence/query", {"action": "dead"}),
        ("/api/code-intelligence/query", {"action": "dead_code"}),
        ("/api/code-intelligence/query", {"action": "repository_stats"}),
        ("/api/code-intelligence/query", {"action": "stats"}),
        ("/api/code-intelligence/query", {"action": "symbols_overview", "path": "x.py"}),
        ("/api/code-intelligence/query", {"action": "find_references", "path": "x.py"}),
        ("/api/code-intelligence/query", {"action": "referencing", "path": "x.py"}),
        ("/api/code-intelligence/query", {"action": "find-symbol", "query": "Thing"}),
        ("/api/code-intelligence/control", {"action": "refresh"}),
        ("/api/code-intelligence/control", {"action": "reset"}),
        ("/api/code-intelligence/control", {"action": "reset-sessions"}),
        ("/api/repo/cross_repo_contract", {"root": "backend", "client_root": "frontend"}),
        ("/api/embed", {"input": ["text"]}),
        ("/api/repo/find_files", {"query": "*.py"}),
        ("/api/benchmark/run", {"prompt": "x", "task": "old"}),
        ("/api/benchmark/run", {"num_tokens": 10, "max_tokens": 20}),
        ("/api/refactor_impact", {"file": "x.py", "path": "old.py"}),
        ("/api/resolve_imports", {"symbols": ["A"], "symbol": "Old"}),
        ("/api/git/synthesize_commit", {"hint": "new", "message": "old"}),
        ("/api/code/ast_rename", {"file": "x.py", "path": "old.py"}),
        ("/api/code/ast_rename", {"old_symbol": "A", "symbol": "Old"}),
        ("/api/code/ast_rename", {"new_symbol": "B", "replacement": "Old"}),
        ("/api/code/generate_mocks", {"file": "x.py", "path": "old.py"}),
        ("/api/repo/affected_tests", {"paths": ["x.py"], "changed_paths": ["old.py"]}),
        ("/api/repo/mutation_test", {"file": "x.py", "path": "old.py"}),
        ("/api/repo/type_stubs", {"file": "x.py", "path": "old.py"}),
        ("/api/repo/skeletonize", {"target_symbols": ["A"], "targets": ["Old"]}),
        ("/api/repo/split_changes", {"changed_files": ["x.py"], "paths": ["old.py"]}),
        ("/api/rag/docset/index", {"name": "docs", "docset": "old", "root": ".", "dir": "old"}),
        ("/api/rag/docset/search", {"name": "docs", "docset": "old"}),
        ("/api/repo/generate_dataset", {"schema_or_model": {}, "schema": {"old": True}}),
        ("/api/repo/profile_digest", {"profile_path": "cpu.prof", "path": "old.prof"}),
        ("/api/coord/pubsub_publish", {"sender": "agent", "publisher": "old"}),
        ("/api/coord/wait_for_event", {"filter_payload": {}, "filter": {"old": True}}),
    ],
)
def test_retired_http_request_fields_and_actions_are_rejected(path: str, payload: dict[str, object]) -> None:
    with pytest.raises(http_server.RequestBodyError):
        http_server.Handler._validate_payload(path, payload)


@pytest.mark.parametrize(
    "path",
    [
        "/api/code/find_symbol?name_path_pattern=Old",
        "/api/code/find_symbol?pattern=New&relative_path=old.py",
        "/api/code/find_implementations?name=Old",
        "/api/code/find_referencing_symbols?name=Old",
        "/api/agent-state/blackboard?task_id=old",
        "/api/telemetry/report?recent_errors=5",
        "/api/repo/affected_tests?path=old.py",
        "/api/resolve_imports?symbol=Old",
    ],
)
def test_retired_get_query_fields_are_rejected_before_authorization(path: str) -> None:
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler._reject_identity_fields = lambda _query: True
    responses: list[int] = []
    handler._send = lambda status, _payload: responses.append(status)

    handler.do_GET()

    assert responses == [400]


@pytest.mark.parametrize(
    "path",
    [
        "/api/agent-state/blackboard?board_id=current",
        "/api/telemetry/report?error_limit=5",
        "/api/repo/affected_tests?paths=current.py",
        "/api/resolve_imports?symbols=Current",
    ],
)
def test_canonical_get_query_fields_pass_retired_field_guard(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    monkeypatch.setattr(http_server, "APP", object())
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler._reject_identity_fields = lambda _query: True
    responses: list[int] = []
    handler._send = lambda status, _payload: responses.append(status)
    handler._require_authorized = lambda: responses.append(401) or False

    handler.do_GET()

    assert responses == [401]


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/repo/call_graph", {"symbol": "Thing"}),
        ("/api/code/find_symbol", {"pattern": "Thing"}),
        ("/api/code/find_implementations", {"symbol": "Thing"}),
        ("/api/code/find_referencing_symbols", {"symbol": "Thing"}),
        ("/api/code/ast_outline", {"path": "thing.py"}),
        ("/api/code/symbols_overview", {"path": "thing.py"}),
        ("/api/code/diagnostics", {"path": "thing.py"}),
        ("/api/code/batch_replace", {"edits": [{"path": "thing.py", "old": "a", "new": "b"}]}),
        ("/api/code-intelligence/query", {"action": "search", "query": "Thing"}),
        ("/api/code-intelligence/query", {"action": "overview", "query": "Thing", "path": "thing.py"}),
        ("/api/code-intelligence/query", {"action": "references", "query": "Thing", "path": "thing.py"}),
        ("/api/code-intelligence/query", {"action": "find_symbol", "query": "Thing"}),
        ("/api/code-intelligence/control", {"action": "status"}),
        ("/api/code-intelligence/control", {"action": "rediscover"}),
        ("/api/code-intelligence/control", {"action": "reset_sessions"}),
        ("/api/repo/cross_repo_contract", {"backend_root": "backend", "frontend_root": "frontend"}),
        ("/api/embed", {"texts": ["text"]}),
        ("/api/repo/find_files", {"pattern": "*.py"}),
        ("/api/benchmark/run", {"prompt": "x", "num_tokens": 10}),
        ("/api/refactor_impact", {"file": "x.py"}),
        ("/api/resolve_imports", {"symbols": ["A"]}),
        ("/api/git/synthesize_commit", {"hint": "fix"}),
        ("/api/code/ast_rename", {"file": "x.py", "old_symbol": "A", "new_symbol": "B"}),
        ("/api/code/generate_mocks", {"file": "x.py", "symbol": "A"}),
        ("/api/repo/affected_tests", {"paths": ["x.py"]}),
        ("/api/repo/mutation_test", {"file": "x.py"}),
        ("/api/repo/type_stubs", {"file": "x.py"}),
        ("/api/repo/skeletonize", {"target_symbols": ["A"]}),
        ("/api/repo/split_changes", {"changed_files": ["x.py"]}),
        ("/api/rag/docset/index", {"name": "docs", "root": "."}),
        ("/api/rag/docset/search", {"name": "docs", "query": "x"}),
        ("/api/repo/generate_dataset", {"schema_or_model": {}}),
        ("/api/repo/profile_digest", {"profile_path": "cpu.prof"}),
        ("/api/coord/wait_for_event", {"filter_payload": {"task_id": "task-1"}}),
    ],
)
def test_canonical_http_request_fields_are_accepted(path: str, payload: dict[str, object]) -> None:
    http_server.Handler._validate_payload(path, payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "submit", "job_action": "review-diff"},
        {"action": "evaluation-report"},
    ],
)
def test_async_job_actions_reject_retired_spellings(monkeypatch: pytest.MonkeyPatch, payload: dict[str, object]) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=SimpleNamespace(ACTIONS={"review_diff"})))
    with pytest.raises(http_server.RequestBodyError):
        http_server.Handler._validate_payload("/api/async-jobs", payload)


def test_async_job_submit_accepts_canonical_job_action(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=SimpleNamespace(ACTIONS={"review_diff"})))
    http_server.Handler._validate_payload("/api/async-jobs", {"action": "submit", "job_action": "review_diff"})


@pytest.mark.parametrize("path", [
    "/api/coord/board_item_create", "/api/coord/board_item_update",
    "/api/coord/board_item_delete", "/api/coord/board_item_get",
    "/api/coord/board_item_list", "/api/coord/board_summary",
    "/api/coord/milestone_create", "/api/coord/milestone_status",
])
def test_retired_board_mutation_routes_are_unregistered(path: str) -> None:
    assert select_http_routes("POST", path) == ()


@pytest.mark.parametrize("path", ["/api/vision", "/api/vision/review"])
def test_retired_vision_alias_routes_are_unregistered(path: str) -> None:
    assert select_http_routes("POST", path) == ()


def test_remaining_multi_path_rules_are_distinct_operations() -> None:
    multi_path_rules = {rule.route_id for rule in POST_ROUTE_REGISTRY if len(rule.paths) > 1}

    assert multi_path_rules == {
        "post_browser_capture_abandon_1",
        "post_chat_1",
    }
    for path in (
        "/api/browser/capture/stage",
        "/api/browser/capture/commit",
        "/api/browser/capture/abandon",
        "/api/leases/claim_batch",
        "/api/task/vision",
        "/api/generate",
        "/api/chat",
        "/api/embed",
    ):
        assert select_http_routes("POST", path)
