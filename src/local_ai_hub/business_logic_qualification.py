"""Read-only, explicit preflight for a paired business-page model evaluation.

The generic task qualification runner does not own the dedicated preprocessing
execution route or its recipe. This module never runs it, creates observations,
or grants a capability. A prepared pair still needs a dedicated live adapter.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any
from types import SimpleNamespace

from .business_logic_acceptance import blind_packet, digest, extract_candidate
from .execution_admission import model_input_tokens
from .features import feature_allowed
from .model_policy import ModelExecutionPolicy, preprocessing_generation_route
from .operational_mode import OperationalModeSnapshot
from .preprocess_cards import (PROJECT_PROMPT_VERSION, _business_page_system,
                               _fit_project_business_prompt, _project_business_generation_schema)
from .preprocess_controls import PreprocessControlsMixin

_SOURCE_SCHEMA = "hub.business_synthesis.paired_qualification_source_manifest.v1"


def prepare_business_synthesis_pair(
    manifest: dict[str, Any], inventories: dict[str, Any], *, config: dict[str, Any],
    mode: OperationalModeSnapshot | None, max_calls: int, max_input_tokens: int,
    max_output_tokens: int, timeout_seconds: int, citation_retry_round: int = 0,
) -> dict[str, Any]:
    """Plan identical canonical page inputs without a runtime or a capability receipt.

    Inventories are explicit, immutable-source-verified candidate batches, not
    gold labels. No automatic extraction, filesystem access or dispatch is
    performed. Missing evidence is a typed gap, never a model true negative.
    A static policy fit is not a live resource or operational-mode admission.
    """
    report: dict[str, Any] = {
        "schema": "business_synthesis_pair_preflight.v1",
        "scope": "business_synthesis",
        "route": preprocessing_generation_route("preprocess:project_business_page"),
        "prompt_version": PROJECT_PROMPT_VERSION,
        "success": False, "input_ready": False, "operation_not_started": True,
        "qualified": False, "live_admission": "not_checked", "physical_calls": 0,
        "independent_review_required": True, "cases": [],
    }

    def blocked(code: str) -> dict[str, Any]:
        return {**report, "error_code": code}

    if (type(max_calls) is not int or not 2 <= max_calls <= 40
            or type(max_input_tokens) is not int or not 1 <= max_input_tokens <= 40 * 65536
            or type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 40 * 4096
            or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600
            or type(citation_retry_round) is not int or citation_retry_round not in (0, 2)):
        return blocked("invalid_pair_budget")
    if (not isinstance(mode, OperationalModeSnapshot) or mode.degraded
            or mode.mode not in ("active", "preprocessing")):
        return blocked("operational_mode_blocked")
    if not isinstance(config, dict):
        return blocked("invalid_pair_configuration")
    report.update(declared_mode=mode.mode, declared_mode_revision=mode.revision)
    prep = config.get("preprocessing", {})
    if not isinstance(prep, dict) or prep.get("enabled", True) is not True or not feature_allowed(config, "preprocessing"):
        return blocked("preprocessing_disabled")
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    if not (graph.primary_model and graph.cascade_enabled and graph.fallback_enabled
            and graph.refiner_model and graph.refiner_model != graph.primary_model):
        return blocked("configured_business_pair_unavailable")
    aliases = (graph.primary_model, graph.refiner_model)
    if any(len(model) > 256 for model in aliases):
        return blocked("invalid_pair_configuration")
    output = prep.get("project_business_logic_output_tokens", 1400)
    if type(output) is not int or not 32 <= output <= 4096:
        return blocked("invalid_business_output_budget")
    if not isinstance(manifest, dict) or manifest.get("schema") != _SOURCE_SCHEMA:
        return blocked("invalid_source_manifest")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= 20 or not isinstance(inventories, dict):
        return blocked("invalid_source_manifest")
    if len(cases) * 2 > max_calls or len(cases) * 2 * output > max_output_tokens:
        return blocked("pair_budget_exceeded")

    # Bind the original source-only review envelope before any prompt packing.
    # No expected labels or model-predicted values enter the preflight.
    source_manifest, drafts, groups = {}, [], set()
    total_bytes = 0
    try:
        for case in cases:
            key, group, language = (case[k] for k in ("case_id", "group", "language"))
            if (any(type(x) is not str or not x.strip() or len(x) > 160 for x in (key, group, language))
                    or key in source_manifest):
                raise ValueError("invalid case identity")
            files = case["source_files"]
            if not isinstance(files, dict) or not 1 <= len(files) <= 64:
                raise ValueError("invalid source files")
            actual = {}
            for path, content in files.items():
                if not isinstance(content, str) or len(content) > 2 * 1024 * 1024:
                    raise ValueError("invalid source file")
                raw = content.encode("utf-8")
                total_bytes += len(raw)
                if len(raw) > 2 * 1024 * 1024 or total_bytes > 16 * 1024 * 1024:
                    raise ValueError("source bundle exceeds size limit")
                actual[path] = hashlib.sha256(raw).hexdigest()
            if actual != case.get("source_sha256"):
                raise ValueError("source digest mismatch")
            source_manifest[key] = actual
            groups.add(group)
            drafts.append({"case_id": key, "language": language, "source_files": files,
                           "business_logic": {"epistemic_class": "llm_draft", "status": "evidence_only",
                                              "evidence": []}})
        revision = digest({"cases": source_manifest})
        packet = blind_packet(extract_candidate({"revision": revision, "prediction_scope": "model_synthesis",
                                                 "drafts": drafts}))
        if (revision != manifest.get("source_manifest_revision")
                or digest(packet) != manifest.get("source_packet_sha256")
                or packet != manifest.get("blind_packet")):
            raise ValueError("source packet mismatch")
        if set(inventories) - set(source_manifest):
            raise ValueError("unknown inventory case")
    except (KeyError, TypeError, ValueError, UnicodeError, OverflowError):
        return blocked("source_manifest_mismatch")
    report.update(source_manifest_revision=revision, source_packet_sha256=digest(packet),
                  group_count=len(groups), models=list(aliases), citation_retry_round=citation_retry_round,
                  planned_max_calls=len(cases) * 2, output_tokens_per_call=output,
                  planned_max_output_tokens=len(cases) * 2 * output, timeout_seconds=timeout_seconds)
    missing = [key for key in source_manifest if key not in inventories]
    if missing:
        report["missing_inventory_case_ids"] = missing
        return blocked("source_evidence_required")

    # Actual project/page admission still has to recheck mode revision, worker
    # recipe, provider/identity, foreground pressure, live policy and resource
    # ownership. The static counterpart here is intentionally conservative.
    from .preprocess import PROJECT_SCHEMA
    policy = ModelExecutionPolicy(config)
    system = _business_page_system(citation_retry_round)
    batch_limit = 16 if citation_retry_round == 0 else 4
    operator_budget = config.get("execution_budget", {})
    limits = operator_budget.get("limits", {}) if isinstance(operator_budget, dict) else None
    if not isinstance(limits, dict):
        return blocked("invalid_pair_budget")
    def allowed(name: str, amount: int) -> bool:
        value = limits.get(name)
        return name not in limits or (type(value) is int and value >= amount
                                      or type(value) is float and math.isfinite(value) and value >= amount)

    if not allowed("max_model_calls", 1) or not allowed("max_output_tokens", output):
        return blocked("operator_request_budget_exceeded")
    try:
        profiles = [policy.profile(model, role="background", background=True, output_tokens=output)
                    for model in aliases]
    except (TypeError, ValueError, OverflowError):
        return blocked("configured_context_unavailable")
    report["static_prompt_budgets"] = [profile.prompt_budget_tokens for profile in profiles]
    total_input = 0
    for case, source_draft in zip(cases, drafts):
        key = case["case_id"]
        report["blocked_case_id"] = key
        inventory = inventories[key]
        evidence = inventory.get("evidence") if isinstance(inventory, dict) else None
        if not isinstance(evidence, list) or not evidence:
            report["cases"].append({"case_id": key, "status": "no_model_input"})
            return blocked("source_evidence_required")
        if (len(evidence) > batch_limit or not isinstance(inventory.get("coverage"), dict)
                or inventory.get("status") != "evidence_only"):
            return blocked("invalid_canonical_batch")
        try:
            # The original inventory stays unchanged for the production prompt.
            # Verify its exact source spans against the immutable source packet
            # using the review owner's existing validator, without creating gold.
            if len(json.dumps(inventory, ensure_ascii=False, allow_nan=False)) > 160000:
                return blocked("invalid_canonical_batch")
            observed = []
            for item in evidence:
                if isinstance(item, dict) and item.get("freshness", "matching_source") != "matching_source":
                    return blocked("stale_or_unavailable_evidence")
                if (not isinstance(item, dict) or type(item.get("id")) is not str or not item["id"]
                        or type(item.get("statement")) is not str or not item["statement"].strip()):
                    raise ValueError("canonical evidence required")
                observed.append({**item, "freshness": "matching_source"})
            extract_candidate({"revision": revision, "prediction_scope": "model_synthesis", "drafts": [
                {**source_draft, "business_logic": {**source_draft["business_logic"], "evidence": observed}}
            ]})
            ids = {item["id"] for item in evidence}
            fitted = [_fit_project_business_prompt(
                {}, {}, [], inventory, lambda n, group: _project_business_generation_schema(PROJECT_SCHEMA, n, group),
                policy, model, system, output,
            ) for model in aliases]
        except (KeyError, TypeError, ValueError, UnicodeError):
            return blocked("invalid_canonical_evidence")
        if (any(item is None or item[1] != ids for item in fitted)
                or fitted[0] != fitted[1]):
            return blocked("identical_complete_input_does_not_fit")
        prompt, _, schema = fitted[0]
        input_tokens = model_input_tokens({"prompt": prompt, "system": system, "format": schema})
        if (any(input_tokens > profile.prompt_budget_tokens for profile in profiles)
                or not allowed("max_input_tokens", input_tokens)
                or not allowed("max_input_tokens_per_call", input_tokens)):
            return blocked("operator_request_budget_exceeded")
        total_input += 2 * input_tokens
        if total_input > max_input_tokens:
            return blocked("pair_budget_exceeded")
        report["cases"].append({"case_id": key, "status": "identical_input",
                                "evidence_count": len(ids), "evidence_sha256": digest(evidence),
                                "source_group": case["group"],
                                "input_tokens_per_call": input_tokens, "prompt_sha256": digest(prompt),
                                "schema_sha256": digest(schema)})
    report.pop("blocked_case_id", None)
    result = {**report, "input_ready": True, "planned_input_tokens": total_input,
              "system_sha256": digest(system), "temperature": 0.2, "think": False,
              "error_code": "business_synthesis_live_adapter_unsupported"}
    return {**result, "plan_sha256": digest(result)}
