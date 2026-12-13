"""features.py — config-aware feature detection for Local AI Hub.

FeatureSet reads the merged config once and exposes clean boolean/string
attributes that drive dynamic MCP descriptions, policy text generation, and
internal routing decisions.  Nothing here makes network calls or touches disk
beyond the already-loaded config dict.
"""
from __future__ import annotations

from typing import Any

from local_ai_hub.model_capability_matrix import (
    ASSIST_PROMPT_CONTRACT_ID, ASSIST_OUTPUT_SCHEMAS, REPOSITORY_SEARCH_PURPOSE,
)
from local_ai_hub.operation_contracts import (
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    capability_definition,
    capability_minimum_profile,
    capability_profile_available,
    operation_actions,
    operation_enabled,
)


def rollout_feature_enabled(config: dict[str, Any], name: str) -> bool:
    """Enable a rollout capability only for an explicit TOML boolean true."""
    if not isinstance(config, dict) or isinstance(name, bool) or not isinstance(name, str):
        return False
    features = config.get("features", {})
    return isinstance(features, dict) and features.get(name) is True


class FeatureSet:
    """Stable, read-only snapshot of which hub features are active.

    All attributes are derived from the merged config dict that is already
    built by :func:`local_ai_hub.config.load_config` before the hub starts.
    Instantiate once at module load time and share the instance.
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        clean_cfg = cfg if isinstance(cfg, dict) else {}
        def _tbl(k: str) -> dict[str, Any]:
            v = clean_cfg.get(k)
            return v if isinstance(v, dict) else {}

        ci = _tbl("code_intelligence")
        feat = _tbl("features")
        mdl = _tbl("models")
        sub = _tbl("ollama_subagents")
        cmd = _tbl("commands")
        tok = _tbl("token_saving")
        art = _tbl("artifacts")
        prep = _tbl("preprocessing")
        work = _tbl("work_orchestrator")
        hardware = _tbl("hardware")
        speculative = _tbl("speculative_lint")
        detected_hardware = _tbl("_hardware")

        # Primary tool toggles
        self.status: bool = bool(feat.get("status", True))
        self.repo: bool = bool(feat.get("repo", True))
        self.commands: bool = bool(feat.get("commands", True)) and bool(cmd.get("enabled", True))
        self.coord: bool = bool(feat.get("coord", True))
        self.artifacts: bool = (
            bool(feat.get("artifacts", True))
            and bool(art.get("enabled", True))
            and bool(tok.get("compact_responses", True))
        )
        self.rag: bool = bool(feat.get("rag", True))
        self.async_jobs: bool = _tbl("async_jobs").get("enabled", False) is True
        # Startup ownership and permission to use an existing backend are
        # independent: an externally managed Ollama may already be online.
        ollama_table = _tbl("ollama")
        if "enabled" in ollama_table:
            self.ollama: bool = ollama_table["enabled"] is True
        else:
            self.ollama: bool = True
        llama = _tbl("llama_cpp")
        llama_mode = str(llama.get("mode", "off")).strip().lower()
        llama_models = llama.get("models") if isinstance(llama.get("models"), dict) else {}
        # An explicitly configured external auto route is hardware independent;
        # endpoint validity and health are checked by LlamaCppRouter at use time.
        self.llama_cpp: bool = bool(llama_models) and llama_mode in {"on", "auto"}
        self.tasks: bool = (
            bool(feat.get("tasks", True))
            and bool(feat.get("local_models", True))
            and (self.ollama or self.llama_cpp)
        )
        vision_model = mdl.get("vision", "qwen3-vl:4b")
        vision_model_is_valid = (
            type(vision_model) is str
            and bool(vision_model)
            and vision_model.strip() == vision_model
            and "\x00" not in vision_model
        )
        self.vision: bool = self.tasks and bool(feat.get("vision", True)) and vision_model_is_valid

        # Code-intelligence backends
        self.code_intelligence: bool = self.repo and bool(feat.get("code_intelligence", True)) and bool(ci.get("enabled", True))
        self.serena: bool = self.code_intelligence and bool(ci.get("serena_enabled", True))
        # Preprocessing & Subagents & Agent OS & Laya
        self.preprocessing: bool = self.repo and bool(feat.get("preprocessing", True)) and bool(prep.get("enabled", True))
        self.subagents: bool = self.tasks and bool(feat.get("subagents", True)) and bool(sub.get("enabled", True))
        self.agent_os: bool = self.coord and bool(feat.get("agent_os", True))
        self.work_orchestrator: bool = self.tasks and self.commands and self.coord and bool(feat.get("work_orchestrator", True)) and bool(work.get("enabled", True))
        laya_cfg = _tbl("laya")
        self.laya_enabled: bool = bool(laya_cfg.get("enabled", True))
        self.laya: bool = self.laya_enabled
        # load_config resolves auto-detection and overrides into `_hardware`.
        # Prefer that effective profile; raw user config is a conservative
        # fallback for isolated builders and hand-authored test fixtures.
        profile = detected_hardware.get("profile", hardware.get("profile", "low"))
        self.hardware_profile: str = profile if type(profile) is str and profile in HARDWARE_PROFILE_ORDER else "low"
        self.bounded_work_tier: bool = capability_profile_available(
            self.hardware_profile, capability_minimum_profile("local_ai_work", "submit")
        )
        self.local_semantic_analysis: bool = rollout_feature_enabled(clean_cfg, "local_semantic_analysis")
        self.semantic_capability: dict[str, Any] = {"state": "grey", "routes": []}
        self.semantic_qualified_actions: tuple[str, ...] = ()
        self.local_code_generation_qualified: bool = rollout_feature_enabled(clean_cfg, "local_code_generation")
        self.local_code_generation_opt_in: bool = self.local_code_generation_qualified
        self.code_generation_qualified_actions: tuple[str, ...] = ()
        self.local_automation_qualified: bool = rollout_feature_enabled(clean_cfg, "local_automation")
        self.local_vision_qualified: bool = rollout_feature_enabled(clean_cfg, "local_vision") and self.vision
        self.local_vision_opt_in: bool = rollout_feature_enabled(clean_cfg, "local_vision")
        self.vision_capability: dict[str, Any] = {"state": "grey", "routes": []}
        transcription_cfg = _tbl("transcription")
        self.transcription_enabled: bool = transcription_cfg.get("enabled", True) is not False
        self.transcription_task_enabled: bool = self.tasks
        self.transcription_capability: dict[str, Any] = {"state": "grey", "routes": []}
        self.local_transcription_qualified: bool = False
        self.local_embedding_retrieval_qualified: bool = False
        self.embedding_retrieval_capability: dict[str, Any] = {"state": "grey", "routes": []}
        self.local_reranking_opt_in: bool = rollout_feature_enabled(clean_cfg, "local_reranking")
        self.local_reranking_qualified: bool = False
        self.reranking_capability: dict[str, Any] = {"state": "grey", "reason": "insufficient_retrieval_evidence", "routes": []}
        self.reranker_qualification: dict[str, Any] | None = None
        self.bounded_work_opt_in: bool = rollout_feature_enabled(clean_cfg, "bounded_local_work")
        self.bounded_work_qualified: bool = False
        self.search_summaries_opt_in: bool = rollout_feature_enabled(clean_cfg, "search_summaries")
        self.search_summaries_tier_enabled: bool = self.tasks and self.search_summaries_opt_in and capability_profile_available(
            self.hardware_profile, capability_minimum_profile("local_ai_repo", "search_summaries")
        )
        self.search_summaries: bool = False

        # Cost-bearing rollout capabilities start disabled. Use strict identity so
        # malformed config values cannot accidentally enable writes or persistence.
        self.enriched_search: bool = rollout_feature_enabled(cfg, "enriched_search")
        self.batch_replacement: bool = rollout_feature_enabled(cfg, "batch_replacement")
        self.diagnostic_artifacts: bool = rollout_feature_enabled(cfg, "diagnostic_artifacts")
        self.local_diagnostic_dispatch: bool = rollout_feature_enabled(cfg, "local_diagnostic_dispatch")
        self.speculative_lint: bool = bool(speculative.get("enabled", False)) if isinstance(speculative, dict) else False

        def _model_str(val: Any, default: str) -> str:
            if type(val) is not str or not val or val.strip() != val or "\x00" in val:
                return default
            return val

        # A local model name or profile gate cannot qualify narrow semantics.
        # This projection is resolved from verified task and host evidence, and
        # is rechecked by the service at request time.
        manifest = clean_cfg.get("_assist_manifest", {})
        self.assist_manifest: dict[str, Any] = dict(manifest) if isinstance(manifest, dict) else {}
        manifest_tasks = self.assist_manifest.get("tasks", {})
        manifest_tasks = manifest_tasks if isinstance(manifest_tasks, dict) else {}
        self.assist_kinds: tuple[str, ...] = tuple(
            kind for kind in ("classify", "extract", "summarize")
            if isinstance(manifest_tasks.get(kind), dict)
            and manifest_tasks[kind].get("state") == "green"
            and bool(manifest_tasks[kind].get("routes"))
        )
        execution_manifest = clean_cfg.get("_execution_manifest")
        self.execution_manifest: dict[str, Any] | None = (
            dict(execution_manifest) if isinstance(execution_manifest, dict) else None
        )
        self.bounded_work_qualified = bool(
            self.bounded_work_tier and self.work_orchestrator and self.bounded_work_opt_in
            and self.execution_manifest is not None
            and self.model_task_available("bounded_local_work", purpose="local_ai_work.submit")
        )
        self.capability_generation = (
            str(self.execution_manifest.get("generation_id", ""))
            if self.execution_manifest is not None else "portable"
        )
        if self.execution_manifest is not None:
            tasks = self.execution_manifest.get("tasks", {})
            self.assist_manifest = self.execution_manifest
            self.assist_kinds = tuple(
                kind for kind in ("classify", "extract", "summarize")
                if isinstance(tasks, dict) and isinstance(tasks.get(kind), dict)
                and tasks[kind].get("state") == "green" and tasks[kind].get("routes")
            )
            self.laya = self.laya and self.model_task_available("laya_advice")
            self.local_reranking_qualified = self.local_reranking_qualified and self.model_task_available("reranking")
            self.search_summaries = self.search_summaries and self.model_task_available("search_summaries")

        # Model names — used in descriptions and routing
        self.fast_model: str = _model_str(mdl.get("fast_code"), "qwen2.5-coder:3b")
        self.smart_model: str = _model_str(mdl.get("heavy_code"), "qwen2.5-coder:3b")
        self.reasoning_model: str = _model_str(mdl.get("reasoning"), "qwen2.5-coder:7b")
        self.general_model: str = _model_str(mdl.get("general"), self.smart_model)
        self.background_model: str = _model_str(mdl.get("background_code"), "qwen2.5-coder:0.5b")
        self.vision_model: str = vision_model if self.vision else ""
        self.embedding_model: str = _model_str(mdl.get("embedding"), "BAAI/bge-small-en-v1.5")
        self.reranker_model: str = _model_str(mdl.get("reranker"), "BAAI/bge-reranker-v2-m3")
        manifest_capabilities = self.assist_manifest.get("capabilities", {})
        manifest_capabilities = manifest_capabilities if isinstance(manifest_capabilities, dict) else {}
        semantic_cell = manifest_capabilities.get("semantic_analysis", {})
        self.semantic_capability = semantic_cell if isinstance(semantic_cell, dict) else self.semantic_capability
        semantic_routes = self.semantic_capability.get("routes", [])
        semantic_tasks = {"local_ai_task:reason": "reason",
                          "local_ai_repo:review_diff": "review_diff",
                          "local_ai_repo:solve": "solve"}
        self.semantic_qualified_actions = tuple(
            operation for operation, task_kind in semantic_tasks.items()
            if self.semantic_capability.get("state") == "green" and isinstance(semantic_routes, list)
            and any(isinstance(route, dict) and route.get("action") == task_kind for route in semantic_routes)
        )
        vision_cell = manifest_capabilities.get("vision", {})
        if isinstance(vision_cell, dict) and vision_cell:
            self.vision_capability = vision_cell
            vision_routes = vision_cell.get("routes", [])
            self.local_vision_qualified = bool(
                self.local_vision_opt_in and self.vision and vision_cell.get("state") == "green"
                and isinstance(vision_routes, list) and vision_routes
                and all(isinstance(route, dict) and route.get("model") == self.vision_model for route in vision_routes)
            )
        elif self.execution_manifest is not None:
            self.local_vision_qualified = False
        transcription_cell = manifest_capabilities.get("transcription", {})
        self.transcription_capability = transcription_cell if isinstance(transcription_cell, dict) else self.transcription_capability
        transcription_routes = self.transcription_capability.get("routes", [])
        self.local_transcription_qualified = bool(
            self.transcription_enabled and self.transcription_task_enabled
            and self.transcription_capability.get("state") == "green"
            and isinstance(transcription_routes, list) and transcription_routes
        )
        embedding_cell = manifest_capabilities.get("embedding_retrieval", {})
        self.embedding_retrieval_capability = embedding_cell if isinstance(embedding_cell, dict) else self.embedding_retrieval_capability
        embedding_routes = self.embedding_retrieval_capability.get("routes", [])
        self.local_embedding_retrieval_qualified = bool(
            self.rag and self.embedding_retrieval_capability.get("state") == "green"
            and isinstance(embedding_routes, list) and embedding_routes
        )
        code_generation_cell = manifest_capabilities.get("code_generation", {})
        if isinstance(code_generation_cell, dict) and code_generation_cell.get("state") == "green":
            code_routes = code_generation_cell.get("routes", [])
            if self.local_code_generation_opt_in and isinstance(code_routes, list):
                self.code_generation_qualified_actions = tuple(sorted({
                    route["action"] for route in code_routes
                    if isinstance(route, dict) and route.get("action") in {"complete_code", "scaffold"}
                }))
        reranking_cell = manifest_capabilities.get("reranking", {})
        self.reranking_capability = reranking_cell if isinstance(reranking_cell, dict) else self.reranking_capability
        reranking_routes = self.reranking_capability.get("routes", [])
        if self.reranking_capability.get("state") == "green" and isinstance(reranking_routes, list):
            route = next((route for route in reranking_routes
                          if isinstance(route, dict)
                          and route.get("model") == self.reranker_model
                          and isinstance(route.get("model_digest"), str)
                          and isinstance(route.get("receipt_id"), str)), None)
            if route is not None:
                self.reranker_qualification = {
                    **route, "generation_id": self.assist_manifest.get("generation_id"),
                }
        self.local_reranking_qualified = bool(
            self.local_reranking_opt_in and self.rag and self.reranker_qualification
        )
        summarize_cell = manifest_tasks.get("summarize", {})
        summarize_routes = summarize_cell.get("routes", []) if isinstance(summarize_cell, dict) else []
        self.repository_search_summary_qualified: bool = bool(
            self.tasks and isinstance(summarize_cell, dict) and summarize_cell.get("state") == "green"
            and any(
                isinstance(route, dict)
                and route.get("purpose") == REPOSITORY_SEARCH_PURPOSE
                and route.get("language") == "*"
                and route.get("output_schema_id") == ASSIST_OUTPUT_SCHEMAS["summarize"]
                and route.get("prompt_contract_id") == ASSIST_PROMPT_CONTRACT_ID
                for route in summarize_routes
            )
        )
        self.search_summaries: bool = self.search_summaries_tier_enabled and self.repository_search_summary_qualified

        # Named advisory subagent profiles defined in config
        profiles_cfg = sub.get("profiles")
        if isinstance(profiles_cfg, dict) and profiles_cfg:
            self.subagent_profiles: tuple[str, ...] = tuple(
                k
                for k in profiles_cfg.keys()
                if type(k) is str and k and k.strip() == k and "\x00" not in k
            )
        else:
            self.subagent_profiles = ("qwen-explorer", "qwen-drafter", "qwen-critic")

    # ------------------------------------------------------------------
    # Convenience predicates & collections
    # ------------------------------------------------------------------

    def has_semantic(self) -> bool:
        """True if semantic backend (Serena) is on."""
        return self.serena

    def has_any_model(self) -> bool:
        """True if any local-model execution is possible."""
        return (self.ollama or self.llama_cpp) and bool(self.fast_model)

    def model_task_available(self, kind: str, *, purpose: str = "") -> bool:
        """Project reviewed routes; portable source catalogs are not installations."""
        if self.execution_manifest is None:
            return True
        tasks = self.execution_manifest.get("tasks", {})
        cell = tasks.get(kind, {}) if isinstance(tasks, dict) else {}
        if not isinstance(cell, dict) or cell.get("state") != "green":
            return False
        routes = cell.get("routes", ())
        if not isinstance(routes, (tuple, list)):
            return False
        return any(
            isinstance(route, dict) and (not purpose or route.get("purpose") == purpose)
            for route in routes
        )

    def operation_qualified(self, tool: str, action: str) -> bool:
        if self.execution_manifest is None:
            return True
        from .model_capability_matrix import TASK_ACTIONS

        kinds = [kind for kind, operations in TASK_ACTIONS.items() if (tool, action) in operations]
        if not kinds:
            return True
        purpose = "" if action == "assist" else f"{tool}.{action}"
        return any(self.model_task_available(kind, purpose=purpose) for kind in kinds)

    def capability_status(self) -> dict[str, dict[str, Any]]:
        """Return evidence states separately from current operational availability."""
        def _state_from_cell(cell: dict[str, Any]) -> str:
            state = cell.get("state")
            if state == "green":
                return "green"
            if state == "red" and cell.get("reason") in {
                "latency_budget_exceeded", "retrieval_evaluation_failed",
                "semantic_evaluation_failed", "vision_evaluation_failed",
                "transcription_evaluation_failed", "evaluation_failed",
            }:
                return "red"
            return "grey"

        declarations = {
            "search_summaries": ("local_ai_repo", "search_summaries", self.search_summaries),
            "semantic_analysis": ("local_ai_task", "reason", self.tasks and self.local_semantic_analysis),
            "repository_review": ("local_ai_repo", "review_diff", self.repo and self.tasks and self.local_semantic_analysis),
            "cross_file_design": ("local_ai_repo", "solve", self.repo and self.tasks and self.local_semantic_analysis),
            "vision": ("local_ai_task", "vision", self.tasks and self.local_vision_qualified),
            "transcription": ("local_ai_task", "transcribe", self.transcription_task_enabled and self.transcription_enabled),
            "code_generation": ("local_ai_task", "scaffold", self.tasks and self.local_code_generation_qualified),
            "automation": ("local_ai_task", "automation", self.tasks and self.local_automation_qualified),
            "reranking": ("local_ai_rag", "rerank", self.rag and self.local_reranking_qualified),
            "bounded_local_work": ("local_ai_work", "submit", self.bounded_work_qualified),
        }
        result: dict[str, dict[str, Any]] = {}
        for capability_id, (tool, action, enabled) in declarations.items():
            minimum = capability_minimum_profile(tool, action)
            definition = capability_definition(tool, action)
            tier_ok = capability_profile_available(self.hardware_profile, minimum)
            qualified = self.operation_qualified(tool, action)
            if capability_id == "bounded_local_work":
                qualified = bool(
                    self.execution_manifest is not None
                    and self.model_task_available("bounded_local_work", purpose="local_ai_work.submit")
                )
            semantic_capability = capability_id in {"semantic_analysis", "repository_review", "cross_file_design"}
            vision_capability = capability_id == "vision"
            transcription_capability = capability_id == "transcription"
            semantic_action = {
                "semantic_analysis": "local_ai_task:reason",
                "repository_review": "local_ai_repo:review_diff",
                "cross_file_design": "local_ai_repo:solve",
            }.get(capability_id)
            if semantic_capability and (
                self.execution_manifest is not None or self.semantic_capability.get("state") != "grey"
                or self.semantic_capability.get("routes")
            ):
                qualified = qualified and semantic_action in self.semantic_qualified_actions
            elif vision_capability:
                qualified = qualified and self.local_vision_qualified
            elif transcription_capability:
                qualified = qualified and self.local_transcription_qualified
            if semantic_capability:
                qualified = bool(qualified and semantic_action in self.semantic_qualified_actions)
            # Advisory reason/solve can be attempted without quality evidence.
            # Availability is not a measured model route: keep qualified and
            # provider_readiness independent.
            evidence_optional = capability_id in {"semantic_analysis", "cross_file_design"}
            usable = bool(enabled and tier_ok and (qualified or evidence_optional))
            reason = None if usable else (
                f"requires_{minimum}_profile" if not tier_ok else
                "qualification_or_feature_gate_disabled" if (
                    not enabled or (not semantic_capability and qualified)
                ) else "no_qualified_installed_route"
            )
            configured = {
                "search_summaries": self.search_summaries_opt_in,
                "semantic_analysis": self.local_semantic_analysis,
                "repository_review": self.repo and self.local_semantic_analysis,
                "cross_file_design": self.repo and self.local_semantic_analysis,
                "vision": self.vision and self.local_vision_opt_in,
                "transcription": self.transcription_enabled,
                "code_generation": self.local_code_generation_opt_in,
                "automation": self.local_automation_qualified,
                "reranking": self.rag and self.local_reranking_opt_in,
                "bounded_local_work": self.work_orchestrator and self.bounded_work_opt_in,
            }[capability_id]
            if semantic_capability:
                cell_state = _state_from_cell(self.semantic_capability)
                evidence_state = (
                    "green" if semantic_action in self.semantic_qualified_actions else
                    "red" if cell_state == "red" else "grey"
                )
            elif capability_id == "search_summaries":
                task_cells = self.assist_manifest.get("tasks", {})
                summarize_cell = task_cells.get("summarize", {}) if isinstance(task_cells, dict) else {}
                cell_state = _state_from_cell(summarize_cell) if isinstance(summarize_cell, dict) else "grey"
                evidence_state = (
                    "green" if self.repository_search_summary_qualified else
                    "red" if cell_state == "red" else "grey"
                )
            elif capability_id == "vision":
                evidence_state = _state_from_cell(self.vision_capability)
            elif capability_id == "transcription":
                evidence_state = _state_from_cell(self.transcription_capability)
            elif capability_id == "bounded_local_work":
                task_cells = self.execution_manifest.get("tasks", {}) if self.execution_manifest else {}
                work_cell = task_cells.get("bounded_local_work", {}) if isinstance(task_cells, dict) else {}
                evidence_state = _state_from_cell(work_cell) if isinstance(work_cell, dict) else "grey"
            elif capability_id == "reranking":
                evidence_state = _state_from_cell(self.reranking_capability)
            elif capability_id == "embedding_retrieval":
                evidence_state = "green" if self.local_embedding_retrieval_qualified else "grey"
            elif capability_id == "code_generation":
                capability_cells = self.assist_manifest.get("capabilities", {})
                code_generation_cell = (
                    capability_cells.get("code_generation", {})
                    if isinstance(capability_cells, dict) else {}
                )
                cell_state = _state_from_cell(code_generation_cell) if isinstance(code_generation_cell, dict) else "grey"
                evidence_state = (
                    "green" if self.code_generation_qualified_actions else
                    "red" if cell_state == "red" else "grey"
                )
            elif capability_id == "bounded_assistance":
                task_cells = self.assist_manifest.get("tasks", {})
                task_states = [
                    _state_from_cell(task_cells[kind])
                    for kind in ("classify", "extract", "summarize")
                    if isinstance(task_cells, dict) and isinstance(task_cells.get(kind), dict)
                ]
                evidence_state = (
                    "green" if self.assist_kinds else
                    "red" if task_states and all(state == "red" for state in task_states) else "grey"
                )
            else:
                evidence_state = "grey"
            if evidence_state not in {"green", "amber", "red", "grey"}:
                evidence_state = "grey"
            result[capability_id] = {
                "available": usable,
                "state": evidence_state,
                "operational_state": (
                    "available" if usable else "profile_blocked" if not tier_ok else
                    "feature_disabled" if not configured else "unqualified"
                ),
                "qualified": bool(qualified),
                "minimum_profile": minimum,
                "reason": reason,
                "backend": definition.get("backend", "local_model"),
                "feature_gate": definition.get("feature_gate"),
                "provider_readiness": "measured" if usable and qualified and self.execution_manifest is not None else "not_checked",
                "authority": definition.get("authority", "advisory"),
                "quality_gate": definition.get("quality_gate", "task_specific_review"),
                "generation_id": self.capability_generation,
            }
        reranker_cell = self.reranking_capability
        reranker_reason = reranker_cell.get("reason") if isinstance(reranker_cell.get("reason"), str) else None
        if not self.local_reranking_opt_in:
            reranker_reason = "disabled_by_operator"
        elif not self.local_reranking_qualified and not reranker_reason:
            reranker_reason = "no_qualified_reranker_route"
        result["reranking"].update(
            available=False,
            qualified=self.local_reranking_qualified,
            qualification_state=result["reranking"]["state"],
            state=("green" if self.local_reranking_qualified else
                   "red" if self.reranking_capability.get("state") == "red" else "grey"),
            operational_state=("runtime_not_ready" if self.local_reranking_qualified else
                result["reranking"]["operational_state"]),
            reason=("verified_runtime_load_required" if self.local_reranking_qualified else reranker_reason),
            provider_readiness="not_checked",
            model_digest=(self.reranker_qualification or {}).get("model_digest"),
            receipt_id=(self.reranker_qualification or {}).get("receipt_id"),
            host_fingerprint=(self.reranker_qualification or {}).get("host_fingerprint"),
        )
        result["embedding_retrieval"] = {
            "available": self.local_embedding_retrieval_qualified,
            "state": "green" if self.local_embedding_retrieval_qualified else "grey",
            "operational_state": ("available" if self.local_embedding_retrieval_qualified else
                                  "unqualified" if self.rag else "feature_disabled"),
            "reason": self.embedding_retrieval_capability.get(
                "reason", "embedding_retrieval_evidence_unavailable",
            ),
            "backend": "embedding_model",
            "feature_gate": "features.rag",
            "provider_readiness": "not_checked",
            "authority": "advisory",
            "quality_gate": "task_specific_retrieval_evaluation_and_backend_pin",
        }
        if (self.tasks and self.search_summaries_opt_in and capability_profile_available(
                self.hardware_profile, capability_minimum_profile("local_ai_repo", "search_summaries"))
                and not self.repository_search_summary_qualified):
            result["search_summaries"].update(
                available=False, state="grey", operational_state=(
                    "unqualified" if self.search_summaries_opt_in else "feature_disabled"
                ),
                reason="no_qualified_repository_search_summary_route",
            )
        codegen = result["code_generation"]
        codegen["qualified"] = bool(self.code_generation_qualified_actions)
        codegen["eligible_actions"] = list(self.code_generation_qualified_actions)
        if not self.code_generation_qualified_actions and self.local_code_generation_opt_in:
            codegen.update(available=False, state="grey", operational_state="unqualified",
                           reason="no_qualified_code_generation_route")
        elif self.code_generation_qualified_actions:
            codegen.update(reason=None if codegen["available"] else codegen["reason"])
        result["bounded_assistance"] = {
            "available": bool(self.tasks and self.assist_kinds),
            "state": "green" if self.assist_kinds else "grey",
            "operational_state": "available" if self.tasks and self.assist_kinds else "unqualified",
            "minimum_profile": "cpu",
            "provider_readiness": "measured" if self.assist_kinds else "not_checked",
            "eligible_kinds": list(self.assist_kinds),
            "reason": None if self.assist_kinds else "no_qualified_installed_route",
            "authority": "advisory",
            "backend": "local_model", "feature_gate": None,
            "quality_gate": "exact_model_task_receipt_and_host_measurement",
            "generation_id": self.capability_generation,
        }
        if self.work_orchestrator and self.bounded_work_opt_in and self.bounded_work_tier and not self.bounded_work_qualified:
            result["bounded_local_work"]["reason"] = "current_bounded_work_qualification_unavailable"
        elif result["bounded_local_work"]["available"]:
            result["bounded_local_work"]["reason"] = "explicit_scope_and_permission_checks_required"
        return result

    @property
    def enabled_tools(self) -> list[str]:
        """List of MCP tools that are enabled in this configuration."""
        return [tool for tool in OPERATION_CONTRACTS if operation_enabled(self, tool)]

    @property
    def disabled_tools(self) -> list[str]:
        """List of standard MCP tools that are disabled in this configuration."""
        all_tools = list(OPERATION_CONTRACTS)
        active = set(self.enabled_tools)
        return [t for t in all_tools if t not in active]

    def supported_repo_actions(self) -> list[str]:
        """Return list of valid local_ai_repo actions supported by active backends."""
        return list(operation_actions("local_ai_repo", self)) if operation_enabled(self, "local_ai_repo") else []

    def supported_task_actions(self) -> list[str]:
        """Return list of valid local_ai_task actions supported by active backends."""
        return list(operation_actions("local_ai_task", self)) if operation_enabled(self, "local_ai_task") else []

    def supported_coord_actions(self) -> list[str]:
        """Return list of valid local_ai_coord actions supported by active backends."""
        return list(operation_actions("local_ai_coord", self)) if operation_enabled(self, "local_ai_coord") else []

    def supported_rag_actions(self) -> list[str]:
        """Return list of valid local_ai_rag actions supported by active backends."""
        return list(operation_actions("local_ai_rag", self)) if operation_enabled(self, "local_ai_rag") else []


    def supported_status_actions(self) -> list[str]:
        """Return status detail values from the shared operation registry."""
        return list(operation_actions("local_ai_status", self)) if operation_enabled(self, "local_ai_status") else []

    def supported_work_actions(self) -> list[str]:
        """Return work-order actions from the shared operation registry."""
        actions = list(operation_actions("local_ai_work", self)) if operation_enabled(self, "local_ai_work") else []
        if not self.bounded_work_qualified:
            actions = [action for action in actions if action != "submit"]
        return actions

    def supported_artifact_actions(self) -> list[str]:
        """Return artifact actions when their feature gate is active."""
        return list(operation_actions("local_ai_artifact", self)) if operation_enabled(self, "local_ai_artifact") else []

    def semantic_hint(self) -> str:
        """Short label for the semantic action(s) available."""
        if self.serena:
            return "semantic"
        return ""

    def cheapest_path_hint(self) -> str:
        """Human-readable cheapest-first escalation path for policy text."""
        parts = ["deterministic -> code_index/search"]
        if self.has_semantic():
            parts.append(f"-> {self.semantic_hint()}")
        parts.append("-> " + "/".join(action for action in ("context", "solve") if action in self.supported_repo_actions()))
        if self.rag:
            parts.append("-> RAG")
        if self.tasks and self.has_any_model():
            parts.append(f"-> {self.fast_model} last")
        return " ".join(parts)

    def trigger_map_lines(self) -> list[str]:
        """Ordered trigger-map bullet lines for GLOBAL_POLICY and skills."""
        lines: list[str] = []
        if self.status:
            lines.append("- local inference readiness: call `local_ai_status` once when it affects the next step")
        if self.repo:
            lines.append("- every non-trivial repository task: start with indexed `local_ai_repo` evidence")
        if self.artifacts:
            lines.append("- exact located source or stored evidence: bounded `local_ai_artifact` slice/get")
        if self.coord:
            lines.append("- durable task state, shared findings, memory, or overlapping edits: `local_ai_coord`")
            if self.agent_os:
                lines.append("- when task tracking, coordination, or verification is requested or otherwise applicable, create an Agent OS task; for non-trivial tracked work, initialize/checkpoint it and verify before completion")
                lines.append("- reusable project facts: find scoped memory; record only verified findings")
                lines.append("- before repeating a failure: check scoped negative knowledge")
        if self.rag:
            lines.append("- `local_ai_rag` only after indexed repository evidence is insufficient")
        work_actions = set(self.supported_work_actions())
        if self.work_orchestrator and "submit" in work_actions:
            lines.append("- `local_ai_work(action=\"submit\")` only for explicit, qualified closed delegation; primary agent reviews handoff")
        elif self.work_orchestrator:
            lines.append("- `local_ai_work`: existing work status, wait, get and cancel actions only; submission requires a current qualified bounded-work route")
        for spec_line in self.specialized_trigger_lines():
            if any(spec_line.startswith(prefix) for prefix in (
                "- `local_ai_status`:",
                "- `local_ai_repo`: every non-trivial",
                "- `local_ai_rag`:",
                "- `local_ai_artifact`:",
                "- `local_ai_coord`: substantial task",
                "- `local_ai_work`: manage known",
            )):
                continue
            lines.append(spec_line)
        return lines

    def specialized_trigger_lines(self) -> list[str]:
        """Emit compact task triggers for enabled MCP action families only."""
        lines: list[str] = []
        if self.status:
            lines.append("- `local_ai_status`: one readiness check when local inference matters.")

        repo = set(self.supported_repo_actions())
        if repo:
            lines.append("- `local_ai_repo`: every non-trivial repo task; indexed lookup first, adaptive context for evidence gaps, targeted checks after changes.")
        if repo and self.search_summaries:
            lines.append("- Search summaries: use `summarize_results=true` only if the connected MCP schema exposes it.")
        if repo & {"patch", "revert", "batch_replace", "ast_refactor", "generate_tests", "generate_tests_for_diff", "generate_mocks", "generate_types", "type_stubs", "synthesize_rules", "split_changes", "resolve_imports", "delegate"}:
            lines.append("- `local_ai_repo` generation/mutation: explicit scoped requests only; preserve approval/review gates.")
        if repo & {"preprocess", "preprocess_status", "preprocess_refresh", "preprocess_pause", "preprocess_resume", "preprocess_cancel", "preprocess_unregister"}:
            lines.append("- `local_ai_repo` preprocessing: register unindexed roots once; maintenance actions only on request, never retries.")

        task = set(self.supported_task_actions())
        semantic = [action for action in ("review", "reason", "second_opinion", "explore", "compress", "delegate") if action in task]
        if semantic:
            lines.append(f"- `local_ai_task`: optional qualified assistance when the requested output needs it; exposed actions ({'/'.join(semantic)}), subject to privacy, authorization, backend, and quality gates.")
            lines.append(f"- Tier-available semantic actions only: `{'|'.join(semantic)}`; unavailable actions stay omitted.")
        specialties = []
        if task & {"complete_code", "scaffold"}:
            specialties.append("code")
        if "vision" in task:
            specialties.append("vision")
        if "transcribe" in task:
            specialties.append("audio")
        if task & {"browser", "automation"}:
            specialties.append("browser/desktop")
        if task & {"benchmark", "hardware_benchmark", "evaluation_record", "evaluation_report", "eval_suite", "prompt_eval", "eval_drift"}:
            specialties.append("benchmark/evaluation")
        if task & {"candidate_create", "candidate_promote", "speculative_draft"}:
            specialties.append("candidate workflows")
        if task & {"route", "batch"}:
            specialties.append("routing/batch")
        if task & {"submit", "status", "wait", "result", "cancel", "continue"}:
            specialties.append("async jobs")
        if specialties:
            lines.append(f"- `local_ai_task` specialized work ({', '.join(specialties)}): matching requests and exposed actions only.")
        async_jobs = [action for action in ("status", "wait", "result", "cancel", "continue") if action in task]
        if async_jobs:
            readiness = "; readiness uses `local_ai_status`" if self.status else ""
            lines.append(f"- `local_ai_task` async jobs ({'/'.join(async_jobs)}): require a known job ID{readiness}.")

        coord = set(self.supported_coord_actions())
        if coord:
            lines.append("- `local_ai_coord`: substantial task/plan/receipt state and scoped memory; leases for overlapping edits; boards for tracked work; shared-state tools only when coordination is needed.")
        if coord & {"task_repair_session", "task_budget_increase", "task_cleanup_worktree", "task_zombie_reap", "gpu_reservation_release", "gpu_reservation_release_authorized", "gpu_capacity_lease_release", "gpu_scheduler_capacity_lease_release", "plan_archive", "plan_task_delete", "memory_delete", "blackboard_delete"}:
            lines.append("- `local_ai_coord` repair/deletion/budget/GPU controls require action-specific authorization and audit fields.")

        if self.supported_rag_actions():
            lines.append("- `local_ai_rag`: search after indexed evidence; index only absent/stale workspaces; docsets/ingestion for explicit curation.")
        if self.supported_artifact_actions():
            lines.append("- `local_ai_artifact`: exact source/slice, get known artifact IDs, list only when an ID is unknown.")
        if self.supported_work_actions():
            lines.append("- `local_ai_work`: manage known handoffs; submit only for explicitly requested, qualified closed delegation.")
        return lines
    def recipe_lines(self) -> list[str]:
        """Guidance recipe lines reflecting active tools."""
        lines: list[str] = []
        if self.repo:
            lines.append(
                "- Recipe — Explore: on first work in a stable root, inspect project config and register with one idempotent preprocess call; use bounded indexed/source lookup for exact file or symbol facts and adaptive context when evidence is insufficient; never force-refresh or poll preprocessing."
            )
            lease_hint = " claim `local_ai_coord` leases for overlapping paths," if self.coord else ""
            contract_hint = " initialize an Agent OS contract," if self.agent_os else ""
            repo_actions = set(self.supported_repo_actions())
            analysis = '`local_ai_repo(action="solve")`' if "solve" in repo_actions else '`local_ai_repo(action="context")`'
            lines.append(f"- Recipe — Change: gather indexed evidence,{contract_hint} use {analysis} when exposed,{lease_hint} then run indexed impact/review before validation.")
        if self.repo:
            review = "`review_diff` or `security_audit`" if "review_diff" in set(self.supported_repo_actions()) else "`security_audit`"
            lines.append(f"- Recipe — Validate: run bounded repeatable commands with the host-native command tool; use {review} when relevant.")
        if self.agent_os:
            receipt_part = "attach explicit verification receipts; "
            lines.append(f"- Recipe — Agent OS Execution (Default for Non-Trivial Tasks): Initialize a task contract via `local_ai_coord(action=\"task_create\")` with concrete acceptance criteria; query task/session memory via `memory_find`; read repository knowledge via `local_ai_repo(action=\"knowledge_query\", ...)`; checkpoint milestones via `task_checkpoint`; record task/session-scoped findings via `memory_record`; publish durable repository knowledge through operator-reviewed Git workflow at `/api/repo/knowledge/manage`; prepare incident candidates with `negative_knowledge_preview` for operator-reviewed Git publication; {receipt_part}and verify completion (`verify_completion`) before closure.")
        elif self.repo:
            lines.append("- Recipe — Validate: run validation commands natively, review changes with `review_diff` or `security_audit`.")
        if self.rag:
            lines.append("- Recipe — Retrieve: use `local_ai_rag` only after deterministic/indexed paths are exhausted.")
        lines.append("- Apply the matching Hub route by default. Skip only when irrelevant, unavailable in the active schema/config, or fresh sufficient evidence already exists; after one terminal Hub failure, use one bounded native fallback and continue without retries.")
        return lines

    def selection_guide(self, *, include_task_actions: bool = True) -> str:
        """Single-sentence selection guide for GLOBAL_POLICY and skills."""
        parts: list[str] = []
        if self.repo:
            actions = set(self.supported_repo_actions())
            review = "including `review_diff` and `security_audit`" if "review_diff" in actions else "including `security_audit`"
            parts.append(f"`local_ai_repo` for bounded repository facts and checks ({review})")
        if self.tasks and self.has_any_model():
            if include_task_actions:
                actions = self.supported_task_actions()
                parts.append(f"`local_ai_task` for exposed bounded local actions ({'|'.join(actions)})")
            else:
                parts.append("`local_ai_task` for exposed bounded local actions (see tier-available actions above)")
        if self.work_orchestrator and "submit" in self.supported_work_actions():
            parts.append("`local_ai_work` only for explicitly requested closed delegation with primary-agent review")
        elif self.work_orchestrator:
            parts.append("`local_ai_work` for existing work status and recovery only")
        if self.rag:
            parts.append("`local_ai_rag` only after cheaper indexed evidence")
        if self.artifacts:
            parts.append("`local_ai_artifact` for exact slices")
        if self.coord:
            parts.append("`local_ai_coord` for leases/memos and Agent OS task, memory, context, and verification workflows" if self.agent_os else "`local_ai_coord` for leases/memos")
        if not parts:
            return "Selection guide: use native agent tools."
        return "Selection guide: " + ", ".join(parts) + "."

    # ------------------------------------------------------------------
    # Factory
    # ------------------------------------------------------------------

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "FeatureSet":
        """Construct from merged config with current bounded-assist evidence."""
        if isinstance(cfg, dict) and cfg.get("_assist_evidence_path"):
            from .model_capability_matrix import load_assist_manifest, load_execution_manifest

            cfg = {
                **cfg,
                "_execution_manifest": load_execution_manifest(cfg),
                "_assist_manifest": load_assist_manifest(cfg),
            }
        return cls(cfg)
