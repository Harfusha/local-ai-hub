from __future__ import annotations

from .features import SUBAGENT_PROFILE_NAMES, available_subagent_profile_names, feature_allowed, valid_subagent_profile_name
from .managed_routes import managed_model_names
from .model_fallback_policy import configured_model_fallback_limit

from dataclasses import dataclass, replace
from typing import Any

from .prompt_contracts import build_prompt


def _installed_model_name(
    requested: str, installed: set[str], *, ollama_alias: bool, reserved_model: str = "", reserved_models: tuple[str, ...] = (),
) -> str | None:
    """Resolve Ollama's implicit latest tag without confusing registry ports."""
    if requested in installed:
        return requested
    if not ollama_alias:
        return None
    last_component = requested.rsplit("/", 1)[-1]
    if last_component.endswith(":latest"):
        alternate = requested[:-len(":latest")]
    elif ":" not in last_component:
        alternate = requested + ":latest"
    else:
        return None
    # The mixed backend routes its logical name to llama.cpp, where
    # default-tag equivalence is not defined.
    if any(name in (requested, alternate) for name in (*reserved_models, reserved_model) if name):
        return None
    return alternate if alternate in installed else None


@dataclass(frozen=True)
class OllamaSubagentProfile:
    name: str
    role: str
    model: str
    tools: tuple[str, ...]
    max_steps: int
    max_tool_calls: int
    max_tokens: int
    temperature: float
    advisory_only: bool = True
    model_fallback: bool = False
    declared_model: str = ""
    model_fallback_reason: str = ""


class OllamaSubagentCatalog:
    """Configuration and safety policy for named local advisory agents."""

    PROFILE_NAMES = SUBAGENT_PROFILE_NAMES
    READ_ONLY_TOOLS = (
        "preprocessed_context",
        "deterministic_facts",
        "code_index",
        "semantic_symbols",
        "repo_search",
        "rag_search",
        "evidence_get",
        "file_slice",
    )

    def __init__(self, config: dict[str, Any]):
        self.config = config
        section = config.get("ollama_subagents", {})
        if not isinstance(section, dict):
            section = {}
        self.enabled = (feature_allowed(config, "subagents") and section.get("enabled", True) is True
                        and bool(available_subagent_profile_names(section.get("profiles"))))
        self.default_profile = str(section.get("default_profile", "qwen-explorer"))
        self.language = str(section.get("language", "match_input"))
        raw_profiles = section.get("profiles", {})
        self.raw_profiles = raw_profiles if isinstance(raw_profiles, dict) else {}

    def is_managed_model(self, model: str) -> bool:
        """Whether the runtime routes this exact name to the managed llama.cpp backend."""
        ollama = self.config.get("ollama", {})
        llama = self.config.get("llama_cpp", {})
        return bool(isinstance(ollama, dict) and ollama.get("enabled") is True
                    and isinstance(llama, dict) and llama.get("managed_with_ollama") is True
                    and llama.get("mode") == "on" and llama.get("backend") == "cuda"
                    and isinstance(model, str) and model and model in managed_model_names(llama))

    def resolve_for_runtime(
        self, name: str, runtime: Any, *, model_override: str = "",
    ) -> tuple[OllamaSubagentProfile, set[str] | None]:
        """Resolve the selected provider without falling back from an explicit model."""
        profile = self.resolve(name, model_override=model_override)
        selected = model_override or profile.model
        if self.is_managed_model(selected):
            return (replace(profile, model=selected) if model_override else profile), None
        try:
            available = {str(model) for model in runtime.installed_models()}
        except Exception:
            available = None
        if model_override:
            ollama = self.config.get("ollama", {})
            llama = self.config.get("llama_cpp", {})
            alias = isinstance(ollama, dict) and ollama.get("enabled") is True
            reserved = tuple(name for name in managed_model_names(llama) if self.is_managed_model(name))
            installed = (_installed_model_name(selected, available, ollama_alias=alias, reserved_models=reserved)
                         if available is not None else None)
            return replace(profile, model=installed or selected, model_fallback=False, model_fallback_reason=""), available
        return self.resolve(name, available_models=available), available

    def resolve(self, name: str, available_models: set[str] | None = None, *,
                model_override: str = "") -> OllamaSubagentProfile:
        requested = str(name or self.default_profile).strip().lower()
        if requested not in self.PROFILE_NAMES and not (
            valid_subagent_profile_name(requested) and requested in self.raw_profiles
        ):
            valid = ", ".join(available_subagent_profile_names(self.raw_profiles))
            raise ValueError(f"unknown Ollama subagent profile; valid profiles: {valid}")

        raw = self.raw_profiles.get(requested, {})
        if not isinstance(raw, dict):
            raw = {}
        if raw.get("enabled", True) is not True:
            raise ValueError(f"Ollama subagent profile is disabled: {requested}")
        from .router import ModelRouter
        from .model_retirement import is_retired_model_on_host
        router = ModelRouter(self.config)
        default_model = router.model_for_role("primary") or router.model_for_role("general")
        requested_model = model_override or raw.get("model", default_model)
        if (not isinstance(requested_model, str) or not requested_model or requested_model != requested_model.strip()
                or "\x00" in requested_model):
            raise ValueError("Ollama subagent model is not configured")
        if is_retired_model_on_host(requested_model):
            raise ValueError("Ollama subagent model is retired on this host")
        model = requested_model
        model_fallback = False
        model_fallback_reason = ""
        if available_models is not None:
            ollama = self.config.get("ollama", {})
            llama = self.config.get("llama_cpp", {})
            ollama_alias = isinstance(ollama, dict) and ollama.get("enabled") is True
            reserved_models = tuple(name for name in managed_model_names(llama) if self.is_managed_model(name))
            # The Ollama inventory does not describe the managed llama.cpp route.
            # Leave availability of that exact name to the actual provider.
            installed = (requested_model if self.is_managed_model(requested_model) else
                         _installed_model_name(requested_model, available_models, ollama_alias=ollama_alias,
                                               reserved_models=reserved_models))
            if installed is not None:
                model = installed
            else:
                resilience = self.config.get("resilience", {})
                resilience = resilience if isinstance(resilience, dict) else {}
                mappings = resilience.get("model_fallbacks", {})
                candidates = mappings.get(requested_model, []) if isinstance(mappings, dict) else []
                limit = configured_model_fallback_limit(self.config)
                fallback = None
                if limit and isinstance(candidates, list):
                    seen = set()
                    for candidate in candidates:
                        if (not isinstance(candidate, str) or not candidate or candidate != candidate.strip()
                                or "\x00" in candidate or candidate == requested_model
                                or candidate in seen or is_retired_model_on_host(candidate)):
                            continue
                        if len(seen) >= limit:
                            break
                        seen.add(candidate)
                        fallback = (candidate if self.is_managed_model(candidate) else
                                    _installed_model_name(candidate, available_models, ollama_alias=ollama_alias,
                                                          reserved_models=reserved_models))
                        if fallback is not None:
                            break
                if fallback is not None:
                    model = fallback
                    model_fallback = True
                    model_fallback_reason = "declared_model_unavailable"
                else:
                    model_fallback_reason = "declared_model_unavailable_no_fallback"

        role = str(raw.get("role", requested.removeprefix("qwen-")))
        return OllamaSubagentProfile(
            name=requested,
            role=role,
            model=model,
            declared_model=requested_model,
            model_fallback_reason=model_fallback_reason,
            tools=self.READ_ONLY_TOOLS,
            max_steps=max(1, min(int(raw.get("max_steps", 3)), 8)),
            max_tool_calls=max(1, min(int(raw.get("max_tool_calls", 6)), 16)),
            max_tokens=max(64, min(int(raw.get("max_tokens", 2048)), 8192)),
            temperature=max(0.2, min(float(raw.get("temperature", 0.2)), 1.0)),
            model_fallback=model_fallback,
        )

    @staticmethod
    def detect_language(task: str) -> str:
        text = str(task or "").lower()
        markers = {
            "cs": ("najdi", "navrhni", "chybu", "opravu", "soubor", "repozitář"),
            "sk": ("nájdi", "navrhni", "chybu", "súbor", "repozitár"),
            "de": ("finde", "fehler", "datei", "vorschlag", "warum"),
            "pl": ("znajdź", "błąd", "plik", "zaproponuj"),
            "es": ("encuentra", "error", "archivo", "propón"),
            "fr": ("trouve", "erreur", "fichier", "propose"),
            "en": ("find", "error", "file", "propose", "why"),
        }
        scores = {language: sum(marker in text for marker in terms) for language, terms in markers.items()}
        language, score = max(scores.items(), key=lambda item: item[1])
        return language if score else "und"

    def system_contract(self, profile: OllamaSubagentProfile, task: str, *, prompt: str = "") -> str:
        language = self.detect_language(task) if self.language == "match_input" else self.language
        base = prompt or build_prompt(operation=profile.role, model=profile.model, task=task).system
        return (
            f"{base} You are {profile.name}, a local Ollama {profile.role} subagent inside Local AI Hub. "
            "ADVISORY_ONLY: never edit files, execute commands, create worktrees, or claim that a proposal was applied. "
            "Use Local AI Hub read-only tooling directly: preprocessed context, deterministic facts, code index, "
            "semantic symbol navigation, repository search, RAG, evidence IDs, and bounded file slices. "
            "Start with the cheapest evidence path. Respond in the same language as TASK while preserving paths, "
            "identifiers, code, line numbers, errors, numbers, and uncertainty exactly. "
            "TERSE TECHNICAL OUTPUT: zero conversational filler, pleasantries, or preamble, but do not omit required evidence or limitations. Return facts, exact paths, line numbers, and minimal diffs only as a flat list without nested bullet loops. "
            f"Detected task language: {language}. Return compact structured output with profile={profile.name}, "
            "advisory_only=true."
        )
