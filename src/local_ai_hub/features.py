"""features.py — config-aware feature detection for Local AI Hub.

FeatureSet reads the merged config once and exposes clean boolean/string
attributes that drive dynamic MCP descriptions, policy text generation, and
internal routing decisions.  Nothing here makes network calls or touches disk
beyond the already-loaded config dict.
"""
from __future__ import annotations

from typing import Any
import re

from local_ai_hub.model_capability_matrix import (
    ASSIST_PROMPT_CONTRACT_ID, ASSIST_OUTPUT_SCHEMAS, REPOSITORY_SEARCH_PURPOSE,
)
from local_ai_hub.operation_contracts import (
    ASYNC_JOB_ACTIONS,
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    capability_definition,
    capability_minimum_profile,
    capability_profile_available,
    operation_actions,
    operation_enabled,
)


def evaluation_routes(cell: Any) -> list[dict[str, Any]]:
    """Keep optional evaluation metadata out of the dispatch path."""
    routes = cell.get("routes") if isinstance(cell, dict) else None
    if not isinstance(routes, (list, tuple)):
        return []
    return [route for route in routes if isinstance(route, dict)]


def project_runtime_capabilities(capabilities: dict[str, dict[str, Any]], reranker: Any) -> dict[str, dict[str, Any]]:
    """Project the configured reranker against the existing runtime without loading it."""
    reranking = capabilities.get("reranking")
    if reranking is None:
        return capabilities
    if reranking.get("operational_state") == "feature_disabled":
        reranking["provider_readiness"] = "disabled"
        return capabilities
    is_enabled = getattr(reranker, "is_enabled", None)
    try:
        enabled = callable(is_enabled) and is_enabled()
        if callable(is_enabled) and type(enabled) is not bool:
            raise TypeError("invalid enablement state")
    except Exception:
        reranking.update(available=False, operational_state="runtime_not_ready",
                         reason="reranker_probe_failed", provider_readiness="unknown")
        return capabilities
    available = bool(reranking.get("available")) and enabled
    is_loaded = getattr(reranker, "is_loaded", None)
    readiness = "not_checked"
    if enabled and callable(is_loaded):
        try:
            readiness = "loaded" if is_loaded() else "not_checked"
        except Exception:
            readiness = "unknown"
    missing = bool(reranking.get("available")) and not callable(is_enabled)
    reranking.update(
        available=available,
        operational_state="available" if available else "backend_unavailable" if missing else "feature_disabled",
        reason=None if available else "reranker_backend_unavailable" if missing else reranking.get("reason") or "reranker_disabled",
        provider_readiness=readiness if enabled else "unavailable" if missing else "disabled",
    )
    return capabilities


def rollout_feature_enabled(config: dict[str, Any], name: str) -> bool:
    """Enable a rollout capability only for an explicit TOML boolean true."""
    if not isinstance(config, dict) or isinstance(name, bool) or not isinstance(name, str):
        return False
    features = config.get("features", {})
    return isinstance(features, dict) and features.get(name) is True


def feature_allowed(config: dict[str, Any], name: str) -> bool:
    """Default-on feature with an explicit operator opt-out."""
    if not isinstance(config, dict) or not isinstance(name, str) or not name:
        return False
    features = config.get("features", {})
    return isinstance(features, dict) and features.get(name, True) is True


SUBAGENT_PROFILE_NAMES = ("qwen-explorer", "qwen-drafter", "qwen-critic")


def available_subagent_profile_names(profiles: Any) -> tuple[str, ...]:
    """Include configured advisory profiles and the built-in defaults."""
    table = profiles if isinstance(profiles, dict) else {}
    names = (*SUBAGENT_PROFILE_NAMES, *(name for name in table if valid_subagent_profile_name(name)
                                      and name not in SUBAGENT_PROFILE_NAMES))
    return tuple(name for name in names
                 if not isinstance(table.get(name), dict)
                 or table[name].get("enabled", True) is True)


def valid_subagent_profile_name(name: Any) -> bool:
    return isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) is not None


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
        art = _tbl("artifacts")
        prep = _tbl("preprocessing")
        work = _tbl("work_orchestrator")
        hardware = _tbl("hardware")
        speculative = _tbl("speculative_lint")
        detected_hardware = _tbl("_hardware")

        # Primary tool toggles
        self.status: bool = feat.get("status", True) is True
        self.repo: bool = feat.get("repo", True) is True
        self.commands: bool = feat.get("commands", True) is True and cmd.get("enabled", True) is True
        self.coord: bool = feat.get("coord", True) is True
        self.artifacts: bool = (
            feat.get("artifacts", True) is True and art.get("enabled", True) is True
        )
        self.rag: bool = feat.get("rag", True) is True
        self.async_jobs: bool = _tbl("async_jobs").get("enabled", True) is True
        # Startup ownership and permission to use an existing backend are
        # independent: an externally managed Ollama may already be online.
        ollama_table = _tbl("ollama")
        self.ollama: bool = ollama_table.get("enabled", True) is True
        llama = _tbl("llama_cpp")
        llama_mode = str(llama.get("mode", "off")).strip().lower()
        raw_llama_models = llama.get("models")
        llama_models = raw_llama_models if isinstance(raw_llama_models, dict) else {}
        # An explicitly configured external auto route is hardware independent;
        # endpoint validity and health are checked by LlamaCppRouter at use time.
        llama_enabled = llama_mode in {"on", "auto"}
        # In mixed mode the router deliberately rejects leftover mappings that
        # are not in its managed logical model list. Mirror that static scope.
        from local_ai_hub.managed_routes import (loopback_url, managed_cuda_admission, managed_model_names,
                                                 managed_model_scope, mapped_native_model_excluded)
        from local_ai_hub.basalt_routes import configured_basalt_routes, is_basalt_model_id
        llama_allowed = set(managed_model_names(llama)) if managed_model_scope(llama) else set(llama_models)
        # Dispatch reserves these identities for Basalt even if a stale
        # Ollama/llama.cpp declaration exists. Do not advertise that fallback.
        llama_routes = {name for name in llama_allowed if llama_enabled and not is_basalt_model_id(name)
                        and isinstance(llama_models.get(name), dict)
                        and loopback_url(llama_models[name].get("url"))}
        self.llama_cpp: bool = bool(llama_routes)
        basalt_cfg = _tbl("basalt")
        basalt_inventory = detected_hardware.get("basalt", {})
        basalt_models = {}
        if isinstance(basalt_inventory, dict) and basalt_inventory.get("compatible") is True and basalt_inventory.get("candidate"):
            basalt_models = configured_basalt_routes({"basalt": basalt_cfg})
        basalt_routes = set(basalt_models)
        self.basalt: bool = bool(basalt_routes)
        self.task_tool_available: bool = bool(feat.get("tasks", True))
        self.task_tools_enabled: bool = self.task_tool_available and feat.get("local_models", True) is True
        text_roles = ("fast_code", "heavy_code", "reasoning", "general", "opencode")
        def valid_model(value: Any) -> bool:
            return isinstance(value, str) and bool(value) and value == value.strip() and "\x00" not in value

        # Declarations are not readiness evidence. Resolve the same foreground
        # identities as runtime routing; background/preprocessing-only roles,
        # an enabled provider, or a deferred inventory are not text routes.
        from .router import ModelRouter

        router = ModelRouter(clean_cfg)
        resolved_text = {role: router.model_for_role(role) for role in text_roles}
        magnitude_cfg = _tbl("magnitude")
        magnitude_model = magnitude_cfg.get("model") if magnitude_cfg.get("enabled") is True else None
        configured_text = {
            role: model for role, model in resolved_text.items()
            if model and (model in basalt_routes or (valid_model(magnitude_model) and model == magnitude_model)
                          or (not is_basalt_model_id(model) and (model in llama_routes or (
                              self.ollama and not mapped_native_model_excluded(llama, model)))))
        }
        self._text_route_configured = bool(configured_text)
        self._configured_text_models = tuple(dict.fromkeys(configured_text.values()))
        self.tasks: bool = self.task_tools_enabled and self._text_route_configured

        # Respect both the selected profile and the physical capacity class
        # when actual inventory is present. Never use free VRAM, residency,
        # transient load or operational mode for this static projection.
        profile = detected_hardware.get("profile", hardware.get("profile", "low"))
        self.hardware_profile: str = profile if type(profile) is str and profile in HARDWARE_PROFILE_ORDER else "low"
        self.text_capability_profile = self.hardware_profile
        gpus = detected_hardware.get("gpus")
        if detected_hardware.get("inventory_deferred") is not True and isinstance(gpus, list):
            from .hardware import choose_profile
            ram = detected_hardware.get("ram", {})
            ram_gb = ram.get("total_gb", 0) if isinstance(ram, dict) else 0
            physical_profile = choose_profile(gpus, ram_gb)
            self.text_capability_profile = min(
                self.hardware_profile, physical_profile, key=HARDWARE_PROFILE_ORDER.index,
            )
        # Configured text routes stay discoverable on CPU and low profiles.
        # The registry minimum and per-request resource admission decide whether
        # a particular operation can run; a generic balanced tier is not proof.
        self.complex_text_enabled: bool = self.tasks
        self.deterministic_compression = _tbl("deterministic").get("compression", True) is True
        vision_model = mdl.get("vision", "")
        vision_model_is_valid = (
            type(vision_model) is str
            and bool(vision_model)
            and vision_model.strip() == vision_model
            and "\x00" not in vision_model
        )
        # A named default selects its route. Without one, an explicit model
        # can still use the configured Ollama backend and is checked at runtime.
        basalt_vision = False
        if vision_model_is_valid and vision_model in basalt_routes:
            route = basalt_models.get(vision_model, {}) if isinstance(basalt_models, dict) else {}
            basalt_vision = route.get("allow_images", basalt_cfg.get("allow_images")) is True
        native_vision = vision_model_is_valid and vision_model in llama_routes
        managed_lazy_vision = (vision_model_is_valid and llama.get("lazy_load_models") is True
                               and managed_cuda_admission(llama)
                               and vision_model in managed_model_names(llama))
        if native_vision and managed_lazy_vision:
            # The exclusive managed CUDA runtime requires a pinned local model
            # and projector. External routes still establish capability at use;
            # this declaration check deliberately does not read or load assets.
            route = llama_models[vision_model]
            from .llama_cpp_runtime import catalog_pinned_model_entry
            try:
                route = catalog_pinned_model_entry(vision_model, route)
            except ValueError:
                route = {}
            native_vision = all(valid_model(route.get(key)) for key in (
                "model_filename", "model_sha256", "mmproj_filename", "mmproj_sha256",
            )) and all(
                len(route[key]) == 64 and all(ch in "0123456789abcdef" for ch in route[key])
                for key in ("model_sha256", "mmproj_sha256")
            )
        if vision_model_is_valid and (is_basalt_model_id(vision_model) or vision_model in basalt_routes):
            vision_route = basalt_vision
        elif managed_lazy_vision:
            # This exact alias is owned by the lazy native route, with no
            # Ollama fallback. A separate Ollama provider cannot supply its projector.
            vision_route = native_vision
        else:
            vision_route = native_vision or (self.ollama and not mapped_native_model_excluded(llama, vision_model))
        self.vision: bool = (
            self.task_tools_enabled and feat.get("vision", True) is True
            and (vision_route if vision_model_is_valid else
                 type(vision_model) is str and vision_model == "" and self.ollama)
        )

        # Code-intelligence backends
        self.code_intelligence: bool = (self.repo and feat.get("code_intelligence", True) is True
                                        and ci.get("enabled", True) is True)
        self.serena: bool = self.code_intelligence and ci.get("serena_enabled", True) is True
        # Preprocessing & Subagents & Agent OS & Laya
        self.preprocessing: bool = (self.repo and feat.get("preprocessing", True) is True
                                    and prep.get("enabled", True) is True)
        self.subagent_profiles = available_subagent_profile_names(sub.get("profiles"))
        self.subagents: bool = (self.tasks and feature_allowed(clean_cfg, "subagents")
                                and sub.get("enabled", True) is True and bool(self.subagent_profiles))
        self.agent_os: bool = self.coord and bool(feat.get("agent_os", True))
        # Existing work orders remain inspectable and cancellable when new
        # model or command execution is disabled.
        self.work_orchestrator: bool = (feat.get("work_orchestrator", True) is True
                                        and work.get("enabled", True) is True)
        laya_cfg = _tbl("laya")
        self.laya_enabled: bool = bool(laya_cfg.get("enabled", True))
        self.laya: bool = self.laya_enabled
        self.semantic_capability: dict[str, Any] = {"state": "grey", "routes": []}
        self.semantic_qualified_actions: tuple[str, ...] = ()
        # These actions return proposals. The serving runtime handles actual
        # model availability and resource admission for each request.
        self.code_generation_enabled: bool = self.tasks
        self.code_generation_actions: tuple[str, ...] = (
            ("complete_code", "scaffold", "speculative_draft") if self.code_generation_enabled else ()
        )
        automation_cfg = _tbl("automation")
        self.automation_enabled: bool = self.task_tool_available and automation_cfg.get("enabled", False) is True
        self.vision_capability: dict[str, Any] = {"state": "grey", "routes": []}
        transcription_cfg = _tbl("transcription")
        self.transcription_enabled: bool = transcription_cfg.get("enabled", True) is True
        # Whisper has its own runtime and does not require a text-model backend.
        self.transcription_task_enabled: bool = self.task_tools_enabled
        # Cancellation remains reachable for an existing job after its
        # execution backend or new-job submission has been disabled.
        self.transcription_capability: dict[str, Any] = {"state": "grey", "routes": []}
        embedding_value = mdl.get("embedding", "configured")
        reranker_value = mdl.get("reranker", "configured")
        embedding_configured = isinstance(embedding_value, str) and bool(embedding_value.strip()) and "\x00" not in embedding_value
        reranker_configured = isinstance(reranker_value, str) and bool(reranker_value.strip()) and "\x00" not in reranker_value
        retrieval_disabled = None
        if not self.rag:
            retrieval_disabled = "rag_disabled"
        elif feat.get("local_models", True) is not True:
            retrieval_disabled = "local_models_disabled"
        self.embedding_disabled_reason = retrieval_disabled
        if not retrieval_disabled and not embedding_configured:
            self.embedding_disabled_reason = "embedding_model_unconfigured"
        self.embedding_retrieval_enabled = self.embedding_disabled_reason is None
        self.embedding_retrieval_capability: dict[str, Any] = {"state": "grey", "routes": []}
        self.reranking_disabled_reason = retrieval_disabled
        if not retrieval_disabled:
            if feat.get("reranker", True) is not True:
                self.reranking_disabled_reason = "reranker_disabled"
            elif not reranker_configured:
                self.reranking_disabled_reason = "reranker_model_unconfigured"
        self.reranking_enabled = self.reranking_disabled_reason is None
        self.reranking_capability: dict[str, Any] = {"state": "grey", "reason": "insufficient_retrieval_evidence", "routes": []}
        # This is an operator opt-out. The orchestrator's own enablement and
        # per-request scope/permissions still apply when the flag is absent.
        self.bounded_work_allowed: bool = feature_allowed(clean_cfg, "bounded_local_work")
        self.bounded_work_enabled: bool = False
        # Optional model summaries need a configured bounded-assistance route.
        # Exact deterministic repository search remains available independently.
        self.search_summaries: bool = self.repo and self.tasks

        # Explicit requests can use these features unless the operator disabled
        # them. Mutation authorization is still checked by the write service.
        self.enriched_search: bool = feature_allowed(cfg, "enriched_search")
        self.batch_replacement: bool = feature_allowed(cfg, "batch_replacement")
        self.diagnostic_artifacts: bool = rollout_feature_enabled(cfg, "diagnostic_artifacts")
        self.local_diagnostic_dispatch: bool = rollout_feature_enabled(cfg, "local_diagnostic_dispatch")
        self.speculative_lint: bool = (
            speculative.get("enabled", False) is True and feature_allowed(clean_cfg, "speculative_lint")
        )

        def _model_str(val: Any, default: str) -> str:
            if type(val) is not str or not val or val.strip() != val or "\x00" in val:
                return default
            return val

        # Bounded supplied-text assistance is available with any configured
        # local text route. Evaluation evidence is useful status metadata, not
        # an execution prerequisite for an advisory response.
        manifest = clean_cfg.get("_assist_manifest", {})
        self.assist_manifest: dict[str, Any] = dict(manifest) if isinstance(manifest, dict) else {}
        self.assist_kinds: tuple[str, ...] = (
            ("classify", "extract", "summarize") if self.tasks else ()
        )
        execution_manifest = clean_cfg.get("_execution_manifest")
        self.execution_manifest: dict[str, Any] | None = (
            dict(execution_manifest) if isinstance(execution_manifest, dict) else None
        )
        self.bounded_work_minimum_profile = capability_minimum_profile("local_ai_work", "submit")
        self.bounded_work_profile_available = capability_profile_available(
            self.text_capability_profile, self.bounded_work_minimum_profile,
        )
        self.bounded_work_enabled = bool(
            self.work_orchestrator and self.bounded_work_allowed and self.tasks
            and self.bounded_work_profile_available
        )
        self.capability_generation = (
            str(self.execution_manifest.get("generation_id", ""))
            if self.execution_manifest is not None else "portable"
        )
        if self.execution_manifest is not None:
            # Older callers may supply only the execution projection.
            # A separately resolved assist projection contains different cells.
            if not isinstance(clean_cfg.get("_assist_manifest"), dict):
                self.assist_manifest = self.execution_manifest

        # Preserve resolved configured role identities for status. Guidance
        # below selects only names with a configured provider route.
        self.fast_model = resolved_text["fast_code"]
        self.smart_model = resolved_text["heavy_code"]
        self.reasoning_model = resolved_text["reasoning"]
        self.general_model = resolved_text["general"]
        self.background_model = router.model_for_role("background_code")
        self.vision_model: str = vision_model if self.vision and vision_model_is_valid else ""
        self.embedding_model: str = _model_str(mdl.get("embedding"), "" if "embedding" in mdl else "BAAI/bge-small-en-v1.5")
        self.reranker_model: str = _model_str(mdl.get("reranker"), "" if "reranker" in mdl else "BAAI/bge-reranker-v2-m3")
        manifest_capabilities = self.assist_manifest.get("capabilities", {})
        manifest_capabilities = manifest_capabilities if isinstance(manifest_capabilities, dict) else {}
        semantic_cell = manifest_capabilities.get("semantic_analysis", {})
        self.semantic_capability = semantic_cell if isinstance(semantic_cell, dict) else self.semantic_capability
        semantic_routes = evaluation_routes(self.semantic_capability)
        semantic_tasks = {"local_ai_repo:delegate": "delegate",
                          "local_ai_task:reason": "reason",
                          "local_ai_repo:review_diff": "review_diff",
                          "local_ai_repo:solve": "solve"}
        self.semantic_qualified_actions = tuple(
            operation for operation, task_kind in semantic_tasks.items()
            if self.semantic_capability.get("state") == "green"
            and any(route.get("action") == task_kind for route in semantic_routes)
        )
        vision_cell = manifest_capabilities.get("vision", {})
        if isinstance(vision_cell, dict) and vision_cell:
            self.vision_capability = vision_cell
        transcription_cell = manifest_capabilities.get("transcription", {})
        self.transcription_capability = transcription_cell if isinstance(transcription_cell, dict) else self.transcription_capability
        embedding_cell = manifest_capabilities.get("embedding_retrieval", {})
        self.embedding_retrieval_capability = embedding_cell if isinstance(embedding_cell, dict) else self.embedding_retrieval_capability
        reranking_cell = manifest_capabilities.get("reranking", {})
        self.reranking_capability = reranking_cell if isinstance(reranking_cell, dict) else self.reranking_capability
        manifest_tasks = self.assist_manifest.get("tasks", {})
        summarize_cell = manifest_tasks.get("summarize", {}) if isinstance(manifest_tasks, dict) else {}
        self.repository_search_summary_qualified: bool = bool(
            isinstance(summarize_cell, dict) and summarize_cell.get("state") == "green"
            and any(
                route.get("purpose") == REPOSITORY_SEARCH_PURPOSE
                and route.get("language") == "*"
                and route.get("output_schema_id") == ASSIST_OUTPUT_SCHEMAS["summarize"]
                and route.get("prompt_contract_id") == ASSIST_PROMPT_CONTRACT_ID
                for route in evaluation_routes(summarize_cell)
            )
        )


    # ------------------------------------------------------------------
    # Convenience predicates & collections
    # ------------------------------------------------------------------

    def has_semantic(self) -> bool:
        """True if semantic backend (Serena) is on."""
        return self.serena

    def has_any_model(self) -> bool:
        """True if any local-model execution is possible."""
        return self._text_route_configured

    def model_task_available(self, kind: str, *, purpose: str = "") -> bool:
        """Report configured model availability; runtime checks the actual route."""
        independent = {
            "embedding": self.embedding_retrieval_enabled,
            "reranking": self.reranking_enabled,
            "transcription": self.transcription_task_enabled and self.transcription_enabled,
            "laya_advice": self.laya_enabled,
            "speculative_lint": self.speculative_lint and self.commands,
            "bounded_local_work": self.bounded_work_enabled,
            "vision": self.vision,
            "code_generation": self.code_generation_enabled,
        }
        if kind in independent:
            return bool(independent[kind])
        if kind in {"classify", "extract", "summarize", "compress"}:
            return self.tasks
        return self.complex_text_enabled

    def bounded_work_admission_error(self, action: str) -> dict[str, Any]:
        """Consistent refusal for new/continued bounded work; existing reads are separate."""
        operation = "submission" if action == "submit" else "continuation"
        result: dict[str, Any] = {
            "success": False, "unsupported": True, "status_code": 403,
            "error_code": "bounded_work_disabled", "terminal": True, "retryable": False,
            "error": f"bounded local work {operation} is disabled in configuration",
        }
        if not self.bounded_work_profile_available:
            result.update(
                error=f"bounded local work {operation} requires an effective {self.bounded_work_minimum_profile} or higher profile",
                reason="hardware_profile_below_minimum",
                minimum_profile=self.bounded_work_minimum_profile,
                effective_profile=self.text_capability_profile,
            )
        return result

    def operation_enabled(self, tool: str, action: str) -> bool:
        if not capability_profile_available(self.hardware_profile, capability_minimum_profile(tool, action)):
            return False
        if tool == "local_ai_task" and action == "automation":
            # The broker enforces operator enablement and the concrete target,
            # session and action policy; model evaluation is not authorization.
            return self.automation_enabled
        if tool == "local_ai_task" and action == "vision":
            # Named specialist configuration and static hardware capacity
            # gate discovery; runtime verifies its actual image route.
            return self.vision
        if tool == "local_ai_task" and action == "transcribe":
            # Whisper verifies its installed local model and enforces request
            # resource limits at execution time. Evaluation receipts report
            # quality; they do not decide whether transcription is available.
            return self.transcription_task_enabled and self.transcription_enabled
        if tool == "local_ai_task" and action in {"status", "wait", "result", "cancel"}:
            # Disabling new submissions must leave existing jobs manageable.
            return self.task_tool_available
        if tool == "local_ai_task" and action == "browser":
            # Capture uses the browser bridge and its network policy.
            return self.task_tool_available
        if tool == "local_ai_task" and action in {
            "evaluation_record", "evaluation_report",
            "candidate_create", "candidate_advance", "candidate_promote",
        }:
            # Stored evidence and signed candidate decisions do not run a model.
            return self.task_tool_available
        if tool == "local_ai_task" and action in {"submit", "retry"}:
            # Do not advertise new execution when every job kind is disabled.
            # Existing lifecycle operations above remain available.
            return self.task_tool_available and self.async_jobs and any(
                self.async_job_action_enabled(kind) for kind in ASYNC_JOB_ACTIONS
            )
        if tool == "local_ai_task" and action == "speculative_lint":
            # Local validation uses the command runner, not a text model.
            return self.speculative_lint and self.commands
        if tool == "local_ai_task" and action == "route":
            # Exact-line lexical routing works without a configured selector.
            return self.task_tool_available
        if tool == "local_ai_task" and action == "prompt_eval":
            # Template substitution and token estimation do not invoke a model.
            return self.task_tool_available
        if tool == "local_ai_task" and action == "compress" and self.deterministic_compression:
            # Repetitive logs can be compressed without a text provider.
            return self.task_tool_available
        if tool == "local_ai_repo" and action == "route":
            return self.repo
        if tool == "local_ai_task" and not self.tasks:
            return False
        if tool == "local_ai_task" and action in {"complete_code", "scaffold", "speculative_draft"}:
            return self.code_generation_enabled
        if tool == "local_ai_repo" and action == "review_diff":
            # AST review and scope inspection work without a text model.
            # Model-backed async review still requires a configured text route.
            return self.repo
        if tool == "local_ai_repo" and action in {"delegate", "solve"}:
            return self.repo and self.tasks
        if tool == "local_ai_repo" and action in {"generate_tests", "generate_tests_for_diff"}:
            return self.repo and self.code_generation_enabled
        if tool == "local_ai_work":
            if action in {"submit", "continue"}:
                return self.bounded_work_enabled
            # Existing orders can still be inspected or cancelled.
            return action in {"status", "wait", "get", "cancel"}
        if capability_definition(tool, action).get("advisory_only") is True:
            return self.tasks
        if self.execution_manifest is None:
            return True
        from .model_capability_matrix import TASK_ACTIONS

        kinds = [kind for kind, operations in TASK_ACTIONS.items() if (tool, action) in operations]
        if not kinds:
            return True
        purpose = "" if action == "assist" else f"{tool}.{action}"
        return any(self.model_task_available(kind, purpose=purpose) for kind in kinds)

    def async_job_action_enabled(self, action: str) -> bool:
        """Check the capability used by an asynchronous job, including local-only jobs."""
        if action == "rag_index":
            return self.rag
        if action == "review_diff":
            # The async job selector does not constrain review to AST mode.
            # Direct deterministic review remains available on every tier.
            return self.tasks and self.operation_enabled("local_ai_repo", action)
        if action in {"delegate", "reason", "review", "second_opinion", "compress",
                      "route", "batch", "speculative_lint"}:
            return self.operation_enabled("local_ai_task", action)
        return False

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

        def _red_reason(cell: dict[str, Any]) -> str | None:
            if _state_from_cell(cell) != "red":
                return None
            reason = cell.get("reason")
            return reason if isinstance(reason, str) else None

        declarations = {
            "search_summaries": ("local_ai_repo", "search_summaries", self.search_summaries),
            "semantic_analysis": ("local_ai_repo", "delegate", self.repo and self.tasks),
            "advisory_text": ("local_ai_task", "reason", self.tasks),
            "repository_review": ("local_ai_repo", "review_diff", self.repo and self.tasks),
            "cross_file_design": ("local_ai_repo", "solve", self.repo and self.tasks),
            "vision": ("local_ai_task", "vision", self.vision),
            "transcription": ("local_ai_task", "transcribe", self.transcription_task_enabled and self.transcription_enabled),
            "code_generation": ("local_ai_task", "complete_code", self.code_generation_enabled),
            "automation": ("local_ai_task", "automation", self.automation_enabled),
            "reranking": ("local_ai_rag", "rerank", self.reranking_enabled),
            "bounded_local_work": ("local_ai_work", "submit", self.bounded_work_enabled),
        }
        result: dict[str, dict[str, Any]] = {}
        for capability_id, (tool, action, enabled) in declarations.items():
            complex_capability = capability_id in {
                "semantic_analysis", "advisory_text", "repository_review",
                "cross_file_design", "vision", "code_generation", "bounded_local_work",
            }
            minimum = capability_minimum_profile(tool, action)
            definition = capability_definition(tool, action)
            semantic_capability = capability_id in {"semantic_analysis", "repository_review", "cross_file_design"}
            semantic_action = {
                "semantic_analysis": "local_ai_repo:delegate",
                "repository_review": "local_ai_repo:review_diff",
                "cross_file_design": "local_ai_repo:solve",
            }.get(capability_id)
            # Evaluation describes prior output quality; feature availability is
            # configuration, and actual provider/resources are checked at dispatch.
            profile_allowed = capability_profile_available(
                self.text_capability_profile if complex_capability else self.hardware_profile, minimum,
            )
            usable = bool(enabled) and profile_allowed
            missing_text_route = (
                (complex_capability and capability_id != "vision" or capability_id == "search_summaries")
                and self.task_tools_enabled and not self._text_route_configured
            )
            reason = (
                None if usable else "hardware_profile_below_minimum" if not profile_allowed else
                "no_configured_local_model" if missing_text_route else
                "feature_disabled"
            )
            evidence_reason: str | None = None
            if semantic_capability:
                cell_state = _state_from_cell(self.semantic_capability)
                evidence_reason = _red_reason(self.semantic_capability)
                evidence_state = (
                    "green" if semantic_action in self.semantic_qualified_actions else
                    "red" if cell_state == "red" else "grey"
                )
            elif capability_id == "search_summaries":
                task_cells = self.assist_manifest.get("tasks", {})
                summarize_cell = task_cells.get("summarize", {}) if isinstance(task_cells, dict) else {}
                cell_state = _state_from_cell(summarize_cell) if isinstance(summarize_cell, dict) else "grey"
                if cell_state == "red" and isinstance(summarize_cell, dict):
                    candidate_reason = summarize_cell.get("reason")
                    if isinstance(candidate_reason, str):
                        evidence_reason = candidate_reason
                evidence_state = (
                    "green" if self.repository_search_summary_qualified else
                    "red" if cell_state == "red" else "grey"
                )
            elif capability_id == "vision":
                evidence_state = _state_from_cell(self.vision_capability)
                evidence_reason = _red_reason(self.vision_capability)
            elif capability_id == "transcription":
                evidence_state = _state_from_cell(self.transcription_capability)
                evidence_reason = _red_reason(self.transcription_capability)
            elif capability_id == "bounded_local_work":
                task_cells = self.execution_manifest.get("tasks", {}) if self.execution_manifest else {}
                work_cell = task_cells.get("bounded_local_work", {}) if isinstance(task_cells, dict) else {}
                evidence_state = _state_from_cell(work_cell) if isinstance(work_cell, dict) else "grey"
                evidence_reason = _red_reason(work_cell) if isinstance(work_cell, dict) else None
            elif capability_id == "reranking":
                evidence_state = _state_from_cell(self.reranking_capability)
                evidence_reason = _red_reason(self.reranking_capability)
            else:
                evidence_state = "grey"
            if evidence_state not in {"green", "amber", "red", "grey"}:
                evidence_state = "grey"
            result[capability_id] = {
                "available": usable,
                "state": evidence_state,
                "operational_state": "available" if usable else "feature_disabled",
                "minimum_profile": minimum,
                "reason": reason,
                # Historical evaluation is independent of operational availability.
                "evidence_reason": evidence_reason,
                "backend": definition.get("backend", "local_model"),
                "feature_gate": definition.get("feature_gate"),
                # Evaluation receipts describe prior quality; they do not prove
                # that the provider/model is ready on this request.
                "provider_readiness": "not_checked",
                "authority": definition.get("authority", "advisory"),
                "generation_id": self.capability_generation,
            }
        if not self.reranking_enabled:
            result["reranking"]["reason"] = self.reranking_disabled_reason or "reranker_disabled"
        result["embedding_retrieval"] = {
            "available": self.embedding_retrieval_enabled,
            "state": _state_from_cell(self.embedding_retrieval_capability),
            "evidence_reason": _red_reason(self.embedding_retrieval_capability),
            "generation_id": self.capability_generation,
            "operational_state": "available" if self.embedding_retrieval_enabled else "feature_disabled",
            "reason": self.embedding_disabled_reason,
            "backend": "embedding_model",
            "feature_gate": "features.rag",
            "provider_readiness": "not_checked",
            "authority": "advisory",
        }
        codegen = result["code_generation"]
        codegen.update(
            available=self.code_generation_enabled,
            state="grey",
            operational_state="available" if self.code_generation_enabled else "feature_disabled",
            eligible_actions=list(self.code_generation_actions),
            feature_gate=None,
            provider_readiness="not_checked",
            reason=None if self.code_generation_enabled else codegen["reason"],
        )
        advisory_text = result["advisory_text"]
        advisory_actions = [
            action for action in ("delegate", "explore", "reason", "review", "second_opinion", "continue", "batch")
            if action in self.supported_task_actions()
        ]
        advisory_text.update(
            available=self.tasks and bool(advisory_actions),
            state="grey",
            operational_state="available" if advisory_actions and self.tasks else "feature_disabled",
            eligible_actions=advisory_actions,
            feature_gate=None,
            provider_readiness="not_checked",
            reason=None if self.tasks and advisory_actions else advisory_text["reason"],
        )
        bounded = result["bounded_local_work"]
        bounded.update(
            eligible_actions=["submit", "continue"] if self.bounded_work_enabled else [],
            reason=None if self.bounded_work_enabled else bounded["reason"],
        )
        assist_available = bool(self.tasks and self.has_any_model())
        assist_operational_state = (
            "available" if assist_available else
            "feature_disabled" if not self.task_tools_enabled else "model_unavailable"
        )
        assist_reason = (
            None if assist_available else
            "model_tasks_disabled" if not self.task_tools_enabled else
            "no_configured_local_model"
        )
        assist_tasks = self.assist_manifest.get("tasks", {})
        assist_tasks = assist_tasks if isinstance(assist_tasks, dict) else {}
        assist_evaluation_failures = [
            {"task_kind": kind, "reason": cell.get("reason")}
            for kind in ("classify", "extract", "summarize")
            if isinstance((cell := assist_tasks.get(kind)), dict)
            and cell.get("state") == "red"
        ]
        result["bounded_assistance"] = {
            "available": assist_available,
            "state": "grey",
            "operational_state": assist_operational_state,
            "minimum_profile": "cpu",
            "provider_readiness": "not_checked",
            "eligible_kinds": list(self.assist_kinds),
            "evaluation_failures": assist_evaluation_failures,
            "reason": assist_reason,
            "authority": "advisory",
            "backend": "local_model", "feature_gate": None,
            "generation_id": self.capability_generation,
        }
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
            model = self._configured_text_models[0] if self._configured_text_models else "configured local model"
            parts.append(f"-> {model} last")
        return " ".join(parts)

    def trigger_map_lines(self) -> list[str]:
        """Ordered trigger-map bullet lines for GLOBAL_POLICY and skills."""
        lines: list[str] = []
        if self.status:
            lines.append("- local inference readiness: call `local_ai_status` once when it affects the next step")
        if self.repo:
            lines.append("- `local_ai_repo`: use matching bounded repository evidence first; native source reads only for unavailable or inherently native operations")
        if self.artifacts:
            lines.append("- exact located source or stored evidence: bounded `local_ai_artifact` slice/get")
        if self.coord:
            lines.append("- durable task state, shared findings, memory, or overlapping edits: `local_ai_coord`")
            if self.agent_os:
                lines.append("- use Agent OS when substantial work needs tracking, cross-owner coordination or formal acceptance; routine solo work needs no task lifecycle")
                lines.append("- use scoped memory or negative knowledge when it helps resume work or avoid a repeated failure")
        if self.rag:
            lines.append("- `local_ai_rag` only after indexed repository evidence is insufficient")
        work_actions = set(self.supported_work_actions())
        if self.work_orchestrator and "submit" in work_actions:
            lines.append("- `local_ai_work(action=\"submit\", mode=\"bounded\")` for matching bounded delegated implementation; give an absolute root and exact paths, then review the returned diff and command results")
        elif self.work_orchestrator:
            lines.append("- `local_ai_work`: existing work status, wait, get and cancel actions only")
        for spec_line in self.specialized_trigger_lines():
            if any(spec_line.startswith(prefix) for prefix in (
                "- `local_ai_status`:",
                "- `local_ai_repo`: matching bounded",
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
            lines.append("- `local_ai_repo`: matching bounded repository evidence first; use indexed/source lookup for exact facts and adaptive context when focused evidence is insufficient.")
        if repo and self.search_summaries:
            lines.append("- Search summaries: set `summarize_results=true` only when an advisory summary is useful; exact search results remain authoritative.")
        if repo & {"patch", "revert", "batch_replace", "ast_refactor", "generate_tests", "generate_tests_for_diff", "generate_mocks", "generate_types", "type_stubs", "synthesize_rules", "split_changes", "resolve_imports", "delegate"}:
            lines.append("- `local_ai_repo` generation/mutation: explicit scoped requests only; preserve approval/review gates.")
        if repo & {"preprocess", "preprocess_status", "preprocess_refresh", "preprocess_business_logic_refresh", "preprocess_pause", "preprocess_resume", "preprocess_cancel", "preprocess_unregister"}:
            lines.append("- `local_ai_repo` preprocessing: register unindexed roots once; maintenance actions only on request, never retries.")

        task = set(self.supported_task_actions())
        semantic = [action for action in ("review", "reason", "second_opinion", "explore", "delegate") if action in task]
        if semantic:
            lines.append(f"- `local_ai_task`: matching local advisory text first when semantic work is needed; output is not model-qualified or authoritative, so verify it before relying on it. Exposed actions ({'/'.join(semantic)}).")
            lines.append(f"- Tier-available semantic actions only: `{'|'.join(semantic)}`; unavailable actions stay omitted.")
        if "assist" in task:
            lines.append("- `local_ai_task(action=\"assist\")`: bounded classify, extract or summarize of supplied text; verify advisory results.")
        if "compress" in task:
            lines.append("- `local_ai_task(action=\"compress\")`: bounded compression; prefer deterministic reduction when possible.")
        specialties = []
        if task & {"complete_code", "scaffold"}:
            specialties.append("code")
        if "vision" in task:
            specialties.append("vision")
        if "transcribe" in task:
            specialties.append("audio")
        if task & {"browser", "automation"}:
            specialties.append("browser/desktop")
        if task & {"benchmark", "hardware_benchmark", "evaluation_record", "evaluation_report", "eval_suite", "eval_drift"}:
            specialties.append("benchmark/evaluation")
        if task & {"candidate_create", "candidate_promote", "speculative_draft"}:
            specialties.append("candidate workflows")
        if task & {"route", "batch"}:
            specialties.append("routing/batch")
        if task & {"submit", "status", "wait", "result", "cancel", "retry", "continue"}:
            specialties.append("async jobs")
        if specialties:
            lines.append(f"- `local_ai_task` specialized work ({', '.join(specialties)}): matching requests and exposed actions only.")
        async_jobs = [action for action in ("status", "wait", "result", "cancel", "retry", "continue") if action in task]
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
        work_actions = self.supported_work_actions()
        if "submit" in work_actions:
            lines.append("- `local_ai_work`: manage handoffs; bounded submission uses exact paths and optional command allowlists, and the main agent reviews the handoff before integration.")
        elif work_actions:
            lines.append("- `local_ai_work`: inspect, wait on, retrieve or cancel existing handoffs only.")
        return lines
    def recipe_lines(self) -> list[str]:
        """Guidance recipe lines reflecting active tools."""
        lines: list[str] = []
        if self.repo:
            repo_actions = set(self.supported_repo_actions())
            preprocessing = (
                " Register an unindexed root with one idempotent preprocess call when indexed evidence will help. Inspect project config only when its settings affect the task. Never force-refresh or poll preprocessing."
                if "preprocess" in repo_actions else ""
            )
            lines.append(
                "- Recipe — Explore: reuse current evidence. Use matching bounded indexed/source lookup first for exact file or symbol facts. Use adaptive context when focused evidence is insufficient; native only for unavailable or inherently native operations."
                + preprocessing
            )
            lease_hint = " Claim `local_ai_coord` leases for overlapping paths." if self.coord else ""
            lines.append("- Recipe — Change: check affected dependencies and preserve unrelated edits." + lease_hint)
            review_hint = "`review_diff`" if self.complex_text_enabled else "`review_diff(mode=ast)`"
            checks = " or ".join(hint for name, hint in (
                ("review_diff", review_hint), ("security_audit", "`security_audit`"),
            ) if name in repo_actions)
            lines.append(
                "- Recipe — Validate: run bounded checks with the host-native command tool when requested or useful."
                + (f" Use matching {checks} when the task needs those checks." if checks else "")
            )
        if self.agent_os:
            knowledge = (
                ' Read durable repository knowledge via `local_ai_repo(action="knowledge_query", ...)`.'
                if "knowledge_query" in self.supported_repo_actions() else ""
            )
            lines.append(
                '- Recipe — Agent OS: use `task_create` when substantial work needs tracking, cross-owner coordination or formal acceptance. '
                'Use task/session-scoped memory and checkpoints when resumption needs them. '
                'Use receipts and `verify_completion` when formal acceptance is requested. '
                'Routine tracked work needs only the progress information useful for resumption. '
                'Routine solo work needs no task lifecycle.'
                + knowledge
                + ' Publish durable knowledge only through operator-reviewed Git workflow at `/api/repo/knowledge/manage`.'
            )
        if self.rag:
            lines.append("- Recipe — Retrieve: use `local_ai_rag` only after deterministic/indexed paths are exhausted.")
        lines.append("- Skip unnecessary calls. Native fallback after an advertised action requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure; never bypass a denial.")
        return lines

    def selection_guide(self, *, include_task_actions: bool = True) -> str:
        """Single-sentence selection guide for GLOBAL_POLICY and skills."""
        parts: list[str] = []
        if self.repo:
            actions = set(self.supported_repo_actions())
            review_hint = "`review_diff`" if self.complex_text_enabled else "`review_diff(mode=ast)`"
            review = f"including {review_hint} and `security_audit`" if "review_diff" in actions else "including `security_audit`"
            parts.append(f"`local_ai_repo` for bounded repository facts and checks ({review})")
        if self.task_tool_available:
            if include_task_actions:
                task_actions = self.supported_task_actions()
                parts.append(f"`local_ai_task` for exposed bounded local actions ({'|'.join(task_actions)})")
            else:
                parts.append("`local_ai_task` for exposed bounded local actions (see tier-available actions above)")
        if self.work_orchestrator and "submit" in self.supported_work_actions():
            parts.append("`local_ai_work` for scoped bounded work with exact paths and optional command allowlists")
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
    def from_config(
        cls, cfg: dict[str, Any], *, execution_manifest: dict[str, Any] | None = None,
        refresh_execution_manifest: bool = False,
    ) -> "FeatureSet":
        """Reuse loaded evidence; refresh execution evidence only on request."""
        if not isinstance(cfg, dict):
            return cls(cfg)
        updates = {}
        evidence_path = cfg.get("_assist_evidence_path")
        need_execution = execution_manifest is None and (
            refresh_execution_manifest or (evidence_path and not isinstance(cfg.get("_execution_manifest"), dict))
        )
        need_assist = bool(evidence_path and not isinstance(cfg.get("_assist_manifest"), dict))
        if execution_manifest is not None:
            updates["_execution_manifest"] = execution_manifest
        if need_execution or need_assist:
            from .model_capability_matrix import (
                load_capability_evidence, load_capability_projections,
                load_execution_manifest, load_assist_manifest,
            )

            # Resolve the shared matrix once when both projections are missing.
            evidence = load_capability_evidence(cfg)
            if need_execution and need_assist:
                updates["_execution_manifest"], updates["_assist_manifest"] = load_capability_projections(
                    cfg, evidence=evidence,
                )
            elif need_execution:
                updates["_execution_manifest"] = load_execution_manifest(cfg, evidence=evidence)
            else:
                updates["_assist_manifest"] = load_assist_manifest(cfg, evidence=evidence)
        return cls({**cfg, **updates} if updates else cfg)
