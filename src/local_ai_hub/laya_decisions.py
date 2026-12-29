"""Typed, side-effect-free contracts for optional Laya decisions.

These shape checks do not authorize evidence IDs. Callers must resolve evidence
through an authorized Hub path before constructing a request. This module does
not load Laya, emit telemetry, execute tools, or change Hub decisions.
"""

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal, Mapping, overload


class DecisionCategory(StrEnum):
    CONTEXT_SOURCE = "context_source"
    CONTEXT_BUDGET = "context_budget"
    MODEL_ROUTE = "model_route"
    REDUNDANT_STEP = "redundant_step"
    NEXT_STEP = "next_step"
    DELEGATION = "delegation"
    COMPLETION_GAP = "completion_gap"
    WATCHDOG = "watchdog"
    RETRIEVAL_STRATEGY = "retrieval_strategy"
    SUBAGENT_BUDGET = "subagent_budget"


class DecisionMode(StrEnum):
    ADVISORY = "advisory"


class DecisionStatus(StrEnum):
    SUCCESS = "success"
    ABSTAIN = "abstain"
    SKIPPED = "skipped"
    ERROR = "error"


class ContextSourceFreshness(StrEnum):
    CURRENT = "current"
    STALE = "stale"
    UNKNOWN = "unknown"


class ContextSourceCoverage(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    INCOMPLETE = "incomplete"
    UNKNOWN = "unknown"


_REQUEST_KEYS = frozenset({"category", "evidence_ids", "options"})
_RESULT_KEYS = frozenset({"success", "status", "suggestion", "reason_codes"})
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_OPTION = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_STATE_FIELD = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_STATE_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_RAW_CONTENT_FIELDS = frozenset({
    "task_input", "context_excerpt", "model_response", "tool_output_excerpt",
})
_CONTEXT_SOURCE_CONTENT_FIELDS = frozenset({"task_input", "context_excerpt"})
_SECRET_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(\b(?:proxy-)?authorization[ \t]*:)([ \t]*)(Basic[ \t]+[^\s,;]+)"),
    re.compile(r"(?i)[a-z][a-z0-9+.-]*://[^:/@\s]+:[^/@\s]+(?=@)"),
    re.compile(r"(?i)(\b(?:set-cookie|cookie)\s*:)(\s*)([^\r\n]*)"),
    re.compile(r"(?i)(\bcredentials?\s*[:=])(\s*)([^\r\n]*)"),
    re.compile(r"(?is)\b([a-z0-9_-]*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?id|session[_-]?key|cookie|csrf|xsrf|signature|token|password|passwd|secret|private[_-]?key|encryption[_-]?key|signing[_-]?key|authorization)[a-z0-9_-]*)(\s*[:=]\s*)([\"'])((?:\\.|(?!\3).)*)(\3)"),
    re.compile(r"(?i)\b([a-z0-9_-]*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?id|session[_-]?key|cookie|csrf|xsrf|signature|token|password|passwd|secret|private[_-]?key|encryption[_-]?key|signing[_-]?key|authorization)[a-z0-9_-]*)(\s*[:=]\s*)(?![\"'])([^\s,;]+)"),
    re.compile(r"(?is)([\"'][a-z0-9_-]*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?id|session[_-]?key|cookie|csrf|xsrf|signature|token|password|passwd|secret|private[_-]?key|encryption[_-]?key|signing[_-]?key|authorization)[a-z0-9_-]*[\"'])(\s*:\s*)([\"'])((?:\\.|(?!\3)[^\\])*)(\3)"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|(?:AKIA|ASIA)[0-9A-Z]{16})\b"),
    re.compile(r"\b(?:github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35})\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b"),
    re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
        re.DOTALL,
    ),
)
_MAX_STATE_BYTES = 16 * 1024
_MAX_RAW_FIELD_BYTES = 8 * 1024
_CONTEXT_SOURCE_TYPES = frozenset({"indexed", "artifact", "memory", "rag"})
_CATEGORY_OPTIONS = {
    DecisionCategory.CONTEXT_SOURCE: frozenset(
        {"indexed", "artifact", "memory", "rag", "more_evidence"}
    ),
    DecisionCategory.CONTEXT_BUDGET: frozenset({"compact", "standard", "expanded"}),
    DecisionCategory.MODEL_ROUTE: frozenset({"fast", "smart", "background", "vision", "generic"}),
    DecisionCategory.REDUNDANT_STEP: frozenset({"possible_duplicate", "validation_still_required"}),
    DecisionCategory.NEXT_STEP: frozenset(
        {"inspect_source", "run_test", "retrieve_evidence", "ask_human"}
    ),
    DecisionCategory.DELEGATION: frozenset({"review_only", "delegate_bounded", "no_delegation"}),
    DecisionCategory.COMPLETION_GAP: frozenset({"missing_verification", "resolve_blocker", "request_human_review"}),
    DecisionCategory.WATCHDOG: frozenset(
        {"recommend_continue", "recommend_stop", "recommend_human_review"}
    ),
    DecisionCategory.RETRIEVAL_STRATEGY: frozenset({"ast_graph", "lexical_bm25", "dense_rag", "hybrid"}),
    DecisionCategory.SUBAGENT_BUDGET: frozenset({"single_agent", "parallel_split", "swarm"}),
}
_CATEGORY_INSTRUCTIONS = {
    DecisionCategory.CONTEXT_SOURCE: "Choose the next authorized context source or evidence action.",
    DecisionCategory.CONTEXT_BUDGET: "Choose the bounded response context budget profile.",
    DecisionCategory.MODEL_ROUTE: "Choose an available model tier for the described task class.",
    DecisionCategory.REDUNDANT_STEP: "Choose whether the proposed step may be duplicate while preserving required validation.",
    DecisionCategory.NEXT_STEP: "Choose the next evidence or recovery step.",
    DecisionCategory.DELEGATION: "Choose a review or bounded-delegation recommendation; do not execute it.",
    DecisionCategory.COMPLETION_GAP: "Choose the missing verification or review recommendation.",
    DecisionCategory.WATCHDOG: "Choose a watchdog recommendation; do not stop or continue the task.",
    DecisionCategory.RETRIEVAL_STRATEGY: "Choose the optimal retrieval backend strategy (ast_graph, lexical_bm25, dense_rag, hybrid).",
    DecisionCategory.SUBAGENT_BUDGET: "Choose the subagent decomposition budget (single_agent, parallel_split, swarm).",
}
_REASON_CODES = frozenset(
    {
        "EVIDENCE_SUFFICIENT",
        "INSUFFICIENT_EVIDENCE",
        "OPTION_UNSUPPORTED",
        "LOW_SIGNAL",
        "MODEL_UNAVAILABLE",
        "BUDGET_EXHAUSTED",
        "OUTCOME_UNKNOWN",
        "INVALID_OUTPUT",
        "TIMEOUT",
        "OVERLOADED",
        "DISABLED",
        "DUPLICATE",
        "CACHE_HIT",
        "STALE_EVIDENCE",
    }
)


def allowed_decision_options(category: DecisionCategory | str) -> frozenset[str]:
    """Return the closed label options for a known decision category."""
    try:
        normalized = DecisionCategory(category)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid decision category") from exc
    return _CATEGORY_OPTIONS[normalized]


def filter_available_model_route_options(server_verified_routes: Any) -> frozenset[str]:
    """Limit route labels to verified routes and reject non-decisions.

    The caller must derive these labels from a strict installed-and-runnable
    model inventory. Configuration alone is not availability evidence. Invalid
    or unknown inventory input fails closed, and the category allowlist remains
    the upper bound. Fewer than two available routes yields an empty set because
    Laya candidate capture requires a real choice between at least two options.
    """
    if type(server_verified_routes) not in (set, frozenset, list, tuple):
        return frozenset()
    if any(type(route) is not str for route in server_verified_routes):
        return frozenset()
    available = _CATEGORY_OPTIONS[DecisionCategory.MODEL_ROUTE].intersection(server_verified_routes)
    return available if len(available) >= 2 else frozenset()


def filter_installed_model_route_options(
    models_by_role: Any,
    installed_models: Any,
    current_role: Any,
) -> frozenset[str]:
    """Return distinct route options backed by the runtime's installed inventory.

    The caller supplies the effective (project-resolved) model for each Hub
    role and the runtime inventory. ``smart`` follows the current
    request's heavy-code or reasoning role; for fast/general requests it uses
    the heavy-code role. Identical model targets do not form a useful choice.
    """
    if not isinstance(models_by_role, Mapping) or type(installed_models) not in (list, tuple, set, frozenset):
        return frozenset()
    if any(not isinstance(role, str) or not isinstance(model, str) for role, model in models_by_role.items()):
        return frozenset()
    if any(not isinstance(model, str) or not model.strip() for model in installed_models):
        return frozenset()
    installed = {model.strip().casefold() for model in installed_models}
    if not isinstance(current_role, str) or current_role not in {
        "fast_code", "heavy_code", "reasoning", "general"
    }:
        return frozenset()

    smart_role = current_role if current_role in {"heavy_code", "reasoning"} else "heavy_code"
    route_roles = {
        "fast": "fast_code",
        "smart": smart_role,
        "generic": "general",
    }
    available: set[str] = set()
    available_models: set[str] = set()
    for route, role in route_roles.items():
        model = models_by_role.get(role, "").strip()
        identity = model.casefold()
        # Ollama resolves an untagged name to :latest. Prefer an exact
        # inventory entry so other providers' explicit names remain intact.
        if identity not in installed and ":" not in identity.rsplit("/", 1)[-1]:
            identity += ":latest"
        if not model or identity not in installed:
            continue
        available.add(route)
        available_models.add(identity)

    if len(available_models) < 2:
        return frozenset()
    return filter_available_model_route_options(available)


@overload
def _identifier(value: Any, field: str, *, optional: Literal[False] = False) -> str: ...


@overload
def _identifier(value: Any, field: str, *, optional: Literal[True]) -> str | None: ...


def _identifier(value: Any, field: str, *, optional: bool = False) -> str | None:
    if optional and value is None:
        return None
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"invalid {field}")
    return value


def _string_list(value: Any, field: str, pattern: re.Pattern[str], *, maximum: int) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"invalid {field}")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not pattern.fullmatch(item):
            raise ValueError(f"invalid {field}")
        items.append(item)
    if len(set(items)) != len(items):
        raise ValueError(f"duplicate {field}")
    return tuple(items)


@dataclass(frozen=True)
class ContextSourceEvidence:
    """Typed context-source signals plus separately bounded training text.

    This validates shape only. It does not prove that evidence IDs are
    authorized or current; the calling Hub path must resolve each ID before use.
    """

    gap_code: str
    source_codes: tuple[str, ...]
    freshness_codes: tuple[ContextSourceFreshness, ...]
    coverage_codes: tuple[ContextSourceCoverage, ...]
    evidence_ids: tuple[str, ...]
    source_record_ids: tuple[str | None, ...] = ()
    training_content: Mapping[str, str] = field(default_factory=dict)
    redacted_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.gap_code != "unresolved_evidence_gap":
            raise ValueError("invalid context source gap code")
        if not isinstance(self.source_codes, tuple) or not 2 <= len(self.source_codes) <= 4:
            raise ValueError("context source codes must contain two to four entries")
        if any(not isinstance(item, str) or item not in _CONTEXT_SOURCE_TYPES for item in self.source_codes):
            raise ValueError("invalid context source code")
        if len(set(self.source_codes)) != len(self.source_codes):
            raise ValueError("duplicate context source code")
        if not isinstance(self.freshness_codes, tuple) or len(self.freshness_codes) != len(self.source_codes):
            raise ValueError("context source freshness codes must align with source codes")
        if any(not isinstance(item, ContextSourceFreshness) for item in self.freshness_codes):
            raise ValueError("invalid context source freshness code")
        if not isinstance(self.coverage_codes, tuple) or len(self.coverage_codes) != len(self.source_codes):
            raise ValueError("context source coverage codes must align with source codes")
        if any(not isinstance(item, ContextSourceCoverage) for item in self.coverage_codes):
            raise ValueError("invalid context source coverage code")
        if not isinstance(self.evidence_ids, tuple) or len(self.evidence_ids) != len(self.source_codes):
            raise ValueError("context source evidence IDs must align with source codes")
        if any(not isinstance(item, str) or not _IDENTIFIER.fullmatch(item) for item in self.evidence_ids):
            raise ValueError("invalid context source evidence IDs")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("duplicate context source evidence ID")
        source_record_ids = self.source_record_ids or (None,) * len(self.source_codes)
        if not isinstance(source_record_ids, tuple) or len(source_record_ids) != len(self.source_codes):
            raise ValueError("context source record IDs must align with source codes")
        for source_code, record_id in zip(self.source_codes, source_record_ids, strict=True):
            if source_code == "memory":
                if not isinstance(record_id, str) or not _IDENTIFIER.fullmatch(record_id):
                    raise ValueError("memory context sources require a source record ID")
            elif record_id is not None:
                raise ValueError("non-memory context sources cannot have a source record ID")
        object.__setattr__(self, "source_record_ids", source_record_ids)
        if not isinstance(self.training_content, Mapping) or set(self.training_content) - _CONTEXT_SOURCE_CONTENT_FIELDS:
            raise ValueError("context source training content fields invalid")
        decision_input = DecisionInput.from_mapping({
            "state": {"gap_code": self.gap_code},
            "training_content": dict(self.training_content),
        })
        object.__setattr__(self, "training_content", decision_input.training_content)
        object.__setattr__(self, "redacted_fields", decision_input.redacted_fields)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ContextSourceEvidence":
        """Validate typed signals and optional bounded training text without inferring authorization."""
        fields = {"gap_code", "source_codes", "freshness_codes", "coverage_codes", "evidence_ids"}
        optional_fields = {"training_content", "source_record_ids"}
        if type(value) is not dict or not fields <= set(value) or set(value) - (fields | optional_fields):
            raise ValueError("context source evidence fields invalid")
        if value["gap_code"] != "unresolved_evidence_gap":
            raise ValueError("invalid context source gap code")
        source_codes = _string_list(value["source_codes"], "source_codes", _OPTION, maximum=4)
        if not 2 <= len(source_codes) <= 4 or any(item not in _CONTEXT_SOURCE_TYPES for item in source_codes):
            raise ValueError("invalid context source codes")
        raw_freshness = value["freshness_codes"]
        raw_coverage = value["coverage_codes"]
        if type(raw_freshness) is not list or len(raw_freshness) != len(source_codes):
            raise ValueError("context source freshness codes must align with source codes")
        if type(raw_coverage) is not list or len(raw_coverage) != len(source_codes):
            raise ValueError("context source coverage codes must align with source codes")
        try:
            freshness_codes = tuple(ContextSourceFreshness(item) for item in raw_freshness)
            coverage_codes = tuple(ContextSourceCoverage(item) for item in raw_coverage)
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid context source status code") from exc
        evidence_ids = _string_list(value["evidence_ids"], "evidence_ids", _IDENTIFIER, maximum=4)
        if len(evidence_ids) != len(source_codes):
            raise ValueError("context source evidence IDs must align with source codes")
        raw_source_record_ids = value.get("source_record_ids", [None] * len(source_codes))
        if type(raw_source_record_ids) is not list or len(raw_source_record_ids) != len(source_codes):
            raise ValueError("context source record IDs must align with source codes")
        source_record_ids = tuple(raw_source_record_ids)
        return cls(
            gap_code=value["gap_code"],
            source_codes=source_codes,
            freshness_codes=freshness_codes,
            coverage_codes=coverage_codes,
            evidence_ids=evidence_ids,
            source_record_ids=source_record_ids,
            training_content=value.get("training_content", {}),
        )

    @property
    def decision_options(self) -> tuple[str, ...]:
        """Return the supplied choices so unsafe selections remain measurable false positives."""
        return self.source_codes

    def model_input(self) -> dict[str, Any]:
        """Project typed signals, opaque evidence IDs, and sanitized useful raw input."""
        allowed_content_fields = ("task_input", "context_excerpt")
        missing_fields = [key for key in allowed_content_fields if key not in self.training_content]
        redacted_fields = sorted(self.redacted_fields)
        missing_reason = (
            "none" if not missing_fields
            else "both_raw_fields_unavailable" if len(missing_fields) == 2
            else f"{missing_fields[0]}_unavailable"
        )
        return {
            "gap_code": self.gap_code,
            "source_codes": list(self.source_codes),
            "freshness_codes": [item.value for item in self.freshness_codes],
            "coverage_codes": [item.value for item in self.coverage_codes],
            "evidence_ids": list(self.evidence_ids),
            **{f"raw_{key}": value for key, value in self.training_content.items()},
            "training_redacted_fields": "none" if not redacted_fields else ",".join(redacted_fields),
            "training_missing_fields": "none" if not missing_fields else ",".join(missing_fields),
            "training_missing_reason": missing_reason,
        }


@dataclass(frozen=True)
class DecisionRequest:
    decision_id: str
    mode: DecisionMode
    category: DecisionCategory
    repository_id: str
    task_id: str | None
    session_id: str | None
    evidence_ids: tuple[str, ...]
    options: tuple[str, ...]
    provider_label: str = "generic_mcp"

    def __post_init__(self) -> None:
        if not isinstance(self.mode, DecisionMode) or not isinstance(self.category, DecisionCategory):
            raise ValueError("mode and category must use their closed enums")
        _identifier(self.decision_id, "decision_id")
        _identifier(self.repository_id, "repository_id")
        _identifier(self.session_id, "session_id", optional=True)
        _identifier(self.task_id, "task_id", optional=True)
        _identifier(self.provider_label, "provider_label")
        if not isinstance(self.evidence_ids, tuple) or len(self.evidence_ids) > 64:
            raise ValueError("invalid evidence_ids")
        for evidence_id in self.evidence_ids:
            _identifier(evidence_id, "evidence_id")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("duplicate evidence_ids")
        if not isinstance(self.options, tuple) or not 1 <= len(self.options) <= 32:
            raise ValueError("invalid decision options")
        if any(not isinstance(option, str) or not _OPTION.fullmatch(option) for option in self.options):
            raise ValueError("invalid decision options")
        if len(set(self.options)) != len(self.options):
            raise ValueError("duplicate decision options")
        if any(option not in _CATEGORY_OPTIONS[self.category] for option in self.options):
            raise ValueError("unsupported decision option for category")

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
        *,
        decision_id: str,
        mode: DecisionMode,
        repository_id: str,
        task_id: str | None,
        session_id: str | None,
        provider_label: str = "generic_mcp",
    ) -> "DecisionRequest":
        """Build request from closed caller data and server-bound identity.

        Mode and identity are keyword-only trusted context. They are never
        accepted from the request mapping supplied by an MCP/API caller.
        """
        if not isinstance(value, Mapping) or set(value) != _REQUEST_KEYS:
            raise ValueError("invalid decision request fields")
        if not isinstance(mode, DecisionMode):
            raise ValueError("mode must come from the decision service")
        try:
            category = DecisionCategory(value["category"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid decision category") from exc
        repository_id = _identifier(repository_id, "repository_id")
        session_id = _identifier(session_id, "session_id", optional=True)
        task_id = _identifier(task_id, "task_id", optional=True)
        provider_label = _identifier(provider_label, "provider_label")
        decision_id = _identifier(decision_id, "decision_id")
        evidence_ids = _string_list(value["evidence_ids"], "evidence_ids", _IDENTIFIER, maximum=64)
        options = _string_list(value["options"], "options", _OPTION, maximum=32)
        if not options:
            raise ValueError("decision options must not be empty")
        if any(option not in _CATEGORY_OPTIONS[category] for option in options):
            raise ValueError("unsupported decision option for category")
        return cls(
            decision_id=decision_id,
            mode=mode,
            category=category,
            repository_id=repository_id,
            task_id=task_id,
            session_id=session_id,
            evidence_ids=evidence_ids,
            options=options,
            provider_label=provider_label,
        )


@dataclass(frozen=True)
class DecisionInput:
    """Bounded typed signals plus separately declared, redacted training text."""

    state: Mapping[str, str]
    training_content: Mapping[str, str]
    redacted_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # Dataclass construction is public too. Route it through the same
        # validation and redaction boundary as mapping-based callers.
        validated = type(self).from_mapping({
            "state": self.state,
            "training_content": self.training_content,
        })
        object.__setattr__(self, "state", validated.state)
        object.__setattr__(self, "training_content", validated.training_content)
        object.__setattr__(self, "redacted_fields", validated.redacted_fields)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "DecisionInput":
        if not isinstance(value, Mapping) or set(value) != {"state", "training_content"}:
            raise ValueError("invalid decision input fields")
        state = value["state"]
        if not isinstance(state, Mapping):
            raise ValueError("decision state must be a non-empty flat object")
        state = dict(state)
        if not 1 <= len(state) <= 32:
            raise ValueError("decision state must be a non-empty flat object")
        if any(
            type(key) is not str or not _STATE_FIELD.fullmatch(key)
            or key.startswith("raw_")
            or type(item) is not str or not _STATE_VALUE.fullmatch(item)
            for key, item in state.items()
        ):
            raise ValueError("decision state must contain typed string codes")
        if len(json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")) > _MAX_STATE_BYTES:
            raise ValueError("decision state is too large")

        training_content = value["training_content"]
        if not isinstance(training_content, Mapping):
            raise ValueError("training_content fields invalid")
        training_content = dict(training_content)
        if set(training_content) - _RAW_CONTENT_FIELDS:
            raise ValueError("training_content fields invalid")
        sanitized: dict[str, str] = {}
        redacted: list[str] = []
        for key, text in training_content.items():
            if type(key) is not str or type(text) is not str or not text.strip() or "\x00" in text:
                raise ValueError("training_content must contain non-empty text fields")
            if len(text.encode("utf-8")) > _MAX_RAW_FIELD_BYTES:
                raise ValueError("training_content field is too large")
            cleaned = text
            for pattern in _SECRET_PATTERNS:
                if pattern.groups == 5:
                    cleaned, count = pattern.subn(
                        lambda match: f"{match.group(1)}{match.group(2)}{match.group(3)}[REDACTED]{match.group(5)}",
                        cleaned,
                    )
                elif pattern.groups == 3:
                    cleaned, count = pattern.subn(lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", cleaned)
                elif pattern.groups == 4:
                    cleaned, count = pattern.subn(
                        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]{match.group(4)}",
                        cleaned,
                    )
                else:
                    cleaned, count = pattern.subn("[REDACTED]", cleaned)
                if count:
                    if key not in redacted:
                        redacted.append(key)
            sanitized[key] = cleaned
        if sum(len(text.encode("utf-8")) for text in sanitized.values()) > _MAX_STATE_BYTES:
            raise ValueError("training_content is too large")
        # Bypass __init__/__post_init__ after validation to avoid reprocessing
        # already-sanitized text and losing the redaction record.
        result = object.__new__(cls)
        object.__setattr__(result, "state", MappingProxyType(dict(state)))
        object.__setattr__(result, "training_content", MappingProxyType(dict(sanitized)))
        object.__setattr__(result, "redacted_fields", tuple(redacted))
        return result

    def model_state(self) -> dict[str, str]:
        allowed_content_fields = tuple(sorted(_RAW_CONTENT_FIELDS))
        missing_fields = [key for key in allowed_content_fields if key not in self.training_content]
        redacted_fields = sorted(self.redacted_fields)
        missing_reason = (
            "none" if not missing_fields
            else "all_raw_fields_unavailable" if len(missing_fields) == len(allowed_content_fields)
            else "multiple_raw_fields_unavailable" if len(missing_fields) > 1
            else f"{missing_fields[0]}_unavailable"
        )
        return {
            **self.state,
            **{f"raw_{key}": value for key, value in self.training_content.items()},
            "training_redacted_fields": "none" if not redacted_fields else ",".join(redacted_fields),
            "training_missing_fields": "none" if not missing_fields else ",".join(missing_fields),
            "training_missing_reason": missing_reason,
        }


@dataclass(frozen=True)
class DecisionResult:
    request: DecisionRequest
    success: bool
    status: DecisionStatus
    suggestion: str | None
    reason_codes: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.request, DecisionRequest):
            raise ValueError("decision result requires a validated request")
        if type(self.success) is not bool or not isinstance(self.status, DecisionStatus):
            raise ValueError("invalid decision result status")
        if self.suggestion is not None and (
            not isinstance(self.suggestion, str) or self.suggestion not in self.request.options
        ):
            raise ValueError("suggestion is outside the permitted options")
        if not isinstance(self.reason_codes, tuple) or len(self.reason_codes) > 8:
            raise ValueError("invalid reason_codes")
        if len(set(self.reason_codes)) != len(self.reason_codes):
            raise ValueError("duplicate reason_codes")
        if any(
            not isinstance(code, str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}\Z", code)
            or code not in _REASON_CODES
            for code in self.reason_codes
        ):
            raise ValueError("unknown reason code")
        if self.status is not DecisionStatus.SUCCESS and not self.reason_codes:
            raise ValueError("non-success result requires a reason code")
        expected_success = self.status in {DecisionStatus.SUCCESS, DecisionStatus.ABSTAIN}
        if self.success is not expected_success:
            raise ValueError("success does not match status")
        if (self.status is DecisionStatus.SUCCESS) != (self.suggestion is not None):
            raise ValueError("suggestion does not match status")

    @classmethod
    def from_mapping(cls, request: DecisionRequest, value: Mapping[str, Any]) -> "DecisionResult":
        if not isinstance(value, Mapping) or set(value) != _RESULT_KEYS:
            raise ValueError("invalid decision result fields")
        if type(value["success"]) is not bool:
            raise ValueError("success must be a boolean")
        try:
            status = DecisionStatus(value["status"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid decision status") from exc
        suggestion = value["suggestion"]
        if suggestion is not None and (not isinstance(suggestion, str) or suggestion not in request.options):
            raise ValueError("suggestion is outside the permitted options")
        reason_codes = _string_list(
            value["reason_codes"],
            "reason_codes",
            re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z"),
            maximum=8,
        )
        if any(code not in _REASON_CODES for code in reason_codes):
            raise ValueError("unknown reason code")
        if status is not DecisionStatus.SUCCESS and not reason_codes:
            raise ValueError("non-success result requires a reason code")
        expected_success = status in {DecisionStatus.SUCCESS, DecisionStatus.ABSTAIN}
        if value["success"] is not expected_success:
            raise ValueError("success does not match status")
        if (status is DecisionStatus.SUCCESS) != (suggestion is not None):
            raise ValueError("suggestion does not match status")
        if status in {DecisionStatus.ABSTAIN, DecisionStatus.SKIPPED, DecisionStatus.ERROR} and suggestion is not None:
            raise ValueError("non-success result cannot include a suggestion")
        return cls(
            request=request,
            success=expected_success,
            status=status,
            suggestion=suggestion,
            reason_codes=reason_codes,
        )

    def metadata(self) -> dict[str, Any]:
        return {
            "decision_id": self.request.decision_id,
            "success": self.success,
            "mode": self.request.mode.value,
            "status": self.status.value,
            "category": self.request.category.value,
            "repository_id": self.request.repository_id,
            "task_id": self.request.task_id,
            "session_id": self.request.session_id,
            "provider_label": self.request.provider_label,
            "suggestion": self.suggestion,
            "reason_codes": list(self.reason_codes),
            "evidence_ids": list(self.request.evidence_ids),
            "model_estimate": self.status in {DecisionStatus.SUCCESS, DecisionStatus.ABSTAIN},
            "uncertainty": (
                "UNCALIBRATED"
                if self.status in {DecisionStatus.SUCCESS, DecisionStatus.ABSTAIN}
                else "NOT_APPLICABLE"
            ),
            "execution_verification": "NOT_VERIFIED",
        }


_WATCHDOG_LIFECYCLE_SUGGESTIONS = {
    "draft": "recommend_continue",
    "planned": "recommend_continue",
    "active": "recommend_continue",
    "verifying": "recommend_continue",
    "waiting": "recommend_human_review",
    "blocked": "recommend_human_review",
    "failed": "recommend_human_review",
    "abandoned": "recommend_human_review",
    "completed": "recommend_stop",
    "cancelled": "recommend_stop",
}


def derive_watchdog_lifecycle_baseline(
    *,
    status: Any,
    request_evidence_ids: Any,
    checkpoint_evidence_ids: Any,
    options: Any,
) -> dict[str, str] | None:
    """Return deterministic watchdog baseline from typed Agent OS lifecycle state.

    The caller remains responsible for resolving each evidence ID against the
    authorized repository before invoking this projection.
    """
    status_value = getattr(status, "value", status)
    if not isinstance(status_value, str):
        return None
    suggestion = _WATCHDOG_LIFECYCLE_SUGGESTIONS.get(status_value)
    if suggestion is None:
        return None
    if not isinstance(options, (tuple, list)) or suggestion not in options:
        return None
    if not isinstance(request_evidence_ids, (tuple, list)):
        return None
    if not isinstance(checkpoint_evidence_ids, (tuple, list)):
        return None
    if any(not isinstance(item, str) or not item for item in request_evidence_ids):
        return None
    if any(not isinstance(item, str) or not item for item in checkpoint_evidence_ids):
        return None
    evidence_id = next(
        (item for item in request_evidence_ids if item in checkpoint_evidence_ids),
        None,
    )
    if evidence_id is None:
        return None
    return {
        "method": "agent_os_task_lifecycle",
        "suggestion": suggestion,
        "evidence_id": evidence_id,
    }
