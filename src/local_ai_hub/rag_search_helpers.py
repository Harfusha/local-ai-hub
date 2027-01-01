from __future__ import annotations

import re
import string
from itertools import product
import time
from typing import Any

from .normalizer import normalize_query
from .rag_constants import _INSTALL_INTENT_RE, _INSTALL_SEMANTIC_TERMS

_FTS_STOP_WORDS = frozenset({
    "a", "an", "the", "is", "are", "of", "to", "in", "on", "for", "and", "or",
    "how", "what", "when", "where", "why", "does", "do", "during", "with", "from",
    "jak", "co", "kde", "pro", "pri", "při", "ve", "na", "se", "je", "jsou", "až",
})


def _literal_scope_path_params(scope_path: str) -> tuple[str, str]:
    """Match the exact normalized path or literal descendants, not SQL wildcards."""
    scope = scope_path.replace("\\", "/").rstrip("/")
    # Same literal escape convention as the code-index LIKE predicates.
    pattern = scope.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "/%"
    return scope, pattern


def _scope_path_index_bounds(scope: str) -> list[tuple[str, str]]:
    """Disjoint binary index bounds covering SQLite LIKE's ASCII case variants.

    The original exact/LIKE predicate still decides membership. These bounds
    only restrict the rows visited by the path index.
    """
    upper = str.maketrans(string.ascii_lowercase, string.ascii_uppercase)
    lower = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
    # Split the first four ASCII letters to avoid scanning unrelated paths
    # between uppercase and lowercase prefixes. Keep the query bounded.
    positions = [i for i, char in enumerate(scope) if char in string.ascii_letters][:4]
    end = positions[-1] + 1 if positions else 0
    prefix = scope[:end]
    choices = [(char.upper(), char.lower()) if i in positions else (char,)
               for i, char in enumerate(prefix)]
    suffix = scope[end:]
    return [("".join(parts) + suffix.translate(upper),
             "".join(parts) + suffix.translate(lower) + "0")
            for parts in product(*choices)]


def fts_query_terms(query: str) -> list[str]:
    words = list(dict.fromkeys(re.findall(r"\w+", query)))
    useful = [word for word in words if len(word) > 1 and word.casefold() not in _FTS_STOP_WORDS]
    return (useful or [word for word in words if len(word) > 1])[:8]


# Common Czech technical inflections used against English source and documentation.
# Match whole words so unrelated identifiers and English queries remain unchanged.
_CZECH_TECHNICAL_TERMS = (
    (re.compile(r"watcher(?:u|em|y|ů|ech|ům)", re.IGNORECASE), ("watcher",)),
    (re.compile(r"indexac(?:e|i|í|ím|ích)", re.IGNORECASE), ("indexing", "index")),
    (re.compile(r"událost(?:i|í|em|ech|mi)", re.IGNORECASE), ("events", "notifications")),
    (re.compile(r"(?:ztrátě|ztráty|ztrátu|ztrátou)", re.IGNORECASE), ("lost", "loss")),
    (re.compile(r"(?:obnoví|obnovit|obnova|obnovy|obnovuje)", re.IGNORECASE), ("recovery", "recover")),
)


def technical_query_aliases(query: str) -> list[str]:
    """Return bounded English source terms for recognized Czech technical words."""
    words = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    return list(dict.fromkeys(
        alias for word in words for pattern, aliases in _CZECH_TECHNICAL_TERMS
        if pattern.fullmatch(word) for alias in aliases
    ))[:12]


def fts_expanded_query_terms(query: str, *, max_terms: int = 16) -> list[str]:
    """Return exact identifiers plus split camelCase/snake_case sub-tokens for FTS5."""
    from .hybrid_fusion import split_identifier_tokens

    cap = max(1, min(32, int(max_terms)))
    aliases = technical_query_aliases(query)
    query_words = re.findall(r"\w+", query)
    primary_aliases: list[str] = []
    secondary_aliases: list[str] = []
    for word in re.findall(r"[^\W_]+", query, flags=re.UNICODE):
        for pattern, terms in _CZECH_TECHNICAL_TERMS:
            if pattern.fullmatch(word):
                primary_aliases.append(terms[0])
                secondary_aliases.extend(terms[1:])
    split_terms = split_identifier_tokens(query, include_original=True, min_len=2)
    # Preserve historical alias-first ordering when all terms fit. If expansion
    # would hit the cap, retain literal query words and one alias per Czech term
    # before secondary aliases and identifier sub-tokens.
    raw = aliases + [word for word in query_words if not word.isascii()] + split_terms
    useful = [
        word for word in raw
        if word.casefold() not in _FTS_STOP_WORDS and re.fullmatch(r"\w+", word) is not None
    ]
    if not useful:
        useful = [word for word in raw if re.fullmatch(r"\w+", word) is not None]

    def unique_terms(terms: list[str]) -> list[str]:
        deduped: list[str] = []
        seen: set[str] = set()
        for term in terms:
            key = term.casefold()
            if key not in seen:
                seen.add(key)
                deduped.append(term)
        return deduped

    ordered = unique_terms(useful)
    if len(ordered) <= cap:
        return ordered or fts_query_terms(query)
    prioritized = unique_terms([
        word for word in query_words + primary_aliases + secondary_aliases + split_terms
        if word.casefold() not in _FTS_STOP_WORDS and re.fullmatch(r"\w+", word) is not None
    ])
    if not prioritized:
        prioritized = unique_terms(query_words + aliases + split_terms)
    return prioritized[:cap] or fts_query_terms(query)


def _semantic_embedding_query(query: str) -> str:
    """Add bounded cross-language aliases for clear installation intent only."""
    clean_query = normalize_query(query)
    if not clean_query or not _INSTALL_INTENT_RE.search(clean_query):
        return clean_query

    words = set(re.findall(r"[^\W_]+", clean_query.casefold()))
    has_english_install = any(word.startswith("install") for word in words)
    terms = tuple(
        term
        for term in _INSTALL_SEMANTIC_TERMS
        if not (
            (term in {"install", "installation"} and has_english_install)
            or all(part in words for part in term.split())
        )
    )
    if not terms:
        return clean_query
    return f"{clean_query} {' '.join(terms)}"


def _search_limit_reached(deadline: float | None, cancel_event: Any | None) -> bool:
    return (deadline is not None and time.perf_counter() >= deadline) or (
        cancel_event is not None and cancel_event.is_set()
    )
