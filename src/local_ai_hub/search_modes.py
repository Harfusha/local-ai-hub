"""Bounded, deterministic candidate fusion for repository search modes."""

from __future__ import annotations

from .retrieval_trace import current_retrieval_trace, retrieval_scope
from .search_pagination import MAX_PAGE_SIZE

import math
import re
import time
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

SEARCH_MODES = ("lexical", "rag", "hybrid")
RRF_K = 60
RAG_CALLER_TIMEOUT_HEADER = "X-LocalAI-RAG-Timeout-Seconds"


def rag_failure_metadata(result: Any) -> dict[str, Any] | None:
    """Return bounded diagnostic fields without query text or result contents."""
    if not isinstance(result, Mapping) or result.get("success") is not False:
        return None

    def code(value: Any) -> str:
        return value if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value) else "unknown"

    components = result.get("component_status")
    components = components if isinstance(components, Mapping) else {}
    return {"error_code": code(result.get("error_code")),
            "stopped_at": code(components.get("stopped_at")),
            "fallback": code(result.get("fallback")),
            "outcome_unknown": result.get("outcome_unknown") is True,
            "timed_out": result.get("timed_out") is True}


def canonical_search_mode(value: Any) -> str | None:
    """Return one canonical public mode, rejecting coercions and aliases."""
    if type(value) is not str or value not in SEARCH_MODES:
        return None
    return value


def search_execution_stopped(value: Any) -> bool:
    return isinstance(value, dict) and any(
        value.get(flag) is True for flag in ("in_progress", "outcome_unknown", "cancelled", "timed_out")
    )


def repository_search_timeout(config: Mapping[str, Any]) -> float:
    resilience = config.get("resilience", {})
    return max(0.1, float(resilience.get("repository_search_timeout_seconds", 30.0)))


def _pinned_cuda_auxiliary_cold(owner: Any, role: str) -> bool:
    # Only the existing explicitly pinned local native routes qualify. An
    # unavailable/foreign/alternate route does not enlarge the ordinary budget.
    from .owned_model import OwnedNLPModel
    from .trained_models import TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256

    if getattr(owner, "enabled", False) is not True or role != "embedding":
        return False
    expected = TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256
    backends = {"auto", "sentence-transformers"}
    config = getattr(owner, "config", {})
    models = config.get("models", {}) if isinstance(config, Mapping) else {}
    if (not isinstance(models, Mapping) or getattr(owner, "model_name", None) != expected[0]
            or (models.get(role), models.get(role + "_revision"), models.get(role + "_sha256")) != expected
            or getattr(owner, "backend", None) not in backends
            or str(getattr(owner, "device", "")).casefold() not in {"cuda", "cuda:0"}):
        return False
    model = getattr(owner, "_model", None)
    return model is None or (isinstance(model, OwnedNLPModel) and not model.worker_alive())


def adaptive_rag_search_timeout(
    warm_timeout: float, *, config: Mapping[str, Any], embedding: Any,
    caller_budget_header: str | None = None,
) -> float:
    """A normal full RAG search gets existing native cold-load time, not retries.

    This is only an upper wall-clock envelope. Warm searches, custom policies,
    and any shorter caller/inherited allowance keep their existing deadline.
    """
    from .owned_model import OWNED_NLP_LOAD_TIMEOUT_SECONDS
    from .monotonic_deadline import current_deadline

    timeout = warm_timeout
    if warm_timeout == 30.0 and _pinned_cuda_auxiliary_cold(embedding, "embedding"):
        timeout += OWNED_NLP_LOAD_TIMEOUT_SECONDS
    server = config.get("server", {})
    server_timeout = float(server.get("request_timeout_seconds", 210.0))
    if math.isfinite(server_timeout) and server_timeout > 0:
        timeout = min(timeout, server_timeout)
    if caller_budget_header is not None:
        try:
            if not isinstance(caller_budget_header, str) or len(caller_budget_header) > 32:
                raise ValueError
            caller = float(caller_budget_header)
        except (TypeError, ValueError):
            raise ValueError("Invalid RAG caller timeout.") from None
        if not math.isfinite(caller) or caller <= 0:
            raise ValueError("Invalid RAG caller timeout.")
        timeout = min(timeout, caller)
    parent = current_deadline()
    if parent is not None:
        timeout = min(timeout, parent.remaining_seconds)
    return max(0.0, timeout)


def rag_search_deadlines(now: float, timeout: float) -> tuple[float, float]:
    """Reserve part of the existing search deadline for lexical fallback."""
    deadline = now + timeout
    return deadline - min(5.0, timeout * 0.2), deadline


def _rag_search_unsettled(result: Any) -> bool:
    return isinstance(result, dict) and (
        any(result.get(key) for key in ("in_progress", "waiting", "outcome_unknown", "cancelled", "cleanup_unconfirmed"))
        or str(result.get("state") or "") in {"queued", "running"}
    )


def search_refused(result: Any) -> bool:
    """A search-level refusal is distinct from an unavailable embedding provider."""
    return isinstance(result, dict) and (
        result.get("status_code") in (401, 403, 409)
        or (result.get("success") is False
            and (result.get("terminal") is True or result.get("retryable") is False))
    )


def stop_search(result: Any) -> bool:
    return search_execution_stopped(result) or _rag_search_unsettled(result) or search_refused(result)


def stopped_search_result(result: dict[str, Any]) -> dict[str, Any]:
    """Keep the original failure details, never publish unverified matches."""
    if result.get("success") is False and not result.get("results") and not result.get("fully_indexed"):
        return result
    return {**result, "success": False, "results": [], "fully_indexed": False}


def should_use_rag_lexical_fallback(result: Any) -> bool:
    if not isinstance(result, dict) or _rag_search_unsettled(result):
        return False
    # A route hint does not override refusal of the whole search. An
    # embedding_retryable flag only describes the embedding provider.
    if search_refused(result):
        return False
    if result.get("success") is not True:
        if result.get("success") is not False or result.get("degraded") is not True:
            return False
    fallback = result.get("fallback")
    if result.get("timed_out") and fallback != "deadline_exceeded":
        return False
    return isinstance(fallback, str) and fallback in {
        "embedding_backend", "embedding_route_unavailable",
        "document_embedding_identity_mismatch", "embedding_identity_unavailable",
        "embedding_space_mismatch", "query_embedding_qualification_changed",
        "document_embedding_qualification_changed", "deadline_exceeded",
    }


@retrieval_scope
def run_rag_search_with_fallback(search: Any, query: str, options: dict[str, Any],
                                 deadline: float, cancel_event: Any = None, *, telemetry: Any = None) -> dict[str, Any]:
    cancelled = {"success": False, "cancelled": True, "terminal": True, "retryable": False}
    if cancel_event is not None and cancel_event.is_set():
        return cancelled
    if time.perf_counter() >= deadline:
        return {"success": False, "timed_out": True, "error_code": "deadline_exceeded",
                "error": "search deadline exceeded before dispatch", "operation_not_started": True,
                "results": []}
    search_options = dict(options)
    if cancel_event is not None:
        search_options["cancel_event"] = cancel_event
    from .retrieval_observability import emit_detail

    def measured_search(backend: str, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            result = search(query, **kwargs)
        except Exception:
            elapsed = (time.perf_counter() - started) * 1000
            emit_detail(telemetry, backend, "failed", "fallback_failed" if backend == "lexical" else "error",
                        duration_ms=elapsed, fallback_ms=elapsed if backend == "lexical" else None)
            raise
        success = isinstance(result, dict) and result.get("success") is True
        items = result.get("results") if isinstance(result, dict) else None
        elapsed = (time.perf_counter() - started) * 1000
        deadline_exceeded = (
            backend == "rag" and isinstance(result, dict)
            and result.get("fallback") == "deadline_exceeded"
        )
        state = "timeout" if deadline_exceeded else "used" if success else "failed"
        reason = "deadline" if deadline_exceeded else "none" if success else "error"
        emit_detail(telemetry, backend, state, reason,
                    duration_ms=elapsed, fallback_ms=elapsed if backend == "lexical" else None,
                    evidence_count=len(items) if isinstance(items, list) else None)
        return result

    semantic = measured_search("rag", **search_options)
    if not isinstance(semantic, dict):
        return {"success": False, "error_code": "invalid_semantic_response", "results": [], "terminal": True, "retryable": False}
    if cancel_event is not None and cancel_event.is_set():
        return cancelled
    if not should_use_rag_lexical_fallback(semantic) or time.perf_counter() >= deadline:
        if isinstance(semantic, dict) and semantic.get("fallback") == "deadline_exceeded" and time.perf_counter() >= deadline:
            emit_detail(telemetry, "rag", "timeout", "deadline")
        result = stopped_search_result(semantic) if stop_search(semantic) else semantic
        if telemetry is not None and isinstance(result, dict) and result.get("success") is True and not stop_search(result):
            return {**result, "retrieval_trace_id": current_retrieval_trace()}
        return result
    lexical_options = {**search_options, "semantic_only": False, "lexical_only": True,
                       "deadline": deadline}
    lexical = measured_search("lexical", **lexical_options)
    semantic_execution = semantic.get("retrieval_execution")
    lexical_execution = lexical.get("retrieval_execution") if isinstance(lexical, dict) else None
    execution = None
    if isinstance(semantic_execution, dict) and isinstance(lexical_execution, dict) and all(
        item.get("scope") == "uncached_retrieval"
        and item.get("retry_count_measured") is True
        and type(item.get("computations")) is int and item["computations"] >= 0
        and type(item.get("retry_count")) is int and item["retry_count"] >= 0
        for item in (semantic_execution, lexical_execution)
    ):
        execution = {
            "scope": "uncached_retrieval",
            "computations": semantic_execution["computations"] + lexical_execution["computations"],
            "retry_count": semantic_execution["retry_count"] + lexical_execution["retry_count"],
            "retry_count_measured": True,
        }

    def with_execution(result: dict[str, Any]) -> dict[str, Any]:
        combined = dict(result)
        combined.pop("retrieval_execution", None)
        if execution is not None:
            combined["retrieval_execution"] = execution
        return combined

    if cancel_event is not None and cancel_event.is_set():
        return cancelled
    if stop_search(lexical) or (isinstance(lexical, dict) and lexical.get("success") is False):
        return stopped_search_result(lexical)
    if (not isinstance(lexical, dict) or lexical.get("success") is not True
            or not isinstance(lexical.get("results"), list)):
        emit_detail(telemetry, "lexical", "failed", "malformed")
        return {"success": False, "status_code": 502, "error_code": "invalid_lexical_response",
                "error": "Lexical search did not return a result list", "results": [],
                "terminal": True, "retryable": False}
    if (not lexical["results"] and semantic.get("success") is True and not stop_search(semantic)
            and isinstance(semantic.get("results"), list) and semantic["results"]):
        # The lexical attempt returned no evidence, so retain the semantic result.
        # Its trace includes the attempt without counting a fallback that was not used.
        retained = with_execution(semantic)
        return {**retained, "retrieval_trace_id": current_retrieval_trace()} if telemetry is not None else retained
    code = semantic["fallback"]
    component_status = semantic.get("component_status")
    stopped_at = component_status.get("stopped_at") if isinstance(component_status, dict) else None
    deadline_stage = (
        stopped_at if code == "deadline_exceeded" and isinstance(stopped_at, str)
        and stopped_at in {
            "preflight", "embedding", "document_routes", "structural_route_check",
            "fts5", "token_overlap", "vector_setup", "vector_scan",
            "vector_metadata", "result_assembly",
        } else None
    )
    from .retrieval_fallback_metrics import record_retrieval_fallback
    record_retrieval_fallback(telemetry, "semantic_to_lexical", code)
    # A semantic miss cannot clear a stale source detected by lexical search.
    preserved = (() if lexical.get("reindex_required") is True else ("reindex_required",)) + (
                 "vector_scan_timing", "embedding_retrieval_available",
                 "embedding_error_code", "embedding_retryable", "embedding_failure_kind")
    return {**with_execution(lexical), "retrieval_trace_id": current_retrieval_trace(), **{key: semantic[key] for key in preserved
                         if key in semantic}, "degraded": True, "fully_indexed": False, "semantic_fallback": code,
            **({"semantic_deadline_stage": deadline_stage} if deadline_stage else {}),
            "fallback_used": True, "semantic_fallback_used": True,
            "semantic_fallback_reason": semantic.get("reason", code)}


def _is_version_or_number(token: str) -> bool:
    clean = token.strip(".,!?;()[]{}<>\"'`")
    return bool(re.match(r"^v?\d+(\.\d+)*[a-zA-Z0-9_-]*$", clean))


def _is_file_path(token: str) -> bool:
    clean = token.strip(".,!?;()[]{}<>\"'`")
    if "/" in clean or "\\" in clean:
        return True
    return bool(re.match(r"^[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]{1,8}$", clean))


def _is_code_symbol(token: str) -> bool:
    clean = token.strip(".,!?;()[]{}<>\"'`")
    if not clean or _is_version_or_number(clean) or _is_file_path(clean):
        return False
    if "_" in clean or "::" in clean:
        return True
    if any(op in clean for op in ("++", "#", "$", "->")):
        return True
    if re.search(r"[a-z][A-Z]", clean):
        return True
    return False


def _api_endpoint_token(token: str) -> str | None:
    candidate = token.strip(".,!?;()[]<>\"'`")
    if re.fullmatch(r"/(?:api|v1|mcp)(?:/[A-Za-z0-9_.{}-]+)+/?", candidate):
        return candidate
    return None


def classify_query(query: str) -> str:
    """Classify a search query into exact_symbol, file_path, natural_language, or mixed."""
    if type(query) is not str:
        return "natural_language"
    value = query.strip()
    if not value or len(value) > 256:
        return "natural_language"
    tokens = value.split()
    if not tokens:
        return "natural_language"

    if len(tokens) == 1:
        tok = tokens[0]
        if _is_file_path(tok):
            return "file_path"
        if _is_code_symbol(tok):
            return "exact_symbol"
        return "natural_language"

    has_symbols = False
    has_paths = False
    has_prose = False
    for tok in tokens:
        clean = tok.strip(".,!?;()[]{}<>\"'`")
        if not clean:
            continue
        if _is_code_symbol(clean):
            has_symbols = True
        elif _is_file_path(clean) or _is_version_or_number(clean):
            has_paths = True
        else:
            has_prose = True

    if (has_symbols or has_paths) and has_prose:
        return "mixed"
    if has_symbols and not has_prose:
        return "exact_symbol"
    if has_paths and not has_prose:
        return "file_path"
    return "natural_language"


def prefers_lexical_precision(query: str) -> bool:
    """Recognize symbol and explicit endpoint queries where exact hits must lead."""
    if type(query) is not str:
        return False
    value = query.strip()
    if not value or len(value) > 256:
        return False
    for raw_token in value.split():
        clean = raw_token.strip(".,!?;()[]{}<>\"'`")
        if _is_code_symbol(clean) or _api_endpoint_token(raw_token) is not None:
            return True
    return False


def lexical_precision_query(query: str) -> str:
    """Use a single embedded symbol or endpoint as the exact lexical anchor."""
    if type(query) is not str:
        return ""
    value = query.strip()
    if not value or len(value) > 256:
        return value
    anchors: list[str] = []
    for raw_token in value.split():
        token = raw_token.strip(".,!?;()[]{}<>\"'`")
        endpoint = _api_endpoint_token(raw_token)
        if endpoint is not None:
            anchors.append(endpoint)
        elif _is_code_symbol(token):
            anchors.append(token)
    unique_anchors = list(dict.fromkeys(anchors))
    return unique_anchors[0] if len(unique_anchors) == 1 else value


def is_source_literal_query(query: str) -> bool:
    """Recognize whole, single-line source literals without interpreting prose."""
    if type(query) is not str:
        return False
    value = query.strip()
    if not value or len(value) > 256 or "\n" in value or "\r" in value:
        return False
    sql = r"SELECT\s+(?:\*|[A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*)\s+FROM\s+[A-Za-z_][\w.]*\s*;?"
    assignment = r"""[A-Za-z_][\w.]*\s*=\s*(?:"[^"\r\n]{1,80}"|'[^'\r\n]{1,80}')"""
    # Plain lowercase "select projects from database" can be ordinary prose.
    sql_match = re.fullmatch(sql, value) is not None or (
        any(marker in value for marker in ("*", ",", "."))
        and re.fullmatch(sql, value, re.IGNORECASE) is not None
    )
    return sql_match or re.fullmatch(assignment, value) is not None


def default_search_mode(query: str) -> str:
    """Use lexical for explicit symbols or endpoints and hybrid otherwise."""
    return "lexical" if is_source_literal_query(query) or prefers_lexical_precision(query) else "hybrid"


def default_agent_search_mode(query: str) -> str:
    """Share the query-aware default with direct service callers."""
    return default_search_mode(query)


def is_lexical_repository_search(arguments: Mapping[str, Any]) -> bool:
    """Only explicit or deterministically resolved lexical search avoids model work."""
    query = arguments.get("query", "")
    if not isinstance(query, str) or not query.strip():
        return False
    mode = arguments.get("search_mode")
    if mode is None:
        mode = default_search_mode(query)
    return canonical_search_mode(mode) == "lexical" and arguments.get("summarize_results") is not True


_SEMANTIC_QUERY_TERMS = {
    "jak": "how",
    "nainstalovat": "install",
    "instalace": "installation",
    "instalovat": "install",
    "nastavit": "configure",
    "nastavení": "configuration",
    "nastaveni": "configuration",
    "omezit": "limit",
    "omezení": "size limit",
    "omezeni": "size limit",
    "limit": "size",
    "offset": "pagination",
    "ověřuje": "valid",
    "overuje": "valid",
    "výsledků": "results",
    "vysledku": "results",
    "velikost": "size",
    "velikosti": "size",
    "preprocessing": "preprocess",
    "obnoví": "refresh",
    "obnovi": "refresh",
    "změně": "change",
    "zmene": "change",
    "soubor": "file",
    "soubory": "files",
    "souborů": "files",
    "souboru": "file",
    "hybridní": "hybrid",
    "hybridni": "hybrid",
    "označí": "indicate",
    "oznaci": "indicate",
    "nedostupný": "unavailable",
    "nedostupny": "unavailable",
    "hledání": "search",
    "hledani": "search",
    "vyhledávání": "search",
    "vyhledavani": "search",
    "kód": "code",
    "kod": "code",
    "indexu": "index",
    "index": "index",
}

_CZECH_SEMANTIC_MARKERS = {
    "jak", "nainstalovat", "instalace", "instalovat", "nastavit",
    "nastavení", "nastaveni", "omezit", "omezení", "omezeni",
    "ověřuje", "overuje", "výsledků", "vysledku",
    "velikost", "velikosti", "soubor", "soubory", "hledání", "hledani",
    "vyhledávání", "vyhledavani", "kód", "kod", "indexu",
}

_INSTALLATION_SEMANTIC_MARKERS = {
    "install", "installation", "installing", "setup", "bootstrap",
}

_ENGLISH_TO_CZECH_SEMANTIC_TERMS = {
    "configure": ("nastavit", "nastavení", "konfigurovat", "konfigurace"),
    "configuration": ("nastavení", "konfigurace"),
    "settings": ("nastavení",),
    "setup": ("nastavení", "instalace"),
    "install": ("instalace", "nainstalovat"),
    "installation": ("instalace", "nainstalovat"),
    "installing": ("instalace", "instalovat"),
    "bootstrap": ("instalace", "nastavení"),
}

_ENGLISH_TO_CZECH_LEXICAL_TERMS = {
    "configure": ("konfigurace", "nastavení"),
    "configuration": ("nastavení",),
    "settings": ("nastavení",),
    "setup": ("nastavení", "instalace"),
    "install": ("instalace",),
    "installation": ("instalace",),
    "installing": ("instalovat",),
    "bootstrap": ("instalace",),
}


def expand_lexical_fallback_query(query: str) -> tuple[str, bool]:
    """Add only direct bilingual terms to degraded lexical search."""
    if type(query) is not str or not query.strip():
        return query, False
    tokens = re.findall(r"[^\W_]+", query.casefold(), flags=re.UNICODE)
    token_set = set(tokens)
    if _CZECH_SEMANTIC_MARKERS.intersection(token_set):
        terms = list(dict.fromkeys(
            _SEMANTIC_QUERY_TERMS[token] for token in tokens
            if token in _SEMANTIC_QUERY_TERMS
        ))
    else:
        terms = list(dict.fromkeys(
            term for token in tokens
            for term in _ENGLISH_TO_CZECH_LEXICAL_TERMS.get(token, ())
        ))
    if not terms:
        return query, False
    return f"{query.strip()} {' '.join(terms)}", True


def expand_semantic_query(query: str) -> tuple[str, bool]:
    """Append bounded related terms for common natural-language searches.

    Exact lexical search keeps the original query. Czech terms target the
    configured English embedding space, while a small English vocabulary adds
    common Czech equivalents for configuration and installation searches.
    """
    if type(query) is not str or not query.strip():
        return query, False
    tokens = re.findall(r"[^\W_]+", query.casefold(), flags=re.UNICODE)
    token_set = set(tokens)
    if not _CZECH_SEMANTIC_MARKERS.intersection(token_set):
        expanded_terms: list[str] = []
        if _INSTALLATION_SEMANTIC_MARKERS.intersection(token_set):
            expanded_terms.extend(("install", "setup", "getting started", "bootstrap"))
        for token in tokens:
            expanded_terms.extend(_ENGLISH_TO_CZECH_SEMANTIC_TERMS.get(token, ()))
        expanded_terms = list(dict.fromkeys(expanded_terms))
        if not expanded_terms:
            return query, False
        return f"{query.strip()} {' '.join(expanded_terms)}", True
    translated = list(dict.fromkeys(
        _SEMANTIC_QUERY_TERMS[token] for token in tokens
        if token in _SEMANTIC_QUERY_TERMS
    ))
    if (
        _INSTALLATION_SEMANTIC_MARKERS.intersection(token_set)
        or {"install", "installation"}.intersection(translated)
    ):
        translated.extend(("install", "setup", "getting started", "bootstrap"))
        translated = list(dict.fromkeys(translated))
    has_index = bool({"index", "indexu"} & token_set)
    has_size_limit = bool({
        "limit", "omezit", "omezení", "omezeni",
        "velikost", "velikosti",
    } & token_set)
    if has_index and has_size_limit:
        return f"{query.strip()} code_index max_index_bytes eviction byte budget", True
    if not translated:
        return query, False
    return f"{query.strip()} {' '.join(translated)}", True


def _path_key(item: Mapping[str, Any], *, case_sensitive: bool = True) -> tuple[str, str] | None:
    path = item.get("path")
    if type(path) is not str or not path.strip():
        return None
    raw = path.replace("\\", "/")
    parts = PurePosixPath(raw).parts
    if (
        not raw
        or raw.startswith("/")
        or ".." in parts
        or (parts and ":" in parts[0])
        or "\x00" in raw
    ):
        return None
    display = str(PurePosixPath(raw))
    return (display if case_sensitive else display.casefold()), display


def deduplicate_search_files(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Keep the first ranked result per safe relative file path."""
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        identity = _path_key(row)
        if identity is None or identity[0] in seen:
            continue
        seen.add(identity[0])
        item = dict(row)
        item["path"] = identity[1]
        results.append(item)
    return results


def fuse_search_results(
    lexical: Sequence[Mapping[str, Any]],
    rag: Sequence[Mapping[str, Any]],
    *,
    limit: int,
    offset: int,
    rrf_k: int = RRF_K,
    lexical_first: bool = False,
    case_sensitive: bool = True,
    matches_per_file: int = 8,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fuse per-file ranks while retaining bounded evidence from every chunk.

    Git-relative path identity is case-sensitive by default on every host;
    repositories with an explicit case-insensitive policy can opt in. File
    ranking remains bounded while distinct lexical and RAG matches are retained.
    """
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if type(rrf_k) is not int or rrf_k < 1:
        raise ValueError("rrf_k must be a positive integer")
    if type(case_sensitive) is not bool or type(matches_per_file) is not int or matches_per_file < 1:
        raise ValueError("case_sensitive must be boolean and matches_per_file positive")

    merged: dict[str, dict[str, Any]] = {}
    identity_maps: dict[str, dict[tuple[str, str, str], dict[str, Any]]] = {}
    for source, rows in (("lexical", lexical[:MAX_PAGE_SIZE]), ("rag", rag[:MAX_PAGE_SIZE])):
        source_ranks: dict[str, int] = {}
        for rank, raw in enumerate(rows, start=1):
            if not isinstance(raw, Mapping):
                continue
            identity = _path_key(raw, case_sensitive=case_sensitive)
            if identity is None:
                continue
            key, display_path = identity
            source_rank = source_ranks.get(key)
            first_for_source = source_rank is None
            if source_rank is None:
                source_rank = rank
                source_ranks[key] = source_rank
            entry = merged.get(key)
            if entry is None:
                entry = {
                    "path": display_path,
                    "sources": [],
                    "fusion_score": 0.0,
                    "source_breakdown": {},
                    "matches": [],
                }
                merged[key] = entry
            if source == "lexical":
                # Exact lexical coordinates and snippets remain authoritative.
                lexical_item = dict(raw)
                lexical_item.pop("sources", None)
                lexical_item.pop("fusion_score", None)
                entry.update(lexical_item)
                entry["path"] = display_path
            elif not entry.get("lexical_rank"):
                # RAG text is a candidate only; caller validates it against the
                # current source and path policy before fusion.
                for field, value in raw.items():
                    if field not in entry and field not in {"embedding", "raw_embedding"}:
                        entry[field] = value
            file_score = 1.0 / (rrf_k + source_rank)
            if first_for_source:
                entry[f"{source}_rank"] = source_rank
                entry["fusion_score"] += file_score
                entry["source_breakdown"][source] = {"rank": source_rank, "score": file_score}
                entry["sources"].append(source)

            match = {field: value for field, value in raw.items() if field not in {"embedding", "raw_embedding"}}
            match["path"] = display_path
            match["source"] = source
            match["source_rank"] = source_rank
            match["fusion_score"] = file_score
            content_hash = raw.get("content_hash")
            chunk_id = raw.get("chunk_id", raw.get("chunk_no", raw.get("start_line")))
            source_id = raw.get("source_id", display_path)
            match_identity = (str(source_id), str(chunk_id), str(content_hash)) if content_hash is not None and chunk_id is not None else None
            identities = identity_maps.setdefault(key, {})
            existing = identities.get(match_identity) if match_identity is not None else None
            if existing is None:
                if match_identity is not None:
                    identities[match_identity] = match
                match["sources"] = [source]
                entry["matches"].append(match)
            elif source not in existing["sources"]:
                existing["sources"].append(source)
                existing["fusion_score"] += file_score

    for item in merged.values():
        matches = sorted(item["matches"], key=lambda match: (
            not (type(match.get("relevance")) in {int, float} and math.isfinite(match["relevance"])),
            -float(match["relevance"]) if type(match.get("relevance")) in {int, float} and math.isfinite(match["relevance"]) else 0.0,
            -float(match.get("fusion_score", 0.0)),
            "lexical" not in match.get("sources", []),
            int(match.get("source_rank", 0)),
            str(match.get("chunk_id", match.get("chunk_no", match.get("start_line", "")))),
        ))
        total_matches = len(matches)
        kept = matches[:matches_per_file]
        for match in kept:
            match.pop("_identity", None)
        item["matches"] = kept
        item["primary_match"] = kept[0] if kept else None
        item["alternative_matches"] = kept[1:]
        item["truncated"] = total_matches > len(kept)
        item["omitted_matches"] = total_matches - len(kept)

    ranked = sorted(
        merged.values(),
        key=lambda item: (
            0 if lexical_first and item.get("lexical_rank") else 1,
            -float(item["fusion_score"]),
            str(item.get("path", "")) if case_sensitive else str(item.get("path", "")).casefold(),
            str(item.get("path", "")),
        ),
    )
    for item in ranked:
        item["fusion_score"] = round(float(item["fusion_score"]), 8)
        item["sources"] = [source for source in ("lexical", "rag") if source in item["sources"]]
        item["result_source"] = "hybrid"
        item["score"] = item["fusion_score"]
    page = ranked[offset : offset + limit]
    metadata = {
        "candidate_count": len(ranked),
        "input_candidates_truncated": len(lexical) > MAX_PAGE_SIZE or len(rag) > MAX_PAGE_SIZE,
        "candidate_count_exact": False,
        "count_exact": False,
        "total_matches": None,
        "offset": offset,
        "limit": limit,
        "has_more": True if offset + len(page) < len(ranked) else None,
        "next_offset": offset + len(page),
    }
    return page, metadata
