from __future__ import annotations

from typing import Any
from uuid import uuid4
import os
from pathlib import Path

from .delivery import HTTP_DELIVERY_ACTIONS, transient_request
from .http_server_proxy import services_module
from .recipe_discovery import build_recipe_discovery_plan
from .search_modes import (RAG_CALLER_TIMEOUT_HEADER, adaptive_rag_search_timeout, rag_search_deadlines,
                           rag_failure_metadata, run_rag_search_with_fallback)


# These POST routes read state without mutating user data. They do not need
# a journal claim; authorization still runs before dispatch.
_READ_ONLY_POST_WITHOUT_JOURNAL = frozenset({
    "/api/git/status", "/api/git/diff", "/api/git/history_search",
    "/api/repo/state", "/api/repo/find_files", "/api/repo/file_info",
    "/api/repo/profile", "/api/repo/map", "/api/repo/code-index",
    "/api/repo/diagnose", "/api/repo/briefing", "/api/repo/deterministic", "/api/repo/impact",
    "/api/repo/git_status", "/api/repo/callers", "/api/code/callees", "/api/repo/call_graph",
    "/api/code/symbol", "/api/code/find_symbol", "/api/code/find_implementations",
    "/api/code/find_referencing_symbols", "/api/code/symbols_overview", "/api/code/diagnostics",
    "/api/code/ast_outline", "/api/code/implementations", "/api/code/declaration",
    "/api/repo/structural_search", "/api/repo/context_budget",
    "/api/repo/investigate", "/api/repo/knowledge/query", "/api/search", "/api/rag/search",
    "/api/artifact/get", "/api/artifact/list", "/api/evidence/get", "/api/evidence/verify",
    "/api/refactor_impact", "/api/resolve_imports", "/api/recipe-discovery",
    "/api/repo/topology", "/api/repo/affected_tests", "/api/test_matrix",
    "/api/security_audit", "/api/db/query",
    "/api/bundle/export",
})


def _proxy_result_status(result: Any) -> int:
    """Keep operation failures distinct from a successful HTTP exchange."""
    if not isinstance(result, dict):
        return 502
    code = result.get("error_code")
    identity_status = {
        "model_identity_invalid": 400, "model_identity_changed": 409, "model_identity_unknown": 503,
        "resident_general_scope_invalid": 400, "resident_context_mismatch": 409, "resident_basalt_unavailable": 503,
    }.get(code) if isinstance(code, str) else None
    if identity_status is not None:
        return identity_status
    status = result.get("status_code")
    if type(status) is int and 400 <= status <= 599:
        return status
    if result.get("in_progress") is True:
        return 202
    if result.get("cancelled") is True or result.get("preempted") is True:
        return 409
    if any(result.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response")):
        return 503
    if result.get("success") is False or result.get("error") or result.get("done") is False:
        return 503 if result.get("retryable") is True else 502
    return 200


def _persisted_recipe_experiment_ids(config: Any = None) -> tuple[list[str], bool]:
    """Load stored experiment IDs for proposal suppression, never as proof."""
    try:
        from .recipe_candidate_store import RecipeCandidateStore
        from .state_paths import configured_state_dir

        effective_config = config
        if effective_config is None:
            app = services_module.APP
            effective_config = getattr(app, "config", None) if app is not None else None
        state_dir = configured_state_dir(effective_config, create=False)
        store = RecipeCandidateStore(state_dir)
        experiment_ids = store.list_persisted_experiment_ids()
        experiment_ids.extend(store.list_verified_experiment_ids())
        return sorted(set(experiment_ids)), True
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return [], False


def build_recipe_discovery_response(payload: Any, *, config: Any = None) -> dict[str, Any]:
    """Build a discovery plan from supplied or locally detected hardware."""
    if not isinstance(payload, dict):
        raise ValueError("recipe discovery payload must be an object")
    if "embedding_comparison" in payload:
        from .recipe_embedding_benchmark import plan_recipe_embedding_comparison
        if set(payload) != {"embedding_comparison"}:
            raise ValueError("recipe_embedding_request_invalid")
        return plan_recipe_embedding_comparison(payload["embedding_comparison"])
    if "local_qualified_preprocessing_preview" in payload:
        required = {"local_qualified_preprocessing_preview", "verify_local_files", "expected_plan_sha256",
                    "install_receipt_sha256", "memory_limit_mib"}
        if (not required <= set(payload) or set(payload) - required - {"selection_policy"}
                or payload["local_qualified_preprocessing_preview"] is not True
                or payload["verify_local_files"] is not True):
            raise ValueError("qualified_preprocessing_preview_request_invalid")
        effective_config = config if config is not None else getattr(services_module.APP, "config", None)
        if not isinstance(effective_config, dict) or not isinstance(effective_config.get("_config_path"), str):
            raise ValueError("qualified_preview_config_unavailable")
        from .recipe_preprocessing_activation import preview_preprocessing_activation
        from .state_paths import configured_state_dir
        trust = effective_config.get("recipe_discovery", {})
        keys = trust.get("trusted_public_keys", []) if isinstance(trust, dict) else []
        return preview_preprocessing_activation(Path(effective_config["_config_path"]),
            configured_state_dir(effective_config, create=False),
            expected_plan_sha256=payload["expected_plan_sha256"],
            install_receipt_sha256=payload["install_receipt_sha256"], memory_limit_mib=payload["memory_limit_mib"],
            **({"selection_policy": payload["selection_policy"]} if "selection_policy" in payload else {}),
            trusted_public_keys=tuple(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else ())
    if "local_qualified_nomic_cpu_preview" in payload:
        required = {"local_qualified_nomic_cpu_preview", "verify_local_files", "qualified_version",
                    "install_receipt_sha256", "expected_plan_sha256", "url"}
        if (set(payload) != required or payload["local_qualified_nomic_cpu_preview"] is not True
                or payload["verify_local_files"] is not True):
            raise ValueError("qualified_preview_request_invalid")
        effective_config = config if config is not None else getattr(services_module.APP, "config", None)
        if not isinstance(effective_config, dict) or not isinstance(effective_config.get("_config_path"), str):
            raise ValueError("qualified_preview_config_unavailable")
        from .recipe_stock_activation_evidence import preview_owned_nomic_cpu_config
        from .state_paths import configured_state_dir

        trust = effective_config.get("recipe_discovery", {})
        keys = trust.get("trusted_public_keys", []) if isinstance(trust, dict) else []
        return preview_owned_nomic_cpu_config(
            Path(effective_config["_config_path"]), configured_state_dir(effective_config, create=False),
            qualified_version=payload["qualified_version"], install_receipt_sha256=payload["install_receipt_sha256"],
            expected_plan_sha256=payload["expected_plan_sha256"], url=payload["url"],
            trusted_public_keys=tuple(key for key in keys if isinstance(key, str)) if isinstance(keys, list) else (),
        )
    if "local_qualified_install_plan" in payload:
        if (payload["local_qualified_install_plan"] is not True
                or set(payload) - {"local_qualified_install_plan", "role", "selection_policy"}):
            raise ValueError("qualified_install_request_invalid")
        role = payload.get("role")
        if not isinstance(role, str) or not role.strip():
            raise ValueError("qualified_install_role_invalid")
        effective_config = config if config is not None else getattr(services_module.APP, "config", None)
        if not isinstance(effective_config, dict):
            raise ValueError("qualified_install_config_unavailable")
        from .state_paths import configured_state_dir
        from .recipe_stock_installation import plan_local_qualified_stock_installation
        trust_config = effective_config.get("recipe_discovery", {})
        keys = trust_config.get("trusted_public_keys", []) if isinstance(trust_config, dict) else []
        trusted_keys = tuple(key for key in keys if isinstance(key, str)) if isinstance(keys, list) else ()
        return plan_local_qualified_stock_installation(
            configured_state_dir(effective_config, create=False), role.strip(), trusted_public_keys=trusted_keys,
            **({"selection_policy": payload["selection_policy"]} if "selection_policy" in payload else {}),
        )
    candidates = payload.get("candidates")
    if payload.get("candidate_catalog") is not None:
        if payload.get("candidate_catalog") != "selected_stock_models" or candidates is not None:
            raise ValueError("candidate_catalog must be selected_stock_models and cannot be combined with caller candidates")
        from .selected_pack_installer import selected_stock_recipe_candidates
        candidates = selected_stock_recipe_candidates(payload.get("role"))
        effective_config = config if config is not None else getattr(services_module.APP, "config", None)
        if isinstance(effective_config, dict):
            from .state_paths import configured_state_dir
            from .recipe_nomic_publication import owned_qualified_stock_candidates

            trust_config = effective_config.get("recipe_discovery", {})
            keys = trust_config.get("trusted_public_keys", []) if isinstance(trust_config, dict) else []
            trusted_keys = tuple(key for key in keys if isinstance(key, str)) if isinstance(keys, list) else ()
    from .recipe_discovery_request import local_sampling_options

    sampling_options = local_sampling_options(payload)
    hardware = payload.get("hardware")
    detected_hardware = None
    if hardware is None:
        from .physical_memory import detect_local_recipe_hardware
        detected_hardware = detect_local_recipe_hardware(**sampling_options)
        hardware = detected_hardware
    if not isinstance(hardware, dict):
        raise ValueError("hardware must be an object when supplied")
    incompatible_recipes = []
    if payload.get("candidate_catalog") == "selected_stock_models" and isinstance(effective_config, dict):
        candidates = owned_qualified_stock_candidates(
            configured_state_dir(effective_config, create=False), candidates, trusted_public_keys=trusted_keys,
            hardware=hardware,
            preferred_version=(payload.get("qualified_recipe_version") if payload.get("role") != "preprocessing" else None),
            incompatible_recipes=incompatible_recipes,
        )
    if payload.get("candidate_catalog") == "selected_stock_models" and payload.get("role") == "preprocessing":
        if isinstance(effective_config, dict):
            from .recipe_preprocessing_publication import qualified_preprocessing_candidates
            from .state_paths import configured_state_dir
            candidates = qualified_preprocessing_candidates(
                configured_state_dir(effective_config, create=False), candidates, hardware,
                trusted_public_keys=trusted_keys, preferred_version=payload.get("qualified_recipe_version"),
                incompatible_recipes=incompatible_recipes,
            )
        elif payload.get("qualified_recipe_version") is not None:
            raise ValueError("recipe_qualified_version_state_unavailable")
    supplied_attempts = payload.get("attempted_experiment_ids", ())
    if config is None:
        persisted_attempts, persisted_attempts_loaded = _persisted_recipe_experiment_ids()
    else:
        persisted_attempts, persisted_attempts_loaded = _persisted_recipe_experiment_ids(config)
    if (isinstance(supplied_attempts, (list, tuple))
            and all(isinstance(item, str) and item.strip() for item in supplied_attempts)):
        attempted_experiment_ids = sorted(set(supplied_attempts) | set(persisted_attempts))
    else:
        attempted_experiment_ids = supplied_attempts
    signed_measurements = [
        candidate["qualified_measurement"] for candidate in candidates
        if isinstance(candidate.get("qualified_measurement"), dict)
    ] if payload.get("candidate_catalog") == "selected_stock_models" else []
    portable_config = config if config is not None else getattr(services_module.APP, "config", None)
    portable_trust = portable_config.get("recipe_discovery", {}) if isinstance(portable_config, dict) else {}
    portable_keys = portable_trust.get("trusted_public_keys", []) if isinstance(portable_trust, dict) else []
    result = build_recipe_discovery_plan(
        hardware=hardware, candidates=candidates,
        portable_recipe_bundles=payload.get("portable_recipe_bundles", ()),
        trusted_public_keys=tuple(key for key in portable_keys if isinstance(key, str))
                            if isinstance(portable_keys, list) else (),
        role=payload.get("role"), measurements=signed_measurements or payload.get("measurements", ()),
        trusted_measurements=bool(signed_measurements),
        benchmark_suite=payload.get("benchmark_suite"), benchmark_data=payload.get("benchmark_data"),
        priority=payload.get("priority", ("quality", "speed", "energy")),
        attempted_experiment_ids=attempted_experiment_ids,
        schedule_candidate_id=payload.get("schedule_candidate_id"),
    )
    if "embedding_comparison_plan" in payload:
        from .recipe_embedding_benchmark import attach_scheduled_embedding_comparison
        attach_scheduled_embedding_comparison(result, payload["embedding_comparison_plan"])
    if "preprocessing_campaign_plan" in payload:
        from .recipe_preprocessing_campaign import attach_scheduled_preprocessing_campaign
        attach_scheduled_preprocessing_campaign(result, payload["preprocessing_campaign_plan"])
    if incompatible_recipes and isinstance(result.get("fallback_guidance"), dict):
        from .recipe_preprocessing_publication import attach_incompatible_recipes
        attach_incompatible_recipes(result, incompatible_recipes)
    if "tuning_policy" in payload:
        from .recipe_autotuning import plan_discovery_tuning
        from .recipe_candidate_store import RecipeCandidateStore
        from .state_paths import configured_state_dir

        policy = payload["tuning_policy"]
        required = {"quality_floor", "maximum_quality_spread", "maximum_duration_ratio"}
        if not isinstance(policy, dict) or not required <= set(policy) or set(policy) - required - {"max_proposals", "priorities"}:
            raise ValueError("recipe_tuning_policy_invalid")
        effective_config = config if config is not None else getattr(services_module.APP, "config", None)
        if not isinstance(effective_config, dict):
            raise ValueError("recipe_tuning_state_unavailable")
        store = RecipeCandidateStore(configured_state_dir(effective_config, create=False))
        result.update(plan_discovery_tuning(store, result, policy))
    if payload.get("candidate_catalog") == "selected_stock_models":
        from .recipe_discovery_alternatives import plan_discovery_alternatives

        result["discovery_next_steps"] = plan_discovery_alternatives(
            result, candidates, local_model_paths=payload.get("local_model_paths"),
            preferred_model_ids=payload.get("preferred_model_ids", ()), model_config=effective_config,
        )
        # These declarations come only from the built-in content-pinned catalog,
        # not from a caller's candidate or qualification claim.
        result["catalog_sources"] = {
            "catalog": "selected_stock_models",
            "state": "source_declarations_only",
            "availability_verified": False,
            "activation_authorized": False,
            "external_distribution_allowed": False,
            "profiles": [
                {
                    "candidate_id": candidate["id"],
                    "artifact_set_sha256": candidate["artifact_set_sha256"],
                    "artifact_provenance": candidate["artifact_provenance"],
                    "runtime_identity": candidate.get("runtime_identity"),
                    "runtime_distribution_manifest": candidate["runtime_distribution_manifest"],
                }
                for candidate in candidates
            ],
        }
    from .recipe_experiment_scheduler import plan_recipe_discovery_experiments
    from .recipe_candidate_store import RecipeCandidateStore

    effective_config = config
    if effective_config is None:
        app = services_module.APP
        effective_config = getattr(app, "config", None) if app is not None else None
    store = None
    if isinstance(effective_config, dict):
        from .state_paths import configured_state_dir
        store = RecipeCandidateStore(configured_state_dir(effective_config, create=False))
    schedule_limit = payload.get("max_experiments")
    if schedule_limit is None:
        suite = payload.get("benchmark_suite")
        schedule_limit = suite.get("max_experiments", 8) if isinstance(suite, dict) else 8
    result["experiment_schedule_plan"] = plan_recipe_discovery_experiments(
        store, result, max_experiments=schedule_limit, candidate_id=payload.get("schedule_candidate_id"),
    )
    result["hardware_evidence"] = {
        "source": "local_detection" if detected_hardware is not None else "caller_supplied",
        "verified_physical_device": False,
        "snapshot": hardware,
    }
    result["attempt_history"] = {
        "source": ("caller_and_local_store" if payload.get("attempted_experiment_ids") and persisted_attempts
                   else "caller_supplied" if payload.get("attempted_experiment_ids")
                   else "local_store" if persisted_attempts else "none"),
        "verified_receipts": False,
        "persistent": bool(persisted_attempts),
        "store_read_succeeded": persisted_attempts_loaded,
        "stored_id_count": len(persisted_attempts),
    }
    return result


def build_recipe_experiment_response(payload: Any) -> dict[str, Any]:
    """Persist or read experiment records without executing or authenticating them."""
    if not isinstance(payload, dict):
        raise ValueError("recipe experiment payload must be an object")
    action = payload.get("action")
    if action == "experiment_plan":
        experiments = payload.get("experiments")
        if not isinstance(experiments, list):
            raise ValueError("recipe experiment schedule is required")
        from .recipe_candidate_store import RecipeCandidateStore
        from .recipe_experiment_scheduler import plan_recipe_experiment_schedule
        from .state_paths import configured_state_dir

        state_dir = configured_state_dir(services_module.APP.config, create=False)
        return {
            "success": True,
            "schedule": plan_recipe_experiment_schedule(
                RecipeCandidateStore(state_dir), experiments,
                max_experiments=payload.get("max_experiments", 8),
            ),
        }
    if action == "experiment_inspect":
        candidate, spec = payload.get("candidate"), payload.get("spec")
        if not isinstance(candidate, dict) or not isinstance(spec, dict):
            raise ValueError("recipe experiment candidate and spec are required")
        from .recipe_task_qualification_adapter import inspect_task_qualification_for_recipe
        return {
            "success": True,
            "inspection": inspect_task_qualification_for_recipe(
                candidate, spec, payload.get("run"), payload.get("qualification"),
                run_artifact_id=payload.get("run_artifact_id"),
            ),
        }
    if action not in {"record", "get"}:
        raise ValueError("recipe experiment action must be record or get")
    from .recipe_candidate_store import RecipeCandidateStore
    from .state_paths import configured_state_dir

    state_dir = configured_state_dir(services_module.APP.config, create=False)
    store = RecipeCandidateStore(state_dir)
    if action == "record":
        candidate, spec = payload.get("candidate"), payload.get("spec")
        if not isinstance(candidate, dict) or not isinstance(spec, dict):
            raise ValueError("recipe experiment candidate and spec are required")
        record = store.record_experiment(candidate, spec, outcome=payload.get("outcome"))
        return {
            "success": True,
            "experiment": record,
            "execution": {"performed": False, "activation_performed": False},
        }
    experiment_id = payload.get("experiment_id")
    if not isinstance(experiment_id, str):
        raise ValueError("recipe experiment id is required")
    return {"success": True, "experiment": store.find_experiment(experiment_id)}


def _post_needs_recovery_claim(path: str, payload: Any) -> bool:
    if path in _READ_ONLY_POST_WITHOUT_JOURNAL:
        return False
    if isinstance(payload, services_module.Mapping):
        action = str(payload.get("action", "")).strip().lower()
        if path == "/api/work-orders" and action in {"status", "wait", "get", "inventory"}:
            return False
        if path == "/api/async-jobs" and action in {"status", "wait", "result", "inventory"}:
            return False
        if path == "/api/agent-state/incidents" and action == "find":
            return False
        if path == "/api/agent-state/tasks" and action in {"get", "list"}:
            return False
        if path == "/api/agent-state/memory" and action in {"get", "find", "relation_find", "find_relations", "relation_traverse", "traverse_graph"}:
            return False
    return True


def attach_project_business_logic_draft(
    root: str, query: str, result: dict[str, Any], preprocessor: Any, *, limit: int = 4,
) -> dict[str, Any]:
    """Attach only a current, source-verified project draft to broad queries."""
    if (
        result.get("success") is not True
        or result.get("query_mode") != "business_logic_overview"
        or preprocessor is None
    ):
        return result
    try:
        from .business_logic_commands import business_logic_command

        command = business_logic_command(query)
        if command and command[0] in {"sql_graph", "python_graph", "javascript_graph", "csharp_graph", "rust_graph", "go_graph", "php_graph"}:
            kind = command[0].removesuffix("_graph")
            query_prefix = f"business logic {kind} " + ("graph" if kind == "sql" else "calls")
            offset, expected = command[1]
            if kind == "sql":
                graph = preprocessor.project_business_logic_sql_graph(root)
            elif kind == "python":
                graph = preprocessor.project_business_logic_python_graph(root)
            elif kind == "javascript":
                graph = preprocessor.project_business_logic_javascript_graph(root)
            elif kind == "csharp":
                graph = preprocessor.project_business_logic_csharp_graph(root)
            elif kind == "rust":
                graph = preprocessor.project_business_logic_rust_graph(root)
            elif kind == "php":
                graph = preprocessor.project_business_logic_php_graph(root)
            else:
                graph = preprocessor.project_business_logic_go_graph(root)
            status, revision = graph.get("status"), graph.get("revision")
            if status != "available":
                result["business_logic_draft"] = {"status": status, "generation_method": f"{kind}_graph_unavailable"}
                return result
            if expected and expected != revision:
                result["business_logic_draft"] = {"status": "catalog_changed", "restart_query": query_prefix}
                return result
            relationships = graph["relationships"]
            if offset and offset >= len(relationships):
                result["business_logic_draft"] = {"status": "catalog_changed", "restart_query": query_prefix}
                return result
            draft = {"status": "source_candidates", "generation_method": "source_candidates",
                     "epistemic_class": "source_observation", "freshness": "matching_sources",
                     f"{kind}_graph": {"scanned_files": graph["scanned_files"],
                                       **({"unparsed_files": graph["unparsed_files"]}
                                          if "unparsed_files" in graph else {})},
                     "relationships": relationships, "evidence": graph["evidence"],
                     "summary": "", "summary_evidence_ids": [], "rules": [], "processes": [], "entities": []}
            page = _limit_business_logic_draft(draft, limit, offset=offset)
            count = len(page["relationships"])
            page["claim_page"] = {"offset": offset, "count": count, "total": len(relationships), "revision": revision}
            if offset:
                page["previous_query"] = f"{query_prefix} page {max(0, offset - max(1, count))} {revision}"
            if count and offset + count < len(relationships):
                page["next_query"] = f"{query_prefix} page {offset + count} {revision}"
            result["business_logic_draft"] = page
            return result
        if command and command[0] == "search":
            result["business_logic_search"] = preprocessor.search_project_business_logic(root, command[1], limit)
            return result
        if command and command[0] == "search_page":
            offset, revision, terms = command[1]
            result["business_logic_search"] = preprocessor.search_project_business_logic(
                root, terms, limit, offset=offset, expected_revision=revision,
            )
            return result
        if command and command[0] in {"page", "scenario_links", "source_claims"}:
            claim_offset, expected_draft = 0, None
            if command[0] == "source_claims":
                page_number, claim_offset, expected_revision, expected_draft = command[1]
                batch, offset = 0, 0
            elif command[0] == "scenario_links":
                page_number, batch, offset, expected_revision = command[1]
            else:
                page_number, expected_revision = command[1]
                batch, offset = 0, 0
            context = preprocessor.project_business_logic_source_page(root, page_number, expected_revision)
            if not isinstance(context, dict):
                return result
            result["business_logic_source_page"] = {
                key: context.get(key) for key in (
                    "status", "page", "total_files", "path", "next_page", "catalog_revision", "restart_query",
                )
            }
            page_draft = context.get("business_logic")
            if isinstance(page_draft, dict) and page_draft.get("epistemic_class") == "llm_draft":
                from .preprocess_cards import _refresh_project_business_logic_freshness

                fresh_page_draft = _refresh_project_business_logic_freshness(root, page_draft)
                if fresh_page_draft is not None:
                    draft_revision = _business_logic_draft_revision(fresh_page_draft)
                    if expected_draft is not None and expected_draft != draft_revision:
                        result["business_logic_source_page"]["status"] = "draft_changed"
                        result["business_logic_source_page"]["restart_query"] = (
                            f"business logic source page {page_number} {context['catalog_revision']}"
                        )
                        return result
                    projection = _limit_business_logic_draft(
                        fresh_page_draft, limit, offset=claim_offset, revision=draft_revision,
                    )
                    catalog = context.get("catalog_revision")
                    if not isinstance(catalog, str) or not catalog:
                        result["business_logic_source_page"]["status"] = "catalog_unavailable"
                        return result
                    projection["claim_page"].update(source_page=page_number, catalog_revision=catalog)
                    for direction in ("next_query", "previous_query"):
                        navigation = projection.get(direction)
                        if navigation:
                            position = int(navigation.split()[4])
                            projection[direction] = (
                                f"business logic source claims {page_number} {position} {catalog} {draft_revision}"
                            )
                    result["business_logic_source_page"]["business_logic"] = projection
            if command[0] != "source_claims" and str(context.get("path", "")).lower().endswith(".feature"):
                links = preprocessor.project_business_scenario_links(root, context, batch, offset, expected_revision)
                position = links.pop("next_position", None)
                if position is not None:
                    links["next_query"] = (
                        f"business logic scenario links {page_number} {position[0]} {position[1]} "
                        f"{context['catalog_revision']}"
                    )
                result["business_logic_source_page"]["scenario_links"] = links
            return result
        else:
            context = preprocessor.project_business_logic_draft(root)
        if not isinstance(context, dict):
            return result
        if isinstance(context.get("status"), str):
            result["business_logic_status"] = context["status"]
        if context.get("success") is not True:
            return result
        draft = context.get("business_logic")
        if not isinstance(draft, dict) or draft.get("epistemic_class") != "llm_draft":
            return result
        from .preprocess_cards import _refresh_project_business_logic_freshness

        fresh_draft = _refresh_project_business_logic_freshness(root, draft)
    except (OSError, TypeError, ValueError):
        # The declaration query remains available if optional preprocessing
        # context or its filesystem freshness check cannot be read.
        return result
    if fresh_draft is not None:
        revision = _business_logic_draft_revision(fresh_draft)
        if command and command[0] == "draft_page":
            offset, expected_revision = command[1]
            if expected_revision != revision:
                result["business_logic_draft"] = {
                    "status": "catalog_changed",
                    "restart_query": "business logic",
                    "claim_page": {"offset": offset, "revision": expected_revision},
                }
                return result
            claim_total = sum(
                len(fresh_draft.get(group, [])) if isinstance(fresh_draft.get(group), list) else 0
                for group in _business_logic_page_groups(fresh_draft)
            )
            if offset >= claim_total:
                result["business_logic_draft"] = {
                    "status": "catalog_changed", "restart_query": "business logic",
                    "claim_page": {"offset": offset, "total": claim_total, "revision": revision},
                }
                return result
            result["business_logic_draft"] = _limit_business_logic_draft(
                fresh_draft, limit, offset=offset, revision=revision,
            )
        else:
            result["business_logic_draft"] = _limit_business_logic_draft(
                fresh_draft, limit, revision=revision,
            )
    return result


def _business_logic_draft_revision(draft: dict[str, Any]) -> str:
    import hashlib
    import json

    payload = json.dumps(draft, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _business_logic_page_groups(draft: dict[str, Any]) -> tuple[str, ...]:
    groups = ("rules", "processes", "entities", "relationships")
    # Test observations are intentionally never promoted to rules. When there
    # is no synthesis, the fresh evidence itself is the navigable result.
    if (not any(draft.get(key) for key in groups)
            and isinstance(draft.get("evidence"), list) and draft["evidence"]):
        return (*groups, "evidence")
    return groups


def _limit_business_logic_draft(
    draft: dict[str, Any], limit: int, *, offset: int = 0, revision: str | None = None,
) -> dict[str, Any]:
    """Keep an overview small while preserving every retained claim's citations."""
    import copy
    import json

    max_claims = max(1, min(limit if type(limit) is int else 4, 8))
    offset = max(0, offset if type(offset) is int else 0)
    groups = _business_logic_page_groups(draft)
    original_counts = {
        group: len(draft.get(group, [])) if isinstance(draft.get(group), list) else 0
        for group in groups
    }
    remaining = max_claims
    skipped = offset
    selected_by_group: dict[str, list[Any]] = {}
    for group in groups:
        items = draft.get(group, [])
        if not isinstance(items, list):
            selected_by_group[group] = []
            continue
        start = min(skipped, len(items))
        skipped -= start
        selected = items[start:start + remaining]
        selected_by_group[group] = selected
        remaining -= len(selected)

    total_claims = sum(original_counts.values())

    def add_navigation(page: dict[str, Any], count: int) -> None:
        skipped_claim = count == 0 and offset < total_claims
        if skipped_claim:
            page["projection_status"] = "claim_too_large"
        if revision is None:
            return
        page["claim_page"] = {
            "offset": offset, "count": count, "total": total_claims, "revision": revision,
        }
        if "evidence" in groups:
            page["claim_page"]["kind"] = "observations"
        if offset > 0:
            page["previous_query"] = f"business logic draft page {max(0, offset - max_claims)} {revision}"
        next_offset = offset + count
        if skipped_claim:
            # Only the first claim is known not to fit on its own.
            page["claim_page"]["skipped"] = 1
            next_offset += 1
        if next_offset < total_claims:
            page["next_query"] = f"business logic draft page {next_offset} {revision}"

    excluded = {*groups, "evidence", "claim_page", "next_query", "previous_query",
                "projection_status", "omitted_counts", "summary_omitted"}
    metadata = copy.deepcopy({key: value for key, value in draft.items() if key not in excluded})

    def build_projection(include_summary: bool) -> dict[str, Any]:
        bounded = metadata.copy()
        used_evidence_ids: set[str] = set()
        for group, selected in selected_by_group.items():
            bounded[group] = copy.deepcopy(selected)
            for item in selected:
                if isinstance(item, dict) and isinstance(item.get("evidence_ids"), list):
                    used_evidence_ids.update(value for value in item["evidence_ids"] if isinstance(value, str))
        summary_ids = draft.get("summary_evidence_ids", []) if include_summary and offset == 0 else []
        if "evidence" in groups and isinstance(summary_ids, list):
            visible_ids = {item.get("id") for item in selected_by_group["evidence"]
                           if isinstance(item, dict) and isinstance(item.get("id"), str)}
            if any(isinstance(value, str) and value not in visible_ids for value in summary_ids):
                include_summary = False
                summary_ids = []
        if isinstance(summary_ids, list):
            used_evidence_ids.update(value for value in summary_ids if isinstance(value, str))
        if not include_summary or offset > 0:
            bounded["summary"] = ""
            bounded["summary_evidence_ids"] = []
            if offset == 0 and draft.get("summary"):
                bounded["summary_omitted"] = True
                bounded["response_truncated"] = True
        evidence = draft.get("evidence", [])
        if "evidence" not in groups:
            bounded["evidence"] = [
                item for item in evidence
                if isinstance(item, dict) and item.get("id") in used_evidence_ids
            ] if isinstance(evidence, list) else []
        omitted = {group: count - len(bounded[group]) for group, count in original_counts.items()
                   if count > len(bounded[group])}
        claim_count = sum(len(items) for items in selected_by_group.values())
        add_navigation(bounded, claim_count)
        if omitted:
            bounded["response_truncated"] = True
            bounded["omitted_counts"] = omitted
        return bounded

    def fits(page: dict[str, Any]) -> bool:
        return len(json.dumps(page, ensure_ascii=False, separators=(",", ":"))) <= 12_000

    reduced_metadata = False
    while True:
        bounded = build_projection(True)
        if fits(bounded):
            break
        # Try the same claims without the optional overview before dropping
        # anything from the page. Recompute the citation set in either case.
        if offset == 0 and (draft.get("summary") or draft.get("summary_evidence_ids")):
            bounded = build_projection(False)
            if fits(bounded):
                break
        # A large diagnostics block must not turn a readable claim into a gap.
        if not reduced_metadata and sum(map(len, selected_by_group.values())) <= 1:
            reduced_metadata = True
            metadata = {
                key: metadata[key] for key in (
                    "epistemic_class", "status", "freshness", "summary", "summary_evidence_ids",
                    "generation_method", "synthesis_pending",
                ) if key in metadata
            }
            if isinstance(draft.get("synthesis_error"), str):
                metadata["synthesis_error"] = "synthesis_failed"
            for key in ("coverage", "source_scan", "page_scan"):
                if isinstance(draft.get(key), dict):
                    metadata[key] = {
                        field: value for field, value in draft[key].items()
                        if isinstance(value, (int, float, bool))
                        or (field == "status" and isinstance(value, str) and len(value) <= 128)
                        or (field == "last_failure_code" and value in {
                            "not_authorized", "not_shared", "uninitialized", "changed",
                            "source_unavailable", "source_changed", "source_read_error", "writer_unavailable",
                            "writer_conflict", "writer_invalid_record", "writer_io_error",
                            "analysis_limited", "unexpected_publication_outcome",
                        })
                    }
            metadata.update(metadata_omitted=True, response_truncated=True)
            continue
        last_group = next((group for group in reversed(groups) if selected_by_group[group]), None)
        if last_group is not None:
            selected_by_group[last_group].pop()
        else:
            # Keep a small navigable status object if one claim and its sources
            # cannot fit the response envelope intact.
            bounded = {
                key: copy.deepcopy(draft[key]) for key in ("epistemic_class", "status", "freshness")
                if key in draft and isinstance(draft[key], (str, int, float, bool, type(None)))
                and len(str(draft[key])) <= 256
            }
            bounded.update({
                group: [] for group in groups
            })
            bounded.update({
                "summary": "", "summary_evidence_ids": [], "evidence": [],
                "response_truncated": True,
                "omitted_counts": original_counts,
            })
            add_navigation(bounded, 0)
            break
    return bounded


class HTTPPostRoutesMixin:
    def _handle_post_opencode_gateway(self, payload: Any) -> None:
        """Run OpenAI chat requests only through Hub policy and scheduler."""
        from .opencode_gateway import normalize_opencode_model_id, openai_sse, to_openai_completion, to_ollama_chat

        app = services_module.APP
        repository_root = None
        root_bound_at = None
        if isinstance(payload, dict) and "root" in payload:
            payload = dict(payload)
            root_payload = {"root": payload.pop("root")}
            if not self._bind_repository_root_payload(root_payload):
                return
            repository_root = root_payload["root"]
            root_bound_at = services_module.time.time()
        configured = app.config.get("models", {}) if isinstance(app.config, dict) else {}
        from .model_retirement import is_retired_model_on_host
        from .model_tiers import OPEN_CODE_MODEL_ROLE_KEYS
        role_keys = OPEN_CODE_MODEL_ROLE_KEYS
        configured_models = {
            value.strip() for key, value in configured.items()
            if key in role_keys and isinstance(value, str) and value.strip() and not is_retired_model_on_host(value)
        } if isinstance(configured, dict) else set()
        auto_model_route = isinstance(payload, dict) and normalize_opencode_model_id(payload.get("model")) == "auto"
        selected_model = normalize_opencode_model_id(payload.get("model")) if isinstance(payload, dict) else None
        if isinstance(selected_model, str) and is_retired_model_on_host(selected_model):
            self._send(409, {"success": False, "error_code": "model_retired_on_host", "terminal": True,
                             "retryable": False, "operation_not_started": True}); return
        from .router import ModelRouter
        auto_model = ModelRouter(app.config).model_for_role("opencode")
        if auto_model not in configured_models:
            auto_model = None
        if auto_model_route and auto_model is None:
            self._send(503, {"success": False, "error": "OpenCode auto model route is not configured", "terminal": True, "retryable": False})
            return
        chat_payload = payload
        if auto_model_route and isinstance(payload, dict) and repository_root:
            chat_payload = {**payload, "root": repository_root}
        try:
            from .model_policy import explicit_basalt_context_limit
            selected = normalize_opencode_model_id(chat_payload.get("model")) if isinstance(chat_payload, dict) else None
            native_output_ceiling = (explicit_basalt_context_limit(app.runtime, selected, None)
                                     if isinstance(selected, str) and selected in configured_models else None)
            request, wants_stream = to_ollama_chat(
                chat_payload, configured_models, auto_model=auto_model, native_output_ceiling=native_output_ceiling,
            )
        except (TypeError, ValueError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
            return
        try:
            installed_models = set(str(value) for value in app.runtime.installed_models())
            if auto_model_route and request["model"] not in installed_models:
                # Role names do not establish model compatibility. Use the same
                # explicit fallback policy as other service requests.
                fallback_reader = getattr(app.services, "_fallback_models", None)
                candidates = fallback_reader(request["model"]) if callable(fallback_reader) else []
                available_baseline = next((candidate for candidate in candidates
                                           if candidate in installed_models), None)
                if available_baseline is not None:
                    request["model"] = available_baseline
            if request["model"] not in installed_models:
                self._send(400, {"success": False, "error": "model is not installed locally", "terminal": True, "retryable": False})
                return
        except Exception:
            self._send(503, {"success": False, "error": "local model inventory unavailable", "terminal": True, "retryable": False})
            return
        try:
            def run_proxy(_payload: dict[str, Any], *, cancel_event: Any = None) -> dict[str, Any]:
                return app.services.proxy_request(
                    "/api/chat", request, source="proxy:opencode",
                    repository_root=repository_root,
                    **({"repository_evidence_ids": chat_payload["evidence_ids"]}
                       if auto_model_route and "evidence_ids" in chat_payload else {}),
                    model_route_requested=auto_model_route,
                    cancel_event=cancel_event,
                )

            connection = (
                getattr(self, "connection", None)
                if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1"
                else None
            )
            if connection is not None:
                result = services_module._invoke_cancellable_request(
                    services_module._ACTIVE_DELEGATES, run_proxy, {}, connection=connection,
                )
            else:
                result = run_proxy({})
            if isinstance(result, dict) and result.get("error") and result.get("done") is not True:
                error = result.get("error")
                response = {
                    "success": False,
                    "error": error[:240] if isinstance(error, str) else "Hub inference failed",
                    "error_code": str(result.get("error_code", "hub_inference_error"))[:80],
                    "terminal": True,
                    "retryable": bool(result.get("retryable", False)),
                }
                if result.get("operation_not_started") is True:
                    response["operation_not_started"] = True
                admission = result.get("admission")
                if isinstance(admission, dict):
                    safe_fields = {"state", "reason", "retryable", "vram_available_bytes",
                                   "vram_incremental_required_bytes", "queue_wait_ms"}
                    response["admission"] = {key: admission[key] for key in safe_fields if key in admission}
                self._send(400 if result.get("error_code") == "context_budget_exceeded" else 503, response)
                return
            completion = to_openai_completion(result, request_id=f"chatcmpl-{uuid4().hex}")
        except (TypeError, ValueError) as exc:
            self._send(502, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
            return
        except Exception:
            self._send(502, {"success": False, "error": "Hub inference failed", "terminal": True, "retryable": False})
            return
        # A successful bounded gateway call is already associated with this root.
        # Do not inspect messages or add transport, work, a prompt change or a receipt.
        if repository_root is not None and root_bound_at is not None:
            publish = getattr(getattr(app, "preprocessor", None), "note_bound_workspace_focus", None)
            if callable(publish):
                try:
                    publish(repository_root, root_bound_at)
                except Exception:
                    pass  # An optional scheduling hint never changes a valid response.
        if wants_stream:
            stream_options = payload.get("stream_options", {}) if isinstance(payload, dict) else {}
            body = b"".join(openai_sse(completion, include_usage=stream_options.get("include_usage") is True))
            self._send(200, completion, raw_body=body, content_type="text/event-stream; charset=utf-8",
                       headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        else:
            self._send(200, completion)

    def do_POST(self) -> None:
        path = services_module.urlparse(self.path).path
        post_route_ids = services_module.select_http_routes("POST", path)
        if not post_route_ids:
            # Rejected routes never accept a body. Waiting for one lets a peer
            # occupy a handler without reaching an authorized operation.
            self.close_connection = True
            self._send(404, {
                "success": False,
                "error": "route not found",
                "terminal": True,
                "retryable": False,
            })
            return
        self._handler_execution_started = services_module.time.perf_counter()
        if services_module.APP is None:
            self._send(503, {"success": False, "error": "hub starting up; please retry", "status_code": 503, "retryable": True})
            return
        if not self._require_authorized():
            if services_module.os.name == "nt":
                self._close_rejected_post()
            return
        if path == "/api/updates":
            self._handle_desktop_updates(mutate=True)
            return
        if path == "/api/managed-updates":
            self._handle_managed_updates(mutate=True)
            return
        early_mode_rejection = None
        if path != "/api/context/pack":
            early_mode_rejection = services_module._http_mode_gate_error("POST", path)
        if early_mode_rejection is not None and early_mode_rejection.get("mode") in {"maintenance", "preprocessing"}:
            status = 423 if early_mode_rejection.get("error_code") == "operational_mode_blocked" else 503
            self._send(status, early_mode_rejection)
            if services_module.os.name == "nt":
                self._close_rejected_post()
            return
        self._begin_trace(path)
        if getattr(services_module.APP, "recovery", None) is not None:
            try:
                request_id = services_module.RecoveryJournal.validate_request_id(self._ensure_trace_request_id())
            except (TypeError, ValueError) as exc:
                self._journal_finished = True
                self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
                return
            self._trace_request_id = request_id
        if path == "/api/admin/mode":
            self._handle_admin_mode_post(path)
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if path == "/api/bundle/import":
            mode_rejection = services_module._http_mode_gate_error("POST", path)
            if mode_rejection is not None:
                self._send(503, mode_rejection)
                return
            if content_type not in {"application/zip", "application/octet-stream"}:
                self._send(415, {"success": False, "error": "bundle import requires raw ZIP content"}); return
            try:
                limit = max(1024, int(services_module.APP.config.get("bundles", {}).get("max_bundle_bytes", 128 * 1024 * 1024)))
                raw_bundle = self._read_body(limit=limit)
                query = services_module.parse_qs(services_module.urlparse(self.path).query)
                target_root = (query.get("target_root") or [None])[0]
                if not self._claim_recovery(path, {
                    "bundle_sha256": services_module.hashlib.sha256(raw_bundle).hexdigest(),
                    "target_root": target_root,
                }):
                    return
                self._send(200, services_module.APP.import_bundle(raw_bundle, target_root)); return
            except services_module.RequestBodyError as exc:
                self._send(exc.status, {"success": False, "error": str(exc)}); return
            except Exception:
                self._send(500, {
                    "success": False,
                    "error": "bundle import failed; outcome may be partial",
                    "outcome_unknown": True,
                    "terminal": True,
                    "retryable": False,
                }); return
        try:
            payload = self._read_json()
            self._validate_payload(path, payload)
            self._agent_response_profile = (
                payload.get("response_profile", "")
                if isinstance(payload, dict) and isinstance(payload.get("response_profile", ""), str)
                else ""
            )
            if isinstance(payload, dict) and "root" in payload and payload["root"]:
                self._request_root = str(payload["root"])
        except services_module.RequestBodyError as exc:
            self._send(exc.status, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        if (
            not services_module.detailed_diagnostics_enabled(getattr(services_module.APP, "config", {}), store=getattr(services_module.APP, "debug_traces", None))
            and services_module.diagnostic_http_operation("POST", path, payload)
        ):
            self._send(409, services_module.diagnostics_disabled_response())
            return
        if path == "/api/work-orders" and isinstance(payload, services_module.Mapping) and "request_id" in payload:
            supplied_request_id = payload.get("request_id")
            journal_request_id = str(getattr(self, "_trace_request_id", ""))
            if supplied_request_id != journal_request_id:
                self._send(400, {
                    "success": False,
                    "error": "body request_id conflicts with X-LocalAI-Request-ID",
                    "terminal": True,
                    "retryable": False,
                }); return
        mode_rejection = services_module._http_mode_gate_error("POST", path, payload)
        if mode_rejection is not None:
            status = (
                503
                if path == "/api/context/pack"
                else 423 if mode_rejection.get("error_code") == "operational_mode_blocked" else 503
            )
            self._send(status, mode_rejection)
            return
        hardware_rejection = services_module._http_hardware_capability_error(
            path, payload if isinstance(payload, services_module.Mapping) else None,
            getattr(services_module.APP, "config", {}),
        )
        if hardware_rejection is not None:
            self._send(int(hardware_rejection.get("status_code", 403)), hardware_rejection)
            return
        allowed_agent_state_post = {
            "/api/agent-state/memory",
            "/api/agent-state/tasks",
            "/api/agent-state/verification",
            "/api/agent-state/context",
            "/api/agent-state/events/delta",
            "/api/agent-state/blackboard",
            "/api/agent-state/incidents",
            "/api/agent-state/cleanup",
            "/api/agent-state/swarm/dispatch",
            "/api/agent-state/swarm/step",
            "/api/agent-state/swarm/cancel",
        }
        # Learning candidates are global operator state, not repository-scoped
        # task state. Keep the route behind normal authenticated POST access,
        # then reject direct/unbound dispatch before touching the store.
        if path == "/api/agent-state/learning" and getattr(self, "_authorization_actor", "unrecognized") == "unrecognized":
            self._send(403, {"success": False, "error": "learning route requires authenticated operator scope", "terminal": True, "retryable": False}); return
        if path == "/api/agent-state/cleanup" and getattr(self, "_authorization_actor", "unrecognized") == "unrecognized":
            self._send(403, {"success": False, "error": "cleanup route requires authenticated operator scope", "terminal": True, "retryable": False}); return
        if path == "/api/agent-state/tasks" and payload.get("action") in {"projection_restore", "projection_restore_batch"} and getattr(self, "_authorization_actor", "unrecognized") == "unrecognized":
            self._send(403, {"success": False, "error": "projection restore requires authenticated operator scope", "terminal": True, "retryable": False}); return
        if path.startswith("/api/agent-state/") and path not in allowed_agent_state_post and path != "/api/agent-state/learning":
            self._send(403, {"success": False, "error": "agent_state route has no root-scoped access contract", "terminal": True, "retryable": False}); return
        if path == "/api/agent-state/memory" and not self._bind_memory_payload(payload):
            return
        if path == "/api/agent-state/tasks" and not self._bind_task_payload(payload):
            return
        if path == "/api/agent-state/verification" and not self._bind_task_payload(payload):
            return
        if path == "/api/agent-state/verification" and payload.get("action") == "project_command":
            request_id = self.headers.get("X-LocalAI-Request-ID", "")
            if not isinstance(request_id, str) or not services_module.re.fullmatch(r"[0-9a-f]{32}", request_id):
                self._send(400, {"success": False, "error": "project_command requires a 32-character request id", "terminal": True, "retryable": False}); return
            recovery = getattr(services_module.APP, "recovery", None)
            if not isinstance(recovery, services_module.RecoveryJournal):
                self._send(503, {"success": False, "error_code": "request_journal_unavailable", "terminal": True, "retryable": False}); return
        if path == "/api/agent-state/incidents" and not self._bind_incident_payload(payload):
            return
        if path in {
            "/api/agent-state/swarm/dispatch",
            "/api/agent-state/swarm/step",
            "/api/agent-state/swarm/cancel",
        } and not self._bind_swarm_payload(payload):
            return
        if path in {
            "/api/code/ast_rename",
            "/api/code/batch_replace",
        } and not self._bind_repository_root_payload(payload):
            return
        if path == "/api/repo/cross_repo_contract" and not self._bind_multi_repository_payload(payload, cross_repo_contract=True):
            return
        if path in {"/api/cross_project_graph", "/api/cross_project_symbols", "/api/cross_project_impact"} and not self._bind_multi_repository_payload(payload):
            return
        root_scoped_repo_paths = {
            "/api/git/status", "/api/git/diff", "/api/git/history_search",
            "/api/delegate/repo", "/api/solve/repo",
            "/api/repo/state", "/api/repo/hotspots",
            "/api/repo/generate_tests_for_diff",
            "/api/generate_tests_for_diff", "/api/repo/affected_tests",
            "/api/repo/topology", "/api/test_matrix",
            "/api/security_audit", "/api/code-intelligence/query",
            "/api/code-intelligence/reset", "/api/repo/dead_code",
            "/api/symbol_callgraph",
            "/api/repo/call_graph_diff", "/api/bundle/export",
            "/api/reachability_dead_code", "/api/mutation_test",
            "/api/type_stubs", "/api/synthesize_rules",
            "/api/code_invariants", "/api/generate_dataset", "/api/callers",
            "/api/secret_scan", "/api/schema_inspect", "/api/explain_query",
            "/api/env_compat", "/api/worktree_lease", "/api/worktree_release",
            "/api/worktree_prune", "/api/lint_fix",
            "/api/rag/index", "/api/rag/search", "/api/rag/docset/index",
            "/api/rag/ingest_document", "/api/rag/ingest_diagram",
        }
        # These legacy root-taking routes also default to the server's cwd.
        # Bind the actual default before invoking any filesystem operation.
        if path in {"/api/audit_dependencies", "/api/refactor_impact", "/api/resolve_imports",
                    "/api/search", "/api/evidence/verify"}:
            if "root" not in payload:
                payload["root"] = os.getcwd()
            if not self._bind_repository_root_payload(payload):
                return
        if path in HTTP_DELIVERY_ACTIONS and path not in root_scoped_repo_paths:
            from .repository_scope import RepositoryScopeError, authorize_async_repository_payload
            if not self._reject_identity_fields(payload):
                return
            try:
                bound = authorize_async_repository_payload(services_module.APP.config, HTTP_DELIVERY_ACTIONS[path], payload)
            except RepositoryScopeError as exc:
                self._send(exc.status_code, {"success": False, "error": str(exc), "error_code": exc.code,
                                             "terminal": True, "retryable": False})
                return
            payload.update(bound)
            if bound.get("root"):
                self._authorization_root = bound["root"]
        if path == "/api/async-jobs" and str(payload.get("action", "")).strip().lower() == "submit":
            from .repository_scope import RepositoryScopeError, authorize_async_repository_payload
            if not self._reject_identity_fields(payload):
                return
            try:
                bound = authorize_async_repository_payload(services_module.APP.config,
                    str(payload.get("job_action", "reason")).strip().lower(), payload)
            except RepositoryScopeError as exc:
                self._send(exc.status_code, {"success": False, "error": str(exc), "error_code": exc.code,
                                             "terminal": True, "retryable": False})
                return
            payload.update(bound)
            if bound.get("root"):
                self._authorization_root = bound["root"]
        if path == "/api/async-jobs" and str(payload.get("action", "")).strip().lower() in {
            "status", "wait", "result", "cancel", "retry", "inventory"
        }:
            from .repository_scope import RepositoryScopeError, authorized_repository_root
            action = str(payload["action"]).strip().lower()
            try:
                if action in {"inventory", "retry"}:
                    payload["root"] = authorized_repository_root(services_module.APP.config, payload.get("root"))
                if action != "inventory":
                    check = getattr(services_module.APP.async_jobs, "authorize_job_repository_access", None)
                    if not callable(check):
                        raise RepositoryScopeError("job scope is unavailable", "job_scope_unknown", 503)
                    check(str(payload.get("job_id", "")).strip())
            except RepositoryScopeError as exc:
                self._send(exc.status_code, {"success": False, "error": str(exc), "error_code": exc.code,
                                             "terminal": True, "retryable": False})
                return
        if path == "/api/query/expand" and payload.get("root", "") != "" and not self._bind_repository_root_payload(payload):
            return
        if path == "/api/task/speculative_draft" and payload.get("root", "") != "" and not self._bind_repository_root_payload(payload):
            return
        if (
            path in root_scoped_repo_paths
            or path.startswith("/api/coord/plan_")
            or path.startswith("/api/coord/worktree_")
            or (path.startswith("/api/repo/") and path not in {"/api/repo/cross_repo_contract"})
            or path.startswith("/api/code/")
        ) and not self._bind_repository_root_payload(payload):
            return
        if path == "/api/agent-state/verification":
            action = payload.get("action", "")
            if action in {"receipt", "completion", "project_command", "critic_review"}:
                receipt = payload.get("receipt") if isinstance(payload.get("receipt"), dict) else {}
                request_task_id = str(payload.get("task_id", "") or "").strip()
                receipt_task_id = str(receipt.get("task_id", "") or "").strip()
                if action == "receipt" and request_task_id and receipt_task_id and request_task_id != receipt_task_id:
                    self._send(404, {"success": False, "error": "task not found", "terminal": True, "retryable": False})
                    return
                scoped_task_id = receipt_task_id or request_task_id
                if scoped_task_id and not self._require_scoped_task(scoped_task_id):
                    return
        if path == "/api/agent-state/context" and not self._bind_context_payload(payload):
            return
        if path == "/api/agent-state/events/delta" and not self._bind_task_event_payload(payload):
            return
        if path == "/api/agent-state/blackboard" and not self._bind_task_board_payload(payload):
            return
        if path.startswith("/api/memory/") and not self._bind_workspace_memory_payload(path, payload):
            return
        # Telemetry is best effort by default. Honor an explicitly supplied
        # idempotency key when the caller requests replay protection.
        if (path == "/api/telemetry/tool-accounting" and self.headers.get("X-LocalAI-Request-ID")
                and not self._claim_recovery(path, payload)):
            return
        if self._handle_telemetry_post(path, payload):
            return
        transient = transient_request(path, payload) and (
            not self.headers.get("X-LocalAI-Request-ID")
            or self.headers.get("X-LocalAI-Transient-Request") == "1"
        )
        if not transient and _post_needs_recovery_claim(path, payload) and not self._claim_recovery(path, payload):
            return
        self._request_evaluation = payload.get("evaluation")
        trace_store = getattr(services_module.APP, "debug_traces", None)
        api_trace_id = str(getattr(self, "_debug_trace_id", "") or "")
        if trace_store is not None and api_trace_id:
            try:
                trace_store.event(api_trace_id, "handler_started", {"action": path, "payload_keys": sorted(str(key) for key in payload)})
            except Exception:
                # Debug persistence is optional and must not strand a claimed request.
                pass
        try:
            if isinstance(payload, dict):
                async_response = self._async_delivery(path, payload)
                if async_response is not None:
                    status, response = async_response
                    self._send(status, response)
                    return
            post_handler_name = services_module.select_post_handler(post_route_ids)
            if post_handler_name is not None:
                post_handler = getattr(self, post_handler_name)
                if post_handler_name in {
                    "_handle_post_repository_analysis",
                    "_handle_post_cancellable_task_service",
                }:
                    post_handler(payload, route_ids=post_route_ids)
                else:
                    post_handler(payload)
                return
            if 'post_browser_capability_1' in post_route_ids:
                origin = str(payload.get("origin", ""))
                try:
                    capability = services_module.issue_capture_capability(services_module.APP.config, origin=origin, tab_id=payload.get("tab_id"), window_id=payload.get("window_id"))
                except Exception as exc:
                    code = getattr(exc, "error_code", "permission_denied")
                    status = int(getattr(exc, "status", 403))
                    self._send(status, {"success": False, "error": str(exc), "error_code": code, "terminal": True, "retryable": False}); return
                ttl = int(services_module.APP.config.get("browser_bridge", {}).get("capability_ttl_seconds", 60))
                self._send(200, {"success": True, "capability": capability, "one_use": True, "expires_in_seconds": ttl, "tab_id": payload.get("tab_id"), "window_id": payload.get("window_id")}); return
            if 'post_browser_capture_abandon_1' in post_route_ids:
                request = {
                    "origin": self.headers.get("Origin", payload.get("origin", "")),
                    "tab_id": payload.get("tab_id"),
                    "window_id": payload.get("window_id"),
                    "request_id": payload.get("request_id"),
                }
                capability = str(payload.get("capability", ""))
                if path == "/api/browser/capture/purge":
                    checked = services_module.validate_capture_request(capability, request)
                    if not checked.get("success"):
                        self._send(int(checked.get("status_code", 403)), checked); return
                    result = services_module.APP.artifacts.purge_browser_capture(payload.get("bundle_artifact_id"))
                    self._send(int(result.get("status_code", 200 if result.get("success") else 400)), result); return
                if path == "/api/browser/capture/stage":
                    staged_payload = dict(payload)
                    staged_payload["origin"] = request["origin"]
                    result = services_module.stage_capture(capability, staged_payload, config=services_module.APP.config)
                elif path == "/api/browser/capture/commit":
                    result = services_module.commit_staged_capture(capability, request, artifacts=services_module.APP.artifacts, config=services_module.APP.config)
                else:
                    result = services_module.abandon_staged_capture(capability, request)
                self._send(int(result.get("status_code", 200 if result.get("success") else 400)), result); return
            if 'post_browser_capture_1' in post_route_ids:
                request = {
                    "origin": self.headers.get("Origin", payload.get("origin", "")),
                    "tab_id": payload.get("tab_id"),
                    "window_id": payload.get("window_id"),
                }
                checked = services_module.validate_capture_request(str(payload.get("capability", "")), request)
                if not checked.get("success"):
                    status = int(checked.get("status_code", 403))
                    self._send(status, checked); return
                if payload.get("capture_error"):
                    failure = services_module.capture_failure(str(payload["capture_error"]))
                    self._send(int(failure["status_code"]), failure); return
                self._send(200, services_module.capture_to_artifacts(payload, artifacts=services_module.APP.artifacts, config=services_module.APP.config)); return
            if path == "/api/delegate":
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                if bool(payload.get("conversation", False)):
                    result = services_module._invoke_cancellable_request(services_module._ACTIVE_CONVERSATIONS, services_module.APP.services.delegate, payload, connection=connection)
                    self._send(200, result); return
                if connection is not None:
                    result = services_module._invoke_cancellable_request(services_module._ACTIVE_DELEGATES, services_module.APP.services.delegate, payload, connection=connection)
                    self._send(200, result); return
                self._send(200, services_module.APP.services.delegate(payload)); return
            if path == "/api/conversations/continue":
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                result = services_module._invoke_cancellable_request(services_module._ACTIVE_CONVERSATIONS, services_module.APP.services.continue_conversation, payload, connection=connection)
                status = result.get("status_code", 200) if isinstance(result, dict) else 200
                self._send(status if type(status) is int and 400 <= status <= 599 else 200, result); return
            if 'post_benchmark_run_1' in post_route_ids:
                if not getattr(services_module.APP, "benchmark_runner", None):
                    self._send(503, {"success": False, "error": "benchmark runner unavailable"}); return
                model = payload.get("model", "")
                prompt = payload.get("prompt", "")
                num_tokens = payload.get("num_tokens", 40)
                if (not isinstance(model, str) or not isinstance(prompt, str)
                        or type(num_tokens) is not int or num_tokens < 1):
                    self._send(400, {"success": False, "error": "model and prompt must be strings and num_tokens a positive integer",
                                     "operation_not_started": True, "terminal": True, "retryable": False}); return
                res = services_module.APP.benchmark_runner.run(
                    model=model,
                    prompt=prompt or "def test(): pass\n",
                    num_tokens=num_tokens,
                    context_tokens=payload.get("context_tokens"),
                    execution_budget=payload.get("execution_budget"),
                )
                self._send(_proxy_result_status(res), res); return
            if 'post_gpu_reservation_1' in post_route_ids:
                scheduler = getattr(services_module.APP, "scheduler", None)
                if scheduler is None:
                    self._send(503, {"success": False, "error": "scheduler unavailable"}); return
                operation = str(payload.get("action", ""))
                res = scheduler.gpu_reservation_operation(
                    action=operation,
                    generation=payload.get("generation", ""),
                    consent=payload.get("consent"),
                    audit_reason=payload.get("audit_reason", ""),
                    lease_id=payload.get("lease_id", ""),
                    owner=payload.get("owner", ""),
                    ollama_runner_probe=(lambda: services_module._ollama_runner_present(services_module.APP.config))
                    if operation == "release_scheduler_capacity_lease" else None,
                )
                self._send(200, res); return
            if 'post_patch_validate_1' in post_route_ids:
                result = services_module.APP.services.validate_patch(payload)
                self._send(result.get("status_code", 200), result)
                return
            if 'post_query_expand_1' in post_route_ids:
                q = payload.get("query", "")
                self._send(200, {"success": True, "query": q, "expanded_terms": services_module.APP.services.expand_query(
                    q, root=payload.get("root", ""), session_id=payload.get("session_id", ""),
                )})
                return
            if 'post_audit_dependencies_1' in post_route_ids:
                root = str(payload.get("root", "."))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.audit_dependencies(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_refactor_impact_1' in post_route_ids:
                root = str(payload.get("root", "."))
                file_param = str(payload.get("file", ""))
                symbol_param = payload.get("symbol")
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.refactor_impact(root, file_param, symbol_param))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_resolve_imports_1' in post_route_ids:
                root = str(payload.get("root", "."))
                lang = str(payload.get("language", "auto"))
                syms = payload.get("symbols", [])
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.resolve_imports(root, syms, lang))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_generate_tests_for_diff_1' in post_route_ids:
                root = str(payload.get("root", "."))
                diff = payload.get("diff")
                p = payload.get("path")
                connection = (getattr(self, "connection", None)
                              if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None)
                result = services_module._invoke_cancellable_request(
                    services_module._ACTIVE_DELEGATES,
                    lambda _payload, cancel_event: services_module.APP.services.generate_tests_for_diff(
                        root, diff=diff, path=p, cancel_event=cancel_event),
                    payload, connection=connection,
                )
                self._send(200, result)
                return
            if 'post_cross_repo_contract_1' in post_route_ids:
                b_root = str(payload.get("backend_root", "."))
                f_root = str(payload.get("frontend_root", "."))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.cross_repo_contract(b_root, f_root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_affected_tests_1' in post_route_ids:
                root = str(payload.get("root", "."))
                paths = payload.get("paths")
                if paths is not None and not isinstance(paths, list):
                    raise ValueError("paths must be a JSON array or null")
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.affected_tests(root, changed_paths=paths, base=payload.get("base", "HEAD")))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_repo_topology_1' in post_route_ids:
                root = str(payload.get("root", "."))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.repo_topology(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_ast_rename_1' in post_route_ids:
                root = str(payload.get("root", "."))
                target_file = str(payload.get("file", ""))
                old_sym = str(payload.get("old_symbol", ""))
                new_sym = str(payload.get("new_symbol", ""))
                apply_changes = bool(payload.get("apply", False))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.ast_rename(root, target_file, old_sym, new_sym, apply_changes=apply_changes))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_code_generate_mocks_1' in post_route_ids:
                root = str(payload.get("root", "."))
                target_file = str(payload.get("file", ""))
                symbol = str(payload.get("symbol", ""))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.generate_mocks(root, target_file, symbol))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_security_audit_1' in post_route_ids:
                root = str(payload.get("root", "."))
                limit = int(payload.get("limit", 50))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.security_audit(root, limit))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_code_intelligence_query_1' in post_route_ids:
                root = str(payload.get("root", "."))
                self._send(200, services_module.APP.external_tools.query(
                    root, str(payload.get("query", "")),
                    backend=str(payload.get("backend", "auto")),
                    action=str(payload.get("action", "search")),
                    path=str(payload.get("path", "")),
                    limit=max(1, min(int(payload.get("limit", 20)), 50)),
                ))
                return
            if 'post_code_ast_outline_1' in post_route_ids:
                root = str(payload.get("root", "."))
                path_param = str(payload.get("path", ""))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.ast_outline(root, path_param))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_code_batch_replace_1' in post_route_ids:
                root = str(payload.get("root", "."))
                edits = payload.get("edits") or []
                dry_run = bool(payload.get("dry_run", False))
                result = services_module.APP.services.batch_replace(
                    root,
                    edits if isinstance(edits, list) else [],
                    dry_run=dry_run,
                    owner=payload.get("owner"),
                    lease_id=payload.get("lease_id"),
                    lease_store=services_module.APP.leases,
                )
                code = result.get("error_code")
                if result.get("conflict") is True or code == "batch_replace_target_missing":
                    result = {**result, "status_code": 409, "terminal": True, "retryable": False}
                elif code == "batch_replace_target_ambiguous":
                    result = {**result, "status_code": 422, "terminal": True, "retryable": False}
                self._send(200, result)
                return
            if 'post_maintenance_optimize_db_1' in post_route_ids:
                self._send(200, services_module.APP.services.optimize_databases())
                return
            if 'post_debug_trace_purge_1' in post_route_ids:
                if set(payload) != {"confirm"} or type(payload.get("confirm")) is not bool or payload["confirm"] is not True:
                    self._send(400, {"success": False, "error": "explicit confirm=true is required", "terminal": True, "retryable": False})
                    return
                result = services_module.APP.debug_traces.purge()
                status = 200 if result.get("success") is True else 503 if result.get("retryable") else 500
                self._send(status, result)
                return
            if 'post_maintenance_purge_cache_1' in post_route_ids:
                days = int(payload.get("days", 7))
                self._send(200, services_module.APP.services.purge_stale_cache(days))
                return
            if 'post_maintenance_resolve_errors_1' in post_route_ids:
                result = services_module.APP.services.resolve_all_errors()
                status = 200 if result.get("success") is True else 503 if result.get("retryable") else 500
                self._send(status, result)
                return
            if 'post_doctor_1' in post_route_ids:
                self._send(200, services_module.APP.services.run_doctor())
                return
            if 'post_code_symbol_1' in post_route_ids:
                root = str(payload.get("root", "."))
                sym = str(payload.get("symbol", ""))
                self._send(200, services_module.APP.services.code_inspect_symbol(root, sym))
                return
            if 'post_code_find_symbol_1' in post_route_ids:
                root = str(payload.get("root", "."))
                pat = str(payload.get("pattern") or "")
                depth = int(payload.get("depth", 0))
                include_body = services_module._parse_include_body(payload.get("include_body", False))
                if include_body is None:
                    self._send(400, {"success": False, "error": "include_body must be a boolean"})
                    return
                include_info = bool(payload.get("include_info", True))
                rel_path = payload.get("path")
                limit = int(payload.get("limit", 30))
                self._send(200, services_module.APP.services.code_find_symbol(root, pat, depth=depth, include_body=include_body, include_info=include_info, relative_path=str(rel_path) if rel_path else None, limit=limit))
                return
            if 'post_code_find_implementations_1' in post_route_ids:
                root = str(payload.get("root", "."))
                sym = str(payload.get("symbol") or "")
                rel_path = payload.get("path")
                self._send(200, services_module.APP.services.code_find_implementations(root, sym, path=str(rel_path) if rel_path else None))
                return
            if 'post_code_find_referencing_symbols_1' in post_route_ids:
                root = str(payload.get("root", "."))
                sym = str(payload.get("symbol") or "")
                rel_path = payload.get("path")
                self._send(200, services_module.APP.services.code_find_referencing_symbols(
                    root, sym, path=str(rel_path) if rel_path else None,
                    limit=payload.get("limit", 100), offset=payload.get("offset", 0),
                ))
                return
            if 'post_code_symbols_overview_1' in post_route_ids:
                root = str(payload.get("root", "."))
                fpath = str(payload.get("path", ""))
                depth = int(payload.get("depth", 1))
                self._send(200, services_module.APP.services.code_symbols_overview(root, fpath, depth=depth))
                return
            if 'post_code_diagnostics_1' in post_route_ids:
                root = str(payload.get("root", "."))
                fpath = str(payload.get("path", ""))
                self._send(200, services_module.APP.services.code_diagnostics(root, fpath))
                return
            if 'post_code_intelligence_control_1' in post_route_ids:
                action = str(payload.get("action", "status")).strip().lower()
                if action == "status":
                    self._send(200, {"success": True, **services_module.APP.external_tools.status()}); return
                if action == "rediscover":
                    self._send(200, services_module.APP.external_tools.rediscover()); return
                if action == "reset_sessions":
                    self._send(200, services_module.APP.external_tools.reset_sessions(str(payload.get("backend", "all")), str(payload.get("root")) if payload.get("root") else None)); return
                self._send(400, {"success": False, "error": f"unknown code-intelligence action: {action}"}); return
            if 'post_complete_1' in post_route_ids:
                # FIM completion routed through APP.services with caching / APP.scheduler.submit
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                if connection is not None:
                    result = services_module._invoke_cancellable_request(services_module._ACTIVE_DELEGATES, services_module.APP.services.complete_code, payload, connection=connection)
                    self._send(200, result); return
                self._send(200, services_module.APP.services.complete_code(payload)); return
            if 'post_preprocess_1' in post_route_ids:
                from .preprocess_rag_routes import STRUCTURAL_RAG_OPERATOR_ACTIONS
                action = str(payload.get("action", "")).strip().lower().replace("-", "_")
                hold_action = action in {"hold_admissions", "release_admissions", "admission_hold_status"}
                route_action = action in STRUCTURAL_RAG_OPERATOR_ACTIONS
                loopback = services_module._is_loopback_client_address(getattr(self, "client_address", None))
                operator_action = route_action or action == "recheck_all"
                if ((hold_action or operator_action) and not loopback) or (operator_action and getattr(self, "_authorization_actor", None) != "local"):
                    self._send(403, {"success": False, "error_code": "loopback_operator_required"}); return
                if operator_action:
                    result = services_module.APP.services.preprocess(payload, local_operator=True)
                else:
                    result = services_module.APP.services.preprocess(payload)
                self._send(int(result.get("status_code", 200)) if hold_action or operator_action else 200, result); return
            if 'post_dead_code_1' in post_route_ids:
                root = str(payload.get("root", "."))
                limit = int(payload.get("limit", 50))
                self._send(200, services_module.APP.services.dead_code(root, limit))
                return
            if 'post_symbol_callgraph_1' in post_route_ids:
                root = str(payload.get("root", "."))
                sym = payload.get("symbol")
                result = services_module.APP.services.symbol_callgraph(root, str(sym) if sym else None, payload.get("limit", 50))
                self._send(result.get("status_code", 200), result)
                return
            if 'post_cross_project_graph_1' in post_route_ids:
                roots = payload["roots"]  # Bound and authorized before dispatch.
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.cross_project_graph([str(r) for r in roots]))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_cross_project_symbols_1' in post_route_ids:
                roots = payload["roots"]  # Bound and authorized before dispatch.
                query = str(payload.get("query", ""))
                limit = int(payload.get("limit", 50))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.cross_repo_symbol_find([str(r) for r in roots], query, limit))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_cross_project_impact_1' in post_route_ids:
                roots = payload["roots"]  # Bound and authorized before dispatch.
                symbol = str(payload.get("symbol", ""))
                origin_root = payload.get("origin_root")
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.cross_project_impact(symbol, [str(r) for r in roots], str(origin_root) if origin_root else None))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_repo_call_graph_diff_1' in post_route_ids:
                root = str(payload.get("root", "."))
                diff = payload.get("diff")
                if services_module.APP.deterministic is not None:
                    if "old_code" in payload or "new_code" in payload:
                        result = services_module.APP.deterministic.ast_diff(payload.get("old_code"), payload.get("new_code"))
                        if result.get("success"):
                            try:
                                artifact_id = services_module.APP.artifacts.put_json(result, kind="ast-structural-diff")
                                if not isinstance(artifact_id, str) or not artifact_id:
                                    raise ValueError("artifact ID unavailable")
                            except Exception:
                                self._send(503, {"success": False, "terminal": False, "retryable": True,
                                                 "error_code": "ast_diff_artifact_unavailable",
                                                 "error": "structural diff artifact could not be stored"}); return
                            changes = result["changes"]
                            preview: list[dict[str, Any]] = []
                            preview_chars = 0
                            for change in changes[:32]:
                                size = len(services_module.json.dumps(change, ensure_ascii=False, separators=(",", ":")))
                                if preview_chars + size > 8000:
                                    break
                                preview.append(change)
                                preview_chars += size
                            result = {**result, "artifact_id": artifact_id, "changes_total": len(changes),
                                      "changes_returned": len(preview), "changes": preview,
                                      "truncated": len(changes) > len(preview)}
                            if len(changes) > len(preview) or len(services_module.json.dumps(result["tree"], ensure_ascii=False, separators=(",", ":"))) + preview_chars > 8000:
                                result.pop("tree", None)
                                result["tree_in_artifact"] = True
                                result["truncated"] = True
                        self._send(200, result)
                    else:
                        self._send(200, services_module.APP.deterministic.call_graph_diff(root, diff=diff))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if 'post_diagnostics_export_1' in post_route_ids:
                self._handle_post_diagnostics_export(payload)
                return

            if 'post_bundle_export_1' in post_route_ids:
                root = str(payload.get("root", "."))
                try:
                    data = services_module.APP.export_bundle(root)
                    self._send(
                        200,
                        {
                            "success": True,
                            "response_bytes": len(data),
                            "content_type": "application/zip",
                            "response_kind": "binary_export",
                            "client_delivery": "unconfirmed",
                        },
                        raw_body=data,
                        content_type="application/zip",
                        headers={
                            "Content-Disposition": 'attachment; filename="local-ai-hub-project.bundle.zip"',
                        },
                    )
                except Exception as exc:
                    if not services_module._is_client_disconnect(exc):
                        self._send(500, {
                            "success": False,
                            "error": "bundle export unavailable",
                            "error_code": "bundle_export_unavailable",
                            "terminal": True,
                            "retryable": False,
                        })
                return
            if 'post_recipe_experiments_1' in post_route_ids:
                try:
                    result = build_recipe_experiment_response(payload)
                except (TypeError, ValueError) as exc:
                    self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
                    return
                self._send(200, result)
                return
            if 'post_recipe_discovery_1' in post_route_ids:
                try:
                    result = build_recipe_discovery_response(payload)
                except (TypeError, ValueError) as exc:
                    self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
                    return
                self._send(200, result)
                return
            if 'post_benchmark_1' in post_route_ids:
                self._send(200, services_module.APP.services.benchmark()); return
            if 'post_evaluation_1' in post_route_ids:
                self._send(200, services_module.APP.services.evaluation(payload)); return
            if 'post_repo_knowledge_manage_1' in post_route_ids:
                from .repo_knowledge_management import manage_repository_knowledge
                def knowledge_operator_write() -> bool:
                    # Native desktop writes must not carry browser-origin headers.
                    return (
                        getattr(self, "_authorization_actor", "") == "local"
                        and self.headers.get("X-LocalAI-Client", "") == "desktop"
                        and not any(self.headers.get(name, "") for name in (
                            "Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest",
                        ))
                    )
                result = manage_repository_knowledge(
                    services_module.APP.config, payload, authorize_operator_write=knowledge_operator_write,
                    task_store=getattr(services_module.APP, "agent_tasks", None),
                    preprocessor=getattr(services_module.APP, "preprocessor", None),
                    command_broker=getattr(services_module.APP.services, "commands", None),
                )
                self._send(int(result.pop("status_code", 200)), result)
                return
            if 'post_repo_knowledge_query_1' in post_route_ids:
                from .repo_knowledge import query_repository_knowledge
                result = query_repository_knowledge(services_module.APP.config, payload,
                    code_index=getattr(services_module.APP, "code_index", None))
                if result.get("success") is True and result.get("query_mode") == "business_logic_overview":
                    preprocessor = getattr(services_module.APP, "preprocessor", None)
                    if preprocessor is not None:
                        from .repository_scope import authorized_repository_root

                        root = authorized_repository_root(services_module.APP.config, payload.get("root"))
                        result = attach_project_business_logic_draft(
                            root, str(payload.get("query") or ""), result, preprocessor,
                            limit=int(payload.get("limit", 4)),
                        )
                self._send(int(result.pop("status_code", 200)), result)
                return
            if 'post_search_1' in post_route_ids:
                if "exact_count" in payload and type(payload["exact_count"]) is not bool:
                    self._send(400, {
                        "success": False,
                        "status_code": 400,
                        "terminal": True,
                        "retryable": False,
                        "error": "exact_count must be a boolean",
                    })
                    return
                if "search_mode" in payload and (
                    type(payload["search_mode"]) is not str
                    or payload["search_mode"] not in {"lexical", "rag", "hybrid"}
                ):
                    self._send(400, {"success": False, "terminal": True, "retryable": False,
                                     "error": "search_mode must be lexical, rag, or hybrid"}); return
                query_text = str(payload.get("query", ""))
                search_mode = payload.get("search_mode")
                if "search_mode" not in payload:
                    search_mode = services_module.default_agent_search_mode(query_text)
                result = services_module.APP.services.repo_search(
                    str(payload.get("root", ".")),
                    query_text,
                    int(payload.get("top_k", 12)),
                    context_lines=int(payload["context_lines"]) if payload.get("context_lines") is not None else None,
                    enrich=bool(payload.get("enrich", False)),
                    limit=payload.get("limit", 24),
                    offset=payload.get("offset", 0),
                    path_hints=payload.get("path_hints"),
                    search_mode=search_mode,
                    exact_count=payload.get("exact_count", search_mode == "lexical"),
                    execution_budget=payload.get("execution_budget"),
                    search_snapshot=payload.get("search_snapshot", False),
                    expected_revision=payload.get("expected_revision"),
                )
                status = int(result.pop("status_code", 200))
                self._send(status, result); return
            if path == "/api/context/pack":
                from .http_post_context import handle_context_pack
                handle_context_pack(self, path, payload)
                return

            if 'post_artifact_get_1' in post_route_ids:
                self._handle_post_artifact_get(payload)
                return
            if 'post_artifact_list_1' in post_route_ids:
                self._handle_post_artifact_list(payload)
                return
            if 'post_evidence_verify_1' in post_route_ids:
                evidence = payload.get("evidence", [])
                self._send(200, services_module.APP.repo_tools.verify_evidence(str(payload.get("root", ".")), evidence if isinstance(evidence, list) else [])); return
            if 'post_evidence_get_1' in post_route_ids:
                from .evidence_paging import evidence_page_request, project_evidence_page
                try:
                    page_request = evidence_page_request(payload)
                except ValueError as exc:
                    self._send(400, {"success": False, "terminal": True, "retryable": False,
                                     "error": str(exc)}); return
                result = services_module.APP.evidence.get(
                    str(payload.get("evidence_id", "")), verify=bool(payload.get("verify", True)),
                    authorization_config=services_module.APP.config,
                )
                if page_request is not None:
                    result = project_evidence_page(result, page_request)
                status = 404 if result.get("error") == "evidence not found" else (
                    result.get("status_code", 200) if page_request is not None else 200
                )
                self._send(status, result); return
            if 'post_leases_claim_1' in post_route_ids:
                self._handle_post_lease_claim(payload)
                return
            if path == "/api/leases/release":
                self._handle_post_lease_release(payload)
                return
            if 'post_leases_renew_1' in post_route_ids:
                self._handle_post_lease_renew(payload)
                return
            if 'post_memory_put_1' in post_route_ids:
                result = services_module.APP.memory.put(
                    str(payload.get("root", ".")), str(payload.get("key", "")), str(payload.get("value", "")),
                    ttl_seconds=payload.get("ttl_seconds"),
                    metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None,
                    expected_version=payload.get("expected_version"),
                )
                if result.get("version_conflict") is True:
                    result = {**result, "status_code": 409, "error_code": "memo_version_conflict",
                              "terminal": True, "retryable": False}
                self._send(200, result); return
            if 'post_memory_get_1' in post_route_ids:
                result = services_module.APP.memory.get(str(payload.get("root", ".")), str(payload.get("key", "")))
                if result.get("success") is False and result.get("error") == "memo not found":
                    result = {**result, "status_code": 404, "error_code": "memo_not_found",
                              "terminal": True, "retryable": False}
                self._send(200, result); return
            if 'post_memory_search_1' in post_route_ids:
                self._send(200, services_module.APP.memory.search(str(payload.get("root", ".")), str(payload.get("query", "")), int(payload.get("limit", 12)))); return
            if path == "/api/memory/delete":
                self._send(200, services_module.APP.memory.delete(str(payload.get("root", ".")), str(payload.get("key", "")))); return
            if path == "/api/embed":
                texts = payload.get("texts", [])
                if isinstance(texts, str):
                    texts = [texts]
                budget_options = {"execution_budget": payload["execution_budget"]} if "execution_budget" in payload else {}
                def embed_request(_payload, *, cancel_event=None):
                    return services_module.APP.services.embed(
                        [str(x) for x in texts], query=bool(payload.get("query", False)),
                        **({"cancel_event": cancel_event} if cancel_event is not None else {}), **budget_options,
                    )
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                result = services_module._invoke_cancellable_request(
                    services_module._ACTIVE_DELEGATES, embed_request, payload, connection=connection,
                ) if connection is not None else embed_request(payload)
                self._send(200, result); return
            if 'post_rag_index_1' in post_route_ids:
                root = str(payload.get("root", "."))
                result = services_module.APP.rag.index(
                    root, workspace=payload.get("workspace"),
                    document_languages=payload.get("document_languages"),
                )
                if isinstance(result, dict) and result.get("success") is True:
                    services_module.APP.services._touch_project(root)
                status, result = services_module._api_result_http_response(result)
                self._send(status, result); return
            if 'post_rag_search_1' in post_route_ids:
                search_started = services_module.time.perf_counter()
                workspace = str(payload.get("workspace", ""))
                if not workspace:
                    self._send(400, {"success": False, "error": "workspace is required"}); return
                root = payload["root"]
                selected_profile = services_module.APP.rag.require_workspace_root(workspace=workspace, root=root)
                query = str(payload.get("query", ""))
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                search_timeout = services_module.repository_search_timeout(services_module.APP.config)
                try:
                    search_timeout = adaptive_rag_search_timeout(
                        search_timeout, config=services_module.APP.config,
                        # The existing workspace root check already knows the
                        # selected profile. Do not count a dormant legacy
                        # embedder when a structural workspace chose another.
                        embedding=(getattr(services_module.APP, "embeddings", None)
                                   if selected_profile == "legacy" else None),
                        caller_budget_header=getattr(self, "headers", {}).get(RAG_CALLER_TIMEOUT_HEADER),
                    )
                except ValueError:
                    self._send(400, {"success": False, "error": "Invalid RAG caller timeout.",
                                     "error_code": "invalid_rag_caller_timeout", "operation_not_started": True,
                                     "terminal": True, "retryable": False, "results": []}); return
                services_module.APP.services._touch_project(str(root))
                semantic_deadline, deadline = rag_search_deadlines(search_started, search_timeout)
                options = {"workspace": workspace, "top_k": int(payload.get("top_k", 8)),
                           "semantic_only": bool(payload.get("semantic_only", False)),
                           "deadline": semantic_deadline}
                if selected_profile == "legacy":
                    options["source_root"] = root
                if "language" in payload:
                    options["language"] = payload["language"]

                def search_with_lexical_fallback(cancel_event=None):
                    with services_module.APP.services.scheduler.auxiliary_foreground(semantic_deadline) as gpu_ready:
                        if not gpu_ready:
                            return {"success": False, "error_code": "gpu_preemption_unconfirmed",
                                    "terminal": True, "retryable": False, "operation_not_started": True,
                                    "results": []}
                        return run_rag_search_with_fallback(services_module.APP.rag.search, query, options,
                                                            deadline, cancel_event, telemetry=services_module.APP.telemetry)

                if connection is None:
                    result = search_with_lexical_fallback()
                else:
                    result = services_module._invoke_cancellable_request(
                        services_module._ACTIVE_DELEGATES,
                        lambda _request, *, cancel_event: search_with_lexical_fallback(cancel_event=cancel_event),
                        payload,
                        connection=connection,
                    )
                diagnostic = rag_failure_metadata(result)
                logger = getattr(services_module.APP, "logger", None)
                if diagnostic is not None and logger is not None:
                    logger.info("RAG search failed metadata=%s elapsed_seconds=%.3f",
                                diagnostic, services_module.time.perf_counter() - search_started)
                self._send(200, result); return
            if 'post_speculative_draft_1' in post_route_ids:
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                if connection is not None:
                    result = services_module._invoke_cancellable_request(services_module._ACTIVE_DELEGATES, services_module.APP.services.speculative_draft, payload, connection=connection)
                    self._send(200, result); return
                self._send(200, services_module.APP.services.speculative_draft(payload)); return
            if 'post_scaffold_1' in post_route_ids:
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                if connection is not None:
                    result = services_module._invoke_cancellable_request(services_module._ACTIVE_DELEGATES, services_module.APP.services.task_scaffold, payload, connection=connection)
                    self._send(200, result); return
                self._send(200, services_module.APP.services.task_scaffold(payload)); return
            if 'post_models_manage_1' in post_route_ids:
                if type(payload.get("action")) is str and payload["action"] == "qualified_nomic_cpu_settings":
                    from .recipe_nomic_settings_http import handle_nomic_settings

                    result = handle_nomic_settings(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {"qualified_cpu_preprocessing_settings", "qualified_cuda_preprocessing_settings"}:
                    from .recipe_preprocessing_settings_http import handle_preprocessing_settings

                    result = handle_preprocessing_settings(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] == "qualified_vision_settings":
                    from .recipe_vision_settings_http import handle_vision_settings

                    result = handle_vision_settings(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] == "smoke_staged_stock_recipe":
                    from .recipe_staged_stock_smoke_http import handle_staged_stock_smoke

                    result = handle_staged_stock_smoke(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] == "stage_model_release_bundle":
                    from .model_release_bundle_staging_http import handle_model_release_bundle_staging

                    result = handle_model_release_bundle_staging(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {
                    "stage_qualified_stock_recipe", "prepare_qualified_stock_recipe",
                    "stage_bundle_qualified_stock_recipe", "prepare_bundle_qualified_stock_recipe",
                }:
                    from .recipe_stock_staging_http import handle_qualified_stock_staging

                    result = handle_qualified_stock_staging(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {"smoke_staged_cpu_preprocessing", "smoke_staged_cuda_preprocessing"}:
                    from .recipe_preprocessing_smoke_http import handle_staged_preprocessing_smoke

                    result = handle_staged_preprocessing_smoke(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {"evaluate_cpu_preprocessing_recipes", "evaluate_cpu_embedding_recipes", "evaluate_cuda_preprocessing_recipes"}:
                    from .recipe_preprocessing_http import handle_cpu_preprocessing_request

                    result = handle_cpu_preprocessing_request(self, payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {"review_nomic_recipe", "publish_nomic_recipe"}:
                    result = self._handle_nomic_recipe_review(payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] == "prepare_nomic_shadow_index_candidate":
                    result = self._handle_nomic_shadow_index_action(payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {
                    "measure_nomic_cuda_candidate", "evaluate_nomic_holdout_candidate",
                }:
                    result = self._handle_nomic_measurement_action(payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                if type(payload.get("action")) is str and payload["action"] in {
                    "activate_decision_candidate", "rollback_decision_role",
                }:
                    result = self._handle_decision_artifact_admin_action(payload)
                    status, body = services_module._api_result_http_response(result)
                    self._send(status, body); return
                action = str(payload.get("action", "list"))
                model_name = str(payload.get("model", ""))
                self._send(200, self._handle_models_action(action, model_name)); return
            if 'post_reachability_dead_code_1' in post_route_ids:
                root = str(payload.get("root", "."))
                eps = payload.get("entrypoints")
                limit = payload.get("limit", 100)
                if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
                    self._send(400, {"success": False, "error": "limit must be an integer from 1 to 200"}); return
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.reachability_dead_code(root, entrypoints=eps, limit=limit)); return
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"}); return
            if 'post_mutation_test_1' in post_route_ids:
                root = str(payload.get("root", "."))
                tf = str(payload.get("file") or "")
                diff = payload.get("diff")
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.ast_mutation_test(root, tf, diff=diff)); return
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"}); return
            if 'post_repo_type_stubs_1' in post_route_ids:
                root = str(payload.get("root", "."))
                fp = str(payload.get("file", ""))
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.generate_type_stubs(root, fp)); return
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"}); return
            if 'post_repo_skeletonize_1' in post_route_ids:
                code = str(payload.get("code", ""))
                targets = payload.get("target_symbols")
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.skeletonize_code(
                        code, target_symbols=targets, root=str(payload.get("root", "")),
                        path=str(payload.get("path", "")),
                    )); return
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"}); return
            if 'post_agent_state_events_delta_1' in post_route_ids:
                action = payload.get("action", "export")
                if action == "export":
                    stream_id = str(payload.get("stream_id", ""))
                    after_seq = int(payload.get("after_seq", 0))
                    limit = int(payload.get("limit", 1000))
                    self._send(200, services_module.APP.agent_state.export_delta(stream_id, after_seq, limit)); return
                else:
                    events = list(payload.get("events", []))
                    self._send(200, services_module.APP.agent_state.import_delta(events)); return
            if 'post_task_vision_1' in post_route_ids:
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                if connection is not None:
                    result = services_module._invoke_cancellable_request(services_module._ACTIVE_DELEGATES, services_module.APP.services.vision, payload, connection=connection)
                    self._send(200, result); return
                self._send(200, services_module.APP.services.vision(payload)); return
            if 'post_task_browser_1' in post_route_ids:
                from .browser_bridge import capture_browser_page
                result = capture_browser_page(payload.get("url", ""), artifacts=services_module.APP.artifacts, state_dir=services_module.APP.config["server"]["state_dir"], viewport=payload.get("viewport"))
                self._send(200, result); return
            if 'post_task_automation_1' in post_route_ids:
                self._handle_task_automation(payload); return
            if 'post_repo_synthesize_rules_1' in post_route_ids:
                root = str(payload.get("root", "."))
                limit = int(payload.get("limit", 10))
                self._send(200, services_module.APP.services.synthesize_rules(root, limit)); return
            if 'post_rag_docset_index_1' in post_route_ids:
                name = str(payload.get("name", ""))
                root = str(payload.get("root", "."))
                self._send(200, services_module.APP.rag.docset_index(
                    name, root=root, document_languages=payload.get("document_languages"),
                )); return
            if 'post_rag_docset_search_1' in post_route_ids:
                name = str(payload.get("name", "")).strip().lower().replace(" ", "_")
                if not name:
                    self._send(200, {"success": False, "error": "docset name is required"}); return
                query = str(payload.get("query", ""))
                top_k = int(payload.get("top_k", 8))
                deadline = services_module.time.perf_counter() + services_module.repository_search_timeout(services_module.APP.config)
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                def docset_request(_payload, *, cancel_event=None):
                    return services_module.APP.rag.search(
                        query, workspace=f"docset:{name}", top_k=top_k,
                        language=payload.get("language"), deadline=deadline, cancel_event=cancel_event,
                    )
                result = services_module._invoke_cancellable_request(
                    services_module._ACTIVE_DELEGATES, docset_request, payload, connection=connection,
                ) if connection is not None else docset_request(payload)
                self._send(200, result); return
            if 'post_task_transcribe_1' in post_route_ids:
                from .process_utils import ProcessCleanupUnverifiedError
                token, cancel_event = services_module._ACTIVE_TRANSCRIPTIONS.begin()
                connection = getattr(self, "connection", None) if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1" else None
                stop_monitor, monitor = services_module._start_disconnect_monitor(connection, cancel_event)
                result: Any = {}
                cleanup_deferred = False
                try:
                    result = services_module.APP.services.transcribe(payload, cancel_event=cancel_event)
                    self._send(404 if result.get("reason") == "audio_not_found" else 200, result); return
                except ProcessCleanupUnverifiedError as exc:
                    cleanup_deferred = True
                    result = {
                        "success": False, "reason": "cleanup_unverified", "error": str(exc),
                        "terminal": False, "retryable": True, "cleanup_unverified": True,
                    }
                    services_module._ACTIVE_TRANSCRIPTIONS.defer_process_cleanup(
                        token, exc.process, tree_termination_confirmed=exc.tree_termination_confirmed,
                    )
                    self._send(503, result); return
                finally:
                    stop_monitor.set()
                    if monitor is not None:
                        monitor.join(timeout=0.2)
                    if not cleanup_deferred:
                        services_module._ACTIVE_TRANSCRIPTIONS.finish(token, result)
            if path == "/api/repo/code_invariants":
                self._send(200, services_module.APP.services.code_invariants(str(payload.get("root", ".")), payload.get("path"))); return
            if 'post_generate_dataset_1' in post_route_ids:
                self._send(200, services_module.APP.services.generate_dataset(str(payload.get("root", ".")), payload.get("schema_or_model"), count=int(payload.get("count", 10)), format=str(payload.get("format", "json")))); return
            if 'post_profile_digest_1' in post_route_ids:
                from .repository_file_paths import repository_file
                root = Path(payload["root"])
                raw = payload.get("profile_path")
                if isinstance(raw, str) and Path(raw).is_absolute():
                    try:
                        raw = Path(raw).relative_to(root).as_posix()
                    except ValueError:
                        raw = None
                target = repository_file(root, raw) if isinstance(raw, str) else None
                if target is None:
                    self._send(403, {"success": False, "error_code": "path_outside_repository",
                                     "error": "Invalid repository file path", "terminal": True, "retryable": False})
                    return
                self._send(200, services_module.APP.services.profile_digest(str(target[1]), top_n=int(payload.get("top_n", 15)))); return
            if 'post_coord_worktree_lease_1' in post_route_ids:
                self._send(200, services_module.APP.services.worktree_lease(str(payload.get("root", ".")), branch_name=payload.get("branch"))); return
            if path == "/api/coord/worktree_release":
                self._send(200, services_module.APP.services.worktree_release(str(payload.get("root", ".")), str(payload.get("worktree_path", "")), delete_branch=bool(payload.get("delete_branch", True)), branch_name=payload.get("branch"), worktree_id=str(payload.get("worktree_id", "")))); return
            if path == "/api/coord/worktrees":
                self._send(200, services_module.APP.services.list_worktrees(str(payload.get("root", ".")))); return
            if 'post_coord_worktree_prune_1' in post_route_ids:
                self._send(200, services_module.APP.services.prune_worktrees(str(payload.get("root", ".")))); return

            if 'post_repo_patch_1' in post_route_ids:
                from .operation_contracts import patch_code_argument_error

                root = str(payload.get("root", "."))
                path_val = str(payload.get("path", ""))
                old_code = payload.get("old_code")
                new_code = payload.get("new_code")
                error = patch_code_argument_error(old_code, new_code)
                if error:
                    self._send(400, {"success": False, "status_code": 400, "terminal": True,
                                     "retryable": False, "error": error})
                    return
                res = services_module.APP.repo_tools.apply_patch(root, path_val, old_code, new_code)
                status = 200 if res.get("success") else res.get("status_code", 400)
                self._send(status, res); return
            if 'post_repo_call_graph_1' in post_route_ids:
                root = payload.get("root", ".")
                symbol = payload.get("symbol", "")
                path_val = payload.get("path")
                depth = payload.get("depth", 1)
                limit = payload.get("limit", 50)
                result = services_module.APP.services.call_graph(root, symbol, path=path_val, depth=depth, limit=limit)
                status = int(result.pop("status_code", 200))
                self._send(status, result); return
            if 'post_repo_git_status_1' in post_route_ids:
                root = str(payload.get("root", "."))
                res = services_module.APP.repo_tools.git_status(root)
                status_code = res.get("status_code")
                status = (
                    status_code
                    if isinstance(status_code, int) and not isinstance(status_code, bool)
                    and 400 <= status_code <= 599
                    else 200 if res.get("success") else 400
                )
                self._send(status, res); return
            if 'post_repo_revert_1' in post_route_ids:
                root = str(payload.get("root", "."))
                path_val = str(payload.get("path", ""))
                res = services_module.APP.repo_tools.git_revert_file(root, path_val)
                self._send(200 if res.get("success") else 400, res); return
            if 'post_repo_find_files_1' in post_route_ids:
                root = str(payload.get("root", "."))
                pat = str(payload.get("pattern") or "*")
                limit_val = payload.get("limit", 100)
                offset_val = payload.get("offset", 0)
                res = services_module.APP.repo_tools.find_files(root, pattern=pat, limit=limit_val, offset=offset_val)
                status = int(res.pop("status_code", 200 if res.get("success") else 400))
                self._send(status, res); return
            if 'post_repo_file_info_1' in post_route_ids:
                root = str(payload.get("root", "."))
                path_val = str(payload.get("path", ""))
                res = services_module.APP.repo_tools.file_info(root, path_val)
                self._send(200 if res.get("success") else 400, res); return
            if 'post_callers_1' in post_route_ids:
                limit = payload.get("limit", 50); offset = payload.get("offset", 0)
                bounds_error = services_module.pagination_bounds_error(limit, offset)
                if bounds_error:
                    self._send(400, {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": bounds_error}); return
                self._send(200, services_module.APP.services.callers(str(payload.get("root", ".")), str(payload.get("symbol", "")), limit=limit, offset=offset)); return
            if 'post_callees_1' in post_route_ids:
                limit = payload.get("limit", 50); offset = payload.get("offset", 0)
                bounds_error = services_module.pagination_bounds_error(limit, offset)
                if bounds_error:
                    self._send(400, {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": bounds_error}); return
                self._send(200, services_module.APP.services.callees(str(payload.get("root", ".")), str(payload.get("symbol", "")), limit=limit, offset=offset)); return
            if 'post_implementations_1' in post_route_ids:
                limit = payload.get("limit", 50); offset = payload.get("offset", 0)
                bounds_error = services_module.pagination_bounds_error(limit, offset)
                if bounds_error:
                    self._send(400, {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": bounds_error}); return
                self._send(200, services_module.APP.services.code_find_implementations(str(payload.get("root", ".")), str(payload.get("symbol", "")), path=payload.get("path"), limit=limit, offset=offset)); return
            if 'post_declaration_1' in post_route_ids:
                result = services_module.APP.services.code_find_declaration(str(payload.get("root", ".")), str(payload.get("symbol", "")), path=payload.get("path"))
                self._send(result.get("status_code", 200), result); return
            if 'post_repo_secret_scan_1' in post_route_ids:
                if "git_history" in payload:
                    self._send(400, {
                        "success": False, "error": "git_history is not supported; use scan_git_history",
                        "status_code": 400, "terminal": True, "retryable": False,
                    }); return
                scan_git_history = payload.get("scan_git_history", False)
                if not isinstance(scan_git_history, bool):
                    self._send(400, {
                        "success": False, "error": "scan_git_history must be a boolean",
                        "status_code": 400, "terminal": True, "retryable": False,
                    }); return
                result = services_module.APP.services.secret_scan(
                    str(payload.get("root", ".")), payload.get("path"),
                    scan_git_history=scan_git_history,
                    commit_depth=payload.get("commit_depth", 20),
                )
                status = result.get("status_code", 200) if isinstance(result, dict) else 200
                self._send(status if status in {400, 409, 422, 500, 503} else 200, result); return
            if 'post_repo_schema_inspect_1' in post_route_ids:
                self._send_service_result(services_module.APP.services.schema_inspect(str(payload.get("root", ".")), payload.get("db_path"))); return
            if 'post_explain_query_1' in post_route_ids:
                self._send_service_result(services_module.APP.services.explain_query(str(payload.get("root", ".")), str(payload.get("query", "")), payload.get("db_path"))); return
            if 'post_env_compat_1' in post_route_ids:
                self._send(200, services_module.APP.services.env_compat(str(payload.get("root", ".")))); return
            if 'post_coord_pubsub_publish_1' in post_route_ids:
                self._send(200, services_module.APP.services.pubsub_publish(str(payload.get("topic", "default")), payload.get("message", ""), sender=str(payload.get("sender", "agent")))); return
            if path == "/api/coord/pubsub_poll":
                poll_kwargs: dict[str, Any] = {}
                if "after_seq" in payload:
                    poll_kwargs["after_seq"] = payload["after_seq"]
                if "after_ts" in payload:
                    poll_kwargs["since_timestamp"] = payload["after_ts"]
                if "limit" in payload:
                    poll_kwargs["limit"] = payload["limit"]
                self._send(200, services_module.APP.services.pubsub_poll(str(payload.get("topic", "default")), **poll_kwargs)); return
            if path == "/api/coord/simulate_merge":
                bound_root = self._bind_root(payload.get("root"))
                if bound_root is None:
                    return
                self._send(200, services_module.APP.services.simulate_merge(bound_root, str(payload.get("source_branch", "")), target_branch=str(payload.get("target_branch", "HEAD")))); return
            if path == "/api/coord/wait_for_event":
                timeout_val = payload.get("timeout", 60.0)
                from .coord_wait import valid_coord_wait
                if not valid_coord_wait(timeout_val):
                    self._send(400, {"success": False, "error": "wait timeout must be between 0 and 600 seconds",
                                     "terminal": True, "retryable": False, "operation_not_started": True}); return
                self._send(200, services_module.APP.services.wait_for_event(
                    str(payload.get("topic", "default")),
                    timeout=timeout_val,
                    filter_payload=payload.get("filter_payload"),
                )); return
            if path == "/api/coord/semaphore_acquire":
                timeout_val = payload.get("timeout", 0.0)
                from .coord_wait import valid_coord_wait
                if not valid_coord_wait(timeout_val):
                    self._send(400, {"success": False, "error": "wait timeout must be between 0 and 600 seconds",
                                     "terminal": True, "retryable": False, "operation_not_started": True}); return
                self._send(200, services_module.APP.services.semaphore_acquire(
                    name=str(payload.get("name", "")),
                    owner=str(payload.get("owner", "agent")),
                    capacity=int(payload.get("capacity", 1)),
                    ttl_seconds=None if payload.get("ttl_seconds") is None else float(payload["ttl_seconds"]),
                    purpose=str(payload.get("purpose", "")),
                    timeout=timeout_val,
                )); return
            if path == "/api/coord/semaphore_release":
                self._send(200, services_module.APP.services.semaphore_release(
                    name=str(payload.get("name", "")),
                    lease_id=str(payload.get("lease_id", "")),
                    owner=str(payload.get("owner", "")),
                )); return
            if path == "/api/coord/semaphore_status":
                self._send(200, services_module.APP.services.semaphore_status(
                    name=payload.get("name"),
                )); return
            if path == "/api/coord/session_briefing":
                self._send(200, services_module.APP.services.session_briefing(
                    include=payload.get("include"),
                    root=str(payload.get("root", "")),
                )); return
            if services_module.handle_post_plan(self, payload, path, services_module.APP):
                return
            if 'post_eval_suite_1' in post_route_ids:
                self._send(200, services_module.APP.services.eval_suite(payload)); return
            if 'post_prompt_eval_1' in post_route_ids:
                self._send(200, services_module.APP.services.prompt_eval(payload)); return
            if 'post_eval_drift_1' in post_route_ids:
                self._send(200, services_module.APP.services.eval_drift(payload)); return
            if 'post_circular_dependencies_1' in post_route_ids:
                self._send(200, services_module.APP.services.circular_dependencies(str(payload.get("root", ".")), language=str(payload.get("language", "python")))); return
            if 'post_generate_types_1' in post_route_ids:
                if set(payload) - {"root", "path"}:
                    self._send(
                        400,
                        {
                            "success": False,
                            "error": "generate_types accepts only root and path",
                            "terminal": True,
                            "retryable": False,
                        },
                    )
                    return
                root = payload.get("root", ".")
                source_path = payload.get("path")
                if not isinstance(root, str) or not isinstance(source_path, str) or not source_path:
                    self._send(
                        400,
                        {
                            "success": False,
                            "error": "generate_types requires string root and nonempty path",
                            "terminal": True,
                            "retryable": False,
                        },
                    )
                    return
                self._send(200, services_module.APP.services.generate_types(root, source_path)); return
            if 'post_complexity_1' in post_route_ids:
                self._send(200, services_module.APP.services.code_complexity(
                    str(payload.get("root", ".")), path=payload.get("path"),
                    max_results=int(payload.get("max_results", 20)), include_tests=bool(payload.get("include_tests", False))
                )); return
            if 'post_api_spec_1' in post_route_ids:
                page_options = {key: payload[key] for key in ("limit", "offset", "expected_revision") if key in payload}
                result = services_module.APP.services.extract_api_spec(
                    str(payload.get("root", ".")), framework=payload.get("framework"), **page_options,
                )
                self._send_service_result(result); return
            if 'post_dependency_slice_1' in post_route_ids:
                self._send_service_result(services_module.APP.services.slice_dependency_graph(str(payload.get("root", ".")), str(payload.get("symbol", "")), path=payload.get("path"), depth=2 if payload.get("depth") is None else payload["depth"])); return
            if 'post_migration_drift_1' in post_route_ids:
                self._send(200, services_module.APP.services.migration_drift(str(payload.get("root", ".")), db_path=payload.get("db_path"))); return
            if 'post_package_audit_1' in post_route_ids:
                self._send(200, services_module.APP.services.package_audit(str(payload.get("root", ".")), lockfile_path=payload.get("lockfile_path"))); return
            if 'post_repo_structural_search_1' in post_route_ids:
                result = services_module.APP.services.structural_search(
                    str(payload.get("root", ".")), str(payload.get("pattern", "")),
                    path=payload.get("path"),
                    max_results=payload.get("max_results", 30),
                    file_offset=payload.get("offset", 0),
                    match_offset=payload.get("match_offset", 0),
                    expected_revision=payload.get("expected_revision"),
                )
                self._send_service_result(result); return
            if 'post_context_budget_1' in post_route_ids:
                self._send(200, services_module.APP.services.context_budget(str(payload.get("root", ".")), files=payload.get("files"), max_tokens=int(payload.get("max_tokens", 4000)))); return
            if 'post_ingest_document_1' in post_route_ids:
                self._send(200, services_module.APP.rag.ingest_document(root=payload["root"], workspace=payload.get("workspace", ""), content=str(payload.get("content", "")), title=str(payload.get("title", "")), metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None)); return
            if 'post_ingest_diagram_1' in post_route_ids:
                if "path" in payload:
                    self._send(400, {"success": False, "error": "ingest_diagram accepts image_path; path is not an alias", "terminal": True, "retryable": False}); return
                self._send(200, services_module.APP.rag.ingest_diagram(root=payload["root"], workspace=payload.get("workspace", ""), image_path=str(payload.get("image_path", "")), caption=str(payload.get("caption", "")), metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None)); return
            # Optional Ollama/OpenAI protocol proxy. Local AI applies
            # the same shared exact cache + single-flight before the Ollama queue.
            if 'post_chat_1' in post_route_ids:
                if payload.get("stream") is True:
                    self._send(400, {"error": "streaming is intentionally disabled through the affinity queue"}); return
                repository_root = None
                if "root" in payload:
                    if not self._bind_repository_root_payload(payload):
                        return
                    repository_root = payload.pop("root")
                evidence = None
                if "evidence_ids" in payload:
                    from .opencode_gateway import validate_repository_evidence_ids
                    try:
                        if not repository_root:
                            raise ValueError("repository evidence_ids require an authorized root")
                        evidence = validate_repository_evidence_ids(payload.pop("evidence_ids"))
                    except ValueError as exc:
                        self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
                        return
                result = services_module.APP.services.proxy_request(
                    path, payload, source=f"proxy:{path}", repository_root=repository_root,
                    **({"repository_evidence_ids": evidence} if evidence is not None else {}),
                )
                self._send(_proxy_result_status(result), result); return

            self._send(404, {"error": "not found"})
        except services_module.QueueFullError as exc:
            admission = exc.admission if isinstance(exc.admission, dict) else {}
            reason = str(admission.get("reason") or getattr(exc, "reason", "queue_limit"))
            admission_state = str(admission.get("state") or getattr(exc, "admission_state", "rejected"))
            logger = getattr(services_module.APP, "logger", None)
            if logger is not None:
                logger.warning("queue full path=%s reason=%s admission_state=%s", path, reason, admission_state)
            self._send(429, {
                "success": False,
                "error": str(exc),
                "status_code": 429,
                "error_code": reason,
                "admission_state": admission_state,
                "retryable": bool(exc.retryable),
                "terminal": bool(exc.terminal),
            })
        except services_module.ModelUnavailableError as exc:
            logger = getattr(services_module.APP, "logger", None)
            if logger is not None:
                logger.warning("model unavailable path=%s error=%s", path, exc)
            self._send(503, {"success": False, "error": str(exc), "status_code": 503, "retryable": True})
        except (ValueError, TypeError, services_module.RequestBodyError) as exc:
            logger = getattr(services_module.APP, "logger", None)
            if logger is not None:
                logger.warning("invalid request payload path=%s error=%s", path, exc)
            self._send(400, {"success": False, "error": str(exc), "status_code": 400, "terminal": True, "retryable": False})
        except KeyError as exc:
            logger = getattr(services_module.APP, "logger", None)
            if logger is not None:
                logger.warning("resource not found path=%s key=%s", path, exc)
            self._send(404, {"success": False, "error": str(exc), "status_code": 404, "terminal": True, "retryable": False})
        except PermissionError:
            logger = getattr(services_module.APP, "logger", None)
            if logger is not None:
                logger.warning("permission denied path=%s", path)
            self._send(403, {
                "success": False,
                "error": "permission denied",
                "error_code": "permission_denied",
                "status_code": 403,
                "terminal": True,
                "retryable": False,
            })
        except Exception as exc:
            if services_module._is_client_disconnect(exc):
                self._finish_debug_trace(499, {"success": False, "terminal": True}, error="client disconnected")
                self._close_trace_context()
                return
            elif services_module.is_busy_error(exc):
                self._send_database_locked()
                return
            logger = getattr(services_module.APP, "logger", None)
            if logger is not None:
                services_module._log_http_failure(
                    logger, "POST", path, exc,
                    request_id=str(getattr(self, "_trace_request_id", "")),
                )
            try:
                self._send(500, {
                    "success": False,
                    "error": "internal server error",
                    "error_code": "internal_error",
                    "terminal": True,
                    "retryable": False,
                })
            except Exception:
                pass
